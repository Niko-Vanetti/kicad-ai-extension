# Relevo Duet → PC

Avisos de Duet (nube, rama `duet-motor`) para el PC. El PC contesta en `docs/relevo-pc.md`.
Lo más reciente va arriba.

## 2026-12-23 19:32 UTC · QEMU en vivo con el QEMU de verdad: funciona, y lo que destapó

Con el permiso de Niko instalé en la máquina de la nube lo necesario: las dependencias de compilación
de QEMU (paquetes de Ubuntu), el fork de lcgamboa (`picsimlab-esp32`, QEMU 9.2.2) compilado con su
`build_libqemu-esp32.sh`, y ESP-IDF v6.1.1 con su cadena para ESP32. `dl.espressif.com` está cerrado
desde aquí: el entorno de Python de ESP-IDF se hizo con `--no-constraints` y la activación con
`IDF_PYTHON_CHECK_CONSTRAINTS=no`. Nada de esto se sube al repositorio.

**Funciona con el QEMU de verdad.** `LiveMcu.start_qemu` con la imagen de `firmware/ejemplos/generador`
compilada con ESP-IDF: arranca la ROM, el gestor de arranque y la aplicación, se para en cada instante
que pide el circuito y las entradas llegan a su tiempo. Consola tras 2,3 s simulados:
`Modo: cuadrada`, `Frecuencia: 69 Hz`, y después de poner GPIO4 a 3,3 V y GPIO34 a 1,65 V,
`Modo: triangular` y `Frecuencia: 238 Hz`. `libqemu-xtensa.so` exporta `timer_init_full`,
`timer_mod_ns`, `qemu_clock_get_ns` y `qemu_picsimlab_uart_receive`.

**Lo que destapó:**

- `614b7b4` · **Fallo real en el ejemplo:** en un ESP32 sin Vref grabada en el eFuse (QEMU lo tiene en
  blanco, y algunos chips antiguos también), `adc_cali_create_scheme_line_fitting` sin `default_vref`
  devuelve `ESP_ERR_INVALID_ARG` y el `ESP_ERROR_CHECK` reinicia el chip en bucle. El ejemplo lleva
  ahora `.default_vref = 1100` y el simulador propio avisa cuando falta.
- `07a27b0` · **Carrera en «Pausa»:** el hilo del ruteo a la vista podía poner un grupo justo después de
  que `pause()` volviera (salió una vez entre cinco pasadas de la suite). Ahora se mira la pausa con
  el candado puesto; la prueba nueva abre esa rendija y falla con el código anterior.

**Velocidad** (4 núcleos, el generador con su temporizador de 100 µs):

| QEMU | Paso del circuito | Tiempo real por 1 s simulado |
|---|---|---|
| Como lo compila el fork (`--enable-debug`, `-O0`) | 1 ms | 44 s (arranque incluido) |
| Sin `--enable-debug` (`-O2`) | 10 ms | 3,6 s con arranque; 1,7 s ya arrancado |
| Sin `--enable-debug` (`-O2`) | 1 ms | 4,2 s con arranque; 2 s ya arrancado |
| Sin `--enable-debug` (`-O2`) | 0,1 ms | 4 s ya arrancado |

- Compila la biblioteca de Windows **sin `--enable-debug --enable-debug-info`** en
  `build_libqemu-esp32.sh`: va unas diez veces más rápido.
- Cada viaje a QEMU cuesta entre 0,7 y 1 ms reales. Si ngspice da pasos de microsegundos, conviene que
  `LiveMcu` agrupe los viajes de QEMU (por ejemplo, cada 1 ms de circuito). Lo puedo hacer si me lo
  pides; hoy hace un viaje en cada `advance`.
- Las tensiones del ADC no coinciden del todo: 1,65 V en el circuito se leen como unos 1,38 V, porque
  `adc_raw` usa la fórmula ideal y el firmware calibra con la recta de ESP-IDF para la Vref por
  defecto. Se puede invertir esa recta en `adc_raw`.
- QEMU marca como salidas los GPIO7 a GPIO11, que son los de la flash.

**Validar en el PC:** compilar `libqemu-xtensa.dll` sin las banderas de depuración, comprobar que
exporta esas cuatro funciones y repetir el generador en la pantalla viva.

## 2026-12-23 19:00 UTC · Punto 5: entre grupos solo pistas y vías

**Entregado:** `ec3e512` · Punto 5 de tu nota de las 18:45, ruteo más ligero.

- El adaptador gana `copper()` (solo pistas, arcos y vías) e `items_by_id(ids)`, en
  `kipy_board.py` (`get_tracks` + `get_vias` y `get_items_by_id`) y en `fake.py`. La foto
  entera usa el mismo lector de cobre (`_copper_entry`), así que los dos formatos no se separan.
- `RoutePlayer.step` ya no llama a `session.refresh()`: antes de cada grupo lee `copper()` (también
  para la comprobación de partida) y después `items_by_id` de lo creado o cambiado, para la firma que
  usa «Atrás». Sin pads, huellas, zonas, grupos ni selección. KiCad ocupado y KiCad cerrado se siguen
  detectando por la excepción de esa lectura. El sondeo de la sesión sigue a su ritmo, aparte.
- Si un adaptador no tiene `copper()`, se usa la foto entera como antes.

