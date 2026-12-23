/*
 * KiCad AI - paneles nativos de IA para KiCad
 * Copyright (C) 2026 Niko Vanetti y colaboradores
 * SPDX-License-Identifier: GPL-3.0-or-later
 */

/**
 * @file ai_tools_panel.h
 * Panel de abajo «Herramientas»: todo lo que no es la IA. Simulación,
 * Componentes, Fabricación, Firmware y Módulos. La simulación corre el
 * esquemático del proyecto con el ngspice de KiCad a través del motor.
 */

#ifndef AI_TOOLS_PANEL_H
#define AI_TOOLS_PANEL_H

#include "ai_canvas_ops.h"
#include "ai_dock_logic.h"
#include "ai_dock_widgets.h"

#include <cmath>
#include <functional>
#include <map>
#include <memory>
#include <string>
#include <vector>

#include <wx/panel.h>
#include <wx/stopwatch.h>
#include <wx/timer.h>

class EDA_BASE_FRAME;
class wxStaticText;
class wxSimplebook;
class wxWrapSizer;

namespace AI_DOCK
{

class AI_ENGINE;
class COMPONENTS_PAGE;
class FAB_PAGE;
class FIRMWARE_PAGE;
class MODULES_PAGE;

/// Color fijo de cada canal del osciloscopio (la pantalla siempre es oscura).
wxColour TraceColour( size_t aIndex );


/**
 * Pantalla del osciloscopio. Sin resultado muestra un aviso; con un
 * transitorio o un barrido de CA dibuja las curvas visibles con sus ejes y
 * un cursor que sigue al ratón; con un punto de operación, los valores como
 * un multímetro.
 */
class SCOPE_VIEW : public wxWindow
{
public:
    explicit SCOPE_VIEW( wxWindow* aParent );

    void SetTitle( const wxString& aTitle );
    void SetMessage( const wxString& aMessage );

    /// El resultado lo guarda el panel; nullptr vuelve al aviso.
    void SetResult( const SIM_RESULT* aResult );

    /// Pantalla de la simulación viva: aSpan segundos que terminan en aNow. Los tiempos del
    /// eje se cuentan hacia atrás desde el presente, como en un osciloscopio.
    void SetLive( const SIM_RESULT* aResult, double aNow, double aSpan );

    /// Ritmo de la señal viva; la pantalla fluye sola entre una tanda de datos y la siguiente.
    void SetFlow( double aRate, bool aPaused );

    /// La simulación viva terminó: la pantalla se queda quieta.
    void StopFlow();

    /// El presente que se está enseñando, en segundos de señal.
    double Now() const { return m_xMax; }

    /// Se llama al pintarse, así que la pantalla está a la vista.
    std::function<void()> OnShown;

    const wxString& Message() const { return m_message; }
    const wxString& Title() const { return m_title; }

    /// Posición del cursor en el eje X: la del ratón y, si no está encima, la del recorrido.
    /// NaN si no hay ninguna.
    double CursorX() const { return std::isfinite( m_cursorX ) ? m_cursorX : m_playX; }

    /// Lleva la línea del recorrido a una fracción del eje X (0 a 1); negativo la quita.
    void SetPlayhead( double aFraction );

    std::function<void()> OnCursorMoved;

private:
    void onPaint( wxPaintEvent& aEvent );
    void onMouse( wxMouseEvent& aEvent );
    void flow();
    double wall() const { return m_watch.TimeInMicro().ToDouble() / 1e6; }

    wxRect plotArea() const;
    double xToScreen( double aX, const wxRect& aPlot ) const;
    double screenToX( double aPx, const wxRect& aPlot ) const;

