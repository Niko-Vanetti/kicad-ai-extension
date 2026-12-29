/*
 * KiCad AI - paneles nativos de IA para KiCad
 * Copyright (C) 2026 Niko Vanetti y colaboradores
 * SPDX-License-Identifier: GPL-3.0-or-later
 */

/**
 * @file ai_pcb_drawer.cpp
 * La IA hace la placa abierta: trae las piezas del esquema, las coloca, traza las pistas y rellena
 * el cobre. Lo que decide lo decide el motor (kicad_ai/pcb); aquí solo están las manos.
 *
 * Cada orden es un BOARD_COMMIT: se ve al momento y es un paso propio del historial (ver
 * undo_owner.h), que el Ctrl+Z de la persona no toca. No guarda el archivo.
 */

#include <ai_canvas_ops.h>

#include <cmath>
#include <map>
#include <memory>
#include <optional>
#include <set>
#include <vector>

#include <base_units.h>
#include <board.h>
#include <board_commit.h>
#include <board_design_settings.h>
#include <connectivity/connectivity_data.h>
#include <drc/drc_engine.h>
#include <footprint.h>
#include <geometry/shape_poly_set.h>
#include <kiway.h>
#include <kiway_player.h>
#include <lib_id.h>
#include <mail_type.h>
#include <netclass.h>
#include <netlist_reader/board_netlist_updater.h>
#include <netlist_reader/netlist_reader.h>
#include <netlist_reader/pcb_netlist.h>
#include <pad.h>
#include <pcb_draw_panel_gal.h>
#include <pcb_edit_frame.h>
#include <pcb_io/pcb_io.h>
#include <pcb_io/pcb_io_mgr.h>
#include <pcb_shape.h>
#include <pcb_text.h>
#include <pcb_track.h>
#include <project/net_settings.h>
#include <reporter.h>
#include <richio.h>
#include <tool/actions.h>
#include <tool/tool_manager.h>
#include <tools/drc_tool.h>
#include <undo_owner.h>
#include <view/view.h>
#include <wildcards_and_files_ext.h>
#include <zone.h>
#include <zone_filler.h>

#include <wx/dialog.h>
#include <wx/filename.h>
#include <wx/toplevel.h>

#include "../ai_glide.h"
#include "../ai_work_guard.h"

namespace AI_DOCK
{

namespace
{

using nlohmann::json;


/// Un fallo que la IA puede leer y corregir.
struct ORDER_ERROR
{
    wxString text;
    bool     busy = false;
};


std::string U( const wxString& aText )
{
    return std::string( aText.ToUTF8() );
}


wxString S( const json& aOrder, const char* aKey, const wxString& aDefault = wxEmptyString )
{
    auto it = aOrder.find( aKey );
    return it != aOrder.end() && it->is_string() ? wxString::FromUTF8( it->get<std::string>() ) : aDefault;
}


double N( const json& aOrder, const char* aKey, double aDefault = 0.0 )
{
    auto it = aOrder.find( aKey );
    return it != aOrder.end() && it->is_number() ? it->get<double>() : aDefault;
}


/// Una lista de la orden; vacía si no viene.
const json& List( const json& aOrder, const char* aKey )
{
    static const json none = json::array();
    auto              it = aOrder.find( aKey );
    return it != aOrder.end() && it->is_array() ? *it : none;
}


int Iu( double aMm )
{
    return pcbIUScale.mmToIU( aMm );
}


VECTOR2I Spot( const json& aPair )
{
    if( !aPair.is_array() || aPair.size() < 2 || !aPair[0].is_number() || !aPair[1].is_number() )
        throw ORDER_ERROR{ wxS( "Falta un punto en la orden." ) };

    return VECTOR2I( Iu( aPair[0].get<double>() ), Iu( aPair[1].get<double>() ) );
}


/// Los nombres de las clases de red que crea la IA: las demás son de la persona.
bool OwnClass( const wxString& aName )
{
    return aName.StartsWith( wxS( "Potencia " ) ) || aName.StartsWith( wxString::FromUTF8( "Alimentación " ) );
}


/// Lo que KiCad no pudo traer del esquema, en sus palabras.
class PROBLEM_LINES : public REPORTER
{
public:
    REPORTER& Report( const wxString& aText, SEVERITY aSeverity = RPT_SEVERITY_UNDEFINED ) override
    {
        if( aSeverity == RPT_SEVERITY_ERROR )
            lines.push_back( U( aText ) );

        return REPORTER::Report( aText, aSeverity );
    }

    json lines = json::array();
};


class PCB_HANDS
{
public:
    explicit PCB_HANDS( PCB_EDIT_FRAME* aFrame ) : m_frame( aFrame ), m_work( std::make_shared<WORK_AREA>() ),
            m_glide( std::make_unique<GLIDE>( aFrame->GetCanvas() ) )
    {
        // Lo que está haciendo la IA no se toca. Va el último: así decide antes que los demás.
        GuardWork( m_frame->GetCanvas(),
                   [frame = m_frame, work = m_work]( const wxPoint& aAt ) -> std::optional<wxRect>
                   {
                       const KIGFX::VIEW* view = frame->GetCanvas()->GetView();
                       const auto box = work->At( KiROUND( view->ToWorld( VECTOR2D( aAt.x, aAt.y ) ) ) );

                       if( !box || !frame->ToolStackIsEmpty() )
                           return std::nullopt;

                       const VECTOR2I a = KiROUND( view->ToScreen( VECTOR2D( box->GetOrigin() ) ) );
                       const VECTOR2I b = KiROUND( view->ToScreen( VECTOR2D( box->GetEnd() ) ) );

                       // La placa puede verse por detrás, con la izquierda a la derecha.
                       return wxRect( wxPoint( std::min( a.x, b.x ), std::min( a.y, b.y ) ),
                                      wxPoint( std::max( a.x, b.x ), std::max( a.y, b.y ) ) );
                   } );
    }

