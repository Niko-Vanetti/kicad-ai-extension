/*
 * KiCad AI - paneles nativos de IA para KiCad
 * Copyright (C) 2026 Niko Vanetti y colaboradores
 * SPDX-License-Identifier: GPL-3.0-or-later
 */

#include "ai_result_view.h"
#include "ai_sheet_logic.h"
#include "ai_dock.h"
#include "ai_dock_theme.h"
#include "ai_dock_widgets.h"
#include "ai_fab_page.h"
#include "ai_opening.h"

#include <algorithm>
#include <climits>
#include <map>
#include <memory>
#include <utility>

#include <bitmaps.h>
#include <kiway.h>
#include <kiway_holder.h>
#include <kiway_player.h>
#include <tool/actions.h>
#include <tool/tool_manager.h>
#include <wx/bmpbndl.h>
#include <wx/dcbuffer.h>
#include <wx/dir.h>
#include <wx/ffile.h>
#include <wx/filename.h>
#include <wx/graphics.h>
#include <wx/log.h>
#include <wx/tokenzr.h>
#include <wx/utils.h>
#include <wx/weakref.h>

namespace AI_DOCK
{

namespace
{

/// Lo que hay para ver de una placa.
struct PART
{
    wxString                 project;
    wxString                 name;
    wxString                 stamp;             ///< cómo estaban sus archivos
    std::vector<RESULT_SHOT> shots;
};

/// Aparte de la ventana: al cambiar de modo se vuelve a crear y lo que se veía sigue.
std::vector<PART>                         g_parts;
std::vector<RESULT_SHOT>                  g_shots;       ///< lo de todas, seguido
wxString                                  g_project;     ///< la placa abierta en KiCad
wxString                                  g_wanted;      ///< la hoja a la que se quiere ir en cuanto esté
wxString                                  g_made[2];     ///< lo último que hizo la IA y puede no estar guardado: esquema y placa
bool                                      g_solid = false;       ///< y verla en 3D
std::map<wxString, bool>                  g_open;                ///< qué está desplegado en la lista
std::function<void( const wxString&, const wxString& )> g_hand;  ///< abrir en su editor
std::function<void( const wxString&, const wxString& )> g_menu;
std::function<bool( const wxString&, bool )> g_edit;             ///< abrir el editor sin enseñarlo
std::function<void( bool )>               g_research;
bool                                      g_reading = false;     ///< la pestaña que se ve es la de investigación
std::function<void( const wxString& )>    g_ask;
wxWeakRef<wxWindow>                       g_frame;


std::string ReadFile( const wxString& aPath )
{
    wxLogNull   quiet;
    wxFFile     file;
    std::string text;

    if( file.Open( aPath, wxS( "rb" ) ) )
    {
        text.resize( static_cast<size_t>( file.Length() ) );
        text.resize( file.Read( text.data(), text.size() ) );
    }

    return text;
}


/**
 * Una copia del .kicad_pro, donde el lienzo pueda leerlo: KiCad bloquea y a veces reescribe el que abre, y ese ya lo
 * tiene abierto la ventana principal.
 */
wxString SettingsCopy( const wxFileName& aProject )
{
    wxLogNull quiet;
    wxString  home;

    if( !wxGetEnv( wxS( "KICAD_AI_HOME" ), &home ) || home.IsEmpty() )
        home = wxFileName::GetHomeDir() + wxS( "/.kicad-ai" );

    home += wxS( "/cache" );

    // Lo que exportaban las versiones de antes.
    static const bool cleaned = wxFileName::DirExists( home + wxS( "/vista" ) ) && wxFileName::Rmdir( home + wxS( "/vista" ), wxPATH_RMDIR_RECURSIVE );
    wxUnusedVar( cleaned );

    wxFileName copy( home + wxS( "/visor/" ) + wxString::Format( wxS( "%zx" ), std::hash<std::string>()( std::string( aProject.GetFullPath().ToUTF8() ) ) ),
                     aProject.GetFullName() );
    copy.Mkdir( wxS_DIR_DEFAULT, wxPATH_MKDIR_FULL );

    if( aProject.FileExists() )
        wxCopyFile( aProject.GetFullPath(), copy.GetFullPath() );

    return copy.GetFullPath();
}


/// De dónde salen las hojas y la placa.
struct SOURCES
{
    wxFileName project;
    wxFileName sch;
    wxFileName pcb;
    wxString   stamp;       ///< si no cambia, lo leído sigue valiendo
};


/// Los archivos guardados, o la copia de lo que acaba de hacer la IA si es más nueva.
SOURCES Look( const wxFileName& aProject )
{
    wxLogNull   quiet;
    SOURCES     out;
    std::string all;
    out.project = aProject;

    for( const bool board : { false, true } )
    {
        const wxString ext = board ? wxS( "kicad_pcb" ) : wxS( "kicad_sch" );
        wxFileName&    file = board ? out.pcb : out.sch;
        file = aProject;
        file.SetExt( ext );

        auto files = [&]( const wxFileName& aRoot )
        {
            wxArrayString found;
            wxDir::GetAllFiles( aRoot.GetPath(), &found, wxS( "*." ) + ext, wxDIR_FILES );
            found.Sort();
            return found;
        };

        if( const wxFileName made( g_made[board] ); aProject.GetFullPath() == g_project && made.FileExists() )
        {
            const wxDateTime when = made.GetModificationTime();
            bool             newest = true;

            for( const wxString& one : files( file ) )
                newest = newest && !wxFileName( one ).GetModificationTime().IsLaterThan( when );

            if( newest )
                file = made;
        }

        for( const wxString& one : files( file ) )
            all += std::string( one.ToUTF8() ) + std::to_string( wxFileName( one ).GetModificationTime().GetValue().GetValue() );
    }

    out.stamp = wxString::Format( wxS( "%zx" ), std::hash<std::string>()( all ) );
    return out;
}


/// La jerarquía de un esquema, en el orden en que se lee.
void Walk( std::vector<RESULT_SHOT>& aOut, const RESULT_SHOT& aThis )
{
    if( aThis.depth > 8 || aOut.size() > 80 )
        return;

    const SHEET_INFO info = ReadSheet( ReadFile( aThis.source ) );

    // Una vacía también sale, dicho con su ícono: que falte sin explicación parece un error.
    aOut.push_back( aThis );
    aOut.back().blank = info.links.empty() && info.parts.empty();

    for( const SHEET_LINK& link : info.links )
    {
        wxFileName  file( wxString::FromUTF8( link.file ) );
        RESULT_SHOT child = aThis;
        file.MakeAbsolute( wxFileName( aThis.source ).GetPath() );
        child.source = file.GetFullPath();
        child.title = wxString::FromUTF8( link.name );
        child.path.push_back( child.title );
        ++child.depth;
        Walk( aOut, child );
    }
}


std::vector<RESULT_SHOT> ShotsOf( const SOURCES& aFrom )
{
    std::vector<RESULT_SHOT> shots;
    RESULT_SHOT              one;
    one.project = aFrom.project.GetFullPath();
    one.title = aFrom.project.GetName();
    one.stamp = aFrom.stamp;

    if( ReadFile( aFrom.pcb.GetFullPath() ).find( "(footprint " ) != std::string::npos )
    {
        RESULT_SHOT board = one;
        board.board = true;
        board.source = board.root = aFrom.pcb.GetFullPath();
        shots.push_back( board );
        board.solid = true;
        board.title = T( "Vista en 3D" );
        shots.push_back( board );

        // Su archivo sale siempre: nace al abrirlo.
        wxFileName order = aFrom.project;
        order.SetExt( FAB_EXT );
        board.solid = false;
        board.fab = true;
        board.title = T( "Fabricación" );
        board.source = order.GetFullPath();
        order.SetExt( wxS( "kicad_pcb" ) );         // el pedido es de la guardada, no de la copia que se está viendo

        if( order.FileExists() )
            board.root = order.GetFullPath();

        shots.push_back( board );
    }

    if( aFrom.sch.FileExists() )
    {
        one.source = one.root = aFrom.sch.GetFullPath();
        Walk( shots, one );
    }

    return shots;
}

} // namespace


/// El archivo del proyecto, aunque lo que se vea sea la copia de lo que hizo la IA.
static wxString OnDisk( const RESULT_SHOT& aShot )
{
    const wxFileName project( aShot.project );
    wxFileName       file( aShot.source );

    if( file.GetPath() != project.GetPath() && wxFileName::FileExists( project.GetPathWithSep() + file.GetFullName() ) )
        file.SetPath( project.GetPath() );

    return file.GetFullPath();
}


RESULT_VIEW::RESULT_VIEW( wxWindow* aParent ) :
        wxWindow( aParent, wxID_ANY, wxDefaultPosition, wxDefaultSize, wxFULL_REPAINT_ON_RESIZE | wxCLIP_CHILDREN, RESULT_WINDOW_NAME )
{
    SetBackgroundStyle( wxBG_STYLE_PAINT );
    SetBackgroundColour( THEME::Get().Bg1() );
    SetFont( THEME::Get().Font() );
    SetMinSize( FromDIP( wxSize( 200, 380 ) ) );

    auto button = [this]( const wxString& aText, const wxString& aTip, std::function<void()> aDo )
    {
        FLAT_BUTTON* one = new FLAT_BUTTON( this, wxID_ANY, aText, FLAT_BUTTON::KIND::GHOST );
        one->SetToolTip( aTip );
        one->Bind( wxEVT_BUTTON, [aDo]( wxCommandEvent& ) { aDo(); } );
        one->Hide();
        return one;
    };

    auto canvas = [this]( auto aDo ) { return [this, aDo]() { if( m_canvas ) aDo( m_canvas ); }; };

    m_up = button( T( "‹" ), T( "Volver a la hoja de la que cuelga" ), [this]() { up(); } );
    m_tabs = new TAB_STRIP( this, wxID_ANY, { T( "Diseño" ), T( "Investigación" ) }, TAB_STRIP::STYLE::SEGMENTS );
    m_tabs->SetSelection( g_reading );
    m_tabs->Bind( wxEVT_CHOICE, [this]( wxCommandEvent& ) { pick( m_tabs->GetSelection() == 1 ); } );
    m_edit = button( T( "Editar" ), T( "Mover, cablear y cambiar cosas aquí mismo, con las teclas de KiCad. También con doble clic." ), [this]() { edit(); } );
    m_done = new FLAT_BUTTON( this, wxID_ANY, T( "Listo" ), FLAT_BUTTON::KIND::PRIMARY );
    m_done->SetToolTip( T( "Guardar y volver a solo mirar" ) );
    m_done->Bind( wxEVT_BUTTON, [this]( wxCommandEvent& ) { rest(); } );
    m_done->Hide();
    m_watch.Bind( wxEVT_TIMER,
                  [this]( wxTimerEvent& )
                  {
                      // La primera vez llega cuando KiCad ya hizo todo lo que encola al crear el editor.
                      if( std::exchange( m_settle, false ) && m_nested && m_canvas )
                          m_canvas->Look();

                      follow();
                  } );
    m_editor = button( T( "Abrir en el editor" ), wxEmptyString,
                       [this]()
                       {
                           const RESULT_SHOT shot = m_shot;
                           rest();

                           if( g_hand && m_index < static_cast<int>( g_shots.size() ) )
                               g_hand( shot.project, OnDisk( shot ) );
                       } );
    m_flip = button( T( "Dar la vuelta" ), T( "Ver la placa por el otro lado" ), canvas( []( LIVE_CANVAS* c ) { c->Flip(); } ) );
    m_less = button( T( "−" ), T( "Alejar" ), canvas( []( LIVE_CANVAS* c ) { c->Zoom( false ); } ) );
    m_fit = button( T( "Ver entero" ), wxEmptyString, canvas( []( LIVE_CANVAS* c ) { c->Fit(); } ) );
    m_plus = button( wxS( "+" ), T( "Acercar" ), canvas( []( LIVE_CANVAS* c ) { c->Zoom( true ); } ) );

    for( FLAT_BUTTON* one : { m_up, m_less, m_plus } )
        one->SetSquare( FromDIP( 28 ) );

    Bind( wxEVT_PAINT, [this]( wxPaintEvent& ) { onPaint(); } );
    Bind( wxEVT_SIZE,
          [this]( wxSizeEvent& aEvent )
          {
              aEvent.Skip();
              seat();
          } );
    Bind( wxEVT_MOUSEWHEEL,
          [this]( wxMouseEvent& e )
          {
              if( layers().Contains( e.GetPosition() ) )
              {
                  const int all = static_cast<int>( m_layers.size() ) * FromDIP( 24 ) + FromDIP( 40 );
                  m_layerScroll = std::clamp( m_layerScroll - e.GetWheelRotation() * FromDIP( 24 ) * 3 / 120, 0, std::max( 0, all - layers().height ) );
                  Refresh();
              }
              else if( tree().Contains( e.GetPosition() ) )
                  slide( m_scroll - e.GetWheelRotation() * FromDIP( 28 ) * 3 / 120 );
          } );

    for( const auto& type : { wxEVT_MOTION, wxEVT_LEFT_DOWN, wxEVT_LEFT_DCLICK, wxEVT_RIGHT_UP, wxEVT_LEAVE_WINDOW } )
        Bind( type, &RESULT_VIEW::onMouse, this );

    show( 0 );
}


namespace
{
void Check();
}


RESULT_VIEW::~RESULT_VIEW()
{
    // La ventana del editor es de KiCad: que no se vaya con esta.
    if( m_nested )
    {
        m_nested->Unbind( wxEVT_CLOSE_WINDOW, &RESULT_VIEW::onEditorClose, this );
        Unnest( m_nested );
    }
}


void RESULT_VIEW::Rest( wxWindow* aFrame )
{
    if( RESULT_VIEW* view = Find( aFrame ) )
        view->rest();
}


LIVE_SOURCE RESULT_VIEW::source() const
{
    const wxFileName project( m_shot.project );
    return { SettingsCopy( project ), project.GetPath(), m_shot.root, m_shot.stamp, m_shot.path };
}


void RESULT_VIEW::edit()
{
    // El segundo clic de entrar en una hoja no es para editarla.
    if( m_nested || !m_canvas || m_shot.solid || m_shot.fab || !g_edit || wxGetUTCTimeMillis() - m_shownAt < 600 )
        return;

    const RESULT_SHOT shot = m_shot;
    KIWAY_HOLDER*     holder = dynamic_cast<KIWAY_HOLDER*>( wxGetTopLevelParent( this ) );
    const FRAME_T     type = shot.board ? FRAME_PCB_EDITOR : FRAME_SCH;

    if( !holder || !g_edit( shot.project, shot.board ) || !m_canvas )
        return;

    KIWAY_PLAYER* player = holder->Kiway().Player( type, false );

    // Ya lo tiene abierto en su propia ventana, o el sistema no deja traerlo aquí.
    if( !player || !Veiled( player ) || !Nest( player, this ) )
    {
        if( g_hand )
            g_hand( shot.project, OnDisk( shot ) );

        return;
    }

    m_nested = player;
    m_nestBoard = shot.board;
    m_nestProject = shot.project;
    m_part = {};
    player->Bind( wxEVT_CLOSE_WINDOW, &RESULT_VIEW::onEditorClose, this );

    const LIVE_SOURCE from = source();
    seat();
    m_canvas->Lead( player, &from );
    m_settle = true;
    m_canvas->Hide();
    player->SetFocus();
    m_watch.Start( 400 );
    follow();
    Refresh();
}


void RESULT_VIEW::rest()
{
    if( !m_nested )
        return;

    KIWAY_PLAYER*     player = static_cast<KIWAY_PLAYER*>( m_nested.get() );
    LIVE_CANVAS*      canvas = m_canvases[m_nestBoard ? 1 : 0];
    m_watch.Stop();

    // Lo que tuviera a medias en la mano se suelta; lo hecho se guarda.
    player->GetToolManager()->RunAction( ACTIONS::cancelInteractive );

    if( player->IsContentModified() )
        player->GetToolManager()->RunAction( ACTIONS::save );

    if( canvas )
        canvas->Lead( nullptr, nullptr );

    m_nested = nullptr;
    player->Unbind( wxEVT_CLOSE_WINDOW, &RESULT_VIEW::onEditorClose, this );
    Unnest( player );

    if( m_canvas )
        m_canvas->Show();

    if( !g_project.IsEmpty() )
        Check();

    show( m_index, true );
}


void RESULT_VIEW::onEditorClose( wxCloseEvent& aEvent )
{
    aEvent.Skip();
    rest();
}


void RESULT_VIEW::follow()
{
    if( !m_nested || !m_canvas )
        return;

    if( m_nestBoard )
    {
        if( std::vector<LIVE_LAYER> now = m_canvas->Layers(); now != m_layers )
        {
            m_layers = std::move( now );
            Refresh();
        }

        return;
    }

    const std::vector<wxString> at = m_canvas->Where();

    for( size_t i = 0; at != m_shot.path && i < g_shots.size(); ++i )
    {
        if( g_shots[i].project == m_nestProject && !g_shots[i].board && !g_shots[i].fab && g_shots[i].path == at )
        {
            m_index = static_cast<int>( i );
            m_shot = g_shots[i];
            seat();
            Refresh();
            return;
        }
    }
}


RESULT_VIEW* RESULT_VIEW::Find( wxWindow* aFrame )
{
    return aFrame ? dynamic_cast<RESULT_VIEW*>( wxWindow::FindWindowByName( RESULT_WINDOW_NAME, aFrame ) ) : nullptr;
}


namespace
{

PART* PartOf( const wxString& aProject )
{
    for( PART& part : g_parts )
    {
        if( part.project == aProject )
            return &part;
    }

    return nullptr;
}


/// Pasa a la vista lo que haya de cada placa.
void Join()
{
    std::vector<RESULT_SHOT> all;

    for( const PART& part : g_parts )
        all.insert( all.end(), part.shots.begin(), part.shots.end() );

    RESULT_VIEW* view = RESULT_VIEW::Find( g_frame.get() );

    if( all != g_shots || !g_wanted.IsEmpty() || all.empty() )
    {
        g_shots = std::move( all );

        if( view )
            view->Renew();
    }

    if( view )
        view->Refresh();
}


/// Mira si algo cambió en el disco.
void Check()
{
    for( PART& part : g_parts )
    {
        const SOURCES from = Look( wxFileName( part.project ) );

        if( from.stamp == part.stamp )
            continue;

        part.stamp = from.stamp;
        part.shots = ShotsOf( from );
    }

    Join();
}


/// Una fila de la lista: una placa o uno de sus dibujos.
struct ROW
{
    int      part = -1;
    int      shot = -1;
    int      depth = 0;
    bool     kids = false;
    bool     open = true;
    wxString key;
};


bool Unfolded( const wxString& aKey )
{
    auto it = g_open.find( aKey );

    if( it == g_open.end() )
        it = g_open.emplace( aKey, RememberedOpen( "visor." + std::string( aKey.ToUTF8() ), true ) ).first;

    return it->second;
}


std::vector<ROW> Rows()
{
    std::vector<ROW> rows;
    const bool       several = g_parts.size() > 1;
    int              shot = 0;

    for( int p = 0; p < static_cast<int>( g_parts.size() ); ++p )
    {
        const int end = shot + static_cast<int>( g_parts[p].shots.size() );
        bool      open = true;

        if( several )
        {
            const wxString key = g_parts[p].project;
            open = Unfolded( key );
            rows.push_back( { p, -1, 0, true, open, key } );
        }

        int closed = INT_MAX;       // lo que cuelga de una hoja contraída no sale

        for( ; shot < end && shot < static_cast<int>( g_shots.size() ); ++shot )
        {
            const RESULT_SHOT& one = g_shots[shot];

            if( !open || one.depth > closed )
                continue;

            closed = INT_MAX;
            ROW row{ p, shot, one.depth + several, false, true, one.project + wxS( "|" ) + one.source };
            row.kids = !one.board && shot + 1 < end && g_shots[shot + 1].depth > one.depth;
            row.open = !row.kids || Unfolded( row.key );

            if( !row.open )
                closed = one.depth;

            rows.push_back( row );
        }

        shot = end;
    }

    return rows;
}

} // namespace


void RESULT_VIEW::ShowProject( wxWindow* aFrame, const wxString& aFile )
{
    wxFileName project( aFile );
    g_frame = aFrame;

    if( aFile.IsEmpty() || !wxFileName::DirExists( project.GetPath() ) )
    {
        if( g_project.IsEmpty() && g_parts.empty() )
            return;

        g_project.clear();
        g_wanted.clear();
        g_parts.clear();
        Join();
        return;
    }

    project.SetExt( wxS( "kicad_pro" ) );

    if( project.GetFullPath() != g_project )
    {
        g_made[0].clear();
        g_made[1].clear();
        g_wanted.clear();
        g_project = project.GetFullPath();

        // Las demás placas del mismo proyecto las dice SetParts.
        if( !PartOf( g_project ) )
            g_parts = { { g_project, project.GetName() } };
        else if( const std::vector<RESULT_SHOT>& shots = PartOf( g_project )->shots; !shots.empty() )
            g_wanted = shots.front().source;
    }

    Check();
}


void RESULT_VIEW::SetParts( wxWindow* aFrame, std::vector<RESULT_PART> aParts )
{
    if( std::none_of( aParts.begin(), aParts.end(), []( const RESULT_PART& p ) { return wxFileName( p.project ).SameAs( wxFileName( g_project ) ); } ) )
        return;

    std::vector<PART> parts;

    for( RESULT_PART& one : aParts )
    {
        if( wxFileName( one.project ).SameAs( wxFileName( g_project ) ) )
            one.project = g_project;

        PART* before = PartOf( one.project );
        PART  part = before ? *before : PART{ one.project };
        part.name = one.name;
        parts.push_back( std::move( part ) );
    }

    g_frame = aFrame;
    g_parts = std::move( parts );
    Check();
}


void RESULT_VIEW::SetHands( std::function<void( const wxString&, const wxString& )> aOpen,
                            std::function<void( const wxString&, const wxString& )> aMenu, std::function<bool( const wxString&, bool )> aEdit )
{
    g_edit = std::move( aEdit );
    g_hand = std::move( aOpen );
    g_menu = std::move( aMenu );
}


void RESULT_VIEW::ShowMade( wxWindow* aFrame, bool aBoard, const wxString& aPath, bool aGo )
{
    if( g_project.IsEmpty() )
        return;

    g_made[aBoard] = aPath;

    if( aGo )
    {
        g_wanted = aPath;
        g_solid = aBoard;

        if( RESULT_VIEW* view = Find( aFrame ) )
            view->pick( false );
    }

    ShowProject( aFrame, wxString( g_project ) );
}


bool RESULT_VIEW::Open( wxWindow* aFrame, const wxString& aFile )
{
    RESULT_VIEW* view = Find( aFrame );

    if( !view )
        return false;

    // Puede no estar guardada todavía: se irá a ella en cuanto esté.
    g_wanted = aFile;
    g_solid = false;
    view->pick( false );

    if( wxFileName( g_project ).GetPath() == wxFileName( aFile ).GetPath() )
        ShowProject( aFrame, wxString( g_project ) );
    else
        view->Renew();

    return true;
}


void RESULT_VIEW::SetResearch( std::function<void( bool )> aShow )
{
    g_research = std::move( aShow );
}


void RESULT_VIEW::ResearchShown( wxWindow* aFrame, bool aShown )
{
    if( RESULT_VIEW* view = Find( aFrame ) )
        view->pick( aShown );
    else
        g_reading = aShown;
}


void RESULT_VIEW::pick( bool aResearch )
{
    if( std::exchange( g_reading, aResearch ) != aResearch )
    {
        // Lo que se estuviera editando se guarda.
        if( aResearch )
            rest();

        if( g_research )
            g_research( aResearch );
    }

    m_tabs->SetSelection( aResearch );

    if( m_canvas )
        m_canvas->Show( !aResearch );

    if( m_fab )
        m_fab->Show( !aResearch && m_shot.fab );

    seat();
    Refresh();
}


wxRect RESULT_VIEW::Below() const
{
    const int head = FromDIP( 36 );
    return wxRect( GetScreenPosition() + wxPoint( 1, head ), wxSize( std::max( 1, GetClientSize().x - 2 ), std::max( 1, GetClientSize().y - head - 1 ) ) );
}


void RESULT_VIEW::SetAsk( std::function<void( const wxString& )> aAsk )
{
    g_ask = std::move( aAsk );
}


void RESULT_VIEW::Ask( const wxString& aText )
{
    if( g_ask )
        g_ask( aText );
}


bool RESULT_VIEW::Any()
{
    return !g_shots.empty();
}


void RESULT_VIEW::Renew()
{
    // La copia de lo que hizo la IA está en otra carpeta, pero sus hojas se llaman igual.
    auto same = []( const wxString& aOne, const wxString& aOther ) { return wxFileName( aOne ).GetFullName().IsSameAs( wxFileName( aOther ).GetFullName(), false ); };

    for( size_t i = 0; !g_wanted.IsEmpty() && i < g_shots.size(); ++i )
    {
        if( g_shots[i].source == g_wanted || ( g_shots[i].project == g_project && same( g_shots[i].source, g_wanted ) ) )
        {
            g_wanted.clear();

            if( g_solid && g_shots[i].board && i + 1 < g_shots.size() && g_shots[i + 1].solid )
                ++i;

            show( static_cast<int>( i ) );
            return;
        }
    }

    for( size_t i = 0; !m_shot.project.IsEmpty() && i < g_shots.size(); ++i )
    {
        const RESULT_SHOT& shot = g_shots[i];

        if( shot.project != m_shot.project || shot.title != m_shot.title || shot.path != m_shot.path || !same( shot.source, m_shot.source ) )
            continue;

        if( shot == m_shot )
        {
            m_index = static_cast<int>( i );
            Refresh();
        }
        else
        {
            // La misma hoja con cambios: se queda donde se estaba mirando.
            show( static_cast<int>( i ), true );
        }

        return;
    }

    // La primera de la placa abierta.
    int first = 0;

    while( first + 1 < static_cast<int>( g_shots.size() ) && g_shots[first].project != g_project )
        ++first;

    show( !g_shots.empty() && g_shots[first].project == g_project ? first : 0 );
}


void RESULT_VIEW::seat()
{
    const bool any = !g_reading && m_index < static_cast<int>( g_shots.size() );
    m_tabs->SetSize( m_tabs->GetBestSize() );
    m_tabs->SetPosition( wxPoint( FromDIP( 6 ), ( FromDIP( 36 ) - m_tabs->GetSize().y ) / 2 ) );
    m_up->Show( any && parent() >= 0 );
    m_flip->Show( any && m_shot.solid );
    m_edit->Show( any && !m_nested && g_edit && !m_shot.solid && !m_shot.fab );
    m_done->Show( !!m_nested );

    m_editor->Show( any );
    m_editor->SetLabel( m_shot.fab ? T( "Abrir en su ventana" ) : T( "Abrir en el editor" ) );

    for( FLAT_BUTTON* button : { m_less, m_fit, m_plus } )
        button->Show( any && !m_shot.fab );

    const std::initializer_list<FLAT_BUTTON*> all = { m_plus, m_fit, m_less, m_flip, m_editor, m_edit, m_done, m_up };
    const int                                 from = m_tabs->GetRect().GetRight() + FromDIP( 8 );
    int                                       x = GetClientSize().x - FromDIP( 6 );

    // En un panel estrecho sobran los que ya hacen la rueda y el doble clic.
    for( FLAT_BUTTON* spare : { m_less, m_plus, m_fit } )
    {
        int need = 0;

        for( FLAT_BUTTON* button : all )
            need += button->IsShown() ? button->GetBestSize().x : 0;

        if( x - need < from )
            spare->Hide();
    }

    for( FLAT_BUTTON* button : all )
    {
        if( !button->IsShown() )
            continue;

        button->SetSize( button->GetBestSize() );
        x -= button->GetSize().x;
        button->SetPosition( wxPoint( x, ( FromDIP( 36 ) - button->GetSize().y ) / 2 ) );
    }

    if( m_canvas )
        m_canvas->SetSize( stage() );

    if( m_fab )
        m_fab->SetSize( stage() );

    if( m_nested )
        FitNested( m_nested, stage() );
}


void RESULT_VIEW::show( int aIndex, bool aKeep )
{
    const int count = static_cast<int>( g_shots.size() );
    m_index = std::clamp( aIndex, 0, std::max( 0, count - 1 ) );
    m_shot = count ? g_shots[m_index] : RESULT_SHOT();
    m_part = {};
    m_failed = false;

    if( !aKeep )
        m_shownAt = wxGetUTCTimeMillis();

    if( !m_shot.board || m_shot.solid || m_shot.fab || !aKeep )
    {
        m_layers.clear();
        m_layerScroll = 0;
    }

    // Leerla espera a que se vea: con el panel escondido no gasta nada.
    m_due = count > 0;
    m_keep = aKeep;

    if( !count && m_canvas )
    {
        m_canvas->Hide();
        m_canvas = nullptr;
    }

    if( m_fab && !m_shot.fab )
        m_fab->Hide();

    seat();
    Refresh();
}


void RESULT_VIEW::load()
{
    if( g_reading || !std::exchange( m_due, false ) || m_index >= static_cast<int>( g_shots.size() ) )
        return;

    if( m_nested )
    {
        // Otra hoja del mismo esquema: se va a ella sin dejar de editar.
        if( m_shot.project == m_nestProject && m_shot.board == m_nestBoard && !m_shot.solid && !m_shot.fab )
        {
            const LIVE_SOURCE from = source();
            m_canvas->Lead( m_nested, m_keep ? nullptr : &from );
            m_layers = m_canvas->Layers();
            seat();
            Refresh();
            return;
        }

        const int  to = m_index;
        const bool keep = m_keep;
        rest();
        show( to, keep );
        m_due = false;
    }

    if( m_shot.fab )
    {
        if( m_canvas )
            m_canvas->Hide();

        m_canvas = nullptr;

        if( !m_fab )
        {
            m_fab = new FAB_PAGE( this );
            m_fab->OnAskAssistant = &RESULT_VIEW::Ask;
        }

        m_fab->Load( m_shot.root );
        m_fab->Show();
        seat();
        Refresh();
        return;
    }

    const int     kind = m_shot.solid ? 2 : m_shot.board ? 1 : 0;
    LIVE_CANVAS*& canvas = m_canvases[kind];
    wxBusyCursor  busy;

    if( !canvas )
    {
        KIWAY_HOLDER* holder = dynamic_cast<KIWAY_HOLDER*>( wxGetTopLevelParent( this ) );

        try
        {
            if( KIFACE* face = holder ? holder->Kiway().KiFACE( kind ? KIWAY::FACE_PCB : KIWAY::FACE_SCH ) : nullptr )
                canvas = static_cast<LIVE_CANVAS*>( face->CreateKiWindow( this, kind == 2 ? LIVE_SOLID : kind ? LIVE_BOARD : LIVE_SHEET, &holder->Kiway() ) );
        }
        catch( ... )
        {
        }

        if( canvas )
        {
            canvas->Hide();
            canvas->OnUp = [this]() { up(); };
            canvas->OnEdit = [this]() { edit(); };
            canvas->OnSheet = [this]( const wxString& aName )
            {
                if( const int child = childOf( aName ); child >= 0 )
                    show( child );
            };
            canvas->OnPart = [this]( const LIVE_PART* aPart )
            {
                m_part = aPart ? *aPart : LIVE_PART();
                seat();
                Refresh();
            };
        }
    }

    const LIVE_SOURCE from = source();
    LIVE_CANVAS*      before = m_canvas;
    m_canvas = canvas;

    if( canvas )
        canvas->SetSize( stage() );

    m_failed = !canvas || !canvas->Open( from, m_keep && before == canvas );

    if( before && ( before != canvas || m_failed ) )
        before->Hide();

    if( m_failed )
        m_canvas = nullptr;
    else
        canvas->Show();

    m_layers = m_canvas ? m_canvas->Layers() : std::vector<LIVE_LAYER>();
    seat();
    Refresh();
}


wxRect RESULT_VIEW::column() const
{
    const int head = FromDIP( 36 );
    int       wide = 0;

    // Lo que piden los nombres, sin comerse el dibujo. Contraer algo no la encoge.
    for( const RESULT_SHOT& shot : g_shots )
        wide = std::max( wide, GetTextExtent( shot.title ).x + FromDIP( ( shot.blank ? 104 : 62 ) + 14 * std::min( shot.depth + ( g_parts.size() > 1 ), 7 ) ) );

    for( const PART& part : g_parts )
        wide = std::max( wide, g_parts.size() > 1 ? GetTextExtent( part.name ).x + FromDIP( 44 ) : 0 );

    wide = !g_reading && ( g_shots.size() > 1 || g_parts.size() > 1 )
                   ? std::clamp( wide, FromDIP( 110 ), std::max( FromDIP( 110 ), GetClientSize().x / 3 ) ) : 0;
    return wxRect( 0, head, wide, std::max( 0, GetClientSize().y - head ) );
}


wxRect RESULT_VIEW::layers() const
{
    const wxRect all = column();

    if( m_layers.empty() || !all.width )
        return wxRect();

    // Todas si caben, sin quitarle a la lista más de lo que le sobra o la mitad.
    const int want = static_cast<int>( m_layers.size() ) * FromDIP( 24 ) + FromDIP( 40 );
    const int rows = static_cast<int>( Rows().size() ) * FromDIP( 28 ) + FromDIP( 8 );
    const int tall = std::min( want, std::max( all.height - rows, all.height / 2 ) );
    return wxRect( 0, all.y + all.height - tall, all.width, tall );
}


wxRect RESULT_VIEW::tree() const
{
    wxRect all = column();
    all.height -= layers().height;
    return all;
}


int RESULT_VIEW::layerAt( const wxPoint& aAt ) const
{
    const wxRect box = layers();
    const int    from = aAt.y - box.y - FromDIP( 34 );

    if( !box.Contains( aAt ) || from < 0 )
        return -1;

    const int at = ( from + m_layerScroll ) / FromDIP( 24 );
    return at < static_cast<int>( m_layers.size() ) ? at : -1;
}


wxRect RESULT_VIEW::stage() const
{
    const wxRect left = column();
    const int    gap = FromDIP( 8 ), foot = m_part.ref.IsEmpty() ? 0 : FromDIP( 92 ) + gap;
    return wxRect( left.width + gap, left.y, std::max( 1, GetClientSize().x - left.width - 2 * gap ), std::max( 1, left.height - gap - foot ) );
}


wxRect RESULT_VIEW::card() const
{
    const wxRect area = stage();
    return wxRect( area.x, area.GetBottom() + 1 + FromDIP( 8 ), area.width, FromDIP( 92 ) );
}


int RESULT_VIEW::rowAt( const wxPoint& aAt ) const
{
    if( !tree().Contains( aAt ) )
        return -1;

    const int from = aAt.y - tree().y - FromDIP( 4 ) + m_scroll;
    return from >= 0 && from / FromDIP( 28 ) < static_cast<int>( Rows().size() ) ? from / FromDIP( 28 ) : -1;
}


void RESULT_VIEW::slide( int aTo )
{
    const int all = static_cast<int>( Rows().size() ) * FromDIP( 28 ) + FromDIP( 8 );
    const int to = std::clamp( aTo, 0, std::max( 0, all - tree().height ) );

    if( std::exchange( m_scroll, to ) != to )
        Refresh();
}


void RESULT_VIEW::press( const wxPoint& aAt )
{
    const std::vector<ROW> rows = Rows();
    const int              at = rowAt( aAt );

    if( at < 0 )
        return;

    const ROW& row = rows[at];

    // Una placa se pliega entera; una hoja, solo por su flecha.
    if( row.kids && ( row.shot < 0 || aAt.x < FromDIP( 24 + 14 * std::min( row.depth, 7 ) ) ) )
    {
        g_open[row.key] = !row.open;
        RememberOpen( "visor." + std::string( row.key.ToUTF8() ), !row.open );
        slide( m_scroll );
        Refresh();
    }
    else if( row.shot >= 0 )
    {
        show( row.shot );
    }
}


void RESULT_VIEW::menu( const wxPoint& aAt )
{
    const std::vector<ROW> rows = Rows();
    const int              at = rowAt( aAt );

    if( at < 0 || !g_menu )
        return;

    const wxString project = g_parts[rows[at].part].project;
    const wxString file = rows[at].shot >= 0 ? OnDisk( g_shots[rows[at].shot] ) : wxString();
    CallAfter( [project, file]() { g_menu( project, file ); } );
}


int RESULT_VIEW::childOf( const wxString& aName ) const
{
    for( size_t i = m_index + 1; i < g_shots.size() && !g_shots[i].board && g_shots[i].depth > m_shot.depth; ++i )
    {
        if( g_shots[i].depth == m_shot.depth + 1 && g_shots[i].title == aName )
            return static_cast<int>( i );
    }

    return -1;
}


int RESULT_VIEW::parent() const
{
    if( m_index >= static_cast<int>( g_shots.size() ) || g_shots[m_index].board )
        return -1;

    for( int i = m_index - 1; i >= 0 && !g_shots[i].board; --i )
    {
        if( g_shots[i].depth < g_shots[m_index].depth )
            return i;
    }

    return -1;
}


void RESULT_VIEW::up()
{
    if( const int to = parent(); to >= 0 )
        show( to );
}


void RESULT_VIEW::onMouse( wxMouseEvent& aEvent )
{
    aEvent.Skip();
    const wxPoint at = aEvent.GetPosition();
    const int     row = aEvent.Leaving() ? -1 : rowAt( at );
    const bool    ask = !aEvent.Leaving() && !m_part.ref.IsEmpty() && g_ask && askButton().Contains( at );

    if( std::exchange( m_hover, row ) != row )
        Refresh();

    const int layer = aEvent.Leaving() ? -1 : layerAt( at );

    if( std::exchange( m_layerHover, layer ) != layer )
        Refresh();

    SetCursor( row >= 0 || layer >= 0 || ask ? wxCursor( wxCURSOR_HAND ) : wxNullCursor );

    if( aEvent.LeftDown() || aEvent.LeftDClick() )
    {
        if( row >= 0 )
        {
            press( at );
        }
        else if( layer >= 0 && m_canvas )
        {
            // El ojo la enciende o la apaga; el nombre la pone encima.
            if( at.x < FromDIP( 50 ) )
                m_canvas->ShowLayer( m_layers[layer].id, !m_layers[layer].shown );
            else
                m_canvas->TopLayer( m_layers[layer].id );

            m_layers = m_canvas->Layers();
            Refresh();
        }
        else if( ask )
            g_ask( wxString::Format( T( "¿Qué hace %s (%s) en este circuito y por qué se eligió?" ), m_part.ref, m_part.value ) );
    }
    else if( aEvent.RightUp() && row >= 0 )
    {
        menu( at );
    }
}


wxRect RESULT_VIEW::askButton() const
{
    const wxRect box = card();
    return wxRect( box.GetRight() - FromDIP( 102 ), box.y + ( box.height - FromDIP( 32 ) ) / 2, FromDIP( 90 ), FromDIP( 32 ) );
}


void RESULT_VIEW::onPaint()
{
    wxAutoBufferedPaintDC dc( this );
    const THEME&          theme = THEME::Get();
    dc.SetBackground( wxBrush( theme.Bg1() ) );
    dc.Clear();

    const wxSize size = GetClientSize();
    const bool   any = m_index < static_cast<int>( g_shots.size() );

    if( g_reading )
    {
        // Encima va la mesa de investigación; esto se ve si todavía no hay nada en ella.
        dc.SetFont( theme.Font() );
        dc.SetTextForeground( theme.Muted() );
        dc.DrawLabel( T( "Aún no hay nada investigado.\nAquí quedan las hojas de datos que lea la IA y lo que saque de cada una." ), wxRect( size ),
                      wxALIGN_CENTER );
        dc.SetPen( wxPen( theme.Line() ) );
        dc.SetBrush( *wxTRANSPARENT_BRUSH );
        dc.DrawRectangle( 0, 0, size.x, size.y );
        return;
    }

    if( m_due )
        CallAfter( [this]() { load(); } );

    if( !m_part.ref.IsEmpty() )
    {
        if( std::unique_ptr<wxGraphicsContext> gc( wxGraphicsContext::Create( dc ) ); gc )
        {
            const wxRect box = card(), button = askButton();
            const int    pad = FromDIP( 14 ), wide = box.width - 2 * pad - FromDIP( 104 );
            FillRoundRect( gc.get(), wxRect2DDouble( box ), FromDIP( 10 ), theme.Bg3(), theme.Line() );
            gc->Flush();

            dc.SetFont( theme.BoldFont() );
            dc.SetTextForeground( theme.Text() );
            const int line = dc.GetCharHeight();
            dc.DrawText( wxControl::Ellipsize( m_part.ref + T( "  ·  " ) + m_part.value, dc, wxELLIPSIZE_END, wide, wxELLIPSIZE_FLAGS_NONE ),
                         box.x + pad, box.y + FromDIP( 12 ) );
            dc.SetFont( theme.SmallFont() );
            dc.SetTextForeground( theme.Muted() );

            // Lo que dice de ella su ficha, en dos líneas.
            wxString lines[2];
            int      at = 0;

            for( wxStringTokenizer words( m_part.about.IsEmpty() ? T( "Sin descripción" ) : m_part.about, wxS( " " ) ); words.HasMoreTokens(); )
            {
                const wxString word = words.GetNextToken();

                if( at == 0 && dc.GetTextExtent( lines[0] + wxS( " " ) + word ).x > wide )
                    at = 1;

                lines[at] += ( lines[at].IsEmpty() ? wxString() : wxString( wxS( " " ) ) ) + word;
            }

            for( int i = 0; i < 2; ++i )
            {
                dc.DrawText( wxControl::Ellipsize( lines[i], dc, wxELLIPSIZE_END, wide, wxELLIPSIZE_FLAGS_NONE ), box.x + pad,
                             box.y + FromDIP( 16 ) + line + i * dc.GetCharHeight() );
            }

            FillRoundRect( gc.get(), wxRect2DDouble( button ), FromDIP( 8 ), theme.Accent() );
            gc->Flush();
            dc.SetFont( theme.Font() );
            dc.SetTextForeground( theme.OnAccent() );
            dc.DrawLabel( T( "Preguntar" ), button, wxALIGN_CENTER );
        }
    }

    if( !m_canvas && !( m_shot.fab && m_fab ) )
    {
        dc.SetFont( theme.Font() );
        dc.SetTextForeground( theme.Muted() );
        dc.DrawLabel( !any ? T( "Pide algo en el chat.\nAquí verás cómo va y cómo queda." )
                      : m_failed ? T( "No pude leer este archivo. Ábrelo en el editor para ver qué le pasa." ) : T( "Preparando el dibujo…" ),
                      any ? stage() : wxRect( size ), wxALIGN_CENTER );
    }

    if( tree().width )
    {
        std::unique_ptr<wxGraphicsContext> gc( wxGraphicsContext::Create( dc ) );
        const int                          tall = FromDIP( 28 ), icon = FromDIP( 16 );
        const std::vector<ROW>             rows = Rows();
        int                                y = tree().y + FromDIP( 4 ) - m_scroll;
        const wxDCClipper                  clip( dc, tree() );

        if( gc )
            gc->Clip( tree() );

        dc.SetFont( theme.Font() );

        auto name = [&]( const wxString& aText, int aX, const wxColour& aColour )
        {
            dc.SetTextForeground( aColour );
            dc.DrawText( wxControl::Ellipsize( aText, dc, wxELLIPSIZE_END, std::max( 1, tree().width - aX - FromDIP( 8 ) ), wxELLIPSIZE_FLAGS_NONE ),
                         aX, y + ( tall - dc.GetCharHeight() ) / 2 );
        };

        for( int i = 0; i < static_cast<int>( rows.size() ); ++i, y += tall )
        {
            const ROW& row = rows[i];
            const int  x = FromDIP( 24 + 14 * std::min( row.depth, 7 ) );
            const bool here = row.shot >= 0 && row.shot == m_index;

            if( y + tall < tree().y || y > tree().GetBottom() )
                continue;

            if( gc && ( here || i == m_hover ) )
            {
                FillRoundRect( gc.get(), wxRect2DDouble( FromDIP( 4 ), y + 1, tree().width - FromDIP( 6 ), tall - 2 ), FromDIP( 6 ),
                               here ? theme.Bg3() : theme.Bg2() );
            }

            if( gc && row.kids )
            {
                const double s = FromDIP( 11 );
                gc->PushState();
                gc->Translate( ( row.shot < 0 ? FromDIP( 14 ) : x - FromDIP( 9 ) ), y + tall / 2.0 );

                if( !row.open )
                    gc->Rotate( -M_PI / 2 );

                DrawIcon( gc.get(), ICON::CHEVRON_DOWN, wxRect2DDouble( -s / 2, -s / 2, s, s ), theme.Muted() );
                gc->PopState();
            }

            if( gc )
                gc->Flush();

            if( row.shot < 0 )
            {
                name( g_parts[row.part].name, x, theme.Text() );
                continue;
            }

            const RESULT_SHOT& shot = g_shots[row.shot];

            if( shot.blank && gc )
            {
                const wxString said = T( "vacía" );
                DrawIcon( gc.get(), ICON::BLANK, wxRect2DDouble( x, y + ( tall - icon ) / 2.0, icon, icon ), theme.Dim() );
                gc->Flush();
                dc.SetFont( theme.SmallFont() );
                const int wide = dc.GetTextExtent( said ).x, left = x + icon + FromDIP( 6 );
                dc.SetTextForeground( theme.Dim() );
                dc.DrawText( said, tree().width - wide - FromDIP( 8 ), y + ( tall - dc.GetCharHeight() ) / 2 );
                dc.SetFont( theme.Font() );
                dc.SetTextForeground( theme.Muted() );
                dc.DrawText( wxControl::Ellipsize( shot.title, dc, wxELLIPSIZE_END, std::max( 1, tree().width - left - wide - FromDIP( 14 ) ), wxELLIPSIZE_FLAGS_NONE ),
                             left, y + ( tall - dc.GetCharHeight() ) / 2 );
                continue;
            }

            dc.DrawBitmap( KiBitmapBundle( shot.fab ? BITMAPS::icon_gerbview_24 : shot.board ? BITMAPS::icon_pcbnew_24 : BITMAPS::icon_eeschema_24 ).GetBitmap( wxSize( icon, icon ) ),
                           x, y + ( tall - icon ) / 2, true );
            name( shot.title, x + icon + FromDIP( 6 ), theme.Text() );
        }
    }

    if( const wxRect box = layers(); box.height )
    {
        const int  tall = FromDIP( 24 ), top = box.y + FromDIP( 34 );
        const auto used = std::count_if( m_layers.begin(), m_layers.end(), []( const LIVE_LAYER& l ) { return l.used; } );
        const auto copper = used ? used : std::count_if( m_layers.begin(), m_layers.end(), []( const LIVE_LAYER& l ) { return l.copper; } );
        dc.SetPen( wxPen( theme.Line() ) );
        dc.DrawLine( FromDIP( 10 ), box.y, box.width - FromDIP( 4 ), box.y );
        dc.SetFont( theme.BoldFont() );
        dc.SetTextForeground( theme.Text() );
        dc.DrawText( T( "Capas" ), FromDIP( 12 ), box.y + ( FromDIP( 34 ) - dc.GetCharHeight() ) / 2 );
        const int after = FromDIP( 20 ) + dc.GetTextExtent( T( "Capas" ) ).x;
        dc.SetFont( theme.SmallFont() );
        dc.SetTextForeground( theme.Muted() );
        dc.DrawText( wxString::Format( T( "%d de cobre" ), static_cast<int>( copper ) ), after, box.y + ( FromDIP( 34 ) - dc.GetCharHeight() ) / 2 );
        dc.SetFont( theme.Font() );

        const wxDCClipper                  clip( dc, wxRect( 0, top, box.width, std::max( 1, box.GetBottom() + 1 - top ) ) );
        std::unique_ptr<wxGraphicsContext> gc( wxGraphicsContext::Create( dc ) );

        if( gc )
            gc->Clip( 0, top, box.width, box.GetBottom() + 1 - top );

        for( int i = 0, y = top - m_layerScroll; i < static_cast<int>( m_layers.size() ); ++i, y += tall )
        {
            const LIVE_LAYER& layer = m_layers[i];

            if( !gc || y + tall < top || y > box.GetBottom() )
                continue;

            if( layer.top || i == m_layerHover )
            {
                FillRoundRect( gc.get(), wxRect2DDouble( FromDIP( 4 ), y + 1, box.width - FromDIP( 6 ), tall - 2 ), FromDIP( 6 ),
                               layer.top ? theme.Bg3() : theme.Bg2() );
            }

            const double chip = FromDIP( 11 ), eye = FromDIP( 14 ), middle = y + tall / 2.0;
            FillRoundRect( gc.get(), wxRect2DDouble( FromDIP( 12 ), middle - chip / 2, chip, chip ), FromDIP( 3 ), layer.colour );
            DrawIcon( gc.get(), layer.shown ? ICON::EYE : ICON::EYE_OFF, wxRect2DDouble( FromDIP( 31 ), middle - eye / 2, eye, eye ),
                      layer.shown ? theme.Text() : theme.Dim() );
            gc->Flush();
            dc.SetTextForeground( layer.shown ? theme.Text() : theme.Dim() );
            dc.DrawText( wxControl::Ellipsize( layer.name, dc, wxELLIPSIZE_END, std::max( 1, box.width - FromDIP( 60 ) ), wxELLIPSIZE_FLAGS_NONE ),
                         FromDIP( 53 ), y + ( tall - dc.GetCharHeight() ) / 2 );
        }
    }

    dc.SetPen( wxPen( theme.Line() ) );
    dc.SetBrush( *wxTRANSPARENT_BRUSH );
    dc.DrawRectangle( 0, 0, size.x, size.y );
}

} // namespace AI_DOCK
