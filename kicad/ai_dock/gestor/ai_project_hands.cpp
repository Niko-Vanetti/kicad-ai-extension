/*
 * KiCad AI - paneles nativos de IA para KiCad
 * Copyright (C) 2026 Niko Vanetti y colaboradores
 * SPDX-License-Identifier: GPL-3.0-or-later
 */

/**
 * @file ai_project_hands.cpp
 * Las manos de la IA en la ventana principal: crea y abre proyectos con las mismas funciones que
 * los menús de KiCad y pasa el encargo al chat del editor. Se compila dentro del ejecutable kicad.
 */

#include "ai_canvas_ops.h"
#include "ai_opening.h"
#include "ai_chat_panel.h"
#include "ai_dock.h"
#include "ai_dock_logic.h"
#include "ai_fab_page.h"
#include "ai_result_view.h"

#include <file_history.h>
#include <kicad_manager_frame.h>
#include <kiway.h>
#include <mail_type.h>
#include <kiway_player.h>
#include <paths.h>
#include <project.h>
#include <tool/tool_manager.h>
#include <tools/kicad_manager_actions.h>
#include <tools/kicad_manager_control.h>
#include <wildcards_and_files_ext.h>

#include <wx/dir.h>
#include <wx/filename.h>
#include <wx/log.h>

namespace AI_DOCK
{

namespace
{

using nlohmann::json;


struct PROJECT_ERROR
{
    wxString text;
    bool     elsewhere = false;     ///< ya se fue a la ventana que lo tiene: no hay nada que avisar
};


std::string U( const wxString& aText )
{
    return std::string( aText.ToUTF8() );
}


wxString Arg( const json& aOrder, const char* aKey )
{
    auto     it = aOrder.find( aKey );
    wxString text = it != aOrder.end() && it->is_string()
                            ? wxString::FromUTF8( it->get<std::string>() ) : wxString();
    return text.Trim( true ).Trim( false );
}


class PROJECT_HANDS
{
public:
    explicit PROJECT_HANDS( KICAD_MANAGER_FRAME* aFrame ) : m_frame( aFrame ) {}

    json Do( const json& aOrder )
    {
        const std::string op = aOrder.value( "op", "" );

        if( op == "finish" )
            return json::object();

        // Se está abriendo un editor: KiCad no admite otra cosa a la vez.
        if( m_frame->GetToolManager()->GetTool<KICAD_MANAGER_CONTROL>()->InShowPlayer() )
            throw PROJECT_ERROR{ T( "KiCad está abriendo un editor. Vuelve a pedirlo enseguida." ) };

        if( op == "project_list" )
            return list();

        if( op == "project_create" )
            return create( Arg( aOrder, "name" ), Arg( aOrder, "folder" ) );

        if( op == "project_open" )
            return open( Arg( aOrder, "project" ) );

        if( op == "project_editor" )
            return editor( Arg( aOrder, "editor" ) == wxS( "board" ), Arg( aOrder, "task" ) );

        if( op == "project_close" )
            return close();

        if( op == "project_file" )
        {
            // La hoja puede ser de otra placa del mismo proyecto, que es otro proyecto de KiCad.
            if( const wxString own = Arg( aOrder, "project" ); !own.IsEmpty() )
                load( wxFileName( own ) );

            return file( Arg( aOrder, "file" ), aOrder.value( "loose", false ) );
        }

        // Para editarlo sin salir del visor del proyecto: abierto, sin ventana delante.
        if( op == "project_edit" )
        {
            load( wxFileName( Arg( aOrder, "project" ) ) );
            const bool    board = aOrder.value( "board", false );
            KIWAY_PLAYER* ready = m_frame->Kiway().Player( board ? FRAME_PCB_EDITOR : FRAME_SCH, false );

            if( !ready || !ready->IsShown() )
            {
                const OPENING show( m_frame, board, wxFileName( m_frame->GetProjectFileName() ).GetName() );
                openQuiet( board );
            }

            return json::object();
        }

        if( op == "project_reuse" )
            return reuse( Arg( aOrder, "file" ) );

        throw PROJECT_ERROR{ T( "Eso se hace en el editor de esquemas o de placas." ) };
    }

private:
    json project() const
    {
        wxFileName fn( m_frame->GetProjectFileName() );
        json       out = { { "name", U( fn.GetName() ) }, { "folder", U( fn.GetPath() ) } };

        fn.SetExt( FILEEXT::KiCadSchematicFileExtension );
        out["schematic"] = fn.FileExists() ? U( fn.GetFullPath() ) : "";
        fn.SetExt( FILEEXT::KiCadPcbFileExtension );
        out["board"] = fn.FileExists() ? U( fn.GetFullPath() ) : "";
        return out;
    }

