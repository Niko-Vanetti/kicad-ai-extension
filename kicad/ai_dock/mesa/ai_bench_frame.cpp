/*
 * KiCad AI - paneles nativos de IA para KiCad
 * Copyright (C) 2026 Niko Vanetti y colaboradores
 * SPDX-License-Identifier: GPL-3.0-or-later
 */

#include "ai_bench_frame.h"

#include "ai_choice_menu.h"
#include "ai_dock_widgets.h"

#include <wx/dcbuffer.h>
#include <wx/ffile.h>
#include <wx/filedlg.h>
#include <wx/filename.h>
#include <wx/menu.h>
#include <wx/msgdlg.h>
#include <wx/scrolwin.h>
#include <wx/sizer.h>
#include <wx/stattext.h>
#include <wx/stdpaths.h>
#include <wx/textctrl.h>
#include <wx/weakref.h>
#include <wx/wrapsizer.h>

#include <algorithm>

namespace AI_DOCK
{

namespace
{

using nlohmann::json;

wxWeakRef<BENCH_FRAME> g_bench;


std::string U( const wxString& aText )
{
    return std::string( aText.ToUTF8() );
}


wxString W( const std::string& aText )
{
    return wxString::FromUTF8( aText );
}


std::string Text( const json& aFrom, const char* aKey )
{
    auto it = aFrom.find( aKey );
    return it != aFrom.end() && it->is_string() ? it->get<std::string>() : std::string();
}


double Number( const json& aFrom, const char* aKey, double aDefault = 0 )
{
    auto it = aFrom.find( aKey );
    return it != aFrom.end() && it->is_number() ? it->get<double>() : aDefault;
}


/// Con coma y sin ceros de más.
wxString Shown( double aValue )
{
    wxString out = wxString::Format( wxS( "%.4g" ), aValue );
    out.Replace( wxS( "." ), wxS( "," ) );
    return out;
}


wxString Amps( double aAmps )
{
    const double size = std::abs( aAmps );
    return size < 0.9995 ? Shown( std::round( aAmps * 1000 ) ) + wxS( " mA" ) : Shown( std::round( aAmps * 100 ) / 100 ) + wxS( " A" );
}


V3 Position( const json& aData )
{
    const auto at = aData.find( "at" );

    if( at == aData.end() || !at->is_array() || at->size() != 3 )
        return {};

    return { ( *at )[0].get<float>(), ( *at )[1].get<float>(), ( *at )[2].get<float>() };
}


wxString ChannelState( const json& aChannel )
{
    const std::string state = Text( aChannel, "state" );

    return state == "running"   ? Shown( std::round( Number( aChannel, "gas" ) * 100 ) ) + T( " % de acelerador" )
           : state == "ready"   ? T( "Armado, parado" )
           : state == "waiting" ? T( "Sin armar: baja el acelerador" )
           : state == "strange" ? T( "La señal no es de ESC" )
           : state == "off"     ? T( "Sin batería" )
                                : T( "Sin señal" );
}


/// En pocas palabras, para la lista y para el rótulo sobre la mesa.
wxString EscState( const json& aEsc )
{
    if( aEsc.value( "hot", false ) )
        return T( "Se quema" );

    if( !aEsc.value( "on", false ) )
        return T( "Sin batería" );

    const json channels = aEsc.value( "channels", json::array() );
    int        used = 0, running = 0;
    wxString   last;

    for( const json& channel : channels )
    {
        if( !Text( channel, "motor" ).empty() || channels.size() == 1 )
        {
            ++used;
            running += Text( channel, "state" ) == "running";
            last = ChannelState( channel );
        }
    }

    return used == 0 ? T( "Sin motores" ) : used == 1 ? last : wxString::Format( T( "%d de %d en marcha" ), running, used );
}


wxString Cli()
{
    wxFileName exe( wxStandardPaths::Get().GetExecutablePath() );
#ifdef __WINDOWS__
    const wxFileName cli( exe.GetPath(), wxS( "kicad-cli.exe" ) );
#else
    const wxFileName cli( exe.GetPath(), wxS( "kicad-cli" ) );
#endif
    return cli.FileExists() ? cli.GetFullPath() : wxString();
}


std::array<float, 4> LedColor( const std::string& aName )
{
    static const std::map<std::string, uint32_t> colors = { { "red", 0xFF2A1A },    { "green", 0x2BFF55 },  { "blue", 0x2E6BFF },
                                                            { "yellow", 0xFFD21F }, { "orange", 0xFF8A1F }, { "white", 0xF4F8FF } };
    auto it = colors.find( aName );
    return Paint( it != colors.end() ? it->second : 0xFF2A1A );
}


/// Una pieza que no trae modelo 3D: el módulo de radio con su antena, o una caja con su contorno.
void Substitute( BENCH_MESH& aMesh, const json& aPart, float aTop )
{
    const json& box = aPart.at( "box" );
    const bool  radio = Text( aPart, "kind" ) == "radio" && W( Text( aPart, "value" ) ).Lower().Contains( wxS( "nrf24" ) );
    const M4    how = M4::Move( { static_cast<float>( Number( aPart, "x" ) ), aTop, static_cast<float>( Number( aPart, "y" ) ) } )
                   * M4::Turn( static_cast<float>( Number( aPart, "turn" ) ), { 0, 1, 0 } );
    const float x0 = box[0], y0 = box[1], x1 = box[2], y1 = box[3];
    BENCH_MESH  part;

    auto block = [&]( uint32_t aHex, float aShine, const V3& aLow, const V3& aHigh )
    { part.Box( part.Group( Paint( aHex ), aShine ), aLow, aHigh ); };

    if( radio )
    {
        const float high = 9.5f;
        block( 0x1B1D20, 0.2f, { x0 + 1, 0, std::min( y0 + 1, y1 - 6 ) }, { x0 + 6, high, y0 + 11 } );
        block( 0x17181B, 0.35f, { x0, high, y0 }, { x1, high + 1.2f, y1 } );
        block( 0x26282C, 0.3f, { x0 + 9, high + 1.2f, y0 + 4 }, { x0 + 14, high + 2.2f, y0 + 9 } );
        block( 0xC9CCD2, 0.9f, { x0 + 9, high + 1.2f, y0 + 11 }, { x0 + 14, high + 4, y0 + 13.5f } );

        // La antena, un hilo de cobre en zigzag.
        for( int k = 0; k < 5; ++k )
        {
            const float a = y0 + 1.5f + k * ( y1 - y0 - 3 ) / 5, step = ( y1 - y0 - 3 ) / 5;
            block( 0xD9A441, 0.7f, { x1 - 6, high + 1.2f, a }, { x1 - 1, high + 1.35f, a + 0.7f } );
            const float x = k % 2 ? x1 - 6 : x1 - 1.7f;
            block( 0xD9A441, 0.7f, { x, high + 1.2f, a }, { x + 0.7f, high + 1.35f, a + step } );
        }
    }
    else
    {
        const float small = std::min( x1 - x0, y1 - y0 );
        block( 0x2A2C30, 0.3f, { x0 + 0.3f, 0, y0 + 0.3f }, { x1 - 0.3f, std::clamp( small * 0.4f, 0.6f, 6.0f ), y1 - 0.3f } );
    }

    BOX3& own = aMesh.parts[Text( aPart, "ref" )];

    for( const MESH_GROUP& group : part.groups )
    {
        MESH_GROUP& into = aMesh.Group( group.color, group.shine );

        for( uint32_t k : group.index )
        {
            const float* v = &part.points[k * 6];
            const V3     p = how.Point( { v[0], v[1], v[2] } );
            const V3     n = how.Direction( { v[3], v[4], v[5] } );
            into.index.push_back( aMesh.Vertex( p, n ) );
            own.Add( p );
        }
    }
}


/// Por dónde entra el cable en un pin: por la boca del conector si está tumbado; si no, por arriba.
CABLE_END PinEnd( const json& aPart, float aX, float aY, const BOX3& aBox, float aTop )
{
    if( aBox.Empty() )
        return { { aX, aTop + 1, aY }, { 0, 1, 0 } };

    const auto mouth = aPart.find( "mouth" );

    if( mouth == aPart.end() || !mouth->is_array() )
        return { { aX, aBox.high.y, aY }, { 0, 1, 0 } };

    // Por el centro de la boca, que en estas piezas queda en el tercio de abajo.
    const V3    way{ ( *mouth )[0].get<float>(), 0, ( *mouth )[1].get<float>() };
    const float low = std::max( aBox.low.y, aTop );
    const float high = low + ( aBox.high.y - low ) * 0.32f;

    if( std::abs( way.z ) > std::abs( way.x ) )
        return { { aX, high, way.z < 0 ? aBox.low.z : aBox.high.z }, way };

    return { { way.x < 0 ? aBox.low.x : aBox.high.x, high, aY }, way };
}

} // namespace


/// La lista de lo que hay en la mesa: un punto de color, su nombre y una lectura a la derecha.
class BENCH_ROWS : public wxControl
{
public:
    struct ROW
    {
        std::string id;
        wxString    text, detail;
        wxColour    dot;
        bool        faint = false;
    };

