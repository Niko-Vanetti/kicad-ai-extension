/*
 * KiCad AI - paneles nativos de IA para KiCad
 * Copyright (C) 2026 Niko Vanetti y colaboradores
 * SPDX-License-Identifier: GPL-3.0-or-later
 */

/**
 * @file ai_pcb_viewer.cpp
 * El lienzo del editor de placas y el del visor 3D, para mirar (ver ai_live_canvas.h).
 */

#include "ai_live_hand.h"
#include "ai_bare_part.h"

#include <algorithm>
#include <deque>
#include <memory>

#include <3d_rendering/opengl/render_3d_opengl.h>       // antes que cualquier otra cabecera de OpenGL
#include <3d_canvas/board_adapter.h>
#include <3d_canvas/eda_3d_canvas.h>
#include <3d_rendering/track_ball.h>
#include <3d_viewer/eda_3d_viewer_settings.h>
#include <board.h>
#include <common_ogl/ogl_attr_list.h>
#include <footprint.h>
#include <footprint_library_adapter.h>
#include <lib_id.h>
#include <gal/3d/camera.h>
#include <gal_display_options_common.h>
#include <locale_io.h>
#include <pcb_display_options.h>
#include <pcb_draw_panel_gal.h>
#include <pcb_edit_frame.h>
#include <pcb_io/pcb_io.h>
#include <pcb_io/pcb_io_mgr.h>
#include <pcb_painter.h>
#include <pcb_shape.h>
#include <pcb_view.h>
#include <pcbnew_settings.h>
#include <pgm_base.h>
#include <project_pcb.h>
#include <pcb_track.h>
#include <settings/common_settings.h>
#include <settings/settings_manager.h>
#include <tool/actions.h>
#include <tool/tool_manager.h>
#include <view/view_controls.h>
#include <widgets/appearance_controls.h>
#include <wx/weakref.h>
#include <wx/log.h>
#include <zone.h>

namespace AI_DOCK
{

namespace
{

constexpr size_t KEPT_BOARDS = 2;       ///< cada una ocupa memoria

/// Una placa leída aparte de los editores, con su proyecto.
struct OWN_BOARD
{
    std::unique_ptr<SETTINGS_MANAGER> projects;
    std::unique_ptr<BOARD>            board;
    PROJECT*                          project = nullptr;

    ~OWN_BOARD()
    {
        if( board )
            board->ClearProject();
    }

    static std::unique_ptr<OWN_BOARD> Read( const LIVE_SOURCE& aFrom )
    {
        wxLogNull quiet;
        LOCALE_IO numbers;
        auto      out = std::make_unique<OWN_BOARD>();
        out->projects = std::make_unique<SETTINGS_MANAGER>();
        out->projects->LoadProject( aFrom.settings, false );
        out->project = out->projects->GetProject( aFrom.settings );

        if( !out->project )
            return nullptr;

        try
        {
            IO_RELEASER<PCB_IO> reader( PCB_IO_MGR::FindPlugin( PCB_IO_MGR::KICAD_SEXP ) );
            out->board.reset( reader->LoadBoard( aFrom.file, nullptr ) );
        }
        catch( ... )
        {
        }

        if( !out->board )
            return nullptr;

        BOARD& board = *out->board;
        board.SetProject( out->project );
        board.BuildListOfNets();
        board.BuildConnectivity();

        // El proyecto es una copia: sus modelos propios están en la carpeta de verdad.
        for( FOOTPRINT* part : board.Footprints() )
        {
            for( FP_3DMODEL& model : part->Models() )
            {
                model.m_Filename.Replace( wxS( "${KIPRJMOD}" ), aFrom.folder );
                model.m_Filename.Replace( wxS( "$(KIPRJMOD)" ), aFrom.folder );
            }
        }

        return out;
    }
};


class BOARD_CANVAS : public LIVE_CANVAS
{
public:
    explicit BOARD_CANVAS( wxWindow* aParent );
    ~BOARD_CANVAS() override;

    bool Open( const LIVE_SOURCE& aFrom, bool aKeep ) override;
    void Fit() override;
    void Zoom( bool aIn ) override;
    void Lead( wxWindow* aEditor, const LIVE_SOURCE* aGo ) override;
    void Look() override;

    std::vector<LIVE_LAYER> Layers() const override;
    void                    ShowLayer( int aLayer, bool aShow ) override;
    void                    TopLayer( int aLayer ) override;

private:
    void       sync();
    FOOTPRINT* partAt( const VECTOR2D& aAt ) const;
    void       choose( FOOTPRINT* aPart );

