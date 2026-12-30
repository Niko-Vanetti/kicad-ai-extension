/*
 * KiCad AI - paneles nativos de IA para KiCad
 * Copyright (C) 2026 Niko Vanetti y colaboradores
 * SPDX-License-Identifier: GPL-3.0-or-later
 */

/**
 * @file ai_part_card.h
 * La ficha de una pieza en la ventana de colocar símbolos: qué es, su huella, sus patillas, cómo se simula y
 * lo que cuesta en la tienda. Lo que trae el símbolo sale al momento; lo demás lo da el motor.
 */

#ifndef AI_PART_CARD_H
#define AI_PART_CARD_H

#include "ai_dock_widgets.h"

#include <functional>
#include <memory>

#include <json_common.h>
#include <wx/timer.h>

namespace AI_DOCK
{

class AI_ENGINE;
class ROW_LIST;

struct PART_INFO
{
    wxString libId;
    wxString lib;
    wxString name;
    wxString description;
    wxString footprint;
    wxString filters;       ///< las huellas que acepta
    wxString datasheet;
    int      pins = 0;
    int      units = 1;
};


class PART_CARD : public CARD
{
public:
    /// aEngine puede faltar: sale lo que dice el símbolo.
    PART_CARD( wxWindow* aParent, AI_ENGINE* aEngine, const wxString& aProjectDir );
    ~PART_CARD() override;

    /// Sin pieza, qué se puede hacer aquí.
    void SetPart( const PART_INFO& aPart );

    /// La huella que se eligió en lugar de la suya.
    void SetFootprint( const wxString& aFootprint );

    /// «Preguntar a la IA»; sin esto el botón no sale.
    void SetAsk( std::function<void( const wxString& )> aAsk );

private:
    void show();
    void ask();                 ///< al motor, cuando se deja de cambiar de pieza

    PART_INFO                               m_part;
    nlohmann::json                          m_more;     ///< lo que sabe el motor
    nlohmann::json                          m_offer;    ///< la tienda
    AI_ENGINE*                              m_engine;
    wxString                                m_projectDir;
    std::function<void( const wxString& )>  m_onAsk;
    std::shared_ptr<bool>                   m_alive;
    wxTimer                                 m_settle;
    wxStaticText*                           m_title;
    wxStaticText*                           m_from;
    wxStaticText*                           m_about;
    ROW_LIST*                               m_facts;
    FLAT_BUTTON*                            m_askButton;
    FLAT_BUTTON*                            m_datasheet;
};

} // namespace AI_DOCK

#endif // AI_PART_CARD_H