    explicit BENCH_ROWS( wxWindow* aParent ) :
            wxControl( aParent, wxID_ANY, wxDefaultPosition, wxDefaultSize, wxBORDER_NONE | wxFULL_REPAINT_ON_RESIZE )
    {
        SetBackgroundStyle( wxBG_STYLE_PAINT );
        Bind( wxEVT_PAINT, &BENCH_ROWS::onPaint, this );
        Bind( wxEVT_MOTION, [this]( wxMouseEvent& e ) { hover( e.GetY() / step() ); } );
        Bind( wxEVT_LEAVE_WINDOW, [this]( wxMouseEvent& ) { hover( -1 ); } );
        Bind( wxEVT_LEFT_UP,
              [this]( wxMouseEvent& e )
              {
                  if( const size_t at = e.GetY() / step(); at < m_rows.size() && OnPick )
                      OnPick( std::string( m_rows[at].id ) );
              } );
    }

    void Set( std::vector<ROW> aRows, const std::string& aChosen )
    {
        const bool resize = aRows.size() != m_rows.size();
        m_rows = std::move( aRows );
        m_chosen = aChosen;

        if( resize )
        {
            SetMinSize( wxSize( FromDIP( 80 ), std::max<int>( 1, static_cast<int>( m_rows.size() ) ) * step() ) );
            InvalidateBestSize();
        }

        Refresh();
    }

    std::function<void( const std::string& )> OnPick;

private:
    int step() const { return FromDIP( 26 ); }

    void hover( int aAt )
    {
        aAt = aAt < static_cast<int>( m_rows.size() ) ? aAt : -1;

        if( aAt != m_hover )
        {
            m_hover = aAt;
            SetCursor( aAt >= 0 ? wxCursor( wxCURSOR_HAND ) : wxNullCursor );
            Refresh();
        }
    }

    void onPaint( wxPaintEvent& )
    {
        wxAutoBufferedPaintDC dc( this );
        const THEME&          theme = THEME::Get();
        dc.SetBackground( wxBrush( GetParent()->GetBackgroundColour() ) );
        dc.Clear();
        std::unique_ptr<wxGraphicsContext> gc( wxGraphicsContext::Create( dc ) );

        if( !gc )
            return;

        const wxSize size = GetClientSize();
        double       y = 0;

        for( size_t k = 0; k < m_rows.size(); ++k, y += step() )
        {
            const ROW&   row = m_rows[k];
            const bool   chosen = row.id == m_chosen;
            const double middle = y + step() / 2.0;

            if( chosen || static_cast<int>( k ) == m_hover )
                FillRoundRect( gc.get(), wxRect2DDouble( 0, y + 1, size.x, step() - 2 ), FromDIP( 6 ), chosen ? theme.Bg3() : theme.Bg2() );

            const double d = FromDIP( 9 );
            gc->SetPen( *wxTRANSPARENT_PEN );
            gc->SetBrush( wxBrush( row.dot ) );
            gc->DrawEllipse( FromDIP( 9 ), middle - d / 2, d, d );

            dc.SetFont( theme.SmallFont() );
            const wxSize detail = dc.GetTextExtent( row.detail );
            gc->SetFont( theme.SmallFont(), theme.Muted() );
            gc->DrawText( row.detail, size.x - detail.x - FromDIP( 8 ), middle - detail.y / 2.0 );

            const wxFont font = chosen ? theme.BoldFont() : theme.Font();
            dc.SetFont( font );
            const wxString text = wxControl::Ellipsize( row.text, dc, wxELLIPSIZE_END,
                                                        std::max( 1, size.x - detail.x - FromDIP( 42 ) ) );
            gc->SetFont( font, row.faint ? theme.Dim() : theme.Text() );
            gc->DrawText( text, FromDIP( 26 ), middle - dc.GetTextExtent( text ).y / 2.0 );
        }
    }

    std::vector<ROW> m_rows;
    std::string      m_chosen;
    int              m_hover = -1;
};


void OpenBench( wxWindow* aParent, const wxString& aProject )
{
    if( g_bench && g_bench->Project() != aProject )
        g_bench->Destroy();

    if( !g_bench || g_bench->IsBeingDeleted() )
        g_bench = new BENCH_FRAME( aParent, aProject );

    if( g_bench->IsIconized() )
        g_bench->Restore();

    g_bench->Show();
    g_bench->Raise();
}


wxBitmapBundle BenchIcon()
{
    // Una placa, su cable y un motor, con los colores de los otros dos botones.
    static const char* svg = R"(<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 48 48">
<rect x="1" y="1" width="46" height="46" rx="8" fill="#20344a"/>
<path d="M5 30 L20 22 L31 28 L16 36.500 Z" fill="#1f8a4c"/><path d="M5 30 L16 36.500 V39 L5 32.500 Z" fill="#146336"/>
<path d="M16 36.500 L31 28 V30.500 L16 39 Z" fill="#0f4e2a"/>
<path d="M14 29 L19 26.300 L23 28.500 L18 31.200 Z" fill="#22252a"/><circle cx="10.500" cy="30" r="1.300" fill="#f29100"/>
<path d="M26 26 C26 12 20 10 27 11" fill="none" stroke="#e6325a" stroke-width="2" stroke-linecap="round"/>
<path d="M28 27 C31 20 24 15 27.500 15.500" fill="none" stroke="#d7dbe2" stroke-width="2" stroke-linecap="round"/>
<rect x="27" y="8" width="11" height="11" rx="2" fill="#c3c8d1"/><rect x="27" y="8" width="3" height="11" rx="1.200" fill="#8c93a0"/>
<rect x="38" y="12.500" width="4" height="2" fill="#8c93a0"/><rect x="40" y="6" width="3.500" height="15" rx="1.700" fill="#1a81c4"/>
</svg>)";
    return wxBitmapBundle::FromSVG( svg, wxSize( 48, 48 ) );
}


// ----------------------------------------------------------------------- la ventana

