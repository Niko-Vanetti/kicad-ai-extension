/*
 * KiCad AI - paneles nativos de IA para KiCad
 * Copyright (C) 2026 Niko Vanetti y colaboradores
 * SPDX-License-Identifier: GPL-3.0-or-later
 */

/**
 * @file ai_dock.h
 * Punto de entrada de los paneles de KiCad AI en los editores de KiCad.
 *
 * Los parches de kicad/patches/ añaden una línea por gancho en
 * pcb_edit_frame.cpp, sch_edit_frame.cpp y los menús; todo lo demás vive aquí,
 * para que seguir cada versión estable de KiCad sea aplicar unas pocas líneas.
 */

#ifndef AI_DOCK_H
#define AI_DOCK_H

#include <tool/tool_action.h>
#include <tool/tool_interactive.h>

#include <wx/string.h>

#include <string>

class ACTION_MENU;
class EDA_BASE_FRAME;
class TOOL_MANAGER;
class wxAuiManager;

namespace AI_DOCK
{

class AI_ENGINE;

/// Nombres fijos de los paneles en el diseño guardado de KiCad.
inline const wxString ASSISTANT_PANE_NAME = wxS( "KiCadAI_Assistant" );
inline const wxString TOOLS_PANE_NAME = wxS( "KiCadAI_Tools" );

/// Archivo propio, dentro de la carpeta de ajustes de KiCad.
inline const wxString STATE_FILE_NAME = wxS( "kicad_ai_paneles.txt" );


/// Acciones de Ver > Paneles; aparecen también en Preferencias > Teclas rápidas.
struct AI_ACTIONS
{
    static TOOL_ACTION showAssistant;
    static TOOL_ACTION showTools;
    static TOOL_ACTION openFab;
    static TOOL_ACTION realSimulation;
};


/// Herramienta que atiende las acciones de mostrar y ocultar los paneles.
class PANELS_TOOL : public TOOL_INTERACTIVE
{
public:
    PANELS_TOOL();

    void Reset( RESET_REASON aReason ) override {}

    int ToggleAssistant( const TOOL_EVENT& aEvent );
    int ToggleTools( const TOOL_EVENT& aEvent );
    int OpenFabFile( const TOOL_EVENT& aEvent );

protected:
    void setTransitions() override;

private:
    int toggle( const wxString& aPaneName );
};


/**
 * Registra PANELS_TOOL. Va en setupTools(), antes de InitTools(), porque
 * RegisterTool() después de InitTools() no llama a Init() ni a setTransitions().
 */
void RegisterTools( TOOL_MANAGER* aToolManager );

/**
 * Crea los dos paneles y los añade al gestor de paneles del editor. Va justo
 * antes de RestoreAuiLayout(), con los demás AddPane().
 *
 * @param aEditor nombre corto del editor ("pcbnew" o "eeschema"), para guardar
 *                el estado de cada editor por separado.
 */
void Install( EDA_BASE_FRAME* aFrame, wxAuiManager& aAuiMgr, const wxString& aEditor );

/**
 * Aplica el estado guardado de los paneles después de que KiCad restaure su
 * diseño y antes del último Update(). La primera vez abre el asistente y las
 * herramientas; Propiedades queda en la pestaña de al lado.
 */
void AfterLayoutRestore( EDA_BASE_FRAME* aFrame, wxAuiManager& aAuiMgr );

/**
 * Quita las marcas de la IA del lienzo. Va al principio del destructor del
 * editor, antes de que KiCad borre el lienzo y su vista.
 */
void Uninstall( EDA_BASE_FRAME* aFrame );

/**
 * El chat de la ventana principal, a la derecha de los lanzadores: crea y abre proyectos y pasa
 * el encargo al editor. Va después de los demás AddPane() y antes de Update().
 */
void InstallManager( EDA_BASE_FRAME* aFrame, wxAuiManager& aAuiMgr );

/// Si algo que se abre y se cierra quedó abierto la última vez, y para recordarlo.
bool RememberedOpen( const std::string& aKey, bool aDefault );
void RememberOpen( const std::string& aKey, bool aOpen );

/// Dónde dibuja la IA lo que se le pide en la ventana principal.
enum class LOOK
{
    CHAT,       ///< junto al chat, en el visor: el editor trabaja escondido
    SIDE        ///< en el editor de KiCad, que se abre delante
};

LOOK CurrentLook();
void SetCurrentLook( LOOK aLook );

/// El panel de la derecha de la ventana principal se esconde solo si no tiene nada; esto es si la persona lo quiere ver.
bool SidePanelWanted();
void WantSidePanel( bool aShow );

/// El motor del chat de un editor; nada si no lo tiene.
AI_ENGINE* EngineOf( EDA_BASE_FRAME* aFrame );

/// Deja una pregunta escrita en el chat de ese editor, para seguirla.
void WriteToAssistant( EDA_BASE_FRAME* aFrame, const wxString& aText );

/// Abre el archivo de fabricación de la placa que se edita; «Pedir a la IA» escribe en el chat de ese editor.
void OpenFabFile( EDA_BASE_FRAME* aFrame );

/// Añade las dos entradas a Ver > Paneles.
void AddPanelsToMenu( ACTION_MENU* aShowHidePanels );

} // namespace AI_DOCK

#endif // AI_DOCK_H
