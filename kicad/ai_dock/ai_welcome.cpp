/*
 * KiCad AI - paneles nativos de IA para KiCad
 * Copyright (C) 2026 Niko Vanetti y colaboradores
 * SPDX-License-Identifier: GPL-3.0-or-later
 */

#include "ai_welcome.h"
#include "ai_chat_panel.h"
#include "ai_dock.h"
#include "ai_dock_logic.h"
#include "ai_opening.h"

#include <cmath>
#include <memory>

#include <paths.h>

#include <wx/dcbuffer.h>
#include <wx/dirdlg.h>
#include <wx/filename.h>
#include <wx/graphics.h>
#include <wx/msgdlg.h>
#include <wx/time.h>
#include <wx/toplevel.h>

#ifdef __WXMSW__
#include <wx/msw/wrapwin.h>
#endif

namespace AI_DOCK
{

namespace
{

const wxString PAGE_NAME = wxS( "KiCadAI_Welcome" );


std::string GoalKey( const GOAL& aGoal )
{
    return std::string( "uso." ) + aGoal.id;
}

const std::string OLD_GOAL = "uso.profesional";

} // namespace


const std::vector<GOAL>& Goals()
{
    static const std::vector<GOAL> goals = {
        { "aprender", "Aprender", "Aprender", "Te explico cada decisión: qué hace cada pieza, de dónde sale su valor y cómo comprobarlo.",
          "Te explica cada decisión y cada cálculo",
          "«Con 5,1 kΩ el cargador sabe que hay una placa».", ICON::BOOK,
          { "Enséñame cómo funciona un puente H y hagamos uno sencillo", "Quiero entender un regulador de 5 V a 3,3 V diseñándolo",
            "Hagamos mi primera placa con un ESP32, paso a paso", "Explícame para qué sirve cada condensador de una placa" } },
        { "producto", "Producto", "Un producto o trabajo profesional",
          "La placa lista para fabricar, con su costo, sus cálculos y sus márgenes, sin explicarte lo básico.",
          "Lista para fabricar, con costo, cálculos y márgenes",
          "«Placa lista. 4,10 USD por unidad; margen de fase de 61°».", ICON::BOX,
          { "Un sensor de temperatura con Wi-Fi, a batería y barato de fabricar", "Un cargador USB-C para una celda de litio, listo para producir",
            "Un buck de 24 V a 5 V y 3 A con rizo menor de 50 mVpp", "Un nodo CAN aislado con entrada de 9 a 36 V" } },
        { "proyecto", "Proyecto", "Un proyecto mío",
          "Para fabricarla en casa con ácido: una sola capa de cobre siempre que se pueda, piezas fáciles de soldar y los pasos para armarla.",
          "Hecha en casa con ácido: una sola capa",
          "«Todo en una cara. Suelda primero U2 y mide 3,3 V».", ICON::BULB,
          { "Una placa con un ESP32 y un sensor de temperatura", "Un puente H para el motor de 12 V de mi robot",
            "Una lámpara con LED RGB que se maneje desde el teléfono", "Un control remoto con botones y pantalla" } } };
    return goals;
}


int CurrentGoal()
{
    for( size_t i = 0; i < Goals().size(); ++i )
    {
        if( RememberedOpen( GoalKey( Goals()[i] ), false ) )
            return static_cast<int>( i );
    }

    // Quien eligió «Trabajo profesional», que ahora va con el producto.
    return RememberedOpen( OLD_GOAL, false ) ? 1 : -1;
}


void SetCurrentGoal( int aGoal )
{
    if( RememberedOpen( OLD_GOAL, false ) )
        RememberOpen( OLD_GOAL, false );

    for( size_t i = 0; i < Goals().size(); ++i )
        RememberOpen( GoalKey( Goals()[i] ), static_cast<int>( i ) == aGoal );
}


wxString AskProjectsFolder( wxWindow* aParent, const wxString& aNow )
{
    wxFileName start;
    start.AssignDir( aNow );
    start.RemoveLastDir();

    wxDirDialog dialog( wxGetTopLevelParent( aParent ), T( "Dónde guardar tus proyectos: ahí se crea la carpeta «KiCad AI»" ),
                        start.GetPath(), wxDD_DEFAULT_STYLE );
    return dialog.ShowModal() == wxID_OK ? PATHS::ProjectsPathIn( dialog.GetPath() ) : wxString();
}


bool KeepProjectsFolder( wxWindow* aParent, const wxString& aFolder )
{
    if( PATHS::SetUserProjectsPath( aFolder ) )
        return true;

    wxMessageBox( wxString::Format( T( "No se puede escribir en %s. Elige otro sitio." ), aFolder ), T( "Carpeta de proyectos" ),
                  wxOK | wxICON_WARNING, wxGetTopLevelParent( aParent ) );
    return false;
}


std::function<void()> WELCOME_PAGE::OnFolder;


void WELCOME_PAGE::Install( wxWindow* aFrame )
{
    if( CurrentGoal() < 0 )
        aFrame->CallAfter( [aFrame]() { Open( aFrame ); } );
}


void WELCOME_PAGE::Open( wxWindow* aFrame )
{
    if( !wxWindow::FindWindowByName( PAGE_NAME, aFrame ) )
        new WELCOME_PAGE( aFrame );
}


bool WELCOME_PAGE::Over( const wxWindow* aFrame )
{
    const wxWindowList& all = aFrame->GetChildren();
    return std::any_of( all.begin(), all.end(), []( const wxWindow* one ) { return one->GetName() == PAGE_NAME; } );
}


WELCOME_PAGE::WELCOME_PAGE( wxWindow* aFrame ) :
        wxWindow( aFrame, wxID_ANY, wxPoint( 0, 0 ), aFrame->GetClientSize(), wxFULL_REPAINT_ON_RESIZE | wxWANTS_CHARS, PAGE_NAME ),
        m_folder( PATHS::GetDefaultUserProjectsPath() ),
        m_chosen( CurrentGoal() ),
        m_timer( this ),
        m_since( wxGetUTCTimeMillis() )
{
    SetBackgroundStyle( wxBG_STYLE_PAINT );
    Bind( wxEVT_PAINT, [this]( wxPaintEvent& ) { onPaint(); } );
    Bind( wxEVT_KEY_DOWN, &WELCOME_PAGE::onKey, this );
    Bind( wxEVT_TIMER,
          [this]( wxTimerEvent& )
          {
              const wxLongLong now = wxGetUTCTimeMillis();

              // Se ve lo que se eligió antes de irse.
              if( m_leaving != 0 && now - m_leaving > 260 )
                  leave();
              else if( m_leaving == 0 && now - m_since > 1000 )
              {
                  // Ya quieta, solo vigila que nada nuevo (la mesa de la investigación, un visor) le quite sitio.
                  if( m_timer.GetInterval() != 150 )
                      m_timer.Start( 150 );
                  else if( !cover() )
                      return;
              }

              Refresh( false );
          } );

    for( const auto& type : { wxEVT_MOTION, wxEVT_LEFT_UP, wxEVT_LEAVE_WINDOW } )
        Bind( type, &WELCOME_PAGE::onMouse, this );

    // Tapa la ventana entera mientras se elige.
    const wxWeakRef<WELCOME_PAGE> alive( this );
    aFrame->Bind( wxEVT_SIZE,
                  [alive, aFrame]( wxSizeEvent& e )
                  {
                      e.Skip();

                      if( alive )
                      {
                          alive->cover();
                      }
                  } );
    cover();
    SetFocus();
    m_timer.Start( 15 );
}


bool WELCOME_PAGE::cover()
{
    bool moved = false;

    // Sin esto los paneles de al lado pintarían encima.
    for( wxWindow* other : GetParent()->GetChildren() )
    {
        if( other->IsTopLevel() )
            continue;

#ifdef __WXMSW__
        const HWND     window = static_cast<HWND>( other->GetHandle() );
        const LONG_PTR style = ::GetWindowLongPtr( window, GWL_STYLE );

        if( !( style & WS_CLIPSIBLINGS ) )
        {
            ::SetWindowLongPtr( window, GWL_STYLE, style | WS_CLIPSIBLINGS );
            moved = true;
        }
#else
        other->SetWindowStyleFlag( other->GetWindowStyleFlag() | wxCLIP_SIBLINGS );
#endif
    }

    if( const wxRect all( wxPoint( 0, 0 ), GetParent()->GetClientSize() ); GetRect() != all )
    {
        SetSize( all );
        moved = true;
    }

#ifdef __WXMSW__
    for( HWND above = ::GetWindow( static_cast<HWND>( GetHandle() ), GW_HWNDPREV ); above && !moved; above = ::GetWindow( above, GW_HWNDPREV ) )
        moved = ::IsWindowVisible( above );

    if( !moved )
        return false;
#endif

    Raise();
    return moved;
}


void WELCOME_PAGE::onPaint()
{
    wxAutoBufferedPaintDC dc( this );
    const THEME&          theme = THEME::Get();
    const wxSize          size = GetClientSize();
    dc.SetBackground( wxBrush( theme.Bg0() ) );
    dc.Clear();
    m_cards.clear();
    std::unique_ptr<wxGraphicsContext> gc( wxGraphicsContext::Create( dc ) );

    if( !gc )
        return;

    // Todo a la medida de la ventana: en una pequeña encoge.
    const double k = std::clamp( std::min( size.x / 860.0, size.y / 560.0 ), 0.3, static_cast<double>( FromDIP( 100 ) ) / 100 );
    auto         u = [k]( double aValue ) { return static_cast<int>( std::lround( aValue * k ) ); };
    auto         font = [&]( double aSize, bool aBold )
    {
        wxFont out = theme.Font();
        out.SetPixelSize( wxSize( 0, std::max( 8, u( aSize ) ) ) );
        out.SetWeight( aBold ? wxFONTWEIGHT_SEMIBOLD : wxFONTWEIGHT_NORMAL );
        return out;
    };

    // Cada cosa sube y aparece un poco después que la de encima.
    const double since = ( wxGetUTCTimeMillis() - m_since ).ToDouble();
    auto         in = [since]( int aStep )
    {
        const double t = std::clamp( ( since - 70 * aStep ) / 380, 0.0, 1.0 );
        return 1 - std::pow( 1 - t, 3 );
    };
    auto tint = [&]( const wxColour& aColour, double aIn, const wxColour& aBack )
    {
        auto mix = [aIn]( int aTo, int aFrom ) { return static_cast<unsigned char>( aFrom + ( aTo - aFrom ) * aIn ); };
        return wxColour( mix( aColour.Red(), aBack.Red() ), mix( aColour.Green(), aBack.Green() ), mix( aColour.Blue(), aBack.Blue() ) );
    };

    const wxFont title = font( 28, true ), name = font( 17, true ), plain = font( 14, false ), small = font( 13, false );
    const int    count = static_cast<int>( Goals().size() ), wide = u( 264 ), tall = u( 250 ), gap = u( 14 );
    const int    left = ( size.x - count * wide - ( count - 1 ) * gap ) / 2;
    double       y = std::max( 0, ( size.y - u( 48 + 44 + 30 + 34 + 66 ) - tall ) / 2 );

    auto centred = [&]( const wxString& aText, const wxFont& aFont, const wxColour& aColour, int aStep )
    {
        double w = 0, h = 0;
        gc->SetFont( aFont, tint( aColour, in( aStep ), theme.Bg0() ) );
        gc->GetTextExtent( aText, &w, &h );
        gc->DrawText( aText, ( size.x - w ) / 2, y + ( 1 - in( aStep ) ) * u( 14 ) );
        y += h;
    };

    const double mark = u( 38 );
    DrawIcon( gc.get(), ICON::TRACE, wxRect2DDouble( ( size.x - mark ) / 2, y + ( 1 - in( 0 ) ) * u( 14 ), mark, mark ),
              tint( theme.Text(), in( 0 ), theme.Bg0() ) );
    y += mark + u( 12 );
    centred( T( "¿Para qué vas a usar KiCad AI?" ), title, theme.Text(), 0 );
    y += u( 6 );
    centred( T( "Trace PCB habla y diseña según lo que elijas." ), plain, theme.Muted(), 1 );
    y += u( 28 );

    auto measure = [&]( const std::string& aText )
    {
        double w = 0;
        gc->GetTextExtent( wxString::FromUTF8( aText ), &w, nullptr );
        return static_cast<int>( w );
    };

    for( int i = 0; i < static_cast<int>( Goals().size() ); ++i )
    {
        const GOAL&  goal = Goals()[i];
        const double here = in( 2 + i );
        const wxRect box( left + i * ( wide + gap ), static_cast<int>( y ), wide, tall );
        const bool   on = i == m_chosen, over = i == m_hover;
        const wxColour back = tint( on || over ? theme.Bg2() : theme.Bg1(), here, theme.Bg0() );
        m_cards.push_back( box );
        gc->PushState();
        gc->Translate( 0, ( 1 - here ) * u( 18 ) );
        FillRoundRect( gc.get(), Rect2D( box ), u( 14 ), back, tint( on ? theme.Accent() : over ? theme.Dim() : theme.Line(), here, theme.Bg0() ) );

        const double tile = u( 40 ), pad = u( 18 );
        const wxColour glow = tint( theme.Accent(), 0.2 * here, back );
        FillRoundRect( gc.get(), wxRect2DDouble( box.x + pad, box.y + pad, tile, tile ), u( 10 ), on ? tint( theme.Accent(), here, back ) : glow );
        DrawIcon( gc.get(), goal.icon, wxRect2DDouble( box.x + pad + tile * 0.24, box.y + pad + tile * 0.24, tile * 0.52, tile * 0.52 ),
                  tint( on ? theme.OnAccent() : theme.Accent().ChangeLightness( 135 ), here, back ) );

        double h = 0;
        gc->SetFont( name, tint( theme.Text(), here, back ) );
        gc->GetTextExtent( T( goal.title ), nullptr, &h );

        // Uno largo, en dos líneas al lado del icono.
        const std::vector<std::string> heading = WrapText( goal.title, wide - static_cast<int>( 2 * pad + tile ) - u( 12 ), measure );
        double                         at = box.y + pad + ( tile - h * heading.size() ) / 2;

        for( const std::string& line : heading )
        {
            gc->DrawText( wxString::FromUTF8( line ), box.x + pad + tile + u( 12 ), at );
            at += h;
        }

        at = box.y + pad + tile + u( 13 );
        auto   paragraph = [&]( const char* aText, const wxFont& aFont, const wxColour& aColour )
        {
            gc->SetFont( aFont, tint( aColour, here, back ) );
            gc->GetTextExtent( wxS( "Ág" ), nullptr, &h );

            for( const std::string& line : WrapText( aText, box.width - 2 * static_cast<int>( pad ), measure ) )
            {
                gc->DrawText( wxString::FromUTF8( line ), box.x + pad, at );
                at += h;
            }
        };
        paragraph( goal.about, plain, theme.Muted() );
        gc->SetFont( small, theme.Dim() );
        gc->GetTextExtent( wxS( "Ág" ), nullptr, &h );
        at = std::max( at + u( 5 ), box.y + tall - pad - h * WrapText( goal.sample, wide - 2 * static_cast<int>( pad ), measure ).size() );
        paragraph( goal.sample, small, theme.Dim() );
        gc->PopState();
    }

    y += tall + u( 20 );

    // Dónde quedan los proyectos: un botón ancho, con lo que hace al final.
    {
        const int      last = static_cast<int>( Goals().size() );
        const bool     over = m_hover == last;
        const double   here = in( 5 ), pad = u( 16 ), icon = u( 18 );
        const wxRect   box( left, static_cast<int>( y ), size.x - 2 * left, u( 46 ) );
        const wxColour back = tint( over ? theme.Bg2() : theme.Bg1(), here, theme.Bg0() );
        const wxString lead = T( "Tus proyectos se guardan en" ), action = T( "Cambiar" );
        double         w = 0, h = 0, wide_action = 0;
        m_cards.push_back( box );
        FillRoundRect( gc.get(), Rect2D( box ), u( 12 ), back, tint( over ? theme.Dim() : theme.Line(), here, theme.Bg0() ) );
        DrawIcon( gc.get(), ICON::FOLDER, wxRect2DDouble( box.x + pad, box.y + ( box.height - icon ) / 2, icon, icon ),
                  tint( theme.Muted(), here, back ) );

        gc->SetFont( plain, tint( theme.Accent().ChangeLightness( 135 ), here, back ) );
        gc->GetTextExtent( action, &wide_action, &h );
        const double line = box.y + ( box.height - h ) / 2;
        gc->DrawText( action, box.GetRight() - pad - wide_action, line );

        gc->SetFont( plain, tint( theme.Muted(), here, back ) );
        gc->GetTextExtent( lead, &w, nullptr );
        double at = box.x + pad + icon + u( 10 );
        gc->DrawText( lead, at, line );
        at += w + u( 7 );

        // De una ruta larga importa el final.
        gc->SetFont( font( 14, true ), tint( theme.Text(), here, back ) );
        const double room = box.GetRight() - pad - wide_action - u( 14 ) - at;
        wxString     path = m_folder;
        gc->GetTextExtent( path, &w, nullptr );

        while( w > room && path.length() > 4 )
        {
            path = wxString::FromUTF8( "…" ) + path.Mid( path.StartsWith( wxString::FromUTF8( "…" ) ) ? 2 : 1 );
            gc->GetTextExtent( path, &w, nullptr );
        }

        gc->DrawText( path, at, line );
        y += box.height + u( 16 );
    }

    centred( T( "Se cambia cuando quieras, debajo del chat." ), small, theme.Dim(), 6 );
}


void WELCOME_PAGE::point( int aCard )
{
    if( aCard == m_hover || m_leaving != 0 )
        return;

    m_hover = aCard;
    SetCursor( aCard >= 0 ? wxCursor( wxCURSOR_HAND ) : wxNullCursor );
    Refresh( false );
}


void WELCOME_PAGE::onMouse( wxMouseEvent& aEvent )
{
    int over = -1;

    for( size_t i = 0; !aEvent.Leaving() && i < m_cards.size(); ++i )
    {
        if( m_cards[i].Contains( aEvent.GetPosition() ) )
            over = static_cast<int>( i );
    }

    point( over );

    if( over >= 0 && aEvent.LeftUp() )
        choose( over );
}


void WELCOME_PAGE::onKey( wxKeyEvent& aEvent )
{
    const int goals = static_cast<int>( Goals().size() ), count = goals + 1, key = aEvent.GetKeyCode();

    if( key >= '1' && key < '1' + goals )
        choose( key - '1' );
    else if( key == WXK_LEFT || key == WXK_RIGHT )
        point( m_hover < 0 ? 0 : ( m_hover + ( key == WXK_RIGHT ? 1 : count - 1 ) ) % count );
    else if( ( key == WXK_RETURN || key == WXK_SPACE ) && m_hover >= 0 )
        choose( m_hover );
    else if( key == WXK_ESCAPE && CurrentGoal() >= 0 )
        leave();
}


void WELCOME_PAGE::choose( int aCard )
{
    if( m_leaving != 0 )
        return;

    if( aCard == static_cast<int>( Goals().size() ) )
    {
        changeFolder();
        return;
    }

    if( CurrentGoal() < 0 )
    {
        if( !KeepProjectsFolder( this, m_folder ) )
            return;

        if( OnFolder )
            OnFolder();
    }

    m_chosen = aCard;
    SetCurrentGoal( aCard );
    m_leaving = wxGetUTCTimeMillis();
    m_timer.Start( 15 );
    Refresh( false );
}


void WELCOME_PAGE::ChooseFolder( wxWindow* aParent )
{
    const wxString folder = AskProjectsFolder( aParent, PATHS::GetDefaultUserProjectsPath() );

    if( !folder.IsEmpty() && KeepProjectsFolder( aParent, folder ) && OnFolder )
        OnFolder();
}


void WELCOME_PAGE::changeFolder()
{
    const wxString folder = AskProjectsFolder( this, m_folder );

    // La primera vez se crea al terminar de elegir, no antes.
    if( folder.IsEmpty() || ( CurrentGoal() >= 0 && !KeepProjectsFolder( this, folder ) ) )
        return;

    m_folder = folder;
    Refresh( false );

    if( CurrentGoal() >= 0 && OnFolder )
        OnFolder();
}


void WELCOME_PAGE::leave()
{
    m_timer.Stop();

    if( auto* chat = dynamic_cast<AI_CHAT_PANEL*>( wxWindow::FindWindowByName( CHAT_WINDOW_NAME, GetParent() ) ) )
        chat->Renew();

    // Se funde con lo que había debajo.
    auto fade = std::make_shared<std::unique_ptr<FADE>>();

    if( auto* top = wxDynamicCast( wxGetTopLevelParent( this ), wxTopLevelWindow ) )
        *fade = std::make_unique<FADE>( top, GetScreenRect() );

    wxWindow* frame = GetParent();
    Hide();
    frame->Refresh();
    frame->Update();
    frame->CallAfter( [fade]() { fade->reset(); } );
    CallAfter( [this]() { Destroy(); } );
}

} // namespace AI_DOCK
