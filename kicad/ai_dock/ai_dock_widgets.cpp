/*
 * KiCad AI - paneles nativos de IA para KiCad
 * Copyright (C) 2026 Niko Vanetti y colaboradores
 * SPDX-License-Identifier: GPL-3.0-or-later
 */

#include "ai_dock_widgets.h"
#include "ai_dock_logic.h"

#include <algorithm>
#include <utility>
#include <memory>

#include <wx/dcbuffer.h>
#include <wx/dcclient.h>
#include <wx/sizer.h>
#include <wx/stattext.h>
#include <wx/textctrl.h>

#ifdef __WXMSW__
#include <wx/msw/private.h>
#endif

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


void FLAT_BUTTON::SetActive( bool aActive )
{
    if( std::exchange( m_active, aActive ) != aActive )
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


wxFont FLAT_BUTTON::labelFont() const
{
    wxFont font = GetFont();

    if( m_kind == KIND::PRIMARY )
        font.SetWeight( wxFONTWEIGHT_SEMIBOLD );

    return font;
}


wxSize FLAT_BUTTON::DoGetBestClientSize() const
{
    if( m_square > 0 )
        return wxSize( m_square, m_square );

    wxClientDC dc( const_cast<FLAT_BUTTON*>( this ) );
    dc.SetFont( labelFont() );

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

        if( m_active )
        {
            fill = border = theme.Accent();
            fg = theme.OnAccent();
        }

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
        gc->SetPen( wxPen( theme.Muted(), FromDIP( 1 ) ) );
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

    dc.SetFont( labelFont() );
    const wxSize text = label.IsEmpty() ? wxSize( 0, 0 ) : dc.GetTextExtent( label );

    int contentW = text.x;

    if( m_icon != ICON::NONE )
        contentW += iconSide + ( m_label.IsEmpty() ? 0 : gap );

    if( m_trailingIcon != ICON::NONE )
        contentW += iconSide + gap;

    double x = ( size.x - contentW ) / 2.0;
    wxColour iconColour = ( m_iconColour.IsOk() && enabled ) ? m_iconColour : fg;

    // Solo con el ícono, el gris de lo apagado se confunde con el de siempre.
    if( !enabled && m_label.IsEmpty() )
        iconColour = wxColour( iconColour.Red(), iconColour.Green(), iconColour.Blue(), 90 );

    if( m_icon != ICON::NONE )
    {
        DrawIcon( gc.get(), m_icon,
                  wxRect2DDouble( x, ( size.y - iconSide ) / 2.0, iconSide, iconSide ), iconColour );
        x += iconSide + ( m_label.IsEmpty() ? 0 : gap );
    }

    if( !m_label.IsEmpty() )
    {
        gc->SetFont( labelFont(), fg );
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

    const int padX = FromDIP( m_style == STYLE::TABS ? 12 : 10 );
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

        if( rc.width == 0 )     // pestaña quitada
            continue;

        const bool    selected = static_cast<int>( i ) == m_selected;
        const bool    hover = static_cast<int>( i ) == m_hover;

        wxFont font = GetFont();

        if( selected )
            font.SetWeight( wxFONTWEIGHT_SEMIBOLD );

        if( m_style == STYLE::SEGMENTS )
        {
            if( selected )
            {
                wxColour sel = theme.Palette().dark ? theme.Bg3().ChangeLightness( 125 ) : theme.Bg0();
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
            gc->SetPen( wxPen( theme.Line(), 1, wxPENSTYLE_DOT ) );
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
    const int last = static_cast<int>( m_labels.size() ) - 1;
    int       next = m_selected;

    switch( aEvent.GetKeyCode() )
    {
    case WXK_LEFT:  next = std::max( 0, m_selected - 1 ); break;
    case WXK_RIGHT: next = std::min( last, m_selected + 1 ); break;
    case WXK_HOME:  next = 0; break;
    case WXK_END:   next = last; break;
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

#ifdef __WXMSW__
/**
 * La caja de Windows. Sin barra de desplazamiento, wxWidgets también quita el
 * desplazamiento y Windows deja de aceptar letras cuando la caja se llena: aquí se
 * devuelve. El texto de ayuda se dibuja dentro, porque encima otro control no se ve.
 */
class INPUT_EDIT : public wxTextCtrl
{
public:
    INPUT_EDIT( wxWindow* aParent, const wxString& aHint, long aStyle, bool aMultiline ) :
            m_hint( aHint ),
            m_multiline( aMultiline )
    {
        Create( aParent, wxID_ANY, wxEmptyString, wxDefaultPosition, wxDefaultSize, aStyle );
    }

    WXDWORD MSWGetStyle( long aStyle, WXDWORD* aExStyle ) const override
    {
        return wxTextCtrl::MSWGetStyle( aStyle, aExStyle )
               | ( m_multiline ? ES_AUTOVSCROLL : ES_AUTOHSCROLL );
    }

    WXLRESULT MSWWindowProc( WXUINT aMessage, WXWPARAM aWParam, WXLPARAM aLParam ) override
    {
        const WXLRESULT result = wxTextCtrl::MSWWindowProc( aMessage, aWParam, aLParam );

        if( aMessage == WM_PAINT && IsEmpty() )
        {
            ::HideCaret( GetHwndOf( this ) );

            {
                const THEME& theme = THEME::Get();
                wxClientDC   dc( this );
                dc.SetFont( GetFont() );
                dc.SetTextForeground( theme.Dim() );
                dc.SetTextBackground( GetBackgroundColour() );
                dc.SetBackgroundMode( wxBRUSHSTYLE_SOLID );
                dc.DrawText( wxControl::Ellipsize( m_hint, dc, wxELLIPSIZE_END,
                                                   GetClientSize().x - FromDIP( 4 ) ),
                             FromDIP( 2 ), 0 );
            }

            ::ShowCaret( GetHwndOf( this ) );
        }

        return result;
    }

private:
    wxString m_hint;
    bool     m_multiline;
};
#endif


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

#ifdef __WXMSW__
    m_text = new INPUT_EDIT( this, aHint, style, aMultiline );
#else
    m_text = new wxTextCtrl( this, wxID_ANY, wxEmptyString, wxDefaultPosition, wxDefaultSize,
                             style );
#endif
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

#ifndef __WXMSW__
    m_hint = new wxStaticText( this, wxID_ANY, aHint );
    m_hint->SetBackgroundColour( theme.Bg3() );
    m_hint->SetForegroundColour( theme.Dim() );
    m_hint->SetFont( theme.Font() );

    // Clic en el texto de ayuda: el foco va a la caja.
    m_hint->Bind( wxEVT_LEFT_DOWN, [this]( wxMouseEvent& ) { m_text->SetFocus(); } );
#endif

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


void TEXT_BOX::SetFlat( const wxColour& aBackground )
{
    m_flat = true;
    SetBackgroundColour( aBackground );
    m_text->SetBackgroundColour( aBackground );

    if( m_hint )
        m_hint->SetBackgroundColour( aBackground );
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
    const bool show = m_text->IsEmpty();

    if( !m_hint )
    {
        // Windows: lo dibuja la propia caja; aquí solo se borra o vuelve a salir.
        if( show != m_hintShown )
            m_text->Refresh();

        m_hintShown = show;
        return;
    }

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

    dc.SetBackground( wxBrush( m_flat ? GetBackgroundColour() : GetParent()->GetBackgroundColour() ) );
    dc.Clear();

    std::unique_ptr<wxGraphicsContext> gc( m_flat ? nullptr : wxGraphicsContext::Create( dc ) );

    if( !gc )
        return;

    wxSize size = GetClientSize();
    FillRoundRect( gc.get(), wxRect2DDouble( 0, 0, size.x, size.y ), FromDIP( 8 ), theme.Bg3(),
                   m_focused ? theme.Dim() : theme.Line() );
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


// ------------------------------------------------------------- barra de desplazamiento

void SLIM_SCROLL::Attach( wxScrolledCanvas* aView )
{
    m_view = aView;
    m_view->ShowScrollbars( wxSHOW_SB_NEVER, wxSHOW_SB_NEVER );

    // Al desplazar se repinta todo: copiar píxeles arrastraría la barra y la cabecera fija.
    m_view->EnableScrolling( false, false );

    m_view->Bind( wxEVT_MOUSE_CAPTURE_LOST,
                  [this]( wxMouseCaptureLostEvent& )
                  {
                      m_grab = -1;
                      m_view->Refresh();
                  } );
}


int SLIM_SCROLL::position() const
{
    int y = 0;
    m_view->CalcUnscrolledPosition( 0, 0, nullptr, &y );
    return y;
}


SCROLL_THUMB SLIM_SCROLL::thumb() const
{
    const int view = m_view->GetClientSize().y;
    return ScrollThumb( m_top, view - m_top, view, m_view->GetVirtualSize().y, position(),
                        m_view->FromDIP( 24 ) );
}


bool SLIM_SCROLL::OnMouse( wxMouseEvent& aEvent )
{
    const wxSize       size = m_view->GetClientSize();
    const SCROLL_THUMB now = thumb();
    const wxPoint      pos = aEvent.GetPosition();

    if( m_grab >= 0 )
    {
        if( aEvent.Dragging() )
        {
            int unit = 0;
            m_view->GetScrollPixelsPerUnit( nullptr, &unit );

            const int target = ScrollFromThumb( pos.y - m_grab, m_top, size.y - m_top, now.height,
                                                size.y, m_view->GetVirtualSize().y );

            if( unit > 0 )
                m_view->Scroll( 0, ( target + unit / 2 ) / unit );
        }
        else if( aEvent.LeftUp() )
        {
            m_grab = -1;

            if( m_view->HasCapture() )
                m_view->ReleaseMouse();

            m_view->Refresh();
        }

        return true;
    }

    const bool over = !aEvent.Leaving() && now.height > 0 && pos.y >= m_top
                      && pos.x >= size.x - m_view->FromDIP( 9 );

    if( over != m_hover )
    {
        m_hover = over;

        if( over )
            m_view->SetCursor( wxNullCursor );

        m_view->Refresh();
    }

    if( over && aEvent.LeftDown() )
    {
        // Fuera del mando, este salta hasta el ratón.
        const bool inside = pos.y >= now.y && pos.y < now.y + now.height;
        m_grab = inside ? pos.y - now.y : now.height / 2;
        m_view->CaptureMouse();

        if( !inside )
        {
            int unit = 0;
            m_view->GetScrollPixelsPerUnit( nullptr, &unit );

            if( unit > 0 )
                m_view->Scroll( 0, ScrollFromThumb( pos.y - m_grab, m_top, size.y - m_top,
                                                    now.height, size.y,
                                                    m_view->GetVirtualSize().y ) / unit );
        }

        m_view->Refresh();
    }

    return over;
}


void SLIM_SCROLL::Paint( wxGraphicsContext* aGc )
{
    const SCROLL_THUMB now = thumb();

    if( now.height <= 0 )
        return;

    const THEME& theme = THEME::Get();
    const bool   active = m_hover || m_grab >= 0;
    const double width = m_view->FromDIP( active ? 6 : 4 );

    FillRoundRect( aGc,
                   wxRect2DDouble( m_view->GetClientSize().x - width - 1, now.y + 1, width,
                                   now.height - 2 ),
                   width / 2, active ? theme.Muted() : theme.Line() );
}


// -------------------------------------------------------------------- tarjetas

CARD::CARD( wxWindow* aParent, const wxString& aTitle, int aMinWidth, int aPadding ) :
        wxPanel( aParent, wxID_ANY, wxDefaultPosition, wxDefaultSize,
                 wxBORDER_NONE | wxTAB_TRAVERSAL | wxFULL_REPAINT_ON_RESIZE ),
        m_padding( aPadding ),
        m_titled( !aTitle.IsEmpty() )
{
    const THEME& theme = THEME::Get();

    SetBackgroundStyle( wxBG_STYLE_PAINT );
    SetBackgroundColour( theme.Bg0() );
    SetMinSize( wxSize( aMinWidth, -1 ) );

    m_head = new wxBoxSizer( wxHORIZONTAL );
    m_body = new wxBoxSizer( wxVERTICAL );

    wxBoxSizer* vs = new wxBoxSizer( wxVERTICAL );
    vs->Add( m_head, 0, wxEXPAND | wxLEFT | wxRIGHT | wxTOP, m_titled ? FromDIP( 10 ) : 0 );

    if( m_titled )
    {
        wxStaticText* title = MakeSectionLabel( this, aTitle );
        title->SetForegroundColour( theme.Text() );
        m_head->Add( title, 1, wxALIGN_CENTER_VERTICAL );
        vs->AddSpacer( FromDIP( 13 ) ); // en medio va la línea
    }
    else
    {
        // Una fila vacía no guarda su margen, y el contenido taparía el borde de arriba.
        vs->AddSpacer( Padding() );
    }

    vs->Add( m_body, 1, wxEXPAND | wxLEFT | wxRIGHT | wxBOTTOM, Padding() );
    SetSizer( vs );

    Bind( wxEVT_PAINT,
          [this]( wxPaintEvent& )
          {
              const THEME&          colours = THEME::Get();
              wxAutoBufferedPaintDC dc( this );
              dc.SetBackground( wxBrush( GetParent()->GetBackgroundColour() ) );
              dc.Clear();

              std::unique_ptr<wxGraphicsContext> gc( wxGraphicsContext::Create( dc ) );

              if( !gc )
                  return;

              const wxSize size = GetClientSize();
              FillRoundRect( gc.get(), wxRect2DDouble( 0, 0, size.x, size.y ), FromDIP( 8 ),
                             GetBackgroundColour(), colours.Line() );

              if( !m_titled || !m_open )
                  return;

              const double y = m_head->GetPosition().y + m_head->GetSize().y + FromDIP( 6 ) + 0.5;
              gc->SetPen( wxPen( colours.Line(), 1 ) );
              gc->StrokeLine( 1, y, size.x - 1, y );
          } );
}


void CARD::fold( bool aOpen )
{
    m_open = aOpen;
    GetSizer()->Show( m_body, aOpen, true );
    GetSizer()->Layout();
    InvalidateBestSize();
    Refresh();
}


void CARD::MakeFoldable( bool aOpen, std::function<void( bool )> aOnToggle )
{
    wxWindow* arrow = new wxWindow( this, wxID_ANY, wxDefaultPosition, FromDIP( wxSize( 14, 14 ) ) );
    arrow->SetMinSize( FromDIP( wxSize( 14, 14 ) ) );
    arrow->SetBackgroundStyle( wxBG_STYLE_PAINT );
    arrow->Bind( wxEVT_PAINT,
                 [this, arrow]( wxPaintEvent& )
                 {
                     wxAutoBufferedPaintDC dc( arrow );
                     dc.SetBackground( wxBrush( GetBackgroundColour() ) );
                     dc.Clear();

                     std::unique_ptr<wxGraphicsContext> gc( wxGraphicsContext::Create( dc ) );
                     const wxSize                       size = arrow->GetClientSize();

                     if( !gc )
                         return;

                     // Abierta mira hacia abajo; cerrada, a la derecha.
                     gc->Translate( size.x / 2.0, size.y / 2.0 );

                     if( !m_open )
                         gc->Rotate( -M_PI / 2 );

                     DrawIcon( gc.get(), ICON::CHEVRON_DOWN, wxRect2DDouble( -size.x / 2.0, -size.y / 2.0, size.x, size.y ),
                               THEME::Get().Muted() );
                 } );

    m_head->Add( arrow, 0, wxALIGN_CENTER_VERTICAL );

    auto click = [this, arrow, aOnToggle]( wxMouseEvent& aEvent )
    {
        // Pulsar el contenido no pliega: solo la fila del título.
        if( aEvent.GetEventObject() == this && m_open
            && aEvent.GetY() > m_head->GetPosition().y + m_head->GetSize().y + FromDIP( 6 ) )
        {
            aEvent.Skip();
            return;
        }

        fold( !m_open );
        arrow->Refresh();

        if( aOnToggle )
            aOnToggle( m_open );
    };

    Bind( wxEVT_LEFT_UP, click );
    arrow->Bind( wxEVT_LEFT_UP, click );
    arrow->SetCursor( wxCursor( wxCURSOR_HAND ) );

    for( wxSizerItem* item : m_head->GetChildren() )
    {
        if( wxWindow* title = item->GetWindow(); title && title != arrow )
        {
            title->Bind( wxEVT_LEFT_UP, click );
            title->SetCursor( wxCursor( wxCURSOR_HAND ) );
        }
    }

    if( !aOpen )
        fold( false );
}


SIDE_TABS::SIDE_TABS( wxWindow* aParent, const std::vector<wxString>& aLabels, int aOwn,
                      std::function<void( int )> aOnSelect ) :
        wxPanel( aParent, wxID_ANY, wxDefaultPosition, wxDefaultSize,
                 wxBORDER_NONE | wxTAB_TRAVERSAL )
{
    const THEME& theme = THEME::Get();
    SetBackgroundColour( theme.Bg1() );
    SetFont( theme.Font() );

    wxWindow* logo = new wxWindow( this, wxID_ANY, wxDefaultPosition, FromDIP( wxSize( 22, 22 ) ) );
    logo->SetMinSize( FromDIP( wxSize( 22, 22 ) ) );
    logo->SetBackgroundStyle( wxBG_STYLE_PAINT );
    logo->Bind( wxEVT_PAINT,
                [logo]( wxPaintEvent& )
                {
                    wxAutoBufferedPaintDC dc( logo );
                    dc.SetBackground( wxBrush( logo->GetParent()->GetBackgroundColour() ) );
                    dc.Clear();

                    std::unique_ptr<wxGraphicsContext> gc( wxGraphicsContext::Create( dc ) );
                    const wxSize                       size = logo->GetClientSize();

                    if( gc )
                        DrawIcon( gc.get(), ICON::TRACE, wxRect2DDouble( 0, 0, size.x, size.y ),
                                  THEME::Get().Text() );
                } );

    TAB_STRIP* tabs = new TAB_STRIP( this, wxID_ANY, aLabels, TAB_STRIP::STYLE::TABS );
    tabs->SetSelection( aOwn );
    tabs->Bind( wxEVT_CHOICE,
                [tabs, aOwn, aOnSelect]( wxCommandEvent& aEvent )
                {
                    const int chosen = aEvent.GetInt();
                    tabs->SetSelection( aOwn );   // esta fila siempre marca su propio panel

                    if( chosen != aOwn && aOnSelect )
                        aOnSelect( chosen );
                } );

    wxWindow* line = new wxWindow( this, wxID_ANY, wxDefaultPosition, wxSize( -1, 1 ) );
    line->SetMinSize( wxSize( -1, 1 ) );
    line->SetBackgroundColour( theme.Line() );

    wxBoxSizer* row = new wxBoxSizer( wxHORIZONTAL );
    row->Add( logo, 0, wxALIGN_CENTER_VERTICAL | wxLEFT | wxRIGHT, FromDIP( 8 ) );
    row->Add( tabs, 0, wxALIGN_BOTTOM );

    wxBoxSizer* vs = new wxBoxSizer( wxVERTICAL );
    vs->Add( row, 0, wxEXPAND | wxTOP, FromDIP( 3 ) );
    vs->Add( line, 0, wxEXPAND );
    SetSizer( vs );
}


int ColumnTextWidth( const wxWindow* aColumn )
{
    int width = aColumn->GetClientSize().x - aColumn->FromDIP( 4 );

    if( const CARD* card = dynamic_cast<const CARD*>( aColumn ) )
        width -= 2 * card->Padding();

    return std::max( aColumn->FromDIP( 120 ), width );
}


void COLUMN_FLOW::Init( wxWindow* aPage, const std::vector<COLUMN>& aColumns )
{
    m_page = aPage;
    m_columns = aColumns;

    const int   gap = aPage->FromDIP( CARD_GAP );
    wxBoxSizer* vs = new wxBoxSizer( wxVERTICAL );

    m_rows[0] = new wxBoxSizer( wxHORIZONTAL );
    m_rows[1] = new wxBoxSizer( wxHORIZONTAL );
    vs->Add( m_rows[0], 1, wxEXPAND | wxALL, gap );
    vs->Add( m_rows[1], 1, wxEXPAND | wxLEFT | wxRIGHT | wxBOTTOM, gap );

    for( size_t i = 0; i < m_columns.size(); ++i )
        m_rows[0]->Add( m_columns[i].window, m_columns[i].weight, wxEXPAND | wxLEFT, i ? gap : 0 );

    aPage->SetSizer( vs );
}


void COLUMN_FLOW::Fit()
{
    if( !m_page || m_columns.size() < 2 )
        return;

    const int gap = m_page->FromDIP( CARD_GAP );
    const int width = m_page->GetClientSize().x;
    int       required = gap;
    int       wideRequired = gap;

    for( const COLUMN& column : m_columns )
    {
        const int minimum = column.window->GetMinSize().x;
        required += minimum + gap;
        wideRequired += ( column.stack ? 2 * minimum + gap : minimum ) + gap;
    }

    const bool below = width < required;
    const bool wide = width >= wideRequired;

    if( below != m_below )
    {
        m_below = below;
        m_rows[below ? 0 : 1]->Detach( m_columns.back().window );
        m_rows[below ? 1 : 0]->Add( m_columns.back().window, m_columns.back().weight,
                                    wxEXPAND | wxLEFT, below ? 0 : gap );
    }

    if( const bool tall = m_columns.size() > 2 && width < required - m_columns.back().window->GetMinSize().x - gap; tall != m_tall )
    {
        m_tall = tall;
        m_rows[0]->SetOrientation( tall ? wxVERTICAL : wxHORIZONTAL );

        for( size_t i = 1; i + 1 < m_columns.size(); ++i )
            m_rows[0]->GetItem( m_columns[i].window )->SetFlag( wxEXPAND | ( tall ? wxTOP : wxLEFT ) );
    }

    if( wide != m_wide )
    {
        m_wide = wide;

        for( const COLUMN& column : m_columns )
        {
            if( column.stack )
                column.stack->SetOrientation( wide ? wxHORIZONTAL : wxVERTICAL );

            if( wxSizerItem* item = m_page->GetSizer()->GetItem( column.window, true ) )
                item->SetProportion( wide && column.wideWeight ? column.wideWeight
                                                               : column.weight );
        }
    }

    for( const COLUMN& column : m_columns )
        column.window->Layout();
}

} // namespace AI_DOCK
