/*
 * KiCad AI - paneles nativos de IA para KiCad
 * Copyright (C) 2026 Niko Vanetti y colaboradores
 * SPDX-License-Identifier: GPL-3.0-or-later
 */

#include "ai_projects_panel.h"

#include "ai_dock.h"
#include "ai_dock_widgets.h"

#include <dialogs/dialog_text_entry.h>
#include <file_history.h>
#include <kicad_manager_frame.h>
#include <kiplatform/environment.h>
#include <paths.h>

#include <wx/aui/framemanager.h>
#include <wx/datetime.h>
#include <wx/dcbuffer.h>
#include <wx/dirdlg.h>
#include <wx/filename.h>
#include <wx/graphics.h>
#include <wx/menu.h>
#include <wx/msgdlg.h>
#include <wx/sizer.h>
#include <wx/stattext.h>
#include <wx/textctrl.h>
#include <wx/utils.h>
#include <wx/weakref.h>

#include <algorithm>

namespace AI_DOCK
{

namespace
{

using nlohmann::json;
using KIND = PROJECT_ROW::KIND;

constexpr int REST_MS = 25000;      ///< sin pedidos, el motor de la lista se cierra
constexpr int STALE_MS = 120000;    ///< al volver a la ventana, se mira otra vez el disco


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


bool Same( const std::string& aOne, const std::string& aOther )
{
    return !aOne.empty() && !aOther.empty() && wxFileName( W( aOne ) ).SameAs( wxFileName( W( aOther ) ) );
}


/// Sin mayúsculas ni tildes, para buscar.
wxString Bare( const std::string& aText )
{
    static const wxString from = T( "áéíóúüñ" );
    static const wxString to = wxS( "aeiouun" );
    wxString              out = W( aText ).Lower();

    for( size_t i = 0; i < from.length(); ++i )
        out.Replace( from.Mid( i, 1 ), to.Mid( i, 1 ) );

    return out;
}


wxString When( double aSeconds )
{
    static const char* months[] = { "ene", "feb", "mar", "abr", "may", "jun",
                                    "jul", "ago", "sep", "oct", "nov", "dic" };

    const wxDateTime at( static_cast<time_t>( aSeconds ) );
    const wxDateTime today = wxDateTime::Today();

    if( !at.IsValid() || aSeconds <= 0 )
        return wxEmptyString;

    if( at >= today )
        return T( "hoy " ) + at.Format( wxS( "%H:%M" ) );

    if( at >= today - wxDateSpan::Day() )
        return T( "ayer" );

    wxString out = wxString::Format( wxS( "%d %s" ), at.GetDay(), T( months[at.GetMonth()] ) );

    if( at.GetYear() != today.GetYear() )
        out << wxS( " " ) << at.GetYear();

    return out;
}


/// Las últimas carpetas de un archivo: las largas salen cortadas por el final, que es lo que importa.
wxString ShortFolder( const wxString& aFile )
{
    wxFileName folder = wxFileName::DirName( wxPathOnly( aFile ) );

    if( folder.GetDirCount() <= 3 )
        return folder.GetPath();

    while( folder.GetDirCount() > 3 )
        folder.RemoveDir( 0 );

    return T( "…" ) + wxFILE_SEP_PATH + wxJoin( folder.GetDirs(), wxFILE_SEP_PATH, 0 );
}


/// Un menú emergente cuyas opciones ya llevan lo que hacen.
class ACTIONS_MENU
{
public:
    void Add( const wxString& aLabel, std::function<void()> aDo, bool aEnabled = true, int aCheck = -1 )
    {
        m_items.push_back( { aLabel, std::move( aDo ), aEnabled, aCheck, false } );
    }

    void Line() { m_items.push_back( {} ); }

    /// Lo que se añada hasta EndSub() va dentro.
    void Sub( const wxString& aLabel ) { m_items.push_back( { aLabel, nullptr, true, -1, true } ); }
    void EndSub() { m_items.push_back( { wxEmptyString, nullptr, false, -1, true } ); }

    void Show( wxWindow* aOwner, const wxPoint& aPos = wxDefaultPosition )
    {
        const MENU_IDS ids( std::max<int>( 1, static_cast<int>( m_items.size() ) ) );
        wxMenu         menu;
        wxMenu*        into = &menu;

        for( size_t i = 0; i < m_items.size(); ++i )
        {
            const ITEM& item = m_items[i];

            if( item.sub && item.enabled )
            {
                wxMenu* child = new wxMenu;
                menu.AppendSubMenu( child, item.label );
                into = child;
            }
            else if( item.sub )
            {
                into = &menu;
            }
            else if( item.label.IsEmpty() )
            {
                into->AppendSeparator();
            }
            else
            {
                // Un nombre con «&» no es una tecla rápida.
                wxString label = item.label;
                label.Replace( wxS( "&" ), wxS( "&&" ) );
                wxMenuItem* added = into->Append( ids[static_cast<int>( i )], label, wxEmptyString,
                                                  item.check < 0 ? wxITEM_NORMAL : wxITEM_CHECK );

                if( item.check >= 0 )
                    added->Check( item.check > 0 );

                added->Enable( item.enabled );
            }
        }

        const int picked = aOwner->GetPopupMenuSelectionFromUser( menu, aPos );

        if( ids.Contains( picked ) && m_items[ids.Index( picked )].run )
            m_items[ids.Index( picked )].run();
    }

private:
    struct ITEM
    {
        wxString              label;
        std::function<void()> run;
        bool                  enabled = true;
        int                   check = -1;
        bool                  sub = false;
    };

    std::vector<ITEM> m_items;
};

} // namespace


/// Las filas, dibujadas a mano.
class PROJECT_LIST : public wxScrolledCanvas
{
public:
    explicit PROJECT_LIST( wxWindow* aParent ) :
            wxScrolledCanvas( aParent, wxID_ANY, wxDefaultPosition, wxDefaultSize,
                              wxBORDER_NONE | wxFULL_REPAINT_ON_RESIZE | wxWANTS_CHARS )
    {
        SetBackgroundStyle( wxBG_STYLE_PAINT );
        SetBackgroundColour( THEME::Get().Bg0() );
        SetMinSize( FromDIP( wxSize( 100, 60 ) ) );
        m_scroll.Attach( this );

        Bind( wxEVT_PAINT, &PROJECT_LIST::onPaint, this );
        Bind( wxEVT_KEY_DOWN, &PROJECT_LIST::onKey, this );
        Bind( wxEVT_SET_FOCUS, [this]( wxFocusEvent& e ) { e.Skip(); Refresh(); } );
        Bind( wxEVT_KILL_FOCUS, [this]( wxFocusEvent& e ) { e.Skip(); Refresh(); } );
        Bind( wxEVT_MOUSE_CAPTURE_LOST, [this]( wxMouseCaptureLostEvent& ) { endDrag(); } );

        for( const auto& type : { wxEVT_MOTION, wxEVT_LEFT_DOWN, wxEVT_LEFT_UP, wxEVT_LEFT_DCLICK,
                                  wxEVT_RIGHT_DOWN, wxEVT_RIGHT_UP, wxEVT_LEAVE_WINDOW } )
        {
            Bind( type, &PROJECT_LIST::onMouse, this );
        }
    }