    GAL_DISPLAY_OPTIONS_IMPL   m_options;
    PCB_DRAW_PANEL_GAL*        m_panel;
    std::unique_ptr<OWN_BOARD> m_own;
    LIVE_SOURCE                m_from;
    std::deque<std::pair<LIVE_SOURCE, std::unique_ptr<OWN_BOARD>>> m_before;     ///< las últimas vistas: volver a su pestaña no las lee otra vez
    FOOTPRINT*                 m_chosen = nullptr;
    LSET                       m_hidden;                ///< las que la persona apagó en esta placa
    PCB_LAYER_ID               m_top = F_Cu;
    std::unique_ptr<LIVE_HAND> m_hand;
    wxWeakRef<PCB_EDIT_FRAME>  m_editor;                ///< el que se usa aquí mismo para editar
};


BOARD_CANVAS::BOARD_CANVAS( wxWindow* aParent ) :
        LIVE_CANVAS( aParent, wxID_ANY )
{
    PCBNEW_SETTINGS* cfg = GetAppSettings<PCBNEW_SETTINGS>( "pcbnew" );
    COMMON_SETTINGS* common = Pgm().GetCommonSettings();
    m_options.ReadConfig( *common, cfg->m_Window, this );
    m_options.m_forceDisplayCursor = false;

    m_panel = new PCB_DRAW_PANEL_GAL( this, wxID_ANY, wxPoint( 0, 0 ), GetClientSize(), m_options,
                                      static_cast<EDA_DRAW_PANEL_GAL::GAL_TYPE>( common->m_Graphics.canvas_type ) );
    m_panel->SetStealsFocus( false );
    m_panel->ShowScrollbars( wxSHOW_SB_NEVER, wxSHOW_SB_NEVER );
    m_panel->GetGAL()->SetGridSize( VECTOR2D( pcbIUScale.mmToIU( 1.27 ), pcbIUScale.mmToIU( 1.27 ) ) );
    m_panel->GetGAL()->SetGridVisibility( cfg->m_Window.grid.show );
    m_panel->GetGAL()->SetAxesEnabled( false );
    m_panel->GetGAL()->SetCursorEnabled( false );
    m_panel->UpdateColors();

    m_hand = std::make_unique<LIVE_HAND>( this, m_panel, [this]( const VECTOR2D& aAt ) { return partAt( aAt ) != nullptr; },
                                          [this]( const VECTOR2D& aAt ) { choose( partAt( aAt ) ); } );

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
    m_panel->StartDrawing();
}


BOARD_CANVAS::~BOARD_CANVAS()
{
    // Antes que la placa, lo que la dibuja.
    m_panel->GetView()->Clear();
    delete m_panel;
}


bool BOARD_CANVAS::Open( const LIVE_SOURCE& aFrom, bool aKeep )
{
    if( m_own && aFrom.file == m_from.file && aFrom.stamp == m_from.stamp )
    {
        if( !aKeep )
            Fit();

        return true;
    }

    m_chosen = nullptr;

    if( aFrom.file != m_from.file && !aKeep )
    {
        m_hidden = LSET();
        m_top = F_Cu;
    }

    m_panel->GetView()->Clear();

    // De la misma placa solo vale la última versión.
    if( m_own && m_from.file != aFrom.file )
        m_before.emplace_front( m_from, std::move( m_own ) );

    m_own.reset();
    auto kept = std::find_if( m_before.begin(), m_before.end(), [&]( const auto& aOne ) { return aOne.first.file == aFrom.file; } );

    if( kept != m_before.end() )
    {
        if( kept->first.stamp == aFrom.stamp )
            m_own = std::move( kept->second );

        m_before.erase( kept );
    }

    while( m_before.size() > KEPT_BOARDS )
        m_before.pop_back();

    if( !m_own )
        m_own = OWN_BOARD::Read( aFrom );

    m_from = m_own ? aFrom : LIVE_SOURCE();

    if( !m_own )
        return false;

    m_panel->UpdateColors();
    m_panel->GetGAL()->SetClearColor( m_panel->GetView()->GetPainter()->GetSettings()->GetBackgroundColor() );
    m_panel->GetViewControls()->LoadSettings();
    m_panel->DisplayBoard( m_own->board.get() );

    // Como la deja ver el editor: el cobre relleno, algo transparente, y sin la cruz de cada pieza.
    PCB_DISPLAY_OPTIONS options;
    options.m_ZoneOpacity = 0.6;
    static_cast<KIGFX::PCB_VIEW*>( m_panel->GetView() )->UpdateDisplayOptions( options );
    // Antes de nada que repinte: después, toda la placa se dibujaría dos veces.
    m_panel->GetView()->UpdateAllItems( KIGFX::ALL );
    sync();

    if( !aKeep )
        Fit();

    m_panel->ForceRefresh();
    return true;
}


void BOARD_CANVAS::Lead( wxWindow* aEditor, const LIVE_SOURCE* )
{
    PCB_EDIT_FRAME* before = m_editor;
    m_editor = dynamic_cast<PCB_EDIT_FRAME*>( aEditor );

    if( m_editor && !before )
    {
        choose( nullptr );
        Look();
    }
    else if( !m_editor && before )
    {
        SameView( before->GetCanvas(), m_panel );
        m_hand->m_moved = true;
    }
}


void BOARD_CANVAS::Look()
{
    if( !m_editor )
        return;

    if( m_hand->m_moved )
        SameView( m_panel, m_editor->GetCanvas() );
    else
        Fit();

    m_editor->GetCanvas()->Refresh();
}


void BOARD_CANVAS::Fit()
{
    if( m_editor )
    {
        m_editor->GetToolManager()->RunAction( ACTIONS::zoomFitObjects );
        return;
    }

    m_hand->m_moved = false;

    if( !m_own )
        return;

    BOX2I box = m_own->board->GetBoardEdgesBoundingBox();

    if( box.GetWidth() <= 0 || box.GetHeight() <= 0 )
        box = m_own->board->ComputeBoundingBox( false );

    ShowBox( m_panel, box );
}


void BOARD_CANVAS::sync()
{
    BOARD& board = *m_own->board;

    if( !board.IsLayerEnabled( m_top ) )
        m_top = F_Cu;

    board.SetVisibleLayers( board.GetEnabledLayers() & ~m_hidden );
    m_panel->SyncLayersVisibility( &board );
    m_panel->GetView()->SetLayerVisible( LAYER_ANCHOR, false );
    m_panel->SetTopLayer( m_top );
}


std::vector<LIVE_LAYER> BOARD_CANVAS::Layers() const
{
    std::vector<LIVE_LAYER> out;

    if( !m_own && !m_editor )
        return out;

    const BOARD&       board = m_editor ? *m_editor->GetBoard() : *m_own->board;
    const LSET         hidden = m_editor ? LSET( ~board.GetVisibleLayers() ) : m_hidden;
    const PCB_LAYER_ID top = m_editor ? m_editor->GetActiveLayer() : m_top;
    LSET         used, wired;

    for( const PCB_TRACK* track : board.Tracks() )
    {
        used |= track->GetLayerSet();

        if( track->Type() != PCB_VIA_T )
            wired |= track->GetLayerSet();
    }

    for( const ZONE* zone : board.Zones() )
    {
        used |= zone->GetLayerSet();

        if( !zone->GetIsRuleArea() )
            wired |= zone->GetLayerSet();
    }

    for( const BOARD_ITEM* item : board.Drawings() )
        used |= item->GetLayerSet();

    for( const FOOTPRINT* part : board.Footprints() )
        part->RunOnChildren( [&]( BOARD_ITEM* item ) { used |= item->GetLayerSet(); }, RECURSE_MODE::RECURSE );

    const KIGFX::RENDER_SETTINGS* colours = ( m_editor ? static_cast<EDA_DRAW_PANEL_GAL*>( m_editor->GetCanvas() ) : m_panel )->GetView()->GetPainter()->GetSettings();
    const LSET                    enabled = board.GetEnabledLayers();

    auto add = [&]( PCB_LAYER_ID aLayer, bool aCopper )
    {
        out.push_back( { aLayer, board.GetLayerName( aLayer ), colours->GetLayerColor( aLayer ).WithAlpha( 1.0 ).ToColour(), aCopper,
                         aCopper && wired.Contains( aLayer ), !hidden.Contains( aLayer ), aLayer == top } );
    };

    for( PCB_LAYER_ID layer : enabled.CuStack() )
        add( layer, true );

    for( PCB_LAYER_ID layer : LSET( enabled & used ).TechAndUserUIOrder() )
        add( layer, false );

    return out;
}


void BOARD_CANVAS::ShowLayer( int aLayer, bool aShow )
{
    if( m_editor )
    {
        m_editor->GetAppearancePanel()->SetLayerVisible( aLayer, aShow );
        m_editor->GetCanvas()->Refresh();
        return;
    }

    m_hidden.set( aLayer, !aShow );

    if( m_own )
    {
        sync();
        m_panel->GetView()->UpdateAllItems( KIGFX::ALL );
        m_panel->ForceRefresh();
    }
}


void BOARD_CANVAS::TopLayer( int aLayer )
{
    if( m_editor )
    {
        m_editor->SetActiveLayer( static_cast<PCB_LAYER_ID>( aLayer ) );
        return;
    }

    m_top = static_cast<PCB_LAYER_ID>( aLayer );
    ShowLayer( aLayer, true );
}


void BOARD_CANVAS::Zoom( bool aIn )
{
    if( m_editor )
    {
        m_editor->GetToolManager()->RunAction( aIn ? ACTIONS::zoomInCenter : ACTIONS::zoomOutCenter );
        return;
    }

    m_hand->m_moved = true;
    m_panel->GetView()->SetScale( m_panel->GetView()->GetScale() * ( aIn ? 1.4 : 1 / 1.4 ) );
    m_panel->Refresh();
}


FOOTPRINT* BOARD_CANVAS::partAt( const VECTOR2D& aAt ) const
{
    FOOTPRINT* best = nullptr;
    double     least = 0;

    // La más pequeña de las que hay debajo, y antes las de la cara que se ve.
    for( FOOTPRINT* part : m_own ? m_own->board->Footprints() : FOOTPRINTS() )
    {
        const BOX2I  box = part->GetBoundingBox( false );
        const double size = double( box.GetWidth() ) * box.GetHeight() * ( part->IsFlipped() ? 1e6 : 1 );

        if( box.Contains( VECTOR2I( aAt ) ) && ( !best || size < least ) )
        {
            best = part;
            least = size;
        }
    }

    return best;
}


void BOARD_CANVAS::choose( FOOTPRINT* aPart )
{
    auto mark = [this]( FOOTPRINT* aOne, bool aOn )
    {
        if( !aOne )
            return;

        auto set = [&]( BOARD_ITEM* aItem )
        {
            if( aOn )
                aItem->SetSelected();
            else
                aItem->ClearSelected();
        };

        set( aOne );
        aOne->RunOnChildren( set, RECURSE_MODE::RECURSE );
        m_panel->GetView()->Update( aOne, KIGFX::REPAINT );
    };

    mark( m_chosen, false );
    m_chosen = aPart;
    mark( m_chosen, true );
    m_panel->Refresh();

    if( !OnPart )
        return;

    if( !aPart )
    {
        OnPart( nullptr );
        return;
    }

    const LIVE_PART part{ aPart->GetReference(), aPart->GetValue(), aPart->GetLibDescription() };
    OnPart( &part );
}


/// La placa en 3D: se gira arrastrando, con la rueda se acerca y con el botón central se mueve.
class SOLID_CANVAS : public LIVE_CANVAS
{
public:
    explicit SOLID_CANVAS( wxWindow* aParent ) :
            LIVE_CANVAS( aParent, wxID_ANY ),
            m_ball( 2 * RANGE_SCALE_3D )
    {
        m_look.Load();
        m_look.m_Render.engine = RENDER_ENGINE::OPENGL;
        m_adapter.m_Cfg = &m_look;
        Bind( wxEVT_SIZE,
              [this]( wxSizeEvent& e )
              {
                  e.Skip();

                  if( !m_canvas )
                      return;

                  m_canvas->SetSize( GetClientSize() );

                  if( !m_moved )
                      Fit();
              } );
    }

