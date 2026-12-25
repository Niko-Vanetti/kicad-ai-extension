/*
 * KiCad AI - paneles nativos de IA para KiCad
 * Copyright (C) 2026 Niko Vanetti y colaboradores
 * SPDX-License-Identifier: GPL-3.0-or-later
 */

/**
 * @file ai_sch_locator.cpp
 * Dónde van los círculos «!» de los problemas en el esquemático. Se compila
 * dentro del editor de esquemas (el parche lo añade a eeschema), porque usa sus
 * clases; se registra solo al cargarse.
 *
 * Cada problema trae las redes y la pieza de la placa. En la hoja que se ve, el
 * «!» va en el medio del cable más largo de cada red; si la red no tiene cable
 * aquí, en su etiqueta o en el pin de una pieza. Si el problema solo nombra una
 * pieza, va en su pin (si lo da) o en la pieza.
 */

#include <ai_canvas_link.h>

#include <algorithm>
#include <limits>

#include <base_units.h>
#include <sch_connection.h>
#include <sch_edit_frame.h>
#include <schematic.h>
#include <tool/tool_manager.h>
#include <tools/sch_actions.h>
#include <sch_label.h>
#include <sch_line.h>
#include <sch_painter.h>
#include <sch_pin.h>
#include <sch_screen.h>
#include <sch_sheet.h>
#include <sch_sheet_pin.h>
#include <sch_sheet_path.h>
#include <sch_symbol.h>
#include <transform.h>

