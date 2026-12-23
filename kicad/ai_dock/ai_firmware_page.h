/*
 * KiCad AI - paneles nativos de IA para KiCad
 * Copyright (C) 2026 Niko Vanetti y colaboradores
 * SPDX-License-Identifier: GPL-3.0-or-later
 */

/**
 * @file ai_firmware_page.h
 * La pestaña Firmware del panel de abajo, en tres columnas:
 *
 * - Chip y código: el microcontrolador del proyecto, el chip ESP32 que lleva, la
 *   carpeta del código, cómo se simula y cuánto tiempo. Debajo, las herramientas
 *   que hay en esta computadora y, para las que faltan, los pasos para
 *   instalarlas (el panel no instala nada).
 * - Subida a la placa: por dónde se sube el firmware al chip, revisado en el
 *   cobre de la placa o en el esquema guardado (USB-Serial/JTAG, UART con pines
 *   de arranque, JTAG). Un chip suelto sin cableado no se puede subir.
 * - Placa simulada: «Compilar y subir» compila el código, lo sube a la placa
 *   simulada y la corre el tiempo elegido; se ven los pines del chip con sus
 *   redes y la consola serie. Con QEMU con pines también se puede encender en
 *   tiempo real y abrir desde el navegador la página que sirva el firmware.
 *
 * Todo el trabajo lo hace el motor (kicad_ai/firmware_panel.py).
 */

#ifndef AI_FIRMWARE_PAGE_H
#define AI_FIRMWARE_PAGE_H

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

class EDA_BASE_FRAME;
class wxStaticText;
class wxTextCtrl;

namespace AI_DOCK
{

class AI_ENGINE;
class FLAT_BUTTON;
class ROW_LIST;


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

    /// Ruta de kicad-cli para leer el esquema.
    std::function<wxString()> KicadCli;

private:
    wxWindow* buildChipColumn();
    wxWindow* buildUploadColumn();
    wxWindow* buildBoardColumn();

    /// Pide una acción al motor; la respuesta llega a onReply en el hilo de la interfaz.
    void send( const std::string& aAction, nlohmann::json aArgs = nlohmann::json::object() );
    void onReply( const std::string& aAction, const nlohmann::json& aEvent );
    void showOverview();
    void showChip();
    void showTools();
    void showUpload();
    void showRun( const nlohmann::json& aRun );
    void showLive( const nlohmann::json& aSession );
    void showButtons();

    void onSettingClicked( int aRow );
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

    // Chip y código
    COLUMN_FLOW   m_flow;
    wxBoxSizer*   m_chipStack = nullptr;  ///< «Chip y código» y «Herramientas»
    wxWindow*     m_chipCol;
    wxStaticText* m_chipTitle;
    wxStaticText* m_chipSub;
    ROW_LIST*     m_settings;
    FLAT_BUTTON*  m_recheck;
    ROW_LIST*     m_tools;
    wxStaticText* m_toolsNote;

    // Subida a la placa
    wxWindow*     m_uploadCol;
    wxStaticText* m_uploadTitle;
    wxStaticText* m_uploadSource;
    ROW_LIST*     m_paths;
    wxStaticText* m_uploadNote;

    // Placa simulada
    wxWindow*     m_boardCol;
    FLAT_BUTTON*  m_run;
    FLAT_BUTTON*  m_live;
    FLAT_BUTTON*  m_openPage;
    FLAT_BUTTON*  m_askAi;
    wxStaticText* m_runNote;
    ROW_LIST*     m_pins;
    wxTextCtrl*   m_serial;

    AI_ENGINE*            m_engine = nullptr;
    EDA_BASE_FRAME*       m_frame = nullptr;
    wxString              m_editor;
    std::shared_ptr<bool> m_alive;

    nlohmann::json           m_overview;     ///< lo último que dio el motor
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
