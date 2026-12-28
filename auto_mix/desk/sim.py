"""A pretend StudioLive 24R for tests and for trying the app without the desk.

Speaks the real protocol: sends its state, streams meters over UDP, takes changes and tells the other clients.
The starting values are the band's desk as read on 22/12/2026 (names, faders, routing); the band "plays" on the meters.
"""

from __future__ import annotations

import json
import math
import queue
import random
import re
import socket
import struct
import threading
import time
import zlib
from collections.abc import Callable
from typing import Any

from ..tune import BANDS
from . import protocol as p
from .scale import fader_db

NAMES = {1: "Stew 25a", 2: "CHRIS", 3: "JAMIE", 4: "SPARE", 5: "SPARE 2", 6: "BASS", 7: "JAMIE GTR", 8: "CHRIS GTR", 9: "DRUMS",
         10: "DRUMS", 11: "ACOUSTIC", 12: "STOMP", 13: "SAMPLE PAD", 21: "Lead", 22: "Bass vox", 23: "aux", 24: "AUX"}
VOLUME = {1: .672, 2: .694, 3: .721, 4: .0077, 6: 0.0, 7: .413, 8: .399, 9: .463, 10: .463, 11: .492, 12: .311, 13: .607,
          23: .771, 24: .771}
SUB_SEND = {6: .5296, 8: .0729, 9: .5759, 10: .5759, 23: .7891, 24: .7891}
CAB_SEND = {6: .8118}
# monitors: by mix, by channel. Raw levels, before the desk's processing, are what they get
MONITORS = {3: ("Glen IEM", {1: .53, 2: .69, 3: .69, 6: .60, 7: .42, 8: .42, 9: .48, 10: .48}),
            5: ("Chris", {1: .60, 2: .74, 3: .60, 8: .60}),
            9: ("J Mon", {1: .74, 2: .70, 3: .74, 7: .55})}
MIC = 4  # the measuring mic is plugged into SPARE
# after-processing level each part plays at (dBFS, average) and how jumpy it is
PLAYS = {1: (-22, 4), 2: (-24, 5), 3: (-23, 7), 6: (-17, 2), 7: (-16, 2), 8: (-15.5, 2), 9: (-21, 6), 10: (-21, 6)}


def start_values() -> dict[str, Any]:
    s: dict[str, Any] = {"global/mixer_name": "StudioLive 24R", "global/mixer_version": "3.4.0.111374", "global/auxmutemode": 0.0,
                         "permissions/access_code": "1234", "main/ch1/volume": .3992, "main/ch1/mute": 0.0}
    for c in range(1, 33):
        pre = f"line/ch{c}/"
        s |= {pre + "username": NAMES.get(c, f"Ch. {c}"), pre + "volume": VOLUME.get(c, 0.0), pre + "lr": 1.0, pre + "48v": 0.0,
              pre + "mute": 1.0 if c > 12 and c not in (23, 24) or c == 12 else 0.0, pre + "link": float(c in (9, 10, 23, 24)),
              pre + "preampgain": .2, pre + "pan": {7: 0.0, 8: 1.0, 9: 0.0, 10: 1.0, 23: 0.0, 24: 1.0}.get(c, .5)}
        s |= {pre + f"FX{x}": {1: .45, 2: .45, 3: .45}.get(c, 0.0) if x != "C" else 0.0 for x in "ABCD"}
        s |= {pre + "eq/eqallon": 1.0, pre + "comp/on": float(c < 9), pre + "comp/threshold": .6, pre + "comp/ratio": .5,
              pre + "comp/attack": .3, pre + "comp/release": .4, pre + "comp/gain": 0.0}
        for b, f, t in ((1, .2, 1 / 3), (2, .45, 1.0), (3, .65, 1.0), (4, .85, 2 / 3)):
            s |= {f"{pre}eq/eqgain{b}": .5, f"{pre}eq/eqfreq{b}": f, f"{pre}eq/eqq{b}": .5, f"{pre}eq/eqbandon{b}": 1.0,
                  f"{pre}eq/eqtype{b}": t}
        for a in range(1, 17):
            s[pre + f"assign_aux{a}"] = 1.0
            if a in (3, 9):  # stereo monitor mixes, with pans of their own
                s[pre + f"aux{a}_pan"] = 0.5
            s[pre + f"aux{a}"] = {11: SUB_SEND, 12: CAB_SEND}.get(a, MONITORS.get(a, ("", {}))[1]).get(c, 0.0)
    for a in range(1, 17):
        s |= {f"aux/ch{a}/username": {11: "sub", 12: "Bass Cab"}.get(a, MONITORS.get(a, (f"Aux {a}",))[0]),
              f"aux/ch{a}/mute": float(a in (11, 12)),
              f"aux/ch{a}/volume": {11: .5472, 12: .4104}.get(a, .7), f"aux/ch{a}/auxpremode": 0.0}
    for r, v in enumerate((.4847, .4456, .2811, .2889), 1):
        s |= {f"fxreturn/ch{r}/username": f"FX Ret {'ABCD'[r - 1]}",
              f"fxreturn/ch{r}/volume": v, f"fxreturn/ch{r}/mute": float(r == 4)}
    for n, source in enumerate((1, 2, 13, 14, 15, 16, 17, 18), 1):
        s |= {f"geq/ch{n}/source": source / 22, f"geq/ch{n}/on": float(n < 3), f"geq/ch{n}/ston": 1.0}
        s |= {f"geq/ch{n}/gain{i}": 0.5 for i in range(1, 32)}
    return s


