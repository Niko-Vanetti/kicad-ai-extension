"""El circuito simulado sobre el cobre real de la placa, y las puntas de los
instrumentos puestas en la PCB.

Cada net del esquemático que existe en la placa se cambia por su grafo de
cobre (board.build_graph): cada trozo de pista es R y L en serie con su
capacidad repartida a los extremos; cada vía es un barril con su
inductancia entre capa y capa; cada relleno es un plano por capa. Cada pin
de un componente se conecta al nodo de su pad. Así una misma net tiene
voltajes distintos en el pad del emisor, a mitad de pista, en la cara de
arriba y en la de abajo de una vía, y en el pad del receptor.

Puntos de la placa (para el osciloscopio, el multímetro y las vistas):

    U8.2              el pad 2 de U8, en su capa (la de arriba si es pasante)
    U8.2:B.Cu         el mismo pad, en la cara de abajo (pads pasantes)
    via@125.4,98.2    la vía en ese punto, en la capa de arriba
    via@125.4,98.2:In2.Cu   la misma vía a la altura de In2.Cu
    pista@130,98:B.Cu el punto de pista más cercano en esa capa
    plano@GND:In1.Cu  el relleno de GND en In1.Cu (si se simula la tierra)

En una sonda van entre corchetes: v([U8.2]), v([via@125.4,98.2:F.Cu],
[via@125.4,98.2:B.Cu]) mide entre capas, i([pista@130,98:B.Cu]) es la
corriente por ese trozo de pista. El resto de la sintaxis es la de
instruments.probe, así que frecuencia, periodo, ciclo útil y formas de
onda salen igual que en el esquemático.

Supuestos (van en `assumptions` para que el chat los diga):
- La capacidad de cada pista va a la tierra ideal (nodo 0).
- Sin `ground=True` la tierra es ideal; con ella, la tierra también es
  cobre real y el nodo 0 queda en el pad de tierra de la fuente.
- Si una pieza tiene varios pads en la misma net, su pin va al primero.
- Las nets con longitud puesta a mano (netprops) no se cambian por cobre.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from .board import Board, NetGraph, build_graph, copper_layers_of
from .circuit import Circuit, spice_node

POINT_RE = re.compile(r"\[([^\[\]]+)\]")
_XY = r"(-?[\d.]+)\s*,\s*(-?[\d.]+)"


def _pad_sort(pad: str) -> tuple:
    return (0, int(pad), "") if pad.isdigit() else (1, 0, pad)


@dataclass
class BoardDeck:
    """Lo que hace falta para simular un circuito sobre su placa."""

    board: Board
    split_mm: float = 5.0
    ground: bool = False                       # simular también el cobre de tierra
    ground_ref: str | None = None              # "U1.3": pad que hace de nodo 0
    nets: list[str] | None = None              # solo estas nets; None = todas
    pin_pads: dict[str, list[str]] = field(default_factory=dict)   # ref -> pad por nodo
    graphs: dict[str, NetGraph] = field(default_factory=dict)
    names: dict[tuple[str, object], str] = field(default_factory=dict)  # (net, nodo) -> spice
    where: dict[str, dict] = field(default_factory=dict)               # spice -> punto
    edge_refs: dict[tuple[str, int], str] = field(default_factory=dict)  # (net, arista) -> L
    assumptions: list[str] = field(default_factory=list)

    # ---- armado ----------------------------------------------------------
    def build(self, circuit: Circuit, skip: set[str] | None = None
              ) -> tuple[dict[str, dict[str, str]], list[str]]:
        """Devuelve (rename por componente, líneas de cobre) para Circuit.to_spice."""
        skip = {spice_node(n) for n in (skip or set())}
        board_by_node: dict[str, str] = {}
        for net in self.board.nets():
            if net:
                board_by_node.setdefault(spice_node(net), net)
        wanted = None if self.nets is None else {spice_node(n) for n in self.nets}
        nodes = set(circuit.nets()) | {"0"}
        rename: dict[str, dict[str, str]] = {}
        extra: list[str] = ["* ---- cobre de la placa ----"]
        self.graphs.clear(), self.names.clear(), self.where.clear(), self.edge_refs.clear()
        self.assumptions = [
            "La capacidad de cada pista va a la tierra ideal.",
            f"Las pistas se parten en trozos de {self.split_mm:g} mm.",
        ]
        if not self.ground:
            self.assumptions.append("La tierra es ideal; pide ground=True para ver el "
                                    "rebote de tierra por el cobre.")
        else:
            self.assumptions.append(
                "Con la tierra de cobre no se cuenta el acople mutuo entre la pista y "
                "su retorno: el rebote sale mayor que el real. Sirve para comparar "
                "puntos de tierra entre sí, no como valor absoluto.")
        for node in sorted(nodes):
            net = board_by_node.get(node)
            if net is None or node in skip:
                continue
            if node == "0" and not self.ground:
                continue
            if wanted is not None and node not in wanted:
                continue
            g = build_graph(self.board, net, split_mm=self.split_mm)
            if not g.edges and len(g.pad_nodes) < 2:
                continue
            self.graphs[net] = g
            base = "gpcb" if node == "0" else node
            for k, gn in enumerate(g.adj):
                name = f"{base}_n{k}"
                self.names[(net, gn)] = name
                self.where[name] = {"net": net, "layer": g.layer.get(gn),
                                    "xy": g.xy.get(gn), "kind": gn[0]}
            caps: dict[str, float] = {}
            for e in g.edges:
                a, b = self.names[(net, e["a"])], self.names[(net, e["b"])]
                tag = f"{_safe(base)}_{e['i']}"
                r = max(e["r_ohm"], 1e-5)
                if e["l_nh"] > 0:
                    mid = f"{a}_{e['i']}m"
                    extra.append(f"RP{tag} {a} {mid} {r:.6g}")
                    extra.append(f"LP{tag} {mid} {b} {e['l_nh']:.6g}n")
                    self.edge_refs[(net, e["i"])] = f"lp{tag}".lower()
                else:
                    extra.append(f"RP{tag} {a} {b} {r:.6g}")
                    self.edge_refs[(net, e["i"])] = f"rp{tag}".lower()
                if e["c_pf"] > 0:
                    caps[a] = caps.get(a, 0.0) + e["c_pf"] / 2
                    caps[b] = caps.get(b, 0.0) + e["c_pf"] / 2
            for k, (n, c) in enumerate(sorted(caps.items())):
                extra.append(f"CP{_safe(base)}_{k} {n} 0 {c:.6g}p")
            # cada isla de cobre necesita un camino de continua a tierra o
            # ngspice no puede resolverla; 1 GΩ no cambia nada medible
            islands = _islands(g)
            for k, island in enumerate(islands):
                extra.append(f"RPF{_safe(base)}_{k} {self.names[(net, island[0])]} 0 1e9")
            if len(islands) > 1:
                self.assumptions.append(
                    f"{net} tiene {len(islands)} islas de cobre que no se tocan; "
                    "puede faltar una pista, una vía o el relleno sin recalcular.")
            self._map_pins(circuit, net, node, g, rename, extra)
        return rename, extra

    def _map_pins(self, circuit: Circuit, net: str, node: str, g: NetGraph,
                  rename: dict, extra: list[str]) -> None:
        alias = None
        ref_node = None
        if node == "0":
            ref_node = self._ground_node(circuit, net, g)
            extra.append(f"VPGND {ref_node} 0 0")
        for part in circuit.parts:
            for i, n in enumerate(part.nodes):
                if n != node:
                    continue
                pad = self._pad_for(part, i, net)
                if pad is None:
                    continue
                gn = g.pad_nodes.get((part.component, pad))
                if gn is None:
                    continue
                new = self.names[(net, gn)]
                rename.setdefault(part.component, {})[node] = new
                rename.setdefault(part.ref, {})[node] = new
                alias = alias or new
        if node != "0" and alias:
            # v(net) sigue existiendo: es el pad del primer pin del net
            extra.append(f"RPA{_safe(node)} {node} {alias} 1e-6")
            self.where[node] = dict(self.where[alias], alias_of=alias)

    def _ground_node(self, circuit: Circuit, net: str, g: NetGraph) -> str:
        if self.ground_ref:
            ref, _, pad = self.ground_ref.partition(".")
            gn = g.pad_nodes.get((ref, pad))
            if gn is None:
                raise ValueError(f"{self.ground_ref} no está en {net}")
            return self.names[(net, gn)]
        # el pad de tierra de la primera fuente de tensión que esté en la placa
        for part in circuit.parts:
            if part.kind == "v" and "0" in part.nodes:
                pad = self._pad_for(part, part.nodes.index("0"), net)
                gn = g.pad_nodes.get((part.component, pad)) if pad else None
                if gn is not None:
                    self.assumptions.append(f"El nodo 0 está en {part.component}.{pad}.")
                    return self.names[(net, gn)]
        gn = next(iter(g.pad_nodes.values()))
        return self.names[(net, gn)]

    def _pad_for(self, part, index: int, net: str) -> str | None:
        explicit = self.pin_pads.get(part.ref) or self.pin_pads.get(part.component)
        if explicit and index < len(explicit):
            return explicit[index]
        pads = sorted({p.pad for p in self.board.pads
                       if p.ref == part.component and p.net == net}, key=_pad_sort)
        if len(pads) > 1:
            note = f"{part.component} tiene {len(pads)} pads en {net}; su pin va al {pads[0]}."
            if note not in self.assumptions:
                self.assumptions.append(note)
        return pads[0] if pads else None

    # ---- puntos de medida -------------------------------------------------
    def resolve(self, point: str) -> str:
        """Nombre del nodo de SPICE de un punto de la placa."""
        text = point.strip()
        body, _, layer = text.partition(":") if not text.lower().startswith("plano@") \
            else (text, "", "")
        layer = layer.strip() or None
        low = body.lower()
        m = re.fullmatch(r"via@" + _XY, low)
        if m:
            x, y = float(m.group(1)), float(m.group(2))
            for net, g in self.graphs.items():
                for key, stack in g.via_layers.items():
                    if abs(key[0] - x) <= 0.05 and abs(key[1] - y) <= 0.05:
                        lay = layer or min(stack, key=lambda l: self.board.layers[l].z_mm)
                        if lay not in stack:
                            raise ValueError(f"La vía de {x},{y} no llega a {lay}")
                        return self.names[(net, stack[lay])]
            raise ValueError(f"No hay ninguna vía simulada en {x},{y}")
        m = re.fullmatch(r"(?:pista|track)@" + _XY, low)
        if m:
            x, y = float(m.group(1)), float(m.group(2))
            best = None
            for net, g in self.graphs.items():
                hit = g.nearest(x, y, layer, kinds=("t",))
                if hit and (best is None or hit[1] < best[1]):
                    best = (self.names[(net, hit[0])], hit[1])
            if best is None or best[1] > 2.0:
                raise ValueError(f"No hay pista simulada a menos de 2 mm de {x},{y}"
                                 + (f" en {layer}" if layer else ""))
            return best[0]
        m = re.fullmatch(r"plano@(.+)", text, re.I)
        if m:
            net, _, lay = m.group(1).partition(":")
            g = self.graphs.get(net)
            node = ("plane", net, lay)
            if g is None or node not in g.adj:
                raise ValueError(f"No hay plano simulado de {net} en {lay or '?'}")
            return self.names[(net, node)]
        m = re.fullmatch(r"([A-Za-z_#][\w#]*)\.([\w\-]+)", body)
        if m:
            ref, pad = m.group(1), m.group(2)
            for net, g in self.graphs.items():
                stack = g.pad_layers.get((ref, pad))
                if not stack:
                    continue
                if layer:
                    if layer not in stack:
                        raise ValueError(f"{ref}.{pad} no tiene cobre en {layer}")
                    return self.names[(net, stack[layer])]
                return self.names[(net, g.pad_nodes[(ref, pad)])]
            pads = [p for p in self.board.pads if p.ref == ref and p.pad == pad]
            if pads and spice_node(pads[0].net) == "0":
                return "0"
            if pads:
                return spice_node(pads[0].net)   # net que no se simula como cobre
            raise ValueError(f"No encontré el pad {ref}.{pad} en la placa")
        raise ValueError(f"No entiendo el punto «{point}». Ejemplos: U8.2, U8.2:B.Cu, "
                         "via@10,20:In1.Cu, pista@12,20:F.Cu, plano@GND:In1.Cu")

    def spec(self, spec: str) -> str:
        """Cambia cada [punto] de una sonda por su nodo. i([pista@...]) pasa a
        ser la corriente de ese trozo de pista."""
        text = spec.strip()
        m = re.fullmatch(r"i\(\s*\[([^\[\]]+)\]\s*\)", text, re.I)
        if m:
            return f"i({self.edge_at(m.group(1))})"
        return POINT_RE.sub(lambda mm: self.resolve(mm.group(1)), text)

    def edge_at(self, point: str) -> str:
        node = self.resolve(point)
        info = self.where.get(node)
        if not info:
            raise ValueError(f"{point} no es cobre simulado")
        net = info["net"]
        g = self.graphs[net]
        gn = next(k for (n, k), v in self.names.items() if v == node and n == net)
        for _, e in g.adj[gn]:
            if e["kind"] in ("track", "via") and (net, e["i"]) in self.edge_refs:
                ref = self.edge_refs[(net, e["i"])]
                if ref.startswith("lp"):
                    return ref
        raise ValueError(f"En {point} no hay un trozo de pista o vía con corriente medible")

    def describe(self, node: str) -> dict:
        info = dict(self.where.get(node) or {})
        info["node"] = node
        return info

    def points(self, net: str | None = None) -> list[dict]:
        """Puntos donde se puede poner una punta (para la ventana)."""
        out = []
        for (n, gn), name in self.names.items():
            if net and n != net:
                continue
            xy = self.where[name]["xy"]
            label = None
            if gn[0] == "pad":
                label = f"{gn[1]}.{gn[2]}:{gn[5]}"
            elif gn[0] == "via":
                label = f"via@{xy[0]:g},{xy[1]:g}:{gn[3]}"
            elif gn[0] == "plane":
                label = f"plano@{gn[1]}:{gn[2]}"
            else:
                label = f"pista@{xy[0]:g},{xy[1]:g}:{gn[1]}"
            out.append({"point": label, "node": name, "net": n,
                        "layer": self.where[name]["layer"], "xy": xy})
        return out


def _islands(g: NetGraph) -> list[list]:
    seen: set = set()
    out = []
    for start in g.adj:
        if start in seen:
            continue
        stack, comp = [start], []
        seen.add(start)
        while stack:
            u = stack.pop()
            comp.append(u)
            for w, _ in g.adj[u]:
                if w not in seen:
                    seen.add(w)
                    stack.append(w)
        out.append(comp)
    return out


def _safe(text: str) -> str:
    return re.sub(r"[^A-Za-z0-9_]", "_", text)


def between_layers(deck: BoardDeck, x: float, y: float) -> list[str]:
    """Sondas listas para medir una vía o un pad pasante de cara a cara."""
    for g in deck.graphs.values():
        for key, stack in g.via_layers.items():
            if abs(key[0] - x) <= 0.05 and abs(key[1] - y) <= 0.05:
                order = copper_layers_of(deck.board, stack)
                return [f"v([via@{x:g},{y:g}:{order[0]}],[via@{x:g},{y:g}:{lay}])"
                        for lay in order[1:]]
    raise ValueError(f"No hay ninguna vía simulada en {x},{y}")
