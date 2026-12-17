"""Archivos VCD (Value Change Dump, IEEE 1364) para los pines del ESP32.

`write_vcd` guarda un PinTrace para abrirlo en GTKWave o PulseView (libres).
`parse_vcd` lee capturas de 1 bit de otras herramientas, por ejemplo un
analizador lógico real, para compararlas con la simulación.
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


def write_vcd(trace, path=None, timescale_ns: int = 1) -> str:
    """Escribe un PinTrace como VCD. Cada GPIO es una señal con el nombre de su red."""
    gpios = sorted({e.gpio for e in trace.edges} | {p.gpio for p in trace.probes})
    codes = {}
    for i, gpio in enumerate(gpios):
        code, n = "", i
        while True:
            code = chr(33 + n % 94) + code
            n = n // 94 - 1
            if n < 0:
                break
        codes[gpio] = code
    out = ["$date kicad-ai $end", "$version kicad-ai firmware $end",
           f"$timescale {timescale_ns}ns $end", "$scope module esp32 $end"]
    for gpio in gpios:
        net = trace.net_of(gpio)
        name = f"GPIO{gpio}" + (f"_{net.strip('/').replace(' ', '_').replace('/', '_')}" if net else "")
        out.append(f"$var wire 1 {codes[gpio]} {name} $end")
    out += ["$upscope $end", "$enddefinitions $end", "#0", "$dumpvars"]
    out += [f"x{codes[g]}" for g in gpios]
    out.append("$end")
    last_t = 0
    for edge in sorted(trace.edges, key=lambda e: e.t_ns):
        t = edge.t_ns // timescale_ns
        if t != last_t:
            out.append(f"#{t}")
            last_t = t
        value = "z" if edge.level is None else str(edge.level)
        out.append(f"{value}{codes[edge.gpio]}")
    end = trace.end_ns // timescale_ns
    if end > last_t:
        out.append(f"#{end}")
    text = "\n".join(out) + "\n"
    if path is not None:
        from pathlib import Path
        Path(path).write_text(text, encoding="utf-8")
    return text
