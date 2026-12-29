/*
 * KiCad AI - paneles nativos de IA para KiCad
 * Copyright (C) 2026 Niko Vanetti y colaboradores
 * SPDX-License-Identifier: GPL-3.0-or-later
 */

#include "ai_part_card.h"
#include "ai_dock_logic.h"
#include "ai_engine.h"
#include "ai_tools_panel.h"

#include <wx/sizer.h>
#include <wx/stattext.h>
#include <wx/utils.h>

namespace AI_DOCK
{

using nlohmann::json;


static wxString W( const std::string& aUtf8 )
{
    return wxString::FromUTF8( aUtf8 );
}


static std::string U( const wxString& aText )
{
    return std::string( aText.ToUTF8() );
}


PART_CARD::PART_CARD( wxWindow* aParent, AI_ENGINE* aEngine, const wxString& aProjectDir ) :
        CARD( aParent, wxEmptyString, aParent->FromDIP( 280 ), 14 ),
        m_engine( aEngine ),
        m_projectDir( aProjectDir ),
        m_alive( std::make_shared<bool>( true ) )
{
    const THEME& theme = THEME::Get();
    m_title = MakeLabel( this, wxEmptyString, theme.Text(), theme.BoldFont().Scaled( 1.25f ) );
    m_from = MakeLabel( this, wxEmptyString, theme.Dim(), theme.SmallFont() );
    m_about = MakeLabel( this, wxEmptyString, theme.Muted(), theme.Font() );
    m_facts = new ROW_LIST( this, wxEmptyString );
    m_facts->SetMinSize( FromDIP( wxSize( 120, 90 ) ) );
    m_askButton = new FLAT_BUTTON( this, wxID_ANY, T( "Preguntar a la IA" ), FLAT_BUTTON::KIND::SECONDARY, ICON::SPARKLE );
    m_datasheet = new FLAT_BUTTON( this, wxID_ANY, T( "Ver datasheet" ), FLAT_BUTTON::KIND::GHOST, ICON::BOOK );
    m_askButton->Hide();

    wxBoxSizer* buttons = new wxBoxSizer( wxHORIZONTAL );
    buttons->Add( m_askButton, 0, wxRIGHT, FromDIP( 6 ) );
    buttons->Add( m_datasheet, 0 );

    wxSizer* all = Body();
    all->Add( m_title, 0, wxEXPAND );
    all->Add( m_from, 0, wxEXPAND | wxTOP, FromDIP( 2 ) );
    all->Add( m_about, 0, wxEXPAND | wxTOP, FromDIP( 8 ) );
    all->Add( m_facts, 1, wxEXPAND | wxTOP, FromDIP( 8 ) );
    all->Add( buttons, 0, wxTOP, FromDIP( 8 ) );

    m_askButton->Bind( wxEVT_BUTTON,
                       [this]( wxCommandEvent& )
                       {
                           COMPONENT_HIT hit;
                           hit.libId = U( m_part.libId );
                           hit.description = U( m_part.description );
                           m_onAsk( W( AskAboutPart( hit ) ) );
                       } );
    m_datasheet->Bind( wxEVT_BUTTON, [this]( wxCommandEvent& ) { wxLaunchDefaultBrowser( m_part.datasheet ); } );
    m_settle.Bind( wxEVT_TIMER, [this]( wxTimerEvent& ) { ask(); } );
    Bind( wxEVT_SIZE,
          [this]( wxSizeEvent& aEvent )
          {
              aEvent.Skip();
              CallAfter( [this]() { show(); } );
          } );
    show();
}


PART_CARD::~PART_CARD()
{
    *m_alive = false;
}


void PART_CARD::SetPart( const PART_INFO& aPart )
{
    if( aPart.libId != m_part.libId )
    {
        m_more = json();
        m_offer = json();

        if( m_engine && !aPart.libId.IsEmpty() )
            m_settle.StartOnce( 300 );
        else
            m_settle.Stop();
    }

    m_part = aPart;
    show();
}


void PART_CARD::SetFootprint( const wxString& aFootprint )
{
    m_part.footprint = aFootprint;
    show();
}


void PART_CARD::SetAsk( std::function<void( const wxString& )> aAsk )
{
    m_onAsk = std::move( aAsk );
    show();
}


void PART_CARD::ask()
{
    auto send = [this]( const char* aCmd, const char* aAnswer, json PART_CARD::* aInto )
    {
        json request = { { "cmd", aCmd }, { "lib_id", U( m_part.libId ) } };

        if( !m_projectDir.IsEmpty() )
            request["project_dir"] = U( m_projectDir );

        m_engine->Request( request,
                           [this, alive = std::weak_ptr<bool>( m_alive ), id = m_part.libId, aAnswer, aInto]( const json& aEvent )
                           {
                               if( alive.expired() || id != m_part.libId || aEvent.value( "type", "" ) != aAnswer )
                                   return;

                               this->*aInto = aEvent;
                               show();
                           } );
    };

    send( "component", "component", &PART_CARD::m_more );
    send( "component_offer", "component_offer", &PART_CARD::m_offer );
}


void PART_CARD::show()
{
    const THEME&   theme = THEME::Get();
    const wxColour none;
    const bool     any = !m_part.libId.IsEmpty();
    const int      wide = ColumnTextWidth( this );

    m_title->SetLabel( any ? m_part.name : T( "Elige una pieza" ) );
    m_from->SetLabel( any ? m_part.lib + ( m_more.is_object() ? T( " · " ) + W( SourceName( m_more.value( "source", "" ) ) ) : wxString() )
                          : wxString() );
    SetWrappedLabel( m_about,
                     !any ? T( "Escribe qué necesitas o abre una categoría. Aquí verás su huella, sus patillas, cómo se simula y cuánto cuesta." )
                     : m_part.description.IsEmpty() ? T( "Su biblioteca no trae descripción." ) : m_part.description, wide );

    std::vector<ROW_LIST::ROW> facts;

    if( any )
    {
        facts.push_back( { none, T( "Huella" ), W( FootprintSummary( U( m_part.footprint ), U( m_part.filters ) ) ), wxEmptyString,
                           m_part.footprint.IsEmpty() } );

        if( m_part.pins )
        {
            facts.push_back( { none, T( "Patillas" ),
                               m_part.units > 1 ? wxString::Format( T( "En %d partes que se colocan por separado" ), m_part.units ) : wxString(),
                               wxString::Format( wxS( "%d" ), m_part.pins ) } );
        }

        if( m_more.is_object() )
        {
            const std::string sim = m_more.value( "sim", "" );
            facts.push_back( { sim.empty() ? theme.Dim() : theme.Ok(), T( "Simulación" ), W( SimStatusText( sim ) ), wxEmptyString, false, true } );
        }

        if( m_offer.is_object() && !m_offer.value( "lcsc", "" ).empty() )
        {
            const long long stock = m_offer.value( "stock", 0LL );
            wxString        text = W( m_offer.value( "mfr", "" ) ) + T( " · " ) + W( m_offer.value( "package", "" ) ) + T( " · " )
                            + ( stock > 0 ? W( GroupThousands( stock ) ) + T( " en stock" ) : T( "sin stock" ) );
            facts.push_back( { stock > 0 ? theme.Ok() : theme.Warn(), T( "En la tienda" ), text, W( m_offer.value( "price", "" ) ), false, true } );
        }
    }

    m_facts->SetRows( std::move( facts ) );
    m_facts->Show( any );
    m_askButton->Show( any && m_onAsk );
    m_datasheet->Show( any && IsWebLink( U( m_part.datasheet ) ) );
    m_datasheet->SetToolTip( m_part.datasheet );
    Layout();
}

} // namespace AI_DOCK
