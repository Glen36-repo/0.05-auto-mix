"""Match the speakers: left against right, the sub and bass cab against the tops, and whether two of them cancel.

Only sums in here, no desk. Levels are what a speaker gives for the same signal with every fader on the way at 0 dB, so
they don't depend on how PC music was turned up. "Usual" is the sub or cab against the tops on a night that sounded right.
"""

from __future__ import annotations

import math

from . import tune
from .levels import power

Curve = dict[int, float]  # band index to dB

PARTS = {"low": (100, 250), "mid": (315, 2000), "high": (2500, 10000)}
SIDE_DB = 2.0  # left and right further apart than this is worth saying
PART_DB = 3.0  # and one part of the sound this much further out than the rest
CLOSE_DB = 1.0  # sub and cab: don't bother with less
DOWN_DB, UP_DB = -6.0, 3.0  # the most a master moves in one go
CROSS_BANDS = [i for i, f in enumerate(tune.BANDS) if 50 <= f <= 160]
OVERLAP_DB = 12.0  # further apart than this, one of them hardly changes the sum
CANCEL, ADD = -0.3, 0.3


def _mean(vals: list[float]) -> float | None:
    return sum(vals) / len(vals) if vals else None


def level(curve: Curve, lo: float, hi: float) -> float | None:
    return _mean([v for i, v in curve.items() if lo <= tune.BANDS[i] <= hi])


def sides(places: list[tuple[Curve, Curve]]) -> dict[str, float] | None:
    """Right minus left, dB, from places where both were heard: over all, then low, mid and high."""
    def gap(lo: float, hi: float) -> float | None:
        diffs = [r[i] - lt[i] for lt, r in places for i in lt if i in r and lo <= tune.BANDS[i] <= hi]
        return _mean(diffs)

    out = {"all": gap(*tune.CORE["left"])} | {k: gap(*v) for k, v in PARTS.items()}
    return {k: round(v, 1) for k, v in out.items() if v is not None} if out["all"] is not None else None


def sides_text(d: dict[str, float]) -> str:
    """What to do about it, or nothing."""
    if abs(d["all"]) >= SIDE_DB:
        quiet = "Right" if d["all"] < 0 else "Left"
        return f"{quiet} is {abs(d['all']):.1f} dB quieter. If the mic was in the middle, turn that speaker up."
    for k in PARTS:
        if k in d and abs(d[k] - d["all"]) >= PART_DB:
            quiet = "right" if d[k] < d["all"] else "left"
            why = {"high": "Check its horn, and that both tops point the same way.", "mid": "Check that speaker.",
                   "low": "A wall or corner near the other side can do that."}[k]
            return f"The {k}s are {abs(d[k] - d['all']):.0f} dB down on the {quiet}. {why}"
    return ""


def against_tops(speaker: str, places: list[tuple[Curve, list[Curve]]]) -> float | None:
    """The sub or cab's level minus the tops' at the same places, dB."""
    out = []
    for low, tops in places:
        a = level(low, *tune.CORE[speaker])
        b = [x for t in tops if (x := level(t, *tune.CORE["left"])) is not None]
        if a is not None and b:
            out.append(a - sum(b) / len(b))
    return _mean(out)


def move(now: float, want: float) -> tuple[float, float]:
    """(how far to move the master, what's left to go), dB."""
    d = want - now
    if abs(d) < CLOSE_DB:
        return 0.0, 0.0
    step = max(DOWN_DB, min(UP_DB, d))
    return round(step, 1), round(d - step, 1)


def cross(a: Curve, b: Curve, both: Curve) -> dict[str, object]:
    """Do two speakers add up or cancel where they overlap?

    From three levels the phase between them follows, whatever their balance: 1 is together, -1 is opposite.
    """
    got = {}
    for i in both:
        if i in a and i in b and abs(a[i] - b[i]) <= OVERLAP_DB:
            pa, pb = power(a[i]), power(b[i])
            got[i] = max(-1.0, min(1.0, (power(both[i]) - pa - pb) / (2 * math.sqrt(pa * pb))))
    mid = _mean(list(got.values()))
    if mid is None:
        return {"state": "apart", "worst": None, "phase": None}
    state = "cancel" if mid <= CANCEL else "add" if mid >= ADD else "mixed"
    return {"state": state, "worst": tune.BANDS[min(got, key=lambda i: got[i])], "phase": round(mid, 2)}
