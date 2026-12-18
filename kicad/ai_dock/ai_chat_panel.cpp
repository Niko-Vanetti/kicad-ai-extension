/*
 * KiCad AI - paneles nativos de IA para KiCad
 * Copyright (C) 2026 Niko Vanetti y colaboradores
 * SPDX-License-Identifier: GPL-3.0-or-later
 */

#include "ai_chat_panel.h"

#include <algorithm>
#include <memory>

#include <wx/dcbuffer.h>
#include <wx/menu.h>
#include <wx/sizer.h>
#include <wx/stattext.h>
#include <wx/textctrl.h>

namespace AI_DOCK
{

namespace
{

/// Ícono fijo, sin interacción (el destello del título).
class ICON_VIEW : public wxWindow
{
public:
    ICON_VIEW( wxWindow* aParent, ICON aIcon, const wxColour& aColour, int aSide ) :
            wxWindow( aParent, wxID_ANY, wxDefaultPosition, wxSize( aSide, aSide ), wxBORDER_NONE ),
            m_icon( aIcon ),
            m_colour( aColour )
    {
        SetBackgroundStyle( wxBG_STYLE_PAINT );
        SetMinSize( wxSize( aSide, aSide ) );

        Bind( wxEVT_PAINT,
              [this]( wxPaintEvent& )
              {
                  wxAutoBufferedPaintDC dc( this );
                  dc.SetBackground( wxBrush( GetParent()->GetBackgroundColour() ) );
                  dc.Clear();

                  std::unique_ptr<wxGraphicsContext> gc( wxGraphicsContext::Create( dc ) );

                  if( gc )
                  {
                      wxSize s = GetClientSize();
                      DrawIcon( gc.get(), m_icon, wxRect2DDouble( 0, 0, s.x, s.y ), m_colour );
                  }
              } );
    }

private:
    ICON     m_icon;
    wxColour m_colour;
};


wxWindow* MakeSeparator( wxWindow* aParent )
{
    wxWindow* line = new wxWindow( aParent, wxID_ANY, wxDefaultPosition, wxSize( -1, 1 ) );
    line->SetMinSize( wxSize( -1, 1 ) );
    line->SetBackgroundColour( THEME::Get().Line() );
    return line;
}


std::vector<wxString> Wrap( wxDC& aDc, const wxString& aText, int aWidth )
{
    auto measure = [&aDc]( const std::string& aLine )
    {
        return aDc.GetTextExtent( wxString::FromUTF8( aLine ) ).x;
    };

    std::vector<wxString> out;

    for( const std::string& line : WrapText( std::string( aText.ToUTF8() ), aWidth, measure ) )
        out.push_back( wxString::FromUTF8( line ) );

    return out;
}

} // namespace


// -------------------------------------------------------------------- CHAT_VIEW

CHAT_VIEW::CHAT_VIEW( wxWindow* aParent ) :
        wxScrolledCanvas( aParent, wxID_ANY, wxDefaultPosition, wxDefaultSize,
                          wxBORDER_NONE | wxVSCROLL | wxFULL_REPAINT_ON_RESIZE )
{
    SetBackgroundStyle( wxBG_STYLE_PAINT );
    SetBackgroundColour( THEME::Get().Bg0() );
    SetFont( THEME::Get().Font() );
    SetScrollRate( 0, FromDIP( 12 ) );
    ShowScrollbars( wxSHOW_SB_NEVER, wxSHOW_SB_DEFAULT );

    Bind( wxEVT_PAINT, &CHAT_VIEW::onPaint, this );
    Bind( wxEVT_SIZE, &CHAT_VIEW::onSize, this );
    Bind( wxEVT_MOTION, &CHAT_VIEW::onMouse, this );
    Bind( wxEVT_LEFT_UP, &CHAT_VIEW::onMouse, this );
    Bind( wxEVT_LEAVE_WINDOW, &CHAT_VIEW::onMouse, this );
}


const std::vector<wxString>& CHAT_VIEW::Examples()
{
    static const std::vector<wxString> examples = {
        T( "Revisa la placa completa y dime todo lo que esté mal" ),
        T( "Calcula las resistencias de pull-up del bus I²C" ),
        T( "Busca un diodo TVS para proteger el conector USB" ),
        T( "Simula 5 ms con los motores en marcha" ),
    };

    return examples;
}


void CHAT_VIEW::Add( const CHAT_MESSAGE& aMessage )
{
    m_messages.push_back( aMessage );
    relayout();

    // Baja hasta el último mensaje.
    int unit = 0;
    GetScrollPixelsPerUnit( nullptr, &unit );

    if( unit > 0 )
        Scroll( 0, m_contentHeight / unit );

    Refresh();
}


void CHAT_VIEW::ClearMessages()
{
    m_messages.clear();
    relayout();
    Scroll( 0, 0 );
    Refresh();
}


void CHAT_VIEW::relayout()
{
    m_layout.clear();
    m_exampleRects.clear();

    const int width = GetClientSize().x;

    if( width <= 0 )
        return;

    wxClientDC dc( this );
    dc.SetFont( THEME::Get().Font() );

    const int margin = FromDIP( 12 );
    const int padX = FromDIP( 11 );
    const int padY = FromDIP( 8 );
    const int lineH = dc.GetCharHeight() + FromDIP( 3 );
    int       y = margin;

    if( m_messages.empty() )
    {
        // Ejemplos centrados en la vista vacía; la posición vertical se ajusta al pintar.
        const int rowW = width - 2 * margin;
        const int textW = rowW - FromDIP( 40 );
        y = 0;

        for( const wxString& example : Examples() )
        {
            int lines = static_cast<int>( Wrap( dc, example, textW ).size() );
            int h = lines * lineH + 2 * padY;
            m_exampleRects.emplace_back( margin, y, rowW, h );
            y += h + FromDIP( 6 );
        }

        m_contentHeight = 0;
        SetVirtualSize( width, GetClientSize().y );
        return;
    }

    for( size_t i = 0; i < m_messages.size(); ++i )
    {
        const CHAT_MESSAGE& msg = m_messages[i];
        LAYOUT_ITEM         item;
        item.messageIndex = i;

        switch( msg.role )
        {
        case CHAT_MESSAGE::ROLE::USER:
        {
            int maxText = std::max( FromDIP( 60 ), ( width - 2 * margin ) * 82 / 100 - 2 * padX );
            item.lines = Wrap( dc, msg.text, maxText );

            int textW = 0;

            for( const wxString& line : item.lines )
                textW = std::max( textW, dc.GetTextExtent( line ).x );

            int bw = textW + 2 * padX;
            int bh = static_cast<int>( item.lines.size() ) * lineH + 2 * padY;
            item.bubble = wxRect( width - margin - bw, y, bw, bh );
            break;
        }

        case CHAT_MESSAGE::ROLE::ASSISTANT:
        {
            int indent = FromDIP( 24 );
            item.lines = Wrap( dc, msg.text, width - 2 * margin - indent );
            int bh = static_cast<int>( item.lines.size() ) * lineH;
            item.bubble = wxRect( margin + indent, y, width - 2 * margin - indent, bh );
            break;
        }

        case CHAT_MESSAGE::ROLE::NOTICE:
        {
            item.lines = Wrap( dc, msg.text, width - 2 * margin - 2 * padX - FromDIP( 3 ) );
            int bh = static_cast<int>( item.lines.size() ) * lineH + 2 * padY;
            item.bubble = wxRect( margin, y, width - 2 * margin, bh );
            break;
        }
        }

        y = item.bubble.GetBottom() + FromDIP( 14 );
        m_layout.push_back( std::move( item ) );
    }

    m_contentHeight = y;
    SetVirtualSize( width, m_contentHeight );
}


void CHAT_VIEW::onSize( wxSizeEvent& aEvent )
{
    relayout();
    Refresh();
    aEvent.Skip();
}


void CHAT_VIEW::paintEmpty( wxGraphicsContext* aGc, const wxSize& aSize )
{
    const THEME& theme = THEME::Get();
    const int    margin = FromDIP( 12 );

    int examplesH = 0;

    if( !m_exampleRects.empty() )
        examplesH = m_exampleRects.back().GetBottom() + 1;

    wxFont title = theme.BoldFont();
    title.SetFractionalPointSize( title.GetFractionalPointSize() * 1.15 );

    double tw = 0, th = 0;
    aGc->SetFont( title, theme.Text() );
    aGc->GetTextExtent( T( "¿Qué diseñamos hoy?" ), &tw, &th );

    const int subtitleH = FromDIP( 20 );
    const int blockH = static_cast<int>( th ) + FromDIP( 6 ) + subtitleH + FromDIP( 14 ) + examplesH;
    int       top = std::max( margin, ( aSize.y - blockH ) / 2 );

    int iconSide = FromDIP( 22 );
    DrawIcon( aGc, ICON::SPARKLE,
              wxRect2DDouble( ( aSize.x - iconSide ) / 2.0, top - iconSide - FromDIP( 10 ), iconSide,
                              iconSide ),
              theme.Accent() );

    aGc->DrawText( T( "¿Qué diseñamos hoy?" ), ( aSize.x - tw ) / 2.0, top );
    top += static_cast<int>( th ) + FromDIP( 6 );

    wxString subtitle = T( "Pídeme una revisión, un cálculo o una pieza." );
    aGc->SetFont( theme.Font(), theme.Muted() );
    aGc->GetTextExtent( subtitle, &tw, &th );
    aGc->DrawText( subtitle, std::max( 0.0, ( aSize.x - tw ) / 2.0 ), top );
    top += subtitleH + FromDIP( 14 );

    wxClientDC dc( this );
    dc.SetFont( theme.Font() );
    const int lineH = dc.GetCharHeight() + FromDIP( 3 );

    for( size_t i = 0; i < m_exampleRects.size(); ++i )
    {
        wxRect rc = m_exampleRects[i];
        rc.y += top;
        // Guarda la posición real para el ratón.
        m_exampleRects[i].y = rc.y;

        bool hover = static_cast<int>( i ) == m_hoverExample;
        FillRoundRect( aGc, wxRect2DDouble( rc.x, rc.y, rc.width, rc.height ), FromDIP( 7 ),
                       hover ? theme.Bg3() : theme.Bg2(), hover ? theme.Accent() : theme.Line() );

        int side = FromDIP( 13 );
        DrawIcon( aGc, ICON::SPARKLE,
                  wxRect2DDouble( rc.x + FromDIP( 11 ), rc.y + FromDIP( 9 ), side, side ),
                  theme.Accent() );

        aGc->SetFont( theme.Font(), theme.Text() );
        int ty = rc.y + FromDIP( 8 );

        for( const wxString& line : Wrap( dc, Examples()[i], rc.width - FromDIP( 40 ) ) )
        {
            aGc->DrawText( line, rc.x + FromDIP( 32 ), ty );
            ty += lineH;
        }
    }
}


void CHAT_VIEW::onPaint( wxPaintEvent& )
{
    wxAutoBufferedPaintDC dc( this );
    const THEME&          theme = THEME::Get();

    dc.SetBackground( wxBrush( theme.Bg0() ) );
    dc.Clear();

    std::unique_ptr<wxGraphicsContext> gc( wxGraphicsContext::Create( dc ) );

    if( !gc )
        return;

    const wxSize size = GetClientSize();

    if( m_messages.empty() )
    {
        relayout();
        paintEmpty( gc.get(), size );
        return;
    }

    int viewX = 0, viewY = 0;
    CalcUnscrolledPosition( 0, 0, &viewX, &viewY );
    gc->Translate( 0, -viewY );

    wxClientDC mdc( this );
    mdc.SetFont( theme.Font() );
    const int lineH = mdc.GetCharHeight() + FromDIP( 3 );
    const int padX = FromDIP( 11 );
    const int padY = FromDIP( 8 );

    for( const LAYOUT_ITEM& item : m_layout )
    {
        const CHAT_MESSAGE& msg = m_messages[item.messageIndex];
        const wxRect&       rc = item.bubble;

        if( rc.GetBottom() < viewY || rc.y > viewY + size.y )
            continue;

        int ty = rc.y;
        int tx = rc.x;

        switch( msg.role )
        {
        case CHAT_MESSAGE::ROLE::USER:
            FillRoundRect( gc.get(), wxRect2DDouble( rc.x, rc.y, rc.width, rc.height ), FromDIP( 10 ),
                           theme.UserBubble() );
            gc->SetFont( theme.Font(), theme.Text() );
            tx += padX;
            ty += padY;
            break;

        case CHAT_MESSAGE::ROLE::ASSISTANT:
        {
            int side = FromDIP( 15 );
            DrawIcon( gc.get(), ICON::SPARKLE,
                      wxRect2DDouble( rc.x - FromDIP( 22 ), rc.y + FromDIP( 1 ), side, side ),
                      theme.Accent() );
            gc->SetFont( theme.Font(), theme.Text() );
            break;
        }

        case CHAT_MESSAGE::ROLE::NOTICE:
            FillRoundRect( gc.get(), wxRect2DDouble( rc.x, rc.y, rc.width, rc.height ), FromDIP( 7 ),
                           theme.Bg2(), theme.Line() );
            gc->SetBrush( wxBrush( theme.Warn() ) );
            gc->SetPen( *wxTRANSPARENT_PEN );
            gc->DrawRectangle( rc.x, rc.y + FromDIP( 6 ), FromDIP( 3 ), rc.height - FromDIP( 12 ) );
            gc->SetFont( theme.Font(), theme.Muted() );
            tx += padX + FromDIP( 3 );
            ty += padY;
            break;
        }

        for( const wxString& line : item.lines )
        {
            gc->DrawText( line, tx, ty );
            ty += lineH;
        }
    }
}


void CHAT_VIEW::onMouse( wxMouseEvent& aEvent )
{
    if( !m_messages.empty() )
    {
        aEvent.Skip();
        return;
    }

    int hit = -1;

    if( !aEvent.Leaving() )
    {
        for( size_t i = 0; i < m_exampleRects.size(); ++i )
        {
            if( m_exampleRects[i].Contains( aEvent.GetPosition() ) )
                hit = static_cast<int>( i );
        }
    }

    if( aEvent.LeftUp() && hit >= 0 )
    {
        wxCommandEvent evt( wxEVT_BUTTON, GetId() );
        evt.SetEventObject( this );
        evt.SetString( Examples()[hit] );
        ProcessWindowEvent( evt );
        return;
    }

    if( hit != m_hoverExample )
    {
        m_hoverExample = hit;
        SetCursor( hit >= 0 ? wxCursor( wxCURSOR_HAND ) : wxNullCursor );
        Refresh();
    }
}


// ---------------------------------------------------------------- AI_CHAT_PANEL

wxString AI_CHAT_PANEL::EngineNotConnectedNotice()
{
    return T( "El motor de IA todavía no está conectado a este panel: llega en la siguiente "
              "fase de KiCad AI. Tu mensaje queda guardado aquí durante esta sesión." );
}


AI_CHAT_PANEL::AI_CHAT_PANEL( wxWindow* aParent ) :
        wxPanel( aParent, wxID_ANY, wxDefaultPosition, wxDefaultSize,
                 wxBORDER_NONE | wxTAB_TRAVERSAL )
{
    const THEME& theme = THEME::Get();
    SetBackgroundColour( theme.Bg0() );
    SetForegroundColour( theme.Text() );
    SetFont( theme.Font() );

    // Cabecera: título, modelo y conversación nueva.
    wxPanel* header = new wxPanel( this );
    header->SetBackgroundColour( theme.Bg1() );

    wxBoxSizer* hs = new wxBoxSizer( wxHORIZONTAL );
    hs->Add( new ICON_VIEW( header, ICON::SPARKLE, theme.Accent(), FromDIP( 16 ) ), 0,
             wxALIGN_CENTER_VERTICAL | wxLEFT, FromDIP( 12 ) );
    hs->Add( MakeLabel( header, T( "Asistente de diseño" ), theme.Text(), theme.BoldFont() ), 0,
             wxALIGN_CENTER_VERTICAL | wxLEFT, FromDIP( 8 ) );
    hs->AddStretchSpacer();

    m_model = new FLAT_BUTTON( header, wxID_ANY, T( "Sin modelo" ), FLAT_BUTTON::KIND::CHIP,
                               ICON::NONE, ICON::CHEVRON_DOWN );
    m_model->SetToolTip( T( "Elegir el modelo de IA" ) );
    hs->Add( m_model, 0, wxALIGN_CENTER_VERTICAL | wxRIGHT, FromDIP( 4 ) );

    FLAT_BUTTON* newChat = new FLAT_BUTTON( header, wxID_ANY, wxEmptyString,
                                            FLAT_BUTTON::KIND::GHOST, ICON::NEW_CHAT );
    newChat->SetSquare( FromDIP( 28 ) );
    newChat->SetToolTip( T( "Conversación nueva" ) );
    hs->Add( newChat, 0, wxALIGN_CENTER_VERTICAL | wxRIGHT, FromDIP( 8 ) );

    wxBoxSizer* hv = new wxBoxSizer( wxVERTICAL );
    hv->Add( hs, 1, wxEXPAND | wxTOP | wxBOTTOM, FromDIP( 8 ) );
    header->SetSizer( hv );

    m_view = new CHAT_VIEW( this );

    // Caja de texto con adjuntar y enviar.
    m_input = new TEXT_BOX( this, T( "Escribe a la IA… usa @ para nombrar una pieza o red" ), true );

    FLAT_BUTTON* attach = new FLAT_BUTTON( m_input, wxID_ANY, wxEmptyString,
                                           FLAT_BUTTON::KIND::GHOST, ICON::ATTACH );
    attach->SetSquare( FromDIP( 28 ) );
    attach->SetToolTip( T( "Adjuntar datasheets llega con el motor de IA" ) );
    attach->Enable( false );

    m_send = new FLAT_BUTTON( m_input, wxID_ANY, wxEmptyString, FLAT_BUTTON::KIND::PRIMARY,
                              ICON::SEND );
    m_send->SetSquare( FromDIP( 30 ) );
    m_send->SetToolTip( T( "Enviar (Intro). Mayús + Intro para otra línea." ) );

    wxSizer* footer = m_input->GetFooterSizer();
    footer->Add( attach, 0, wxALIGN_CENTER_VERTICAL );
    footer->AddStretchSpacer();
    footer->Add( m_send, 0, wxALIGN_CENTER_VERTICAL );

    wxBoxSizer* top = new wxBoxSizer( wxVERTICAL );
    top->Add( header, 0, wxEXPAND );
    top->Add( MakeSeparator( this ), 0, wxEXPAND );
    top->Add( m_view, 1, wxEXPAND );
    top->Add( m_input, 0, wxEXPAND | wxALL, FromDIP( 10 ) );
    SetSizer( top );

    newChat->Bind( wxEVT_BUTTON, &AI_CHAT_PANEL::onNewChat, this );
    m_model->Bind( wxEVT_BUTTON, &AI_CHAT_PANEL::onModelMenu, this );
    m_send->Bind( wxEVT_BUTTON, [this]( wxCommandEvent& ) { Send(); } );
    m_input->GetTextCtrl()->Bind( wxEVT_KEY_DOWN, &AI_CHAT_PANEL::onKeyDown, this );

    m_view->Bind( wxEVT_BUTTON,
                  [this]( wxCommandEvent& aEvent )
                  {
                      m_input->GetTextCtrl()->ChangeValue( aEvent.GetString() );
                      m_input->GetTextCtrl()->SetInsertionPointEnd();
                      m_input->GetTextCtrl()->SetFocus();
                      // ChangeValue no envía wxEVT_TEXT; se avisa a mano para ocultar la ayuda.
                      wxCommandEvent changed( wxEVT_TEXT, m_input->GetTextCtrl()->GetId() );
                      changed.SetEventObject( m_input->GetTextCtrl() );
                      m_input->GetTextCtrl()->ProcessWindowEvent( changed );
                  } );
}


void AI_CHAT_PANEL::Send()
{
    wxString text = m_input->GetValue();
    text.Trim( true ).Trim( false );

    if( text.IsEmpty() )
        return;

    m_view->Add( { CHAT_MESSAGE::ROLE::USER, text } );
    m_view->Add( { CHAT_MESSAGE::ROLE::NOTICE, EngineNotConnectedNotice() } );
    m_input->Clear();
    m_input->GetTextCtrl()->SetFocus();
}


void AI_CHAT_PANEL::onNewChat( wxCommandEvent& )
{
    m_view->ClearMessages();
    m_input->Clear();
}


void AI_CHAT_PANEL::onModelMenu( wxCommandEvent& )
{
    wxMenu menu;
    wxMenuItem* item = menu.Append( wxID_ANY, T( "Los modelos se eligen cuando se conecte el motor" ) );
    item->Enable( false );

    m_model->GetParent()->PopupMenu( &menu, m_model->GetPosition()
                                                + wxPoint( 0, m_model->GetSize().y ) );
}


void AI_CHAT_PANEL::onKeyDown( wxKeyEvent& aEvent )
{
    int key = aEvent.GetKeyCode();

    if( ( key == WXK_RETURN || key == WXK_NUMPAD_ENTER ) && !aEvent.ShiftDown() )
    {
        Send();
        return;
    }

    aEvent.Skip();
}

} // namespace AI_DOCK
