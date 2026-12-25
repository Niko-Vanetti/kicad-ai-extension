/*
 * KiCad AI - paneles nativos de IA para KiCad
 * Copyright (C) 2026 Niko Vanetti y colaboradores
 * SPDX-License-Identifier: GPL-3.0-or-later
 */

/**
 * @file ai_firmware_page.h
 * La pestaña Firmware del panel de abajo, en dos tarjetas:
 *
 * - Programa: el chip del proyecto, los botones para compilar, subir y encender
 *   la placa simulada, y una lista corta de lo que está listo o falta (código,
 *   cableado para subirlo y programas de la computadora). Cada fila lleva a su sitio.
 * - A la derecha, una vista a la vez: la consola serie, los pines con sus redes, el
 *   cableado de subida revisado en el cobre o el esquema, y los ajustes (chip, cómo
 *   se simula, tiempo, y los programas con los pasos para instalar los que faltan;
 *   el panel no instala nada).
 *
 * Todo el trabajo lo hace el motor (kicad_ai/firmware_panel.py).
 */

#ifndef AI_FIRMWARE_PAGE_H
#define AI_FIRMWARE_PAGE_H

#include "ai_dock_logic.h"
#include "ai_dock_widgets.h"

#include <functional>
#include <map>
#include <memory>
#include <optional>
#include <string>
#include <vector>

#include <json_common.h>   // no <nlohmann/json.hpp>: en Windows kicommon.dll ya exporta esas plantillas
#include <wx/panel.h>
#include <wx/scrolwin.h>
#include <wx/timer.h>

class EDA_BASE_FRAME;
class wxSimplebook;
class wxStaticText;
class wxTextCtrl;

namespace AI_DOCK
{

class AI_ENGINE;
class FLAT_BUTTON;
class PROBE_SOURCE;
class ROW_LIST;
class TAB_STRIP;


class FIRMWARE_PAGE : public wxScrolledWindow
{
public:
    explicit FIRMWARE_PAGE( wxWindow* aParent );
    ~FIRMWARE_PAGE() override;

    void AttachEngine( AI_ENGINE* aEngine, EDA_BASE_FRAME* aFrame, const wxString& aEditor );

    /// La pestaña se ve: vuelve a leer el proyecto y la carpeta del código.
    void SetActive( bool aActive );

    /// Lo que hace «Pedir a la IA»: deja el texto escrito en el chat.
    std::function<void( const wxString& )> OnAskAssistant;

    /// El cable de programar se arrastra de aquí a un conector del lienzo.
    std::function<wxString( const SIM_PROBE&, const wxPoint& )> OnDragCable;
    std::function<std::optional<SIM_PROBE>( const wxPoint& )>   OnDropCable;
    std::function<void()>                                       OnCancelCable;

    /// Dónde está enchufado ahora, para dibujarlo; nada si no hay cable.
    std::function<void( const std::optional<SIM_PROBE>& )> OnCable;

    /// Los conectores del circuito donde cabe cada cable.
    std::function<void( const std::vector<std::pair<char, std::string>>& )> OnPorts;

    /// Lo enchufa en esa pieza; el motor dice si entra.
    void PlugCable( const SIM_PROBE& aCable );

    /// Ruta de kicad-cli para leer el esquema.
    std::function<wxString()> KicadCli;

private:
    /// Lo que se ve a la derecha, en el orden de las pestañas.
    enum class VIEW
    {
        CONSOLE,
        PINS,
        WIRING,
        SETTINGS
    };

    wxWindow* buildProgramColumn();
    wxWindow* buildDetailColumn();
    wxWindow* buildWiringView( wxWindow* aParent );
    wxWindow* buildSettingsView( wxWindow* aParent );
    void      showView( VIEW aView );

    /// Pide una acción al motor; la respuesta llega a onReply en el hilo de la interfaz.
    void send( const std::string& aAction, nlohmann::json aArgs = nlohmann::json::object() );
    void onReply( const std::string& aAction, const nlohmann::json& aEvent );
    void showOverview();
    void showChip();
    void showTools();
    void showUpload();
    void showStatus();
    void showCable();
    void showRun( const nlohmann::json& aRun );
    void showLive( const nlohmann::json& aSession );
    void showButtons();

    void onSettingClicked( int aRow );
    void onStatusClicked( int aRow );

    /// Abre sobre aList el menú de una opción ("folder", "target", "level"…).
    void editSetting( const std::string& aKey, wxWindow* aList );
    void onToolClicked( int aRow );
    void chooseFolder();
    void openFolder();
    void runFirmware();
    void toggleLive();
    void openPage();
    void askAssistant();
    void setNote( wxStaticText* aLabel, const wxString& aText, const wxColour& aColour );
    void wrap( wxStaticText* aLabel, const wxString& aText, wxWindow* aColumn );

    wxString boardPath() const;
    wxString schematicPath() const;
    bool     liveAvailable() const;

    COLUMN_FLOW m_flow;

    // Programa: el chip, los botones y qué falta
    wxWindow*     m_programCol;
    wxStaticText* m_chipTitle;
    wxStaticText* m_chipSub;
    FLAT_BUTTON*  m_run;
    FLAT_BUTTON*  m_live;
    FLAT_BUTTON*  m_openPage;
    FLAT_BUTTON*  m_askAi;
    wxStaticText* m_runNote;
    ROW_LIST*     m_status;
    PROBE_SOURCE* m_usbCable;
    PROBE_SOURCE* m_serialCable;

    // A la derecha, una vista a la vez
    TAB_STRIP*    m_views;
    wxSimplebook* m_book;
    wxTextCtrl*   m_serial;
    ROW_LIST*     m_pins;
    wxStaticText* m_uploadTitle;
    wxStaticText* m_uploadSource;
    ROW_LIST*     m_paths;
    wxStaticText* m_uploadNote;
    ROW_LIST*     m_settings;
    ROW_LIST*     m_tools;
    wxStaticText* m_toolsNote;
    FLAT_BUTTON*  m_recheck;

    AI_ENGINE*            m_engine = nullptr;
    EDA_BASE_FRAME*       m_frame = nullptr;
    wxString              m_editor;
    std::shared_ptr<bool> m_alive;

    nlohmann::json           m_overview;     ///< lo último que dio el motor
    std::vector<std::string> m_statusKeys;   ///< a dónde lleva cada fila de m_status
    std::vector<std::string> m_settingKeys;  ///< qué opción es cada fila de m_settings
    std::string              m_session;      ///< placa encendida en tiempo real
    std::string              m_pageUrl;      ///< página que sirve el firmware
    wxTimer                  m_poll;
    bool                     m_running = false;
    bool                     m_polling = false;
    bool                     m_runHint = false;  ///< m_runNote muestra cómo empezar
    long long                m_overviewSeq = 0;

    /// Textos que se vuelven a partir en líneas cuando cambia el ancho.
    std::map<wxStaticText*, std::pair<wxString, wxWindow*>> m_wrapped;
};

} // namespace AI_DOCK

#endif // AI_FIRMWARE_PAGE_H
