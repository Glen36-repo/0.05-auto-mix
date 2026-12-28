"""GitHub's pretend tablet: install the app, let it find Auto Mix Live and DMX Suite on this machine, add them with their PINs, and
work the pretend desk and lights with a finger. Then the things that go wrong at a gig: a program restarting, the tablet sleeping,
the Wi-Fi dropping and coming back with no internet. Run by .github/workflows/tablet.yml with an emulator already up.
Pictures go in tablet/shots."""

from __future__ import annotations

import base64
import io
import json
import re
import subprocess
import sys
import tempfile
import time
import urllib.request
from collections.abc import Callable
from pathlib import Path
from typing import Any

AUTO, DMX = "http://127.0.0.1:8765", "http://127.0.0.1:8505"
DMX_PIN = "246810"
SHOTS = Path(__file__).parent / "shots"
APK = Path(__file__).parent / "app/build/outputs/apk/release/app-release.apk"


def adb(*a: str) -> bytes:
    return subprocess.run(["adb", *a], check=True, capture_output=True, timeout=120).stdout


def call(path: str, body: dict[str, Any] | None = None, at: str = AUTO, **headers: str) -> Any:
    r = urllib.request.Request(at + path, None if body is None else json.dumps(body).encode(),
                               {"X-Auto-Mix": "1", "Content-Type": "application/json"} | headers)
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


def start_dmx(folder: str) -> subprocess.Popen[bytes]:
    """DMX Suite with pretend lights, letting phones in with a PIN."""
    dmx = subprocess.Popen([sys.executable, "-m", "dmx_suite.cli", "run", "--sim", "--headless", "--fresh", "--port", "8505"], cwd=folder)
    page = wait("DMX Suite open", lambda: urllib.request.urlopen(DMX + "/", timeout=10).read().decode())
    token = {"X-DMX-Token": re.search(r'dmx-token" content="([^"]*)', page)[1]}  # type: ignore[index]
    call("/api/access", {"action": "set_pin", "pin": DMX_PIN}, DMX, **token)
    call("/api/access", {"action": "configure", "lan": True, "pin_local": False}, DMX, **token)
    return dmx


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

    def pin(digits: str) -> None:
        for k in digits:
            tap(*keys[k])
        shot("2-pin")
        tap(787, 269)

    def start_auto() -> subprocess.Popen[bytes]:
        got = subprocess.Popen([sys.executable, "-m", "auto_mix", "--sim", "--no-window", "--data", data, "--port", "8765"])
        wait("Auto Mix Live open", lambda: call("/api/state")["link"]["status"] == "live")
        call("/api/do/control", {"on": True})
        return got

    def still_works(after: str) -> None:
        """STEW's + moves the desk again, with nothing else touched."""
        was = stew()

        def up() -> bool:
            tap(89, 150)
            time.sleep(1)
            return stew() > was + 0.8

        began = time.monotonic()
        wait("working again after " + after, up, 90)
        print(f"after {after}: back in {time.monotonic() - began:.0f} s", flush=True)

    keys = {str(n): (426 + 94 * ((n - 1) % 3), 269 + 70 * ((n - 1) // 3)) for n in range(1, 10)} | {"0": (520, 479)}
    data = tempfile.mkdtemp()
    dmx = start_dmx(sys.argv[1]) if len(sys.argv) > 1 else None
    app = start_auto()
    try:
        call("/api/do/tablet", {"what": "on"})
        adb("shell", "settings", "put", "global", "hide_error_dialogs", "1")  # Android's own home screen can be too slow here
        adb("install", str(APK))
        adb("shell", "settings", "put", "secure", "immersive_mode_confirmations", "confirmed")
        adb("shell", "am", "start", "-W", "-n", "live.zerofive.tablet/.MainActivity")
        time.sleep(25)                                       # it looks through the network by itself
        shot("1-found")
        tap(990, 201)                                        # Enter PIN
        call("/api/do/tablet", {"what": "pin"})
        pin(call("/api/state")["tablet"]["pin"])
        wait("added", lambda: call("/api/state")["tablet"]["tablets"], 20)
        if dmx:
            time.sleep(1)
            tap(990, 361)
            pin(DMX_PIN)
            time.sleep(4)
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
        time.sleep(10)
        shot("5-auto-mix")
        if dmx:
            tap(320, 28)                                     # DMX Suite's own screen
            time.sleep(12)
            shot("6-lights")
        print(adb("logcat", "-d", "-s", "chromium:*", "cr_*:*").decode()[-3000:])
        adb("shell", "input", "keyevent", "BACK")
        time.sleep(1)
        shot("7-back-home")
        if dmx:
            was = call("/api/state", None, DMX)["blackout"]
            tap(989, 629)
            wait("blackout", lambda: call("/api/state", None, DMX)["blackout"] != was, 10)
            time.sleep(1.5)                                  # a person waits for the button to light up
            tap(989, 629)
            wait("blackout off again", lambda: call("/api/state", None, DMX)["blackout"] == was, 10)

        app.terminate()
        app.wait(20)
        time.sleep(4)
        shot("8-auto-mix-gone")
        app = start_auto()
        still_works("Auto Mix restarting")
        adb("shell", "input", "keyevent", "SLEEP")
        time.sleep(20)
        adb("shell", "input", "keyevent", "WAKEUP")
        adb("shell", "wm", "dismiss-keyguard")
        still_works("the tablet sleeping")
        # a router with no internet, like the band's at a gig: Android's own check of the internet can't get through
        for which in ("http_url", "https_url", "fallback_url", "other_fallback_urls"):
            adb("shell", "settings", "put", "global", "captive_portal_" + which, "http://10.0.2.2:9/")
        adb("shell", "svc", "data", "disable")               # or it would get here over that instead
        adb("shell", "svc", "wifi", "disable")
        time.sleep(8)
        shot("9-no-wifi")
        adb("shell", "svc", "wifi", "enable")
        still_works("the Wi-Fi dropping, with no internet")
        print("\n".join(x[:300] for x in adb("shell", "dumpsys", "connectivity").decode().splitlines() if "NetworkAgentInfo" in x)[:3000])
        shot("10-at-the-end")
        print("works on the pretend tablet")
    finally:
        app.terminate()
        if dmx:
            dmx.terminate()


if __name__ == "__main__":
    main()
