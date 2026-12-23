/*
 * KiCad AI - paneles nativos de IA para KiCad
 * Copyright (C) 2026 Niko Vanetti y colaboradores
 * SPDX-License-Identifier: GPL-3.0-or-later
 */

#include "ai_modules_page.h"
#include "ai_dock_logic.h"
#include "ai_dock_theme.h"
#include "ai_dock_widgets.h"
#include "ai_engine.h"
#include "ai_tools_panel.h"

#include <algorithm>
#include <cmath>

#include <eda_base_frame.h>
#include <project.h>

#include <wx/filename.h>
#include <wx/menu.h>
#include <wx/numformatter.h>
#include <wx/sizer.h>
#include <wx/stattext.h>
#include <wx/textdlg.h>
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


nlohmann::json Object( const nlohmann::json& aJson, const char* aKey )
{
    auto it = aJson.find( aKey );
    return it != aJson.end() && it->is_object() ? *it : nlohmann::json::object();
}


double Num( const nlohmann::json& aJson, const char* aKey, double aDefault = 0 )
{
    auto it = aJson.find( aKey );
    return it != aJson.end() && it->is_number() ? it->get<double>() : aDefault;
}


bool Bool( const nlohmann::json& aJson, const char* aKey )
{
    auto it = aJson.find( aKey );
    return it != aJson.end() && it->is_boolean() && it->get<bool>();
}


CARD* MakeColumn( wxWindow* aParent, const wxString& aTitle, int aMinWidth )
{
    return new CARD( aParent, aTitle, aMinWidth );
}


/// Milímetros como se escriben aquí: coma decimal y sin ceros de sobra.
wxString Mm( double aValue )
{
    wxString text = wxString::Format( wxS( "%.2f" ), aValue );

    while( text.EndsWith( wxS( "0" ) ) )
        text.RemoveLast();

    if( text.EndsWith( wxS( "." ) ) )
        text.RemoveLast();

    text.Replace( wxS( "." ), wxS( "," ) );
    return text == wxS( "-0" ) ? wxString( wxS( "0" ) ) : text;
}


/// Color de un tono que da el motor: ok, warn, bad o muted.
wxColour Tone( const std::string& aTone )
{
    const THEME& theme = THEME::Get();

    if( aTone == "ok" )
        return theme.Ok();

    if( aTone == "warn" )
        return theme.Warn();

    if( aTone == "bad" )
        return theme.Error();

    return theme.Dim();
}


/// Color del estado de un módulo en la lista.
wxColour StateColour( const std::string& aState )
{
    const THEME& theme = THEME::Get();

    if( aState == "placed" )
        return theme.Ok();

    if( aState == "moved" )
        return theme.Error();

    if( aState == "unsaved" )
        return theme.Accent();

    return theme.Warn();
}

} // namespace


MODULES_PAGE::MODULES_PAGE( wxWindow* aParent ) :
        wxScrolledWindow( aParent, wxID_ANY, wxDefaultPosition, wxDefaultSize,
                          wxBORDER_NONE | wxTAB_TRAVERSAL ),
        m_alive( std::make_shared<bool>( true ) )
{
    SetBackgroundColour( THEME::Get().Well() );

    // Con el panel bajo, lo que no cabe se desplaza.
    SetScrollRate( 0, FromDIP( 12 ) );

    m_listCol = buildListColumn();
    m_fitCol = buildFitColumn();
    m_placeCol = buildPlaceColumn();

    m_flow.Init( this, { { m_listCol, 3 }, { m_fitCol, 4 }, { m_placeCol, 3, 6, m_placeStack } } );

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

    showOverview();
}


MODULES_PAGE::~MODULES_PAGE()
{
    *m_alive = false;
}


