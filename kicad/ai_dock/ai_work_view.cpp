/*
 * KiCad AI - paneles nativos de IA para KiCad
 * Copyright (C) 2026 Niko Vanetti y colaboradores
 * SPDX-License-Identifier: GPL-3.0-or-later
 */

#include "ai_work_view.h"

#include "ai_activity.h"
#include "ai_dock_theme.h"
#include "ai_dock_widgets.h"

#include <algorithm>
#include <cmath>
#include <memory>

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

class WORK_CHIP : public wxWindow
{
public:
    WORK_CHIP( wxWindow* aCanvas, bool aSkip ) : wxWindow( aCanvas, wxID_ANY ), m_timer( this )
    {
        SetBackgroundStyle( wxBG_STYLE_PAINT );
        SetBackgroundColour( THEME::Get().Bg1() );
        SetFont( THEME::Get().Font() );
        m_button = new FLAT_BUTTON( this, wxID_ANY, T( "Saltar" ), FLAT_BUTTON::KIND::SECONDARY );
        SetFollowing( true );
        m_button->Show( aSkip );

        Bind( wxEVT_PAINT, [this]( wxPaintEvent& ) { onPaint(); } );
        Bind( wxEVT_TIMER,
              [this]( wxTimerEvent& )
              {
                  m_shown = Toward( m_shown, m_share );
                  Refresh( false );
              } );
        Bind( wxEVT_SIZE, [this]( wxSizeEvent& e ) { seat(); e.Skip(); } );
        m_button->Bind( wxEVT_BUTTON,
                        [this]( wxCommandEvent& )
                        {
                            if( OnFollow )
                                OnFollow( !m_following );
                        } );
        Hide();
    }

    void Begin()
    {
        m_since = wxGetUTCTimeMillis();
        m_text = T( "Pensando…" );
        m_detail.clear();
        m_share = m_shown = -1;
        Place();
        Show();
        Raise();
        m_timer.Start( 33 );
    }

    void End()
    {
        m_timer.Stop();
        Hide();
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

    void SetFollowing( bool aOn )
    {
        m_following = aOn;
        m_button->SetLabel( aOn ? T( "Saltar" ) : T( "Seguir a la IA" ) );
        m_button->SetToolTip( aOn ? T( "Dibuja de una vez, sin mover la vista" )
                                  : T( "La vista vuelve a ir donde trabaja la IA" ) );
        seat();
    }

    /// En su esquina, sin salirse de un dibujo estrecho.
    void Place()
    {
        const wxSize area = GetParent()->GetClientSize();
        const int    gap = FromDIP( 14 );
        const wxSize size( std::min( FromDIP( 420 ), area.x - 2 * gap ), FromDIP( 58 ) );
        SetSize( gap, area.y - size.y - gap, size.x, size.y );
    }

    std::function<void( bool )> OnFollow;

private:
    void seat()
    {
        const wxSize size = GetClientSize(), want = m_button->GetBestSize();
        m_button->SetSize( size.x - want.x - FromDIP( 10 ), ( size.y - FromDIP( 6 ) - want.y ) / 2, want.x, want.y );
    }

    void onPaint()
    {
        wxAutoBufferedPaintDC dc( this );
        const THEME&          theme = THEME::Get();
        dc.SetBackground( wxBrush( theme.Bg1() ) );
        dc.Clear();
        std::unique_ptr<wxGraphicsContext> gc( wxGraphicsContext::Create( dc ) );

        if( !gc )
            return;

        const wxSize size = GetClientSize();
        const double t = Seconds( m_since );
        gc->SetPen( wxPen( theme.Line() ) );
        gc->SetBrush( *wxTRANSPARENT_BRUSH );
        gc->DrawRectangle( 0, 0, size.x - 1, size.y - 1 );

        const double side = FromDIP( 28 );
        const double mid = ( size.y - FromDIP( 6 ) ) / 2.0;
        DrawTraceMark( gc.get(), wxRect2DDouble( FromDIP( 13 ), mid - side / 2 + FromDIP( 2 ), side, side ), theme.Text(),
                       TraceLoaderFrame( t ) );

        const int left = FromDIP( 56 );
        const int room = ( m_button->IsShown() ? m_button->GetPosition().x : size.x ) - FromDIP( 10 ) - left;
        double    w = 0, h = 0, h2 = 0;

        dc.SetFont( theme.BoldFont() );
        const wxString head = wxControl::Ellipsize( m_text, dc, wxELLIPSIZE_END, room, wxELLIPSIZE_FLAGS_NONE );
        dc.SetFont( theme.SmallFont() );
        const wxString more = wxControl::Ellipsize( m_detail, dc, wxELLIPSIZE_END, room, wxELLIPSIZE_FLAGS_NONE );

        gc->SetFont( theme.SmallFont(), theme.Muted() );
        gc->GetTextExtent( more.IsEmpty() ? wxString( wxS( "X" ) ) : more, &w, &h2 );
        gc->SetFont( theme.BoldFont(), theme.Text() );
        gc->GetTextExtent( head, &w, &h );
        const double top = more.IsEmpty() ? mid - h / 2 : mid - ( h + h2 ) / 2;
        gc->DrawText( head, left, top );
        gc->SetFont( theme.SmallFont(), theme.Muted() );
        gc->DrawText( more, left, top + h );

        Bar( gc.get(), wxRect2DDouble( 1, size.y - FromDIP( 5 ), size.x - 3, FromDIP( 4 ) ), m_shown, t );
    }

    FLAT_BUTTON* m_button;
    wxTimer      m_timer;
    wxLongLong   m_since = 0;
    wxString     m_text, m_detail;
    double       m_share = -1, m_shown = -1;
    bool         m_following = true;
};


// ---- lo que lee ----

class PAGE_CARD : public wxWindow
{
public:
    explicit PAGE_CARD( wxWindow* aCanvas ) : wxWindow( aCanvas, wxID_ANY ), m_timer( this )
    {
        SetBackgroundStyle( wxBG_STYLE_PAINT );
        SetBackgroundColour( THEME::Get().Bg1() );
        SetFont( THEME::Get().Font() );
        m_close = new FLAT_BUTTON( this, wxID_ANY, wxEmptyString, FLAT_BUTTON::KIND::GHOST, ICON::CLOSE );
        m_close->SetSquare( FromDIP( 24 ) );
        m_close->SetToolTip( T( "Ocultar lo que lee la IA" ) );
        m_close->Bind( wxEVT_BUTTON,
                       [this]( wxCommandEvent& )
                       {
                           m_away = true;
                           m_cover = false;
                           leave();
                       } );
        Bind( wxEVT_PAINT, [this]( wxPaintEvent& ) { onPaint(); } );
        Bind( wxEVT_TIMER, [this]( wxTimerEvent& ) { step(); } );
        Hide();
    }