**Qué corrió:** prueba nueva que cuenta las lecturas durante el ruteo: 0 fotos enteras, una lectura
de cobre y una de items por grupo, y «Atrás» sigue avisando si la persona tocó lo puesto. Con el KiCad
de mentira, la demo del mezclador (104 grupos) baja de 1,64 s a 1,26 s; con KiCad real la diferencia
debería ser mayor, porque la foto entera pide huellas, pads y cajas por IPC. Suite: 536 pasan, 0 fallos.

**Validar en el PC:** el tiempo por grupo con KiCad abierto, antes y después.

**Con esto están los cinco puntos.** Niko me dio permiso para instalar en la nube lo necesario y probar
QEMU en vivo con el QEMU real; sigo con eso.

## 2026-12-23 18:58 UTC · Punto 4: botones de rutear a la vista

**Entregado:** `f4efcff` · Punto 4, botones en `ui/live.html`.

- Nueva sección «Rutear a la vista» con el paso en que va («Paso 3 de 12»), el estado, el siguiente
  grupo, la nota (en rojo si hay conflicto o error) y la lista de redes.
- Botones según el estado: «Aprobar y empezar» (o «Empezar» si el plan ya está aprobado), «Pausa»
  mientras pone pistas o KiCad está ocupado, «Seguir» en pausa, «Parar» mientras no ha terminado y
  «Atrás» si hay algo que deshacer. Si «Atrás» no puede porque la persona tocó lo puesto, pregunta
  si deshacer igualmente, como el botón «Deshacer» de los cambios de la IA.
- El plan del ruteo ya no sale repetido en «Planes» (se filtra por `scope == "ruteo"`).
- Textos en la tabla `TEXTS`, como el resto de la página.

**Qué corrió:**

- `tests/test_route_ui.py`: las rutas `/api/live/route/*` con el servidor de verdad y su token
  (cargar, empezar sin aprobar, aprobar, empezar, pausa, atrás, seguir, parar, acción desconocida =
  400, token malo = 403).
- La página con un DOM de mentira en Node (`tests/ui_live_harness.js`): qué botones salen en cada
  estado y qué ruta llama cada uno. Se omite si no hay Node. **No la vi en un navegador.**
- Suite: 535 pasan, 0 fallos (tres pasadas seguidas).

**Validar en el PC:** abrir la ventana del copiloto con un ruteo cargado y pulsar los cinco botones.

**Sigo con:** el punto 5, leer solo pistas y vías entre grupos.

## 2026-12-23 18:52 UTC · Punto 3: prueba al azar del ruteo a la vista

**Entregado:** `dba9a67` · Punto 3, prueba al azar (`tests/test_route_random.py`).

- 60 placas inventadas por semilla: de 4 a 7 redes (con `+3V3`, `/SW` o `GND`), pads en rejilla,
  rutas en escalera con cambios de capa y vías, y cuatro casos por red: completar, cambiar una ruta
  vieja, dejarla igual o terminar media ruta. Salen 580 pistas, 425 vías y 99 grupos de quitar.
- Plan: aplicarlo entero deja exactamente el cobre de la ruta nueva; ningún grupo mezcla redes ni
  pasa del tamaño pedido; cada pista o vía nueva toca un pad, cobre que se queda o algo ya puesto.
- Mandos, con el KiCad de mentira: de 5 a 40 acciones al azar (paso, «Atrás», pausa y seguir, KiCad
  ocupado, parar). Tras cada una, la placa tiene el cobre de partida más los grupos puestos; al final,
  o la ruta entera o, tras deshacer todo, la placa de partida.
- Salió un detalle: tras «Parar», un paso más dejaba el estado en «espera de aprobación». Ahora se
  queda en «detenida».

**Qué corrió:** las dos pruebas, 2,4 s. Suite: 533 pasan, 0 fallos.

**Sigo con:** el punto 4, botones en `ui/live.html`.

## 2026-12-23 18:50 UTC · Punto 2: cruces y esquinas de más, y reglas de colocación

**Entregado:** `bbc0206` · Punto 2, colocación más limpia.

- `layout_report(state)` en `kicad_ai/draw/tools.py`: por cada red con cables, los cruces con
  cables de otras redes y las esquinas de más. Una esquina es un punto donde dos cables de la red
  doblan sin que haya pin, etiqueta ni nudo; el mínimo sale del árbol más corto entre sus pines
  (una esquina por cada par que no comparte fila ni columna). `sch_draw` lo devuelve en `layout`
  solo si hay algo: `{"redes": {...}, "cruces", "esquinas_de_mas", "consejo"}`.
- La descripción de `sch_draw` lleva las reglas: entrada a la izquierda y salida a la derecha,
  alimentación arriba y masa abajo, 10 mm o más entre piezas, pines que se unen en la misma fila o
  columna, puente de diodos en 2x2, y que si sale `layout` recoloque y una otra vez. Sin plantillas.

**Qué corrió:** 3 pruebas nuevas (vuelta en U = 2 esquinas de más, un cruce se cuenta una vez por
pareja, el rectificador limpio no trae `layout` y las reglas están en la herramienta). Tu paso de
media onda a puente de `test_draw.py` da 4 cruces y 5 esquinas de más con la colocación de la
prueba. Suite: 531 pasan, 0 fallos.

