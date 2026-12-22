"""What the app does: reads the mix against the targets and, when allowed, changes the desk.

Rules kept here:
- starts View only. Nothing is written to the desk until Control is turned on, and STOP turns it off again.
- PA and preset changes are a plan first: shown to the user, then applied when confirmed.
- things that go quiet are written before faders move, and faders before anything turns on.
- a fader someone moves by hand is let go at once.
- every change can be undone; after a change the desk is read back on a second connection and compared.
"""

from __future__ import annotations

import copy
import logging
import secrets
import threading
import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .desk.link import DeskLink
from .desk.scale import OFF_DB, fader_db
from .levels import Levels, power, to_db
from .settings import PAS, TARGET_MAX, TARGET_MIN, Settings, SettingsError

log = logging.getLogger(__name__)

GLIDE_S = 4.0
GLIDE_HZ = 10
HAND_RAW = 0.006  # a fader this far (about 0.25 dB) from anything we sent was moved by someone
LEARN_S = 10.0  # seconds of real playing before a part's level is trusted
PLAN_S = 60.0  # a plan not confirmed in this time is dropped
ON_TARGET_DB = 1.0
MAIN = "main/ch1/volume"


class Refused(Exception):
    """Not done, and why. Shown to the user as is."""


@dataclass
class Plan:
    title: str
    lines: list[str] = field(default_factory=list)  # what will change
    warnings: list[str] = field(default_factory=list)
    off: dict[str, float] = field(default_factory=dict)
    faders: dict[str, float] = field(default_factory=dict)
    on: dict[str, float] = field(default_factory=dict)
    done: str = ""
    then: Callable[[], None] = lambda: None  # settings change that goes with it, once the desk accepted
    token: str = field(default_factory=lambda: secrets.token_hex(8))
    made: float = field(default_factory=time.monotonic)

    @property
    def writes(self) -> dict[str, float]:
        return self.off | self.faders | self.on


def db_text(db: float) -> str:
    if db <= OFF_DB + 0.5:
        return "Off"
    return "0.0 dB" if abs(db) < 0.05 else f"{db:+.1f} dB".replace("-", "\u2212")