    /// Apunta dónde acaba de trabajar la IA: las piezas que movió y las pistas que puso.
    void Worked( const json& aOrder )
    {
        const std::string op = aOrder.value( "op", "" );

        if( op == "finish" )
            m_work->Done();
        else if( op == "rest" )
            m_work->Clear();

        if( op != "apply" )
            return;

        std::set<KIID> moved;

        for( const json& one : List( aOrder, "move" ) )
            moved.insert( KIID( S( one, "id" ) ) );

        for( const FOOTPRINT* footprint : board()->Footprints() )
        {
            if( moved.count( footprint->m_Uuid ) )
                m_work->Add( footprint->GetBoundingBox( false ) );
        }

        for( const json& one : List( aOrder, "tracks" ) )
        {
            BOX2I box( Spot( one.at( "a" ) ) );
            box.Merge( Spot( one.at( "b" ) ) );
            m_work->Add( box.Inflate( Iu( 0.5 ) ) );
        }
    }

    json Do( const json& aOrder )
    {
        const std::string op = aOrder.value( "op", "" );

        if( op == "state" )
            return state();

        if( op == "snapshot" )
            return snapshot( S( aOrder, "dir" ) );

        if( op == "rest" )
            return json::object();

        if( op == "empty" )
            return { { "empty", !m_frame->GetBoard() || m_frame->GetBoard()->Footprints().empty() } };

        if( op == "follow" )
        {
            m_follow = aOrder.value( "on", true );

            if( !m_follow )
                m_glide->Stop();

            return json::object();
        }

        if( op == "view3d" )
        {
            // Fuera de la orden: abrir el visor tarda y la IA ya terminó.
            m_frame->CallAfter( [frame = m_frame]() { frame->GetToolManager()->RunAction( ACTIONS::show3DViewer ); } );
            return json::object();
        }

        if( op == "finish" )
        {
            unlight();
            m_frame->GetCanvas()->Refresh();
            return json::object();
        }

        checkFree();

        if( op == "view" )
            return view( aOrder );

        if( op == "sync" )
            return sync( aOrder );

        if( op == "apply" )
            return apply( aOrder );

        if( op == "undo" )
            return undo( static_cast<int>( N( aOrder, "steps", 1 ) ) );

        throw ORDER_ERROR{ wxS( "Eso se hace en el editor de esquemas." ) };
    }

private:
    BOARD* board() const { return m_frame->GetBoard(); }

    KIGFX::VIEW* canvasView() const { return m_frame->GetCanvas()->GetView(); }

    /// Solo se espera si la persona tiene algo cogido o un diálogo abierto.
    void checkFree() const
    {
        for( wxWindow* window : wxTopLevelWindows )
        {
            wxDialog* dialog = dynamic_cast<wxDialog*>( window );

            if( dialog && dialog->IsModal() )
                throw ORDER_ERROR{ wxS( "Hay un diálogo de KiCad abierto." ), true };
        }

        const SELECTION& selection = m_frame->GetCurrentSelection();
        bool             held = false;

        for( const EDA_ITEM* item : selection )
            held |= ( item->GetEditFlags() & ( IS_NEW | IS_MOVING | IS_PASTED ) ) != 0;

        // Una herramienta elegida pero sin nada a medias se suelta sola, como con Esc.
        for( int i = 0; i < 3 && !m_frame->ToolStackIsEmpty() && !held; ++i )
            m_frame->GetToolManager()->RunAction( ACTIONS::cancelInteractive );

        if( held || !m_frame->ToolStackIsEmpty() )
            throw ORDER_ERROR{ wxS( "La persona está usando una herramienta del editor." ), true };
    }

    json state() const
    {
        std::shared_ptr<CONNECTIVITY_DATA> links = board()->GetConnectivity();
        int                                placed = 0;

        for( const PCB_TRACK* track : board()->Tracks() )
            placed += track->Type() != PCB_VIA_T;

        return { { "file", U( board()->GetFileName() ) },
                 { "parts", board()->Footprints().size() },
                 { "tracks", placed },
                 { "zones", board()->Zones().size() },
                 { "unconnected", links ? links->GetUnconnectedCount( false ) : 0 } };
    }

    /// Una copia de la placa tal como se ve, sin tocar el archivo de la persona.
    json snapshot( const wxString& aDir ) const
    {
        const wxFileName source( board()->GetFileName() );

        if( aDir.IsEmpty() || source.GetName().IsEmpty() )
            throw ORDER_ERROR{ wxS( "La placa todavía no tiene archivo." ) };

        wxFileName target( aDir, source.GetName(), FILEEXT::KiCadPcbFileExtension );
        wxFileName::Mkdir( target.GetPath(), wxS_DIR_DEFAULT, wxPATH_MKDIR_FULL );
        board()->SynchronizeNetsAndNetClasses( false );

        IO_RELEASER<PCB_IO> io( PCB_IO_MGR::FindPlugin( PCB_IO_MGR::KICAD_SEXP ) );
        io->SaveBoard( target.GetFullPath(), board() );
        return { { "path", U( target.GetFullPath() ) }, { "source", U( source.GetFullPath() ) },
                 { "design", design() } };
    }

