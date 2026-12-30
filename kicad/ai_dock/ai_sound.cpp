/*
 * KiCad AI - paneles nativos de IA para KiCad
 * Copyright (C) 2026 Niko Vanetti y colaboradores
 * SPDX-License-Identifier: GPL-3.0-or-later
 */

#include "ai_sound.h"

#include "ai_dock_logic.h"

#include <memory>
#include <vector>

#include <wx/log.h>
#include <wx/sound.h>

namespace AI_DOCK
{

void Chime( bool aBoard )
{
    // Se guardan: mientras suena, el sistema lee de aquí.
    static std::vector<unsigned char> waves[2];
    static std::unique_ptr<wxSound>   sounds[2];
    const int                         which = aBoard ? 1 : 0;
    wxLogNull                         quiet;    // un equipo sin sonido no es un error

    if( !sounds[which] )
    {
        waves[which] = ChimeWave( aBoard ? std::vector<double>{ 659.26, 783.99, 1046.50 }
                                         : std::vector<double>{ 659.26, 987.77 } );
        sounds[which] = std::make_unique<wxSound>( waves[which].size(), waves[which].data() );
    }

    if( sounds[which]->IsOk() )
        sounds[which]->Play( wxSOUND_ASYNC );
}

} // namespace AI_DOCK
