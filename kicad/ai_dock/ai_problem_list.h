/*
 * KiCad AI - paneles nativos de IA para KiCad
 * Copyright (C) 2026 Niko Vanetti y colaboradores
 * SPDX-License-Identifier: GPL-3.0-or-later
 */

/**
 * @file ai_problem_list.h
 * Lista «Problemas» del asistente: todo lo que la IA ve mal en la placa, con el
 * color de su tipo. Al pulsar una fila se abre su detalle (medidas y de dónde
 * salen) y el lienzo va a su zona; desde ahí se le pide a la IA que busque la
 * pieza o la solución, o se ignora.
 */

#ifndef AI_PROBLEM_LIST_H
#define AI_PROBLEM_LIST_H

#include "ai_dock_widgets.h"

#include <functional>
#include <vector>

#include <wx/scrolwin.h>

class wxGraphicsContext;

namespace AI_DOCK
{

class PROBLEM_LIST : public wxScrolledCanvas
{
public:
    explicit PROBLEM_LIST( wxWindow* aParent );

    /// Cambia los problemas. Conserva la fila abierta si sigue en la lista.
    void SetProblems( const std::vector<PROBLEM>& aProblems );

    /// Línea bajo la cabecera: «Revisando la placa…», un error o nada.
    void SetStatus( const wxString& aText, bool aIsError = false );

    /// Abre una fila (o ninguna con -1) sin avisar a OnSelect.
    void Select( int aIndex );

    int  GetSelection() const { return m_selected; }
    bool IsCollapsed() const { return m_collapsed; }

    std::function<void( int )>              OnSelect;  ///< fila abierta o -1
    std::function<void( int )>              OnSearch;  ///< «Buscar pieza / solución»
    std::function<void( int )>              OnIgnore;
    std::function<void()>                   OnRefresh;
    std::function<void( const wxPoint& )>   OnMenu;    ///< botón «⋯», en coordenadas de la lista

protected:
    wxSize DoGetBestClientSize() const override;

private:
    enum class HIT
    {
        NONE,
        HEADER,
        REFRESH,
        MENU,
        ROW,
        SEARCH,
        IGNORE_BTN
    };

    struct ROW_LAYOUT
    {
        wxRect                rect;
        std::vector<wxString> detail;   ///< detalle ya cortado en líneas
        wxRect                search;
        wxRect                ignore;
    };

    void onPaint( wxPaintEvent& aEvent );
    void onSize( wxSizeEvent& aEvent );
    void onMouse( wxMouseEvent& aEvent );

    void relayout();
    void contentChanged();
    HIT  hitTest( const wxPoint& aPos, int* aRow ) const;
    void paintHeader( wxGraphicsContext* aGc, int aWidth );
    void paintRow( wxGraphicsContext* aGc, int aIndex, int aWidth );

    std::vector<PROBLEM>    m_problems;
    std::vector<ROW_LAYOUT> m_rows;
    std::vector<wxString>   m_statusLines;
    wxString                m_status;
    bool                    m_statusError = false;
    int                     m_selected = -1;
    bool                    m_collapsed = false;
    int                     m_contentHeight = 0;
    int                     m_headerHeight = 0;
    wxRect                  m_refreshRect;
    wxRect                  m_menuRect;
    HIT                     m_hover = HIT::NONE;
    int                     m_hoverRow = -1;
    bool                    m_pressed = false;
    SLIM_SCROLL             m_scroll;
};

} // namespace AI_DOCK

#endif // AI_PROBLEM_LIST_H
