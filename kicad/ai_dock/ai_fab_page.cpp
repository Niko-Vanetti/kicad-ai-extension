/*
 * KiCad AI - paneles nativos de IA para KiCad
 * Copyright (C) 2026 Niko Vanetti y colaboradores
 * SPDX-License-Identifier: GPL-3.0-or-later
 */

#include "ai_fab_page.h"
#include "ai_chat_panel.h"
#include "ai_choice_menu.h"
#include "ai_dock_logic.h"
#include "ai_dock_theme.h"
#include "ai_dock_widgets.h"
#include "ai_engine.h"
#include "ai_tools_panel.h"

#include <algorithm>
#include <utility>

#include <bitmaps.h>
#include <kiway.h>
#include <kiway_player.h>

#include <wx/dirdlg.h>
#include <wx/filename.h>
#include <wx/frame.h>
#include <wx/menu.h>
#include <wx/sizer.h>
#include <wx/stattext.h>
#include <wx/utils.h>
#include <wx/wrapsizer.h>

namespace AI_DOCK
{

namespace
{

wxString W( const std::string& aUtf8 )
{
    return wxString::FromUTF8( aUtf8 );
}


std::string U( const wxString& aText )
{
    return std::string( aText.ToUTF8() );
}


std::string Str( const nlohmann::json& aJson, const char* aKey )
{
    auto it = aJson.find( aKey );
    return it != aJson.end() && it->is_string() ? it->get<std::string>() : std::string();
}


std::vector<std::string> Strings( const nlohmann::json& aJson, const char* aKey )
{
    std::vector<std::string> out;
    auto                     it = aJson.find( aKey );

    if( it != aJson.end() && it->is_array() )
    {
        for( const nlohmann::json& item : *it )
        {
            if( item.is_string() )
                out.push_back( item.get<std::string>() );
        }
    }

    return out;
}


nlohmann::json Array( const nlohmann::json& aJson, const char* aKey )
{
    auto it = aJson.find( aKey );
    return it != aJson.end() && it->is_array() ? *it : nlohmann::json::array();
}


/// Número entero de un campo que puede faltar o venir como null.
long long Int( const nlohmann::json& aJson, const char* aKey, long long aDefault = 0 )
{
    auto it = aJson.find( aKey );
    return it != aJson.end() && it->is_number() ? it->get<long long>() : aDefault;
}


CARD* MakeColumn( wxWindow* aParent, const wxString& aTitle, int aMinWidth )
{
    return new CARD( aParent, aTitle, aMinWidth );
}


/// Las dos últimas carpetas de una ruta: «fabricacion/jlcpcb».
wxString ShortFolder( const wxString& aPath )
{
    wxFileName dir = wxFileName::DirName( aPath );
    const wxArrayString parts = dir.GetDirs();

    if( parts.size() >= 2 )
        return parts[parts.size() - 2] + wxS( "/" ) + parts.back();

    return aPath;
}


wxString Plural( long long aCount, const wxString& aOne, const wxString& aMany )
{
    return wxString::Format( wxS( "%s %s" ), W( GroupThousands( aCount ) ),
                             aCount == 1 ? aOne : aMany );
}

} // namespace


FAB_PAGE::FAB_PAGE( wxWindow* aParent ) :
        wxScrolledWindow( aParent, wxID_ANY, wxDefaultPosition, wxDefaultSize,
                          wxBORDER_NONE | wxTAB_TRAVERSAL ),
        m_engine( std::make_unique<AI_ENGINE>() ),
        m_alive( std::make_shared<bool>( true ) )
{
    m_rest.Bind( wxEVT_TIMER, [this]( wxTimerEvent& ) { m_engine->Stop(); } );
    SetBackgroundColour( THEME::Get().Well() );

    // Con el panel bajo, lo que no cabe se desplaza.
    SetScrollRate( 0, FromDIP( 12 ) );

    m_orderCol = buildOrderColumn();
    m_bomCol = buildBomColumn();
    m_lineCol = buildLineColumn();

    m_flow.Init( this, { { m_orderCol, 3 }, { m_bomCol, 4 }, { m_lineCol, 4 } } );

    // Los textos largos se vuelven a partir cuando cambia el ancho.
    Bind( wxEVT_SIZE,
          [this]( wxSizeEvent& aEvent )
          {
              aEvent.Skip();
              CallAfter(
                      [this]()
                      {
                          m_flow.Fit();
                          FitPageHeight( this );

                          for( auto& [label, text] : m_wrapped )
                              wrap( label, text.first, text.second );
                      } );
          } );

    showOverview( nlohmann::json::object() );
}


FAB_PAGE::~FAB_PAGE()
{
    *m_alive = false;
}


wxWindow* FAB_PAGE::buildOrderColumn()
{
    const THEME& theme = THEME::Get();
    CARD*        col = MakeColumn( this, T( "Pedido" ), FromDIP( 230 ) );

    m_fabName = MakeLabel( col, wxEmptyString, theme.Text(), theme.BoldFont().Scaled( 1.15f ) );
    m_boardLine = MakeLabel( col, wxEmptyString, theme.Muted(), theme.SmallFont() );
    m_options = new ROW_LIST( col, T( "Abre una placa guardada para elegir las opciones." ) );
    m_options->SetMinSize( FromDIP( wxSize( 120, 44 ) ) );
    m_warnings = MakeLabel( col, wxEmptyString, theme.Warn(), theme.SmallFont() );

    m_prepare = new FLAT_BUTTON( col, wxID_ANY, T( "Preparar archivos" ),
                                 FLAT_BUTTON::KIND::PRIMARY );
    m_folder = new FLAT_BUTTON( col, wxID_ANY, T( "Abrir carpeta" ), FLAT_BUTTON::KIND::GHOST );
    m_choose = new FLAT_BUTTON( col, wxID_ANY, T( "Guardar en…" ), FLAT_BUTTON::KIND::GHOST );
    m_fix = new FLAT_BUTTON( col, wxID_ANY, T( "Arreglar con la IA" ),
                             FLAT_BUTTON::KIND::SECONDARY );
    m_fix->Hide();
    m_prepare->SetToolTip( T( "Revisa la placa, comprueba el giro de cada pieza y deja los tres "
                              "archivos del pedido: gerbers, BOM y CPL" ) );

    m_result = MakeLabel( col, wxEmptyString, theme.Muted(), theme.SmallFont() );
    m_broken = MakeLabel( col, wxEmptyString, theme.Warn(), theme.SmallFont() );
    m_checked = MakeLabel( col, wxEmptyString, theme.Muted(), theme.SmallFont() );

    wxBoxSizer* buttons = new wxBoxSizer( wxHORIZONTAL );
    buttons->Add( m_choose, 0, wxRIGHT, FromDIP( 8 ) );
    buttons->Add( m_folder, 0 );

    wxSizer* vs = col->Body();
    vs->Add( m_fabName, 0, wxEXPAND );
    vs->Add( m_boardLine, 0, wxEXPAND | wxTOP, FromDIP( 2 ) );
    vs->Add( m_options, 1, wxEXPAND | wxTOP, FromDIP( 8 ) );
    vs->Add( m_warnings, 0, wxEXPAND | wxTOP, FromDIP( 4 ) );
    vs->Add( m_prepare, 0, wxTOP, FromDIP( 8 ) );
    vs->Add( buttons, 0, wxTOP, FromDIP( 6 ) );
    vs->Add( m_result, 0, wxEXPAND | wxTOP, FromDIP( 6 ) );
    vs->Add( m_broken, 0, wxEXPAND | wxTOP, FromDIP( 6 ) );
    vs->Add( m_fix, 0, wxTOP, FromDIP( 8 ) );
    vs->Add( m_checked, 0, wxEXPAND | wxTOP, FromDIP( 8 ) );

    // El menú se abre después del clic: abierto dentro del clic, GTK lo cierra al soltar.
    m_options->OnRowClicked = [this]( int aRow )
    {
        CallAfter( [this, aRow]() { onOptionClicked( aRow ); } );
    };
    m_prepare->Bind( wxEVT_BUTTON, [this]( wxCommandEvent& ) { prepare(); } );
    m_folder->Bind( wxEVT_BUTTON, [this]( wxCommandEvent& ) { openFolder(); } );
    m_choose->Bind( wxEVT_BUTTON, [this]( wxCommandEvent& ) { chooseFolder(); } );
    m_fix->Bind( wxEVT_BUTTON,
                 [this]( wxCommandEvent& )
                 {
                     if( OnAskAssistant )
                         OnAskAssistant( W( m_fixText ) );
                 } );
    return col;
}


wxWindow* FAB_PAGE::buildBomColumn()
{
    const THEME& theme = THEME::Get();
    CARD*        col = MakeColumn( this, T( "Lista de materiales" ), FromDIP( 260 ) );

    m_bomCount = MakeLabel( col, wxEmptyString, theme.Dim(), theme.SmallFont() );
    m_stockButton = new FLAT_BUTTON( col, wxID_ANY, T( "Revisar stock" ),
                                     FLAT_BUTTON::KIND::SECONDARY );
    m_stockButton->SetToolTip( T( "Consulta el stock y el precio de cada pieza. Solo se envían "
                                  "los números de LCSC." ) );
    m_bomList = new ROW_LIST( col, T( "La placa no tiene piezas para montar." ) );
    m_bomList->SetMinSize( FromDIP( wxSize( 120, 170 ) ) );

    wxSizer* vs = col->Body();
    vs->Add( m_bomCount, 0, wxEXPAND );
    vs->Add( m_stockButton, 0, wxTOP, FromDIP( 6 ) );
    vs->Add( m_bomList, 1, wxEXPAND | wxTOP, FromDIP( 8 ) );

    m_stockButton->Bind( wxEVT_BUTTON, [this]( wxCommandEvent& ) { checkStock(); } );
    m_bomList->OnRowClicked = [this]( int aRow ) { selectLine( aRow ); };
    return col;
}


wxWindow* FAB_PAGE::buildLineColumn()
{
    const THEME& theme = THEME::Get();
    CARD*        col = MakeColumn( this, T( "Pieza de la lista" ), FromDIP( 270 ) );

    m_lineTitle = MakeLabel( col, wxEmptyString, theme.Text(), theme.BoldFont().Scaled( 1.15f ) );
    m_lineSub = MakeLabel( col, wxEmptyString, theme.Muted(), theme.SmallFont() );
    m_lineFacts = new ROW_LIST( col, wxEmptyString );

    m_proposalText = MakeLabel( col, wxEmptyString, theme.Text(), theme.Font() );
    m_approve = new FLAT_BUTTON( col, wxID_ANY, T( "Aprobar" ), FLAT_BUTTON::KIND::PRIMARY );
    m_reject = new FLAT_BUTTON( col, wxID_ANY, T( "Rechazar" ), FLAT_BUTTON::KIND::GHOST );

    m_candidates = new ROW_LIST( col, wxEmptyString );
    m_findSubs = new FLAT_BUTTON( col, wxID_ANY, T( "Buscar sustituto" ),
                                  FLAT_BUTTON::KIND::SECONDARY );
    m_useSub = new FLAT_BUTTON( col, wxID_ANY, T( "Usar esta" ), FLAT_BUTTON::KIND::PRIMARY );
    m_askAi = new FLAT_BUTTON( col, wxID_ANY, T( "Pedir a la IA" ), FLAT_BUTTON::KIND::GHOST,
                               ICON::SPARKLE );
    m_revert = new FLAT_BUTTON( col, wxID_ANY, T( "Volver a la original" ),
                                FLAT_BUTTON::KIND::GHOST );
    m_askAi->SetToolTip( T( "La IA compara los datasheets y deja aquí su propuesta para que "
                            "la apruebes" ) );
    m_lineNote = MakeLabel( col, wxEmptyString, theme.Muted(), theme.SmallFont() );

    wxBoxSizer* decide = new wxBoxSizer( wxHORIZONTAL );
    decide->Add( m_approve, 0, wxRIGHT, FromDIP( 6 ) );
    decide->Add( m_reject, 0 );

    // Si no caben en una fila, los botones bajan a la siguiente.
    wxWrapSizer* buttons = new wxWrapSizer( wxHORIZONTAL, wxREMOVE_LEADING_SPACES );
    buttons->Add( m_findSubs, 0, wxRIGHT | wxBOTTOM, FromDIP( 6 ) );
    buttons->Add( m_useSub, 0, wxRIGHT | wxBOTTOM, FromDIP( 6 ) );
    buttons->Add( m_askAi, 0, wxRIGHT | wxBOTTOM, FromDIP( 6 ) );
    buttons->Add( m_revert, 0, wxBOTTOM, FromDIP( 6 ) );

    wxSizer* vs = col->Body();
    vs->Add( m_lineTitle, 0, wxEXPAND );
    vs->Add( m_lineSub, 0, wxEXPAND | wxTOP, FromDIP( 2 ) );
    vs->Add( m_lineFacts, 3, wxEXPAND | wxTOP, FromDIP( 8 ) );
    vs->Add( m_proposalText, 0, wxEXPAND | wxTOP, FromDIP( 6 ) );
    vs->Add( decide, 0, wxTOP, FromDIP( 6 ) );
    vs->Add( m_candidates, 2, wxEXPAND | wxTOP, FromDIP( 6 ) );
    vs->Add( buttons, 0, wxEXPAND | wxTOP, FromDIP( 8 ) );
    vs->Add( m_lineNote, 0, wxEXPAND );

    m_approve->Bind( wxEVT_BUTTON, [this]( wxCommandEvent& ) { decideProposal( true ); } );
    m_reject->Bind( wxEVT_BUTTON, [this]( wxCommandEvent& ) { decideProposal( false ); } );
    m_findSubs->Bind( wxEVT_BUTTON, [this]( wxCommandEvent& ) { findSubstitutes(); } );
    m_useSub->Bind( wxEVT_BUTTON, [this]( wxCommandEvent& ) { useSubstitute(); } );
    m_askAi->Bind( wxEVT_BUTTON, [this]( wxCommandEvent& ) { askAssistant(); } );
    m_revert->Bind( wxEVT_BUTTON, [this]( wxCommandEvent& ) { revertLine(); } );
    m_candidates->OnRowClicked = [this]( int aRow )
    {
        m_candidate = aRow;
        showLine();
    };
    return col;
}


void FAB_PAGE::Load( const wxString& aBoard )
{
    if( std::exchange( m_board, aBoard ) != aBoard )
    {
        m_stock = nlohmann::json();
        m_stockNote.clear();
        m_subs = nlohmann::json();
        m_subsFor.clear();
        m_lineKey.clear();
        m_line = m_candidate = -1;
        setNote( m_result, wxEmptyString, false );
    }

    send( "open" );
}


// ---------------------------------------------------------------- el motor

void FAB_PAGE::send( const std::string& aAction, nlohmann::json aArgs )
{
    aArgs["cmd"] = "fab";
    aArgs["action"] = aAction;
    aArgs["board_path"] = U( m_board );

    // Solo cuenta la vista general más reciente; las acciones siempre se muestran.
    const long long seq = aAction == "open" ? ++m_overviewSeq : 0;
    std::weak_ptr<bool> alive = m_alive;
    ++m_waiting;
    m_rest.Stop();

    m_engine->Request( aArgs,
                       [this, alive, aAction, seq]( const nlohmann::json& aEvent )
                       {
                           if( alive.expired() || !*alive.lock() )
                               return;

                           if( m_waiting = std::max( 0, m_waiting - 1 ); !m_waiting )
                               m_rest.StartOnce( 25000 );

                           if( seq && seq != m_overviewSeq )
                               return;

                           onReply( aAction, aEvent );
                       } );
}


void FAB_PAGE::onReply( const std::string& aAction, const nlohmann::json& aEvent )
{
    const bool error = Str( aEvent, "type" ) != "fab";
    const wxString text = W( Str( aEvent, "text" ) );

    if( aAction == "prepare" )
    {
        m_preparing = false;
        m_prepare->SetLabel( T( "Preparar archivos" ) );
        m_prepare->Enable( true );
        m_choose->Enable( true );
    }

    if( aAction == "stock" )
    {
        m_stockButton->SetLabel( T( "Revisar stock" ) );
        m_stockButton->Enable( true );
    }

    if( aAction == "substitutes" )
        m_findSubs->Enable( true );

    if( aAction == "decide" )
    {
        m_approve->Enable( true );
        m_reject->Enable( true );
    }

    if( error )
    {
        if( aAction == "open" )
        {
            m_overview = nlohmann::json::object();
            showOverview( { { "error", U( text ) } } );
        }
        else if( aAction == "prepare" || aAction == "folder" )
            setNote( m_result, text, true );
        else if( aAction == "option" )
            setNote( m_warnings, text, true );
        else if( aAction == "stock" )
            setNote( m_bomCount, text, true );
        else
            setNote( m_lineNote, text, true );

        showLine();
        return;
    }

    if( aAction == "stock" )
    {
        m_stock = nlohmann::json::object();

        for( const nlohmann::json& line : Array( aEvent, "lines" ) )
        {
            std::string key;

            for( const std::string& ref : Strings( line, "designators" ) )
                key += ( key.empty() ? "" : "," ) + ref;

            m_stock[key] = line;
        }

        // La hora basta: la fecha es la de hoy casi siempre.
        wxString when = W( Str( aEvent, "read_at" ) );

        if( when.Contains( wxS( " " ) ) )
            when = when.AfterLast( ' ' );

        wxString note = wxString::Format( T( "Stock de %s para %d placas, leído a las %s." ),
                                          W( Str( aEvent, "source" ) ),
                                          (int) Int( aEvent, "boards", m_boards ), when );

        if( Int( aEvent, "priced_lines" ) > 0 )
        {
            auto total = aEvent.find( "parts_total" );
            const double value = total != aEvent.end() && total->is_number() ? total->get<double>()
                                                                             : 0.0;
            note << wxS( " " ) << T( "Piezas: " ) << W( FormatUsd( value ) )
                 << T( " con margen de merma" );

            if( const long long unpriced = Int( aEvent, "unpriced_lines" ); unpriced > 0 )
                note << wxS( "; " )
                     << Plural( unpriced, T( "línea sin precio" ), T( "líneas sin precio" ) );

            note << wxS( "." );
        }

        m_stockNote = U( note );
        showBom();
        showLine();
        return;
    }

    if( aAction == "substitutes" )
    {
        m_subs = aEvent;
        m_subsFor = m_lineKey;
        m_candidate = -1;
        setNote( m_lineNote, wxEmptyString, false );
        showLine();
        return;
    }

    // Todas las demás respuestas traen la vista general completa.
    showOverview( aEvent );

    if( aAction == "prepare" )
        showPrepared( aEvent.value( "prepared", nlohmann::json::object() ) );

    if( aAction == "folder" )
        setNote( m_result, wxString::Format( T( "Los archivos se guardarán en %s." ),
                                             ShortFolder( W( Str( m_overview, "out_dir" ) ) ) ),
                 false );

    if( aAction == "option" )
    {
        if( const std::string saved = Str( aEvent, "saved_rules" ); !saved.empty() )
            setNote( m_result, T( "Guardé las reglas de DRC de la fábrica para esta placa." ),
                     false );
    }

    if( aAction == "use_substitute" || aAction == "decide" || aAction == "revert" )
    {
        // La pieza de la línea cambió: el stock y los candidatos anteriores ya no valen.
        m_subs = nlohmann::json();
        m_subsFor.clear();

        if( aEvent.contains( "changed" ) )
        {
            const nlohmann::json& c = aEvent["changed"];
            setNote( m_lineNote,
                     wxString::Format( T( "%s ahora usa %s. Revisa el stock otra vez." ),
                                       W( JoinDesignators( Strings( c, "refs" ) ) ),
                                       W( Str( c, "to" ) ) ),
                     false );
        }
        else if( aAction == "decide" )
            setNote( m_lineNote, T( "Listo. La lista de materiales ya lo refleja." ), false );
        else
            setNote( m_lineNote, T( "La línea vuelve a la pieza original." ), false );

        showLine();
    }
}


// ------------------------------------------------------------------- pedido

void FAB_PAGE::showOverview( const nlohmann::json& aEvent )
{
    const THEME& theme = THEME::Get();

    if( aEvent.contains( "bom" ) )
        m_overview = aEvent;

    const std::string error = Str( aEvent, "error" );

    if( !m_overview.contains( "bom" ) )
    {
        m_fabName->SetLabel( T( "Fabricación" ) );
        m_boardLine->SetLabel( error.empty() ? T( "Leyendo la placa…" ) : W( error ) );
        m_boardLine->SetForegroundColour( error.empty() ? theme.Muted() : theme.Warn() );
        m_options->SetRows( {} );
        m_options->SetEmptyText( T( "Aquí eliges el fabricante, el grosor, el color y la cantidad." ) );
        m_bomList->SetRows( {} );
        m_bomList->SetEmptyText( T( "Aquí sale cada pieza con su código y su stock." ) );
        m_bomCount->SetLabel( wxEmptyString );
        m_prepare->Enable( false );
        m_folder->Enable( false );
        m_choose->Enable( false );
        m_stockButton->Enable( false );
        wrap( m_warnings, wxEmptyString, m_orderCol );
        m_lineKey.clear();
        showLine();
        Layout();
        return;
    }

    m_boardLine->SetForegroundColour( theme.Muted() );
    m_prepare->Enable( !m_preparing );
    m_choose->Enable( !m_preparing );
    m_stockButton->Enable( true );
    m_bomList->SetEmptyText( T( "La placa no tiene piezas para montar." ) );
    showOrder();
    showBom();
    showLine();
    Layout();
}


void FAB_PAGE::showOrder()
{
    const nlohmann::json& board = m_overview["board"];
    const nlohmann::json& fab = m_overview["fab"];

    m_fabName->SetLabel( W( Str( fab, "name" ) ) );
    m_boardLine->SetLabel( W( Str( board, "name" ) ) + wxS( " · " )
                           + Plural( Int( board, "copper_layers" ), T( "capa" ), T( "capas" ) )
                           + wxS( " · " )
                           + Plural( Int( board, "footprints" ), T( "huella" ), T( "huellas" ) ) );

    std::vector<ROW_LIST::ROW> rows;
    const wxColour             none;

    if( Array( m_overview, "fabs" ).size() > 1 )
        rows.push_back( { none, T( "Fábrica" ), wxEmptyString, W( Str( fab, "name" ) ), false } );

    for( const nlohmann::json& opt : Array( m_overview, "options" ) )
        rows.push_back( { none, W( Str( opt, "label" ) ), wxEmptyString, W( Str( opt, "text" ) ),
                          false } );

    rows.push_back( { none, T( "Placas a pedir" ), wxEmptyString,
                      W( GroupThousands( m_boards ) ), false } );
    m_options->SetRows( std::move( rows ) );
    m_options->SetMinSize( wxSize( FromDIP( 120 ), m_options->ContentHeight() ) );

    wxString warnings;

    for( const std::string& w : Strings( m_overview, "warnings" ) )
        warnings << ( warnings.IsEmpty() ? wxString() : wxString( wxS( "\n" ) ) ) << W( w );

    if( !m_overview.value( "configured", false ) )
        warnings << ( warnings.IsEmpty() ? wxString() : wxString( wxS( "\n" ) ) )
                 << T( "Aún no hay reglas de la fábrica en esta placa: se guardan al cambiar "
                       "una opción o al preparar los archivos." );

    m_warnings->SetForegroundColour( THEME::Get().Warn() );
    wrap( m_warnings, warnings, m_orderCol );

    const wxString out = W( Str( m_overview, "out_dir" ) );
    m_folder->Enable( !out.IsEmpty() && wxFileName::DirExists( out ) );
    m_folder->SetToolTip( out );
    m_choose->SetToolTip( wxString::Format( T( "Ahora se guardan en %s" ), out ) );
}


void FAB_PAGE::onOptionClicked( int aRow )
{
    if( !m_overview.contains( "bom" ) || m_preparing )
        return;

    const nlohmann::json fabs = Array( m_overview, "fabs" );
    const nlohmann::json options = Array( m_overview, "options" );
    const int            first = fabs.size() > 1 ? 1 : 0;

    // Qué fila es: la fábrica, una opción o las placas a pedir.
    std::string          key;
    nlohmann::json       current;
    std::vector<std::pair<nlohmann::json, wxString>> choices;

    if( first && aRow == 0 )
    {
        key = "fab";
        current = m_overview["fab"].value( "id", "" );

        for( const nlohmann::json& f : fabs )
            choices.emplace_back( f.value( "id", "" ), W( Str( f, "name" ) ) );
    }
    else if( aRow - first < static_cast<int>( options.size() ) )
    {
        const nlohmann::json& opt = options[aRow - first];
        key = Str( opt, "key" );
        current = opt.value( "value", nlohmann::json() );

        for( const nlohmann::json& c : Array( opt, "choices" ) )
            choices.emplace_back( c.value( "value", nlohmann::json() ), W( Str( c, "label" ) ) );
    }
    else
    {
        key = "boards";
        current = m_boards;

        for( const nlohmann::json& n : Array( m_overview, "board_choices" ) )
            choices.emplace_back( n, wxString::Format( T( "%d placas" ),
                                                       (int) n.get<long long>() ) );
    }

    if( choices.empty() )
        return;

    m_options->SetSelected( aRow );

    std::vector<CHOICE> rows;
    int                 now = -1;

    for( const auto& [value, label] : choices )
    {
        if( value == current )
            now = static_cast<int>( rows.size() );

        rows.push_back( { label } );
    }

    const int picked = PickChoice( m_options, rows, now );
    m_options->SetSelected( -1 );

    if( picked < 0 )
        return;

    const nlohmann::json value = choices[picked].first;

    if( value == current )
        return;

    if( key == "boards" )
    {
        m_boards = static_cast<int>( value.get<long long>() );

        // El stock dependía de cuántas placas: hay que volver a revisarlo.
        if( !m_stock.empty() )
        {
            m_stock = nlohmann::json::object();
            m_stockNote = U( T( "Cambiaste las placas a pedir: revisa el stock otra vez." ) );
        }

        showOrder();
        showBom();
        showLine();
        return;
    }

    setNote( m_warnings, T( "Guardando…" ), false );
    send( "option", { { "key", key }, { "value", value } } );
}


/// Una copia de la placa si está abierta con cambios sin guardar: lo que se pide es lo que se ve. El motor la borra.
nlohmann::json FAB_PAGE::unsaved()
{
    EDA_BASE_FRAME* frame = nullptr;

    for( wxWindow* up = this; up && !frame; up = up->GetParent() )
        frame = dynamic_cast<EDA_BASE_FRAME*>( up );

    KIWAY_PLAYER* editor = frame && frame->HasKiway() ? frame->Kiway().Player( FRAME_PCB_EDITOR, false ) : nullptr;

    if( !editor || !editor->IsContentModified() )
        return nlohmann::json::object();

    wxString dir = wxFileName::CreateTempFileName( wxS( "kicad-ai-fab-" ) );

    if( dir.IsEmpty() || !wxRemoveFile( dir ) || !wxMkdir( dir ) )
        return nlohmann::json::object();

    nlohmann::json shot = AskEditor( editor, { { "op", "snapshot" }, { "editor", "pcbnew" }, { "dir", U( dir ) } } );

    if( shot.value( "ok", false ) )
        return shot;

    wxRmdir( dir );
    return nlohmann::json::object();
}


void FAB_PAGE::prepare()
{
    if( m_preparing || !m_overview.contains( "bom" ) )
        return;

    m_preparing = true;
    m_prepare->SetLabel( T( "Preparando…" ) );
    m_prepare->Enable( false );
    setNote( m_result, T( "Revisando la placa y comparando cada pieza con la biblioteca de la "
                          "fábrica. La primera vez tarda unos minutos." ), false );
    m_fix->Hide();
    wrap( m_broken, wxEmptyString, m_orderCol );
    wrap( m_checked, wxEmptyString, m_orderCol );
    m_choose->Enable( false );

    nlohmann::json args = { { "boards", m_boards } };

    if( const wxString cli = KicadCliPath(); !cli.IsEmpty() )
        args["kicad_cli"] = U( cli );

    if( nlohmann::json shot = unsaved(); !shot.empty() )
        args["shot"] = std::move( shot );

    send( "prepare", args );
}


void FAB_PAGE::showPrepared( const nlohmann::json& aPrepared )
{
    // Corto, porque comparte columna con las opciones; los avisos largos van en la
    // ayuda emergente.
    wxArrayString made;

    if( !Str( aPrepared, "gerbers_zip" ).empty() )
        made.Add( T( "gerbers" ) );

    if( !Str( aPrepared, "bom" ).empty() )
        made.Add( T( "BOM" ) );

    if( !Str( aPrepared, "cpl" ).empty() )
        made.Add( T( "CPL" ) );

    wxString list;

    for( size_t i = 0; i < made.size(); ++i )
        list << ( i == 0 ? wxString() : i + 1 == made.size() ? T( " y " ) : wxString( wxS( ", " ) ) )
             << made[i];

    const std::vector<std::string> fix = Strings( aPrepared, "fix" );
    const std::vector<std::string> look = Strings( aPrepared, "look" );
    wxString                       details;

    // En la columna caben unos pocos; el resto, en la ayuda emergente.
    auto add = [&]( wxString& text, const std::vector<std::string>& aLines, const wxString& aTitle,
                    size_t aRoom )
    {
        if( aLines.empty() )
            return;

        if( aRoom )
            text << ( text.IsEmpty() ? wxString() : wxString( wxS( "\n\n" ) ) ) << aTitle;

        details << ( details.IsEmpty() ? wxString() : wxString( wxS( "\n\n" ) ) ) << aTitle;

        for( size_t i = 0; i < aLines.size(); ++i )
        {
            const wxString line = wxS( "\n• " ) + W( aLines[i] );
            details << line;

            if( i < aRoom )
                text << line;
        }

        if( aRoom && aLines.size() > aRoom )
            text << wxS( "\n" ) << wxString::Format( T( "y %d más: pasa el ratón por aquí." ),
                                                     (int) ( aLines.size() - aRoom ) );
    };

    wxString text, broken, checked;
    text << ( fix.empty() ? T( "Listo para pedir." ) : T( "Todavía no lo pidas." ) ) << wxS( "\n" )
         << wxString::Format( T( "Archivos en %s: %s." ),
                              ShortFolder( W( Str( aPrepared, "out_dir" ) ) ), list );
    add( broken, fix, T( "Por arreglar" ), 5 );
    add( checked, look, T( "Conviene mirar" ), 4 );
    add( checked, Strings( aPrepared, "good" ), T( "Comprobado" ), 4 );
    add( checked, Strings( aPrepared, "warnings" ), T( "Avisos" ), 0 );

    if( const std::string err = Str( aPrepared, "stock_error" ); !err.empty() )
        details << wxS( "\n\n" ) << T( "Stock: " ) << W( err );

    if( const size_t pending = Array( aPrepared, "pending_proposals" ).size(); pending > 0 )
        checked << wxS( "\n\n" )
             << Plural( (long long) pending, T( "cambio de pieza espera" ),
                        T( "cambios de pieza esperan" ) )
             << T( " tu aprobación." );

    checked << wxS( "\n\n" ) << T( "No subí nada ni hice pedidos." );
    m_fixText = Str( aPrepared, "ask" );
    m_fix->Show( !m_fixText.empty() && OnAskAssistant );
    setNote( m_result, text, false );
    m_result->SetForegroundColour( THEME::Get().Text() );
    wrap( m_broken, broken, m_orderCol );
    wrap( m_checked, checked, m_orderCol );
    m_broken->SetToolTip( details );
    m_checked->SetToolTip( details );
    Layout();

    const wxString out = W( Str( aPrepared, "out_dir" ) );
    m_folder->Enable( !out.IsEmpty() && wxFileName::DirExists( out ) );
}


void FAB_PAGE::chooseFolder()
{
    wxString start = W( Str( m_overview, "out_dir" ) );

    while( !start.IsEmpty() && !wxFileName::DirExists( start ) )
    {
        const wxString up = wxPathOnly( start );
        start = up == start ? wxString() : up;
    }

    wxDirDialog dialog( this, T( "Dónde guardar los archivos de fabricación" ), start,
                        wxDD_DEFAULT_STYLE );

    if( dialog.ShowModal() == wxID_OK )
        send( "folder", { { "path", U( dialog.GetPath() ) } } );
}


void FAB_PAGE::openFolder()
{
    wxString out = W( Str( m_overview, "out_dir" ) );

    if( !out.IsEmpty() && wxFileName::DirExists( out ) )
        wxLaunchDefaultApplication( out );
}


// ------------------------------------------------------- lista de materiales

const nlohmann::json* FAB_PAGE::lineStock( const nlohmann::json& aLine ) const
{
    auto it = m_stock.find( Str( aLine, "key" ) );

    // Si la línea cambió de pieza, el stock leído era de la anterior.
    if( it == m_stock.end() || Str( *it, "part" ) != Str( aLine, "part" ) )
        return nullptr;

    return &*it;
}


const nlohmann::json* FAB_PAGE::lineProposal( const nlohmann::json& aLine ) const
{
    const std::vector<std::string> refs = Strings( aLine, "designators" );
    auto                           it = m_overview.find( "proposals" );

    if( it == m_overview.end() || !it->is_array() )
        return nullptr;

    for( const nlohmann::json& p : *it )
    {
        for( const std::string& ref : Strings( p, "refs" ) )
        {
            if( std::find( refs.begin(), refs.end(), ref ) != refs.end() )
                return &p;
        }
    }

    return nullptr;
}


void FAB_PAGE::showBom()
{
    const nlohmann::json bom = Array( m_overview, "bom" );

    long long parts = 0;
    int       missing = 0;
    int       withProposal = 0;

    for( const nlohmann::json& line : bom )
    {
        parts += Int( line, "quantity" );

        if( Str( line, "part" ).empty() )
            ++missing;

        if( lineProposal( line ) )
            ++withProposal;
    }

    wxString count = Plural( (long long) bom.size(), T( "línea" ), T( "líneas" ) ) + wxS( " · " )
                     + Plural( parts, T( "pieza por placa" ), T( "piezas por placa" ) );

    if( missing )
        count << wxS( " · " ) << Plural( missing, T( "sin número de LCSC" ),
                                         T( "sin número de LCSC" ) );

    if( withProposal )
        count << wxS( " · " ) << Plural( withProposal, T( "propuesta por aprobar" ),
                                         T( "propuestas por aprobar" ) );

    if( !m_stockNote.empty() )
        count << wxS( "\n" ) << W( m_stockNote );

    m_bomCount->SetForegroundColour( THEME::Get().Dim() );
    wrap( m_bomCount, count, m_bomCol );

    std::vector<ROW_LIST::ROW> rows;
    int                        selected = -1;

    for( size_t i = 0; i < bom.size(); ++i )
    {
        const nlohmann::json& line = bom[i];
        const nlohmann::json* stock = lineStock( line );
        const std::string     status = stock ? Str( *stock, "status" )
                                             : Str( line, "part" ).empty() ? "sin_numero" : "";

        // Sin número, el estado ya lo dice; con número, el número y su stock.
        wxString detail = Str( line, "part" ).empty()
                                  ? W( StockStatusText( status ) )
                                  : W( Str( line, "part" ) ) + wxS( " · " )
                                            + W( StockStatusText( status ) );

        if( line.value( "changed", false ) )
            detail << T( " · cambiada" );

        if( lineProposal( line ) )
            detail << T( " · propuesta por aprobar" );

        rows.push_back( { ToWx( StockStatusColour( status ) ),
                          W( JoinDesignators( Strings( line, "designators" ) ) ) + wxS( " · " )
                                  + W( Str( line, "comment" ) ),
                          detail, wxS( "×" ) + W( GroupThousands( Int( line, "quantity" ) ) ),
                          false } );

        if( Str( line, "key" ) == m_lineKey )
            selected = static_cast<int>( i );
    }

    // Sin elección, la primera que espera una decisión.
    if( selected < 0 )
    {
        for( size_t i = 0; i < bom.size() && selected < 0; ++i )
        {
            if( lineProposal( bom[i] ) )
                selected = static_cast<int>( i );
        }
    }

    m_bomList->SetRows( std::move( rows ) );
    m_line = selected;
    m_lineKey = selected >= 0 ? Str( bom[selected], "key" ) : std::string();
    m_bomList->SetSelected( selected );
}


void FAB_PAGE::checkStock()
{
    if( !m_overview.contains( "bom" ) )
        return;

    m_stockButton->SetLabel( T( "Revisando…" ) );
    m_stockButton->Enable( false );
    send( "stock", { { "boards", m_boards } } );
}


// ---------------------------------------------------------- línea elegida

void FAB_PAGE::selectLine( int aIndex )
{
    const nlohmann::json bom = Array( m_overview, "bom" );

    if( aIndex < 0 || aIndex >= static_cast<int>( bom.size() ) )
        return;

    m_line = aIndex;
    m_lineKey = Str( bom[aIndex], "key" );
    m_bomList->SetSelected( aIndex );
    setNote( m_lineNote, wxEmptyString, false );
    showLine();
}


void FAB_PAGE::showLine()
{
    const THEME&         theme = THEME::Get();
    const nlohmann::json bom = Array( m_overview, "bom" );
    const bool           has = m_line >= 0 && m_line < static_cast<int>( bom.size() );

    std::vector<FLAT_BUTTON*> actions = { m_findSubs, m_useSub, m_askAi, m_revert };

    if( !has )
    {
        m_lineTitle->SetLabel( T( "Elige una línea de la lista" ) );
        m_lineSub->SetForegroundColour( theme.Muted() );
        wrap( m_lineSub, T( "Aquí ves su pieza de LCSC, el stock y el precio, y le buscas un "
                            "sustituto si hace falta." ),
              m_lineCol );
        m_lineFacts->SetRows( {} );
        m_candidates->SetRows( {} );
        m_candidates->Hide();
        wrap( m_proposalText, wxEmptyString, m_lineCol );
        m_approve->Hide();
        m_reject->Hide();

        for( FLAT_BUTTON* b : actions )
            b->Enable( false );

        m_useSub->Hide();
        m_revert->Hide();
        m_lineCol->Layout();
        return;
    }

    const nlohmann::json& line = bom[m_line];
    const nlohmann::json* stock = lineStock( line );
    const nlohmann::json* proposal = lineProposal( line );
    const std::string     part = Str( line, "part" );
    const std::vector<std::string> refs = Strings( line, "designators" );

    m_lineTitle->SetLabel( W( JoinDesignators( refs ) ) + wxS( " · " ) + W( Str( line, "comment" ) ) );
    wrap( m_lineSub,
          W( Str( line, "footprint" ) )
                  + ( line.value( "through_hole", false ) ? T( " · de agujero pasante" )
                                                          : wxString() ),
          m_lineCol );

    std::vector<ROW_LIST::ROW> facts;
    const wxColour             none;
    const nlohmann::json       info = stock ? stock->value( "info", nlohmann::json() )
                                            : nlohmann::json();

    wxString partText = part.empty() ? T( "Falta el número de LCSC" ) : W( part );

    if( const std::string mfr = Str( info, "mfr" ); !mfr.empty() )
        partText << wxS( " · " ) << W( mfr );

    facts.push_back( { none, T( "Pieza" ), partText, wxEmptyString, part.empty() } );

    const std::string status = stock ? Str( *stock, "status" ) : part.empty() ? "sin_numero" : "";
    wxString          stockText = W( StockStatusText( status ) );

    if( stock )
    {
        if( info.contains( "stock" ) && info["stock"].is_number() )
            stockText << wxString::Format( T( ": hay %s y hacen falta %s" ),
                                           W( GroupThousands( Int( info, "stock" ) ) ),
                                           W( GroupThousands( Int( *stock, "needed" ) ) ) );
        else if( const std::string msg = Str( *stock, "message" ); !msg.empty() )
            stockText << wxS( "\n" ) << W( msg );
    }
    else if( !part.empty() )
    {
        stockText << T( ". Pulsa Revisar stock." );
    }

    facts.push_back( { ToWx( StockStatusColour( status ) ), T( "Stock" ), stockText, wxEmptyString,
                       status.empty() } );

    if( stock && ( *stock ).contains( "unit_price" ) && ( *stock )["unit_price"].is_number() )
    {
        const double unit = ( *stock )["unit_price"].get<double>();
        const double total = ( *stock ).value( "line_price", 0.0 );
        facts.push_back( { none, T( "Precio" ),
                           W( FormatUsd( unit, 4 ) ) + T( " cada una · " ) + W( FormatUsd( total ) )
                                   + T( " para el pedido" ),
                           wxEmptyString, false } );
    }

    if( const std::string type = Str( info, "library_type" ); !type.empty() )
        facts.push_back( { none, T( "Montaje" ), W( LibraryTypeText( type ) ), wxEmptyString,
                           false } );

    if( line.value( "changed", false ) )
    {
        wxString was;

        for( const nlohmann::json& a : Array( m_overview, "approved" ) )
        {
            if( std::find( refs.begin(), refs.end(), Str( a, "ref" ) ) != refs.end() )
            {
                was = W( Str( a, "original" ) );
                break;
            }
        }

        facts.push_back( { theme.Accent(), T( "Cambiada" ),
                           was.IsEmpty() ? T( "Usa un sustituto aprobado" )
                                         : T( "Antes usaba " ) + was,
                           wxEmptyString, false } );
    }

    m_lineFacts->SetRows( std::move( facts ) );

    // Propuesta de la IA para esta línea.
    if( proposal )
    {
        // El candidato llega con sus datos de catálogo; basta su número y su fabricante.
        const nlohmann::json cand = proposal->value( "candidate", nlohmann::json() );
        wxString             candText = cand.is_string() ? W( cand.get<std::string>() )
                                                         : W( Str( cand, "lcsc" ) );

        if( const std::string mfr = Str( cand, "mfr" ); !mfr.empty() )
            candText << wxS( " (" ) << W( mfr ) << wxS( ")" );

        wxString text = wxString::Format( T( "La IA propone cambiar %s por %s" ),
                                          W( Str( *proposal, "original" ) ), candText );

        if( const std::string reason = Str( *proposal, "reason" ); !reason.empty() )
            text << wxS( ": " ) << W( reason );

        text << wxS( "." );

        if( const std::string notes = Str( *proposal, "review_notes" ); !notes.empty() )
            text << wxS( "\n" ) << T( "Datasheets: " ) << W( notes );

        m_proposalText->SetForegroundColour( theme.Text() );
        wrap( m_proposalText, text, m_lineCol );
    }
    else
    {
        wrap( m_proposalText, wxEmptyString, m_lineCol );
    }

    m_approve->Show( proposal != nullptr );
    m_reject->Show( proposal != nullptr );

    // Candidatos que ya se buscaron para esta línea.
    const bool hasSubs = m_subs.is_object() && m_subsFor == m_lineKey;
    std::vector<ROW_LIST::ROW> rows;

    if( hasSubs )
    {
        for( const nlohmann::json& c : Array( m_subs, "candidates" ) )
        {
            const nlohmann::json& p = c["part"];
            wxString              detail = W( Str( p, "package" ) );

            if( const std::string type = Str( p, "library_type" ); !type.empty() )
                detail << wxS( " · " ) << W( LibraryTypeText( type ) ).BeforeFirst( ' ' );

            if( p.contains( "stock" ) && p["stock"].is_number() )
                detail << wxS( " · " ) << W( GroupThousands( Int( p, "stock" ) ) )
                       << T( " en stock" );

            if( c.value( "needs_datasheet_review", false ) )
                detail << wxS( "\n" ) << T( "Hay que comparar los datasheets antes de usarla" );

            rows.push_back( { c.value( "needs_datasheet_review", false ) ? theme.Warn()
                                                                         : theme.Ok(),
                              W( Str( p, "lcsc" ) ) + wxS( " · " ) + W( Str( p, "mfr" ) ), detail,
                              wxEmptyString, false } );
        }

        wxString empty = W( Str( m_subs, "message" ) );

        if( empty.IsEmpty() )
            empty = T( "No encontré sustitutos equivalentes con stock suficiente." );

        m_candidates->SetEmptyText( empty );
    }

    m_candidates->SetRows( std::move( rows ) );
    m_candidates->SetSelected( m_candidate );
    m_candidates->Show( hasSubs );

    m_findSubs->Enable( !part.empty() );
    m_findSubs->SetToolTip( part.empty() ? T( "Esta línea no tiene número de LCSC" )
                                         : T( "Busca piezas equivalentes en el catálogo" ) );
    // Un semiconductor o un circuito integrado no se cambia sin comparar datasheets:
    // para esos el botón le pide a la IA que lo haga.
    const nlohmann::json cands = Array( m_subs, "candidates" );
    const bool           review = hasSubs && m_candidate >= 0
                        && m_candidate < static_cast<int>( cands.size() )
                        && cands[m_candidate].value( "needs_datasheet_review", false );

    m_useSub->SetLabel( review ? T( "Pedir que la revise" ) : T( "Usar esta" ) );
    m_useSub->SetToolTip( review ? T( "La IA compara los datasheets y, si sirve, deja la "
                                      "propuesta aquí para que la apruebes" )
                                 : T( "Cambia la pieza de esta línea" ) );
    m_useSub->Show( hasSubs && !cands.empty() );
    m_useSub->Enable( m_candidate >= 0 && ( !review || OnAskAssistant ) );
    m_askAi->Enable( static_cast<bool>( OnAskAssistant ) );
    m_revert->Show( line.value( "changed", false ) );
    m_revert->Enable( true );

    m_lineCol->Layout();
}


void FAB_PAGE::findSubstitutes()
{
    const nlohmann::json bom = Array( m_overview, "bom" );

    if( m_line < 0 || m_line >= static_cast<int>( bom.size() ) )
        return;

    const nlohmann::json& line = bom[m_line];
    const nlohmann::json* stock = lineStock( line );

    m_findSubs->Enable( false );
    setNote( m_lineNote, T( "Buscando sustitutos…" ), false );
    send( "substitutes", { { "part", Str( line, "part" ) },
                           { "needed", stock ? Int( *stock, "needed" ) : 0 } } );
}


void FAB_PAGE::useSubstitute()
{
    const nlohmann::json bom = Array( m_overview, "bom" );
    const nlohmann::json cands = Array( m_subs, "candidates" );

    if( m_line < 0 || m_line >= static_cast<int>( bom.size() ) || m_candidate < 0
        || m_candidate >= static_cast<int>( cands.size() ) )
    {
        return;
    }

    const nlohmann::json& line = bom[m_line];
    const nlohmann::json& cand = cands[m_candidate]["part"];

    if( cands[m_candidate].value( "needs_datasheet_review", false ) )
    {
        if( OnAskAssistant )
            OnAskAssistant( W( AskToReviewSubstitute( Strings( line, "designators" ),
                                                      Str( line, "part" ), Str( line, "comment" ),
                                                      Str( cand, "lcsc" ), Str( cand, "mfr" ) ) ) );
        return;
    }

    setNote( m_lineNote, T( "Cambiando la pieza…" ), false );
    send( "use_substitute", { { "part", Str( line, "part" ) },
                              { "candidate", Str( cand, "lcsc" ) } } );
}


void FAB_PAGE::decideProposal( bool aApprove )
{
    const nlohmann::json bom = Array( m_overview, "bom" );

    if( m_line < 0 || m_line >= static_cast<int>( bom.size() ) )
        return;

    if( const nlohmann::json* p = lineProposal( bom[m_line] ) )
    {
        m_approve->Enable( false );
        m_reject->Enable( false );
        send( "decide", { { "proposal", Str( *p, "id" ) }, { "approve", aApprove } } );
    }
}


void FAB_PAGE::revertLine()
{
    const nlohmann::json bom = Array( m_overview, "bom" );

    if( m_line < 0 || m_line >= static_cast<int>( bom.size() ) )
        return;

    send( "revert", { { "refs", Strings( bom[m_line], "designators" ) } } );
}


void FAB_PAGE::askAssistant()
{
    const nlohmann::json bom = Array( m_overview, "bom" );

    if( !OnAskAssistant || m_line < 0 || m_line >= static_cast<int>( bom.size() ) )
        return;

    const nlohmann::json& line = bom[m_line];
    OnAskAssistant( W( AskForSubstitute( Strings( line, "designators" ), Str( line, "part" ),
                                         Str( line, "comment" ) ) ) );
}


// ---------------------------------------------------------------- textos

void FAB_PAGE::setNote( wxStaticText* aLabel, const wxString& aText, bool aError )
{
    const THEME& theme = THEME::Get();
    wxWindow*    col = aLabel->GetParent();

    aLabel->SetForegroundColour( aError ? theme.Error() : theme.Muted() );
    wrap( aLabel, aText, col );
}


void FAB_PAGE::wrap( wxStaticText* aLabel, const wxString& aText, wxWindow* aColumn )
{
    m_wrapped[aLabel] = { aText, aColumn };

    SetWrappedLabel( aLabel, aText, ColumnTextWidth( aLabel->GetParent() ) );
    aLabel->Show( !aText.IsEmpty() );
    aLabel->InvalidateBestSize();
    aLabel->Refresh();
    aColumn->Layout();
    FitPageHeight( this );
    aLabel->GetParent()->Layout();
}


void OpenFab( wxWindow* aParent, const wxString& aFile, std::function<void( const wxString& )> aAsk )
{
    wxFileName file( aFile );
    file.SetExt( wxS( "kicad_pcb" ) );
    const wxString board = file.GetFullPath();
    const wxString id = wxS( "KiCadAI_Fab:" ) + board;
    wxFrame*       frame = dynamic_cast<wxFrame*>( wxWindow::FindWindowByName( id ) );

    if( !frame )
    {
        THEME::Refresh();
        file.SetExt( FAB_EXT );
        frame = new wxFrame( aParent, wxID_ANY, file.GetFullName() + T( " — Fabricación" ), wxDefaultPosition, wxDefaultSize, wxDEFAULT_FRAME_STYLE, id );
        frame->SetBackgroundColour( THEME::Get().Well() );
        frame->SetIcons( KiBitmapBundle( BITMAPS::icon_gerbview_32 ).GetIcon( frame->FromDIP( wxSize( 32, 32 ) ) ) );
        FAB_PAGE*   page = new FAB_PAGE( frame );
        wxBoxSizer* all = new wxBoxSizer( wxVERTICAL );
        all->Add( page, 1, wxEXPAND );
        frame->SetSizer( all );
        frame->SetMinSize( frame->FromDIP( wxSize( 620, 420 ) ) );
        frame->SetSize( frame->FromDIP( wxSize( 1060, 640 ) ) );
        frame->CentreOnParent();
        page->OnAskAssistant = std::move( aAsk );

        // Al volver a ella, la placa puede haber cambiado.
        frame->Bind( wxEVT_ACTIVATE,
                     [page, board]( wxActivateEvent& aEvent )
                     {
                         aEvent.Skip();

                         if( aEvent.GetActive() )
                             page->Load( board );
                     } );
    }

    if( frame->IsIconized() )
        frame->Restore();

    frame->Show();
    frame->Raise();
}

} // namespace AI_DOCK
