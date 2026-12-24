"""Qué pide el datasheet de una pieza y qué de eso está hecho.

La IA escribe el modelo, la huella y las reglas de placa; este módulo lee el mismo PDF y saca la
lista de lo que nombra: umbrales, límites de corriente, protecciones, tiempos, piezas externas,
vías térmicas, cobre... Nada de esa lista se puede callar. Cada tema queda ligado a una prueba que
de verdad depende de su valor, a una pieza externa o a una regla de placa; y solo se deja fuera
con la frase del datasheet que dice que esta variante no lo tiene, o si es un bus de datos.
"""

from __future__ import annotations

import re
from functools import lru_cache
from pathlib import Path

# id, título, cómo lo escriben los fabricantes, y si basta una mención (True) o hacen falta dos páginas
_SIM = (
    ("encendido", "Resistencia o caída de la salida encendida",
     r"on[- ]?(state )?resistance|R\s?DS\s?\(?\s?on|\bR[HL]S[_ ]?ON\b|\bRON\b|high-side (mosfet|fet) (on )?resistance"),
    ("logica", "Umbrales de las entradas",
     r"(input|logic)[- ](logic )?(high|low)[- ]?(level )?(threshold )?voltage|\bV\s?IH\b|\bV\s?IL\b"
     r"|enable (rising |falling )?threshold|(low|high)[- ]level input|input (low|high)"),
    ("histeresis", "Histéresis de entradas o protecciones", r"hysteresis"),
    ("uvlo", "Bloqueo por poca tensión", r"under[- ]?voltage|\bUVLO\b"),
    ("ovp", "Protección por tensión alta", r"over[- ]?voltage (protection|monitor|lock|shutdown|thresh)|\bOVP\b|\bOVLO\b"),
    ("ocp", "Corte por sobrecorriente o cortocircuito",
     r"over[- ]?current (protection|limit|detect|shutdown|thresh)|short[- ]circuit (protection|current)|\bOCP\b"),
    ("limite_corriente", "Límite o regulación de corriente",
     r"current[- ]limit|current (regulation|chopping)|\bITRIP\b"),
    ("tsd", "Corte por temperatura", r"thermal (shut ?down|overload)|over[- ]?temperature|\bTSD\b"),
    ("termica", "Calor: resistencia y masa térmica (impedancia transitoria)",
     r"transient thermal (impedance|resistance|response)"),
    ("reintento", "Qué hace tras un fallo: reintenta o se enclava",
     r"auto[- ]?(retry|restart|recovery)|hiccup|latch(ed)?[- ]?off|retry (time|setting)|fault retry"),
    ("tiempo_muerto", "Tiempo muerto entre los dos transistores",
     r"dead[- ]?time|shoot[- ]through|cross[- ]conduction"),
    ("rampa", "Rampa de la salida (slew rate, subida y bajada)",
     r"slew rate|(output )?(rise|fall) time|(rise|fall)ing time"),
    ("retardo", "Retardo de la entrada a la salida", r"propagation (delay|time)|(turn[- ]?on|turn[- ]?off) delay"),
    ("filtro", "Filtro o tiempo ciego", r"deglitch|blanking"),
    ("despertar", "Tiempo de arranque o de salida del reposo",
     r"wake[- ]?up|start[- ]?up time|(enable|turn[- ]?on) time"),
    ("rampa_arranque", "Arranque suave", r"soft[- ]?start"),
    ("reposo", "Modo de reposo o apagado", r"(shut ?down|sleep|standby)[- ](mode|current|supply)"),
    ("consumo", "Consumo propio", r"quiescent|supply current|operating current|ground current"),
    ("bomba", "Bomba de carga o bootstrap", r"charge[- ]?pump|boot ?strap"),
    ("medida", "Salida que mide la corriente",
     r"current[- ]sens(e|ing) (output|gain|ratio|scal|feedback|amplifier)|proportional (to the )?(load )?current|\bIPROPI\b"),
    ("fallo", "Salida de fallo o de alimentación correcta",
     r"n?fault (pin|output|indicat|report)|\bnFAULT\b|power[- ]?good|\bPGOOD\b"),
    ("diagnostico", "Diagnóstico de la carga", r"open[- ]load|(off|on)[- ]state diagnostic"),
    ("configuracion", "Pines que se configuran con una resistencia o un nivel",
     r"(three|tri|quad|four|six|seven|multi)[- ]level|resistor to (gnd|ground).{0,40}(set|select|config)|"
     r"configuration pins?"),
    ("referencia", "Tensión de referencia o de realimentación",
     r"(feedback|reference) voltage|\bV\s?(FB|REF)\b"),
    ("caida", "Caída mínima entre entrada y salida", r"drop ?out voltage"),
    ("oscilador", "Frecuencia propia de conmutación", r"(switching|oscillator) frequency"),
    ("reset", "Arranque desde cero (POR) y borrado de fallos", r"power[- ]on reset|reset pulse|clear.{0,20}fault"),
)
_BOARD = (
    ("desacoplo", "Condensador junto a la alimentación",
     r"(decoupling|bypass|input) capacitor|bypassed (to|with)|ceramic (bypass )?capacitor"),
    ("reserva", "Condensador de reserva (bulk)", r"bulk (capacit|storage)|local bulk"),
    ("bomba_externa", "Condensador de la bomba de carga o del bootstrap",
     r"(charge[- ]?pump|boot ?strap|flying|boot) capacitor|capacitor (from|between).{0,30}\b(VCP|BST|BOOT|CB)\b"
     r"|\bCVCP\b"),
    ("salida", "Condensador de salida", r"output capacit(or|ance)"),
    ("inductor", "Inductor de salida", r"inductor selection|output inductor|recommended inductor"),
    ("resistencias", "Resistencias que tiene que llevar fuera",
     r"pull[- ]?up resistor|feedback resistor|resistor divider|(external|sense) resistor|\bR(IPROPI|SENSE|SET|FB\d?)\b"),
    ("vias", "Vías térmicas o de potencia", r"thermal vias?\b|numerous vias|multiple vias|vias? (under|in|within|to connect)"
     r"|\bTYP VIA\b|vias are optional"),
    ("cobre", "Cobre para sacar el calor o la corriente",
     r"copper (area|pour|plane|plating)|heat ?sink|exposed (thermal )?pad|thermal pad|ground plane|power ?pad\b"),
    ("anchos", "Pistas anchas y cortas", r"as wide as|wide (trace|pcb|copper|and short)|thick trace|short and wide"
     r"|high[- ]current path"),
    ("mascara", "Máscara de soldadura que abre menos que el cobre (campo mask de los pads)",
     r"metal under\s+solder mask[\s\S]{20,}?metal under\s+solder mask"),
    ("pasta", "Pasta de soldar por ventanas", r"solder paste example|stencil"),
    ("cristal", "Cristal y sus condensadores", r"crystal (oscillator|load|layout)|load capacitors"),
    ("antena", "Zona libre de la antena", r"antenna (area|keep|clearance|placement)"),
    ("aislamiento", "Distancia de aislamiento", r"creepage"),
)
TITLES = {t[0]: t[1] for t in _SIM + _BOARD}
SIM_TOPICS = {t[0] for t in _SIM}
BOARD_TOPICS = {t[0] for t in _BOARD}
_COMPILED = [(i, re.compile(rx, re.I)) for i, _, rx in _SIM + _BOARD]
_INDEX = re.compile(r"(?:\.[ \t]?){5,}[ \t]*\d+")
_HEADING = re.compile(r"^(\d{1,2}(?:\.\d{1,2}){1,4})[ \t]+([A-Z][^.=<>±]{3,70})$")
_CHAPTER = re.compile(r"feature description|electrical characteristics|functional description|"
                      r"device functional modes|protection|switching waveforms", re.I)
