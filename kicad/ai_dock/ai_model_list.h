/*
 * KiCad AI - paneles nativos de IA para KiCad
 * Copyright (C) 2026 Niko Vanetti y colaboradores
 * SPDX-License-Identifier: GPL-3.0-or-later
 */

#ifndef AI_MODEL_LIST_H
#define AI_MODEL_LIST_H

/**
 * La lista del selector de modelos, sin interfaz: nombres legibles, búsqueda y recientes.
 */

#include <algorithm>
#include <cctype>
#include <iterator>
#include <sstream>
#include <string>
#include <utility>
#include <vector>

namespace AI_DOCK
{

/// Una fila del selector.
struct PICK_ROW
{
    enum class KIND
    {
        HEADER, ///< nombre de un grupo
        MODEL,
        ACTION, ///< conectar un proveedor, olvidar una clave...
        NOTE    ///< un aviso que no se pulsa: cargando, sin conexión
    };

    KIND        kind = KIND::HEADER;
    std::string label = {};
    std::string detail = {};     ///< a la derecha, en gris
    std::string provider = {};
    std::string value = {};      ///< el modelo, o la acción
    bool        current = false; ///< el que está en uso
    bool        toggle = false;  ///< eligiendo cuáles se ven: lleva un interruptor
    bool        off = false;     ///< apagado: no sale en la lista
    bool        logo = false;    ///< delante, el logo de su proveedor
    std::string by = {};         ///< de quién es, en gris junto al nombre
    std::string tag = {};        ///< una etiqueta corta: «Gratis»
    bool        starred = false; ///< de los favoritos
    bool        card = false;    ///< el título de un grupo que se pliega y lleva «…»
    bool        closed = false;  ///< grupo plegado; sus modelos solo salen al buscar