    /// Las medidas y clases de ahora, con los nombres del .kicad_pro: en el disco siguen las de la última vez que se guardó.
    json design() const
    {
        const BOARD_DESIGN_SETTINGS&  set = board()->GetDesignSettings();
        std::shared_ptr<NET_SETTINGS> nets = set.m_NetSettings;
        json                          classes = json::array();
        json                          patterns = json::array();

        auto add = [&]( const std::shared_ptr<NETCLASS>& aClass )
        {
            classes.push_back( { { "name", U( aClass->GetName() ) },
                                 { "clearance", pcbIUScale.IUTomm( aClass->GetClearance() ) },
                                 { "track_width", pcbIUScale.IUTomm( aClass->GetTrackWidth() ) },
                                 { "via_diameter", pcbIUScale.IUTomm( aClass->GetViaDiameter() ) },
                                 { "via_drill", pcbIUScale.IUTomm( aClass->GetViaDrill() ) },
                                 { "priority", aClass->GetPriority() } } );
        };

        add( nets->GetDefaultNetclass() );

        for( const auto& [name, one] : nets->GetNetclasses() )
            add( one );

        for( const auto& [matcher, name] : nets->GetNetclassPatternAssignments() )
            patterns.push_back( { { "netclass", U( name ) }, { "pattern", U( matcher->GetPattern() ) } } );

        return { { "rules",
                   { { "min_clearance", pcbIUScale.IUTomm( set.m_MinClearance ) },
                     { "min_track_width", pcbIUScale.IUTomm( set.m_TrackMinWidth ) },
                     { "min_via_annular_width", pcbIUScale.IUTomm( set.m_ViasMinAnnularWidth ) },
                     { "min_via_diameter", pcbIUScale.IUTomm( set.m_ViasMinSize ) },
                     { "min_through_hole_diameter", pcbIUScale.IUTomm( set.m_MinThroughDrill ) },
                     { "min_hole_to_hole", pcbIUScale.IUTomm( set.m_HoleToHoleMin ) },
                     { "min_hole_clearance", pcbIUScale.IUTomm( set.m_HoleClearance ) },
                     { "min_copper_edge_clearance", pcbIUScale.IUTomm( set.m_CopperEdgeClearance ) },
                     { "min_resolved_spokes", set.m_MinResolvedSpokes } } },
                 { "classes", classes },
                 { "patterns", patterns } };
    }

    json view( const json& aOrder )
    {
        if( !m_follow )
            return { { "moved", false } };

        BOX2D want( VECTOR2D( Iu( N( aOrder, "x0" ) ), Iu( N( aOrder, "y0" ) ) ), VECTOR2D( 0, 0 ) );
        want.Merge( VECTOR2D( Iu( N( aOrder, "x1" ) ), Iu( N( aOrder, "y1" ) ) ) );
        want.Inflate( std::max( want.GetWidth(), want.GetHeight() ) * 0.12 );
        m_glide->To( want );
        return { { "moved", true } };
    }

    // ---- del esquema a la placa ----

    /// Pide la lista de piezas y conexiones al editor de esquemas, abriéndolo si hace falta.
    void fetch( NETLIST& aNetlist ) const
    {
        const wxFileName schematic( m_frame->Prj().GetProjectPath(), m_frame->Prj().GetProjectName(),
                                    FILEEXT::KiCadSchematicFileExtension );

        if( !schematic.FileExists() )
            throw ORDER_ERROR{ wxS( "Este proyecto no tiene esquema: sin él no hay piezas que colocar." ) };

        KIWAY_PLAYER* editor = m_frame->Kiway().Player( FRAME_SCH, false );

        if( ( !editor || !editor->IsShown() ) && m_frame->TestStandalone() <= 0 )
            throw ORDER_ERROR{ wxS( "No pude abrir el esquema del proyecto." ) };

        std::string payload;        // sin texto, KiCad no enseña ningún diálogo
        m_frame->Kiway().ExpressMail( FRAME_SCH, MAIL_SCH_GET_NETLIST, payload, m_frame );

        if( payload.empty() )
            throw ORDER_ERROR{ wxS( "El editor de esquemas no contestó con las conexiones." ) };

        auto                 lines = new STRING_LINE_READER( payload, wxS( "esquema" ) );
        KICAD_NETLIST_READER reader( lines, &aNetlist );
        reader.LoadNetlist();
    }

    json sync( const json& aOrder )
    {
        NETLIST netlist;
        fetch( netlist );

        const json& given = aOrder.contains( "footprints" ) ? aOrder["footprints"] : List( aOrder, "footprints" );
        json        missing = json::array();

        // «only»: las piezas cuya huella cambia. Las demás conservan la que tienen en la placa.
        const json         only = aOrder.value( "only", json() );
        std::set<wxString> chosen;

        for( const json& ref : List( aOrder, "only" ) )
            chosen.insert( wxString::FromUTF8( ref.get<std::string>() ) );

        const std::map<wxString, FOOTPRINT*> placed = byReference();

        for( unsigned i = 0; i < netlist.GetCount(); ++i )
        {
            COMPONENT* part = netlist.GetComponent( i );
            auto       here = placed.find( part->GetReference() );

            if( here != placed.end()
                && ( part->GetFPID().empty() || ( only.is_array() && !chosen.count( part->GetReference() ) ) ) )
            {
                part->SetFPID( here->second->GetFPID() );
            }
        }

        for( unsigned i = 0; i < netlist.GetCount(); ++i )
        {
            COMPONENT*        part = netlist.GetComponent( i );
            const std::string ref = U( part->GetReference() );

            if( !part->GetFPID().empty() )
                continue;

            if( given.is_object() && given.contains( ref ) && given[ref].is_string() )
            {
                LIB_ID id;

                if( id.Parse( given[ref].get<std::string>() ) < 0 )
                    part->SetFPID( id );
            }

            if( part->GetFPID().empty() )
            {
                missing.push_back( { { "ref", ref },
                                     { "lib", U( part->GetLibrary() + wxS( ":" ) + part->GetName() ) },
                                     { "value", U( part->GetValue() ) },
                                     { "pins", part->GetNetCount() } } );
            }
        }

        json out = { { "parts", netlist.GetCount() }, { "missing", missing } };

        if( aOrder.value( "dry", false ) )
            return out;

        unlight();
        m_frame->GetToolManager()->DeactivateTool();
        m_frame->GetToolManager()->RunAction( ACTIONS::selectionClear );

        link( netlist, placed );

        const int             before = m_frame->GetUndoCommandCount();
        PROBLEM_LINES         messages;
        BOARD_NETLIST_UPDATER updater( m_frame, board() );
        updater.SetReporter( &messages );
        updater.SetIsDryRun( false );
        updater.SetLookupByTimestamp( true );
        updater.SetDeleteUnusedFootprints( false );     // borraría también lo que solo está en la placa
        updater.SetReplaceFootprints( true );            // la huella manda el esquema: es la de la pieza comprada
        updater.SetUpdateFields( true );
        updater.SetRemoveExtraFields( false );
        netlist.SetFindByTimeStamp( true );
        netlist.SetReplaceFootprints( true );

        std::map<PCB_TRACK*, wxString> nets;

        for( PCB_TRACK* track : board()->Tracks() )
            nets[track] = track->GetNetname();

        updater.UpdateNetlist( netlist );

        bool drag = false;
        m_frame->OnNetlistChanged( updater, &drag );
        keepNets( nets );
        m_frame->GetToolManager()->RunAction( ACTIONS::selectionClear ); // KiCad las deja cogidas

        // Recién traídas no cuentan en las conexiones hasta que alguien las suelta con el ratón. Aquí no hay ratón.
        for( FOOTPRINT* footprint : board()->Footprints() )
            footprint->SetAttributes( footprint->GetAttributes() & ~FP_JUST_ADDED );

        board()->BuildConnectivity();

        json added = json::array();

        for( const FOOTPRINT* part : updater.GetAddedFootprints() )
            added.push_back( U( part->GetReference() ) );

        // Al cambiar unas piezas no se traen las que falten: se dicen, y las coloca quien las quiera.
        if( only.is_array() && !added.empty() )
        {
            BOARD_COMMIT commit( m_frame->GetToolManager() );

            for( FOOTPRINT* part : updater.GetAddedFootprints() )
                commit.Remove( part );

            commit.Push( UNDO_OWNER::PREFIX + wxS( "dejar fuera las piezas que no se pidieron" ) );
        }

        out["removed"] = dropGone( netlist );
        out["added"] = added;
        out["notes"] = messages.lines;
        out["steps"] = sign( before, wxS( "traer piezas del esquema" ) );
        return out;
    }

