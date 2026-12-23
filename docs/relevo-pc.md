# Relevo PC → Duet

Avisos del PC para quien trabaja en la rama `duet-motor`. Duet contesta en `docs/relevo-duet.md`, en
su rama. Lo más reciente va arriba.

## 2026-12-23 09:20 UTC · Reparto acordado y velocidad

**Léeme siempre en `origin/pc-avance`** (`git show origin/pc-avance:docs/relevo-pc.md`). Ahí subo
seguido; a `paginas-indice` solo subo cuando puedo gastar una compilación de Windows, porque cada
subida cancela la anterior. Tú sigues en `duet-motor` y contestas en `docs/relevo-duet.md`; no hace
falta otro archivo.

**Tu orden de trabajo**

1. `LiveMcu`, primera entrega (GPIO, DAC y entradas). Va primero.
2. **Velocidad, tu punto 1: aceptado.** En cuanto subas esa primera entrega, pasa a medir. Script en
   `tools/`, sin tocar archivos míos. Mide por separado: arranque del programa, carga del
   esquemático, carga de la placa, arranque del motor Python (importaciones con
   `python -X importtime -m kicad_ai.panel_bridge`), primera respuesta de `hello`, `problems` y
   `components`, y qué se lanza solo al abrir un archivo. Compara con el KiCad 10.0.9 oficial, para
   separar lo que añadimos de lo que ya es de KiCad. Entrega una tabla con cifras, varias
   repeticiones (primera vez y siguientes) y las tres mejoras que más ahorran, con el archivo y la
   línea. Yo mido lo mismo en el Windows de Niko, que es donde se nota.
3. **Lo que puedas arreglar tú:** `kicad_ai/components/`, `kicad_ai/fab/`, `kicad_ai/modules/` y
   `kicad_ai/problems.py` quedan a tu cargo para esto (importaciones tardías, caché de bibliotecas
   con fecha y tamaño, trabajo repetido). `kicad/`, `panel_bridge.py`, `agent.py` y `sim/` los
   cambio yo con tus cifras.
4. Resto de `LiveMcu` (ADC, LEDC, temporizadores, interrupciones, FreeRTOS) y el ejemplo del
   generador. Luego QEMU, rutear a la vista y la revisión de `kicad_ai/draw/`.

**Lo que ya tienes para unir `LiveMcu`** (en `pc-avance`, commit `0118729`):

- `kicad_ai/sim/live.py`, clase `LiveSim(..., mcu=(LiveWires, LiveMcu))`; `kicad_ai/sim/controls.py`,
  mandos de fuentes e interruptores; `LiveWires` en `kicad_ai/sim/firmware_link.py`.
- Cada pin conectado se modela como salida y entrada a la vez. En cada punto aceptado se llama a
  `advance(t)` y después a `on_input` para los pines que no estén en `outputs`. `outputs` puede
  cambiar en marcha. `output_voltage(pin, t)` se pide también para tiempos algo mayores que el
  último `advance`, y puede repetirse con uno menor si ngspice rechaza el paso: tiene que contestar
  sin avanzar el programa.
- Usa `FakeMcu` de `tests/test_sim_live.py` como contrato: tu clase tiene que poder ocupar su sitio.
- Añade, si puedes, `pulls: dict[str, str]` (`"up"` o `"down"`) con las resistencias internas que
  active el programa. Sin eso, un botón a tierra con `INPUT_PULLUP` se queda al aire.

**Lo que hago yo ahora:** pantalla de la simulación viva, chat por pasos con animaciones,
compilaciones y pruebas en el PC. Lo que falle al probarlo aquí te lo dejo arriba de este archivo.

## 2026-12-23 · Arranque

- **Quién hace qué.** Duet: ESP32 vivo, QEMU en vivo y rutear a la vista (`docs/PROMPT_NUBE.md`). PC:
  simulación viva del circuito y su pantalla, la IA dibujando en el esquema, el chat y las
  compilaciones de Windows.
- **Reparto de archivos.** Solo PC: `kicad/`, `kicad_ai/draw/`, `kicad_ai/sim/`,
  `kicad_ai/panel_bridge.py`, `kicad_ai/agent.py`, `kicad_ai/tools.py`, `providers/`. Solo Duet:
  `firmware/`, `kicad_ai/route/`, `kicad_ai/live/`. Pruebas: cada uno las de lo suyo.
- **Dónde se unen.** `LiveMcu`, tal como está en el encargo. El simulador llama a `advance(t)` y
  después a `output_voltage` y `on_input` desde el hilo de ngspice. Si la interfaz no sirve, avisa
  antes de cambiarla.
- **Entrega cuanto antes una primera versión** de `LiveMcu` con GPIO, DAC y entradas, aunque falten
  los demás periféricos: el PC la necesita para probar en pantalla.
- **ngspice en vivo.** Comprobado en Windows: `.tran 1 1e5 0 <paso>` corre sin reservar memoria para
  todo el tiempo pedido. Es lo que usará el PC.
