"""Lector mínimo de archivos VCD (Value Change Dump, IEEE 1364).

Wokwi exporta el analizador lógico en VCD con `wokwi-cli --vcd-file`. Solo
se leen señales de 1 bit, que es lo que necesita el puente de pines.
"""

from __future__ import annotations

from dataclasses import dataclass, field

_UNITS_NS = {"s": 1e9, "ms": 1e6, "us": 1e3, "ns": 1.0, "ps": 1e-3, "fs": 1e-6}


@dataclass
class VcdSignal:
    code: str
    name: str
    scope: str
    width: int
    changes: list[tuple[int, int | None]] = field(default_factory=list)  # (t_ns, valor)


@dataclass
class VcdFile:
    timescale_ns: float
    signals: list[VcdSignal]
    end_ns: int

    def by_name(self, name: str) -> VcdSignal | None:
        for sig in self.signals:
            if sig.name == name or f"{sig.scope}.{sig.name}" == name:
                return sig
        return None


def _parse_timescale(text: str) -> float:
    text = text.replace(" ", "")
    num = "".join(ch for ch in text if ch.isdigit()) or "1"
    unit = text[len(num):] if text.startswith(num) else text.lstrip("0123456789")
    if unit not in _UNITS_NS:
        raise ValueError(f"Unidad de tiempo VCD desconocida: {text}")
    return int(num) * _UNITS_NS[unit]


def _bit(ch: str) -> int | None:
    return 1 if ch == "1" else 0 if ch == "0" else None


def parse_vcd(text: str) -> VcdFile:
    tokens = text.split()
    i = 0
    timescale = 1.0
    scopes: list[str] = []
    signals: dict[str, list[VcdSignal]] = {}
    ordered: list[VcdSignal] = []
    now = 0

    def read_until_end(start: int) -> tuple[list[str], int]:
        out = []
        j = start
        while j < len(tokens) and tokens[j] != "$end":
            out.append(tokens[j])
            j += 1
        return out, j + 1

    while i < len(tokens):
        tok = tokens[i]
        if tok == "$timescale":
            body, i = read_until_end(i + 1)
            timescale = _parse_timescale("".join(body))
        elif tok == "$scope":
            body, i = read_until_end(i + 1)
            scopes.append(body[1] if len(body) > 1 else "")
        elif tok == "$upscope":
            _, i = read_until_end(i + 1)
            if scopes:
                scopes.pop()
        elif tok == "$var":
            body, i = read_until_end(i + 1)
            width, code, name = int(body[1]), body[2], body[3]
            sig = VcdSignal(code, name, ".".join(scopes), width)
            signals.setdefault(code, []).append(sig)
            ordered.append(sig)
        elif tok in ("$dumpvars", "$dumpon", "$dumpoff", "$dumpall", "$end"):
            i += 1  # los valores dentro se leen como cambios normales
        elif tok.startswith("$"):
            _, i = read_until_end(i + 1)
        elif tok.startswith("#"):
            now = int(round(int(tok[1:]) * timescale))
            i += 1
        elif tok[0] in "01xXzZ" and len(tok) > 1:
            for sig in signals.get(tok[1:], []):
                sig.changes.append((now, _bit(tok[0].lower())))
            i += 1
        elif tok[0] in "bBrR":
            # vector o real: se guarda solo si es de 1 bit
            code = tokens[i + 1] if i + 1 < len(tokens) else ""
            for sig in signals.get(code, []):
                if sig.width == 1:
                    sig.changes.append((now, _bit(tok[1:].lstrip("0") or "0")))
            i += 2
        else:
            i += 1
    return VcdFile(timescale, ordered, now)
