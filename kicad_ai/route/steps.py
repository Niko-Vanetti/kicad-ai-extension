"""De la placa ruteada en una copia a una lista ordenada de pistas y vías.

`route_suggest` deja la mejor ruta en una copia de la placa. Para verla crecer en la
placa abierta hace falta saber qué poner y qué quitar, y en qué orden. Aquí se
compara el cobre de la placa original con el de la copia, red a red, y se ordena:

- Las redes van de lo crítico a lo fácil: primero los nodos delicados (conmutación,
  realimentación, cristal, RF), después los pares, la potencia y al final las señales.
  Dentro de cada grupo, la red con más pista nueva va antes.
- Dentro de una red, primero se quita su ruta vieja (si la había) y luego la nueva
  crece desde los pads o el cobre que ya estaba, tramo a tramo.
- Los tramos seguidos en la misma capa y con el mismo ancho se juntan en una sola
  pista con varios puntos, que es una operación de la sesión en vivo.

Solo lee archivos y devuelve datos: no habla con KiCad. La colocación en la placa
abierta, de pocas en pocas y con pausa, la hace `kicad_ai/live/route_play.py`.
"""

from __future__ import annotations

from collections import Counter, defaultdict, deque
from dataclasses import dataclass, field
from typing import Any

from ..sim.board import POWER_RE, Board, Seg, Via, rail_voltage
from .guide import PAIR_RE, SENSITIVE_RE, WIDE_MM

DIGITS = 3                     # mm redondeados a la micra para comparar cobre

# Prioridad de cada red: cuanto menor, antes se coloca.
SENSITIVE, PAIR, POWER, SIGNAL = range(4)
PRIORITY_NAMES = {SENSITIVE: "nodo delicado", PAIR: "par diferencial", POWER: "potencia",
                  SIGNAL: "señal"}


def _pt(p) -> tuple[float, float]:
    return (round(float(p[0]), DIGITS), round(float(p[1]), DIGITS))


def seg_key(s: Seg) -> tuple:
    """Lo que identifica un tramo, sin importar su sentido."""
    a, b = sorted((_pt(s.a), _pt(s.b)))
    mid = _pt(s.mid) if s.mid else None
    return ("arc" if mid else "track", s.net, s.layer, a, b, mid, round(s.width_mm, DIGITS))


def via_key(v: Via) -> tuple:
    return ("via", v.net, _pt((v.x, v.y)), round(v.size_mm, DIGITS), round(v.drill_mm, DIGITS))


def copper_keys(board: Board) -> Counter:
    out: Counter = Counter(seg_key(s) for s in board.segs)
    out.update(via_key(v) for v in board.vias)
    return out


def snapshot_key(item: dict[str, Any]) -> tuple | None:
    """La misma clave para un item de la foto de la sesión en vivo (BoardSnapshot)."""
    kind = item.get("type")
    if kind in ("track", "arc"):
        a, b = sorted((_pt(item["start"]), _pt(item["end"])))
        mid = _pt(item["mid"]) if kind == "arc" and item.get("mid") else None
        return ("arc" if mid else "track", item.get("net") or "", item.get("layer"), a, b, mid,
                round(float(item["width_mm"]), DIGITS))
    if kind == "via":
        return ("via", item.get("net") or "", _pt((item["x_mm"], item["y_mm"])),
                round(float(item["diameter_mm"]), DIGITS), round(float(item["drill_mm"]), DIGITS))
    return None


def key_to_geometry(key: tuple) -> dict[str, Any]:
    """Una clave de cobre en el formato de la foto de la sesión en vivo."""
    if key[0] == "via":
        _k, net, (x, y), size, drill = key
        return {"type": "via", "net": net, "x_mm": x, "y_mm": y, "diameter_mm": size,
                "drill_mm": drill}
    kind, net, layer, a, b, mid, width = key
    out = {"type": kind, "net": net, "layer": layer, "start": list(a), "end": list(b),
           "width_mm": width}
    if mid:
        out["mid"] = list(mid)
    return out


def net_priority(net: str, width_mm: float) -> int:
    if SENSITIVE_RE.search(net):
        return SENSITIVE
    if PAIR_RE.search(net):
        return PAIR
    if POWER_RE.match(net) or rail_voltage(net) is not None or width_mm >= WIDE_MM:
        return POWER
    return SIGNAL


