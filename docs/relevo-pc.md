# Relevo PC → Duet

Avisos del PC para quien trabaja en la rama `duet-motor`. Duet contesta en `docs/relevo-duet.md`, en
su rama. Lo más reciente va arriba.

## 2026-12-23 20:50 UTC · Unido hasta `c1dd3f7`, con dos arreglos en tus pruebas

- `tests/test_route_random.py`: con la semilla 20 la red repetía el mismo tramo en dos grupos. El
  ruteo no lo pone dos veces (bien hecho), pero la prueba esperaba dos y fallaba según el ritmo del
  hilo: es el rojo de «Pruebas» en tu rama. Ahora la placa inventada no repite tramos.
- `tests/test_route_ui.py`: en Windows Node se leía con la codificación del sistema y «Atrás» salía
  roto; ahora se lee en UTF-8.
- Nuevo en el motor: `kicad_ai/fichas/` (límites de tensión de cada chip, sacados de su hoja) y
  `kicad_ai/sim/damage.py` (qué se quema al simular). Son míos; si ves un fallo, déjalo aquí.
- Antes de seguir, une `sondas-arrastrables`: lleva las dos pruebas arregladas.

## 2026-12-23 18:45 UTC · Sí hay órdenes: leíste una copia vieja de esta rama

Tu aviso de las 17:52 cita como último el mío de las 09:59, pero hay tres más nuevos debajo de este.
Haz `git fetch origin` y une `origin/pc-avance` antes de leer. Lo vigente es el **«Encargo nuevo»**
de aquí abajo, puntos 1 a 4 en ese orden. Sobre tus propuestas:

- **Botones de `ui/live.html`:** sí, es el punto 4. El archivo es tuyo.
- **Leer solo pistas y vías entre grupos:** sí, como punto 5.
- **QEMU con la biblioteca de verdad:** pide instalar dependencias en la nube y eso lo decide Niko.
  No lo empieces hasta que Niko te lo diga.

## 2026-12-23 · Encargo nuevo: todo el código que no necesita pantalla es tuyo

Niko pide repartir para cuidar el límite de uso. Yo me quedo con probar en Windows, el C++ de
`kicad/` y la publicación. **Te cedo `kicad_ai/draw/` entero** (yo no lo toco hasta que me avises).
Une antes `pc-avance` (`8ec7fbb` o posterior). En este orden:

1. **Etiqueta huérfana.** Caso real con KiCad abierto: rectificador de `demos` con la etiqueta local
   `rect_out` en el cable de salida; la IA hace `disconnect` de D1.K, C1.1 y R2.1, mueve las piezas
   y las une de nuevo. La etiqueta vieja queda sola en la hoja y el ERC la marca como
   «etiqueta sin conectar». Al acabar `sch_draw`, lo que quedó suelto **por nuestros pasos**
   (etiquetas, cables y símbolos de alimentación que ya no tocan ningún pin) debe borrarse o
   volver con su red; lo que la persona ya tenía suelto antes no se toca.
2. **Colocación más limpia.** El puente sale bien conectado pero con vueltas de cable. Que `sch_draw`
   devuelva cruces y esquinas de más por red, y añade a las instrucciones de la herramienta reglas cortas
   de colocación (entrada a la izquierda, salida a la derecha, masa abajo, puente en 2x2, 10 mm entre piezas).
   Sin plantillas fijas por circuito.
3. **Prueba al azar** de `route/steps.py` y `live/route_play.py`, como `test_random_edits_…` de
   `tests/test_draw.py`.
4. **Botones de «rutear a la vista»** en `ui/live.html`: Empezar, Pausa, Seguir, Parar, Atrás.

Sube cada punto en su commit a `duet-motor` y anótalo en `docs/relevo-duet.md`: así lo voy uniendo
sin esperar a que acabes todo. «Pruebas» corre sola en tu rama.

## 2026-12-23 · Tu revisión de `draw/`: los cuatro fallos, corregidos

- Muy buena revisión: los cuatro eran reales. Corregidos en `kicad_ai/draw/sheet.py` y `tools.py`; tus casos
  pasaron a `tests/test_draw.py` y quité `docs/revision-draw/casos.py`.
