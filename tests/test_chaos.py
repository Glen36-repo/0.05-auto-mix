"""Random bands doing random things. Whatever happens, the limits hold and it ends sensibly."""

from __future__ import annotations

import random

import pytest

from auto_mix.desk.scale import fader_db, fader_raw
from auto_mix.soundcheck import LIMIT_DB, TOP_DB, Overall

from .test_soundcheck import CH, FADERS, TARGETS, Band


@pytest.mark.parametrize("seed", range(60))
def test_limits_hold_whatever_the_band_does(seed):
    r = random.Random(seed)
    only = r.sample(list(TARGETS), r.randint(1, len(TARGETS)))
    o = Overall(r.uniform(85, 100), 100.0, {"main/ch1/volume": r.uniform(-25, 3)}) if r.random() < 0.6 else None
    main = fader_db(fader_raw(next(iter(o.faders.values())))) if o else 0.0
    b = Band(r.choice(["fly", "steps"]), o, {n: r.choice([FADERS[n], r.uniform(-40, 5), -84.0]) for n in only},
             {n: r.uniform(-15, 5) for n in only}, sorted(only, key=list(TARGETS).index))
    for n in only:
        b.levels[n] += r.uniform(-12, 10)
    if o:
        b.room += r.uniform(-10, 10)
    touched = set()
    for _ in range(40):
        b.on = {n for n in only if r.random() < 0.75}
        b.play(r.uniform(1, 12))
        if b.sc.state != "running":
            break
        n, what = r.choice(only), r.random()
        try:
            if what < 0.1:
                b.sc.skip(n)
            elif what < 0.2:
                b.sc.redo(n)
            elif what < 0.3:
                b.sc.set_mode(r.choice(["fly", "steps"]))
            elif what < 0.4 and b.sc.mode == "steps":
                r.choice([b.sc.skip_step, b.sc.redo_step, lambda: b.sc.go_to(r.randint(0, 9))])()
            elif what < 0.5:
                key, raw = f"line/ch{CH[n]}/volume", fader_raw(r.uniform(-30, 0))
                b.desk[key] = raw
                b.sc.fader_moved(key, raw)
                touched.add(n)
                b.slack = 1.1  # see ECHO_S
            elif what < 0.55:
                b.t += r.uniform(1, 30)  # the link dropped
        except ValueError:
            pass
        assert b.sc.view()["prompt"]["big"]
    for n in only:
        if n not in touched:
            start = b.start[f"line/ch{CH[n]}/volume"]
            assert abs(b.fader(n) - fader_db(start)) <= LIMIT_DB + 0.1
            assert b.fader(n) <= max(TOP_DB, fader_db(start)) + 0.1
    if o:
        now = fader_db(b.desk["main/ch1/volume"])
        assert abs(now - main) <= LIMIT_DB + 0.1 and now <= max(TOP_DB, main) + 0.1
