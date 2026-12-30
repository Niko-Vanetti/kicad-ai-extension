/*
 * KiCad AI - paneles nativos de IA para KiCad
 * Copyright (C) 2026 Niko Vanetti y colaboradores
 * SPDX-License-Identifier: GPL-3.0-or-later
 */

#include "ai_tabs.h"

#include "ai_dock_theme.h"
#include "ai_dock_widgets.h"
#include "ai_chat_panel.h"
#include "ai_opening.h"
#include "ai_result_view.h"

#include <eda_base_frame.h>
#include <kiway.h>
#include <kiway_player.h>
#include <paths.h>
#include <project.h>

#include <algorithm>
#include <cmath>

#include <wx/dcbuffer.h>
#include <wx/dir.h>
#include <wx/ffile.h>
#include <wx/filename.h>
#include <wx/graphics.h>
#include <wx/log.h>
#include <wx/msgdlg.h>
#include <wx/process.h>
#include <wx/stdpaths.h>
#include <wx/utils.h>
#include <wx/wupdlock.h>

#ifdef __WXMSW__
#include <wx/msw/wrapwin.h>
#endif

namespace AI_DOCK
{

bool SamePath( const std::string& aOne, const std::string& aOther )
{
    if( aOne == aOther )
        return true;

    static std::map<std::string, wxString> s_full;

    auto full = [&]( const std::string& aPath ) -> const wxString&
    {
        auto [it, isNew] = s_full.try_emplace( aPath );

        if( isNew )
        {
            wxFileName fn( wxString::FromUTF8( aPath ) );
            fn.Normalize( wxPATH_NORM_DOTS | wxPATH_NORM_ABSOLUTE | wxPATH_NORM_LONG | wxPATH_NORM_TILDE );
            it->second = wxFileName::IsCaseSensitive() ? fn.GetFullPath() : fn.GetFullPath().Lower();
        }

        return it->second;
    };

    return full( aOne ) == full( aOther );
}


namespace
{

using nlohmann::json;

constexpr int TICK_MS = 50;
constexpr int REST_TICKS = 2 * 60 * 1000 / TICK_MS;        ///< lo que aguanta escondido un KiCad que no hace falta
constexpr int MOST_AT_ONCE = 4;             ///< cada KiCad con su IA ocupa memoria
const char*   ARRIVE_ENV = "KICAD_AI_PESTANA";
TABS*         g_tabs = nullptr;


std::string U( const wxString& aText )
{
    return std::string( aText.ToUTF8() );
}


wxString SharedPath( const wxString& aName )
{
    wxFileName fn;
    fn.AssignDir( PATHS::GetUserSettingsPath() );
    fn.AppendDir( wxS( "kicad_ai_ventanas" ) );

    if( !fn.DirExists() )
        fn.Mkdir( wxS_DIR_DEFAULT, wxPATH_MKDIR_FULL );

    fn.SetFullName( aName );
    return fn.GetFullPath();
}


/// Un objeto vacío si no está o no se entiende.
json ReadShared( const wxString& aPath )
{
    wxLogNull hush;
    wxFFile   file;
    wxString  text;

    if( !wxFileName::FileExists( aPath ) || !file.Open( aPath, wxS( "rb" ) ) || !file.ReadAll( &text, wxConvUTF8 ) )
        return json::object();

    json out = json::parse( U( text ), nullptr, false );
    return out.is_object() ? out : json::object();
}


/// De una vez, para que nadie lea medio archivo.
void WriteShared( const wxString& aPath, const json& aData )
{
    wxLogNull      hush;
    const wxString draft = aPath + wxString::Format( wxS( ".%lu" ), wxGetProcessId() );

    if( wxFFile file( draft, wxS( "wb" ) ); file.IsOpened() )
        file.Write( wxString::FromUTF8( aData.dump( -1, ' ', false, json::error_handler_t::replace ) ), wxConvUTF8 );

    if( !wxRenameFile( draft, aPath, true ) )
        wxRemoveFile( draft );
}


bool Same( const std::string& aOne, const std::string& aOther )
{
    if( aOne.empty() || aOther.empty() )
        return aOne.empty() && aOther.empty();

    return SamePath( aOne, aOther );
}


wxString TabName( const std::string& aPath )
{
    return aPath.empty() ? T( "Chat nuevo" ) : wxFileName( wxString::FromUTF8( aPath ) ).GetName();
}

} // namespace


json Shared( const wxString& aName )
{
    return ReadShared( SharedPath( aName ) );
}


void KeepShared( const wxString& aName, const json& aData )
{
    WriteShared( SharedPath( aName ), aData );
}


TABS* TABS::Get()
{
    return g_tabs;
}


TABS::TABS( EDA_BASE_FRAME* aFrame, DRAWER aHands ) :
        m_frame( aFrame ),
        m_hands( std::move( aHands ) )
{
    g_tabs = this;

    if( wxString text; wxGetEnv( ARRIVE_ENV, &text ) )
    {
        wxUnsetEnv( ARRIVE_ENV );       // no es para lo que se lance desde aquí
        m_arrive = json::parse( U( text ), nullptr, false );
        m_empty = m_arrive.is_object() && m_arrive.value( "empty", false );
        m_spare = m_arrive.is_object() && m_arrive.value( "spare", false );
    }

    m_timer.SetOwner( this );
    Bind( wxEVT_TIMER,
          [this]( wxTimerEvent& )
          {
              // Cargar un proyecto o preguntar algo deja pasar eventos: una vuelta no entra en otra.
              if( m_ticking )
                  return;

              m_ticking = true;

              try
              {
                  tick();
              }
              catch( const std::exception& err )
              {
                  // Un archivo de ajustes estropeado no puede llenar la pantalla de avisos.
                  wxLogTrace( wxS( "KICAD_AI" ), wxS( "pestañas: %s" ), wxString::FromUTF8( err.what() ) );
              }

              m_ticking = false;
          },
          m_timer.GetId() );
    m_timer.Start( TICK_MS );
}


bool TABS::StartsHidden() const
{
    return m_arrive.is_object();
}


/// Existe y se pinta, pero Windows no la enseña: así entra ya dibujada, sin el destello blanco.
void TABS::cloak( bool aHide )
{
    m_cloaked = aHide;
    Veil( m_frame, aHide );
}


bool TABS::shown() const
{
    return m_frame->IsShown() && !m_cloaked;
}


TABS::~TABS()
{
    m_timer.Stop();
    g_tabs = nullptr;

    wxLogNull hush;
    wxRemoveFile( SharedPath( wxString::Format( wxS( "%lu.json" ), wxGetProcessId() ) ) );
}


std::string TABS::project() const
{
    const wxString file = m_frame->Prj().GetProjectFullName();
    return !file.IsEmpty() && wxFileName::FileExists( file ) ? U( file ) : std::string();
}


bool TABS::rests() const
{
    if( ManagerWorking() )
        return false;

    for( FRAME_T type : { FRAME_SCH, FRAME_PCB_EDITOR } )
    {
        if( KIWAY_PLAYER* player = m_frame->Kiway().Player( type, false ); player && player->IsShown() )
        {
            // El que abrió la IA sin enseñarlo no lo está usando nadie.
            if( !( Veiled( player ) || Nested( player ) ) || player->IsContentModified() )
                return false;
        }
    }

    return true;
}


std::vector<std::string> TABS::kept() const
{
    std::vector<std::string> out;

    const json               open = ReadShared( SharedPath( wxS( "abiertas.json" ) ) ).value( "open", json::array() );

    for( const json& path : open )
    {
        if( path.is_string() && wxFileName::FileExists( wxString::FromUTF8( path.get<std::string>() ) ) )
            out.push_back( path.get<std::string>() );
    }

    return out;
}


void TABS::keep( const std::vector<std::string>& aPaths ) const
{
    WriteShared( SharedPath( wxS( "abiertas.json" ) ), { { "open", aPaths } } );
}


json TABS::place() const
{
    const wxRect at = m_frame->GetRect();
    return { { "x", at.x }, { "y", at.y }, { "w", at.width }, { "h", at.height }, { "max", m_frame->IsMaximized() },
             { "photo", static_cast<long long>( reinterpret_cast<intptr_t>( m_frame->GetHandle() ) ) } };
}


void TABS::showAt( const json& aPlace )
{
    cloak( true );

    if( m_frame->IsIconized() )
        m_frame->Iconize( false );

    if( aPlace.value( "max", false ) )
    {
        // En la pantalla donde estaba la otra.
        if( !m_frame->IsMaximized() )
        {
            m_frame->Move( aPlace.value( "x", 0 ) + m_frame->FromDIP( 20 ), aPlace.value( "y", 0 ) + m_frame->FromDIP( 20 ) );
            m_frame->Maximize( true );
        }
    }
    else if( aPlace.value( "w", 0 ) > 0 )
    {
        if( m_frame->IsMaximized() )
            m_frame->Maximize( false );

        m_frame->SetSize( aPlace.value( "x", 0 ), aPlace.value( "y", 0 ), aPlace.value( "w", 0 ), aPlace.value( "h", 0 ) );
    }

    m_frame->Show( true );
    m_leaving = 0;
    m_closeAfter = false;
    m_fresh = false;
    m_photo = aPlace.value( "photo", 0LL );
    m_reveal = 3;       // unas vueltas para que se coloque y se pinte todo antes de verse
}


void TABS::look()
{
    const long        own = static_cast<long>( wxGetProcessId() );
    std::vector<PEER> now;
    wxArrayString     files;
    wxLogNull         hush;
    wxDir::GetAllFiles( wxFileName( SharedPath( wxS( "x" ) ) ).GetPath(), &files, wxS( "*.json" ), wxDIR_FILES );

    for( const wxString& file : files )
    {
        long pid = 0;

        if( !wxFileName( file ).GetName().ToLong( &pid ) || pid == own )
            continue;

        if( !wxProcess::Exists( static_cast<int>( pid ) ) )
        {
            wxRemoveFile( file );       // se cerró de golpe
            continue;
        }

        const json said = ReadShared( file );

        if( !said.empty() )
        {
            now.push_back( { pid, said.value( "project", "" ), said.value( "working", false ), said.value( "fresh", false ),
                             said.value( "visible", false ), said.value( "rests", false ) } );
        }
    }

    m_peers = std::move( now );
}


void TABS::tell()
{
    const json now = { { "project", project() }, { "working", ManagerWorking() }, { "fresh", m_fresh },
                       { "visible", shown() }, { "rests", rests() } };

    if( std::string text = now.dump( -1, ' ', false, json::error_handler_t::replace ); text != m_told )
    {
        m_told = text;
        WriteShared( SharedPath( wxString::Format( wxS( "%lu.json" ), wxGetProcessId() ) ), now );
    }
}


void TABS::obey()
{
    const wxString path = SharedPath( wxString::Format( wxS( "%lu.orden" ), wxGetProcessId() ) );

    if( !wxFileName::FileExists( path ) )
        return;

    const json order = ReadShared( path );
    wxRemoveFile( path );

    if( order.empty() )
        return;

    if( order.value( "close", false ) )
    {
        m_frame->Close();
        return;
    }

    if( order.contains( "project" ) && rests() )
        load( order.value( "project", "" ) );

    showAt( order.value( "place", json::object() ) );
}


void TABS::gather()
{
    std::vector<PROJECT_TAB>       all;
    const bool                     going = m_leaving || m_loading;
    const std::string              own = project();
    const long                     pid = static_cast<long>( wxGetProcessId() );
    const std::vector<std::string> paths = kept();

    auto add = [&]( const std::string& aPath )
    {
        PROJECT_TAB tab;
        tab.path = aPath;

        if( Same( aPath, own ) )
        {
            tab.pid = pid;
            tab.state = ManagerWorking() ? PROJECT_TAB::STATE::WORKING : PROJECT_TAB::STATE::OPEN;
        }
        else
        {
            for( const PEER& peer : m_peers )
            {
                if( Same( peer.project, aPath ) )
                {
                    tab.pid = peer.pid;
                    tab.state = peer.working ? PROJECT_TAB::STATE::WORKING
                                : peer.fresh ? PROJECT_TAB::STATE::FRESH : PROJECT_TAB::STATE::OPEN;
                }
            }
        }

        // Al pulsar una se marca ya, aunque su ventana tarde un momento.
        tab.current = Same( aPath, going ? m_going : own );
        all.push_back( tab );
    };

    auto has = [&]( const std::string& aPath )
    {
        return std::any_of( all.begin(), all.end(), [&]( const PROJECT_TAB& aTab ) { return Same( aTab.path, aPath ); } );
    };

    for( const std::string& path : paths )
        add( path );

    // Lo que está trabajando sale aunque se quitara su pestaña, y lo de aquí siempre.
    for( const PEER& peer : m_peers )
    {
        if( !has( peer.project ) && ( peer.working || ( peer.project.empty() && peer.fresh ) ) )
            add( peer.project );
    }

    if( !has( own ) && shown() )
        add( own );

    if( going && !has( m_going ) )
        add( m_going );

    m_all = std::move( all );
}


void TABS::tick()
{
    if( m_frame->IsBeingDeleted() || ( !m_seen && !m_frame->IsShown() && !StartsHidden() ) )
        return;

    if( !m_seen )
    {
        m_seen = true;

        if( m_empty )
            load( std::string() );

        if( m_arrive.is_object() && !m_spare )
            showAt( m_arrive );

        m_arrive = json();
    }

    if( m_reveal > 0 && --m_reveal == 0 )
    {
        // Lo del otro KiCad se queda encima un momento y se desvanece.
        if( m_photo )
        {
            m_fade = std::make_unique<FADE>( m_frame, wxRect( m_frame->ClientToScreen( wxPoint( 0, 0 ) ), m_frame->GetClientSize() ),
                                             reinterpret_cast<void*>( static_cast<intptr_t>( std::exchange( m_photo, 0 ) ) ) );
            m_fading = 2;
        }

        cloak( false );
        m_frame->Raise();
        tell();
    }

    if( m_fading > 0 && --m_fading == 0 )
        m_fade.reset();

    const std::string now = project();

    if( now != m_last )
    {
        m_last = now;

        if( std::vector<std::string> paths = kept(); !now.empty()
                && std::none_of( paths.begin(), paths.end(), [&]( const std::string& p ) { return Same( p, now ); } ) )
        {
            paths.push_back( now );
            keep( paths );
        }
    }

    if( m_wasWorking && !ManagerWorking() && !shown() )
        m_fresh = true;

    if( shown() )
        m_fresh = false;

    m_wasWorking = ManagerWorking();
    obey();

    if( m_frame->IsBeingDeleted() )
        return;

    if( ++m_turn % 12 == 0 || m_leaving )
        look();

    auto other = [&]( long aPid )
    {
        return std::find_if( m_peers.begin(), m_peers.end(), [&]( const PEER& aPeer ) { return aPeer.pid == aPid; } );
    };

    if( m_leaving )
    {
        // Se va cuando el otro ya se ve: nunca queda la pantalla vacía.
        if( auto next = other( m_leaving ); next != m_peers.end() && next->visible )
        {
            m_leaving = 0;
            m_frame->Show( false );

            if( m_closeAfter )
            {
                tell();
                m_frame->Close();
                return;
            }
        }
        else if( wxGetUTCTimeMillis() - m_leavingSince > 60000 )
        {
            m_leaving = 0;
            m_closeAfter = false;
        }
    }

    // La ventana que se veía ya no está: esta sale si tiene algo entre manos, y si no se cierra también.
    const bool watched = m_frame->IsShown()     // también mientras se prepara para salir
                         || std::any_of( m_peers.begin(), m_peers.end(), []( const PEER& p ) { return p.visible; } );
    m_alone = watched ? 0 : m_alone + 1;

    if( m_alone > 40 )
    {
        m_alone = 0;

        if( rests() && !m_fresh )
        {
            m_frame->Close();
            return;
        }

        showAt( json::object() );
    }

    // Escondida y sin nada que hacer, no se queda ocupando memoria.
    const bool useless = !m_frame->IsShown() && rests() && !m_fresh
                         && std::any_of( m_peers.begin(), m_peers.end(), []( const PEER& p ) { return p.visible && p.rests; } );
    m_idle = useless ? m_idle + 1 : 0;

    if( m_idle > REST_TICKS )
    {
        m_frame->Close();
        return;
    }

    if( m_turn % 3 == 0 )
    {
        tell();
        gather();
    }

    // Con este ocupado, otro espera ya abierto: cambiar de proyecto no hace esperar a que arranque.
    const bool ready = std::any_of( m_peers.begin(), m_peers.end(), []( const PEER& p ) { return p.rests && !p.visible; } );
    m_busy = shown() && !m_leaving && !ready && !rests() ? m_busy + 1 : 0;

    if( m_busy == 40 && m_peers.size() + 1 < MOST_AT_ONCE )
        start( std::string(), true );
}


void TABS::Arrange( const std::vector<std::string>& aOrder )
{
    std::vector<std::string> paths;
    const std::vector<std::string> now = kept();

    for( const std::string& path : aOrder )
    {
        if( std::find( now.begin(), now.end(), path ) != now.end() )
            paths.push_back( path );
    }

    for( const std::string& path : now )        // otra ventana pudo añadir alguna mientras tanto
    {
        if( std::find( paths.begin(), paths.end(), path ) == paths.end() )
            paths.push_back( path );
    }

    keep( paths );
    gather();
}


void TABS::handTo( long aPid, json aOrder )
{
#ifdef __WXMSW__
    AllowSetForegroundWindow( static_cast<DWORD>( aPid ) );     // Windows solo deja ponerse delante a quien se le da paso
#endif

    if( !aOrder.value( "close", false ) )
    {
        aOrder["place"] = place();
        m_leaving = aPid;
        m_leavingSince = wxGetUTCTimeMillis();
    }

    WriteShared( SharedPath( wxString::Format( wxS( "%ld.orden" ), aPid ) ), aOrder );
}


bool TABS::load( const std::string& aPath )
{
    // De una vez: sin enseñar la ventana a medio cambiar.
    const wxWindowUpdateLocker still( m_frame );
    const json                 done = m_hands( aPath.empty() ? json{ { "op", "project_close" } }
                                             : json{ { "op", "project_open" }, { "project", aPath } } );

    if( !done.value( "ok", false ) && !done.value( "elsewhere", false ) )
        wxMessageBox( wxString::FromUTF8( done.value( "error", "" ) ), wxS( "KiCad AI" ), wxOK | wxICON_INFORMATION, m_frame );

    return done.value( "ok", false );
}


void TABS::start( const std::string& aPath, bool aSpare )
{
    json arrive = place();
    arrive["empty"] = aPath.empty();
    arrive["spare"] = aSpare;

    wxExecuteEnv env;
    wxGetEnvMap( &env.env );
    env.env[ARRIVE_ENV] = wxString::FromUTF8( arrive.dump() );

    wxString command = wxS( "\"" ) + wxStandardPaths::Get().GetExecutablePath() + wxS( "\"" );
    command += aPath.empty() ? wxString( wxS( " -n" ) ) : wxS( " \"" ) + wxString::FromUTF8( aPath ) + wxS( "\"" );

    if( const long pid = wxExecute( command, wxEXEC_ASYNC, nullptr, &env ); pid > 0 && !aSpare )
    {
#ifdef __WXMSW__
        AllowSetForegroundWindow( static_cast<DWORD>( pid ) );
#endif
        m_leaving = pid;
        m_leavingSince = wxGetUTCTimeMillis();
    }
}


void TABS::Open( std::string aPath )      // copia: gather() rehace la lista de donde suele venir
{
    if( m_leaving || m_loading || Same( aPath, project() ) )
        return;

    m_going = aPath;
    look();
    RESULT_VIEW::Rest( m_frame );       // lo que se estaba editando ahí queda guardado

    for( const PEER& peer : m_peers )
    {
        if( Same( peer.project, aPath ) )
        {
            handTo( peer.pid, json::object() );
            return;
        }
    }

    if( rests() )
    {
        // La pestaña se marca antes de cargar.
        m_loading = true;
        gather();
        CallAfter(
                [this, aPath]()
                {
                    // La pestaña, la conversación y el dibujo cambian ya; cargar el proyecto en KiCad va después.
                    auto* bar = dynamic_cast<TAB_BAR*>( wxWindow::FindWindowByName( TAB_BAR_NAME, m_frame ) );
                    auto* chat = dynamic_cast<AI_CHAT_PANEL*>( wxWindow::FindWindowByName( CHAT_WINDOW_NAME, m_frame ) );

                    if( bar )
                        bar->Now();

                    if( chat )
                        chat->GoTo( wxString::FromUTF8( aPath ) );

                    RESULT_VIEW::ShowProject( m_frame, wxString::FromUTF8( aPath ) );
                    m_frame->Update();

                    if( !load( aPath ) )
                        RESULT_VIEW::ShowProject( m_frame, wxString::FromUTF8( project() ) );

                    if( chat )
                        chat->Renew();

                    m_loading = false;
                    m_last = "?";
                    gather();
                } );
        return;
    }

    for( const PEER& peer : m_peers )
    {
        if( peer.rests && !peer.fresh && !peer.visible )
        {
            handTo( peer.pid, { { "project", aPath } } );
            return;
        }
    }

    if( m_peers.size() + 1 >= MOST_AT_ONCE )
    {
        wxMessageBox( wxString::Format( T( "Ya hay %d proyectos trabajando. Cierra una pestaña o espera a que acabe uno." ),
                                        MOST_AT_ONCE ),
                      wxS( "KiCad AI" ), wxOK | wxICON_INFORMATION, m_frame );
        return;
    }

    start( aPath );
}


bool TABS::GoTo( const wxString& aPath )
{
    const std::string path = U( aPath );
    look();

    for( const PEER& peer : m_peers )
    {
        if( !Same( peer.project, path ) )
            continue;

        m_going = path;
        handTo( peer.pid, json::object() );
        m_closeAfter = project().empty() && rests();    // se abrió solo para esto
        return true;
    }

    return false;
}


void TABS::Close( std::string aPath )
{
    const auto found = std::find_if( m_all.begin(), m_all.end(), [&]( const PROJECT_TAB& t ) { return Same( t.path, aPath ); } );

    if( found == m_all.end() || m_leaving )
        return;

    const PROJECT_TAB tab = *found;
    const size_t      at = found - m_all.begin();

    if( tab.current && tab.state == PROJECT_TAB::STATE::WORKING && m_all.size() < 2 )
    {
        wxMessageBox( T( "La IA sigue trabajando aquí. Para la respuesta antes de cerrar la pestaña." ), wxS( "KiCad AI" ),
                      wxOK | wxICON_INFORMATION, m_frame );
        return;
    }

    if( tab.state == PROJECT_TAB::STATE::WORKING
            && wxMessageBox( wxString::Format( T( "La IA sigue trabajando en «%s». ¿Cerrarlo de todos modos?" ), TabName( aPath ) ),
                             wxS( "KiCad AI" ), wxYES_NO | wxNO_DEFAULT | wxICON_QUESTION, m_frame ) != wxYES )
    {
        return;
    }

    std::vector<std::string> paths = kept();
    std::erase_if( paths, [&]( const std::string& p ) { return Same( p, aPath ); } );

    if( !tab.current )
    {
        keep( paths );

        if( tab.pid )
            handTo( tab.pid, { { "close", true } } );

        gather();
        return;
    }

    if( m_all.size() < 2 )
    {
        if( aPath.empty() || load( std::string() ) )
            keep( paths );

        return;
    }

    Open( m_all[at + 1 < m_all.size() ? at + 1 : at - 1].path );

    if( m_leaving )
        m_closeAfter = true;
    else if( !m_loading )
        return;             // no se pudo cambiar: la pestaña se queda

    keep( paths );
}


// ---------------------------------------------------------------- la fila de pestañas

void DrawTabState( wxGraphicsContext* aGc, PROJECT_TAB::STATE aState, double aX, double aY, double aRadius, double aBeat )
{
    const THEME& theme = THEME::Get();
    aGc->SetPen( *wxTRANSPARENT_PEN );

    if( aState == PROJECT_TAB::STATE::WORKING )
    {
        // Tres puntos que se encienden por turno.
        const double r = aRadius * 0.45;

        for( int k = 0; k < 3; ++k )
        {
            const double   on = 0.5 + 0.5 * std::sin( aBeat - k * 1.1 );
            const wxColour a = theme.Accent();
            aGc->SetBrush( wxBrush( wxColour( a.Red(), a.Green(), a.Blue(), 80 + static_cast<int>( 175 * on ) ) ) );
            aGc->DrawEllipse( aX + ( k - 1 ) * r * 3 - r, aY - r, 2 * r, 2 * r );
        }

        return;
    }

    const double r = aRadius * ( aState == PROJECT_TAB::STATE::FRESH ? 1.0 : 0.8 );
    aGc->SetBrush( wxBrush( aState == PROJECT_TAB::STATE::FRESH ? theme.Warn() : theme.Dim() ) );
    aGc->DrawEllipse( aX - r, aY - r, 2 * r, 2 * r );
}


TAB_BAR::TAB_BAR( wxWindow* aParent ) :
        wxWindow( aParent, wxID_ANY, wxDefaultPosition, wxDefaultSize, wxBORDER_NONE | wxFULL_REPAINT_ON_RESIZE,
                  TAB_BAR_NAME )
{
    SetBackgroundStyle( wxBG_STYLE_PAINT );
    SetMinSize( FromDIP( wxSize( 100, 38 ) ) );
    Bind( wxEVT_PAINT, [this]( wxPaintEvent& ) { onPaint(); } );
    Bind( wxEVT_SIZE, [this]( wxSizeEvent& e ) { e.Skip(); reveal(); } );
    Bind( wxEVT_MOUSE_CAPTURE_LOST, [this]( wxMouseCaptureLostEvent& ) { drop(); } );

    for( const auto& type : { wxEVT_MOTION, wxEVT_LEFT_DOWN, wxEVT_LEFT_DCLICK, wxEVT_LEFT_UP, wxEVT_MIDDLE_UP,
                              wxEVT_LEAVE_WINDOW, wxEVT_MOUSEWHEEL } )
        Bind( type, &TAB_BAR::onMouse, this );

    m_timer.SetOwner( this );
    Bind( wxEVT_TIMER, [this]( wxTimerEvent& ) { beat(); }, m_timer.GetId() );
    m_timer.Start( 60 );
}


void TAB_BAR::beat()
{
    if( !TABS::Get() || !IsShownOnScreen() )
        return;

    bool       paint = false;
    const auto working = []( const PROJECT_TAB& aTab ) { return aTab.state == PROJECT_TAB::STATE::WORKING; };

    // Mientras se arrastra una, el orden es el que se está viendo.
    if( m_drag < 0 && TABS::Get()->All() != m_tabs )
    {
        m_tabs = TABS::Get()->All();
        reveal();
        paint = true;
    }

    if( std::any_of( m_tabs.begin(), m_tabs.end(), working ) )
    {
        m_beat += 0.35;
        paint = true;
    }

    // Arrastrando junto a un borde, la fila corre hacia ese lado.
    if( m_dragging )
    {
        const int edge = FromDIP( 28 );

        if( m_mouse < edge )
            m_goal -= FromDIP( 10 );
        else if( m_mouse > room() - edge )
            m_goal += FromDIP( 10 );
    }

    m_goal = std::clamp( m_goal, 0.0, static_cast<double>( most() ) );

    auto ease = [&]( double& aNow, double aWant )
    {
        if( std::abs( aNow - aWant ) < 0.5 )
        {
            if( aNow != aWant )
            {
                aNow = aWant;
                return true;
            }

            return false;
        }

        aNow += ( aWant - aNow ) * 0.35;
        return true;
    };

    bool moving = ease( m_shift, m_goal );

    for( int i = 0; i < static_cast<int>( m_tabs.size() ); ++i )
    {
        auto [it, fresh] = m_at.try_emplace( m_tabs[i].path, place( i ) );
        moving = ease( it->second, place( i ) ) || moving;
    }

    if( moving && m_dragging )
        follow();

    if( paint || moving )
        Refresh( false );

    const int pace = moving || m_dragging ? 15 : 60;

    if( m_timer.GetInterval() != pace )
        m_timer.Start( pace );
}


int TAB_BAR::width( int aTab ) const
{
    const wxFont font = THEME::Get().Font();
    int          text = 0;
    GetTextExtent( TabName( m_tabs[aTab].path ), &text, nullptr, nullptr, nullptr, &font );
    return std::clamp( text + FromDIP( 60 ), FromDIP( 100 ), FromDIP( 230 ) );
}


int TAB_BAR::place( int aTab ) const
{
    int x = FromDIP( 6 );

    for( int i = 0; i < aTab; ++i )
        x += width( i );

    return x;
}


/// Lo que queda para las pestañas: el «+» no se va de la vista.
int TAB_BAR::room() const
{
    return GetClientSize().x - FromDIP( 38 );
}


int TAB_BAR::most() const
{
    return std::max( 0, place( static_cast<int>( m_tabs.size() ) ) - room() );
}


/// La que se ve, siempre a la vista.
void TAB_BAR::reveal()
{
    for( int i = 0; i < static_cast<int>( m_tabs.size() ); ++i )
    {
        if( !m_tabs[i].current )
            continue;

        if( place( i ) - FromDIP( 6 ) < m_goal )
            m_goal = place( i ) - FromDIP( 6 );
        else if( place( i ) + width( i ) - m_goal > room() )
            m_goal = place( i ) + width( i ) - room();
    }

    m_goal = std::clamp( m_goal, 0.0, static_cast<double>( most() ) );
}


wxRect TAB_BAR::box( int aTab ) const
{
    const int count = static_cast<int>( m_tabs.size() ), h = GetClientSize().y;

    if( aTab >= count )     // el «+»
        return wxRect( std::min( place( count ) + FromDIP( 2 ), room() + FromDIP( 6 ) ), 0, FromDIP( 28 ), h );

    const auto   it = m_at.find( m_tabs[aTab].path );
    const double x = m_dragging && aTab == m_drag ? m_mouse - m_grab : ( it == m_at.end() ? place( aTab ) : it->second ) - m_shift;
    return wxRect( static_cast<int>( std::lround( x ) ), 0, width( aTab ), h );
}


/// La barra fina de arriba, si no caben todas.
wxRect TAB_BAR::thumb() const
{
    if( most() <= 0 )
        return wxRect();

    const double whole = place( static_cast<int>( m_tabs.size() ) );
    return wxRect( static_cast<int>( m_shift / whole * room() ), 0, static_cast<int>( room() / whole * room() ), FromDIP( 3 ) );
}


int TAB_BAR::tabAt( const wxPoint& aAt ) const
{
    if( box( static_cast<int>( m_tabs.size() ) ).Contains( aAt ) )
        return static_cast<int>( m_tabs.size() );

    if( aAt.x > room() )
        return -1;

    for( int i = 0; i < static_cast<int>( m_tabs.size() ); ++i )
    {
        if( box( i ).Contains( aAt ) )
            return i;
    }

    return -1;
}


/// La arrastrada cambia de sitio en cuanto pasa la mitad de su vecina.
void TAB_BAR::follow()
{
    const double middle = m_mouse - m_grab + width( m_drag ) / 2.0 + m_shift;

    auto swap = [&]( int aOther )
    {
        std::swap( m_tabs[m_drag], m_tabs[aOther] );
        m_drag = aOther;
        m_moved = true;
    };

    while( m_drag > 0 && middle < place( m_drag - 1 ) + width( m_drag - 1 ) / 2.0 )
        swap( m_drag - 1 );

    while( m_drag + 1 < static_cast<int>( m_tabs.size() ) && middle > place( m_drag ) + width( m_drag + 1 ) + width( m_drag ) - width( m_drag + 1 ) / 2.0 )
        swap( m_drag + 1 );
}


void TAB_BAR::drop()
{
    if( HasCapture() )
        ReleaseMouse();

    if( m_dragging )
    {
        m_at[m_tabs[m_drag].path] = m_mouse - m_grab + m_shift;     // se desliza hasta su sitio

        if( m_moved && TABS::Get() )
        {
            std::vector<std::string> order;

            for( const PROJECT_TAB& tab : m_tabs )
                order.push_back( tab.path );

            TABS::Get()->Arrange( order );
        }
    }

    m_drag = -1;
    m_dragging = m_moved = m_sliding = false;
    m_timer.Start( 15 );
    Refresh( false );
}


void TAB_BAR::onMouse( wxMouseEvent& aEvent )
{
    const int     count = static_cast<int>( m_tabs.size() );
    const wxPoint pos = aEvent.GetPosition();
    m_mouse = pos.x;

    if( aEvent.GetWheelRotation() )
    {
        m_goal = std::clamp( m_goal - aEvent.GetWheelRotation(), 0.0, static_cast<double>( most() ) );
        m_timer.Start( 15 );
        return;
    }

    if( m_sliding && aEvent.Dragging() )
    {
        m_goal = std::clamp( ( pos.x - m_grab ) * place( count ) / static_cast<double>( std::max( room(), 1 ) ), 0.0, static_cast<double>( most() ) );
        m_shift = m_goal;
        Refresh( false );
        return;
    }

    if( m_drag >= 0 && aEvent.Dragging() && HasCapture() )
    {
        if( !m_dragging && count > 1 && std::abs( pos.x - m_from ) > FromDIP( 6 ) )
        {
            m_dragging = true;
            m_timer.Start( 15 );
        }

        if( m_dragging )
        {
            follow();
            Refresh( false );
        }

        return;
    }

    if( aEvent.LeftUp() && ( m_dragging || m_sliding ) )
    {
        drop();
        return;
    }

    const int  at = aEvent.Leaving() ? -1 : tabAt( pos );
    const bool close = at >= 0 && at < count && pos.x > box( at ).GetRight() - FromDIP( 26 );
    const bool over = !aEvent.Leaving();

    if( at != m_hover || close != m_onClose || over != m_over )
    {
        if( at != m_hover )
        {
            UnsetToolTip();

            if( at >= 0 )
                SetToolTip( at == count ? T( "Chat nuevo" )
                            : m_tabs[at].path.empty() ? T( "Todavía sin proyecto" ) : wxString::FromUTF8( m_tabs[at].path ) );
        }

        m_hover = at;
        m_onClose = close;
        m_over = over;
        Refresh( false );
    }

    if( aEvent.LeftDown() || aEvent.LeftDClick() )
    {
        const wxRect bar = thumb();

        if( !bar.IsEmpty() && pos.y < FromDIP( 6 ) && pos.x < room() )
        {
            m_sliding = true;
            m_grab = pos.x >= bar.x && pos.x <= bar.GetRight() ? pos.x - bar.x : bar.width / 2;
            CaptureMouse();
        }
        else if( at >= 0 && at <= count )
        {
            m_drag = at < count && !close ? at : -1;
            m_pressed = at;
            m_from = pos.x;
            m_grab = at < count ? pos.x - box( at ).x : 0;

            // Se elige al pulsar, sin esperar a que se suelte.
            if( m_drag >= 0 )
                CaptureMouse();
        }

        return;
    }

    if( !( aEvent.LeftUp() || aEvent.MiddleUp() ) )
        return;

    const bool same = aEvent.MiddleUp() || at == m_pressed;
    m_pressed = -1;
    m_drag = -1;

    if( HasCapture() )
        ReleaseMouse();

    if( at < 0 || !same || !TABS::Get() )
        return;

    // Cambiar de proyecto rehace la ventana: mejor fuera de este clic.
    if( at == count )
    {
        if( aEvent.LeftUp() && OnNew )
            CallAfter( [this]() { OnNew(); } );
    }
    else
    {
        const bool shut = close || aEvent.MiddleUp();
        TABS::Get()->CallAfter(
                [path = m_tabs[at].path, shut]()
                {
                    if( TABS* tabs = TABS::Get() )
                        shut ? tabs->Close( path ) : tabs->Open( path );
                } );
    }
}


void TAB_BAR::onPaint()
{
    wxAutoBufferedPaintDC dc( this );
    const THEME&          theme = THEME::Get();
    dc.SetBackground( wxBrush( theme.Well() ) );
    dc.Clear();

    std::unique_ptr<wxGraphicsContext> gc( wxGraphicsContext::Create( dc ) );

    if( !gc )
        return;

    const int    count = static_cast<int>( m_tabs.size() );
    const wxRect plus = box( count );

    auto draw = [&]( int aTab )
    {
        const PROJECT_TAB& tab = m_tabs[aTab];
        const wxRect       at = box( aTab );
        const double       middle = at.y + at.height / 2.0 + FromDIP( 3 );
        const bool         held = m_dragging && aTab == m_drag;

        if( at.GetRight() < 0 || at.x > room() )
            return;

        if( tab.current || held || aTab == m_hover )
        {
            FillRoundRect( gc.get(), wxRect2DDouble( at.x + FromDIP( 2 ), at.y + FromDIP( 7 ), at.width - FromDIP( 4 ), at.height - FromDIP( 8 ) ),
                           FromDIP( 7 ), tab.current || held ? theme.Bg3() : theme.Bg1(), held ? theme.Dim() : wxNullColour );
        }

        DrawTabState( gc.get(), tab.state, at.x + FromDIP( 16 ), middle, FromDIP( 4 ), m_beat );

        const bool cross = tab.current || held || aTab == m_hover;
        dc.SetFont( theme.Font() );
        const wxString name = wxControl::Ellipsize( TabName( tab.path ), dc, wxELLIPSIZE_END, std::max( at.width - FromDIP( 56 ), 1 ) );
        gc->SetFont( theme.Font(), tab.current ? theme.Text() : theme.Muted() );
        gc->DrawText( name, at.x + FromDIP( 28 ), middle - dc.GetTextExtent( name ).y / 2.0 );

        if( cross )
        {
            const double s = FromDIP( 12 );
            DrawIcon( gc.get(), ICON::CLOSE, wxRect2DDouble( at.GetRight() - FromDIP( 21 ), middle - s / 2, s, s ),
                      aTab == m_hover && m_onClose ? theme.Text() : theme.Dim() );
        }
    };

    gc->Clip( 0, 0, most() > 0 ? room() : GetClientSize().x, GetClientSize().y );

    for( int i = 0; i < count; ++i )
    {
        if( !m_dragging || i != m_drag )
            draw( i );
    }

    if( m_dragging )
        draw( m_drag );     // por encima de las demás

    gc->ResetClip();

    if( const wxRect bar = thumb(); !bar.IsEmpty() )
    {
        FillRoundRect( gc.get(), wxRect2DDouble( bar.x, bar.y, bar.width, bar.height ), FromDIP( 1.5 ),
                       m_over || m_sliding ? theme.Muted() : theme.Bg3() );
    }

    const double s = FromDIP( 15 );
    DrawIcon( gc.get(), ICON::PLUS, wxRect2DDouble( plus.x + ( plus.width - s ) / 2, plus.height / 2.0 + FromDIP( 3 ) - s / 2, s, s ),
              m_hover == count ? theme.Text() : theme.Muted() );
}

} // namespace AI_DOCK
