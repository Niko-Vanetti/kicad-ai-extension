/*
 * KiCad AI - paneles nativos de IA para KiCad
 * Copyright (C) 2026 Niko Vanetti y colaboradores
 * SPDX-License-Identifier: GPL-3.0-or-later
 */

/**
 * @file ai_sch_viewer.cpp
 * El lienzo del editor de esquemas, para mirar (ver ai_live_canvas.h).
 */

#include "ai_live_hand.h"

#include <memory>

#include <drawing_sheet/ds_data_model.h>
#include <eeschema_settings.h>
#include <gal_display_options_common.h>
#include <locale_io.h>
#include <pgm_base.h>
#include <project/project_file.h>
#include <sch_edit_frame.h>
#include <sch_io/sch_io.h>
#include <sch_io/sch_io_mgr.h>
#include <sch_painter.h>
#include <sch_preview_panel.h>
#include <sch_screen.h>
#include <sch_sheet.h>
#include <sch_sheet_path.h>
#include <sch_symbol.h>
#include <sch_view.h>
#include <schematic.h>
#include <schematic_settings.h>
#include <settings/color_settings.h>
#include <settings/common_settings.h>
#include <settings/settings_manager.h>
#include <tool/actions.h>
#include <tool/tool_manager.h>
#include <tools/sch_actions.h>
#include <view/view_controls.h>
#include <wx/weakref.h>
#include <wx/log.h>
#include <zoom_defines.h>

namespace AI_DOCK
{

namespace
{

class SHEET_CANVAS : public LIVE_CANVAS
{
public:
    explicit SHEET_CANVAS( wxWindow* aParent );
    ~SHEET_CANVAS() override;

    bool Open( const LIVE_SOURCE& aFrom, bool aKeep ) override;
    void Fit() override;
    void Zoom( bool aIn ) override;
    void Lead( wxWindow* aEditor, const LIVE_SOURCE* aGo ) override;
    std::vector<wxString> Where() const override;

private:
    bool            read( const LIVE_SOURCE& aFrom );
    void            dress();                             ///< los colores y ajustes de la persona
    SCH_SHEET*      sheetAt( const VECTOR2D& aAt ) const;
    SCH_SYMBOL*     symbolAt( const VECTOR2D& aAt ) const;
    void            choose( SCH_SYMBOL* aSymbol );
    KIGFX::SCH_VIEW& view() { return *static_cast<KIGFX::SCH_VIEW*>( m_panel->GetView() ); }