wxWindow* MODULES_PAGE::buildListColumn()
{
    const THEME& theme = THEME::Get();
    CARD*        col = MakeColumn( this, T( "Módulos del proyecto" ), FromDIP( 220 ) );

    m_list = new ROW_LIST( col, T( "Este proyecto no tiene módulos. Pídele a la IA que añada "
                                   "uno desde su datasheet." ) );
    m_list->SetMinSize( FromDIP( wxSize( 120, 40 ) ) );

    m_add = new FLAT_BUTTON( col, wxID_ANY, T( "Añadir módulo" ), FLAT_BUTTON::KIND::SECONDARY,
                             ICON::SPARKLE );
    m_add->SetToolTip( T( "Deja escrita en el chat la petición para que la IA lea el datasheet "
                          "del módulo y lo añada al esquema" ) );
    m_recheck = new FLAT_BUTTON( col, wxID_ANY, T( "Volver a revisar" ),
                                 FLAT_BUTTON::KIND::GHOST );
    m_recheck->SetToolTip( T( "Vuelve a leer los módulos y la placa guardada" ) );
    m_listNote = MakeLabel( col, wxEmptyString, theme.Muted(), theme.SmallFont() );

    wxWrapSizer* buttons = new wxWrapSizer( wxHORIZONTAL );
    buttons->Add( m_add, 0, wxRIGHT | wxTOP, FromDIP( 6 ) );
    buttons->Add( m_recheck, 0, wxTOP, FromDIP( 6 ) );

    wxSizer* vs = col->Body();
    vs->Add( m_list, 1, wxEXPAND );
    vs->Add( buttons, 0, wxEXPAND );
    vs->Add( m_listNote, 0, wxEXPAND | wxTOP, FromDIP( 4 ) );

    m_list->OnRowClicked = [this]( int aRow ) { onModuleClicked( aRow ); };
    m_add->Bind( wxEVT_BUTTON,
                 [this]( wxCommandEvent& )
                 {
                     if( OnAskAssistant )
                         OnAskAssistant( W( AddModulePrompt() ) );
                 } );
    m_recheck->Bind( wxEVT_BUTTON,
                     [this]( wxCommandEvent& )
                     {
                         // La nota de la última colocación ya no vale: la revisión manda.
                         if( !m_placing )
                             setNote( m_placeNote, wxEmptyString, THEME::Get().Muted() );

                         send( "overview" );
                     } );
    return col;
}


wxWindow* MODULES_PAGE::buildFitColumn()
{
    const THEME& theme = THEME::Get();
    CARD*        col = MakeColumn( this, T( "Encaje con la placa" ), FromDIP( 260 ) );

    m_title = MakeLabel( col, wxEmptyString, theme.Text(), theme.BoldFont().Scaled( 1.15f ) );
    m_sub = MakeLabel( col, wxEmptyString, theme.Muted(), theme.SmallFont() );
    m_parts = new ROW_LIST( col, wxEmptyString );
    m_parts->SetMinSize( FromDIP( wxSize( 120, 40 ) ) );
    m_fitNote = MakeLabel( col, wxEmptyString, theme.Warn(), theme.SmallFont() );

    wxSizer* vs = col->Body();
    vs->Add( m_title, 0, wxEXPAND );
    vs->Add( m_sub, 0, wxEXPAND | wxTOP, FromDIP( 2 ) );
    vs->Add( m_parts, 1, wxEXPAND | wxTOP, FromDIP( 8 ) );
    vs->Add( m_fitNote, 0, wxEXPAND | wxTOP, FromDIP( 4 ) );
    return col;
}