    void Begin( bool aCover )
    {
        m_away = false;
        m_cover = false;
        leave();
        m_cover = aCover;

        if( aCover )
        {
            m_kind = "think";
            m_text = T( "Preparando el trabajo" );
            m_detail.clear();
            appear();
        }
    }

    bool Covering() const { return m_cover; }

    /// Ya hay algo dibujado: la hoja queda a la vista.
    void Uncover()
    {
        m_cover = false;
        m_scaled = wxBitmap();

        if( m_reads && IsShown() )
            Place();
        else
            leave();
    }

    /// Investigando se ve qué busca aunque todavía no haya página; dibujando, la última se retira.
    void Work( bool aReads, const std::string& aKind, const wxString& aText, const wxString& aDetail )
    {
        m_reads = aReads;
        m_kind = aKind;
        m_text = aText;
        m_detail = aDetail;

        if( aReads || m_cover )
            appear();
        else if( IsShown() && !m_until )
            m_until = wxGetUTCTimeMillis().GetValue() + LINGER_MS + PAGE_MS * static_cast<long long>( m_queue.size() );
    }

    void Add( const wxString& aTitle, int aPage, const wxString& aFile, bool aFirst )
    {
        if( aFirst )
            m_queue.clear();

        wxLogNull quiet;
        wxImage   image;

        if( m_away || !image.LoadFile( aFile, wxBITMAP_TYPE_PNG ) )
            return;

        m_queue.push_back( { wxString::Format( T( "%s · página %d" ), aTitle, aPage ), image } );

        if( !m_reads && !m_until )
            m_until = wxGetUTCTimeMillis().GetValue() + LINGER_MS;

        appear();
    }

    void leave()
    {
        m_timer.Stop();
        m_queue.clear();
        m_page = {};
        m_scaled = wxBitmap();
        m_until = 0;
        m_turned = 0;
        Hide();
    }

    void Place()
    {
        const wxSize area = GetParent()->GetClientSize();
        const int    gap = FromDIP( 14 );

        if( m_cover )
        {
            SetSize( 0, 0, area.x, area.y );
            m_close->SetPosition( wxPoint( area.x - FromDIP( 28 ), ( head() - FromDIP( 24 ) ) / 2 ) );
            return;
        }

        wxSize       size( std::min( FromDIP( 300 ), area.x - 2 * gap ), FromDIP( 190 ) );

        if( m_page.image.IsOk() )
        {
            // La hoja entera, tan grande como se pueda dejando ver dónde se dibuja.
            const double wide = area.x * 0.46, high = area.y - 3 * gap - FromDIP( 58 ) - head();
            const double fit = std::min( wide / m_page.image.GetWidth(), high / m_page.image.GetHeight() );
            size = wxSize( std::max( FromDIP( 220 ), static_cast<int>( m_page.image.GetWidth() * fit ) + 2 ),
                           static_cast<int>( m_page.image.GetHeight() * fit ) + head() + 1 );
        }

        SetSize( area.x - size.x - gap, gap, size.x, size.y );
        m_close->SetPosition( wxPoint( size.x - FromDIP( 28 ), ( head() - FromDIP( 24 ) ) / 2 ) );
    }

private:
    struct PAGE
    {
        wxString title;
        wxImage  image;
    };