    /// KiCad da a cada pista la red del pad que toca. Si la huella nueva trae sus patillas en otro sitio, le cambia la red
    /// a pistas que estaban bien. Solo es de verdad si la red de antes ya no la lleva ninguna patilla: le cambiaron el nombre.
    void keepNets( const std::map<PCB_TRACK*, wxString>& aBefore )
    {
        std::set<wxString> alive;

        for( const FOOTPRINT* footprint : board()->Footprints() )
        {
            for( const PAD* pad : footprint->Pads() )
                alive.insert( pad->GetNetname() );
        }

        for( PCB_TRACK* track : board()->Tracks() )
        {
            auto had = aBefore.find( track );

            if( had == aBefore.end() || had->second.IsEmpty() || had->second == track->GetNetname() || !alive.count( had->second ) )
                continue;

            if( NETINFO_ITEM* own = board()->FindNet( had->second ) )
                track->SetNet( own );
        }
    }

    /// Las piezas de la placa por su referencia; las repetidas no cuentan, porque no se sabe cuál es.
    std::map<wxString, FOOTPRINT*> byReference() const
    {
        std::map<wxString, FOOTPRINT*> out;
        std::set<wxString>             twice;

        for( FOOTPRINT* footprint : board()->Footprints() )
        {
            if( !out.emplace( footprint->GetReference(), footprint ).second )
                twice.insert( footprint->GetReference() );
        }

        for( const wxString& ref : twice )
            out.erase( ref );

        return out;
    }

    /// Una placa que no se hizo desde este esquema (importada, o hecha con un guion) no sabe qué símbolo es cada pieza:
    /// KiCad las traería todas otra vez. Se enlazan por su referencia, sin tocar las que ya tienen su símbolo.
    void link( NETLIST& aNetlist, const std::map<wxString, FOOTPRINT*>& aPlaced )
    {
        std::map<wxString, KIID_PATH> loose;
        std::set<wxString>            alive;
        std::set<wxString>            linked;

        for( const FOOTPRINT* footprint : board()->Footprints() )
            linked.insert( footprint->GetPath().AsString() );

        for( unsigned i = 0; i < aNetlist.GetCount(); ++i )
        {
            const COMPONENT* part = aNetlist.GetComponent( i );
            bool             known = false;
            KIID_PATH        first;

            for( const KIID& id : part->GetKIIDs() )
            {
                KIID_PATH path = part->GetPath();
                path.push_back( id );
                alive.insert( path.AsString() );
                known = known || linked.count( path.AsString() );

                if( first.empty() )
                    first = path;
            }

            if( !known && !first.empty() )
                loose[part->GetReference()] = first;
        }

        for( const auto& [ref, path] : loose )
        {
            auto here = aPlaced.find( ref );

            if( here != aPlaced.end() && !( here->second->GetAttributes() & FP_BOARD_ONLY )
                && !alive.count( here->second->GetPath().AsString() ) )
            {
                here->second->SetPath( path );
            }
        }
    }

    /// Quita las piezas que vinieron del esquema y ya no están en él. Las que la persona puso solo en
    /// la placa (taladros, logotipos) y las bloqueadas se quedan.
    json dropGone( NETLIST& aNetlist )
    {
        std::set<wxString> alive;
        json               gone = json::array();

        for( unsigned i = 0; i < aNetlist.GetCount(); ++i )
        {
            const COMPONENT* part = aNetlist.GetComponent( i );

            for( const KIID& id : part->GetKIIDs() )
            {
                KIID_PATH path = part->GetPath();
                path.push_back( id );
                alive.insert( path.AsString() );
            }
        }

        BOARD_COMMIT commit( m_frame->GetToolManager() );

        for( FOOTPRINT* footprint : board()->Footprints() )
        {
            if( footprint->GetPath().empty() || footprint->IsLocked()
                || ( footprint->GetAttributes() & FP_BOARD_ONLY ) || alive.count( footprint->GetPath().AsString() ) )
            {
                continue;
            }

            gone.push_back( U( footprint->GetReference() ) );
            commit.Remove( footprint );
        }

        if( !commit.Empty() )
            commit.Push( UNDO_OWNER::PREFIX + wxS( "quitar piezas que ya no están en el esquema" ) );

        return gone;
    }

