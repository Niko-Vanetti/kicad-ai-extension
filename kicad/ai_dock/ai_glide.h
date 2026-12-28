/*
 * KiCad AI - paneles nativos de IA para KiCad
 * Copyright (C) 2026 Niko Vanetti y colaboradores
 * SPDX-License-Identifier: GPL-3.0-or-later
 */

/**
 * @file ai_glide.h
 * Lleva la vista del dibujo a otro sitio deslizándose, para que se pueda seguir con los ojos.
 */

#ifndef AI_GLIDE_H
#define AI_GLIDE_H

#include <math/box2.h>

#include <wx/longlong.h>
#include <wx/timer.h>

class EDA_DRAW_PANEL_GAL;

namespace AI_DOCK
{

class GLIDE : public wxEvtHandler
{
public:
    explicit GLIDE( EDA_DRAW_PANEL_GAL* aCanvas );

    /// Hasta ver esa zona.
    void To( const BOX2D& aWant );

    /// Lo justo para que se vea, con el mismo zoom. Nada si ya está bien a la vista.
    void Reveal( const BOX2D& aWant );

    void Stop() { m_timer.Stop(); }

private:
    void step();

    EDA_DRAW_PANEL_GAL* m_canvas;
    BOX2D               m_from, m_to;
    wxLongLong          m_since = 0;
    wxTimer             m_timer;
};

} // namespace AI_DOCK

#endif // AI_GLIDE_H