_DULL = re.compile(r"overview|block diagram|variant$|package$|register|SPI|I2C|I²C|frame|daisy|thermal imped|"
                   r"feature description|electrical characteristics|external components|device configuration|"
                   r"typical characteristics|timing requirements|functional modes|switching waveforms|"
                   r"switching parameters|protection and diagnostics|setting$|recirculation", re.I)


@lru_cache(maxsize=4)
def _pages(path: str, stamp: int) -> tuple:
    from .datasheet import read_pdf_text
    return tuple((p["page"], p["text"]) for p in read_pdf_text(path, max_chars=3_000_000)["pages"]
                 if len(_INDEX.findall(p["text"])) < 5)


def pages(path: str | Path) -> tuple:
    path = Path(path).expanduser()
    return _pages(str(path), path.stat().st_mtime_ns if path.is_file() else 0)


def topics(path: str | Path) -> list[dict]:
    """Lo que nombra el datasheet: {id, title, kind: sim|board, pages, quote}."""
    out, text = [], pages(path)
    for tid, rx in _COMPILED:
        hits = [(n, m) for n, t in text if (m := rx.search(t))]
        # Una mención suelta en las notas de garantía o en una pieza vecina no es una función.
        if len(hits) < (1 if tid in BOARD_TOPICS else 2):
            continue
        n, m = hits[0]
        page = dict(text)[n]
        line = " ".join(page[max(0, m.start() - 60):m.end() + 60][:200].split())
        out.append({"id": tid, "title": TITLES[tid], "kind": "sim" if tid in SIM_TOPICS else "board",
                    "pages": [k for k, _ in hits][:6], "quote": line})
    return out + _headings(text, out)


