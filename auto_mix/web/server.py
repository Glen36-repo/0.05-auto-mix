"""The app's own web server: the screen, live updates and the actions. This PC only."""

from __future__ import annotations

import json
import logging
import threading
import time
from collections.abc import Callable
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import TYPE_CHECKING, Any

from ..desk.link import WriteRefused

if TYPE_CHECKING:
    from ..core import AutoMix

log = logging.getLogger(__name__)
STATIC = Path(__file__).parent / "static"
TYPES = {".html": "text/html", ".js": "text/javascript", ".css": "text/css", ".svg": "image/svg+xml"}
HEADER = "X-Auto-Mix"  # a page on another site can't send this, so it can't press our buttons
UPDATE_S = 0.2
METERS_S = 0.06


def actions(app: AutoMix) -> dict[str, Any]:
    return {
        "control": lambda b: app.set_control(bool(b["on"])),
        "pa": lambda b: app.ask_pa(str(b["pa"])),
        "preset": lambda b: app.ask_preset(str(b["id"])),
        "mute": lambda b: app.flip_mute(str(b["id"])),
        "target": lambda b: app.set_target(str(b["id"]), float(b["db"])),
        "learn": lambda b: app.ask_learn(),
        "touch_up": lambda b: app.touch_up(str(b["what"]), str(b["part"]), None if b["to"] is None else float(b["to"]),
                                           str(b.get("mix", ""))),
        "forget_monitor": lambda b: app.forget_monitor(str(b["mix"])),
        "save_as": lambda b: app.save_as(str(b["name"])),
        "confirm": lambda b: app.confirm(str(b["token"])),
        "cancel": lambda b: app.cancel(),
        "soundcheck": lambda b: app.ask_soundcheck(str(b["mode"]), bool(b.get("monitors", True))),
        "check": lambda b: app.soundcheck_do(str(b["what"]), str(b.get("part", "")), str(b.get("mode", "")),
                                             int(b.get("step", 0))),
        "analyse": lambda b: app.run_analyse(),
        "fixes": lambda b: app.ask_fixes([str(i) for i in b["fix"]], [str(i) for i in b["keep"]]),
        "mic": lambda b: app.set_mic(None if b["channel"] is None else int(b["channel"])),
        "calibrate": lambda b: app.calibrate(float(b["reading"])),
        "level": lambda b: app.set_level(float(b["level"]), float(b["ceiling"])),
        "speakers": lambda b: app.ask_speakers(str(b["page"])),
        "speakers_usual": lambda b: app.speakers_usual(),
        "tune": lambda b: app.tune_do(**b),
        "noise_playing": lambda b: setattr(app.tuner, "ack", max(app.tuner.ack, int(b["n"]))),
        "undo": lambda b: app.undo(),
        "stop": lambda b: app.stop(),
        "update_check": lambda b: app.updater.check(),
        "update": lambda b: app.updater.install(),
        "tablet": lambda b: app.tablets.do(str(b["what"]), str(b.get("tablet", ""))),
        "plugins": lambda b: app.plugs.switch(str(b["rack"]), bool(b["on"])),
    }


class Handler(BaseHTTPRequestHandler):
    app: AutoMix
    protocol_version = "HTTP/1.1"

    def log_message(self, format: str, *args: Any) -> None:
        log.debug(format, *args)

    def _local(self) -> bool:
        host = (self.headers.get("Host") or "").rsplit(":", 1)[0]
        if host in ("127.0.0.1", "localhost"):
            return True
        self._send(403, b"This app only answers on this PC.", "text/plain")
        return False

    # the tablet's way in (tablet.py) has less of these three
    def _actions(self) -> dict[str, Any]:
        return actions(self.app)

    def _snapshot(self) -> dict[str, Any]:
        return self.app.snapshot()

    def _going(self) -> bool:
        return True

    def _send(self, code: int, body: bytes, kind: str) -> None:
        self.send_response(code)
        self.send_header("Content-Type", f"{kind}; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Frame-Options", "DENY")
        self.end_headers()
        self.wfile.write(body)

    def _json(self, code: int, obj: Any) -> None:
        self._send(code, json.dumps(obj).encode(), "application/json")

    def do_GET(self) -> None:
        if not self._local():
            return
        path = self.path.split("?")[0]
        if path == "/api/state":
            return self._json(200, self._snapshot())
        if path == "/api/log":
            return self._json(200, [{"at": t, "text": x} for t, x in self.app.events])
        if path == "/api/reduction":  # as the desk sends it, to work out what is what
            raw = {"reduction": self.app.link.reduction, "levels": self.app.link.meter_level}
            return self._json(200, {k: {f"{a},{b}": list(v) for (a, b), v in rows.items()} for k, rows in raw.items()})
        if path == "/api/events":
            return self._stream(self._snapshot, UPDATE_S)
        if path == "/api/meters":
            return self._stream(self.app.meters, METERS_S)
        file = (STATIC / ("index.html" if path == "/" else path.lstrip("/"))).resolve()
        if not file.is_relative_to(STATIC.resolve()) or not file.is_file():
            return self._send(404, b"Not found", "text/plain")
        self._send(200, file.read_bytes(), TYPES.get(file.suffix, "application/octet-stream"))

    def _stream(self, what: Callable[[], Any], every_s: float) -> None:
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Connection", "close")
        self.end_headers()
        self.close_connection = True
        try:
            while self._going():
                self.wfile.write(b"data: " + json.dumps(what()).encode() + b"\n\n")
                self.wfile.flush()
                time.sleep(every_s)
        except OSError:
            pass

    def do_POST(self) -> None:
        from ..core import Refused

        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(min(length, 262144))
        if not self._local():
            return
        if self.headers.get(HEADER) != "1":
            return self._json(403, {"error": "Not from the app's own screen."})
        act = self._actions().get(self.path.removeprefix("/api/do/"))
        if act is None:
            return self._json(404, {"error": "No such action."})
        try:
            act(json.loads(raw or b"{}"))
        except (Refused, WriteRefused) as e:
            return self._json(409, {"error": str(e)})
        except (KeyError, TypeError, ValueError) as e:
            return self._json(400, {"error": f"Bad request: {e}"})
        except OSError as e:
            return self._json(409, {"error": f"The desk didn't answer: {e}"})
        self._json(200, self._snapshot())


def serve(app: AutoMix, port: int) -> ThreadingHTTPServer:
    handler = type("AppHandler", (Handler,), {"app": app})
    srv = ThreadingHTTPServer(("127.0.0.1", port), handler)
    srv.daemon_threads = True
    threading.Thread(target=srv.serve_forever, name="web", daemon=True).start()
    return srv
