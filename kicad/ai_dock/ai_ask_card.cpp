/*
 * KiCad AI - paneles nativos de IA para KiCad
 * Copyright (C) 2026 Niko Vanetti y colaboradores
 * SPDX-License-Identifier: GPL-3.0-or-later
 */

#include "ai_ask_card.h"
#include "ai_dock_logic.h"
#include "ai_dock_theme.h"
#include "ai_dock_widgets.h"

#include <memory>

#include <wx/dcbuffer.h>
#include <wx/dcclient.h>
#include <wx/graphics.h>

namespace AI_DOCK
{

ASK_CARD::ASK_CARD( wxWindow* aParent ) :
        wxWindow( aParent, wxID_ANY, wxDefaultPosition, wxDefaultSize, wxFULL_REPAINT_ON_RESIZE )
{
    SetBackgroundStyle( wxBG_STYLE_PAINT );
    Hide();
    Bind( wxEVT_PAINT,
          [this]( wxPaintEvent& )
          {
              wxAutoBufferedPaintDC dc( this );
              draw( dc, true );
          } );
    Bind( wxEVT_SIZE, [this]( wxSizeEvent& e ) { e.Skip(); CallAfter( [this]() { fit(); } ); } );

    for( const auto& type : { wxEVT_MOTION, wxEVT_LEFT_DOWN, wxEVT_LEFT_DCLICK, wxEVT_LEAVE_WINDOW } )
        Bind( type, &ASK_CARD::onMouse, this );
}


void ASK_CARD::SetQuestions( std::vector<ASK_QUESTION> aQuestions )
{
    std::erase_if( aQuestions, []( const ASK_QUESTION& q ) { return q.text.IsEmpty() || q.options.empty(); } );
    m_questions = std::move( aQuestions );
    m_answers.clear();
    m_hover = -1;

    if( IsShown() == m_questions.empty() )
        Show( !m_questions.empty() );

    fit();
    GetParent()->Layout();
    Refresh();
}


void ASK_CARD::fit()
{
    if( m_questions.empty() )
        return;

    wxClientDC dc( this );

    if( const int high = draw( dc, false ); high != GetMinSize().y )
    {
        SetMinSize( wxSize( -1, high ) );
        GetParent()->Layout();
        Refresh();
    }
}


int ASK_CARD::draw( wxDC& aDC, bool aPaint )
{
    const THEME& theme = THEME::Get();
    const int    pad = FromDIP( 12 ), wide = std::max( FromDIP( 120 ), GetClientSize().x );
    m_spots.clear();

    if( aPaint )
    {
        aDC.SetBackground( wxBrush( GetParent()->GetBackgroundColour() ) );
        aDC.Clear();
    }

    if( m_answers.size() >= m_questions.size() )
        return pad;

    std::unique_ptr<wxGraphicsContext> gc;

    if( aPaint )
    {
        gc.reset( wxGraphicsContext::CreateFromUnknownDC( aDC ) );

        if( gc )
            FillRoundRect( gc.get(), wxRect2DDouble( 0.5, 0.5, GetClientSize().x - 1, GetClientSize().y - 1 ), FromDIP( 8 ), theme.Bg2(), theme.Line() );
    }

    int y = pad;

    auto text = [&]( const wxString& aText, const wxFont& aFont, const wxColour& aColour, int aX, int aWidth )
    {
        aDC.SetFont( aFont );
        aDC.SetTextForeground( aColour );

        for( const std::string& line : WrapText( std::string( aText.ToUTF8() ), std::max( 1, aWidth ),
                                                 [&]( const std::string& s ) { return aDC.GetTextExtent( wxString::FromUTF8( s ) ).x; } ) )
        {
            if( aPaint )
                aDC.DrawText( wxString::FromUTF8( line ), aX, y );

            y += aDC.GetCharHeight();
        }
    };

    if( gc )
        gc->Flush();

    const ASK_QUESTION& now = m_questions[m_answers.size()];

    if( m_questions.size() > 1 )
    {
        text( wxString::Format( T( "Pregunta %zu de %zu" ), m_answers.size() + 1, m_questions.size() ), theme.SmallFont(), theme.Muted(), pad, wide - 2 * pad );
        y += FromDIP( 2 );
    }

    text( now.text, theme.BoldFont(), theme.Text(), pad, wide - 2 * pad );
    y += FromDIP( 8 );

    for( int i = 0; i < static_cast<int>( now.options.size() ); ++i )
    {
        const int top = y, inner = FromDIP( 10 );

        // Primero se mide: el fondo va debajo del texto.
        auto words = [&]()
        {
            y = top + FromDIP( 7 );
            text( now.options[i].label, theme.Font(), theme.Text(), pad + inner, wide - 2 * pad - 2 * inner );

            if( !now.options[i].about.IsEmpty() )
                text( now.options[i].about, theme.SmallFont(), theme.Muted(), pad + inner, wide - 2 * pad - 2 * inner );

            y += FromDIP( 7 );
        };

        const bool paint = aPaint;
        aPaint = false;
        words();
        aPaint = paint;
        const wxRect box( pad, top, wide - 2 * pad, y - top );

        if( gc )
        {
            FillRoundRect( gc.get(), wxRect2DDouble( box ), FromDIP( 6 ), m_hover == static_cast<int>( m_spots.size() ) ? theme.Bg3() : theme.Bg1(),
                           i == 0 ? theme.Accent() : theme.Line() );
            gc->Flush();
            words();
        }

        m_spots.push_back( { box, i } );
        y = box.GetBottom() + 1 + FromDIP( 6 );
    }

    const wxString skip = T( "Decide tú el resto" );
    aDC.SetFont( theme.SmallFont() );
    const wxRect box( pad, y, aDC.GetTextExtent( skip ).x + FromDIP( 8 ), aDC.GetCharHeight() + FromDIP( 8 ) );

    if( aPaint )
    {
        aDC.SetTextForeground( m_hover == static_cast<int>( m_spots.size() ) ? theme.Text() : theme.Muted() );
        aDC.DrawText( skip, box.x, box.y + FromDIP( 4 ) );
    }

    m_spots.push_back( { box, SKIP } );
    return box.GetBottom() + 1 + FromDIP( 6 );
}


void ASK_CARD::onMouse( wxMouseEvent& aEvent )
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
        pick( m_spots[over].option );
}


void ASK_CARD::pick( int aOption )
{
    if( aOption != SKIP )
        m_answers.push_back( m_questions[m_answers.size()].options[aOption].label );

    m_hover = -1;

    if( aOption != SKIP && m_answers.size() < m_questions.size() )
    {
        fit();
        Refresh();
        return;
    }

    wxString out;

    for( size_t i = 0; i < m_answers.size(); ++i )
    {
        out += ( out.IsEmpty() ? wxString() : wxString( wxS( "\n" ) ) )
               + ( m_questions.size() > 1 ? m_questions[i].text + wxS( " → " ) : wxString() ) + m_answers[i];
    }

    if( aOption == SKIP )
        out += ( out.IsEmpty() ? wxString() : wxString( wxS( "\n" ) ) ) + T( "Lo que falta decídelo tú, con lo que recomiendas." );

    CallAfter(
            [this, out]()
            {
                SetQuestions( {} );

                if( OnAnswer )
                    OnAnswer( out );
            } );
}

} // namespace AI_DOCK
