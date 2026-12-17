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

- Copiloto en vivo: la IA marca en la placa real dónde falta un condensador,
  una bobina o un TVS y por qué; tú apruebas y ella lo coloca en un paso que se
  deshace con Ctrl+Z (ver `docs/copiloto.md`).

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

## Estructura

```
plugin.json        manifiesto del plugin IPC (botón en el editor de PCB)
main.py            arranca el servidor local y abre el chat
kicad_ai/          servidor, agente, herramientas y conexión con KiCad
kicad_ai/live/     copiloto en vivo: la IA marca y edita la PCB abierta contigo
providers/         capa de proveedores de IA, separable (no depende de KiCad)
kicad_ai/components/  componentes simulados: familias, ajuste, base comunitaria
ui/index.html      ventana del chat
ui/live.html       ventana del copiloto en vivo (docs/copiloto.md)
ui/componentes.html  ventana Componentes (biblioteca y permiso para subir)
community/         plantilla del repositorio de la base comunitaria
docs/              diseño, licencias y pasos para publicar
ui/fab.html        ventana de fabricación (BOM, stock, sustitutos)
kicad_ai/fab/      reglas de fábrica, BOM/CPL, stock, sustitutos, gerbers
tests/             pruebas sin red ni KiCad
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
- No crea componentes ni bibliotecas: usa el esquemático tal como está y los
  campos de simulación de KiCad 10 (`Sim.*`).

Detalle en `kicad_ai/sim/README.md`.

## Fabricación

Prepara gerbers, BOM, CPL y reglas de DRC con las tolerancias de la fábrica
(JLCPCB primero), revisa stock y propone sustitutos que apruebas tú. No sube
nada ni hace pedidos. Detalles en [docs/fabricacion.md](docs/fabricacion.md).

## Pruebas

```
python -m unittest discover tests
```

No llaman a ninguna API ni necesitan KiCad abierto. Las de simulación usan
ngspice si está instalado y se saltan si no. Para ver el copiloto en vivo
sin KiCad: `python main.py --demo-copiloto`.

Lo que falta comprobar con KiCad 10 abierto está, paso a paso, en
[docs/VALIDAR_EN_KICAD.md](docs/VALIDAR_EN_KICAD.md).

Para contribuir, lee `CONTRIBUTING.md`.

## Licencia

El código es software libre con licencia GPL-3.0-or-later (`LICENSE`):
puedes usarlo, estudiarlo, modificarlo y redistribuirlo, y toda versión
modificada que distribuyas tiene que seguir abierta con la misma licencia.
Los modelos de la base comunitaria usan CC-BY-SA-4.0. Más detalle en
`docs/licencias.md`.

## Seguridad del servidor local

El servidor solo escucha en 127.0.0.1 y cada arranque genera un token
aleatorio que va en la dirección del chat. Sin ese token, ninguna otra página
del navegador puede usar el chat ni las herramientas.
