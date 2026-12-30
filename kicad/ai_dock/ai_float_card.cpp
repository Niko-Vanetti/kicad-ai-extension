/*
 * KiCad AI - paneles nativos de IA para KiCad
 * Copyright (C) 2026 Niko Vanetti y colaboradores
 * SPDX-License-Identifier: GPL-3.0-or-later
 */

#include "ai_float_card.h"
#include "ai_opening.h"

#include "ai_dock_theme.h"

#include <algorithm>
#include <cmath>
#include <cstring>
#include <memory>

#include <wx/dcclient.h>
#include <wx/image.h>

#ifdef __WXMSW__
#include <wx/msw/wrapwin.h>
#endif

namespace AI_DOCK
{

namespace
{

constexpr double ENTER_S = 0.22;


wxColour Faded( const wxColour& aColor, double aAlpha )
{
    return wxColour( aColor.Red(), aColor.Green(), aColor.Blue(),
                     static_cast<unsigned char>( std::lround( 255 * std::clamp( aAlpha, 0.0, 1.0 ) ) ) );
}


bool Dark()
{
    return THEME::Get().Bg0().GetLuminance() < 0.5;
}

} // namespace


wxColour FloatFill()
{
    return Dark() ? THEME::Get().Bg3() : wxColour( 255, 255, 255 );
}


void RoundCorners( wxImage& aImage, double aRadius )
{
    if( !aImage.HasAlpha() )
        aImage.InitAlpha();

    const int      w = aImage.GetWidth(), h = aImage.GetHeight(), r = static_cast<int>( std::ceil( aRadius ) );
    unsigned char* alpha = aImage.GetAlpha();

    for( int y = 0; y < std::min( r, h ); ++y )
    {
        for( int x = 0; x < std::min( r, w ); ++x )
        {
            const double in = std::clamp( aRadius + 0.5 - std::hypot( aRadius - x - 0.5, aRadius - y - 0.5 ), 0.0, 1.0 );

            for( int i : { y * w + x, y * w + w - 1 - x, ( h - 1 - y ) * w + x, ( h - 1 - y ) * w + w - 1 - x } )
                alpha[i] = static_cast<unsigned char>( std::min<double>( alpha[i], 255 * in ) );
        }
    }
}


void DrawShimmer( wxGraphicsContext* aGc, const wxString& aText, const wxFont& aFont, double aX, double aY,
                  double aSeconds )
{
    const THEME& theme = THEME::Get();
    double       w = 0, h = 0;
    aGc->SetFont( aFont, theme.Muted() );
    aGc->GetTextExtent( aText, &w, &h );
    aGc->DrawText( aText, aX, aY );

    // Tres franjas, cada una dentro de la anterior: el brillo entra y sale poco a poco.
    const double half = std::max( 34.0, w * 0.22 );
    const double at = aX - half + ( w + 2 * half ) * std::fmod( aSeconds / 2.2, 1.0 );

    for( double part : { 1.0, 0.66, 0.33 } )
    {
        aGc->PushState();
        aGc->Clip( at - half * part, aY, 2 * half * part, h + 1 );
        aGc->SetFont( aFont, Faded( theme.Text(), 0.5 ) );
        aGc->DrawText( aText, aX, aY );
        aGc->PopState();
    }
}


FLOAT_CARD::FLOAT_CARD( wxWindow* aCanvas, int aTick ) :
        m_canvas( aCanvas ),
        m_timer( this ),
        m_tick( aTick )
{
#ifndef __WXMSW__
    SetBackgroundStyle( wxBG_STYLE_TRANSPARENT );
#endif
    Create( wxGetTopLevelParent( aCanvas ), wxID_ANY, wxEmptyString, wxDefaultPosition, wxSize( 1, 1 ),
            wxFRAME_NO_TASKBAR | wxFRAME_FLOAT_ON_PARENT | wxBORDER_NONE );

#ifdef __WXMSW__
    // Sin activarse al pulsarla: el teclado sigue siendo del dibujo.
    const HWND hwnd = static_cast<HWND>( GetHandle() );
    ::SetWindowLongPtr( hwnd, GWL_EXSTYLE,
                        ::GetWindowLongPtr( hwnd, GWL_EXSTYLE ) | WS_EX_LAYERED | WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW );
#else
    Bind( wxEVT_PAINT,
          [this]( wxPaintEvent& )
          {
              wxPaintDC dc( this );

              if( m_drawn.IsOk() )
                  dc.DrawBitmap( wxBitmap( m_drawn ), 0, 0, true );
          } );
#endif

    Bind( wxEVT_TIMER, [this]( wxTimerEvent& ) { step(); }, m_timer.GetId() );
    Bind( wxEVT_MOTION,
          [this]( wxMouseEvent& e )
          {
              m_mouse = e.GetPosition();
              const bool hand = std::any_of( m_spots.begin(), m_spots.end(), [this]( const SPOT& s ) { return Over( s.box ); } );
              SetCursor( hand ? wxCursor( wxCURSOR_HAND ) : wxNullCursor );
          } );
    Bind( wxEVT_LEAVE_WINDOW, [this]( wxMouseEvent& ) { m_mouse = wxPoint( -1, -1 ); } );
    Bind( wxEVT_LEFT_DOWN,
          [this]( wxMouseEvent& e )
          {
              m_mouse = e.GetPosition();

              for( const SPOT& spot : m_spots )
              {
                  if( Over( spot.box ) )
                  {
                      const std::function<void()> press = spot.press;     // al pulsar puede cambiar la lista
                      press();
                      return;
                  }
              }
          } );
}


void FLOAT_CARD::Appear()
{
    if( !m_up )
    {
        m_up = true;
        m_since = wxGetUTCTimeMillis();
        step();
    }

    if( !m_timer.IsRunning() )
        m_timer.Start( m_tick );
}


void FLOAT_CARD::Leave()
{
    m_up = false;
    m_timer.Stop();
    m_mouse = wxPoint( -1, -1 );
    Hide();
}


void FLOAT_CARD::Front()
{
#ifdef __WXMSW__
    if( IsShown() )
        ::SetWindowPos( static_cast<HWND>( GetHandle() ), HWND_TOP, 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE );
#endif
}


void FLOAT_CARD::step()
{
    Tick();

    if( !m_up )
        return;

    wxTopLevelWindow* top = m_canvas ? wxDynamicCast( wxGetTopLevelParent( m_canvas ), wxTopLevelWindow ) : nullptr;

    if( Unseen( top ) || !m_canvas->IsShownOnScreen() )
    {
        Hide();
        return;
    }

    const wxRect seat = Seat();

    if( seat.width <= 0 || seat.height <= 0 )
    {
        Hide();
        return;
    }

    const double in = 1.0 - std::pow( 1.0 - std::min( 1.0, ( wxGetUTCTimeMillis() - m_since ).ToDouble() / 1000.0 / ENTER_S ), 3 );
    const wxSize size( seat.width + 2 * margin(), seat.height + 2 * margin() );
    const wxPoint at = m_canvas->ClientToScreen( seat.GetPosition() )
                       + wxPoint( -margin(), -margin() + static_cast<int>( FromDIP( 10 ) * ( 1.0 - in ) ) );
    compose( at, size, in );

    if( !IsShown() )
        ShowWithoutActivating();
}


void FLOAT_CARD::compose( const wxPoint& aAt, const wxSize& aSize, double aOpacity )
{
    wxImage image( aSize );
    image.SetAlpha();
    std::memset( image.GetAlpha(), 0, static_cast<size_t>( aSize.x ) * aSize.y );
    m_spots.clear();

    {
        std::unique_ptr<wxGraphicsContext> gc( wxGraphicsContext::Create( image ) );

        if( !gc )
            return;

        const wxRect2DDouble box( margin(), margin(), aSize.x - 2 * margin(), aSize.y - 2 * margin() );
        const double         r = Radius();

        // La sombra: capas casi transparentes, cada vez mayores y algo más abajo.
        const int    layers = 16;
        const double reach = FromDIP( 20 );

        for( int i = layers; i > 0; --i )
        {
            const double grow = reach * std::pow( static_cast<double>( i ) / layers, 1.7 );
            FillRoundRect( gc.get(), wxRect2DDouble( box.m_x - grow, box.m_y - grow + FromDIP( 4 ), box.m_width + 2 * grow,
                                                     box.m_height + 2 * grow ),
                           r + grow, wxColour( 0, 0, 0, Dark() ? 5 : 3 ) );
        }

        FillRoundRect( gc.get(), box, r, FloatFill() );
        Draw( gc.get(), box );
    }

#ifdef __WXMSW__
    BITMAPINFO info = {};
    info.bmiHeader.biSize = sizeof( info.bmiHeader );
    info.bmiHeader.biWidth = aSize.x;
    info.bmiHeader.biHeight = -aSize.y;
    info.bmiHeader.biPlanes = 1;
    info.bmiHeader.biBitCount = 32;
    info.bmiHeader.biCompression = BI_RGB;

    void*   bits = nullptr;
    HDC     screen = ::GetDC( nullptr );
    HDC     memory = ::CreateCompatibleDC( screen );
    HBITMAP bitmap = ::CreateDIBSection( screen, &info, DIB_RGB_COLORS, &bits, nullptr, 0 );

    if( bitmap && bits )
    {
        const unsigned char* rgb = image.GetData();
        const unsigned char* alpha = image.GetAlpha();
        unsigned char*       to = static_cast<unsigned char*>( bits );

        for( size_t i = 0, n = static_cast<size_t>( aSize.x ) * aSize.y; i < n; ++i, rgb += 3, to += 4 )
        {
            const unsigned a = alpha ? alpha[i] : 255;
            to[0] = static_cast<unsigned char>( rgb[2] * a / 255 );
            to[1] = static_cast<unsigned char>( rgb[1] * a / 255 );
            to[2] = static_cast<unsigned char>( rgb[0] * a / 255 );
            to[3] = static_cast<unsigned char>( a );
        }

        HGDIOBJ       old = ::SelectObject( memory, bitmap );
        POINT         at = { aAt.x, aAt.y }, from = { 0, 0 };
        SIZE          size = { aSize.x, aSize.y };
        BLENDFUNCTION blend = { AC_SRC_OVER, 0, static_cast<BYTE>( std::lround( 255 * aOpacity ) ), AC_SRC_ALPHA };
        ::UpdateLayeredWindow( static_cast<HWND>( GetHandle() ), screen, &at, &size, memory, &from, 0, &blend, ULW_ALPHA );
        ::SelectObject( memory, old );
        ::DeleteObject( bitmap );
    }

    ::DeleteDC( memory );
    ::ReleaseDC( nullptr, screen );
#else
    wxUnusedVar( aOpacity );
    m_drawn = image;
    SetSize( aAt.x, aAt.y, aSize.x, aSize.y );
    Refresh( false );
#endif
}

} // namespace AI_DOCK
