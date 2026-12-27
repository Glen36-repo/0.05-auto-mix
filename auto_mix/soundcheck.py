"""The automatic soundcheck: listens, decides, and says which fader goes where. No desk and no clock in here.

`frame()` is given the meters about 20 times a second and returns the fader writes to make. Everything is timed by the
meters, so if the desk link drops the soundcheck simply waits.

How it works out a fader: a part's level after its channel processing is measured before the fader, so moving faders never
changes the measurement. The band's 0 line is set once from the instruments, then held. Fader = line + target - level.
"""

from __future__ import annotations

import math
import threading
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from .desk.scale import fader_db, fader_raw
from .levels import LOUD_HISS_DB, hiss, loudness, percentile, power, proper, to_db

NEED_S = {"fly": 20.0, "inst": 8.0, "band": 15.0, "vox": 12.0}
KEEP_S = 120.0  # how far back it listens
LIMIT_DB = 6.0  # furthest a fader may go from where it started
TOP_DB = 6.0  # and never above this on the desk
DOWN_DB = -60.0  # a fader lower than this is off: nothing to work from
RATE_DB_S = 1.0
# On the fly it corrects the mix while the band plays, slowly enough not to be noticed, and keeps at it until it settles.
FIRST_S = 8.0  # a part starts moving once this much of it has been heard
FLY_RATE_DB_S = 0.3
TRACK_S, LATELY_S = 60.0, 20.0  # how far back it looks, or just lately if that's clearly louder. A quiet verse turns nobody up
STEADY_S = 10.0  # nothing left to correct for this long, and everyone heard: settled
SETTLE_S = 45.0  # or this long after everyone's been heard, the next time everything is where it should be
DRIFT_DB = 1.0  # once it's there, leave it unless it's out by this much
CLOSE_DB = 0.5  # don't chase less than this
LOUDER_DB = 2.0  # already set, but now clearly louder: measure again
HAND_RAW = 0.003
# Measured on the 24R (23/12/2026): every move we send comes back exactly and in order, usually within 0.3 s, but once the
# network stalled for 2.7 s and they all came at once.
ECHO_S = 6.0
EXACT_RAW = 0.0001
FULL_DB, FULL_S = -2.0, 0.5  # this close to full scale for this long is feedback or a fault
JUMP_DB, JUMP_S = 12.0, 1.0  # a singer's mic this far over their loudest singing for this long
FOH_UP_S, FOH_DOWN_S = 0.5, 2.0  # dB a second for the overall level
FOH_OK_DB, FOH_ROUNDS = 1.0, 5
MON_UP_S, MON_DOWN_S = 0.5, 1.0  # dB a second in a monitor
MON_VOX_UP_DB = 3.0  # a singer's mic goes up less in a monitor: that's where feedback starts
ORDER = {"drums": 0, "bass": 1, "keys": 2, "gtr": 3, "pad": 4, "other": 5, "vox": 6}


def _secs(s: float) -> str:
    n = max(1, round(s))
    return f"{n} more second{'' if n == 1 else 's'}"


class Echoes:
    """Tells the desk repeating our own fader moves from someone's hand on the fader.

    Echoes are exact and come in order, so once one is back, anything older can only be a hand.
    """

    def __init__(self) -> None:
        self._sent: dict[str, deque[tuple[float, float]]] = {}
        self._lock = threading.Lock()

    def sent(self, t: float, key: str, was: float, raw: float) -> None:
        """`was`: where the fader sat before. The desk sends all its faders in one block, so that can still come in late."""
        with self._lock:
            q = self._sent.setdefault(key, deque(maxlen=200))
            if not q or t - q[-1][0] > 0.5:
                q.append((t, was))
            q.append((t, raw))

    def ours(self, t: float, key: str, raw: float) -> bool:
        with self._lock:
            q = self._sent.get(key)
            if not q:
                return False
            if abs(raw - q[-1][1]) <= HAND_RAW:
                return True
            for i, (at, r) in enumerate(q):
                if t - at <= ECHO_S and abs(raw - r) <= EXACT_RAW:
                    for _ in range(i):
                        q.popleft()
                    return True
            return False

    def clear(self) -> None:
        with self._lock:
            self._sent.clear()


