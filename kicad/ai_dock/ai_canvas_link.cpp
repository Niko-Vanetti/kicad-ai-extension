/*
 * KiCad AI - paneles nativos de IA para KiCad
 * Copyright (C) 2026 Niko Vanetti y colaboradores
 * SPDX-License-Identifier: GPL-3.0-or-later
 */

#include "ai_canvas_link.h"
#include "ai_canvas_ops.h"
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
#include <geometry/eda_angle.h>
#include <layer_ids.h>
#include <math/util.h>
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


namespace
{

std::map<wxString, DRAWER_FACTORY>& Drawers()
{
    static std::map<wxString, DRAWER_FACTORY> drawers;
    return drawers;
}

} // namespace


bool RegisterDrawer( const wxString& aEditor, DRAWER_FACTORY aFactory )
{
    Drawers()[aEditor] = std::move( aFactory );
    return true;
}


DRAWER MakeDrawer( const wxString& aEditor, EDA_BASE_FRAME* aFrame )
{
    auto it = Drawers().find( aEditor );
    return it != Drawers().end() && aFrame ? it->second( aFrame ) : nullptr;
}


namespace
{

std::map<wxString, PICKER_FACTORY>& Pickers()
{
    static std::map<wxString, PICKER_FACTORY> pickers;
    return pickers;
}

} // namespace


