/*
 * KiCad AI - paneles nativos de IA para KiCad
 * Copyright (C) 2026 Niko Vanetti y colaboradores
 * SPDX-License-Identifier: GPL-3.0-or-later
 */

/**
 * @file ai_projects_panel.h
 * Los proyectos de la persona, a la izquierda de la ventana principal: una fila cada uno, con hace cuánto se tocó,
 * agrupados por las carpetas que ha ido añadiendo, que se contraen. El abierto enseña debajo sus placas: cada
 * una con su PCB y sus esquemáticos, sin mezclarse. También se renombran, duplican, juntan y borran, y desde
 * un proyecto se trae un bloque de otro. Los busca el motor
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
class UPDATE_NOTE;

/// El panel de los archivos del proyecto abierto, que ahora solo sale si se pide.
inline const wxString PROJECT_FILES_PANE = wxS( "ProjectTree" );
inline const char*    PROJECT_FILES_KEY = "gestor.archivos";


/// Una fila de la lista.
struct PROJECT_ROW
{
    enum class KIND
    {
        FOLDER,     ///< una carpeta de la lista: el título de una sección
        PROJECT,
        PART,       ///< una de sus carpetas: una placa con sus esquemáticos debajo
        SHEET,
        BOARD,
        BLOCK,
        NOTE
    };

    KIND        kind = KIND::NOTE;
    std::string text;
    std::string detail;    ///< a la derecha; en un proyecto, cuándo cambió
    std::string count;     ///< cuántos proyectos hay en esa carpeta
    std::string path;      ///< el proyecto; en un bloque, el suyo
    std::string id;        ///< el bloque o el archivo
    double      changed = 0;        ///< cuándo, en segundos
    bool        open = false;       ///< desplegado
    int         depth = 0;          ///< cuánto cuelga una hoja
    bool        kids = false;       ///< una hoja con otras dentro: se contrae
    bool        loose = false;      ///< una hoja que no cuelga del esquema del proyecto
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
        double      changed = 0;
        std::vector<std::string> boards;    ///< el proyecto de KiCad de cada placa; el primero es path
    };

    using DONE = std::function<void( const nlohmann::json& )>;

    /// Pide algo al motor. Los fallos se enseñan; si no, sigue aDone.
    void ask( nlohmann::json aRequest, DONE aDone );

    /// Lo mismo sin mirar qué contesta. El motor se cierra solo cuando nadie espera nada.
    void request( nlohmann::json aRequest, DONE aDone );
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

    enum class VIEW
    {
        HOME,       ///< los proyectos, con el abierto desplegado
        BLOCKS      ///< los bloques de los demás, para traer uno
    };

    void go( VIEW aView );
    void loadFiles();
    std::string filesStamp() const;
    void rowsHome( std::vector<PROJECT_ROW>& aRows, const wxString& aTyped );
    void rowsProject( std::vector<PROJECT_ROW>& aRows );
    void rowsBlocks( std::vector<PROJECT_ROW>& aRows );
    void contextMenu( const PROJECT_ROW* aRow );
    void moreMenu();

    void openPath( const std::string& aPath );
    void create( const std::string& aFolder = std::string() );     ///< vacía, la de proyectos de KiCad
    void addBoard();
    void rename( const std::string& aPath, bool aWhole = true );
    void duplicate( const std::string& aPath );
    void remove( const std::vector<std::string>& aPaths, bool aWhole = true );
    void trash( const nlohmann::json& aPlan );
    void join( const std::string& aInto, const std::vector<std::string>& aPaths );
    void addFolder();
    void listFolder( const std::string& aPath, bool aListed );
    void showSearch( bool aShow );
    void showFiles( bool aShow );
    bool filesShown() const;
    void reuse( const PROJECT_ROW& aBlock, bool aNewProject );
    void onIdle( wxIdleEvent& aEvent );

    KICAD_MANAGER_FRAME*                  m_frame;
    std::unique_ptr<AI_ENGINE>            m_engine;
    DRAWER                                m_hands;
    TEXT_BOX*                             m_search;
    UPDATE_NOTE*                          m_update;      ///< hay una versión nueva
    PROJECT_LIST*                         m_list;
    wxPanel*                              m_bar;
    wxStaticText*                         m_barText;
    FLAT_BUTTON*                          m_barOpen;
    FLAT_BUTTON*                          m_barJoin;
    FLAT_BUTTON*                          m_barDelete;
    wxTimer                               m_rest;        ///< cierra el motor cuando nadie lo usa
    wxTimer                               m_typing;
    std::vector<PROJECT>                  m_projects;
    VIEW                                  m_view = VIEW::HOME;
    nlohmann::json                        m_files;       ///< las placas del proyecto abierto, con sus hojas
    std::string                           m_filesStamp;
    nlohmann::json                        m_found;       ///< bloques que casan con lo que se busca
    std::vector<std::string>              m_places;      ///< las carpetas de la lista
    std::string                           m_root;        ///< la de proyectos de KiCad
    wxStaticText*                         m_title;
    FLAT_BUTTON*                          m_place;       ///< añadir una carpeta a la lista
    FLAT_BUTTON*                          m_back;
    FLAT_BUTTON*                          m_new;
    FLAT_BUTTON*                          m_find;
    FLAT_BUTTON*                          m_more;
    wxTimer                               m_beat;        ///< mira si la IA trabaja
    wxString                              m_note;
    std::string                           m_lastOpen;
    std::string                           m_reveal;      ///< la carpeta recién creada, para enseñarla
    bool                                  m_byName = false;
    int                                   m_waiting = 0;
    int                                   m_searchTurn = 0;
    bool                                  m_asked  = false;
    bool                                  m_loaded = false;
    wxLongLong                            m_listedAt = 0;
};

} // namespace AI_DOCK

#endif // AI_PROJECTS_PANEL_H
