/*
 * KiCad AI - paneles nativos de IA para KiCad
 * Copyright (C) 2026 Niko Vanetti y colaboradores
 * SPDX-License-Identifier: GPL-3.0-or-later
 */

#include "ai_dock_widgets.h"
#include "ai_dock_logic.h"

#include <algorithm>
#include <memory>

#include <wx/dcbuffer.h>
#include <wx/sizer.h>
#include <wx/stattext.h>
#include <wx/textctrl.h>

namespace AI_DOCK
{

// ------------------------------------------------------------------ FLAT_BUTTON

FLAT_BUTTON::FLAT_BUTTON( wxWindow* aParent, wxWindowID aId, const wxString& aLabel, KIND aKind,
                          ICON aIcon, ICON aTrailingIcon ) :
        wxControl( aParent, aId, wxDefaultPosition, wxDefaultSize,
                   wxBORDER_NONE | wxWANTS_CHARS | wxFULL_REPAINT_ON_RESIZE ),
        m_label( aLabel ),
        m_kind( aKind ),
        m_icon( aIcon ),
        m_trailingIcon( aTrailingIcon )
{
    SetBackgroundStyle( wxBG_STYLE_PAINT );
    SetFont( aKind == KIND::CHIP ? THEME::Get().SmallFont() : THEME::Get().Font() );
    SetCursor( wxCursor( wxCURSOR_HAND ) );

    Bind( wxEVT_PAINT, &FLAT_BUTTON::onPaint, this );
    Bind( wxEVT_ENTER_WINDOW, &FLAT_BUTTON::onMouse, this );
    Bind( wxEVT_LEAVE_WINDOW, &FLAT_BUTTON::onMouse, this );
    Bind( wxEVT_LEFT_DOWN, &FLAT_BUTTON::onMouse, this );
    Bind( wxEVT_LEFT_UP, &FLAT_BUTTON::onMouse, this );
    Bind( wxEVT_LEFT_DCLICK, &FLAT_BUTTON::onMouse, this );
    Bind( wxEVT_KEY_DOWN, &FLAT_BUTTON::onKey, this );
    Bind( wxEVT_SET_FOCUS, &FLAT_BUTTON::onFocus, this );
    Bind( wxEVT_KILL_FOCUS, &FLAT_BUTTON::onFocus, this );

    InvalidateBestSize();
    SetInitialSize();
}


void FLAT_BUTTON::SetLabel( const wxString& aLabel )
{
    m_label = aLabel;
    wxControl::SetLabel( aLabel );
    InvalidateBestSize();
    Refresh();
}


void FLAT_BUTTON::SetIcon( ICON aIcon )
{
    m_icon = aIcon;
    Refresh();
}


void FLAT_BUTTON::SetIconColour( const wxColour& aColour )
{
    m_iconColour = aColour;
    Refresh();
}


void FLAT_BUTTON::SetSquare( int aSide )
{
    m_square = aSide;
    InvalidateBestSize();
    SetInitialSize();
}


bool FLAT_BUTTON::Enable( bool aEnable )
{
    bool changed = wxControl::Enable( aEnable );
    SetCursor( aEnable ? wxCursor( wxCURSOR_HAND ) : wxNullCursor );
    Refresh();
    return changed;
}


wxSize FLAT_BUTTON::DoGetBestClientSize() const
{
    if( m_square > 0 )
        return wxSize( m_square, m_square );

    wxClientDC dc( const_cast<FLAT_BUTTON*>( this ) );
    dc.SetFont( GetFont() );

    wxSize text = m_label.IsEmpty() ? wxSize( 0, dc.GetCharHeight() ) : dc.GetTextExtent( m_label );
    int    iconSide = FromDIP( m_kind == KIND::CHIP ? 12 : 14 );
    int    padX = FromDIP( m_kind == KIND::CHIP ? 9 : 12 );
    int    padY = FromDIP( m_kind == KIND::CHIP ? 3 : 6 );
    int    gap = FromDIP( 6 );

    int w = text.x + 2 * padX;

    if( m_icon != ICON::NONE )
        w += iconSide + ( m_label.IsEmpty() ? 0 : gap );

    if( m_trailingIcon != ICON::NONE )
        w += iconSide + gap;

    if( m_label.IsEmpty() && m_icon != ICON::NONE )
        w = iconSide + 2 * padY + FromDIP( 4 );

    return wxSize( w, std::max( text.y, iconSide ) + 2 * padY );
}


void FLAT_BUTTON::onPaint( wxPaintEvent& )
{
    wxAutoBufferedPaintDC dc( this );
    const THEME&          theme = THEME::Get();

    // Fondo del padre para que las esquinas redondeadas no se vean cuadradas.
    dc.SetBackground( wxBrush( GetParent()->GetBackgroundColour() ) );
    dc.Clear();

    std::unique_ptr<wxGraphicsContext> gc( wxGraphicsContext::Create( dc ) );

    if( !gc )
        return;

    gc->SetAntialiasMode( wxANTIALIAS_DEFAULT );

    const wxSize size = GetClientSize();
    const bool   enabled = IsEnabled();
    const double radius = FromDIP( m_kind == KIND::CHIP ? size.y / 2.0 : 5.0 );

    wxColour fill = wxNullColour;
    wxColour border = wxNullColour;
    wxColour fg = theme.Text();

    switch( m_kind )
    {
    case KIND::PRIMARY:
        fill = theme.Accent();
        fg = theme.OnAccent();

        if( m_pressed )
            fill = fill.ChangeLightness( 85 );
        else if( m_hover )
            fill = fill.ChangeLightness( 112 );

        break;

    case KIND::SECONDARY:
        fill = m_pressed ? theme.Bg1() : ( m_hover ? theme.Bg3().ChangeLightness( 110 )
                                                    : theme.Bg3() );
        border = theme.Line();
        break;

    case KIND::GHOST:
        if( m_pressed )
            fill = theme.Bg1();
        else if( m_hover )
            fill = theme.Bg3();

        break;

    case KIND::CHIP:
        fill = m_hover ? theme.Bg3().ChangeLightness( 110 ) : theme.Bg3();
        border = theme.Line();
        break;
    }

    if( !enabled )
    {
        fg = theme.Dim();

        if( m_kind == KIND::PRIMARY )
        {
            fill = theme.Bg3();
            fg = theme.Muted();
        }
    }

    if( fill.IsOk() || border.IsOk() )
        FillRoundRect( gc.get(), wxRect2DDouble( 0, 0, size.x, size.y ), radius, fill, border );

    // Anillo de foco para el teclado.
    if( HasFocus() )
    {
        gc->SetPen( wxPen( theme.Accent(), FromDIP( 2 ) ) );
        gc->SetBrush( *wxTRANSPARENT_BRUSH );
        gc->DrawRoundedRectangle( 1, 1, size.x - 2, size.y - 2, radius );
    }

    const int    iconSide = FromDIP( m_kind == KIND::CHIP ? 12 : 14 );
    const int    gap = FromDIP( 6 );

    // Si no cabe (panel estrecho), el texto termina en «…» en vez de salirse.
    wxString label = m_label;

    if( !label.IsEmpty() && size.x < DoGetBestClientSize().x )
    {
        int room = size.x - 2 * FromDIP( m_kind == KIND::CHIP ? 9 : 12 );
        room -= m_icon != ICON::NONE ? iconSide + gap : 0;
        room -= m_trailingIcon != ICON::NONE ? iconSide + gap : 0;
        label = wxControl::Ellipsize( label, dc, wxELLIPSIZE_END, std::max( room, 1 ) );
    }

    const wxSize text = label.IsEmpty() ? wxSize( 0, 0 ) : dc.GetTextExtent( label );

    int contentW = text.x;

    if( m_icon != ICON::NONE )
        contentW += iconSide + ( m_label.IsEmpty() ? 0 : gap );

    if( m_trailingIcon != ICON::NONE )
        contentW += iconSide + gap;

    double x = ( size.x - contentW ) / 2.0;
    wxColour iconColour = ( m_iconColour.IsOk() && enabled ) ? m_iconColour : fg;

    if( m_icon != ICON::NONE )
    {
        DrawIcon( gc.get(), m_icon,
                  wxRect2DDouble( x, ( size.y - iconSide ) / 2.0, iconSide, iconSide ), iconColour );
        x += iconSide + ( m_label.IsEmpty() ? 0 : gap );
    }

    if( !m_label.IsEmpty() )
    {
        wxFont font = GetFont();

        if( m_kind == KIND::PRIMARY )
            font.SetWeight( wxFONTWEIGHT_SEMIBOLD );

        gc->SetFont( font, fg );
        gc->DrawText( label, x, ( size.y - text.y ) / 2.0 );
        x += text.x + gap;
    }

    if( m_trailingIcon != ICON::NONE )
    {
        DrawIcon( gc.get(), m_trailingIcon,
                  wxRect2DDouble( x, ( size.y - iconSide ) / 2.0, iconSide, iconSide ),
                  theme.Muted() );
    }
}


void FLAT_BUTTON::onMouse( wxMouseEvent& aEvent )
{
    wxEventType type = aEvent.GetEventType();

    if( type == wxEVT_ENTER_WINDOW )
    {
        m_hover = true;
    }
    else if( type == wxEVT_LEAVE_WINDOW )
    {
        m_hover = false;
        m_pressed = false;
    }
    else if( type == wxEVT_LEFT_DOWN || type == wxEVT_LEFT_DCLICK )
    {
        m_pressed = true;

        if( !HasCapture() )
            CaptureMouse();
    }
    else if( type == wxEVT_LEFT_UP )
    {
        bool wasPressed = m_pressed;
        m_pressed = false;

        if( HasCapture() )
            ReleaseMouse();

        if( wasPressed && GetClientRect().Contains( aEvent.GetPosition() ) )
            fire();
    }

    Refresh();
}


void FLAT_BUTTON::onKey( wxKeyEvent& aEvent )
{
    int key = aEvent.GetKeyCode();

    if( key == WXK_SPACE || key == WXK_RETURN || key == WXK_NUMPAD_ENTER )
    {
        fire();
        return;
    }

    if( key == WXK_TAB )
    {
        Navigate( aEvent.ShiftDown() ? wxNavigationKeyEvent::IsBackward
                                     : wxNavigationKeyEvent::IsForward );
        return;
    }

    aEvent.Skip();
}


void FLAT_BUTTON::onFocus( wxFocusEvent& aEvent )
{
    Refresh();
    aEvent.Skip();
}


void FLAT_BUTTON::fire()
{
    if( !IsEnabled() )
        return;

    wxCommandEvent evt( wxEVT_BUTTON, GetId() );
    evt.SetEventObject( this );
    ProcessWindowEvent( evt );
}


// -------------------------------------------------------------------- TAB_STRIP

TAB_STRIP::TAB_STRIP( wxWindow* aParent, wxWindowID aId, const std::vector<wxString>& aLabels,
                      STYLE aStyle ) :
        wxControl( aParent, aId, wxDefaultPosition, wxDefaultSize,
                   wxBORDER_NONE | wxWANTS_CHARS | wxFULL_REPAINT_ON_RESIZE ),
        m_labels( aLabels ),
        m_style( aStyle )
{
    SetBackgroundStyle( wxBG_STYLE_PAINT );
    SetFont( THEME::Get().Font() );

    Bind( wxEVT_PAINT, &TAB_STRIP::onPaint, this );
    Bind( wxEVT_MOTION, &TAB_STRIP::onMouse, this );
    Bind( wxEVT_LEAVE_WINDOW, &TAB_STRIP::onMouse, this );
    Bind( wxEVT_LEFT_DOWN, &TAB_STRIP::onMouse, this );
    Bind( wxEVT_KEY_DOWN, &TAB_STRIP::onKey, this );
    Bind( wxEVT_SET_FOCUS, [this]( wxFocusEvent& e ) { Refresh(); e.Skip(); } );
    Bind( wxEVT_KILL_FOCUS, [this]( wxFocusEvent& e ) { Refresh(); e.Skip(); } );

    SetInitialSize();
}


void TAB_STRIP::SetSelection( int aIndex )
{
    if( aIndex < 0 || aIndex >= static_cast<int>( m_labels.size() ) )
        return;

    m_selected = aIndex;
    Refresh();
}


std::vector<wxRect> TAB_STRIP::itemRects() const
{
    std::vector<wxRect> rects;
    wxClientDC          dc( const_cast<TAB_STRIP*>( this ) );
    dc.SetFont( GetFont() );

    const int padX = FromDIP( m_style == STYLE::TABS ? 12 : 10 );
    const int h = GetClientSize().y;
    int       x = m_style == STYLE::SEGMENTS ? FromDIP( 2 ) : 0;

    for( const wxString& label : m_labels )
    {
        int w = dc.GetTextExtent( label ).x + 2 * padX;
        rects.emplace_back( x, 0, w, h );
        x += w + ( m_style == STYLE::TABS ? FromDIP( 2 ) : 0 );
    }

    return rects;
}


wxSize TAB_STRIP::DoGetBestClientSize() const
{
    wxClientDC dc( const_cast<TAB_STRIP*>( this ) );
    dc.SetFont( GetFont() );

    const int padX = FromDIP( 12 );
    int       w = m_style == STYLE::SEGMENTS ? FromDIP( 4 ) : 0;

    for( const wxString& label : m_labels )
        w += dc.GetTextExtent( label ).x + 2 * padX + ( m_style == STYLE::TABS ? FromDIP( 2 ) : 0 );

    int h = dc.GetCharHeight() + FromDIP( m_style == STYLE::TABS ? 16 : 10 );
    return wxSize( w, h );
}


int TAB_STRIP::hitTest( const wxPoint& aPos ) const
{
    std::vector<wxRect> rects = itemRects();

    for( size_t i = 0; i < rects.size(); ++i )
    {
        if( rects[i].Contains( aPos ) )
            return static_cast<int>( i );
    }

    return -1;
}


void TAB_STRIP::onPaint( wxPaintEvent& )
{
    wxAutoBufferedPaintDC dc( this );
    const THEME&          theme = THEME::Get();

    dc.SetBackground( wxBrush( GetParent()->GetBackgroundColour() ) );
    dc.Clear();

    std::unique_ptr<wxGraphicsContext> gc( wxGraphicsContext::Create( dc ) );

    if( !gc )
        return;

    const wxSize        size = GetClientSize();
    std::vector<wxRect> rects = itemRects();

    if( m_style == STYLE::SEGMENTS )
    {
        FillRoundRect( gc.get(), wxRect2DDouble( 0, 0, size.x, size.y ), FromDIP( 5 ), theme.Bg3(),
                       theme.Line() );
    }

    for( size_t i = 0; i < rects.size(); ++i )
    {
        const wxRect& rc = rects[i];
        const bool    selected = static_cast<int>( i ) == m_selected;
        const bool    hover = static_cast<int>( i ) == m_hover;

        wxFont font = GetFont();

        if( selected )
            font.SetWeight( wxFONTWEIGHT_SEMIBOLD );

        if( m_style == STYLE::SEGMENTS )
        {
            if( selected )
            {
                wxColour sel = theme.Palette().dark ? theme.Accent().ChangeLightness( 60 )
                                                    : theme.Accent().ChangeLightness( 170 );
                FillRoundRect( gc.get(),
                               wxRect2DDouble( rc.x, FromDIP( 2 ), rc.width,
                                               size.y - FromDIP( 4 ) ),
                               FromDIP( 4 ), sel );
            }
            else if( hover )
            {
                FillRoundRect( gc.get(),
                               wxRect2DDouble( rc.x, FromDIP( 2 ), rc.width,
                                               size.y - FromDIP( 4 ) ),
                               FromDIP( 4 ), theme.Bg3().ChangeLightness( 115 ) );
            }
        }
        else if( selected )
        {
            gc->SetBrush( wxBrush( theme.Accent() ) );
            gc->SetPen( *wxTRANSPARENT_PEN );
            gc->DrawRectangle( rc.x + FromDIP( 4 ), size.y - FromDIP( 3 ),
                               rc.width - FromDIP( 8 ), FromDIP( 3 ) );
        }
        else if( hover )
        {
            gc->SetBrush( wxBrush( theme.Line() ) );
            gc->SetPen( *wxTRANSPARENT_PEN );
            gc->DrawRectangle( rc.x + FromDIP( 4 ), size.y - FromDIP( 2 ),
                               rc.width - FromDIP( 8 ), FromDIP( 2 ) );
        }

        gc->SetFont( font, ( selected || hover ) ? theme.Text() : theme.Muted() );

        double tw = 0, th = 0;
        gc->GetTextExtent( m_labels[i], &tw, &th );
        gc->DrawText( m_labels[i], rc.x + ( rc.width - tw ) / 2.0, ( size.y - th ) / 2.0 );

        if( selected && HasFocus() )
        {
            gc->SetPen( wxPen( theme.Accent(), 1, wxPENSTYLE_DOT ) );
            gc->SetBrush( *wxTRANSPARENT_BRUSH );
            gc->DrawRectangle( rc.x + 2, 2, rc.width - 4, size.y - 4 );
        }
    }
}


void TAB_STRIP::onMouse( wxMouseEvent& aEvent )
{
    int hit = aEvent.Leaving() ? -1 : hitTest( aEvent.GetPosition() );

    if( aEvent.LeftDown() && hit >= 0 )
    {
        SetFocus();

        if( hit != m_selected )
        {
            m_selected = hit;

            wxCommandEvent evt( wxEVT_CHOICE, GetId() );
            evt.SetEventObject( this );
            evt.SetInt( hit );
            ProcessWindowEvent( evt );
        }
    }

    if( hit != m_hover || aEvent.LeftDown() )
    {
        m_hover = hit;
        SetCursor( hit >= 0 ? wxCursor( wxCURSOR_HAND ) : wxNullCursor );
        Refresh();
    }
}


void TAB_STRIP::onKey( wxKeyEvent& aEvent )
{
    int next = m_selected;

    switch( aEvent.GetKeyCode() )
    {
    case WXK_LEFT:  next = std::max( 0, m_selected - 1 ); break;
    case WXK_RIGHT: next = std::min( static_cast<int>( m_labels.size() ) - 1, m_selected + 1 ); break;
    case WXK_HOME:  next = 0; break;
    case WXK_END:   next = static_cast<int>( m_labels.size() ) - 1; break;
    case WXK_TAB:
        Navigate( aEvent.ShiftDown() ? wxNavigationKeyEvent::IsBackward
                                     : wxNavigationKeyEvent::IsForward );
        return;
    default:
        aEvent.Skip();
        return;
    }

    if( next != m_selected )
    {
        m_selected = next;
        Refresh();

        wxCommandEvent evt( wxEVT_CHOICE, GetId() );
        evt.SetEventObject( this );
        evt.SetInt( next );
        ProcessWindowEvent( evt );
    }
}


// --------------------------------------------------------------------- TEXT_BOX

TEXT_BOX::TEXT_BOX( wxWindow* aParent, const wxString& aHint, bool aMultiline ) :
        wxPanel( aParent, wxID_ANY, wxDefaultPosition, wxDefaultSize,
                 wxBORDER_NONE | wxTAB_TRAVERSAL | wxFULL_REPAINT_ON_RESIZE )
{
    const THEME& theme = THEME::Get();

    SetBackgroundStyle( wxBG_STYLE_PAINT );

    // Los botones de la fila de abajo limpian sus esquinas con este color.
    SetBackgroundColour( theme.Bg3() );

    // También la caja de una línea es multilínea por dentro: la entrada de una
    // línea de GTK dibuja su propio marco aunque no lleve borde.
    long style = wxBORDER_NONE | wxTE_MULTILINE | wxTE_NO_VSCROLL | wxTE_PROCESS_ENTER;

    m_text = new wxTextCtrl( this, wxID_ANY, wxEmptyString, wxDefaultPosition, wxDefaultSize,
                             style );
    m_text->SetBackgroundColour( theme.Bg3() );
    m_text->SetForegroundColour( theme.Text() );
    m_text->SetFont( theme.Font() );

    if( aMultiline )
    {
        m_multiline = true;
        m_text->SetMinSize( wxSize( -1, 2 * m_text->GetCharHeight() + FromDIP( 4 ) ) );
    }
    else
    {
        m_text->SetMinSize( wxSize( -1, m_text->GetCharHeight() + FromDIP( 6 ) ) );

        // Intro no parte la línea: avisa como una caja de una línea (wxEVT_TEXT_ENTER).
        m_text->Bind( wxEVT_KEY_DOWN,
                      [this]( wxKeyEvent& aEvent )
                      {
                          if( aEvent.GetKeyCode() == WXK_RETURN
                              || aEvent.GetKeyCode() == WXK_NUMPAD_ENTER )
                          {
                              wxCommandEvent enter( wxEVT_TEXT_ENTER, m_text->GetId() );
                              enter.SetEventObject( m_text );
                              enter.SetString( m_text->GetValue() );
                              m_text->ProcessWindowEvent( enter );
                              return;
                          }

                          aEvent.Skip();
                      } );
    }

    m_hint = new wxStaticText( this, wxID_ANY, aHint );
    m_hint->SetBackgroundColour( theme.Bg3() );
    m_hint->SetForegroundColour( theme.Dim() );
    m_hint->SetFont( theme.Font() );

    // Clic en el texto de ayuda: el foco va a la caja.
    m_hint->Bind( wxEVT_LEFT_DOWN, [this]( wxMouseEvent& ) { m_text->SetFocus(); } );

    m_footer = new wxBoxSizer( wxHORIZONTAL );

    wxBoxSizer* top = new wxBoxSizer( wxVERTICAL );
    top->Add( m_text, 1, wxEXPAND | wxLEFT | wxRIGHT | wxTOP, FromDIP( aMultiline ? 10 : 7 ) );
    top->Add( m_footer, 0, wxEXPAND | wxLEFT | wxRIGHT | wxBOTTOM, FromDIP( 6 ) );
    SetSizer( top );

    m_text->Bind( wxEVT_TEXT, [this]( wxCommandEvent& e ) { updateHint(); updateHeight(); e.Skip(); } );
    m_text->Bind( wxEVT_SET_FOCUS,
                  [this]( wxFocusEvent& e )
                  {
                      m_focused = true;
                      Refresh();
                      e.Skip();
                  } );
    m_text->Bind( wxEVT_KILL_FOCUS,
                  [this]( wxFocusEvent& e )
                  {
                      m_focused = false;
                      Refresh();
                      e.Skip();
                  } );

    // El texto de ayuda va encima de la caja, en la primera línea.
    Bind( wxEVT_SIZE,
          [this]( wxSizeEvent& e )
          {
              e.Skip();
              CallAfter( [this]() { updateHint(); updateHeight(); } );
          } );

    Bind( wxEVT_PAINT, &TEXT_BOX::onPaint, this );
}


wxString TEXT_BOX::GetValue() const
{
    return m_text->GetValue();
}


void TEXT_BOX::Clear()
{
    m_text->Clear();
    updateHint();
    updateHeight();
}


void TEXT_BOX::SetValue( const wxString& aText )
{
    m_text->ChangeValue( aText );
    m_text->SetInsertionPointEnd();
    updateHint();
    updateHeight();
}


void TEXT_BOX::updateHeight()
{
    if( !m_multiline || !GetParent() )
        return;

    // Crece con el texto, siempre líneas enteras, de 2 a 8; después se desplaza.
    wxClientDC dc( m_text );
    dc.SetFont( m_text->GetFont() );

#ifdef __WXMSW__
    int lines = m_text->GetNumberOfLines(); // aquí cuenta también las partidas por el ancho
#else
    int lines = static_cast<int>(
            WrapText( std::string( m_text->GetValue().ToUTF8() ),
                      std::max( 1, m_text->GetClientSize().x - FromDIP( 8 ) ),
                      [&dc]( const std::string& aLine )
                      { return dc.GetTextExtent( wxString::FromUTF8( aLine ) ).x; } )
                    .size() );
#endif

    const int height = std::clamp( lines, 2, 8 ) * dc.GetCharHeight() + FromDIP( 4 );

    if( m_text->GetMinSize().y == height )
        return;

    m_text->SetMinSize( wxSize( -1, height ) );
    InvalidateBestSize();
    GetParent()->Layout();
    m_text->ShowPosition( lines <= 8 ? 0 : m_text->GetInsertionPoint() );
}


void TEXT_BOX::updateHint()
{
    bool show = m_text->GetValue().IsEmpty();

    if( show )
    {
        wxPoint pos = m_text->GetPosition();
        int     w = std::max( 10, m_text->GetSize().x - FromDIP( 4 ) );
        m_hint->SetSize( pos.x + FromDIP( 2 ), pos.y + FromDIP( 1 ), w, -1 );
        m_hint->Raise();
    }

    m_hint->Show( show );
}


void TEXT_BOX::onPaint( wxPaintEvent& )
{
    wxAutoBufferedPaintDC dc( this );
    const THEME&          theme = THEME::Get();

    dc.SetBackground( wxBrush( GetParent()->GetBackgroundColour() ) );
    dc.Clear();

    std::unique_ptr<wxGraphicsContext> gc( wxGraphicsContext::Create( dc ) );

    if( !gc )
        return;

    wxSize size = GetClientSize();
    FillRoundRect( gc.get(), wxRect2DDouble( 0, 0, size.x, size.y ), FromDIP( 8 ), theme.Bg3(),
                   m_focused ? theme.Accent() : theme.Line() );
}


// ------------------------------------------------------------------- etiquetas

wxStaticText* MakeSectionLabel( wxWindow* aParent, const wxString& aText )
{
    const THEME& theme = THEME::Get();
    wxFont       font = theme.SmallFont();
    font.SetWeight( wxFONTWEIGHT_SEMIBOLD );
    wxStaticText* label = MakeLabel( aParent, aText.Upper(), theme.Muted(), font );

    // Un poco de aire: si al control le falta un píxel, Windows baja la última palabra
    // a una segunda línea que no se ve («ENCAJE CON LA»).
    const wxSize best = label->GetBestSize();
    label->SetMinSize( wxSize( best.x + aParent->FromDIP( 6 ), best.y ) );
    return label;
}


void SetWrappedLabel( wxStaticText* aLabel, const wxString& aText, int aWidth )
{
    auto measure = [aLabel]( const std::string& aLine )
    {
        return aLabel->GetTextExtent( wxString::FromUTF8( aLine ) ).x;
    };

    wxString wrapped;

    for( const std::string& line : WrapText( std::string( aText.ToUTF8() ), aWidth, measure ) )
    {
        if( !wrapped.IsEmpty() )
            wrapped << wxS( "\n" );

        wrapped << wxString::FromUTF8( line );
    }

    aLabel->SetLabelText( wrapped );
}


void FitPageHeight( wxScrolledWindow* aPage )
{
    if( !aPage->GetSizer() )
        return;

    // Solo cuenta el alto: a lo ancho las columnas se ajustan solas.
    aPage->SetVirtualSize( 1, aPage->GetSizer()->CalcMin().y );
    aPage->Layout();
}


wxStaticText* MakeLabel( wxWindow* aParent, const wxString& aText, const wxColour& aColour,
                         const wxFont& aFont )
{
    wxStaticText* label = new wxStaticText( aParent, wxID_ANY, aText );
    label->SetForegroundColour( aColour );
    label->SetBackgroundColour( aParent->GetBackgroundColour() );
    label->SetFont( aFont );
    return label;
}

} // namespace AI_DOCK