    ~SOLID_CANVAS() override
    {
        // Escondido no se puede usar su contexto de OpenGL en todos los sistemas.
        if( m_canvas )
            m_canvas->Show();

        delete m_canvas;
    }

    bool Open( const LIVE_SOURCE& aFrom, bool aKeep ) override
    {
        if( m_own && aFrom.file == m_from.file && aFrom.stamp == m_from.stamp )
            return true;

        std::unique_ptr<OWN_BOARD> own = OWN_BOARD::Read( aFrom );

        if( !own )
            return false;

        draw( own->board.get(), own->project, true );

        // La anterior se suelta cuando ya nadie la mira.
        m_own = std::move( own );
        m_from = aFrom;

        if( !aKeep )
            tilt();

        m_canvas->Request_refresh();
        return true;
    }

    PART_SOLID OpenPart( const wxString& aFootprint, PROJECT& aProject ) override
    {
        LIB_ID     id;
        FOOTPRINT* part = nullptr;

        try
        {
            if( id.Parse( aFootprint ) == -1 && id.IsValid() )
                part = PROJECT_PCB::FootprintLibAdapter( &aProject )->LoadFootprint( id.GetLibNickname(), id.GetLibItemName(), false );
        }
        catch( ... )
        {
        }

        if( !part )
            return PART_SOLID::MISSING;

        auto board = std::make_unique<BOARD>();
        board->Add( part );

        if( part->Models().empty() )
            return PART_SOLID::NO_MODEL;

        // Sin sus letreros, sobre un trozo de placa a su medida: que se vea la pieza y no el nombre.
        BarePart( part );
        BOX2I box = part->GetBoundingBox( false );
        box.Inflate( std::max<int>( pcbIUScale.mmToIU( 0.6 ), std::max( box.GetWidth(), box.GetHeight() ) / 12 ) );
        PCB_SHAPE* edge = new PCB_SHAPE( board.get(), SHAPE_T::RECTANGLE );
        edge->SetLayer( Edge_Cuts );
        edge->SetWidth( pcbIUScale.mmToIU( 0.05 ) );
        edge->SetStart( box.GetOrigin() );
        edge->SetEnd( box.GetEnd() );
        board->Add( edge );

        draw( board.get(), &aProject, false );
        m_part = std::move( board );
        tilt();
        m_canvas->Request_refresh();
        return PART_SOLID::SHOWN;
    }