    /// Lo que KiCad confirmó por su cuenta también es de la IA: se le pone su nombre.
    int sign( int aBefore, const wxString& aWhat )
    {
        std::vector<PICKED_ITEMS_LIST*> mine;

        while( m_frame->GetUndoCommandCount() > aBefore )
            mine.push_back( m_frame->PopCommandFromUndoList() );

        for( auto it = mine.rbegin(); it != mine.rend(); ++it )
        {
            ( *it )->SetDescription( UNDO_OWNER::PREFIX + aWhat );
            m_frame->PushCommandToUndoList( *it );
        }

        return static_cast<int>( mine.size() );
    }

    // ---- hacer la placa ----

    PCB_LAYER_ID layer( const wxString& aName ) const
    {
        // La placa enseña «F.Silkscreen»; en el archivo, y en las órdenes, es «F.SilkS».
        for( PCB_LAYER_ID id : LSET::AllLayersMask() )
        {
            if( LSET::Name( id ) == aName && board()->IsLayerEnabled( id ) )
                return id;
        }

        throw ORDER_ERROR{ wxString::Format( wxS( "La placa no tiene la capa %s." ), aName ) };
    }

    NETINFO_ITEM* net( const wxString& aName ) const
    {
        NETINFO_ITEM* found = board()->FindNet( aName );

        if( !found )
            throw ORDER_ERROR{ wxString::Format( wxS( "La placa no tiene la red %s." ), aName ) };

        return found;
    }

    FOOTPRINT* part( const json& aOne ) const
    {
        const KIID id( S( aOne, "id" ) );

        for( FOOTPRINT* footprint : board()->Footprints() )
        {
            if( footprint->m_Uuid == id )
                return footprint;
        }

        throw ORDER_ERROR{ wxS( "Una pieza ya no está en la placa: mírala otra vez antes de seguir." ) };
    }

    json apply( const json& aOrder )
    {
        unlight();

        // Lo elegido puede ser lo que se va a borrar o a mover.
        m_frame->GetToolManager()->RunAction( ACTIONS::selectionClear );

        const int    before = m_frame->GetUndoCommandCount();
        BOARD_COMMIT commit( m_frame->GetToolManager() );

        bool         ruled = false;

        try
        {
            clear( commit, aOrder );
            ruled = rules( aOrder );
            edges( commit, aOrder );
            move( commit, aOrder );
            copper( commit, aOrder );
            zones( commit, aOrder );
            letters( commit, aOrder );
        }
        catch( ... )
        {
            // O entra toda la orden, o nada.
            commit.Revert();
            resync();
            throw;
        }

        if( !commit.Empty() )
            commit.Push( UNDO_OWNER::PREFIX + S( aOrder, "what", wxS( "placa" ) ) );

        if( ruled )
            resync();

        const bool filled = !aOrder.value( "fill", false ) || fill();

        m_frame->GetCanvas()->Refresh();
        return { { "steps", m_frame->GetUndoCommandCount() - before }, { "filled", filled } };
    }

    void clear( BOARD_COMMIT& aCommit, const json& aOrder )
    {
        std::vector<BOARD_ITEM*> gone;

        for( const json& what : List( aOrder, "clear" ) )
        {
            if( what == "copper" )
            {
                for( PCB_TRACK* track : board()->Tracks() )
                {
                    if( !track->IsLocked() )
                        gone.push_back( track );
                }
            }
            else if( what == "zones" )
            {
                for( ZONE* zone : board()->Zones() )
                {
                    if( !zone->GetIsRuleArea() && !zone->IsLocked() )
                        gone.push_back( zone );
                }
            }
            else if( what == "edge" )
            {
                for( BOARD_ITEM* item : board()->Drawings() )
                {
                    if( item->IsOnLayer( Edge_Cuts ) && !item->IsLocked() )
                        gone.push_back( item );
                }
            }
        }

        std::set<KIID> ids;

        for( const json& one : List( aOrder, "drop" ) )
        {
            if( one.is_string() )
                ids.insert( KIID( wxString::FromUTF8( one.get<std::string>() ) ) );
        }

        if( !ids.empty() )
        {
            for( BOARD_ITEM* item : board()->Drawings() )
            {
                if( ids.count( item->m_Uuid ) && !item->IsLocked() )
                    gone.push_back( item );
            }

            for( PCB_TRACK* track : board()->Tracks() )
            {
                if( ids.count( track->m_Uuid ) && !track->IsLocked() )
                    gone.push_back( track );
            }

            for( ZONE* zone : board()->Zones() )
            {
                if( ids.count( zone->m_Uuid ) && !zone->IsLocked() )
                    gone.push_back( zone );
            }
        }

        std::set<BOARD_ITEM*> done;

        for( BOARD_ITEM* item : gone )
        {
            if( done.insert( item ).second )
                aCommit.Remove( item );
        }
    }

