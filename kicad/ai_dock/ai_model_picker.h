/*
 * KiCad AI - paneles nativos de IA para KiCad
 * Copyright (C) 2026 Niko Vanetti y colaboradores
 * SPDX-License-Identifier: GPL-3.0-or-later
 */

#ifndef AI_MODEL_PICKER_H
#define AI_MODEL_PICKER_H

#include "ai_choice_menu.h"
#include "ai_dock_widgets.h"
#include "ai_model_list.h"

#include <wx/frame.h>

#include <functional>

namespace AI_DOCK
{

class PICK_LIST;

/**
 * La ventana de los modelos, en medio y con lo de detrás apagado: elegir uno, decidir cuáles salen o conectar otro
 * proveedor. Se cierra al elegir, con Esc o al pulsar fuera.
 */
class MODEL_PICKER : public wxFrame
{
public:
    enum class MODE
    {
        PICK,
        MANAGE,     ///< cuáles salen, con un interruptor cada uno
        CONNECT
    };

    /// Se abre en medio de la ventana de aOwner.
    MODEL_PICKER( wxWindow* aOwner, MODE aMode, std::function<void( const PICK_ROW& )> aOnPick );

    /// Cambia las filas sin perder lo escrito ni la fila señalada.
    void SetRows( std::vector<PICK_ROW> aRows );

    /// A quién se le pide un modelo que no está en la lista, al escribir su nombre.
    void SetCustomTarget( const std::string& aProvider, const std::string& aName );

    MODE Mode() const { return m_mode; }

    /// El menú de una fila, sin que esta ventana se cierre por perder el foco. -1 si no se eligió nada.
    int Ask( std::vector<CHOICE> aChoices );

    void Dismiss();

    /// Se llama al cerrarse, elija o no.
    std::function<void()> OnClosed;

    /// Cambió el modo: hacen falta otras filas.
    std::function<void()> OnMode;

    std::function<void( const PICK_ROW& )> OnStar;
    std::function<void( const PICK_ROW& )> OnMore;      ///< el «…» de un grupo
    std::function<void( const PICK_ROW& )> OnFold;

private:
    void onPaint( wxPaintEvent& aEvent );
    void onCharHook( wxKeyEvent& aEvent );
    void setMode( MODE aMode );
    void dress();           ///< los títulos y botones de cada modo
    void back();
    void filter( bool aKeepSelection );
    void place( wxWindow* aOwner );
    void pick( const PICK_ROW& aRow );

    wxFrame*                               m_shade;     ///< lo de detrás, apagado; al irse se lleva esta ventana
    std::function<void( const PICK_ROW& )> m_onPick;
    MODE                                   m_mode;
    MODE                                   m_first;     ///< con el que se abrió: volver atrás desde ahí es cerrar
    MODE                                   m_before;    ///< a dónde lleva volver atrás
    wxSizer*                               m_head;
    FLAT_BUTTON*                           m_back;
    wxStaticText*                          m_title;
    wxStaticText*                          m_about;
    FLAT_BUTTON*                           m_connect;
    TEXT_BOX*                              m_search;
    FLAT_BUTTON*                           m_plus;
    FLAT_BUTTON*                           m_sliders;
    PICK_LIST*                             m_list;
    std::vector<PICK_ROW>                  m_rows;
    std::string                            m_customProvider;
    std::string                            m_customName;
    bool                                   m_filled = false;
    bool                                   m_wasActive = false;
    bool                                   m_asking = false;
    bool                                   m_closing = false;
};

} // namespace AI_DOCK

#endif // AI_MODEL_PICKER_H
