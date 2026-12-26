# Simulador del circuito

Un instrumento que lo ve todo sobre el mismo resultado de ngspice, con modos
de vista que se cambian uno a uno, como en Circuit Wizard.

## Cómo corre

- `engine.py` carga la biblioteca compartida de ngspice que trae KiCad 10
  (o la de `KICAD_AI_NGSPICE`) con ctypes. Si no la encuentra, usa el
  programa `ngspice -b`. KiCad no ofrece una API para manejar su propio
  simulador desde un plugin, así que la extensión carga la misma biblioteca
  por su cuenta.
- La biblioteca hace falta para el enlace en vivo con el firmware (fuentes
  `external` que ngspice pide en cada paso). El programa basta para todo lo
  demás.
- `KICAD_AI_NGSPICE` es la ruta de la biblioteca y `KICAD_AI_NGSPICE_BIN` la
  del programa. Son variables separadas porque las piezas simuladas
  (`kicad_ai/components`) usan el programa y el simulador usa la biblioteca.

### Por qué ngspice y no otro motor

Se evaluaron tres caminos: el ngspice de KiCad tal cual, UltraSPICE (una
variante de ngspice 47 de Eddy, en MultiEDA) y un motor propio.

- Se queda el ngspice de KiCad 10: ya viene instalado, es libre (BSD
  modificada) y KiCad lo usa en su propio simulador.
- UltraSPICE funciona como reemplazo: con `KICAD_AI_NGSPICE` apuntando a su
  biblioteca pasan todas las pruebas, y `bench.certified_error_bound()` lee la
  cota de error que imprime. En Linux, con las mismas opciones de compilación,
  no fue más rápido que ngspice 47 (en un transitorio de 500 diodos tardó el
  doble, con las mismas iteraciones). Su repositorio no tiene licencia, así
  que no se copia código de ahí.
- Un motor SPICE propio no compensa: lo que hace falta encima de ngspice
  (instrumentos, firmware en vivo, pistas reales, ESD) ya está en este paquete.

Para usar UltraSPICE u otra compilación de ngspice, apunta
`KICAD_AI_NGSPICE` a su biblioteca y `SPICE_SCRIPTS` a la carpeta de su
`spinit`, para que encuentre sus modelos de código (XSPICE).

## Banco de simulación (`<proyecto>.sim.json`)

`bench.py` guarda lo que hace falta para repetir una simulación, al lado del
proyecto. El circuito no se copia: se lee siempre del esquemático, así que el
archivo no se desincroniza.

```json
{
  "format": "kicad-ai-sim",
  "version": 1,
  "title": "Reloj con desfase",
  "schematic": "mi_placa.kicad_sch",
  "analysis": {"type": "tran", "step": "1n", "stop": "2u"},
  "engine": {"prefer": "lib", "vdd": 3.3},
  "nets": {"CLK_B": {"driver": "U2", "length_mm": 16, "er": 4.3}},
  "sources": [{"name": "V9", "net": "EN", "wave": "PULSE(0 3.3 1u 1n 1n 1 2)"}],
  "probes": ["CLK_A", "CLK_B"],
  "fab": {"er": 4.3, "copper_um": 35},
  "spice": [".options reltol=1e-4"]
}
```

- El circuito sale de `schematic`, de `netlist` (un `.cir` exportado) o de
  `parts` (para pruebas sin proyecto).
- `analysis` acepta `op`, `tran`, `ac`, `dc` o una línea SPICE tal cual.
- Se desempaca a un netlist de ngspice normal:
  `python -m kicad_ai.sim.bench mi_placa.sim.json -o mi_placa.cir`.
  Ese `.cir` es el formato de intercambio; el `.sim.json` es el del proyecto,
  porque el `.cir` no guarda el esquemático de origen, las longitudes por net
  ni el firmware conectado.
- Las claves desconocidas se conservan al guardar.

## De dónde sale el circuito

- `circuit.py` exporta el esquemático con `kicad-cli sch export netlist
  --format spice`, con todas sus hojas jerárquicas, a una carpeta temporal.
  No escribe nada en el proyecto.
- `schematic.py` lee el netlist de KiCad (`--format kicadsexpr`): referencia,
  biblioteca de origen, hoja, campos `Sim.*` y el mapa de pines (número,
  función y net).