BENCH_FRAME::BENCH_FRAME( wxWindow* aParent, const wxString& aProject ) :
        wxFrame( aParent, wxID_ANY, T( "Simulación real" ), wxDefaultPosition, wxDefaultSize, wxDEFAULT_FRAME_STYLE ),
        m_project( aProject ),
        m_engine( std::make_unique<AI_ENGINE>() ),
        m_alive( std::make_shared<bool>( true ) ),
        m_scene( json::object() )
{
    THEME::Refresh();
    const THEME& theme = THEME::Get();
    SetBackgroundColour( theme.Well() );
    SetIcons( wxIconBundle( BenchIcon().GetIcon( FromDIP( wxSize( 32, 32 ) ) ) ) );

    wxPanel* all = new wxPanel( this );
    all->SetBackgroundColour( theme.Well() );

    // Arriba, probar y lo que se añade.
    wxPanel* bar = new wxPanel( all );
    bar->SetBackgroundColour( theme.Bg1() );
    m_play = new FLAT_BUTTON( bar, wxID_ANY, T( "Probar" ), FLAT_BUTTON::KIND::PRIMARY, ICON::PLAY );
    m_play->SetToolTip( T( "Poner en marcha todas las placas a la vez (Espacio)" ) );
    m_stop = new FLAT_BUTTON( bar, wxID_ANY, T( "Parar" ), FLAT_BUTTON::KIND::SECONDARY, ICON::STOP );
    m_status = new wxStaticText( bar, wxID_ANY, wxEmptyString, wxDefaultPosition, wxDefaultSize, wxST_ELLIPSIZE_END );
    m_status->SetFont( theme.SmallFont() );
    m_status->SetForegroundColour( theme.Muted() );
    m_status->SetMinSize( wxSize( FromDIP( 60 ), -1 ) );
    FLAT_BUTTON* motor = new FLAT_BUTTON( bar, wxID_ANY, T( "Motor" ), FLAT_BUTTON::KIND::SECONDARY );
    FLAT_BUTTON* esc = new FLAT_BUTTON( bar, wxID_ANY, T( "ESC" ), FLAT_BUTTON::KIND::SECONDARY );
    esc->SetToolTip( T( "Lo que mueve un motor brushless: va entre la batería y sus tres cables." ) );
    motor->SetToolTip( T( "Añadir un motor a la mesa" ) );
    FLAT_BUTTON* thing = new FLAT_BUTTON( bar, wxID_ANY, T( "Módulo o carcasa" ), FLAT_BUTTON::KIND::SECONDARY );
    thing->SetToolTip( T( "Añadir un modelo 3D: STEP, STL, WRL o GLB" ) );
    FLAT_BUTTON* fit = new FLAT_BUTTON( bar, wxID_ANY, T( "Encuadrar" ), FLAT_BUTTON::KIND::GHOST );
    fit->SetToolTip( T( "Que se vea todo (F)" ) );

    wxBoxSizer* top = new wxBoxSizer( wxHORIZONTAL );
    top->Add( m_play, 0, wxALIGN_CENTER_VERTICAL );
    top->Add( m_stop, 0, wxALIGN_CENTER_VERTICAL | wxLEFT, FromDIP( 6 ) );
    top->Add( m_status, 1, wxALIGN_CENTER_VERTICAL | wxLEFT | wxRIGHT, FromDIP( 12 ) );
    top->Add( motor, 0, wxALIGN_CENTER_VERTICAL );
    top->Add( esc, 0, wxALIGN_CENTER_VERTICAL | wxLEFT, FromDIP( 6 ) );
    top->Add( thing, 0, wxALIGN_CENTER_VERTICAL | wxLEFT, FromDIP( 6 ) );
    top->Add( fit, 0, wxALIGN_CENTER_VERTICAL | wxLEFT, FromDIP( 6 ) );
    wxBoxSizer* barAll = new wxBoxSizer( wxVERTICAL );
    barAll->Add( top, 1, wxEXPAND | wxALL, FromDIP( 8 ) );
    bar->SetSizer( barAll );

    m_view = new BENCH_VIEW( all );

    // A la derecha, lo que hay y los datos de lo elegido.
    m_side = new wxScrolledWindow( all, wxID_ANY, wxDefaultPosition, FromDIP( wxSize( 290, -1 ) ), wxVSCROLL | wxBORDER_NONE );
    m_side->SetBackgroundColour( theme.Well() );
    m_side->SetMinSize( FromDIP( wxSize( 290, -1 ) ) );
    m_side->SetScrollRate( 0, FromDIP( 10 ) );
    CARD* list = new CARD( m_side, T( "En la mesa" ), FromDIP( 200 ), 8 );
    m_rows = new BENCH_ROWS( list );
    list->Body()->Add( m_rows, 0, wxEXPAND );
    m_cardAt = new wxBoxSizer( wxVERTICAL );
    m_log = new CARD( m_side, T( "Avisos" ), FromDIP( 200 ) );
    m_logText = MakeLabel( m_log, wxEmptyString, theme.Muted(), theme.SmallFont() );
    m_log->Body()->Add( m_logText, 0, wxEXPAND );
    m_serialCard = new CARD( m_side, T( "Monitor serie" ), FromDIP( 200 ) );
    m_serialText = MakeLabel( m_serialCard, wxEmptyString, theme.Text(), theme.SmallFont() );
    m_serialCard->Body()->Add( m_serialText, 0, wxEXPAND );
    m_log->Hide();
    m_serialCard->Hide();
    wxBoxSizer* side = new wxBoxSizer( wxVERTICAL );
    side->Add( list, 0, wxEXPAND | wxLEFT | wxRIGHT | wxTOP, FromDIP( CARD_GAP ) );
    side->Add( m_cardAt, 0, wxEXPAND );
    side->Add( m_log, 0, wxEXPAND | wxLEFT | wxRIGHT | wxTOP, FromDIP( CARD_GAP ) );
    side->Add( m_serialCard, 0, wxEXPAND | wxLEFT | wxRIGHT | wxTOP, FromDIP( CARD_GAP ) );
    side->AddSpacer( FromDIP( CARD_GAP ) );
    m_side->SetSizer( side );

    wxBoxSizer* middle = new wxBoxSizer( wxHORIZONTAL );
    middle->Add( m_view, 1, wxEXPAND );
    middle->Add( m_side, 0, wxEXPAND );
    wxBoxSizer* page = new wxBoxSizer( wxVERTICAL );
    page->Add( bar, 0, wxEXPAND );
    page->Add( middle, 1, wxEXPAND );
    all->SetSizer( page );
    wxBoxSizer* outer = new wxBoxSizer( wxVERTICAL );
    outer->Add( all, 1, wxEXPAND );
    SetSizer( outer );
    SetMinSize( FromDIP( wxSize( 720, 460 ) ) );
    SetSize( FromDIP( wxSize( 1180, 740 ) ) );
    CentreOnParent();

    m_play->Bind( wxEVT_BUTTON, [this]( wxCommandEvent& ) { m_running ? pause() : start(); } );
    m_stop->Bind( wxEVT_BUTTON, [this]( wxCommandEvent& ) { stop(); } );
    motor->Bind( wxEVT_BUTTON, [this]( wxCommandEvent& ) { addMotor(); } );
    esc->Bind( wxEVT_BUTTON, [this]( wxCommandEvent& ) { addEsc(); } );
    thing->Bind( wxEVT_BUTTON, [this]( wxCommandEvent& ) { addThing(); } );
    fit->Bind( wxEVT_BUTTON, [this]( wxCommandEvent& ) { m_view->Fit(); } );

    m_rows->OnPick = [this]( const std::string& aId ) { m_view->Select( aId ); };
    m_view->OnSelect = [this]() { rows(); CallAfter( [this]() { inspect(); } ); };
    m_view->OnMoved = [this]( const std::string& aName, const V3& aAt )
    {
        if( json* data = find( aName ) )
        {
            ( *data )["at"] = { aAt.x, aAt.y, aAt.z };
            changed( false );
        }
    };
    m_view->OnWire = [this]( const std::string& aFrom, const std::string& aTo ) { addWire( aFrom, aTo ); };
    m_view->OnFail = [this]( const wxString& aText ) { say( aText, true ); };
    m_view->OnMenu = [this]( const wxPoint& aAt ) { menu( aAt ); };
    m_view->OnPress = [this]( const std::string& aBoard, const std::string& aRef, bool aDown )
    {
        const auto   it = m_rest.find( aBoard + "|" + aRef );
        const double rest = it != m_rest.end() ? it->second : 0;
        send( { { "action", "set" }, { "board", aBoard }, { "control", aRef },
                { "change", { { "value", aDown ? 1 - rest : rest } } } } );
    };
    m_view->OnKey = [this]( int aKey )
    {
        if( aKey == WXK_DELETE )
            remove( m_view->Selected() );
        else if( aKey == WXK_SPACE )
            m_running ? pause() : start();
        else
            turn( m_view->Selected() );
    };

    m_saving.SetOwner( this );
    Bind( wxEVT_TIMER, [this]( wxTimerEvent& ) { save(); }, m_saving.GetId() );
    m_again.SetOwner( this );
    Bind( wxEVT_TIMER,
          [this]( wxTimerEvent& )
          {
              if( m_running )
              {
                  stop();
                  start();
              }
          },
          m_again.GetId() );
    Bind( wxEVT_CLOSE_WINDOW,
          [this]( wxCloseEvent& )
          {
              if( m_saving.IsRunning() )
                  save();

              Destroy();
          } );

    updateBar();
    m_view->SetFocus();
    load();
}


BENCH_FRAME::~BENCH_FRAME()
{
    *m_alive = false;
    m_saving.Stop();
    m_again.Stop();
    m_view->OnSelect = nullptr;
    m_engine->Stop();
}


void BENCH_FRAME::say( const wxString& aText, bool aBad )
{
    m_status->SetForegroundColour( aBad ? THEME::Get().Error() : THEME::Get().Muted() );
    m_status->SetLabel( aText );
    m_status->SetToolTip( aText );
}


void BENCH_FRAME::send( json aRequest )
{
    aRequest["cmd"] = "real";
    aRequest["project"] = U( m_project );
    m_engine->Request( std::move( aRequest ),
                       [this, alive = m_alive]( const json& aEvent )
                       {
                           if( *alive && Text( aEvent, "type" ) == "error" )
                               say( W( Text( aEvent, "text" ) ), true );
                       } );
}


// ----------------------------------------------------------------------- la mesa

json* BENCH_FRAME::find( const std::string& aName )
{
    for( const auto& [list, key] : { std::pair( "boards", "name" ), std::pair( "motors", "ref" ), std::pair( "escs", "ref" ), std::pair( "things", "name" ) } )
    {
        if( !m_scene.contains( list ) )
            continue;

        for( json& item : m_scene[list] )
        {
            if( Text( item, key ) == aName )
                return &item;
        }
    }

    return nullptr;
}


void BENCH_FRAME::load()
{
    say( T( "Trayendo las placas…" ) );
    m_engine->Request( { { "cmd", "real" }, { "action", "scene" }, { "project", U( m_project ) } },
                       [this, alive = m_alive]( const json& aEvent )
                       {
                           if( !*alive )
                               return;

                           if( Text( aEvent, "type" ) == "error" )
                           {
                               say( W( Text( aEvent, "text" ) ), true );
                               return;
                           }

                           m_scene = aEvent;

                           for( const char* key : { "id", "type" } )
                               m_scene.erase( key );

                           for( const char* key : { "boards", "motors", "escs", "wires", "things" } )
                           {
                               if( !m_scene.contains( key ) )
                                   m_scene[key] = json::array();
                           }

                           rows();
                           inspect();
                           askView();
                       } );
}


void BENCH_FRAME::askView( const std::vector<std::string>& aOnly )
{
    json request = { { "cmd", "real" }, { "action", "view" }, { "project", U( m_project ) }, { "scene", m_scene } };

    if( const wxString cli = Cli(); !cli.IsEmpty() )
        request["kicad_cli"] = U( cli );

    if( !aOnly.empty() )
        request["only"] = aOnly;

    for( const char* list : { "boards", "things" } )
    {
        for( const json& item : m_scene[list] )
        {
            if( aOnly.empty() || std::find( aOnly.begin(), aOnly.end(), Text( item, "name" ) ) != aOnly.end() )
                m_waiting.insert( Text( item, "name" ) );
        }
    }

    m_engine->Request( request,
                       [this, alive = m_alive]( const json& aEvent )
                       {
                           if( !*alive )
                               return;

                           const std::string type = Text( aEvent, "type" );

                           try
                           {
                               if( type == "real_board" )
                                   takeBoard( aEvent );
                               else if( type == "real_thing" )
                                   takeThing( aEvent );
                           }
                           catch( const std::exception& err )
                           {
                               m_warnings.push_back( Text( aEvent, "name" ) + ": " + err.what() );
                               messages();
                           }

                           m_waiting.erase( Text( aEvent, "name" ) );

                           if( type == "error" )
                           {
                               say( W( Text( aEvent, "text" ) ), true );
                           }
                           else if( type == "done" )
                           {
                               m_waiting.clear();

                               // Los motores van delante de las placas: se colocan cuando ya se sabe dónde acaban.
                               for( json& motor : m_scene["motors"] )
                               {
                                   if( !m_view->Item( Text( motor, "ref" ) ) )
                                       showMotor( motor );
                               }

                               for( json& esc : m_scene["escs"] )
                               {
                                   if( !m_view->Item( Text( esc, "ref" ) ) )
                                       showEsc( esc );
                               }

                               pushWires();
                               m_view->Fit();
                           }

                           updateBar();
                           rows();
                       } );
}


