/*
 * KiCad AI - paneles nativos de IA para KiCad
 * Copyright (C) 2026 Niko Vanetti y colaboradores
 * SPDX-License-Identifier: GPL-3.0-or-later
 */

/**
 * @file ai_engine.h
 * El motor de IA en Python (kicad_ai) como proceso hijo del panel. Se arranca
 * la primera vez que el panel lo necesita y se le habla por la entrada y la
 * salida estándar con un objeto JSON por línea (ver kicad_ai/panel_bridge.py).
 * No abre puertos ni ventanas.
 */

#ifndef AI_ENGINE_H
#define AI_ENGINE_H

#include "ai_dock_logic.h"

#include <functional>
#include <map>
#include <string>

#include <json_common.h>   // no <nlohmann/json.hpp>: en Windows kicommon.dll ya exporta esas plantillas

#include <wx/event.h>
#include <wx/string.h>
#include <wx/timer.h>

class wxProcess;
class wxProcessEvent;

namespace AI_DOCK
{

/// Identificador del motor como plugin de la API de KiCad: con él, KiCad crea
/// el entorno de Python con las dependencias de requirements.txt.
inline const wxString ENGINE_PLUGIN_ID = wxS( "org.niko.kicad-ai" );


/// kicad-cli viene junto a los programas de KiCad AI; vacío si no está.
wxString KicadCliPath();


class AI_ENGINE : public wxEvtHandler
{
public:
    /// Recibe cada evento que el motor devuelve para una petición.
    using LISTENER = std::function<void( const nlohmann::json& aEvent )>;

    AI_ENGINE();
    ~AI_ENGINE() override;

    /**
     * Envía una petición al motor y lo arranca si hace falta. El oyente recibe
     * los eventos de esa petición: uno solo, o varios terminados en «done» si
     * la orden es «send» o «sim_live start». Si el motor no arranca o se cierra a medias, recibe
     * un evento «error» (y «done» si la orden era «send»).
     */
    void Request( nlohmann::json aRequest, LISTENER aListener );

    bool IsRunning() const { return m_process != nullptr; }

    /// Carpeta del motor y Python que se usaron o se usarían al arrancar.
    wxString EngineDir() const;
    wxString PythonPath( bool* aIsPluginEnvironment = nullptr ) const;

    /// Aviso de que el motor se cerró solo: al volver a arrancar no recuerda el proveedor.
    void OnClosed( std::function<void()> aListener ) { m_onClosed = std::move( aListener ); }

    /// Cierra el motor (la conversación se pierde).
    void Stop();

private:
    bool start( wxString& aError );
    void onTimer( wxTimerEvent& aEvent );
    void onTerminate( wxProcessEvent& aEvent );
    void readOutput();
    void dispatch( const std::string& aLine );
    void failPending( const wxString& aMessage );
    void write( const nlohmann::json& aRequest );

    /// Escribe lo que quepa en la tubería; el resto sale en el siguiente tic.
    void flush();

    struct PENDING
    {
        LISTENER listener;
        bool     streaming = false;
    };

    wxProcess*             m_process = nullptr;
    long                   m_pid = 0;
    wxTimer                m_timer;
    LINE_BUFFER            m_stdout;
    std::string            m_stderrTail;
    std::string            m_outbox;     ///< lo que aún no cupo en la tubería
    std::map<int, PENDING> m_pending;
    int                    m_nextId = 1;
    int                    m_quiet = 0;  ///< tics seguidos sin que el motor diga nada
    std::function<void()>  m_onClosed;
};

} // namespace AI_DOCK

#endif // AI_ENGINE_H