- El simulador no crea componentes, símbolos, huellas ni bibliotecas. Usa los
  de KiCad, de las extensiones o del usuario. Un componente sin modelo sale en
  la lista «sin modelo» (la IA puede crearlo desde su datasheet, ver
  `docs/componentes.md`) y se le añaden los campos `Sim.*` al mismo símbolo.
- Las demos (`session.py`) arman su circuito en código para poder probar el
  simulador sin un proyecto abierto.

## Instrumentos y modos

| Modo | Qué muestra |
|---|---|
| voltaje | Cada net coloreado por su voltaje en el instante elegido |
| corriente | Corriente de cada componente con signo y sentido (convencional o electrones) |
| logica | 0, 1 o X por net, con los umbrales CMOS o TTL |
| osciloscopio | Hasta 4 canales con medidas: máx, mín, pico a pico, media, RMS, frecuencia, ciclo útil, subida y retraso entre canales |
| multimetro | Continua, RMS, RMS de alterna, mínimo, máximo y pico a pico de v(net), v(a,b), i(ref) o p(ref) |
| tiempos | Retardo de cada ramal y margen de preparación y retención en el receptor |
| esd | Pico de corriente en el pin con el TVS en cada punto de la pista |

## Longitud y retardo por net

`netprops.py` intercala una línea de transmisión ideal (elemento `T` de
SPICE, con Z0 y TD) entre el que maneja la señal y cada receptor. La longitud
se pone a mano o se mide en la PCB (`sim_net_length_from_pcb`): se recorren
las pistas del net desde el pad del que maneja la señal, con los arcos por su
longitud real y las vías por el grosor de la placa. El retardo por mm sale de
la εr del stackup.

Escala: en FR-4, 1 mm son unos 6 a 7 ps. La diferencia entre 15 y 16 mm se
nota en señales de cientos de MHz o con flancos muy rápidos; en un GPIO de un
ESP32 no cambia nada. La demo `desfase_reloj` exagera el caso para verlo.

## ESD y diodos TVS

`esd.py` usa el generador de la norma IEC 61000-4-2 (150 pF, 330 Ω, subida
de 0,8 ns) en el pad que se toca, la pista troceada en tramos con su
inductancia y el pin del integrado con sus diodos internos. Barre el TVS a lo
largo de la pista y, si ninguna posición basta, prueba una resistencia en
serie. El límite del pin sale de su resistencia HBM del datasheet (V/1500 A).

No modela campos en 3D (la mano que pasa cerca sin tocar) ni la forma exacta
de los dos picos del generador. El pin interno es una estimación hasta tener
su modelo IBIS.

## Firmware

`firmware_link.py` recibe los pines del microcontrolador emulado:

- Grabado: `PinTraceSink.on_pin_trace(trace)` cumple el protocolo `PinSink`
  del gestor de firmware (`firmware/pin_bridge.py`) sin importarlo. Cada
  traza se vuelve fuentes PWL.
- En vivo: un objeto con `vdd`, `output_voltage(pin, t)` y
  `on_input(pin, t, volts)`. Necesita la biblioteca compartida.

`schematic.Schematic.connected_to(ref, pin)` sigue un pin del micro hasta el
conector, para que el gestor de firmware compruebe que la vía de programación
(USB, UART con pines de arranque o JTAG) está cableada antes de aceptar una
subida.

## La placa real

`board.py` lee la placa (archivo `.kicad_pcb` o la placa abierta en KiCad por
IPC) y arma un grafo de cobre por capa: cada pista es un nodo en su capa, cada
vía es un tubo entre capas con su inductancia según grosor y taladro, y los
planos de las zonas se unen a los pads y vías de su capa. De ahí salen, por
segmento, R, L y C parásitas, la impedancia y el retardo.

`pcb.py` mete ese cobre en la simulación: cada net de la placa se vuelve una
red de R+L por tramo con media C a tierra en cada punta, y los pines del
esquema caen en sus pads. Por defecto la tierra es ideal; con `ground=True`
también se simula el cobre de tierra (el rebote sale exagerado porque no se
modela el acoplamiento mutuo).

### Instrumentos sobre la PCB

El osciloscopio y el multímetro aceptan puntos de la placa entre corchetes:

| Punto | Qué mide |
| --- | --- |
| `[U8.2]` | El pad 2 de U8 (en su primera capa) |
| `[U8.2:B.Cu]` | Ese pad en otra capa |
| `[via@x,y:In1.Cu]` | La vía en (x, y) mm, en una capa |
| `[pista@x,y:F.Cu]` | La pista más cercana a (x, y), hasta 2 mm |
| `[plano@GND:In1.Cu]` | El plano de una net en una capa |

