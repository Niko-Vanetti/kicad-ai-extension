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
#include <tuple>

#include <wx/dcbuffer.h>
#include <wx/dcclient.h>
#include <wx/graphics.h>
#include <wx/textctrl.h>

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

    m_other = new wxTextCtrl( this, wxID_ANY, wxEmptyString, wxDefaultPosition, wxDefaultSize, wxTE_PROCESS_ENTER | wxBORDER_NONE );
    m_other->SetHint( T( "Escribe tu respuesta y pulsa Enter" ) );
    m_other->SetMaxLength( 500 );
    m_other->Hide();
    m_other->Bind( wxEVT_TEXT_ENTER,
                   [this]( wxCommandEvent& )
                   {
                       wxString said = m_other->GetValue();

                       if( !said.Trim().Trim( false ).IsEmpty() )
                           answer( said );
                   } );
    m_other->Bind( wxEVT_KEY_DOWN,
                   [this]( wxKeyEvent& e )
                   {
                       if( e.GetKeyCode() == WXK_ESCAPE )
                           write( false );
                       else
                           e.Skip();
                   } );
}


void ASK_CARD::SetQuestions( std::vector<ASK_QUESTION> aQuestions, bool aFixed )
{
    std::erase_if( aQuestions, []( const ASK_QUESTION& q ) { return q.text.IsEmpty() || q.options.empty(); } );
    m_questions = std::move( aQuestions );
    m_answers.clear();
    m_hover = -1;
    m_fixed = aFixed;
    m_other->Hide();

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
            FillRoundRect( gc.get(), Rect2D( box ), FromDIP( 6 ), m_hover == static_cast<int>( m_spots.size() ) ? theme.Bg3() : theme.Bg1(),
                           i == 0 ? theme.Accent() : theme.Line() );
            gc->Flush();
            words();
        }

        m_spots.push_back( { box, i } );
        y = box.GetBottom() + 1 + FromDIP( 6 );
    }

    if( m_fixed )
        return y + pad - FromDIP( 6 );

    // La persona escribe la suya, o deja esta en manos de la IA.
    aDC.SetFont( theme.Font() );
    const int    high = aDC.GetCharHeight() + FromDIP( 14 ), inner = FromDIP( 10 );
    const wxRect line( pad, y, wide - 2 * pad, high );

    if( m_other->IsShown() )
    {
        if( gc )
        {
            FillRoundRect( gc.get(), Rect2D( line ), FromDIP( 6 ), theme.Bg1(), theme.Accent() );
            gc->Flush();
        }

        const wxRect field( line.x + inner, line.y + ( high - m_other->GetBestSize().y ) / 2, line.width - 2 * inner, m_other->GetBestSize().y );

        if( m_other->GetRect() != field )
            m_other->SetSize( field );

        return line.GetBottom() + 1 + pad;
    }

    const int gap = FromDIP( 6 ), half = ( line.width - gap ) / 2;

    for( const auto& [option, label, x, width] : { std::tuple{ OTHER, T( "Otra opción…" ), line.x, half },
                                                   std::tuple{ ANY, T( "La que tú quieras" ), line.x + half + gap, line.width - half - gap } } )
    {
        const wxRect box( x, y, width, high );
        const bool   over = m_hover == static_cast<int>( m_spots.size() );

        if( gc )
        {
            FillRoundRect( gc.get(), Rect2D( box ), FromDIP( 6 ), over ? theme.Bg3() : theme.Bg2(), theme.Line() );
            gc->Flush();
            aDC.SetFont( theme.Font() );
            aDC.SetTextForeground( over ? theme.Text() : theme.Muted() );
            aDC.DrawText( label, box.x + inner, box.y + FromDIP( 7 ) );
        }

        m_spots.push_back( { box, option } );
    }

    return line.GetBottom() + 1 + pad;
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
    if( aOption == OTHER )
        write( true );
    else
        answer( aOption == ANY ? T( "La que tú quieras" ) : m_questions[m_answers.size()].options[aOption].label );
}


void ASK_CARD::write( bool aOn )
{
    const THEME& theme = THEME::Get();
    m_other->SetFont( theme.Font() );
    m_other->SetBackgroundColour( theme.Bg1() );
    m_other->SetForegroundColour( theme.Text() );
    m_other->ChangeValue( wxEmptyString );
    m_other->Show( aOn );
    m_hover = -1;
    fit();
    Refresh();

    if( aOn )
        m_other->SetFocus();
}


void ASK_CARD::answer( const wxString& aText )
{
    if( m_answers.size() >= m_questions.size() )
        return;

    m_answers.push_back( aText );

    if( m_answers.size() < m_questions.size() )
    {
        write( false );
        return;
    }

    wxString out;

    for( size_t i = 0; i < m_answers.size(); ++i )
    {
        out += ( out.IsEmpty() ? wxString() : wxString( wxS( "\n" ) ) )
               + ( m_questions.size() > 1 ? m_questions[i].text + wxS( " → " ) : wxString() ) + m_answers[i];
    }

    CallAfter(
            [this, out]()
            {
                SetQuestions( {} );

                if( OnAnswer )
                    OnAnswer( out );
            } );
}

} // namespace AI_DOCK