/// Le busca sitio a lo que no lo tiene: las placas en fila y los motores y módulos, delante.
void BENCH_FRAME::place( BENCH_ITEM& aItem, json& aData )
{
    aItem.turn = static_cast<float>( Number( aData, "turn" ) );
    aItem.lay = static_cast<int>( Number( aData, "lay" ) );

    if( aData.contains( "at" ) )
    {
        aItem.at = Position( aData );
        return;
    }

    BOX3 taken, front;

    for( const char* list : { "boards", "motors", "escs", "things" } )
    {
        for( const json& other : m_scene[list] )
        {
            const std::string name = Text( other, other.contains( "ref" ) ? "ref" : "name" );

            if( const BENCH_ITEM* there = m_view->Item( name ); there && name != aItem.name )
            {
                const BOX3 box = there->box.Moved( there->Place() );
                ( there->kind == BENCH_ITEM::KIND::BOARD ? taken : front ).Add( box );
            }
        }
    }

    const V3 size = aItem.box.Size();

    if( aItem.kind == BENCH_ITEM::KIND::BOARD )
    {
        aItem.at = taken.Empty() ? V3{} : V3{ taken.high.x + 45 + size.x / 2, 0, 0 };
    }
    else
    {
        aItem.at.z = ( taken.Empty() ? 0 : taken.high.z + 45 ) + size.z / 2;
        aItem.at.x = front.Empty() ? ( taken.Empty() ? 0 : taken.Center().x ) : front.high.x + 25 + size.x / 2;
    }

    aData["at"] = { aItem.at.x, aItem.at.y, aItem.at.z };
    changed( false );
}


void BENCH_FRAME::takeBoard( const json& aEvent )
{
    const std::string name = Text( aEvent, "name" ), file = Text( aEvent, "glb" );
    json*             data = find( name );

    if( !data )
        return;

    if( file.empty() )
    {
        ( *data )["_note"] = Text( aEvent, "note" );
        return;
    }

    wxFFile    in( W( file ), wxS( "rb" ) );
    BENCH_ITEM item;
    std::string bytes;

    if( !in.IsOpened() )
        throw std::runtime_error( "no se pudo leer su modelo 3D." );

    bytes.resize( in.Length() );

    if( in.Read( bytes.data(), bytes.size() ) != bytes.size() )
        throw std::runtime_error( "no se pudo leer su modelo 3D." );

    std::set<std::string> lights;

    for( const json& part : aEvent.at( "parts" ) )
    {
        if( Text( part, "kind" ) == "led" )
            lights.insert( Text( part, "ref" ) );
    }

    item.mesh = LoadGlb<json>( bytes, lights );
    std::string().swap( bytes );

    // La cara de arriba de la placa, donde apoyan las piezas: lo que no es de ninguna es la placa.
    BOX3 board = item.mesh.parts.count( "" ) ? item.mesh.parts[""] : item.mesh.all;
    const float top = board.high.y;

    for( const json& part : aEvent.at( "parts" ) )
    {
        if( !part.value( "model", true ) && !part.value( "dnp", false ) && !part.value( "bottom", false ) )
            Substitute( item.mesh, part, top );
    }

    const std::string label = Text( *data, "label" ).empty() ? name : Text( *data, "label" );

    for( const json& part : aEvent.at( "parts" ) )
    {
        const std::string kind = Text( part, "kind" ), ref = Text( part, "ref" );
        const auto        own = item.mesh.parts.find( ref );
        const BOX3        box = own != item.mesh.parts.end() ? own->second : BOX3{};

        if( kind == "connector" )
        {
            for( const json& pad : part.at( "pads" ) )
            {
                BENCH_PIN pin;
                pin.id = name + ":" + ref + "." + Text( pad, "n" );
                pin.net = Text( pad, "net" );
                pin.label = ref + " · " + ( pin.net.empty() ? "pin " + Text( pad, "n" ) : U( W( pin.net ).AfterLast( '/' ) ) );
                pin.end = PinEnd( part, static_cast<float>( Number( pad, "x" ) ), static_cast<float>( Number( pad, "y" ) ), box, top );
                item.pins.push_back( pin );
            }
        }
        else if( !kind.empty() && !box.Empty() )
        {
            BENCH_SPOT spot;
            spot.kind = kind == "led" ? BENCH_SPOT::KIND::LED : kind == "switch" ? BENCH_SPOT::KIND::SWITCH : BENCH_SPOT::KIND::RADIO;
            spot.ref = ref;
            spot.box = box;
            spot.color = LedColor( Text( part, "color" ) );
            item.spots.push_back( spot );
        }
    }

    // El que habla por radio es el módulo; si no hay, el propio chip.
    std::stable_sort( item.spots.begin(), item.spots.end(),
                      []( const BENCH_SPOT& a, const BENCH_SPOT& b ) { return a.box.high.y > b.box.high.y; } );
    item.kind = BENCH_ITEM::KIND::BOARD;
    item.name = name;
    item.label = label;
    item.off = data->value( "off", false );
    item.box = item.mesh.all;
    item.parts = item.mesh.parts;
    place( item, *data );
    m_view->SetItem( std::move( item ) );
}


void BENCH_FRAME::takeThing( const json& aEvent )
{
    const std::string name = Text( aEvent, "name" ), file = Text( aEvent, "glb" );
    json*             data = find( name );

    if( !data )
        return;

    if( file.empty() )
    {
        ( *data )["_note"] = Text( aEvent, "note" );
        say( W( Text( aEvent, "note" ) ), true );
        return;
    }

    wxFFile     in( W( file ), wxS( "rb" ) );
    std::string bytes;

    if( in.IsOpened() )
        bytes.resize( in.Length() );

    if( bytes.empty() || in.Read( bytes.data(), bytes.size() ) != bytes.size() )
        throw std::runtime_error( "no se pudo leer su modelo 3D." );

    BENCH_ITEM item;
    item.mesh = LoadGlb<json>( bytes );
    item.kind = BENCH_ITEM::KIND::THING;
    item.name = item.label = name;
    item.box = item.mesh.all;
    item.clear = data->value( "clear", false );
    place( item, *data );
    m_view->SetItem( std::move( item ) );
}


void BENCH_FRAME::showMotor( json& aMotor )
{
    const bool  brushless = Text( aMotor, "kind" ) == "bldc";
    MOTOR_MODEL model = MakeMotor( brushless, MotorScale( Number( aMotor, "volts", 6 ), Number( aMotor, "stall", 1.5 ) ) );
    BENCH_ITEM  item;
    item.kind = BENCH_ITEM::KIND::MOTOR;
    item.name = Text( aMotor, "ref" );
    item.label = Text( aMotor, "name" ).empty() ? item.name : Text( aMotor, "name" );
    item.box = model.body.all;
    item.box.Add( model.rotor.all );
    item.mesh = std::move( model.body );
    item.rotor = std::move( model.rotor );
    item.axis = model.axis;
    item.hub = model.hub;

    for( size_t k = 0; k < model.ends.size(); ++k )
    {
        BENCH_PIN pin;
        pin.id = item.name + "." + std::to_string( k + 1 );
        pin.label = item.label + ( brushless ? " · fase " + std::string( 1, static_cast<char>( 'A' + k ) ) : k ? " · −" : " · +" );
        pin.end = model.ends[k];
        item.pins.push_back( pin );
    }

    place( item, aMotor );
    m_view->SetItem( std::move( item ) );
}


void BENCH_FRAME::showEsc( json& aEsc )
{
    const int   outputs = static_cast<int>( Number( aEsc, "outputs", 1 ) );
    MOTOR_MODEL model = MakeEsc( outputs );
    BENCH_ITEM  item;
    item.kind = BENCH_ITEM::KIND::ESC;
    item.name = Text( aEsc, "ref" );
    item.label = Text( aEsc, "name" ).empty() ? item.name : Text( aEsc, "name" );
    item.box = model.body.all;
    item.mesh = std::move( model.body );
    const std::vector<std::string> pins = EscPins( outputs );

    for( size_t k = 0; k < pins.size() && k < model.ends.size(); ++k )
    {
        const char        what = pins[k][0];
        const std::string number = outputs > 1 ? " " + pins[k].substr( 1 ) : "";
        BENCH_PIN         pin;
        pin.id = item.name + "." + pins[k];
        pin.label = item.label + " · "
                    + ( k == 0   ? U( T( "batería +" ) )
                        : k == 1 ? "GND"
                        : what == 'S' ? U( T( "señal" ) ) + number
                                      : U( T( "motor" ) ) + number + U( T( " · fase " ) ) + what );
        pin.end = model.ends[k];
        item.pins.push_back( pin );
    }

    place( item, aEsc );
    m_view->SetItem( std::move( item ) );
}


