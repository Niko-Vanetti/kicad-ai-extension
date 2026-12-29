/*
 * KiCad AI - paneles nativos de IA para KiCad
 * Copyright (C) 2026 Niko Vanetti y colaboradores
 * SPDX-License-Identifier: GPL-3.0-or-later
 */

#include "ai_choice_menu.h"

#include <algorithm>
#include <cmath>
#include <memory>
#include <utility>

#include <wx/dcbuffer.h>
#include <wx/dcclient.h>
#include <wx/display.h>
#include <wx/evtloop.h>
#include <wx/frame.h>
#include <wx/graphics.h>
#include <wx/time.h>
#include <wx/timer.h>
#include <wx/weakref.h>

#ifdef __WXMSW__
#include <wx/msw/wrapwin.h>
#include <dwmapi.h>
#endif

namespace AI_DOCK
{

namespace
{

/// La última que se cerró: pulsar su botón la cierra, no la vuelve a abrir.
wxWindow*  g_closedFrom = nullptr;
wxLongLong g_closedAt = 0;


class CHOICE_CARD : public wxFrame
{
public:
    CHOICE_CARD( wxWindow* aOwner, wxWindow* aAnchor, std::vector<CHOICE> aChoices, int aCurrent, const wxString& aHeading,
                 std::function<void( int )> aOnDone ) :
            wxFrame( wxGetTopLevelParent( aOwner ), wxID_ANY, wxEmptyString, wxDefaultPosition, wxDefaultSize,
                     wxBORDER_NONE | wxFRAME_NO_TASKBAR | wxFRAME_FLOAT_ON_PARENT ),
            m_anchor( aAnchor ),
            m_choices( std::move( aChoices ) ),
            m_current( aCurrent ),
            m_hover( aCurrent ),
            m_heading( aHeading ),
            m_onDone( std::move( aOnDone ) ),
            m_timer( this )
    {
        SetBackgroundStyle( wxBG_STYLE_PAINT );

#ifdef __WXMSW__
        // Esquinas redondas, borde y sombra de Windows 11; en los anteriores no hace nada.
        const int      round = 2;
        const wxColour line = THEME::Get().Line();
        const COLORREF edge = line.Red() | line.Green() << 8 | line.Blue() << 16;
        DwmSetWindowAttribute( static_cast<HWND>( GetHandle() ), 33, &round, sizeof( round ) );
        DwmSetWindowAttribute( static_cast<HWND>( GetHandle() ), 34, &edge, sizeof( edge ) );
#endif

        place();
        Bind( wxEVT_PAINT, [this]( wxPaintEvent& ) { onPaint(); } );
        Bind( wxEVT_CHAR_HOOK, &CHOICE_CARD::onKey, this );
        Bind( wxEVT_CLOSE_WINDOW, [this]( wxCloseEvent& ) { finish( -1 ); } );
        Bind( wxEVT_MOTION, [this]( wxMouseEvent& e ) { point( rowAt( e.GetY() ) ); } );
        Bind( wxEVT_LEFT_UP, [this]( wxMouseEvent& e ) { pick( rowAt( e.GetY() ) ); } );
        Bind( wxEVT_TIMER,
              [this]( wxTimerEvent& )
              {
                  if( shown() >= 1 )
                      m_timer.Stop();

                  Refresh( false );
              } );
        Bind( wxEVT_ACTIVATE,
              [this]( wxActivateEvent& e )
              {
                  e.Skip();

                  if( e.GetActive() )
                      m_wasActive = true;
                  else if( m_wasActive )
                      finish( -1 );
              } );
        m_since = wxGetUTCTimeMillis();
        m_timer.Start( 12 );
    }

private:
    int  edge() const { return FromDIP( 6 ); }
    int  headHeight() const { return m_heading.IsEmpty() ? 0 : FromDIP( 30 ); }
    int  gapOver( int aRow ) const { return m_choices[aRow].line ? FromDIP( 11 ) : 0; }
    int  rowHeight( int aRow ) const { return FromDIP( m_choices[aRow].about.IsEmpty() ? 34 : 54 ); }
    int  count() const { return static_cast<int>( m_choices.size() ); }
    bool icons() const { return std::any_of( m_choices.begin(), m_choices.end(), []( const CHOICE& c ) { return c.icon != ICON::NONE; } ); }

    double shown() const
    {
        const double t = std::clamp( ( wxGetUTCTimeMillis() - m_since ).ToDouble() / 140, 0.0, 1.0 );
        return 1 - std::pow( 1 - t, 3 );
    }

