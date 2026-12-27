"""Soundcheck, Analyse, FOH mic and speaker check through the whole app and the pretend desk."""

from __future__ import annotations

import time

import pytest

import auto_mix.soundcheck as sc
from auto_mix.core import Refused
from auto_mix.desk.scale import fader_db

from .conftest import do, wait


@pytest.fixture(autouse=True)
def quick(monkeypatch):
    """The pretend desk plays in real time, so listen for less of it and move faster."""
    monkeypatch.setattr(sc, "NEED_S", {"fly": 2.0, "inst": 1.0, "band": 1.5, "vox": 1.5})
    monkeypatch.setattr(sc, "RATE_DB_S", 12.0)
    monkeypatch.setattr(sc, "FLY_RATE_DB_S", 12.0)
    monkeypatch.setattr(sc, "STEADY_S", 0.6)
    monkeypatch.setattr(sc, "FOH_UP_S", 12.0)
    monkeypatch.setattr(sc, "FOH_DOWN_S", 12.0)


def own(app, desk):
    app.set_control(True)
    do(app, lambda: app.ask_pa("own"))


def mic(app, reading=100.0):
    app.set_mic(4)
    wait(lambda: app._mic_raw(5.0) is not None)
    time.sleep(0.5)
    app.calibrate(reading)


def run(app, mode="fly", skip=("acoustic",)):
    do(app, lambda: app.ask_soundcheck(mode))
    for i in skip:
        app.soundcheck_do("skip", part=i)
    end = time.monotonic() + 40
    while app.check.state == "running":
        assert time.monotonic() < end, [app.snapshot()["soundcheck"][k] for k in ("prompt", "cards", "monitors")]
        time.sleep(0.02)


def test_full_soundcheck_our_pa(app, desk):
    own(app, desk)
    mic(app, 93.0)
    before = dict(desk.values)
    run(app)
    assert app.check.state == "locked", app.message
    v = desk.values
    moved = {k for k in v if v[k] != before[k]}
    ok = {f"line/ch{c}/volume" for c in (1, 2, 3, 7, 8, 9, 10)} | {"line/ch6/aux11", "line/ch6/aux12", "main/ch1/volume",
                                                                 "aux/ch11/volume", "aux/ch12/volume"}
    ok |= {"line/ch13/mute"}
    assert moved and moved <= ok, moved - ok
    # the bass goes to sub and cab together, and Main, sub and cab move together
    assert fader_db(v["line/ch6/aux11"]) - fader_db(before["line/ch6/aux11"]) == pytest.approx(
        fader_db(v["line/ch6/aux12"]) - fader_db(before["line/ch6/aux12"]), abs=0.05)
    d = [fader_db(v[k]) - fader_db(before[k]) for k in ("main/ch1/volume", "aux/ch11/volume", "aux/ch12/volume")]
    assert max(d) - min(d) < 0.06 and abs(d[0]) > 0.5
    assert app.mic_level(4.0) == pytest.approx(96.0, abs=2.5)
    snap = app.snapshot()
    assert snap["preset"]["tonight_at"] and "own" in snap["presets"][0]["tonight"]
    app.undo()
    wait(lambda: not app.busy)
    assert all(v[k] == pytest.approx(before[k], abs=1e-3) for k in ok)


def test_house_soundcheck_leaves_sub_and_cab_alone(app, desk):
    desk.move("line/ch6/volume", 0.38)
    wait(lambda: app.link.get("line/ch6/volume") > .3)
    app.set_control(True)
    before = dict(desk.values)
    run(app)
    assert app.check.state == "locked", app.message
    assert not [k for k, _ in desk.writes if k.startswith(("aux/", "main/")) or "/aux" in k]
    assert desk.values["line/ch6/volume"] != before["line/ch6/volume"]


def test_soundcheck_needs_control_and_a_pa(app, desk):
    with pytest.raises(Refused):
        app.ask_soundcheck("fly")
    app.set_control(True)
    desk.move("aux/ch11/mute", 0.0)
    wait(lambda: app.desk_pa() is None)
    with pytest.raises(Refused):
        app.ask_soundcheck("fly")
    assert desk.writes == []


