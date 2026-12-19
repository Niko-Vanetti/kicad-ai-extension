/*
 * KiCad AI - paneles nativos de IA para KiCad
 * Copyright (C) 2026 Niko Vanetti y colaboradores
 * SPDX-License-Identifier: GPL-3.0-or-later
 */

#include "ai_canvas_link.h"
#include "ai_tools_panel.h"

#include "ai_dock_theme.h"
#include "ai_dock_widgets.h"

#include <algorithm>
#include <cmath>
#include <deque>
#include <map>

#include <base_screen.h>
#include <class_draw_panel_gal.h>
#include <eda_draw_frame.h>
#include <gal/color4d.h>
#include <gal/graphics_abstraction_layer.h>
#include <layer_ids.h>
#include <view/view.h>
#include <view/view_item.h>

#include <wx/display.h>
#include <wx/popupwin.h>
#include <wx/sizer.h>
#include <wx/stattext.h>
#include <wx/utils.h>

namespace AI_DOCK
{

namespace
{

std::map<wxString, LOCATOR_FACTORY>& Locators()
{
    static std::map<wxString, LOCATOR_FACTORY> locators;
    return locators;
}


std::map<wxString, REVEALER_FACTORY>& Revealers()
{
    static std::map<wxString, REVEALER_FACTORY> revealers;
    return revealers;
}


KIGFX::COLOR4D ToColor4D( const COLOR_RGB& aColor, double aAlpha = 1.0 )
{
    return KIGFX::COLOR4D( aColor.r / 255.0, aColor.g / 255.0, aColor.b / 255.0, aAlpha );
}


wxString U( const std::string& aUtf8 )
{
    return wxString::FromUTF8( aUtf8 );
}


/// Rectángulo de esquinas redondeadas como lista de puntos.
std::deque<VECTOR2D> RoundRect( const BOX2D& aBox, double aRadius )
{
    std::deque<VECTOR2D> pts;
    const double         r = std::min( { aRadius, aBox.GetWidth() / 2, aBox.GetHeight() / 2 } );
    const double         x0 = aBox.GetLeft(), y0 = aBox.GetTop();
    const double         x1 = aBox.GetRight(), y1 = aBox.GetBottom();
    const int            steps = 6;

    auto corner = [&]( double cx, double cy, double startDeg )
    {
        for( int i = 0; i <= steps; ++i )
        {
            double a = ( startDeg + 90.0 * i / steps ) * M_PI / 180.0;
            pts.emplace_back( cx + r * std::cos( a ), cy + r * std::sin( a ) );
        }
    };

    corner( x1 - r, y0 + r, -90 );
    corner( x1 - r, y1 - r, 0 );
    corner( x0 + r, y1 - r, 90 );
    corner( x0 + r, y0 + r, 180 );
    return pts;
}

} // namespace


bool RegisterLocator( const wxString& aEditor, LOCATOR_FACTORY aFactory )
{
    Locators()[aEditor] = std::move( aFactory );
    return true;
}


bool RegisterRevealer( const wxString& aEditor, REVEALER_FACTORY aFactory )
{
    Revealers()[aEditor] = std::move( aFactory );
    return true;
}


// ------------------------------------------------------------------- dibujo

struct DRAW_MARK
{
    ISSUE_KIND kind;
    MARK_SPOT  spot;
    bool       selected = false;
    bool       hover = false;
    char       probe = 0;
    size_t     channel = 0;
};


/**
 * Las marcas en la capa de superposición. Los grosores se calculan en píxeles
 * en cada dibujo, así se ven igual con cualquier zoom.
 */
class MARKS_ITEM : public KIGFX::VIEW_ITEM
{
public:
    std::vector<DRAW_MARK> marks;

    wxString GetClass() const override { return wxS( "KICAD_AI_MARKS" ); }

    const BOX2I ViewBBox() const override
    {
        BOX2I box;
        box.SetMaximum();
        return box;
    }

    std::vector<int> ViewGetLayers() const override { return { LAYER_GP_OVERLAY }; }

