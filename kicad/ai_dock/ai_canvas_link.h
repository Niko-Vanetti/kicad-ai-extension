/*
 * KiCad AI - paneles nativos de IA para KiCad
 * Copyright (C) 2026 Niko Vanetti y colaboradores
 * SPDX-License-Identifier: GPL-3.0-or-later
 */

/**
 * @file ai_canvas_link.h
 * Las marcas de los problemas sobre el lienzo de KiCad.
 *
 * En la placa, cada problema es una zona iluminada del color de su tipo con un
 * contorno oscuro. En el esquemático, un círculo con «!» sobre la red o el pin,
 * como las sondas del simulador. Al dejar el ratón quieto sobre una marca, o con
 * clic y la tecla elegida (Alt por defecto), sale una ventanita con la
 * recomendación y el botón para que la IA busque la pieza o la solución.
 *
 * Las marcas se dibujan en la capa de superposición de la vista: no son
 * objetos de la placa ni del esquemático, no se guardan ni se pueden mover.
 */

#ifndef AI_CANVAS_LINK_H
#define AI_CANVAS_LINK_H

#include "ai_dock_logic.h"

#include <functional>
#include <memory>
#include <vector>
#include <utility>

#include <math/box2.h>
#include <math/vector2d.h>

#include <wx/event.h>
#include <wx/string.h>
#include <wx/timer.h>

class BASE_SCREEN;
class EDA_DRAW_FRAME;
class wxMouseEvent;

namespace AI_DOCK
{

/// Dónde va la marca de un problema, en unidades internas del editor.
struct MARK_SPOT
{
    VECTOR2D center;
    BOX2D    box;            ///< zona a iluminar (solo en la placa)
    bool     hasBox = false; ///< sin zona se dibuja un círculo con «!»
    int      stack = 0;      ///< círculos en el mismo sitio: se ponen uno al lado del otro
};

/// Separación en píxeles entre círculos apilados.
constexpr double BANG_STEP_PX = 25.0;


/// Busca dónde poner las marcas de un problema en el editor (ninguna si no está a la vista).
using LOCATOR = std::function<std::vector<MARK_SPOT>( const PROBLEM& )>;
using LOCATOR_FACTORY = std::function<LOCATOR( EDA_DRAW_FRAME* )>;

/**
 * Registra cómo se ubican los problemas en un editor ("eeschema"). Lo llama el
 * código que se compila dentro de ese editor, al cargarse. Sin registro, las
 * marcas salen de las coordenadas en mm del problema (sirve para la placa).
 */
bool RegisterLocator( const wxString& aEditor, LOCATOR_FACTORY aFactory );

/// Lleva la vista a donde está el problema (otra hoja del esquemático). true si cambió.
using REVEALER = std::function<bool( const PROBLEM& )>;
using REVEALER_FACTORY = std::function<REVEALER( EDA_DRAW_FRAME* )>;

bool RegisterRevealer( const wxString& aEditor, REVEALER_FACTORY aFactory );


class MARKS_ITEM;
class MARK_POPUP;


class CANVAS_LINK : public wxEvtHandler
{
public:
    CANVAS_LINK( EDA_DRAW_FRAME* aFrame, const wxString& aEditor );
    ~CANVAS_LINK() override;

    /// Quita las marcas de la vista. Va antes de que KiCad borre el lienzo.
    void Detach();

    void SetProbes( const std::vector<SIM_PROBE>& aProbes );
    void SetProblems( const std::vector<PROBLEM>& aProblems );

    /// Resalta un problema (-1 ninguno) y, si aCenter, lleva la vista a su marca.
    /// Devuelve false si el problema no tiene marca en lo que se ve (otra hoja).
    bool Select( int aIndex, bool aCenter );

    void SetClickKey( CLICK_KEY aKey ) { m_clickKey = aKey; }

    std::function<void( int )> OnPick;   ///< se eligió un problema desde el lienzo
    std::function<void( int )> OnSearch; ///< «Buscar pieza / solución» en la ventanita

private:
    void attach();
    void relocate();
    void redraw();
    int  hitAt( const wxPoint& aScreenPos ) const;
    bool keyDown( const wxMouseEvent& aEvent ) const;
    void showPopup( int aProblem, bool aPinned );
    void hidePopup();

    void onMotion( wxMouseEvent& aEvent );
    void onLeftDown( wxMouseEvent& aEvent );
    void onLeftUp( wxMouseEvent& aEvent );
    void onWheel( wxMouseEvent& aEvent );
    void onLeave( wxMouseEvent& aEvent );
    void onHoverTimer( wxTimerEvent& aEvent );
    void onPollTimer( wxTimerEvent& aEvent );

    EDA_DRAW_FRAME*             m_frame;
    wxString                    m_editor;
    LOCATOR                     m_locator;
    LOCATOR                     m_probeLocator;
    std::vector<SIM_PROBE>      m_probes;
    std::vector<std::pair<MARK_SPOT, SIM_PROBE>> m_probeSpots;
    REVEALER                    m_revealer;
    std::unique_ptr<MARKS_ITEM> m_item;
    bool                        m_attached = false;
    std::vector<PROBLEM>        m_problems;
    std::vector<std::vector<MARK_SPOT>> m_spots; ///< por problema
    int                         m_selected = -1;
    int                         m_hover = -1;
    CLICK_KEY                   m_clickKey = CLICK_KEY::ALT;
    bool                        m_eatLeftUp = false;
    BASE_SCREEN*                m_screen = nullptr;
    wxTimer                     m_hoverTimer;
    wxTimer                     m_pollTimer;
    MARK_POPUP*                 m_popup = nullptr;
    int                         m_popupProblem = -1;
    bool                        m_popupPinned = false;
    int                         m_awayTicks = 0;
};

} // namespace AI_DOCK

#endif // AI_CANVAS_LINK_H
