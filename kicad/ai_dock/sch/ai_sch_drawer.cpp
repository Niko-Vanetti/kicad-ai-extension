/*
 * KiCad AI - paneles nativos de IA para KiCad
 * Copyright (C) 2026 Niko Vanetti y colaboradores
 * SPDX-License-Identifier: GPL-3.0-or-later
 */

/**
 * @file ai_sch_drawer.cpp
 * La IA dibuja en el esquema abierto: pone piezas, cables y etiquetas, los mueve
 * y los borra. Se compila dentro del editor de esquemas y se registra al cargarse.
 *
 * Cada orden es un SCH_COMMIT, igual que en las herramientas de KiCad: se ve al
 * momento, recalcula las redes y es un paso propio del historial (ver undo_owner.h). No guarda el archivo.
 */

#include <ai_canvas_ops.h>

#include <algorithm>
#include <cmath>
#include <memory>
#include <optional>
#include <set>
#include <vector>

#include <base_units.h>
#include <drawing_sheet/ds_proxy_undo_item.h>
#include <io/io_mgr.h>
#include <lib_id.h>
#include <lib_symbol.h>
#include <libraries/library_manager.h>
#include <pgm_base.h>
#include <remote_symbol_import_utils.h>
#include <sch_commit.h>
#include <sch_connection.h>
#include <sch_draw_panel.h>
#include <sch_edit_frame.h>
#include <sch_io/sch_io.h>
#include <sch_io/sch_io_mgr.h>
#include <sch_junction.h>
#include <sch_label.h>
#include <sch_line.h>
#include <sch_no_connect.h>
#include <sch_pin.h>
#include <sch_screen.h>
#include <sch_shape.h>
#include <sch_sheet.h>
#include <sch_sheet_path.h>
#include <sch_sheet_pin.h>
#include <sch_symbol.h>
#include <sch_text.h>
#include <schematic.h>
#include <tool/actions.h>
#include <tool/tool_manager.h>
#include <tools/sch_actions.h>
#include <tools/sch_line_wire_bus_tool.h>
#include <trigo.h>
#include <view/view.h>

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
    return it != aOrder.end() && it->is_string() ? wxString::FromUTF8( it->get<std::string>() )
                                                 : aDefault;
}


double N( const json& aOrder, const char* aKey, double aDefault = 0.0 )
{
    auto it = aOrder.find( aKey );
    return it != aOrder.end() && it->is_number() ? it->get<double>() : aDefault;
}


bool Has( const json& aOrder, const char* aKey )
{
    return aOrder.contains( aKey ) && !aOrder[aKey].is_null();
}


double Mm( int aIu )
{
    return std::round( schIUScale.IUTomm( aIu ) * 10000.0 ) / 10000.0;
}


VECTOR2I Iu( double aX, double aY )
{
    return VECTOR2I( schIUScale.mmToIU( aX ), schIUScale.mmToIU( aY ) );
}


json Point( const VECTOR2I& aPos )
{
    return json::array( { Mm( aPos.x ), Mm( aPos.y ) } );
}


json Box( BOX2I aBox )
{
    aBox.Normalize();
    return json::array( { Mm( aBox.GetLeft() ), Mm( aBox.GetTop() ), Mm( aBox.GetRight() ),
                          Mm( aBox.GetBottom() ) } );
}


const char* TypeName( LABEL_FLAG_SHAPE aShape )
{
    return aShape == LABEL_FLAG_SHAPE::L_INPUT    ? "input"
           : aShape == LABEL_FLAG_SHAPE::L_OUTPUT ? "output"
           : aShape == LABEL_FLAG_SHAPE::L_BIDI   ? "bidirectional"
                                                  : "passive";
}


LABEL_FLAG_SHAPE TypeOf( const wxString& aName )
{
    return aName == wxS( "input" )           ? LABEL_FLAG_SHAPE::L_INPUT
           : aName == wxS( "output" )        ? LABEL_FLAG_SHAPE::L_OUTPUT
           : aName == wxS( "bidirectional" ) ? LABEL_FLAG_SHAPE::L_BIDI
                                             : LABEL_FLAG_SHAPE::L_UNSPECIFIED;
}


class SCH_HANDS
{
public:
    explicit SCH_HANDS( SCH_EDIT_FRAME* aFrame ) :
            m_frame( aFrame ),
            m_person( std::make_shared<PERSON>() ),
            m_work( std::make_shared<WORK>() ),
            m_glide( std::make_unique<GLIDE>( aFrame->GetCanvas() ) )
    {
        // Dónde trabaja la persona: su último clic o tecla en el dibujo. El manejador guarda su
        // propia copia, porque puede vivir más que esta clase.
        auto note = [frame = m_frame, person = m_person]( wxEvent& aEvent )
        {
            aEvent.Skip();

            if( wxMouseEvent* mouse = dynamic_cast<wxMouseEvent*>( &aEvent ) )
            {
                person->at = KiROUND( frame->GetCanvas()->GetView()->ToWorld(
                        VECTOR2D( mouse->GetX(), mouse->GetY() ) ) );
            }

            person->sheet = frame->GetCurrentSheet().Path();
            person->when = wxGetUTCTimeMillis();
        };

        wxWindow* canvas = m_frame->GetCanvas();

        for( const wxEventTypeTag<wxMouseEvent>& type :
             { wxEVT_LEFT_DOWN, wxEVT_LEFT_UP, wxEVT_LEFT_DCLICK, wxEVT_RIGHT_DOWN } )
        {
            canvas->Bind( type, [note]( wxMouseEvent& e ) { note( e ); } );
        }

        canvas->Bind( wxEVT_KEY_DOWN, [note]( wxKeyEvent& e ) { note( e ); } );
        canvas->Bind( wxEVT_CHAR_HOOK, [note]( wxKeyEvent& e ) { note( e ); } );

        // Lo que está haciendo la IA no se toca. Va el último: así decide antes que los demás.
        GuardWork( canvas,
                   [frame = m_frame, work = m_work]( const wxPoint& aAt ) -> std::optional<wxRect>
                   {
                       // Con algo cogido o un cable a medias, el clic es para soltarlo.
                       for( const EDA_ITEM* item : frame->GetCurrentSelection() )
                       {
                           if( item->GetEditFlags() & ( IS_NEW | IS_MOVING | IS_PASTED ) )
                               return std::nullopt;
                       }

                       const KIGFX::VIEW* view = frame->GetCanvas()->GetView();
                       const auto box = work->area.At( KiROUND( view->ToWorld( VECTOR2D( aAt.x, aAt.y ) ) ) );

                       if( !box || work->sheet != frame->GetCurrentSheet().Path()
                           || SCH_LINE_WIRE_BUS_TOOL::IsDrawingLineWireOrBus( frame->GetCurrentSelection() ) )
                       {
                           return std::nullopt;
                       }

                       const VECTOR2I from = KiROUND( view->ToScreen( VECTOR2D( box->GetOrigin() ) ) );
                       const VECTOR2I to = KiROUND( view->ToScreen( VECTOR2D( box->GetEnd() ) ) );
                       return wxRect( wxPoint( from.x, from.y ), wxPoint( to.x, to.y ) );
                   } );
    }

    /// Apunta dónde acaba de trabajar la IA: la pieza que tocó y las que une su cable.
    void Worked( const json& aOrder, const json& aDone )
    {
        const std::string op = aOrder.value( "op", "" );

        if( op == "finish" )
            m_work->area.Done();
        else if( op == "rest" )
            m_work->area.Clear();

        if( op != "symbol" && op != "edit" && op != "wire" && op != "label" )
            return;

        if( m_work->sheet != m_path.Path() )
        {
            m_work->area.Clear();
            m_work->sheet = m_path.Path();
        }

        if( SCH_ITEM* item = Has( aDone, "id" ) ? find( KIID( S( aDone, "id" ) ) ) : nullptr )
        {
            m_work->area.Add( around( item->GetBoundingBox() ) );

            if( m_follow && visible() && !drawingWire() )
                m_glide->Reveal( BOX2D( VECTOR2D( item->GetBoundingBox().GetOrigin() ),
                                        VECTOR2D( item->GetBoundingBox().GetSize() ) ) );
        }

        if( op != "wire" )
            return;

        for( const VECTOR2I& p : pointsOf( aOrder ) )
        {
            m_work->area.Add( around( BOX2I( p ) ) );

            for( SCH_ITEM* item : screen()->Items().OfType( SCH_SYMBOL_T ) )
            {
                if( const BOX2I box = around( static_cast<SCH_SYMBOL*>( item )->GetBodyAndPinsBoundingBox() ); box.Contains( p ) )
                    m_work->area.Add( box );
            }
        }
    }

