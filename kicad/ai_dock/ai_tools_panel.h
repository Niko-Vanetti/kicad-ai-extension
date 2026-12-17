/*
 * KiCad AI - paneles nativos de IA para KiCad
 * Copyright (C) 2026 Niko Vanetti y colaboradores
 * SPDX-License-Identifier: GPL-3.0-or-later
 */

/**
 * @file ai_tools_panel.h
 * Panel de abajo «Herramientas»: todo lo que no es la IA. Simulación,
 * Componentes, Fabricación, Firmware y Módulos. En esta fase solo trae la
 * forma del simulador; el motor se conecta en la fase 5.
 */

#ifndef AI_TOOLS_PANEL_H
#define AI_TOOLS_PANEL_H

#include "ai_dock_widgets.h"

#include <wx/panel.h>

#include <vector>

class wxSimplebook;

namespace AI_DOCK
{

/// Pantalla del osciloscopio: cuadrícula y un texto mientras no hay señal.
class SCOPE_VIEW : public wxWindow
{
public:
    explicit SCOPE_VIEW( wxWindow* aParent );

    void SetTitle( const wxString& aTitle );
    void SetMessage( const wxString& aMessage );

    const wxString& GetMessage() const { return m_message; }

private:
    void onPaint( wxPaintEvent& aEvent );

    wxString m_title;
    wxString m_message;
};


class AI_TOOLS_PANEL : public wxPanel
{
public:
    enum PAGE
    {
        SIMULATION = 0,
        COMPONENTS,
        FABRICATION,
        FIRMWARE,
        MODULES,
        PAGE_COUNT
    };

    explicit AI_TOOLS_PANEL( wxWindow* aParent );

    void SetPage( int aPage );
    int  GetPage() const;

    SCOPE_VIEW* GetScope() const { return m_scope; }

    /// Aviso que sale al pulsar Simular mientras el simulador no está conectado.
    static wxString SimulatorNotConnectedNotice();

    /// Análisis que ofrece el desplegable del simulador.
    static const std::vector<wxString>& Analyses();

private:
    wxWindow* buildSimulationPage( wxWindow* aParent );
    wxWindow* buildEmptyPage( wxWindow* aParent, const wxString& aTitle, const wxString& aText );

    void onAnalysisMenu( wxCommandEvent& aEvent );

    /// Oculta controles opcionales de la barra cuando el panel es estrecho.
    void fitToolbar();

    TAB_STRIP*    m_tabs;
    wxSimplebook* m_book;
    wxSizer*      m_simToolbar;
    FLAT_BUTTON*  m_analysis;
    TAB_STRIP*    m_view;
    SCOPE_VIEW*   m_scope;
    wxWindow*     m_bar = nullptr;

    /// Controles que se pueden ocultar, en el orden en que se ocultan.
    std::vector<wxWindow*> m_optional;
};

} // namespace AI_DOCK

#endif // AI_TOOLS_PANEL_H