    /// Los últimos que abrió la persona y siguen en su sitio.
    std::vector<wxString> recent() const
    {
        std::vector<wxString> out;
        FILE_HISTORY&         history = m_frame->GetFileHistory();

        for( size_t i = 0; i < history.GetCount(); ++i )
        {
            if( wxString path = history.GetHistoryFile( i ); wxFileName::FileExists( path ) )
                out.push_back( path );
        }

        return out;
    }

    json list() const
    {
        json out = { { "new_projects_folder", U( PATHS::GetDefaultUserProjectsPath() ) },
                     { "recent", json::array() } };

        out["open"] = m_frame->IsProjectActive() ? project() : json();

        for( const wxString& path : recent() )
            out["recent"].push_back( U( path ) );

        return out;
    }

    void load( const wxFileName& aProject )
    {
        if( m_frame->IsProjectActive() && wxFileName( m_frame->GetProjectFileName() ).SameAs( aProject ) )
            return;

        if( !m_frame->LoadProject( aProject ) )
        {
            if( m_frame->WasOpenElsewhere() )
            {
                throw PROJECT_ERROR{ wxString::Format( T( "«%s» ya está abierto en otra ventana de KiCad: se trabaja ahí." ),
                                                       aProject.GetName() ),
                                     true };
            }

            throw PROJECT_ERROR{ wxString::Format( T( "KiCad no abrió «%s»: la persona lo canceló o el "
                                                      "proyecto está en uso." ),
                                                   aProject.GetName() ) };
        }
    }

    json create( const wxString& aName, const wxString& aFolder )
    {
        const wxString name = wxString::FromUTF8( SafeProjectName( U( aName ) ) );

        if( name.IsEmpty() )
            throw PROJECT_ERROR{ T( "Ese nombre no sirve para una carpeta. Prueba con otro." ) };

        wxFileName fn;
        fn.AssignDir( aFolder.IsEmpty() ? PATHS::GetDefaultUserProjectsPath() : aFolder );

        if( !fn.IsAbsolute() || ( !aFolder.IsEmpty() && !fn.DirExists() ) )
            throw PROJECT_ERROR{ wxString::Format( T( "No existe la carpeta %s." ), aFolder ) };

        fn.AppendDir( name );
        fn.SetName( name );
        fn.SetExt( FILEEXT::ProjectFileExtension );

        wxLogNull noLog;    // los fallos se le cuentan a la IA, no en una ventana

        if( fn.DirExists() )
        {
            wxDir dir( fn.GetPath() );

            if( !dir.IsOpened() || dir.HasFiles() || dir.HasSubDirs() )
            {
                throw PROJECT_ERROR{ wxString::Format( T( "Ya existe %s y no está vacía. Elige otro "
                                                          "nombre, o ábrelo si era ese." ),
                                                       fn.GetPath() ) };
            }
        }
        else if( !fn.Mkdir( wxS_DIR_DEFAULT, wxPATH_MKDIR_FULL ) )
        {
            throw PROJECT_ERROR{ wxString::Format( T( "No se pudo crear la carpeta %s." ),
                                                   fn.GetPath() ) };
        }

        if( !fn.IsDirWritable() )
        {
            throw PROJECT_ERROR{ wxString::Format( T( "No hay permiso para escribir en %s." ),
                                                   fn.GetPath() ) };
        }

        m_frame->CreateNewProject( fn );
        load( fn );
        return project();
    }

