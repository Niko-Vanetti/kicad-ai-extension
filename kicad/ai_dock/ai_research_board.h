/*
 * KiCad AI - paneles nativos de IA para KiCad
 * Copyright (C) 2026 Niko Vanetti y colaboradores
 * SPDX-License-Identifier: GPL-3.0-or-later
 */

/**
 * @file ai_research_board.h
 * La mesa de investigación: la página que lee la IA en el centro y, alrededor, los recortes que va
 * sacando de ella (figuras, tablas, cifras), pegados como un collage.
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
};

struct READ_PAGE
{
    wxString               title;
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
    bool Up() const { return m_up; }

    /// Se guarda sin perder el collage, o vuelve.
    void SetHidden( bool aHidden );

    void Work( bool aReads, const std::string& aKind, const wxString& aText, const wxString& aDetail );
    void Add( const READ_PAGE& aPage );

    /// La IA acabó: el collage se queda para revisarlo, hasta que la persona lo cierra.
    void Finish();

    bool Any() const { return !m_pinned.empty() || !m_coming.empty() || !m_queue.empty(); }

    /// Acaba de aparecer: lo que flota encima tiene que volver a ponerse delante.
    std::function<void()> OnShown;

private:
    struct PINNED
    {
        wxBitmap       bitmap;      ///< ya a su tamaño en el collage
        wxImage        image;
        wxRect2DDouble box;         ///< de dónde salió
        wxString       title;
        int            slot = 0;
        double         angle = 0;
    };

    struct PLACE
    {
        double x = 0, y = 0, w = 0, h = 0;      ///< centro y tamaño
    };

    struct GRID
    {
        wxRect2DDouble sheet, clips;
        int            cols = 2;
        double         high = 0;    ///< lo que ocupa cada fila
    };

    GRID           grid() const;
    void           step();
    void           paint();
    void           turn();
    double         now() const;                 ///< segundos desde que se pasó a esta página
    double         clipStart( int aIndex ) const;
    double         pageLasts() const;
    wxRect2DDouble pageRect() const;
    PLACE          place( const PINNED& aPin ) const;
    PINNED         pin( const PAGE_CLIP& aClip, int aSlot, const wxString& aTitle ) const;
    double         bottom() const;              ///< hasta dónde se puede bajar
    wxRect2DDouble closeBox() const;
    void           press( const wxPoint& aAt );
    void           drawZoom( wxGraphicsContext* aGc );
    void           settle();
    void           drawPin( wxGraphicsContext* aGc, const PINNED& aPin, const PLACE& aAt, double aAngle, double aLift ) const;
    void           rebuild();

    wxWeakRef<wxWindow>     m_canvas;
    std::function<wxRect()> m_area;
    wxTimer                 m_timer;
    std::deque<READ_PAGE>   m_queue;
    READ_PAGE               m_page;
    std::vector<PINNED>     m_pinned;
    std::vector<PINNED>     m_coming;       ///< los de esta página, en orden
    size_t                  m_landed = 0;   ///< cuántos de ellos ya están pegados
    int                     m_next = 0;     ///< el sitio del siguiente
    wxBitmap                m_layer;        ///< todo lo que ya no se mueve
    std::string             m_kind;
    wxString                m_text, m_detail;
    wxLongLong              m_since = 0, m_turned = 0;
    wxBitmap                m_sheet;        ///< la página a su tamaño
    double                  m_scroll = 0;
    bool                    m_stick = true;  ///< baja sola, salvo que la persona haya subido a mirar
    bool                    m_done = false;
    wxImage                 m_zoom;         ///< la captura que se está mirando de cerca
    wxBitmap                m_zoomed;
    wxString                m_zoomTitle;
    bool                    m_reads = false, m_up = false, m_hidden = false;
};

} // namespace AI_DOCK

#endif // AI_RESEARCH_BOARD_H
