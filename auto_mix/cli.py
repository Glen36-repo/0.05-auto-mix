"""Start the app: `auto-mix`, `auto-mix --sim` (pretend desk) or `auto-mix mcp` (for Claude)."""

from __future__ import annotations

import argparse
import logging
import logging.handlers
import time
import uuid
import webbrowser
from pathlib import Path

from . import __version__
from .settings import data_dir

DEFAULT_PORT = 8765


def client_id(folder: Path) -> str:
    """This PC's own name on the desk, made once. A shared one could clash with another program's."""
    f = folder / "client-id"
    if not f.exists():
        folder.mkdir(parents=True, exist_ok=True)
        f.write_text(f"05-auto-mix-{uuid.uuid4().hex[:12]}", "utf8")
    return f.read_text("utf8").strip()


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="auto-mix", description="0.05 AUTO MIX")
    ap.add_argument("what", nargs="?", choices=["app", "mcp"], default="app")
    ap.add_argument("--sim", action="store_true", help="use a pretend desk; its settings are kept apart from the real ones")
    ap.add_argument("--host", help="the desk's address, if it can't be found by itself")
    ap.add_argument("--port", type=int, default=DEFAULT_PORT, help="port for the app's own screen")
    ap.add_argument("--data", type=Path, help="folder for settings and logs")
    ap.add_argument("--no-window", action="store_true", help="don't open a window or browser")
    ap.add_argument("--version", action="version", version=__version__)
    a = ap.parse_args(argv)
    if a.what == "mcp":
        from .mcp_server import main as mcp_main

        mcp_main(a.port)
        return 0

    from .core import AutoMix
    from .web.server import serve

    folder = a.data or (data_dir() / "sim" if a.sim else data_dir())
    folder.mkdir(parents=True, exist_ok=True)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s", handlers=[
        logging.StreamHandler(), logging.handlers.RotatingFileHandler(folder / "auto-mix.log", maxBytes=1_000_000, backupCount=3,
                                                                      encoding="utf8")])
    sim = None
    if a.sim:
        from .desk.sim import FakeDesk

        sim = FakeDesk().start()
        app = AutoMix(folder, client_id(folder), host="127.0.0.1", port=sim.port)
    else:
        app = AutoMix(folder, client_id(folder), host=a.host)
    try:
        srv = serve(app, a.port)
    except OSError:
        print(f"Port {a.port} is in use. Is 0.05 AUTO MIX already open?")
        return 1
    app.start()
    url = f"http://127.0.0.1:{a.port}/"
    print(f"0.05 AUTO MIX {__version__} at {url}" + (" (pretend desk)" if a.sim else ""))
    try:
        if a.no_window:
            _wait()
        else:
            try:
                import webview
            except ImportError:
                webbrowser.open(url)
                _wait()
            else:
                webview.create_window("0.05 AUTO MIX" + (" (pretend desk)" if a.sim else ""), url, width=1280, height=840,
                                      background_color="#08080b")
                webview.start()
    except KeyboardInterrupt:
        pass
    finally:
        srv.shutdown()
        app.stop_app()
        if sim:
            sim.stop()
    return 0


def _wait() -> None:
    while True:
        time.sleep(3600)
