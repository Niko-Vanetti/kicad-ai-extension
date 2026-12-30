/*
 * KiCad AI - paneles nativos de IA para KiCad
 * Copyright (C) 2026 Niko Vanetti y colaboradores
 * SPDX-License-Identifier: GPL-3.0-or-later
 */

/**
 * @file ai_share_card.h
 * Los modelos que hizo la IA y esperan permiso para subir a la base comunitaria.
 */

#ifndef AI_SHARE_CARD_H
#define AI_SHARE_CARD_H

#include "ai_dock_widgets.h"

namespace AI_DOCK
{

class AI_ENGINE;

/// Sale solo si hay algo que compartir, y abre la lista. aEngine puede faltar.
FLAT_BUTTON* MakeShareButton( wxWindow* aParent, AI_ENGINE* aEngine );

} // namespace AI_DOCK

#endif // AI_SHARE_CARD_H