    json open( const wxString& aWanted )
    {
        wxFileName found( aWanted );

        if( wxFileName::DirExists( aWanted ) )
        {
            wxString first = wxFindFirstFile( aWanted + wxFILE_SEP_PATH + wxS( "*.kicad_pro" ), wxFILE );
            found = wxFileName( first );
        }

        if( !found.IsAbsolute() || !found.FileExists() )
        {
            // Por su nombre: entre los últimos o en la carpeta de proyectos.
            const wxString name = wxFileName( aWanted ).GetExt() == FILEEXT::ProjectFileExtension
                                          ? wxFileName( aWanted ).GetName() : aWanted;
            found.Clear();

            for( const wxString& path : recent() )
            {
                if( !found.IsOk() && wxFileName( path ).GetName().IsSameAs( name, false ) )
                    found.Assign( path );
            }

            if( const wxString safe = wxString::FromUTF8( SafeProjectName( U( name ) ) );
                !found.IsOk() && !safe.IsEmpty() )
            {
                wxFileName own;
                own.AssignDir( PATHS::GetDefaultUserProjectsPath() );
                own.AppendDir( safe );
                own.SetName( safe );
                own.SetExt( FILEEXT::ProjectFileExtension );

                if( own.FileExists() )
                    found = own;
            }
        }

        if( !found.IsOk() || !found.FileExists() || found.GetExt() != FILEEXT::ProjectFileExtension )
        {
            throw PROJECT_ERROR{ wxString::Format( T( "No encuentro el proyecto «%s». Mira "
                                                      "project_list o pide la ruta." ),
                                                   aWanted ) };
        }

        load( found );
        return project();
    }

    json close()
    {
        if( m_frame->IsProjectActive() && !m_frame->CloseProject( true ) )
            throw PROJECT_ERROR{ T( "El proyecto sigue abierto: no se cerraron sus editores." ) };

        // Windows no suelta una carpeta si es la de trabajo de un programa.
        wxLogNull noLog;
        wxSetWorkingDirectory( wxGetHomeDir() );
        return json::object();
    }

    /// Abre una hoja o una placa del proyecto abierto, como el árbol de archivos de KiCad.
    json file( wxString aFile, bool aLoose )
    {
        TOOL_MANAGER* tools = m_frame->GetToolManager();
        const wxFileName fn( aFile );

        if( fn.GetExt() == FAB_EXT )
        {
            OpenFab( m_frame, aFile, &RESULT_VIEW::Ask );
            return json::object();
        }

        if( !fn.FileExists() )
            throw PROJECT_ERROR{ wxString::Format( T( "Ya no está %s." ), aFile ) };

        if( fn.GetExt() == FILEEXT::KiCadPcbFileExtension )
        {
            if( fn.SameAs( wxFileName( m_frame->PcbFileName() ) ) )
                tools->RunAction( KICAD_MANAGER_ACTIONS::editPCB );
            else
                tools->RunAction<wxString*>( KICAD_MANAGER_ACTIONS::editOtherPCB, &aFile );

            return json::object();
        }

        if( aLoose )     // no cuelga del esquema del proyecto
        {
            tools->RunAction<wxString*>( KICAD_MANAGER_ACTIONS::editOtherSch, &aFile );
            return json::object();
        }

        tools->RunAction( KICAD_MANAGER_ACTIONS::editSchematic );

        if( m_frame->Kiway().Player( FRAME_SCH, false ) )
        {
            std::string packet = aFile.ToStdString();
            m_frame->Kiway().ExpressMail( FRAME_SCH, MAIL_SCH_NAVIGATE_TO_SHEET, packet );
        }

        return json::object();
    }