    void Fit() override
    {
        if( !m_canvas )
            return;

        tilt();
        m_canvas->Request_refresh();
    }

    void Zoom( bool aIn ) override
    {
        m_moved = true;

        if( m_canvas )
            m_canvas->SetView3D( aIn ? VIEW3D_TYPE::VIEW3D_ZOOM_IN : VIEW3D_TYPE::VIEW3D_ZOOM_OUT );
    }

    void Flip() override
    {
        m_moved = true;

        if( m_canvas )
            m_canvas->SetView3D( VIEW3D_TYPE::VIEW3D_FLIP );
    }

private:
    void draw( BOARD* aBoard, PROJECT* aProject, bool aWhole )
    {
        S3D_CACHE* models = PROJECT_PCB::Get3DCacheManager( aProject );
        m_adapter.SetBoard( aBoard );
        m_adapter.m_IsBoardView = true;
        m_adapter.m_IsPreviewer = !aWhole;      // de una pieza suelta se ve siempre su modelo
        m_adapter.m_MousewheelPanning = Pgm().GetCommonSettings()->m_Input.scroll_modifier_zoom != 0;

        if( !m_canvas )
        {
            m_canvas = new EDA_3D_CANVAS( this, OGL_ATT_LIST::GetAttributesList( ANTIALIASING_MODE::AA_8X ), m_adapter, m_ball, models );
            m_canvas->SetSize( GetClientSize() );
            m_canvas->SetAnimationEnabled( true );

            for( const auto& type : { wxEVT_LEFT_DOWN, wxEVT_MIDDLE_DOWN, wxEVT_RIGHT_DOWN, wxEVT_MOUSEWHEEL } )
            {
                m_canvas->Bind( type,
                                [this]( wxMouseEvent& e )
                                {
                                    m_moved = true;
                                    e.Skip();
                                } );
            }

            m_canvas->SetMovingSpeedMultiplier( m_look.m_Camera.moving_speed_multiplier );
            m_canvas->SetProjectionMode( static_cast<int>( PROJECTION_TYPE::PERSPECTIVE ) );
        }

        m_canvas->SetVcSettings( EDA_DRAW_PANEL_GAL::GetVcSettings() );
        m_canvas->ReloadRequest( aBoard, models );
    }

