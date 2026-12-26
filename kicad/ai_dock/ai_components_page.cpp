/*
 * KiCad AI - paneles nativos de IA para KiCad
 * Copyright (C) 2026 Niko Vanetti y colaboradores
 * SPDX-License-Identifier: GPL-3.0-or-later
 */

#include "ai_components_page.h"
#include "ai_dock_theme.h"
#include "ai_dock_widgets.h"
#include "ai_engine.h"
#include "ai_tools_panel.h"

#include <map>

#include <eda_base_frame.h>
#include <project.h>

#include <wx/clipbrd.h>
#include <wx/filename.h>
#include <wx/sizer.h>
#include <wx/stattext.h>
#include <wx/textctrl.h>
#include <wx/wrapsizer.h>
#include <wx/utils.h>

namespace AI_DOCK
{

namespace
{

std::map<wxString, PLACER_FACTORY>& Placers()
{
    static std::map<wxString, PLACER_FACTORY> placers;
    return placers;
}


wxString W( const std::string& aUtf8 )
{
    return wxString::FromUTF8( aUtf8 );
}


std::string U( const wxString& aText )
{
    return std::string( aText.ToUTF8() );
}


COMPONENT_HIT ParseHit( const nlohmann::json& aJson )
{
    COMPONENT_HIT h;
    h.libId = aJson.value( "lib_id", "" );
    h.lib = aJson.value( "lib", "" );
    h.name = aJson.value( "name", "" );
    h.value = aJson.value( "value", "" );
    h.description = aJson.value( "description", "" );
    h.footprint = aJson.value( "footprint", "" );
    h.fpFilters = aJson.value( "fp_filters", "" );
    h.datasheet = aJson.value( "datasheet", "" );
    h.source = aJson.value( "source", "" );
    h.sim = aJson.value( "sim", "" );
    return h;
}


/// Título de sección y, debajo, lo que se le pase; ocupa todo el alto.
CARD* MakeSection( wxWindow* aParent, const wxString& aTitle, int aMinWidth )
{
    return new CARD( aParent, aTitle, aMinWidth );
}


wxColour Colour( const COLOR_RGB& aRgb )
{
    return ToWx( aRgb );
}

} // namespace


bool RegisterPlacer( const wxString& aEditor, PLACER_FACTORY aFactory )
{
    Placers()[aEditor] = std::move( aFactory );
    return true;
}


COMPONENTS_PAGE::COMPONENTS_PAGE( wxWindow* aParent ) :
        wxPanel( aParent, wxID_ANY, wxDefaultPosition, wxDefaultSize,
                 wxBORDER_NONE | wxTAB_TRAVERSAL ),
        m_alive( std::make_shared<bool>( true ) )
{
    SetBackgroundColour( THEME::Get().Well() );

    wxWindow* search = buildSearchColumn();
    m_detailCol = buildDetailColumn();
    m_shareCol = buildShareColumn();

    const int   gap = FromDIP( CARD_GAP );
    wxBoxSizer* hs = new wxBoxSizer( wxHORIZONTAL );
    hs->Add( search, 4, wxEXPAND | wxRIGHT, gap );
    hs->Add( m_detailCol, 5, wxEXPAND | wxRIGHT, gap );
    hs->Add( m_shareCol, 3, wxEXPAND );

    wxBoxSizer* vs = new wxBoxSizer( wxVERTICAL );
    vs->Add( hs, 1, wxEXPAND | wxALL, gap );
    SetSizer( vs );

    m_typing.SetOwner( this );
    m_sharePoll.SetOwner( this );
    Bind( wxEVT_TIMER, [this]( wxTimerEvent& ) { runSearch(); }, m_typing.GetId() );
    Bind( wxEVT_TIMER, [this]( wxTimerEvent& ) { refreshShares(); }, m_sharePoll.GetId() );

    // Si el panel es estrecho se oculta primero la cola de subidas.
    Bind( wxEVT_SIZE,
          [this, search]( wxSizeEvent& aEvent )
          {
              aEvent.Skip();
              const int gap = FromDIP( CARD_GAP );
              const int required = search->GetMinSize().x + gap + m_detailCol->GetMinSize().x
                                   + gap + m_shareCol->GetMinSize().x + 2 * gap;
              const bool showShares =
                      CountItemsToHide( aEvent.GetSize().x, required,
                                        { m_shareCol->GetMinSize().x + gap } ) < 1;

              if( m_shareCol->IsShown() != showShares )
              {
                  m_shareCol->Show( showShares );
                  CallAfter( [this]() { Layout(); } );
              }

              CallAfter( [this]() { rewrapDescription(); } );
          } );

    clearDetail();
}


COMPONENTS_PAGE::~COMPONENTS_PAGE()
{
    *m_alive = false;
    m_typing.Stop();
    m_sharePoll.Stop();
}


wxWindow* COMPONENTS_PAGE::buildSearchColumn()
{
    const THEME& theme = THEME::Get();
    CARD*        col = MakeSection( this, T( "Buscar en tus bibliotecas" ), FromDIP( 240 ) );

    m_query = new TEXT_BOX( col, T( "Diodo TVS, regulador 3.3, ESP32-C6…" ), false );
    m_count = MakeLabel( col, wxEmptyString, theme.Dim(), theme.SmallFont() );
    m_hitList = new ROW_LIST( col, T( "Escribe qué pieza buscas. Busca en las bibliotecas "
                                      "oficiales de KiCad, en las de tus extensiones, en las "
                                      "tuyas y en las del proyecto. Acepta palabras en español." ) );

    wxSizer* vs = col->Body();
    vs->Add( m_query, 0, wxEXPAND );
    vs->Add( m_count, 0, wxTOP | wxBOTTOM, FromDIP( 6 ) );
    vs->Add( m_hitList, 1, wxEXPAND );

    wxTextCtrl* text = m_query->GetTextCtrl();
    text->Bind( wxEVT_TEXT,
                [this]( wxCommandEvent& aEvent )
                {
                    aEvent.Skip();
                    m_typing.StartOnce( 250 );
                } );
    text->Bind( wxEVT_TEXT_ENTER,
                [this]( wxCommandEvent& )
                {
                    m_typing.Stop();
                    runSearch();
                } );

    m_hitList->OnRowClicked = [this]( int aRow ) { selectHit( aRow ); };
    return col;
}


wxWindow* COMPONENTS_PAGE::buildDetailColumn()
{
    const THEME& theme = THEME::Get();
    CARD*        col = MakeSection( this, T( "Pieza" ), FromDIP( 280 ) );

    m_title = MakeLabel( col, wxEmptyString, theme.Text(), theme.BoldFont().Scaled( 1.15f ) );
    m_libLine = MakeLabel( col, wxEmptyString, theme.Muted(), theme.SmallFont() );
    m_desc = MakeLabel( col, wxEmptyString, theme.Text(), theme.Font() );
    m_facts = new ROW_LIST( col, wxEmptyString );

    m_place = new FLAT_BUTTON( col, wxID_ANY, T( "Colocar" ), FLAT_BUTTON::KIND::PRIMARY );
    m_ask = new FLAT_BUTTON( col, wxID_ANY, T( "Preguntar a la IA" ),
                             FLAT_BUTTON::KIND::SECONDARY, ICON::SPARKLE );
    m_datasheet = new FLAT_BUTTON( col, wxID_ANY, T( "Datasheet" ), FLAT_BUTTON::KIND::GHOST );

    // Si no caben en una fila, los botones bajan a la siguiente.
    wxWrapSizer* buttons = new wxWrapSizer( wxHORIZONTAL );
    buttons->Add( m_place, 0, wxRIGHT | wxTOP, FromDIP( 6 ) );
    buttons->Add( m_ask, 0, wxRIGHT | wxTOP, FromDIP( 6 ) );
    buttons->Add( m_datasheet, 0, wxTOP, FromDIP( 6 ) );

    wxSizer* vs = col->Body();
    vs->Add( m_title, 0, wxEXPAND );
    vs->Add( m_libLine, 0, wxEXPAND | wxTOP, FromDIP( 2 ) );
    vs->Add( m_desc, 0, wxEXPAND | wxTOP, FromDIP( 8 ) );
    vs->Add( m_facts, 1, wxEXPAND | wxTOP, FromDIP( 8 ) );
    vs->Add( buttons, 0, wxEXPAND );

    m_place->Bind( wxEVT_BUTTON, [this]( wxCommandEvent& ) { place(); } );
    m_ask->Bind( wxEVT_BUTTON, [this]( wxCommandEvent& ) { ask(); } );
    m_datasheet->Bind( wxEVT_BUTTON, [this]( wxCommandEvent& ) { openDatasheet(); } );
    return col;
}


wxWindow* COMPONENTS_PAGE::buildShareColumn()
{
    const THEME& theme = THEME::Get();
    CARD*        col = MakeSection( this, T( "Por compartir" ), FromDIP( 220 ) );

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
    return col;
}


void COMPONENTS_PAGE::AttachEngine( AI_ENGINE* aEngine, EDA_BASE_FRAME* aFrame,
                                    const wxString& aEditor )
{
    m_engine = aEngine;
    m_frame = aFrame;

    if( auto it = Placers().find( aEditor ); it != Placers().end() && aFrame )
        m_placer = it->second( aFrame );

    clearDetail();
}


void COMPONENTS_PAGE::SetActive( bool aActive )
{
    m_active = aActive;

    if( !aActive )
    {
        m_sharePoll.Stop();
        return;
    }

    if( !m_loadedCatalog )
    {
        m_loadedCatalog = true;
        runSearch();   // con la caja vacía solo lee el catálogo y cuenta las piezas
    }

    refreshShares();
    m_sharePoll.Start( 4000 );
}


wxString COMPONENTS_PAGE::projectDir() const
{
    if( !m_frame )
        return wxEmptyString;

    wxFileName project( m_frame->Prj().GetProjectFullName() );
    return project.IsOk() && !project.GetName().IsEmpty() ? project.GetPath() : wxString();
}


void COMPONENTS_PAGE::Search( const wxString& aQuery )
{
    m_query->GetTextCtrl()->ChangeValue( aQuery );
    m_typing.Stop();
    runSearch();
}


void COMPONENTS_PAGE::runSearch()
{
    if( !m_engine )
    {
        m_hitList->SetEmptyText( T( "La búsqueda no está disponible en este editor." ) );
        return;
    }

    const wxString query = m_query->GetValue().Strip( wxString::both );
    const long long seq = ++m_searchSeq;

    if( m_count->GetLabel().IsEmpty() )
        m_count->SetLabel( T( "Leyendo tus bibliotecas…" ) );

    nlohmann::json request = { { "cmd", "components" }, { "query", U( query ) } };

    if( wxString dir = projectDir(); !dir.IsEmpty() )
        request["project_dir"] = U( dir );

    std::weak_ptr<bool> alive = m_alive;

    m_engine->Request( request,
                       [this, alive, seq, query]( const nlohmann::json& aEvent )
                       {
                           if( alive.expired() || !*alive.lock() || seq != m_searchSeq )
                               return;   // ya se escribió otra cosa

                           if( aEvent.value( "type", "" ) != "components" )
                           {
                               m_hits.clear();
                               showHits();
                               m_count->SetLabel( wxEmptyString );
                               m_hitList->SetEmptyText(
                                       W( aEvent.value( "text", std::string(
                                                  "No pude buscar en las bibliotecas." ) ) ) );
                               return;
                           }

                           m_hits.clear();

                           for( const nlohmann::json& h : aEvent.value( "hits", nlohmann::json::array() ) )
                               m_hits.push_back( ParseHit( h ) );

                           const long long symbols = aEvent.value( "symbols", 0LL );
                           const long long libs = aEvent.value( "libraries", 0LL );
                           wxString count = W( GroupThousands( symbols ) ) + T( " piezas en " )
                                            + W( GroupThousands( libs ) ) + T( " bibliotecas" );

                           if( !query.IsEmpty() )
                           {
                               const long long total = aEvent.value( "total", 0LL );
                               wxString        found;

                               if( m_hits.empty() )
                                   found = T( "Ninguna coincide" );
                               else if( total > static_cast<long long>( m_hits.size() ) )
                                   found = wxString::Format( T( "Las %d mejores de %s" ),
                                                             (int) m_hits.size(),
                                                             W( GroupThousands( total ) ) );
                               else
                                   found = wxString::Format( T( "%d resultados" ),
                                                             (int) m_hits.size() );

                               count = found + wxS( " · " ) + W( GroupThousands( symbols ) )
                                       + T( " piezas" );
                           }

                           m_count->SetLabel( count );

                           if( query.IsEmpty() )
                           {
                               m_hitList->SetEmptyText(
                                       T( "Escribe qué pieza buscas. Busca en las bibliotecas "
                                          "oficiales de KiCad, en las de tus extensiones, en las "
                                          "tuyas y en las del proyecto. Acepta palabras en "
                                          "español." ) );
                           }
                           else
                           {
                               m_hitList->SetEmptyText(
                                       T( "No encontré esa pieza en tus bibliotecas. Prueba con "
                                          "otras palabras, o pide a la IA que la busque por su "
                                          "función." ) );
                           }

                           showHits();
                       } );
}


void COMPONENTS_PAGE::showHits()
{
    std::vector<ROW_LIST::ROW> rows;
    rows.reserve( m_hits.size() );

    for( const COMPONENT_HIT& h : m_hits )
    {
        wxString detail = W( h.description );

        if( detail.IsEmpty() )
            detail = W( h.footprint );

        rows.push_back( { Colour( SourceColour( h.source ) ), W( h.name ), detail, W( h.lib ),
                          false } );
    }

    m_hitList->SetRows( std::move( rows ) );
    m_hitList->ScrollToTop();
    m_selected = -1;

    // La ficha se queda con la pieza que ya tenía si sigue en la lista.
    for( size_t i = 0; i < m_hits.size(); ++i )
    {
        if( m_hasPart && m_hits[i].libId == m_part.libId )
        {
            m_selected = static_cast<int>( i );
            m_hitList->SetSelected( m_selected );
        }
    }
}


void COMPONENTS_PAGE::selectHit( int aIndex )
{
    if( aIndex < 0 || aIndex >= static_cast<int>( m_hits.size() ) || !m_engine )
        return;

    m_selected = aIndex;
    m_hitList->SetSelected( aIndex );
    m_part = m_hits[aIndex];
    m_hasPart = true;

    // La ficha sale enseguida con lo que ya se sabe; los modelos y la base
    // comunitaria llegan después.
    nlohmann::json basic = { { "lib_id", m_part.libId }, { "lib", m_part.lib },
                             { "name", m_part.name }, { "value", m_part.value },
                             { "description", m_part.description },
                             { "footprint", m_part.footprint },
                             { "datasheet", m_part.datasheet },
                             { "source", m_part.source }, { "sim", m_part.sim },
                             { "loading", true } };
    showDetail( basic );

    nlohmann::json request = { { "cmd", "component" }, { "lib_id", m_part.libId } };

    if( wxString dir = projectDir(); !dir.IsEmpty() )
        request["project_dir"] = U( dir );

    const long long     seq = ++m_detailSeq;
    std::weak_ptr<bool> alive = m_alive;

    m_engine->Request( request,
                       [this, alive, seq]( const nlohmann::json& aEvent )
                       {
                           if( alive.expired() || !*alive.lock() || seq != m_detailSeq )
                               return;

                           if( aEvent.value( "type", "" ) == "component" )
                               showDetail( aEvent );
                       } );
}


void COMPONENTS_PAGE::clearDetail()
{
    m_hasPart = false;
    m_title->SetLabel( T( "Elige una pieza de la lista" ) );
    m_libLine->SetLabel( wxEmptyString );
    m_descText = T( "Aquí ves su huella, su datasheet y si ya se puede simular. Desde aquí la "
                    "colocas en el esquema o le preguntas a la IA por ella." );
    m_desc->SetForegroundColour( THEME::Get().Muted() );
    m_facts->SetRows( {} );
    m_place->Enable( false );
    m_ask->Enable( false );
    m_datasheet->Enable( false );
    rewrapDescription();
}


void COMPONENTS_PAGE::showDetail( const nlohmann::json& aDetail )
{
    const THEME&  theme = THEME::Get();
    COMPONENT_HIT h = ParseHit( aDetail );

    m_title->SetLabel( W( h.name ) );
    m_libLine->SetLabel( W( h.lib ) + wxS( " · " ) + W( SourceName( h.source ) ) );
    m_descText = h.description.empty() ? T( "Su biblioteca no trae descripción." )
                                       : W( h.description );
    m_desc->SetForegroundColour( h.description.empty() ? theme.Muted() : theme.Text() );

    std::vector<ROW_LIST::ROW> facts;
    const wxColour             none;

    facts.push_back( { none, T( "Huella" ), W( FootprintSummary( h.footprint, h.fpFilters ) ),
                       wxEmptyString, h.footprint.empty() } );

    const wxColour simColour = h.sim == "simbolo" ? theme.Ok()
                               : h.sim == "ia"    ? theme.Accent()
                                                  : theme.Dim();
    facts.push_back( { simColour, T( "Simulación" ), W( SimStatusText( h.sim ) ), wxEmptyString,
                       false } );

    if( aDetail.value( "loading", false ) )
    {
        facts.push_back( { none, T( "Base comunitaria" ), T( "Consultando…" ), wxEmptyString,
                           true } );
    }
    else
    {
        wxString models;

        for( const nlohmann::json& m : aDetail.value( "ai_models", nlohmann::json::array() ) )
        {
            if( !models.IsEmpty() )
                models << wxS( "\n" );

            models << W( m.value( "manufacturer", "" ) ) << wxS( " " )
                   << W( m.value( "mpn", "" ) ) << wxS( " · " ) << W( m.value( "family", "" ) )
                   << ( m.value( "validated", false ) ? T( " · comprobado" ) : wxString() );
        }

        if( !models.IsEmpty() )
            facts.push_back( { none, T( "Modelos creados por la IA" ), models, wxEmptyString,
                               false } );

        wxString community;

        for( const nlohmann::json& m : aDetail.value( "community", nlohmann::json::array() ) )
        {
            if( !community.IsEmpty() )
                community << wxS( "\n" );

            community << W( m.value( "manufacturer", "" ) ) << wxS( " " )
                      << W( m.value( "mpn", "" ) ) << wxS( " · versión " )
                      << W( std::to_string( m.value( "version", 1 ) ) );
        }

        const std::string error = aDetail.value( "community_error", "" );

        if( community.IsEmpty() )
            community = error.empty() ? T( "Nadie ha subido un modelo de esta pieza todavía" )
                                      : W( error );

        facts.push_back( { none, T( "Base comunitaria" ), community, wxEmptyString,
                           !error.empty() } );
    }

    m_facts->SetRows( std::move( facts ) );

    m_place->Enable( static_cast<bool>( m_placer ) );
    m_place->SetToolTip( m_placer ? T( "La pieza queda en el cursor para que la pongas donde "
                                       "quieras" )
                                  : T( "Abre el esquemático para colocar la pieza" ) );
    m_ask->Enable( static_cast<bool>( OnAskAssistant ) );
    m_datasheet->Enable( IsWebLink( h.datasheet ) );
    m_datasheet->SetToolTip( IsWebLink( h.datasheet ) ? W( h.datasheet )
                                                      : T( "El símbolo no trae enlace al "
                                                           "datasheet" ) );
    rewrapDescription();
}


void COMPONENTS_PAGE::rewrapDescription()
{
    const int width = ColumnTextWidth( m_detailCol );
    SetWrappedLabel( m_desc, m_descText, width );
    m_detailCol->Layout();
}


void COMPONENTS_PAGE::place()
{
    if( !m_hasPart || !m_placer )
        return;

    wxString error;

    if( !m_placer( W( m_part.libId ), error ) )
    {
        m_libLine->SetLabel( error );
        m_libLine->SetForegroundColour( THEME::Get().Error() );
        m_libLine->Refresh();
        return;
    }

    m_libLine->SetForegroundColour( THEME::Get().Muted() );
}


void COMPONENTS_PAGE::ask()
{
    if( m_hasPart && OnAskAssistant )
        OnAskAssistant( W( AskAboutPart( m_part ) ) );
}


void COMPONENTS_PAGE::openDatasheet()
{
    if( m_hasPart && IsWebLink( m_part.datasheet ) )
        wxLaunchDefaultBrowser( W( m_part.datasheet ) );
}


// ------------------------------------------------------------ por compartir

void COMPONENTS_PAGE::refreshShares()
{
    if( !m_engine || m_deciding )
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


void COMPONENTS_PAGE::showShares( const nlohmann::json& aEvent )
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
                     ColumnTextWidth( m_shareCol ) );
    m_shareInfo->Show( !info.IsEmpty() );
    m_upload->Show( waiting );
    m_openGitHub->Show( ready );
    m_discard->Show( waiting || ready );
    m_upload->Enable( waiting && !m_deciding );
    m_discard->Enable( ( waiting || ready ) && !m_deciding );
    m_shareCol->Layout();
}


void COMPONENTS_PAGE::openShare()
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


void COMPONENTS_PAGE::decideShare( bool aApprove )
{
    if( !m_engine || m_deciding || m_shareSelected < 0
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

                           refreshShares();
                       } );
}


void COMPONENTS_PAGE::setPolicy( const std::string& aValue )
{
    if( !m_engine )
        return;

    std::weak_ptr<bool> alive = m_alive;

    m_engine->Request( { { "cmd", "share_policy" }, { "value", aValue } },
                       [this, alive]( const nlohmann::json& )
                       {
                           if( alive.expired() || !*alive.lock() )
                               return;

                           refreshShares();
                       } );
}

} // namespace AI_DOCK