    void ViewDraw( int aLayer, KIGFX::VIEW* aView ) const override
    {
        wxUnusedVar( aLayer );

        KIGFX::GAL&                    gal = *aView->GetGAL();
        KIGFX::GAL_SCOPED_ATTRS        attrs( gal, KIGFX::GAL_SCOPED_ATTRS::ALL_ATTRS );
        const double                   px = aView->ToWorld( 1.0 );
        const KIGFX::COLOR4D           outline = ToColor4D( IssueOutline() );

        // Con OpenGL dos dibujos a la misma profundidad no se tapan: el primero gana.
        // Cada trazo va un poco más arriba que el anterior, así el último queda encima
        // (en KiCad, menos profundidad es más arriba).
        m_depth = gal.GetMinDepth() + 0.01 * ( 8.0 * marks.size() + 2.0 );

        // Primero las no elegidas, para que la elegida quede encima.
        for( int pass = 0; pass < 2; ++pass )
        {
            for( const DRAW_MARK& m : marks )
            {
                if( m.selected != ( pass == 1 ) )
                    continue;

                KIGFX::COLOR4D colour = ToColor4D( IssueColour( m.kind ) );
                if( m.probe )
                {
                    wxColour c = TraceColour( m.channel );
                    colour = KIGFX::COLOR4D( c.Red() / 255., c.Green() / 255., c.Blue() / 255., 1. );
                }

                if( m.spot.hasBox )
                    drawZone( gal, m, colour, outline, px );
                else
                    drawBang( gal, m, colour, outline, px );
            }
        }
    }

private:
    mutable double m_depth = 0.0;

    void above( KIGFX::GAL& aGal ) const
    {
        m_depth = std::max( m_depth - 0.01, aGal.GetMinDepth() );
        aGal.SetLayerDepth( m_depth );
    }

    void stroke( KIGFX::GAL& aGal, const std::deque<VECTOR2D>& aPts, double aWidth,
                 const KIGFX::COLOR4D& aColour ) const
    {
        above( aGal );

        aGal.SetIsFill( true );
        aGal.SetIsStroke( false );
        aGal.SetFillColor( aColour );

        for( size_t i = 0; i < aPts.size(); ++i )
            aGal.DrawSegment( aPts[i], aPts[( i + 1 ) % aPts.size()], aWidth );
    }

    void drawZone( KIGFX::GAL& aGal, const DRAW_MARK& aMark, const KIGFX::COLOR4D& aColour,
                   const KIGFX::COLOR4D& aOutline, double aPx ) const
    {
        BOX2D box = aMark.spot.box;
        box.Inflate( 4 * aPx );

        std::deque<VECTOR2D> pts = RoundRect( box, 7 * aPx );

        double alpha = aMark.selected ? 0.34 : ( aMark.hover ? 0.28 : 0.18 );
        aGal.SetIsFill( true );
        aGal.SetIsStroke( false );
        aGal.SetFillColor( aColour.WithAlpha( alpha ) );
        above( aGal );
        aGal.DrawPolygon( pts );

        // Contorno oscuro y encima el trazo del color: se ve sobre cobre de cualquier color.
        double w = aMark.selected ? 2.4 : 1.6;
        stroke( aGal, pts, ( w + 2.2 ) * aPx, aOutline );
        stroke( aGal, pts, w * aPx, aColour );
    }

