/*
 * KiCad AI - paneles nativos de IA para KiCad
 * Copyright (C) 2026 Niko Vanetti y colaboradores
 * SPDX-License-Identifier: GPL-3.0-or-later
 */

#include "ai_columns.h"
#include "ai_tabs.h"
#include "ai_dock.h"
#include "ai_welcome.h"

#include "ai_chat_panel.h"
#include "ai_canvas_link.h"
#include "ai_dock_widgets.h"
#include "ai_tools_panel.h"
#include "ai_fab_page.h"
#include "ai_firmware_page.h"
#include "ai_modules_page.h"
#include "ai_libraries_window.h"

#include <algorithm>
#include <bitmaps.h>
#include <wx/msgdlg.h>
#include <map>
#include <memory>
#include <tuple>
#include <vector>

#include <eda_base_frame.h>
#include <eda_draw_frame.h>
#include <paths.h>
#include <tool/action_manager.h>
#include <tool/action_menu.h>
#include <tool/tool_manager.h>

#include <wx/aui/aui.h>
#include <wx/ffile.h>
#include <wx/filename.h>

namespace AI_DOCK
{

// ----------------------------------------------------------------------- acciones

// Los textos de las acciones van sin tildes: KiCad los pasa por wxGetTranslation
// como std::string, y en Windows esa conversión usa la página de códigos local.

TOOL_ACTION AI_ACTIONS::showAssistant( TOOL_ACTION_ARGS()
        .Name( "kicadai.Panels.showAssistant" )
        .Scope( AS_GLOBAL )
        .FriendlyName( "Trace PCB" )
        .Tooltip( "Mostrar u ocultar Trace PCB, la IA del editor" )
        .ToolbarState( TOOLBAR_STATE::TOGGLE ) );

TOOL_ACTION AI_ACTIONS::showTools( TOOL_ACTION_ARGS()
        .Name( "kicadai.Panels.showTools" )
        .Scope( AS_GLOBAL )
        .FriendlyName( "Herramientas de KiCad AI" )
        .Tooltip( "Mostrar u ocultar el simulador y las otras herramientas" )
        .ToolbarState( TOOLBAR_STATE::TOGGLE ) );


TOOL_ACTION AI_ACTIONS::openFab( TOOL_ACTION_ARGS()
        .Name( "kicadai.Fab.open" )
        .Scope( AS_GLOBAL )
        .FriendlyName( "Archivo de fabricación" )
        .Tooltip( "Abrir el .kicad_fab de esta placa: opciones del pedido, lista de materiales y archivos para la fábrica" )
        .Icon( BITMAPS::icon_gerbview_24 ) );


TOOL_ACTION AI_ACTIONS::realSimulation( TOOL_ACTION_ARGS()
        .Name( "kicadai.Bench.realSimulation" )
        .Scope( AS_GLOBAL )
        .FriendlyName( "Simulación real" )
        .Tooltip( "Probar juntas las placas del proyecto, en 3D, con sus motores y cables" ) );


// ------------------------------------------------------------ registro de editores

namespace
{

/// Paneles de un mismo lateral que se ocultan juntos, y el ancho que ocupaban.
struct SIDE_GROUP
{
    std::vector<wxString> names;
    int                   width = 0;
};


struct FRAME_INFO
{
    wxAuiManager* auiMgr = nullptr;
    wxString      editor;

    /// Ocultos porque la ventana es estrecha; vuelven solos al ensancharla.
    std::vector<SIDE_GROUP> narrow;

    /// La persona volvió a abrir uno en una ventana estrecha: se respeta hasta que quepa todo.
    bool keepOpen = false;

    /// Alto que tenía Herramientas antes de encogerlo por falta de sitio (0 = sin encoger).
    int toolsHeight = 0;

    /// Alto en que se dejó al encogerlo; si cambió, la persona lo movió y manda lo suyo.
    int toolsFitted = 0;

    /// Ventana principal: el orden y el ancho de sus columnas.
    std::shared_ptr<COLUMNS> columns;
    std::shared_ptr<TABS>    tabs;

