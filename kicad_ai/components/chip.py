"""Familia «chip»: el comportamiento de cualquier integrado, escrito por la IA desde su
datasheet y comprobado con ngspice.

Las demás familias tienen su fórmula hecha. Aquí el registro lleva el cuerpo de un subcircuito
(resistencias, interruptores y fuentes de comportamiento, con los pines como nodos) y sus
pruebas: qué se conecta, qué se mide y qué dice el datasheet que debe salir. Lo esperado puede
ser una fórmula con los valores del datasheet, así una pieza parecida reutiliza cuerpo y
pruebas y solo cambia valores.

El cuerpo viene de cualquiera, así que solo se admiten elementos que calculan: nada que lea
archivos, incluya otros modelos o mande órdenes a ngspice.
"""

from __future__ import annotations

import ast
import json
import math
import operator
import os
import re
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

from .coverage import insensitive, shape_problems
from .recipes import for_guide

FAMILY = "chip"
MIN_TESTS = 3
LIMIT_S = 25
_NAME = re.compile(r"^[A-Za-z][A-Za-z0-9_]{0,30}$")
_LINE = re.compile(r"(?i)^(?:[rcldvibegs][a-z0-9_]*\s+\S|\.param\s+[a-z]\w*\s*=|"
                   r"\.func\s+[a-z]\w*\s*\(|"
                   r"\.model\s+\w+\s+(?:d|sw|csw|nmos|pmos|npn|pnp|vdmos)\b)")
_BANNED = re.compile(r"(?i)[;`$\\\"']|(?<!&)&(?!&)|(?<!\|)\|(?!\|)|file|include|\.lib|control|shell|"
                     r"system|\bexternal\b")
_SOURCE = re.compile(r"(?i)^(?:-?[\d.]+(?:e-?\d+)?[a-z]*|(?:pulse|sin|pwl|exp)\s*\([\d\s.,eE+\-a-z]*\))$")
_OPS = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul,
        ast.Div: operator.truediv, ast.Pow: operator.pow}

