"""The Plugin Host's racks, seen from the desk: which channels go to the PA through plugins, and the way back if it stops.

Dry is the desk's normal state. A rack takes a channel off the desk by USB and sends it back on a spare channel (its return).
"Plugins" for a rack means the return is in Main and the channel's own strip is out of it. "Dry" is the other way round.

- The Plugin Host is watched on this PC, on its own screen's port, four times a second. Nothing is asked of it but what it
  already tells its own screen.
- A switch is one press (Glen, 28/12/2026). It writes `lr` on the channel and its return, and nothing else on the channel.
- While a rack is on, its return copies the channel's fader, mute and pan, so everything else in this app, the tablet and a
  hand on the desk keep working the channel's own strip.
- The safety net (Glen, 28/12/2026) is the one thing here that moves by itself: with Control on, a rack goes back to dry when
  the Plugin Host stops answering, loses its sound, or hears nothing of a channel that the desk can hear. It stays dry until
  someone presses Plugins again.
- Only for channels that reach the PA through Main alone. One that also feeds the sub or bass cab is left out for now.
- A rack fed from one of the desk's mixes (USB 41 to 56) is a master rack (Glen, 29/12/2026): the mix is a Subgroup that the
  band goes to in place of Main. "Plugins" takes the mix out of Main (`lr_assign`) and puts the return in; "Dry" puts the mix
  straight into Main. Its return is left as it is: nothing is copied to it.
"""

from __future__ import annotations

import json
import logging
import threading
import time
import urllib.request
from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING, Any

from .desk.link import WriteRefused
from .desk.scale import meter_db

if TYPE_CHECKING:
    from .core import AutoMix

log = logging.getLogger(__name__)

PORTS = range(8805, 8825)  # the Plugin Host's own screen: the first of these that's free
TICK_S = 0.1  # returns follow their channels this often
ASK_S = 0.25
ANSWER_S = 0.4
GONE_S = 1.5  # no answer for this long: it has stopped
LOOK_S = 2.0  # how often to look for it again
SILENT_S = 1.5
HEARD_DB = -45.0  # the desk hears the channel
LOUD_DB = -30.0  # loud enough that no gate in a rack would be shut
DEAD_DB = -80.0  # the Plugin Host's meter says nothing is there
DESK_METERS = 24  # the desk's meters only make sense up to here (docs/DESK.md)
TRIES = 8  # a return that won't take a value is left alone after this many
COPIED = ("volume", "mute", "pan")
MIX_USB = 40  # mix 1 goes to the PC on USB 41, mix 16 on 56 (the desk's own layout)
KEPT = ("id", "name", "ch", "back", "mix")
USB = 2 / 3  # what `inputsrc` reads for a channel whose input is USB (read off the real 24R, 29/12/2026); 0 is analogue

Fetch = Callable[[int, str], Any]


def _fetch(port: int, path: str) -> Any:
    """What the Plugin Host says, or None. Straight to this PC, never through a proxy."""
    try:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(f"http://127.0.0.1:{port}{path}", timeout=ANSWER_S) as r:
            return json.load(r)
    except (OSError, ValueError):
        return None


