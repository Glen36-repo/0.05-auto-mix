"""The tablet's screen in a browser on this PC, for tests and for changing how it looks: python tablet/dev.py [--ports 8766,8830,8505]

It does what the Android side does (net.js): asks the programs, keeps their live feeds open, and looks for them, on this PC only.
"""

from __future__ import annotations

import argparse
import json
import socket
import urllib.error
import urllib.request
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

ASSETS = Path(__file__).parent / "app/src/main/assets"


class Handler(SimpleHTTPRequestHandler):
    moved: dict[int, int] = {}  # the port a program normally has -> where a test has put it

    def __init__(self, *a: Any, **k: Any) -> None:
        super().__init__(*a, directory=str(ASSETS), **k)

    def log_message(self, *_: Any) -> None:
        pass

    def end_headers(self) -> None:
        self.send_header("Cache-Control", "no-store")
        super().end_headers()

    def _ask(self, q: dict[str, Any], timeout: float) -> Any:
        body = q.get("body")
        url = q["url"]
        for was, now in self.moved.items():
            url = url.replace(f":{was}/", f":{now}/")
        return urllib.request.urlopen(urllib.request.Request(  # noqa: S310
            url, body.encode() if body else None, q.get("headers", {}), method=q.get("method", "GET")), timeout=timeout)

    def do_POST(self) -> None:
        q = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        if self.path == "/net/stream":
            return self._stream(q)
        out: Any = {"status": 0, "text": ""}
        if self.path == "/net/scan":
            out = []
            for p in q["ports"]:
                with socket.socket() as s:
                    s.settimeout(0.3)
                    if s.connect_ex(("127.0.0.1", self.moved.get(p, p))) == 0:
                        out.append(f"127.0.0.1:{p}")
        else:
            try:
                r = self._ask(q, 5)
            except urllib.error.HTTPError as e:
                r = e
            except OSError:
                r = None
            if r is not None:
                text = r.read().decode()
                if q.get("pick") and r.status == 200:
                    every = json.loads(text)
                    text = json.dumps({k: every[k] for k in q["pick"] if k in every})
                out = {"status": r.status, "text": text, "cookie": r.headers.get("Set-Cookie", ""), "server": r.headers.get("Server", "")}
        body = json.dumps(out).encode()
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _stream(self, q: dict[str, Any]) -> None:
        self.send_response(200)
        self.end_headers()
        try:
            with self._ask(q, 10) as r:
                for line in r:
                    if line.startswith(b"data: "):
                        self.wfile.write(line)
                        self.wfile.flush()
        except urllib.error.HTTPError as e:
            self.wfile.write(f"status: {e.code}\n".encode())
        except OSError:
            pass


def serve(port: int, moved: dict[int, int]) -> ThreadingHTTPServer:
    srv = ThreadingHTTPServer(("127.0.0.1", port), type("H", (Handler,), {"moved": moved}))
    srv.daemon_threads = True
    return srv


if __name__ == "__main__":
    a = argparse.ArgumentParser()
    a.add_argument("--port", type=int, default=8790)
    a.add_argument("--auto", type=int, default=8766)
    a.add_argument("--host", type=int, default=8830)
    a.add_argument("--dmx", type=int, default=8505)
    o = a.parse_args()
    print(f"http://127.0.0.1:{o.port}")
    serve(o.port, {8766: o.auto, 8830: o.host, 8505: o.dmx}).serve_forever()