    void SetRows( std::vector<PROJECT_ROW> aRows )
    {
        m_rows = std::move( aRows );
        m_hover = -1;
        m_target = -1;
        std::set<std::string> alive;

        for( const PROJECT_ROW& row : m_rows )
        {
            if( m_selected.count( row.Key() ) )
                alive.insert( row.Key() );
        }

        const bool changed = alive.size() != m_selected.size();
        m_selected = std::move( alive );
        m_anchor = std::min( m_anchor, static_cast<int>( m_rows.size() ) - 1 );

        int total = FromDIP( 10 );

        for( const PROJECT_ROW& row : m_rows )
            total += height( row );

        SetVirtualSize( -1, total );
        SetScrollRate( 0, FromDIP( 10 ) );
        Refresh();

        if( changed )
            selectionChanged();
    }

    /// Los proyectos elegidos, en el orden de la lista.
    std::vector<std::string> Selected() const
    {
        std::vector<std::string> out;

        for( const PROJECT_ROW& row : m_rows )
        {
            if( row.kind == KIND::PROJECT && m_selected.count( row.Key() ) )
                out.push_back( row.path );
        }

        return out;
    }

    const PROJECT_ROW* SelectedBlock() const
    {
        for( const PROJECT_ROW& row : m_rows )
        {
            if( row.kind == KIND::BLOCK && m_selected.count( row.Key() ) )
                return &row;
        }

        return nullptr;
    }

    void SelectAll()
    {
        m_selected.clear();

        for( const PROJECT_ROW& row : m_rows )
        {
            if( row.kind == KIND::PROJECT )
                m_selected.insert( row.Key() );
        }

        selectionChanged();
    }

    void ClearSelection()
    {
        m_selected.clear();
        selectionChanged();
    }

    std::function<void()>                                OnSelection;
    std::function<void( const PROJECT_ROW& )>            OnActivate;
    std::function<void( const PROJECT_ROW& )>            OnToggle;
    std::function<void( const PROJECT_ROW* )>            OnMenu;
    std::function<void( const std::string& )>            OnDrop;       ///< a qué grupo van los elegidos
    std::function<void()>                                OnDelete;
    std::function<void()>                                OnRename;

private:
    int height( const PROJECT_ROW& aRow ) const
    {
        switch( aRow.kind )
        {
        case KIND::GROUP:   return FromDIP( 28 );
        case KIND::PROJECT: return FromDIP( 42 );
        case KIND::BLOCK:   return FromDIP( aRow.detail.empty() ? 26 : 38 );
        default:            return FromDIP( 30 );
        }
    }

    int rowAt( int aY ) const
    {
        int y = FromDIP( 2 );

        for( size_t i = 0; i < m_rows.size(); ++i )
        {
            const int h = height( m_rows[i] );

            if( aY >= y && aY < y + h )
                return static_cast<int>( i );

            y += h;
        }

        return -1;
    }

    void reveal( int aRow )
    {
        int top = FromDIP( 2 );

        for( int i = 0; i < aRow; ++i )
            top += height( m_rows[i] );

        const int bottom = top + height( m_rows[aRow] );
        const int first = CalcUnscrolledPosition( wxPoint( 0, 0 ) ).y;
        const int view = GetClientSize().y;
        int       unit = 0;
        GetScrollPixelsPerUnit( nullptr, &unit );

        if( unit > 0 && top < first )
            Scroll( 0, top / unit );
        else if( unit > 0 && bottom > first + view )
            Scroll( 0, ( bottom - view + unit - 1 ) / unit );
    }

    void selectionChanged()
    {
        Refresh();

        if( OnSelection )
            OnSelection();
    }

    void select( int aRow, bool aToggle, bool aRange )
    {
        const PROJECT_ROW& row = m_rows[aRow];

        if( row.kind == KIND::PROJECT && aRange && m_anchor >= 0 )
        {
            m_selected.clear();

            for( int i = std::min( aRow, m_anchor ); i <= std::max( aRow, m_anchor ); ++i )
            {
                if( m_rows[i].kind == KIND::PROJECT )
                    m_selected.insert( m_rows[i].Key() );
            }
        }
        else if( row.kind == KIND::PROJECT && aToggle && !SelectedBlock() )
        {
            if( !m_selected.erase( row.Key() ) )
                m_selected.insert( row.Key() );

            m_anchor = aRow;
        }
        else
        {
            m_selected = { row.Key() };
            m_anchor = aRow;
        }

        selectionChanged();
    }

    /// Las filas se rehacen por el camino: lo que se avisa va con una copia y al acabar el evento.
    void later( const std::function<void( const PROJECT_ROW& )>& aCall, int aRow )
    {
        const PROJECT_ROW row = m_rows[aRow];

        if( aCall )
            CallAfter( [aCall, row]() { aCall( row ); } );
    }

    void endDrag()
    {
        m_pressed = -1;
        m_dragging = false;
        m_target = -1;

        if( HasCapture() )
            ReleaseMouse();

        SetCursor( wxNullCursor );
        Refresh();
    }

