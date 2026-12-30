/*
 * KiCad AI - paneles nativos de IA para KiCad
 * Copyright (C) 2026 Niko Vanetti y colaboradores
 * SPDX-License-Identifier: GPL-3.0-or-later
 */

/**
 * @file ai_research_board.h
 * La mesa de investigación: a la izquierda, la página que lee la IA; a la derecha, lo que va sacando de ella
 * (figuras, tablas, renglones), pegado con cinta por componente, y debajo de cada captura el dato que se queda.
 */

#ifndef AI_RESEARCH_BOARD_H
#define AI_RESEARCH_BOARD_H

#include <deque>
#include <functional>
#include <string>
#include <vector>

#include <wx/bitmap.h>
#include <wx/frame.h>
#include <wx/graphics.h>
#include <wx/image.h>
#include <wx/timer.h>
#include <wx/weakref.h>

namespace AI_DOCK
{

/// Un trozo de la página: dónde está, en fracciones, y su imagen.
struct PAGE_CLIP
{
    wxRect2DDouble box;
    wxImage        image;
    wxString       note;        ///< el dato que la IA saca de ahí
};

struct READ_PAGE
{
    wxString               title;       ///< el componente y su página
    wxString               part;        ///< el componente
    int                    page = 0;
    wxString               path;        ///< el PDF
    wxImage                image;
    std::vector<PAGE_CLIP> clips;
};


/// Va en su propia ventana, sin foco: dentro del lienzo, KiCad pintaría su hoja encima a cada momento.
class RESEARCH_BOARD : public wxFrame
{
public:
    /// aArea: el sitio que ocupa, en coordenadas de aCanvas.
    RESEARCH_BOARD( wxWindow* aCanvas, std::function<wxRect()> aArea );

    void Open();
    void Leave();

    /// Se vuelve a ver lo que ya había, sin empezar de cero.
    void Return();
    bool Up() const { return m_up; }
    bool Hidden() const { return m_hidden; }

    /// Con pestañas encima para salir, la × solo hace falta al mirar una página de cerca.
    void SetTabbed() { m_tabbed = true; }

    /// Se guarda sin perder el collage, o vuelve.
    void SetHidden( bool aHidden );

    void Work( bool aReads, const std::string& aKind, const wxString& aText, const wxString& aDetail );
    void Add( const READ_PAGE& aPage );

    /// La IA acabó: el collage se queda para revisarlo, hasta que la persona lo cierra.
    /// Si la paró la persona, nada más se analiza: lo que no estaba pegado no sale.
    void Finish( bool aStopped = false );

    bool Any() const { return !m_pins.empty() || !m_queue.empty(); }

    /// Pide otra página de un PDF; contesta con su imagen, cuál es y cuántas hay.
    using PAGE_DONE = std::function<void( const wxImage&, int, int )>;
    std::function<void( const wxString&, int, PAGE_DONE )> AskPage;

    /// Acaba de aparecer: lo que flota encima tiene que volver a ponerse delante.
    std::function<void()> OnShown;

private:
    struct PINNED
    {
        wxImage               image;
        wxBitmap              card;         ///< la tarjeta ya pintada, con su sombra y su cinta: después solo se mueve
        wxRect2DDouble        box;          ///< de dónde salió
        wxString              part;
        int                   page = 0;
        wxString              path;
        std::vector<wxString> notes;
        std::vector<wxString> lines;        ///< las notas, partidas al ancho de la tarjeta
        wxRect2DDouble        at;           ///< la tarjeta, desde arriba del todo
    };

    struct HEADING
    {
        wxString part;
        double   y = 0;
    };

    struct GRID
    {
        wxRect2DDouble sheet, clips;
    };

    GRID           grid() const;
    void           step();
    void           paint();
    void           turn();
    double         now() const;                 ///< segundos desde que se pasó a esta página
    double         clipStart( int aIndex ) const;
    double         pageLasts() const;
    wxRect2DDouble pageRect() const;
    void           arrange();                   ///< coloca las tarjetas, por componente
    wxRect2DDouble seen( const PINNED& aPin ) const;    ///< dónde se ve, según lo que se ha bajado
    double         goal() const;                ///< hasta dónde baja sola: que se vea lo último
    double         bottom() const;              ///< hasta dónde se puede bajar
    wxRect2DDouble closeBox() const;
    void           press( const wxPoint& aAt );
    void           drawZoom( wxGraphicsContext* aGc );
    void           leaf( int aStep );           ///< pasa páginas en la vista ampliada
    wxRect2DDouble arrow( bool aNext ) const;
    void           look( const wxImage& aImage, const wxString& aPart, int aPage, const wxString& aPath );
    void           settle();
    wxBitmap       paintCard( const PINNED& aPin, const wxSize& aImage, int aIndex ) const;
    wxRect2DDouble latest() const;              ///< el botón que vuelve a lo último
    void           rebuild();

    wxWeakRef<wxWindow>     m_canvas;
    std::function<wxRect()> m_area;
    wxTimer                 m_timer;
    std::deque<READ_PAGE>   m_queue;
    READ_PAGE               m_page;
    READ_PAGE               m_before;       ///< la última que se leyó, para volver a enseñarla al acabar
    std::vector<PINNED>     m_pins;         ///< todas las capturas; las últimas pueden estar aún en camino
    std::vector<HEADING>    m_heads;
    size_t                  m_landed = 0;   ///< cuántas están ya en su sitio
    size_t                  m_fresh = 0;    ///< la primera de esta página
    std::vector<wxRect2DDouble> m_marks;    ///< en esta página, de dónde salen datos ya capturados
    double                  m_full = 0;     ///< lo que ocupa todo
    double                  m_last = 0;     ///< hasta dónde llega lo último que cambió
    wxBitmap                m_layer;        ///< la página, que no se mueve
    wxGraphicsBitmap        m_flying;       ///< la tarjeta que va en camino
    size_t                  m_flyer = 0;
    std::string             m_kind;
    wxString                m_text, m_detail;
    wxLongLong              m_since = 0, m_turned = 0;
    wxBitmap                m_sheet;        ///< la página a su tamaño
    double                  m_scroll = 0;
    bool                    m_stick = true;  ///< baja sola, salvo que la persona haya subido a mirar
    bool                    m_done = false;
    int                     m_beat = 0;
    wxImage                 m_zoom;         ///< la captura que se está mirando de cerca
    wxBitmap                m_zoomed;
    wxString                m_zoomPart, m_zoomNote, m_zoomPath;
    int                     m_zoomPage = 0, m_zoomPages = 0, m_zoomTurn = 0;
    bool                    m_close = false;        ///< a tamaño de leer
    wxPoint2DDouble         m_eye;                  ///< qué parte se ve, en fracciones
    bool                    m_reads = false, m_up = false, m_hidden = false, m_tabbed = false;
};

} // namespace AI_DOCK

#endif // AI_RESEARCH_BOARD_H
