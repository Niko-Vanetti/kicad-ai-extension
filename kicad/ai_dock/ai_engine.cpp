/*
 * KiCad AI - paneles nativos de IA para KiCad
 * Copyright (C) 2026 Niko Vanetti y colaboradores
 * SPDX-License-Identifier: GPL-3.0-or-later
 */

#include "ai_engine.h"
#include "ai_dock_theme.h"

#include <algorithm>
#include <vector>

#include <paths.h>
#include <pgm_base.h>
#include <settings/common_settings.h>

#ifdef KICAD_IPC_API
#include <api/api_server.h>
#include <python_manager.h>
#endif

#include <wx/stdpaths.h>
#include <wx/filename.h>
#include <wx/log.h>
#include <wx/process.h>
#include <wx/stream.h>
#include <wx/utils.h>

namespace AI_DOCK
{

namespace
{

/// Lo último que escribió el motor en su salida de errores, para explicar un cierre.
constexpr size_t STDERR_TAIL = 4000;


/// En Windows, KiCad usa pythonw.exe (sin consola). El motor necesita las
/// tuberías de entrada y salida, así que se prefiere python.exe a su lado; la
/// consola se oculta con wxEXEC_HIDE_CONSOLE.
wxString ConsolePython( const wxString& aPath )
{
#ifdef __WINDOWS__
    wxFileName fn( aPath );

    if( fn.GetName().IsSameAs( wxS( "pythonw" ), false ) )
    {
        fn.SetName( wxS( "python" ) );

        if( fn.IsFileExecutable() )
            return fn.GetFullPath();
    }
#endif
    return aPath;
}


wxString FromUtf8( const std::string& aText )
{
    return wxString::FromUTF8( aText.data(), aText.size() );
}

} // namespace


wxString KicadCliPath()
{
    wxFileName exe( wxStandardPaths::Get().GetExecutablePath() );
#ifdef __WINDOWS__
    wxFileName cli( exe.GetPath(), wxS( "kicad-cli.exe" ) );
#else
    wxFileName cli( exe.GetPath(), wxS( "kicad-cli" ) );
#endif
    return cli.FileExists() ? cli.GetFullPath() : wxString();
}


AI_ENGINE::AI_ENGINE() :
        m_timer( this )
{
    Bind( wxEVT_TIMER, &AI_ENGINE::onTimer, this, m_timer.GetId() );
    Bind( wxEVT_END_PROCESS, &AI_ENGINE::onTerminate, this );
}


AI_ENGINE::~AI_ENGINE()
{
    Stop();
}


wxString AI_ENGINE::EngineDir() const
{
    // Para probar el motor desde el repositorio sin instalarlo.
    wxString dir;

    if( wxGetEnv( wxS( "KICAD_AI_MOTOR" ), &dir ) && !dir.IsEmpty() )
        return dir;

    wxFileName fn( PATHS::GetStockPluginsPath(), wxEmptyString );
    fn.AppendDir( ENGINE_PLUGIN_ID );
    return fn.GetPath();
}


wxString AI_ENGINE::PythonPath( bool* aIsPluginEnvironment ) const
{
    if( aIsPluginEnvironment )
        *aIsPluginEnvironment = false;

#ifdef KICAD_IPC_API
    // El entorno que KiCad crea para el plugin trae las dependencias instaladas.
    if( std::optional<wxString> venv = PYTHON_MANAGER::GetVirtualPython( ENGINE_PLUGIN_ID ) )
    {
        if( aIsPluginEnvironment )
            *aIsPluginEnvironment = true;

        return ConsolePython( *venv );
    }

    wxString configured = Pgm().GetCommonSettings()->m_Api.python_interpreter;

    if( !configured.IsEmpty() && wxFileName::IsFileExecutable( configured ) )
        return ConsolePython( configured );

    return ConsolePython( PYTHON_MANAGER::FindPythonInterpreter() );
#else
#ifdef __WINDOWS__
    return wxS( "python.exe" );
#else
    return wxS( "python3" );
#endif
#endif
}


constexpr int SLOW_TICK = 40;       // ms
constexpr int FAST_TICK = 10;
constexpr int QUIET_TICKS = 50;     // sin oír nada en este rato, se vuelve al paso lento


bool AI_ENGINE::start( wxString& aError )
{
    bool     pluginEnv = false;
    wxString python = PythonPath( &pluginEnv );
    wxString engineDir = EngineDir();

    if( python.IsEmpty() )
    {
        aError = T( "No encontré Python. KiCad AI lo necesita para el motor de IA: elige un "
                    "intérprete en Preferencias > Plugins." );
        return false;
    }

    if( !wxFileName::FileExists( engineDir + wxFileName::GetPathSeparator()
                                 + wxS( "kicad_ai" ) + wxFileName::GetPathSeparator()
                                 + wxS( "panel_bridge.py" ) ) )
    {
        aError = wxString::Format( T( "No encontré el motor de IA en %s. Vuelve a instalar KiCad AI." ),
                                   engineDir );
        return false;
    }

    wxExecuteEnv env;
    wxGetEnvMap( &env.env );
    env.cwd = engineDir;
    env.env[wxS( "PYTHONIOENCODING" )] = wxS( "utf-8" );
    env.env[wxS( "PYTHONUTF8" )] = wxS( "1" );
    env.env[wxS( "PYTHONUNBUFFERED" )] = wxS( "1" );
    env.env[wxS( "PYTHONDONTWRITEBYTECODE" )] = wxS( "1" );

#ifdef __WINDOWS__
    wxString systemRoot;
    wxGetEnv( wxS( "SYSTEMROOT" ), &systemRoot );
    env.env[wxS( "SYSTEMROOT" )] = systemRoot;
#endif

#ifdef KICAD_IPC_API
    // Así el motor lee y edita la placa abierta, como cualquier plugin de la API.
    if( Pgm().GetApiServer().Running() )
    {
        env.env[wxS( "KICAD_API_SOCKET" )] = Pgm().GetApiServer().SocketPath();
        env.env[wxS( "KICAD_API_TOKEN" )] = Pgm().GetApiServer().Token();
    }
    else
    {
        env.env.erase( wxS( "KICAD_API_SOCKET" ) );
        env.env.erase( wxS( "KICAD_API_TOKEN" ) );
    }

    if( pluginEnv )
    {
        wxFileName venv( python );
        venv.RemoveLastDir();
        env.env[wxS( "VIRTUAL_ENV" )] = venv.GetPath();
        env.env.erase( wxS( "PYTHONHOME" ) );
        env.env.erase( wxS( "PYTHONPATH" ) );
    }
#endif

    // Cada argumento por separado: la ruta de Python puede llevar espacios.
    const std::vector<std::wstring> args = { python.ToStdWstring(), L"-u", L"-m",
                                             L"kicad_ai.panel_bridge" };
    std::vector<const wchar_t*>     argv;

    for( const std::wstring& arg : args )
        argv.push_back( arg.c_str() );

    argv.push_back( nullptr );

    m_process = new wxProcess( this );
    m_process->Redirect();

    m_stdout.Clear();
    m_outbox.clear();
    m_stderrTail.clear();
    m_pid = wxExecute( argv.data(), wxEXEC_ASYNC | wxEXEC_HIDE_CONSOLE, m_process, &env );

    if( m_pid <= 0 )
    {
        delete m_process;
        m_process = nullptr;
        aError = wxString::Format( T( "No pude arrancar el motor de IA con %s." ), python );
        return false;
    }

    m_timer.Start( SLOW_TICK );
    return true;
}


void AI_ENGINE::Request( nlohmann::json aRequest, LISTENER aListener )
{
    const std::string cmd = aRequest.value( "cmd", "" );
    const bool        streaming = cmd == "send"
                           || ( cmd == "sim_live" && aRequest.value( "action", "" ) == "start" )
                           || ( cmd == "real" && ( aRequest.value( "action", "" ) == "start"
                                                   || aRequest.value( "action", "" ) == "view" ) );

    auto fail = [&]( const wxString& aMessage )
    {
        if( !aListener )
            return;

        aListener( { { "type", "error" }, { "text", std::string( aMessage.ToUTF8() ) } } );

        if( streaming )
            aListener( { { "type", "done" } } );
    };

    if( !m_process )
    {
        wxString error;

        if( !start( error ) )
        {
            fail( error );
            return;
        }
    }

    const int id = m_nextId++;
    aRequest["id"] = id;

    if( aListener )
        m_pending[id] = { std::move( aListener ), streaming };

    // Si el motor se cerró, onTerminate() avisa a quien espera.
    write( aRequest );
}


void AI_ENGINE::write( const nlohmann::json& aRequest )
{
    std::string line = aRequest.dump( -1, ' ', false, nlohmann::json::error_handler_t::replace );
    line += '\n';

    m_outbox += line;
    flush();
}


void AI_ENGINE::flush()
{
    // La tubería no espera: en Windows admite 8 KB y rechaza el resto. Una hoja mediana ocupa
    // más, y si se da por escrita el motor recibe media línea y se queda esperando.
    wxLogNull quiet;
    size_t    done = 0;

    for( int waits = 0; m_process && m_process->GetOutputStream() && done < m_outbox.size(); )
    {
        wxOutputStream* out = m_process->GetOutputStream();
        out->Write( m_outbox.data() + done, std::min<size_t>( m_outbox.size() - done, 4096 ) );

        if( const size_t written = out->LastWrite() )
        {
            done += written;
            waits = 0;          // el motor va leyendo: esperar al próximo tic costaría 40 ms cada 8 KB
        }
        else if( ++waits > 5 )
            break;          // el motor va con retraso: se sigue en el próximo tic
        else
            wxMilliSleep( 1 );
    }

    m_outbox.erase( 0, done );
}


void AI_ENGINE::readOutput()
{
    if( !m_process )
        return;

    std::string       chunk;
    std::vector<char> block( 65536 );

    // Por bloques: Read devuelve lo que haya sin esperar a llenarlo. Letra a letra, una imagen dejaba parada la ventana.
    while( m_process->IsInputAvailable() )
    {
        m_process->GetInputStream()->Read( block.data(), block.size() );
        const size_t got = m_process->GetInputStream()->LastRead();

        if( got == 0 )
            break;

        chunk.append( block.data(), got );
    }

    while( m_process->IsErrorAvailable() )
    {
        m_process->GetErrorStream()->Read( block.data(), block.size() );
        const size_t got = m_process->GetErrorStream()->LastRead();

        if( got == 0 )
            break;

        m_stderrTail.append( block.data(), got );
    }

    if( m_stderrTail.size() > STDERR_TAIL )
        m_stderrTail.erase( 0, m_stderrTail.size() - STDERR_TAIL );

    // Mientras hablan, casi sin espera: un dibujo son cientos de preguntas y respuestas cortas.
    if( !chunk.empty() )
        m_quiet = 0;
    else if( m_quiet < QUIET_TICKS )
        ++m_quiet;

    if( const int tick = m_quiet < QUIET_TICKS ? FAST_TICK : SLOW_TICK; m_timer.IsRunning() && m_timer.GetInterval() != tick )
        m_timer.Start( tick );

    if( chunk.empty() )
        return;

    for( const std::string& line : m_stdout.Feed( chunk ) )
        dispatch( line );
}


void AI_ENGINE::dispatch( const std::string& aLine )
{
    if( aLine.empty() )
        return;

    nlohmann::json event = nlohmann::json::parse( aLine, nullptr, false );

    if( event.is_discarded() || !event.is_object() )
        return;

    if( !event.contains( "id" ) || !event["id"].is_number_integer() )
        return;   // por ejemplo, una petición mal formada: no tiene a quién avisar

    const int id = event["id"].get<int>();
    auto      it = m_pending.find( id );

    if( it == m_pending.end() )
        return;

    // Se copia el oyente: puede lanzar otra petición y cambiar m_pending.
    LISTENER listener = it->second.listener;
    bool     last = !it->second.streaming || event.value( "type", "" ) == "done";

    if( last )
        m_pending.erase( it );

    listener( event );
}


void AI_ENGINE::failPending( const wxString& aMessage )
{
    std::map<int, PENDING> pending;
    pending.swap( m_pending );

    for( auto& [id, item] : pending )
    {
        item.listener( { { "id", id }, { "type", "error" },
                         { "text", std::string( aMessage.ToUTF8() ) } } );

        if( item.streaming )
            item.listener( { { "id", id }, { "type", "done" } } );
    }
}


void AI_ENGINE::onTimer( wxTimerEvent& )
{
    if( !m_outbox.empty() )
        flush();

    readOutput();
}


void AI_ENGINE::onTerminate( wxProcessEvent& aEvent )
{
    readOutput();
    m_timer.Stop();

    wxString detail = FromUtf8( m_stderrTail );
    detail.Trim( true ).Trim( false );

    // La última línea suele ser la que explica el fallo (ModuleNotFoundError...).
    int lastBreak = detail.Find( '\n', true );

    if( lastBreak != wxNOT_FOUND )
        detail = detail.Mid( lastBreak + 1 );

    delete m_process;
    m_process = nullptr;
    m_pid = 0;

    if( m_onClosed )
        m_onClosed();

    wxString message = T( "El motor de IA se cerró." );

    if( !detail.IsEmpty() )
        message += wxS( " " ) + detail;

    failPending( message );
    aEvent.Skip( false );
}


void AI_ENGINE::Stop()
{
    m_timer.Stop();

    if( !m_process )
        return;

    write( { { "cmd", "quit" } } );
    m_process->CloseOutput();

    // Sin esperar: el motor termina al cerrarse su entrada. Detach() evita que
    // wxWidgets avise a este objeto, que puede estar destruyéndose.
    m_process->Detach();
    m_process = nullptr;
    m_pid = 0;
    m_pending.clear();
}

} // namespace AI_DOCK
