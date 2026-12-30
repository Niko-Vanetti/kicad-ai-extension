/*
 * KiCad AI - paneles nativos de IA para KiCad
 * Copyright (C) 2026 Niko Vanetti y colaboradores
 * SPDX-License-Identifier: GPL-3.0-or-later
 */

#include "ai_model_picker.h"
#include "ai_provider_logos.h"

#include <wx/bmpbndl.h>
#include <wx/dcbuffer.h>
#include <wx/dcclient.h>
#include <wx/display.h>
#include <wx/graphics.h>
#include <wx/sizer.h>
#include <wx/textctrl.h>

#include <map>
#include <memory>

namespace AI_DOCK
{

/// Las filas, dibujadas a mano.
class PICK_LIST : public wxScrolledCanvas
{
public:
    explicit PICK_LIST( wxWindow* aParent ) :
            wxScrolledCanvas( aParent, wxID_ANY, wxDefaultPosition, wxDefaultSize,
                              wxBORDER_NONE | wxFULL_REPAINT_ON_RESIZE )
    {
        SetBackgroundStyle( wxBG_STYLE_PAINT );
        SetBackgroundColour( THEME::Get().Bg1() );
        m_scroll.Attach( this );

        Bind( wxEVT_PAINT, &PICK_LIST::onPaint, this );

        for( const auto& type : { wxEVT_MOTION, wxEVT_LEFT_DOWN, wxEVT_LEFT_UP, wxEVT_LEAVE_WINDOW } )
            Bind( type, &PICK_LIST::onMouse, this );
    }

    void SetRows( std::vector<PICK_ROW> aRows, int aSelected )
    {
        m_rows = std::move( aRows );
        m_selected = aSelected;
        SetVirtualSize( -1, ContentHeight() );
        SetScrollRate( 0, FromDIP( 10 ) );
        Reveal();
        Refresh();
    }

    void Move( int aStep )
    {
        if( m_rows.empty() )
            return;

        m_selected = NextPickable( m_rows, m_selected, aStep );
        Reveal();
        Refresh();
    }

    const PICK_ROW* Selected() const
    {
        return m_selected >= 0 && m_selected < static_cast<int>( m_rows.size() ) ? &m_rows[m_selected]
                                                                                 : nullptr;
    }

    int ContentHeight() const
    {
        int y = FromDIP( 4 );

        for( const PICK_ROW& row : m_rows )
            y += height( row );

        return y + FromDIP( 6 );
    }

    void Reveal()
    {
        if( m_selected < 0 || m_selected >= static_cast<int>( m_rows.size() ) )
            return;

        int top = FromDIP( 4 );

        for( int i = 0; i < m_selected; ++i )
            top += height( m_rows[i] );

        const int bottom = top + height( m_rows[m_selected] );

        // La primera de un grupo se enseña con su título.
        if( m_selected > 0 && m_rows[m_selected - 1].kind == PICK_ROW::KIND::HEADER )
            top -= height( m_rows[m_selected - 1] );

        int unit = 0;
        int first = 0;
        GetScrollPixelsPerUnit( nullptr, &unit );
        CalcUnscrolledPosition( 0, 0, nullptr, &first );
        const int view = GetClientSize().y;

        if( unit <= 0 )
            return;

        if( top < first )
            Scroll( 0, top / unit );
        else if( bottom > first + view )
            Scroll( 0, ( bottom - view + unit - 1 ) / unit );
    }

    std::function<void( const PICK_ROW& )> OnPick;

private:
    int height( const PICK_ROW& aRow ) const
    {
        return FromDIP( aRow.kind == PICK_ROW::KIND::HEADER ? 28 : 30 );
    }

    int rowAt( int aY ) const
    {
        int y = FromDIP( 4 );

        for( size_t i = 0; i < m_rows.size(); ++i )
        {
            const int h = height( m_rows[i] );

            if( aY >= y && aY < y + h )
                return static_cast<int>( i );

            y += h;
        }

        return -1;
    }

    void onMouse( wxMouseEvent& aEvent )
    {
        aEvent.Skip();

        // La fila del pie es una sola: al salir el ratón deja de estar señalada.
        if( aEvent.Leaving() && m_rows.size() == 1 )
        {
            m_selected = -1;
            Refresh();
        }

        if( m_scroll.OnMouse( aEvent ) || aEvent.Leaving() )
            return;

        const int row = rowAt( CalcUnscrolledPosition( aEvent.GetPosition() ).y );
        const bool pickable = row >= 0 && m_rows[row].Pickable();
        SetCursor( pickable ? wxCursor( wxCURSOR_HAND ) : wxNullCursor );

        if( pickable && row != m_selected )
        {
            m_selected = row;
            Refresh();
        }

        if( aEvent.LeftDown() )
            m_pressed = row;

        if( aEvent.LeftUp() && pickable && row == m_pressed && OnPick )
        {
            const PICK_ROW picked = m_rows[row];
            CallAfter( [this, picked]() { OnPick( picked ); } );
        }
    }

