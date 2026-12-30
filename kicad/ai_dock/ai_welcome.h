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

/// Pregunta dónde guardar los proyectos y devuelve la carpeta «KiCad AI» que iría ahí; vacío si se cancela.
wxString AskProjectsFolder( wxWindow* aParent, const wxString& aNow );

/// La deja como la de los proyectos, o avisa de que ahí no se puede escribir.
bool KeepProjectsFolder( wxWindow* aParent, const wxString& aFolder );


class WELCOME_PAGE : public wxWindow
{
public:
    /// La enseña si nunca se eligió.
    static void Install( wxWindow* aFrame );
    static void Open( wxWindow* aFrame );

    /// Está abierta y tapa esa ventana. Lo que flota sobre ella (la investigación, los avisos) se esconde mientras tanto.
    static bool Over( const wxWindow* aFrame );

    /// Pregunta dónde guardar los proyectos y lo cambia.
    static void ChooseFolder( wxWindow* aParent );

    /// Se eligió otra carpeta de proyectos.
    static std::function<void()> OnFolder;

private:
    explicit WELCOME_PAGE( wxWindow* aFrame );

    void onPaint();
    void onMouse( wxMouseEvent& aEvent );
    void onKey( wxKeyEvent& aEvent );
    void point( int aCard );
    void choose( int aCard );
    void changeFolder();
    void leave();
    bool cover();                           ///< encima de todo y a todo el ancho; true si algo cambió

    std::vector<wxRect> m_cards;
    int                 m_hover = -1;       ///< después de las tarjetas, la carpeta
    wxString            m_folder;
    int                 m_chosen;
    wxTimer             m_timer;
    wxLongLong          m_since;
    wxLongLong          m_leaving = 0;
};

} // namespace AI_DOCK

#endif // AI_WELCOME_H
