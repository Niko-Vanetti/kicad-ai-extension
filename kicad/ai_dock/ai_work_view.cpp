/*
 * KiCad AI - paneles nativos de IA para KiCad
 * Copyright (C) 2026 Niko Vanetti y colaboradores
 * SPDX-License-Identifier: GPL-3.0-or-later
 */

#include "ai_work_view.h"

#include "ai_activity.h"
#include "ai_dock_theme.h"
#include "ai_dock_widgets.h"
#include "ai_float_card.h"

#include <algorithm>
#include <cmath>
#include <memory>
#include <utility>

#include <wx/dcbuffer.h>
#include <wx/dcclient.h>
#include <wx/graphics.h>
#include <wx/image.h>
#include <wx/log.h>

namespace AI_DOCK
{

namespace
{

constexpr int PAGE_MS = 1300;       ///< lo que se ve cada página de una lectura
constexpr int LINGER_MS = 2500;     ///< y la última, cuando la IA ya pasó a otra cosa


double Seconds( wxLongLong aSince )
{
    return ( wxGetUTCTimeMillis() - aSince ).ToDouble() / 1000.0;
}


/// La barra de avance. Sin dato, un tramo va y viene.
void Bar( wxGraphicsContext* aGc, const wxRect2DDouble& aBox, double aShare, double aSeconds )
{
    const THEME& theme = THEME::Get();
    const double r = aBox.m_height / 2;
    FillRoundRect( aGc, aBox, r, theme.Bg3() );

    if( aShare < 0 )
    {
        const double wide = aBox.m_width * 0.28;
        const double at = 0.5 - 0.5 * std::cos( aSeconds * 1.9 );
        FillRoundRect( aGc, wxRect2DDouble( aBox.m_x + ( aBox.m_width - wide ) * at, aBox.m_y, wide, aBox.m_height ), r,
                       theme.Accent() );
    }
    else if( aShare > 0 )
    {
        FillRoundRect( aGc, wxRect2DDouble( aBox.m_x, aBox.m_y,
                                            std::max( aBox.m_height, aBox.m_width * std::min( aShare, 1.0 ) ),
                                            aBox.m_height ),
                       r, theme.Accent() );
    }
}


/// Se acerca al dato sin saltos.
double Toward( double aShown, double aGoal )
{
    if( aGoal < 0 || aShown < 0 || std::abs( aGoal - aShown ) < 0.002 )
        return aGoal;

    return aShown + ( aGoal - aShown ) * 0.12;
}

} // namespace


// ---- la lista de tareas ----

PLAN_LIST::PLAN_LIST( wxWindow* aParent ) :
        wxWindow( aParent, wxID_ANY ),
        m_timer( this )
{
    SetBackgroundStyle( wxBG_STYLE_PAINT );
    SetFont( THEME::Get().Font() );
    Bind( wxEVT_PAINT, [this]( wxPaintEvent& ) { onPaint(); } );
    Bind( wxEVT_SIZE, [this]( wxSizeEvent& e ) { Refresh(); e.Skip(); } );
    Bind( wxEVT_TIMER,
          [this]( wxTimerEvent& )
          {
              m_shown = Toward( m_shown, PlanShare( m_steps, m_part ) );
              Refresh();

              if( !m_working && m_shown == PlanShare( m_steps, m_part ) )
                  m_timer.Stop();
          } );
    Bind( wxEVT_LEFT_DOWN,
          [this]( wxMouseEvent& aEvent )
          {
              if( aEvent.GetY() < FromDIP( 34 ) )
              {
                  m_open = !m_open;
                  fit();
              }
          } );
    Bind( wxEVT_MOTION,
          [this]( wxMouseEvent& aEvent )
          {
              const int row = ( aEvent.GetY() - FromDIP( 40 ) ) / FromDIP( 24 );
              SetCursor( aEvent.GetY() < FromDIP( 34 ) ? wxCursor( wxCURSOR_HAND ) : wxNullCursor );

              // La tarea que no cabe en su línea se lee entera al pasar por encima.
              const wxString tip = aEvent.GetY() >= FromDIP( 40 ) && row < static_cast<int>( m_steps.size() )
                                           ? wxString::FromUTF8( m_steps[row].text )
                                           : wxString();

              if( tip != GetToolTipText() )
                  SetToolTip( tip );
          } );
    Hide();
}


void PLAN_LIST::fit()
{
    const int rows = m_open ? static_cast<int>( m_steps.size() ) : 0;
    SetMinSize( wxSize( -1, FromDIP( 36 ) + ( rows ? rows * FromDIP( 24 ) + FromDIP( 8 ) : 0 ) ) );
    Show( !m_steps.empty() );
    GetParent()->Layout();
    Refresh();
}


void PLAN_LIST::SetPlan( const std::vector<PLAN_STEP>& aSteps )
{
    if( m_steps.empty() )
        m_open = true;

    // Otra lista: la barra empieza de cero.
    if( m_steps.empty() || aSteps.empty() || m_steps.front().text != aSteps.front().text )
        m_shown = 0.0;

    m_steps = aSteps;
    m_part = 0.0;
    fit();

    if( !m_steps.empty() )
        m_timer.Start( 33 );
}


void PLAN_LIST::SetPart( double aPart )
{
    m_part = aPart;

    if( !m_steps.empty() )
        m_timer.Start( 33 );
}


void PLAN_LIST::SetWorking( bool aWorking )
{
    if( aWorking && !m_working )
        m_since = wxGetUTCTimeMillis();

    m_working = aWorking;
    m_part = aWorking ? m_part : 0.0;

    if( !m_steps.empty() )
        m_timer.Start( 33 );
}


void PLAN_LIST::onPaint()
{
    wxAutoBufferedPaintDC dc( this );
    const THEME&          theme = THEME::Get();
    dc.SetBackground( wxBrush( GetParent()->GetBackgroundColour() ) );
    dc.Clear();
    std::unique_ptr<wxGraphicsContext> gc( wxGraphicsContext::Create( dc ) );

    if( !gc || m_steps.empty() )
        return;

    const wxSize size = GetClientSize();
    const double pad = FromDIP( 12 );
    FillRoundRect( gc.get(), wxRect2DDouble( 0.5, 0.5, size.x - 1, size.y - 1 ), FromDIP( 8 ), theme.Bg1(), theme.Line() );

    const long     done = std::count_if( m_steps.begin(), m_steps.end(), []( const PLAN_STEP& s ) { return s.state == 'd'; } );
    const wxString count = wxString::Format( T( "%d de %d" ), static_cast<int>( done ), static_cast<int>( m_steps.size() ) );
    double         w = 0, h = 0;

    gc->SetFont( theme.BoldFont(), theme.Text() );
    gc->GetTextExtent( T( "Tareas" ), &w, &h );
    const double mid = FromDIP( 18 );
    gc->DrawText( T( "Tareas" ), pad, mid - h / 2 );
    const double left = pad + w + FromDIP( 12 );

    const double side = FromDIP( 12 );
    const double chevron = size.x - pad - side;
    gc->PushState();
    gc->Translate( chevron + side / 2, mid );

    if( m_open )
        gc->Rotate( M_PI );

    DrawIcon( gc.get(), ICON::CHEVRON_DOWN, wxRect2DDouble( -side / 2, -side / 2, side, side ), theme.Muted() );
    gc->PopState();

    gc->SetFont( theme.SmallFont(), theme.Muted() );
    gc->GetTextExtent( count, &w, &h );
    const double right = chevron - FromDIP( 10 ) - w;
    gc->DrawText( count, right, mid - h / 2 );

    if( right - left > FromDIP( 40 ) )
        Bar( gc.get(), wxRect2DDouble( left, mid - FromDIP( 2 ), right - left - FromDIP( 10 ), FromDIP( 4 ) ), m_shown, 0 );

    if( !m_open )
        return;

    const double icon = FromDIP( 14 );
    const double text = pad + icon + FromDIP( 9 );
    double       y = FromDIP( 36 );

    for( const PLAN_STEP& step : m_steps )
    {
        const double         row = FromDIP( 24 );
        const wxRect2DDouble box( pad, y + ( row - icon ) / 2, icon, icon );
        const bool           now = step.state == 'n';

        if( step.state == 'd' )
        {
            DrawIcon( gc.get(), ICON::CHECK, box, theme.Ok() );
        }
        else if( now && m_working )
        {
            // Un arco que gira: aquí está ahora.
            const double turn = 2 * M_PI * std::fmod( Seconds( m_since ) / 1.1, 1.0 );
            wxGraphicsPath path = gc->CreatePath();
            path.AddArc( pad + icon / 2, y + row / 2, icon / 2 - 1, turn, turn + 4.2, true );
            gc->SetPen( gc->CreatePen( wxGraphicsPenInfo( theme.Accent() ).Width( FromDIP( 2 ) ).Cap( wxCAP_ROUND ) ) );
            gc->StrokePath( path );
        }
        else
        {
            gc->SetPen( gc->CreatePen( wxGraphicsPenInfo( now ? theme.Accent() : theme.Dim() ).Width( FromDIP( 3 ) / 2.0 ) ) );
            gc->SetBrush( *wxTRANSPARENT_BRUSH );
            gc->DrawEllipse( pad + 1, box.m_y + 1, icon - 2, icon - 2 );
        }

        gc->SetFont( now ? theme.BoldFont() : theme.Font(), now ? theme.Text() : theme.Muted() );
        dc.SetFont( now ? theme.BoldFont() : theme.Font() );
        const wxString line = wxControl::Ellipsize( wxString::FromUTF8( step.text ), dc, wxELLIPSIZE_END,
                                                    static_cast<int>( size.x - text - pad ), wxELLIPSIZE_FLAGS_NONE );
        gc->GetTextExtent( line, &w, &h );
        gc->DrawText( line, text, y + ( row - h ) / 2 );
        y += row;
    }
}


// ---- abajo a la izquierda del dibujo ----

class WORK_CHIP : public FLOAT_CARD
{
public:
    WORK_CHIP( wxWindow* aCanvas, bool aFollow ) : FLOAT_CARD( aCanvas, 33 ), m_button( aFollow ) {}

