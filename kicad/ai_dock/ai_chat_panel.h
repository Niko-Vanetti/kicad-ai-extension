/*
 * KiCad AI - paneles nativos de IA para KiCad
 * Copyright (C) 2026 Niko Vanetti y colaboradores
 * SPDX-License-Identifier: GPL-3.0-or-later
 */

/**
 * @file ai_chat_panel.h
 * Panel izquierdo «Asistente de diseño»: solo la IA. En esta fase muestra la
 * conversación y la caja de texto; el motor de IA se conecta en la fase 4.
 */

#ifndef AI_CHAT_PANEL_H
#define AI_CHAT_PANEL_H

#include "ai_dock_widgets.h"

#include <string>
#include <vector>

#include <wx/panel.h>
#include <wx/scrolwin.h>

namespace AI_DOCK
{

/// Un mensaje de la conversación.
struct CHAT_MESSAGE
{
    enum class ROLE
    {
        USER,
        ASSISTANT,
        NOTICE ///< aviso del propio panel, no de la IA
    };

    ROLE     role;
    wxString text;
};


/**
 * Vista de la conversación dibujada a mano: burbujas del usuario a la derecha,
 * respuestas de la IA a la izquierda y avisos en gris. Vacía, enseña ejemplos
 * de lo que se le puede pedir; al pulsar uno se envía wxEVT_BUTTON con el texto
 * del ejemplo en GetString().
 */
class CHAT_VIEW : public wxScrolledCanvas
{
public:
    explicit CHAT_VIEW( wxWindow* aParent );

    void Add( const CHAT_MESSAGE& aMessage );
    void ClearMessages();

    const std::vector<CHAT_MESSAGE>& Messages() const { return m_messages; }

    /// Ejemplos que se ven con la conversación vacía.
    static const std::vector<wxString>& Examples();

private:
    struct LAYOUT_ITEM
    {
        size_t                messageIndex;
        wxRect                bubble;
        std::vector<wxString> lines;
    };

    void onPaint( wxPaintEvent& aEvent );
    void onSize( wxSizeEvent& aEvent );
    void onMouse( wxMouseEvent& aEvent );

    void relayout();
    void paintEmpty( wxGraphicsContext* aGc, const wxSize& aSize );

    std::vector<CHAT_MESSAGE> m_messages;
    std::vector<LAYOUT_ITEM>  m_layout;
    std::vector<wxRect>       m_exampleRects;
    int                       m_hoverExample = -1;
    int                       m_contentHeight = 0;
};


class AI_CHAT_PANEL : public wxPanel
{
public:
    explicit AI_CHAT_PANEL( wxWindow* aParent );

    CHAT_VIEW* GetChatView() const { return m_view; }

    /// Envía el texto de la caja (lo mismo que pulsar Intro o el botón).
    void Send();

    /// Aviso que sale mientras el motor de IA no está conectado.
    static wxString EngineNotConnectedNotice();

private:
    void onNewChat( wxCommandEvent& aEvent );
    void onModelMenu( wxCommandEvent& aEvent );
    void onKeyDown( wxKeyEvent& aEvent );

    CHAT_VIEW*   m_view;
    TEXT_BOX*    m_input;
    FLAT_BUTTON* m_send;
    FLAT_BUTTON* m_model;
};

} // namespace AI_DOCK

#endif // AI_CHAT_PANEL_H
