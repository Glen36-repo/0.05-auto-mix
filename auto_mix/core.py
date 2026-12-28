"""What the app does: reads the mix against the targets and, when allowed, changes the desk.

Rules kept here:
- starts View only. Nothing is written to the desk until Control is turned on, and STOP turns it off again.
- PA and preset changes are a plan first: shown to the user, then applied when confirmed.
- things that go quiet are written before faders move, and faders before anything turns on.
- a fader someone moves by hand is let go at once.
- every change can be undone; after a change the desk is read back on a second connection and compared.
- the automatic soundcheck asks once, then moves faders by itself, 6 dB either way at most. STOP ends it.
- after a soundcheck nothing moves by itself.
"""

from __future__ import annotations

import copy
import logging
import queue
import re
import secrets
import threading
import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from . import speakers
from .analyse import analyse
from .desk.link import DeskLink
from .desk.scale import OFF_DB, fader_db, fader_raw, meter_db
from .levels import Levels, power, to_db
from .match import SIDE_DB
from .plugs import Plugs
from .settings import PAS, TARGET_MAX, TARGET_MIN, Settings, SettingsError
from .soundcheck import DOWN_DB, Echoes, Monitor, Overall, Part, Send, Soundcheck
from .tune import parse_mic_file
from .tuner import Tuner
from .update import Updater
from .web.tablet import Tablets

log = logging.getLogger(__name__)

GLIDE_S = 4.0
GLIDE_HZ = 10
LEARN_S = 10.0  # seconds of real playing before a part's level is trusted
PLAN_S = 60.0  # a plan not confirmed in this time is dropped
ON_TARGET_DB = 1.0
MAIN = "main/ch1/volume"
TONIGHT_S = 18 * 3600
HISTORY_S = 300  # what Analyse looks back over


class Refused(Exception):
    """Not done, and why. Shown to the user as is."""


@dataclass
class Plan:
    title: str
    lines: list[str] = field(default_factory=list)  # what will change
    warnings: list[str] = field(default_factory=list)
    off: dict[str, float] = field(default_factory=dict)
    faders: dict[str, float] = field(default_factory=dict)
    pans: dict[str, float] = field(default_factory=dict)  # these glide with the faders
    on: dict[str, float] = field(default_factory=dict)
    done: str = ""
    go: str = ""  # what the yes button says
    then: Callable[[], None] = lambda: None  # settings change that goes with it, once the desk accepted
    token: str = field(default_factory=lambda: secrets.token_hex(8))
    made: float = field(default_factory=time.monotonic)

    @property
    def writes(self) -> dict[str, float]:
        return self.off | self.faders | self.pans | self.on


def db_text(db: float) -> str:
    if db <= OFF_DB + 0.5:
        return "Off"
    return "0.0 dB" if abs(db) < 0.05 else f"{db:+.1f} dB".replace("-", "\u2212")


def pan_text(raw: float) -> str:
    """0 is hard left, 1 hard right: L 100, C, R 40."""
    n = round((raw - 0.5) * 200)
    return "C" if n == 0 else f"{'L' if n < 0 else 'R'} {abs(n)}"


