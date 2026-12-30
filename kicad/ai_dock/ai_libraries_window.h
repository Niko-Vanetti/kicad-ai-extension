/*
 * KiCad AI - paneles nativos de IA para KiCad
 * Copyright (C) 2026 Niko Vanetti y colaboradores
 * SPDX-License-Identifier: GPL-3.0-or-later
 */

/**
 * @file ai_libraries_window.h
 * Preferencias › Bibliotecas: qué hay en cada biblioteca sin descargarla, cuáles se quedan en este equipo y cuánto
 * duran las que solo se usaron. Los datos vienen de kicad_ai/bibliotecas.py.
 */

#ifndef AI_LIBRARIES_WINDOW_H
#define AI_LIBRARIES_WINDOW_H

#include "ai_dock_widgets.h"
#include "ai_engine.h"

#include <memory>
#include <string>
#include <vector>

#include <wx/panel.h>
#include <wx/timer.h>

class ACTION_MENU;
class EDA_BASE_FRAME;

namespace AI_DOCK
{

class ROW_LIST;

/// La orden «Permisos de la IA…» de la ventana principal; la atiende su chat.
constexpr int PERMITS_ID = 29349;

/// La entrada «Bibliotecas…» de Preferencias, en cualquier ventana de KiCad, y en la principal los permisos.
void AddLibrariesToMenu( ACTION_MENU* aMenu, EDA_BASE_FRAME* aFrame );

/// Borra en segundo plano lo que no se ha usado en el plazo elegido.
void CleanLibraries();


class LIBRARIES_PAGE : public wxPanel
{
public:
    LIBRARIES_PAGE( wxWindow* aParent, EDA_BASE_FRAME* aFrame );
    ~LIBRARIES_PAGE() override;

private:
    class BAR;

    wxSizer*  buildHead();
    wxWindow* buildList();
    wxWindow* buildContents();

    void send( const std::string& aAction, nlohmann::json aArgs = nlohmann::json::object() );
    void onReply( const std::string& aAction, const nlohmann::json& aEvent );

    void browse();
    void showRows( const nlohmann::json& aEvent );
    void pick( int aRow );
    void showPicked();
    void showContents( const nlohmann::json& aEvent );
    void showKeep();
    void onTick();
    void onState( const nlohmann::json& aState );

    void download( const nlohmann::json& aIds );
    void removePicked();
    void chooseKeep();
    void more();

    /// Vuelve a leer las tablas: KiCad da de alta o quita solo las bibliotecas de los fabricantes.
    void reloadTables();
    void note( const wxString& aText, bool aError = false );

    EDA_BASE_FRAME*            m_frame;
    std::unique_ptr<AI_ENGINE> m_engine;
    std::shared_ptr<bool>      m_alive;

    TEXT_BOX*     m_search;
    TAB_STRIP*    m_where;
    FLAT_BUTTON*  m_keep;
    FLAT_BUTTON*  m_more;
    ROW_LIST*     m_list;
    FLAT_BUTTON*  m_all;
    wxStaticText* m_name;
    wxStaticText* m_about;
    wxStaticText* m_state;
    ROW_LIST*     m_items;
    FLAT_BUTTON*  m_download;
    FLAT_BUTTON*  m_remove;
    BAR*          m_bar;
    wxStaticText* m_note;
    FLAT_BUTTON*  m_cancel;

    nlohmann::json m_rows = nlohmann::json::array();
    std::string    m_picked;            ///< su id: la lista cambia de orden al buscar
    int            m_days = 30;
    int            m_dots = 0;
    int            m_sinceState = 0;
    bool           m_loading = true;    ///< la lista
    bool           m_reading = false;   ///< lo que contiene la elegida
    bool           m_running = false;   ///< una descarga
    bool           m_asked = false;     ///< se preguntó cómo va y no ha contestado
    int            m_browseSeq = 0;
    int            m_contentsSeq = 0;
    wxTimer        m_tick;
    wxTimer        m_typing;
    wxTimer        m_rest;              ///< cierra el motor si no se le pide nada
};

} // namespace AI_DOCK

#endif // AI_LIBRARIES_WINDOW_H
