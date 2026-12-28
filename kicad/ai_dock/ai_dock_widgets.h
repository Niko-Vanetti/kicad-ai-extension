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

#include <functional>
#include <set>
#include <vector>

#include <wx/control.h>
#include <wx/windowid.h>
#include <wx/panel.h>
#include <wx/scrolwin.h>

class wxBoxSizer;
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

    void SetIcon( ICON aIcon );

    /// Color del ícono; por defecto el del texto.
    void SetIconColour( const wxColour& aColour );

    /// Lado del botón cuadrado cuando solo lleva ícono.
    void SetSquare( int aSide );

    bool Enable( bool aEnable = true ) override;

protected:
    wxSize DoGetBestClientSize() const override;

private:
    wxFont labelFont() const;   ///< la misma para medir y para dibujar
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

    /// Quita o devuelve una pestaña; las demás conservan su número.
    void ShowItem( int aIndex, bool aShow );
    bool IsItemShown( int aIndex ) const { return !m_hidden.count( aIndex ); }

protected:
    wxSize DoGetBestClientSize() const override;

private:
    void onPaint( wxPaintEvent& aEvent );
    void onMouse( wxMouseEvent& aEvent );
    void onKey( wxKeyEvent& aEvent );

    int  hitTest( const wxPoint& aPos ) const;
    std::vector<wxRect> itemRects() const;

    std::vector<wxString> m_labels;
    std::set<int>         m_hidden;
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

    /// Cambia el texto y ajusta la ayuda y la altura.
    void SetValue( const wxString& aText );

private:
    void onPaint( wxPaintEvent& aEvent );
    void updateHint();
    void updateHeight();

    wxTextCtrl*   m_text;
    wxStaticText* m_hint = nullptr; ///< No se usa en Windows.
    bool          m_hintShown = true;
    wxSizer*      m_footer;
    bool          m_focused = false;
    bool          m_multiline = false;
};


/// Texto de sección en versalitas pequeñas, como "SONDAS" o "LECTURAS".
wxStaticText* MakeSectionLabel( wxWindow* aParent, const wxString& aText );

/// Texto con un color del tema.
/**
 * Pone un texto partido en líneas de como mucho aWidth píxeles.
 * No usa wxStaticText::Wrap: desde wxWidgets 3.3.4 no hace nada si el ancho es el mismo
 * que la vez anterior, aunque el texto haya cambiado, y la etiqueta salía cortada.
 */
void SetWrappedLabel( wxStaticText* aLabel, const wxString& aText, int aWidth );

/// Recalcula el alto de una página: si no cabe, se desplaza en vez de encimarse.
void FitPageHeight( wxScrolledWindow* aPage );

wxStaticText* MakeLabel( wxWindow* aParent, const wxString& aText, const wxColour& aColour,
                         const wxFont& aFont );

/**
 * Ids para un menú emergente del panel. KiCad reparte los ids a partir de wxID_HIGHEST entre
 * sus acciones y actualiza esos ids al abrir cualquier menú (marcas, activado), así que un menú
 * propio con ids de ese rango sale con las marcas cambiadas. Estos ids se reservan aparte y se
 * devuelven al cerrar el menú.
 */
class MENU_IDS
{
public:
    explicit MENU_IDS( int aCount ) : m_count( aCount ), m_first( wxIdManager::ReserveId( aCount ) ) {}
    ~MENU_IDS() { wxIdManager::UnreserveId( m_first, m_count ); }

    MENU_IDS( const MENU_IDS& ) = delete;
    MENU_IDS& operator=( const MENU_IDS& ) = delete;

    int  operator[]( int aIndex ) const { return m_first + aIndex; }
    int  Index( int aId ) const { return aId - m_first; }
    bool Contains( int aId ) const { return aId >= m_first && aId < m_first + m_count; }

private:
    int m_count;
    int m_first;
};

/**
 * Barra de desplazamiento fina, pintada encima del contenido, para las vistas dibujadas a
 * mano. La barra del sistema ocupa sitio y tapa las cabeceras fijas.
 */
class SLIM_SCROLL
{
public:
    /// Oculta la barra del sistema en la vista y prepara la propia.
    void Attach( wxScrolledCanvas* aView );

    /// Alto de la cabecera fija de la vista, donde la barra no entra.
    void SetTop( int aTop ) { m_top = aTop; }

    /// Atiende el arrastre; true si el ratón está con la barra y no con el contenido.
    bool OnMouse( wxMouseEvent& aEvent );

    void Paint( wxGraphicsContext* aGc );

private:
    int          position() const;
    SCROLL_THUMB thumb() const;

    wxScrolledCanvas* m_view = nullptr;
    int               m_top = 0;
    int               m_grab = -1;      ///< dónde se agarró el mando; -1 si no se arrastra
    bool              m_hover = false;
};


/// Hueco entre tarjetas y alrededor de ellas, en DIP.
constexpr int CARD_GAP = 10;


/**
 * Tarjeta con borde, título y una línea debajo. Cada función de un panel va en la suya,
 * para que se vea dónde empieza y dónde termina.
 */
class CARD : public wxPanel
{
public:
    /// Sin título queda solo el borde, para un contenido que ya trae su cabecera.
    CARD( wxWindow* aParent, const wxString& aTitle, int aMinWidth, int aPadding = 10 );

    /// Donde va el contenido.
    wxBoxSizer* Body() const { return m_body; }

    /// La fila del título; lo que se añada queda a la derecha.
    wxBoxSizer* Head() const { return m_head; }

    /// Se pliega y se despliega al pulsar el título; aOnToggle recibe cómo queda.
    void MakeFoldable( bool aOpen, std::function<void( bool )> aOnToggle );

    /// Espacio entre el borde y el contenido, a cada lado.
    int Padding() const { return FromDIP( m_padding ); }

private:
    wxBoxSizer* m_head;
    wxBoxSizer* m_body;
    void fold( bool aOpen );

    int         m_padding;
    bool        m_titled;
    bool        m_open = true;
};


/**
 * Pestañas de la columna que comparten Trace PCB y Propiedades. Cada panel lleva una igual
 * arriba, con la suya marcada, así que al cambiar parece la misma.
 */
class SIDE_TABS : public wxPanel
{
public:
    /// aOwn es la pestaña del panel donde va; aOnSelect recibe la otra al pulsarla.
    SIDE_TABS( wxWindow* aParent, const std::vector<wxString>& aLabels, int aOwn,
               std::function<void( int )> aOnSelect );
};


/// Ancho para partir un texto dentro de una columna o de una tarjeta.
int ColumnTextWidth( const wxWindow* aColumn );


/**
 * Columnas de una página. Si no caben, la última baja a otra fila en vez de quedar
 * aplastada; si sobra ancho, las tarjetas apiladas se ponen lado a lado.
 */
class COLUMN_FLOW
{
public:
    struct COLUMN
    {
        wxWindow*   window;
        int         weight;
        int         wideWeight = 0;         ///< peso con las tarjetas lado a lado (0 = igual)
        wxBoxSizer* stack = nullptr;        ///< tarjetas apiladas dentro de la columna
    };

    /// Crea el sizer de la página.
    void Init( wxWindow* aPage, const std::vector<COLUMN>& aColumns );

    /// Reparte de nuevo según el ancho de la página.
    void Fit();

private:
    wxWindow*           m_page = nullptr;
    std::vector<COLUMN> m_columns;
    wxBoxSizer*         m_rows[2] = { nullptr, nullptr };
    bool                m_below = false;
    bool                m_wide = false;
};

} // namespace AI_DOCK

#endif // AI_DOCK_WIDGETS_H
