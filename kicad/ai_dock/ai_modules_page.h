/*
 * KiCad AI - paneles nativos de IA para KiCad
 * Copyright (C) 2026 Niko Vanetti y colaboradores
 * SPDX-License-Identifier: GPL-3.0-or-later
 */

/**
 * @file ai_modules_page.h
 * La pestaña Módulos del panel de abajo, en tres columnas:
 *
 * - Módulos del proyecto: las placas ya hechas (ESC, BEC, GPS...) que la IA añadió
 *   al esquema desde su datasheet, con el paso en que está cada una: falta pasarla a
 *   la PCB, falta colocarla, colocada y encajando, o se movió algo. «Añadir módulo»
 *   deja escrita en el chat la petición para que la IA lea el datasheet.
 * - Encaje con la placa: cada conector y agujero que lo recibe, con la pieza de las
 *   bibliotecas de KiCad, cómo encaja en el peor caso con las tolerancias de la
 *   fábrica y si en la placa guardada sigue debajo del pin del módulo.
 * - Colocar y señales: en el editor de PCB, dónde va el centro del módulo, su giro y
 *   la cara; «Colocar en la placa» mueve sus piezas por la API de KiCad en un solo
 *   paso de deshacer. Debajo, las señales del módulo con la red a la que están unidas
 *   y los datos del datasheet que faltan para simularlo.
 *
 * Todo el trabajo lo hace el motor (kicad_ai/modules/panel.py).
 */

#ifndef AI_MODULES_PAGE_H
#define AI_MODULES_PAGE_H

#include "ai_dock_widgets.h"

#include <functional>
#include <map>
#include <memory>
#include <string>
#include <vector>

#include <json_common.h>   // no <nlohmann/json.hpp>: en Windows kicommon.dll ya exporta esas plantillas
#include <wx/panel.h>
#include <wx/scrolwin.h>

class EDA_BASE_FRAME;
class wxStaticText;

namespace AI_DOCK
{

class AI_ENGINE;
class FLAT_BUTTON;
class ROW_LIST;


class MODULES_PAGE : public wxScrolledWindow
{
public:
    explicit MODULES_PAGE( wxWindow* aParent );
    ~MODULES_PAGE() override;

    void AttachEngine( AI_ENGINE* aEngine, EDA_BASE_FRAME* aFrame, const wxString& aEditor );

    /// La pestaña se ve: vuelve a leer los módulos y la placa guardada.
    void SetActive( bool aActive );

    /// Lo que hacen «Añadir módulo» y «Pedir a la IA»: deja el texto escrito en el chat.
    std::function<void( const wxString& )> OnAskAssistant;

private:
    wxWindow* buildListColumn();
    wxWindow* buildFitColumn();
    wxWindow* buildPlaceColumn();

    /// Pide una acción al motor; la respuesta llega a onReply en el hilo de la interfaz.
    void send( const std::string& aAction, nlohmann::json aArgs = nlohmann::json::object() );
    void onReply( const std::string& aAction, const nlohmann::json& aEvent );
    void showOverview();
    void showList();
    void showFit();
    void showPlace();
    void showSignals();

    void onModuleClicked( int aRow );
    void onPlaceRowClicked( int aRow );
    void placeModule();
    void askAssistant();
    void setNote( wxStaticText* aLabel, const wxString& aText, const wxColour& aColour );
    void wrap( wxStaticText* aLabel, const wxString& aText, wxWindow* aColumn );

    wxString boardPath() const;
    wxString schematicPath() const;
    bool     isPcb() const;

    // Módulos del proyecto
    COLUMN_FLOW   m_flow;
    wxBoxSizer*   m_placeStack = nullptr; ///< «Colocar» y «Señales»
    wxWindow*     m_listCol;
    ROW_LIST*     m_list;
    FLAT_BUTTON*  m_add;
    FLAT_BUTTON*  m_recheck;
    wxStaticText* m_listNote;

    // Encaje con la placa
    wxWindow*     m_fitCol;
    wxStaticText* m_title;
    wxStaticText* m_sub;
    ROW_LIST*     m_parts;
    wxStaticText* m_fitNote;

    // Colocar y señales
    wxWindow*     m_placeCol;
    ROW_LIST*     m_place;
    FLAT_BUTTON*  m_placeBtn;
    FLAT_BUTTON*  m_askAi;
    wxStaticText* m_placeNote;
    ROW_LIST*     m_signals;
    wxStaticText* m_missingNote;

    AI_ENGINE*            m_engine = nullptr;
    EDA_BASE_FRAME*       m_frame = nullptr;
    wxString              m_editor;
    std::shared_ptr<bool> m_alive;

    nlohmann::json           m_overview;   ///< lo último que dio el motor
    std::vector<std::string> m_instances;  ///< qué módulo es cada fila de m_list
    std::string              m_selected;   ///< módulo elegido
    double                   m_x = 0;      ///< centro del módulo en la placa, mm
    double                   m_y = 0;
    int                      m_rotation = 0;
    std::string              m_side = "top";
    std::string              m_placeFor;   ///< módulo al que corresponden m_x..m_side
    bool                     m_placing = false;
    long long                m_overviewSeq = 0;

    /// Textos que se vuelven a partir en líneas cuando cambia el ancho.
    std::map<wxStaticText*, std::pair<wxString, wxWindow*>> m_wrapped;
};

} // namespace AI_DOCK

#endif // AI_MODULES_PAGE_H
