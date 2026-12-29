/*
 * KiCad AI - paneles nativos de IA para KiCad
 * Copyright (C) 2026 Niko Vanetti y colaboradores
 * SPDX-License-Identifier: GPL-3.0-or-later
 */

#include "ai_firmware_page.h"
#include "ai_choice_menu.h"
#include "ai_dock_logic.h"
#include "ai_dock_theme.h"
#include "ai_dock_widgets.h"
#include "ai_engine.h"
#include "ai_tools_panel.h"

#include <algorithm>

#include <eda_base_frame.h>
#include <project.h>

#include <wx/dirdlg.h>
#include <wx/filename.h>
#include <wx/menu.h>
#include <wx/simplebook.h>
#include <wx/sizer.h>
#include <wx/stattext.h>
#include <wx/textctrl.h>
#include <wx/utils.h>
#include <wx/wrapsizer.h>

#ifdef __WXMSW__
#include <wx/msw/registry.h>
#endif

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


long long Int( const nlohmann::json& aJson, const char* aKey, long long aDefault = 0 )
{
    auto it = aJson.find( aKey );
    return it != aJson.end() && it->is_number() ? it->get<long long>() : aDefault;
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


wxString Join( const std::vector<std::string>& aLines, const wxString& aSep )
{
    wxString out;

    for( size_t i = 0; i < aLines.size(); ++i )
        out << ( i ? aSep : wxString() ) << W( aLines[i] );

    return out;
}


/// Qué hay en la carpeta del código, en palabras.
wxString FolderKindText( const nlohmann::json& aFolder )
{
    if( !Bool( aFolder, "exists" ) )
        return T( "Todavía no existe" );

    const std::string kind = Str( aFolder, "kind" );

    if( kind == "idf" )
        return T( "Proyecto ESP-IDF" );

    if( kind == "arduino" )
        return T( "Sketch de Arduino" );

    return T( "No hay código que compilar" );
}

/// Lo que se añade al enviar, como en la consola de Arduino.
struct ENDING
{
    const char* label;
    const char* text;
};

const ENDING ENDINGS[] = { { "Sin fin de línea", "" },
                           { "Nueva línea", "\n" },
                           { "Retorno de carro", "\r" },
                           { "Ambos NL y CR", "\r\n" } };

constexpr int MAX_CONSOLE = 200000;     ///< letras que guarda la consola

} // namespace


FIRMWARE_PAGE::FIRMWARE_PAGE( wxWindow* aParent ) :
        wxScrolledWindow( aParent, wxID_ANY, wxDefaultPosition, wxDefaultSize,
                          wxBORDER_NONE | wxTAB_TRAVERSAL ),
        m_alive( std::make_shared<bool>( true ) ),
        m_poll( this ),
        m_watch( this )
{
    SetBackgroundColour( THEME::Get().Well() );

    // Con el panel bajo, lo que no cabe se desplaza.
    SetScrollRate( 0, FromDIP( 12 ) );

    m_programCol = buildProgramColumn();
    m_flow.Init( this, { { m_programCol, 2 }, { buildDetailColumn(), 3 } } );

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

    // Con la placa encendida, sus pines y su consola se leen varias veces por segundo.
    Bind( wxEVT_TIMER,
          [this]( wxTimerEvent& )
          {
              if( m_session.empty() || m_polling )
                  return;

              m_polling = true;
              send( "live_status", { { "session", m_session } } );
          },
          m_poll.GetId() );

    Bind( wxEVT_TIMER, [this]( wxTimerEvent& ) { lookAtPorts(); }, m_watch.GetId() );

    showOverview();
}


FIRMWARE_PAGE::~FIRMWARE_PAGE()
{
    *m_alive = false;
    m_poll.Stop();
    m_watch.Stop();
}


/// Los puertos serie de ahora, sin abrir ninguno.
static wxString SerialPorts()
{
    wxString out;

#ifdef __WXMSW__
    wxRegKey key( wxRegKey::HKLM, wxS( "HARDWARE\\DEVICEMAP\\SERIALCOMM" ) );
    wxString name;
    long     index = 0;

    if( key.Exists() && key.Open( wxRegKey::Read ) )
    {
        for( bool more = key.GetFirstValue( name, index ); more; more = key.GetNextValue( name, index ) )
        {
            wxString port;
            key.QueryValue( name, port );
            out << port << wxS( ' ' );
        }
    }
#else
    for( const wxString& kind : { wxS( "/dev/ttyUSB*" ), wxS( "/dev/ttyACM*" ), wxS( "/dev/cu.usb*" ) } )
    {
        for( wxString file = wxFindFirstFile( kind, 0 ); !file.IsEmpty(); file = wxFindNextFile() )
            out << file << wxS( ' ' );
    }
#endif

    return out;
}


void FIRMWARE_PAGE::lookAtPorts()
{
    if( !IsShownOnScreen() )
    {
        m_watch.Stop();
        return;
    }

    if( const wxString now = SerialPorts(); now != m_portsSeen )
    {
        m_portsSeen = now;
        send( "devices" );
    }
}