def _headings(text, known: list[dict]) -> list[dict]:
    """Apartados con comportamiento que no caen en ningún tema conocido."""
    found, chapters, seen = [], set(), set()
    for n, t in text:
        for line in t.splitlines():
            m = _HEADING.match(line.strip())
            if not m or re.search(r"\d\s?(V|A|°C|mA|µA|Ω)\b", m[2]):
                continue
            num, title = m[1], m[2].strip()
            if _CHAPTER.search(title):
                chapters.add(num)
            inside = any(num.startswith(c + ".") for c in chapters)
            if not inside or num in seen or _DULL.search(title) \
                    or any(rx.search(title) for i, rx in _COMPILED if i in {k["id"] for k in known}):
                continue
            seen.add(num)
            found.append({"id": "ap_" + num.replace(".", "_"), "title": f"{num} {title}", "kind": "sim",
                          "pages": [n], "quote": line.strip()})
    return found[:25]


_TABLE = re.compile(r"\bMIN\b.{0,12}\b(TYP|NOM)\b.{0,12}\bMAX\b", re.I)
_SECTION = re.compile(r"^(?:\d{1,2}(?:\.\d{1,2}){1,3}|Table \d+[-.\d]*:?)\s+([A-Z][A-Za-z][^<>=≤≥]{2,88})$")
_SYMBOL = re.compile(r"^((?:[VIRTtfCSAGQPKDMOBLZ]|Offset|Match)[A-Za-z0-9_/()+\-]{1,17})(?:\s+(.*))?$")
_UNIT = r"(?:[mµuknpMG]?(?:V|A|s|Hz|HZ|Ω|W|F|H|C)|[KM]Ω|V/[µun]?s|A/A|V/V|°C|dB)"
_ROW = re.compile(rf"(?<![A-Za-z\d.])[-+±]?\d[\d.,]*\s*(?:VVM[+\d.]*)?\s?{_UNIT}(?:\s|$)")
_LEVEL = re.compile(r"\bLVL\s?\d|\blevel \d|\bmode \d|\bgain = ", re.I)
_OTHER_BUS = re.compile(r"\((?:SPI|I2C|I²C|UART)[^)]{0,8}only\)|\bSPI\)\s*$", re.I)
# Palabras y pines que abren una línea de texto, no el símbolo de una fila.
_NOT_SYMBOL = {"OUT", "GND", "POR", "STANDBY", "SLEEP", "ACTIVE", "VDD", "VCC", "VM", "DC", "RF", "ADC", "IO", "CONT",
               "TRIG", "THRES", "RESET", "LOW", "HIGH", "TO", "All", "Min", "Max", "Typ", "This", "The", "Pin", "Load"}
_ONLY_BUS = re.compile(r"\b(?:SPI|I2C|I²C)\b[^.]{0,8}\bvariant", re.I)
_TOLERANCE = re.compile(r"accuracy|toleranc|match|mismatch|error|variation|drift|_ERR", re.I)
_WORDS = re.compile(r"[a-z]{3,}")


