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

## De dónde sale el circuito

- `circuit.py` exporta el esquemático con `kicad-cli sch export netlist
  --format spice`, con todas sus hojas jerárquicas, a una carpeta temporal.
  No escribe nada en el proyecto.
- `schematic.py` lee el netlist de KiCad (`--format kicadsexpr`): referencia,
  biblioteca de origen, hoja, campos `Sim.*` y el mapa de pines (número,
  función y net).
- El simulador no crea componentes, símbolos, huellas ni bibliotecas. Usa los
  de KiCad, de las extensiones o del usuario. Un componente sin modelo sale en
  la lista «sin modelo» y se le añaden los campos `Sim.*` al mismo símbolo.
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
