#!/usr/bin/env bash
# Prueba de humo de KiCad AI en Linux: abre el editor de placas y el de
# esquemas en una pantalla virtual, con una configuración limpia, y saca una
# captura de cada uno. Falla si un editor se cierra solo.
#
# Uso: kicad/prueba_humo.sh <carpeta_instalada> <carpeta_capturas>
# Necesita: Xvfb, xdotool e ImageMagick (import).
#
# SPDX-License-Identifier: GPL-3.0-or-later
set -euo pipefail

PREFIJO="$(cd "$1" && pwd)"
CAPTURAS="$2"
mkdir -p "$CAPTURAS"
CAPTURAS="$(cd "$CAPTURAS" && pwd)"

CONFIG="$(mktemp -d)"
export KICAD_CONFIG_HOME="$CONFIG"
export HOME="$CONFIG"
export DISPLAY="${DISPLAY_HUMO:-:91}"
export GTK_THEME="${GTK_THEME:-Adwaita:dark}"
export NO_AT_BRIDGE=1
export LD_LIBRARY_PATH="$PREFIJO/lib:$PREFIJO/lib/x86_64-linux-gnu:${LD_LIBRARY_PATH:-}"

Xvfb "$DISPLAY" -screen 0 1600x900x24 >/dev/null 2>&1 &
XVFB=$!
trap 'kill $XVFB 2>/dev/null || true; rm -rf "$CONFIG"' EXIT
sleep 2

abrir() {
    local programa="$1" captura="$2"
    "$PREFIJO/bin/$programa" >"$CAPTURAS/$programa.log" 2>&1 &
    local pid=$!

    # La primera vez KiCad puede preguntar por la configuración y las
    # bibliotecas: se acepta lo que propone con Intro.
    for _ in $(seq 1 40); do
        sleep 1
        kill -0 "$pid" 2>/dev/null || { echo "$programa se cerró solo"; cat "$CAPTURAS/$programa.log"; return 1; }
        if xdotool search --onlyvisible --name "Editor|Editor de" >/dev/null 2>&1; then
            break
        fi
        xdotool key --clearmodifiers Return 2>/dev/null || true
    done

    sleep 6
    xdotool search --onlyvisible --name "Editor" windowactivate --sync windowsize 1600 900 2>/dev/null || true
    sleep 3
    import -window root "$CAPTURAS/$captura"
    kill "$pid" 2>/dev/null || true
    wait "$pid" 2>/dev/null || true
    echo "Captura de $programa en $CAPTURAS/$captura"
}

abrir pcbnew editor-placas.png
abrir eeschema editor-esquemas.png
ls "$CONFIG"/kicad/*/kicad_ai_paneles.txt >/dev/null 2>&1 && \
    echo "Estado de paneles guardado: $(cat "$CONFIG"/kicad/*/kicad_ai_paneles.txt | grep -v '^#' | tr '\n' ' ')"
