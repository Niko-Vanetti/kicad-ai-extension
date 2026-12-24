/*
 * KiCad AI - paneles nativos de IA para KiCad
 * Copyright (C) 2026 Niko Vanetti y colaboradores
 * SPDX-License-Identifier: GPL-3.0-or-later
 */

#include "ai_rich_text.h"
#include "ai_dock_theme.h"

#include <algorithm>
#include <cmath>

#include <wx/brush.h>
#include <wx/pen.h>
#include <wx/window.h>

namespace AI_DOCK
{

namespace
{

/// Aire a cada lado del `código` en medio de una frase.
constexpr int CHIP_PAD = 3;


wxString W( const std::string& aText )
{
    return wxString::FromUTF8( aText );
}


std::string U( const wxString& aText )
{
    return std::string( aText.ToUTF8() );
}

} // namespace


// ---------------------------------------------------------------- RICH_FONTS

bool RICH_FONTS::Check()
{
    m_gc.reset();

    const wxString stamp = THEME::Get().Font().GetNativeFontInfoDesc()
                           + wxString::Format( wxS( "@%d" ), m_window->FromDIP( 1000 ) );

    if( stamp == m_stamp )
        return false;

    m_stamp = stamp;
    m_faces.clear();
    return true;
}


wxGraphicsContext* RICH_FONTS::Gc()
{
    if( !m_gc )
        m_gc.reset( wxGraphicsContext::Create( m_window ) );

    return m_gc.get();
}


int RICH_FONTS::Dip( int aValue ) const
{
    return m_window->FromDIP( aValue );
}


const RICH_FONTS::FACE& RICH_FONTS::Face( unsigned aStyle, int aSize, const wxColour& aColour )
{
    const auto key = std::make_tuple( aStyle & ( STYLE_BOLD | STYLE_ITALIC | STYLE_CODE ), aSize,
                                      aColour.GetRGB() );

    if( auto it = m_faces.find( key ); it != m_faces.end() )
        return it->second;

    const THEME& theme = THEME::Get();
    wxFont       font = ( aStyle & STYLE_CODE ) ? theme.MonoFont() : theme.Font();
    double       scale = aSize == 1 ? 1.32 : aSize == 2 ? 1.18 : aSize == 3 ? 1.06 : 1.0;

    if( aStyle & STYLE_CODE )
    {
#ifdef __WXMSW__
        font.SetFaceName( wxS( "Consolas" ) );
#endif
        scale *= 0.96;
    }

    if( aStyle & STYLE_BOLD )
        font.SetWeight( wxFONTWEIGHT_BOLD );      // GDI+ no tiene término medio

    if( aStyle & STYLE_ITALIC )
        font.SetStyle( wxFONTSTYLE_ITALIC );

    font.SetFractionalPointSize( font.GetFractionalPointSize() * scale );

    FACE   face;
    double width = 0, descent = 0;
    face.font = Gc()->CreateFont( font, aColour );
    Gc()->SetFont( face.font );
    Gc()->GetTextExtent( wxS( "Ág" ), &width, &face.height, &descent );
    face.ascent = face.height - descent;
    return m_faces.emplace( key, std::move( face ) ).first->second;
}


double RICH_FONTS::Measure( const wxString& aText, unsigned aStyle, int aSize )
{
    double width = 0, height = 0;
    Gc()->SetFont( Face( aStyle, aSize, THEME::Get().Text() ).font );
    Gc()->GetTextExtent( aText, &width, &height );
    return width;
}


// ---------------------------------------------------------------- RICH_TEXT

RICH_TEXT::ROW RICH_TEXT::makeRow( RICH_FONTS& aFonts, const TEXT_RUNS& aRuns, double aX, int aY,
                                   int aSize, bool aCode ) const
{
    ROW                     row;
    row.code = aCode;
    const RICH_FONTS::FACE& base = aFonts.Face( STYLE_NORMAL, aSize, THEME::Get().Text() );
    double                  x = 0;
    double                  below = base.height - base.ascent;

    row.x = aX;
    row.y = aY;
    row.size = aSize;
    row.ascent = base.ascent;

    for( const TEXT_RUN& run : aRuns )
    {
        const RICH_FONTS::FACE& face = aFonts.Face( run.style, aSize, THEME::Get().Text() );
        const wxString          text = W( run.text );
        SEGMENT                 segment;
        const int               pad = ( run.style & STYLE_CODE ) && !aCode ? aFonts.Dip( CHIP_PAD ) : 0;

        segment.from = row.text.length();
        segment.len = text.length();
        segment.x = x + pad;
        segment.width = aFonts.Measure( text, run.style, aSize );
        segment.style = run.style;
        segment.url = run.url;
        x += segment.width + 2 * pad;
        row.text += text;
        row.ascent = std::max( row.ascent, face.ascent );
        below = std::max( below, face.height - face.ascent );
        row.segments.push_back( std::move( segment ) );
    }

    row.height = static_cast<int>( std::ceil( row.ascent + below ) ) + aFonts.Dip( 3 );
    return row;
}


int RICH_TEXT::place( RICH_FONTS& aFonts, const TEXT_RUNS& aRuns, double aX, int aY, double aWidth,
                      int aSize, const wxString& aGap, bool aQuiet )
{
    const MEASURE_RUN measure = [&]( const std::string& aText, unsigned aStyle )
    {
        const bool chip = ( aStyle & STYLE_CODE ) && aText != " ";
        return aFonts.Measure( W( aText ), aStyle, aSize ) + ( chip ? 2 * aFonts.Dip( CHIP_PAD ) : 0 );
    };

    int  y = aY;
    bool first = true;

    for( const RUN_LINE& line : WrapRuns( aRuns, aWidth, measure ) )
    {
        ROW row = makeRow( aFonts, line.runs, aX, y, aSize );
        row.gap = first ? aGap : W( line.gap );
        row.quiet = aQuiet;
        first = false;
        y += row.height;
        m_rows.push_back( std::move( row ) );
    }

    return y - aY;
}


int RICH_TEXT::placeTable( RICH_FONTS& aFonts, const TEXT_BLOCK& aBlock, int aY, int aWidth,
                           const wxString& aGap )
{
    const int padX = aFonts.Dip( 8 );
    const int padY = aFonts.Dip( 4 );
    size_t    columns = 0;

    for( const auto& cells : aBlock.table )
        columns = std::max( columns, cells.size() );

    if( columns == 0 )
        return 0;

    std::vector<double> natural( columns, 0 );

    auto runsOf = [&]( size_t aRow, size_t aColumn )
    {
        TEXT_RUNS runs = aBlock.table[aRow][aColumn];

        for( TEXT_RUN& run : runs )
            run.style |= aBlock.header && aRow == 0 ? STYLE_BOLD : STYLE_NORMAL;

        return runs;
    };

    for( size_t r = 0; r < aBlock.table.size(); ++r )
    {
        for( size_t c = 0; c < aBlock.table[r].size(); ++c )
        {
            double wide = 1;

            for( const TEXT_RUN& run : runsOf( r, c ) )
                wide += aFonts.Measure( W( run.text ), run.style, 0 )
                        + ( run.style & STYLE_CODE ? 2 * aFonts.Dip( CHIP_PAD ) * ( 1 + std::count( run.text.begin(), run.text.end(), ' ' ) ) : 0 );

            natural[c] = std::max( natural[c], std::ceil( wide ) );
        }
    }

    const std::vector<double> widths = ColumnWidths(
            natural, aWidth - 2.0 * padX * static_cast<double>( columns ) );
    double total = 0;

    for( const double width : widths )
        total += width + 2 * padX;

    const int    wide = std::min( aWidth, static_cast<int>( std::ceil( total ) ) );
    const size_t panel = m_shapes.size();
    int          y = aY;

    m_shapes.push_back( { SHAPE::KIND::PANEL, wxRect() } );

    for( size_t r = 0; r < aBlock.table.size(); ++r )
    {
        double x = 0;
        int    tall = 0;

        for( size_t c = 0; c < aBlock.table[r].size(); ++c )
        {
            const wxString gap = c ? wxString( wxS( "\t" ) ) : r ? wxString( wxS( "\n" ) ) : aGap;
            tall = std::max( tall, place( aFonts, runsOf( r, c ), x + padX, y + padY, widths[c], 0, gap ) );
            x += widths[c] + 2 * padX;
        }

        tall += 2 * padY;

        if( r == 0 && aBlock.header )
            m_shapes.push_back( { SHAPE::KIND::HEAD, wxRect( 0, y, wide, tall ) } );

        y += tall;

        if( r + 1 < aBlock.table.size() )
            m_shapes.push_back( { SHAPE::KIND::LINE, wxRect( 0, y, wide, 1 ) } );
    }

    m_shapes[panel].rect = wxRect( 0, aY, wide, y - aY );
    return y - aY;
}


RICH_TEXT RICH_TEXT::Markdown( RICH_FONTS& aFonts, const wxString& aText, int aWidth, bool aPartial )
{
    using KIND = TEXT_BLOCK::KIND;

    RICH_TEXT  out;
    const auto blocks = MarkdownBlocks( aPartial ? CloseMarks( U( aText ) ) : U( aText ) );
    int        y = 0;
    int        itemIndent = 0;

    out.m_width = aWidth;

    for( size_t i = 0; i < blocks.size(); ++i )
    {
        const TEXT_BLOCK& block = blocks[i];
        const bool        boxed = block.kind == KIND::CODE || block.kind == KIND::TABLE;
        wxString          gap = block.apart ? wxString( wxS( "\n\n" ) ) : wxString( wxS( "\n" ) );

        if( i > 0 )
        {
            const KIND before = blocks[i - 1].kind;
            const bool afterBox = before == KIND::CODE || before == KIND::TABLE;

            // Una lista con renglones vacíos entre sus puntos sigue siendo una lista.
            y += aFonts.Dip( block.kind == KIND::HEADING                              ? 14
                             : boxed || afterBox || before == KIND::RULE              ? 9
                             : block.kind == KIND::RULE                               ? 10
                             : before == KIND::HEADING                                ? 4
                             : block.kind == KIND::ITEM && before == KIND::ITEM       ? 4
                             : block.apart || block.kind == KIND::ITEM || before == KIND::ITEM ? 9
                                                                                      : 3 );
        }
        else
        {
            gap.clear();
        }

        switch( block.kind )
        {
        case KIND::TEXT:
            y += out.place( aFonts, block.runs, 0, y, aWidth, 0, gap );
            break;

        case KIND::HEADING:
            y += out.place( aFonts, block.runs, 0, y, aWidth, std::min( block.level, 3 ), gap );
            break;

        case KIND::QUOTE:
        {
            const int tall = out.place( aFonts, block.runs, aFonts.Dip( 12 ), y,
                                        aWidth - aFonts.Dip( 12 ), 0, gap, true );
            out.m_shapes.push_back( { SHAPE::KIND::BAR, wxRect( 0, y, aFonts.Dip( 3 ), tall ) } );
            y += tall;
            break;
        }

        case KIND::ITEM:
        {
            const int step = std::min( block.level * aFonts.Dip( 16 ), aWidth / 3 );

            if( !block.marker.empty() )
            {
                // Las cifras de «9.» y «10.» dejan el texto en la misma columna.
                const TEXT_RUNS marker{ TEXT_RUN{ block.marker, STYLE_NORMAL, "" } };
                ROW             row = out.makeRow( aFonts, marker, step + aFonts.Dip( 2 ), y, 0 );
                itemIndent = step
                             + std::max( aFonts.Dip( block.marker == "•" ? 16 : 22 ),
                                         static_cast<int>( row.segments[0].width ) + aFonts.Dip( 8 ) );
                row.gap = gap + wxString( wxS( ' ' ), block.level * 2 );
                out.m_rows.push_back( std::move( row ) );
                gap = wxS( " " );
            }

            y += out.place( aFonts, block.runs, itemIndent, y, aWidth - itemIndent, 0, gap );
            break;
        }

        case KIND::RULE:
            out.m_shapes.push_back( { SHAPE::KIND::LINE, wxRect( 0, y, aWidth, 1 ) } );
            y += 1;
            break;

        case KIND::TABLE:
            y += out.placeTable( aFonts, block, y, aWidth, gap );
            break;

        case KIND::CODE:
        {
            const int    pad = aFonts.Dip( 9 );
            const double letter = std::max( 1.0, aFonts.Measure( wxS( "0000000000" ), STYLE_CODE, 0 ) / 10 );
            const size_t columns = static_cast<size_t>( std::max( 1.0, ( aWidth - 2 * pad ) / letter ) );
            const int    top = y;

            y += pad - aFonts.Dip( 2 );

            for( const std::string& line : block.code )
            {
                for( const std::string& piece : ChopCode( line, columns ) )
                {
                    ROW row = out.makeRow( aFonts, { TEXT_RUN{ piece, STYLE_CODE, "" } }, pad, y, 0, true );
                    row.gap = gap;
                    gap.clear();
                    y += row.height;
                    out.m_rows.push_back( std::move( row ) );
                }

                gap = wxS( "\n" );
            }

            y += pad - aFonts.Dip( 2 );
            out.m_shapes.push_back( { SHAPE::KIND::PANEL, wxRect( 0, top, aWidth, y - top ) } );
            break;
        }
        }
    }

    out.m_height = y;
    return out;
}


RICH_TEXT RICH_TEXT::Plain( RICH_FONTS& aFonts, const wxString& aText, int aWidth )
{
    RICH_TEXT         out;
    const std::string text = U( aText );

    const std::vector<std::string> lines = WrapText( text, aWidth,
            [&]( const std::string& aLine )
            {
                return static_cast<int>( std::ceil( aFonts.Measure( W( aLine ), STYLE_NORMAL, 0 ) ) );
            } );
    const std::vector<std::string> gaps = WrapGaps( text, lines );

    out.m_width = 0;

    for( size_t i = 0; i < lines.size(); ++i )
    {
        ROW row = out.makeRow( aFonts, { TEXT_RUN{ lines[i], STYLE_NORMAL, "" } }, 0, out.m_height, 0 );
        row.gap = W( gaps[i] );
        out.m_height += row.height;
        out.m_width = std::max( out.m_width, static_cast<int>( std::ceil( row.segments[0].width ) ) );
        out.m_rows.push_back( std::move( row ) );
    }

    return out;
}


void RICH_TEXT::Paint( RICH_FONTS& aFonts, wxGraphicsContext* aGc, const wxPoint& aOrigin,
                       const wxColour& aColour ) const
{
    const THEME& theme = THEME::Get();

    for( const SHAPE& shape : m_shapes )
    {
        const wxRect2DDouble box( aOrigin.x + shape.rect.x, aOrigin.y + shape.rect.y, shape.rect.width,
                                  shape.rect.height );

        switch( shape.kind )
        {
        case SHAPE::KIND::PANEL:
            FillRoundRect( aGc, box, aFonts.Dip( 7 ), theme.Bg1(), theme.Line() );
            break;

        case SHAPE::KIND::HEAD:
            // Por dentro del borde, para no taparlo.
            FillRoundRect( aGc, wxRect2DDouble( box.m_x + 1, box.m_y + 1, box.m_width - 2, box.m_height - 1 ),
                           aFonts.Dip( 6 ), theme.Bg3() );
            break;

        case SHAPE::KIND::LINE:
            aGc->SetPen( *wxTRANSPARENT_PEN );
            aGc->SetBrush( wxBrush( theme.Line() ) );
            aGc->DrawRectangle( box.m_x, box.m_y, box.m_width, box.m_height );
            break;

        case SHAPE::KIND::BAR:
            aGc->SetPen( *wxTRANSPARENT_PEN );
            aGc->SetBrush( wxBrush( theme.Accent() ) );
            aGc->DrawRectangle( box.m_x, box.m_y, box.m_width, box.m_height );
            break;
        }
    }

    for( const ROW& row : m_rows )
    {
        for( const SEGMENT& segment : row.segments )
        {
            const wxColour colour = ( segment.style & STYLE_LINK ) ? theme.Accent()
                                    : row.quiet                    ? theme.Muted()
                                                                   : aColour;
            const RICH_FONTS::FACE& face = aFonts.Face( segment.style, row.size, colour );
            const double            x = aOrigin.x + row.x + segment.x;
            const double            y = aOrigin.y + row.y + row.ascent - face.ascent;

            // Fondo suave para el código en medio de una frase; en su bloque ya hay uno.
            if( ( segment.style & STYLE_CODE ) && !row.code )
                FillRoundRect( aGc, wxRect2DDouble( x - aFonts.Dip( CHIP_PAD ), y,
                                               segment.width + 2 * aFonts.Dip( CHIP_PAD ), face.height ),
                               aFonts.Dip( 3 ), theme.Bg3() );

            aGc->SetFont( face.font );
            aGc->DrawText( row.text.Mid( segment.from, segment.len ), x, y );
        }
    }
}


double RICH_TEXT::columnX( RICH_FONTS& aFonts, const ROW& aRow, size_t aCol ) const
{
    double x = 0;

    for( const SEGMENT& segment : aRow.segments )
    {
        if( aCol >= segment.from + segment.len )
        {
            x = segment.x + segment.width;
            continue;
        }

        if( aCol > segment.from )
            x = segment.x + aFonts.Measure( aRow.text.Mid( segment.from, aCol - segment.from ), segment.style, aRow.size );
        else
            x = segment.x;

        break;
    }

    return x;
}


void RICH_TEXT::PaintRange( RICH_FONTS& aFonts, wxGraphicsContext* aGc, const wxPoint& aOrigin,
                            size_t aRow, size_t aFrom, size_t aTo ) const
{
    const ROW&   row = m_rows[aRow];
    const double x0 = columnX( aFonts, row, aFrom );
    const double x1 = columnX( aFonts, row, aTo );

    if( x1 > x0 )
        aGc->DrawRectangle( aOrigin.x + row.x + x0, aOrigin.y + row.y, x1 - x0, row.height );
}


RICH_TEXT::SPOT RICH_TEXT::SpotAt( RICH_FONTS& aFonts, const wxPoint& aPos ) const
{
    SPOT   spot;
    double best = 1e18;

    // Manda la altura; entre los renglones de una misma altura (las celdas de una tabla, la marca
    // de una lista y su texto), el más cercano a lo ancho.
    for( size_t i = 0; i < m_rows.size(); ++i )
    {
        const ROW&   row = m_rows[i];
        const double wide = row.segments.empty() ? 0 : row.segments.back().x + row.segments.back().width;
        const double dy = std::max( { 0, row.y - aPos.y, aPos.y - ( row.y + row.height - 1 ) } );
        const double dx = std::max( { 0.0, row.x - aPos.x, aPos.x - ( row.x + wide ) } );

        if( const double away = dy * 10000 + dx; away < best )
        {
            best = away;
            spot.row = i;
        }
    }

    if( m_rows.empty() )
        return spot;

    const ROW&   row = m_rows[spot.row];
    const double x = aPos.x - row.x;
    spot.col = row.text.length();

    for( const SEGMENT& segment : row.segments )
    {
        if( x >= segment.x + segment.width )
            continue;

        wxArrayDouble widths;
        aFonts.Gc()->SetFont( aFonts.Face( segment.style, row.size, THEME::Get().Text() ).font );
        aFonts.Gc()->GetPartialTextExtents( row.text.Mid( segment.from, segment.len ), widths );

        for( size_t c = 0; c < widths.size(); ++c )
        {
            if( x - segment.x < ( ( c ? widths[c - 1] : 0 ) + widths[c] ) / 2 )
            {
                spot.col = segment.from + c;
                return spot;
            }
        }

        spot.col = segment.from + segment.len;
        return spot;
    }

    return spot;
}


std::string RICH_TEXT::LinkAt( const wxPoint& aPos ) const
{
    for( const ROW& row : m_rows )
    {
        if( aPos.y < row.y || aPos.y >= row.y + row.height )
            continue;

        for( const SEGMENT& segment : row.segments )
        {
            const double x = aPos.x - row.x - segment.x;

            if( !segment.url.empty() && x >= 0 && x < segment.width )
                return segment.url;
        }
    }

    return std::string();
}

} // namespace AI_DOCK
