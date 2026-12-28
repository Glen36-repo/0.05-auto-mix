"""GitHub's pretend tablet: install the app, let it find Auto Mix Live on this machine, add it with a PIN, and move the pretend desk's
faders with a finger. Run by .github/workflows/tablet.yml with an emulator already up. Pictures go in tablet/shots."""

from __future__ import annotations

import base64
import io
import json
import subprocess
import sys
import tempfile
import time
import urllib.request
from collections.abc import Callable
from pathlib import Path
from typing import Any

AUTO = "http://127.0.0.1:8765"
SHOTS = Path(__file__).parent / "shots"
APK = Path(__file__).parent / "app/build/outputs/apk/release/app-release.apk"


def adb(*a: str) -> bytes:
    return subprocess.run(["adb", *a], check=True, capture_output=True, timeout=120).stdout


def call(path: str, body: dict[str, Any] | None = None) -> Any:
    r = urllib.request.Request(AUTO + path, None if body is None else json.dumps(body).encode(), {"X-Auto-Mix": "1"})
    return json.load(urllib.request.urlopen(r, timeout=10))


def wait(what: str, ready: Callable[[], Any], seconds: float = 60) -> Any:
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        try:
            if got := ready():
                return got
        except OSError:
            pass
        time.sleep(0.5)
    shot("failed")
    print(adb("logcat", "-d", "-s", "chromium:*", "AndroidRuntime:*").decode()[-4000:])
    sys.exit(f"didn't happen: {what}")


def shot(name: str) -> None:
    SHOTS.mkdir(exist_ok=True)
    for _ in range(6):                                       # the emulator's screen now and then can't be read
        try:
            (SHOTS / f"{name}.png").write_bytes(adb("exec-out", "screencap", "-p"))
            return small(name)
        except subprocess.CalledProcessError as e:
            print("no picture yet:", e.stderr.decode()[-200:], adb("devices").decode())
            time.sleep(5)


def small(name: str) -> None:
    """A little copy in the log, so it can be looked at without downloading anything."""
    from PIL import Image

    buf = io.BytesIO()
    Image.open(SHOTS / f"{name}.png").convert("RGB").resize((800, 500)).save(buf, "JPEG", quality=50)
    text = base64.b64encode(buf.getvalue()).decode()
    for i in range(0, len(text), 4000):
        print(f"SHOT {name} {text[i:i + 4000]}", flush=True)


def main() -> None:
    size = adb("shell", "wm", "size").decode().split()[-1].split("x")
    scale = max(map(int, size)) / 1280                       # the screens are drawn 1280 wide

    def at(*xy: float) -> list[str]:
        return [str(round(v * scale)) for v in xy]

    def tap(x: float, y: float) -> None:
        adb("shell", "input", "tap", *at(x, y))
        time.sleep(0.4)

    def stew() -> float:
        return next(p["desk_db"] for p in call("/api/state")["parts"] if p["id"] == "stew")

    data = tempfile.mkdtemp()
    app = subprocess.Popen([sys.executable, "-m", "auto_mix", "--sim", "--no-window", "--data", data, "--port", "8765"])
    try:
        wait("Auto Mix Live open", lambda: call("/api/state")["link"]["status"] == "live")
        call("/api/do/tablet", {"what": "on"})
        call("/api/do/control", {"on": True})
        adb("install", str(APK))
        adb("shell", "settings", "put", "secure", "immersive_mode_confirmations", "confirmed")
        adb("shell", "am", "start", "-W", "-n", "live.zerofive.tablet/.MainActivity")
        time.sleep(25)                                       # it looks through the network by itself
        shot("1-found")
        tap(990, 201)                                        # Enter PIN
        call("/api/do/tablet", {"what": "pin"})
        keys = {str(n): (426 + 94 * ((n - 1) % 3), 269 + 70 * ((n - 1) // 3)) for n in range(1, 10)} | {"0": (520, 479)}
        for k in call("/api/state")["tablet"]["pin"]:
            tap(*keys[k])
        shot("2-pin")
        tap(787, 269)
        wait("added", lambda: call("/api/state")["tablet"]["tablets"], 20)
        tap(133, 28)                                         # Home
        time.sleep(2)
        shot("3-home")
        was = stew()
        tap(89, 150)                                         # STEW's +
        wait("up 1 dB", lambda: abs(stew() - was - 1) < 0.2, 10)
        adb("shell", "input", "swipe", *at(97, 285, 97, 385), "600")
        wait("down with the finger", lambda: stew() < was - 4, 10)
        tap(220, 28)                                         # Mixer
        time.sleep(1.5)
        shot("4-mixer")
        tap(420, 28)                                         # Auto Mix's own screen
        time.sleep(4)
        shot("5-auto-mix")
        time.sleep(10)
        shot("5-auto-mix-later")
        print(adb("logcat", "-d", "-s", "chromium:*", "cr_*:*").decode()[-3000:])
        adb("shell", "input", "keyevent", "BACK")
        time.sleep(1)
        shot("6-back-home")
        print("works on the pretend tablet")
    finally:
        app.terminate()


if __name__ == "__main__":
    main()