GUIDE: dict[str, Any] = {
    "recipes": for_guide(),
    "family": FAMILY, "title": "Integrado: comportamiento escrito desde su datasheet",
    "how": [
        "values: los números del datasheet que usa el modelo, en unidades SI, cada uno con su "
        "página en sources. Si necesitas un valor que el datasheet no da (un suavizado, una "
        "capacidad interna), va en assumed, con su motivo en estimates.",
        "body: líneas SPICE con los nombres de los pines como nodos; los nodos internos, con el "
        "nombre que quieras. Los valores se usan entre llaves: {ron_hs}. Los pines con varios "
        "números (OUT en 5,6,8,9) son un solo nodo. La tierra del modelo es su pin GND, no 0.",
        "Vale: R, C, L, D, V, I, B, E, G, S y .model de D, SW, NMOS, PMOS, NPN, PNP. En B: "
        "V={...} o I={...} con v(a,b), i(Vx), u(), min, max, abs, tanh y a ? b : c. Para acotar, min(max(x, a), b): "
        "limit() no existe en ngspice.",
        "Entradas lógicas: 'Bx on GND V={v(IN,GND)>1.2 ? 1 : 0}' y detrás un RC corto (1k y "
        "10p) para que ngspice converja. Un interruptor de potencia: 'Bhs VM OUT "
        "I={v(VM,OUT)*(v(on,GND)>0.5 ? 1/{ron_hs} : 1n)}', o S con .model SW. Añade los diodos "
        "de cuerpo, el consumo en reposo, las tensiones mínimas de alimentación, el modo de "
        "reposo, el límite de corriente y las salidas de medida o de fallo que tenga la pieza.",
        "Se modela TODO lo que nombra el datasheet (datasheet_topics te da la lista): límite y regulación de "
        "corriente con sus tiempos, sobrecorriente, temperatura, tensión baja y alta con su histéresis, tiempo "
        "muerto, rampas, retardos, despertar y reposo, borrado de fallos, niveles de los pines de configuración y "
        "medida. Un pin con solo una resistencia a GND no hace nada y se rechaza. No hay modelos a medias.",
        "También cada fila de las tablas eléctricas (parameters en datasheet_topics): nombra su símbolo en la fuente "
        "del valor, 'p. 13, SRHSOFF LVL3', con un valor por nivel. Subida y bajada, lado alto y lado bajo son datos "
        "distintos aunque se parezcan. Si una fila la comprueba una prueba sin tener valor propio, va en coverage con "
        "su símbolo como topic. Todo valor tiene que salir en el expect de alguna prueba.",
        "coverage: una fila por tema, {topic, value, tests}. value es el valor del modelo que manda en él; se "
        "repite la prueba con otro valor y, si sale igual, no cuenta. Un umbral se comprueba barriendo la entrada "
        "(PWL) y midiendo cuándo cruza, no con la entrada a fondo. Solo se deja fuera, con skip y la frase literal en quote, lo que "
        "el datasheet da a otra variante, un bus de datos o algo que solo menciona. Una fila de tabla con número nunca es "
        "una mención: los retardos y tiempos de arranque también se modelan.",
        "Los fallos se prueban de forma permanente, no con un solo pulso: con la salida en corto todo el rato, la pieza "
        "corta y reintenta cada vez (take freq) o se queda apagada hasta que la borran, y su temperatura no se dispara.",
        "recipes: bloques ya probados; cópialos con otros nombres de nodo y tus valores.",
        "La temperatura es un valor más (ta en assumed, 25). La potencia por rth_ja da la de la pieza, y una prueba la "
        "fuerza con set.",
        "tests: al menos tres, y entre todos la tabla de verdad y los números que importan "
        "(resistencia encendido, umbrales, ganancia de medida, consumo). expect puede ser una "
        "fórmula con los values: '12-5*ron_hs'. No ajustes expect a lo que salga: si no cuadra, "
        "corrige el cuerpo.",
    ],
    "test_format": {
        "name": "alto_con_5A", "drive": {"VM": 12, "GND": 0, "IN": "PULSE(0 3.3 0 1u 1u 50u 100u)"},
        "loads": ["R1 OUT GND 2.4"], "stop": 0.0002,
        "measure": "v(OUT,GND)", "take": "last | avg | max | min | pp | at | cross | between | freq",
        "at": 0.0001, "level": 6, "level2": 10, "set": {"ta": 190}, "from": 0.0001,
        "expect": "12-5*ron_hs", "tol_pct": 5, "source": "p. 9, tabla 7.5",
        "nota": "cases: la misma prueba con varios casos, "
                "[{loads: ['R9 SR GND 22k'], expect: '9.6/sr_3'}, ...]: cada uno añade o cambia lo suyo (loads y drive se "
                "suman). Úsalo para los niveles de un pin. drive pone una fuente entre el pin y 0. i(PIN) es la corriente que entra por un "
                "pin de drive; i(R1), la de una carga. Para la "
                "resistencia a 3,3 V de una salida de colector abierto: 'Vio io GND 3.3' y 'Rp io nFAULT "
                "10k'. cross: segundos desde «from» hasta que "
                "cruza «level». between: segundos entre cruzar «level» y cruzar después «level2» (o "
                "«level» otra vez): rampas, tOFF, tiempo muerto. freq: ciclos por segundo que "
                "cruzan «level». pp: máximo menos mínimo. set: valores solo para esa prueba. Sin stop se mide en continua. Un esperado de 0 usa tol_abs."},
}


