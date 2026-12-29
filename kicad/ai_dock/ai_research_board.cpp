/*
 * KiCad AI - paneles nativos de IA para KiCad
 * Copyright (C) 2026 Niko Vanetti y colaboradores
 * SPDX-License-Identifier: GPL-3.0-or-later
 */

#include "ai_research_board.h"

#include "ai_activity.h"
#include "ai_dock_theme.h"
#include "ai_float_card.h"

#include <algorithm>
#include <cmath>
#include <memory>

#include <wx/control.h>
#include <wx/dcbuffer.h>
#include <wx/dcclient.h>
#include <wx/dcmemory.h>

#ifdef __WXMSW__
#include <wx/msw/wrapwin.h>
#endif

namespace AI_DOCK
{

namespace
{

constexpr double SCAN_S = 0.6;      ///< lo que se ve la página antes del primer recorte
constexpr double MARK_S = 0.35;     ///< el recorte se marca en la página…
constexpr double FLY_S = 0.65;      ///< …y vuela a su sitio
constexpr double EACH_S = 0.7;      ///< entre un recorte y el siguiente
constexpr double REST_S = 0.7;      ///< con todos pegados, antes de pasar la página
constexpr double STAY_S = 3.0;      ///< la última página, cuando ya no lee


double Ease( double aX )
{
    const double x = std::clamp( aX, 0.0, 1.0 );
    return x < 0.5 ? 4 * x * x * x : 1 - std::pow( -2 * x + 2, 3 ) / 2;
}


wxColour Alpha( const wxColour& aColor, int aAlpha )
{
    return wxColour( aColor.Red(), aColor.Green(), aColor.Blue(), static_cast<unsigned char>( aAlpha ) );
}


void Centered( wxGraphicsContext* aGc, wxWindow* aWindow, const wxString& aText, const wxFont& aFont, const wxColour& aColor,
               double aX, double aY, double aRoom )
{
    wxClientDC dc( aWindow );
    dc.SetFont( aFont );
    const wxString text = wxControl::Ellipsize( aText, dc, wxELLIPSIZE_MIDDLE, static_cast<int>( aRoom ), wxELLIPSIZE_FLAGS_NONE );
    double         w = 0, h = 0;
    aGc->SetFont( aFont, aColor );
    aGc->GetTextExtent( text, &w, &h );
    aGc->DrawText( text, aX - w / 2, aY - h / 2 );
}

} // namespace


RESEARCH_BOARD::RESEARCH_BOARD( wxWindow* aCanvas, std::function<wxRect()> aArea ) :
        wxFrame( wxGetTopLevelParent( aCanvas ), wxID_ANY, wxEmptyString, wxDefaultPosition, wxSize( 1, 1 ),
                 wxFRAME_NO_TASKBAR | wxFRAME_FLOAT_ON_PARENT | wxBORDER_NONE ),
        m_canvas( aCanvas ),
        m_area( std::move( aArea ) ),
        m_timer( this )
{
    SetBackgroundStyle( wxBG_STYLE_PAINT );
#ifdef __WXMSW__
    const HWND hwnd = static_cast<HWND>( GetHandle() );
    ::SetWindowLongPtr( hwnd, GWL_EXSTYLE, ::GetWindowLongPtr( hwnd, GWL_EXSTYLE ) | WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW );
#endif
    Bind( wxEVT_PAINT, [this]( wxPaintEvent& ) { paint(); } );
    Bind( wxEVT_TIMER, [this]( wxTimerEvent& ) { step(); } );
    Bind( wxEVT_LEFT_DOWN, [this]( wxMouseEvent& e ) { press( e.GetPosition() ); } );
    Bind( wxEVT_MOUSEWHEEL,
          [this]( wxMouseEvent& e )
          {
              if( m_zoom.IsOk() )
                  return;

              m_scroll = std::clamp( m_scroll - e.GetWheelRotation() * FromDIP( 80 ) / 120.0, 0.0, bottom() );
              m_stick = m_scroll >= bottom() - 2;
              m_layer = wxBitmap();
              Refresh( false );
          } );
    Bind( wxEVT_MOTION,
          [this]( wxMouseEvent& e )
          {
              const wxPoint2DDouble at( e.GetPosition() );
              bool                  hand = m_zoom.IsOk() || closeBox().Contains( at )
                            || ( m_page.image.IsOk() && pageRect().Contains( at ) );

              for( const PINNED& p : m_pinned )
              {
                  const PLACE q = place( p );
                  hand = hand || wxRect2DDouble( q.x - q.w / 2, q.y - q.h / 2, q.w, q.h ).Contains( at );
              }

              SetCursor( hand ? wxCursor( wxCURSOR_HAND ) : wxNullCursor );
          } );
}


double RESEARCH_BOARD::bottom() const
{
    const GRID g = grid();
    const int  last = m_landed < m_coming.size() ? m_coming[m_landed].slot : m_next - 1;
    return std::max( 0.0, ( std::max( 0, last ) / g.cols + 1 ) * g.high - g.clips.m_height );
}


wxRect2DDouble RESEARCH_BOARD::closeBox() const
{
    const double side = FromDIP( 28 );
    return wxRect2DDouble( GetClientSize().x - side - FromDIP( 10 ), FromDIP( 8 ), side, side );
}


/// Una captura se amplía; otro clic la devuelve a su sitio.
void RESEARCH_BOARD::press( const wxPoint& aAt )
{
    const wxPoint2DDouble at( aAt );

    if( m_zoom.IsOk() )
    {
        m_zoom = wxImage();
    }
    else if( closeBox().Contains( at ) )
    {
        Leave();
        return;
    }
    else if( m_page.image.IsOk() && pageRect().Contains( at ) )
    {
        m_zoom = m_page.image;
        m_zoomTitle = m_page.title;
    }
    else
    {
        for( const PINNED& p : m_pinned )
        {
            const PLACE q = place( p );

            if( wxRect2DDouble( q.x - q.w / 2, q.y - q.h / 2, q.w, q.h ).Contains( at ) && grid().clips.Contains( at ) )
            {
                m_zoom = p.image;       // el último pintado es el de encima
                m_zoomTitle = p.title;
            }
        }
    }

    m_zoomed = wxBitmap();
    Refresh( false );
}


void RESEARCH_BOARD::Finish()
{
    m_reads = false;
    m_done = true;
}


void RESEARCH_BOARD::Open()
{
    m_done = false;

    if( m_up )
        return;

    m_up = true;
    m_scroll = 0;
    m_stick = true;
    m_zoom = wxImage();
    m_sheet = wxBitmap();
    m_hidden = false;
    m_since = m_turned = wxGetUTCTimeMillis();
    m_pinned.clear();
    m_coming.clear();
    m_landed = 0;
    m_next = 0;
    m_page = {};
    m_layer = wxBitmap();
    m_timer.Start( 40 );
    step();
}


void RESEARCH_BOARD::Leave()
{
    m_up = false;
    m_timer.Stop();
    m_queue.clear();
    Hide();
}


void RESEARCH_BOARD::SetHidden( bool aHidden )
{
    m_hidden = aHidden;

    if( m_up )
        step();
}


void RESEARCH_BOARD::Work( bool aReads, const std::string& aKind, const wxString& aText, const wxString& aDetail )
{
    m_reads = aReads;
    m_kind = aKind;
    m_text = aText;
    m_detail = aDetail;
}


void RESEARCH_BOARD::Add( const READ_PAGE& aPage )
{
    m_queue.push_back( aPage );

    if( m_queue.size() > 12 )       // la IA lee más deprisa de lo que se puede mirar
        m_queue.pop_front();
}


double RESEARCH_BOARD::now() const
{
    // Con páginas esperando, todo va más rápido.
    return ( wxGetUTCTimeMillis() - m_turned ).ToDouble() / 1000.0 * ( 1.0 + 0.2 * m_queue.size() );
}


double RESEARCH_BOARD::clipStart( int aIndex ) const
{
    return SCAN_S + aIndex * EACH_S;
}


double RESEARCH_BOARD::pageLasts() const
{
    return clipStart( static_cast<int>( m_page.clips.size() ) ) + FLY_S + REST_S;
}


/// La página a la izquierda y las capturas a la derecha; en un hueco alto, unas debajo de la otra.
RESEARCH_BOARD::GRID RESEARCH_BOARD::grid() const
{
    const wxSize size = GetClientSize();
    const double edge = FromDIP( 16 ), top = FromDIP( 46 ), foot = FromDIP( 88 );
    GRID         g;

    if( size.x < size.y * 1.15 )
    {
        const double half = size.y * 0.45;
        g.sheet = wxRect2DDouble( size.x * 0.1, top, size.x * 0.8, half - top );
        g.clips = wxRect2DDouble( edge, half + edge, size.x - 2 * edge, size.y - half - edge - foot );
    }
    else
    {
        g.sheet = wxRect2DDouble( edge, top, size.x * 0.36, size.y - top - foot );
        g.clips = wxRect2DDouble( size.x * 0.36 + 2 * edge, top, size.x * 0.64 - 3 * edge, size.y - top - edge );
    }

    g.cols = std::max( 2, static_cast<int>( std::lround( g.clips.m_width / FromDIP( 270 ) ) ) );
    g.high = g.clips.m_width / g.cols * 0.62;
    return g;
}


wxRect2DDouble RESEARCH_BOARD::pageRect() const
{
    const wxRect2DDouble in = grid().sheet;
    const double ratio = m_page.image.IsOk() ? static_cast<double>( m_page.image.GetWidth() ) / m_page.image.GetHeight() : 0.75;
    const double w = std::min( in.m_height * ratio, in.m_width );
    return wxRect2DDouble( in.m_x + ( in.m_width - w ) / 2, in.m_y + ( in.m_height - w / ratio ) / 2, w, w / ratio );
}


RESEARCH_BOARD::PLACE RESEARCH_BOARD::place( const PINNED& aPin ) const
{
    const GRID   g = grid();
    const double cw = g.clips.m_width / g.cols;
    PLACE        at;
    const double fit = std::min( { cw * 0.92 / aPin.image.GetWidth(), g.high * 0.84 / aPin.image.GetHeight(), 1.0 } );
    at.w = aPin.image.GetWidth() * fit;
    at.h = aPin.image.GetHeight() * fit;
    at.x = g.clips.m_x + ( aPin.slot % g.cols + 0.5 + std::sin( aPin.slot * 2.4 ) * 0.03 ) * cw;
    at.y = g.clips.m_y + ( aPin.slot / g.cols + 0.5 + std::sin( aPin.slot * 3.7 + 1 ) * 0.05 ) * g.high - m_scroll;
    return at;
}


RESEARCH_BOARD::PINNED RESEARCH_BOARD::pin( const PAGE_CLIP& aClip, int aSlot, const wxString& aTitle ) const
{
    PINNED out;
    out.image = aClip.image;
    out.box = aClip.box;
    out.slot = aSlot;
    out.title = aTitle;
    out.angle = std::sin( aSlot * 5.1 + 0.7 ) * 0.045;
    const PLACE at = place( out );
    out.bitmap = wxBitmap( aClip.image.Scale( std::max( 1, static_cast<int>( at.w ) ), std::max( 1, static_cast<int>( at.h ) ),
                                              wxIMAGE_QUALITY_HIGH ) );
    return out;
}


void RESEARCH_BOARD::settle()
{
    m_pinned.push_back( m_coming[m_landed++] );
    m_layer = wxBitmap();
}


void RESEARCH_BOARD::turn()
{
    while( m_landed < m_coming.size() )
        settle();

    m_page = m_queue.front();
    m_queue.pop_front();
    m_turned = wxGetUTCTimeMillis();
    m_coming.clear();
    m_landed = 0;
    m_layer = m_sheet = wxBitmap();

    for( const PAGE_CLIP& clip : m_page.clips )
    {
        m_coming.push_back( pin( clip, m_next++, m_page.title ) );
    }
}


void RESEARCH_BOARD::step()
{
    wxTopLevelWindow* top = m_canvas ? wxDynamicCast( wxGetTopLevelParent( m_canvas ), wxTopLevelWindow ) : nullptr;

    if( !m_up || m_hidden || !top || top->IsIconized() || !m_canvas->IsShownOnScreen() )
    {
        Hide();
        return;
    }

    const wxRect  area = m_area();
    const wxPoint at = m_canvas->ClientToScreen( area.GetPosition() );

    if( area.width < FromDIP( 360 ) || area.height < FromDIP( 260 ) )
    {
        Hide();
        return;
    }

    if( GetScreenRect() != wxRect( at, area.GetSize() ) )
    {
        if( GetSize() != area.GetSize() )
        {
            SetSize( at.x, at.y, area.width, area.height );
            m_layer = m_sheet = m_zoomed = wxBitmap();

            for( std::vector<PINNED>* some : { &m_pinned, &m_coming } )
            {
                for( PINNED& p : *some )
                    p = pin( { p.box, p.image }, p.slot, p.title );
            }
        }
        else
        {
            Move( at );
        }
    }

    if( !m_queue.empty() && ( !m_page.image.IsOk() || now() > pageLasts() ) )
        turn();
    else if( m_page.image.IsOk() && !m_reads && !m_done && now() > pageLasts() + STAY_S )
    {
        m_page = {};        // ya no lee: se ve lo que hace ahora, con lo que sacó alrededor
        m_layer = wxBitmap();
    }

    while( m_landed < m_coming.size() && now() >= clipStart( static_cast<int>( m_landed ) ) + MARK_S + FLY_S )
        settle();

    // Baja con lo nuevo, despacio, si la persona no está mirando algo de más arriba.
    if( m_stick && std::abs( bottom() - m_scroll ) > 1 )
    {
        m_scroll += ( bottom() - m_scroll ) * 0.18;
        m_layer = wxBitmap();
    }

    if( !IsShown() )
    {
        ShowWithoutActivating();

        if( OnShown )
            OnShown();
    }

    if( !m_done || !m_layer.IsOk() || m_landed < m_coming.size() )
        Refresh( false );
}


/// aLift: 1 recién despegado de la página, 0 ya pegado.
void RESEARCH_BOARD::drawPin( wxGraphicsContext* aGc, const PINNED& aPin, const PLACE& aAt, double aAngle, double aLift ) const
{
    const double edge = FromDIP( 7 );
    aGc->PushState();
    aGc->Translate( aAt.x, aAt.y );
    aGc->Rotate( aAngle );

    for( int i = 5; i > 0; --i )
    {
        const double grow = i * FromDIP( 2 ) * ( 1 + aLift );
        FillRoundRect( aGc, wxRect2DDouble( -aAt.w / 2 - edge - grow, -aAt.h / 2 - edge - grow + FromDIP( 3 ) * ( 1 + 2 * aLift ),
                                            aAt.w + 2 * ( edge + grow ), aAt.h + 2 * ( edge + grow ) ),
                       FromDIP( 3 ) + grow, wxColour( 0, 0, 0, 13 ) );
    }

    FillRoundRect( aGc, wxRect2DDouble( -aAt.w / 2 - edge, -aAt.h / 2 - edge, aAt.w + 2 * edge, aAt.h + 2 * edge ), FromDIP( 3 ),
                   wxColour( 255, 255, 255 ) );
    aGc->DrawBitmap( aPin.bitmap, -aAt.w / 2, -aAt.h / 2, aAt.w, aAt.h );

    // El trozo de cinta aparece al pegarlo.
    if( aLift <= 0 )
    {
        aGc->Translate( 0, -aAt.h / 2 - edge );
        aGc->Rotate( std::sin( aPin.slot * 1.9 ) * 0.08 );
        const double wide = std::min<double>( FromDIP( 62 ), aAt.w * 0.6 ), high = FromDIP( 17 );
        aGc->SetPen( *wxTRANSPARENT_PEN );
        aGc->SetBrush( wxBrush( wxColour( 226, 205, 150, 190 ) ) );
        aGc->DrawRectangle( -wide / 2, -high / 2, wide, high );
    }

    aGc->PopState();
}


void RESEARCH_BOARD::rebuild()
{
    const THEME& theme = THEME::Get();
    m_layer = wxBitmap( GetClientSize() );
    wxMemoryDC dc( m_layer );
    dc.SetBackground( wxBrush( theme.Bg0() ) );
    dc.Clear();
    std::unique_ptr<wxGraphicsContext> gc( wxGraphicsContext::Create( dc ) );

    if( !gc )
        return;

    gc->SetInterpolationQuality( wxINTERPOLATION_BEST );

    const wxRect2DDouble view = grid().clips;
    gc->PushState();
    gc->Clip( 0, view.m_y - FromDIP( 12 ), GetClientSize().x, view.m_height + FromDIP( 12 ) );

    for( const PINNED& p : m_pinned )
    {
        const PLACE at = place( p );

        if( at.y + at.h > view.m_y - FromDIP( 40 ) && at.y - at.h < view.m_y + view.m_height + FromDIP( 40 ) )
            drawPin( gc.get(), p, at, p.angle, 0 );
    }

    gc->PopState();
    DrawIcon( gc.get(), ICON::CLOSE, wxRect2DDouble( closeBox().m_x + FromDIP( 7 ), closeBox().m_y + FromDIP( 7 ), FromDIP( 14 ), FromDIP( 14 ) ),
              theme.Muted() );

    if( !m_page.image.IsOk() )
        return;

    const wxRect2DDouble page = pageRect();

    for( int i = 8; i > 0; --i )
    {
        FillRoundRect( gc.get(), wxRect2DDouble( page.m_x - 2 * i, page.m_y - 2 * i + 4, page.m_width + 4 * i, page.m_height + 4 * i ),
                       FromDIP( 4 ) + 2 * i, wxColour( 0, 0, 0, 9 ) );
    }

    if( !m_sheet.IsOk() )
    {
        wxImage sheet = m_page.image.Scale( static_cast<int>( page.m_width ), static_cast<int>( page.m_height ), wxIMAGE_QUALITY_HIGH );
        RoundCorners( sheet, FromDIP( 4 ) );
        m_sheet = wxBitmap( sheet );
    }

    gc->DrawBitmap( m_sheet, page.m_x, page.m_y, m_sheet.GetWidth(), m_sheet.GetHeight() );
    Centered( gc.get(), this, m_page.title, theme.Font(), theme.Muted(), page.m_x + page.m_width / 2, FromDIP( 24 ),
              grid().sheet.m_width );
}


void RESEARCH_BOARD::drawZoom( wxGraphicsContext* aGc )
{
    const wxSize size = GetClientSize();
    aGc->SetPen( *wxTRANSPARENT_PEN );
    aGc->SetBrush( wxBrush( wxColour( 0, 0, 0, 170 ) ) );
    aGc->DrawRectangle( 0, 0, size.x, size.y );

    if( !m_zoomed.IsOk() )
    {
        const double fit = std::min( { size.x * 0.94 / m_zoom.GetWidth(), ( size.y - FromDIP( 150 ) ) * 1.0 / m_zoom.GetHeight(), 2.0 } );
        wxImage      big = m_zoom.Scale( static_cast<int>( m_zoom.GetWidth() * fit ), static_cast<int>( m_zoom.GetHeight() * fit ),
                                         wxIMAGE_QUALITY_HIGH );
        RoundCorners( big, FromDIP( 6 ) );
        m_zoomed = wxBitmap( big );
    }

    const double w = m_zoomed.GetWidth(), h = m_zoomed.GetHeight();
    aGc->DrawBitmap( m_zoomed, ( size.x - w ) / 2, ( size.y - h ) / 2 - FromDIP( 16 ), w, h );
    Centered( aGc, this, m_zoomTitle, THEME::Get().Font(), wxColour( 235, 235, 235 ), size.x / 2.0, FromDIP( 26 ), size.x * 0.8 );
}


void RESEARCH_BOARD::paint()
{
    if( !m_layer.IsOk() )
        rebuild();

    wxAutoBufferedPaintDC dc( this );
    dc.DrawBitmap( m_layer, 0, 0 );
    std::unique_ptr<wxGraphicsContext> gc( wxGraphicsContext::Create( dc ) );

    if( !gc )
        return;

    const THEME&         theme = THEME::Get();
    const wxRect2DDouble page = pageRect();
    const double         t = now();

    if( m_zoom.IsOk() )
    {
        drawZoom( gc.get() );
        return;
    }

    if( !m_page.image.IsOk() )
    {
        const double seconds = ( wxGetUTCTimeMillis() - m_since ).ToDouble() / 1000.0;
        const double big = FromDIP( 104 ), x = page.m_x + page.m_width / 2;
        const double y = page.m_y + page.m_height / 2 - big * 0.7;
        DrawActivity( gc.get(), m_kind, wxRect2DDouble( x - big / 2, y - big / 2, big, big ), seconds, theme.Text(), theme.Accent() );
        const wxFont font = theme.BoldFont().Scaled( 1.25f );
        double       w = 0, h = 0;
        gc->SetFont( font, theme.Text() );
        gc->GetTextExtent( m_text, &w, &h );
        DrawShimmer( gc.get(), m_text, font, x - w / 2, y + big / 2 + FromDIP( 18 ), seconds );
        Centered( gc.get(), this, m_detail, theme.Font(), theme.Muted(), x, y + big / 2 + FromDIP( 18 ) + h + FromDIP( 16 ),
                  grid().sheet.m_width );
        return;
    }

    // Una franja baja por la hoja: por ahí va leyendo.
    const double part = t / clipStart( static_cast<int>( m_coming.size() ) );

    if( part < 1.0 )
    {
        const double high = page.m_height * 0.12, y = page.m_y + ( page.m_height - high ) * part;
        gc->SetPen( *wxTRANSPARENT_PEN );
        gc->SetBrush( gc->CreateLinearGradientBrush( 0, y, 0, y + high, Alpha( theme.Accent(), 0 ), Alpha( theme.Accent(), 70 ) ) );
        gc->DrawRectangle( page.m_x, y, page.m_width, high );
    }

    for( size_t i = 0; i < m_coming.size(); ++i )
    {
        const PINNED&  pin = m_coming[i];
        const double   since = t - clipStart( static_cast<int>( i ) );
        const wxRect2DDouble from( page.m_x + pin.box.m_x * page.m_width, page.m_y + pin.box.m_y * page.m_height,
                                   pin.box.m_width * page.m_width, pin.box.m_height * page.m_height );

        if( since < 0 )
            break;

        // La marca se queda en la página: de ahí salió.
        const int on = static_cast<int>( 255 * std::min( 1.0, since / MARK_S ) );
        FillRoundRect( gc.get(), from, FromDIP( 3 ), Alpha( theme.Accent(), on / 7 ), Alpha( theme.Accent(), on * 3 / 4 ) );

        if( i < m_landed || since < MARK_S )
            continue;

        const double go = Ease( ( since - MARK_S ) / FLY_S );
        const PLACE  to = place( pin );
        PLACE        at;
        at.w = from.m_width + ( to.w - from.m_width ) * go;
        at.h = from.m_height + ( to.h - from.m_height ) * go;
        at.x = from.m_x + from.m_width / 2 + ( to.x - from.m_x - from.m_width / 2 ) * go;
        at.y = from.m_y + from.m_height / 2 + ( to.y - from.m_y - from.m_height / 2 ) * go
               - std::sin( M_PI * go ) * FromDIP( 26 );
        drawPin( gc.get(), pin, at, pin.angle * go, std::max( 0.01, std::sin( M_PI * go ) ) );
    }
}

} // namespace AI_DOCK
