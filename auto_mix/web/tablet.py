"""The tablet's way in: the band's own Android tablet, over the home network. Off until it's turned on in the app.

- A tablet is added once, with a six-digit PIN that's only on this PC's screen, works once and lasts five minutes. It gets a
  long random key. Only a hash of the key is kept here, and any tablet can be forgotten.
- Only answers addresses on the home network, and only by address, so a web page can't reach it by a made-up name.
- It can press what `TABLET` and `hands.py` have, and the app's own buttons in `SCREEN`. Not updates, this tablet switch, or
  anything that plays noise, because the window that asks for the noise is the one that plays it.
"""

from __future__ import annotations

import hashlib
import ipaddress
import json
import logging
import os
import secrets
import socket
import threading
import time
from http.cookies import CookieError, SimpleCookie
from http.server import ThreadingHTTPServer
from pathlib import Path
from typing import TYPE_CHECKING, Any
from urllib.parse import urlparse

from .. import __version__
from ..desk.link import WriteRefused
from ..hands import Hands
from .server import HEADER, METERS_S, UPDATE_S, Handler, actions

if TYPE_CHECKING:
    from ..core import AutoMix

log = logging.getLogger(__name__)
PORT = 8766
PIN_S = 300.0
TRIES = 5
COOKIE = "auto_mix_tablet"
TABLET = ("fader", "fx_send", "mute", "pan", "knob", "switch", "talk", "break")
SCREEN = ("control", "pa", "preset", "mute", "target", "learn", "touch_up", "forget_monitor", "save_as", "confirm", "cancel",
          "soundcheck", "check", "analyse", "fixes", "level", "undo", "stop", "plugins")


def _hash(key: str) -> str:
    return hashlib.sha256(key.encode()).hexdigest()


class Tablets:
    def __init__(self, app: AutoMix, folder: Path, port: int = PORT) -> None:
        self.app, self.path, self.port = app, folder / "tablet.json", port
        self.d: dict[str, Any] = {"on": False, "tablets": [], "tried": [], "kept": {}, "main_low": [], "group": {}}
        try:
            self.d |= json.loads(self.path.read_text("utf8"))
        except FileNotFoundError:
            pass
        except (OSError, ValueError, TypeError) as e:
            log.warning("the tablet file couldn't be read, starting a new one: %s", e)
        self.hands = Hands(app, self.d, self.save)
        self.problem = ""
        self._pin: tuple[str, float, int] | None = None  # the PIN, when it runs out, wrong tries left
        self._looked: tuple[float, list[str]] = (-60.0, [])
        self._lock = threading.Lock()
        self._srv: ThreadingHTTPServer | None = None

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.d, indent=1), "utf8")
        os.replace(tmp, self.path)

    # ------------------------------------------------------------------ on and off

    def start(self) -> None:
        """At app start: open again if it was left on."""
        if self.d["on"]:
            self._open()

    def _open(self) -> None:
        if self._srv:
            return
        handler = type("TabletHandler", (TabletHandler,), {"app": self.app, "way": self})
        try:
            srv = ThreadingHTTPServer(("0.0.0.0", self.port), handler)
        except OSError as e:
            self.problem = f"Port {self.port} is in use by something else on this PC."
            log.warning("the tablet's way in didn't open: %s", e)
            return
        srv.daemon_threads = True
        self.problem, self._srv = "", srv
        threading.Thread(target=srv.serve_forever, name="tablet", daemon=True).start()

    def close(self) -> None:
        srv, self._srv, self._pin = self._srv, None, None
        if srv:
            srv.shutdown()
            srv.server_close()

    @property
    def is_open(self) -> bool:
        return self._srv is not None

    def do(self, what: str, tablet: str = "") -> None:
        """From this PC's own screen only."""
        from ..core import Refused

        if what in ("on", "off"):
            self.d["on"] = what == "on"
            self.save()
            self._open() if what == "on" else self.close()
        elif what == "pin":
            if not self.is_open:
                raise Refused("Turn the tablet on first.")
            with self._lock:
                self._pin = (f"{secrets.randbelow(1_000_000):06d}", time.monotonic() + PIN_S, TRIES)
        elif what == "forget":
            self.d["tablets"] = [t for t in self.d["tablets"] if t["key"][:12] != tablet]
            self.save()
        elif what == "try":
            self.hands.ask_try()
        else:
            raise ValueError("no such button")

    def view(self) -> dict[str, Any]:
        pin = self._pin
        left = pin[1] - time.monotonic() if pin else 0
        return {"on": self.is_open, "problem": self.problem,
                "addresses": [f"{a}:{self.port}" for a in self._addresses()],
                "pin": pin[0] if pin and left > 0 else None, "pin_left": max(0, round(left)), "trying": self.hands.trying,
                "tablets": [{"id": t["key"][:12], "name": t["name"], "at": t["at"]} for t in self.d["tablets"]],
                "to_try": self.hands.untried()}

    def _addresses(self) -> list[str]:
        """Looked up every ten seconds at most: the screen asks five times a second."""
        if not self.is_open:
            return []
        if time.monotonic() - self._looked[0] > 10:
            self._looked = (time.monotonic(), addresses())
        return self._looked[1]

    # ------------------------------------------------------------------ who may come in

    def pair(self, pin: str, name: str) -> str | None:
        """A key for a new tablet, or None if the PIN is wrong or has gone."""
        with self._lock:
            if self._pin is None or time.monotonic() > self._pin[1]:
                return None
            right, ends, left = self._pin
            if not secrets.compare_digest(pin.encode(), right.encode()):
                self._pin = (right, ends, left - 1) if left > 1 else None
                return None
            self._pin = None
            key = secrets.token_urlsafe(32)
            name = " ".join(name.split())[:30] or "Tablet"
            self.d["tablets"] = [*self.d["tablets"], {"key": _hash(key), "name": name, "at": time.time()}][-8:]
            self.save()
        self.app.say(f"{name} can now work this app.")
        return key

    def knows(self, key: str) -> bool:
        h = _hash(key)
        return self.is_open and any(secrets.compare_digest(h, t["key"]) for t in self.d["tablets"])