def number(expr: Any, values: dict) -> float:
    """Un número o una fórmula con los valores del registro."""
    if isinstance(expr, (int, float)) and not isinstance(expr, bool):
        return float(expr)

    def walk(node):
        if isinstance(node, ast.Expression):
            return walk(node.body)
        if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
            return float(node.value)
        if isinstance(node, ast.Name) and isinstance(values.get(node.id), (int, float)):
            return float(values[node.id])
        if isinstance(node, ast.BinOp) and type(node.op) in _OPS:
            return _OPS[type(node.op)](walk(node.left), walk(node.right))
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.USub):
            return -walk(node.operand)
        what = node.id if isinstance(node, ast.Name) else type(node).__name__
        raise ValueError(f"No entiendo «{what}» en «{expr}»: valen números, los nombres de values y assumed, y + - * /")
    try:
        out = walk(ast.parse(str(expr)[:200], mode="eval"))
    except (SyntaxError, ZeroDivisionError, OverflowError) as err:
        raise ValueError(f"No entiendo «{expr}»") from err
    if isinstance(out, complex) or not math.isfinite(out):
        raise ValueError(f"«{expr}» no da un número")
    return out


def expand(tests: list[dict]) -> tuple[list[dict], dict[str, list[str]]]:
    """Cada caso de una prueba, como prueba suelta. Devuelve también qué nombres salieron de cada una."""
    out, names = [], {}
    for t in tests or []:
        cases = t.get("cases") if isinstance(t, dict) else None
        if not cases:
            out.append(t)
            continue
        if not isinstance(cases, list) or not all(isinstance(c, dict) for c in cases):
            raise ValueError(f"cases de {t.get('name', '?')} es una lista de objetos")
        base = {k: v for k, v in t.items() if k != "cases"}
        for n, case in enumerate(cases, 1):
            one = {**base, **case, "name": f"{t.get('name', 'prueba')}_{case.get('name', n)}"}
            one["drive"] = {**dict(base.get("drive") or {}), **dict(case.get("drive") or {})}
            one["loads"] = [*(base.get("loads") or []), *(case.get("loads") or [])]
            if base.get("set") or case.get("set"):
                one["set"] = {**dict(base.get("set") or {}), **dict(case.get("set") or {})}
            out.append(one)
            names.setdefault(str(t.get("name")), []).append(one["name"])
    return out, names


def known(model: dict, values: dict, test: dict) -> dict:
    """Los nombres que valen en expect: los del datasheet, los supuestos y los de esa prueba."""
    return {**model.get("params", {}), **values, **dict(test.get("set") or {})}


def problems(model: dict, values: dict, pin_map: dict) -> list[str]:
    """Lo que impide usar o compartir el modelo."""
    out = []
    pins, body = model.get("pins") or [], model.get("body") or []
    if not pins or any(not isinstance(p, str) or not _NAME.match(p) for p in pins):
        out.append("los nombres de pin del modelo llevan solo letras, números y _")
    if len({str(p).lower() for p in pins}) != len(pins):
        out.append("hay dos pines del modelo con el mismo nombre")
    if bad := sorted({str(p) for p in pin_map.values()} - set(pins)):
        out.append(f"pin_map usa pines que el modelo no tiene: {bad}")
    if not body or len(body) > 400:
        out.append("el cuerpo del modelo tiene entre 1 y 400 líneas")
    for line in body:
        if not isinstance(line, str) or "\n" in line or len(line) > 600 or not _LINE.match(line) \
                or _BANNED.search(line):
            out.append(f"línea no permitida en el modelo: {str(line)[:80]}")
    out += shape_problems(model)
    if not str(model.get("function") or "").strip():
        out.append("falta function: qué hace la pieza, en pocas palabras")
    tests = model.get("tests") or []
    if not MIN_TESTS <= len(tests) <= 200:
        out.append(f"hacen falta entre {MIN_TESTS} y 200 pruebas")
    for t in tests:
        try:
            number(t["expect"], known(model, values, t))
            deck({**model, "name": "KAI_X"}, values, t)
            if not str(t.get("source") or "").strip():
                raise ValueError("no dice de qué página sale lo esperado")
        except (KeyError, TypeError, ValueError) as err:
            missing = f"falta {err}" if isinstance(err, KeyError) else err
            out.append(f"prueba {t.get('name', '?') if isinstance(t, dict) else '?'}: {missing}")
    return out


def _own_ground(text: str) -> str:
    """Para ngspice «GND» es siempre el nodo 0; el del modelo tiene que ser su propio pin."""
    return re.sub(r"(?i)\bgnd\b", "gnd_", text)