wxWindow* FIRMWARE_PAGE::buildProgramColumn()
{
    const THEME& theme = THEME::Get();
    CARD*        col = MakeColumn( this, T( "Programa" ), FromDIP( 260 ) );

    m_askAi = new FLAT_BUTTON( col, wxID_ANY, T( "Pedir a la IA" ), FLAT_BUTTON::KIND::GHOST,
                               ICON::SPARKLE );
    m_askAi->SetToolTip( T( "Deja escrita en el chat una pregunta sobre este firmware o sobre "
                            "el cableado que falta" ) );
    col->Head()->Add( m_askAi, 0, wxALIGN_CENTER_VERTICAL );

    m_chipTitle = MakeLabel( col, wxEmptyString, theme.Text(), theme.BoldFont().Scaled( 1.15f ) );
    m_chipSub = MakeLabel( col, wxEmptyString, theme.Muted(), theme.SmallFont() );

    m_run = new FLAT_BUTTON( col, wxID_ANY, T( "Compilar y subir" ), FLAT_BUTTON::KIND::PRIMARY );
    m_flash = new FLAT_BUTTON( col, wxID_ANY, T( "Grabar en la placa" ), FLAT_BUTTON::KIND::SECONDARY );
    m_openPage = new FLAT_BUTTON( col, wxID_ANY, T( "Abrir página" ), FLAT_BUTTON::KIND::GHOST );
    m_runNote = MakeLabel( col, wxEmptyString, theme.Muted(), theme.SmallFont() );

    m_status = new ROW_LIST( col, T( "Guarda el esquema o la placa para elegir el chip." ) );
    m_status->SetMinSize( FromDIP( wxSize( 120, 40 ) ) );

    // El cable con el que se sube el código: entra en el conector que se diseñó.
    auto makeCable = [&]( char aTip, const wxString& aLabel, const wxString& aToolTip )
    {
        PROBE_SOURCE* source = new PROBE_SOURCE( col, aTip, aLabel );
        source->SetToolTip( aToolTip );
        source->OnDrag = [this, aTip]( const wxPoint& aScreen )
        {
            SIM_PROBE cable;
            cable.tip = aTip;
            return OnDragCable ? OnDragCable( cable, aScreen ) : wxString();
        };
        source->OnDrop = [this]( const wxPoint& aScreen )
        {
            if( const auto cable = OnDropCable ? OnDropCable( aScreen ) : std::nullopt )
                PlugCable( *cable );
        };
        source->OnCancel = [this]()
        {
            if( OnCancelCable )
                OnCancelCable();
        };
        return source;
    };

    m_usbCable = makeCable( 'u', T( "Cable USB" ),
                            T( "Arrástralo hasta el conector USB de tu circuito. Si el USB está mal "
                               "hecho, el código no sube" ) );
    m_serialCable = makeCable( 's', T( "Adaptador USB-serie" ),
                               T( "Arrástralo hasta el conector de pines que lleva TX, RX y GND" ) );

    // El botón principal va junto al chip: con el panel bajo, la lista cabe debajo.
    wxBoxSizer* chip = new wxBoxSizer( wxVERTICAL );
    chip->Add( m_chipTitle, 0, wxEXPAND );
    chip->Add( m_chipSub, 0, wxEXPAND | wxTOP, FromDIP( 2 ) );

    wxBoxSizer* first = new wxBoxSizer( wxHORIZONTAL );
    first->Add( chip, 1, wxALIGN_CENTER_VERTICAL | wxRIGHT, FromDIP( 8 ) );
    first->Add( m_run, 0, wxALIGN_CENTER_VERTICAL );

    wxWrapSizer* live = new wxWrapSizer( wxHORIZONTAL, wxREMOVE_LEADING_SPACES );
    live->Add( m_flash, 0, wxTOP | wxRIGHT, FromDIP( 6 ) );
    live->Add( m_openPage, 0, wxTOP, FromDIP( 6 ) );

    wxSizer* vs = col->Body();
    vs->Add( first, 0, wxEXPAND );
    vs->Add( live, 0, wxEXPAND );

    wxBoxSizer* cables = new wxBoxSizer( wxHORIZONTAL );
    cables->Add( m_usbCable, 1, wxRIGHT, FromDIP( 6 ) );
    cables->Add( m_serialCable, 1 );
    vs->Add( cables, 0, wxEXPAND | wxTOP, FromDIP( 6 ) );
    vs->Add( m_runNote, 0, wxEXPAND );
    vs->Add( m_status, 1, wxEXPAND | wxTOP, FromDIP( 6 ) );

    m_run->Bind( wxEVT_BUTTON, [this]( wxCommandEvent& ) { togglePower(); } );
    m_flash->Bind( wxEVT_BUTTON,
                   [this]( wxCommandEvent& ) { CallAfter( [this]() { toggleDevice(); } ); } );
    m_openPage->Bind( wxEVT_BUTTON, [this]( wxCommandEvent& ) { openPage(); } );
    m_askAi->Bind( wxEVT_BUTTON, [this]( wxCommandEvent& ) { askAssistant(); } );

    // El menú se abre después del clic: abierto dentro del clic, GTK lo cierra al soltar.
    m_status->OnRowClicked = [this]( int aRow )
    {
        CallAfter( [this, aRow]() { onStatusClicked( aRow ); } );
    };
    return col;
}


wxWindow* FIRMWARE_PAGE::buildDetailColumn()
{
    const THEME& theme = THEME::Get();
    CARD*        col = MakeColumn( this, wxEmptyString, FromDIP( 340 ) );

    // Una cosa a la vez, en el orden de VIEW.
    m_views = new TAB_STRIP( col, wxID_ANY,
                             { T( "Consola" ), T( "Pines" ), T( "Cableado" ) },
                             TAB_STRIP::STYLE::SEGMENTS );
    m_book = new wxSimplebook( col );
    m_book->SetBackgroundColour( theme.Bg0() );

    m_pins = new ROW_LIST( m_book, T( "Enciende la placa para ver los pines del chip." ) );

    m_book->AddPage( buildConsoleView( m_book ), T( "Consola" ) );
    m_book->AddPage( m_pins, T( "Pines" ) );
    m_book->AddPage( buildWiringView( m_book ), T( "Cableado" ) );

    wxSizer* vs = col->Body();
    vs->Add( m_views, 0 );
    vs->Add( m_book, 1, wxEXPAND | wxTOP, FromDIP( 8 ) );

    m_views->Bind( wxEVT_CHOICE,
                   [this]( wxCommandEvent& aEvent )
                   { showView( static_cast<VIEW>( aEvent.GetInt() ) ); } );
    return col;
}


