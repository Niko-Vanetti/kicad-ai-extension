# KiCad AI - asistente de diseño electrónico para KiCad
# Copyright (C) 2026 Niko Vanetti y colaboradores
# SPDX-License-Identifier: GPL-3.0-or-later
"""La corriente que entra en cada pieza por cada una de sus redes.

ngspice da la corriente de una resistencia o de un diodo, pero no la de un integrado, que es un
subcircuito, ni la de una pieza que aquí son varias líneas (un relé, un chip con su programa). Se
hace lo mismo que con un amperímetro de verdad: una fuente de 0 V en serie con cada red de la pieza.

La de tierra es la que falta para que todo sume cero: muchos modelos vuelven a la tierra general por
dentro («gnd» y «0» lo son en cualquier subcircuito) y un amperímetro en esa pata mediría de menos.

Los nombres son `i(u1|/out)`: la pieza como en el esquema, y la red. Positiva si entra en la pieza.
"""

from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import replace
from typing import TYPE_CHECKING, Iterable

from .circuit import GROUND_NAMES

if TYPE_CHECKING:
    from .circuit import Circuit, Part

_SOURCE, _NODE = "v_kaisense", "kaisense_"
_METERED = "xqmjz"                      # las que ngspice no mide, o mide pata a pata y sin las demás
_TAPPED = _METERED + "rcldvibsefghto"   # líneas cuyos nodos son de verdad nodos eléctricos
_OURS = re.compile(r"_fus$|^banco$")    # lo que pone el simulador, no el esquema
_PREFIXED = re.compile(r"^[XQMJZDS](?=[A-Z]+\d)", re.I)


def is_meter(key: str) -> bool:
    """Un vector de los amperímetros, que no se enseña con su nombre."""
    return key.startswith((f"i({_SOURCE}", f"v({_NODE}"))


def part_name(ref: str, known: Iterable[str] = ()) -> str:
    """La referencia del esquema: KiCad exporta U1 como «XU1» y un MOSFET Q1 como «MQ1»."""
    known = {k.upper() for k in known}
    if ref.upper() in known:
        return ref
    if ref[1:].upper() in known:
        return ref[1:]
    return _PREFIXED.sub("", ref)


class Meters:
    """Los amperímetros de un circuito. `tap` los intercala al escribirlo."""

    def __init__(self, circuit: "Circuit", known: Iterable[str] = ()) -> None:
        known = list(known)
        self._name = {id(p): part_name(p.component, known) for p in circuit.parts}
        groups: dict[str, list[Part]] = defaultdict(list)
        touching: dict[str, set[str]] = defaultdict(set)
        for part in circuit.parts:
            name = self._name[id(part)].lower()
            groups[name].append(part)
            for node in part.nodes:
                touching[node.lower()].add(name)
        self._shared = {node for node, names in touching.items() if len(names) > 1}
        self._tapped = {name for name, parts in groups.items()
                        if not _OURS.search(name)
                        and any(p.kind in _METERED or p.owner for p in parts)}
        self._pairs = {name for name in self._tapped
                       if len({n.lower() for p in groups[name] for n in p.nodes} & self._shared) == 2}
        self.terms: dict[str, list[str]] = {}       # i(u1|/out) -> los vectores que se suman
        self._single = {f"i({name})" for name, parts in groups.items()
                        if name not in self._tapped and not _OURS.search(name)}
        self.lines: list[str] = []
        self._nodes: dict[tuple[str, str], str] = {}
        self._rest: dict[str, list[str]] = defaultdict(list)    # todas las de cada pieza, para la tierra
        self._minus: set[str] = set()
        # Una pieza de dos patas que KiCad exportó con otro nombre (LED1 como «DLED1»).
        for name, parts in groups.items():
            if name not in self._tapped and len(parts) == 1 and parts[0].ref.lower() != name:
                self.terms[f"i({name})"] = [f"i({parts[0].ref.lower()})"]

    @property
    def currents(self) -> set[str]:
        """Las corrientes con sentido para la persona: ni las de dentro ni las del simulador."""
        return self._single | {k for k in self.terms if k[2:].partition("|")[0] not in self._pairs}

    def tap(self, part: "Part", nodes: list[str]) -> "Part":
        """La pieza con sus nodos detrás de los amperímetros. `nodes` son los que ya tocaban."""
        name = self._name[id(part)].lower()
        if name not in self._tapped or part.kind not in _TAPPED:
            return replace(part, nodes=nodes)
        behind = []
        for net, node in zip(part.nodes, nodes):
            if net.lower() in GROUND_NAMES:
                self.terms[f"i({name}|0)"] = self._rest[name]
                self._minus.add(f"i({name}|0)")
                behind.append(node)
                continue
            if net.lower() not in self._shared:
                behind.append(node)
                continue
            inner = self._nodes.get((name, node.lower()))
            if inner is None:
                number = len(self._nodes) + 1
                inner = self._nodes[(name, node.lower())] = f"{_NODE}{number}"
                self.lines.append(f"{_SOURCE}{number} {node} {inner} dc 0")
                term = self.terms.setdefault(f"i({name}|{net.lower()})", [])
                term.append(f"i({_SOURCE}{number})")
                if name in self._pairs:             # lo que entra por un lado sale por el otro
                    self.terms.setdefault(f"i({name})", term)
                self._rest[name].append(f"i({_SOURCE}{number})")
            behind.append(inner)
        return replace(part, nodes=behind)

    def read(self, values: dict[str, float], key: str) -> float:
        """Un vector de un punto calculado, sea de ngspice o de un amperímetro."""
        terms = self.terms.get(key)
        if terms is None:
            return values.get(key, 0.0)
        total = sum(values.get(t, 0.0) for t in terms)
        return -total if key in self._minus else total

    def named(self, vectors: dict[str, list[float]]) -> dict[str, list[float]]:
        """Los vectores de una simulación con las corrientes por su nombre."""
        out = {k: v for k, v in vectors.items() if not is_meter(k)}
        for key, terms in self.terms.items():
            found = [vectors[t] for t in terms if t in vectors]
            if key in self._minus and found:
                out[key] = [-sum(p) for p in zip(*found)]
            elif found:
                out[key] = found[0] if len(found) == 1 else [sum(p) for p in zip(*found)]
        return out
