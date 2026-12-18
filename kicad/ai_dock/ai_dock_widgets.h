/*
 * KiCad AI - paneles nativos de IA para KiCad
 * Copyright (C) 2026 Niko Vanetti y colaboradores
 * SPDX-License-Identifier: GPL-3.0-or-later
 */

/**
 * @file ai_dock_widgets.h
 * Controles dibujados a mano con los colores del tema. Sustituyen a los
 * botones y pestañas nativos, que en Windows salen blancos sobre el fondo
 * oscuro de KiCad.
 */

#ifndef AI_DOCK_WIDGETS_H
#define AI_DOCK_WIDGETS_H

#include "ai_dock_theme.h"

#include <vector>

#include <wx/control.h>
#include <wx/panel.h>

class wxStaticText;
class wxTextCtrl;

namespace AI_DOCK
{

/**
 * Botón plano. Envía wxEVT_BUTTON como un wxButton normal y se puede usar
 * con el teclado (Espacio o Intro cuando tiene el foco).
 */
class FLAT_BUTTON : public wxControl
{
public:
    enum class KIND
    {
        PRIMARY,   ///< relleno con el color de acento
        SECONDARY, ///< relleno suave con borde
        GHOST,     ///< sin relleno hasta pasar el ratón
        CHIP       ///< etiqueta redondeada pequeña (modelo de IA, filtros)
    };

    FLAT_BUTTON( wxWindow* aParent, wxWindowID aId, const wxString& aLabel, KIND aKind,
                 ICON aIcon = ICON::NONE, ICON aTrailingIcon = ICON::NONE );

    void SetLabel( const wxString& aLabel ) override;

    /// Color del ícono; por defecto el del texto.
    void SetIconColour( const wxColour& aColour );

    /// Lado del botón cuadrado cuando solo lleva ícono.
    void SetSquare( int aSide );

    bool Enable( bool aEnable = true ) override;

protected:
    wxSize DoGetBestClientSize() const override;

private:
    void onPaint( wxPaintEvent& aEvent );
    void onMouse( wxMouseEvent& aEvent );
    void onKey( wxKeyEvent& aEvent );
    void onFocus( wxFocusEvent& aEvent );
    void fire();

    wxString m_label;
    KIND     m_kind;
    ICON     m_icon;
    ICON     m_trailingIcon;
    wxColour m_iconColour;
    int      m_square = 0;
    bool     m_hover = false;
    bool     m_pressed = false;
};


/**
 * Fila de pestañas (estilo PESTAÑAS) o control segmentado (estilo SEGMENTOS).
 * Envía wxEVT_CHOICE con el índice elegido en GetSelection().
 */
class TAB_STRIP : public wxControl
{
public:
    enum class STYLE
    {
        TABS,
        SEGMENTS
    };

    TAB_STRIP( wxWindow* aParent, wxWindowID aId, const std::vector<wxString>& aLabels,
               STYLE aStyle );

    int  GetSelection() const { return m_selected; }
    void SetSelection( int aIndex );

protected:
    wxSize DoGetBestClientSize() const override;

private:
    void onPaint( wxPaintEvent& aEvent );
    void onMouse( wxMouseEvent& aEvent );
    void onKey( wxKeyEvent& aEvent );

    int  hitTest( const wxPoint& aPos ) const;
    std::vector<wxRect> itemRects() const;

    std::vector<wxString> m_labels;
    STYLE                 m_style;
    int                   m_selected = 0;
    int                   m_hover = -1;
};


/**
 * Caja de texto con borde redondeado y texto de ayuda cuando está vacía.
 * Dentro lleva un wxTextCtrl sin borde con los colores del tema.
 */
class TEXT_BOX : public wxPanel
{
public:
    TEXT_BOX( wxWindow* aParent, const wxString& aHint, bool aMultiline );

    wxTextCtrl* GetTextCtrl() const { return m_text; }

    /// Sizer de la fila de abajo, para poner botones dentro de la caja.
    wxSizer* GetFooterSizer() const { return m_footer; }

    wxString GetValue() const;
    void     Clear();

private:
    void onPaint( wxPaintEvent& aEvent );
    void updateHint();

    wxTextCtrl*   m_text;
    wxStaticText* m_hint;
    wxSizer*      m_footer;
    bool          m_focused = false;
};


/// Texto de sección en versalitas pequeñas, como "SONDAS" o "LECTURAS".
wxStaticText* MakeSectionLabel( wxWindow* aParent, const wxString& aText );

/// Texto con un color del tema.
wxStaticText* MakeLabel( wxWindow* aParent, const wxString& aText, const wxColour& aColour,
                         const wxFont& aFont );

} // namespace AI_DOCK

#endif // AI_DOCK_WIDGETS_H
