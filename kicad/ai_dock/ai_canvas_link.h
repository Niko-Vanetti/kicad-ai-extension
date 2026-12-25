/*
 * KiCad AI - paneles nativos de IA para KiCad
 * Copyright (C) 2026 Niko Vanetti y colaboradores
 * SPDX-License-Identifier: GPL-3.0-or-later
 */

/**
 * @file ai_canvas_link.h
 * Las marcas de los problemas sobre el lienzo de KiCad.
 *
 * Cada problema es un círculo con «!» del color de su tipo, sobre la placa o
 * sobre la red o el pin del esquemático, como las sondas del simulador. Los que
 * quedarían encimados salen como un solo círculo con su número y el color del
 * más importante. En la placa, el aviso elegido o bajo el ratón ilumina además
 * su zona. Al dejar el ratón quieto sobre una marca, o con clic y la tecla
 * elegida (Alt por defecto), sale una ventanita con la recomendación y el botón
 * para que la IA busque la pieza o la solución.
 *
 * Las marcas se dibujan en la capa de superposición de la vista: no son
 * objetos de la placa ni del esquemático, no se guardan ni se pueden mover.
 */

#ifndef AI_CANVAS_LINK_H
#define AI_CANVAS_LINK_H

#include "ai_dock_logic.h"

#include <functional>
#include <memory>
#include <optional>
#include <vector>
#include <utility>

#include <gal/color4d.h>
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
    BOX2D    box;            ///< zona a iluminar al elegirlo (solo en la placa)
    bool     hasBox = false; ///< si tiene zona que iluminar
    int      stack = 0;      ///< sondas en el mismo sitio: una al lado de la otra
    std::vector<VECTOR2D> pins; ///< pines de la pieza, por número (solo «eeschema-part»)

    // Para redibujar la pieza con sus partes movidas (solo «eeschema-part»).
    int                                       unit = 1;
    std::function<VECTOR2D( double, double )> place;   ///< mm del símbolo → hoja
    double                                    iuPerMm = 0.0;
    double                                    pen = 0.0; ///< grosor normal de los trazos
    KIGFX::COLOR4D                            line, pin, body, paper;
};

/// Separación en píxeles entre sondas apiladas.
constexpr double BANG_STEP_PX = 25.0;

/// Avisos más cerca que esto (en píxeles) se dibujan como uno solo.
constexpr double CLUSTER_PX = 30.0;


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


/// Lo que hay bajo la punta de una sonda.
struct PROBE_TARGET
{
    std::string net;            ///< lo que pide la sonda (SIM_PROBE::net); vacío: nada
    bool        part = false;   ///< es la corriente de una pieza
    bool        plug = false;   ///< es un conector donde entra el cable de programar
    VECTOR2D    point;          ///< donde se clava la punta
    BOX2D       box;            ///< la pieza
    std::vector<std::pair<VECTOR2D, VECTOR2D>> wires; ///< los cables de esa red a la vista
};

/// Busca lo que mediría una sonda en un punto, sin pasar de cierta distancia: la red más cercana
/// o, si aCurrent, la pieza y la pata por la que se mide su corriente.
using PICKER = std::function<PROBE_TARGET( const VECTOR2D&, double, bool aCurrent )>;
using PICKER_FACTORY = std::function<PICKER( EDA_DRAW_FRAME* )>;

bool RegisterPicker( const wxString& aEditor, PICKER_FACTORY aFactory );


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

    /// El cable de programar, dibujado sobre el conector donde está enchufado.
    void SetCable( const std::optional<SIM_PROBE>& aCable );

    /// Los conectores donde cabe cada cable: vale soltarlo en el cuadro que lleva uno dentro.
    void SetPorts( const std::vector<std::pair<char, std::string>>& aPorts ) { m_ports = aPorts; }

    /// Pasa una sonda por el lienzo (coordenadas de pantalla): se pega a la red que tenga
    /// cerca y la ilumina. Devuelve lo que mediría ahí; vacío si no hay nada.
    wxString DragProbe( const SIM_PROBE& aProbe, const wxPoint& aScreen );

    /// La suelta: la sonda ya clavada, o nada si no cayó en una red ni en una pieza.
    std::optional<SIM_PROBE> DropProbe( const wxPoint& aScreen );
    void                     CancelDrag();

    /// Interruptores de la simulación viva (vacío: no hay). Mientras los haya, el clic sobre
    /// uno lo acciona y KiCad no lo recibe: ni lo selecciona ni abre sus propiedades. Los
    /// relés solo se ven moverse.
    void SetSwitches( const std::vector<SIM_SWITCH>& aSwitches );

    /// Las piezas quemadas en la simulación: las nuevas explotan y quedan marcadas.
    void SetBurned( const std::vector<std::string>& aRefs );

    void SetProblems( const std::vector<PROBLEM>& aProblems );

    /// Resalta un problema (-1 ninguno) y, si aCenter, lleva la vista a su marca.
    /// Devuelve false si el problema no tiene marca en lo que se ve (otra hoja).
    bool Select( int aIndex, bool aCenter );

    void SetClickKey( CLICK_KEY aKey ) { m_clickKey = aKey; }

    std::function<void( int )> OnPick;   ///< se eligió un problema desde el lienzo
    std::function<void( const std::string&, bool )> OnSwitch; ///< se cerró (true) o abrió uno
    std::function<void( const SIM_PROBE&, const SIM_PROBE& )> OnProbeMoved; ///< de dónde, a dónde
    std::function<void( const SIM_PROBE& )> OnCableMoved; ///< el cable pasó a otro conector
    std::function<void( int )> OnSearch; ///< «Buscar pieza / solución» en la ventanita