@lru_cache(maxsize=4)
def _parameters(path: str, stamp: int) -> tuple:
    found: dict[str, dict] = {}
    for page, text in _pages(path, stamp):
        lines = [" ".join(l.split()) for l in text.splitlines()]
        section, table, symbol, bare = "", -99, None, False
        for i, line in enumerate(lines):
            if m := _SECTION.match(line):
                section, symbol, table = m[1], None, -99
            if _TABLE.search(line):
                table, symbol = i, None
                continue
            if i - table > 90 or _BUS.search(section):
                continue
            m = _SYMBOL.match(line)
            # El símbolo va delante de su descripción, en la misma línea o en la siguiente.
            told = (m[2] or (lines[i + 1] if i + 1 < len(lines) else "")) if m else ""
            if bare:                                    # descripción de un símbolo que iba solo
                m = None
            bare = False
            if m and re.search(r"[A-Z]", m[1]) and m[1] not in _NOT_SYMBOL and _WORDS.search(told) \
                    and not re.search(r"-[a-z]{2}|^[A-Z][a-z]+$", m[1]) and not re.match(r"[=<>≤≥]", told):
                bare = not m[2]
                name = m[1].rstrip("(-/")
                symbol = found.setdefault(name, {"symbol": name, "title": told[:80], "page": page, "rows": []})
            if symbol is not None and _ROW.search(line) and not _OTHER_BUS.search(line) \
                    and not (_ONLY_BUS.search(line) and "HW" not in line):
                symbol["rows"].append(line[:90])
    return tuple(f for f in found.values() if f["rows"])


def parameters(path: str | Path) -> tuple:
    """Los datos de las tablas eléctricas: {symbol, title, page, rows}; rows, las filas con número
    que valen para la pieza (sin las que solo existen por un bus)."""
    path = Path(path).expanduser()
    return _parameters(str(path), path.stat().st_mtime_ns if path.is_file() else 0)


# Lo que cambia si la pieza se quema, regula o mide: solo falta si esta variante no lo tiene.
HARD = {"encendido", "termica", "logica", "uvlo", "ovp", "ocp", "limite_corriente", "tsd", "reintento",
        "tiempo_muerto", "rampa", "retardo", "despertar", "medida", "fallo", "bomba", "configuracion", "referencia",
        "caida", "oscilador"}
REASONS = {"otra_variante": "el datasheet dice que lo tiene otra variante de la pieza",
           "comunicacion": "es el protocolo de un bus de datos",
           "tolerancia": "es el margen de fábrica de otro dato que ya está en el modelo",
           "mencion": "el datasheet lo nombra, pero no es algo que haga esta pieza"}
_BUS = re.compile(r"SPI|I2C|I²C|UART|serial|register|frame|CAN\b|LIN\b|protocol|interface", re.I)


def squash(text: str) -> str:
    return re.sub(r"[^a-z0-9µωΩ±.]+", "", str(text).lower()).replace("μ", "µ")


def quoted(path: str | Path, quote: str, page: int | None = None) -> bool:
    """La cita está de verdad en el datasheet (en esa página, si la da)."""
    want = squash(quote)
    return len(want) >= 12 and any(want in squash(t) for n, t in pages(path) if page in (None, n))


def skipped(path, topic: dict, entry: dict) -> str:
    """Por qué no vale dejar fuera un tema; vacío si vale."""
    why = entry.get("skip")
    if why not in REASONS:
        return "skip vale " + ", ".join(REASONS)
    if topic["id"] in HARD and why != "otra_variante":
        return "de esto depende que la pieza funcione o se queme: hay que hacerlo"
    if why == "tolerancia":
        return "" if _TOLERANCE.search(topic["title"] + topic["id"]) else "no es una tolerancia, es un dato"
    if why == "comunicacion" and not _BUS.search(f"{topic['title']} {entry.get('quote', '')}"):
        return "no es un bus de datos"
    if not path:
        return ""
    if not quoted(path, entry.get("quote", "")):
        return "quote tiene que ser la frase literal del datasheet que lo dice"
    return ""