def test_without_a_mic_it_says_so_and_never_touches_main(app, desk):
    own(app, desk)
    app.ask_soundcheck("fly")
    assert "won't set the overall level" in " ".join(app.snapshot()["ask"]["warnings"])
    run(app)
    assert app.check.state == "locked" and not [k for k, _ in desk.writes if k.startswith("main")]


def test_stop_in_the_middle(app, desk):
    own(app, desk)
    do(app, lambda: app.ask_soundcheck("fly"))
    with pytest.raises(Refused):
        app.flip_mute("drums")
    wait(lambda: any(k == "line/ch7/volume" for k, _ in desk.writes), 20)
    app.stop()
    time.sleep(0.3)
    n = len(desk.writes)
    time.sleep(0.5)
    assert len(desk.writes) == n and not app.control and app.check.state == "stopped"
    app.undo()
    wait(lambda: not app.busy)
    assert desk.values["line/ch7/volume"] == pytest.approx(.413, abs=1e-3)


def test_network_stall_during_a_soundcheck(app, desk):
    own(app, desk)
    mic(app, 93.0)
    do(app, lambda: app.ask_soundcheck("fly"))
    app.soundcheck_do("skip", part="acoustic")
    for _ in range(4):
        time.sleep(0.8)
        desk.stall(1.5)
        time.sleep(1.7)
    wait(lambda: app.check.state != "running", 40)
    assert app.check.state == "locked" and not [q.name for q in app.check.parts if q.by_hand], app.message
    assert "by hand" not in app.message
    tonight = app.settings.preset["tonight"]["own"]["faders"]
    time.sleep(1.7)
    assert all(tonight[k] == pytest.approx(desk.values[k], abs=1e-3) for k in tonight)


def test_link_drop_in_the_middle_carries_on(app, desk):
    own(app, desk)
    do(app, lambda: app.ask_soundcheck("fly"))
    app.soundcheck_do("skip", part="acoustic")
    time.sleep(1.0)
    desk.drop_all()
    wait(lambda: not app.link.live, 5)
    wait(lambda: app.link.live, 10)
    wait(lambda: app.check.state == "locked", 40)


def test_hand_on_the_desk_during_soundcheck(app, desk):
    own(app, desk)
    do(app, lambda: app.ask_soundcheck("fly"))
    wait(lambda: app.check.part("jamie_gtr").set_level is not None and app.check.part("jamie_gtr").done, 20)
    for v in (.35, .28, .22, .2):
        desk.move("line/ch7/volume", v)
        time.sleep(0.08)
    wait(lambda: app.check.part("jamie_gtr").by_hand)
    app.soundcheck_do("skip", part="acoustic")
    wait(lambda: app.check.state == "locked", 40)
    assert desk.values["line/ch7/volume"] == pytest.approx(.2)


def test_wedding_night_two_mixes(app, desk):
    """Acoustic and full band both soundchecked, then a tap brings either back, Main included."""
    own(app, desk)
    mic(app, 93.0)
    run(app)
    full = {k: desk.values[k] for k in ("line/ch1/volume", "line/ch9/volume", "main/ch1/volume", "aux/ch11/volume")}
    for k, v in (("main/ch1/volume", .25), ("line/ch9/volume", .3)):
        desk.move(k, v)
    wait(lambda: app.link.get("line/ch9/volume") < .31)
    app.ask_preset("full")
    ask = app.snapshot()["ask"]
    assert any("Louder" in w for w in ask["warnings"]), ask
    do(app, lambda: app.ask_preset("full"))
    assert all(desk.values[k] == pytest.approx(v, abs=2e-3) for k, v in full.items())


# ---------------------------------------------------------------- mic


def test_mic_must_be_closed_calibrated_and_unchanged(app, desk):
    assert "No FOH mic" in app.mic_problem()
    with pytest.raises(Refused):
        app.set_mic(7)  # that's a guitar
    app.set_mic(4)
    assert "calibrated" in app.mic_problem()
    mic(app)
    assert app.mic_problem() == ""
    desk.move("line/ch4/aux3", .5)
    wait(lambda: "Glen IEM" in app.mic_problem())
    desk.move("line/ch4/aux3", .0)
    desk.move("line/ch4/volume", .5)
    wait(lambda: "feed back" in app.mic_problem())
    desk.move("line/ch4/volume", .0)
    desk.move("line/ch4/preampgain", .5)
    wait(lambda: "gain has changed" in app.mic_problem())