    int top( int aRow ) const
    {
        int y = edge() + headHeight();

        for( int i = 0; i < aRow; ++i )
            y += gapOver( i ) + rowHeight( i );

        return y + ( aRow < count() ? gapOver( aRow ) : 0 );
    }

    int textLeft() const { return edge() + FromDIP( icons() ? 46 : 12 ); }

    void place()
    {
        wxClientDC dc( this );
        int        width = FromDIP( 150 );
        dc.SetFont( THEME::Get().SmallFont() );
        width = std::max( width, dc.GetTextExtent( m_heading ).x );

        for( const CHOICE& choice : m_choices )
        {
            dc.SetFont( choice.about.IsEmpty() ? THEME::Get().Font() : THEME::Get().BoldFont() );
            width = std::max( width, dc.GetTextExtent( choice.title ).x );
            dc.SetFont( THEME::Get().SmallFont() );
            width = std::max( width, dc.GetTextExtent( choice.about ).x );
        }

        const wxRect anchor = m_anchor ? m_anchor->GetScreenRect() : wxRect( wxGetMousePosition(), wxSize( 1, 1 ) );
        const int    monitor = wxDisplay::GetFromPoint( anchor.GetPosition() );
        const wxRect area = wxDisplay( monitor == wxNOT_FOUND ? 0u : unsigned( monitor ) ).GetClientArea();
        width = std::min( width + textLeft() + edge() + FromDIP( 42 ), area.width );
        const int height = top( count() ) + edge();
        int       y = anchor.GetBottom() + ( m_anchor ? FromDIP( 6 ) : 0 );

        // Encima de su botón, que suele estar abajo; con el ratón, hacia abajo si cabe.
        if( m_anchor ? anchor.y - FromDIP( 6 ) - height >= area.y : y + height > area.GetBottom() )
            y = anchor.y - ( m_anchor ? FromDIP( 6 ) : 0 ) - height;

        SetSize( std::clamp( anchor.x, area.x, area.x + area.width - width ),
                 std::clamp( y, area.y, std::max( area.y, area.y + area.height - height ) ), width, height );
    }

    int rowAt( int aY ) const
    {
        for( int i = 0; i < count(); ++i )
        {
            if( aY >= top( i ) && aY < top( i ) + rowHeight( i ) )
                return m_choices[i].enabled ? i : -1;
        }

        return -1;
    }

    void point( int aRow )
    {
        SetCursor( aRow >= 0 ? wxCursor( wxCURSOR_HAND ) : wxNullCursor );

        if( aRow != m_hover )
        {
            m_hover = aRow;
            Refresh( false );
        }
    }

    void move( int aStep )
    {
        int to = m_hover < 0 && aStep < 0 ? 0 : m_hover;

        for( int i = 0; i < count(); ++i )
        {
            to = ( to + aStep + count() ) % count();

            if( m_choices[to].enabled )
                break;
        }

        m_hover = to;
        Refresh( false );
    }

    void pick( int aRow )
    {
        if( aRow >= 0 && m_choices[aRow].enabled )
            finish( aRow );
    }

    void finish( int aRow )
    {
        if( std::exchange( m_closing, true ) )
            return;

        g_closedFrom = m_anchor;
        g_closedAt = wxGetUTCTimeMillis();
        m_timer.Stop();
        Hide();
        Destroy();

        const auto done = m_onDone;
        done( aRow );
    }

    void onKey( wxKeyEvent& aEvent )
    {
        switch( aEvent.GetKeyCode() )
        {
        case WXK_ESCAPE:       finish( -1 );    break;
        case WXK_UP:           move( -1 );      break;
        case WXK_DOWN:         move( 1 );       break;
        case WXK_SPACE:
        case WXK_RETURN:
        case WXK_NUMPAD_ENTER: pick( m_hover ); break;
        default:               aEvent.Skip();
        }
    }

