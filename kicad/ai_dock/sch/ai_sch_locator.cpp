/*
 * KiCad AI - paneles nativos de IA para KiCad
 * Copyright (C) 2026 Niko Vanetti y colaboradores
 * SPDX-License-Identifier: GPL-3.0-or-later
 */

/**
 * @file ai_sch_locator.cpp
 * Dónde van los círculos «!» de los problemas en el esquemático. Se compila
 * dentro del editor de esquemas (el parche lo añade a eeschema), porque usa sus
 * clases; se registra solo al cargarse.
 *
 * Cada problema trae las redes y la pieza de la placa. En la hoja que se ve, el
 * «!» va en el medio del cable más largo de cada red; si la red no tiene cable
 * aquí, en su etiqueta o en el pin de una pieza. Si el problema solo nombra una
 * pieza, va en su pin (si lo da) o en la pieza.
 */

#include <ai_canvas_link.h>

#include <sch_connection.h>
#include <sch_edit_frame.h>
#include <sch_label.h>
#include <sch_line.h>
#include <sch_pin.h>
#include <sch_screen.h>
#include <sch_sheet_path.h>
#include <sch_symbol.h>

namespace AI_DOCK
{

namespace
{

/// Nombre de red sin la «/» del principio, para comparar placa y esquemático.
wxString Plain( const wxString& aNet )
{
    wxString net = aNet;

    if( net.StartsWith( wxS( "/" ) ) )
        net = net.Mid( 1 );

    return net;
}


wxString Short( const wxString& aNet )
{
    return aNet.AfterLast( '/' );
}


/// 2: misma red; 1: mismo nombre corto (otra hoja o etiqueta local); 0: no.
int Match( const SCH_ITEM* aItem, const SCH_SHEET_PATH& aSheet, const wxString& aNet )
{
    SCH_CONNECTION* conn = aItem->Connection( &aSheet );

    if( !conn )
        return 0;

    wxString name = conn->Name();

    if( Plain( name ) == Plain( aNet ) )
        return 2;

    if( Short( name ) == Short( aNet ) && !Short( aNet ).IsEmpty() )
        return 1;

    return 0;
}


std::optional<VECTOR2D> FindNet( SCH_SCREEN* aScreen, const SCH_SHEET_PATH& aSheet,
                                 const wxString& aNet )
{
    std::optional<VECTOR2D> best;
    int                     bestScore = 0;
    double                  bestLength = -1;

    auto offer = [&]( const VECTOR2D& aPos, int aScore, double aLength )
    {
        if( aScore > bestScore || ( aScore == bestScore && aLength > bestLength ) )
        {
            best = aPos;
            bestScore = aScore;
            bestLength = aLength;
        }
    };

    for( SCH_ITEM* item : aScreen->Items().OfType( SCH_LINE_T ) )
    {
        SCH_LINE* line = static_cast<SCH_LINE*>( item );

        if( !line->IsWire() )
            continue;

        if( int score = Match( line, aSheet, aNet ) )
        {
            VECTOR2D mid = ( VECTOR2D( line->GetStartPoint() ) + VECTOR2D( line->GetEndPoint() ) ) / 2;
            offer( mid, score * 10 + 2, line->GetLength() );
        }
    }

    if( bestScore >= 20 )
        return best;

    for( KICAD_T type : { SCH_LABEL_T, SCH_GLOBAL_LABEL_T, SCH_HIER_LABEL_T } )
    {
        for( SCH_ITEM* item : aScreen->Items().OfType( type ) )
        {
            if( int score = Match( item, aSheet, aNet ) )
                offer( VECTOR2D( item->GetPosition() ), score * 10 + 1, 0 );
        }
    }

    if( bestScore >= 20 )
        return best;

    for( SCH_ITEM* item : aScreen->Items().OfType( SCH_SYMBOL_T ) )
    {
        SCH_SYMBOL* symbol = static_cast<SCH_SYMBOL*>( item );

        for( SCH_PIN* pin : symbol->GetPins( &aSheet ) )
        {
            if( int score = Match( pin, aSheet, aNet ) )
                offer( VECTOR2D( pin->GetPosition() ), score * 10, 0 );
        }
    }

    return best;
}


std::optional<VECTOR2D> FindPart( SCH_SCREEN* aScreen, const SCH_SHEET_PATH& aSheet,
                                  const wxString& aRef, const wxString& aPad )
{
    for( SCH_ITEM* item : aScreen->Items().OfType( SCH_SYMBOL_T ) )
    {
        SCH_SYMBOL* symbol = static_cast<SCH_SYMBOL*>( item );

        if( symbol->GetRef( &aSheet ) != aRef )
            continue;

        if( !aPad.IsEmpty() )
        {
            for( SCH_PIN* pin : symbol->GetPins( &aSheet ) )
            {
                if( pin->GetNumber() == aPad )
                    return VECTOR2D( pin->GetPosition() );
            }
        }

        return VECTOR2D( symbol->GetPosition() );
    }

    return std::nullopt;
}


LOCATOR MakeLocator( EDA_DRAW_FRAME* aFrame )
{
    SCH_EDIT_FRAME* frame = dynamic_cast<SCH_EDIT_FRAME*>( aFrame );

    return [frame]( const PROBLEM& aProblem )
    {
        std::vector<MARK_SPOT> spots;

        if( !frame || !frame->GetScreen() )
            return spots;

        SCH_SCREEN*           screen = frame->GetScreen();
        const SCH_SHEET_PATH& sheet = frame->GetCurrentSheet();

        auto add = [&spots]( const VECTOR2D& aPos )
        {
            for( const MARK_SPOT& s : spots )
            {
                if( ( s.center - aPos ).EuclideanNorm() < 1 )
                    return;
            }

            MARK_SPOT spot;
            spot.center = aPos;
            spots.push_back( spot );
        };

        // Un problema de pieza va junto a la pieza; los de señal, sobre sus redes.
        if( aProblem.kind == ISSUE_KIND::PART && !aProblem.nearRef.empty() )
        {
            if( auto pos = FindPart( screen, sheet, wxString::FromUTF8( aProblem.nearRef ),
                                     wxString::FromUTF8( aProblem.nearPad ) ) )
            {
                add( *pos );
                return spots;
            }
        }

        for( const std::string& net : aProblem.nets )
        {
            if( auto pos = FindNet( screen, sheet, wxString::FromUTF8( net ) ) )
                add( *pos );
        }

        if( spots.empty() && !aProblem.nearRef.empty() )
        {
            if( auto pos = FindPart( screen, sheet, wxString::FromUTF8( aProblem.nearRef ),
                                     wxString::FromUTF8( aProblem.nearPad ) ) )
            {
                add( *pos );
            }
        }

        return spots;
    };
}


const bool g_registered = RegisterLocator( wxS( "eeschema" ), &MakeLocator );

} // namespace

} // namespace AI_DOCK
