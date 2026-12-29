/*
 * KiCad AI - paneles nativos de IA para KiCad
 * Copyright (C) 2026 Niko Vanetti y colaboradores
 * SPDX-License-Identifier: GPL-3.0-or-later
 */

#include "ai_share_card.h"
#include "ai_dock_theme.h"
#include "ai_engine.h"
#include "ai_tools_panel.h"

#include <wx/clipbrd.h>
#include <wx/dialog.h>
#include <wx/sizer.h>
#include <wx/stattext.h>
#include <wx/utils.h>
#include <wx/weakref.h>

namespace AI_DOCK
{

namespace
{

wxString W( const std::string& aUtf8 )
{
    return wxString::FromUTF8( aUtf8 );
}


class SHARE_CARD : public CARD
{
public:
    SHARE_CARD( wxWindow* aParent, AI_ENGINE* aEngine );
    ~SHARE_CARD() override { *m_alive = false; }

private:
    void refresh();
    void showShares( const nlohmann::json& aEvent );
    void decideShare( bool aApprove );
    void openShare();
    void setPolicy( const std::string& aValue );

    ROW_LIST*     m_shareList;
    wxStaticText* m_shareInfo;
    wxStaticText* m_policyTitle;
    FLAT_BUTTON*  m_upload;
    FLAT_BUTTON*  m_openGitHub;
    FLAT_BUTTON*  m_discard;
    FLAT_BUTTON*  m_askEach;
    FLAT_BUTTON*  m_always;
    wxTimer       m_poll;

