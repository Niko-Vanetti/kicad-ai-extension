/*
 * KiCad AI - paneles nativos de IA para KiCad
 * Copyright (C) 2026 Niko Vanetti y colaboradores
 * SPDX-License-Identifier: GPL-3.0-or-later
 */

/**
 * @file ai_bench_view.h
 * El lienzo 3D de la simulación real: las placas sobre la mesa, con sus cables, motores, módulos y
 * carcasa. Dibuja y dice qué hizo el ratón; quien guarda la mesa es la ventana (ai_bench_frame.h).
 */

#ifndef AI_BENCH_VIEW_H
#define AI_BENCH_VIEW_H

#include "ai_bench_mesh.h"

#include <functional>
#include <map>
#include <memory>
#include <string>
#include <vector>

#include <wx/glcanvas.h>
#include <wx/stopwatch.h>
#include <wx/timer.h>

namespace AI_DOCK
{

/// Un pin donde se puede poner un cable, en las coordenadas de su placa o su motor.
struct BENCH_PIN
{
    std::string id;         ///< «Carro:J2.1» o «M1.1»
    std::string label;      ///< lo que se lee al señalarlo
    std::string net;
    CABLE_END   end;
};


/// Una pieza de la placa que hace algo a la vista.
struct BENCH_SPOT
{
    enum class KIND { LED, SWITCH, RADIO };

    KIND                 kind = KIND::LED;
    std::string          ref;
    std::array<float, 4> color{ 1, 0.1f, 0.05f, 1 };
    BOX3                 box;
};


/// Algo que está en la mesa.
struct BENCH_ITEM
{
    enum class KIND { BOARD, MOTOR, ESC, THING };

    KIND                    kind = KIND::BOARD;
    std::string             name;       ///< único en la mesa
    std::string             label;
    BENCH_MESH              mesh;       ///< se vacía al subirla a la tarjeta gráfica
    BENCH_MESH              rotor;
    V3                      axis{ 1, 0, 0 };
    V3                      hub;
    BOX3                    box;        ///< lo que ocupa, en sus coordenadas
    std::map<std::string, BOX3> parts;
    std::vector<BENCH_PIN>  pins;
    std::vector<BENCH_SPOT> spots;
    V3                      at;         ///< dónde está el centro de su base
    float                   turn = 0;   ///< grados, visto desde arriba, contra el reloj
    int                     lay = 0;    ///< tumbado: 0 de pie, 1 y 2 hacia los lados, 3 y 4 adelante y atrás, 5 del revés
    bool                    off = false;///< fuera de la simulación
    bool                    clear = false;  ///< carcasa que deja ver lo de dentro

    M4 Place() const;
};


struct BENCH_WIRE
{
    std::string from;
    std::string to;
};


class BENCH_VIEW : public wxGLCanvas
{
public:
    explicit BENCH_VIEW( wxWindow* aParent );
    ~BENCH_VIEW() override;

    // ---- lo que hay
    void SetItem( BENCH_ITEM aItem );               ///< lo añade o cambia el que se llama igual
    void Move( const std::string& aName, const V3& aAt, float aTurn, int aLay = 0 );
    void SetLook( const std::string& aName, const std::string& aLabel, bool aOff, bool aClear );
    void Remove( const std::string& aName );
    void Clear();
    void SetWires( std::vector<BENCH_WIRE> aWires );
    const BENCH_ITEM* Item( const std::string& aName ) const;
    void Fit();

    // ---- lo que pasa
    void SetRunning( bool aRunning, double aRate );
    void SetMotor( const std::string& aRef, double aRpm, const std::string& aText, const std::string& aState );
    void SetLed( const std::string& aBoard, const std::string& aRef, double aAmps );
    void SetSwitch( const std::string& aBoard, const std::string& aRef, bool aClosed );
    void SetBurnt( const std::string& aBoard, const std::string& aRef, const std::string& aWhat );
    void Packet( const std::string& aFrom, const std::vector<std::string>& aTo );
    void Rest();        ///< todo apagado

    // ---- lo elegido: el nombre de algo, «cable:3» o nada
    void               Select( const std::string& aWhat );
    const std::string& Selected() const { return m_selected; }

    std::function<void()>                                                 OnSelect;
    std::function<void( const std::string&, const V3& )>                  OnMoved;
    std::function<void( const std::string&, const std::string& )>         OnWire;
    std::function<void( const std::string&, const std::string&, bool )>   OnPress;      ///< placa, pulsador, pisado
    std::function<void( int )>                                            OnKey;        ///< Supr, R…
    std::function<void( const wxPoint& )>                                 OnMenu;
    std::function<void( const wxString& )>                                OnFail;

private:
    struct GPU_RANGE
    {
        std::array<float, 4> color;
        float                shine;
        std::string          ref;
        int                  first, count;
    };

