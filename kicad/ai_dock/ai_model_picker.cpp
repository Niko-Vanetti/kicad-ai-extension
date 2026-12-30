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
#include <wx/stattext.h>
#include <wx/textctrl.h>

#include <map>
#include <memory>

#ifdef __WXMSW__
#include <wx/msw/wrapwin.h>
#include <dwmapi.h>
#endif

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
        SetBackgroundColour( THEME::Get().Well() );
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
    std::function<void( const PICK_ROW& )> OnStar;
    std::function<void( const PICK_ROW& )> OnMore;
    std::function<void( const PICK_ROW& )> OnFold;

private:
    int side() const { return FromDIP( 8 ); }
    int gutter() const { return FromDIP( 36 ); }    ///< la marca y los logos; el texto va siempre alineado detrás

    /// La estrella de una fila o el «…» de un grupo, a la derecha.
    bool onButton( int aX ) const { return aX > GetClientSize().x - side() - FromDIP( 40 ); }

    int height( const PICK_ROW& aRow ) const
    {
        if( aRow.kind == PICK_ROW::KIND::HEADER )
            return FromDIP( aRow.card ? 54 : 40 );

        return FromDIP( 34 );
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

        if( aEvent.Leaving() )
        {
            m_button = -1;
            Refresh();
        }

        if( m_scroll.OnMouse( aEvent ) || aEvent.Leaving() )
            return;

        const int       row = rowAt( CalcUnscrolledPosition( aEvent.GetPosition() ).y );
        const PICK_ROW* one = row >= 0 ? &m_rows[row] : nullptr;
        const bool      live = one && ( one->Pickable() || one->card );
        const bool      starry = one && one->kind == PICK_ROW::KIND::MODEL && !one->toggle;
        const int       button = live && ( starry || one->card ) && onButton( aEvent.GetX() ) ? row : -1;
        SetCursor( live ? wxCursor( wxCURSOR_HAND ) : wxNullCursor );

        if( button != m_button || ( one && one->Pickable() && row != m_selected ) )
        {
            m_button = button;

            if( one && one->Pickable() )
                m_selected = row;

            Refresh();
        }

        if( aEvent.LeftDown() )
            m_pressed = row;

        if( !aEvent.LeftUp() || !live || row != m_pressed )
            return;

        const auto& act = one->card ? ( button >= 0 ? OnMore : OnFold ) : ( button >= 0 ? OnStar : OnPick );

        if( act )
            CallAfter( [act, picked = *one]() { act( picked ); } );
    }

    void onPaint( wxPaintEvent& )
    {
        wxAutoBufferedPaintDC dc( this );
        const THEME&          theme = THEME::Get();
        dc.SetBackground( wxBrush( theme.Well() ) );
        dc.Clear();

        std::unique_ptr<wxGraphicsContext> gc( wxGraphicsContext::Create( dc ) );

        if( !gc )
            return;

        const wxSize size = GetClientSize();
        const int    text = side() + gutter();
        int          y = FromDIP( 4 ) - CalcUnscrolledPosition( wxPoint( 0, 0 ) ).y;

        auto write = [&]( const std::string& aText, const wxFont& aFont, const wxColour& aColour, int aX, int aRoom, int aTop,
                          int aHeight, bool aRight = false )
        {
            dc.SetFont( aFont );
            const wxString shown = wxControl::Ellipsize( wxString::FromUTF8( aText ), dc, wxELLIPSIZE_END, std::max( aRoom, 1 ) );
            const wxSize   extent = dc.GetTextExtent( shown );
            gc->SetFont( aFont, aColour );
            gc->DrawText( shown, aRight ? aX + aRoom - extent.x : aX, aTop + ( aHeight - extent.y ) / 2.0 );
            return extent.x;
        };
        auto icon = [&]( ICON aIcon, int aX, int aTop, int aHeight, int aSize, const wxColour& aColour )
        { DrawIcon( gc.get(), aIcon, wxRect2DDouble( aX, aTop + ( aHeight - aSize ) / 2.0, aSize, aSize ), aColour ); };

        // Los grupos que se pliegan van cada uno en su tarjeta.
        for( size_t i = 0, top = 0; i < m_rows.size(); ++i )
        {
            const int h = height( m_rows[i] );

            if( m_rows[i].card )
            {
                int whole = h;

                for( size_t k = i + 1; k < m_rows.size() && m_rows[k].kind != PICK_ROW::KIND::HEADER; ++k )
                    whole += height( m_rows[k] );

                const int at = y + static_cast<int>( top ) + FromDIP( 8 );

                if( at < size.y && at + whole > 0 )
                {
                    FillRoundRect( gc.get(), wxRect2DDouble( side(), at, size.x - 2 * side(), whole - FromDIP( 8 ) ), FromDIP( 8 ),
                                   theme.Bg0(), theme.Line() );
                }
            }

            top += h;
        }

        for( size_t i = 0; i < m_rows.size(); ++i )
        {
            const PICK_ROW& row = m_rows[i];
            const int       h = height( row );
            const int       top = y;
            y += h;

            if( top + h < 0 || top > size.y )
                continue;

            const bool here = static_cast<int>( i ) == m_selected;
            const bool button = static_cast<int>( i ) == m_button;
            const int  inner = side() + FromDIP( 14 );
            const int  mark = FromDIP( 16 );
            int        right = size.x - inner;

            auto drawLogo = [&]( int aX, const wxColour& aColour, int aTop, int aHeight )
            {
                if( const wxBitmap& bitmap = logo( row.provider, aColour, mark ); row.logo && bitmap.IsOk() )
                    gc->DrawBitmap( bitmap, aX, aTop + ( aHeight - mark ) / 2, mark, mark );
            };

            if( row.kind == PICK_ROW::KIND::HEADER && row.card )
            {
                const int at = top + FromDIP( 8 ), tall = h - FromDIP( 8 );
                drawLogo( inner, theme.Text(), at, tall );
                const int left = inner + ( row.logo ? mark + FromDIP( 10 ) : 0 );
                const int wide = write( row.label, theme.BoldFont(), theme.Text(), left, right - left - FromDIP( 130 ), at, tall );
                icon( row.closed ? ICON::CHEVRON_RIGHT : ICON::CHEVRON_DOWN, left + wide + FromDIP( 8 ), at, tall, FromDIP( 13 ), theme.Muted() );

                if( button )
                {
                    const int s = FromDIP( 26 );
                    FillRoundRect( gc.get(), wxRect2DDouble( right - FromDIP( 21 ), at + ( tall - s ) / 2.0, s, s ), FromDIP( 6 ), theme.Bg3() );
                }

                icon( ICON::MORE, right - mark, at, tall, mark, button ? theme.Text() : theme.Muted() );
                write( row.detail, theme.SmallFont(), theme.Dim(), right - FromDIP( 124 ), FromDIP( 94 ), at, tall, true );

                if( !row.closed )
                {
                    gc->SetPen( wxPen( theme.Line() ) );
                    gc->StrokeLine( inner, top + h - 1, right, top + h - 1 );
                }

                continue;
            }

            if( row.kind == PICK_ROW::KIND::HEADER )
            {
                const int at = top + FromDIP( 10 ), tall = h - FromDIP( 10 );
                drawLogo( side() + FromDIP( 11 ), theme.Muted(), at, tall );
                write( row.label, theme.Font(), theme.Muted(), text, right - text, at, tall );
                continue;
            }

            const int left = row.toggle ? inner : text;

            if( row.kind == PICK_ROW::KIND::NOTE )
            {
                write( row.label, theme.SmallFont(), theme.Dim(), row.toggle ? inner : text, right - text, top, h );
                continue;
            }

            if( here )
            {
                const int in = side() + ( row.toggle ? FromDIP( 5 ) : 0 );
                FillRoundRect( gc.get(), wxRect2DDouble( in, top + 1, size.x - 2 * in, h - 2 ), FromDIP( 7 ), theme.Bg3() );
            }

            drawLogo( side() + FromDIP( 11 ), theme.Text(), top, h );

            if( row.current )
                icon( ICON::CHECK, side() + FromDIP( 11 ), top, h, FromDIP( 15 ), theme.Accent() );

            if( row.toggle )
            {
                const double w = FromDIP( 26 ), t = FromDIP( 15 ), knob = t - FromDIP( 4 );
                const double x = right - w, at = top + ( h - t ) / 2.0;
                FillRoundRect( gc.get(), wxRect2DDouble( x, at, w, t ), t / 2, row.off ? theme.Line() : theme.Accent() );
                FillRoundRect( gc.get(), wxRect2DDouble( row.off ? x + FromDIP( 2 ) : x + w - knob - FromDIP( 2 ), at + FromDIP( 2 ), knob, knob ),
                               knob / 2, row.off ? theme.Muted() : theme.OnAccent() );
                right -= static_cast<int>( w ) + FromDIP( 12 );
            }
            else if( row.kind == PICK_ROW::KIND::MODEL )
            {
                // La estrella sale al señalarla; en las que ya lo son, siempre.
                if( here || row.starred )
                {
                    icon( row.starred ? ICON::STAR_ON : ICON::STAR, right - mark, top, h, mark,
                          button ? theme.Text() : row.starred ? theme.Muted() : theme.Dim() );
                }

                right -= mark + FromDIP( 12 );
            }

            if( !row.detail.empty() )
                right -= write( row.detail, theme.SmallFont(), theme.Muted(), left + ( right - left ) / 2, ( right - left ) / 2, top, h, true ) + FromDIP( 10 );

            int x = left;
            x += write( row.label, theme.Font(), row.off ? theme.Muted() : theme.Text(), x, right - x, top, h ) + FromDIP( 8 );

            if( !row.by.empty() && right - x > FromDIP( 40 ) )
                x += write( row.by, theme.Font(), theme.Dim(), x, right - x, top, h ) + FromDIP( 8 );

            if( !row.tag.empty() && right - x > FromDIP( 50 ) )
            {
                dc.SetFont( theme.SmallFont() );
                const wxSize wide = dc.GetTextExtent( wxString::FromUTF8( row.tag ) );
                const int    tall = wide.y + FromDIP( 3 );
                FillRoundRect( gc.get(), wxRect2DDouble( x, top + ( h - tall ) / 2.0, wide.x + FromDIP( 10 ), tall ), FromDIP( 3 ), theme.Bg3(), theme.Line() );
                write( row.tag, theme.SmallFont(), theme.Text(), x + FromDIP( 5 ), right - x, top, h );
            }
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
    int                   m_button = -1;    ///< la fila con el ratón sobre su estrella o su «…»
    SLIM_SCROLL           m_scroll;
};


namespace
{

/// Oscurece la ventana de aOwner; pulsarla cierra lo que hay delante.
wxFrame* MakeShade( wxWindow* aOwner )
{
    wxWindow* behind = wxGetTopLevelParent( aOwner );
    wxFrame*  shade = new wxFrame( behind, wxID_ANY, wxEmptyString, wxDefaultPosition, wxDefaultSize,
                                   wxBORDER_NONE | wxFRAME_NO_TASKBAR | wxFRAME_FLOAT_ON_PARENT );
    shade->SetBackgroundColour( *wxBLACK );
    shade->SetSize( wxRect( behind->ClientToScreen( wxPoint( 0, 0 ) ), behind->GetClientSize() ) );
    shade->SetTransparent( 130 );
    shade->ShowWithoutActivating();
    return shade;
}

} // namespace


MODEL_PICKER::MODEL_PICKER( wxWindow* aOwner, MODE aMode, std::function<void( const PICK_ROW& )> aOnPick ) :
        wxFrame( MakeShade( aOwner ), wxID_ANY, T( "Elegir modelo" ), wxDefaultPosition, wxDefaultSize,
                 wxBORDER_NONE | wxFRAME_NO_TASKBAR | wxFRAME_FLOAT_ON_PARENT ),
        m_shade( static_cast<wxFrame*>( GetParent() ) ),
        m_onPick( std::move( aOnPick ) ),
        m_mode( aMode ),
        m_first( aMode ),
        m_before( aMode )
{
    const THEME& theme = THEME::Get();
    SetBackgroundStyle( wxBG_STYLE_PAINT );
    SetBackgroundColour( theme.Well() );

#ifdef __WXMSW__
    // Esquinas redondas, borde y sombra de Windows 11; en los anteriores no hace nada.
    const int      round = 2;
    const wxColour line = theme.Line();
    const COLORREF edge = line.Red() | line.Green() << 8 | line.Blue() << 16;
    DwmSetWindowAttribute( static_cast<HWND>( GetHandle() ), 33, &round, sizeof( round ) );
    DwmSetWindowAttribute( static_cast<HWND>( GetHandle() ), 34, &edge, sizeof( edge ) );
#endif

    using KIND = FLAT_BUTTON::KIND;
    m_back = new FLAT_BUTTON( this, wxID_ANY, wxEmptyString, KIND::GHOST, ICON::CHEVRON_LEFT );
    m_back->SetToolTip( T( "Volver" ) );
    m_title = MakeLabel( this, wxEmptyString, theme.Text(), theme.BoldFont() );
    m_about = MakeLabel( this, wxEmptyString, theme.Muted(), theme.Font() );
    m_connect = new FLAT_BUTTON( this, wxID_ANY, T( "Conectar proveedor" ), KIND::SECONDARY, ICON::PLUS );
    m_search = new TEXT_BOX( this, T( "Buscar por nombre o proveedor" ), false );
    m_search->SetFlat( theme.Well() );
    m_plus = new FLAT_BUTTON( this, wxID_ANY, wxEmptyString, KIND::GHOST, ICON::PLUS );
    m_plus->SetToolTip( T( "Conectar proveedor" ) );
    m_sliders = new FLAT_BUTTON( this, wxID_ANY, wxEmptyString, KIND::GHOST, ICON::SLIDERS );
    m_sliders->SetToolTip( T( "Gestionar modelos" ) );
    m_list = new PICK_LIST( this );
    m_list->OnPick = [this]( const PICK_ROW& aRow ) { pick( aRow ); };
    m_list->OnStar = [this]( const PICK_ROW& aRow ) { OnStar( aRow ); };
    m_list->OnMore = [this]( const PICK_ROW& aRow ) { OnMore( aRow ); };
    m_list->OnFold = [this]( const PICK_ROW& aRow ) { OnFold( aRow ); };

    m_back->Bind( wxEVT_BUTTON, [this]( wxCommandEvent& ) { back(); } );
    m_connect->Bind( wxEVT_BUTTON, [this]( wxCommandEvent& ) { setMode( MODE::CONNECT ); } );
    m_plus->Bind( wxEVT_BUTTON, [this]( wxCommandEvent& ) { setMode( MODE::CONNECT ); } );
    m_sliders->Bind( wxEVT_BUTTON, [this]( wxCommandEvent& ) { setMode( MODE::MANAGE ); } );

    wxBoxSizer* names = new wxBoxSizer( wxVERTICAL );
    names->Add( m_title );
    names->Add( m_about, 0, wxTOP, FromDIP( 3 ) );

    wxBoxSizer* head = new wxBoxSizer( wxHORIZONTAL );
    head->Add( m_back, 0, wxALIGN_CENTRE_VERTICAL | wxRIGHT, FromDIP( 6 ) );
    head->Add( names, 1, wxALIGN_CENTRE_VERTICAL );
    head->Add( m_connect, 0, wxALIGN_CENTRE_VERTICAL );
    m_head = head;

    wxBoxSizer* find = new wxBoxSizer( wxHORIZONTAL );
    find->AddSpacer( FromDIP( 36 ) );       // la lupa se pinta ahí
    find->Add( m_search, 1, wxALIGN_CENTRE_VERTICAL );
    find->Add( m_plus, 0, wxALIGN_CENTRE_VERTICAL );
    find->Add( m_sliders, 0, wxALIGN_CENTRE_VERTICAL );

    wxBoxSizer* top = new wxBoxSizer( wxVERTICAL );
    top->Add( head, 0, wxEXPAND | wxLEFT | wxRIGHT | wxTOP, FromDIP( 14 ) );
    top->Add( find, 0, wxEXPAND | wxLEFT | wxRIGHT | wxTOP | wxBOTTOM, FromDIP( 8 ) );
    top->Add( m_list, 1, wxEXPAND | wxLEFT | wxRIGHT | wxBOTTOM | wxTOP, 1 );
    SetSizer( top );
    place( wxGetTopLevelParent( aOwner ) );
    dress();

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
              else if( m_wasActive && !m_asking )
                  Dismiss();
          } );
    Bind( wxEVT_CLOSE_WINDOW, [this]( wxCloseEvent& ) { Dismiss(); } );
    m_shade->Bind( wxEVT_LEFT_DOWN, [this]( wxMouseEvent& ) { Dismiss(); } );
}


