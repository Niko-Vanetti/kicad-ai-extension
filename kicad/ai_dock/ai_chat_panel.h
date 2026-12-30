/*
 * KiCad AI - paneles nativos de IA para KiCad
 * Copyright (C) 2026 Niko Vanetti y colaboradores
 * SPDX-License-Identifier: GPL-3.0-or-later
 */

/**
 * @file ai_chat_panel.h
 * Panel izquierdo «Trace PCB»: solo la IA. Habla con el motor de IA
 * en Python (AI_ENGINE), que usa el proveedor que la persona elija: API de
 * Anthropic, Claude Code, OpenAI, Gemini, Ollama y los demás del catálogo.
 */

#ifndef AI_CHAT_PANEL_H
#define AI_CHAT_PANEL_H

#include "ai_canvas_ops.h"
#include "ai_dock_widgets.h"
#include "ai_rich_text.h"
#include "ai_work_view.h"
#include "ai_model_list.h"

#include <functional>
#include <map>
#include <memory>
#include <set>
#include <string>
#include <vector>

#include <wx/panel.h>
#include <wx/scrolwin.h>
#include <wx/time.h>
#include <wx/timer.h>
#include <wx/weakref.h>

#include <compare>

class EDA_BASE_FRAME;
class EDA_DRAW_FRAME;
class KIWAY_PLAYER;

namespace AI_DOCK
{

/// Con este nombre y este evento la ventana principal encuentra el chat de un editor y le pasa un
/// encargo: el texto va en GetString() y en GetInt() vuelve 1 si empezó o 2 si espera en la cola.
inline const wxString CHAT_WINDOW_NAME = wxS( "KiCadAI_Chat" );
constexpr int         CHAT_TASK_ID = 29341;

/// Lo mismo para un bloque de otro proyecto: GetString() lleva su archivo y en GetInt() vuelve 1 si
/// quedó en el cursor; si no, GetString() dice por qué.
constexpr int         CHAT_REUSE_ID = 29342;

/// Y para una orden del chat del otro editor: GetString() la lleva en JSON y vuelve con el resultado.
constexpr int         CHAT_ORDER_ID = 29343;

/// Manda una orden a un editor abierto y devuelve lo que contesta, o un objeto vacío.
nlohmann::json AskEditor( KIWAY_PLAYER* aPlayer, const nlohmann::json& aOrder );


/// Un mensaje de la conversación.
struct CHAT_MESSAGE
{
    enum class ROLE
    {
        USER,
        ASSISTANT,
        NOTICE, ///< aviso del propio panel o error, no de la IA
        TOOL    ///< la IA usa una herramienta (leer la placa, calcular...)
    };

    ROLE     role;
    wxString text;

    /// Solo en TOOL: qué trabajo es (se anima), con qué datos y cómo terminó.
    enum class STATE
    {
        RUNNING,
        DONE,
        FAILED,     ///< un fallo de verdad
        RETRY,      ///< la IA lo pidió mal: se le devolvió y ella lo corrige
        MISSING     ///< buscó algo que no está, o la persona lo paró
    };

    int         step = 0;
    std::string activity;
    wxString    detail;
    wxString    summary;
    STATE       state = STATE::DONE;
    wxLongLong  since = 0;
    wxLongLong  until = 0;
};


/**
 * Vista de la conversación dibujada a mano: burbujas del usuario a la derecha,
 * respuestas de la IA a la izquierda y avisos en gris. Vacía, enseña ejemplos
 * de lo que se le puede pedir; al pulsar uno se envía wxEVT_BUTTON con el texto
 * del ejemplo en GetString().
 */
class CHAT_VIEW : public wxScrolledCanvas
{
public:
    explicit CHAT_VIEW( wxWindow* aParent );

    /// Añade un mensaje y devuelve su posición. La vista solo baja si ya se veía el final.
    size_t Add( const CHAT_MESSAGE& aMessage );

    /// Pone delante lo hablado otro día.
    void Restore( std::vector<CHAT_MESSAGE> aOlder );

    /// Añade texto al final de un mensaje (las respuestas llegan a trozos).
    void AppendText( size_t aIndex, const wxString& aText );

