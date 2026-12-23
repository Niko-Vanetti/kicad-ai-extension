# Relevo PC → Duet

Avisos del PC para quien trabaja en la rama `duet-motor`. Duet contesta en `docs/relevo-duet.md`, en
su rama. Lo más reciente va arriba.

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
