#!/usr/bin/env python3
"""Maneja KiCad AI en una pantalla virtual como lo haría una persona, y lo graba.

Abre los ejemplos, simula, pulsa los mandos, arrastra una sonda, borra una pieza con la
simulación en marcha y pone un ESP32 a 12 V. Deja capturas y videos para mirarlos. Falla
si el editor se cierra solo o si la pantalla no cambia donde tiene que cambiar.

Uso: kicad/prueba_manejo.py <carpeta_instalada> <carpeta_capturas>
Necesita: Xvfb, xdotool, ImageMagick, ffmpeg y Pillow.

SPDX-License-Identifier: GPL-3.0-or-later
"""
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from PIL import Image, ImageChops

PREFIX = Path(sys.argv[1]).resolve()
OUT = Path(sys.argv[2]).resolve()
EXAMPLES = Path(__file__).resolve().parent.parent / "ejemplos"
W, H = 1920, 1080
PAPER = {"A4": (297, 210), "A5": (210, 148)}

home = Path(tempfile.mkdtemp())
env = dict(os.environ, HOME=str(home), KICAD_CONFIG_HOME=str(home), DISPLAY=":92",
           GTK_THEME="Adwaita:dark", NO_AT_BRIDGE="1", KICAD_AI_NO_UPDATES="1",
           LD_LIBRARY_PATH=f"{PREFIX}/lib:{PREFIX}/lib/x86_64-linux-gnu:"
                           + os.environ.get("LD_LIBRARY_PATH", ""))
problems = []


def xdo(*args):
    return subprocess.run(["xdotool", *map(str, args)], env=env, capture_output=True,
                          text=True).stdout.strip()


def grab(name=None):
    path = OUT / f"{name}.png" if name else home / "tmp.png"
    subprocess.run(["import", "-window", "root", str(path)], env=env, check=True)
    return Image.open(path).convert("RGB")


def check(ok, text):
    print(("bien   " if ok else "FALLA  ") + text, flush=True)
    if not ok:
        problems.append(text)


def changed(a, b, box):
    """Cuántos píxeles cambian de verdad dentro de una caja."""
    diff = ImageChops.difference(a.crop(box), b.crop(box)).convert("L")
    return sum(diff.histogram()[40:])