    void Begin()
    {
        m_since = wxGetUTCTimeMillis();
        m_text = T( "Pensando…" );
        m_detail.clear();
        m_share = m_shown = -1;
        m_wide = 0;
        Appear();
    }

    void SetText( const wxString& aText, const wxString& aDetail )
    {
        m_text = aText;
        m_detail = aDetail;
    }

    void SetDetail( const wxString& aDetail ) { m_detail = aDetail; }

    void SetShare( double aShare )
    {
        m_share = aShare;

        if( m_shown < 0 || aShare < m_shown )
            m_shown = aShare;
    }

    void SetFollowing( bool aOn ) { m_following = aOn; }
    void SetButton( bool aOn ) { m_button = aOn; }

    std::function<void( bool )> OnFollow;

protected:
    void Tick() override
    {
        m_shown = Toward( m_shown, m_share );

        // El ancho sigue al texto, sin saltos.
        const double want = left() + std::max( wide( m_text, THEME::Get().BoldFont() ), wide( m_detail, THEME::Get().SmallFont() ) )
                            + FromDIP( 20 ) + ( m_button ? button() + FromDIP( 6 ) : 0 );
        const double goal = std::clamp( want, static_cast<double>( FromDIP( 210 ) ), static_cast<double>( FromDIP( 480 ) ) );
        m_wide = m_wide <= 0 || std::abs( goal - m_wide ) < 1 ? goal : m_wide + ( goal - m_wide ) * 0.2;
    }

