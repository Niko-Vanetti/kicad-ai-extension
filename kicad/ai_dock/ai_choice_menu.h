/*
 * KiCad AI - paneles nativos de IA para KiCad
 * Copyright (C) 2026 Niko Vanetti y colaboradores
 * SPDX-License-Identifier: GPL-3.0-or-later
 */

#ifndef AI_CHOICE_MENU_H
#define AI_CHOICE_MENU_H

#include <functional>
#include <vector>

#include <wx/window.h>

namespace AI_DOCK
{

struct CHOICE
{
    wxString title;
    wxString about;     ///< debajo, en gris
};

/// Una tarjeta sobre el botón con unas pocas opciones explicadas. Se cierra al elegir, con Esc o al pulsar fuera.
void ShowChoices( wxWindow* aAnchor, std::vector<CHOICE> aChoices, int aCurrent, std::function<void( int )> aOnPick );

} // namespace AI_DOCK

#endif // AI_CHOICE_MENU_H
