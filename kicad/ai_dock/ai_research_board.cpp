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
}


void RESEARCH_BOARD::Open()
{
    if( m_up )
        return;

    m_up = true;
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


bool RESEARCH_BOARD::Idle() const
{
    return m_queue.empty() && ( !m_page.image.IsOk() || now() > pageLasts() );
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


/// En un hueco ancho, la página va en el centro y los recortes a los lados; en uno alto, arriba y debajo.
RESEARCH_BOARD::GRID RESEARCH_BOARD::grid() const
{
    const wxSize size = GetClientSize();
    const double edge = FromDIP( 20 ), foot = FromDIP( 88 );
    GRID         g;
    g.tall = size.x < size.y * 1.15;

    if( g.tall )
    {
        const double top = size.y * 0.5;
        g.sheet = wxRect2DDouble( size.x * 0.1, FromDIP( 46 ), size.x * 0.8, top - FromDIP( 46 ) );
        g.clips = wxRect2DDouble( edge, top + edge, size.x - 2 * edge, size.y - top - edge - foot );
    }
    else
    {
        g.sheet = wxRect2DDouble( size.x * 0.32, FromDIP( 46 ), size.x * 0.36, size.y - FromDIP( 46 ) - foot );
        g.clips = wxRect2DDouble( edge, edge, size.x * 0.32 - edge, size.y - edge - foot );       // el de la izquierda
    }

    g.cols = std::max( g.tall ? 2 : 1, static_cast<int>( std::lround( g.clips.m_width / FromDIP( g.tall ? 200 : 235 ) ) ) );
    g.rows = std::max( 2, static_cast<int>( std::lround( g.clips.m_height / FromDIP( g.tall ? 118 : 150 ) ) ) );
    return g;
}


wxRect2DDouble RESEARCH_BOARD::pageRect() const
{
    const wxRect2DDouble in = grid().sheet;
    const double ratio = m_page.image.IsOk() ? static_cast<double>( m_page.image.GetWidth() ) / m_page.image.GetHeight() : 0.75;
    const double w = std::min( in.m_height * ratio, in.m_width );
    return wxRect2DDouble( in.m_x + ( in.m_width - w ) / 2, in.m_y + ( in.m_height - w / ratio ) / 2, w, w / ratio );
}


int RESEARCH_BOARD::slots() const
{
    const GRID g = grid();
    return g.cols * g.rows * ( g.tall ? 1 : 2 );
}


/// Los sitios se reparten empezando junto a la página.
RESEARCH_BOARD::PLACE RESEARCH_BOARD::place( const PINNED& aPin ) const
{
    const GRID   g = grid();
    const double cw = g.clips.m_width / g.cols, ch = g.clips.m_height / g.rows;
    PLACE        at;

    if( g.tall )
    {
        at.x = g.clips.m_x + ( aPin.slot % g.cols + 0.5 ) * cw;
        at.y = g.clips.m_y + ( aPin.slot / g.cols % g.rows + 0.5 ) * ch;
    }
    else
    {
        // Alterna los lados; de arriba abajo en una columna y de abajo arriba en la siguiente.
        const int    k = aPin.slot / 2, col = k / g.rows, row = col % 2 ? g.rows - 1 - k % g.rows : k % g.rows;
        const double in = g.clips.m_x + g.clips.m_width - ( col + 0.5 ) * cw;
        at.x = aPin.slot % 2 ? GetClientSize().x - in : in;
        at.y = g.clips.m_y + ( row + 0.5 ) * ch;
    }

    at.x += std::sin( aPin.slot * 2.4 ) * cw * 0.06;
    at.y += std::sin( aPin.slot * 3.7 + 1 ) * ch * 0.08;
    const double fit = std::min( { cw * 0.97 / aPin.image.GetWidth(), ch * 0.9 / aPin.image.GetHeight(), 1.0 } );
    at.w = aPin.image.GetWidth() * fit;
    at.h = aPin.image.GetHeight() * fit;
    const double side = at.w / 2 + FromDIP( 14 );       // girado y con su margen, sin salirse
    at.x = std::clamp( at.x, side, std::max( side, GetClientSize().x - side ) );
    return at;
}


RESEARCH_BOARD::PINNED RESEARCH_BOARD::pin( const PAGE_CLIP& aClip, int aSlot ) const
{
    PINNED out;
    out.image = aClip.image;
    out.box = aClip.box;
    out.slot = aSlot;
    out.angle = std::sin( aSlot * 5.1 + 0.7 ) * 0.045;
    const PLACE at = place( out );
    out.bitmap = wxBitmap( aClip.image.Scale( std::max( 1, static_cast<int>( at.w ) ), std::max( 1, static_cast<int>( at.h ) ),
                                              wxIMAGE_QUALITY_HIGH ) );
    return out;
}


void RESEARCH_BOARD::settle()
{
    PINNED& done = m_coming[m_landed++];
    std::erase_if( m_pinned, [&]( const PINNED& p ) { return p.slot == done.slot; } );      // sin sitio, tapa al más viejo
    m_pinned.push_back( done );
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
    m_layer = wxBitmap();

    for( const PAGE_CLIP& clip : m_page.clips )
    {
        m_coming.push_back( pin( clip, m_next ) );
        m_next = ( m_next + 1 ) % slots();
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
            m_next %= slots();
            m_layer = wxBitmap();

            for( std::vector<PINNED>* some : { &m_pinned, &m_coming } )
            {
                for( PINNED& p : *some )
                    p = pin( { p.box, p.image }, p.slot % slots() );
            }
        }
        else
        {
            Move( at );
        }
    }

    if( !m_queue.empty() && ( !m_page.image.IsOk() || now() > pageLasts() ) )
        turn();
    else if( m_page.image.IsOk() && !m_reads && now() > pageLasts() + STAY_S )
    {
        m_page = {};        // ya no lee: se ve lo que hace ahora, con lo que sacó alrededor
        m_layer = wxBitmap();
    }

    while( m_landed < m_coming.size() && now() >= clipStart( static_cast<int>( m_landed ) ) + MARK_S + FLY_S )
        settle();

    if( !IsShown() )
    {
        ShowWithoutActivating();

        if( OnShown )
            OnShown();
    }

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

    for( const PINNED& p : m_pinned )
        drawPin( gc.get(), p, place( p ), p.angle, 0 );

    if( !m_page.image.IsOk() )
        return;

    const wxRect2DDouble page = pageRect();

    for( int i = 8; i > 0; --i )
    {
        FillRoundRect( gc.get(), wxRect2DDouble( page.m_x - 2 * i, page.m_y - 2 * i + 4, page.m_width + 4 * i, page.m_height + 4 * i ),
                       FromDIP( 4 ) + 2 * i, wxColour( 0, 0, 0, 9 ) );
    }

    wxImage sheet = m_page.image.Scale( static_cast<int>( page.m_width ), static_cast<int>( page.m_height ), wxIMAGE_QUALITY_HIGH );
    RoundCorners( sheet, FromDIP( 4 ) );
    gc->DrawBitmap( wxBitmap( sheet ), page.m_x, page.m_y, sheet.GetWidth(), sheet.GetHeight() );
    Centered( gc.get(), this, m_page.title, theme.Font(), theme.Muted(), page.m_x + page.m_width / 2, FromDIP( 24 ),
              grid().sheet.m_width );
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
