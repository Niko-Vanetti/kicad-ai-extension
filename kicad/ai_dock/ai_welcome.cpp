/*
 * KiCad AI - paneles nativos de IA para KiCad
 * Copyright (C) 2026 Niko Vanetti y colaboradores
 * SPDX-License-Identifier: GPL-3.0-or-later
 */

#include "ai_welcome.h"
#include "ai_chat_panel.h"
#include "ai_dock.h"
#include "ai_dock_logic.h"
#include "ai_opening.h"

#include <cmath>
#include <memory>

#include <wx/dcbuffer.h>
#include <wx/graphics.h>
#include <wx/time.h>
#include <wx/toplevel.h>

#ifdef __WXMSW__
#include <wx/msw/wrapwin.h>
#endif

namespace AI_DOCK
{

namespace
{

const wxString PAGE_NAME = wxS( "KiCadAI_Welcome" );


std::string GoalKey( const GOAL& aGoal )
{
    return std::string( "uso." ) + aGoal.id;
}

} // namespace


const std::vector<GOAL>& Goals()
{
    static const std::vector<GOAL> goals = {
        { "aprender", "Aprender", "Aprender", "Te explico cada decisión: qué hace cada pieza, de dónde sale su valor y cómo comprobarlo.",
          "Te explica cada decisión y cada cálculo",
          "«Con 5,1 kΩ el cargador sabe que hay una placa».", ICON::BOOK,
          { "Enséñame cómo funciona un puente H y hagamos uno sencillo", "Quiero entender un regulador de 5 V a 3,3 V diseñándolo",
            "Hagamos mi primera placa con un ESP32, paso a paso", "Explícame para qué sirve cada condensador de una placa" } },
        { "producto", "Producto", "Crear un producto", "Solo el resultado: la placa lista para fabricar, cuánto cuesta y lo que falte por decidir.",
          "Solo el resultado, su costo y lo que falte",
          "«Placa lista. 4,10 USD por unidad en lotes de 100».", ICON::BOX,
          { "Un sensor de temperatura con Wi-Fi, a batería y barato de fabricar", "Un cargador USB-C para una celda de litio, listo para producir",
            "Un control de motor de 12 V con el menor costo posible", "Un registrador de datos con memoria y puerto USB-C" } },
        { "proyecto", "Proyecto", "Un proyecto mío", "Piezas fáciles de conseguir y de soldar, y los pasos para armarlo y probarlo.",
          "Piezas fáciles de conseguir y pasos de armado",
          "«Suelda primero U2 y mide 3,3 V antes de poner el ESP32».", ICON::BULB,
          { "Una placa con un ESP32 y un sensor de temperatura", "Un puente H para el motor de 12 V de mi robot",
            "Una lámpara con LED RGB que se maneje desde el teléfono", "Un control remoto con botones y pantalla" } },
        { "profesional", "Profesional", "Trabajo profesional", "Cálculos, márgenes y datasheets a la vista, sin explicarte lo básico.",
          "Cálculos, márgenes y datasheets, sin lo básico",
          "«Rizo de 38 mVpp a 2 A; margen de fase de 61°».", ICON::CHIP,
          { "Un buck de 24 V a 5 V y 3 A con rizo menor de 50 mVpp", "Un puente H trifásico de 48 V con medida de corriente",
            "Un nodo CAN aislado con entrada de 9 a 36 V", "Una etapa de adquisición de 16 bits con filtro antialias" } } };
    return goals;
}


int CurrentGoal()
{
    for( size_t i = 0; i < Goals().size(); ++i )
    {
        if( RememberedOpen( GoalKey( Goals()[i] ), false ) )
            return static_cast<int>( i );
    }

    return -1;
}


void SetCurrentGoal( int aGoal )
{
    for( size_t i = 0; i < Goals().size(); ++i )
        RememberOpen( GoalKey( Goals()[i] ), static_cast<int>( i ) == aGoal );
}


void WELCOME_PAGE::Install( wxWindow* aFrame )
{
    aFrame->Bind( wxEVT_MENU, [aFrame]( wxCommandEvent& ) { Open( aFrame ); }, CHOOSE_GOAL_ID );

    if( CurrentGoal() < 0 )
        aFrame->CallAfter( [aFrame]() { Open( aFrame ); } );
}


void WELCOME_PAGE::Open( wxWindow* aFrame )
{
    if( !wxWindow::FindWindowByName( PAGE_NAME, aFrame ) )
        new WELCOME_PAGE( aFrame );
}


WELCOME_PAGE::WELCOME_PAGE( wxWindow* aFrame ) :
        wxWindow( aFrame, wxID_ANY, wxPoint( 0, 0 ), aFrame->GetClientSize(), wxFULL_REPAINT_ON_RESIZE | wxWANTS_CHARS, PAGE_NAME ),
        m_chosen( CurrentGoal() ),
        m_timer( this ),
        m_since( wxGetUTCTimeMillis() )
{
    SetBackgroundStyle( wxBG_STYLE_PAINT );
    Bind( wxEVT_PAINT, [this]( wxPaintEvent& ) { onPaint(); } );
    Bind( wxEVT_KEY_DOWN, &WELCOME_PAGE::onKey, this );
    Bind( wxEVT_TIMER,
          [this]( wxTimerEvent& )
          {
              const wxLongLong now = wxGetUTCTimeMillis();

              // Se ve lo que se eligió antes de irse.
              if( m_leaving != 0 && now - m_leaving > 260 )
                  leave();
              else if( m_leaving == 0 && now - m_since > 1000 )
                  m_timer.Stop();

              Refresh( false );
          } );

    for( const auto& type : { wxEVT_MOTION, wxEVT_LEFT_UP, wxEVT_LEAVE_WINDOW } )
        Bind( type, &WELCOME_PAGE::onMouse, this );

    // Sin esto los paneles de al lado pintarían encima.
    for( wxWindow* other : aFrame->GetChildren() )
    {
#ifdef __WXMSW__
        const HWND window = static_cast<HWND>( other->GetHandle() );
        ::SetWindowLongPtr( window, GWL_STYLE, ::GetWindowLongPtr( window, GWL_STYLE ) | WS_CLIPSIBLINGS );
#else
        other->SetWindowStyleFlag( other->GetWindowStyleFlag() | wxCLIP_SIBLINGS );
#endif
    }

    // Tapa la ventana entera mientras se elige.
    const wxWeakRef<WELCOME_PAGE> alive( this );
    aFrame->Bind( wxEVT_SIZE,
                  [alive, aFrame]( wxSizeEvent& e )
                  {
                      e.Skip();

                      if( alive )
                      {
                          alive->SetSize( wxRect( wxPoint( 0, 0 ), aFrame->GetClientSize() ) );
                          alive->Raise();
                      }
                  } );
    Raise();
    SetFocus();
    m_timer.Start( 15 );
}


void WELCOME_PAGE::onPaint()
{
    wxAutoBufferedPaintDC dc( this );
    const THEME&          theme = THEME::Get();
    const wxSize          size = GetClientSize();
    dc.SetBackground( wxBrush( theme.Bg0() ) );
    dc.Clear();
    m_cards.clear();
    std::unique_ptr<wxGraphicsContext> gc( wxGraphicsContext::Create( dc ) );

    if( !gc )
        return;

    // Todo a la medida de la ventana: en una pequeña encoge.
    const double k = std::clamp( std::min( size.x / 860.0, size.y / 560.0 ), 0.3, static_cast<double>( FromDIP( 100 ) ) / 100 );
    auto         u = [k]( double aValue ) { return static_cast<int>( std::lround( aValue * k ) ); };
    auto         font = [&]( double aSize, bool aBold )
    {
        wxFont out = theme.Font();
        out.SetPixelSize( wxSize( 0, std::max( 8, u( aSize ) ) ) );
        out.SetWeight( aBold ? wxFONTWEIGHT_SEMIBOLD : wxFONTWEIGHT_NORMAL );
        return out;
    };

    // Cada cosa sube y aparece un poco después que la de encima.
    const double since = ( wxGetUTCTimeMillis() - m_since ).ToDouble();
    auto         in = [since]( int aStep )
    {
        const double t = std::clamp( ( since - 70 * aStep ) / 380, 0.0, 1.0 );
        return 1 - std::pow( 1 - t, 3 );
    };
    auto tint = [&]( const wxColour& aColour, double aIn, const wxColour& aBack )
    {
        auto mix = [aIn]( int aTo, int aFrom ) { return static_cast<unsigned char>( aFrom + ( aTo - aFrom ) * aIn ); };
        return wxColour( mix( aColour.Red(), aBack.Red() ), mix( aColour.Green(), aBack.Green() ), mix( aColour.Blue(), aBack.Blue() ) );
    };

    const wxFont title = font( 28, true ), name = font( 17, true ), plain = font( 14, false ), small = font( 13, false );
    const int    wide = u( 392 ), tall = u( 164 ), gap = u( 16 );
    const int    left = ( size.x - 2 * wide - gap ) / 2;
    double       y = std::max( 0, ( size.y - u( 48 + 44 + 30 + 34 ) - 2 * tall - gap ) / 2 );

    auto centred = [&]( const wxString& aText, const wxFont& aFont, const wxColour& aColour, int aStep )
    {
        double w = 0, h = 0;
        gc->SetFont( aFont, tint( aColour, in( aStep ), theme.Bg0() ) );
        gc->GetTextExtent( aText, &w, &h );
        gc->DrawText( aText, ( size.x - w ) / 2, y + ( 1 - in( aStep ) ) * u( 14 ) );
        y += h;
    };

    const double mark = u( 38 );
    DrawIcon( gc.get(), ICON::TRACE, wxRect2DDouble( ( size.x - mark ) / 2, y + ( 1 - in( 0 ) ) * u( 14 ), mark, mark ),
              tint( theme.Text(), in( 0 ), theme.Bg0() ) );
    y += mark + u( 12 );
    centred( T( "¿Para qué vas a usar KiCad AI?" ), title, theme.Text(), 0 );
    y += u( 6 );
    centred( T( "Trace PCB habla y diseña según lo que elijas." ), plain, theme.Muted(), 1 );
    y += u( 28 );

    auto measure = [&]( const std::string& aText )
    {
        double w = 0;
        gc->GetTextExtent( wxString::FromUTF8( aText ), &w, nullptr );
        return static_cast<int>( w );
    };

    for( int i = 0; i < static_cast<int>( Goals().size() ); ++i )
    {
        const GOAL&  goal = Goals()[i];
        const double here = in( 2 + i );
        const wxRect box( left + ( i % 2 ) * ( wide + gap ), static_cast<int>( y ) + ( i / 2 ) * ( tall + gap ), wide, tall );
        const bool   on = i == m_chosen, over = i == m_hover;
        const wxColour back = tint( on || over ? theme.Bg2() : theme.Bg1(), here, theme.Bg0() );
        m_cards.push_back( box );
        gc->PushState();
        gc->Translate( 0, ( 1 - here ) * u( 18 ) );
        FillRoundRect( gc.get(), wxRect2DDouble( box ), u( 14 ), back, tint( on ? theme.Accent() : over ? theme.Dim() : theme.Line(), here, theme.Bg0() ) );

        const double tile = u( 40 ), pad = u( 18 );
        const wxColour glow = tint( theme.Accent(), 0.2 * here, back );
        FillRoundRect( gc.get(), wxRect2DDouble( box.x + pad, box.y + pad, tile, tile ), u( 10 ), on ? tint( theme.Accent(), here, back ) : glow );
        DrawIcon( gc.get(), goal.icon, wxRect2DDouble( box.x + pad + tile * 0.24, box.y + pad + tile * 0.24, tile * 0.52, tile * 0.52 ),
                  tint( on ? theme.OnAccent() : theme.Accent().ChangeLightness( 135 ), here, back ) );

        double h = 0;
        gc->SetFont( name, tint( theme.Text(), here, back ) );
        gc->GetTextExtent( T( goal.title ), nullptr, &h );
        gc->DrawText( T( goal.title ), box.x + pad + tile + u( 14 ), box.y + pad + ( tile - h ) / 2 );

        double at = box.y + pad + tile + u( 11 );
        auto   paragraph = [&]( const char* aText, const wxFont& aFont, const wxColour& aColour )
        {
            gc->SetFont( aFont, tint( aColour, here, back ) );
            gc->GetTextExtent( wxS( "Ág" ), nullptr, &h );

            for( const std::string& line : WrapText( aText, box.width - 2 * static_cast<int>( pad ), measure ) )
            {
                gc->DrawText( wxString::FromUTF8( line ), box.x + pad, at );
                at += h;
            }
        };
        paragraph( goal.about, plain, theme.Muted() );
        at = std::max( at + u( 5 ), box.y + tall - pad - h );
        paragraph( goal.sample, small, theme.Dim() );
        gc->PopState();
    }

    y += 2 * tall + gap + u( 20 );
    centred( T( "Se cambia cuando quieras, debajo del chat." ), small, theme.Dim(), 6 );
}


void WELCOME_PAGE::point( int aCard )
{
    if( aCard == m_hover || m_leaving != 0 )
        return;

    m_hover = aCard;
    SetCursor( aCard >= 0 ? wxCursor( wxCURSOR_HAND ) : wxNullCursor );
    Refresh( false );
}


void WELCOME_PAGE::onMouse( wxMouseEvent& aEvent )
{
    int over = -1;

    for( size_t i = 0; !aEvent.Leaving() && i < m_cards.size(); ++i )
    {
        if( m_cards[i].Contains( aEvent.GetPosition() ) )
            over = static_cast<int>( i );
    }

    point( over );

    if( over >= 0 && aEvent.LeftUp() )
        choose( over );
}


void WELCOME_PAGE::onKey( wxKeyEvent& aEvent )
{
    const int count = static_cast<int>( Goals().size() ), key = aEvent.GetKeyCode();
    const int from = std::max( m_hover, 0 );

    if( key >= '1' && key < '1' + count )
        choose( key - '1' );
    else if( key == WXK_LEFT || key == WXK_RIGHT )
        point( m_hover < 0 ? 0 : from ^ 1 );
    else if( key == WXK_UP || key == WXK_DOWN )
        point( m_hover < 0 ? 0 : from ^ 2 );
    else if( ( key == WXK_RETURN || key == WXK_SPACE ) && m_hover >= 0 )
        choose( m_hover );
    else if( key == WXK_ESCAPE && CurrentGoal() >= 0 )
        leave();
}


void WELCOME_PAGE::choose( int aCard )
{
    if( m_leaving != 0 )
        return;

    m_chosen = aCard;
    SetCurrentGoal( aCard );
    m_leaving = wxGetUTCTimeMillis();
    m_timer.Start( 15 );
    Refresh( false );
}


void WELCOME_PAGE::leave()
{
    m_timer.Stop();

    if( auto* chat = dynamic_cast<AI_CHAT_PANEL*>( wxWindow::FindWindowByName( CHAT_WINDOW_NAME, GetParent() ) ) )
        chat->Renew();

    // Se funde con lo que había debajo.
    auto fade = std::make_shared<std::unique_ptr<FADE>>();

    if( auto* top = wxDynamicCast( wxGetTopLevelParent( this ), wxTopLevelWindow ) )
        *fade = std::make_unique<FADE>( top, GetScreenRect() );

    wxWindow* frame = GetParent();
    Hide();
    frame->Refresh();
    frame->Update();
    frame->CallAfter( [fade]() { fade->reset(); } );
    CallAfter( [this]() { Destroy(); } );
}

} // namespace AI_DOCK
