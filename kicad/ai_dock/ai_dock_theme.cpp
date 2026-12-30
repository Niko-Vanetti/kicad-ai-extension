/*
 * KiCad AI - paneles nativos de IA para KiCad
 * Copyright (C) 2026 Niko Vanetti y colaboradores
 * SPDX-License-Identifier: GPL-3.0-or-later
 */

#include "ai_dock_theme.h"

#include <cmath>
#include <memory>
#include <utility>
#include <vector>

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


void DrawTraceMark( wxGraphicsContext* aGc, const wxRect2DDouble& aBox, const wxColour& aColor,
                    const TRACE_FRAME& aFrame )
{
    if( !aGc )
        return;

    // Mismas coordenadas que recursos/trace-pcb-marca.svg, recortadas a la marca (370 de lado).
    using POINTS = std::vector<std::pair<double, double>>;

    static const POINTS right = { { 424, 262 }, { 424, 322 }, { 376, 370 }, { 340, 370 }, { 306, 336 } };
    static const POINTS left = { { 206, 236 }, { 172, 202 }, { 136, 202 }, { 88, 250 }, { 88, 322 },
                                 { 136, 370 }, { 172, 370 }, { 344, 198 } };
    constexpr double    GAP = 41;   // hueco entre los dos trazos

    const double s = std::min( aBox.m_width, aBox.m_height );
    const double x = aBox.m_x + ( aBox.m_width - s ) / 2;
    const double y = aBox.m_y + ( aBox.m_height - s ) / 2;

    auto at = [&]( double px, double py )
    {
        return wxPoint2DDouble( x + ( px - 65 ) / 370.0 * s, y + ( py - 67 ) / 370.0 * s );
    };

    auto length = []( const POINTS& aPoints )
    {
        double total = 0;

        for( size_t i = 1; i < aPoints.size(); ++i )
            total += std::hypot( aPoints[i].first - aPoints[i - 1].first,
                                 aPoints[i].second - aPoints[i - 1].second );

        return total;
    };

    // Dibuja de aFrom a aTo, medido a lo largo de la línea.
    auto stroke = [&]( const POINTS& aPoints, double aFrom, double aTo )
    {
        aFrom = std::max( 0.0, aFrom );
        aTo = std::min( length( aPoints ), aTo );

        if( aTo - aFrom < 0.5 )
            return;

        wxGraphicsPath path = aGc->CreatePath();
        double         done = 0;
        bool           started = false;

        for( size_t i = 1; i < aPoints.size() && done < aTo; ++i )
        {
            const auto&  a = aPoints[i - 1];
            const auto&  b = aPoints[i];
            const double d = std::hypot( b.first - a.first, b.second - a.second );

            auto mid = [&]( double aDistance )
            {
                const double k = std::clamp( ( aDistance - done ) / d, 0.0, 1.0 );
                return at( a.first + ( b.first - a.first ) * k, a.second + ( b.second - a.second ) * k );
            };

            if( done + d > aFrom )
            {
                if( !started )
                    path.MoveToPoint( mid( aFrom ) );

                started = true;
                path.AddLineToPoint( mid( aTo ) );
            }

            done += d;
        }

        aGc->StrokePath( path );
    };

    const double rightLength = length( right );
    const double total = rightLength + GAP + length( left );
    const double from = aFrame.from * total;
    const double to = aFrame.to * total;

    aGc->SetPen( aGc->CreatePen( wxGraphicsPenInfo( aColor ).Width( s * 50 / 370.0 )
                                         .Cap( wxCAP_ROUND ).Join( wxJOIN_ROUND ) ) );
    stroke( right, from, to );
    stroke( left, from - rightLength - GAP, to - rightLength - GAP );

    if( aFrame.via <= 0 )
        return;

    // La vía, en el ámbar de la familia Trace. Al despegar sigue la diagonal de la pista.
    const double          fly = aFrame.fly * 370 * std::sqrt( 0.5 );
    const wxPoint2DDouble via = at( 388 + fly, 154 - fly );
    const double          r = s * 30 / 370.0;
    const wxColour amber( 0xF2, 0xA9, 0x3B, static_cast<unsigned char>( std::lround( 255 * aFrame.via ) ) );

    aGc->SetPen( aGc->CreatePen( wxGraphicsPenInfo( amber ).Width( s * 28 / 370.0 ) ) );
    aGc->SetBrush( *wxTRANSPARENT_BRUSH );
    aGc->DrawEllipse( via.m_x - r, via.m_y - r, r * 2, r * 2 );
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
        DrawTraceMark( aGc, aBox, aColor );
        return;

    case ICON::SEND:
        path.MoveToPoint( P( 0.50, 0.82 ) );
        path.AddLineToPoint( P( 0.50, 0.20 ) );
        path.MoveToPoint( P( 0.24, 0.45 ) );
        path.AddLineToPoint( P( 0.50, 0.18 ) );
        path.AddLineToPoint( P( 0.76, 0.45 ) );
        break;

    case ICON::ARROW_DOWN:
        path.MoveToPoint( P( 0.50, 0.18 ) );
        path.AddLineToPoint( P( 0.50, 0.80 ) );
        path.MoveToPoint( P( 0.24, 0.55 ) );
        path.AddLineToPoint( P( 0.50, 0.82 ) );
        path.AddLineToPoint( P( 0.76, 0.55 ) );
        break;

    case ICON::COPY:
        // Dos hojas, una detrás de otra.
        path.AddRoundedRectangle( x + 0.36 * s, y + 0.36 * s, 0.50 * s, 0.50 * s, 0.08 * s );
        path.MoveToPoint( P( 0.24, 0.64 ) );
        path.AddLineToPoint( P( 0.14, 0.64 ) );
        path.AddLineToPoint( P( 0.14, 0.14 ) );
        path.AddLineToPoint( P( 0.64, 0.14 ) );
        path.AddLineToPoint( P( 0.64, 0.24 ) );
        break;

    case ICON::CHECK:
        path.MoveToPoint( P( 0.18, 0.54 ) );
        path.AddLineToPoint( P( 0.40, 0.76 ) );
        path.AddLineToPoint( P( 0.82, 0.26 ) );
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

    case ICON::STOP:
        aGc->SetBrush( wxBrush( aColor ) );
        aGc->SetPen( *wxTRANSPARENT_PEN );
        aGc->DrawRoundedRectangle( x + 0.22 * s, y + 0.22 * s, 0.56 * s, 0.56 * s, 0.06 * s );
        return;

    case ICON::WAVE_SINE:
        path.MoveToPoint( P( 0.04, 0.50 ) );
        path.AddCurveToPoint( P( 0.22, 0.02 ), P( 0.32, 0.02 ), P( 0.50, 0.50 ) );
        path.AddCurveToPoint( P( 0.68, 0.98 ), P( 0.78, 0.98 ), P( 0.96, 0.50 ) );
        break;

    case ICON::WAVE_TRIANGLE:
        path.MoveToPoint( P( 0.04, 0.50 ) );
        path.AddLineToPoint( P( 0.27, 0.18 ) );
        path.AddLineToPoint( P( 0.73, 0.82 ) );
        path.AddLineToPoint( P( 0.96, 0.50 ) );
        break;

    case ICON::WAVE_SQUARE:
        path.MoveToPoint( P( 0.06, 0.78 ) );
        path.AddLineToPoint( P( 0.06, 0.22 ) );
        path.AddLineToPoint( P( 0.50, 0.22 ) );
        path.AddLineToPoint( P( 0.50, 0.78 ) );
        path.AddLineToPoint( P( 0.94, 0.78 ) );
        path.AddLineToPoint( P( 0.94, 0.22 ) );
        break;

    case ICON::LEVEL:
        path.MoveToPoint( P( 0.08, 0.40 ) );
        path.AddLineToPoint( P( 0.92, 0.40 ) );
        path.MoveToPoint( P( 0.08, 0.64 ) );
        path.AddLineToPoint( P( 0.26, 0.64 ) );
        path.MoveToPoint( P( 0.41, 0.64 ) );
        path.AddLineToPoint( P( 0.59, 0.64 ) );
        path.MoveToPoint( P( 0.74, 0.64 ) );
        path.AddLineToPoint( P( 0.92, 0.64 ) );
        break;

    case ICON::SWITCH_OPEN:
    case ICON::SWITCH_CLOSED:
        path.MoveToPoint( P( 0.00, 0.62 ) );
        path.AddLineToPoint( P( 0.24, 0.62 ) );
        path.AddLineToPoint( aIcon == ICON::SWITCH_OPEN ? P( 0.72, 0.24 ) : P( 0.76, 0.62 ) );
        path.MoveToPoint( P( 0.76, 0.62 ) );
        path.AddLineToPoint( P( 1.00, 0.62 ) );
        break;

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

    case ICON::CHEVRON_RIGHT:
        path.MoveToPoint( P( 0.38, 0.25 ) );
        path.AddLineToPoint( P( 0.63, 0.50 ) );
        path.AddLineToPoint( P( 0.38, 0.75 ) );
        break;

    case ICON::CHEVRON_LEFT:
        path.MoveToPoint( P( 0.62, 0.25 ) );
        path.AddLineToPoint( P( 0.37, 0.50 ) );
        path.AddLineToPoint( P( 0.62, 0.75 ) );
        break;

    case ICON::STAR:
    case ICON::STAR_ON:
        for( int i = 0; i < 10; ++i )
        {
            const double          r = i % 2 ? 0.19 : 0.44, turn = PI * ( i / 5.0 - 0.5 );
            const wxPoint2DDouble at = P( 0.50 + r * std::cos( turn ), 0.53 + r * std::sin( turn ) );

            if( i )
                path.AddLineToPoint( at );
            else
                path.MoveToPoint( at );
        }

        path.CloseSubpath();

        if( aIcon == ICON::STAR_ON )
        {
            aGc->SetBrush( wxBrush( aColor ) );
            aGc->DrawPath( path );
            return;
        }

        break;

    case ICON::SLIDERS:
        path.AddCircle( x + 0.66 * s, y + 0.30 * s, 0.12 * s );
        path.AddCircle( x + 0.34 * s, y + 0.70 * s, 0.12 * s );
        path.MoveToPoint( P( 0.08, 0.30 ) );
        path.AddLineToPoint( P( 0.54, 0.30 ) );
        path.MoveToPoint( P( 0.78, 0.30 ) );
        path.AddLineToPoint( P( 0.92, 0.30 ) );
        path.MoveToPoint( P( 0.08, 0.70 ) );
        path.AddLineToPoint( P( 0.22, 0.70 ) );
        path.MoveToPoint( P( 0.46, 0.70 ) );
        path.AddLineToPoint( P( 0.92, 0.70 ) );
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

    case ICON::PLUS:
        path.MoveToPoint( P( 0.50, 0.16 ) );
        path.AddLineToPoint( P( 0.50, 0.84 ) );
        path.MoveToPoint( P( 0.16, 0.50 ) );
        path.AddLineToPoint( P( 0.84, 0.50 ) );
        break;

    case ICON::SEARCH:
        path.AddCircle( x + 0.43 * s, y + 0.43 * s, 0.29 * s );
        path.MoveToPoint( P( 0.64, 0.64 ) );
        path.AddLineToPoint( P( 0.88, 0.88 ) );
        break;

    case ICON::FOLDER_PLUS:
        path.MoveToPoint( P( 0.92, 0.46 ) );
        path.AddLineToPoint( P( 0.92, 0.30 ) );
        path.AddLineToPoint( P( 0.50, 0.30 ) );
        path.AddLineToPoint( P( 0.40, 0.18 ) );
        path.AddLineToPoint( P( 0.08, 0.18 ) );
        path.AddLineToPoint( P( 0.08, 0.80 ) );
        path.AddLineToPoint( P( 0.50, 0.80 ) );
        path.MoveToPoint( P( 0.77, 0.58 ) );
        path.AddLineToPoint( P( 0.77, 0.94 ) );
        path.MoveToPoint( P( 0.59, 0.76 ) );
        path.AddLineToPoint( P( 0.95, 0.76 ) );
        break;

    case ICON::MORE:
        aGc->SetBrush( wxBrush( aColor ) );
        aGc->SetPen( *wxTRANSPARENT_PEN );

        for( double at : { 0.20, 0.50, 0.80 } )
            aGc->DrawEllipse( x + ( at - 0.08 ) * s, y + 0.42 * s, 0.16 * s, 0.16 * s );

        return;

    case ICON::BOOK:
        path.MoveToPoint( P( 0.50, 0.26 ) );
        path.AddCurveToPoint( P( 0.40, 0.16 ), P( 0.22, 0.15 ), P( 0.08, 0.18 ) );
        path.AddLineToPoint( P( 0.08, 0.78 ) );
        path.AddCurveToPoint( P( 0.22, 0.75 ), P( 0.40, 0.76 ), P( 0.50, 0.86 ) );
        path.AddCurveToPoint( P( 0.60, 0.76 ), P( 0.78, 0.75 ), P( 0.92, 0.78 ) );
        path.AddLineToPoint( P( 0.92, 0.18 ) );
        path.AddCurveToPoint( P( 0.78, 0.15 ), P( 0.60, 0.16 ), P( 0.50, 0.26 ) );
        path.AddLineToPoint( P( 0.50, 0.86 ) );
        break;

    case ICON::BOX:
        path.MoveToPoint( P( 0.50, 0.06 ) );
        path.AddLineToPoint( P( 0.89, 0.28 ) );
        path.AddLineToPoint( P( 0.89, 0.72 ) );
        path.AddLineToPoint( P( 0.50, 0.94 ) );
        path.AddLineToPoint( P( 0.11, 0.72 ) );
        path.AddLineToPoint( P( 0.11, 0.28 ) );
        path.CloseSubpath();
        path.MoveToPoint( P( 0.11, 0.28 ) );
        path.AddLineToPoint( P( 0.50, 0.50 ) );
        path.AddLineToPoint( P( 0.89, 0.28 ) );
        path.MoveToPoint( P( 0.50, 0.50 ) );
        path.AddLineToPoint( P( 0.50, 0.94 ) );
        break;

    case ICON::BULB:
        path.MoveToPoint( P( 0.38, 0.72 ) );
        path.AddCurveToPoint( P( 0.38, 0.58 ), P( 0.20, 0.54 ), P( 0.20, 0.36 ) );
        path.AddCurveToPoint( P( 0.20, 0.18 ), P( 0.34, 0.06 ), P( 0.50, 0.06 ) );
        path.AddCurveToPoint( P( 0.66, 0.06 ), P( 0.80, 0.18 ), P( 0.80, 0.36 ) );
        path.AddCurveToPoint( P( 0.80, 0.54 ), P( 0.62, 0.58 ), P( 0.62, 0.72 ) );
        path.CloseSubpath();
        path.MoveToPoint( P( 0.40, 0.92 ) );
        path.AddLineToPoint( P( 0.60, 0.92 ) );
        break;

    case ICON::CHIP:
        path.AddRoundedRectangle( x + 0.24 * s, y + 0.24 * s, 0.52 * s, 0.52 * s, 0.08 * s );

        for( double at : { 0.38, 0.62 } )
        {
            path.MoveToPoint( P( at, 0.06 ) );
            path.AddLineToPoint( P( at, 0.24 ) );
            path.MoveToPoint( P( at, 0.76 ) );
            path.AddLineToPoint( P( at, 0.94 ) );
            path.MoveToPoint( P( 0.06, at ) );
            path.AddLineToPoint( P( 0.24, at ) );
            path.MoveToPoint( P( 0.76, at ) );
            path.AddLineToPoint( P( 0.94, at ) );
        }

        break;

    case ICON::PANEL:
        path.AddRoundedRectangle( x + 0.08 * s, y + 0.16 * s, 0.84 * s, 0.68 * s, 0.12 * s );
        path.MoveToPoint( P( 0.62, 0.16 ) );
        path.AddLineToPoint( P( 0.62, 0.84 ) );
        break;

    case ICON::WINDOW:
        path.MoveToPoint( P( 0.44, 0.18 ) );
        path.AddLineToPoint( P( 0.14, 0.18 ) );
        path.AddLineToPoint( P( 0.14, 0.86 ) );
        path.AddLineToPoint( P( 0.82, 0.86 ) );
        path.AddLineToPoint( P( 0.82, 0.56 ) );
        path.MoveToPoint( P( 0.62, 0.12 ) );
        path.AddLineToPoint( P( 0.88, 0.12 ) );
        path.AddLineToPoint( P( 0.88, 0.38 ) );
        path.MoveToPoint( P( 0.88, 0.12 ) );
        path.AddLineToPoint( P( 0.48, 0.52 ) );
        break;

    case ICON::SHEETS:
        path.AddRoundedRectangle( x + 0.34 * s, y + 0.06 * s, 0.32 * s, 0.28 * s, 0.05 * s );
        path.AddRoundedRectangle( x + 0.06 * s, y + 0.66 * s, 0.32 * s, 0.28 * s, 0.05 * s );
        path.AddRoundedRectangle( x + 0.62 * s, y + 0.66 * s, 0.32 * s, 0.28 * s, 0.05 * s );
        path.MoveToPoint( P( 0.50, 0.34 ) );
        path.AddLineToPoint( P( 0.50, 0.50 ) );
        path.MoveToPoint( P( 0.22, 0.66 ) );
        path.AddLineToPoint( P( 0.22, 0.50 ) );
        path.AddLineToPoint( P( 0.78, 0.50 ) );
        path.AddLineToPoint( P( 0.78, 0.66 ) );
        break;

    case ICON::BLANK:
        // El borde de una hoja a trazos: está, pero sin nada dentro.
        for( int i = 0; i < 4; ++i )
        {
            const double from = 0.10 + i * 0.22, to = from + 0.12;
            path.MoveToPoint( P( 0.16, from ) );
            path.AddLineToPoint( P( 0.16, to ) );
            path.MoveToPoint( P( 0.84, from ) );
            path.AddLineToPoint( P( 0.84, to ) );
        }

        for( double x0 : { 0.26, 0.58 } )
        {
            path.MoveToPoint( P( x0, 0.06 ) );
            path.AddLineToPoint( P( x0 + 0.16, 0.06 ) );
            path.MoveToPoint( P( x0, 0.94 ) );
            path.AddLineToPoint( P( x0 + 0.16, 0.94 ) );
        }

        break;

    case ICON::BLOCKS:
        for( double at : { 0.10, 0.56 } )
        {
            for( double high : { 0.10, 0.56 } )
                path.AddRoundedRectangle( x + at * s, y + high * s, 0.34 * s, 0.34 * s, 0.06 * s );
        }

        break;

    case ICON::FOLDER:
        path.MoveToPoint( P( 0.08, 0.18 ) );
        path.AddLineToPoint( P( 0.40, 0.18 ) );
        path.AddLineToPoint( P( 0.50, 0.30 ) );
        path.AddLineToPoint( P( 0.92, 0.30 ) );
        path.AddLineToPoint( P( 0.92, 0.82 ) );
        path.AddLineToPoint( P( 0.08, 0.82 ) );
        path.CloseSubpath();
        break;

    case ICON::PENCIL:
        path.MoveToPoint( P( 0.12, 0.88 ) );
        path.AddLineToPoint( P( 0.17, 0.66 ) );
        path.AddLineToPoint( P( 0.68, 0.15 ) );
        path.AddLineToPoint( P( 0.85, 0.32 ) );
        path.AddLineToPoint( P( 0.34, 0.83 ) );
        path.CloseSubpath();
        path.MoveToPoint( P( 0.56, 0.27 ) );
        path.AddLineToPoint( P( 0.73, 0.44 ) );
        break;

    case ICON::TRASH:
        path.MoveToPoint( P( 0.14, 0.26 ) );
        path.AddLineToPoint( P( 0.86, 0.26 ) );
        path.MoveToPoint( P( 0.38, 0.26 ) );
        path.AddLineToPoint( P( 0.38, 0.12 ) );
        path.AddLineToPoint( P( 0.62, 0.12 ) );
        path.AddLineToPoint( P( 0.62, 0.26 ) );
        path.MoveToPoint( P( 0.23, 0.26 ) );
        path.AddLineToPoint( P( 0.28, 0.90 ) );
        path.AddLineToPoint( P( 0.72, 0.90 ) );
        path.AddLineToPoint( P( 0.77, 0.26 ) );
        break;

    case ICON::EYE:
    case ICON::EYE_OFF:
        path.MoveToPoint( P( 0.04, 0.50 ) );
        path.AddCurveToPoint( P( 0.26, 0.12 ), P( 0.74, 0.12 ), P( 0.96, 0.50 ) );
        path.AddCurveToPoint( P( 0.74, 0.88 ), P( 0.26, 0.88 ), P( 0.04, 0.50 ) );
        path.CloseSubpath();

        if( aIcon == ICON::EYE )
        {
            const wxPoint2DDouble pupil = P( 0.50, 0.50 );
            path.AddCircle( pupil.m_x, pupil.m_y, 0.15 * aBox.m_width );
        }
        else
        {
            path.MoveToPoint( P( 0.14, 0.90 ) );
            path.AddLineToPoint( P( 0.86, 0.10 ) );
        }

        break;

    case ICON::NONE:
        return;
    }

    aGc->StrokePath( path );
}

} // namespace AI_DOCK
