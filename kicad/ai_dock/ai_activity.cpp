/*
 * KiCad AI - paneles nativos de IA para KiCad
 * Copyright (C) 2026 Niko Vanetti y colaboradores
 * SPDX-License-Identifier: GPL-3.0-or-later
 */

#include "ai_activity.h"

#include <algorithm>
#include <cmath>
#include <vector>

#include <wx/brush.h>
#include <wx/graphics.h>
#include <wx/pen.h>

namespace AI_DOCK
{

namespace
{

constexpr double TWO_PI = 6.283185307179586;

double Ease( double aX )
{
    aX = std::clamp( aX, 0.0, 1.0 );
    return aX < 0.5 ? 2 * aX * aX : 1 - 2 * ( 1 - aX ) * ( 1 - aX );
}


/// Un lienzo de 1 × 1 sobre la caja del dibujo.
struct PAD
{
    wxGraphicsContext* gc;
    double             x, y, s, w;
    wxColour           line, accent;

    wxPoint2DDouble P( double aX, double aY ) const { return { x + aX * s, y + aY * s }; }

    void Pen( const wxColour& aColour, double aWidth = 1.0 ) const
    {
        gc->SetPen( gc->CreatePen( wxGraphicsPenInfo( aColour ).Width( w * aWidth )
                                           .Cap( wxCAP_ROUND ).Join( wxJOIN_ROUND ) ) );
        gc->SetBrush( *wxTRANSPARENT_BRUSH );
    }

    void Fill( const wxColour& aColour ) const
    {
        gc->SetPen( *wxTRANSPARENT_PEN );
        gc->SetBrush( wxBrush( aColour ) );
    }

    void Line( double aX0, double aY0, double aX1, double aY1 ) const
    {
        gc->StrokeLine( x + aX0 * s, y + aY0 * s, x + aX1 * s, y + aY1 * s );
    }

    void Box( double aX, double aY, double aW, double aH, double aR ) const
    {
        gc->DrawRoundedRectangle( x + aX * s, y + aY * s, aW * s, aH * s, aR * s );
    }

    void Dot( double aX, double aY, double aR ) const
    {
        gc->DrawEllipse( x + ( aX - aR ) * s, y + ( aY - aR ) * s, 2 * aR * s, 2 * aR * s );
    }

    /// Una línea quebrada hasta la fracción aUpTo de su largo. Devuelve dónde quedó la punta.
    wxPoint2DDouble Route( const std::vector<wxPoint2DDouble>& aPoints, double aUpTo ) const
    {
        double total = 0;

        for( size_t i = 1; i < aPoints.size(); ++i )
            total += ( aPoints[i] - aPoints[i - 1] ).GetVectorLength();

        double          left = total * std::clamp( aUpTo, 0.0, 1.0 );
        wxPoint2DDouble tip = aPoints.front();
        wxGraphicsPath  path = gc->CreatePath();
        path.MoveToPoint( P( tip.m_x, tip.m_y ) );

        for( size_t i = 1; i < aPoints.size() && left > 0; ++i )
        {
            const wxPoint2DDouble step = aPoints[i] - aPoints[i - 1];
            const double          length = step.GetVectorLength();
            const double          part = std::min( 1.0, left / length );
            tip = aPoints[i - 1] + step * part;
            path.AddLineToPoint( P( tip.m_x, tip.m_y ) );
            left -= length;
        }

        gc->StrokePath( path );
        return tip;
    }

    void Magnifier( double aX, double aY, double aR ) const
    {
        const double d = aR * 0.7071;
        Pen( accent, 1.15 );
        gc->DrawEllipse( x + ( aX - aR ) * s, y + ( aY - aR ) * s, 2 * aR * s, 2 * aR * s );
        Line( aX + d, aY + d, aX + d + aR * 0.85, aY + d + aR * 0.85 );
    }