void BENCH_FRAME::pushWires()
{
    std::vector<BENCH_WIRE> wires;

    for( const json& wire : m_scene["wires"] )
        wires.push_back( { Text( wire, "from" ), Text( wire, "to" ) } );

    m_view->SetWires( std::move( wires ) );
}


void BENCH_FRAME::changed( bool aAgain )
{
    m_saving.StartOnce( 500 );

    // Un cable o un motor nuevos no están en el circuito que se está calculando: se prueba otra vez.
    if( aAgain && m_running )
        m_again.StartOnce( 900 );
}


void BENCH_FRAME::save()
{
    m_saving.Stop();
    json scene = m_scene;

    for( const char* list : { "boards", "things" } )
    {
        for( json& item : scene[list] )
            item.erase( "_note" );
    }

    send( { { "action", "save" }, { "scene", scene } } );
}


// ----------------------------------------------------------------------- lo que se hace

void BENCH_FRAME::addMotor()
{
    int number = 1;

    while( find( "M" + std::to_string( number ) ) )
        ++number;

    json motor = { { "ref", "M" + std::to_string( number ) }, { "kind", "dc" }, { "volts", 6 }, { "rpm", 200 },
                   { "amps", 0.2 }, { "stall", 1.5 }, { "load", 1 } };
    m_scene["motors"].push_back( motor );
    showMotor( m_scene["motors"].back() );
    m_view->Select( Text( motor, "ref" ) );
    changed();
    updateBar();
    rows();
}


void BENCH_FRAME::addEsc()
{
    int number = 1;

    while( find( "E" + std::to_string( number ) ) )
        ++number;

    // Con varios brushless en la mesa lo normal es un 4 en 1, como en un dron.
    int brushless = 0;

    for( const json& motor : m_scene["motors"] )
        brushless += Text( motor, "kind" ) == "bldc";

    json esc = { { "ref", "E" + std::to_string( number ) }, { "outputs", brushless > 1 ? 4 : 1 }, { "amps", 30 } };
    m_scene["escs"].push_back( esc );
    showEsc( m_scene["escs"].back() );
    m_view->Select( Text( esc, "ref" ) );
    changed();
    updateBar();
    rows();
}


bool BENCH_FRAME::joinPhases( const std::string& aFrom, const std::string& aTo )
{
    auto split = []( const std::string& aEnd )
    {
        const size_t dot = aEnd.rfind( '.' );
        return dot == std::string::npos ? std::pair<std::string, std::string>{ aEnd, "" }
                                        : std::pair<std::string, std::string>{ aEnd.substr( 0, dot ), aEnd.substr( dot + 1 ) };
    };

    auto [esc, output] = split( aFrom );
    auto [motor, cable] = split( aTo );
    const BENCH_ITEM* one = m_view->Item( esc );

    if( !one || one->kind != BENCH_ITEM::KIND::ESC )
    {
        std::swap( esc, motor );
        std::swap( output, cable );
        one = m_view->Item( esc );
    }

    const json* data = find( motor );

    if( !one || one->kind != BENCH_ITEM::KIND::ESC || !data || Text( *data, "kind" ) != "bldc" || output.size() < 2
        || output[0] < 'A' || output[0] > 'C' || cable.size() != 1 || cable[0] < '1' || cable[0] > '3' )
        return false;

    std::vector<std::pair<std::string, std::string>> more;

    for( int k = 1; k < 3; ++k )
        more.push_back( { esc + "." + static_cast<char>( 'A' + ( output[0] - 'A' + k ) % 3 ) + output.substr( 1 ),
                          motor + "." + static_cast<char>( '1' + ( cable[0] - '1' + k ) % 3 ) } );

    // Solo si las otras dos están libres en los dos lados: si no, las está poniendo a mano.
    for( const json& wire : m_scene["wires"] )
    {
        for( const char* end : { "from", "to" } )
        {
            for( const auto& [a, b] : more )
            {
                if( Text( wire, end ) == a || Text( wire, end ) == b )
                    return false;
            }
        }
    }

    for( const auto& [a, b] : more )
        m_scene["wires"].push_back( { { "from", a }, { "to", b } } );

    return true;
}


void BENCH_FRAME::addThing()
{
    wxFileDialog dlg( this, T( "Módulo o carcasa" ), wxPathOnly( m_project ), wxEmptyString,
                      T( "Modelos 3D (*.step;*.stp;*.stl;*.wrl;*.glb)|*.step;*.stp;*.stl;*.wrl;*.glb" ), wxFD_OPEN | wxFD_FILE_MUST_EXIST );

    if( dlg.ShowModal() != wxID_OK )
        return;

    const wxFileName  file( dlg.GetPath() );
    const std::string base = U( file.GetName() );
    std::string       name = base;

    for( int k = 2; find( name ); ++k )
        name = base + " " + std::to_string( k );

    const wxString low = file.GetName().Lower();
    bool           shell = false;

    for( const char* word : { "caja", "carcasa", "case", "enclosure", "tapa", "housing", "cover" } )
        shell = shell || low.Contains( word );

    json thing = { { "name", name }, { "file", U( file.GetFullPath() ) } };

    if( shell )
        thing["clear"] = true;

    m_scene["things"].push_back( thing );
    say( T( "Trayendo " ) + file.GetFullName() + T( "…" ) );
    askView( { name } );
    changed( false );
    rows();
}


void BENCH_FRAME::addWire( const std::string& aFrom, const std::string& aTo )
{
    for( const json& wire : m_scene["wires"] )
    {
        const std::string a = Text( wire, "from" ), b = Text( wire, "to" );

        if( ( a == aFrom && b == aTo ) || ( a == aTo && b == aFrom ) )
            return;
    }

    m_scene["wires"].push_back( { { "from", aFrom }, { "to", aTo } } );
    joinPhases( aFrom, aTo );
    pushWires();
    changed();
    rows();
}


void BENCH_FRAME::remove( const std::string& aWhat )
{
    if( aWhat.empty() )
        return;

    json& wires = m_scene["wires"];

    if( aWhat.compare( 0, 6, "cable:" ) == 0 )
    {
        const size_t at = std::stoul( aWhat.substr( 6 ) );
        m_view->Select( {} );

        if( at < wires.size() )
            wires.erase( at );
    }
    else
    {
        const BENCH_ITEM* item = m_view->Item( aWhat );

        // Las placas son del proyecto: no se quitan, se dejan fuera de la prueba.
        if( item && item->kind == BENCH_ITEM::KIND::BOARD )
        {
            toggleOff( aWhat );
            return;
        }

        for( const auto& [list, key] : { std::pair( "motors", "ref" ), std::pair( "escs", "ref" ), std::pair( "things", "name" ) } )
        {
            json& all = m_scene[list];

            for( size_t k = all.size(); k-- > 0; )
            {
                if( Text( all[k], key ) == aWhat )
                    all.erase( k );
            }
        }

        for( size_t k = wires.size(); k-- > 0; )
        {
            for( const char* end : { "from", "to" } )
            {
                if( Text( wires[k], end ).compare( 0, aWhat.size() + 1, aWhat + "." ) == 0 )
                {
                    wires.erase( k );
                    break;
                }
            }
        }

        m_view->Remove( aWhat );
    }

    pushWires();
    changed();
    rows();
}


void BENCH_FRAME::turn( const std::string& aName )
{
    if( json* data = find( aName ) )
    {
        const double turned = std::fmod( Number( *data, "turn" ) + 90, 360 );
        ( *data )["turn"] = turned;
        m_view->Move( aName, Position( *data ), static_cast<float>( turned ), static_cast<int>( Number( *data, "lay" ) ) );
        changed( false );
    }
}


void BENCH_FRAME::toggleOff( const std::string& aName )
{
    if( json* data = find( aName ) )
    {
        const bool off = !data->value( "off", false );
        ( *data )["off"] = off;
        m_view->SetLook( aName, Text( *data, "label" ).empty() ? aName : Text( *data, "label" ), off, false );
        changed();
        rows();
        CallAfter( [this]() { inspect(); } );
    }
}