    void onMouse( wxMouseEvent& aEvent )
    {
        aEvent.Skip();

        if( !m_dragging && m_scroll.OnMouse( aEvent ) )
            return;

        const wxPoint pos = CalcUnscrolledPosition( aEvent.GetPosition() );
        const int     at = aEvent.Leaving() ? -1 : rowAt( pos.y );
        const bool    live = at >= 0 && m_rows[at].kind != KIND::NOTE;

        if( m_dragging )
        {
            const int target = at >= 0 && m_rows[at].kind != KIND::NOTE ? at : -1;

            if( target != m_target )
            {
                m_target = target;
                Refresh();
            }

            if( aEvent.LeftUp() )
            {
                const std::string group = target >= 0 ? m_rows[target].group : std::string();
                endDrag();

                if( target >= 0 && OnDrop )
                    CallAfter( [this, group]() { OnDrop( group ); } );
            }

            return;
        }

        if( at != m_hover )
        {
            m_hover = at;
            UnsetToolTip();

            if( live && !m_rows[at].path.empty() )
                SetToolTip( W( m_rows[at].kind == KIND::BLOCK ? m_rows[at].text : m_rows[at].path ) );

            Refresh();
        }

        if( aEvent.Dragging() && aEvent.LeftIsDown() && m_pressed >= 0
                && m_pressed < static_cast<int>( m_rows.size() )
                && m_rows[m_pressed].kind == KIND::PROJECT
                && std::abs( aEvent.GetY() - m_pressedAt.y ) > FromDIP( 8 ) )
        {
            if( !m_selected.count( m_rows[m_pressed].Key() ) )
                select( m_pressed, false, false );

            m_dragging = true;
            CaptureMouse();
            SetCursor( wxCursor( wxCURSOR_HAND ) );
            return;
        }

        if( aEvent.LeftDown() || aEvent.LeftDClick() || aEvent.RightDown() )
            SetFocus();

        if( !live )
        {
            if( aEvent.LeftDown() )
                ClearSelection();

            if( aEvent.RightUp() && OnMenu )
                CallAfter( [this]() { OnMenu( nullptr ); } );

            return;
        }

        const PROJECT_ROW& row = m_rows[at];
        const bool         arrow = row.kind == KIND::PROJECT && pos.x < FromDIP( 28 );

        if( aEvent.LeftDown() )
        {
            if( row.kind == KIND::GROUP || arrow )
            {
                later( OnToggle, at );
                return;
            }

            m_pressed = at;
            m_pressedAt = aEvent.GetPosition();

            // Al arrastrar varios, el clic no deshace la selección hasta soltar.
            if( aEvent.ControlDown() || aEvent.ShiftDown() || !m_selected.count( row.Key() ) )
            {
                select( at, aEvent.ControlDown(), aEvent.ShiftDown() );
                m_pressedNew = true;
            }
            else
            {
                m_pressedNew = false;
            }
        }
        else if( aEvent.LeftUp() )
        {
            if( m_pressed == at && !m_pressedNew )
                select( at, false, false );

            m_pressed = -1;
        }
        else if( aEvent.LeftDClick() && row.kind != KIND::GROUP && !arrow )
        {
            m_pressed = -1;
            later( OnActivate, at );
        }
        else if( aEvent.RightDown() && row.kind != KIND::GROUP && !m_selected.count( row.Key() ) )
        {
            select( at, false, false );
        }
        else if( aEvent.RightUp() )
        {
            later( [this]( const PROJECT_ROW& aRow )
                   {
                       if( OnMenu )
                           OnMenu( &aRow );
                   },
                   at );
        }
    }

    void onKey( wxKeyEvent& aEvent )
    {
        const int key = aEvent.GetKeyCode();
        const int count = static_cast<int>( m_rows.size() );

        if( key == 'A' && aEvent.ControlDown() )
        {
            SelectAll();
        }
        else if( key == WXK_DELETE && OnDelete )
        {
            CallAfter( [this]() { OnDelete(); } );
        }
        else if( key == WXK_F2 && OnRename )
        {
            CallAfter( [this]() { OnRename(); } );
        }
        else if( key == WXK_ESCAPE )
        {
            ClearSelection();
        }
        else if( key == WXK_UP || key == WXK_DOWN )
        {
            const int step = key == WXK_UP ? -1 : 1;
            int       at = m_anchor < 0 ? ( step > 0 ? -1 : count ) : m_anchor;

            do
                at += step;
            while( at >= 0 && at < count
                   && m_rows[at].kind != KIND::PROJECT && m_rows[at].kind != KIND::BLOCK );

            if( at >= 0 && at < count )
            {
                select( at, false, false );
                reveal( at );
            }
        }
        else if( ( key == WXK_LEFT || key == WXK_RIGHT ) && m_anchor >= 0
                 && m_rows[m_anchor].kind == KIND::PROJECT
                 && m_rows[m_anchor].open == ( key == WXK_LEFT ) )
        {
            later( OnToggle, m_anchor );
        }
        else if( ( key == WXK_RETURN || key == WXK_NUMPAD_ENTER ) && m_anchor >= 0
                 && m_selected.count( m_rows[m_anchor].Key() ) )
        {
            later( OnActivate, m_anchor );
        }
        else
        {
            aEvent.Skip();
        }
    }

    void onPaint( wxPaintEvent& )
    {
        wxAutoBufferedPaintDC dc( this );
        const THEME&          theme = THEME::Get();
        dc.SetBackground( wxBrush( theme.Bg0() ) );
        dc.Clear();

        std::unique_ptr<wxGraphicsContext> gc( wxGraphicsContext::Create( dc ) );

        if( !gc )
            return;

        const wxSize size = GetClientSize();
        const int    side = FromDIP( 4 );
        int          y = FromDIP( 2 ) - CalcUnscrolledPosition( wxPoint( 0, 0 ) ).y;

        auto text = [&]( const std::string& aText, const wxFont& aFont, const wxColour& aColour,
                         int aX, int aRoom, double aMiddle, bool aRight = false )
        {
            dc.SetFont( aFont );
            const wxString shown = wxControl::Ellipsize( W( aText ), dc, wxELLIPSIZE_END,
                                                         std::max( aRoom, 1 ) );
            const wxSize   extent = dc.GetTextExtent( shown );
            gc->SetFont( aFont, aColour );
            gc->DrawText( shown, aRight ? aX + aRoom - extent.x : aX, aMiddle - extent.y / 2.0 );
            return extent.x;
        };

        auto chevron = [&]( double aX, double aMiddle, bool aOpen )
        {
            const double s = FromDIP( 11 );
            gc->PushState();
            gc->Translate( aX + s / 2, aMiddle );

            if( !aOpen )
                gc->Rotate( -M_PI / 2 );

            DrawIcon( gc.get(), ICON::CHEVRON_DOWN, wxRect2DDouble( -s / 2, -s / 2, s, s ),
                      theme.Dim() );
            gc->PopState();
        };

        const std::string dropGroup = m_target >= 0 ? m_rows[m_target].group : std::string();

        for( size_t i = 0; i < m_rows.size(); ++i )
        {
            const PROJECT_ROW& row = m_rows[i];
            const int          h = height( row );
            const int          top = y;
            const double       middle = top + h / 2.0;
            y += h;

            if( top + h < 0 || top > size.y )
                continue;

            const int  right = size.x - FromDIP( 12 );
            const bool selected = m_selected.count( row.Key() ) > 0;
            const bool dropHere = m_target >= 0 && row.kind == KIND::GROUP && row.group == dropGroup;

            if( selected || dropHere || ( static_cast<int>( i ) == m_hover && row.kind != KIND::NOTE ) )
            {
                FillRoundRect( gc.get(), wxRect2DDouble( side, top + 1, size.x - 2 * side, h - 2 ),
                               FromDIP( 5 ), selected || dropHere ? theme.Bg3() : theme.Bg2() );
            }

            if( row.kind == KIND::GROUP )
            {
                chevron( FromDIP( 9 ), middle, row.open );
                const int used = text( row.detail, theme.SmallFont(), theme.Dim(), right - FromDIP( 40 ),
                                       FromDIP( 40 ), middle, true );
                text( row.text, theme.SmallFont(), theme.Muted(), FromDIP( 26 ),
                      right - used - FromDIP( 34 ), middle );
            }
            else if( row.kind == KIND::PROJECT )
            {
                chevron( FromDIP( 11 ), middle, row.open );
                const int left = FromDIP( 29 );

                if( row.current )
                {
                    FillRoundRect( gc.get(), wxRect2DDouble( side, top + FromDIP( 9 ), FromDIP( 3 ),
                                                             h - FromDIP( 18 ) ),
                                   FromDIP( 1 ), theme.Accent() );
                }

                text( row.text, row.current ? theme.BoldFont() : theme.Font(), theme.Text(), left,
                      right - left, top + FromDIP( 14 ) );
                text( row.detail, theme.SmallFont(), theme.Dim(), left, right - left,
                      top + FromDIP( 29 ) );
            }
            else if( row.kind == KIND::BLOCK )
            {
                const int left = FromDIP( 42 );
                const bool two = !row.detail.empty();
                gc->SetPen( *wxTRANSPARENT_PEN );
                gc->SetBrush( wxBrush( theme.Accent() ) );
                gc->DrawRectangle( FromDIP( 31 ), top + FromDIP( 10 ), FromDIP( 5 ), FromDIP( 5 ) );
                text( row.text, theme.Font(), theme.Text(), left, right - left,
                      two ? top + FromDIP( 13 ) : middle );

                if( two )
                {
                    text( row.detail, theme.SmallFont(), theme.Dim(), left, right - left,
                          top + FromDIP( 27 ) );
                }
            }
            else
            {
                text( row.text, theme.SmallFont(), theme.Dim(), FromDIP( row.path.empty() ? 12 : 31 ),
                      right - FromDIP( row.path.empty() ? 12 : 31 ), middle );
            }
        }

        m_scroll.Paint( gc.get() );
    }