def subckt(name: str, model: dict) -> str:
    params = " ".join(f"{k}={float(v):.9g}" for k, v in model["params"].items())
    return "\n".join([f"* {model.get('function', '')}", _own_ground(f".subckt {name} {' '.join(model['pins'])}"),
                      *([f".param {params}"] if params else []), *map(_own_ground, model["body"]),
                      f".ends {name}"]) + "\n"


def wrapped(name: str, model: dict, pin_map: dict[str, str]) -> str:
    """El subcircuito con un nodo por pin del encapsulado, como lo conecta el símbolo. Los
    pines que son el mismo nodo se unen dentro con 1 mΩ, lo que mide su hilo."""
    numbers = sorted(pin_map, key=_natural)
    first: dict[str, str] = {}
    joins = []
    for n in numbers:
        pin = pin_map[n]
        if pin in first:
            joins.append(f"Rj_{n} p_{n} p_{first[pin]} 1m")
        else:
            first[pin] = n
        joins.append(f"Rz_{n} p_{n} 0 1G")          # un pin al aire no deja el nodo suelto
    nodes = [f"p_{first[p]}" if p in first else f"nc_{p}" for p in model["pins"]]
    joins += [f"Rn_{p} nc_{p} 0 1G" for p in model["pins"] if p not in first]
    return (subckt(name + "_core", model) + f".subckt {name} {' '.join('p_' + n for n in numbers)}\n"
            + "\n".join(joins) + f"\nXcore {' '.join(nodes)} {name}_core\n.ends {name}\n")


def _natural(text: str):
    digits = re.sub(r"\D", "", text)
    return (int(digits) if digits else 10**6, text)


_LOAD = re.compile(r"(?i)^([rcldv][a-z0-9_]*)\s+(\w+)\s+(\w+)\s+([\w.+-]+)(\s+ic=[\w.+-]+)?$")
_MEASURE = re.compile(r"(?i)^([vi])\((\w+)(?:\s*,\s*(\w+))?\)$")


def deck(model: dict, values: dict, test: dict) -> str:
    """El circuito de una prueba. set: valores puestos solo para ella, como la temperatura."""
    if forced := dict(test.get("set") or {}):
        if lost := sorted(set(forced) - set(model["params"])):
            raise ValueError(f"set cambia {', '.join(lost)}, que el modelo no tiene")
        model = {**model, "params": {**model["params"], **{k: float(v) for k, v in forced.items()}}}
    pins = set(model["pins"])
    lines, driven = [], set()
    for pin, wave in dict(test["drive"]).items():
        text = str(wave).strip()
        if pin not in pins:
            raise ValueError(f"drive usa {pin}, que no es un pin del modelo")
        if not _SOURCE.match(text):
            raise ValueError(f"no entiendo la fuente de {pin}: {text[:60]}")
        driven.add(pin)
        lines.append(f"Vd_{_own_ground(pin)} {pin} 0 {text}")
    for load in test.get("loads") or []:
        if not _LOAD.match(str(load).strip()):
            raise ValueError(f"no entiendo la carga «{str(load)[:60]}»: es «R1 OUT GND 2.4»")
        lines.append(str(load).strip())
    if not _MEASURE.match(str(test["measure"]).strip()):
        raise ValueError(f"no entiendo la medida «{test['measure']}»")
    lines += [f"Rz_{k} {p} 0 1G" for k, p in enumerate(model["pins"])]
    stop = test.get("stop")
    if stop is not None:
        stop = float(stop)
        if not 1e-9 <= stop <= 100:
            raise ValueError("stop está fuera de lo razonable")
        run = f".tran {stop / 1000:.4g} {stop:.6g} 0 {stop / 1000:.4g}"
    else:
        run = ".op"
    return "\n".join(["* prueba", ".model dfly D(is=1e-9 n=1.2 rs=0.01)", subckt(model["name"], model),
                      *map(_own_ground, lines),
                      _own_ground(f"Xdut {' '.join(model['pins'])} {model['name']}"),
                      ".options savecurrents reltol=0.002", run, ".end"]) + "\n"


