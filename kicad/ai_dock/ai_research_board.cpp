/*
 * KiCad AI - paneles nativos de IA para KiCad
 * Copyright (C) 2026 Niko Vanetti y colaboradores
 * SPDX-License-Identifier: GPL-3.0-or-later
 */

#include "ai_research_board.h"
#include "ai_opening.h"

#include "ai_activity.h"
#include "ai_dock_theme.h"
#include "ai_float_card.h"

#include <algorithm>
#include <cmath>
#include <memory>

#include <wx/arrstr.h>
#include <wx/control.h>
#include <wx/dcbuffer.h>
#include <wx/dcclient.h>
#include <wx/dcmemory.h>

#ifdef __WXMSW__
#include <wx/msw/wrapwin.h>
#endif

namespace AI_DOCK
{

namespace
{

constexpr double SCAN_S = 0.6;      ///< lo que se ve la página antes del primer recorte
constexpr double MARK_S = 0.35;     ///< el recorte se marca en la página…
constexpr double FLY_S = 0.65;      ///< …y vuela a su sitio
constexpr double EACH_S = 0.7;      ///< entre un recorte y el siguiente
constexpr double REST_S = 0.7;      ///< con todos pegados, antes de pasar la página
constexpr int    TICK_MS = 16;
constexpr int    MARGIN = 18;       ///< alrededor de la tarjeta, para su sombra y su giro
constexpr double STAY_S = 3.0;      ///< la última página, cuando ya no lee


double Ease( double aX )
{
    const double x = std::clamp( aX, 0.0, 1.0 );
    return x < 0.5 ? 4 * x * x * x : 1 - std::pow( -2 * x + 2, 3 ) / 2;
}


wxColour Alpha( const wxColour& aColor, int aAlpha )
{
    return wxColour( aColor.Red(), aColor.Green(), aColor.Blue(), static_cast<unsigned char>( aAlpha ) );
}


void Centered( wxGraphicsContext* aGc, wxWindow* aWindow, const wxString& aText, const wxFont& aFont, const wxColour& aColor,
               double aX, double aY, double aRoom )
{
    wxClientDC dc( aWindow );
    dc.SetFont( aFont );
    const wxString text = wxControl::Ellipsize( aText, dc, wxELLIPSIZE_MIDDLE, static_cast<int>( aRoom ), wxELLIPSIZE_FLAGS_NONE );
    double         w = 0, h = 0;
    aGc->SetFont( aFont, aColor );
    aGc->GetTextExtent( text, &w, &h );
    aGc->DrawText( text, aX - w / 2, aY - h / 2 );
}

std::vector<wxString> Wrap( wxDC& aDc, const wxString& aText, int aRoom )
{
    std::vector<wxString> out;
    wxString              line;

    for( const wxString& word : wxSplit( aText, ' ', '\0' ) )
    {
        const wxString longer = line.IsEmpty() ? word : line + wxS( " " ) + word;

        if( !line.IsEmpty() && aDc.GetTextExtent( longer ).x > aRoom )
        {
            out.push_back( line );
            line = word;
        }
        else
        {
            line = longer;
        }
    }

    out.push_back( line );
    return out;
}


wxString PageName( const wxString& aPart, int aPage )
{
    return aPart + wxString::Format( T( " · página %d" ), aPage );
}

} // namespace


RESEARCH_BOARD::RESEARCH_BOARD( wxWindow* aCanvas, std::function<wxRect()> aArea ) :
        wxFrame( wxGetTopLevelParent( aCanvas ), wxID_ANY, wxEmptyString, wxDefaultPosition, wxSize( 1, 1 ),
                 wxFRAME_NO_TASKBAR | wxFRAME_FLOAT_ON_PARENT | wxBORDER_NONE ),
        m_canvas( aCanvas ),
        m_area( std::move( aArea ) ),
        m_timer( this )
{
    SetBackgroundStyle( wxBG_STYLE_PAINT );
#ifdef __WXMSW__
    const HWND hwnd = static_cast<HWND>( GetHandle() );
    ::SetWindowLongPtr( hwnd, GWL_EXSTYLE, ::GetWindowLongPtr( hwnd, GWL_EXSTYLE ) | WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW );
#endif
    Bind( wxEVT_PAINT, [this]( wxPaintEvent& ) { paint(); } );
    Bind( wxEVT_TIMER, [this]( wxTimerEvent& ) { step(); } );
    Bind( wxEVT_LEFT_DOWN, [this]( wxMouseEvent& e ) { press( e.GetPosition() ); } );
    Bind( wxEVT_MOUSEWHEEL,
          [this]( wxMouseEvent& e )
          {
              if( m_zoom.IsOk() )
              {
                  // De cerca se baja por la hoja; entera, se pasa de página.
                  if( m_close )
                  {
                      m_eye.m_y = std::clamp( m_eye.m_y - e.GetWheelRotation() / 120.0 * 0.06, 0.0, 1.0 );
                      m_zoomed = wxBitmap();
                      Refresh( false );
                  }
                  else
                  {
                      leaf( e.GetWheelRotation() < 0 ? 1 : -1 );
                  }

                  return;
              }

              // Al subir se deja de seguir a lo nuevo, aunque la IA siga pegando; al volver abajo, sigue.
              m_scroll = std::clamp( m_scroll - e.GetWheelRotation() * FromDIP( 80 ) / 120.0, 0.0, bottom() );
              m_stick = e.GetWheelRotation() < 0 && m_scroll >= goal() - 2;
              Refresh( false );
          } );
    Bind( wxEVT_MOTION,
          [this]( wxMouseEvent& e )
          {
              const wxPoint2DDouble at( e.GetPosition() );
              bool                  hand = m_zoom.IsOk() || ( !m_tabbed && closeBox().Contains( at ) ) || ( !m_stick && latest().Contains( at ) )
                            || ( m_page.image.IsOk() && pageRect().Contains( at ) );

              for( size_t i = 0; i < m_landed; ++i )
                  hand = hand || ( grid().clips.Contains( at ) && seen( m_pins[i] ).Contains( at ) );

              SetCursor( hand ? wxCursor( wxCURSOR_HAND ) : wxNullCursor );
          } );
}


double RESEARCH_BOARD::bottom() const
{
    return std::max( 0.0, m_full - grid().clips.m_height );
}


double RESEARCH_BOARD::goal() const
{
    return std::clamp( m_last + FromDIP( 24 ) - grid().clips.m_height, 0.0, bottom() );
}


wxRect2DDouble RESEARCH_BOARD::seen( const PINNED& aPin ) const
{
    const wxRect2DDouble in = grid().clips;
    return wxRect2DDouble( in.m_x + aPin.at.m_x, in.m_y + aPin.at.m_y - m_scroll, aPin.at.m_width, aPin.at.m_height );
}


wxRect2DDouble RESEARCH_BOARD::latest() const
{
    const wxRect2DDouble in = grid().clips;
    const double         side = FromDIP( 34 );
    return wxRect2DDouble( in.m_x + ( in.m_width - side ) / 2, in.m_y + in.m_height - side - FromDIP( 10 ), side, side );
}


wxRect2DDouble RESEARCH_BOARD::closeBox() const
{
    const double side = FromDIP( 28 );
    return wxRect2DDouble( GetClientSize().x - side - FromDIP( 10 ), FromDIP( 8 ), side, side );
}


/// Una captura se amplía; otro clic la devuelve a su sitio.
void RESEARCH_BOARD::press( const wxPoint& aAt )
{
    const wxPoint2DDouble at( aAt );

    if( m_zoom.IsOk() )
    {
        const wxSize         size = GetClientSize();
        const wxRect2DDouble picture( ( size.x - m_zoomed.GetWidth() ) / 2.0, ( size.y - m_zoomed.GetHeight() ) / 2.0 - FromDIP( 16 ),
                                      m_zoomed.GetWidth(), m_zoomed.GetHeight() );

        if( !m_zoomPath.IsEmpty() && ( arrow( false ).Contains( at ) || arrow( true ).Contains( at ) ) )
        {
            leaf( arrow( true ).Contains( at ) ? 1 : -1 );
            return;
        }

        if( m_zoomed.IsOk() && picture.Contains( at ) && !closeBox().Contains( at ) )
        {
            m_close = !m_close;
            m_eye = wxPoint2DDouble( ( at.m_x - picture.m_x ) / picture.m_width, ( at.m_y - picture.m_y ) / picture.m_height );
        }
        else
        {
            m_zoom = wxImage();
        }
    }
    else if( !m_stick && latest().Contains( at ) )
    {
        m_stick = true;
        return;
    }
    else if( !m_tabbed && closeBox().Contains( at ) )
    {
        Leave();
        return;
    }
    else if( m_page.image.IsOk() && pageRect().Contains( at ) )
    {
        look( m_page.image, m_page.part, m_page.page, m_page.path );
    }
    else
    {
        for( size_t i = 0; i < m_landed; ++i )
        {
            const PINNED& p = m_pins[i];

            if( !grid().clips.Contains( at ) || !seen( p ).Contains( at ) )
                continue;

            look( p.image, p.part, p.page, p.path );

            for( const wxString& note : p.notes )
                m_zoomNote << ( m_zoomNote.IsEmpty() ? wxString() : wxString( T( "   ·   " ) ) ) << note;
        }
    }

    m_zoomed = wxBitmap();
    Refresh( false );
}


void RESEARCH_BOARD::look( const wxImage& aImage, const wxString& aPart, int aPage, const wxString& aPath )
{
    m_zoom = aImage;
    m_zoomed = wxBitmap();
    m_zoomPart = aPart;
    m_zoomPage = aPage;
    m_zoomPages = 0;
    m_zoomPath = aPath;
    m_zoomNote.clear();
    m_close = false;
    ++m_zoomTurn;
}


wxRect2DDouble RESEARCH_BOARD::arrow( bool aNext ) const
{
    const wxSize size = GetClientSize();
    const double side = FromDIP( 34 );
    return wxRect2DDouble( size.x / 2.0 + ( aNext ? FromDIP( 56 ) : -FromDIP( 56 ) - side ), size.y - side - FromDIP( 14 ), side, side );
}


void RESEARCH_BOARD::leaf( int aStep )
{
    const int want = m_zoomPage + aStep;

    if( !AskPage || m_zoomPath.IsEmpty() || want < 1 || ( m_zoomPages && want > m_zoomPages ) )
        return;

    const int turn = ++m_zoomTurn;
    m_zoomPage = want;          // con la rueda se pasan varias sin esperar a cada una
    Refresh( false );
    AskPage( m_zoomPath, want,
             [this, turn]( const wxImage& aImage, int aPage, int aPages )
             {
                 if( turn != m_zoomTurn || !m_zoom.IsOk() || !aImage.IsOk() )
                     return;

                 m_zoom = aImage;
                 m_zoomed = wxBitmap();
                 m_zoomPage = aPage;
                 m_zoomPages = aPages;
                 m_zoomNote.clear();
                 Refresh( false );
             } );
}


void RESEARCH_BOARD::Finish( bool aStopped )
{
    if( aStopped )
    {
        m_queue.clear();
        m_pins.resize( m_landed );
        m_fresh = std::min( m_fresh, m_landed );
        arrange();
    }

    // Lo que quedaba por enseñar se pega ya, sin animación.
    while( !m_queue.empty() )
        turn();

    while( m_landed < m_pins.size() )
        settle();

    if( aStopped || m_page.image.IsOk() )
        m_turned = m_turned - wxLongLong( 60000 );     // la página se queda quieta

    m_reads = false;
    m_done = true;

    if( !m_page.image.IsOk() && m_queue.empty() )
    {
        m_page = m_before;
        m_sheet = m_layer = wxBitmap();
        Refresh( false );
    }
}


void RESEARCH_BOARD::Open()
{
    m_done = false;

    if( m_up )
        return;

    m_up = true;
    m_scroll = 0;
    m_stick = true;
    m_zoom = wxImage();
    m_sheet = wxBitmap();
    m_hidden = false;
    m_since = m_turned = wxGetUTCTimeMillis();
    m_pins.clear();
    m_heads.clear();
    m_marks.clear();
    m_landed = m_fresh = 0;
    m_flying = wxGraphicsBitmap();
    m_full = m_last = 0;
    m_page = m_before = {};
    m_layer = wxBitmap();
    m_timer.Start( TICK_MS );
    step();
}


void RESEARCH_BOARD::Return()
{
    m_up = true;
    m_hidden = false;
    Finish();
    m_timer.Start( TICK_MS );
    step();
}


void RESEARCH_BOARD::Leave()
{
    m_up = false;
    m_timer.Stop();
    m_queue.clear();
    Hide();
}


void RESEARCH_BOARD::SetHidden( bool aHidden )
{
    m_hidden = aHidden;

    if( m_up )
        step();
}


void RESEARCH_BOARD::Work( bool aReads, const std::string& aKind, const wxString& aText, const wxString& aDetail )
{
    m_reads = aReads;
    m_kind = aKind;
    m_text = aText;
    m_detail = aDetail;
}


void RESEARCH_BOARD::Add( const READ_PAGE& aPage )
{
    if( m_done )        // llegó tarde: ya se paró o ya acabó
        return;

    m_queue.push_back( aPage );

    if( m_queue.size() > 12 )       // la IA lee más deprisa de lo que se puede mirar
        m_queue.pop_front();
}


double RESEARCH_BOARD::now() const
{
    // Con páginas esperando, todo va más rápido.
    return ( wxGetUTCTimeMillis() - m_turned ).ToDouble() / 1000.0 * ( 1.0 + 0.2 * m_queue.size() );
}


double RESEARCH_BOARD::clipStart( int aIndex ) const
{
    return SCAN_S + aIndex * EACH_S;
}


double RESEARCH_BOARD::pageLasts() const
{
    return clipStart( static_cast<int>( m_pins.size() - m_fresh ) ) + FLY_S + REST_S;
}


/// La página a la izquierda y lo que se saca a la derecha; solo en un hueco muy estrecho van una debajo de la otra.
RESEARCH_BOARD::GRID RESEARCH_BOARD::grid() const
{
    const wxSize size = GetClientSize();
    const double edge = FromDIP( 18 ), top = FromDIP( 46 ), foot = FromDIP( 88 );
    GRID         g;

    if( size.x < FromDIP( 440 ) )
    {
        const double half = size.y * 0.42;
        g.sheet = wxRect2DDouble( size.x * 0.1, top, size.x * 0.8, half - top );
        g.clips = wxRect2DDouble( edge, half + edge, size.x - 2 * edge, size.y - half - edge - foot );
    }
    else
    {
        g.sheet = wxRect2DDouble( edge, top, size.x * 0.40, size.y - top - foot );
        g.clips = wxRect2DDouble( size.x * 0.40 + 3 * edge, top, size.x * 0.60 - 4 * edge, size.y - top - edge );
    }

    return g;
}


wxRect2DDouble RESEARCH_BOARD::pageRect() const
{
    const wxRect2DDouble in = grid().sheet;
    const double ratio = m_page.image.IsOk() ? static_cast<double>( m_page.image.GetWidth() ) / m_page.image.GetHeight() : 0.75;
    const double w = std::min( in.m_height * ratio, in.m_width );
    return wxRect2DDouble( in.m_x + ( in.m_width - w ) / 2, in.m_y + ( in.m_height - w / ratio ) / 2, w, w / ratio );
}


/// Por componente, en el orden en que se leyeron; dentro, cada tarjeta va a la columna más corta.
void RESEARCH_BOARD::arrange()
{
    // Dos por fila, y de alto lo justo para que se vean cuatro a la vez.
    const wxRect2DDouble view = grid().clips;
    const double         wide = view.m_width, gap = FromDIP( 16 ), pad = FromDIP( 7 ), head = FromDIP( 46 );
    const int            cols = wide > FromDIP( 900 ) ? 3 : 2;
    const double         card = ( wide - gap * ( cols - 1 ) ) / cols;
    const double         most = std::max<double>( FromDIP( 80 ), ( view.m_height - head ) / 2 - gap - FromDIP( 40 ) );
    wxClientDC           dc( this );
    dc.SetFont( THEME::Get().SmallFont() );
    const double row = dc.GetCharHeight() + FromDIP( 1 );

    std::vector<wxString> parts;

    for( const PINNED& p : m_pins )
    {
        if( std::find( parts.begin(), parts.end(), p.part ) == parts.end() )
            parts.push_back( p.part );
    }

    m_heads.clear();
    double y = 0;

    for( const wxString& part : parts )
    {
        m_heads.push_back( { part, y } );
        std::vector<double> ends( cols, y + head );

        for( size_t i = 0; i < m_pins.size(); ++i )
        {
            PINNED& p = m_pins[i];

            if( p.part != part )
                continue;

            const double room = card - 2 * pad;
            const double fit = std::min( { room / p.image.GetWidth(), most / p.image.GetHeight(), 1.5 } );
            const wxSize size( std::max( 1, static_cast<int>( p.image.GetWidth() * fit ) ),
                               std::max( 1, static_cast<int>( p.image.GetHeight() * fit ) ) );

            const size_t had = p.lines.size();
            p.lines.clear();

            for( const wxString& note : p.notes )
            {
                for( const wxString& line : Wrap( dc, note, static_cast<int>( room - FromDIP( 10 ) ) ) )
                    p.lines.push_back( line );
            }

            const auto column = std::min_element( ends.begin(), ends.end() );
            const double high = size.y + 2 * pad + ( p.lines.empty() ? 0 : p.lines.size() * row + FromDIP( 6 ) );
            p.at = wxRect2DDouble( ( column - ends.begin() ) * ( card + gap ), *column, card, high );
            *column += high + gap;

            const wxSize whole( static_cast<int>( card ) + 2 * FromDIP( MARGIN ), static_cast<int>( high ) + 2 * FromDIP( MARGIN ) );

            if( !p.card.IsOk() || p.card.GetSize() != whole || had != p.lines.size() )
                p.card = paintCard( p, size, static_cast<int>( i ) );
        }

        y = *std::max_element( ends.begin(), ends.end() ) + FromDIP( 14 );
    }

    m_full = y;
}


void RESEARCH_BOARD::settle()
{
    const PINNED& p = m_pins[m_landed++];
    m_last = p.at.m_y + p.at.m_height;
}


void RESEARCH_BOARD::turn()
{
    while( m_landed < m_pins.size() )
        settle();

    m_page = m_queue.front();
    m_queue.pop_front();
    m_turned = wxGetUTCTimeMillis();
    m_fresh = m_pins.size();
    m_flying = wxGraphicsBitmap();
    m_marks.clear();
    m_layer = m_sheet = wxBitmap();
    const PINNED* told = nullptr;

    for( const PAGE_CLIP& clip : m_page.clips )
    {
        const wxPoint2DDouble middle = clip.box.GetCentre();
        PINNED*               same = nullptr;

        // Un dato de algo que ya está capturado se escribe debajo de esa captura.
        for( PINNED& p : m_pins )
        {
            if( p.part == m_page.part && p.page == m_page.page && p.box.Contains( middle ) )
                same = &p;
        }

        if( !same )
        {
            PINNED fresh;
            fresh.image = clip.image;
            fresh.box = clip.box;
            fresh.part = m_page.part;
            fresh.page = m_page.page;
            fresh.path = m_page.path;
            m_pins.push_back( fresh );
            same = &m_pins.back();
            told = nullptr;     // el vector pudo moverse
        }
        else
        {
            m_marks.push_back( clip.box );
            told = same;
        }

        if( !clip.note.IsEmpty() && std::find( same->notes.begin(), same->notes.end(), clip.note ) == same->notes.end() )
            same->notes.push_back( clip.note );
    }

    arrange();

    if( told )
        m_last = told->at.m_y + told->at.m_height;
}


void RESEARCH_BOARD::step()
{
    wxTopLevelWindow* top = m_canvas ? wxDynamicCast( wxGetTopLevelParent( m_canvas ), wxTopLevelWindow ) : nullptr;

    if( !m_up || m_hidden || Unseen( top ) || !m_canvas->IsShownOnScreen() )
    {
        Hide();
        return;
    }

    const wxRect  area = m_area();
    const wxPoint at = m_canvas->ClientToScreen( area.GetPosition() );

    if( area.width < FromDIP( 360 ) || area.height < FromDIP( 260 ) )
    {
        Hide();
        return;
    }

    if( GetScreenRect() != wxRect( at, area.GetSize() ) )
    {
        if( GetSize() != area.GetSize() )
        {
            SetSize( at.x, at.y, area.width, area.height );
            m_layer = m_sheet = m_zoomed = wxBitmap();

            arrange();
        }
        else
        {
            Move( at );
        }
    }

    if( !m_queue.empty() && ( !m_page.image.IsOk() || now() > pageLasts() ) )
        turn();
    else if( m_page.image.IsOk() && !m_reads && !m_done && now() > pageLasts() + STAY_S )
    {
        m_before = m_page;
        m_page = {};        // ya no lee: se ve lo que hace ahora, con lo que sacó alrededor
        m_layer = wxBitmap();
    }

    while( m_landed < m_pins.size() && now() >= clipStart( static_cast<int>( m_landed - m_fresh ) ) + MARK_S + FLY_S )
        settle();

    bool moves = m_landed < m_pins.size();

    // Baja con lo nuevo, despacio, si la persona no está mirando algo de más arriba.
    if( m_landed < m_pins.size() && now() >= clipStart( static_cast<int>( m_landed - m_fresh ) ) )
        m_last = m_pins[m_landed].at.m_y + m_pins[m_landed].at.m_height;

    if( m_stick && std::abs( goal() - m_scroll ) > 1 )
    {
        m_scroll += ( goal() - m_scroll ) * 0.09;
        moves = true;
    }

    if( !IsShown() )
    {
        ShowWithoutActivating();

        if( OnShown )
            OnShown();
    }

    // Quieta no gasta: solo lo que se mueve va a toda velocidad.
    if( moves || !m_layer.IsOk() || ( !m_done && ++m_beat % 3 == 0 && ( !m_page.image.IsOk() || now() < pageLasts() ) ) )
        Refresh( false );
}


/// Una foto pegada con cinta, algo torcida, con lo que se sacó de ella escrito debajo.
wxBitmap RESEARCH_BOARD::paintCard( const PINNED& aPin, const wxSize& aImage, int aIndex ) const
{
    const THEME& theme = THEME::Get();
    const double w = aPin.at.m_width, h = aPin.at.m_height, pad = FromDIP( 7 ), edge = FromDIP( MARGIN );
    wxImage      out( static_cast<int>( w ) + 2 * FromDIP( MARGIN ), static_cast<int>( h ) + 2 * FromDIP( MARGIN ) );
    out.InitAlpha();
    std::fill_n( out.GetAlpha(), out.GetWidth() * out.GetHeight(), static_cast<unsigned char>( 0 ) );

    {
        std::unique_ptr<wxGraphicsContext> gc( wxGraphicsContext::Create( out ) );

        if( !gc )
            return wxBitmap( aPin.image );

        gc->SetInterpolationQuality( wxINTERPOLATION_BEST );
        gc->Translate( edge + w / 2, edge + h / 2 );
        gc->Rotate( std::sin( aIndex * 5.1 + 0.7 ) * 0.028 );
        gc->Translate( -w / 2, -h / 2 );

        for( int i = 5; i > 0; --i )
        {
            const double grow = i * FromDIP( 2 );
            FillRoundRect( gc.get(), wxRect2DDouble( -grow, -grow + FromDIP( 3 ), w + 2 * grow, h + 2 * grow ), FromDIP( 3 ) + grow,
                           wxColour( 0, 0, 0, 13 ) );
        }

        FillRoundRect( gc.get(), wxRect2DDouble( 0, 0, w, h ), FromDIP( 3 ), wxColour( 255, 255, 255 ) );
        const wxBitmap picture( aPin.image.Scale( aImage.x, aImage.y, wxIMAGE_QUALITY_HIGH ) );
        gc->DrawBitmap( picture, ( w - aImage.x ) / 2, pad, aImage.x, aImage.y );

        if( !aPin.lines.empty() )
        {
            const double top = aImage.y + 2 * pad, row = ( h - top - FromDIP( 6 ) ) / aPin.lines.size();
            FillRoundRect( gc.get(), wxRect2DDouble( pad, top + FromDIP( 1 ), FromDIP( 3 ), row * aPin.lines.size() - FromDIP( 2 ) ),
                           FromDIP( 1 ), theme.Accent() );
            gc->SetFont( theme.SmallFont(), wxColour( 32, 32, 32 ) );

            for( size_t i = 0; i < aPin.lines.size(); ++i )
                gc->DrawText( aPin.lines[i], pad + FromDIP( 9 ), top + i * row );
        }

        gc->Translate( w / 2, 0 );
        gc->Rotate( std::sin( aIndex * 1.9 ) * 0.08 );
        const double wide = FromDIP( 58 ), high = FromDIP( 16 );
        gc->SetPen( *wxTRANSPARENT_PEN );
        gc->SetBrush( wxBrush( wxColour( 226, 205, 150, 200 ) ) );
        gc->DrawRectangle( -wide / 2, -high / 2, wide, high );
    }

    return wxBitmap( out );
}


void RESEARCH_BOARD::rebuild()
{
    const THEME& theme = THEME::Get();
    m_layer = wxBitmap( GetClientSize() );
    wxMemoryDC dc( m_layer );
    dc.SetBackground( wxBrush( theme.Bg0() ) );
    dc.Clear();
    std::unique_ptr<wxGraphicsContext> gc( wxGraphicsContext::Create( dc ) );

    if( !gc )
        return;

    gc->SetInterpolationQuality( wxINTERPOLATION_BEST );

    if( !m_tabbed )
        DrawIcon( gc.get(), ICON::CLOSE, wxRect2DDouble( closeBox().m_x + FromDIP( 7 ), closeBox().m_y + FromDIP( 7 ), FromDIP( 14 ), FromDIP( 14 ) ),
                  theme.Muted() );

    if( !m_page.image.IsOk() )
        return;

    const wxRect2DDouble page = pageRect();

    for( int i = 8; i > 0; --i )
    {
        FillRoundRect( gc.get(), wxRect2DDouble( page.m_x - 2 * i, page.m_y - 2 * i + 4, page.m_width + 4 * i, page.m_height + 4 * i ),
                       FromDIP( 4 ) + 2 * i, wxColour( 0, 0, 0, 9 ) );
    }

    if( !m_sheet.IsOk() )
    {
        wxImage sheet = m_page.image.Scale( static_cast<int>( page.m_width ), static_cast<int>( page.m_height ), wxIMAGE_QUALITY_HIGH );
        RoundCorners( sheet, FromDIP( 4 ) );
        m_sheet = wxBitmap( sheet );
    }

    gc->DrawBitmap( m_sheet, page.m_x, page.m_y, m_sheet.GetWidth(), m_sheet.GetHeight() );
    Centered( gc.get(), this, PageName( m_page.part, m_page.page ), theme.Font(), theme.Muted(), page.m_x + page.m_width / 2, FromDIP( 24 ),
              grid().sheet.m_width );
}


void RESEARCH_BOARD::drawZoom( wxGraphicsContext* aGc )
{
    const wxSize size = GetClientSize();
    aGc->SetPen( *wxTRANSPARENT_PEN );
    aGc->SetBrush( wxBrush( wxColour( 0, 0, 0, 170 ) ) );
    aGc->DrawRectangle( 0, 0, size.x, size.y );

    if( !m_zoomed.IsOk() )
    {
        const double fit = std::min( { size.x * 0.94 / m_zoom.GetWidth(), ( size.y - FromDIP( 150 ) ) * 1.0 / m_zoom.GetHeight(), 2.0 } );
        wxImage      whole = m_zoom;

        if( m_close )
        {
            const double part = 0.5;
            const int    w = static_cast<int>( whole.GetWidth() * part ), h = static_cast<int>( whole.GetHeight() * part );
            whole = whole.GetSubImage( wxRect( static_cast<int>( m_eye.m_x * ( whole.GetWidth() - w ) ),
                                               static_cast<int>( m_eye.m_y * ( whole.GetHeight() - h ) ), w, h ) );
        }

        wxImage      big = whole.Scale( static_cast<int>( m_zoom.GetWidth() * fit ), static_cast<int>( m_zoom.GetHeight() * fit ),
                                         wxIMAGE_QUALITY_HIGH );
        RoundCorners( big, FromDIP( 6 ) );
        m_zoomed = wxBitmap( big );
    }

    const double w = m_zoomed.GetWidth(), h = m_zoomed.GetHeight();
    aGc->DrawBitmap( m_zoomed, ( size.x - w ) / 2, ( size.y - h ) / 2 - FromDIP( 16 ), w, h );
    if( !m_zoomPath.IsEmpty() )
    {
        for( bool next : { false, true } )
        {
            const wxRect2DDouble at = arrow( next );
            const bool           can = next ? !m_zoomPages || m_zoomPage < m_zoomPages : m_zoomPage > 1;
            const double         s = FromDIP( 16 );
            FillRoundRect( aGc, at, at.m_width / 2, THEME::Get().Bg3(), THEME::Get().Line() );
            aGc->PushState();
            aGc->Translate( at.GetCentre().m_x, at.GetCentre().m_y );
            aGc->Rotate( next ? -M_PI / 2 : M_PI / 2 );
            DrawIcon( aGc, ICON::CHEVRON_DOWN, wxRect2DDouble( -s / 2, -s / 2, s, s ), can ? wxColour( 235, 235, 235 ) : wxColour( 110, 110, 110 ) );
            aGc->PopState();
        }

        Centered( aGc, this, m_zoomPages ? wxString::Format( T( "%d de %d" ), m_zoomPage, m_zoomPages ) : wxString::Format( wxS( "%d" ), m_zoomPage ),
                  THEME::Get().Font(), wxColour( 235, 235, 235 ), size.x / 2.0, arrow( true ).GetCentre().m_y, FromDIP( 100 ) );
    }

    DrawIcon( aGc, ICON::CLOSE, wxRect2DDouble( closeBox().m_x + FromDIP( 7 ), closeBox().m_y + FromDIP( 7 ), FromDIP( 14 ), FromDIP( 14 ) ),
              wxColour( 235, 235, 235 ) );
    Centered( aGc, this, PageName( m_zoomPart, m_zoomPage ), THEME::Get().Font(), wxColour( 235, 235, 235 ), size.x / 2.0, FromDIP( 26 ), size.x * 0.8 );
    Centered( aGc, this, m_zoomNote, THEME::Get().Font(), wxColour( 235, 235, 235 ), size.x / 2.0, ( size.y + h ) / 2 + FromDIP( 10 ), size.x * 0.9 );
}


void RESEARCH_BOARD::paint()
{
    if( !m_layer.IsOk() )
        rebuild();

    wxAutoBufferedPaintDC dc( this );
    dc.DrawBitmap( m_layer, 0, 0 );

    {
        const wxRect2DDouble view = grid().clips;
        const int            out = FromDIP( MARGIN );
        wxDCClipper          clip( dc, wxRect( static_cast<int>( view.m_x ) - out, static_cast<int>( view.m_y ), static_cast<int>( view.m_width ) + 2 * out,
                                               static_cast<int>( view.m_height ) ) );
        dc.SetFont( THEME::Get().BoldFont().Scaled( 1.25f ) );
        dc.SetTextForeground( THEME::Get().Text() );

        for( const HEADING& head : m_heads )
        {
            // El título sale con su primera captura.
            const bool any = std::any_of( m_pins.begin(), m_pins.begin() + m_landed, [&]( const PINNED& p ) { return p.part == head.part; } );
            const int  y = static_cast<int>( view.m_y + head.y - m_scroll );

            if( any && y < view.m_y + view.m_height && y > view.m_y - FromDIP( 50 ) )
                dc.DrawText( head.part, static_cast<int>( view.m_x ), y + FromDIP( 4 ) );
        }

        for( size_t i = 0; i < m_landed; ++i )
        {
            const wxRect2DDouble at = seen( m_pins[i] );

            if( at.m_y - out < view.m_y + view.m_height && at.m_y + at.m_height + out > view.m_y )
                dc.DrawBitmap( m_pins[i].card, static_cast<int>( at.m_x ) - out, static_cast<int>( at.m_y ) - out, true );
        }
    }

    std::unique_ptr<wxGraphicsContext> gc( wxGraphicsContext::Create( dc ) );

    if( !gc )
        return;

    const THEME&         theme = THEME::Get();
    const wxRect2DDouble page = pageRect();
    const double         t = now();

    if( m_zoom.IsOk() )
    {
        drawZoom( gc.get() );
        return;
    }

    if( !m_stick )
    {
        const wxRect2DDouble at = latest();
        const double         in = FromDIP( 9 );
        FillRoundRect( gc.get(), at, at.m_width / 2, theme.Bg3(), theme.Line() );
        DrawIcon( gc.get(), ICON::ARROW_DOWN, wxRect2DDouble( at.m_x + in, at.m_y + in, at.m_width - 2 * in, at.m_height - 2 * in ), theme.Text() );
    }

    if( !m_page.image.IsOk() )
    {
        const double seconds = ( wxGetUTCTimeMillis() - m_since ).ToDouble() / 1000.0;
        const double big = FromDIP( 104 ), x = page.m_x + page.m_width / 2;
        const double y = page.m_y + page.m_height / 2 - big * 0.7;
        DrawActivity( gc.get(), m_kind, wxRect2DDouble( x - big / 2, y - big / 2, big, big ), seconds, theme.Text(), theme.Accent() );
        const wxFont font = theme.BoldFont().Scaled( 1.25f );
        double       w = 0, h = 0;
        gc->SetFont( font, theme.Text() );
        gc->GetTextExtent( m_text, &w, &h );
        DrawShimmer( gc.get(), m_text, font, x - w / 2, y + big / 2 + FromDIP( 18 ), seconds );
        Centered( gc.get(), this, m_detail, theme.Font(), theme.Muted(), x, y + big / 2 + FromDIP( 18 ) + h + FromDIP( 16 ),
                  grid().sheet.m_width );
        return;
    }

    // Una franja baja por la hoja: por ahí va leyendo.
    const double part = t / clipStart( static_cast<int>( m_pins.size() - m_fresh ) );

    if( part < 1.0 )
    {
        const double high = page.m_height * 0.12, y = page.m_y + ( page.m_height - high ) * part;
        gc->SetPen( *wxTRANSPARENT_PEN );
        gc->SetBrush( gc->CreateLinearGradientBrush( 0, y, 0, y + high, Alpha( theme.Accent(), 0 ), Alpha( theme.Accent(), 70 ) ) );
        gc->DrawRectangle( page.m_x, y, page.m_width, high );
    }

    auto mark = [&]( const wxRect2DDouble& aBox, double aShown )
    {
        const wxRect2DDouble from( page.m_x + aBox.m_x * page.m_width, page.m_y + aBox.m_y * page.m_height, aBox.m_width * page.m_width,
                                   aBox.m_height * page.m_height );
        const int on = static_cast<int>( 255 * std::clamp( aShown, 0.0, 1.0 ) );
        FillRoundRect( gc.get(), from, FromDIP( 3 ), Alpha( theme.Accent(), on / 7 ), Alpha( theme.Accent(), on * 3 / 4 ) );
        return from;
    };

    for( const wxRect2DDouble& box : m_marks )
        mark( box, ( t - SCAN_S ) / MARK_S );

    for( size_t i = m_fresh; i < m_pins.size(); ++i )
    {
        const PINNED& pin = m_pins[i];
        const double  since = t - clipStart( static_cast<int>( i - m_fresh ) );

        if( since < 0 )
            break;

        // La marca se queda en la página: de ahí salió.
        const wxRect2DDouble from = mark( pin.box, since / MARK_S );

        if( i < m_landed || since < MARK_S )
            continue;

        const double         go = Ease( ( since - MARK_S ) / FLY_S );
        const wxRect2DDouble to = seen( pin );
        const double         out = FromDIP( MARGIN );
        auto                 mix = [go]( double a, double b ) { return a + ( b - a ) * go; };

        if( m_flying.IsNull() || m_flyer != i )
        {
            m_flying = gc->CreateBitmap( pin.card );
            m_flyer = i;
        }

        // Sale del tamaño que tiene en la página y llega al suyo, siempre con su forma.
        const double w = mix( std::max<double>( from.m_width, FromDIP( 60 ) ), to.m_width ), scale = w / to.m_width;
        const double x = mix( from.GetCentre().m_x, to.GetCentre().m_x ), y = mix( from.GetCentre().m_y, to.GetCentre().m_y );
        const double wide = ( to.m_width + 2 * out ) * scale, high = ( to.m_height + 2 * out ) * scale;
        gc->SetInterpolationQuality( wxINTERPOLATION_FAST );
        gc->DrawBitmap( m_flying, x - wide / 2, y - high / 2 - std::sin( M_PI * go ) * FromDIP( 22 ), wide, high );
    }
}

} // namespace AI_DOCK