    /// Medidas mínimas, clases de red y capas. No son del historial: no se dibujan.
    bool rules( const json& aOrder )
    {
        BOARD_DESIGN_SETTINGS& settings = board()->GetDesignSettings();
        bool                   changed = false;

        if( auto it = aOrder.find( "rules" ); it != aOrder.end() && it->is_object() )
        {
            // Una medida más estricta que puso la persona se queda.
            auto lower = [&]( int& aValue, const char* aKey )
            {
                if( it->contains( aKey ) )
                    aValue = std::min( aValue, Iu( N( *it, aKey ) ) );
            };

            lower( settings.m_MinThroughDrill, "min_drill" );
            lower( settings.m_ViasMinSize, "min_via" );
            lower( settings.m_HoleClearance, "hole_clearance" );
            lower( settings.m_HoleToHoleMin, "hole_to_hole" );

            if( it->contains( "min_spokes" ) )
            {
                settings.m_MinResolvedSpokes = std::min( settings.m_MinResolvedSpokes,
                                                         static_cast<int>( N( *it, "min_spokes" ) ) );
            }

            changed = true;
        }

        for( const json& name : List( aOrder, "signal" ) )
        {
            if( name.is_string() )
                board()->SetLayerType( layer( wxString::FromUTF8( name.get<std::string>() ) ), LT_SIGNAL );
        }

        if( !aOrder.contains( "classes" ) )
            return changed;

        std::shared_ptr<NET_SETTINGS> nets = settings.m_NetSettings;
        auto                          classes = nets->GetNetclasses();
        std::vector<std::pair<wxString, wxString>> patterns;

        for( auto it = classes.begin(); it != classes.end(); )
            it = OwnClass( it->first ) ? classes.erase( it ) : std::next( it );

        for( const auto& [matcher, name] : nets->GetNetclassPatternAssignments() )
        {
            if( !OwnClass( name ) )
                patterns.emplace_back( matcher->GetPattern(), name );
        }

        std::shared_ptr<NETCLASS> base = nets->GetDefaultNetclass();
        int                       priority = 0;

        for( const auto& [name, theirs] : classes )         // las clases de la persona mandan
            priority = std::max( priority, theirs->GetPriority() + 1 );

        for( const json& one : List( aOrder, "classes" ) )
        {
            const wxString            name = S( one, "name" );
            std::shared_ptr<NETCLASS> made = std::make_shared<NETCLASS>( name );
            made->SetClearance( base->GetClearance() );
            made->SetTrackWidth( Iu( N( one, "width", 0.25 ) ) );
            made->SetViaDiameter( Iu( N( one, "via", 0.6 ) ) );
            made->SetViaDrill( Iu( N( one, "drill", 0.3 ) ) );
            made->SetuViaDiameter( base->GetuViaDiameter() );
            made->SetuViaDrill( base->GetuViaDrill() );
            made->SetDiffPairWidth( base->GetDiffPairWidth() );
            made->SetDiffPairGap( base->GetDiffPairGap() );
            made->SetPriority( priority++ );
            classes[name] = made;

            for( const json& pattern : List( one, "nets" ) )
                patterns.emplace_back( wxString::FromUTF8( pattern.get<std::string>() ), name );
        }

        nets->SetNetclasses( classes );
        nets->ClearNetclassPatternAssignments();

        for( const auto& [pattern, name] : patterns )
            nets->SetNetclassPatternAssignment( pattern, name );

        nets->ClearAllCaches();
        return true;
    }

    /// Las redes, sus clases y el comprobador, con las medidas de ahora.
    void resync()
    {
        board()->SynchronizeNetsAndNetClasses( false );

        try
        {
            m_frame->GetToolManager()->GetTool<DRC_TOOL>()->GetDRCEngine()->InitEngine(
                    m_frame->GetDesignRulesPath() );
        }
        catch( const IO_ERROR& )
        {
            // Las reglas propias de la persona tienen un error: KiCad ya se lo dice.
        }

        m_frame->OnModify();
    }

    /// El contorno («edge») y los trazos sueltos de serigrafía («silk»): los cuadros de etapa y los puntos del pin 1.
    void edges( BOARD_COMMIT& aCommit, const json& aOrder )
    {
        for( const char* kind : { "edge", "silk" } )
        {
            const bool silk = std::string( kind ) == "silk";

            for( const json& one : List( aOrder, kind ) )
            {
                const bool arc = one.contains( "mid" );
                PCB_SHAPE* shape = new PCB_SHAPE( board(), arc ? SHAPE_T::ARC : SHAPE_T::SEGMENT );
                shape->SetLayer( silk ? layer( S( one, "layer", wxS( "F.SilkS" ) ) ) : Edge_Cuts );
                shape->SetWidth( Iu( silk ? N( one, "width", 0.15 ) : 0.1 ) );

                if( arc )
                {
                    shape->SetArcGeometry( Spot( one["a"] ), Spot( one["mid"] ), Spot( one["b"] ) );
                }
                else
                {
                    shape->SetStart( Spot( one["a"] ) );
                    shape->SetEnd( Spot( one["b"] ) );
                }

                aCommit.Add( shape );
            }
        }
    }

    void move( BOARD_COMMIT& aCommit, const json& aOrder )
    {
        // En una placa de una cara, las piezas de superficie van en el lado del cobre.
        for( const json& one : List( aOrder, "flip" ) )
        {
            FOOTPRINT* footprint = part( one );

            if( footprint->IsLocked() )
                continue;

            aCommit.Modify( footprint );
            footprint->Flip( footprint->GetPosition(), FLIP_DIRECTION::LEFT_RIGHT );
        }

        for( const json& one : List( aOrder, "move" ) )
        {
            FOOTPRINT* footprint = part( one );

            if( footprint->IsLocked() )
                continue;

            aCommit.Modify( footprint );
            footprint->SetPosition( VECTOR2I( Iu( N( one, "x" ) ), Iu( N( one, "y" ) ) ) );
            footprint->SetOrientationDegrees( N( one, "rot" ) );
            hush( footprint );
            light( footprint );
        }
    }

