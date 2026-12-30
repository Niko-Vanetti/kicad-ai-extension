/*
 * KiCad AI - paneles nativos de IA para KiCad
 * Copyright (C) 2026 Niko Vanetti y colaboradores
 * SPDX-License-Identifier: GPL-3.0-or-later
 */

#include "ai_opening.h"

#include "ai_dock_theme.h"
#include "ai_welcome.h"

#include <wx/aui/framemanager.h>
#include <wx/frame.h>
#include <wx/menu.h>
#include <wx/statusbr.h>
#include <wx/toplevel.h>
#include <wx/window.h>

#ifdef __WXMSW__

#include <algorithm>
#include <atomic>
#include <chrono>
#include <cmath>
#include <map>
#include <string>
#include <thread>
#include <vector>

#include <wx/msw/wrapwin.h>
#include <dwmapi.h>
#include <objidl.h>

namespace Gdiplus
{
using std::max;
using std::min;
}

#include <gdiplus.h>

namespace AI_DOCK
{

namespace
{

/// Un trazo del dibujo, en una hoja de 200 × 110; se dibuja entre from y to, de 0 a 1.
struct STROKE
{
    std::vector<Gdiplus::PointF> points;
    float                        from;
    float                        to;
    bool                         strong = false;    ///< con el color de acento
    float                        width = 2.0f;
};


struct DOT
{
    float x, y, r;
    float at;       ///< cuándo aparece
};


struct ART
{
    std::vector<STROKE> strokes;
    std::vector<DOT>    dots;
    std::vector<size_t> flow;       ///< los trazos por donde corre la luz al acabar
};


ART Schematic()
{
    ART art;
    art.strokes = {
        { { { 14, 24 }, { 58, 24 } }, 0.00f, 0.12f },
        { { { 58, 24 }, { 61, 18 }, { 67, 30 }, { 73, 18 }, { 79, 30 }, { 85, 18 }, { 88, 24 } }, 0.12f, 0.26f, true },
        { { { 88, 24 }, { 130, 24 }, { 130, 42 } }, 0.26f, 0.38f },
        { { { 121, 42 }, { 139, 42 }, { 130, 56 }, { 121, 42 } }, 0.38f, 0.50f, true },
        { { { 121, 56 }, { 139, 56 } }, 0.50f, 0.54f, true },
        { { { 130, 56 }, { 130, 88 } }, 0.54f, 0.62f },
        { { { 121, 88 }, { 139, 88 } }, 0.62f, 0.66f },
        { { { 125, 92 }, { 135, 92 } }, 0.66f, 0.69f },
        { { { 128, 96 }, { 132, 96 } }, 0.69f, 0.71f },
        { { { 26, 48 }, { 78, 48 }, { 78, 96 }, { 26, 96 }, { 26, 48 } }, 0.18f, 0.44f, true },
        { { { 14, 60 }, { 26, 60 } }, 0.44f, 0.49f },
        { { { 14, 72 }, { 26, 72 } }, 0.47f, 0.52f },
        { { { 14, 84 }, { 26, 84 } }, 0.50f, 0.55f },
        { { { 78, 60 }, { 104, 60 }, { 104, 24 } }, 0.52f, 0.68f },
        { { { 130, 24 }, { 172, 24 }, { 172, 52 } }, 0.40f, 0.56f },
        { { { 162, 52 }, { 182, 52 } }, 0.56f, 0.61f, true },
        { { { 162, 58 }, { 182, 58 } }, 0.61f, 0.66f, true },
        { { { 172, 58 }, { 172, 88 } }, 0.66f, 0.74f },
        { { { 163, 88 }, { 181, 88 } }, 0.74f, 0.78f },
        { { { 167, 92 }, { 177, 92 } }, 0.78f, 0.81f },
        { { { 170, 96 }, { 174, 96 } }, 0.81f, 0.83f },
    };
    art.dots = { { 104, 24, 2.6f, 0.70f }, { 130, 24, 2.6f, 0.44f } };
    art.flow = { 0, 1, 2, 5 };
    return art;
}


ART Board()
{
    ART art;
    art.strokes = {
        { { { 8, 6 }, { 192, 6 }, { 192, 104 }, { 8, 104 }, { 8, 6 } }, 0.00f, 0.26f, false, 1.6f },
        { { { 80, 34 }, { 120, 34 }, { 120, 76 }, { 80, 76 }, { 80, 34 } }, 0.20f, 0.40f, true },
        { { { 80, 42 }, { 62, 42 }, { 44, 24 }, { 22, 24 } }, 0.38f, 0.58f, false, 3.0f },
        { { { 80, 50 }, { 56, 50 }, { 44, 38 }, { 22, 38 } }, 0.42f, 0.62f },
        { { { 80, 60 }, { 54, 60 }, { 42, 72 }, { 22, 72 } }, 0.46f, 0.66f },
        { { { 80, 68 }, { 64, 68 }, { 46, 86 }, { 22, 86 } }, 0.50f, 0.70f, false, 3.0f },
        { { { 120, 42 }, { 140, 42 }, { 158, 24 }, { 178, 24 } }, 0.54f, 0.74f },
        { { { 120, 50 }, { 148, 50 }, { 154, 56 }, { 178, 56 } }, 0.58f, 0.78f, false, 3.0f },
        { { { 120, 66 }, { 138, 66 }, { 158, 86 }, { 178, 86 } }, 0.62f, 0.82f },
        { { { 100, 34 }, { 100, 18 } }, 0.70f, 0.80f },
        { { { 100, 76 }, { 100, 92 } }, 0.74f, 0.84f },
    };

    for( size_t i = 2; i < art.strokes.size(); ++i )
    {
        const Gdiplus::PointF end = art.strokes[i].points.back();
        art.dots.push_back( { end.X, end.Y, 4.0f, art.strokes[i].to } );
        art.flow.push_back( i );
    }

    return art;
}


float Length( const std::vector<Gdiplus::PointF>& aPoints )
{
    float out = 0;

    for( size_t i = 1; i < aPoints.size(); ++i )
        out += std::hypot( aPoints[i].X - aPoints[i - 1].X, aPoints[i].Y - aPoints[i - 1].Y );

    return out;
}


/// El principio del trazo, hasta aShare de su largo.
std::vector<Gdiplus::PointF> Part( const std::vector<Gdiplus::PointF>& aPoints, float aShare )
{
    std::vector<Gdiplus::PointF> out{ aPoints.front() };
    float                        left = Length( aPoints ) * aShare;

    for( size_t i = 1; i < aPoints.size() && left > 0; ++i )
    {
        const Gdiplus::PointF a = aPoints[i - 1], b = aPoints[i];
        const float           step = std::hypot( b.X - a.X, b.Y - a.Y );
        const float           k = std::min( 1.0f, left / step );
        out.push_back( Gdiplus::PointF( a.X + ( b.X - a.X ) * k, a.Y + ( b.Y - a.Y ) * k ) );
        left -= step;
    }

    return out;
}

} // namespace


struct OPENING::SHOW
{
    std::atomic<bool> stop{ false };
    std::thread       thread;
    HWND              above = nullptr;      ///< se pone justo detrás de esta: encima de KiCad y de nada más
    int               x = 0, y = 0;
    double            scale = 1;
    bool              board = false;
    std::wstring      name;
    std::wstring      font;
    COLORREF          back = 0, line = 0, wire = 0, accent = 0, text = 0;

