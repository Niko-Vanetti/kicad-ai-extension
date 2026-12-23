# KiCad AI - asistente de diseño electrónico para KiCad
# Copyright (C) 2026 Niko Vanetti y colaboradores
# SPDX-License-Identifier: GPL-3.0-or-later
"""La IA dibuja en el esquema abierto, a la vista de la persona.

- link.py: el canal con el editor (kicad/ai_dock/sch/ai_sch_drawer.cpp).
- wiring.py: por dónde va cada cable, sin pisar piezas ni tocar otras redes.
- sheet.py: poner, conectar, mover y borrar, un paso cada vez.
- tools.py: las herramientas sch_* del agente.
"""

from .link import EditorBusy, EditorError, EditorLink

__all__ = ["EditorBusy", "EditorError", "EditorLink"]