@dataclass
class NetSteps:
    net: str
    priority: int
    remove: list[dict[str, Any]] = field(default_factory=list)   # geometría de lo que se quita
    add: list[dict[str, Any]] = field(default_factory=list)      # operaciones en orden
    length_mm: float = 0.0
    vias: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {"red": self.net, "tipo": PRIORITY_NAMES[self.priority],
                "quitar": len(self.remove), "pistas": sum(1 for o in self.add
                                                          if o["op"] != "add_via"),
                "vias": self.vias, "pista_mm": round(self.length_mm, 2)}


def _anchor_points(board: Board, net: str, kept: list[Seg], kept_vias: list[Via]) -> set:
    """Desde dónde crece la ruta: pads de la red y cobre que se queda."""
    pts = set()
    for p in board.pads_of(net):
        for layer in p.layers:
            pts.add((_pt((p.x, p.y)), layer))
        pts.add((_pt((p.x, p.y)), "*"))
    for s in kept:
        pts.add((_pt(s.a), s.layer))
        pts.add((_pt(s.b), s.layer))
    for v in kept_vias:
        pts.add((_pt((v.x, v.y)), "*"))
    return pts


def _touches(points: set, xy: tuple[float, float], layer: str) -> bool:
    if (xy, layer) in points or (xy, "*") in points:
        return True
    # Las capas de un pad de agujero pasante se escriben "*.Cu".
    return (xy, "*.Cu") in points or (xy, layer[:2] + "*") in points


def _order(new_segs: list[Seg], new_vias: list[Via], anchors: set) -> list[Seg | Via]:
    """Los tramos nuevos en el orden en que se ven crecer desde los anclajes."""
    by_point: dict[tuple[float, float], list[Seg | Via]] = defaultdict(list)
    for s in new_segs:
        by_point[_pt(s.a)].append(s)
        by_point[_pt(s.b)].append(s)
    for v in new_vias:
        by_point[_pt((v.x, v.y))].append(v)
    reached = set(anchors)
    done: set[int] = set()
    out: list[Seg | Via] = []
    pending = deque()

    def ends(item):
        if isinstance(item, Via):
            return [(_pt((item.x, item.y)), "*")]
        return [(_pt(item.a), item.layer), (_pt(item.b), item.layer)]

    def ready(item) -> bool:
        if isinstance(item, Via):
            xy = _pt((item.x, item.y))
            return any(p == xy for p, _l in reached)
        return any(_touches(reached, xy, layer) for xy, layer in ends(item))

    def take(item) -> None:
        done.add(id(item))
        out.append(item)
        for xy, layer in ends(item):
            reached.add((xy, layer))
            pending.extend(by_point[xy])

    # Primero lo que toca un anclaje, en el orden del archivo (estable).
    items: list[Seg | Via] = [*new_segs, *new_vias]
    for item in items:
        if id(item) not in done and ready(item):
            take(item)
            while pending:
                nxt = pending.popleft()
                if id(nxt) not in done and ready(nxt):
                    take(nxt)
    # Lo que no cuelga de nada (no debería pasar con una ruta completa) va al final.
    for item in items:
        if id(item) not in done:
            take(item)
            while pending:
                nxt = pending.popleft()
                if id(nxt) not in done and ready(nxt):
                    take(nxt)
    return out


def _operations(ordered: list[Seg | Via]) -> list[dict[str, Any]]:
    """Junta tramos seguidos en una pista de varios puntos; una vía es una operación."""
    ops: list[dict[str, Any]] = []
    for item in ordered:
        if isinstance(item, Via):
            ops.append({"op": "add_via", "args": {"net": item.net, "x_mm": round(item.x, DIGITS),
                                                  "y_mm": round(item.y, DIGITS),
                                                  "diameter_mm": round(item.size_mm, DIGITS),
                                                  "drill_mm": round(item.drill_mm, DIGITS)}})
            continue
        a, b = _pt(item.a), _pt(item.b)
        if item.mid:
            ops.append({"op": "add_arc", "args": {"net": item.net, "layer": item.layer,
                                                  "start": list(a), "mid": list(_pt(item.mid)),
                                                  "end": list(b),
                                                  "width_mm": round(item.width_mm, DIGITS)}})
            continue
        last = ops[-1] if ops else None
        if (last and last["op"] == "add_track" and last["args"]["layer"] == item.layer
                and last["args"]["width_mm"] == round(item.width_mm, DIGITS)):
            pts = last["args"]["points"]
            if tuple(pts[-1]) == a:
                pts.append(list(b))
                continue
            if tuple(pts[-1]) == b:
                pts.append(list(a))
                continue
        # El sentido: empieza por el extremo que ya estaba alcanzado.
        ops.append({"op": "add_track", "args": {"net": item.net, "layer": item.layer,
                                                "points": [list(a), list(b)],
                                                "width_mm": round(item.width_mm, DIGITS)}})
    return ops


