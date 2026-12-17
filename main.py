"""Punto de entrada del plugin.

KiCad ejecuta este archivo al pulsar el botón del plugin en el editor de PCB.
Arranca el servidor local del chat y abre la ventana en el navegador.
"""

from __future__ import annotations

import argparse
import sys
import webbrowser
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from kicad_ai.server import serve  # noqa: E402


def main() -> None:
    parser = argparse.ArgumentParser(description="Chat de IA para KiCad")
    parser.add_argument("--port", type=int, default=0, help="0 = puerto libre")
    parser.add_argument("--no-browser", action="store_true")
    args = parser.parse_args()

    def on_ready(url: str) -> None:
        print(f"Chat de KiCad AI en {url}", flush=True)
        if not args.no_browser:
            webbrowser.open(url)

    serve(port=args.port, on_ready=on_ready)


if __name__ == "__main__":
    main()
