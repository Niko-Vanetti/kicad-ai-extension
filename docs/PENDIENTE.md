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

## Revisión local posterior (18 de diciembre de 2026)

- El fallo del flip-flop también se reprodujo en Windows con ngspice 46 de
  KiCad 10.0.8. La instalación por usuario guardaba `ngspice.dll` fuera de
  las rutas de búsqueda y, al indicarla manualmente, faltaba cargar los
  modelos XSPICE. Se corrigieron ambas causas. Las 20 pruebas de `test_sim`
  pasan localmente, incluidas las regresiones de detección y carga.
- También se corrigió el cierre de procesos descendientes en Windows al
  detener QEMU, y se ajustaron las pruebas y la API para las rutas y la
  codificación de Windows. Las pruebas del servidor HTTP y del reenvío TCP
  cierran sus servidores, y las pruebas de colocación ya no dependen de
  marcas de tiempo generadas en el mismo instante.
- Esta revisión no volvió a lanzar el CI remoto. Los PR #21, #22 y #23
  conservan el estado anterior. Queda por comprobar si el fallo de `test_sim`
  en Linux tenía la misma causa. La interfaz de KiCad debe validarse con
  KiCad 10.0.9 o posterior; la versión instalada en esta PC es 10.0.8.
- La emulación de código máquina con QEMU y el Wi-Fi en vivo esperan sus
  pruebas específicas. En la PC existe ESP-IDF en `C:\esp\esp-idf`, pero
  no se ha validado la preparación del entorno ni se ha encontrado QEMU
  instalado. El simulador host se probó con Zig como compilador de la PC.
- La prueba de la lógica C++ de los paneles se compiló y ejecutó con Zig:
  375 de 375 comprobaciones pasaron.
- El conjunto `python -m pytest tests -v` acabó con 344 pruebas aprobadas,
  9 omitidas y ningún fallo (353 casos). Las omitidas son cinco que requieren
  el ejecutable `ngspice` (la biblioteca compartida de KiCad sí se probó), una
  de libqemu de prueba exclusiva de Linux y tres de la placa/Wi-Fi real que
  requieren activar `KICAD_AI_REAL_TESTS=1` y disponer de los medios de prueba.

## Lo que hay que validar en la PC de Niko

Todo lo de [VALIDAR_EN_KICAD.md](VALIDAR_EN_KICAD.md). Para la pestaña Módulos,
activar antes el servidor de la API en Preferencias > Plugins.
