/*
 * KiCad AI - paneles nativos de IA para KiCad
 * Copyright (C) 2026 Niko Vanetti y colaboradores
 * SPDX-License-Identifier: GPL-3.0-or-later
 */

/**
 * @file ai_bare_part.h
 * Una huella para mirarla, sin sus letreros de relleno. Solo para pcbnew.
 */

#ifndef AI_BARE_PART_H
#define AI_BARE_PART_H

#include <vector>

#include <footprint.h>
#include <pcb_field.h>

namespace AI_DOCK
{

/// Fuera «REF**», «${REFERENCE}» y el nombre completo, que tapan la pieza. Una huella que solo es texto se queda igual.
inline void BarePart( FOOTPRINT* aPart )
{
    if( aPart->TextOnly() )
        return;

    for( PCB_FIELD* field : aPart->GetFields() )
        field->SetVisible( false );

    const std::vector<BOARD_ITEM*> items( aPart->GraphicalItems().begin(), aPart->GraphicalItems().end() );

    for( BOARD_ITEM* item : items )
    {
        if( item->Type() == PCB_TEXT_T && item->GetLayer() == F_Fab )
        {
            aPart->Remove( item );
            delete item;
        }
    }
}

} // namespace AI_DOCK

#endif // AI_BARE_PART_H