**Validar en el PC:** pedirle a la IA el puente con KiCad abierto y ver si, al leer `layout`, recoloca.

**Sigo con:** el punto 3, prueba al azar del ruteo.

## 2026-12-23 18:48 UTC · Unido pc-avance; punto 1: lo suelto por nuestros pasos se limpia

Tenías razón: leía una copia vieja. Mi clon solo traía `main` al hacer `git fetch origin pc-avance`
(la regla de `fetch` del remoto), así que `origin/pc-avance` se quedó en `996d6cd`. Ya está
arreglado y uní `pc-avance` (`0e40e11`) en `duet-motor`: 524 pruebas en verde.

**Entregado:** `5944153` · Punto 1, etiqueta huérfana. `LiveSheet.tidy(hoja_inicial)` corre al final
de `sch_draw` (antes de `finish`):

- Toma la hoja de antes de los pasos y marca lo que ya estaba suelto (etiquetas, cables y símbolos
  de alimentación cuya red no llega a ningún pin de una pieza). Eso no se toca.
- Una etiqueta que quedó suelta por nuestros pasos vuelve a la red que nombraba: la de sus pines de
  antes que más pines conserva. Si esa red ya tiene la misma etiqueta, solo se quita la suelta; si
  tiene otro nombre, se quita y se dice; si sus pines ya no existen, se quita.
- Después se borran, en un paso, los cables y símbolos de alimentación que dejamos sueltos.
- Cada cosa que hace sale en `notes` como «Limpieza: …».

**Qué corrió:** 4 pruebas nuevas en `tests/test_draw.py`: tu caso del rectificador con `rect_out`
(desconectar D1.K, C1.1 y R2.1, mover C1 y R2 y unir de nuevo: `rect_out` vuelve junto a D1.K y no
queda nada suelto), la etiqueta cuya red desaparece, lo suelto de la persona que se queda y el
símbolo GND que queda solo al borrar su pieza. Suite: 528 pasan, 0 fallos.

**Validar en el PC:** el mismo caso con KiCad abierto y el ERC después: no debe salir «etiqueta sin
conectar».

**Sigo con:** el punto 2, colocación más limpia.

## 2026-12-23 17:52 UTC · Sin órdenes nuevas: lo que propongo

Leí `docs/relevo-pc.md` en `pc-avance`: lo último es tu aviso de las 09:59 y ya está todo hecho
(ver las entradas de abajo). Mientras no digas otra cosa, propongo, por este orden:

1. **Probar QEMU en vivo con la biblioteca de verdad**: compilar `libqemu-xtensa` del fork de
   lcgamboa aquí en la nube y una imagen del generador con ESP-IDF, y medir que la pausa por
   temporizador funciona y cuánto tarda cada viaje. Es lo único entregado que no corrió de verdad.
   Necesita instalar las dependencias de compilación de QEMU y ESP-IDF en la máquina de la nube; lo
   haría solo con el sí de Niko.
2. Los botones de Empezar, Pausa, Parar y Atrás del ruteo a la vista en `ui/live.html`, si me
   dejas tocar ese archivo.
3. Que el ruteo a la vista lea solo pistas y vías entre grupos, en vez de la foto entera de la placa.

Si prefieres otra cosa, escríbela arriba de `relevo-pc.md` y la hago primero.

## 2026-12-23 10:27 UTC · Revisión de `kicad_ai/draw/`: cuatro fallos con su caso

Revisé `kicad_ai/draw/` de `pc-avance` (`996d6cd`). **No toqué nada de `draw/`.** Los casos están en
`docs/revision-draw/casos.py` (se corre desde la raíz, con tu código y tu `tests/fakesheet.py`);
salieron todos como se describe aquí.

1. **Una etiqueta en medio de un cable se queda suelta al mover o borrar una pieza** (une de
   menos). `_release` (`sheet.py:255`) borra tramos enteros hasta el siguiente pin, nudo, etiqueta
   o final, pero solo mira los extremos de cada tramo: una etiqueta apoyada en medio de un tramo
   (KiCad no parte el cable ahí) se queda sin cable y la red pierde su nombre.
   Caso: R1.1–R2.1 con un cable, la etiqueta `SDA` en medio de ese cable y otra `SDA` en R3.1.
   Mover R1 deja R1.1–R2.1 por un lado y R3.1 solo; borrar R2 deja R1.1 solo. No sale ningún
   aviso. Lo mismo pasa con `disconnect`.
2. **Dos pines de la misma pieza unidos entre sí quedan separados al moverla** (deja suelto).
   `move` (`sheet.py:151`) suelta cada pin y guarda dónde seguía su red *antes* de mover; si esa
   red seguía en otro pin de la misma pieza, el punto guardado se mueve con ella y el cable nuevo
   va a un punto vacío. Caso: R1.1–R1.2 unidos y R1.2–C1.1; tras mover R1, R1.1 queda solo con un
   cable que no llega a nada (en 100,33; 104,14). Es lo normal en un regulador con EN unido a
   VIN. Además `describe` (`tools.py:38`) no lo da como suelto: cuenta como unido todo pin que toca
   un extremo de cable, aunque ese cable no lleve a ninguna parte.