    void onPaint( wxPaintEvent& )
    {
        wxAutoBufferedPaintDC dc( this );
        const THEME&          theme = THEME::Get();
        dc.SetBackground( wxBrush( theme.Bg1() ) );
        dc.Clear();

        std::unique_ptr<wxGraphicsContext> gc( wxGraphicsContext::Create( dc ) );

        if( !gc )
            return;

        const wxSize size = GetClientSize();
        const int    side = FromDIP( 6 );
        const int    pad = FromDIP( 10 );
        int          y = FromDIP( 4 ) - CalcUnscrolledPosition( wxPoint( 0, 0 ) ).y;

        auto text = [&]( const std::string& aText, const wxFont& aFont, const wxColour& aColour,
                         int aX, int aRoom, int aTop, int aHeight, bool aRight )
        {
            dc.SetFont( aFont );
            const wxString shown = wxControl::Ellipsize( wxString::FromUTF8( aText ), dc,
                                                         wxELLIPSIZE_END, std::max( aRoom, 1 ) );
            const wxSize extent = dc.GetTextExtent( shown );
            gc->SetFont( aFont, aColour );
            gc->DrawText( shown, aRight ? aX + aRoom - extent.x : aX,
                          aTop + ( aHeight - extent.y ) / 2.0 );
            return extent.x;
        };

        for( size_t i = 0; i < m_rows.size(); ++i )
        {
            const PICK_ROW& row = m_rows[i];
            const int       h = height( row );
            const int       top = y;
            y += h;

            if( top + h < 0 || top > size.y )
                continue;

            int left = side + pad;
            int room = size.x - 2 * left;

            // Los logos se dibujan sobre el fondo de la fila, después de señalarla.
            const int mark = row.logo ? FromDIP( 15 ) : 0;
            const int markX = left;
            left += mark ? mark + FromDIP( 8 ) : 0;
            room -= mark ? mark + FromDIP( 8 ) : 0;

            auto drawLogo = [&]( const wxColour& aColour, int aTop, int aHeight )
            {
                if( const wxBitmap& bitmap = logo( row.provider, aColour, mark ); bitmap.IsOk() )
                    gc->DrawBitmap( bitmap, markX, aTop + ( aHeight - mark ) / 2, mark, mark );
            };

            if( row.kind == PICK_ROW::KIND::HEADER )
            {
                drawLogo( theme.Muted(), top + FromDIP( 3 ), h - FromDIP( 3 ) );
                text( row.label, theme.SmallFont(), theme.Muted(), left, room, top + FromDIP( 3 ),
                      h - FromDIP( 3 ), false );
                continue;
            }

            if( row.kind == PICK_ROW::KIND::NOTE )
            {
                text( row.label, theme.SmallFont(), theme.Dim(), left, room, top, h, false );
                continue;
            }

            if( static_cast<int>( i ) == m_selected )
            {
                FillRoundRect( gc.get(), wxRect2DDouble( side, top, size.x - 2 * side, h ),
                               FromDIP( 5 ), theme.Bg3() );
            }

            drawLogo( theme.Text(), top, h );
            int right = room;

            if( row.toggle )
            {
                const double w = FromDIP( 26 ), t = FromDIP( 14 ), knob = t - FromDIP( 4 );
                const double x = left + room - w, at = top + ( h - t ) / 2.0;
                FillRoundRect( gc.get(), wxRect2DDouble( x, at, w, t ), t / 2, row.off ? theme.Line() : theme.Accent() );
                FillRoundRect( gc.get(), wxRect2DDouble( row.off ? x + FromDIP( 2 ) : x + w - knob - FromDIP( 2 ), at + FromDIP( 2 ), knob, knob ),
                               knob / 2, row.off ? theme.Muted() : theme.OnAccent() );
                right -= static_cast<int>( w ) + FromDIP( 10 );
            }

            if( row.current )
            {
                const int icon = FromDIP( 13 );
                DrawIcon( gc.get(), ICON::CHECK,
                          wxRect2DDouble( left + room - icon, top + ( h - icon ) / 2.0, icon, icon ),
                          theme.Accent() );
                right -= icon + FromDIP( 8 );
            }

            if( !row.detail.empty() )
            {
                right -= text( row.detail, theme.SmallFont(), theme.Dim(), left + right / 2, right / 2,
                               top, h, true )
                         + FromDIP( 8 );
            }

            text( row.label, row.current ? theme.BoldFont() : theme.Font(), row.off ? theme.Dim() : theme.Text(), left, right,
                  top, h, false );
        }

        m_scroll.Paint( gc.get() );
    }