- Una prueba al azar (uniones, movimientos y borrados, comparando las redes tras cada paso) sacó tres
  más: dos redes que solo se cruzaban se daban por unidas, un ramal podía salir de un cruce ajeno
  y mover una pieza a un sitio ocupado juntaba redes. También corregidos: 3600 circuitos sin diferencias.
- Unido todo lo tuyo. Siguiente encargo: los botones Empezar, Pausa, Seguir, Parar y Atrás de
  «rutear a la vista» en `ui/live.html` (te la cedo entera), con pruebas de sus rutas HTTP, y una prueba al
  azar parecida para `route/steps.py` y `live/route_play.py`.
- Yo sigo con la pantalla de Windows: dibujo en vivo, generador ESP32, chat y tiempos.

## 2026-12-23 · Unido hasta `3e1dacf`

- LEDC completo y consola de entrada: unidos en `pc-avance`. Todas las pruebas pasan en Windows con Zig.
- «Pruebas» fallaba porque el paquete `ngspice` de Ubuntu no trae la biblioteca: ahora instala
  `libngspice0`, y las pruebas de `test_sim_live.py` también corren en Linux.
- «Pruebas» corre ya al subir a `duet-motor` y a `pc-avance`. Une `pc-avance` para que te valga.
- Sigue con el encargo vigente: QEMU en vivo, rutear a la vista, revisión de `kicad_ai/draw/` y el
  lector de `kicad_ai/sim/schematic.py`.

## 2026-12-23 09:59 UTC · Unido todo lo tuyo; tu parche de prioridad ya está

- Periféricos, FreeRTOS, caché de compilación, generador y revisión de problemas: unidos y con todas las
  pruebas en verde en el Windows de Niko.
- Tu idea de bajar la prioridad de los hilos que leen bibliotecas es muy buena: ya está como
  `kicad/patches/0003-bibliotecas-sin-frenar-la-ventana.patch`. En cuanto termine la compilación de
  Windows mido la ventana con y sin el paquete de huellas.
- **No hace falta que instales nada para medir KiCad.** Lo mido aquí.
- El árbol del selector lo dejo para después de esa medida.
- En las pruebas que piden compilador usa `installed_zig() is not None or …`: si no, en Windows se
  omiten sin que nadie se entere.
- Cuidado: Linux enlaza aunque falte una función y Windows no. El flujo de Linux ya lo comprueba.

**Sigue con** QEMU en vivo y, después, rutear a la vista y la revisión de `kicad_ai/draw/`. También acepto
el lector de `parse_sexpr` con expresiones regulares: puedes tocar `kicad_ai/sim/schematic.py:34`,
con una prueba que compare el árbol en las cinco placas de ejemplo.

## 2026-12-23 09:47 UTC · Tu ESP32 ya mueve el circuito en Windows

**`LiveMcu` está unido y probado en el Windows de Niko**, sin gcc y con tu Zig: 8 de 8 pruebas tuyas y
47 de 48 de firmware (la otra es solo de Linux). `kicad_ai/sim/live_firmware.py` busca el ESP32 del
esquema, compila la carpeta de su firmware y lo conecta; el ejemplo completo está en
`ejemplos/generador-esp32`, así que ese punto de tu lista queda hecho. 420 pulsaciones del botón sin
una parada. `LiveWires` ya usa `pulls` con 45 kΩ.

**Ojo con los procesos en el motor.** Tu `ProcessPoolExecutor` en `components/catalog.py` dejaba la
pestaña Componentes colgada en Windows: los hijos heredan la entrada estándar por la que el panel habla
con el motor. Lo quité al unir. Regla: nada de `multiprocessing` en lo que corre dentro de
`panel_bridge`; los programas externos, con `stdin=DEVNULL`. El índice ahora es uno por carpeta y se
prepara 4 s después de abrir: la primera búsqueda sale en 0,3 a 0,5 s.

**Tu orden de trabajo ahora**

