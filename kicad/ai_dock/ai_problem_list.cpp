/*
 * KiCad AI - paneles nativos de IA para KiCad
 * Copyright (C) 2026 Niko Vanetti y colaboradores
 * SPDX-License-Identifier: GPL-3.0-or-later
 */

#include "ai_problem_list.h"

#include "ai_dock_theme.h"

#include <algorithm>
#include <memory>

#include <wx/dcbuffer.h>
#include <wx/dcclient.h>
#include <wx/graphics.h>

namespace AI_DOCK
{

namespace
{

wxString U( const std::string& aUtf8 )
{
    return wxString::FromUTF8( aUtf8 );
}


/// Punto del color del tipo con su aro oscuro, como en el lienzo.
void DrawKindDot( wxGraphicsContext* aGc, double aCx, double aCy, double aRadius, ISSUE_KIND aKind )
{
    aGc->SetPen( wxPen( ToWx( IssueOutline() ), 1 ) );
    aGc->SetBrush( wxBrush( ToWx( IssueColour( aKind ) ) ) );
    aGc->DrawEllipse( aCx - aRadius, aCy - aRadius, aRadius * 2, aRadius * 2 );
}


std::vector<wxString> Wrap( wxDC& aDc, const wxString& aText, int aWidth )
{
    std::vector<wxString> out;

    for( const std::string& line : WrapText( std::string( aText.ToUTF8() ), aWidth,
                                             [&aDc]( const std::string& aPiece )
                                             {
                                                 return aDc.GetTextExtent( U( aPiece ) ).x;
                                             } ) )
    {
        out.push_back( U( line ) );
    }

    return out;
}

} // namespace


PROBLEM_LIST::PROBLEM_LIST( wxWindow* aParent ) :
        wxScrolledCanvas( aParent, wxID_ANY, wxDefaultPosition, wxDefaultSize,
                          wxVSCROLL | wxBORDER_NONE | wxFULL_REPAINT_ON_RESIZE )
{
    SetBackgroundStyle( wxBG_STYLE_PAINT );
    SetScrollRate( 0, FromDIP( 8 ) );
    m_scroll.Attach( this );

    Bind( wxEVT_PAINT, &PROBLEM_LIST::onPaint, this );
    Bind( wxEVT_SIZE, &PROBLEM_LIST::onSize, this );
    Bind( wxEVT_MOTION, &PROBLEM_LIST::onMouse, this );
    Bind( wxEVT_LEFT_DOWN, &PROBLEM_LIST::onMouse, this );
    Bind( wxEVT_LEFT_UP, &PROBLEM_LIST::onMouse, this );
    Bind( wxEVT_LEAVE_WINDOW, &PROBLEM_LIST::onMouse, this );

    relayout();
}


void PROBLEM_LIST::SetProblems( const std::vector<PROBLEM>& aProblems )
{
    std::string openId;

    if( m_selected >= 0 && m_selected < static_cast<int>( m_problems.size() ) )
        openId = m_problems[m_selected].id;

    m_problems = aProblems;
    m_selected = -1;

    for( size_t i = 0; i < m_problems.size() && !openId.empty(); ++i )
    {
        if( m_problems[i].id == openId )
            m_selected = static_cast<int>( i );
    }

    contentChanged();
}


void PROBLEM_LIST::SetStatus( const wxString& aText, bool aIsError )
{
    m_status = aText;
    m_statusError = aIsError;
    contentChanged();
}


void PROBLEM_LIST::Select( int aIndex )
{
    if( aIndex >= static_cast<int>( m_problems.size() ) )
        aIndex = -1;

    if( aIndex == m_selected )
        return;

    m_selected = aIndex;

    if( aIndex >= 0 )
        m_collapsed = false;

    contentChanged();

    // Que la fila abierta quede a la vista.
    if( aIndex >= 0 && aIndex < static_cast<int>( m_rows.size() ) )
    {
        int unit = FromDIP( 8 );
        int viewY = 0;
        CalcUnscrolledPosition( 0, 0, nullptr, &viewY );
        const wxRect& rc = m_rows[aIndex].rect;

        if( rc.y < viewY || rc.GetBottom() > viewY + GetClientSize().y )
            Scroll( 0, std::max( 0, rc.y - m_headerHeight ) / unit );
    }
}


void PROBLEM_LIST::contentChanged()
{
    relayout();
    InvalidateBestSize();

    // La lista va dentro de su tarjeta: el alto lo reparte el asistente, que es el abuelo.
    if( GetGrandParent() )
        GetGrandParent()->Layout();

    if( GetParent() )
        GetParent()->Layout();

    Refresh();
}


wxSize PROBLEM_LIST::DoGetBestClientSize() const
{
    // La lista no se come el chat: como mucho el 45 % del asistente, y en una ventana baja
    // menos, para que siempre quepan la caja de escribir y unas líneas de la respuesta.
    int cap = FromDIP( 140 );

    if( GetGrandParent() )
    {
        const int all = GetGrandParent()->GetClientSize().y;
        cap = std::max( FromDIP( 78 ), std::min( all * 45 / 100, all - FromDIP( 290 ) ) );
    }

    return wxSize( -1, std::min( m_contentHeight, cap ) );
}


void PROBLEM_LIST::relayout()
{
    const THEME& theme = THEME::Get();
    wxClientDC   dc( this );
    const int    width = std::max( GetClientSize().x, FromDIP( 200 ) );
    const int    padX = FromDIP( 12 );

    dc.SetFont( theme.BoldFont() );
    m_headerHeight = FromDIP( 34 );
    m_scroll.SetTop( m_headerHeight );

    m_refreshRect = wxRect( width - FromDIP( 8 ) - FromDIP( 24 ), FromDIP( 5 ), FromDIP( 24 ),
                            FromDIP( 24 ) );
    m_menuRect = wxRect( m_refreshRect.x - FromDIP( 26 ), m_refreshRect.y, FromDIP( 24 ),
                         FromDIP( 24 ) );

    int y = m_headerHeight;

    dc.SetFont( theme.SmallFont() );
    m_statusLines.clear();

    if( !m_status.IsEmpty() && !m_collapsed )
    {
        m_statusLines = Wrap( dc, m_status, width - padX * 2 );
        y += static_cast<int>( m_statusLines.size() ) * ( dc.GetCharHeight() + FromDIP( 2 ) )
             + FromDIP( 8 );
    }

    m_rows.assign( m_problems.size(), ROW_LAYOUT() );

    if( !m_collapsed )
    {
        dc.SetFont( theme.Font() );
        const int lineH = dc.GetCharHeight();
        dc.SetFont( theme.SmallFont() );
        const int smallH = dc.GetCharHeight();

        for( size_t i = 0; i < m_problems.size(); ++i )
        {
            const PROBLEM& p = m_problems[i];
            ROW_LAYOUT&    row = m_rows[i];
            int            h = FromDIP( 7 ) + lineH + FromDIP( 2 ) + smallH + FromDIP( 7 );

            if( static_cast<int>( i ) == m_selected )
            {
                const int textW = width - FromDIP( 8 ) * 2 - FromDIP( 30 ) - FromDIP( 10 );
                dc.SetFont( theme.Font() );
                row.detail = Wrap( dc, U( p.detail.empty() ? p.summary : p.detail ), textW );
                h += FromDIP( 4 ) + static_cast<int>( row.detail.size() ) * ( lineH + FromDIP( 2 ) );

                // Una línea por medida y otra por su origen.
                h += static_cast<int>( p.evidence.size() ) * ( smallH * 2 + FromDIP( 6 ) );
                h += FromDIP( 8 ) + FromDIP( 28 ) + FromDIP( 10 );

                int bx = FromDIP( 8 ) + FromDIP( 30 );
                int by = y + h - FromDIP( 10 ) - FromDIP( 28 );
                dc.SetFont( theme.BoldFont() );
                wxString searchLabel = p.kind == ISSUE_KIND::PART ? T( "Buscar pieza" )
                                                                   : T( "Buscar solución" );
                row.search = wxRect( bx, by, dc.GetTextExtent( searchLabel ).x + FromDIP( 24 ),
                                     FromDIP( 28 ) );
                dc.SetFont( theme.Font() );
                row.ignore = wxRect( row.search.GetRight() + FromDIP( 8 ), by,
                                     dc.GetTextExtent( T( "Ignorar" ) ).x + FromDIP( 20 ),
                                     FromDIP( 28 ) );
            }

            row.rect = wxRect( FromDIP( 6 ), y, width - FromDIP( 12 ), h );
            y += h + FromDIP( 2 );
        }

        if( m_problems.empty() && m_status.IsEmpty() )
            y += FromDIP( 34 );

        y += FromDIP( 6 );
    }

    m_contentHeight = y;
    SetVirtualSize( width, m_contentHeight );
}


void PROBLEM_LIST::onSize( wxSizeEvent& aEvent )
{
    relayout();
    Refresh();
    aEvent.Skip();
}


PROBLEM_LIST::HIT PROBLEM_LIST::hitTest( const wxPoint& aPos, int* aRow ) const
{
    *aRow = -1;

    if( aPos.y < 0 )
        return HIT::NONE;

    int viewY = 0;
    CalcUnscrolledPosition( 0, 0, nullptr, &viewY );

    // La cabecera no se mueve con la lista.
    if( aPos.y < m_headerHeight )
    {
        if( m_refreshRect.Contains( aPos ) )
            return HIT::REFRESH;

        if( m_menuRect.Contains( aPos ) )
            return HIT::MENU;

        return HIT::HEADER;
    }

    wxPoint p( aPos.x, aPos.y + viewY );

    for( size_t i = 0; i < m_rows.size(); ++i )
    {
        const ROW_LAYOUT& row = m_rows[i];

        if( !row.rect.Contains( p ) )
            continue;

        *aRow = static_cast<int>( i );

        if( static_cast<int>( i ) == m_selected )
        {
            if( row.search.Contains( p ) )
                return HIT::SEARCH;

            if( row.ignore.Contains( p ) )
                return HIT::IGNORE_BTN;
        }

        return HIT::ROW;
    }

    return HIT::NONE;
}


void PROBLEM_LIST::onMouse( wxMouseEvent& aEvent )
{
    if( m_scroll.OnMouse( aEvent ) )
        return;

    int row = -1;
    HIT hit = aEvent.Leaving() ? HIT::NONE : hitTest( aEvent.GetPosition(), &row );

    if( aEvent.LeftDown() )
    {
        m_pressed = true;
        return;
    }

    if( aEvent.LeftUp() && m_pressed )
    {
        m_pressed = false;

        switch( hit )
        {
        case HIT::HEADER:
            m_collapsed = !m_collapsed;
            contentChanged();
            break;

        case HIT::REFRESH:
            if( OnRefresh )
                OnRefresh();

            break;

        case HIT::MENU:
            if( OnMenu )
                OnMenu( wxPoint( m_menuRect.x, m_menuRect.GetBottom() ) );

            break;

        case HIT::ROW:
        {
            int next = row == m_selected ? -1 : row;
            Select( next );

            if( OnSelect )
                OnSelect( next );

            break;
        }

        case HIT::SEARCH:
            if( OnSearch )
                OnSearch( row );

            break;

        case HIT::IGNORE_BTN:
            if( OnIgnore )
                OnIgnore( row );

            break;

        case HIT::NONE:
            break;
        }

        return;
    }

    if( hit != m_hover || row != m_hoverRow )
    {
        m_hover = hit;
        m_hoverRow = row;
        SetCursor( hit == HIT::NONE ? wxNullCursor : wxCursor( wxCURSOR_HAND ) );

        if( hit == HIT::REFRESH )
            SetToolTip( T( "Revisar la placa otra vez" ) );
        else if( hit == HIT::MENU )
            SetToolTip( T( "Opciones de los problemas" ) );
        else if( hit == HIT::HEADER )
            SetToolTip( m_collapsed ? T( "Mostrar la lista" ) : T( "Ocultar la lista" ) );
        else
            UnsetToolTip();

        Refresh();
    }

    aEvent.Skip();
}


void PROBLEM_LIST::paintHeader( wxGraphicsContext* aGc, int aWidth )
{
    const THEME& theme = THEME::Get();
    wxClientDC   mdc( this );

    aGc->SetPen( *wxTRANSPARENT_PEN );
    aGc->SetBrush( wxBrush( theme.Bg0() ) );
    aGc->DrawRectangle( 0, 0, aWidth, m_headerHeight );

    // Flecha: abajo si la lista está abierta, a la derecha si está cerrada.
    double cx = FromDIP( 16 );
    double cy = m_headerHeight / 2.0;
    double a = FromDIP( 4 );
    wxGraphicsPath arrow = aGc->CreatePath();

    if( m_collapsed )
    {
        arrow.MoveToPoint( cx - a / 2, cy - a );
        arrow.AddLineToPoint( cx + a / 2, cy );
        arrow.AddLineToPoint( cx - a / 2, cy + a );
    }
    else
    {
        arrow.MoveToPoint( cx - a, cy - a / 2 );
        arrow.AddLineToPoint( cx, cy + a / 2 );
        arrow.AddLineToPoint( cx + a, cy - a / 2 );
    }

    aGc->SetPen( wxPen( theme.Muted(), FromDIP( 2 ) ) );
    aGc->StrokePath( arrow );

    mdc.SetFont( theme.BoldFont() );
    wxString title = T( "Problemas" );
    double   tx = FromDIP( 28 );
    aGc->SetFont( theme.BoldFont(), theme.Text() );
    aGc->DrawText( title, tx, cy - mdc.GetCharHeight() / 2.0 );
    tx += mdc.GetTextExtent( title ).x + FromDIP( 10 );

    // Cuántos hay de cada tipo, con su color.
    std::vector<int> counts = CountByKind( m_problems );
    mdc.SetFont( theme.SmallFont() );
    aGc->SetFont( theme.SmallFont(), theme.Muted() );

    for( int k = 0; k < 4; ++k )
    {
        if( !counts[k] )
            continue;

        wxString n = wxString::Format( wxS( "%d" ), counts[k] );
        double   w = FromDIP( 8 ) + FromDIP( 5 ) + mdc.GetTextExtent( n ).x;

        if( tx + w > m_menuRect.x - FromDIP( 4 ) )
            break;

        DrawKindDot( aGc, tx + FromDIP( 4 ), cy, FromDIP( 4 ), static_cast<ISSUE_KIND>( k ) );
        aGc->DrawText( n, tx + FromDIP( 11 ), cy - mdc.GetCharHeight() / 2.0 );
        tx += w + FromDIP( 9 );
    }

    for( HIT which : { HIT::MENU, HIT::REFRESH } )
    {
        const wxRect& rc = which == HIT::MENU ? m_menuRect : m_refreshRect;

        if( m_hover == which )
            FillRoundRect( aGc, wxRect2DDouble( rc.x, rc.y, rc.width, rc.height ), FromDIP( 6 ),
                           theme.Bg3() );

        if( which == HIT::REFRESH )
        {
            int side = FromDIP( 14 );
            DrawIcon( aGc, ICON::RESET,
                      wxRect2DDouble( rc.x + ( rc.width - side ) / 2.0,
                                      rc.y + ( rc.height - side ) / 2.0, side, side ),
                      theme.Muted() );
        }
        else
        {
            aGc->SetPen( *wxTRANSPARENT_PEN );
            aGc->SetBrush( wxBrush( theme.Muted() ) );
            double r = FromDIP( 1.6 );

            for( int i = -1; i <= 1; ++i )
            {
                double x = rc.x + rc.width / 2.0 + i * FromDIP( 5 );
                double y = rc.y + rc.height / 2.0;
                aGc->DrawEllipse( x - r, y - r, r * 2, r * 2 );
            }
        }
    }

    aGc->SetPen( wxPen( theme.Line(), 1 ) );
    aGc->StrokeLine( 0, m_headerHeight - 0.5, aWidth, m_headerHeight - 0.5 );
}


void PROBLEM_LIST::paintRow( wxGraphicsContext* aGc, int aIndex, int aWidth )
{
    wxUnusedVar( aWidth );

    const THEME&      theme = THEME::Get();
    const PROBLEM&    p = m_problems[aIndex];
    const ROW_LAYOUT& row = m_rows[aIndex];
    const bool        open = aIndex == m_selected;
    const bool        hover = aIndex == m_hoverRow;
    wxClientDC        mdc( this );

    mdc.SetFont( theme.Font() );
    const int lineH = mdc.GetCharHeight();
    mdc.SetFont( theme.SmallFont() );
    const int smallH = mdc.GetCharHeight();

    const wxRect& rc = row.rect;

    if( open || hover )
        FillRoundRect( aGc, wxRect2DDouble( rc.x, rc.y, rc.width, rc.height ), FromDIP( 8 ),
                       open ? theme.Bg2() : theme.Bg1(), open ? theme.Line() : wxNullColour );

    // Raya del color del tipo a la izquierda de la fila abierta.
    if( open )
    {
        aGc->SetPen( *wxTRANSPARENT_PEN );
        aGc->SetBrush( wxBrush( ToWx( IssueColour( p.kind ) ) ) );
        aGc->DrawRoundedRectangle( rc.x + FromDIP( 1 ), rc.y + FromDIP( 8 ), FromDIP( 3 ),
                                   rc.height - FromDIP( 16 ), FromDIP( 1.5 ) );
    }

    double y = rc.y + FromDIP( 7 );
    DrawKindDot( aGc, rc.x + FromDIP( 16 ), y + lineH / 2.0, FromDIP( 5 ), p.kind );

    const double tx = rc.x + FromDIP( 30 );
    const double maxW = rc.GetRight() - FromDIP( 8 ) - tx;

    auto ellipsize = [&mdc, maxW]( const wxString& aText )
    {
        if( mdc.GetTextExtent( aText ).x <= maxW )
            return aText;

        wxString cut = aText;

        while( !cut.IsEmpty() && mdc.GetTextExtent( cut + wxS( "…" ) ).x > maxW )
            cut.RemoveLast();

        return cut + wxS( "…" );
    };

    mdc.SetFont( open ? theme.BoldFont() : theme.Font() );
    aGc->SetFont( open ? theme.BoldFont() : theme.Font(), theme.Text() );
    aGc->DrawText( ellipsize( U( p.title ) ), tx, y );
    y += lineH + FromDIP( 2 );

    mdc.SetFont( theme.SmallFont() );
    wxString place = U( IssueKindName( p.kind ) );

    if( !p.place.empty() )
        place += wxS( " · " ) + U( p.place );

    aGc->SetFont( theme.SmallFont(), theme.Muted() );
    aGc->DrawText( ellipsize( place ), tx, y );
    y += smallH + FromDIP( 7 );

    if( !open )
        return;

    y += FromDIP( 4 );
    aGc->SetFont( theme.Font(), theme.Text() );

    for( const wxString& line : row.detail )
    {
        aGc->DrawText( line, tx, y );
        y += lineH + FromDIP( 2 );
    }

    for( const PROBLEM_EVIDENCE& ev : p.evidence )
    {
        y += FromDIP( 6 );
        mdc.SetFont( theme.SmallFont() );
        wxString label = U( ev.label ) + wxS( ": " );
        aGc->SetFont( theme.SmallFont(), theme.Muted() );
        aGc->DrawText( label, tx, y );
        aGc->SetFont( theme.SmallFont(), theme.Text() );
        aGc->DrawText( U( ev.text ), tx + mdc.GetTextExtent( label ).x, y );
        y += smallH;

        if( !ev.source.empty() )
        {
            aGc->SetFont( theme.SmallFont(), theme.Dim() );
            aGc->DrawText( ellipsize( T( "según " ) + U( ev.source ) ), tx, y );
        }

        y += smallH;
    }

    // Botones de la fila abierta.
    const bool searchHover = m_hover == HIT::SEARCH && hover;
    const bool ignoreHover = m_hover == HIT::IGNORE_BTN && hover;
    wxString   searchLabel = p.kind == ISSUE_KIND::PART ? T( "Buscar pieza" ) : T( "Buscar solución" );

    wxColour accent = theme.Accent();

    if( searchHover )
        accent = accent.ChangeLightness( 112 );

    FillRoundRect( aGc, wxRect2DDouble( row.search.x, row.search.y, row.search.width, row.search.height ),
                   FromDIP( 7 ), accent );
    mdc.SetFont( theme.BoldFont() );
    aGc->SetFont( theme.BoldFont(), theme.OnAccent() );
    wxSize ts = mdc.GetTextExtent( searchLabel );
    aGc->DrawText( searchLabel, row.search.x + ( row.search.width - ts.x ) / 2.0,
                   row.search.y + ( row.search.height - ts.y ) / 2.0 );

    FillRoundRect( aGc, wxRect2DDouble( row.ignore.x, row.ignore.y, row.ignore.width, row.ignore.height ),
                   FromDIP( 7 ), ignoreHover ? theme.Bg3() : theme.Bg2(), theme.Line() );
    mdc.SetFont( theme.Font() );
    aGc->SetFont( theme.Font(), theme.Muted() );
    ts = mdc.GetTextExtent( T( "Ignorar" ) );
    aGc->DrawText( T( "Ignorar" ), row.ignore.x + ( row.ignore.width - ts.x ) / 2.0,
                   row.ignore.y + ( row.ignore.height - ts.y ) / 2.0 );
}


void PROBLEM_LIST::onPaint( wxPaintEvent& )
{
    wxAutoBufferedPaintDC dc( this );
    const THEME&          theme = THEME::Get();

    dc.SetBackground( wxBrush( theme.Bg0() ) );
    dc.Clear();

    std::unique_ptr<wxGraphicsContext> gc( wxGraphicsContext::Create( dc ) );

    if( !gc )
        return;

    const int width = GetClientSize().x;
    int       viewY = 0;
    CalcUnscrolledPosition( 0, 0, nullptr, &viewY );

    wxClientDC mdc( this );

    gc->PushState();
    gc->Translate( 0, -viewY );

    int y = m_headerHeight;

    if( !m_statusLines.empty() )
    {
        mdc.SetFont( theme.SmallFont() );
        y += FromDIP( 4 );
        gc->SetFont( theme.SmallFont(), m_statusError ? theme.Error() : theme.Muted() );

        for( const wxString& line : m_statusLines )
        {
            gc->DrawText( line, FromDIP( 12 ), y );
            y += mdc.GetCharHeight() + FromDIP( 2 );
        }
    }

    if( !m_collapsed )
    {
        for( size_t i = 0; i < m_rows.size(); ++i )
        {
            const wxRect& rc = m_rows[i].rect;

            if( rc.GetBottom() < viewY + m_headerHeight || rc.y > viewY + GetClientSize().y )
                continue;

            paintRow( gc.get(), static_cast<int>( i ), width );
        }

        if( m_problems.empty() && m_status.IsEmpty() )
        {
            mdc.SetFont( theme.Font() );
            double cy = m_headerHeight + FromDIP( 17 );
            gc->SetPen( wxPen( theme.Ok(), FromDIP( 2 ) ) );
            wxGraphicsPath check = gc->CreatePath();
            check.MoveToPoint( FromDIP( 12 ), cy );
            check.AddLineToPoint( FromDIP( 16 ), cy + FromDIP( 4 ) );
            check.AddLineToPoint( FromDIP( 23 ), cy - FromDIP( 4 ) );
            gc->StrokePath( check );
            gc->SetFont( theme.Font(), theme.Muted() );
            gc->DrawText( T( "La revisión automática no encontró problemas." ), FromDIP( 30 ),
                          cy - mdc.GetCharHeight() / 2.0 );
        }
    }

    gc->PopState();

    // La cabecera se pinta encima, fija.
    paintHeader( gc.get(), width );
    m_scroll.Paint( gc.get() );
}

} // namespace AI_DOCK