    /// La pestaña activa de la columna es Propiedades (y no la IA).
    bool propertiesTab = false;
};


/// Ancho mínimo que se le deja al lienzo, en DIP.
constexpr int MIN_CANVAS = 320;

/// Alto mínimo que se le deja al lienzo, en DIP.
constexpr int MIN_CANVAS_HEIGHT = 240;


std::map<EDA_BASE_FRAME*, FRAME_INFO>& Frames()
{
    static std::map<EDA_BASE_FRAME*, FRAME_INFO> frames;
    return frames;
}


wxString StateFilePath()
{
    wxFileName fn( PATHS::GetUserSettingsPath(), STATE_FILE_NAME );
    return fn.GetFullPath();
}


/// Lee el archivo de estado. Si no existe devuelve false y un estado vacío.
bool LoadState( PANE_STATE& aState )
{
    aState.clear();
    wxString path = StateFilePath();

    if( !wxFileName::FileExists( path ) )
        return false;

    wxFFile  file( path, wxS( "rb" ) );
    wxString content;

    if( file.IsOpened() && file.ReadAll( &content, wxConvUTF8 ) )
        aState = ParsePaneState( std::string( content.ToUTF8() ) );

    return true;
}


void SaveState( const PANE_STATE& aState )
{
    wxFileName fn( StateFilePath() );

    if( !fn.DirExists() )
        fn.Mkdir( wxS_DIR_DEFAULT, wxPATH_MKDIR_FULL );

    wxFFile file( fn.GetFullPath(), wxS( "wb" ) );

    if( file.IsOpened() )
        file.Write( wxString::FromUTF8( SerializePaneState( aState ) ), wxConvUTF8 );
}


std::string Key( const wxString& aEditor, const char* aPane )
{
    return std::string( aEditor.ToUTF8() ) + "." + aPane;
}


bool HiddenByWidth( const FRAME_INFO& aInfo, const wxString& aName )
{
    for( const SIDE_GROUP& group : aInfo.narrow )
    {
        if( std::find( group.names.begin(), group.names.end(), aName ) != group.names.end() )
            return true;
    }

    return false;
}


/**
 * ¿Es una de las dos pestañas de la columna de la IA? Propiedades solo lo es mientras esté
 * acoplada en el mismo sitio; suelta o en otro lado vuelve a ser un panel aparte.
 */
bool IsSideTab( wxAuiManager& aMgr, const wxString& aName )
{
    if( aName == ASSISTANT_PANE_NAME )
        return true;

    if( aName != EDA_DRAW_FRAME::PropertiesPaneName() )
        return false;

    const wxAuiPaneInfo& ai = aMgr.GetPane( ASSISTANT_PANE_NAME );
    const wxAuiPaneInfo& props = aMgr.GetPane( aName );

    return ai.IsOk() && props.IsOk() && !ai.IsFloating() && !props.IsFloating()
           && ai.dock_direction == props.dock_direction && ai.dock_layer == props.dock_layer
           && ai.dock_row == props.dock_row;
}


/// Pone Propiedades en la columna de la IA y sin título: el nombre ya está en la pestaña.
void ShareColumn( wxAuiManager& aMgr )
{
    const wxAuiPaneInfo& ai = aMgr.GetPane( ASSISTANT_PANE_NAME );
    wxAuiPaneInfo&       props = aMgr.GetPane( EDA_DRAW_FRAME::PropertiesPaneName() );

    if( !ai.IsOk() || !props.IsOk() || ai.IsFloating() || props.IsFloating() )
        return;

    props.Direction( ai.dock_direction ).Layer( ai.dock_layer ).Row( ai.dock_row )
         .Position( ai.dock_pos ).CaptionVisible( false );
}


/// Cambia el alto de Herramientas y lo deja redimensionable, como estaba.
void SetToolsHeight( wxAuiManager& aMgr, wxAuiPaneInfo& aPane, int aHeight )
{
    // wxAUI solo recalcula un lateral si está fijo; entonces usa el tamaño preferido y el mínimo.
    const wxSize best = aPane.best_size;
    const wxSize min = aPane.min_size;

#if wxCHECK_VERSION( 3, 3, 1 )
    // Desde la 3.3 el tamaño guardado en el panel pasa por delante del preferido.
    aPane.dock_size = aHeight;
#endif

    aPane.BestSize( best.x, aHeight ).MinSize( min.x, aHeight ).Fixed();
    aMgr.Update();
    aPane.Resizable();
    aMgr.Update();
    aPane.BestSize( best ).MinSize( min );
}


/// En una ventana baja, Herramientas cede alto al lienzo y lo recupera al agrandarla.
void FitToolsPane( EDA_BASE_FRAME* aFrame, FRAME_INFO& aInfo )
{
    wxAuiManager&  mgr = *aInfo.auiMgr;
    wxAuiPaneInfo& tools = mgr.GetPane( TOOLS_PANE_NAME );
    int            canvas = 0;

    if( !tools.IsOk() || !tools.IsShown() || tools.IsFloating() )
        return;

    for( size_t i = 0; i < mgr.GetAllPanes().GetCount(); ++i )
    {
        const wxAuiPaneInfo& pane = mgr.GetAllPanes().Item( i );

        if( pane.IsShown() && pane.dock_direction == wxAUI_DOCK_CENTER )
            canvas = std::max( canvas, pane.rect.height );
    }

    const int height = tools.rect.height;

    if( canvas <= 0 || height <= 0 )
        return;

    if( aInfo.toolsHeight && height != aInfo.toolsFitted )
        aInfo.toolsHeight = 0;

    const int wanted = aInfo.toolsHeight ? aInfo.toolsHeight : height;
    const int target = FitPanelHeight( canvas + height, aFrame->FromDIP( MIN_CANVAS_HEIGHT ),
                                       tools.min_size.y, wanted );

    if( std::abs( target - height ) > aFrame->FromDIP( 4 ) )
        SetToolsHeight( mgr, tools, target );

    aInfo.toolsHeight = target < wanted ? wanted : 0;
    aInfo.toolsFitted = tools.rect.height;
}


/**
 * En una ventana estrecha los laterales se comían el lienzo entero. Se ocultan primero los
 * de la izquierda (Propiedades, Jerarquía…) y después el asistente, y vuelven solos cuando
 * hay sitio.
 */
void FitSidePanes( EDA_BASE_FRAME* aFrame )
{
    auto it = Frames().find( aFrame );

    if( it == Frames().end() || !it->second.auiMgr || aFrame->IsBeingDeleted()
            || aFrame->IsIconized() )
    {
        return;
    }

    FRAME_INFO& info = it->second;

    if( info.editor == MANAGER_NAME )
    {
        if( info.columns )
            info.columns->Fit();

        return;
    }

    wxAuiManager& mgr = *info.auiMgr;
    const int     available = aFrame->GetClientSize().x;

    if( available <= 0 )
        return;

    // Lo que se volvió a abrir a mano deja de ser cosa nuestra.
    for( SIDE_GROUP& group : info.narrow )
    {
        auto reopened = [&mgr]( const wxString& aName )
        {
            return !mgr.GetPane( aName ).IsOk() || mgr.GetPane( aName ).IsShown();
        };

        auto end = std::remove_if( group.names.begin(), group.names.end(), reopened );

        if( end != group.names.end() )
        {
            group.names.erase( end, group.names.end() );
            info.keepOpen = true;
        }
    }

    std::erase_if( info.narrow, []( const SIDE_GROUP& aGroup ) { return aGroup.names.empty(); } );

    // Lo que ocupa cada lateral a la vista.
    int                                   required = aFrame->FromDIP( MIN_CANVAS );
    std::map<std::tuple<int, int>, int>   fixed;
    std::map<std::tuple<int, int>, SIDE_GROUP> shown;
    SIDE_GROUP                            assistant;

    for( size_t i = 0; i < mgr.GetAllPanes().GetCount(); ++i )
    {
        const wxAuiPaneInfo& pane = mgr.GetAllPanes().Item( i );

        if( !pane.IsShown() || pane.IsFloating() )
            continue;

        const bool left = pane.dock_direction == wxAUI_DOCK_LEFT;

        if( !left && pane.dock_direction != wxAUI_DOCK_RIGHT )
            continue;

        const int width = pane.rect.width > 0 ? pane.rect.width : std::max( 0, pane.best_size.x );
        const auto dock = std::make_tuple( left ? pane.dock_layer : -1 - pane.dock_layer,
                                           pane.dock_row );

        if( IsSideTab( mgr, pane.name ) )
        {
            assistant.names = { pane.name };
            assistant.width = width;
        }
        else if( left && !pane.IsToolbar() )
        {
            SIDE_GROUP& group = shown[dock];
            group.names.push_back( pane.name );
            group.width = std::max( group.width, width );
        }
        else
        {
            fixed[dock] = std::max( fixed[dock], width );
        }
    }

    for( const auto& [dock, width] : fixed )
        required += width;

    // En el orden en que se ocultan: el asistente, siempre el último.
    std::vector<SIDE_GROUP> groups;

    for( const SIDE_GROUP& group : info.narrow )
    {
        if( IsSideTab( mgr, group.names.front() ) )
            assistant = group;
        else
            groups.push_back( group );
    }

    for( const auto& [dock, group] : shown )
        groups.push_back( group );

    if( !assistant.names.empty() )
        groups.push_back( assistant );

    std::vector<int> widths;

    for( const SIDE_GROUP& group : groups )
    {
        widths.push_back( group.width );
        required += group.width;
    }

    const int hide = CountItemsToHide( available, required, widths );

    if( hide == 0 )
        info.keepOpen = false;

    std::vector<SIDE_GROUP> narrow;
    bool                    changed = false;

    for( size_t i = 0; i < groups.size(); ++i )
    {
        const bool wasHidden = !mgr.GetPane( groups[i].names.front() ).IsShown();
        bool       hidden = static_cast<int>( i ) < hide;

        if( info.keepOpen && !wasHidden )
            hidden = false;

        if( hidden )
            narrow.push_back( groups[i] );

        if( hidden != wasHidden )
        {
            for( const wxString& name : groups[i].names )
                mgr.GetPane( name ).Show( !hidden );

            changed = true;
        }
    }

    info.narrow = std::move( narrow );

    if( changed )
        mgr.Update();

    FitToolsPane( aFrame, info );
}


/// Antes de que KiCad guarde su diseño: lo oculto por falta de sitio cuenta como abierto.
void RestoreSidePanes( EDA_BASE_FRAME* aFrame )
{
    auto it = Frames().find( aFrame );

    if( it == Frames().end() || !it->second.auiMgr )
        return;

    for( const SIDE_GROUP& group : it->second.narrow )
    {
        for( const wxString& name : group.names )
        {
            if( wxAuiPaneInfo& pane = it->second.auiMgr->GetPane( name ); pane.IsOk() )
                pane.Show( true );
        }
    }

    it->second.narrow.clear();

    if( wxAuiPaneInfo& tools = it->second.auiMgr->GetPane( TOOLS_PANE_NAME );
        tools.IsOk() && it->second.toolsHeight
        && tools.rect.height == it->second.toolsFitted )
    {
        SetToolsHeight( *it->second.auiMgr, tools, it->second.toolsHeight );
    }

    it->second.toolsHeight = 0;
}


/// Guarda si los paneles de este editor están abiertos, sin tocar los de otros editores.
void RememberFrame( EDA_BASE_FRAME* aFrame )
{
    auto it = Frames().find( aFrame );

    if( it == Frames().end() || !it->second.auiMgr )
        return;

    PANE_STATE state;
    LoadState( state );

    wxAuiManager& mgr = *it->second.auiMgr;
    state[Key( it->second.editor, "asistente" )] = mgr.GetPane( ASSISTANT_PANE_NAME ).IsShown()
                                                   || HiddenByWidth( it->second, ASSISTANT_PANE_NAME );
    state[Key( it->second.editor, "herramientas" )] = mgr.GetPane( TOOLS_PANE_NAME ).IsShown();

    const wxString props = EDA_DRAW_FRAME::PropertiesPaneName();
    state[Key( it->second.editor, "propiedades" )] = mgr.GetPane( props ).IsShown()
                                                     || HiddenByWidth( it->second, props );
    SaveState( state );
}


/// Muestra una de las dos pestañas de la columna y oculta la otra, con el mismo ancho.
void SelectSideTab( EDA_BASE_FRAME* aFrame, const wxString& aName )
{
    auto it = Frames().find( aFrame );

    if( it == Frames().end() || !it->second.auiMgr || aFrame->IsBeingDeleted() )
        return;

    FRAME_INFO&    info = it->second;
    wxAuiManager&  mgr = *info.auiMgr;
    const wxString otherName = aName == ASSISTANT_PANE_NAME ? EDA_DRAW_FRAME::PropertiesPaneName()
                                                            : ASSISTANT_PANE_NAME;
    wxAuiPaneInfo& pane = mgr.GetPane( aName );
    wxAuiPaneInfo& other = mgr.GetPane( otherName );

    if( !pane.IsOk() )
        return;

    // Si la columna estaba oculta por falta de sitio, abrirla a mano manda.
    const bool wasNarrow = HiddenByWidth( info, aName ) || HiddenByWidth( info, otherName );

    pane.Show( true );

    if( other.IsOk() && IsSideTab( mgr, aName ) && IsSideTab( mgr, otherName ) )
    {
        other.Show( false );
        std::erase_if( info.narrow,
                       [&]( const SIDE_GROUP& aGroup )
                       {
                           return aGroup.names.front() == aName || aGroup.names.front() == otherName;
                       } );
    }

    info.keepOpen = info.keepOpen || wasNarrow;
    info.propertiesTab = aName != ASSISTANT_PANE_NAME;
    mgr.Update();
    FitSidePanes( aFrame );
    RememberFrame( aFrame );
}


/// Muestra el asistente si estaba oculto.
void ShowAssistant( EDA_BASE_FRAME* aFrame )
{
    auto it = Frames().find( aFrame );

    if( it != Frames().end() && it->second.auiMgr
            && !it->second.auiMgr->GetPane( ASSISTANT_PANE_NAME ).IsShown() )
    {
        SelectSideTab( aFrame, ASSISTANT_PANE_NAME );
    }
}


/**
 * KiCad también muestra y oculta Propiedades (su botón y Ver > Paneles). Si la abre, sustituye
 * a la IA; si la cierra, vuelve la IA. Así ese botón también alterna entre las dos.
 */
void FollowProperties( EDA_BASE_FRAME* aFrame )
{
    auto it = Frames().find( aFrame );

    if( it == Frames().end() || !it->second.auiMgr || aFrame->IsBeingDeleted() )
        return;

    wxAuiManager&  mgr = *it->second.auiMgr;
    const wxString props = EDA_DRAW_FRAME::PropertiesPaneName();

    if( !IsSideTab( mgr, props ) )
        return;

    const bool propsShown = mgr.GetPane( props ).IsShown();
    const bool aiShown = mgr.GetPane( ASSISTANT_PANE_NAME ).IsShown();

    if( propsShown && aiShown )
        SelectSideTab( aFrame, props );
    else if( it->second.propertiesTab && !propsShown && !aiShown && !HiddenByWidth( it->second, props )
             && !HiddenByWidth( it->second, ASSISTANT_PANE_NAME ) )
        SelectSideTab( aFrame, ASSISTANT_PANE_NAME );
}


/**
 * KiCad vuelve a armar sus barras (al cargar plugins, cambiar ajustes o el DPI) y wxWidgets
 * les devuelve entonces su tamaño completo, sin recolocar los paneles: las verticales
 * quedaban encima de «Herramientas». Si una barra ocupa más que su sitio, se recoloca todo.
 */
void KeepToolbarsInPlace( EDA_BASE_FRAME* aFrame, wxAuiManager& aAuiMgr )
{
    for( size_t i = 0; i < aAuiMgr.GetAllPanes().GetCount(); ++i )
    {
        wxAuiPaneInfo& pane = aAuiMgr.GetAllPanes().Item( i );

        if( !pane.IsToolbar() || !pane.window )
            continue;

        wxWindow* bar = pane.window;

        bar->Bind( wxEVT_SIZE,
                   [aFrame, &aAuiMgr, bar]( wxSizeEvent& aEvent )
                   {
                       aEvent.Skip();

                       // Después de este evento: si el tamaño lo puso el propio gestor, para
                       // entonces ya coincide y no hay nada que hacer.
                       aFrame->CallAfter(
                               [aFrame, &aAuiMgr, bar]()
                               {
                                   if( !Frames().count( aFrame ) || aFrame->IsBeingDeleted() )
                                       return;

                                   const wxAuiPaneInfo& now = aAuiMgr.GetPane( bar );

                                   if( !now.IsOk() || !now.IsShown() || now.IsFloating()
                                           || now.rect.IsEmpty() )
                                   {
                                       return;
                                   }

                                   const wxSize size = bar->GetSize();

                                   if( size.x > now.rect.width || size.y > now.rect.height )
                                       aAuiMgr.Update();
                               } );
                   } );
    }
}


EDA_PANE MakePaneInfo( const wxString& aName, const wxString& aCaption )
{
    EDA_PANE pane;
    pane.Name( aName )
        .Caption( aCaption )
        .CaptionVisible( false )
        .PaneBorder( false )
        .CloseButton( true )
        .DestroyOnClose( false );
    return pane;
}

} // namespace


// ----------------------------------------------------------------------- PANELS_TOOL

/// Una versión anterior escondía las barras de dibujar, y así quedó guardado.
static void ShowToolbars( wxAuiManager& aMgr )
{
    for( const wxString& name : { wxString( wxS( "LeftToolbar" ) ), wxString( wxS( "RightToolbar" ) ) } )
    {
        if( wxAuiPaneInfo& bar = aMgr.GetPane( name ); bar.IsOk() )
            bar.Show( true );
    }
}


PANELS_TOOL::PANELS_TOOL() :
        TOOL_INTERACTIVE( "kicadai.Panels" )
{
}


void PANELS_TOOL::setTransitions()
{
    Go( &PANELS_TOOL::ToggleAssistant, AI_ACTIONS::showAssistant.MakeEvent() );
    Go( &PANELS_TOOL::ToggleTools, AI_ACTIONS::showTools.MakeEvent() );
    Go( &PANELS_TOOL::OpenFabFile, AI_ACTIONS::openFab.MakeEvent() );
}


int PANELS_TOOL::ToggleAssistant( const TOOL_EVENT& )
{
    return toggle( ASSISTANT_PANE_NAME );
}


int PANELS_TOOL::ToggleTools( const TOOL_EVENT& )
{
    return toggle( TOOLS_PANE_NAME );
}


int PANELS_TOOL::OpenFabFile( const TOOL_EVENT& )
{
    AI_DOCK::OpenFabFile( getEditFrame<EDA_BASE_FRAME>() );
    return 0;
}


int PANELS_TOOL::toggle( const wxString& aPaneName )
{
    EDA_BASE_FRAME* frame = dynamic_cast<EDA_BASE_FRAME*>( m_toolMgr->GetToolHolder() );
    auto            it = Frames().find( frame );

    if( !frame || it == Frames().end() || !it->second.auiMgr )
        return 0;

    wxAuiPaneInfo& pane = it->second.auiMgr->GetPane( aPaneName );

    if( !pane.IsOk() )
        return 0;

    if( aPaneName == ASSISTANT_PANE_NAME && !pane.IsShown() )
    {
        SelectSideTab( frame, aPaneName );
        return 0;
    }

    pane.Show( !pane.IsShown() );
    it->second.auiMgr->Update();
    FitSidePanes( frame );
    RememberFrame( frame );
    return 0;
}


// -------------------------------------------------------------------------- ganchos

void RegisterTools( TOOL_MANAGER* aToolManager )
{
    aToolManager->RegisterTool( new PANELS_TOOL );
}


void Install( EDA_BASE_FRAME* aFrame, wxAuiManager& aAuiMgr, const wxString& aEditor )
{
    THEME::Refresh();

    Frames()[aFrame] = FRAME_INFO{ &aAuiMgr, aEditor };

    // Herramientas justo fuera de la barra izquierda y dentro de la columna de la IA.
    int propertiesLayer = 5;

    if( wxAuiPaneInfo& props = aAuiMgr.GetPane( EDA_DRAW_FRAME::PropertiesPaneName() ); props.IsOk() )
        propertiesLayer = props.dock_layer;

    const int toolsLayer = std::max( 1, propertiesLayer - 1 );

    AI_CHAT_PANEL* chat = new AI_CHAT_PANEL( aFrame );
    aAuiMgr.AddPane( chat, MakePaneInfo( ASSISTANT_PANE_NAME, T( "Trace PCB" ) )
                                   .Left()
                                   .Layer( 6 )
                                   .TopDockable( false )
                                   .BottomDockable( false )
                                   .MinSize( aFrame->FromDIP( wxSize( 260, 200 ) ) )
                                   .BestSize( aFrame->FromDIP( wxSize( 340, 600 ) ) )
                                   .FloatingSize( aFrame->FromDIP( wxSize( 380, 640 ) ) )
                                   .Show( true ) );

    // La misma columna para la IA y Propiedades, con dos pestañas para pasar de una a otra.
    if( wxAuiPaneInfo& props = aAuiMgr.GetPane( EDA_DRAW_FRAME::PropertiesPaneName() );
        props.IsOk() && props.window && props.window->GetSizer() )
    {
        const std::vector<wxString> labels = { T( "Trace PCB" ), T( "Propiedades" ) };
        wxWindow*                   panel = props.window;

        chat->GetSizer()->Insert( 0, new SIDE_TABS( chat, labels, 0,
                                                    [aFrame]( int )
                                                    {
                                                        SelectSideTab( aFrame,
                                                                EDA_DRAW_FRAME::PropertiesPaneName() );
                                                    } ),
                                  0, wxEXPAND );
        panel->GetSizer()->Insert( 0, new SIDE_TABS( panel, labels, 1,
                                                     [aFrame]( int )
                                                     {
                                                         SelectSideTab( aFrame, ASSISTANT_PANE_NAME );
                                                     } ),
                                   0, wxEXPAND );
        panel->Layout();

        panel->Bind( wxEVT_SHOW,
                     [aFrame]( wxShowEvent& aEvent )
                     {
                         aEvent.Skip();
                         aFrame->CallAfter( [aFrame]() { FollowProperties( aFrame ); } );
                     } );
    }

    // Lista de problemas y marcas sobre el lienzo de este editor.
    if( EDA_DRAW_FRAME* drawFrame = dynamic_cast<EDA_DRAW_FRAME*>( aFrame ) )
        chat->AttachCanvas( drawFrame, aEditor );

    AI_TOOLS_PANEL* tools = new AI_TOOLS_PANEL( aFrame );
    aAuiMgr.AddPane( tools, MakePaneInfo( TOOLS_PANE_NAME, T( "Herramientas" ) )
                                    .Bottom()
                                    .Layer( toolsLayer )
                                    .LeftDockable( false )
                                    .RightDockable( false )
                                    .MinSize( aFrame->FromDIP( wxSize( 400, 160 ) ) )
                                    .BestSize( aFrame->FromDIP( wxSize( 900, 280 ) ) )
                                    .FloatingSize( aFrame->FromDIP( wxSize( 1000, 320 ) ) )
                                    .Show( true ) );

    // El simulador y los componentes hablan con el mismo motor que el asistente.
    tools->OnProbes = [chat]( const std::vector<SIM_PROBE>& probes )
    {
        if( chat->CanvasLink() )
            chat->CanvasLink()->SetProbes( probes );
    };

    // Las sondas se arrastran del panel a un cable, y de un cable a otro.
    tools->OnDragProbe = [chat]( const SIM_PROBE& aProbe, const wxPoint& aScreen )
    {
        return chat->CanvasLink() ? chat->CanvasLink()->DragProbe( aProbe, aScreen ) : wxString();
    };
    tools->OnDropProbe = [chat]( const wxPoint& aScreen )
    {
        return chat->CanvasLink() ? chat->CanvasLink()->DropProbe( aScreen )
                                  : std::optional<SIM_PROBE>();
    };
    tools->OnCancelProbe = [chat]()
    {
        if( chat->CanvasLink() )
            chat->CanvasLink()->CancelDrag();
    };

    if( CANVAS_LINK* link = chat->CanvasLink() )
    {
        link->OnProbeMoved = [tools]( const SIM_PROBE& aFrom, const SIM_PROBE& aTo )
        {
            tools->MoveProbe( aFrom, aTo );
        };
        link->OnCableMoved = [tools]( const SIM_PROBE& aCable )
        {
            tools->GetFirmware()->PlugCable( aCable );
        };
    }

    // Con la simulación en marcha, los interruptores se accionan en el propio esquema.
    tools->OnSwitches = [chat, tools]( const std::vector<SIM_SWITCH>& switches )
    {
        if( CANVAS_LINK* link = chat->CanvasLink() )
        {
            link->OnSwitch = [tools]( const std::string& aRef, bool aClosed )
            {
                tools->TurnSwitch( aRef, aClosed );
            };
            link->SetSwitches( switches );
        }
    };

    tools->GetFirmware()->OnCable = [chat]( const std::optional<SIM_PROBE>& aCable )
    {
        if( CANVAS_LINK* link = chat->CanvasLink() )
            link->SetCable( aCable );
    };
    tools->GetFirmware()->OnPorts = [chat]( const std::vector<std::pair<char, std::string>>& aPorts )
    {
        if( CANVAS_LINK* link = chat->CanvasLink() )
            link->SetPorts( aPorts );
    };

    tools->OnBurned = [chat]( const std::vector<std::string>& refs )
    {
        if( CANVAS_LINK* link = chat->CanvasLink() )
            link->SetBurned( refs );
    };

    tools->AttachEngine( chat->Engine(), aFrame, aEditor );

    // «Pedir a la IA» en Firmware deja escrita la pregunta sobre el código o el cableado.
    tools->GetFirmware()->OnAskAssistant = [chat]( const wxString& aText )
    {
        chat->Prefill( aText );
    };

    // «Añadir módulo» y «Pedir a la IA» en Módulos dejan escrita la petición en el chat.
    tools->GetModules()->OnAskAssistant = [chat]( const wxString& aText )
    {
        chat->Prefill( aText );
    };

    KeepToolbarsInPlace( aFrame, aAuiMgr );

    chat->OnNeedVisible = [aFrame]() { ShowAssistant( aFrame ); };

    // Cuando la IA termina un circuito puede encender la simulación viva.
    auto showSimulation = [aFrame, tools, &aAuiMgr]( const std::vector<std::string>& aProbes )
    {
        if( wxAuiPaneInfo& pane = aAuiMgr.GetPane( TOOLS_PANE_NAME ); !pane.IsShown() )
        {
            pane.Show( true );
            aAuiMgr.Update();
            RememberFrame( aFrame );
        }

        tools->ShowLive( aProbes );
    };

    chat->OnShowSimulation = showSimulation;

    aFrame->Bind( wxEVT_SIZE,
                  [aFrame]( wxSizeEvent& aEvent )
                  {
                      aEvent.Skip();
                      aFrame->CallAfter( [aFrame]() { FitSidePanes( aFrame ); } );
                  } );

    // Al cerrar el editor se recuerda qué paneles estaban abiertos.
    aFrame->Bind( wxEVT_CLOSE_WINDOW,
                  [aFrame]( wxCloseEvent& aEvent )
                  {
                      RestoreSidePanes( aFrame );
                      RememberFrame( aFrame );
                      aEvent.Skip();
                  } );

    aFrame->Bind( wxEVT_DESTROY,
                  [aFrame]( wxWindowDestroyEvent& aEvent )
                  {
                      if( aEvent.GetEventObject() == aFrame )
                          Frames().erase( aFrame );

                      aEvent.Skip();
                  } );

    // Marcas de Ver > Paneles.
    if( TOOL_MANAGER* toolMgr = aFrame->GetToolManager() )
    {
        ACTION_MANAGER* actionMgr = toolMgr->GetActionManager();

        auto shown = [&aAuiMgr]( const wxString& aName )
        {
            return [&aAuiMgr, aName]( const SELECTION& )
            {
                return aAuiMgr.GetPane( aName ).IsShown();
            };
        };

        actionMgr->SetConditions( AI_ACTIONS::showAssistant,
                                  ACTION_CONDITIONS().Check( shown( ASSISTANT_PANE_NAME ) ) );
        actionMgr->SetConditions( AI_ACTIONS::showTools,
                                  ACTION_CONDITIONS().Check( shown( TOOLS_PANE_NAME ) ) );
    }
}


void InstallManager( EDA_BASE_FRAME* aFrame, wxAuiManager& aAuiMgr )
{
    THEME::Refresh();
    Frames()[aFrame] = FRAME_INFO{ &aAuiMgr, MANAGER_NAME };

    PANE_STATE        state;
    const std::string key = Key( MANAGER_NAME, "asistente" );
    const bool        shown = !LoadState( state ) || !state.count( key ) || state[key];

    AI_CHAT_PANEL* chat = new AI_CHAT_PANEL( aFrame, aFrame );
    aAuiMgr.AddPane( chat, MakePaneInfo( ASSISTANT_PANE_NAME, T( "Trace PCB" ) )
                                   .Left()
                                   .Layer( 2 )
                                   .Floatable( false )
                                   .Movable( false )
                                   .MinSize( aFrame->FromDIP( wxSize( 300, 200 ) ) )
                                   .BestSize( aFrame->FromDIP( wxSize( 420, 600 ) ) )
                                   .Show( shown ) );
    Frames()[aFrame].columns = std::make_shared<COLUMNS>( aFrame, aAuiMgr );

    WELCOME_PAGE::Install( aFrame );
    CleanLibraries();

    if( DRAWER hands = MakeDrawer( MANAGER_NAME, aFrame ) )
        Frames()[aFrame].tabs = std::make_shared<TABS>( aFrame, hands );

    aFrame->Bind( wxEVT_SIZE,
                  [aFrame]( wxSizeEvent& aEvent )
                  {
                      aEvent.Skip();
                      aFrame->CallAfter( [aFrame]() { FitSidePanes( aFrame ); } );
                  } );

    aFrame->Bind( wxEVT_DESTROY,
                  [aFrame]( wxWindowDestroyEvent& aEvent )
                  {
                      if( aEvent.GetEventObject() == aFrame )
                          Frames().erase( aFrame );

                      aEvent.Skip();
                  } );

    if( TOOL_MANAGER* toolMgr = aFrame->GetToolManager() )
    {
        toolMgr->GetActionManager()->SetConditions(
                AI_ACTIONS::showAssistant,
                ACTION_CONDITIONS().Check(
                        [&aAuiMgr]( const SELECTION& )
                        {
                            return aAuiMgr.GetPane( ASSISTANT_PANE_NAME ).IsShown();
                        } ) );
    }
}


void AfterLayoutRestore( EDA_BASE_FRAME* aFrame, wxAuiManager& aAuiMgr )
{
    auto it = Frames().find( aFrame );

    if( it == Frames().end() )
        return;

    PANE_STATE state;
    bool       hadFile = LoadState( state );

    const std::string assistantKey = Key( it->second.editor, "asistente" );
    const std::string toolsKey = Key( it->second.editor, "herramientas" );
    const bool        firstRun = !hadFile || !state.count( assistantKey );

    wxAuiPaneInfo& assistant = aAuiMgr.GetPane( ASSISTANT_PANE_NAME );
    wxAuiPaneInfo& tools = aAuiMgr.GetPane( TOOLS_PANE_NAME );

    if( firstRun )
    {
        // Primera vez en este editor: la IA y las herramientas a la vista.
        assistant.Show( true );
        tools.Show( true );
        state[assistantKey] = true;
        state[toolsKey] = true;
        SaveState( state );
    }
    else
    {
        // El diseño de KiCad puede venir del KiCad oficial, que oculta los paneles que no
        // conoce; manda lo que guardó KiCad AI.
        assistant.Show( state[assistantKey] );
        tools.Show( state.count( toolsKey ) ? state[toolsKey] : true );
    }

    ShareColumn( aAuiMgr );

    if( wxAuiPaneInfo& props = aAuiMgr.GetPane( EDA_DRAW_FRAME::PropertiesPaneName() );
        IsSideTab( aAuiMgr, EDA_DRAW_FRAME::PropertiesPaneName() ) )
    {
        const std::string propsKey = Key( it->second.editor, "propiedades" );

        // Solo una de las dos; con un diseño anterior, que abría ambas, gana la IA.
        if( assistant.IsShown() )
            props.Show( false );
        else if( state.count( propsKey ) )
            props.Show( state[propsKey] );

        it->second.propertiesTab = props.IsShown();
    }

    ShowToolbars( aAuiMgr );
    aFrame->CallAfter( [aFrame]() { FitSidePanes( aFrame ); } );
}


void Uninstall( EDA_BASE_FRAME* aFrame )
{
    auto it = Frames().find( aFrame );

    if( it == Frames().end() || !it->second.auiMgr )
        return;

    if( AI_CHAT_PANEL* chat = dynamic_cast<AI_CHAT_PANEL*>(
                it->second.auiMgr->GetPane( ASSISTANT_PANE_NAME ).window ) )
    {
        chat->DetachCanvas();
    }
}


/// El chat de un editor; nada si no lo tiene.
static AI_CHAT_PANEL* ChatOf( EDA_BASE_FRAME* aFrame )
{
    auto it = Frames().find( aFrame );
    return it == Frames().end() || !it->second.auiMgr ? nullptr
                   : dynamic_cast<AI_CHAT_PANEL*>( it->second.auiMgr->GetPane( ASSISTANT_PANE_NAME ).window );
}


AI_ENGINE* EngineOf( EDA_BASE_FRAME* aFrame )
{
    AI_CHAT_PANEL* chat = ChatOf( aFrame );
    return chat ? chat->Engine() : nullptr;
}


void WriteToAssistant( EDA_BASE_FRAME* aFrame, const wxString& aText )
{
    if( AI_CHAT_PANEL* chat = ChatOf( aFrame ) )
        chat->Prefill( aText );
}


void OpenFabFile( EDA_BASE_FRAME* aFrame )
{
    if( const wxString board = aFrame->GetCurrentFileName(); wxFileName::FileExists( board ) )
        OpenFab( aFrame, board, [aFrame]( const wxString& aText ) { WriteToAssistant( aFrame, aText ); } );
    else
        wxMessageBox( T( "Guarda la placa y vuelve a abrir su archivo de fabricación." ), T( "Fabricación" ), wxOK | wxICON_INFORMATION, aFrame );
}


void AddPanelsToMenu( ACTION_MENU* aShowHidePanels )
{
    aShowHidePanels->Add( AI_ACTIONS::showAssistant, ACTION_MENU::CHECK );
    aShowHidePanels->Add( AI_ACTIONS::showTools, ACTION_MENU::CHECK );
    aShowHidePanels->AppendSeparator();
}


bool RememberedOpen( const std::string& aKey, bool aDefault )
{
    PANE_STATE state;
    LoadState( state );
    const auto it = state.find( aKey );
    return it == state.end() ? aDefault : it->second;
}


void RememberOpen( const std::string& aKey, bool aOpen )
{
    PANE_STATE state;
    LoadState( state );
    state[aKey] = aOpen;
    SaveState( state );
}


LOOK CurrentLook()
{
    return RememberedOpen( "ia.en_el_editor", false ) ? LOOK::SIDE : LOOK::CHAT;
}


void SetCurrentLook( LOOK aLook )
{
    RememberOpen( "ia.en_el_editor", aLook == LOOK::SIDE );
}


/// Si la IA dibuja en el editor, el visor solo sale si se pide.
static std::string SidePanelKey()
{
    return CurrentLook() == LOOK::SIDE ? "gestor.visor.editor" : "gestor.visor";
}


bool SidePanelWanted()
{
    return RememberedOpen( SidePanelKey(), CurrentLook() == LOOK::CHAT );
}


void WantSidePanel( bool aShow )
{
    RememberOpen( SidePanelKey(), aShow );
}

} // namespace AI_DOCK
