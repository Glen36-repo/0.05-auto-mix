"""A channel's EQ and compressor: what each desk setting (a float 0-1) says on the desk's own screen, and one press of + or -.

EQ gain was read off our 24R (22/12/2026). The rest was measured on a StudioLive 32R with the same firmware by
zarfld/presonus-studiolive-mcp (MIT) and matches what we read: it's for the desk's standard EQ and compressor.
"""

from __future__ import annotations

import math
from collections.abc import Callable


def _ratio(raw: float) -> str:
    if raw >= 0.999:
        return "Limit"
    x = math.log(max(raw, 1e-6) / (1 - raw))
    return f"{1 + math.exp(-0.0647 + 0.9332 * x - 0.0481 * x * x):.1f}:1"


def _hz(raw: float) -> str:
    hz = 36 * 500 ** raw
    return f"{hz / 1000:.1f} kHz" if hz >= 999.5 else f"{hz:.0f} Hz"


def _ms(ms: float) -> str:
    return f"{ms:.0f} ms" if ms >= 10 else f"{ms:.1f} ms"


def _db(db: float) -> str:
    return "0.0 dB" if abs(db) < 0.05 else f"{db:+.1f} dB".replace("-", "\u2212")


TYPES = {0: "Low cut", 1: "Low shelf", 2: "High shelf", 3: "Bell"}
# name on the screen's side: (what it reads, how far one press goes)
KNOBS: dict[str, tuple[Callable[[float], str], float]] = {
    "gain": (lambda r: _db((r - 0.5) * 30), 1 / 30),
    "freq": (_hz, math.log(2 ** (1 / 6)) / math.log(500)),
    "q": (lambda r: f"{min(10.0, max(0.1, 0.0272 * 522 ** r)):.1f}", 0.04),
    "threshold": (lambda r: _db((r - 1) * 56), 1 / 56),
    "ratio": (_ratio, 0.04),
    "makeup": (lambda r: _db(r * 28), 1 / 28),
    "attack": (lambda r: _ms(0.2 + 149.8 * r ** 2.922), 0.04),
    "release": (lambda r: _ms(2.5 + 897.5 * r ** 2.605), 0.04),
}
BANDS = (1, 2, 3, 4)
KEYS = ({f"{k}{b}": f"eq/eq{k}{b}" for k in ("gain", "freq", "q") for b in BANDS}
        | {k: f"comp/{k}" for k in ("threshold", "ratio", "attack", "release")} | {"makeup": "comp/gain"})
SWITCHES = {"eq": "eq/eqallon", "comp": "comp/on"} | {f"band{b}": f"eq/eqbandon{b}" for b in BANDS}


def text(knob: str, raw: float) -> str:
    return KNOBS[knob.rstrip("1234")][0](raw)


def step(knob: str) -> float:
    return KNOBS[knob.rstrip("1234")][1]
