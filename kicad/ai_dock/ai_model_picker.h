/*
 * KiCad AI - paneles nativos de IA para KiCad
 * Copyright (C) 2026 Niko Vanetti y colaboradores
 * SPDX-License-Identifier: GPL-3.0-or-later
 */

#ifndef AI_MODEL_PICKER_H
#define AI_MODEL_PICKER_H

#include "ai_dock_widgets.h"
#include "ai_model_list.h"

#include <wx/frame.h>

#include <functional>

namespace AI_DOCK
{

class PICK_LIST;

/**
 * Selector de modelos: una ventanita sobre el botón del modelo, con buscador y los modelos
 * agrupados por proveedor. Se cierra al elegir, con Esc o al pulsar fuera.
 */
class MODEL_PICKER : public wxFrame
{
public:
    /// aAnchor es el botón sobre el que se abre.
    MODEL_PICKER( wxWindow* aAnchor, std::function<void( const PICK_ROW& )> aOnPick );

    /// Cambia las filas sin perder lo escrito ni la fila señalada.
    void SetRows( std::vector<PICK_ROW> aRows );

    /// A quién se le pide un modelo que no está en la lista, al escribir su nombre.
    void SetCustomTarget( const std::string& aProvider, const std::string& aName );

    /// Eligiendo cuáles se ven: pulsar una fila la enciende o la apaga y la lista sigue abierta.
    void SetManaging( bool aManaging );
    bool Managing() const { return m_managing; }

    /// Se llama al cerrarse, elija o no.
    std::function<void()> OnClosed;

private:
    void onPaint( wxPaintEvent& aEvent );
    void onCharHook( wxKeyEvent& aEvent );
    void filter( bool aKeepSelection );
    void place();
    void pick( const PICK_ROW& aRow );
    void dismiss();

    wxWindow*                              m_anchor;
    std::function<void( const PICK_ROW& )> m_onPick;
    TEXT_BOX*                              m_search;
    PICK_LIST*                             m_list;
    PICK_LIST*                             m_foot;   ///< elegir cuáles salen: siempre a la vista
    std::vector<PICK_ROW>                  m_rows;
    std::string                            m_customProvider;
    std::string                            m_customName;
    bool                                   m_wasActive = false;
    bool                                   m_managing = false;
    bool                                   m_closing = false;
};

} // namespace AI_DOCK

#endif // AI_MODEL_PICKER_H