    /// Un paso en marcha cambia su detalle, o termina con su resultado.
    void SetStepDetail( int aStep, const wxString& aDetail );
    void EndStep( int aStep, CHAT_MESSAGE::STATE aState, const wxString& aSummary );

    /// Los que quedaran en marcha se dan por acabados, o por parados.
    void EndAllSteps( bool aStopped = false );

    /// Baja al final, donde llega lo nuevo.
    void ShowEnd();

    void ClearMessages();

    /// Mientras la IA trabaja, la marca se dibuja y se borra al final de la conversación.
    void SetBusy( bool aBusy );

    /// Mientras se trae una conversación: unos renglones que laten en lugar de la vista vacía.
    void SetLoading( bool aLoading );

    const std::vector<CHAT_MESSAGE>& Messages() const { return m_messages; }

    /// Lo que se ve con la conversación vacía.
    void SetWelcome( const wxString& aSubtitle, const std::vector<wxString>& aExamples );

    /// Renglón pequeño debajo de los ejemplos: al pulsarlo se llama a OnFooter.
    void SetFooter( const wxString& aText );
    std::function<void()> OnFooter;

private:
    struct LAYOUT_ITEM
    {
        size_t                messageIndex = 0;
        wxRect                bubble;
        std::vector<wxString> lines;     ///< en los pasos de la IA: título, datos y resultado
        std::vector<wxString> detail;
        std::vector<wxString> summary;
        RICH_TEXT             text;      ///< en todos los demás
        wxPoint               origin;    ///< dónde empieza el texto
        size_t                length = 0;    ///< con cuántas letras se colocó, en qué ancho y
        int                   fit = 0;       ///< si aún llegaba: si nada cambia, vale otra vez
        bool                  partial = false;
        wxRect                copy;      ///< botón de copiar el mensaje; vacío si no lleva
    };

    /// Un punto del texto de la conversación: mensaje colocado, línea y letra.
    struct TEXT_POS
    {
        size_t item = 0;
        size_t line = 0;
        size_t col = 0;

        auto operator<=>( const TEXT_POS& ) const = default;
    };

    void onPaint( wxPaintEvent& aEvent );
    void onSize( wxSizeEvent& aEvent );
    void onMouse( wxMouseEvent& aEvent );
    void onCharHook( wxKeyEvent& aEvent );
    void onRightUp( wxMouseEvent& aEvent );

    /// Letra más cercana a un punto de la vista (sin desplazar).
    TEXT_POS textAt( const wxPoint& aPos ) const;
    wxString selectedText() const;
    wxString messageText( const CHAT_MESSAGE& aMessage ) const;
    wxString allText() const;
    void     clearSelection();
    void     paintSelection( wxGraphicsContext* aGc, size_t aItem ) const;

    CHAT_MESSAGE* findStep( int aStep );
    bool          stepRunning() const;
    void          paintStep( wxGraphicsContext* aGc, const LAYOUT_ITEM& aItem, bool aLast );
    void          changed();

    void relayout();
    void scrollToEnd();
    bool atEnd() const;

    /// Botón redondo para bajar al final, en la vista; vacío si ya se ve.
    wxRect endButton() const;
    void paintEmpty( wxGraphicsContext* aGc, const wxSize& aSize );
    void paintLoading( wxGraphicsContext* aGc, const wxSize& aSize );

