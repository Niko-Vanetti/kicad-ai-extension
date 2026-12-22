"""Qué redes se rutean, cuáles no se tocan y con qué ancho y separación.

El enrutador solo entiende clases de red. Aquí se traduce a clases lo que KiCad AI
sabe: los avisos de la placa, lo que pide la IA y las reglas del .kicad_dru.
"""

from __future__ import annotations

import copy
import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from fnmatch import fnmatchcase

from ..sim.board import POWER_RE, Board, rail_voltage

GUIDED = "KiCadAI_ruteo"
MANUAL = "KiCadAI_manual"
EXACT = "KiCadAI_ancho"      # sin estrechar al llegar a los pines
WIDE_MM = 0.4          # desde este ancho se trata como potencia

# Redes que se rutean a mano: el sitio exacto de la pista importa más que llegar.
SENSITIVE_RE = re.compile(
    r"(^|[_/.-])(SW|LX|PH|BST|BOOT|FB|VFB|COMP|RT|XTAL\w*|XIN|XOUT|XI|XO|OSC\w*|ANT\w*|RF\w*)\d*$",
    re.I)
PAIR_RE = re.compile(r"([+-]|_[PN]|D[PMN])$", re.I)


@dataclass
class Intent:
    """Lo que la IA pide para unas redes. Los nombres admiten * y ?."""
    nets: list[str]
    width_mm: float | None = None
    clearance_mm: float | None = None
    keep: bool = False          # no tocar
    reroute: bool = False       # volver a rutear aunque no tenga avisos o esté protegida
    reason: str = ""

    @classmethod
    def from_dict(cls, d: dict) -> "Intent":
        nets = d.get("nets") or []
        nets = [nets] if isinstance(nets, str) else [str(n) for n in nets]
        if not nets:
            raise ValueError("Cada intención necesita al menos una red en «nets».")

        def mm(key: str) -> float | None:
            if d.get(key) is None:
                return None
            v = float(d[key])
            if not 0.05 <= v <= 20:
                raise ValueError(f"{key} = {v} mm no es razonable (0,05 a 20 mm).")
            return v

        out = cls(nets, mm("width_mm"), mm("clearance_mm"), bool(d.get("keep")),
                  bool(d.get("reroute")), str(d.get("reason") or ""))
        if out.keep and out.reroute:
            raise ValueError("Una red no puede llevar «keep» y «reroute» a la vez.")
        return out


@dataclass
class Guide:
    mode: str
    reroute: set[str] = field(default_factory=set)
    protected: dict[str, str] = field(default_factory=dict)     # red -> motivo
    manual: dict[str, str] = field(default_factory=dict)        # sin rutear, a mano
    width: dict[str, float] = field(default_factory=dict)
    clearance: dict[str, float] = field(default_factory=dict)
    spread: set[str] = field(default_factory=set)               # redes que hay que separar
    exact: set[str] = field(default_factory=set)                # ancho mínimo del datasheet
    notes: list[str] = field(default_factory=list)


def _match(names, patterns) -> set[str]:
    return {n for n in names if any(n == p or fnmatchcase(n, p) for p in patterns)}


# ---------------------------------------------------------------- reglas .kicad_dru

def _blocks(text: str) -> list[str]:
    """Cada (rule ...) entero, sin comentarios y respetando las comillas."""
    text = "\n".join(l for l in text.splitlines() if not l.lstrip().startswith("#"))
    out, depth, start, quoted = [], 0, 0, False
    for i, ch in enumerate(text):
        if ch == '"':
            quoted = not quoted
        elif not quoted and ch == "(":
            if depth == 0:
                start = i
            depth += 1
        elif not quoted and ch == ")":
            depth -= 1
            if depth == 0 and text.startswith("(rule", start):
                out.append(text[start:i + 1])
    return out


_TERM = re.compile(r"\s*\(*\s*A\.(NetName|NetClass)\s*==\s*'([^']+)'\s*\)*\s*$")