def test_calibration_refuses_nonsense(app, desk):
    app.set_mic(4)
    time.sleep(0.4)
    with pytest.raises(Refused):
        app.calibrate(20)
    desk.playing = False
    wait(lambda: (app._mic_raw(5.0) or 0) < -66, 8)
    with pytest.raises(Refused):
        app.calibrate(95)


def test_level_and_ceiling_are_kept_sensible(app):
    app.set_level(95, 98)
    assert app.settings.preset["level"]["house"] == 95 and app.settings.preset["ceiling"] == 98
    for level, ceiling in ((99, 98), (95, 120), (40, 90)):
        with pytest.raises(Refused):
            app.set_level(level, ceiling)


# ---------------------------------------------------------------- analyse


def test_analyse_fix_and_keep(app, desk):
    app._history.extend((i / 10, {"stew": -22.0 + i // 5 % 2 * 6 if i % 60 < 40 else -45.0,
                                  "chris": -28.0 + i // 5 % 2 * 6 if i % 60 < 40 else -45.0,
                                  "jamie": -45.0, "jamie_gtr": -16.0, "chris_gtr": -15.5, "bass": -17.0, "drums": -21.0,
                                  "acoustic": -96.0, "pad": -96.0}) for i in range(-3000, 0))
    app.run_analyse()
    finds = {f["id"]: f for f in app.analysis["finds"]}
    assert "level:chris" in finds or "level:stew" in finds, app.analysis
    some = next(i for i in finds if i.startswith("level:"))
    pid = some.split(":")[1]
    ch = {"stew": 1, "chris": 2}[pid]
    was = fader_db(desk.values[f"line/ch{ch}/volume"])
    with pytest.raises(Refused):
        app.ask_fixes([some], [])  # View only
    app.set_control(True)
    do(app, lambda: app.ask_fixes([some], []))
    assert fader_db(desk.values[f"line/ch{ch}/volume"]) == pytest.approx(was + finds[some]["moves"][pid], abs=0.1)
    with pytest.raises(Refused):
        app.ask_fixes([some], [])  # already dealt with


# ---------------------------------------------------------------- speakers


def test_speaker_check_finds_a_dead_sub_and_puts_everything_back(app, desk):
    desk.playing = False
    desk.noise = lambda: app.noise
    for c in (23, 24):
        desk.values[f"line/ch{c}/aux12"] = .75
    desk.drop_all()  # so the app reads it afresh
    wait(lambda: app.link.get("line/ch23/aux12") > .7 and app.link.live, 8)
    wait(lambda: not app.signal(), 5)
    own(app, desk)
    app.set_mic(4)
    before = dict(desk.values)
    time.sleep(0.5)

    def check():
        app.ask_speakers("me")
        app.confirm(app.snapshot()["ask"]["token"])
        wait(lambda: not app.busy, 40)
        assert not app.noise["on"] and desk.values == before
        return {r["id"]: r["state"] for r in app.speakers["results"]}

    assert check() == {"left": "ok", "right": "ok", "sub": "ok", "cab": "ok"}, app.speakers
    app.speakers_usual()
    desk.dead_speakers = {"sub"}
    assert check()["sub"] == "not heard" and "cable" in app.speakers["results"][2]["note"]


def test_speaker_check_stop_puts_routing_back(app, desk):
    desk.playing = False
    desk.noise = lambda: app.noise
    wait(lambda: not app.signal(), 5)
    own(app, desk)
    app.set_mic(4)
    before = dict(desk.values)
    app.ask_speakers("me")
    app.confirm(app.snapshot()["ask"]["token"])
    wait(lambda: app.noise["on"], 10)
    app.stop()
    wait(lambda: not app.busy, 10)
    assert desk.values == before and not app.noise["on"] and app.speakers["note"] == "Stopped."


def test_speaker_check_refuses_while_playing_or_on_a_house_pa(app, desk):
    app.set_control(True)
    app.set_mic(4)
    with pytest.raises(Refused):
        app.ask_speakers("me")
    do(app, lambda: app.ask_pa("own"))
    wait(app.signal)
    with pytest.raises(Refused, match="playing"):
        app.ask_speakers("me")