def measure(result, test: dict) -> float:
    kind, a, b = _MEASURE.match(_own_ground(str(test["measure"]).strip())).groups()

    def volts(node):
        return None if node == "0" else result.get(f"v({node})")
    if kind.lower() == "v":
        y, minus = volts(a), volts(b) if b else None
        if y is None:
            y = [0.0] * len(minus or [0.0])
        if minus:
            y = [p - q for p, q in zip(y, minus)]
    else:
        source = f"vd_{a}".lower()
        drives = {_own_ground(str(p)).lower() for p in test["drive"]}
        y = [-v for v in result.get(f"i({source})")] if a.lower() in drives else result.get(f"i({a})")
    t = result.time
    take = str(test.get("take") or "last").lower()
    if not t or take == "last":
        return y[-1]
    begin = float(test.get("from") or 0)
    part = [(x, v) for x, v in zip(t, y) if x >= begin] or [(t[-1], y[-1])]
    if take == "max":
        return max(v for _, v in part)
    if take == "min":
        return min(v for _, v in part)
    if take == "avg":
        span = part[-1][0] - part[0][0]
        area = sum((x2 - x1) * (v1 + v2) / 2 for (x1, v1), (x2, v2) in zip(part, part[1:]))
        return area / span if span else part[0][1]
    if take == "at":
        at = float(test["at"])
        for (x1, v1), (x2, v2) in zip(zip(t, y), list(zip(t, y))[1:]):
            if x1 <= at <= x2:
                return v1 + (v2 - v1) * ((at - x1) / (x2 - x1) if x2 > x1 else 0)
        return y[-1]
    if take in ("cross", "between"):
        _on_the_edge(list(zip(t, y)), float(test["level"]), begin)
    if take == "cross":
        level = float(test["level"])
        for (x1, v1), (x2, v2) in zip(part, part[1:]):
            if (v1 - level) * (v2 - level) <= 0 and v1 != v2:
                return x1 + (x2 - x1) * (level - v1) / (v2 - v1) - begin
        raise ValueError(f"la señal nunca cruza {level:g}")
    if take == "pp":
        return max(v for _, v in part) - min(v for _, v in part)
    if take == "between":
        first, second = float(test["level"]), float(test.get("level2", test["level"]))
        start = _crossings(part, first)
        if not start:
            raise ValueError(f"la señal nunca cruza {first:g}")
        after = [x for x in _crossings(part, second) if x > start[0]]
        if not after:
            raise ValueError(f"la señal no llega a {second:g} después de cruzar {first:g}")
        return after[0] - start[0]
    if take == "freq":
        ups = _crossings(part, float(test["level"]), rising=True)
        if len(ups) < 3:
            raise ValueError("no hay tres ciclos que medir")
        return (len(ups) - 1) / (ups[-1] - ups[0])
    raise ValueError(f"take no conoce «{take}»")


def _on_the_edge(points, level: float, begin: float) -> None:
    """Otro cruce justo antes de «from»: con otra versión de ngspice cae después y la prueba mide ese."""
    before = [x for x in _crossings(points, level) if x < begin]
    if before and begin - before[-1] < 0.05 * begin:
        raise ValueError(f"from está pegado a otro cruce ({before[-1]:.4g} s): ponlo a mitad de camino entre ese "
                         "cruce y el que quieres medir, y ajusta expect")


def _crossings(part, level: float, rising: bool = False) -> list[float]:
    out = []
    for (x1, v1), (x2, v2) in zip(part, part[1:]):
        if v1 != v2 and (v1 < level <= v2 or (not rising and v2 <= level < v1)):
            out.append(x1 + (x2 - x1) * (level - v1) / (v2 - v1))
    return out