def inert_pins(body: list[str], pins: list[str], pin_map: dict, unused: set[str] = frozenset()) -> list[str]:
    """Pines que solo tienen una resistencia o un condensador: conectarlos no cambia nada."""
    alive = set()
    for line in body:
        words = str(line).split()
        if not words or words[0][0] in ".*":
            continue
        kind = words[0][0].upper()
        if kind not in "RCL":
            alive.update(re.findall(r"[A-Za-z]\w*", line))
    used = set(pin_map.values())
    out = []
    for p in pins:
        if p in alive or p not in used or p in unused or re.fullmatch(r"(?i)(NC|DNC|RSVD|EP|PAD)_?\w*", p):
            continue
        joined = any(str(l).split()[0][0].upper() in "RL" and p in str(l).split()[1:3]
                     and set(str(l).split()[1:3]) & (alive - {"GND", "AGND", "PGND", "VSS"}) for l in body
                     if len(str(l).split()) > 3)
        if not joined:
            out.append(p)
    return out


def _plain(symbol: str) -> str:
    return re.sub(r"[^a-z0-9]", "", symbol.lower())


def missing_parameters(path, model: dict, sources: dict) -> list[str]:
    """Filas de las tablas eléctricas que el modelo no tiene. Una fila está si algún valor la nombra en su
    fuente («p. 13, SRHSOFF»), con un valor por nivel si cambia por niveles, o si coverage la explica."""
    cited: dict[str, int] = {}
    for where in sources.values():
        for word in {_plain(w) for w in re.split(r"[\s,;:()«»\"']+", str(where)) if w}:
            cited[word] = cited.get(word, 0) + 1
    rows = {_plain(str(c.get("topic", ""))): c for c in model.get("coverage") or []}
    out = []
    for p in parameters(path):
        key, entry = _plain(p["symbol"]), rows.get(_plain(p["symbol"]))
        where = f"{p['symbol']} ({p['title'][:60]}, p. {p['page']})"
        if entry and entry.get("skip"):
            topic = {"id": p["symbol"], "title": p["title"]}
            if entry["skip"] == "mencion":
                seen = "; ".join(r[-34:].strip() for r in p["rows"][:7])
                out.append(f"{where}: el datasheet le pone número, así que no es una mención: hay que hacerlo. {seen}")
            elif why := skipped(path, topic, entry):
                out.append(f"{where}: {why}")
            continue
        levels = [r for r in p["rows"] if _LEVEL.search(r)]
        need = len(levels) if len(levels) > 1 else 1
        have = cited.get(key, 0) or (need if entry else 0)
        if have < need:
            seen = "; ".join(r[-34:].strip() for r in (levels or p["rows"])[:7])
            out.append(f"{where}: " + (f"tiene {need} niveles y hay {have}. " if need > 1 else "sin hacer. ") + seen)
    return out


def untested_values(model: dict, values: dict) -> list[str]:
    """Números del datasheet que ninguna prueba compara: podrían estar mal y nadie lo vería."""
    said = " ".join(str(t.get("expect", "")) for t in model.get("tests") or [])
    said += " " + " ".join(str(c.get("value", "")) for c in model.get("coverage") or [])
    return sorted(k for k, v in values.items() if isinstance(v, (int, float)) and not isinstance(v, bool)
                  and not re.search(rf"\b{re.escape(k)}\b", said))


def idle_values(model: dict, values: dict) -> list[str]:
    """Números leídos del datasheet que el modelo no usa."""
    text = " ".join(map(str, model.get("body") or []))
    return sorted(k for k, v in values.items() if isinstance(v, (int, float)) and not isinstance(v, bool)
                  and not re.search(rf"\b{re.escape(k)}\b", text))


_RETRIES = re.compile(r"auto[- ]?(retry|restart|recovery)|hiccup|retry (time|setting)|fault retry", re.I)


def one_retry(path, model: dict) -> list[str]:
    """Una pieza que reintenta lo hace mientras dure el fallo. Un modelo que solo se prueba una vez puede
    quedarse encendido sobre el corto al segundo intento."""
    entry = next((c for c in model.get("coverage") or [] if c.get("topic") == "reintento"), None)
    if not entry or entry.get("skip") or not any(_RETRIES.search(t) for _, t in pages(path)):
        return []
    tests = {t.get("name"): t for t in model.get("tests") or []}
    if any(str(tests.get(n, {}).get("take")).lower() == "freq" for n in entry.get("tests") or []):
        return []
    return ["reintento: falta la prueba con el fallo permanente. Deja la salida en corto todo el rato, stop de al menos "
            "cuatro reintentos y take freq sobre la salida, con expect 1/(t_ocp+t_retry): tiene que cortar y volver a "
            "probar siempre, no una sola vez (receta corte_y_reintento)"]


