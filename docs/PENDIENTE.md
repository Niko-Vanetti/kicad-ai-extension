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

## Estado de la arquitectura

La arquitectura vigente es el fork C++ integrado en los editores de esquemas
y PCB, con el asistente a la izquierda y las herramientas e instrumentos abajo.
Las sondas de tensión y las puntas del multímetro ya se vinculan al lienzo.
El circuito de CI prepara distribuciones de Windows y Linux y publica una
versión cuando ambas compilaciones del mismo commit terminan correctamente.
La ventana principal avisa de cada versión nueva, la descarga verificada y la
instala al reiniciar, con vuelta atrás si no arranca. En Linux falta probar el
reemplazo en un equipo real; de la 1.0.0 se pasa extrayendo el paquete a mano.

La selección del proveedor predeterminado y la estructura jerárquica siguen
siendo decisiones de Niko. Los modos de vista sobre el esquema y macOS carecen
de una especificación ejecutable en las notas disponibles. La validación
visual del editor y la publicación del circuito de CI requieren ejecutar
las compilaciones completas. No se han marcado como verificadas.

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
- El simulador host se probó con Zig como compilador de la PC.
- La prueba de la lógica C++ de los paneles se compiló y ejecutó con Zig:
  375 de 375 comprobaciones pasaron.
- El conjunto `python -m pytest tests -v` acabó con 344 pruebas aprobadas,
  9 omitidas y ningún fallo (353 casos). Las omitidas son cinco que requieren
  el ejecutable `ngspice` (la biblioteca compartida de KiCad sí se probó), una
  de libqemu de prueba exclusiva de Linux y tres de la placa/Wi-Fi real que
  requieren activar `KICAD_AI_REAL_TESTS=1` y disponer de los medios de prueba.

### Pruebas con las herramientas reales (misma PC)

- **6.1:** ESP-IDF 6.1.1 está en `C:\esp\esp-idf`. El entorno Python que
  venía instalado apunta a `C:\Espressif\tools\python\python.exe`, que no
  existe en esta PC, y `eim list` no encuentra versiones. Para la prueba se
  creó un entorno Python 3.12 aislado, instalado con
  `tools/requirements/requirements.core.txt` y las restricciones locales
  `C:\esp\tools\espidf.constraints.v6.1.txt`. Se configuraron `IDF_PATH`,
  `IDF_TOOLS_PATH`, `IDF_PYTHON_ENV_PATH` y `PATH` solo en los procesos de
  prueba. Verificación: `python C:\esp\esp-idf\tools\idf.py --version`
  informó `ESP-IDF v6.1.1`; `FirmwareManager.status('esp32c3')` detectó IDF,
  compilador C/C++ y `kicad-cli` al activar ese entorno.
- **6.2:** `FirmwareManager.new_project` y `FirmwareManager.build` compilaron
  un blink real para ESP32-C3 con GCC cruzado 15.2.0, CMake y Ninja. Se
  generaron ELF, aplicación, bootloader y tabla de particiones. Con
  `FirmwareManager.flash` se armó la flash de 2 097 152 bytes.
- **6.4:** se descargó a la carpeta temporal el QEMU portátil oficial
  `esp_develop_9.2.2_20260417` para Windows, desde el manifiesto
  `C:\esp\esp-idf\tools\tools.json`; se verificó su SHA-256. Con
  `FirmwareManager.simulate(proyecto, 'esp32c3', backend='qemu',
  expect_text='GPIO2=0')` arrancó la ROM de ESP32-C3, ejecutó `app_main` y
  registró `GPIO2=1` y `GPIO2=0` por UART. Resultado 0. El proceso se cerró.
  Este backend oficial no entrega las señales de los pines.
- **3.2:** con `kicad-cli` 10.0.8 se exportaron las netlists KiCad y SPICE de
  una copia del ejemplo oficial `v_i_sources`: 36 componentes, 19 redes y
  36 elementos SPICE. Se comprobó la lectura de cobre del ejemplo oficial
  `complex_hierarchy`: 68 huellas, 365 segmentos, 53 redes, 2 capas y unos
  1264,73 mm de pista. La simulación transitoria completa del primer ejemplo
  se interrumpió sin resultado, y sigue pendiente la validación de paneles
  y mediciones desde la aplicación KiCad AI.
