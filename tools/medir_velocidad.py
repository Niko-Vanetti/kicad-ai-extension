#!/usr/bin/env python3
"""Mide cuánto tarda el motor Python de KiCad AI en lo que la persona nota.

Uso:
    python tools/medir_velocidad.py --proyecto DIR [--simbolos DIR] [--huellas DIR]
                                    [--repeticiones 3] [--json salida.json]

Mide, cada cosa por separado y varias veces (primera vez con cachés vacías y
siguientes con la caché ya hecha):

- arranque de Python sin nada (la base);
- importaciones de `kicad_ai.panel_bridge` y de los módulos que se cargan en
  la primera petición (`python -X importtime`), con los diez que más tardan;
- primera respuesta del motor a `hello`, `problems`, `components` (dos
  búsquedas) y `component` (la ficha);
- qué se lanza solo al abrir: hilos y procesos hijos que quedan vivos tras
  `hello`.

No mide la ventana de KiCad: eso se mide en el PC con el KiCad oficial al
lado. No cambia nada del proyecto. Las cachés de la primera vez van a una
carpeta temporal (KICAD_AI_HOME), así que no toca las de la persona.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import statistics
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[1]
MODULOS_PRIMERA_PETICION = [
    "kicad_ai.panel_bridge",
    "kicad_ai.problems",
    "kicad_ai.components.panel",
    "kicad_ai.agent",
    "kicad_ai.fab.panel",
    "kicad_ai.modules.panel",
]
_IMPORT_RE = re.compile(r"import time:\s+(\d+)\s+\|\s+(\d+)\s+\|(\s*)(\S+)")


def entorno(home: Path, simbolos: str | None, huellas: str | None) -> dict[str, str]:
    env = dict(os.environ)
    env["KICAD_AI_HOME"] = str(home)
    env["PYTHONPATH"] = str(RAIZ) + os.pathsep + env.get("PYTHONPATH", "")
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    if simbolos:
        env["KICAD10_SYMBOL_DIR"] = simbolos
    if huellas:
        env["KICAD10_FOOTPRINT_DIR"] = huellas
    env.setdefault("KICAD_CONFIG_HOME", str(home / "kicad-config"))
    env.pop("KICAD_API_SOCKET", None)
    return env


def arranque_python(env: dict[str, str]) -> float:
    t0 = time.perf_counter()
    subprocess.run([sys.executable, "-c", "pass"], env=env, check=True)
    return time.perf_counter() - t0


def importaciones(modulo: str, env: dict[str, str]) -> tuple[float, list[tuple[str, float]]]:
    """(total en s, [(módulo, acumulado en s)] de los que más tardan)."""
    out = subprocess.run([sys.executable, "-X", "importtime", "-c", f"import {modulo}"],
                         env=env, capture_output=True, text=True, check=True)
    filas = []
    total = 0.0
    for line in out.stderr.splitlines():
        m = _IMPORT_RE.match(line)
        if not m:
            continue
        cumulative, name = int(m.group(2)) / 1e6, m.group(4)
        if name == modulo:
            total = cumulative
        filas.append((name, cumulative))
    raiz = [f for f in filas if f[0] != modulo and "." not in f[0] or f[0].startswith("kicad_ai")]
    raiz.sort(key=lambda f: -f[1])
    return total, raiz[:10]


class Motor:
    """El motor como lo arranca el panel: `python -m kicad_ai.panel_bridge`."""

    def __init__(self, env: dict[str, str]):
        self.t0 = time.perf_counter()
        self.proc = subprocess.Popen([sys.executable, "-m", "kicad_ai.panel_bridge"], env=env,
                                     cwd=RAIZ, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                     stderr=subprocess.DEVNULL, text=True, encoding="utf-8")
        self.respuestas: dict[int, list[dict]] = {}
        self.cond = threading.Condition()
        threading.Thread(target=self._leer, daemon=True).start()
        self.siguiente = 0

    def _leer(self):
        for line in self.proc.stdout:
            try:
                ev = json.loads(line)
            except ValueError:
                continue
            with self.cond:
                self.respuestas.setdefault(ev.get("id"), []).append(ev)
                self.cond.notify_all()

    def pedir(self, cmd: dict, termina=lambda ev: True, limite_s: float = 120) -> tuple[float, dict]:
        self.siguiente += 1
        rid = self.siguiente
        t0 = time.perf_counter()
        self.proc.stdin.write(json.dumps({"id": rid, **cmd}) + "\n")
        self.proc.stdin.flush()
        with self.cond:
            while True:
                for ev in self.respuestas.get(rid, []):
                    if termina(ev):
                        return time.perf_counter() - t0, ev
                if not self.cond.wait(timeout=limite_s):
                    return float("nan"), {"type": "timeout"}

    def hijos(self) -> int:
        """Procesos hijos vivos del motor (solo Linux, sin dependencias)."""
        if not Path("/proc").is_dir():
            return -1
        n = 0
        for p in Path("/proc").iterdir():
            if p.name.isdigit():
                try:
                    stat = (p / "stat").read_text().split(")")[-1].split()
                    if int(stat[1]) == self.proc.pid:
                        n += 1
                except (OSError, IndexError, ValueError):
                    pass
        return n

    def hilos(self) -> int:
        task = Path(f"/proc/{self.proc.pid}/task")
        return len(list(task.iterdir())) if task.is_dir() else -1

    def memoria_mb(self) -> float:
        status = Path(f"/proc/{self.proc.pid}/status")
        if status.is_file():
            for line in status.read_text().splitlines():
                if line.startswith("VmRSS:"):
                    return int(line.split()[1]) / 1024
        return float("nan")

    def cerrar(self):
        try:
            self.proc.stdin.write('{"cmd": "quit"}\n')
            self.proc.stdin.flush()
            self.proc.wait(timeout=10)
        except Exception:
            self.proc.kill()


def ronda(env: dict[str, str], proyecto: Path) -> dict:
    placas = sorted(proyecto.glob("*.kicad_pcb"))
    motor = Motor(env)
    r: dict = {}
    try:
        dt, _ = motor.pedir({"cmd": "hello"})
        r["hello (desde que arranca el proceso)"] = time.perf_counter() - motor.t0
        r["hello (respuesta)"] = dt
        r["hilos tras hello"] = motor.hilos()
        r["procesos hijos tras hello"] = motor.hijos()
        r["memoria tras hello (MB)"] = motor.memoria_mb()
        if placas:
            dt, ev = motor.pedir({"cmd": "problems", "board_path": str(placas[0])},
                                 termina=lambda ev: ev.get("type") in ("problems", "error"))
            r["problems (1.ª)"] = dt
            dt, _ = motor.pedir({"cmd": "problems", "board_path": str(placas[0])},
                                termina=lambda ev: ev.get("type") in ("problems", "error"))
            r["problems (2.ª)"] = dt
        for i, q in enumerate(["resistencia", "diodo tvs", "regulador 3.3"]):
            dt, ev = motor.pedir({"cmd": "components", "query": q, "project_dir": str(proyecto)},
                                 termina=lambda ev: ev.get("type") in ("components", "error"))
            r[f"components «{q}»" + (" (1.ª búsqueda)" if i == 0 else "")] = dt
            if i == 0:
                hits = ev.get("hits") or []
                r["components: piezas encontradas"] = len(hits)
                lib_id = (hits[0].get("lib_id") if hits else None) or "Device:R"
        dt, _ = motor.pedir({"cmd": "component", "lib_id": lib_id, "project_dir": str(proyecto)},
                            termina=lambda ev: ev.get("type") in ("component", "error"))
        r["component (ficha)"] = dt
        r["memoria al final (MB)"] = motor.memoria_mb()
    finally:
        motor.cerrar()
    return r


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--proyecto", required=True, type=Path)
    ap.add_argument("--simbolos")
    ap.add_argument("--huellas")
    ap.add_argument("--repeticiones", type=int, default=3)
    ap.add_argument("--json", type=Path)
    args = ap.parse_args()

    resultado: dict = {"python": sys.version.split()[0], "plataforma": sys.platform,
                       "proyecto": args.proyecto.name, "rondas": []}
    with tempfile.TemporaryDirectory(prefix="kicad-ai-medir-") as tmp:
        home = Path(tmp) / "home"
        env = entorno(home, args.simbolos, args.huellas)
        resultado["arranque de Python (s)"] = [arranque_python(env) for _ in range(args.repeticiones)]
        resultado["importaciones"] = {}
        for mod in MODULOS_PRIMERA_PETICION:
            totales, top = [], []
            for _ in range(args.repeticiones):
                total, top = importaciones(mod, env)
                totales.append(total)
            resultado["importaciones"][mod] = {"total_s": totales, "mas_lentos": top}
        for i in range(args.repeticiones):
            # La primera ronda empieza con la caché vacía; las siguientes la reutilizan.
            resultado["rondas"].append({"caché": "vacía" if i == 0 else "hecha", **ronda(env, args.proyecto)})

    imprimir(resultado)
    if args.json:
        args.json.write_text(json.dumps(resultado, ensure_ascii=False, indent=1), encoding="utf-8")
    return 0


def _fmt(v) -> str:
    if isinstance(v, float):
        return f"{v:.3f}" if v < 100 else f"{v:.0f}"
    return str(v)


def imprimir(r: dict) -> None:
    print(f"Python {r['python']} en {r['plataforma']}, proyecto {r['proyecto']}\n")
    print("| Medida | " + " | ".join(f"ronda {i + 1} ({x['caché']})" for i, x in enumerate(r["rondas"])) + " |")
    print("|---|" + "---|" * len(r["rondas"]))
    print("| arranque de Python sin nada (s) | " + " | ".join(_fmt(x) for x in r["arranque de Python (s)"]) + " |")
    for mod, d in r["importaciones"].items():
        print(f"| importar `{mod}` (s) | " + " | ".join(_fmt(x) for x in d["total_s"]) + " |")
    claves = [k for k in r["rondas"][0] if k != "caché"]
    for k in claves:
        print(f"| {k} | " + " | ".join(_fmt(x.get(k, "")) for x in r["rondas"]) + " |")
    print("\nImportaciones que más tardan (acumulado, última repetición):")
    for mod, d in r["importaciones"].items():
        top = ", ".join(f"{n} {t:.3f} s" for n, t in d["mas_lentos"][:6])
        print(f"- `{mod}`: {top}")


if __name__ == "__main__":
    sys.exit(main())
