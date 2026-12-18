# Pendiente (pausado el 18 de diciembre de 2026, 06:15 UTC)

El trabajo se detuvo a pedido de Niko para cuidar su cuota. Aquí queda lo que
falta y lo que quedó a medias, para retomarlo después.

## Cambios (PRs) sin fusionar

KiCad AI se divide en una cadena de cambios. Los #16 a #20 ya están en `main`.
Faltan estos tres, que se fusionan en orden (cada uno contiene al anterior):

| PR | Rama | Qué trae | Estado de las pruebas al pausar |
|---|---|---|---|
| #21 | `claude/kicad-ai-fabricacion` | Pestaña Fabricación (JLCPCB: reglas al DRC, BOM con stock, gerbers/BOM/CPL) | Linux, lógica y motor en verde; Windows no terminó (cancelado al pausar) |
| #22 | `claude/kicad-ai-firmware` | Pestaña Firmware (detectar chip, proyecto, revisar cableado de subida, placa simulada) | Todo en verde, Linux y Windows |
| #23 | `claude/kicad-ai-modulos` | Pestaña Módulos (colocar módulos acoplables, revisar que encajen) | Todo en verde, Linux y Windows |

Para retomar: volver a lanzar la compilación de Windows de #21 (o fusionar #21,
#22 y #23 en orden, porque #22 y #23 ya compilaron en Windows con todo el código
de #21 dentro). Después de fusionar cada uno, cambiar la base del siguiente a `main`.

Arreglos de Windows que ya están en la cadena: `json_common.h` en lugar de
`nlohmann/json.hpp` (el enlace duplicaba nlohmann::json) y un ternario ambiguo en
`ai_fab_page.cpp`. Las pruebas del motor en la nube ahora corren con pytest.

## Lo que falta hacer

- Sondas del simulador sobre el lienzo (hoy las sondas se eligen en el panel).
- Modos de vista del simulador (estilo Circuit Wizard).
- Elegir el proveedor de IA por defecto (decisión de Niko).
- La estructura jerárquica que Niko va a explicar.
- macOS (después de Windows).
- En la nube no hay ESP-IDF ni QEMU: compilar código máquina real y el Wi-Fi en
  vivo del firmware quedan para probar en la PC de Niko.
- Una prueba de `test_sim` (flip-flop digital en ngspice) falla solo en la nube;
  revisar en la PC.

## Lo que hay que validar en la PC de Niko

Todo lo de [VALIDAR_EN_KICAD.md](VALIDAR_EN_KICAD.md). Para la pestaña Módulos,
activar antes el servidor de la API en Preferencias > Plugins.