    double Radius() const override { return FromDIP( 26 ); }

    /// En su esquina, sin salirse de un dibujo estrecho.
    wxRect Seat() override
    {
        const wxRect area = Area();
        const int    gap = FromDIP( 20 ), high = FromDIP( 52 );

        if( area.width < FromDIP( 180 ) )
            return wxRect();        // el panel está escondido

        return wxRect( area.x + gap, area.GetBottom() + 1 - high - gap,
                       std::min( static_cast<int>( std::lround( m_wide ) ), area.width - 2 * gap ), high );
    }

    void Draw( wxGraphicsContext* aGc, const wxRect2DDouble& aBox ) override
    {
        const THEME& theme = THEME::Get();
        const double t = Seconds( m_since );
        const double mid = aBox.m_y + aBox.m_height / 2;

        // El logo, con lo que lleva hecho en un anillo fino a su alrededor.
        const double r = FromDIP( 17 ), cx = aBox.m_x + FromDIP( 27 );
        ring( aGc, cx, mid, r, 0, 1, theme.Line() );

        if( m_shown < 0 )
            ring( aGc, cx, mid, r, t * 0.55, 0.22, theme.Accent() );
        else if( m_shown > 0 )
            ring( aGc, cx, mid, r, 0, std::max( 0.02, std::min( 1.0, m_shown ) ), theme.Accent() );

        const double side = FromDIP( 20 );
        const wxRect2DDouble mark( cx - side / 2, mid - side / 2, side, side );
        TRACE_FRAME          still;
        still.via = 0;
        const wxColour       ink = theme.Text();
        DrawTraceMark( aGc, mark, wxColour( ink.Red(), ink.Green(), ink.Blue(), 50 ), still );     // siempre se reconoce
        DrawTraceMark( aGc, mark, ink, TraceLoaderFrame( t ) );

        double end = aBox.m_x + aBox.m_width - FromDIP( 20 );

        if( m_button )
        {
            const double         high = FromDIP( 32 );
            const wxRect2DDouble pill( aBox.m_x + aBox.m_width - button() - FromDIP( 10 ), mid - high / 2, button(), high );
            FillRoundRect( aGc, pill, high / 2, wxColour( ink.Red(), ink.Green(), ink.Blue(), Over( pill ) ? 38 : 18 ) );
            aGc->SetFont( theme.Font(), ink );
            double w = 0, h = 0;
            aGc->GetTextExtent( label(), &w, &h );
            aGc->DrawText( label(), pill.m_x + ( pill.m_width - w ) / 2, mid - h / 2 );
            m_spots.push_back( { pill, [this]() { if( OnFollow ) OnFollow( !m_following ); } } );
            end = pill.m_x - FromDIP( 12 );
        }

        const double x = aBox.m_x + left(), room = end - x;
        double       w = 0, h = 0, h2 = 0;
        aGc->SetFont( theme.SmallFont(), theme.Muted() );
        aGc->GetTextExtent( wxS( "X" ), &w, &h2 );
        aGc->SetFont( theme.BoldFont(), theme.Text() );
        aGc->GetTextExtent( wxS( "X" ), &w, &h );
        const double top = m_detail.IsEmpty() ? mid - h / 2 : mid - ( h + h2 ) / 2;
        DrawShimmer( aGc, shorten( m_text, theme.BoldFont(), room ), theme.BoldFont(), x, top, t );

        if( !m_detail.IsEmpty() )
        {
            aGc->SetFont( theme.SmallFont(), theme.Muted() );
            aGc->DrawText( shorten( m_detail, theme.SmallFont(), room ), x, top + h );
        }
    }

private:
    /// Lo que se hace al pulsar: la persona sigue a lo suyo, o vuelve a mirar a la IA.
    wxString label() const { return m_following ? T( "Seguir trabajando" ) : T( "Ver a la IA" ); }