wxWindow* MODULES_PAGE::buildPlaceColumn()
{
    const THEME& theme = THEME::Get();
    wxPanel*     group = new wxPanel( this );
    group->SetBackgroundColour( theme.Well() );
    group->SetMinSize( wxSize( FromDIP( 240 ), -1 ) );

    CARD* col = MakeColumn( group, T( "Colocar" ), -1 );
    CARD* signalsCard = MakeColumn( group, T( "Señales" ), -1 );

    m_place = new ROW_LIST( col, wxEmptyString );
    m_place->SetMinSize( FromDIP( wxSize( 120, 40 ) ) );

    m_placeBtn = new FLAT_BUTTON( col, wxID_ANY, T( "Colocar en la placa" ),
                                  FLAT_BUTTON::KIND::PRIMARY );
    m_placeBtn->SetToolTip( T( "Mueve los conectores y agujeros del módulo para que cada pad "
                               "quede debajo de su pin, dibuja su contorno y los agrupa. Se "
                               "deshace con Ctrl+Z dos veces: primero el grupo y luego la "
                               "colocación." ) );
    m_askAi = new FLAT_BUTTON( col, wxID_ANY, T( "Pedir a la IA" ), FLAT_BUTTON::KIND::GHOST,
                               ICON::SPARKLE );
    m_askAi->SetToolTip( T( "Deja escrita en el chat una pregunta sobre este módulo: lo que no "
                            "encaja, los datos que faltan o las señales sin unir" ) );
    m_placeNote = MakeLabel( col, wxEmptyString, theme.Muted(), theme.SmallFont() );

    m_signals = new ROW_LIST( signalsCard, wxEmptyString );
    m_signals->SetMinSize( FromDIP( wxSize( 120, 40 ) ) );
    m_missingNote = MakeLabel( signalsCard, wxEmptyString, theme.Warn(), theme.SmallFont() );

    wxWrapSizer* buttons = new wxWrapSizer( wxHORIZONTAL );
    buttons->Add( m_placeBtn, 0, wxRIGHT | wxTOP, FromDIP( 6 ) );
    buttons->Add( m_askAi, 0, wxTOP, FromDIP( 6 ) );

    wxSizer* vs = col->Body();
    vs->Add( m_place, 1, wxEXPAND );
    vs->Add( buttons, 0, wxEXPAND );
    vs->Add( m_placeNote, 0, wxEXPAND | wxTOP, FromDIP( 4 ) );
    signalsCard->Body()->Add( m_signals, 1, wxEXPAND );
    signalsCard->Body()->Add( m_missingNote, 0, wxEXPAND | wxTOP, FromDIP( 4 ) );

    m_placeStack = new wxBoxSizer( wxVERTICAL );
    m_placeStack->Add( col, 2, wxEXPAND );
    m_placeStack->Add( FromDIP( CARD_GAP ), FromDIP( CARD_GAP ) );
    m_placeStack->Add( signalsCard, 3, wxEXPAND );
    group->SetSizer( m_placeStack );

    // El menú se abre después del clic: abierto dentro del clic, GTK lo cierra al soltar.
    m_place->OnRowClicked = [this]( int aRow )
    {
        CallAfter( [this, aRow]() { onPlaceRowClicked( aRow ); } );
    };
    m_placeBtn->Bind( wxEVT_BUTTON, [this]( wxCommandEvent& ) { placeModule(); } );
    m_askAi->Bind( wxEVT_BUTTON, [this]( wxCommandEvent& ) { askAssistant(); } );
    return group;
}


void MODULES_PAGE::AttachEngine( AI_ENGINE* aEngine, EDA_BASE_FRAME* aFrame,
                                 const wxString& aEditor )
{
    m_engine = aEngine;
    m_frame = aFrame;
    m_editor = aEditor;
}


void MODULES_PAGE::SetActive( bool aActive )
{
    if( aActive && m_engine && !m_placing )
    {
        // La primera revisión tarda unos segundos: que no parezca que falta guardar.
        if( m_overview.empty() )
            m_list->SetEmptyText( T( "Buscando los módulos de tu proyecto…" ) );

        send( "overview" );
    }
}


wxString MODULES_PAGE::boardPath() const
{
    if( !m_frame )
        return wxEmptyString;

    wxFileName current( m_frame->GetCurrentFileName() );

    if( current.GetExt() == wxS( "kicad_pcb" ) )
        return current.GetFullPath();

    wxFileName project( m_frame->Prj().GetProjectFullName() );

    if( !project.IsOk() || project.GetName().IsEmpty() )
        return wxEmptyString;

    project.SetExt( wxS( "kicad_pcb" ) );
    return project.GetFullPath();
}


wxString MODULES_PAGE::schematicPath() const
{
    if( !m_frame )
        return wxEmptyString;

    wxFileName project( m_frame->Prj().GetProjectFullName() );

    if( !project.IsOk() || project.GetName().IsEmpty() )
        return wxEmptyString;

    project.SetExt( wxS( "kicad_sch" ) );
    return project.GetFullPath();
}


bool MODULES_PAGE::isPcb() const
{
    return m_editor.IsEmpty() || m_editor == wxS( "pcbnew" );
}


// ---------------------------------------------------------------- el motor

