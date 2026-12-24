/*
 * KiCad AI - paneles nativos de IA para KiCad
 * Copyright (C) 2026 Niko Vanetti y colaboradores
 * SPDX-License-Identifier: GPL-3.0-or-later
 */

/**
 * @file ai_components_page.h
 * Pestaña Componentes del panel de abajo.
 *
 * Tres columnas: buscar piezas en las bibliotecas que la persona ya tiene
 * (oficiales de KiCad, de extensiones, suyas y del proyecto), la ficha de la
 * pieza elegida con su modelo de simulación, y la cola de modelos que esperan
 * su permiso para subir a la base comunitaria. Nada de aquí crea símbolos ni
 * bibliotecas: «Colocar en el esquema» usa el símbolo de su biblioteca.
 */

#ifndef AI_COMPONENTS_PAGE_H
#define AI_COMPONENTS_PAGE_H

#include "ai_dock_logic.h"

#include <functional>
#include <memory>
#include <string>
#include <vector>

#include <json_common.h>   // no <nlohmann/json.hpp>: en Windows kicommon.dll ya exporta esas plantillas

#include <wx/panel.h>
#include <wx/timer.h>

class EDA_BASE_FRAME;
class wxStaticText;

namespace AI_DOCK
{

class AI_ENGINE;
class FLAT_BUTTON;
class ROW_LIST;
class TEXT_BOX;


/// Coloca una pieza ("Biblioteca:Nombre") en el editor. false y aError si no pudo.
using PLACER = std::function<bool( const wxString& aLibId, wxString& aError )>;
using PLACER_FACTORY = std::function<PLACER( EDA_BASE_FRAME* )>;

/**
 * Registra cómo se coloca una pieza en un editor ("eeschema"). Lo llama el código
 * que se compila dentro de ese editor, al cargarse. Sin registro (la placa), el
 * botón explica que hay que abrir el esquemático.
 */
bool RegisterPlacer( const wxString& aEditor, PLACER_FACTORY aFactory );


class COMPONENTS_PAGE : public wxPanel
{
public:
    explicit COMPONENTS_PAGE( wxWindow* aParent );
    ~COMPONENTS_PAGE() override;

    void AttachEngine( AI_ENGINE* aEngine, EDA_BASE_FRAME* aFrame, const wxString& aEditor );

    /// La pestaña se ve o deja de verse: carga el catálogo la primera vez y
    /// mira la cola de subidas mientras está a la vista.
    void SetActive( bool aActive );

    /// Lo que hace «Preguntar a la IA»: deja el texto escrito en el chat.
    std::function<void( const wxString& )> OnAskAssistant;

    /// Busca como si la persona lo hubiera escrito.
    void Search( const wxString& aQuery );

private:
    wxWindow* buildSearchColumn();
    wxWindow* buildDetailColumn();
    wxWindow* buildShareColumn();

    void runSearch();
    void showHits();
    void selectHit( int aIndex );
    void showDetail( const nlohmann::json& aDetail );
    void clearDetail();
    void place();
    void ask();
    void openDatasheet();

    void refreshShares();
    void showShares( const nlohmann::json& aEvent );
    void decideShare( bool aApprove );
    void openShare();
    void setPolicy( const std::string& aValue );
    void rewrapDescription();

    wxString projectDir() const;

    TEXT_BOX*     m_query;
    wxStaticText* m_count;
    ROW_LIST*     m_hitList;

    wxStaticText* m_title;
    wxStaticText* m_libLine;
    wxStaticText* m_desc;
    wxString      m_descText;
    ROW_LIST*     m_facts;
    FLAT_BUTTON*  m_place;
    FLAT_BUTTON*  m_ask;
    FLAT_BUTTON*  m_datasheet;
    wxWindow*     m_detailCol;

    wxWindow*     m_shareCol;
    ROW_LIST*     m_shareList;
    wxStaticText* m_shareInfo;
    wxStaticText* m_policyTitle;
    FLAT_BUTTON*  m_upload;
    FLAT_BUTTON*  m_openGitHub;
    FLAT_BUTTON*  m_discard;
    FLAT_BUTTON*  m_askEach;
    FLAT_BUTTON*  m_always;

    wxTimer m_typing;   ///< espera a que se deje de escribir para buscar
    wxTimer m_sharePoll;

    AI_ENGINE*            m_engine = nullptr;
    EDA_BASE_FRAME*       m_frame = nullptr;
    PLACER                m_placer;
    std::shared_ptr<bool> m_alive;

    std::vector<COMPONENT_HIT> m_hits;
    int                        m_selected = -1;
    COMPONENT_HIT              m_part;      ///< la de la ficha
    bool                       m_hasPart = false;
    long long                  m_searchSeq = 0;
    long long                  m_detailSeq = 0;
    bool                       m_loadedCatalog = false;

    std::vector<std::string> m_shareIds;
    std::vector<std::string> m_shareStatus;
    nlohmann::json           m_shares;
    int                      m_shareSelected = -1;
    bool                     m_deciding = false;
    bool                     m_active = false;
};

} // namespace AI_DOCK

#endif // AI_COMPONENTS_PAGE_H