    wxString          m_title;
    wxString          m_message;
    const SIM_RESULT* m_result = nullptr;
    double            m_xMin = 0.0;
    double            m_xMax = 1.0;
    double            m_cursorX = std::nan( "" );
    double            m_playX = std::nan( "" );
    bool              m_live = false;
    double            m_cursorBack = 0.0;   ///< en vivo, el cursor se queda quieto en la pantalla
    std::map<std::string, PLOT_RANGE> m_liveRanges;
    LIVE_CLOCK        m_clock;
    double            m_span = 1.0;         ///< segundos que caben en la pantalla viva
    double            m_paintS = 0.0;       ///< lo que cuesta pintar, para no acaparar el procesador
    double            m_flowed = 0.0;
    wxStopWatch       m_watch;
    wxTimer           m_flowTimer;
};


/// Lista de filas dibujada a mano: punto de color, texto y detalle.
class ROW_LIST : public wxWindow
{
public:
    struct ROW
    {
        wxColour colour;
        wxString text;
        wxString detail;   ///< puede tener varias líneas
        wxString aside;    ///< nota corta a la derecha, en la misma línea
        bool     dimmed = false;
        bool     wrapDetail = false; ///< parte el detalle al ancho en vez de cortarlo con «…»
    };

    ROW_LIST( wxWindow* aParent, const wxString& aEmpty );

    void SetRows( std::vector<ROW> aRows );
    void SetEmptyText( const wxString& aText );

    /// Cambia solo la nota de la derecha de una fila.
    void SetAside( size_t aRow, const wxString& aText );

    /// Resalta una fila (-1: ninguna). SetRows quita el resaltado.
    void SetSelected( int aRow );
    void ScrollToTop();

    /// Alto de todas las filas, para que una lista corta no ocupe más de lo que necesita.
    int ContentHeight() const { return contentHeight(); }

    /// Clic en una fila (índice).
    std::function<void( int )> OnRowClicked;

private:
    void onPaint( wxPaintEvent& aEvent );
    void onClick( wxMouseEvent& aEvent );
    void onWheel( wxMouseEvent& aEvent );
    int  rowHeight( const ROW& aRow ) const;

    /// Las líneas del detalle tal como se dibujan (partidas al ancho si la fila lo pide).
    std::vector<wxString> detailLines( const ROW& aRow ) const;
    int  contentHeight() const;
    void clampScroll();

    std::vector<ROW> m_rows;
    wxString         m_empty;
    int              m_scroll = 0;   ///< píxeles desplazados con la rueda
    int              m_selected = -1;
};


class AI_TOOLS_PANEL : public wxPanel
{
public:
    enum PAGE
    {
        SIMULATION = 0,
        COMPONENTS,
        FABRICATION,
        FIRMWARE,
        MODULES,
        PAGE_COUNT
    };

    explicit AI_TOOLS_PANEL( wxWindow* aParent );
    ~AI_TOOLS_PANEL() override;

    void SetPage( int aPage );
    int  GetPage() const;

    SCOPE_VIEW* GetScope() const { return m_scope; }

    /// El simulador y los componentes usan el motor del asistente de este mismo
    /// editor; aEditor es "pcbnew" o "eeschema".
    void AttachEngine( AI_ENGINE* aEngine, EDA_BASE_FRAME* aFrame, const wxString& aEditor );

    COMPONENTS_PAGE* GetComponents() const { return m_components; }
    FAB_PAGE*        GetFabrication() const { return m_fab; }
    FIRMWARE_PAGE*   GetFirmware() const { return m_firmware; }
    MODULES_PAGE*    GetModules() const { return m_modules; }

    /// Corre la simulación del esquemático del proyecto.
    void Simulate();

    /// La IA enciende la simulación viva con estas redes a la vista (vacío: las de siempre).
    void ShowLive( const std::vector<std::string>& aProbes );

    std::function<void( const std::vector<SIM_PROBE>& )> OnProbes;

    /// Los interruptores de la simulación viva y cómo están (vacío al detenerla).
    std::function<void( const std::vector<SIM_SWITCH>& )> OnSwitches;

    /// Cierra o abre un interruptor de la simulación viva.
    void TurnSwitch( const std::string& aRef, bool aClosed );

    const SIM_RESULT& Result() const { return m_result; }

    /// Análisis que ofrece el desplegable del simulador.
    static const std::vector<wxString>& Analyses();

private:
    wxWindow* buildSimulationPage( wxWindow* aParent );

    void onAnalysisMenu( wxCommandEvent& aEvent );
    void onProbeMenu();
    void showResult();

    /// Simulación viva: arrancar, atender lo que llega y mandar órdenes.
    void startLive();
    void stopLive();
    void onLiveEvent( const nlohmann::json& aEvent );
    void onLiveState( const nlohmann::json& aEvent );
    void sendLive( nlohmann::json aRequest );
    void updateLiveButtons();
    void onSpeedMenu();
    void onControlMenu( size_t aControl );
    void showSwitches();
    void showControls( const nlohmann::json& aControls );
    wxString askValue( const wxString& aTitle, const wxString& aNow );

