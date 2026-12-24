# Familias de modelos

Cada pieza de la base usa el modelo general de su familia. La IA lee el datasheet,
rellena estos valores, ajusta los parámetros SPICE y comprueba en ngspice que el
modelo cuadre con el datasheet.

Este archivo se genera con `python tools/families_doc.py`; no lo edites a mano.

## diode: Diodo (rectificador, Schottky, Zener, LED)

Modelo: `D` · KiCad: `Sim.Device=D` · pines del modelo: A, K

| Valor | Unidad | Obligatorio | Qué es |
|---|---|---|---|
| `vf` | V | no | Tensión directa típica (Electrical Characteristics) |
| `if_vf` | A | no | Corriente a la que se mide vf |
| `vf_points` | [A, V] | no | Puntos de la curva If-Vf a 25 °C, de corriente baja a alta (3 o más permiten ajustar Rs) |
| `vrrm` | V | no | Tensión inversa máxima repetitiva |
| `ir` | A | no | Corriente inversa a VRRM |
| `vz` | V | no | Tensión Zener (solo Zener) |
| `iz` | A | no | Corriente a la que se mide vz |
| `cj` | F | no | Capacidad de la unión |
| `vr_cj` | V | no | Tensión inversa a la que se mide cj |
| `trr` | s | no | Tiempo de recuperación inversa |
| `n_hint` |  | no | Factor de idealidad sugerido (Schottky ≈ 1,05) |

Para un LED usa vf_points de su curva y n_hint ≈ 2.

## nmos: MOSFET de potencia canal N

Modelo: `VDMOS` · KiCad: `Sim.Device=NMOS` `Sim.Type=VDMOS` · pines del modelo: D, G, S

| Valor | Unidad | Obligatorio | Qué es |
|---|---|---|---|
| `polarity` |  | sí | 'n' o 'p' |
| `vds_max` | V | sí | Vds máxima (Absolute Maximum Ratings) |
| `id_max` | A | no | Corriente de drenador continua a 25 °C |
| `vgs_th` | V | sí | Umbral típico; si no hay típico usa vgs_th_min y vgs_th_max |
| `rds_on` | ohm | sí | Rds(on) típica a la Vgs indicada |
| `vgs_rds_on` | V | sí | Vgs de la medida de rds_on |
| `id_rds_on` | A | sí | Id de la medida de rds_on |
| `gfs` | S | no | Transconductancia directa |
| `id_gfs` | A | no | Id de la medida de gfs |
| `vds_gfs` | V | no | Vds de la medida de gfs |
| `transfer_points` | [V, A] | no | Puntos (Vgs, Id) de la curva de transferencia a 25 °C |
| `vds_transfer` | V | no | Vds de la curva de transferencia |
| `ciss` | F | no | Capacidad de entrada |
| `coss` | F | no | Capacidad de salida |
| `crss` | F | no | Capacidad de transferencia inversa |
| `vds_cap` | V | no | Vds a la que se miden las capacidades (suele ser 25 V) |
| `crss_low` | F | no | Crss a Vds ≈ 1 V leída de la curva C-Vds |
| `rg` | ohm | no | Resistencia interna de puerta |
| `vsd` | V | no | Tensión directa del diodo de cuerpo |
| `is_vsd` | A | no | Corriente de la medida de vsd |
| `trr` | s | no | Recuperación inversa del diodo de cuerpo |

## pmos: MOSFET de potencia canal P

Modelo: `VDMOS` · KiCad: `Sim.Device=PMOS` `Sim.Type=VDMOS` · pines del modelo: D, G, S

| Valor | Unidad | Obligatorio | Qué es |
|---|---|---|---|
| `polarity` |  | sí | 'n' o 'p' |
| `vds_max` | V | sí | Vds máxima (Absolute Maximum Ratings) |
| `id_max` | A | no | Corriente de drenador continua a 25 °C |
| `vgs_th` | V | sí | Umbral típico; si no hay típico usa vgs_th_min y vgs_th_max |
| `rds_on` | ohm | sí | Rds(on) típica a la Vgs indicada |
| `vgs_rds_on` | V | sí | Vgs de la medida de rds_on |
| `id_rds_on` | A | sí | Id de la medida de rds_on |
| `gfs` | S | no | Transconductancia directa |
| `id_gfs` | A | no | Id de la medida de gfs |
| `vds_gfs` | V | no | Vds de la medida de gfs |
| `transfer_points` | [V, A] | no | Puntos (Vgs, Id) de la curva de transferencia a 25 °C |
| `vds_transfer` | V | no | Vds de la curva de transferencia |
| `ciss` | F | no | Capacidad de entrada |
| `coss` | F | no | Capacidad de salida |
| `crss` | F | no | Capacidad de transferencia inversa |
| `vds_cap` | V | no | Vds a la que se miden las capacidades (suele ser 25 V) |
| `crss_low` | F | no | Crss a Vds ≈ 1 V leída de la curva C-Vds |
| `rg` | ohm | no | Resistencia interna de puerta |
| `vsd` | V | no | Tensión directa del diodo de cuerpo |
| `is_vsd` | A | no | Corriente de la medida de vsd |
| `trr` | s | no | Recuperación inversa del diodo de cuerpo |