wxWindow* FIRMWARE_PAGE::buildWiringView( wxWindow* aParent )
{
    const THEME& theme = THEME::Get();
    wxPanel*     page = new wxPanel( aParent );
    page->SetBackgroundColour( theme.Bg0() );

    m_uploadTitle = MakeLabel( page, wxEmptyString, theme.Text(), theme.BoldFont() );
    m_uploadSource = MakeLabel( page, wxEmptyString, theme.Muted(), theme.SmallFont() );
    m_paths = new ROW_LIST( page, wxEmptyString );
    m_paths->SetMinSize( FromDIP( wxSize( 120, 40 ) ) );
    m_uploadNote = MakeLabel( page, wxEmptyString, theme.Warn(), theme.SmallFont() );

    wxBoxSizer* vs = new wxBoxSizer( wxVERTICAL );
    vs->Add( m_uploadTitle, 0, wxEXPAND );
    vs->Add( m_uploadSource, 0, wxEXPAND | wxTOP, FromDIP( 2 ) );
    vs->Add( m_paths, 1, wxEXPAND | wxTOP, FromDIP( 6 ) );
    vs->Add( m_uploadNote, 0, wxEXPAND | wxTOP, FromDIP( 4 ) );
    page->SetSizer( vs );
    return page;
}


wxWindow* FIRMWARE_PAGE::buildConsoleView( wxWindow* aParent )
{
    const THEME& theme = THEME::Get();
    wxPanel*     page = new wxPanel( aParent );
    page->SetBackgroundColour( theme.Bg0() );

    m_serial = new wxTextCtrl( page, wxID_ANY, T( "Aquí sale lo que escriba tu programa." ),
                               wxDefaultPosition, wxDefaultSize,
                               wxTE_MULTILINE | wxTE_READONLY | wxTE_RICH2 | wxBORDER_NONE );
    m_serial->SetBackgroundColour( theme.Bg1() );
    m_serial->SetForegroundColour( theme.Text() );
    m_serial->SetFont( theme.MonoFont() );
    m_serial->SetMinSize( FromDIP( wxSize( -1, 60 ) ) );

    m_input = new TEXT_BOX( page, T( "Escribe un mensaje para la placa y pulsa Intro" ), false );
    m_ending = new FLAT_BUTTON( page, wxID_ANY, T( ENDINGS[m_endingPick].label ),
                                FLAT_BUTTON::KIND::GHOST, ICON::NONE, ICON::CHEVRON_DOWN );
    m_ending->SetToolTip( T( "Lo que se añade al final de cada mensaje" ) );
    m_send = new FLAT_BUTTON( page, wxID_ANY, T( "Enviar" ), FLAT_BUTTON::KIND::SECONDARY, ICON::SEND );
    FLAT_BUTTON* clear = new FLAT_BUTTON( page, wxID_ANY, wxEmptyString, FLAT_BUTTON::KIND::GHOST,
                                          ICON::TRASH );
    clear->SetToolTip( T( "Vaciar la consola" ) );

    wxBoxSizer* row = new wxBoxSizer( wxHORIZONTAL );
    row->Add( m_input, 1, wxALIGN_CENTER_VERTICAL | wxRIGHT, FromDIP( 6 ) );
    row->Add( m_ending, 0, wxALIGN_CENTER_VERTICAL | wxRIGHT, FromDIP( 6 ) );
    row->Add( m_send, 0, wxALIGN_CENTER_VERTICAL | wxRIGHT, FromDIP( 6 ) );
    row->Add( clear, 0, wxALIGN_CENTER_VERTICAL );

    wxBoxSizer* vs = new wxBoxSizer( wxVERTICAL );
    vs->Add( row, 0, wxEXPAND );
    vs->Add( m_serial, 1, wxEXPAND | wxTOP, FromDIP( 6 ) );
    page->SetSizer( vs );

    m_input->GetTextCtrl()->Bind( wxEVT_CHAR_HOOK,
                                  [this]( wxKeyEvent& aEvent )
                                  {
                                      if( aEvent.GetKeyCode() == WXK_RETURN || aEvent.GetKeyCode() == WXK_NUMPAD_ENTER )
                                          sendSerial();
                                      else
                                          aEvent.Skip();
                                  } );
    m_send->Bind( wxEVT_BUTTON, [this]( wxCommandEvent& ) { sendSerial(); } );
    m_ending->Bind( wxEVT_BUTTON,
                    [this]( wxCommandEvent& )
                    {
                        std::vector<CHOICE> rows;

                        for( const ENDING& ending : ENDINGS )
                            rows.push_back( { T( ending.label ) } );

                        ShowChoices( m_ending, rows, m_endingPick,
                                     [this]( int aPicked )
                                     {
                                         m_endingPick = aPicked;
                                         m_ending->SetLabel( T( ENDINGS[aPicked].label ) );
                                         m_ending->GetParent()->Layout();
                                     } );
                    } );
    clear->Bind( wxEVT_BUTTON,
                 [this]( wxCommandEvent& )
                 {
                     m_serial->Clear();
                     m_serialOpen.clear();
                 } );
    return page;
}


void FIRMWARE_PAGE::showView( VIEW aView )
{
    m_views->SetSelection( static_cast<int>( aView ) );
    m_book->ChangeSelection( static_cast<size_t>( aView ) );
}


void FIRMWARE_PAGE::AttachEngine( AI_ENGINE* aEngine, EDA_BASE_FRAME* aFrame,
                                  const wxString& aEditor )
{
    m_engine = aEngine;
    m_frame = aFrame;
    m_editor = aEditor;
}


void FIRMWARE_PAGE::SetActive( bool aActive )
{
    if( aActive && m_engine && !m_running )
    {
        // La primera revisión tarda unos segundos: que no parezca que falta guardar.
        if( m_overview.empty() )
            m_status->SetEmptyText( T( "Buscando el chip de tu proyecto…" ) );

        m_portsSeen = SerialPorts();
        send( "overview" );
        m_watch.Start( 2000 );
    }
    else if( !aActive )
    {
        m_watch.Stop();
    }
}


wxString FIRMWARE_PAGE::boardPath() const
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


wxString FIRMWARE_PAGE::schematicPath() const
{
    if( !m_frame )
        return wxEmptyString;

    wxFileName project( m_frame->Prj().GetProjectFullName() );

    if( !project.IsOk() || project.GetName().IsEmpty() )
        return wxEmptyString;

    project.SetExt( wxS( "kicad_sch" ) );
    return project.GetFullPath();
}


