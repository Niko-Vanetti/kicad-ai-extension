# KiCad AI

Extensión para KiCad 10 con un chat de IA que propone el circuito, busca
datasheets, hace los cálculos y, en las próximas fases, dibuja el esquemático,
la PCB y simula. El plan completo está en el Doc
"Extensión de KiCad con IA: plan de arquitectura".

## KiCad AI: la interfaz nueva

La interfaz se está rehaciendo dentro de KiCad, en C++: KiCad AI es el KiCad
estable de siempre, compilado desde su etiqueta, con el asistente a la izquierda
y las herramientas (simulación, componentes, fabricación, firmware y módulos)
abajo, como paneles nativos junto a Propiedades. El diseño aprobado está en
[docs/DISENO_INTERFAZ.md](docs/DISENO_INTERFAZ.md) y cómo compilarlo en
[kicad/README.md](kicad/README.md). El motor en Python de esta carpeta se queda
y es lo que los paneles conectarán en las fases siguientes.

## Estado

Esta es la base (fase 1 del plan):

- Botón en el editor de PCB que abre la ventana del chat.
- Chat con galería de proveedores de IA: Claude, ChatGPT, Gemini, OpenCode y otras
  APIs compatibles con OpenAI, y modelos locales. El selector tiene favoritos, recientes
  y búsqueda, y deja elegir qué modelos salen de cada proveedor.
- Herramientas que ya funcionan: leer la PCB abierta (resumen, huellas, redes,
  longitud de una red) y calculadoras (resistencia de LED, divisor, ancho de
  pista IPC-2221, impedancia de microcinta).
- Búsqueda de datasheets en internet con la búsqueda web de Claude.
- La IA mira las figuras de un datasheet (ejemplo de layout, vías térmicas), si
  el modelo tiene visión.

- Copiloto en vivo: la IA marca en la placa real dónde falta un condensador,
  una bobina o un TVS y por qué; tú apruebas y ella lo coloca en un paso que se
  deshace pidiéndoselo; Ctrl+Z deshace solo lo tuyo (ver `docs/copiloto.md`).

Todavía no escribe el esquemático: la API de KiCad 10 no lo permite.

## Componentes simulados desde datasheets

Pasa a la IA el datasheet de una pieza y crea su modelo de simulación: lee
los valores, ajusta el modelo general de su familia (diodo, MOSFET, BJT,
opamp, LDO) y comprueba en ngspice que cuadre con el datasheet. El modelo se
engancha al símbolo que ya tienes en KiCad con los campos `Sim.*`; no se
crean bibliotecas nuevas.