void MODULES_PAGE::send( const std::string& aAction, nlohmann::json aArgs )
{
    if( !m_engine )
        return;

    aArgs["cmd"] = "modules";
    aArgs["action"] = aAction;
    aArgs["board_path"] = U( boardPath() );
    aArgs["schematic_path"] = U( schematicPath() );
    aArgs["editor"] = U( m_editor.IsEmpty() ? wxString( wxS( "pcbnew" ) ) : m_editor );

    if( !m_selected.empty() && !aArgs.contains( "instance" ) )
        aArgs["instance"] = m_selected;

    // Solo cuenta la vista general más reciente; colocar siempre se muestra.
    const long long     seq = aAction == "overview" ? ++m_overviewSeq : 0;
    std::weak_ptr<bool> alive = m_alive;

    m_engine->Request( aArgs,
                       [this, alive, aAction, seq]( const nlohmann::json& aEvent )
                       {
                           if( alive.expired() || !*alive.lock() )
                               return;

                           if( seq && seq != m_overviewSeq )
                               return;

                           onReply( aAction, aEvent );
                       } );
}


void MODULES_PAGE::onReply( const std::string& aAction, const nlohmann::json& aEvent )
{
    const THEME&   theme = THEME::Get();
    const bool     error = Str( aEvent, "type" ) != "modules";
    const wxString text = W( Str( aEvent, "text" ) );

    if( aAction == "place" )
        m_placing = false;

    if( error )
    {
        if( aAction == "overview" )
        {
            m_overview = { { "error", U( text ) } };
            showOverview();
        }
        else
        {
            setNote( m_placeNote, text, theme.Error() );
            showPlace();
        }

        return;
    }

    m_overview = aEvent;
    m_selected = Str( aEvent, "selected" );
    showOverview();

    if( aAction == "place" )
    {
        wxString note = text;
        const std::vector<std::string> warnings = Strings( aEvent, "warnings" );

        for( const std::string& w : warnings )
            note << wxS( "\n" ) << W( w );

        setNote( m_placeNote, note, Bool( aEvent, "ok" ) ? theme.Ok() : theme.Error() );
    }
}


// ---------------------------------------------------------------- mostrar

void MODULES_PAGE::showOverview()
{
    showList();
    showFit();
    showPlace();
    showSignals();
    Layout();

    // Los textos se parten de nuevo con el ancho ya repartido entre las columnas.
    CallAfter(
            [this]()
            {
                for( auto& [label, text] : m_wrapped )
                    wrap( label, text.first, text.second );
            } );
}


void MODULES_PAGE::showList()
{
    const THEME& theme = THEME::Get();

    m_instances.clear();
    std::vector<ROW_LIST::ROW> rows;
    int                        selected = -1;

    if( m_overview.contains( "error" ) )
    {
        m_list->SetRows( {} );
        m_list->SetEmptyText( wxEmptyString );
        setNote( m_listNote, W( Str( m_overview, "error" ) ), theme.Error() );
        return;
    }

    for( const nlohmann::json& m : Array( m_overview, "modules" ) )
    {
        const std::string state = Str( m, "state" );
        // El estado va en el detalle: a la derecha cortaría el nombre en una columna estrecha.
        ROW_LIST::ROW row{ StateColour( state ), W( Str( m, "name" ) ),
                           W( Str( m, "state_text" ) ) + wxS( "\n" ) + W( Str( m, "refs" ) ) };
        row.wrapDetail = true;
        rows.push_back( row );

        if( Str( m, "instance" ) == m_selected )
            selected = static_cast<int>( rows.size() ) - 1;

        m_instances.push_back( Str( m, "instance" ) );
    }

    m_list->SetRows( rows );
    m_list->SetEmptyText( m_overview.contains( "modules" )
                                  ? T( "Este proyecto no tiene módulos. Pídele a la IA que "
                                       "añada uno desde su datasheet." )
                                  : T( "Guarda el proyecto para ver sus módulos." ) );

    if( rows.size() > 1 )
        m_list->SetSelected( selected );

    // Qué hacer después, según el paso en que está el módulo elegido.
    const nlohmann::json detail = Object( m_overview, "detail" );
    const std::string    state = Str( detail, "state" );
    wxString             next;

    if( state == "missing" )
        next = T( "Pasa el esquema a la PCB (Herramientas > Actualizar PCB desde el "
                  "esquema, F8) para colocarlo." );
    else if( state == "unsaved" )
        next = T( "Guarda la placa para que la revisión vea dónde quedó." );
    else if( state == "moved" )
        next = T( "Alguna pieza ya no está debajo de su pin: vuelve a colocarlo." );

    setNote( m_listNote, next, theme.Muted() );
}


