/*
 * KiCad AI - paneles nativos de IA para KiCad
 * Copyright (C) 2026 Niko Vanetti y colaboradores
 * SPDX-License-Identifier: GPL-3.0-or-later
 */

#include "ai_projects_panel.h"

#include "ai_tabs.h"

#include "ai_dock.h"
#include "ai_dock_widgets.h"
#include "ai_update_note.h"

#include <bitmaps.h>
#include <dialogs/dialog_text_entry.h>
#include <file_history.h>
#include <kicad_manager_frame.h>
#include <kiplatform/environment.h>
#include <paths.h>

#include <wx/arrstr.h>
#include <wx/aui/framemanager.h>
#include <wx/datetime.h>
#include <wx/dcbuffer.h>
#include <wx/dir.h>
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
#include <array>
#include <climits>
#include <cmath>
#include <utility>

namespace AI_DOCK
{

namespace
{

using nlohmann::json;
using KIND = PROJECT_ROW::KIND;

constexpr int REST_MS = 25000;      ///< sin pedidos, el motor de la lista se cierra
const char* const BY_NAME_KEY = "gestor.por_nombre";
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


/// Con qué nombre se recuerda si una carpeta o una hoja está desplegada.
std::string foldKey( const PROJECT_ROW& aRow )
{
    switch( aRow.kind )
    {
    case PROJECT_ROW::KIND::SHEET:   return "gestor.hoja." + aRow.path + "|" + aRow.id;
    case PROJECT_ROW::KIND::FOLDER:  return "gestor.seccion." + aRow.path;
    case PROJECT_ROW::KIND::PROJECT: return "gestor.proyecto." + aRow.path;
    default:                         return "gestor.placa." + aRow.path;
    }
}


bool Same( const std::string& aOne, const std::string& aOther )
{
    return !aOne.empty() && !aOther.empty() && wxFileName( W( aOne ) ).SameAs( wxFileName( W( aOther ) ) );
}


/// La carpeta escrita siempre igual, sin barra al final.
wxString Folder( const std::string& aPath )
{
    return wxFileName::DirName( W( aPath ) ).GetPath();
}


wxString Comparable( const wxString& aPath )
{
    return wxFileName::IsCaseSensitive() ? aPath : aPath.Lower();
}


/// Si aFolder es esa carpeta o está dentro.
bool Inside( const std::string& aFolder, const std::string& aOf )
{
    const wxString folder = Comparable( Folder( aFolder ) ), of = Comparable( Folder( aOf ) );
    return !of.IsEmpty() && ( folder == of || folder.StartsWith( of + wxFILE_SEP_PATH ) );
}


bool IsProject( const std::string& aPath )
{
    return W( aPath ).EndsWith( wxS( ".kicad_pro" ) );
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


/// Hace cuánto, en lo mínimo que se entiende: 3m, 2h, 6d.
wxString Ago( double aSeconds )
{
    if( aSeconds <= 0 )
        return wxEmptyString;

    const long minutes = std::max( 0L, static_cast<long>( ( wxDateTime::Now().GetTicks() - aSeconds ) / 60 ) );
    const long days = minutes / 1440;

    if( minutes < 1 )
        return T( "ahora" );

    if( minutes < 60 )
        return wxString::Format( wxS( "%ldm" ), minutes );

    if( days < 1 )
        return wxString::Format( wxS( "%ldh" ), minutes / 60 );

    if( days < 7 )
        return wxString::Format( wxS( "%ldd" ), days );

    if( days < 30 )
        return wxString::Format( T( "%ld sem" ), days / 7 );

    if( days < 365 )
        return wxString::Format( T( "%ld mes" ), days / 30 );

    return wxString::Format( T( "%ld a" ), days / 365 );
}


/// La fecha entera, para el globo de ayuda.
wxString FullDate( double aSeconds )
{
    const wxDateTime at( static_cast<time_t>( aSeconds ) );
    return aSeconds > 0 && at.IsValid() ? at.Format( wxS( "%d/%m/%Y %H:%M" ) ) : wxString();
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


/// Las filas, dibujadas a mano. Los proyectos salen como en la vista «Detalles» del Explorador: una línea por
/// proyecto, columnas y una cabecera que los ordena.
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

        int total = FromDIP( 12 );

        for( const PROJECT_ROW& row : m_rows )
            total += height( row );

        SetVirtualSize( -1, total );
        SetScrollRate( 0, FromDIP( 10 ) );
        Refresh();

        if( changed )
            selectionChanged();
    }

    /// Los que tienen pestaña, con lo que hace la IA en cada uno.
    void SetTabs( const std::vector<PROJECT_TAB>& aTabs )
    {
        const bool working = std::any_of( aTabs.begin(), aTabs.end(), []( const PROJECT_TAB& aTab )
                                          { return aTab.state == PROJECT_TAB::STATE::WORKING; } );

        if( working )
            m_beat += 0.35;

        if( aTabs != m_tabs )
        {
            m_tabs = aTabs;
            Refresh();
        }
        else if( working )
        {
            RefreshRect( wxRect( 0, 0, FromDIP( 32 ), GetClientSize().y ), false );     // solo los puntos
        }
    }

    /// Enseña entera una carpeta del proyecto.
    void ShowPart( const std::string& aPath )
    {
        for( int i = 0; i < static_cast<int>( m_rows.size() ); ++i )
        {
            if( m_rows[i].kind != KIND::PART || !Same( m_rows[i].path, aPath ) )
                continue;

            int last = i;

            while( last + 1 < static_cast<int>( m_rows.size() ) && m_rows[last + 1].kind != KIND::PART )
                ++last;

            reveal( last );
            reveal( i );
            return;
        }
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

    /// Los elegidos o, si no hay, el que está señalado.
    std::vector<std::string> Current() const
    {
        std::vector<std::string> out = Selected();

        if( out.empty() && m_hover >= 0 && m_rows[m_hover].kind == KIND::PROJECT )
            out.push_back( m_rows[m_hover].path );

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
    std::function<void( const PROJECT_ROW& )>            OnPick;
    std::function<void( const PROJECT_ROW& )>            OnFold;    ///< contraer o desplegar
    std::function<void( const PROJECT_ROW* )>            OnMenu;
    std::function<void( const std::string& )>            OnDrop;       ///< en qué proyecto se meten los elegidos
    std::function<void()>                                OnDelete;
    std::function<void()>                                OnRename;
    std::function<void()>                                OnBack;

private:
    /// Donde empieza lo que hay dentro de un proyecto.
    int inside( const PROJECT_ROW& aRow ) const { return FromDIP( 32 + 16 * std::min( aRow.depth, 6 ) ); }

    /// Los tres puntos que salen a la derecha de la fila señalada.
    bool hasMore( int aRow ) const
    {
        return aRow >= 0 && ( m_rows[aRow].kind == KIND::PROJECT || m_rows[aRow].kind == KIND::FOLDER
                              || m_rows[aRow].kind == KIND::PART );
    }

    bool overMore( int aRow, int aX ) const { return hasMore( aRow ) && aX > GetClientSize().x - FromDIP( 36 ); }

    int height( const PROJECT_ROW& aRow ) const
    {
        switch( aRow.kind )
        {
        case KIND::FOLDER:  return FromDIP( 36 );
        case KIND::PROJECT: return FromDIP( 32 );
        case KIND::PART:
        case KIND::SHEET:
        case KIND::BOARD:   return FromDIP( 27 );
        case KIND::BLOCK:   return FromDIP( 40 );
        default:            return FromDIP( 28 );
        }
    }

    static bool live( const PROJECT_ROW& aRow )
    {
        return aRow.kind != KIND::NOTE;
    }

    /// Dónde está la casilla para elegir varios.
    bool overCheck( int aRow, int aX ) const
    {
        return aRow >= 0 && m_rows[aRow].kind == KIND::PROJECT && !m_selected.empty() && aX < FromDIP( 28 );
    }

    /// La flecha que contrae las hojas de dentro.
    bool overArrow( int aRow, int aX ) const
    {
        return aRow >= 0 && m_rows[aRow].kids
               && ( m_rows[aRow].kind == KIND::SHEET ? aX < inside( m_rows[aRow] )
                    : m_rows[aRow].kind == KIND::PROJECT && m_selected.empty() && aX < FromDIP( 28 ) );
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
            Scroll( 0, ( top ) / unit );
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
        const bool    alive = at >= 0 && live( m_rows[at] );

        if( m_dragging )
        {
            const int target = alive && m_rows[at].kind == KIND::PROJECT && !m_selected.count( m_rows[at].Key() ) ? at : -1;

            if( target != m_target )
            {
                m_target = target;
                Refresh();
            }

            if( aEvent.LeftUp() )
            {
                const std::string into = target >= 0 ? m_rows[target].path : std::string();
                endDrag();

                CallAfter( [this, into, target]()
                           {
                               if( target >= 0 && OnDrop )
                                   OnDrop( into );

                               ClearSelection();
                           } );
            }

            return;
        }

        if( const bool dots = alive && overMore( at, pos.x ); dots != m_onMore )
        {
            m_onMore = dots;
            Refresh();
        }

        if( at != m_hover )
        {
            m_hover = at;
            UnsetToolTip();

            if( alive && !m_rows[at].path.empty() )
            {
                const PROJECT_ROW& row = m_rows[at];
                wxString tip = W( row.kind == KIND::BLOCK ? row.text
                                  : row.kind == KIND::SHEET || row.kind == KIND::BOARD ? row.id : row.path );

                if( row.kind == KIND::PROJECT && row.changed > 0 )
                    tip << wxS( "\n" ) << FullDate( row.changed );

                SetToolTip( tip );
            }

            SetCursor( alive ? wxCursor( wxCURSOR_HAND ) : wxNullCursor );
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
            return;
        }

        if( aEvent.LeftDown() || aEvent.RightDown() )
            SetFocus();

        if( !alive )
        {
            if( aEvent.LeftDown() )
                ClearSelection();

            if( aEvent.RightUp() && OnMenu )
                CallAfter( [this]() { OnMenu( nullptr ); } );

            return;
        }

        const PROJECT_ROW& row = m_rows[at];

        if( aEvent.LeftDown() )
        {
            m_pressed = at;
            m_pressedAt = aEvent.GetPosition();
        }
        else if( aEvent.LeftUp() )
        {
            const bool same = m_pressed == at;
            m_pressed = -1;

            if( !same )
                return;

            if( overMore( at, pos.x ) )
                later( [this]( const PROJECT_ROW& aRow ) { OnMenu( &aRow ); }, at );
            else if( row.kind == KIND::BLOCK )
                select( at, false, false );
            else if( row.kind == KIND::PROJECT
                     && ( aEvent.ControlDown() || aEvent.ShiftDown() || !m_selected.empty()
                          || overCheck( at, pos.x ) ) )
                select( at, !aEvent.ShiftDown(), aEvent.ShiftDown() );
            else
                later( overArrow( at, pos.x ) ? OnFold : OnPick, at );
        }
        else if( aEvent.LeftDClick() && row.kind == KIND::BLOCK )
        {
            later( OnPick, at );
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
        else if( key == WXK_ESCAPE || key == WXK_BACK )
        {
            if( m_selected.empty() && OnBack )
                CallAfter( [this]() { OnBack(); } );

            ClearSelection();
        }
        else if( key == WXK_UP || key == WXK_DOWN )
        {
            const int step = key == WXK_UP ? -1 : 1;
            int       at = m_hover < 0 ? ( step > 0 ? -1 : count ) : m_hover;

            do
                at += step;
            while( at >= 0 && at < count && !live( m_rows[at] ) );

            if( at >= 0 && at < count )
            {
                m_hover = at;
                reveal( at );
                Refresh();
            }
        }
        else if( ( key == WXK_LEFT || key == WXK_RIGHT ) && m_hover >= 0
                 && ( m_rows[m_hover].kids || m_rows[m_hover].kind == KIND::PART
                      || m_rows[m_hover].kind == KIND::FOLDER )
                 && m_rows[m_hover].open == ( key == WXK_LEFT ) )
        {
            later( OnFold, m_hover );
        }
        else if( key == WXK_SPACE && m_hover >= 0 && m_rows[m_hover].kind == KIND::PROJECT )
        {
            select( m_hover, true, false );
        }
        else if( ( key == WXK_RETURN || key == WXK_NUMPAD_ENTER ) && m_hover >= 0
                 && live( m_rows[m_hover] ) )
        {
            later( OnPick, m_hover );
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

        auto picture = [&]( BITMAPS aWhich, int aX, double aMiddle, int aSide )
        {
            wxBitmap& bitmap = m_pictures[{ aWhich, aSide }];

            if( !bitmap.IsOk() )
                bitmap = KiBitmapBundle( aWhich ).GetBitmap( wxSize( aSide, aSide ) );

            gc->DrawBitmap( bitmap, aX, aMiddle - aSide / 2.0, aSide, aSide );
        };

        for( size_t i = 0; i < m_rows.size(); ++i )
        {
            const PROJECT_ROW& row = m_rows[i];
            const int          h = height( row );
            const int          top = y;
            const double       middle = top + h / 2.0;
            y += h;

            if( top + h < 0 || top > size.y )
                continue;

            int        right = size.x - FromDIP( 12 );
            const bool selected = m_selected.count( row.Key() ) > 0;
            const bool dropHere = static_cast<int>( i ) == m_target;
            const bool hover = static_cast<int>( i ) == m_hover && live( row );
            const bool open = row.kind == KIND::PROJECT && row.current;

            if( hover && hasMore( static_cast<int>( i ) ) )
                right -= FromDIP( 26 );

            if( row.kind != KIND::FOLDER && ( selected || dropHere || hover || open ) )
            {
                FillRoundRect( gc.get(), wxRect2DDouble( side, top + 1, size.x - 2 * side, h - 2 ),
                               FromDIP( 7 ), selected || dropHere || open ? theme.Bg3() : theme.Bg2() );
            }

            if( hover && hasMore( static_cast<int>( i ) ) )
            {
                const double s = FromDIP( 16 );
                DrawIcon( gc.get(), ICON::MORE, wxRect2DDouble( size.x - FromDIP( 30 ), middle - s / 2, s, s ),
                          m_onMore ? theme.Text() : theme.Muted() );
            }

            switch( row.kind )
            {
            case KIND::PART:
            {
                chevron( FromDIP( 30 ), middle, row.open );
                const int used = row.detail.empty() || hover ? 0
                                 : text( row.detail, theme.SmallFont(), theme.Dim(), right - FromDIP( 60 ),
                                         FromDIP( 60 ), middle, true );
                text( row.text, theme.Font(), theme.Text(), FromDIP( 48 ), right - used - FromDIP( 56 ), middle );
                break;
            }

            // El nombre de una sección, sin fondo: «projects · 5 ⌄»
            case KIND::FOLDER:
            {
                const double low = middle + FromDIP( 3 );
                const int    left = FromDIP( 12 );
                const int    used = text( row.text + "  ·  " + row.count, theme.SmallFont(),
                                          hover ? theme.Text() : theme.Muted(), left,
                                          right - left - FromDIP( 18 ), low );
                chevron( left + used + FromDIP( 5 ), low, row.open );
                break;
            }

            case KIND::PROJECT:
            {
                const double mid = FromDIP( 16 );

                // En el sitio del punto: la casilla mientras se eligen varios y, en el abierto, la flecha de sus archivos.
                if( !m_selected.empty() )
                {
                    const int            box = FromDIP( 14 );
                    const wxRect2DDouble at( mid - box / 2.0, middle - box / 2.0, box, box );
                    FillRoundRect( gc.get(), at, FromDIP( 4 ), selected ? theme.Accent() : theme.Bg0(),
                                   selected ? theme.Accent() : theme.Dim() );

                    if( selected )
                    {
                        const double in = FromDIP( 2 );
                        DrawIcon( gc.get(), ICON::CHECK,
                                  wxRect2DDouble( at.m_x + in, at.m_y + in, box - 2 * in, box - 2 * in ),
                                  theme.OnAccent() );
                    }
                }
                else if( row.kids && ( hover || row.open ) )
                {
                    chevron( mid - FromDIP( 5.5 ), middle, row.open );
                }
                else
                {
                    for( const PROJECT_TAB& tab : m_tabs )
                    {
                        if( Same( tab.path, row.path ) )
                            DrawTabState( gc.get(), tab.state, mid, middle, FromDIP( 4 ), m_beat );
                    }
                }

                const int left = FromDIP( 32 );
                const int used = hover ? 0
                                 : text( row.detail, theme.SmallFont(), theme.Dim(), right - FromDIP( 56 ),
                                         FromDIP( 56 ), middle, true ) + FromDIP( 8 );
                text( row.text, theme.Font(), theme.Text(), left, right - used - left, middle );
                break;
            }

            case KIND::SHEET:
            case KIND::BOARD:
            {
                const int x = inside( row );
                const int left = x + FromDIP( 22 );

                if( row.kids )
                    chevron( x - FromDIP( 15 ), middle, row.open );

                picture( row.kind == KIND::BOARD ? BITMAPS::icon_pcbnew_24 : BITMAPS::icon_eeschema_24, x,
                         middle, FromDIP( 16 ) );
                text( row.text, theme.Font(), theme.Text(), left, right - left, middle );
                break;
            }

            case KIND::BLOCK:
            {
                const int left = FromDIP( 14 );
                text( row.text, theme.Font(), theme.Text(), left, right - left, top + FromDIP( 14 ) );
                text( row.detail, theme.SmallFont(), theme.Dim(), left, right - left,
                      top + FromDIP( 28 ) );
                break;
            }

            default:
            {
                const int left = row.depth ? inside( row ) : FromDIP( 14 );
                text( row.text, theme.SmallFont(), theme.Dim(), left, right - left, middle );
            }
            }
        }

        m_scroll.Paint( gc.get() );
    }

    std::vector<PROJECT_ROW> m_rows;
    std::set<std::string>    m_selected;
    int                      m_hover = -1;
    int                      m_anchor = -1;     ///< desde dónde se amplía con Mayús
    int                      m_pressed = -1;
    wxPoint                  m_pressedAt;
    bool                     m_dragging = false;
    int                      m_target = -1;     ///< la fila donde caería lo arrastrado
    SLIM_SCROLL              m_scroll;
    bool                     m_onMore = false;      ///< el ratón está en los tres puntos
    std::vector<PROJECT_TAB> m_tabs;
    double                   m_beat = 0;

    std::map<std::pair<BITMAPS, int>, wxBitmap> m_pictures;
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

    m_update = new UPDATE_NOTE( this, [this]( json aOrder, DONE aDone ) { request( std::move( aOrder ), std::move( aDone ) ); },
                                [this]() { m_frame->Close(); } );
    top->Add( m_update, 0, wxEXPAND );

    auto icon = [this]( ICON aIcon, const char* aTip )
    {
        FLAT_BUTTON* button = new FLAT_BUTTON( this, wxID_ANY, wxEmptyString, FLAT_BUTTON::KIND::GHOST, aIcon );
        button->SetSquare( FromDIP( 28 ) );
        button->SetIconColour( THEME::Get().Muted() );
        button->SetToolTip( T( aTip ) );
        return button;
    };

    m_back = new FLAT_BUTTON( this, wxID_ANY, T( "‹  Proyectos" ), FLAT_BUTTON::KIND::GHOST );
    m_back->SetToolTip( T( "Volver a tus proyectos" ) );
    head->Add( m_back, 0, wxALIGN_CENTER_VERTICAL );
    m_title = new wxStaticText( this, wxID_ANY, T( "Proyectos" ), wxDefaultPosition, wxDefaultSize, wxST_ELLIPSIZE_END );
    m_title->SetFont( THEME::Get().BoldFont() );
    m_title->SetForegroundColour( THEME::Get().Text() );
    m_title->SetMinSize( wxSize( FromDIP( 30 ), -1 ) );
    head->Add( m_title, 1, wxALIGN_CENTER_VERTICAL | wxLEFT, FromDIP( 6 ) );

    m_find = icon( ICON::SEARCH, "Buscar por nombre" );
    m_new = icon( ICON::PLUS, "Proyecto nuevo" );
    m_place = icon( ICON::FOLDER_PLUS, "Añadir una carpeta con proyectos, o la de uno solo. No mueve ningún archivo" );
    m_more = icon( ICON::MORE, "Más opciones" );

    for( FLAT_BUTTON* button : { m_find, m_new, m_place, m_more } )
        head->Add( button, 0, wxALIGN_CENTER_VERTICAL );

    top->Add( head, 0, wxEXPAND | wxALL, FromDIP( 6 ) );

    m_search = new TEXT_BOX( this, T( "Buscar…" ), false );
    m_search->SetToolTip( T( "Buscar por nombre" ) );
    top->Add( m_search, 0, wxEXPAND | wxLEFT | wxRIGHT | wxBOTTOM, FromDIP( 8 ) );

    m_list = new PROJECT_LIST( this );
    top->Add( m_list, 1, wxEXPAND );

    // Lo que se puede hacer con lo elegido.
    m_bar = new wxPanel( this );
    m_bar->SetBackgroundColour( THEME::Get().Bg1() );
    m_barText = MakeLabel( m_bar, wxEmptyString, THEME::Get().Muted(), THEME::Get().SmallFont() );
    m_barOpen = new FLAT_BUTTON( m_bar, wxID_ANY, T( "Abrir" ), FLAT_BUTTON::KIND::SECONDARY );
    m_barJoin = new FLAT_BUTTON( m_bar, wxID_ANY, T( "Juntar" ), FLAT_BUTTON::KIND::SECONDARY );
    m_barJoin->SetToolTip( T( "Que sean las placas de un solo proyecto. No mueve ningún archivo" ) );
    m_barDelete = new FLAT_BUTTON( m_bar, wxID_ANY, T( "Borrar" ), FLAT_BUTTON::KIND::GHOST );

    wxBoxSizer* bar = new wxBoxSizer( wxVERTICAL );
    wxBoxSizer* buttons = new wxBoxSizer( wxHORIZONTAL );
    buttons->Add( m_barOpen, 0, wxRIGHT, FromDIP( 4 ) );
    buttons->Add( m_barJoin, 0, wxRIGHT, FromDIP( 4 ) );
    buttons->Add( m_barDelete );
    bar->Add( m_barText, 0, wxEXPAND | wxLEFT | wxRIGHT | wxTOP, FromDIP( 8 ) );
    bar->Add( buttons, 0, wxALL, FromDIP( 6 ) );
    m_bar->SetSizer( bar );
    m_bar->Hide();
    top->Add( m_bar, 0, wxEXPAND );
    SetSizer( top );

    m_new->Bind( wxEVT_BUTTON, [this]( wxCommandEvent& ) { create(); } );
    m_find->Bind( wxEVT_BUTTON, [this]( wxCommandEvent& ) { showSearch( !m_search->IsShown() ); } );
    m_place->Bind( wxEVT_BUTTON, [this]( wxCommandEvent& ) { addFolder(); } );
    m_more->Bind( wxEVT_BUTTON, [this]( wxCommandEvent& ) { moreMenu(); } );
    m_barJoin->Bind( wxEVT_BUTTON,
                     [this]( wxCommandEvent& )
                     {
                         if( const auto paths = m_list->Selected(); paths.size() > 1 )
                             join( paths.front(), paths );
                     } );
    m_barDelete->Bind( wxEVT_BUTTON, [this]( wxCommandEvent& ) { remove( m_list->Selected() ); } );
    m_barOpen->Bind( wxEVT_BUTTON,
                     [this]( wxCommandEvent& )
                     {
                         if( const PROJECT_ROW* block = m_list->SelectedBlock() )
                             activate( PROJECT_ROW( *block ) );
                     } );

    m_list->OnSelection = [this]() { updateBar(); };
    m_list->OnPick = [this]( const PROJECT_ROW& aRow ) { activate( aRow ); };
    m_list->OnFold = [this]( const PROJECT_ROW& aRow ) { toggle( aRow ); };
    m_byName = RememberedOpen( BY_NAME_KEY, false );
    m_list->OnBack = [this]()
    {
        if( m_view == VIEW::BLOCKS )
            go( VIEW::HOME );
        else if( m_search->IsShown() )
            showSearch( false );
    };
    m_back->Bind( wxEVT_BUTTON, [this]( wxCommandEvent& ) { m_list->OnBack(); } );
    m_list->OnMenu = [this]( const PROJECT_ROW* aRow ) { contextMenu( aRow ); };
    m_list->OnDrop = [this]( const std::string& aInto ) { join( aInto, m_list->Selected() ); };
    m_list->OnDelete = [this]() { remove( m_list->Current() ); };
    m_list->OnRename = [this]()
    {
        if( auto paths = m_list->Current(); paths.size() == 1 )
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
    m_search->GetTextCtrl()->Bind( wxEVT_KEY_DOWN,
                                   [this]( wxKeyEvent& e )
                                   {
                                       if( e.GetKeyCode() == WXK_ESCAPE )
                                           CallAfter( [this]() { m_list->OnBack(); } );
                                       else
                                           e.Skip();
                                   } );
    Bind( wxEVT_TIMER, [this]( wxTimerEvent& ) { search(); }, m_typing.GetId() );
    m_beat.SetOwner( this, wxWindow::NewControlId() );
    Bind( wxEVT_TIMER, [this]( wxTimerEvent& ) { if( TABS::Get() ) m_list->SetTabs( TABS::Get()->All() ); }, m_beat.GetId() );
    m_beat.Start( 60 );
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

                       if( alive && e.GetActive() && !m_lastOpen.empty() && m_waiting == 0
                               && filesStamp() != m_filesStamp )
                       {
                           loadFiles();
                       }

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

    go( VIEW::HOME );
    say( T( "Buscando tus proyectos…" ) );

    // La última que se vio; la de ahora llega enseguida y la sustituye.
    take( Shared( wxS( "proyectos.lista" ) ) );
}


void PROJECTS_PANEL::FocusList()
{
    m_list->SetFocus();
}


void PROJECTS_PANEL::onIdle( wxIdleEvent& aEvent )
{
    aEvent.Skip();

    // El asistente del primer arranque corre antes de que se vea la ventana, y a KiCad aún le falta el
    // servidor con el que habla el motor.
    if( !m_frame->IsShown() )
        return;

    if( !m_asked )
    {
        m_asked = true;
        refresh();
        m_update->Look();
    }

    // El proyecto pudo abrirlo un menú o la IA. El que KiCad reabre al arrancar no cuenta: ahí se
    // enseña la carpeta en la que se estaba.
    if( std::string now = openProject(); now != m_lastOpen )
    {
        m_lastOpen = now;

        // Al pasar a otra placa del mismo proyecto se sigue viendo lo mismo.
        const PROJECT* project = find( now );

        if( project && m_files.is_object()
                && Same( project->path, Text( m_files, "head" ) ) )
        {
            rebuild();
            loadFiles();
            return;
        }

        m_files = nlohmann::json();

        if( m_loaded )
            go( VIEW::HOME );
        else
            rebuild();

        // Si es de fuera de la lista, se añade su carpeta.
        if( m_loaded && !now.empty() )
            ask( { { "action", "opened" }, { "paths", { now } } }, [this]( const json& aEvent ) { take( aEvent ); } );
    }
}


void PROJECTS_PANEL::go( VIEW aView )
{
    m_view = aView;
    m_note.clear();
    m_found = nlohmann::json();
    ++m_searchTurn;

    const bool blocks = aView == VIEW::BLOCKS;
    m_back->Show( blocks );
    m_title->SetLabel( blocks ? T( "Traer un bloque" ) : T( "Proyectos" ) );
    m_search->Show( blocks );

    for( FLAT_BUTTON* button : { m_find, m_new, m_place, m_more } )
        button->Show( !blocks );

    m_search->SetValue( wxEmptyString );
    m_list->ClearSelection();
    Layout();
    rebuild();

    if( blocks )
        search();
    else
        loadFiles();
}


void PROJECTS_PANEL::showSearch( bool aShow )
{
    m_search->Show( aShow );
    Layout();

    if( aShow )
        m_search->GetTextCtrl()->SetFocus();
    else if( !m_search->GetValue().IsEmpty() )
        m_search->SetValue( wxEmptyString );
}


/// Cambia cuando se añade, se quita o se guarda una hoja o una placa.
std::string PROJECTS_PANEL::filesStamp() const
{
    wxArrayString      names;
    std::string        out;
    std::set<wxString> folders = { wxPathOnly( W( m_lastOpen ) ) };

    if( const PROJECT* project = find( m_lastOpen ) )
    {
        for( const std::string& board : project->boards )
            folders.insert( wxPathOnly( W( board ) ) );
    }

    for( const wxString& folder : folders )
    {
        if( folder.IsEmpty() || !wxFileName::DirExists( folder ) )
            continue;

        wxDir::GetAllFiles( folder, &names, wxS( "*.kicad_sch" ), wxDIR_FILES );
        wxDir::GetAllFiles( folder, &names, wxS( "*.kicad_pcb" ), wxDIR_FILES );
    }

    names.Sort();

    for( const wxString& name : names )
        out += U( name ) + std::to_string( wxFileModificationTime( name ) );

    return out;
}


void PROJECTS_PANEL::loadFiles()
{
    const std::string path = m_lastOpen;

    if( path.empty() )
        return;

    m_filesStamp = filesStamp();
    ask( { { "action", "files" }, { "path", path } },
         [this, path]( const json& aEvent )
         {
             if( path != m_lastOpen )
                 return;

             m_files = aEvent;
             rebuild();

             if( const std::string part = std::exchange( m_reveal, {} ); !part.empty() )
                 m_list->ShowPart( part );
         } );
}


std::string PROJECTS_PANEL::openProject() const
{
    return m_frame->IsProjectActive() ? U( m_frame->GetProjectFileName() ) : std::string();
}


const PROJECTS_PANEL::PROJECT* PROJECTS_PANEL::find( const std::string& aPath ) const
{
    for( const PROJECT& project : m_projects )
    {
        for( const std::string& board : project.boards )
        {
            if( Same( board, aPath ) )
                return &project;
        }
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
    request( std::move( aRequest ),
             [this, aDone]( const json& aEvent )
             {
                 if( Text( aEvent, "type" ) == "error" )
                     say( W( Text( aEvent, "text" ) ) );
                 else if( aDone )
                     aDone( aEvent );
             } );
}


void PROJECTS_PANEL::request( json aRequest, DONE aDone )
{
    ++m_waiting;
    m_rest.Stop();

    m_engine->Request( std::move( aRequest ),
                       [this, aDone]( const json& aEvent )
                       {
                           m_waiting = std::max( 0, m_waiting - 1 );
                           m_rest.StartOnce( REST_MS );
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

    m_places = aEvent.value( "places", std::vector<std::string>() );
    m_root = Text( aEvent, "root" );
    m_projects.clear();

    for( const json& p : *list )
    {
        PROJECT project{ Text( p, "path" ), Text( p, "name" ), Text( p, "folder" ) };
        project.boards = p.value( "boards", std::vector<std::string>{ project.path } );
        project.changed = p.value( "changed", 0.0 );
        m_projects.push_back( project );
    }

    m_loaded = true;
    m_listedAt = wxGetUTCTimeMillis();
    KeepShared( wxS( "proyectos.lista" ), aEvent );
    m_note.clear();

    rebuild();
}


void PROJECTS_PANEL::search()
{
    const wxString typed = m_search->GetValue().Strip( wxString::both );

    if( m_view != VIEW::BLOCKS )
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

    if( !m_note.IsEmpty() )
    {
        PROJECT_ROW row;
        row.text = U( m_note );
        rows.push_back( row );
    }

    if( m_view == VIEW::BLOCKS )
        rowsBlocks( rows );
    else
        rowsHome( rows, Bare( U( m_search->GetValue().Strip( wxString::both ) ) ) );

    m_list->SetRows( std::move( rows ) );
}


void PROJECTS_PANEL::rowsHome( std::vector<PROJECT_ROW>& aRows, const wxString& aTyped )
{
    const PROJECT* current = find( openProject() );

    auto note = [&]( const wxString& aText )
    {
        PROJECT_ROW row;
        row.text = U( aText );
        aRows.push_back( row );
    };

    // Cada uno, en la carpeta de la lista que más cerca le quede.
    std::map<std::string, std::vector<const PROJECT*>> groups;

    for( const std::string& place : m_places )
        groups[place];

    for( const PROJECT& project : m_projects )
    {
        const std::string* home = nullptr;

        for( const std::string& place : m_places )
        {
            if( ( IsProject( place ) ? Same( project.path, place ) : Inside( project.folder, place ) )
                    && ( !home || place.length() > home->length() ) )
            {
                home = &place;
            }
        }

        if( !home )
            continue;

        std::string all = project.name;

        for( const std::string& board : project.boards )
            all += " " + board;

        if( aTyped.IsEmpty() || Bare( all ).Contains( aTyped ) )
            groups[*home].push_back( &project );
    }

    auto before = [&]( const PROJECT* a, const PROJECT* b )
    {
        return m_byName ? wxCmpNaturalGeneric( W( a->name ).Lower(), W( b->name ).Lower() ) < 0
                        : a->changed > b->changed;
    };

    auto addProject = [&]( const PROJECT& aProject )
    {
        PROJECT_ROW row;
        row.kind = KIND::PROJECT;
        row.text = aProject.name;
        row.path = aProject.path;
        row.current = &aProject == current;
        row.changed = aProject.changed;
        row.detail = U( Ago( aProject.changed ) );
        row.kids = row.current;
        row.open = row.current && RememberedOpen( foldKey( row ), false );
        aRows.push_back( row );

        if( row.open && aTyped.IsEmpty() )
            rowsProject( aRows );
    };

    // Los que se añadieron sueltos van arriba, sin título.
    std::vector<const PROJECT*>                                      loose;
    std::vector<std::pair<std::string, std::vector<const PROJECT*>>> sections;

    for( auto& [place, inside] : groups )
    {
        if( IsProject( place ) || ( inside.size() == 1 && Same( inside[0]->folder, place ) && !Same( place, m_root ) ) )
        {
            loose.insert( loose.end(), inside.begin(), inside.end() );
        }
        else if( aTyped.IsEmpty() || !inside.empty() )
        {
            std::stable_sort( inside.begin(), inside.end(), before );
            sections.emplace_back( place, inside );
        }
    }

    std::stable_sort( loose.begin(), loose.end(), before );
    std::stable_sort( sections.begin(), sections.end(),
                      [&]( const auto& a, const auto& b )
                      {
                          // Las vacías, al final.
                          if( a.second.empty() || b.second.empty() )
                              return !a.second.empty() && b.second.empty();

                          return !m_byName && before( a.second.front(), b.second.front() );
                      } );

    for( const PROJECT* project : loose )
        addProject( *project );

    for( const auto& [place, inside] : sections )
    {
        const wxFileName folder( Folder( place ) );
        PROJECT_ROW      row;
        row.kind = KIND::FOLDER;
        row.path = place;
        row.text = U( folder.GetFullName().IsEmpty() ? W( place ) : folder.GetFullName() );
        row.count = std::to_string( inside.size() );
        row.open = !aTyped.IsEmpty() || RememberedOpen( foldKey( row ), true );
        aRows.push_back( row );

        for( const PROJECT* project : inside )
        {
            // El abierto se ve aunque su sección esté contraída.
            if( row.open || project == current )
                addProject( *project );
        }
    }

    if( !aTyped.IsEmpty() && loose.empty() && sections.empty() )
        note( T( "Ningún proyecto se llama así." ) );
    else if( m_loaded && m_places.empty() )
        note( T( "Añade una carpeta con tus proyectos." ) );
}


/// Lo que hay dentro del proyecto abierto, debajo de su fila.
void PROJECTS_PANEL::rowsProject( std::vector<PROJECT_ROW>& aRows )
{
    const json parts = m_files.is_object() ? m_files.value( "parts", json::array() ) : json::array();
    const int  deep = parts.size() > 1 ? 1 : 0;     // con varias placas, cada una lleva su nombre encima

    auto note = [&]( const wxString& aText )
    {
        PROJECT_ROW none;
        none.text = U( aText );
        none.depth = 1;
        aRows.push_back( none );
    };

    auto add = [&]( const json& aPart, const char* aKey, KIND aKind )
    {
        const json files = aPart.value( aKey, json::array() );
        int        closed = INT_MAX;        // lo que cuelga de una hoja contraída no sale

        for( size_t k = 0; k < files.size(); ++k )
        {
            const json& f = files[k];
            const int   depth = f.value( "depth", 0 );

            if( depth > closed )
                continue;

            closed = INT_MAX;
            PROJECT_ROW row;
            row.kind = aKind;
            row.path = Text( aPart, "path" );
            row.id = Text( f, "file" );
            row.text = Text( f, "name" );
            row.depth = depth + deep;
            row.kids = k + 1 < files.size() && files[k + 1].value( "depth", 0 ) > depth;
            row.open = !row.kids || RememberedOpen( foldKey( row ), true );

            if( !row.open )
                closed = depth;

            row.loose = f.value( "loose", false );
            aRows.push_back( row );
        }
    };

    if( !m_files.is_object() )
        note( T( "…" ) );

    for( const json& part : parts )
    {
        if( deep )
        {
            PROJECT_ROW row;
            row.kind = KIND::PART;
            row.path = Text( part, "path" );
            row.text = Text( part, "name" );
            row.open = RememberedOpen( foldKey( row ), true );
            row.detail = Same( row.path, m_lastOpen ) ? U( T( "abierta" ) ) : std::string();
            aRows.push_back( row );

            if( !row.open )
                continue;
        }

        // Los iconos ya dicen qué es cada cosa: la PCB arriba y los esquemáticos debajo.
        add( part, "boards", KIND::BOARD );
        add( part, "sheets", KIND::SHEET );

        if( part.value( "boards", json::array() ).empty() && part.value( "sheets", json::array() ).empty() )
            note( T( "Todavía está vacío." ) );
    }
}


void PROJECTS_PANEL::rowsBlocks( std::vector<PROJECT_ROW>& aRows )
{
    PROJECT_ROW note;
    note.text = U( !m_found.is_array() ? T( "Buscando bloques…" ) : T( "Ningún bloque se llama así." ) );

    if( !m_found.is_array() || m_found.empty() )
    {
        aRows.push_back( note );
        return;
    }

    for( const json& b : m_found )
    {
        PROJECT_ROW block;
        block.kind = KIND::BLOCK;
        block.path = Text( b, "path" );
        block.id = Text( b, "block" );
        block.text = Text( b, "title" );
        block.detail = Text( b, "project" );

        if( !Same( block.path, m_lastOpen ) )
            aRows.push_back( block );
    }
}


void PROJECTS_PANEL::updateBar()
{
    const std::vector<std::string> paths = m_list->Selected();
    const PROJECT_ROW*             block = m_list->SelectedBlock();

    if( block )
    {
        m_barText->SetLabel( W( block->text ) );
        m_barOpen->SetLabel( T( "Ponerlo en " ) + wxFileName( W( m_lastOpen ) ).GetName() );
    }
    else if( !paths.empty() )
    {
        m_barText->SetLabel( paths.size() == 1 ? T( "1 proyecto elegido" )
                                               : wxString::Format( T( "%zu proyectos elegidos" ),
                                                                   paths.size() ) );
    }

    m_barText->SetMinSize( wxSize( FromDIP( 40 ), -1 ) );
    m_barOpen->Show( block );
    m_barJoin->Show( !block && paths.size() > 1 );
    m_barDelete->Show( !block );
    m_bar->Show( block || !paths.empty() );
    m_bar->Layout();
    Layout();
}


// ----------------------------------------------------------------------- lo que se hace

void PROJECTS_PANEL::activate( const PROJECT_ROW& aRow )
{
    switch( aRow.kind )
    {
    case KIND::PART:
    case KIND::FOLDER:  toggle( aRow );                         break;
    case KIND::PROJECT: openPath( aRow.path );                  break;
    case KIND::BLOCK:   reuse( aRow, openProject().empty() );   break;

    case KIND::SHEET:
    case KIND::BOARD:
        m_note.clear();
        hands( { { "op", "project_file" }, { "project", aRow.path }, { "file", aRow.id }, { "loose", aRow.loose } } );
        break;

    default: break;
    }
}


void PROJECTS_PANEL::toggle( const PROJECT_ROW& aRow )
{
    RememberOpen( foldKey( aRow ), !aRow.open );
    rebuild();
}


void PROJECTS_PANEL::openPath( const std::string& aPath )
{
    m_note.clear();

    // Su conversación, en su pestaña. Si cambia el abierto, la lista cambia sola.
    if( TABS* tabs = TABS::Get() )
        tabs->Open( aPath );
}


void PROJECTS_PANEL::create( const std::string& aFolder )
{
    WX_TEXT_ENTRY_DIALOG dlg( m_frame, T( "Nombre del proyecto:" ), T( "Proyecto nuevo" ) );

    if( dlg.ShowModal() != wxID_OK || dlg.GetValue().Strip( wxString::both ).IsEmpty() )
        return;

    m_note.clear();

    if( hands( { { "op", "project_create" }, { "name", U( dlg.GetValue() ) }, { "folder", aFolder } } ) )
        refresh();
}


void PROJECTS_PANEL::addBoard()
{
    const PROJECT* project = find( m_lastOpen );

    if( !project )
        return;

    const std::string into = project->path;
    WX_TEXT_ENTRY_DIALOG dlg( m_frame, T( "Nombre de la placa, por ejemplo «Control»:" ), T( "Otra placa en " ) + W( project->name ) );

    if( dlg.ShowModal() != wxID_OK || dlg.GetValue().Strip( wxString::both ).IsEmpty() )
        return;

    m_note.clear();

    // En su carpeta, dentro de la del proyecto.
    if( hands( { { "op", "project_create" }, { "name", U( dlg.GetValue() ) },
                 { "folder", U( wxPathOnly( W( into ) ) ) } } ) )
    {
        m_reveal = openProject();
        join( into, { m_reveal } );
    }
}


void PROJECTS_PANEL::join( const std::string& aInto, const std::vector<std::string>& aPaths )
{
    if( aInto.empty() || aPaths.empty() )
        return;

    m_note.clear();
    ask( { { "action", "join" }, { "path", aInto }, { "paths", aPaths } },
         [this]( const json& aEvent )
         {
             m_list->ClearSelection();
             take( aEvent );

             loadFiles();
         } );
}


void PROJECTS_PANEL::rename( const std::string& aPath, bool aWhole )
{
    const PROJECT* project = find( aPath );

    if( !project )
        return;

    // El nombre de un proyecto con varias placas va aparte de los suyos y no toca sus archivos.
    const bool        apart = aWhole && project->boards.size() > 1;
    std::string       before = project->name;

    // El de una carpeta es solo cómo se ve: tampoco los toca.
    if( !aWhole )
    {
        before = U( wxFileName( W( aPath ) ).GetName() );

        for( const json& part : m_files.is_object() ? m_files.value( "parts", json::array() ) : json::array() )
        {
            if( Same( Text( part, "path" ), aPath ) )
                before = Text( part, "name" );
        }
    }

    WX_TEXT_ENTRY_DIALOG dlg( m_frame, T( "Nombre nuevo:" ),
                              aWhole ? T( "Cambiar el nombre del proyecto" ) : T( "Cambiar el nombre de la carpeta" ),
                              W( before ) );

    if( dlg.ShowModal() != wxID_OK || U( dlg.GetValue() ) == before )
        return;

    const bool wasOpen = aWhole && !apart && Same( aPath, openProject() );
    m_note.clear();

    // Con el proyecto abierto, KiCad volvería a escribir los archivos con el nombre viejo.
    if( wasOpen && !hands( { { "op", "project_close" } } ) )
        return;

    ask( { { "action", "rename" }, { "path", aPath }, { "name", U( dlg.GetValue() ) }, { "whole", aWhole } },
         [this, wasOpen]( const json& aEvent )
         {
             take( aEvent );

             if( wasOpen )
                 openPath( Text( aEvent, "path" ) );
             else
                 loadFiles();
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


void PROJECTS_PANEL::remove( const std::vector<std::string>& aPaths, bool aWhole )
{
    if( aPaths.empty() )
        return;

    ask( { { "action", "removal" }, { "paths", aPaths }, { "whole", aWhole } },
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
        const auto     every = p.value( "paths", std::vector<std::string>{ Text( p, "path" ) } );
        const wxString name = W( Text( p, "name" ) );
        wxString          error;

        const std::string open = openProject();

        if( std::any_of( every.begin(), every.end(), [&]( const std::string& e ) { return Same( e, open ); } ) )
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

        gone.insert( gone.end(), every.begin(), every.end() );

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


void PROJECTS_PANEL::addFolder()
{
    wxDirDialog dlg( m_frame, T( "Carpeta con proyectos, o la de uno solo" ), wxEmptyString,
                     wxDD_DEFAULT_STYLE | wxDD_DIR_MUST_EXIST );

    if( dlg.ShowModal() != wxID_OK )
        return;

    listFolder( U( dlg.GetPath() ), true );
}


/// Pone o quita una carpeta de la lista; en el disco no cambia nada.
void PROJECTS_PANEL::listFolder( const std::string& aPath, bool aListed )
{
    ask( { { "action", aListed ? "add_folder" : "drop_folder" }, { "paths", { aPath } } },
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

void PROJECTS_PANEL::contextMenu( const PROJECT_ROW* aRow )
{
    if( !aRow || aRow->kind == KIND::NOTE )
    {
        moreMenu();
        return;
    }

    const PROJECT_ROW row = *aRow;
    ACTIONS_MENU      menu;

    if( row.kind == KIND::PART )
    {
        menu.Add( T( "Cambiar el nombre…" ), [this, row]() { rename( row.path, false ); } );
        menu.Add( T( "Ver sus archivos en Windows" ),
                  [row]() { wxLaunchDefaultApplication( wxPathOnly( W( row.path ) ) ); } );

        menu.Line();
        menu.Add( T( "Dejarla como proyecto aparte" ),
                  [this, row]()
                  {
                      ask( { { "action", "part" }, { "path", row.path } },
                           [this]( const json& aEvent )
                           {
                               take( aEvent );
                               loadFiles();
                           } );
                  } );
        menu.Add( T( "Borrar la carpeta…" ), [this, row]() { remove( { row.path }, false ); } );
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

    if( row.kind == KIND::FOLDER )
    {
        menu.Add( T( "Proyecto nuevo aquí…" ), [this, row]() { create( row.path ); } );
        menu.Add( T( "Ver en Windows" ), [row]() { wxLaunchDefaultApplication( W( row.path ) ); } );
        menu.Line();

        menu.Add( T( "Quitar de la lista" ), [this, row]() { listFolder( row.path, false ); } );
        menu.Show( this );
        return;
    }

    if( row.kind == KIND::SHEET || row.kind == KIND::BOARD )
    {
        menu.Add( T( "Abrir" ), [this, row]() { activate( row ); } );
        menu.Add( T( "Abrir la carpeta" ),
                  [row]() { wxLaunchDefaultApplication( wxPathOnly( W( row.id ) ) ); } );
        menu.Show( this );
        return;
    }

    // Con varios elegidos, el menú de uno de ellos vale para todos.
    std::vector<std::string> paths = m_list->Selected();

    if( std::find( paths.begin(), paths.end(), row.path ) == paths.end() )
        paths = { row.path };

    if( paths.size() == 1 )
    {
        const std::string path = paths[0];

        if( !row.current )
            menu.Add( T( "Abrir" ), [this, path]() { openPath( path ); } );

        menu.Add( T( "Cambiar el nombre…" ), [this, path]() { rename( path ); } );

        if( row.current )
        {
            menu.Add( T( "Añadirle otra placa…" ), [this]() { addBoard(); } );
            menu.Add( T( "Traer un bloque de otro proyecto…" ), [this]() { go( VIEW::BLOCKS ); } );
        }

        menu.Add( T( "Duplicar…" ), [this, path]() { duplicate( path ); } );
        menu.Add( T( "Abrir la carpeta" ),
                  [path]() { wxLaunchDefaultApplication( wxPathOnly( W( path ) ) ); } );

        // Se guardó por su carpeta o, si estaba suelto entre otras cosas, por su archivo.
        for( const std::string& place : m_places )
        {
            if( !Same( place, m_root )
                    && ( Same( place, path ) || Comparable( Folder( place ) ) == Comparable( wxPathOnly( W( path ) ) ) ) )
            {
                menu.Add( T( "Quitar de la lista" ), [this, place]() { listFolder( place, false ); } );
                break;
            }
        }

        menu.Line();
    }

    if( paths.size() > 1 )
    {
        menu.Add( T( "Juntar en un solo proyecto" ), [this, paths]() { join( paths.front(), paths ); } );
        menu.Line();
    }

    menu.Add( paths.size() > 1 ? wxString::Format( T( "Borrar %zu proyectos…" ), paths.size() )
                               : T( "Borrar…" ),
              [this, paths]() { remove( paths ); } );

    if( row.current )
    {
        menu.Line();
        menu.Add( T( "Ver todos los archivos" ), [this]() { showFiles( !filesShown() ); }, true,
                  filesShown() ? 1 : 0 );
    }

    menu.Show( this );
}


void PROJECTS_PANEL::moreMenu()
{
    ACTIONS_MENU menu;
    menu.Add( T( "Añadir una carpeta…" ), [this]() { addFolder(); } );
    menu.Add( T( "Ordenar por nombre" ),
              [this]()
              {
                  m_byName = !m_byName;
                  RememberOpen( BY_NAME_KEY, m_byName );
                  rebuild();
              },
              true, m_byName ? 1 : 0 );
    menu.Add( T( "Volver a buscar" ), [this]() { refresh(); } );
    menu.Line();
    menu.Add( T( "Elegir todos" ), [this]() { m_list->SelectAll(); }, !m_projects.empty() );
    menu.Add( T( "Archivos del proyecto abierto" ), [this]() { showFiles( !filesShown() ); }, true,
              filesShown() ? 1 : 0 );
    menu.Line();
    menu.Add( T( "Buscar actualizaciones" ), [this]() { m_update->Look( true ); } );
    menu.Show( this );
}

} // namespace AI_DOCK
