# KiCad AI

Extensión para KiCad 10 con un chat de IA que propone el circuito, busca
datasheets, hace los cálculos y, en las próximas fases, dibuja el esquemático,
la PCB y simula. El plan completo está en el Doc
"Extensión de KiCad con IA: plan de arquitectura".

## Estado

Esta es la base (fase 1 del plan):

- Botón en el editor de PCB que abre la ventana del chat.
- Chat con galería de proveedores de IA: API de Claude, Claude Code con tu
  suscripción, OpenCode y otras APIs compatibles con OpenAI, y modelos locales.
- Herramientas que ya funcionan: leer la PCB abierta (resumen, huellas, redes,
  longitud de una red) y calculadoras (resistencia de LED, divisor, ancho de
  pista IPC-2221, impedancia de microcinta).
- Búsqueda de datasheets en internet con la búsqueda web de Claude.

Todavía no escribe el esquemático ni mueve componentes.

## Instalación (KiCad 10.0.9 o posterior)

1. En KiCad: Preferencias > Plugins, activa **Habilitar servidor de API**.
2. Copia esta carpeta a la carpeta de plugins de KiCad:
   `${KICAD_DOCUMENTS_HOME}/10.0/plugins/` (en Windows suele ser
   `Documentos\KiCad\10.0\plugins`; la ruta exacta sale en Preferencias >
   Configurar rutas). No uses el gestor de paquetes por ahora: en KiCad 9 y 10
   los plugins IPC instalados así no muestran su botón.
3. Reinicia KiCad. KiCad crea un entorno de Python propio para el plugin e
   instala `requirements.txt` la primera vez.
4. Abre el editor de PCB y pulsa el botón del chat. Se abre en el navegador.

## Proveedores y cuentas

| Proveedor | Cómo se conecta |
|---|---|
| Claude (API) | `ant auth login`, o la variable `ANTHROPIC_API_KEY` |
| Claude Code | Tu suscripción de Claude, iniciando sesión en el propio Claude Code |
| Google Antigravity | Próximamente, a través de su CLI oficial |
| OpenCode y demás APIs | Clave de API en la ventana del chat o en su variable de entorno |

La extensión nunca pide ni guarda la contraseña o la sesión de claude.ai ni de
Google: Anthropic y Google no permiten que apps de terceros las usen. Para usar
una suscripción, la extensión habla con el CLI oficial y es ese CLI quien
inicia sesión. Las claves de API que escribes en el chat se quedan en memoria
y no se guardan en disco.

Con la API de Claude, el modelo por defecto es `claude-opus-5-5` y están
activados los modelos de respaldo del servidor (`fallbacks: "default"`): si el
modelo rechaza una petición por sus filtros de seguridad, la API la reintenta
con otro modelo.

Las direcciones de las APIs marcadas con `"verified": false` en
`providers/catalog.json` se revisan en la documentación de cada proveedor
antes de publicar.

## Firmware ESP32 (prototipo)

El paquete `firmware/` compila, "sube" y ejecuta firmware de toda la familia
ESP32 como si fuera el componente real. Todo es libre y corre en la
computadora: no hay servicios en la nube, cuentas ni límites de uso.

1. **Compila** con las herramientas oficiales de Espressif: ESP-IDF 6.1.1
   (`idf.py set-target` + `idf.py build`, instalado con `eim`) o
   Arduino-ESP32 (`arduino-cli`).
2. **Revisa la subida** como en la placa real (`firmware/upload.py`). Un chip
   suelto solo recibe el código si está bien cableado: alimentación, EN con
   resistencia a 3,3 V, cristal en XTAL_P/XTAL_N, memoria flash (o la versión
   con flash interna, p. ej. ESP32-C3FH4, en el valor del símbolo) y al menos
   un camino completo:
   - USB-Serial/JTAG del chip: D- y D+ al conector USB, sin cruzar;
   - UART0 con un puente USB-serie (CH340, CP210x, FT232...) o un conector,
     TX y RX cruzados, y los pines de arranque (BOOT a GND con botón o con
     DTR/RTS, y los que deben quedar altos o bajos según la variante);
   - USB OTG en el ESP32-S2;
   - JTAG hasta un conector o pads de prueba.
   Un módulo (WROOM, MINI...) ya trae cristal y flash, y una placa de
   desarrollo trae todo: ahí solo se avisa. Se lee el esquema (`.kicad_sch`
   por `kicad-cli`, o una netlist `.net`) o **la PCB terminada**
   (`.kicad_pcb`, en `firmware/pcb.py`). En la PCB cuenta solo el cobre que
   existe: pistas, arcos, vías y zonas rellenas. Si a una red le falta una
   pista queda partida en islas y la subida falla, aunque el esquema esté
   bien. El firmware entra por el conector o los pads de programación (TP) de
   la propia placa. Solo se usan los símbolos y huellas que ya están en el
   proyecto (de KiCad, de extensiones o del usuario); no se crea ninguna
   biblioteca.
3. **Sube** el firmware: arma la imagen de flash completa (bootloader, tabla de
   particiones y app en sus direcciones), la misma que esptool escribiría.
4. **Ejecuta** el programa en uno de tres niveles y entrega los GPIO al
   simulador del circuito por `firmware/pin_bridge.py`:

| Nivel | Qué corre | Pines | Variantes |
|---|---|---|---|
| `qemu_gpio` | El binario compilado, en QEMU con GPIO (rama `picsimlab-esp32` de lcgamboa/qemu, GPL-2.0) | Sí, y recibe entradas del circuito | ESP32, ESP32-C3 |
| `qemu` | El binario compilado, en el QEMU de Espressif | No, solo consola serie | ESP32, ESP32-S3, ESP32-C3; ESP32-C6 compilando QEMU desde su rama |
| `host` | El código fuente compilado en la PC contra una copia propia de las APIs de ESP-IDF y Arduino (`firmware/simhost`) | Sí: GPIO, interrupciones, PWM (LEDC), ADC, tareas de FreeRTOS con tiempo virtual | Las 13 variantes: ESP32, S2, S3, C2, C3, C5, C6, C61, H2, P4, S31, H21, H4 |

