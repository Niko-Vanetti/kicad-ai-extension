/*
 * KiCad AI - paneles nativos de IA para KiCad
 * Copyright (C) 2026 Niko Vanetti y colaboradores
 * SPDX-License-Identifier: GPL-3.0-or-later
 */

#include "ai_welcome.h"
#include "ai_chat_panel.h"
#include "ai_dock_logic.h"
#include "ai_dock_theme.h"
#include "ai_dock_widgets.h"

#include <memory>

#include <wx/dcbuffer.h>
#include <wx/frame.h>
#include <wx/graphics.h>

#ifdef __WXMSW__
#include <wx/msw/wrapwin.h>
#endif

namespace AI_DOCK
{

namespace
{

const wxString        PAGE_NAME = wxS( "KiCadAI_Welcome" );
std::function<void()> g_changed;


/// Un esbozo de cada interfaz: qué se ve y cuánto.
void Sketch( wxGraphicsContext* aGc, const wxRect2DDouble& aBox, LOOK aLook, double aUnit )
{
    const THEME& theme = THEME::Get();
    const double r = 3 * aUnit, g = 5 * aUnit, x = aBox.m_x, y = aBox.m_y, w = aBox.m_width, h = aBox.m_height;

    auto block = [&]( double aX, double aY, double aW, double aH, const wxColour& aColour )
    { FillRoundRect( aGc, wxRect2DDouble( x + aX, y + aY, aW, aH ), r, aColour ); };

    auto drawing = [&]( double aX, double aW )
    {
        // Dos piezas unidas: el dibujo.
        const double s = std::min( aW, h ) / 5, my = y + h / 2;
        aGc->SetPen( wxPen( theme.Accent(), static_cast<int>( 2 * aUnit ) ) );
        aGc->SetBrush( *wxTRANSPARENT_BRUSH );
        aGc->StrokeLine( x + aX + aW * 0.12, my, x + aX + aW * 0.3, my );
        aGc->DrawRectangle( x + aX + aW * 0.3, my - s, aW * 0.4, 2 * s );
        aGc->StrokeLine( x + aX + aW * 0.7, my, x + aX + aW * 0.88, my );
    };

    auto chat = [&]( double aX, double aW )
    {
        block( aX + aW * 0.4, h * 0.14, aW * 0.5, h * 0.13, theme.Accent() );
        block( aX + aW * 0.1, h * 0.38, aW * 0.66, h * 0.08, theme.Dim() );
        block( aX + aW * 0.1, h * 0.52, aW * 0.5, h * 0.08, theme.Dim() );
        block( aX + aW * 0.1, h * 0.78, aW * 0.8, h * 0.13, theme.Bg3() );
    };

    if( aLook == LOOK::CHAT )
    {
        block( 0, 0, w, h, theme.Well() );
        chat( w * 0.2, w * 0.6 );
    }
    else
    {
        // El chat y el dibujo con sus hojas.
        block( 0, 0, w * 0.42, h, theme.Well() );
        chat( 0, w * 0.42 );
        block( w * 0.42 + g, 0, w * 0.58 - g, h, theme.Well() );

        for( int i = 0; i < 5; ++i )
            block( w * ( i ? 0.48 : 0.46 ), h * ( 0.12 + 0.13 * i ), w * ( i % 2 ? 0.09 : 0.07 ), h * 0.05, i ? theme.Dim() : theme.Accent() );

        drawing( w * 0.6, w * 0.4 );
    }
}

} // namespace


bool AiAsks()
{
    return RememberedOpen( "ia.pregunta", false );
}


void SetAiAsks( bool aAsks )
{
    RememberOpen( "ia.pregunta", aAsks );
}


void WhenLookChanges( std::function<void()> aDo )
{
    g_changed = std::move( aDo );
}


void WELCOME_PAGE::Install( wxWindow* aFrame )
{
    aFrame->Bind( wxEVT_MENU, [aFrame]( wxCommandEvent& ) { Open( aFrame ); }, CHOOSE_LOOK_ID );

    if( !RememberedOpen( "ver.elegido", false ) )
        aFrame->CallAfter( [aFrame]() { Open( aFrame ); } );
}


void WELCOME_PAGE::Open( wxWindow* aFrame )
{
    if( !wxWindow::FindWindowByName( PAGE_NAME, aFrame ) )
        new WELCOME_PAGE( aFrame );
}


WELCOME_PAGE::WELCOME_PAGE( wxWindow* aFrame ) :
        wxWindow( aFrame, wxID_ANY, wxPoint( 0, 0 ), aFrame->GetClientSize(), wxFULL_REPAINT_ON_RESIZE, PAGE_NAME ),
        m_look( CurrentLook() ),
        m_asks( AiAsks() ),
        m_first( !RememberedOpen( "ver.elegido", false ) )
{
    SetBackgroundStyle( wxBG_STYLE_PAINT );
    Bind( wxEVT_PAINT, [this]( wxPaintEvent& ) { onPaint(); } );

    for( const auto& type : { wxEVT_MOTION, wxEVT_LEFT_DOWN, wxEVT_LEFT_DCLICK, wxEVT_LEAVE_WINDOW } )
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
}


void WELCOME_PAGE::onPaint()
{
    wxAutoBufferedPaintDC dc( this );
    const THEME&          theme = THEME::Get();
    const wxSize          size = GetClientSize();
    dc.SetBackground( wxBrush( theme.Bg0() ) );
    dc.Clear();
    m_spots.clear();

    std::unique_ptr<wxGraphicsContext> gc( wxGraphicsContext::Create( dc ) );

    if( !gc )
        return;

    // Todo a la medida de la ventana: en una pequeña encoge.
    const double k = std::clamp( std::min( size.x / 940.0, size.y / 640.0 ), 0.3, static_cast<double>( FromDIP( 100 ) ) / 100 );
    auto         u = [k]( double aValue ) { return static_cast<int>( std::lround( aValue * k ) ); };
    auto         font = [&]( double aSize, bool aBold )
    {
        wxFont out = theme.Font();
        out.SetPixelSize( wxSize( 0, std::max( 8, u( aSize ) ) ) );
        out.SetWeight( aBold ? wxFONTWEIGHT_SEMIBOLD : wxFONTWEIGHT_NORMAL );
        return out;
    };

    const wxFont title = font( 27, true ), name = font( 16, true ), plain = font( 14, false );
    const int    left = ( size.x - u( 880 ) ) / 2;
    int          y = std::max( 0, ( size.y - u( 590 ) ) / 2 );

    auto centred = [&]( const wxString& aText, const wxFont& aFont, const wxColour& aColour )
    {
        dc.SetFont( aFont );
        dc.SetTextForeground( aColour );
        dc.DrawText( aText, ( size.x - dc.GetTextExtent( aText ).x ) / 2, y );
        y += dc.GetCharHeight();
    };

    auto paragraph = [&]( const wxString& aText, int aX, int aY, int aWidth )
    {
        dc.SetFont( plain );
        dc.SetTextForeground( theme.Muted() );

        for( const std::string& line : WrapText( std::string( aText.ToUTF8() ), aWidth,
                                                 [&]( const std::string& s ) { return dc.GetTextExtent( wxString::FromUTF8( s ) ).x; } ) )
        {
            dc.DrawText( wxString::FromUTF8( line ), aX, aY );
            aY += dc.GetCharHeight();
        }
    };

    auto card = [&]( const wxRect& aBox, int aWhat, bool aOn )
    {
        const bool over = m_hover == static_cast<int>( m_spots.size() );
        FillRoundRect( gc.get(), wxRect2DDouble( aBox ), u( 12 ), over || aOn ? theme.Bg2() : theme.Bg1(), aOn ? theme.Accent() : theme.Line() );

        if( aOn )
        {
            FillRoundRect( gc.get(), wxRect2DDouble( aBox.x - 1, aBox.y - 1, aBox.width + 2, aBox.height + 2 ), u( 12 ), wxColour( 0, 0, 0, 0 ), theme.Accent() );
            const int s = u( 20 );
            FillRoundRect( gc.get(), wxRect2DDouble( aBox.GetRight() - s - u( 10 ), aBox.y + u( 10 ), s, s ), s / 2.0, theme.Accent() );
            DrawIcon( gc.get(), ICON::CHECK, wxRect2DDouble( aBox.GetRight() - s - u( 10 ) + s * 0.2, aBox.y + u( 10 ) + s * 0.2, s * 0.6, s * 0.6 ), theme.OnAccent() );
        }

        m_spots.push_back( { aBox, aWhat } );
    };

    centred( T( "¿Cómo quieres trabajar?" ), title, theme.Text() );
    y += u( 6 );
    centred( T( "Puedes cambiarlo cuando quieras en Preferencias › Forma de trabajar." ), plain, theme.Muted() );
    y += u( 24 );

    const std::pair<const char*, const char*> looks[] = {
        { "Todo con la IA", "Hablas y ves el resultado. No hace falta saber nada de KiCad." },
        { "Simplificada", "El chat y todo el proyecto a la vista, con los editores de KiCad a mano." } };

    for( int i = 0; i < 2; ++i )
    {
        const wxRect box( left + i * u( 450 ), y, u( 430 ), u( 262 ) );
        card( box, i, static_cast<int>( m_look ) == i );
        Sketch( gc.get(), wxRect2DDouble( box.x + u( 16 ), box.y + u( 40 ), box.width - u( 32 ), u( 118 ) ), static_cast<LOOK>( i ), k );
        gc->Flush();
        dc.SetFont( name );
        dc.SetTextForeground( theme.Text() );
        dc.DrawText( T( looks[i].first ), box.x + u( 16 ), box.y + u( 172 ) );
        paragraph( T( looks[i].second ), box.x + u( 16 ), box.y + u( 197 ), box.width - u( 32 ) );
    }

    y += u( 262 + 26 );
    dc.SetFont( name );
    dc.SetTextForeground( theme.Text() );
    dc.DrawText( T( "La IA trabaja" ), left, y );
    y += dc.GetCharHeight() + u( 10 );

    const std::pair<const char*, const char*> ways[] = {
        { "Automática", "Lo hace todo y te da el diseño terminado y comprobado." },
        { "Semiautomática", "Diseño asistido: te consulta las decisiones importantes y las toman juntos." } };

    for( int i = 0; i < 2; ++i )
    {
        const wxRect box( left + i * u( 450 ), y, u( 430 ), u( 84 ) );
        card( box, 3 + i, m_asks == ( i == 1 ) );
        gc->Flush();
        dc.SetFont( name );
        dc.SetTextForeground( theme.Text() );
        dc.DrawText( T( ways[i].first ), box.x + u( 16 ), box.y + u( 13 ) );
        paragraph( T( ways[i].second ), box.x + u( 16 ), box.y + u( 37 ), box.width - u( 56 ) );
    }

    y += u( 84 + 24 );
    const wxRect go( ( size.x - u( 160 ) ) / 2, y, u( 160 ), u( 40 ) );
    wxColour     fill = theme.Accent();

    if( m_hover == static_cast<int>( m_spots.size() ) )
        fill = fill.ChangeLightness( 112 );

    FillRoundRect( gc.get(), wxRect2DDouble( go ), u( 9 ), fill );
    gc->Flush();
    dc.SetFont( name );
    dc.SetTextForeground( theme.OnAccent() );
    dc.DrawLabel( m_first ? T( "Empezar" ) : T( "Guardar" ), go, wxALIGN_CENTER );
    m_spots.push_back( { go, 5 } );
}


void WELCOME_PAGE::onMouse( wxMouseEvent& aEvent )
{
    int over = -1;

    for( size_t i = 0; !aEvent.Leaving() && i < m_spots.size(); ++i )
    {
        if( m_spots[i].box.Contains( aEvent.GetPosition() ) )
            over = static_cast<int>( i );
    }

    if( over != m_hover )
    {
        m_hover = over;
        SetCursor( over >= 0 ? wxCursor( wxCURSOR_HAND ) : wxNullCursor );
        Refresh();
    }

    if( over >= 0 && ( aEvent.LeftDown() || aEvent.LeftDClick() ) )
        press( m_spots[over].what );
}


void WELCOME_PAGE::press( int aSpot )
{
    if( aSpot < 2 )
        m_look = static_cast<LOOK>( aSpot );
    else if( aSpot < 5 )
        m_asks = aSpot == 4;

    Refresh();

    if( aSpot != 5 )
        return;

    SetCurrentLook( m_look );
    SetAiAsks( m_asks );
    RememberOpen( "ver.elegido", true );

    if( g_changed )
        g_changed();

    if( auto* chat = dynamic_cast<AI_CHAT_PANEL*>( wxWindow::FindWindowByName( CHAT_WINDOW_NAME, GetParent() ) ) )
        chat->Renew();

    Hide();
    CallAfter( [this]() { Destroy(); } );
}

} // namespace AI_DOCK