class Editor:
    def __init__(self, sheet):
        self.sheet = Path(sheet)
        self.log = open(OUT / f"{self.sheet.stem}.log", "w")
        self.proc = subprocess.Popen([str(PREFIX / "bin/eeschema"), str(sheet)], env=env,
                                     stdout=self.log, stderr=subprocess.STDOUT)
        for _ in range(60):
            time.sleep(1)
            self.alive()
            if xdo("search", "--onlyvisible", "--name", "Editor"):
                break
        time.sleep(4)
        for _ in range(12):             # asistente de la primera vez
            w = xdo("search", "--onlyvisible", "--name", "KiCad Setup").split("\n")[0]
            if not w:
                break
            geo = dict(l.split("=") for l in xdo("getwindowgeometry", "--shell", w).split("\n"))
            xdo("mousemove", int(geo["X"]) + int(geo["WIDTH"]) - 150,
                int(geo["Y"]) + int(geo["HEIGHT"]) - 28, "click", 1)
            time.sleep(1.5)
        self.window = xdo("search", "--onlyvisible", "--name", "Editor").split("\n")[0]
        xdo("windowmove", self.window, 0, 0, "windowsize", self.window, W, H)
        xdo("windowfocus", self.window)
        time.sleep(5)
        # Los avisos de bibliotecas sin configurar se cierran con Escape.
        xdo("mousemove", 1100, 300, "key", "Escape")
        xdo("key", "Home")              # toda la hoja a la vista
        time.sleep(2)
        self.frame()

    def alive(self):
        if self.proc.poll() is not None:
            print((OUT / f"{self.sheet.stem}.log").read_text()[-3000:])
            sys.exit(f"eeschema se cerró solo con {self.sheet.name} ({self.proc.returncode})")

    def frame(self):
        """Dónde cae cada milímetro de la hoja: se busca su marco rojo."""
        img = grab()
        px = img.load()
        red = [(x, y) for y in range(60, H, 1) for x in range(500, W - 40, 1)
               if px[x, y][0] in range(110, 160) and px[x, y][1] < 25 and px[x, y][2] < 25]
        # Solo las líneas largas: hay textos y símbolos del mismo rojo.
        cols, rows = {}, {}
        for x, y in red:
            cols[x] = cols.get(x, 0) + 1
            rows[y] = rows.get(y, 0) + 1
        cols = [x for x, n in cols.items() if n > 200]
        rows = [y for y, n in rows.items() if n > 300]
        if not cols or not rows:
            grab("sin-marco")
            sys.exit("No encuentro el marco de la hoja en la pantalla")
        pw = PAPER[re.search(r'\(paper "(\w+)"', self.sheet.read_text(encoding="utf-8"))[1]]
        self.k = (max(cols) - min(cols)) / (pw[0] - 20)
        self.x0, self.y0 = min(cols) - 10 * self.k, min(rows) - 10 * self.k
        print(f"{self.sheet.name}: {self.k:.2f} px/mm desde {self.x0:.0f},{self.y0:.0f}")

    def at(self, x, y):
        return round(self.x0 + x * self.k), round(self.y0 + y * self.k)

    def box(self, x, y, r=6):
        a, b = self.at(x - r, y - r), self.at(x + r, y + r)
        return (*a, *b)

    def simulate(self):
        """El botón azul de la barra del simulador."""
        px = grab().load()
        blue = [(x, y) for y in range(H // 2, H - 60) for x in range(W // 2, W)
                if px[x, y][2] > 180 and px[x, y][0] < 60 and 80 < px[x, y][1] < 140]
        if not blue:
            grab("sin-boton")
            sys.exit("No encuentro el botón Simular")
        top = min(y for _, y in blue)
        near = [(x, y) for x, y in blue if y < top + 30]
        self.bar = (sum(x for x, _ in near) // len(near), sum(y for _, y in near) // len(near))
        xdo("mousemove", *self.bar, "click", 1)

    def probe_source(self):
        px = grab().load()
        dots = [(x, y) for y in range(self.bar[1], H - 40) for x in range(500, W // 2)
                if px[x, y][0] > 220 and px[x, y][1] > 180 and px[x, y][2] < 90]
        return min(dots, key=lambda p: p[1]) if dots else None

    def drag(self, start, end, middle=None):
        xdo("mousemove", *start)
        time.sleep(0.3)
        xdo("mousedown", 1)
        for i in range(1, 26):
            xdo("mousemove", round(start[0] + (end[0] - start[0]) * i / 25),
                round(start[1] + (end[1] - start[1]) * i / 25))
            time.sleep(0.03)
        time.sleep(0.6)
        if middle:
            grab(middle)
        xdo("mouseup", 1)
        time.sleep(1.5)

    def film(self, name):
        self.video = subprocess.Popen(
            ["ffmpeg", "-y", "-loglevel", "error", "-f", "x11grab", "-framerate", "15",
             "-video_size", f"{W}x{H}", "-i", ":92", "-pix_fmt", "yuv420p", "-crf", "26",
             str(OUT / f"{name}.mp4")], env=env, stdin=subprocess.PIPE)

    def cut(self):
        self.video.communicate(b"q")

    def close(self):
        self.alive()
        self.proc.kill()
        self.proc.wait()


def controls():
    ed = Editor(shutil.copytree(EXAMPLES / "mandos", home / "mandos") / "mandos.kicad_sch")
    grab("mandos-0-abierto")
    ed.simulate()
    time.sleep(12)
    ed.film("mandos")
    grab("mandos-1-simulando")

    def press(name, x, y, hold=0.8):
        xdo("mousemove", *ed.at(x + 14, y - 8))
        time.sleep(0.4)
        before = grab()
        xdo("mousemove", *ed.at(x, y))
        time.sleep(0.3)
        xdo("mousedown", 1)
        time.sleep(hold)
        down = grab(f"mandos-{name}-pulsado")
        xdo("mouseup", 1)
        time.sleep(0.2)
        xdo("mousemove", *ed.at(x + 14, y - 8))
        time.sleep(0.8)
        return before, down, grab(f"mandos-{name}-suelto")

    for name, ref, x, y, stays in (("pulsador", "SW1", 50.8, 50.8, False),
                                   ("interruptor", "SW2", 50.8, 71.12, True),
                                   ("abre", "SW3", 50.8, 91.44, False),
                                   ("conmutador", "SW4", 50.8, 116.84, True)):
        before, down, after = press(name, x, y)
        check(changed(before, down, ed.box(x, y)) > 25, f"{ref} se mueve al pulsarlo")
        moved = changed(before, after, ed.box(x, y))
        check(moved > 25 if stays else moved <= 25,
              f"{ref} {'se queda' if stays else 'vuelve'} al soltarlo ({moved})")

    before, _, after = press("rele", 106.68, 68.58)
    time.sleep(1)
    check(changed(before, grab("mandos-rele-movido"), ed.box(134.6, 76.2, 7)) > 25,
          "K1 mueve sus contactos cuando SW5 le da corriente")

    source = ed.probe_source()
    check(source is not None, "la sonda para arrastrar está a la vista")
    if source:
        before = grab()
        ed.drag(source, ed.at(61, 71.12), "mandos-sonda-en-el-aire")
        after = grab("mandos-sonda-puesta")
        check(changed(before, after, ed.box(61, 71.12, 5)) > 25, "la sonda se queda en el cable")

    # Con todo en marcha se borra R2: la simulación tiene que seguir sola.
    xdo("mousemove", *ed.at(63.5, 74.93), "click", 1)
    time.sleep(1)
    xdo("windowfocus", ed.window, "key", "Delete")
    time.sleep(2)
    grab("mandos-borrada-R2")
    time.sleep(8)
    grab("mandos-tras-borrar")
    ed.cut()
    ed.close()


def generator(volts):
    name = f"generador-{volts}".replace("+", "")
    folder = shutil.copytree(EXAMPLES / "generador-esp32", home / name)
    sheet = folder / "generador.kicad_sch"
    if volts != "+3V3":
        sheet.write_text(sheet.read_text(encoding="utf-8").replace("+3V3", volts),
                         encoding="utf-8")
    cli = [str(PREFIX / "bin/kicad-cli"), "sch", "erc", "--severity-all", "-o",
           str(OUT / f"{name}-erc.txt"), str(sheet)]
    subprocess.run(cli, env=env, capture_output=True)
    report = OUT / f"{name}-erc.txt"
    text = report.read_text(encoding="utf-8") if report.exists() else ""
    check(bool(text) and "power_pin_not_driven" not in text,
          f"{name}: el ERC no pide PWR_FLAG")

    ed = Editor(sheet)
    time.sleep(6)
    grab(f"{name}-0-abierto")
    ed.simulate()
    before = grab()
    ed.film(name)
    for i in range(1, 9):
        time.sleep(5)
        ed.alive()
        last = grab(f"{name}-{i}")
    if volts != "+3V3":
        check(changed(before, last, ed.box(152.4, 101.6, 16)) > 400, "U1 se quema a 12 V")
    else:
        source = ed.probe_source()
        if source:
            ed.drag(source, ed.at(205, 101.6), f"{name}-sonda-en-el-aire")
            time.sleep(3)
            grab(f"{name}-sonda-puesta")
        xdo("mousemove", 1015, ed.bar[1], "click", 1)
        time.sleep(8)
        grab(f"{name}-firmware")
        for tab, x in (("pines", 1282), ("cableado", 1350), ("ajustes", 1425)):
            xdo("mousemove", x, ed.bar[1] + 51, "click", 1)
            time.sleep(1.5)
            grab(f"{name}-firmware-{tab}")
        xdo("mousemove", 1075, ed.bar[1] + 100, "click", 1)    # Compilar y subir
        time.sleep(25)
        grab(f"{name}-firmware-corrido")
    ed.cut()
    ed.close()


OUT.mkdir(parents=True, exist_ok=True)
xvfb = subprocess.Popen(["Xvfb", ":92", "-screen", "0", f"{W}x{H}x24"],
                        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
try:
    time.sleep(2)
    controls()
    generator("+3V3")
    generator("+12V")
finally:
    xvfb.kill()
    shutil.rmtree(home, ignore_errors=True)
if problems:
    sys.exit("Falló: " + "; ".join(problems))