    int head() const { return FromDIP( 32 ); }

    void appear()
    {
        if( m_away )
            return;

        if( m_reads || m_cover )
            m_until = 0;

        if( !IsShown() )
        {
            const wxSize area = GetParent()->GetClientSize();

            if( !m_cover && ( area.x < FromDIP( 420 ) || area.y < FromDIP( 320 ) ) )
                return;             // no hay sitio: taparía el dibujo

            m_since = wxGetUTCTimeMillis();
            step();
            Place();
            Show();

            if( !m_cover )
                Raise();
        }

        m_timer.Start( 33 );
    }

    void step()
    {
        const long long now = wxGetUTCTimeMillis().GetValue();

        if( !m_queue.empty() && now - m_turned >= PAGE_MS )
        {
            m_page = m_queue.front();
            m_queue.pop_front();
            m_scaled = wxBitmap();
            m_turned = now;
            Place();
        }
        else if( m_cover && !m_reads && m_page.image.IsOk() && m_queue.empty() && now - m_turned >= PAGE_MS + LINGER_MS )
        {
            m_page = {};        // ya no lee: se ve lo que hace ahora
        }

        if( m_until && now > m_until && m_queue.empty() )
            leave();
        else
            Refresh( false );
    }

    void onPaint()
    {
        wxAutoBufferedPaintDC dc( this );
        const THEME&          theme = THEME::Get();
        dc.SetBackground( wxBrush( theme.Bg1() ) );
        dc.Clear();

        const wxSize size = GetClientSize();
        wxPoint      at( 1, head() );
        wxSize       sheet( size.x - 2, size.y - head() - 1 );

        if( m_cover && m_page.image.IsOk() )
        {
            // Centrada y entera, con sitio abajo para el cuadro de lo que hace.
            const int    gap = FromDIP( 14 );
            const double high = size.y - head() - gap;
            const double fit = std::min( ( size.x - 2.0 * gap ) / m_page.image.GetWidth(), high / m_page.image.GetHeight() );
            sheet = wxSize( static_cast<int>( m_page.image.GetWidth() * fit ),
                            static_cast<int>( m_page.image.GetHeight() * fit ) );
            at.x = ( size.x - sheet.x ) / 2;
        }

        if( m_page.image.IsOk() && sheet.x > 0 && sheet.y > 0 )
        {
            if( !m_scaled.IsOk() || m_scaled.GetWidth() != sheet.x )
                m_scaled = wxBitmap( m_page.image.Scale( sheet.x, sheet.y, wxIMAGE_QUALITY_HIGH ) );

            dc.DrawBitmap( m_scaled, at.x, at.y );
        }

        std::unique_ptr<wxGraphicsContext> gc( wxGraphicsContext::Create( dc ) );

        if( !gc )
            return;

        const double t = Seconds( m_since );
        const double icon = FromDIP( 16 );
        DrawActivity( gc.get(), m_page.image.IsOk() ? "sheet" : m_kind,
                      wxRect2DDouble( FromDIP( 10 ), ( head() - icon ) / 2.0, icon, icon ), t, theme.Text(), theme.Accent() );

        dc.SetFont( theme.BoldFont() );
        const wxString title = wxControl::Ellipsize( m_page.image.IsOk() ? m_page.title : m_text, dc, wxELLIPSIZE_END,
                                                     size.x - FromDIP( 68 ), wxELLIPSIZE_FLAGS_NONE );
        double         w = 0, h = 0;
        gc->SetFont( theme.BoldFont(), theme.Text() );
        gc->GetTextExtent( title, &w, &h );
        gc->DrawText( title, FromDIP( 34 ), ( head() - h ) / 2 );

        if( m_page.image.IsOk() )
        {
            // Una franja baja por la hoja: por ahí va leyendo.
            const double part = std::min( 1.0, ( wxGetUTCTimeMillis().GetValue() - m_turned ) / static_cast<double>( PAGE_MS ) );

            if( m_reads && part < 1.0 )
            {
                const wxColour a = theme.Accent();
                const double   high = FromDIP( 46 );
                const double   y = head() + ( sheet.y - high ) * part;
                gc->SetPen( *wxTRANSPARENT_PEN );
                gc->SetBrush( gc->CreateLinearGradientBrush( 0, y, 0, y + high, wxColour( a.Red(), a.Green(), a.Blue(), 0 ),
                                                             wxColour( a.Red(), a.Green(), a.Blue(), 90 ) ) );
                gc->DrawRectangle( at.x, y, sheet.x, high );
            }
        }
        else
        {
            const double big = FromDIP( m_cover ? 110 : 74 );
            const double top = m_cover ? ( size.y - big ) / 2 - FromDIP( 24 ) : head() + FromDIP( 14 );
            DrawActivity( gc.get(), m_kind, wxRect2DDouble( ( size.x - big ) / 2, top, big, big ), t, theme.Text(),
                          theme.Accent() );
            dc.SetFont( theme.Font() );
            const wxString more = wxControl::Ellipsize( m_detail, dc, wxELLIPSIZE_END, size.x - FromDIP( 28 ),
                                                        wxELLIPSIZE_FLAGS_NONE );
            gc->SetFont( theme.Font(), theme.Muted() );
            gc->GetTextExtent( more, &w, &h );
            gc->DrawText( more, ( size.x - w ) / 2, m_cover ? top + big + FromDIP( 14 ) : size.y - FromDIP( 26 ) - h / 2 );
        }

        gc->SetPen( wxPen( theme.Line() ) );
        gc->SetBrush( *wxTRANSPARENT_BRUSH );
        gc->DrawRectangle( 0, 0, size.x - 1, size.y - 1 );
    }