class AutoMix:
    def __init__(self, folder: Path, client_id: str, *, host: str | None = None, port: int = 53000,
                 glide_s: float = GLIDE_S) -> None:
        self.settings = Settings(folder)
        self.levels = Levels()
        desk = self.settings.d["desk"]
        self.link = DeskLink(client_id, host=host or desk["host"], port=port, model=desk["model"], serial=desk["serial"],
                             allowed=self.allowed, on_levels=self.levels.add, on_fader=self._fader_moved)
        self.glide_s = glide_s
        self.control = False
        self.busy = ""
        self.message = self.settings.problem or "View only. Nothing on the desk will change until you turn Control on."
        self.events: deque[tuple[float, str]] = deque(maxlen=200)
        self._plan: Plan | None = None
        self._undo: deque[tuple[str, dict[str, float], dict[str, Any]]] = deque(maxlen=20)
        self._lock = threading.RLock()
        self._cancel = threading.Event()
        self._gliding: dict[str, list[float]] = {}
        self._let_go: set[str] = set()
        self._line: float | None = None
        self._pa = "own"

    def start(self) -> None:
        self.link.start()

    def stop_app(self) -> None:
        self._cancel.set()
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
        ok |= {f"aux/ch{m['mix']}/mute" for m in s.low_mixes}
        return key in ok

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
        """Each part's level in the mix (after its fader) with seconds heard, and the band's 0 line."""
        out: dict[str, tuple[float | None, float]] = {}
        instruments, playing = 0, []
        for p in self.settings.parts:
            avg, secs = self.levels.average(p["channels"])
            fader = fader_db(self.link.get(self._level_key(p, pa)))
            out[p["id"]] = (None if avg is None or fader <= OFF_DB else avg + fader, secs)
            if p["kind"] == "vox" or self.desk_muted(p):
                continue
            instruments += 1
            level = out[p["id"]][0]
            if level is not None and secs >= 3.0:
                playing.append(level)
        # only while most of the band plays, so 0 doesn't jump when someone stops
        if len(playing) >= max(2, instruments // 2 + instruments % 2):
            self._line = to_db(sum(power(x) for x in playing))
        return out, self._line

    def signal(self) -> bool:
        return any(self.levels.playing(p["channels"]) and not self.desk_muted(p) for p in self.settings.parts)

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
            self.say("Stopped. Every fader stays where it is. Control is off." if was else "Stopped. Control is off.")

    def _ready(self) -> None:
        if not self.link.live:
            raise Refused("The desk isn't connected.")
        if self.busy:
            raise Refused(f"Still busy: {self.busy}.")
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
        learned = preset["learned"].get(pa)
        if not learned:
            plan.warnings.append(f"{preset['name']} has no learned mix for {PAS[pa]} yet, so only mutes change. Faders stay.")
            return
        for p in self.settings.parts:
            for c in p["channels"]:
                key = f"line/ch{c}/volume"
                want, now = learned["faders"].get(key), self.link.get(key)
                if want is None or p["id"] in preset["mutes"] or abs(want - now) < 0.003:
                    continue
                plan.faders[key] = want
                if c == p["channels"][0]:
                    plan.lines.append(f"{p['name']}: {db_text(fader_db(now))} to {db_text(fader_db(want))}")
        for key, name in self._watched().items():
            want = learned["faders"].get(key)
            if want is not None and abs(fader_db(want) - self._db(key)) > 0.5:
                then, now_db = db_text(fader_db(want)), db_text(self._db(key))
                plan.warnings.append(f"{name} was at {then} when you learned this, now {now_db}. "
                                     "This version doesn't move it: set it by hand.")

    def _watched(self) -> dict[str, str]:
        """Saved by Learn and compared, but not moved yet: Main, the sub and cab masters and what feeds them."""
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

    def ask_learn(self) -> None:
        """Plan saving the mix as it is now into the active preset. Moves nothing."""
        with self._lock:
            if not self.link.live:
                raise Refused("The desk isn't connected.")
            pa, preset = self.desk_pa(), self.settings.preset
            if pa is None:
                raise Refused("The desk isn't set for 0.05 FOH or House FOH. Pick one first, then Learn.")
            measured, line = self._measure(pa)
            targets, missing = {}, []
            for p in self.settings.parts:
                level, secs = measured[p["id"]]
                if self.desk_muted(p):
                    continue
                if line is None or level is None or secs < LEARN_S:
                    missing.append(p["name"])
                else:
                    targets[p["id"]] = round(max(TARGET_MIN, min(TARGET_MAX, level - line)) * 2) / 2
            keys = [f"line/ch{c}/volume" for p in self.settings.parts for c in p["channels"]] + list(self._watched())
            learned = {"at": time.time(), "faders": {k: round(self.link.get(k), 5) for k in keys}, "heard": sorted(targets)}
            mutes = [x["id"] for x in self.settings.parts + self.settings.extras if self.desk_muted(x)]
            plan = Plan(f"Save this mix as {preset['name']}, {PAS[pa]}?", done=f"Learned {preset['name']} for {PAS[pa]}.")
            plan.lines.append(f"Faders and mutes as they are now ({len(mutes)} muted)")
            names = {p["id"]: p["name"] for p in self.settings.parts}
            plan.lines += [f"{names[i]}: target {db_text(t)}" for i, t in targets.items()]
            if missing:
                plan.warnings.append(f"Not heard for {LEARN_S:.0f} seconds: {', '.join(missing)}. Their targets stay.")
            if preset["learned"].get(pa):
                when = time.strftime("%d/%m/%Y %H:%M", time.localtime(preset["learned"][pa]["at"]))
                plan.warnings.append(f"This replaces the mix learned {when}.")

            def save() -> None:
                preset["targets"][pa].update(targets)
                preset["learned"][pa] = learned
                preset["mutes"] = mutes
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
            if self.busy:
                raise Refused(f"Still busy: {self.busy}.")
            what, old, settings = self._undo.pop()
            plan = Plan("", done=f"Undone: {what}")

            def back() -> None:
                self.settings.d = settings
                self.settings.save()

            plan.then = back
            for k, v in old.items():
                now = self.link.get(k)
                if abs(now - v) < 1e-4:
                    continue
                if k.endswith("/volume"):
                    plan.faders[k] = v
                else:
                    quieter = v > 0.5 if k.endswith("/mute") else v < 0.5
                    (plan.off if quieter else plan.on)[k] = v
            self._apply(plan, None)

    # ------------------------------------------------------------------ doing it

    def _apply(self, plan: Plan, before: dict[str, Any] | None) -> None:
        """Runs in its own thread. `before`: settings to put back on Undo (None when this is an undo)."""
        old = {k: self.link.get(k) for k in plan.writes}
        for k in plan.writes:
            if not self.allowed(k):
                raise Refused(f"Refused: {k} is not something this app may change.")
        self._cancel.clear()
        self.busy = plan.done or "changing the desk"
        threading.Thread(target=self._work, args=(plan, old, before), name="desk-change", daemon=True).start()

    def _work(self, plan: Plan, old: dict[str, float], before: dict[str, Any] | None) -> None:
        sent: dict[str, float] = {}
        try:
            if before is not None and plan.writes:
                self._undo.append((plan.done, old, before))
            for k, v in plan.off.items():
                self.link.write(k, v)
                sent[k] = v
            held = self._glide(plan.faders)
            sent |= {k: v for k, v in plan.faders.items() if k not in held}
            if self._cancel.is_set():
                return
            for k, v in plan.on.items():
                if self._cancel.is_set():
                    return
                self.link.write(k, v)
                sent[k] = v
            with self._lock:
                plan.then()
            wrong = self._check(sent)
            note = f" {len(held)} fader(s) moved by hand were left alone." if held else ""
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
            self._gliding = {}
            self.busy = ""

    def _glide(self, faders: dict[str, float]) -> set[str]:
        """Move faders together. Returns those let go because someone moved them."""
        if not faders:
            return set()
        start = {k: self.link.get(k) for k in faders}
        self._let_go = set()
        self._gliding = {k: [v] for k, v in start.items()}
        steps = max(1, round(self.glide_s * GLIDE_HZ))
        for n in range(1, steps + 1):
            for k, end in faders.items():
                if self._cancel.is_set():
                    return set(faders)
                if k in self._let_go:
                    continue
                v = start[k] + (end - start[k]) * n / steps
                self._gliding[k].append(v)
                self.link.write(k, v)
            if self._cancel.wait(self.glide_s / steps):
                return set(faders)
        return set(self._let_go)

    def _fader_moved(self, key: str, raw: float) -> None:
        """Called by the link for every fader move, ours included (the desk repeats them back)."""
        ours = self._gliding.get(key)
        if ours and min(abs(raw - v) for v in ours) > HAND_RAW:
            self._let_go.add(key)

    def _check(self, sent: dict[str, float]) -> list[str]:
        """Read the desk again on a second connection and compare."""
        if not sent:
            return []
        time.sleep(0.3)
        real = self.link.fetch_state()
        return [k for k, v in sent.items() if abs(float(real.get(k, -1)) - v) > 0.003]

    # ------------------------------------------------------------------ what the screen and Claude see

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            s, link = self.settings, self.link
            known = bool(link.state)
            pa = self.pa
            measured, line = self._measure(pa) if known else ({}, None)
            preset = s.preset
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
                    status = "fader down" if secs and level is None else "no signal"
                else:
                    status = "on target" if abs(now - target) <= ON_TARGET_DB else "low" if now < target else "high"
                key = self._level_key(p, pa)
                parts.append({"id": p["id"], "name": p["name"], "kind": p["kind"], "channels": p["channels"], "target": target,
                              "now": now, "heard_s": round(secs, 1), "status": status,
                              "muted_in_preset": want_mute, "muted_on_desk": muted,
                              "desk_db": round(self._db(key), 1) if known else None,
                              "desk_is": "fader" if key.endswith("/volume") else "sub send"})
            extras = [{"id": x["id"], "name": x["name"], "muted_in_preset": x["id"] in preset["mutes"],
                       "muted_on_desk": known and self.desk_muted(x)} for x in s.extras]
            low = [{"id": m["id"], "name": m["name"], "muted": link.get(f"aux/ch{m['mix']}/mute") > 0.5,
                    "db": round(self._db(f"aux/ch{m['mix']}/volume"), 1) if known else None} for m in s.low_mixes]
            learned = preset["learned"].get(pa)
            plan = self._plan
            if plan and time.monotonic() - plan.made > PLAN_S:
                plan = self._plan = None
            return {
                "link": {"status": link.status, "detail": link.detail, "drops": link.drops, "settings": len(link.state)},
                "control": self.control, "busy": self.busy, "message": self.message, "signal": known and self.signal(),
                "pa": {"in_use": pa, "on_desk": self.desk_pa() if known else None, "names": PAS},
                "preset": {"id": s.active, "name": preset["name"], "learned_at": learned["at"] if learned else None},
                "presets": [{"id": i, "name": p["name"], "learned": sorted(p["learned"])} for i, p in s.d["presets"].items()],
                "parts": parts, "extras": extras,
                "foh": {"main_db": round(self._db(MAIN), 1) if known else None, "main_muted": link.get("main/ch1/mute") > 0.5,
                        "low": low},
                "ask": {"token": plan.token, "title": plan.title, "lines": plan.lines, "warnings": plan.warnings,
                        "moves_desk": bool(plan.writes)} if plan else None,
                "can_undo": self._undo[-1][0] if self._undo else None,
            }