    json Do( const json& aOrder )
    {
        const std::string op = aOrder.value( "op", "" );

        if( Has( aOrder, "fresh" ) )
        {
            // Primera orden de una respuesta: la mano vuelve a la hoja que se ve, y lo que la
            // persona tocó antes de escribir en el chat ya no cuenta.
            m_sheet = KIID_PATH();

            if( m_person->when < wxGetUTCTimeMillis() - static_cast<long>( N( aOrder, "fresh" ) * 1000 ) )
                m_person->when = 0;
        }

        if( op == "empty" )
        {
            const SCH_SHEET_LIST sheets = m_frame->Schematic().Hierarchy();
            bool                 empty = sheets.size() <= 1;

            for( const SCH_SHEET_PATH& path : sheets )
            {
                if( path.LastScreen() && !path.LastScreen()->Items().OfType( SCH_SYMBOL_T ).empty() )
                    empty = false;
            }

            return { { "empty", empty } };
        }

        if( op == "follow" )
        {
            m_follow = aOrder.value( "on", true );
            m_shown = m_frame->GetCurrentSheet().Path();

            if( !m_follow )
                m_glide->Stop();

            return json::object();
        }

        reach();

        if( op == "state" )
            return state();

        if( op == "snapshot" )
            return snapshot( S( aOrder, "dir" ) );

        if( op == "parts" )
            return parts();

        if( op == "assign" )
            return assign( aOrder );

        if( op == "rest" )
        {
            m_frame->SetAssistantSheet( KIID_PATH() );
            return json::object();
        }

        // En el panel de jerarquía se ve en qué hoja está.
        if( op != "finish" )
            m_frame->SetAssistantSheet( m_sheet );

        checkFree( op );
        keepOff( aOrder );
        fixBodyStyles();

        if( op == "view" )
            return view( aOrder );

        if( op == "ghost" )
            return ghost( aOrder );

        if( op == "symbol" )
            return addSymbol( aOrder );

        if( op == "wire" )
            return addWire( aOrder );

        if( op == "label" )
            return addLabel( aOrder );

        if( op == "block" )
            return addBlock( aOrder );

        if( op == "page" )
            return page( aOrder );

        if( op == "sheet" )
            return putSheet( aOrder );

        if( op == "open" )
            return open( S( aOrder, "name" ) );

        if( op == "paste" )
            return paste( aOrder );

        if( op == "reuse" )
            return reuse( S( aOrder, "file" ) );

        if( op == "nc" )
            return addNoConnect( aOrder );

        if( op == "edit" )
            return edit( aOrder );

        if( op == "delete" )
            return remove( aOrder );

        if( op == "library" )
            return library( aOrder );

        if( op == "undo" )
            return undo( static_cast<int>( N( aOrder, "steps", 1 ) ) );

        if( op == "finish" )
        {
            unlight();
            m_frame->GetCanvas()->Refresh();
            return json::object();
        }

        throw ORDER_ERROR{ wxS( "Orden desconocida." ) };
    }

private:
    /// Lo que se sabe de la persona que mira y edita este mismo dibujo.
    struct PERSON
    {
        KIID_PATH  sheet;
        VECTOR2I   at;
        wxLongLong when = 0;
    };

    /// Dónde trabaja la IA, en qué hoja.
    struct WORK
    {
        KIID_PATH sheet;
        WORK_AREA area;
    };

    static BOX2I around( BOX2I aBox )
    {
        aBox.Normalize();
        return aBox.Inflate( schIUScale.mmToIU( 1.5 ) );
    }

    static constexpr int ACTIVE_MS = 20000; ///< sin tocar el dibujo este rato, ya no trabaja en él

    /// La hoja donde dibuja la IA, que puede no ser la que se está viendo.
    const SCH_SHEET_PATH& sheet() const { return m_path; }

    SCH_SCREEN* screen() const { return m_path.LastScreen(); }

    bool visible() const { return m_path == m_frame->GetCurrentSheet(); }

    /// Busca la hoja de la IA en el proyecto de ahora. Si ya no existe, es la que se ve.
    void reach()
    {
        if( !m_sheet.empty() )
        {
            for( const SCH_SHEET_PATH& path : m_frame->Schematic().Hierarchy() )
            {
                if( path.Path() == m_sheet )
                {
                    m_path = path;
                    return;
                }
            }
        }

        m_path = m_frame->GetCurrentSheet();
        m_sheet = m_path.Path();
    }

    bool drawingWire() const
    {
        return SCH_LINE_WIRE_BUS_TOOL::IsDrawingLineWireOrBus( m_frame->GetCurrentSelection() );
    }

    /// Si la persona está trabajando en el dibujo ahora mismo.
    bool active() const
    {
        return drawingWire()
               || ( m_person->when != 0 && wxGetUTCTimeMillis() - m_person->when < ACTIVE_MS );
    }

    /// El bloque donde trabaja la persona en la hoja de la IA: su marco, o lo que tiene cerca.
    std::optional<std::pair<BOX2I, wxString>> theirBlock() const
    {
        if( !active() || m_person->sheet != m_path.Path() )
            return std::nullopt;

        const SCH_SHAPE* frame = nullptr;
        double           area = 0.0;

        for( SCH_ITEM* item : screen()->Items().OfType( SCH_SHAPE_T ) )
        {
            const SCH_SHAPE* shape = static_cast<SCH_SHAPE*>( item );
            const BOX2I      box = shape->GetBoundingBox();
            const double     size = static_cast<double>( box.GetWidth() ) * box.GetHeight();

            if( shape->GetShape() == SHAPE_T::RECTANGLE && box.Contains( m_person->at )
                && ( !frame || size < area ) )
            {
                frame = shape;
                area = size;
            }
        }

        if( !frame )
        {
            BOX2I around( m_person->at );
            around.Inflate( schIUScale.mmToIU( 12 ) );
            return std::pair{ around, wxString() };
        }

        const BOX2I box = frame->GetBoundingBox();
        wxString    title;

        for( SCH_ITEM* item : screen()->Items().OfType( SCH_TEXT_T ) )
        {
            const VECTOR2I off = item->GetPosition() - box.GetOrigin();

            if( std::abs( off.x ) < schIUScale.mmToIU( 4 ) && std::abs( off.y ) < schIUScale.mmToIU( 4 ) )
                title = static_cast<SCH_TEXT*>( item )->GetText();
        }

        return std::pair{ box, title };
    }

    /// Lo que está tocando la persona es suyo hasta que lo deje.
    void keepOff( const json& aOrder ) const
    {
        const std::string op = aOrder.value( "op", "" );

        if( op == "view" || op == "ghost" || op == "open" || op == "finish" || op == "library"
            || op == "page" || op == "undo" )
        {
            return;
        }

        const auto theirs = theirBlock();

        if( !theirs )
            return;

        const BOX2I& box = theirs->first;
        bool         touches = false;

        if( Has( aOrder, "x" ) && Has( aOrder, "y" ) && op != "sheet" )
            touches |= box.Contains( Iu( N( aOrder, "x" ), N( aOrder, "y" ) ) );

        for( const VECTOR2I& p : pointsOf( aOrder ) )
            touches |= box.Contains( p );

        if( op == "block" )
        {
            BOX2I frame( Iu( N( aOrder, "x0" ), N( aOrder, "y0" ) ) );
            frame.Merge( Iu( N( aOrder, "x1" ), N( aOrder, "y1" ) ) );
            touches |= box.Intersects( frame );
        }

        auto check = [&]( const SCH_ITEM* aItem )
        {
            // Un marco que rodea a otro no es del bloque de dentro.
            if( aItem && ( aItem->Type() != SCH_SHAPE_T || box.Contains( aItem->GetBoundingBox() ) ) )
                touches |= box.Intersects( aItem->GetBoundingBox() );
        };

        if( Has( aOrder, "id" ) )
            check( find( KIID( S( aOrder, "id" ) ) ) );

        for( const char* key : { "ids", "take" } )
        {
            if( auto it = aOrder.find( key ); it != aOrder.end() && it->is_array() )
            {
                for( const json& one : *it )
                {
                    if( one.is_string() )
                        check( find( KIID( wxString::FromUTF8( one.get<std::string>() ) ) ) );
                }
            }
        }

        if( auto it = aOrder.find( "refs" ); it != aOrder.end() && it->is_array() )
        {
            for( const json& one : *it )
            {
                if( one.is_string() )
                {
                    for( const SCH_SYMBOL* symbol : symbolsCalled( wxString::FromUTF8( one.get<std::string>() ) ) )
                        check( symbol );
                }
            }
        }

        if( touches )
        {
            throw ORDER_ERROR{ theirs->second.IsEmpty()
                                       ? wxString( wxS( "La persona está trabajando justo ahí." ) )
                                       : wxString::Format( wxS( "La persona está trabajando en «%s»." ),
                                                           theirs->second ),
                               true };
        }
    }

    /// Lo elegido por la persona se le deja si está trabajando: al borrar, KiCad ya quita de la
    /// selección lo que desaparece.
    void clearSelection()
    {
        if( !active() )
            m_frame->GetToolManager()->RunAction( ACTIONS::selectionClear );
    }

    /// Refresca un elemento cambiado, esté o no a la vista.
    void update( SCH_ITEM* aItem )
    {
        if( visible() )
            m_frame->UpdateItem( aItem, false, true );
        else
            screen()->Update( aItem );
    }

    KIGFX::VIEW* canvasView() const { return m_frame->GetCanvas()->GetView(); }

    /// Si la persona tiene algo cogido o a medio dibujar.
    bool halfDone() const
    {
        const SELECTION& selection = m_frame->GetCurrentSelection();

        if( SCH_LINE_WIRE_BUS_TOOL::IsDrawingLineWireOrBus( selection ) )
            return true;

        for( const EDA_ITEM* item : selection )
        {
            if( item->GetEditFlags() & ( IS_NEW | IS_MOVING | IS_PASTED ) )
                return true;
        }

        return false;
    }

    /// Cada uno con lo suyo: la persona puede trazar un cable o editar un bloque mientras la IA
    /// dibuja otro. Solo se espera si tiene algo cogido o un diálogo abierto.
    void checkFree( const std::string& aOp ) const
    {
        for( wxWindow* window : wxTopLevelWindows )
        {
            wxDialog* dialog = dynamic_cast<wxDialog*>( window );

            if( dialog && dialog->IsModal() )
                throw ORDER_ERROR{ wxS( "Hay un diálogo de KiCad abierto." ), true };
        }

        // Un cable a medio trazar vive fuera de la hoja hasta que se acaba: no estorba. Deshacer o
        // crear hojas sí tocaría lo que tiene entre manos.
        if( drawingWire() && aOp != "undo" && aOp != "sheet" )
            return;

        if( active() && !halfDone() && aOp != "undo" )
            return;

        // Una herramienta elegida pero sin nada a medias (la persona pasó al chat y la dejó
        // puesta) se suelta sola, como con Esc.
        for( int i = 0; i < 3 && !m_frame->ToolStackIsEmpty() && !halfDone(); ++i )
            m_frame->GetToolManager()->RunAction( ACTIONS::cancelInteractive );

        if( !m_frame->ToolStackIsEmpty() )
            throw ORDER_ERROR{ wxS( "La persona está usando una herramienta del editor." ), true };
    }