    double left() const { return FromDIP( 56 ); }

    double wide( const wxString& aText, const wxFont& aFont ) const
    {
        int w = 0, h = 0;
        GetTextExtent( aText, &w, &h, nullptr, nullptr, &aFont );
        return w * 1.04;        // el texto suavizado ocupa algo más
    }

    double button() const { return wide( label(), THEME::Get().Font() ) + FromDIP( 28 ); }

    wxString shorten( const wxString& aText, const wxFont& aFont, double aRoom ) const
    {
        wxClientDC dc( const_cast<WORK_CHIP*>( this ) );
        dc.SetFont( aFont );
        return wxControl::Ellipsize( aText, dc, wxELLIPSIZE_END, static_cast<int>( aRoom / 1.04 ) + 1, wxELLIPSIZE_FLAGS_NONE );
    }

    /// Un arco desde arriba; aFrom y aShare, en vueltas.
    void ring( wxGraphicsContext* aGc, double aX, double aY, double aRadius, double aFrom, double aShare, const wxColour& aColor )
    {
        const double   start = 2 * M_PI * ( std::fmod( aFrom, 1.0 ) - 0.25 );
        wxGraphicsPath path = aGc->CreatePath();

        if( aShare >= 1 )
            path.AddCircle( aX, aY, aRadius );
        else
            path.AddArc( aX, aY, aRadius, start, start + 2 * M_PI * aShare, true );

        aGc->SetPen( aGc->CreatePen( wxGraphicsPenInfo( aColor ).Width( FromDIP( 20 ) / 10.0 ).Cap( wxCAP_ROUND ) ) );
        aGc->StrokePath( path );
    }

    wxLongLong m_since = 0;
    wxString   m_text, m_detail;
    double     m_share = -1, m_shown = -1;
    double     m_wide = 0;
    bool       m_button;
    bool       m_following = true;
};


// ---- lo que lee ----

class PAGE_CARD : public FLOAT_CARD
{
public:
    explicit PAGE_CARD( wxWindow* aCanvas ) : FLOAT_CARD( aCanvas, 50 ) {}

