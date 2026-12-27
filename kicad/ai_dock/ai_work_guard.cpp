/*
 * KiCad AI - paneles nativos de IA para KiCad
 * Copyright (C) 2026 Niko Vanetti y colaboradores
 * SPDX-License-Identifier: GPL-3.0-or-later
 */

#include "ai_work_guard.h"

#include "ai_dock_logic.h"
#include "ai_dock_theme.h"

#include <algorithm>
#include <cmath>
#include <memory>

#include <wx/dcbuffer.h>
#include <wx/frame.h>
#include <wx/graphics.h>
#include <wx/stopwatch.h>
#include <wx/timer.h>
#include <wx/toplevel.h>
#include <wx/weakref.h>

namespace AI_DOCK
{

namespace
{

constexpr int    HOLD_MS = 6000;    ///< sin otro paso este rato, la IA ya no está ahí
constexpr int    LEAVE_MS = 4000;   ///< y al acabar un paso, algo menos
constexpr double PUSH_S = 0.35;     ///< lo que tarda en apartar el ratón
constexpr double SHOW_S = 2.6;
constexpr double FADE_S = 0.25;


double Part( double aSeconds, double aFrom, double aLong )
{
    return std::clamp( ( aSeconds - aFrom ) / aLong, 0.0, 1.0 );
}


/// Llega pasándose un poco y vuelve, como un muelle.
double Pop( double aX )
{
    const double x = aX - 1.0;
    return 1.0 + 2.70158 * x * x * x + 1.70158 * x * x;
}


/// El aviso: el logo de Trace PCB dando saltos y el texto, sin quitar el foco al dibujo.
class SHOO_NOTE : public wxFrame
{
public:
    explicit SHOO_NOTE( wxWindow* aCanvas ) :
            wxFrame( wxGetTopLevelParent( aCanvas ), wxID_ANY, wxEmptyString, wxDefaultPosition, wxDefaultSize,
                     wxFRAME_NO_TASKBAR | wxFRAME_FLOAT_ON_PARENT | wxFRAME_SHAPED | wxBORDER_NONE ),
            m_canvas( aCanvas ),
            m_timer( this )
    {
        SetBackgroundStyle( wxBG_STYLE_PAINT );
        Bind( wxEVT_PAINT, [this]( wxPaintEvent& ) { paint(); } );
        Bind( wxEVT_TIMER, [this]( wxTimerEvent& ) { step(); } );
        Bind( wxEVT_LEFT_DOWN, [this]( wxMouseEvent& ) { leave(); } );
    }

    /// aTo es a dónde se lleva el ratón, si la ventana es la que se está usando.
    void Start( const wxPoint& aFrom, const std::optional<wxPoint>& aTo )
    {
        m_from = aFrom;
        m_to = aTo;

        wxClientDC dc( this );
        dc.SetFont( line() );
        const wxSize size( FromDIP( 84 ) + dc.GetTextExtent( Text() ).x, FromDIP( 76 ) );
        SetClientSize( size );

        if( std::unique_ptr<wxGraphicsContext> gc{ wxGraphicsContext::Create( this ) } )
        {
            wxGraphicsPath path = gc->CreatePath();
            path.AddRoundedRectangle( 0, 0, size.x, size.y, FromDIP( 12 ) );
            SetShape( path );
        }

        // Encima de donde se tocó, sin salirse del dibujo.
        const wxSize area = m_canvas->GetClientSize();
        m_rest = m_canvas->ClientToScreen(
                wxPoint( std::clamp( aFrom.x - size.x / 2, 0, std::max( 0, area.x - size.x ) ),
                         std::clamp( aFrom.y - size.y - FromDIP( 26 ), 0, std::max( 0, area.y - size.y ) ) ) );
        m_clock.Start();
        SetTransparent( 0 );
        step();

        if( !IsShown() )
            ShowWithoutActivating();

        m_timer.Start( 15 );
    }

private:
    static wxString Text() { return T( "¡Que estoy trabajando aquí!" ); }

    wxFont line() const { return THEME::Get().Font().Scaled( 1.05f ); }

