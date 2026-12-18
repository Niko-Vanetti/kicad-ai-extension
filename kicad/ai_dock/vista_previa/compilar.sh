#!/usr/bin/env bash
# Compila la vista previa de los paneles con el wxWidgets del sistema.
# Uso: kicad/ai_dock/vista_previa/compilar.sh && ./vista_previa [mensajes]
# SPDX-License-Identifier: GPL-3.0-or-later
set -euo pipefail
AQUI="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
D="$AQUI/.."
c++ -std=c++20 -O1 -I"$D" "$AQUI/vista_previa.cpp" \
    "$D/ai_dock_theme.cpp" "$D/ai_dock_widgets.cpp" "$D/ai_chat_panel.cpp" "$D/ai_tools_panel.cpp" \
    $(wx-config --cxxflags --libs std,aui) -o vista_previa
echo "Listo: ./vista_previa  (o ./vista_previa mensajes para ver una conversación)"
