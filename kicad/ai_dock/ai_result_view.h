/*
 * KiCad AI - paneles nativos de IA para KiCad
 * Copyright (C) 2026 Niko Vanetti y colaboradores
 * SPDX-License-Identifier: GPL-3.0-or-later
 */

/**
 * @file ai_result_view.h
 * Al lado del chat de la ventana principal: mientras la IA trabaja, lo que investiga y hace; al acabar, la
 * placa y las hojas del esquema en fotos, con la jerarquía a la izquierda y zoom. Para quien no quiere ver los
 * editores.
 */

#ifndef AI_RESULT_VIEW_H
#define AI_RESULT_VIEW_H

#include <functional>
#include <vector>

#include <wx/bitmap.h>
#include <wx/image.h>
#include <wx/window.h>

namespace AI_DOCK
{

class FLAT_BUTTON;

inline const wxString RESULT_WINDOW_NAME = wxS( "KiCadAI_Result" );

struct RESULT_SHOT
{
    bool     board = false;
    wxString title;
    wxString file;
    int      depth = 0;      ///< cuánto cuelga la hoja

    bool operator==( const RESULT_SHOT& ) const = default;
};


class RESULT_VIEW : public wxWindow
{
public:
    explicit RESULT_VIEW( wxWindow* aParent );

    /// La que hay en la ventana principal, o nada si ese modo no la enseña.
    static RESULT_VIEW* Find( wxWindow* aFrame );

    /// aFirst: son de otro trabajo; las de antes se quitan.
    static void Add( wxWindow* aFrame, const RESULT_SHOT& aShot, bool aFirst );
    static void Clear( wxWindow* aFrame );

    /// Doble clic en una foto: abrir ese editor.
    std::function<void( bool aBoard )> OnOpen;

    /// Con lo que investigó a mano, un botón que lo vuelve a enseñar encima; vacío, sin botón.
    static void SetResearch( wxWindow* aFrame, std::function<void()> aShow );

private:
    void   show( int aIndex );
    void   onPaint();
    void   onMouse( wxMouseEvent& aEvent );
    wxRect tree() const;                    ///< las hojas, a la izquierda
    wxRect stage() const;                   ///< el dibujo
    int    rowAt( const wxPoint& aAt ) const;
    double whole() const;                   ///< la escala a la que cabe entero
    void   zoom( double aTimes, const wxPoint& aAt );
    void   hold();                          ///< que el dibujo no se vaya de la vista

    wxImage         m_image;
    wxBitmap        m_scaled;               ///< lo que se ve de él, a su tamaño
    int             m_index = 0;
    int             m_hover = -1;
    double          m_zoom = 1;             ///< sobre la escala a la que cabe entero
    wxPoint2DDouble m_middle;               ///< qué punto de la imagen está en el centro
    wxPoint         m_grab;
    bool            m_moving = false;
    FLAT_BUTTON*    m_research;
    FLAT_BUTTON*    m_less;
    FLAT_BUTTON*    m_fit;
    FLAT_BUTTON*    m_plus;
};

} // namespace AI_DOCK

#endif // AI_RESULT_VIEW_H