    // ---- lo que hay dibujado ----

    json describe( SCH_SYMBOL* aSymbol ) const
    {
        const SCH_SHEET_PATH& sheet = m_path;
        json                  pins = json::array();
        json                  fields = json::object();
        json                  texts = json::array();

        for( SCH_PIN* pin : aSymbol->GetPins( &sheet ) )
        {
            SCH_CONNECTION* conn = pin->Connection( &sheet );

            pins.push_back( { { "num", U( pin->GetNumber() ) },
                              { "name", U( pin->GetShownName() ) },
                              { "at", Point( pin->GetPosition() ) },
                              { "nc", isFree( pin ) || crossAt( pin->GetPosition() ) != nullptr },
                              { "net", conn ? U( conn->Name() ) : "" } } );
        }

        for( const SCH_FIELD& field : aSymbol->GetFields() )
        {
            if( !field.GetText().IsEmpty() )
                fields[U( field.GetName() )] = U( field.GetText() );

            if( field.IsVisible() && !field.GetText().IsEmpty() )
                texts.push_back( Box( field.GetBoundingBox() ) );
        }

        const int orient = aSymbol->GetOrientation();
        const int turn = orient & ~( SYM_MIRROR_X | SYM_MIRROR_Y );
        const int degrees = turn == SYM_ORIENT_90 ? 90 : turn == SYM_ORIENT_180 ? 180
                                                 : turn == SYM_ORIENT_270 ? 270 : 0;

        return { { "id", U( aSymbol->m_Uuid.AsString() ) },
                 { "ref", U( aSymbol->GetRef( &sheet ) ) },
                 { "value", U( aSymbol->GetValue( false, &sheet, false ) ) },
                 { "lib", U( aSymbol->GetLibId().Format().wx_str() ) },
                 { "unit", aSymbol->GetUnit() },
                 { "units", aSymbol->GetUnitCount() },
                 { "power", aSymbol->IsPower() },
                 { "at", Point( aSymbol->GetPosition() ) },
                 { "rot", degrees },
                 { "mirror", ( orient & SYM_MIRROR_X ) ? "x" : ( orient & SYM_MIRROR_Y ) ? "y" : "" },
                 { "body", Box( aSymbol->GetBodyBoundingBox() ) },
                 { "texts", texts },
                 { "fields", fields },
                 // Con el nombre fuera del dibujo, el número va al otro lado de la patilla.
                 { "names_out", aSymbol->GetPinNameOffset() == 0 && aSymbol->GetShowPinNames() },
                 { "pins", pins } };
    }

    json state() const
    {
        const SCH_SHEET_PATH& sheet = m_path;
        json symbols = json::array(), wires = json::array(), labels = json::array();
        json junctions = json::array(), refs = json::array(), others = json::array();
        json extras = json::array(); // lo que la IA no dibuja, pero va con lo que tiene al lado

        for( SCH_ITEM* item : screen()->Items() )
        {
            const std::string id = U( item->m_Uuid.AsString() );

            switch( item->Type() )
            {
            case SCH_SYMBOL_T: symbols.push_back( describe( static_cast<SCH_SYMBOL*>( item ) ) ); break;

            case SCH_LINE_T:
            {
                SCH_LINE* line = static_cast<SCH_LINE*>( item );

                if( !line->IsWire() )
                {
                    extras.push_back( { { "id", id }, { "box", Box( item->GetBoundingBox() ) } } );
                    break;
                }

                SCH_CONNECTION* conn = line->Connection( &sheet );
                wires.push_back( { { "id", id },
                                   { "a", Point( line->GetStartPoint() ) },
                                   { "b", Point( line->GetEndPoint() ) },
                                   { "net", conn ? U( conn->Name() ) : "" } } );
                break;
            }

            case SCH_LABEL_T:
            case SCH_GLOBAL_LABEL_T:
            case SCH_HIER_LABEL_T:
            {
                SCH_LABEL_BASE*  label = static_cast<SCH_LABEL_BASE*>( item );
                const SPIN_STYLE spin = label->GetSpinStyle();
                labels.push_back( { { "id", id },
                                    { "text", U( label->GetText() ) },
                                    { "kind", item->Type() == SCH_LABEL_T          ? "local"
                                              : item->Type() == SCH_GLOBAL_LABEL_T ? "global"
                                                                                   : "hier" },
                                    { "side", spin == SPIN_STYLE::LEFT     ? "left"
                                              : spin == SPIN_STYLE::UP     ? "up"
                                              : spin == SPIN_STYLE::BOTTOM ? "down"
                                                                           : "right" },
                                    { "at", Point( label->GetPosition() ) },
                                    { "box", Box( label->GetBoundingBox() ) } } );
                break;
            }

            case SCH_JUNCTION_T:
                junctions.push_back( { { "id", id }, { "at", Point( item->GetPosition() ) } } );
                break;

            case SCH_SHEET_T: others.push_back( describe( static_cast<SCH_SHEET*>( item ) ) ); break;

            case SCH_TEXT_T:
            case SCH_TEXTBOX_T:
            case SCH_BITMAP_T:
            case SCH_TABLE_T:
                others.push_back( { { "id", id },
                                    { "kind", item->Type() == SCH_TEXT_T ? "text" : "other" },
                                    { "text", item->Type() == SCH_TEXT_T
                                                      ? U( static_cast<SCH_TEXT*>( item )->GetText() )
                                                      : "" },
                                    { "box", Box( item->GetBoundingBox() ) } } );
                break;

            case SCH_SHAPE_T:
                // Un marco no estorba: dentro van las piezas de su bloque.
                others.push_back( { { "id", id }, { "kind", "frame" },
                                    { "box", Box( item->GetBoundingBox() ) } } );
                break;

            case SCH_NO_CONNECT_T:
            case SCH_BUS_WIRE_ENTRY_T:
            case SCH_BUS_BUS_ENTRY_T:
            case SCH_DIRECTIVE_LABEL_T:
            case SCH_RULE_AREA_T:
                extras.push_back( { { "id", id }, { "box", Box( item->GetBoundingBox() ) } } );
                break;

            default: break;
            }
        }

        for( const wxString& ref : usedRefs() )
            refs.push_back( U( ref ) );

        // Las hojas del proyecto y lo que la hoja abierta tiene que entregar a la de arriba.
        json sheets = json::array(), ports = json::array();

        for( SCH_SHEET_PATH& path : m_frame->Schematic().Hierarchy() )
            sheets.push_back( U( path.PathHumanReadable() ) );

        if( SCH_SHEET* own = sheet.Last() )
        {
            for( const SCH_SHEET_PIN* pin : own->GetPins() )
                ports.push_back( { { "name", U( pin->GetText() ) }, { "type", TypeName( pin->GetShape() ) } } );
        }

        const PAGE_INFO& page = screen()->GetPageSettings();

        json person = nullptr, hand = json::array();

        for( const KIID& id : m_frame->PlacedByPerson( screen() ) )
            hand.push_back( U( id.AsString() ) );

        if( active() )
        {
            person = { { "here", m_person->sheet == m_path.Path() }, { "wire", drawingWire() } };

            for( SCH_SHEET_PATH& path : m_frame->Schematic().Hierarchy() )
            {
                if( path.Path() == m_person->sheet )
                    person["sheet"] = U( path.PathHumanReadable() );
            }

            if( const auto theirs = theirBlock() )
            {
                person["box"] = Box( theirs->first );
                person["block"] = U( theirs->second );
            }
        }

        return { { "person", person },
                 { "file", U( screen()->GetFileName() ) },
                 { "sheet", U( sheet.PathHumanReadable() ) },
                 { "page", json::array( { page.GetWidthMM(), page.GetHeightMM() } ) },
                 { "modified", m_frame->IsContentModified() },
                 { "symbols", symbols },
                 { "wires", wires },
                 { "labels", labels },
                 { "junctions", junctions },
                 { "others", others },
                 { "extras", extras },
                 { "refs", refs },
                 { "sheets", sheets },
                 { "undo", m_frame->HistorySteps( false, true ) },
                 { "hand", hand },
                 { "hand_steps", m_frame->HistorySteps( false, false ) },
                 { "ports", ports } };
    }

    json describe( SCH_SHEET* aSheet ) const
    {
        json pins = json::array();

        for( const SCH_SHEET_PIN* pin : aSheet->GetPins() )
        {
            pins.push_back( { { "name", U( pin->GetText() ) },
                              { "type", TypeName( pin->GetShape() ) },
                              { "at", Point( pin->GetPosition() ) } } );
        }

        return { { "id", U( aSheet->m_Uuid.AsString() ) },
                 { "kind", "sheet" },
                 { "text", U( aSheet->GetName() ) },
                 { "file", U( aSheet->GetFileName() ) },
                 { "empty", !aSheet->GetScreen() || aSheet->GetScreen()->Items().empty() },
                 { "pins", pins },
                 { "body", Box( aSheet->GetBodyBoundingBox() ) },
                 { "box", Box( aSheet->GetBoundingBox() ) } };
    }

