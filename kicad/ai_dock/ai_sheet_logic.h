/*
 * KiCad AI - paneles nativos de IA para KiCad
 * Copyright (C) 2026 Niko Vanetti y colaboradores
 * SPDX-License-Identifier: GPL-3.0-or-later
 */

/**
 * @file ai_sheet_logic.h
 * Lo que se puede pulsar en una hoja del esquema: los cuadros que llevan a otra hoja y las piezas, con su sitio en
 * milímetros. Sale del propio .kicad_sch, sin wxWidgets ni KiCad, para poder probarlo solo.
 */

#ifndef AI_SHEET_LOGIC_H
#define AI_SHEET_LOGIC_H

#include <algorithm>
#include <cmath>
#include <cstdlib>
#include <map>
#include <string>
#include <string_view>
#include <vector>

namespace AI_DOCK
{

struct SHEET_BOX
{
    double x = 0, y = 0, w = 0, h = 0;

    bool Has( double aX, double aY ) const { return aX >= x && aY >= y && aX <= x + w && aY <= y + h; }
};

struct SHEET_LINK
{
    SHEET_BOX   box;
    std::string name;
    std::string file;       ///< como está escrito: relativo a la hoja que lo contiene
};

struct SHEET_PART
{
    SHEET_BOX   box;
    std::string ref;
    std::string value;
    std::string about;
};

struct SHEET_INFO
{
    std::vector<SHEET_LINK> links;      ///< de izquierda a derecha
    std::vector<SHEET_PART> parts;
};


namespace SHEET_TEXT
{

/// Una lista de KiCad: su primera palabra es kids[0].
struct NODE
{
    std::string       text;
    std::vector<NODE> kids;

    const std::string& Name() const { return kids.empty() ? text : kids.front().text; }

    const NODE* Find( std::string_view aName ) const
    {
        for( const NODE& kid : kids )
        {
            if( !kid.kids.empty() && kid.Name() == aName )
                return &kid;
        }

        return nullptr;
    }

    std::string At( size_t aIndex ) const { return aIndex < kids.size() ? kids[aIndex].text : std::string(); }
    double      Number( size_t aIndex ) const { return std::strtod( At( aIndex ).c_str(), nullptr ); }

    std::string Property( std::string_view aName ) const
    {
        for( const NODE& kid : kids )
        {
            if( kid.Name() == "property" && kid.At( 1 ) == aName )
                return kid.At( 2 );
        }

        return {};
    }
};


inline NODE Parse( std::string_view aText )
{
    NODE               root;
    std::vector<NODE*> open{ &root };

    for( size_t i = 0; i < aText.size(); )
    {
        const char c = aText[i];

        if( c == '(' )
        {
            open.back()->kids.emplace_back();
            open.push_back( &open.back()->kids.back() );
            ++i;
        }
        else if( c == ')' )
        {
            if( open.size() > 1 )
                open.pop_back();

            ++i;
        }
        else if( c == '"' )
        {
            NODE word;

            for( ++i; i < aText.size() && aText[i] != '"'; ++i )
            {
                if( aText[i] == '\\' && i + 1 < aText.size() )
                    word.text += aText[++i] == 'n' ? '\n' : aText[i];
                else
                    word.text += aText[i];
            }

            ++i;
            open.back()->kids.push_back( std::move( word ) );
        }
        else if( c == ' ' || c == '\t' || c == '\n' || c == '\r' )
        {
            ++i;
        }
        else
        {
            const size_t end = std::min( aText.find_first_of( " \t\r\n()\"", i ), aText.size() );
            NODE         word;
            word.text = aText.substr( i, end - i );
            i = end;
            open.back()->kids.push_back( std::move( word ) );
        }
    }

    return root;
}


/// Lo que ocupa un dibujo, a medida que se le añaden puntos.
struct REACH
{
    double left = 1e9, top = 1e9, right = -1e9, bottom = -1e9;

    void Add( double aX, double aY )
    {
        left = std::min( left, aX );
        right = std::max( right, aX );
        top = std::min( top, aY );
        bottom = std::max( bottom, aY );
    }