    wxString                  m_subtitle;
    std::vector<wxString>     m_examples;
    std::vector<CHAT_MESSAGE> m_messages;
    std::vector<LAYOUT_ITEM>  m_layout;
    mutable RICH_FONTS        m_fonts;
    std::string               m_pressedLink;   ///< enlace sobre el que se bajó el botón
    std::vector<wxRect>       m_exampleRects;
    wxString                  m_footer;
    wxRect                    m_footerRect;     ///< donde quedó pintado
    bool                      m_hoverFooter = false;
    int                       m_hoverExample = -1;
    int                       m_contentHeight = 0;
    bool                      m_busy = false;
    bool                      m_dirty = false;      ///< hay texto nuevo sin colocar
    wxRect                    m_busyRect;      ///< sitio de la marca animada, sin desplazar
    bool                      m_follow = true; ///< la vista baja con lo nuevo; no, si se subió a leer
    wxTimer                   m_busyTimer;
    bool                      m_loading = false;
    wxTimer                   m_loadTimer;
    wxTimer                   m_introTimer;         ///< la pantalla vacía entra poco a poco
    wxLongLong                m_introAt = 0;
    wxLongLong                m_busySince;
    wxLongLong                m_quietSince;    ///< desde cuándo no llega nada: la IA piensa
    SLIM_SCROLL               m_scroll;
    TEXT_POS                  m_anchor;        ///< donde empezó la selección
    TEXT_POS                  m_caret;         ///< y donde va
    bool                      m_selecting = false;
    int                       m_hoverCopy = -1;
    bool                      m_hoverEnd = false;
    int                       m_copied = -1;   ///< mensaje recién copiado: su botón lo confirma
    wxTimer                   m_copiedTimer;
};


class AI_ENGINE;
class ASK_CARD;
class CANVAS_LINK;
class MODEL_PICKER;
class PROBLEM_LIST;


/// Un proveedor del catálogo del motor (providers/catalog.json).
struct PROVIDER_INFO
{
    std::string id;            ///< con otra cuenta del mismo, «gemini#2»
    wxString    name;
    wxString    account;       ///< el sobrenombre que le puso la persona
    wxString    brand;         ///< el nombre del catálogo, si name lleva el sobrenombre
    std::string auth;          ///< "api_key", "chatgpt_login", "none"
    std::string status;        ///< "planned" si aún no está disponible
    std::string defaultModel;
    std::string kind;          ///< "anthropic", "openai_compat", "openai_responses"
    wxString    keyUrl;        ///< dónde se consigue la clave
    bool        hasEnvKey = false;
    bool        signedIn = false; ///< ya entró en su cuenta (ChatGPT)

    bool NeedsKey() const { return auth == "api_key"; }

    /// Se entra con la cuenta, en la web del proveedor.
    bool UsesLogin() const { return auth == "chatgpt_login"; }
};


class AI_CHAT_PANEL : public wxPanel
{
public:
    /// Cambió el proyecto o los ajustes: la conversación que toca, ya.
    void Renew();

    /// La de otro proyecto antes de que KiCad acabe de cargarlo. Vacío, una sin proyecto.
    void GoTo( const wxString& aProject );

    /// aManager: es el de la ventana principal, sin lista de problemas y con manos para proyectos.
    explicit AI_CHAT_PANEL( wxWindow* aParent, EDA_BASE_FRAME* aManager = nullptr );
    ~AI_CHAT_PANEL() override;

    CHAT_VIEW* GetChatView() const { return m_view; }

    /// En la ventana principal: enseña lo que la IA investiga.
    bool Researching() const;

    /// Hay algo investigado, se vea o no.
    bool Researched() const;

    /// El botón que enseña o esconde el panel de la derecha; aUseful, si hay algo en él.
    void ShowSideButton( bool aUseful, bool aShown );

    /// Envía el texto de la caja (lo mismo que pulsar Intro o el botón).
    void Send();

    /// Nombre corto del proveedor y el modelo para el botón de la cabecera.
    static wxString ChipLabel( const wxString& aProviderName, const wxString& aModel );

    /**
     * Une el asistente al lienzo del editor: lista de problemas, marcas de color
     * y ventanita de recomendación. aEditor es "pcbnew" o "eeschema".
     */
    void AttachCanvas( EDA_DRAW_FRAME* aFrame, const wxString& aEditor );

    /// Suelta el lienzo. Va antes de que KiCad lo borre.
    void DetachCanvas();
    CANVAS_LINK* CanvasLink() const { return m_canvas.get(); }

    /// Pide al motor la lista de problemas de la placa.
    void RefreshProblems();

    /// Motor de este editor; el panel de herramientas lo usa para simular.
    AI_ENGINE* Engine() const { return m_engine.get(); }

    /// Escribe un mensaje a la IA como si lo hubiera escrito la persona.
    void Ask( const wxString& aText );

    /// Deja el texto en la caja del chat, sin enviarlo, para que la persona lo termine.
    void Prefill( const wxString& aText );

