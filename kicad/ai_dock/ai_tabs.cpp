/*
 * KiCad AI - paneles nativos de IA para KiCad
 * Copyright (C) 2026 Niko Vanetti y colaboradores
 * SPDX-License-Identifier: GPL-3.0-or-later
 */

#include "ai_tabs.h"

#include "ai_dock_theme.h"
#include "ai_dock_widgets.h"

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

#ifdef __WXMSW__
#include <wx/msw/wrapwin.h>
#endif

namespace AI_DOCK
{

namespace
{

using nlohmann::json;

constexpr int TICK_MS = 150;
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


json ReadShared( const wxString& aPath )
{
    wxLogNull hush;
    wxFFile   file;
    wxString  text;

    if( !wxFileName::FileExists( aPath ) || !file.Open( aPath, wxS( "rb" ) ) || !file.ReadAll( &text, wxConvUTF8 ) )
        return json();

    json out = json::parse( U( text ), nullptr, false );
    return out.is_object() ? out : json();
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

    return aOne == aOther || wxFileName( wxString::FromUTF8( aOne ) ).SameAs( wxFileName( wxString::FromUTF8( aOther ) ) );
}


wxString TabName( const std::string& aPath )
{
    return aPath.empty() ? T( "Chat nuevo" ) : wxFileName( wxString::FromUTF8( aPath ) ).GetName();
}

} // namespace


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
    }

    m_timer.SetOwner( this );
    Bind( wxEVT_TIMER, [this]( wxTimerEvent& ) { tick(); }, m_timer.GetId() );
    m_timer.Start( TICK_MS );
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
            return false;
    }

    return true;
}


std::vector<std::string> TABS::kept() const
{
    std::vector<std::string> out;

    for( const json& path : ReadShared( SharedPath( wxS( "abiertas.json" ) ) ).value( "open", json::array() ) )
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
    return { { "x", at.x }, { "y", at.y }, { "w", at.width }, { "h", at.height }, { "max", m_frame->IsMaximized() } };
}


