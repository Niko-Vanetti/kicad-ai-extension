/*
 * KiCad AI - paneles nativos de IA para KiCad
 * Copyright (C) 2026 Niko Vanetti y colaboradores
 * SPDX-License-Identifier: GPL-3.0-or-later
 */

#include "ai_tools_panel.h"
#include "ai_dock_logic.h"

#include <memory>

#include <wx/dcbuffer.h>
#include <wx/menu.h>
#include <wx/simplebook.h>
#include <wx/sizer.h>
#include <wx/stattext.h>

namespace AI_DOCK
{

namespace
{

wxStaticText* MakeWrappedText( wxWindow* aParent, const wxString& aText, int aWidth )
{
    wxStaticText* text = MakeLabel( aParent, aText, THEME::Get().Muted(), THEME::Get().Font() );
    text->Wrap( aWidth );
    return text;
}


/// Columna con título de sección y un texto mientras está vacía.
wxPanel* MakeColumn( wxWindow* aParent, const wxString& aTitle, const wxString& aEmpty, int aWidth,
                     FLAT_BUTTON** aAction = nullptr, const wxString& aActionLabel = wxEmptyString )
{
    const THEME& theme = THEME::Get();
    wxPanel*     col = new wxPanel( aParent );
    col->SetBackgroundColour( theme.Bg0() );

    wxBoxSizer* head = new wxBoxSizer( wxHORIZONTAL );
    head->Add( MakeSectionLabel( col, aTitle ), 0, wxALIGN_CENTER_VERTICAL );
    head->AddStretchSpacer();

    if( aAction )
    {
        *aAction = new FLAT_BUTTON( col, wxID_ANY, aActionLabel, FLAT_BUTTON::KIND::GHOST );
        head->Add( *aAction, 0, wxALIGN_CENTER_VERTICAL );
    }

    wxBoxSizer* vs = new wxBoxSizer( wxVERTICAL );
    vs->Add( head, 0, wxEXPAND | wxBOTTOM, col->FromDIP( 6 ) );
    vs->Add( MakeWrappedText( col, aEmpty, aWidth - col->FromDIP( 8 ) ), 0, wxEXPAND );
    vs->AddStretchSpacer();
    col->SetSizer( vs );
    col->SetMinSize( wxSize( aWidth, -1 ) );
    return col;
}

} // namespace


// ------------------------------------------------------------------- SCOPE_VIEW

SCOPE_VIEW::SCOPE_VIEW( wxWindow* aParent ) :
        wxWindow( aParent, wxID_ANY, wxDefaultPosition, wxDefaultSize,
                  wxBORDER_NONE | wxFULL_REPAINT_ON_RESIZE ),
        m_title( T( "Osciloscopio" ) ),
        m_message( T( "Coloca una sonda para ver su señal" ) )
{
    SetBackgroundStyle( wxBG_STYLE_PAINT );
    SetMinSize( FromDIP( wxSize( 240, 120 ) ) );
    Bind( wxEVT_PAINT, &SCOPE_VIEW::onPaint, this );
}


void SCOPE_VIEW::SetTitle( const wxString& aTitle )
{
    m_title = aTitle;
    Refresh();
}


void SCOPE_VIEW::SetMessage( const wxString& aMessage )
{
    m_message = aMessage;
    Refresh();
}


void SCOPE_VIEW::onPaint( wxPaintEvent& )
{
    wxAutoBufferedPaintDC dc( this );
    const THEME&          theme = THEME::Get();

    dc.SetBackground( wxBrush( GetParent()->GetBackgroundColour() ) );
    dc.Clear();

    std::unique_ptr<wxGraphicsContext> gc( wxGraphicsContext::Create( dc ) );

    if( !gc )
        return;

    const wxSize size = GetClientSize();
    // La pantalla siempre es oscura, como un osciloscopio de verdad.
    const wxColour screen = theme.Palette().dark ? theme.Bg1().ChangeLightness( 70 )
                                                 : wxColour( 0x16, 0x18, 0x1B );
    const wxColour grid( 0x2A, 0x2F, 0x36 );

    FillRoundRect( gc.get(), wxRect2DDouble( 0, 0, size.x, size.y ), FromDIP( 6 ), screen,
                   theme.Line() );

    const int titleH = FromDIP( 28 );
    const int pad = FromDIP( 12 );
    wxRect    plot( pad, titleH, size.x - 2 * pad, size.y - titleH - pad );

    wxFont title = theme.BoldFont();
    gc->SetFont( title, wxColour( 0x9B, 0x9B, 0xA0 ) );
    gc->DrawText( m_title, pad, FromDIP( 7 ) );

    if( plot.width > 20 && plot.height > 20 )
    {
        gc->SetPen( wxPen( grid, 1 ) );

        for( int i = 0; i <= 10; ++i )
        {
            double x = plot.x + plot.width * i / 10.0;
            gc->StrokeLine( x, plot.y, x, plot.GetBottom() );
        }

        for( int i = 0; i <= 8; ++i )
        {
            double y = plot.y + plot.height * i / 8.0;
            gc->StrokeLine( plot.x, y, plot.GetRight(), y );
        }

        // Ejes centrales un poco más marcados.
        gc->SetPen( wxPen( grid.ChangeLightness( 130 ), 1 ) );
        gc->StrokeLine( plot.x, plot.y + plot.height / 2.0, plot.GetRight(),
                        plot.y + plot.height / 2.0 );
        gc->StrokeLine( plot.x + plot.width / 2.0, plot.y, plot.x + plot.width / 2.0,
                        plot.GetBottom() );
    }

    if( !m_message.IsEmpty() )
    {
        wxClientDC mdc( this );
        mdc.SetFont( theme.Font() );

        auto measure = [&mdc]( const std::string& aLine )
        {
            return mdc.GetTextExtent( wxString::FromUTF8( aLine ) ).x;
        };

        std::vector<std::string> lines = WrapText( std::string( m_message.ToUTF8() ),
                                                   std::max( 40, plot.width - FromDIP( 40 ) ),
                                                   measure );
        const int lineH = mdc.GetCharHeight() + FromDIP( 3 );
        int       blockH = static_cast<int>( lines.size() ) * lineH;
        int       blockW = 0;

        for( const std::string& line : lines )
            blockW = std::max( blockW, measure( line ) );

        wxRect box( ( size.x - blockW ) / 2 - FromDIP( 12 ),
                    plot.y + ( plot.height - blockH ) / 2 - FromDIP( 8 ), blockW + FromDIP( 24 ),
                    blockH + FromDIP( 16 ) );
        FillRoundRect( gc.get(), wxRect2DDouble( box.x, box.y, box.width, box.height ),
                       FromDIP( 6 ), screen );

        gc->SetFont( theme.Font(), wxColour( 0xB4, 0xB4, 0xBA ) );
        int y = box.y + FromDIP( 8 );

        for( const std::string& line : lines )
        {
            wxString text = wxString::FromUTF8( line );
            gc->DrawText( text, ( size.x - mdc.GetTextExtent( text ).x ) / 2.0, y );
            y += lineH;
        }
    }
}


// --------------------------------------------------------------- AI_TOOLS_PANEL

wxString AI_TOOLS_PANEL::SimulatorNotConnectedNotice()
{
    return T( "El simulador se conecta a este panel en la fase 5 de KiCad AI." );
}


const std::vector<wxString>& AI_TOOLS_PANEL::Analyses()
{
    static const std::vector<wxString> analyses = {
        T( "Transitorio · 0 a 5 ms" ),
        T( "Punto de operación" ),
        T( "Barrido de CA" ),
        T( "Barrido de CC" ),
    };

    return analyses;
}


AI_TOOLS_PANEL::AI_TOOLS_PANEL( wxWindow* aParent ) :
        wxPanel( aParent, wxID_ANY, wxDefaultPosition, wxDefaultSize,
                 wxBORDER_NONE | wxTAB_TRAVERSAL )
{
    const THEME& theme = THEME::Get();
    SetBackgroundColour( theme.Bg0() );
    SetForegroundColour( theme.Text() );
    SetFont( theme.Font() );

    // Fila de arriba: pestañas a la izquierda, controles del simulador a la derecha.
    wxPanel* bar = new wxPanel( this );
    bar->SetBackgroundColour( theme.Bg1() );

    m_tabs = new TAB_STRIP( bar, wxID_ANY,
                            { T( "Simulación" ), T( "Componentes" ), T( "Fabricación" ),
                              T( "Firmware" ), T( "Módulos" ) },
                            TAB_STRIP::STYLE::TABS );

    FLAT_BUTTON* simulate = new FLAT_BUTTON( bar, wxID_ANY, T( "Simular" ),
                                             FLAT_BUTTON::KIND::PRIMARY, ICON::PLAY );
    simulate->SetToolTip( T( "Simular el circuito" ) );

    auto makeIconButton = [&]( ICON aIcon, const wxString& aTip )
    {
        FLAT_BUTTON* btn = new FLAT_BUTTON( bar, wxID_ANY, wxEmptyString, FLAT_BUTTON::KIND::GHOST,
                                            aIcon );
        btn->SetSquare( FromDIP( 28 ) );
        btn->SetToolTip( aTip );
        btn->Enable( false );
        return btn;
    };

    FLAT_BUTTON* pause = makeIconButton( ICON::PAUSE, T( "Pausar" ) );
    FLAT_BUTTON* step = makeIconButton( ICON::STEP, T( "Avanzar un paso" ) );
    FLAT_BUTTON* reset = makeIconButton( ICON::RESET, T( "Volver al principio" ) );

    m_analysis = new FLAT_BUTTON( bar, wxID_ANY, Analyses().front(), FLAT_BUTTON::KIND::SECONDARY,
                                  ICON::NONE, ICON::CHEVRON_DOWN );
    m_analysis->SetToolTip( T( "Tipo de análisis" ) );

    m_view = new TAB_STRIP( bar, wxID_ANY,
                            { T( "Voltaje" ), T( "Corriente" ), T( "Lógica" ), T( "Cobre" ) },
                            TAB_STRIP::STYLE::SEGMENTS );
    m_view->SetToolTip( T( "Qué se ve sobre el lienzo durante la simulación" ) );

    m_simToolbar = new wxBoxSizer( wxHORIZONTAL );
    m_simToolbar->Add( simulate, 0, wxALIGN_CENTER_VERTICAL | wxRIGHT, FromDIP( 8 ) );
    m_simToolbar->Add( pause, 0, wxALIGN_CENTER_VERTICAL );
    m_simToolbar->Add( step, 0, wxALIGN_CENTER_VERTICAL );
    m_simToolbar->Add( reset, 0, wxALIGN_CENTER_VERTICAL | wxRIGHT, FromDIP( 10 ) );
    m_simToolbar->Add( m_analysis, 0, wxALIGN_CENTER_VERTICAL | wxRIGHT, FromDIP( 10 ) );
    m_simToolbar->Add( m_view, 0, wxALIGN_CENTER_VERTICAL );

    wxBoxSizer* bs = new wxBoxSizer( wxHORIZONTAL );
    bs->Add( m_tabs, 0, wxALIGN_BOTTOM | wxLEFT, FromDIP( 8 ) );
    bs->AddStretchSpacer();
    bs->Add( m_simToolbar, 0, wxALIGN_CENTER_VERTICAL | wxRIGHT, FromDIP( 10 ) );

    m_bar = bar;
    m_optional = { m_view, m_analysis, reset, step, pause };

    wxBoxSizer* bv = new wxBoxSizer( wxVERTICAL );
    bv->Add( bs, 1, wxEXPAND | wxTOP, FromDIP( 4 ) );
    bar->SetSizer( bv );

    m_book = new wxSimplebook( this );
    m_book->SetBackgroundColour( theme.Bg0() );
    m_book->AddPage( buildSimulationPage( m_book ), T( "Simulación" ) );
    m_book->AddPage( buildEmptyPage( m_book, T( "Componentes" ),
                                     T( "Aquí buscarás piezas en tus bibliotecas de KiCad, en las "
                                        "de extensiones y en la base comunitaria de modelos." ) ),
                     T( "Componentes" ) );
    m_book->AddPage( buildEmptyPage( m_book, T( "Fabricación" ),
                                     T( "Aquí saldrán la lista de materiales y los archivos para "
                                        "JLCPCB, con stock y sustitutos." ) ),
                     T( "Fabricación" ) );
    m_book->AddPage( buildEmptyPage( m_book, T( "Firmware" ),
                                     T( "Aquí compilarás el firmware y lo subirás por la conexión "
                                        "real de tu placa: USB, UART o JTAG." ) ),
                     T( "Firmware" ) );
    m_book->AddPage( buildEmptyPage( m_book, T( "Módulos" ),
                                     T( "Aquí acoplarás módulos, como un ESC, con los agujeros de "
                                        "su datasheet." ) ),
                     T( "Módulos" ) );

    wxWindow* line = new wxWindow( this, wxID_ANY, wxDefaultPosition, wxSize( -1, 1 ) );
    line->SetBackgroundColour( theme.Line() );
    line->SetMinSize( wxSize( -1, 1 ) );

    wxBoxSizer* top = new wxBoxSizer( wxVERTICAL );
    top->Add( bar, 0, wxEXPAND );
    top->Add( line, 0, wxEXPAND );
    top->Add( m_book, 1, wxEXPAND );
    SetSizer( top );

    m_tabs->Bind( wxEVT_CHOICE, [this]( wxCommandEvent& aEvent ) { SetPage( aEvent.GetInt() ); } );
    m_analysis->Bind( wxEVT_BUTTON, &AI_TOOLS_PANEL::onAnalysisMenu, this );
    bar->Bind( wxEVT_SIZE,
               [this]( wxSizeEvent& aEvent )
               {
                   aEvent.Skip();
                   CallAfter( [this]() { fitToolbar(); } );
               } );
    simulate->Bind( wxEVT_BUTTON,
                    [this]( wxCommandEvent& )
                    {
                        m_scope->SetMessage( SimulatorNotConnectedNotice() );
                    } );
}


wxWindow* AI_TOOLS_PANEL::buildSimulationPage( wxWindow* aParent )
{
    const THEME& theme = THEME::Get();
    wxPanel*     page = new wxPanel( aParent );
    page->SetBackgroundColour( theme.Bg0() );

    FLAT_BUTTON* addProbe = nullptr;
    wxPanel*     probes = MakeColumn( page, T( "Sondas" ),
                                      T( "Sin sondas. Elige una red en el esquema o en la placa "
                                         "y añade una sonda." ),
                                      FromDIP( 210 ), &addProbe, T( "+ Añadir" ) );
    addProbe->SetToolTip( T( "Las sondas llegan con el simulador" ) );
    addProbe->Bind( wxEVT_BUTTON,
                    [this]( wxCommandEvent& )
                    {
                        m_scope->SetMessage( SimulatorNotConnectedNotice() );
                    } );

    m_scope = new SCOPE_VIEW( page );

    wxPanel* readings = MakeColumn( page, T( "Lecturas" ),
                                    T( "Sin lecturas todavía. Aquí salen el multímetro, la "
                                       "frecuencia y los avisos de cada sonda." ),
                                    FromDIP( 250 ) );

    wxBoxSizer* hs = new wxBoxSizer( wxHORIZONTAL );
    hs->Add( probes, 0, wxEXPAND | wxRIGHT, FromDIP( 12 ) );
    hs->Add( m_scope, 1, wxEXPAND | wxRIGHT, FromDIP( 12 ) );
    hs->Add( readings, 0, wxEXPAND );

    wxBoxSizer* vs = new wxBoxSizer( wxVERTICAL );
    vs->Add( hs, 1, wxEXPAND | wxALL, FromDIP( 12 ) );
    page->SetSizer( vs );

    // Si el panel es estrecho, el osciloscopio manda: primero se ocultan las
    // lecturas y después las sondas, para que la señal nunca quede aplastada.
    page->Bind( wxEVT_SIZE,
                [this, page, probes, readings]( wxSizeEvent& aEvent )
                {
                    aEvent.Skip();
                    const int gap = FromDIP( 12 );
                    const int required = probes->GetMinSize().x + gap + FromDIP( 380 ) + gap
                                         + readings->GetMinSize().x + 2 * gap;
                    const int hide = CountItemsToHide( aEvent.GetSize().x, required,
                                                       { readings->GetMinSize().x + gap,
                                                         probes->GetMinSize().x + gap } );
                    const bool showReadings = hide < 1;
                    const bool showProbes = hide < 2;

                    if( readings->IsShown() != showReadings || probes->IsShown() != showProbes )
                    {
                        readings->Show( showReadings );
                        probes->Show( showProbes );
                        page->CallAfter( [page]() { page->Layout(); } );
                    }
                } );

    return page;
}


wxWindow* AI_TOOLS_PANEL::buildEmptyPage( wxWindow* aParent, const wxString& aTitle,
                                          const wxString& aText )
{
    const THEME& theme = THEME::Get();
    wxPanel*     page = new wxPanel( aParent );
    page->SetBackgroundColour( theme.Bg0() );

    wxBoxSizer* vs = new wxBoxSizer( wxVERTICAL );
    vs->AddStretchSpacer();
    vs->Add( MakeLabel( page, aTitle, theme.Text(), theme.BoldFont() ), 0, wxALIGN_CENTER_HORIZONTAL );
    vs->Add( MakeWrappedText( page, aText, FromDIP( 420 ) ), 0,
             wxALIGN_CENTER_HORIZONTAL | wxTOP, FromDIP( 6 ) );
    vs->Add( MakeLabel( page, T( "Llega en una fase siguiente de KiCad AI." ), theme.Dim(),
                        theme.SmallFont() ),
             0, wxALIGN_CENTER_HORIZONTAL | wxTOP, FromDIP( 8 ) );
    vs->AddStretchSpacer();
    page->SetSizer( vs );
    return page;
}


void AI_TOOLS_PANEL::SetPage( int aPage )
{
    if( aPage < 0 || aPage >= PAGE_COUNT )
        return;

    m_tabs->SetSelection( aPage );
    m_book->SetSelection( aPage );

    // Los controles del simulador solo tienen sentido en su pestaña.
    m_simToolbar->ShowItems( aPage == SIMULATION );
    fitToolbar();
    Layout();
}


void AI_TOOLS_PANEL::fitToolbar()
{
    if( !m_bar || GetPage() != SIMULATION )
    {
        if( m_bar )
            m_bar->Layout();

        return;
    }

    for( wxWindow* w : m_optional )
        w->Show();

    std::vector<int> widths;

    for( wxWindow* w : m_optional )
    {
        int margin = 0;

        if( wxSizerItem* item = m_simToolbar->GetItem( w ) )
            margin = item->GetBorder();

        widths.push_back( w->GetBestSize().x + margin );
    }

    const int required = m_bar->GetSizer()->CalcMin().x;
    const int hide = CountItemsToHide( m_bar->GetClientSize().x, required, widths );

    for( int i = 0; i < hide; ++i )
        m_optional[i]->Hide();

    m_bar->Layout();
}


int AI_TOOLS_PANEL::GetPage() const
{
    return m_book->GetSelection();
}


void AI_TOOLS_PANEL::onAnalysisMenu( wxCommandEvent& )
{
    wxMenu menu;

    for( size_t i = 0; i < Analyses().size(); ++i )
        menu.AppendRadioItem( static_cast<int>( wxID_HIGHEST + 1 + i ), Analyses()[i] );

    for( size_t i = 0; i < Analyses().size(); ++i )
    {
        if( Analyses()[i] == m_analysis->GetLabel() )
            menu.Check( static_cast<int>( wxID_HIGHEST + 1 + i ), true );
    }

    menu.Bind( wxEVT_MENU,
               [this]( wxCommandEvent& aEvent )
               {
                   size_t idx = static_cast<size_t>( aEvent.GetId() - wxID_HIGHEST - 1 );

                   if( idx < Analyses().size() )
                   {
                       m_analysis->SetLabel( Analyses()[idx] );
                       m_analysis->SetMinSize( m_analysis->GetBestSize() );
                       fitToolbar();
                   }
               } );

    wxWindow* parent = m_analysis->GetParent();
    parent->PopupMenu( &menu, m_analysis->GetPosition() + wxPoint( 0, m_analysis->GetSize().y ) );
}

} // namespace AI_DOCK