def addresses() -> list[str]:
    """This PC's addresses on the home network, the likely one first. Nothing is sent."""
    out = []
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("10.255.255.255", 1))
            out.append(s.getsockname()[0])
    except OSError:
        pass
    try:
        out += [str(i[4][0]) for i in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET)]
    except OSError:
        pass
    return [a for a in dict.fromkeys(out) if not a.startswith("127.")]


class TabletHandler(Handler):
    way: Tablets
    timeout = 15  # a caller that goes quiet part way doesn't hold a thread

    def _address(self, text: str) -> ipaddress.IPv4Address | ipaddress.IPv6Address | None:
        try:
            return ipaddress.ip_address(text)
        except ValueError:
            return None

    def _outside(self) -> bool:
        """True, and answered, if this isn't someone on the home network calling by address."""
        who, host = self._address(self.client_address[0]), self.headers.get("Host") or ""
        origin = self.headers.get("Origin")
        if who and who.is_private and self._address(host.rsplit(":", 1)[0]) and (not origin or urlparse(origin).netloc == host):
            return False
        self._send(403, b"This only answers on the home network.", "text/plain")
        return True

    def _known(self) -> bool:
        key = (self.headers.get("Authorization") or "").removeprefix("Bearer ").strip()
        if not key:
            try:
                got = SimpleCookie(self.headers.get("Cookie") or "").get(COOKIE)
            except CookieError:
                got = None
            key = got.value if got else ""
        return bool(key) and self.way.knows(key)

    def _local(self) -> bool:
        """The app's own screen on the tablet: the same pages, once the tablet is known."""
        if self._outside():
            return False
        if self._known():
            return True
        self._json(401, {"error": "This tablet needs adding again: Auto Mix, Tablet, Add a tablet."})
        return False

    def _actions(self) -> dict[str, Any]:
        every = actions(self.app)
        return {k: every[k] for k in SCREEN}

    def _snapshot(self) -> dict[str, Any]:
        d = self.app.snapshot()  # no PIN, no noise from the tablet's speaker, no updating
        return d | {"tablet": None, "noise": d["noise"] | {"on": False}, "update": d["update"] | {"can_install": False}}

    def _going(self) -> bool:
        return self._known()

    def do_GET(self) -> None:
        path = self.path.split("?")[0]
        if path == "/tablet/hello":
            if not self._outside():
                self._json(200, {"app": "auto-mix", "name": "Auto Mix Live", "version": __version__, "pc": socket.gethostname(),
                                 "known": self._known()})
        elif path.startswith("/tablet/"):
            if not self._local():
                return
            hands = self.way.hands
            if path == "/tablet/state":
                self._json(200, hands.view())
            elif path == "/tablet/events":
                self._stream(hands.view, UPDATE_S)
            elif path == "/tablet/meters":
                self._stream(hands.meters, METERS_S)
            else:
                self._json(404, {"error": "No such page."})
        elif path == "/api/reduction":
            self._json(404, {"error": "No such page."})
        else:
            super().do_GET()

    def do_POST(self) -> None:
        if not self.path.startswith("/tablet/"):
            return super().do_POST()
        from ..core import Refused

        raw = self.rfile.read(min(int(self.headers.get("Content-Length") or 0), 4096))
        if self._outside():
            return
        if self.headers.get(HEADER) != "1":
            return self._json(403, {"error": "Not from the tablet."})
        try:
            body = json.loads(raw or b"{}")
            if self.path == "/tablet/pair":
                key = self.way.pair(str(body.get("pin", "")), str(body.get("name", "")))
                if key is None:
                    time.sleep(1.0)
                    return self._json(401, {"error": "That PIN is wrong or has run out. Get a new one on the PC."})
                return self._json(200, {"key": key})
            if not self._local():
                return
            name, app = self.path.removeprefix("/tablet/do/"), self.app
            if name in TABLET:
                self.way.hands.do(name, body)
            elif name in ("undo", "stop", "control"):
                self._actions()[name](body)
            else:
                return self._json(404, {"error": "No such button."})
        except (Refused, WriteRefused) as e:
            return self._json(409, {"error": str(e)})
        except (KeyError, TypeError, ValueError, AttributeError) as e:
            return self._json(400, {"error": f"Bad request: {e}"})
        except OSError as e:
            return self._json(409, {"error": f"The desk didn't answer: {e}"})
        self._json(200, {"ok": True, "undo": app._undo[-1][0] if app._undo else None})
