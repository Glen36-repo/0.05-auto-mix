"""StudioLive value scales, measured on the band's 24R (firmware 3.4.0.111374, 22/12/2026).

Every setting travels as a float 0-1. `raw` below is that float. See docs/DESK.md for the measurements.
"""

from __future__ import annotations

import math

OFF_DB = -84.0
TOP_DB = 10.0
# (raw, dB) read off Universal Control while the desk reported raw. The curve is straight between points.
FADER = (
    (0.0, OFF_DB), (0.0011, -77.9), (0.0449, -50.9), (0.1429, -40.73), (0.2703, -29.23), (0.3707, -20.52),
    (0.4710, -11.82), (0.4920, -10.0), (0.5483, -7.78), (0.6255, -4.74), (0.7375, -0.34), (0.7461, 0.0),
    (0.8031, 2.25), (0.8803, 5.29), (1.0, TOP_DB),
)


def _interp(x: float, pts: list[tuple[float, float]]) -> float:
    if x <= pts[0][0]:
        return pts[0][1]
    for (x0, y0), (x1, y1) in zip(pts, pts[1:], strict=False):
        if x <= x1:
            return y0 + (y1 - y0) * (x - x0) / (x1 - x0)
    return pts[-1][1]


def fader_db(raw: float) -> float:
    return _interp(raw, list(FADER))


def fader_raw(db: float) -> float:
    return _interp(db, [(d, r) for r, d in FADER])


def meter_db(value: int) -> float:
    """A 16-bit meter value (0-65535, linear) in dBFS."""
    return 20 * math.log10(value / 65535) if value > 0 else -120.0