    struct GPU_MESH
    {
        unsigned               points = 0, index = 0;
        std::vector<GPU_RANGE> ranges;
    };

    struct ENTRY
    {
        BENCH_ITEM item;
        GPU_MESH   body, rotor;
        bool       fresh = true;        ///< su malla aún no está en la tarjeta gráfica
        double     rpm = 0, angle = 0;
        std::string text, state;
        std::map<std::string, float>       glow;
        std::map<std::string, bool>        closed;
        std::map<std::string, std::string> burnt;
    };

    struct CABLE
    {
        BENCH_WIRE      wire;
        std::vector<V3> path;
        GPU_MESH        mesh;
        BENCH_MESH      fresh;
        bool            dirty = true;
    };

    struct LABEL
    {
        unsigned texture = 0;
        int      width = 0, height = 0;
        long     used = 0;
    };

    struct PULSE
    {
        std::string from, to;
        long        start;
    };

    struct HIT
    {
        ENTRY*            entry = nullptr;
        const BENCH_SPOT* spot = nullptr;
        V3                at;
        float             distance = 1e30f;
    };

    // ---- dibujo
    bool prepare();
    void upload( GPU_MESH& aTo, const BENCH_MESH& aFrom );
    void drop( GPU_MESH& aMesh );
    void draw( const GPU_MESH& aMesh, const M4& aHow, const ENTRY* aOwner, bool aSolid, bool aShadow );
    void scene( bool aSolid, bool aShadow );
    void sprite( const M4& aHow, int aMode, const wxColour& aColour, float aAlpha, float aWide = 1, float aTall = 1,
                 float aLine = 0, unsigned aTexture = 0 );
    void billboard( const V3& aAt, float aSize, int aMode, const std::array<float, 4>& aColor, float aAlpha );
    void labelAt( const V3& aAt, const wxString& aText, bool aStrong, const wxColour& aColour, float aRise = 0 );
    const LABEL& label( const wxString& aText, bool aStrong, const wxColour& aColour );
    void lay();         ///< rehace los cables que cambiaron
    void onPaint( wxPaintEvent& aEvent );
    void paint();

    // ---- ratón
    void onMouse( wxMouseEvent& aEvent );
    void onWheel( wxMouseEvent& aEvent );
    void onKey( wxKeyEvent& aEvent );
    void onTimer( wxTimerEvent& aEvent );
    RAY  ray( const wxPoint& aAt ) const;
    HIT  hit( const wxPoint& aAt );
    const BENCH_PIN* pinAt( const wxPoint& aAt, const ENTRY** aOwner = nullptr ) const;
    int  wireAt( const wxPoint& aAt ) const;
    void release();     ///< suelta el pulsador que se tenía pisado
    bool endOf( const std::string& aId, CABLE_END& aEnd, std::string* aNet = nullptr ) const;
    ENTRY* entry( const std::string& aName );
    bool wired( const std::string& aId ) const;

    std::map<std::string, ENTRY> m_items;
    std::vector<CABLE>           m_cables;
    std::vector<GPU_MESH>        m_gone;       ///< lo que se borra en la próxima pintada, con el contexto puesto
    std::vector<unsigned>        m_goneLabels;
    std::map<wxString, LABEL>    m_labels;
    std::vector<PULSE>           m_pulses;

    BENCH_CAMERA m_camera;
    wxGLContext* m_context = nullptr;
    bool         m_ready = false, m_broken = false;
    unsigned     m_solid = 0, m_flat = 0, m_quad = 0, m_shadowMap = 0, m_shadowTarget = 0;
    M4           m_light;
    M4           m_whole;       ///< vista por proyección de esta pintada
    bool         m_fit = true;  ///< encuadrar en cuanto haya algo

    std::string m_selected;
    std::string m_pinFrom;      ///< el extremo ya elegido del cable que se está poniendo
    std::string m_pinHover;
    std::string m_itemHover;
    wxPoint     m_mouse;
    wxPoint     m_down;
    enum class DRAG { NONE, PENDING, ORBIT, PAN, ITEM, PRESS } m_drag = DRAG::NONE;
    std::string m_grabbed;
    std::string m_pressed;      ///< el pulsador pisado
    V3          m_grabAt;
    V3          m_itemFrom;

    bool        m_running = false;
    double      m_rate = 1;
    wxTimer     m_timer;
    wxStopWatch m_clock;
    long        m_last = 0;
};

} // namespace AI_DOCK

#endif // AI_BENCH_VIEW_H