    /// Algo dejó texto en el chat: si el asistente está oculto, hay que mostrarlo.
    std::function<void()> OnNeedVisible;

    /// La IA pide encender la simulación viva con estas redes a la vista.
    std::function<void( const std::vector<std::string>& )> OnShowSimulation;

private:
    void onNewChat( wxCommandEvent& aEvent );
    void newChat();
    void onModelMenu( wxCommandEvent& aEvent );

    /// Abre el selector con el grupo de aFocus primero, o con el que está en uso.
    void onLayoutMenu( wxCommandEvent& aEvent );
    void updateLayoutButton();
    void openPicker( const std::string& aFocus = std::string(), bool aManage = false );
    void providerMenu( const std::string& aProvider );     ///< el «…» de su grupo
    void fillPicker();
    void onPicked( const PICK_ROW& aRow );

    /// Con este ya se puede hablar: tiene clave, sesión, o no los necesita.
    bool connected( const PROVIDER_INFO& aProvider ) const;
    void loadModels( const PROVIDER_INFO& aProvider );
    std::function<void()> announce( const std::string& aProvider );

    /// Para la respuesta en marcha.
    void stopAnswer();

    /// Lo escrito mientras la IA trabaja espera en la cola, encima de la caja.
    void enqueue( const wxString& aText );
    void showQueue();

    /// Envía ya un mensaje de la cola, o todos con -1: la IA deja lo que hace y lo atiende.
    void sendNow( int aIndex );

    /// Parar mientras haya respuesta; enviar o poner en la cola si hay algo escrito.
    bool hasText() const;
    void updateSend();
    void onKeyDown( wxKeyEvent& aEvent );

    /// Pide al motor el catálogo (una vez) y luego llama a aThen, o a aFailed
    /// si el motor no responde (el aviso ya queda en la conversación).
    void withProviders( std::function<void()> aThen, std::function<void()> aFailed = nullptr );

    /// Configura el motor con el proveedor y el modelo. Llama a aThen si salió
    /// bien y a aFailed si falló o la persona no dio la clave.
    void configure( const std::string& aProvider, const std::string& aModel,
                    std::function<void()> aThen, std::function<void()> aFailed = nullptr );

    void chooseProvider( const PROVIDER_INFO& aProvider );
    void pickModel( const PROVIDER_INFO& aProvider );
    /// Con aName pregunta también el sobrenombre.
    bool ensureKey( const PROVIDER_INFO& aProvider, wxString& aKey, wxString* aName = nullptr );
    void forgetKey( const std::string& aProvider );

    /// Entra en ChatGPT por el navegador y, si sale bien, llama a aThen.
    void login( const std::string& aProvider, bool aNewAccount, std::function<void()> aThen );
    void logout( const std::string& aProvider );
    void setSignedIn( const std::string& aProvider, bool aSignedIn );

    /// Muestra un error del motor; si pide entrar otra vez en la cuenta, lo recuerda.
    void showError( const std::string& aProvider, const nlohmann::json& aEvent );
    /// aFromBox: el texto es el de la caja, que se vacía. El de la cola no toca el borrador.
    void sendToEngine( const wxString& aText, bool aFromBox = true );

    /// Trae la conversación guardada del proyecto abierto, si no es la que ya se ve.
    void loadChat( wxString aProject = wxEmptyString );

    /// Enseña una conversación que llega del motor; aAll cambia lo que se ve por ella.
    void showChat( const nlohmann::json& aChat, bool aAll );

    /// Lo que se habló en otra ventana del mismo proyecto aparece también en esta.
    void syncChat();

    /// Un suceso de la respuesta en marcha: del motor de esta ventana o, en la principal, del editor que contesta.
    void onTurn( const nlohmann::json& aEvent );

    /// La ventana principal enseña en vivo lo que se habla en un editor.
    void tellManager( const nlohmann::json& aEvent );
    void onMirrored( const nlohmann::json& aEvent );

    /// Enseña en el dibujo lo que hace la IA, según llegan los sucesos del motor.
    void showWork( const nlohmann::json& aEvent );

    /// En cuanto hay algo dibujado, el dibujo deja de estar tapado por lo que investiga.
    void uncover();

    /// Una hoja o una placa sin nada.
    bool nothingDrawn();

