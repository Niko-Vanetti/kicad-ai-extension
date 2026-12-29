/*
 * KiCad AI - paneles nativos de IA para KiCad
 * Copyright (C) 2026 Niko Vanetti y colaboradores
 * SPDX-License-Identifier: GPL-3.0-or-later
 */

/**
 * @file ai_tabs.h
 * Varios proyectos a la vez, cada uno en su pestaña. KiCad solo tiene un proyecto por programa: el que está trabajando
 * se queda en el suyo y los demás se abren en otro, que ocupa el mismo sitio de la pantalla. Solo se ve uno; los otros
 * siguen escondidos y se avisan por archivos en la carpeta de ajustes.
 */

#ifndef AI_TABS_H
#define AI_TABS_H

#include "ai_canvas_ops.h"

#include <functional>
#include <string>
#include <vector>

#include <wx/timer.h>
#include <wx/window.h>

class EDA_BASE_FRAME;
class wxGraphicsContext;

namespace AI_DOCK
{

struct PROJECT_TAB
{
    enum class STATE
    {
        OPEN,
        WORKING,
        FRESH       ///< terminó sin que nadie lo mirase
    };

    std::string path;       ///< vacío, una conversación que aún no tiene proyecto
    STATE       state = STATE::OPEN;
    bool        current = false;
    long        pid = 0;    ///< el KiCad que lo tiene cargado; 0 si ninguno

    bool operator==( const PROJECT_TAB& ) const = default;
};


class TABS : public wxEvtHandler
{
public:
    TABS( EDA_BASE_FRAME* aFrame, DRAWER aHands );
    ~TABS() override;

    /// Solo existe en la ventana principal.
    static TABS* Get();

    const std::vector<PROJECT_TAB>& All() const { return m_all; }

    /// Lo enseña: aquí mismo si no se pierde nada, o en otro KiCad. Vacío, una conversación sin proyecto.
    void Open( const std::string& aPath );
    void Close( const std::string& aPath );

private:
    struct PEER
    {
        long        pid = 0;
        std::string project;
        bool        working = false;
        bool        fresh = false;
        bool        visible = false;
        bool        rests = false;      ///< ni trabaja ni tiene editores: puede cargar otro
    };

    void              tick();
    void              look();           ///< cómo van los demás
    void              tell();           ///< cómo va este
    void              obey();
    void              gather();
    void              handTo( long aPid, nlohmann::json aOrder );
    void              start( const std::string& aPath );
    void              showAt( const nlohmann::json& aPlace );
    nlohmann::json    place() const;
    std::string       project() const;
    bool              rests() const;
    bool              load( const std::string& aPath );
    std::vector<std::string> kept() const;
    void              keep( const std::vector<std::string>& aPaths ) const;

    EDA_BASE_FRAME*          m_frame;
    DRAWER                   m_hands;
    wxTimer                  m_timer;
    std::vector<PROJECT_TAB> m_all;
    std::vector<PEER>        m_peers;
    std::string              m_last;            ///< el proyecto que había en la vuelta anterior
    std::string              m_told;
    nlohmann::json           m_arrive;          ///< el sitio que deja libre la ventana que nos abrió
    bool                     m_empty = false;   ///< nos abrieron para una conversación sin proyecto
    long                     m_leaving = 0;     ///< se esconde en cuanto se vea ese
    bool                     m_closeAfter = false;
    bool                     m_wasWorking = false;
    bool                     m_fresh = false;
    bool                     m_seen = false;    ///< la ventana llegó a verse
    int                      m_alone = 0;
    int                      m_turn = 0;
    wxLongLong               m_leavingSince = 0;
};


/// La fila de pestañas, encima del chat.
class TAB_BAR : public wxWindow
{
public:
    explicit TAB_BAR( wxWindow* aParent );

    /// Una conversación nueva: con la que hay sin proyecto, si es la que se está viendo.
    std::function<void()> OnNew;

private:
    int    tabWidth() const;
    wxRect box( int aTab ) const;       ///< la que va después de la última es el «+»
    int    tabAt( const wxPoint& aAt ) const;
    void   onMouse( wxMouseEvent& aEvent );
    void   onPaint();

    std::vector<PROJECT_TAB> m_tabs;
    int                      m_hover = -1;
    bool                     m_onClose = false;
    int                      m_shift = 0;       ///< cuánto se corrieron, si no caben
    double                   m_beat = 0;
    wxTimer                  m_timer;
};

/// El punto de estado de un proyecto, igual en las pestañas y en la lista.
void DrawTabState( wxGraphicsContext* aGc, PROJECT_TAB::STATE aState, double aX, double aY, double aRadius, double aBeat );

} // namespace AI_DOCK

#endif // AI_TABS_H