void MODULES_PAGE::showFit()
{
    const THEME&         theme = THEME::Get();
    const nlohmann::json detail = Object( m_overview, "detail" );

    if( detail.empty() )
    {
        m_title->SetLabel( T( "Elige un módulo de la lista" ) );
        setNote( m_sub, wxEmptyString, theme.Muted() );
        m_parts->SetRows( {} );
        m_parts->SetEmptyText( T( "Aquí ves si sus conectores y agujeros caben en tu placa." ) );
        setNote( m_fitNote, wxEmptyString, theme.Warn() );
        return;
    }

    m_title->SetLabel( W( Str( detail, "name" ) ) );

    wxString sub = W( Str( detail, "subtitle" ) );
    const wxString source = W( Str( detail, "datasheet" ) );

    if( !source.IsEmpty() )
        sub << ( sub.IsEmpty() ? wxString() : wxString( wxS( "\n" ) ) ) << source;

    setNote( m_sub, sub, theme.Muted() );

    std::vector<ROW_LIST::ROW> rows;

    for( const nlohmann::json& p : Array( detail, "parts" ) )
    {
        wxString detailText = W( Str( p, "footprint" ) ) + wxS( "\n" ) + W( Str( p, "check" ) );
        rows.push_back( { Tone( Str( p, "tone" ) ), W( Str( p, "title" ) ), detailText,
                          W( Str( p, "aside" ) ) } );
        rows.back().wrapDetail = true;
    }

    m_parts->SetRows( rows );

    // Lo que impide que encaje va primero; las notas de la fábrica, en el tooltip.
    const std::vector<std::string> problems = Strings( detail, "problems" );
    const std::vector<std::string> notes = Strings( detail, "notes" );
    wxString                       tip;

    for( const std::string& n : notes )
        tip << ( tip.IsEmpty() ? wxString() : wxString( wxS( "\n" ) ) ) << W( n );

    m_fitNote->SetToolTip( tip );

    if( !problems.empty() )
    {
        wxString note = W( problems.front() );

        if( problems.size() > 1 )
            note << wxString::Format( T( " (y %d problemas más)" ),
                                      static_cast<int>( problems.size() - 1 ) );

        setNote( m_fitNote, note, theme.Error() );
    }
    else if( !notes.empty() )
    {
        setNote( m_fitNote,
                 notes.size() == 1 ? W( notes.front() )
                                   : wxString::Format( T( "%d agujeros se agrandan solo en esta "
                                                          "placa para que el tornillo entre en "
                                                          "el peor caso de la fábrica." ),
                                                       static_cast<int>( notes.size() ) ),
                 theme.Muted() );
    }
    else
    {
        setNote( m_fitNote, wxEmptyString, theme.Warn() );
    }
}