    /// Todas las piezas del proyecto, de todas las hojas, con la red de cada patilla.
    json parts() const
    {
        std::map<std::string, json> found;

        for( SCH_SHEET_PATH& path : m_frame->Schematic().Hierarchy() )
        {
            for( SCH_ITEM* item : path.LastScreen()->Items().OfType( SCH_SYMBOL_T ) )
            {
                SCH_SYMBOL*       symbol = static_cast<SCH_SYMBOL*>( item );
                const std::string ref = U( symbol->GetRef( &path ) );

                if( symbol->IsPower() || ref.empty() || ref[0] == '#' || symbol->GetExcludedFromBoard( &path )
                    || symbol->GetDNP( &path ) )
                {
                    continue;
                }

                json& one = found[ref];

                if( one.is_null() )
                {
                    json fields = json::object();

                    for( const SCH_FIELD& field : symbol->GetFields() )
                    {
                        if( !field.GetText().IsEmpty() )
                            fields[U( field.GetName() )] = U( field.GetText() );
                    }

                    one = { { "ref", ref },
                            { "lib", U( symbol->GetLibId().Format().wx_str() ) },
                            { "value", U( symbol->GetValue( true, &path, false ) ) },
                            { "footprint", U( symbol->GetFootprintFieldText( true, &path, false ) ) },
                            { "fields", fields },
                            { "nets", json::array() } };
                }

                for( SCH_PIN* pin : symbol->GetPins( &path ) )
                {
                    SCH_CONNECTION* conn = pin->Connection( &path );
                    one["nets"].push_back( { U( pin->GetNumber() ), conn ? U( conn->Name() ) : "" } );
                }
            }
        }

        json out = json::array();

        for( const auto& [ref, one] : found )
            out.push_back( one );

        return { { "parts", out } };
    }

    /// Escribe huella y campos en las piezas, estén en la hoja que estén. Solo cambia texto que no se ve.
    json assign( const json& aOrder )
    {
        const json        wanted = aOrder.value( "parts", json::object() );
        SCH_COMMIT        commit( m_frame->GetToolManager() );
        std::set<KIID>    done;
        json              set = json::array();

        for( SCH_SHEET_PATH& path : m_frame->Schematic().Hierarchy() )
        {
            for( SCH_ITEM* item : path.LastScreen()->Items().OfType( SCH_SYMBOL_T ) )
            {
                SCH_SYMBOL*       symbol = static_cast<SCH_SYMBOL*>( item );
                const std::string ref = U( symbol->GetRef( &path ) );

                // Una hoja repetida comparte el símbolo: con una vez basta.
                if( !wanted.contains( ref ) || !done.insert( symbol->m_Uuid ).second )
                    continue;

                commit.Modify( symbol, path.LastScreen() );
                setFields( symbol, wanted[ref] );
                set.push_back( ref );
            }
        }

        if( !commit.Empty() )
            commit.Push( wxS( "Trace: poner huellas y números de compra" ) );

        m_frame->GetCanvas()->Refresh();
        return { { "set", set } };
    }

    /// Copia de lo que se ve, con lo no guardado, para simular o revisar sin tocar el archivo.
    json snapshot( const wxString& aDir ) const
    {
        SCHEMATIC&     schematic = m_frame->Schematic();
        SCH_SHEET_LIST sheets = schematic.Hierarchy();
        wxFileName     root( schematic.GetFileName() );

        if( aDir.IsEmpty() || !root.IsOk() || root.GetFullName().IsEmpty() )
            throw ORDER_ERROR{ wxS( "Guarda el esquemático una primera vez." ) };

        std::set<SCH_SCREEN*>       done;
        IO_RELEASER<SCH_IO>         io( SCH_IO_MGR::FindPlugin( SCH_IO_MGR::SCH_KICAD ) );
        wxString                    rootCopy;

        for( SCH_SHEET_PATH& path : sheets )
        {
            SCH_SHEET*  sheet = path.Last();
            SCH_SCREEN* one = path.LastScreen();

            if( !sheet || !one || !done.insert( one ).second )
                continue;

            wxFileName source( m_frame->Prj().AbsolutePath( one->GetFileName() ) );
            source.MakeRelativeTo( root.GetPath() );

            // Una hoja de fuera de la carpeta del proyecto no cabe en la copia.
            if( source.IsAbsolute() || source.GetFullPath().StartsWith( wxS( ".." ) ) )
                throw ORDER_ERROR{ wxS( "Hay hojas fuera de la carpeta del proyecto." ) };

            wxFileName target( aDir + wxFileName::GetPathSeparator() + source.GetFullPath() );
            wxFileName::Mkdir( target.GetPath(), wxS_DIR_DEFAULT, wxPATH_MKDIR_FULL );

            const bool existed = one->FileExists();
            io->SaveSchematicFile( target.GetFullPath(), sheet, &schematic );
            one->SetFileExists( existed );

            if( source.GetFullName() == root.GetFullName() )
                rootCopy = target.GetFullPath();
        }

        if( rootCopy.IsEmpty() )
            throw ORDER_ERROR{ wxS( "No pude copiar el esquemático abierto." ) };

        return { { "path", U( rootCopy ) }, { "source", U( root.GetFullPath() ) } };
    }

    // ---- la vista ----

    json view( const json& aOrder )
    {
        // La vista va detrás de la IA hasta que la persona la mueve o pulsa «Seguir trabajando». Si está
        // trabajando ella, ni la vista ni la hoja se le quitan.
        if( !m_follow || active() )
            return { { "moved", false } };

        if( !visible() )
        {
            // Si la hoja que se ve no es la última que puso la IA, la persona se fue a otra: allí se queda.
            if( m_frame->GetCurrentSheet().Path() != m_shown )
            {
                m_follow = false;
                return { { "moved", false }, { "paused", true } };
            }

            m_frame->GetToolManager()->RunAction<SCH_SHEET_PATH*>( SCH_ACTIONS::changeSheet, &m_path );
        }

        m_shown = m_frame->GetCurrentSheet().Path();

        BOX2D want( VECTOR2D( Iu( N( aOrder, "x0" ), N( aOrder, "y0" ) ) ), VECTOR2D( 0, 0 ) );
        want.Merge( VECTOR2D( Iu( N( aOrder, "x1" ), N( aOrder, "y1" ) ) ) );

        const BOX2D now = canvasView()->GetViewport();

        // Solo se mueve si algo queda fuera o se ve demasiado pequeño.
        if( now.Contains( want )
            && std::max( want.GetWidth() / now.GetWidth(), want.GetHeight() / now.GetHeight() ) > 0.4 )
            return { { "moved", false } };

        const double margin = std::max( { want.GetWidth(), want.GetHeight(),
                                          static_cast<double>( schIUScale.mmToIU( 40 ) ) } ) * 0.08;
        want.Inflate( margin );
        m_glide->To( want );
        return { { "moved", true } };
    }

    /// Cable a medio trazar: se ve crecer antes de quedar puesto.
    json ghost( const json& aOrder )
    {
        if( !visible() || drawingWire() )
            return json::object();

        KIGFX::VIEW* view = canvasView();
        view->ClearPreview();

        const std::vector<VECTOR2I> points = pointsOf( aOrder );

        for( size_t i = 1; i < points.size(); ++i )
        {
            SCH_LINE* line = new SCH_LINE( points[i - 1], LAYER_WIRE );
            line->SetEndPoint( points[i] );
            line->SetParent( screen() );
            view->AddToPreview( line, true );
        }

        view->ShowPreview( points.size() > 1 );
        m_frame->GetCanvas()->Refresh();
        return json::object();
    }

    void light( SCH_ITEM* aItem )
    {
        unlight();
        aItem->SetBrightened();
        canvasView()->Update( aItem, KIGFX::REPAINT );
        m_lit.push_back( aItem->m_Uuid );
    }

    void unlight()
    {
        for( const KIID& id : m_lit )
        {
            SCH_ITEM* item = find( id );

            if( item && item->IsBrightened() )
            {
                item->ClearBrightened();
                canvasView()->Update( item, KIGFX::REPAINT );
            }
        }

        m_lit.clear();
    }

    // ---- buscar ----

    SCH_ITEM* find( const KIID& aId ) const
    {
        for( SCH_ITEM* item : screen()->Items() )
        {
            if( item->m_Uuid == aId )
                return item;
        }

        return nullptr;
    }

    std::vector<SCH_SYMBOL*> symbolsCalled( const wxString& aRef ) const
    {
        std::vector<SCH_SYMBOL*> found;

        for( SCH_ITEM* item : screen()->Items().OfType( SCH_SYMBOL_T ) )
        {
            SCH_SYMBOL* symbol = static_cast<SCH_SYMBOL*>( item );

            if( symbol->GetRef( &m_path ).CmpNoCase( aRef ) == 0 )
                found.push_back( symbol );
        }

        return found;
    }

    SCH_ITEM* target( const json& aOrder ) const
    {
        if( Has( aOrder, "id" ) )
        {
            if( SCH_ITEM* item = find( KIID( S( aOrder, "id" ) ) ) )
                return item;
        }

        const std::vector<SCH_SYMBOL*> found = symbolsCalled( S( aOrder, "ref" ) );

        if( found.empty() )
            throw ORDER_ERROR{ wxString::Format( wxS( "En esta hoja no está %s." ),
                                                 S( aOrder, "ref", S( aOrder, "id" ) ) ) };

        return found.front();
    }

    std::set<wxString> usedRefs() const
    {
        std::set<wxString> refs;

        for( SCH_SHEET_PATH& path : m_frame->Schematic().Hierarchy() )
        {
            for( SCH_ITEM* item : path.LastScreen()->Items().OfType( SCH_SYMBOL_T ) )
                refs.insert( static_cast<SCH_SYMBOL*>( item )->GetRef( &path ) );
        }

        return refs;
    }

    static std::vector<VECTOR2I> pointsOf( const json& aOrder )
    {
        std::vector<VECTOR2I> points;
        auto                  it = aOrder.find( "points" );

        if( it != aOrder.end() && it->is_array() )
        {
            for( const json& p : *it )
            {
                if( p.is_array() && p.size() == 2 && p[0].is_number() && p[1].is_number() )
                {
                    const VECTOR2I pos = Iu( p[0].get<double>(), p[1].get<double>() );

                    if( points.empty() || points.back() != pos )
                        points.push_back( pos );
                }
            }
        }

        return points;
    }

    // ---- cambios ----