@dataclass
class Part:
    id: str
    name: str
    kind: str
    channels: list[int]
    faders: dict[str, float]  # desk key: dB where it started
    skipped: bool = False
    by_hand: bool = False
    level: float | None = None  # before the fader
    heard: float = 0.0
    set_level: float | None = None
    preamp: float | None = None  # the same playing, straight off the preamp: what the monitors get
    offset: float = 0.0
    goal: float = 0.0
    short: float = 0.0  # dB still missing because of a limit
    full: bool = False  # on the fly: heard for long enough to be sure of it
    checked: bool = False  # its step-by-step solo turn is done
    frames: deque[tuple[float, float, float, bool, float]] = field(default_factory=deque)  # time, dt, dB, band playing, preamp dB
    last_loud: float = -99.0
    full_s: float = 0.0
    jump_s: float = 0.0
    hiss: bool = False  # the mic only puts out steady noise: probably switched off
    top: float = -99.0  # loudest second of proper singing
    second: deque[float] = field(default_factory=lambda: deque(maxlen=20))
    sent: Echoes = field(default_factory=Echoes)

    @property
    def vocal(self) -> bool:
        return self.kind == "vox"

    @property
    def fader(self) -> float:
        return next(iter(self.faders.values()))

    @property
    def down(self) -> bool:
        return self.fader <= DOWN_DB

    @property
    def done(self) -> bool:
        return self.skipped or self.by_hand or (self.set_level is not None and abs(self.goal - self.offset) < 0.05)

    def forget(self) -> None:
        self.level = self.set_level = self.preamp = None
        self.full = False
        self.heard, self.by_hand, self.checked, self.short, self.goal, self.top = 0.0, False, False, 0.0, self.offset, -99.0
        self.frames.clear()


@dataclass
class Send:
    """How much of one part goes into one monitor. More than one key for a stereo pair: they move together."""

    part: str
    faders: dict[str, float]  # desk key: dB where it started
    send: float  # what it was when learned, or touched up since
    level: float  # and how loud the part's preamp was then
    offset: float = 0.0
    goal: float = 0.0
    short: float = 0.0
    note: str = ""
    by_hand: bool = False
    sent: Echoes = field(default_factory=Echoes)

    @property
    def fader(self) -> float:
        return next(iter(self.faders.values()))


@dataclass
class Monitor:
    """One monitor mix, put back to how it was learned: a part that comes in quieter tonight gets turned up by as much."""

    id: str
    name: str
    sends: list[Send]
    state: str = "waiting"  # waiting | moving | set | skipped


@dataclass
class Overall:
    """The FOH level at the mic. Moves Main (and on our PA the sub and bass cab with it) by the same dB."""

    target: float
    ceiling: float
    faders: dict[str, float]
    offset: float = 0.0
    want: float = 0.0
    phase: str = "listen"  # listen | move | settle | done
    frames: list[tuple[float, float]] = field(default_factory=list)  # dt, dB SPL
    second: deque[float] = field(default_factory=lambda: deque(maxlen=20))
    now: float | None = None
    rounds: int = 0
    since: float = 0.0
    note: str = ""
    sent: Echoes = field(default_factory=Echoes)

    @property
    def heard(self) -> float:
        return sum(dt for dt, _ in self.frames)

    @property
    def need(self) -> float:
        return 5.0 if self.rounds else 10.0


