"""The installed app updates itself to a newer build from a pretend GitHub.

For the build machine only: `python installer/try_update.py <installed app.exe> <newer setup.exe>`.
"""

import hashlib
import json
import os
import shutil
import subprocess
import sys
import threading
import time
import urllib.request
from collections.abc import Callable
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

URL = "http://127.0.0.1:8765"


def call(path: str, body: dict[str, Any] | None = None) -> Any:
    req = urllib.request.Request(URL + path, None if body is None else json.dumps(body).encode(), {"X-Auto-Mix": "1"})
    with urllib.request.urlopen(req, timeout=15) as r:
        return json.load(r)


def wait(what: str, ok: Callable[[], Any], seconds: float = 120) -> Any:
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        try:
            if got := ok():
                return got
        except (OSError, ValueError):
            pass
        time.sleep(0.5)
    raise SystemExit(f"waited {seconds:.0f} s for: {what}")


def main() -> int:
    app, newer = (Path(a).resolve() for a in sys.argv[1:3])
    # the app starts it without administrator rights, which Windows refuses if the file itself demands them (error 740)
    assert b"asInvoker" in newer.read_bytes() and b"requireAdministrator" not in newer.read_bytes(), "wrong manifest"

    class GitHub(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            if self.path == "/file":  # the other server GitHub sends downloads to
                self.send_response(200)
                self.send_header("Content-Length", str(newer.stat().st_size))
                self.end_headers()
                with open(newer, "rb") as f:
                    shutil.copyfileobj(f, self.wfile)
                return
            here = f"http://127.0.0.1:{srv.server_port}"
            if self.path == "/asset":
                self.send_response(302)
                self.send_header("Location", here + "/file")
                self.end_headers()
                return
            body = json.dumps([{"tag_name": "v99.0.0", "draft": False, "prerelease": False, "assets": [
                {"name": newer.name, "url": here + "/asset",
                 "digest": "sha256:" + hashlib.sha256(newer.read_bytes()).hexdigest()}]}]).encode()
            self.send_response(200)
            self.end_headers()
            self.wfile.write(body)

    srv = ThreadingHTTPServer(("127.0.0.1", 0), GitHub)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    subprocess.Popen([str(app)], env={**os.environ, "AUTO_MIX_UPDATE_URL": f"http://127.0.0.1:{srv.server_port}/"})
    wait("the app to open", lambda: call("/api/state")["update"]["can_install"])
    found = call("/api/do/update_check", {})["update"]
    print(found)
    assert found["found"] == "99.0.0", "it didn't find the newer one"
    stamp = app.stat().st_ctime_ns, app.stat().st_mtime_ns
    print(call("/api/do/update", {})["update"])
    last: list[str] = []

    def gone() -> bool:
        try:
            text = call("/api/state")["update"]["text"]
            if text not in last:
                last.append(text)
                print(text)
            if text.startswith("Not updated"):
                raise SystemExit(text)
            return False
        except OSError:
            return True

    wait("the app to close", gone)
    again = wait("the new version to open", lambda: call("/api/state")["update"])
    import winreg

    where = r"Software\Microsoft\Windows\CurrentVersion\Uninstall\{B7A5D0C2-3F4E-4C1B-8E57-005A0D31C505}_is1"
    with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, where, 0, winreg.KEY_READ | winreg.KEY_WOW64_64KEY) as k:
        now = winreg.QueryValueEx(k, "DisplayVersion")[0]
    print("reopened", again, "installed", now, "files before and after", stamp, app.stat().st_ctime_ns)
    assert now == "99.0.0", "the newer one isn't installed"
    print("updated itself")
    return 0


if __name__ == "__main__":
    sys.exit(main())