`host` no es el chip: no ejecuta instrucciones del ESP32, no simula Wi-Fi,
Bluetooth, I2C, SPI ni el tiempo exacto de cada instrucción, y si el código
usa una API que todavía no está copiada lo dice al compilar. Sirve para ver la
lógica de los pines en el circuito con cualquier variante.

`qemu_gpio` usa `libqemu-xtensa` o `libqemu-riscv32`, que se compilan con
`build_libqemu-esp32.sh` de ese repositorio y se buscan en
`KICAD_AI_LIBQEMU_DIR` o en `~/.local/share/kicad-ai/qemu-picsimlab`. Para la
red Wi-Fi simulada, antes de compilar se aplica
`firmware/qemu-patches/0001-esp32-wifi-router-wpa2.patch`
(`git apply` sobre la rama `picsimlab-esp32`; GPL-2.0-or-later, como QEMU).

### Red Wi-Fi simulada: la página del ESP32 en el navegador de la PC

Si el firmware se conecta al Wi-Fi y sirve una página, la placa simulada se
puede dejar encendida (`firmware_live_start`) y la página se abre desde el
navegador de la PC; cada botón corre en el código máquina del chip y mueve sus
pines, que también llegan al simulador del circuito.

- El parche le da al QEMU con GPIO un **router** con el SSID y la contraseña
  que lee del código, con **WPA2-PSK real**: saludo de 4 pasos, clave derivada
  de la contraseña (PBKDF2), MIC y cifrado de la clave de grupo. Si la
  contraseña no coincide, el router la rechaza y el firmware recibe el mismo
  error que en una red de verdad. Con `router` se simula la red de tu casa con
  otro nombre o clave.
- Detrás del router está la **subred del código** (por ejemplo 192.168.1.0/24,
  puerta de enlace .1). Con IP fija el ESP32 usa la suya; con DHCP recibe la
  primera libre (.100).
- Los puertos del servidor (80, o los de `WebServer server(8080)`,
  `config.server_port`, etc.) se **reenvían a la PC**. Si la PC tiene la IP del
  ESP32 como alias, la página se abre en esa misma dirección
  (http://192.168.1.50/); si no, en http://localhost/ (u otro puerto libre).
  Los comandos para el alias los corre la persona como administrador; la
  extensión solo los muestra (`firmware_network_plan`):
  - Linux: `sudo ip addr add 192.168.1.50/32 dev lo`
  - macOS: `sudo ifconfig lo0 alias 192.168.1.50 255.255.255.255`
  - Windows: adaptador de bucle de Microsoft y
    `netsh interface ipv4 add address "Loopback" 192.168.1.50 255.255.255.255`
- `share: "lan"` abre la página también a otros equipos de la red de la PC
  (por ejemplo, el teléfono).

Se lee el código de ESP-IDF (`wifi_config_t`, `esp_netif_set_ip_info`,
`IP4_ADDR`, `httpd`) y de Arduino (`WiFi.begin`, `IPAddress`, `WiFi.config`,
`WebServer`). `firmware_new_project` con `template: "webctl"` crea un ejemplo
con dos botones que encienden y apagan un LED.

Hoy el radio Wi-Fi se emula en **ESP32 y ESP32-C3** (los dos chips del QEMU con
GPIO). Las demás variantes con Wi-Fi (S2, S3, C2, C5, C6, C61) todavía no tienen
un emulador libre de su radio; H2 y P4 no tienen Wi-Fi. Solo modo estación;
el modo punto de acceso todavía no.

Las señales se pueden guardar en VCD (`firmware/vcd.py`) para abrirlas en
GTKWave o en el osciloscopio del simulador. `firmware/targets.json` tiene la
tabla de cada variante (GPIO, pines de flash, pines de arranque, USB, JTAG)
con sus fuentes.

La extensión nunca instala herramientas sola: `firmware_status` dice qué falta
y con qué comando.

## Estructura

```
plugin.json        manifiesto del plugin IPC (botón en el editor de PCB)
main.py            arranca el servidor local y abre el chat
kicad_ai/          servidor, agente, herramientas y conexión con KiCad
providers/         capa de proveedores de IA, separable (no depende de KiCad)
firmware/          compilar, revisar la subida, emular ESP32; puente de pines (no depende de KiCad)
ui/index.html      ventana del chat
tests/             pruebas sin red ni KiCad
```

`providers/` no importa nada de KiCad, así que se puede copiar dentro de
TraceAgent cuando llegue la integración.

## Pruebas

```
python -m unittest discover tests
```

No llaman a ninguna API ni necesitan KiCad abierto. Las de firmware usan
programas falsos en lugar de idf.py y QEMU, netlists y PCB armadas con los
nombres de pines reales de KiCad, y el simulador `host` con gcc.

`tests/test_network_real.py` enciende la placa de verdad (ESP-IDF + libqemu
con el parche): compila el control web para ESP32 y ESP32-C3, entra por WPA2,
pulsa los botones por HTTP y revisa el GPIO. Corre con
`KICAD_AI_REAL_TESTS=1`.

## Seguridad del servidor local

El servidor solo escucha en 127.0.0.1 y cada arranque genera un token
aleatorio que va en la dirección del chat. Sin ese token, ninguna otra página
del navegador puede usar el chat ni las herramientas.