void BENCH_FRAME::menu( const wxPoint& )
{
    const std::string what = m_view->Selected();
    const bool        wire = what.compare( 0, 6, "cable:" ) == 0;
    const json*       data = find( what );
    const auto*       item = m_view->Item( what );
    using DO = std::function<void()>;
    std::vector<std::pair<CHOICE, DO>> all;

    if( data && item )
    {
        all.push_back( { { T( "Girar 90°" ), {}, ICON::RESET }, [&]() { turn( what ); } } );

        if( item->kind == BENCH_ITEM::KIND::BOARD )
            all.push_back( { { data->value( "off", false ) ? T( "Volver a ponerla en la prueba" ) : T( "Dejarla fuera de la prueba" ), {}, ICON::CHIP },
                             [&]() { toggleOff( what ); } } );
        else
            all.push_back( { { T( "Quitar" ), {}, ICON::TRASH }, [&]() { remove( what ); } } );
    }
    else if( wire )
    {
        all.push_back( { { T( "Quitar el cable" ), {}, ICON::TRASH }, [&]() { remove( what ); } } );
    }
    else
    {
        all.push_back( { { T( "Añadir un motor" ), {}, ICON::PLUS }, [&]() { addMotor(); } } );
        all.push_back( { { T( "Añadir un ESC para brushless" ), {}, ICON::PLUS }, [&]() { addEsc(); } } );
        all.push_back( { { T( "Añadir un módulo o una carcasa…" ), {}, ICON::PLUS }, [&]() { addThing(); } } );
        all.push_back( { { T( "Encuadrar todo" ), {}, ICON::NONE, true, false, true }, [&]() { m_view->Fit(); } } );
    }

    std::vector<CHOICE> choices;

    for( const auto& [choice, run] : all )
        choices.push_back( choice );

    if( const int picked = PickChoice( m_view, choices ); picked >= 0 )
        all[picked].second();
}


// ----------------------------------------------------------------------- la prueba

void BENCH_FRAME::updateBar()
{
    m_play->SetLabel( !m_running ? T( "Probar" ) : m_paused ? T( "Seguir" ) : T( "Pausa" ) );
    m_play->SetIcon( m_running && !m_paused ? ICON::PAUSE : ICON::PLAY );
    m_play->Enable( m_waiting.empty() );
    m_stop->Enable( m_running );
    m_play->GetParent()->Layout();

    if( !m_waiting.empty() )
        say( T( "Trayendo " ) + W( *m_waiting.begin() ) + T( "…" ) );
    else if( !m_running && m_status->GetForegroundColour() != THEME::Get().Error() )
        say( m_scene.value( "wires", json::array() ).empty()
                     ? T( "Pulsa un pin y luego otro para poner un cable." )
                     : wxString() );
}


void BENCH_FRAME::start()
{
    if( m_saving.IsRunning() )
        save();

    const int run = ++m_run;
    m_running = true;
    m_paused = false;
    m_air = -1;
    m_rate = 0;
    m_warnings.clear();
    m_serial.clear();
    m_damage.clear();
    m_readings.clear();
    m_held.clear();
    m_view->Rest();
    updateBar();
    messages();
    say( T( "Preparando las placas…" ) );

    json request = { { "cmd", "real" }, { "action", "start" }, { "project", U( m_project ) }, { "scene", m_scene } };

    if( const wxString cli = Cli(); !cli.IsEmpty() )
        request["kicad_cli"] = U( cli );

    m_engine->Request( request,
                       [this, run, alive = m_alive]( const json& aEvent )
                       {
                           if( *alive && run == m_run )
                               onEvent( aEvent );
                       } );
}


void BENCH_FRAME::stop()
{
    if( !m_running )
        return;

    ++m_run;
    send( { { "action", "stop" } } );
    m_running = m_paused = false;
    m_readings.clear();
    m_view->SetRunning( false, 1 );
    m_view->Rest();
    say( wxEmptyString );
    updateBar();
    rows();
    CallAfter( [this]() { inspect(); } );
}


void BENCH_FRAME::pause()
{
    m_paused = !m_paused;
    send( { { "action", m_paused ? "pause" : "resume" } } );
    m_view->SetRunning( !m_paused, m_rate );
    updateBar();
}


void BENCH_FRAME::onEvent( const json& aEvent )
{
    const std::string type = Text( aEvent, "type" );

    if( type == "sim_wait" )
    {
        say( W( Text( aEvent, "text" ) ) );
    }
    else if( type == "sim_start" )
    {
        for( const json& text : aEvent.value( "warnings", json::array() ) )
            m_warnings.push_back( text.is_string() ? text.get<std::string>() : Text( text, "text" ) );

        m_view->SetRunning( true, 1 );
        messages();
        CallAfter( [this]() { inspect(); } );
    }
    else if( type == "sim_state" )
    {
        m_rate = Number( aEvent, "rate" );
        m_now = Number( aEvent, "t", m_now );

        for( const json& control : aEvent.value( "controls", json::array() ) )
        {
            const std::string board = Text( control, "board" ), ref = Text( control, "id" );
            m_rest[board + "|" + ref] = Number( control, "rest" );
            m_view->SetSwitch( board, ref, Number( control, "value" ) > 0.5 );
        }

        if( !m_paused )
            m_view->SetRunning( true, m_rate );
    }
    else if( type == "real_state" )
    {
        m_now = Number( aEvent, "t", m_now );

        for( const json& motor : aEvent.value( "motors", json::array() ) )
        {
            const std::string ref = Text( motor, "ref" ), state = Text( motor, "state" );
            const double      rpm = Number( motor, "rpm" ), amps = Number( motor, "amps" );
            m_readings[ref] = motor;
            wxString text = wxString::Format( T( "%.0f rpm · " ), std::abs( rpm ) ) + Amps( std::abs( amps ) );

            if( state == "stalled" )
                text = T( "Bloqueado · " ) + Amps( std::abs( amps ) );
            else if( state == "hot" )
                text = T( "Se quema · " ) + Amps( std::abs( amps ) );

            m_view->SetMotor( ref, rpm, U( text ), state );
        }

        for( const json& esc : aEvent.value( "escs", json::array() ) )
        {
            const std::string ref = Text( esc, "ref" );
            m_readings[ref] = esc;
            m_view->SetMotor( ref, 0, U( EscState( esc ) ), esc.value( "hot", false ) ? "hot" : "" );
        }

        for( const json& led : aEvent.value( "leds", json::array() ) )
            m_view->SetLed( Text( led, "board" ), Text( led, "ref" ), Number( led, "amps" ) );

        for( const json& packet : aEvent.value( "air", json::array() ) )
        {
            if( Number( packet, "t" ) > m_air )
            {
                m_air = Number( packet, "t" );
                m_view->Packet( Text( packet, "from" ), packet.value( "to", std::vector<std::string>() ) );
            }
        }

        say( Shown( std::floor( m_now * 10 ) / 10 ) + T( " s" )
             + ( m_rate > 0 ? T( "  ·  a " ) + Shown( std::round( m_rate * 100 ) ) + T( " % de la velocidad real" ) : wxString() ) );
        rows();

        if( m_live )
        {
            if( auto it = m_readings.find( m_view->Selected() ); it != m_readings.end() && it->second.contains( "channels" ) )
            {
                wxString text = Shown( std::round( Number( it->second, "volts" ) * 10 ) / 10 ) + wxS( " V    " )
                                + Amps( std::abs( Number( it->second, "amps" ) ) );

                for( const json& channel : it->second["channels"] )
                {
                    const bool many = it->second["channels"].size() > 1;

                    if( many && Text( channel, "motor" ).empty() )
                        continue;

                    text << "\n";

                    if( many )
                        text << T( "Motor " ) << static_cast<int>( Number( channel, "n" ) ) << ": ";

                    text << ChannelState( channel );
                }

                const int before = m_live->GetLabel().Freq( '\n' );
                m_live->SetLabel( text );

                if( before != static_cast<int>( text.Freq( '\n' ) ) )
                {
                    m_side->Layout();
                    m_side->FitInside();
                }
            }
            else if( it != m_readings.end() )
            {
                m_live->SetLabel( wxString::Format( T( "%.0f rpm    " ), std::abs( Number( it->second, "rpm" ) ) )
                                  + Amps( std::abs( Number( it->second, "amps" ) ) ) + wxS( "    " )
                                  + Shown( std::round( Number( it->second, "volts" ) * 10 ) / 10 ) + wxS( " V" ) );
            }
        }

        if( !m_paused )
            m_view->Refresh();
    }
    else if( type == "sim_damage" )
    {
        m_damage.clear();

        for( const json& hurt : aEvent.value( "damage", json::array() ) )
        {
            m_damage.push_back( Text( hurt, "board" ) + ": " + Text( hurt, "text" ) );
            m_view->SetBurnt( Text( hurt, "board" ), Text( hurt, "ref" ),
                              Text( hurt, "ref" ) + ( hurt.value( "burned", false ) ? U( T( " quemado" ) ) : U( T( " en peligro" ) ) ) );
        }

        messages();
    }
    else if( type == "sim_serial" )
    {
        for( const json& line : aEvent.value( "lines", json::array() ) )
        {
            if( line.is_string() )
                m_serial.push_back( Text( aEvent, "board" ) + ": " + line.get<std::string>() );
        }

        if( m_serial.size() > 8 )
            m_serial.erase( m_serial.begin(), m_serial.end() - 8 );

        if( const std::string error = Text( aEvent, "error" ); !error.empty() )
            m_warnings.push_back( Text( aEvent, "board" ) + ": " + error );

        messages();
    }
    else if( type == "error" )
    {
        say( W( Text( aEvent, "text" ) ), true );
    }
    else if( type == "done" )
    {
        m_running = m_paused = false;
        m_view->SetRunning( false, 1 );
        updateBar();
        rows();
    }
}


// ----------------------------------------------------------------------- la columna