void MODEL_PICKER::dress()
{
    const bool plain = m_mode == MODE::PICK;
    m_head->ShowItems( !plain );
    m_back->Show( !plain && m_mode != m_first );
    m_connect->Show( m_mode == MODE::MANAGE );
    m_plus->Show( plain );
    m_sliders->Show( plain );
    m_title->SetLabel( m_mode == MODE::MANAGE ? T( "Gestionar modelos" ) : T( "Conectar proveedor" ) );
    m_about->SetLabel( m_mode == MODE::MANAGE ? T( "Elige qué modelos aparecen en el selector." )
                                              : T( "Con tu clave de API, tu cuenta o un modelo en tu equipo." ) );
    Layout();
    Refresh();
}


void MODEL_PICKER::setMode( MODE aMode )
{
    m_before = m_mode == MODE::MANAGE && aMode == MODE::CONNECT ? MODE::MANAGE : m_first;
    m_mode = aMode;
    m_filled = false;
    m_rows.clear();
    m_search->Clear();
    dress();
    OnMode();
    m_search->GetTextCtrl()->SetFocus();
}


void MODEL_PICKER::back()
{
    if( m_mode == m_first )
        Dismiss();
    else
        setMode( m_before );
}


int MODEL_PICKER::Ask( std::vector<CHOICE> aChoices )
{
    wxWeakRef<MODEL_PICKER> alive( this );
    m_asking = true;
    const int picked = PickChoice( this, std::move( aChoices ) );

    if( !alive )
        return -1;

    m_asking = false;

    // Se pulsó en otra ventana.
    if( picked < 0 && m_wasActive && !IsActive() )
        Dismiss();

    return picked;
}