    bool Any() const { return right >= left; }
};


/// Suma los puntos de un dibujo de símbolo; sin los textos.
inline void Add( REACH& aReach, const NODE& aShape )
{
    const std::string& kind = aShape.Name();

    if( kind == "circle" )
    {
        const NODE* centre = aShape.Find( "center" );
        const NODE* radius = aShape.Find( "radius" );

        if( centre && radius )
        {
            const double r = radius->Number( 1 );
            aReach.Add( centre->Number( 1 ) - r, centre->Number( 2 ) - r );
            aReach.Add( centre->Number( 1 ) + r, centre->Number( 2 ) + r );
        }
    }
    else if( kind == "rectangle" || kind == "arc" )
    {
        for( const char* corner : { "start", "mid", "end" } )
        {
            if( const NODE* at = aShape.Find( corner ) )
                aReach.Add( at->Number( 1 ), at->Number( 2 ) );
        }
    }
    else if( kind == "polyline" || kind == "bezier" )
    {
        if( const NODE* points = aShape.Find( "pts" ) )
        {
            for( const NODE& at : points->kids )
            {
                if( at.Name() == "xy" && !at.kids.empty() )
                    aReach.Add( at.Number( 1 ), at.Number( 2 ) );
            }
        }
    }
    else if( kind == "pin" )
    {
        if( const NODE* at = aShape.Find( "at" ) )
            aReach.Add( at->Number( 1 ), at->Number( 2 ) );
    }
}


/// Los dibujos de una unidad: «R_0_1» es común a todas y «U_2_1», de la segunda.
inline REACH Extent( const NODE& aSymbol, int aUnit )
{
    REACH reach;

    for( const NODE& part : aSymbol.kids )
    {
        if( part.Name() != "symbol" || part.kids.empty() )
            continue;

        const std::string name = part.At( 1 );
        const size_t      style = name.rfind( '_' );
        const size_t      unit = style == std::string::npos || !style ? style : name.rfind( '_', style - 1 );
        const int         own = unit == std::string::npos ? 0 : std::atoi( name.c_str() + unit + 1 );

        if( own != 0 && own != aUnit )
            continue;

        for( const NODE& shape : part.kids )
            Add( reach, shape );
    }

    return reach;
}

} // namespace SHEET_TEXT


inline SHEET_INFO ReadSheet( std::string_view aText )
{
    using namespace SHEET_TEXT;
    const NODE  file = Parse( aText );
    const NODE* sheet = file.Find( "kicad_sch" );
    SHEET_INFO  info;

    if( !sheet )
        return info;

    std::map<std::string, const NODE*> library;

    if( const NODE* symbols = sheet->Find( "lib_symbols" ) )
    {
        for( const NODE& symbol : symbols->kids )
        {
            if( symbol.Name() == "symbol" )
                library[symbol.At( 1 )] = &symbol;
        }
    }

    for( const NODE& item : sheet->kids )
    {
        const NODE* at = item.kids.empty() ? nullptr : item.Find( "at" );

        if( !at )
            continue;

        if( item.Name() == "sheet" )
        {
            if( const NODE* size = item.Find( "size" ) )
            {
                info.links.push_back( { { at->Number( 1 ), at->Number( 2 ), size->Number( 1 ), size->Number( 2 ) },
                                        item.Property( "Sheetname" ), item.Property( "Sheetfile" ) } );
            }
        }
        else if( item.Name() == "symbol" )
        {
            const NODE*       own = item.Find( "lib_name" );
            const NODE*       id = own ? own : item.Find( "lib_id" );
            const NODE*       unit = item.Find( "unit" );
            const auto        found = library.find( id ? id->At( 1 ) : std::string() );
            const std::string ref = item.Property( "Reference" );

            if( found == library.end() || ref.empty() || ref.front() == '#' )
                continue;

            const REACH reach = Extent( *found->second, unit ? std::atoi( unit->At( 1 ).c_str() ) : 1 );

            if( !reach.Any() )
                continue;

            // La biblioteca crece hacia arriba y la hoja, hacia abajo; se gira y luego se refleja.
            const double turn = at->Number( 3 ) * 3.14159265358979 / 180;
            const NODE*  mirror = item.Find( "mirror" );
            const std::string flip = mirror ? mirror->At( 1 ) : std::string();
            REACH        placed;

            for( double x : { reach.left, reach.right } )
            {
                for( double y : { -reach.top, -reach.bottom } )
                {
                    double px = x * std::cos( turn ) + y * std::sin( turn );
                    double py = -x * std::sin( turn ) + y * std::cos( turn );
                    placed.Add( at->Number( 1 ) + ( flip == "y" ? -px : px ), at->Number( 2 ) + ( flip == "x" ? -py : py ) );
                }
            }

            // Un condensador es casi una raya: algo de sitio para acertarle.
            const double   pad = 0.6;
            info.parts.push_back( { { placed.left - pad, placed.top - pad, placed.right - placed.left + 2 * pad,
                                      placed.bottom - placed.top + 2 * pad },
                                    ref, item.Property( "Value" ), item.Property( "Description" ) } );
        }
    }

    std::stable_sort( info.links.begin(), info.links.end(),
                      []( const SHEET_LINK& a, const SHEET_LINK& b ) { return a.box.x != b.box.x ? a.box.x < b.box.x : a.box.y < b.box.y; } );
    return info;
}

} // namespace AI_DOCK

#endif // AI_SHEET_LOGIC_H
