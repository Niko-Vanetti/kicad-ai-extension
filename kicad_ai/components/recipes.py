"""Bloques de SPICE ya probados en ngspice para escribir el comportamiento de un integrado.

La IA los copia y les cambia los nombres y los valores. Cada uno lleva sus pruebas, que
tests/test_coverage.py ejecuta: si una receta deja de funcionar, se sabe ahí y no en la pieza.
Todos usan el mismo temporizador: un condensador de 1 nF que sube 1 V en el tiempo pedido.
"""

from __future__ import annotations

RECIPES: list[dict] = [
    {"name": "umbral_con_histeresis",
     "use": "Entradas lógicas, UVLO, OVP y temperatura: sube en vth_r y baja en vth_f. Para una protección "
            "por tensión baja, usa !ok; para una por tensión alta, ok.",
     "pins": ["IN", "OK", "GND"], "params": {"vth_r": 2.0, "vth_f": 1.0},
     "body": ["Bcmp cmp_raw GND V={v(IN,GND) > {vth_r}-({vth_r}-{vth_f})*v(ok_i,GND) ? 1 : 0}",
              "Rcmp cmp_raw ok_i 1k", "Ccmp ok_i GND 10p", "Bout OK GND V={v(ok_i,GND)}"],
     "tests": [{"name": "sube", "drive": {"IN": "PWL(0 0 1m 5 2m 0)", "GND": 0}, "stop": 2e-3, "measure": "v(OK,GND)",
                "take": "cross", "level": 0.5, "expect": "vth_r/5000", "tol_pct": 3},
               {"name": "ancho", "drive": {"IN": "PWL(0 0 1m 5 2m 0)", "GND": 0}, "stop": 2e-3, "measure": "v(OK,GND)",
                "take": "between", "level": 0.5, "expect": "0.002-(vth_r+vth_f)/5000", "tol_pct": 3}]},
    {"name": "filtro_o_retardo",
     "use": "Filtro (deglitch), tiempo ciego, retardo, tiempo de despertar y tiempo muerto: la salida sube solo si la "
            "entrada aguanta t_d seguidos, y baja al momento. Tiempo muerto: en la orden de cada transistor pon además "
            "que el otro esté apagado. Reposo o borrado por pulso en nSLEEP: dos filtros sobre «nSLEEP bajo», el corto "
            "borra el fallo y el largo duerme.",
     "pins": ["IN", "OUT", "GND"], "params": {"t_d": 1e-5},
     "body": ["Bch GND tmr I={v(IN,GND)>0.5 ? (v(tmr,GND)<1.2 ? 1n/{t_d} : 0) : -v(tmr,GND)/100}",
              "Ctmr tmr GND 1n", "Rtmr tmr GND 1G",
              "Bq q_raw GND V={v(tmr,GND)>1 ? 1 : 0}", "Rq q_raw q 1k", "Cq q GND 10p", "Bout OUT GND V={v(q,GND)}"],
     "tests": [{"name": "retardo", "drive": {"IN": "PULSE(0 1 5u 10n 10n 40u 1)", "GND": 0}, "stop": 6e-5,
                "measure": "v(OUT,GND)", "take": "cross", "from": 5e-6, "level": 0.5, "expect": "t_d", "tol_pct": 4},
               {"name": "pulso_corto_no_pasa", "drive": {"IN": "PULSE(0 1 5u 10n 10n 5u 1)", "GND": 0}, "stop": 6e-5,
                "measure": "v(OUT,GND)", "take": "max", "expect": 0, "tol_abs": 0.1}]},
    {"name": "pulso_fijo",
     "use": "tOFF fijo de la regulación de corriente y espera antes de reintentar: un disparo deja la salida en 1 "
            "durante t_off y luego se rearma. El disparo es la corriente ya filtrada por el tiempo ciego.",
     "pins": ["TRIG", "OUT", "GND"], "params": {"t_off": 3e-5},
     "body": ["Bset set_raw GND V={(v(TRIG,GND)>0.5)+(v(q,GND)>0.5)*(v(tmr,GND)<1) > 0.5 ? 1 : 0}",
              "Rset set_raw q 1k", "Cset q GND 10p",
              "Bch GND tmr I={v(q,GND)>0.5 ? (v(tmr,GND)<1.2 ? 1n/{t_off} : 0) : -v(tmr,GND)/100}",
              "Ctmr tmr GND 1n", "Rtmr tmr GND 1G", "Bout OUT GND V={v(q,GND)}"],
     "tests": [{"name": "dura_toff", "drive": {"TRIG": "PULSE(0 1 5u 10n 10n 1u 1)", "GND": 0}, "stop": 6e-5,
                "measure": "v(OUT,GND)", "take": "between", "level": 0.5, "expect": "t_off", "tol_pct": 4},
               {"name": "vuelve", "drive": {"TRIG": "PULSE(0 1 5u 10n 10n 1u 1)", "GND": 0}, "stop": 6e-5,
                "measure": "v(OUT,GND)", "take": "last", "expect": 0, "tol_abs": 0.05}]},
    {"name": "enclavado",
     "use": "Fallo que se queda puesto hasta que se borra: SET lo pone, CLR lo quita. Con el modo leído de un pin, "
            "elige entre este y pulso_fijo.",
     "pins": ["SET", "CLR", "OUT", "GND"], "params": {"clr_v": 0.5},
     "body": ["Bl l_raw GND V={((v(SET,GND)>0.5)+(v(l,GND)>0.5) > 0.5) && (v(CLR,GND)<{clr_v}) ? 1 : 0}",
              "Rl l_raw l 1k", "Cl l GND 10p", "Bout OUT GND V={v(l,GND)}"],
     "tests": [{"name": "se_queda", "drive": {"SET": "PULSE(0 1 2u 10n 10n 1u 1)", "CLR": "PULSE(0 1 20u 10n 10n 1u 1)",
                "GND": 0}, "stop": 4e-5, "measure": "v(OUT,GND)", "take": "between", "level": 0.5, "expect": 1.8e-5,
                "tol_pct": 3}]},
    {"name": "medio_puente_con_rampa",
     "use": "Salida de potencia con su rampa (V/s), su resistencia y sus diodos. ref sube y baja a sr; HI y LO son las "
            "órdenes ya con tiempo muerto. Con las dos a 0 la salida queda al aire y ref la sigue.",
     "pins": ["VM", "OUT", "GND", "HI", "LO"], "params": {"ron": 0.012, "sr": 1e7},
     "body": ["Bref GND ref I={v(HI,GND)+v(LO,GND)>0.5 ? 1n*{sr}*tanh((v(VM,GND)*v(HI,GND)-v(ref,GND))*5) : "
              "(v(OUT,GND)-v(ref,GND))*10m}",
              "Cref ref GND 1n", "Rref ref GND 1G",
              "Bhs VM OUT I={v(HI,GND)>0.5 ? v(ref,OUT)/{ron} : 0}",
              "Bls OUT GND I={v(LO,GND)>0.5 ? v(OUT,ref)/{ron} : 0}",
              "Dhs OUT VM dcuerpo", "Dls GND OUT dcuerpo", "Roff OUT GND 1MEG", ".model dcuerpo D(Is=1e-10 N=1.2 Rs=0.005)"],
     "tests": [{"name": "subida_10_90", "drive": {"VM": 12, "GND": 0, "HI": "PULSE(0 1 2u 10n 10n 10u 1)",
                "LO": "PULSE(1 0 2u 10n 10n 10u 1)"}, "loads": ["R1 OUT GND 2.4"], "stop": 8e-6, "measure": "v(OUT,GND)",
                "take": "between", "level": 1.2, "level2": 10.8, "expect": "9.6/sr", "tol_pct": 6},
               {"name": "encendido", "drive": {"VM": 12, "GND": 0, "HI": 1, "LO": 0}, "loads": ["R1 OUT GND 2.4"],
                "stop": 2e-5, "measure": "v(OUT,GND)", "take": "last", "expect": "12*2.4/(2.4+ron)", "tol_pct": 1}]},
    {"name": "nivel_por_resistencia",
     "use": "Pines que se configuran con una resistencia a GND: el pin tiene dentro una resistencia a una tensión fija y "
            "el nivel (1, 2, 3...) sale de comparar la del pin. Pon los umbrales a mitad de camino entre dos "
            "resistencias de la tabla del datasheet. Con el nivel eliges: v(nivel)>2.5 ? {sr_3} : {sr_2}.",
     "pins": ["SEL", "LVL", "GND"], "params": {"vsel": 5.0, "rsel": 5e4, "r12": 4e3, "r23": 1.4e4},
     "body": ["Bsel vsel_i GND V={{vsel}}", "Rsel vsel_i SEL {rsel}",
              "Blvl LVL GND V={1+(v(SEL,GND)>{vsel}*{r12}/({r12}+{rsel}))+(v(SEL,GND)>{vsel}*{r23}/({r23}+{rsel}))}"],
     "tests": [{"name": "nivel_1", "drive": {"GND": 0}, "loads": ["R1 SEL GND 1"], "measure": "v(LVL,GND)", "expect": 1},
               {"name": "nivel_2", "drive": {"GND": 0}, "loads": ["R1 SEL GND 8.2k"], "measure": "v(LVL,GND)", "expect": 2},
               {"name": "nivel_3", "drive": {"GND": 0}, "loads": ["R1 SEL GND 22k"], "measure": "v(LVL,GND)",
                "expect": 3}]},
    {"name": "temperatura",
     "use": "Calor de la pieza: tj en voltios es la temperatura en °C. ta y rth_ja son parámetros, así una prueba puede "
            "poner set: {ta: 190} para ver el corte. Usa la potencia real (caída por corriente) y pasa tj por "
            "umbral_con_histeresis. cth pequeña para que la prueba dure milisegundos.",
     "pins": ["VP", "GND", "TJ"], "params": {"ta": 25.0, "rth_ja": 40.0, "cth": 1e-6},
     "body": ["Rload VP GND 10", "Bta ta_i GND V={{ta}}", "Bpow GND TJ I={v(VP,GND)*v(VP,GND)/10}",
              "Rth TJ ta_i {rth_ja}", "Cth TJ GND {cth}"],
     "tests": [{"name": "calienta", "drive": {"VP": 5, "GND": 0}, "measure": "v(TJ,GND)", "expect": "25+rth_ja*2.5",
                "tol_pct": 1},
               {"name": "ambiente", "set": {"ta": 100}, "drive": {"VP": 0, "GND": 0}, "measure": "v(TJ,GND)",
                "expect": "ta", "tol_pct": 1}]},
]


def for_guide() -> list[dict]:
    return [{k: r[k] for k in ("name", "use", "params", "body")} for r in RECIPES]


def as_model(recipe: dict) -> tuple[dict, dict]:
    return ({"name": "KAI_RECETA", "function": recipe["name"], "pins": recipe["pins"], "params": recipe["params"],
             "body": recipe["body"], "tests": recipe["tests"]}, dict(recipe["params"]))
