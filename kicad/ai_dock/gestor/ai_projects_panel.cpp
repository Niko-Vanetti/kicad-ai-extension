/*
 * KiCad AI - paneles nativos de IA para KiCad
 * Copyright (C) 2026 Niko Vanetti y colaboradores
 * SPDX-License-Identifier: GPL-3.0-or-later
 */

#include "ai_projects_panel.h"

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
#include <utility>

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


/// Con qué nombre se recuerda si una carpeta o una hoja está desplegada.
std::string foldKey( const PROJECT_ROW& aRow )
{
    return aRow.kind == PROJECT_ROW::KIND::SHEET ? "gestor.hoja." + aRow.path + "|" + aRow.id : "gestor.placa." + aRow.path;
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


/// La fecha entera, como la columna «Modificado» del Explorador.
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
    enum COLUMN { NAME, DATE, FOLDERS, PLACE, COLUMNS };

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
        m_head = std::any_of( m_rows.begin(), m_rows.end(),
                              []( const PROJECT_ROW& aRow )
                              { return aRow.kind == KIND::PROJECT || aRow.kind == KIND::FOLDER; } );
        m_scroll.SetTop( head() );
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

        int total = head() + FromDIP( 10 );

        for( const PROJECT_ROW& row : m_rows )
            total += height( row );

        SetVirtualSize( -1, total );
        SetScrollRate( 0, FromDIP( 10 ) );
        Refresh();

        if( changed )
            selectionChanged();
    }

    /// Por qué columna van y hacia dónde; solo cambia la flecha de la cabecera.
    void SetSort( int aColumn, bool aDown )
    {
        m_sort = aColumn;
        m_down = aDown;
        Refresh();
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
    std::function<void( int )>                           OnSort;       ///< se pulsó el título de esa columna

private:
    int head() const { return m_head ? FromDIP( 26 ) : 0; }

    /// Dónde empieza cada columna; las que no caben valen -1. La última posición es el final.
    std::array<int, COLUMNS + 1> columns() const
    {
        const int                    wide = GetClientSize().x;
        std::array<int, COLUMNS + 1> at{ FromDIP( 8 ), -1, -1, -1, wide - FromDIP( 12 ) };
        int                          left = at[COLUMNS];

        if( wide >= FromDIP( 560 ) )
            at[PLACE] = left -= FromDIP( 150 );

        if( wide >= FromDIP( 390 ) )
            at[FOLDERS] = left -= FromDIP( 68 );

        if( wide >= FromDIP( 210 ) )
            at[DATE] = left - FromDIP( 112 );

        return at;
    }

    int height( const PROJECT_ROW& aRow ) const
    {
        switch( aRow.kind )
        {
        case KIND::FOLDER:
        case KIND::PROJECT: return FromDIP( 26 );
        case KIND::TITLE:   return FromDIP( 32 );
        case KIND::PART:    return FromDIP( 28 );
        case KIND::SHEET:
        case KIND::BOARD:   return FromDIP( 26 );
        case KIND::BLOCK:   return FromDIP( 40 );
        default:            return FromDIP( 28 );
        }
    }

    static bool live( const PROJECT_ROW& aRow )
    {
        return aRow.kind != KIND::NOTE && aRow.kind != KIND::TITLE;
    }

    /// Dónde está la casilla para elegir varios.
    bool overCheck( int aRow, int aX ) const
    {
        return aRow >= 0 && m_rows[aRow].kind == KIND::PROJECT && aX < FromDIP( 30 );
    }

    /// La flecha que contrae las hojas de dentro.
    bool overArrow( int aRow, int aX ) const
    {
        return aRow >= 0 && m_rows[aRow].kids && aX < FromDIP( 46 + 16 * std::min( m_rows[aRow].depth, 5 ) );
    }

    int rowAt( int aY ) const
    {
        int y = head() + FromDIP( 2 );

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
        int top = head() + FromDIP( 2 );

        for( int i = 0; i < aRow; ++i )
            top += height( m_rows[i] );

        const int bottom = top + height( m_rows[aRow] );
        const int first = CalcUnscrolledPosition( wxPoint( 0, 0 ) ).y;
        const int view = GetClientSize().y;
        int       unit = 0;
        GetScrollPixelsPerUnit( nullptr, &unit );

        if( unit > 0 && top - head() < first )
            Scroll( 0, ( top - head() ) / unit );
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
        const bool    onHead = m_head && !aEvent.Leaving() && aEvent.GetY() < head();
        const int     at = aEvent.Leaving() || onHead ? -1 : rowAt( pos.y );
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

        int column = -1;

        if( onHead )
        {
            const auto all = columns();

            for( int i = NAME; i < COLUMNS; ++i )
            {
                if( all[i] >= 0 && pos.x >= all[i] )
                    column = i;
            }
        }

        if( column != m_headHover )
        {
            m_headHover = column;
            Refresh();
        }

        if( onHead )
        {
            if( aEvent.LeftDown() && column >= 0 && OnSort )
                CallAfter( [this, column]() { OnSort( column ); } );

            if( m_hover < 0 )
                return;
        }

        if( at != m_hover )
        {
            m_hover = at;
            UnsetToolTip();

            if( alive && !m_rows[at].path.empty() )
            {
                const PROJECT_ROW& row = m_rows[at];
                SetToolTip( W( row.kind == KIND::BLOCK ? row.text
                               : row.kind == KIND::PROJECT || row.kind == KIND::FOLDER ? row.path : row.id ) );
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

            if( row.kind == KIND::BLOCK )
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
                 && ( m_rows[m_hover].kids || m_rows[m_hover].kind == KIND::PART )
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
        int          y = head() + FromDIP( 2 ) - CalcUnscrolledPosition( wxPoint( 0, 0 ) ).y;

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

            if( selected || dropHere || hover )
            {
                FillRoundRect( gc.get(), wxRect2DDouble( side, top + 1, size.x - 2 * side, h - 2 ),
                               FromDIP( 6 ), selected || dropHere ? theme.Bg3() : theme.Bg2() );
            }

            switch( row.kind )
            {
            case KIND::PART:
            {
                chevron( FromDIP( 9 ), middle, row.open );
                const int used = text( row.detail, theme.SmallFont(), theme.Dim(), right - FromDIP( 90 ),
                                       FromDIP( 90 ), middle, true );
                picture( BITMAPS::small_folder, FromDIP( 26 ), middle, FromDIP( 16 ) );
                text( row.text, theme.BoldFont(), theme.Text(), FromDIP( 48 ),
                      right - used - FromDIP( 56 ), middle );
                break;
            }

            case KIND::FOLDER:
            case KIND::PROJECT:
            {
                // La casilla sale en el sitio del icono: solo estorba mientras no se eligen varios.
                if( row.kind == KIND::FOLDER || ( !hover && m_selected.empty() ) )
                {
                    picture( BITMAPS::small_folder, FromDIP( 8 ), middle, FromDIP( 16 ) );

                    // La «S»: dentro hay un solo proyecto.
                    if( row.kind == KIND::PROJECT )
                    {
                        const double d = FromDIP( 11 ), x = FromDIP( 16 ), top2 = middle - FromDIP( 1 );
                        wxFont       tiny = theme.BoldFont();
                        tiny.SetPixelSize( wxSize( 0, FromDIP( 9 ) ) );
                        gc->SetPen( wxPen( theme.Bg0(), FromDIP( 1 ) ) );
                        gc->SetBrush( wxBrush( theme.Accent() ) );
                        gc->DrawEllipse( x, top2, d, d );
                        gc->SetFont( tiny, theme.OnAccent() );
                        double w = 0, tall = 0;
                        gc->GetTextExtent( wxS( "S" ), &w, &tall );
                        gc->DrawText( wxS( "S" ), x + ( d - w ) / 2, top2 + ( d - tall ) / 2 );
                    }
                }
                else
                {
                    const int            box = FromDIP( 14 );
                    const wxRect2DDouble at( FromDIP( 9 ), middle - box / 2.0, box, box );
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

                const auto        at = columns();
                const std::string cells[] = { row.text, row.detail, row.count, row.place };

                for( int c = NAME; c < COLUMNS; ++c )
                {
                    if( at[c] < 0 )
                        continue;

                    int end = c + 1;

                    while( at[end] < 0 )
                        ++end;

                    const int from = c == NAME ? FromDIP( 30 ) : at[c];
                    text( cells[c], c != NAME ? theme.SmallFont() : row.current ? theme.BoldFont() : theme.Font(),
                          c == NAME ? theme.Text() : theme.Muted(), from, at[end] - from - FromDIP( 8 ), middle,
                          c == FOLDERS );
                }

                break;
            }

            case KIND::TITLE:
            {
                const int left = FromDIP( 14 );
                const int used = text( row.detail, theme.SmallFont(), theme.Dim(), right - FromDIP( 130 ),
                                       FromDIP( 130 ), middle, true );
                text( row.text, theme.BoldFont(), theme.Text(), left, right - used - left - FromDIP( 8 ), middle );
                break;
            }

            case KIND::SHEET:
            case KIND::BOARD:
            {
                const int x = FromDIP( 48 + 16 * std::min( row.depth, 5 ) );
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
                const int left = FromDIP( row.depth ? 48 : 14 );
                text( row.text, theme.SmallFont(), theme.Dim(), left, right - left, middle );
            }
            }
        }

        if( m_head )
        {
            static const char* titles[] = { "Nombre", "Modificado", "Proyectos", "Ubicación" };
            const auto         at = columns();
            const double       middle = head() / 2.0;
            gc->SetPen( *wxTRANSPARENT_PEN );
            gc->SetBrush( wxBrush( theme.Bg0() ) );
            gc->DrawRectangle( 0, 0, size.x, head() );

            for( int c = NAME; c < COLUMNS; ++c )
            {
                if( at[c] < 0 )
                    continue;

                int end = c + 1;

                while( at[end] < 0 )
                    ++end;

                if( c == m_headHover )
                {
                    gc->SetPen( *wxTRANSPARENT_PEN );
                    gc->SetBrush( wxBrush( theme.Bg2() ) );
                    gc->DrawRectangle( at[c] - FromDIP( 6 ), 0, at[end] - at[c], head() - 1 );
                }

                const int used = text( U( T( titles[c] ) ), theme.SmallFont(), theme.Muted(), at[c],
                                       at[end] - at[c] - FromDIP( 8 ), middle, c == FOLDERS );

                if( c == m_sort )
                {
                    const double s = FromDIP( 9 );
                    const double x = c == FOLDERS ? at[end] - FromDIP( 8 ) - used - s - FromDIP( 3 )
                                                  : at[c] + used + FromDIP( 5 );
                    gc->PushState();
                    gc->Translate( x + s / 2, middle );

                    if( !m_down )
                        gc->Rotate( M_PI );

                    DrawIcon( gc.get(), ICON::CHEVRON_DOWN, wxRect2DDouble( -s / 2, -s / 2, s, s ), theme.Muted() );
                    gc->PopState();
                }

                if( c != NAME )
                {
                    gc->SetPen( *wxTRANSPARENT_PEN );
                    gc->SetBrush( wxBrush( theme.Bg3() ) );
                    gc->DrawRectangle( at[c] - FromDIP( 7 ), FromDIP( 5 ), 1, head() - FromDIP( 10 ) );
                }
            }

            gc->SetPen( *wxTRANSPARENT_PEN );
            gc->SetBrush( wxBrush( theme.Bg3() ) );
            gc->DrawRectangle( 0, head() - 1, size.x, 1 );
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
    bool                     m_head = false;        ///< con columnas: hay proyectos
    int                      m_headHover = -1;
    int                      m_sort = DATE;
    bool                     m_down = true;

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

    m_back = new FLAT_BUTTON( this, wxID_ANY, T( "‹  Proyectos" ), FLAT_BUTTON::KIND::GHOST );
    m_back->SetToolTip( T( "Volver a todos los proyectos" ) );
    head->Add( m_back, 0, wxALIGN_CENTER_VERTICAL );
    m_search = new TEXT_BOX( this, T( "Buscar…" ), false );
    m_search->SetToolTip( T( "Buscar por nombre" ) );
    head->Add( m_search, 1, wxALIGN_CENTER_VERTICAL );

    m_new = new FLAT_BUTTON( this, wxID_ANY, T( "Nuevo" ), FLAT_BUTTON::KIND::PRIMARY );
    m_new->SetToolTip( T( "Crear un proyecto desde cero" ) );
    head->Add( m_new, 0, wxALIGN_CENTER_VERTICAL | wxLEFT, FromDIP( 6 ) );

    FLAT_BUTTON* more = new FLAT_BUTTON( this, wxID_ANY, T( "···" ), FLAT_BUTTON::KIND::GHOST );
    more->SetToolTip( T( "Más opciones" ) );
    m_gap = head->AddStretchSpacer( 1 );
    head->Add( more, 0, wxALIGN_CENTER_VERTICAL | wxLEFT, FromDIP( 2 ) );
    top->Add( head, 0, wxEXPAND | wxALL, FromDIP( 6 ) );

    // Dentro de una carpeta: cuál es y cómo se vuelve.
    wxBoxSizer* path = new wxBoxSizer( wxHORIZONTAL );
    m_up = new FLAT_BUTTON( this, wxID_ANY, T( "‹" ), FLAT_BUTTON::KIND::GHOST );
    m_up->SetFont( THEME::Get().BoldFont().Scaled( 1.6f ) );
    m_up->SetSquare( FromDIP( 28 ) );
    m_up->SetToolTip( T( "Volver" ) );
    path->Add( m_up, 0, wxALIGN_CENTER_VERTICAL );
    m_here = new wxStaticText( this, wxID_ANY, wxEmptyString, wxDefaultPosition, wxDefaultSize, wxST_ELLIPSIZE_END );
    m_here->SetFont( THEME::Get().BoldFont() );
    m_here->SetForegroundColour( THEME::Get().Text() );
    m_here->SetMinSize( wxSize( FromDIP( 40 ), -1 ) );
    path->Add( m_here, 1, wxALIGN_CENTER_VERTICAL | wxLEFT, FromDIP( 4 ) );
    top->Add( path, 0, wxEXPAND | wxLEFT | wxRIGHT | wxBOTTOM, FromDIP( 6 ) );

    m_list = new PROJECT_LIST( this );
    top->Add( m_list, 1, wxEXPAND );

    m_place = new FLAT_BUTTON( this, wxID_ANY, T( "Añadir una carpeta" ), FLAT_BUTTON::KIND::SECONDARY );
    m_place->SetToolTip( T( "Una carpeta con proyectos, o la de uno solo. No mueve ningún archivo" ) );
    top->Add( m_place, 0, wxEXPAND | wxALL, FromDIP( 8 ) );

    m_add = new FLAT_BUTTON( this, wxID_ANY, T( "Nueva carpeta" ), FLAT_BUTTON::KIND::SECONDARY );
    m_add->SetToolTip( T( "Otra parte de este proyecto, con su PCB y sus esquemáticos: por ejemplo, el control de un dron" ) );
    top->Add( m_add, 0, wxEXPAND | wxLEFT | wxRIGHT | wxTOP, FromDIP( 8 ) );

    m_bring = new FLAT_BUTTON( this, wxID_ANY, T( "Traer un bloque de otro proyecto" ),
                               FLAT_BUTTON::KIND::SECONDARY );
    m_bring->SetToolTip( T( "Copia a este esquema un circuito que ya hiciste, por ejemplo un buck" ) );
    top->Add( m_bring, 0, wxEXPAND | wxALL, FromDIP( 8 ) );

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
    m_up->Bind( wxEVT_BUTTON, [this]( wxCommandEvent& ) { m_list->OnBack(); } );
    m_place->Bind( wxEVT_BUTTON, [this]( wxCommandEvent& ) { addFolder(); } );
    more->Bind( wxEVT_BUTTON, [this]( wxCommandEvent& ) { moreMenu(); } );
    m_barJoin->Bind( wxEVT_BUTTON,
                     [this]( wxCommandEvent& )
                     {
                         if( const auto paths = m_list->Selected(); paths.size() > 1 )
                             join( paths.front(), paths );
                     } );
    m_add->Bind( wxEVT_BUTTON, [this]( wxCommandEvent& ) { addBoard(); } );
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
    m_list->OnSort = [this]( int aColumn )
    {
        // Otra columna empieza por donde se suele mirar: los nombres de la A a la Z y lo último, primero.
        m_down = aColumn == m_sort ? !m_down : aColumn == PROJECT_LIST::DATE || aColumn == PROJECT_LIST::FOLDERS;
        m_sort = aColumn;
        m_list->SetSort( m_sort, m_down );
        rebuild();
    };
    m_sort = PROJECT_LIST::DATE;
    m_list->OnBack = [this]()
    {
        if( m_view != VIEW::HOME )
            go( m_view == VIEW::BLOCKS ? VIEW::PROJECT : VIEW::HOME );
        else if( !m_dir.empty() )
            enter( listed( m_dir ) ? std::string() : U( wxPathOnly( Folder( m_dir ) ) ) );
    };
    m_back->Bind( wxEVT_BUTTON, [this]( wxCommandEvent& ) { m_list->OnBack(); } );
    m_bring->Bind( wxEVT_BUTTON, [this]( wxCommandEvent& ) { go( VIEW::BLOCKS ); } );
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

                       if( alive && e.GetActive() && m_view == VIEW::PROJECT && m_waiting == 0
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

        if( m_view == VIEW::PROJECT && project && m_files.is_object()
                && Same( project->path, Text( m_files, "head" ) ) )
        {
            rebuild();
            loadFiles();
            return;
        }

        m_files = nlohmann::json();

        if( m_loaded )
            go( now.empty() ? VIEW::HOME : VIEW::PROJECT );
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

    m_back->SetLabel( aView == VIEW::BLOCKS ? T( "‹" )
                      : m_dir.empty()       ? T( "‹  Carpetas" )
                                            : T( "‹  " ) + wxFileName( Folder( m_dir ) ).GetFullName() );
    m_back->Show( aView != VIEW::HOME );
    m_up->Show( aView == VIEW::HOME && !m_dir.empty() );
    m_here->Show( aView == VIEW::HOME && !m_dir.empty() );
    m_here->SetLabel( wxFileName( Folder( m_dir ) ).GetFullName() );
    m_here->SetToolTip( W( m_dir ) );
    m_place->Show( aView == VIEW::HOME && m_dir.empty() );
    m_search->Show( aView != VIEW::PROJECT );
    m_new->Show( aView == VIEW::HOME );
    m_gap->Show( aView == VIEW::PROJECT );
    m_add->Show( aView == VIEW::PROJECT );
    m_bring->Show( aView == VIEW::PROJECT );
    m_search->SetValue( wxEmptyString );
    m_list->ClearSelection();
    Layout();
    rebuild();

    if( aView == VIEW::PROJECT )
        loadFiles();
    else if( aView == VIEW::BLOCKS )
        search();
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

    const bool first = !m_loaded;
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
    m_note.clear();

    // Al arrancar se sigue en la carpeta de la última vez; la primera, en la de KiCad.
    std::string at = first ? Text( aEvent, "last" ) : m_dir;

    if( first && at.empty() && m_places.size() == 1 && !IsProject( m_places[0] ) )
        at = m_places[0];

    if( !wxFileName::DirExists( W( at ) )
            || std::none_of( m_places.begin(), m_places.end(), [&]( const std::string& p ) { return Inside( at, p ); } ) )
    {
        at.clear();
    }

    if( at != m_dir )
    {
        m_dir = at;

        if( m_view != VIEW::BLOCKS )
            go( m_view );
    }

    rebuild();
}


bool PROJECTS_PANEL::listed( const std::string& aPath ) const
{
    return std::any_of( m_places.begin(), m_places.end(),
                        [&]( const std::string& p ) { return Comparable( Folder( p ) ) == Comparable( Folder( aPath ) ); } );
}


void PROJECTS_PANEL::enter( const std::string& aFolder )
{
    m_dir = aFolder;
    go( VIEW::HOME );
    ask( { { "action", "enter" }, { "paths", { aFolder } } }, [this]( const json& aEvent ) { take( aEvent ); } );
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

    if( m_view == VIEW::PROJECT )
        rowsProject( rows );
    else if( m_view == VIEW::BLOCKS )
        rowsBlocks( rows );
    else
        rowsHome( rows, Bare( U( m_search->GetValue().Strip( wxString::both ) ) ) );

    m_list->SetRows( std::move( rows ) );
}


void PROJECTS_PANEL::rowsHome( std::vector<PROJECT_ROW>& aRows, const wxString& aTyped )
{
    const PROJECT* current = find( openProject() );
    const size_t   before = aRows.size();

    auto addProject = [&]( const PROJECT& aProject )
    {
        PROJECT_ROW row;
        row.kind = KIND::PROJECT;
        row.text = aProject.name;
        row.path = aProject.path;
        row.current = &aProject == current;

        row.changed = aProject.changed;
        row.listed = listed( aProject.folder ) || listed( aProject.path );

        // Si la carpeta se llama igual que el proyecto, dice más la de encima.
        wxFileName folder = wxFileName::DirName( W( aProject.folder ) );

        if( folder.GetDirCount() > 1 && folder.GetDirs().Last().IsSameAs( W( aProject.name ), false ) )
            folder.RemoveLastDir();

        row.detail = U( FullDate( aProject.changed ) );
        row.place = U( folder.GetDirCount() ? folder.GetDirs().Last() : folder.GetVolume() );

        aRows.push_back( row );
    };

    auto note = [&]( const wxString& aText )
    {
        PROJECT_ROW row;
        row.text = U( aText );
        aRows.push_back( row );
    };

    auto addFolderRow = [&]( const std::string& aPath, const std::vector<const PROJECT*>& aInside )
    {
        PROJECT_ROW      row;
        const wxFileName folder( Folder( aPath ) );
        row.kind = KIND::FOLDER;
        row.path = aPath;
        row.text = U( folder.GetFullName().IsEmpty() ? W( aPath ) : folder.GetFullName() );
        row.place = U( wxFileName( folder.GetPath() ).GetFullName() );
        row.count = std::to_string( aInside.size() );
        row.listed = listed( aPath );

        for( const PROJECT* project : aInside )
            row.changed = std::max( row.changed, project->changed );

        row.detail = U( FullDate( row.changed ) );
        aRows.push_back( row );
    };

    auto sort = [&]()
    {
        auto many = []( const PROJECT_ROW& r ) { return r.kind == KIND::FOLDER ? std::atoi( r.count.c_str() ) : 1; };

        auto less = [&]( const PROJECT_ROW& a, const PROJECT_ROW& b )
        {
            switch( m_sort )
            {
            case PROJECT_LIST::DATE:    return a.changed < b.changed;
            case PROJECT_LIST::FOLDERS: return many( a ) < many( b );
            case PROJECT_LIST::PLACE:   return W( a.place ).CmpNoCase( W( b.place ) ) < 0;
            default:                    return wxCmpNaturalGeneric( W( a.text ).Lower(), W( b.text ).Lower() ) < 0;
            }
        };

        std::stable_sort( aRows.begin() + before, aRows.end(),
                          [&]( const PROJECT_ROW& a, const PROJECT_ROW& b )
                          {
                              // Las carpetas, antes que los proyectos sueltos.
                              if( a.kind != b.kind )
                                  return a.kind == KIND::FOLDER;

                              return m_down ? less( b, a ) : less( a, b );
                          } );
    };

    auto within = [&]( const PROJECT& aProject, const std::string& aPlace )
    { return IsProject( aPlace ) ? Same( aProject.path, aPlace ) : Inside( aProject.folder, aPlace ); };

    if( !aTyped.IsEmpty() )
    {
        for( const PROJECT& project : m_projects )
        {
            // Dentro de una carpeta se busca en ella; en la lista, en todas.
            if( !m_dir.empty() ? !within( project, m_dir )
                               : std::none_of( m_places.begin(), m_places.end(),
                                               [&]( const std::string& p ) { return within( project, p ); } ) )
            {
                continue;
            }

            std::string all = project.name;

            for( const std::string& board : project.boards )
                all += " " + board;

            if( Bare( all ).Contains( aTyped ) )
                addProject( project );
        }

        if( aRows.size() == before )
            note( T( "Ningún proyecto se llama así." ) );
        else
            sort();

        return;
    }

    // Una carpeta con un solo proyecto es ese proyecto; con más, se entra en ella.
    std::map<std::string, std::vector<const PROJECT*>> groups;

    for( const PROJECT& project : m_projects )
    {
        if( m_dir.empty() )
        {
            for( const std::string& place : m_places )
            {
                if( within( project, place ) )
                    groups[place].push_back( &project );
            }
        }
        else if( within( project, m_dir ) )
        {
            const wxString home = Folder( m_dir ), folder = Folder( project.folder );

            if( folder.length() == home.length() )
                addProject( project );
            else
                groups[U( home + wxFILE_SEP_PATH
                          + folder.Mid( home.length() ).AfterFirst( wxFILE_SEP_PATH ).BeforeFirst( wxFILE_SEP_PATH ) )]
                        .push_back( &project );
        }
    }

    if( m_dir.empty() )
    {
        for( const std::string& place : m_places )
            groups.try_emplace( place );
    }

    for( const auto& [folder, inside] : groups )
    {
        // La de proyectos de KiCad es siempre una carpeta, aunque hoy tenga uno.
        if( inside.size() == 1 && ( !m_dir.empty() || IsProject( folder ) || Same( inside[0]->folder, folder ) )
                && !Same( folder, m_root ) )
        {
            addProject( *inside[0] );
        }
        else if( !IsProject( folder ) )
        {
            addFolderRow( folder, inside );
        }
    }

    sort();

    if( m_loaded && aRows.size() == before )
        note( m_dir.empty() ? T( "Añade una carpeta con tus proyectos." ) : T( "Esta carpeta todavía no tiene proyectos." ) );
}


void PROJECTS_PANEL::rowsProject( std::vector<PROJECT_ROW>& aRows )
{
    const PROJECT* project = find( m_lastOpen );
    const json     parts = m_files.is_object() ? m_files.value( "parts", json::array() ) : json::array();
    PROJECT_ROW    title;
    title.kind = KIND::TITLE;
    title.path = m_lastOpen;
    title.text = m_files.is_object() ? Text( m_files, "name" )
                 : project           ? project->name
                                     : U( wxFileName( W( m_lastOpen ) ).GetName() );
    title.detail = project ? U( When( project->changed ) ) : std::string();

    if( parts.size() > 1 )
        title.detail = U( wxString::Format( T( "%zu carpetas · " ), parts.size() ) ) + title.detail;

    aRows.push_back( title );

    auto note = [&]( const wxString& aText )
    {
        PROJECT_ROW none;
        none.text = U( aText );
        none.depth = m_files.is_object() ? 1 : 0;       // dentro de su carpeta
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
            row.depth = depth;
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
        PROJECT_ROW row;
        row.kind = KIND::PART;
        row.path = Text( part, "path" );
        row.text = Text( part, "name" );
        row.open = RememberedOpen( foldKey( row ), true );
        row.current = parts.size() == 1;
        row.detail = parts.size() > 1 && Same( row.path, m_lastOpen ) ? U( T( "abierta" ) ) : std::string();
        aRows.push_back( row );

        if( !row.open )
            continue;

        // Los iconos ya dicen qué es cada cosa: la PCB arriba y los esquemáticos debajo.
        add( part, "boards", KIND::BOARD );

        if( part.value( "boards", json::array() ).empty() )
            note( T( "Todavía no tiene PCB." ) );

        add( part, "sheets", KIND::SHEET );

        if( part.value( "sheets", json::array() ).empty() )
            note( T( "Todavía no tiene esquemáticos." ) );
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
    case KIND::PART:    toggle( aRow );                         break;
    case KIND::FOLDER:  enter( aRow.path );                     break;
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

    // Si cambia el abierto, la vista cambia sola.
    if( hands( { { "op", "project_open" }, { "project", aPath } } ) && Same( aPath, m_lastOpen ) )
        go( VIEW::PROJECT );
}


void PROJECTS_PANEL::create()
{
    WX_TEXT_ENTRY_DIALOG dlg( m_frame, T( "Nombre del proyecto:" ), T( "Proyecto nuevo" ) );

    if( dlg.ShowModal() != wxID_OK || dlg.GetValue().Strip( wxString::both ).IsEmpty() )
        return;

    m_note.clear();

    // En la carpeta que se está viendo.
    if( hands( { { "op", "project_create" }, { "name", U( dlg.GetValue() ) }, { "folder", m_dir } } ) )
        refresh();
}


void PROJECTS_PANEL::addBoard()
{
    const PROJECT* project = find( m_lastOpen );

    if( !project )
        return;

    const std::string into = project->path;
    WX_TEXT_ENTRY_DIALOG dlg( m_frame, T( "Nombre de la carpeta:" ), T( "Nueva carpeta en " ) + W( project->name ) );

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

             if( m_view == VIEW::PROJECT )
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
             else if( m_view == VIEW::PROJECT )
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

        if( row.current )       // la única: borrarla sería borrar el proyecto
        {
            menu.Show( this );
            return;
        }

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
        menu.Add( T( "Abrir" ), [this, row]() { activate( row ); } );
        menu.Add( T( "Ver en Windows" ), [row]() { wxLaunchDefaultApplication( W( row.path ) ); } );
        menu.Line();

        if( row.listed )
            menu.Add( T( "Quitar de la lista" ), [this, row]() { listFolder( row.path, false ); } );
        else
            menu.Add( T( "Ponerla en la lista de carpetas" ), [this, row]() { listFolder( row.path, true ); } );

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

        if( row.kind == KIND::PROJECT )
            menu.Add( T( "Abrir" ), [this, path]() { openPath( path ); } );

        menu.Add( T( "Cambiar el nombre…" ), [this, path]() { rename( path ); } );
        if( row.kind == KIND::TITLE )
            menu.Add( T( "Nueva carpeta…" ), [this]() { addBoard(); } );

        menu.Add( T( "Duplicar…" ), [this, path]() { duplicate( path ); } );
        menu.Add( T( "Abrir la carpeta" ),
                  [path]() { wxLaunchDefaultApplication( wxPathOnly( W( path ) ) ); } );

        // Se guardó por su carpeta o, si estaba suelto entre otras cosas, por su archivo.
        for( const std::string& place : m_places )
        {
            if( row.kind == KIND::PROJECT && m_dir.empty() && !Same( place, m_root )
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

    if( row.kind == KIND::TITLE )
    {
        menu.Line();
        menu.Add( T( "Ver todos los archivos" ), [this]() { showFiles( !filesShown() ); }, true,
                  filesShown() ? 1 : 0 );
    }

    menu.Show( this );
}


void PROJECTS_PANEL::moreMenu()
{
    if( m_view != VIEW::HOME )
    {
        PROJECT_ROW row;
        row.kind = KIND::TITLE;
        row.path = m_lastOpen;
        contextMenu( &row );
        return;
    }

    ACTIONS_MENU menu;
    menu.Add( T( "Añadir una carpeta…" ), [this]() { addFolder(); } );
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
