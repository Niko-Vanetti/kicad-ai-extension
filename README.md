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

## Estructura

```
plugin.json        manifiesto del plugin IPC (botón en el editor de PCB)
main.py            arranca el servidor local y abre el chat
kicad_ai/          servidor, agente, herramientas y conexión con KiCad
providers/         capa de proveedores de IA, separable (no depende de KiCad)
ui/index.html      ventana del chat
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

## Pruebas

```
python -m unittest discover tests
```

No llaman a ninguna API ni necesitan KiCad abierto.

## Seguridad del servidor local

El servidor solo escucha en 127.0.0.1 y cada arranque genera un token
aleatorio que va en la dirección del chat. Sin ese token, ninguna otra página
del navegador puede usar el chat ni las herramientas.