    static constexpr int W = 340, H = 232;

    static Gdiplus::Color Tone( COLORREF aColour, float aAlpha = 1.0f )
    {
        return Gdiplus::Color( static_cast<BYTE>( 255 * std::clamp( aAlpha, 0.0f, 1.0f ) ), GetRValue( aColour ),
                               GetGValue( aColour ), GetBValue( aColour ) );
    }

    void paint( Gdiplus::Graphics& aGc, const ART& aArt, double aSeconds )
    {
        using namespace Gdiplus;
        aGc.Clear( Color( 0, 0, 0, 0 ) );
        aGc.ResetTransform();
        aGc.ScaleTransform( static_cast<REAL>( scale ), static_cast<REAL>( scale ) );
        aGc.SetSmoothingMode( SmoothingModeAntiAlias );
        aGc.SetTextRenderingHint( TextRenderingHintAntiAlias );

        const REAL   r = 24;
        GraphicsPath card;
        card.AddArc( 0.5f, 0.5f, r, r, 180, 90 );
        card.AddArc( W - r - 0.5f, 0.5f, r, r, 270, 90 );
        card.AddArc( W - r - 0.5f, H - r - 0.5f, r, r, 0, 90 );
        card.AddArc( 0.5f, H - r - 0.5f, r, r, 90, 90 );
        card.CloseFigure();
        SolidBrush back_( Tone( back ) );
        Pen        edge( Tone( line ), 1 );
        aGc.FillPath( &back_, &card );
        aGc.DrawPath( &edge, &card );

        const GraphicsState state = aGc.Save();
        aGc.TranslateTransform( 40, 26 );
        aGc.ScaleTransform( 1.3f, 1.3f );

        // Se traza una vez y luego corre la luz por él hasta que el editor esté listo.
        const float drawn = static_cast<float>( std::min( aSeconds / 1.5, 1.0 ) );

        for( const STROKE& stroke : aArt.strokes )
        {
            const float share = std::clamp( ( drawn - stroke.from ) / ( stroke.to - stroke.from ), 0.0f, 1.0f );

            if( share <= 0 )
                continue;

            const std::vector<PointF> points = Part( stroke.points, share );
            Pen                       pen( Tone( stroke.strong ? accent : wire ), stroke.width );
            pen.SetLineJoin( LineJoinRound );
            pen.SetStartCap( LineCapRound );
            pen.SetEndCap( LineCapRound );

            if( points.size() > 1 )
                aGc.DrawLines( &pen, points.data(), static_cast<INT>( points.size() ) );
        }

        for( const DOT& dot : aArt.dots )
        {
            const float grow = std::clamp( ( drawn - dot.at ) / 0.08f, 0.0f, 1.0f ), size = dot.r * grow;
            SolidBrush  fill( Tone( wire ) );
            aGc.FillEllipse( &fill, dot.x - size, dot.y - size, 2 * size, 2 * size );

            if( board && size > 1.5f )
            {
                SolidBrush hole( Tone( back ) );
                aGc.FillEllipse( &hole, dot.x - 1.5f, dot.y - 1.5f, 3.0f, 3.0f );
            }
        }

        if( aSeconds > 1.5 )
        {
            const double beat = ( aSeconds - 1.5 ) / 1.3;

            for( size_t i = 0; i < aArt.flow.size(); ++i )
            {
                // En el esquema la corriente va de un trazo al siguiente; en la placa sale por todas las pistas.
                const double                 count = static_cast<double>( aArt.flow.size() );
                const double                 t = board ? std::fmod( beat + i * 0.13, 1.0 ) : std::fmod( beat, 1.0 ) * count - i;
                const std::vector<PointF>&   points = aArt.strokes[aArt.flow[i]].points;

                if( t < 0 || t > 1 )
                    continue;

                const PointF at = Part( points, static_cast<float>( std::max( t, 0.001 ) ) ).back();
                SolidBrush   halo( Tone( accent, 0.30f ) ), core( Tone( text ) );
                aGc.FillEllipse( &halo, at.X - 5, at.Y - 5, 10.0f, 10.0f );
                aGc.FillEllipse( &core, at.X - 2, at.Y - 2, 4.0f, 4.0f );
            }
        }

        aGc.Restore( state );

        FontFamily   family( font.c_str() );
        Font         face( family.IsAvailable() ? &family : FontFamily::GenericSansSerif(), 14, FontStyleRegular, UnitPixel );
        StringFormat middle;
        middle.SetAlignment( StringAlignmentCenter );
        middle.SetTrimming( StringTrimmingEllipsisCharacter );
        middle.SetFormatFlags( StringFormatFlagsNoWrap );
        SolidBrush ink( Tone( text ) );
        aGc.DrawString( name.c_str(), -1, &face, RectF( 20, H - 42.0f, W - 40.0f, 24 ), &middle, &ink );
    }

