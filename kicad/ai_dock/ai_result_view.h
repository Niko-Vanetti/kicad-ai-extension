/*
 * KiCad AI - paneles nativos de IA para KiCad
 * Copyright (C) 2026 Niko Vanetti y colaboradores
 * SPDX-License-Identifier: GPL-3.0-or-later
 */

/**
 * @file ai_result_view.h
 * Al lado del chat, dos pestañas: lo que investigó la IA (RESEARCH_BOARD se pone encima) y el diseño, para recorrerlo
 * entero sin abrir ningún editor: la jerarquía a la izquierda y, al lado,
 * el lienzo de KiCad con la hoja, la placa o la placa en 3D (ver ai_live_canvas.h). Un clic en un cuadro entra en su
 * hoja y un clic en una pieza dice qué es.
 */

#ifndef AI_RESULT_VIEW_H
#define AI_RESULT_VIEW_H

#include "ai_live_canvas.h"

#include <functional>
#include <vector>

#include <wx/timer.h>
#include <wx/toplevel.h>
#include <wx/weakref.h>
#include <wx/window.h>

namespace AI_DOCK
{

class FAB_PAGE;
class FLAT_BUTTON;
class TAB_STRIP;

inline const wxString RESULT_WINDOW_NAME = wxS( "KiCadAI_Result" );

/// Una placa del proyecto, que para KiCad es un proyecto suyo.
struct RESULT_PART
{
    wxString project;        ///< el .kicad_pro
    wxString name;

    bool operator==( const RESULT_PART& ) const = default;
};

struct RESULT_SHOT
{
    wxString              project;          ///< de qué placa es
    bool                  board = false;
    bool                  solid = false;    ///< la placa en 3D
    bool                  fab = false;      ///< su archivo de fabricación
    wxString              title;
    bool                  blank = false;    ///< una hoja que aún no tiene nada
    int                   depth = 0;        ///< cuánto cuelga la hoja
    wxString              source;           ///< el .kicad_sch o .kicad_pcb que se ve
    wxString              root;             ///< el esquema principal, o la misma placa
    std::vector<wxString> path;             ///< de cuadro en cuadro hasta la hoja
    wxString              stamp;            ///< cómo estaban los archivos

    bool operator==( const RESULT_SHOT& ) const = default;
};


class RESULT_VIEW : public wxWindow
{
public:
    explicit RESULT_VIEW( wxWindow* aParent );
    ~RESULT_VIEW() override;

    /// La que hay en la ventana principal, o nada si ese modo no la enseña.
    static RESULT_VIEW* Find( wxWindow* aFrame );

    /**
     * Enseña un proyecto tal como está guardado. Si no cambió nada desde la última vez sale al momento.
     * @param aFile .kicad_pro, .kicad_sch o .kicad_pcb; vacío, nada
     */
    static void ShowProject( wxWindow* aFrame, const wxString& aFile );

    /// Todas las placas del proyecto abierto: cada una sale con su nombre y lo suyo debajo.
    static void SetParts( wxWindow* aFrame, std::vector<RESULT_PART> aParts );

    /// Abrir un archivo en su editor y el menú de una placa (sin archivo) o de un dibujo.
    static void SetHands( std::function<void( const wxString& aProject, const wxString& aFile )> aOpen,
                          std::function<void( const wxString& aProject, const wxString& aFile )> aMenu,
                          std::function<bool( const wxString& aProject, bool aBoard )> aEdit );

    /// Se deja de editar aquí: se guarda y el editor queda abierto sin que se vea.
    static void Rest( wxWindow* aFrame );

    /**
     * La IA acabó algo que aún puede no estar guardado: aPath es una copia, y vale hasta que se guarde.
     * @param aGo ir a verlo
     */
    static void ShowMade( wxWindow* aFrame, bool aBoard, const wxString& aPath, bool aGo );

    /// Va a esa hoja o a la placa. Falso si no hay dónde enseñarla.
    static bool Open( wxWindow* aFrame, const wxString& aFile );

    /// Hay algo que enseñar.
    static bool Any();

    /// Lo que hace la pestaña «Investigación»: enseñar o apartar lo que leyó la IA.
    static void SetResearch( std::function<void( bool )> aShow );

    /// Lo investigado se empezó o se dejó de ver sin tocar la pestaña.
    static void ResearchShown( wxWindow* aFrame, bool aShown );

    /// Lo que queda debajo de las pestañas, en pantalla.
    wxRect Below() const;

    /// «Preguntar» en la ficha de una pieza.
    static void SetAsk( std::function<void( const wxString& )> aAsk );
    static void Ask( const wxString& aText );

    /// Cambió la lista de hojas. Se sigue en la que se estaba viendo.
    void Renew();

private:
    void   show( int aIndex, bool aKeep = false );
    void   load();                           ///< la abre en su lienzo
    void   onPaint();
    void   onMouse( wxMouseEvent& aEvent );
    void   edit();                           ///< con el editor de KiCad, en el mismo sitio
    void   rest();
    void   follow();                         ///< lo que cambia en el editor, en la lista
    void   onEditorClose( wxCloseEvent& aEvent );
    LIVE_SOURCE source() const;
    void   pick( bool aResearch );           ///< de una pestaña a la otra
    void   seat();                           ///< los botones de arriba y el lienzo
    wxRect column() const;                   ///< la de la izquierda: la lista y, con la placa, sus capas
    wxRect tree() const;
    wxRect layers() const;
    int    layerAt( const wxPoint& aAt ) const;
    wxRect stage() const;
    wxRect card() const;                     ///< la ficha de la pieza elegida
    wxRect askButton() const;
    int    rowAt( const wxPoint& aAt ) const;
    void   press( const wxPoint& aAt );      ///< en la lista
    void   menu( const wxPoint& aAt );
    void   slide( int aTo );
    int    childOf( const wxString& aName ) const;
    int    parent() const;
    void   up();                             ///< a la hoja que contiene a esta

    LIVE_CANVAS* m_canvases[3] = {};         ///< esquema, placa y 3D: cada uno nace la primera vez que se mira
    LIVE_CANVAS* m_canvas = nullptr;         ///< el que se ve
    FAB_PAGE*    m_fab = nullptr;            ///< el pedido, en lugar del lienzo
    RESULT_SHOT  m_shot;                     ///< la que se ve
    LIVE_PART    m_part;                     ///< la pieza con ficha
    int          m_index = 0;
    std::vector<LIVE_LAYER> m_layers;        ///< las de la placa que se ve
    int          m_layerHover = -1;
    int          m_layerScroll = 0;
    int          m_hover = -1;
    int          m_scroll = 0;               ///< lo que se ha bajado la lista
    bool         m_due = false;              ///< falta abrirla
    bool         m_keep = false;
    bool         m_failed = false;
    FLAT_BUTTON* m_up;
    TAB_STRIP*   m_tabs;
    wxWeakRef<wxTopLevelWindow> m_nested;    ///< el editor, mientras se edita aquí
    bool         m_settle = false;      ///< el editor acaba de entrar y falta su encuadre definitivo
    bool         m_nestBoard = false;
    wxString     m_nestProject;
    wxLongLong   m_shownAt = 0;
    wxTimer      m_watch;
    FLAT_BUTTON* m_edit;
    FLAT_BUTTON* m_done;
    FLAT_BUTTON* m_editor;
    FLAT_BUTTON* m_flip;
    FLAT_BUTTON* m_less;
    FLAT_BUTTON* m_fit;
    FLAT_BUTTON* m_plus;
};

} // namespace AI_DOCK

#endif // AI_RESULT_VIEW_H
