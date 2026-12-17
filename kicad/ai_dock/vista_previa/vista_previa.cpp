// KiCad AI - vista previa de los paneles sin compilar KiCad
// SPDX-License-Identifier: GPL-3.0-or-later
//
// Abre una ventana con el asistente, un Propiedades de muestra, un lienzo vacío
// y las herramientas, colocados como en KiCad AI. Sirve para revisar el
// aspecto en tema claro y oscuro. Ver compilar.sh.
#include "ai_chat_panel.h"
#include "ai_tools_panel.h"

#include <wx/app.h>
#include <wx/aui/aui.h>
#include <wx/frame.h>
#include <wx/sizer.h>
#include <wx/stattext.h>
#include <wx/timer.h>

using namespace AI_DOCK;

class FRAME : public wxFrame
{
public:
    FRAME( bool aMessages ) : wxFrame( nullptr, wxID_ANY, wxString::FromUTF8( "KiCad AI · vista previa" ), wxDefaultPosition, wxSize( 1600, 900 ) )
    {
        m_mgr.SetManagedWindow( this );
        THEME::Refresh();
        auto* chat = new AI_CHAT_PANEL( this );
        auto* props = new wxPanel( this );
        props->SetBackgroundColour( THEME::Get().Bg1() );
        auto* ps = new wxBoxSizer( wxVERTICAL );
        ps->Add( MakeLabel( props, "Propiedades (de KiCad)", THEME::Get().Text(), THEME::Get().BoldFont() ), 0, wxALL, 10 );
        props->SetSizer( ps );
        auto* canvas = new wxPanel( this );
        canvas->SetBackgroundColour( wxColour( 0, 16, 34 ) );
        auto* tools = new AI_TOOLS_PANEL( this );

        m_mgr.AddPane( chat, wxAuiPaneInfo().Name( "a" ).Left().Layer( 6 ).CaptionVisible( false ).PaneBorder( false ).BestSize( 340, 600 ).MinSize( 260, 200 ) );
        m_mgr.AddPane( props, wxAuiPaneInfo().Name( "p" ).Left().Layer( 5 ).Caption( "Propiedades" ).PaneBorder( false ).BestSize( 260, 600 ).MinSize( 240, 60 ) );
        m_mgr.AddPane( canvas, wxAuiPaneInfo().Name( "c" ).CenterPane() );
        m_mgr.AddPane( tools, wxAuiPaneInfo().Name( "t" ).Bottom().Layer( 4 ).CaptionVisible( false ).PaneBorder( false ).BestSize( 900, 280 ).MinSize( 400, 160 ) );
        m_mgr.Update();

        if( aMessages )
        {
            chat->GetChatView()->Add( { CHAT_MESSAGE::ROLE::USER, wxString::FromUTF8( "Revisa la placa completa y dime todo lo que esté mal." ) } );
            chat->GetChatView()->Add( { CHAT_MESSAGE::ROLE::NOTICE, AI_CHAT_PANEL::EngineNotConnectedNotice() } );
            chat->GetChatView()->Add( { CHAT_MESSAGE::ROLE::ASSISTANT, wxString::FromUTF8( "Así se verá una respuesta de la IA, con varias líneas que se ajustan al ancho del panel sin cortar palabras." ) } );
            tools->GetScope()->SetMessage( AI_TOOLS_PANEL::SimulatorNotConnectedNotice() );
        }
    }
    ~FRAME() override { m_mgr.UnInit(); }
private:
    wxAuiManager m_mgr;
};

class APP : public wxApp
{
public:
    bool OnInit() override
    {
        bool messages = argc > 1 && wxString( argv[1] ) == "mensajes";
        auto* f = new FRAME( messages );
        f->Show();
        return true;
    }
};

wxIMPLEMENT_APP( APP );