    /// Las piezas que puso una versión anterior llevan estilo de cuerpo 0. KiCad no ve sus pines
    /// al decidir los nudos y un cable recto que pasa por uno lo deja sin conectar.
    void fixBodyStyles()
    {
        for( SCH_ITEM* item : screen()->Items().OfType( SCH_SYMBOL_T ) )
        {
            SCH_SYMBOL* symbol = static_cast<SCH_SYMBOL*>( item );

            if( symbol->GetBodyStyle() == 0 )
                symbol->SetBodyStyle( 1 );
        }
    }

    void joinAt( SCH_COMMIT& aCommit, const std::vector<VECTOR2I>& aPoints )
    {
        std::set<std::pair<int, int>> seen;
        SCH_LINE_WIRE_BUS_TOOL* tool = m_frame->GetToolManager()->GetTool<SCH_LINE_WIRE_BUS_TOOL>();

        if( !tool )
            return;

        for( const VECTOR2I& p : aPoints )
        {
            // Con la herramienta de cables, que también parte los tramos en el nudo.
            // SCH_EDIT_FRAME::AddJunction está declarada en KiCad 10.0.9, pero no existe.
            if( seen.insert( { p.x, p.y } ).second && screen()->IsExplicitJunctionNeeded( p ) )
                tool->AddJunction( &aCommit, screen(), p );
        }
    }

    void push( SCH_COMMIT& aCommit, const wxString& aWhat )
    {
        // Al recalcular, KiCad solo limpia los cables de la hoja que se ve.
        if( !visible() )
            m_frame->Schematic().CleanUp( &aCommit, screen() );

        aCommit.Push( wxS( "Trace: " ) + aWhat );
        m_frame->GetCanvas()->Refresh();
    }

    static void turn( SCH_SYMBOL* aSymbol, const json& aOrder )
    {
        if( Has( aOrder, "rot" ) )
        {
            const int quarter = ( ( static_cast<int>( std::lround( N( aOrder, "rot" ) / 90.0 ) ) % 4 )
                                  + 4 ) % 4;
            const int orient[] = { SYM_ORIENT_0, SYM_ORIENT_90, SYM_ORIENT_180, SYM_ORIENT_270 };
            aSymbol->SetOrientation( orient[quarter] );
        }

        if( Has( aOrder, "mirror" ) )
        {
            const wxString mirror = S( aOrder, "mirror" );

            if( mirror == wxS( "x" ) )
                aSymbol->SetOrientation( SYM_MIRROR_X );
            else if( mirror == wxS( "y" ) )
                aSymbol->SetOrientation( SYM_MIRROR_Y );
        }
    }

    void setField( SCH_SYMBOL* aSymbol, const wxString& aName, const wxString& aText )
    {
        const SCH_SHEET_PATH& sheet = m_path;

        if( aName.CmpNoCase( wxS( "Value" ) ) == 0 )
        {
            aSymbol->SetValueFieldText( aText, &sheet );
        }
        else if( aName.CmpNoCase( wxS( "Footprint" ) ) == 0 )
        {
            aSymbol->SetFootprintFieldText( aText );
        }
        else if( aName.CmpNoCase( wxS( "Reference" ) ) == 0 )
        {
            aSymbol->SetRef( &sheet, aText );
        }
        else if( SCH_FIELD* field = aSymbol->FindFieldCaseInsensitive( aName ) )
        {
            field->SetText( aText );
        }
        else
        {
            SCH_FIELD added( aSymbol, FIELD_T::USER, aName );
            added.SetText( aText );
            added.SetVisible( false );
            added.SetPosition( aSymbol->GetPosition() );
            aSymbol->AddField( added );
        }
    }

    void setFields( SCH_SYMBOL* aSymbol, const json& aOrder )
    {
        for( const char* key : { "value", "footprint" } )
        {
            if( Has( aOrder, key ) )
                setField( aSymbol, wxString::FromUTF8( key ), S( aOrder, key ) );
        }

        if( auto it = aOrder.find( "fields" ); it != aOrder.end() && it->is_object() )
        {
            for( const auto& [name, text] : it->items() )
            {
                if( text.is_string() )
                    setField( aSymbol, wxString::FromUTF8( name ),
                              wxString::FromUTF8( text.get<std::string>() ) );
            }
        }
    }

    /// Pone la referencia y el valor donde dice la orden: {"size": mm, "at": {campo: [x, y, lado]}}.
    /// El lado es el que se ve en pantalla, con la pieza girada o no.
    void putNames( SCH_SYMBOL* aSymbol, const json& aOrder )
    {
        auto it = aOrder.find( "names" );

        if( it == aOrder.end() || !it->is_object() || !it->contains( "at" ) )
            return;

        const int       size = schIUScale.mmToIU( N( *it, "size", 1.27 ) );
        const EDA_ANGLE angle = aSymbol->GetTransform().y1 ? ANGLE_VERTICAL : ANGLE_HORIZONTAL;

        for( SCH_FIELD& field : aSymbol->GetFields() )
        {
            auto spot = ( *it )["at"].find( U( field.GetCanonicalName() ) );

            if( spot == ( *it )["at"].end() || !spot->is_array() || spot->size() != 3 )
                continue;

            const std::string side = ( *spot )[2].get<std::string>();
            field.SetTextSize( VECTOR2I( size, size ) );
            field.SetTextAngle( angle );
            field.SetVertJustify( GR_TEXT_V_ALIGN_CENTER );
            field.SetPosition( Iu( ( *spot )[0].get<double>(), ( *spot )[1].get<double>() ) );
            field.SetEffectiveHorizJustify( side == "left"    ? GR_TEXT_H_ALIGN_LEFT
                                            : side == "right" ? GR_TEXT_H_ALIGN_RIGHT
                                                              : GR_TEXT_H_ALIGN_CENTER );
        }

        aSymbol->SetFieldsAutoplaced( AUTOPLACE_NONE );
        hideGround( aSymbol );
    }

    /// El dibujo de la masa ya se entiende solo. Con varias masas (AGND, PGND) sí hace falta el nombre.
    void hideGround( SCH_SYMBOL* aSymbol )
    {
        if( aSymbol->IsPower()
            && aSymbol->GetValue( false, &m_path, false ) == wxS( "GND" ) )
            aSymbol->GetField( FIELD_T::VALUE )->SetVisible( false );
    }

    json addSymbol( const json& aOrder )
    {
        LIB_ID libId;

        if( libId.Parse( S( aOrder, "lib" ) ) >= 0 || !libId.IsValid() )
            throw ORDER_ERROR{ wxString::Format( wxS( "«%s» no es un símbolo válido; usa Biblioteca:Nombre." ),
                                                 S( aOrder, "lib" ) ) };

        LIB_SYMBOL* lib = m_frame->GetLibSymbol( libId );

        if( !lib )
            throw ORDER_ERROR{ wxString::Format( wxS( "No está el símbolo «%s» en las bibliotecas." ),
                                                 S( aOrder, "lib" ) ) };

        const int unit = std::max( 1, static_cast<int>( N( aOrder, "unit", 1 ) ) );
        SCH_SHEET_PATH current = m_path;

        std::unique_ptr<SCH_SYMBOL> symbol = std::make_unique<SCH_SYMBOL>(
                *lib, libId, &current, unit, 0, Iu( N( aOrder, "x" ), N( aOrder, "y" ) ),
                &m_frame->Schematic() );

        turn( symbol.get(), aOrder );
        setFields( symbol.get(), aOrder );

        // Una hoja repetida es la misma pantalla con otra referencia en cada copia.
        std::set<wxString> used = usedRefs();
        const wxString     wanted = S( aOrder, "ref" );

        for( SCH_SHEET_PATH& path : m_frame->Schematic().Hierarchy() )
        {
            if( path.LastScreen() != screen() )
                continue;

            wxString ref = wanted;

            if( ref.IsEmpty() || ( used.count( ref ) && !symbol->IsMultiUnit() )
                || !( path == current ) )
            {
                const wxString prefix = symbol->GetPrefix();
                int            n = 1;

                do
                {
                    ref = symbol->IsPower() ? wxString::Format( wxS( "%s0%d" ), prefix, n )
                                            : wxString::Format( wxS( "%s%d" ), prefix, n );
                    ++n;
                } while( used.count( ref ) );
            }

            symbol->SetRef( &path, ref );
            used.insert( ref );
        }

        SCH_SYMBOL* placed = symbol.release();
        SCH_COMMIT  commit( m_frame->GetToolManager() );

        m_frame->AddToScreen( placed, screen() );
        placed->AutoplaceFields( screen(), AUTOPLACE_AUTO );

        hideGround( placed );

        commit.Added( placed, screen() );
        joinAt( commit, placed->GetConnectionPoints() );
        push( commit, wxS( "poner " ) + placed->GetRef( &current ) );
        light( placed );
        return describe( placed );
    }

    /// Las que el símbolo ya da por sin conexión, muchas escondidas, no necesitan X.
    static bool isFree( const SCH_PIN* aPin )
    {
        return aPin->GetType() == ELECTRICAL_PINTYPE::PT_NC;
    }

    /// La X de «sin conectar» que hay justo ahí.
    SCH_ITEM* crossAt( const VECTOR2I& aPoint ) const
    {
        for( SCH_ITEM* item : screen()->Items().Overlapping( SCH_NO_CONNECT_T, aPoint ) )
        {
            if( item->GetPosition() == aPoint && !item->HasFlag( STRUCT_DELETED ) )
                return item;
        }

        return nullptr;
    }

    /// Donde se une algo, la X ya no vale.
    void uncross( SCH_COMMIT& aCommit, const std::vector<VECTOR2I>& aPoints )
    {
        for( const VECTOR2I& p : aPoints )
        {
            if( SCH_ITEM* cross = crossAt( p ) )
            {
                cross->SetFlags( STRUCT_DELETED );
                aCommit.Remove( cross, screen() );
            }
        }
    }

