/*
 * KiCad AI - paneles nativos de IA para KiCad
 * Copyright (C) 2026 Niko Vanetti y colaboradores
 * SPDX-License-Identifier: GPL-3.0-or-later
 */

#include "ai_dock.h"

#include "ai_chat_panel.h"
#include "ai_canvas_link.h"
#include "ai_tools_panel.h"
#include "ai_components_page.h"
#include "ai_fab_page.h"
#include "ai_firmware_page.h"
#include "ai_modules_page.h"

#include <map>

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
        .FriendlyName( "Asistente de IA" )
        .Tooltip( "Mostrar u ocultar el asistente de IA" )
        .ToolbarState( TOOLBAR_STATE::TOGGLE ) );

TOOL_ACTION AI_ACTIONS::showTools( TOOL_ACTION_ARGS()
        .Name( "kicadai.Panels.showTools" )
        .Scope( AS_GLOBAL )
        .FriendlyName( "Herramientas de KiCad AI" )
        .Tooltip( "Mostrar u ocultar el simulador y las otras herramientas" )
        .ToolbarState( TOOLBAR_STATE::TOGGLE ) );


// ------------------------------------------------------------ registro de editores

namespace
{

struct FRAME_INFO
{
    wxAuiManager* auiMgr = nullptr;
    wxString      editor;
};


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


/// Guarda si los paneles de este editor están abiertos, sin tocar los de otros editores.
void RememberFrame( EDA_BASE_FRAME* aFrame )
{
    auto it = Frames().find( aFrame );

    if( it == Frames().end() || !it->second.auiMgr )
        return;

    PANE_STATE state;
    LoadState( state );

    wxAuiManager& mgr = *it->second.auiMgr;
    state[Key( it->second.editor, "asistente" )] = mgr.GetPane( ASSISTANT_PANE_NAME ).IsShown();
    state[Key( it->second.editor, "herramientas" )] = mgr.GetPane( TOOLS_PANE_NAME ).IsShown();
    SaveState( state );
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

PANELS_TOOL::PANELS_TOOL() :
        TOOL_INTERACTIVE( "kicadai.Panels" )
{
}


void PANELS_TOOL::setTransitions()
{
    Go( &PANELS_TOOL::ToggleAssistant, AI_ACTIONS::showAssistant.MakeEvent() );
    Go( &PANELS_TOOL::ToggleTools, AI_ACTIONS::showTools.MakeEvent() );
}


int PANELS_TOOL::ToggleAssistant( const TOOL_EVENT& )
{
    return toggle( ASSISTANT_PANE_NAME );
}


int PANELS_TOOL::ToggleTools( const TOOL_EVENT& )
{
    return toggle( TOOLS_PANE_NAME );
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

    pane.Show( !pane.IsShown() );
    it->second.auiMgr->Update();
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

    // Herramientas justo fuera de la barra izquierda y dentro de Propiedades, para que
    // Propiedades quede siempre al lado del asistente.
    int propertiesLayer = 5;

    if( wxAuiPaneInfo& props = aAuiMgr.GetPane( EDA_DRAW_FRAME::PropertiesPaneName() ); props.IsOk() )
        propertiesLayer = props.dock_layer;

    const int toolsLayer = std::max( 1, propertiesLayer - 1 );

    AI_CHAT_PANEL* chat = new AI_CHAT_PANEL( aFrame );
    aAuiMgr.AddPane( chat, MakePaneInfo( ASSISTANT_PANE_NAME, T( "Asistente de diseño" ) )
                                   .Left()
                                   .Layer( 6 )
                                   .TopDockable( false )
                                   .BottomDockable( false )
                                   .MinSize( aFrame->FromDIP( wxSize( 260, 200 ) ) )
                                   .BestSize( aFrame->FromDIP( wxSize( 340, 600 ) ) )
                                   .FloatingSize( aFrame->FromDIP( wxSize( 380, 640 ) ) )
                                   .Show( true ) );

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

    tools->AttachEngine( chat->Engine(), aFrame, aEditor );

    // «Preguntar a la IA» en la pestaña Componentes deja la pregunta empezada en el chat.
    tools->GetComponents()->OnAskAssistant = [chat]( const wxString& aText )
    {
        chat->Prefill( aText );
    };

    // «Pedir a la IA» en Fabricación deja escrito el pedido de un sustituto revisado.
    tools->GetFabrication()->OnAskAssistant = [chat]( const wxString& aText )
    {
        chat->Prefill( aText );
    };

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

    // Al cerrar el editor se recuerda qué paneles estaban abiertos.
    aFrame->Bind( wxEVT_CLOSE_WINDOW,
                  [aFrame]( wxCloseEvent& aEvent )
                  {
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
        // Primera vez en este editor: todo a la vista, Propiedades incluida.
        assistant.Show( true );
        tools.Show( true );

        if( wxAuiPaneInfo& props = aAuiMgr.GetPane( EDA_DRAW_FRAME::PropertiesPaneName() );
            props.IsOk() )
        {
            props.Show( true );
        }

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


void AddPanelsToMenu( ACTION_MENU* aShowHidePanels )
{
    aShowHidePanels->Add( AI_ACTIONS::showAssistant, ACTION_MENU::CHECK );
    aShowHidePanels->Add( AI_ACTIONS::showTools, ACTION_MENU::CHECK );
    aShowHidePanels->AppendSeparator();
}

} // namespace AI_DOCK
