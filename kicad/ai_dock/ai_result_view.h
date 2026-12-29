/*
 * KiCad AI - paneles nativos de IA para KiCad
 * Copyright (C) 2026 Niko Vanetti y colaboradores
 * SPDX-License-Identifier: GPL-3.0-or-later
 */

/**
 * @file ai_result_view.h
 * El proyecto al lado del chat, para verlo entero sin abrir ningún editor: las hojas del esquema y la placa, con la
 * jerarquía a la izquierda. Se amplía sin perder nitidez, un clic en un cuadro entra en su hoja y un clic en una pieza
 * dice qué es.
 */

#ifndef AI_RESULT_VIEW_H
#define AI_RESULT_VIEW_H

#include "ai_vector_picture.h"

#include <functional>
#include <memory>
#include <vector>

#include <wx/bitmap.h>
#include <wx/timer.h>
#include <wx/window.h>

namespace AI_DOCK
{

class FLAT_BUTTON;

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
    wxString project;        ///< de qué placa es
    bool     board = false;
    wxString title;
    wxString file;           ///< el SVG o la imagen
    int      depth = 0;      ///< cuánto cuelga la hoja
    wxString source;         ///< el .kicad_sch o .kicad_pcb del que sale
    bool     make = false;   ///< tarda: se prepara al pedirla

    bool operator==( const RESULT_SHOT& ) const = default;
};


class RESULT_VIEW : public wxWindow
{
public:
    explicit RESULT_VIEW( wxWindow* aParent );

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
                          std::function<void( const wxString& aProject, const wxString& aFile )> aMenu );

    /**
     * La IA acabó algo que aún puede no estar guardado: aPath es una copia, y vale hasta que se guarde.
     * @param aGo ir a verlo
     */
    static void ShowMade( wxWindow* aFrame, bool aBoard, const wxString& aPath, bool aGo );

    /// Va a esa hoja o a la placa. Falso si no hay dónde enseñarla.
    static bool Open( wxWindow* aFrame, const wxString& aFile );

    /// Con lo que investigó a mano, un botón que lo vuelve a enseñar encima; vacío, sin botón.
    static void SetResearch( wxWindow* aFrame, std::function<void()> aShow );

    /// «Preguntar» en la ficha de una pieza.
    static void SetAsk( std::function<void( const wxString& )> aAsk );

    /// Para quien también usa los editores: un botón que abre lo que se ve en el suyo.
    void SetEditors( bool aShow );

    /// Cambió la lista de hojas. Se sigue en la que se estaba viendo.
    void Renew();

private:
    /// Qué trozo se ve: el punto del centro y cuántos píxeles mide cada unidad.
    struct LOOKING
    {
        double x = 0, y = 0, scale = 1;
        bool   operator==( const LOOKING& ) const = default;
    };

    void         show( int aIndex );
    void         onPaint();
    void         onMouse( wxMouseEvent& aEvent );
    void         onClick( const wxPoint& aAt );
    void         beat();
    void         seat();                     ///< los botones de arriba
    void         ask();                      ///< pinta nítido lo que se ve
    void         go( const LOOKING& aTo, bool aNow = false );
    LOOKING      whole() const;
    LOOKING      hold( LOOKING aView ) const;
    void         zoom( double aTimes, const wxPoint& aAt );
    wxPoint2DDouble under( const wxPoint& aAt ) const;       ///< qué punto del dibujo hay ahí
    wxRect2DDouble  over( const SHEET_BOX& aBox ) const;     ///< dónde cae en la ventana
    wxRect       tree() const;
    wxRect       stage() const;
    wxRect       card() const;               ///< la ficha de la pieza elegida
    int          rowAt( const wxPoint& aAt ) const;
    void         press( const wxPoint& aAt );            ///< en la lista
    void         menu( const wxPoint& aAt );
    void         slide( int aTo );
    int          childOf( const SHEET_LINK& aLink ) const;
    int          parent() const;
    void         up();                       ///< a la hoja que contiene a esta

    std::shared_ptr<const PICTURE> m_picture;
    SHEET_INFO                     m_info;
    RESULT_SHOT                    m_shot;              ///< la que se ve
    int                            m_index = 0;
    int                            m_hover = -1;
    int                            m_link = -1;         ///< el cuadro bajo el ratón
    int                            m_part = -1;         ///< la pieza bajo el ratón
    int                            m_chosen = -1;       ///< la pieza con ficha
    int                            m_next = -1;         ///< la hoja en la que se está entrando
    LOOKING                        m_now, m_to;
    LOOKING                        m_drawnAt;           ///< con qué vista se pintó m_drawn
    wxBitmap                       m_drawn;
    wxPoint                        m_grab;
    LOOKING                        m_grabbed;
    bool                           m_down = false;
    bool                           m_moving = false;
    bool                           m_fits = true;       ///< sigue entero al cambiar el tamaño
    wxTimer                        m_timer;
    wxLongLong                     m_beatAt = 0;
    bool                           m_editors = false;
    int                            m_scroll = 0;        ///< lo que se ha bajado la lista
    FLAT_BUTTON*                   m_up;
    FLAT_BUTTON*                   m_research;
    FLAT_BUTTON*                   m_editor;
    FLAT_BUTTON*                   m_less;
    FLAT_BUTTON*                   m_fit;
    FLAT_BUTTON*                   m_plus;
    std::unique_ptr<PICTURE_PAINTER> m_painter;         ///< el último: su hilo usa lo demás
};

} // namespace AI_DOCK

#endif // AI_RESULT_VIEW_H
