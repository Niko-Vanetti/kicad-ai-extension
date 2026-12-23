/*
 * KiCad AI - paneles nativos de IA para KiCad
 * Copyright (C) 2026 Niko Vanetti y colaboradores
 * SPDX-License-Identifier: GPL-3.0-or-later
 */

#include "ai_dock_theme.h"

#include <initializer_list>
#include <memory>
#include <utility>

#include <wx/brush.h>
#include <wx/pen.h>
#include <wx/settings.h>
#include <wx/textctrl.h>
#include <wx/window.h>

namespace AI_DOCK
{

static std::unique_ptr<THEME> s_theme;

static constexpr double PI = 3.14159265358979323846;


THEME::THEME()
{
    // El fondo que KiCad usa en sus paneles acoplados (Propiedades, Apariencia).
    // En Windows con tema oscuro y en GTK oscuro ya llega oscuro.
    wxColour bg = wxSystemSettings::GetColour( wxSYS_COLOUR_BTNFACE );

    if( !bg.IsOk() )
        bg = wxColour( 0x1E, 0x1E, 0x1E );

    m_palette = MakePalette( FromWx( bg ) );
}


const THEME& THEME::Get()
{
    if( !s_theme )
        s_theme.reset( new THEME() );

    return *s_theme;
}


void THEME::Refresh()
{
    s_theme.reset( new THEME() );
}


wxFont THEME::Font() const
{
    return wxSystemSettings::GetFont( wxSYS_DEFAULT_GUI_FONT );
}


wxFont THEME::SmallFont() const
{
    wxFont f = Font();
    f.SetFractionalPointSize( f.GetFractionalPointSize() * 0.88 );
    return f;
}


wxFont THEME::BoldFont() const
{
    wxFont f = Font();
    f.SetWeight( wxFONTWEIGHT_SEMIBOLD );
    return f;
}


wxFont THEME::MonoFont() const
{
    wxFont f( wxFontInfo( Font().GetFractionalPointSize() ).Family( wxFONTFAMILY_TELETYPE ) );
    return f;
}


void ApplyTheme( wxWindow* aWindow )
{
    if( !aWindow )
        return;

    const THEME& theme = THEME::Get();

    aWindow->SetBackgroundColour( theme.Bg0() );
    aWindow->SetForegroundColour( theme.Text() );

    for( wxWindow* child : aWindow->GetChildren() )
    {
        // Las cajas de texto llevan el fondo de caja, no el del panel.
        if( wxTextCtrl* text = dynamic_cast<wxTextCtrl*>( child ) )
        {
            text->SetBackgroundColour( theme.Bg3() );
            text->SetForegroundColour( theme.Text() );
            continue;
        }

        ApplyTheme( child );
    }
}


void FillRoundRect( wxGraphicsContext* aGc, const wxRect2DDouble& aRect, double aRadius,
                    const wxColour& aFill, const wxColour& aBorder )
{
    if( !aGc )
        return;

    aGc->SetBrush( aFill.IsOk() ? wxBrush( aFill ) : *wxTRANSPARENT_BRUSH );
    aGc->SetPen( aBorder.IsOk() ? wxPen( aBorder, 1 ) : *wxTRANSPARENT_PEN );
    aGc->DrawRoundedRectangle( aRect.m_x + 0.5, aRect.m_y + 0.5, aRect.m_width - 1,
                               aRect.m_height - 1, aRadius );
}


void DrawIcon( wxGraphicsContext* aGc, ICON aIcon, const wxRect2DDouble& aBox,
               const wxColour& aColor )
{
    if( !aGc || aIcon == ICON::NONE )
        return;

    const double s = std::min( aBox.m_width, aBox.m_height );
    const double x = aBox.m_x + ( aBox.m_width - s ) / 2;
    const double y = aBox.m_y + ( aBox.m_height - s ) / 2;
    const double w = std::max( 1.4, s / 11.0 );

    auto P = [&]( double fx, double fy )
    {
        return wxPoint2DDouble( x + fx * s, y + fy * s );
    };

    wxGraphicsPen gpen = aGc->CreatePen( wxGraphicsPenInfo( aColor ).Width( w )
                                                 .Cap( wxCAP_ROUND ).Join( wxJOIN_ROUND ) );
    aGc->SetPen( gpen );
    aGc->SetBrush( *wxTRANSPARENT_BRUSH );

    wxGraphicsPath path = aGc->CreatePath();

    switch( aIcon )
    {
    case ICON::SPARKLE:
    {
        // Estrella de cuatro puntas con lados curvos y una pequeña al lado.
        auto star = [&]( double cx, double cy, double r )
        {
            wxGraphicsPath p = aGc->CreatePath();
            p.MoveToPoint( P( cx, cy - r ) );
            p.AddQuadCurveToPoint( x + cx * s, y + cy * s, x + ( cx + r ) * s, y + cy * s );
            p.AddQuadCurveToPoint( x + cx * s, y + cy * s, x + cx * s, y + ( cy + r ) * s );
            p.AddQuadCurveToPoint( x + cx * s, y + cy * s, x + ( cx - r ) * s, y + cy * s );
            p.AddQuadCurveToPoint( x + cx * s, y + cy * s, x + cx * s, y + ( cy - r ) * s );
            p.CloseSubpath();
            aGc->SetBrush( wxBrush( aColor ) );
            aGc->SetPen( *wxTRANSPARENT_PEN );
            aGc->FillPath( p );
        };

        star( 0.42, 0.55, 0.40 );
        star( 0.80, 0.20, 0.17 );
        return;
    }

    case ICON::TRACE:
    {
        // Mismas coordenadas que recursos/trace-pcb-marca.svg, recortadas a la marca.
        auto at = [&]( double px, double py )
        {
            return P( ( px - 65 ) / 370.0, ( py - 67 ) / 370.0 );
        };

        auto line = [&]( std::initializer_list<std::pair<double, double>> aPoints )
        {
            wxGraphicsPath p = aGc->CreatePath();
            bool           first = true;

            for( const auto& [px, py] : aPoints )
            {
                if( first )
                    p.MoveToPoint( at( px, py ) );
                else
                    p.AddLineToPoint( at( px, py ) );

                first = false;
            }

            aGc->StrokePath( p );
        };

        aGc->SetPen( aGc->CreatePen( wxGraphicsPenInfo( aColor ).Width( s * 50 / 370.0 )
                                             .Cap( wxCAP_ROUND ).Join( wxJOIN_ROUND ) ) );
        line( { { 206, 236 }, { 172, 202 }, { 136, 202 }, { 88, 250 }, { 88, 322 }, { 136, 370 },
                { 172, 370 }, { 344, 198 } } );
        line( { { 306, 336 }, { 340, 370 }, { 376, 370 }, { 424, 322 }, { 424, 262 } } );

        // La vía, en el ámbar de la familia Trace.
        const wxPoint2DDouble via = at( 388, 154 );
        const double          r = s * 30 / 370.0;
        aGc->SetPen( aGc->CreatePen( wxGraphicsPenInfo( wxColour( 0xF2, 0xA9, 0x3B ) )
                                             .Width( s * 28 / 370.0 ) ) );
        aGc->DrawEllipse( via.m_x - r, via.m_y - r, r * 2, r * 2 );
        return;
    }

    case ICON::SEND:
        path.MoveToPoint( P( 0.50, 0.82 ) );
        path.AddLineToPoint( P( 0.50, 0.20 ) );
        path.MoveToPoint( P( 0.24, 0.45 ) );
        path.AddLineToPoint( P( 0.50, 0.18 ) );
        path.AddLineToPoint( P( 0.76, 0.45 ) );
        break;

    case ICON::ATTACH:
        path.MoveToPoint( P( 0.62, 0.30 ) );
        path.AddLineToPoint( P( 0.34, 0.62 ) );
        path.AddArc( x + 0.42 * s, y + 0.69 * s, 0.11 * s, PI * 0.75, PI * 1.75, false );
        path.AddLineToPoint( P( 0.76, 0.36 ) );
        path.AddArc( x + 0.66 * s, y + 0.27 * s, 0.14 * s, PI * 0.25, PI * 1.25, false );
        path.AddLineToPoint( P( 0.22, 0.62 ) );
        break;

    case ICON::NEW_CHAT:
        path.AddRoundedRectangle( x + 0.14 * s, y + 0.22 * s, 0.56 * s, 0.56 * s, 0.10 * s );
        path.MoveToPoint( P( 0.80, 0.08 ) );
        path.AddLineToPoint( P( 0.46, 0.42 ) );
        break;

    case ICON::PLAY:
    {
        wxGraphicsPath tri = aGc->CreatePath();
        tri.MoveToPoint( P( 0.30, 0.18 ) );
        tri.AddLineToPoint( P( 0.82, 0.50 ) );
        tri.AddLineToPoint( P( 0.30, 0.82 ) );
        tri.CloseSubpath();
        aGc->SetBrush( wxBrush( aColor ) );
        aGc->SetPen( *wxTRANSPARENT_PEN );
        aGc->FillPath( tri );
        return;
    }

    case ICON::PAUSE:
        aGc->SetBrush( wxBrush( aColor ) );
        aGc->SetPen( *wxTRANSPARENT_PEN );
        aGc->DrawRoundedRectangle( x + 0.24 * s, y + 0.18 * s, 0.17 * s, 0.64 * s, 0.03 * s );
        aGc->DrawRoundedRectangle( x + 0.59 * s, y + 0.18 * s, 0.17 * s, 0.64 * s, 0.03 * s );
        return;

    case ICON::STEP:
    {
        wxGraphicsPath tri = aGc->CreatePath();
        tri.MoveToPoint( P( 0.18, 0.20 ) );
        tri.AddLineToPoint( P( 0.62, 0.50 ) );
        tri.AddLineToPoint( P( 0.18, 0.80 ) );
        tri.CloseSubpath();
        aGc->SetBrush( wxBrush( aColor ) );
        aGc->SetPen( *wxTRANSPARENT_PEN );
        aGc->FillPath( tri );
        aGc->DrawRoundedRectangle( x + 0.68 * s, y + 0.20 * s, 0.14 * s, 0.60 * s, 0.03 * s );
        return;
    }

    case ICON::RESET:
        path.AddArc( x + 0.50 * s, y + 0.52 * s, 0.30 * s, -PI * 0.25, PI * 1.35, true );
        path.MoveToPoint( P( 0.72, 0.12 ) );
        path.AddLineToPoint( P( 0.72, 0.32 ) );
        path.AddLineToPoint( P( 0.52, 0.32 ) );
        break;

    case ICON::CHEVRON_DOWN:
        path.MoveToPoint( P( 0.25, 0.38 ) );
        path.AddLineToPoint( P( 0.50, 0.63 ) );
        path.AddLineToPoint( P( 0.75, 0.38 ) );
        break;

    case ICON::PROBE_PLUS:
    case ICON::PROBE_MINUS:
    {
        aGc->SetBrush( wxBrush( aColor ) );
        aGc->SetPen( *wxTRANSPARENT_PEN );
        aGc->DrawEllipse( x + 0.08 * s, y + 0.08 * s, 0.84 * s, 0.84 * s );

        wxColour mark = ( aColor.GetLuminance() > 0.55 ) ? *wxBLACK : *wxWHITE;
        aGc->SetPen( aGc->CreatePen( wxGraphicsPenInfo( mark ).Width( w ).Cap( wxCAP_ROUND ) ) );
        aGc->StrokeLine( x + 0.30 * s, y + 0.50 * s, x + 0.70 * s, y + 0.50 * s );

        if( aIcon == ICON::PROBE_PLUS )
            aGc->StrokeLine( x + 0.50 * s, y + 0.30 * s, x + 0.50 * s, y + 0.70 * s );

        return;
    }

    case ICON::CLOSE:
        path.MoveToPoint( P( 0.28, 0.28 ) );
        path.AddLineToPoint( P( 0.72, 0.72 ) );
        path.MoveToPoint( P( 0.72, 0.28 ) );
        path.AddLineToPoint( P( 0.28, 0.72 ) );
        break;

    case ICON::NONE:
        return;
    }

    aGc->StrokePath( path );
}

} // namespace AI_DOCK