void MODULES_PAGE::showPlace()
{
    const THEME&         theme = THEME::Get();
    const nlohmann::json detail = Object( m_overview, "detail" );
    const nlohmann::json can = Object( m_overview, "can_place" );

    if( detail.empty() || !Array( detail, "parts" ).size() )
    {
        m_place->Show( true );
        m_place->SetRows( {} );
        m_place->SetEmptyText( detail.empty()
                                       ? T( "Aquí eliges la cara y el giro, y lo colocas." )
                                       : T( "Faltan las medidas del módulo para colocarlo." ) );
        m_placeBtn->Show( false );
        m_askAi->Show( !detail.empty() );
        m_placeCol->Layout();
        return;
    }

    // Lo que se muestra es de este módulo: al cambiar de módulo se toma su colocación.
    const std::string instance = Str( detail, "instance" );

    if( m_placeFor != instance )
    {
        const nlohmann::json place = Object( detail, "place" );
        m_x = Num( place, "x" );
        m_y = Num( place, "y" );
        m_rotation = static_cast<int>( std::lround( Num( place, "rotation" ) ) );
        m_side = Str( place, "side" ).empty() ? std::string( "top" ) : Str( place, "side" );
        m_placeFor = instance;
    }

    const bool pcb = isPcb();
    m_place->Show( pcb );
    m_placeBtn->Show( pcb );
    m_askAi->Show( true );

    if( pcb )
    {
        std::vector<ROW_LIST::ROW> rows;
        rows.push_back( { theme.Accent(), T( "Centro X" ), wxEmptyString,
                          Mm( m_x ) + wxS( " mm" ) } );
        rows.push_back( { theme.Accent(), T( "Centro Y" ), wxEmptyString,
                          Mm( m_y ) + wxS( " mm" ) } );
        rows.push_back( { theme.Accent(), T( "Giro" ), wxEmptyString,
                          wxString::Format( wxS( "%d°" ), m_rotation ) } );
        rows.push_back( { theme.Accent(), T( "Cara" ), wxEmptyString,
                          m_side == "bottom" ? T( "Debajo de la placa" )
                                             : T( "Encima de la placa" ) } );
        m_place->SetRows( rows );
        // Las cuatro filas siempre enteras: lo que sobra lo cede la lista de señales.
        const int placeHeight = std::max( FromDIP( 60 ), m_place->ContentHeight() );
        m_place->SetMinSize( wxSize( -1, placeHeight ) );
        m_place->SetMaxSize( wxSize( -1, placeHeight ) );

        const bool ok = Bool( can, "ok" );
        m_placeBtn->Enable( ok && !m_placing && Str( detail, "state" ) != "missing" );
        m_placeBtn->SetLabel( m_placing ? T( "Colocando…" ) : T( "Colocar en la placa" ) );

        if( !ok && !m_placing && m_placeNote->GetLabel().IsEmpty() )
            setNote( m_placeNote, W( Str( can, "why" ) ), theme.Muted() );
    }
    else if( !m_placing )
    {
        setNote( m_placeNote, W( Str( can, "why" ) ), theme.Muted() );
    }

    m_placeCol->Layout();
}


void MODULES_PAGE::showSignals()
{
    const THEME&         theme = THEME::Get();
    const nlohmann::json detail = Object( m_overview, "detail" );
    std::vector<ROW_LIST::ROW> rows;

    for( const nlohmann::json& s : Array( detail, "signals" ) )
    {
        rows.push_back( { Tone( Str( s, "tone" ) ), W( Str( s, "name" ) ), W( Str( s, "role" ) ),
                          W( Str( s, "where" ) ) } );
    }

    m_signals->SetRows( rows );
    m_signals->SetEmptyText( detail.empty() ? T( "Aquí ves a qué red va cada pin del módulo." )
                                            : T( "El módulo no tiene señales hacia la placa." ) );

    const std::vector<std::string> missing = Strings( detail, "missing" );
    wxString                       tip;

    for( const std::string& m : missing )
        tip << ( tip.IsEmpty() ? wxString() : wxString( wxS( "\n" ) ) ) << W( m );

    m_missingNote->SetToolTip( tip );

    if( missing.empty() )
        setNote( m_missingNote, wxEmptyString, theme.Warn() );
    else if( missing.size() == 1 )
        setNote( m_missingNote,
                 wxString::Format( T( "Falta del datasheet: %s" ), W( missing.front() ) ),
                 theme.Warn() );
    else
        setNote( m_missingNote,
                 wxString::Format( T( "Faltan %d datos del datasheet para simularlo y "
                                      "comprobar el encaje del todo; pasa el ratón para verlos." ),
                                   static_cast<int>( missing.size() ) ),
                 theme.Warn() );
}


// ---------------------------------------------------------------- acciones

void MODULES_PAGE::onModuleClicked( int aRow )
{
    if( aRow < 0 || aRow >= static_cast<int>( m_instances.size() ) || m_placing )
        return;

    if( m_instances[aRow] == m_selected )
        return;

    m_selected = m_instances[aRow];
    setNote( m_placeNote, wxEmptyString, THEME::Get().Muted() );
    send( "overview", { { "instance", m_selected } } );
}