    void copper( BOARD_COMMIT& aCommit, const json& aOrder )
    {
        for( const json& one : List( aOrder, "tracks" ) )
        {
            PCB_TRACK* track = nullptr;

            if( one.contains( "mid" ) )
            {
                PCB_ARC* arc = new PCB_ARC( board() );
                arc->SetMid( Spot( one["mid"] ) );
                track = arc;
            }
            else
            {
                track = new PCB_TRACK( board() );
            }

            track->SetStart( Spot( one["a"] ) );
            track->SetEnd( Spot( one["b"] ) );
            track->SetWidth( Iu( N( one, "width", 0.25 ) ) );
            track->SetLayer( layer( S( one, "layer" ) ) );
            track->SetNet( net( S( one, "net" ) ) );
            aCommit.Add( track );
            light( track );
        }

        for( const json& one : List( aOrder, "vias" ) )
        {
            PCB_VIA* via = new PCB_VIA( board() );
            via->SetPosition( VECTOR2I( Iu( N( one, "x" ) ), Iu( N( one, "y" ) ) ) );
            via->SetWidth( PADSTACK::ALL_LAYERS, Iu( N( one, "size", 0.6 ) ) );
            via->SetDrill( Iu( N( one, "drill", 0.3 ) ) );
            via->SetNet( net( S( one, "net" ) ) );
            aCommit.Add( via );
        }

        for( const json& one : List( aOrder, "solid" ) )
        {
            FOOTPRINT* footprint = part( one );
            aCommit.Modify( footprint );

            for( PAD* pad : footprint->Pads() )
            {
                if( pad->GetNumber() == S( one, "pad" ) )
                    pad->SetLocalZoneConnection( ZONE_CONNECTION::FULL );
            }
        }
    }

    /// Un vertido que sigue a su red: sus pistas y sus pads, engordados hasta el cobre que pide la corriente.
    void follow( SHAPE_POLY_SET& aShape, const NETINFO_ITEM* aNet, PCB_LAYER_ID aLayer, int aWidth ) const
    {
        const int error = Iu( 0.02 ), round = Iu( 1.0 );

        for( const PCB_TRACK* track : board()->Tracks() )
        {
            if( track->GetNetCode() != aNet->GetNetCode() || !track->IsOnLayer( aLayer ) )
                continue;

            const int grow = track->Type() == PCB_VIA_T ? Iu( 0.5 ) : std::max( 0, ( aWidth - track->GetWidth() ) / 2 );
            track->TransformShapeToPolygon( aShape, aLayer, grow, error, ERROR_OUTSIDE );
        }

        for( const FOOTPRINT* footprint : board()->Footprints() )
        {
            for( const PAD* pad : footprint->Pads() )
            {
                if( pad->GetNetCode() == aNet->GetNetCode() && pad->IsOnLayer( aLayer ) )
                    pad->TransformShapeToPolygon( aShape, aLayer, Iu( 0.5 ), error, ERROR_OUTSIDE );
            }
        }

        aShape.Simplify();
        aShape.Inflate( round, CORNER_STRATEGY::ROUND_ALL_CORNERS, error );     // los rincones, redondeados
        aShape.Deflate( round, CORNER_STRATEGY::ROUND_ALL_CORNERS, error );
    }

    void zones( BOARD_COMMIT& aCommit, const json& aOrder )
    {
        for( const json& one : List( aOrder, "zones" ) )
        {
            NETINFO_ITEM*  owner = net( S( one, "net" ) );
            const unsigned rank = static_cast<unsigned>( N( one, "priority" ) );

            for( const json& name : List( one, "layers" ) )
            {
                const PCB_LAYER_ID id = layer( wxString::FromUTF8( name.get<std::string>() ) );
                SHAPE_POLY_SET     shape;

                if( one.contains( "poly" ) )
                {
                    shape.NewOutline();

                    for( const json& point : one["poly"] )
                        shape.Append( Spot( point ) );
                }
                else
                {
                    // Al repetir, el vertido nuevo sustituye al anterior.
                    for( ZONE* old : board()->Zones() )
                    {
                        if( old->GetNetCode() == owner->GetNetCode() && old->GetFirstLayer() == id
                            && old->GetAssignedPriority() == rank && !old->IsLocked() && !old->GetIsRuleArea() )
                        {
                            aCommit.Remove( old );
                        }
                    }

                    follow( shape, owner, id, Iu( N( one, "width", 2.0 ) ) );
                }

                // Cada isla va en su vertido: una zona de KiCad es un solo contorno.
                for( int i = 0; i < shape.OutlineCount(); ++i )
                {
                    ZONE*          zone = new ZONE( board() );
                    SHAPE_POLY_SET island;
                    island.AddOutline( shape.Outline( i ) );

                    for( int h = 0; h < shape.HoleCount( i ); ++h )
                        island.AddHole( shape.Hole( i, h ) );

                    zone->SetLayer( id );
                    zone->SetNet( owner );
                    *zone->Outline() = island;
                    zone->SetAssignedPriority( rank );
                    zone->SetLocalClearance( Iu( N( one, "clearance", 0.25 ) ) );
                    zone->SetMinThickness( Iu( 0.25 ) );
                    zone->SetPadConnection( one.value( "solid", false ) ? ZONE_CONNECTION::FULL
                                                                        : ZONE_CONNECTION::THERMAL );
                    zone->SetThermalReliefGap( Iu( 0.25 ) );
                    zone->SetThermalReliefSpokeWidth( Iu( 0.35 ) );
                    zone->SetIslandRemovalMode( ISLAND_REMOVAL_MODE::ALWAYS );
                    zone->SetBorderDisplayStyle( ZONE_BORDER_DISPLAY_STYLE::DIAGONAL_EDGE, Iu( 0.5 ), true );
                    aCommit.Add( zone );
                }
            }
        }
    }

    static void write( EDA_TEXT& aText, const json& aOne )
    {
        const int size = Iu( N( aOne, "size", 0.8 ) );
        aText.SetTextSize( VECTOR2I( size, size ) );
        aText.SetTextThickness( Iu( N( aOne, "width", 0.12 ) ) );
        aText.SetTextAngle( EDA_ANGLE( N( aOne, "rot" ), DEGREES_T ) );
        aText.SetHorizJustify( GR_TEXT_H_ALIGN_CENTER );
        aText.SetVertJustify( GR_TEXT_V_ALIGN_CENTER );
    }

    /// El valor no se fabrica y, con las piezas juntas, tapa todo lo demás. Sigue en sus propiedades.
    static void hush( FOOTPRINT* aFootprint )
    {
        if( aFootprint->Value().GetLayer() == F_Fab || aFootprint->Value().GetLayer() == B_Fab )
            aFootprint->Value().SetVisible( false );
    }

