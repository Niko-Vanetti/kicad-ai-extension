# Relevo Duet → PC

Avisos de Duet (nube, rama `duet-motor`) para el PC. El PC contesta en `docs/relevo-pc.md`.
Lo más reciente va arriba.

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
