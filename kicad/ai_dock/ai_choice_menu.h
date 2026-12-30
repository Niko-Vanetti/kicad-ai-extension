/*
 * KiCad AI - paneles nativos de IA para KiCad
 * Copyright (C) 2026 Niko Vanetti y colaboradores
 * SPDX-License-Identifier: GPL-3.0-or-later
 */

/**
 * @file ai_choice_menu.h
 * La tarjeta de elegir, igual en todos los paneles: debajo de un botón o donde se pulsó con el derecho. Se cierra al
 * elegir, con Esc o al pulsar fuera; con el teclado se mueve con las flechas.
 */

#ifndef AI_CHOICE_MENU_H
#define AI_CHOICE_MENU_H

#include "ai_dock_theme.h"

#include <functional>
#include <vector>

#include <wx/window.h>

namespace AI_DOCK
{

struct CHOICE
{
    wxString title;
    wxString about;                 ///< debajo, en gris
    ICON     icon = ICON::NONE;
    bool     enabled = true;
    bool     checked = false;       ///< además de la actual, para lo que se enciende y se apaga
    bool     line = false;          ///< separa de lo de arriba
};

/// Sobre un botón. aHeading, qué se está eligiendo; puede ir vacío.
void ShowChoices( wxWindow* aAnchor, std::vector<CHOICE> aChoices, int aCurrent, std::function<void( int )> aOnPick,
                  const wxString& aHeading = wxEmptyString );

/// Espera a que se elija y lo devuelve; -1 si se cerró. Sin aAnchor sale donde está el ratón.
int PickChoice( wxWindow* aOwner, std::vector<CHOICE> aChoices, int aCurrent = -1, wxWindow* aAnchor = nullptr,
                const wxString& aHeading = wxEmptyString );

} // namespace AI_DOCK

#endif // AI_CHOICE_MENU_H
