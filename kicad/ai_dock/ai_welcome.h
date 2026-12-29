/*
 * KiCad AI - paneles nativos de IA para KiCad
 * Copyright (C) 2026 Niko Vanetti y colaboradores
 * SPDX-License-Identifier: GPL-3.0-or-later
 */

/**
 * @file ai_welcome.h
 * La primera vez que se abre: con cuánto de KiCad a la vista quiere trabajar cada quien y si la IA decide sola o
 * pregunta. Va dentro de la ventana principal, y se vuelve a ella desde Preferencias.
 */

#ifndef AI_WELCOME_H
#define AI_WELCOME_H

#include "ai_dock.h"

#include <functional>
#include <vector>

#include <wx/window.h>

namespace AI_DOCK
{

/// La entrada del menú Preferencias.
constexpr int CHOOSE_LOOK_ID = 29347;

/// La IA pregunta lo importante antes de hacerlo, en vez de decidirlo todo.
bool AiAsks();
void SetAiAsks( bool aAsks );

/// Quien pinta la ventana principal se entera del cambio aquí.
void WhenLookChanges( std::function<void()> aDo );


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
    void press( int aSpot );

    struct SPOT
    {
        wxRect box;
        int    what;        ///< 0 y 1, la interfaz; 3 y 4, la IA; 5, empezar
    };

    std::vector<SPOT> m_spots;
    LOOK              m_look;
    bool              m_asks;
    bool              m_first;
    int               m_hover = -1;
};

} // namespace AI_DOCK

#endif // AI_WELCOME_H
