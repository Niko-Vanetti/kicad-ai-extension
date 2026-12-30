/*
 * KiCad AI - paneles nativos de IA para KiCad
 * Copyright (C) 2026 Niko Vanetti y colaboradores
 * SPDX-License-Identifier: GPL-3.0-or-later
 */

#include "ai_chat_panel.h"

#include "ai_tabs.h"
#include "ai_dock.h"
#include "ai_model_picker.h"
#include "ai_activity.h"
#include "ai_canvas_link.h"
#include "ai_engine.h"
#include "ai_problem_list.h"
#include "ai_ask_card.h"
#include "ai_choice_menu.h"
#include "ai_opening.h"
#include "ai_settings_menu.h"
#include "ai_welcome.h"
#include "ai_libraries_window.h"
#include "ai_result_view.h"
#include "ai_sound.h"

#include <algorithm>
#include <memory>

#include <eda_draw_frame.h>
#include <kiplatform/secrets.h>
#include <kiway.h>
#include <kiway_player.h>
#include <paths.h>
#include <project.h>

#include <wx/clipbrd.h>
#include <wx/dataobj.h>
#include <wx/dcbuffer.h>
#include <wx/dcclient.h>
#include <wx/dialog.h>
#include <wx/dir.h>
#include <wx/ffile.h>
#include <wx/hyperlink.h>
#include <wx/log.h>
#include <wx/filename.h>
#include <wx/textdlg.h>
#include <wx/menu.h>
#include <wx/sizer.h>
#include <wx/stattext.h>
#include <wx/textctrl.h>
#include <wx/utils.h>