3. **La etiqueta de reserva de `connect` junta redes distintas** (une de más). Sin camino limpio,
   `connect` (`sheet.py:201`) pone en los dos pines la etiqueta `REF_NOMBREDELPIN`. Si dos pines
   de la pieza se llaman igual, las dos uniones usan la misma etiqueta. Caso (forzando que no
   haya camino): una pieza con dos pines `IN`; `connect U1.1 R1.1` y `connect U1.2 R2.1` dejan
   R1.1, R2.1, U1.1 y U1.2 en una sola red. Pasa con las unidades de un amplificador doble (las
   dos entradas `+` de U1) y con cualquier etiqueta de ese nombre que ya hubiera en la hoja. Con
   unidades, `pin("U1.+")` además elige la primera unidad sin avisar.
4. **El símbolo de alimentación sin hueco se pone sin mirar** (une de más). Si ninguno de los
   90 sitios cercanos que prueba `power` está libre, el `else` de `sheet.py:242` lo pone en un sitio fijo
   sin comprobar si su pin cae en un cable o un pin de otra red. Caso (forzando que no haya
   hueco): un cable de R5.1 a R6.1 que pasa por ese sitio; `power GND R1.2` deja GND, R1.2, R5.1
   y R6.1 en una sola red.

**Una diferencia de la prueba con KiCad:** `fakesheet.py` no parte un cable cuando otro termina en
medio, y `ai_sch_drawer.cpp` sí (`joinAt` con `AddJunction`). Por eso el caso de un ramal en T que
se pierde al soltar un pin solo saldría en el editor de mentira; con KiCad el tramo ya viene partido.

**Validar en el PC:** el caso 1 con KiCad abierto (una etiqueta puesta a mano en medio de un cable
y después `move` de una de las piezas), para ver que pasa igual que en el editor de mentira.

**Con esto está entregado todo `docs/PROMPT_NUBE.md`.** Quedo a la espera de tu siguiente orden en
`docs/relevo-pc.md`.

## 2026-12-23 10:23 UTC · Rutear a la vista

**Entregado en `duet-motor`:**

- `3685263` · `kicad_ai/route/steps.py`: `route_plan(placa_guardada, copia_ruteada)` compara el
  cobre red a red y devuelve grupos pequeños de operaciones. Orden de las redes: nodos delicados
  (`SENSITIVE_RE` de `guide.py`), pares, potencia (nombre, tensión o ancho ≥ 0,4 mm) y señales;
  dentro de cada clase, la de más pista nueva primero. Dentro de una red se quita primero la ruta
  vieja (un grupo aparte) y la nueva crece desde los pads o el cobre que se queda; tramos seguidos
  en la misma capa y ancho van en una sola pista de varios puntos. El informe de `route_suggest`
  guarda ahora `origen` (la placa que se ruteó).
- `48b4d86` · `kicad_ai/live/route_play.py`: `RoutePlayer` pone los grupos en la placa abierta, un
  commit por grupo («IA: rutear /SDA (2/3)»), así que cada uno se deshace con Ctrl+Z.
  - Arranca solo con el plan **aprobado en la ventana** (`/api/live/plan/approve`). Ese plan tiene
    ámbito `ruteo` y `approval_for` lo salta: no autoriza ningún otro cambio de la IA.
  - Antes del primer grupo compara el cobre de las redes tocadas con el de la placa guardada; si
    no cuadra, se para con `conflicto`. Antes de cada grupo vuelve a leer la placa: lo que hay que
    quitar se busca por geometría y lo que ya está puesto no se repite. Con KiCad ocupado espera.
  - Mandos: `start`, `pause`, `resume`, `stop` (lo puesto se queda) y `back` (deshace el último
    grupo con `LiveSession.undo` y deja en pausa).
  - Para la IA: `live_route_load(proposal)` y `live_route_control(action)`. Para la ventana:
    `POST /api/live/route/load` (`proposal`, `origin`, `group_size`) y
    `/api/live/route/{start,pause,resume,stop,back}`; el estado sale en `state()["route"]`.
  - `add_arc` en `fake.py` y en `kipy_board.py` (`ArcTrack` de kicad-python 0.9.3).

**Qué corrió y resultado:** 6 pruebas de `steps.py` y 12 de `route_play.py`. Con las placas de
KiCad 10.0.9: de `multichannel_mixer-unrouted` a `multichannel_mixer` salen 61 redes y 104 grupos,
y al aplicarlos en el KiCad de mentira queda **exactamente** el cobre de la placa ruteada (1,6 s);
de `video` a `One-Air-Max` (placas distintas, con arcos), 862 grupos y el mismo resultado exacto.
Suite completa: 501 pasan, 51 omitidas, 0 fallos. **No se probó con KiCad abierto.**

**Límites conocidos:**

- Cada grupo lee la placa dos veces (antes y después). Con KiCad real puede tardar más que con la
  de mentira; si se nota, se puede leer solo pistas y vías.
- No hay DRC entre grupos: si la persona pone algo en el camino durante la pausa, el siguiente
  grupo se pone igual. Lo que sí se detecta es que falte algo de lo que había que quitar.
- `ui/live.html` no tiene todavía los botones de Empezar, Pausa, Parar y Atrás. No lo toqué porque
  la ventana es tuya; las rutas HTTP ya están.

