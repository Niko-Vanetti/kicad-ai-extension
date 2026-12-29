/*
 * KiCad AI - paneles nativos de IA para KiCad
 * Copyright (C) 2026 Niko Vanetti y colaboradores
 * SPDX-License-Identifier: GPL-3.0-or-later
 */

#include "ai_result_view.h"
#include "ai_dock_theme.h"
#include "ai_dock_widgets.h"

#include <algorithm>
#include <cmath>
#include <memory>

#include <bitmaps.h>
#include <wx/bmpbndl.h>
#include <wx/dcbuffer.h>
#include <wx/filename.h>
#include <wx/graphics.h>
#include <wx/log.h>

namespace AI_DOCK
{

namespace
{

/// Aparte de la ventana: al cambiar de modo se vuelve a crear y las fotos siguen.
std::vector<RESULT_SHOT> g_shots;
std::function<void()>    g_research;

} // namespace


RESULT_VIEW::RESULT_VIEW( wxWindow* aParent ) :
        wxWindow( aParent, wxID_ANY, wxDefaultPosition, wxDefaultSize, wxFULL_REPAINT_ON_RESIZE, RESULT_WINDOW_NAME )
{
    SetBackgroundStyle( wxBG_STYLE_PAINT );
    SetBackgroundColour( THEME::Get().Bg1() );
    SetFont( THEME::Get().Font() );
    SetMinSize( FromDIP( wxSize( 200, 380 ) ) );

    m_research = new FLAT_BUTTON( this, wxID_ANY, T( "Investigación" ), FLAT_BUTTON::KIND::GHOST );
    m_research->SetToolTip( T( "Volver a ver las hojas que leyó la IA y lo que sacó de ellas" ) );
    m_research->Bind( wxEVT_BUTTON, []( wxCommandEvent& ) { if( g_research ) g_research(); } );
    m_less = new FLAT_BUTTON( this, wxID_ANY, T( "−" ), FLAT_BUTTON::KIND::GHOST );
    m_fit = new FLAT_BUTTON( this, wxID_ANY, T( "Ver entero" ), FLAT_BUTTON::KIND::GHOST );
    m_plus = new FLAT_BUTTON( this, wxID_ANY, wxS( "+" ), FLAT_BUTTON::KIND::GHOST );
    m_less->SetToolTip( T( "Alejar" ) );
    m_plus->SetToolTip( T( "Acercar" ) );

    for( FLAT_BUTTON* button : { m_less, m_plus } )
        button->SetSquare( FromDIP( 28 ) );

    auto centre = [this]() { return stage().GetPosition() + stage().GetSize() / 2; };
    m_less->Bind( wxEVT_BUTTON, [this, centre]( wxCommandEvent& ) { zoom( 1 / 1.4, centre() ); } );
    m_plus->Bind( wxEVT_BUTTON, [this, centre]( wxCommandEvent& ) { zoom( 1.4, centre() ); } );
    m_fit->Bind( wxEVT_BUTTON, [this, centre]( wxCommandEvent& ) { zoom( 0, centre() ); } );

    Bind( wxEVT_PAINT, [this]( wxPaintEvent& ) { onPaint(); } );
    Bind( wxEVT_SIZE,
          [this]( wxSizeEvent& aEvent )
          {
              aEvent.Skip();
              int x = GetClientSize().x - FromDIP( 6 );

              for( FLAT_BUTTON* button : { m_plus, m_fit, m_less, m_research } )
              {
                  button->SetSize( button->GetBestSize() );
                  x -= button->GetSize().x;
                  button->SetPosition( wxPoint( x, ( FromDIP( 36 ) - button->GetSize().y ) / 2 ) );
              }

              hold();
          } );
    Bind( wxEVT_MOUSEWHEEL,
          [this]( wxMouseEvent& e )
          {
              if( stage().Contains( e.GetPosition() ) )
                  zoom( std::pow( 1.2, e.GetWheelRotation() / 120.0 ), e.GetPosition() );
          } );

    for( const auto& type : { wxEVT_MOTION, wxEVT_LEFT_DOWN, wxEVT_LEFT_UP, wxEVT_LEAVE_WINDOW } )
        Bind( type, &RESULT_VIEW::onMouse, this );

    Bind( wxEVT_MOUSE_CAPTURE_LOST, [this]( wxMouseCaptureLostEvent& ) { m_moving = false; } );
    Bind( wxEVT_LEFT_DCLICK,
          [this]( wxMouseEvent& e )
          {
              if( OnOpen && stage().Contains( e.GetPosition() ) && m_index < static_cast<int>( g_shots.size() ) )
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


void RESULT_VIEW::SetResearch( wxWindow* aFrame, std::function<void()> aShow )
{
    g_research = std::move( aShow );

    if( RESULT_VIEW* view = Find( aFrame ) )
        view->m_research->Show( view->m_image.IsOk() && g_research );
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

    m_zoom = 1;
    m_middle = wxPoint2DDouble( m_image.IsOk() ? m_image.GetWidth() / 2.0 : 0, m_image.IsOk() ? m_image.GetHeight() / 2.0 : 0 );

    for( FLAT_BUTTON* button : { m_less, m_fit, m_plus } )
        button->Show( m_image.IsOk() );

    m_research->Show( m_image.IsOk() && g_research );
    m_fit->Enable( false );
    Refresh();
}


wxRect RESULT_VIEW::tree() const
{
    const int head = FromDIP( 36 );
    int       wide = 0;

    // Lo que piden los nombres, sin comerse el dibujo.
    for( const RESULT_SHOT& shot : g_shots )
        wide = std::max( wide, GetTextExtent( shot.title ).x + FromDIP( 50 + 14 * std::min( shot.depth, 6 ) ) );

    wide = g_shots.size() > 1 ? std::clamp( wide, FromDIP( 110 ), std::max( FromDIP( 110 ), GetClientSize().x * 2 / 5 ) ) : 0;
    return wxRect( 0, head, wide, std::max( 0, GetClientSize().y - head ) );
}


wxRect RESULT_VIEW::stage() const
{
    const wxRect left = tree();
    const int    gap = FromDIP( 8 );
    return wxRect( left.width + gap, left.y, std::max( 1, GetClientSize().x - left.width - 2 * gap ), std::max( 1, left.height - gap ) );
}


int RESULT_VIEW::rowAt( const wxPoint& aAt ) const
{
    const int row = ( aAt.y - tree().y - FromDIP( 4 ) ) / FromDIP( 28 );
    return tree().Contains( aAt ) && aAt.y >= tree().y + FromDIP( 4 ) && row < static_cast<int>( g_shots.size() ) ? row : -1;
}


double RESULT_VIEW::whole() const
{
    return std::min( static_cast<double>( stage().width ) / m_image.GetWidth(), static_cast<double>( stage().height ) / m_image.GetHeight() );
}


/// Acerca o aleja sin que se mueva lo que hay bajo el ratón. Con 0 se ve entero.
void RESULT_VIEW::zoom( double aTimes, const wxPoint& aAt )
{
    if( !m_image.IsOk() )
        return;

    const double before = whole() * m_zoom;
    m_zoom = aTimes > 0 ? std::clamp( m_zoom * aTimes, 1.0, std::max( 1.0, 2.5 / whole() ) ) : 1.0;
    const double          after = whole() * m_zoom;
    const wxPoint2DDouble off = wxPoint2DDouble( aAt - stage().GetPosition() - stage().GetSize() / 2 );
    m_middle.m_x += off.m_x / before - off.m_x / after;
    m_middle.m_y += off.m_y / before - off.m_y / after;
    m_fit->Enable( m_zoom > 1.001 );
    hold();
}


void RESULT_VIEW::hold()
{
    m_scaled = wxBitmap();
    Refresh();

    if( !m_image.IsOk() )
        return;

    const double scale = whole() * m_zoom;
    auto         keep = []( double aAt, double aSeen, double aAll )
    { return aSeen >= aAll ? aAll / 2 : std::clamp( aAt, aSeen / 2, aAll - aSeen / 2 ); };
    m_middle.m_x = keep( m_middle.m_x, stage().width / scale, m_image.GetWidth() );
    m_middle.m_y = keep( m_middle.m_y, stage().height / scale, m_image.GetHeight() );
}


void RESULT_VIEW::onMouse( wxMouseEvent& aEvent )
{
    aEvent.Skip();
    const wxPoint at = aEvent.GetPosition();

    if( m_moving )
    {
        const double scale = whole() * m_zoom;
        m_middle.m_x -= ( at.x - m_grab.x ) / scale;
        m_middle.m_y -= ( at.y - m_grab.y ) / scale;
        m_grab = at;
        hold();

        if( aEvent.LeftUp() )
        {
            m_moving = false;
            ReleaseMouse();
        }

        return;
    }

    const int row = aEvent.Leaving() ? -1 : rowAt( at );

    if( row != m_hover )
    {
        m_hover = row;
        Refresh();
    }

    const bool grab = m_image.IsOk() && m_zoom > 1.001 && stage().Contains( at );
    SetCursor( row >= 0 ? wxCursor( wxCURSOR_HAND ) : grab ? wxCursor( wxCURSOR_SIZING ) : wxNullCursor );

    if( aEvent.LeftDown() && row >= 0 )
    {
        show( row );
    }
    else if( aEvent.LeftDown() && grab )
    {
        m_grab = at;
        m_moving = true;
        CaptureMouse();
    }
}


void RESULT_VIEW::onPaint()
{
    wxAutoBufferedPaintDC dc( this );
    const THEME&          theme = THEME::Get();
    dc.SetBackground( wxBrush( theme.Bg1() ) );
    dc.Clear();

    const wxSize size = GetClientSize();
    const wxRect view = stage();
    const int    head = FromDIP( 36 );

    if( m_image.IsOk() && view.height > FromDIP( 20 ) )
    {
        const double scale = whole() * m_zoom;
        const wxSize want( std::min<int>( view.width, std::max( 1.0, m_image.GetWidth() * scale ) ),
                           std::min<int>( view.height, std::max( 1.0, m_image.GetHeight() * scale ) ) );

        // Solo se prepara el trozo que se ve: la foto es grande para poder acercarse.
        if( !m_scaled.IsOk() )
        {
            wxRect part( static_cast<int>( m_middle.m_x - want.x / scale / 2 ), static_cast<int>( m_middle.m_y - want.y / scale / 2 ),
                         static_cast<int>( std::ceil( want.x / scale ) ), static_cast<int>( std::ceil( want.y / scale ) ) );
            part.Intersect( wxRect( m_image.GetSize() ) );
            m_scaled = wxBitmap( m_image.GetSubImage( part ).Scale( want.x, want.y, m_moving ? wxIMAGE_QUALITY_BILINEAR
                                                                                             : wxIMAGE_QUALITY_HIGH ) );
        }

        dc.DrawBitmap( m_scaled, view.x + ( view.width - want.x ) / 2, view.y + ( view.height - want.y ) / 2 );
        dc.SetFont( theme.BoldFont() );
        dc.SetTextForeground( theme.Text() );
        const wxString title = wxControl::Ellipsize( g_shots[m_index].title, dc, wxELLIPSIZE_END,
                                                     ( m_research->IsShown() ? m_research : m_less )->GetPosition().x - FromDIP( 20 ), wxELLIPSIZE_FLAGS_NONE );
        dc.DrawText( title, FromDIP( 12 ), ( head - dc.GetCharHeight() ) / 2 );
    }
    else
    {
        dc.SetFont( theme.Font() );
        dc.SetTextForeground( theme.Muted() );
        dc.DrawLabel( T( "Pide algo en el chat.\nAquí verás cómo va y cómo queda." ), wxRect( size ), wxALIGN_CENTER );
    }

    if( tree().width )
    {
        std::unique_ptr<wxGraphicsContext> gc( wxGraphicsContext::Create( dc ) );
        const int                          tall = FromDIP( 28 ), icon = FromDIP( 16 );
        int                                y = tree().y + FromDIP( 4 );
        dc.SetFont( theme.Font() );
        dc.SetTextForeground( theme.Text() );

        for( int i = 0; i < static_cast<int>( g_shots.size() ); ++i, y += tall )
        {
            const RESULT_SHOT& shot = g_shots[i];
            const int          x = FromDIP( 12 + 14 * std::min( shot.depth, 6 ) );

            if( gc && ( i == m_index || i == m_hover ) )
            {
                FillRoundRect( gc.get(), wxRect2DDouble( FromDIP( 4 ), y + 1, tree().width - FromDIP( 6 ), tall - 2 ), FromDIP( 6 ),
                               i == m_index ? theme.Bg3() : theme.Bg2() );
                gc->Flush();
            }

            dc.DrawBitmap( KiBitmapBundle( shot.board ? BITMAPS::icon_pcbnew_24 : BITMAPS::icon_eeschema_24 ).GetBitmap( wxSize( icon, icon ) ),
                           x, y + ( tall - icon ) / 2, true );
            dc.DrawText( wxControl::Ellipsize( shot.title, dc, wxELLIPSIZE_END, std::max( 1, tree().width - x - icon - FromDIP( 14 ) ),
                                               wxELLIPSIZE_FLAGS_NONE ),
                         x + icon + FromDIP( 6 ), y + ( tall - dc.GetCharHeight() ) / 2 );
        }
    }

    dc.SetPen( wxPen( theme.Line() ) );
    dc.SetBrush( *wxTRANSPARENT_BRUSH );
    dc.DrawRectangle( 0, 0, size.x, size.y );
}

} // namespace AI_DOCK
