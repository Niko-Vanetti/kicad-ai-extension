/*
 * KiCad AI - paneles nativos de IA para KiCad
 * Copyright (C) 2026 Niko Vanetti y colaboradores
 * SPDX-License-Identifier: GPL-3.0-or-later
 */

#include "ai_columns.h"

#include "ai_dock.h"
#include "ai_dock_theme.h"
#include "ai_dock_widgets.h"

#include <eda_base_frame.h>
#include <paths.h>

#include <wx/aui/aui.h>
#include <wx/dcbuffer.h>
#include <wx/ffile.h>
#include <wx/filename.h>
#include <wx/graphics.h>
#include <wx/menu.h>
#include <wx/sizer.h>

namespace AI_DOCK
{

namespace
{

const wxString PROJECTS_NAME = wxS( "KiCadAI_Projects" );
const wxString LAUNCHER_NAME = wxS( "Editors" );

wxString PaneName( COLUMN aColumn )
{
    return aColumn == COLUMN::CHAT ? wxString( ASSISTANT_PANE_NAME ) : aColumn == COLUMN::PROJECTS ? PROJECTS_NAME : LAUNCHER_NAME;
}


wxString LayoutPath()
{
    return wxFileName( PATHS::GetUserSettingsPath(), wxS( "kicad_ai_columnas.txt" ) ).GetFullPath();
}


/// La rayita de arriba de cada columna, por donde se coge.
class GRIP : public wxWindow
{
public:
    GRIP( wxWindow* aParent, COLUMNS* aColumns, COLUMN aColumn ) :
            wxWindow( aParent, wxID_ANY, wxDefaultPosition, wxDefaultSize, wxBORDER_NONE ),
            m_columns( aColumns ),
            m_column( aColumn )
    {
        SetBackgroundStyle( wxBG_STYLE_PAINT );
        SetMinSize( FromDIP( wxSize( 40, 13 ) ) );
        SetCursor( wxCursor( wxCURSOR_SIZEWE ) );
        SetToolTip( T( "Arrastra para cambiar de sitio este panel" ) );

        Bind( wxEVT_PAINT, [this]( wxPaintEvent& ) { paint(); } );
        Bind( wxEVT_ENTER_WINDOW, [this]( wxMouseEvent& ) { hover( true ); } );
        Bind( wxEVT_LEAVE_WINDOW, [this]( wxMouseEvent& ) { hover( false ); } );
        Bind( wxEVT_LEFT_DOWN,
              [this]( wxMouseEvent& e )
              {
                  m_from = ClientToScreen( e.GetPosition() ).x;
                  m_moving = false;
                  CaptureMouse();
              } );
        Bind( wxEVT_MOTION,
              [this]( wxMouseEvent& e )
              {
                  if( !HasCapture() )
                      return;

                  const int x = ClientToScreen( e.GetPosition() ).x;
                  m_moving = m_moving || std::abs( x - m_from ) > FromDIP( 6 );

                  if( m_moving )
                      m_columns->Drag( m_column, x );
              } );
        Bind( wxEVT_LEFT_UP,
              [this]( wxMouseEvent& )
              {
                  if( HasCapture() )
                      ReleaseMouse();

                  m_columns->Drop();
                  Refresh();
              } );
        Bind( wxEVT_MOUSE_CAPTURE_LOST,
              [this]( wxMouseCaptureLostEvent& )
              {
                  m_columns->Drop();
                  Refresh();
              } );
        Bind( wxEVT_RIGHT_UP, [this]( wxMouseEvent& ) { m_columns->Menu( m_column, this ); } );
    }

private:
    void hover( bool aOver )
    {
        m_over = aOver;
        Refresh();
    }

    void paint()
    {
        wxAutoBufferedPaintDC dc( this );
        const THEME&          theme = THEME::Get();
        dc.SetBackground( wxBrush( GetParent()->GetBackgroundColour() ) );
        dc.Clear();

        if( std::unique_ptr<wxGraphicsContext> gc{ wxGraphicsContext::Create( dc ) } )
        {
            const wxSize size = GetClientSize();
            const double w = FromDIP( 36 ), h = FromDIP( 4 );
            gc->SetPen( *wxTRANSPARENT_PEN );
            gc->SetBrush( wxBrush( HasCapture() ? theme.Accent() : m_over ? theme.Muted() : theme.Bg3() ) );
            gc->DrawRoundedRectangle( ( size.x - w ) / 2, ( size.y - h ) / 2.0 + 1, w, h, h / 2 );
        }
    }

