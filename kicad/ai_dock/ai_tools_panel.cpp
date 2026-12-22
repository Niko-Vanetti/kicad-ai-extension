/*
 * KiCad AI - paneles nativos de IA para KiCad
 * Copyright (C) 2026 Niko Vanetti y colaboradores
 * SPDX-License-Identifier: GPL-3.0-or-later
 */

#include "ai_tools_panel.h"
#include "ai_components_page.h"
#include "ai_fab_page.h"
#include "ai_firmware_page.h"
#include "ai_modules_page.h"
#include "ai_dock_logic.h"
#include "ai_engine.h"

#include <algorithm>
#include <memory>
#include <set>

#include <eda_base_frame.h>
#include <project.h>

#include <json_common.h>   // no <nlohmann/json.hpp>: en Windows kicommon.dll ya exporta esas plantillas

#include <wx/dcbuffer.h>
#include <wx/dcscreen.h>
#include <wx/filename.h>
#include <wx/menu.h>
#include <wx/simplebook.h>
#include <wx/sizer.h>
#include <wx/stattext.h>
#include <wx/stdpaths.h>

namespace AI_DOCK
{

namespace
{

/// Columna con título de sección y una lista que muestra un texto mientras está vacía.
wxPanel* MakeColumn( wxWindow* aParent, const wxString& aTitle, const wxString& aEmpty, int aWidth,
                     ROW_LIST** aList, FLAT_BUTTON** aAction = nullptr,
                     const wxString& aActionLabel = wxEmptyString )
{
    const THEME& theme = THEME::Get();
    wxPanel*     col = new wxPanel( aParent );
    col->SetBackgroundColour( theme.Bg0() );

    wxBoxSizer* head = new wxBoxSizer( wxHORIZONTAL );
    head->Add( MakeSectionLabel( col, aTitle ), 0, wxALIGN_CENTER_VERTICAL );
    head->AddStretchSpacer();

    if( aAction )
    {
        *aAction = new FLAT_BUTTON( col, wxID_ANY, aActionLabel, FLAT_BUTTON::KIND::GHOST );
        head->Add( *aAction, 0, wxALIGN_CENTER_VERTICAL );
    }

    *aList = new ROW_LIST( col, aEmpty );

    wxBoxSizer* vs = new wxBoxSizer( wxVERTICAL );
    vs->Add( head, 0, wxEXPAND | wxBOTTOM, col->FromDIP( 6 ) );
    vs->Add( *aList, 1, wxEXPAND );
    col->SetSizer( vs );
    col->SetMinSize( wxSize( aWidth, -1 ) );
    return col;
}


/// Lee la respuesta «simulation» del motor.
SIM_RESULT ParseSimulation( const nlohmann::json& aJson )
{
    SIM_RESULT r;
    r.kind = aJson.value( "kind", "" );
    r.analysis = aJson.value( "analysis", "" );
    r.title = aJson.value( "title", "" );
    r.bench = aJson.value( "bench", "" );

    if( const auto it = aJson.find( "x" ); it != aJson.end() && it->is_object() )
    {
        r.xName = it->value( "name", "" );
        r.xUnit = it->value( "unit", "" );
        r.xLog = it->value( "log", false );
    }

    auto numbers = []( const nlohmann::json& aArray )
    {
        std::vector<double> out;

        if( aArray.is_array() )
        {
            out.reserve( aArray.size() );

            for( const nlohmann::json& v : aArray )
                out.push_back( v.is_number() ? v.get<double>() : std::nan( "" ) );
        }

        return out;
    };

    for( const nlohmann::json& t : aJson.value( "traces", nlohmann::json::array() ) )
    {
        SIM_TRACE trace;
        trace.name = t.value( "name", "" );
        trace.unit = t.value( "unit", "" );
        trace.x = numbers( t.value( "x", nlohmann::json::array() ) );
        trace.y = numbers( t.value( "y", nlohmann::json::array() ) );
        r.traces.push_back( std::move( trace ) );
    }

    for( const nlohmann::json& v : aJson.value( "values", nlohmann::json::array() ) )
    {
        SIM_VALUE value;
        value.name = v.value( "name", "" );
        value.unit = v.value( "unit", "" );
        value.value = v.value( "value", 0.0 );
        r.values.push_back( value );
    }

    for( const char* key : { "nets", "currents", "missing" } )
    {
        const std::string         which( key );
        std::vector<std::string>& list = which == "nets"       ? r.nets
                                         : which == "currents" ? r.currents
                                                               : r.missing;

        for( const nlohmann::json& n : aJson.value( key, nlohmann::json::array() ) )
        {
            if( n.is_string() )
                list.push_back( n.get<std::string>() );
        }
    }

    return r;
}


wxString W( const std::string& aUtf8 )
{
    return wxString::FromUTF8( aUtf8 );
}

} // namespace


// ------------------------------------------------------------------- SCOPE_VIEW

wxColour TraceColour( size_t aIndex )
{
    // Amarillo y cian como los canales 1 y 2 de un osciloscopio; luego otros
    // que se distinguen bien sobre fondo oscuro.
    static const wxColour colours[] = {
        wxColour( 0xF2, 0xD3, 0x3C ), wxColour( 0x36, 0xC5, 0xD9 ), wxColour( 0xE3, 0x6B, 0xD6 ),
        wxColour( 0x6B, 0xD6, 0x6B ), wxColour( 0xF2, 0x9A, 0x3C ), wxColour( 0x8A, 0xB4, 0xF8 ),
    };
    return colours[aIndex % std::size( colours )];
}


SCOPE_VIEW::SCOPE_VIEW( wxWindow* aParent ) :
        wxWindow( aParent, wxID_ANY, wxDefaultPosition, wxDefaultSize,
                  wxBORDER_NONE | wxFULL_REPAINT_ON_RESIZE ),
        m_title( T( "Osciloscopio" ) ),
        m_message( T( "Pulsa Simular para ver las señales de tu esquemático." ) )
{
    SetBackgroundStyle( wxBG_STYLE_PAINT );
    SetMinSize( FromDIP( wxSize( 240, 120 ) ) );
    Bind( wxEVT_PAINT, &SCOPE_VIEW::onPaint, this );
    Bind( wxEVT_MOTION, &SCOPE_VIEW::onMouse, this );
    Bind( wxEVT_LEAVE_WINDOW, &SCOPE_VIEW::onMouse, this );
}


void SCOPE_VIEW::SetTitle( const wxString& aTitle )
{
    m_title = aTitle;
    Refresh();
}


void SCOPE_VIEW::SetMessage( const wxString& aMessage )
{
    m_message = aMessage;
    Refresh();
}


void SCOPE_VIEW::SetResult( const SIM_RESULT* aResult )
{
    m_result = aResult;
    m_cursorX = std::nan( "" );
    m_playX = std::nan( "" );
    m_xMin = 0.0;
    m_xMax = 1.0;

    if( m_result )
    {
        bool first = true;

        for( const SIM_TRACE& t : m_result->traces )
        {
            for( double x : t.x )
            {
                if( !std::isfinite( x ) || ( m_result->xLog && x <= 0 ) )
                    continue;

                m_xMin = first ? x : std::min( m_xMin, x );
                m_xMax = first ? x : std::max( m_xMax, x );
                first = false;
            }
        }

        if( m_xMax <= m_xMin )
            m_xMax = m_xMin + 1.0;
    }

    Refresh();
}


wxRect SCOPE_VIEW::plotArea() const
{
    const wxSize size = GetClientSize();
    const int    titleH = FromDIP( 28 );
    const int    pad = FromDIP( 12 );

    if( m_result && !m_result->traces.empty() )
    {
        // Sitio para las marcas de los ejes: a la izquierda y abajo (y a la
        // derecha si hay una segunda unidad).
        const int left = FromDIP( 58 );
        const int right = FromDIP( 52 );
        const int bottom = FromDIP( 20 );
        return wxRect( left, titleH, size.x - left - right, size.y - titleH - bottom - pad / 2 );
    }

    return wxRect( pad, titleH, size.x - 2 * pad, size.y - titleH - pad );
}


double SCOPE_VIEW::xToScreen( double aX, const wxRect& aPlot ) const
{
    double t = 0.0;

    if( m_result && m_result->xLog )
        t = ( std::log10( std::max( aX, 1e-30 ) ) - std::log10( m_xMin ) )
            / ( std::log10( m_xMax ) - std::log10( m_xMin ) );
    else
        t = ( aX - m_xMin ) / ( m_xMax - m_xMin );

    return aPlot.x + t * aPlot.width;
}


double SCOPE_VIEW::screenToX( double aPx, const wxRect& aPlot ) const
{
    const double t = std::clamp( ( aPx - aPlot.x ) / std::max( 1, aPlot.width ), 0.0, 1.0 );

    if( m_result && m_result->xLog )
        return std::pow( 10.0, std::log10( m_xMin ) + t * ( std::log10( m_xMax ) - std::log10( m_xMin ) ) );

    return m_xMin + t * ( m_xMax - m_xMin );
}


void SCOPE_VIEW::SetPlayhead( double aFraction )
{
    m_playX = std::nan( "" );

    // La fracción es de pantalla: en un eje logarítmico cada década dura lo mismo.
    if( aFraction >= 0.0 && m_result && !m_result->traces.empty() )
        m_playX = screenToX( std::min( aFraction, 1.0 ) * 1e6, wxRect( 0, 0, 1000000, 1 ) );

    Refresh();

    if( OnCursorMoved )
        OnCursorMoved();
}


void SCOPE_VIEW::onMouse( wxMouseEvent& aEvent )
{
    aEvent.Skip();
    const wxRect plot = plotArea();
    double       x = std::nan( "" );

    if( aEvent.GetEventType() == wxEVT_MOTION && m_result && !m_result->traces.empty()
        && plot.Contains( aEvent.GetPosition() ) )
    {
        x = screenToX( aEvent.GetPosition().x, plot );
    }

    if( std::isnan( x ) && std::isnan( m_cursorX ) )
        return;

    m_cursorX = x;
    Refresh();

    if( OnCursorMoved )
        OnCursorMoved();
}


void SCOPE_VIEW::onPaint( wxPaintEvent& )
{
    wxAutoBufferedPaintDC dc( this );
    const THEME&          theme = THEME::Get();

    dc.SetBackground( wxBrush( GetParent()->GetBackgroundColour() ) );
    dc.Clear();

    std::unique_ptr<wxGraphicsContext> gc( wxGraphicsContext::Create( dc ) );

    if( !gc )
        return;

    const wxSize size = GetClientSize();
    // La pantalla siempre es oscura, como un osciloscopio de verdad.
    const wxColour screen = theme.Palette().dark ? theme.Bg1().ChangeLightness( 70 )
                                                 : wxColour( 0x16, 0x18, 0x1B );
    const wxColour grid( 0x2A, 0x2F, 0x36 );
    const wxColour label( 0x9B, 0x9B, 0xA0 );

    FillRoundRect( gc.get(), wxRect2DDouble( 0, 0, size.x, size.y ), FromDIP( 6 ), screen,
                   theme.Line() );

    const int pad = FromDIP( 12 );
    wxRect    plot = plotArea();

    gc->SetFont( theme.BoldFont(), label );
    gc->DrawText( m_title, pad, FromDIP( 7 ) );

    const bool hasTraces = m_result && !m_result->traces.empty() && m_message.IsEmpty();
    const bool hasValues = m_result && m_result->traces.empty() && !m_result->values.empty()
                           && m_message.IsEmpty();

    if( hasValues )
    {
        // Punto de operación: tarjetas como la pantalla de un multímetro.
        const wxFont valueFont = theme.BoldFont().Scaled( 1.35f );
        const int    gap = FromDIP( 8 );
        const int    cols = std::max( 1, ( plot.width + gap ) / ( FromDIP( 120 ) + gap ) );
        const int    cardW = ( plot.width - gap * ( cols - 1 ) ) / cols;
        const int    cardH = FromDIP( 50 );
        const int    rows = std::max( 1, ( size.y - plot.y + gap ) / ( cardH + gap ) );
        const int    total = static_cast<int>( m_result->values.size() );
        const int    fit = std::min( total, rows * cols );
        int          i = 0;

        for( const SIM_VALUE& v : m_result->values )
        {
            const int x = plot.x + ( i % cols ) * ( cardW + gap );
            const int y = plot.y + ( i / cols ) * ( cardH + gap );

            if( i == fit )
                break;

            if( i == fit - 1 && fit < total )
            {
                // No caben todas: la última tarjeta dice cuántas faltan.
                FillRoundRect( gc.get(), wxRect2DDouble( x, y, cardW, cardH ), FromDIP( 4 ),
                               screen.ChangeLightness( 112 ) );
                gc->SetFont( theme.Font(), label );
                gc->DrawText( wxString::Format( T( "+%d más en Lecturas" ), total - i ),
                              x + FromDIP( 8 ), y + FromDIP( 16 ) );
                break;
            }

            FillRoundRect( gc.get(), wxRect2DDouble( x, y, cardW, cardH ), FromDIP( 4 ),
                           screen.ChangeLightness( 120 ) );
            gc->SetFont( theme.SmallFont(), label );
            gc->DrawText( W( v.name ), x + FromDIP( 8 ), y + FromDIP( 4 ) );
            gc->SetFont( valueFont, v.unit == "V" ? TraceColour( 0 ) : TraceColour( 1 ) );
            gc->DrawText( W( FormatEng( v.value, v.unit, 4 ) ), x + FromDIP( 8 ),
                          y + FromDIP( 21 ) );
            ++i;
        }

        return;
    }

    if( plot.width > 20 && plot.height > 20 )
    {
        gc->SetPen( wxPen( grid, 1 ) );

        if( !hasTraces )
        {
            for( int i = 0; i <= 10; ++i )
            {
                double x = plot.x + plot.width * i / 10.0;
                gc->StrokeLine( x, plot.y, x, plot.GetBottom() );
            }

            for( int i = 0; i <= 8; ++i )
            {
                double y = plot.y + plot.height * i / 8.0;
                gc->StrokeLine( plot.x, y, plot.GetRight(), y );
            }

            // Ejes centrales un poco más marcados.
            gc->SetPen( wxPen( grid.ChangeLightness( 130 ), 1 ) );
            gc->StrokeLine( plot.x, plot.y + plot.height / 2.0, plot.GetRight(),
                            plot.y + plot.height / 2.0 );
            gc->StrokeLine( plot.x + plot.width / 2.0, plot.y, plot.x + plot.width / 2.0,
                            plot.GetBottom() );
        }
    }

    if( hasTraces && plot.width > 20 && plot.height > 20 )
    {
        wxClientDC mdc( this );
        mdc.SetFont( theme.SmallFont() );

        // Rango de cada unidad: la primera va al eje izquierdo y la segunda al derecho.
        std::vector<std::string> units;
        std::map<std::string, std::pair<double, double>> extent;

        for( const SIM_TRACE& t : m_result->traces )
        {
            if( !t.visible || t.y.empty() )
                continue;

            if( std::find( units.begin(), units.end(), t.unit ) == units.end() )
                units.push_back( t.unit );

            auto [it, added] = extent.try_emplace( t.unit, t.y.front(), t.y.front() );

            for( double y : t.y )
            {
                if( std::isfinite( y ) )
                {
                    it->second.first = std::min( it->second.first, y );
                    it->second.second = std::max( it->second.second, y );
                }
            }
        }

        std::map<std::string, PLOT_RANGE> ranges;

        for( const auto& [unit, mm] : extent )
            ranges[unit] = PadRange( mm.first, mm.second );

        auto yToScreen = [&]( double aY, const PLOT_RANGE& aRange )
        {
            return plot.GetBottom() - ( aY - aRange.lo ) / ( aRange.hi - aRange.lo ) * plot.height;
        };

        gc->SetFont( theme.SmallFont(), label );

        // Eje X.
        std::vector<double> xticks = m_result->xLog
                                             ? LogTicks( m_xMin, m_xMax )
                                             : NiceTicks( m_xMin, m_xMax,
                                                          std::max( 2, plot.width / FromDIP( 90 ) ) );

        for( double xt : xticks )
        {
            const double px = xToScreen( xt, plot );
            gc->SetPen( wxPen( grid, 1 ) );
            gc->StrokeLine( px, plot.y, px, plot.GetBottom() );
            const wxString text = W( FormatEng( xt, m_result->xUnit, 3 ) );
            const double   tw = mdc.GetTextExtent( text ).x;
            gc->DrawText( text, std::clamp( px - tw / 2, 0.0, size.x - tw ),
                          plot.GetBottom() + FromDIP( 4 ) );
        }

        // Ejes Y: izquierda para la primera unidad, derecha para la segunda.
        for( size_t u = 0; u < units.size() && u < 2; ++u )
        {
            const PLOT_RANGE& range = ranges[units[u]];
            std::vector<double> yticks = NiceTicks( range.lo, range.hi,
                                                    std::max( 3, plot.height / FromDIP( 28 ) ) );

            for( double yt : yticks )
            {
                const double py = yToScreen( yt, range );

                if( u == 0 )
                {
                    gc->SetPen( wxPen( grid, 1 ) );
                    gc->StrokeLine( plot.x, py, plot.GetRight(), py );
                }

                const wxString text = W( FormatEng( yt, units[u], 3 ) );
                const wxSize   te = mdc.GetTextExtent( text );
                const double   tx = u == 0 ? plot.x - te.x - FromDIP( 6 )
                                           : plot.GetRight() + FromDIP( 6 );
                gc->DrawText( text, tx, py - te.y / 2.0 );
            }
        }

        // Curvas.
        gc->Clip( plot.x, plot.y, plot.width, plot.height );

        for( size_t i = 0; i < m_result->traces.size(); ++i )
        {
            const SIM_TRACE& t = m_result->traces[i];

            if( !t.visible || t.x.size() < 2 )
                continue;

            const PLOT_RANGE& range = ranges[t.unit];
            wxGraphicsPath    path = gc->CreatePath();
            bool              started = false;

            for( size_t k = 0; k < t.x.size() && k < t.y.size(); ++k )
            {
                if( !std::isfinite( t.y[k] ) || ( m_result->xLog && t.x[k] <= 0 ) )
                    continue;

                const double px = xToScreen( t.x[k], plot );
                const double py = yToScreen( t.y[k], range );

                if( started )
                    path.AddLineToPoint( px, py );
                else
                    path.MoveToPoint( px, py );

                started = true;
            }

            gc->SetPen( wxPen( TraceColour( i ), FromDIP( 2 ) ) );
            gc->StrokePath( path );
        }

        gc->ResetClip();

        // Cursor: línea vertical con el valor del eje X.
        const double cursorX = CursorX();

        if( std::isfinite( cursorX ) )
        {
            const double px = xToScreen( cursorX, plot );
            gc->SetPen( wxPen( wxColour( 0xE6, 0xE6, 0xE6 ), 1, wxPENSTYLE_SHORT_DASH ) );
            gc->StrokeLine( px, plot.y, px, plot.GetBottom() );

            for( size_t i = 0; i < m_result->traces.size(); ++i )
            {
                const SIM_TRACE& t = m_result->traces[i];

                if( !t.visible )
                    continue;

                const double v = InterpolateAt( t.x, t.y, cursorX );

                if( !std::isfinite( v ) )
                    continue;

                const double py = yToScreen( v, ranges[t.unit] );
                gc->SetBrush( wxBrush( TraceColour( i ) ) );
                gc->SetPen( wxPen( screen, 1 ) );
                gc->DrawEllipse( px - FromDIP( 4 ), py - FromDIP( 4 ), FromDIP( 8 ), FromDIP( 8 ) );
            }

            const wxString text = W( FormatEng( cursorX, m_result->xUnit, 4 ) );
            const wxSize   te = mdc.GetTextExtent( text );
            FillRoundRect( gc.get(),
                           wxRect2DDouble( px - te.x / 2.0 - FromDIP( 4 ), plot.y,
                                           te.x + FromDIP( 8 ), te.y + FromDIP( 4 ) ),
                           FromDIP( 3 ), wxColour( 0x3A, 0x3F, 0x46 ) );
            gc->SetFont( theme.SmallFont(), wxColour( 0xE6, 0xE6, 0xE6 ) );
            gc->DrawText( text, px - te.x / 2.0, plot.y + FromDIP( 2 ) );
        }

        return;
    }

    if( !m_message.IsEmpty() )
    {
        wxClientDC mdc( this );
        mdc.SetFont( theme.Font() );

        auto measure = [&mdc]( const std::string& aLine )
        {
            return mdc.GetTextExtent( wxString::FromUTF8( aLine ) ).x;
        };

        std::vector<std::string> lines = WrapText( std::string( m_message.ToUTF8() ),
                                                   std::max( 40, plot.width - FromDIP( 40 ) ),
                                                   measure );
        const int lineH = mdc.GetCharHeight() + FromDIP( 3 );
        int       blockH = static_cast<int>( lines.size() ) * lineH;
        int       blockW = 0;

        for( const std::string& line : lines )
            blockW = std::max( blockW, measure( line ) );

        wxRect box( ( size.x - blockW ) / 2 - FromDIP( 12 ),
                    plot.y + ( plot.height - blockH ) / 2 - FromDIP( 8 ), blockW + FromDIP( 24 ),
                    blockH + FromDIP( 16 ) );
        FillRoundRect( gc.get(), wxRect2DDouble( box.x, box.y, box.width, box.height ),
                       FromDIP( 6 ), screen );

        gc->SetFont( theme.Font(), wxColour( 0xB4, 0xB4, 0xBA ) );
        int y = box.y + FromDIP( 8 );

        for( const std::string& line : lines )
        {
            wxString text = wxString::FromUTF8( line );
            gc->DrawText( text, ( size.x - mdc.GetTextExtent( text ).x ) / 2.0, y );
            y += lineH;
        }
    }
}


// --------------------------------------------------------------------- ROW_LIST

ROW_LIST::ROW_LIST( wxWindow* aParent, const wxString& aEmpty ) :
        wxWindow( aParent, wxID_ANY, wxDefaultPosition, wxDefaultSize,
                  wxBORDER_NONE | wxFULL_REPAINT_ON_RESIZE ),
        m_empty( aEmpty )
{
    SetBackgroundStyle( wxBG_STYLE_PAINT );
    SetMinSize( FromDIP( wxSize( 120, 60 ) ) );
    Bind( wxEVT_PAINT, &ROW_LIST::onPaint, this );
    Bind( wxEVT_LEFT_DOWN, &ROW_LIST::onClick, this );
    Bind( wxEVT_MOUSEWHEEL, &ROW_LIST::onWheel, this );

    // Con detalles partidos al ancho, la altura de las filas cambia con el tamaño.
    Bind( wxEVT_SIZE,
          [this]( wxSizeEvent& aEvent )
          {
              aEvent.Skip();
              clampScroll();
              Refresh();
          } );
}


void ROW_LIST::SetRows( std::vector<ROW> aRows )
{
    m_rows = std::move( aRows );
    m_selected = -1;
    SetCursor( m_rows.empty() || !OnRowClicked ? wxNullCursor : wxCursor( wxCURSOR_HAND ) );
    Refresh();
}


void ROW_LIST::SetAside( size_t aRow, const wxString& aText )
{
    if( aRow < m_rows.size() && m_rows[aRow].aside != aText )
    {
        m_rows[aRow].aside = aText;
        Refresh();
    }
}


void ROW_LIST::SetSelected( int aRow )
{
    m_selected = aRow;
    Refresh();
}


void ROW_LIST::ScrollToTop()
{
    m_scroll = 0;
    Refresh();
}


void ROW_LIST::SetEmptyText( const wxString& aText )
{
    m_empty = aText;
    Refresh();
}


std::vector<wxString> ROW_LIST::detailLines( const ROW& aRow ) const
{
    std::vector<wxString> lines;

    if( aRow.detail.IsEmpty() )
        return lines;

    if( !aRow.wrapDetail )
    {
        for( const wxString& line : wxSplit( aRow.detail, '\n', '\0' ) )
            lines.push_back( line );

        return lines;
    }

    wxScreenDC dc;
    dc.SetFont( THEME::Get().SmallFont() );

    auto measure = [&dc]( const std::string& aLine )
    {
        return dc.GetTextExtent( wxString::FromUTF8( aLine ) ).x;
    };

    const int textX = aRow.colour.IsOk() ? FromDIP( 16 ) : 0;
    const int width = std::max( 40, GetClientSize().x - textX - FromDIP( 12 ) );

    for( const wxString& para : wxSplit( aRow.detail, '\n', '\0' ) )
    {
        for( const std::string& line : WrapText( std::string( para.ToUTF8() ), width, measure ) )
            lines.push_back( wxString::FromUTF8( line ) );
    }

    return lines;
}


int ROW_LIST::rowHeight( const ROW& aRow ) const
{
    const int lines = static_cast<int>( detailLines( aRow ).size() );
    return FromDIP( 22 ) + lines * FromDIP( 16 );
}


int ROW_LIST::contentHeight() const
{
    int h = 0;

    for( const ROW& row : m_rows )
        h += rowHeight( row );

    return h;
}


void ROW_LIST::clampScroll()
{
    m_scroll = std::clamp( m_scroll, 0, std::max( 0, contentHeight() - GetClientSize().y ) );
}


void ROW_LIST::onWheel( wxMouseEvent& aEvent )
{
    const int before = m_scroll;
    m_scroll -= aEvent.GetWheelRotation() * FromDIP( 22 ) / std::max( 1, aEvent.GetWheelDelta() );
    clampScroll();

    if( m_scroll != before )
        Refresh();
    else
        aEvent.Skip();
}


void ROW_LIST::onPaint( wxPaintEvent& )
{
    wxAutoBufferedPaintDC dc( this );
    const THEME&          theme = THEME::Get();

    dc.SetBackground( wxBrush( GetParent()->GetBackgroundColour() ) );
    dc.Clear();

    std::unique_ptr<wxGraphicsContext> gc( wxGraphicsContext::Create( dc ) );

    if( !gc )
        return;

    const wxSize size = GetClientSize();

    if( m_rows.empty() )
    {
        wxClientDC mdc( this );
        mdc.SetFont( theme.Font() );

        auto measure = [&mdc]( const std::string& aLine )
        {
            return mdc.GetTextExtent( wxString::FromUTF8( aLine ) ).x;
        };

        gc->SetFont( theme.Font(), theme.Muted() );
        int y = 0;

        for( const std::string& line : WrapText( std::string( m_empty.ToUTF8() ),
                                                 std::max( 40, size.x - FromDIP( 8 ) ), measure ) )
        {
            gc->DrawText( wxString::FromUTF8( line ), 0, y );
            y += mdc.GetCharHeight() + FromDIP( 2 );
        }

        return;
    }

    clampScroll();
    int y = -m_scroll;

    // Corta con «…» lo que no cabe en el ancho.
    auto fit = [&gc]( const wxString& aText, double aWidth )
    {
        double w = 0, h = 0;
        gc->GetTextExtent( aText, &w, &h );

        if( w <= aWidth || aText.IsEmpty() )
            return aText;

        size_t lo = 0, hi = aText.length();

        while( lo < hi )
        {
            const size_t mid = ( lo + hi + 1 ) / 2;
            gc->GetTextExtent( aText.Left( mid ) + wxS( "…" ), &w, &h );

            if( w <= aWidth )
                lo = mid;
            else
                hi = mid - 1;
        }

        return aText.Left( lo ) + wxS( "…" );
    };

    for( size_t index = 0; index < m_rows.size(); ++index )
    {
        const ROW& row = m_rows[index];
        const int  h = rowHeight( row );

        if( y > size.y )
            break;

        if( y + h < 0 )
        {
            y += h;
            continue;
        }

        const wxColour text = row.dimmed ? theme.Dim() : theme.Text();
        const double   r = FromDIP( 4 );

        if( static_cast<int>( index ) == m_selected )
        {
            gc->SetPen( *wxTRANSPARENT_PEN );
            gc->SetBrush( wxBrush( theme.Bg2() ) );
            gc->DrawRoundedRectangle( -FromDIP( 4 ), y, size.x - FromDIP( 2 ), h - FromDIP( 2 ),
                                      FromDIP( 4 ) );
            // Una raya de acento a la derecha: el gris solo no se distingue bien.
            gc->SetBrush( wxBrush( theme.Accent() ) );
            gc->DrawRectangle( size.x - FromDIP( 5 ), y + FromDIP( 3 ), FromDIP( 2 ),
                               h - FromDIP( 8 ) );
        }

        if( row.colour.IsOk() )
        {
            gc->SetPen( wxPen( row.colour, FromDIP( 2 ) ) );
            gc->SetBrush( row.dimmed ? *wxTRANSPARENT_BRUSH : wxBrush( row.colour ) );
            gc->DrawEllipse( FromDIP( 2 ), y + FromDIP( 11 ) - r, 2 * r, 2 * r );
        }

        const int textX = row.colour.IsOk() ? FromDIP( 16 ) : 0;
        double    asideW = 0;

        if( !row.aside.IsEmpty() )
        {
            double th = 0;
            gc->SetFont( theme.SmallFont(), row.dimmed ? theme.Dim() : theme.Muted() );
            gc->GetTextExtent( row.aside, &asideW, &th );
            gc->DrawText( row.aside, size.x - asideW - FromDIP( 12 ), y + FromDIP( 5 ) );
            asideW += FromDIP( 8 );
        }

        gc->SetFont( theme.Font(), text );
        gc->DrawText( fit( row.text, size.x - textX - asideW - FromDIP( 12 ) ), textX,
                      y + FromDIP( 3 ) );

        if( !row.detail.IsEmpty() )
        {
            gc->SetFont( theme.SmallFont(), row.dimmed ? theme.Dim() : theme.Muted() );
            int dy = y + FromDIP( 21 );

            for( const wxString& line : detailLines( row ) )
            {
                gc->DrawText( fit( line, size.x - textX - FromDIP( 12 ) ), textX, dy );
                dy += FromDIP( 16 );
            }
        }

        y += h;
    }

    // Barra fina a la derecha cuando no cabe todo.
    const int total = contentHeight();

    if( total > size.y && size.y > 0 )
    {
        const double barH = std::max<double>( FromDIP( 16 ), size.y * size.y / double( total ) );
        const double barY = ( size.y - barH ) * m_scroll / double( total - size.y );
        gc->SetPen( *wxTRANSPARENT_PEN );
        gc->SetBrush( wxBrush( theme.Dim() ) );
        gc->DrawRoundedRectangle( size.x - FromDIP( 4 ), barY, FromDIP( 3 ), barH, FromDIP( 1.5 ) );
    }
}


void ROW_LIST::onClick( wxMouseEvent& aEvent )
{
    int y = -m_scroll;

    for( size_t i = 0; i < m_rows.size(); ++i )
    {
        const int h = rowHeight( m_rows[i] );

        if( aEvent.GetPosition().y >= y && aEvent.GetPosition().y < y + h )
        {
            if( OnRowClicked )
                OnRowClicked( static_cast<int>( i ) );

            return;
        }

        y += h;
    }
}


// --------------------------------------------------------------- AI_TOOLS_PANEL

namespace
{
constexpr double PLAY_MS = 8000.0;    ///< lo que tarda el recorrido completo
constexpr int    PLAY_TICK_MS = 40;
constexpr double PLAY_STEP = 0.01;
constexpr size_t MAX_CURRENTS = 6;
} // namespace


const std::vector<wxString>& AI_TOOLS_PANEL::Analyses()
{
    static const std::vector<wxString> analyses = {
        T( "Automático" ),
        T( "Transitorio" ),
        T( "Punto de operación" ),
        T( "Barrido de CA" ),
    };

    return analyses;
}


AI_TOOLS_PANEL::AI_TOOLS_PANEL( wxWindow* aParent ) :
        wxPanel( aParent, wxID_ANY, wxDefaultPosition, wxDefaultSize,
                 wxBORDER_NONE | wxTAB_TRAVERSAL ),
        m_alive( std::make_shared<bool>( true ) )
{
    const THEME& theme = THEME::Get();
    SetBackgroundColour( theme.Bg0() );
    SetForegroundColour( theme.Text() );
    SetFont( theme.Font() );

    // Fila de arriba: pestañas a la izquierda, controles del simulador a la derecha.
    wxPanel* bar = new wxPanel( this );
    bar->SetBackgroundColour( theme.Bg1() );

    m_tabs = new TAB_STRIP( bar, wxID_ANY,
                            { T( "Simulación" ), T( "Componentes" ), T( "Fabricación" ),
                              T( "Firmware" ), T( "Módulos" ) },
                            TAB_STRIP::STYLE::TABS );

    FLAT_BUTTON* simulate = new FLAT_BUTTON( bar, wxID_ANY, T( "Simular" ),
                                             FLAT_BUTTON::KIND::PRIMARY, ICON::PLAY );
    simulate->SetToolTip( T( "Simular el esquemático guardado del proyecto con ngspice" ) );
    m_simulate = simulate;

    auto makeIconButton = [&]( ICON aIcon, const wxString& aTip )
    {
        FLAT_BUTTON* btn = new FLAT_BUTTON( bar, wxID_ANY, wxEmptyString, FLAT_BUTTON::KIND::GHOST,
                                            aIcon );
        btn->SetSquare( FromDIP( 28 ) );
        btn->SetToolTip( aTip );
        btn->Enable( false );
        return btn;
    };

    // Recorren el resultado ya calculado: la línea avanza y las sondas dan su valor ahí.
    m_playButton = makeIconButton( ICON::PLAY, T( "Recorrer la señal" ) );
    m_stepButton = makeIconButton( ICON::STEP, T( "Avanzar un paso" ) );
    m_resetButton = makeIconButton( ICON::RESET, T( "Volver al principio" ) );

    m_analysis = new FLAT_BUTTON( bar, wxID_ANY, Analyses().front(), FLAT_BUTTON::KIND::SECONDARY,
                                  ICON::NONE, ICON::CHEVRON_DOWN );
    m_analysis->SetToolTip( T( "Tipo de análisis. Automático usa el que pide el esquemático "
                               "(o su banco .sim.json)." ) );

    m_view = new TAB_STRIP( bar, wxID_ANY,
                            { T( "Voltaje" ), T( "Corriente" ) },
                            TAB_STRIP::STYLE::SEGMENTS );
    m_view->SetToolTip( T( "Qué se mide: el voltaje de las redes o la corriente de las piezas" ) );

    m_simToolbar = new wxBoxSizer( wxHORIZONTAL );
    m_simToolbar->Add( simulate, 0, wxALIGN_CENTER_VERTICAL | wxRIGHT, FromDIP( 8 ) );
    m_simToolbar->Add( m_playButton, 0, wxALIGN_CENTER_VERTICAL );
    m_simToolbar->Add( m_stepButton, 0, wxALIGN_CENTER_VERTICAL );
    m_simToolbar->Add( m_resetButton, 0, wxALIGN_CENTER_VERTICAL | wxRIGHT, FromDIP( 10 ) );
    m_simToolbar->Add( m_analysis, 0, wxALIGN_CENTER_VERTICAL | wxRIGHT, FromDIP( 10 ) );
    m_simToolbar->Add( m_view, 0, wxALIGN_CENTER_VERTICAL );

    wxBoxSizer* bs = new wxBoxSizer( wxHORIZONTAL );
    bs->Add( m_tabs, 0, wxALIGN_BOTTOM | wxLEFT, FromDIP( 8 ) );
    bs->AddStretchSpacer();
    bs->Add( m_simToolbar, 0, wxALIGN_CENTER_VERTICAL | wxRIGHT, FromDIP( 10 ) );

    m_bar = bar;
    m_optional = { m_view, m_analysis, m_resetButton, m_stepButton, m_playButton };

    wxBoxSizer* bv = new wxBoxSizer( wxVERTICAL );
    bv->Add( bs, 1, wxEXPAND | wxTOP, FromDIP( 4 ) );
    bar->SetSizer( bv );

    m_book = new wxSimplebook( this );
    m_book->SetBackgroundColour( theme.Bg0() );
    m_book->AddPage( buildSimulationPage( m_book ), T( "Simulación" ) );
    m_components = new COMPONENTS_PAGE( m_book );
    m_book->AddPage( m_components, T( "Componentes" ) );
    m_fab = new FAB_PAGE( m_book );
    m_fab->KicadCli = [this]() { return kicadCliPath(); };
    m_book->AddPage( m_fab, T( "Fabricación" ) );
    m_firmware = new FIRMWARE_PAGE( m_book );
    m_firmware->KicadCli = [this]() { return kicadCliPath(); };
    m_book->AddPage( m_firmware, T( "Firmware" ) );
    m_modules = new MODULES_PAGE( m_book );
    m_book->AddPage( m_modules, T( "Módulos" ) );

    wxWindow* line = new wxWindow( this, wxID_ANY, wxDefaultPosition, wxSize( -1, 1 ) );
    line->SetBackgroundColour( theme.Line() );
    line->SetMinSize( wxSize( -1, 1 ) );

    wxBoxSizer* top = new wxBoxSizer( wxVERTICAL );
    top->Add( bar, 0, wxEXPAND );
    top->Add( line, 0, wxEXPAND );
    top->Add( m_book, 1, wxEXPAND );
    SetSizer( top );

    m_tabs->Bind( wxEVT_CHOICE, [this]( wxCommandEvent& aEvent ) { SetPage( aEvent.GetInt() ); } );
    m_analysis->Bind( wxEVT_BUTTON, &AI_TOOLS_PANEL::onAnalysisMenu, this );
    bar->Bind( wxEVT_SIZE,
               [this]( wxSizeEvent& aEvent )
               {
                   aEvent.Skip();
                   CallAfter( [this]() { fitToolbar(); } );
               } );
    simulate->Bind( wxEVT_BUTTON, [this]( wxCommandEvent& ) { Simulate(); } );
    m_view->Bind( wxEVT_CHOICE, [this]( wxCommandEvent& ) { applyView(); } );
    m_playButton->Bind( wxEVT_BUTTON,
                        [this]( wxCommandEvent& ) { setPlaying( !m_playTimer.IsRunning() ); } );
    m_stepButton->Bind( wxEVT_BUTTON,
                        [this]( wxCommandEvent& )
                        {
                            setPlaying( false );
                            movePlayhead( m_playPos < 0 ? 0.0 : m_playPos + PLAY_STEP );
                        } );
    m_resetButton->Bind( wxEVT_BUTTON,
                         [this]( wxCommandEvent& )
                         {
                             setPlaying( false );
                             movePlayhead( 0.0 );
                         } );
    m_playTimer.SetOwner( this );
    Bind( wxEVT_TIMER,
          [this]( wxTimerEvent& )
          {
              movePlayhead( m_playPos + PLAY_TICK_MS / PLAY_MS );

              if( m_playPos >= 1.0 )
                  setPlaying( false );
          },
          m_playTimer.GetId() );
}


AI_TOOLS_PANEL::~AI_TOOLS_PANEL()
{
    m_playTimer.Stop();

    // Una respuesta del motor que llegue después ya no toca este panel.
    *m_alive = false;
}


wxWindow* AI_TOOLS_PANEL::buildSimulationPage( wxWindow* aParent )
{
    const THEME& theme = THEME::Get();
    wxPanel*     page = new wxPanel( aParent );
    page->SetBackgroundColour( theme.Bg0() );

    wxPanel* probes = MakeColumn( page, T( "Sondas" ),
                                  T( "Al simular salen aquí las redes con nombre. Toca una para "
                                     "ocultarla o mostrarla." ),
                                  FromDIP( 210 ), &m_probeList, &m_addProbe, T( "+ Añadir" ) );
    m_addProbe->SetToolTip( T( "Elegir qué redes se miden" ) );
    m_addProbe->Bind( wxEVT_BUTTON, [this]( wxCommandEvent& ) { onProbeMenu(); } );

    m_probeList->OnRowClicked = [this]( int aRow )
    {
        if( aRow < 0 || aRow >= static_cast<int>( m_result.traces.size() ) )
            return;

        m_result.traces[aRow].visible = !m_result.traces[aRow].visible;
        showResult();
    };

    m_scope = new SCOPE_VIEW( page );
    m_scope->OnCursorMoved = [this]() { updateReadings(); };

    wxPanel* readings = MakeColumn( page, T( "Lecturas" ),
                                    T( "Sin lecturas todavía. Aquí salen el mínimo, el máximo, la "
                                       "media, el valor eficaz y la frecuencia de cada sonda." ),
                                    FromDIP( 250 ), &m_readings );

    wxBoxSizer* hs = new wxBoxSizer( wxHORIZONTAL );
    hs->Add( probes, 0, wxEXPAND | wxRIGHT, FromDIP( 12 ) );
    hs->Add( m_scope, 1, wxEXPAND | wxRIGHT, FromDIP( 12 ) );
    hs->Add( readings, 0, wxEXPAND );

    wxBoxSizer* vs = new wxBoxSizer( wxVERTICAL );
    vs->Add( hs, 1, wxEXPAND | wxALL, FromDIP( 12 ) );
    page->SetSizer( vs );

    // Si el panel es estrecho, el osciloscopio manda: primero se ocultan las
    // lecturas y después las sondas, para que la señal nunca quede aplastada.
    page->Bind( wxEVT_SIZE,
                [this, page, probes, readings]( wxSizeEvent& aEvent )
                {
                    aEvent.Skip();
                    const int gap = FromDIP( 12 );
                    const int required = probes->GetMinSize().x + gap + FromDIP( 380 ) + gap
                                         + readings->GetMinSize().x + 2 * gap;
                    const int hide = CountItemsToHide( aEvent.GetSize().x, required,
                                                       { readings->GetMinSize().x + gap,
                                                         probes->GetMinSize().x + gap } );
                    const bool showReadings = hide < 1;
                    const bool showProbes = hide < 2;

                    if( readings->IsShown() != showReadings || probes->IsShown() != showProbes )
                    {
                        readings->Show( showReadings );
                        probes->Show( showProbes );
                        page->CallAfter( [page]() { page->Layout(); } );
                    }
                } );

    return page;
}


void AI_TOOLS_PANEL::SetPage( int aPage )
{
    if( aPage < 0 || aPage >= PAGE_COUNT )
        return;

    m_tabs->SetSelection( aPage );
    m_book->SetSelection( aPage );

    // Los controles del simulador solo tienen sentido en su pestaña.
    m_simToolbar->ShowItems( aPage == SIMULATION );
    m_components->SetActive( aPage == COMPONENTS );
    m_fab->SetActive( aPage == FABRICATION );
    m_firmware->SetActive( aPage == FIRMWARE );
    m_modules->SetActive( aPage == MODULES );
    fitToolbar();
    Layout();
}


void AI_TOOLS_PANEL::fitToolbar()
{
    if( !m_bar || GetPage() != SIMULATION )
    {
        if( m_bar )
            m_bar->Layout();

        return;
    }

    for( wxWindow* w : m_optional )
        w->Show();

    std::vector<int> widths;

    for( wxWindow* w : m_optional )
    {
        int margin = 0;

        if( wxSizerItem* item = m_simToolbar->GetItem( w ) )
            margin = item->GetBorder();

        widths.push_back( w->GetBestSize().x + margin );
    }

    const int required = m_bar->GetSizer()->CalcMin().x;
    const int hide = CountItemsToHide( m_bar->GetClientSize().x, required, widths );

    for( int i = 0; i < hide; ++i )
        m_optional[i]->Hide();

    m_bar->Layout();
}


int AI_TOOLS_PANEL::GetPage() const
{
    return m_book->GetSelection();
}


void AI_TOOLS_PANEL::onAnalysisMenu( wxCommandEvent& )
{
    wxMenu         menu;
    const MENU_IDS ids( static_cast<int>( Analyses().size() ) );

    for( size_t i = 0; i < Analyses().size(); ++i )
        menu.AppendRadioItem( ids[static_cast<int>( i )], Analyses()[i] );

    menu.Check( ids[static_cast<int>( m_analysisIndex )], true );

    menu.Bind( wxEVT_MENU,
               [this, &ids]( wxCommandEvent& aEvent )
               {
                   if( !ids.Contains( aEvent.GetId() ) )
                       return;

                   const size_t idx = static_cast<size_t>( ids.Index( aEvent.GetId() ) );

                   if( idx < Analyses().size() )
                   {
                       m_analysisIndex = idx;
                       m_analysis->SetLabel( Analyses()[idx] );
                       m_analysis->SetMinSize( m_analysis->GetBestSize() );
                       fitToolbar();

                       // Con un resultado a la vista, el cambio se ve de inmediato.
                       if( !m_result.Empty() && !m_running )
                           Simulate();
                   }
               } );

    wxWindow* parent = m_analysis->GetParent();
    parent->PopupMenu( &menu, m_analysis->GetPosition() + wxPoint( 0, m_analysis->GetSize().y ) );
}


// ------------------------------------------------------------------- simulación

void AI_TOOLS_PANEL::AttachEngine( AI_ENGINE* aEngine, EDA_BASE_FRAME* aFrame,
                                   const wxString& aEditor )
{
    m_engine = aEngine;
    m_frame = aFrame;
    m_components->AttachEngine( aEngine, aFrame, aEditor );
    m_fab->AttachEngine( aEngine, aFrame );
    m_firmware->AttachEngine( aEngine, aFrame, aEditor );
    m_modules->AttachEngine( aEngine, aFrame, aEditor );
}


wxString AI_TOOLS_PANEL::schematicPath() const
{
    if( !m_frame )
        return wxEmptyString;

    wxFileName project( m_frame->Prj().GetProjectFullName() );

    if( !project.IsOk() || project.GetName().IsEmpty() )
        return wxEmptyString;

    project.SetExt( wxS( "kicad_sch" ) );
    return project.FileExists() ? project.GetFullPath() : wxString();
}


wxString AI_TOOLS_PANEL::kicadCliPath() const
{
    // kicad-cli viene junto a los programas de KiCad AI.
    wxFileName exe( wxStandardPaths::Get().GetExecutablePath() );
#ifdef __WINDOWS__
    wxFileName cli( exe.GetPath(), wxS( "kicad-cli.exe" ) );
#else
    wxFileName cli( exe.GetPath(), wxS( "kicad-cli" ) );
#endif
    return cli.FileExists() ? cli.GetFullPath() : wxString();
}


void AI_TOOLS_PANEL::Simulate()
{
    if( m_running )
        return;

    if( !m_engine )
    {
        m_scope->SetMessage( T( "El simulador no está disponible en este editor." ) );
        return;
    }

    const wxString schematic = schematicPath();

    if( schematic.IsEmpty() )
    {
        m_result = SIM_RESULT();
        showResult();
        m_scope->SetMessage( T( "No hay esquemático que simular: guarda el proyecto primero." ) );
        return;
    }

    nlohmann::json request = { { "cmd", "simulate" },
                               { "schematic", std::string( schematic.ToUTF8() ) },
                               { "analysis", SimAnalysisIds()[m_analysisIndex] },
                               { "probes", m_probes } };

    if( wxString cli = kicadCliPath(); !cli.IsEmpty() )
        request["kicad_cli"] = std::string( cli.ToUTF8() );

    setPlaying( false );
    m_playPos = -1.0;
    m_running = true;
    m_simulate->SetLabel( T( "Simulando…" ) );
    m_simulate->Enable( false );
    m_addProbe->Enable( false );
    m_view->Enable( false );
    fitToolbar();
    m_scope->SetMessage( T( "Simulando el esquemático con ngspice…" ) );

    std::weak_ptr<bool> alive = m_alive;
    const bool unsaved = m_frame && m_frame->IsContentModified();

    m_engine->Request( request,
                       [this, alive, unsaved]( const nlohmann::json& aEvent )
                       {
                           if( alive.expired() || !*alive.lock() )
                               return;

                           m_running = false;
                           m_simulate->SetLabel( T( "Simular" ) );
                           m_simulate->Enable( true );
                           m_addProbe->Enable( true );
                           fitToolbar();

                           if( aEvent.value( "type", "" ) != "simulation" )
                           {
                               m_result = SIM_RESULT();
                               showResult();
                               m_scope->SetMessage(
                                       W( aEvent.value( "text", std::string(
                                                  "La simulación falló sin dar motivo." ) ) ) );
                               return;
                           }

                           m_result = ParseSimulation( aEvent );

                           // Con «Corriente» elegida, la primera respuesta dice qué piezas hay.
                           if( m_view->GetSelection() == 1 && m_probes.empty()
                                   && !m_result.currents.empty() )
                           {
                               probeCurrents();
                               Simulate();
                               return;
                           }

                           showResult();

                           if( unsaved )
                           {
                               m_scope->SetTitle( m_scope->Title()
                                                  + T( " · hay cambios sin guardar: se simuló lo "
                                                       "guardado" ) );
                           }
                       } );
}


void AI_TOOLS_PANEL::setPlaying( bool aPlaying )
{
    if( aPlaying && !m_result.traces.empty() )
    {
        if( m_playPos < 0 || m_playPos >= 1.0 )
            movePlayhead( 0.0 );

        m_playTimer.Start( PLAY_TICK_MS );
    }
    else
    {
        m_playTimer.Stop();
    }

    const bool playing = m_playTimer.IsRunning();
    m_playButton->SetIcon( playing ? ICON::PAUSE : ICON::PLAY );
    m_playButton->SetToolTip( playing ? T( "Pausar" ) : T( "Recorrer la señal" ) );
}


void AI_TOOLS_PANEL::movePlayhead( double aFraction )
{
    m_playPos = std::clamp( aFraction, 0.0, 1.0 );
    m_scope->SetPlayhead( m_playPos );
}


void AI_TOOLS_PANEL::probeCurrents()
{
    const size_t count = std::min( MAX_CURRENTS, m_result.currents.size() );
    m_probes.assign( m_result.currents.begin(), m_result.currents.begin() + count );
}


void AI_TOOLS_PANEL::applyView()
{
    // Sin sondas propias, el motor elige los voltajes de las redes con nombre.
    m_probes.clear();

    if( m_view->GetSelection() == 1 )
        probeCurrents();

    Simulate();
}


void AI_TOOLS_PANEL::showResult()
{
    const bool hasTraces = !m_result.traces.empty();
    m_playButton->Enable( hasTraces );
    m_stepButton->Enable( hasTraces );
    m_resetButton->Enable( hasTraces );

    // El punto de operación ya da voltajes y corrientes juntos.
    m_view->Enable( m_result.kind != "op" );

    auto probes = m_result.ScopeProbes();
    double voltage;

    if( m_result.kind == "op" && !m_result.Empty() )
    {
        if( !m_result.Voltage( m_positive, voltage ) )
        {
            m_positive.clear();
            for( const auto& v : m_result.values )
            {
                if( v.unit == "V" )
                {
                    m_positive = v.name;
                    break;
                }
            }
        }

        if( !m_result.Voltage( m_negative, voltage ) )
            m_negative = "GND";

        if( m_result.Voltage( m_positive, voltage ) )
            probes = { { m_positive, 0, '+' }, { m_negative, 1, '-' } };
    }

    if( OnProbes )
        OnProbes( probes );

    if( m_result.Empty() )
    {
        m_scope->SetResult( nullptr );
        m_scope->SetTitle( T( "Osciloscopio" ) );
        m_probeList->SetRows( {} );
        m_readings->SetRows( {} );
        return;
    }

    wxString title = m_result.kind == "op" ? T( "Multímetro · punto de operación" )
                     : m_result.kind == "ac" ? T( "Respuesta en frecuencia" )
                                             : T( "Osciloscopio" );
    title << wxS( " · " ) << W( m_result.title ) << wxS( " · " ) << W( m_result.analysis );

    if( !m_result.bench.empty() )
        title << wxS( " · " ) << W( m_result.bench );

    m_scope->SetMessage( wxEmptyString );
    m_scope->SetTitle( title );
    m_scope->SetResult( &m_result );

    std::vector<ROW_LIST::ROW> rows;

    for( size_t i = 0; i < m_result.traces.size(); ++i )
    {
        const SIM_TRACE& t = m_result.traces[i];
        ROW_LIST::ROW     row;
        row.colour = TraceColour( i );
        row.text = W( t.name );
        row.aside = t.unit == "A" ? T( "corriente" ) : t.unit == "dB" ? T( "ganancia" )
                                                                     : T( "voltaje" );
        row.dimmed = !t.visible;
        rows.push_back( row );
    }

    for( const std::string& name : m_result.missing )
    {
        ROW_LIST::ROW row;
        row.text = W( name );
        row.aside = T( "no está en el circuito" );
        row.dimmed = true;
        rows.push_back( row );
    }

    if( m_result.kind == "op" )
    {
        for( const auto& probe : probes )
            rows.push_back( { TraceColour( probe.channel ), W( probe.net ), wxEmptyString,
                              probe.tip == '+' ? T( "+ " ) : T( "− " ), false } );
        m_probeList->SetEmptyText( T( "Sin voltajes disponibles." ) );
    }

    m_probeList->SetRows( std::move( rows ) );

    // Ocultar una sonda no pierde el sitio del recorrido.
    m_scope->SetPlayhead( m_playPos );
}


void AI_TOOLS_PANEL::updateReadings()
{
    if( m_result.traces.empty() )
    {
        m_readings->SetEmptyText( T( "Sin lecturas todavía. Aquí salen el mínimo, el máximo, la "
                                     "media, el valor eficaz y la frecuencia de cada sonda." ) );

        // Punto de operación: la lista completa, por si el multímetro no muestra todas.
        std::vector<ROW_LIST::ROW> rows;

        double positive, negative;
        if( m_result.Voltage( m_positive, positive ) && m_result.Voltage( m_negative, negative ) )
        {
            rows.push_back( { TraceColour( 0 ), T( "Multímetro" ),
                              W( m_positive ) + T( " − " ) + W( m_negative ),
                              W( FormatEng( positive - negative, "V", 4 ) ), false } );
        }

        for( const SIM_VALUE& v : m_result.values )
        {
            ROW_LIST::ROW row;
            row.colour = v.unit == "V" ? TraceColour( 0 ) : TraceColour( 1 );
            row.text = W( v.name );
            row.aside = W( FormatEng( v.value, v.unit, 4 ) );
            rows.push_back( row );
        }

        m_readings->SetRows( std::move( rows ) );
        return;
    }

    const double               cursor = m_scope->CursorX();
    std::vector<ROW_LIST::ROW> rows;

    // En la lista de sondas también, porque las lecturas se ocultan si el panel es estrecho.
    for( size_t i = 0; i < m_result.traces.size(); ++i )
    {
        const SIM_TRACE& t = m_result.traces[i];
        wxString         aside = t.unit == "A"    ? T( "corriente" )
                                 : t.unit == "dB" ? T( "ganancia" )
                                                  : T( "voltaje" );

        if( t.visible && std::isfinite( cursor ) )
            aside = W( FormatEng( InterpolateAt( t.x, t.y, cursor ), t.unit, 3 ) );

        m_probeList->SetAside( i, aside );
    }

    for( size_t i = 0; i < m_result.traces.size(); ++i )
    {
        const SIM_TRACE& t = m_result.traces[i];

        if( !t.visible )
            continue;

        wxString detail;

        if( std::isfinite( cursor ) )
        {
            detail << T( "En " ) << W( FormatEng( cursor, m_result.xUnit, 4 ) ) << wxS( ": " )
                   << W( FormatEng( InterpolateAt( t.x, t.y, cursor ), t.unit, 4 ) ) << wxS( "\n" );
        }

        const TRACE_STATS s = ComputeStats( t.x, t.y );
        detail << T( "Mín " ) << W( FormatEng( s.min, t.unit ) ) << T( " · Máx " )
               << W( FormatEng( s.max, t.unit ) );

        if( m_result.kind == "tran" )
        {
            detail << T( "\nMedia " ) << W( FormatEng( s.mean, t.unit ) ) << T( " · Eficaz " )
                   << W( FormatEng( s.rms, t.unit ) );

            if( s.freq > 0 )
                detail << T( "\nFrecuencia " ) << W( FormatEng( s.freq, "Hz" ) );
        }

        rows.push_back( { TraceColour( i ), W( t.name ), detail, wxEmptyString, false } );
    }

    m_readings->SetEmptyText( T( "Todas las sondas están ocultas." ) );
    m_readings->SetRows( std::move( rows ) );
}


void AI_TOOLS_PANEL::onProbeMenu()
{
    if( m_result.kind == "op" )
    {
        std::vector<std::string> nets{ "GND" };
        for( const auto& v : m_result.values )
            if( v.unit == "V" )
                nets.push_back( v.name );

        const MENU_IDS ids( static_cast<int>( 2 * nets.size() ) );
        wxMenu menu;
        int next = 0;
        for( bool positive : { true, false } )
        {
            auto* choices = new wxMenu();
            menu.AppendSubMenu( choices, positive ? T( "Punta +" ) : T( "Punta −" ) );
            for( const auto& net : nets )
            {
                wxString label = W( net );
                label.Replace( "&", "&&" );
                choices->AppendCheckItem( ids[next++], label )
                        ->Check( net == ( positive ? m_positive : m_negative ) );
            }
        }

        menu.Bind( wxEVT_MENU, [this, &ids, &nets]( wxCommandEvent& event )
        {
            if( ids.Contains( event.GetId() ) )
            {
                size_t idx = ids.Index( event.GetId() );
                ( idx < nets.size() ? m_positive : m_negative ) = nets[idx % nets.size()];
                showResult();
            }
        } );
        m_addProbe->PopupMenu( &menu );
        return;
    }

    if( m_result.nets.empty() )
    {
        // Sin simulación todavía: se simula y las redes salen en la lista.
        Simulate();
        return;
    }

    std::set<std::string> shown;

    for( const SIM_TRACE& t : m_result.traces )
        shown.insert( t.name );

    wxMenu                   menu;
    const MENU_IDS           ids( static_cast<int>( m_result.nets.size() ) );
    int                      next = 0;
    std::vector<wxMenuItem*> items;

    for( const std::string& net : m_result.nets )
    {
        // Las corrientes salen con el nombre de la pieza; se dice qué miden.
        const bool current = std::find( m_result.currents.begin(), m_result.currents.end(), net )
                             != m_result.currents.end();
        wxString   label = current ? wxString::Format( T( "Corriente en %s" ), W( net ) )
                                   : W( net );
        label.Replace( "&", "&&" );
        items.push_back( menu.AppendCheckItem( ids[next++], label ) );
    }

    for( size_t i = 0; i < items.size(); ++i )
        items[i]->Check( shown.count( m_result.nets[i] ) > 0 );

    menu.Bind( wxEVT_MENU,
               [this, shown, &ids]( wxCommandEvent& aEvent )
               {
                   if( !ids.Contains( aEvent.GetId() ) )
                       return;

                   const size_t idx = static_cast<size_t>( ids.Index( aEvent.GetId() ) );

                   if( idx >= m_result.nets.size() )
                       return;

                   std::set<std::string> wanted = shown;
                   const std::string&    net = m_result.nets[idx];

                   if( wanted.count( net ) )
                       wanted.erase( net );
                   else
                       wanted.insert( net );

                   m_probes.assign( wanted.begin(), wanted.end() );
                   Simulate();
               } );

    m_addProbe->GetParent()->PopupMenu( &menu, m_addProbe->GetPosition()
                                                       + wxPoint( 0, m_addProbe->GetSize().y ) );
}

} // namespace AI_DOCK
