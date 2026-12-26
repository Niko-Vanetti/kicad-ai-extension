/*
 * KiCad AI - paneles nativos de IA para KiCad
 * Copyright (C) 2026 Niko Vanetti y colaboradores
 * SPDX-License-Identifier: GPL-3.0-or-later
 */

/**
 * @file ai_columns.h
 * Las tres columnas de la ventana principal: Trace PCB, los proyectos y los lanzadores. Cada una se arrastra por su
 * asa para cambiarla de sitio, y el separador cambia el ancho. Orden y anchos se recuerdan.
 */

#ifndef AI_COLUMNS_H
#define AI_COLUMNS_H

#include "ai_dock_logic.h"

#include <array>

#include <wx/event.h>
#include <wx/timer.h>

class EDA_BASE_FRAME;
class wxAuiManager;

namespace AI_DOCK
{

class COLUMNS : public wxEvtHandler
{
public:
    /// Va después de añadir los tres paneles y antes de Update().
    COLUMNS( EDA_BASE_FRAME* aFrame, wxAuiManager& aAuiMgr );
    ~COLUMNS() override;

    /// Reparte el ancho de la ventana según lo que eligió la persona.
    void Fit();

    /// Mientras se arrastra el asa: la columna salta en cuanto pasa la mitad de su vecina.
    void Drag( COLUMN aColumn, int aScreenX );

    /// Al soltarla.
    void Drop();

    void Menu( COLUMN aColumn, wxWindow* aOver );

private:
    void apply();       ///< pone cada panel en su lado
    void setWidths( int aChat, int aProjects );
    void check();       ///< ¿movió la persona un separador?
    void save();
    wxWindow* window( COLUMN aColumn ) const;

    EDA_BASE_FRAME* m_frame;
    wxAuiManager&   m_auiMgr;
    COLUMN_LAYOUT   m_layout;
    int             m_chat = 0;         ///< los anchos que puso el programa, en píxeles
    int             m_projects = 0;
    bool            m_busy = false;
    wxTimer         m_timer;
};

} // namespace AI_DOCK

#endif // AI_COLUMNS_H
