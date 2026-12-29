/*
 * KiCad AI - paneles nativos de IA para KiCad
 * Copyright (C) 2026 Niko Vanetti y colaboradores
 * SPDX-License-Identifier: GPL-3.0-or-later
 */

#include "ai_choice_menu.h"
#include "ai_dock_theme.h"

#include <algorithm>
#include <memory>
#include <utility>

#include <wx/dcbuffer.h>
#include <wx/dcclient.h>
#include <wx/display.h>
#include <wx/frame.h>
#include <wx/graphics.h>
#include <wx/time.h>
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
    CHOICE_CARD( wxWindow* aAnchor, std::vector<CHOICE> aChoices, int aCurrent, std::function<void( int )> aOnPick ) :
            wxFrame( wxGetTopLevelParent( aAnchor ), wxID_ANY, wxEmptyString, wxDefaultPosition, wxDefaultSize,
                     wxBORDER_NONE | wxFRAME_NO_TASKBAR | wxFRAME_FLOAT_ON_PARENT ),
            m_anchor( aAnchor ),
            m_choices( std::move( aChoices ) ),
            m_current( aCurrent ),
            m_hover( aCurrent ),
            m_onPick( std::move( aOnPick ) )
    {
        SetBackgroundStyle( wxBG_STYLE_PAINT );
        SetCursor( wxCursor( wxCURSOR_HAND ) );

#ifdef __WXMSW__
        // Esquinas redondas y borde de Windows 11; en los anteriores no hace nada.
        const int      round = 2;
        const wxColour line = THEME::Get().Line();
        const COLORREF edge = line.Red() | line.Green() << 8 | line.Blue() << 16;
        DwmSetWindowAttribute( static_cast<HWND>( GetHandle() ), 33, &round, sizeof( round ) );
        DwmSetWindowAttribute( static_cast<HWND>( GetHandle() ), 34, &edge, sizeof( edge ) );
#endif

        place();
        Bind( wxEVT_PAINT, [this]( wxPaintEvent& ) { onPaint(); } );
        Bind( wxEVT_CHAR_HOOK, &CHOICE_CARD::onKey, this );
        Bind( wxEVT_CLOSE_WINDOW, [this]( wxCloseEvent& ) { dismiss(); } );
        Bind( wxEVT_MOTION, [this]( wxMouseEvent& e ) { point( rowAt( e.GetY() ) ); } );
        Bind( wxEVT_LEFT_UP, [this]( wxMouseEvent& e ) { pick( rowAt( e.GetY() ) ); } );
        Bind( wxEVT_ACTIVATE,
              [this]( wxActivateEvent& e )
              {
                  e.Skip();

                  if( e.GetActive() )
                      m_wasActive = true;
                  else if( m_wasActive )
                      dismiss();
              } );
    }

private:
    int edge() const { return FromDIP( 6 ); }
    int rowHeight() const { return FromDIP( 52 ); }

    void place()
    {
        wxClientDC dc( this );
        int        width = FromDIP( 220 );

        for( const CHOICE& choice : m_choices )
        {
            dc.SetFont( THEME::Get().BoldFont() );
            width = std::max( width, dc.GetTextExtent( choice.title ).x );
            dc.SetFont( THEME::Get().SmallFont() );
            width = std::max( width, dc.GetTextExtent( choice.about ).x );
        }

        const wxRect anchor = m_anchor->GetScreenRect();
        const int    monitor = wxDisplay::GetFromPoint( anchor.GetPosition() );
        const wxRect area = wxDisplay( monitor == wxNOT_FOUND ? 0u : unsigned( monitor ) ).GetClientArea();
        width = std::min( width + 2 * edge() + FromDIP( 54 ), area.width );
        const int height = 2 * edge() + rowHeight() * static_cast<int>( m_choices.size() );
        const int above = anchor.y - FromDIP( 6 ) - height;
        SetSize( std::clamp( anchor.x, area.x, area.x + area.width - width ),
                 above >= area.y ? above : anchor.GetBottom() + FromDIP( 6 ), width, height );
    }

    int rowAt( int aY ) const
    {
        const int row = aY < edge() ? -1 : ( aY - edge() ) / rowHeight();
        return row < static_cast<int>( m_choices.size() ) ? row : -1;
    }

    void point( int aRow )
    {
        if( aRow >= 0 && aRow != m_hover )
        {
            m_hover = aRow;
            Refresh();
        }
    }

    void pick( int aRow )
    {
        if( aRow < 0 || m_closing )
            return;

        auto onPick = m_onPick;
        dismiss();
        onPick( aRow );
    }

    void dismiss()
    {
        if( std::exchange( m_closing, true ) )
            return;

        g_closedFrom = m_anchor;
        g_closedAt = wxGetUTCTimeMillis();
        Hide();
        Destroy();
    }

    void onKey( wxKeyEvent& aEvent )
    {
        const int count = static_cast<int>( m_choices.size() );

        switch( aEvent.GetKeyCode() )
        {
        case WXK_ESCAPE:       dismiss();                                break;
        case WXK_UP:           point( ( m_hover + count - 1 ) % count ); break;
        case WXK_DOWN:         point( ( m_hover + 1 ) % count );         break;
        case WXK_SPACE:
        case WXK_RETURN:
        case WXK_NUMPAD_ENTER: pick( m_hover );                          break;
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
        int          y = edge();

        for( int i = 0; i < static_cast<int>( m_choices.size() ); ++i, y += rowHeight() )
        {
            if( i == m_hover )
                FillRoundRect( gc.get(), wxRect2DDouble( edge(), y, size.x - 2 * edge(), rowHeight() ), FromDIP( 7 ), theme.Bg3() );

            double tall = 0, low = 0;
            gc->SetFont( theme.BoldFont(), theme.Text() );
            gc->GetTextExtent( m_choices[i].title, nullptr, &tall );
            gc->SetFont( theme.SmallFont(), theme.Muted() );
            gc->GetTextExtent( m_choices[i].about, nullptr, &low );

            const double x = edge() + FromDIP( 12 );
            const double top = y + ( rowHeight() - tall - low - FromDIP( 2 ) ) / 2.0;
            gc->DrawText( m_choices[i].about, x, top + tall + FromDIP( 2 ) );
            gc->SetFont( theme.BoldFont(), theme.Text() );
            gc->DrawText( m_choices[i].title, x, top );

            if( i == m_current )
            {
                const double s = FromDIP( 16 );
                DrawIcon( gc.get(), ICON::CHECK,
                          wxRect2DDouble( size.x - edge() - FromDIP( 12 ) - s, y + ( rowHeight() - s ) / 2.0, s, s ), theme.Accent() );
            }
        }
    }

    wxWindow*                  m_anchor;
    std::vector<CHOICE>        m_choices;
    int                        m_current;
    int                        m_hover;
    std::function<void( int )> m_onPick;
    bool                       m_wasActive = false;
    bool                       m_closing = false;
};

} // namespace


void ShowChoices( wxWindow* aAnchor, std::vector<CHOICE> aChoices, int aCurrent, std::function<void( int )> aOnPick )
{
    if( aChoices.empty() || ( g_closedFrom == aAnchor && wxGetUTCTimeMillis() - g_closedAt < 250 ) )
        return;

    CHOICE_CARD* card = new CHOICE_CARD( aAnchor, std::move( aChoices ), aCurrent, std::move( aOnPick ) );
    card->Show();
    card->Raise();
    card->SetFocus();
}

} // namespace AI_DOCK
