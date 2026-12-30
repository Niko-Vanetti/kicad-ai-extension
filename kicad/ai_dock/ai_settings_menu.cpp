/*
 * KiCad AI - paneles nativos de IA para KiCad
 * Copyright (C) 2026 Niko Vanetti y colaboradores
 * SPDX-License-Identifier: GPL-3.0-or-later
 */

#include "ai_settings_menu.h"

#include "ai_dock_logic.h"
#include "ai_dock_theme.h"
#include "ai_libraries_window.h"
#include "ai_welcome.h"

#include <bitmaps.h>
#include <tool/action_menu.h>

#include <vector>

namespace AI_DOCK
{

namespace
{

ACTION_MENU* Submenu( const wxString& aTitle, BITMAPS aIcon = BITMAPS::INVALID_BITMAP )
{
    ACTION_MENU* menu = new ACTION_MENU( false );
    menu->SetTitle( aTitle );

    if( aIcon != BITMAPS::INVALID_BITMAP )
        menu->SetIcon( aIcon );

    return menu;
}


/// Una marca que se enciende y se apaga; lo que enseña lo dice el chat al abrirse el menú.
void Mark( ACTION_MENU* aMenu, int aId, const wxString& aLabel )
{
    aMenu->Add( aLabel, wxEmptyString, aId, BITMAPS::INVALID_BITMAP, true );
}


ACTION_MENU* Group( const wxString& aTitle, int aFirst, const std::vector<wxString>& aLabels )
{
    ACTION_MENU* menu = Submenu( aTitle );

    for( size_t i = 0; i < aLabels.size(); ++i )
        Mark( menu, aFirst + static_cast<int>( i ), aLabels[i] );

    return menu;
}

} // namespace


void AddSettingsToMenu( ACTION_MENU* aMenu, EDA_BASE_FRAME* aFrame )
{
    ACTION_MENU*          ai = Submenu( T( "Configuración de la IA" ), BITMAPS::preference );
    std::vector<wxString> goals, keys;

    for( const GOAL& goal : Goals() )
        goals.push_back( T( goal.title ) );

    for( CLICK_KEY key : { CLICK_KEY::ALT, CLICK_KEY::CTRL, CLICK_KEY::SHIFT } )
        keys.push_back( wxString::Format( T( "%s + clic" ), wxString::FromUTF8( ClickKeyName( key ) ) ) );

    ai->Add( T( "Modelos y cuentas…" ), wxEmptyString, SET_MODELS, BITMAPS::INVALID_BITMAP );
    ai->AppendSeparator();
    ai->Add( Group( T( "Para qué lo usas" ), SET_GOAL, goals ) );
    ai->Add( Group( T( "Dónde dibuja" ), SET_LOOK, { T( "En el visor, al lado del chat" ), T( "En el editor de KiCad" ) } ) );
    ai->Add( Group( T( "Organización del esquema" ), SET_SHEETS,
                    { T( "Hojas: una por función" ), T( "Bloques: todo en una sola hoja" ) } ) );
    ai->Add( Group( T( "Sugerencias para empezar" ), SET_IDEAS,
                    { T( "Las incluidas" ), T( "Ninguna" ), T( "Con GitHub Copilot (consume créditos de tu plan, también del gratis)" ) } ) );
    ai->AppendSeparator();
    ai->Add( Group( T( "Permisos" ), SET_PERMITS,
                    { T( "Pedir aprobación antes de escribir en tus carpetas o en GitHub" ), T( "Acceso completo" ) } ) );
    ai->Add( T( "Conectar GitHub…" ), wxEmptyString, SET_GITHUB, BITMAPS::INVALID_BITMAP );
    ai->AppendSeparator();
    Mark( ai, SET_FOLLOW, T( "La vista sigue a la IA" ) );
    Mark( ai, SET_SOUND, T( "Sonido cuando termina" ) );
    ai->Add( Group( T( "Abrir una recomendación" ), SET_CLICK, keys ) );
    aMenu->Add( ai );

    ACTION_MENU* libraries = Submenu( T( "Bibliotecas" ), BITMAPS::library );
    AddLibrariesToMenu( libraries, aFrame );
    libraries->Add( Group( T( "Borrar las que no uses" ), SET_KEEP, { T( "A los 15 días" ), T( "Al mes" ), T( "Nunca" ) } ) );
    aMenu->Add( libraries );

    aMenu->Add( T( "Carpeta de los proyectos…" ), T( "Dónde se guardan los proyectos nuevos" ), SET_FOLDER, BITMAPS::directory );
}

} // namespace AI_DOCK
