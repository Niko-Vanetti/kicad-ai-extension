#!/usr/bin/env bash
# Prepara el código de KiCad AI: descarga KiCad en la etiqueta de BASE_TAG,
# copia los paneles (ai_dock) con el motor de IA y aplica los parches de
# kicad/patches.
#
# Uso: kicad/preparar.sh [carpeta_destino] [etiqueta]
#   carpeta_destino  por defecto: build/kicad-src
#   etiqueta         por defecto: la de kicad/BASE_TAG
#
# SPDX-License-Identifier: GPL-3.0-or-later
set -euo pipefail

AQUI="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DESTINO="${1:-$AQUI/../build/kicad-src}"
ETIQUETA="${2:-$(tr -d ' \r\n' < "$AQUI/BASE_TAG")}"
REPO="${KICAD_REPO:-https://gitlab.com/kicad/code/kicad.git}"

if [ -d "$DESTINO/.git" ]; then
    echo "Usando el código ya descargado en $DESTINO"
    git -C "$DESTINO" fetch --depth 1 origin "refs/tags/$ETIQUETA:refs/tags/$ETIQUETA"
    git -C "$DESTINO" -c advice.detachedHead=false checkout --force "$ETIQUETA"
    git -C "$DESTINO" clean -fdq
else
    echo "Descargando KiCad $ETIQUETA en $DESTINO"
    git -c advice.detachedHead=false clone --depth 1 --branch "$ETIQUETA" "$REPO" "$DESTINO"
fi

rm -rf "$DESTINO/ai_dock"
cp -R "$AQUI/ai_dock" "$DESTINO/ai_dock"

# El motor de IA en Python va dentro de ai_dock/motor (ver motor.txt).
rm -rf "$DESTINO/ai_dock/motor"
mkdir -p "$DESTINO/ai_dock/motor"
grep -v '^#' "$AQUI/motor.txt" | while read -r parte; do
    [ -n "$parte" ] || continue
    cp -R "$AQUI/../$parte" "$DESTINO/ai_dock/motor/"
done
find "$DESTINO/ai_dock/motor" -name __pycache__ -type d -prune -exec rm -rf {} +

for parche in "$AQUI"/patches/*.patch; do
    echo "Aplicando $(basename "$parche")"
    git -C "$DESTINO" apply --whitespace=nowarn "$parche"
done

echo "Listo: $DESTINO tiene KiCad $ETIQUETA con los paneles de KiCad AI."