bool RegisterPicker( const wxString& aEditor, PICKER_FACTORY aFactory )
{
    Pickers()[aEditor] = std::move( aFactory );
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


/// Un interruptor de la simulación viva: su caja y, si conduce, el contacto entre pines.
struct DRAW_SWITCH
{
    BOX2D                                      box;
    bool                                       closed = false;
    bool                                       hover = false;
    std::vector<std::pair<VECTOR2D, VECTOR2D>> contacts; ///< si no se sabe mover su dibujo
    const PART_DRAWING*                        drawing = nullptr;
    const MARK_SPOT*                           spot = nullptr;
    double                                     travel = 0.0;
    bool                                       relay = false;
};


/// Una pieza quemada, desde hace `age` segundos.
struct DRAW_BLAST
{
    BOX2D  box;
    double age = 0.0;
};


/// La sonda en la mano, con lo que mediría si se suelta.
struct DRAW_GHOST
{
    bool           shown = false;
    DRAW_MARK      mark;
    PROBE_TARGET   target;
    KIGFX::COLOR4D colour;
};


/// Reloj de pared en segundos, para las animaciones.
double WallSeconds()
{
    return wxGetUTCTimeMillis().ToDouble() / 1000.0;
}


/**
 * Las marcas en la capa de superposición. Los grosores se calculan en píxeles
 * en cada dibujo, así se ven igual con cualquier zoom.
 */
class MARKS_ITEM : public KIGFX::VIEW_ITEM
{
public:
    std::vector<DRAW_MARK>  marks;
    std::vector<DRAW_SWITCH> switches;
    DRAW_GHOST              ghost;
    std::vector<DRAW_BLAST> blasts;
    std::vector<MARK_POINT> points;       ///< círculos de los avisos; se juntan al dibujar
    int                     selected = -1;
    int                     hover = -1;
    double                  iuPerMm = 1.0;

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
        const double                    size = MarkScale( px / iuPerMm );
        const std::vector<MARK_CLUSTER> clusters = ClusterMarks( points, CLUSTER_PX * size * px );

        m_depth = gal.GetMinDepth() + 0.01 * ( 8.0 * marks.size() + 10.0 * clusters.size()
                                                 + 16.0 * switches.size()
                                                 + 24.0 * blasts.size()
                                                 + ( ghost.shown ? 14.0 : 0.0 ) + 2.0 );

        for( const DRAW_SWITCH& s : switches )
            drawSwitch( gal, s, outline, px );

        for( const DRAW_BLAST& b : blasts )
            drawBlast( gal, b, px );

        if( ghost.shown )
            drawTarget( gal, px );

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

            for( const MARK_CLUSTER& cluster : clusters )
            {
                if( cluster.Has( selected ) != ( pass == 1 ) )
                    continue;

                DRAW_MARK m{ cluster.kind, {} };
                m.spot.center = VECTOR2D( cluster.x, cluster.y );
                m.selected = pass == 1;
                m.hover = cluster.Has( hover );
                drawBang( gal, m, ToColor4D( IssueColour( cluster.kind ) ), outline, size * px );

                // De lejos el número no se lee y solo tapa.
                if( size > 0.7 )
                {
                    drawBadge( gal, m, ClusterBadge( cluster.problems.size() ),
                               ToColor4D( IssueColour( cluster.kind ) ), outline, size * px );
                }
            }
        }

        if( ghost.shown )
        {
            drawBang( gal, ghost.mark, ghost.colour, outline, px );
            drawName( gal, ghost.target, ghost.mark.spot.center, outline, px );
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

    void drawSwitch( KIGFX::GAL& aGal, const DRAW_SWITCH& aSwitch, const KIGFX::COLOR4D& aOutline,
                     double aPx ) const
    {
        // Un azul medio fijo: el lienzo puede ser claro u oscuro sin que el panel cambie.
        const KIGFX::COLOR4D colour( 0.13, 0.48, 0.90, 1.0 );
        BOX2D                box = aSwitch.box;
        box.Inflate( 4 * aPx );

        if( aSwitch.drawing )
            erase( aGal, aSwitch, aPx );

        // El relé no se toca con el ratón: solo se ve mover.
        if( aSwitch.relay )
        {
            drawPart( aGal, aSwitch, aPx );
            return;
        }

        const std::deque<VECTOR2D> pts = RoundRect( box, 7 * aPx );

        above( aGal );
        aGal.SetIsFill( true );
        aGal.SetIsStroke( false );
        aGal.SetFillColor( colour.WithAlpha( ( aSwitch.closed ? 0.22 : 0.06 )
                                             + ( aSwitch.hover ? 0.12 : 0.0 ) ) );
        aGal.DrawPolygon( pts );
        stroke( aGal, pts, ( aSwitch.hover ? 2.4 : 1.8 ) * aPx,
                colour.WithAlpha( aSwitch.closed || aSwitch.hover ? 1.0 : 0.8 ) );

        for( const auto& [from, to] : aSwitch.contacts )
        {
            for( const auto& [width, fill] : { std::pair( 6.0, aOutline ), std::pair( 3.6, colour ) } )
            {
                above( aGal );
                aGal.SetFillColor( fill );
                aGal.DrawSegment( from, to, width * aPx );
            }
        }

        if( aSwitch.drawing )
            drawPart( aGal, aSwitch, aPx );
    }

    void disc( KIGFX::GAL& aGal, const VECTOR2D& aCenter, double aRadius,
               const KIGFX::COLOR4D& aColour ) const
    {
        above( aGal );
        aGal.SetIsFill( true );
        aGal.SetIsStroke( false );
        aGal.SetFillColor( aColour );
        aGal.DrawCircle( aCenter, aRadius );
    }

    /// Fogonazo, chispas y humo; al final queda la pieza ennegrecida.
    void drawBlast( KIGFX::GAL& aGal, const DRAW_BLAST& aBlast, double aPx ) const
    {
        const VECTOR2D c = aBlast.box.GetCenter();
        const double   r = std::max( 0.35 * std::min( aBlast.box.GetWidth(), aBlast.box.GetHeight() ),
                                     18 * aPx );
        const double   age = std::max( aBlast.age, 0.0 );
        const double   burnt = std::min( age / 0.3, 1.0 );

        // El hollín: manchas encimadas, siempre en el mismo sitio.
        static const double soot[][3] = { { 0, 0, 0.95 }, { -0.55, 0.25, 0.6 }, { 0.5, -0.35, 0.65 },
                                          { 0.45, 0.5, 0.5 }, { -0.35, -0.55, 0.5 } };

        for( const auto& [dx, dy, size] : soot )
        {
            disc( aGal, c + VECTOR2D( dx * r, dy * r ), size * r * burnt,
                  KIGFX::COLOR4D( 0.10, 0.08, 0.07, 0.42 ) );
        }

        if( age < BLASTS::LAST_S )
        {
            for( int i = 0; i < 5; ++i )
            {
                const double k = ( age - 0.15 - 0.22 * i ) / 1.7;

                if( k <= 0 || k >= 1 )
                    continue;

                const VECTOR2D at = c + VECTOR2D( ( ( i % 3 ) - 1 ) * 0.5 * r + 0.3 * r * sin( 5 * k + i ),
                                                  -( 0.4 + 2.6 * k ) * r );
                disc( aGal, at, ( 0.3 + 0.55 * k ) * r,
                      KIGFX::COLOR4D( 0.45, 0.45, 0.47, 0.5 * ( 1 - k ) ) );
            }
        }

        if( age < BLASTS::SPARK_S )
        {
            const double k = age / BLASTS::SPARK_S;
            above( aGal );
            aGal.SetIsFill( true );
            aGal.SetIsStroke( false );

            for( int i = 0; i < 14; ++i )
            {
                const double   angle = 2 * M_PI * i / 14 + 0.21 * ( i % 3 );
                const double   reach = ( 0.6 + 2.2 * std::sqrt( k ) * ( 0.7 + 0.15 * ( i % 4 ) ) ) * r;
                const VECTOR2D way( cos( angle ), sin( angle ) );
                aGal.SetFillColor( KIGFX::COLOR4D( 1.0, i % 2 ? 0.75 : 0.42, 0.10, 1 - k ) );
                aGal.DrawSegment( c + way * reach, c + way * ( reach + 0.45 * r * ( 1 - k ) ),
                                  std::max( 0.10 * r * ( 1 - k ), 2 * aPx ) );
            }
        }

        if( age < BLASTS::FLASH_S )
        {
            const double k = age / BLASTS::FLASH_S;
            disc( aGal, c, ( 0.7 + 1.5 * k ) * r, KIGFX::COLOR4D( 1.0, 0.55, 0.12, 0.8 * ( 1 - k ) ) );
            disc( aGal, c, ( 0.5 + 0.8 * k ) * r, KIGFX::COLOR4D( 1.0, 0.95, 0.70, 1 - 0.6 * k ) );
        }

        // El borde rojo señala la pieza muerta también con poco zoom.
        BOX2D box = aBlast.box;
        box.Inflate( 4 * aPx );
        stroke( aGal, RoundRect( box, 7 * aPx ), 2 * aPx, KIGFX::COLOR4D( 0.90, 0.22, 0.16, burnt ) );
    }

    static double pen( const MARK_SPOT& aSpot, double aWidth, double aPx )
    {
        return std::max( aWidth > 0 ? aWidth * aSpot.iuPerMm : aSpot.pen, aPx );
    }

    static void segments( KIGFX::GAL& aGal, const MARK_SPOT& aSpot,
                          const std::vector<PART_DRAWING::POINT>& aPoints, double aWidth )
    {
        for( size_t i = 1; i < aPoints.size(); ++i )
        {
            aGal.DrawSegment( aSpot.place( aPoints[i - 1].first, aPoints[i - 1].second ),
                              aSpot.place( aPoints[i].first, aPoints[i].second ), aWidth );
        }
    }

    /// Tapa, con el color del fondo, las partes que KiCad dibujó y que ahora están en otro sitio.
    void erase( KIGFX::GAL& aGal, const DRAW_SWITCH& aSwitch, double aPx ) const
    {
        const MARK_SPOT& spot = *aSwitch.spot;
        aGal.SetIsFill( true );
        aGal.SetIsStroke( false );
        above( aGal );
        aGal.SetFillColor( aSwitch.drawing->filled ? spot.body : spot.paper );

        for( const PART_DRAWING::STROKE& s : aSwitch.drawing->strokes )
        {
            if( !s.to.empty() )
                segments( aGal, spot, s.from, pen( spot, s.width, aPx ) + 2.5 * aPx );
        }
    }

    /// La pieza con sus contactos por donde vayan, igual que la dibuja KiCad.
    void drawPart( KIGFX::GAL& aGal, const DRAW_SWITCH& aSwitch, double aPx ) const
    {
        const MARK_SPOT& spot = *aSwitch.spot;

        above( aGal );

        for( const bool pins : { true, false } )
        {
            aGal.SetIsFill( true );
            aGal.SetIsStroke( false );
            aGal.SetFillColor( pins ? spot.pin : spot.line );

            for( const PART_DRAWING::STROKE& s : aSwitch.drawing->strokes )
            {
                if( s.pin == pins )
                    segments( aGal, spot, s.At( aSwitch.travel ), pen( spot, s.width, aPx ) );
            }
        }

        aGal.SetIsFill( false );
        aGal.SetIsStroke( true );
        aGal.SetStrokeColor( spot.line );

        for( const PART_DRAWING::CIRCLE& c : aSwitch.drawing->circles )
        {
            aGal.SetLineWidth( pen( spot, c.width, aPx ) );
            aGal.DrawCircle( spot.place( c.center.first, c.center.second ),
                             c.radius * spot.iuPerMm );
        }
    }

    /// Toda la red bajo la sonda, o la pieza, iluminada con el color de su curva.
    void drawTarget( KIGFX::GAL& aGal, double aPx ) const
    {
        aGal.SetIsFill( true );
        aGal.SetIsStroke( false );
        above( aGal );
        aGal.SetFillColor( ghost.colour.WithAlpha( 0.45 ) );

        for( const auto& [from, to] : ghost.target.wires )
            aGal.DrawSegment( from, to, 8 * aPx );

        if( ghost.target.part )
        {
            BOX2D box = ghost.target.box;
            box.Inflate( 4 * aPx );
            aGal.SetFillColor( ghost.colour.WithAlpha( 0.25 ) );
            aGal.DrawPolygon( RoundRect( box, 7 * aPx ) );
            stroke( aGal, RoundRect( box, 7 * aPx ), 2 * aPx, ghost.colour );
        }
    }

    /// El nombre de lo que se va a medir, junto a la sonda.
    void drawName( KIGFX::GAL& aGal, const PROBE_TARGET& aTarget, const VECTOR2D& aAt,
                   const KIGFX::COLOR4D& aOutline, double aPx ) const
    {
        if( aTarget.net.empty() )
            return;

        const std::string label = NetLabel( aTarget.net );
        const wxString    text = aTarget.plug ? wxString::Format( T( "Enchufar en %s" ), U( label ) )
                                 : aTarget.part ? wxString::Format( T( "Corriente de %s" ), U( label ) )
                                              : U( label );
        const double   half = 4.1 * aPx * std::max<size_t>( text.length(), 2 );
        const VECTOR2D c = aAt + VECTOR2D( 20 * aPx + half, -18 * aPx );

        aGal.SetIsFill( true );
        aGal.SetIsStroke( false );
        aGal.SetFillColor( aOutline );
        above( aGal );
        aGal.DrawSegment( c - VECTOR2D( half, 0 ), c + VECTOR2D( half, 0 ), 21 * aPx );

        above( aGal );
        aGal.SetIsFill( false );
        aGal.SetIsStroke( true );
        aGal.SetStrokeColor( KIGFX::COLOR4D( 1.0, 1.0, 1.0, 1.0 ) );
        aGal.SetLineWidth( 1.3 * aPx );
        aGal.SetFontBold( false );
        aGal.SetTextMirrored( false );
        aGal.SetGlyphSize( VECTOR2I( KiROUND( 9 * aPx ), KiROUND( 9 * aPx ) ) );
        aGal.SetHorizontalJustify( GR_TEXT_H_ALIGN_CENTER );
        aGal.SetVerticalJustify( GR_TEXT_V_ALIGN_CENTER );
        aGal.BitmapText( text, VECTOR2I( KiROUND( c.x ), KiROUND( c.y ) ), ANGLE_HORIZONTAL );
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
            else if( aMark.probe == 'u' || aMark.probe == 's' )
            {
                // Un enchufe: dos patas, el cuerpo y el cable.
                const double w = r * 0.2;
                aGal.DrawSegment( c + VECTOR2D( -r * 0.24, -r * 0.62 ), c + VECTOR2D( -r * 0.24, -r * 0.2 ), w );
                aGal.DrawSegment( c + VECTOR2D( r * 0.24, -r * 0.62 ), c + VECTOR2D( r * 0.24, -r * 0.2 ), w );
                aGal.DrawSegment( c + VECTOR2D( -r * 0.24, 0 ), c + VECTOR2D( r * 0.24, 0 ), r * 0.5 );
                aGal.DrawSegment( c, c + VECTOR2D( 0, r * 0.66 ), w );
            }
            else
            {
                VECTOR2D x( r * 0.55, 0 ), y( 0, r * 0.55 );
                aGal.DrawSegment( c - x, c + x, r * 0.24 );
                if( aMark.probe == 'a' ) // una flecha: corriente
                {
                    aGal.DrawSegment( c + x, c + VECTOR2D( r * 0.1, r * 0.42 ), r * 0.24 );
                    aGal.DrawSegment( c + x, c + VECTOR2D( r * 0.1, -r * 0.42 ), r * 0.24 );
                }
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

    /// Cuántos avisos hay en el círculo: insignia oscura abajo a la derecha.
    void drawBadge( KIGFX::GAL& aGal, const DRAW_MARK& aMark, const std::string& aText,
                    const KIGFX::COLOR4D& aColour, const KIGFX::COLOR4D& aOutline, double aPx ) const
    {
        if( aText.empty() )
            return;

        const VECTOR2D c = aMark.spot.center + VECTOR2D( 10.5 * aPx, 9.5 * aPx );
        const VECTOR2D half( 3.2 * ( aText.size() - 1 ) * aPx, 0 );

        auto pill = [&]( double aRadius, const KIGFX::COLOR4D& aFill )
        {
            aGal.SetIsStroke( false );
            aGal.SetIsFill( true );
            aGal.SetFillColor( aFill );
            above( aGal );

            if( aText.size() > 1 )
                aGal.DrawSegment( c - half, c + half, 2 * aRadius );
            else
                aGal.DrawCircle( c, aRadius );
        };

        pill( 8.4 * aPx, aColour );
        pill( 7.2 * aPx, aOutline );

        above( aGal );
        aGal.SetIsFill( false );
        aGal.SetIsStroke( true );
        aGal.SetStrokeColor( KIGFX::COLOR4D( 1.0, 1.0, 1.0, 1.0 ) );
        aGal.SetLineWidth( 1.3 * aPx );
        aGal.SetFontBold( false );
        aGal.SetTextMirrored( false );
        aGal.SetGlyphSize( VECTOR2I( KiROUND( 7.5 * aPx ), KiROUND( 7.5 * aPx ) ) );
        aGal.SetHorizontalJustify( GR_TEXT_H_ALIGN_CENTER );
        aGal.SetVerticalJustify( GR_TEXT_V_ALIGN_CENTER );
        aGal.BitmapText( wxString::FromUTF8( aText ), VECTOR2I( KiROUND( c.x ), KiROUND( c.y ) ),
                         ANGLE_HORIZONTAL );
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
    MARK_POPUP( wxWindow* aParent, const PROBLEM& aProblem, size_t aIndex, size_t aCount,
                std::function<void()> aSearch, std::function<void()> aDetail,
                std::function<void( int )> aStep ) :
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

        // Varios avisos en el mismo círculo: «‹ 1 de 7 ›» para pasar de uno a otro.
        if( aCount > 1 )
        {
            kindRow->AddStretchSpacer();

            for( int step : { -1, 1 } )
            {
                FLAT_BUTTON* arrow = new FLAT_BUTTON( body, wxID_ANY,
                                                      step < 0 ? wxString::FromUTF8( "‹" )
                                                               : wxString::FromUTF8( "›" ),
                                                      FLAT_BUTTON::KIND::GHOST );
                arrow->SetSquare( FromDIP( 24 ) );
                arrow->SetToolTip( step < 0 ? T( "Aviso anterior" ) : T( "Aviso siguiente" ) );
                arrow->Bind( wxEVT_BUTTON, [aStep, step]( wxCommandEvent& ) { aStep( step ); } );

                if( step > 0 )
                {
                    kindRow->Add( MakeLabel( body,
                                             wxString::Format( T( "%d de %d" ),
                                                               static_cast<int>( aIndex ) + 1,
                                                               static_cast<int>( aCount ) ),
                                             theme.Muted(), theme.SmallFont() ),
                                  0, wxALIGN_CENTER_VERTICAL | wxLEFT | wxRIGHT, FromDIP( 4 ) );
                }

                kindRow->Add( arrow, 0, wxALIGN_CENTER_VERTICAL );
            }

            // Mismo ancho en todos, para que las flechas no se muevan bajo el ratón.
            col->AddSpacer( 0 );
            col->SetMinSize( wxSize( width, -1 ) );
        }

        col->Add( kindRow, 0, wxEXPAND | wxBOTTOM, FromDIP( 4 ) );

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

    /// En aCorner si se pasa de un aviso a otro; así no salta de sitio.
    void PlaceAt( const wxPoint& aCorner )
    {
        wxSize  size = GetSize();
        wxPoint pos = aCorner;
        int     display = wxDisplay::GetFromPoint( aCorner );
        wxRect  area = wxDisplay( display == wxNOT_FOUND ? 0 : display ).GetClientArea();
        pos.y = std::max( area.y, std::min( pos.y, area.GetBottom() - size.y ) );
        Move( pos );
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
        m_travelTimer( this ),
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

    if( auto it = Locators().find( aEditor + wxS( "-part" ) ); it != Locators().end() )
        m_partLocator = it->second( aFrame );

    if( auto it = Locators().find( aEditor + wxS( "-sheet" ) ); it != Locators().end() )
        m_sheetLocator = it->second( aFrame );

    if( auto it = Pickers().find( aEditor ); it != Pickers().end() )
        m_picker = it->second( aFrame );

    if( auto it = Revealers().find( aEditor ); it != Revealers().end() )
        m_revealer = it->second( aFrame );

    Bind( wxEVT_TIMER, &CANVAS_LINK::onHoverTimer, this, m_hoverTimer.GetId() );
    Bind( wxEVT_TIMER, &CANVAS_LINK::onPollTimer, this, m_pollTimer.GetId() );
    Bind( wxEVT_TIMER, &CANVAS_LINK::onTravelTimer, this, m_travelTimer.GetId() );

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
    // salvo el clic con la tecla elegida sobre una marca y el clic sobre un interruptor
    // de la simulación viva, todo sigue hacia KiCad.
    canvas->Bind( wxEVT_MOTION, &CANVAS_LINK::onMotion, this );
    canvas->Bind( wxEVT_LEFT_DOWN, &CANVAS_LINK::onLeftDown, this );
    canvas->Bind( wxEVT_LEFT_DCLICK, &CANVAS_LINK::onLeftDown, this );
    canvas->Bind( wxEVT_LEFT_UP, &CANVAS_LINK::onLeftUp, this );
    canvas->Bind( wxEVT_MOUSEWHEEL, &CANVAS_LINK::onWheel, this );
    canvas->Bind( wxEVT_LEAVE_WINDOW, &CANVAS_LINK::onLeave, this );
    m_attached = true;
}


void CANVAS_LINK::Detach()
{
    m_hoverTimer.Stop();
    m_pollTimer.Stop();
    m_travelTimer.Stop();
    hidePopup();

    if( !m_attached || !m_frame )
        return;

    if( EDA_DRAW_PANEL_GAL* canvas = m_frame->GetCanvas() )
    {
        canvas->Unbind( wxEVT_MOTION, &CANVAS_LINK::onMotion, this );
        canvas->Unbind( wxEVT_LEFT_DOWN, &CANVAS_LINK::onLeftDown, this );
        canvas->Unbind( wxEVT_LEFT_DCLICK, &CANVAS_LINK::onLeftDown, this );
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
    m_hover.clear();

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


void CANVAS_LINK::SetCable( const std::optional<SIM_PROBE>& aCable )
{
    if( !aCable && !m_cable )
        return;

    m_cable = aCable;
    relocate();
}


void CANVAS_LINK::SetSwitches( const std::vector<SIM_SWITCH>& aSwitches )
{
    if( aSwitches.empty() && m_switches.empty() )
        return;

    m_switches = aSwitches;

    if( m_switches.empty() )
        m_travel.Clear();

    moveContacts();
    relocate();
}


/// Manda cada palanca a donde toca y pone en marcha la animación si alguna se mueve.
void CANVAS_LINK::moveContacts()
{
    const double now = WallSeconds();

    for( const SIM_SWITCH& s : m_switches )
        m_travel.Send( s.ref, s.Moved(), now );

    if( m_travel.Moving( now ) && !m_travelTimer.IsRunning() )
        m_travelTimer.Start( 15 );
}


void CANVAS_LINK::SetBurned( const std::vector<std::string>& aRefs )
{
    if( aRefs.empty() && m_blasts.All().empty() )
        return;

    m_blasts.Set( aRefs, WallSeconds() );

    if( m_blasts.Moving( WallSeconds() ) && !m_travelTimer.IsRunning() )
        m_travelTimer.Start( 15 );

    relocate();
}


void CANVAS_LINK::onTravelTimer( wxTimerEvent& )
{
    const double now = WallSeconds();

    if( !m_travel.Moving( now ) && !m_blasts.Moving( now ) )
        m_travelTimer.Stop();

    redraw();
}


/// Dónde está cada interruptor ahora mismo: la persona puede haberlo movido.
int CANVAS_LINK::switchAt( const wxPoint& aScreenPos )
{
    if( m_switches.empty() || !m_partLocator || !m_frame || !m_frame->GetCanvas() )
        return -1;

    KIGFX::VIEW*   view = m_frame->GetCanvas()->GetView();
    const VECTOR2D world = view->ToWorld( VECTOR2D( aScreenPos.x, aScreenPos.y ) );
    const double   slack = 4 * view->ToWorld( 1.0 );

    for( size_t i = 0; i < m_switches.size(); ++i )
    {
        if( m_switches[i].relay )
            continue;

        PROBLEM query;
        query.nearRef = m_switches[i].ref;

        for( const MARK_SPOT& spot : m_partLocator( query ) )
        {
            PROBLEM_AREA area{ spot.box.GetLeft(), spot.box.GetTop(), spot.box.GetRight(),
                               spot.box.GetBottom() };

            if( area.Contains( world.x, world.y, slack ) )
                return static_cast<int>( i );
        }
    }

    return -1;
}


void CANVAS_LINK::turnSwitch( const std::string& aRef, bool aClosed )
{
    for( SIM_SWITCH& s : m_switches )
    {
        if( s.ref == aRef )
            s.closed = aClosed; // se ve al instante, sin esperar al motor
    }

    moveContacts();
    relocate();

    if( OnSwitch )
        OnSwitch( aRef, aClosed );
}


void CANVAS_LINK::releaseSwitch()
{
    if( !m_finger.Down() )
        return;

    const std::string ref = m_finger.Ref();

    if( m_finger.Release( WallSeconds() ) )
        turnSwitch( ref, m_finger.Before() );
}


void CANVAS_LINK::relocate()
{
    m_switchSpots.assign( m_switches.size(), {} );

    for( size_t i = 0; i < m_switches.size() && m_partLocator; ++i )
    {
        PROBLEM query;
        query.nearRef = m_switches[i].ref;
        m_switchSpots[i] = m_partLocator( query );
    }

    m_blastSpots.clear();

    for( const auto& [ref, since] : m_blasts.All() )
    {
        PROBLEM query;
        query.nearRef = ref;

        if( m_partLocator )
        {
            for( const MARK_SPOT& spot : m_partLocator( query ) )
                m_blastSpots.emplace_back( spot.box, since );
        }
    }

    m_probeSpots.clear();
    if( m_frame )
    {
        std::vector<SIM_PROBE> all = m_probes;

        if( m_cable )
            all.push_back( *m_cable );

        for( const auto& probe : all )
        {
            MARK_SPOT spot;
            bool      found = false;

            // Donde la soltó la persona, si ahí sigue estando lo que mide.
            if( probe.placed && m_picker )
            {
                const VECTOR2D     at( probe.x, probe.y );
                const PROBE_TARGET under = m_picker( at, 0.3 * m_frame->GetIuScale().IU_PER_MM,
                                                     probe.Current() );
                found = SameNet( under.net, probe.net );
                spot.center = at;
            }

            if( !found )
            {
                PROBLEM query;
                query.nets = { probe.OnPart() ? probe.Through() : probe.net };
                query.nearRef = probe.OnPart() ? probe.Part() : probe.net;
                const LOCATOR& locate = probe.OnPart() ? m_partLocator : m_probeLocator;
                auto           spots = locate ? locate( query ) : std::vector<MARK_SPOT>();

                if( spots.empty() && probe.Cable() && m_sheetLocator )
                    spots = m_sheetLocator( query );

                if( spots.empty() )
                    continue;

                // Se movió el cable: al punto de su red más cercano a donde estaba.
                const VECTOR2D at( probe.x, probe.y );
                spot.center = spots.front().center;

                for( const MARK_SPOT& other : spots )
                {
                    if( probe.placed && ( other.center - at ).EuclideanNorm()
                                                < ( spot.center - at ).EuclideanNorm() )
                        spot.center = other.center;
                }
            }

            for( const auto& existing : m_probeSpots )
                if( ( existing.first.center - spot.center ).EuclideanNorm() < 1 )
                    ++spot.stack;

            m_probeSpots.emplace_back( spot, probe );
        }
    }

    m_spots.assign( m_problems.size(), {} );

    for( size_t i = 0; i < m_problems.size() && m_locator; ++i )
        m_spots[i] = m_locator( m_problems[i] );

    if( m_frame )
        m_screen = m_frame->GetScreen();

    redraw();
}


void CANVAS_LINK::redraw()
{
    if( !m_frame || !m_frame->GetCanvas() )
        return;

    m_item->iuPerMm = m_frame->GetIuScale().IU_PER_MM;
    m_item->marks.clear();
    m_item->points.clear();
    m_item->switches.clear();
    m_item->selected = m_selected;

    // Con la ventanita abierta se ilumina el aviso que muestra, también al pasar de uno a otro.
    m_item->hover = m_popup ? m_popupProblem : m_hover.empty() ? -1 : m_hover.front();

    for( size_t i = 0; i < m_switchSpots.size(); ++i )
    {
        for( const MARK_SPOT& spot : m_switchSpots[i] )
        {
            DRAW_SWITCH s;
            s.box = spot.box;
            s.closed = m_switches[i].closed;
            s.hover = static_cast<int>( i ) == m_overSwitch;
            s.relay = m_switches[i].relay;

            const auto drawing = m_switches[i].units.find( spot.unit );

            if( drawing != m_switches[i].units.end() && spot.place )
            {
                s.drawing = &drawing->second;
                s.spot = &spot;
                s.travel = m_travel.At( m_switches[i].ref, WallSeconds() );
                m_item->switches.push_back( s );
                continue;
            }

            if( s.relay )
                continue;

            // Con tres pines el común es el 2 y siempre conduce hacia un lado.
            if( spot.pins.size() == 2 && s.closed )
                s.contacts.emplace_back( spot.pins[0], spot.pins[1] );
            else if( spot.pins.size() == 3 )
                s.contacts.emplace_back( spot.pins[1], spot.pins[s.closed ? 2 : 0] );

            m_item->switches.push_back( s );
        }
    }

    for( size_t i = 0; i < m_probeSpots.size(); ++i )
    {
        const auto& [spot, probe] = m_probeSpots[i];

        if( static_cast<int>( i ) != m_dragFrom )
            m_item->marks.push_back( { ISSUE_KIND::SIGNAL, spot, true, false, probe.tip, probe.channel } );
    }

    m_item->blasts.clear();

    for( const auto& [box, since] : m_blastSpots )
        m_item->blasts.push_back( { box, WallSeconds() - since } );

    m_item->ghost = DRAW_GHOST();

    if( m_drag )
    {
        const wxColour c = TraceColour( m_drag->channel );
        const bool     over = !m_dragTarget.net.empty();
        DRAW_GHOST&    ghost = m_item->ghost;
        ghost.shown = true;
        ghost.target = m_dragTarget;
        ghost.colour = over ? KIGFX::COLOR4D( c.Red() / 255., c.Green() / 255., c.Blue() / 255., 1. )
                            : KIGFX::COLOR4D( 0.6, 0.6, 0.6, 0.8 );
        ghost.mark.kind = ISSUE_KIND::SIGNAL;
        ghost.mark.spot.center = over ? m_dragTarget.point : m_dragPoint;
        ghost.mark.probe = m_drag->tip;
    }

    for( size_t i = 0; i < m_spots.size(); ++i )
    {
        for( const MARK_SPOT& spot : m_spots[i] )
        {
            const int index = static_cast<int>( i );
            m_item->points.push_back( { spot.center.x, spot.center.y, index, m_problems[i].kind } );

            // La zona solo se ilumina en el aviso elegido o bajo el ratón: todas a la vez
            // se encimaban y tapaban la placa.
            if( spot.hasBox && ( index == m_selected || index == m_item->hover ) )
            {
                DRAW_MARK mark{ m_problems[i].kind, spot };
                mark.selected = index == m_selected;
                mark.hover = index == m_item->hover;
                m_item->marks.push_back( mark );
            }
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


std::vector<int> CANVAS_LINK::hitAt( const wxPoint& aScreenPos ) const
{
    if( !m_frame || !m_frame->GetCanvas() )
        return {};

    KIGFX::VIEW* view = m_frame->GetCanvas()->GetView();
    VECTOR2D     world = view->ToWorld( VECTOR2D( aScreenPos.x, aScreenPos.y ) );
    const double px = view->ToWorld( 1.0 );

    // Los círculos se juntan igual que al dibujarlos.
    std::vector<MARK_SHAPE>         shapes;
    const double                    size = MarkScale( px / m_item->iuPerMm );
    const std::vector<MARK_CLUSTER> clusters = ClusterMarks( m_item->points, CLUSTER_PX * size * px );

    for( const MARK_CLUSTER& cluster : clusters )
    {
        MARK_SHAPE shape;
        shape.cx = cluster.x;
        shape.cy = cluster.y;
        shape.radius = 11 * size * px;
        shapes.push_back( shape );
    }

    if( int hit = HitMark( shapes, world.x, world.y, 4 * px ); hit >= 0 )
        return clusters[hit].problems;

    // La única zona que se queda a la vista es la del aviso elegido.
    if( m_selected >= 0 && m_selected < static_cast<int>( m_spots.size() ) )
    {
        for( const MARK_SPOT& spot : m_spots[m_selected] )
        {
            PROBLEM_AREA area{ spot.box.GetLeft(), spot.box.GetTop(), spot.box.GetRight(),
                               spot.box.GetBottom() };

            if( spot.hasBox && area.Contains( world.x, world.y, 4 * px ) )
                return { m_selected };
        }
    }

    return {};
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


int CANVAS_LINK::probeAt( const wxPoint& aClient ) const
{
    if( !m_frame || !m_frame->GetCanvas() )
        return -1;

    KIGFX::VIEW*   view = m_frame->GetCanvas()->GetView();
    const VECTOR2D world = view->ToWorld( VECTOR2D( aClient.x, aClient.y ) );
    const double   px = view->ToWorld( 1.0 );

    for( size_t i = m_probeSpots.size(); i-- > 0; )
    {
        const MARK_SPOT& spot = m_probeSpots[i].first;
        const VECTOR2D   center = spot.center + VECTOR2D( spot.stack * BANG_STEP_PX * px, 0 );

        if( ( center - world ).EuclideanNorm() < 11 * px )
            return static_cast<int>( i );
    }

    return -1;
}


PROBE_TARGET CANVAS_LINK::pick( const wxPoint& aClient, char aTip ) const
{
    if( !m_picker || !m_frame || !m_frame->GetCanvas() )
        return {};

    KIGFX::VIEW*   view = m_frame->GetCanvas()->GetView();
    const VECTOR2D world = view->ToWorld( VECTOR2D( aClient.x, aClient.y ) );

    // Un cable se enchufa en la pieza que está justo debajo, no en la pata más cercana.
    if( aTip == 'u' || aTip == 's' )
    {
        PROBE_TARGET part = m_picker( world, 0, true );
        part.net = part.net.substr( 0, part.net.find( '|' ) );
        part.point = part.box.GetCenter();

        // En un cuadro, el conector que lleva dentro.
        for( const auto& [tip, ref] : m_ports )
        {
            if( !part.net.empty() || tip != aTip || !m_sheetLocator )
                continue;

            PROBLEM query;
            query.nearRef = ref;

            for( const MARK_SPOT& spot : m_sheetLocator( query ) )
            {
                if( spot.box.Contains( world ) )
                {
                    part.part = true;
                    part.net = ref;
                    part.box = spot.box;
                    part.point = spot.center;
                }
            }
        }

        part.plug = !part.net.empty();
        return part;
    }

    return m_picker( world, 14 * view->ToWorld( 1.0 ), aTip == 'a' );
}


wxString CANVAS_LINK::DragProbe( const SIM_PROBE& aProbe, const wxPoint& aScreen )
{
    if( !m_frame || !m_frame->GetCanvas() )
        return wxEmptyString;

    EDA_DRAW_PANEL_GAL* canvas = m_frame->GetCanvas();
    const wxPoint       at = canvas->ScreenToClient( aScreen );

    if( !canvas->GetClientRect().Contains( at ) )
    {
        // Todavía sobre el panel: aún no hay nada que enseñar en el lienzo.
        if( m_drag )
        {
            m_drag.reset();
            m_dragTarget = {};
            redraw();
        }

        return wxEmptyString;
    }

    m_drag = aProbe;
    m_dragTarget = pick( at, aProbe.tip );
    m_dragPoint = canvas->GetView()->ToWorld( VECTOR2D( at.x, at.y ) );
    redraw();

    if( m_dragTarget.net.empty() )
        return wxEmptyString;

    const wxString name = U( NetLabel( m_dragTarget.net ) );

    if( aProbe.Cable() )
        return wxString::Format( T( "Enchufar en %s" ), name );

    return m_dragTarget.part ? wxString::Format( T( "Corriente de %s" ), name ) : name;
}


std::optional<SIM_PROBE> CANVAS_LINK::DropProbe( const wxPoint& aScreen )
{
    std::optional<SIM_PROBE> dropped;

    if( m_drag )
        DragProbe( SIM_PROBE( *m_drag ), aScreen );

    if( m_drag && !m_dragTarget.net.empty() )
    {
        dropped = m_drag;
        dropped->net = m_dragTarget.net;
        dropped->placed = true;
        dropped->x = m_dragTarget.point.x;
        dropped->y = m_dragTarget.point.y;
    }

    CancelDrag();
    return dropped;
}


void CANVAS_LINK::CancelDrag()
{
    m_drag.reset();
    m_dragTarget = {};
    m_dragFrom = -1;
    redraw();
}


void CANVAS_LINK::onMotion( wxMouseEvent& aEvent )
{
    if( m_dragFrom >= 0 )
    {
        if( aEvent.LeftIsDown() && m_dragFrom < static_cast<int>( m_probeSpots.size() ) )
        {
            const SIM_PROBE probe = m_probeSpots[m_dragFrom].second;
            DragProbe( probe, m_frame->GetCanvas()->ClientToScreen( aEvent.GetPosition() ) );
            return;
        }

        CancelDrag();
        m_eatLeftUp = false;
    }

    if( m_finger.Down() )
    {
        if( aEvent.LeftIsDown() )
            return; // con el dedo puesto no se arrastra nada

        releaseSwitch();
        m_eatLeftUp = false;
    }

    aEvent.Skip();

    if( const int over = aEvent.Dragging() ? -1 : switchAt( aEvent.GetPosition() );
        over != m_overSwitch )
    {
        m_overSwitch = over;
        redraw();
    }

    std::vector<int> hit;

    if( !aEvent.Dragging() )
        hit = hitAt( aEvent.GetPosition() );

    if( hit != m_hover )
    {
        m_hover = hit;
        redraw();
    }

    // La ventanita sale cuando el ratón se queda quieto sobre una marca.
    if( !hit.empty() && !( m_popup && m_popupGroup == hit ) )
        m_hoverTimer.StartOnce( 450 );
    else
        m_hoverTimer.Stop();
}


void CANVAS_LINK::onLeftDown( wxMouseEvent& aEvent )
{
    m_eatLeftUp = false;

    if( !aEvent.HasAnyModifiers() )
    {
        // Una sonda ya puesta se agarra y se lleva a otro cable.
        if( const int probe = m_picker ? probeAt( aEvent.GetPosition() ) : -1; probe >= 0 )
        {
            m_dragFrom = probe;
            m_dragStart = aEvent.GetPosition();
            m_eatLeftUp = true;
            hidePopup();
            return;
        }

        if( const int i = switchAt( aEvent.GetPosition() ); i >= 0 )
        {
            // Con la simulación en marcha el interruptor se acciona, no se edita.
            const SIM_SWITCH target = m_switches[i];
            m_eatLeftUp = true;
            hidePopup();
            turnSwitch( target.ref,
                        m_finger.Press( target, WallSeconds() ) );
            return;
        }
    }

    // El segundo clic de un doble clic solo se atiende aquí si es de un interruptor.
    if( aEvent.LeftDClick() )
    {
        aEvent.Skip();
        return;
    }

    std::vector<int> hit;

    if( keyDown( aEvent ) )
        hit = hitAt( aEvent.GetPosition() );

    if( hit.empty() )
    {
        if( m_popup && m_popupPinned )
            hidePopup();

        aEvent.Skip();
        return;
    }

    // Clic con la tecla sobre una marca: es para la IA, no para KiCad.
    m_eatLeftUp = true;
    m_selected = hit.front();
    redraw();
    showPopup( hit, 0, true );

    if( OnPick )
        OnPick( hit.front() );
}


void CANVAS_LINK::onLeftUp( wxMouseEvent& aEvent )
{
    releaseSwitch();

    if( m_dragFrom >= 0 )
    {
        const wxPoint moved = aEvent.GetPosition() - m_dragStart;
        const bool    dragged = std::abs( moved.x ) + std::abs( moved.y ) > 4;
        const int     from = m_dragFrom;

        if( dragged && m_drag && from < static_cast<int>( m_probeSpots.size() ) )
        {
            const SIM_PROBE before = m_probeSpots[from].second;
            const auto      after = DropProbe(
                    m_frame->GetCanvas()->ClientToScreen( aEvent.GetPosition() ) );

            // Soltarla donde no hay nada la deja donde estaba.
            if( after && after->Cable() )
            {
                if( OnCableMoved )
                    OnCableMoved( *after );
            }
            else if( after && OnProbeMoved )
                OnProbeMoved( before, *after );
        }
        else
        {
            CancelDrag();
        }
    }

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
    releaseSwitch();

    if( m_dragFrom >= 0 )
        CancelDrag();

    if( !m_hover.empty() || m_overSwitch >= 0 )
    {
        m_hover.clear();
        m_overSwitch = -1;
        redraw();
    }

    aEvent.Skip();
}


void CANVAS_LINK::onHoverTimer( wxTimerEvent& )
{
    if( m_hover.empty() || !m_frame || wxGetMouseState().LeftIsDown() )
        return;

    showPopup( m_hover, 0, false );
}


void CANVAS_LINK::showPopup( std::vector<int> aGroup, size_t aIndex, bool aPinned )
{
    // Al pasar de un aviso a otro del grupo, la ventanita nueva sale donde estaba la vieja.
    const bool    stepping = m_popup && m_popupGroup == aGroup;
    const wxPoint corner = stepping ? m_popup->GetPosition() : wxPoint();

    hidePopup();

    if( aIndex >= aGroup.size() )
        return;

    const int aProblem = aGroup[aIndex];

    if( aProblem < 0 || aProblem >= static_cast<int>( m_problems.size() ) || !m_frame )
        return;

    m_popup = new MARK_POPUP(
            m_frame, m_problems[aProblem], aIndex, aGroup.size(),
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
            },
            [this, aGroup, aIndex, aPinned]( int aStep )
            {
                const size_t next = ( aIndex + aGroup.size() + aStep ) % aGroup.size();
                CallAfter( [this, aGroup, next, aPinned]() { showPopup( aGroup, next, aPinned ); } );
            } );

    if( stepping )
        m_popup->PlaceAt( corner );
    else
        m_popup->PlaceNear( wxGetMousePosition() );

    m_popup->Show();
    m_popupGroup = std::move( aGroup );
    m_popupProblem = aProblem;
    m_popupPinned = aPinned;
    m_awayTicks = 0;
    redraw();
}


void CANVAS_LINK::hidePopup()
{
    if( m_popup )
    {
        m_popup->Hide();
        m_popup->Destroy();
        m_popup = nullptr;
        redraw();
    }

    m_popupGroup.clear();
    m_popupPinned = false;
}


void CANVAS_LINK::onPollTimer( wxTimerEvent& )
{
    if( !m_frame )
        return;

    // Al cambiar de hoja cambian las marcas; al editar, las sondas y los avisos van con su
    // cable o su pieza.
    const int edits = 100003 * m_frame->GetUndoCommandCount() + m_frame->GetRedoCommandCount();

    if( m_frame->GetScreen() != m_screen || edits != m_edits )
    {
        m_edits = edits;
        relocate();
    }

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
    bool    over = keep.Contains( mouse ) || ( !m_hover.empty() && m_hover == m_popupGroup );

    m_awayTicks = over ? 0 : m_awayTicks + 1;

    if( m_awayTicks >= ( m_popupPinned ? 6 : 2 ) )
        hidePopup();
}

} // namespace AI_DOCK