    void run()
    {
        ULONG_PTR                    token = 0;
        Gdiplus::GdiplusStartupInput input;

        if( Gdiplus::GdiplusStartup( &token, &input, nullptr ) != Gdiplus::Ok )
            return;

        const int w = static_cast<int>( W * scale ), h = static_cast<int>( H * scale );
        HWND      window = CreateWindowExW( WS_EX_LAYERED | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE | WS_EX_TRANSPARENT, L"STATIC", L"",
                                            WS_POPUP, x - w / 2, y - h / 2, w, h, nullptr, nullptr, GetModuleHandleW( nullptr ), nullptr );
        HDC       screen = GetDC( nullptr ), memory = CreateCompatibleDC( screen );
        BITMAPINFO info{};
        info.bmiHeader.biSize = sizeof( info.bmiHeader );
        info.bmiHeader.biWidth = w;
        info.bmiHeader.biHeight = -h;
        info.bmiHeader.biPlanes = 1;
        info.bmiHeader.biBitCount = 32;
        void*   bits = nullptr;
        HBITMAP sheet = CreateDIBSection( screen, &info, DIB_RGB_COLORS, &bits, nullptr, 0 );

        if( window && sheet && bits )
        {
            HGDIOBJ old = SelectObject( memory, sheet );
            {
                const ART         art = board ? Board() : Schematic();
                Gdiplus::Bitmap   bitmap( w, h, w * 4, PixelFormat32bppPARGB, static_cast<BYTE*>( bits ) );
                Gdiplus::Graphics gc( &bitmap );
                const auto        start = std::chrono::steady_clock::now();
                double            alpha = 0;

                SetWindowPos( window, above ? above : HWND_TOP, 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE | SWP_SHOWWINDOW );

                while( !stop || alpha > 0 )
                {
                    alpha = std::clamp( alpha + ( stop ? -0.25 : 0.12 ), 0.0, 1.0 );
                    paint( gc, art, std::chrono::duration<double>( std::chrono::steady_clock::now() - start ).count() );
                    gc.Flush( Gdiplus::FlushIntentionSync );

                    SIZE          size{ w, h };
                    POINT         from{ 0, 0 };
                    BLENDFUNCTION blend{ AC_SRC_OVER, 0, static_cast<BYTE>( 255 * alpha ), AC_SRC_ALPHA };
                    UpdateLayeredWindow( window, screen, nullptr, &size, memory, &from, 0, &blend, ULW_ALPHA );

                    MSG msg;

                    while( PeekMessageW( &msg, nullptr, 0, 0, PM_REMOVE ) )
                        DispatchMessageW( &msg );

                    std::this_thread::sleep_for( std::chrono::milliseconds( 20 ) );
                }
            }
            SelectObject( memory, old );
        }

        if( sheet )
            DeleteObject( sheet );

        DeleteDC( memory );
        ReleaseDC( nullptr, screen );

        if( window )
            DestroyWindow( window );

        Gdiplus::GdiplusShutdown( token );
    }
};


namespace
{
const wchar_t* VEIL_MARK = L"KiCadAiVeil";      // en la propia ventana: cada editor es una biblioteca aparte
}


void Veil( wxTopLevelWindow* aWindow, bool aHide )
{
    const HWND window = static_cast<HWND>( aWindow->GetHandle() );
    const BOOL on = TRUE, hide = aHide;
    DwmSetWindowAttribute( window, DWMWA_TRANSITIONS_FORCEDISABLED, &on, sizeof( on ) );

    if( aHide )
    {
        SetPropW( window, VEIL_MARK, reinterpret_cast<HANDLE>( 1 ) );
    }
    else
    {
        RemovePropW( window, VEIL_MARK );
        RedrawWindow( window, nullptr, nullptr, RDW_INVALIDATE | RDW_ERASE | RDW_ALLCHILDREN | RDW_UPDATENOW );
        DwmFlush();
    }

    DwmSetWindowAttribute( window, DWMWA_CLOAK, &hide, sizeof( hide ) );
}


bool Veiled( const wxWindow* aWindow )
{
    return aWindow && GetPropW( static_cast<HWND>( aWindow->GetHandle() ), VEIL_MARK );
}


void ShowVeiled( wxTopLevelWindow* aWindow )
{
    const HWND     window = static_cast<HWND>( aWindow->GetHandle() );
    const LONG_PTR style = GetWindowLongPtrW( window, GWL_EXSTYLE );
    Veil( aWindow, true );
    SetWindowLongPtrW( window, GWL_EXSTYLE, style | WS_EX_TOOLWINDOW );
    aWindow->ShowWithoutActivating();
}


void Unveil( wxTopLevelWindow* aWindow )
{
    if( !Veiled( aWindow ) )
        return;

    // La barra de tareas solo se entera si la ventana sale de nuevo.
    const HWND window = static_cast<HWND>( aWindow->GetHandle() );
    ShowWindow( window, SW_HIDE );
    SetWindowLongPtrW( window, GWL_EXSTYLE, GetWindowLongPtrW( window, GWL_EXSTYLE ) & ~static_cast<LONG_PTR>( WS_EX_TOOLWINDOW ) );
    ShowWindow( window, SW_SHOWNA );
    Veil( aWindow, false );
}


namespace
{
const wchar_t* NEST_MARK = L"KiCadAiNest";

/// Cómo era la ventana antes de meterla en otra.
struct NEST
{
    LONG_PTR        style = 0;
    LONG_PTR        ex = 0;
    HMENU           menu = nullptr;
    WINDOWPLACEMENT place{};
    wxString        panes;
    bool            status = false;
    wxSize          least;
};

std::map<HWND, NEST> g_nests;
}


bool Nest( wxTopLevelWindow* aWindow, wxWindow* aHost )
{
    const HWND    window = static_cast<HWND>( aWindow->GetHandle() );
    wxAuiManager* panes = wxAuiManager::GetManager( aWindow );

    if( Nested( aWindow ) || !panes )
        return false;

    NEST was;
    was.style = GetWindowLongPtrW( window, GWL_STYLE );
    was.ex = GetWindowLongPtrW( window, GWL_EXSTYLE );
    was.menu = GetMenu( window );
    was.place.length = sizeof( was.place );
    GetWindowPlacement( window, &was.place );
    was.panes = panes->SavePerspective();

    // Escondida de verdad mientras cambia; para wxWidgets sigue abierta.
    ShowWindow( window, SW_HIDE );
    RemovePropW( window, VEIL_MARK );
    const BOOL seen = FALSE;
    DwmSetWindowAttribute( window, DWMWA_CLOAK, &seen, sizeof( seen ) );

    SetMenu( window, nullptr );
    SetWindowLongPtrW( window, GWL_EXSTYLE, was.ex & ~static_cast<LONG_PTR>( WS_EX_TOOLWINDOW | WS_EX_APPWINDOW | WS_EX_WINDOWEDGE ) );
    SetWindowLongPtrW( window, GWL_STYLE,
                       ( was.style & ~static_cast<LONG_PTR>( WS_POPUP | WS_CAPTION | WS_THICKFRAME | WS_SYSMENU | WS_MINIMIZEBOX | WS_MAXIMIZEBOX
                                                             | WS_MAXIMIZE | WS_MINIMIZE | WS_VISIBLE ) ) | WS_CHILD | WS_CLIPSIBLINGS );

    if( !SetParent( window, static_cast<HWND>( aHost->GetHandle() ) ) )
    {
        SetWindowLongPtrW( window, GWL_STYLE, was.style & ~static_cast<LONG_PTR>( WS_VISIBLE ) );
        SetWindowLongPtrW( window, GWL_EXSTYLE, was.ex );
        SetMenu( window, was.menu );
        ShowVeiled( aWindow );
        return false;
    }

    SetPropW( window, NEST_MARK, reinterpret_cast<HANDLE>( 1 ) );

    for( size_t i = 0; i < panes->GetAllPanes().GetCount(); ++i )
    {
        wxAuiPaneInfo& pane = panes->GetAllPanes().Item( i );

        if( pane.name != wxS( "DrawFrame" ) && pane.name != wxS( "RightToolbar" ) )
            pane.Hide();
    }

    if( wxFrame* frame = dynamic_cast<wxFrame*>( aWindow ); frame && frame->GetStatusBar() )
    {
        was.status = frame->GetStatusBar()->IsShown();
        frame->GetStatusBar()->Hide();
    }

    // El mínimo de una ventana suelta no cabe aquí, y sin esto dibuja más ancho de lo que se ve.
    was.least = aWindow->GetMinSize();
    aWindow->SetMinSize( wxSize( 1, 1 ) );
    panes->Update();
    g_nests[window] = was;
    return true;
}


bool Nested( const wxWindow* aWindow )
{
    return aWindow && GetPropW( static_cast<HWND>( aWindow->GetHandle() ), NEST_MARK );
}


void FitNested( wxTopLevelWindow* aWindow, const wxRect& aWhere )
{
    // Por wxWidgets: si estaba maximizada, guarda aquel tamaño y dibujaría para él.
    aWindow->SetSize( aWhere );
    SetWindowPos( static_cast<HWND>( aWindow->GetHandle() ), HWND_TOP, aWhere.x, aWhere.y, aWhere.width, aWhere.height,
                  SWP_NOACTIVATE | SWP_SHOWWINDOW | SWP_FRAMECHANGED );

    if( wxAuiManager* panes = wxAuiManager::GetManager( aWindow ) )
        panes->Update();
}


void Unnest( wxTopLevelWindow* aWindow )
{
    const HWND window = static_cast<HWND>( aWindow->GetHandle() );
    const auto found = g_nests.find( window );

    if( found == g_nests.end() )
        return;

    const NEST was = found->second;
    g_nests.erase( found );
    ShowWindow( window, SW_HIDE );
    RemovePropW( window, NEST_MARK );
    SetParent( window, nullptr );
    aWindow->SetMinSize( was.least );
    SetWindowLongPtrW( window, GWL_STYLE, was.style & ~static_cast<LONG_PTR>( WS_VISIBLE | WS_MAXIMIZE | WS_MINIMIZE ) );
    SetWindowLongPtrW( window, GWL_EXSTYLE, was.ex );

    // KiCad puede haber rehecho sus menús entretanto.
    wxFrame* frame = dynamic_cast<wxFrame*>( aWindow );
    SetMenu( window, frame && frame->GetMenuBar() ? static_cast<HMENU>( frame->GetMenuBar()->GetHMenu() ) : was.menu );
    ShowVeiled( aWindow );
    SetWindowPos( window, nullptr, 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE | SWP_NOZORDER | SWP_NOACTIVATE | SWP_FRAMECHANGED );

    WINDOWPLACEMENT place = was.place;
    place.showCmd = place.showCmd == SW_SHOWMAXIMIZED ? SW_SHOWMAXIMIZED : SW_SHOWNOACTIVATE;
    SetWindowPlacement( window, &place );

    if( frame && frame->GetStatusBar() )
        frame->GetStatusBar()->Show( was.status );

    DrawMenuBar( window );

    if( wxAuiManager* panes = wxAuiManager::GetManager( aWindow ) )
        panes->LoadPerspective( was.panes, true );

    aWindow->SendSizeEvent();
}


struct FADE::SHOW
{
    HWND              over = nullptr;
    HBITMAP           photo = nullptr;
    wxRect            at;
    std::atomic<bool> up{ false };
    std::atomic<bool> leave{ false };

