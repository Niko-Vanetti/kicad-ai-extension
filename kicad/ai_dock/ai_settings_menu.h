/*
 * KiCad AI - paneles nativos de IA para KiCad
 * Copyright (C) 2026 Niko Vanetti y colaboradores
 * SPDX-License-Identifier: GPL-3.0-or-later
 */

/**
 * @file ai_settings_menu.h
 * Preferencias › Configuración de la IA, Bibliotecas y Proyectos: todo lo que se puede ajustar de KiCad AI, en menús
 * que enseñan lo elegido. Las órdenes las atiende el chat de la ventana principal, que es quien guarda esos ajustes.
 */

#ifndef AI_SETTINGS_MENU_H
#define AI_SETTINGS_MENU_H

class ACTION_MENU;
class EDA_BASE_FRAME;

namespace AI_DOCK
{

/// Las órdenes del menú. Los grupos van seguidos: la segunda opción es la primera más uno.
enum SETTING_ID : int
{
    SET_FIRST = 29360,
    SET_GOAL = SET_FIRST,               ///< tres, en el orden de Goals()
    SET_LOOK = SET_GOAL + 3,            ///< el visor, el editor
    SET_SHEETS = SET_LOOK + 2,          ///< hojas, bloques
    SET_IDEAS = SET_SHEETS + 2,         ///< las incluidas, ninguna, Copilot
    SET_PERMITS = SET_IDEAS + 3,        ///< pedir aprobación, acceso completo
    SET_GITHUB = SET_PERMITS + 2,       ///< conectar o desvincular
    SET_FOLLOW,
    SET_SOUND,
    SET_CLICK,                          ///< tres, en el orden de CLICK_KEY
    SET_MODELS = SET_CLICK + 3,
    SET_KEEP,                           ///< tres, en el orden de KEEP_CHOICES
    SET_FOLDER = SET_KEEP + 3,
    SET_LAST = SET_FOLDER
};

/// Los plazos de las bibliotecas, en días; 0 es nunca. Los de kicad_ai/bibliotecas.py.
constexpr int KEEP_CHOICES[] = { 15, 30, 0 };

/// Pone los tres menús en Preferencias de la ventana principal.
void AddSettingsToMenu( ACTION_MENU* aMenu, EDA_BASE_FRAME* aFrame );

} // namespace AI_DOCK

#endif // AI_SETTINGS_MENU_H
