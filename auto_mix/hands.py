"""Moves someone makes by hand from the tablet: faders, mutes, monitors, effects, pan, EQ and compression.

- Nothing here moves by itself. Every write is one press or one finger on the tablet, and needs Control on.
- Kinds of change the real desk hasn't been shown to take stay off until `ask_try` has tried them on it, amps off.
- A running soundcheck treats it as a hand on the desk's own fader.
- A fader takes everything that belongs to it along: both sides of a pair, and on our own PA the sub and cab with Main.
"""

from __future__ import annotations

import logging
import threading
import time
from collections import deque
from collections.abc import Callable
from typing import TYPE_CHECKING, Any

from .desk import strip
from .desk.scale import OFF_DB, TOP_DB, fader_db, fader_raw, meter_db

if TYPE_CHECKING:
    from .core import AutoMix

log = logging.getLogger(__name__)

KINDS = {"sends": "how much of a channel goes to a monitor, the sub or the cab", "monitors": "monitor levels and mutes",
         "fx": "effects levels, and how much goes to them", "pan": "pan", "main_mute": "mute on MAIN", "eq": "EQ",
         "comp": "compression"}
LOW_DB = -60.0  # below this a fader counts as off
SAME_MOVE_S = 2.5  # moves of one thing this close together are one Undo
TRUST_S = 1.5  # the desk repeats faders back late: for this long, what was just sent is what it's at
ECHO_S = 5.0
GROUP_S = 12 * 3600.0  # after that TALK or BREAK is from another night
FX = "ABCDEFGH"