def _sum(dbs: list[float]) -> float:
    return 10 * math.log10(sum(10 ** (x / 10) for x in dbs) + 1e-12)


def _ub(v: Any) -> bytes:
    def text(t: str) -> bytes:
        b = t.encode()
        return b"i" + bytes([len(b)]) + b

    if isinstance(v, dict):
        return b"{" + b"".join(text(k) + _ub(x) for k, x in v.items()) + b"}"
    if isinstance(v, str):
        return b"S" + text(v)
    return b"d" + struct.pack(">f", float(v))


def _tree(flat: dict[str, Any]) -> dict[str, Any]:
    root: dict[str, Any] = {"id": "Synchronize", "children": {}}
    for key, v in flat.items():
        *path, leaf = key.split("/")
        node = root
        for part in path:
            node = node.setdefault("children", {}).setdefault(part, {})
        node.setdefault("values", {})[leaf] = v
    return root


class FakeDesk:
    def __init__(self, *, playing: bool = True, chunked: bool = True, seed: int = 5) -> None:
        self.values = start_values()
        self.playing, self.chunked = playing, chunked
        self.plays = dict(PLAYS)
        self.writes: list[tuple[str, float]] = []
        self.lag = 0.1  # the real desk repeats every change back, to the sender too, about this late
        self._quiet_until = 0.0
        self._out: queue.Queue[tuple[float, bytes]] = queue.Queue()
        self.silent = False  # True: stops sending anything, like a desk that lost its network
        self.noise: Callable[[], dict[str, Any]] = lambda: {"on": False}  # what the PC is playing into PC music
        self.geq_pairs: list[tuple[int, int]] = []  # GEQs that copy each other
        self.dead_speakers: set[str] = set()  # left | right | sub | cab
        self.amps: dict[str, float] = {}  # a speaker turned up or down at its amp, dB
        self.flipped: set[str] = set()  # speakers wired back to front
        self.pans_follow = False  # True: a pan in Main turns the pans in stereo monitor mixes too
        self.ignore: set[str] = set()  # keys the desk takes but does nothing with
        self._rng = random.Random(seed)
        self._clients: dict[socket.socket, tuple[str, int] | None] = {}
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._srv = socket.create_server(("127.0.0.1", 0))
        self.port = self._srv.getsockname()[1]
        self._udp = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)

    def start(self) -> FakeDesk:
        for f in (self._accept, self._meters, self._deliver):
            threading.Thread(target=f, daemon=True).start()
        return self

    def stop(self) -> None:
        self._stop.set()
        self._srv.close()
        self.drop_all()

    def drop_all(self) -> None:
        with self._lock:
            for c in list(self._clients):
                try:
                    c.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass

    def move(self, key: str, value: float) -> None:
        """Someone changes the desk by hand (Universal Control)."""
        self.values[key] = value
        self._tell(key, value)

    def stall(self, seconds: float) -> None:
        """The network hiccups: nothing the desk says arrives for a while, then it all does."""
        self._quiet_until = time.monotonic() + seconds

    # ------------------------------------------------------------------

    def _accept(self) -> None:
        while not self._stop.is_set():
            try:
                c, _ = self._srv.accept()
            except OSError:
                return
            threading.Thread(target=self._client, args=(c,), daemon=True).start()

    def _client(self, c: socket.socket) -> None:
        split = p.Splitter()
        with self._lock:
            self._clients[c] = None
        try:
            while data := c.recv(65536):
                for code, body in split.feed(data):
                    if code == "JM" and json.loads(body[4:]).get("id") == "Subscribe":
                        self._send_state(c)
                    elif code == "UM":
                        self._clients[c] = (c.getpeername()[0], struct.unpack_from("<H", body)[0])
                    elif code == "PV" and (got := p.value_change(body)):
                        self.writes.append(got)
                        if got[0] in self.ignore:
                            continue
                        for key in self._linked(got[0]):
                            self.values[key] = got[1]
                            self._tell(key, got[1])
        except OSError:
            pass
        finally:
            with self._lock:
                self._clients.pop(c, None)
            c.close()

    def _send_state(self, c: socket.socket) -> None:
        z = zlib.compress(_ub(_tree(self.values)))
        if not self.chunked:
            c.sendall(p.packet(b"ZB", b"\0" * 4 + z))
            return
        step = 3000
        for o in range(0, len(z), step):
            part = z[o:o + step]
            c.sendall(p.packet(b"CK", b"\0" * 4 + struct.pack("<III", o, len(z), len(part)) + part))

    def speaker(self, side: str, f: float) -> float:
        """How a pretend speaker colours one band, with its GEQ."""
        bump = {"left": (160, 6.0), "right": (3150, 5.0), "sub": (63, 5.0), "cab": (200, 4.0)}[side]
        low = {"left": 55, "right": 55, "sub": 28, "cab": 40}[side]
        high = {"left": 15000, "right": 15000, "sub": 180, "cab": 5000}[side]
        db = bump[1] * math.exp(-((math.log2(f / bump[0]) / 0.5) ** 2))
        db -= 14 * max(0, math.log2(low / f)) + 14 * max(0, math.log2(f / high))
        src = {"left": 1, "right": 2, "sub": 13, "cab": 14}[side]
        n = next(n for n in range(1, 9) if round(self.values[f"geq/ch{n}/source"] * 22) == src)
        if self.values[f"geq/ch{n}/on"] < 0.5:
            return db
        i = BANDS.index(f) + 1
        g = {j: (self.values.get(f"geq/ch{n}/gain{j}", 0.5) - 0.5) * 30 for j in (i - 1, i, i + 1)}
        return db + g[i] + 0.2 * (g[i - 1] + g[i + 1])

    def _linked(self, key: str) -> list[str]:
        """A linked stereo pair moves together, whichever side is written."""
        if m := re.fullmatch(r"geq/ch(\d+)/(gain\d+|on)", key):
            twins = [b if a == int(m[1]) else a for a, b in self.geq_pairs if int(m[1]) in (a, b)]
            return [key] + [f"geq/ch{t}/{m[2]}" for t in twins]
        if self.pans_follow and re.fullmatch(r"line/ch\d+/pan", key):
            return [key] + [k for k in self.values if k.startswith(key.removesuffix("pan") + "aux") and k.endswith("_pan")]
        m = re.fullmatch(r"line/ch(\d+)/(volume|mute|lr|assign_aux\d+|aux\d+)", key)
        if not m or self.values[f"line/ch{m[1]}/link"] < 0.5:
            return [key]
        c = int(m[1])
        return [key, f"line/ch{c + 1 if c % 2 else c - 1}/{m[2]}"]

    def _tell(self, key: str, value: float) -> None:
        if self.silent:
            return
        if key.endswith("/volume"):  # fader moves come as one block with every fader in it
            rows = {(src, 0): [round(self.values[f"{name}/ch{c}/volume"] * 65535) for c in range(1, n + 1)]
                    for src, name, n in ((0, "line", 32), (2, "fxreturn", 4), (4, "aux", 16), (7, "main", 1))}
            pkt = p.packet(b"MS", self._block(b"fdrs", rows))
        else:
            pkt = p.set_value(key, value)
        self._out.put((time.monotonic() + self.lag, pkt))

    def _deliver(self) -> None:
        while not self._stop.is_set():
            try:
                due, pkt = self._out.get(timeout=0.2)
            except queue.Empty:
                continue
            while (left := max(due, self._quiet_until) - time.monotonic()) > 0 and not self._stop.wait(min(left, 0.05)):
                pass
            with self._lock:
                for c in self._clients:
                    try:
                        c.sendall(pkt)
                    except OSError:
                        pass

    @staticmethod
    def _block(kind: bytes, rows: dict[tuple[int, int], list[int]]) -> bytes:
        vals = [v for r in rows.values() for v in r]
        out, off = kind + b"\0\0" + struct.pack("<H", len(vals)) + struct.pack(f"<{len(vals)}H", *vals) + bytes([len(rows)]), 0
        for (src, stage), r in rows.items():
            out += struct.pack("<BBHH", src, stage, off, len(r))
            off += len(r)
        return out

    def level(self, c: int, t: float) -> float:
        if not self.playing or c not in self.plays:
            return -96.0
        avg, jump = self.plays[c]
        if c in (9, 10):  # hits: loud, then dying away
            return avg + 5 - 16 * ((t * 2) % 1.0)
        if c in (1, 2, 3) and (t * 0.17 + c * 0.21) % 1.0 > 0.7:  # between lines the mic only hears spill
            return -43.0 + self._rng.uniform(-2, 2)
        return avg + jump * 0.5 * math.sin(t * (0.7 + c * 0.13)) + self._rng.uniform(-1, 1)

    def room(self, after: dict[int, float]) -> float:
        """What the measuring mic picks up: the tops, the sub and the bass cab, plus a quiet room."""
        v, out = self.values, 10 ** -7.5
        noise = self.noise()
        band = noise.get("band", 0) if noise["on"] else 0

        waves = {"left": 0.0, "sub": 0.0, "cab": 0.0}  # the same noise from these adds up, or cancels

        def add(side: str, db: float) -> None:
            nonlocal out
            if side in self.dead_speakers:
                return
            db += self.amps.get(side, 0.0) + (self.speaker(side, band) if band else 0.0)
            if band and side in waves:
                waves[side] += 10 ** (db / 20) * (-1 if side in self.flipped else 1)
            else:
                out += 10 ** (db / 10)

        for c, db in after.items():
            pre = f"line/ch{c}/"
            if db < -90 or v[pre + "mute"] > 0.5:
                pass
            elif v[pre + "lr"] > 0.5:
                top = db + fader_db(v[pre + "volume"]) + fader_db(v["main/ch1/volume"])
                if v[pre + "pan"] < 0.9:
                    add("left", top)
                if v[pre + "pan"] > 0.1:
                    add("right", top)
            for mix, side in ((11, "sub"), (12, "cab")):
                if db > -90 and v[f"{pre}assign_aux{mix}"] > 0.5 and v[f"aux/ch{mix}/mute"] < 0.5 and v[f"{pre}aux{mix}"] > 0.01:
                    add(side, db + fader_db(v[f"{pre}aux{mix}"]) + fader_db(v[f"aux/ch{mix}/volume"]))
        return 10 * math.log10(out + sum(waves.values()) ** 2)

    def _meters(self) -> None:
        t0 = time.monotonic()
        while not self._stop.wait(0.05):
            if self.silent:
                continue
            t = time.monotonic() - t0
            after = {c: self.level(c, t) for c in range(1, 33)}
            noise = self.noise()
            if noise["on"]:
                after |= {c: -30.0 for c in {"left": (23,), "right": (24,)}.get(noise["side"], (23, 24))}
            raw = after | {MIC: self.room(after)}
            rows = {(0, stage): [min(65535, round(65535 * 10 ** (lv[c] / 20))) for c in range(1, 33)]
                    for stage, lv in ((0, raw), (5, after))}
            v = self.values
            main = [db + fader_db(v[f"line/ch{c}/volume"]) for c, db in after.items()
                    if db > -90 and v[f"line/ch{c}/lr"] > 0.5 and v[f"line/ch{c}/mute"] < 0.5]
            sums = {(7, 0): [fader_db(v["main/ch1/volume"]) + _sum(main)] * 2, (4, 5): [_sum(
                [db + fader_db(v[f"line/ch{c}/aux{a}"]) for c, db in after.items()
                 if db > -90 and v[f"line/ch{c}/aux{a}"] > 0.01 and v[f"line/ch{c}/assign_aux{a}"] > 0.5]) for a in range(1, 13)]}
            rows |= {k: [min(65535, round(65535 * 10 ** (x / 20))) for x in xs] for k, xs in sums.items()}
            pkt = p.packet(b"MS", self._block(b"levl", rows))
            for addr in list(self._clients.values()):
                if addr:
                    self._udp.sendto(pkt, addr)