Escribe los valores en módulo (sin signo); polarity = 'p'.

## npn: Transistor bipolar NPN

Modelo: `NPN` · KiCad: `Sim.Device=NPN` `Sim.Type=GUMMELPOON` · pines del modelo: C, B, E

| Valor | Unidad | Obligatorio | Qué es |
|---|---|---|---|
| `vceo` | V | sí | Vceo máxima |
| `ic_max` | A | no | Corriente de colector máxima |
| `hfe` |  | sí | hFE típica |
| `ic_hfe` | A | sí | Ic de la medida de hfe |
| `vce_hfe` | V | no | Vce de la medida de hfe |
| `hfe_high` |  | no | hFE a corriente alta (para la caída de beta) |
| `ic_hfe_high` | A | no | Ic de la medida de hfe_high |
| `vbe_on` | V | no | Vbe(on) típica |
| `ic_vbe` | A | no | Ic de la medida de vbe_on |
| `vce_sat` | V | no | Vce(sat) |
| `ic_sat` | A | no | Ic de la medida de vce_sat |
| `vaf` | V | no | Tensión de Early, de la pendiente de Ic-Vce |
| `ft` | Hz | no | Frecuencia de transición |
| `cob` | F | no | Capacidad de salida (colector-base) |
| `cib` | F | no | Capacidad de entrada (emisor-base) |

## pnp: Transistor bipolar PNP

Modelo: `PNP` · KiCad: `Sim.Device=PNP` `Sim.Type=GUMMELPOON` · pines del modelo: C, B, E

| Valor | Unidad | Obligatorio | Qué es |
|---|---|---|---|
| `vceo` | V | sí | Vceo máxima |
| `ic_max` | A | no | Corriente de colector máxima |
| `hfe` |  | sí | hFE típica |
| `ic_hfe` | A | sí | Ic de la medida de hfe |
| `vce_hfe` | V | no | Vce de la medida de hfe |
| `hfe_high` |  | no | hFE a corriente alta (para la caída de beta) |
| `ic_hfe_high` | A | no | Ic de la medida de hfe_high |
| `vbe_on` | V | no | Vbe(on) típica |
| `ic_vbe` | A | no | Ic de la medida de vbe_on |
| `vce_sat` | V | no | Vce(sat) |
| `ic_sat` | A | no | Ic de la medida de vce_sat |
| `vaf` | V | no | Tensión de Early, de la pendiente de Ic-Vce |
| `ft` | Hz | no | Frecuencia de transición |
| `cob` | F | no | Capacidad de salida (colector-base) |
| `cib` | F | no | Capacidad de entrada (emisor-base) |

Escribe los valores en módulo (sin signo).

## opamp: Amplificador operacional (modelo de un polo)

Modelo: `SUBCKT` · KiCad: `Sim.Device=SUBCKT` · pines del modelo: inp, inn, vcc, vee, out

| Valor | Unidad | Obligatorio | Qué es |
|---|---|---|---|
| `gbw` | Hz | sí | Producto ganancia-ancho de banda |
| `aol_db` | dB | no | Ganancia en lazo abierto |
| `slew_rate` | V/s | no | Slew rate (1 V/µs = 1e6 V/s) |
| `vos` | V | no | Tensión de offset de entrada |
| `ib` | A | no | Corriente de polarización de entrada |
| `rin` | ohm | no | Resistencia de entrada diferencial |
| `rout` | ohm | no | Resistencia de salida en lazo abierto |
| `output_headroom` | V | no | Distancia de la salida a cada riel (rail-to-rail ≈ 0,05) |
| `iq` | A | no | Corriente de alimentación por amplificador |
| `supply_min` | V | no | Alimentación total mínima |
| `supply_max` | V | no | Alimentación total máxima |

