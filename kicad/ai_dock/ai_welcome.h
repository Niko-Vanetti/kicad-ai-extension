/*
 * KiCad AI - paneles nativos de IA para KiCad
 * Copyright (C) 2026 Niko Vanetti y colaboradores
 * SPDX-License-Identifier: GPL-3.0-or-later
 */

/**
 * @file ai_welcome.h
 * Para qué usa cada quien KiCad AI: se pregunta la primera vez, y la IA habla y diseña según eso. Se cambia debajo del
 * chat o en Preferencias.
 */

#ifndef AI_WELCOME_H
#define AI_WELCOME_H

#include "ai_dock_theme.h"

#include <functional>
#include <vector>

#include <wx/timer.h>
#include <wx/window.h>

namespace AI_DOCK
{

/// La entrada del menú Preferencias.
constexpr int CHOOSE_GOAL_ID = 29347;

struct GOAL
{
    const char* id;         ///< los de kicad_ai/agent.py (GOALS)
    const char* name;       ///< en el botón del chat
    const char* title;
    const char* about;
    const char* brief;      ///< lo mismo, en el menú del chat
    const char* sample;     ///< cómo habla
    ICON        icon;
    const char* examples[4];
};

const std::vector<GOAL>& Goals();

/// Cuál se eligió; -1 si aún ninguno.
int  CurrentGoal();
void SetCurrentGoal( int aGoal );


class WELCOME_PAGE : public wxWindow
{
public:
    /// La enseña si nunca se eligió, y deja puesto el menú.
    static void Install( wxWindow* aFrame );
    static void Open( wxWindow* aFrame );

private:
    explicit WELCOME_PAGE( wxWindow* aFrame );

    void onPaint();
    void onMouse( wxMouseEvent& aEvent );
    void onKey( wxKeyEvent& aEvent );
    void point( int aCard );
    void choose( int aCard );
    void leave();

    std::vector<wxRect> m_cards;
    int                 m_hover = -1;
    int                 m_chosen;
    wxTimer             m_timer;
    wxLongLong          m_since;
    wxLongLong          m_leaving = 0;
};

} // namespace AI_DOCK

#endif // AI_WELCOME_H
