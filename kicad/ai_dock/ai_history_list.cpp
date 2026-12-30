/*
 * KiCad AI - paneles nativos de IA para KiCad
 * Copyright (C) 2026 Niko Vanetti y colaboradores
 * SPDX-License-Identifier: GPL-3.0-or-later
 */

#include "ai_history_list.h"

#include "ai_choice_menu.h"
#include "ai_dock_logic.h"
#include "ai_dock_theme.h"

#include <algorithm>
#include <memory>

#include <wx/control.h>
#include <wx/dcbuffer.h>
#include <wx/dcclient.h>
#include <wx/sizer.h>
#include <wx/stattext.h>

namespace AI_DOCK
{

namespace
{

/// Más guardados automáticos seguidos que estos se recogen en un renglón.
constexpr size_t LOOSE = 2;

wxString Day( const wxDateTime& aDate )
{
    static const char* const MONTHS[] = { "enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto",
                                          "septiembre", "octubre", "noviembre", "diciembre" };
    const wxDateTime today = wxDateTime::Today();

    if( aDate.IsSameDate( today ) )
        return T( "Hoy" );

    if( aDate.IsSameDate( today - wxDateSpan::Day() ) )
        return T( "Ayer" );

    const wxString day = wxString::Format( T( "%d de %s" ), static_cast<int>( aDate.GetDay() ), T( MONTHS[aDate.GetMonth()] ) );
    return aDate.GetYear() == today.GetYear() ? day : wxString::Format( T( "%s de %d" ), day, aDate.GetYear() );
}

} // namespace


HISTORY_LIST::HISTORY_LIST( wxWindow* aParent ) :
        wxScrolledCanvas( aParent, wxID_ANY, wxDefaultPosition, wxDefaultSize, wxVSCROLL | wxBORDER_NONE )
{
    SetBackgroundStyle( wxBG_STYLE_PAINT );
    m_scroll.Attach( this );
    Bind( wxEVT_PAINT, [this]( wxPaintEvent& ) { onPaint(); } );
    Bind( wxEVT_SIZE, [this]( wxSizeEvent& e ) { e.Skip(); Refresh(); } );

    for( const auto& type : { wxEVT_MOTION, wxEVT_LEFT_DOWN, wxEVT_LEFT_UP, wxEVT_RIGHT_UP, wxEVT_LEAVE_WINDOW } )
        Bind( type, &HISTORY_LIST::onMouse, this );
}


void HISTORY_LIST::SetVersions( std::vector<HISTORY_VERSION> aVersions )
{
    m_versions = std::move( aVersions );
    rebuild();
}


void HISTORY_LIST::rebuild()
{
    m_rows.clear();
    m_hover = -1;
    int y = FromDIP( 4 );

    auto add = [&]( ROW aRow, int aHeight )
    {
        aRow.top = y;
        aRow.height = FromDIP( aHeight );
        y += aRow.height;
        m_rows.push_back( std::move( aRow ) );
    };

    for( size_t i = 0; i < m_versions.size(); )
    {
        const wxDateTime& date = m_versions[i].date;

        if( i == 0 || !date.IsSameDate( m_versions[i - 1].date ) )
        {
            ROW day;
            day.title = Day( date );
            add( day, 30 );
        }

        // Los guardados automáticos seguidos de ese día.
        size_t end = i + 1;

        if( HistoryIsAutomatic( m_versions[i].message ) )
        {
            while( end < m_versions.size() && HistoryIsAutomatic( m_versions[end].message ) && m_versions[end].date.IsSameDate( date ) )
                ++end;
        }

        const bool   fold = end - i > LOOSE && !m_opened.count( m_versions[i].hash );
        const size_t last = fold ? i + 1 : end;

        for( size_t k = i; k < last; ++k )
        {
            ROW row;
            row.version = static_cast<int>( k );
            row.title = T( HistoryTitle( m_versions[k].message ).c_str() );
            row.detail = wxString::FromUTF8( HistoryFiles( m_versions[k].message ) );
            row.time = m_versions[k].date.Format( wxS( "%H:%M" ) );
            add( row, row.detail.IsEmpty() ? 32 : 48 );
        }

        if( fold )
        {
            ROW more;
            more.from = static_cast<int>( i );
            more.title = wxString::Format( T( "%d guardados automáticos más" ), static_cast<int>( end - last ) );
            add( more, 28 );
        }

        i = end;
    }

    SetVirtualSize( -1, y + FromDIP( 8 ) );
    SetScrollRate( 0, FromDIP( 10 ) );
    Refresh();
}


int HISTORY_LIST::rowAt( int aY ) const
{
    const int y = CalcUnscrolledPosition( wxPoint( 0, aY ) ).y;

    for( size_t i = 0; i < m_rows.size(); ++i )
    {
        const ROW& row = m_rows[i];

        if( y >= row.top && y < row.top + row.height )
            return row.version >= 0 || row.from >= 0 ? static_cast<int>( i ) : -1;
    }

    return -1;
}


void HISTORY_LIST::onPaint()
{
    wxAutoBufferedPaintDC dc( this );
    const THEME&          theme = THEME::Get();
    dc.SetBackground( wxBrush( theme.Bg0() ) );
    dc.Clear();

    std::unique_ptr<wxGraphicsContext> gc( wxGraphicsContext::Create( dc ) );

    if( !gc )
        return;

    const wxSize size = GetClientSize();
    const int    edge = FromDIP( 8 );
    const int    line = edge + FromDIP( 12 );
    const int    text = line + FromDIP( 16 );
    const int    shift = CalcUnscrolledPosition( wxPoint( 0, 0 ) ).y;
    double       w = 0, h = 0;

    if( m_versions.empty() )
    {
        const wxString empty = T( "Aún no hay versiones guardadas." );
        const wxString about = wxControl::Ellipsize( T( "Salen aquí solas a medida que guardas." ), dc, wxELLIPSIZE_END, size.x - 2 * edge );
        gc->SetFont( theme.Font(), theme.Text() );
        gc->GetTextExtent( empty, &w, &h );
        gc->DrawText( empty, ( size.x - w ) / 2, FromDIP( 24 ) );
        gc->SetFont( theme.SmallFont(), theme.Muted() );
        gc->GetTextExtent( about, &w, nullptr );
        gc->DrawText( about, ( size.x - w ) / 2, FromDIP( 28 ) + h );
        return;
    }

    for( size_t i = 0; i < m_rows.size(); ++i )
    {
        const ROW& row = m_rows[i];
        const int  y = row.top - shift;

        if( y + row.height < 0 || y > size.y )
            continue;

        if( row.version < 0 && row.from < 0 )
        {
            gc->SetFont( theme.SmallFont(), theme.Muted() );
            gc->GetTextExtent( row.title, &w, &h );
            gc->DrawText( row.title, edge + FromDIP( 6 ), y + row.height - h - FromDIP( 4 ) );
            continue;
        }

        const bool hover = static_cast<int>( i ) == m_hover;

        if( hover )
            FillRoundRect( gc.get(), wxRect2DDouble( edge, y + 1, size.x - 2 * edge, row.height - 2 ), FromDIP( 6 ), theme.Bg2(), theme.Bg2() );

        // La línea de tiempo une las versiones de un mismo día.
        const double dot = y + FromDIP( row.version < 0 ? 14 : 16 );
        const bool   above = i > 0 && ( m_rows[i - 1].version >= 0 || m_rows[i - 1].from >= 0 );
        const bool   below = i + 1 < m_rows.size() && ( m_rows[i + 1].version >= 0 || m_rows[i + 1].from >= 0 );
        gc->SetPen( wxPen( theme.Line(), std::max( 1, FromDIP( 1 ) ) ) );

        if( above )
            gc->StrokeLine( line, y, line, dot );

        if( below )
            gc->StrokeLine( line, dot, line, y + row.height );

        const bool quiet = row.version < 0 || HistoryIsAutomatic( m_versions[row.version].message );

        if( row.version >= 0 )
        {
            const double r = FromDIP( quiet ? 3 : 4 );
            gc->SetPen( *wxTRANSPARENT_PEN );
            gc->SetBrush( wxBrush( row.version == 0 ? theme.Accent() : quiet ? theme.Dim() : theme.Text() ) );
            gc->DrawEllipse( line - r, dot - r, 2 * r, 2 * r );
        }

        // Al pasar por encima, la hora deja sitio a la flecha de volver.
        double right = size.x - edge - FromDIP( 8 );

        if( hover && row.version >= 0 )
        {
            const double side = FromDIP( 14 );
            right -= side;
            DrawIcon( gc.get(), ICON::RESET, wxRect2DDouble( right, dot - side / 2, side, side ), theme.Text() );
        }
        else if( !row.time.IsEmpty() )
        {
            gc->SetFont( theme.SmallFont(), theme.Muted() );
            gc->GetTextExtent( row.time, &w, &h );
            right -= w;
            gc->DrawText( row.time, right, dot - h / 2 );
        }

        const int      room = std::max( 1, static_cast<int>( right ) - FromDIP( 8 ) - text );
        const wxFont   font = row.version < 0 ? theme.SmallFont() : theme.Font();
        dc.SetFont( font );
        const wxString title = wxControl::Ellipsize( row.title, dc, wxELLIPSIZE_END, room );
        gc->SetFont( font, quiet && !hover ? theme.Muted() : theme.Text() );
        gc->GetTextExtent( title, &w, &h );
        gc->DrawText( title, text, dot - h / 2 );

        if( !row.detail.IsEmpty() )
        {
            dc.SetFont( theme.SmallFont() );
            gc->SetFont( theme.SmallFont(), theme.Muted() );
            gc->DrawText( wxControl::Ellipsize( row.detail, dc, wxELLIPSIZE_END, size.x - edge - FromDIP( 8 ) - text ), text, dot + h / 2 + FromDIP( 1 ) );
        }
    }

    m_scroll.Paint( gc.get() );
}


void HISTORY_LIST::onMouse( wxMouseEvent& aEvent )
{
    aEvent.Skip();

    if( m_scroll.OnMouse( aEvent ) )
        return;

    const int over = aEvent.Leaving() ? -1 : rowAt( aEvent.GetY() );

    if( over != m_hover )
    {
        m_hover = over;
        SetCursor( over >= 0 ? wxCursor( wxCURSOR_HAND ) : wxNullCursor );
        const wxString tip = over >= 0 && m_rows[over].version >= 0 ? T( "Volver a esta versión" ) : wxString();

        if( GetToolTipText() != tip )
            SetToolTip( tip );

        Refresh();
    }

    if( over >= 0 && ( aEvent.LeftUp() || aEvent.RightUp() ) )
        choose( over );
}


void HISTORY_LIST::choose( int aRow )
{
    const ROW row = m_rows[aRow];

    if( row.version < 0 )
    {
        m_opened.insert( m_versions[row.from].hash );
        rebuild();
        return;
    }

    const HISTORY_VERSION version = m_versions[row.version];
    const wxString        heading = wxString::Format( wxS( "%s, %s · %s" ), Day( version.date ), row.time, row.title );

    // Lo de ahora se guarda antes: por eso basta con elegirlo aquí.
    if( PickChoice( this, { { T( "Volver a esta versión" ), T( "Lo que tienes ahora se guarda antes, así que puedes deshacerlo" ), ICON::RESET } },
                    -1, nullptr, heading ) == 0
            && OnRestore )
    {
        OnRestore( version.hash );
    }
}


HISTORY_PANEL::HISTORY_PANEL( wxWindow* aParent ) :
        wxPanel( aParent )
{
    const THEME& theme = THEME::Get();
    SetBackgroundColour( theme.Bg0() );

    wxBoxSizer*  top = new wxBoxSizer( wxVERTICAL );
    wxBoxSizer*  head = new wxBoxSizer( wxHORIZONTAL );
    FLAT_BUTTON* close = new FLAT_BUTTON( this, wxID_ANY, wxEmptyString, FLAT_BUTTON::KIND::GHOST, ICON::CLOSE );
    close->SetSquare( FromDIP( 26 ) );
    close->SetToolTip( T( "Cerrar el historial" ) );
    close->Bind( wxEVT_BUTTON, [this]( wxCommandEvent& ) { if( OnClose ) OnClose(); } );
    head->Add( MakeLabel( this, T( "Historial" ), theme.Text(), theme.BoldFont() ), 1, wxALIGN_CENTER_VERTICAL | wxLEFT, FromDIP( 12 ) );
    head->Add( close, 0, wxALIGN_CENTER_VERTICAL | wxRIGHT, FromDIP( 6 ) );

    m_list = new HISTORY_LIST( this );
    top->Add( head, 0, wxEXPAND | wxTOP | wxBOTTOM, FromDIP( 6 ) );
    top->Add( m_list, 1, wxEXPAND );
    SetSizer( top );
}

} // namespace AI_DOCK