class Plugs:
    def __init__(self, app: AutoMix, folder: Path, *, ports: range = PORTS, fetch: Fetch = _fetch) -> None:
        self.app, self.path, self.ports, self.fetch = app, folder / "plugins.json", ports, fetch
        self.racks: list[dict[str, Any]] = []  # as the Plugin Host last had them, kept so they're known when it's gone
        self.at = 0  # its port, 0 while it hasn't been found
        self.version = ""
        self.sound = self.running = False
        self.fell: dict[str, dict[str, Any]] = {}  # rack id -> when and why the safety net put it back to dry
        self.meters: dict[str, list[float]] = {}
        self._seen = self._looked = 0.0
        self._rev: Any = None
        self._quiet: dict[str, float] = {}
        self._tries: dict[str, tuple[float, int]] = {}
        self._lock = threading.RLock()
        self._down = threading.Event()
        try:
            kept = json.loads(self.path.read_text("utf8"))["racks"]
            self.racks = [r | {"mix": r.get("mix", [])} for r in kept if self._good(r)]
        except FileNotFoundError:
            pass
        except (OSError, ValueError, TypeError, KeyError) as e:
            log.warning("the racks file couldn't be read: %s", e)

    @staticmethod
    def _good(r: Any) -> bool:
        return (isinstance(r, dict) and isinstance(r.get("id"), str) and isinstance(r.get("name"), str)
                and all(isinstance(r.get(k, []), list) and all(isinstance(c, int) for c in r.get(k, []))
                        for k in ("ch", "back", "mix")) and "ch" in r and "back" in r)

    def start(self) -> None:
        threading.Thread(target=self._watch, name="plugin-host", daemon=True).start()
        threading.Thread(target=self._run, name="plugins", daemon=True).start()

    def stop(self) -> None:
        self._down.set()

    def _watch(self) -> None:
        """Its own thread: looking for a Plugin Host that isn't there can take seconds, and the desk mustn't wait for it."""
        while not self._down.wait(ASK_S):
            try:
                self.ask(time.monotonic())
            except Exception:
                log.exception("asking the Plugin Host failed")

    def _run(self) -> None:
        while not self._down.wait(TICK_S):
            try:
                self.tick(time.monotonic())
            except Exception:
                log.exception("watching the racks failed")

    # ------------------------------------------------------------------ the Plugin Host

    def ask(self, now: float) -> None:
        """One look at the Plugin Host."""
        if not self.at:
            if now - self._looked < LOOK_S and self._looked:
                return
            self._looked = now
            for port in self.ports:
                state = self.fetch(port, "/api/state")
                if isinstance(state, dict) and state.get("host") is True:
                    self.at = port
                    self._take(state)
                    break
            else:
                return
        m = self.fetch(self.at, "/api/meters")
        if not isinstance(m, dict) or "sound" not in m:
            if now - self._seen > 5.0:  # closed, or opened again on another port
                self.at, self._rev = 0, None
            return
        with self._lock:
            self._seen = now
            self.sound, self.running = bool(m.get("sound")), bool(m.get("running"))
            strips = m.get("strips")
            self.meters = {k: [float(x) if isinstance(x, int | float) else -120.0 for x in v]
                           for k, v in strips.items() if isinstance(v, list)} if isinstance(strips, dict) else {}
        if m.get("rev") != self._rev:
            state = self.fetch(self.at, "/api/state")
            if isinstance(state, dict) and state.get("host") is True:
                self._take(state)

    def _take(self, state: dict[str, Any]) -> None:
        racks = []
        for x in state.get("inputs") or []:
            try:
                wide = 2 if x.get("stereo") else 1
                src, out = int(x["in"]), int(x["out"])
                usb = [src + 1 + i for i in range(wide)] if src >= 0 else []
                mix = [u - MIX_USB for u in usb] if usb and all(MIX_USB < u <= MIX_USB + 16 for u in usb) else []
                racks.append({"id": str(x["id"]), "name": str(x["name"]), "ch": [] if mix else usb, "mix": mix,
                              "back": [out + 1 + i for i in range(wide)] if out >= 0 else [],
                              "mute": bool(x.get("mute")), "fader": float(x.get("fader", 0.0)),
                              "faults": [str(p.get("name")) for p in x.get("plugins") or [] if p.get("fault")]})
            except (KeyError, TypeError, ValueError):
                continue
        with self._lock:
            changed = [{k: r[k] for k in KEPT} for r in racks] != [{k: r[k] for k in KEPT} for r in self.racks]
            self.racks, self._rev, self.version = racks, state.get("rev"), str(state.get("version", ""))
        if changed:
            try:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                tmp = self.path.with_suffix(".tmp")
                tmp.write_text(json.dumps({"racks": [{k: r[k] for k in KEPT} for r in racks]}), "utf8")
                tmp.replace(self.path)
            except OSError as e:
                log.warning("the racks file couldn't be saved: %s", e)

    def down(self, now: float | None = None) -> str:
        """Why the Plugin Host can't be carrying sound right now, or nothing."""
        now = time.monotonic() if now is None else now
        if not self._seen:
            return "the Plugin Host isn't open on this PC"
        if now - self._seen > GONE_S:
            return "the Plugin Host stopped answering"
        if not self.running:
            return "the Plugin Host's sound card stopped"
        if not self.sound:
            return "the Plugin Host's sound is off"
        return ""

    # ------------------------------------------------------------------ the desk

    def _rack(self, rack_id: str) -> dict[str, Any] | None:
        return next((r for r in self.racks if r["id"] == rack_id), None)

    @staticmethod
    def _src(r: dict[str, Any]) -> list[str]:
        """The switches that put this rack's own sound straight into Main: a channel's, or a mix's."""
        return [f"aux/ch{m}/lr_assign" for m in r["mix"]] or [f"line/ch{c}/lr" for c in r["ch"]]

    def problem(self, r: dict[str, Any]) -> str:
        """Why this rack can't be switched from here, or nothing."""
        s, link = self.app.settings, self.app.link
        if not (r["ch"] or r["mix"]) or not r["back"]:
            return "It has no way in or no way back set in the Plugin Host."
        if not all(1 <= c <= 32 for c in r["ch"] + r["back"]):
            return "It uses a channel the desk hasn't got."
        mine = {c for x in s.parts + s.extras for c in x.get("channels", [])} | {s.d["mic"]["channel"]}
        others = {c for o in self.racks if o is not r for c in o["ch"] + o["back"]}
        if any(c in mine or c in others or c in r["ch"] for c in r["back"]):
            return f"Channel {r['back'][0]} is in use on the desk, so it can't be a way back."
        if any(c in others for c in r["ch"]) or any(m in o["mix"] for o in self.racks if o is not r for m in r["mix"]):
            return "Another rack uses the same channel."
        for c in r["back"]:  # a return that's on a mic input would put that mic in the PA, not the plugins
            if f"line/ch{c}/inputsrc" in link.state and abs(link.get(f"line/ch{c}/inputsrc") - USB) > 0.1:
                return f"Channel {c}'s input isn't set to USB on the desk, so the plugins can't come back on it."
        for m in r["mix"]:
            if f"aux/ch{m}/lr_assign" not in link.state:
                return f"The desk doesn't say whether mix {m} is in Main."
            if f"aux/ch{m}/busmode" in link.state and not 0.25 < link.get(f"aux/ch{m}/busmode") < 0.75:
                return f"Mix {m} isn't set as a Subgroup on the desk."
            for c in r["back"]:
                if link.get(f"line/ch{c}/assign_aux{m}") > 0.5:
                    return f"Channel {c} feeds mix {m}, so the sound would go round and round. Take it out of that mix."
        if r["mix"]:
            return ""
        low = any(link.get(f"line/ch{c}/aux{m['mix']}") > 0.01 for c in r["ch"] for m in s.low_mixes)
        if low or any(p.get("sub_only") and set(p["channels"]) & set(r["ch"]) for p in s.parts):
            return "It also plays through the sub or bass cab. Those aren't switched from here yet."
        return ""

    def where(self, r: dict[str, Any]) -> str:
        """plugins | dry | both | none: what the desk has in Main for this rack."""
        link = self.app.link
        src = [link.get(k) > 0.5 for k in self._src(r)]
        back = [link.get(f"line/ch{c}/lr") > 0.5 for c in r["back"]]
        if any(src) and any(back):
            return "both"
        return "plugins" if back and all(back) else "dry" if src and all(src) else "none"

    def allowed(self, key: str) -> bool:
        with self._lock:
            for r in self.racks:
                if self.problem(r):
                    continue
                if key in self._src(r) or key in {f"line/ch{c}/lr" for c in r["back"]} or \
                        (not r["mix"] and key in {f"line/ch{c}/{k}" for c in r["back"] for k in COPIED}):
                    return True
        return False

    def _copies(self, r: dict[str, Any]) -> dict[str, float]:
        """What the return should hold: its channel's fader and mute, and its pan unless that's a pair's spread."""
        link = self.app.link
        out: dict[str, float] = {}
        if r["mix"]:
            return out
        single = len(r["ch"]) == 1 and link.get(f"line/ch{r['ch'][0]}/link") < 0.5
        for c, b in zip(r["ch"], r["back"], strict=False):
            for k in COPIED if single else COPIED[:2]:
                if f"line/ch{c}/{k}" in link.state:
                    out[f"line/ch{b}/{k}"] = round(link.get(f"line/ch{c}/{k}"), 5)
        return out

    @staticmethod
    def _rest(r: dict[str, Any]) -> dict[str, float]:
        """A return that's out of Main is left muted with its fader down, so it can't be put back in Main loud by mistake."""
        if r["mix"]:
            return {}
        return {f"line/ch{c}/{k}": v for c in r["back"] for k, v in (("mute", 1.0), ("volume", 0.0))}

    def _write(self, writes: dict[str, float]) -> None:
        for k, v in writes.items():
            self.app.link.write(k, v)

    def switch(self, rack_id: str, on: bool) -> None:
        """One press: this rack's channel goes through its plugins, or back to dry."""
        from .core import Refused
        app = self.app
        with app._lock, self._lock:
            app._ready()
            r = self._rack(rack_id)
            if r is None:
                raise Refused("The Plugin Host has no rack like that now.")
            if why := self.problem(r):
                raise Refused(f"{r['name']}: {why}")
            src = {k: 0.0 if on else 1.0 for k in self._src(r)}
            back = {f"line/ch{c}/lr": 1.0 if on else 0.0 for c in r["back"]}
            if on:
                if why := self.down():
                    raise Refused(f"Not yet: {why}.")
                if r["mute"] or r["fader"] < -60.0:
                    raise Refused(f"{r['name']} is muted or turned right down in the Plugin Host.")
                if self.where(r) == "plugins":
                    raise Refused(f"{r['name']} is already on its plugins.")
                steps = [self._copies(r), src, back]  # the return is set while it's still out of Main; quieter first
            else:
                if self.where(r) == "dry":
                    raise Refused(f"{r['name']} is already dry.")
                steps = [back, src, self._rest(r)]
            before = {k: round(app.link.get(k), 5) for step in steps for k in step}
            try:
                for step in steps:
                    self._write(step)
            except (WriteRefused, OSError) as e:
                log.warning("switching %s: %s", r["name"], e)
                raise Refused("The desk didn't take all of it. Check that channel on the desk.") from e
            self.fell.pop(rack_id, None)
            self._quiet.pop(rack_id, None)
            what = f"{r['name']} is on its plugins." if on else f"{r['name']} is dry."
            app._undo.append((what, {k: v for k, v in before.items() if abs(app.link.get(k) - v) > 1e-4}, None))
            app.say(what)

    def undo(self, old: dict[str, float]) -> bool:
        """Puts a switch back in one go, in the same order as a press. False if `old` isn't one of ours."""
        from .core import Refused
        link = self.app.link
        if not any(k.endswith(("/lr", "/lr_assign")) for k in old) or not all(self.allowed(k) for k in old):
            return False
        with self._lock:
            lrs = {k: v for k, v in old.items() if k.endswith(("/lr", "/lr_assign"))}
            rest = {k: v for k, v in old.items() if k not in lrs}
            backs = {f"line/ch{c}/lr" for r in self.racks for c in r["back"]}
            to_plugins = any(v > 0.5 for k, v in lrs.items() if k in backs)
            if to_plugins and (why := self.down()):
                raise Refused(f"Not yet: {why}.")
            up = {k: v for k, v in lrs.items() if v > 0.5}
            off = {k: v for k, v in lrs.items() if v <= 0.5}
            # to dry: the channel's own strip comes back first. To plugins: as a press does it.
            steps = [rest, off, up] if to_plugins else [up, off, rest]
            try:
                for step in steps:
                    self._write({k: v for k, v in step.items() if abs(link.get(k) - v) > 1e-4})
            except (WriteRefused, OSError) as e:
                log.warning("undoing a switch: %s", e)
                raise Refused("The desk didn't take all of it. Check that channel on the desk.") from e
            for r in self.racks:
                if any(k in lrs for k in self._src(r) + [f"line/ch{c}/lr" for c in r["back"]]):
                    self.fell.pop(r["id"], None)
                    self._quiet.pop(r["id"], None)
        return True

    def tick(self, now: float) -> None:
        """Ten times a second: returns follow their channels, and a rack that has lost its plugins goes back to dry."""
        app = self.app
        if not app.link.live or not app.link.state:
            return
        with self._lock:
            down = self.down(now)
            for r in self.racks:
                if self.problem(r) or self.where(r) != "plugins":
                    self._quiet.pop(r["id"], None)
                    continue
                why = down or self._silent(r, now)
                if why and app.control:
                    self._fall(r, why)
                elif app.control:
                    self._follow(r)

    def _silent(self, r: dict[str, Any], now: float) -> str:
        """The desk hears the channel and the Plugin Host doesn't, or nothing comes out of the rack."""
        raw = self.app.link.meter_level.get((0, 0), ())
        heard = max((meter_db(raw[c - 1]) for c in r["ch"] if c <= min(DESK_METERS, len(raw))), default=-120.0)
        m = self.meters.get(r["id"])
        lost = ""
        if m and len(m) >= 4:
            if r["mix"]:  # nothing here meters a mix, so go by what the Plugin Host itself is getting
                heard = max(m[0], m[1])
            if heard > HEARD_DB and max(m[0], m[1]) < DEAD_DB:
                lost = "the Plugin Host can't hear the desk"
            elif heard > LOUD_DB and max(m[2], m[3]) < DEAD_DB and not r["mute"] and r["fader"] > -60.0:
                lost = "nothing is coming out of its rack"
        if not lost:
            self._quiet.pop(r["id"], None)
            return ""
        since = self._quiet.setdefault(r["id"], now)
        return lost if now - since >= SILENT_S else ""

    def _fall(self, r: dict[str, Any], why: str) -> None:
        try:  # the channel's own strip first: the return has nothing in it anyway
            self._write({k: 1.0 for k in self._src(r)})
            self._write({f"line/ch{c}/lr": 0.0 for c in r["back"]})
            self._write(self._rest(r))
        except (WriteRefused, OSError) as e:
            log.warning("%s couldn't be put back to dry: %s", r["name"], e)
            return
        self._quiet.pop(r["id"], None)
        self.fell[r["id"]] = {"at": time.time(), "why": why}
        self.app.say(f"{r['name']} went back to dry: {why}.")

    def _follow(self, r: dict[str, Any]) -> None:
        link = self.app.link
        for k, v in self._copies(r).items():
            if abs(link.get(k, -1.0) - v) <= 1e-4:
                self._tries.pop(k, None)
                continue
            was, n = self._tries.get(k, (v, 0))
            n = n + 1 if abs(was - v) <= 1e-4 else 1
            self._tries[k] = (v, n)
            if n > TRIES:  # the desk won't take it: stop asking until the channel moves again
                continue
            try:
                link.write(k, v)
            except (WriteRefused, OSError) as e:
                log.debug("%s: %s", k, e)

    # ------------------------------------------------------------------ what the screen sees

    def view(self) -> dict[str, Any]:
        app, known = self.app, bool(self.app.link.state)
        with self._lock:
            down = self.down()
            racks, stuck = [], []
            for r in self.racks:
                where = self.where(r) if known else ""
                problem = self.problem(r) if known else ""
                if where == "plugins" and not problem and (down or not app.control):
                    stuck.append(r["name"])
                racks.append({"id": r["id"], "name": r["name"], "from": r["ch"], "mix": r["mix"], "back": r["back"],
                              "where": where, "problem": problem, "faults": r.get("faults", []), "fell": self.fell.get(r["id"])})
            on = [r["name"] for r in racks if r["where"] == "plugins"]
            alarm = ""
            if stuck and down:
                alarm = (f"{' and '.join(stuck)} only reach the PA through the Plugin Host, and {down}. "
                         "Turn Control on, or put them back in Main on the desk.")
            elif stuck:
                alarm = "Control is off, so the safety net for the plugins isn't watching."
            return {"found": bool(self._seen), "down": down, "version": self.version, "racks": racks, "on": on,
                    "armed": bool(on) and app.control and app.link.live and not stuck, "alarm": alarm}
