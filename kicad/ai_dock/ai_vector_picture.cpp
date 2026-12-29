/*
 * KiCad AI - paneles nativos de IA para KiCad
 * Copyright (C) 2026 Niko Vanetti y colaboradores
 * SPDX-License-Identifier: GPL-3.0-or-later
 */

#include "ai_vector_picture.h"

#include <cairo.h>
#include <nanosvg.h>

#include <algorithm>
#include <cmath>
#include <string>

#include <wx/ffile.h>
#include <wx/log.h>

namespace AI_DOCK
{

namespace
{

/// aColor viene como lo guarda nanosvg: 0xAABBGGRR.
void Paint( cairo_t* aCairo, unsigned aColor, double aOpacity )
{
    cairo_set_source_rgba( aCairo, ( aColor & 0xFF ) / 255.0, ( aColor >> 8 & 0xFF ) / 255.0, ( aColor >> 16 & 0xFF ) / 255.0,
                           ( aColor >> 24 & 0xFF ) / 255.0 * aOpacity );
}

} // namespace


static const wxColour BOARD_PAPER( 0x12, 0x1C, 0x2B );


std::shared_ptr<const PICTURE> PICTURE::Load( const wxString& aFile )
{
    wxLogNull                quiet;
    std::shared_ptr<PICTURE> out( new PICTURE );

    if( !aFile.Lower().EndsWith( wxS( ".svg" ) ) )
    {
        wxImage image;

        if( !image.LoadFile( aFile ) )
            return nullptr;

        out->m_size = image.GetSize();
        out->m_pixels.assign( image.GetData(), image.GetData() + static_cast<size_t>( out->m_size.x ) * out->m_size.y * 3 );
        out->m_box = { 0, 0, static_cast<double>( out->m_size.x ), static_cast<double>( out->m_size.y ) };
        out->m_paper = wxColour( out->m_pixels[0], out->m_pixels[1], out->m_pixels[2] );

        if( !image.HasAlpha() )
            return out;

        // Sin fondo: sobre el mismo papel que la placa plana, y encuadrada en lo que hay.
        const unsigned char* alpha = image.GetAlpha();
        const wxSize         size = out->m_size;
        int                  left = size.x, right = -1, top = size.y, bottom = -1;
        out->m_paper = BOARD_PAPER;
        const int paper[3] = { BOARD_PAPER.Red(), BOARD_PAPER.Green(), BOARD_PAPER.Blue() };

        for( int y = 0; y < size.y; ++y )
        {
            for( int x = 0; x < size.x; ++x )
            {
                const size_t at = static_cast<size_t>( y ) * size.x + x;
                const int    a = alpha[at];

                for( int c = 0; c < 3; ++c )
                    out->m_pixels[at * 3 + c] = static_cast<unsigned char>( ( out->m_pixels[at * 3 + c] * a + paper[c] * ( 255 - a ) ) / 255 );

                if( a > 128 )
                {
                    left = std::min( left, x );
                    right = std::max( right, x );
                    top = std::min( top, y );
                    bottom = y;
                }
            }
        }

        if( right > left && bottom > top )
        {
            const double gap = 0.04 * std::max( right - left, bottom - top );
            out->m_box = { left - gap, top - gap, right - left + 2 * gap, bottom - top + 2 * gap };
        }

        return out;
    }

    wxFFile     file;
    std::string text;

    if( !file.Open( aFile, wxS( "rb" ) ) )
        return nullptr;

    text.resize( static_cast<size_t>( file.Length() ) );

    if( file.Read( text.data(), text.size() ) != text.size() )
        return nullptr;

    out->m_svg = nsvgParse( text.data(), "mm", 96 );

    if( !out->m_svg || !out->m_svg->shapes )
        return nullptr;

    // El papel vacío no se enseña: cuenta lo dibujado, sin el fondo de la hoja.
    // El tamaño viene en píxeles y lo dibujado, en milímetros. Una placa no trae fondo: va sobre oscuro, como en KiCad.
    SHEET_TEXT::REACH reach;
    const double      wide = out->m_svg->width * 25.4 / 96, high = out->m_svg->height * 25.4 / 96;
    out->m_paper = BOARD_PAPER;

    for( const NSVGshape* shape = out->m_svg->shapes; shape; shape = shape->next )
    {
        const float* b = shape->bounds;

        if( b[2] - b[0] > 0.97 * wide && b[3] - b[1] > 0.97 * high && shape == out->m_svg->shapes && shape->fill.type == NSVG_PAINT_COLOR )
        {
            const unsigned c = shape->fill.color;
            out->m_paper = wxColour( c & 0xFF, c >> 8 & 0xFF, c >> 16 & 0xFF );
            continue;
        }

        reach.Add( b[0], b[1] );
        reach.Add( b[2], b[3] );
    }

    if( !reach.Any() )
        return nullptr;

    const double pad = 0.03 * std::max( reach.right - reach.left, reach.bottom - reach.top ) + 1;
    out->m_box = { reach.left - pad, reach.top - pad, reach.right - reach.left + 2 * pad, reach.bottom - reach.top + 2 * pad };
    return out;
}


PICTURE::~PICTURE()
{
    if( m_svg )
        nsvgDelete( m_svg );
}


std::vector<unsigned char> PICTURE::Draw( double aX, double aY, double aScale, const wxSize& aSize ) const
{
    std::vector<unsigned char> out( static_cast<size_t>( aSize.x ) * aSize.y * 3 );

    if( m_svg )
        drawVector( out, aX, aY, aScale, aSize );
    else
        drawPixels( out, aX, aY, aScale, aSize );

    return out;
}


void PICTURE::drawVector( std::vector<unsigned char>& aOut, double aX, double aY, double aScale, const wxSize& aSize ) const
{
    cairo_surface_t* surface = cairo_image_surface_create( CAIRO_FORMAT_RGB24, aSize.x, aSize.y );
    cairo_t*         cairo = cairo_create( surface );
    cairo_set_source_rgb( cairo, m_paper.Red() / 255.0, m_paper.Green() / 255.0, m_paper.Blue() / 255.0 );
    cairo_paint( cairo );
    cairo_scale( cairo, aScale, aScale );
    cairo_translate( cairo, -aX, -aY );
    cairo_set_tolerance( cairo, 0.15 );

    const double right = aX + aSize.x / aScale, bottom = aY + aSize.y / aScale;

    for( const NSVGshape* shape = m_svg->shapes; shape; shape = shape->next )
    {
        const double half = shape->strokeWidth;

        if( !( shape->flags & NSVG_FLAGS_VISIBLE ) || shape->bounds[0] - half > right || shape->bounds[2] + half < aX
                || shape->bounds[1] - half > bottom || shape->bounds[3] + half < aY )
        {
            continue;
        }

        cairo_new_path( cairo );

        for( const NSVGpath* path = shape->paths; path; path = path->next )
        {
            const float* p = path->pts;
            cairo_move_to( cairo, p[0], p[1] );

            for( int i = 0; i + 3 < path->npts; i += 3 )
            {
                const float* c = p + 2 * ( i + 1 );
                cairo_curve_to( cairo, c[0], c[1], c[2], c[3], c[4], c[5] );
            }

            if( path->closed )
                cairo_close_path( cairo );
        }

        if( shape->fill.type == NSVG_PAINT_COLOR )
        {
            Paint( cairo, shape->fill.color, shape->opacity );
            cairo_set_fill_rule( cairo, shape->fillRule == NSVG_FILLRULE_EVENODD ? CAIRO_FILL_RULE_EVEN_ODD : CAIRO_FILL_RULE_WINDING );
            cairo_fill_preserve( cairo );
        }

        if( shape->stroke.type == NSVG_PAINT_COLOR && shape->strokeWidth > 0.001 )
        {
            // De lejos una línea fina no desaparece.
            Paint( cairo, shape->stroke.color, shape->opacity );
            cairo_set_line_width( cairo, std::max<double>( shape->strokeWidth, 0.9 / aScale ) );
            cairo_set_line_cap( cairo, CAIRO_LINE_CAP_ROUND );
            cairo_set_line_join( cairo, CAIRO_LINE_JOIN_ROUND );
            cairo_stroke( cairo );
        }
    }

    cairo_surface_flush( surface );
    const unsigned char* data = cairo_image_surface_get_data( surface );
    const int            stride = cairo_image_surface_get_stride( surface );
    unsigned char*       to = aOut.data();

    for( int y = 0; data && y < aSize.y; ++y )
    {
        const auto* from = reinterpret_cast<const uint32_t*>( data + static_cast<size_t>( y ) * stride );

        for( int x = 0; x < aSize.x; ++x, to += 3 )
        {
            to[0] = from[x] >> 16 & 0xFF;
            to[1] = from[x] >> 8 & 0xFF;
            to[2] = from[x] & 0xFF;
        }
    }

    cairo_destroy( cairo );
    cairo_surface_destroy( surface );
}


void PICTURE::drawPixels( std::vector<unsigned char>& aOut, double aX, double aY, double aScale, const wxSize& aSize ) const
{
    // Cada píxel junta los de la imagen que le tocan; de cerca, mezcla los vecinos.
    const int      taps = std::clamp( static_cast<int>( std::ceil( 1 / aScale ) ), 1, 6 );
    unsigned char* to = aOut.data();

    for( int y = 0; y < aSize.y; ++y )
    {
        for( int x = 0; x < aSize.x; ++x, to += 3 )
        {
            double sum[3] = { 0, 0, 0 };

            for( int k = 0; k < taps * taps; ++k )
            {
                const double u = aX + ( x + ( k % taps + 0.5 ) / taps ) / aScale - 0.5, v = aY + ( y + ( k / taps + 0.5 ) / taps ) / aScale - 0.5;

                if( u < -0.5 || v < -0.5 || u > m_size.x - 0.5 || v > m_size.y - 0.5 )
                {
                    sum[0] += m_paper.Red();
                    sum[1] += m_paper.Green();
                    sum[2] += m_paper.Blue();
                    continue;
                }

                const int    left = std::clamp( static_cast<int>( std::floor( u ) ), 0, m_size.x - 1 ), top = std::clamp( static_cast<int>( std::floor( v ) ), 0, m_size.y - 1 );
                const int    next = std::min( left + 1, m_size.x - 1 ), below = std::min( top + 1, m_size.y - 1 );
                const double fx = std::clamp( u - left, 0.0, 1.0 ), fy = std::clamp( v - top, 0.0, 1.0 );
                auto         at = [&]( int aCol, int aRow ) { return &m_pixels[( static_cast<size_t>( aRow ) * m_size.x + aCol ) * 3]; };
                const auto * a = at( left, top ), *b = at( next, top ), *c = at( left, below ), *d = at( next, below );

                for( int i = 0; i < 3; ++i )
                    sum[i] += ( a[i] * ( 1 - fx ) + b[i] * fx ) * ( 1 - fy ) + ( c[i] * ( 1 - fx ) + d[i] * fx ) * fy;
            }

            for( int i = 0; i < 3; ++i )
                to[i] = static_cast<unsigned char>( sum[i] / ( taps * taps ) + 0.5 );
        }
    }
}


PICTURE_PAINTER::PICTURE_PAINTER( std::function<void( const JOB&, std::vector<unsigned char> )> aDone ) :
        m_done( std::move( aDone ) ),
        m_thread( [this]() { run(); } )
{
}


PICTURE_PAINTER::~PICTURE_PAINTER()
{
    {
        std::lock_guard<std::mutex> hold( m_lock );
        m_quit = true;
    }

    m_wake.notify_one();
    m_thread.join();
}


void PICTURE_PAINTER::Ask( JOB aJob )
{
    {
        std::lock_guard<std::mutex> hold( m_lock );
        m_next = std::move( aJob );
    }

    m_wake.notify_one();
}


void PICTURE_PAINTER::run()
{
    for( ;; )
    {
        std::unique_lock<std::mutex> hold( m_lock );
        m_wake.wait( hold, [this]() { return m_quit || m_next; } );

        if( m_quit )
            return;

        const JOB job = std::move( *m_next );
        m_next.reset();
        hold.unlock();

        if( job.picture && job.size.x > 0 && job.size.y > 0 )
            m_done( job, job.picture->Draw( job.x, job.y, job.scale, job.size ) );
    }
}

} // namespace AI_DOCK
