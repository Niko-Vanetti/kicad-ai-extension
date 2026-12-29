/*
 * KiCad AI - paneles nativos de IA para KiCad
 * Copyright (C) 2026 Niko Vanetti y colaboradores
 * SPDX-License-Identifier: GPL-3.0-or-later
 */

#include "ai_result_view.h"
#include "ai_dock.h"
#include "ai_dock_theme.h"
#include "ai_dock_widgets.h"

#include <algorithm>
#include <climits>
#include <cmath>
#include <map>
#include <memory>
#include <utility>

#include <bitmaps.h>
#include <wx/bmpbndl.h>
#include <wx/dcbuffer.h>
#include <wx/dcmemory.h>
#include <wx/dir.h>
#include <wx/ffile.h>
#include <wx/filename.h>
#include <wx/graphics.h>
#include <wx/log.h>
#include <wx/process.h>
#include <wx/stdpaths.h>
#include <wx/tokenzr.h>
#include <wx/utils.h>
#include <wx/weakref.h>

namespace AI_DOCK
{

namespace
{

/// Lo exportado de una placa.
struct PART
{
    wxString                 project;
    wxString                 name;
    wxString                 stamp;             ///< cómo estaban sus archivos
    std::vector<RESULT_SHOT> shots;
    bool                     waiting = false;   ///< hay que exportarla
    bool                     running = false;   ///< exportándose
};

/// Aparte de la ventana: al cambiar de modo se vuelve a crear y lo que se veía sigue.
std::vector<PART>                         g_parts;
std::vector<RESULT_SHOT>                  g_shots;       ///< lo de todas, seguido
wxString                                  g_project;     ///< la placa abierta en KiCad
wxString                                  g_wanted;      ///< la hoja a la que se quiere ir en cuanto esté
wxString                                  g_made[2];     ///< lo último que hizo la IA y puede no estar guardado: esquema y placa
bool                                      g_solid = false;       ///< y verla en 3D
int                                       g_running = 0;         ///< cuántas se exportan a la vez
std::map<wxString, bool>                  g_open;                ///< qué está desplegado en la lista
std::function<void( const wxString&, const wxString& )> g_hand;  ///< abrir en su editor
std::function<void( const wxString&, const wxString& )> g_menu;
std::function<void()>                     g_research;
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


wxString CacheFolder( const wxString& aProject )
{
    wxString home;

    if( !wxGetEnv( wxS( "KICAD_AI_HOME" ), &home ) || home.IsEmpty() )
        home = wxFileName::GetHomeDir() + wxS( "/.kicad-ai" );

    return home + wxS( "/cache/vista/" ) + wxString::Format( wxS( "%zx" ), std::hash<std::string>()( std::string( aProject.ToUTF8() ) ) );
}


/// De dónde salen las hojas y la placa.
struct SOURCES
{
    wxFileName project;
    wxFileName sch;
    wxFileName pcb;
    wxString   stamp;       ///< si no cambia, lo exportado sigue valiendo
    wxString   folder;      ///< donde se exporta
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
    out.folder = CacheFolder( aProject.GetFullPath() ) + wxS( "/" ) + out.stamp;
    return out;
}


/// kicad-cli en segundo plano y sin ventana. aDone se llama al acabar, haya salido bien o no.
void Export( const wxString& aArguments, std::function<void()> aDone )
{
    class RUN : public wxProcess
    {
    public:
        explicit RUN( std::function<void()> aThen ) : wxProcess( wxPROCESS_REDIRECT ), m_then( std::move( aThen ) ) {}

        void OnTerminate( int, int ) override
        {
            m_then();
            delete this;
        }

    private:
        std::function<void()> m_then;
    };

    wxFileName tool( wxStandardPaths::Get().GetExecutablePath() );
    tool.SetName( wxS( "kicad-cli" ) );

    wxLogNull quiet;
    RUN*      run = new RUN( aDone );

    if( wxExecute( wxS( "\"" ) + tool.GetFullPath() + wxS( "\" " ) + aArguments, wxEXEC_ASYNC | wxEXEC_HIDE_CONSOLE, run ) <= 0 )
    {
        delete run;
        aDone();
    }
}


wxString Quoted( const wxString& aPath )
{
    return wxS( " \"" ) + aPath + wxS( "\"" );
}


/// La jerarquía de un esquema, en el orden en que se lee, con el SVG que exportó KiCad para cada hoja.
void Walk( std::vector<RESULT_SHOT>& aOut, const wxString& aProject, const wxFileName& aSheet, const wxString& aFolder, const wxString& aStem,
           const wxString& aTitle, int aDepth )
{
    if( aDepth > 8 || aOut.size() > 80 )
        return;

    const SHEET_INFO info = ReadSheet( ReadFile( aSheet.GetFullPath() ) );
    const wxString   svg = aFolder + wxS( "/" ) + aStem + wxS( ".svg" );

    // La principal sale aunque aún no tenga nada: es la que se abre para empezar.
    if( ( !aDepth || !info.links.empty() || !info.parts.empty() ) && wxFileName::FileExists( svg ) )
        aOut.push_back( { aProject, false, aTitle, svg, aDepth, aSheet.GetFullPath() } );

    for( const SHEET_LINK& link : info.links )
    {
        wxFileName child( wxString::FromUTF8( link.file ) );
        wxString   name = wxString::FromUTF8( link.name );
        child.MakeAbsolute( aSheet.GetPath() );
        wxString   part = name;

        for( const char bad : std::string( "\\/:*?\"<>|" ) )
            part.Replace( wxString( bad ), wxS( "_" ) );

        Walk( aOut, aProject, child, aFolder, aStem + wxS( "-" ) + part, name, aDepth + 1 );
    }
}


/// Lo que ya hay exportado de una placa.
std::vector<RESULT_SHOT> ShotsOf( const SOURCES& aFrom )
{
    std::vector<RESULT_SHOT> shots;
    const wxString           project = aFrom.project.GetFullPath(), name = aFrom.project.GetName();

    if( const wxString board = aFrom.folder + wxS( "/placa.svg" ); wxFileName::FileExists( board ) )
    {
        shots.push_back( { project, true, name, board, 0, aFrom.pcb.GetFullPath() } );
        shots.push_back( { project, true, T( "Vista en 3D" ), aFrom.folder + wxS( "/vista3d.png" ), 0, aFrom.pcb.GetFullPath(), true } );
    }

    if( aFrom.sch.FileExists() )
        Walk( shots, project, aFrom.sch, aFrom.folder, aFrom.sch.GetName(), name, 0 );

    return shots;
}


/// Lo exportado de antes ya no sirve.
void Prune( const SOURCES& aFrom )
{
    wxLogNull             quiet;
    const wxString        home = CacheFolder( aFrom.project.GetFullPath() );
    std::vector<wxString> stale;
    wxString              name;
    wxDir                 dir( home );

    for( bool more = dir.IsOpened() && dir.GetFirst( &name, wxEmptyString, wxDIR_DIRS ); more; more = dir.GetNext( &name ) )
    {
        if( name != aFrom.stamp )
            stale.push_back( home + wxS( "/" ) + name );
    }

    dir.Close();

    for( const wxString& path : stale )
        wxFileName::Rmdir( path, wxPATH_RMDIR_RECURSIVE );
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
        wxWindow( aParent, wxID_ANY, wxDefaultPosition, wxDefaultSize, wxFULL_REPAINT_ON_RESIZE, RESULT_WINDOW_NAME ),
        m_timer( this )
{
    SetBackgroundStyle( wxBG_STYLE_PAINT );
    SetBackgroundColour( THEME::Get().Bg1() );
    SetFont( THEME::Get().Font() );
    SetMinSize( FromDIP( wxSize( 200, 380 ) ) );

    m_up = new FLAT_BUTTON( this, wxID_ANY, T( "‹" ), FLAT_BUTTON::KIND::GHOST );
    m_up->SetSquare( FromDIP( 28 ) );
    m_up->SetToolTip( T( "Volver a la hoja de la que cuelga" ) );
    m_up->Bind( wxEVT_BUTTON, [this]( wxCommandEvent& ) { up(); } );
    m_research = new FLAT_BUTTON( this, wxID_ANY, T( "Investigación" ), FLAT_BUTTON::KIND::GHOST );
    m_research->SetToolTip( T( "Volver a ver las hojas que leyó la IA y lo que sacó de ellas" ) );
    m_research->Bind( wxEVT_BUTTON, []( wxCommandEvent& ) { if( g_research ) g_research(); } );
    m_editor = new FLAT_BUTTON( this, wxID_ANY, T( "Abrir en el editor" ), FLAT_BUTTON::KIND::GHOST );
    m_editor->Bind( wxEVT_BUTTON,
                    [this]( wxCommandEvent& )
                    {
                        if( g_hand && m_picture )
                            g_hand( m_shot.project, OnDisk( m_shot ) );
                    } );
    m_less = new FLAT_BUTTON( this, wxID_ANY, T( "−" ), FLAT_BUTTON::KIND::GHOST );
    m_fit = new FLAT_BUTTON( this, wxID_ANY, T( "Ver entero" ), FLAT_BUTTON::KIND::GHOST );
    m_plus = new FLAT_BUTTON( this, wxID_ANY, wxS( "+" ), FLAT_BUTTON::KIND::GHOST );
    m_less->SetToolTip( T( "Alejar" ) );
    m_plus->SetToolTip( T( "Acercar" ) );

    for( FLAT_BUTTON* button : { m_less, m_plus } )
        button->SetSquare( FromDIP( 28 ) );

    auto centre = [this]() { return stage().GetPosition() + stage().GetSize() / 2; };
    m_less->Bind( wxEVT_BUTTON, [this, centre]( wxCommandEvent& ) { zoom( 1 / 1.5, centre() ); } );
    m_plus->Bind( wxEVT_BUTTON, [this, centre]( wxCommandEvent& ) { zoom( 1.5, centre() ); } );
    m_fit->Bind( wxEVT_BUTTON, [this]( wxCommandEvent& ) { m_fits = true; go( whole() ); } );

    m_painter = std::make_unique<PICTURE_PAINTER>(
            [this]( const PICTURE_PAINTER::JOB& aJob, std::vector<unsigned char> aPixels )
            {
                auto pixels = std::make_shared<std::vector<unsigned char>>( std::move( aPixels ) );
                CallAfter(
                        [this, job = aJob, pixels]()
                        {
                            if( job.picture != m_picture )
                                return;

                            m_drawn = wxBitmap( wxImage( job.size, pixels->data(), true ) );
                            m_drawnAt = { job.x + job.size.x / job.scale / 2, job.y + job.size.y / job.scale / 2, job.scale };
                            Refresh();
                        } );
            } );

    Bind( wxEVT_PAINT, [this]( wxPaintEvent& ) { onPaint(); } );
    Bind( wxEVT_TIMER, [this]( wxTimerEvent& ) { beat(); }, m_timer.GetId() );
    Bind( wxEVT_SIZE,
          [this]( wxSizeEvent& aEvent )
          {
              aEvent.Skip();
              seat();

              if( m_picture )
                  go( m_fits ? whole() : hold( m_to ), true );
          } );
    Bind( wxEVT_MOUSEWHEEL,
          [this]( wxMouseEvent& e )
          {
              if( tree().Contains( e.GetPosition() ) )
                  slide( m_scroll - e.GetWheelRotation() * FromDIP( 28 ) * 3 / 120 );
              else if( stage().Contains( e.GetPosition() ) )
                  zoom( std::pow( 1.25, e.GetWheelRotation() / 120.0 ), e.GetPosition() );
          } );

    for( const auto& type : { wxEVT_MOTION, wxEVT_LEFT_DOWN, wxEVT_LEFT_DCLICK, wxEVT_LEFT_UP, wxEVT_RIGHT_UP, wxEVT_LEAVE_WINDOW } )
        Bind( type, &RESULT_VIEW::onMouse, this );

    Bind( wxEVT_MOUSE_CAPTURE_LOST, [this]( wxMouseCaptureLostEvent& ) { m_down = m_moving = false; } );
    show( 0 );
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


void Pump();


/// Exporta una placa entera: primero las hojas, que salen antes, y luego la placa.
void Run( const SOURCES& aFrom )
{
    auto keep = [from = aFrom]( bool aDone )
    {
        PART* part = PartOf( from.project.GetFullPath() );

        if( part && aDone )
            part->running = false;

        if( part && part->stamp == from.stamp )
        {
            part->shots = ShotsOf( from );
            Join();

            if( aDone )
                Prune( from );
        }
    };

    auto finish = [from = aFrom, keep]()
    {
        wxFFile( from.folder + wxS( "/listo" ), wxS( "w" ) ).Write( wxS( "1" ) );
        --g_running;
        keep( true );
        Pump();
    };

    auto board = [from = aFrom, keep, finish]()
    {
        keep( false );

        if( ReadFile( from.pcb.GetFullPath() ).find( "(footprint " ) == std::string::npos )
        {
            finish();
            return;
        }

        Export( wxS( "pcb export svg --mode-single --page-size-mode 2 --exclude-drawing-sheet "
                     "-l F.Cu,F.Mask,F.Silkscreen,Edge.Cuts -o" )
                        + Quoted( from.folder + wxS( "/placa.svg" ) ) + Quoted( from.pcb.GetFullPath() ),
                finish );
    };

    ++g_running;
    wxFileName::Mkdir( aFrom.folder, wxS_DIR_DEFAULT, wxPATH_MKDIR_FULL );

    if( aFrom.sch.FileExists() )
        Export( wxS( "sch export svg --exclude-drawing-sheet -o" ) + Quoted( aFrom.folder ) + Quoted( aFrom.sch.GetFullPath() ), board );
    else
        board();
}


/// La siguiente que espere: antes la abierta, y nunca más de dos a la vez.
void Pump()
{
    while( g_running < 2 )
    {
        PART* next = nullptr;

        for( PART& part : g_parts )
        {
            if( part.waiting && !part.running && ( !next || part.project == g_project ) )
                next = &part;
        }

        if( !next )
            return;

        const SOURCES from = Look( wxFileName( next->project ) );
        next->waiting = false;
        next->running = true;
        next->stamp = from.stamp;
        Run( from );
    }
}


/// Mira si algo cambió en el disco.
void Check()
{
    for( PART& part : g_parts )
    {
        const SOURCES from = Look( wxFileName( part.project ) );

        if( from.stamp == part.stamp )
            continue;

        if( wxFileName::FileExists( from.folder + wxS( "/listo" ) ) )
        {
            part.stamp = from.stamp;
            part.shots = ShotsOf( from );
            part.waiting = false;
        }
        else
        {
            part.waiting = true;
        }
    }

    Join();
    Pump();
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
        g_research = nullptr;
        g_parts.clear();
        Join();
        return;
    }

    project.SetExt( wxS( "kicad_pro" ) );

    if( project.GetFullPath() != g_project )
    {
        g_research = nullptr;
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
                            std::function<void( const wxString&, const wxString& )> aMenu )
{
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
    }

    ShowProject( aFrame, wxString( g_project ) );
}


bool RESULT_VIEW::Open( wxWindow* aFrame, const wxString& aFile )
{
    RESULT_VIEW* view = Find( aFrame );

    if( !view )
        return false;

    // Todavía puede no estar exportada: se irá a ella en cuanto esté.
    g_wanted = aFile;
    g_solid = false;

    if( wxFileName( g_project ).GetPath() == wxFileName( aFile ).GetPath() )
        ShowProject( aFrame, wxString( g_project ) );
    else
        view->Renew();

    return true;
}


void RESULT_VIEW::SetResearch( wxWindow* aFrame, std::function<void()> aShow )
{
    g_research = std::move( aShow );

    if( RESULT_VIEW* view = Find( aFrame ) )
        view->seat();
}


void RESULT_VIEW::SetAsk( std::function<void( const wxString& )> aAsk )
{
    g_ask = std::move( aAsk );
}


void RESULT_VIEW::SetEditors( bool aShow )
{
    m_editors = aShow;
    seat();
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

            if( g_solid && g_shots[i].board && i + 1 < g_shots.size() && g_shots[i + 1].make )
                ++i;

            show( static_cast<int>( i ) );
            return;
        }
    }