    bool Pickable() const { return kind == KIND::MODEL || kind == KIND::ACTION; }
};


/// «anthropic/claude-opus-5-5» → «Claude Opus 5.5»; «gpt-6.2-sol» → «GPT 6.2 Sol».
inline std::string ModelName( const std::string& aId )
{
    const std::string id = aId.substr( aId.rfind( '/' ) == std::string::npos ? 0 : aId.rfind( '/' ) + 1 );
    std::string       out;
    std::string       word;
    bool              afterNumber = false;

    auto isNumber = []( const std::string& aWord )
    {
        return !aWord.empty() && aWord.size() <= 2
               && std::all_of( aWord.begin(), aWord.end(),
                               []( unsigned char c ) { return std::isdigit( c ); } );
    };

    auto flush = [&]()
    {
        if( word.empty() )
            return;

        const bool number = isNumber( word );

        if( word == "gpt" || word == "glm" || word == "oss" || word == "ai" )
        {
            for( char& c : word )
                c = static_cast<char>( std::toupper( static_cast<unsigned char>( c ) ) );
        }
        else if( word.size() > 2 || !std::isdigit( static_cast<unsigned char>( word.back() ) ) )
        {
            word[0] = static_cast<char>( std::toupper( static_cast<unsigned char>( word[0] ) ) );
        }

        if( !out.empty() )
            out += number && afterNumber ? '.' : ' ';

        out += word;
        afterNumber = number;
        word.clear();
    };

    for( char c : id )
    {
        if( c == '-' || c == '_' || c == ' ' )
            flush();
        else if( c == ':' )
        {
            flush();
            afterNumber = false;
        }
        else
            word += c;
    }

    flush();
    return out.empty() ? aId : out;
}


/// ¿Lo da gratis quien lo sirve? Solo si lo dice su nombre: «qwen/qwen3-coder:free», «glm-5.3-flash-free».
inline bool IsFreeModel( const std::string& aId )
{
    return aId.size() > 5 && ( aId.ends_with( ":free" ) || aId.ends_with( "-free" ) );
}


/// Minúsculas de las letras sin tilde; basta para buscar nombres de modelos.
inline std::string LowerAscii( std::string aText )
{
    for( char& c : aText )
    {
        if( static_cast<unsigned char>( c ) < 128 )
            c = static_cast<char>( std::tolower( static_cast<unsigned char>( c ) ) );
    }

    return aText;
}


/**
 * Las filas que cumplen todas las palabras buscadas. Un grupo que se llama así sale entero; uno
 * sin filas no sale. Buscando, los avisos sobran.
 */
inline std::vector<PICK_ROW> FilterRows( const std::vector<PICK_ROW>& aRows, const std::string& aSearch )
{
    std::vector<std::string> words;
    std::istringstream       in( LowerAscii( aSearch ) );

    for( std::string word; in >> word; )
        words.push_back( word );

    if( words.empty() )
    {
        std::vector<PICK_ROW> open;
        std::copy_if( aRows.begin(), aRows.end(), std::back_inserter( open ),
                      []( const PICK_ROW& row ) { return row.kind == PICK_ROW::KIND::HEADER || !row.closed; } );
        return open;
    }

    std::string typed;

    for( const std::string& word : words )
        typed += ( typed.empty() ? "" : " " ) + word;

    std::vector<PICK_ROW> out;
    const PICK_ROW*       header = nullptr;
    std::vector<std::pair<std::string, std::string>> seen;

    for( const PICK_ROW& row : aRows )
    {
        if( row.kind == PICK_ROW::KIND::HEADER )
        {
            header = &row;
            continue;
        }

        if( !row.Pickable() )
            continue;

        const std::string text = LowerAscii( row.label + ' ' + row.value + ' ' + row.detail + ' ' + row.by + ' ' + row.tag + ' '
                                             + ( header ? header->label : std::string() ) );

        if( !std::all_of( words.begin(), words.end(),
                          [&text]( const std::string& w ) { return text.find( w ) != std::string::npos; } ) )
        {
            continue;
        }

        // Un reciente también está en su grupo: buscando sale una vez.
        const std::pair<std::string, std::string> key( row.provider, row.value );

        if( row.kind == PICK_ROW::KIND::MODEL )
        {
            if( std::find( seen.begin(), seen.end(), key ) != seen.end() )
                continue;

            seen.push_back( key );
        }

        if( header )
        {
            out.push_back( *header );
            out.back().closed = false;
        }

        header = nullptr;

        // «2.5 flash» es Gemini 2.5 Flash antes que Gemini 2.5 Flash Lite.
        const std::string label = LowerAscii( row.label );
        const bool        exact = row.kind == PICK_ROW::KIND::MODEL && label.size() >= typed.size()
                           && label.compare( label.size() - typed.size(), typed.size(), typed ) == 0;
        auto              at = out.end();

        while( exact && std::prev( at )->kind == PICK_ROW::KIND::MODEL )
            --at;

        out.insert( at, row );
    }

    return out;
}


/// Siguiente fila que se puede elegir, hacia abajo (1) o hacia arriba (-1), dando la vuelta.
inline int NextPickable( const std::vector<PICK_ROW>& aRows, int aFrom, int aStep )
{
    const int count = static_cast<int>( aRows.size() );

    for( int i = 1; i <= count; ++i )
    {
        const int at = ( ( aFrom + aStep * i ) % count + count ) % count;

        if( aRows[at].Pickable() )
            return at;
    }

    return -1;
}


using RECENT_MODELS = std::vector<std::pair<std::string, std::string>>;


/// Los últimos modelos usados, primero el más nuevo: «gemini|gemini-4-neon;openai|gpt-6.2-sol».
inline RECENT_MODELS ParseRecents( const std::string& aText )
{
    RECENT_MODELS      out;
    std::istringstream in( aText );

    for( std::string item; std::getline( in, item, ';' ); )
    {
        const size_t bar = item.find( '|' );

        if( bar != std::string::npos && bar > 0 && bar + 1 < item.size() )
            out.emplace_back( item.substr( 0, bar ), item.substr( bar + 1 ) );
    }

    return out;
}


inline std::string SerializeRecents( const RECENT_MODELS& aRecents )
{
    std::string out;

    for( const auto& [provider, model] : aRecents )
        out += ( out.empty() ? "" : ";" ) + provider + '|' + model;

    return out;
}


inline void PushRecent( RECENT_MODELS& aRecents, const std::string& aProvider, const std::string& aModel )
{
    const std::pair<std::string, std::string> item( aProvider, aModel );

    if( aProvider.empty() || aModel.empty() )
        return;

    aRecents.erase( std::remove( aRecents.begin(), aRecents.end(), item ), aRecents.end() );
    aRecents.insert( aRecents.begin(), item );
    aRecents.resize( std::min<size_t>( aRecents.size(), 4 ) );
}


/// Lo pone o lo quita de una lista de modelos; devuelve si quedó puesto.
inline bool ToggleModel( RECENT_MODELS& aList, const std::string& aProvider, const std::string& aModel )
{
    const std::pair<std::string, std::string> item( aProvider, aModel );

    if( std::erase( aList, item ) )
        return false;

    aList.push_back( item );
    return true;
}

} // namespace AI_DOCK

#endif // AI_MODEL_LIST_H