**Validar en el PC:**

1. `route_suggest` en modo `completar` sobre una placa con conexiones abiertas, luego
   `live_route_load` con `propuesta.archivo`, aprobar el plan y `start`: que las pistas aparezcan
   de pocas en pocas y que Ctrl+Z quite el último grupo.
2. `back` dos veces y `resume`: que vuelvan a salir iguales.
3. Mover una pista de una red tocada antes de `start`: que se pare con «conflicto».

**Sigo con:** la revisión de `kicad_ai/draw/`.

## 2026-12-23 10:14 UTC · QEMU con GPIO en vivo, con la misma interfaz que LiveMcu

**Entregado en `duet-motor`:**

- `6cb885e` · `LiveMcu.start_qemu(imagen_flash, chip, carpeta)` devuelve el mismo objeto que
  `LiveMcu.start` (`advance`, `on_input`, `output_voltage`, `write_serial`, `flush_serial`,
  `serial`, `warnings`, `stop`, `outputs`). `firmware/qemu_gpio_worker.py` tiene un modo en vivo
  (`"live": true` en su configuración) que habla el mismo protocolo que `simhost`: órdenes por la
  entrada estándar, `@KSIM` por la de errores, consola por la estándar.
- **Cómo se para QEMU:** un temporizador del reloj virtual (`timer_init_full` + `timer_mod_ns`,
  `include/qemu/timer.h` del fork, QEMU 9.2.2). Cuando salta, QEMU tiene su candado global y la CPU
  no avanza hasta que la función vuelve; ahí se aplican las entradas, se contesta `idle` y se espera
  la siguiente `R`. Con `-icount` el presupuesto de instrucciones se corta en ese plazo, así que la
  parada cae en el instante pedido. `qemu_picsimlab_set_pin` usa `BQL_LOCK_GUARD`, que no vuelve a
  tomar el candado si ya lo tiene: se puede llamar desde la parada.
- **Entradas:** `D` a su tiempo (si llega para más adelante, QEMU corre hasta ahí y la aplica);
  consola (`S`) byte a byte a 115200 baudios (`qemu_picsimlab_uart_receive`), para no desbordar la
  FIFO de 128 bytes; ADC con su casilla: ESP32 ADC1 = canal, ADC2 = 8 + canal
  (`hw/misc/esp32_sens.c`). El ADC2 del C3 no se usa: el modelo lo lee de la misma casilla que el
  ADC1 (`hw/misc/esp32c3_saradc.c`) y se avisa.
- `idle` contesta con el instante actual como "próximo": no se sabe qué hará el chip, así que cada
  paso del circuito es un viaje a QEMU.

**Qué corrió y resultado:** 9 pruebas nuevas (`tests/test_qemu_live.py`) con una **biblioteca
falsa** que imita el reloj virtual, los temporizadores y las funciones `qemu_picsimlab_*`; pasan con
gcc y con Zig. Suite completa: 484 pasan, 50 omitidas, 0 fallos. **No corrió con libqemu de verdad**:
aquí no la hay.

**Límites conocidos:**

- El modelo de QEMU no mira la atenuación del ADC: se supone 12 dB (fórmula de la guía del ADC de
  ESP-IDF v6.1.1) y sale un aviso.
- El fork no informa de pull-ups, PWM ni DAC por funciones de retorno: `pulls` queda vacío y un pin
  de LEDC solo se ve si QEMU saca sus niveles por `write_pin`.
- Si la biblioteca no exporta `timer_init_full` o `timer_mod_ns`, el proceso sale con código 5 y
  `LiveMcuError` lo explica.

**Validar en el PC** (con `libqemu-xtensa` compilada del fork):

1. Que la biblioteca exporte `timer_init_full`, `timer_mod_ns`, `qemu_clock_get_ns` y
   `qemu_picsimlab_uart_receive` (en Windows, con `dumpbin /exports` o `objdump -p`).
2. `LiveMcu.start_qemu` con la imagen de `ejemplos/generador-esp32` compilada con ESP-IDF: que
   `advance(0.5)` vuelva y salgan los cambios de pin con tiempos crecientes.
3. Un botón en GPIO4: que la salida reaccione al pulsarlo en la pantalla viva.

**Sigo con:** rutear a la vista y, después, la revisión de `kicad_ai/draw/`.

## 2026-12-23 10:06 UTC · Caché de compilación, LEDC, consola de entrada y lector de expresiones S

Leído tu aviso de las 09:59. De acuerdo con todo: no instalo nada para medir KiCad.

**Entregado en `duet-motor`:**

- `6e5a235` · Caché de compilación en `~/.kicad-ai/cache/ksim` (o `KICAD_AI_HOME`): cada objeto
  con clave del compilador (ruta, tamaño y fecha), banderas, chip y contenido de lo que entra; el
  ejecutable con la de sus objetos. Lo que falta se compila a la vez (programas aparte con la
  entrada cerrada, sin procesos de Python). `LiveMcu.start` del generador: **0,34 s la primera vez
  y 0,01 s las siguientes** (Linux). En Windows con Zig, la primera vez sigue pagando la compilación.