    void onPaint()
    {
        wxAutoBufferedPaintDC dc( this );
        const THEME&          theme = THEME::Get();
        dc.SetBackground( wxBrush( theme.Bg1() ) );
        dc.Clear();
        std::unique_ptr<wxGraphicsContext> gc( wxGraphicsContext::Create( dc ) );

        if( !gc )
            return;

        const wxSize size = GetClientSize();
        const double here = shown();
        auto         tint = [&]( const wxColour& aColour )
        {
            const wxColour back = theme.Bg1();
            auto           mix = [here]( int aTo, int aFrom ) { return static_cast<unsigned char>( aFrom + ( aTo - aFrom ) * here ); };
            return wxColour( mix( aColour.Red(), back.Red() ), mix( aColour.Green(), back.Green() ), mix( aColour.Blue(), back.Blue() ) );
        };
        gc->Translate( 0, ( 1 - here ) * FromDIP( 8 ) );

        if( !m_heading.IsEmpty() )
        {
            gc->SetFont( theme.SmallFont(), tint( theme.Dim() ) );
            gc->DrawText( m_heading, edge() + FromDIP( 12 ), edge() + FromDIP( 7 ) );
        }

        for( int i = 0; i < count(); ++i )
        {
            const CHOICE& one = m_choices[i];
            const int     y = top( i ), tall = rowHeight( i );
            const bool    on = i == m_current || one.checked;

            if( one.line )
            {
                gc->SetPen( wxPen( tint( theme.Line() ), std::max( 1, FromDIP( 1 ) ) ) );
                gc->StrokeLine( edge() + FromDIP( 8 ), y - FromDIP( 6 ), size.x - edge() - FromDIP( 8 ), y - FromDIP( 6 ) );
            }

            if( i == m_hover )
                FillRoundRect( gc.get(), wxRect2DDouble( edge(), y, size.x - 2 * edge(), tall ), FromDIP( 7 ), tint( theme.Bg3() ) );

            const wxColour ink = tint( one.enabled ? theme.Text() : theme.Dim() );

            if( one.icon != ICON::NONE )
            {
                const double s = FromDIP( 18 );
                DrawIcon( gc.get(), one.icon, wxRect2DDouble( edge() + FromDIP( 14 ), y + ( tall - s ) / 2, s, s ),
                          tint( on ? theme.Accent() : theme.Muted() ) );
            }

            const wxFont title = one.about.IsEmpty() ? theme.Font() : theme.BoldFont();
            double       high = 0, low = 0;
            gc->SetFont( title, ink );
            gc->GetTextExtent( one.title, nullptr, &high );

            if( !one.about.IsEmpty() )
            {
                gc->SetFont( theme.SmallFont(), tint( theme.Muted() ) );
                gc->GetTextExtent( one.about, nullptr, &low );
                low += FromDIP( 2 );
                gc->DrawText( one.about, textLeft(), y + ( tall - high - low ) / 2 + high + FromDIP( 2 ) );
            }

            gc->SetFont( title, ink );
            gc->DrawText( one.title, textLeft(), y + ( tall - high - low ) / 2 );

            if( on )
            {
                const double s = FromDIP( 16 );
                DrawIcon( gc.get(), ICON::CHECK, wxRect2DDouble( size.x - edge() - FromDIP( 12 ) - s, y + ( tall - s ) / 2, s, s ), tint( theme.Accent() ) );
            }
        }
    }

    wxWindow*                  m_anchor;
    std::vector<CHOICE>        m_choices;
    int                        m_current;
    int                        m_hover;
    wxString                   m_heading;
    std::function<void( int )> m_onDone;
    wxTimer                    m_timer;
    wxLongLong                 m_since = 0;
    bool                       m_wasActive = false;
    bool                       m_closing = false;
};


bool Open( wxWindow* aOwner, wxWindow* aAnchor, std::vector<CHOICE> aChoices, int aCurrent, const wxString& aHeading,
           std::function<void( int )> aOnDone )
{
    if( aChoices.empty() || ( aAnchor && g_closedFrom == aAnchor && wxGetUTCTimeMillis() - g_closedAt < 250 ) )
        return false;

    CHOICE_CARD* card = new CHOICE_CARD( aOwner, aAnchor, std::move( aChoices ), aCurrent, aHeading, std::move( aOnDone ) );
    card->Show();
    card->Raise();
    card->SetFocus();
    return true;
}

} // namespace


void ShowChoices( wxWindow* aAnchor, std::vector<CHOICE> aChoices, int aCurrent, std::function<void( int )> aOnPick,
                  const wxString& aHeading )
{
    Open( aAnchor, aAnchor, std::move( aChoices ), aCurrent, aHeading,
          [aOnPick]( int aPicked )
          {
              if( aPicked >= 0 )
                  aOnPick( aPicked );
          } );
}


int PickChoice( wxWindow* aOwner, std::vector<CHOICE> aChoices, int aCurrent, wxWindow* aAnchor, const wxString& aHeading )
{
    wxGUIEventLoop loop;
    int            picked = -1;
    const bool     open = Open( aOwner, aAnchor, std::move( aChoices ), aCurrent, aHeading,
                                [&]( int aPicked )
                                {
                                    picked = aPicked;
                                    loop.ScheduleExit();
                                } );

    if( open )
        loop.Run();

    return picked;
}

} // namespace AI_DOCK