    for( size_t i = 0; m_picture && i < g_shots.size(); ++i )
    {
        const RESULT_SHOT& shot = g_shots[i];

        if( shot.project != m_shot.project || shot.title != m_shot.title || shot.depth != m_shot.depth || !same( shot.source, m_shot.source ) )
            continue;

        if( shot == m_shot )
        {
            m_index = static_cast<int>( i );
            Refresh();
            return;
        }

        // La misma hoja con cambios: se queda donde se estaba mirando.
        const LOOKING at = m_to;
        const bool    fits = m_fits;
        show( static_cast<int>( i ) );

        if( m_picture && !fits )
        {
            m_fits = false;
            go( hold( at ), true );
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
    const bool any = static_cast<bool>( m_picture );
    m_up->Show( any && parent() >= 0 );
    m_up->SetSize( m_up->GetBestSize() );
    m_up->SetPosition( wxPoint( FromDIP( 4 ), ( FromDIP( 36 ) - m_up->GetSize().y ) / 2 ) );
    m_research->Show( any && g_research );
    m_editor->Show( any && m_editors );

    for( FLAT_BUTTON* button : { m_less, m_fit, m_plus } )
        button->Show( any );

    int x = GetClientSize().x - FromDIP( 6 );

    for( FLAT_BUTTON* button : { m_plus, m_fit, m_less, m_editor, m_research } )
    {
        if( !button->IsShown() )
            continue;

        button->SetSize( button->GetBestSize() );
        x -= button->GetSize().x;
        button->SetPosition( wxPoint( x, ( FromDIP( 36 ) - button->GetSize().y ) / 2 ) );
    }
}


void RESULT_VIEW::show( int aIndex )
{
    const int count = static_cast<int>( g_shots.size() );
    m_index = std::clamp( aIndex, 0, std::max( 0, count - 1 ) );
    m_picture.reset();
    m_shot = {};
    m_info = {};
    m_drawn = wxBitmap();
    m_link = m_part = m_chosen = m_next = -1;
    m_fits = true;

    if( count )
    {
        const RESULT_SHOT shot = g_shots[m_index];
        m_shot = shot;

        if( shot.make && !wxFileName::FileExists( shot.file ) )
        {
            Export( wxS( "pcb render --side top --quality high --background transparent -w 2400 -h 2400 --zoom 0.9 -o" )
                            + Quoted( shot.file ) + Quoted( shot.source ),
                    [frame = wxWeakRef<wxWindow>( wxGetTopLevelParent( this ) ), shot]()
                    {
                        RESULT_VIEW* view = Find( frame.get() );

                        if( view && view->m_index < static_cast<int>( g_shots.size() ) && g_shots[view->m_index] == shot
                                && wxFileName::FileExists( shot.file ) )
                        {
                            view->show( view->m_index );
                        }
                    } );
        }
        else
        {
            m_picture = PICTURE::Load( shot.file );
        }

        if( !shot.board )
            m_info = ReadSheet( ReadFile( shot.source ) );
    }

    seat();

    if( m_picture )
        go( whole(), true );

    Refresh();
}


wxRect RESULT_VIEW::tree() const
{
    const int head = FromDIP( 36 );
    int       wide = 0;

    // Lo que piden los nombres, sin comerse el dibujo. Contraer algo no la encoge.
    for( const RESULT_SHOT& shot : g_shots )
        wide = std::max( wide, GetTextExtent( shot.title ).x + FromDIP( 62 + 14 * std::min( shot.depth + ( g_parts.size() > 1 ), 7 ) ) );

    for( const PART& part : g_parts )
        wide = std::max( wide, g_parts.size() > 1 ? GetTextExtent( part.name ).x + FromDIP( 44 ) : 0 );

    wide = g_shots.size() > 1 || g_parts.size() > 1
                   ? std::clamp( wide, FromDIP( 110 ), std::max( FromDIP( 110 ), GetClientSize().x * 2 / 5 ) ) : 0;
    return wxRect( 0, head, wide, std::max( 0, GetClientSize().y - head ) );
}


wxRect RESULT_VIEW::stage() const
{
    const wxRect left = tree();
    const int    gap = FromDIP( 8 );
    return wxRect( left.width + gap, left.y, std::max( 1, GetClientSize().x - left.width - 2 * gap ), std::max( 1, left.height - gap ) );
}


wxRect RESULT_VIEW::card() const
{
    const wxRect area = stage();
    const int    gap = FromDIP( 12 ), wide = std::min( FromDIP( 420 ), area.width - 2 * gap ), high = FromDIP( 92 );
    return wxRect( area.x + gap, area.GetBottom() + 1 - gap - high, wide, high );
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


int RESULT_VIEW::childOf( const SHEET_LINK& aLink ) const
{
    wxFileName file( wxString::FromUTF8( aLink.file ) );
    file.MakeAbsolute( wxFileName( g_shots[m_index].source ).GetPath() );

    // La suya: con el mismo nombre y colgando de esta. El mismo archivo puede estar en varios cuadros.
    for( size_t i = m_index + 1; i < g_shots.size() && g_shots[i].depth > g_shots[m_index].depth; ++i )
    {
        if( g_shots[i].depth == g_shots[m_index].depth + 1 && g_shots[i].title == wxString::FromUTF8( aLink.name )
                && wxFileName( g_shots[i].source ).SameAs( file ) )
        {
            return static_cast<int>( i );
        }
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
    const int from = m_index, to = parent();

    if( to < 0 || m_next >= 0 )
        return;

    show( to );

    if( !m_picture )
        return;

    // Se sale por el cuadro por el que se entraría.
    for( const SHEET_LINK& link : m_info.links )
    {
        if( childOf( link ) == from )
        {
            const SHEET_BOX& box = link.box;
            m_now = { box.x + box.w / 2, box.y + box.h / 2, std::min( stage().width / box.w, stage().height / box.h ) };
            go( whole() );
            return;
        }
    }
}


RESULT_VIEW::LOOKING RESULT_VIEW::whole() const
{
    const SHEET_BOX& box = m_picture->Box();
    return { box.x + box.w / 2, box.y + box.h / 2, std::min( stage().width / box.w, stage().height / box.h ) };
}


/// Que el dibujo no se vaya de la vista.
RESULT_VIEW::LOOKING RESULT_VIEW::hold( LOOKING aView ) const
{
    const SHEET_BOX& box = m_picture->Box();
    const double     least = whole().scale;
    aView.scale = std::clamp( aView.scale, least, std::max( least, m_picture->MostScale() ) );

    auto keep = []( double aAt, double aFrom, double aAll, double aSeen )
    { return aSeen >= aAll ? aFrom + aAll / 2 : std::clamp( aAt, aFrom + aSeen / 2, aFrom + aAll - aSeen / 2 ); };
    aView.x = keep( aView.x, box.x, box.w, stage().width / aView.scale );
    aView.y = keep( aView.y, box.y, box.h, stage().height / aView.scale );
    return aView;
}


void RESULT_VIEW::go( const LOOKING& aTo, bool aNow )
{
    m_to = aTo;

    if( aNow )
        m_now = aTo;

    m_fit->Enable( m_to.scale > whole().scale * 1.001 );
    ask();
    Refresh();

    if( !( m_now == m_to ) && !m_timer.IsRunning() )
    {
        m_beatAt = wxGetUTCTimeMillis();
        m_timer.Start( 12 );
    }
}


/// Un paso de la animación: se acerca al destino, y lo nítido va llegando por el camino.
void RESULT_VIEW::beat()
{
    // Según el tiempo que pasó: dura lo mismo en un equipo lento.
    const wxLongLong now = wxGetUTCTimeMillis();
    const double     share = 1 - std::exp( -std::clamp( ( now - m_beatAt ).ToDouble(), 1.0, 60.0 ) / 45 );
    m_beatAt = now;
    const double     grow = std::log( m_to.scale / m_now.scale );

    if( std::abs( grow ) < 0.004 && std::abs( m_to.x - m_now.x ) * m_to.scale < 0.6 && std::abs( m_to.y - m_now.y ) * m_to.scale < 0.6 )
    {
        m_now = m_to;
        m_timer.Stop();

        if( m_next >= 0 )
        {
            show( m_next );

            // Llega creciendo, como si se siguiera entrando.
            if( m_picture )
            {
                m_now.scale *= 0.8;
                go( whole() );
            }

            return;
        }
    }
    else
    {
        // El punto que no se mueve en la pantalla es el mismo durante todo el recorrido.
        const double scale = m_now.scale * std::exp( grow * share );
        const double part = std::abs( grow ) < 1e-6 ? share
                                                    : ( 1 / m_now.scale - 1 / scale ) / ( 1 / m_now.scale - 1 / m_to.scale );
        m_now.x += ( m_to.x - m_now.x ) * part;
        m_now.y += ( m_to.y - m_now.y ) * part;
        m_now.scale = scale;
    }

    ask();
    Refresh();
}


void RESULT_VIEW::ask()
{
    if( !m_picture )
        return;

    // Un poco más de lo que se ve: al arrastrar no asoma el hueco.
    const wxSize size = stage().GetSize() + wxSize( FromDIP( 160 ), FromDIP( 160 ) );
    m_painter->Ask( { m_picture, m_now.x - size.x / m_now.scale / 2, m_now.y - size.y / m_now.scale / 2, m_now.scale, size } );
}


/// Acerca o aleja sin que se mueva lo que hay bajo el ratón.
void RESULT_VIEW::zoom( double aTimes, const wxPoint& aAt )
{
    if( !m_picture || m_next >= 0 )
        return;

    LOOKING      to = m_to;
    const double least = whole().scale;
    to.scale = std::clamp( to.scale * aTimes, least, std::max( least, m_picture->MostScale() ) );
    const wxPoint2DDouble off( aAt - stage().GetPosition() - stage().GetSize() / 2 );
    to.x += off.m_x / m_to.scale - off.m_x / to.scale;
    to.y += off.m_y / m_to.scale - off.m_y / to.scale;
    m_fits = to.scale <= least * 1.001;
    go( hold( to ) );
}


wxPoint2DDouble RESULT_VIEW::under( const wxPoint& aAt ) const
{
    const wxRect area = stage();
    return { m_now.x + ( aAt.x - area.x - area.width / 2.0 ) / m_now.scale, m_now.y + ( aAt.y - area.y - area.height / 2.0 ) / m_now.scale };
}


wxRect2DDouble RESULT_VIEW::over( const SHEET_BOX& aBox ) const
{
    const wxRect area = stage();
    return { area.x + area.width / 2.0 + ( aBox.x - m_now.x ) * m_now.scale, area.y + area.height / 2.0 + ( aBox.y - m_now.y ) * m_now.scale,
             aBox.w * m_now.scale, aBox.h * m_now.scale };
}


void RESULT_VIEW::onClick( const wxPoint& aAt )
{
    if( m_chosen >= 0 && card().Contains( aAt ) )
    {
        const SHEET_PART& part = m_info.parts[m_chosen];
        const wxString    ref = wxString::FromUTF8( part.ref );

        // El botón está a la derecha de la ficha.
        if( g_ask && aAt.x > card().GetRight() - FromDIP( 110 ) )
            g_ask( wxString::Format( T( "¿Qué hace %s (%s) en este circuito y por qué se eligió?" ), ref, wxString::FromUTF8( part.value ) ) );

        return;
    }

    if( m_link >= 0 )
    {
        // Se entra en el cuadro y, ya dentro, sale su hoja.
        if( const int child = childOf( m_info.links[m_link] ); child >= 0 )
        {
            const SHEET_BOX box = m_info.links[m_link].box;
            m_next = child;
            m_link = -1;
            go( { box.x + box.w / 2, box.y + box.h / 2, std::min( stage().width / box.w, stage().height / box.h ) } );
        }

        return;
    }

    m_chosen = m_part;
    Refresh();
}


void RESULT_VIEW::onMouse( wxMouseEvent& aEvent )
{
    aEvent.Skip();
    const wxPoint at = aEvent.GetPosition();

    if( m_down )
    {
        const wxPoint far_ = at - m_grab;

        if( !m_moving && std::max( std::abs( far_.x ), std::abs( far_.y ) ) > FromDIP( 3 ) )
            m_moving = true;

        if( m_moving )
        {
            m_fits = false;
            go( hold( { m_grabbed.x - far_.x / m_grabbed.scale, m_grabbed.y - far_.y / m_grabbed.scale, m_grabbed.scale } ), true );
        }

        if( aEvent.LeftUp() )
        {
            const bool click = !m_moving;
            m_down = m_moving = false;

            if( HasCapture() )
                ReleaseMouse();

            if( click )
                onClick( at );
        }

        return;
    }

    const bool inside = !aEvent.Leaving() && m_picture && m_next < 0 && stage().Contains( at );
    const int  row = aEvent.Leaving() ? -1 : rowAt( at );
    int        link = -1, part = -1;

    if( inside && !( m_chosen >= 0 && card().Contains( at ) ) )
    {
        const wxPoint2DDouble here = under( at );

        for( size_t i = 0; i < m_info.links.size(); ++i )
        {
            if( m_info.links[i].box.Has( here.m_x, here.m_y ) )
                link = static_cast<int>( i );
        }

        // La más pequeña de las que hay debajo.
        for( size_t i = 0; link < 0 && i < m_info.parts.size(); ++i )
        {
            const SHEET_BOX& box = m_info.parts[i].box;

            if( box.Has( here.m_x, here.m_y ) && ( part < 0 || box.w * box.h < m_info.parts[part].box.w * m_info.parts[part].box.h ) )
                part = static_cast<int>( i );
        }
    }

    if( row != m_hover || link != m_link || part != m_part )
    {
        m_hover = row;
        m_link = link;
        m_part = part;
        Refresh();
    }

    SetCursor( row >= 0 || link >= 0 || part >= 0 || ( inside && m_chosen >= 0 && card().Contains( at ) ) ? wxCursor( wxCURSOR_HAND )
                                                                                                           : wxNullCursor );

    if( ( aEvent.LeftDown() || aEvent.LeftDClick() ) && row >= 0 )
    {
        press( at );
    }
    else if( aEvent.RightUp() && row >= 0 )
    {
        menu( at );
    }
    else if( ( aEvent.LeftDown() || aEvent.LeftDClick() ) && inside )
    {
        m_grab = at;
        m_grabbed = m_now;
        m_to = m_now;
        m_down = true;
        CaptureMouse();
    }
}


void RESULT_VIEW::onPaint()
{
    wxAutoBufferedPaintDC dc( this );
    const THEME&          theme = THEME::Get();
    dc.SetBackground( wxBrush( theme.Bg1() ) );
    dc.Clear();

    const wxSize size = GetClientSize();
    const wxRect view = stage();
    const int    head = FromDIP( 36 );
    const bool   any = m_index < static_cast<int>( g_shots.size() );

    if( m_picture && view.height > FromDIP( 20 ) )
    {
        wxDCClipper clip( dc, view );
        dc.SetPen( *wxTRANSPARENT_PEN );
        dc.SetBrush( wxBrush( m_picture->Paper() ) );
        dc.DrawRectangle( view );

        if( m_drawn.IsOk() )
        {
            // Lo último pintado, llevado a donde toca ahora; al llegar lo nítido coincide píxel a píxel.
            const double times = m_now.scale / m_drawnAt.scale;
            const double w = m_drawn.GetWidth() * times, h = m_drawn.GetHeight() * times;
            const int    x = static_cast<int>( std::lround( view.x + view.width / 2.0 + ( m_drawnAt.x - m_now.x ) * m_now.scale - w / 2 ) );
            const int    y = static_cast<int>( std::lround( view.y + view.height / 2.0 + ( m_drawnAt.y - m_now.y ) * m_now.scale - h / 2 ) );

            if( std::abs( times - 1 ) < 1e-6 )
            {
                dc.DrawBitmap( m_drawn, x, y );
            }
            else
            {
                wxMemoryDC from( m_drawn );
                dc.StretchBlit( x, y, static_cast<int>( std::lround( w ) ), static_cast<int>( std::lround( h ) ), &from, 0, 0,
                                m_drawn.GetWidth(), m_drawn.GetHeight() );
            }
        }

        if( std::unique_ptr<wxGraphicsContext> gc( wxGraphicsContext::Create( dc ) ); gc && m_next < 0 )
        {
            const wxColour a = theme.Accent();
            auto           mark = [&]( const SHEET_BOX& aBox, int aFill )
            {
                wxRect2DDouble box = over( aBox );
                box.Inset( -FromDIP( 3 ), -FromDIP( 3 ) );
                FillRoundRect( gc.get(), box, FromDIP( 5 ), wxColour( a.Red(), a.Green(), a.Blue(), aFill ), a );
            };

            if( m_link >= 0 )
                mark( m_info.links[m_link].box, 34 );

            if( m_part >= 0 && m_part != m_chosen )
                mark( m_info.parts[m_part].box, 22 );

            if( m_chosen >= 0 )
            {
                const SHEET_PART& part = m_info.parts[m_chosen];
                mark( part.box, 40 );

                const wxRect box = card();
                const double pad = FromDIP( 14 ), wide = box.width - 2 * pad - FromDIP( 104 );
                FillRoundRect( gc.get(), wxRect2DDouble( box ), FromDIP( 10 ), theme.Bg3(), theme.Line() );
                gc->Flush();

                dc.SetFont( theme.BoldFont() );
                dc.SetTextForeground( theme.Text() );
                const int line = dc.GetCharHeight();
                dc.DrawText( wxControl::Ellipsize( wxString::FromUTF8( part.ref + "  ·  " + part.value ), dc, wxELLIPSIZE_END, static_cast<int>( wide ),
                                                   wxELLIPSIZE_FLAGS_NONE ),
                             box.x + static_cast<int>( pad ), box.y + FromDIP( 12 ) );
                dc.SetFont( theme.SmallFont() );
                dc.SetTextForeground( theme.Muted() );

                // Lo que dice de ella su ficha, en dos líneas.
                wxString lines[2];
                int      at = 0;

                for( wxStringTokenizer words( wxString::FromUTF8( part.about.empty() ? std::string( "Sin descripción" ) : part.about ), wxS( " " ) );
                     words.HasMoreTokens(); )
                {
                    const wxString word = words.GetNextToken();

                    if( at == 0 && dc.GetTextExtent( lines[0] + wxS( " " ) + word ).x > wide )
                        at = 1;

                    lines[at] += ( lines[at].IsEmpty() ? wxString() : wxString( wxS( " " ) ) ) + word;
                }

                for( int i = 0; i < 2; ++i )
                {
                    dc.DrawText( wxControl::Ellipsize( lines[i], dc, wxELLIPSIZE_END, static_cast<int>( wide ), wxELLIPSIZE_FLAGS_NONE ),
                                 box.x + static_cast<int>( pad ), box.y + FromDIP( 16 ) + line + i * dc.GetCharHeight() );
                }

                const wxRect button( box.GetRight() - FromDIP( 102 ), box.y + ( box.height - FromDIP( 32 ) ) / 2, FromDIP( 90 ), FromDIP( 32 ) );
                FillRoundRect( gc.get(), wxRect2DDouble( button ), FromDIP( 8 ), theme.Accent() );
                gc->Flush();
                dc.SetFont( theme.Font() );
                dc.SetTextForeground( theme.OnAccent() );
                dc.DrawLabel( T( "Preguntar" ), button, wxALIGN_CENTER );
            }
        }
    }

    if( any )
    {
        int right = size.x;

        for( FLAT_BUTTON* button : { m_research, m_editor, m_less } )
        {
            if( button->IsShown() )
                right = std::min( right, button->GetPosition().x );
        }

        wxString title = g_shots[m_index].title;

        if( g_shots[m_index].make )
            title = wxFileName( g_shots[m_index].project ).GetName() + T( "  ›  " ) + title;

        // De dónde cuelga: «Placa › Sensor».
        for( int i = m_index, depth = g_shots[m_index].depth; i >= 0 && depth > 1; --i )
        {
            if( g_shots[i].depth == depth - 1 && !g_shots[i].board )
            {
                title = g_shots[i].title + T( "  ›  " ) + title;
                --depth;
            }
        }

        dc.SetFont( theme.BoldFont() );
        dc.SetTextForeground( theme.Text() );
        const int left = m_up->IsShown() ? m_up->GetRect().GetRight() + FromDIP( 4 ) : FromDIP( 12 );
        dc.DrawText( wxControl::Ellipsize( title, dc, wxELLIPSIZE_START, std::max( 1, right - left - FromDIP( 8 ) ), wxELLIPSIZE_FLAGS_NONE ), left,
                     ( head - dc.GetCharHeight() ) / 2 );
    }

    if( !m_picture )
    {
        dc.SetFont( theme.Font() );
        dc.SetTextForeground( theme.Muted() );
        dc.DrawLabel( any && g_shots[m_index].make ? T( "Preparando la vista en 3D…" ) : std::any_of( g_parts.begin(), g_parts.end(), []( const PART& p ) { return p.running || p.waiting; } ) ? T( "Preparando el dibujo…" ) : T( "Pide algo en el chat.\nAquí verás cómo va y cómo queda." ),
                      any ? view : wxRect( size ), wxALIGN_CENTER );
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
            const bool here = row.shot >= 0 && row.shot == ( m_next >= 0 ? m_next : m_index );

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
            dc.DrawBitmap( KiBitmapBundle( shot.board ? BITMAPS::icon_pcbnew_24 : BITMAPS::icon_eeschema_24 ).GetBitmap( wxSize( icon, icon ) ),
                           x, y + ( tall - icon ) / 2, true );
            name( shot.title, x + icon + FromDIP( 6 ), theme.Text() );
        }
    }

    dc.SetPen( wxPen( theme.Line() ) );
    dc.SetBrush( *wxTRANSPARENT_BRUSH );
    dc.DrawRectangle( 0, 0, size.x, size.y );
}

} // namespace AI_DOCK