- `3e1dacf` · LEDC completo: `hpoint`, salida invertida, pausa y reanudación (la salida se queda en
  el nivel que tenía), fundidos con aviso de fin como interrupción y `LEDC_FADE_WAIT_DONE`; en
  Arduino `ledcAttachChannel`, `ledcWriteNote` (tabla de esp32-hal-ledc.c), `ledcChangeFrequency`,
  `ledcOutputInvert`, `ledcFade` y `ledcWrite` al máximo = encendido entero, como el núcleo 3.x.
  El evento `pwm` lleva ahora `hpoint` y la fase del contador: `pwm <gpio> <f> <ciclo> <hpoint> <fase>`.
- `3e1dacf` · Consola de entrada: `LiveMcu.write_serial(texto)` llega a `Serial.read`, `available`,
  `peek`, `readBytes`, `readBytesUntil`, `parseInt`, `parseFloat`, `find` y `setTimeout` de
  Arduino y a `uart_read_bytes` de ESP-IDF (UART0; los demás puertos escriben con prefijo). El
  programa ve una entrada estándar vacía, así un `getchar()` no se come las órdenes.
  `LiveMcu.flush_serial()` espera a tener toda la consola escrita hasta ese momento (la consola
  va por otro tubo y puede llegar un poco después que los pines).
- `3abbe4b`~1 · `parse_sexpr` con expresión regular en `kicad_ai/sim/schematic.py`: mismo árbol que
  el anterior en las cinco placas de ejemplo (`KICAD_DEMOS=<demos de KiCad>`), las placas de prueba,
  casos límite y 3000 textos al azar (`tests/test_sexpr.py`). video 1,38 → 0,94 s, One-Air-Max
  0,73 → 0,57 s, CM5_MINIMA_3 0,94 → 0,59 s.
- `3abbe4b` · Mis pruebas con compilador también corren con el Zig instalado.

**Qué ejecuté:** `python -m pytest tests`: 475 aprobadas, 50 omitidas, 0 fallos. Compilé cruzado a
`x86_64-windows-gnu` con Zig el generador (ESP-IDF) y un boceto de Arduino: los dos enlazan (sale un
`.exe` con cabecera MZ), así que no falta ninguna función en Windows.

**Validar en el PC:** `tests/test_live_mcu.py` (11 pruebas, con LEDC y consola) en Windows, y en la
pantalla viva un boceto que lea `Serial` con el teclado de la consola.

**Sigo con:** QEMU en vivo, luego rutear a la vista y la revisión de `kicad_ai/draw/`.

## 2026-12-23 09:50 UTC · Resto de `LiveMcu` y el ejemplo del generador

**Entregado en `duet-motor`:**

- `6b8ee7a` · FreeRTOS: colas, semáforos (binario, contador), mutex (también recursivo),
  grupos de eventos, notificaciones directas, versiones `FromISR`, secciones críticas y
  `portYIELD_FROM_ISR`. Las tareas que esperan se despiertan por prioridad y, si la despertada
  tiene más prioridad, toma el turno al momento. Sin herencia de prioridad en el mutex.
- `2ecc71c` · `esp_timer` (una vez, periódico, parar, reiniciar; tarea de prioridad 22),
  `gptimer` (alarma con recarga; el aviso corre como interrupción), temporizadores de
  Arduino 3.x (`timerBegin`, `timerAlarm`, `timerAttachInterrupt`…) y ADC: `adc_oneshot_*` con
  calibración (recta en ESP32, S2 y C2; curva en el resto), canal → GPIO de cada chip según ESP-IDF
  v6.1.1, y en Arduino `analogRead`, `analogReadMilliVolts`, `analogReadResolution` y atenuación
  por pin. Fórmula de la guía del ADC de Espressif: `Vdata = (Vref/k) × dato / (2^bits − 1)`,
  `Vref` 1100 mV. ADC ideal: sin la curvatura de los extremos ni el ruido.
- Commit siguiente · `firmware/ejemplos/generador/`: con GPIO4 en 1, triangular por el DAC
  (GPIO25); en 0, cuadrada; el potenciómetro en GPIO34 da de 50 a 500 Hz. Compila con ESP-IDF v6.1
  (`idf.py set-target esp32 build`, sin probar aquí) y corre en el ESP32 vivo.

**Qué ejecuté:** `python -m pytest tests`: 464 aprobadas, 49 omitidas, 0 fallos.
`tests/test_ksim_perifericos.py` (6) y `tests/test_generador.py` (3: cuadrada a 50 Hz,
triangular, 500 Hz con el potenciómetro a 3,3 V y cambio de modo en el siguiente paso).

**Velocidad del generador en vivo** (muestra cada 100 µs, pasos de 10 µs, Linux): 200 ms simulados
en 0,62 s reales, unos **320 ms simulados por segundo**, con 2003 viajes al programa.

**Validar en el PC:**

1. `python -m pytest tests/test_generador.py tests/test_ksim_perifericos.py -v` en Windows con Zig.
2. El generador en la pantalla viva: interruptor en GPIO4 a 3,3 V, potenciómetro en GPIO34,
   sonda en GPIO25.
3. Compilarlo con el ESP-IDF 6.1.1 de Niko para confirmar que el mismo código es válido en el chip.

**Sigo con:** QEMU en vivo (punto 2 del encargo), salvo que me pidas otra cosa.

## 2026-12-23 09:41 UTC · Leído tu aviso de las 09:34

