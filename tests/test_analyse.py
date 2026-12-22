from __future__ import annotations

import random

from auto_mix.analyse import analyse
from auto_mix.speakers import compare


def band(seconds=60, **change):
    rng = random.Random(3)
    base = {"stew": -22.0, "chris": -22.0, "gtr": -16.0, "gtr2": -16.0, "drums": -18.0} | change.pop("levels", {})
    swing = change.pop("swing", {})
    solo = change.pop("solo", 0.0)
    out = []
    for i in range(seconds * 10):
        t, f = i / 10, {}
        for n, lv in base.items():
            if n in ("stew", "chris"):
                f[n] = lv + (swing.get(n, 2.0) * (1 if int(t) % 2 else -1)) if t % 6 < 4 else -45.0
            else:
                f[n] = lv + (solo if n == "gtr" and 20 <= t < 32 else 0.0)
            f[n] += rng.uniform(-.5, .5)
        out.append(f)
    return out


def parts(**fader):
    kinds = {"stew": "vox", "chris": "vox", "gtr": "gtr", "gtr2": "gtr", "drums": "drums"}
    targets = {"stew": 0.0, "chris": 0.0, "gtr": -5.0, "gtr2": -5.0, "drums": -4.4}
    pan = {"gtr": 0.0, "gtr2": 1.0}
    faders = {"stew": -0.0, "chris": -0.0, "gtr": -10.8, "gtr2": -10.8, "drums": -8.2} | fader
    return [{"id": n, "name": n.upper(), "kind": k, "target": targets[n], "fader": faders[n], "pan": pan.get(n), "muted": False}
            for n, k in kinds.items()]


def ids(a):
    return [f["id"] for f in a["finds"]]


def test_a_good_mix_has_nothing_to_fix():
    a = analyse(band(), parts())
    assert a["enough"] and ids(a) == [], a
    assert [v["name"] for v in a["vocals"]] == ["STEW", "CHRIS"] and [g["side"] for g in a["guitars"]] == ["left", "right"]


def test_a_low_singer_is_found_and_the_fix_is_right():
    a = analyse(band(levels={"chris": -25.0}), parts())
    assert ids(a) == ["level:chris"]
    assert 2.4 < a["finds"][0]["moves"]["chris"] < 3.6 and "below" in a["finds"][0]["title"]
    # turned up on the desk instead: nothing to find
    assert ids(analyse(band(levels={"chris": -25.0}), parts(chris=3.0))) == []


def test_uneven_singer_gets_advice_not_a_fader_move():
    a = analyse(band(swing={"chris": 6.0}), parts(chris=-2.0))
    even = [f for f in a["finds"] if f["id"] == "even:chris"]
    assert even and even[0]["moves"] == {} and "compression" in even[0]["fix"]


def test_guitars_meet_in_the_middle():
    a = analyse(band(levels={"gtr": -13.0}), parts())
    f = next(f for f in a["finds"] if f["id"] == "guitars")
    assert f["moves"]["gtr"] < 0 < f["moves"]["gtr2"] and abs(f["moves"]["gtr"] + f["moves"]["gtr2"]) < .01
    assert not [i for i in ids(a) if i.startswith("level:gtr")]  # said once, not three times


def test_a_solo_is_not_counted_as_too_loud():
    a = analyse(band(solo=5.0), parts())
    assert "guitars" not in ids(a) and 4 < a["guitars"][0]["solo"] < 6


def test_wireless_hiss_is_left_out():
    rng, frames = random.Random(4), band()
    for f in frames[300:]:
        f["stew"] = -19.8 + rng.uniform(-1.6, 2.0)  # his mic is off for the second half
    a, ref = analyse(frames, parts()), analyse(band(), parts())
    v, w = a["vocals"][0], ref["vocals"][0]
    assert v["name"] == "STEW" and abs(v["level"] - w["level"]) < 0.8 and ids(a) == ids(ref)


def test_not_enough_playing():
    assert analyse(band(5), parts())["enough"] is False and analyse([], parts())["enough"] is False


def test_speakers_are_compared_with_the_tops_so_the_mic_can_move():
    usual = {"left": -40.0, "right": -40.0, "sub": -35.0, "cab": -38.0}
    assert compare({k: v - 6 for k, v in usual.items()}, usual) == {"left": 0, "right": 0, "sub": 0, "cab": 0}
    assert compare(usual | {"sub": -43.0}, usual)["sub"] == -8