Los modelos de piezas de fabricante se comparten por defecto con la base
comunitaria [kicad-ai-components](https://github.com/Niko-Vanetti/kicad-ai-components),
para que el siguiente que use esa pieza no repita el trabajo. La primera vez,
la ventana **Componentes** te explica qué se envía (solo el modelo) y qué no
(tu proyecto, el PDF, tus claves), y puedes pedir que te pregunte cada vez.
Las piezas propias, como un semiconductor que inventes, nunca salen de tu
equipo. Detalles en `docs/componentes.md`.

## Instalar KiCad AI (programa completo)

1. Descarga el paquete de la [última versión](https://github.com/Niko-Vanetti/kicad-ai-extension/releases/latest)
   y extráelo en una carpeta nueva.
2. En Windows abre `bin\kicad.exe`. Trae Python y todo lo que usa la IA. En Linux
   (Ubuntu 24.04) hacen falta los paquetes de `kicad/dependencias-ubuntu.txt` y las bibliotecas de KiCad.
3. En Preferencias > Plugins activa el servidor de API y elige tu IA en el asistente.

Convive con el KiCad oficial y usa la misma configuración.

En Windows las bibliotecas de símbolos, huellas y modelos 3D (4 GB) no se
instalan: el programa sabe qué hay en cada una y baja la que uses, de los
repositorios oficiales de KiCad y en su misma versión. En **Preferencias ›
Bibliotecas** ves qué trae cada una antes de bajarla, guardas las que quieras
para trabajar sin internet (también paquetes de fabricantes como Espressif) y
eliges si lo que solo usaste se borra a los 15 días, al mes o nunca.

## Instalar solo el plugin (KiCad 10.0.9 o posterior)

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
| Claude | Clave de API de [Claude Console](https://platform.claude.com/settings/keys). También vale `ant auth login` o la variable `ANTHROPIC_API_KEY` |
| ChatGPT con tu plan | «Entrar con ChatGPT», el inicio de sesión oficial de OpenAI para programas de código abierto. Para cuentas Plus y Pro |
| ChatGPT con clave | Clave de API de [OpenAI](https://platform.openai.com/api-keys) |
| Gemini | Clave de API de [Google AI Studio](https://aistudio.google.com/apikey) |
| OpenCode y demás APIs | Clave de API en el chat o en su variable de entorno |
| Ollama y LM Studio | Sin cuenta: corren en tu equipo |

Las suscripciones de Claude (Pro, Max) y de Google no se usan. Anthropic
[no permite](https://code.claude.com/docs/en/legal-and-compliance) que otras apps encaminen
peticiones por ellas, y las [condiciones de Antigravity](https://antigravity.google/terms)
prohíben usar su inicio de sesión dentro de otros programas. OpenAI sí
[lo ofrece](https://developers.openai.com/siwc/token-sharing-open-source): entras en su web,
KiCad AI nunca ve tu contraseña ni tus conversaciones, y puedes ver el uso o quitar el
permiso en los [ajustes de ChatGPT](https://chatgpt.com/settings/usage).

KiCad AI guarda las claves de API en el almacén seguro del sistema. El permiso de ChatGPT
queda en `~/.kicad-ai/chatgpt.json`: cifrado con tu cuenta en Windows y legible solo por tu
usuario en los demás sistemas.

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

### Varias cuentas de la misma IA

En la lista de modelos, «Añadir otra clave…» guarda una segunda clave del
mismo proveedor con su sobrenombre: «Gemini 4 Helium · Trabajo» y
«Gemini 4 Helium · Casa» salen por separado. Cada clave va en el almacén seguro
del sistema.

### Placas con cualquier forma y archivos de contexto

La IA pregunta el tamaño antes de hacer una placa. Si no es un rectángulo, saca
el contorno de una imagen (enseña el plano con medidas y espera tu visto
bueno), de un DXF o del hueco de una caja en STL o STEP. Los conectores y la
antena quedan en el borde, también si es curvo. Dale una carpeta o un
repositorio público de GitHub en el chat y lo leerá como contexto. Si le
pides que escriba en esa carpeta, antes sale una tarjeta con lo que va a
cambiar: **Permitir**, **Permitir siempre en este proyecto** o **No**. De lo
que reemplaza guarda copia en `~/.kicad-ai/respaldo`. En Preferencias ›
Configuración de la IA › Permisos eliges entre pedir aprobación y acceso completo.

### Tu GitHub

En Preferencias › Configuración de la IA está **Conectar GitHub…**, y la IA también
lo ofrece cuando le pides algo que lo necesita. Se abre tu navegador con la
cuenta que ya tengas abierta, pulsas **Authorize**, eliges a qué repositorios
puede entrar y vuelves a KiCad AI: no hay códigos ni claves que copiar. Con eso
lee tus repositorios y sube tus placas, su código y su documentación, siempre
con tu permiso. Desde ese mismo menú se desvincula.

### Sugerencias para empezar

Con el chat vacío salen unas ideas incluidas, que no gastan nada. Debajo se
pueden quitar o pedir **personalizadas con GitHub Copilot**: las piensa según
los nombres de tus proyectos, con tu cuenta de GitHub, y **consume créditos de
tu plan de Copilot, también del gratis** (una pregunta al día como mucho). La
primera vez descarga el programa oficial de Copilot (160 MB). Nunca usa otra
cuenta de GitHub que haya en el equipo, solo la que conectaste aquí.

### Grabar una placa física por USB

Con la placa enchufada, el panel de Firmware muestra «Placa conectada» y el
botón **Grabar en la placa**. Verla no abre el puerto ni la reinicia. Al
grabar, KiCad AI compila el código, pregunta al chip qué es (si no es el del
proyecto no graba), escribe el programa sin borrar los datos guardados (NVS) y
deja abierta su consola, en los dos sentidos. La IA hace lo mismo con
`firmware_devices` y `firmware_flash`, solo cuando se lo piden.

No hay que instalar nada: la primera vez descarga arduino-cli, el núcleo de
Espressif y el compilador de ese chip (unos 400 MB, en `~/.kicad-ai/esp`), con
sus huellas SHA-256 fijas en el repositorio. Cubre ESP32, S2, S3, C3, C5, C6,
H2 y P4, con sketches de Arduino y proyectos de ESP-IDF; los que usan
`EMBED_FILES` o `idf_component.yml` necesitan ESP-IDF instalado.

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
kicad_ai/live/     copiloto en vivo: la IA marca y edita la PCB abierta contigo
providers/         capa de proveedores de IA, separable (no depende de KiCad)
firmware/          compilar, revisar la subida, emular ESP32; puente de pines (no depende de KiCad)
kicad_ai/components/  componentes simulados: familias, ajuste, base comunitaria
ui/index.html      ventana del chat
ui/live.html       ventana del copiloto en vivo (docs/copiloto.md)
ui/componentes.html  ventana Componentes (biblioteca y permiso para subir)
community/         plantilla del repositorio de la base comunitaria
docs/              diseño, licencias y pasos para publicar
ui/fab.html        ventana de fabricación (BOM, stock, sustitutos)
kicad_ai/fab/      reglas de fábrica, BOM/CPL, stock, sustitutos, gerbers
tests/             pruebas sin red ni KiCad
kicad/             KiCad AI: paneles nativos en C++ y parches sobre KiCad estable
```

`providers/` no importa nada de KiCad, así que se puede copiar dentro de
TraceAgent cuando llegue la integración.

## Simulador del circuito

El botón **Abrir simulador** de la ventana del chat abre la ventana del
simulador. El chat usa las mismas herramientas (`sim_*` y `esd_*`), así que lo
que pide la IA se ve en esa ventana. Corre con ngspice: la biblioteca que trae
KiCad 10 o, si no la encuentra, el programa `ngspice` (ruta propia en
`KICAD_AI_NGSPICE`).

- Modos de vista, uno a la vez: voltaje, corriente (positiva y negativa, con
  sentido convencional o de electrones), lógica, osciloscopio, multímetro
  (también frecuencia, periodo y ciclo útil), tiempos, ESD y placa.
- Placa real (`board_*`): lee la PCB abierta en KiCad o un `.kicad_pcb` y
  simula sobre su cobre: cada trozo de pista con su R, L y C, cada vía entre
  capa y capa, cada relleno por capa. El osciloscopio y el multímetro miden
  en pads, pistas y vías de cualquier capa, y entre capas
  (`v([via@x,y:F.Cu],[via@x,y:B.Cu])`).
- Revisión de la placa: desacoplo, corriente por pista (IPC-2152), ESD y
  TVS, carcasas, ferritas y pares. Devuelve recomendaciones como datos
  (posición, net, pieza, valor y motivo), las pinta en rojo o amarillo en la
  ventana y puede dibujarlas en Cmts.User. Nunca coloca componentes.
- Caminos de programación de cada ESP32 (USB, UART con arranque y EN, JTAG)
  hasta los conectores de la placa, para la parte del firmware.
- Stackup y tolerancias del fabricante (`board_fab_rules`): impedancia y
  retardo en el peor caso que garantiza la fábrica.
- Longitud por net (a mano o medida en la PCB): cada ramal se simula como una
  línea de transmisión con el retardo del stackup.
- Descargas electrostáticas: busca dónde poner el TVS en la pista entre el pad
  que se toca y el integrado.
- El simulador no cambia el dibujo: usa el esquemático tal como está y los
  campos de simulación de KiCad 10 (`Sim.*`).

Detalle en `kicad_ai/sim/README.md`.

## Fabricación

Prepara gerbers, BOM, CPL y reglas de DRC con las tolerancias de la fábrica
(JLCPCB primero), revisa stock y propone sustitutos que apruebas tú. No sube
nada ni hace pedidos. Detalles en [docs/fabricacion.md](docs/fabricacion.md).

## Auditoría de placas

`python -m kicad_ai.audit placa.kicad_pcb --cli --md informe.md` revisa la placa contra
normas, límites de la fábrica y buenas prácticas, con fuente y coordenadas. Solo lee.
Ver [docs/auditoria.md](docs/auditoria.md).

## Colocación y ruteo según el datasheet

La IA guarda las reglas de cada datasheet con su cita, comprueba la colocación (un USB-C en el
borde, la antena del ESP32 fuera del centro) y guía un enrutador local que propone una copia
solo si mejora la placa. Ver [docs/colocacion_y_ruteo.md](docs/colocacion_y_ruteo.md).

## Pruebas

```
python -m unittest discover tests
```

No llaman a ninguna API ni necesitan KiCad abierto. Las de simulación usan
ngspice si está instalado y se saltan si no. Las de firmware usan
programas falsos en lugar de idf.py y QEMU, netlists y PCB armadas con los
nombres de pines reales de KiCad, y el simulador `host` con gcc. Para ver el copiloto en vivo
sin KiCad: `python main.py --demo-copiloto`.

`tests/test_network_real.py` enciende la placa de verdad (ESP-IDF + libqemu
con el parche): compila el control web para ESP32 y ESP32-C3, entra por WPA2,
pulsa los botones por HTTP y revisa el GPIO. Corre con
`KICAD_AI_REAL_TESTS=1`.

La lógica de los paneles de KiCad AI tiene sus propias pruebas en C++:

```
c++ -std=c++20 -I kicad/ai_dock kicad/ai_dock/tests/test_ai_dock_logic.cpp -o /tmp/t && /tmp/t
```

Lo que falta comprobar con KiCad 10 abierto está, paso a paso, en
[docs/VALIDAR_EN_KICAD.md](docs/VALIDAR_EN_KICAD.md).

Para contribuir, lee `CONTRIBUTING.md`.

## Licencia

El código es software libre con licencia GPL-3.0-or-later (`LICENSE`):
puedes usarlo, estudiarlo, modificarlo y redistribuirlo, y toda versión
modificada que distribuyas tiene que seguir abierta con la misma licencia.
Los modelos de la base comunitaria usan CC-BY-NC-SA-4.0. Más detalle en
`docs/licencias.md`.

## Seguridad del servidor local

El servidor solo escucha en 127.0.0.1 y cada arranque genera un token
aleatorio que va en la dirección del chat. Sin ese token, ninguna otra página
del navegador puede usar el chat ni las herramientas.