    void drawBang( KIGFX::GAL& aGal, const DRAW_MARK& aMark, const KIGFX::COLOR4D& aColour,
                   const KIGFX::COLOR4D& aOutline, double aPx ) const
    {
        const VECTOR2D c = aMark.spot.center + VECTOR2D( aMark.spot.stack * BANG_STEP_PX * aPx, 0 );
        const double   r = ( aMark.probe ? 8 : ( aMark.hover || aMark.selected ? 11 : 9.5 ) ) * aPx;

        aGal.SetIsStroke( false );
        aGal.SetIsFill( true );

        if( aMark.selected && !aMark.probe )
        {
            // Aro del color alrededor, como una sonda elegida.
            aGal.SetFillColor( aColour.WithAlpha( 0.45 ) );
            above( aGal );
            aGal.DrawCircle( c, r + 6 * aPx );
        }

        aGal.SetFillColor( aOutline );
        above( aGal );
        aGal.DrawCircle( c, r + 1.8 * aPx );
        aGal.SetFillColor( aColour );
        above( aGal );
        aGal.DrawCircle( c, r );

        if( aMark.probe )
        {
            aGal.SetFillColor( aOutline );
            above( aGal );
            if( aMark.probe == 'o' )
                aGal.DrawCircle( c, r * 0.46 );
            else
            {
                VECTOR2D x( r * 0.55, 0 ), y( 0, r * 0.55 );
                aGal.DrawSegment( c - x, c + x, r * 0.24 );
                if( aMark.probe == '+' )
                    aGal.DrawSegment( c - y, c + y, r * 0.24 );
            }
            return;
        }

        // El «!» en negro: trazo y punto.
        aGal.SetFillColor( aOutline );
        above( aGal );
        aGal.DrawSegment( c + VECTOR2D( 0, -r * 0.55 ), c + VECTOR2D( 0, r * 0.12 ), r * 0.24 );
        aGal.DrawCircle( c + VECTOR2D( 0, r * 0.48 ), r * 0.14 );
    }
};


// --------------------------------------------------------------- ventanita

/**
 * La recomendación de una marca: tipo, título, resumen, sitio y el botón para
 * que la IA busque la pieza o la solución.
 */
class MARK_POPUP : public wxPopupWindow
{
public:
    MARK_POPUP( wxWindow* aParent, const PROBLEM& aProblem, std::function<void()> aSearch,
                std::function<void()> aDetail ) :
            wxPopupWindow( aParent, wxBORDER_NONE )
    {
        const THEME& theme = THEME::Get();
        SetBackgroundColour( theme.Bg1() );
        SetFont( theme.Font() );

        wxPanel* body = new wxPanel( this );
        body->SetBackgroundColour( theme.Bg1() );

        const int   width = FromDIP( 290 );
        wxBoxSizer* col = new wxBoxSizer( wxVERTICAL );

        // Tipo con su punto de color.
        wxBoxSizer* kindRow = new wxBoxSizer( wxHORIZONTAL );
        wxPanel*    dot = new wxPanel( body, wxID_ANY, wxDefaultPosition, FromDIP( wxSize( 10, 10 ) ) );
        dot->SetBackgroundColour( ToWx( IssueColour( aProblem.kind ) ) );
        kindRow->Add( dot, 0, wxALIGN_CENTER_VERTICAL | wxRIGHT, FromDIP( 6 ) );
        kindRow->Add( MakeLabel( body, U( IssueKindName( aProblem.kind ) ), theme.Muted(),
                                 theme.SmallFont() ),
                      0, wxALIGN_CENTER_VERTICAL );
        col->Add( kindRow, 0, wxBOTTOM, FromDIP( 4 ) );

        wxStaticText* title = MakeLabel( body, U( aProblem.title ), theme.Text(), theme.BoldFont() );
        title->Wrap( width );
        col->Add( title, 0, wxBOTTOM, FromDIP( 4 ) );

        if( !aProblem.summary.empty() )
        {
            wxStaticText* summary = MakeLabel( body, U( aProblem.summary ), theme.Text(), theme.Font() );
            summary->Wrap( width );
            col->Add( summary, 0, wxBOTTOM, FromDIP( 4 ) );
        }

        if( !aProblem.place.empty() )
        {
            wxStaticText* place = MakeLabel( body, U( aProblem.place ), theme.Muted(), theme.SmallFont() );
            place->Wrap( width );
            col->Add( place, 0, wxBOTTOM, FromDIP( 4 ) );
        }

        wxBoxSizer* buttons = new wxBoxSizer( wxHORIZONTAL );
        FLAT_BUTTON* search = new FLAT_BUTTON( body, wxID_ANY,
                                               aProblem.kind == ISSUE_KIND::PART
                                                       ? T( "Buscar pieza" )
                                                       : T( "Buscar solución" ),
                                               FLAT_BUTTON::KIND::PRIMARY, ICON::SPARKLE );
        FLAT_BUTTON* detail = new FLAT_BUTTON( body, wxID_ANY, T( "Ver detalle" ),
                                               FLAT_BUTTON::KIND::GHOST );
        buttons->Add( search, 0, wxRIGHT, FromDIP( 6 ) );
        buttons->Add( detail, 0 );
        col->Add( buttons, 0, wxTOP, FromDIP( 6 ) );

        wxBoxSizer* pad = new wxBoxSizer( wxVERTICAL );
        pad->Add( col, 1, wxEXPAND | wxALL, FromDIP( 12 ) );
        body->SetSizer( pad );

        // Borde de 1 px del color del tipo.
        wxBoxSizer* frame = new wxBoxSizer( wxVERTICAL );
        frame->Add( body, 1, wxEXPAND | wxALL, 1 );
        SetBackgroundColour( ToWx( IssueColour( aProblem.kind ) ) );
        SetSizerAndFit( frame );

        search->Bind( wxEVT_BUTTON, [aSearch]( wxCommandEvent& ) { aSearch(); } );
        detail->Bind( wxEVT_BUTTON, [aDetail]( wxCommandEvent& ) { aDetail(); } );
    }