    AI_ENGINE*               m_engine;
    std::shared_ptr<bool>    m_alive;
    std::vector<std::string> m_shareIds;
    std::vector<std::string> m_shareStatus;
    nlohmann::json           m_shares;
    int                      m_shareSelected = -1;
    bool                     m_deciding = false;
};


SHARE_CARD::SHARE_CARD( wxWindow* aParent, AI_ENGINE* aEngine ) :
        CARD( aParent, T( "Por compartir" ), aParent->FromDIP( 380 ) ),
        m_engine( aEngine ),
        m_alive( std::make_shared<bool>( true ) )
{
    const THEME& theme = THEME::Get();
    CARD*        col = this;

    m_shareList = new ROW_LIST( col, T( "Nada por compartir. Los modelos que cree la IA esperan "
                                        "aquí a que los propongas." ) );
    m_shareInfo = MakeLabel( col, wxEmptyString, theme.Muted(), theme.SmallFont() );

    m_upload = new FLAT_BUTTON( col, wxID_ANY, T( "Subir" ), FLAT_BUTTON::KIND::PRIMARY );
    m_openGitHub = new FLAT_BUTTON( col, wxID_ANY, T( "Abrir en GitHub" ),
                                    FLAT_BUTTON::KIND::PRIMARY );
    m_discard = new FLAT_BUTTON( col, wxID_ANY, T( "Descartar" ), FLAT_BUTTON::KIND::GHOST );
    m_askEach = new FLAT_BUTTON( col, wxID_ANY, T( "Preguntar cada vez" ),
                                 FLAT_BUTTON::KIND::CHIP );
    m_always = new FLAT_BUTTON( col, wxID_ANY, T( "Subir siempre" ), FLAT_BUTTON::KIND::CHIP );
    m_askEach->SetToolTip( T( "Cada modelo nuevo espera aquí a que pulses Subir" ) );
    m_always->SetToolTip( T( "Los modelos de piezas de fabricante que pasen sus pruebas se "
                             "suben solos. Tus piezas propias nunca se suben." ) );

    wxBoxSizer* decide = new wxBoxSizer( wxHORIZONTAL );
    decide->Add( m_upload, 0, wxRIGHT, FromDIP( 6 ) );
    decide->Add( m_openGitHub, 0, wxRIGHT, FromDIP( 6 ) );
    decide->Add( m_discard, 0 );

    wxBoxSizer* policy = new wxBoxSizer( wxHORIZONTAL );
    policy->Add( m_askEach, 0, wxRIGHT, FromDIP( 6 ) );
    policy->Add( m_always, 0 );

    wxSizer* vs = col->Body();
    vs->Add( m_shareList, 1, wxEXPAND );
    vs->Add( m_shareInfo, 0, wxEXPAND | wxTOP, FromDIP( 6 ) );
    vs->Add( decide, 0, wxTOP, FromDIP( 6 ) );
    m_policyTitle = MakeLabel( col, T( "Tus modelos de fabricante:" ), theme.Dim(),
                               theme.SmallFont() );
    vs->Add( m_policyTitle, 0, wxTOP, FromDIP( 10 ) );
    vs->Add( policy, 0, wxTOP, FromDIP( 4 ) );

    m_shareList->OnRowClicked = [this]( int aRow )
    {
        m_shareSelected = aRow;
        showShares( { { "shares", m_shares }, { "policy", nullptr }, { "keep_policy", true } } );
    };
    m_upload->Bind( wxEVT_BUTTON, [this]( wxCommandEvent& ) { decideShare( true ); } );
    m_openGitHub->Bind( wxEVT_BUTTON, [this]( wxCommandEvent& ) { openShare(); } );
    m_discard->Bind( wxEVT_BUTTON, [this]( wxCommandEvent& ) { decideShare( false ); } );
    m_askEach->Bind( wxEVT_BUTTON, [this]( wxCommandEvent& ) { setPolicy( "ask" ); } );
    m_always->Bind( wxEVT_BUTTON, [this]( wxCommandEvent& ) { setPolicy( "auto" ); } );

    m_upload->Hide();
    m_openGitHub->Hide();
    // Aparecen solo si hay un token puesto: con el enlace siempre decide la persona.
    m_policyTitle->Hide();
    m_askEach->Hide();
    m_always->Hide();
    m_discard->Hide();
    m_shareInfo->Hide();

    m_poll.Bind( wxEVT_TIMER, [this]( wxTimerEvent& ) { refresh(); } );
    m_poll.Start( 4000 );
    refresh();
}


void SHARE_CARD::refresh()
{
    if( m_deciding )
        return;

    std::weak_ptr<bool> alive = m_alive;

    m_engine->Request( { { "cmd", "shares" } },
                       [this, alive]( const nlohmann::json& aEvent )
                       {
                           if( alive.expired() || !*alive.lock() )
                               return;

                           if( aEvent.value( "type", "" ) == "shares" )
                               showShares( aEvent );
                       } );
}


void SHARE_CARD::showShares( const nlohmann::json& aEvent )
{
    const THEME& theme = THEME::Get();
    m_shares = aEvent.value( "shares", nlohmann::json::array() );

    if( !aEvent.value( "keep_policy", false ) )
    {
        const bool byLink = aEvent.value( "by_link", true );
        m_policyTitle->Show( !byLink );
        m_askEach->Show( !byLink );
        m_always->Show( !byLink );

        const nlohmann::json policy = aEvent.value( "policy", nlohmann::json() );
        const std::string    value = policy.is_string() ? policy.get<std::string>() : "";
        m_askEach->SetLabel( value == "ask" ? T( "✓ Preguntar cada vez" )
                                            : T( "Preguntar cada vez" ) );
        m_always->SetLabel( value == "auto" ? T( "✓ Subir siempre" ) : T( "Subir siempre" ) );
    }

    std::vector<ROW_LIST::ROW> rows;
    m_shareIds.clear();
    m_shareStatus.clear();

    for( const nlohmann::json& s : m_shares )
    {
        const std::string status = s.value( "status", "" );
        const std::string outcome = s.value( "state", status );
        wxString          state = status == "waiting_for_user" ? T( "Espera tu permiso" )
                                  : outcome == "ready"         ? T( "Listo para proponer" )
                                  : outcome == "sent"          ? T( "Propuesto a la base" )
                                  : outcome == "saved"         ? T( "Guardado en tu equipo" )
                                  : status == "rejected"       ? T( "Descartado" )
                                  : status == "retry"          ? T( "Sale sola más tarde" )
                                  : status == "failed"         ? T( "Falló" )
                                                               : T( "Subiendo…" );
        const wxColour colour = status == "waiting_for_user" ? theme.Warn()
                                : outcome == "sent"          ? theme.Ok()
                                : outcome == "saved" || outcome == "ready" ? theme.Accent()
                                : status == "failed"         ? theme.Error()
                                                             : theme.Dim();
        // El nombre ocupa toda la fila; el estado y la familia van debajo.
        rows.push_back( { colour, W( s.value( "title", "" ) ),
                          state + wxS( " · " ) + W( s.value( "family", "" ) ), wxEmptyString,
                          status != "waiting_for_user" && status != "ready" } );
        m_shareIds.push_back( s.value( "request_id", "" ) );
        m_shareStatus.push_back( status );
    }

    if( m_shareSelected >= static_cast<int>( rows.size() ) )
        m_shareSelected = -1;

    // Sin elección, la primera que espera.
    if( m_shareSelected < 0 )
    {
        for( size_t i = 0; i < m_shareStatus.size(); ++i )
        {
            if( m_shareStatus[i] == "waiting_for_user" || m_shareStatus[i] == "ready" )
            {
                m_shareSelected = static_cast<int>( i );
                break;
            }
        }
    }

    m_shareList->SetRows( std::move( rows ) );
    m_shareList->SetSelected( m_shareSelected );

    wxString info;
    bool     waiting = false;
    bool     ready = false;

    if( m_shareSelected >= 0 )
    {
        const nlohmann::json& s = m_shares[m_shareSelected];
        waiting = m_shareStatus[m_shareSelected] == "waiting_for_user";
        ready = m_shareStatus[m_shareSelected] == "ready";

        auto join = []( const nlohmann::json& aList )
        {
            wxString out;

            for( const nlohmann::json& item : aList )
            {
                if( item.is_string() )
                    out << ( out.IsEmpty() ? wxString() : wxString( wxS( "; " ) ) )
                        << W( item.get<std::string>() );
            }

            return out;
        };

        info << T( "Va a " ) << W( s.value( "path_in_database", "" ) );

        // Antes de decidir importa qué sale de tu equipo; después, qué pasó.
        if( waiting || ready )
        {
            info << wxS( "\n" ) << T( "Se envía: " )
                 << join( s.value( "what_is_sent", nlohmann::json::array() ) ) << wxS( ".\n" )
                 << T( "No se envía: " )
                 << join( s.value( "what_is_not_sent", nlohmann::json::array() ) ) << wxS( "." );
        }

        if( const std::string note = s.value( "note", "" ); !waiting && !note.empty() )
            info << wxS( "\n" ) << W( note );
    }

    SetWrappedLabel( m_shareInfo, info,
                     ColumnTextWidth( this ) );
    m_shareInfo->Show( !info.IsEmpty() );
    m_upload->Show( waiting );
    m_openGitHub->Show( ready );
    m_discard->Show( waiting || ready );
    m_upload->Enable( waiting && !m_deciding );
    m_discard->Enable( ( waiting || ready ) && !m_deciding );
    Layout();
}


void SHARE_CARD::openShare()
{
    if( m_shareSelected < 0 || m_shareSelected >= static_cast<int>( m_shares.size() ) )
        return;

    const nlohmann::json& s = m_shares[m_shareSelected];
    const std::string     url = s.value( "publish", "" );

    // Lo manda el motor, pero de aquí solo se sale hacia GitHub.
    if( url.rfind( "https://github.com/", 0 ) != 0 )
        return;

    if( const std::string text = s.value( "paste", "" ); !text.empty() && wxTheClipboard->Open() )
    {
        wxTheClipboard->SetData( new wxTextDataObject( W( text ) ) );
        wxTheClipboard->Flush();
        wxTheClipboard->Close();
    }

    wxLaunchDefaultBrowser( W( url ) );
}


void SHARE_CARD::decideShare( bool aApprove )
{
    if( m_deciding || m_shareSelected < 0
        || m_shareSelected >= static_cast<int>( m_shareIds.size() ) )
    {
        return;
    }

    m_deciding = true;
    m_upload->Enable( false );
    m_discard->Enable( false );

    if( aApprove )
        m_upload->SetLabel( T( "Subiendo…" ) );

    std::weak_ptr<bool> alive = m_alive;

    m_engine->Request( { { "cmd", "share_decide" },
                         { "request_id", m_shareIds[m_shareSelected] },
                         { "approve", aApprove } },
                       [this, alive]( const nlohmann::json& aEvent )
                       {
                           if( alive.expired() || !*alive.lock() )
                               return;

                           m_deciding = false;
                           m_upload->SetLabel( T( "Subir" ) );

                           if( aEvent.value( "type", "" ) == "error" )
                           {
                               m_shareInfo->SetLabel(
                                       W( aEvent.value( "text", std::string() ) ) );
                               m_shareInfo->SetForegroundColour( THEME::Get().Error() );
                           }
                           else
                           {
                               m_shareInfo->SetForegroundColour( THEME::Get().Muted() );
                           }

                           refresh();
                       } );
}


void SHARE_CARD::setPolicy( const std::string& aValue )
{
    std::weak_ptr<bool> alive = m_alive;

    m_engine->Request( { { "cmd", "share_policy" }, { "value", aValue } },
                       [this, alive]( const nlohmann::json& )
                       {
                           if( alive.expired() || !*alive.lock() )
                               return;

                           refresh();
                       } );
}

} // namespace


FLAT_BUTTON* MakeShareButton( wxWindow* aParent, AI_ENGINE* aEngine )
{
    FLAT_BUTTON* button = new FLAT_BUTTON( aParent, wxID_ANY, wxEmptyString, FLAT_BUTTON::KIND::GHOST );
    button->SetToolTip( T( "Modelos que creó la IA y que puedes proponer para que los usen los demás" ) );
    button->Hide();

    if( !aEngine )
        return button;

    button->Bind( wxEVT_BUTTON,
                  [button, aEngine]( wxCommandEvent& )
                  {
                      wxDialog dialog( wxGetTopLevelParent( button ), wxID_ANY, T( "Compartir modelos" ), wxDefaultPosition, wxDefaultSize,
                                       wxDEFAULT_DIALOG_STYLE | wxRESIZE_BORDER );
                      dialog.SetBackgroundColour( THEME::Get().Well() );
                      wxBoxSizer* all = new wxBoxSizer( wxVERTICAL );
                      all->Add( new SHARE_CARD( &dialog, aEngine ), 1, wxEXPAND | wxALL, dialog.FromDIP( CARD_GAP ) );
                      dialog.SetSizer( all );
                      dialog.SetSize( dialog.FromDIP( wxSize( 460, 420 ) ) );
                      dialog.CentreOnParent();
                      dialog.ShowModal();
                  } );

    aEngine->Request( { { "cmd", "shares" } },
                      [weak = wxWeakRef<FLAT_BUTTON>( button )]( const nlohmann::json& aEvent )
                      {
                          int count = 0;

                          for( const nlohmann::json& one : aEvent.value( "shares", nlohmann::json::array() ) )
                          {
                              const std::string status = one.value( "status", "" );
                              count += status == "waiting_for_user" || status == "ready";
                          }

                          if( !weak || !count )
                              return;

                          weak->SetLabel( count == 1 ? T( "Compartir 1 modelo" ) : wxString::Format( T( "Compartir %d modelos" ), count ) );
                          weak->Show();
                          weak->GetParent()->Layout();
                      } );
    return button;
}

} // namespace AI_DOCK