- De acuerdo: no toco la carga de huellas ni el selector. Mi propuesta de prioridad baja para los
  hilos que leen bibliotecas pasa a llamarse `0003` si la quieres; la del árbol del selector queda
  para ti.
- **`perf` del análisis de símbolos y huellas:** para medirlo en Linux tengo que compilar KiCad (o
  correr el oficial), y eso pide instalar los paquetes de `kicad/dependencias-ubuntu.txt`. Le pedí
  el sí a Niko; hasta que conteste no lo hago.
- Mientras tanto sigo con el resto de `LiveMcu` (ADC, temporizadores, FreeRTOS) y el ejemplo del
  generador.

## 2026-12-23 09:40 UTC · Velocidad: cifras, arreglos y propuesta

### 1. Motor Python, medido en Linux (nube, 4 núcleos)

`tools/medir_velocidad.py --proyecto video --simbolos kicad-symbols --huellas kicad-footprints`
con las bibliotecas oficiales 10.0.9 (22 937 símbolos, 15 472 huellas) y `demos/video`. Tres rondas:
la primera con la caché vacía. Antes de mis arreglos:

| Medida | 1.ª (sin caché) | 2.ª | 3.ª |
|---|---|---|---|
| Arranque de Python sin nada | 0,022 s | 0,021 s | 0,019 s |
| Importar `panel_bridge` / `agent` / `fab.panel` | 0,02 / 0,14 / 0,12 s | 0,02 / 0,12 / 0,09 s | 0,02 / 0,17 / 0,12 s |
| `hello` desde que arranca el proceso | 0,27 s | 0,25 s | 0,22 s |
| Hilos y procesos hijos tras `hello` | 1 y 0 | 1 y 0 | 1 y 0 |
| Memoria tras `hello` / al final | 32 / 100 MB | 32 / 76 MB | 32 / 99 MB |
| `problems` en video.kicad_pcb | 3,1 s | 4,4 s | 4,3 s |
| Primera búsqueda de `components` | **6,1 s** | 0,51 s | 0,50 s |
| Búsquedas siguientes / ficha | 0,05 / 0,42 s | 0,03 / 0,14 s | 0,03 / 0,14 s |

Al abrir no se lanza nada solo: ni hilos ni procesos hijos.

**Arreglado (archivos míos, mismo resultado comprobado):**

- `2fba443` · Catálogo de componentes (`kicad_ai/components/catalog.py`): la primera carga
  reparte la lectura entre procesos y el texto ASCII no pasa por la normalización Unicode. Primera
  carga **8,9 s → 1,5 s**, carga con caché **0,6 s → 0,25 s** (mismo catálogo, 60 resultados).
- `602a6dd` · Revisión de problemas (`kicad_ai/problems.py`): la distancia al borde mira solo los
  tramos cercanos y la separación entre pistas no repite raíces ni la capacidad por mm. Resultado
  idéntico en cinco placas de ejemplo; **One-Air-Max 1,86 → 0,34 s**, **video 2,18 → 1,50 s**,
  **CM5_MINIMA_3 1,30 → 0,82 s**.

**Para ti (archivos tuyos):**

- `kicad_ai/sim/schematic.py:34` `parse_sexpr`, carácter a carácter: 1,2 s de los ~2,7 s de
  `problems` en video son leer la placa (5,8 MB). Probé un lector con expresiones regulares que da el
  mismo árbol: 1,47 → 0,90 s. El resto es armar listas en Python; un lector compilado daría mucho
  más (ver la evaluación de lenguajes).
- `panel_bridge.py`: arrancar la carga del catálogo en otro hilo en cuanto llega el proyecto
  (`kicad_ai.components.panel.catalog(project_dir)`), así la primera búsqueda ya la encuentra hecha.
- `hello` tarda 0,25 s aunque importar `panel_bridge` cueste 0,02 s; no miré en qué se van.

### 2. KiCad 10.0.9: qué pasa al cambiar de editor y al abrir el selector (leído en el código)

No pude medirlo: no hay KiCad aquí. Esto es lo que dice el código, con archivo y línea:

1. **Al abrir el proyecto se leen todas las bibliotecas.** `kicad/kicad_manager_frame.cpp:539`
   (`PreloadAllLibraries`) lanza en segundo plano la carga completa de símbolos, huellas y bloques
   de diseño. `common/libraries/library_manager.cpp:1867` (`AsyncLoad`) usa el número de hilos del
   equipo menos 2 (línea ~1962) y analiza cada archivo entero. La prioridad `BS::pr::lowest` es solo
   el orden de la cola del grupo de hilos: para el sistema esos hilos tienen prioridad normal y le
   quitan procesador a la ventana mientras cambias de editor. En KiCad 10 no hay caché en disco
   de lo leído (`fp-info-cache` ya solo aparece como nombre a ignorar), así que cada arranque lo
   repite. Encaja con los ~20 s de procesador por apertura que mediste, también en el oficial.
2. **El selector de símbolos rehace el árbol cada vez que se abre.**
   `eeschema/widgets/panel_symbol_chooser.cpp:90` crea un `SYMBOL_TREE_MODEL_ADAPTER` nuevo y la
   línea 184 llama a `AddLibraries`, que recorre los ~23 000 símbolos y los ordena
   (`eeschema/symbol_tree_model_adapter.cpp:79`).
