/*
 * KiCad AI - paneles nativos de IA para KiCad
 * Copyright (C) 2026 Niko Vanetti y colaboradores
 * SPDX-License-Identifier: GPL-3.0-or-later
 */

/**
 * @file ai_columns.h
 * Las tres columnas de la ventana principal, siempre en el mismo sitio: los proyectos, el chat y, a la derecha, lo que
 * hace la IA. El reparto sale del ancho de la ventana; la tercera se esconde si no tiene nada que enseñar o si la persona
 * no la quiere, y el chat ocupa su sitio.
 */

#ifndef AI_COLUMNS_H
#define AI_COLUMNS_H

#include <wx/timer.h>

class EDA_BASE_FRAME;
class wxAuiManager;

namespace AI_DOCK
{

class COLUMNS
{
public:
    /// Va después de añadir los tres paneles y antes de Update().
    COLUMNS( EDA_BASE_FRAME* aFrame, wxAuiManager& aAuiMgr );

    /// Reparte el ancho de la ventana.
    void Fit();

private:
    /// Mira si la de la derecha tiene que salir o irse.
    void look();

    EDA_BASE_FRAME* m_frame;
    wxAuiManager&   m_auiMgr;
    wxTimer         m_timer;
    bool            m_side = true;
};

} // namespace AI_DOCK

#endif // AI_COLUMNS_H