    void Begin()
    {
        m_away = false;
        away();
    }

    /// Investigando se ve qué busca aunque todavía no haya página; dibujando, la última se retira.
    void Work( bool aReads, const std::string& aKind, const wxString& aText, const wxString& aDetail )
    {
        m_reads = aReads;
        m_kind = aKind;
        m_text = aText;
        m_detail = aDetail;

        if( aReads )
            appear();
        else if( Up() && !m_until )
            m_until = wxGetUTCTimeMillis().GetValue() + LINGER_MS + PAGE_MS * static_cast<long long>( m_queue.size() );
    }

    void Add( const READ_PAGE& aPage, bool aFirst )
    {
        if( m_away )
            return;

        if( aFirst )
            m_queue.clear();

        m_queue.push_back( aPage );

        if( !m_reads && !m_until )
            m_until = wxGetUTCTimeMillis().GetValue() + LINGER_MS;

        appear();
    }

protected:
    void Tick() override
    {
        const long long now = wxGetUTCTimeMillis().GetValue();

        if( !m_queue.empty() && now - m_turned >= PAGE_MS )
        {
            m_page = m_queue.front();
            m_queue.pop_front();
            m_scaled = wxBitmap();
            m_turned = now;
        }

        if( m_until && now > m_until && m_queue.empty() )
            away();
    }

    wxRect Seat() override
    {
        const wxSize area = Canvas()->GetClientSize();
        const int    gap = FromDIP( 20 ), in = FromDIP( 10 );

        if( area.x < FromDIP( 420 ) || area.y < FromDIP( 320 ) )
            return wxRect();        // no hay sitio: taparía el dibujo

        wxSize size( FromDIP( 280 ), FromDIP( 180 ) );

        if( m_page.image.IsOk() )
        {
            // La hoja entera, tan grande como se pueda dejando ver dónde se dibuja.
            const double wide = area.x * 0.44, high = area.y - 3 * gap - FromDIP( 52 ) - head() - in;
            const double fit = std::min( wide / m_page.image.GetWidth(), high / m_page.image.GetHeight() );
            size = wxSize( std::max( FromDIP( 220 ), static_cast<int>( m_page.image.GetWidth() * fit ) + 2 * in ),
                           static_cast<int>( m_page.image.GetHeight() * fit ) + head() + in );
        }

        return wxRect( area.x - size.x - gap, gap, size.x, size.y );
    }

    void Draw( wxGraphicsContext* aGc, const wxRect2DDouble& aBox ) override
    {
        const THEME& theme = THEME::Get();
        const double t = Seconds( m_began );
        const double icon = FromDIP( 16 ), in = FromDIP( 10 ), mid = aBox.m_y + head() / 2.0;
        const bool   page = m_page.image.IsOk();
        DrawActivity( aGc, page ? "sheet" : m_kind, wxRect2DDouble( aBox.m_x + FromDIP( 14 ), mid - icon / 2, icon, icon ), t,
                      theme.Text(), theme.Accent() );
        title( aGc, page ? m_page.title : m_text, aBox.m_x + FromDIP( 38 ), mid, aBox.m_width - FromDIP( 78 ), false );

        // La equis: solo se marca al pasar por encima.
        const double         c = FromDIP( 26 );
        const wxRect2DDouble close( aBox.m_x + aBox.m_width - c - FromDIP( 6 ), mid - c / 2, c, c );
        const wxColour       ink = theme.Text();

        if( Over( close ) )
            FillRoundRect( aGc, close, c / 2, wxColour( ink.Red(), ink.Green(), ink.Blue(), 30 ) );

        const double x = FromDIP( 14 );
        DrawIcon( aGc, ICON::CLOSE, wxRect2DDouble( close.m_x + ( c - x ) / 2, close.m_y + ( c - x ) / 2, x, x ), theme.Muted() );
        m_spots.push_back( { close, [this]() { m_away = true; away(); } } );

        if( page )
        {
            sheet( aGc, wxRect2DDouble( aBox.m_x + in, aBox.m_y + head(), aBox.m_width - 2 * in, aBox.m_height - head() - in ) );
        }
        else
        {
            const double big = FromDIP( 74 );
            DrawActivity( aGc, m_kind, wxRect2DDouble( aBox.m_x + ( aBox.m_width - big ) / 2, aBox.m_y + head() + FromDIP( 8 ), big, big ),
                          t, theme.Text(), theme.Accent() );
            title( aGc, m_detail, aBox.m_x + FromDIP( 14 ), aBox.m_y + aBox.m_height - FromDIP( 26 ), aBox.m_width - FromDIP( 28 ), true );
        }
    }

private:
    int head() const { return FromDIP( 42 ); }