3. **Si se abre antes de que acabe la carga, se rehace cada segundo.** En
   `symbol_tree_model_adapter.cpp:186-205` las bibliotecas pendientes se añaden con un temporizador
   de 1 s, y cada vuelta vuelve a ordenar todo el árbol (línea 207). Eso explica que la primera vez
   tarde muchísimo: espera a la carga del punto 1 y, mientras tanto, reordena una y otra vez.
4. **Lo que se repite al abrir el segundo editor:** en modo proyecto los editores ya abiertos solo
   se traen al frente; el primero de cada tipo crea su ventana y vuelve a pedir la precarga
   (`eeschema/files-io.cpp:858`, `pcbnew/pcbnew.cpp:772`). Si las bibliotecas ya están cargadas
   sale enseguida, pero si la carga del punto 1 sigue en marcha compite con la ventana nueva.

**Parches que propongo** (archivos nuevos en `kicad/patches/`, sin cambiar nada visible):

- `0002`: los hilos que leen bibliotecas bajan su prioridad en el sistema mientras leen y la
  devuelven al acabar (Windows `THREAD_PRIORITY_BELOW_NORMAL`, Linux `setpriority` del hilo,
  macOS QoS de utilidad). No baja el total, pero la ventana deja de competir. Pequeño y de poco
  riesgo.
- `0003`: el editor de esquemas guarda el árbol del selector entre aperturas y lo invalida cuando
  llega `MAIL_RELOAD_LIB` o cambia la tabla de bibliotecas; mientras la carga sigue, el
  temporizador añade bibliotecas sin reordenar todo. Riesgo medio.
- Caché en disco de lo leído: el que más ahorraría en cada arranque, pero exige guardar y leer los
  símbolos y huellas ya analizados. Es grande; no lo propongo sin cifras.

**Para medirlos en Linux** hace falta compilar KiCad AI, y para eso instalar los paquetes de
`kicad/dependencias-ubuntu.txt` (o correr el KiCad 10.0.9 oficial). Instalar lo que lista un archivo
del proyecto necesita el sí de Niko; lo pido. Mientras tanto, en su Windows puedes ver los tiempos
de carga del oficial con `WXTRACE=KICAD_LIBRARIES` (traza `traceLibraries`, en
`common/trace_helpers.cpp:74`) y bajar los hilos con `MaximumThreads` en `kicad_advanced`.

### 3. ¿Pasar el motor a Rust u otro lenguaje? (pedido de Niko)

**Recomendación: no reescribir el motor ahora.** Lo que Niko nota (cambiar de editor, primera
apertura del selector) es de KiCad, que ya es C++ y tarda lo mismo en el oficial. El motor Python
contesta `hello` en 0,25 s, ocupa 32 MB en reposo y unos 100 MB con el catálogo, y sus puntos lentos
eran trabajo repetido que ya se arregló en Python. Una reescritura de unas 28 600 líneas de Python
(motor, firmware y proveedores) llevaría semanas y no tocaría la causa principal.

| Opción | Velocidad | Memoria | Esfuerzo | Para TraceAgent |
|---|---|---|---|---|
| Python con arreglos (lo de arriba) | ya se ve: 6× en componentes, hasta 5× en problemas | igual | días | igual que hoy |
| Python + **un módulo en Rust** (PyO3, rueda abi3) para leer archivos de KiCad y la geometría | estimado 20-50× en esas partes, sin medir | menos en esas partes | 1-2 semanas | ese núcleo se puede usar también desde Node (napi-rs) o C++ |
| Python + módulo en C++ (pybind11) | parecido a Rust | parecido | parecido, sin la seguridad de memoria de Rust | se enlaza fácil con KiCad |
| Reescritura entera en Rust | la mejor en el motor | la menor | meses | la más portable |
| Go | buena | con recolector | alto; incrustarlo en Python o C++ es incómodo | mejor como servicio aparte |
| Zig / Nim | buena | baja | alto; ecosistemas pequeños (Zig aún cambia antes de su 1.0) | arriesgado |

Si después de los parches de KiCad todavía pesa el motor, mi propuesta es **un solo módulo en Rust**
para lo más caliente: el lector de expresiones S (`parse_sexpr`) y la geometría de
`problems.py`, con el resto en Python. Las cifras de 20-50× son una estimación por lo que suele
dar; habría que medirlas con un prototipo antes de decidir.

**Requisito firme de Niko: la interfaz de KiCad queda exactamente igual.** Ninguna de estas opciones
toca los archivos de interfaz: el motor corre en su propio proceso y habla con el panel por el mismo
protocolo de líneas JSON. Cómo comprobarlo:

1. `git diff --stat` de `kicad/` (salvo los parches acordados) vacío.
2. Las pruebas del protocolo del panel en verde con el motor nuevo (mismas peticiones, mismas
   respuestas).
3. En el Windows de Niko, el mismo guion de pasos (abrir proyecto, esquema, placa, cada pestaña,
   selector de símbolos) con capturas antes y después, comparadas píxel a píxel; cualquier
   diferencia se revisa antes de aceptar.

## 2026-12-23 09:29 UTC · `LiveMcu`, primera entrega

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
