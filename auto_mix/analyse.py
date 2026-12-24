"""Analyse: what the desk's meters say that ears might miss. Vocal levels and evenness, left and right guitars.

Works on the last few minutes of playing, measured before the faders, so it can be asked for at any time.
Only levels: tone and clarity need the USB audio (stage 4).
"""

from __future__ import annotations

from typing import Any

from .levels import hiss, loudness, percentile, power, proper, to_db

ENOUGH_S = 15.0
LEVEL_DB = 1.0
SPREAD_DB = 9.0
GUITARS_DB = 1.5
SOLO_DB, SOLO_S = 3.0, 4.0


def _blocks(vals: list[float], n: int) -> list[float]:
    return [to_db(sum(power(x) for x in vals[i:i + n]) / n) for i in range(0, len(vals) - n + 1, n)]


def _minus(v: float) -> str:
    return "0.0" if abs(v) < 0.05 else f"{v:+.1f}".replace("-", "\u2212")


def analyse(frames: list[dict[str, float]], parts: list[dict[str, Any]], frame_s: float = 0.1) -> dict[str, Any]:
    """frames: part id to dB, one every `frame_s`. parts: id, name, kind, target, fader (dB), pan (0 to 1 or None), muted."""
    parts = [p for p in parts if not p["muted"] and p["fader"] > -60]
    band = [p for p in parts if p["kind"] != "vox"]
    need = max(1, -(-len(band) // 2))
    cuts = {p["id"]: proper([f[p["id"]] for f in frames], False) for p in band}
    playing = [f for f in frames if not band or sum(f[p["id"]] >= cuts[p["id"]] for p in band) >= need]
    seconds = len(playing) * frame_s
    out: dict[str, Any] = {"seconds": round(seconds), "enough": seconds >= ENOUGH_S, "vocals": [], "guitars": [], "finds": []}
    if not out["enough"]:
        return out

    heard: dict[str, dict[str, float]] = {}
    for p in parts:
        vals = [f[p["id"]] for f in playing]
        if p["kind"] == "vox":
            vals = [v for v, h in zip(vals, hiss(vals, 1 / frame_s), strict=True) if not h]
        cut = proper(vals, p["kind"] == "vox")
        good = [v for v in vals if v >= cut]
        level = loudness(good)
        if level is None or len(good) * frame_s < 5.0:
            continue
        info = {"level": level}
        if p["kind"] == "vox":
            lines = _blocks(good, max(1, round(0.4 / frame_s)))  # 0.4 s, about a word
            info |= {"quiet": percentile(lines, 10), "loud": percentile(lines, 90)}
        elif p["kind"] == "gtr":
            secs = _blocks(good, max(1, round(1 / frame_s)))
            rhythm = percentile(secs, 40)
            solo = [s for s in secs if s >= rhythm + SOLO_DB]
            if len(solo) >= SOLO_S and len(solo) < len(secs) / 2:  # a solo or boost: not part of the rhythm level
                info |= {"level": loudness([s for s in secs if s < rhythm + SOLO_DB]) or level, "solo": to_db(
                    sum(power(s) for s in solo) / len(solo)) - rhythm}
        heard[p["id"]] = info
    base = [p for p in band if p["id"] in heard] or [p for p in parts if p["id"] in heard]
    if not base:
        return out | {"enough": False}
    line = to_db(sum(power(heard[p["id"]]["level"] + p["fader"]) for p in base) / sum(power(p["target"]) for p in base))

    def now(p: dict[str, Any], what: str = "level") -> float:
        return heard[p["id"]][what] + p["fader"] - line

    finds: list[dict[str, Any]] = out["finds"]

    def level_find(p: dict[str, Any]) -> None:
        off = now(p) - p["target"]
        if abs(off) > LEVEL_DB:
            move = max(-6.0, min(6.0, -off))
            finds.append({"id": f"level:{p['id']}", "value": round(off, 1),
                          "moves": {p["id"]: round(move, 1)}, "now": {p["id"]: now(p)},
                          "title": f"{p['name']} sits {abs(off):.1f} dB {'below' if off < 0 else 'above'} target",
                          "fix": f"Fix: move the fader from {_minus(p['fader'])} to {_minus(p['fader'] + move)} dB. "
                                 "Keep: make this the target."})

    singers = [p for p in parts if p["kind"] == "vox" and p["id"] in heard]
    for p in singers:
        spread = now(p, "loud") - now(p, "quiet")
        out["vocals"].append({"id": p["id"], "name": p["name"], "target": p["target"], "level": round(now(p), 1),
                              "quiet": round(now(p, "quiet"), 1), "loud": round(now(p, "loud"), 1), "spread": round(spread, 1)})
        level_find(p)
    for v in out["vocals"]:
        others = [o["spread"] for o in out["vocals"] if o is not v]
        if v["spread"] >= SPREAD_DB and (not others or v["spread"] >= min(others) + 3.0):
            than = f" The steadiest singer only varies {min(others):.0f}." if others else ""
            finds.append({"id": f"even:{v['id']}", "value": v["spread"], "moves": {}, "now": {},
                          "title": f"{v['name']}\u2019s quiet lines drop {v['spread']:.0f} dB below the loud ones",
                          "fix": f"More compression on the desk would even it out.{than} "
                                 "This version doesn\u2019t change compression."})

    guitars = [p for p in parts if p["kind"] == "gtr" and p["id"] in heard]
    pair = guitars
    if len(guitars) > 2:  # the two that are panned apart
        pair = [p for p in guitars if p["pan"] is not None and abs(p["pan"] - 0.5) > 0.05][:2]
    if len(pair) == 2:
        if all(p["pan"] is not None for p in pair):
            pair.sort(key=lambda p: p["pan"])
        a, b = pair
        for p in pair:
            out["guitars"].append({"id": p["id"], "name": p["name"], "level": round(now(p), 1), "target": p["target"],
                                   "side": "" if p["pan"] is None else "left" if p["pan"] < 0.45 else "right" if p["pan"] > 0.55
                                   else "centre", "solo": round(heard[p["id"]].get("solo", 0.0), 1)})
        gap = (now(a) - a["target"]) - (now(b) - b["target"])
        if abs(gap) > GUITARS_DB:
            loud, soft = (a, b) if gap > 0 else (b, a)
            half = min(6.0, abs(gap) / 2)
            finds.append({"id": "guitars", "value": round(gap, 1),
                          "moves": {loud["id"]: -round(half, 1), soft["id"]: round(half, 1)},
                          "now": {a["id"]: now(a), b["id"]: now(b)},
                          "title": f"{loud['name']} is {abs(gap):.1f} dB louder than {soft['name']}, against their targets",
                          "fix": f"Fix: {loud['name']} down {half:.1f} dB, {soft['name']} up {half:.1f}. "
                                 "Keep: make this the target."})
        else:
            for p in pair:
                level_find(p)
        if all(p["pan"] is not None for p in pair) and abs(a["pan"] + b["pan"] - 1.0) > 0.1:
            finds.append({"id": "pan", "value": round((a["pan"] + b["pan"] - 1.0) * 10, 1), "moves": {}, "now": {},
                          "title": "The guitars aren\u2019t panned evenly",
                          "fix": f"{a['name']} is at {a['pan'] * 100:.0f} %, {b['name']} at {b['pan'] * 100:.0f} %. "
                                 "Even would add up to 100. Set them on the desk, then Learn keeps them in the preset."})
    else:
        for p in guitars:
            level_find(p)
    return out