def _alone(job: str) -> dict:
    """Una prueba en su propio proceso: un modelo que no converge no se puede parar desde
    dentro de ngspice, y aquí se corta sin dejar colgado el chat."""
    root = str(Path(__file__).resolve().parents[2])
    env = {**os.environ, "PYTHONIOENCODING": "utf-8",
           "PYTHONPATH": os.pathsep.join(filter(None, [root, os.environ.get("PYTHONPATH")]))}
    try:
        done = subprocess.run([sys.executable, "-m", "kicad_ai.components.chip"], input=job, env=env,
                              capture_output=True, text=True, encoding="utf-8", timeout=LIMIT_S,
                              creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except subprocess.TimeoutExpired:
        return {"error": f"ngspice no convergió en {LIMIT_S} s. Suaviza lo que salta de golpe (un RC de "
                         "1k y 10p tras cada comparación, tanh en vez de ? :) y no dejes nodos sin camino "
                         "a GND"}
    try:
        return json.loads(done.stdout.splitlines()[-1])
    except (IndexError, ValueError):
        return {"error": (done.stderr or "ngspice se cerró").strip()[-400:]}


def _job() -> None:
    from ..sim.engine import simulate
    job = json.load(sys.stdin)
    try:
        out = {"value": measure(simulate(deck(job["model"], job["values"], job["test"])), job["test"])}
    except Exception as err:  # noqa: BLE001  (el fallo de una prueba se le cuenta a la IA)
        out = {"error": str(err)[-600:]}
    print("\n" + json.dumps(out))


def _together(pairs: list[tuple[dict, dict]], values: dict) -> list[dict]:
    jobs = [json.dumps({"model": m, "values": values, "test": t}) for m, t in pairs]
    with ThreadPoolExecutor(4) as pool:
        return list(pool.map(_alone, jobs))


def unproven(model: dict, values: dict) -> list[str]:
    """Temas cuya prueba no depende del valor que dicen comprobar."""
    return insensitive(model, values, lambda pairs: [o.get("value") for o in _together(pairs, values)])


def run_tests(model: dict, values: dict) -> list[dict]:
    results = _together([(model, t) for t in model["tests"]], values)
    rows = []
    for t, out in zip(model["tests"], results):
        want = number(t["expect"], known(model, values, t))
        slack = max(abs(want) * float(t.get("tol_pct", 5)) / 100, float(t.get("tol_abs") or 0))
        row: dict[str, Any] = {"name": str(t.get("name", "")), "description": t.get("source", ""),
                               "target": want, "tolerance_pct": float(t.get("tol_pct", 5))}
        if "error" in out:
            row.update(simulated=None, error=out["error"], passed=False)
        else:
            got = out["value"]
            row.update(simulated=float(f"{got:.6g}"), passed=abs(got - want) <= slack + 1e-12)
            if want:
                row["error_pct"] = round((got - want) / want * 100, 2)
        rows.append(row)
    return rows


def weak_tests(tests: list[dict]) -> list[str]:
    """Tolerancias que darían por bueno cualquier cosa."""
    out = []
    for t in tests:
        if float(t.get("tol_pct", 5)) > 25:
            out.append(f"{t.get('name')}: más de un 25 % de tolerancia no comprueba nada")
    return out


def similar(function: str, pins: list[str], entries: list[dict], limit: int = 5) -> list[dict]:
    """Piezas de la familia que hacen lo mismo: por las palabras de su función y sus pines."""
    def words(text):
        return {w for w in re.split(r"[^a-z0-9áéíóúñ]+", str(text).lower()) if len(w) > 2}
    want, have = words(function), {p.lower() for p in pins or []}
    out = []
    for e in entries:
        if e.get("family") != FAMILY:
            continue
        theirs, its = words(e.get("function")), {str(p).lower() for p in e.get("pins") or []}
        by_word = len(want & theirs) / max(1, len(want))
        by_pin = len(have & its) / max(1, len(have | its)) if have else by_word
        score = round(0.5 * by_word + 0.5 * by_pin, 2)
        if score >= 0.35:
            out.append({**e, "similarity": score})
    return sorted(out, key=lambda e: -e["similarity"])[:limit]


def spice_text(rec_model: dict, pin_map: dict) -> str:
    return wrapped(rec_model["name"], rec_model, pin_map)


if __name__ == "__main__":
    _job()