namespace AI_DOCK
{

namespace
{

std::vector<wxString> Wrap( wxDC& aDc, const wxString& aText, int aWidth )
{
    auto measure = [&aDc]( const std::string& aLine )
    {
        return aDc.GetTextExtent( wxString::FromUTF8( aLine ) ).x;
    };

    std::vector<wxString> out;

    for( const std::string& line : WrapText( std::string( aText.ToUTF8() ), aWidth, measure ) )
        out.push_back( wxString::FromUTF8( line ) );

    return out;
}


wxString Plain( const wxString& aMarkdown )
{
    return wxString::FromUTF8( PlainFromMarkdown( std::string( aMarkdown.ToUTF8() ) ) );
}


bool Copy( const wxString& aText )
{
    if( aText.IsEmpty() || !wxTheClipboard->Open() )
        return false;

    const bool ok = wxTheClipboard->SetData( new wxTextDataObject( aText ) );
    wxTheClipboard->Flush();    // sigue ahí al cerrar KiCad
    wxTheClipboard->Close();
    return ok;
}

} // namespace


// -------------------------------------------------------------------- CHAT_VIEW

CHAT_VIEW::CHAT_VIEW( wxWindow* aParent ) :
        wxScrolledCanvas( aParent, wxID_ANY, wxDefaultPosition, wxDefaultSize,
                          wxBORDER_NONE | wxVSCROLL | wxFULL_REPAINT_ON_RESIZE ),
        m_fonts( this )
{
    SetBackgroundStyle( wxBG_STYLE_PAINT );
    SetBackgroundColour( THEME::Get().Bg0() );
    SetFont( THEME::Get().Font() );
    SetScrollRate( 0, FromDIP( 12 ) );
    m_scroll.Attach( this );

    Bind( wxEVT_PAINT, &CHAT_VIEW::onPaint, this );
    Bind( wxEVT_SIZE, &CHAT_VIEW::onSize, this );
    Bind( wxEVT_MOTION, &CHAT_VIEW::onMouse, this );
    Bind( wxEVT_LEFT_DOWN, &CHAT_VIEW::onMouse, this );
    Bind( wxEVT_LEFT_UP, &CHAT_VIEW::onMouse, this );
    Bind( wxEVT_LEAVE_WINDOW, &CHAT_VIEW::onMouse, this );

    Bind( wxEVT_RIGHT_UP, &CHAT_VIEW::onRightUp, this );

    // Antes que los atajos del editor: Ctrl+C con el foco aquí copia del chat, no del esquema.
    Bind( wxEVT_CHAR_HOOK, &CHAT_VIEW::onCharHook, this );
    Bind( wxEVT_MOUSE_CAPTURE_LOST,
          [this]( wxMouseCaptureLostEvent& aEvent )
          {
              m_selecting = false;
              aEvent.Skip();
          } );

    // Solo la persona decide si se sigue el final: cada vez que desplaza la vista, se mira dónde
    // quedó. Mirarlo al llegar algo nuevo falla si la vista cambió de tamaño entre medias.
    auto scrolled = [this]( wxEvent& aEvent )
    {
        aEvent.Skip();
        CallAfter(
                [this]()
                {
                    m_follow = atEnd();
                    Refresh();      // el botón de bajar sale o se va
                } );
    };

    for( const auto& type : { wxEVT_SCROLLWIN_TOP, wxEVT_SCROLLWIN_BOTTOM, wxEVT_SCROLLWIN_LINEUP,
                              wxEVT_SCROLLWIN_LINEDOWN, wxEVT_SCROLLWIN_PAGEUP,
                              wxEVT_SCROLLWIN_PAGEDOWN, wxEVT_SCROLLWIN_THUMBTRACK,
                              wxEVT_SCROLLWIN_THUMBRELEASE } )
    {
        Bind( type, scrolled );
    }

    Bind( wxEVT_MOUSEWHEEL, scrolled );

    m_copiedTimer.SetOwner( this );
    Bind( wxEVT_TIMER,
          [this]( wxTimerEvent& )
          {
              m_copied = -1;
              Refresh();
          },
          m_copiedTimer.GetId() );

    m_introTimer.SetOwner( this, wxWindow::NewControlId() );
    Bind( wxEVT_TIMER,
          [this]( wxTimerEvent& )
          {
              if( !m_messages.empty() || wxGetUTCTimeMillis() - m_introAt > 900 )
                  m_introTimer.Stop();

              Refresh();
          },
          m_introTimer.GetId() );

    m_loadTimer.SetOwner( this );
    Bind( wxEVT_TIMER, [this]( wxTimerEvent& ) { Refresh(); }, m_loadTimer.GetId() );

    m_busyTimer.SetOwner( this );
    Bind( wxEVT_TIMER,
          [this]( wxTimerEvent& )
          {
              if( m_dirty )
                  changed();

              // Solo se repinta lo que se mueve, y nada si el chat no está a la vista.
              if( !IsShownOnScreen() )
                  return;

              auto refresh = [this]( const wxRect& aRect )
              {
                  RefreshRect( wxRect( CalcScrolledPosition( aRect.GetPosition() ),
                                       aRect.GetSize() ),
                               false );
              };

              refresh( m_busyRect );

              for( const LAYOUT_ITEM& item : m_layout )
              {
                  const CHAT_MESSAGE& msg = m_messages[item.messageIndex];

                  if( msg.role == CHAT_MESSAGE::ROLE::TOOL
                      && msg.state == CHAT_MESSAGE::STATE::RUNNING )
                  {
                      refresh( item.bubble );
                  }
              }
          },
          m_busyTimer.GetId() );
}


void CHAT_VIEW::SetLoading( bool aLoading )
{
    if( std::exchange( m_loading, aLoading ) == aLoading )
        return;

    if( aLoading )
        m_loadTimer.Start( 33 );
    else
        m_loadTimer.Stop();

    Refresh();
}


void CHAT_VIEW::paintLoading( wxGraphicsContext* aGc, const wxSize& aSize )
{
    const THEME& theme = THEME::Get();
    const double beat = wxGetUTCTimeMillis().ToDouble() / 1000.0;
    const int    margin = FromDIP( 20 ), tall = FromDIP( 12 ), wide = std::min( aSize.x - 2 * margin, FromDIP( 620 ) );
    const double parts[] = { 0.62, 0.0, 0.94, 0.88, 0.97, 0.54, 0.0, 0.90, 0.72 };
    double       y = FromDIP( 28 );

    for( size_t i = 0; i < std::size( parts ); ++i, y += tall + FromDIP( 10 ) )
    {
        if( parts[i] <= 0 )
            continue;

        // La luz baja de un renglón al siguiente.
        const double   glow = 0.5 + 0.5 * std::sin( beat * 4.2 - i * 0.55 );
        const wxColour base = theme.Bg2(), top = theme.Bg3();
        auto           mix = [&]( unsigned char a, unsigned char b ) { return static_cast<unsigned char>( a + ( b - a ) * glow ); };
        aGc->SetPen( *wxTRANSPARENT_PEN );
        aGc->SetBrush( wxBrush( wxColour( mix( base.Red(), top.Red() ), mix( base.Green(), top.Green() ), mix( base.Blue(), top.Blue() ) ) ) );
        const double long_ = wide * parts[i];
        aGc->DrawRoundedRectangle( i ? ( aSize.x - wide ) / 2.0 : ( aSize.x + wide ) / 2.0 - long_, y, long_, tall, tall / 2.0 );
    }
}


void CHAT_VIEW::SetBusy( bool aBusy )
{
    if( aBusy == m_busy )
        return;

    m_busy = aBusy;

    if( aBusy )
    {
        m_busySince = wxGetUTCTimeMillis();
        m_quietSince = m_busySince;
        m_busyTimer.Start( 33 );
    }
    else
    {
        m_busyTimer.Stop();
    }

    m_follow = m_follow || atEnd();
    relayout();

    if( m_follow )
        scrollToEnd();

    Refresh();
}


void CHAT_VIEW::SetWelcome( const wxString& aSubtitle, const std::vector<wxString>& aExamples )
{
    m_subtitle = aSubtitle;
    m_examples = aExamples;
    relayout();
    Refresh();
}


void CHAT_VIEW::SetFooter( const wxString& aText )
{
    m_footer = aText;
    Refresh();
}


CHAT_MESSAGE* CHAT_VIEW::findStep( int aStep )
{
    for( auto it = m_messages.rbegin(); it != m_messages.rend(); ++it )
    {
        if( it->role == CHAT_MESSAGE::ROLE::USER )
            break;   // los pasos de otra respuesta ya no cambian

        if( it->role == CHAT_MESSAGE::ROLE::TOOL && it->step == aStep )
            return &*it;
    }

    return nullptr;
}


bool CHAT_VIEW::stepRunning() const
{
    return std::any_of( m_messages.begin(), m_messages.end(),
                        []( const CHAT_MESSAGE& aMsg )
                        {
                            return aMsg.role == CHAT_MESSAGE::ROLE::TOOL
                                   && aMsg.state == CHAT_MESSAGE::STATE::RUNNING;
                        } );
}


void CHAT_VIEW::changed()
{
    m_quietSince = wxGetUTCTimeMillis();
    m_dirty = false;
    m_follow = m_follow || atEnd();
    relayout();

    if( m_follow )
        scrollToEnd();

    Refresh();
}


void CHAT_VIEW::SetStepDetail( int aStep, const wxString& aDetail )
{
    if( CHAT_MESSAGE* msg = findStep( aStep ); msg && msg->detail != aDetail )
    {
        msg->detail = aDetail;
        changed();
    }
}


void CHAT_VIEW::EndStep( int aStep, CHAT_MESSAGE::STATE aState, const wxString& aSummary )
{
    if( CHAT_MESSAGE* msg = findStep( aStep ) )
    {
        if( msg->state == CHAT_MESSAGE::STATE::RUNNING )
            msg->until = wxGetUTCTimeMillis();

        msg->state = aState;
        msg->summary = aSummary;
        changed();
    }
}


void CHAT_VIEW::EndAllSteps( bool aStopped )
{
    for( CHAT_MESSAGE& msg : m_messages )
    {
        if( msg.role == CHAT_MESSAGE::ROLE::TOOL && msg.state == CHAT_MESSAGE::STATE::RUNNING )
        {
            msg.state = aStopped ? CHAT_MESSAGE::STATE::MISSING : CHAT_MESSAGE::STATE::DONE;
            msg.until = wxGetUTCTimeMillis();

            if( aStopped )
                msg.summary = T( "Parado" );
        }
    }

    changed();
}


size_t CHAT_VIEW::Add( const CHAT_MESSAGE& aMessage )
{
    m_messages.push_back( aMessage );
    changed();
    return m_messages.size() - 1;
}


void CHAT_VIEW::Restore( std::vector<CHAT_MESSAGE> aOlder )
{
    m_messages.insert( m_messages.begin(), std::make_move_iterator( aOlder.begin() ),
                       std::make_move_iterator( aOlder.end() ) );
    clearSelection();
    m_copied = -1;
    changed();
}


void CHAT_VIEW::ShowEnd()
{
    m_follow = true;
    scrollToEnd();
    Refresh();
}


void CHAT_VIEW::AppendText( size_t aIndex, const wxString& aText )
{
    if( aIndex >= m_messages.size() || aText.IsEmpty() )
        return;

    m_messages[aIndex].text += aText;

    // Las respuestas llegan letra a letra: se coloca todo una vez por fotograma, no por trozo.
    if( m_busy )
        m_dirty = true;
    else
        changed();
}


bool CHAT_VIEW::atEnd() const
{
    int viewX = 0, viewY = 0;
    CalcUnscrolledPosition( 0, 0, &viewX, &viewY );

    // Se desplaza por escalones: en el último puede faltar menos de uno para el final.
    int unit = 0;
    GetScrollPixelsPerUnit( nullptr, &unit );
    return viewY + GetClientSize().y > m_contentHeight - std::max( 1, unit );
}


wxRect CHAT_VIEW::endButton() const
{
    if( m_messages.empty() || m_follow || atEnd() )
        return wxRect();

    const wxSize size = GetClientSize();
    const int    side = FromDIP( 32 );
    return wxRect( ( size.x - side ) / 2, size.y - side - FromDIP( 10 ), side, side );
}


void CHAT_VIEW::scrollToEnd()
{
    int unit = 0;
    GetScrollPixelsPerUnit( nullptr, &unit );

    if( unit > 0 )
        Scroll( 0, m_contentHeight / unit );
}


void CHAT_VIEW::ClearMessages()
{
    m_messages.clear();
    m_follow = true;
    clearSelection();
    m_copied = -1;
    relayout();
    Scroll( 0, 0 );
    m_introAt = wxGetUTCTimeMillis();
    m_introTimer.Start( 15 );
    Refresh();
}


/// El margen de los lados: en una ventana ancha, la conversación es una columna centrada.
static int Gutter( const wxWindow* aWindow, int aLeast )
{
    return std::max( aLeast, ( aWindow->GetClientSize().x - aWindow->FromDIP( 780 ) ) / 2 );
}


void CHAT_VIEW::relayout()
{
    std::vector<LAYOUT_ITEM> before = std::move( m_layout );
    m_layout.clear();
    m_exampleRects.clear();

    const int width = GetClientSize().x;

    if( width <= 0 )
        return;

    if( m_fonts.Check() )
        before.clear();

    wxClientDC dc( this );
    dc.SetFont( THEME::Get().Font() );

    const int margin = Gutter( this, FromDIP( 12 ) );
    const int padX = FromDIP( 11 );
    const int padY = FromDIP( 8 );
    const int lineH = dc.GetCharHeight() + FromDIP( 3 );
    const int copySide = FromDIP( 20 );
    int       y = FromDIP( 12 );

    if( m_messages.empty() )
    {
        // Ejemplos centrados en la vista vacía; la posición vertical se ajusta al pintar.
        const int rowW = width - 2 * margin;
        const int textW = rowW - FromDIP( 40 );
        // Título y subtítulo de paintEmpty, con sus huecos, y el renglón de abajo.
        const int room = GetClientSize().y - FromDIP( 24 ) - lineH - FromDIP( 44 ) - FromDIP( 36 );
        y = 0;

        for( const wxString& example : m_examples )
        {
            int lines = static_cast<int>( Wrap( dc, example, textW ).size() );
            int h = lines * lineH + 2 * padY;

            if( y + h > room )
                break; // solo los que caben enteros

            m_exampleRects.emplace_back( margin, y, rowW, h );
            y += h + FromDIP( 6 );
        }

        m_contentHeight = 0;
        SetVirtualSize( width, GetClientSize().y );
        return;
    }

    for( size_t i = 0; i < m_messages.size(); ++i )
    {
        const CHAT_MESSAGE& msg = m_messages[i];
        LAYOUT_ITEM         item;
        item.messageIndex = i;

        // Colocar un texto largo cuesta: solo se repite si cambió. Una respuesta solo crece.
        auto place = [&]( int aWidth )
        {
            const bool markdown = msg.role == CHAT_MESSAGE::ROLE::ASSISTANT;
            item.length = msg.text.length();
            item.fit = aWidth;
            item.partial = markdown && m_busy && i + 1 == m_messages.size();

            if( i < before.size() && before[i].length == item.length && before[i].fit == item.fit
                && before[i].partial == item.partial )
            {
                item.text = std::move( before[i].text );
            }
            else
            {
                item.text = markdown ? RICH_TEXT::Markdown( m_fonts, msg.text, aWidth, item.partial )
                                     : RICH_TEXT::Plain( m_fonts, msg.text, aWidth );
            }
        };

        switch( msg.role )
        {
        case CHAT_MESSAGE::ROLE::USER:
        {
            int maxText = std::max( FromDIP( 60 ), ( width - 2 * margin ) * 82 / 100 - 2 * padX );
            place( maxText );

            int bw = item.text.Width() + 2 * padX;
            int bh = item.text.Height() + 2 * padY;
            item.bubble = wxRect( width - margin - bw, y, bw, bh );
            item.origin = item.bubble.GetPosition() + wxPoint( padX, padY );
            item.copy = wxRect( width - margin - copySide, y + bh + FromDIP( 2 ), copySide, copySide );
            break;
        }

        case CHAT_MESSAGE::ROLE::ASSISTANT:
        {
            int indent = FromDIP( 24 );
            place( width - 2 * margin - indent );
            int bh = item.text.Height();
            item.bubble = wxRect( margin + indent, y, width - 2 * margin - indent, bh );
            item.origin = item.bubble.GetPosition();
            item.copy = wxRect( margin + indent - FromDIP( 3 ), y + bh + FromDIP( 2 ), copySide,
                                copySide );
            break;
        }

        case CHAT_MESSAGE::ROLE::TOOL:
        {
            const int indent = FromDIP( 30 );
            const int textW = width - 2 * margin - indent;
            const int smallH = lineH - FromDIP( 2 );
            // Sitio para el tiempo, a la derecha del título.
            item.lines = Wrap( dc, msg.text, textW - FromDIP( 64 ) );
            dc.SetFont( THEME::Get().SmallFont() );

            if( !msg.detail.IsEmpty() )
                item.detail = Wrap( dc, msg.detail, textW );

            if( !msg.summary.IsEmpty() )
                item.summary = Wrap( dc, msg.summary, textW );

            dc.SetFont( THEME::Get().Font() );
            const int bh = static_cast<int>( item.lines.size() ) * lineH
                           + static_cast<int>( item.detail.size() + item.summary.size() ) * smallH;
            item.bubble = wxRect( margin, y, width - 2 * margin, std::max( bh, FromDIP( 22 ) ) );
            break;
        }

        case CHAT_MESSAGE::ROLE::NOTICE:
        {
            place( width - 2 * margin - 2 * padX - FromDIP( 3 ) );
            int bh = item.text.Height() + 2 * padY;
            item.bubble = wxRect( margin, y, width - 2 * margin, bh );
            item.origin = item.bubble.GetPosition() + wxPoint( padX + FromDIP( 3 ), padY );
            break;
        }
        }

        // Los pasos seguidos van juntos, como una lista.
        const bool stepNext = msg.role == CHAT_MESSAGE::ROLE::TOOL && i + 1 < m_messages.size()
                              && m_messages[i + 1].role == CHAT_MESSAGE::ROLE::TOOL;
        y = item.copy.IsEmpty() ? item.bubble.GetBottom() + FromDIP( stepNext ? 8 : 14 )
                                : item.copy.GetBottom() + FromDIP( 8 );
        m_layout.push_back( std::move( item ) );
    }

    if( m_busy )
    {
        m_busyRect = wxRect( margin, y, width - 2 * margin, FromDIP( 40 ) );
        y = m_busyRect.GetBottom() + FromDIP( 10 );
    }

    m_contentHeight = y;
    SetVirtualSize( width, m_contentHeight );
}


void CHAT_VIEW::onSize( wxSizeEvent& aEvent )
{
    clearSelection();   // las líneas se parten por otro sitio
    relayout();

    // Si se veía el final, se sigue viendo aunque la caja o la cola le quiten sitio.
    if( m_follow )
        scrollToEnd();

    Refresh();
    aEvent.Skip();
}


void CHAT_VIEW::paintEmpty( wxGraphicsContext* aGc, const wxSize& aSize )
{
    const THEME& theme = THEME::Get();
    const int    margin = FromDIP( 12 );

    int examplesH = 0;

    if( !m_exampleRects.empty() )
        examplesH = m_exampleRects.back().GetBottom() + 1;

    wxFont title = theme.BoldFont();
    title.SetFractionalPointSize( title.GetFractionalPointSize() * 1.15 );

    double tw = 0, th = 0;
    aGc->SetFont( title, theme.Text() );
    aGc->GetTextExtent( T( "¿Qué diseñamos hoy?" ), &tw, &th );

    const int subtitleH = FromDIP( 20 );
    const int blockH = static_cast<int>( th ) + FromDIP( 6 ) + subtitleH + FromDIP( 14 ) + examplesH;
    int       top = std::max( margin, ( aSize.y - blockH ) / 2 );

    int iconSide = FromDIP( 34 );

    // Cada cosa sube y aparece un poco después que la de encima.
    const double since = ( wxGetUTCTimeMillis() - m_introAt ).ToDouble() - 120;     // mientras acaba el fundido
    auto         in = [since]( int aStep )
    {
        const double t = std::clamp( ( since - 55 * aStep ) / 320, 0.0, 1.0 );
        return 1 - std::pow( 1 - t, 3 );
    };
    auto tint = [&theme]( const wxColour& aColour, double aIn )
    {
        const wxColour back = theme.Bg0();
        auto           mix = [aIn]( int aTo, int aFrom ) { return static_cast<unsigned char>( aFrom + ( aTo - aFrom ) * aIn ); };
        return wxColour( mix( aColour.Red(), back.Red() ), mix( aColour.Green(), back.Green() ), mix( aColour.Blue(), back.Blue() ) );
    };
    const double rise = FromDIP( 16 );
    aGc->PushState();
    aGc->Translate( 0, ( 1 - in( 0 ) ) * rise );

    if( top >= iconSide + FromDIP( 14 ) )
        DrawIcon( aGc, ICON::TRACE,
                  wxRect2DDouble( ( aSize.x - iconSide ) / 2.0, top - iconSide - FromDIP( 10 ), iconSide,
                                  iconSide ),
              tint( theme.Text(), in( 0 ) ) );

    aGc->SetFont( title, tint( theme.Text(), in( 0 ) ) );
    aGc->DrawText( T( "¿Qué diseñamos hoy?" ), ( aSize.x - tw ) / 2.0, top );
    top += static_cast<int>( th ) + FromDIP( 6 );

    aGc->SetFont( theme.Font(), tint( theme.Muted(), in( 1 ) ) );
    aGc->GetTextExtent( m_subtitle, &tw, &th );
    aGc->DrawText( m_subtitle, std::max( 0.0, ( aSize.x - tw ) / 2.0 ), top );
    aGc->PopState();
    top += subtitleH + FromDIP( 14 );

    wxClientDC dc( this );
    dc.SetFont( theme.Font() );
    const int lineH = dc.GetCharHeight() + FromDIP( 3 );

    for( size_t i = 0; i < m_exampleRects.size(); ++i )
    {
        wxRect rc = m_exampleRects[i];
        rc.y += top;
        // Guarda la posición real para el ratón.
        m_exampleRects[i].y = rc.y;

        const double here = in( 2 + static_cast<int>( i ) );
        aGc->PushState();
        aGc->Translate( 0, ( 1 - here ) * rise );
        bool hover = static_cast<int>( i ) == m_hoverExample;
        FillRoundRect( aGc, wxRect2DDouble( rc.x, rc.y, rc.width, rc.height ), FromDIP( 7 ),
                       tint( hover ? theme.Bg3() : theme.Bg2(), here ), tint( hover ? theme.Dim() : theme.Line(), here ) );

        int side = FromDIP( 13 );
        DrawIcon( aGc, ICON::SPARKLE,
                  wxRect2DDouble( rc.x + FromDIP( 11 ), rc.y + FromDIP( 9 ), side, side ),
                  tint( theme.Accent(), here ) );

        aGc->SetFont( theme.Font(), tint( theme.Text(), here ) );
        int ty = rc.y + FromDIP( 8 );

        for( const wxString& line : Wrap( dc, m_examples[i], rc.width - FromDIP( 40 ) ) )
        {
            aGc->DrawText( line, rc.x + FromDIP( 32 ), ty );
            ty += lineH;
        }

        aGc->PopState();
    }

    m_footerRect = wxRect();

    if( m_footer.IsEmpty() )
        return;

    const double   last = in( 2 + static_cast<int>( m_exampleRects.size() ) );
    const wxFont   small = theme.SmallFont();
    const wxString text = wxControl::Ellipsize( m_footer, dc, wxELLIPSIZE_END, aSize.x - 2 * margin );
    aGc->SetFont( small, tint( m_hoverFooter ? theme.Text() : theme.Muted(), last ) );
    aGc->GetTextExtent( text, &tw, &th );
    const int y = m_exampleRects.empty() ? top : m_exampleRects.back().GetBottom() + FromDIP( 14 );
    aGc->DrawText( text, ( aSize.x - tw ) / 2.0, y );
    m_footerRect = wxRect( wxRound( ( aSize.x - tw ) / 2.0 ), y, wxRound( tw ), wxRound( th ) ).Inflate( FromDIP( 6 ) );
}


void CHAT_VIEW::paintStep( wxGraphicsContext* aGc, const LAYOUT_ITEM& aItem, bool aLast )
{
    const THEME&        theme = THEME::Get();
    const CHAT_MESSAGE& msg = m_messages[aItem.messageIndex];
    const wxRect&       rc = aItem.bubble;
    const bool          running = msg.state == CHAT_MESSAGE::STATE::RUNNING;
    const bool          failed = msg.state == CHAT_MESSAGE::STATE::FAILED;
    const bool          quiet = msg.state == CHAT_MESSAGE::STATE::RETRY
                                || msg.state == CHAT_MESSAGE::STATE::MISSING;
    const wxColour      tint = failed ? theme.Error()
                               : msg.state == CHAT_MESSAGE::STATE::RETRY ? theme.Warn()
                                                                         : theme.Muted();
    const double        side = FromDIP( 20 );
    const wxLongLong    end = running ? wxGetUTCTimeMillis() : msg.until;
    const double        seconds = std::max( 0.0, ( end - msg.since ).ToDouble() / 1000.0 );

    // La raya que une un paso con el siguiente.
    if( !aLast )
    {
        aGc->SetPen( wxPen( theme.Line(), std::max( 1, FromDIP( 1 ) ) ) );
        aGc->StrokeLine( rc.x + side / 2, rc.y + side + FromDIP( 3 ), rc.x + side / 2,
                         rc.GetBottom() + FromDIP( 6 ) );
    }

    DrawActivity( aGc, msg.activity, wxRect2DDouble( rc.x, rc.y, side, side ),
                  running ? seconds : -1.0, tint, running ? theme.Accent() : tint );

    wxClientDC dc( this );
    dc.SetFont( theme.Font() );
    const int lineH = dc.GetCharHeight() + FromDIP( 3 );
    const int smallH = lineH - FromDIP( 2 );
    const int tx = rc.x + FromDIP( 30 );
    int       ty = rc.y;

    aGc->SetFont( theme.Font(), running ? theme.Text() : theme.Muted() );

    for( const wxString& line : aItem.lines )
    {
        aGc->DrawText( line, tx, ty );
        ty += lineH;
    }

    if( const std::string time = StepTime( seconds ); !time.empty() )
    {
        double w = 0, h = 0;
        aGc->SetFont( theme.SmallFont(), theme.Dim() );
        aGc->GetTextExtent( wxString::FromUTF8( time ), &w, &h );
        aGc->DrawText( wxString::FromUTF8( time ), rc.GetRight() - w, rc.y + FromDIP( 2 ) );
    }

    aGc->SetFont( theme.SmallFont(), running ? theme.Muted() : theme.Dim() );

    for( const wxString& line : aItem.detail )
    {
        aGc->DrawText( line, tx, ty );
        ty += smallH;
    }

    aGc->SetFont( theme.SmallFont(), failed  ? theme.Error()
                                        : quiet ? theme.Muted()
                                                : theme.Text() );

    for( const wxString& line : aItem.summary )
    {
        aGc->DrawText( line, tx, ty );
        ty += smallH;
    }
}


void CHAT_VIEW::onPaint( wxPaintEvent& )
{
    wxAutoBufferedPaintDC dc( this );
    const THEME&          theme = THEME::Get();

    dc.SetBackground( wxBrush( theme.Bg0() ) );
    dc.Clear();

    std::unique_ptr<wxGraphicsContext> gc( wxGraphicsContext::Create( dc ) );

    if( !gc )
        return;

    const wxSize size = GetClientSize();

    if( m_messages.empty() )
    {
        if( m_loading )
        {
            paintLoading( gc.get(), size );
            return;
        }

        relayout();
        paintEmpty( gc.get(), size );
        return;
    }

    int viewX = 0, viewY = 0;
    CalcUnscrolledPosition( 0, 0, &viewX, &viewY );
    gc->PushState();
    gc->Translate( 0, -viewY );

    for( size_t index = 0; index < m_layout.size(); ++index )
    {
        const LAYOUT_ITEM&  item = m_layout[index];
        const CHAT_MESSAGE& msg = m_messages[item.messageIndex];
        const wxRect&       rc = item.bubble;

        if( std::max( rc.GetBottom(), item.copy.GetBottom() ) < viewY || rc.y > viewY + size.y )
            continue;

        switch( msg.role )
        {
        case CHAT_MESSAGE::ROLE::USER:
            FillRoundRect( gc.get(), wxRect2DDouble( rc.x, rc.y, rc.width, rc.height ), FromDIP( 10 ),
                           theme.UserBubble() );
            break;

        case CHAT_MESSAGE::ROLE::ASSISTANT:
        {
            int side = FromDIP( 15 );
            DrawIcon( gc.get(), ICON::TRACE,
                      wxRect2DDouble( rc.x - FromDIP( 22 ), rc.y + FromDIP( 1 ), side, side ),
                      theme.Text() );
            break;
        }

        case CHAT_MESSAGE::ROLE::TOOL:
        {
            const size_t next = item.messageIndex + 1;
            paintStep( gc.get(), item,
                       next >= m_messages.size()
                               || m_messages[next].role != CHAT_MESSAGE::ROLE::TOOL );
            continue;
        }

        case CHAT_MESSAGE::ROLE::NOTICE:
            FillRoundRect( gc.get(), wxRect2DDouble( rc.x, rc.y, rc.width, rc.height ), FromDIP( 7 ),
                           theme.Bg2(), theme.Line() );
            gc->SetBrush( wxBrush( theme.Warn() ) );
            gc->SetPen( *wxTRANSPARENT_PEN );
            gc->DrawRectangle( rc.x, rc.y + FromDIP( 6 ), FromDIP( 3 ), rc.height - FromDIP( 12 ) );
            break;
        }

        item.text.Paint( m_fonts, gc.get(), item.origin,
                         msg.role == CHAT_MESSAGE::ROLE::NOTICE ? theme.Muted() : theme.Text() );
        paintSelection( gc.get(), index );

        if( !item.copy.IsEmpty() )
        {
            const bool   hover = m_hoverCopy == static_cast<int>( index );
            const bool   copied = m_copied == static_cast<int>( item.messageIndex );
            const double side = FromDIP( 13 );
            const wxRect2DDouble box( item.copy.x + ( item.copy.width - side ) / 2,
                                      item.copy.y + ( item.copy.height - side ) / 2, side, side );

            if( hover )
                FillRoundRect( gc.get(), wxRect2DDouble( item.copy.x, item.copy.y, item.copy.width,
                                                         item.copy.height ),
                               FromDIP( 5 ), theme.Bg2() );

            DrawIcon( gc.get(), copied ? ICON::CHECK : ICON::COPY, box,
                      copied ? theme.Accent() : hover ? theme.Text() : theme.Dim() );
        }
    }

    if( m_busy )
    {
        // Con margen arriba y a la derecha, para que la vía tenga sitio al despegar.
        const double side = FromDIP( 28 );
        const double seconds = ( wxGetUTCTimeMillis() - m_busySince ).ToDouble() / 1000.0;

        DrawTraceMark( gc.get(),
                       wxRect2DDouble( m_busyRect.x, m_busyRect.GetBottom() - side, side, side ),
                       theme.Text(), TraceLoaderFrame( seconds ) );

        // Entre un paso y otro el modelo piensa: se dice, con el tiempo que lleva.
        if( !stepRunning() )
        {
            const double quiet = ( wxGetUTCTimeMillis() - m_quietSince ).ToDouble() / 1000.0;

            if( quiet > 0.8 )
            {
                wxString text = T( "Pensando…" );

                if( const std::string time = StepTime( quiet ); quiet >= 3.0 )
                    text << wxS( "  " ) << wxString::FromUTF8( time );

                gc->SetFont( theme.Font(), theme.Muted() );
                double w = 0, h = 0;
                gc->GetTextExtent( text, &w, &h );
                gc->DrawText( text, m_busyRect.x + side + FromDIP( 12 ),
                              m_busyRect.GetBottom() - ( side + h ) / 2 );
            }
        }
    }

    gc->PopState();

    if( const wxRect end = endButton(); !end.IsEmpty() )
    {
        const double side = FromDIP( 16 );

        FillRoundRect( gc.get(), wxRect2DDouble( end.x + 0.5, end.y + 0.5, end.width - 1, end.height - 1 ),
                       ( end.width - 1 ) / 2.0, m_hoverEnd ? theme.Bg3() : theme.Bg2(),
                       m_hoverEnd ? theme.Text() : theme.Muted() );
        DrawIcon( gc.get(), ICON::ARROW_DOWN,
                  wxRect2DDouble( end.x + ( end.width - side ) / 2, end.y + ( end.height - side ) / 2,
                                  side, side ),
                  theme.Text() );
    }

    m_scroll.Paint( gc.get() );
}


void CHAT_VIEW::onMouse( wxMouseEvent& aEvent )
{
    if( m_scroll.OnMouse( aEvent ) )
    {
        if( aEvent.Dragging() || aEvent.LeftDown() )
            m_follow = atEnd();

        return;
    }

    if( !m_messages.empty() )
    {
        const wxPoint pos = CalcUnscrolledPosition( aEvent.GetPosition() );
        int           copy = -1;
        bool          text = false;
        std::string   link;

        for( size_t i = 0; i < m_layout.size() && !aEvent.Leaving(); ++i )
        {
            if( m_layout[i].copy.Contains( pos ) )
                copy = static_cast<int>( i );

            if( !m_layout[i].text.Empty() && m_layout[i].bubble.Contains( pos ) )
            {
                text = true;
                link = m_layout[i].text.LinkAt( pos - m_layout[i].origin );
            }
        }

        if( m_selecting )
        {
            // Fuera de la vista se sigue seleccionando, y la conversación se desplaza.
            if( const int y = aEvent.GetPosition().y; y < 0 || y > GetClientSize().y )
            {
                Scroll( -1, GetViewStart().y + ( y < 0 ? -1 : 1 ) );
                m_follow = atEnd();
            }

            m_caret = textAt( CalcUnscrolledPosition( aEvent.GetPosition() ) );

            if( aEvent.LeftUp() )
            {
                m_selecting = false;

                if( HasCapture() )
                    ReleaseMouse();

                // Un enlace se abre al pulsarlo; arrastrando desde él se selecciona, como siempre.
                if( m_anchor == m_caret && !link.empty() && link == m_pressedLink )
                    wxLaunchDefaultBrowser( wxString::FromUTF8( link ) );
            }

            Refresh();
            return;
        }

        const bool overEnd = !aEvent.Leaving() && endButton().Contains( aEvent.GetPosition() );

        if( overEnd && aEvent.LeftDown() )
        {
            m_hoverEnd = false;
            SetToolTip( wxString() );
            SetCursor( wxNullCursor );
            ShowEnd();
            return;
        }

        if( overEnd )
            copy = -1;

        if( aEvent.LeftDown() )
        {
            SetFocus();
            clearSelection();

            if( copy >= 0 )
            {
                const size_t message = m_layout[copy].messageIndex;

                if( Copy( messageText( m_messages[message] ) ) )
                {
                    m_copied = static_cast<int>( message );
                    m_copiedTimer.StartOnce( 1500 );
                }
            }
            else
            {
                m_anchor = m_caret = textAt( pos );
                m_pressedLink = link;
                m_selecting = true;

                if( !HasCapture() )
                    CaptureMouse();
            }

            Refresh();
            return;
        }

        SetCursor( overEnd || copy >= 0 || !link.empty() ? wxCursor( wxCURSOR_HAND )
                   : text    ? wxCursor( wxCURSOR_IBEAM )
                             : wxNullCursor );

        if( copy != m_hoverCopy || overEnd != m_hoverEnd )
        {
            m_hoverCopy = copy;
            m_hoverEnd = overEnd;
            SetToolTip( overEnd     ? T( "Bajar al final" )
                        : copy >= 0 ? T( "Copiar este mensaje" )
                                    : wxString() );
            Refresh();
        }

        aEvent.Skip();
        return;
    }

    int hit = -1;

    if( !aEvent.Leaving() )
    {
        for( size_t i = 0; i < m_exampleRects.size(); ++i )
        {
            if( m_exampleRects[i].Contains( aEvent.GetPosition() ) )
                hit = static_cast<int>( i );
        }
    }

    if( aEvent.LeftUp() && hit >= 0 )
    {
        wxCommandEvent evt( wxEVT_BUTTON, GetId() );
        evt.SetEventObject( this );
        evt.SetString( m_examples[hit] );
        ProcessWindowEvent( evt );
        return;
    }

    const bool footer = !aEvent.Leaving() && m_footerRect.Contains( aEvent.GetPosition() );

    if( aEvent.LeftUp() && footer && OnFooter )
    {
        OnFooter();
        return;
    }

    if( hit != m_hoverExample || footer != m_hoverFooter )
    {
        m_hoverExample = hit;
        m_hoverFooter = footer;
        SetCursor( hit >= 0 || footer ? wxCursor( wxCURSOR_HAND ) : wxNullCursor );
        Refresh();
    }
}


CHAT_VIEW::TEXT_POS CHAT_VIEW::textAt( const wxPoint& aPos ) const
{
    TEXT_POS out;

    for( size_t i = 0; i < m_layout.size(); ++i )
    {
        const LAYOUT_ITEM& item = m_layout[i];

        if( item.text.Empty() )
            continue;       // los pasos de la IA no se seleccionan

        if( aPos.y < item.bubble.y && i > 0 )
            break;          // entre dos mensajes: el final del de arriba

        if( aPos.y > item.bubble.GetBottom() )
        {
            const size_t last = item.text.Rows() - 1;
            out = { i, last, item.text.Text( last ).length() };
            continue;
        }

        const RICH_TEXT::SPOT spot = item.text.SpotAt( m_fonts, aPos - item.origin );
        out = { i, spot.row, spot.col };
        break;
    }

    return out;
}


void CHAT_VIEW::clearSelection()
{
    m_anchor = m_caret = TEXT_POS();
}


void CHAT_VIEW::paintSelection( wxGraphicsContext* aGc, size_t aItem ) const
{
    const TEXT_POS from = std::min( m_anchor, m_caret );
    const TEXT_POS to = std::max( m_anchor, m_caret );

    if( from == to || aItem < from.item || aItem > to.item )
        return;

    const LAYOUT_ITEM& item = m_layout[aItem];
    const wxColour     accent = THEME::Get().Accent();

    aGc->SetPen( *wxTRANSPARENT_PEN );
    aGc->SetBrush( wxBrush( wxColour( accent.Red(), accent.Green(), accent.Blue(), 90 ) ) );

    for( size_t row = 0; row < item.text.Rows(); ++row )
    {
        const TEXT_POS begin{ aItem, row, 0 };
        const TEXT_POS end{ aItem, row, item.text.Text( row ).length() };

        if( end < from || to < begin )
            continue;

        item.text.PaintRange( m_fonts, aGc, item.origin, row, std::max( begin, from ).col,
                              std::min( end, to ).col );
    }
}


wxString CHAT_VIEW::selectedText() const
{
    const TEXT_POS from = std::min( m_anchor, m_caret );
    const TEXT_POS to = std::max( m_anchor, m_caret );
    wxString       out;

    for( size_t i = from.item; from != to && i <= to.item && i < m_layout.size(); ++i )
    {
        const LAYOUT_ITEM& item = m_layout[i];

        for( size_t row = 0; row < item.text.Rows(); ++row )
        {
            const TEXT_POS begin{ i, row, 0 };
            const TEXT_POS end{ i, row, item.text.Text( row ).length() };

            if( end < from || to < begin )
                continue;

            if( !out.IsEmpty() )
                out += row ? item.text.Gap( row ) : wxString( wxS( "\n\n" ) );

            const size_t a = std::max( begin, from ).col;
            out += item.text.Text( row ).Mid( a, std::min( end, to ).col - a );
        }
    }

    return out;
}


wxString CHAT_VIEW::messageText( const CHAT_MESSAGE& aMessage ) const
{
    if( aMessage.role != CHAT_MESSAGE::ROLE::TOOL )
        return aMessage.role == CHAT_MESSAGE::ROLE::ASSISTANT ? Plain( aMessage.text ) : aMessage.text;

    wxString out = aMessage.text;

    for( const wxString& more : { aMessage.detail, aMessage.summary } )
    {
        if( !more.IsEmpty() )
            out << wxS( "\n  " ) << more;
    }

    return out;
}


wxString CHAT_VIEW::allText() const
{
    wxString out;

    for( const CHAT_MESSAGE& msg : m_messages )
    {
        if( !out.IsEmpty() )
            out << wxS( "\n\n" );

        if( msg.role == CHAT_MESSAGE::ROLE::USER )
            out << T( "Yo:" ) << wxS( "\n" );
        else if( msg.role == CHAT_MESSAGE::ROLE::ASSISTANT )
            out << wxS( "Trace PCB:\n" );

        out << messageText( msg );
    }

    return out;
}


void CHAT_VIEW::onCharHook( wxKeyEvent& aEvent )
{
    const int key = aEvent.GetKeyCode();

    if( aEvent.GetModifiers() == wxMOD_CONTROL && ( key == 'C' || key == WXK_INSERT ) )
    {
        Copy( selectedText() );
        return;
    }

    if( aEvent.GetModifiers() == wxMOD_CONTROL && key == 'A' && !m_layout.empty() )
    {
        m_anchor = TEXT_POS();
        m_caret = textAt( wxPoint( 0, m_contentHeight + 1 ) );
        Refresh();
        return;
    }

    aEvent.Skip();
}


void CHAT_VIEW::onRightUp( wxMouseEvent& aEvent )
{
    if( m_messages.empty() )
        return;

    const wxPoint pos = CalcUnscrolledPosition( aEvent.GetPosition() );
    wxString      message;

    for( const LAYOUT_ITEM& item : m_layout )
    {
        if( item.bubble.Contains( pos ) || item.copy.Contains( pos ) )
            message = messageText( m_messages[item.messageIndex] );
    }

    const wxString selected = selectedText();
    const wxString all = allText();
    const int      picked = PickChoice( this, { { T( "Copiar lo seleccionado" ), {}, ICON::COPY, !selected.IsEmpty() },
                                                { T( "Copiar este mensaje" ), {}, ICON::COPY, !message.IsEmpty() },
                                                { T( "Copiar toda la conversación" ), {}, ICON::COPY } } );

    if( picked >= 0 )
        Copy( picked == 0 ? selected : picked == 1 ? message : all );
}


// ---------------------------------------------------------------- AI_CHAT_PANEL

AI_CHAT_PANEL::AI_CHAT_PANEL( wxWindow* aParent, EDA_BASE_FRAME* aManager ) :
        wxPanel( aParent, wxID_ANY, wxDefaultPosition, wxDefaultSize,
                 wxBORDER_NONE | wxTAB_TRAVERSAL, CHAT_WINDOW_NAME ),
        m_manager( aManager )
{
    const THEME& theme = THEME::Get();
    SetBackgroundColour( theme.Well() );
    SetForegroundColour( theme.Text() );
    SetFont( theme.Font() );

    // Problemas y chat van cada uno en su tarjeta, para que se vea dónde acaba cada cosa.
    CARD* problems = new CARD( this, wxEmptyString, FromDIP( 200 ), 4 );
    m_problemList = new PROBLEM_LIST( problems );
    problems->Body()->Add( m_problemList, 1, wxEXPAND );

    CARD* chat = new CARD( this, aManager ? T( "Trace PCB" ) : T( "Chat" ), FromDIP( 200 ), 3 );

    m_engine = std::make_unique<AI_ENGINE>();
    m_engine->OnClosed( [this]() { m_configured = false; } );
    loadSettings();

    m_sideButton = new FLAT_BUTTON( chat, wxID_ANY, wxEmptyString, FLAT_BUTTON::KIND::GHOST, ICON::PANEL );
    m_sideButton->SetSquare( FromDIP( 28 ) );
    m_sideButton->Hide();
    m_sideButton->Bind( wxEVT_BUTTON,
                        [this]( wxCommandEvent& )
                        {
                            if( m_sideShown && Researching() )
                                m_work->ShowResearch( false );

                            WantSidePanel( !m_sideShown );
                        } );

    FLAT_BUTTON* again = new FLAT_BUTTON( chat, wxID_ANY, wxEmptyString,
                                            FLAT_BUTTON::KIND::GHOST, ICON::NEW_CHAT );
    again->SetSquare( FromDIP( 28 ) );
    again->SetToolTip( T( "Conversación nueva" ) );
    chat->Head()->Add( again, 0, wxALIGN_CENTER_VERTICAL );
    chat->Head()->Add( m_sideButton, 0, wxALIGN_CENTER_VERTICAL );

    m_view = new CHAT_VIEW( chat );
    m_plan = new PLAN_LIST( chat );
    m_ask = new ASK_CARD( chat );
    m_ask->OnAnswer = [this]( const wxString& aText )
    {
        // Un permiso lo espera la herramienta que lo pidió: no es un mensaje.
        if( const std::string permit = std::exchange( m_permit, std::string() ); !permit.empty() )
            m_engine->Request( { { "cmd", "permit" }, { "permit", permit }, { "answer", std::string( aText.ToUTF8() ) } }, nullptr );
        else
            Ask( aText );
    };

    if( aManager )
    {
        // La bienvenida, según para qué se usa: updateOptions().
        m_view->OnFooter = [this]() { onIdeasMenu(); };
    }
    else
    {
        m_view->SetWelcome( T( "Pídeme una revisión, un cálculo o una pieza." ),
                            { T( "Revisa la placa completa y dime todo lo que esté mal" ),
                              T( "Calcula las resistencias de pull-up del bus I²C" ),
                              T( "Busca un diodo TVS para proteger el conector USB" ),
                              T( "Simula 5 ms con los motores en marcha" ) } );
    }

    // Caja de texto con el botón de enviar.
    m_input = new TEXT_BOX( chat, T( "Escribe a Trace PCB…" ), true );

    m_send = new FLAT_BUTTON( m_input, wxID_ANY, wxEmptyString, FLAT_BUTTON::KIND::PRIMARY,
                              ICON::SEND );
    m_send->SetSquare( FromDIP( 30 ) );
    m_send->SetToolTip( T( "Enviar (Intro). Mayús + Intro para otra línea." ) );

    m_stop = new FLAT_BUTTON( m_input, wxID_ANY, wxEmptyString, FLAT_BUTTON::KIND::GHOST,
                              ICON::STOP );
    m_stop->SetSquare( FromDIP( 30 ) );
    m_stop->SetToolTip( T( "Parar la respuesta (Esc)" ) );
    m_stop->Hide();

    // El modelo se elige donde se escribe, junto a enviar.
    m_modelButton = new FLAT_BUTTON( m_input, wxID_ANY,
                                     ChipLabel( wxString::FromUTF8( m_provider ),
                                                wxString::FromUTF8( m_model ) ),
                                     FLAT_BUTTON::KIND::GHOST, ICON::NONE, ICON::CHEVRON_DOWN );
    m_modelButton->SetToolTip( T( "Elegir con qué IA hablar y su modelo" ) );

    // Para qué se usa y dónde dibuja la IA: en la ventana principal, que es donde se empieza.
    m_goalButton = new FLAT_BUTTON( m_input, wxID_ANY, wxEmptyString, FLAT_BUTTON::KIND::GHOST, ICON::BULB, ICON::CHEVRON_DOWN );
    m_goalButton->Bind( wxEVT_BUTTON, [this]( wxCommandEvent& ) { onGoalMenu(); } );
    m_goalButton->Show( aManager );
    m_lookButton = new FLAT_BUTTON( m_input, wxID_ANY, wxEmptyString, FLAT_BUTTON::KIND::GHOST, ICON::PANEL, ICON::CHEVRON_DOWN );
    m_lookButton->Bind( wxEVT_BUTTON, [this]( wxCommandEvent& ) { onLookMenu(); } );
    m_lookButton->Show( aManager );

    if( aManager )
    {
        const wxWeakRef<AI_CHAT_PANEL> alive( this );
        wxGetTopLevelParent( this )->Bind( wxEVT_MENU,
                                           [alive]( wxCommandEvent& aEvent )
                                           {
                                               if( alive )
                                                   alive->onSetting( aEvent );
                                           },
                                           SET_FIRST, SET_LAST );
        wxGetTopLevelParent( this )->Bind( wxEVT_UPDATE_UI,
                                           [alive]( wxUpdateUIEvent& aEvent )
                                           {
                                               if( alive )
                                                   alive->onSettingShown( aEvent );
                                           },
                                           SET_FIRST, SET_LAST );
    }

    // Cómo se organiza el esquema lo decide la persona, no la IA.
    m_layoutButton = new FLAT_BUTTON( m_input, wxID_ANY, wxEmptyString, FLAT_BUTTON::KIND::GHOST,
                                      ICON::NONE, ICON::CHEVRON_DOWN );
    m_layoutButton->Show( !aManager );
    updateLayoutButton();

    wxSizer* footer = m_input->GetFooterSizer();
    footer->Add( m_modelButton, 0, wxALIGN_CENTER_VERTICAL );
    footer->Add( m_layoutButton, 0, wxALIGN_CENTER_VERTICAL );
    footer->AddStretchSpacer();
    footer->Add( m_goalButton, 0, wxALIGN_CENTER_VERTICAL );
    footer->Add( m_lookButton, 0, wxALIGN_CENTER_VERTICAL | wxRIGHT, FromDIP( 4 ) );
    footer->Add( m_stop, 0, wxALIGN_CENTER_VERTICAL | wxRIGHT, FromDIP( 4 ) );
    footer->Add( m_send, 0, wxALIGN_CENTER_VERTICAL );

    m_queueBox = new wxPanel( chat );
    m_queueBox->SetBackgroundColour( chat->GetBackgroundColour() );
    m_queueBox->SetSizer( new wxBoxSizer( wxVERTICAL ) );
    m_queueBox->Hide();

    wxBoxSizer* top = new wxBoxSizer( wxVERTICAL );

    if( aManager )
    {
        TAB_BAR* tabs = new TAB_BAR( this );
        tabs->OnNew = [this]()
        {
            // Si ya se está en una sin proyecto, se vacía; si no, se abre otra pestaña.
            if( !TABS::Get() )
                return;

            if( !m_busy && ( projectFile().IsEmpty() || !wxFileName::FileExists( projectFile() ) ) )
                newChat();
            else
                TABS::Get()->Open( std::string() );
        };
        top->Add( tabs, 0, wxEXPAND );
    }

    top->Add( problems, 0, wxEXPAND | wxLEFT | wxRIGHT | wxTOP, FromDIP( CARD_GAP ) );
    top->Add( chat, 1, wxEXPAND | wxALL, FromDIP( CARD_GAP ) );
    problems->Show( !aManager );
    chat->Body()->Add( m_view, 1, wxEXPAND );
    wxBoxSizer* below = new wxBoxSizer( wxVERTICAL );
    below->Add( m_plan, 0, wxEXPAND | wxTOP, FromDIP( 7 ) );
    below->Add( m_ask, 0, wxEXPAND | wxTOP, FromDIP( 7 ) );
    below->Add( m_queueBox, 0, wxEXPAND | wxTOP, FromDIP( 7 ) );
    below->Add( m_input, 0, wxEXPAND | wxTOP | wxBOTTOM, FromDIP( 7 ) );
    wxSizerItem* column = chat->Body()->Add( below, 0, wxEXPAND | wxLEFT | wxRIGHT, FromDIP( 7 ) );

    // Alineado con la conversación.
    m_view->Bind( wxEVT_SIZE,
                  [this, chat, column]( wxSizeEvent& aEvent )
                  {
                      aEvent.Skip();

                      if( const int side = Gutter( m_view, FromDIP( 7 ) ); side != column->GetBorder() )
                      {
                          column->SetBorder( side );
                          CallAfter( [chat]() { chat->Layout(); } );
                      }
                  } );
    SetSizer( top );
    updateOptions();

    again->Bind( wxEVT_BUTTON, &AI_CHAT_PANEL::onNewChat, this );
    m_modelButton->Bind( wxEVT_BUTTON, &AI_CHAT_PANEL::onModelMenu, this );
    m_layoutButton->Bind( wxEVT_BUTTON, &AI_CHAT_PANEL::onLayoutMenu, this );
    m_send->Bind( wxEVT_BUTTON,
                  [this]( wxCommandEvent& )
                  {
                      if( m_busy && ( !m_answering || !hasText() ) )
                          stopAnswer();
                      else
                          Send();
                  } );
    m_stop->Bind( wxEVT_BUTTON, [this]( wxCommandEvent& ) { stopAnswer(); } );
    m_input->GetTextCtrl()->Bind( wxEVT_TEXT,
                                  [this]( wxCommandEvent& aEvent )
                                  {
                                      updateSend();
                                      aEvent.Skip();
                                  } );
    m_input->GetTextCtrl()->Bind( wxEVT_KEY_DOWN, &AI_CHAT_PANEL::onKeyDown, this );

    m_problemList->SetStatus( T( "Abre o guarda la placa del proyecto para revisarla." ) );

    m_problemList->OnRefresh = [this]() { RefreshProblems(); };
    m_problemList->OnMenu = [this]( const wxPoint& aPos ) { onProblemsMenu( aPos ); };

    m_problemList->OnSelect = [this]( int aIndex )
    {
        if( !m_canvas )
            return;

        if( m_canvas->Select( aIndex, true ) )
            showReviewNote();
        else
            m_problemList->SetStatus( T( "No encontré ese problema en el esquemático." ) );
    };

    m_problemList->OnSearch = [this]( int aIndex )
    {
        if( aIndex >= 0 && aIndex < static_cast<int>( m_visibleProblems.size() ) )
            Ask( wxString::FromUTF8( m_visibleProblems[aIndex].search ) );
    };

    m_problemList->OnIgnore = [this]( int aIndex )
    {
        if( aIndex >= 0 && aIndex < static_cast<int>( m_visibleProblems.size() ) )
        {
            m_ignored.insert( m_visibleProblems[aIndex].id );
            showProblems();
            showReviewNote();
        }
    };

    wxFileName build( m_engine->EngineDir(), wxS( "release.txt" ) );
    build.AppendDir( wxS( "kicad_ai" ) );

    if( build.FileExists() && !aManager )   // ahí no se arranca el motor hasta que se escribe
    {
        m_engine->Request( { { "cmd", "update" },
                             { "settings", std::string( PATHS::GetUserSettingsPath().ToUTF8() ) } },
                [this]( const nlohmann::json& aEvent )
                {
                    if( const std::string state = aEvent.value( "state", "" ); state == "new" || state == "ready" )
                        m_view->Add( { CHAT_MESSAGE::ROLE::NOTICE,
                                       wxString::Format( T( "Hay una versión nueva de KiCad AI, la %s. Actualízala "
                                                            "desde la ventana principal de KiCad." ),
                                                         wxString::FromUTF8( aEvent.value( "version", "" ) ) ) } );
                } );
    }

    m_boardTimer.SetOwner( this );
    Bind( wxEVT_TIMER, &AI_CHAT_PANEL::onBoardTimer, this, m_boardTimer.GetId() );

    m_view->Bind( wxEVT_BUTTON,
                  [this]( wxCommandEvent& aEvent )
                  {
                      m_input->SetValue( aEvent.GetString() );
                      m_input->GetTextCtrl()->SetFocus();
                  } );

    if( aManager )
    {
        m_drawer = MakeDrawer( MANAGER_NAME, aManager );
        m_boardTimer.Start( 1000 );
        RESULT_VIEW::SetResearch(
                [panel = wxWeakRef<AI_CHAT_PANEL>( this )]( bool aShow )
                {
                    if( panel && panel->Researched() )
                        panel->m_work->ShowResearch( aShow );
                } );
        RESULT_VIEW::SetAsk(
                [panel = wxWeakRef<AI_CHAT_PANEL>( this )]( const wxString& aText )
                {
                    if( panel )
                        panel->Ask( aText );
                } );

        Bind( wxEVT_MENU,
              [this]( wxCommandEvent& aEvent )
              {
                  const nlohmann::json order =
                          nlohmann::json::parse( std::string( aEvent.GetString().ToUTF8() ), nullptr, false );

                  if( order.is_object() && order.value( "op", "" ) == "turn" )
                      onMirrored( order.value( "event", nlohmann::json::object() ) );

                  aEvent.SetInt( 1 );
              },
              CHAT_ORDER_ID );
        return;
    }

    // Un encargo que llega del chat de la ventana principal.
    Bind( wxEVT_MENU,
          [this]( wxCommandEvent& aEvent )
          {
              if( !m_configured && !m_busy )
              {
                  loadSettings();   // allí pudo elegirse la IA con este editor ya abierto
                  updateChip();
              }

              aEvent.SetInt( m_busy ? 2 : 1 );
              Ask( aEvent.GetString() );
          },
          CHAT_TASK_ID );

    Bind( wxEVT_MENU,
          [this]( wxCommandEvent& aEvent )
          {
              const nlohmann::json done =
                      m_drawer ? m_drawer( { { "op", "reuse" },
                                             { "file", std::string( aEvent.GetString().ToUTF8() ) } } )
                               : nlohmann::json::object();

              aEvent.SetInt( done.value( "ok", false ) ? 1 : 0 );
              aEvent.SetString( wxString::FromUTF8( done.value( "error", "" ) ) );
          },
          CHAT_REUSE_ID );

    Bind( wxEVT_MENU,
          [this]( wxCommandEvent& aEvent )
          {
              const nlohmann::json order =
                      nlohmann::json::parse( std::string( aEvent.GetString().ToUTF8() ), nullptr, false );

              // Desde la ventana principal, que solo enseña lo que se habla aquí.
              if( order.is_object() && order.value( "op", "" ) == "stop" )
              {
                  stopAnswer();
                  aEvent.SetInt( 1 );
                  return;
              }

              // El otro chat cuenta por dónde va: aquí también se ve.
              if( order.is_object() && order.value( "op", "" ) == "work" )
              {
                  const nlohmann::json event = order.value( "event", nlohmann::json::object() );

                  if( !m_busy )
                  {
                      if( event.value( "type", "" ) == "begin" )
                          follow( event.value( "on", true ), false );

                      showWork( event );
                  }

                  aEvent.SetInt( 1 );
                  return;
              }

              const nlohmann::json done =
                      m_drawer && order.is_object()
                              ? m_drawer( order )
                              : nlohmann::json( { { "ok", false }, { "error", "Este editor no se puede dibujar." } } );

              aEvent.SetString( wxString::FromUTF8( done.dump() ) );
              aEvent.SetInt( 1 );
              uncover();

              if( done.value( "paused", false ) )
                  follow( false, false );

              // Lo hizo el chat del otro editor: aquí los problemas ya son otros.
              if( order.is_object() && order.value( "op", "" ) == "finish" )
                  CallAfter( [this]() { RefreshProblems(); } );
          },
          CHAT_ORDER_ID );
}


/// El panel de Trace PCB de un editor abierto, o nada.
static wxWindow* ChatOf( KIWAY_PLAYER* aPlayer )
{
    return aPlayer ? wxWindow::FindWindowByName( CHAT_WINDOW_NAME, aPlayer ) : nullptr;
}


static void HandOver( wxWindow* aChat, const nlohmann::json& aOrder )
{
    if( !aChat )
        return;

    wxCommandEvent handOver( wxEVT_MENU, CHAT_ORDER_ID );
    handOver.SetString( wxString::FromUTF8( aOrder.dump() ) );
    aChat->GetEventHandler()->ProcessEvent( handOver );
}


nlohmann::json AskEditor( KIWAY_PLAYER* aPlayer, const nlohmann::json& aOrder )
{
    wxWindow* chat = ChatOf( aPlayer );

    if( !chat )
        return nlohmann::json::object();

    wxCommandEvent order( wxEVT_MENU, CHAT_ORDER_ID );
    order.SetString( wxString::FromUTF8( aOrder.dump() ) );
    chat->GetEventHandler()->ProcessEvent( order );

    nlohmann::json done = nlohmann::json::parse( std::string( order.GetString().ToUTF8() ), nullptr, false );
    return order.GetInt() == 1 && done.is_object() ? done : nlohmann::json::object();
}


nlohmann::json AI_CHAT_PANEL::otherEditor( const wxString& aEditor, const nlohmann::json& aOrder )
{
    auto fail = []( const char* aText ) -> nlohmann::json
    {
        return { { "ok", false }, { "error", aText } };
    };

    const bool board = aEditor == wxS( "pcbnew" );

    if( !m_frame || ( !board && aEditor != wxS( "eeschema" ) ) )
        return fail( "Ese editor no existe." );

    const std::string op = aOrder.value( "op", "" );
    KIWAY_PLAYER*     player = m_frame->Kiway().Player( board ? FRAME_PCB_EDITOR : FRAME_SCH, false );

    if( !player || !player->IsShown() )
    {
        if( op == "finish" || op == "rest" )
            return { { "ok", true } };

        if( op == "snapshot" )      // leer una copia no es motivo para abrir una ventana
            return fail( "Ese editor no está abierto." );

        wxFileName file( m_frame->Prj().GetProjectFullName() );

        if( !file.IsOk() || !file.FileExists() )
            return fail( "Abre el proyecto desde la ventana principal de KiCad para trabajar en los dos editores." );

        file.SetExt( board ? wxS( "kicad_pcb" ) : wxS( "kicad_sch" ) );
        player = m_frame->Kiway().Player( board ? FRAME_PCB_EDITOR : FRAME_SCH, true );

        if( !player
            || !player->OpenProjectFiles( std::vector<wxString>( 1, file.GetFullPath() ),
                                          file.FileExists() ? 0 : KICTL_CREATE ) )
        {
            return fail( board ? "KiCad no pudo abrir la placa." : "KiCad no pudo abrir el esquema." );
        }

        if( CurrentLook() == LOOK::CHAT )
        {
            ShowVeiled( player );
        }
        else
        {
            player->Show( true );
            player->Raise();
        }
    }
    else if( CurrentLook() == LOOK::SIDE && op != "snapshot" && op != "finish" && op != "rest" )
    {
        Unveil( player );       // se abrió escondido y después se eligió verlo
    }

    // Cada editor es una biblioteca aparte con su propio panel: se le habla con un evento.
    wxWindow* chat = wxWindow::FindWindowByName( CHAT_WINDOW_NAME, player );

    if( !chat )
        return fail( "El otro editor está abierto, pero sin su panel de Trace PCB." );

    // La primera vez, el otro editor enseña también por dónde va.
    if( m_busy && op != "rest" && op != "finish" && m_others.insert( aEditor ).second )
        HandOver( chat, { { "op", "work" }, { "event", { { "type", "begin" }, { "on", m_followAi } } } } );

    const nlohmann::json done = AskEditor( player, aOrder );
    return done.empty() ? fail( "El otro editor no contestó." ) : done;
}


void AI_CHAT_PANEL::tellOthers( const nlohmann::json& aOrder )
{
    for( const wxString& editor : m_others )
    {
        HandOver( ChatOf( m_frame->Kiway().Player( editor == wxS( "pcbnew" ) ? FRAME_PCB_EDITOR : FRAME_SCH, false ) ),
                  aOrder );
    }
}


AI_CHAT_PANEL::~AI_CHAT_PANEL()
{
    if( m_picker )
    {
        m_picker->OnClosed = nullptr;
        m_picker->Destroy();
    }

    m_boardTimer.Stop();
    DetachCanvas();
}


wxString AI_CHAT_PANEL::ChipLabel( const wxString& aProviderName, const wxString& aModel )
{
    if( aProviderName.IsEmpty() )
        return T( "Elegir IA" );

    // El nombre del catálogo puede llevar una aclaración entre paréntesis.
    wxString name = aProviderName.BeforeFirst( '(' ).Trim();

    // El panel es estrecho: con modelo elegido basta su nombre; el proveedor va en la
    // descripción emergente.
    wxString label = aModel.IsEmpty() ? name
                                      : wxString::FromUTF8( ModelName( std::string( aModel.ToUTF8() ) ) );

    if( label.length() > 30 )
        label = label.Left( 29 ) + wxString::FromUTF8( "…" );

    return label;
}


const PROVIDER_INFO* AI_CHAT_PANEL::findProvider( const std::string& aId ) const
{
    for( const PROVIDER_INFO& provider : m_providers )
    {
        if( provider.id == aId )
            return &provider;
    }

    return nullptr;
}


void AI_CHAT_PANEL::updateChip()
{
    const PROVIDER_INFO* provider = findProvider( m_provider );
    wxString             name;

    if( provider )
        name = provider->name;
    else if( !m_provider.empty() )
        name = wxString::FromUTF8( m_provider );

    wxString label = ChipLabel( name, wxString::FromUTF8( m_model ) );

    if( provider && !provider->account.IsEmpty() && !m_model.empty() )
        label << wxS( " · " ) << provider->account;

    m_modelButton->SetLabel( label );

    wxString tip = T( "Elegir con qué IA hablar y su modelo" );

    if( !name.IsEmpty() )
    {
        tip << wxS( "\n" ) << name;

        if( !m_model.empty() )
            tip << wxS( " · " ) << wxString::FromUTF8( m_model );
    }

    m_modelButton->SetToolTip( tip );
    m_modelButton->GetParent()->Layout();
}


void AI_CHAT_PANEL::setBusy( bool aBusy )
{
    m_busy = aBusy;

    if( m_manager )
        ManagerWorking() = aBusy;

    m_view->SetBusy( aBusy );
    m_plan->SetWorking( aBusy );
    m_modelButton->Enable( !aBusy );

    if( aBusy )
    {
        // Sin nadie mirando el editor, la IA dibuja sin pausas.
        wxTopLevelWindow* top = wxDynamicCast( wxGetTopLevelParent( this ), wxTopLevelWindow );
        const bool        watched = m_followAi && !( top && Unseen( top ) );

        if( m_manager )
        {
            // Lo que queda a la derecha del chat.
            wxWindow* whole = wxGetTopLevelParent( this );
            auto      beside = [this, whole]()
            {
                // Las pestañas del lateral quedan a la vista: por ellas se vuelve al diseño.
                if( const RESULT_VIEW* view = RESULT_VIEW::Find( m_manager ); view && view->IsShownOnScreen() )
                    return wxRect( whole->ScreenToClient( view->Below().GetPosition() ), view->Below().GetSize() );

                const wxPoint at = whole->ScreenToClient( GetScreenPosition() );
                const int     end = at.x + GetSize().x;
                return wxRect( end, at.y, whole->GetClientSize().x - end, GetSize().y );
            };

            // El mismo de una respuesta a otra: guarda lo que se investigó.
            if( !m_work || m_work->Gone() )
            {
                m_work = std::make_unique<WORK_VIEW>( whole, beside );
                m_work->OnResearch = [this]( bool aShown ) { RESULT_VIEW::ResearchShown( m_manager, aShown ); };
            }
        }

        follow( watched, false );
        showWork( { { "type", "begin" }, { "on", watched } } );
    }
    else
    {
        showWork( { { "type", "end" } } );

        tellOthers( { { "op", "work" }, { "event", { { "type", "end" } } } } );
        m_others.clear();
    }

    if( !aBusy && m_drawer )
        m_drawer( { { "op", "rest" } } );       // su marca deja el panel de jerarquía

    updateSend();
}


/// Solo espacios o saltos de línea no son un mensaje.
bool AI_CHAT_PANEL::hasText() const
{
    return !m_input->GetTextCtrl()->GetValue().Strip( wxString::both ).IsEmpty();
}


void AI_CHAT_PANEL::updateSend()
{
    const bool queues = m_busy && m_answering && hasText();
    const bool stops = m_busy && !queues;

    // Lo que se preguntó desde el dibujo, en cuanto se puede enviar.
    if( !m_asked.IsEmpty() && ( !m_busy || m_answering ) )
        CallAfter( [this]() { Ask( wxString( std::exchange( m_asked, wxString() ) ) ); } );

    m_send->SetIcon( stops ? ICON::STOP : ICON::SEND );
    m_send->SetToolTip( stops    ? T( "Parar la respuesta (Esc)" )
                        : queues ? T( "Poner en la cola (Intro)" )
                                 : T( "Enviar (Intro). Mayús + Intro para otra línea." ) );

    if( m_stop->IsShown() != queues )
    {
        m_stop->Show( queues );
        m_input->Layout();
    }
}


// ---- Cola de mensajes ---------------------------------------------------------

namespace
{

wxString JoinMessages( const std::vector<wxString>& aTexts )
{
    wxString out;

    for( const wxString& text : aTexts )
    {
        if( !text.IsEmpty() )
            out << ( out.IsEmpty() ? wxS( "" ) : wxS( "\n\n" ) ) << text;
    }

    return out;
}


/// Un mensaje que espera: su texto en una línea y, a la derecha, lo que se puede hacer con él.
class QUEUE_ROW : public wxPanel
{
public:
    QUEUE_ROW( wxWindow* aParent, const wxString& aText, const wxColour& aColour ) :
            wxPanel( aParent, wxID_ANY, wxDefaultPosition, wxDefaultSize,
                     wxBORDER_NONE | wxTAB_TRAVERSAL | wxFULL_REPAINT_ON_RESIZE )
    {
        const THEME& theme = THEME::Get();
        SetBackgroundStyle( wxBG_STYLE_PAINT );
        SetBackgroundColour( theme.Bg2() );

        wxString line = aText;
        line.Replace( wxS( "\n" ), wxS( " " ) );

        wxStaticText* label = new wxStaticText( this, wxID_ANY, wxEmptyString, wxDefaultPosition,
                                                wxDefaultSize,
                                                wxST_ELLIPSIZE_END | wxST_NO_AUTORESIZE );
        label->SetFont( theme.Font() );
        label->SetForegroundColour( aColour );
        label->SetBackgroundColour( theme.Bg2() );
        label->SetLabelText( line );
        label->SetMinSize( wxSize( FromDIP( 40 ), label->GetCharHeight() ) );
        label->SetToolTip( aText );

        wxBoxSizer* sizer = new wxBoxSizer( wxHORIZONTAL );
        sizer->AddSpacer( FromDIP( 10 ) );
        sizer->Add( label, 1, wxALIGN_CENTER_VERTICAL );
        sizer->AddSpacer( FromDIP( 4 ) );
        SetSizer( sizer );
        SetMinSize( wxSize( -1, FromDIP( 34 ) ) );

        Bind( wxEVT_PAINT,
              [this]( wxPaintEvent& )
              {
                  wxAutoBufferedPaintDC dc( this );
                  dc.SetBackground( wxBrush( GetParent()->GetBackgroundColour() ) );
                  dc.Clear();

                  std::unique_ptr<wxGraphicsContext> gc( wxGraphicsContext::Create( dc ) );
                  const wxSize                       size = GetClientSize();

                  if( gc )
                      FillRoundRect( gc.get(), wxRect2DDouble( 0, 0, size.x, size.y ), FromDIP( 8 ),
                                     THEME::Get().Bg2(), THEME::Get().Line() );
              } );
    }