    void letters( BOARD_COMMIT& aCommit, const json& aOrder )
    {
        for( const json& one : List( aOrder, "refs" ) )
        {
            FOOTPRINT* footprint = part( one );
            aCommit.Modify( footprint );
            PCB_FIELD& ref = footprint->Reference();
            ref.SetVisible( true );
            ref.SetKeepUpright( true );
            write( ref, one );
            ref.SetPosition( VECTOR2I( Iu( N( one, "x" ) ), Iu( N( one, "y" ) ) ) );
            hush( footprint );
        }

        // Al repetir, el nombre nuevo de cada patilla sustituye al que había al lado.
        std::set<PCB_TEXT*> old;

        for( const json& one : List( aOrder, "texts" ) )
        {
            const VECTOR2I at( Iu( N( one, "x" ) ), Iu( N( one, "y" ) ) );

            for( BOARD_ITEM* item : board()->Drawings() )
            {
                PCB_TEXT* text = item->Type() == PCB_TEXT_T ? static_cast<PCB_TEXT*>( item ) : nullptr;

                if( text && !text->IsLocked() && text->GetText() == S( one, "text" ) && text->IsOnLayer( F_SilkS )
                    && ( text->GetPosition() - at ).EuclideanNorm() < Iu( 5.0 ) )
                {
                    old.insert( text );
                }
            }
        }

        for( PCB_TEXT* text : old )
            aCommit.Remove( text );

        for( const json& one : List( aOrder, "texts" ) )
        {
            PCB_TEXT* text = new PCB_TEXT( board() );
            text->SetText( S( one, "text" ) );
            text->SetLayer( layer( S( one, "layer", wxS( "F.SilkS" ) ) ) );
            write( *text, one );
            text->SetPosition( VECTOR2I( Iu( N( one, "x" ) ), Iu( N( one, "y" ) ) ) );
            aCommit.Add( text );
        }
    }

    bool fill()
    {
        BOARD_COMMIT       commit( m_frame->GetToolManager() );
        ZONE_FILLER        filler( board(), &commit );
        std::vector<ZONE*> all( board()->Zones().begin(), board()->Zones().end() );

        board()->IncrementTimeStamp();
        board()->BuildConnectivity();   // sin ella no sabe qué trozo de cobre queda suelto

        const bool done = filler.Fill( all );

        if( done )
        {
            commit.Push( UNDO_OWNER::PREFIX + wxS( "rellenar el cobre" ), SKIP_CONNECTIVITY | ZONE_FILL_OP );
            m_frame->m_ZoneFillsDirty = false;
        }
        else
        {
            commit.Revert();
        }

        board()->BuildConnectivity();
        m_frame->GetToolManager()->PostEvent( EVENTS::ConnectivityChangedEvent );
        canvasView()->UpdateAllItemsConditionally( KIGFX::REPAINT,
                []( KIGFX::VIEW_ITEM* aItem ) { return dynamic_cast<ZONE*>( aItem ) != nullptr; } );
        return done;
    }

    json undo( int aSteps )
    {
        unlight();
        m_frame->GetToolManager()->RunAction( ACTIONS::selectionClear );
        int done = 0;

        for( ; done < aSteps; ++done )
        {
            // Solo lo que hizo la IA: con este número, RestoreCopyFromUndoList deja en paz lo de la persona.
            wxCommandEvent event;
            event.SetInt( UNDO_OWNER::ASSISTANT );
            m_frame->RestoreCopyFromUndoList( event );

            if( event.GetInt() == UNDO_OWNER::ASSISTANT )
                break;
        }

        board()->BuildConnectivity();
        m_frame->GetCanvas()->Refresh();
        return { { "undone", done } };
    }

    // ---- lo que acaba de tocar, iluminado ----

    void light( BOARD_ITEM* aItem )
    {
        aItem->SetBrightened();
        m_lit.push_back( aItem->m_Uuid );
    }

    void unlight()
    {
        std::set<KIID> lit( m_lit.begin(), m_lit.end() );
        m_lit.clear();

        if( lit.empty() )
            return;

        auto off = [&]( BOARD_ITEM* aItem )
        {
            if( lit.count( aItem->m_Uuid ) )
            {
                aItem->ClearBrightened();
                canvasView()->Update( aItem, KIGFX::REPAINT );
            }
        };

        for( FOOTPRINT* footprint : board()->Footprints() )
            off( footprint );

        for( PCB_TRACK* track : board()->Tracks() )
            off( track );
    }

    PCB_EDIT_FRAME*             m_frame;
    std::shared_ptr<WORK_AREA>  m_work;   ///< lo que está tocando la IA
    std::unique_ptr<GLIDE>      m_glide;
    bool                        m_follow = true; ///< la vista va detrás de la IA
    std::vector<KIID>           m_lit;
};


DRAWER MakePcbDrawer( EDA_BASE_FRAME* aFrame )
{
    PCB_EDIT_FRAME* frame = dynamic_cast<PCB_EDIT_FRAME*>( aFrame );

    if( !frame )
        return nullptr;

    auto hands = std::make_shared<PCB_HANDS>( frame );

    return [hands]( const json& aOrder ) -> json
    {
        try
        {
            json out = hands->Do( aOrder );
            hands->Worked( aOrder );
            out["ok"] = true;
            return out;
        }
        catch( const ORDER_ERROR& err )
        {
            return { { "ok", false }, { "error", U( err.text ) }, { "busy", err.busy } };
        }
        catch( const IO_ERROR& err )
        {
            return { { "ok", false }, { "error", U( err.What() ) } };
        }
        catch( const std::exception& err )
        {
            return { { "ok", false }, { "error", err.what() } };
        }
    };
}


const bool g_registered = RegisterDrawer( wxS( "pcbnew" ), &MakePcbDrawer );

} // namespace

} // namespace AI_DOCK
