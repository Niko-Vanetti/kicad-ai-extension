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

#include "ai_opening.h"

#include "ai_canvas_ops.h"

#include <functional>
#include <map>
#include <string>
#include <vector>

#include <wx/timer.h>
#include <wx/window.h>

class EDA_BASE_FRAME;
class wxGraphicsContext;

namespace AI_DOCK
{

/// ¿Es el mismo archivo? Cada ruta se averigua en el disco una sola vez: esto se pregunta en cada dibujado.
bool SamePath( const std::string& aOne, const std::string& aOther );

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
    void Open( std::string aPath );
    void Close( std::string aPath );

    /// Si otra ventana de KiCad AI ya lo tiene abierto, va a ella en vez de abrirlo dos veces.
    bool GoTo( const wxString& aPath );

    /// El orden en que las dejó la persona.
    void Arrange( const std::vector<std::string>& aOrder );

    /// Lo abrió otra ventana: se enseña cuando esté pintado, no al arrancar.
    bool StartsHidden() const;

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
    void              start( const std::string& aPath, bool aSpare = false );
    void              cloak( bool aHide );
    bool              shown() const;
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
    bool                     m_spare = false;   ///< nos abrieron para tenernos listos
    bool                     m_cloaked = false;
    int                      m_reveal = 0;      ///< vueltas que faltan para dejarse ver
    int                      m_busy = 0;
    int                      m_idle = 0;
    bool                     m_loading = false;
    std::string              m_going;           ///< la pestaña a la que se va
    long                     m_leaving = 0;     ///< se esconde en cuanto se vea ese
    bool                     m_closeAfter = false;
    bool                     m_wasWorking = false;
    bool                     m_fresh = false;
    bool                     m_ticking = false;
    bool                     m_seen = false;    ///< la ventana llegó a verse
    int                      m_alone = 0;
    int                      m_turn = 0;
    wxLongLong               m_leavingSince = 0;
    std::unique_ptr<FADE>    m_fade;            ///< lo que se veía, mientras entra lo otro
    int                      m_fading = 0;      ///< vueltas que faltan para que se desvanezca
    long long                m_photo = 0;       ///< la ventana del otro KiCad que se deja atrás
};


inline const wxString TAB_BAR_NAME = wxS( "KiCadAI_Tabs" );

/// La fila de pestañas, encima del chat.
class TAB_BAR : public wxWindow
{
public:
    explicit TAB_BAR( wxWindow* aParent );

    /// Una conversación nueva: con la que hay sin proyecto, si es la que se está viendo.
    std::function<void()> OnNew;

    /// Pinta ya la pestaña a la que se va, sin esperar a su turno.
    void Now() { beat(); Update(); }

private:
    void   beat();
    int    width( int aTab ) const;
    int    place( int aTab ) const;     ///< dónde le toca, sin contar lo desplazado
    int    room() const;
    int    most() const;                ///< cuánto se puede desplazar la fila
    void   reveal();
    wxRect box( int aTab ) const;
    wxRect thumb() const;
    int    tabAt( const wxPoint& aAt ) const;
    void   follow();
    void   drop();
    void   onMouse( wxMouseEvent& aEvent );
    void   onPaint();

    std::vector<PROJECT_TAB>      m_tabs;
    std::map<std::string, double> m_at;             ///< dónde está cada una: se deslizan hasta su sitio
    int                           m_hover = -1;
    int                           m_pressed = -1;
    int                           m_drag = -1;      ///< la que se tiene cogida
    int                           m_from = 0;
    int                           m_grab = 0;
    int                           m_mouse = 0;
    bool                          m_dragging = false;
    bool                          m_moved = false;
    bool                          m_sliding = false;    ///< moviendo la barra fina
    bool                          m_onClose = false;
    bool                          m_over = false;
    double                        m_shift = 0;
    double                        m_goal = 0;
    double                        m_beat = 0;
    wxTimer                       m_timer;
};

/// Lo que las ventanas de KiCad AI comparten, por nombre de archivo. Un objeto vacío si no está.
nlohmann::json Shared( const wxString& aName );
void           KeepShared( const wxString& aName, const nlohmann::json& aData );

/// El punto de estado de un proyecto, igual en las pestañas y en la lista.
void DrawTabState( wxGraphicsContext* aGc, PROJECT_TAB::STATE aState, double aX, double aY, double aRadius, double aBeat );

} // namespace AI_DOCK

#endif // AI_TABS_H
