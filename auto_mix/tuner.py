"""Tune PA: plays noise through one speaker at a time, listens at the FOH mic, and sets the desk's GEQs when asked.

The desk has 8 GEQs and each says which output it's on. Before trusting that, a short test dip on each one proves that it
really changes the speaker being measured. The band is muted while noise plays; everything is put back afterwards.
"""

from __future__ import annotations

import logging
import re
import threading
import time
from typing import TYPE_CHECKING, Any

from . import speakers, tune
from .levels import power, to_db
from .soundcheck import DOWN_DB

if TYPE_CHECKING:
    from .core import AutoMix

log = logging.getLogger(__name__)

GEQS = 8
SOURCES = 22  # `source` is a place in a list of Main L, Main R, 16 mixes, 4 subgroups
SETTLE_S = 0.35
LOW_S, HIGH_S = 2.0, 0.8  # how long each band is measured, under and over 100 Hz: low noise is lumpier
ACK_S = 2.0
TOO_HOT_DB = -6.0
MAX_POSITIONS = 6
FLAT = "Flat"


class Stopped(Exception):
    pass


class Tuner:
    def __init__(self, app: AutoMix) -> None:
        self.app = app
        self.clear()
        self.running = ""
        self.progress = 0.0
        self.note = ""
        self.ack = 0

    def clear(self) -> None:
        self.data: dict[str, dict[str, Any]] = {}  # speaker: positions, after
        self.geq: dict[str, int] = {}  # speaker: the GEQ proved to be on it
        self.linked: set[frozenset[int]] = set()
        self.applied = False
        self.pa = ""

    # ------------------------------------------------------------------ what is where

    def _names(self) -> dict[str, str]:
        return {"left": "LEFT TOP", "right": "RIGHT TOP"} | {m["id"]: m["name"] for m in self.app.settings.low_mixes}

    def _source(self, speaker: str) -> int:
        mixes = {m["id"]: m["mix"] for m in self.app.settings.low_mixes}
        return {"left": 1, "right": 2}.get(speaker) or 2 + mixes[speaker]

    def _candidates(self, speaker: str) -> list[int]:
        """The GEQs that could be on this speaker, likeliest first. Left and right might be the other way round."""
        src = {n: round(self.app.link.get(f"geq/ch{n}/source") * SOURCES) for n in range(1, GEQS + 1)
               if f"geq/ch{n}/source" in self.app.link.state}
        want = [self._source(speaker)] + ([3 - self._source(speaker)] if speaker in ("left", "right") else [])
        return [n for w in want for n, s in src.items() if s == w]

    def _geq(self, speaker: str) -> int | None:
        return self.geq.get(speaker) or next(iter(self._candidates(speaker)), None)

    def may_write(self, key: str) -> bool:
        m = re.fullmatch(r"geq/ch(\d+)/(gain\d+|on)", key)
        return bool(m) and any(int(m[1]) in self._candidates(s) for s in self._names())  # type: ignore[index]

    def _gains(self, n: int) -> dict[int, float]:
        """What the GEQ is doing now, dB for each band."""
        if self.app.link.get(f"geq/ch{n}/on") < 0.5:
            return dict.fromkeys(range(31), 0.0)
        return {i: tune.geq_db(self.app.link.get(f"geq/ch{n}/gain{i + 1}", 0.5)) for i in range(31)}

    # ------------------------------------------------------------------ measuring

    def problem(self, speaker: str) -> str:
        """Why this speaker can't be tuned, or nothing."""
        link, name = self.app.link, self._names()[speaker]
        if not self._candidates(speaker):
            return f"No GEQ on the desk is set to {name}."
        if speaker in ("left", "right"):
            return ""
        if self.app.desk_pa() != "own":
            return "Only on 0.05 FOH."
        mix = self._source(speaker) - 2
        if all(link.get(f"line/ch{c}/aux{mix}") <= 0.01 for c in self.app._noise_channels()):
            return f"PC music isn't turned up in {name}. Turn that send up on the desk first."
        if self.app._db(f"aux/ch{mix}/volume") <= DOWN_DB:
            return f"{name} is all the way down."
        return ""

    def ask_measure(self, wanted: list[str], page: str) -> None:
        from .core import MAIN, Plan, Refused

        app = self.app
        app._ready()
        pa = app.desk_pa()
        if pa is None:
            raise Refused("The desk isn't set for 0.05 FOH or House FOH. Pick one first.")
        names = self._names()
        if not wanted or not set(wanted) <= set(names):
            raise Refused("Pick at least one speaker.")
        for s in wanted:
            if p := self.problem(s):
                raise Refused(p)
        if app.settings.d["mic"]["channel"] is None:
            raise Refused("No FOH mic chosen.")
        if p := app.mic_problem():
            if "feed back" in p or "turned up in" in p:
                raise Refused(p)
        chans = app._noise_channels()
        if not chans or app._db(f"line/ch{chans[0]}/volume") <= DOWN_DB or app._db(MAIN) <= DOWN_DB:
            raise Refused("PC music or Main is all the way down.")
        if app.link.get("main/ch1/mute") > 0.5:
            raise Refused("Main is muted.")
        if app.signal():
            raise Refused("Someone is playing. Tuning needs a quiet room.")
        if pa != self.pa:
            self.clear()
            self.pa = pa
        if not self.applied and any(len(self.data.get(s, {}).get("positions", ())) >= MAX_POSITIONS for s in wanted):
            raise Refused("That's plenty of places. Apply it, or start again.")
        secs = sum(SETTLE_S + 0.2 + self._time(i) for s in wanted for i in tune.bands_for(s)) + 4 * len(wanted)
        what = "Check the result" if self.applied else f"Measure place {self._places() + 1}"
        plan = Plan(f"{what}?", go="Start", done="Measuring. Quiet please.", then=lambda: self._start(wanted, page))
        plan.lines = [f"Noise through {', '.join(names[s] for s in wanted)}, about {secs / 60:.0f} min {secs % 60:.0f} s"
                      if secs >= 60 else f"Noise through {', '.join(names[s] for s in wanted)}, about {secs:.0f} s",
                      "The band is muted while it runs. It all goes back after"]
        if any(s not in self.geq for s in wanted):
            plan.lines.append("One GEQ band dips for a moment, to prove which GEQ is on which speaker")
        warn = app.noise_goes_to()
        if warn:
            plan.warnings.append(f"The noise also goes to: {', '.join(warn)}. In-ears out first.")
        fx = [k for k in ("FXA", "FXB", "FXC", "FXD") if any(app.link.get(f"line/ch{c}/{k}") > 0.01 for c in chans)]
        if fx:
            plan.warnings.append("PC music is turned up in the effects. Mute Reverb and Delay first, or they smear the result.")
        app._plan = plan

    def _places(self) -> int:
        return max((len(d["positions"]) for d in self.data.values()), default=0)

    @staticmethod
    def _time(band: int) -> float:
        return LOW_S if tune.BANDS[band] < 100 else HIGH_S

    def _start(self, wanted: list[str], page: str) -> None:
        self.app._cancel.clear()
        self.app.busy = "measuring the speakers"
        self.running, self.progress, self.note = "Listening to the quiet room", 0.0, ""
        threading.Thread(target=self._work, args=(wanted, page), name="tune", daemon=True).start()

    def _wait(self, sec: float) -> None:
        app, end = self.app, time.monotonic() + sec
        while time.monotonic() < end:
            loud, raw = app.mic_level(0.3), app._mic_raw(0.3)
            if raw is not None and raw > TOO_HOT_DB:
                raise Stopped("Stopped: the mic is overloading. Turn the noise or the mic's gain down.")
            if loud is not None and not app.mic_problem() and loud > app.settings.preset["ceiling"]:
                raise Stopped(f"Stopped: louder than {app.settings.preset['ceiling']:.0f} dB at the mic.")
            if app._cancel.wait(0.03):
                raise Stopped("Stopped.")
            if not app.link.live:
                raise ConnectionError("the desk isn't connected")

    def _play(self, side: str, band: int, page: str) -> None:
        """Ask the screen for one band of noise and wait until it says it's playing."""
        n = self.app.noise["n"] + 1
        self.app.noise = {"on": True, "side": side, "page": page, "band": tune.BANDS[band], "n": n}
        end = time.monotonic() + ACK_S
        while self.ack < n:
            if time.monotonic() > end:
                raise Stopped("The app's window didn't play the noise. Keep it open and on this page.")
            self._wait(0.03)
        self._wait(SETTLE_S)

    def _listen(self, sec: float) -> tuple[float, float]:
        """(mic, what the desk was sending) over this long, average dB."""
        tap: list[tuple[float, float, dict[int, float]]] = []
        self.app.tap = tap
        try:
            self._wait(sec)
        finally:
            self.app.tap = None
        if len(tap) < 3:
            raise Stopped("The desk's meters stopped. Try again.")
        sent = [to_db(sum(power(x) for x in c.values())) for _, _, c in tap]
        return speakers.average([m for _, m, _ in tap]), speakers.average(sent)

    def _work(self, wanted: list[str], page: str) -> None:
        app = self.app
        link, chans = app.link, app._noise_channels()
        outs = {o["id"]: o for o in speakers.outputs(chans, app.settings.low_mixes)}
        routes = sorted({k for o in outs.values() for k in o["on"]})
        mutes = [k for p in app.settings.parts for k in app._mute_keys(p)]
        music = [f"line/ch{c}/mute" for c in chans]
        dips = [f"geq/ch{n}/{k}" for s in wanted if s not in self.geq for n in self._candidates(s)
                for k in (f"gain{tune.BANDS.index(tune.CHECK_BAND[s]) + 1}", "on")]
        before = {k: link.get(k) for k in routes + music + dips + mutes}  # put back in this order: the band last
        names, got = self._names(), dict[str, dict[int, float]]()
        total = sum(len(tune.bands_for(s)) for s in wanted)
        done = 0
        try:
            for k in mutes:
                link.write(k, 1.0)
            for k in routes + music:
                link.write(k, 0.0)
            self._wait(1.0)
            room, _ = self._listen(1.5)
            for s in wanted:
                o = outs[s]
                for k in o["on"]:
                    link.write(k, 1.0)
                if s not in self.geq:
                    self.running = f"{names[s]}: finding its GEQ"
                    self._prove(s, o["side"], page, room)
                gains, heard = self._gains(self.geq[s]), dict[int, float]()
                for i in tune.bands_for(s):
                    self.running = f"{names[s]}  {_hz(tune.BANDS[i])}"
                    self._play(o["side"], i, page)
                    mic, sent = self._listen(self._time(i))
                    done += 1
                    self.progress = done / total
                    if sent < -60:
                        raise Stopped("No noise reached the desk on PC music. Is the PC's sound going to the desk?")
                    if mic - room >= tune.SNR_DB:
                        real = to_db(power(mic) - power(room))
                        heard[i] = real - sent - tune.mic_error(app.settings.d["mic"].get("cal"), tune.BANDS[i]) - (
                            0.0 if self.applied else gains[i])
                app.noise = app.noise | {"on": False}
                self._wait(0.4)
                for k in o["on"]:
                    link.write(k, 0.0)
                if len(heard) < 5:
                    raise Stopped(f"{names[s]} is too quiet over the room. Turn PC music up, or check the speaker.")
                got[s] = heard
            for s, heard in got.items():
                d = self.data.setdefault(s, {"positions": [], "after": None})
                if self.applied:
                    d["after"] = heard
                else:
                    d["positions"].append(heard)
            places = self._places()
            if self.applied:
                self.note = "Happy with it? Save it for this venue. Undo puts the old GEQs back."
            else:
                self.note = f"Place {places} done. " + (
                    "Move the mic a metre or two and measure again." if places < 3 else "Set the GEQs, or do another place.")
        except Stopped as e:
            self.note = str(e)
        except (OSError, ValueError) as e:
            log.exception("measuring failed")
            self.note = f"Lost the desk part way: {e}. Check the mutes and PC music on the desk."
        finally:
            app.noise = app.noise | {"on": False}
            time.sleep(0.3)  # let the noise die before anything opens
            self.note = app.put_back(before) or self.note
            self.running = ""
            app.busy = ""
            app.say(self.note)

    def _prove(self, s: str, side: str, page: str, room: float) -> None:
        """Dip one band of the GEQ and hear whether this speaker drops."""
        link, name = self.app.link, self._names()[s]
        i = tune.BANDS.index(tune.CHECK_BAND[s])
        taken = {n for other, n in self.geq.items() if other != s}
        for n in [c for c in self._candidates(s) if c not in taken]:
            key, on = f"geq/ch{n}/gain{i + 1}", f"geq/ch{n}/on"
            was, was_on = link.get(key, 0.5), link.get(on)
            others = {m: link.get(f"geq/ch{m}/gain{i + 1}", 0.5) for m in range(1, GEQS + 1) if m != n}
            try:
                link.write(on, 1.0)
                self._play(side, i, page)
                loud, _ = self._listen(1.0)
                if loud - room < tune.SNR_DB:
                    raise Stopped(f"{name} is too quiet over the room. Turn PC music up, or check the speaker.")
                link.write(key, max(0.0, was + tune.CHECK_DIP_DB / tune.GEQ_RANGE_DB))
                self._wait(SETTLE_S + 0.3)
                dipped, _ = self._listen(1.0)
                for m, v in others.items():
                    if abs(link.get(f"geq/ch{m}/gain{i + 1}", 0.5) - v) > 0.05:
                        self.linked.add(frozenset((n, m)))
            finally:
                link.write(key, was)
                link.write(on, was_on)
            log.info("%s: GEQ %d dipped %.1f dB, heard %.1f dB", name, n, -tune.CHECK_DIP_DB, loud - dipped)
            if loud - dipped >= tune.CHECK_MIN_DB:
                self.geq[s] = n
                self._wait(0.3)
                return
        raise Stopped(f"Changing the GEQ made no difference to {name}. Check which GEQ is on it in Universal Control.")

    # ------------------------------------------------------------------ the answer

    def _together(self) -> bool:
        """Left and right share one GEQ setting on the desk."""
        return frozenset((self.geq.get("left", 0), self.geq.get("right", 0))) in self.linked

    def suggestions(self) -> dict[str, dict[str, Any]]:
        out = {s: tune.suggest(s, d["positions"]) for s, d in self.data.items() if d["positions"]}
        if self._together() and {"left", "right"} <= set(out):
            both = tune.suggest("left", self.data["left"]["positions"] + self.data["right"]["positions"])
            for s in ("left", "right"):
                out[s]["gains"] = both["gains"]
        return out

    def ask_apply(self) -> None:
        from .core import Plan, Refused

        app = self.app
        app._ready()
        if app.desk_pa() != self.pa:
            raise Refused("The PA has changed since. Measure again.")
        got = {s: x["gains"] for s, x in self.suggestions().items() if x["gains"]}
        if not got:
            raise Refused("Measure first.")
        low = [m["id"] for m in app.settings.low_mixes]
        if len(low) == 2 and frozenset(self.geq.get(x, 0) for x in low) in self.linked:
            got = {s: g for s, g in got.items() if s not in low}
            if not got:
                raise Refused("The sub and bass cab share one GEQ setting on the desk. Unlink them there first.")
        plan = Plan("Set the GEQs?", done="GEQs set.")
        for s, gains in got.items():
            self._add(plan, self.geq[s], [gains.get(i, 0.0) for i in range(31)])
            cut, up = [g for g in gains.values() if g < 0], [g for g in gains.values() if g > 0]
            most = min(gains, key=lambda i: gains[i])
            line = f"{self._names()[s]}: {len(cut)} bands cut, {len(up)} lifted"
            if cut:
                line += f". Most: \u2212{-gains[most]:.1f} dB at {_hz(tune.BANDS[most])}"
            plan.lines.append(line)
        if self._places() < 3:
            plan.warnings.append(f"Only {self._places()} mic place{'s' if self._places() > 1 else ''} so far. Three or more is "
                                 "safer: one spot is mostly that spot.")

        def then() -> None:
            self.applied, self.note = True, "Leave the mic where it is and press Check it."
            for d in self.data.values():
                d["after"] = None

        if not plan.writes:
            raise Refused("The GEQs are already set like this.")
        plan.then = then
        app._offer(plan)

    def undone(self) -> None:
        """The old GEQs are back. What was measured still stands."""
        self.applied, self.note = False, "The old GEQs are back." if self.data else ""
        for d in self.data.values():
            d["after"] = None

    def _add(self, plan: Any, n: int, gains: list[float], on: float = 1.0) -> None:
        link = self.app.link
        for i, db in enumerate(gains):
            key, want = f"geq/ch{n}/gain{i + 1}", round(tune.geq_raw(db), 5)
            if abs(link.get(key, 0.5) - want) > 0.002:
                (plan.off if want < link.get(key, 0.5) else plan.on)[key] = want
        if abs(link.get(f"geq/ch{n}/on") - on) > 0.5:
            plan.on[f"geq/ch{n}/on"] = on

    # ------------------------------------------------------------------ one tune for each venue

    def save(self, name: str) -> None:
        from .core import Refused

        name = " ".join(name.split())[:30]
        if not name or name.lower() == FLAT.lower():
            raise Refused("Give it the venue's name.")
        if not self.app.link.live:
            raise Refused("The desk isn't connected.")
        geqs = {s: n for s in self._names() if (n := self._geq(s))}
        self.app.settings.d["tunes"][name] = {"at": time.time(), "geq": {
            s: {"on": self.app.link.get(f"geq/ch{n}/on"),
                "gains": [round(tune.geq_db(self.app.link.get(f"geq/ch{n}/gain{i}", 0.5)), 2) for i in range(1, 32)]}
            for s, n in geqs.items()}}
        self.app.settings.save()
        self.app.say(f"GEQs saved as {name}.")

    def ask_load(self, name: str) -> None:
        from .core import Plan, Refused

        self.app._ready()
        saved = self.app.settings.d["tunes"].get(name)
        if name != FLAT and saved is None:
            raise Refused("No such tune.")
        plan = Plan(f"Set the GEQs {'flat' if name == FLAT else 'for ' + name}?", done=f"GEQs set: {name}.", then=self.clear)
        for s in self._names():
            n = self._geq(s)
            want: dict[str, Any] | None = {"on": self.app.link.get(f"geq/ch{n}/on"), "gains": [0.0] * 31}
            if saved is not None:
                want = saved["geq"].get(s)
            if n and want:
                was = len(plan.writes)
                self._add(plan, n, want["gains"], want["on"])
                if len(plan.writes) > was:
                    plan.lines.append(f"{self._names()[s]}: {len(plan.writes) - was} changes")
        if not plan.writes:
            self.app.say(f"The GEQs are already set {'flat' if name == FLAT else 'for ' + name}.")
            return
        self.app._offer(plan)

    def forget(self, name: str) -> None:
        if self.app.settings.d["tunes"].pop(name, None) is not None:
            self.app.settings.save()
            self.app.say(f"{name} removed. The desk hasn't changed.")

    # ------------------------------------------------------------------ for the screen

    def view(self) -> dict[str, Any]:
        got, rows = self.suggestions(), []
        for s, name in self._names().items():
            d, x = self.data.get(s), got.get(s)
            after = {}
            if d and d["after"] and x and x["bands"]:
                # line it up with the first curve over the middle, so the shapes can be compared
                lo, hi = tune.CORE[s]
                core = [i for i in x["bands"] if i in d["after"] and lo <= tune.BANDS[i] <= hi] or list(d["after"])
                diff = sum(d["after"][i] - x["target"].get(i, 0.0) for i in core) / len(core)
                after = {i: round(v - diff, 1) for i, v in d["after"].items() if i in x["bands"]}
            n = self._geq(s)
            now = self._gains(n) if n else {}
            row = {"id": s, "name": name, "problem": self.problem(s), "places": len(d["positions"]) if d else 0, "geq": n,
                   "proved": s in self.geq, "now": _list({i: round(v, 1) for i, v in now.items()}),
                   "curve": None, "target": None, "gains": None, "after": None, "off_before": None, "off_after": None}
            if x and x["bands"]:
                row |= {k: _list(x[k]) for k in ("curve", "target", "gains")}
                row["off_before"] = round(tune.unevenness(x["curve"], x["target"]), 1)
            if x and after:
                row["after"] = _list(after)
                row["off_after"] = round(tune.unevenness(after, x["target"]), 1)
            rows.append(row)
        return {"bands": tune.BANDS, "speakers": rows, "running": self.running, "progress": round(self.progress, 3),
                "note": self.note, "places": self._places(), "applied": self.applied, "together": self._together(),
                "tunes": [{"name": k, "at": v["at"]} for k, v in self.app.settings.d["tunes"].items()],
                "mic_file": bool(self.app.settings.d["mic"].get("cal"))}


def _list(d: dict[int, float]) -> list[float | None]:
    return [d.get(i) for i in range(31)]


def _hz(f: float) -> str:
    return f"{f / 1000:g} kHz" if f >= 1000 else f"{f:g} Hz"