    /// Un bloque de otro proyecto, ya copiado junto al abierto: queda en el cursor del esquema.
    json reuse( const wxString& aFile )
    {
        wxWindow* chat = editorChat( false );

        wxCommandEvent handOver( wxEVT_MENU, CHAT_REUSE_ID );
        handOver.SetString( aFile );
        chat->GetEventHandler()->ProcessEvent( handOver );

        if( handOver.GetInt() != 1 )
            throw PROJECT_ERROR{ handOver.GetString() };

        return project();
    }

    void openQuiet( bool aBoard )
    {
        KIWAY_PLAYER* player = m_frame->Kiway().Player( aBoard ? FRAME_PCB_EDITOR : FRAME_SCH, true );

        if( !player || player->IsShown() )
            return;

        const wxString file = aBoard ? m_frame->PcbFileName() : m_frame->SchFileName();

        if( !player->OpenProjectFiles( std::vector<wxString>( 1, file ),
                                       wxFileName::FileExists( file ) ? 0 : KICTL_CREATE ) )
        {
            player->Destroy();
            return;
        }

        AI_DOCK::ShowVeiled( player );
    }

    /// Abre el editor y devuelve su chat.
    wxWindow* editorChat( bool aBoard, bool aForTheAi = false )
    {
        if( !m_frame->IsProjectActive() )
            throw PROJECT_ERROR{ T( "No hay ningún proyecto abierto: crea uno o ábrelo antes." ) };

        // Quien solo mira el chat, o está en la pestaña de otro proyecto, no quiere una ventana delante: el editor
        // trabaja minimizado.
        if( aForTheAi && ( CurrentLook() == LOOK::CHAT || !m_frame->IsShown() ) )
        {
            openQuiet( aBoard );
        }
        else
        {
            m_frame->GetToolManager()->RunAction( aBoard ? KICAD_MANAGER_ACTIONS::editPCB
                                                         : KICAD_MANAGER_ACTIONS::editSchematic );
        }

        KIWAY_PLAYER* player = m_frame->Kiway().Player( aBoard ? FRAME_PCB_EDITOR : FRAME_SCH, false );

        if( !player || !player->IsShown() )
            throw PROJECT_ERROR{ T( "El editor no se abrió: KiCad no pudo leer el archivo. No hay nada abierto; "
                                    "díselo a la persona y no sigas como si lo estuviera." ) };

        // Cada editor es una biblioteca aparte con su propio panel: se le habla con un evento.
        wxWindow* chat = wxWindow::FindWindowByName( CHAT_WINDOW_NAME, player );

        if( !chat )
            throw PROJECT_ERROR{ T( "El editor se abrió, pero sin su chat: no pude pasarle el encargo." ) };

        return chat;
    }

    json editor( bool aBoard, const wxString& aTask )
    {
        wxWindow* chat = editorChat( aBoard, !aTask.IsEmpty() );
        json      out = project();

        if( aTask.IsEmpty() )
            return out;

        wxCommandEvent handOver( wxEVT_MENU, CHAT_TASK_ID );
        handOver.SetString( aTask );
        chat->GetEventHandler()->ProcessEvent( handOver );
        out["task"] = handOver.GetInt() == 1 ? "started" : "waiting";
        return out;
    }

    KICAD_MANAGER_FRAME* m_frame;
};


DRAWER MakeProjectHands( EDA_BASE_FRAME* aFrame )
{
    KICAD_MANAGER_FRAME* frame = dynamic_cast<KICAD_MANAGER_FRAME*>( aFrame );

    if( !frame )
        return nullptr;

    auto hands = std::make_shared<PROJECT_HANDS>( frame );

    return [hands]( const json& aOrder ) -> json
    {
        try
        {
            json out = hands->Do( aOrder );
            out["ok"] = true;
            return out;
        }
        catch( const PROJECT_ERROR& err )
        {
            return { { "ok", false }, { "error", U( err.text ) }, { "elsewhere", err.elsewhere } };
        }
        catch( const std::exception& err )
        {
            return { { "ok", false }, { "error", err.what() } };
        }
    };
}


const bool g_registered = RegisterDrawer( MANAGER_NAME, &MakeProjectHands );

} // namespace

} // namespace AI_DOCK
