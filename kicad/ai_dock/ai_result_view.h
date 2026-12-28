/*
 * KiCad AI - paneles nativos de IA para KiCad
 * Copyright (C) 2026 Niko Vanetti y colaboradores
 * SPDX-License-Identifier: GPL-3.0-or-later
 */

/**
 * @file ai_result_view.h
 * Al lado del chat de la ventana principal: mientras la IA trabaja, lo que investiga y hace; al acabar, la
 * placa y las hojas del esquema en fotos. Para quien no quiere ver los editores.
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

private:
    void show( int aIndex );
    void onPaint();

    wxImage      m_image;
    wxBitmap     m_scaled;
    int          m_index = 0;
    FLAT_BUTTON* m_back;
    FLAT_BUTTON* m_next;
};

} // namespace AI_DOCK

#endif // AI_RESULT_VIEW_H
