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
#include <numeric>
#include <utility>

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
#include <wx/textdlg.h>
#include <wx/utils.h>
#include <wx/wrapsizer.h>

namespace AI_DOCK
{

namespace
{

/// Columna con título de sección y una lista que muestra un texto mientras está vacía.
wxPanel* MakeColumn( wxWindow* aParent, const wxString& aTitle, const wxString& aEmpty, int aWidth,
                     ROW_LIST** aList, FLAT_BUTTON** aAction = nullptr,
                     const wxString& aActionLabel = wxEmptyString )
{
    CARD* col = new CARD( aParent, aTitle, aWidth );

    if( aAction )
    {
        *aAction = new FLAT_BUTTON( col, wxID_ANY, aActionLabel, FLAT_BUTTON::KIND::GHOST );
        col->Head()->Add( *aAction, 0, wxALIGN_CENTER_VERTICAL );
    }

    *aList = new ROW_LIST( col, aEmpty );
    col->Body()->Add( *aList, 1, wxEXPAND );
    return col;
}


/// Lo que manda el motor en «motion» de una pieza: {"1": {"strokes": …, "circles": …}}.
std::map<int, PART_DRAWING> ParseMotion( const nlohmann::json& aUnits )
{
    std::map<int, PART_DRAWING> out;

    if( !aUnits.is_object() )
        return out;

    auto points = []( const nlohmann::json& aList )
    {
        std::vector<PART_DRAWING::POINT> found;

        for( const nlohmann::json& p : aList )
        {
            if( p.is_array() && p.size() == 2 && p[0].is_number() && p[1].is_number() )
                found.emplace_back( p[0].get<double>(), p[1].get<double>() );
        }

        return found;
    };

    const nlohmann::json none = nlohmann::json::array();

    for( const auto& [unit, drawing] : aUnits.items() )
    {
        PART_DRAWING part;
        part.filled = drawing.value( "filled", false );

        for( const nlohmann::json& s : drawing.value( "strokes", none ) )
        {
            PART_DRAWING::STROKE stroke;
            stroke.from = points( s.value( "pts", none ) );
            stroke.to = points( s.value( "to", none ) );
            stroke.width = s.value( "w", 0.0 );
            stroke.pin = s.value( "pin", false );

            if( stroke.to.size() != stroke.from.size() )
                stroke.to.clear();

            part.strokes.push_back( std::move( stroke ) );
        }

        for( const nlohmann::json& c : drawing.value( "circles", none ) )
        {
            const auto center = points( nlohmann::json::array( { c.value( "c", none ) } ) );

            if( !center.empty() )
                part.circles.push_back( { center[0], c.value( "r", 0.0 ), c.value( "w", 0.0 ) } );
        }

        out[std::atoi( unit.c_str() )] = std::move( part );
    }

    return out;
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
    m_flowTimer.SetOwner( this );
    Bind( wxEVT_TIMER, [this]( wxTimerEvent& ) { flow(); }, m_flowTimer.GetId() );
}


void SCOPE_VIEW::SetFlow( double aRate, bool aPaused )
{
    m_clock.SetRate( aRate );
    m_clock.SetPaused( aPaused );

    if( aPaused )
    {
        m_flowTimer.Stop();
        flow();
    }
    else if( m_live && !m_flowTimer.IsRunning() )
    {
        m_flowTimer.Start( 10 );
    }
}


void SCOPE_VIEW::StopFlow()
{
    SetFlow( 0.0, true );
}


void SCOPE_VIEW::flow()
{
    if( !m_live )
        return;

    const double now = wall();

    // Como mucho la mitad del tiempo pintando.
    if( m_flowTimer.IsRunning() && now - m_flowed < 2.0 * m_paintS )
        return;

    m_flowed = now;
    m_xMax = m_clock.At( now );
    m_xMin = m_xMax - m_span;

    if( std::isfinite( m_cursorX ) )
        m_cursorX = m_xMax - m_cursorBack;

    Refresh();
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


void SCOPE_VIEW::SetLive( const SIM_RESULT* aResult, double aNow, double aSpan )
{
    if( !m_live || m_result != aResult )
    {
        m_liveRanges.clear();
        m_cursorX = std::nan( "" );
        m_playX = std::nan( "" );
    }

    m_live = true;
    m_result = aResult;
    m_span = aSpan;
    m_clock.Push( aNow, wall() );

    // En marcha, de mover la pantalla se encarga el reloj.
    if( !m_flowTimer.IsRunning() )
        flow();
}


void SCOPE_VIEW::SetResult( const SIM_RESULT* aResult )
{
    m_live = false;
    m_flowTimer.Stop();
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
    m_cursorBack = m_xMax - x;
    Refresh();

    if( OnCursorMoved )
        OnCursorMoved();
}


void SCOPE_VIEW::onPaint( wxPaintEvent& )
{
    wxAutoBufferedPaintDC dc( this );
    const THEME&          theme = THEME::Get();

    if( OnShown )
        OnShown();

    const double started = wall();
    struct TIMED
    {
        const SCOPE_VIEW& view;
        double            from;
        double&           cost;
        ~TIMED() { cost = 0.8 * cost + 0.2 * ( view.wall() - from ); }
    } timed{ *this, started, m_paintS };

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
            gc->DrawText( W( NetLabel( v.name ) ), x + FromDIP( 8 ), y + FromDIP( 4 ) );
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
        {
            const auto before = m_liveRanges.find( unit );
            ranges[unit] = m_live && before != m_liveRanges.end()
                                   ? SteadyRange( before->second, mm.first, mm.second )
                                   : PadRange( mm.first, mm.second );
        }

        if( m_live )
            m_liveRanges = ranges;

        auto yToScreen = [&]( double aY, const PLOT_RANGE& aRange )
        {
            return plot.GetBottom() - ( aY - aRange.lo ) / ( aRange.hi - aRange.lo ) * plot.height;
        };

        gc->SetFont( theme.SmallFont(), label );

        // Eje X.
        // En vivo los números se quedan (cuentan hacia atrás desde el presente) y las líneas
        // corren con la señal.
        const double        base = m_live ? m_xMax : 0.0;
        std::vector<double> xticks = m_result->xLog
                                             ? LogTicks( m_xMin, m_xMax )
                                             : NiceTicks( m_xMin - base, m_xMax - base,
                                                          std::max( 2, plot.width / FromDIP( 90 ) ) );

        if( m_live && xticks.size() > 1 )
        {
            const double step = ( xticks[1] - xticks[0] ) / 2.0;
            gc->SetPen( wxPen( grid.ChangeLightness( 125 ), 1 ) );

            for( double at = std::ceil( m_xMin / step ) * step; at < m_xMax; at += step )
            {
                const double px = xToScreen( at, plot );
                gc->StrokeLine( px, plot.y, px, plot.GetBottom() );
            }
        }

        for( double xt : xticks )
        {
            const double px = xToScreen( xt + base, plot );
            gc->SetPen( wxPen( grid, 1 ) );

            if( !m_live )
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

            std::vector<size_t> points;

            if( m_result->xLog )
            {
                points.resize( std::min( t.x.size(), t.y.size() ) );
                std::iota( points.begin(), points.end(), size_t( 0 ) );
            }
            else
            {
                points = PlotPoints( t.x, t.y, m_xMin, m_xMax, plot.width );
            }

            for( size_t k : points )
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

        // En vivo, la punta de cada curva: por ahí entra la señal.
        for( size_t i = 0; m_live && i < m_result->traces.size(); ++i )
        {
            const SIM_TRACE& t = m_result->traces[i];
            const double     v = t.visible ? InterpolateAt( t.x, t.y, m_xMax ) : std::nan( "" );

            if( !std::isfinite( v ) )
                continue;

            const double   px = plot.x + plot.width;
            const double   py = yToScreen( v, ranges[t.unit] );
            const wxColour c = TraceColour( i );
            gc->SetPen( *wxTRANSPARENT_PEN );
            gc->SetBrush( wxBrush( wxColour( c.Red(), c.Green(), c.Blue(), 70 ) ) );
            gc->DrawEllipse( px - FromDIP( 6 ), py - FromDIP( 6 ), FromDIP( 12 ), FromDIP( 12 ) );
            gc->SetBrush( wxBrush( c ) );
            gc->DrawEllipse( px - FromDIP( 3 ), py - FromDIP( 3 ), FromDIP( 6 ), FromDIP( 6 ) );
        }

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

            const wxString text = W( FormatEng( cursorX - base, m_result->xUnit, 4 ) );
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

        if( OnRowRemoved )
        {
            const double cx = size.x - FromDIP( 14 ), cy = y + FromDIP( 11 ), k = FromDIP( 3 );
            gc->SetPen( wxPen( theme.Muted(), FromDIP( 1 ) ) );
            gc->StrokeLine( cx - k, cy - k, cx + k, cy + k );
            gc->StrokeLine( cx - k, cy + k, cx + k, cy - k );
            asideW = FromDIP( 16 );
        }

        if( !row.aside.IsEmpty() )
        {
            double th = 0;
            gc->SetFont( theme.SmallFont(), row.dimmed ? theme.Dim() : theme.Muted() );
            double tw = 0;
            gc->GetTextExtent( row.aside, &tw, &th );
            gc->DrawText( row.aside, size.x - asideW - tw - FromDIP( 12 ), y + FromDIP( 5 ) );
            asideW += tw + FromDIP( 8 );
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
            if( OnRowRemoved && aEvent.GetPosition().x >= GetClientSize().x - FromDIP( 24 ) )
                OnRowRemoved( static_cast<int>( i ) );
            else if( OnRowClicked )
                OnRowClicked( static_cast<int>( i ) );

            return;
        }

        y += h;
    }
}


// ----------------------------------------------------------------- PROBE_SOURCE

PROBE_SOURCE::PROBE_SOURCE( wxWindow* aParent, char aTip, const wxString& aLabel ) :
        wxWindow( aParent, wxID_ANY, wxDefaultPosition, wxDefaultSize,
                  wxBORDER_NONE | wxFULL_REPAINT_ON_RESIZE ),
        m_tip( aTip ),
        m_label( aLabel )
{
    SetBackgroundStyle( wxBG_STYLE_PAINT );
    SetMinSize( FromDIP( wxSize( 120, 32 ) ) );
    SetCursor( wxCursor( wxCURSOR_HAND ) );
    Bind( wxEVT_PAINT, &PROBE_SOURCE::onPaint, this );

    for( const auto& type : { wxEVT_LEFT_DOWN, wxEVT_LEFT_DCLICK, wxEVT_LEFT_UP, wxEVT_MOTION,
                              wxEVT_ENTER_WINDOW, wxEVT_LEAVE_WINDOW } )
    {
        Bind( type, &PROBE_SOURCE::onMouse, this );
    }

    Bind( wxEVT_MOUSE_CAPTURE_LOST,
          [this]( wxMouseCaptureLostEvent& )
          {
              if( m_down && OnCancel )
                  OnCancel();

              finish();
          } );
}


void PROBE_SOURCE::SetChannel( size_t aChannel )
{
    m_channel = aChannel;
    Refresh();
}


void PROBE_SOURCE::finish()
{
    m_down = false;
    m_over.clear();
    SetCursor( wxCursor( wxCURSOR_HAND ) );
    Refresh();
}


void PROBE_SOURCE::onMouse( wxMouseEvent& aEvent )
{
    const wxEventType type = aEvent.GetEventType();
    const wxPoint     screen = ClientToScreen( aEvent.GetPosition() );

    if( type == wxEVT_LEFT_DOWN || type == wxEVT_LEFT_DCLICK )
    {
        m_down = true;
        SetCursor( wxCursor( wxCURSOR_CROSS ) );

        if( !HasCapture() )
            CaptureMouse();
    }
    else if( type == wxEVT_LEFT_UP && m_down )
    {
        if( HasCapture() )
            ReleaseMouse();

        finish();

        if( OnDrop )
            OnDrop( screen );
    }
    else if( type == wxEVT_MOTION && m_down )
    {
        m_over = OnDrag ? OnDrag( screen ) : wxString();
    }
    else if( type == wxEVT_ENTER_WINDOW || type == wxEVT_LEAVE_WINDOW )
    {
        m_hover = type == wxEVT_ENTER_WINDOW;
    }
    else
    {
        aEvent.Skip();
        return;
    }

    Refresh();
}


void PROBE_SOURCE::onPaint( wxPaintEvent& )
{
    wxAutoBufferedPaintDC dc( this );
    const THEME&          theme = THEME::Get();
    dc.SetBackground( wxBrush( GetParent()->GetBackgroundColour() ) );
    dc.Clear();

    std::unique_ptr<wxGraphicsContext> gc( wxGraphicsContext::Create( dc ) );

    if( !gc )
        return;

    const wxSize   size = GetClientSize();
    const wxColour colour = TraceColour( m_channel );
    gc->SetPen( wxPen( m_down || m_hover ? theme.Accent() : theme.Line(), FromDIP( 1 ) ) );
    gc->SetBrush( wxBrush( theme.Bg2() ) );
    gc->DrawRoundedRectangle( 1, 1, size.x - 2, size.y - 2, FromDIP( 6 ) );

    // La sonda: un círculo con el signo de lo que mide, igual que en el esquema.
    const double cx = FromDIP( 17 ), cy = size.y / 2.0, r = FromDIP( 8 );
    gc->SetPen( wxPen( wxColour( 0x16, 0x18, 0x1B ), FromDIP( 1 ) ) );
    gc->SetBrush( wxBrush( colour ) );
    gc->DrawEllipse( cx - r, cy - r, 2 * r, 2 * r );
    gc->SetPen( wxPen( wxColour( 0x16, 0x18, 0x1B ), FromDIP( 2 ) ) );

    if( m_tip == 'o' )
    {
        gc->SetBrush( wxBrush( wxColour( 0x16, 0x18, 0x1B ) ) );
        gc->DrawEllipse( cx - r / 3, cy - r / 3, 2 * r / 3, 2 * r / 3 );
    }
    else
    {
        gc->StrokeLine( cx - r / 2, cy, cx + r / 2, cy );

        if( m_tip == '+' )
            gc->StrokeLine( cx, cy - r / 2, cx, cy + r / 2 );
    }

    const wxString text = !m_down ? m_label : m_over.IsEmpty() ? T( "Suéltala en un cable" ) : m_over;
    double         tw = 0, th = 0;
    gc->SetFont( theme.Font(), theme.Text() );
    gc->GetTextExtent( text, &tw, &th );
    gc->DrawText( text, FromDIP( 33 ), ( size.y - th ) / 2 );
}


// --------------------------------------------------------------- AI_TOOLS_PANEL

namespace
{
constexpr double PLAY_MS = 8000.0;    ///< lo que tarda el recorrido completo
constexpr int    PLAY_TICK_MS = 40;
constexpr double PLAY_STEP = 0.01;
constexpr int    FOLLOW_TICK_MS = 300;
constexpr int    SETTLE_MS = 700;     ///< se vuelve a simular cuando la persona deja de editar
const char*      NO_PROBES = "Arrastra la sonda a un cable del esquema para ver su señal.";
const char*      ALL_HIDDEN = "Tus sondas están ocultas. Haz clic en su nombre para verlas.";
} // namespace


const std::vector<wxString>& AI_TOOLS_PANEL::Analyses()
{
    static const std::vector<wxString> analyses = {
        T( "En vivo" ),
        T( "Según el esquemático" ),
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
    simulate->SetToolTip( T( "Simular el esquemático con ngspice" ) );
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
    m_analysis->SetToolTip( T( "En vivo, el circuito corre sin parar y puedes mover sus fuentes e "
                               "interruptores. Los demás dan una medida fija." ) );

    m_speedButton = new FLAT_BUTTON( bar, wxID_ANY, T( "1×" ), FLAT_BUTTON::KIND::GHOST,
                                     ICON::NONE, ICON::CHEVRON_DOWN );
    m_speedButton->SetToolTip( T( "Velocidad y tiempo que cabe en la pantalla" ) );
    m_speedButton->Enable( false );

    m_simToolbar = new wxBoxSizer( wxHORIZONTAL );
    m_simToolbar->Add( simulate, 0, wxALIGN_CENTER_VERTICAL | wxRIGHT, FromDIP( 8 ) );
    m_simToolbar->Add( m_playButton, 0, wxALIGN_CENTER_VERTICAL );
    m_simToolbar->Add( m_stepButton, 0, wxALIGN_CENTER_VERTICAL );
    m_simToolbar->Add( m_resetButton, 0, wxALIGN_CENTER_VERTICAL );
    m_simToolbar->Add( m_speedButton, 0, wxALIGN_CENTER_VERTICAL | wxRIGHT, FromDIP( 10 ) );
    m_simToolbar->Add( m_analysis, 0, wxALIGN_CENTER_VERTICAL );

    wxBoxSizer* bs = new wxBoxSizer( wxHORIZONTAL );
    bs->Add( m_tabs, 0, wxALIGN_BOTTOM | wxLEFT, FromDIP( 8 ) );
    bs->AddStretchSpacer();
    bs->Add( m_simToolbar, 0, wxALIGN_CENTER_VERTICAL | wxRIGHT, FromDIP( 10 ) );

    m_bar = bar;
    m_optional = { m_analysis, m_speedButton, m_resetButton, m_stepButton, m_playButton };

    wxBoxSizer* bv = new wxBoxSizer( wxVERTICAL );
    bv->Add( bs, 1, wxEXPAND | wxTOP, FromDIP( 4 ) );
    bar->SetSizer( bv );

    m_book = new wxSimplebook( this );
    m_book->SetBackgroundColour( theme.Well() );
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
    simulate->Bind( wxEVT_BUTTON,
                    [this]( wxCommandEvent& )
                    {
                        if( m_live )
                            stopLive();
                        else
                            Simulate();
                    } );
    m_speedButton->Bind( wxEVT_BUTTON, [this]( wxCommandEvent& ) { onSpeedMenu(); } );
    m_playButton->Bind( wxEVT_BUTTON,
                        [this]( wxCommandEvent& )
                        {
                            if( m_live )
                                sendLive( { { "action", m_livePaused ? "resume" : "pause" } } );
                            else
                                setPlaying( !m_playTimer.IsRunning() );
                        } );
    m_stepButton->Bind( wxEVT_BUTTON,
                        [this]( wxCommandEvent& )
                        {
                            if( m_live )
                            {
                                sendLive( { { "action", "step" } } );
                                return;
                            }

                            setPlaying( false );
                            movePlayhead( m_playPos < 0 ? 0.0 : m_playPos + PLAY_STEP );
                        } );
    m_resetButton->Bind( wxEVT_BUTTON,
                         [this]( wxCommandEvent& )
                         {
                             if( m_live )
                             {
                                 startLive();
                                 return;
                             }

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
    m_followTimer.SetOwner( this );
    Bind( wxEVT_TIMER, [this]( wxTimerEvent& ) { onFollowTimer(); }, m_followTimer.GetId() );
}


AI_TOOLS_PANEL::~AI_TOOLS_PANEL()
{
    m_playTimer.Stop();
    m_followTimer.Stop();
    dropSnapshot();

    // Una respuesta del motor que llegue después ya no toca este panel.
    *m_alive = false;
}


wxWindow* AI_TOOLS_PANEL::buildSimulationPage( wxWindow* aParent )
{
    const THEME& theme = THEME::Get();
    wxPanel*     page = new wxPanel( aParent );
    page->SetBackgroundColour( theme.Well() );

    wxPanel* probes = MakeColumn( page, T( "Sondas" ),
                                  T( "Suéltala en un cable para ver su voltaje, o en una pieza "
                                     "para ver su corriente." ),
                                  FromDIP( 210 ), &m_probeList );

    // Las sondas se agarran de aquí. En el multímetro son dos puntas.
    auto makeSource = [&]( char aTip, const wxString& aLabel )
    {
        PROBE_SOURCE* source = new PROBE_SOURCE( probes, aTip, aLabel );
        source->SetToolTip( T( "Arrástrala hasta un cable o una pieza del esquema" ) );
        source->OnDrag = [this, source]( const wxPoint& aScreen )
        {
            SIM_PROBE probe;
            probe.tip = source->Tip();
            probe.channel = source->Tip() == '+' ? 0 : source->Tip() == '-' ? 1
                                                                            : m_probes.All().size();
            return OnDragProbe ? OnDragProbe( probe, aScreen ) : wxString();
        };
        source->OnDrop = [this]( const wxPoint& aScreen ) { dropProbe( aScreen ); };
        source->OnCancel = [this]()
        {
            if( OnCancelProbe )
                OnCancelProbe();
        };
        return source;
    };

    m_probeSource = makeSource( 'o', T( "Arrástrame a un cable" ) );
    m_plusSource = makeSource( '+', T( "Punta +" ) );
    m_minusSource = makeSource( '-', T( "Punta −" ) );
    m_plusSource->SetChannel( 0 );
    m_minusSource->SetChannel( 1 );

    wxSizer* body = static_cast<CARD*>( probes )->Body();
    body->Insert( 0, m_probeSource, 0, wxEXPAND | wxBOTTOM, FromDIP( 8 ) );
    body->Insert( 1, m_plusSource, 0, wxEXPAND | wxBOTTOM, FromDIP( 6 ) );
    body->Insert( 2, m_minusSource, 0, wxEXPAND | wxBOTTOM, FromDIP( 8 ) );
    m_plusSource->Hide();
    m_minusSource->Hide();

    m_probeList->OnRowClicked = [this]( int aRow )
    {
        if( m_result.kind == "op" || aRow < 0
                || aRow >= static_cast<int>( m_probes.All().size() ) )
        {
            return;
        }

        SIM_PROBE& probe = m_probes.All()[aRow];
        probe.hidden = !probe.hidden;

        if( const int trace = m_result.TraceOf( probe ); trace >= 0 )
            m_result.traces[trace].visible = !probe.hidden;

        m_probeList->SetRows( traceRows() );

        // Sin resultado todavía, la pantalla está diciendo otra cosa (que se prepara, un error).
        if( !m_result.traces.empty() )
            m_scope->SetMessage( scopeMessage() );

        updateReadings();
    };

    m_probeList->OnRowRemoved = [this]( int aRow )
    {
        if( m_result.kind == "op" )
            return;

        m_probes.Remove( aRow );
        probesChanged();
    };

    m_scope = new SCOPE_VIEW( page );
    m_scope->OnCursorMoved = [this]() { updateReadings(); };
    m_scope->OnShown = [this]()
    {
        // Vuelve a la vista después de pausarse por estar tapada.
        if( m_hiddenPause )
        {
            m_hiddenPause = false;
            CallAfter( [this]() { sendLive( { { "action", "resume" } } ); } );
        }
    };

    // Mandos de la simulación viva, justo bajo la pantalla.
    m_controlBar = new wxPanel( page );
    m_controlBar->SetBackgroundColour( theme.Well() );
    m_controlSizer = new wxWrapSizer( wxHORIZONTAL, wxREMOVE_LEADING_SPACES );
    m_controlBar->SetSizer( m_controlSizer );
    m_controlBar->Hide();

    // Lo que escribe el programa del microcontrolador mientras corre con el circuito.
    m_program = new wxStaticText( page, wxID_ANY, wxEmptyString, wxDefaultPosition, wxDefaultSize,
                                  wxST_NO_AUTORESIZE | wxST_ELLIPSIZE_END );
    m_program->Hide();

    wxPanel* readings = MakeColumn( page, T( "Lecturas" ),
                                    T( "Sin lecturas todavía. Aquí salen el mínimo, el máximo, la "
                                       "media, el valor eficaz y la frecuencia de cada sonda." ),
                                    FromDIP( 250 ), &m_readings );

    wxBoxSizer* hs = new wxBoxSizer( wxHORIZONTAL );
    hs->Add( probes, 0, wxEXPAND | wxRIGHT, FromDIP( 12 ) );
    wxBoxSizer* middle = new wxBoxSizer( wxVERTICAL );
    middle->Add( m_scope, 1, wxEXPAND );
    middle->Add( m_controlBar, 0, wxEXPAND | wxTOP, FromDIP( 6 ) );
    middle->Add( m_program, 0, wxEXPAND | wxTOP, FromDIP( 6 ) );
    hs->Add( middle, 1, wxEXPAND | wxRIGHT, FromDIP( 12 ) );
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

    m_simulate->SetMinSize( m_simulate->GetBestSize() );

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
                       if( ( !m_result.Empty() || m_live ) && !m_running )
                           Simulate();
                       else if( !m_running )
                           showResult(); // las puntas del multímetro o la sonda, según el caso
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
    m_drawer = aEditor == wxS( "eeschema" ) ? MakeDrawer( aEditor, aFrame ) : nullptr;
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


void AI_TOOLS_PANEL::ShowLive( const std::vector<std::string>& aProbes )
{
    const auto& ids = SimAnalysisIds();
    m_analysisIndex = std::find( ids.begin(), ids.end(), "live" ) - ids.begin();
    m_analysis->SetLabel( Analyses()[m_analysisIndex] );

    if( !aProbes.empty() )
    {
        m_probes = PROBE_SET();
        m_ownProbes = true;

        for( const std::string& name : aProbes )
        {
            SIM_PROBE  probe;
            const bool current = name.size() > 3 && ( name[0] == 'i' || name[0] == 'I' )
                                 && name[1] == '(' && name.back() == ')';
            probe.net = current ? name.substr( 2, name.size() - 3 ) : name;
            probe.tip = current ? 'a' : 'o';
            m_probes.Put( -1, probe );
        }
    }

    SetPage( SIMULATION );
    fitToolbar();
    startLive();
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

    if( SimAnalysisIds()[m_analysisIndex] == "live" )
    {
        startLive();
        return;
    }

    stopLive();

    if( schematic.IsEmpty() )
    {
        m_result = SIM_RESULT();
        showResult();
        m_scope->SetMessage( T( "No hay esquemático que simular: guarda el proyecto primero." ) );
        return;
    }

    nlohmann::json request = schematicRequest( schematic );
    request["cmd"] = "simulate";
    request["analysis"] = SimAnalysisIds()[m_analysisIndex];
    requestProbes( request );

    setPlaying( false );
    m_playPos = -1.0;
    m_running = true;
    m_simulate->SetLabel( T( "Simulando…" ) );
    m_simulate->Enable( false );
    fitToolbar();
    m_scope->SetMessage( T( "Simulando el esquemático con ngspice…" ) );

    std::weak_ptr<bool> alive = m_alive;
    const bool unsaved = m_unsaved;

    m_engine->Request( request,
                       [this, alive, unsaved]( const nlohmann::json& aEvent )
                       {
                           if( alive.expired() || !*alive.lock() )
                               return;

                           m_running = false;
                           dropSnapshot();
                           m_simulate->SetLabel( T( "Simular" ) );
                           m_simulate->Enable( true );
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
                           adoptProbes();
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


// --------------------------------------------------------------- simulación viva

nlohmann::json AI_TOOLS_PANEL::schematicRequest( const wxString& aSchematic )
{
    nlohmann::json request = { { "schematic", std::string( aSchematic.ToUTF8() ) } };

    if( wxString cli = kicadCliPath(); !cli.IsEmpty() )
        request["kicad_cli"] = std::string( cli.ToUTF8() );

    dropSnapshot();
    m_unsaved = m_frame && m_frame->IsContentModified();

    if( !m_unsaved || !m_drawer )
        return request;

    // Con cambios sin guardar se simula una copia de lo que hay en pantalla.
    wxString dir = wxFileName::CreateTempFileName( wxS( "kicad_ai_sim" ) );

    if( dir.IsEmpty() )
        return request;

    wxRemoveFile( dir );

    if( !wxFileName::Mkdir( dir, wxS_DIR_DEFAULT, wxPATH_MKDIR_FULL ) )
        return request;

    m_snapshotDir = dir;
    const nlohmann::json copy = m_drawer( { { "op", "snapshot" },
                                            { "dir", std::string( dir.ToUTF8() ) } } );

    if( copy.value( "ok", false ) && copy.contains( "path" ) && copy.contains( "source" ) )
    {
        request["schematic"] = copy["path"];
        request["source"] = copy["source"];
        m_unsaved = false;
    }

    return request;
}


void AI_TOOLS_PANEL::dropSnapshot()
{
    if( !m_snapshotDir.IsEmpty() )
        wxFileName::Rmdir( m_snapshotDir, wxPATH_RMDIR_RECURSIVE );

    m_snapshotDir.clear();
}


void AI_TOOLS_PANEL::sendLive( nlohmann::json aRequest )
{
    if( !m_engine || !m_live )
        return;

    aRequest["cmd"] = "sim_live";
    std::weak_ptr<bool> alive = m_alive;

    m_engine->Request( aRequest,
                       [this, alive]( const nlohmann::json& aEvent )
                       {
                           if( alive.expired() || !*alive.lock() )
                               return;

                           if( m_live && aEvent.value( "type", "" ) == "error" )
                               m_scope->SetTitle( W( aEvent.value( "text", "" ) ) );
                       } );
}


void AI_TOOLS_PANEL::TurnSwitch( const std::string& aRef, bool aClosed )
{
    sendLive( { { "action", "set" }, { "control", aRef },
                { "change", { { "value", aClosed ? 1.0 : 0.0 } } } } );
}


int AI_TOOLS_PANEL::editCount() const
{
    // Cada cambio, deshacer o rehacer mueve al menos una de las dos cuentas.
    return m_frame ? 100003 * m_frame->GetUndoCommandCount() + m_frame->GetRedoCommandCount() : 0;
}


void AI_TOOLS_PANEL::onFollowTimer()
{
    if( !m_follow )
    {
        m_followTimer.Stop();
        return;
    }

    const wxLongLong now = wxGetUTCTimeMillis();

    if( const int count = editCount(); count != m_editSeen )
    {
        m_editSeen = count;
        m_editAt = now;
        m_edited = true;
    }

    // Espera a que la persona termine, a que la pantalla esté a la vista y a que no esté en pausa.
    if( !m_edited || now - m_editAt < SETTLE_MS || !m_scope->IsShownOnScreen()
            || ( m_live && m_livePaused && !m_hiddenPause ) || wxGetMouseState().LeftIsDown() )
    {
        return;
    }

    m_keep = m_live ? m_controls : nlohmann::json();
    startLive( true );
}


void AI_TOOLS_PANEL::startLive( bool aAgain )
{
    const wxString schematic = schematicPath();

    if( schematic.IsEmpty() )
    {
        stopLive();
        m_result = SIM_RESULT();
        showResult();
        m_scope->SetMessage( T( "No hay esquemático que simular: guarda el proyecto primero." ) );
        return;
    }

    setPlaying( false );
    m_playPos = -1.0;

    if( aAgain )
    {
        // La señal anterior se queda a la vista mientras se prepara la nueva.
        m_scope->StopFlow();
        m_scope->SetTitle( T( "Actualizando con tus cambios…" ) );
    }
    else
    {
        m_keep = nlohmann::json();
        m_result = SIM_RESULT();
        showResult();
        m_scope->SetMessage( T( "Preparando el circuito…" ) );
    }

    m_follow = true;
    m_edited = false;
    m_editSeen = editCount();
    m_followTimer.Start( FOLLOW_TICK_MS );

    nlohmann::json request = schematicRequest( schematic );
    request["cmd"] = "sim_live";
    request["action"] = "start";
    requestProbes( request );

    if( m_wantedWindow > 0.0 )
        request["window"] = m_wantedWindow;

    const int id = ++m_liveId;
    m_live = true;
    m_livePaused = false;
    m_hiddenPause = false;
    m_liveNow = 0.0;
    m_liveSpeed = 1.0;
    m_serial.clear();
    showProgram( wxEmptyString );
    showDamage( nlohmann::json::array() );
    updateLiveButtons();

    std::weak_ptr<bool> alive = m_alive;
    m_engine->Request( request,
                       [this, alive, id]( const nlohmann::json& aEvent )
                       {
                           if( !alive.expired() && *alive.lock() && id == m_liveId )
                               onLiveEvent( aEvent );
                       } );
}


void AI_TOOLS_PANEL::stopLive()
{
    m_follow = false;

    if( !m_live )
        return;

    sendLive( { { "action", "stop" } } );
    ++m_liveId;
    m_live = false;
    showDamage( nlohmann::json::array() );
    m_scope->StopFlow();
    dropSnapshot();
    showControls( nlohmann::json::array() );
    updateLiveButtons();

    if( m_result.traces.empty() )
        m_scope->SetMessage( T( "Pulsa Simular para ver las señales de tu esquemático." ) );
    else
        m_scope->SetTitle( T( "Detenida · " ) + m_liveTitle );
}


void AI_TOOLS_PANEL::showProgram( const wxString& aText, bool aError )
{
    const bool show = !aText.IsEmpty();
    wxString   tip;

    for( const wxString& line : m_serial )
        tip << ( tip.IsEmpty() ? wxS( "" ) : wxS( "\n" ) ) << line;

    m_program->SetForegroundColour( aError ? THEME::Get().Error() : THEME::Get().Dim() );
    m_program->SetLabel( wxControl::EscapeMnemonics( aText ) );
    m_program->SetToolTip( tip.IsEmpty() ? aText : tip );

    if( m_program->IsShown() != show )
    {
        m_program->Show( show );
        m_program->GetParent()->Layout();
    }

    m_program->Refresh();
}


void AI_TOOLS_PANEL::updateLiveButtons()
{
    m_simulate->SetLabel( m_live ? T( "Detener" ) : T( "Simular" ) );
    static_cast<FLAT_BUTTON*>( m_simulate )->SetIcon( m_live ? ICON::STOP : ICON::PLAY );
    m_playButton->SetIcon( m_live && !m_livePaused ? ICON::PAUSE : ICON::PLAY );
    m_playButton->SetToolTip( !m_live        ? T( "Recorrer la señal" )
                              : m_livePaused ? T( "Seguir" )
                                             : T( "Pausar" ) );
    m_resetButton->SetToolTip( m_live ? T( "Empezar de nuevo" ) : T( "Volver al principio" ) );

    const bool ready = m_live && m_result.kind == "live";
    m_playButton->Enable( ready );
    m_stepButton->Enable( ready );
    m_resetButton->Enable( ready );
    m_speedButton->Enable( ready );
    m_speedButton->SetLabel( W( FormatEng( m_liveSpeed, "", 3 ) ) + wxS( "×" ) );
    fitToolbar();
}


void AI_TOOLS_PANEL::onLiveEvent( const nlohmann::json& aEvent )
{
    const std::string type = aEvent.value( "type", "" );

    if( type == "sim_data" )
    {
        const auto t = aEvent.find( "t" );
        const auto v = aEvent.find( "v" );

        if( t == aEvent.end() || v == aEvent.end() || !t->is_array() || t->empty()
            || v->size() != m_result.traces.size() )
        {
            return;
        }

        m_liveNow = t->back().get<double>();

        for( size_t i = 0; i < m_result.traces.size(); ++i )
        {
            SIM_TRACE& trace = m_result.traces[i];

            for( size_t k = 0; k < t->size() && k < ( *v )[i].size(); ++k )
            {
                trace.x.push_back( ( *t )[k].get<double>() );
                trace.y.push_back( ( *v )[i][k].get<double>() );
            }

            // Se guarda lo que cabe en la pantalla y un poco más.
            const auto keep = std::lower_bound( trace.x.begin(), trace.x.end(),
                                                m_liveNow - 1.2 * m_liveWindow );
            trace.y.erase( trace.y.begin(), trace.y.begin() + ( keep - trace.x.begin() ) );
            trace.x.erase( trace.x.begin(), keep );
        }

        m_scope->SetLive( &m_result, m_liveNow, m_liveWindow );

        // Las lecturas a un ritmo que se pueda leer.
        if( m_livePaused || ++m_liveTicks % 6 == 0 )
            updateReadings();

        // Tapada no se ve: no gasta procesador.
        if( !m_livePaused && !m_hiddenPause && !m_scope->IsShownOnScreen() )
        {
            m_hiddenPause = true;
            sendLive( { { "action", "pause" } } );
        }
    }
    else if( type == "sim_start" )
    {
        dropSnapshot();
        m_result = ParseSimulation( aEvent );
        m_result.kind = "live";
        m_result.xUnit = "s";
        m_liveWindow = aEvent.value( "window", 1e-3 );
        m_liveTitle = W( m_result.title );
        m_motion = aEvent.value( "motion", nlohmann::json::object() );
        m_relays = aEvent.value( "relays", nlohmann::json::object() );

        if( const nlohmann::json assumed = aEvent.value( "assumed", nlohmann::json::array() );
            !assumed.empty() )
        {
            m_liveTitle << T( " · puse " );

            for( size_t i = 0; i < assumed.size(); ++i )
                m_liveTitle << ( i ? wxS( ", " ) : wxS( "" ) ) << W( assumed[i].get<std::string>() );
        }

        if( m_unsaved )
            m_liveTitle << T( " · se simuló lo guardado" );

        if( m_serial.empty() )
            showProgram( W( aEvent.value( "program", "" ) ) );

        showDamage( aEvent.value( "damage", nlohmann::json::array() ) );
        adoptProbes();
        m_scope->SetMessage( scopeMessage() );
        m_scope->SetLive( &m_result, m_liveNow, m_liveWindow );
        m_probeList->SetRows( traceRows() );
        updateReadings();
        pushProbes();

        updateLiveButtons();
    }
    else if( type == "sim_state" )
    {
        onLiveState( aEvent );
    }
    else if( type == "sim_relays" )
    {
        m_relays = aEvent.value( "relays", nlohmann::json::object() );
        showSwitches();
    }
    else if( type == "sim_damage" )
    {
        showDamage( aEvent.value( "damage", nlohmann::json::array() ) );
    }
    else if( type == "sim_wait" )
    {
        m_scope->SetMessage( W( aEvent.value( "text", "" ) ) );
    }
    else if( type == "sim_serial" )
    {
        const std::string error = aEvent.value( "error", "" );

        for( const nlohmann::json& line : aEvent.value( "lines", nlohmann::json::array() ) )
        {
            if( line.is_string() )
                m_serial.push_back( W( line.get<std::string>() ) );
        }

        if( m_serial.size() > 20 )
            m_serial.erase( m_serial.begin(), m_serial.end() - 20 );

        if( !error.empty() )
            showProgram( W( error ), true );
        else if( !m_serial.empty() && !m_burned )
            showProgram( wxS( "> " ) + m_serial.back() );
    }
    else if( type == "error" )
    {
        m_scope->SetMessage( W( aEvent.value( "text", "" ) ) );
    }
    else if( type == "done" )
    {
        m_live = false;
        m_scope->StopFlow();
        dropSnapshot();
        showControls( nlohmann::json::array() );
        updateLiveButtons();

        if( m_result.traces.empty() && m_scope->Message().IsEmpty() )
            m_scope->SetMessage( T( "La simulación se detuvo." ) );
        else if( !m_result.traces.empty() )
            m_scope->SetTitle( T( "Detenida · " ) + m_liveTitle );
    }
}


/// Lo que se quemó: qué y por qué en el panel, y la explosión en el esquema.
void AI_TOOLS_PANEL::showDamage( const nlohmann::json& aFaults )
{
    std::vector<std::string> refs;
    wxString                 text;

    for( const nlohmann::json& fault : aFaults )
    {
        refs.push_back( fault.value( "ref", "" ) );
        text << ( text.IsEmpty() ? wxS( "" ) : wxS( "\n" ) ) << W( fault.value( "text", "" ) );
    }

    m_burned = !refs.empty();

    if( m_burned )
        showProgram( text, true );

    if( OnBurned )
        OnBurned( refs );
}


void AI_TOOLS_PANEL::onLiveState( const nlohmann::json& aEvent )
{
    const bool paused = aEvent.value( "paused", false );
    m_livePaused = paused;
    m_liveSpeed = aEvent.value( "speed", 1.0 );
    m_liveRate = aEvent.value( "rate", 0.0 );

    // «En vivo · 1,25 ms por segundo»: así se sabe si va más lento que el circuito de verdad.
    wxString title = paused ? T( "En pausa" ) : T( "En vivo" );

    m_scope->SetFlow( m_liveRate, paused );

    if( m_liveRate >= 0.999 && m_liveRate <= 1.001 )
        title << T( " · tiempo real" );
    else
        title << wxS( " · " ) << W( FormatEng( m_liveRate, "s", 3 ) ) << T( " por segundo" );

    m_scope->SetTitle( title + wxS( " · " ) + m_liveTitle );
    showControls( aEvent.value( "controls", nlohmann::json::array() ) );
    updateLiveButtons();

    // Tras un cambio en el esquema, los interruptores siguen como los dejó la persona.
    const nlohmann::json keep = std::exchange( m_keep, nlohmann::json() );

    for( const nlohmann::json& before : keep )
    {
        for( const nlohmann::json& now : aEvent.value( "controls", nlohmann::json::array() ) )
        {
            if( before.value( "kind", "" ) == "switch" && now.value( "kind", "" ) == "switch"
                    && before.value( "id", "" ) == now.value( "id", "" )
                    && before.value( "value", 0.0 ) != now.value( "value", 0.0 ) )
            {
                TurnSwitch( now.value( "id", "" ), before.value( "value", 0.0 ) != 0.0 );
            }
        }
    }
}


void AI_TOOLS_PANEL::onSpeedMenu()
{
    static const double speeds[] = { 0.125, 0.25, 0.5, 1, 2, 4, 8, 16 };
    const int           count = static_cast<int>( std::size( speeds ) );
    const MENU_IDS      ids( count + 3 );
    wxMenu              menu;

    for( int i = 0; i < count; ++i )
        menu.AppendRadioItem( ids[i], W( FormatEng( speeds[i], "", 3 ) ) + wxS( "×" ) )
                ->Check( speeds[i] == m_liveSpeed );

    menu.AppendSeparator();
    menu.Append( ids[count], T( "Ver el doble de tiempo" ) );
    menu.Append( ids[count + 1], T( "Ver la mitad de tiempo" ) );
    menu.Append( ids[count + 2], T( "Tiempo automático" ) );

    menu.Bind( wxEVT_MENU,
               [&]( wxCommandEvent& aEvent )
               {
                   if( !ids.Contains( aEvent.GetId() ) )
                       return;

                   const int i = ids.Index( aEvent.GetId() );

                   if( i < count )
                   {
                       sendLive( { { "action", "speed" }, { "value", speeds[i] } } );
                       return;
                   }

                   // El paso de cálculo depende de la pantalla, así que se empieza de nuevo.
                   m_wantedWindow = i == count       ? 2.0 * m_liveWindow
                                    : i == count + 1 ? 0.5 * m_liveWindow
                                                     : 0.0;
                   startLive();
               } );

    m_speedButton->GetParent()->PopupMenu(
            &menu, m_speedButton->GetPosition() + wxPoint( 0, m_speedButton->GetSize().y ) );
}


/// Los interruptores y los relés, para verlos moverse y accionarlos en el esquema.
void AI_TOOLS_PANEL::showSwitches()
{
    if( !OnSwitches )
        return;

    std::vector<SIM_SWITCH> switches;

    auto add = [&]( SIM_SWITCH aSwitch )
    {
        aSwitch.units = ParseMotion( m_motion.value( aSwitch.ref, nlohmann::json() ) );
        switches.push_back( std::move( aSwitch ) );
    };

    for( const nlohmann::json& c : m_controls )
    {
        if( c.value( "kind", "" ) == "switch" )
            add( { c.value( "id", "" ), c.value( "value", 0.0 ) != 0.0,
                   c.value( "momentary", false ), c.value( "rest", 0.0 ) != 0.0 } );
    }

    if( m_live )
    {
        for( const auto& [ref, pulled] : m_relays.items() )
            add( { ref, pulled.is_boolean() && pulled.get<bool>(), false, false, true } );
    }

    OnSwitches( switches );
}


void AI_TOOLS_PANEL::showControls( const nlohmann::json& aControls )
{
    const bool same = aControls.size() == m_controlButtons.size();
    m_controls = aControls;
    showSwitches();

    if( !same )
    {
        m_controlSizer->Clear( true );
        m_controlButtons.clear();

        for( size_t i = 0; i < aControls.size(); ++i )
        {
            FLAT_BUTTON* button = new FLAT_BUTTON( m_controlBar, wxID_ANY, wxEmptyString,
                                                   FLAT_BUTTON::KIND::SECONDARY, ICON::LEVEL );
            const std::string kind = aControls[i].value( "kind", "" );
            button->Bind( wxEVT_BUTTON,
                          [this, i, kind]( wxCommandEvent& )
                          {
                              if( kind == "wave" )
                                  onControlMenu( i );
                              else if( i < m_controls.size() )
                                  sendLive( { { "action", "set" },
                                              { "control", m_controls[i].value( "id", "" ) } } );
                          } );
            button->Bind( wxEVT_RIGHT_UP,
                          [this, i]( wxMouseEvent& ) { CallAfter( [this, i]() { onControlMenu( i ); } ); } );
            m_controlSizer->Add( button, 0, wxRIGHT | wxBOTTOM, FromDIP( 6 ) );
            m_controlButtons.push_back( button );
        }
    }

    for( size_t i = 0; i < m_controlButtons.size(); ++i )
    {
        const nlohmann::json& c = aControls[i];
        FLAT_BUTTON*          button = m_controlButtons[i];
        const std::string     kind = c.value( "kind", "" );
        wxString              label = W( c.value( "label", "" ) );

        if( kind == "wave" )
        {
            const std::string shape = c.value( "shape", "" );
            button->SetIcon( shape == "triangle" ? ICON::WAVE_TRIANGLE
                             : shape == "square" ? ICON::WAVE_SQUARE
                                                 : ICON::WAVE_SINE );
            label << wxS( "  " ) << W( FormatEng( c.value( "freq", 0.0 ), "Hz" ) ) << wxS( " · " )
                  << W( FormatEng( c.value( "amp", 0.0 ), "V" ) );
            button->SetToolTip( T( "Cambiar la forma, la frecuencia o la amplitud" ) );
        }
        else
        {
            const double value = c.value( "value", 0.0 );
            const bool   on = value != 0.0;

            if( kind == "switch" )
            {
                button->SetIcon( on ? ICON::SWITCH_CLOSED : ICON::SWITCH_OPEN );
                button->SetToolTip( T( "Tocar para cerrar o abrir, aquí o en el esquema" ) );
            }
            else
            {
                button->SetIcon( ICON::LEVEL );
                label << wxS( "  " ) << W( FormatEng( value, "V" ) );
                button->SetToolTip( T( "Tocar para encender o apagar; botón derecho para elegir la "
                                       "tensión" ) );
            }

            button->SetIconColour( on ? THEME::Get().Accent() : wxNullColour );
        }

        button->SetLabel( label );
        button->SetMinSize( button->GetBestSize() );
    }

    const bool show = !m_controlButtons.empty();

    if( !same || m_controlBar->IsShown() != show )
    {
        m_controlBar->Show( show );
        m_controlBar->GetParent()->Layout();
    }

    m_controlBar->Layout();
}


wxString AI_TOOLS_PANEL::askValue( const wxString& aTitle, const wxString& aNow )
{
    wxTextEntryDialog dialog( wxGetTopLevelParent( this ), aTitle, T( "Simulación en vivo" ), aNow );
    return dialog.ShowModal() == wxID_OK ? dialog.GetValue() : wxString();
}


void AI_TOOLS_PANEL::onControlMenu( size_t aControl )
{
    if( aControl >= m_controls.size() || aControl >= m_controlButtons.size() )
        return;

    const nlohmann::json c = m_controls[aControl];
    const std::string    kind = c.value( "kind", "" );

    if( kind == "switch" )
        return;

    struct ITEM
    {
        wxString       label;
        nlohmann::json change;
        std::string    ask;     ///< lo que hay que preguntar: freq, amp, offset o value
    };

    std::vector<ITEM> items;
    const std::string shape = c.value( "shape", "" );

    if( kind == "wave" )
    {
        const double freq = c.value( "freq", 1.0 );
        const double amp = c.value( "amp", 1.0 );
        items = { { T( "Seno" ), { { "shape", "sine" } }, "" },
                  { T( "Triangular" ), { { "shape", "triangle" } }, "" },
                  { T( "Cuadrada" ), { { "shape", "square" } }, "" },
                  { T( "Frecuencia ×2" ), { { "freq", 2 * freq } }, "" },
                  { T( "Frecuencia ÷2" ), { { "freq", freq / 2 } }, "" },
                  { T( "Otra frecuencia…" ), {}, "freq" },
                  { T( "Amplitud ×2" ), { { "amp", 2 * amp } }, "" },
                  { T( "Amplitud ÷2" ), { { "amp", amp / 2 } }, "" },
                  { T( "Otra amplitud…" ), {}, "amp" },
                  { T( "Nivel medio…" ), {}, "offset" } };
    }
    else
    {
        const double nominal = c.value( "nominal", 0.0 );

        for( double part : { 0.0, 0.25, 0.5, 0.75, 1.0 } )
            items.push_back( { W( FormatEng( nominal * part, "V" ) ),
                               { { "value", nominal * part } }, "" } );

        items.push_back( { T( "Otra tensión…" ), {}, "value" } );
    }

    const MENU_IDS ids( static_cast<int>( items.size() ) );
    wxMenu         menu;
    int            chosen = -1;

    for( size_t i = 0; i < items.size(); ++i )
    {
        if( kind == "wave" && ( i == 3 || i == 6 ) )
            menu.AppendSeparator();

        if( kind == "wave" && i < 3 )
            menu.AppendCheckItem( ids[static_cast<int>( i )], items[i].label )
                    ->Check( items[i].change["shape"] == shape );
        else
            menu.Append( ids[static_cast<int>( i )], items[i].label );
    }

    menu.Bind( wxEVT_MENU,
               [&]( wxCommandEvent& aEvent )
               {
                   if( ids.Contains( aEvent.GetId() ) )
                       chosen = ids.Index( aEvent.GetId() );
               } );

    FLAT_BUTTON* button = m_controlButtons[aControl];
    m_controlBar->PopupMenu( &menu, button->GetPosition() + wxPoint( 0, button->GetSize().y ) );

    if( chosen < 0 )
        return;

    nlohmann::json change = items[chosen].change;

    if( const std::string ask = items[chosen].ask; !ask.empty() )
    {
        const wxString text = askValue( W( c.value( "label", "" ) ) + wxS( " · " )
                                                + items[chosen].label,
                                        W( FormatEng( c.value( ask, 0.0 ),
                                                      ask == "freq" ? "Hz" : "V", 4 ) ) );

        if( text.IsEmpty() )
            return;

        const double value = ParseEng( std::string( text.ToUTF8() ) );

        if( !std::isfinite( value ) || ( ask == "freq" && value <= 0 ) )
        {
            m_scope->SetTitle( T( "No entiendo ese valor. Prueba con algo como 2,2k o 500m." ) );
            return;
        }

        change = { { ask, value } };
    }

    sendLive( { { "action", "set" }, { "control", c.value( "id", "" ) }, { "change", change } } );
}


std::vector<ROW_LIST::ROW> AI_TOOLS_PANEL::traceRows() const
{
    std::vector<ROW_LIST::ROW> rows;
    const auto&                probes = m_probes.All();

    for( size_t i = 0; i < probes.size(); ++i )
    {
        const int     trace = m_result.TraceOf( probes[i] );
        ROW_LIST::ROW row;
        row.colour = TraceColour( trace >= 0 ? trace : i );
        row.text = W( NetLabel( probes[i].net ) );
        row.aside = trace < 0 && !m_result.nets.empty() ? T( "no está en el circuito" )
                    : probes[i].hidden                  ? T( "oculta" )
                    : probes[i].Current()               ? T( "corriente" )
                    : m_result.kind == "ac"             ? T( "ganancia" )
                                                        : T( "voltaje" );
        row.dimmed = probes[i].hidden;
        rows.push_back( row );
    }

    return rows;
}


// ----------------------------------------------------------------------- sondas

void AI_TOOLS_PANEL::requestProbes( nlohmann::json& aRequest ) const
{
    // Sin sondas no se mide nada: ninguna sale sola.
    aRequest["auto"] = false;

    if( m_ownProbes )
        aRequest["probes"] = m_probes.Requests();
}


/// Mientras la persona no toque ninguna, se enseñan las que trae el banco del proyecto.
void AI_TOOLS_PANEL::adoptProbes()
{
    if( !m_ownProbes )
    {
        m_probes = PROBE_SET();

        for( size_t i = 0; i < m_result.traces.size(); ++i )
        {
            SIM_PROBE probe;
            probe.net = m_result.traces[i].name;
            probe.tip = m_result.traces[i].unit == "A" ? 'a' : 'o';
            m_probes.Put( -1, probe );
        }
    }

    for( const SIM_PROBE& probe : m_probes.All() )
    {
        if( const int trace = m_result.TraceOf( probe ); trace >= 0 )
            m_result.traces[trace].visible = !probe.hidden;
    }
}


/// Las marcas sobre el esquema, cada una con el color de su curva.
wxString AI_TOOLS_PANEL::scopeMessage() const
{
    // El multímetro enseña lecturas, no curvas.
    if( m_result.kind == "op" )
        return wxString();

    if( m_result.traces.empty() )
        return T( NO_PROBES );

    return m_probes.AllHidden() ? T( ALL_HIDDEN ) : wxString();
}


void AI_TOOLS_PANEL::pushProbes()
{
    std::vector<SIM_PROBE> marks = m_probes.All();

    for( size_t i = 0; i < marks.size(); ++i )
    {
        const int trace = m_result.TraceOf( marks[i] );
        marks[i].channel = trace >= 0 ? trace : i;
    }

    if( SimAnalysisIds()[m_analysisIndex] == "op" )
    {
        marks.clear();

        for( const auto& [net, tip] : { std::pair( m_positive, '+' ), std::pair( m_negative, '-' ) } )
        {
            SIM_PROBE probe;
            probe.net = net;
            probe.tip = tip;
            probe.channel = tip == '+' ? 0 : 1;

            if( !net.empty() )
                marks.push_back( probe );
        }
    }

    m_probeSource->SetChannel( marks.size() );

    if( OnProbes )
        OnProbes( marks );
}


void AI_TOOLS_PANEL::probesChanged()
{
    m_ownProbes = true;
    m_probeList->SetRows( traceRows() );
    pushProbes();

    if( m_live )
        sendLive( { { "action", "probes" }, { "probes", m_probes.Requests() } } );
    else if( !m_result.nets.empty() )
        Simulate();
}


void AI_TOOLS_PANEL::dropProbe( const wxPoint& aScreen )
{
    const std::optional<SIM_PROBE> probe = OnDropProbe ? OnDropProbe( aScreen ) : std::nullopt;

    if( !probe )
        return;

    if( probe->tip == '+' || probe->tip == '-' )
    {
        ( probe->tip == '+' ? m_positive : m_negative ) =
                IsGroundNet( probe->net ) ? "GND" : m_result.ValueName( probe->net );
        showResult();
        return;
    }

    if( !probe->Current() && IsGroundNet( probe->net ) )
    {
        m_scope->SetTitle( T( "GND siempre está a 0 V: es la referencia de las demás sondas" ) );
        return;
    }

    m_probes.Put( -1, *probe );
    probesChanged();
}


void AI_TOOLS_PANEL::MoveProbe( const SIM_PROBE& aFrom, const SIM_PROBE& aTo )
{
    if( aFrom.tip == '+' || aFrom.tip == '-' )
    {
        ( aFrom.tip == '+' ? m_positive : m_negative ) =
                IsGroundNet( aTo.net ) ? "GND" : m_result.ValueName( aTo.net );
        showResult();
        return;
    }

    // Quien mueve una sonda quiere ver lo que mide, aunque estuviera oculta.
    SIM_PROBE moved = aTo;
    moved.hidden = false;
    m_probes.Put( m_probes.Find( aFrom ), moved );
    probesChanged();
}


void AI_TOOLS_PANEL::showResult()
{
    const bool hasTraces = !m_result.traces.empty();
    m_playButton->Enable( hasTraces );
    m_stepButton->Enable( hasTraces );
    m_resetButton->Enable( hasTraces );
    const bool op = SimAnalysisIds()[m_analysisIndex] == "op";
    double     voltage;

    if( m_plusSource->IsShown() != op )
    {
        m_probeSource->Show( !op );
        m_plusSource->Show( op );
        m_minusSource->Show( op );
        m_plusSource->GetParent()->Layout();
    }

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
    }

    pushProbes();

    if( m_result.Empty() )
    {
        m_scope->SetResult( nullptr );
        m_scope->SetTitle( T( "Osciloscopio" ) );
        m_scope->SetMessage( m_result.nets.empty()
                                     ? T( "Pulsa Simular para ver las señales de tu esquemático." )
                                     : T( NO_PROBES ) );
        m_probeList->SetRows( op ? std::vector<ROW_LIST::ROW>() : traceRows() );
        m_readings->SetRows( {} );
        return;
    }

    wxString title = m_result.kind == "op" ? T( "Multímetro · punto de operación" )
                     : m_result.kind == "ac" ? T( "Respuesta en frecuencia" )
                                             : T( "Osciloscopio" );
    title << wxS( " · " ) << W( m_result.title ) << wxS( " · " ) << W( m_result.analysis );

    if( !m_result.bench.empty() )
        title << wxS( " · " ) << W( m_result.bench );

    m_scope->SetMessage( scopeMessage() );
    m_scope->SetTitle( title );
    m_scope->SetResult( &m_result );

    std::vector<ROW_LIST::ROW> rows;

    if( m_result.kind == "op" )
    {
        rows.push_back( { TraceColour( 0 ), W( NetLabel( m_positive ) ), wxEmptyString, wxS( "+" ) } );
        rows.push_back( { TraceColour( 1 ), W( NetLabel( m_negative ) ), wxEmptyString,
                          wxString::FromUTF8( "−" ) } );
    }
    else
    {
        rows = traceRows();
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
            row.text = W( NetLabel( v.name ) );
            row.aside = W( FormatEng( v.value, v.unit, 4 ) );
            rows.push_back( row );
        }

        m_readings->SetRows( std::move( rows ) );
        return;
    }

    const double               cursor = m_scope->CursorX();
    std::vector<ROW_LIST::ROW> rows;

    // En la lista de sondas también, porque las lecturas se ocultan si el panel es estrecho.
    for( size_t row = 0; row < m_probes.All().size(); ++row )
    {
        const int i = m_result.TraceOf( m_probes.All()[row] );

        if( i < 0 )
            continue;

        const SIM_TRACE& t = m_result.traces[i];
        wxString         aside = t.unit == "A"    ? T( "corriente" )
                                 : t.unit == "dB" ? T( "ganancia" )
                                                  : T( "voltaje" );

        if( t.visible && std::isfinite( cursor ) )
            aside = W( FormatEng( InterpolateAt( t.x, t.y, cursor ), t.unit, 3 ) );

        m_probeList->SetAside( row, aside );
    }

    for( size_t i = 0; i < m_result.traces.size(); ++i )
    {
        const SIM_TRACE& t = m_result.traces[i];

        if( !t.visible )
            continue;

        wxString detail;

        if( std::isfinite( cursor ) )
        {
            detail << T( "En " )
                   << W( FormatEng( m_result.kind == "live" ? cursor - m_scope->Now() : cursor,
                                    m_result.xUnit, 4 ) ) << wxS( ": " )
                   << W( FormatEng( InterpolateAt( t.x, t.y, cursor ), t.unit, 4 ) ) << wxS( "\n" );
        }

        const TRACE_STATS s = ComputeStats( t.x, t.y );
        detail << T( "Mín " ) << W( FormatEng( s.min, t.unit ) ) << T( " · Máx " )
               << W( FormatEng( s.max, t.unit ) );

        if( m_result.kind == "tran" || m_result.kind == "live" )
        {
            detail << T( "\nMedia " ) << W( FormatEng( s.mean, t.unit ) ) << T( " · Eficaz " )
                   << W( FormatEng( s.rms, t.unit ) );

            if( s.freq > 0 )
                detail << T( "\nFrecuencia " ) << W( FormatEng( s.freq, "Hz" ) );
        }

        rows.push_back( { TraceColour( i ), W( NetLabel( t.name ) ), detail, wxEmptyString, false } );
    }

    m_readings->SetEmptyText( T( "Todas las sondas están ocultas." ) );
    m_readings->SetRows( std::move( rows ) );
}


} // namespace AI_DOCK
