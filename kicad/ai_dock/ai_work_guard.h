/*
 * KiCad AI - paneles nativos de IA para KiCad
 * Copyright (C) 2026 Niko Vanetti y colaboradores
 * SPDX-License-Identifier: GPL-3.0-or-later
 */

/**
 * @file ai_work_guard.h
 * Quien toca justo la pieza en la que está trabajando la IA recibe un «¡Eh! ¡Que estoy trabajando
 * aquí!» animado, y el ratón se aparta solo. El clic no llega a KiCad, así que no estorba a nadie.
 */

#ifndef AI_WORK_GUARD_H
#define AI_WORK_GUARD_H

#include <functional>
#include <optional>
#include <vector>

#include <wx/gdicmn.h>
#include <wx/longlong.h>

#include <math/box2.h>

class wxWindow;

namespace AI_DOCK
{

/// Dónde está trabajando la IA ahora: lo último que tocó, en unidades del dibujo.
class WORK_AREA
{
public:
    void Add( const BOX2I& aBox );

    /// La IA acabó ese paso: lo suyo se suelta enseguida.
    void Done();

    /// La IA acabó del todo.
    void Clear() { m_spots.clear(); }

    /// Lo que está tocando la IA en ese punto.
    std::optional<BOX2I> At( const VECTOR2I& aPoint ) const;

private:
    struct SPOT
    {
        BOX2I      box;
        wxLongLong until;
    };

    std::vector<SPOT> m_spots;
};


/// Vigila los clics y teclas de un dibujo. aHit da, en píxeles del lienzo, lo que toca la IA en un
/// punto, o nada. Hay que llamarlo después de enlazar los demás manejadores del lienzo.
void GuardWork( wxWindow* aCanvas, std::function<std::optional<wxRect>( const wxPoint& )> aHit );

} // namespace AI_DOCK

#endif // AI_WORK_GUARD_H
