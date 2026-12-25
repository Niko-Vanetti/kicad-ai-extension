// SPDX-License-Identifier: GPL-3.0-or-later
#include "ai_canvas_link.h"
#include <board.h>
#include <footprint.h>
#include <pad.h>
#include <pcb_edit_frame.h>
#include <pcb_track.h>
#include <set>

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

        for( auto* footprint : frame->GetBoard()->Footprints() )
        {
            for( auto* pad : footprint->Pads() )
            {
                if( !SameNet( std::string( pad->GetNetname().ToUTF8() ), query.nets.front() ) )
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

/// Lo que hay bajo la sonda en la placa: un pad o una pista. La corriente es la del pad, o la
/// del pad más cercano de esa pista.
PICKER CopperPicker( EDA_DRAW_FRAME* aFrame )
{
    auto* frame = dynamic_cast<PCB_EDIT_FRAME*>( aFrame );
    return [frame]( const VECTOR2D& aAt, double aSlack, bool aCurrent )
    {
        PROBE_TARGET found;
        if( !frame || !frame->GetBoard() )
            return found;

        const VECTOR2I at( aAt );
        const int      slack = static_cast<int>( aSlack / 2 );

        auto take = [&found]( const wxString& aNet, const VECTOR2D& aPoint )
        {
            if( found.net.empty() && !aNet.IsEmpty() && !aNet.StartsWith( wxS( "unconnected-" ) ) )
            {
                found.net = std::string( aNet.ToUTF8() );
                found.point = aPoint;
            }
        };

        for( auto* footprint : frame->GetBoard()->Footprints() )
        {
            for( auto* pad : footprint->Pads() )
            {
                if( pad->HitTest( at ) )
                    take( pad->GetNetname(), VECTOR2D( pad->GetPosition() ) );
            }
        }

        for( auto* track : frame->GetBoard()->Tracks() )
        {
            if( found.net.empty() && track->HitTest( at, slack ) )
            {
                const VECTOR2I    a = track->GetStart(), b = track->GetEnd();
                const SEGMENT_HIT hit = NearestOnSegment( aAt.x, aAt.y, a.x, a.y, b.x, b.y );
                take( track->GetNetname(), VECTOR2D( hit.x, hit.y ) );
            }
        }

        if( aCurrent )
        {
            PROBE_TARGET part;
            double       nearest = 0;

            // Sin margen se pide la pieza que está justo debajo, tenga ahí un pad o no.
            if( aSlack <= 0 )
            {
                for( auto* footprint : frame->GetBoard()->Footprints() )
                {
                    const BOX2I  box = footprint->GetBoundingBox( false );
                    const double area = double( box.GetWidth() ) * box.GetHeight();

                    if( !box.Contains( at ) || ( part.part && area >= nearest ) )
                        continue;

                    part.part = true;
                    part.net = std::string( footprint->GetReference().ToUTF8() );
                    part.box = BOX2D( VECTOR2D( box.GetOrigin() ), VECTOR2D( box.GetSize() ) );
                    part.point = part.box.GetCenter();
                    nearest = area;
                }

                return part;
            }

            for( auto* footprint : frame->GetBoard()->Footprints() )
            {
                std::set<wxString> nets;

                for( auto* pad : footprint->Pads() )
                {
                    if( !pad->GetNetname().IsEmpty() )
                        nets.insert( pad->GetNetname() );
                }

                for( auto* pad : footprint->Pads() )
                {
                    const std::string net( pad->GetNetname().ToUTF8() );
                    const VECTOR2D    point( pad->GetPosition() );
                    const double      distance = ( point - found.point ).EuclideanNorm();

                    if( found.net.empty() || net != found.net || ( part.part && distance >= nearest ) )
                        continue;

                    const std::string ref( footprint->GetReference().ToUTF8() );
                    part.part = true;
                    part.net = nets.size() > 2 ? ref + "|" + net : ref;
                    part.point = point;
                    part.box = BOX2D( VECTOR2D( footprint->GetBoundingBox( false ).GetOrigin() ),
                                      VECTOR2D( footprint->GetBoundingBox( false ).GetSize() ) );
                    nearest = distance;
                }
            }

            return part;
        }

        for( auto* track : frame->GetBoard()->Tracks() )
        {
            if( !found.net.empty() && track->Type() != PCB_VIA_T
                    && std::string( track->GetNetname().ToUTF8() ) == found.net )
            {
                found.wires.emplace_back( track->GetStart(), track->GetEnd() );
            }
        }

        return found;
    };
}

const bool registered = RegisterPicker( wxS( "pcbnew" ), &CopperPicker )
                        && RegisterLocator( wxS( "pcbnew-probe" ), &PadLocator );
}
}