    FLAT_BUTTON* AddButton( const wxString& aLabel, ICON aIcon, const wxString& aTip )
    {
        FLAT_BUTTON* button = new FLAT_BUTTON( this, wxID_ANY, aLabel, FLAT_BUTTON::KIND::GHOST,
                                               aIcon );

        if( aLabel.IsEmpty() )
            button->SetSquare( FromDIP( 26 ) );

        button->SetToolTip( aTip );
        GetSizer()->Add( button, 0, wxALIGN_CENTER_VERTICAL | wxRIGHT, FromDIP( 4 ) );
        return button;
    }
};

} // namespace


void AI_CHAT_PANEL::enqueue( const wxString& aText )
{
    m_queue.push_back( aText );
    showQueue();
}


void AI_CHAT_PANEL::showQueue()
{
    const THEME& theme = THEME::Get();
    wxSizer*     sizer = m_queueBox->GetSizer();
    const size_t shown = 4;     // la cola no se come la conversación

    m_queueBox->Freeze();
    sizer->Clear( true );

    if( !m_urgent.IsEmpty() )
    {
        sizer->Add( MakeSectionLabel( m_queueBox, T( "Se envía al acabar este paso" ) ), 0,
                    wxLEFT | wxBOTTOM, FromDIP( 4 ) );
        sizer->Add( new QUEUE_ROW( m_queueBox, m_urgent, theme.Muted() ), 0, wxEXPAND | wxBOTTOM,
                    FromDIP( 4 ) );
    }

    if( !m_queue.empty() )
        sizer->Add( MakeSectionLabel( m_queueBox, T( "En cola" ) ), 0, wxLEFT | wxBOTTOM,
                    FromDIP( 4 ) );

    for( size_t i = 0; i < std::min( m_queue.size(), shown ); ++i )
    {
        QUEUE_ROW* row = new QUEUE_ROW( m_queueBox, m_queue[i], theme.Text() );
        const int  index = static_cast<int>( i );

        // El botón se borra al rehacer la cola: se espera a que acabe su propio clic.
        row->AddButton( T( "Enviar ahora" ), ICON::NONE,
                        T( "La IA deja lo que hace, lee este mensaje y sigue" ) )
                ->Bind( wxEVT_BUTTON, [this, index]( wxCommandEvent& )
                        { CallAfter( [this, index]() { sendNow( index ); } ); } );
        row->AddButton( wxEmptyString, ICON::CLOSE, T( "Quitar de la cola" ) )
                ->Bind( wxEVT_BUTTON,
                        [this, index]( wxCommandEvent& )
                        {
                            CallAfter(
                                    [this, index]()
                                    {
                                        if( index < static_cast<int>( m_queue.size() ) )
                                            m_queue.erase( m_queue.begin() + index );

                                        showQueue();
                                        m_input->GetTextCtrl()->SetFocus();
                                    } );
                        } );
        sizer->Add( row, 0, wxEXPAND | wxBOTTOM, FromDIP( 4 ) );
    }

    if( m_queue.size() > shown )
        sizer->Add( MakeLabel( m_queueBox,
                               wxString::Format( T( "y %d más" ),
                                                 static_cast<int>( m_queue.size() - shown ) ),
                               theme.Muted(), theme.SmallFont() ),
                    0, wxLEFT, FromDIP( 4 ) );

    m_queueBox->Show( !m_queue.empty() || !m_urgent.IsEmpty() );
    m_queueBox->Layout();
    m_queueBox->InvalidateBestSize();
    m_queueBox->Thaw();
    m_queueBox->GetParent()->Layout();
}


void AI_CHAT_PANEL::sendNow( int aIndex )
{
    // Pudo acabar mientras tanto: entonces la cola ya salió sola.
    if( !m_answering || m_stopped || m_queue.empty() || aIndex >= static_cast<int>( m_queue.size() ) )
        return;

    const bool asked = !m_urgent.IsEmpty();

    if( aIndex < 0 )
    {
        m_urgent = JoinMessages( { m_urgent, JoinMessages( m_queue ) } );
        m_queue.clear();
    }
    else
    {
        m_urgent = JoinMessages( { m_urgent, m_queue[aIndex] } );
        m_queue.erase( m_queue.begin() + aIndex );
    }

    showQueue();
    m_input->GetTextCtrl()->SetFocus();

    if( !asked )
        m_engine->Request( { { "cmd", "interrupt" } }, nullptr );   // el «done» lo envía
}


// ---- Ajustes y claves ---------------------------------------------------------

namespace
{

const wxString SETTINGS_FILE_NAME = wxS( "kicad_ai_asistente.txt" );
const wxString ACCOUNTS_FILE_NAME = wxS( "kicad_ai_cuentas.json" );
const wxString SECRET_SERVICE = wxS( "KiCad AI" );


wxString SettingsPath()
{
    return wxFileName( PATHS::GetUserSettingsPath(), SETTINGS_FILE_NAME ).GetFullPath();
}


std::string Str( const nlohmann::json& aEvent, const char* aKey )
{
    auto it = aEvent.find( aKey );
    return it != aEvent.end() && it->is_string() ? it->get<std::string>() : std::string();
}


/// Sin lo que se usa para separar el nombre del proveedor.
wxString AccountName( wxString aText )
{
    aText.Replace( wxS( "(" ), wxS( " " ) );
    aText.Replace( wxS( ")" ), wxS( " " ) );
    return aText.Trim().Trim( false );
}


wxString WStr( const nlohmann::json& aEvent, const char* aKey )
{
    return wxString::FromUTF8( Str( aEvent, aKey ) );
}

} // namespace


void AI_CHAT_PANEL::loadSettings()
{
    // La primera vez el archivo no existe y no es un error.
    if( !wxFileName::FileExists( SettingsPath() ) )
        return;

    wxLogNull noLog;
    wxFFile   file( SettingsPath(), wxS( "rb" ) );
    wxString content;

    if( !file.IsOpened() || !file.ReadAll( &content, wxConvUTF8 ) )
        return;

    KEY_VALUES values = ParseKeyValues( std::string( content.ToUTF8() ) );
    m_provider = values["proveedor"];
    m_model = values["modelo"];
    m_recents = ParseRecents( values["recientes"] );
    m_hiddenModels = ParseRecents( values["apagados"] );
    m_stars = ParseRecents( values["favoritos"] );
    m_sheets = values["organizacion"] != "bloques";
    m_clickKey = ParseClickKey( values["tecla_recomendacion"] );
    m_followAi = values["seguir_a_la_ia"] != "no";
    m_sound = values["sonido"] != "no";
}


void AI_CHAT_PANEL::saveSettings() const
{
    wxFileName fn( SettingsPath() );

    if( !fn.DirExists() )
        fn.Mkdir( wxS_DIR_DEFAULT, wxPATH_MKDIR_FULL );

    wxFFile file( fn.GetFullPath(), wxS( "wb" ) );

    if( file.IsOpened() )
    {
        std::string text = SerializeKeyValues( { { "proveedor", m_provider },
                                                 { "modelo", m_model },
                                                 { "recientes", SerializeRecents( m_recents ) },
                                                 { "apagados", SerializeRecents( m_hiddenModels ) },
                                                 { "favoritos", SerializeRecents( m_stars ) },
                                                 { "organizacion", m_sheets ? "hojas" : "bloques" },
                                                 { "tecla_recomendacion", ClickKeyId( m_clickKey ) },
                                                 { "seguir_a_la_ia", m_followAi ? "si" : "no" },
                                                 { "sonido", m_sound ? "si" : "no" } },
                                               "Asistente de KiCad AI: IA elegida. Las claves "
                                               "de API van en el almacén seguro del sistema." );
        file.Write( text.data(), text.size() );
    }
}


/// Las cuentas y sus sobrenombres, {"gemini": "Niko", "gemini#2": "F"}. Va aparte para que las ventanas no se la pisen.
void AI_CHAT_PANEL::loadAccounts()
{
    const wxFileName fn( PATHS::GetUserSettingsPath(), ACCOUNTS_FILE_NAME );
    m_accounts.clear();

    if( !fn.FileExists() )
        return;

    wxLogNull noLog;
    wxFFile   file( fn.GetFullPath(), wxS( "rb" ) );
    wxString  content;

    if( !file.IsOpened() || !file.ReadAll( &content, wxConvUTF8 ) )
        return;

    const nlohmann::json all = nlohmann::json::parse( std::string( content.ToUTF8() ), nullptr, false );

    if( !all.is_object() )
        return;

    for( const auto& [id, name] : all.items() )
    {
        if( name.is_string() )
            m_accounts[id] = name.get<std::string>();
    }
}


void AI_CHAT_PANEL::saveAccounts() const
{
    wxFileName fn( PATHS::GetUserSettingsPath(), ACCOUNTS_FILE_NAME );

    if( !fn.DirExists() )
        fn.Mkdir( wxS_DIR_DEFAULT, wxPATH_MKDIR_FULL );

    if( wxFFile file( fn.GetFullPath(), wxS( "wb" ) ); file.IsOpened() )
    {
        const std::string text = nlohmann::json( m_accounts ).dump( 1 );
        file.Write( text.data(), text.size() );
    }
}


/// Pone los sobrenombres y añade las cuentas de más, cada una detrás de la suya. Invalida lo que dio findProvider.
void AI_CHAT_PANEL::nameAccounts()
{
    std::vector<PROVIDER_INFO> all;

    auto named = [this]( PROVIDER_INFO aInfo )
    {
        const auto it = m_accounts.find( aInfo.id );
        aInfo.account = it == m_accounts.end() ? wxString() : wxString::FromUTF8( it->second );
        aInfo.name = aInfo.account.IsEmpty() ? aInfo.brand
                                             : aInfo.account + wxS( " (" ) + aInfo.brand.BeforeFirst( '(' ).Trim() + wxS( ")" );
        return aInfo;
    };

    for( PROVIDER_INFO& info : m_providers )
    {
        if( info.id.find( '#' ) != std::string::npos )
            continue;

        if( info.brand.IsEmpty() )
            info.brand = info.name;

        all.push_back( named( info ) );

        for( const auto& [id, name] : m_accounts )
        {
            if( id.starts_with( info.id + "#" ) )
            {
                PROVIDER_INFO other = info;
                other.id = id;
                other.hasEnvKey = false;
                all.push_back( named( other ) );
            }
        }
    }

    m_providers = std::move( all );
}


void AI_CHAT_PANEL::addAccount( const std::string& aProvider )
{
    const PROVIDER_INFO* current = findProvider( aProvider );

    if( !current )
        return;

    PROVIDER_INFO     other = *current;
    const std::string base = current->id.substr( 0, current->id.find( '#' ) );
    int               number = 2;

    while( m_accounts.count( base + "#" + std::to_string( number ) ) )
        ++number;

    other.id = base + "#" + std::to_string( number );
    other.name = other.brand;
    other.account.clear();
    other.hasEnvKey = false;

    // De una cuenta que se quitó a medias pudo quedar la clave.
    KIPLATFORM::SECRETS::DeleteSecret( SECRET_SERVICE, wxString::FromUTF8( other.id ) );
    m_sessionKeys.erase( other.id );

    wxString key;
    wxString name = wxString::Format( T( "%s, cuenta %d" ), other.brand.BeforeFirst( '(' ).Trim(), number );

    if( !ensureKey( other, key, &name ) )
        return;

    m_accounts[other.id] = std::string( name.ToUTF8() );
    saveAccounts();
    nameAccounts();
    openPicker( other.id );
}


void AI_CHAT_PANEL::renameAccount( const std::string& aProvider )
{
    const PROVIDER_INFO* current = findProvider( aProvider );

    if( !current )
        return;

    wxTextEntryDialog dialog( wxGetTopLevelParent( this ), T( "Cómo quieres que salga en la lista de modelos:" ),
                              T( "Sobrenombre" ), current->account );
    dialog.SetMaxLength( 24 );

    if( dialog.ShowModal() != wxID_OK )
        return;

    const wxString name = AccountName( dialog.GetValue() );

    // Las de más se distinguen por él; la primera puede volver a llamarse como su proveedor.
    if( !name.IsEmpty() )
        m_accounts[aProvider] = std::string( name.ToUTF8() );
    else if( aProvider.find( '#' ) == std::string::npos )
        m_accounts.erase( aProvider );

    saveAccounts();
    nameAccounts();
    updateChip();
}


wxString AI_CHAT_PANEL::loadKey( const std::string& aProvider ) const
{
    auto it = m_sessionKeys.find( aProvider );

    if( it != m_sessionKeys.end() )
        return it->second;

    wxString key;

    if( KIPLATFORM::SECRETS::GetSecret( SECRET_SERVICE, wxString::FromUTF8( aProvider ), key ) )
        return key;

    return wxEmptyString;
}


void AI_CHAT_PANEL::storeKey( const std::string& aProvider, const wxString& aKey )
{
    if( KIPLATFORM::SECRETS::StoreSecret( SECRET_SERVICE, wxString::FromUTF8( aProvider ), aKey ) )
    {
        m_sessionKeys.erase( aProvider );
        return;
    }

    m_sessionKeys[aProvider] = aKey;
    m_view->Add( { CHAT_MESSAGE::ROLE::NOTICE,
                   T( "No pude guardar la clave en el almacén seguro del sistema. La uso solo "
                      "mientras KiCad AI siga abierto." ) } );
}


void AI_CHAT_PANEL::forgetKey( const std::string& aProvider )
{
    const std::string gone = aProvider;
    const bool        inUse = gone == m_provider;
    KIPLATFORM::SECRETS::DeleteSecret( SECRET_SERVICE, wxString::FromUTF8( gone ) );
    m_sessionKeys.erase( gone );
    m_models.erase( gone );
    m_configured = m_configured && !inUse;
    m_view->Add( { CHAT_MESSAGE::ROLE::NOTICE, T( "Olvidé la clave de API de este proveedor." ) } );

    // Una cuenta de más no es nada sin su clave.
    if( gone.find( '#' ) != std::string::npos )
    {
        for( RECENT_MODELS* list : { &m_recents, &m_hiddenModels, &m_stars } )
            std::erase_if( *list, [&]( const auto& one ) { return one.first == gone; } );

        m_accounts.erase( gone );

        if( inUse )
        {
            m_provider.clear();
            m_model.clear();
        }

        saveAccounts();
        saveSettings();
        nameAccounts();
        updateChip();
    }
}


void AI_CHAT_PANEL::setSignedIn( const std::string& aProvider, bool aSignedIn )
{
    m_models.erase( aProvider );    // otra cuenta puede tener otros modelos
    m_modelErrors.erase( aProvider );

    for( PROVIDER_INFO& provider : m_providers )
    {
        if( provider.id == aProvider )
            provider.signedIn = aSignedIn;
    }
}


void AI_CHAT_PANEL::showError( const std::string& aProvider, const nlohmann::json& aEvent )
{
    if( aEvent.value( "login", false ) )
        setSignedIn( aProvider, false );

    m_view->Add( { CHAT_MESSAGE::ROLE::NOTICE, WStr( aEvent, "text" ) } );
}


void AI_CHAT_PANEL::login( const std::string& aProvider, bool aNewAccount, std::function<void()> aThen )
{
    m_view->Add( { CHAT_MESSAGE::ROLE::NOTICE,
                   T( "Abrí tu navegador para que entres en ChatGPT. Cuando termines, vuelve aquí." ) } );

    m_engine->Request( { { "cmd", "login" }, { "new_account", aNewAccount } },
            [this, aProvider, aThen]( const nlohmann::json& aEvent )
            {
                if( Str( aEvent, "type" ) != "login" )
                {
                    showError( aProvider, aEvent );
                    return;
                }

                setSignedIn( aProvider, true );
                m_view->Add( { CHAT_MESSAGE::ROLE::NOTICE,
                               wxString::Format( T( "Entraste como %s. Estás usando tu plan de ChatGPT: lo "
                                                    "que preguntes aquí gasta de ese plan. El uso se ve en "
                                                    "el botón del modelo." ),
                                                 WStr( aEvent, "email" ) ) } );

                if( aThen )
                    aThen();
            } );
}


void AI_CHAT_PANEL::logout( const std::string& aProvider )
{
    m_engine->Request( { { "cmd", "logout" } },
            [this, aProvider]( const nlohmann::json& aEvent )
            {
                if( Str( aEvent, "type" ) != "logout" )
                {
                    showError( aProvider, aEvent );
                    return;
                }

                setSignedIn( aProvider, false );
                m_view->Add( { CHAT_MESSAGE::ROLE::NOTICE,
                               aEvent.value( "confirmed", false )
                                       ? T( "Cerré tu sesión de ChatGPT." )
                                       : T( "Cerré tu sesión en este equipo, pero OpenAI no lo confirmó. "
                                            "Puedes quitar KiCad AI en los ajustes de ChatGPT." ) } );
            } );
}


// ---- Motor --------------------------------------------------------------------

void AI_CHAT_PANEL::withProviders( std::function<void()> aThen, std::function<void()> aFailed )
{
    if( !m_providers.empty() )
    {
        aThen();
        return;
    }

    m_engine->Request( { { "cmd", "hello" }, { "window", m_manager ? "manager" : "editor" } },
            [this, aThen, aFailed]( const nlohmann::json& aEvent )
            {
                if( Str( aEvent, "type" ) != "hello" )
                {
                    m_view->Add( { CHAT_MESSAGE::ROLE::NOTICE, WStr( aEvent, "text" ) } );

                    if( aFailed )
                        aFailed();

                    return;
                }

                m_providers.clear();

                for( const nlohmann::json& item : aEvent.value( "providers", nlohmann::json::array() ) )
                {
                    PROVIDER_INFO info;
                    info.id = Str( item, "id" );
                    info.name = WStr( item, "name" );
                    info.auth = Str( item, "auth" );
                    info.status = Str( item, "status" );
                    info.defaultModel = Str( item, "default_model" );
                    info.kind = Str( item, "kind" );
                    info.keyUrl = WStr( item, "key_url" );
                    info.hasEnvKey = item.value( "has_env_key", false );
                    info.signedIn = item.value( "signed_in", nlohmann::json() ) == true;

                    if( !info.id.empty() )
                        m_providers.push_back( std::move( info ) );
                }

                loadAccounts();
                nameAccounts();

                if( !m_provider.empty() && !findProvider( m_provider ) )
                {
                    m_view->Add( { CHAT_MESSAGE::ROLE::NOTICE,
                                   T( "La IA que usabas ya no está en KiCad AI: su empresa no deja "
                                      "usar esa suscripción desde otros programas. Elige otra en el "
                                      "botón del modelo." ) } );
                    m_provider.clear();
                    m_model.clear();
                    m_configured = false;
                }

                const nlohmann::json kicad = aEvent.value( "kicad", nlohmann::json::object() );

                // En el esquemático la IA trabaja con el archivo guardado: no hay nada que avisar.
                if( m_editor == wxS( "pcbnew" ) && !kicad.value( "connected", false ) )
                {
                    m_view->Add( { CHAT_MESSAGE::ROLE::NOTICE,
                                   T( "La IA verá la placa como está guardada, sin los cambios de "
                                      "ahora. " ) + WStr( kicad, "detail" ) } );
                }

                updateChip();
                aThen();
            } );
}


void AI_CHAT_PANEL::configure( const std::string& aProvider, const std::string& aModel,
                               std::function<void()> aThen, std::function<void()> aFailed )
{
    const PROVIDER_INFO* provider = findProvider( aProvider );

    auto fail = [&]()
    {
        if( aFailed )
            aFailed();
    };

    if( !provider )
    {
        m_view->Add( { CHAT_MESSAGE::ROLE::NOTICE, T( "Elige un proveedor de IA en el botón de arriba." ) } );
        fail();
        return;
    }

    if( provider->UsesLogin() && !provider->signedIn )
    {
        // El texto se queda en la caja mientras la persona entra en su cuenta.
        fail();
        login( aProvider, false,
               [this, aProvider, aModel]()
               {
                   // La conversación sigue donde estaba: el motor toma el permiso nuevo solo.
                   if( m_configured && aProvider == m_provider )
                       return;

                   if( aModel.empty() )
                       pickModel( *findProvider( aProvider ) );
                   else
                       configure( aProvider, aModel, nullptr );
               } );
        return;
    }

    wxString key;

    if( !ensureKey( *provider, key ) )
    {
        fail();
        return;
    }

    nlohmann::json request = { { "cmd", "configure" }, { "provider", aProvider },
                               { "window", m_manager ? "manager" : "editor" } };

    if( !aModel.empty() )
        request["model"] = aModel;

    if( !key.IsEmpty() )
        request["api_key"] = std::string( key.ToUTF8() );

    m_engine->Request( request,
            [this, aProvider, aModel, aThen, aFailed]( const nlohmann::json& aEvent )
            {
                if( Str( aEvent, "type" ) != "configured" )
                {
                    m_configured = false;
                    showError( aProvider, aEvent );

                    if( aFailed )
                        aFailed();

                    return;
                }

                m_provider = aProvider;
                m_model = aModel;
                m_configured = true;
                PushRecent( m_recents, aProvider, aModel );
                saveSettings();
                updateChip();

                if( aThen )
                    aThen();
            } );
}


bool AI_CHAT_PANEL::ensureKey( const PROVIDER_INFO& aProvider, wxString& aKey, wxString* aName )
{
    aKey = loadKey( aProvider.id );

    if( !aKey.IsEmpty() || !aProvider.NeedsKey() || aProvider.hasEnvKey )
        return true;

    wxDialog dlg( wxGetTopLevelParent( this ), wxID_ANY, T( "Clave de API" ) );
    auto*    sizer = new wxBoxSizer( wxVERTICAL );
    auto*    text = new wxStaticText( &dlg, wxID_ANY,
                                      wxString::Format( T( "Pega tu clave de API de %s. KiCad AI la "
                                                           "guarda en el almacén seguro del sistema. El "
                                                           "uso se cobra aparte en esa cuenta: una "
                                                           "suscripción de chat no la incluye." ),
                                                        aProvider.name.BeforeFirst( '(' ).Trim() ) );
    auto*    entry = new wxTextCtrl( &dlg, wxID_ANY, wxEmptyString, wxDefaultPosition,
                                     dlg.FromDIP( wxSize( 380, -1 ) ), wxTE_PASSWORD );
    text->Wrap( dlg.FromDIP( 380 ) );
    sizer->Add( text, 0, wxALL, dlg.FromDIP( 12 ) );

    if( !aProvider.keyUrl.IsEmpty() )
    {
        sizer->Add( new wxHyperlinkCtrl( &dlg, wxID_ANY, T( "Conseguir una clave" ), aProvider.keyUrl ),
                    0, wxLEFT | wxRIGHT | wxBOTTOM, dlg.FromDIP( 12 ) );
    }

    wxTextCtrl* name = nullptr;

    if( aName )
    {
        sizer->Add( new wxStaticText( &dlg, wxID_ANY, T( "Sobrenombre, para distinguirla en la lista" ) ), 0, wxLEFT | wxRIGHT, dlg.FromDIP( 12 ) );
        name = new wxTextCtrl( &dlg, wxID_ANY, *aName );
        name->SetMaxLength( 24 );
        name->SelectAll();
        name->MoveBeforeInTabOrder( entry );
        sizer->Add( name, 0, wxEXPAND | wxLEFT | wxRIGHT | wxTOP, dlg.FromDIP( 12 ) );
        sizer->Add( new wxStaticText( &dlg, wxID_ANY, T( "Clave de API" ) ), 0, wxLEFT | wxRIGHT | wxTOP, dlg.FromDIP( 12 ) );
        sizer->AddSpacer( dlg.FromDIP( 6 ) );
    }

    sizer->Add( entry, 0, wxEXPAND | wxLEFT | wxRIGHT, dlg.FromDIP( 12 ) );
    sizer->Add( dlg.CreateButtonSizer( wxOK | wxCANCEL ), 0, wxEXPAND | wxALL, dlg.FromDIP( 12 ) );
    dlg.SetSizerAndFit( sizer );
    ( name ? name : entry )->SetFocus();
    dlg.CentreOnParent();

    if( dlg.ShowModal() != wxID_OK )
        return false;

    aKey = entry->GetValue().Trim().Trim( false );

    if( aKey.IsEmpty() )
        return false;

    if( name && !AccountName( name->GetValue() ).IsEmpty() )
        *aName = AccountName( name->GetValue() );

    storeKey( aProvider.id, aKey );
    return true;
}


std::function<void()> AI_CHAT_PANEL::announce( const std::string& aProvider )
{
    return [this, aProvider]()
    {
        const PROVIDER_INFO* provider = findProvider( aProvider );
        wxString             name = provider ? provider->name : wxString::FromUTF8( aProvider );

        if( !m_model.empty() )
            name = wxString::FromUTF8( ModelName( m_model ) ) + wxS( " · " ) + name.BeforeFirst( '(' ).Trim();

        m_view->Add( { CHAT_MESSAGE::ROLE::NOTICE, wxString::Format( T( "Ahora hablas con %s." ), name ) } );
    };
}


void AI_CHAT_PANEL::chooseProvider( const PROVIDER_INFO& aProvider )
{
    // Sin modelo por defecto (Ollama, OpenRouter, el plan de ChatGPT...) hay que elegir uno.
    if( aProvider.defaultModel.empty() )
        pickModel( aProvider );
    else
        configure( aProvider.id, aProvider.defaultModel, announce( aProvider.id ) );
}


void AI_CHAT_PANEL::pickModel( const PROVIDER_INFO& aProvider )
{
    const std::string id = aProvider.id;

    if( aProvider.UsesLogin() && !aProvider.signedIn )
    {
        login( id, false, [this, id]() { pickModel( *findProvider( id ) ); } );
        return;
    }

    if( wxString key; ensureKey( aProvider, key ) )
        openPicker( id );
}


void AI_CHAT_PANEL::Send()
{
    wxString text = m_input->GetValue();
    text.Trim( true ).Trim( false );

    if( m_busy )
    {
        // Preparando la IA, el texto de la caja es el que está a punto de salir.
        if( !m_answering )
            return;

        if( text.IsEmpty() )
        {
            sendNow( -1 );      // Intro otra vez: que lo lea ya
            return;
        }

        m_input->Clear();
        updateSend();

        if( m_remote )      // lo lee la IA que está trabajando
        {
            wxCommandEvent task( wxEVT_MENU, CHAT_TASK_ID );
            task.SetString( text );
            m_remote->GetEventHandler()->ProcessEvent( task );
            return;
        }

        enqueue( text );
        return;
    }

    if( text.IsEmpty() )
        return;

    m_input->GetTextCtrl()->SetFocus();
    setBusy( true );
    const int turn = ++m_sendTurn;

    // El texto sigue en la caja hasta que de verdad se envía: si algo falla, no se pierde.
    auto giveBack = [this, turn]()
    {
        if( turn == m_sendTurn )
            setBusy( false );
    };

    withProviders(
            [this, text, turn, giveBack]()
            {
                if( turn != m_sendTurn )
                    return;     // se paró antes de enviar

                const PROVIDER_INFO* provider = findProvider( m_provider );

                if( m_configured && !( provider && provider->UsesLogin() && !provider->signedIn ) )
                {
                    sendToEngine( text );
                    return;
                }

                if( !provider )
                {
                    // Sin IA elegida: se abre el menú para elegirla, sin publicar nada.
                    giveBack();
                    CallAfter(
                            [this]()
                            {
                                wxCommandEvent evt;
                                onModelMenu( evt );
                            } );
                    return;
                }

                configure( m_provider, m_model,
                           [this, text, turn]()
                           {
                               if( turn == m_sendTurn )
                                   sendToEngine( text );
                           },
                           giveBack );
            },
            giveBack );
}


void AI_CHAT_PANEL::stopAnswer()
{
    if( !m_busy )
        return;

    if( m_remote )
    {
        m_stopped = true;
        HandOver( m_remote, { { "op", "stop" } } );
        showWork( { { "type", "end" }, { "stopped", true } } );
        return;
    }

    if( !m_answering )
    {
        // Todavía se preparaba la IA: el texto se queda en la caja.
        ++m_sendTurn;
        setBusy( false );
        return;
    }

    if( m_stopped )
        return;

    m_stopped = true;
    m_engine->Request( { { "cmd", "stop" } }, nullptr );    // el «done» llega enseguida
    showWork( { { "type", "end" }, { "stopped", true } } ); // y desde ya no se analiza ni una página más
    tellOthers( { { "op", "work" }, { "event", { { "type", "end" }, { "stopped", true } } } } );

    if( m_drawer )
        m_drawer( { { "op", "finish" } } );                 // quita lo iluminado
}


/// Los archivos de kicad_ai/chats.py que pueden ser de ese proyecto. Con mirar el nombre basta.
static wxArrayString ChatFiles( const wxString& aProject, const wxString& aExt )
{
    wxString home;

    if( !wxGetEnv( wxS( "KICAD_AI_HOME" ), &home ) || home.IsEmpty() )
        home = wxFileName::GetHomeDir() + wxS( "/.kicad-ai" );

    const wxString stem = wxFileName( aProject ).GetName();
    wxString       name;

    for( wxUniChar c : stem )
        name << ( wxIsalnum( c ) || c == '_' || c == '-' ? wxString( c ) : wxString( wxS( "?" ) ) );

    wxArrayString out;

    if( wxDir::Exists( home + wxS( "/chats" ) ) )
        wxDir::GetAllFiles( home + wxS( "/chats" ), &out, name.Left( 40 ) + wxS( "*" ) + aExt, wxDIR_FILES );

    return out;
}


/// La conversación tal como la dejó el motor, sin encenderlo. Un objeto vacío si cambió desde entonces.
static nlohmann::json ReadyChat( const wxString& aProject )
{
    wxLogNull hush;

    for( const wxString& path : ChatFiles( aProject, wxS( ".vista" ) ) )
    {
        wxFFile  file;
        wxString text;

        if( !file.Open( path, wxS( "rb" ) ) || !file.ReadAll( &text, wxConvUTF8 ) )
            continue;

        const nlohmann::json view = nlohmann::json::parse( std::string( text.ToUTF8() ), nullptr, false );

        if( !view.is_object() )
            continue;

        const wxString   whose = WStr( view, "project" );
        const wxFileName chat( path.BeforeLast( '.' ) + wxS( ".jsonl" ) );

        if( ( whose == aProject || wxFileName( whose ).SameAs( wxFileName( aProject ) ) )
                && chat.FileExists() && chat.GetSize() == wxULongLong( view.value( "size", 0ULL ) ) )
        {
            return view;
        }
    }

    return nlohmann::json::object();
}


static std::vector<PLAN_STEP> PlanFrom( const nlohmann::json& aEvent )
{
    std::vector<PLAN_STEP> plan;

    for( const nlohmann::json& step : aEvent.value( aEvent.contains( "steps" ) ? "steps" : "plan", nlohmann::json::array() ) )
    {
        const std::string state = Str( step, "state" );
        plan.push_back( { Str( step, "text" ), state == "done" ? 'd' : state == "doing" ? 'n' : 't' } );
    }

    return plan;
}


void AI_CHAT_PANEL::loadChat( wxString aProject )
{
    // La misma en las tres ventanas del proyecto. Sin ninguno abierto, la principal tiene la suya.
    wxString project = aProject.IsEmpty() ? projectFile() : aProject;

    if( m_manager && ( !wxFileName( project ).IsOk() || !wxFileName::FileExists( project ) ) )
        project = wxS( "gestor" );

    if( m_chatLoaded && project == m_chatProject )
        return;

    // Un dibujo que se guarda por primera vez sigue con lo que ya se habló.
    if( m_chatLoaded && !m_chatProject.IsEmpty() )
    {
        m_view->ClearMessages();
        m_plan->SetPlan( {} );
        m_ask->SetQuestions( {} );
    }

    const bool arrived = m_chatProject != project;

    // Lo investigado para otro proyecto no viene con este.
    if( m_manager && m_chatLoaded && !m_chatProject.IsEmpty() && arrived && !m_busy && m_work )
    {
        m_work.reset();
        RESULT_VIEW::ResearchShown( m_manager, false );
    }

    m_chatLoaded = true;
    m_chatProject = project;

    // Sin proyecto se empieza de cero: lo que se habló otro día no viene a cuento. A la IA se le dice al escribirle.
    m_blank = project == wxS( "gestor" ) && !m_busy && ( m_blank || arrived );

    if( m_blank )
    {
        m_view->SetLoading( false );
        return;
    }

    // En la ventana principal el motor no se arranca si no hay nada que traer.
    const bool idle = m_manager && !m_busy && !m_engine->IsRunning();

    const nlohmann::json ready = ReadyChat( project );

    if( !ready.empty() )
        showChat( ready, false );

    const bool none = ChatFiles( project, wxS( ".jsonl" ) ).empty();
    m_view->SetLoading( ready.empty() && !none );

    if( idle && ( !ready.empty() || none ) )
        return;

    m_engine->Request( { { "cmd", "chat" }, { "window", m_manager ? "manager" : "editor" },
                         { "project", std::string( project.ToUTF8() ) } },
            [this, project, idle, rows = ready.value( "rows", nlohmann::json() )]( const nlohmann::json& aEvent )
            {
                // Solo se encendió para esto: hasta que se escriba, no ocupa memoria.
                if( idle )
                {
                    CallAfter(
                            [this]()
                            {
                                if( !m_busy && m_providers.empty() )
                                    m_engine->Stop();
                            } );
                }

                if( project == m_chatProject )
                    m_view->SetLoading( false );

                if( Str( aEvent, "type" ) != "chat" || project != m_chatProject || aEvent.value( "rows", nlohmann::json() ) == rows )
                    return;

                showChat( aEvent, false );
            } );
}


void AI_CHAT_PANEL::Renew()
{
    updateOptions();

    if( !m_busy )
        loadChat();
}


void AI_CHAT_PANEL::GoTo( const wxString& aProject )
{
    if( !m_busy )
        loadChat( aProject.IsEmpty() ? wxString( wxS( "gestor" ) ) : aProject );
}


void AI_CHAT_PANEL::showChat( const nlohmann::json& aChat, bool aAll )
{
    std::vector<CHAT_MESSAGE> older;

    for( const nlohmann::json& row : aChat.value( "rows", nlohmann::json::array() ) )
    {
        const std::string role = Str( row, "role" );
        CHAT_MESSAGE      msg{ role == "user"   ? CHAT_MESSAGE::ROLE::USER
                               : role == "ai"   ? CHAT_MESSAGE::ROLE::ASSISTANT
                               : role == "tool" ? CHAT_MESSAGE::ROLE::TOOL
                                                : CHAT_MESSAGE::ROLE::NOTICE,
                               WStr( row, "text" ) };

        if( msg.role == CHAT_MESSAGE::ROLE::TOOL )
        {
            msg.activity = Str( row, "activity" );
            msg.detail = WStr( row, "detail" );
            msg.summary = WStr( row, "summary" );
            const std::string how = Str( row, "outcome" );
            const auto        ok = row.find( "ok" );

            if( ok == row.end() || !ok->is_boolean() || how == "missing" )
                msg.state = CHAT_MESSAGE::STATE::MISSING;
            else if( row.value( "fixed", false ) )
                msg.state = CHAT_MESSAGE::STATE::DONE;
            else if( how == "retry" )
                msg.state = CHAT_MESSAGE::STATE::RETRY;
            else if( !ok->get<bool>() )
                msg.state = CHAT_MESSAGE::STATE::FAILED;
        }

        older.push_back( std::move( msg ) );
    }

    if( older.empty() )
        return;

    if( aChat.value( "cut", false ) )
    {
        older.push_back( { CHAT_MESSAGE::ROLE::NOTICE,
                           T( "KiCad se cerró antes de que terminara esta respuesta. Escribe «sigue» "
                              "y continúo desde ahí." ) } );
    }

    if( aAll )
        m_view->ClearMessages();
    else if( m_hasAnswer )
        m_answer += older.size();

    m_view->Restore( std::move( older ) );

    if( !m_busy )
        m_plan->SetPlan( PlanFrom( aChat ) );
}


/// Cambia en cuanto alguna ventana escribe en su conversación (kicad_ai/chats.py).
static long long ChatsStamp()
{
    wxString home;

    if( !wxGetEnv( wxS( "KICAD_AI_HOME" ), &home ) || home.IsEmpty() )
        home = wxFileName::GetHomeDir() + wxS( "/.kicad-ai" );

    long long newest = 0;
    wxDir     dir;

    if( const wxString chats = home + wxS( "/chats" ); wxDir::Exists( chats ) && dir.Open( chats ) )
    {
        wxString name;

        for( bool more = dir.GetFirst( &name, wxS( "*.jsonl" ), wxDIR_FILES ); more; more = dir.GetNext( &name ) )
            newest = std::max( newest, static_cast<long long>( wxFileModificationTime( chats + wxS( "/" ) + name ) ) );
    }

    return newest;
}


void AI_CHAT_PANEL::syncChat()
{
    // Solo la ventana que se está mirando, y sin encender el motor de la principal cada vez.
    wxTopLevelWindow* top = wxDynamicCast( wxGetTopLevelParent( this ), wxTopLevelWindow );

    if( m_busy || !m_chatLoaded || m_chatProject.IsEmpty() || !top || !top->IsActive() )
        return;

    const long long stamp = ChatsStamp();

    if( stamp == m_chatStamp )
        return;

    // Lo escrito en este mismo segundo puede no estar entero: se mira otra vez en la próxima vuelta.
    m_chatStamp = stamp >= static_cast<long long>( wxDateTime::Now().GetTicks() ) - 1 ? 0 : stamp;

    if( !m_engine->IsRunning() )
    {
        m_chatLoaded = false;       // la principal tiene el motor apagado: la trae entera y lo apaga
        loadChat();
        return;
    }

    m_engine->Request( { { "cmd", "chat_news" }, { "project", std::string( m_chatProject.ToUTF8() ) } },
            [this, project = m_chatProject]( const nlohmann::json& aEvent )
            {
                if( Str( aEvent, "type" ) == "chat" && project == m_chatProject && !m_busy )
                    showChat( aEvent, true );
            } );
}


void AI_CHAT_PANEL::updateProgress()
{
    m_plan->SetPart( m_part );

    if( m_work && !m_work->Gone() )
        m_work->Progress( PlanShare( m_plan->Plan(), m_part ) );
}


void AI_CHAT_PANEL::follow( bool aOn, bool aKeep )
{
    m_following = aOn;

    if( aKeep )
    {
        m_followAi = aOn;
        saveSettings();
    }

    if( m_drawer && !m_manager )
        m_drawer( { { "op", "follow" }, { "on", aOn } } );

    if( m_work && !m_work->Gone() )
        m_work->SetFollowing( aOn );

    // «Seguir trabajando» también quita las pausas del dibujo; mover la vista a mano, no.
    if( m_engine->IsRunning() && !m_manager )
        m_engine->Request( { { "cmd", "follow" }, { "on", aOn } }, nullptr );
}


bool AI_CHAT_PANEL::nothingDrawn()
{
    return m_drawer && !m_manager && m_drawer( { { "op", "empty" } } ).value( "empty", false );
}


void AI_CHAT_PANEL::uncover()
{
    if( m_work && !m_manager && m_work->Covering() && !nothingDrawn() )
        m_work->Uncover();
}


void AI_CHAT_PANEL::showWork( const nlohmann::json& aEvent )
{
    const std::string type = Str( aEvent, "type" );

    if( type == "plan" )
    {
        m_part = 0.0;
        m_plan->SetPlan( PlanFrom( aEvent ) );
        updateProgress();
    }
    else if( type == "progress" )
    {
        m_part = aEvent.value( "part", 0.0 );
        updateProgress();
    }

    if( m_work && m_work->Gone() )      // se cambió de modo a media respuesta
        m_work.reset();

    // Lo que hace un editor ya se ve en él, salvo que trabaje escondido.
    if( !m_work || ( m_manager && m_mirroring && CurrentLook() == LOOK::SIDE ) )
        return;

    if( type == "begin" )
    {
        m_work->Begin( nothingDrawn() );
        m_work->SetFollowing( aEvent.value( "on", true ) );
        updateProgress();
    }
    else if( type == "end" )
    {
        m_work->End( aEvent.value( "stopped", false ) );
    }
    else if( type == "tool_call" )
    {
        m_work->Step( Str( aEvent, "activity" ), WStr( aEvent, "label" ), WStr( aEvent, "detail" ) );
        updateProgress();
    }
    else if( type == "tool_progress" )
    {
        m_work->Detail( WStr( aEvent, "detail" ) );
    }
    else if( type == "show" )
    {
        wxLogNull quiet;
        READ_PAGE page;
        page.part = WStr( aEvent, "title" );
        page.page = aEvent.value( "page", 1 );
        page.path = WStr( aEvent, "path" );
        page.title = page.part + wxString::Format( T( " · página %d" ), page.page );

        if( !page.image.LoadFile( WStr( aEvent, "image" ), wxBITMAP_TYPE_PNG ) )
            return;

        m_work->SetPages(
                [this]( const wxString& aPdf, int aPage, std::function<void( const wxImage&, int, int )> aDone )
                {
                    m_engine->Request( { { "cmd", "page" }, { "path", std::string( aPdf.ToUTF8() ) }, { "page", aPage } },
                                       [aDone]( const nlohmann::json& aAnswer )
                                       {
                                           wxLogNull hush;
                                           wxImage   image;

                                           if( Str( aAnswer, "type" ) == "page" && image.LoadFile( WStr( aAnswer, "image" ), wxBITMAP_TYPE_PNG ) )
                                               aDone( image, aAnswer.value( "page", 1 ), aAnswer.value( "pages", 1 ) );
                                       } );
                } );

        for( const nlohmann::json& one : aEvent.value( "clips", nlohmann::json::array() ) )
        {
            const std::vector<double> box = one.value( "box", std::vector<double>() );
            PAGE_CLIP                 clip;

            if( box.size() != 4 || !clip.image.LoadFile( WStr( one, "image" ), wxBITMAP_TYPE_PNG ) )
                continue;

            clip.box = wxRect2DDouble( box[0], box[1], box[2] - box[0], box[3] - box[1] );
            clip.note = WStr( one, "note" );
            page.clips.push_back( clip );
        }

        m_work->Page( page, aEvent.value( "first", false ) );
    }
}


void AI_CHAT_PANEL::sendToEngine( const wxString& aText, bool aFromBox )
{
    loadChat();     // antes que el mensaje nuevo, o saldría dos veces

    if( std::exchange( m_blank, false ) )
        m_engine->Request( { { "cmd", "reset" }, { "project", std::string( projectFile().ToUTF8() ) } }, nullptr );

    m_ask->SetQuestions( {} );

    // La lista del encargo anterior, ya acabada, no es de este.
    if( PlanShare( m_plan->Plan(), 0.0 ) >= 1.0 )
        m_plan->SetPlan( {} );

    m_answering = true;
    m_stopped = false;
    m_failed = false;
    m_view->Add( { CHAT_MESSAGE::ROLE::USER, aText } );

    if( aFromBox )
    {
        m_input->Clear();
        m_view->ShowEnd();  // acaba de escribirlo: querrá ver la respuesta
    }

    setBusy( true );
    m_hasAnswer = false;
    m_turnUsedTools = false;
    tellManager( { { "type", "begin" }, { "text", std::string( aText.ToUTF8() ) },
                   { "editor", std::string( m_editor.ToUTF8() ) } } );

    // La IA tiene que saber qué archivos están abiertos aunque KiCad no le conteste.
    wxFileName schematic( projectFile() );

    if( !schematic.GetName().IsEmpty() )
        schematic.SetExt( wxS( "kicad_sch" ) );

    m_engine->Request( { { "cmd", "send" },
                         { "text", std::string( aText.ToUTF8() ) },
                         { "board_path", std::string( boardPath().ToUTF8() ) },
                         { "schematic_path", std::string( schematic.GetFullPath().ToUTF8() ) },
                         { "project", std::string( projectFile().ToUTF8() ) },
                         { "layout", m_sheets ? "hojas" : "bloques" },
                         { "goal", CurrentGoal() < 0 ? "" : Goals()[CurrentGoal()].id },
                         { "pictures", true },
                         { "canvas", static_cast<bool>( m_drawer ) } },
            [this]( const nlohmann::json& aEvent ) { onTurn( aEvent ); } );
}


void AI_CHAT_PANEL::tellManager( const nlohmann::json& aEvent )
{
    if( m_manager || !m_frame || Str( aEvent, "type" ) == "canvas" )
        return;

    if( wxWindow* top = m_frame->Kiway().GetTop(); top && top != m_frame )
        HandOver( wxWindow::FindWindowByName( CHAT_WINDOW_NAME, top ),
                  { { "op", "turn" }, { "editor", std::string( m_editor.ToUTF8() ) }, { "event", aEvent } } );
}


void AI_CHAT_PANEL::onMirrored( const nlohmann::json& aEvent )
{
    const std::string type = Str( aEvent, "type" );

    if( m_busy && !m_remote )
    {
        m_waiting.push_back( aEvent );
        return;
    }

    if( type == "begin" )
    {
        KIWAY_PLAYER* player = m_manager->Kiway().Player( Str( aEvent, "editor" ) == "pcbnew" ? FRAME_PCB_EDITOR : FRAME_SCH,
                                                          false );
        m_remote = ChatOf( player );

        if( !m_remote )
            return;

        m_mirroring = true;
        m_chatLoaded = true;            // sigue la misma conversación: no hace falta volver a leerla
        m_chatProject = projectFile();
        m_answering = true;
        m_stopped = false;
        m_failed = false;
        m_view->Add( { CHAT_MESSAGE::ROLE::USER, WStr( aEvent, "text" ) } );
        setBusy( true );
        m_hasAnswer = false;
        m_turnUsedTools = false;
    }
    else if( m_remote )
    {
        onTurn( aEvent );
    }
}


void AI_CHAT_PANEL::onTurn( const nlohmann::json& aEvent )
{
    const std::string type = Str( aEvent, "type" );
    tellManager( aEvent );

    if( type == "plan" || type == "progress" || type == "tool_call" || type == "tool_progress" || type == "show" )
    {
        showWork( aEvent );
        tellOthers( { { "op", "work" }, { "event", aEvent } } );
    }

    if( type == "made" )
    {
        if( m_sound && !m_mirroring )      // si contesta un editor, ya sonó allí
            Chime( Str( aEvent, "what" ) == "pcb" );
    }
    else if( type == "result" )
    {
        if( m_manager )
        {
            // El resultado se ve al momento; lo que investigó queda en su pestaña.
            if( aEvent.value( "first", false ) && m_work && !m_work->Gone() && m_work->HasResearch() )
                m_work->ShowResearch( false );

            RESULT_VIEW::ShowMade( m_manager, Str( aEvent, "what" ) == "pcb", WStr( aEvent, "path" ), aEvent.value( "first", false ) );
        }
    }
    else if( type == "ask" )
    {
        showQuestions( aEvent );
    }
    else if( type == "canvas" )
    {
        onCanvasOrder( aEvent );
    }
    else if( type == "text" )
    {
        wxString chunk = WStr( aEvent, "text" );

        if( !m_hasAnswer )
        {
            // Sin espacios sueltos al empezar una respuesta.
            chunk.Trim( false );

            if( chunk.IsEmpty() )
                return;

            m_answer = m_view->Add( { CHAT_MESSAGE::ROLE::ASSISTANT, chunk } );
            m_hasAnswer = true;
        }
        else
        {
            m_view->AppendText( m_answer, chunk );
        }
    }
    else if( type == "tool_call" )
    {
        m_turnUsedTools = true;
        CHAT_MESSAGE step{ CHAT_MESSAGE::ROLE::TOOL, WStr( aEvent, "label" ) };
        step.step = aEvent.value( "step", 0 );
        step.activity = Str( aEvent, "activity" );
        step.detail = WStr( aEvent, "detail" );
        step.state = CHAT_MESSAGE::STATE::RUNNING;
        step.since = wxGetUTCTimeMillis();
        m_view->Add( step );
        m_hasAnswer = false;   // lo que siga va en una burbuja nueva
    }
    else if( type == "tool_result" )
    {
        const bool ok = aEvent.value( "ok", true );
        wxString   summary = WStr( aEvent, "summary" );

        // Un fallo, algo que no está y un error de la IA que ella corrige no son lo mismo.
        const std::string   how = Str( aEvent, "outcome" );
        CHAT_MESSAGE::STATE state = ok ? CHAT_MESSAGE::STATE::DONE
                                       : CHAT_MESSAGE::STATE::FAILED;

        if( how == "retry" )
        {
            state = CHAT_MESSAGE::STATE::RETRY;

            if( !ok )
                summary = T( "Devuelto a la IA para que lo corrija: " ) + summary;
        }
        else if( how == "missing" )
        {
            state = CHAT_MESSAGE::STATE::MISSING;
        }
        else if( !ok )
        {
            summary = summary.IsEmpty() ? T( "Falló sin decir por qué" )
                                        : T( "Fallo: " ) + summary;
        }

        m_view->EndStep( aEvent.value( "step", 0 ), state, summary );

        for( const nlohmann::json& step : aEvent.value( "fixes", nlohmann::json::array() ) )
        {
            if( step.is_number_integer() )
                m_view->EndStep( step.get<int>(), CHAT_MESSAGE::STATE::DONE,
                                 T( "Corregido por la IA en otro intento" ) );
        }
    }
    else if( type == "tool_progress" )
    {
        m_view->SetStepDetail( aEvent.value( "step", 0 ), WStr( aEvent, "detail" ) );
    }
    else if( type == "notice" || type == "error" )
    {
        showError( m_provider, aEvent );
        m_hasAnswer = false;
        m_failed = m_failed || type == "error";

        // La API negó el modelo: no se vuelve a ofrecer.
        if( const std::string gone = Str( aEvent, "retired" ); !gone.empty() )
        {
            if( auto it = m_models.find( m_provider ); it != m_models.end() )
                std::erase( it->second, gone );

            std::erase( m_recents, std::make_pair( m_provider, gone ) );
            saveSettings();
        }
    }
    else if( type == "done" )
    {
        m_view->EndAllSteps( m_stopped );

        if( m_stopped )
            m_view->Add( { CHAT_MESSAGE::ROLE::NOTICE, T( "Paraste la respuesta." ) } );

        // Lo que esperaba sale ahora. Tras parar o fallar vuelve a la caja: decide la persona.
        wxString next = m_urgent;

        if( m_stopped || m_failed || next.IsEmpty() )
        {
            next = JoinMessages( { m_urgent, JoinMessages( m_queue ) } );
            m_queue.clear();
        }

        m_urgent.clear();

        if( ( m_stopped || m_failed ) && !next.IsEmpty() )
        {
            m_input->SetValue( JoinMessages( { next, m_input->GetValue() } ) );
            next.clear();
        }

        m_answering = false;
        m_stopped = false;
        m_remote = nullptr;
        m_mirroring = false;
        setBusy( false );
        m_chatStamp = ChatsStamp();     // lo de ahora ya se ve
        showQueue();
        m_hasAnswer = false;

        // Si la IA usó herramientas pudo cambiar la placa: se revisa otra vez.
        if( m_turnUsedTools )
            RefreshProblems();

        m_turnUsedTools = false;

        if( !next.IsEmpty() )
            sendToEngine( next, false );

        // El editor empezó con el encargo antes de que esta ventana acabara de contarlo.
        for( const nlohmann::json& event : std::exchange( m_waiting, {} ) )
            onMirrored( event );
    }
}


void AI_CHAT_PANEL::onCanvasOrder( const nlohmann::json& aEvent )
{
    // Cambiar de proyecto puede abrir ventanas de KiCad: se hace fuera de la lectura del motor.
    std::string target;

    if( auto it = aEvent.find( "order" ); it != aEvent.end() && it->is_object() )
        target = it->value( "editor", "" );

    const bool other = !m_manager && !target.empty() && m_editor != wxString::FromUTF8( target );

    if( ( m_manager || other ) && !m_inOrder )
    {
        CallAfter(
                [this, aEvent]()
                {
                    m_inOrder = true;
                    onCanvasOrder( aEvent );
                    m_inOrder = false;
                } );
        return;
    }

    nlohmann::json result = { { "ok", false }, { "error", "Este editor no se puede dibujar." } };

    if( auto it = aEvent.find( "order" ); m_drawer && it != aEvent.end() && it->is_object() )
    {
        if( it->value( "op", "" ) == "simulate" && OnShowSimulation )
        {
            std::vector<std::string> probes;

            for( const nlohmann::json& probe : it->value( "probes", nlohmann::json::array() ) )
            {
                if( probe.is_string() )
                    probes.push_back( probe.get<std::string>() );
            }

            OnShowSimulation( probes );
            result = { { "ok", true } };
        }
        else if( other )
        {
            result = otherEditor( wxString::FromUTF8( target ), *it );
        }
        else
        {
            result = m_drawer( *it );
            uncover();

            // La persona se fue a otra hoja: la vista deja de ir detrás.
            if( result.value( "paused", false ) )
                follow( false, false );
        }
    }

    m_engine->Request( { { "cmd", "canvas_result" },
                         { "call", aEvent.value( "call", 0 ) },
                         { "result", result } },
                       nullptr );
}


void AI_CHAT_PANEL::onNewChat( wxCommandEvent& )
{
    newChat();
}


void AI_CHAT_PANEL::newChat()
{
    if( m_busy )
        return;

    m_view->ClearMessages();
    m_plan->SetPlan( {} );
    m_input->Clear();

    m_engine->Request( { { "cmd", "reset" }, { "project", std::string( projectFile().ToUTF8() ) } }, nullptr );
}


void AI_CHAT_PANEL::onModelMenu( wxCommandEvent& )
{
    // El mismo clic que cierra el selector por perder el foco no lo vuelve a abrir.
    if( wxGetUTCTimeMillis() - m_pickerClosed < 250 )
        return;

    withProviders( [this]() { openPicker(); } );
}


void AI_CHAT_PANEL::updateLayoutButton()
{
    m_layoutButton->SetLabel( m_sheets ? T( "Hojas" ) : T( "Bloques" ) );
    m_layoutButton->SetToolTip( T( "Organización del esquema" ) + wxS( "\n" )
                                + ( m_sheets ? T( "Hojas jerárquicas, con el cuadro Placa" )
                                             : T( "Bloques con marco en una sola hoja" ) ) );
    m_layoutButton->GetParent()->Layout();
}


bool AI_CHAT_PANEL::Researching() const
{
    return m_work && !m_work->Gone() && m_work->ResearchShown();
}


bool AI_CHAT_PANEL::Researched() const
{
    return m_work && !m_work->Gone() && ( m_work->Covering() || m_work->HasResearch() );
}


void AI_CHAT_PANEL::ShowSideButton( bool aUseful, bool aShown )
{
    m_sideShown = aShown;
    m_sideButton->SetToolTip( aShown ? T( "Esconder el panel de la derecha" ) : T( "Enseñar el panel de la derecha" ) );
    m_sideButton->SetIconColour( aShown ? THEME::Get().Text() : THEME::Get().Dim() );

    if( m_sideButton->IsShown() != aUseful )
    {
        m_sideButton->Show( aUseful );
        m_sideButton->GetParent()->Layout();
    }
}


void AI_CHAT_PANEL::updateOptions()
{
    if( !m_manager )
        return;

    const int  goal = CurrentGoal();
    const bool side = CurrentLook() == LOOK::SIDE;
    const int  now = 2 * ( goal + 1 ) + side;

    if( std::exchange( m_options, now ) == now )
        return;

    const GOAL& one = Goals()[goal < 0 ? 2 : goal];
    m_goalButton->SetIcon( one.icon );
    m_goalButton->SetLabel( goal < 0 ? T( "Para qué" ) : T( one.name ) );
    m_goalButton->SetToolTip( T( "Para qué lo usas: la IA habla y diseña según eso" ) );
    m_lookButton->SetIcon( side ? ICON::WINDOW : ICON::PANEL );
    m_lookButton->SetLabel( side ? T( "Editor" ) : T( "Visor" ) );
    m_lookButton->SetToolTip( T( "Dónde dibuja la IA" ) );
    m_goalButton->GetParent()->Layout();

    m_ideas.clear();
    showIdeas();
    CallAfter( [this]() { askIdeas(); askAccount( nlohmann::json::object() ); } );      // al crear la ventana, KiCad aún no puede arrancar el motor
}


void AI_CHAT_PANEL::showIdeas()
{
    const int             goal = CurrentGoal();
    const bool            copilot = m_ideasFrom == "copilot";
    std::vector<wxString> examples;

    if( copilot && !m_ideas.empty() )
        examples = m_ideas;
    else if( m_ideasFrom != "none" )
    {
        for( const char* example : Goals()[goal < 0 ? 2 : goal].examples )
            examples.push_back( T( example ) );
    }

    m_view->SetWelcome( T( "Creo el proyecto y empiezo el esquema." ), examples );
    m_view->SetFooter( copilot && !m_ideas.empty() ? T( "Sugerencias de GitHub Copilot · usan los créditos de tu plan" )
                       : copilot && !m_ideasWhy.IsEmpty() ? T( "Copilot no dio sugerencias · ver por qué" )
                       : m_ideasFrom == "none" ? T( "Mostrar sugerencias" )
                                               : T( "Cambiar las sugerencias" ) );
}


void AI_CHAT_PANEL::askIdeas( const std::string& aMode )
{
    const int      goal = CurrentGoal();
    nlohmann::json order = { { "cmd", "ideas" }, { "goal", Goals()[goal < 0 ? 2 : goal].id } };

    if( !aMode.empty() )
        order["mode"] = aMode;

    m_engine->Request( order,
            [this, turn = ++m_ideasTurn]( const nlohmann::json& aEvent )
            {
                if( turn != m_ideasTurn || Str( aEvent, "type" ) != "ideas" )
                    return;

                m_ideas.clear();

                for( const nlohmann::json& one : aEvent.value( "items", nlohmann::json::array() ) )
                {
                    if( one.is_string() )
                        m_ideas.push_back( wxString::FromUTF8( one.get<std::string>() ) );
                }

                m_ideasFrom = Str( aEvent, "mode" );
                m_ideasAccount = Str( aEvent, "github" );
                m_ideasWhy = WStr( aEvent, "why" );
                m_ideasReady = aEvent.value( "ready", false );
                showIdeas();
            } );
}


void AI_CHAT_PANEL::onIdeasMenu()
{
    std::vector<CHOICE> choices = {
        { T( "Las incluidas" ), T( "Ideas para empezar, según para qué lo usas. No gastan nada" ), ICON::SPARKLE },
        { T( "Ninguna" ), T( "El chat vacío, sin sugerencias" ), ICON::CLOSE } };

    // Solo si esta copia trae la conexión con GitHub.
    if( m_ideasReady )
        choices.push_back( { T( "Personalizadas con GitHub Copilot" ),
                             m_ideasFrom == "copilot" && !m_ideasWhy.IsEmpty()
                                 ? m_ideasWhy
                                 : T( "Consume créditos de tu plan de GitHub Copilot, también del gratis: una pregunta al día. "
                                      "Le envía los nombres de tus proyectos. La primera vez descarga 160 MB" ),
                             ICON::BULB } );

    ShowChoices( m_goalButton, std::move( choices ), m_ideasFrom == "copilot" ? 2 : m_ideasFrom == "none" ? 1 : 0,
                 [this]( int aPicked ) { chooseIdeas( aPicked ); }, T( "Sugerencias para empezar" ) );
}


void AI_CHAT_PANEL::chooseIdeas( int aPicked )
{
    if( aPicked == 2 && m_ideasAccount.empty() )
        linkGitHub( [this]() { askIdeas( "copilot" ); } );
    else
        askIdeas( aPicked == 2 ? "copilot" : aPicked == 1 ? "none" : "own" );
}


void AI_CHAT_PANEL::onGoalMenu()
{
    std::vector<CHOICE> choices;

    for( const GOAL& goal : Goals() )
        choices.push_back( { T( goal.title ), T( goal.brief ), goal.icon } );

    ShowChoices( m_goalButton, choices, CurrentGoal(),
                 [this]( int aPicked )
                 {
                     SetCurrentGoal( aPicked );
                     updateOptions();
                 },
                 T( "Para qué lo usas" ) );
}


void AI_CHAT_PANEL::onLookMenu()
{
    ShowChoices( m_lookButton,
                 { { T( "En el visor" ), T( "Lo ves al lado del chat, sin abrir más ventanas" ), ICON::PANEL },
                   { T( "En el editor de KiCad" ), T( "Se abre el esquema o la placa y dibuja ahí, delante de ti" ), ICON::WINDOW } },
                 CurrentLook() == LOOK::SIDE ? 1 : 0,
                 [this]( int aPicked )
                 {
                     SetCurrentLook( aPicked == 1 ? LOOK::SIDE : LOOK::CHAT );
                     updateOptions();
                 },
                 T( "Dónde dibuja la IA" ) );
}


bool AI_CHAT_PANEL::settingOn( int aId ) const
{
    if( aId < SET_LOOK )
        return CurrentGoal() == aId - SET_GOAL;

    if( aId < SET_SHEETS )
        return ( CurrentLook() == LOOK::SIDE ) == ( aId - SET_LOOK == 1 );

    if( aId < SET_IDEAS )
        return m_sheets == ( aId == SET_SHEETS );

    if( aId < SET_PERMITS )
        return ( m_ideasFrom == "copilot" ? 2 : m_ideasFrom == "none" ? 1 : 0 ) == aId - SET_IDEAS;

    if( aId < SET_GITHUB )
        return m_fullAccess == ( aId - SET_PERMITS == 1 );

    if( aId == SET_FOLLOW )
        return m_followAi;

    if( aId == SET_SOUND )
        return m_sound;

    if( aId >= SET_CLICK && aId < SET_MODELS )
        return static_cast<int>( m_clickKey ) == aId - SET_CLICK;

    return aId >= SET_KEEP && aId < SET_FOLDER && KEEP_CHOICES[aId - SET_KEEP] == m_keepDays;
}


void AI_CHAT_PANEL::onSettingShown( wxUpdateUIEvent& aEvent )
{
    const int id = aEvent.GetId();

    if( id == SET_GITHUB )
    {
        aEvent.Enable( m_ideasReady || !m_ideasAccount.empty() );
        aEvent.SetText( m_ideasAccount.empty() ? T( "Conectar GitHub…" )
                                               : wxString::Format( T( "Desvincular GitHub (%s)" ), wxString::FromUTF8( m_ideasAccount ) ) );
    }
    else if( id != SET_MODELS && id != SET_FOLDER )
    {
        aEvent.Check( settingOn( id ) );

        if( id == SET_IDEAS + 2 )
            aEvent.Enable( m_ideasReady );
    }
}


void AI_CHAT_PANEL::onSetting( wxCommandEvent& aEvent )
{
    const int id = aEvent.GetId();

    if( id < SET_LOOK )
    {
        SetCurrentGoal( id - SET_GOAL );
        updateOptions();
    }
    else if( id < SET_SHEETS )
    {
        SetCurrentLook( id - SET_LOOK == 1 ? LOOK::SIDE : LOOK::CHAT );
        updateOptions();
    }
    else if( id < SET_IDEAS )
    {
        m_sheets = id == SET_SHEETS;
        updateLayoutButton();
        saveSettings();
    }
    else if( id < SET_PERMITS )
        chooseIdeas( id - SET_IDEAS );
    else if( id < SET_GITHUB )
        askAccount( { { "mode", id - SET_PERMITS == 1 ? "full" : "ask" } } );
    else if( id == SET_GITHUB && m_ideasAccount.empty() )
        linkGitHub();
    else if( id == SET_GITHUB )
        askAccount( { { "unlink", true } } );
    else if( id == SET_FOLLOW )
        follow( !m_followAi, true );
    else if( id == SET_SOUND )
    {
        m_sound = !m_sound;
        saveSettings();

        if( m_sound )
            Chime( false );
    }
    else if( id < SET_MODELS )
    {
        m_clickKey = static_cast<CLICK_KEY>( id - SET_CLICK );
        saveSettings();
    }
    else if( id == SET_MODELS )
        withProviders( [this]() { openPicker( std::string(), true ); } );
    else if( id < SET_FOLDER )
    {
        m_keepDays = KEEP_CHOICES[id - SET_KEEP];
        m_engine->Request( { { "cmd", "libraries" }, { "action", "keep" }, { "days", m_keepDays } }, nullptr );
    }
    else if( id == SET_FOLDER )
        WELCOME_PAGE::ChooseFolder( this );
}


void AI_CHAT_PANEL::askAccount( nlohmann::json aChange )
{
    aChange["cmd"] = "account";
    m_engine->Request( std::move( aChange ), [this]( const nlohmann::json& aEvent ) { takeAccount( aEvent ); } );
}


void AI_CHAT_PANEL::takeAccount( const nlohmann::json& aEvent )
{
    if( Str( aEvent, "type" ) != "account" )
    {
        m_view->Add( { CHAT_MESSAGE::ROLE::NOTICE, WStr( aEvent, "text" ) } );
        return;
    }

    m_ideasAccount = Str( aEvent, "github" );
    m_ideasReady = aEvent.value( "ready", m_ideasReady );
    m_fullAccess = Str( aEvent, "mode" ) == "full";
    m_keepDays = aEvent.value( "keep", m_keepDays );
}


void AI_CHAT_PANEL::linkGitHub( std::function<void()> aLinked )
{
    m_view->Add( { CHAT_MESSAGE::ROLE::NOTICE,
                   T( "Abrí tu navegador para conectar GitHub: pulsa «Authorize» y elige tus repositorios. Luego vuelve aquí." ) } );

    m_engine->Request( { { "cmd", "account" }, { "link", true } },
            [this, aLinked]( const nlohmann::json& aEvent )
            {
                const bool done = Str( aEvent, "type" ) == "account";

                if( done )
                    m_ideasAccount = Str( aEvent, "github" );

                if( done && aLinked )
                    aLinked();

                m_view->Add( { CHAT_MESSAGE::ROLE::NOTICE,
                               done ? wxString::Format( T( "GitHub conectado como %s." ), WStr( aEvent, "github" ) )
                                    : WStr( aEvent, "text" ) } );
            } );
}


void AI_CHAT_PANEL::showQuestions( const nlohmann::json& aEvent )
{
    std::vector<ASK_QUESTION> questions;

    for( const nlohmann::json& one : aEvent.value( "questions", nlohmann::json::array() ) )
    {
        ASK_QUESTION question{ WStr( one, "question" ), {} };

        for( const nlohmann::json& option : one.value( "options", nlohmann::json::array() ) )
            question.options.push_back( { WStr( option, "label" ), WStr( option, "about" ) } );

        questions.push_back( std::move( question ) );
    }

    m_permit = Str( aEvent, "permit" );
    m_ask->SetQuestions( std::move( questions ), !m_permit.empty() );
}


void AI_CHAT_PANEL::onLayoutMenu( wxCommandEvent& )
{
    ShowChoices( m_layoutButton,
                 { { T( "Hojas" ), T( "Una hoja por función, dentro del cuadro Placa" ), ICON::SHEETS },
                   { T( "Bloques" ), T( "Todo en una sola hoja, con un marco por función" ), ICON::BLOCKS } },
                 m_sheets ? 0 : 1,
                 [this]( int aPicked )
                 {
                     m_sheets = aPicked == 0;
                     updateLayoutButton();
                     saveSettings();
                 },
                 T( "Organización del esquema" ) );
}


bool AI_CHAT_PANEL::connected( const PROVIDER_INFO& aProvider ) const
{
    if( aProvider.status == "planned" )
        return false;

    if( aProvider.NeedsKey() )
        return aProvider.hasEnvKey || !loadKey( aProvider.id ).IsEmpty();

    if( aProvider.UsesLogin() )
        return aProvider.signedIn;

    return aProvider.id == m_provider || aProvider.id == m_pickFocus;
}


void AI_CHAT_PANEL::openPicker( const std::string& aFocus, bool aManage )
{
    if( m_busy )
        return;

    // Otra ventana pudo añadir una cuenta.
    loadAccounts();
    nameAccounts();

    m_pickFocus = aFocus.empty() ? m_provider : aFocus;
    m_modelErrors.clear();

    if( !m_picker )
    {
        using MODE = MODEL_PICKER::MODE;
        const bool    any = std::any_of( m_providers.begin(), m_providers.end(), [this]( const PROVIDER_INFO& p ) { return connected( p ); } );
        MODEL_PICKER* picker = new MODEL_PICKER( m_modelButton, !any ? MODE::CONNECT : aManage ? MODE::MANAGE : MODE::PICK,
                                                 [this]( const PICK_ROW& aRow ) { onPicked( aRow ); } );
        picker->OnMode = [this]() { fillPicker(); };
        picker->OnMore = [this]( const PICK_ROW& aRow ) { providerMenu( aRow.provider ); };
        picker->OnStar = [this]( const PICK_ROW& aRow )
        {
            ToggleModel( m_stars, aRow.provider, aRow.value );
            saveSettings();
            fillPicker();
        };
        picker->OnFold = [this]( const PICK_ROW& aRow )
        {
            if( !m_folded.erase( aRow.provider ) )
                m_folded.insert( aRow.provider );

            fillPicker();
        };
        picker->OnClosed = [this]()
        {
            m_pickerClosed = wxGetUTCTimeMillis();
            m_picker = nullptr;
        };
        m_picker = picker;
    }

    for( const PROVIDER_INFO& provider : m_providers )
    {
        if( connected( provider ) )
            loadModels( provider );
    }

    fillPicker();
}


void AI_CHAT_PANEL::loadModels( const PROVIDER_INFO& aProvider )
{
    const std::string id = aProvider.id;

    if( m_models.count( id ) || m_loading.count( id ) )
        return;

    nlohmann::json request = { { "cmd", "models" }, { "provider", id } };

    if( const wxString key = aProvider.NeedsKey() ? loadKey( id ) : wxString(); !key.IsEmpty() )
        request["api_key"] = std::string( key.ToUTF8() );

    m_loading.insert( id );
    m_engine->Request( request,
            [this, id]( const nlohmann::json& aEvent )
            {
                m_loading.erase( id );

                if( Str( aEvent, "type" ) == "models" )
                {
                    std::vector<std::string>& models = m_models[id];
                    models.clear();

                    for( const nlohmann::json& model : aEvent.value( "models", nlohmann::json::array() ) )
                    {
                        if( model.is_string() )
                            models.push_back( model.get<std::string>() );
                    }
                }
                else
                {
                    if( aEvent.value( "login", false ) )
                        setSignedIn( id, false );

                    m_modelErrors[id] = Str( aEvent, "text" );
                }

                if( m_picker )
                    fillPicker();
            } );
}


void AI_CHAT_PANEL::fillPicker()
{
    using KIND = PICK_ROW::KIND;

    auto utf = []( const wxString& aText ) { return std::string( aText.ToUTF8() ); };
    auto shortName = [&]( const PROVIDER_INFO& aProvider )
    { return utf( aProvider.name.BeforeFirst( '(' ).Trim() ); };

    // El título de un grupo: con sobrenombre lleva también de quién es.
    auto title = [&]( const PROVIDER_INFO& aProvider )
    { return shortName( aProvider ) + ( aProvider.account.IsEmpty() ? "" : " · " + utf( aProvider.brand.BeforeFirst( '(' ).Trim() ) ); };

    if( !m_picker )
        return;

    std::vector<PICK_ROW> rows;
    auto add = [&]( KIND aKind, const std::string& aLabel, const std::string& aDetail = "",
                    const std::string& aProvider = "", const std::string& aValue = "" ) -> PICK_ROW&
    { return rows.emplace_back( PICK_ROW{ aKind, aLabel, aDetail, aProvider, aValue } ); };

    // Primero el proveedor en uso, o el que se acaba de conectar.
    std::vector<const PROVIDER_INFO*> on;
    std::vector<const PROVIDER_INFO*> off;

    for( const PROVIDER_INFO& provider : m_providers )
    {
        if( connected( provider ) )
            on.insert( provider.id == m_pickFocus ? on.begin() : on.end(), &provider );
        else if( provider.status != "planned" )
            off.push_back( &provider );
    }

    auto in = []( const RECENT_MODELS& aList, const std::string& aProvider, const std::string& aModel )
    { return std::find( aList.begin(), aList.end(), std::make_pair( aProvider, aModel ) ) != aList.end(); };

    m_picker->SetCustomTarget( "", "" );

    if( m_picker->Mode() == MODEL_PICKER::MODE::CONNECT )
    {
        for( const PROVIDER_INFO* provider : off )
        {
            add( KIND::ACTION, title( *provider ),
                 utf( provider->NeedsKey() ? T( "Clave de API" )
                                           : provider->UsesLogin() ? T( "Entrar con tu cuenta" ) : T( "En tu equipo" ) ),
                 provider->id, "connect" ).logo = true;
        }

        // Otra cuenta del mismo; las que ya son otra cuenta no se repiten.
        bool titled = false;

        for( const PROVIDER_INFO* provider : on )
        {
            if( !provider->NeedsKey() || provider->id.find( '#' ) != std::string::npos )
                continue;

            if( !std::exchange( titled, true ) )
                add( KIND::HEADER, utf( T( "Ya conectados" ) ) );

            add( KIND::ACTION, utf( provider->brand.BeforeFirst( '(' ).Trim() ), utf( T( "Añadir otra clave" ) ), provider->id, "add" ).logo = true;
        }

        m_picker->SetRows( std::move( rows ) );
        return;
    }

    // Lo que falta de un proveedor: la lista está de camino o no llegó.
    auto state = [&]( const PROVIDER_INFO& aProvider, bool aNone ) -> std::string
    {
        if( m_loading.count( aProvider.id ) )
            return utf( T( "Pidiendo la lista de modelos…" ) );

        if( auto it = m_modelErrors.find( aProvider.id ); it != m_modelErrors.end() )
            return it->second.empty() ? utf( T( "No pude pedir la lista de modelos." ) ) : it->second;

        return aNone ? utf( T( "Este proveedor no dio ningún modelo." ) ) : std::string();
    };

    if( m_picker->Mode() == MODEL_PICKER::MODE::MANAGE )
    {
        for( const PROVIDER_INFO* provider : on )
        {
            const std::vector<std::string>& models = m_models.count( provider->id ) ? m_models.at( provider->id ) : std::vector<std::string>();
            const bool                      closed = m_folded.count( provider->id ) > 0;
            const auto seen = std::count_if( models.begin(), models.end(), [&]( const std::string& m ) { return !in( m_hiddenModels, provider->id, m ); } );

            PICK_ROW& head = add( KIND::HEADER, title( *provider ), models.empty() ? "" : std::to_string( seen ) + " de " + std::to_string( models.size() ), provider->id );
            head.logo = head.card = true;
            head.closed = closed;

            for( const std::string& model : models )
            {
                PICK_ROW& row = add( KIND::MODEL, ModelName( model ), "", provider->id, model );
                row.toggle = true;
                row.off = in( m_hiddenModels, provider->id, model );
                row.closed = closed;
                row.tag = IsFreeModel( model ) ? utf( T( "Gratis" ) ) : "";
            }

            if( const std::string text = state( *provider, models.empty() ); !text.empty() )
            {
                PICK_ROW& note = add( KIND::NOTE, text );
                note.toggle = true;
                note.closed = closed;
            }
        }

        m_picker->SetRows( std::move( rows ) );
        return;
    }

    auto addModel = [&]( const PROVIDER_INFO& aProvider, const std::string& aModel, bool aNamed )
    {
        PICK_ROW& row = add( KIND::MODEL, ModelName( aModel ), "", aProvider.id, aModel );
        row.current = aProvider.id == m_provider && aModel == m_model;
        row.starred = in( m_stars, aProvider.id, aModel );
        row.by = aNamed ? shortName( aProvider ) : "";
        row.tag = IsFreeModel( aModel ) ? utf( T( "Gratis" ) ) : aProvider.auth == "none" ? utf( T( "En tu equipo" ) ) : "";
    };

    // Arriba los suyos; un modelo sale una sola vez.
    RECENT_MODELS shown;

    for( const auto& [name, list] : { std::pair( T( "Favoritos" ), &m_stars ), std::pair( T( "Recientes" ), &m_recents ) } )
    {
        bool titled = false;

        for( const auto& [id, model] : *list )
        {
            const PROVIDER_INFO* provider = findProvider( id );

            if( !provider || !connected( *provider ) || in( m_hiddenModels, id, model ) || in( shown, id, model ) )
                continue;

            if( !std::exchange( titled, true ) )
                add( KIND::HEADER, utf( name ) );

            shown.emplace_back( id, model );
            addModel( *provider, model, true );
        }
    }

    for( const PROVIDER_INFO* provider : on )
    {
        std::vector<std::string> models;

        if( auto it = m_models.find( provider->id ); it != m_models.end() )
            models = it->second;

        const std::string text = state( *provider, models.empty() );

        // El que está en uso se ve aunque la lista no haya llegado o ya no lo traiga.
        if( provider->id == m_provider && !m_model.empty() && std::find( models.begin(), models.end(), m_model ) == models.end() )
            models.insert( models.begin(), m_model );

        std::erase_if( models, [&]( const std::string& m )
                       {
                           const bool inUse = provider->id == m_provider && m == m_model;
                           return in( shown, provider->id, m ) || ( !inUse && in( m_hiddenModels, provider->id, m ) );
                       } );

        if( models.empty() && text.empty() )
            continue;

        add( KIND::HEADER, title( *provider ), "", provider->id ).logo = true;

        for( const std::string& model : models )
            addModel( *provider, model, false );

        if( !text.empty() )
            add( KIND::NOTE, text );
    }

    if( rows.empty() )
        add( KIND::NOTE, utf( T( "Los apagaste todos. Enciende alguno en los ajustes de arriba." ) ) );

    const PROVIDER_INFO* focus = findProvider( m_pickFocus );

    if( focus && connected( *focus ) )
        m_picker->SetCustomTarget( focus->id, shortName( *focus ) );

    m_picker->SetRows( std::move( rows ) );
}


void AI_CHAT_PANEL::providerMenu( const std::string& aProvider )
{
    const PROVIDER_INFO* provider = findProvider( aProvider );

    if( !provider || !m_picker )
        return;

    std::vector<CHOICE>      choices;
    std::vector<std::string> values;
    auto add = [&]( const wxString& aTitle, const char* aValue, bool aLine = false )
    {
        CHOICE choice;
        choice.title = aTitle;
        choice.line = aLine;
        choices.push_back( choice );
        values.push_back( aValue );
    };

    if( m_models.count( aProvider ) )
    {
        add( T( "Activar todos los modelos" ), "on" );
        add( T( "Desactivar todos los modelos" ), "off" );
    }

    if( provider->NeedsKey() && !loadKey( aProvider ).IsEmpty() )
    {
        add( provider->account.IsEmpty() ? T( "Ponerle un sobrenombre…" ) : T( "Cambiar el sobrenombre…" ), "rename", !choices.empty() );
        add( T( "Añadir otra clave…" ), "add" );
        add( T( "Olvidar la clave de API" ), "forget" );
    }
    else if( provider->UsesLogin() )
    {
        add( T( "Ver el uso de mi plan de ChatGPT" ), "usage", !choices.empty() );
        add( T( "Usar otra cuenta de ChatGPT…" ), "account" );
        add( T( "Cerrar sesión de ChatGPT" ), "logout" );
    }

    const int picked = choices.empty() ? -1 : m_picker->Ask( choices );

    if( picked < 0 || !m_picker )
        return;

    if( values[picked] == "on" || values[picked] == "off" )
    {
        std::erase_if( m_hiddenModels, [&]( const auto& one ) { return one.first == aProvider; } );

        if( values[picked] == "off" )
        {
            for( const std::string& model : m_models[aProvider] )
                m_hiddenModels.emplace_back( aProvider, model );
        }

        saveSettings();
        fillPicker();
        return;
    }

    m_picker->Dismiss();

    PICK_ROW row;
    row.kind = PICK_ROW::KIND::ACTION;
    row.provider = aProvider;
    row.value = values[picked];
    onPicked( row );
}


void AI_CHAT_PANEL::onPicked( const PICK_ROW& aRow )
{
    if( aRow.toggle )
    {
        if( aRow.off )
            std::erase( m_hiddenModels, std::make_pair( aRow.provider, aRow.value ) );
        else
            m_hiddenModels.emplace_back( aRow.provider, aRow.value );

        saveSettings();
        fillPicker();
        return;
    }

    const PROVIDER_INFO* provider = findProvider( aRow.provider );

    if( m_busy || !provider )
        return;

    const std::string id = aRow.provider;

    if( aRow.kind == PICK_ROW::KIND::MODEL )
    {
        if( aRow.value != m_model || id != m_provider || !m_configured )
            configure( id, aRow.value, announce( id ) );
    }
    else if( aRow.value == "connect" )
        chooseProvider( *provider );
    else if( aRow.value == "rename" )
    {
        renameAccount( id );
        openPicker( id, true );
    }
    else if( aRow.value == "add" )
        addAccount( id );
    else if( aRow.value == "forget" )
        forgetKey( id );
    else if( aRow.value == "usage" )
        wxLaunchDefaultBrowser( wxS( "https://chatgpt.com/settings/usage" ) );
    else if( aRow.value == "account" )
        login( id, true, [this]() { openPicker(); } );
    else if( aRow.value == "logout" )
        logout( id );
}


void AI_CHAT_PANEL::onKeyDown( wxKeyEvent& aEvent )
{
    int key = aEvent.GetKeyCode();

    if( ( key == WXK_RETURN || key == WXK_NUMPAD_ENTER ) && !aEvent.ShiftDown() )
    {
        Send();
        return;
    }

    if( key == WXK_ESCAPE && m_busy )
    {
        stopAnswer();
        return;
    }

    aEvent.Skip();
}


// ------------------------------------------------------------------- problemas

namespace
{

PROBLEM ParseProblem( const nlohmann::json& aJson )
{
    PROBLEM p;
    auto    str = [&aJson]( const char* aKey ) { return Str( aJson, aKey ); };
    auto    num = [&aJson]( const char* aKey )
    {
        auto it = aJson.find( aKey );
        return it != aJson.end() && it->is_number() ? it->get<double>() : 0.0;
    };

    p.id = str( "id" );
    p.kind = IssueKindFromCategory( str( "category" ) );
    p.title = str( "title" );
    p.summary = str( "summary" );
    p.detail = str( "detail" );
    p.place = str( "place" );
    p.layer = str( "layer" );
    p.source = str( "source" );
    p.search = str( "search" );
    p.x = num( "x_mm" );
    p.y = num( "y_mm" );

    if( auto it = aJson.find( "area" ); it != aJson.end() && it->is_object() )
    {
        auto coord = [&it]( const char* aKey )
        {
            auto c = it->find( aKey );
            return c != it->end() && c->is_number() ? c->get<double>() : 0.0;
        };

        p.area = { coord( "x0" ), coord( "y0" ), coord( "x1" ), coord( "y1" ) };
    }

    if( auto it = aJson.find( "near" ); it != aJson.end() && it->is_object() )
    {
        p.nearRef = Str( *it, "ref" );

        if( auto pad = it->find( "pad" ); pad != it->end() )
            p.nearPad = pad->is_string() ? pad->get<std::string>() : pad->dump();
    }

    if( auto it = aJson.find( "nets" ); it != aJson.end() && it->is_array() )
    {
        for( const nlohmann::json& net : *it )
        {
            if( net.is_string() )
                p.nets.push_back( net.get<std::string>() );
        }
    }

    if( auto it = aJson.find( "evidence" ); it != aJson.end() && it->is_array() )
    {
        for( const nlohmann::json& ev : *it )
        {
            if( ev.is_object() )
                p.evidence.push_back( { Str( ev, "label" ), Str( ev, "text" ), Str( ev, "source" ) } );
        }
    }

    return p;
}


long long FileStamp( const wxString& aPath )
{
    wxFileName fn( aPath );

    if( !fn.FileExists() )
        return 0;

    wxLogNull noLog;
    return fn.GetModificationTime().GetValue().GetValue();
}

} // namespace


void AI_CHAT_PANEL::AttachCanvas( EDA_DRAW_FRAME* aFrame, const wxString& aEditor )
{
    DetachCanvas();

    m_frame = aFrame;
    m_editor = aEditor;

    if( !aFrame )
        return;

    m_canvas = std::make_unique<CANVAS_LINK>( aFrame, aEditor );
    m_drawer = MakeDrawer( aEditor, aFrame );
    m_canvas->SetClickKey( m_clickKey );
    m_work = std::make_unique<WORK_VIEW>( aFrame->GetCanvas() );
    m_work->OnFollow = [this]( bool aOn )
    {
        follow( aOn, true );
    };

    // Quien mueve el dibujo quiere mirar otra cosa: la vista deja de ir detrás hasta que la pida.
    for( const wxEventTypeTag<wxMouseEvent>& type : { wxEVT_MOUSEWHEEL, wxEVT_MIDDLE_DOWN, wxEVT_LEFT_DOWN } )
    {
        aFrame->GetCanvas()->Bind( type,
                [panel = wxWeakRef<AI_CHAT_PANEL>( this )]( wxMouseEvent& aEvent )
                {
                    aEvent.Skip();

                    if( panel && panel->m_following )
                        panel->follow( false, false );
                } );
    }

    m_canvas->OnPick = [this]( int aIndex )
    {
        m_problemList->Select( aIndex );
    };

    m_canvas->OnSearch = [this]( int aIndex )
    {
        m_problemList->Select( aIndex );

        if( aIndex >= 0 && aIndex < static_cast<int>( m_visibleProblems.size() ) )
            Ask( wxString::FromUTF8( m_visibleProblems[aIndex].search ) );
    };

    // Primera revisión cuando el editor ya terminó de abrir, y después cada vez
    // que se guarda la placa.
    CallAfter(
            [this]()
            {
                loadChat();
                RefreshProblems();
            } );
    m_boardTimer.Start( 3000 );
}


void AI_CHAT_PANEL::DetachCanvas()
{
    if( m_canvas )
        m_canvas->Detach();

    m_canvas.reset();
    m_work.reset();
    m_drawer = nullptr;
    m_frame = nullptr;
}


wxString AI_CHAT_PANEL::projectFile() const
{
    const EDA_BASE_FRAME* frame = m_manager ? m_manager : m_frame;
    return frame ? frame->Prj().GetProjectFullName() : wxString();
}


wxString AI_CHAT_PANEL::boardPath() const
{
    if( m_frame )
    {
        if( wxFileName current( m_frame->GetCurrentFileName() ); current.GetExt() == wxS( "kicad_pcb" ) )
            return current.GetFullPath();
    }

    // En el esquemático y en la ventana principal, la placa del mismo proyecto.
    wxFileName project( projectFile() );

    if( !project.IsOk() || project.GetName().IsEmpty() )
        return wxEmptyString;

    project.SetExt( wxS( "kicad_pcb" ) );
    return project.GetFullPath();
}


wxString AI_CHAT_PANEL::schematicPath() const
{
    if( !m_frame )
        return wxEmptyString;

    const wxFileName current( m_frame->GetCurrentFileName() );

    if( current.GetExt() != wxS( "kicad_sch" ) )
        return wxEmptyString;

    // La hoja principal, que es la que lleva a todas las demás.
    wxFileName root( m_frame->Prj().GetProjectFullName() );
    root.SetExt( wxS( "kicad_sch" ) );
    return root.IsOk() && root.FileExists() ? root.GetFullPath() : current.GetFullPath();
}


/// Cambia al guardar la placa o, en el editor de esquemas, cualquiera de sus hojas abiertas.
long long AI_CHAT_PANEL::reviewStamp( const wxString& aBoard ) const
{
    long long stamp = FileStamp( aBoard );

    if( const wxString schematic = schematicPath(); !schematic.IsEmpty() )
        stamp += FileStamp( schematic ) + FileStamp( m_frame->GetCurrentFileName() );

    return stamp;
}


void AI_CHAT_PANEL::RefreshProblems()
{
    if( m_manager )
        return;     // sin lista de problemas

    if( m_checking )
    {
        m_checkAgain = true;
        return;
    }

    m_watchedBoard = boardPath();
    m_boardStamp = reviewStamp( m_watchedBoard );
    m_checking = true;
    m_checkAgain = false;
    m_problemList->SetStatus( schematicPath().IsEmpty() ? T( "Revisando la placa…" )
                                                        : T( "Revisando el diseño…" ) );

    m_engine->Request( { { "cmd", "problems" },
                         { "board_path", std::string( m_watchedBoard.ToUTF8() ) },
                         { "schematic", std::string( schematicPath().ToUTF8() ) } },
            [this]( const nlohmann::json& aEvent )
            {
                m_checking = false;
                m_boardFailed = false;

                if( Str( aEvent, "type" ) == "problems" )
                {
                    m_allProblems.clear();

                    if( auto it = aEvent.find( "problems" ); it != aEvent.end() && it->is_array() )
                    {
                        for( const nlohmann::json& item : *it )
                        {
                            if( item.is_object() )
                                m_allProblems.push_back( ParseProblem( item ) );
                        }
                    }

                    // Lo que no se pudo revisar se dice; sin esto parecería que todo está bien.
                    m_reviewNote.clear();

                    if( auto it = aEvent.find( "board_state" ); it != aEvent.end() && it->is_array() )
                    {
                        for( const nlohmann::json& line : *it )
                        {
                            if( !line.is_string() )
                                continue;

                            if( !m_reviewNote.IsEmpty() )
                                m_reviewNote << wxS( "\n" );

                            m_reviewNote << wxString::FromUTF8( line.get<std::string>() );
                        }
                    }

                    m_retriesLeft = 3;
                    showProblems();
                    showReviewNote();
                }
                else
                {
                    // KiCad puede no estar listo justo al abrir: se reintenta solo.
                    if( m_retriesLeft > 0 )
                        m_retriesLeft--;

                    // Un proyecto que solo tiene esquema no es un error.
                    m_problemList->SetStatus( WStr( aEvent, "text" ),
                                              wxFileName::FileExists( m_watchedBoard ) );
                    m_boardFailed = true;
                }

                if( m_checkAgain )
                    CallAfter( [this]() { RefreshProblems(); } );
            } );
}


void AI_CHAT_PANEL::showReviewNote()
{
    // Sin nota y sin problemas la lista muestra «no encontró problemas»; con todos los
    // avisos ignorados no se puede decir eso.
    if( m_reviewNote.IsEmpty() && m_visibleProblems.empty() && !m_allProblems.empty() )
        m_problemList->SetStatus( wxString::Format( T( "Avisos ignorados: %d. Se recuperan en el menú de arriba." ),
                                                    static_cast<int>( m_allProblems.size() ) ) );
    else
        m_problemList->SetStatus( m_reviewNote );
}


void AI_CHAT_PANEL::showProblems()
{
    m_visibleProblems.clear();

    for( const PROBLEM& p : m_allProblems )
    {
        if( !m_ignored.count( p.id ) )
            m_visibleProblems.push_back( p );
    }

    m_problemList->SetProblems( m_visibleProblems );

    if( m_canvas )
    {
        m_canvas->SetProblems( m_visibleProblems );
        m_canvas->Select( m_problemList->GetSelection(), false );
    }
}


void AI_CHAT_PANEL::onBoardTimer( wxTimerEvent& )
{
    if( m_mirroring && !m_remote )      // cerraron el editor que contestaba
    {
        m_stopped = true;
        onTurn( { { "type", "done" } } );
    }

    updateOptions();        // pudo cambiarse en otra ventana

    if( !m_busy )
        loadChat();

    syncChat();

    if( m_checking )
        return;

    // Al abrir, guardar o cambiar de placa se revisa sola.
    wxString path = boardPath();

    if( path.IsEmpty() )
        return;

    long long stamp = reviewStamp( path );

    if( path != m_watchedBoard || stamp != m_boardStamp
            || ( m_boardFailed && m_retriesLeft > 0 ) )
    {
        RefreshProblems();
    }
}


void AI_CHAT_PANEL::onProblemsMenu( const wxPoint& )
{
    CHOICE again{ T( "Revisar la placa otra vez" ), {}, ICON::RESET };
    CHOICE restore{ wxString::Format( T( "Volver a mostrar los ignorados (%d)" ), static_cast<int>( m_ignored.size() ) ) };
    CHOICE sound{ T( "Sonido cuando la IA termina" ) };
    CHOICE along{ T( "La vista sigue a la IA" ) };
    restore.enabled = !m_ignored.empty();
    sound.checked = m_sound;
    sound.line = true;
    along.checked = m_followAi;
    std::vector<CHOICE> choices = { again, restore, sound, along };

    for( CLICK_KEY key : { CLICK_KEY::ALT, CLICK_KEY::CTRL, CLICK_KEY::SHIFT } )
    {
        CHOICE one{ wxString::Format( T( "%s + clic abre la recomendación" ), wxString::FromUTF8( ClickKeyName( key ) ) ) };
        one.checked = key == m_clickKey;
        one.line = key == CLICK_KEY::ALT;
        choices.push_back( one );
    }

    switch( const int choice = PickChoice( m_problemList, choices ) )
    {
    case -1:
        break;

    case 0:
        RefreshProblems();
        break;

    case 1:
        m_ignored.clear();
        showProblems();
        showReviewNote();
        break;

    case 2:
        m_sound = !m_sound;
        saveSettings();

        if( m_sound )
            Chime( false );

        break;

    case 3:
        follow( !m_followAi, true );
        break;

    default:
        m_clickKey = static_cast<CLICK_KEY>( choice - 4 );

        if( m_canvas )
            m_canvas->SetClickKey( m_clickKey );

        saveSettings();
    }
}


void AI_CHAT_PANEL::Ask( const wxString& aText )
{
    if( aText.IsEmpty() )
        return;

    if( OnNeedVisible )
        OnNeedVisible();

    if( m_busy && !m_answering )
    {
        m_asked = aText;        // se está preparando otro mensaje: sale detrás
        return;
    }

    // Lo que la persona estuviera escribiendo no se pierde.
    const wxString draft = m_input->GetValue();
    m_input->SetValue( aText );
    Send();

    if( !draft.IsEmpty() && m_input->GetValue().IsEmpty() )
        m_input->SetValue( draft );
}


void AI_CHAT_PANEL::Prefill( const wxString& aText )
{
    if( OnNeedVisible )
        OnNeedVisible();

    m_input->SetValue( aText );
    m_input->GetTextCtrl()->SetFocus();
}

} // namespace AI_DOCK