def shape_problems(model: dict) -> list[str]:
    """Que la cobertura hable de pruebas y valores que existen. Vale sin el PDF."""
    tests = {t.get("name") for t in model.get("tests") or []}
    load: dict[str, int] = {}
    out = []
    for c in model.get("coverage") or []:
        name = c.get("topic", "?")
        if c.get("skip"):
            continue
        if not c.get("tests"):
            out.append(f"{name}: falta tests, el nombre de la prueba que lo comprueba")
        if lost := [t for t in c.get("tests") or [] if t not in tests]:
            out.append(f"{name}: no hay ninguna prueba llamada {', '.join(map(str, lost))}")
        if c.get("value") not in model["params"]:
            out.append(f"{name}: value tiene que ser el nombre del valor que manda en él")
        for t in c.get("tests") or []:
            load[t] = load.get(t, 0) + 1
    out += [f"la prueba {t} no puede comprobar {n} temas a la vez" for t, n in load.items() if n > 3]
    return out


def gaps(path, model: dict, values: dict, pin_map: dict, unused: set[str] = frozenset(),
         sources: dict | None = None) -> list[str]:
    """Lo que falta para que el modelo haga todo lo que dice su datasheet."""
    done = {c.get("topic"): c for c in model.get("coverage") or []}
    out = []
    for t in topics(path) if path else []:
        if t["kind"] != "sim":
            continue
        entry = done.get(t["id"])
        where = f"{t['id']} ({t['title']}, p. {', '.join(map(str, t['pages'][:4]))})"
        if entry is None:
            out.append(f"{where}: sin hacer")
        elif entry.get("skip") and (why := skipped(path, t, entry)):
            out.append(f"{where}: {why}")
    out += shape_problems(model)
    if dead := inert_pins(model["body"], model["pins"], pin_map, unused):
        out.append("pines que no hacen nada en el modelo: " + ", ".join(dead))
    if idle := idle_values(model, values):
        out.append("valores leídos que el modelo no usa: " + ", ".join(idle))
    if blind := untested_values(model, values):
        out.append("valores que ninguna prueba comprueba (ni en expect ni como value de coverage): " + ", ".join(blind))
    for k, v in model["params"].items():
        if re.match(r"c_?th", k) and 0 < float(v) < 1e-4:
            out.append(f"{k}={v:g} J/°C es una masa térmica irreal: la pieza se apagaría en microsegundos. Usa la de la "
                       "impedancia transitoria y, en la prueba, set con una menor")
    if path:
        out += one_retry(path, model)
        out += missing_parameters(path, model, sources or {})
    return out


def insensitive(model: dict, values: dict, run) -> list[str]:
    """Temas cuya prueba saldría igual con otro valor: no lo están comprobando.

    run(model, tests) devuelve lo medido por cada prueba, en orden (None si falló)."""
    tests = {t["name"]: t for t in model["tests"]}
    left = [c for c in model.get("coverage") or [] if not c.get("skip") and c.get("value") in model["params"]]
    base = run([(model, tests[n]) for c in left for n in c["tests"]])
    base = dict(zip([(c["topic"], n) for c in left for n in c["tests"]], base))
    for factor in (1.4, 0.6):
        jobs, keys = [], []
        for c in left:
            v = float(model["params"][c["value"]])
            other = {**model, "params": {**model["params"], c["value"]: v * factor if v else factor}}
            for n in c["tests"]:
                jobs.append((other, tests[n]))
                keys.append((c["topic"], n))
        moved = set()
        for key, got in zip(keys, run(jobs)):
            old = base[key]
            slack = max(abs(old or 0) * 0.02, float(tests[key[1]].get("tol_abs") or 0) / 2, 1e-12)
            if old is not None and (got is None or abs(got - old) > slack):
                moved.add(key[0])
        left = [c for c in left if c["topic"] not in moved]
        if not left:
            break
    return [f"{c['topic']}: su prueba da lo mismo con otro {c['value']}, así que no lo comprueba" for c in left]