void BENCH_FRAME::rows()
{
    const THEME&                 theme = THEME::Get();
    std::vector<BENCH_ROWS::ROW> out;

    for( const json& board : m_scene.value( "boards", json::array() ) )
    {
        BENCH_ROWS::ROW row;
        row.id = Text( board, "name" );
        row.text = W( Text( board, "label" ).empty() ? row.id : Text( board, "label" ) );
        row.faint = board.value( "off", false ) || board.contains( "_note" );
        row.detail = m_waiting.count( row.id )     ? T( "…" )
                     : board.contains( "_note" )    ? T( "sin PCB" )
                     : board.value( "off", false ) ? T( "fuera" )
                                                    : T( "placa" );
        row.dot = row.faint ? theme.Dim() : theme.Ok();
        out.push_back( row );
    }

    for( const json& motor : m_scene.value( "motors", json::array() ) )
    {
        BENCH_ROWS::ROW row;
        row.id = Text( motor, "ref" );
        row.text = W( Text( motor, "name" ).empty() ? row.id : row.id + " · " + Text( motor, "name" ) );
        const auto now = m_readings.find( row.id );
        row.detail = now == m_readings.end() ? T( "motor" )
                                             : wxString::Format( T( "%.0f rpm" ), std::abs( Number( now->second, "rpm" ) ) );
        row.dot = theme.Channel1();
        out.push_back( row );
    }

    for( const json& esc : m_scene.value( "escs", json::array() ) )
    {
        BENCH_ROWS::ROW row;
        row.id = Text( esc, "ref" );
        row.text = W( Text( esc, "name" ).empty() ? row.id : row.id + " · " + Text( esc, "name" ) );
        const auto now = m_readings.find( row.id );
        row.detail = now == m_readings.end() ? T( "ESC" ) : EscState( now->second );
        row.dot = theme.Accent();
        out.push_back( row );
    }

    for( const json& thing : m_scene.value( "things", json::array() ) )
    {
        BENCH_ROWS::ROW row;
        row.id = Text( thing, "name" );
        row.text = W( row.id );
        row.detail = m_waiting.count( row.id ) ? T( "…" ) : thing.contains( "_note" ) ? T( "no se pudo leer" ) : T( "modelo" );
        row.dot = theme.Channel2();
        out.push_back( row );
    }

    const json wires = m_scene.value( "wires", json::array() );

    for( size_t k = 0; k < wires.size(); ++k )
    {
        BENCH_ROWS::ROW row;
        row.id = "cable:" + std::to_string( k );
        wxString from = W( Text( wires[k], "from" ) ), to = W( Text( wires[k], "to" ) );
        from.Replace( wxS( ":" ), wxS( " " ) );
        to.Replace( wxS( ":" ), wxS( " " ) );
        row.text = from + T( "  →  " ) + to;
        row.detail = T( "cable" );
        row.dot = theme.Dim();
        out.push_back( row );
    }

    const size_t before = out.size();
    static size_t shown = 0;
    m_rows->Set( std::move( out ), m_view->Selected() );

    if( shown != before )
    {
        shown = before;
        m_side->Layout();
        m_side->FitInside();
    }
}


void BENCH_FRAME::messages()
{
    auto show = [&]( CARD* aCard, wxStaticText* aLabel, const std::vector<std::string>& aLines, bool aApart )
    {
        wxString text;

        for( const std::string& line : aLines )
            text << ( text.IsEmpty() ? "" : aApart ? "\n\n" : "\n" ) << W( line );

        aCard->Show( !text.IsEmpty() );
        SetWrappedLabel( aLabel, text, FromDIP( 290 - 2 * CARD_GAP - 40 ) );
    };

    std::vector<std::string> alerts = m_damage;
    alerts.insert( alerts.end(), m_warnings.begin(), m_warnings.end() );
    m_logText->SetForegroundColour( m_damage.empty() ? THEME::Get().Muted() : THEME::Get().Error() );
    show( m_log, m_logText, alerts, true );
    show( m_serialCard, m_serialText, m_serial, false );
    m_side->Layout();
    m_side->FitInside();
}


void BENCH_FRAME::number( wxWindow* aParent, wxSizer* aSizer, const wxString& aLabel, const wxString& aUnit, double aValue,
                          std::function<void( double )> aSet )
{
    const THEME& theme = THEME::Get();
    wxBoxSizer*  cell = new wxBoxSizer( wxVERTICAL );
    cell->Add( MakeLabel( aParent, aUnit.IsEmpty() ? aLabel : aLabel + wxS( " (" ) + aUnit + wxS( ")" ), theme.Muted(), theme.SmallFont() ),
               0, wxBOTTOM, FromDIP( 2 ) );
    TEXT_BOX* box = new TEXT_BOX( aParent, wxEmptyString, false );
    box->SetValue( Shown( aValue ) );
    box->SetMinSize( wxSize( FromDIP( 90 ), -1 ) );
    cell->Add( box, 0, wxEXPAND );
    aSizer->Add( cell, 1, wxEXPAND );

    box->GetTextCtrl()->Bind( wxEVT_TEXT,
                              [box, aSet]( wxCommandEvent& e )
                              {
                                  e.Skip();
                                  wxString text = box->GetValue().Strip( wxString::both );
                                  text.Replace( wxS( "," ), wxS( "." ) );
                                  double value = 0;

                                  if( text.ToCDouble( &value ) && std::isfinite( value ) )
                                      aSet( value );
                              } );
}