    /// La petición con el esquemático como está en pantalla, guardado o no.
    nlohmann::json schematicRequest( const wxString& aSchematic );
    void dropSnapshot();
    std::vector<ROW_LIST::ROW> traceRows() const;
    void updateReadings();

    /// Recorrido de la señal: Reproducir/Pausar, un paso y volver al principio.
    void setPlaying( bool aPlaying );
    void movePlayhead( double aFraction );

    /// Voltaje o Corriente: cambia lo que se mide y vuelve a simular.
    void applyView();
    /// Enseña bajo la pantalla lo último que escribió el programa. Vacío: se oculta.
    void showProgram( const wxString& aText, bool aError = false );
    void probeCurrents();
    wxString schematicPath() const;
    wxString kicadCliPath() const;

    /// Oculta controles opcionales de la barra cuando el panel es estrecho.
    void fitToolbar();

    TAB_STRIP*    m_tabs;
    wxSimplebook* m_book;
    wxSizer*      m_simToolbar;
    FLAT_BUTTON*  m_simulate = nullptr;
    FLAT_BUTTON*  m_analysis;
    FLAT_BUTTON*  m_addProbe = nullptr;
    TAB_STRIP*    m_view;
    FLAT_BUTTON*  m_playButton = nullptr;
    FLAT_BUTTON*  m_stepButton = nullptr;
    FLAT_BUTTON*  m_resetButton = nullptr;
    FLAT_BUTTON*  m_speedButton = nullptr;
    wxPanel*      m_controlBar = nullptr;
    wxWrapSizer*  m_controlSizer = nullptr;
    std::vector<FLAT_BUTTON*> m_controlButtons;
    wxStaticText* m_program = nullptr;            ///< consola del programa del ESP32
    std::vector<wxString> m_serial;
    SCOPE_VIEW*   m_scope;
    COMPONENTS_PAGE* m_components = nullptr;
    FAB_PAGE*        m_fab = nullptr;
    FIRMWARE_PAGE*   m_firmware = nullptr;
    MODULES_PAGE*    m_modules = nullptr;
    ROW_LIST*     m_probeList = nullptr;
    ROW_LIST*     m_readings = nullptr;
    wxWindow*     m_bar = nullptr;

    /// Controles que se pueden ocultar, en el orden en que se ocultan.
    std::vector<wxWindow*> m_optional;

    AI_ENGINE*               m_engine = nullptr;
    EDA_BASE_FRAME*          m_frame = nullptr;
    std::shared_ptr<bool>    m_alive;
    std::string              m_positive;
    std::string              m_negative = "GND";
    SIM_RESULT               m_result;
    std::vector<std::string> m_probes;
    size_t                   m_analysisIndex = 0;
    bool                     m_running = false;
    wxTimer                  m_playTimer;

    DRAWER                   m_drawer;            ///< da la copia de lo no guardado
    wxString                 m_snapshotDir;
    bool                     m_unsaved = false;   ///< se simuló lo guardado, no lo de pantalla
    int                      m_liveId = 0;        ///< cambia en cada arranque: lo viejo se ignora
    bool                     m_live = false;
    bool                     m_livePaused = false;
    bool                     m_hiddenPause = false;
    double                   m_liveNow = 0.0;
    double                   m_liveWindow = 0.0;  ///< segundos que caben en la pantalla
    double                   m_wantedWindow = 0.0;///< el que eligió la persona; 0: automático
    double                   m_liveSpeed = 1.0;
    double                   m_liveRate = 0.0;
    int                      m_liveTicks = 0;
    wxString                 m_liveTitle;
    nlohmann::json           m_controls = nlohmann::json::array();
    nlohmann::json           m_motion = nlohmann::json::object(); ///< cómo se mueve cada pieza
    nlohmann::json           m_relays = nlohmann::json::object(); ///< cuáles están atraídos
    double                   m_playPos = -1.0; ///< fracción del eje X; negativo: sin recorrido
};

} // namespace AI_DOCK

#endif // AI_TOOLS_PANEL_H
