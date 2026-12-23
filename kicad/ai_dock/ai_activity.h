/*
 * KiCad AI - paneles nativos de IA para KiCad
 * Copyright (C) 2026 Niko Vanetti y colaboradores
 * SPDX-License-Identifier: GPL-3.0-or-later
 */

/**
 * @file ai_activity.h
 * Un dibujo animado por cada tipo de trabajo de la IA: una lupa cuando busca en internet, una
 * pista que avanza cuando enruta, una onda cuando simula... Los nombres son los de
 * kicad_ai/activity.py.
 */

#ifndef AI_ACTIVITY_H
#define AI_ACTIVITY_H

#include <string>

#include <wx/colour.h>
#include <wx/geometry.h>

class wxGraphicsContext;

namespace AI_DOCK
{

/// Dibuja el trabajo en el instante aSeconds. Un tiempo negativo da el dibujo quieto y completo.
void DrawActivity( wxGraphicsContext* aGc, const std::string& aKind, const wxRect2DDouble& aBox,
                   double aSeconds, const wxColour& aLine, const wxColour& aAccent );

} // namespace AI_DOCK

#endif // AI_ACTIVITY_H
