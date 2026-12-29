/*
 * KiCad AI - paneles nativos de IA para KiCad
 * Copyright (C) 2026 Niko Vanetti y colaboradores
 * SPDX-License-Identifier: GPL-3.0-or-later
 */

/**
 * @file ai_work_view.h
 * Lo que se ve mientras la IA trabaja: su lista de tareas en el chat y, sobre el dibujo, un cuadro
 * abajo a la izquierda que dice qué hace y cuánto lleva, y la página del datasheet que está leyendo.
 */

#ifndef AI_WORK_VIEW_H
#define AI_WORK_VIEW_H

#include "ai_dock_logic.h"
#include "ai_research_board.h"

#include <deque>
#include <functional>
#include <string>
#include <vector>

#include <wx/bitmap.h>
#include <wx/timer.h>
#include <wx/weakref.h>
#include <wx/window.h>

namespace AI_DOCK
{

class FLAT_BUTTON;

/// La lista de tareas de la IA. Se pliega al pulsar su título; sin tareas no ocupa sitio.
class PLAN_LIST : public wxWindow
{
public:
    explicit PLAN_LIST( wxWindow* aParent );

    void SetPlan( const std::vector<PLAN_STEP>& aSteps );

    /// Lo que lleva la tarea en marcha, de 0 a 1.
    void SetPart( double aPart );

    /// Con la IA trabajando, la marca se mueve en la tarea que hace.
    void SetWorking( bool aWorking );

    const std::vector<PLAN_STEP>& Plan() const { return m_steps; }

private:
    void onPaint();
    void fit();

    std::vector<PLAN_STEP> m_steps;
    double                 m_part = 0.0;
    double                 m_shown = 0.0;   ///< la barra va detrás del dato, sin saltos
    bool                   m_open = true;
    bool                   m_working = false;
    bool                   m_hover = false;
    wxLongLong             m_since = 0;
    wxTimer                m_timer;
};


class WORK_CHIP;
class PAGE_CARD;

/// Lo que va encima del dibujo de un editor.
class WORK_VIEW
{
public:
    /// aBeside: en la ventana principal, el sitio que queda junto al chat. Ahí la mesa de investigación se abre en
    /// cuanto la IA busca o lee algo, y «Seguir trabajando» la guarda.
    explicit WORK_VIEW( wxWindow* aCanvas, std::function<wxRect()> aBeside = nullptr );
    ~WORK_VIEW();

    /// aCover: no hay nada dibujado; en vez de la hoja vacía se ve lo que investiga, a lienzo completo.
    void Begin( bool aCover );

    /// El lienzo ya no está: no queda nada donde pintar.
    bool Gone() const { return !m_canvas; }
    void End( bool aStopped = false );

    /// Lo que investigó sigue guardado: se aparta para ver el resultado y vuelve cuando se pide.
    bool HasResearch() const;
    void ShowResearch( bool aShow );
    bool ResearchShown() const;

    /// Se empezó o se dejó de ver, lo pida quien lo pida.
    std::function<void( bool )> OnResearch;

    bool Covering() const;
    void Uncover();

    /// Un paso nuevo: su tipo (los de kicad_ai/activity.py), qué es y con qué.
    void Step( const std::string& aKind, const wxString& aText, const wxString& aDetail );
    void Detail( const wxString& aDetail );

    /// De 0 a 1; negativo si no se sabe.
    void Progress( double aShare );

    void Page( const READ_PAGE& aPage, bool aFirst );

    /// Si la vista va detrás de la IA; cambia el botón.
    void SetFollowing( bool aOn );

    /// Para hojear el PDF que leyó la IA (ver RESEARCH_BOARD::AskPage).
    void SetPages( std::function<void( const wxString&, int, std::function<void( const wxImage&, int, int )> )> aAsk );

    /// «Seguir trabajando» (false) o «Ver a la IA» (true).
    std::function<void( bool )> OnFollow;

private:
    void tell();

    wxWeakRef<wxWindow> m_canvas;
    WORK_CHIP*          m_chip;
    PAGE_CARD*          m_page;
    RESEARCH_BOARD*     m_board;
    bool                m_beside;
    bool                m_following = true;
    bool                m_aside = false;     ///< se eligió ver el diseño: la mesa sigue llenándose detrás
    bool                m_reading = false;   ///< en esta respuesta ya leyó algo
    bool                m_told = false;
};

} // namespace AI_DOCK

#endif // AI_WORK_VIEW_H
