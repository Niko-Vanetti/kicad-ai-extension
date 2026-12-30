/*
 * KiCad AI - paneles nativos de IA para KiCad
 * Copyright (C) 2026 Niko Vanetti y colaboradores
 * SPDX-License-Identifier: GPL-3.0-or-later
 */

/**
 * @file ai_history_list.h
 * Ver › Paneles › Historial local: las versiones guardadas del proyecto abierto, por días y en una línea de tiempo.
 * Lee KiCad (kicad/local_history_pane.cpp); aquí se enseña y se elige a cuál volver.
 */

#ifndef AI_HISTORY_LIST_H
#define AI_HISTORY_LIST_H

#include "ai_dock_widgets.h"

#include <functional>
#include <set>
#include <string>
#include <vector>

#include <wx/datetime.h>
#include <wx/scrolwin.h>

namespace AI_DOCK
{

struct HISTORY_VERSION
{
    std::string hash;
    std::string message;
    wxDateTime  date;
};


class HISTORY_LIST : public wxScrolledCanvas
{
public:
    explicit HISTORY_LIST( wxWindow* aParent );

    /// Las versiones, la última primero. No se mueve lo que se estaba mirando.
    void SetVersions( std::vector<HISTORY_VERSION> aVersions );

    std::function<void( const std::string& )> OnRestore;

private:
    struct ROW
    {
        int      version = -1;      ///< -1 en un día o en «N más»
        wxString title;
        wxString detail;
        wxString time;
        int      from = -1;         ///< en «N más», la versión donde empiezan
        int      top = 0;
        int      height = 0;
    };

    void rebuild();
    void onPaint();
    void onMouse( wxMouseEvent& aEvent );
    void choose( int aRow );
    int  rowAt( int aY ) const;

    std::vector<HISTORY_VERSION> m_versions;
    std::vector<ROW>             m_rows;
    std::set<std::string>        m_opened;      ///< grupos de guardados automáticos desplegados
    SLIM_SCROLL                  m_scroll;
    int                          m_hover = -1;
};


/// El panel entero, con su título y su botón de cerrar.
class HISTORY_PANEL : public wxPanel
{
public:
    explicit HISTORY_PANEL( wxWindow* aParent );

    HISTORY_LIST*         List() const { return m_list; }
    std::function<void()> OnClose;

private:
    HISTORY_LIST* m_list;
};

} // namespace AI_DOCK

#endif // AI_HISTORY_LIST_H
