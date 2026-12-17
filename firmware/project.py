"""Proyectos ESP-IDF para empezar: uno parpadea un GPIO y escribe por la consola;
el otro ("webctl") se conecta al Wi-Fi con IP fija y sirve una página con botones.

El mismo código sirve para toda la familia; la variante se elige al compilar
con `idf.py set-target`.
"""

from __future__ import annotations

import re
from pathlib import Path

_NAME_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_]{0,40}$")

ROOT_CMAKE = """cmake_minimum_required(VERSION 3.22)
include($ENV{{IDF_PATH}}/tools/cmake/project.cmake)
project({name})
"""

MAIN_CMAKE = """idf_component_register(SRCS "main.c" INCLUDE_DIRS ".")
"""

MAIN_C = """#include <stdio.h>
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"
#include "driver/gpio.h"

#define BLINK_GPIO {gpio}

void app_main(void)
{{
    gpio_reset_pin(BLINK_GPIO);
    gpio_set_direction(BLINK_GPIO, GPIO_MODE_OUTPUT);
    int level = 0;
    while (1) {{
        level = !level;
        gpio_set_level(BLINK_GPIO, level);
        printf("GPIO%d=%d\\n", BLINK_GPIO, level);
        vTaskDelay(pdMS_TO_TICKS({period_ms}));
    }}
}}
"""


def create_idf_project(path: Path, name: str = "firmware", blink_gpio: int = 2,
                       period_ms: int = 500) -> list[Path]:
    """Crea el proyecto sin pisar archivos que ya existan. Devuelve los creados."""
    if not _NAME_RE.match(name):
        raise ValueError("El nombre del proyecto solo admite letras, números y _.")
    if not 0 <= blink_gpio <= 63:
        raise ValueError("GPIO fuera de rango.")
    path = Path(path)
    files = {
        path / "CMakeLists.txt": ROOT_CMAKE.format(name=name),
        path / "main" / "CMakeLists.txt": MAIN_CMAKE,
        path / "main" / "main.c": MAIN_C.format(gpio=blink_gpio, period_ms=int(period_ms)),
    }
    created = []
    for file, text in files.items():
        if file.exists():
            continue
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(text, encoding="utf-8")
        created.append(file)
    return created


WEBCTL_CMAKE = """idf_component_register(SRCS "main.c"
                       PRIV_REQUIRES esp_wifi esp_netif nvs_flash esp_http_server
                                     esp_driver_gpio)
"""