private:
    void attach();
    void relocate();
    void redraw();
    int  switchAt( const wxPoint& aScreenPos );
    void moveContacts();
    int  probeAt( const wxPoint& aClient ) const;
    PROBE_TARGET pick( const wxPoint& aClient, char aTip ) const;
    void turnSwitch( const std::string& aRef, bool aClosed );
    void releaseSwitch();
    std::vector<int> hitAt( const wxPoint& aScreenPos ) const;
    bool keyDown( const wxMouseEvent& aEvent ) const;
    void showPopup( std::vector<int> aGroup, size_t aIndex, bool aPinned );
    void hidePopup();

    void onMotion( wxMouseEvent& aEvent );
    void onLeftDown( wxMouseEvent& aEvent );
    void onLeftUp( wxMouseEvent& aEvent );
    void onWheel( wxMouseEvent& aEvent );
    void onLeave( wxMouseEvent& aEvent );
    void onHoverTimer( wxTimerEvent& aEvent );
    void onPollTimer( wxTimerEvent& aEvent );
    void onTravelTimer( wxTimerEvent& aEvent );

    EDA_DRAW_FRAME*             m_frame;
    wxString                    m_editor;
    LOCATOR                     m_locator;
    LOCATOR                     m_probeLocator;
    std::vector<SIM_PROBE>      m_probes;
    std::optional<SIM_PROBE>    m_cable;
    std::vector<std::pair<char, std::string>> m_ports;  ///< cable ('u' o 's') y conector
    std::vector<std::pair<MARK_SPOT, SIM_PROBE>> m_probeSpots;
    PICKER                      m_picker;
    std::optional<SIM_PROBE>    m_drag;       ///< la sonda que se está arrastrando
    PROBE_TARGET                m_dragTarget;
    VECTOR2D                    m_dragPoint;
    int                         m_edits = 0;     ///< para notar que se editó el dibujo
    int                         m_dragFrom = -1; ///< índice en m_probeSpots si ya estaba puesta
    wxPoint                     m_dragStart;
    LOCATOR                     m_partLocator;
    LOCATOR                     m_sheetLocator;
    std::vector<SIM_SWITCH>     m_switches;
    std::vector<std::vector<MARK_SPOT>> m_switchSpots; ///< por interruptor
    int                         m_overSwitch = -1;
    SWITCH_FINGER               m_finger;
    CONTACT_TRAVEL              m_travel;     ///< por dónde va cada palanca
    BLASTS                      m_blasts;
    std::vector<std::pair<BOX2D, double>> m_blastSpots; ///< dónde y desde cuándo
    wxTimer                     m_travelTimer;
    REVEALER                    m_revealer;
    std::unique_ptr<MARKS_ITEM> m_item;
    bool                        m_attached = false;
    std::vector<PROBLEM>        m_problems;
    std::vector<std::vector<MARK_SPOT>> m_spots; ///< por problema
    int                         m_selected = -1;
    std::vector<int>            m_hover;      ///< avisos bajo el ratón, el principal primero
    CLICK_KEY                   m_clickKey = CLICK_KEY::ALT;
    bool                        m_eatLeftUp = false;
    BASE_SCREEN*                m_screen = nullptr;
    wxTimer                     m_hoverTimer;
    wxTimer                     m_pollTimer;
    MARK_POPUP*                 m_popup = nullptr;
    std::vector<int>            m_popupGroup; ///< avisos por los que pasa la ventanita
    int                         m_popupProblem = -1; ///< el que muestra ahora
    bool                        m_popupPinned = false;
    int                         m_awayTicks = 0;
};

} // namespace AI_DOCK

#endif // AI_CANVAS_LINK_H
