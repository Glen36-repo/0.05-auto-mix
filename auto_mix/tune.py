"""Tune PA: from what the mic hears in each GEQ band to a safe GEQ setting. Only sums in here, no desk.

The noise is one third-octave band at a time. A band's response is the mic's level minus the level the desk was feeding the
speaker, so the PC's sound card and the music channel's own processing cancel out.
"""

from __future__ import annotations

import math
import re
from collections.abc import Sequence
from typing import Any

from .levels import percentile

BANDS = [20, 25, 31.5, 40, 50, 63, 80, 100, 125, 160, 200, 250, 315, 400, 500, 630, 800, 1000, 1250, 1600, 2000, 2500, 3150, 4000,
         5000, 6300, 8000, 10000, 12500, 16000, 20000]
# which bands each speaker is asked to play, and which it's judged by
RANGE = {"left": (50, 16000), "right": (50, 16000), "sub": (31.5, 160), "cab": (40, 4000)}
CORE = {"left": (250, 4000), "right": (250, 4000), "sub": (40, 125), "cab": (80, 1000)}
CHECK_BAND = {"left": 1000, "right": 1000, "sub": 63, "cab": 125}  # where a test dip shows the GEQ really is on that speaker
CHECK_DIP_DB = -6.0
CHECK_MIN_DB = 2.5
CUT_DB, BOOST_DB, TOP_BOOST_DB = -6.0, 3.0, 1.5  # the most a band may move; the last one is for 8 kHz and up
STRENGTH = 0.8  # neighbouring GEQ bands add up, so go a little less than the sums say
GEQ_RANGE_DB = 30.0  # raw 0 to 1 is -15 to +15 dB
SNR_DB = 8.0  # a band has to be this far over the room
# a natural live sound: some weight at the bottom, easing off at the top
CURVE = [(63, 6.0), (125, 4.5), (250, 2.0), (1000, 0.0), (4000, -2.0), (8000, -3.5), (16000, -6.0)]


def geq_db(raw: float) -> float:
    return (raw - 0.5) * GEQ_RANGE_DB


def geq_raw(db: float) -> float:
    return db / GEQ_RANGE_DB + 0.5


def bands_for(speaker: str) -> list[int]:
    lo, hi = RANGE[speaker]
    return [i for i, f in enumerate(BANDS) if lo <= f <= hi]


def _log_interp(f: float, pts: Sequence[tuple[float, float]]) -> float:
    if f <= pts[0][0]:
        return pts[0][1]
    for (f0, v0), (f1, v1) in zip(pts, pts[1:], strict=False):
        if f <= f1:
            return v0 + (v1 - v0) * math.log(f / f0) / math.log(f1 / f0)
    return pts[-1][1]


def target(speaker: str, f: float) -> float:
    """Tops get the live curve. The sub and cab only need to be even: how loud they are is set by their masters."""
    return _log_interp(f, CURVE) if speaker in ("left", "right") else 0.0


def parse_mic_file(text: str) -> list[list[float]]:
    """A measuring mic's calibration file: lines of frequency and dB. Anything else in it is ignored."""
    pts = []
    for line in text.splitlines():
        m = re.match(r"\s*([\d.]+)[\s,;]+(-?[\d.]+)", line)
        if m:
            try:
                f, db = float(m[1]), float(m[2])
            except ValueError:
                continue
            if 5 <= f <= 40000 and abs(db) <= 30:
                pts.append([f, db])
    pts.sort()
    if len(pts) < 10 or pts[0][0] > 100 or pts[-1][0] < 10000:
        raise ValueError("that doesn't look like a mic calibration file: it needs frequencies and dB from low to high")
    return pts


def mic_error(cal: list[list[float]] | None, f: float) -> float:
    return _log_interp(f, [(a, b) for a, b in cal]) if cal else 0.0


def suggest(speaker: str, positions: list[dict[int, float]]) -> dict[str, Any]:
    """positions: band index to response with the GEQ flat, one dict for each place the mic stood.

    Returns the average curve and the target, both around 0, and the GEQ setting to try (dB for each band it may touch).
    """
    seen = sorted(i for i in bands_for(speaker) if all(i in p for p in positions))
    if not positions or len(seen) < 5:
        return {"bands": [], "curve": {}, "target": {}, "gains": {}}
    mean = {i: sum(p[i] for p in positions) / len(positions) for i in seen}
    spread = {i: math.sqrt(sum((p[i] - mean[i]) ** 2 for p in positions) / len(positions)) for i in seen}
    lo, hi = CORE[speaker]
    core = [i for i in seen if lo <= BANDS[i] <= hi] or seen
    err = {i: mean[i] - target(speaker, BANDS[i]) for i in seen}
    # sit a little under the middle, so there is more cutting than boosting
    base = percentile([err[i] for i in core], 40)
    err = {i: err[i] - base for i in seen}
    # the speaker's own limits: where it has rolled off, leave it alone
    usable = [i for i in seen if err[i] > -10.0]
    first, last = (min(usable), max(usable)) if usable else (0, -1)
    gains: dict[int, float] = {}
    for n, i in enumerate(seen):
        if not first <= i <= last:
            continue
        near = [max(err[j], -3.0) for j in seen[max(0, n - 1):n + 2]]  # a hole next door is no reason to boost here
        smooth = (sum(near) + max(err[i], -8.0)) / (len(near) + 1)
        want = -smooth * STRENGTH / (1 + (spread[i] / 4.0) ** 2)  # places that disagree are the room, not the speaker
        if want > 0 and (err[i] < -8.0 or max(near) - err[i] > 6.0):
            want = 0.0  # a hole: boosting it only works the amp
        top = TOP_BOOST_DB if BANDS[i] >= 8000 else BOOST_DB
        if speaker in ("left", "right") and BANDS[i] <= 125:
            top = 0.0  # bass is the sub's job
        want = round(max(CUT_DB, min(top, want)) * 2) / 2
        gains[i] = want if abs(want) >= 1.0 else 0.0
    return {"bands": seen, "curve": {i: round(mean[i] - base, 1) for i in seen},
            "target": {i: round(target(speaker, BANDS[i]), 1) for i in seen}, "gains": gains}


def unevenness(curve: dict[int, float], tgt: dict[int, float]) -> float:
    """How far the curve strays from the target, dB (average distance once lined up)."""
    if not curve:
        return 0.0
    d = [curve[i] - tgt[i] for i in curve]
    mid = percentile(d, 50)
    return sum(abs(x - mid) for x in d) / len(d)