void TABS::showAt( const json& aPlace )
{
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
    m_frame->Raise();
    m_leaving = 0;
    m_closeAfter = false;
    m_fresh = false;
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

        if( said.is_object() )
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
                       { "visible", m_frame->IsShown() }, { "rests", rests() } };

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

    if( !order.is_object() )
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
    const std::string              own = project();
    const long                     pid = static_cast<long>( wxGetProcessId() );
    const std::vector<std::string> paths = kept();

    auto add = [&]( const std::string& aPath )
    {
        PROJECT_TAB tab;
        tab.path = aPath;

        if( Same( aPath, own ) )
        {
            tab.current = m_frame->IsShown();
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

    if( !has( own ) )
        add( own );

    m_all = std::move( all );
}


void TABS::tick()
{
    if( m_frame->IsBeingDeleted() || ( !m_seen && !m_frame->IsShown() ) )
        return;

    if( !m_seen )
    {
        m_seen = true;

        if( m_empty )
            load( std::string() );

        if( m_arrive.is_object() )
            showAt( m_arrive );
    }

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

    if( m_wasWorking && !ManagerWorking() && !m_frame->IsShown() )
        m_fresh = true;

    if( m_frame->IsShown() )
        m_fresh = false;

    m_wasWorking = ManagerWorking();
    obey();

    if( m_frame->IsBeingDeleted() )
        return;

    if( ++m_turn % 4 == 0 || m_leaving || !m_frame->IsShown() )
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
    const bool watched = m_frame->IsShown()
                         || std::any_of( m_peers.begin(), m_peers.end(), []( const PEER& p ) { return p.visible; } );
    m_alone = watched ? 0 : m_alone + 1;

    if( m_alone > 10 )
    {
        m_alone = 0;

        if( rests() && !m_fresh )
        {
            m_frame->Close();
            return;
        }

        showAt( json::object() );
    }

    tell();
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
    const json done = m_hands( aPath.empty() ? json{ { "op", "project_close" } }
                                             : json{ { "op", "project_open" }, { "project", aPath } } );

    if( !done.value( "ok", false ) )
        wxMessageBox( wxString::FromUTF8( done.value( "error", "" ) ), wxS( "KiCad AI" ), wxOK | wxICON_INFORMATION, m_frame );

    return done.value( "ok", false );
}


void TABS::start( const std::string& aPath )
{
    json arrive = place();
    arrive["empty"] = aPath.empty();

    wxExecuteEnv env;
    wxGetEnvMap( &env.env );
    env.env[ARRIVE_ENV] = wxString::FromUTF8( arrive.dump() );

    wxString command = wxS( "\"" ) + wxStandardPaths::Get().GetExecutablePath() + wxS( "\"" );
    command += aPath.empty() ? wxString( wxS( " -n" ) ) : wxS( " \"" ) + wxString::FromUTF8( aPath ) + wxS( "\"" );

    if( const long pid = wxExecute( command, wxEXEC_ASYNC, nullptr, &env ); pid > 0 )
    {
#ifdef __WXMSW__
        AllowSetForegroundWindow( static_cast<DWORD>( pid ) );
#endif
        m_leaving = pid;
        m_leavingSince = wxGetUTCTimeMillis();
    }
}


void TABS::Open( const std::string& aPath )
{
    if( m_leaving || Same( aPath, project() ) )
        return;

    look();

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
        load( aPath );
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


void TABS::Close( const std::string& aPath )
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

    const bool here = rests();
    Open( m_all[at + 1 < m_all.size() ? at + 1 : at - 1].path );

    if( m_leaving )
        m_closeAfter = !here || !aPath.empty();
    else if( Same( aPath, project() ) )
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
        wxWindow( aParent, wxID_ANY, wxDefaultPosition, wxDefaultSize, wxBORDER_NONE | wxFULL_REPAINT_ON_RESIZE )
{
    SetBackgroundStyle( wxBG_STYLE_PAINT );
    SetMinSize( FromDIP( wxSize( 100, 34 ) ) );
    Bind( wxEVT_PAINT, [this]( wxPaintEvent& ) { onPaint(); } );

    for( const auto& type : { wxEVT_MOTION, wxEVT_LEFT_UP, wxEVT_MIDDLE_UP, wxEVT_LEAVE_WINDOW, wxEVT_MOUSEWHEEL } )
        Bind( type, &TAB_BAR::onMouse, this );

    m_timer.SetOwner( this );
    Bind( wxEVT_TIMER,
          [this]( wxTimerEvent& )
          {
              if( !TABS::Get() || !IsShownOnScreen() )
                  return;

              const std::vector<PROJECT_TAB>& now = TABS::Get()->All();
              const bool changed = now != m_tabs;
              const bool working = std::any_of( now.begin(), now.end(), []( const PROJECT_TAB& t )
                                                { return t.state == PROJECT_TAB::STATE::WORKING; } );

              if( changed )
              {
                  m_tabs = now;

                  // La que se ve, siempre a la vista.
                  for( int i = 0; i < static_cast<int>( m_tabs.size() ); ++i )
                  {
                      if( !m_tabs[i].current )
                          continue;

                      const wxRect at = box( i );
                      const int    room = GetClientSize().x - FromDIP( 34 );

                      if( at.x < 0 )
                          m_shift += at.x;
                      else if( at.GetRight() > room )
                          m_shift += at.GetRight() - room;
                  }
              }

              if( working )
                  m_beat += 0.7;

              if( changed || working )
                  Refresh( false );
          },
          m_timer.GetId() );
    m_timer.Start( 120 );
}


int TAB_BAR::tabWidth() const
{
    const int count = std::max( static_cast<int>( m_tabs.size() ), 1 );
    return std::clamp( ( GetClientSize().x - FromDIP( 40 ) ) / count, FromDIP( 96 ), FromDIP( 200 ) );
}


wxRect TAB_BAR::box( int aTab ) const
{
    const int w = tabWidth(), count = static_cast<int>( m_tabs.size() ), h = GetClientSize().y;

    if( aTab >= count )     // el «+» no se va de la vista
        return wxRect( std::min( w * count - m_shift + FromDIP( 8 ), GetClientSize().x - FromDIP( 32 ) ), 0, FromDIP( 28 ), h );

    return wxRect( FromDIP( 6 ) + w * aTab - m_shift, 0, w, h );
}


int TAB_BAR::tabAt( const wxPoint& aAt ) const
{
    for( int i = static_cast<int>( m_tabs.size() ); i >= 0; --i )
    {
        if( box( i ).Contains( aAt ) )
            return i;
    }

    return -1;
}


void TAB_BAR::onMouse( wxMouseEvent& aEvent )
{
    const int  count = static_cast<int>( m_tabs.size() );
    const int  at = aEvent.Leaving() ? -1 : tabAt( aEvent.GetPosition() );
    const bool close = at >= 0 && at < count && aEvent.GetX() > box( at ).GetRight() - FromDIP( 26 );

    if( aEvent.GetWheelRotation() )
    {
        const int most = std::max( 0, tabWidth() * count + FromDIP( 40 ) - GetClientSize().x );
        m_shift = std::clamp( m_shift - aEvent.GetWheelRotation() / 2, 0, most );
        Refresh( false );
        return;
    }

    if( at != m_hover || close != m_onClose )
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
        Refresh( false );
    }

    if( at < 0 || !TABS::Get() || !( aEvent.LeftUp() || aEvent.MiddleUp() ) )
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
    gc->Clip( 0, 0, plus.x, GetClientSize().y );

    for( int i = 0; i < count; ++i )
    {
        const PROJECT_TAB& tab = m_tabs[i];
        const wxRect       at = box( i );
        const double       middle = at.y + at.height / 2.0 + FromDIP( 2 );

        if( tab.current || i == m_hover )
        {
            FillRoundRect( gc.get(), wxRect2DDouble( at.x + FromDIP( 2 ), at.y + FromDIP( 5 ), at.width - FromDIP( 4 ), at.height - FromDIP( 6 ) ),
                           FromDIP( 7 ), tab.current ? theme.Bg3() : theme.Bg1() );
        }

        DrawTabState( gc.get(), tab.state, at.x + FromDIP( 16 ), middle, FromDIP( 4 ), m_beat );

        const bool cross = tab.current || i == m_hover;
        const int  room = at.width - FromDIP( cross ? 56 : 36 );
        dc.SetFont( theme.Font() );
        const wxString name = wxControl::Ellipsize( TabName( tab.path ), dc, wxELLIPSIZE_END, std::max( room, 1 ) );
        gc->SetFont( theme.Font(), tab.current ? theme.Text() : theme.Muted() );
        gc->DrawText( name, at.x + FromDIP( 28 ), middle - dc.GetTextExtent( name ).y / 2.0 );

        if( cross )
        {
            const double s = FromDIP( 12 );
            DrawIcon( gc.get(), ICON::CLOSE, wxRect2DDouble( at.GetRight() - FromDIP( 21 ), middle - s / 2, s, s ),
                      i == m_hover && m_onClose ? theme.Text() : theme.Dim() );
        }
    }

    gc->ResetClip();
    const double s = FromDIP( 15 );
    DrawIcon( gc.get(), ICON::PLUS, wxRect2DDouble( plus.x + ( plus.width - s ) / 2, plus.height / 2.0 + FromDIP( 2 ) - s / 2, s, s ),
              m_hover == count ? theme.Text() : theme.Muted() );
}

} // namespace AI_DOCK