    /// Algo de lado: se ve que es un objeto y no un plano.
    void tilt()
    {
        const wxSize size = GetClientSize();
        m_moved = false;
        m_ball.SetMaxZoom( 4 );
        m_ball.Reset();
        m_ball.RotateX( glm::radians( -50.0f ) );
        m_ball.RotateZ( glm::radians( 25.0f ) );

        // La cámara mide a lo alto: en un panel estrecho hay que alejarse para que quepa a lo ancho.
        m_ball.Zoom( std::clamp( 0.82f * size.x / std::max( 1, size.y ), 0.25f, m_part ? 1.05f : 1.0f ) );
    }

    EDA_3D_VIEWER_SETTINGS     m_look;          ///< los de fábrica, sin tocar los del visor 3D de la persona
    BOARD_ADAPTER              m_adapter;
    TRACK_BALL                 m_ball;
    std::unique_ptr<OWN_BOARD> m_own;
    std::unique_ptr<BOARD>     m_part;          ///< con la huella suelta
    LIVE_SOURCE                m_from;
    EDA_3D_CANVAS*             m_canvas = nullptr;
    bool                       m_moved = false;     ///< la persona ya la giró: al cambiar el tamaño se deja como está
};

} // namespace


LIVE_CANVAS* NewBoardCanvas( wxWindow* aParent, bool aSolid )
{
    if( aSolid )
        return new SOLID_CANVAS( aParent );

    return new BOARD_CANVAS( aParent );
}

} // namespace AI_DOCK
