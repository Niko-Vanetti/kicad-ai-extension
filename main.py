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

from kicad_ai.quiet import no_windows  # noqa: E402
from kicad_ai.server import serve  # noqa: E402


def main() -> None:
    no_windows()
    parser = argparse.ArgumentParser(description="Chat de IA para KiCad")
    parser.add_argument("--port", type=int, default=0, help="0 = puerto libre")
    parser.add_argument("--no-browser", action="store_true")
    parser.add_argument("--demo-copiloto", action="store_true",
                        help="Abre la ventana del copiloto con una placa de ejemplo, sin KiCad")
    args = parser.parse_args()

    controller = None
    page = ""
    if args.demo_copiloto:
        from kicad_ai.agent import ChatController
        from kicad_ai.live.fake import demo_board, seed_demo
        from kicad_ai.live.session import LiveSession
        session = LiveSession(demo_board())
        seed_demo(session)
        session.start()
        controller = ChatController(live=session)
        page = "live"

    def on_ready(url: str) -> None:
        if page:
            url = url.replace("/?t=", f"/{page}?t=")
        print(f"Chat de KiCad AI en {url}", flush=True)
        if not args.no_browser:
            webbrowser.open(url)

    serve(port=args.port, on_ready=on_ready, controller=controller)


if __name__ == "__main__":
    main()
