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

El paquete `firmware/` compila y ejecuta firmware de toda la familia ESP32 como
si lo subieras a la placa real:

1. **Compila** con las herramientas oficiales de Espressif: ESP-IDF
   (`idf.py set-target` + `idf.py build`) o Arduino-ESP32 (`arduino-cli`).
   ESP-IDF se instala y se activa con el ESP-IDF Installation Manager (`eim`).
2. **Sube** el firmware: arma la imagen de flash completa (bootloader, tabla de
   particiones y app en sus direcciones), la misma que esptool escribiría.
3. **Ejecuta** la imagen en un emulador y muestra la consola serie:
   - **Wokwi** (ESP32, S2, S3, C3, C5, C6, C61, H2, P4, S31): simula GPIO y
     periféricos. Corre en la nube de Wokwi, así que el firmware se sube allí;
     necesita `wokwi-cli` y un token en `WOKWI_CLI_TOKEN`.
   - **QEMU de Espressif** (ESP32, S3, C3; C6 compilando QEMU desde su rama):
     local y sin internet, pero no emula los GPIO.
4. **Pines al esquema**: lee la netlist del esquemático con `kicad-cli`, saca
   qué GPIO va a qué red y entrega los flancos de cada pin por
   `firmware/pin_bridge.py` al simulador del circuito.

El ESP32-C2, el ESP32-H21 y el ESP32-H4 se compilan pero no tienen emulador.
`firmware/targets.json` tiene la tabla completa con sus fuentes.

La extensión nunca instala herramientas sola: `firmware_status` dice qué falta
y con qué comando. Los nombres de pines de las placas de Wokwi están sin
comprobar contra una simulación real (`"pins_verified": false`).

## Estructura

```
plugin.json        manifiesto del plugin IPC (botón en el editor de PCB)
main.py            arranca el servidor local y abre el chat
kicad_ai/          servidor, agente, herramientas y conexión con KiCad
providers/         capa de proveedores de IA, separable (no depende de KiCad)
firmware/          compilar, flashear y emular ESP32; puente de pines (no depende de KiCad)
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
programas falsos en lugar de idf.py, QEMU y wokwi-cli.

## Seguridad del servidor local

El servidor solo escucha en 127.0.0.1 y cada arranque genera un token
aleatorio que va en la dirección del chat. Sin ese token, ninguna otra página
del navegador puede usar el chat ni las herramientas.