    /// La vista va detrás de la IA, o no. aKeep: lo pidió la persona y vale para las siguientes.
    void follow( bool aOn, bool aKeep );

    /// La IA pide un cambio en el lienzo: se hace y se le contesta.
    void onCanvasOrder( const nlohmann::json& aEvent );

    /// La orden es para el otro editor del proyecto (la placa o el esquema): lo abre y se la pasa.
    nlohmann::json otherEditor( const wxString& aEditor, const nlohmann::json& aOrder );

    /// Le pasa una orden a los otros editores donde trabajó en esta respuesta.
    void tellOthers( const nlohmann::json& aOrder );
    void setBusy( bool aBusy );
    void updateChip();

    const PROVIDER_INFO* findProvider( const std::string& aId ) const;
    wxString             loadKey( const std::string& aProvider ) const;
    void                 loadAccounts();
    void                 saveAccounts() const;
    void                 nameAccounts();
    void                 addAccount( const std::string& aProvider );
    void                 renameAccount( const std::string& aProvider );
    void                 storeKey( const std::string& aProvider, const wxString& aKey );
    void                 loadSettings();
    void                 saveSettings() const;

    /// Archivo del proyecto abierto, o vacío.
    wxString projectFile() const;
    void     updateOptions();        ///< para qué se usa y dónde dibuja, en sus botones
    void     onGoalMenu();
    void     onLookMenu();
    void     linkGitHub( std::function<void()> aLinked = nullptr );
    void     askIdeas( const std::string& aMode = "" );  ///< las sugerencias del chat vacío; con aMode, de quién son
    void     showIdeas();
    void     onIdeasMenu();
    void     chooseIdeas( int aPicked );    ///< las incluidas, ninguna, las de Copilot

    /// Preferencias › Configuración de la IA (ai_settings_menu.h): qué está elegido y elegirlo.
    bool     settingOn( int aId ) const;
    void     onSettingShown( wxUpdateUIEvent& aEvent );
    void     onSetting( wxCommandEvent& aEvent );
    void     askAccount( nlohmann::json aChange );
    void     takeAccount( const nlohmann::json& aEvent );
    void     showQuestions( const nlohmann::json& aEvent );
    wxString boardPath() const;
    wxString  schematicPath() const; ///< vacío fuera del editor de esquemas
    long long reviewStamp( const wxString& aBoard ) const;
    void     showProblems();
    void     showReviewNote();
    void     onProblemsMenu( const wxPoint& aPos );
    void     updateProgress();
    void     onBoardTimer( wxTimerEvent& aEvent );

    CHAT_VIEW*   m_view;
    PLAN_LIST*   m_plan;
    ASK_CARD*    m_ask;
    std::string  m_permit;                  ///< el permiso que espera la tarjeta, si es uno
    FLAT_BUTTON* m_goalButton;
    FLAT_BUTTON* m_lookButton;
    FLAT_BUTTON* m_sideButton;       ///< enseña o esconde el panel de la derecha
    bool         m_sideShown = false;
    int          m_options = -1;     ///< lo que dicen ya esos botones
    std::vector<wxString> m_ideas;   ///< las de Copilot; vacío, las incluidas
    std::string  m_ideasFrom = "own";
    std::string  m_ideasAccount;
    wxString     m_ideasWhy;         ///< por qué no hay de Copilot
    bool         m_ideasReady = false;
    bool         m_fullAccess = false;  ///< escribe sin preguntar
    int          m_keepDays = 30;       ///< lo que duran las bibliotecas sin usar
    int          m_ideasTurn = 0;    ///< solo vale la última respuesta
    double       m_part = 0.0;        ///< lo hecho de la tarea en marcha
    std::unique_ptr<WORK_VIEW> m_work;  ///< los cuadros sobre el dibujo
    bool         m_followAi = true;     ///< la persona quiere que la vista vaya detrás
    bool         m_following = true;    ///< y ahora mismo va
    bool         m_sound = true;
    wxWeakRef<wxWindow>         m_remote;   ///< el chat del editor que contesta, si esta es la principal
    bool                        m_mirroring = false;
    std::vector<nlohmann::json> m_waiting;  ///< lo suyo mientras la principal acaba su propia frase
    std::set<wxString> m_others;        ///< los otros editores donde trabajó en esta respuesta
    long long    m_chatStamp = 0;       ///< cómo estaba la carpeta de conversaciones
    TEXT_BOX*    m_input;
    FLAT_BUTTON* m_send;
    FLAT_BUTTON* m_stop;            ///< solo cuando m_send sirve para la cola
    FLAT_BUTTON* m_modelButton;
    FLAT_BUTTON* m_layoutButton;
    bool         m_sheets = true;     ///< el esquema va en hojas jerárquicas, no en una sola
    wxPanel*     m_queueBox;
    std::vector<wxString> m_queue;  ///< escrito mientras la IA trabaja, sin enviar
    wxString     m_urgent;          ///< lo que se envía en cuanto la IA suelte lo que hace