    FLAT_BUTTON*     m_close;
    wxTimer          m_timer;
    std::deque<PAGE> m_queue;
    PAGE             m_page;
    wxBitmap         m_scaled;
    std::string      m_kind;
    wxString         m_text, m_detail;
    wxLongLong       m_since = 0;
    long long        m_turned = 0;      ///< cuándo se pasó a esta página
    long long        m_until = 0;       ///< cuándo se retira; 0 si sigue leyendo
    bool             m_reads = false;
    bool             m_cover = false;   ///< ocupa el lienzo entero: todavía no hay nada dibujado
    bool             m_away = false;    ///< la persona la cerró en esta respuesta
};


WORK_VIEW::WORK_VIEW( wxWindow* aCanvas, bool aSkip ) :
        m_canvas( aCanvas ),
        m_chip( new WORK_CHIP( aCanvas, aSkip ) ),
        m_page( new PAGE_CARD( aCanvas ) )
{
    m_chip->OnFollow = [this]( bool aOn )
    {
        SetFollowing( aOn );

        if( OnFollow )
            OnFollow( aOn );
    };

    // Vive lo mismo que el lienzo: los dos cuadros son hijos suyos.
    aCanvas->Bind( wxEVT_SIZE,
                   [chip = wxWeakRef<WORK_CHIP>( m_chip ), page = wxWeakRef<PAGE_CARD>( m_page )]( wxSizeEvent& aEvent )
                   {
                       aEvent.Skip();

                       if( chip )
                           chip->Place();

                       if( page && page->IsShown() )
                           page->Place();
                   } );
}


WORK_VIEW::~WORK_VIEW()
{
    if( !m_canvas || m_canvas->IsBeingDeleted() )
        return;

    m_chip->Destroy();
    m_page->Destroy();
}


void WORK_VIEW::Begin( bool aCover )
{
    m_page->Begin( aCover );
    m_chip->Begin();
    m_chip->Raise();        // por encima de lo que investiga
}


bool WORK_VIEW::Covering() const
{
    return m_page->Covering();
}


void WORK_VIEW::Uncover()
{
    m_page->Uncover();
}


void WORK_VIEW::End()
{
    m_chip->End();
    m_page->Begin( false );
}


void WORK_VIEW::Step( const std::string& aKind, const wxString& aText, const wxString& aDetail )
{
    if( !m_chip->IsShown() )
        Begin( false );

    m_chip->SetText( aText, aDetail );
    m_page->Work( aKind == "web" || aKind == "sheet" || aKind == "parts", aKind, aText, aDetail );
}


void WORK_VIEW::Detail( const wxString& aDetail )
{
    m_chip->SetDetail( aDetail );
}


void WORK_VIEW::Progress( double aShare )
{
    m_chip->SetShare( aShare );
}


void WORK_VIEW::Page( const wxString& aTitle, int aPage, const wxString& aImage, bool aFirst )
{
    m_page->Add( aTitle, aPage, aImage, aFirst );
}


void WORK_VIEW::SetFollowing( bool aOn )
{
    m_chip->SetFollowing( aOn );
}

} // namespace AI_DOCK