    void away()
    {
        Leave();
        m_queue.clear();
        m_page = {};
        m_scaled = wxBitmap();
        m_until = 0;
        m_turned = 0;
    }

    void appear()
    {
        if( m_away || !Canvas() )
            return;

        if( m_reads )
            m_until = 0;

        if( !Up() )
            m_began = wxGetUTCTimeMillis();

        Appear();
    }

    /// Una línea centrada en aMid; aCenter la centra también a lo ancho.
    void title( wxGraphicsContext* aGc, const wxString& aText, double aX, double aMid, double aRoom, bool aCenter )
    {
        const THEME& theme = THEME::Get();
        const wxFont font = aCenter ? theme.Font() : theme.BoldFont();
        wxClientDC   dc( this );
        dc.SetFont( font );
        const wxString text = wxControl::Ellipsize( aText, dc, aCenter ? wxELLIPSIZE_END : wxELLIPSIZE_MIDDLE, static_cast<int>( aRoom / 1.04 ), wxELLIPSIZE_FLAGS_NONE );
        double         w = 0, h = 0;
        aGc->SetFont( font, aCenter ? theme.Muted() : theme.Text() );
        aGc->GetTextExtent( text, &w, &h );
        aGc->DrawText( text, aCenter ? aX + ( aRoom - w ) / 2 : aX, aMid - h / 2 );
    }

    /// La página centrada en aRoom, con las esquinas suaves y la franja por donde va leyendo.
    void sheet( wxGraphicsContext* aGc, const wxRect2DDouble& aRoom )
    {
        const double fit = std::min( aRoom.m_width / m_page.image.GetWidth(), aRoom.m_height / m_page.image.GetHeight() );
        const wxSize size( static_cast<int>( m_page.image.GetWidth() * fit ), static_cast<int>( m_page.image.GetHeight() * fit ) );

        if( size.x < 8 || size.y < 8 )
            return;

        if( !m_scaled.IsOk() || m_scaled.GetWidth() != size.x )
        {
            wxImage fitted = m_page.image.Scale( size.x, size.y, wxIMAGE_QUALITY_HIGH );
            RoundCorners( fitted, FromDIP( 8 ) );
            m_scaled = wxBitmap( fitted );
        }

        const double x = std::floor( aRoom.m_x + ( aRoom.m_width - size.x ) / 2 ), y = std::floor( aRoom.m_y );
        aGc->DrawBitmap( m_scaled, x, y, size.x, size.y );

        const double part = std::min( 1.0, ( wxGetUTCTimeMillis().GetValue() - m_turned ) / static_cast<double>( PAGE_MS ) );

        if( m_reads && part < 1.0 )
        {
            const wxColour a = THEME::Get().Accent();
            const double   high = FromDIP( 46 ), at = y + ( size.y - high ) * part;
            aGc->SetPen( *wxTRANSPARENT_PEN );
            aGc->SetBrush( aGc->CreateLinearGradientBrush( 0, at, 0, at + high, wxColour( a.Red(), a.Green(), a.Blue(), 0 ),
                                                           wxColour( a.Red(), a.Green(), a.Blue(), 90 ) ) );
            aGc->DrawRectangle( x, at, size.x, high );
        }
    }

