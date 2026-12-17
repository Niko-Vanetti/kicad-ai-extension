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