    /// Marca con una X una patilla que no se usa.
    json addNoConnect( const json& aOrder )
    {
        SCH_ITEM*      item = target( aOrder );
        const wxString num = S( aOrder, "num" );
        SCH_PIN*       pin = nullptr;

        if( item->Type() == SCH_SYMBOL_T )
        {
            for( SCH_PIN* one : static_cast<SCH_SYMBOL*>( item )->GetPins( &m_path ) )
            {
                if( one->GetNumber() == num )
                    pin = one;
            }
        }

        if( !pin )
            throw ORDER_ERROR{ wxS( "Esa patilla no existe." ) };

        if( !isFree( pin ) && !crossAt( pin->GetPosition() ) )
        {
            SCH_NO_CONNECT* cross = new SCH_NO_CONNECT( pin->GetPosition() );
            cross->SetParent( screen() );
            SCH_COMMIT commit( m_frame->GetToolManager() );
            m_frame->AddToScreen( cross, screen() );
            commit.Added( cross, screen() );
            push( commit, wxS( "sin conectar" ) );
        }

        light( item );
        return json::object();
    }

    json addWire( const json& aOrder )
    {
        const std::vector<VECTOR2I> points = pointsOf( aOrder );

        if( points.size() < 2 )
            throw ORDER_ERROR{ wxS( "Un cable necesita dos puntos distintos." ) };

        if( visible() && !drawingWire() )
            canvasView()->ClearPreview();

        SCH_COMMIT            commit( m_frame->GetToolManager() );
        std::vector<VECTOR2I> ends = points;
        const std::vector<VECTOR2I> connections = screen()->GetConnections();
        std::vector<SCH_LINE*> lines;

        for( size_t i = 1; i < points.size(); ++i )
        {
            SCH_LINE* line = new SCH_LINE( points[i - 1], LAYER_WIRE );
            line->SetEndPoint( points[i] );
            line->SetParent( screen() );
            m_frame->AddToScreen( line, screen() );
            commit.Added( line, screen() );
            lines.push_back( line );

            for( const VECTOR2I& p : connections )
            {
                if( IsPointOnSegment( points[i - 1], points[i], p ) )
                    ends.push_back( p );
            }
        }

        joinAt( commit, ends );
        uncross( commit, points );

        // El último tramo queda iluminado; al recalcular, KiCad puede unirlo con otro.
        const KIID last = lines.back()->m_Uuid;
        push( commit, wxS( "cable" ) );

        if( SCH_ITEM* item = find( last ) )
            light( item );

        return json::object();
    }

    /// La altura de las letras de una etiqueta, si la orden la dice (mm).
    void sizeOf( SCH_LABEL_BASE* aLabel, const json& aOrder )
    {
        if( const double size = N( aOrder, "size", 0.0 ); size > 0.0 )
            aLabel->SetTextSize( Iu( size, size ) );
    }

    json addLabel( const json& aOrder )
    {
        const VECTOR2I pos = Iu( N( aOrder, "x" ), N( aOrder, "y" ) );
        const wxString text = S( aOrder, "text" );
        const wxString kind = S( aOrder, "kind", wxS( "local" ) );

        if( text.IsEmpty() )
            throw ORDER_ERROR{ wxS( "La etiqueta no tiene nombre." ) };

        SCH_LABEL_BASE* label = nullptr;

        if( kind == wxS( "global" ) )
            label = new SCH_GLOBALLABEL( pos, text );
        else if( kind == wxS( "hier" ) )
        {
            label = new SCH_HIERLABEL( pos, text );

            // Con la misma flecha que su pin en el cuadro de la hoja de arriba.
            if( SCH_SHEET* own = m_path.Last() )
            {
                for( const SCH_SHEET_PIN* pin : own->GetPins() )
                {
                    if( pin->GetText() == text )
                        label->SetShape( pin->GetShape() );
                }
            }
        }
        else
            label = new SCH_LABEL( pos, text );

        const wxString side = S( aOrder, "side", wxS( "right" ) );
        label->SetParent( screen() );
        sizeOf( label, aOrder );
        label->SetSpinStyle( side == wxS( "left" )   ? SPIN_STYLE::LEFT
                             : side == wxS( "up" )   ? SPIN_STYLE::UP
                             : side == wxS( "down" ) ? SPIN_STYLE::BOTTOM
                                                     : SPIN_STYLE::RIGHT );

        SCH_COMMIT commit( m_frame->GetToolManager() );
        m_frame->AddToScreen( label, screen() );
        commit.Added( label, screen() );
        uncross( commit, { pos } );
        push( commit, wxS( "etiqueta " ) + text );
        light( label );
        return { { "id", U( label->m_Uuid.AsString() ) }, { "box", Box( label->GetBoundingBox() ) } };
    }

    /// Marco punteado con su título: un bloque por función. Sin título, uno de los circuitos de dentro.
    json addBlock( const json& aOrder )
    {
        const wxString title = S( aOrder, "text" );
        const VECTOR2I from = Iu( N( aOrder, "x0" ), N( aOrder, "y0" ) );
        const VECTOR2I to = Iu( N( aOrder, "x1" ), N( aOrder, "y1" ) );

        if( from.x >= to.x || from.y >= to.y )
            throw ORDER_ERROR{ wxS( "El bloque necesita un tamaño." ) };

        SCH_SHAPE* frame = new SCH_SHAPE( SHAPE_T::RECTANGLE, LAYER_NOTES );
        frame->SetParent( screen() );
        frame->SetPosition( from );
        frame->SetEnd( to );
        frame->SetStroke( STROKE_PARAMS( schIUScale.mmToIU( 0.15 ), LINE_STYLE::DASH ) );

        if( title.IsEmpty() )
        {
            SCH_COMMIT commit( m_frame->GetToolManager() );
            m_frame->AddToScreen( frame, screen() );
            commit.Added( frame, screen() );
            push( commit, wxS( "cuadro" ) );
            return { { "ids", json::array( { U( frame->m_Uuid.AsString() ) } ) } };
        }

        SCH_TEXT* text = new SCH_TEXT( from + Iu( 1.5, 1.5 ), title );
        text->SetParent( screen() );
        text->SetTextSize( Iu( 1.8, 1.8 ) );
        text->SetBold( true );
        text->SetHorizJustify( GR_TEXT_H_ALIGN_LEFT );
        text->SetVertJustify( GR_TEXT_V_ALIGN_TOP );

        SCH_COMMIT commit( m_frame->GetToolManager() );

        for( SCH_ITEM* item : std::initializer_list<SCH_ITEM*>{ frame, text } )
        {
            m_frame->AddToScreen( item, screen() );
            commit.Added( item, screen() );
        }

        push( commit, wxS( "bloque " ) + title );
        return { { "ids", json::array( { U( frame->m_Uuid.AsString() ), U( text->m_Uuid.AsString() ) } ) } };
    }

    /// Cambia el tamaño de la hoja, como en «Ajustes de página» de KiCad.
    json page( const json& aOrder )
    {
        PAGE_INFO info;

        if( !info.SetType( S( aOrder, "size" ), false ) )
            throw ORDER_ERROR{ wxS( "Ese tamaño de hoja no existe." ) };

        if( !visible() )
        {
            screen()->SetPageSettings( info );
            screen()->SetContentModified();
            m_frame->OnModify();
            return { { "page", json::array( { info.GetWidthMM(), info.GetHeightMM() } ) } };
        }

        PICKED_ITEMS_LIST undoCmd;
        undoCmd.PushItem( ITEM_PICKER( screen(), new DS_PROXY_UNDO_ITEM( m_frame ),
                                       UNDO_REDO::PAGESETTINGS ) );
        undoCmd.SetDescription( wxS( "Trace: hoja " ) + S( aOrder, "size" ) );
        m_frame->SaveCopyInUndoList( undoCmd, UNDO_REDO::PAGESETTINGS, false );

        m_frame->SetPageSettings( info );
        m_frame->GetCanvas()->DisplaySheet( screen() );
        m_frame->GetCanvas()->Refresh();
        m_frame->OnModify();
        return { { "page", json::array( { info.GetWidthMM(), info.GetHeightMM() } ) } };
    }

    /// Pasa a dibujar en otra hoja del proyecto; «/» es la principal. La que se ve la elige solo la
    /// persona: en cuál está la IA se enseña en el panel de jerarquía.
    json open( const wxString& aName )
    {
        SCH_SHEET_LIST sheets = m_frame->Schematic().Hierarchy();
        SCH_SHEET_PATH* found = nullptr;

        for( SCH_SHEET_PATH& path : sheets )
        {
            const wxString human = path.PathHumanReadable();

            if( human == aName || ( human != wxS( "/" ) && path.Last()->GetName().CmpNoCase( aName ) == 0 ) )
            {
                found = &path;
                break;
            }
        }

        if( !found )
            throw ORDER_ERROR{ wxString::Format( wxS( "No hay ninguna hoja «%s»." ), aName ) };

        if( !( *found == m_path ) )
            unlight();

        m_path = *found;
        m_sheet = m_path.Path();
        m_frame->SetAssistantSheet( m_sheet );

        return { { "sheet", U( m_path.PathHumanReadable() ) } };
    }

