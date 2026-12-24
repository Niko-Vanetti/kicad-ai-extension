/*
 * KiCad AI - paneles nativos de IA para KiCad
 * Copyright (C) 2026 Niko Vanetti y colaboradores
 * SPDX-License-Identifier: GPL-3.0-or-later
 */

/**
 * @file ai_dock_markdown.h
 * El Markdown de las respuestas de la IA, partido en bloques y en trozos con estilo.
 * Lógica pura, sin interfaz: quien dibuja es ai_rich_text.
 */

#ifndef AI_DOCK_MARKDOWN_H
#define AI_DOCK_MARKDOWN_H

#include <algorithm>
#include <cctype>
#include <functional>
#include <string>
#include <utility>
#include <vector>

namespace AI_DOCK
{

enum TEXT_STYLE : unsigned
{
    STYLE_NORMAL = 0,
    STYLE_BOLD = 1,
    STYLE_ITALIC = 2,
    STYLE_CODE = 4,
    STYLE_LINK = 8
};


/// Un trozo de renglón con un solo estilo.
struct TEXT_RUN
{
    std::string text;
    unsigned    style = STYLE_NORMAL;
    std::string url;        ///< solo en los enlaces

    bool operator==( const TEXT_RUN& ) const = default;
};


using TEXT_RUNS = std::vector<TEXT_RUN>;


/// Añade un trozo; si sigue con el mismo estilo, alarga el último.
inline void AppendRun( TEXT_RUNS& aRuns, const TEXT_RUN& aRun )
{
    if( aRun.text.empty() )
        return;

    if( !aRuns.empty() && aRuns.back().style == aRun.style && aRuns.back().url == aRun.url )
        aRuns.back().text += aRun.text;
    else
        aRuns.push_back( aRun );
}


inline void ParseInline( const std::string& aLine, unsigned aStyle, const std::string& aUrl,
                         TEXT_RUNS& aOut )
{
    auto word = []( char c )
    {
        return std::isalnum( static_cast<unsigned char>( c ) ) || static_cast<unsigned char>( c ) >= 0x80;
    };

    size_t i = 0;

    while( i < aLine.size() )
    {
        const char c = aLine[i];

        if( c == '`' )
        {
            const size_t end = aLine.find( '`', i + 1 );

            if( end != std::string::npos )
            {
                // El código va tal cual, sin buscarle marcas.
                AppendRun( aOut, TEXT_RUN{ aLine.substr( i + 1, end - i - 1 ), aStyle | STYLE_CODE,
                                           aUrl } );
                i = end + 1;
                continue;
            }
        }
        else if( c == '*' )
        {
            size_t n = 1;

            while( n < 3 && i + n < aLine.size() && aLine[i + n] == '*' )
                ++n;

            const std::string mark( n, '*' );
            const size_t      from = i + n;
            const size_t      end = aLine.find( mark, from + 1 );

            // Solo si abre pegada a una palabra: «3 * 4» y «2*3*4» se quedan como están.
            if( from < aLine.size() && aLine[from] != ' ' && ( i == 0 || !word( aLine[i - 1] ) )
                && end != std::string::npos && aLine[end - 1] != ' ' )
            {
                const unsigned style = n == 1 ? STYLE_ITALIC
                                       : n == 2 ? STYLE_BOLD
                                                : STYLE_BOLD | STYLE_ITALIC;
                ParseInline( aLine.substr( from, end - from ), aStyle | style, aUrl, aOut );
                i = end + n;
                continue;
            }
        }
        else if( c == '[' )
        {
            const size_t close = aLine.find( "](", i + 1 );
            const size_t end = close == std::string::npos ? close : aLine.find( ')', close );

            if( end != std::string::npos )
            {
                const std::string url = aLine.substr( close + 2, end - close - 2 );
                const std::string label = aLine.substr( i + 1, close - i - 1 );

                if( url.rfind( "http", 0 ) == 0 )
                {
                    ParseInline( label, aStyle | STYLE_LINK, url, aOut );
                    i = end + 1;
                    continue;
                }

                if( url.rfind( "file:", 0 ) == 0 )
                {
                    ParseInline( label, aStyle, aUrl, aOut );
                    i = end + 1;
                    continue;
                }
            }
        }
        else if( c == 'h' && aUrl.empty() && ( i == 0 || !word( aLine[i - 1] ) )
                 && ( aLine.compare( i, 8, "https://" ) == 0 || aLine.compare( i, 7, "http://" ) == 0 ) )
        {
            size_t end = std::min( aLine.find_first_of( " )>\"`*|", i ), aLine.size() );

            while( end > i && std::string( ".,;:" ).find( aLine[end - 1] ) != std::string::npos )
                --end;      // el punto final es de la frase

            const std::string url = aLine.substr( i, end - i );
            AppendRun( aOut, TEXT_RUN{ url, aStyle | STYLE_LINK, url } );
            i = end;
            continue;
        }

        AppendRun( aOut, TEXT_RUN{ std::string( 1, c ), aStyle, aUrl } );
        ++i;
    }
}


/// Un renglón partido por su estilo: **negrita**, *cursiva*, `código` y enlaces.
inline TEXT_RUNS InlineRuns( const std::string& aLine, unsigned aStyle = STYLE_NORMAL )
{
    TEXT_RUNS runs;
    ParseInline( aLine, aStyle, std::string(), runs );
    return runs;
}


inline std::string RunsText( const TEXT_RUNS& aRuns )
{
    std::string text;

    for( const TEXT_RUN& run : aRuns )
        text += run.text;

    return text;
}


struct TEXT_BLOCK
{
    enum class KIND
    {
        TEXT,
        HEADING,
        ITEM,       ///< punto de una lista; sin marca, sigue el punto anterior
        QUOTE,
        CODE,
        TABLE,
        RULE
    };

