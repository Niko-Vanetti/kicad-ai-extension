/*
 * KiCad AI - paneles nativos de IA para KiCad
 * Copyright (C) 2026 Niko Vanetti y colaboradores
 * SPDX-License-Identifier: GPL-3.0-or-later
 */

/**
 * @file ai_bench_frame.h
 * «Simulación real»: el tercer entorno, junto al esquemático y la PCB. Pone en una mesa 3D las placas del
 * proyecto, con motores, cables, módulos comprados y carcasa, y las hace funcionar juntas. El cálculo es del
 * motor (kicad_ai/sim/real.py). Se compila dentro del ejecutable kicad.
 */

#ifndef AI_BENCH_FRAME_H
#define AI_BENCH_FRAME_H

#include "ai_engine.h"
#include "ai_bench_view.h"

#include <memory>
#include <set>

#include <wx/bmpbndl.h>
#include <wx/frame.h>

class wxBoxSizer;
class wxScrolledWindow;
class wxStaticText;

namespace AI_DOCK
{

class BENCH_ROWS;
class CARD;
class FLAT_BUTTON;


/// Abre la mesa del proyecto, o trae al frente la que ya está abierta.
void OpenBench( wxWindow* aParent, const wxString& aProject );

/// El dibujo del botón que la abre.
wxBitmapBundle BenchIcon();


class BENCH_FRAME : public wxFrame
{
public:
    BENCH_FRAME( wxWindow* aParent, const wxString& aProject );
    ~BENCH_FRAME() override;

    const wxString& Project() const { return m_project; }

private:
    // ---- la mesa
    void load();
    void askView( const std::vector<std::string>& aOnly = {} );
    void takeBoard( const nlohmann::json& aEvent );
    void takeThing( const nlohmann::json& aEvent );
    void showMotor( nlohmann::json& aMotor );
    void showEsc( nlohmann::json& aEsc );
    void place( BENCH_ITEM& aItem, nlohmann::json& aData );
    void pushWires();
    void changed( bool aAgain = true );     ///< se guarda enseguida; aAgain, si cambia el circuito
    void save();
    nlohmann::json* find( const std::string& aName );

    // ---- lo que se hace
    void addMotor();
    void addEsc();
    void addThing();
    void addWire( const std::string& aFrom, const std::string& aTo );
    bool joinPhases( const std::string& aFrom, const std::string& aTo );   ///< las otras dos fases, de una vez
    void remove( const std::string& aWhat );
    void turn( const std::string& aName );
    void toggleOff( const std::string& aName );
    void menu( const wxPoint& aAt );

    // ---- la prueba
    void start();
    void stop();
    void pause();
    void send( nlohmann::json aRequest );
    void onEvent( const nlohmann::json& aEvent );
    void updateBar();
    void say( const wxString& aText, bool aBad = false );

    // ---- la columna
    void rows();
    void inspect();     ///< rehace la tarjeta de lo elegido
    void messages();
    void number( wxWindow* aParent, wxSizer* aSizer, const wxString& aLabel, const wxString& aUnit, double aValue,
                 std::function<void( double )> aSet );

    wxString                   m_project;
    std::unique_ptr<AI_ENGINE> m_engine;
    std::shared_ptr<bool>      m_alive;
    nlohmann::json             m_scene;
    std::set<std::string>      m_waiting;       ///< lo que aún se está dibujando

    BENCH_VIEW*       m_view;
    FLAT_BUTTON*      m_play;
    FLAT_BUTTON*      m_stop;
    wxStaticText*     m_status;
    wxScrolledWindow* m_side;
    BENCH_ROWS*       m_rows;
    CARD*             m_card = nullptr;
    wxBoxSizer*       m_cardAt;
    CARD*             m_log;
    wxStaticText*     m_logText;
    CARD*             m_serialCard;
    wxStaticText*     m_serialText;
    wxStaticText*     m_live = nullptr;     ///< lecturas del motor elegido
    wxTimer           m_saving;
    wxTimer           m_again;      ///< vuelve a probar con los cables o motores nuevos

    bool                     m_running = false;
    bool                     m_paused = false;
    int                      m_run = 0;
    double                   m_rate = 0, m_now = 0, m_air = -1;
    std::map<std::string, nlohmann::json> m_readings;
    std::set<std::string>                 m_held;       ///< motores con el eje sujeto
    std::map<std::string, double>         m_rest;       ///< cómo está cada pulsador sin pisar
    std::vector<std::string> m_warnings;
    std::vector<std::string> m_serial;
    std::vector<std::string> m_damage;
};

} // namespace AI_DOCK

#endif // AI_BENCH_FRAME_H
