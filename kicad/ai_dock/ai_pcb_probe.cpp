// SPDX-License-Identifier: GPL-3.0-or-later
#include "ai_canvas_link.h"
#include <board.h>
#include <footprint.h>
#include <pad.h>
#include <pcb_edit_frame.h>

namespace AI_DOCK
{
namespace
{
LOCATOR PadLocator( EDA_DRAW_FRAME* aFrame )
{
    auto* frame = dynamic_cast<PCB_EDIT_FRAME*>( aFrame );
    return [frame]( const PROBLEM& query )
    {
        std::vector<MARK_SPOT> spots;
        if( !frame || !frame->GetBoard() || query.nets.empty() )
            return spots;

        wxString net = wxString::FromUTF8( query.nets.front() );
        for( auto* footprint : frame->GetBoard()->Footprints() )
        {
            for( auto* pad : footprint->Pads() )
            {
                if( pad->GetNetname() != net )
                    continue;

                MARK_SPOT spot;
                spot.center = VECTOR2D( pad->GetPosition() );
                if( pad->IsSelected() )
                    return std::vector<MARK_SPOT>{ spot };
                if( spots.empty() )
                    spots.push_back( spot );
            }
        }
        return spots;
    };
}

const bool registered = RegisterLocator( wxS( "pcbnew-probe" ), &PadLocator );
}
}
