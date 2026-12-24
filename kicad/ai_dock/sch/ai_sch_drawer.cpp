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
 * momento, recalcula las redes y se deshace con Ctrl+Z. No guarda el archivo.
 */

#include <ai_canvas_ops.h>

#include <algorithm>
#include <cmath>
#include <memory>
#include <optional>
#include <set>
#include <vector>

#include <base_units.h>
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
#include <sch_pin.h>
#include <sch_screen.h>
#include <sch_shape.h>
#include <sch_sheet.h>
#include <sch_sheet_path.h>
#include <sch_symbol.h>
#include <sch_text.h>
#include <schematic.h>
#include <tool/actions.h>
#include <tool/tool_manager.h>
#include <tools/sch_line_wire_bus_tool.h>
#include <trigo.h>
#include <view/view.h>

#include <wx/dialog.h>
#include <wx/filename.h>
#include <wx/toplevel.h>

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


class SCH_HANDS
{
public:
    explicit SCH_HANDS( SCH_EDIT_FRAME* aFrame ) : m_frame( aFrame ) {}

    json Do( const json& aOrder )
    {
        const std::string op = aOrder.value( "op", "" );

        if( op == "state" )
            return state();

        if( op == "snapshot" )
            return snapshot( S( aOrder, "dir" ) );

        checkFree();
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
    SCH_SCREEN* screen() const { return m_frame->GetScreen(); }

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

    /// No se toca nada mientras la persona mueve, dibuja o tiene un diálogo abierto.
    void checkFree() const
    {
        for( wxWindow* window : wxTopLevelWindows )
        {
            wxDialog* dialog = dynamic_cast<wxDialog*>( window );

            if( dialog && dialog->IsModal() )
                throw ORDER_ERROR{ wxS( "Hay un diálogo de KiCad abierto." ), true };
        }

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
        const SCH_SHEET_PATH& sheet = m_frame->GetCurrentSheet();
        json                  pins = json::array();
        json                  fields = json::object();
        json                  texts = json::array();

        for( SCH_PIN* pin : aSymbol->GetPins( &sheet ) )
        {
            SCH_CONNECTION* conn = pin->Connection( &sheet );

            pins.push_back( { { "num", U( pin->GetNumber() ) },
                              { "name", U( pin->GetShownName() ) },
                              { "at", Point( pin->GetPosition() ) },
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
                 { "pins", pins } };
    }

    json state() const
    {
        const SCH_SHEET_PATH& sheet = m_frame->GetCurrentSheet();
        json symbols = json::array(), wires = json::array(), labels = json::array();
        json junctions = json::array(), refs = json::array(), others = json::array();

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
                    break;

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

            case SCH_TEXT_T:
            case SCH_TEXTBOX_T:
            case SCH_SHEET_T:
            case SCH_BITMAP_T:
            case SCH_TABLE_T:
                others.push_back( { { "id", id },
                                    { "kind", item->Type() == SCH_SHEET_T  ? "sheet"
                                              : item->Type() == SCH_TEXT_T ? "text"
                                                                           : "other" },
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

            default: break;
            }
        }

        for( const wxString& ref : usedRefs() )
            refs.push_back( U( ref ) );

        const PAGE_INFO& page = screen()->GetPageSettings();

        return { { "file", U( screen()->GetFileName() ) },
                 { "sheet", U( sheet.PathHumanReadable() ) },
                 { "page", json::array( { page.GetWidthMM(), page.GetHeightMM() } ) },
                 { "modified", m_frame->IsContentModified() },
                 { "symbols", symbols },
                 { "wires", wires },
                 { "labels", labels },
                 { "junctions", junctions },
                 { "others", others },
                 { "refs", refs } };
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
        canvasView()->SetViewport( want );
        m_frame->GetCanvas()->Refresh();
        return { { "moved", true } };
    }

    /// Cable a medio trazar: se ve crecer antes de quedar puesto.
    json ghost( const json& aOrder )
    {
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

            if( symbol->GetRef( &m_frame->GetCurrentSheet() ).CmpNoCase( aRef ) == 0 )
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
        const SCH_SHEET_PATH& sheet = m_frame->GetCurrentSheet();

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
        SCH_SHEET_PATH current = m_frame->GetCurrentSheet();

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
        commit.Added( placed, screen() );
        joinAt( commit, placed->GetConnectionPoints() );
        push( commit, wxS( "poner " ) + placed->GetRef( &current ) );
        light( placed );
        return describe( placed );
    }

    json addWire( const json& aOrder )
    {
        const std::vector<VECTOR2I> points = pointsOf( aOrder );

        if( points.size() < 2 )
            throw ORDER_ERROR{ wxS( "Un cable necesita dos puntos distintos." ) };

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

        // El último tramo queda iluminado; al recalcular, KiCad puede unirlo con otro.
        const KIID last = lines.back()->m_Uuid;
        push( commit, wxS( "cable" ) );

        if( SCH_ITEM* item = find( last ) )
            light( item );

        return json::object();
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
            label = new SCH_HIERLABEL( pos, text );
        else
            label = new SCH_LABEL( pos, text );

        const wxString side = S( aOrder, "side", wxS( "right" ) );
        label->SetParent( screen() );
        label->SetSpinStyle( side == wxS( "left" )   ? SPIN_STYLE::LEFT
                             : side == wxS( "up" )   ? SPIN_STYLE::UP
                             : side == wxS( "down" ) ? SPIN_STYLE::BOTTOM
                                                     : SPIN_STYLE::RIGHT );

        SCH_COMMIT commit( m_frame->GetToolManager() );
        m_frame->AddToScreen( label, screen() );
        commit.Added( label, screen() );
        push( commit, wxS( "etiqueta " ) + text );
        light( label );
        return { { "id", U( label->m_Uuid.AsString() ) }, { "box", Box( label->GetBoundingBox() ) } };
    }

    /// Marco punteado con su título: un bloque por función.
    json addBlock( const json& aOrder )
    {
        const wxString title = S( aOrder, "text" );
        const VECTOR2I from = Iu( N( aOrder, "x0" ), N( aOrder, "y0" ) );
        const VECTOR2I to = Iu( N( aOrder, "x1" ), N( aOrder, "y1" ) );

        if( title.IsEmpty() || from.x >= to.x || from.y >= to.y )
            throw ORDER_ERROR{ wxS( "El bloque necesita un título y un tamaño." ) };

        SCH_SHAPE* frame = new SCH_SHAPE( SHAPE_T::RECTANGLE, LAYER_NOTES );
        frame->SetParent( screen() );
        frame->SetPosition( from );
        frame->SetEnd( to );
        frame->SetStroke( STROKE_PARAMS( schIUScale.mmToIU( 0.15 ), LINE_STYLE::DASH ) );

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

    json edit( const json& aOrder )
    {
        SCH_ITEM*  item = target( aOrder );
        SCH_COMMIT commit( m_frame->GetToolManager() );
        commit.Modify( item, screen() );

        if( item->Type() != SCH_SYMBOL_T )
        {
            SCH_LABEL_BASE* label = dynamic_cast<SCH_LABEL_BASE*>( item );

            if( !label || S( aOrder, "text" ).IsEmpty() )
                throw ORDER_ERROR{ wxS( "Eso no se puede editar." ) };

            label->SetText( S( aOrder, "text" ) );
            push( commit, wxS( "cambiar etiqueta" ) );
            light( item );
            return json::object();
        }

        SCH_SYMBOL* symbol = static_cast<SCH_SYMBOL*>( item );
        const bool  moved = Has( aOrder, "x" ) || Has( aOrder, "rot" ) || Has( aOrder, "mirror" );

        if( Has( aOrder, "x" ) && Has( aOrder, "y" ) )
            symbol->SetPosition( Iu( N( aOrder, "x" ), N( aOrder, "y" ) ) );

        turn( symbol, aOrder );
        setFields( symbol, aOrder );

        if( Has( aOrder, "new_ref" ) )
            setField( symbol, wxS( "Reference" ), S( aOrder, "new_ref" ) );

        if( moved )
        {
            symbol->AutoplaceFields( screen(), AUTOPLACE_AUTO );
            joinAt( commit, symbol->GetConnectionPoints() );
        }

        m_frame->UpdateItem( symbol, false, true );
        push( commit, wxS( "cambiar " ) + symbol->GetRef( &m_frame->GetCurrentSheet() ) );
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

        if( items.empty() )
            return { { "removed", 0 } };

        unlight();
        m_frame->GetToolManager()->RunAction( ACTIONS::selectionClear );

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
                m_frame->DeleteJunction( &commit, junction );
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
        int done = 0;

        for( ; done < aSteps && m_frame->GetUndoCommandCount() > 0; ++done )
        {
            // Solo lo que hizo la IA: un paso de la persona no se toca.
            if( !m_frame->GetUndoActionDescription().StartsWith( wxS( "Trace: " ) ) )
                break;

            m_frame->GetToolManager()->RunAction( ACTIONS::undo );
        }

        return { { "undone", done } };
    }

    SCH_EDIT_FRAME*   m_frame;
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