    std::deque<READ_PAGE> m_queue;
    READ_PAGE             m_page;
    wxBitmap              m_scaled;
    std::string           m_kind;
    wxString              m_text, m_detail;
    wxLongLong            m_began = 0;
    long long             m_turned = 0;      ///< cuándo se pasó a esta página
    long long             m_until = 0;       ///< cuándo se retira; 0 si sigue leyendo
    bool                  m_reads = false;
    bool                  m_away = false;    ///< la persona la cerró en esta respuesta
};


WORK_VIEW::WORK_VIEW( wxWindow* aCanvas, std::function<wxRect()> aBeside ) :
        m_canvas( aCanvas ),
        m_chip( new WORK_CHIP( aCanvas, !aBeside ) ),
        m_page( new PAGE_CARD( aCanvas ) ),
        m_board( new RESEARCH_BOARD( aCanvas, aBeside ? aBeside : [aCanvas]() { return wxRect( aCanvas->GetClientSize() ); } ) ),
        m_beside( static_cast<bool>( aBeside ) )
{
    m_chip->Where = aBeside;

    if( m_beside )
        m_board->SetTabbed();

    m_board->OnShown = [this]() { m_chip->Front(); };
    m_chip->OnFollow = [this]( bool aOn )
    {
        SetFollowing( aOn );

        if( OnFollow )
            OnFollow( aOn );
    };
}


WORK_VIEW::~WORK_VIEW()
{
    if( !m_canvas || m_canvas->IsBeingDeleted() )
        return;

    m_board->OnShown = nullptr;
    m_chip->Destroy();
    m_page->Destroy();
    m_board->Destroy();
}


void WORK_VIEW::Begin( bool aCover )
{
    m_page->Begin();

    if( !m_beside )
        m_board->Leave();

    if( aCover )
    {
        m_board->Work( false, "think", T( "Preparando el trabajo" ), wxEmptyString );
        m_board->Open();
        m_board->SetHidden( false );
    }

    // Lo de otra respuesta no vuelve solo: la mesa se enseña cuando en esta se lee algo.
    m_reading = aCover;
    m_aside = false;
    m_chip->SetButton( !m_beside || aCover );
    m_chip->Begin();
    tell();
}


bool WORK_VIEW::Covering() const
{
    return m_board->Up();
}


bool WORK_VIEW::HasResearch() const
{
    return m_beside && m_board->Any();
}


void WORK_VIEW::ShowResearch( bool aShow )
{
    m_aside = !aShow;

    if( aShow && !m_board->Up() )
        m_board->Return();

    m_board->SetHidden( !aShow );
    tell();
}


bool WORK_VIEW::ResearchShown() const
{
    return m_board->Up() && !m_board->Hidden();
}


void WORK_VIEW::tell()
{
    if( std::exchange( m_told, ResearchShown() ) != ResearchShown() && OnResearch )
        OnResearch( m_told );
}


void WORK_VIEW::SetPages( std::function<void( const wxString&, int, std::function<void( const wxImage&, int, int )> )> aAsk )
{
    m_board->AskPage = std::move( aAsk );
}


void WORK_VIEW::Uncover()
{
    m_board->Leave();
}


void WORK_VIEW::End( bool aStopped )
{
    m_chip->Leave();
    m_page->Begin();

    // En la ventana principal, lo que investigó se queda para repasarlo.
    if( m_beside && m_board->Up() && m_board->Any() )
    {
        m_board->Finish( aStopped );
        m_board->SetHidden( m_aside || ( !m_reading && m_board->Hidden() ) );
    }
    else
    {
        m_board->Leave();
    }

    m_reading = false;
    tell();
}


void WORK_VIEW::Step( const std::string& aKind, const wxString& aText, const wxString& aDetail )
{
    if( !m_chip->Up() )
        Begin( false );

    const bool reads = aKind == "web" || aKind == "sheet" || aKind == "parts";
    m_chip->SetText( aText, aDetail );

    // En la ventana principal no hay dibujo que tapar: al empezar a investigar se abre la mesa.
    if( reads && m_beside )
    {
        m_reading = true;
        m_board->Open();
        m_board->SetHidden( !m_following || m_aside );
        m_chip->SetButton( true );
        tell();
    }

    m_board->Work( reads, aKind, aText, aDetail );

    if( !m_board->Up() )
        m_page->Work( reads, aKind, aText, aDetail );
}


void WORK_VIEW::Detail( const wxString& aDetail )
{
    m_chip->SetDetail( aDetail );
}


void WORK_VIEW::Progress( double aShare )
{
    m_chip->SetShare( aShare );
}


void WORK_VIEW::Page( const READ_PAGE& aPage, bool aFirst )
{
    if( m_board->Up() )
        m_board->Add( aPage );
    else if( !m_beside )
        m_page->Add( aPage, aFirst );
}


void WORK_VIEW::SetFollowing( bool aOn )
{
    m_following = aOn;
    m_chip->SetFollowing( aOn );

    if( m_beside )
    {
        m_aside = !aOn;
        m_board->SetHidden( !aOn || ( !m_reading && m_board->Hidden() ) );
        tell();
    }
}

} // namespace AI_DOCK