// ---------------------------------------------------------------- el motor

void FIRMWARE_PAGE::send( const std::string& aAction, nlohmann::json aArgs )
{
    if( !m_engine )
        return;

    aArgs["cmd"] = "firmware";
    aArgs["action"] = aAction;
    aArgs["board_path"] = U( boardPath() );
    aArgs["schematic_path"] = U( schematicPath() );
    aArgs["editor"] = U( m_editor.IsEmpty() ? wxString( wxS( "pcbnew" ) ) : m_editor );

    if( KicadCli )
        aArgs["kicad_cli"] = U( KicadCli() );

    // Solo cuenta la vista general más reciente; las acciones siempre se muestran.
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


void FIRMWARE_PAGE::onReply( const std::string& aAction, const nlohmann::json& aEvent )
{
    const THEME&   theme = THEME::Get();
    const bool     error = Str( aEvent, "type" ) != "firmware";
    const wxString text = W( Str( aEvent, "text" ) );

    if( aAction == "live_start" || aAction == "device_start" )
        m_running = false;

    if( aAction == "live_status" )
        m_polling = false;

    if( error )
    {
        if( aAction == "overview" )
        {
            m_status->SetEmptyText( T( "Guarda el esquema o la placa para elegir el chip." ) );
            m_overview = { { "error", U( text ) } };
            showOverview();
        }
        else if( aAction == "set" || aAction == "new_project" )
            setNote( m_chipSub, text, theme.Error() );
        else if( aAction == "live_status" )
        {
            // La sesión ya no existe: la placa se apagó.
            m_session.clear();
            m_device.clear();
            m_pageUrl.clear();
            m_poll.Stop();
            setNote( m_runNote, text, theme.Error() );
        }
        else
            setNote( m_runNote, text, theme.Error() );

        showButtons();
        return;
    }

    if( aAction == "plug" )
        setNote( m_runNote, wxEmptyString, theme.Muted() );

    if( aAction == "devices" )
    {
        m_overview["devices"] = Array( aEvent, "devices" );
        showStatus();
        showButtons();
        return;
    }

    if( aAction == "live_status" || aAction == "live_serial" )
    {
        // Lo que llegó tarde de una placa ya apagada no la vuelve a encender.
        if( Str( Object( aEvent, "session" ), "id" ) == m_session )
            showLive( Object( aEvent, "session" ) );

        return;
    }

    if( aAction == "live_stop" )
    {
        m_session.clear();
        m_pageUrl.clear();
        m_poll.Stop();
        setNote( m_runNote,
                 m_device.empty() ? T( "Apagaste la placa simulada." )
                 : m_flashed      ? T( "Cerraste la consola. El programa sigue grabado en la placa." )
                                  : T( "No se grabó la placa." ),
                 theme.Muted() );
        m_device.clear();
        showButtons();
        return;
    }

    // Las demás respuestas traen la vista general completa.
    m_overview = aEvent;
    showOverview();

    if( aAction == "new_project" )
    {
        const wxString folder = W( Str( Object( aEvent, "folder" ), "shown" ) );
        setNote( m_chipSub,
                 wxString::Format( T( "Creé un proyecto ESP-IDF en %s que parpadea GPIO%d." ),
                                   folder, (int) Int( aEvent, "blink_gpio", 2 ) ),
                 theme.Ok() );
    }

    if( aAction == "live_start" || aAction == "device_start" )
    {
        const nlohmann::json session = Object( aEvent, "session" );
        m_device = Str( Object( session, "device" ), "port" );
        m_flashed = false;
        m_session = Str( session, "id" );
        m_serial->Clear();
        m_serialSeen = 0;
        m_serialOpen.clear();
        showLive( session );
        showView( VIEW::CONSOLE );

        if( !m_session.empty() )
            m_poll.Start( 250 );
    }
}


// ---------------------------------------------------------------- mostrar

void FIRMWARE_PAGE::showOverview()
{
    showChip();
    showUpload();
    showStatus();
    showCable();
    showButtons();
    Layout();

    // Los textos se parten de nuevo con el ancho ya repartido entre las columnas.
    CallAfter(
            [this]()
            {
                for( auto& [label, text] : m_wrapped )
                    wrap( label, text.first, text.second );
            } );
}


void FIRMWARE_PAGE::showChip()
{
    const THEME& theme = THEME::Get();

    if( m_overview.contains( "error" ) )
    {
        m_chipTitle->SetLabel( T( "Firmware" ) );
        setNote( m_chipSub, W( Str( m_overview, "error" ) ), theme.Error() );
        return;
    }

    const nlohmann::json source = Object( m_overview, "source" );

    if( source.empty() )
    {
        m_chipTitle->SetLabel( T( "Firmware" ) );
        setNote( m_chipSub, wxEmptyString, theme.Muted() );
        return;
    }

    const nlohmann::json mcu = Object( m_overview, "mcu" );
    const nlohmann::json target = Object( m_overview, "target" );
    const wxString       chip = W( Str( target, "name" ) );

    if( mcu.empty() )
    {
        m_chipTitle->SetLabel( T( "Sin microcontrolador" ) );
        setNote( m_chipSub,
                 wxString::Format( T( "No encontré un ESP32 en %s." ), W( Str( source, "name" ) ) ),
                 theme.Muted() );
    }
    else
    {
        m_chipTitle->SetLabel( chip + wxS( " · " ) + W( Str( mcu, "ref" ) ) );
        wxString kind = W( Str( mcu, "kind_text" ) );

        if( !kind.IsEmpty() )
            kind = kind.Left( 1 ).Upper() + kind.Mid( 1 );

        setNote( m_chipSub, wxString::Format( T( "%s · en %s" ), kind, W( Str( source, "name" ) ) ),
                 theme.Muted() );
    }
}


void FIRMWARE_PAGE::showUpload()
{
    const THEME& theme = THEME::Get();

    std::vector<ROW_LIST::ROW> rows;
    const nlohmann::json       upload = Object( m_overview, "upload" );
    const wxString             uploadError = W( Str( m_overview, "upload_error" ) );

    if( upload.empty() && !m_overview.empty() && Object( m_overview, "mcu" ).empty()
            && !m_overview.contains( "error" ) )
    {
        // Un circuito sin microcontrolador no es un fallo.
        setNote( m_uploadTitle, T( "Nada que subir" ), theme.Text() );
        setNote( m_uploadSource, T( "Este proyecto no tiene un ESP32." ), theme.Muted() );
        m_paths->SetRows( {} );
        setNote( m_uploadNote, wxEmptyString, theme.Warn() );
        return;
    }

    if( upload.empty() )
    {
        setNote( m_uploadTitle, uploadError.IsEmpty() ? wxString() : T( "No pude revisar la subida" ),
                 theme.Error() );
        setNote( m_uploadSource, uploadError, theme.Muted() );
        m_paths->SetRows( {} );
        setNote( m_uploadNote, wxEmptyString, theme.Warn() );
        return;
    }

    const bool ok = Bool( upload, "ok" );
    setNote( m_uploadTitle,
             ok ? wxString::Format( T( "Se sube por %s" ), W( Str( upload, "via" ) ) )
                : T( "No hay cómo subir el firmware" ),
             ok ? theme.Ok() : theme.Error() );

    const nlohmann::json source = Object( m_overview, "source" );
    setNote( m_uploadSource,
             Str( upload, "source" ) == "pcb"
                     ? wxString::Format( T( "Revisado en el cobre de %s" ),
                                         W( Str( source, "name" ) ) )
                     : T( "Revisado en el esquema guardado" ),
             theme.Muted() );

    for( const nlohmann::json& path : Array( upload, "paths" ) )
    {
        const bool pathOk = Bool( path, "ok" );
        wxString   detail = pathOk ? W( Str( path, "how" ) )
                                   : Join( Strings( path, "problems" ), wxS( "\n" ) );
        const std::vector<std::string> warnings = Strings( path, "warnings" );

        if( !warnings.empty() )
            detail << ( detail.IsEmpty() ? wxString() : wxString( wxS( "\n" ) ) )
                   << Join( warnings, wxS( "\n" ) );

        // Los datos llegan al chip, pero otra cosa del circuito impide subir: no está listo.
        rows.push_back( { !pathOk ? theme.Error() : ok ? theme.Ok() : theme.Warn(),
                          W( Str( path, "name" ) ), detail,
                          !pathOk ? T( "Falta cablear" ) : ok ? T( "Listo" ) : T( "Llega al chip" ) } );
        rows.back().wrapDetail = true;
    }

    // Lo que impide subir y no es de un camino (por ejemplo, el chip no tiene flash).
    for( const std::string& problem : Strings( upload, "problems" ) )
    {
        rows.push_back( { theme.Error(), T( "No se puede subir" ), W( problem ), wxEmptyString } );
        rows.back().wrapDetail = true;
    }

    m_paths->SetRows( rows );

    const std::vector<std::string> warnings = Strings( upload, "warnings" );
    wxString                       note;

    if( !warnings.empty() )
    {
        note = W( warnings.front() );

        if( warnings.size() > 1 )
            note << wxString::Format( T( " (y %d avisos más)" ), (int) warnings.size() - 1 );
    }

    setNote( m_uploadNote, note, theme.Warn() );
    m_uploadNote->SetToolTip( Join( warnings, wxS( "\n" ) ) );
}


void FIRMWARE_PAGE::showStatus()
{
    const THEME&               theme = THEME::Get();
    std::vector<ROW_LIST::ROW> rows;

    m_statusKeys.clear();

    // El cable va primero: con el panel bajo solo se ven dos filas.
    const nlohmann::json plug = Object( m_overview, "plug" );

    if( !plug.empty() )
    {
        const nlohmann::json way = Object( m_overview, "upload" );
        const bool           talks = way.empty() || Bool( way, "ok" );
        rows.push_back( { talks ? theme.Ok() : theme.Error(), W( Str( plug, "name" ) ), wxEmptyString,
                          wxString::Format( talks ? T( "Enchufado en %s · quitar" )
                                                  : T( "En %s, no comunica · quitar" ),
                                            W( Str( plug, "ref" ) ) ) } );
        m_statusKeys.push_back( "unplug" );
    }
    else if( Bool( m_overview, "needs_plug" ) )
    {
        rows.push_back( { theme.Warn(), T( "Cable" ), wxEmptyString,
                          Array( m_overview, "ports" ).empty() ? T( "No hay conector para subir" )
                                                               : T( "Arrástralo al conector" ) } );
        m_statusKeys.push_back( "wiring" );
    }

    // Una placa de verdad enchufada a la PC.
    const nlohmann::json devices = Array( m_overview, "devices" );

    if( !devices.empty() && !Object( m_overview, "mcu" ).empty() )
    {
        const nlohmann::json& one = devices.front();
        rows.push_back( { theme.Ok(), T( "Placa conectada" ), wxEmptyString,
                          devices.size() > 1 ? wxString::Format( T( "%d puertos" ), (int) devices.size() )
                                             : W( Str( one, "text" ) ) + wxS( " · " ) + W( Str( one, "port" ) ) } );
        m_statusKeys.push_back( "device" );
    }

    if( !Object( m_overview, "source" ).empty() )
    {
        const nlohmann::json folder = Object( m_overview, "folder" );
        const long long      files = static_cast<long long>( Array( folder, "files" ).size() );
        const bool           hasCode = !Str( folder, "kind" ).empty();
        wxString             kind = FolderKindText( folder );

        if( files > 0 )
            kind << wxS( " · " ) << W( GroupThousands( files ) )
                 << ( files == 1 ? T( " archivo" ) : T( " archivos" ) );

        rows.push_back( { hasCode ? theme.Ok() : theme.Dim(), T( "Carpeta del código" ),
                          wxEmptyString, kind } );
        m_statusKeys.push_back( "folder" );
    }

    // Con más de un chip programable, cuál se mira.
    if( Array( m_overview, "mcus" ).size() > 1 )
    {
        rows.push_back( { theme.Accent(), T( "Microcontrolador" ), wxEmptyString,
                          W( Str( Object( m_overview, "mcu" ), "ref" ) ) } );
        m_statusKeys.push_back( "mcu" );
    }

    const nlohmann::json upload = Object( m_overview, "upload" );

    if( !upload.empty() )
    {
        const bool ok = Bool( upload, "ok" );
        rows.push_back( { ok ? theme.Ok() : theme.Error(), T( "Cableado" ), wxEmptyString,
                          ok ? wxString::Format( T( "Se sube por %s" ), W( Str( upload, "via" ) ) )
                             : T( "Falta cómo subir el firmware" ) } );
        m_statusKeys.push_back( "wiring" );
    }

    m_status->SetRows( rows );
}


/// Solo se ofrecen los cables que caben en algún conector del circuito.
void FIRMWARE_PAGE::showCable()
{
    bool usb = false, serial = false;

    std::vector<std::pair<char, std::string>> ports;

    for( const nlohmann::json& port : Array( m_overview, "ports" ) )
    {
        const bool isUsb = Str( port, "kind" ) == "usb";
        ( isUsb ? usb : serial ) = true;
        ports.emplace_back( isUsb ? 'u' : 's', Str( port, "ref" ) );
    }

    if( OnPorts )
        OnPorts( ports );

    const nlohmann::json plug = Object( m_overview, "plug" );
    m_usbCable->Show( usb );
    m_serialCable->Show( serial );

    if( !OnCable )
        return;

    if( plug.empty() )
    {
        OnCable( std::nullopt );
        return;
    }

    SIM_PROBE cable;
    cable.tip = Str( plug, "kind" ) == "usb" ? 'u' : 's';
    cable.net = Str( plug, "ref" );
    OnCable( cable );
}


void FIRMWARE_PAGE::PlugCable( const SIM_PROBE& aCable )
{
    if( m_running || !m_session.empty() )
        return;

    send( "plug", { { "kind", aCable.tip == 'u' ? "usb" : "serial" }, { "ref", aCable.Part() } } );
}


void FIRMWARE_PAGE::showLive( const nlohmann::json& aSession )
{
    const THEME& theme = THEME::Get();

    if( aSession.empty() )
        return;

    const std::vector<std::string> urls = Strings( aSession, "urls" );
    m_pageUrl = urls.empty() ? std::string() : urls.front();

    std::vector<ROW_LIST::ROW> rows;

    for( const nlohmann::json& pin : Array( aSession, "pin_rows" ) )
    {
        const nlohmann::json pwm = Object( pin, "pwm" );
        const int            level = static_cast<int>( Int( pin, "level", -1 ) );
        const double         freq = pwm.empty() ? 0.0 : pwm.value( "freq_hz", 0.0 );
        const wxColour       colour = freq > 0.0 ? theme.Accent() : level == 1 ? theme.Ok() : theme.Muted();
        wxString             name = wxString::Format( wxS( "GPIO%d" ), (int) Int( pin, "gpio" ) );

        if( !Str( pin, "net" ).empty() )
            name << wxS( " · " ) << W( Str( pin, "net" ) );

        rows.push_back( { colour, name, wxEmptyString,
                          W( PinStateText( level, freq, pwm.empty() ? 0.0 : pwm.value( "duty", 0.0 ) ) ),
                          level < 0 && freq <= 0.0 } );
    }

    // La placa con red simulada da sus pines solo por red.
    const nlohmann::json byNet = rows.empty() ? Object( aSession, "pins_by_net" ) : nlohmann::json::object();

    for( auto it = byNet.begin(); it != byNet.end(); ++it )
    {
        const int level = it.value().is_number() ? it.value().get<int>() : -1;
        rows.push_back( { level == 1 ? theme.Ok() : theme.Muted(), W( it.key() ), wxEmptyString,
                          W( PinStateText( level ) ) } );
    }

    const nlohmann::json device = Object( aSession, "device" );
    m_pins->SetEmptyText( !device.empty() ? T( "Los pines de una placa física se miden en ella." )
                                          : T( "El chip no tiene pines conectados a una red." ) );
    m_pins->SetRows( rows );
    showSerial( aSession );

    wxString note;

    if( !device.empty() && Bool( aSession, "running" ) )
    {
        const double part = device.contains( "progress" ) && device["progress"].is_number()
                                    ? device["progress"].get<double>() : -1.0;
        m_flashed = Bool( device, "flashed" );
        note = W( Str( device, "stage" ) );

        if( m_flashed )
            note << wxS( " · " ) << W( Str( device, "chip" ) ) << T( " en " ) << W( Str( device, "port" ) );
        else if( part >= 0.0 )
            note << wxString::Format( wxS( " · %d %%" ), wxRound( part * 100.0 ) );
        else
            note << wxS( "…" );

        setNote( m_runNote, note, m_flashed ? theme.Ok() : theme.Muted() );
    }
    else if( Bool( aSession, "running" ) )
    {
        note = wxString::Format( T( "Encendida hace %s" ),
                                 W( FormatDuration( std::llround(
                                         aSession.value( "seconds", 0.0 ) * 1000.0 ) ) ) );

        if( !m_pageUrl.empty() )
            note << wxS( " · " ) << W( m_pageUrl );

        if( !Str( aSession, "warning" ).empty() )
            note << wxS( "\n" ) << W( Str( aSession, "warning" ) );

        setNote( m_runNote, note, theme.Muted() );
    }
    else if( !device.empty() )
    {
        const wxString error = W( Str( aSession, "error" ) );
        m_session.clear();
        m_device.clear();
        m_poll.Stop();
        setNote( m_runNote, error.IsEmpty() ? W( Str( aSession, "note" ) ) : error,
                 error.IsEmpty() ? theme.Muted() : theme.Error() );
    }
    else
    {
        m_session.clear();
        m_pageUrl.clear();
        m_poll.Stop();
        setNote( m_runNote,
                 Str( aSession, "error" ).empty()
                         ? wxString::Format( T( "La placa simulada se apagó (código %d)." ),
                                             (int) Int( aSession, "exit_code", 0 ) )
                         : W( Str( aSession, "error" ) ),
                 theme.Error() );
    }

    showButtons();
}


void FIRMWARE_PAGE::showSerial( const nlohmann::json& aSession )
{
    const std::vector<std::string> lines = Strings( aSession, "serial" );
    const long long total = Int( aSession, "serial_total", static_cast<long long>( lines.size() ) );
    const wxString  open = W( Str( aSession, "serial_open" ) );

    if( total == m_serialSeen && open == m_serialOpen )
        return;

    const size_t fresh = std::min<size_t>( lines.size(), std::max<long long>( 0, total - m_serialSeen ) );
    wxString     text;

    for( size_t i = lines.size() - fresh; i < lines.size(); ++i )
        text << W( lines[i] ) << wxS( "\n" );

    // Quien subió a leer se queda donde está; quien mira lo último lo sigue viendo.
    long topPos = 0, endPos = 0, unused = 0;
    long endLine = 0;
    m_serial->HitTest( wxPoint( 2, 2 ), &topPos );
    m_serial->HitTest( wxPoint( 2, m_serial->GetClientSize().y - 2 ), &endPos );
    m_serial->PositionToXY( endPos, &unused, &endLine );
    const bool follow = endLine >= m_serial->GetNumberOfLines() - 3;
    long       from = 0, to = 0;
    m_serial->GetSelection( &from, &to );

    m_serial->Freeze();

    if( !m_serialOpen.IsEmpty() )
        m_serial->Remove( m_serial->GetLastPosition() - long( m_serialOpen.length() ), m_serial->GetLastPosition() );

    if( m_serial->GetLastPosition() > MAX_CONSOLE )
        m_serial->Remove( 0, m_serial->GetLastPosition() - MAX_CONSOLE / 2 );

    m_serial->AppendText( text + open );

    if( !follow )
    {
        m_serial->SetSelection( from, to );
        m_serial->ShowPosition( topPos );
    }

    m_serial->Thaw();
    m_serialSeen = total;
    m_serialOpen = open;
}


void FIRMWARE_PAGE::sendSerial()
{
    if( m_session.empty() )
    {
        setNote( m_runNote, T( "Enciende la placa para escribirle." ), THEME::Get().Muted() );
        return;
    }

    // El texto que se acaba de escribir va aunque esté vacío: Intro a secas también es un mensaje.
    send( "live_serial", { { "session", m_session },
                           { "text", U( m_input->GetValue() ) + ENDINGS[m_endingPick].text } } );
    m_input->Clear();
    m_input->GetTextCtrl()->SetFocus();
}


void FIRMWARE_PAGE::showButtons()
{
    const bool hasCode = !Str( Object( m_overview, "folder" ), "kind" ).empty();
    const bool hasMcu = !Object( m_overview, "mcu" ).empty();
    const bool live = !m_session.empty();

    const bool real = live && !m_device.empty();
    const bool plugged = !Array( m_overview, "devices" ).empty();

    m_flash->SetLabel( !real ? T( "Grabar en la placa" ) : m_flashed ? T( "Cerrar consola" ) : T( "Cancelar" ) );
    m_flash->Show( real || ( hasCode && hasMcu && plugged ) );
    m_flash->Enable( real || ( !live && !m_running ) );
    m_flash->SetToolTip( T( "Compila el código y lo graba en la placa enchufada por USB. Sustituye el programa que tenga" ) );

    m_run->SetLabel( live && !real ? T( "Apagar" ) : m_running && m_device.empty() ? T( "Compilando…" ) : T( "Compilar y subir" ) );
    m_run->Enable( ( live && !real ) || ( !live &&  hasCode && hasMcu && !m_running ) );
    m_send->Enable( live && ( !real || m_flashed ) );

    if( !hasCode && hasMcu )
        m_run->SetToolTip( T( "Primero crea un proyecto o elige la carpeta de tu firmware en "
                              "«Carpeta del código»" ) );
    else
        m_run->SetToolTip( T( "Compila el código, lo sube a la placa simulada por el cableado "
                              "revisado y la deja encendida" ) );

    // Sin código todavía: se dice dónde empezar, en vez de un botón apagado sin más.
    if( !hasCode && hasMcu && !m_running && !live
        && ( m_runNote->GetLabel().IsEmpty() || m_runHint ) )
    {
        setNote( m_runNote, T( "No hay código todavía. Pídeselo a la IA, o elige tu carpeta en "
                               "«Carpeta del código»." ),
                 THEME::Get().Muted() );
        m_runHint = true;
    }
    else if( hasCode && m_runHint )
    {
        setNote( m_runNote, wxEmptyString, THEME::Get().Muted() );
    }

    m_openPage->Show( live && !m_pageUrl.empty() );
    m_askAi->Enable( hasMcu && OnAskAssistant != nullptr );

    m_programCol->Layout();
}


// ---------------------------------------------------------------- acciones

void FIRMWARE_PAGE::onStatusClicked( int aRow )
{
    if( aRow < 0 || aRow >= static_cast<int>( m_statusKeys.size() ) )
        return;

    const std::string key = m_statusKeys[aRow];

    if( key == "wiring" )
        showView( VIEW::WIRING );
    else if( key == "device" )
        toggleDevice();
    else if( key == "unplug" )
    {
        if( !m_running && m_session.empty() )
            send( "plug" );
    }
    else if( !m_running )
    {
        m_status->SetSelected( aRow );
        editSetting( key, m_status );
        m_status->SetSelected( -1 );
    }
}


void FIRMWARE_PAGE::editSetting( const std::string& aKey, wxWindow* aList )
{
    // Opciones del menú: el valor que se guarda y su texto. La carpeta tiene acciones.
    std::vector<std::pair<nlohmann::json, wxString>> choices;
    nlohmann::json                                   current;

    if( aKey == "mcu" )
    {
        current = Str( Object( m_overview, "mcu" ), "ref" );

        for( const nlohmann::json& m : Array( m_overview, "mcus" ) )
            choices.emplace_back( Str( m, "ref" ),
                                  W( Str( m, "ref" ) ) + wxS( " · " ) + W( Str( m, "label" ) ) );
    }
    std::vector<CHOICE>  rows;
    int                  now = -1;
    const nlohmann::json folder = Object( m_overview, "folder" );

    if( aKey == "folder" )
    {
        rows = { { T( "Elegir carpeta…" ), {}, ICON::FOLDER },
                 { T( "Abrir carpeta" ), {}, ICON::WINDOW, Bool( folder, "exists" ) },
                 { T( "Crear proyecto de parpadeo" ), {}, ICON::PLUS, Str( folder, "kind" ).empty() } };
    }
    else
    {
        for( size_t i = 0; i < choices.size(); ++i )
        {
            if( choices[i].first == current )
                now = static_cast<int>( i );

            rows.push_back( { choices[i].second } );
        }
    }

    // Pegado a la lista y no al ratón: no tapa la fila que se está cambiando.
    const int index = PickChoice( aList, rows, now, aList );

    if( index < 0 )
        return;

    if( aKey == "folder" )
    {
        if( index == 0 )
            chooseFolder();
        else if( index == 1 )
            openFolder();
        else
        {
            setNote( m_chipSub, T( "Creando el proyecto…" ), THEME::Get().Muted() );
            send( "new_project" );
        }

        return;
    }

    if( index >= static_cast<int>( choices.size() ) || choices[index].first == current )
        return;

    setNote( m_chipSub, T( "Guardando…" ), THEME::Get().Muted() );
    send( "set", { { "key", aKey }, { "value", choices[index].first } } );
}


void FIRMWARE_PAGE::chooseFolder()
{
    const nlohmann::json folder = Object( m_overview, "folder" );
    wxString             start = W( Str( folder, "path" ) );

    if( !wxFileName::DirExists( start ) )
        start = wxFileName( W( Str( Object( m_overview, "source" ), "path" ) ) ).GetPath();

    wxDirDialog dialog( this, T( "Carpeta del firmware" ), start,
                        wxDD_DEFAULT_STYLE | wxDD_DIR_MUST_EXIST );

    if( dialog.ShowModal() != wxID_OK )
        return;

    setNote( m_chipSub, T( "Guardando…" ), THEME::Get().Muted() );
    send( "set", { { "key", "folder" }, { "value", U( dialog.GetPath() ) } } );
}


void FIRMWARE_PAGE::openFolder()
{
    const wxString path = W( Str( Object( m_overview, "folder" ), "path" ) );

    if( !path.IsEmpty() && wxFileName::DirExists( path ) )
        wxLaunchDefaultApplication( path );
}


void FIRMWARE_PAGE::togglePower()
{
    if( !m_session.empty() )
    {
        m_poll.Stop();
        send( "live_stop", { { "session", m_session } } );
        return;
    }

    if( m_running )
        return;

    m_running = true;
    setNote( m_runNote, T( "Compilando el código y subiéndolo a la placa simulada…" ), THEME::Get().Muted() );
    showButtons();
    send( "live_start" );
}


void FIRMWARE_PAGE::toggleDevice()
{
    if( !m_session.empty() )
    {
        if( !m_device.empty() )
        {
            m_poll.Stop();
            send( "live_stop", { { "session", m_session } } );
        }

        return;
    }

    const nlohmann::json devices = Array( m_overview, "devices" );

    if( m_running || devices.empty() || Str( Object( m_overview, "folder" ), "kind" ).empty() )
        return;

    // Grabar borra lo que la placa tenía: siempre se elige en cuál, también si solo hay una.
    std::vector<CHOICE> rows;

    for( const nlohmann::json& one : devices )
        rows.push_back( { T( "Grabar en " ) + W( Str( one, "text" ) ) + wxS( " · " ) + W( Str( one, "port" ) ),
                          T( "Sustituye el programa que tenga" ) } );

    if( const int picked = PickChoice( m_flash, rows, -1, m_flash ); picked >= 0 )
        flashOn( Str( devices[picked], "port" ) );
}


void FIRMWARE_PAGE::flashOn( const std::string& aPort )
{
    m_running = true;
    m_device = aPort;
    setNote( m_runNote, T( "Preparando…" ), THEME::Get().Muted() );
    showButtons();
    send( "device_start", { { "port", aPort } } );
}


void FIRMWARE_PAGE::openPage()
{
    if( !m_pageUrl.empty() )
        wxLaunchDefaultBrowser( W( m_pageUrl ) );
}


void FIRMWARE_PAGE::askAssistant()
{
    const nlohmann::json mcu = Object( m_overview, "mcu" );

    if( !OnAskAssistant || mcu.empty() )
        return;

    // Si no se puede subir, la pregunta es qué cablear.
    std::vector<std::string> problems;
    const nlohmann::json     upload = Object( m_overview, "upload" );

    if( !upload.empty() && !Bool( upload, "ok" ) )
    {
        problems = Strings( upload, "problems" );

        for( const nlohmann::json& path : Array( upload, "paths" ) )
        {
            for( const std::string& p : Strings( path, "problems" ) )
                problems.push_back( p );
        }
    }

    OnAskAssistant( W( AskAboutFirmware( Str( mcu, "ref" ),
                                         Str( Object( m_overview, "target" ), "name" ),
                                         Str( Object( m_overview, "folder" ), "shown" ),
                                         problems ) ) );
}


void FIRMWARE_PAGE::setNote( wxStaticText* aLabel, const wxString& aText,
                             const wxColour& aColour )
{
    if( aLabel == m_runNote )
        m_runHint = false;

    aLabel->SetForegroundColour( aColour );
    wrap( aLabel, aText, aLabel->GetParent() );
}


void FIRMWARE_PAGE::wrap( wxStaticText* aLabel, const wxString& aText, wxWindow* aColumn )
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