WEBCTL_C = r"""// Control web por Wi-Fi: IP fija, una página con dos botones que encienden
// y apagan un LED. Es código ESP-IDF normal, igual que en la placa.
#include <string.h>
#include "freertos/FreeRTOS.h"
#include "freertos/event_groups.h"
#include "esp_wifi.h"
#include "esp_event.h"
#include "esp_netif.h"
#include "esp_log.h"
#include "nvs_flash.h"
#include "esp_http_server.h"
#include "driver/gpio.h"
#include "lwip/ip4_addr.h"

#define WIFI_SSID "{ssid}"
#define WIFI_PASS "{password}"
#define IP_FIJA   "{ip}"
#define GATEWAY   "{gateway}"
#define LED_GPIO  {gpio}

static const char *TAG = "webctl";
static int led = 0;

static const char PAGE[] =
"<!doctype html><html><head><meta charset='utf-8'><title>Control</title></head>"
"<body><h1>Control ESP32</h1><p id='e'>LED: %s</p>"
"<form action='/led' method='post'><button name='v' value='1'>Encender</button>"
"<button name='v' value='0'>Apagar</button></form></body></html>";

static esp_err_t root_get(httpd_req_t *req) {{
    char buf[sizeof(PAGE) + 8];
    snprintf(buf, sizeof buf, PAGE, led ? "encendido" : "apagado");
    httpd_resp_set_type(req, "text/html");
    return httpd_resp_send(req, buf, HTTPD_RESP_USE_STRLEN);
}}

static esp_err_t led_post(httpd_req_t *req) {{
    char body[32] = {{0}};
    int n = httpd_req_recv(req, body, sizeof body - 1);
    if (n > 0) {{
        led = strstr(body, "v=1") != NULL;
        gpio_set_level(LED_GPIO, led);
        ESP_LOGI(TAG, "Botón: LED %s", led ? "encendido" : "apagado");
    }}
    httpd_resp_set_status(req, "303 See Other");
    httpd_resp_set_hdr(req, "Location", "/");
    return httpd_resp_send(req, NULL, 0);
}}

static void on_wifi(void *arg, esp_event_base_t base, int32_t id, void *data) {{
    if (base == WIFI_EVENT && id == WIFI_EVENT_STA_START) esp_wifi_connect();
    else if (base == WIFI_EVENT && id == WIFI_EVENT_STA_DISCONNECTED) {{
        ESP_LOGW(TAG, "Wi-Fi desconectado, reintento");
        esp_wifi_connect();
    }} else if (base == WIFI_EVENT && id == WIFI_EVENT_STA_CONNECTED) {{
        ESP_LOGI(TAG, "Conectado a %s", WIFI_SSID);
    }} else if (base == IP_EVENT && id == IP_EVENT_STA_GOT_IP) {{
        ip_event_got_ip_t *e = data;
        ESP_LOGI(TAG, "IP lista: " IPSTR, IP2STR(&e->ip_info.ip));
    }}
}}

void app_main(void) {{
    gpio_reset_pin(LED_GPIO);
    gpio_set_direction(LED_GPIO, GPIO_MODE_OUTPUT);
    ESP_ERROR_CHECK(nvs_flash_init());
    ESP_ERROR_CHECK(esp_netif_init());
    ESP_ERROR_CHECK(esp_event_loop_create_default());
    esp_netif_t *sta = esp_netif_create_default_wifi_sta();
    esp_netif_dhcpc_stop(sta);
    esp_netif_ip_info_t ip = {{0}};
    ip.ip.addr = ipaddr_addr(IP_FIJA);
    ip.gw.addr = ipaddr_addr(GATEWAY);
    ip.netmask.addr = ipaddr_addr("{netmask}");
    ESP_ERROR_CHECK(esp_netif_set_ip_info(sta, &ip));

    wifi_init_config_t cfg = WIFI_INIT_CONFIG_DEFAULT();
    ESP_ERROR_CHECK(esp_wifi_init(&cfg));
    esp_event_handler_register(WIFI_EVENT, ESP_EVENT_ANY_ID, on_wifi, NULL);
    esp_event_handler_register(IP_EVENT, IP_EVENT_STA_GOT_IP, on_wifi, NULL);
    wifi_config_t wc = {{0}};
    strcpy((char *)wc.sta.ssid, WIFI_SSID);
    strcpy((char *)wc.sta.password, WIFI_PASS);
    wc.sta.threshold.authmode = WIFI_AUTH_WPA2_PSK;
    ESP_ERROR_CHECK(esp_wifi_set_mode(WIFI_MODE_STA));
    ESP_ERROR_CHECK(esp_wifi_set_config(WIFI_IF_STA, &wc));
    ESP_ERROR_CHECK(esp_wifi_start());

    httpd_config_t hc = HTTPD_DEFAULT_CONFIG();
    httpd_handle_t srv = NULL;
    ESP_ERROR_CHECK(httpd_start(&srv, &hc));
    httpd_uri_t r = {{.uri = "/", .method = HTTP_GET, .handler = root_get}};
    httpd_uri_t l = {{.uri = "/led", .method = HTTP_POST, .handler = led_post}};
    httpd_register_uri_handler(srv, &r);
    httpd_register_uri_handler(srv, &l);
    ESP_LOGI(TAG, "Servidor web listo en http://%s/", IP_FIJA);
}}
"""


def _c_string(text: str, what: str, max_len: int) -> str:
    raw = text.encode("utf-8")
    if len(raw) > max_len:
        raise ValueError(f"{what} pasa de {max_len} bytes.")
    if any(ch in text for ch in '"\\\n\r'):
        raise ValueError(f"{what} no puede llevar comillas, barras invertidas ni saltos de línea.")
    return text


def create_webctl_project(path: Path, name: str = "webctl", led_gpio: int = 2,
                          ssid: str = "MiCasa", password: str = "clave-secreta",
                          ip: str = "192.168.1.50", gateway: str = "192.168.1.1",
                          netmask: str = "255.255.255.0") -> list[Path]:
    """Proyecto de control web: Wi-Fi WPA2 con IP fija y una página con dos botones
    (Encender y Apagar) que mueven `led_gpio`. Es código ESP-IDF normal, igual que
    en la placa real; sirve en toda variante con Wi-Fi."""
    import ipaddress
    if not _NAME_RE.match(name):
        raise ValueError("El nombre del proyecto solo admite letras, números y _.")
    if not 0 <= led_gpio <= 63:
        raise ValueError("GPIO fuera de rango.")
    for label, value in (("IP", ip), ("Puerta de enlace", gateway), ("Máscara", netmask)):
        try:
            ipaddress.IPv4Address(value)
        except ValueError as exc:
            raise ValueError(f"{label} no es una dirección IPv4: {value}") from exc
    if password and not 8 <= len(password) <= 63:
        raise ValueError("Una contraseña WPA2 tiene de 8 a 63 caracteres.")
    path = Path(path)
    files = {
        path / "CMakeLists.txt": ROOT_CMAKE.format(name=name),
        path / "main" / "CMakeLists.txt": WEBCTL_CMAKE,
        path / "main" / "main.c": WEBCTL_C.format(
            ssid=_c_string(ssid, "El SSID", 32), password=_c_string(password, "La contraseña", 63),
            ip=ip, gateway=gateway, netmask=netmask, gpio=int(led_gpio)),
    }
    created = []
    for file, text in files.items():
        if file.exists():
            continue
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(text, encoding="utf-8")
        created.append(file)
    return created