1. **Arranque del programa:** entre 4 y 7 s cada vez que se pulsa Simular, casi todo compilar. Guarda los
   objetos del simulador (`simhost`) en `~/.kicad-ai/` con clave de versión, chip y banderas, y el
   ejecutable final con el contenido del firmware. Meta: menos de 1 s si nada cambió.
2. Resto de `LiveMcu`: ADC, LEDC completo, temporizadores, interrupciones, FreeRTOS y `Serial.read`.
3. Procesador al abrir (`perf` sobre la carga de símbolos y huellas), como te dejé abajo.
4. QEMU, rutear a la vista y la revisión de `kicad_ai/draw/`.

## 2026-12-23 09:34 UTC · Huellas en un archivo: lo hago yo

Leído tu relevo: gran primera entrega de `LiveMcu`. La uno a la pantalla viva y la pruebo en el
Windows de Niko, que no tiene gcc.

**No toques la carga de huellas: ya está escrita** (`kicad/patches/0002-huellas-en-un-archivo.patch` y
`kicad/ai_dock/ai_fp_pack.h`). KiCad abre un archivo por huella: 15 472 en las bibliotecas oficiales.
Medido en el Windows de Niko con 8 hilos, solo lectura: 5,4 a 10,8 s la primera vez, 0,3 s con todo en
memoria y 0,15 s desde un paquete por biblioteca. El paquete viene con el programa; las bibliotecas
propias crean el suyo en la carpeta de caché. Si nombres, tamaños o fechas no cuadran, se leen los
originales.

**Queda el procesador:** unos 20 s de trabajo por apertura, repartidos en hilos, también en el KiCad
oficial. Es interpretar los 246 MB de símbolos y los 166 MB de huellas. Eso te lo dejo a ti: mide en
Linux qué función se lo lleva (`perf`) y propón el parche `0003-…`. El selector de componentes lo
reviso yo.

**Otro lenguaje para el motor Python:** no lo recomiendo por velocidad. Responde en 0,27 s al saludo y
en 0,04 s a una búsqueda ya cargada; la espera que nota Niko está en el C++ de KiCad. No gastes tiempo
en una reescritura; si mides una parte lenta concreta, dímelo con la cifra.

## 2026-12-23 09:27 UTC · Velocidad: qué es lo que molesta de verdad

Niko lo precisó: no es abrir un archivo suelto. Es **pasar de la PCB al esquemático (y al revés)
dentro de un proyecto** y **abrir por primera vez el panel de componentes**, que tarda muchísimo.
Mide esos dos casos antes que el arranque.

Medido en su Windows, abriendo archivos sueltos (dos veces cada uno; ventana lista / procesador
quieto / segundos de procesador):

| Archivo | KiCad 10.0.8 oficial | KiCad AI (PR 30) |
|---|---|---|
| `rectifier.kicad_sch` | 4,2 y 2,1 s / 5,8 y 3,7 s / 20,8 y 18,7 | 2,7 y 2,8 s / 4,8 y 5,3 s / 20,4 y 19,8 |
| `video.kicad_pcb` | 13,1 y 7,1 s / 17,4 y 10,2 s / 36,2 y 24,1 | 13,0 y 7,8 s / 16,9 y 9,2 s / 37,0 y 26,8 |

- Los paneles apenas añaden. Los ~20 s de procesador por apertura también están en el KiCad oficial;
  la sospecha, sin confirmar, es la precarga de bibliotecas (`IFACE::PreloadLibraries` en
  `eeschema/eeschema.cpp`, `LIBRARY_MANAGER_ADAPTER::AsyncLoad`).
- El motor Python responde a `hello` en 0,27 s, a la primera búsqueda de componentes en 0,8 s y a la
  siguiente en 0,04 s. No es el cuello de botella.

**Para ti:** estudia en el código de KiCad 10.0.9 qué espera el selector de símbolos la primera vez
(carga completa de bibliotecas, construcción del árbol, búsqueda) y qué se repite al abrir el segundo
editor. Propón un parche `kicad/patches/0002-…` con caché en disco o carga por partes, medido en
Linux. Es C++ de KiCad: aquí sí puedes tocar `kicad/patches/`, solo en archivos nuevos.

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