void BENCH_FRAME::inspect()
{
    const std::string what = m_view->Selected();
    const THEME&      theme = THEME::Get();
    m_live = nullptr;
    m_side->Freeze();
    m_cardAt->Clear( true );
    m_card = nullptr;

    json*             data = find( what );
    const BENCH_ITEM* item = m_view->Item( what );

    auto open = [&]( const wxString& aTitle )
    {
        m_card = new CARD( m_side, aTitle, FromDIP( 200 ) );
        m_cardAt->Add( m_card, 0, wxEXPAND | wxLEFT | wxRIGHT | wxTOP, FromDIP( CARD_GAP ) );
    };

    auto buttons = [&]( const std::vector<std::pair<wxString, std::function<void()>>>& aAll )
    {
        wxWrapSizer* line = new wxWrapSizer( wxHORIZONTAL, wxREMOVE_LEADING_SPACES );

        for( const auto& [label, run] : aAll )
        {
            FLAT_BUTTON* button = new FLAT_BUTTON( m_card, wxID_ANY, label, FLAT_BUTTON::KIND::SECONDARY );
            button->Bind( wxEVT_BUTTON, [this, run]( wxCommandEvent& ) { CallAfter( run ); } );
            line->Add( button, 0, wxRIGHT | wxTOP, FromDIP( 6 ) );
        }

        m_card->Body()->Add( line, 0, wxEXPAND | wxTOP, FromDIP( 4 ) );
    };

    auto height = [&]( wxSizer* aInto )
    {
        number( m_card, aInto, T( "Altura" ), wxS( "mm" ), Position( *data ).y,
                [this, what]( double v )
                {
                    if( json* d = find( what ) )
                    {
                        V3 at = Position( *d );
                        at.y = static_cast<float>( std::clamp( v, -500.0, 2000.0 ) );
                        ( *d )["at"] = { at.x, at.y, at.z };
                        m_view->Move( what, at, static_cast<float>( Number( *d, "turn" ) ), static_cast<int>( Number( *d, "lay" ) ) );
                        changed( false );
                    }
                } );
    };

    if( what.compare( 0, 6, "cable:" ) == 0 )
    {
        open( T( "Cable" ) );
        buttons( { { T( "Quitar" ), [this, what]() { remove( what ); } } } );
    }
    else if( data && data->contains( "_note" ) )
    {
        open( W( what ) );
        wxStaticText* note = MakeLabel( m_card, wxEmptyString, theme.Muted(), theme.SmallFont() );
        SetWrappedLabel( note, W( Text( *data, "_note" ) ), FromDIP( 230 ) );
        m_card->Body()->Add( note, 0, wxEXPAND );

        if( !Text( *data, "file" ).empty() )
            buttons( { { T( "Quitar" ), [this, what]() { remove( what ); } } } );
    }
    else if( data && item && item->kind == BENCH_ITEM::KIND::BOARD )
    {
        open( W( item->label ) );
        wxFlexGridSizer* grid = new wxFlexGridSizer( 2, FromDIP( 8 ), FromDIP( 8 ) );
        grid->AddGrowableCol( 0, 1 );
        grid->AddGrowableCol( 1, 1 );
        height( grid );
        m_card->Body()->Add( grid, 0, wxEXPAND );
        buttons( { { T( "Girar" ), [this, what]() { turn( what ); } },
                   { data->value( "off", false ) ? T( "Ponerla en la prueba" ) : T( "Dejarla fuera" ),
                     [this, what]() { toggleOff( what ); } } } );
    }
    else if( data && item && item->kind == BENCH_ITEM::KIND::THING )
    {
        open( W( what ) );
        wxFlexGridSizer* grid = new wxFlexGridSizer( 2, FromDIP( 8 ), FromDIP( 8 ) );
        grid->AddGrowableCol( 0, 1 );
        grid->AddGrowableCol( 1, 1 );
        height( grid );
        m_card->Body()->Add( grid, 0, wxEXPAND );
        buttons( { { T( "Girar" ), [this, what]() { turn( what ); } },
                   { T( "Tumbar" ),
                     [this, what]()
                     {
                         if( json* d = find( what ) )
                         {
                             const int lay = ( static_cast<int>( Number( *d, "lay" ) ) + 1 ) % 6;
                             ( *d )["lay"] = lay;
                             m_view->Move( what, Position( *d ), static_cast<float>( Number( *d, "turn" ) ), lay );
                             changed( false );
                         }
                     } },
                   { data->value( "clear", false ) ? T( "Opaca" ) : T( "Transparente" ),
                     [this, what]()
                     {
                         if( json* d = find( what ) )
                         {
                             ( *d )["clear"] = !d->value( "clear", false );
                             m_view->SetLook( what, what, false, d->value( "clear", false ) );
                             changed( false );
                             inspect();
                         }
                     } },
                   { T( "Quitar" ), [this, what]() { remove( what ); } } } );
    }
    else if( data && item && item->kind == BENCH_ITEM::KIND::ESC )
    {
        const int outputs = static_cast<int>( Number( *data, "outputs", 1 ) );
        open( T( "ESC " ) + W( what ) );

        if( m_running )
        {
            m_live = MakeLabel( m_card, T( "…" ), theme.Text(), theme.BoldFont() );
            m_card->Body()->Add( m_live, 0, wxEXPAND | wxBOTTOM, FromDIP( 8 ) );
        }

        TEXT_BOX* name = new TEXT_BOX( m_card, T( "Nombre, por ejemplo SEQURE 70A" ), false );
        name->SetValue( W( Text( *data, "name" ) ) );
        m_card->Body()->Add( name, 0, wxEXPAND | wxBOTTOM, FromDIP( 8 ) );
        name->GetTextCtrl()->Bind( wxEVT_TEXT,
                                   [this, what, name]( wxCommandEvent& e )
                                   {
                                       e.Skip();

                                       if( json* d = find( what ) )
                                       {
                                           const std::string text = U( name->GetValue().Strip( wxString::both ) );
                                           ( *d )["name"] = text;
                                           m_view->SetLook( what, text.empty() ? what : text, false, false );
                                           changed( false );
                                           rows();
                                       }
                                   } );

        TAB_STRIP* kind = new TAB_STRIP( m_card, wxID_ANY, { T( "1 motor" ), T( "4 en 1" ) }, TAB_STRIP::STYLE::SEGMENTS );
        kind->SetSelection( outputs > 1 ? 1 : 0 );
        m_card->Body()->Add( kind, 0, wxEXPAND | wxBOTTOM, FromDIP( 8 ) );
        kind->Bind( wxEVT_CHOICE,
                    [this, what, kind]( wxCommandEvent& )
                    {
                        json* d = find( what );

                        if( !d )
                            return;

                        const int now = kind->GetSelection() == 1 ? 4 : 1;
                        ( *d )["outputs"] = now;

                        // Los cables de las salidas que ya no tiene se van con ellas.
                        json&                          wires = m_scene["wires"];
                        const std::vector<std::string> pins = EscPins( now );

                        for( size_t k = wires.size(); k-- > 0; )
                        {
                            for( const char* end : { "from", "to" } )
                            {
                                const std::string at = Text( wires[k], end );

                                if( at.compare( 0, what.size() + 1, what + "." ) == 0
                                    && std::find( pins.begin(), pins.end(), at.substr( what.size() + 1 ) ) == pins.end() )
                                {
                                    wires.erase( k );
                                    break;
                                }
                            }
                        }

                        showEsc( *d );
                        pushWires();
                        changed();
                        rows();
                        CallAfter( [this]() { inspect(); } );
                    } );

        wxFlexGridSizer* grid = new wxFlexGridSizer( 2, FromDIP( 8 ), FromDIP( 8 ) );
        grid->AddGrowableCol( 0, 1 );
        grid->AddGrowableCol( 1, 1 );
        number( m_card, grid, T( "Máxima por motor" ), wxS( "A" ), Number( *data, "amps", 30 ),
                [this, what]( double v )
                {
                    if( json* d = find( what ); d && v > 0 )
                    {
                        ( *d )["amps"] = v;
                        changed();
                    }
                } );
        height( grid );
        m_card->Body()->Add( grid, 0, wxEXPAND );
        buttons( { { T( "Girar" ), [this, what]() { turn( what ); } }, { T( "Quitar" ), [this, what]() { remove( what ); } } } );
    }
    else if( data && item )
    {
        const bool brushless = Text( *data, "kind" ) == "bldc";
        open( T( "Motor " ) + W( what ) );

        if( m_running )
        {
            m_live = MakeLabel( m_card, T( "…" ), theme.Text(), theme.BoldFont() );
            m_card->Body()->Add( m_live, 0, wxEXPAND | wxBOTTOM, FromDIP( 8 ) );
        }

        TEXT_BOX* name = new TEXT_BOX( m_card, T( "Nombre, por ejemplo Rueda" ), false );
        name->SetValue( W( Text( *data, "name" ) ) );
        m_card->Body()->Add( name, 0, wxEXPAND | wxBOTTOM, FromDIP( 8 ) );
        name->GetTextCtrl()->Bind( wxEVT_TEXT,
                                   [this, what, name]( wxCommandEvent& e )
                                   {
                                       e.Skip();

                                       if( json* d = find( what ) )
                                       {
                                           const std::string text = U( name->GetValue().Strip( wxString::both ) );
                                           ( *d )["name"] = text;
                                           m_view->SetLook( what, text.empty() ? what : text, false, false );
                                           changed( false );
                                           rows();
                                       }
                                   } );

        TAB_STRIP* kind = new TAB_STRIP( m_card, wxID_ANY, { T( "Con escobillas" ), T( "Brushless" ) }, TAB_STRIP::STYLE::SEGMENTS );
        kind->SetSelection( brushless ? 1 : 0 );
        m_card->Body()->Add( kind, 0, wxEXPAND | wxBOTTOM, FromDIP( 8 ) );
        kind->Bind( wxEVT_CHOICE,
                    [this, what, kind]( wxCommandEvent& )
                    {
                        if( json* d = find( what ) )
                        {
                            const bool now = kind->GetSelection() == 1;
                            ( *d )["kind"] = now ? "bldc" : "dc";

                            if( now && !d->contains( "poles" ) )
                                ( *d )["poles"] = 14;

                            showMotor( *d );
                            changed();
                            CallAfter( [this]() { inspect(); } );
                        }
                    } );

        wxFlexGridSizer* grid = new wxFlexGridSizer( 2, FromDIP( 8 ), FromDIP( 8 ) );
        grid->AddGrowableCol( 0, 1 );
        grid->AddGrowableCol( 1, 1 );

        auto field = [&]( const wxString& aLabel, const wxString& aUnit, const char* aKey, double aDefault )
        {
            number( m_card, grid, aLabel, aUnit, Number( *data, aKey, aDefault ),
                    [this, what, key = std::string( aKey )]( double v )
                    {
                        json* d = find( what );

                        if( !d || v <= 0 )
                            return;

                        ( *d )[key] = v;

                        if( key == "volts" || key == "stall" )
                            showMotor( *d );        // el tamaño va con la potencia

                        changed();
                    } );
        };

        field( T( "Tensión" ), wxS( "V" ), "volts", 6 );
        field( T( "Velocidad" ), wxS( "rpm" ), "rpm", 200 );
        field( T( "Corriente usual" ), wxS( "A" ), "amps", 0.2 );
        field( T( "De bloqueo" ), wxS( "A" ), "stall", 1.5 );

        if( brushless )
        {
            number( m_card, grid, T( "Polos" ), wxEmptyString, Number( *data, "poles", 14 ),
                    [this, what]( double v )
                    {
                        if( json* d = find( what ); d && v >= 2 )
                        {
                            ( *d )["poles"] = static_cast<int>( v );
                            changed();
                        }
                    } );
        }

        // La carga sí cambia en marcha: es como frenar la rueda con la mano.
        number( m_card, grid, T( "Carga" ), wxS( "%" ), Number( *data, "load", 1 ) * 100,
                [this, what]( double v )
                {
                    if( json* d = find( what ); d && v >= 0 )
                    {
                        ( *d )["load"] = v / 100;
                        changed( false );

                        if( m_running )
                            send( { { "action", "set" }, { "control", what }, { "change", { { "load", v / 100 } } } } );
                    }
                } );
        m_card->Body()->Add( grid, 0, wxEXPAND );

        std::vector<std::pair<wxString, std::function<void()>>> all;

        if( m_running )
        {
            const bool held = m_held.count( what ) > 0;
            all.push_back( { held ? T( "Soltar el eje" ) : T( "Bloquear el eje" ),
                             [this, what, held]()
                             {
                                 held ? (void) m_held.erase( what ) : (void) m_held.insert( what );
                                 send( { { "action", "set" }, { "control", what }, { "change", { { "lock", held ? 0 : 1 } } } } );
                                 inspect();
                             } } );
        }

        all.push_back( { T( "Girar" ), [this, what]() { turn( what ); } } );
        all.push_back( { T( "Quitar" ), [this, what]() { remove( what ); } } );
        buttons( all );
    }

    m_side->Layout();
    m_side->FitInside();
    m_side->Thaw();
    m_side->Refresh();
}

} // namespace AI_DOCK
