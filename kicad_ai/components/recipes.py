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
    {"name": "corte_y_reintento",
     "use": "Sobrecorriente con reintento: si la corriente pasa de iocp durante t_ocp, corta, espera t_retry y vuelve a "
            "encender, y así mientras dure el corto. q es «cortado»: se pone con el filtro cumplido y se quita solo al "
            "acabar la espera, y con eso los dos temporizadores se rearman. No dejes otro enclavamiento que siga en 1 "
            "tras la espera: al segundo intento nada volvería a cortar. Si un pin elige entre reintentar y enclavarse, "
            "la espera solo cuenta en el modo de reintento y en el otro q se borra con la orden de borrado.",
     "pins": ["VM", "OUT", "GND"], "params": {"ron": 0.012, "iocp": 40.0, "t_ocp": 2e-6, "t_retry": 5e-5},
     "body": ["Bhs VM OUT I={v(VM,OUT)*(v(q,GND)>0.5 ? 1n : 1/{ron})}", "Roff OUT GND 1MEG",
              "Bf GND tf I={v(q,GND)<0.5 && v(VM,OUT)/{ron}>{iocp} ? (v(tf,GND)<1.2 ? 1n/{t_ocp} : 0) : -v(tf,GND)/100}",
              "Cf tf GND 1n", "Rf tf GND 1G",
              "Bq q_raw GND V={(v(tf,GND)>1)+(v(q,GND)>0.5)*(v(tmr,GND)<1) > 0.5 ? 1 : 0}",
              "Rq q_raw q 1k", "Cq q GND 10p",
              "Bch GND tmr I={v(q,GND)>0.5 ? (v(tmr,GND)<1.2 ? 1n/{t_retry} : 0) : -v(tmr,GND)/100}",
              "Ctmr tmr GND 1n", "Rtmr tmr GND 1G"],
     "tests": [{"name": "reintenta_siempre", "drive": {"VM": 12, "GND": 0}, "loads": ["R1 OUT GND 0.1"], "stop": 4e-4,
                "measure": "v(OUT,GND)", "take": "freq", "level": 5, "expect": "1/(t_ocp+t_retry)", "tol_pct": 5},
               {"name": "con_carga_normal_no_corta", "drive": {"VM": 12, "GND": 0}, "loads": ["R1 OUT GND 2.4"],
                "stop": 4e-4, "measure": "v(OUT,GND)", "take": "min", "from": 1e-6, "expect": "12*2.4/(2.4+ron)",
                "tol_pct": 1}]},
    {"name": "retardo_al_subir_y_al_bajar",
     "use": "Retardo de propagación con un tiempo para encender y otro para apagar. Va entre la orden y la rampa de cada "
            "transistor (HI y LO de medio_puente_con_rampa), cada uno con los suyos. Si cambian con un pin, pon en lugar "
            "de {t_on} la elección por nivel: (v(lvl,GND)>2.5 ? {t_on_3} : {t_on_2}).",
     "pins": ["IN", "OUT", "GND"], "params": {"t_on": 1e-6, "t_off": 3e-7},
     "body": ["Bch GND tmr I={v(IN,GND)>0.5 ? (v(tmr,GND)<1 ? 1n/{t_on} : 0) : (v(tmr,GND)>0 ? -1n/{t_off} : 0)}",
              "Ctmr tmr GND 1n", "Rtmr tmr GND 1G",
              "Bq q_raw GND V={v(tmr,GND)>0.98-0.96*v(q,GND) ? 1 : 0}", "Rq q_raw q 1k", "Cq q GND 1p",
              "Bout OUT GND V={v(q,GND)}"],
     "tests": [{"name": "enciende", "drive": {"IN": "PULSE(0 1 1u 1n 1n 4u 1)", "GND": 0}, "stop": 8e-6,
                "measure": "v(OUT,GND)", "take": "cross", "from": 1e-6, "level": 0.5, "expect": "t_on", "tol_pct": 6},
               {"name": "apaga", "drive": {"IN": "PULSE(0 1 1u 1n 1n 4u 1)", "GND": 0}, "stop": 8e-6,
                "measure": "v(OUT,GND)", "take": "cross", "from": 5e-6, "level": 0.5, "expect": "t_off", "tol_pct": 6}]},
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
     "use": "Salida de potencia con su resistencia, sus diodos y sus CUATRO rampas (V/s): cada transistor tarda en "
            "encender y también en apagarse. gh y gl son las rampas de cada uno: el de arriba sostiene la salida "
            "mientras baja la suya y el de abajo mientras sube, como en los diagramas de recirculación. HI y LO son "
            "las órdenes ya con tiempo muerto. Si el datasheet da una sola rampa, usa ese valor en las cuatro.",
     "pins": ["VM", "OUT", "GND", "HI", "LO"],
     "params": {"ron": 0.012, "sr_hson": 1e7, "sr_hsoff": 8e6, "sr_lson": 6e6, "sr_lsoff": 9e6},
     "body": ["Bgh GND gh I={v(HI,GND)>0.5 ? 1n*{sr_hson}*tanh(v(VM,gh)*5) : -1n*{sr_hsoff}*tanh(v(gh,GND)*5)}",
              "Cgh gh GND 1n", "Rgh gh GND 1G",
              "Bgl GND gl I={v(LO,GND)>0.5 ? -1n*{sr_lson}*tanh(v(gl,GND)*5) : 1n*{sr_lsoff}*tanh(v(VM,gl)*5)}",
              "Cgl gl GND 1n", "Rgl gl GND 1G",
              "Bhs VM OUT I={v(HI,GND)>0.5 ? v(gh,OUT)/{ron} : (v(gh,GND)>0.05 ? max(0,v(gh,OUT))/{ron} : 0)}",
              "Bls OUT GND I={v(LO,GND)>0.5 ? v(OUT,gl)/{ron} : (v(VM,gl)>0.05 ? max(0,v(OUT,gl))/{ron} : 0)}",
              "Dhs OUT VM dcuerpo", "Dls GND OUT dcuerpo", "Roff OUT GND 1MEG", ".model dcuerpo D(Is=1e-10 N=1.2 Rs=0.005)"],
     "tests": [{"name": "sube_el_de_arriba", "drive": {"VM": 12, "GND": 0, "HI": "PULSE(0 1 4u 10n 10n 10u 1)",
                "LO": "PULSE(1 0 2u 10n 10n 20u 1)"}, "loads": ["R1 OUT GND 2.4"], "stop": 8e-6, "measure": "v(OUT,GND)",
                "take": "between", "level": 1.2, "level2": 10.8, "expect": "9.6/sr_hson", "tol_pct": 6},
               {"name": "baja_el_de_arriba", "drive": {"VM": 12, "GND": 0, "HI": "PULSE(1 0 4u 10n 10n 20u 1)", "LO": 0},
                "loads": ["R1 OUT GND 2.4"], "stop": 8e-6, "measure": "v(OUT,GND)", "take": "between",
                "level": 10.8, "level2": 1.2, "expect": "9.6/sr_hsoff", "tol_pct": 6},
               {"name": "baja_el_de_abajo", "drive": {"VM": 12, "GND": 0, "HI": 0, "LO": "PULSE(0 1 4u 10n 10n 20u 1)"},
                "loads": ["R1 OUT VM 2.4"], "stop": 8e-6, "measure": "v(OUT,GND)", "take": "between",
                "level": 10.8, "level2": 1.2, "expect": "9.6/sr_lson", "tol_pct": 6},
               {"name": "sube_el_de_abajo", "drive": {"VM": 12, "GND": 0, "HI": 0, "LO": "PULSE(1 0 4u 10n 10n 20u 1)"},
                "loads": ["R1 OUT VM 2.4"], "stop": 8e-6, "measure": "v(OUT,GND)", "take": "between",
                "level": 1.2, "level2": 10.8, "expect": "9.6/sr_lsoff", "tol_pct": 6},
               {"name": "al_aire", "drive": {"VM": 12, "GND": 0, "HI": 0, "LO": 0}, "loads": ["R1 OUT GND 1k"],
                "stop": 2e-5, "measure": "v(OUT,GND)", "take": "last", "expect": 0, "tol_abs": 0.02},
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
     "use": "Calor de la pieza: tj en voltios es la temperatura en °C. Dos etapas: el chip (rth_1, segundos cortos) y la "
            "placa (hasta rth_ja). Las constantes salen de la tabla o curva de impedancia térmica transitoria: rth_1 es "
            "la de 0,1 s y cth_1 = 0.03/rth_1; cth_2 = 10/(rth_ja-rth_1). Sin tabla, rth_1 = rth_ja/6. NUNCA pongas una "
            "masa menor en el modelo para que la prueba acabe antes: la pieza se apagaría en microsegundos. Para eso está "
            "set en la prueba (set: {cth_1: 1e-7, cth_2: 1e-7}, o set: {ta: 190} para ver el corte). Usa la potencia "
            "real (caída por corriente) y pasa tj por umbral_con_histeresis.",
     "pins": ["VP", "GND", "TJ"], "params": {"ta": 25.0, "rth_ja": 30.5, "rth_1": 4.6, "cth_1": 6.5e-3, "cth_2": 0.39},
     "body": ["Rload VP GND 10", "Bta ta_i GND V={{ta}}", "Bpow GND TJ I={v(VP,GND)*v(VP,GND)/10}",
              "Rth1 TJ tplaca {rth_1}", "Cth1 TJ tplaca {cth_1}",
              "Rth2 tplaca ta_i {{rth_ja}-{rth_1}}", "Cth2 tplaca ta_i {cth_2}"],
     "tests": [{"name": "calienta", "set": {"cth_1": 1e-7, "cth_2": 1e-7}, "drive": {"VP": 5, "GND": 0},
                "measure": "v(TJ,GND)", "expect": "25+rth_ja*2.5", "tol_pct": 1},
               {"name": "a_los_100_ms", "drive": {"VP": "PULSE(0 5 1m 1u 1u 10 20)", "GND": 0}, "stop": 0.101,
                "measure": "v(TJ,GND)", "take": "last", "expect": "25+rth_1*2.5", "tol_pct": 6},
               {"name": "ambiente", "set": {"ta": 100}, "drive": {"VP": 0, "GND": 0}, "measure": "v(TJ,GND)",
                "expect": "ta", "tol_pct": 1}]},
]


def for_guide() -> list[dict]:
    return [{k: r[k] for k in ("name", "use", "params", "body")} for r in RECIPES]


def as_model(recipe: dict) -> tuple[dict, dict]:
    return ({"name": "KAI_RECETA", "function": recipe["name"], "pins": recipe["pins"], "params": recipe["params"],
             "body": recipe["body"], "tests": recipe["tests"]}, dict(recipe["params"]))