class Soundcheck:
    def __init__(self, parts: list[Part], target: Callable[[str], float], mode: str = "fly",
                 overall: Overall | None = None, monitors: list[Monitor] | None = None) -> None:
        self.parts, self.target, self.overall, self.monitors = parts, target, overall, monitors or []
        self.mode = mode
        self.line: float | None = None
        self.state = "running"  # running | locked | stopped
        self.reason = ""
        self.start: float | None = None
        self.t = 0.0
        self.dt = 0.0
        self.ticks = 0
        self.step = 0
        self.notes: list[str] = []
        self._thought = -9.0
        self.settled = False  # on the fly: the mix has stopped needing changes, so only what is left (FOH level, lock)
        self._steady: float | None = None
        self._all_heard: float | None = None
        self._mon_next = 0
        self._fader_s = self._mon_s = 0.0

    # ------------------------------------------------------------------ who

    @property
    def active(self) -> list[Part]:
        return [p for p in self.parts if not p.skipped]

    @property
    def band(self) -> list[Part]:
        return [p for p in self.active if not p.vocal]

    @property
    def singers(self) -> list[Part]:
        return [p for p in self.active if p.vocal]

    def part(self, part_id: str) -> Part:
        for p in self.parts:
            if p.id == part_id:
                return p
        raise KeyError(part_id)

    def steps(self) -> list[tuple[str, str]]:
        """Step by step: (what, part id)."""
        out = [("inst", p.id) for p in sorted((p for p in self.parts if not p.vocal), key=lambda p: ORDER.get(p.kind, 5))]
        out += [("band", "")] + [("vox", p.id) for p in self.parts if p.vocal]
        out += [("mon", "")] if self.monitors else []
        return out + ([("foh", "")] if self.overall else []) + [("lock", "")]

    @property
    def now_step(self) -> tuple[str, str]:
        s = self.steps()
        return s[min(self.step, len(s) - 1)]

    def _focus(self) -> tuple[list[Part], float]:
        """Who is being listened to, and for how long."""
        if self.mode == "fly":
            return self.active, NEED_S["fly"]
        what, pid = self.now_step
        if what in ("inst", "vox"):
            return [p for p in self.active if p.id == pid], NEED_S[what]
        return (self.band, NEED_S["band"]) if what == "band" else ([], 0.0)

    # ------------------------------------------------------------------ buttons

    def skip(self, part_id: str) -> None:
        p = self.part(part_id)
        p.skipped = not p.skipped
        self._unsettle()
        if not p.skipped:
            p.forget()

    def redo(self, part_id: str) -> None:
        self.part(part_id).forget()
        self._unsettle()

    def _unsettle(self) -> None:
        self.settled, self._steady = False, None

    def set_mode(self, mode: str) -> None:
        self.mode = mode
        self._unsettle()
        for m in self.monitors:  # step by step does the monitors in their own step
            if m.state == "moving":
                m.state = "waiting"
        if mode == "steps":
            self.step = 0
            self._advance(skip_done=True)

    def skip_step(self) -> None:
        what, pid = self.now_step
        if what in ("inst", "vox"):
            self.part(pid).skipped = True
        elif what == "band":
            self._set_line(self.band)  # from what was heard one at a time
            if self.line is None:
                raise ValueError("Nothing has been heard yet, so there is nothing to compare the singers with.")
            self._aim(self.band)
        elif what == "mon":
            for m in self.monitors:
                m.state = "set" if m.state == "set" else "skipped"
                for s in m.sends:
                    s.goal = s.offset
        elif what == "foh" and self.overall:
            self.overall.phase, self.overall.note = "done", "Skipped"
        self._next()

    def go_to(self, step: int) -> None:
        step = max(0, min(step, len(self.steps()) - 1))
        if self.steps()[step][0] in ("vox", "mon", "foh") and self.line is None and self.band:
            raise ValueError("Do the band balance first. Everything after it needs that first.")
        self.step = step
        self.redo_step()

    def redo_step(self) -> None:
        what, pid = self.now_step
        if what in ("inst", "vox"):
            p = self.part(pid)
            p.skipped = False
            p.forget()
        elif what == "band":
            self.line = None
            for p in self.band:
                p.forget()
        elif what == "mon":
            for m in self.monitors:
                m.state = "waiting"
                for s in m.sends:
                    s.by_hand = False
        elif what == "foh":
            self._redo_overall()

    def _redo_overall(self) -> None:
        if o := self.overall:
            o.phase, o.frames, o.rounds, o.note, o.want = "listen", [], 0, "", o.offset

    def lock(self) -> None:
        self.state = "locked"

    def stop(self, reason: str = "") -> None:
        self.state, self.reason = "stopped", reason

    def _ours(self, key: str, raw: float, x: Part | Overall | Send) -> bool:
        """The desk repeats our own moves back, sometimes late."""
        return abs(raw - fader_raw(x.faders[key] + x.offset)) <= HAND_RAW or x.sent.ours(self.t, key, raw)

    def fader_moved(self, key: str, raw: float) -> None:
        """A fader moved on the desk. If it wasn't us, let go of it."""
        for p in self.parts:
            if key in p.faders:
                if self._ours(key, raw, p):
                    return
                touched = p.set_level is not None or p.offset != 0.0
                p.faders = {k: (fader_db(raw) if k == key else v + p.offset) for k, v in p.faders.items()}
                p.offset = p.goal = 0.0
                p.by_hand = touched  # before we touched it, it's just a new place to start from
                p.sent.clear()
                return
        for s in (s for m in self.monitors for s in m.sends):
            if key in s.faders:
                if self._ours(key, raw, s):
                    return
                s.by_hand = s.offset != 0.0 or s.goal != 0.0 or any(m.state == "set" and s in m.sends for m in self.monitors)
                s.faders = {k: (fader_db(raw) if k == key else v + s.offset) for k, v in s.faders.items()}
                s.offset = s.goal = 0.0
                s.note = "Moved by hand, left alone" if s.by_hand else ""
                s.sent.clear()
                return
        o = self.overall
        if o and key in o.faders and o.phase != "done":
            if self._ours(key, raw, o):
                return
            touched = o.offset != 0.0
            o.faders = {k: (fader_db(raw) if k == key else v + o.offset) for k, v in o.faders.items()}
            o.offset = o.want = 0.0
            o.sent.clear()
            if touched:
                o.phase, o.note = "done", "Moved by hand, left alone"

    # ------------------------------------------------------------------ meters in, fader writes out

    def frame(self, t: float, levels: dict[int, float], mic: float | None = None,
              raw: dict[int, float] | None = None) -> list[tuple[str, float]]:
        """levels: after each channel's processing. raw: straight off the preamps, where a limiter can't hide feedback."""
        if self.state != "running":
            return []
        if self.start is None:
            self.start = self.t = t
        self.dt = min(max(t - self.t, 0.0), 0.1)  # a gap in the meters isn't playing time
        self.t = t
        focus, _ = self._focus()
        for p in self.parts:
            p.second.append(to_db(sum(power(levels.get(c, -120.0)) for c in p.channels)))
            if p.second[-1] > -50.0:
                p.last_loud = t
        band_on = self.band_on()
        for p in focus:
            mic_db = to_db(sum(power((raw or {}).get(c, -120.0)) for c in p.channels))
            p.frames.append((t, self.dt, p.second[-1], band_on, mic_db))
            while p.frames[0][0] < t - KEEP_S:
                p.frames.popleft()
        wild = self._runaway(raw or {})
        if wild:
            return self._take_back(wild)
        if mic is not None and self.overall:
            self._hear_mic(self.overall, mic, band_on)
        if t - self._thought >= 0.5:
            self._thought = t
            self._think()
        self.ticks += 1
        # The time since the last move, added up: meters can come in pairs, and then every second one has no time in it at all.
        self._fader_s += self.dt
        self._mon_s += self.dt
        out: list[tuple[str, float]] = []
        if self.ticks % 2 == 0:
            out, self._fader_s = self._move(self._fader_s), 0.0
        # half as often: a monitor can have a dozen sends moving at once
        if self.ticks % 4 == 0 and self.monitors:
            if self.mode == "fly":
                out += self._follow_monitors(self._mon_s)
            elif self.mon_turn():
                out += self._move_monitors(self._mon_s)
            self._mon_s = 0.0
        return out

    def band_on(self) -> bool:
        n = len(self.band)
        return n == 0 or sum(self.t - p.last_loud <= 1.5 for p in self.band) >= math.ceil(n / 2)

    def _runaway(self, raw: dict[int, float]) -> Part | None:
        for p in self.active:
            loudest = max([p.second[-1]] + [raw.get(c, -120.0) for c in p.channels])
            p.full_s = p.full_s + self.dt if loudest >= FULL_DB else 0.0
            sec = to_db(sum(power(x) for x in p.second) / len(p.second))
            p.jump_s = p.jump_s + self.dt if p.vocal and p.set_level is not None and sec > p.top + JUMP_DB else 0.0
            if p.full_s >= FULL_S or p.jump_s >= JUMP_S:
                self.stop(f"{p.name} suddenly got very loud. Feedback? Whatever was turned up on it"
                          f"{' and in the monitors' if self.monitors else ''} is back down.")
                return p
        return None

    def _take_back(self, p: Part) -> list[tuple[str, float]]:
        """Holding the faders would keep feedback going, so undo what we turned up: it, every monitor, the overall level."""
        out = []
        for x in (*(s for m in self.monitors for s in m.sends), p, self.overall):
            if x is not None and x.offset > 0:
                was, x.offset = x.offset, 0.0
                for k, start in x.faders.items():
                    out.append((k, fader_raw(start)))
                    x.sent.sent(self.t, k, fader_raw(start + was), fader_raw(start))
        p.goal = p.offset
        return out

    def _measure(self, p: Part, need: float, longer: float = 0.0) -> None:
        with_band = p.vocal
        frames = [(dt, db, mic) for _, dt, db, on, mic in p.frames if on or not with_band]
        p.hiss = False
        if p.vocal and (secs := sum(dt for dt, _, _ in frames)) > 0:
            noise = hiss([db for _, db, _ in frames], len(frames) / secs)
            p.hiss = noise[-1] and frames[-1][1] > LOUD_HISS_DB
            frames = [f for f, h in zip(frames, noise, strict=True) if not h]
        cut = proper([db for _, db, _ in frames], p.vocal)
        good = [f for f in frames if f[1] >= cut]
        p.heard = sum(dt for dt, _, _ in good)
        used, preamp, total, recent = [], [], 0.0, None
        for dt, db, mic in reversed(good):
            used.append(db)
            preamp.append(mic)
            total += dt
            if recent is None and total >= LATELY_S:
                recent = len(used)
            if total >= max(need, longer):
                break
        if recent is not None and (loudness(used[:recent]) or -120.0) > (loudness(used) or -120.0) + DRIFT_DB:
            used, preamp = used[:recent], preamp[:recent]
        p.level = loudness(used) if total >= 1.0 else None
        p.preamp = loudness(preamp) if total >= 1.0 else None
        if p.vocal and len(used) >= 20:
            p.top = max(p.top, percentile(used, 90))

    def _set_line(self, heard: list[Part]) -> None:
        """The band's 0 line. Comparing with the same parts' targets makes it right whoever has been heard so far."""
        ok = [p for p in heard if p.level is not None and not p.down]
        if ok:
            # on the fly it's worked out again and again, so from where the faders started: our own moves can't push it about
            now = sum(power((p.level or 0.0) + p.fader + (0.0 if self.mode == "fly" else p.offset)) for p in ok)
            self.line = to_db(now / sum(power(self.target(p.id)) for p in ok))

    def _aim(self, parts: list[Part]) -> None:
        for p in parts:
            if self.line is None or p.level is None or p.down or p.by_hand or p.skipped:
                continue
            want = self.line + self.target(p.id) - p.level - p.fader
            goal = max(-LIMIT_DB, min(LIMIT_DB, want, max(0.0, TOP_DB - p.fader)))
            if p.set_level is None or abs(goal - p.goal) >= (DRIFT_DB if self.mode == "fly" and p.done else CLOSE_DB):
                p.goal = goal if abs(goal - p.offset) >= CLOSE_DB else p.offset
            p.short = want - goal if abs(want - goal) > 1.0 else 0.0
            p.set_level = p.level

    def _follow(self) -> None:
        """On the fly, while the band plays: work everything out again from what's been heard so far."""
        for p in self.active:
            was, was_preamp = p.level, p.preamp
            self._measure(p, NEED_S["fly"], TRACK_S)
            if p.set_level is not None and (p.level is None or p.heard < min(FIRST_S, NEED_S["fly"])):
                p.level, p.preamp = was, was_preamp  # stopped playing: keep what we know
            p.full = p.full or p.heard >= NEED_S["fly"]
        known = [p for p in self.active if self._known(p)]
        base = self.band or self.singers
        ready = [p for p in base if p in known and not p.down and not p.by_hand]
        if ready and (self.line is not None or len(ready) >= min(len(base), max(2, math.ceil(len(base) / 2)))):
            self._set_line(ready)
        self._aim(known)
        for m in self.monitors:
            self._follow_monitor(m)
        if not all(self._sure(p) for p in self.active):
            self._all_heard = None
        elif self._all_heard is None:
            self._all_heard = self.t
        there = (self.line is not None and self._monitors_done and self._all_heard is not None
                 and all(p.done for p in self.active))
        self._steady = (self._steady if self._steady is not None else self.t) if there else None
        self.settled = self._steady is not None and self._all_heard is not None and (
            self.t - self._steady >= STEADY_S or self.t - self._all_heard >= SETTLE_S)

    def _known(self, p: Part) -> bool:
        return p.level is not None and (p.set_level is not None or p.heard >= min(FIRST_S, NEED_S["fly"]))

    def _sure(self, p: Part) -> bool:
        return p.full or p.skipped or p.by_hand

    def _think(self) -> None:
        if self.mode == "fly" and not self.settled:
            self._follow()
            return
        focus, need = self._focus()
        for p in focus:
            was, was_preamp = p.set_level, p.preamp
            self._measure(p, need)
            if was is not None and p.level is not None and p.level < was + LOUDER_DB:
                p.level, p.preamp = was, was_preamp  # set, and not clearly louder: leave it
        if self.mode == "fly":
            self._aim([p for p in self.active if p.heard >= need])
            if all(p.done for p in self.active):
                self._finish()
            return
        what, pid = self.now_step
        if what == "inst":
            p = self.part(pid)
            if p.skipped or p.heard >= need:
                p.checked = True
                self._next()
        elif what == "band":
            if all(p.heard >= need or p.by_hand or p.down for p in self.band):
                if self.line is None:
                    self._set_line(self.band)
                self._aim(self.band + [p for p in self.singers if p.set_level is not None])
                if all(p.done or p.down for p in self.band):
                    self._next()
        elif what == "vox":
            p = self.part(pid)
            if p.heard >= need:
                if self.line is None:
                    self._set_line([p])
                self._aim([p])
            if p.done:
                self._next()
        elif what == "mon":
            if self._monitors_done:
                self._next()
        else:
            self._finish()

    @property
    def _monitors_done(self) -> bool:
        return all(m.state in ("set", "skipped") for m in self.monitors)

    def _finish(self) -> None:
        if self._monitors_done and (self.overall is None or self.overall.phase == "done"):
            self.lock()

    def _complete(self, what: str, p: Part | None) -> bool:
        if p:
            return p.done or (what == "inst" and (p.checked or p.set_level is not None))
        return {"band": self.line is not None, "foh": self.overall is not None and self.overall.phase == "done",
                "mon": self._monitors_done}.get(what, False)

    def _next(self) -> None:
        self.step += 1
        self._advance(skip_done=False)

    def _advance(self, skip_done: bool) -> None:
        """Pass over steps with nothing to do."""
        while self.step < len(self.steps()) - 1:
            what, pid = self.now_step
            p = self.part(pid) if pid else None
            if p and (p.skipped or ((skip_done or what == "inst") and (p.set_level is not None or p.checked or p.by_hand))):
                self.step += 1
            elif what == "band" and skip_done and self.line is not None and all(p.done for p in self.band):
                self.step += 1
            else:
                break
        what, pid = self.now_step
        if what == "band" and self.line is None:
            for q in self.band:  # everyone together is different from one at a time
                q.frames.clear()
                q.heard = 0.0

    # ------------------------------------------------------------------ monitors

    def mon_turn(self) -> bool:
        """Step by step: the monitors' own step, one at a time. On the fly they move along with the faders."""
        return self.state == "running" and not self._monitors_done and self.mode == "steps" and self.now_step[0] == "mon"

    def _want(self, s: Send, p: Part) -> tuple[float, float]:
        """(where the send should be, how close it may go), both as dB from where it started."""
        want = s.send + s.level - (p.preamp or 0.0) - s.fader
        return want, max(-LIMIT_DB, min(MON_VOX_UP_DB if p.vocal else LIMIT_DB, want, max(0.0, TOP_DB - s.fader)))

    @staticmethod
    def _short(s: Send, want: float, goal: float) -> None:
        s.short = want - goal if abs(want - goal) > 1.0 else 0.0
        s.note = f"{abs(s.short):.0f} dB {'low' if s.short > 0 else 'high'}: limit reached" if s.short else ""

    def _follow_monitor(self, m: Monitor) -> None:
        """On the fly: aim one monitor again. A part that hasn't been heard yet waits."""
        parts, waiting, moving = {p.id: p for p in self.active}, False, False
        for s in m.sends:
            p = parts.get(s.part)
            if s.by_hand:
                continue
            if p is None or p.preamp is None or not self._known(p):
                s.goal = s.offset
                s.note = "Left alone" if p is None else "Not heard yet"
                waiting = waiting or p is not None
                continue
            want, goal = self._want(s, p)
            if abs(goal - s.goal) >= (DRIFT_DB if abs(s.goal - s.offset) < 0.05 else CLOSE_DB):
                s.goal = goal
            self._short(s, want, goal)
            moving = moving or abs(s.goal - s.offset) > 0.01
        m.state = "moving" if moving else "waiting" if waiting else "set"

    def _follow_monitors(self, dt: float) -> list[tuple[str, float]]:
        """On the fly every monitor creeps along, taking turns so the desk never gets them all at once."""
        busy = [m for m in self.monitors if any(abs(s.goal - s.offset) > 0.01 for s in m.sends)]
        if not busy:
            return []
        self._mon_next += 1
        step = FLY_RATE_DB_S * dt * len(busy)
        return self._step_monitor(busy[self._mon_next % len(busy)], step, step)

    def _aim_monitor(self, m: Monitor) -> None:
        parts = {p.id: p for p in self.active}
        for s in m.sends:
            p = parts.get(s.part)
            s.goal, s.short = s.offset, 0.0
            if s.by_hand:
                continue
            if p is None or p.preamp is None:
                s.note = "Not heard, left alone"
                continue
            want, goal = self._want(s, p)
            s.goal = goal if abs(goal - s.offset) >= CLOSE_DB else s.offset
            self._short(s, want, goal)

    def _move_monitors(self, dt: float) -> list[tuple[str, float]]:
        m = next(m for m in self.monitors if m.state in ("waiting", "moving"))
        if m.state == "waiting":
            self._aim_monitor(m)
            m.state = "moving"
        out = self._step_monitor(m, MON_UP_S * dt, MON_DOWN_S * dt)
        if not out:
            m.state = "set"
        return out

    def _step_monitor(self, m: Monitor, up: float, down: float) -> list[tuple[str, float]]:
        todo = [s for s in m.sends if abs(s.goal - s.offset) > 0.01]
        out: list[tuple[str, float]] = []
        for s in [s for s in todo if s.goal < s.offset] or todo:
            was, gap = s.offset, s.goal - s.offset
            s.offset += math.copysign(min(up if gap > 0 else down, abs(gap)), gap)
            if abs(s.goal - s.offset) < 0.01:
                s.offset = s.goal
            for k, start in s.faders.items():
                out.append((k, fader_raw(start + s.offset)))
                s.sent.sent(self.t, k, fader_raw(start + was), out[-1][1])
        return out

    # ------------------------------------------------------------------ overall level

    def foh_turn(self) -> bool:
        """Is it time for the loud chorus?"""
        if self.overall is None or self.overall.phase == "done":
            return False
        if self.mode == "steps":
            return self.now_step[0] == "foh"
        return self.settled and all(p.done for p in self.active)

    def _hear_mic(self, o: Overall, spl: float, band_on: bool) -> None:
        o.second.append(spl)
        if not self.foh_turn():
            return
        sec = to_db(sum(power(x) for x in o.second) / len(o.second))
        if sec > o.ceiling and o.phase == "move" and o.want > o.offset:
            o.want = max(-LIMIT_DB, o.offset - (sec - o.ceiling) - 0.5)  # over the ceiling while going up: back down
            o.note = "Held under the ceiling"
        if o.phase == "settle" and self.t - o.since >= 1.0:
            o.phase, o.frames = "listen", []
        if o.phase != "listen" or not band_on:
            return
        o.frames.append((self.dt, spl))
        if o.heard < o.need:
            return
        o.now = to_db(sum(power(x) for _, x in o.frames) / len(o.frames))
        # the loudest second heard, so that going up can't push a loud moment over the ceiling
        spl20 = [[power(x) for _, x in o.frames[i:i + 20]] for i in range(0, len(o.frames), 20)]
        loud = max(to_db(sum(x) / len(x)) for x in spl20)
        err = o.target - o.now
        room = o.ceiling - loud
        if room < 0 or err > 0:
            move = min(err, room)
        else:
            move = err
        want = max(-LIMIT_DB, min(LIMIT_DB, o.offset + move))
        if any(v + want > TOP_DB for v in o.faders.values()):
            want = max(o.offset if want > o.offset else want, min(want, TOP_DB - max(o.faders.values())))
        o.rounds += 1
        if (abs(err) <= FOH_OK_DB and room >= 0) or abs(want - o.offset) < 0.25 or o.rounds > FOH_ROUNDS:
            o.phase = "done"
            if abs(err) > FOH_OK_DB:
                side = "under" if err > 0 else "over"
                at_limit = abs(o.offset) >= LIMIT_DB - 0.3
                why = "the ceiling" if err > 0 and room < 0.5 else "the 6 dB limit" if at_limit else "the room"
                o.note = f"{abs(err):.0f} dB {side} target: held by {why}"
            return
        o.want, o.phase = want, "move"

    # ------------------------------------------------------------------ moving

    def _move(self, dt: float) -> list[tuple[str, float]]:
        """The next small move for every fader that isn't there yet. Loud ones come down before quiet ones go up."""
        out: list[tuple[str, float]] = []
        todo = [p for p in self.active if not p.by_hand and abs(p.goal - p.offset) > 0.01]
        downs = [p for p in todo if p.goal < p.offset]
        for p in downs or todo:
            was = p.offset
            step = min((FLY_RATE_DB_S if self.mode == "fly" else RATE_DB_S) * dt, abs(p.goal - p.offset))
            p.offset += math.copysign(step, p.goal - p.offset)
            if abs(p.goal - p.offset) < 0.01:
                p.offset = p.goal
            for k, start in p.faders.items():
                out.append((k, fader_raw(start + p.offset)))
                p.sent.sent(self.t, k, fader_raw(start + was), out[-1][1])
        o = self.overall
        if o and o.phase == "move":
            was, gap = o.offset, o.want - o.offset
            o.offset += math.copysign(min((FOH_UP_S if gap > 0 else FOH_DOWN_S) * dt, abs(gap)), gap)
            for k, start in o.faders.items():
                out.append((k, fader_raw(start + o.offset)))
                o.sent.sent(self.t, k, fader_raw(start + was), out[-1][1])
            if abs(o.want - o.offset) < 0.01:
                o.phase, o.since = "settle", self.t
        return out

    # ------------------------------------------------------------------ for the screen

    def _card(self, p: Part) -> dict[str, Any]:
        need = NEED_S["fly"] if self.mode == "fly" else {"inst": 8.0, "vox": 12.0}.get(self.now_step[0], NEED_S["band"])
        frac = min(1.0, p.heard / need)
        if p.skipped:
            state, note, frac = "skipped", "Tap to include", 0.0
        elif p.by_hand:
            state, note = "by hand", "You moved it. Tap to hear again"
        elif p.set_level is not None:
            state = "set" if p.done else "moving"
            note = f"{abs(p.short):.0f} dB {'low' if p.short > 0 else 'high'}: limit reached" if p.short else "Tap to hear again"
            if self.mode == "fly" and not p.full:
                note = f"{p.heard:.0f} of {need:.0f} s heard" if not p.short else note
            else:
                frac = 1.0
        elif p.down:
            state, note = "fader down", "Bring its fader up"
        elif p.hiss:
            state, note = "hiss", "Only hiss. Is the mic on?"
        elif p.heard >= need:
            state, note = "heard", "Waiting for more of the band"
        elif p.heard > 0:
            state, note = "listening", f"{p.heard:.0f} of {need:.0f} s heard"
        else:
            state, note = "not heard", "Tap to skip"
        return {"id": p.id, "name": p.name, "kind": p.kind, "state": state, "note": note, "heard": round(frac, 3),
                "fader": round(p.fader + p.offset, 1), "start": round(p.fader, 1), "goal": round(p.fader + p.goal, 1)}

    def _prompt(self) -> dict[str, str]:
        def say(over: str, big: str, under: str, kind: str) -> dict[str, str]:
            return {"over": over, "big": big, "under": under, "kind": kind}

        o = self.overall
        if self.state == "locked":
            return say("Soundcheck done", "LOCKED", "Nothing moves by itself now", "ok")
        if self.state == "stopped":
            return say(self.reason or "Stopped", "STOPPED", "Undo puts the faders back", "bad")
        if self.mon_turn():
            m = next(m for m in self.monitors if m.state in ("waiting", "moving"))
            which = f"{self.monitors.index(m) + 1} of {len(self.monitors)}"
            return say("Keep playing. Setting the monitors", m.name, which, "all")
        if o and self.foh_turn():
            under = _secs(o.need - o.heard) if o.phase == "listen" else "Setting the FOH level"
            return say("Everyone, full gig volume", "ONE LOUD CHORUS", under, "all")
        if self.mode == "fly":
            for p in self.active:
                if not p.done and p.down:
                    return say("Its fader is all the way down", p.name, "Bring it up on the desk, or tap it to skip", p.kind)
            # fewest seconds to go first, so the screen doesn't jump about; the band before the singers
            left = [p for p in self.active if not self._sure(p)]
            left.sort(key=lambda p: (p.vocal and self.line is None, -p.heard))
            if left:
                p = left[0]
                what = "sing over the band" if p.vocal else "play"
                if p.hiss:
                    return say("Only hearing hiss from", p.name, "Is the mic switched on?", p.kind)
                more = f"to {what} for {_secs(NEED_S['fly'] - p.heard)}"
                return say("Keep mucking around. Still need", p.name, more, p.kind)
            return say("Heard everyone. Still correcting", "KEEP PLAYING", "It locks once the mix settles", "all")
        what, pid = self.now_step
        if what == "band":
            slow = [p for p in self.band if p.heard < NEED_S["band"] and not p.by_hand]
            if self.line is not None:
                return say("Band balance", "SETTING", "Faders are moving", "all")
            left_s = max((NEED_S["band"] - p.heard for p in slow), default=0.0)
            who = [p.name for p in slow if self.t - p.last_loud > 4.0]
            under = "Can\u2019t hear " + ", ".join(who) if who and left_s < 14.0 else _secs(left_s)
            return say("Everyone, loud chorus, no singing", "WHOLE BAND", under, "all")
        if what in ("inst", "vox"):
            p = self.part(pid)
            if p.down and what == "vox":
                return say("Fader is all the way down", p.name, "Bring it up on the desk, or Skip", p.kind)
            if p.set_level is not None and what == "vox":
                return say("Got it", p.name, "Fader is moving", p.kind)
            if p.hiss:
                return say("Only hearing hiss from", p.name, "Is the mic switched on?", p.kind)
            s = NEED_S[what] - p.heard
            return say("Band keeps playing the chorus" if what == "vox" else "On your own", p.name,
                       f"{'Sing' if what == 'vox' else 'Play'} now, full gig volume. {s:.0f} s", p.kind)
        return say("", "LOCKING", "", "ok")

    def view(self) -> dict[str, Any]:
        o = self.overall
        steps = []
        for i, (what, pid) in enumerate(self.steps()):
            p = self.part(pid) if pid else None
            name = p.name if p else {"band": "Band balance", "mon": "Monitors", "foh": "FOH level", "lock": "Lock"}[what]
            if p and p.skipped:
                note = "Skipped"
            elif what == "inst" and p:
                note = "On its own" if not p.checked else self._gain_note(p)
            elif what == "vox" and p:
                note = "Set" if p.done and not p.by_hand else "By hand" if p.by_hand else "Over the band"
            else:
                note = {"band": "Chorus, no vocals. Sets the 0 line", "lock": "Faders stop moving",
                        "mon": f"{len(self.monitors)} mixes, back to what you learned",
                        "foh": f"Target {o.target:.0f} dB at the mic" if o else ""}[what]
            state = "now" if i == self.step else "done" if self._complete(what, p) else "next"
            steps.append({"name": name, "note": note, "state": state})
        return {
            "state": self.state, "reason": self.reason, "mode": self.mode, "elapsed": round(self.t - (self.start or self.t)),
            "prompt": self._prompt(), "cards": [self._card(p) for p in self.parts], "steps": steps, "step": self.step,
            "set": sum(p.done and (self.mode == "steps" or self._sure(p)) for p in self.active), "of": len(self.active),
            "part": self.now_step[1] if self.mode == "steps" else "",
            "foh": {"target": o.target, "ceiling": o.ceiling, "now": None if o.now is None else round(o.now, 1), "phase": o.phase,
                    "offset": round(o.offset, 1), "note": o.note, "heard": round(min(1.0, o.heard / o.need), 2)} if o else None,
            "monitors": [{"id": m.id, "name": m.name, "state": m.state, "moved": sum(abs(s.offset) >= CLOSE_DB for s in m.sends),
                          "sends": [{"part": s.part, "start": round(s.fader, 1), "now": round(s.fader + s.offset, 1),
                                     "note": s.note} for s in m.sends]} for m in self.monitors],
        }

    @staticmethod
    def _gain_note(p: Part) -> str:
        if p.level is None:
            return "Not heard"
        if p.level < -40:
            return "Very quiet: turn its gain up"
        return "Very hot: turn its gain down" if p.level > -6 else "Good signal"