def clearance_rules(text: str, nets, classes: dict[str, str]) -> tuple[dict[str, float], list[str]]:
    """Separaciones por red que se pueden traducir, y las reglas que no.

    Lo que no se traduce no se pierde: el DRC de KiCad lo comprueba después."""
    found: dict[str, float] = {}
    skipped: list[str] = []
    for block in _blocks(text or ""):
        m = re.search(r"\(constraint\s+clearance\s+[^()]*\(min\s+([\d.]+)\s*(mm|mil|in)?\s*\)", block)
        cond = re.search(r'\(condition\s+"([^"]*)"\)', block)
        if not m or not cond:
            continue
        name = re.match(r'\(rule\s+"?([^"\n(]+)', block)
        terms = [_TERM.match(t) for t in cond[1].split("||")]
        if not all(terms) or "(layer" in block:
            skipped.append(name[1].strip() if name else "sin nombre")
            continue
        mm = float(m[1]) * {"mil": 0.0254, "in": 25.4}.get(m[2] or "mm", 1.0)
        for t in terms:
            hit = (_match(nets, [t[2]]) if t[1] == "NetName"
                   else {n for n in nets if fnmatchcase(classes.get(n, "Default"), t[2])})
            for n in hit:
                found[n] = max(found.get(n, 0.0), mm)
    return found, skipped


# ---------------------------------------------------------------- clases del proyecto

def net_classes(project: dict, nets) -> dict[str, str]:
    """Clase de cada red según el .kicad_pro."""
    ns = project.get("net_settings") or {}
    order = {c.get("name"): c.get("priority", 0) for c in ns.get("classes") or []}
    out: dict[str, str] = {}
    for n in nets:
        hits = [p.get("netclass") for p in ns.get("netclass_patterns") or []
                if p.get("pattern") and _match([n], [p["pattern"]])]
        own = (ns.get("netclass_assignments") or {}).get(n)
        hits += own if isinstance(own, list) else [own] if own else []
        hits = [h for h in hits if h in order]
        out[n] = min(hits, key=lambda h: order[h]) if hits else "Default"
    return out


def default_clearance(project: dict) -> float:
    for c in (project.get("net_settings") or {}).get("classes") or []:
        if c.get("name") == "Default":
            return float(c.get("clearance") or 0.15)
    return 0.15


def guided_project(project: dict, guide: Guide, spread_mm: float) -> dict:
    """Copia del .kicad_pro con las clases de la guía. Solo la usa el enrutador; el
    DRC se corre siempre con el proyecto original."""
    out = copy.deepcopy(project)
    ns = out.setdefault("net_settings", {})
    classes = ns.setdefault("classes", [])
    if not any(c.get("name") == "Default" for c in classes):
        classes.append({"name": "Default", "clearance": 0.15, "track_width": 0.2,
                        "via_diameter": 0.6, "via_drill": 0.3, "priority": 2147483647})
    by_name = {c["name"]: c for c in classes}
    nets = (set(guide.width) | set(guide.clearance) | guide.reroute | guide.spread
            | set(guide.manual))
    current = net_classes(project, nets)
    groups: dict[tuple, list[str]] = defaultdict(list)
    for n in sorted(nets):
        base = by_name[current[n]]
        gap = max(guide.clearance.get(n, 0.0), float(base.get("clearance") or 0.0),
                  spread_mm if n in guide.spread else 0.0)
        width = guide.width.get(n) or base.get("track_width")
        kind = MANUAL if n in guide.manual else EXACT if n in guide.exact else GUIDED
        groups[(kind, current[n], width, round(gap, 4))].append(n)
    for c in classes:            # las de la guía mandan sobre las del proyecto
        if c["name"] != "Default":
            c["priority"] = int(c.get("priority") or 0) + len(groups)
    patterns, assigned = [], dict(ns.get("netclass_assignments") or {})
    for i, ((kind, base, width, gap), members) in enumerate(groups.items()):
        name = f"{kind}_{i}"
        new = {**by_name[base], "name": name, "priority": i, "clearance": gap}
        if width:
            new["track_width"] = width
        classes.append(new)
        for n in members:
            patterns.append({"netclass": name, "pattern": n})
            assigned.pop(n, None)
    ns["netclass_patterns"] = patterns + list(ns.get("netclass_patterns") or [])
    ns["netclass_assignments"] = assigned
    return out


def guide_classes(project: dict, kind: str) -> list[str]:
    return [c["name"] for c in project["net_settings"]["classes"] if c["name"].startswith(kind)]


