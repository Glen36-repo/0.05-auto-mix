"""How loud each part really is: an average over the last while that ignores gaps and single hits.

Same idea as broadcast loudness: average the energy, drop the silence, then drop anything more than 10 dB under that
average. Peaks don't decide it, so drums and vocals can be compared.
"""

from __future__ import annotations

import math
import threading
from collections import deque

WINDOW_S = 15.0
SILENCE_DB = -55.0
RELATIVE_DB = 10.0


def power(db: float) -> float:
    return 10 ** (db / 10)


def to_db(pw: float) -> float:
    return 10 * math.log10(pw) if pw > 0 else -120.0


def percentile(vals: list[float], p: float) -> float:
    v = sorted(vals)
    return v[min(len(v) - 1, int(p / 100 * len(v)))]


def loudness(frames: list[float]) -> float | None:
    """Average loudness of dB frames: silence dropped, then anything more than 10 dB under the average."""
    loud = [power(f) for f in frames if f > SILENCE_DB]
    if not loud:
        return None
    floor = sum(loud) / len(loud) * power(-RELATIVE_DB)
    kept = [f for f in loud if f >= floor]
    return to_db(sum(kept) / len(kept))


PLAYING_DB = -50.0  # quieter than this is never playing or singing
SPILL_DB = 10.0  # a voice has to be this far over what leaks into the mic between lines


def proper(vals: list[float], vocal: bool) -> float:
    """The level above which a part is really being played or sung, from its own recent levels (dB).

    Singers: well over the spill, which is what the mic hears in the gaps between lines.
    Everyone else: within 12 dB of their loud playing, so noodling and tuning don't count.
    """
    if not vals:
        return 0.0
    return max(PLAYING_DB, percentile(vals, 10) + SPILL_DB if vocal else percentile(vals, 95) - 12.0)


HISS_S = 4.0
HISS_DB = 4.5
LOUD_HISS_DB = -35.0  # louder than this, it's worth saying the mic may be off. Quieter is just spill


def hiss(vals: list[float], per_s: float) -> list[bool]:
    """Which frames are steady noise, not a voice. `per_s`: frames a second.

    A wireless receiver whose mic is switched off can put out hiss as loud as the singer: STEW's sat at -20 dB on the real
    desk, never moving more than 4 dB in 8 seconds. Nobody sings that evenly for 4 seconds.
    """
    out = [False] * len(vals)
    n, hop = round(HISS_S * per_s), max(1, round(per_s))
    if n < 10:
        return out
    for i in range(0, len(vals) - n + 1, hop):
        w = sorted(vals[i:i + n])
        if w[n // 2] > PLAYING_DB and w[int(n * 0.95)] - w[int(n * 0.05)] < HISS_DB:
            out[i:i + n] = [True] * n
    # the hops may stop short of the newest frames
    if out and len(vals) > n:
        w = sorted(vals[-n:])
        if w[n // 2] > PLAYING_DB and w[int(n * 0.95)] - w[int(n * 0.05)] < HISS_DB:
            out[-n:] = [True] * n
    return out


class Levels:
    def __init__(self, window_s: float = WINDOW_S) -> None:
        self.window_s = window_s
        self._hist: dict[int, deque[tuple[float, float]]] = {}
        self._raw: dict[int, deque[float]] = {}  # the same moments, straight off the preamps: what the monitors get
        self._lock = threading.Lock()

    def add(self, t: float, levels: dict[int, float], raw: dict[int, float] | None = None) -> None:
        with self._lock:
            for ch, db in levels.items():
                h, r = self._hist.setdefault(ch, deque()), self._raw.setdefault(ch, deque())
                h.append((t, db))
                r.append((raw or {}).get(ch, -120.0))
                while h and t - h[0][0] > self.window_s:
                    h.popleft()
                    r.popleft()

    def clear(self) -> None:
        with self._lock:
            self._hist.clear()
            self._raw.clear()

    def average(self, channels: list[int], vocal: bool = False) -> tuple[float | None, float]:
        """(average dBFS after processing, seconds of real playing) for one part's channels together."""
        with self._lock:
            hists = [list(self._hist.get(c, ())) for c in channels]
        n = min((len(h) for h in hists), default=0)
        if n < 2:
            return None, 0.0
        hists = [h[-n:] for h in hists]
        span = hists[0][-1][0] - hists[0][0][0]
        frames = [to_db(sum(power(h[i][1]) for h in hists)) for i in range(n)]
        if vocal and span > 0:
            frames = [-120.0 if h else f for f, h in zip(frames, hiss(frames, n / span), strict=True)]
        return loudness(frames), span * sum(f > SILENCE_DB for f in frames) / n

    def preamp(self, channels: list[int], vocal: bool = False) -> float | None:
        """Average level straight off the preamps, only while the part is really being played or sung."""
        with self._lock:
            hists = [list(self._hist.get(c, ())) for c in channels]
            raws = [list(self._raw.get(c, ())) for c in channels]
        n = min((len(h) for h in hists), default=0)
        if n < 2:
            return None
        span = hists[0][-1][0] - hists[0][-n][0]
        after = [to_db(sum(power(h[i - n][1]) for h in hists)) for i in range(n)]
        raw = [to_db(sum(power(r[i - n]) for r in raws)) for i in range(n)]
        noise = hiss(after, n / span) if vocal and span > 0 else [False] * n
        cut = proper([a for a, h in zip(after, noise, strict=True) if not h], vocal)
        return loudness([r for a, r, h in zip(after, raw, noise, strict=True) if not h and a >= cut])

    def hissing(self, channel: int, above: float = LOUD_HISS_DB) -> bool:
        """Is this mic only putting out steady noise right now, louder than `above`?"""
        with self._lock:
            h = list(self._hist.get(channel, ()))
        h = [x for x in h if h[-1][0] - x[0] <= HISS_S + 0.5]
        span = h[-1][0] - h[0][0] if h else 0.0
        return span >= HISS_S and h[-1][1] > above and hiss([db for _, db in h], len(h) / span)[-1]

    def playing(self, channels: list[int], last_s: float = 2.0) -> bool:
        with self._lock:
            for c in channels:
                h = self._hist.get(c)
                if h and any(db > SILENCE_DB for t, db in reversed(h) if h[-1][0] - t <= last_s):
                    return True
        return False