- **6.9–6.15:** se generó y compiló el proyecto `webctl` real para ESP32-C3
  con ESP-IDF 6.1.1, incluyendo Wi-Fi y HTTP. La aplicación ocupó 0xd7690
  bytes de una partición de 0x100000; también se creó su flash de 2 097 152
  bytes. El plan de red detectó el Wi-Fi y propuso acceso local y los comandos
  del alias de Windows. `firmware_live_start`
  mostró que falta `libqemu-riscv32`, la variante de lcgamboa con el parche
  del router. No se ejecutó ninguna orden para instalar adaptadores o
  modificar la red de Windows. Esperan la prueba de WPA2, la página servida
  por el ESP32, los GPIO en vivo y el acceso por alias o por teléfono.
- **6.3:** faltan `arduino-cli` y el núcleo Arduino-ESP32 para verificar la
  compilación real. Ninguna de estas pruebas modificó placas del usuario,
  instaló herramientas globalmente o flasheó hardware físico.

## Lo que hay que validar en la PC de Niko

Todo lo de [VALIDAR_EN_KICAD.md](VALIDAR_EN_KICAD.md). Para la pestaña Módulos,
activar antes el servidor de la API en Preferencias > Plugins.

### Revalidación local

- Se repitió pytest con el compilador host de Zig disponible en PATH.
  Resultado: 344 aprobadas y 9 omitidas. La lógica C++ pasó 375/375.
- Se exportó nuevamente el ejemplo oficial v_i_sources mediante KiCad CLI
  10.0.8. Con una directiva transitoria de prueba y ngspice compartido,
  la simulación terminó correctamente y devolvió 28 vectores, con
  hasta 7289 muestras. Se ejecutó en un proceso aislado con límite de 35 s.
- Quedan las comprobaciones de los paneles en KiCad AI compilado y las
  pruebas de Wi-Fi con libqemu parcheada. No se modificaron placas reales.

### Arquitectura y pruebas posteriores

- Actualizador: 5 pruebas unitarias aprobadas y 13 del puente aprobadas.
- Lógica C++: 383 comprobaciones aprobadas.
- La suite completa de Python, antes de incorporar las sondas C++, terminó
  con 349 aprobadas y 9 omitidas.
- Se validaron la sintaxis YAML y Bash de los workflows y la aplicación
  del parche sobre KiCad 10.0.9. El CI remoto y la compilación completa
  del editor no se ejecutaron en esta PC.

## Auditoría y skills (21 de diciembre de 2026)

- Nuevo `kicad_ai/audit.py`: la matriz de 27 filas del manual `niko-pcb`, con límite,
  fuente y clase por hallazgo. Ver [auditoria.md](auditoria.md).
- La regla de DRC del anillo de vía usaba el mínimo de los pads PTH y daba errores
  falsos. Ahora son dos reglas distintas.
- `kicad-cli` y las bibliotecas se encuentran aunque KiCad esté instalado solo para
  el usuario (`%LOCALAPPDATA%\Programs`).
- El aviso de versión nueva ya ignora las etiquetas `.99` de desarrollo. Era la causa
  del issue #24, que se puede cerrar cuando este cambio esté en `main`.
- El motor usa el `kicad-cli`, el ngspice y las bibliotecas del KiCad AI que lo trae;
  ya no hace falta tener otro KiCad instalado.
- Simulación: usa el modo de modelos y el análisis guardados en el proyecto, como KiCad.
  Se detiene a los 60 s de cálculo y muestra lo que lleve. Funcionan 19 de las 20 hojas
  de ejemplo de KiCad 10; `Q17ng` no, porque a su biblioteca le falta el modelo FQP3N30.
- La revisión de ESD de una placa grande bajó de 46 s a 10 s con los mismos resultados.
- Pruebas en Windows con Zig: 375 aprobadas y 15 omitidas; lógica C++, 383 correctas.
- El paquete de Windows se comprueba en GitHub Actions: `kicad/prueba_humo.ps1` abre
  KiCad AI y los editores desde la carpeta que se publica.
- **Sin comprobar:** los pasos de [VALIDAR_EN_KICAD.md](VALIDAR_EN_KICAD.md) sin marcar.
