/*
 * KiCad AI - paneles nativos de IA para KiCad
 * Copyright (C) 2026 Niko Vanetti y colaboradores
 * SPDX-License-Identifier: GPL-3.0-or-later
 */

#include "ai_update_note.h"

#include "ai_dock_theme.h"
#include "ai_dock_widgets.h"

#include <paths.h>

#include <wx/dcbuffer.h>
#include <wx/sizer.h>
#include <wx/stattext.h>
#include <wx/utils.h>
#include <wx/weakref.h>

#include <algorithm>
#include <memory>

using nlohmann::json;

namespace AI_DOCK
{

namespace
{

constexpr int TICK_MS = 1000;
const char*   PAGE = "https://github.com/Niko-Vanetti/kicad-ai-extension/releases/tag/v";

} // namespace


UPDATE_NOTE::UPDATE_NOTE( wxWindow* aParent, ASK aAsk, std::function<void()> aRestart ) :
        wxPanel( aParent, wxID_ANY, wxDefaultPosition, wxDefaultSize, wxBORDER_NONE | wxTAB_TRAVERSAL ),
        m_ask( std::move( aAsk ) ),
        m_restart( std::move( aRestart ) )
{
    const THEME& theme = THEME::Get();
    SetBackgroundColour( theme.Bg1() );

    m_title = MakeLabel( this, wxEmptyString, theme.Text(), theme.BoldFont() );
    m_text = MakeLabel( this, wxEmptyString, theme.Muted(), theme.SmallFont() );
    m_close = new FLAT_BUTTON( this, wxID_ANY, T( "×" ), FLAT_BUTTON::KIND::GHOST );
    m_close->SetSquare( FromDIP( 24 ) );
    m_close->SetToolTip( T( "Ahora no" ) );
    m_bar = new wxPanel( this, wxID_ANY, wxDefaultPosition, wxSize( -1, FromDIP( 4 ) ), wxBORDER_NONE );
    m_bar->SetMinSize( wxSize( -1, FromDIP( 4 ) ) );
    m_bar->SetBackgroundStyle( wxBG_STYLE_PAINT );
    m_go = new FLAT_BUTTON( this, wxID_ANY, T( "Actualizar" ), FLAT_BUTTON::KIND::PRIMARY );
    m_news = new FLAT_BUTTON( this, wxID_ANY, T( "Novedades" ), FLAT_BUTTON::KIND::GHOST );

    wxBoxSizer* head = new wxBoxSizer( wxHORIZONTAL );
    head->Add( m_title, 1, wxALIGN_CENTER_VERTICAL );
    head->Add( m_close, 0, wxALIGN_CENTER_VERTICAL );
    wxBoxSizer* buttons = new wxBoxSizer( wxHORIZONTAL );
    buttons->Add( m_go, 0, wxRIGHT, FromDIP( 4 ) );
    buttons->Add( m_news );

    wxBoxSizer* top = new wxBoxSizer( wxVERTICAL );
    top->Add( head, 0, wxEXPAND | wxLEFT | wxTOP | wxRIGHT, FromDIP( 8 ) );
    top->Add( m_text, 0, wxEXPAND | wxLEFT | wxRIGHT, FromDIP( 8 ) );
    top->Add( m_bar, 0, wxEXPAND | wxLEFT | wxRIGHT | wxTOP, FromDIP( 8 ) );
    top->Add( buttons, 0, wxALL, FromDIP( 8 ) );
    SetSizer( top );
    Hide();

    m_tick.SetOwner( this );
    Bind( wxEVT_TIMER, [this]( wxTimerEvent& ) { request( "state" ); }, m_tick.GetId() );
    Bind( wxEVT_SIZE,
          [this]( wxSizeEvent& e )
          {
              e.Skip();

              // Solo si cambia el ancho: el alto lo pone relayout() y volvería aquí sin fin.
              if( e.GetSize().x != m_wide )
                  CallAfter( [this]() { relayout(); } );
          } );
    m_bar->Bind( wxEVT_PAINT, &UPDATE_NOTE::onPaint, this );
    m_go->Bind( wxEVT_BUTTON, [this]( wxCommandEvent& ) { press(); } );
    m_news->Bind( wxEVT_BUTTON,
                  [this]( wxCommandEvent& ) { wxLaunchDefaultBrowser( T( PAGE ) + wxString::FromUTF8( m_version ) ); } );
    m_close->Bind( wxEVT_BUTTON,
                   [this]( wxCommandEvent& )
                   {
                       m_away = true;
                       Hide();
                       GetParent()->Layout();
                   } );
}


void UPDATE_NOTE::Look( bool aAsked )
{
    if( aAsked )
        m_away = false;

    if( m_state != "working" && m_state != "restarting" )
        request( "look", aAsked );
}


void UPDATE_NOTE::request( const char* aAction, bool aAsked )
{
    json order = { { "cmd", "update" },
                   { "action", aAction },
                   { "settings", std::string( PATHS::GetUserSettingsPath().ToUTF8() ) } };

    if( aAsked )
        order["force"] = true;

    const wxWeakRef<UPDATE_NOTE> alive( this );
    m_ask( std::move( order ),
           [this, alive, aAsked]( const json& aEvent )
           {
               if( alive )
                   show( aEvent, aAsked );
           } );
}


void UPDATE_NOTE::press()
{
    if( m_state == "working" )
        request( "cancel" );
    else if( m_state == "ready" )
        request( "restart" );
    else if( m_state == "none" )
        Hide(), GetParent()->Layout();
    else if( m_state == "error" && m_blind )
        Look( true );       // lo que falló fue la consulta: aún no hay nada que descargar
    else
        request( "get" );
}


void UPDATE_NOTE::show( const json& aEvent, bool aAsked )
{
    auto text = [&]( const char* aKey )
    {
        auto it = aEvent.find( aKey );
        return it != aEvent.end() && it->is_string() ? it->get<std::string>() : std::string();
    };
    auto number = [&]( const char* aKey )
    {
        auto it = aEvent.find( aKey );
        return it != aEvent.end() && it->is_number() ? it->get<int>() : 0;
    };

    // Si el motor no pudo contestar (tipo «error»), solo importa a quien lo pidió o ya la descargaba.
    const bool        broken = text( "type" ) == "error";
    const std::string state = broken ? "error" : text( "state" );

    if( ( state == "none" || broken ) && !aAsked && m_state != "working" )
        return;

    m_state = state;
    m_blind = text( "version" ).empty();

    if( std::string version = text( "version" ); !version.empty() )
        m_version = version;

    m_percent = std::clamp( number( "percent" ), 0, 100 );
    const wxString name = T( "KiCad AI " ) + wxString::FromUTF8( m_version );
    wxString       title, words, button;

    if( state == "new" )
    {
        title = name + T( " disponible" );
        words = wxString::Format( T( "Tienes la %s. Son %d MB y puedes seguir trabajando mientras se descarga." ),
                                  wxString::FromUTF8( text( "current" ) ), number( "mb" ) );
        button = T( "Actualizar" );
    }
    else if( state == "working" )
    {
        title = wxString::Format( wxS( "%s · %d %%" ), wxString::FromUTF8( text( "text" ) ), m_percent );
        words = name + T( ". Puedes seguir trabajando." );
        button = T( "Cancelar" );
    }
    else if( state == "ready" )
    {
        title = name + T( " lista" );
        words = T( "KiCad se cierra, cambia la versión y se vuelve a abrir. Tus proyectos y ajustes no se tocan." );
        button = T( "Reiniciar y actualizar" );
    }
    else if( state == "restarting" )
    {
        title = T( "Se actualiza al cerrar KiCad" );
        words = T( "Cuando se cierren todas sus ventanas se cambia la versión y se vuelve a abrir." );
    }
    else if( state == "none" )
    {
        title = T( "KiCad AI está al día" );
        words = text( "current" ).empty() ? T( "Esta copia no es una versión publicada." )
                                          : T( "Tienes la última versión, la " ) + wxString::FromUTF8( text( "current" ) ) + wxS( "." );
        button = T( "Aceptar" );
    }
    else
    {
        title = T( "No se pudo actualizar" );
        words = wxString::FromUTF8( text( "text" ) );
        button = T( "Reintentar" );
    }

    m_title->SetLabel( title );
    m_words = words;
    m_go->SetLabel( button );
    m_go->Show( !button.empty() );
    m_news->Show( ( state == "new" || state == "ready" ) && !m_version.empty() );
    m_close->Show( state != "working" && state != "restarting" );
    m_bar->Show( state == "working" );

    if( state == "working" && !m_tick.IsRunning() )
        m_tick.Start( TICK_MS );
    else if( state != "working" )
        m_tick.Stop();

    if( m_away && ( state == "new" || state == "ready" ) )
        return;

    Show();
    GetParent()->Layout();      // oculta no tenía ancho, y sin él no se puede repartir el texto
    m_bar->Refresh();
    relayout();

    if( state == "restarting" )
        CallAfter( m_restart );
}


void UPDATE_NOTE::relayout()
{
    const int wide = GetClientSize().x - FromDIP( 16 );

    if( !IsShown() || wide < FromDIP( 60 ) )
        return;

    m_wide = GetSize().x;
    SetWrappedLabel( m_text, m_words, wide );
    InvalidateBestSize();
    SetMinSize( wxSize( -1, GetSizer()->CalcMin().y ) );
    Layout();
    GetParent()->Layout();
}


void UPDATE_NOTE::onPaint( wxPaintEvent& aEvent )
{
    wxAutoBufferedPaintDC dc( m_bar );
    const wxSize          size = m_bar->GetClientSize();
    dc.SetPen( *wxTRANSPARENT_PEN );
    dc.SetBrush( THEME::Get().Bg3() );
    dc.DrawRectangle( wxPoint(), size );
    dc.SetBrush( THEME::Get().Accent() );
    dc.DrawRectangle( 0, 0, size.x * m_percent / 100, size.y );
}

} // namespace AI_DOCK