class AutoMix:
    def __init__(self, folder: Path, client_id: str, *, host: str | None = None, port: int = 53000,
                 glide_s: float = GLIDE_S) -> None:
        self.settings = Settings(folder)
        self.levels = Levels()
        desk = self.settings.d["desk"]
        self.link = DeskLink(client_id, host=host or desk["host"], port=port, model=desk["model"], serial=desk["serial"],
                             allowed=self.allowed,
                             by_hand=lambda key: self.hands.may_write(key), on_levels=self._meters, on_fader=self._fader_moved)
        self.glide_s = glide_s
        self.control = False
        self.busy = ""
        self.message = self.settings.problem or "View only. Nothing on the desk will change until you turn Control on."
        self.events: deque[tuple[float, str]] = deque(maxlen=200)
        self._plan: Plan | None = None
        # what it was, the desk before, and the settings before (None: a hand on the tablet, which changes no settings)
        self._undo: deque[tuple[str, dict[str, float], dict[str, Any] | None]] = deque(maxlen=60)
        self._lock = threading.RLock()
        self._cancel = threading.Event()
        self._gliding: tuple[set[str], Echoes] = (set(), Echoes())
        self._let_go: set[str] = set()
        self._line: float | None = None
        self._pa = "own"
        self.check: Soundcheck | None = None
        self._check_before: tuple[dict[str, float], dict[str, Any]] | None = None
        self._mon_keys: set[str] = set()  # monitor sends a soundcheck was given to set, and may be undone
        self.analysis: dict[str, Any] | None = None
        # the screen that asked plays it. band: 0 is all of them, else one third-octave band in Hz
        self.noise: dict[str, Any] = {"on": False, "side": "both", "page": "", "band": 0, "n": 0}
        self.speakers: dict[str, Any] | None = None
        self._frames: queue.Queue[tuple[Any, ...]] = queue.Queue(maxsize=400)
        self._history: deque[tuple[float, dict[str, float]]] = deque()
        self._mic: deque[tuple[float, float]] = deque(maxlen=200)  # time, raw input dB
        self._n = 0
        self._live: deque[tuple[float, dict[int, float], dict[tuple[int, int], tuple[int, ...]]]] = deque(maxlen=8)
        self._down = threading.Event()
        self.tap: list[tuple[float, float, dict[int, float]]] | None = None  # while measuring: time, mic, PC music levels
        self.tuner = Tuner(self)
        self.updater = Updater(folder, self.update_blocked)
        self.tablets = Tablets(self, folder)
        self.hands = self.tablets.hands
        self.plugs = Plugs(self, folder)

    def start(self) -> None:
        threading.Thread(target=self._listen, name="listener", daemon=True).start()
        self.link.start()
        self.tablets.start()
        self.plugs.start()

    def stop_app(self) -> None:
        self._down.set()
        self._cancel.set()
        self.plugs.stop()
        self.tablets.close()
        self.link.stop()

    def say(self, text: str) -> None:
        self.message = text
        self.events.append((time.time(), text))
        log.info("%s", text)

    # ------------------------------------------------------------------ what may be written

    def allowed(self, key: str) -> bool:
        s = self.settings
        ok = {f"line/ch{c}/{k}" for p in s.parts for c in p["channels"] for k in ("volume", "mute")}
        ok |= {f"line/ch{c}/lr" for p in s.parts if p.get("sub_only") for c in p["channels"]}
        ok |= {f"line/ch{c}/mute" for x in s.extras for c in x.get("channels", [])}
        ok |= {f"fxreturn/ch{r}/mute" for x in s.extras for r in x.get("fxreturns", [])}
        ok |= {f"line/ch{c}/assign_aux{m['mix']}" for x in s.parts + s.extras for c in x.get("channels", []) for m in s.low_mixes}
        ok |= {f"aux/ch{m['mix']}/{k}" for m in s.low_mixes for k in ("mute", "volume")} | {MAIN}
        # what feeds the sub and bass cab from a part that only plays through them
        ok |= {f"line/ch{c}/aux{m['mix']}" for p in s.parts if p.get("sub_only") for c in p["channels"] for m in s.low_mixes}
        ok |= {f"line/ch{c}/lr" for c in self._noise_channels()}  # speaker check
        ok |= {k for p in s.parts if (k := self._pan_key(p))}  # only when a preset is put on the desk, or undone
        return (key in ok or key in self._mon_keys or self.tuner.may_write(key) or self.hands.may_write(key)
                or self.plugs.allowed(key))

    def _noise_channels(self) -> list[int]:
        return next((x.get("channels", []) for x in self.settings.extras if x["id"] == self.settings.d["noise_from"]), [])

    def _fader_keys(self, part: dict[str, Any], pa: str) -> list[str]:
        """Every fader that moves the part on this PA, together."""
        if self._level_key(part, pa).endswith("/volume"):
            return [f"line/ch{c}/volume" for c in part["channels"]]
        return [f"line/ch{c}/aux{m['mix']}" for c in part["channels"] for m in self.settings.low_mixes
                if self.link.get(f"line/ch{c}/aux{m['mix']}") > 0.01] or [self._level_key(part, pa)]

    def _pan_key(self, part: dict[str, Any]) -> str | None:
        """The part's pan in Main. None for a linked pair: there it's the spread, and it's left alone."""
        ch = part["channels"]
        return f"line/ch{ch[0]}/pan" if len(ch) == 1 and self.link.get(f"line/ch{ch[0]}/link") < 0.5 else None

    def _pans_now(self) -> dict[str, float]:
        return {k: round(self.link.get(k), 5) for p in self.settings.parts if (k := self._pan_key(p)) and k in self.link.state}

    def _masters(self, pa: str) -> list[str]:
        """What sets the overall level: Main, and on our own PA the sub and bass cab with it."""
        return [MAIN] + ([f"aux/ch{m['mix']}/volume" for m in self.settings.low_mixes] if pa == "own" else [])

    # ------------------------------------------------------------------ reading the desk

    def desk_pa(self) -> str | None:
        """Which PA the desk is set up for, or None if it matches neither."""
        in_main = {self.link.get(f"line/ch{c}/lr") > 0.5 for p in self.settings.parts if p.get("sub_only") for c in p["channels"]}
        muted = {self.link.get(f"aux/ch{m['mix']}/mute") > 0.5 for m in self.settings.low_mixes}
        if in_main <= {False} and muted <= {False}:
            return "own"
        if in_main <= {True} and muted <= {True}:
            return "house"
        return None

    @property
    def pa(self) -> str:
        """The PA whose targets are in use: what the desk is set to, or the last one it matched."""
        if self.link.state:
            self._pa = self.desk_pa() or self._pa
        return self._pa

    def _low_sends(self, item: dict[str, Any]) -> list[str]:
        """The item's switches into the sub and bass cab mixes, only where it is actually sent there."""
        return [f"line/ch{c}/assign_aux{m['mix']}" for c in item.get("channels", []) for m in self.settings.low_mixes
                if self.link.get(f"line/ch{c}/aux{m['mix']}") > 0.01]

    @staticmethod
    def _is_fader(key: str) -> bool:
        return key.endswith("/volume") or key.rsplit("/", 1)[1].startswith(("aux", "FX"))

    def _mute_keys(self, item: dict[str, Any]) -> list[str]:
        return ([f"line/ch{c}/mute" for c in item.get("channels", [])]
                + [f"fxreturn/ch{r}/mute" for r in item.get("fxreturns", [])])

    def _db(self, key: str) -> float:
        return fader_db(self.link.get(key))

    def desk_muted(self, item: dict[str, Any]) -> bool:
        return all(self.link.get(k) > 0.5 for k in self._mute_keys(item))

    def _leaks(self, item: dict[str, Any]) -> bool:
        """Muted in Main but still going to a sub or bass cab that is on."""
        return self.desk_muted(item) and any(
            self.link.get(k) > 0.5 and self.link.get(f"aux/ch{k.rsplit('aux', 1)[1]}/mute") < 0.5 for k in self._low_sends(item))

    def _level_key(self, part: dict[str, Any], pa: str) -> str:
        """The fader that sets how loud the part is on this PA."""
        ch = part["channels"][0]
        if part.get("sub_only") and pa == "own":
            mix = self.settings.low_mixes[0]["mix"]
            if self.link.get(f"aux/ch{mix}/auxpremode") < 0.01:  # Pre1: the channel fader does nothing in the sub
                return f"line/ch{ch}/aux{mix}"
        return f"line/ch{ch}/volume"

    def _measure(self, pa: str) -> tuple[dict[str, tuple[float | None, float]], float | None]:
        """Each part's level in the mix (after its fader) with seconds heard, and the band's 0 line.

        0 is the band's loudness without vocals when every part is on its target."""
        out: dict[str, tuple[float | None, float]] = {}
        instruments, playing = 0, list[tuple[float, float]]()
        for p in self.settings.parts:
            avg, secs = self.levels.average(p["channels"], p["kind"] == "vox")
            fader = fader_db(self.link.get(self._level_key(p, pa)))
            out[p["id"]] = (None if avg is None or fader <= OFF_DB else avg + fader, secs)
            if p["kind"] == "vox" or self.desk_muted(p):
                continue
            instruments += 1
            level = out[p["id"]][0]
            if level is not None and secs >= 3.0:
                playing.append((level, self.settings.target(p, pa)))
        # only while most of the band plays, so 0 doesn't jump when someone stops
        if len(playing) >= max(2, instruments // 2 + instruments % 2):
            # set against the same parts' targets, so it's right whoever is playing
            self._line = to_db(sum(power(x) for x, _ in playing) / sum(power(t) for _, t in playing))
        return out, self._line

    def signal(self) -> bool:
        return any(self.levels.playing(p["channels"]) and not self.desk_muted(p)
                   and not (p["kind"] == "vox" and self.levels.hissing(p["channels"][0], -120.0)) for p in self.settings.parts)

    def _hissing(self, part: dict[str, Any]) -> bool:
        return part["kind"] == "vox" and self.levels.hissing(part["channels"][0])

    # ------------------------------------------------------------------ monitor mixes

    def monitor_mixes(self) -> list[dict[str, Any]]:
        """Every mix on the desk that isn't the sub or bass cab and has some of the band in it. A stereo pair is one."""
        low, out = {m["mix"] for m in self.settings.low_mixes}, list[dict[str, Any]]()
        for a in range(1, 17):
            name = " ".join(str(self.link.state.get(f"aux/ch{a}/username") or "").split())
            if a in low or f"aux/ch{a}/username" not in self.link.state:
                continue
            pair = out[-1] if out and a % 2 == 0 and out[-1]["auxes"] == [a - 1] else None
            if pair and (name == pair["name"] or self.link.get(f"aux/ch{a}/link") > 0.5):
                pair["auxes"].append(a)
                continue
            out.append({"id": str(a), "name": name or f"Mix {a}", "auxes": [a],
                        # Pre1 is straight off the preamp. The others hear the desk's processing or fader too
                        "pre1": self.link.get(f"aux/ch{a}/auxpremode") < 0.01})
        return [m for m in out if any(self._send_keys(p, m) for p in self.settings.parts)]

    def _send_keys(self, part: dict[str, Any], mix: dict[str, Any]) -> list[str]:
        """The part's sends into a monitor, only where it's turned up and switched on there."""
        return [f"line/ch{c}/aux{a}" for c in part["channels"] for a in mix["auxes"]
                if self._db(f"line/ch{c}/aux{a}") > DOWN_DB and self.link.get(f"line/ch{c}/assign_aux{a}", 1.0) > 0.5]

    def _learn_monitors(self, old: dict[str, Any]) -> tuple[dict[str, Any], list[str]]:
        """(what to save, names). A part that isn't playing keeps what was heard before, if its send hasn't moved."""
        new, names = dict(old), []
        heard = {}
        for p in self.settings.parts:
            vocal = p["kind"] == "vox"
            if self.levels.average(p["channels"], vocal)[1] >= LEARN_S:
                heard[p["id"]] = self.levels.preamp(p["channels"], vocal)
        for m in self.monitor_mixes():
            if not m["pre1"]:
                continue
            was = old.get(m["id"], {})
            before = was.get("sends", {}) if was.get("name") == m["name"] else {}
            sends = {}
            for p in self.settings.parts:
                keys = self._send_keys(p, m)
                if not keys:
                    continue
                db, level, b = round(self._db(keys[0]), 1), heard.get(p["id"]), before.get(p["id"])
                if level is None and b and min(abs(b["send"] - db), abs(b["was"] - db)) < 0.15:
                    sends[p["id"]] = b
                else:
                    sends[p["id"]] = {"send": db, "was": db, "level": None if level is None else round(level, 1)}
            new[m["id"]] = {"name": m["name"], "at": time.time(), "sends": sends}
            names.append(m["name"])
        return new, names

    def _check_monitors(self, playing: set[str]) -> tuple[list[Monitor], list[str]]:
        """What a soundcheck will set in the monitors, and what to say about the ones it won't."""
        saved, out, why = self.settings.preset["monitors"], [], []
        for m in self.monitor_mixes():
            got = saved.get(m["id"])
            if not m["pre1"]:
                why.append(f"{m['name']} isn't set to Pre 1 on the desk, so it's left alone.")
            elif got and got["name"] != m["name"]:
                why.append(f"{m['name']} was called {got['name']} when you learned it, so it's left alone. Learn it again.")
            elif got:
                sends = [Send(p["id"], {k: self._db(k) for k in keys}, x["send"], x["level"]) for p in self.settings.parts
                         if p["id"] in playing and (x := got["sends"].get(p["id"])) and x["level"] is not None
                         and (keys := self._send_keys(p, m))]
                if sends:
                    out.append(Monitor(m["id"], m["name"], sends))
        return out, why

    # ------------------------------------------------------------------ what Learn saved, touched up by hand

    def touch_up(self, what: str, part_id: str, to: float | None, mix: str = "") -> None:
        """Change one thing Learn saved. `to` None: back to what was learned. The desk doesn't move."""
        with self._lock:
            self._idle()
            part, preset, pa = self._part(part_id), self.settings.preset, self.pa
            learned = preset["learned"].get(pa)
            if to is not None and not -100 <= to <= 100:
                raise Refused("That's out of range.")
            name, where = part["name"], f"{preset['name']}, {PAS[pa]}"
            if what == "send":
                x = preset["monitors"].get(mix, {}).get("sends", {}).get(part_id)
                if x is None:
                    raise Refused(f"{name} hasn't been learned in that monitor.")
                x["send"] = x["was"] if to is None else round(max(DOWN_DB + 1, min(6.0, to)), 1)
                name, where = f"{name} in {preset['monitors'][mix]['name']}", preset["name"]
                text = db_text(x["send"])
            elif learned is None:
                raise Refused(f"Nothing has been learned for {where} yet.")
            elif what == "target":
                was = learned.get("targets", {}).get(part_id)
                if to is None and was is None:
                    raise Refused(f"{name} wasn't heard when you learned this.")
                value = round(max(TARGET_MIN, min(TARGET_MAX, float(was if to is None else to))) * 2) / 2
                preset["targets"][pa][part_id] = value
                text = "target " + db_text(value)
            elif what in ("fader", "pan"):
                pan = self._pan_key(part)
                keys = [pan] if what == "pan" else self._fader_keys(part, pa)
                saved = learned["faders"] if what == "fader" else learned.get("pans", {})
                keys = [k for k in keys if k in saved]
                if not keys:
                    raise Refused(f"{name} has no {what} saved here.")
                was = learned.setdefault("was", {})
                for k in keys:
                    was.setdefault(k, saved[k])
                    if to is None:
                        saved[k] = was[k]
                    elif what == "pan":
                        saved[k] = round(max(0.0, min(1.0, 0.5 + to / 200)), 5)
                    else:
                        saved[k] = round(fader_raw(max(OFF_DB, min(10.0, to))), 5)
                text = f"pan {pan_text(saved[keys[0]])}" if what == "pan" else f"fader {db_text(fader_db(saved[keys[0]]))}"
            else:
                raise Refused("No such button.")
            self.settings.save()
            tonight = what in ("fader", "pan") and self._tonight(preset, pa)
            note = " Tonight's soundcheck still comes back first." if tonight else ""
            self.say(f"{name}: {text} in {where}. The desk hasn't moved.{note}")

    def forget_monitor(self, mix: str) -> None:
        with self._lock:
            self._idle()
            got = self.settings.preset["monitors"].pop(mix, None)
            if got is None:
                raise Refused("That monitor hasn't been learned.")
            self.settings.save()
            self.say(f"Forgot {got['name']} in {self.settings.preset['name']}. "
                     "A soundcheck leaves it alone until you learn it again.")

    def _learned_view(self, pa: str, known: bool) -> dict[str, Any]:
        """Everything Learn saved for the preset in use, next to what it was before any touching up."""
        preset = self.settings.preset
        learned = preset["learned"].get(pa)
        was = (learned or {}).get("was", {})
        rows = []
        for p in self.settings.parts if learned else []:
            key, pan = self._fader_keys(p, pa)[0], self._pan_key(p)
            fader, side = learned["faders"].get(key), learned.get("pans", {}).get(pan)
            rows.append({
                "id": p["id"], "heard": p["id"] in learned.get("heard", []), "muted": p["id"] in preset["mutes"],
                "target": self.settings.target(p, pa), "target_was": learned.get("targets", {}).get(p["id"]),
                "fader": None if fader is None else round(fader_db(fader), 1),
                "fader_was": None if fader is None else round(fader_db(was.get(key, fader)), 1),
                "pan": None if side is None else round((side - 0.5) * 200),
                "pan_was": None if side is None else round((was.get(pan, side) - 0.5) * 200)})
        desk = {m["id"]: m for m in self.monitor_mixes()} if known else {}
        mixes = []
        for i in sorted(set(desk) | set(preset["monitors"]), key=int):
            got, m = preset["monitors"].get(i), desk.get(i)
            now = {p["id"]: round(self._db(k[0]), 1) for p in self.settings.parts if m and (k := self._send_keys(p, m))}
            mixes.append({"id": i, "name": m["name"] if m else got["name"] if got else "", "at": got["at"] if got else None,
                          "pre1": m is None or m["pre1"], "now": now,
                          "sends": {k: {"send": v["send"], "was": v["was"], "heard": v["level"] is not None}
                                    for k, v in got["sends"].items()} if got else {}})
        return {"at": learned["at"] if learned else None, "rows": rows, "monitors": mixes}

    # ------------------------------------------------------------------ settings only: nothing moves

    def set_target(self, part_id: str, db: float) -> None:
        with self._lock:
            part = self._part(part_id)
            db = round(max(TARGET_MIN, min(TARGET_MAX, float(db))) * 2) / 2
            self.settings.preset["targets"][self.pa][part["id"]] = db
            self.settings.save()
            where = f"{self.settings.preset['name']}, {PAS[self.pa]}"
            self.say(f"{part['name']} target is {db_text(db)} in {where}. The desk hasn't moved.")

    def save_as(self, name: str) -> None:
        with self._lock:
            try:
                self.settings.save_as(name)
            except SettingsError as e:
                raise Refused(f"Not saved: {e}.") from e
            self.say(f"Saved as {self.settings.preset['name']}.")

    # ------------------------------------------------------------------ control

    def set_control(self, on: bool) -> None:
        with self._lock:
            if on and not self.link.live:
                raise Refused("The desk isn't connected.")
            self.control = bool(on)
            self._plan = None
            self.say("Control on. The app can now move the desk." if on else "View only. The desk won't be changed.")

    def stop(self) -> None:
        self._cancel.set()
        with self._lock:
            was = self.busy
            self.control, self._plan = False, None
            self.noise["on"] = False
            if self.check and self.check.state == "running":
                self.check.stop()
                self._check_over()
                was = "soundcheck"
            self.say("Stopped. Every fader stays where it is. Control is off." if was else "Stopped. Control is off.")

    def _idle(self) -> None:
        if self.busy:
            raise Refused(f"Still busy: {self.busy}.")
        if self.check and self.check.state == "running":
            raise Refused("The soundcheck is running. Lock it or press STOP first.")

    def update_blocked(self) -> str:
        """Why the app can't close for an update now."""
        try:
            self._idle()
        except Refused as e:
            return str(e)
        return "Control is on. Set it to View only first." if self.control or self.noise["on"] else ""

    def _ready(self) -> None:
        if not self.link.live:
            raise Refused("The desk isn't connected.")
        self._idle()
        if not self.control:
            raise Refused("View only. Turn Control on first.")

    # ------------------------------------------------------------------ plans

    def _part(self, part_id: str) -> dict[str, Any]:
        for p in self.settings.parts:
            if p["id"] == part_id:
                return p
        raise Refused(f"No part called {part_id}.")

    def _add_mute(self, plan: Plan, item: dict[str, Any], mute: bool) -> None:
        keys, sends = self._mute_keys(item), self._low_sends(item)
        want = {k: float(mute) for k in keys} | {k: float(not mute) for k in sends}
        change = {k: v for k, v in want.items() if (self.link.get(k) > 0.5) != (v > 0.5)}
        if change:
            (plan.off if mute else plan.on).update(change)
            plan.lines.append(f"{item['name']}: {'mute' if mute else 'on'}")

    def _add_mix(self, plan: Plan, preset: dict[str, Any], pa: str) -> None:
        """The preset's mutes, and the faders it was learned with on this PA."""
        for item in self.settings.parts + self.settings.extras:
            self._add_mute(plan, item, item["id"] in preset["mutes"])
        tonight = self._tonight(preset, pa)
        saved = tonight or preset["learned"].get(pa)
        if not saved:
            plan.warnings.append(f"{preset['name']} has no mix saved for {PAS[pa]} yet, so only mutes change. "
                                 "Faders and pans stay.")
            return
        for p in self.settings.parts:
            if p["id"] in preset["mutes"]:
                continue
            keys = [f"line/ch{c}/volume" for c in p["channels"]]
            keys += [k for k in self._fader_keys(p, pa) if k not in keys]
            for key in keys:
                want, now = saved["faders"].get(key), self.link.get(key)
                if want is None or abs(want - now) < 0.003:
                    continue
                plan.faders[key] = want
                if key == self._level_key(p, pa):
                    plan.lines.append(f"{p['name']}: {db_text(fader_db(now))} to {db_text(fader_db(want))}")
        for p in self.settings.parts:
            pan = self._pan_key(p)
            side = saved.get("pans", {}).get(pan)
            if pan is None or side is None or p["id"] in preset["mutes"] or abs(side - self.link.get(pan)) < 0.003:
                continue
            plan.pans[pan] = side
            plan.lines.append(f"{p['name']} pan: {pan_text(self.link.get(pan))} to {pan_text(side)}")
        if "pans" not in saved:
            plan.warnings.append(f"{preset['name']} was saved before pans were kept, so pans stay. "
                                 "Set them on the desk, then Learn.")
        names = {MAIN: "Main"} | {f"aux/ch{m['mix']}/volume": m["name"] for m in self.settings.low_mixes}
        for key in self._masters(pa):
            want = saved["faders"].get(key)
            if want is None or abs(fader_db(want) - self._db(key)) < 0.3:
                continue
            then, now_db = db_text(fader_db(want)), db_text(self._db(key))
            if tonight:
                plan.faders[key] = want
                plan.lines.append(f"{names[key]}: {now_db} to {then}")
                if key == MAIN and fader_db(want) > self._db(key):
                    plan.warnings.append(f"Louder: Main goes up {fader_db(want) - self._db(key):.1f} dB.")
            else:  # learned somewhere else: how loud that room was says nothing about this one
                plan.warnings.append(f"{names[key]} was at {then} when you learned this, now {now_db}. "
                                     "It stays: the soundcheck sets the overall level.")
        if not tonight:
            plan.warnings.append(f"{preset['name']} hasn't been soundchecked tonight.")

    @staticmethod
    def _tonight(preset: dict[str, Any], pa: str) -> dict[str, Any] | None:
        t = preset["tonight"].get(pa)
        return t if t and 0 <= time.time() - t["at"] < TONIGHT_S else None

    def _watched(self) -> dict[str, str]:
        """Saved with a mix besides the channel faders: Main, the sub and cab masters and what feeds them."""
        out = {MAIN: "Main"}
        for m in self.settings.low_mixes:
            out[f"aux/ch{m['mix']}/volume"] = m["name"]
            for p in self.settings.parts:
                for c in p["channels"][:1]:
                    if self.link.get(f"line/ch{c}/aux{m['mix']}") > 0.01:
                        out[f"line/ch{c}/aux{m['mix']}"] = f"{p['name']} to {m['name']}"
        return out

    def _offer(self, plan: Plan) -> None:
        if self.signal() and plan.writes:
            plan.warnings.insert(0, "Someone is playing right now. You will hear this change.")
        if self.link.get("global/auxmutemode") > 0.01 and any(k.endswith("/mute") and k.startswith("line/") for k in plan.writes):
            plan.warnings.insert(0, "The desk is set so a mute in Main can also mute the monitors.")
        self._plan = plan

    def ask_pa(self, pa: str) -> None:
        with self._lock:
            if pa not in PAS:
                raise Refused("Pick 0.05 FOH or House FOH.")
            self._ready()
            if self.desk_pa() == pa:
                self.say(f"The desk is already set for {PAS[pa]}.")
                return
            own = pa == "own"

            def changed() -> None:
                self._pa, self._line = pa, None

            plan = Plan(f"Change to {PAS[pa]}?", then=changed,
                        done=f"{PAS[pa]} is set. Pick the preset to load its mix for this PA.")
            for p in self.settings.parts:
                if not p.get("sub_only"):
                    continue
                for c in p["channels"]:
                    if (self.link.get(f"line/ch{c}/lr") > 0.5) == own:
                        (plan.off if own else plan.on)[f"line/ch{c}/lr"] = float(not own)
                plan.lines.append(f"{p['name']} {'out of' if own else 'into'} Main")
                if not own and self._db(f"line/ch{p['channels'][0]}/volume") < -60:
                    plan.warnings.append(f"The {p['name']} fader is all the way down: silent in Main until you bring it up.")
            for m in self.settings.low_mixes:
                key = f"aux/ch{m['mix']}/mute"
                if (self.link.get(key) > 0.5) == own:
                    (plan.on if own else plan.off)[key] = float(not own)
                master = db_text(self._db(f"aux/ch{m['mix']}/volume"))
                plan.lines.append(f"{m['name']} on, master at {master}" if own else f"{m['name']} muted")
            self._offer(plan)

    def ask_preset(self, preset_id: str) -> None:
        """Look at a preset (View only) or plan putting it on the desk (Control on)."""
        with self._lock:
            preset = self.settings.d["presets"].get(preset_id)
            if preset is None:
                raise Refused("No such preset.")

            def choose() -> None:
                self.settings.d["active"] = preset_id
                self.settings.save()

            if not self.control or not self.link.live:
                choose()
                self.say(f"Looking at {preset['name']}. The desk hasn't changed.")
                return
            self._ready()
            plan = Plan(f"Put {preset['name']} on the desk?", done=f"{preset['name']} is on the desk.", then=choose)
            self._add_mix(plan, preset, self.pa)
            if not plan.writes:
                choose()
                self.say(" ".join([f"{preset['name']}: the desk already matches.", *plan.warnings]))
                return
            self._offer(plan)

    def flip_mute(self, item_id: str) -> None:
        """One tap: saved in the preset, and done on the desk too when Control is on."""
        with self._lock:
            try:
                item = self.settings.item(item_id)
            except KeyError:
                raise Refused(f"No part called {item_id}.") from None
            preset = self.settings.preset
            mute = item_id not in preset["mutes"]
            before = copy.deepcopy(self.settings.d)

            def save() -> None:
                preset["mutes"] = [m for m in preset["mutes"] if m != item_id] + ([item_id] if mute else [])
                self.settings.save()

            word = "muted" if mute else "on"
            if not self.control or not self.link.live:
                save()
                self.say(f"{item['name']} is {word} in {preset['name']}. The desk hasn't changed.")
                return
            self._ready()
            plan = Plan("", done=f"{item['name']} is {word}.", then=save)
            self._add_mute(plan, item, mute)
            self._apply(plan, before)

    def _faders_now(self) -> dict[str, float]:
        keys = [f"line/ch{c}/volume" for p in self.settings.parts for c in p["channels"]] + list(self._watched())
        return {k: round(self.link.get(k), 5) for k in keys}

    def ask_learn(self) -> None:
        """Plan saving the mix as it is now into the active preset. Moves nothing."""
        with self._lock:
            if not self.link.live:
                raise Refused("The desk isn't connected.")
            pa, preset = self.desk_pa(), self.settings.preset
            if pa is None:
                raise Refused("The desk isn't set for 0.05 FOH or House FOH. Pick one first, then Learn.")
            measured, _ = self._measure(pa)
            # a new target is against everyone heard, added up
            band = [lv for p in self.settings.parts if p["kind"] != "vox" and not self.desk_muted(p)
                    for lv, secs in [measured[p["id"]]] if lv is not None and secs >= LEARN_S]
            line = to_db(sum(power(x) for x in band)) if band else None
            targets, missing = {}, []
            for p in self.settings.parts:
                level, secs = measured[p["id"]]
                if self.desk_muted(p):
                    continue
                if line is None or level is None or secs < LEARN_S:
                    missing.append(p["name"])
                else:
                    targets[p["id"]] = round(max(TARGET_MIN, min(TARGET_MAX, level - line)) * 2) / 2
            pans: dict[str | None, float] = {k: v for k, v in self._pans_now().items()}
            learned = {"at": time.time(), "faders": self._faders_now(), "pans": pans, "heard": sorted(targets),
                       "targets": dict(targets)}
            monitors, mixes = self._learn_monitors(preset["monitors"])
            mutes = [x["id"] for x in self.settings.parts + self.settings.extras if self.desk_muted(x)]
            plan = Plan(f"Save this mix as {preset['name']}, {PAS[pa]}?",
                        done=f"Learned {preset['name']} for {PAS[pa]}. It's all on the Learned screen.")
            plan.lines.append(f"Faders and mutes as they are now ({len(mutes)} muted)")
            sides = [f"{p['name']} {pan_text(v)}" for p in self.settings.parts
                     if (v := pans.get(self._pan_key(p))) is not None and pan_text(v) != "C"]
            plan.lines.append("Pans: " + ", ".join([*sides, "the rest in the centre"] if sides else ["all in the centre"]))
            names = {p["id"]: p["name"] for p in self.settings.parts}
            plan.lines += [f"{names[i]}: target {db_text(t)}" for i, t in targets.items()]
            if mixes:
                plan.lines.append(f"Monitors: {', '.join(mixes)}")
            if missing:
                plan.warnings.append(f"Not heard for {LEARN_S:.0f} seconds: {', '.join(missing)}. Their targets stay.")
            if preset["learned"].get(pa):
                when = time.strftime("%d/%m/%Y %H:%M", time.localtime(preset["learned"][pa]["at"]))
                plan.warnings.append(f"This replaces the mix learned {when}.")

            def save() -> None:
                preset["targets"][pa].update(targets)
                preset["learned"][pa] = learned
                preset["mutes"] = mutes
                preset["monitors"] = monitors
                self.settings.save()

            plan.then = save
            self._plan = plan

    def confirm(self, token: str) -> None:
        with self._lock:
            plan = self._plan
            if plan is None or plan.token != token or time.monotonic() - plan.made > PLAN_S:
                self._plan = None
                raise Refused("That question has gone. Ask again.")
            self._plan = None
            before = copy.deepcopy(self.settings.d)
            if not plan.writes:
                plan.then()
                self.say(plan.done)
                return
            self._ready()
            self._apply(plan, before)

    def cancel(self) -> None:
        with self._lock:
            self._plan = None

    def undo(self) -> None:
        with self._lock:
            if not self._undo:
                raise Refused("Nothing to undo.")
            # works with Control off too, e.g. straight after STOP: it only puts back what this app changed
            if not self.link.live:
                raise Refused("The desk isn't connected.")
            self._idle()
            what, old, settings = self._undo[-1]
            plan = Plan("", done=f"Undone: {what.split('. ')[0].rstrip('.')}.")
            if self.plugs.undo(old):  # a rack's switch goes back at once: a fade would leave the channel out of Main
                self._undo.pop()
                self.say(plan.done)
                return
            self._undo.pop()

            def back() -> None:
                if settings is None:
                    return
                # what was saved since isn't part of the change: a venue's GEQs and the mic stay
                self.settings.d = settings | {k: self.settings.d[k] for k in ("tunes", "mic", "match_usual", "speakers_usual")}
                self.settings.save()
                if any(k.startswith("geq/") for k in old):
                    self.tuner.undone()

            plan.then = back
            for k, v in old.items():
                now = self.link.get(k)
                if abs(now - v) < 1e-4:
                    continue
                if self._is_fader(k):
                    plan.faders[k] = v
                elif k.endswith("/pan"):
                    plan.pans[k] = v
                else:
                    quieter = v > 0.5 if k.endswith("/mute") else v < now if k.startswith("geq/") else v < 0.5
                    (plan.off if quieter else plan.on)[k] = v
            self._apply(plan, None)

    # ------------------------------------------------------------------ listening

    def _meters(self, t: float, after: dict[int, float], raw: dict[int, float]) -> None:
        """From the link's thread, 20 times a second. Hands over and gets out of the way."""
        self.levels.add(t, after, raw)
        self._live.append((t, after, self.link.meter_level))
        if self.tap is not None:
            mic = self.settings.d["mic"]["channel"]
            self.tap.append((t, raw.get(mic, -120.0), {c: after.get(c, -120.0) for c in self._noise_channels()}))
        try:
            self._frames.put_nowait(("levels", t, after, raw))
        except queue.Full:
            pass

    def _listen(self) -> None:
        while not self._down.is_set():
            try:
                what, *rest = self._frames.get(timeout=0.5)
            except queue.Empty:
                continue
            try:
                with self._lock:
                    if what == "hand":
                        if self.check and self.check.state == "running":
                            self.check.fader_moved(*rest)
                    else:
                        self._heard(*rest)
            except ConnectionError:
                pass  # the link is down: the soundcheck waits for the meters to come back
            except Exception:
                log.exception("listening failed")
                if self.check and self.check.state == "running":
                    self.check.stop("Something went wrong in the app. Every fader stays where it is.")
                    self._check_over()

    def _heard(self, t: float, after: dict[int, float], raw: dict[int, float]) -> None:
        self._n += 1
        if self._n % 2 == 0:
            self._history.append((t, {p["id"]: to_db(sum(power(after.get(c, -120.0)) for c in p["channels"]))
                                      for p in self.settings.parts}))
            while self._history and self._history[0][0] < t - HISTORY_S:
                self._history.popleft()
        ch = self.settings.d["mic"]["channel"]
        if ch:
            self._mic.append((t, raw.get(ch, -120.0)))
        c = self.check
        if c is None or c.state != "running":
            return
        offset = self.settings.d["mic"]["offset"]
        writes = c.frame(t, after, raw.get(ch, -120.0) + offset if ch and offset is not None else None, raw)
        for key, v in writes:
            self.link.write(key, v)
        if c.state != "running":
            self._check_over()

    def meters(self) -> dict[str, Any]:
        """Live levels for the screen, dBFS: the loudest of the last moment, so no hit is missed between updates.

        Parts: after the channel's processing, before its fader. Main, sub and bass cab: what goes out, after the fader.
        """
        now = time.monotonic()
        recent = [f for f in list(self._live) if now - f[0] < 0.15] or [f for f in list(self._live)[-1:] if now - f[0] < 0.5]

        def top(vals: list[float]) -> float | None:
            return round(max(vals), 1) if vals else None

        def bus(row: tuple[int, int], index: slice) -> list[float]:
            return [meter_db(v) for _, _, rows in recent for v in rows.get(row, ())[index]]

        low: dict[str, float | None] = {}
        for m in self.settings.low_mixes:
            level = top(bus((4, 5), slice(m["mix"] - 1, m["mix"])))
            muted = self.link.get(f"aux/ch{m['mix']}/mute") > 0.5
            low[m["id"]] = None if level is None or muted else round(level + self._db(f"aux/ch{m['mix']}/volume"), 1)
        parts = {p["id"]: top([a.get(c, -120.0) for _, a, _ in recent for c in p["channels"]]) for p in self.settings.parts}
        return {"parts": parts, "main": top(bus((7, 0), slice(None))), "low": low}

    # ------------------------------------------------------------------ the FOH mic

    def mic_level(self, seconds: float = 1.0) -> float | None:
        """dB in the room if calibrated, averaged."""
        offset = self.settings.d["mic"]["offset"]
        raw = self._mic_raw(seconds)
        return None if raw is None or offset is None else raw + offset

    def _mic_raw(self, seconds: float) -> float | None:
        now = time.monotonic()
        vals = [v for t, v in list(self._mic) if now - t <= seconds]
        return speakers.average(vals) if vals else None

    def mic_problem(self) -> str:
        """Why the mic can't be used, or nothing. An open measuring mic would feed back."""
        m, get = self.settings.d["mic"], self.link.get
        if m["channel"] is None:
            return "No FOH mic chosen."
        pre = f"line/ch{m['channel']}/"
        if get(pre + "lr") > 0.5 and get(pre + "mute") < 0.5 and get(pre + "volume") > 0.01:
            return "The FOH mic is open in Main and could feed back. Mute it or pull its fader down."
        mixes = [a for a in range(1, 33) if get(f"{pre}aux{a}") > 0.01 and get(f"{pre}assign_aux{a}") > 0.5]
        if mixes:
            names = [str(self.link.state.get(f"aux/ch{a}/username") or f"mix {a}") for a in mixes]
            return f"The FOH mic is turned up in {', '.join(names)}. Turn it down there first."
        if m["offset"] is None:
            return "The FOH mic isn't calibrated."
        if m["gain"] is not None and abs(get(pre + "preampgain") - m["gain"]) > 0.002:
            return "The FOH mic's gain has changed. Calibrate it again."
        return ""

    def set_mic(self, channel: int | None) -> None:
        with self._lock:
            self._idle()
            old = self.settings.d["mic"]
            self.settings.d["mic"] = {"channel": channel, "offset": None, "gain": None, "at": None, "cal": old.get("cal")}
            try:
                self.settings.save()
            except SettingsError as e:
                self.settings.d["mic"] = old
                raise Refused(f"Not changed: {e}.") from e
            self._mic.clear()
            self.say(f"The FOH mic is on channel {channel}. Now calibrate it." if channel else "No FOH mic.")

    def calibrate(self, reading: float) -> None:
        """`reading`: what a sound level meter next to the mic says right now."""
        with self._lock:
            self._idle()
            m = self.settings.d["mic"]
            raw = self._mic_raw(5.0)
            if m["channel"] is None or raw is None:
                raise Refused("Choose the FOH mic's channel first.")
            if not 60 <= reading <= 115:
                raise Refused("Type what the sound level meter reads, between 60 and 115 dB.")
            if raw < -65:
                raise Refused("The mic is too quiet. Play music or noise at gig level, and check its gain and 48V.")
            if raw > -3:
                raise Refused("The mic is overloading. Turn its gain down, then try again.")
            gain = self.link.get(f"line/ch{m['channel']}/preampgain")
            m |= {"offset": round(reading - raw, 2), "gain": gain, "at": time.time()}
            self.settings.save()
            self.say(f"FOH mic calibrated to {reading:.0f} dB.")

    def set_level(self, level: float, ceiling: float) -> None:
        with self._lock:
            pr, pa = self.settings.preset, self.pa
            level, ceiling = float(round(level)), float(round(ceiling))
            if not 60 <= level <= ceiling <= 110:
                raise Refused("The level has to be 60 dB or more, and no higher than the ceiling. The ceiling goes up to 110 dB.")
            pr["level"][pa], pr["ceiling"] = level, ceiling
            other = "house" if pa == "own" else "own"
            pr["level"][other] = min(pr["level"][other], ceiling)
            self.settings.save()
            self.say(f"{pr['name']}: {level:.0f} dB at the mic, never louder than {ceiling:.0f}. The desk hasn't moved.")

    # ------------------------------------------------------------------ soundcheck

    def ask_soundcheck(self, mode: str, monitors: bool = True) -> None:
        with self._lock:
            if mode not in ("fly", "steps"):
                raise Refused("Pick On the fly or Step by step.")
            self._ready()
            pa, preset = self.desk_pa(), self.settings.preset
            if pa is None:
                raise Refused("The desk isn't set for 0.05 FOH or House FOH. Pick one first.")
            plan = Plan(f"Start the soundcheck: {preset['name']}, {PAS[pa]}?", go="Start", done="Soundcheck running.",
                        then=lambda: self._start_check(mode, pa, monitors))
            for item in self.settings.parts + self.settings.extras:
                self._add_mute(plan, item, item["id"] in preset["mutes"])
            plan.lines.append("Faders move by themselves, up to 6 dB either way from where they are now")
            if monitors:
                mixes, why = self._check_monitors({p["id"] for p in self.settings.parts} - set(preset["mutes"]))
                plan.warnings += why
                if mixes:
                    plan.lines.append(f"Then the monitors: {', '.join(m.name for m in mixes)}. Back to what you learned, 6 dB "
                                      "either way at most, and a singer's mic only 3 dB up")
                else:
                    plan.warnings.append(f"No monitors to set: none have been learned in {preset['name']}. Get them right once "
                                         "with everyone playing, then press Learn.")
            problem = self._level_problem(pa)
            if problem:
                plan.warnings.append(f"It won't set the overall level. {problem}")
            else:
                plan.lines.append(f"At the end the FOH level goes to {preset['level'][pa]:.0f} dB at the mic")
            down = [p["name"] for p in self.settings.parts if p["id"] not in preset["mutes"]
                    and self._db(self._level_key(p, pa)) <= DOWN_DB]
            if down:
                plan.warnings.append(f"Fader all the way down: {', '.join(down)}. Bring it up on the desk, or it gets skipped.")
            if pa == "own" and self.link.get(f"aux/ch{self.settings.low_mixes[0]['mix']}/auxpremode") < 0.01:
                plan.warnings.append("The sub is still Pre1, so moving DRUMS doesn't change the drums in the sub.")
            plan.warnings.append("Only for soundcheck. Don't run it during a set.")
            self._offer(plan)

    def _level_problem(self, pa: str) -> str:
        problem = self.mic_problem()
        if not problem and any(self._db(k) <= DOWN_DB for k in self._masters(pa)):
            problem = "Main, the sub or the bass cab is all the way down."
        if not problem and self.link.get("main/ch1/mute") > 0.5:
            problem = "Main is muted."
        return problem

    def _start_check(self, mode: str, pa: str, monitors: bool) -> None:
        preset, s = self.settings.preset, self.settings
        self._check_before = (dict(self.link.state), copy.deepcopy(s.d))
        parts = [Part(p["id"], p["name"], p["kind"], p["channels"], {k: self._db(k) for k in self._fader_keys(p, pa)})
                 for p in s.parts if p["id"] not in preset["mutes"]]
        overall = None if self._level_problem(pa) else Overall(
            preset["level"][pa], preset["ceiling"], {k: self._db(k) for k in self._masters(pa)})
        mixes = self._check_monitors({p.id for p in parts})[0] if monitors else []
        self._mon_keys |= {k for m in mixes for x in m.sends for k in x.faders}
        self.check = Soundcheck(parts, lambda i: s.target(s.item(i), pa), mode, overall, mixes)

    def soundcheck_do(self, what: str, part: str = "", mode: str = "", step: int = 0) -> None:
        with self._lock:
            c = self.check
            if c is None or c.state != "running":
                raise Refused("The soundcheck isn't running.")
            try:
                if what == "skip":
                    c.skip(part)
                elif what == "redo":
                    c.redo(part)
                elif what == "skip_step":
                    c.skip_step()
                elif what == "redo_step":
                    c.redo_step()
                elif what == "go_to":
                    c.go_to(step)
                elif what == "mode" and mode in ("fly", "steps"):
                    c.set_mode(mode)
                elif what == "lock":
                    c.lock()
                    self._check_over()
                else:
                    raise Refused("No such button.")
            except KeyError:
                raise Refused(f"No part called {part}.") from None
            except ValueError as e:
                raise Refused(str(e)) from e

    def _check_over(self) -> None:
        """Locked or stopped: keep what's needed to undo it, and tonight's mix if it finished."""
        c = self.check
        if c is None or self._check_before is None:
            return
        state, settings = self._check_before
        self._check_before = None
        faders = {k: v + p.offset for p in c.parts for k, v in p.faders.items()}
        if c.overall:
            faders |= {k: v + c.overall.offset for k, v in c.overall.faders.items()}
        faders |= {k: v + x.offset for m in c.monitors for x in m.sends for k, v in x.faders.items()}
        # the desk may still be repeating earlier moves back, so go by what was sent
        self.link.state.update({k: fader_raw(v) for k, v in faders.items() if abs(fader_db(self.link.get(k)) - v) > 0.01})
        moved = {k: float(state[k]) for k in faders if abs(self.link.get(k) - float(state.get(k, 0.0))) > 0.001}
        if moved:
            self._undo.append(("Soundcheck", moved, settings))
        if c.state != "locked":
            self.control = False
            self.say((c.reason or "Soundcheck stopped.") + " Control is off.")
            return
        pa = self.pa
        self.settings.preset["tonight"][pa] = {"at": time.time(), "faders": self._faders_now(), "pans": self._pans_now(),
                                               "level": c.overall.now if c.overall else None}
        self.settings.save()
        short = [p.name for p in c.active if p.short]
        note = f" {', '.join(short)} reached the 6 dB limit: check the gain." if short else ""
        left = [p.name for p in c.active if not p.done]
        note += f" Not set: {', '.join(left)}." if left else ""
        if c.overall and c.overall.note:
            note += f" FOH level: {c.overall.note}."
        done = [m for m in c.monitors if m.state == "set"]
        note += f" Monitors set: {', '.join(m.name for m in done)}." if done else ""
        limit = [m.name for m in done if any(x.short for x in m.sends)]
        note += f" Something reached its limit in {', '.join(limit)}: see the Soundcheck screen." if limit else ""
        self.say(f"Locked. {self.settings.preset['name']} is soundchecked for {PAS[pa]}.{note}")
        sent = {k: fader_raw(v) for k, v in faders.items() if k in moved}
        if sent:
            threading.Thread(target=self._check_locked, args=(sent,), daemon=True).start()

    def _check_locked(self, sent: dict[str, float]) -> None:
        try:
            wrong = self._check(sent)
        except OSError:
            return
        if wrong:
            self.say(f"Locked, but the desk doesn't match on {', '.join(wrong[:4])}. Check the desk.")

    # ------------------------------------------------------------------ analyse

    def run_analyse(self) -> None:
        with self._lock:
            if not self.link.live:
                raise Refused("The desk isn't connected.")
            pa = self.pa
            parts = [{"id": p["id"], "name": p["name"], "kind": p["kind"], "target": self.settings.target(p, pa),
                      "fader": self._db(self._level_key(p, pa)), "muted": self.desk_muted(p),
                      "pan": self.link.state.get(f"line/ch{p['channels'][0]}/pan") if len(p["channels"]) == 1 else None}
                     for p in self.settings.parts]
            h = self._history
            a = analyse([f for _, f in h], parts, (h[-1][0] - h[0][0]) / (len(h) - 1) if len(h) > 1 else 0.1)
            kept = self.settings.preset["kept"]
            a["finds"] = [f for f in a["finds"] if f["moves"] or abs(f["value"] - kept.get(f"{pa}:{f['id']}", 1e9)) >= 1.5]
            self.analysis = a | {"at": time.time(), "pa": pa, "preset": self.settings.active}
            if a["enough"]:
                self.say(f"Listened to {a['seconds']} seconds of the band. {len(a['finds'])} to check.")
            else:
                self.say("Not enough playing yet. Play a song, then press Analyse.")

    def ask_fixes(self, fix: list[str], keep: list[str]) -> None:
        with self._lock:
            a = self.analysis
            if a is None or a["pa"] != self.pa or a["preset"] != self.settings.active:
                raise Refused("The preset or PA has changed since. Analyse again.")
            finds = {f["id"]: f for f in a["finds"]}
            if not set(fix + keep) <= set(finds) or set(fix) & set(keep) or not all(finds[i]["moves"] for i in fix):
                raise Refused("Those findings have gone. Analyse again.")
            pa, preset = a["pa"], self.settings.preset
            plan = Plan("Apply the fixes?" if fix else "Keep these?", done="Fixes applied." if fix else "Kept.")
            for i in fix:
                for pid, move in finds[i]["moves"].items():
                    part = self._part(pid)
                    for key in self._fader_keys(part, pa):
                        now = self._db(key)
                        plan.faders[key] = fader_raw(min(now + move, 6.0 if now < 6.0 else now))
                    main_key = self._level_key(part, pa)
                    was, will = db_text(self._db(main_key)), db_text(fader_db(plan.faders[main_key]))
                    plan.lines.append(f"{part['name']}: {was} to {will}")
            targets, notes = dict[str, float](), dict[str, float]()
            for i in keep:
                if finds[i]["now"]:
                    targets |= {pid: round(max(TARGET_MIN, min(TARGET_MAX, v)) * 2) / 2 for pid, v in finds[i]["now"].items()}
                else:
                    notes[f"{pa}:{i}"] = finds[i]["value"]
            plan.lines += [f"{self._part(i)['name']}: target becomes {db_text(t)}" for i, t in targets.items()]
            plan.lines += [f"Won't mention again: {finds[i]['title']}" for i in keep if not finds[i]["now"]]

            def save() -> None:
                preset["targets"][pa].update(targets)
                preset["kept"].update(notes)
                self.analysis = None
                self.settings.save()

            plan.then = save
            if plan.writes:
                self._ready()
            self._offer(plan)

    # ------------------------------------------------------------------ speaker check

    def ask_speakers(self, page: str) -> None:
        with self._lock:
            self._ready()
            if self.desk_pa() != "own":
                raise Refused("The speaker check is for our own PA. Set 0.05 FOH first.")
            problem = self.mic_problem()
            if problem and "calibrated" not in problem and "gain has changed" not in problem:
                raise Refused(problem)
            if self.link.get("main/ch1/mute") > 0.5:
                raise Refused("Main is muted.")
            chans = self._noise_channels()
            if not chans or self._db(f"line/ch{chans[0]}/volume") <= DOWN_DB:
                raise Refused("The PC music fader is all the way down.")
            if self.signal():
                raise Refused("Someone is playing. The speaker check needs a quiet room.")
            plan = Plan("Start the speaker check?", go="Start", done="Speaker check running. Quiet please.")
            plan.lines = ["About 20 seconds of noise, one speaker at a time", "PC music goes back to how it was afterwards"]
            if mixes := self.noise_goes_to():
                plan.warnings.append(f"The noise also goes to: {', '.join(mixes)}. In-ears out first.")
            plan.then = lambda: self._start_speakers(page)
            self._plan = plan

    def noise_goes_to(self) -> list[str]:
        """Monitor mixes the PC's sound is turned up in."""
        chans = self._noise_channels()
        mixes = [a for a in range(1, 33) if a not in {m["mix"] for m in self.settings.low_mixes}
                 and any(self.link.get(f"line/ch{c}/aux{a}") > 0.01 and self.link.get(f"line/ch{c}/assign_aux{a}") > 0.5
                         for c in chans)]
        return [str(self.link.state.get(f"aux/ch{a}/username") or f"mix {a}") for a in mixes]

    def tune_do(self, what: str, **a: Any) -> None:
        t = self.tuner
        with self._lock:
            if what == "measure":
                t.ask_measure(list(a["speakers"]), str(a["page"]))
            elif what == "apply":
                t.ask_apply()
            elif what == "match":
                t.ask_match()
            elif what == "usual":
                t.save_usual()
            elif what == "cross":
                t.ask_cross(str(a["page"]))
            elif what == "again":
                self._idle()
                t.clear()
                self.say("Start again: place 1. The GEQs haven't changed.")
            elif what == "save":
                t.save(str(a["name"]))
            elif what == "load":
                t.ask_load(str(a["name"]))
            elif what == "forget":
                t.forget(str(a["name"]))
            elif what == "mic_file":
                self._idle()
                self.settings.d["mic"]["cal"] = parse_mic_file(str(a["text"])) if a["text"] else None
                self.settings.save()
                self.say("Mic calibration file loaded." if a["text"] else "Mic calibration file removed.")
            else:
                raise Refused("No such button.")

    def _start_speakers(self, page: str) -> None:
        self._cancel.clear()
        self.busy = "speaker check"
        self.speakers = {"at": time.time(), "results": [], "running": "Listening to the quiet room", "note": "", "gap": ""}
        threading.Thread(target=self._speaker_work, args=(page,), name="speakers", daemon=True).start()

    def _speaker_work(self, page: str) -> None:
        chans, s = self._noise_channels(), self.speakers or {}
        outs = speakers.outputs(chans, self.settings.low_mixes)
        switches = sorted({k for o in outs for k in o["on"]})
        mutes = [f"line/ch{c}/mute" for c in chans]
        before = {k: self.link.get(k) for k in switches + mutes}
        ceiling, measured = self.settings.preset["ceiling"], dict[str, float]()

        def wait(sec: float) -> bool:
            """False when stopped, or when it gets too loud."""
            end = time.monotonic() + sec
            while time.monotonic() < end:
                loud = self.mic_level(0.5)
                if loud is not None and loud > ceiling:
                    s["note"] = f"Stopped: louder than {ceiling:.0f} dB at the mic."
                    return False
                if self._cancel.wait(0.05):
                    s["note"] = "Stopped."
                    return False
            return True

        finished = False
        try:
            for k in switches:
                self.link.write(k, 0.0)
            for k in mutes:
                self.link.write(k, 0.0)
            ok = wait(2.0)
            room = self._mic_raw(1.5) or -120.0
            for o in outs if ok else []:
                row = {"id": o["id"], "name": o["name"], "level": None, "state": "", "note": ""}
                if o["sends"] and all(self.link.get(k) <= 0.01 for k in o["sends"]):
                    row |= {"state": "skipped",
                            "note": f"PC music isn't turned up in {o['name']}. Turn that send up once to check it."}
                    s["results"].append(row)
                    continue
                s["running"] = o["name"]
                for k in o["on"]:
                    self.link.write(k, 1.0)
                self.noise = {"on": True, "side": o["side"], "page": page, "band": 0, "n": self.noise["n"] + 1}
                ok = wait(3.5)
                level = self._mic_raw(2.0) or -120.0
                desk_hears = any(self.levels.playing([c]) for c in chans)
                self.noise = self.noise | {"on": False}
                ok = ok and wait(0.7)
                for k in o["on"]:
                    self.link.write(k, 0.0)
                if not ok:
                    break
                if level - room < speakers.HEARD_DB:
                    row |= {"state": "not heard", "note": "Check its power, cable and amp." if desk_hears
                            else "No noise reached the desk on PC music. Is the PC's sound going to the desk?"}
                else:
                    measured[o["id"]] = level
                    row |= {"state": "ok", "level": round(level, 1)}
                s["results"].append(row)
            finished = bool(ok)
        except (OSError, ValueError) as e:
            log.exception("speaker check failed")
            s["note"] = f"Lost the desk part way: {e}. Check PC music on the desk."
        finally:
            self.noise = self.noise | {"on": False}
            time.sleep(0.3)  # let the noise die before anything opens
            s["note"] = self.put_back(before) or s["note"]
            diff = speakers.compare(measured, self.settings.d["speakers_usual"])
            for row in s["results"]:
                d = diff.get(row["id"])
                if row["state"] == "ok" and d is not None and abs(d) >= speakers.ODD_DB:
                    row |= {"state": "odd", "note": f"{abs(d):.0f} dB {'louder' if d > 0 else 'quieter'} than usual"}
            gap = measured["left"] - measured["right"] if {"left", "right"} <= set(measured) else 0.0
            if finished and {"left", "right"} <= set(measured):
                quiet = "Left" if gap < 0 else "Right"
                s["gap"] = f"{quiet} top is {abs(gap):.1f} dB quieter than the other." if abs(gap) >= 0.3 else "Tops are level."
                if abs(gap) >= SIDE_DB:
                    s["note"] = s["note"] or s["gap"] + " Is the mic in the middle?"
            s |= {"running": "", "measured": measured if finished else {}}
            self.busy = ""
            self.say(s["note"] or "Speaker check finished.")

    def speakers_usual(self) -> None:
        with self._lock:
            m = (self.speakers or {}).get("measured")
            if not m or not {"left", "right"} <= set(m):
                raise Refused("Finish a speaker check first, with both tops heard.")
            self.settings.d["speakers_usual"] = dict(m)
            self.settings.save()
            self.say("Saved as how the speakers usually sound.")

    # ------------------------------------------------------------------ doing it

    def _apply(self, plan: Plan, before: dict[str, Any] | None) -> None:
        """Runs in its own thread. `before`: settings to put back on Undo (None when this is an undo)."""
        old = {k: self.link.get(k) for k in plan.writes}
        others = self._other_pans(self.link.state, plan.pans)
        for k in plan.writes:
            if not self.allowed(k):
                raise Refused(f"Refused: {k} is not something this app may change.")
        self._cancel.clear()
        self.hands.settle()
        self.busy = plan.done or "changing the desk"
        threading.Thread(target=self._work, args=(plan, old, before, others), name="desk-change", daemon=True).start()

    @staticmethod
    def _other_pans(state: dict[str, Any], pans: dict[str, float]) -> dict[str, float]:
        """Every other pan on the channels about to be panned, such as theirs in a stereo monitor mix."""
        channels = tuple(k.removesuffix("pan") for k in pans)
        return {k: float(v) for k, v in state.items() if channels and k.startswith(channels) and k not in pans
                and re.search(r"/aux[^/]*pan", k) and isinstance(v, int | float)}

    def _monitors_followed(self, plan: Plan, old: dict[str, float], others: dict[str, float]) -> str:
        """If the desk turned monitor pans along with ours, put ours back. Returns what to say, or nothing."""
        if not plan.pans or not others:
            return ""
        real = self.link.fetch_state()
        if not any(abs(float(real.get(k, v)) - v) > 0.003 for k, v in others.items()):
            return ""
        for k in plan.pans:
            self.link.write(k, old[k])
        time.sleep(0.3)
        real = self.link.fetch_state()
        still = [k for k, v in others.items() if abs(float(real.get(k, v)) - v) > 0.003]
        log.warning("monitor pans followed Main's: %s", still or "all back")
        return " Pans were put back: on this desk they turn the monitors' pans too." + (
            " Check the stereo monitor mixes, some pans there didn't come back." if still else "")

    def _work(self, plan: Plan, old: dict[str, float], before: dict[str, Any] | None, others: dict[str, float]) -> None:
        sent: dict[str, float] = {}
        try:
            if before is not None and plan.writes:
                self._undo.append((plan.done, old, before))
            pace = 0.01 if len(plan.writes) > 20 else 0.0  # a whole GEQ is a lot at once
            for k, v in plan.off.items():
                self.link.write(k, v)
                sent[k] = v
                time.sleep(pace)
            held = self._glide(plan.faders | plan.pans)
            sent |= {k: v for k, v in (plan.faders | plan.pans).items() if k not in held}
            if self._cancel.is_set():
                return
            for k, v in plan.on.items():
                if self._cancel.is_set():
                    return
                self.link.write(k, v)
                sent[k] = v
                time.sleep(pace)
            with self._lock:
                plan.then()
            wrong = self._check(sent)
            followed = self._monitors_followed(plan, old, others)
            note = f" {len(held)} fader(s) moved by hand were left alone." if held else ""
            note += followed
            if wrong:
                which = ", ".join(wrong[:4])
                self.say(f"The desk didn't take {len(wrong)} of {len(sent)} changes: {which}. Check the desk.{note}")
            else:
                self.say(plan.done + note)
        except (OSError, ValueError) as e:
            log.exception("change failed")
            self.control = False
            self.say(f"Lost the desk part way: {e}. Control is off. Check the desk before playing.")
        finally:
            self._gliding = (set(), Echoes())
            self.busy = ""

    def _glide(self, faders: dict[str, float]) -> set[str]:
        """Move faders together. Returns those let go because someone moved them."""
        if not faders:
            return set()
        start = {k: self.link.get(k) for k in faders}
        self._let_go = set()
        echoes = Echoes()
        self._gliding = (set(faders), echoes)
        steps = max(1, round(self.glide_s * GLIDE_HZ))
        for n in range(1, steps + 1):
            for k, end in faders.items():
                if self._cancel.is_set():
                    return set(faders)
                if k in self._let_go:
                    continue
                v = start[k] + (end - start[k]) * n / steps
                echoes.sent(time.monotonic(), k, start[k], v)
                self.link.write(k, v)
            if self._cancel.wait(self.glide_s / steps):
                return set(faders)
        return set(self._let_go)

    def _fader_moved(self, key: str, raw: float) -> None:
        """Called by the link for every fader move, ours included (the desk repeats them back)."""
        if self.check:
            try:
                self._frames.put_nowait(("hand", key, raw))
            except queue.Full:
                pass
        keys, echoes = self._gliding
        if key in keys and not echoes.ours(time.monotonic(), key, raw) and not self.hands.ours(key, raw):
            self._let_go.add(key)

    def _check(self, sent: dict[str, float]) -> list[str]:
        """Read the desk again on a second connection and compare."""
        if not sent:
            return []
        time.sleep(0.3)
        real = self.link.fetch_state()
        return [k for k, v in sent.items() if abs(float(real.get(k, -1)) - v) > 0.003]

    def put_back(self, before: dict[str, float]) -> str:
        """After noise: everything as it was, proved by reading the desk. Returns what to tell the user if it isn't."""
        try:
            wrong = list(before)
            for _ in range(2):
                for k in wrong:
                    self.link.write(k, before[k])
                wrong = self._check({k: before[k] for k in wrong})
                if not wrong:
                    return ""
            log.warning("not put back: %s", wrong)
            return "The desk didn't take everything back. Check the mutes and PC music on the desk."
        except (OSError, ValueError):
            log.exception("could not put everything back")
            return "Lost the desk part way. The band or PC music may still be muted on the desk: check it."

    # ------------------------------------------------------------------ what the screen and Claude see

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            s, link = self.settings, self.link
            known = bool(link.state)
            pa = self.pa
            measured, line = self._measure(pa) if known else ({}, None)
            preset = s.preset
            learned, tonight = preset["learned"].get(pa), self._tonight(preset, pa)
            parts = []
            for p in s.parts:
                level, secs = measured.get(p["id"], (None, 0.0))
                muted, target = known and self.desk_muted(p), s.target(p, pa)
                now = None if level is None or line is None or muted else round(level - line, 1)
                want_mute = p["id"] in preset["mutes"]
                if not known:
                    status = "no desk"
                elif muted != want_mute:
                    status = "desk muted" if muted else "desk on"
                elif self._leaks(p):
                    status = "still in sub"
                elif muted:
                    status = "muted"
                elif now is None:
                    status = ("hiss" if self._hissing(p) else "no signal" if not secs else "fader down" if level is None
                              else "playing")  # playing, but not enough of the band to compare with
                else:
                    status = "on target" if abs(now - target) <= ON_TARGET_DB else "low" if now < target else "high"
                key, pan = self._level_key(p, pa), self._pan_key(p)
                pan_now = link.state.get(pan) if pan else None
                pan_saved = ((tonight or learned or {}).get("pans") or {}).get(pan)
                parts.append({"id": p["id"], "name": p["name"], "kind": p["kind"], "channels": p["channels"], "target": target,
                              "now": now, "heard_s": round(secs, 1), "status": status,
                              "muted_in_preset": want_mute, "muted_on_desk": muted,
                              "desk_db": round(self._db(key), 1) if known else None,
                              "desk_is": "fader" if key.endswith("/volume") else "sub send",
                              "pan": None if pan_now is None else pan_text(float(pan_now)),
                              "pan_saved": None if pan_saved is None else pan_text(pan_saved)})
            extras = [{"id": x["id"], "name": x["name"], "muted_in_preset": x["id"] in preset["mutes"],
                       "muted_on_desk": known and self.desk_muted(x)} for x in s.extras]
            low = [{"id": m["id"], "name": m["name"], "muted": link.get(f"aux/ch{m['mix']}/mute") > 0.5,
                    "db": round(self._db(f"aux/ch{m['mix']}/volume"), 1) if known else None} for m in s.low_mixes]
            mic = s.d["mic"]
            level = self.mic_level()
            taken = {c for x in s.parts + s.extras for c in x.get("channels", [])}
            spare = [{"channel": c, "name": str(link.state.get(f"line/ch{c}/username") or f"Ch {c}")} for c in range(1, 25)
                     if c not in taken] if known else []
            plan = self._plan
            if plan and time.monotonic() - plan.made > PLAN_S:
                plan = self._plan = None
            return {
                "link": {"status": link.status, "detail": link.detail, "drops": link.drops, "settings": len(link.state)},
                "control": self.control, "busy": self.busy, "message": self.message, "signal": known and self.signal(),
                "pa": {"in_use": pa, "on_desk": self.desk_pa() if known else None, "names": PAS},
                "preset": {"id": s.active, "name": preset["name"], "learned_at": learned["at"] if learned else None,
                           "tonight_at": tonight["at"] if tonight else None,
                           "level": preset["level"][pa], "ceiling": preset["ceiling"]},
                "presets": [{"id": i, "name": p["name"], "learned": sorted(p["learned"]),
                             "tonight": [x for x in PAS if self._tonight(p, x)]} for i, p in s.d["presets"].items()],
                "parts": parts, "extras": extras,
                "foh": {"main_db": round(self._db(MAIN), 1) if known else None, "main_muted": link.get("main/ch1/mute") > 0.5,
                        "low": low},
                "mic": {"channel": mic["channel"], "problem": self.mic_problem() if known else "", "spare": spare,
                        "db": None if level is None else round(level, 1), "raw": self._mic_raw(1.0), "calibrated_at": mic["at"],
                        "over": level is not None and level > preset["ceiling"]},
                "learned": self._learned_view(pa, known),
                "soundcheck": self.check.view() if self.check else None, "analysis": self.analysis,
                "tune": self.tuner.view() if known else None,
                "speakers": self.speakers, "has_usual": bool(s.d["speakers_usual"]), "noise": self.noise,
                "ask": {"token": plan.token, "title": plan.title, "lines": plan.lines, "warnings": plan.warnings,
                        "moves_desk": bool(plan.writes), "go": plan.go or ("Do it" if plan.writes else "Save")} if plan else None,
                "can_undo": self._undo[-1][0] if self._undo else None,
                "update": self.updater.view(), "tablet": self.tablets.view(), "plugins": self.plugs.view(),
            }