    COLUMNS* m_columns;
    COLUMN   m_column;
    int      m_from = 0;
    bool     m_moving = false;
    bool     m_over = false;
};

} // namespace


COLUMNS::COLUMNS( EDA_BASE_FRAME* aFrame, wxAuiManager& aAuiMgr ) :
        m_frame( aFrame ),
        m_auiMgr( aAuiMgr )
{
    wxFFile  file;
    wxString text;

    if( wxFileName::FileExists( LayoutPath() ) && file.Open( LayoutPath(), wxS( "rb" ) ) && file.ReadAll( &text, wxConvUTF8 ) )
        m_layout = COLUMN_LAYOUT::Parse( std::string( text.ToUTF8() ) );

    // Los lanzadores vienen en un cuaderno de pestañas de KiCad: se mete en un panel, con el asa encima.
    if( wxWindow* book = m_auiMgr.GetPane( LAUNCHER_NAME ).window )
    {
        const wxAuiPaneInfo was = m_auiMgr.GetPane( LAUNCHER_NAME );
        m_auiMgr.DetachPane( book );
        wxPanel* column = new wxPanel( m_frame );
        column->SetBackgroundColour( m_frame->GetBackgroundColour() );
        book->Reparent( column );
        wxBoxSizer* sizer = new wxBoxSizer( wxVERTICAL );
        sizer->Add( book, 1, wxEXPAND );
        column->SetSizer( sizer );
        wxAuiPaneInfo pane = was;
        pane.window = nullptr;
        m_auiMgr.AddPane( column, pane.MinSize( m_frame->FromDIP( wxSize( 300, 200 ) ) ) );
    }

    m_auiMgr.GetPane( PROJECTS_NAME ).CaptionVisible( false );
    m_projects = m_auiMgr.GetPane( PROJECTS_NAME ).min_size.x;

    for( COLUMN column : { COLUMN::CHAT, COLUMN::PROJECTS, COLUMN::LAUNCHER } )
    {
        wxWindow* panel = window( column );

        if( !panel || !panel->GetSizer() )
            continue;

        panel->GetSizer()->Prepend( new GRIP( panel, this, column ), 0, wxEXPAND );

        if( column != COLUMN::LAUNCHER )
        {
            panel->Bind( wxEVT_SIZE,
                         [this]( wxSizeEvent& e )
                         {
                             e.Skip();

                             if( !m_busy )
                                 m_timer.StartOnce( 300 );
                         } );
        }
    }

    m_timer.SetOwner( this );
    Bind( wxEVT_TIMER, [this]( wxTimerEvent& ) { check(); }, m_timer.GetId() );
    apply();
}


COLUMNS::~COLUMNS()
{
    m_timer.Stop();
}


wxWindow* COLUMNS::window( COLUMN aColumn ) const
{
    return m_auiMgr.GetPane( PaneName( aColumn ) ).window;
}


void COLUMNS::apply()
{
    for( COLUMN column : { COLUMN::CHAT, COLUMN::PROJECTS } )
    {
        const COLUMN_LAYOUT::SIDE side = m_layout.SideOf( column );
        const int                 where = side.left ? wxAUI_DOCK_LEFT : wxAUI_DOCK_RIGHT;
        m_auiMgr.GetPane( PaneName( column ) ).Direction( where ).Layer( side.layer ).Row( 0 );

        // Los archivos y el historial van debajo de los proyectos, también al moverlos.
        if( column == COLUMN::PROJECTS )
        {
            for( const wxString& below : { wxString( wxS( "ProjectTree" ) ), wxString( wxS( "LocalHistory" ) ) } )
            {
                if( wxAuiPaneInfo& pane = m_auiMgr.GetPane( below ); pane.IsOk() )
                    pane.Direction( where ).Layer( side.layer ).Row( 0 );
            }
        }
    }
}


void COLUMNS::setWidths( int aChat, int aProjects )
{
    wxAuiPaneInfo&              chat = m_auiMgr.GetPane( ASSISTANT_PANE_NAME );
    wxAuiPaneInfo&              projects = m_auiMgr.GetPane( PROJECTS_NAME );
    const std::array<wxSize, 4> was{ chat.best_size, chat.min_size, projects.best_size, projects.min_size };

    // wxAUI no deja pedir un ancho: se fija, se coloca y se vuelve a soltar.
    auto fix = []( wxAuiPaneInfo& aPane, int aWidth )
    {
#if wxCHECK_VERSION( 3, 3, 1 )
        aPane.dock_size = aWidth;
#endif
        aPane.BestSize( aWidth, aPane.best_size.y ).MinSize( aWidth, aPane.min_size.y ).Fixed();
    };

    m_busy = true;
    fix( chat, aChat );
    fix( projects, aProjects );
    m_auiMgr.Update();
    chat.Resizable();
    projects.Resizable();
    m_auiMgr.Update();
    chat.BestSize( was[0] ).MinSize( was[1] );
    projects.BestSize( was[2] ).MinSize( was[3] );
    m_busy = false;
}


void COLUMNS::Fit()
{
    if( m_frame->IsBeingDeleted() || m_frame->IsIconized() || wxGetMouseState().LeftIsDown() )
        return;

    const wxAuiPaneInfo& chat = m_auiMgr.GetPane( ASSISTANT_PANE_NAME );
    const wxAuiPaneInfo& projects = m_auiMgr.GetPane( PROJECTS_NAME );

    if( !chat.IsOk() || !projects.IsOk() || projects.rect.width <= 0 )
        return;

    // Sin elegir nada, el de los proyectos es el que ya tenía.
    const COLUMN_WIDTHS now = FitColumns( m_frame->ToDIP( m_frame->GetClientSize().x ), chat.IsShown(), m_layout.chat,
                                          m_layout.projects ? m_layout.projects : m_frame->ToDIP( m_projects ) );
    const int           wantChat = m_frame->FromDIP( now.chat ), wantProjects = m_frame->FromDIP( now.projects );
    const int           slack = m_frame->FromDIP( 2 );

    if( ( chat.IsShown() && std::abs( chat.rect.width - wantChat ) > slack ) || std::abs( projects.rect.width - wantProjects ) > slack )
        setWidths( wantChat, wantProjects );

    m_chat = chat.IsShown() ? chat.rect.width : 0;
    m_projects = projects.rect.width;
}


void COLUMNS::check()
{
    if( m_frame->IsBeingDeleted() || m_frame->IsIconized() )
        return;

    if( wxGetMouseState().LeftIsDown() )        // sigue moviendo el separador
    {
        m_timer.StartOnce( 300 );
        return;
    }

    const wxAuiPaneInfo& chat = m_auiMgr.GetPane( ASSISTANT_PANE_NAME );
    const wxAuiPaneInfo& projects = m_auiMgr.GetPane( PROJECTS_NAME );
    const int            slack = m_frame->FromDIP( 2 );
    bool                 moved = false;

    if( chat.IsShown() && m_chat && std::abs( chat.rect.width - m_chat ) > slack )
    {
        m_layout.chat = m_frame->ToDIP( chat.rect.width );
        moved = true;
    }

    if( m_projects && std::abs( projects.rect.width - m_projects ) > slack )
    {
        m_layout.projects = m_frame->ToDIP( projects.rect.width );
        moved = true;
    }

    if( moved )
        save();

    Fit();
}


void COLUMNS::Drag( COLUMN aColumn, int aScreenX )
{
    const int at = m_layout.IndexOf( aColumn );

    for( int step : { -1, 1 } )
    {
        // Un panel cerrado no cuenta como vecino.
        int next = at + step;

        while( next >= 0 && next < 3 && !m_auiMgr.GetPane( PaneName( m_layout.order[next] ) ).IsShown() )
            next += step;

        if( next < 0 || next > 2 )
            continue;

        const wxRect rect = window( m_layout.order[next] )->GetScreenRect();
        const int    middle = rect.x + rect.width / 2;

        if( step < 0 ? aScreenX < middle : aScreenX > middle )
        {
            const int chat = m_auiMgr.GetPane( ASSISTANT_PANE_NAME ).rect.width;
            m_layout.Move( aColumn, next );
            apply();
            setWidths( chat > 0 ? chat : m_frame->FromDIP( 420 ), m_auiMgr.GetPane( PROJECTS_NAME ).rect.width );
            m_frame->Update();
            return;
        }
    }
}


void COLUMNS::Drop()
{
    save();
    m_timer.StartOnce( 50 );
}


void COLUMNS::Menu( COLUMN aColumn, wxWindow* aOver )
{
    enum { LEFT_ONE, RIGHT_ONE, RESET, COUNT };
    const MENU_IDS ids( COUNT );
    const int      at = m_layout.IndexOf( aColumn );
    wxMenu         popup;
    popup.Append( ids[LEFT_ONE], T( "Mover a la izquierda" ) )->Enable( at > 0 );
    popup.Append( ids[RIGHT_ONE], T( "Mover a la derecha" ) )->Enable( at < 2 );
    popup.AppendSeparator();
    popup.Append( ids[RESET], T( "Volver al orden y los tamaños de fábrica" ) );
    const int picked = aOver->GetPopupMenuSelectionFromUser( popup );

    if( !ids.Contains( picked ) )
        return;

    if( ids.Index( picked ) == RESET )
    {
        m_layout = COLUMN_LAYOUT();
        m_layout.projects = 250;
    }
    else
    {
        m_layout.Move( aColumn, at + ( ids.Index( picked ) == LEFT_ONE ? -1 : 1 ) );
    }

    apply();
    m_auiMgr.Update();
    Fit();
    save();
}


void COLUMNS::save()
{
    wxFileName fn( LayoutPath() );

    if( !fn.DirExists() )
        fn.Mkdir( wxS_DIR_DEFAULT, wxPATH_MKDIR_FULL );

    if( wxFFile file( fn.GetFullPath(), wxS( "wb" ) ); file.IsOpened() )
        file.Write( wxString::FromUTF8( m_layout.Text() ), wxConvUTF8 );
}

} // namespace AI_DOCK