def _apply_datasheet(g: Guide, rules: list[dict], nets: set[str]) -> None:
    """Pasa al enrutador lo que entiende (ancho y separación) y protege lo que no."""
    for r in rules:
        hit = _match(nets, r.get("nets") or [])
        for n in hit:
            if r["kind"] == "min_width":
                g.width[n] = max(g.width.get(n, 0.0), r["value"])
                g.exact.add(n)
            elif r["kind"] == "clearance":
                g.clearance[n] = max(g.clearance.get(n, 0.0), r["value"])
            elif r["kind"] in ("max_length", "max_vias", "layer"):
                g.protected[n] = ("regla del datasheet de " + r["ref"] +
                                  " que el enrutador no sabe cumplir (" + r["kind"] + ")")


# ---------------------------------------------------------------- la guía

def protections(board: Board, hv: dict[str, float]) -> dict[str, str]:
    """Redes que no se tocan si nadie lo pide, con el motivo."""
    widest: dict[str, float] = defaultdict(float)
    for s in board.segs:
        widest[s.net] = max(widest[s.net], s.width_mm)
    nets = set(board.nets())
    out: dict[str, str] = {}
    for n in nets:
        short = n.rsplit("/", 1)[-1]
        if re.search(r"GND|^VSS", short, re.I) or POWER_RE.match(short) or rail_voltage(n):
            out[n] = "alimentación o tierra"
        elif widest[n] >= WIDE_MM:
            out[n] = f"pista ancha ({widest[n]:g} mm)"
        elif n in hv:
            out[n] = f"separación propia de {hv[n]:g} mm"
        elif SENSITIVE_RE.search(short):
            out[n] = "nodo delicado (conmutación, realimentación, cristal o RF)"
        elif PAIR_RE.search(short) and any(
                m != n and m[:-1] == n[:-1] and PAIR_RE.search(m) for m in nets):
            out[n] = "par diferencial"
    return out


def build_guide(board: Board, problems: list[dict], project: dict, rules: str = "",
                intents: list[Intent] | None = None, mode: str = "avisos",
                layout_rules: list[dict] | None = None) -> Guide:
    if mode not in ("avisos", "completar"):
        raise ValueError("El modo es «avisos» (corregir lo señalado) o «completar» (lo que falta).")
    g = Guide(mode)
    nets = set(board.nets())
    hv, skipped = clearance_rules(rules, nets, net_classes(project, nets))
    g.clearance.update(hv)
    if skipped:
        g.notes.append("Reglas que el enrutador no entiende y que comprueba el DRC de KiCad: "
                       + ", ".join(skipped) + ".")
    g.protected = protections(board, hv)

    # El ancho que ya usa cada red vale más que el de la clase: lo eligió alguien.
    used: dict[str, Counter] = defaultdict(Counter)
    for s in board.segs:
        used[s.net][round(s.width_mm, 4)] += s.length_mm
    g.width = {n: c.most_common(1)[0][0] for n, c in used.items()}

    _apply_datasheet(g, layout_rules or [], nets)

    flagged = {n for p in problems if str(p.get("id", "")).startswith("sep-")
               for n in p.get("nets") or [] if n in nets}
    asked: set[str] = set()
    fixed: set[str] = set()       # con ancho decidido por la IA
    for it in intents or []:
        hit = _match(nets, it.nets)
        if not hit:
            g.notes.append(f"No hay ninguna red llamada {', '.join(it.nets)}.")
        for n in hit:
            if it.width_mm:
                # el mínimo del datasheet manda sobre lo que pida la IA
                g.width[n] = max(it.width_mm, g.width[n] if n in g.exact else 0.0)
                fixed.add(n)
            if it.clearance_mm:
                g.clearance[n] = max(g.clearance.get(n, 0.0), it.clearance_mm)
            if it.keep:
                g.protected[n] = it.reason or "la IA pidió no tocarla"
                asked.discard(n)
            if it.reroute:
                asked.add(n)
                g.protected.pop(n, None)
    g.spread = flagged - set(g.protected)
    if mode == "avisos":
        g.reroute = (flagged | asked) - set(g.protected)
    else:
        planes = {z.get("net") for z in board.zones}
        for n, why in g.protected.items():
            if n in planes or n in used and "datasheet" not in why:
                continue
            if "datasheet" in why:
                g.manual[n] = why
            elif n not in fixed and n not in g.exact:
                g.manual[n] = why + "; falta decidir su ancho"
    return g