    std::vector<PROJECT_ROW> m_rows;
    std::set<std::string>    m_selected;
    int                      m_hover = -1;
    int                      m_anchor = -1;     ///< desde dónde se amplía con Mayús
    int                      m_pressed = -1;
    bool                     m_pressedNew = false;
    wxPoint                  m_pressedAt;
    bool                     m_dragging = false;
    int                      m_target = -1;     ///< la fila donde caería lo arrastrado
    SLIM_SCROLL              m_scroll;
};


PROJECTS_PANEL::PROJECTS_PANEL( KICAD_MANAGER_FRAME* aFrame ) :
        wxPanel( aFrame, wxID_ANY, wxDefaultPosition, wxDefaultSize, wxBORDER_NONE | wxTAB_TRAVERSAL ),
        m_frame( aFrame ),
        m_engine( std::make_unique<AI_ENGINE>() ),
        m_hands( MakeDrawer( MANAGER_NAME, aFrame ) )
{
    SetBackgroundColour( THEME::Get().Bg0() );

    wxBoxSizer* top = new wxBoxSizer( wxVERTICAL );
    wxBoxSizer* head = new wxBoxSizer( wxHORIZONTAL );

    m_search = new TEXT_BOX( this, T( "Buscar…" ), false );
    m_search->SetToolTip( T( "Busca en los nombres, los bloques y las piezas de todos tus proyectos" ) );
    head->Add( m_search, 1, wxALIGN_CENTER_VERTICAL );

    FLAT_BUTTON* fresh = new FLAT_BUTTON( this, wxID_ANY, T( "Nuevo" ), FLAT_BUTTON::KIND::PRIMARY );
    fresh->SetToolTip( T( "Crear un proyecto desde cero" ) );
    head->Add( fresh, 0, wxALIGN_CENTER_VERTICAL | wxLEFT, FromDIP( 6 ) );

    FLAT_BUTTON* more = new FLAT_BUTTON( this, wxID_ANY, T( "···" ), FLAT_BUTTON::KIND::GHOST );
    more->SetToolTip( T( "Grupos, carpetas y archivos" ) );
    head->Add( more, 0, wxALIGN_CENTER_VERTICAL | wxLEFT, FromDIP( 2 ) );
    top->Add( head, 0, wxEXPAND | wxALL, FromDIP( 6 ) );

    m_list = new PROJECT_LIST( this );
    top->Add( m_list, 1, wxEXPAND );

    // Lo que se puede hacer con lo elegido.
    m_bar = new wxPanel( this );
    m_bar->SetBackgroundColour( THEME::Get().Bg1() );
    m_barText = MakeLabel( m_bar, wxEmptyString, THEME::Get().Muted(), THEME::Get().SmallFont() );
    m_barOpen = new FLAT_BUTTON( m_bar, wxID_ANY, T( "Abrir" ), FLAT_BUTTON::KIND::SECONDARY );
    m_barMove = new FLAT_BUTTON( m_bar, wxID_ANY, T( "Mover a…" ), FLAT_BUTTON::KIND::GHOST );
    m_barDelete = new FLAT_BUTTON( m_bar, wxID_ANY, T( "Borrar" ), FLAT_BUTTON::KIND::GHOST );

    wxBoxSizer* bar = new wxBoxSizer( wxVERTICAL );
    wxBoxSizer* buttons = new wxBoxSizer( wxHORIZONTAL );
    buttons->Add( m_barOpen, 0, wxRIGHT, FromDIP( 4 ) );
    buttons->Add( m_barMove, 0, wxRIGHT, FromDIP( 4 ) );
    buttons->Add( m_barDelete );
    bar->Add( m_barText, 0, wxEXPAND | wxLEFT | wxRIGHT | wxTOP, FromDIP( 8 ) );
    bar->Add( buttons, 0, wxALL, FromDIP( 6 ) );
    m_bar->SetSizer( bar );
    m_bar->Hide();
    top->Add( m_bar, 0, wxEXPAND );
    SetSizer( top );

    fresh->Bind( wxEVT_BUTTON, [this]( wxCommandEvent& ) { create(); } );
    more->Bind( wxEVT_BUTTON, [this]( wxCommandEvent& ) { moreMenu(); } );
    m_barMove->Bind( wxEVT_BUTTON, [this]( wxCommandEvent& ) { moveMenu(); } );
    m_barDelete->Bind( wxEVT_BUTTON, [this]( wxCommandEvent& ) { remove( m_list->Selected() ); } );
    m_barOpen->Bind( wxEVT_BUTTON,
                     [this]( wxCommandEvent& )
                     {
                         if( const PROJECT_ROW* block = m_list->SelectedBlock() )
                             activate( PROJECT_ROW( *block ) );
                         else if( auto paths = m_list->Selected(); paths.size() == 1 )
                             openPath( paths[0] );
                     } );

    m_list->OnSelection = [this]() { updateBar(); };
    m_list->OnActivate = [this]( const PROJECT_ROW& aRow ) { activate( aRow ); };
    m_list->OnToggle = [this]( const PROJECT_ROW& aRow ) { toggle( aRow ); };
    m_list->OnMenu = [this]( const PROJECT_ROW* aRow ) { contextMenu( aRow ); };
    m_list->OnDrop = [this]( const std::string& aGroup ) { moveTo( m_list->Selected(), aGroup ); };
    m_list->OnDelete = [this]() { remove( m_list->Selected() ); };
    m_list->OnRename = [this]()
    {
        if( auto paths = m_list->Selected(); paths.size() == 1 )
            rename( paths[0] );
    };

    m_typing.SetOwner( this, wxWindow::NewControlId() );
    m_rest.SetOwner( this, wxWindow::NewControlId() );
    m_search->GetTextCtrl()->Bind( wxEVT_TEXT,
                                   [this]( wxCommandEvent& e )
                                   {
                                       e.Skip();
                                       m_found = json();
                                       ++m_searchTurn;
                                       rebuild();
                                       m_typing.StartOnce( 400 );
                                   } );
    Bind( wxEVT_TIMER, [this]( wxTimerEvent& ) { search(); }, m_typing.GetId() );
    Bind( wxEVT_TIMER,
          [this]( wxTimerEvent& )
          {
              if( m_waiting == 0 )
                  m_engine->Stop();
          },
          m_rest.GetId() );
    Bind( wxEVT_IDLE, &PROJECTS_PANEL::onIdle, this );

    // La ventana puede mandar eventos cuando el panel ya no está.
    const wxWeakRef<PROJECTS_PANEL> alive( this );

    m_frame->Bind( wxEVT_ACTIVATE,
                   [this, alive]( wxActivateEvent& e )
                   {
                       e.Skip();

                       if( alive && e.GetActive() && m_loaded && m_waiting == 0
                               && wxGetUTCTimeMillis() - m_listedAt > STALE_MS )
                       {
                           refresh();
                       }
                   } );
    m_frame->Bind( wxEVT_AUI_PANE_CLOSE,
                   []( wxAuiManagerEvent& e )
                   {
                       e.Skip();

                       if( e.GetPane() && e.GetPane()->name == PROJECT_FILES_PANE )
                           RememberOpen( PROJECT_FILES_KEY, false );
                   } );

    say( T( "Buscando tus proyectos…" ) );
    CallAfter( [this]() { refresh(); } );
}


void PROJECTS_PANEL::FocusList()
{
    m_list->SetFocus();
}


void PROJECTS_PANEL::onIdle( wxIdleEvent& aEvent )
{
    aEvent.Skip();

    // El proyecto pudo abrirlo un menú o la IA.
    if( std::string now = openProject(); now != m_lastOpen )
    {
        m_lastOpen = now;
        rebuild();
        updateBar();

        if( m_loaded && !now.empty() && !find( now ) )
            refresh();
    }
}


std::string PROJECTS_PANEL::openProject() const
{
    return m_frame->IsProjectActive() ? U( m_frame->GetProjectFileName() ) : std::string();
}


const PROJECTS_PANEL::PROJECT* PROJECTS_PANEL::find( const std::string& aPath ) const
{
    for( const PROJECT& project : m_projects )
    {
        if( Same( project.path, aPath ) )
            return &project;
    }

    return nullptr;
}


// ----------------------------------------------------------------------- el motor

void PROJECTS_PANEL::ask( json aRequest, DONE aDone )
{
    json recent = json::array();

    if( std::string open = openProject(); !open.empty() )
        recent.push_back( open );

    for( size_t i = 0; i < m_frame->GetFileHistory().GetCount(); ++i )
    {
        if( wxString path = m_frame->GetFileHistory().GetHistoryFile( i ); wxFileName::FileExists( path ) )
            recent.push_back( U( path ) );
    }

    aRequest["cmd"] = "projects";
    aRequest["root"] = U( PATHS::GetDefaultUserProjectsPath() );
    aRequest["recent"] = recent;
    ++m_waiting;
    m_rest.Stop();

    m_engine->Request( std::move( aRequest ),
                       [this, aDone]( const json& aEvent )
                       {
                           m_waiting = std::max( 0, m_waiting - 1 );
                           m_rest.StartOnce( REST_MS );

                           if( Text( aEvent, "type" ) == "error" )
                               say( W( Text( aEvent, "text" ) ) );
                           else if( aDone )
                               aDone( aEvent );
                       } );
}


void PROJECTS_PANEL::refresh()
{
    ask( { { "action", "list" } }, [this]( const json& aEvent ) { take( aEvent ); } );
}


void PROJECTS_PANEL::take( const json& aEvent )
{
    auto list = aEvent.find( "projects" );

    if( list == aEvent.end() || !list->is_array() )
        return;

    m_projects.clear();
    m_groups.clear();
    m_blocks.clear();

    for( const json& p : *list )
    {
        PROJECT project{ Text( p, "path" ), Text( p, "name" ), Text( p, "folder" ), Text( p, "group" ) };
        project.changed = p.value( "changed", 0.0 );
        m_projects.push_back( project );
    }

    if( auto groups = aEvent.find( "groups" ); groups != aEvent.end() && groups->is_array() )
    {
        for( const json& g : *groups )
            m_groups.push_back( g.get<std::string>() );
    }

    m_loaded = true;
    m_listedAt = wxGetUTCTimeMillis();
    m_note.clear();
    rebuild();

    for( const std::string& path : std::set<std::string>( m_unfolded ) )
    {
        m_unfolded.erase( path );

        if( find( path ) )
        {
            PROJECT_ROW row;
            row.kind = KIND::PROJECT;
            row.path = path;
            toggle( row );
        }
    }
}


void PROJECTS_PANEL::search()
{
    const wxString typed = m_search->GetValue().Strip( wxString::both );

    if( typed.length() < 2 || !m_loaded )
        return;

    const int turn = ++m_searchTurn;

    ask( { { "action", "search" }, { "name", U( typed ) } },
         [this, turn]( const json& aEvent )
         {
             if( turn != m_searchTurn )
                 return;

             m_found = aEvent.value( "blocks", json::array() );
             rebuild();
         } );
}


bool PROJECTS_PANEL::hands( const json& aOrder )
{
    if( !m_hands )
        return false;

    const json result = m_hands( aOrder );

    if( result.value( "ok", false ) )
        return true;

    say( W( Text( result, "error" ) ) );
    return false;
}


// ----------------------------------------------------------------------- lo que se ve

void PROJECTS_PANEL::say( const wxString& aText )
{
    m_note = aText;
    rebuild();
}


void PROJECTS_PANEL::rebuild()
{
    std::vector<PROJECT_ROW> rows;
    const std::string        open = openProject();
    const wxString           typed = Bare( U( m_search->GetValue().Strip( wxString::both ) ) );

    auto note = [&]( const wxString& aText, const std::string& aPath = {} )
    {
        PROJECT_ROW row;
        row.text = U( aText );
        row.path = aPath;
        rows.push_back( row );
    };

    auto addProject = [&]( const PROJECT& aProject )
    {
        PROJECT_ROW row;
        row.kind = KIND::PROJECT;
        row.text = aProject.name;
        row.path = aProject.path;
        row.group = aProject.group;
        row.current = Same( aProject.path, open );
        row.open = m_unfolded.count( aProject.path ) > 0;

        // Si la carpeta se llama igual que el proyecto, dice más la de encima.
        wxFileName folder = wxFileName::DirName( W( aProject.folder ) );

        if( folder.GetDirCount() > 1 && folder.GetDirs().Last().IsSameAs( W( aProject.name ), false ) )
            folder.RemoveLastDir();

        row.detail = U( ( row.current ? T( "abierto · " ) : wxString() ) + When( aProject.changed ) );

        // Los que están en la carpeta de siempre no necesitan decirlo.
        if( !folder.SameAs( wxFileName::DirName( PATHS::GetDefaultUserProjectsPath() ) ) )
            row.detail += " · " + U( folder.GetDirCount() ? folder.GetDirs().Last() : folder.GetVolume() );

        rows.push_back( row );

        if( !row.open )
            return;

        auto blocks = m_blocks.find( aProject.path );

        if( blocks == m_blocks.end() )
        {
            note( T( "Mirando sus bloques…" ), aProject.path );
            return;
        }

        if( blocks->second.empty() )
            note( T( "Su esquema está vacío." ), aProject.path );

        for( const json& b : blocks->second )
        {
            PROJECT_ROW block;
            block.kind = KIND::BLOCK;
            block.path = aProject.path;
            block.group = aProject.group;
            block.id = Text( b, "id" );
            block.text = Text( b, "title" );
            const int parts = b.value( "parts", 0 );
            block.detail = U( wxString::Format( parts == 1 ? T( "%d pieza" ) : T( "%d piezas" ), parts ) );
            const std::string sheet = Text( b, "sheet" );

            if( !sheet.empty() && sheet != block.text )
                block.detail += " · " + sheet;

            rows.push_back( block );
        }
    };

    if( !m_note.IsEmpty() )
        note( m_note );

    if( !typed.IsEmpty() )
    {
        for( const PROJECT& project : m_projects )
        {
            if( Bare( project.name + " " + project.group + " " + project.folder ).Contains( typed ) )
                addProject( project );
        }

        if( m_found.is_array() && !m_found.empty() )
        {
            PROJECT_ROW title;
            title.text = U( T( "BLOQUES" ) );
            rows.push_back( title );

            for( const json& b : m_found )
            {
                PROJECT_ROW block;
                block.kind = KIND::BLOCK;
                block.path = Text( b, "path" );
                block.id = Text( b, "block" );
                block.text = Text( b, "title" );
                block.detail = Text( b, "project" );
                rows.push_back( block );
            }
        }
        else if( rows.empty() )
        {
            note( m_found.is_array() || typed.length() < 2 ? T( "Nada se llama así." )
                                                           : T( "Buscando en los bloques…" ) );
        }
    }
    else
    {
        auto addGroup = [&]( const std::string& aName, const wxString& aTitle )
        {
            PROJECT_ROW row;
            row.kind = KIND::GROUP;
            row.text = U( aTitle );
            row.id = aName;
            row.group = aName;
            row.open = RememberedOpen( "gestor.grupo." + aName, true );
            row.detail = std::to_string( std::count_if( m_projects.begin(), m_projects.end(),
                                                        [&]( const PROJECT& p )
                                                        { return p.group == aName; } ) );
            rows.push_back( row );
            return row.open;
        };

        for( const std::string& group : m_groups )
        {
            if( !addGroup( group, W( group ) ) )
                continue;

            for( const PROJECT& project : m_projects )
            {
                if( project.group == group )
                    addProject( project );
            }
        }

        if( m_groups.empty() || addGroup( "", T( "Sin grupo" ) ) )
        {
            for( const PROJECT& project : m_projects )
            {
                if( project.group.empty() )
                    addProject( project );
            }
        }

        if( m_loaded && m_projects.empty() )
            note( T( "Todavía no hay proyectos." ) );
    }

    m_list->SetRows( std::move( rows ) );
}


void PROJECTS_PANEL::updateBar()
{
    const std::vector<std::string> paths = m_list->Selected();
    const PROJECT_ROW*             block = m_list->SelectedBlock();
    const bool                     show = block || !paths.empty();

    if( block )
    {
        m_barText->SetLabel( T( "Bloque para reutilizar" ) );
        m_barOpen->SetLabel( m_lastOpen.empty()
                                     ? T( "Usar en un proyecto nuevo" )
                                     : T( "Usar en " ) + wxFileName( W( m_lastOpen ) ).GetName() );
    }
    else if( show )
    {
        const PROJECT* one = paths.size() == 1 ? find( paths[0] ) : nullptr;
        m_barText->SetLabel( one ? W( one->name )
                                 : wxString::Format( T( "%zu proyectos elegidos" ), paths.size() ) );
        m_barOpen->SetLabel( T( "Abrir" ) );
    }

    m_barText->SetMinSize( wxSize( FromDIP( 40 ), -1 ) );
    m_barOpen->Show( block || paths.size() == 1 );
    m_barMove->Show( !block );
    m_barDelete->Show( !block );
    m_bar->Show( show );
    m_bar->Layout();
    Layout();
}


// ----------------------------------------------------------------------- lo que se hace

void PROJECTS_PANEL::activate( const PROJECT_ROW& aRow )
{
    if( aRow.kind == KIND::BLOCK )
        reuse( aRow, openProject().empty() );
    else if( aRow.kind == KIND::PROJECT )
        openPath( aRow.path );
}


void PROJECTS_PANEL::toggle( const PROJECT_ROW& aRow )
{
    if( aRow.kind == KIND::GROUP )
    {
        RememberOpen( "gestor.grupo." + aRow.id, !aRow.open );
        rebuild();
        return;
    }

    const std::string path = aRow.path;

    if( m_unfolded.erase( path ) )
    {
        rebuild();
        return;
    }

    m_unfolded.insert( path );
    rebuild();

    if( !m_blocks.count( path ) )
    {
        ask( { { "action", "blocks" }, { "path", path } },
             [this, path]( const json& aEvent )
             {
                 m_blocks[path] = aEvent.value( "blocks", json::array() );
                 rebuild();
             } );
    }
}


void PROJECTS_PANEL::openPath( const std::string& aPath )
{
    m_note.clear();

    if( hands( { { "op", "project_open" }, { "project", aPath } } ) )
        rebuild();
}


void PROJECTS_PANEL::create()
{
    WX_TEXT_ENTRY_DIALOG dlg( m_frame, T( "Nombre del proyecto:" ), T( "Proyecto nuevo" ) );

    if( dlg.ShowModal() != wxID_OK || dlg.GetValue().Strip( wxString::both ).IsEmpty() )
        return;

    m_note.clear();

    if( hands( { { "op", "project_create" }, { "name", U( dlg.GetValue() ) } } ) )
        refresh();
}


void PROJECTS_PANEL::rename( const std::string& aPath )
{
    const PROJECT* project = find( aPath );

    if( !project )
        return;

    WX_TEXT_ENTRY_DIALOG dlg( m_frame, T( "Nombre nuevo:" ), T( "Cambiar el nombre del proyecto" ),
                              W( project->name ) );

    if( dlg.ShowModal() != wxID_OK || U( dlg.GetValue() ) == project->name )
        return;

    const bool wasOpen = Same( aPath, openProject() );
    m_note.clear();

    // Con el proyecto abierto, KiCad volvería a escribir los archivos con el nombre viejo.
    if( wasOpen && !hands( { { "op", "project_close" } } ) )
        return;

    ask( { { "action", "rename" }, { "path", aPath }, { "name", U( dlg.GetValue() ) } },
         [this, wasOpen]( const json& aEvent )
         {
             take( aEvent );

             if( wasOpen )
                 openPath( Text( aEvent, "path" ) );
         } );
}


void PROJECTS_PANEL::duplicate( const std::string& aPath )
{
    const PROJECT* project = find( aPath );

    if( !project )
        return;

    WX_TEXT_ENTRY_DIALOG dlg( m_frame, T( "Nombre de la copia:" ), T( "Duplicar el proyecto" ),
                              W( project->name ) + T( " copia" ) );

    if( dlg.ShowModal() != wxID_OK )
        return;

    m_note.clear();
    ask( { { "action", "duplicate" }, { "path", aPath }, { "name", U( dlg.GetValue() ) } },
         [this]( const json& aEvent ) { take( aEvent ); } );
}


void PROJECTS_PANEL::remove( const std::vector<std::string>& aPaths )
{
    if( aPaths.empty() )
        return;

    ask( { { "action", "removal" }, { "paths", aPaths } },
         [this]( const json& aEvent )
         {
             const json plan = aEvent.value( "plan", json::array() );
             CallAfter( [this, plan]() { trash( plan ); } );
         } );
}


void PROJECTS_PANEL::trash( const json& aPlan )
{
    if( aPlan.empty() )
        return;

    wxString  detail;
    int       others = 0;
    size_t    shown = 0;

    for( const json& p : aPlan )
    {
        others += p.value( "other", 0 );

        if( ++shown > 10 )
            continue;

        const wxString path = ShortFolder( W( Text( p, "path" ) ) );
        detail << T( "• " ) << W( Text( p, "name" ) ) << T( "  —  " )
               << ( p.value( "whole", false ) ? T( "la carpeta " ) + path
                                              : T( "solo sus archivos de " ) + path )
               << wxS( "\n" );
    }

    if( aPlan.size() > 10 )
        detail << wxString::Format( T( "… y %zu más\n" ), aPlan.size() - 10 );

    if( others )
    {
        detail << wxString::Format( T( "\nOjo: en esas carpetas hay además %d archivos que no son de KiCad, "
                                       "y también se van.\n" ),
                                    others );
    }

    detail << T( "\nPuedes recuperarlos desde la papelera." );

    const wxString question =
            aPlan.size() == 1
                    ? wxString::Format( T( "¿Mandar «%s» a la papelera?" ), W( Text( aPlan[0], "name" ) ) )
                    : wxString::Format( T( "¿Mandar %zu proyectos a la papelera?" ), aPlan.size() );

    wxMessageDialog dlg( m_frame, question, T( "Borrar proyectos" ),
                         wxYES_NO | wxNO_DEFAULT | ( others ? wxICON_WARNING : wxICON_QUESTION ) );
    dlg.SetExtendedMessage( detail );
    dlg.SetYesNoLabels( T( "Mandar a la papelera" ), T( "Cancelar" ) );

    if( dlg.ShowModal() != wxID_YES )
        return;

    m_note.clear();
    std::vector<std::string> gone;
    wxString                 failed;

    for( const json& p : aPlan )
    {
        const std::string path = Text( p, "path" );
        const wxString    name = W( Text( p, "name" ) );
        wxString          error;

        if( Same( path, openProject() ) )
        {
            if( !hands( { { "op", "project_close" } } ) )
            {
                failed << name << wxS( " " );
                continue;
            }
        }
        else if( p.value( "in_use", false ) )
        {
            failed << name << T( " (abierto en otra ventana) " );
            continue;
        }

        bool ok = true;

        for( const json& item : p.value( "items", json::array() ) )
        {
            const wxString target = W( item.get<std::string>() );

            if( wxFileName::Exists( target ) )
                ok = KIPLATFORM::ENV::MoveToTrash( target, error ) && ok;
        }

        gone.push_back( path );

        if( !ok )
            failed << name << wxS( " " );
    }

    if( !failed.IsEmpty() )
        m_note = T( "No se pudo borrar del todo: " ) + failed;

    const wxString note = m_note;

    ask( { { "action", "removed" }, { "paths", gone } },
         [this, note]( const json& aEvent )
         {
             take( aEvent );

             if( !note.IsEmpty() )
                 say( note );
         } );
}


void PROJECTS_PANEL::moveTo( const std::vector<std::string>& aPaths, const std::string& aGroup )
{
    if( aPaths.empty() )
        return;

    m_note.clear();
    ask( { { "action", "group" }, { "paths", aPaths }, { "name", aGroup } },
         [this]( const json& aEvent ) { take( aEvent ); } );
}


void PROJECTS_PANEL::moveToNew( const std::vector<std::string>& aPaths )
{
    WX_TEXT_ENTRY_DIALOG dlg( m_frame, T( "Nombre del grupo:" ), T( "Grupo nuevo" ) );

    if( dlg.ShowModal() != wxID_OK || dlg.GetValue().Strip( wxString::both ).IsEmpty() )
        return;

    m_note.clear();
    ask( { { "action", "group" }, { "paths", aPaths }, { "name", U( dlg.GetValue() ) } },
         [this]( const json& aEvent ) { take( aEvent ); } );
}


void PROJECTS_PANEL::renameGroup( const std::string& aName )
{
    WX_TEXT_ENTRY_DIALOG dlg( m_frame, T( "Nombre del grupo:" ), T( "Cambiar el nombre del grupo" ),
                              W( aName ) );

    if( dlg.ShowModal() != wxID_OK || U( dlg.GetValue() ) == aName )
        return;

    ask( { { "action", "rename_group" }, { "name", aName }, { "new", U( dlg.GetValue() ) } },
         [this]( const json& aEvent ) { take( aEvent ); } );
}


void PROJECTS_PANEL::addFolder()
{
    wxDirDialog dlg( m_frame, T( "Carpeta donde también hay proyectos" ), wxEmptyString,
                     wxDD_DEFAULT_STYLE | wxDD_DIR_MUST_EXIST );

    if( dlg.ShowModal() != wxID_OK )
        return;

    ask( { { "action", "add_folder" }, { "paths", { U( dlg.GetPath() ) } } },
         [this]( const json& aEvent ) { take( aEvent ); } );
}


bool PROJECTS_PANEL::filesShown() const
{
    wxAuiManager* mgr = wxAuiManager::GetManager( m_frame );
    return mgr && mgr->GetPane( PROJECT_FILES_PANE ).IsShown();
}


void PROJECTS_PANEL::showFiles( bool aShow )
{
    if( wxAuiManager* mgr = wxAuiManager::GetManager( m_frame ) )
    {
        mgr->GetPane( PROJECT_FILES_PANE ).Show( aShow );
        mgr->Update();
        RememberOpen( PROJECT_FILES_KEY, aShow );
    }
}


void PROJECTS_PANEL::reuse( const PROJECT_ROW& aBlock, bool aNewProject )
{
    const std::string from = aBlock.path;
    const std::string id = aBlock.id;
    m_note.clear();

    if( aNewProject )
    {
        WX_TEXT_ENTRY_DIALOG dlg( m_frame, T( "Nombre del proyecto donde lo usarás:" ),
                                  T( "Proyecto nuevo" ) );

        if( dlg.ShowModal() != wxID_OK || dlg.GetValue().Strip( wxString::both ).IsEmpty() )
            return;

        if( !hands( { { "op", "project_create" }, { "name", U( dlg.GetValue() ) } } ) )
            return;

        refresh();
    }

    const std::string open = openProject();

    if( open.empty() )
        return;

    say( T( "Copiando el bloque…" ) );

    // El esquema de destino, no solo su carpeta: de él salen las referencias que ya están cogidas.
    wxFileName into( W( open ) );
    into.SetExt( wxS( "kicad_sch" ) );

    ask( { { "action", "take_out" }, { "path", from }, { "block", id }, { "into", U( into.GetFullPath() ) } },
         [this]( const json& aEvent )
         {
             const std::string file = Text( aEvent, "file" );
             say( wxEmptyString );
             CallAfter( [this, file]() { hands( { { "op", "project_reuse" }, { "file", file } } ); } );
         } );
}


// ----------------------------------------------------------------------- los menús

void PROJECTS_PANEL::moveMenu()
{
    const std::vector<std::string> paths = m_list->Selected();
    ACTIONS_MENU                   menu;

    for( const std::string& group : m_groups )
        menu.Add( W( group ), [this, paths, group]() { moveTo( paths, group ); } );

    if( !m_groups.empty() )
    {
        menu.Add( T( "Sin grupo" ), [this, paths]() { moveTo( paths, "" ); } );
        menu.Line();
    }

    menu.Add( T( "Grupo nuevo…" ), [this, paths]() { moveToNew( paths ); } );
    menu.Show( this );
}


void PROJECTS_PANEL::contextMenu( const PROJECT_ROW* aRow )
{
    if( !aRow || aRow->kind == KIND::NOTE )
    {
        moreMenu();
        return;
    }

    const PROJECT_ROW row = *aRow;
    ACTIONS_MENU      menu;

    if( row.kind == KIND::GROUP )
    {
        const bool real = !row.id.empty();
        menu.Add( T( "Cambiar el nombre…" ), [this, row]() { renameGroup( row.id ); }, real );
        menu.Add( T( "Quitar el grupo (los proyectos se quedan)" ),
                  [this, row]()
                  {
                      ask( { { "action", "drop_group" }, { "name", row.id } },
                           [this]( const json& aEvent ) { take( aEvent ); } );
                  },
                  real );
        menu.Show( this );
        return;
    }

    if( row.kind == KIND::BLOCK )
    {
        if( const std::string open = openProject(); !open.empty() )
        {
            menu.Add( T( "Usar en " ) + wxFileName( W( open ) ).GetName(),
                      [this, row]() { reuse( row, false ); } );
        }

        menu.Add( T( "Usar en un proyecto nuevo…" ), [this, row]() { reuse( row, true ); } );
        menu.Add( T( "Abrir su proyecto" ), [this, row]() { openPath( row.path ); } );
        menu.Show( this );
        return;
    }

    const std::vector<std::string> paths = m_list->Selected();

    if( paths.size() == 1 )
    {
        const std::string path = paths[0];
        menu.Add( T( "Abrir" ), [this, path]() { openPath( path ); }, !row.current );
        menu.Add( T( "Cambiar el nombre…" ), [this, path]() { rename( path ); } );
        menu.Add( T( "Duplicar…" ), [this, path]() { duplicate( path ); } );
        menu.Add( T( "Abrir la carpeta" ),
                  [path]() { wxLaunchDefaultApplication( wxPathOnly( W( path ) ) ); } );
        menu.Line();
    }

    menu.Sub( T( "Mover a" ) );

    for( const std::string& group : m_groups )
        menu.Add( W( group ), [this, paths, group]() { moveTo( paths, group ); } );

    if( !m_groups.empty() )
    {
        menu.Add( T( "Sin grupo" ), [this, paths]() { moveTo( paths, "" ); } );
        menu.Line();
    }

    menu.Add( T( "Grupo nuevo…" ), [this, paths]() { moveToNew( paths ); } );
    menu.EndSub();
    menu.Line();
    menu.Add( paths.size() > 1 ? wxString::Format( T( "Borrar %zu proyectos…" ), paths.size() )
                               : T( "Borrar…" ),
              [this, paths]() { remove( paths ); } );
    menu.Show( this );
}


void PROJECTS_PANEL::moreMenu()
{
    ACTIONS_MENU menu;
    menu.Add( T( "Grupo nuevo…" ), [this]() { moveToNew( {} ); } );
    menu.Add( T( "Buscar también en una carpeta…" ), [this]() { addFolder(); } );
    menu.Add( T( "Volver a buscar" ), [this]() { refresh(); } );
    menu.Line();
    menu.Add( T( "Elegir todos" ), [this]() { m_list->SelectAll(); }, !m_projects.empty() );
    menu.Add( T( "Archivos del proyecto abierto" ), [this]() { showFiles( !filesShown() ); }, true,
              filesShown() ? 1 : 0 );
    menu.Show( this );
}

} // namespace AI_DOCK