    double now() const { return m_clock.Time() / 1000.0; }

    void leave()
    {
        m_timer.Stop();
        Hide();
    }

    void step()
    {
        const double t = now();

        if( t >= SHOW_S || !m_canvas || !m_canvas->IsShownOnScreen() )
        {
            leave();
            return;
        }

        if( m_to && t <= PUSH_S + 0.05 )
        {
            const double part = 1.0 - std::pow( 1.0 - Part( t, 0.0, PUSH_S ), 3 );
            m_canvas->WarpPointer( m_from.x + static_cast<int>( std::lround( ( m_to->x - m_from.x ) * part ) ),
                                   m_from.y + static_cast<int>( std::lround( ( m_to->y - m_from.y ) * part ) ) );
        }

        const double in = Part( t, 0.0, 0.28 );
        const double out = Part( t, SHOW_S - FADE_S, FADE_S );
        Move( m_rest + wxPoint( 0, static_cast<int>( FromDIP( 22 ) * ( 1.0 - Pop( in ) ) ) ) );
        SetTransparent( static_cast<wxByte>( 255 * std::min( 1.0, in * 1.6 ) * ( 1.0 - out ) ) );
        Refresh( false );
    }

    void paint()
    {
        wxAutoBufferedPaintDC              dc( this );
        std::unique_ptr<wxGraphicsContext> gc( wxGraphicsContext::Create( dc ) );

        if( !gc )
            return;

        const THEME& theme = THEME::Get();
        const wxSize size = GetClientSize();
        const double t = now();
        const double unit = FromDIP( 100 ) / 100.0;

        FillRoundRect( gc.get(), wxRect2DDouble( 0, 0, size.x, size.y ), 0, theme.Bg1() );
        FillRoundRect( gc.get(), wxRect2DDouble( 0.5, 0.5, size.x - 1, size.y - 1 ), 12 * unit, theme.Bg1(), theme.Accent() );

        // Dos ondas salen del logo, y él salta y se sacude cada vez menos.
        const double cx = 38 * unit, cy = size.y / 2.0;

        for( double from : { 0.05, 0.45 } )
        {
            const double part = Part( t, from, 0.8 );

            if( part <= 0.0 || part >= 1.0 )
                continue;

            const wxColour accent = theme.Accent();
            const double   r = ( 16 + 18 * part ) * unit;
            gc->SetPen( gc->CreatePen( wxGraphicsPenInfo(
                    wxColour( accent.Red(), accent.Green(), accent.Blue(),
                              static_cast<unsigned char>( 170 * ( 1.0 - part ) ) ) ).Width( 2 * unit ) ) );
            gc->SetBrush( *wxTRANSPARENT_BRUSH );
            gc->DrawEllipse( cx - r, cy - r, 2 * r, 2 * r );
        }

        const double calm = std::exp( -2.2 * t );
        const double side = 40 * unit * Pop( Part( t, 0.0, 0.3 ) );
        gc->PushState();
        gc->Translate( cx, cy - 7 * unit * calm * std::abs( std::sin( 11 * t ) ) );
        gc->Rotate( 0.42 * calm * std::sin( 26 * t ) );
        DrawIcon( gc.get(), ICON::TRACE, wxRect2DDouble( -side / 2, -side / 2, side, side ), theme.Text() );
        gc->PopState();

        // «¡Eh!» crece de golpe; lo demás entra detrás, letra a letra.
        const double left = 70 * unit;
        const double grow = std::max( 0.01, Pop( Part( t, 0.08, 0.26 ) ) );
        gc->PushState();
        gc->Translate( left, 25 * unit );
        gc->Scale( grow, grow );
        gc->SetFont( theme.BoldFont().Scaled( 1.45f ), theme.Text() );
        const wxString hey = T( "¡Eh!" );
        double         w = 0, h = 0;
        gc->GetTextExtent( hey, &w, &h );
        gc->DrawText( hey, 0, -h / 2 );
        gc->PopState();

        const wxString text = Text();
        gc->SetFont( line(), theme.Text() );
        gc->GetTextExtent( text, &w, &h );
        gc->DrawText( text.Left( static_cast<size_t>( std::lround( text.length() * Part( t, 0.3, 0.45 ) ) ) ), left,
                      52 * unit - h / 2 );
    }