    wxString m_chatProject;         ///< de qué proyecto es la conversación que se ve
    bool     m_blank = false;       ///< conversación nueva de la que la IA aún no sabe
    bool     m_chatLoaded = false;

    std::unique_ptr<AI_ENGINE> m_engine;
    std::vector<PROVIDER_INFO> m_providers;
    std::string                m_provider;      ///< elegido por la persona
    std::string                m_model;
    bool                       m_configured = false; ///< el motor ya tiene ese proveedor
    bool                       m_busy = false;
    bool                       m_answering = false; ///< el motor ya tiene la pregunta
    bool                       m_inOrder = false;   ///< cambiando de proyecto
    bool                       m_stopped = false;   ///< la persona paró esta respuesta
    bool                       m_failed = false;    ///< esta respuesta acabó en error
    wxString                   m_asked;             ///< preguntado desde el dibujo mientras se preparaba otra cosa
    int                        m_sendTurn = 0;      ///< cambia al parar antes de enviar
    std::map<std::string, std::vector<std::string>> m_models; ///< modelos ya pedidos, por proveedor
    std::map<std::string, std::string> m_modelErrors;         ///< por qué no llegó una lista
    std::set<std::string>      m_loading;                     ///< listas pedidas y sin contestar
    RECENT_MODELS              m_recents;
    RECENT_MODELS              m_hiddenModels;      ///< los que la persona apagó en la lista
    RECENT_MODELS              m_stars;             ///< sus favoritos
    std::set<std::string>      m_folded;            ///< grupos plegados al elegir cuáles salen
    wxWeakRef<MODEL_PICKER>    m_picker;
    std::string                m_pickFocus;
    wxLongLong                 m_pickerClosed = 0;
    size_t                     m_answer = 0;    ///< mensaje que recibe el texto en curso
    bool                       m_hasAnswer = false;

    /// Claves que no se pudieron guardar en el almacén del sistema: solo en memoria.
    std::map<std::string, wxString> m_sessionKeys;
    std::map<std::string, std::string> m_accounts;  ///< sobrenombre de cada cuenta, y las que hay de más (gemini#2)

    PROBLEM_LIST*                m_problemList = nullptr;
    std::unique_ptr<CANVAS_LINK> m_canvas;
    EDA_DRAW_FRAME*              m_frame = nullptr;
    EDA_BASE_FRAME*              m_manager = nullptr; ///< solo en la ventana principal
    DRAWER                       m_drawer;    ///< las manos de la IA en este editor
    wxString                     m_editor;
    std::vector<PROBLEM>         m_allProblems;
    std::vector<PROBLEM>         m_visibleProblems;
    wxString                     m_reviewNote; ///< lo que la revisión no pudo mirar
    std::set<std::string>        m_ignored;   ///< ignorados en esta sesión
    bool                         m_checking = false;
    bool                         m_checkAgain = false;
    bool                         m_turnUsedTools = false;
    CLICK_KEY                    m_clickKey = CLICK_KEY::ALT;
    wxTimer                      m_boardTimer;
    wxString                     m_watchedBoard;
    long long                    m_boardStamp = 0;
    int                          m_retriesLeft = 3;   // reintentos tras un fallo
    bool                         m_boardFailed = false;
};

} // namespace AI_DOCK

#endif // AI_CHAT_PANEL_H
