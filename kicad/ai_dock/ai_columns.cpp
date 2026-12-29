/*
 * KiCad AI - paneles nativos de IA para KiCad
 * Copyright (C) 2026 Niko Vanetti y colaboradores
 * SPDX-License-Identifier: GPL-3.0-or-later
 */

#include "ai_columns.h"

#include "ai_dock.h"
#include "ai_dock_logic.h"

#include <eda_base_frame.h>

#include <wx/aui/aui.h>

namespace AI_DOCK
{

namespace
{

const wxString PROJECTS_NAME = wxS( "KiCadAI_Projects" );
const wxString LAUNCHER_NAME = wxS( "Editors" );

} // namespace


COLUMNS::COLUMNS( EDA_BASE_FRAME* aFrame, wxAuiManager& aAuiMgr ) :
        m_frame( aFrame ),
        m_auiMgr( aAuiMgr )
{
    m_auiMgr.GetPane( PROJECTS_NAME ).CaptionVisible( false );
    m_auiMgr.GetPane( LAUNCHER_NAME ).MinSize( m_frame->FromDIP( wxSize( 240, 200 ) ) );
    m_auiMgr.GetPane( ASSISTANT_PANE_NAME ).Left().Layer( 1 ).Row( 0 );

    // Los archivos y el historial van debajo de los proyectos.
    for( const wxString& name : { PROJECTS_NAME, wxString( wxS( "ProjectTree" ) ), wxString( wxS( "LocalHistory" ) ) } )
    {
        if( wxAuiPaneInfo& pane = m_auiMgr.GetPane( name ); pane.IsOk() )
            pane.Left().Layer( 2 ).Row( 0 );
    }
}


void COLUMNS::Fit()
{
    if( m_frame->IsBeingDeleted() || m_frame->IsIconized() )
        return;

    wxAuiPaneInfo& chat = m_auiMgr.GetPane( ASSISTANT_PANE_NAME );
    wxAuiPaneInfo& projects = m_auiMgr.GetPane( PROJECTS_NAME );

    if( !chat.IsOk() || !projects.IsOk() )
        return;

    const COLUMN_WIDTHS want = FitColumns( m_frame->ToDIP( m_frame->GetClientSize().x ), chat.IsShown() );
    bool                moved = false;

    // Fijos: así wxAUI no pone separadores que mover.
    auto fix = [&]( wxAuiPaneInfo& aPane, int aWidth )
    {
        const int width = m_frame->FromDIP( aWidth );

        if( aPane.IsShown() && ( !aPane.IsFixed() || std::abs( aPane.rect.width - width ) > 1 ) )
        {
#if wxCHECK_VERSION( 3, 3, 1 )
            aPane.dock_size = width;
#endif
            aPane.BestSize( width, aPane.best_size.y ).MinSize( width, aPane.min_size.y ).Fixed();
            moved = true;
        }
    };

    fix( chat, want.chat );
    fix( projects, want.projects );

    for( const wxString& name : { wxString( wxS( "ProjectTree" ) ), wxString( wxS( "LocalHistory" ) ) } )
    {
        if( wxAuiPaneInfo& pane = m_auiMgr.GetPane( name ); pane.IsOk() )
            fix( pane, want.projects );
    }

    if( moved )
        m_auiMgr.Update();
}

} // namespace AI_DOCK