    KIND                                kind = KIND::TEXT;
    int                                 level = 0;      ///< del título (1 a 6) o de la sangría
    std::string                         marker = {};    ///< «•» o «3.»
    TEXT_RUNS                           runs = {};
    std::vector<std::string>            code = {};      ///< renglones, tal cual
    std::vector<std::vector<TEXT_RUNS>> table = {};     ///< filas de celdas
    bool                                header = false; ///< la primera fila es el encabezado
    bool                                apart = false;  ///< venía separado por un renglón vacío
};


/// Las celdas de una fila de tabla. Una barra dentro de `código` no separa.
inline std::vector<std::string> TableCells( const std::string& aRow )
{
    std::vector<std::string> cells( 1 );
    bool                     code = false;

    for( size_t i = 1; i < aRow.size(); ++i )
    {
        if( aRow[i] == '\\' && i + 1 < aRow.size() && aRow[i + 1] == '|' )
        {
            cells.back() += '|';
            ++i;
            continue;
        }

        if( aRow[i] == '`' )
            code = !code && aRow.find( '`', i + 1 ) != std::string::npos;

        if( aRow[i] == '|' && !code )
            cells.emplace_back();
        else
            cells.back() += aRow[i];
    }

    for( std::string& cell : cells )
    {
        const size_t a = cell.find_first_not_of( ' ' );
        cell = a == std::string::npos ? std::string()
                                      : cell.substr( a, cell.find_last_not_of( ' ' ) - a + 1 );
    }

    if( cells.size() > 1 && cells.back().empty() )
        cells.pop_back();       // la barra que cierra la fila

    return cells;
}


/// El texto de la IA en bloques. Un bloque de código sin cerrar llega hasta el final.
inline std::vector<TEXT_BLOCK> MarkdownBlocks( const std::string& aText )
{
    using KIND = TEXT_BLOCK::KIND;

    std::vector<TEXT_BLOCK> blocks;
    bool                    code = false;
    bool                    apart = false;
    size_t                  fence = 0;      // sangría del bloque de código
    size_t                  pos = 0;

    auto add = [&]( KIND aKind ) -> TEXT_BLOCK&
    {
        TEXT_BLOCK block;
        block.kind = aKind;
        block.apart = apart && !blocks.empty();
        apart = false;
        blocks.push_back( std::move( block ) );
        return blocks.back();
    };

    while( pos < aText.size() )
    {
        const size_t eol = std::min( aText.find( '\n', pos ), aText.size() );
        std::string  line = aText.substr( pos, eol - pos );
        pos = eol + 1;

        while( !line.empty() && ( line.back() == '\r' || ( !code && line.back() == ' ' ) ) )
            line.pop_back();

        for( size_t tab = line.find( '\t' ); tab != std::string::npos; tab = line.find( '\t' ) )
            line.replace( tab, 1, "    " );

        const size_t      indent = std::min( line.find_first_not_of( ' ' ), line.size() );
        const std::string body = line.substr( indent );

        if( body.rfind( "```", 0 ) == 0 )
        {
            code = !code;
            fence = indent;

            if( code )
                add( KIND::CODE );

            continue;
        }

        if( code )
        {
            blocks.back().code.push_back( line.substr( std::min( indent, fence ) ) );
            continue;
        }

        if( body.empty() )
        {
            apart = true;
            continue;
        }

        const size_t hashes = std::min( body.find_first_not_of( '#' ), body.size() );
        const size_t digits = std::min( body.find_first_not_of( "0123456789" ), body.size() );
        const int    level = static_cast<int>( std::min<size_t>( indent / 2, 4 ) );

        if( hashes > 0 && hashes <= 6 && hashes < body.size() && body[hashes] == ' ' )
        {
            TEXT_BLOCK& block = add( KIND::HEADING );
            block.level = static_cast<int>( hashes );
            block.runs = InlineRuns( body.substr( hashes + 1 ), STYLE_BOLD );
        }
        else if( body.size() >= 3 && body.find_first_not_of( body[0] ) == std::string::npos
                 && ( body[0] == '-' || body[0] == '*' || body[0] == '_' ) )
        {
            add( KIND::RULE );
        }
        else if( body.rfind( "- ", 0 ) == 0 || body.rfind( "* ", 0 ) == 0 || body.rfind( "+ ", 0 ) == 0 )
        {
            TEXT_BLOCK& block = add( KIND::ITEM );
            block.level = level;
            block.marker = "•";
            block.runs = InlineRuns( body.substr( 2 ) );
        }
        else if( digits > 0 && digits <= 3 && digits + 1 < body.size()
                 && ( body[digits] == '.' || body[digits] == ')' ) && body[digits + 1] == ' ' )
        {
            TEXT_BLOCK& block = add( KIND::ITEM );
            block.level = level;
            block.marker = body.substr( 0, digits + 1 );
            block.runs = InlineRuns( body.substr( digits + 2 ) );
        }
        else if( body[0] == '>' )
        {
            add( KIND::QUOTE ).runs = InlineRuns( body.substr( body.size() > 1 && body[1] == ' ' ? 2 : 1 ) );
        }
        else if( body.size() > 2 && body[0] == '|' && body.find( '|', 1 ) != std::string::npos )
        {
            if( blocks.empty() || blocks.back().kind != KIND::TABLE || apart )
                add( KIND::TABLE );

            TEXT_BLOCK& block = blocks.back();

            if( body.find_first_not_of( "|-: " ) == std::string::npos )
            {
                block.header = block.table.size() == 1;
                continue;
            }

            block.table.emplace_back();

            for( const std::string& cell : TableCells( body ) )
                block.table.back().push_back( InlineRuns( cell ) );
        }
        else if( indent >= 2 && !blocks.empty() && blocks.back().kind == KIND::ITEM )
        {
            const int   same = blocks.back().level;
            TEXT_BLOCK& block = add( KIND::ITEM );
            block.level = same;
            block.runs = InlineRuns( body );
        }
        else
        {
            add( KIND::TEXT ).runs = InlineRuns( body );
        }
    }

    return blocks;
}


/**
 * El texto que todavía está llegando, con su última marca cerrada: «**Tensi» ya se ve en negrita
 * en vez de enseñar los asteriscos hasta que llegue el cierre.
 */
inline std::string CloseMarks( std::string aText )
{
    size_t       fences = 0;
    const size_t last = aText.rfind( '\n' ) == std::string::npos ? 0 : aText.rfind( '\n' ) + 1;

    for( size_t at = aText.find( "```" ); at != std::string::npos; at = aText.find( "```", at + 3 ) )
        ++fences;

    if( fences % 2 )
        return aText;

    bool code = false;
    bool bold = false;

    for( size_t i = last; i < aText.size(); ++i )
    {
        if( aText[i] == '`' )
        {
            code = !code;
        }
        else if( !code && aText.compare( i, 2, "**" ) == 0 )
        {
            bold = !bold;
            ++i;
        }
    }

    for( const auto& [open, mark] : { std::pair<bool, std::string>( code, "`" ),
                                      std::pair<bool, std::string>( bold, "**" ) } )
    {
        if( !open )
            continue;

        // Recién abierta, sin nada dentro: todavía no se enseña.
        if( aText.size() >= mark.size() && aText.compare( aText.size() - mark.size(), mark.size(), mark ) == 0 )
            aText.resize( aText.size() - mark.size() );
        else
            aText += mark;
    }

    return aText;
}


/// Ancho de un texto en un estilo.
using MEASURE_RUN = std::function<double( const std::string&, unsigned )>;


/// Un renglón ya partido, con lo que lo separaba del anterior (un espacio, o nada si se cortó
/// una palabra).
struct RUN_LINE
{
    TEXT_RUNS   runs = {};
    std::string gap = {};
};


/// Parte los trozos en renglones de aMaxWidth, por palabras; la que no cabe sola, por letras.
inline std::vector<RUN_LINE> WrapRuns( const TEXT_RUNS& aRuns, double aMaxWidth,
                                       const MEASURE_RUN& aMeasure )
{
    // Una palabra puede llevar varios estilos: «**U1**:».
    struct WORD
    {
        TEXT_RUNS pieces;
        TEXT_RUN  space;    // el espacio que la precede, con su estilo
    };

    std::vector<WORD> words( 1 );

    for( const TEXT_RUN& run : aRuns )
    {
        size_t pos = 0;

        while( pos < run.text.size() )
        {
            if( run.text[pos] == ' ' )
            {
                if( !words.back().pieces.empty() )
                    words.emplace_back();

                words.back().space = TEXT_RUN{ " ", run.style, run.url };
                ++pos;
                continue;
            }

            const size_t end = std::min( run.text.find( ' ', pos ), run.text.size() );
            words.back().pieces.push_back( TEXT_RUN{ run.text.substr( pos, end - pos ), run.style, run.url } );
            pos = end;
        }
    }

    std::vector<RUN_LINE> lines( 1 );
    double                width = 0;

    for( const WORD& word : words )
    {
        double wide = 0;

        for( const TEXT_RUN& piece : word.pieces )
            wide += aMeasure( piece.text, piece.style );

        if( word.pieces.empty() )
            continue;

        if( !lines.back().runs.empty() )
        {
            const double space = word.space.text.empty() ? 0 : aMeasure( " ", word.space.style );

            if( width + space + wide <= aMaxWidth )
            {
                AppendRun( lines.back().runs, word.space );
                width += space;
            }
            else
            {
                lines.push_back( RUN_LINE{ {}, " " } );
                width = 0;
            }
        }

        if( width + wide <= aMaxWidth )
        {
            for( const TEXT_RUN& piece : word.pieces )
                AppendRun( lines.back().runs, piece );

            width += wide;
            continue;
        }

        for( const TEXT_RUN& piece : word.pieces )
        {
            size_t i = 0;

            while( i < piece.text.size() )
            {
                size_t next = i + 1;

                while( next < piece.text.size()
                       && ( static_cast<unsigned char>( piece.text[next] ) & 0xC0 ) == 0x80 )
                    ++next;

                const std::string letter = piece.text.substr( i, next - i );
                const double      w = aMeasure( letter, piece.style );

                if( width + w > aMaxWidth && !lines.back().runs.empty() )
                {
                    lines.push_back( RUN_LINE() );
                    width = 0;
                }

                AppendRun( lines.back().runs, TEXT_RUN{ letter, piece.style, piece.url } );
                width += w;
                i = next;
            }
        }
    }

    return lines;
}


/// Un renglón de código en trozos de aColumns letras como mucho, cortado por un espacio si lo hay
/// en su segunda mitad.
inline std::vector<std::string> ChopCode( const std::string& aLine, size_t aColumns )
{
    std::vector<std::string> out;
    const size_t             columns = std::max<size_t>( aColumns, 1 );
    size_t                   begin = 0;
    size_t                   count = 0;
    size_t                   space = 0;     // tras el último espacio que sirve para cortar

    for( size_t i = 0; i < aLine.size(); ++i )
    {
        if( ( static_cast<unsigned char>( aLine[i] ) & 0xC0 ) == 0x80 )
            continue;

        if( count == columns )
        {
            const size_t cut = space > begin ? space : i;
            out.push_back( aLine.substr( begin, cut - begin ) );
            count = 0;

            for( size_t k = cut; k < i; ++k )
                count += ( static_cast<unsigned char>( aLine[k] ) & 0xC0 ) != 0x80;

            begin = cut;
        }

        ++count;

        if( aLine[i] == ' ' && 2 * count > columns )
            space = i + 1;
    }

    out.push_back( aLine.substr( begin ) );
    return out;
}


/**
 * Reparte aAvailable entre las columnas de una tabla. Si todas caben, cada una lleva lo suyo; si no,
 * las estrechas se quedan como están y las anchas se reparten lo que sobra.
 */
inline std::vector<double> ColumnWidths( std::vector<double> aNatural, double aAvailable )
{
    std::vector<bool> fixed( aNatural.size(), false );
    double            left = aAvailable;
    size_t            open = aNatural.size();
    bool              again = true;

    while( again && open > 0 )
    {
        again = false;

        const double share = left / static_cast<double>( open );

        for( size_t i = 0; i < aNatural.size(); ++i )
        {
            if( !fixed[i] && aNatural[i] <= share )
            {
                fixed[i] = true;
                left -= aNatural[i];
                --open;
                again = true;
            }
        }
    }

    for( size_t i = 0; i < aNatural.size(); ++i )
    {
        if( !fixed[i] )
            aNatural[i] = std::max( 1.0, left / static_cast<double>( open ) );
    }

    return aNatural;
}

} // namespace AI_DOCK

#endif // AI_DOCK_MARKDOWN_H
