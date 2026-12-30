/*
 * KiCad AI - paneles nativos de IA para KiCad
 * Copyright (C) 2026 Niko Vanetti y colaboradores
 * SPDX-License-Identifier: GPL-3.0-or-later
 */

#include "ai_libraries_window.h"

#include "ai_choice_menu.h"
#include "ai_dock_logic.h"
#include "ai_dock_theme.h"
#include "ai_tools_panel.h"

#include <algorithm>
#include <map>
#include <thread>
#include <utility>

#include <bitmaps.h>
#include <eda_base_frame.h>
#include <kiway.h>
#include <libraries/library_manager.h>
#include <libraries/online_libraries.h>
#include <mail_type.h>
#include <pgm_base.h>
#include <tool/action_menu.h>
#include <tool/actions.h>
#include <tool/tool_manager.h>

#include <wx/dcbuffer.h>
#include <wx/frame.h>
#include <wx/graphics.h>
#include <wx/sizer.h>
#include <wx/stattext.h>
#include <wx/textctrl.h>

namespace AI_DOCK
{

namespace
{

constexpr int  LIBRARIES_ID = 29348;
const wxString WINDOW_NAME = wxS( "KiCadAI_Libraries" );

struct KIND_NAME
{
    const char* id;
    const char* one;
    const char* many;
};

const KIND_NAME KIND_NAMES[] = { { "symbols", "símbolo", "símbolos" },
                                 { "footprints", "huella", "huellas" },
                                 { "models", "modelo 3D", "modelos 3D" } };


std::string Str( const nlohmann::json& aJson, const char* aKey )
{
    auto it = aJson.find( aKey );
    return it != aJson.end() && it->is_string() ? it->get<std::string>() : std::string();
}


double Num( const nlohmann::json& aJson, const char* aKey )
{
    auto it = aJson.find( aKey );
    return it != aJson.end() && it->is_number() ? it->get<double>() : 0.0;
}


wxString W( const nlohmann::json& aJson, const char* aKey )
{
    return wxString::FromUTF8( Str( aJson, aKey ) );
}


wxString Size( double aBytes )
{
    const double mb = aBytes / 1e6;
    wxString     text;

    if( mb < 0.1 )
        return wxString::Format( wxS( "%.0f KB" ), std::max( 1.0, aBytes / 1e3 ) );

    text = mb >= 1000 ? wxString::Format( wxS( "%.1f GB" ), mb / 1000 )
                      : wxString::Format( mb < 10 ? wxS( "%.1f MB" ) : wxS( "%.0f MB" ), mb );
    text.Replace( wxS( "." ), wxS( "," ) );
    return text;
}


/// «85 símbolos · 69 huellas · 18 modelos 3D»
wxString Counts( const nlohmann::json& aCounts )
{
    wxString out;

    for( const KIND_NAME& kind : KIND_NAMES )
    {
        const long long count = static_cast<long long>( Num( aCounts, kind.id ) );

        if( !count )
            continue;

        out += ( out.IsEmpty() ? wxString() : wxString( T( " · " ) ) ) + wxString::FromUTF8( GroupThousands( count ) )
               + wxS( " " ) + T( count == 1 ? kind.one : kind.many );
    }

    return out;
}


wxString KeepText( int aDays )
{
    return aDays == 0 ? T( "Nunca se borra" ) : aDays == 15 ? T( "15 días" ) : T( "1 mes" );
}


std::map<const wxWindow*, EDA_BASE_FRAME*>& Bound()
{
    static std::map<const wxWindow*, EDA_BASE_FRAME*> frames;
    return frames;
}


void OpenLibraries( EDA_BASE_FRAME* aFrame )
{
    wxFrame* frame = dynamic_cast<wxFrame*>( wxWindow::FindWindowByName( WINDOW_NAME ) );

    if( !frame )
    {
        THEME::Refresh();
        frame = new wxFrame( aFrame, wxID_ANY, T( "Bibliotecas" ), wxDefaultPosition, wxDefaultSize,
                             wxDEFAULT_FRAME_STYLE | wxFRAME_FLOAT_ON_PARENT, WINDOW_NAME );
        frame->SetBackgroundColour( THEME::Get().Well() );
        frame->SetIcons( KiBitmapBundle( BITMAPS::library ).GetIcon( frame->FromDIP( wxSize( 32, 32 ) ) ) );
        wxBoxSizer* all = new wxBoxSizer( wxVERTICAL );
        all->Add( new LIBRARIES_PAGE( frame, aFrame ), 1, wxEXPAND );
        frame->SetSizer( all );
        frame->SetMinSize( frame->FromDIP( wxSize( 720, 460 ) ) );
        frame->SetSize( frame->FromDIP( wxSize( 980, 660 ) ) );
        frame->CentreOnParent();
        frame->Bind( wxEVT_CHAR_HOOK,
                     [frame]( wxKeyEvent& aEvent )
                     {
                         if( aEvent.GetKeyCode() == WXK_ESCAPE )
                             frame->Close();
                         else
                             aEvent.Skip();
                     } );
    }

    if( frame->IsIconized() )
        frame->Restore();

    frame->Show();
    frame->Raise();
}

} // namespace


void AddLibrariesToMenu( ACTION_MENU* aMenu, EDA_BASE_FRAME* aFrame )
{
    aMenu->Add( T( "Bibliotecas…" ), T( "Todas en línea: ver qué trae cada una y cuáles guardar en este equipo" ),
                LIBRARIES_ID, BITMAPS::library );

    if( aFrame->IsType( KICAD_MAIN_FRAME_T ) )
    {
        aMenu->Add( T( "Permisos de la IA…" ), T( "Si pregunta antes de escribir en tus carpetas o en tu GitHub" ), PERMITS_ID,
                    BITMAPS::locked );
    }

    // El menú se rehace a menudo; la orden se atiende una sola vez.
    if( !Bound().emplace( aFrame, aFrame ).second )
        return;

    aFrame->Bind( wxEVT_MENU, [aFrame]( wxCommandEvent& ) { OpenLibraries( aFrame ); }, LIBRARIES_ID );
    aFrame->Bind( wxEVT_DESTROY,
                  [aFrame]( wxWindowDestroyEvent& aEvent )
                  {
                      if( aEvent.GetEventObject() == aFrame )
                          Bound().erase( aFrame );

                      aEvent.Skip();
                  } );
}


void CleanLibraries()
{
    if( ONLINE_LIBS::Active() )
        std::thread( []() { ONLINE_LIBS::Clean(); } ).detach();
}


/// Cuánto va de la descarga.
class LIBRARIES_PAGE::BAR : public wxWindow
{
public:
    explicit BAR( wxWindow* aParent ) :
            wxWindow( aParent, wxID_ANY, wxDefaultPosition, wxDefaultSize, wxBORDER_NONE | wxFULL_REPAINT_ON_RESIZE )
    {
        SetBackgroundStyle( wxBG_STYLE_PAINT );
        SetMinSize( FromDIP( wxSize( 160, 6 ) ) );
        Bind( wxEVT_PAINT, &BAR::onPaint, this );
    }