    /// El logo de aProvider de ese color y tamaño; se dibuja una vez.
    const wxBitmap& logo( const std::string& aProvider, const wxColour& aColour, int aSize )
    {
        static const wxBitmap none;

        if( aSize <= 0 )
            return none;

        const std::string color( aColour.GetAsString( wxC2S_HTML_SYNTAX ).ToUTF8() );
        const std::string key = aProvider + color + std::to_string( aSize );

        if( auto it = m_logos.find( key ); it != m_logos.end() )
            return it->second;

        std::string svg = ProviderLogo( aProvider );

        for( size_t at = 0; ( at = svg.find( "currentColor", at ) ) != std::string::npos; )
            svg.replace( at, 12, color );

        return m_logos[key] = svg.empty() ? wxBitmap() : wxBitmapBundle::FromSVG( svg.c_str(), wxSize( aSize, aSize ) ).GetBitmap( wxSize( aSize, aSize ) );
    }

    std::map<std::string, wxBitmap> m_logos;
    std::vector<PICK_ROW> m_rows;
    int                   m_selected = -1;
    int                   m_pressed = -1;
    SLIM_SCROLL           m_scroll;
};


MODEL_PICKER::MODEL_PICKER( wxWindow* aAnchor, std::function<void( const PICK_ROW& )> aOnPick ) :
        wxFrame( wxGetTopLevelParent( aAnchor ), wxID_ANY, T( "Elegir modelo" ), wxDefaultPosition,
                 wxDefaultSize, wxBORDER_NONE | wxFRAME_NO_TASKBAR | wxFRAME_FLOAT_ON_PARENT ),
        m_anchor( aAnchor ),
        m_onPick( std::move( aOnPick ) )
{
    SetBackgroundStyle( wxBG_STYLE_PAINT );
    SetBackgroundColour( THEME::Get().Bg1() );

    m_search = new TEXT_BOX( this, T( "Buscar modelo o proveedor…" ), false );
    m_list = new PICK_LIST( this );
    m_list->OnPick = [this]( const PICK_ROW& aRow ) { pick( aRow ); };

    m_foot = new PICK_LIST( this );
    m_foot->OnPick = m_list->OnPick;
    m_foot->Hide();

    wxBoxSizer* top = new wxBoxSizer( wxVERTICAL );
    top->Add( m_search, 0, wxEXPAND | wxALL, FromDIP( 8 ) );
    top->Add( m_list, 1, wxEXPAND | wxLEFT | wxRIGHT | wxBOTTOM, 1 );
    top->Add( m_foot, 0, wxEXPAND | wxLEFT | wxRIGHT | wxBOTTOM | wxTOP, 1 );
    SetSizer( top );

    Bind( wxEVT_PAINT, &MODEL_PICKER::onPaint, this );
    Bind( wxEVT_CHAR_HOOK, &MODEL_PICKER::onCharHook, this );
    // Si el sistema no manda la tecla por la ventana, llega por la caja.
    m_search->GetTextCtrl()->Bind( wxEVT_KEY_DOWN, &MODEL_PICKER::onCharHook, this );
    m_search->GetTextCtrl()->Bind( wxEVT_TEXT,
                                   [this]( wxCommandEvent& e )
                                   {
                                       e.Skip();
                                       filter( false );
                                   } );
    Bind( wxEVT_ACTIVATE,
          [this]( wxActivateEvent& e )
          {
              e.Skip();

              if( e.GetActive() )
                  m_wasActive = true;
              else if( m_wasActive )
                  dismiss();
          } );
    Bind( wxEVT_CLOSE_WINDOW, [this]( wxCloseEvent& ) { dismiss(); } );
}


void MODEL_PICKER::SetManaging( bool aManaging )
{
    m_managing = aManaging;
    m_search->Clear();
}


void MODEL_PICKER::SetCustomTarget( const std::string& aProvider, const std::string& aName )
{
    m_customProvider = aProvider;
    m_customName = aName;
}


void MODEL_PICKER::SetRows( std::vector<PICK_ROW> aRows )
{
    const bool first = m_rows.empty();
    const auto foot = std::find_if( aRows.begin(), aRows.end(), []( const PICK_ROW& row )
                                    { return row.value == "manage" || row.value == "managed"; } );
    m_foot->Show( foot != aRows.end() );

    if( foot != aRows.end() )
    {
        m_foot->SetRows( { *foot }, -1 );
        m_foot->SetMinSize( wxSize( -1, m_foot->ContentHeight() ) );
        aRows.erase( foot );
    }

    m_rows = std::move( aRows );
    filter( !first );
    place();

    if( first )
    {
        Show();
        Raise();
        m_search->GetTextCtrl()->SetFocus();
    }
}


void MODEL_PICKER::filter( bool aKeepSelection )
{
    const wxString        typed = m_search->GetValue().Strip( wxString::both );
    const std::string     search( typed.ToUTF8() );
    std::vector<PICK_ROW> shown = FilterRows( m_rows, search );
    const PICK_ROW*       before = aKeepSelection ? m_list->Selected() : nullptr;

    const bool exists = std::any_of( m_rows.begin(), m_rows.end(),
                                     [&]( const PICK_ROW& row )
                                     { return row.kind == PICK_ROW::KIND::MODEL && row.value == search; } );

    // Un modelo que el proveedor no lista se puede pedir por su nombre exacto.
    if( !search.empty() && !m_customProvider.empty() && !exists && !typed.Contains( wxS( " " ) ) )
    {
        PICK_ROW custom;
        custom.kind = PICK_ROW::KIND::MODEL;
        custom.label = std::string( T( "Usar «" ).ToUTF8() ) + search + std::string( T( "»" ).ToUTF8() );
        custom.detail = m_customName;
        custom.provider = m_customProvider;
        custom.value = search;
        shown.push_back( custom );
    }
    else if( shown.empty() )
    {
        PICK_ROW none;
        none.kind = PICK_ROW::KIND::NOTE;
        none.label = std::string( T( "Ningún modelo se llama así." ).ToUTF8() );
        shown.push_back( none );
    }

    int selected = -1;

    for( size_t i = 0; i < shown.size() && selected < 0; ++i )
    {
        if( before ? shown[i].Pickable() && shown[i].provider == before->provider
                             && shown[i].value == before->value
                   : search.empty() && shown[i].current )
        {
            selected = static_cast<int>( i );
        }
    }

    if( selected < 0 )
        selected = NextPickable( shown, -1, 1 );

    m_list->SetRows( std::move( shown ), selected );
}


void MODEL_PICKER::place()
{
    const wxRect anchor = m_anchor->GetScreenRect();
    const int    monitor = wxDisplay::GetFromPoint( anchor.GetPosition() );
    const wxRect area = wxDisplay( monitor == wxNOT_FOUND ? 0u : unsigned( monitor ) ).GetClientArea();
    const int    gap = FromDIP( 6 );
    const int    above = anchor.y - area.y - 2 * gap;
    const int    below = area.GetBottom() - anchor.GetBottom() - 2 * gap;
    const bool   up = above >= FromDIP( 260 ) || above >= below;
    const int    width = std::min( FromDIP( 330 ), area.width );
    const int    want = m_search->GetBestSize().y + FromDIP( 16 ) + m_list->ContentHeight() + 2
                         + ( m_foot->IsShown() ? m_foot->ContentHeight() + 2 : 0 );
    const int    height = std::max( FromDIP( 120 ), std::min( { want, FromDIP( 430 ), up ? above : below } ) );
    const int    x = std::clamp( anchor.x, area.x, area.x + area.width - width );

    SetSize( x, up ? anchor.y - gap - height : anchor.GetBottom() + gap, width, height );
    Layout();
    m_list->Reveal();              // hasta ahora no se sabía cuánto cabe
}


void MODEL_PICKER::pick( const PICK_ROW& aRow )
{
    if( m_closing )
        return;

    const PICK_ROW picked = aRow;
    auto           onPick = m_onPick;

    if( picked.toggle || picked.value == "manage" || picked.value == "managed" )
    {
        onPick( picked );
        return;
    }

    dismiss();
    onPick( picked );
}


void MODEL_PICKER::dismiss()
{
    if( m_closing )
        return;

    m_closing = true;
    Hide();

    if( OnClosed )
        OnClosed();

    Destroy();
}


void MODEL_PICKER::onCharHook( wxKeyEvent& aEvent )
{
    switch( aEvent.GetKeyCode() )
    {
    case WXK_ESCAPE:
        dismiss();
        return;

    case WXK_UP:
    case WXK_NUMPAD_UP:
        m_list->Move( -1 );
        return;

    case WXK_DOWN:
    case WXK_NUMPAD_DOWN:
        m_list->Move( 1 );
        return;

    case WXK_TAB:
        m_list->Move( aEvent.ShiftDown() ? -1 : 1 );
        return;

    case WXK_RETURN:
    case WXK_NUMPAD_ENTER:
        if( const PICK_ROW* row = m_list->Selected(); row && row->Pickable() )
            pick( *row );

        return;

    default:
        aEvent.Skip();
    }
}


void MODEL_PICKER::onPaint( wxPaintEvent& )
{
    wxAutoBufferedPaintDC dc( this );
    dc.SetPen( wxPen( THEME::Get().Line() ) );
    dc.SetBrush( wxBrush( THEME::Get().Bg1() ) );
    dc.DrawRectangle( GetClientRect() );

    if( m_foot->IsShown() )
        dc.DrawLine( 0, m_foot->GetPosition().y - 1, GetClientSize().x, m_foot->GetPosition().y - 1 );
}

} // namespace AI_DOCK