void MODULES_PAGE::onPlaceRowClicked( int aRow )
{
    if( m_placing || aRow < 0 || aRow > 3 )
        return;

    m_place->SetSelected( aRow );

    if( aRow == 0 || aRow == 1 )
    {
        double&              value = aRow == 0 ? m_x : m_y;
        const nlohmann::json center = Object( m_overview, "board_center" );

        wxMenu         menu;
        const MENU_IDS ids( 2 );
        menu.Append( ids[0], T( "Escribir la posición…" ) );

        if( !center.empty() )
            menu.Append( ids[1], T( "Centro de la placa" ) );

        int picked = wxID_NONE;
        menu.Bind( wxEVT_MENU, [&picked]( wxCommandEvent& aEvent ) { picked = aEvent.GetId(); } );
        m_place->PopupMenu( &menu, m_place->ScreenToClient( wxGetMousePosition() ) );
        m_place->SetSelected( -1 );

        if( picked == ids[1] )
        {
            m_x = Num( center, "x" );
            m_y = Num( center, "y" );
        }
        else if( picked == ids[0] )
        {
            wxTextEntryDialog dlg( wxGetTopLevelParent( this ),
                                   aRow == 0 ? T( "Centro X del módulo en la placa, en mm" )
                                             : T( "Centro Y del módulo en la placa, en mm" ),
                                   T( "Colocar módulo" ), Mm( value ) );

            if( dlg.ShowModal() != wxID_OK )
                return;

            wxString text = dlg.GetValue().Strip( wxString::both );
            text.Replace( wxS( "," ), wxS( "." ) );
            text.Replace( wxS( "mm" ), wxEmptyString );
            double parsed = 0;

            if( !text.Strip( wxString::both ).ToCDouble( &parsed ) || !std::isfinite( parsed ) )
            {
                setNote( m_placeNote, T( "Escribe un número en milímetros, por ejemplo 42,5." ),
                         THEME::Get().Error() );
                return;
            }

            value = parsed;
        }

        showPlace();
        return;
    }

    wxMenu         menu;
    const MENU_IDS ids( 4 );

    if( aRow == 2 )
    {
        const int angles[] = { 0, 90, 180, 270 };

        for( int i = 0; i < 4; ++i )
        {
            menu.AppendRadioItem( ids[i], wxString::Format( wxS( "%d°" ), angles[i] ) );
            menu.Check( ids[i], angles[i] == m_rotation );
        }
    }
    else
    {
        menu.AppendRadioItem( ids[0], T( "Encima de la placa" ) );
        menu.AppendRadioItem( ids[1], T( "Debajo de la placa" ) );
        menu.Check( m_side == "bottom" ? ids[1] : ids[0], true );
    }

    int picked = wxID_NONE;
    menu.Bind( wxEVT_MENU, [&picked]( wxCommandEvent& aEvent ) { picked = aEvent.GetId(); } );
    m_place->PopupMenu( &menu, m_place->ScreenToClient( wxGetMousePosition() ) );
    m_place->SetSelected( -1 );

    if( !ids.Contains( picked ) )
        return;

    if( aRow == 2 )
        m_rotation = ids.Index( picked ) * 90;
    else
        m_side = ids.Index( picked ) == 1 ? "bottom" : "top";

    showPlace();
}


void MODULES_PAGE::placeModule()
{
    if( m_placing || m_selected.empty() )
        return;

    m_placing = true;
    setNote( m_placeNote, T( "Colocando el módulo en la placa…" ), THEME::Get().Muted() );
    showPlace();
    send( "place", { { "instance", m_selected },
                     { "x", m_x },
                     { "y", m_y },
                     { "rotation", m_rotation },
                     { "side", m_side } } );
}


void MODULES_PAGE::askAssistant()
{
    const nlohmann::json detail = Object( m_overview, "detail" );

    if( !OnAskAssistant || detail.empty() )
        return;

    std::vector<std::string> unconnected;

    for( const nlohmann::json& s : Array( detail, "signals" ) )
    {
        if( Str( s, "tone" ) == "warn" )
            unconnected.push_back( Str( s, "name" ) );
    }

    OnAskAssistant( W( AskAboutModule( Str( detail, "name" ), Strings( detail, "problems" ),
                                       Strings( detail, "missing" ), unconnected ) ) );
}


void MODULES_PAGE::setNote( wxStaticText* aLabel, const wxString& aText,
                            const wxColour& aColour )
{
    aLabel->SetForegroundColour( aColour );
    wrap( aLabel, aText, aLabel->GetParent() );
}


void MODULES_PAGE::wrap( wxStaticText* aLabel, const wxString& aText, wxWindow* aColumn )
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

} // namespace AI_DOCK