`v([via@10,5:F.Cu])-v([via@10,5:B.Cu])` mide entre capas, `i([pista@...])`
da la corriente del tramo. El multímetro también cuenta frecuencia, periodo y
ciclo útil. La ventana tiene el modo **Placa**: pistas coloreadas por capa,
corriente o voltaje, y clic en un pad, una pista o una vía para poner sondas.

### Recomendaciones

`review()` revisa desacoplo, corriente por ancho (IPC-2152), ESD en lo que se
toca, ferritas en módulos de radio y diferencias de longitud. Cada
recomendación es un dato: posición, capa, net, pieza sugerida, valor, nivel
(rojo o amarillo) y motivo. **El simulador nunca coloca componentes.**
`kicad_bridge.mark_recommendations()` solo dibuja círculos y textos en
`Cmts.User`, dentro de un grupo que se puede quitar. El copiloto decide si
pone la pieza cuando el usuario lo pide.

Lo que aprendió de placas reales:

- Una net sin cobre no se revisa. En una placa sin pistas, `board_state`
  lo dice y no sale ninguna caída inventada.
- La carga de un integrado se reparte entre sus pines de alimentación, y la
  salida de un regulador (`power_out`) no cuenta como carga. Si hay
  condensadores en la net pero no hay cobre que llegue a ellos, sale una nota
  "falta cobre".
- La tierra de chasis (Earth, PE, SHIELD) no lleva TVS.
- Una salida de potencia (motor, PNP, relé, o un pin de alimentación) no
  lleva resistencia en serie, y su TVS se pide con la tensión de trabajo del
  integrado que la maneja. Un encoder o un cristal no cuentan aunque su nombre
  diga MOTOR u OUT.
- Un conector numerado como U (un USB-C como U4) se reconoce por su valor o su
  huella. Un protector numerado como U (USBLC6) no es la víctima ni el
  conector.

### Reglas de la fábrica

`apply_fab_rules()` recibe el apilado y las tolerancias de la fábrica (por
ejemplo JLCPCB: grosor de cobre y dieléctrico, εr, tolerancia de ancho). Los
parásitos salen con su rango mínimo y máximo según esas tolerancias. No hay
Monte Carlo ni comparación con mediciones: es el margen que da la fábrica.

### Programación desde la placa

`programming_paths()` busca, en cada ESP32 de la placa, por qué pines y por qué
cobre llega USB, UART (con BOOT y EN) o JTAG a un conector o botón, pasando
por resistencias en serie de hasta 1 kΩ. Dice qué falta. El gestor de firmware
usa eso para aceptar o rechazar una subida desde la PCB terminada.

En un STM32 busca SWD (PA13/PA14, con NRST), el cargador por UART (PA9/PA10)
y por USB (PA11/PA12), los dos con BOOT0. Reconoce el pin por su función en el
símbolo (también `PB8-BOOT0` o `PG10-NRST`) o, si no la tiene, por el nombre
de la net. El cargador no está en esos pines en todas las familias: la nota
AN2606 de ST lo confirma para cada una.

## Simulación real: varias placas a la vez

`real.py` pone en un solo cálculo todas las placas de un proyecto, cada una en su subcircuito, con los motores y los
cables que las unen (`motor.py`), los ESC de los brushless (`esc.py`) y la radio entre sus ESP32 (`radios.py`, `firmware/simhost`: ESP-NOW y nRF24L01+).
La escena se guarda junto al proyecto (`.real.json`) y el panel la lleva con la orden `real`.

- El cálculo da pasos de hasta 1 ms y se detiene en cada flanco de los programas (`_limit_step`). Así va a la velocidad
  del reloj en reposo y a la mitad con un PWM moviendo un motor.
- Un PWM rápido se calcula a 125 Hz con el mismo ciclo. La bobina del motor crece en proporción para que la corriente no
  se corte entre pulsos, que es lo que pasa a 20 kHz. No sirve para medir el rizado ni las pérdidas de conmutación.
- La precisión es de mesa, no de laboratorio (`PRECISION`). Para medir fino está la simulación de una placa.
- Todas las placas comparten la tierra. Si un cable une dos sin unir su GND, se avisa.
