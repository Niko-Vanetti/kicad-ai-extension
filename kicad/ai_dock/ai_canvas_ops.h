/*
 * KiCad AI - paneles nativos de IA para KiCad
 * Copyright (C) 2026 Niko Vanetti y colaboradores
 * SPDX-License-Identifier: GPL-3.0-or-later
 */

/**
 * @file ai_canvas_ops.h
 * Las manos de la IA en el editor: cada orden cambia el documento abierto a la
 * vista de la persona y queda como un paso de Ctrl+Z. La API oficial de KiCad 10
 * no permite editar el esquemático; aquí se usan las mismas funciones que las
 * herramientas de KiCad.
 */

#ifndef AI_CANVAS_OPS_H
#define AI_CANVAS_OPS_H

#include <functional>

#include <json_common.h>

#include <wx/string.h>

class EDA_BASE_FRAME;

namespace AI_DOCK
{

/// La ventana principal de KiCad, entre los editores con chat.
inline const wxString MANAGER_NAME = wxS( "kicad" );

/// Si la IA de la ventana principal está trabajando: lo pone su chat y lo mira la lista de proyectos.
inline bool& ManagerWorking()
{
    static bool working = false;
    return working;
}

/// Hace una orden ({"op": "wire", ...}) y devuelve {"ok": true, ...} o {"ok": false,
/// "error": "...", "busy": true si la persona está a media acción}. Las medidas van en mm.
using DRAWER = std::function<nlohmann::json( const nlohmann::json& aOrder )>;
using DRAWER_FACTORY = std::function<DRAWER( EDA_BASE_FRAME* )>;

/// Lo llama el código que se compila dentro de cada editor, al cargarse.
bool RegisterDrawer( const wxString& aEditor, DRAWER_FACTORY aFactory );

/// Las manos para este editor; vacío si no tiene.
DRAWER MakeDrawer( const wxString& aEditor, EDA_BASE_FRAME* aFrame );

} // namespace AI_DOCK

#endif // AI_CANVAS_OPS_H
