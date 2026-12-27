/*
 * KiCad AI - paneles nativos de IA para KiCad
 * Copyright (C) 2026 Niko Vanetti y colaboradores
 * SPDX-License-Identifier: GPL-3.0-or-later
 */

/**
 * @file ai_update_note.h
 * Aviso de que hay una versión nueva de KiCad AI, con el botón que la descarga y la pone en lugar de la
 * instalada. Lo hace todo el motor (kicad_ai/updater.py); aquí solo se ve y se pulsa.
 */

#ifndef AI_UPDATE_NOTE_H
#define AI_UPDATE_NOTE_H

#include <functional>

#include <wx/panel.h>
#include <wx/timer.h>

#include <json_common.h>

class wxStaticText;

namespace AI_DOCK
{

class FLAT_BUTTON;

class UPDATE_NOTE : public wxPanel
{
public:
    using REPLY = std::function<void( const nlohmann::json& )>;
    using ASK = std::function<void( nlohmann::json, REPLY )>;

    /// aAsk manda una petición al motor; aRestart cierra KiCad para que se cambie la versión.
    UPDATE_NOTE( wxWindow* aParent, ASK aAsk, std::function<void()> aRestart );

    /// Mira si hay versión nueva. Con aAsked lo pidió la persona: se contesta aunque no la haya.
    void Look( bool aAsked = false );

private:
    void request( const char* aAction, bool aAsked = false );
    void show( const nlohmann::json& aEvent, bool aAsked );
    void press();
    void relayout();
    void onPaint( wxPaintEvent& aEvent );

    ASK                   m_ask;
    std::function<void()> m_restart;
    wxStaticText*         m_title;
    wxStaticText*         m_text;
    wxPanel*              m_bar;        ///< cuánto lleva
    FLAT_BUTTON*          m_go;
    FLAT_BUTTON*          m_news;
    FLAT_BUTTON*          m_close;
    wxTimer               m_tick;
    wxString              m_words;
    std::string           m_state;
    std::string           m_version;
    int                   m_percent = 0;
    int                   m_wide = 0;           ///< el ancho para el que está repartido el texto
    bool                  m_away = false;       ///< la cerró: no vuelve hasta el próximo arranque
    bool m_blind = false; ///< la última respuesta no traía versión
};

} // namespace AI_DOCK

#endif // AI_UPDATE_NOTE_H
