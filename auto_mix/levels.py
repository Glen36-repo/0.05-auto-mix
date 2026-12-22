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


class Levels:
    def __init__(self, window_s: float = WINDOW_S) -> None:
        self.window_s = window_s
        self._hist: dict[int, deque[tuple[float, float]]] = {}
        self._lock = threading.Lock()

    def add(self, t: float, levels: dict[int, float]) -> None:
        with self._lock:
            for ch, db in levels.items():
                h = self._hist.setdefault(ch, deque())
                h.append((t, db))
                while h and t - h[0][0] > self.window_s:
                    h.popleft()

    def clear(self) -> None:
        with self._lock:
            self._hist.clear()

    def average(self, channels: list[int]) -> tuple[float | None, float]:
        """(average dBFS after processing, seconds of real playing) for one part's channels together."""
        with self._lock:
            hists = [list(self._hist.get(c, ())) for c in channels]
        n = min((len(h) for h in hists), default=0)
        if n < 2:
            return None, 0.0
        hists = [h[-n:] for h in hists]
        span = hists[0][-1][0] - hists[0][0][0]
        frames = [sum(power(h[i][1]) for h in hists) for i in range(n)]
        loud = [f for f in frames if f > power(SILENCE_DB)]
        if not loud:
            return None, 0.0
        floor = sum(loud) / len(loud) * power(-RELATIVE_DB)
        kept = [f for f in loud if f >= floor]
        return to_db(sum(kept) / len(kept)), span * len(loud) / n

    def playing(self, channels: list[int], last_s: float = 2.0) -> bool:
        with self._lock:
            for c in channels:
                h = self._hist.get(c)
                if h and any(db > SILENCE_DB for t, db in reversed(h) if h[-1][0] - t <= last_s):
                    return True
        return False
