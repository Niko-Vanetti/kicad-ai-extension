/*
 * KiCad AI - paneles nativos de IA para KiCad
 * Copyright (C) 2026 Niko Vanetti y colaboradores
 * SPDX-License-Identifier: GPL-3.0-or-later
 */

#include "ai_glide.h"

#include "ai_dock_logic.h"

#include <algorithm>
#include <cmath>

#include <class_draw_panel_gal.h>
#include <view/view.h>

namespace AI_DOCK
{

constexpr double GLIDE_MS = 380.0;


GLIDE::GLIDE( EDA_DRAW_PANEL_GAL* aCanvas ) : m_canvas( aCanvas ), m_timer( this )
{
    Bind( wxEVT_TIMER, [this]( wxTimerEvent& ) { step(); } );
}


void GLIDE::To( const BOX2D& aWant )
{
    if( aWant.GetWidth() <= 0 || aWant.GetHeight() <= 0 )
        return;

    m_from = m_canvas->GetView()->GetViewport();

    // El destino, con la forma de la ventana: si no, el recorrido se tuerce al final.
    const double shape = m_from.GetWidth() / m_from.GetHeight();
    const double high = std::max( aWant.GetHeight(), aWant.GetWidth() / shape );
    m_to = BOX2D( aWant.GetCenter() - VECTOR2D( high * shape, high ) / 2, VECTOR2D( high * shape, high ) );
    m_since = wxGetUTCTimeMillis();
    m_timer.Start( 15 );
}


void GLIDE::Reveal( const BOX2D& aWant )
{
    // Si va de camino, cuenta dónde acabará.
    BOX2D      now = m_timer.IsRunning() ? m_to : m_canvas->GetView()->GetViewport();
    const BOX2D whole = now;
    now.Inflate( -0.08 * now.GetWidth(), -0.08 * now.GetHeight() );

    if( now.Contains( aWant ) )
        return;

    if( aWant.GetWidth() > now.GetWidth() || aWant.GetHeight() > now.GetHeight() )
    {
        BOX2D more = aWant;
        more.Inflate( 0.15 * std::max( aWant.GetWidth(), aWant.GetHeight() ) );
        To( more );
        return;
    }

    To( BOX2D( aWant.GetCenter() - whole.GetSize() / 2, whole.GetSize() ) );
}


void GLIDE::step()
{
    const double x = std::min( 1.0, ( wxGetUTCTimeMillis() - m_since ).ToDouble() / GLIDE_MS );
    const double part = 1.0 - std::pow( 1.0 - x, 3 );

    // El zoom cambia en proporción, no en línea recta: así no parece que acelera.
    const double   wide = m_from.GetWidth() * std::pow( m_to.GetWidth() / m_from.GetWidth(), part );
    const double   high = wide * m_from.GetHeight() / m_from.GetWidth();
    const double   way = std::abs( m_to.GetWidth() - m_from.GetWidth() ) < 1e-3 * m_from.GetWidth()
                                 ? part
                                 : ( wide - m_from.GetWidth() ) / ( m_to.GetWidth() - m_from.GetWidth() );
    const VECTOR2D at = m_from.GetCenter() + ( m_to.GetCenter() - m_from.GetCenter() ) * way;

    m_canvas->GetView()->SetViewport( BOX2D( at - VECTOR2D( wide, high ) / 2, VECTOR2D( wide, high ) ) );
    m_canvas->Refresh();

    if( x >= 1.0 )
        m_timer.Stop();
}

} // namespace AI_DOCK