    /// Un nombre de archivo sencillo y libre para la hoja, junto a la que está abierta.
    wxFileName newSheetFile( const wxString& aName ) const
    {
        wxFileName here( m_frame->Prj().AbsolutePath( screen()->GetFileName() ) );

        if( here.GetFullName().IsEmpty() || !here.IsAbsolute() )
            throw ORDER_ERROR{ wxS( "Guarda el esquemático una primera vez." ) };

        const wxString from = wxString::FromUTF8( "áéíóúüñÁÉÍÓÚÜÑ" ), to = wxS( "aeiouunAEIOUUN" );
        wxString       base;

        for( const wxUniChar c : aName )
        {
            const int k = from.Find( c );
            const wxUniChar one = k == wxNOT_FOUND ? c : to[k];

            if( one.IsAscii() && wxIsalnum( one ) )
                base += one;
            else if( !base.IsEmpty() && !base.EndsWith( wxS( "_" ) ) )
                base += '_';
        }

        while( base.EndsWith( wxS( "_" ) ) )
            base.RemoveLast();

        if( base.IsEmpty() )
            base = wxS( "Hoja" );

        for( int n = 1;; ++n )
        {
            wxFileName file( here.GetPath(), n == 1 ? base : wxString::Format( wxS( "%s_%d" ), base, n ),
                             wxS( "kicad_sch" ) );
            SCH_SCREEN* used = nullptr;

            if( !file.FileExists() && !m_frame->Schematic().Root().SearchHierarchy( file.GetFullPath(), &used ) )
                return file;
        }
    }

    /// Pone (o cambia) el cuadro de una hoja jerárquica con sus pines. `take`: lo de esta hoja
    /// que pasa a vivir dentro del cuadro nuevo.
    json putSheet( const json& aOrder )
    {
        const wxString name = S( aOrder, "name" );
        const VECTOR2I pos = Iu( N( aOrder, "x" ), N( aOrder, "y" ) );
        const VECTOR2I size = Iu( N( aOrder, "w" ), N( aOrder, "h" ) );

        if( name.IsEmpty() || size.x <= 0 || size.y <= 0 )
            throw ORDER_ERROR{ wxS( "La hoja necesita un nombre y un tamaño." ) };

        SCH_SHEET* sheet = nullptr;

        for( SCH_ITEM* item : screen()->Items().OfType( SCH_SHEET_T ) )
        {
            if( static_cast<SCH_SHEET*>( item )->GetName().CmpNoCase( name ) == 0 )
                sheet = static_cast<SCH_SHEET*>( item );
        }

        SCH_COMMIT commit( m_frame->GetToolManager() );
        const bool isNew = !sheet;
        json       moved = json::object();

        unlight();

        if( isNew )
        {
            const wxFileName file = newSheetFile( name );

            sheet = new SCH_SHEET( m_path.Last(), pos, size );
            sheet->SetParent( screen() );
            sheet->SetName( name );
            sheet->SetFileName( file.GetFullName() );
            sheet->SetBorderWidth( schIUScale.mmToIU( 0.25 ) );
            m_frame->InitSheet( sheet, file.GetFullPath() );
        }
        else
        {
            commit.Modify( sheet, screen() );
            sheet->SetPositionIgnoringPins( pos );
            sheet->Resize( size );
        }

        // El nombre del archivo no le dice nada a quien mira el dibujo.
        sheet->GetField( FIELD_T::SHEET_FILENAME )->SetVisible( false );

        std::vector<SCH_SHEET_PIN*> old = sheet->GetPins();
        std::set<wxString>          names;

        if( auto it = aOrder.find( "pins" ); it != aOrder.end() && it->is_array() )
        {
            for( const json& one : *it )
            {
                const wxString text = S( one, "name" );
                const VECTOR2I at( S( one, "side" ) == wxS( "right" ) ? pos.x + size.x : pos.x,
                                   schIUScale.mmToIU( N( one, "y" ) ) );
                SCH_SHEET_PIN* pin = nullptr;

                for( SCH_SHEET_PIN*& had : old )
                {
                    if( had && had->GetText() == text )
                    {
                        std::swap( pin, had );
                        break;
                    }
                }

                if( !pin )
                {
                    pin = new SCH_SHEET_PIN( sheet, at, text );
                    sheet->AddPin( pin );
                }

                pin->SetSide( at.x == pos.x ? SHEET_SIDE::LEFT : SHEET_SIDE::RIGHT );
                pin->SetTextY( at.y );
                pin->SetShape( TypeOf( S( one, "type" ) ) );
                names.insert( text );
            }
        }

        for( SCH_SHEET_PIN* pin : old )
        {
            if( pin )
                sheet->RemovePin( pin );
        }

        sheet->AutoplaceFields( screen(), AUTOPLACE_AUTO );

        if( isNew )
        {
            take( commit, sheet, aOrder, names, moved );
            m_frame->AddToScreen( sheet, screen() );
            commit.Added( sheet, screen() );
            m_frame->Schematic().RefreshHierarchy();
            numberPages();
        }
        else
        {
            update( sheet );
        }

        push( commit, wxS( "hoja " ) + name );

        if( isNew )
            m_frame->SetSheetNumberAndCount();

        json out = describe( sheet );
        out["moved"] = moved;
        return out;
    }

    /// Las bibliotecas que llegaron con un bloque de otro proyecto.
    void reloadProjectLibraries( const json& aOrder )
    {
        if( aOrder.value( "libraries", false ) )
        {
            Pgm().GetLibraryManager().ReloadTables( LIBRARY_TABLE_SCOPE::PROJECT,
                                                    { LIBRARY_TABLE_TYPE::SYMBOL,
                                                      LIBRARY_TABLE_TYPE::FOOTPRINT } );
        }
    }

    /// Pone en esta hoja lo que trae un archivo, movido (dx, dy), sin preguntar nada. Las
    /// referencias ya vienen sin repetir.
    json paste( const json& aOrder )
    {
        const wxString file = S( aOrder, "file" );
        const VECTOR2I by = Iu( N( aOrder, "dx" ), N( aOrder, "dy" ) );

        if( !wxFileName::FileExists( file ) )
            throw ORDER_ERROR{ wxS( "No está el archivo del bloque." ) };

        reloadProjectLibraries( aOrder );
        unlight();
        clearSelection();

        std::set<const SCH_ITEM*> before;
        SCH_SHEET_PATH            current = m_path;

        for( const SCH_ITEM* item : screen()->Items() )
            before.insert( item );

        if( !m_frame->LoadSheetFromFile( m_path.Last(), &current, file, true, true ) )
            throw ORDER_ERROR{ wxS( "KiCad no pudo leer el bloque." ) };

        std::vector<SCH_ITEM*> fresh;

        for( SCH_ITEM* item : screen()->Items() )
        {
            if( !before.count( item ) )
                fresh.push_back( item );
        }

        SCH_COMMIT       commit( m_frame->GetToolManager() );
        std::set<KIID>   boxes;
        json             ids = json::array();

        for( SCH_ITEM* item : fresh )
        {
            screen()->Remove( item );       // el índice va por posición: se saca, se mueve y se pone
            item->SetParent( screen() );
            item->Move( by );

            if( item->Type() == SCH_SYMBOL_T )
                ownRef( static_cast<SCH_SYMBOL*>( item ), m_path );

            if( item->Type() == SCH_SHEET_T )
                boxes.insert( item->m_Uuid );

            m_frame->AddToScreen( item, screen() );
            commit.Added( item, screen() );
            ids.push_back( U( item->m_Uuid.AsString() ) );
        }

        if( !boxes.empty() )
        {
            m_frame->Schematic().RefreshHierarchy();
            numberPages();

            for( SCH_SHEET_PATH& path : m_frame->Schematic().Hierarchy() )
            {
                bool inside = false;

                for( unsigned i = 0; i < path.size(); ++i )
                    inside |= boxes.count( path.at( i )->m_Uuid ) > 0;

                if( !inside )
                    continue;

                for( SCH_ITEM* item : path.LastScreen()->Items().OfType( SCH_SYMBOL_T ) )
                    ownRef( static_cast<SCH_SYMBOL*>( item ), path );
            }
        }

        push( commit, wxS( "reutilizar un bloque" ) );

        if( !boxes.empty() )
            m_frame->SetSheetNumberAndCount();

        return { { "ids", ids } };
    }

    static void ownRef( SCH_SYMBOL* aSymbol, const SCH_SHEET_PATH& aPath )
    {
        aSymbol->SetRef( &aPath, aSymbol->GetField( FIELD_T::REFERENCE )->GetText() );
    }

    /// La persona eligió un bloque de otro proyecto: queda en el cursor y ella hace clic donde lo
    /// quiere. El archivo de paso se borra al terminar.
    json reuse( const wxString& aFile )
    {
        if( !wxFileName::FileExists( aFile ) )
            throw ORDER_ERROR{ wxS( "No está el archivo del bloque." ) };

        reloadProjectLibraries( { { "libraries", true } } );
        m_reused = aFile;
        m_frame->Raise();
        m_frame->GetCanvas()->SetFocus();
        m_frame->GetToolManager()->PostAction( SCH_ACTIONS::importSheet, &m_reused );
        return json::object();
    }

    /// Da número a las páginas que no lo tienen: la hoja nueva y las que se mudaron dentro de ella.
    /// Sin él, KiCad avisa al abrir de que el archivo está dañado.
    void numberPages()
    {
        SCH_SHEET_LIST pages = m_frame->Schematic().Hierarchy();

        for( SCH_SHEET_PATH& page : pages )
        {
            if( !page.Last()->IsVirtualRootSheet() && page.GetPageNumber().IsEmpty() )
                page.SetPageNumber( pages.GetNextPageNumber() );
        }
    }