class Hands:
    def __init__(self, app: AutoMix, load: dict[str, Any], save: Callable[[], None]) -> None:
        """`load` is this app's tablet file, `save` writes it: what's been tried, and levels kept for an unmute."""
        self.app, self.d, self._save = app, load, save
        self._keys: set[str] = set()  # touched from the tablet, so also allowed for its Undo
        self._sent: dict[str, tuple[float, float]] = {}
        self._echoes: deque[tuple[float, str, float]] = deque(maxlen=400)
        self._apart: dict[str, dict[str, float]] = {}  # how far a fader's others sit from it, from before it was pulled off
        self._last: tuple[str, float, Any] = ("", 0.0, None)
        # What TALK and BREAK turned off. Kept in the file, so it can all go back on after this app restarts mid-gig
        self._group: dict[str, dict[str, float]] = {n: dict(g["back"]) for n, g in load["group"].items()
                                                    if time.time() - g["at"] < GROUP_S}
        self.trying = ""

    # ------------------------------------------------------------------ what may be written

    def kind(self, key: str) -> str | None:
        """'' for a kind of change the real desk has taken, a name from KINDS for one still to be tried, None: never."""
        s = self.app.settings
        head, _, leaf = key.partition("/ch")
        n, _, leaf = leaf.partition("/")
        low = {str(m["mix"]) for m in s.low_mixes}
        if head == "main":
            return {"volume": "", "mute": "main_mute"}.get(leaf) if n == "1" else None
        if head == "aux" and leaf in ("volume", "mute"):
            return "" if n in low else "monitors"
        if head == "fxreturn" and leaf in ("volume", "mute"):
            return "" if leaf == "mute" else "fx"
        if head != "line" or not n.isdigit() or int(n) == s.d["mic"]["channel"] or not 1 <= int(n) <= 24:
            return None
        if leaf in ("volume", "mute") or leaf in {f"assign_aux{m}" for m in low}:
            return ""
        if leaf.startswith("aux") and leaf[3:].isdigit():
            own = any(p.get("sub_only") and int(n) in p["channels"] for p in s.parts)
            return "" if own and leaf[3:] in low else "sends"
        if leaf[:2] == "FX" and leaf[2:] in tuple(FX):
            return "fx"
        if leaf == "pan":
            return "pan"
        if leaf in strip.KEYS.values() or leaf in strip.SWITCHES.values():
            return leaf.split("/")[0]
        return None

    def ready_for(self, kind: str | None) -> bool:
        return kind == "" or (kind is not None and kind in self.d["tried"])

    def untried(self) -> list[str]:
        return [KINDS[k] for k in KINDS if k not in self.d["tried"]]

    def may_write(self, key: str) -> bool:
        return key in self._keys

    # ------------------------------------------------------------------ the desk now

    def _now(self, key: str) -> float:
        got = self._sent.get(key)
        if got and time.monotonic() - got[1] < TRUST_S:
            return got[0]
        return self.app.link.get(key)

    def ours(self, key: str, raw: float) -> bool:
        """The desk repeating a move the tablet made a moment ago, not a new hand on the fader."""
        t = time.monotonic()
        return any(k == key and t - at < ECHO_S and abs(v - raw) < 1e-3 for at, k, v in list(self._echoes))

    def settle(self) -> None:
        """The app is about to move things itself: show what the desk says again."""
        self._sent.clear()

    def _db(self, key: str) -> float:
        return fader_db(self._now(key))

    def items(self) -> list[dict[str, Any]]:
        """Everything with a strip: the band, effects and music, then the desk's other named channels."""
        s, link = self.app.settings, self.app.link
        out = [dict(p) for p in s.parts] + [dict(x) | {"kind": "fx" if x.get("fxreturns") else "music"} for x in s.extras]
        taken = {c for x in out for c in x.get("channels", [])} | {s.d["mic"]["channel"]}
        for c in range(1, 25):
            name = " ".join(str(link.state.get(f"line/ch{c}/username") or "").split())
            if c in taken or not name or name.lower().replace(" ", "") in (f"ch.{c}", f"ch{c}"):
                continue
            pair = c % 2 == 1 and c + 1 not in taken and link.get(f"line/ch{c}/link") > 0.5
            taken |= {c, c + 1} if pair else {c}
            out.append({"id": f"ch{c}", "name": name.upper(), "kind": "spare", "channels": [c, c + 1] if pair else [c]})
        return out

    def _item(self, item: str) -> dict[str, Any]:
        for x in self.items():
            if x["id"] == item:
                return x
        raise self._no("There's no channel like that.")

    def mixes(self) -> list[dict[str, Any]]:
        out = [{"id": "main", "name": "MAIN", "kind": "main", "auxes": []}]
        out += [{"id": f"mon{m['id']}", "name": m["name"].upper(), "kind": "monitor", "auxes": m["auxes"]}
                for m in self.app.monitor_mixes()]
        return out + [{"id": m["id"], "name": m["name"], "kind": "low", "auxes": [m["mix"]]} for m in self.app.settings.low_mixes]

    def _mix(self, mix: str) -> dict[str, Any]:
        for m in self.mixes():
            if m["id"] == mix:
                return m
        raise self._no("There's no mix like that.")

    def _keys_for(self, mix: dict[str, Any], x: dict[str, Any] | None) -> list[str]:
        """The desk faders behind one of the tablet's: the first is the one shown. x None is the mix's own level."""
        app = self.app
        if x is None:
            return app._masters(app.pa) if mix["kind"] == "main" else [f"aux/ch{a}/volume" for a in mix["auxes"]]
        if mix["kind"] != "main":
            keys = [f"line/ch{c}/aux{a}" for c in x.get("channels", []) for a in mix["auxes"]]
        elif x.get("fxreturns"):
            keys = [f"fxreturn/ch{r}/volume" for r in x["fxreturns"]]
        elif x.get("sub_only"):
            lead = app._level_key(x, app.pa)
            keys = [lead] + [k for k in app._fader_keys(x, app.pa) if k != lead]
        else:
            keys = [f"line/ch{c}/volume" for c in x["channels"]]
        return [k for k in keys if k in app.link.state]

    def _fx_keys(self, x: dict[str, Any], effect: dict[str, Any]) -> list[str]:
        return [k for c in x.get("channels", []) for r in effect["fxreturns"]
                if (k := f"line/ch{c}/FX{FX[r - 1]}") in self.app.link.state]

    # ------------------------------------------------------------------ writing

    @staticmethod
    def _no(why: str) -> Exception:
        from .core import Refused

        return Refused(why)

    def _put(self, what: str, values: dict[str, float], *, quiet: Callable[[str, float], bool] | None = None) -> None:
        app = self.app
        if not app.link.live:
            raise self._no("The desk isn't connected.")
        if app.busy:
            raise self._no(f"Still busy: {app.busy}.")
        if not app.control:
            raise self._no("View only. Turn Control on first.")
        for k in values:
            kind = self.kind(k)
            if kind is None:
                raise self._no("That's not something this app may change.")
            if not self.ready_for(kind):
                raise self._no(f"Not switched on yet: {KINDS[kind]}. Try it on the desk first, in Auto Mix under Tablet.")
        now = {k: self._now(k) for k in values}
        change = {k: v for k, v in values.items() if abs(v - now[k]) > 1e-4}
        if not change:
            return
        label, at, entry = self._last
        t = time.monotonic()
        if not (label == what and t - at < SAME_MOVE_S and app._undo and app._undo[-1] is entry):
            entry = (what, {}, None)
            app._undo.append(entry)
        self._last = (what, t, entry)
        checking = app.check is not None and app.check.state == "running"
        for k in sorted(change, key=lambda k: self._louder(k, change[k], now[k])):
            v = round(change[k], 5)
            entry[1].setdefault(k, now[k])
            self._keys.add(k)
            if checking and app._is_fader(k):
                app._frames.put(("hand", k, v))  # first, so the soundcheck lets go before it moves it again
            app.link.write(k, v)
            self._sent[k] = (v, time.monotonic())
            self._echoes.append((time.monotonic(), k, v))

    @staticmethod
    def _louder(key: str, v: float, now: float) -> bool:
        """Quieter things are written first."""
        return v < 0.5 if key.endswith("/mute") else v > now

    def _fader(self, slot: str, keys: list[str], to: float | None, by: float) -> dict[str, float]:
        """Move the first of `keys` and take the others along, as far apart as they are."""
        db = {k: self._db(k) for k in keys}
        lead = db[keys[0]]
        if lead > LOW_DB:
            self._apart[slot] = {k: v - lead for k, v in db.items() if v > LOW_DB}
        apart = self._apart.get(slot, dict.fromkeys(keys, 0.0))
        want = to if to is not None else (LOW_DB if by > 0 and lead < LOW_DB else lead + by)
        want = min(want, TOP_DB - max(0.0, *apart.values()))
        if want < LOW_DB:
            return dict.fromkeys(keys, 0.0)
        return {k: fader_raw(max(OFF_DB, want + apart[k])) for k in keys if k in apart}

    # ------------------------------------------------------------------ the tablet's buttons

    def do(self, name: str, b: dict[str, Any]) -> None:
        to = None if b.get("to") is None else float(b["to"])
        by = float(b.get("by", 0.0))
        if not abs(by) <= 6 or (to is not None and not -200 <= to <= 200):  # also refuses not-a-number
            raise ValueError("out of range")
        with self.app._lock:
            if name == "fader":
                self.fader(str(b["mix"]), str(b["id"]) if b.get("id") else None, to, by)
            elif name == "fx_send":
                x, effect = self._item(str(b["id"])), self._item(str(b["fx"]))
                keys = self._fx_keys(x, effect) if effect.get("fxreturns") else []
                if not keys:
                    raise self._no(f"{x['name']} can't be sent there.")
                self._put(f"{x['name']} to {effect['name']}", self._fader(f"{x['id']}>{effect['id']}", keys, to, by))
            elif name == "mute":
                self.mute(str(b["mix"]), str(b["id"]) if b.get("id") else None, bool(b["on"]))
            elif name == "pan":
                self.pan(self._item(str(b["id"])), to, by)
            elif name == "knob":
                x, knob = self._item(str(b["id"])), str(b["knob"])
                keys = [f"line/ch{c}/{strip.KEYS[knob]}" for c in x.get("channels", [])]
                raw = to if to is not None else self._now(keys[0]) + by * strip.step(knob)
                self._put(f"{x['name']} {'EQ' if knob[-1].isdigit() else 'compression'}",
                          dict.fromkeys(self._there(keys), max(0.0, min(1.0, raw))))
            elif name == "switch":
                x, which = self._item(str(b["id"])), str(b["which"])
                keys = [f"line/ch{c}/{strip.SWITCHES[which]}" for c in x.get("channels", [])]
                self._put(f"{x['name']} {'compression' if which == 'comp' else 'EQ'}",
                          dict.fromkeys(self._there(keys), float(bool(b["on"]))))
            elif name in ("talk", "break"):
                self.group(name, bool(b["on"]))
            else:
                raise KeyError(name)

    def _there(self, keys: list[str]) -> list[str]:
        if not keys or any(k not in self.app.link.state for k in keys):
            raise self._no("The desk doesn't have that here.")
        return keys

    def fader(self, mix_id: str, item: str | None, to: float | None, by: float) -> None:
        mix, x = self._mix(mix_id), self._item(item) if item else None
        keys = self._keys_for(mix, x)
        name = (x["name"] if x else mix["name"]) + (f" in {mix['name']}" if x and mix["kind"] != "main" else "")
        if not keys:
            raise self._no(f"{name}: the desk has no fader for that.")
        moved = self._fader(f"{mix_id}:{item}", keys, to, by)
        kept = self.d["kept"].get(f"{mix_id}:{item}")
        if x and kept and mix["kind"] != "main" and self._is_kept(kept):  # muted there: change what it comes back to
            lead = fader_db(kept[keys[0]]) if keys[0] in kept else OFF_DB
            db = to if to is not None else lead + by
            self.d["kept"][f"{mix_id}:{item}"] = {k: 0.0 if db < LOW_DB else fader_raw(min(TOP_DB, db)) for k in kept}
            self._save()
            return
        self._put(name, moved)

    def _is_kept(self, kept: dict[str, float]) -> bool:
        return all(self._now(k) < 0.001 for k in kept)

    def mute(self, mix_id: str, item: str | None, on: bool) -> None:
        mix, x, app = self._mix(mix_id), self._item(item) if item else None, self.app
        slot = f"{mix_id}:{item}"
        if x is None:
            if mix["kind"] != "main":
                self._put(f"{mix['name']} mute", {f"aux/ch{a}/mute": float(on) for a in mix["auxes"]})
                return
            # on our own PA the sub and bass cab are part of what everyone hears
            low = [f"aux/ch{m['mix']}/mute" for m in app.settings.low_mixes]
            if on:
                off = [k for k in low if self._now(k) < 0.5]
                self._put("MAIN mute", {"main/ch1/mute": 1.0} | dict.fromkeys(off, 1.0))
                self.d["main_low"] = off
            else:
                self._put("MAIN mute", {"main/ch1/mute": 0.0} | dict.fromkeys(self.d["main_low"], 0.0))
                self.d["main_low"] = []
            self._save()
        elif mix["kind"] == "main":
            self._put(f"{x['name']} mute", self._mutes(x, on))
        else:  # a send has no mute of its own that this app may touch, so it's pulled down and its level kept
            keys = self._keys_for(mix, x)
            if on:
                was = {k: self._now(k) for k in keys if self._now(k) > 0.001}
                if not was:
                    return
                self._put(f"{x['name']} in {mix['name']}", dict.fromkeys(was, 0.0))
                self.d["kept"][slot] = was
            elif slot in self.d["kept"]:
                self._put(f"{x['name']} in {mix['name']}", dict(self.d["kept"][slot]))
                del self.d["kept"][slot]
            self._save()

    def _mutes(self, x: dict[str, Any], on: bool) -> dict[str, float]:
        """A desk mute in Main doesn't stop the sub or cab, so those switches go with it."""
        return dict.fromkeys(self.app._mute_keys(x), float(on)) | dict.fromkeys(self.app._low_sends(x), float(not on))

    def pan(self, x: dict[str, Any], to: float | None, by: float) -> None:
        key = f"line/ch{x['channels'][0]}/pan" if len(x.get("channels", [])) == 1 else ""
        if key not in self.app.link.state or self.app.link.get(key.removesuffix("pan") + "link") > 0.5:
            raise self._no(f"{x['name']} is a stereo pair, so its pan stays.")
        raw = (to + 100) / 200 if to is not None else self._now(key) + by * 0.05
        self._put(f"{x['name']} pan", {key: max(0.0, min(1.0, raw))})

    def is_on(self, name: str) -> bool:
        """TALK or BREAK: on while anything it turned off is still off."""
        off = self._group.get(name)
        return bool(off) and any(self._now(k) > 0.5 for k in off or {} if k.endswith("/mute"))

    def group(self, name: str, on: bool) -> None:
        """TALK turns the effects off. BREAK turns everything but the PC's music off. Off again puts back what was on."""
        items = self.items()
        if not on:
            back = self._group.get(name)
            if back:
                self._put(name.upper(), back)
            self._keep_group(name, None)
            return
        if self.is_on(name):
            return
        if name == "talk":
            quiet = [x for x in items if x.get("fxreturns")]
        else:
            quiet = [x for x in items if x["kind"] != "music"]
        want: dict[str, float] = {}
        for x in quiet:
            if not self.app.desk_muted(x) or any(self._now(k) < 0.5 for k in self.app._mute_keys(x)):
                want |= self._mutes(x, True)
        want = {k: v for k, v in want.items() if (self._now(k) > 0.5) != (v > 0.5)}
        if not want:
            raise self._no("The effects are already off." if name == "talk" else "Everyone is already off.")
        back = {k: self._now(k) for k in want}
        if name == "break":  # and make sure the music is on
            for x in items:
                if x["kind"] == "music" and self.app.desk_muted(x):
                    want |= self._mutes(x, False)
        self._put(name.upper(), want)
        self._keep_group(name, back)

    def _keep_group(self, name: str, back: dict[str, float] | None) -> None:
        self._group.pop(name, None)
        self.d["group"].pop(name, None)
        if back:
            self._group[name] = back
            self.d["group"][name] = {"at": time.time(), "back": back}
        self._save()

    # ------------------------------------------------------------------ what the tablet shows

    def view(self) -> dict[str, Any]:
        app, link = self.app, self.app.link
        with app._lock:
            base: dict[str, Any] = {
                "link": link.status, "control": app.control, "busy": app.busy, "message": app.message,
                "undo": app._undo[-1][0].split(". ")[0].rstrip(".") if app._undo else None,
                "soundcheck": bool(app.check and app.check.state == "running"), "preset": app.settings.preset["name"],
                "ready": {k: self.ready_for(k) for k in KINDS}, "talk": self.is_on("talk"), "break": self.is_on("break")}
            if not link.state:
                return base | {"strips": [], "mixes": []}
            items, mixes = self.items(), []
            fx = [x for x in items if x.get("fxreturns")]
            for m in self.mixes():
                rows = {}
                for x in items:
                    keys = self._keys_for(m, x)
                    if not keys:
                        continue
                    kept = self.d["kept"].get(f"{m['id']}:{x['id']}") if m["kind"] != "main" else None
                    gone = bool(kept) and self._is_kept(kept or {})
                    lead = (kept or {}).get(keys[0], 0.0) if gone else self._now(keys[0])
                    rows[x["id"]] = {"db": round(fader_db(lead), 1), "can": self.ready_for(self.kind(keys[0])),
                                     "mute": gone if m["kind"] != "main" else all(self._now(k) > 0.5 for k in app._mute_keys(x))}
                keys = self._keys_for(m, None)
                mute = "main/ch1/mute" if m["kind"] == "main" else f"aux/ch{m['auxes'][0]}/mute"
                mixes.append({"id": m["id"], "name": m["name"], "kind": m["kind"], "rows": rows,
                              "db": round(self._db(keys[0]), 1), "mute": self._now(mute) > 0.5,
                              "can": self.ready_for(self.kind(keys[0])),
                              "can_mute": self.ready_for(self.kind(mute))})
            return base | {"strips": [self._strip(x, fx) for x in items], "mixes": mixes}

    def _strip(self, x: dict[str, Any], fx: list[dict[str, Any]]) -> dict[str, Any]:
        link, out = self.app.link, {"id": x["id"], "name": x["name"], "kind": x["kind"]}
        if not x.get("channels"):
            return out
        pre = f"line/ch{x['channels'][0]}/"
        if len(x["channels"]) == 1 and pre + "pan" in link.state and link.get(pre + "link") < 0.5:
            out["pan"] = round((self._now(pre + "pan") - 0.5) * 200)
        out["fx"] = [{"id": e["id"], "name": e["name"], "db": round(self._db(k[0]), 1)} for e in fx if (k := self._fx_keys(x, e))]
        out["knobs"] = {n: {"raw": round(self._now(pre + k), 4), "text": strip.text(n, self._now(pre + k))}
                        for n, k in strip.KEYS.items() if pre + k in link.state}
        out["switches"] = {n: self._now(pre + k) > 0.5 for n, k in strip.SWITCHES.items() if pre + k in link.state}
        out["bands"] = {b: strip.TYPES.get(round(link.get(f"{pre}eq/eqtype{b}") * 3), "") for b in strip.BANDS
                        if f"{pre}eq/eqtype{b}" in link.state}
        return out

    def meters(self) -> dict[str, Any]:
        """dBFS. Strips are before their fader, mixes are after theirs."""
        app, now = self.app, time.monotonic()
        base = app.meters()
        recent = [f for f in list(app._live) if now - f[0] < 0.15]
        strips = {x["id"]: round(max(a.get(c, -120.0) for _, a, _ in recent for c in x["channels"]), 1)
                  for x in self.items() if x.get("channels")} if recent else {}
        mixes = {"main": base["main"]} | base["low"]
        for m in self.mixes():
            if m["kind"] == "monitor":
                vals = [meter_db(v) for _, _, rows in recent for a in m["auxes"] for v in rows.get((4, 5), ())[a - 1:a]]
                on = self._now(f"aux/ch{m['auxes'][0]}/mute") < 0.5
                mixes[m["id"]] = round(max(vals) + self._db(f"aux/ch{m['auxes'][0]}/volume"), 1) if vals and on else None
        return {"strips": strips, "mixes": mixes}

    # ------------------------------------------------------------------ trying the new kinds on the desk

    def ask_try(self) -> None:
        """Ask before trying every kind that hasn't been. Glen's rule: on the real desk, with the amps off."""
        from .core import Plan

        app = self.app
        with app._lock:
            app._ready()
            left = [k for k in KINDS if k not in self.d["tried"]]
            if not left:
                raise self._no("Everything has been tried already.")
            if app.signal():
                raise self._no("Someone is playing. Do this with nobody playing and the amps off.")
            channel, monitor = self._spare(), next((m for m in self.mixes() if m["kind"] == "monitor"), None)
            if channel is None or monitor is None:
                raise self._no("It needs a spare channel that's muted, and a monitor mix, to try things on.")
            name = str(app.link.state.get(f"line/ch{channel}/username") or f"channel {channel}")
            plan = Plan("Are the amps off, and the in-ears out?", go="They're off, try it",
                        then=lambda: self._start_try(left, channel, monitor))
            plan.lines = [f"Moves each new control on {name}, {monitor['name']} and MAIN, one at a time",
                          "Reads the desk each time to see it took it, then puts it back", "Takes about a minute. STOP ends it",
                          "What works is switched on for the tablet: " + ", ".join(KINDS[k] for k in left)]
            app._plan = plan

    def _spare(self) -> int | None:
        get, mic = self.app.link.get, self.app.settings.d["mic"]["channel"]
        used = {c for x in self.app.settings.parts + self.app.settings.extras for c in x.get("channels", [])} | {mic}
        return next((c for c in range(1, 25) if c not in used and get(f"line/ch{c}/mute") > 0.5
                     and get(f"line/ch{c}/link") < 0.5), None)

    def _tests(self, kind: str, c: int, monitor: dict[str, Any]) -> list[str]:
        pre, a = f"line/ch{c}/", monitor["auxes"][0]
        fx = [r for x in self.app.settings.extras for r in x.get("fxreturns", [])]
        sound = [pre + k for k in [*strip.KEYS.values(), *strip.SWITCHES.values()]]
        return {
            "sends": [f"{pre}aux{a}"],
            "monitors": [f"aux/ch{a}/mute", f"aux/ch{a}/volume"],
            "fx": [f"{pre}FX{FX[r - 1]}" for r in fx] + [f"fxreturn/ch{r}/volume" for r in fx],
            "pan": [pre + "pan"],
            "main_mute": ["main/ch1/mute"],
            "eq": [k for k in sound if "/eq/" in k],
            "comp": [k for k in sound if "/comp/" in k],
        }[kind]

    def _start_try(self, kinds: list[str], c: int, monitor: dict[str, Any]) -> None:
        self.app._cancel.clear()
        self.app.busy = "trying the tablet's controls"
        threading.Thread(target=self._try, args=(kinds, c, monitor), name="try-controls", daemon=True).start()

    def _try(self, kinds: list[str], c: int, monitor: dict[str, Any]) -> None:
        app, good, bad = self.app, list[str](), list[str]()
        try:
            for kind in kinds:
                if app._cancel.is_set():
                    break
                self.trying = KINDS[kind]
                why = self._try_one(self._tests(kind, c, monitor))
                log.info("tried %s: %s", kind, why or "works")
                (bad if why else good).append(kind if not why else f"{KINDS[kind]} ({why})")
                if why.startswith("not put back"):
                    break
            self.d["tried"] = sorted({*self.d["tried"], *good})
            self._save()
            app.say((f"The tablet can now change: {', '.join(KINDS[k] for k in good)}." if good
                     else "Nothing new was switched on.") + (f" Didn't work, still off: {', '.join(bad)}." if bad else ""))
        except (OSError, ValueError) as e:
            log.exception("trying the tablet's controls failed")
            app.say(f"Lost the desk part way: {e}. Check {monitor['name']}, MAIN's mute and the spare channel on the desk.")
        finally:
            self.trying = app.busy = ""

    def _try_one(self, keys: list[str]) -> str:
        """Move them, look at the desk, put them back, look again. Returns what went wrong, or nothing."""
        app, state = self.app, self.app.link.state
        missing = [k for k in keys if k not in state]
        if missing:
            return f"the desk has no {missing[0]}"
        before = app.link.fetch_state()
        old = {k: float(before[k]) for k in keys}
        # switches flip, everything else moves a little, and a level only ever down unless it's off
        new = {k: 1.0 - round(v) if k.endswith(("/mute", "/on", "allon")) or "bandon" in k
               else v - 0.1 if v >= 0.1 else v + 0.1 for k, v in old.items()}
        self._keys |= set(keys)
        problem = ""
        try:
            for k, v in new.items():
                app.link.write(k, v)
            wrong = app._check(new)
            if wrong:
                problem = f"the desk didn't take {wrong[0]}"
        finally:
            left = app.put_back(old)
        if left:
            return f"not put back: {left}"
        after = app.link.fetch_state()
        moved = [k for k, v in before.items() if isinstance(v, int | float) and isinstance(after.get(k), int | float)
                 and abs(float(after[k]) - float(v)) > 0.003 and not k.endswith(("/clip", "/reduction"))]
        return problem or (f"it also changed {moved[0]}" if moved else "")