    wxWeakRef<wxWindow>    m_canvas;
    wxTimer                m_timer;
    wxStopWatch            m_clock;
    wxPoint                m_from, m_rest;
    std::optional<wxPoint> m_to;
};


struct GUARD
{
    wxWindow*                                               canvas = nullptr;
    std::function<std::optional<wxRect>( const wxPoint& )> hit;
    wxWeakRef<SHOO_NOTE>                                    note;

    /// Si ahí trabaja la IA, avisa y aparta el ratón.
    bool Shoo( const wxPoint& aAt )
    {
        const std::optional<wxRect> box = hit( aAt );

        if( !box )
            return false;

        const wxSize      area = canvas->GetClientSize();
        wxTopLevelWindow* top = wxDynamicCast( wxGetTopLevelParent( canvas ), wxTopLevelWindow );
        const auto [x, y] = PushOut( aAt.x, aAt.y, box->GetLeft(), box->GetTop(), box->GetRight(), box->GetBottom(),
                                     area.x, area.y, canvas->FromDIP( 28 ) );

        if( !note )
            note = new SHOO_NOTE( canvas );

        // Con otra ventana delante, el ratón no se toca.
        note->Start( aAt, top && top->IsActive() ? std::optional( wxPoint( x, y ) ) : std::nullopt );
        return true;
    }
};


/// Una letra suelta o Supr: mover, girar, borrar... Guardar, copiar o Esc pasan siempre.
bool EditsWhatIsUnder( const wxKeyEvent& aEvent )
{
    const int key = aEvent.GetKeyCode();
    return !aEvent.HasAnyModifiers() && ( ( key >= 'A' && key <= 'Z' ) || key == WXK_DELETE || key == WXK_BACK );
}

} // namespace


void WORK_AREA::Add( const BOX2I& aBox )
{
    const wxLongLong now = wxGetUTCTimeMillis();
    std::erase_if( m_spots, [&]( const SPOT& s ) { return s.until < now; } );
    m_spots.push_back( { aBox, now + HOLD_MS } );
}


void WORK_AREA::Done()
{
    const wxLongLong soon = wxGetUTCTimeMillis() + LEAVE_MS;

    for( SPOT& spot : m_spots )
        spot.until = std::min( spot.until, soon );
}


std::optional<BOX2I> WORK_AREA::At( const VECTOR2I& aPoint ) const
{
    const wxLongLong now = wxGetUTCTimeMillis();

    for( auto spot = m_spots.rbegin(); spot != m_spots.rend(); ++spot )
    {
        if( spot->until >= now && spot->box.Contains( aPoint ) )
            return spot->box;
    }

    return std::nullopt;
}


void GuardWork( wxWindow* aCanvas, std::function<std::optional<wxRect>( const wxPoint& )> aHit )
{
    auto guard = std::make_shared<GUARD>();
    guard->canvas = aCanvas;
    guard->hit = std::move( aHit );

    for( const wxEventTypeTag<wxMouseEvent>& type : { wxEVT_LEFT_DOWN, wxEVT_LEFT_DCLICK, wxEVT_RIGHT_DOWN } )
    {
        aCanvas->Bind( type, [guard]( wxMouseEvent& aEvent ) { aEvent.Skip( !guard->Shoo( aEvent.GetPosition() ) ); } );
    }

    for( const wxEventTypeTag<wxKeyEvent>& type : { wxEVT_CHAR_HOOK, wxEVT_KEY_DOWN } )
    {
        aCanvas->Bind( type,
                       [guard]( wxKeyEvent& aEvent )
                       {
                           const wxPoint at = guard->canvas->ScreenToClient( wxGetMousePosition() );
                           aEvent.Skip( !( EditsWhatIsUnder( aEvent ) && guard->canvas->GetClientRect().Contains( at )
                                           && guard->Shoo( at ) ) );
                       } );
    }
}

} // namespace AI_DOCK