    void Chip() const
    {
        Pen( line );
        Box( 0.22, 0.16, 0.42, 0.56, 0.05 );

        for( double py : { 0.28, 0.44, 0.60 } )
        {
            Line( 0.08, py, 0.22, py );
            Line( 0.64, py, 0.78, py );
        }
    }
};


void Web( const PAD& p, double t )
{
    // Renglones de resultados y la lupa que los recorre.
    p.Pen( p.line );

    for( int i = 0; i < 3; ++i )
        p.Line( 0.06, 0.18 + 0.24 * i, i == 1 ? 0.62 : 0.78, 0.18 + 0.24 * i );

    const double turn = t < 0 ? 0.12 : t / 2.4;
    p.Magnifier( 0.48 + 0.20 * std::sin( TWO_PI * turn ), 0.44 + 0.17 * std::sin( 2 * TWO_PI * turn ),
                 0.21 );
}


void Parts( const PAD& p, double t )
{
    p.Chip();
    const double turn = t < 0 ? 0.125 : t / 2.0;
    p.Magnifier( 0.54 + 0.15 * std::cos( TWO_PI * turn ), 0.50 + 0.15 * std::sin( TWO_PI * turn ),
                 0.19 );
}


void Sheet( const PAD& p, double t )
{
    p.Pen( p.line );
    p.Box( 0.16, 0.06, 0.68, 0.88, 0.07 );
    const double at = t < 0 ? 4.0 : std::fmod( t / 0.55, 5.0 );

    for( int i = 0; i < 4; ++i )
    {
        const double y = 0.26 + 0.17 * i;
        const double end = i == 3 ? 0.54 : 0.70;
        p.Pen( p.line );
        p.Line( 0.30, y, end, y );

        if( const double part = std::clamp( at - i, 0.0, 1.0 ); part > 0 && t >= 0 && at < 4.6 )
        {
            p.Pen( p.accent, 1.25 );
            p.Line( 0.30, y, 0.30 + ( end - 0.30 ) * part, y );
        }
    }
}


void Calc( const PAD& p, double t )
{
    p.Pen( p.line );
    p.Box( 0.16, 0.06, 0.68, 0.88, 0.09 );

    // La pantalla se va llenando y las teclas se encienden de una en una.
    static const int order[] = { 0, 4, 2, 7, 5, 8, 1, 3, 6 };
    const int        step = t < 0 ? -1 : static_cast<int>( t / 0.22 ) % 9;
    p.Pen( p.accent, 1.2 );
    p.Line( 0.70 - 0.40 * ( t < 0 ? 1.0 : ( step + 1 ) / 9.0 ), 0.23, 0.70, 0.23 );

    for( int key = 0; key < 9; ++key )
    {
        p.Fill( step >= 0 && order[step] == key ? p.accent : p.line );
        p.Dot( 0.32 + 0.18 * ( key % 3 ), 0.44 + 0.17 * ( key / 3 ),
               step >= 0 && order[step] == key ? 0.066 : 0.045 );
    }
}


void Sim( const PAD& p, double t )
{
    p.Pen( p.line );
    p.Box( 0.04, 0.12, 0.92, 0.76, 0.09 );
    wxGraphicsPath path = p.gc->CreatePath();
    const double   shift = t < 0 ? 0.0 : t * 0.9;

    for( int i = 0; i <= 24; ++i )
    {
        const double fx = i / 24.0;
        const auto   at = p.P( 0.14 + 0.72 * fx, 0.50 - 0.22 * std::sin( TWO_PI * ( 1.6 * fx - shift ) ) );

        if( i )
            path.AddLineToPoint( at );
        else
            path.MoveToPoint( at );
    }

    p.Pen( p.accent, 1.2 );
    p.gc->StrokePath( path );
}


void Route( const PAD& p, double t )
{
    // Dos pistas a 45° que avanzan de su pad a la vía de enfrente.
    const double loop = t < 0 ? 1.7 : std::fmod( t, 2.6 );
    p.Fill( p.line );
    p.Box( 0.02, 0.14, 0.17, 0.17, 0.03 );
    p.Box( 0.02, 0.46, 0.17, 0.17, 0.03 );

    auto one = [&]( const std::vector<wxPoint2DDouble>& aPoints, double aFrom )
    {
        const double part = Ease( ( loop - aFrom ) / 1.1 );

        if( part <= 0 )
            return;

        p.Pen( p.accent, 1.5 );
        const wxPoint2DDouble tip = p.Route( aPoints, part );

        if( part >= 1.0 )
        {
            p.Pen( p.accent, 1.2 );
            p.Dot( tip.m_x + 0.07, tip.m_y, 0.07 );
        }
    };

    one( { { 0.12, 0.225 }, { 0.36, 0.225 }, { 0.60, 0.465 }, { 0.80, 0.465 } }, 0.0 );
    one( { { 0.12, 0.545 }, { 0.30, 0.545 }, { 0.54, 0.785 }, { 0.80, 0.785 } }, 0.5 );
}


/// Placa con una línea que la recorre. Al comprobar, además, aparece la marca de visto.
void Board( const PAD& p, double t, bool aCheck )
{
    p.Pen( p.line );
    p.Box( 0.08, 0.08, 0.84, 0.84, 0.08 );
    const double loop = t < 0 ? 2.0 : std::fmod( t, 2.4 );

    if( aCheck )
    {
        p.Pen( p.accent, 1.5 );
        p.Route( { { 0.28, 0.52 }, { 0.44, 0.68 }, { 0.74, 0.34 } }, Ease( ( loop - 1.0 ) / 0.6 ) );
    }
    else
    {
        p.Box( 0.24, 0.24, 0.24, 0.24, 0.03 );
        p.Fill( p.line );
        p.Dot( 0.68, 0.36, 0.05 );
        p.Dot( 0.34, 0.70, 0.05 );
        p.Dot( 0.68, 0.70, 0.05 );
    }

    const double sweep = aCheck ? loop / 1.0 : loop / 2.4 * 2.0;

    if( t >= 0 && ( !aCheck || sweep < 1.0 ) )
    {
        const double y = sweep < 1.0 ? sweep : 2.0 - sweep;
        p.Pen( p.accent, 1.2 );
        p.Line( 0.08, 0.14 + 0.72 * Ease( y ), 0.92, 0.14 + 0.72 * Ease( y ) );
    }
}


void Draw( const PAD& p, double t )
{
    // Un cable con su resistencia, y el lápiz en la punta.
    const std::vector<wxPoint2DDouble> wire = {
        { 0.02, 0.72 }, { 0.22, 0.72 }, { 0.28, 0.58 }, { 0.38, 0.86 },
        { 0.48, 0.58 }, { 0.58, 0.86 }, { 0.64, 0.72 }, { 0.86, 0.72 } };
    const double loop = t < 0 ? 1.0 : std::fmod( t, 2.4 ) / 1.8;
    p.Pen( p.accent, 1.2 );
    const wxPoint2DDouble tip = p.Route( wire, t < 0 ? 1.0 : Ease( loop ) );
    p.Pen( p.line, 1.1 );
    wxGraphicsPath pencil = p.gc->CreatePath();
    pencil.MoveToPoint( p.P( tip.m_x, tip.m_y - 0.03 ) );
    pencil.AddLineToPoint( p.P( tip.m_x - 0.01, tip.m_y - 0.18 ) );
    pencil.AddLineToPoint( p.P( tip.m_x + 0.26 > 0.98 ? 0.84 : tip.m_x + 0.26, tip.m_y - 0.54 ) );
    p.gc->StrokePath( pencil );
}


void Firmware( const PAD& p, double t )
{
    p.Pen( p.line );
    p.Box( 0.04, 0.12, 0.92, 0.76, 0.09 );
    p.Pen( p.accent, 1.3 );
    p.Route( { { 0.20, 0.34 }, { 0.36, 0.50 }, { 0.20, 0.66 } }, 1.0 );

    if( t < 0 || std::fmod( t, 1.0 ) < 0.55 )
        p.Line( 0.50, 0.68, 0.76, 0.68 );
}


void Fab( const PAD& p, double t )
{
    // Las capas de la placa se juntan.
    const double apart = t < 0 ? 0.0 : 0.5 + 0.5 * std::cos( TWO_PI * t / 2.2 );

    for( int i = 2; i >= 0; --i )
    {
        const double   y = 0.50 + ( i - 1 ) * ( 0.13 + 0.12 * apart );
        wxGraphicsPath path = p.gc->CreatePath();
        path.MoveToPoint( p.P( 0.50, y - 0.17 ) );
        path.AddLineToPoint( p.P( 0.94, y ) );
        path.AddLineToPoint( p.P( 0.50, y + 0.17 ) );
        path.AddLineToPoint( p.P( 0.06, y ) );
        path.CloseSubpath();
        p.Pen( i == 0 ? p.accent : p.line );
        p.gc->StrokePath( path );
    }
}


void Dots( const PAD& p, double t )
{
    for( int i = 0; i < 3; ++i )
    {
        const double lift = t < 0 ? 0.0 : std::max( 0.0, std::sin( TWO_PI * ( t / 1.2 - i * 0.16 ) ) );
        p.Fill( lift > 0.5 ? p.accent : p.line );
        p.Dot( 0.22 + 0.28 * i, 0.54 - 0.16 * lift, 0.075 );
    }
}

} // namespace


void DrawActivity( wxGraphicsContext* aGc, const std::string& aKind, const wxRect2DDouble& aBox,
                   double aSeconds, const wxColour& aLine, const wxColour& aAccent )
{
    const double side = std::min( aBox.m_width, aBox.m_height );
    const PAD    p{ aGc,
                 aBox.m_x + ( aBox.m_width - side ) / 2,
                 aBox.m_y + ( aBox.m_height - side ) / 2,
                 side,
                 std::max( 1.3, side / 14.0 ),
                 aLine,
                 aAccent };

    if( aKind == "web" )
        Web( p, aSeconds );
    else if( aKind == "parts" )
        Parts( p, aSeconds );
    else if( aKind == "sheet" )
        Sheet( p, aSeconds );
    else if( aKind == "calc" )
        Calc( p, aSeconds );
    else if( aKind == "sim" )
        Sim( p, aSeconds );
    else if( aKind == "route" )
        Route( p, aSeconds );
    else if( aKind == "check" )
        Board( p, aSeconds, true );
    else if( aKind == "read" )
        Board( p, aSeconds, false );
    else if( aKind == "draw" )
        Draw( p, aSeconds );
    else if( aKind == "firmware" )
        Firmware( p, aSeconds );
    else if( aKind == "fab" )
        Fab( p, aSeconds );
    else
        Dots( p, aSeconds );
}

} // namespace AI_DOCK
