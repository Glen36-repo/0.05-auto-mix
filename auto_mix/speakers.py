"""Speaker check: noise out of one speaker at a time, measured at the FOH mic. Our own PA only.

The noise comes out of the PC, into the desk on PC music. This module says what to route where and makes sense of the
levels. It changes no speaker level: it only reports what is quieter than usual.
"""

from __future__ import annotations

from typing import Any

from .levels import power, to_db

HEARD_DB = 6.0  # over the quiet room
ODD_DB = 3.0
NOISE_DBFS = -30.0


def outputs(channels: list[int], low_mixes: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Each speaker: which side the noise plays on, and the switches that send it there."""
    left, right = channels[0], channels[-1]
    out = [{"id": "left", "name": "LEFT TOP", "side": "left", "on": [f"line/ch{left}/lr"], "sends": []},
           {"id": "right", "name": "RIGHT TOP", "side": "right", "on": [f"line/ch{right}/lr"], "sends": []}]
    for m in low_mixes:
        out.append({"id": m["id"], "name": m["name"], "side": "both",
                    "on": [f"line/ch{c}/assign_aux{m['mix']}" for c in channels],
                    "sends": [f"line/ch{c}/aux{m['mix']}" for c in channels]})
    return out


def average(levels: list[float]) -> float:
    return to_db(sum(power(x) for x in levels) / len(levels)) if levels else -120.0


def compare(measured: dict[str, float], usual: dict[str, float] | None) -> dict[str, float]:
    """How each speaker differs from usual, against the tops, so the mic's position doesn't matter."""
    if not usual:
        return {}

    def rel(d: dict[str, float]) -> dict[str, float]:
        tops = [d[k] for k in ("left", "right") if k in d]
        return {k: v - average(tops) for k, v in d.items()} if tops else {}

    a, b = rel(measured), rel(usual)
    return {k: round(a[k] - b[k], 1) for k in a if k in b}