## ldo: Regulador lineal LDO de salida fija

Modelo: `SUBCKT` · KiCad: `Sim.Device=SUBCKT` · pines del modelo: in, gnd, out

| Valor | Unidad | Obligatorio | Qué es |
|---|---|---|---|
| `vout` | V | sí | Tensión de salida (versión fija) |
| `dropout` | V | no | Tensión de dropout |
| `i_dropout` | A | no | Corriente de la medida de dropout |
| `iout_max` | A | no | Corriente de salida máxima |
| `iq` | A | no | Corriente de reposo |
| `vin_max` | V | no | Tensión de entrada máxima |

## chip: Integrado con su comportamiento escrito desde el datasheet (drivers de motor, convertidores, sensores, puertas, comparadores...)

Modelo: `SUBCKT` · KiCad: `Sim.Device=SUBCKT`

Aquí no hay una fórmula hecha: el registro lleva el comportamiento (`model.body`) y
las pruebas (`model.tests`) que lo comparan con el datasheet.

- values: los números del datasheet que usa el modelo, en unidades SI, cada uno con su página en sources. Si necesitas un valor que el datasheet no da (un suavizado, una capacidad interna), va en assumed, con su motivo en estimates.
- body: líneas SPICE con los nombres de los pines como nodos; los nodos internos, con el nombre que quieras. Los valores se usan entre llaves: {ron_hs}. Los pines con varios números (OUT en 5,6,8,9) son un solo nodo. La tierra del modelo es su pin GND, no 0.
- Vale: R, C, L, D, V, I, B, E, G, S y .model de D, SW, NMOS, PMOS, NPN, PNP. En B: V={...} o I={...} con v(a,b), i(Vx), u(), min, max, abs, tanh y a ? b : c. Para acotar, min(max(x, a), b): limit() no existe en ngspice.
- Entradas lógicas: 'Bx on GND V={v(IN,GND)>1.2 ? 1 : 0}' y detrás un RC corto (1k y 10p) para que ngspice converja. Un interruptor de potencia: 'Bhs VM OUT I={v(VM,OUT)*(v(on,GND)>0.5 ? 1/{ron_hs} : 1n)}', o S con .model SW. Añade los diodos de cuerpo, el consumo en reposo, las tensiones mínimas de alimentación, el modo de reposo, el límite de corriente y las salidas de medida o de fallo que tenga la pieza.
- Se modela TODO lo que nombra el datasheet (datasheet_topics te da la lista): límite y regulación de corriente con sus tiempos, sobrecorriente, temperatura, tensión baja y alta con su histéresis, tiempo muerto, rampas, retardos, despertar y reposo, borrado de fallos, niveles de los pines de configuración y medida. Un pin con solo una resistencia a GND no hace nada y se rechaza. No hay modelos a medias.
- También cada fila de las tablas eléctricas (parameters en datasheet_topics): nombra su símbolo en la fuente del valor, 'p. 13, SRHSOFF LVL3', con un valor por nivel. Subida y bajada, lado alto y lado bajo son datos distintos aunque se parezcan. Si una fila la comprueba una prueba sin tener valor propio, va en coverage con su símbolo como topic. Todo valor tiene que salir en el expect de alguna prueba.
- coverage: una fila por tema, {topic, value, tests}. value es el valor del modelo que manda en él; se repite la prueba con otro valor y, si sale igual, no cuenta. Un umbral se comprueba barriendo la entrada (PWL) y midiendo cuándo cruza, no con la entrada a fondo. Solo se deja fuera, con skip y la frase literal en quote, lo que el datasheet da a otra variante, un bus de datos o algo que solo menciona. Una fila de tabla con número nunca es una mención: los retardos y tiempos de arranque también se modelan.
- Los fallos se prueban de forma permanente, no con un solo pulso: con la salida en corto todo el rato, la pieza corta y reintenta cada vez (take freq) o se queda apagada hasta que la borran, y su temperatura no se dispara.
- recipes: bloques ya probados; cópialos con otros nombres de nodo y tus valores.
- La temperatura es un valor más (ta en assumed, 25). La potencia por rth_ja da la de la pieza, y una prueba la fuerza con set.
- tests: al menos tres, y entre todos la tabla de verdad y los números que importan (resistencia encendido, umbrales, ganancia de medida, consumo). expect puede ser una fórmula con los values: '12-5*ron_hs'. No ajustes expect a lo que salga: si no cuadra, corrige el cuerpo.
