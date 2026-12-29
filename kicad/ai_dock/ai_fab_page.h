/*
 * KiCad AI - paneles nativos de IA para KiCad
 * Copyright (C) 2026 Niko Vanetti y colaboradores
 * SPDX-License-Identifier: GPL-3.0-or-later
 */

/**
 * @file ai_fab_page.h
 * Un archivo de fabricación (<placa>.kicad_fab), que se abre en el visor de la ventana principal o en su
 * propia ventana, en tres columnas:
 *
 * - Pedido: la fábrica y sus opciones (capas, grosor, cobre, acabado, máscara,
 *   control de impedancia, cuántas placas). Cambiar una opción reescribe las
 *   reglas de DRC de la fábrica para esta placa. «Preparar archivos» corre el DRC,
 *   compara cada pieza con la biblioteca de la fábrica (huella, giro y polaridad)
 *   y deja los tres archivos (gerbers, BOM y CPL) en <proyecto>/fabricacion/<fábrica>
 *   o en la carpeta que elija la persona.
 * - Lista de materiales: cada línea con su número de LCSC y, tras «Revisar
 *   stock», un punto de color con el stock para las placas pedidas.
 * - La línea elegida: pieza, stock, precio y tipo de montaje; sustitutos
 *   equivalentes, las propuestas de la IA para aprobar o rechazar, y volver a
 *   la pieza original.
 *
 * Nada de esto sube archivos ni hace pedidos: el pedido se hace en la web de la
 * fábrica. Todo el trabajo lo hace el motor (kicad_ai/fab/panel.py).
 */

#ifndef AI_FAB_PAGE_H
#define AI_FAB_PAGE_H

#include "ai_dock_widgets.h"

#include <functional>
#include <map>
#include <memory>
#include <string>
#include <vector>

#include <json_common.h>   // no <nlohmann/json.hpp>: en Windows kicommon.dll ya exporta esas plantillas
#include <wx/panel.h>
#include <wx/scrolwin.h>
#include <wx/timer.h>

class wxStaticText;

namespace AI_DOCK
{

class AI_ENGINE;
class FLAT_BUTTON;
class ROW_LIST;

inline const wxString FAB_EXT = wxS( "kicad_fab" );

/// Abre el archivo de fabricación de una placa en su ventana, o trae al frente la que ya está. aFile: .kicad_fab o .kicad_pcb
void OpenFab( wxWindow* aParent, const wxString& aFile, std::function<void( const wxString& )> aAsk );


class FAB_PAGE : public wxScrolledWindow
{
public:
    explicit FAB_PAGE( wxWindow* aParent );
    ~FAB_PAGE() override;

    /// Enseña el pedido de esa placa y vuelve a leerla (barato, sin internet). El archivo nace si no estaba.
    void Load( const wxString& aBoard );

    /// Lo que hace «Pedir a la IA»: deja el texto escrito en el chat.
    std::function<void( const wxString& )> OnAskAssistant;

private:
    wxWindow* buildOrderColumn();
    wxWindow* buildBomColumn();
    wxWindow* buildLineColumn();

    /// Pide una acción al motor; la respuesta llega a onReply en el hilo de la interfaz.
    void send( const std::string& aAction, nlohmann::json aArgs = nlohmann::json::object() );
    void onReply( const std::string& aAction, const nlohmann::json& aEvent );
    void showOverview( const nlohmann::json& aEvent );
    void showOrder();
    void showBom();
    void selectLine( int aIndex );
    void showLine();
    void showPrepared( const nlohmann::json& aPrepared );

    void onOptionClicked( int aRow );
    void checkStock();
    void findSubstitutes();
    void useSubstitute();
    void decideProposal( bool aApprove );
    void revertLine();
    void askAssistant();
    void prepare();
    nlohmann::json unsaved();
    void openFolder();
    void chooseFolder();
    void setNote( wxStaticText* aLabel, const wxString& aText, bool aError );
    void wrap( wxStaticText* aLabel, const wxString& aText, wxWindow* aColumn );

    const nlohmann::json* lineStock( const nlohmann::json& aLine ) const;
    const nlohmann::json* lineProposal( const nlohmann::json& aLine ) const;

    // Pedido
    wxStaticText* m_fabName;
    wxStaticText* m_boardLine;
    ROW_LIST*     m_options;
    wxStaticText* m_warnings;
    FLAT_BUTTON*  m_prepare;
    FLAT_BUTTON*  m_folder;
    FLAT_BUTTON*  m_choose;
    FLAT_BUTTON*  m_fix;
    wxStaticText* m_result;
    wxStaticText* m_broken;       ///< lo que hay que arreglar antes de pedir
    wxStaticText* m_checked;      ///< lo que conviene mirar y lo que se comprobó

    // Lista de materiales
    wxStaticText* m_bomCount;
    FLAT_BUTTON*  m_stockButton;
    ROW_LIST*     m_bomList;

    // Línea elegida
    COLUMN_FLOW   m_flow;
    wxWindow*     m_orderCol;
    wxWindow*     m_bomCol;
    wxWindow*     m_lineCol;
    wxStaticText* m_lineTitle;
    wxStaticText* m_lineSub;
    ROW_LIST*     m_lineFacts;
    wxStaticText* m_proposalText;
    FLAT_BUTTON*  m_approve;
    FLAT_BUTTON*  m_reject;
    ROW_LIST*     m_candidates;
    FLAT_BUTTON*  m_findSubs;
    FLAT_BUTTON*  m_useSub;
    FLAT_BUTTON*  m_askAi;
    FLAT_BUTTON*  m_revert;
    wxStaticText* m_lineNote;

    std::unique_ptr<AI_ENGINE> m_engine;      ///< solo está encendido mientras se usa
    wxTimer               m_rest;
    int                   m_waiting = 0;
    wxString              m_board;
    std::shared_ptr<bool> m_alive;

    nlohmann::json m_overview;    ///< lo último que dio "overview" (o una acción)
    nlohmann::json m_stock;       ///< líneas de stock por clave de línea
    std::string    m_stockNote;   ///< de dónde y cuándo se leyó el stock
    nlohmann::json m_subs;        ///< candidatos de la línea elegida
    std::string    m_subsFor;     ///< clave de la línea de esos candidatos
    std::string    m_lineKey;     ///< línea elegida (sus referencias)
    int            m_line = -1;
    int            m_candidate = -1;
    int            m_boards = 5;
    long long      m_overviewSeq = 0;

    /// Textos que se vuelven a partir en líneas cuando cambia el ancho.
    std::map<wxStaticText*, std::pair<wxString, wxWindow*>> m_wrapped;
    bool           m_preparing = false;
    std::string    m_fixText;     ///< lo que se le pide a la IA para dejar el pedido listo
};

} // namespace AI_DOCK

#endif // AI_FAB_PAGE_H
