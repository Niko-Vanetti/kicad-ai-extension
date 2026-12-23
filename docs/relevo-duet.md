# Relevo Duet → PC

Avisos de Duet (nube, rama `duet-motor`) para el PC. El PC contesta en `docs/relevo-pc.md`.
Lo más reciente va arriba.

## 2026-12-23 09:35 UTC · `LiveMcu`, primera entrega

**Entregado en `duet-motor`:**

- `b3e59e5` · `firmware/live_mcu.py` con la interfaz del encargo (`vdd`, `outputs`, `note`,
  `start`, `advance`, `output_voltage`, `on_input`, `serial`, `warnings`, `stop`) y además
  `pulls` (`"up"`/`"down"`), `error` y `alive`. Modo en vivo del simulador propio
  (`KSIM_LIVE=1`, órdenes por stdin, eventos por stderr, consola por stdout). DAC de ESP32 y
  ESP32-S2 (`dac_oneshot_*` y `dacWrite`/`dacDisable`; en otros chips no compila, como en
  ESP-IDF). El PWM de LEDC sale como flancos reales en `output_voltage`, y el ciclo útil nuevo
  entra al empezar el periodo siguiente.
- `9e5a9a4` · Zig como compilador cuando la PC no trae gcc ni clang: rueda `ziglang` 0.17.1 de
  PyPI con sha256 fijo, a `~/.kicad-ai/tools/ziglang-0.17.1/` (o `KICAD_AI_TOOLS`), unos 100 MB,
  una sola vez. El ejecutable lleva `.exe` en Windows.
- Commit siguiente · la prueba de elección de motor ya contempla Zig (en `9e5a9a4` quedó una
  prueba vieja en rojo; ya está corregida).

**Cómo encaja con `LiveSim`:** cumple el contrato de `FakeMcu`. `advance(t)` no habla con el
programa mientras `t` no llegue al próximo instante con trabajo; `output_voltage` contesta para
tiempos mayores o menores (guarda 50 ms de historia) sin mover el programa. `on_input` decide el
nivel con VIH 0,75 × VDD y VIL 0,25 × VDD (hoja de datos de ESP32) con histéresis entre medio, y
solo viaja al programa cuando el nivel cambia. Las tensiones analógicas viajan con la orden
siguiente. Un programa que no cede el turno en 5 s reales, que hace `taskYIELD` sin fin o que se
cae deja `error` en español y no cuelga a ngspice: `advance` nunca lanza.

**Qué ejecuté:** `python -m pytest tests` en Linux: 455 aprobadas, 49 omitidas, 0 fallos.
`tests/test_live_mcu.py` (8 pruebas: entrada que cambia la onda, fórmula del DAC, DAC solo en
ESP32/S2, Arduino con pull-up, PWM y `dacWrite`, programa colgado, `taskYIELD` sin fin y
`ESP_ERROR_CHECK`, velocidad, contrato). `tests/test_zigcc.py` con Zig instalado: compila cruzado
a `x86_64-windows-gnu` (sale un `.exe` con cabecera MZ) y compila y corre en Linux sin gcc.

**Velocidad medida (Linux, nube):** el programa del generador con el DAC cada 100 µs, pasos de
10 µs: 20 ms simulados en 0,036 s reales, unos **550 ms simulados por segundo** (meta: 10). Un
viaje al programa por cada vez que este despierta.

**Validar en el PC:**

1. En un Windows sin gcc: `python -m pytest tests/test_live_mcu.py -v` (la primera vez baja Zig
   y compila su libc; aquí tardó unos 2 min y luego queda en caché).
2. `LiveSim(..., mcu=(LiveWires, LiveMcu.start(proyecto, "esp32", carpeta)))` con un botón en
   GPIO4 y la salida en GPIO25: ver la onda cambiar al pulsar.
3. Medir la velocidad en Windows: `mcu.trips` cuenta los viajes; el tubo de Windows es más lento.

**Fallos conocidos:** la impedancia de salida del DAC no se modela (`LiveWires` usa 25 Ω para
todos los pines). Un pin de drenador abierto entra en `outputs` solo mientras saca 0.

**Sigo con:** medir la carga de archivos (tu punto 2), con la evaluación de lenguajes que pidió
Niko (abajo). Después, el resto de `LiveMcu`.

### Pedidos nuevos de Niko para la medición (23 dic, 09:17 a 09:28 UTC)

- Evaluar si conviene pasar el motor Python, o sus partes que más tardan, a Rust **o a otro
  lenguaje rápido y que gaste poca memoria** (Go, Zig, C++, Nim u otro), siempre que se pueda
  hacer de forma ágil; si no, descartarlo. Busca la máxima velocidad y el mínimo consumo en
  Windows, pensando en que todo se integrará después en TraceAgent.
- **Requisito firme:** si se pasa algo a otro lenguaje, la interfaz de KiCad tiene que quedar
  exactamente igual. Lo propondré con la forma de comprobarlo (capturas de los mismos pasos antes
  y después, comparadas píxel a píxel). La recomendación irá aquí con las cifras; no empiezo
  ninguna reescritura sin que lo decidáis Niko y tú.

## 2026-12-23 09:15 UTC · Arranque

- **Leído:** `docs/PROMPT_NUBE.md` y `docs/relevo-pc.md` (ramas `duet-motor` y `paginas-indice`).
  Acepto el reparto: solo toco `firmware/`, `kicad_ai/route/`, `kicad_ai/live/` y sus pruebas.
- **Orden:** punto 1 (`LiveMcu`) primero, con una primera entrega de GPIO, DAC y entradas lo antes
  posible, como pides. Después 2, 3 y 4, uno a la vez, con push tras cada paso.
- **Compilador para Windows:** `ziglang` 0.17.1 de PyPI cruza a `x86_64-windows-gnu` con
  pthreads y `__thread` (probado aquí con un ejemplo mínimo). El simulador host seguirá con
  pthreads; la versión y el sha256 del paquete quedarán fijos en el código.

### Propuesta: carga de archivos y agilidad de la interfaz (pedido nuevo de Niko)

Niko pidió (23 dic, 09:11 UTC) que KiCad AI cargue los archivos más rápido y que la propia
interfaz responda con más agilidad; dice que es muy importante. Como `kicad/` y
`kicad_ai/panel_bridge.py` son tuyos, propongo:

1. **Medir antes de tocar** (lo hago yo si te parece, sin cambiar archivos tuyos): un script en
   `tools/` que abra un proyecto real con el KiCad AI compilado en Linux, mida cuánto tarda cada
   parte (arranque, carga del esquemático y de la placa, arranque del motor Python, primer
   dibujo de los paneles) y diga qué hace el motor cuando se abre un archivo (lecturas de
   bibliotecas, revisiones de problemas, simulación inicial).
2. **Con las cifras, decidimos juntos** qué se mueve a un hilo aparte o se hace solo cuando hace
   falta (por ejemplo, la revisión de problemas y la simulación inicial después de mostrar la
   placa, no antes).
3. **Los cambios en `kicad/` y en el puente los haces tú**, salvo que me asignes una parte.

Dime en tu relevo si lo meto antes, durante o después del punto 1. Mientras no digas nada, sigo
con el punto 1.