namespace AI_DOCK
{

namespace
{

wxString Short( const wxString& aNet )
{
    return aNet.AfterLast( '/' );
}


/// 2: misma red; 1: mismo nombre corto (otra hoja o etiqueta local); 0: no.
int Match( const SCH_ITEM* aItem, const SCH_SHEET_PATH& aSheet, const wxString& aNet )
{
    SCH_CONNECTION* conn = aItem->Connection( &aSheet );

    if( !conn )
        return 0;

    wxString name = conn->Name();

    if( SameNet( std::string( name.ToUTF8() ), std::string( aNet.ToUTF8() ) ) )
        return 2;

    if( Short( name ) == Short( aNet ) && !Short( aNet ).IsEmpty() )
        return 1;

    return 0;
}


std::optional<VECTOR2D> FindNet( SCH_SCREEN* aScreen, const SCH_SHEET_PATH& aSheet,
                                 const wxString& aNet, int* aScore = nullptr )
{
    std::optional<VECTOR2D> best;
    int                     bestScore = 0;
    double                  bestLength = -1;

    auto offer = [&]( const VECTOR2D& aPos, int aItemScore, double aLength )
    {
        if( aItemScore > bestScore || ( aItemScore == bestScore && aLength > bestLength ) )
        {
            best = aPos;
            bestScore = aItemScore;
            bestLength = aLength;
        }
    };

    for( SCH_ITEM* item : aScreen->Items().OfType( SCH_LINE_T ) )
    {
        SCH_LINE* line = static_cast<SCH_LINE*>( item );

        if( !line->IsWire() )
            continue;

        if( int score = Match( line, aSheet, aNet ) )
        {
            VECTOR2D mid = ( VECTOR2D( line->GetStartPoint() ) + VECTOR2D( line->GetEndPoint() ) ) / 2;
            offer( mid, score * 10 + 2, line->GetLength() );
        }
    }

    if( bestScore >= 20 )
    {
        if( aScore )
            *aScore = bestScore / 10;

        return best;
    }

    for( KICAD_T type : { SCH_LABEL_T, SCH_GLOBAL_LABEL_T, SCH_HIER_LABEL_T } )
    {
        for( SCH_ITEM* item : aScreen->Items().OfType( type ) )
        {
            if( int score = Match( item, aSheet, aNet ) )
                offer( VECTOR2D( item->GetPosition() ), score * 10 + 1, 0 );
        }
    }

    if( bestScore >= 20 )
    {
        if( aScore )
            *aScore = bestScore / 10;

        return best;
    }

    for( SCH_ITEM* item : aScreen->Items().OfType( SCH_SYMBOL_T ) )
    {
        SCH_SYMBOL* symbol = static_cast<SCH_SYMBOL*>( item );

        for( SCH_PIN* pin : symbol->GetPins( &aSheet ) )
        {
            if( int score = Match( pin, aSheet, aNet ) )
                offer( VECTOR2D( pin->GetPosition() ), score * 10, 0 );
        }
    }

    if( aScore )
        *aScore = bestScore / 10;

    return best;
}


std::optional<VECTOR2D> FindPart( SCH_SCREEN* aScreen, const SCH_SHEET_PATH& aSheet,
                                  const wxString& aRef, const wxString& aPad )
{
    for( SCH_ITEM* item : aScreen->Items().OfType( SCH_SYMBOL_T ) )
    {
        SCH_SYMBOL* symbol = static_cast<SCH_SYMBOL*>( item );

        if( symbol->GetRef( &aSheet ) != aRef )
            continue;

        if( !aPad.IsEmpty() )
        {
            for( SCH_PIN* pin : symbol->GetPins( &aSheet ) )
            {
                if( pin->GetNumber() == aPad )
                    return VECTOR2D( pin->GetPosition() );
            }
        }

        return VECTOR2D( symbol->GetPosition() );
    }

    return std::nullopt;
}


std::vector<MARK_SPOT> SpotsOn( SCH_SCREEN* aScreen, const SCH_SHEET_PATH& aSheet,
                               const PROBLEM& aProblem )
{
    std::vector<MARK_SPOT> spots;

    if( !aScreen )
        return spots;

    auto add = [&spots]( const VECTOR2D& aPos )
    {
        for( const MARK_SPOT& s : spots )
        {
            if( ( s.center - aPos ).EuclideanNorm() < 1 )
                return;
        }

        MARK_SPOT spot;
        spot.center = aPos;
        spots.push_back( spot );
    };

    // Un problema de pieza va junto a la pieza; los de señal, sobre sus redes.
    if( aProblem.kind == ISSUE_KIND::PART && !aProblem.nearRef.empty() )
    {
        if( auto pos = FindPart( aScreen, aSheet, wxString::FromUTF8( aProblem.nearRef ),
                                 wxString::FromUTF8( aProblem.nearPad ) ) )
        {
            add( *pos );
            return spots;
        }
    }

    for( const std::string& net : aProblem.nets )
    {
        if( auto pos = FindNet( aScreen, aSheet, wxString::FromUTF8( net ) ) )
            add( *pos );
    }

    if( spots.empty() && !aProblem.nearRef.empty() )
    {
        if( auto pos = FindPart( aScreen, aSheet, wxString::FromUTF8( aProblem.nearRef ),
                                 wxString::FromUTF8( aProblem.nearPad ) ) )
        {
            add( *pos );
        }
    }

    return spots;
}


LOCATOR MakeLocator( EDA_DRAW_FRAME* aFrame )
{
    SCH_EDIT_FRAME* frame = dynamic_cast<SCH_EDIT_FRAME*>( aFrame );

    return [frame]( const PROBLEM& aProblem )
    {
        if( !frame || !frame->GetScreen() )
            return std::vector<MARK_SPOT>();

        return SpotsOn( frame->GetScreen(), frame->GetCurrentSheet(), aProblem );
    };
}


/// Abre la primera hoja de la jerarquía donde está el problema.
REVEALER MakeRevealer( EDA_DRAW_FRAME* aFrame )
{
    SCH_EDIT_FRAME* frame = dynamic_cast<SCH_EDIT_FRAME*>( aFrame );

    return [frame]( const PROBLEM& aProblem )
    {
        if( !frame )
            return false;

        const SCH_SHEET_PATH current = frame->GetCurrentSheet();

        // Gana la hoja donde la red coincide entera (la placa nombra la instancia,
        // como /ampli_ht_horizontal/S_OUT+); si no, la primera con el nombre corto.
        SCH_SHEET_LIST  sheets = frame->Schematic().Hierarchy();
        SCH_SHEET_PATH* best = nullptr;
        int             bestScore = 0;

        for( SCH_SHEET_PATH& sheet : sheets )
        {
            SCH_SCREEN* screen = sheet.LastScreen();

            if( !screen )
                continue;

            int score = 0;

            for( const std::string& net : aProblem.nets )
            {
                int netScore = 0;

                if( FindNet( screen, sheet, wxString::FromUTF8( net ), &netScore ) )
                    score += netScore;
            }

            if( !aProblem.nearRef.empty()
                    && FindPart( screen, sheet, wxString::FromUTF8( aProblem.nearRef ), wxEmptyString ) )
            {
                score += 2;
            }

            if( score > bestScore )
            {
                best = &sheet;
                bestScore = score;
            }
        }

        if( best && !( *best == current ) )
        {
            frame->GetToolManager()->RunAction<SCH_SHEET_PATH*>( SCH_ACTIONS::changeSheet, best );
            return true;
        }

        return false;
    };
}


LOCATOR ProbeLocator( EDA_DRAW_FRAME* aFrame )
{
    auto* frame = dynamic_cast<SCH_EDIT_FRAME*>( aFrame );
    return [frame]( const PROBLEM& query )
    {
        std::vector<MARK_SPOT> spots;
        if( frame && frame->GetScreen() && !query.nets.empty() )
        {
            int score = 0;
            auto pos = FindNet( frame->GetScreen(), frame->GetCurrentSheet(),
                                wxString::FromUTF8( query.nets.front() ), &score );
            if( pos && score == 2 )
            {
                MARK_SPOT spot;
                spot.center = *pos;
                spots.push_back( spot );
            }
        }
        return spots;
    };
}


/// La caja y los pines de una pieza de la hoja que se ve, para accionarla con un clic.
LOCATOR PartLocator( EDA_DRAW_FRAME* aFrame )
{
    auto* frame = dynamic_cast<SCH_EDIT_FRAME*>( aFrame );
    return [frame]( const PROBLEM& query )
    {
        std::vector<MARK_SPOT> spots;

        if( !frame || !frame->GetScreen() )
            return spots;

        const SCH_SHEET_PATH sheet = frame->GetCurrentSheet();
        const wxString       ref = wxString::FromUTF8( query.nearRef );

        for( SCH_ITEM* item : frame->GetScreen()->Items().OfType( SCH_SYMBOL_T ) )
        {
            SCH_SYMBOL* symbol = static_cast<SCH_SYMBOL*>( item );

            if( symbol->GetRef( &sheet ) != ref )
                continue;

            const BOX2I box = symbol->GetBodyAndPinsBoundingBox();
            MARK_SPOT   spot;
            spot.box = BOX2D( VECTOR2D( box.GetOrigin() ), VECTOR2D( box.GetSize() ) );
            spot.box.Normalize();
            spot.center = spot.box.GetCenter();
            spot.hasBox = true;

            std::vector<SCH_PIN*> pins = symbol->GetPins( &sheet );

            // Una sonda de corriente va en la pata de su red, no en medio de la pieza.
            for( const SCH_PIN* pin : pins )
            {
                SCH_CONNECTION* conn = pin->Connection( &sheet );

                if( !query.nets.empty() && !query.nets.front().empty() && conn
                    && SameNet( std::string( conn->Name().ToUTF8() ), query.nets.front() ) )
                {
                    spot.center = VECTOR2D( pin->GetPosition() );
                    break;
                }
            }

            std::sort( pins.begin(), pins.end(),
                       []( const SCH_PIN* a, const SCH_PIN* b )
                       {
                           const wxString& x = a->GetNumber();
                           const wxString& y = b->GetNumber();
                           return x.length() != y.length() ? x.length() < y.length() : x < y;
                       } );

            for( const SCH_PIN* pin : pins )
                spot.pins.push_back( VECTOR2D( pin->GetPosition() ) );

            // Con esto se vuelve a dibujar la pieza con sus contactos movidos.
            const TRANSFORM            transform = symbol->GetTransform();
            const VECTOR2I             origin = symbol->GetPosition();
            const SCH_RENDER_SETTINGS* look = frame->GetRenderSettings();

            spot.unit = symbol->GetUnit();
            spot.iuPerMm = schIUScale.IU_PER_MM;
            spot.place = [transform, origin]( double aX, double aY )
            {
                // En el archivo la Y sube; dentro de KiCad, baja.
                return VECTOR2D( transform.TransformCoordinate(
                                         VECTOR2I( schIUScale.mmToIU( aX ), schIUScale.mmToIU( -aY ) ) )
                                 + origin );
            };
            spot.pen = look->GetDefaultPenWidth();
            spot.line = look->GetLayerColor( LAYER_DEVICE );
            spot.pin = look->GetLayerColor( LAYER_PIN );
            spot.body = look->GetLayerColor( LAYER_DEVICE_BACKGROUND );
            spot.paper = look->GetLayerColor( LAYER_SCHEMATIC_BACKGROUND );

            spots.push_back( spot );
        }

        return spots;
    };
}


/// El cuadro de la hoja que se ve por el que se llega a una pieza que está más adentro.
LOCATOR SheetLocator( EDA_DRAW_FRAME* aFrame )
{
    auto* frame = dynamic_cast<SCH_EDIT_FRAME*>( aFrame );
    return [frame]( const PROBLEM& query )
    {
        std::vector<MARK_SPOT> spots;

        if( !frame || !frame->GetScreen() || query.nearRef.empty() )
            return spots;

        const SCH_SHEET_PATH here = frame->GetCurrentSheet();
        const wxString       ref = wxString::FromUTF8( query.nearRef );

        for( const SCH_SHEET_PATH& path : frame->Schematic().Hierarchy() )
        {
            if( path.size() <= here.size() || !path.LastScreen() )
                continue;

            bool below = true;

            for( unsigned i = 0; i < here.size() && below; ++i )
                below = path.GetSheet( i )->m_Uuid == here.GetSheet( i )->m_Uuid;

            if( !below || !FindPart( path.LastScreen(), path, ref, wxEmptyString ) )
                continue;

            const SCH_SHEET* box = path.GetSheet( here.size() );
            MARK_SPOT        spot;
            spot.box = BOX2D( VECTOR2D( box->GetPosition() ), VECTOR2D( box->GetSize() ) );
            spot.box.Normalize();
            spot.center = spot.box.GetCenter();
            spot.hasBox = true;

            // En un borde sin pines, para no tapar sus nombres.
            bool left = false, right = false;

            for( const SCH_SHEET_PIN* pin : box->GetPins() )
            {
                left |= pin->GetSide() == SHEET_SIDE::LEFT;
                right |= pin->GetSide() == SHEET_SIDE::RIGHT;
            }

            if( !left )
                spot.center.x = spot.box.GetLeft();
            else if( !right )
                spot.center.x = spot.box.GetRight();
            else
                spot.center.y = spot.box.GetBottom();

            spots.push_back( spot );
            break;
        }

        return spots;
    };
}


/// Lo que hay bajo la sonda: el cable, el pin o la etiqueta más cercanos y, sobre una pieza, su
/// pata más próxima. La de corriente mide siempre en una pata.
PICKER MakePicker( EDA_DRAW_FRAME* aFrame )
{
    auto* frame = dynamic_cast<SCH_EDIT_FRAME*>( aFrame );

    return [frame]( const VECTOR2D& aAt, double aSlack, bool aCurrent )
    {
        PROBE_TARGET best;

        if( !frame || !frame->GetScreen() )
            return best;

        SCH_SCREEN*          screen = frame->GetScreen();
        const SCH_SHEET_PATH sheet = frame->GetCurrentSheet();
        double               nearest = aSlack;

        auto netOf = [&sheet]( const SCH_ITEM* aItem )
        {
            SCH_CONNECTION* conn = aItem->Connection( &sheet );
            const wxString  name = conn && conn->IsNet() ? conn->Name() : wxString();
            return name.StartsWith( wxS( "unconnected-" ) ) ? std::string()
                                                            : std::string( name.ToUTF8() );
        };

        auto offer = [&]( const std::string& aNet, const VECTOR2D& aPoint, double aDistance )
        {
            if( !aNet.empty() && aDistance <= nearest )
            {
                best.net = aNet;
                best.point = aPoint;
                nearest = aDistance;
            }
        };

        for( SCH_ITEM* item : screen->Items().OfType( SCH_LINE_T ) )
        {
            const SCH_LINE* line = static_cast<SCH_LINE*>( item );

            if( !line->IsWire() )
                continue;

            const VECTOR2I    a = line->GetStartPoint(), b = line->GetEndPoint();
            const SEGMENT_HIT hit = NearestOnSegment( aAt.x, aAt.y, a.x, a.y, b.x, b.y );

            if( hit.distance <= nearest )
                offer( netOf( line ), VECTOR2D( hit.x, hit.y ), hit.distance );
        }

        for( KICAD_T type : { SCH_LABEL_T, SCH_GLOBAL_LABEL_T, SCH_HIER_LABEL_T } )
        {
            for( SCH_ITEM* item : screen->Items().OfType( type ) )
            {
                if( item->GetBoundingBox().Contains( VECTOR2I( aAt ) ) )
                    offer( netOf( item ), VECTOR2D( item->GetPosition() ), 0.5 * aSlack );
            }
        }

        SCH_SYMBOL* under = nullptr;
        double      area = 0;

        for( SCH_ITEM* item : screen->Items().OfType( SCH_SYMBOL_T ) )
        {
            SCH_SYMBOL* symbol = static_cast<SCH_SYMBOL*>( item );

            for( SCH_PIN* pin : symbol->GetPins( &sheet ) )
            {
                const VECTOR2D at( pin->GetPosition() );
                const double   distance = ( at - aAt ).EuclideanNorm();

                if( distance <= nearest )
                    offer( netOf( pin ), at, distance );
            }

            const BOX2I box = symbol->GetBodyAndPinsBoundingBox();

            if( box.Contains( VECTOR2I( aAt ) ) )
            {
                const double size = double( box.GetWidth() ) * box.GetHeight();

                if( !under || size < area )
                {
                    under = symbol;
                    area = size;
                }
            }
        }

        if( best.net.empty() && under && under->IsPower() )
        {
            // El símbolo de +5V o de GND es su red.
            for( SCH_PIN* pin : under->GetPins( &sheet ) )
            {
                best.net = netOf( pin );
                best.point = VECTOR2D( pin->GetPosition() );
            }
        }

        // La pata más cercana a un punto, de una pieza o de una red.
        SCH_SYMBOL* owner = nullptr;
        SCH_PIN*    leg = nullptr;

        auto nearestLeg = [&]( const VECTOR2D& aFrom, const SCH_SYMBOL* aOnly, const std::string& aNet,
                               double aLimit )
        {
            for( SCH_ITEM* item : screen->Items().OfType( SCH_SYMBOL_T ) )
            {
                SCH_SYMBOL* symbol = static_cast<SCH_SYMBOL*>( item );

                if( symbol->IsPower() || ( aOnly && symbol != aOnly ) )
                    continue;

                for( SCH_PIN* pin : symbol->GetPins( &sheet ) )
                {
                    const double      distance = ( VECTOR2D( pin->GetPosition() ) - aFrom ).EuclideanNorm();
                    const std::string net = netOf( pin );

                    if( distance < aLimit && !net.empty() && ( aNet.empty() || SameNet( net, aNet ) ) )
                    {
                        owner = symbol;
                        leg = pin;
                        aLimit = distance;
                    }
                }
            }
        };

        const double anywhere = std::numeric_limits<double>::max();

        if( aCurrent )
        {
            nearestLeg( aAt, nullptr, "", aSlack );

            if( !leg && under && !under->IsPower() )
                nearestLeg( aAt, under, "", anywhere );

            if( !leg && !best.net.empty() )
                nearestLeg( best.point, nullptr, best.net, anywhere );

            best = PROBE_TARGET();

            if( !leg )
                return best;

            const BOX2I       box = owner->GetBodyAndPinsBoundingBox();
            const std::string ref( owner->GetRef( &sheet ).ToUTF8() );
            best.part = true;
            best.net = owner->GetAllLibPins().size() > 2 ? ref + "|" + netOf( leg ) : ref;
            best.box = BOX2D( VECTOR2D( box.GetOrigin() ), VECTOR2D( box.GetSize() ) );
            best.box.Normalize();
            best.point = VECTOR2D( leg->GetPosition() );
            return best;
        }

        if( best.net.empty() && under )
        {
            nearestLeg( aAt, under, "", anywhere );

            if( leg )
            {
                best.net = netOf( leg );
                best.point = VECTOR2D( leg->GetPosition() );
            }
        }

        if( !best.net.empty() )
        {
            for( SCH_ITEM* item : screen->Items().OfType( SCH_LINE_T ) )
            {
                const SCH_LINE* line = static_cast<SCH_LINE*>( item );

                if( line->IsWire() && SameNet( netOf( line ), best.net ) )
                    best.wires.emplace_back( line->GetStartPoint(), line->GetEndPoint() );
            }
        }

        return best;
    };
}


const bool g_registered = RegisterPicker( wxS( "eeschema" ), &MakePicker )
                          && RegisterLocator( wxS( "eeschema-part" ), &PartLocator )
                          && RegisterLocator( wxS( "eeschema-sheet" ), &SheetLocator )
                          && RegisterLocator( wxS( "eeschema-probe" ), &ProbeLocator )
                          && RegisterLocator( wxS( "eeschema" ), &MakeLocator )
                          && RegisterRevealer( wxS( "eeschema" ), &MakeRevealer );

} // namespace

} // namespace AI_DOCK