    /// Junto al ratón, sin salirse de la pantalla.
    void PlaceNear( const wxPoint& aScreen )
    {
        wxSize  size = GetSize();
        wxPoint pos = aScreen + FromDIP( wxPoint( 16, 18 ) );
        int     display = wxDisplay::GetFromPoint( aScreen );
        wxRect  area = wxDisplay( display == wxNOT_FOUND ? 0 : display ).GetClientArea();

        if( pos.x + size.x > area.GetRight() )
            pos.x = aScreen.x - size.x - FromDIP( 12 );

        if( pos.y + size.y > area.GetBottom() )
            pos.y = aScreen.y - size.y - FromDIP( 12 );

        pos.x = std::max( pos.x, area.x );
        pos.y = std::max( pos.y, area.y );
        Move( pos );
    }
};


// ------------------------------------------------------------------- enlace

CANVAS_LINK::CANVAS_LINK( EDA_DRAW_FRAME* aFrame, const wxString& aEditor ) :
        m_frame( aFrame ),
        m_editor( aEditor ),
        m_item( std::make_unique<MARKS_ITEM>() ),
        m_hoverTimer( this ),
        m_pollTimer( this )
{
    auto probe = Locators().find( aEditor + wxS( "-probe" ) );
    if( probe != Locators().end() )
        m_probeLocator = probe->second( aFrame );

    double iuPerMm = aFrame->GetIuScale().IU_PER_MM;

    if( auto it = Locators().find( aEditor ); it != Locators().end() )
    {
        m_locator = it->second( aFrame );
    }
    else
    {
        // En la placa, las coordenadas del motor (mm) son las del archivo.
        m_locator = [iuPerMm]( const PROBLEM& aProblem )
        {
            MARK_SPOT spot;
            spot.center = VECTOR2D( aProblem.x * iuPerMm, aProblem.y * iuPerMm );

            if( !aProblem.area.IsEmpty() )
            {
                spot.hasBox = true;
                spot.box = BOX2D( VECTOR2D( aProblem.area.x0 * iuPerMm, aProblem.area.y0 * iuPerMm ),
                                  VECTOR2D( ( aProblem.area.x1 - aProblem.area.x0 ) * iuPerMm,
                                            ( aProblem.area.y1 - aProblem.area.y0 ) * iuPerMm ) );
            }
            else
            {
                spot.hasBox = true;
                double half = 1.5 * iuPerMm;
                spot.box = BOX2D( spot.center - VECTOR2D( half, half ), VECTOR2D( 2 * half, 2 * half ) );
            }

            return std::vector<MARK_SPOT>{ spot };
        };
    }

    if( auto it = Revealers().find( aEditor ); it != Revealers().end() )
        m_revealer = it->second( aFrame );

    Bind( wxEVT_TIMER, &CANVAS_LINK::onHoverTimer, this, m_hoverTimer.GetId() );
    Bind( wxEVT_TIMER, &CANVAS_LINK::onPollTimer, this, m_pollTimer.GetId() );

    attach();
    m_pollTimer.Start( 150 );
}


CANVAS_LINK::~CANVAS_LINK()
{
    Detach();
}


void CANVAS_LINK::attach()
{
    if( m_attached || !m_frame || !m_frame->GetCanvas() )
        return;

    EDA_DRAW_PANEL_GAL* canvas = m_frame->GetCanvas();

    // Los manejadores añadidos con Bind() después de los de KiCad se llaman antes;
    // salvo el clic con la tecla elegida sobre una marca, todo sigue hacia KiCad.
    canvas->Bind( wxEVT_MOTION, &CANVAS_LINK::onMotion, this );
    canvas->Bind( wxEVT_LEFT_DOWN, &CANVAS_LINK::onLeftDown, this );
    canvas->Bind( wxEVT_LEFT_UP, &CANVAS_LINK::onLeftUp, this );
    canvas->Bind( wxEVT_MOUSEWHEEL, &CANVAS_LINK::onWheel, this );
    canvas->Bind( wxEVT_LEAVE_WINDOW, &CANVAS_LINK::onLeave, this );
    m_attached = true;
}


void CANVAS_LINK::Detach()
{
    m_hoverTimer.Stop();
    m_pollTimer.Stop();
    hidePopup();

    if( !m_attached || !m_frame )
        return;

    if( EDA_DRAW_PANEL_GAL* canvas = m_frame->GetCanvas() )
    {
        canvas->Unbind( wxEVT_MOTION, &CANVAS_LINK::onMotion, this );
        canvas->Unbind( wxEVT_LEFT_DOWN, &CANVAS_LINK::onLeftDown, this );
        canvas->Unbind( wxEVT_LEFT_UP, &CANVAS_LINK::onLeftUp, this );
        canvas->Unbind( wxEVT_MOUSEWHEEL, &CANVAS_LINK::onWheel, this );
        canvas->Unbind( wxEVT_LEAVE_WINDOW, &CANVAS_LINK::onLeave, this );

        if( KIGFX::VIEW* view = canvas->GetView() )
            view->Remove( m_item.get() );
    }

    m_attached = false;
    m_frame = nullptr;
}


void CANVAS_LINK::SetProblems( const std::vector<PROBLEM>& aProblems )
{
    std::string selectedId;

    if( m_selected >= 0 && m_selected < static_cast<int>( m_problems.size() ) )
        selectedId = m_problems[m_selected].id;

    hidePopup();
    m_problems = aProblems;
    m_selected = -1;
    m_hover = -1;

    for( size_t i = 0; i < m_problems.size() && !selectedId.empty(); ++i )
    {
        if( m_problems[i].id == selectedId )
            m_selected = static_cast<int>( i );
    }

    relocate();
}


void CANVAS_LINK::SetProbes( const std::vector<SIM_PROBE>& aProbes )
{
    m_probes = aProbes;
    relocate();
}


void CANVAS_LINK::relocate()
{
    m_probeSpots.clear();
    if( m_probeLocator )
    {
        for( const auto& probe : m_probes )
        {
            PROBLEM query;
            query.nets = { probe.net };
            auto spots = m_probeLocator( query );
            if( spots.empty() )
                continue;

            MARK_SPOT spot = spots.front();
            for( const auto& existing : m_probeSpots )
                if( ( existing.first.center - spot.center ).EuclideanNorm() < 1 )
                    ++spot.stack;

            m_probeSpots.emplace_back( spot, probe );
        }
    }

    m_spots.assign( m_problems.size(), {} );

    for( size_t i = 0; i < m_problems.size() && m_locator; ++i )
        m_spots[i] = m_locator( m_problems[i] );

    // Varios problemas sobre el mismo cable darían círculos encimados: se ponen en fila.
    if( m_frame )
    {
        const double             closeBy = 0.5 * m_frame->GetIuScale().IU_PER_MM;
        std::vector<VECTOR2D>    taken;

        for( std::vector<MARK_SPOT>& spots : m_spots )
        {
            for( MARK_SPOT& spot : spots )
            {
                if( spot.hasBox )
                    continue;

                spot.stack = 0;

                for( const VECTOR2D& other : taken )
                {
                    if( ( other - spot.center ).EuclideanNorm() < closeBy )
                        spot.stack++;
                }

                taken.push_back( spot.center );
            }
        }
    }

    if( m_frame )
        m_screen = m_frame->GetScreen();

    redraw();
}


void CANVAS_LINK::redraw()
{
    if( !m_frame || !m_frame->GetCanvas() )
        return;

    m_item->marks.clear();
    for( const auto& [spot, probe] : m_probeSpots )
        m_item->marks.push_back( { ISSUE_KIND::SIGNAL, spot, true, false, probe.tip, probe.channel } );


    for( size_t i = 0; i < m_spots.size(); ++i )
    {
        for( const MARK_SPOT& spot : m_spots[i] )
        {
            DRAW_MARK mark{ m_problems[i].kind, spot };
            mark.selected = static_cast<int>( i ) == m_selected;
            mark.hover = static_cast<int>( i ) == m_hover;
            m_item->marks.push_back( mark );
        }
    }

    KIGFX::VIEW* view = m_frame->GetCanvas()->GetView();

    if( !view )
        return;

    // KiCad vacía la vista al abrir otra placa u hoja: se vuelve a añadir cada vez.
    view->Remove( m_item.get() );
    view->Add( m_item.get() );
    view->MarkTargetDirty( KIGFX::TARGET_OVERLAY );
    m_frame->GetCanvas()->Refresh();
}


bool CANVAS_LINK::Select( int aIndex, bool aCenter )
{
    if( aIndex >= static_cast<int>( m_problems.size() ) )
        aIndex = -1;

    m_selected = aIndex;
    redraw();

    // En el esquemático el problema puede estar en otra hoja: se abre esa hoja.
    if( aIndex >= 0 && m_spots[aIndex].empty() && aCenter && m_revealer
            && m_revealer( m_problems[aIndex] ) )
    {
        relocate();
    }

    if( aIndex < 0 || m_spots[aIndex].empty() )
        return aIndex < 0;

    if( aCenter && m_frame && m_frame->GetCanvas() )
    {
        const MARK_SPOT& spot = m_spots[aIndex].front();
        KIGFX::VIEW*     view = m_frame->GetCanvas()->GetView();
        const VECTOR2D   center = spot.hasBox ? spot.box.GetCenter() : spot.center;

        // Si la zona se ve muy pequeña, se acerca hasta que ocupe un tercio de la vista;
        // nunca se aleja, así no se pierde el zoom que uno ya tenía.
        // Un círculo con «!» no tiene zona: se acerca como si fuera de 25 mm.
        const double side = spot.hasBox ? std::max( spot.box.GetWidth(), spot.box.GetHeight() )
                                        : 25.0 * m_frame->GetIuScale().IU_PER_MM;

        {
            const BOX2D  viewport = view->GetViewport();
            const double want = side * 3.0;
            const double have = std::min( viewport.GetWidth(), viewport.GetHeight() );

            if( side > 0 && have > want * 1.5 )
                view->SetScale( view->GetScale() * have / want, center );
        }

        view->SetCenter( center );
        m_frame->GetCanvas()->ForceRefresh();
    }

    return true;
}


int CANVAS_LINK::hitAt( const wxPoint& aScreenPos ) const
{
    if( !m_frame || !m_frame->GetCanvas() )
        return -1;

    KIGFX::VIEW* view = m_frame->GetCanvas()->GetView();
    VECTOR2D     world = view->ToWorld( VECTOR2D( aScreenPos.x, aScreenPos.y ) );
    const double px = view->ToWorld( 1.0 );

    std::vector<MARK_SHAPE> shapes;
    std::vector<int>        owners;

    // La marca elegida va primero: si otra está en el mismo sitio, gana la elegida.
    std::vector<size_t> order;

    if( m_selected >= 0 && m_selected < static_cast<int>( m_spots.size() ) )
        order.push_back( static_cast<size_t>( m_selected ) );

    for( size_t i = 0; i < m_spots.size(); ++i )
    {
        if( static_cast<int>( i ) != m_selected )
            order.push_back( i );
    }

    for( size_t i : order )
    {
        for( const MARK_SPOT& spot : m_spots[i] )
        {
            MARK_SHAPE shape;

            if( spot.hasBox )
            {
                shape.box = { spot.box.GetLeft(), spot.box.GetTop(), spot.box.GetRight(),
                              spot.box.GetBottom() };
            }
            else
            {
                shape.cx = spot.center.x + spot.stack * BANG_STEP_PX * px;
                shape.cy = spot.center.y;
                shape.radius = 11 * px;
            }

            shapes.push_back( shape );
            owners.push_back( static_cast<int>( i ) );
        }
    }

    int hit = HitMark( shapes, world.x, world.y, 4 * px );
    return hit < 0 ? -1 : owners[hit];
}


bool CANVAS_LINK::keyDown( const wxMouseEvent& aEvent ) const
{
    switch( m_clickKey )
    {
    case CLICK_KEY::CTRL:  return aEvent.ControlDown();
    case CLICK_KEY::SHIFT: return aEvent.ShiftDown();
    case CLICK_KEY::ALT:   break;
    }

    return aEvent.AltDown();
}


void CANVAS_LINK::onMotion( wxMouseEvent& aEvent )
{
    aEvent.Skip();

    int hit = aEvent.Dragging() ? -1 : hitAt( aEvent.GetPosition() );

    if( hit != m_hover )
    {
        m_hover = hit;
        redraw();
    }

    // La ventanita sale cuando el ratón se queda quieto sobre una marca.
    if( hit >= 0 && !( m_popup && m_popupProblem == hit ) )
        m_hoverTimer.StartOnce( 450 );
    else
        m_hoverTimer.Stop();
}


void CANVAS_LINK::onLeftDown( wxMouseEvent& aEvent )
{
    int hit = keyDown( aEvent ) ? hitAt( aEvent.GetPosition() ) : -1;

    if( hit < 0 )
    {
        if( m_popup && m_popupPinned )
            hidePopup();

        aEvent.Skip();
        return;
    }

    // Clic con la tecla sobre una marca: es para la IA, no para KiCad.
    m_eatLeftUp = true;
    m_selected = hit;
    redraw();
    showPopup( hit, true );

    if( OnPick )
        OnPick( hit );
}


void CANVAS_LINK::onLeftUp( wxMouseEvent& aEvent )
{
    if( m_eatLeftUp )
    {
        m_eatLeftUp = false;
        return;
    }

    aEvent.Skip();
}


void CANVAS_LINK::onWheel( wxMouseEvent& aEvent )
{
    // Con zoom o desplazamiento la marca se mueve y la ventanita quedaría suelta.
    hidePopup();
    aEvent.Skip();
}


void CANVAS_LINK::onLeave( wxMouseEvent& aEvent )
{
    m_hoverTimer.Stop();

    if( m_hover >= 0 )
    {
        m_hover = -1;
        redraw();
    }

    aEvent.Skip();
}


void CANVAS_LINK::onHoverTimer( wxTimerEvent& )
{
    if( m_hover < 0 || !m_frame || wxGetMouseState().LeftIsDown() )
        return;

    showPopup( m_hover, false );
}


void CANVAS_LINK::showPopup( int aProblem, bool aPinned )
{
    hidePopup();

    if( aProblem < 0 || aProblem >= static_cast<int>( m_problems.size() ) || !m_frame )
        return;

    m_popup = new MARK_POPUP(
            m_frame, m_problems[aProblem],
            [this, aProblem]()
            {
                CallAfter( [this, aProblem]()
                           {
                               hidePopup();

                               if( OnSearch )
                                   OnSearch( aProblem );
                           } );
            },
            [this, aProblem]()
            {
                CallAfter( [this, aProblem]()
                           {
                               hidePopup();
                               m_selected = aProblem;
                               redraw();

                               if( OnPick )
                                   OnPick( aProblem );
                           } );
            } );

    m_popup->PlaceNear( wxGetMousePosition() );
    m_popup->Show();
    m_popupProblem = aProblem;
    m_popupPinned = aPinned;
    m_awayTicks = 0;
}


void CANVAS_LINK::hidePopup()
{
    if( m_popup )
    {
        m_popup->Hide();
        m_popup->Destroy();
        m_popup = nullptr;
    }

    m_popupProblem = -1;
    m_popupPinned = false;
}


void CANVAS_LINK::onPollTimer( wxTimerEvent& )
{
    if( !m_frame )
        return;

    // En el esquemático, al cambiar de hoja cambian las marcas.
    if( m_frame->GetScreen() != m_screen )
        relocate();

    if( !m_popup )
        return;

    if( !m_frame->IsActive() && !m_popup->GetScreenRect().Contains( wxGetMousePosition() ) )
    {
        hidePopup();
        return;
    }

    // La ventanita del ratón se va cuando el ratón deja la marca y la ventanita;
    // la del clic con tecla se queda hasta otro clic o hasta alejarse mucho.
    wxPoint mouse = wxGetMousePosition();
    wxRect  keep = m_popup->GetScreenRect().Inflate( m_popup->FromDIP( m_popupPinned ? 120 : 14 ) );
    bool    over = keep.Contains( mouse ) || m_hover == m_popupProblem;

    m_awayTicks = over ? 0 : m_awayTicks + 1;

    if( m_awayTicks >= ( m_popupPinned ? 6 : 2 ) )
        hidePopup();
}

} // namespace AI_DOCK
