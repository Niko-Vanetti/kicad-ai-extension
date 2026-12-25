/*
 * KiCad AI - paneles nativos de IA para KiCad
 * Copyright (C) 2026 Niko Vanetti y colaboradores
 * SPDX-License-Identifier: GPL-3.0-or-later
 */

/**
 * @file ai_projects_panel.h
 * Todos los proyectos de la persona, a la izquierda de la ventana principal: abrirlos, agruparlos,
 * renombrarlos, duplicarlos, borrarlos y usar un bloque de uno en otro. Los busca el motor
 * (kicad_ai/proyectos.py). Se compila dentro del ejecutable kicad.
 */

#ifndef AI_PROJECTS_PANEL_H
#define AI_PROJECTS_PANEL_H

#include "ai_canvas_ops.h"
#include "ai_engine.h"

#include <map>
#include <memory>
#include <set>
#include <string>
#include <vector>

#include <wx/panel.h>
#include <wx/timer.h>

class KICAD_MANAGER_FRAME;
class wxStaticText;

namespace AI_DOCK
{

class FLAT_BUTTON;
class PROJECT_LIST;
class TEXT_BOX;

/// El panel de los archivos del proyecto abierto, que ahora solo sale si se pide.
inline const wxString PROJECT_FILES_PANE = wxS( "ProjectTree" );
inline const char*    PROJECT_FILES_KEY = "gestor.archivos";


/// Una fila de la lista.
struct PROJECT_ROW
{
    enum class KIND
    {
        GROUP,
        PROJECT,
        BLOCK,
        NOTE
    };

    KIND        kind = KIND::NOTE;
    std::string text;
    std::string detail;
    std::string path;      ///< el proyecto; en un bloque, el suyo
    std::string id;        ///< el bloque, o el nombre del grupo
    std::string group;
    bool        open = false;       ///< desplegado
    bool        current = false;    ///< el proyecto abierto en KiCad

    /// Lo que la distingue de las demás al rehacer la lista.
    std::string Key() const { return std::to_string( static_cast<int>( kind ) ) + path + "|" + id; }
};


class PROJECTS_PANEL : public wxPanel
{
public:
    explicit PROJECTS_PANEL( KICAD_MANAGER_FRAME* aFrame );

    void FocusList();

private:
    struct PROJECT
    {
        std::string path;
        std::string name;
        std::string folder;
        std::string group;
        double      changed = 0;
    };

    using DONE = std::function<void( const nlohmann::json& )>;

    /// Pide algo al motor. Los fallos se enseñan; si no, sigue aDone.
    void ask( nlohmann::json aRequest, DONE aDone );
    void refresh();
    void take( const nlohmann::json& aEvent );
    void search();
    void rebuild();
    void updateBar();
    void say( const wxString& aText );

    /// Hace una orden de las manos del gestor; enseña el fallo y devuelve si salió.
    bool hands( const nlohmann::json& aOrder );

    std::string    openProject() const;
    const PROJECT* find( const std::string& aPath ) const;

    void activate( const PROJECT_ROW& aRow );
    void toggle( const PROJECT_ROW& aRow );
    void contextMenu( const PROJECT_ROW* aRow );
    void moreMenu();
    void moveMenu();

    void openPath( const std::string& aPath );
    void create();
    void rename( const std::string& aPath );
    void duplicate( const std::string& aPath );
    void remove( const std::vector<std::string>& aPaths );
    void trash( const nlohmann::json& aPlan );
    void moveTo( const std::vector<std::string>& aPaths, const std::string& aGroup );
    void moveToNew( const std::vector<std::string>& aPaths );
    void renameGroup( const std::string& aName );
    void addFolder();
    void showFiles( bool aShow );
    bool filesShown() const;
    void reuse( const PROJECT_ROW& aBlock, bool aNewProject );
    void onIdle( wxIdleEvent& aEvent );

    KICAD_MANAGER_FRAME*                  m_frame;
    std::unique_ptr<AI_ENGINE>            m_engine;
    DRAWER                                m_hands;
    TEXT_BOX*                             m_search;
    PROJECT_LIST*                         m_list;
    wxPanel*                              m_bar;
    wxStaticText*                         m_barText;
    FLAT_BUTTON*                          m_barOpen;
    FLAT_BUTTON*                          m_barMove;
    FLAT_BUTTON*                          m_barDelete;
    wxTimer                               m_rest;        ///< cierra el motor cuando nadie lo usa
    wxTimer                               m_typing;
    std::vector<PROJECT>                  m_projects;
    std::vector<std::string>              m_groups;
    std::map<std::string, nlohmann::json> m_blocks;      ///< los de cada proyecto desplegado
    std::set<std::string>                 m_unfolded;
    nlohmann::json                        m_found;       ///< bloques que casan con lo que se busca
    wxString                              m_note;
    std::string                           m_lastOpen;
    int                                   m_waiting = 0;
    int                                   m_searchTurn = 0;
    bool                                  m_loaded = false;
    wxLongLong                            m_listedAt = 0;
};

} // namespace AI_DOCK

#endif // AI_PROJECTS_PANEL_H