    ~SHOW() { DeleteObject( photo ); }

    /// En su hilo: la ventana principal está cargando y no atiende a nada.
    void run()
    {
        HWND window = CreateWindowExW( WS_EX_LAYERED | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE | WS_EX_TRANSPARENT, L"STATIC", L"",
                                       WS_POPUP, at.x, at.y, at.width, at.height, over, nullptr, GetModuleHandleW( nullptr ), nullptr );
        HDC  screen = GetDC( nullptr ), memory = CreateCompatibleDC( screen );
        HGDIOBJ old = SelectObject( memory, photo );
        POINT   to{ at.x, at.y }, from{ 0, 0 };
        SIZE    size{ at.width, at.height };

        auto show = [&]( double aHow )
        {
            BLENDFUNCTION blend{ AC_SRC_OVER, 0, static_cast<BYTE>( 255 * aHow ), 0 };
            UpdateLayeredWindow( window, screen, &to, &size, memory, &from, 0, &blend, ULW_ALPHA );
        };

        show( 1 );
        ShowWindow( window, SW_SHOWNOACTIVATE );
        DwmFlush();
        up = true;

        using clock = std::chrono::steady_clock;
        const auto        born = clock::now();
        clock::time_point since;
        bool              leaving = false;
        MSG               message;

        for( ;; )
        {
            while( PeekMessageW( &message, nullptr, 0, 0, PM_REMOVE ) )
                DispatchMessageW( &message );

            if( !leaving && ( leave || clock::now() - born > std::chrono::seconds( 10 ) ) )
            {
                leaving = true;
                since = clock::now();
            }

            if( leaving )
            {
                const double t = std::chrono::duration<double>( clock::now() - since ).count() / 0.17;

                if( t >= 1 )
                    break;

                show( ( 1 - t ) * ( 1 - t ) );
            }

            DwmFlush();
        }

        DestroyWindow( window );
        SelectObject( memory, old );
        DeleteDC( memory );
        ReleaseDC( nullptr, screen );
    }
};


FADE::FADE( wxTopLevelWindow* aOver, const wxRect& aWhere, void* aFrom )
{
    const HWND from = aFrom ? static_cast<HWND>( aFrom ) : static_cast<HWND>( aOver->GetHandle() );
    RECT       frame;

    if( aWhere.IsEmpty() || !GetWindowRect( from, &frame ) || !IsWindowVisible( from ) || IsIconic( from ) )
        return;

    // De la propia ventana, no de la pantalla: puede haber otra encima.
    m_show = std::make_shared<SHOW>();
    m_show->over = static_cast<HWND>( aOver->GetHandle() );
    m_show->at = aWhere;
    HDC screen = GetDC( nullptr ), source = GetWindowDC( from ), memory = CreateCompatibleDC( screen );
    m_show->photo = CreateCompatibleBitmap( screen, aWhere.width, aWhere.height );
    HGDIOBJ    old = SelectObject( memory, m_show->photo );
    const BOOL taken = BitBlt( memory, 0, 0, aWhere.width, aWhere.height, source, aWhere.x - frame.left, aWhere.y - frame.top, SRCCOPY );
    SelectObject( memory, old );
    DeleteDC( memory );
    ReleaseDC( from, source );
    ReleaseDC( nullptr, screen );

    if( !taken )
    {
        m_show.reset();
        return;
    }

    std::thread( [show = m_show]() { show->run(); } ).detach();

    for( int i = 0; i < 40 && !m_show->up; ++i )
        std::this_thread::sleep_for( std::chrono::milliseconds( 5 ) );
}


FADE::~FADE()
{
    if( m_show )
        m_show->leave = true;
}


OPENING::OPENING( wxWindow* aOver, bool aBoard, const wxString& aName )
{
    wxTopLevelWindow* top = wxDynamicCast( wxGetTopLevelParent( aOver ), wxTopLevelWindow );

    if( Unseen( top ) )
        return;

    auto tone = []( const wxColour& aColour ) { return RGB( aColour.Red(), aColour.Green(), aColour.Blue() ); };

    const THEME& theme = THEME::Get();
    const wxRect at = top->GetScreenRect();
    m_show = std::make_unique<SHOW>();
    m_show->above = GetWindow( static_cast<HWND>( top->GetHandle() ), GW_HWNDPREV );
    m_show->x = at.x + at.width / 2;
    m_show->y = at.y + at.height / 2;
    m_show->scale = top->FromDIP( 100 ) / 100.0;
    m_show->board = aBoard;
    m_show->name = aName.ToStdWstring();
    m_show->font = theme.Font().GetFaceName().ToStdWstring();
    m_show->back = tone( theme.Bg1() );
    m_show->line = tone( theme.Line() );
    m_show->wire = tone( theme.Muted() );
    m_show->accent = tone( theme.Accent() );
    m_show->text = tone( theme.Text() );
    m_show->thread = std::thread( [show = m_show.get()]() { show->run(); } );
}


OPENING::~OPENING()
{
    if( m_show && m_show->thread.joinable() )
    {
        m_show->stop = true;
        m_show->thread.join();
    }
}

} // namespace AI_DOCK