    void SetPart( double aPart )
    {
        m_part = std::clamp( aPart, 0.0, 1.0 );
        Refresh();
    }

private:
    void onPaint( wxPaintEvent& )
    {
        wxAutoBufferedPaintDC dc( this );
        const THEME&          theme = THEME::Get();
        const wxSize          size = GetClientSize();
        dc.SetBackground( wxBrush( GetParent()->GetBackgroundColour() ) );
        dc.Clear();

        if( std::unique_ptr<wxGraphicsContext> gc{ wxGraphicsContext::Create( dc ) } )
        {
            gc->SetPen( *wxTRANSPARENT_PEN );
            gc->SetBrush( wxBrush( theme.Bg3() ) );
            gc->DrawRoundedRectangle( 0, 0, size.x, size.y, size.y / 2.0 );
            gc->SetBrush( wxBrush( theme.Accent() ) );
            gc->DrawRoundedRectangle( 0, 0, std::max<double>( size.y, size.x * m_part ), size.y, size.y / 2.0 );
        }
    }

    double m_part = 0;
};


LIBRARIES_PAGE::LIBRARIES_PAGE( wxWindow* aParent, EDA_BASE_FRAME* aFrame ) :
        wxPanel( aParent, wxID_ANY ),
        m_frame( aFrame ),
        m_engine( std::make_unique<AI_ENGINE>() ),
        m_alive( std::make_shared<bool>( true ) )
{
    const THEME& theme = THEME::Get();
    SetBackgroundColour( theme.Well() );

    wxBoxSizer* columns = new wxBoxSizer( wxHORIZONTAL );
    columns->Add( buildList(), 5, wxEXPAND | wxRIGHT, FromDIP( CARD_GAP ) );
    columns->Add( buildContents(), 6, wxEXPAND );

    m_note = MakeLabel( this, wxEmptyString, theme.Muted(), theme.SmallFont() );
    m_bar = new BAR( this );
    m_cancel = new FLAT_BUTTON( this, wxID_ANY, T( "Cancelar" ), FLAT_BUTTON::KIND::GHOST );
    m_bar->Hide();
    m_cancel->Hide();

    wxBoxSizer* foot = new wxBoxSizer( wxHORIZONTAL );
    foot->Add( m_note, 1, wxALIGN_CENTER_VERTICAL );
    foot->Add( m_bar, 1, wxALIGN_CENTER_VERTICAL | wxLEFT, FromDIP( 12 ) );
    foot->Add( m_cancel, 0, wxALIGN_CENTER_VERTICAL | wxLEFT, FromDIP( 8 ) );
    foot->SetMinSize( FromDIP( wxSize( 10, 30 ) ) );

    wxBoxSizer* all = new wxBoxSizer( wxVERTICAL );
    all->Add( buildHead(), 0, wxEXPAND | wxLEFT | wxRIGHT | wxTOP, FromDIP( 16 ) );
    all->Add( columns, 1, wxEXPAND | wxLEFT | wxRIGHT | wxTOP, FromDIP( 14 ) );
    all->Add( foot, 0, wxEXPAND | wxLEFT | wxRIGHT | wxTOP | wxBOTTOM, FromDIP( 14 ) );
    SetSizer( all );

    m_tick.SetOwner( this, 1 );
    m_typing.SetOwner( this, 2 );
    m_rest.SetOwner( this, 3 );
    Bind( wxEVT_TIMER, [this]( wxTimerEvent& ) { onTick(); }, 1 );
    Bind( wxEVT_TIMER, [this]( wxTimerEvent& ) { browse(); }, 2 );
    Bind( wxEVT_TIMER, [this]( wxTimerEvent& ) { m_engine->Stop(); }, 3 );
    m_cancel->Bind( wxEVT_BUTTON,
                    [this]( wxCommandEvent& )
                    {
                        m_cancel->Enable( false );
                        send( "cancel" );
                    } );

    showKeep();
    showPicked();
    m_tick.Start( 200 );
    browse();
}


LIBRARIES_PAGE::~LIBRARIES_PAGE()
{
    *m_alive = false;
}


wxSizer* LIBRARIES_PAGE::buildHead()
{
    const THEME&  theme = THEME::Get();
    wxStaticText* title = MakeLabel( this, T( "Bibliotecas" ), theme.Text(), theme.BoldFont().Scaled( 1.5f ) );
    wxStaticText* about = MakeLabel( this, T( "Están todas en línea. Lo que uses se descarga solo y se guarda en este equipo." ),
                                     theme.Muted(), theme.Font() );
    m_keep = new FLAT_BUTTON( this, wxID_ANY, wxEmptyString, FLAT_BUTTON::KIND::SECONDARY, ICON::NONE, ICON::CHEVRON_DOWN );
    m_keep->SetToolTip( T( "Cuánto se queda en este equipo una biblioteca que ya no usas" ) );
    m_more = new FLAT_BUTTON( this, wxID_ANY, wxEmptyString, FLAT_BUTTON::KIND::GHOST, ICON::MORE );
    m_more->SetSquare( 30 );
    m_more->SetToolTip( T( "Más opciones" ) );

    wxBoxSizer* words = new wxBoxSizer( wxVERTICAL );
    words->Add( title, 0 );
    words->Add( about, 0, wxTOP, FromDIP( 2 ) );

    wxBoxSizer* row = new wxBoxSizer( wxHORIZONTAL );
    row->Add( words, 1, wxALIGN_CENTER_VERTICAL );
    row->Add( m_keep, 0, wxALIGN_CENTER_VERTICAL | wxLEFT, FromDIP( 12 ) );
    row->Add( m_more, 0, wxALIGN_CENTER_VERTICAL | wxLEFT, FromDIP( 4 ) );

    m_keep->Bind( wxEVT_BUTTON, [this]( wxCommandEvent& ) { chooseKeep(); } );
    m_more->Bind( wxEVT_BUTTON, [this]( wxCommandEvent& ) { more(); } );
    return row;
}


wxWindow* LIBRARIES_PAGE::buildList()
{
    CARD* card = new CARD( this, wxEmptyString, FromDIP( 300 ), 12 );
    m_search = new TEXT_BOX( card, T( "Buscar: espressif, usb c, resistencia…" ), false );
    m_where = new TAB_STRIP( card, wxID_ANY, { T( "Todas" ), T( "En este equipo" ) }, TAB_STRIP::STYLE::SEGMENTS );
    m_list = new ROW_LIST( card, wxEmptyString );
    m_list->SetMinSize( FromDIP( wxSize( 200, 160 ) ) );
    m_all = new FLAT_BUTTON( card, wxID_ANY, wxEmptyString, FLAT_BUTTON::KIND::GHOST, ICON::ARROW_DOWN );
    m_all->Hide();

    wxSizer* body = card->Body();
    body->Add( m_search, 0, wxEXPAND );
    body->Add( m_where, 0, wxEXPAND | wxTOP, FromDIP( 8 ) );
    body->Add( m_list, 1, wxEXPAND | wxTOP, FromDIP( 10 ) );
    body->Add( m_all, 0, wxTOP, FromDIP( 8 ) );

    m_search->GetTextCtrl()->Bind( wxEVT_TEXT,
                                   [this]( wxCommandEvent& aEvent )
                                   {
                                       aEvent.Skip();
                                       m_typing.StartOnce( 250 );
                                   } );
    m_where->Bind( wxEVT_CHOICE,
                   [this]( wxCommandEvent& )
                   {
                       m_list->ScrollToTop();
                       browse();
                   } );
    m_list->OnRowClicked = [this]( int aRow ) { pick( aRow ); };
    m_all->Bind( wxEVT_BUTTON,
                 [this]( wxCommandEvent& )
                 {
                     nlohmann::json ids = nlohmann::json::array();

                     for( const nlohmann::json& row : m_rows )
                     {
                         if( Num( row, "missing" ) > 0 )
                             ids.push_back( Str( row, "id" ) );
                     }

                     download( ids );
                 } );
    return card;
}


wxWindow* LIBRARIES_PAGE::buildContents()
{
    const THEME& theme = THEME::Get();
    CARD*        card = new CARD( this, wxEmptyString, FromDIP( 320 ), 14 );
    m_name = MakeLabel( card, wxEmptyString, theme.Text(), theme.BoldFont().Scaled( 1.25f ) );
    m_about = MakeLabel( card, wxEmptyString, theme.Muted(), theme.Font() );
    m_state = MakeLabel( card, wxEmptyString, theme.Dim(), theme.SmallFont() );
    m_items = new ROW_LIST( card, wxEmptyString );
    m_items->SetMinSize( FromDIP( wxSize( 200, 160 ) ) );
    m_download = new FLAT_BUTTON( card, wxID_ANY, T( "Descargar" ), FLAT_BUTTON::KIND::PRIMARY );
    m_remove = new FLAT_BUTTON( card, wxID_ANY, T( "Quitar de este equipo" ), FLAT_BUTTON::KIND::GHOST, ICON::TRASH );

    wxBoxSizer* buttons = new wxBoxSizer( wxHORIZONTAL );
    buttons->Add( m_download, 0, wxRIGHT, FromDIP( 8 ) );
    buttons->Add( m_remove, 0 );

    wxSizer* body = card->Body();
    body->Add( m_name, 0, wxEXPAND );
    body->Add( m_about, 0, wxEXPAND | wxTOP, FromDIP( 2 ) );
    body->Add( m_items, 1, wxEXPAND | wxTOP, FromDIP( 12 ) );
    body->Add( m_state, 0, wxEXPAND | wxTOP, FromDIP( 10 ) );
    body->Add( buttons, 0, wxTOP, FromDIP( 8 ) );

    m_download->Bind( wxEVT_BUTTON, [this]( wxCommandEvent& ) { download( { m_picked } ); } );
    m_remove->Bind( wxEVT_BUTTON, [this]( wxCommandEvent& ) { removePicked(); } );

    card->Bind( wxEVT_SIZE,
                [this]( wxSizeEvent& aEvent )
                {
                    aEvent.Skip();
                    CallAfter( [this]() { showPicked(); } );
                } );
    return card;
}


// ---------------------------------------------------------------- el motor

void LIBRARIES_PAGE::send( const std::string& aAction, nlohmann::json aArgs )
{
    aArgs["cmd"] = "libraries";
    aArgs["action"] = aAction;

    // Al escribir se piden varias seguidas: solo vale la última.
    int*      latest = aAction == "browse" ? &m_browseSeq : aAction == "contents" ? &m_contentsSeq : nullptr;
    const int seq = latest ? ++*latest : 0;
    m_rest.StartOnce( 30000 );

    m_engine->Request( std::move( aArgs ),
                       [this, alive = std::weak_ptr<bool>( m_alive ), aAction, latest, seq]( const nlohmann::json& aEvent )
                       {
                           const std::shared_ptr<bool> here = alive.lock();

                           if( here && *here && ( !latest || *latest == seq ) )
                               onReply( aAction, aEvent );
                       } );
}


void LIBRARIES_PAGE::onReply( const std::string& aAction, const nlohmann::json& aEvent )
{
    if( aAction == "state" )
        m_asked = false;

    if( Str( aEvent, "type" ) == "error" )
    {
        const wxString why = W( aEvent, "text" );

        if( aAction == "browse" )
            m_loading = false;

        if( aAction == "contents" )
        {
            m_reading = false;
            m_items->SetEmptyText( T( "No se pudo leer. Revisa tu conexión a internet y vuelve a elegirla." ) );
        }
        else if( aAction == "state" || aAction == "download" )
        {
            onState( { { "running", false }, { "error", std::string( why.ToUTF8() ) } } );
        }

        if( aAction != "contents" )
            note( why, true );

        return;
    }

    if( aAction == "browse" )
    {
        showRows( aEvent );
    }
    else if( aAction == "contents" )
    {
        showContents( aEvent );
    }
    else if( aAction == "download" || aAction == "state" || aAction == "cancel" )
    {
        onState( aEvent );
    }
    else if( aAction == "remove" || aAction == "clean" )
    {
        if( const auto gone = aEvent.find( "gone" ); gone != aEvent.end() && !gone->empty() )
            reloadTables();

        browse();
    }
    else if( aAction == "keep" )
    {
        m_days = static_cast<int>( Num( aEvent, "keep" ) );
        showKeep();
        showPicked();
    }
}


void LIBRARIES_PAGE::onTick()
{
    // Los puntos que se mueven mientras llega la respuesta.
    const wxString dots( wxS( '.' ), 1 + ( ++m_dots / 2 ) % 3 );

    if( m_loading && m_rows.empty() )
        m_list->SetEmptyText( T( "Cargando bibliotecas" ) + dots );

    if( m_reading )
        m_items->SetEmptyText( T( "Mirando qué contiene" ) + dots );

    if( m_running && !m_asked && ++m_sinceState >= 2 )
    {
        m_sinceState = 0;
        m_asked = true;
        send( "state" );
    }
}


// ---------------------------------------------------------------- la lista

void LIBRARIES_PAGE::browse()
{
    m_loading = true;
    send( "browse", { { "query", std::string( m_search->GetValue().ToUTF8() ) }, { "here", m_where->GetSelection() == 1 } } );
}


void LIBRARIES_PAGE::showRows( const nlohmann::json& aEvent )
{
    const THEME& theme = THEME::Get();
    m_loading = false;
    m_rows = aEvent.value( "rows", nlohmann::json::array() );
    m_days = static_cast<int>( Num( aEvent, "keep" ) );
    showKeep();

    std::vector<ROW_LIST::ROW> rows;
    double                     missing = 0;
    int                        lacking = 0;

    for( const nlohmann::json& row : m_rows )
    {
        const std::string state = Str( row, "state" );
        const int         hits = static_cast<int>( Num( row, "hits" ) );
        ROW_LIST::ROW     out;
        out.colour = state == "kept" ? theme.Ok() : state == "used" ? theme.Accent() : theme.Bg3();
        out.text = W( row, "name" );
        out.detail = hits ? wxString::Format( hits == 1 ? T( "%d coincide" ) : T( "%d coinciden" ), hits )
                          : Counts( row.value( "counts", nlohmann::json::object() ) );

        if( out.detail.IsEmpty() )
            out.detail = W( row, "about" );

        out.aside = state == "kept" ? T( "Descargada" ) : state == "used" ? T( "En uso" ) : Size( Num( row, "size" ) );
        rows.push_back( std::move( out ) );

        if( Num( row, "missing" ) > 0 )
        {
            missing += Num( row, "missing" );
            ++lacking;
        }
    }

    m_list->SetEmptyText( !aEvent.value( "active", true )
                                  ? T( "Esta instalación trae las bibliotecas dentro: no hay nada que descargar." )
                          : m_where->GetSelection() == 1
                                  ? T( "Aún no hay ninguna en este equipo. Se guardan solas al usarlas." )
                                  : T( "Ninguna biblioteca tiene eso." ) );
    m_list->SetRows( std::move( rows ) );
    m_all->SetLabel( wxString::Format( lacking == 1 ? T( "Descargar %d · %s" ) : T( "Descargar las %d · %s" ), lacking,
                                       Size( missing ) ) );
    m_all->Show( lacking > 0 );
    m_all->Enable( !m_running );
    m_all->GetParent()->Layout();

    if( !m_running && ( m_note->GetForegroundColour() != theme.Error() || m_note->GetLabel().IsEmpty() ) )
    {
        const double disk = Num( aEvent, "disk" );
        note( disk > 0 ? wxString::Format( T( "Ocupan %s en este equipo; todas serían %s." ), Size( disk ),
                                           Size( Num( aEvent, "all" ) ) )
                       : wxString() );
    }

    int at = -1;

    for( int i = 0; i < static_cast<int>( m_rows.size() ); ++i )
    {
        if( Str( m_rows[i], "id" ) == m_picked )
            at = i;
    }

    pick( at < 0 ? 0 : at );
}


void LIBRARIES_PAGE::pick( int aRow )
{
    if( aRow < 0 || aRow >= static_cast<int>( m_rows.size() ) )
    {
        m_picked.clear();
        ++m_contentsSeq;
        m_reading = false;
        m_items->SetEmptyText( wxEmptyString );
        m_items->SetRows( {} );
        showPicked();
        return;
    }

    if( std::exchange( m_picked, Str( m_rows[aRow], "id" ) ) != m_picked )
    {
        m_items->SetRows( {} );
        m_items->ScrollToTop();
        m_reading = true;
    }

    m_list->SetSelected( aRow );
    showPicked();
    send( "contents", { { "library", m_picked }, { "query", std::string( m_search->GetValue().ToUTF8() ) } } );
}


// ---------------------------------------------------------------- lo que contiene

void LIBRARIES_PAGE::showPicked()
{
    const nlohmann::json* row = nullptr;

    for( const nlohmann::json& one : m_rows )
    {
        if( Str( one, "id" ) == m_picked )
            row = &one;
    }

    const std::string state = row ? Str( *row, "state" ) : std::string();
    const int         width = ColumnTextWidth( m_name->GetParent() );
    wxString          about, now;

    if( row )
    {
        about = W( *row, "about" );
        const wxString counts = Counts( row->value( "counts", nlohmann::json::object() ) );

        if( !counts.IsEmpty() )
            about += ( about.IsEmpty() ? wxString() : wxString( wxS( "\n" ) ) ) + counts;

        if( state == "kept" )
            now = T( "Descargada: funciona sin internet y se queda hasta que la quites." );
        else if( state == "used" )
            now = m_days ? wxString::Format( T( "Llegó al usarla. Se borra sola %d días después de la última vez." ), m_days )
                         : T( "Llegó al usarla y se queda en este equipo." );
        else if( m_picked.starts_with( "pack:" ) )
            now = T( "La publica el fabricante. Descárgala para usarla en tus esquemas y placas." );
        else
            now = T( "En línea: lo que uses de aquí se descarga solo. Descárgala entera para trabajar sin internet." );
    }

    SetWrappedLabel( m_name, row ? W( *row, "name" ) : wxString(), width );
    SetWrappedLabel( m_about, about, width );
    SetWrappedLabel( m_state, now, width );

    const double missing = row ? Num( *row, "missing" ) : 0;
    m_download->SetLabel( wxString::Format( T( "Descargar · %s" ), Size( missing ) ) );
    m_download->Show( missing > 0 );
    m_download->Enable( !m_running );
    m_remove->Show( state == "kept" || state == "used" );
    m_remove->Enable( !m_running );
    m_name->GetParent()->Layout();
}


void LIBRARIES_PAGE::showContents( const nlohmann::json& aEvent )
{
    const THEME&               theme = THEME::Get();
    std::vector<ROW_LIST::ROW> rows;
    m_reading = false;

    for( const nlohmann::json& item : aEvent.value( "items", nlohmann::json::array() ) )
    {
        const std::string kind = Str( item, "kind" );
        ROW_LIST::ROW     row;
        row.text = W( item, "name" );
        row.detail = W( item, "about" );
        row.aside = kind == "symbols" ? T( "Símbolo" ) : kind == "footprints" ? T( "Huella" ) : T( "3D" );
        row.colour = kind == "symbols" ? theme.Accent() : kind == "footprints" ? theme.Channel1() : theme.Channel2();
        rows.push_back( std::move( row ) );
    }

    const long long total = static_cast<long long>( Num( aEvent, "total" ) );

    if( const long long rest = total - static_cast<long long>( rows.size() ); rest > 0 )
    {
        ROW_LIST::ROW row;
        row.text = wxString::Format( T( "y %s más; búscalas por su nombre" ), wxString::FromUTF8( GroupThousands( rest ) ) );
        row.dimmed = true;
        rows.push_back( std::move( row ) );
    }

    // Lo de un paquete no se sabe hasta leerlo en línea.
    for( nlohmann::json& row : m_rows )
    {
        if( Str( row, "id" ) == m_picked && row.value( "counts", nlohmann::json::object() ).empty() )
        {
            row["counts"] = aEvent.value( "counts", nlohmann::json::object() );
            showPicked();
        }
    }

    m_items->SetEmptyText( T( "Está vacía." ) );
    m_items->SetRows( std::move( rows ) );
}


// ---------------------------------------------------------------- descargar, quitar y guardar

void LIBRARIES_PAGE::download( const nlohmann::json& aIds )
{
    if( m_running || aIds.empty() )
        return;

    m_running = true;
    m_asked = true;             // contesta la propia orden
    m_all->Enable( false );
    m_download->Enable( false );
    m_remove->Enable( false );
    m_bar->SetPart( 0 );
    m_bar->Show();
    m_cancel->Enable();
    m_cancel->Show();
    note( T( "Empezando la descarga…" ) );
    send( "download", { { "ids", aIds } } );
}


void LIBRARIES_PAGE::onState( const nlohmann::json& aState )
{
    if( !m_running )
        return;

    m_asked = false;

    if( aState.value( "running", false ) )
    {
        const double done = Num( aState, "done" ), total = std::max( 1.0, Num( aState, "total" ) );
        m_bar->SetPart( done / total );
        note( wxString::Format( T( "Descargando %s · %s de %s" ), W( aState, "name" ), Size( done ), Size( total ) ) );
        return;
    }

    m_running = false;
    m_bar->Hide();
    m_cancel->Hide();

    if( const auto tables = aState.find( "tables" ); tables != aState.end() && !tables->empty() )
        reloadTables();

    if( const wxString why = W( aState, "error" ); why.IsEmpty() )
        note( wxEmptyString );
    else
        note( why, true );

    browse();
}


void LIBRARIES_PAGE::removePicked()
{
    if( m_running || m_picked.empty() )
        return;

    m_remove->Enable( false );
    send( "remove", { { "ids", { m_picked } } } );
}


void LIBRARIES_PAGE::showKeep()
{
    m_keep->SetLabel( m_days ? wxString::Format( T( "Lo que no uses se borra en %s" ), KeepText( m_days ) )
                             : T( "Lo que uses nunca se borra" ) );
    Layout();
}


void LIBRARIES_PAGE::chooseKeep()
{
    static const int DAYS[] = { 15, 30, 0 };
    int              now = 1;
    std::vector<CHOICE> choices;

    for( int i = 0; i < 3; ++i )
    {
        choices.push_back( { KeepText( DAYS[i] ), DAYS[i] ? T( "Desde la última vez que la usaste; vuelve sola si la necesitas" )
                                                          : T( "Todo lo que uses se queda en este equipo" ) } );

        if( DAYS[i] == m_days )
            now = i;
    }

    ShowChoices( m_keep, std::move( choices ), now, [this]( int aPick ) { send( "keep", { { "days", DAYS[aPick] } } ); },
                 T( "Borrar lo que no uses" ) );
}


void LIBRARIES_PAGE::more()
{
    std::vector<CHOICE> choices = { { T( "Borrar ahora lo que llegó al usarlo" ), T( "Se queda lo que descargaste a propósito" ), ICON::TRASH },
                                    { T( "Tabla de símbolos" ), T( "Añadir bibliotecas tuyas o de otros" ), ICON::SHEETS },
                                    { T( "Tabla de huellas" ), wxEmptyString, ICON::SHEETS },
                                    { T( "Tabla de bloques de diseño" ), wxEmptyString, ICON::BLOCKS } };
    choices[0].enabled = !m_running;
    choices[1].line = true;

    ShowChoices( m_more, std::move( choices ), -1,
                 [this]( int aPick )
                 {
                     if( aPick == 0 )
                     {
                         send( "clean" );
                         return;
                     }

                     static const TOOL_ACTION* TABLES[] = { &ACTIONS::showSymbolLibTable, &ACTIONS::showFootprintLibTable,
                                                            &ACTIONS::showDesignBlockLibTable };

                     if( TOOL_MANAGER* tools = m_frame->GetToolManager() )
                         tools->RunAction( *TABLES[aPick - 1] );
                 } );
}


void LIBRARIES_PAGE::reloadTables()
{
    Pgm().GetLibraryManager().LoadGlobalTables( { LIBRARY_TABLE_TYPE::SYMBOL, LIBRARY_TABLE_TYPE::FOOTPRINT } );

    std::string payload;

    for( const FRAME_T frame : { FRAME_SCH, FRAME_SCH_SYMBOL_EDITOR, FRAME_SCH_VIEWER, FRAME_FOOTPRINT_EDITOR, FRAME_FOOTPRINT_VIEWER } )
        m_frame->Kiway().ExpressMail( frame, MAIL_RELOAD_LIB, payload );
}


void LIBRARIES_PAGE::note( const wxString& aText, bool aError )
{
    const THEME& theme = THEME::Get();
    m_note->SetForegroundColour( aError ? theme.Error() : theme.Muted() );
    m_note->SetLabel( aText );
    m_note->Refresh();
    Layout();
}

} // namespace AI_DOCK