    /// Lleva elementos de esta hoja a la de dentro de un cuadro nuevo, en el mismo sitio. Las
    /// etiquetas que se llaman como un pin del cuadro pasan a ser las de ese pin.
    void take( SCH_COMMIT& aCommit, SCH_SHEET* aSheet, const json& aOrder,
               const std::set<wxString>& aNames, json& aMoved )
    {
        auto it = aOrder.find( "take" );

        if( it == aOrder.end() || !it->is_array() || it->empty() )
            return;

        SCH_SCREEN*    inside = aSheet->GetScreen();
        SCH_SHEET_PATH current = m_path;
        SCH_SHEET_PATH path = current;
        path.push_back( aSheet );

        clearSelection();
        inside->SetPageSettings( screen()->GetPageSettings() );

        for( const json& one : *it )
        {
            SCH_ITEM* item = one.is_string() ? find( KIID( wxString::FromUTF8( one.get<std::string>() ) ) )
                                             : nullptr;

            if( !item || item->Type() == SCH_SHEET_T )
                continue;

            SCH_LABEL_BASE* label = dynamic_cast<SCH_LABEL_BASE*>( item );
            SCH_ITEM*       copy = nullptr;

            if( label && item->Type() != SCH_HIER_LABEL_T && aNames.count( label->GetText() ) )
            {
                SCH_HIERLABEL* port = new SCH_HIERLABEL( label->GetPosition(), label->GetText() );
                port->SetSpinStyle( label->GetSpinStyle() );

                for( const SCH_SHEET_PIN* pin : aSheet->GetPins() )
                {
                    if( pin->GetText() == label->GetText() )
                        port->SetShape( pin->GetShape() );
                }

                copy = port;
            }
            else
            {
                copy = item->Duplicate( false );
            }

            copy->SetParent( inside );

            if( copy->Type() == SCH_SYMBOL_T )
            {
                static_cast<SCH_SYMBOL*>( copy )->SetRef(
                        &path, static_cast<SCH_SYMBOL*>( item )->GetRef( &current ) );
            }

            inside->Append( copy );
            aMoved[U( item->m_Uuid.AsString() )] = U( copy->m_Uuid.AsString() );
            item->SetFlags( STRUCT_DELETED );
            aCommit.Remove( item, screen() );
        }
    }

    json edit( const json& aOrder )
    {
        SCH_ITEM*  item = target( aOrder );
        SCH_COMMIT commit( m_frame->GetToolManager() );
        commit.Modify( item, screen() );

        if( item->Type() != SCH_SYMBOL_T )
        {
            SCH_LABEL_BASE* label = dynamic_cast<SCH_LABEL_BASE*>( item );

            if( !label || ( S( aOrder, "text" ).IsEmpty() && !Has( aOrder, "size" ) ) )
                throw ORDER_ERROR{ wxS( "Eso no se puede editar." ) };

            if( !S( aOrder, "text" ).IsEmpty() )
                label->SetText( S( aOrder, "text" ) );

            sizeOf( label, aOrder );
            push( commit, wxS( "cambiar etiqueta" ) );
            light( item );
            return json::object();
        }

        SCH_SYMBOL* symbol = static_cast<SCH_SYMBOL*>( item );
        const bool  moved = Has( aOrder, "x" ) || Has( aOrder, "rot" ) || Has( aOrder, "mirror" );

        // Las X de sus patillas van con ella.
        std::vector<std::pair<wxString, SCH_ITEM*>> crosses;

        for( SCH_PIN* pin : moved ? symbol->GetPins( &m_path ) : std::vector<SCH_PIN*>() )
        {
            if( SCH_ITEM* cross = crossAt( pin->GetPosition() ) )
            {
                commit.Modify( cross, screen() );
                crosses.emplace_back( pin->GetNumber(), cross );
            }
        }

        if( Has( aOrder, "x" ) && Has( aOrder, "y" ) )
            symbol->SetPosition( Iu( N( aOrder, "x" ), N( aOrder, "y" ) ) );

        turn( symbol, aOrder );

        for( const auto& [num, cross] : crosses )
        {
            for( SCH_PIN* pin : symbol->GetPins( &m_path ) )
            {
                if( pin->GetNumber() == num )
                    cross->SetPosition( pin->GetPosition() );
            }

            screen()->Update( cross );
        }

        setFields( symbol, aOrder );

        if( Has( aOrder, "new_ref" ) )
            setField( symbol, wxS( "Reference" ), S( aOrder, "new_ref" ) );

        if( moved )
        {
            // Al trasladarla, sus letras van con ella; solo al girarla hay que buscarles otro sitio.
            if( Has( aOrder, "rot" ) || Has( aOrder, "mirror" ) )
                symbol->AutoplaceFields( screen(), AUTOPLACE_AUTO );

            joinAt( commit, symbol->GetConnectionPoints() );
        }

        putNames( symbol, aOrder );
        update( symbol );
        push( commit, wxS( "cambiar " ) + symbol->GetRef( &m_path ) );
        light( symbol );
        return describe( symbol );
    }

    json remove( const json& aOrder )
    {
        std::vector<SCH_ITEM*> items;

        auto add = [&items]( SCH_ITEM* aItem )
        {
            if( aItem && std::find( items.begin(), items.end(), aItem ) == items.end() )
                items.push_back( aItem );
        };

        for( const char* key : { "ids", "refs" } )
        {
            auto it = aOrder.find( key );

            if( it == aOrder.end() || !it->is_array() )
                continue;

            for( const json& one : *it )
            {
                if( !one.is_string() )
                    continue;

                const wxString name = wxString::FromUTF8( one.get<std::string>() );

                if( std::string( key ) == "ids" )
                {
                    add( find( KIID( name ) ) );
                }
                else
                {
                    const std::vector<SCH_SYMBOL*> found = symbolsCalled( name );

                    if( found.empty() )
                        throw ORDER_ERROR{ wxString::Format( wxS( "En esta hoja no está %s." ), name ) };

                    for( SCH_SYMBOL* symbol : found )
                        add( symbol );
                }
            }
        }

        // Con la pieza se van las X de sus patillas.
        for( SCH_ITEM* item : std::vector<SCH_ITEM*>( items ) )
        {
            if( item->Type() == SCH_SYMBOL_T )
            {
                for( const VECTOR2I& p : item->GetConnectionPoints() )
                    add( crossAt( p ) );
            }
        }

        if( items.empty() )
            return { { "removed", 0 } };

        unlight();
        clearSelection();

        SCH_COMMIT            commit( m_frame->GetToolManager() );
        std::vector<VECTOR2I> points;

        for( SCH_ITEM* item : items )
        {
            const std::vector<VECTOR2I> own = item->GetConnectionPoints();
            points.insert( points.end(), own.begin(), own.end() );
            item->SetFlags( STRUCT_DELETED );
            commit.Remove( item, screen() );
        }

        // Los puntos de unión que se quedan sin motivo se van también.
        std::set<SCH_ITEM*> gone( items.begin(), items.end() );

        for( const VECTOR2I& p : points )
        {
            SCH_ITEM* junction = screen()->GetItem( p, 0, SCH_JUNCTION_T );

            if( junction && gone.insert( junction ).second && !screen()->IsExplicitJunction( p ) )
            {
                // SCH_EDIT_FRAME::DeleteJunction lo quitaría de la hoja que se ve, no de esta.
                junction->SetFlags( STRUCT_DELETED );
                commit.Remove( junction, screen() );
            }
        }

        push( commit, wxS( "borrar" ) );
        return { { "removed", items.size() } };
    }

    /// Da de alta (o vuelve a leer) la biblioteca de piezas que creó la IA.
    json library( const json& aOrder )
    {
        const wxString   name = S( aOrder, "name" );
        LIBRARY_MANAGER& manager = Pgm().GetLibraryManager();

        for( const auto& [type, path] :
             { std::pair{ LIBRARY_TABLE_TYPE::SYMBOL, wxFileName( S( aOrder, "symbols" ) ) },
               std::pair{ LIBRARY_TABLE_TYPE::FOOTPRINT, wxFileName( S( aOrder, "footprints" ) ) } } )
        {
            if( name.IsEmpty() || !( path.FileExists() || path.DirExists() ) )
                continue;

            wxString error;

            if( !EnsureRemoteLibraryEntry( type, path, name, true, true, error ) )
                throw ORDER_ERROR{ error };

            manager.ReloadLibraryEntry( type, name, LIBRARY_TABLE_SCOPE::GLOBAL );
            manager.LoadLibraryEntry( type, name );
        }

        return json::object();
    }

    json undo( int aSteps )
    {
        unlight();
        int                  done = 0;
        const SCH_SHEET_PATH theirs = m_frame->GetCurrentSheet();

        // Solo lo que hizo la IA: un paso de la persona no se toca.
        while( done < aSteps && m_frame->StepHistory( false, true ) )
            ++done;

        // Deshacer un tamaño de página lleva la vista a su hoja: la persona se queda en la suya.
        if( !( m_frame->GetCurrentSheet() == theirs ) )
        {
            for( SCH_SHEET_PATH& path : m_frame->Schematic().Hierarchy() )
            {
                if( path == theirs )
                {
                    m_frame->GetToolManager()->RunAction<SCH_SHEET_PATH*>( SCH_ACTIONS::changeSheet, &path );
                    break;
                }
            }
        }

        return { { "undone", done } };
    }

    SCH_EDIT_FRAME*         m_frame;
    std::shared_ptr<PERSON> m_person;
    std::shared_ptr<WORK>   m_work;
    std::unique_ptr<GLIDE>  m_glide;
    bool                    m_follow = true;  ///< la vista va detrás de la IA
    KIID_PATH               m_shown;          ///< la hoja donde la vista siguió a la IA por última vez
    KIID_PATH               m_sheet;          ///< la hoja de la IA; vacía, la que se ve
    wxString                m_reused;         ///< el bloque que la persona está colocando
    SCH_SHEET_PATH          m_path;           ///< esa hoja, buscada en cada orden
    std::vector<KIID> m_lit; ///< lo último que tocó la IA, iluminado
};


DRAWER MakeSchDrawer( EDA_BASE_FRAME* aFrame )
{
    SCH_EDIT_FRAME* frame = dynamic_cast<SCH_EDIT_FRAME*>( aFrame );

    if( !frame )
        return nullptr;

    auto hands = std::make_shared<SCH_HANDS>( frame );

    return [hands]( const json& aOrder ) -> json
    {
        try
        {
            json out = hands->Do( aOrder );
            hands->Worked( aOrder, out );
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


const bool g_registered = RegisterDrawer( wxS( "eeschema" ), &MakeSchDrawer );

} // namespace

} // namespace AI_DOCK