void MODEL_PICKER::SetCustomTarget( const std::string& aProvider, const std::string& aName )
{
    m_customProvider = aProvider;
    m_customName = aName;
}


void MODEL_PICKER::SetRows( std::vector<PICK_ROW> aRows )
{
    const bool first = !m_filled;
    m_filled = true;
    m_rows = std::move( aRows );
    filter( !first );

    if( !IsShown() )
    {
        Show();
        Raise();
        m_search->GetTextCtrl()->SetFocus();
        m_list->Reveal();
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
        custom.by = m_customName;
        custom.provider = m_customProvider;
        custom.value = search;
        shown.push_back( custom );
    }
    else if( shown.empty() )
    {
        PICK_ROW none;
        none.kind = PICK_ROW::KIND::NOTE;
        none.label = std::string( m_mode == MODE::CONNECT ? T( "Ningún proveedor se llama así." ) : T( "Ningún modelo se llama así." ).ToUTF8() );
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


void MODEL_PICKER::place( wxWindow* aOwner )
{
    const wxRect over = aOwner->GetScreenRect();
    const int    width = std::max( FromDIP( 320 ), std::min( FromDIP( 680 ), over.width - FromDIP( 48 ) ) );
    const int    height = std::max( FromDIP( 300 ), std::min( FromDIP( 600 ), over.height - FromDIP( 96 ) ) );
    SetSize( over.x + ( over.width - width ) / 2, over.y + ( over.height - height ) / 2, width, height );
}


void MODEL_PICKER::pick( const PICK_ROW& aRow )
{
    if( m_closing )
        return;

    const PICK_ROW picked = aRow;
    auto           onPick = m_onPick;

    if( !picked.toggle )
        Dismiss();

    onPick( picked );
}


void MODEL_PICKER::Dismiss()
{
    if( std::exchange( m_closing, true ) )
        return;

    Hide();
    m_shade->Hide();

    if( OnClosed )
        OnClosed();

    m_shade->Destroy();
}


void MODEL_PICKER::onCharHook( wxKeyEvent& aEvent )
{
    switch( aEvent.GetKeyCode() )
    {
    case WXK_ESCAPE:
        back();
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

    case 'F':
        // Ctrl+F: a los favoritos, o fuera de ellos.
        if( const PICK_ROW* row = m_list->Selected();
            aEvent.ControlDown() && m_mode == MODE::PICK && row && row->kind == PICK_ROW::KIND::MODEL )
        {
            OnStar( PICK_ROW( *row ) );
            return;
        }

        [[fallthrough]];

    default:
        aEvent.Skip();
    }
}


void MODEL_PICKER::onPaint( wxPaintEvent& )
{
    wxAutoBufferedPaintDC dc( this );
    const THEME&          theme = THEME::Get();
    dc.SetPen( wxPen( theme.Line() ) );
    dc.SetBrush( wxBrush( theme.Well() ) );
    dc.DrawRectangle( GetClientRect() );
    dc.DrawLine( 0, m_list->GetPosition().y - 1, GetClientSize().x, m_list->GetPosition().y - 1 );

    if( std::unique_ptr<wxGraphicsContext> gc( wxGraphicsContext::Create( dc ) ); gc )
    {
        const wxRect box = m_search->GetRect();
        const int    s = FromDIP( 17 );
        DrawIcon( gc.get(), ICON::SEARCH, wxRect2DDouble( FromDIP( 18 ), box.y + ( box.height - s ) / 2.0, s, s ), theme.Muted() );
    }
}

} // namespace AI_DOCK
