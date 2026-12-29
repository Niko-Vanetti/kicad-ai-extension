/*
 * KiCad AI - paneles nativos de IA para KiCad
 * Copyright (C) 2026 Niko Vanetti y colaboradores
 * SPDX-License-Identifier: GPL-3.0-or-later
 */

/**
 * @file ai_live_hand.h
 * La mano sobre un lienzo de KiCad que solo se mira: la rueda y los demás botones son los suyos; aquí, arrastrar con el
 * izquierdo para mover la vista, el clic y las teclas de ampliar. Solo para los archivos de sch/ y pcb/.
 */

#ifndef AI_LIVE_HAND_H
#define AI_LIVE_HAND_H

#include "ai_live_canvas.h"

#include <algorithm>
#include <cmath>
#include <functional>

#include <class_draw_panel_gal.h>
#include <gal/graphics_abstraction_layer.h>
#include <math/box2.h>
#include <view/view.h>

namespace AI_DOCK
{

/// Lleva una vista al mismo sitio y a la misma escala que otra.
inline void SameView( EDA_DRAW_PANEL_GAL* aFrom, EDA_DRAW_PANEL_GAL* aTo )
{
    aTo->GetView()->SetScale( aFrom->GetView()->GetScale() );
    aTo->GetView()->SetCenter( aFrom->GetView()->GetCenter() );
}


/// Que se vea entero, con algo de aire.
inline void ShowBox( EDA_DRAW_PANEL_GAL* aPanel, const BOX2I& aBox )
{
    KIGFX::VIEW*  view = aPanel->GetView();
    const wxSize  size = aPanel->GetClientSize();

    if( aBox.GetWidth() <= 0 || aBox.GetHeight() <= 0 || size.x < 2 || size.y < 2 )
        return;

    view->SetScale( 1.0 );
    const VECTOR2D seen = view->ToWorld( VECTOR2D( size.x, size.y ), false );
    view->SetScale( std::min( std::abs( seen.x / aBox.GetWidth() ), std::abs( seen.y / aBox.GetHeight() ) ) / 1.06 );
    view->SetCenter( VECTOR2D( aBox.Centre() ) );
    aPanel->Refresh();
}


class LIVE_HAND
{
public:
    /**
     * @param aAt    qué hay en un punto del dibujo: verdadero si se puede pulsar
     * @param aClick se pulsó en ese punto
     */
    LIVE_HAND( LIVE_CANVAS* aOwner, EDA_DRAW_PANEL_GAL* aPanel, std::function<bool( const VECTOR2D& )> aAt,
               std::function<void( const VECTOR2D& )> aClick ) :
            m_owner( aOwner ),
            m_panel( aPanel ),
            m_at( std::move( aAt ) ),
            m_click( std::move( aClick ) )
    {
        for( const auto& type : { wxEVT_LEFT_DOWN, wxEVT_LEFT_DCLICK, wxEVT_LEFT_UP, wxEVT_MOTION } )
            aPanel->Bind( type, [this]( wxMouseEvent& e ) { mouse( e ); } );

        aPanel->Bind( wxEVT_MOUSE_CAPTURE_LOST, [this]( wxMouseCaptureLostEvent& ) { m_down = m_moving = false; } );
        aPanel->Bind( wxEVT_CHAR_HOOK, [this]( wxKeyEvent& e ) { key( e ); } );
    }

    /// La persona ya movió la vista: al cambiar el tamaño se deja como está.
    bool m_moved = false;

private:
    VECTOR2D world( const wxPoint& aAt ) const { return m_panel->GetView()->ToWorld( VECTOR2D( aAt.x, aAt.y ) ); }

    void mouse( wxMouseEvent& aEvent )
    {
        aEvent.Skip();
        const wxPoint at = aEvent.GetPosition();

        if( aEvent.LeftDown() || aEvent.LeftDClick() )
        {
            m_panel->SetFocus();
            m_down = true;
            m_moving = false;
            m_from = m_last = at;

            if( aEvent.LeftDClick() && m_owner->OnEdit )
            {
                m_down = false;
                m_owner->CallAfter( [owner = m_owner]() { owner->OnEdit(); } );
                return;
            }

            if( !m_panel->HasCapture() )
                m_panel->CaptureMouse();
        }
        else if( aEvent.LeftUp() && m_down )
        {
            const bool click = !m_moving;
            m_down = m_moving = false;

            if( m_panel->HasCapture() )
                m_panel->ReleaseMouse();

            m_panel->SetCursor( wxNullCursor );

            if( click )
                m_click( world( at ) );
        }
        else if( aEvent.Dragging() && m_down )
        {
            if( !m_moving && std::max( std::abs( at.x - m_from.x ), std::abs( at.y - m_from.y ) ) > m_panel->FromDIP( 3 ) )
            {
                m_moving = m_moved = true;
                m_panel->SetCursor( wxCursor( wxCURSOR_SIZING ) );
            }

            if( m_moving )
            {
                KIGFX::VIEW* view = m_panel->GetView();
                view->SetCenter( view->GetCenter() + world( m_last ) - world( at ) );
                m_last = at;
                m_panel->Refresh();
            }
        }
        else if( aEvent.Moving() )
        {
            m_panel->SetCursor( m_at( world( at ) ) ? wxCursor( wxCURSOR_HAND ) : wxNullCursor );
        }
        else if( aEvent.Dragging() )
        {
            m_moved = true;
        }
    }

    void key( wxKeyEvent& aEvent )
    {
        const int code = aEvent.GetKeyCode();

        // Las de los editores de KiCad.
        if( code == WXK_F1 || code == WXK_F2 )
            m_owner->Zoom( code == WXK_F1 );
        else if( code == WXK_HOME )
            m_owner->Fit();
        else if( code == WXK_BACK && aEvent.AltDown() && m_owner->OnUp )
            m_owner->CallAfter( [owner = m_owner]() { owner->OnUp(); } );
        else if( !aEvent.HasAnyModifiers() && m_owner->OnEdit && ( code == WXK_DELETE || ( code < 128 && wxString( wxS( "MGRXYEWALPVD" ) ).Contains( wxChar( code ) ) ) ) )
            m_owner->CallAfter( [owner = m_owner]() { owner->OnEdit(); } );
        else
            aEvent.Skip();
    }

    LIVE_CANVAS*                            m_owner;
    EDA_DRAW_PANEL_GAL*                     m_panel;
    std::function<bool( const VECTOR2D& )>  m_at;
    std::function<void( const VECTOR2D& )>  m_click;
    wxPoint                                 m_from, m_last;
    bool                                    m_down = false;
    bool                                    m_moving = false;
};

} // namespace AI_DOCK

#endif // AI_LIVE_HAND_H