    GAL_DISPLAY_OPTIONS_IMPL          m_options;
    SCH_PREVIEW_PANEL*                m_panel;
    std::unique_ptr<SETTINGS_MANAGER> m_projects;       ///< aparte de los que tiene abiertos KiCad
    std::unique_ptr<SCHEMATIC>        m_schematic;
    LIVE_SOURCE                       m_from;
    SCH_SHEET_PATH                    m_sheet;
    SCH_SYMBOL*                       m_chosen = nullptr;
    BOX2I                             m_box;
    std::unique_ptr<LIVE_HAND>        m_hand;
    wxWeakRef<SCH_EDIT_FRAME>         m_editor;         ///< el que se usa aquí mismo para editar
};


/// La hoja a la que se llega de cuadro en cuadro, por el nombre con el que se ven.
SCH_SHEET_PATH SheetAt( const SCHEMATIC& aSchematic, const std::vector<wxString>& aPath )
{
    for( const SCH_SHEET_PATH& sheet : aSchematic.Hierarchy() )
    {
        const size_t skip = sheet.size() - std::min( sheet.size(), aPath.size() );
        bool         match = skip == 1 || ( aPath.empty() && sheet.size() == 1 );

        for( size_t i = 0; match && i < aPath.size(); ++i )
            match = sheet.GetSheet( skip + i )->GetName() == aPath[i];

        if( match )
            return sheet;
    }

    return aSchematic.Hierarchy().at( 0 );
}


SHEET_CANVAS::SHEET_CANVAS( wxWindow* aParent ) :
        LIVE_CANVAS( aParent, wxID_ANY )
{
    EESCHEMA_SETTINGS* cfg = GetAppSettings<EESCHEMA_SETTINGS>( "eeschema" );
    COMMON_SETTINGS*   common = Pgm().GetCommonSettings();
    m_options.ReadConfig( *common, cfg->m_Window, this );
    m_options.m_forceDisplayCursor = false;

    m_panel = new SCH_PREVIEW_PANEL( this, wxID_ANY, wxPoint( 0, 0 ), GetClientSize(), m_options,
                                     static_cast<EDA_DRAW_PANEL_GAL::GAL_TYPE>( common->m_Graphics.canvas_type ) );
    m_panel->SetStealsFocus( false );
    m_panel->ShowScrollbars( wxSHOW_SB_NEVER, wxSHOW_SB_NEVER );
    m_panel->GetView()->SetScaleLimits( ZOOM_MAX_LIMIT_EESCHEMA, ZOOM_MIN_LIMIT_EESCHEMA );
    dress();

    m_hand = std::make_unique<LIVE_HAND>(
            this, m_panel, [this]( const VECTOR2D& aAt ) { return sheetAt( aAt ) || symbolAt( aAt ); },
            [this]( const VECTOR2D& aAt )
            {
                if( SCH_SHEET* sheet = sheetAt( aAt ); sheet && OnSheet )
                    CallAfter( [this, name = sheet->GetName()]() { OnSheet( name ); } );
                else
                    choose( symbolAt( aAt ) );
            } );

    m_panel->Bind( wxEVT_MOUSEWHEEL,
                   [this]( wxMouseEvent& e )
                   {
                       m_hand->m_moved = true;
                       e.Skip();
                   } );
    Bind( wxEVT_SIZE,
          [this]( wxSizeEvent& e )
          {
              e.Skip();
              m_panel->SetSize( GetClientSize() );

              if( !m_hand->m_moved )
                  Fit();
          } );
}


SHEET_CANVAS::~SHEET_CANVAS()
{
    // El dibujo apunta a los elementos del esquema, y el esquema a su proyecto.
    view().Cleanup();
    m_schematic.reset();
    m_projects.reset();
}


void SHEET_CANVAS::dress()
{
    EESCHEMA_SETTINGS*   cfg = GetAppSettings<EESCHEMA_SETTINGS>( "eeschema" );
    SCH_RENDER_SETTINGS* look = m_panel->GetRenderSettings();

    if( COLOR_SETTINGS* colors = ::GetColorSettings( cfg->m_ColorTheme ) )
        look->LoadColors( colors );

    look->m_ShowPinNumbers = true;
    look->m_ShowPinsElectricalType = false;
    look->m_ShowHiddenPins = false;
    look->m_ShowHiddenFields = false;
    look->m_ShowPinAltIcons = false;

    if( m_schematic )
    {
        const SCHEMATIC_SETTINGS& page = m_schematic->Settings();
        look->SetDefaultPenWidth( page.m_DefaultLineWidth );
        look->m_LabelSizeRatio = page.m_LabelSizeRatio;
        look->m_TextOffsetRatio = page.m_TextOffsetRatio;
        look->m_PinSymbolSize = page.m_PinSymbolSize;
        look->SetDashLengthRatio( page.m_DashedLineDashRatio );
        look->SetGapLengthRatio( page.m_DashedLineGapRatio );
    }

    KIGFX::GAL* gal = m_panel->GetGAL();
    gal->SetClearColor( look->GetBackgroundColor() );
    gal->SetGridColor( look->GetLayerColor( LAYER_SCHEMATIC_GRID ) );
    gal->SetGridVisibility( cfg->m_Window.grid.show );
    gal->SetAxesEnabled( false );
    m_panel->GetViewControls()->LoadSettings();
}


bool SHEET_CANVAS::read( const LIVE_SOURCE& aFrom )
{
    wxLogNull quiet;
    LOCALE_IO numbers;

    m_chosen = nullptr;
    view().Cleanup();
    m_sheet.clear();

    auto projects = std::make_unique<SETTINGS_MANAGER>();
    projects->LoadProject( aFrom.settings, false );
    PROJECT* project = projects->GetProject( aFrom.settings );

    if( !project )
        return false;

    if( m_schematic )
    {
        m_schematic->Reset();
        m_schematic->SetProject( project );
    }
    else
    {
        m_schematic = std::make_unique<SCHEMATIC>( project );
    }

    m_projects = std::move( projects );
    m_schematic->CreateDefaultScreens();

    try
    {
        IO_RELEASER<SCH_IO> reader( SCH_IO_MGR::FindPlugin( SCH_IO_MGR::SCH_KICAD ) );
        SCH_SHEET*          root = reader->LoadSchematicFile( aFrom.file, m_schematic.get() );

        if( !root )
            return false;

        m_schematic->SetTopLevelSheets( { root } );
    }
    catch( ... )
    {
        return false;
    }

    SCH_SHEET_LIST sheets = m_schematic->BuildSheetListSortedByPageNumbers();
    SCH_SCREENS    screens( m_schematic->Root() );

    for( SCH_SCREEN* screen = screens.GetFirst(); screen; screen = screens.GetNext() )
        screen->UpdateLocalLibSymbolLinks();

    if( m_schematic->RootScreen()->GetFileFormatVersionAtLoad() < 20221002 )
        sheets.UpdateSymbolInstanceData( m_schematic->RootScreen()->GetSymbolInstances() );

    sheets.UpdateSheetInstanceData( m_schematic->RootScreen()->GetSheetInstances() );
    sheets.AnnotatePowerSymbols();

    if( sheets.AllSheetPageNumbersEmpty() )
        sheets.SetInitialPageNumbers();

    m_schematic->SetSheetNumberAndCount();

    for( SCH_SHEET_PATH& sheet : sheets )
    {
        sheet.UpdateAllScreenReferences();
        sheet.LastScreen()->TestDanglingEnds( nullptr, nullptr );
    }

    // El cajetín lo comparten los editores: solo se pone si nadie puso el suyo.
    if( DS_DATA_MODEL& page = DS_DATA_MODEL::GetTheInstance(); !page.GetCount() )
    {
        wxString said;
        page.LoadDrawingSheet( wxEmptyString, &said );
    }

    return true;
}


bool SHEET_CANVAS::Open( const LIVE_SOURCE& aFrom, bool aKeep )
{
    const bool same = m_schematic && aFrom.file == m_from.file && aFrom.stamp == m_from.stamp;
    m_from = aFrom;

    if( !same && !read( aFrom ) )
    {
        m_from = {};
        m_panel->Refresh( true, nullptr );
        return false;
    }

    m_chosen = nullptr;
    m_sheet = SheetAt( *m_schematic, aFrom.path );

    m_schematic->SetCurrentSheet( m_sheet );
    m_sheet.UpdateAllScreenReferences();
    static_cast<KIGFX::SCH_PAINTER*>( view().GetPainter() )->SetSchematic( m_schematic.get() );
    dress();
    view().Cleanup();
    view().DisplaySheet( m_sheet.LastScreen() );

    BOX2I box;

    for( SCH_ITEM* item : m_sheet.LastScreen()->Items() )
        box.Merge( item->GetBoundingBox() );

    m_box = box;

    if( !aKeep )
        Fit();

    view().UpdateAllItems( KIGFX::ALL );
    m_panel->ForceRefresh();
    return true;
}


void SHEET_CANVAS::Lead( wxWindow* aEditor, const LIVE_SOURCE* aGo )
{
    // Se sigue mirando el mismo sitio, al entrar y al salir.
    auto look = []( EDA_DRAW_PANEL_GAL* aFrom, EDA_DRAW_PANEL_GAL* aTo )
    {
        aTo->GetView()->SetScale( aFrom->GetView()->GetScale() );
        aTo->GetView()->SetCenter( aFrom->GetView()->GetCenter() );
    };

    SCH_EDIT_FRAME* before = m_editor;
    m_editor = dynamic_cast<SCH_EDIT_FRAME*>( aEditor );

    if( !m_editor )
    {
        if( before )
        {
            look( before->GetCanvas(), m_panel );
            m_hand->m_moved = true;
        }

        return;
    }

    if( aGo )
    {
        SCH_SHEET_PATH to = SheetAt( m_editor->Schematic(), aGo->path );

        if( to != m_editor->GetCurrentSheet() )
        {
            m_editor->GetToolManager()->RunAction<SCH_SHEET_PATH*>( SCH_ACTIONS::changeSheet, &to );

            if( before )
                m_editor->GetToolManager()->RunAction( ACTIONS::zoomFitObjects );
        }
    }

    if( !before )
    {
        choose( nullptr );
        look( m_panel, m_editor->GetCanvas() );
        m_editor->GetCanvas()->Refresh();
    }
}


std::vector<wxString> SHEET_CANVAS::Where() const
{
    std::vector<wxString> out;

    if( m_editor )
    {
        const SCH_SHEET_PATH& at = m_editor->GetCurrentSheet();

        for( size_t i = 1; i < at.size(); ++i )
            out.push_back( at.GetSheet( i )->GetName() );
    }

    return out;
}


void SHEET_CANVAS::Fit()
{
    if( m_editor )
    {
        m_editor->GetToolManager()->RunAction( ACTIONS::zoomFitObjects );
        return;
    }

    m_hand->m_moved = false;
    BOX2I box = m_box;

    // Sin nada dibujado, la hoja.
    if( ( box.GetWidth() <= 0 || box.GetHeight() <= 0 ) && !m_sheet.empty() )
        box = BOX2I( VECTOR2I( 0, 0 ), m_sheet.LastScreen()->GetPageSettings().GetSizeIU( schIUScale.IU_PER_MILS ) );

    ShowBox( m_panel, box );
}


void SHEET_CANVAS::Zoom( bool aIn )
{
    if( m_editor )
    {
        m_editor->GetToolManager()->RunAction( aIn ? ACTIONS::zoomInCenter : ACTIONS::zoomOutCenter );
        return;
    }

    m_hand->m_moved = true;
    view().SetScale( view().GetScale() * ( aIn ? 1.4 : 1 / 1.4 ) );
    m_panel->Refresh( true, nullptr );
}


SCH_SHEET* SHEET_CANVAS::sheetAt( const VECTOR2D& aAt ) const
{
    if( !m_sheet.empty() )
    {
        for( SCH_ITEM* item : m_sheet.LastScreen()->Items().OfType( SCH_SHEET_T ) )
        {
            if( static_cast<SCH_SHEET*>( item )->GetBodyBoundingBox().Contains( VECTOR2I( aAt ) ) )
                return static_cast<SCH_SHEET*>( item );
        }
    }

    return nullptr;
}


SCH_SYMBOL* SHEET_CANVAS::symbolAt( const VECTOR2D& aAt ) const
{
    SCH_SYMBOL* best = nullptr;
    double      least = 0;

    if( m_sheet.empty() )
        return nullptr;

    // La más pequeña de las que hay debajo.
    for( SCH_ITEM* item : m_sheet.LastScreen()->Items().OfType( SCH_SYMBOL_T ) )
    {
        SCH_SYMBOL* symbol = static_cast<SCH_SYMBOL*>( item );
        const BOX2I box = symbol->GetBodyAndPinsBoundingBox();
        const double size = double( box.GetWidth() ) * box.GetHeight();

        if( box.Contains( VECTOR2I( aAt ) ) && !symbol->IsPower() && ( !best || size < least ) )
        {
            best = symbol;
            least = size;
        }
    }

    return best;
}


void SHEET_CANVAS::choose( SCH_SYMBOL* aSymbol )
{
    if( m_chosen )
    {
        m_chosen->ClearSelected();
        view().Update( m_chosen, KIGFX::REPAINT );
    }

    m_chosen = aSymbol;

    if( aSymbol )
    {
        aSymbol->SetSelected();
        view().Update( aSymbol, KIGFX::REPAINT );
    }

    m_panel->Refresh( true, nullptr );

    if( !OnPart )
        return;

    if( !aSymbol )
    {
        OnPart( nullptr );
        return;
    }

    const LIVE_PART part{ aSymbol->GetRef( &m_sheet, true ), aSymbol->GetValue( true, &m_sheet, false ), aSymbol->GetDescription() };
    OnPart( &part );
}

} // namespace


LIVE_CANVAS* NewSheetCanvas( wxWindow* aParent )
{
    return new SHEET_CANVAS( aParent );
}

} // namespace AI_DOCK