def net_steps(before: Board, after: Board, nets: set[str] | None = None) -> list[NetSteps]:
    """Lo que cambia en cada red, ordenado de lo crítico a lo fácil."""
    old, new = copper_keys(before), copper_keys(after)
    removed = old - new
    added = new - old
    touched = {k[1] for k in removed} | {k[1] for k in added}
    if nets is not None:
        touched &= nets
    out: list[NetSteps] = []
    for net in touched:
        rem_keys = [k for k in removed.elements() if k[1] == net]
        add_keys = set(k for k in added if k[1] == net)
        new_segs, new_vias = [], []
        left = Counter({k: n for k, n in added.items() if k[1] == net})
        for s in after.segs:
            k = seg_key(s)
            if s.net == net and left[k] > 0:
                left[k] -= 1
                new_segs.append(s)
        for v in after.vias:
            k = via_key(v)
            if v.net == net and left[k] > 0:
                left[k] -= 1
                new_vias.append(v)
        keep_left = Counter({k: n for k, n in (old & new).items() if k[1] == net})
        kept = [s for s in before.segs if s.net == net and keep_left[seg_key(s)] > 0]
        kept_vias = [v for v in before.vias if v.net == net and keep_left[via_key(v)] > 0]
        ordered = _order(new_segs, new_vias, _anchor_points(before, net, kept, kept_vias))
        width = max((s.width_mm for s in new_segs), default=0.0)
        steps = NetSteps(net, net_priority(net, width),
                         remove=[key_to_geometry(k) for k in sorted(rem_keys, key=repr)],
                         add=_operations(ordered),
                         length_mm=sum(s.length_mm for s in new_segs), vias=len(new_vias))
        if steps.remove or steps.add or add_keys:
            out.append(steps)
    out.sort(key=lambda n: (n.priority, -n.length_mm, n.net))
    return out


def groups(steps: list[NetSteps], group_size: int = 4) -> list[dict[str, Any]]:
    """Grupos pequeños para la placa abierta: cada uno será un paso de deshacer.

    La ruta vieja de una red se quita en su propio grupo; la nueva va de
    `group_size` en `group_size` operaciones. Un grupo nunca mezcla redes."""
    size = max(1, int(group_size))
    out: list[dict[str, Any]] = []
    for ns in steps:
        if ns.remove:
            out.append({"red": ns.net, "titulo": f"quitar la ruta vieja de {ns.net}",
                        "ops": [{"op": "delete_copper", "args": {"items": ns.remove}}]})
        chunks = [ns.add[i:i + size] for i in range(0, len(ns.add), size)]
        for i, chunk in enumerate(chunks, 1):
            title = f"rutear {ns.net}" + (f" ({i}/{len(chunks)})" if len(chunks) > 1 else "")
            out.append({"red": ns.net, "titulo": title, "ops": chunk})
    return out


def route_plan(before_path: str, after_path: str, group_size: int = 4,
               nets: set[str] | None = None) -> dict[str, Any]:
    """Plan para colocar en la placa abierta la ruta de `after_path` (la copia de
    route_suggest) sobre la placa guardada `before_path`."""
    before = Board.from_pcb_file(str(before_path))
    after = Board.from_pcb_file(str(after_path))
    steps = net_steps(before, after, nets)
    return {"origen": str(before_path), "ruta": str(after_path),
            "redes": [s.to_dict() for s in steps], "grupos": groups(steps, group_size),
            # El cobre de partida de cada red tocada, para ver si la placa abierta sigue igual.
            "partida": {s.net: sorted(map(repr, (k for k in copper_keys(before).elements()
                                                  if k[1] == s.net))) for s in steps}}
