/*
 * KiCad AI - paneles nativos de IA para KiCad
 * Copyright (C) 2026 Niko Vanetti y colaboradores
 * SPDX-License-Identifier: GPL-3.0-or-later
 */

#include "ai_result_view.h"
#include "ai_dock_theme.h"
#include "ai_dock_widgets.h"

#include <algorithm>

#include <wx/dcbuffer.h>
#include <wx/filename.h>
#include <wx/log.h>

namespace AI_DOCK
{

namespace
{

/// Aparte de la ventana: al cambiar de modo se vuelve a crear y las fotos siguen.
std::vector<RESULT_SHOT> g_shots;

} // namespace


RESULT_VIEW::RESULT_VIEW( wxWindow* aParent ) :
        wxWindow( aParent, wxID_ANY, wxDefaultPosition, wxDefaultSize, wxFULL_REPAINT_ON_RESIZE, RESULT_WINDOW_NAME )
{
    SetBackgroundStyle( wxBG_STYLE_PAINT );
    SetBackgroundColour( THEME::Get().Bg1() );
    SetFont( THEME::Get().Font() );
    SetMinSize( FromDIP( wxSize( 200, 380 ) ) );

    m_back = new FLAT_BUTTON( this, wxID_ANY, wxS( "‹" ), FLAT_BUTTON::KIND::GHOST );
    m_next = new FLAT_BUTTON( this, wxID_ANY, wxS( "›" ), FLAT_BUTTON::KIND::GHOST );

    for( FLAT_BUTTON* button : { m_back, m_next } )
        button->SetSquare( FromDIP( 28 ) );

    m_back->Bind( wxEVT_BUTTON, [this]( wxCommandEvent& ) { show( m_index - 1 ); } );
    m_next->Bind( wxEVT_BUTTON, [this]( wxCommandEvent& ) { show( m_index + 1 ); } );

    Bind( wxEVT_PAINT, [this]( wxPaintEvent& ) { onPaint(); } );
    Bind( wxEVT_SIZE,
          [this]( wxSizeEvent& aEvent )
          {
              aEvent.Skip();
              const int side = FromDIP( 28 ), gap = FromDIP( 4 );
              m_next->SetPosition( wxPoint( GetClientSize().x - side - gap, gap ) );
              m_back->SetPosition( wxPoint( GetClientSize().x - 2 * side - gap, gap ) );
              m_scaled = wxBitmap();
          } );
    Bind( wxEVT_LEFT_DCLICK,
          [this]( wxMouseEvent& )
          {
              if( OnOpen && m_index < static_cast<int>( g_shots.size() ) )
                  OnOpen( g_shots[m_index].board );
          } );

    show( 0 );
}


RESULT_VIEW* RESULT_VIEW::Find( wxWindow* aFrame )
{
    return aFrame ? dynamic_cast<RESULT_VIEW*>( wxWindow::FindWindowByName( RESULT_WINDOW_NAME, aFrame ) ) : nullptr;
}


void RESULT_VIEW::Add( wxWindow* aFrame, const RESULT_SHOT& aShot, bool aFirst )
{
    if( aFirst )
        g_shots.clear();

    if( std::find( g_shots.begin(), g_shots.end(), aShot ) == g_shots.end() )
        g_shots.push_back( aShot );

    if( RESULT_VIEW* view = Find( aFrame ) )
        view->show( aFirst ? 0 : view->m_index );
}


void RESULT_VIEW::Clear( wxWindow* aFrame )
{
    g_shots.clear();

    if( RESULT_VIEW* view = Find( aFrame ) )
        view->show( 0 );
}


void RESULT_VIEW::show( int aIndex )
{
    const int count = static_cast<int>( g_shots.size() );
    m_index = std::clamp( aIndex, 0, std::max( 0, count - 1 ) );
    m_image = wxImage();
    m_scaled = wxBitmap();

    if( count )
    {
        wxLogNull quiet;
        m_image.LoadFile( g_shots[m_index].file, wxBITMAP_TYPE_PNG );
    }

    m_back->Show( count > 1 );
    m_next->Show( count > 1 );
    m_back->Enable( m_index > 0 );
    m_next->Enable( m_index + 1 < count );
    SetToolTip( count ? T( "Doble clic para abrirlo en el editor" ) : wxString() );
    Refresh();
}


void RESULT_VIEW::onPaint()
{
    wxAutoBufferedPaintDC dc( this );
    const THEME&          theme = THEME::Get();
    dc.SetBackground( wxBrush( theme.Bg1() ) );
    dc.Clear();

    const wxSize size = GetClientSize();
    const int    head = FromDIP( 36 ), gap = FromDIP( 10 );

    if( m_image.IsOk() && size.y > head + 2 * gap && size.x > 2 * gap )
    {
        const double fit = std::min( ( size.x - 2.0 * gap ) / m_image.GetWidth(),
                                     static_cast<double>( size.y - head - gap ) / m_image.GetHeight() );
        const wxSize want( std::max( 1, static_cast<int>( m_image.GetWidth() * fit ) ),
                           std::max( 1, static_cast<int>( m_image.GetHeight() * fit ) ) );

        if( !m_scaled.IsOk() || m_scaled.GetSize() != want )
            m_scaled = wxBitmap( m_image.Scale( want.x, want.y, wxIMAGE_QUALITY_HIGH ) );

        dc.DrawBitmap( m_scaled, ( size.x - want.x ) / 2, head );
        dc.SetFont( theme.BoldFont() );
        dc.SetTextForeground( theme.Text() );
        const wxString title = wxControl::Ellipsize( g_shots[m_index].title, dc, wxELLIPSIZE_END,
                                                     size.x - FromDIP( 80 ), wxELLIPSIZE_FLAGS_NONE );
        dc.DrawText( title, gap, ( head - dc.GetCharHeight() ) / 2 );
    }
    else
    {
        dc.SetFont( theme.Font() );
        dc.SetTextForeground( theme.Muted() );
        dc.DrawLabel( T( "Pide algo en el chat.\nAquí verás cómo va y cómo queda." ), wxRect( size ), wxALIGN_CENTER );
    }

    dc.SetPen( wxPen( theme.Line() ) );
    dc.SetBrush( *wxTRANSPARENT_BRUSH );
    dc.DrawRectangle( 0, 0, size.x, size.y );
}

} // namespace AI_DOCK
