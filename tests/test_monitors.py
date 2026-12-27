"""Monitor mixes: learning them, touching them up, and a soundcheck going back to them, on the pretend desk."""

from __future__ import annotations

import re

import pytest

import auto_mix.core as core
import auto_mix.soundcheck as sc
from auto_mix.core import Refused
from auto_mix.desk.scale import fader_db, fader_raw

from .conftest import do, wait
from .test_auto import own, quick, run  # noqa: F401


@pytest.fixture(autouse=True)
def fast(monkeypatch):
    monkeypatch.setattr(core, "LEARN_S", 3.0)
    monkeypatch.setattr(sc, "MON_UP_S", 12.0)
    monkeypatch.setattr(sc, "MON_DOWN_S", 12.0)


def learn(app):
    wait(lambda: all(app.levels.average(p["channels"], p["kind"] == "vox")[1] > 4 for p in app.settings.parts
                     if p["id"] in ("stew", "chris", "jamie", "bass", "jamie_gtr", "chris_gtr", "drums")), 30, "heard everyone")
    do(app, app.ask_learn)
    return app.settings.preset["monitors"]


def view(app, mix):
    return next(m for m in app.snapshot()["learned"]["monitors"] if m["id"] == mix)


def sends(desk, mix):
    return {k: fader_db(v) for k, v in desk.values.items() if re.fullmatch(rf"line/ch\d+/aux{mix}", k) and v > 0}


def test_learn_saves_every_monitor_and_writes_nothing(app, desk):
    saved = learn(app)
    assert desk.writes == [] and {"3", "5", "9"} <= set(saved) and not {"11", "12"} & set(saved)
    stew = saved["3"]["sends"]["stew"]
    assert stew["send"] == stew["was"] == pytest.approx(sends(desk, 3)["line/ch1/aux3"], abs=0.1) and stew["level"] is not None
    assert view(app, "3")["name"] == "Glen IEM"


def test_touching_up_and_going_back(app, desk):
    first = learn(app)["3"]["sends"]["bass"]["was"]
    app.touch_up("send", "bass", first - 2, "3")
    v = view(app, "3")["sends"]["bass"]
    assert v["send"] == pytest.approx(first - 2) and v["was"] == first
    app.touch_up("send", "bass", None, "3")
    assert view(app, "3")["sends"]["bass"]["send"] == first
    row = next(r for r in app.snapshot()["learned"]["rows"] if r["id"] == "stew")
    app.touch_up("target", "stew", row["target"] + 1)
    app.touch_up("fader", "stew", row["fader"] - 2)
    app.touch_up("pan", "stew", 20)
    now = next(r for r in app.snapshot()["learned"]["rows"] if r["id"] == "stew")
    assert now["target"] == row["target"] + 1 and now["target_was"] == row["target"]
    assert now["fader"] == pytest.approx(row["fader"] - 2, abs=0.1) and now["fader_was"] == row["fader"] and now["pan"] == 20
    for what in ("target", "fader", "pan"):
        app.touch_up(what, "stew", None)
    assert next(r for r in app.snapshot()["learned"]["rows"] if r["id"] == "stew") == row
    for bad in (("send", "bass", 0.0, "7"), ("send", "nobody", 0.0, "3"), ("pan", "stew", 900.0, ""), ("mute", "stew", 1.0, "")):
        with pytest.raises(Refused):
            app.touch_up(*bad)
    app.forget_monitor("3")
    assert view(app, "3")["at"] is None and desk.writes == []
    with pytest.raises(Refused):
        app.forget_monitor("3")


def test_a_soundcheck_goes_back_to_the_monitors_and_undo_puts_them_back(app, desk):
    own(app, desk)
    saved = learn(app)
    # Stew was much louder that night, so gets all of the 3 dB a singer may. The bass is touched up, and Stew's been
    # turned well down in Chris's since.
    saved["3"]["sends"]["stew"]["level"] += 7
    app.touch_up("send", "bass", saved["3"]["sends"]["bass"]["was"] - 3, "3")
    want = {"line/ch1/aux3": saved["3"]["sends"]["stew"]["send"] + 3, "line/ch6/aux3": saved["3"]["sends"]["bass"]["send"]}
    down = sends(desk, 5)["line/ch1/aux5"] - 7
    want["line/ch1/aux5"] = down + 3
    desk.move("line/ch1/aux5", fader_raw(down))
    wait(lambda: abs(app._db("line/ch1/aux5") - down) < 0.1)
    before, n = dict(desk.values), len(desk.writes)
    run(app)
    assert app.check.state == "locked", app.message
    for k, v in want.items():
        assert fader_db(desk.values[k]) == pytest.approx(v, abs=1.2), k
    # only sends that were already up, in mixes that are monitors, and nothing else about a monitor
    wrote = {k for k, _ in desk.writes[n:]}
    mons = {k for k in wrote if re.search(r"/aux(?!1[12]$)\d+$", k)}
    assert mons and all(before[k] > 0 and re.fullmatch(r"line/ch\d+/aux[1-9]\d*", k) for k in mons)
    assert not [k for k in wrote if re.match(r"aux/ch(?!1[12]/)", k) or re.search(r"assign_aux(?!1[12]$)|pan", k)]
    app.undo()
    wait(lambda: not app.busy)
    assert all(desk.values[k] == pytest.approx(before[k], abs=2e-3) for k in mons)


def test_monitors_are_left_alone_when_asked_renamed_or_not_learned(app, desk):
    own(app, desk)
    saved = learn(app)
    for m in saved.values():
        for s in m["sends"].values():
            s["send"] -= 3
    app.ask_soundcheck("fly", monitors=False)
    assert app.check is None or not app.check.monitors
    n = len(desk.writes)
    app.link.state["aux/ch3/username"] = "Someone else"
    wait(lambda: any(m["name"] == "Someone else" for m in app.monitor_mixes()))
    app.forget_monitor("5")
    run(app)
    wrote = {k for k, _ in desk.writes[n:]}
    assert not [k for k in wrote if k.endswith(("/aux3", "/aux4", "/aux5", "/aux6"))]
    assert [k for k in wrote if k.endswith("/aux9")]


def test_a_mix_that_isnt_pre1_is_left_alone(app, desk):
    desk.move("aux/ch3/auxpremode", 0.5)
    wait(lambda: not next(m for m in app.monitor_mixes() if m["id"] == "3")["pre1"])
    assert "3" not in learn(app)