#else

namespace AI_DOCK
{

struct OPENING::SHOW
{
};

struct FADE::SHOW
{
};

FADE::FADE( wxTopLevelWindow*, const wxRect&, void* )
{
}

FADE::~FADE() = default;


void Veil( wxTopLevelWindow* aWindow, bool aHide )
{
    aWindow->Iconize( aHide );
}


bool Veiled( const wxWindow* )
{
    return false;
}


void ShowVeiled( wxTopLevelWindow* aWindow )
{
    aWindow->Iconize( true );
    aWindow->Show( true );
}


void Unveil( wxTopLevelWindow* )
{
}


bool Nest( wxTopLevelWindow*, wxWindow* )
{
    return false;
}


bool Nested( const wxWindow* )
{
    return false;
}


void FitNested( wxTopLevelWindow*, const wxRect& )
{
}


void Unnest( wxTopLevelWindow* )
{
}


OPENING::OPENING( wxWindow*, bool, const wxString& )
{
}

OPENING::~OPENING() = default;

} // namespace AI_DOCK

#endif


namespace AI_DOCK
{

bool Unseen( const wxTopLevelWindow* aWindow )
{
    return !aWindow || !aWindow->IsShown() || aWindow->IsIconized() || Veiled( aWindow ) || WELCOME_PAGE::Over( aWindow );
}

} // namespace AI_DOCK
