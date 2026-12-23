from __future__ import annotations

import threading
import time

import pytest

import auto_mix.tuner as tuner
from auto_mix import tune
from auto_mix.core import Refused

from .conftest import do, wait

BAND = {f: i for i, f in enumerate(tune.BANDS)}


def flat(speaker, **bumps):
    """A speaker already on the live curve, with bumps."""
    return {i: tune.target(speaker, tune.BANDS[i]) + bumps.get(f"f{tune.BANDS[i]:g}", 0.0) for i in tune.bands_for(speaker)}


# ---------------------------------------------------------------- the sums


def test_a_good_speaker_is_left_alone():
    g = tune.suggest("left", [flat("left")] * 3)["gains"]
    assert set(g.values()) == {0.0}


def test_a_bump_is_cut_and_never_more_than_the_limit():
    g = tune.suggest("left", [flat("left", f2500=9, f3150=14, f4000=9)] * 3)["gains"]
    assert g[BAND[3150]] == tune.CUT_DB and g[BAND[1000]] == 0


def test_holes_are_not_boosted_and_do_not_boost_their_neighbours():
    g = tune.suggest("left", [flat("left", f500=-14)] * 3)["gains"]
    assert g[BAND[500]] == 0 and g[BAND[400]] <= 1.5 and g[BAND[630]] <= 1.5


def test_no_bass_boost_from_the_tops_and_nothing_past_where_they_roll_off():
    curve = {i: v - (30 if tune.BANDS[i] <= 63 else 6 if tune.BANDS[i] <= 125 else 0) for i, v in flat("left").items()}
    g = tune.suggest("left", [curve] * 3)["gains"]
    assert BAND[50] not in g and all(v <= 0 for i, v in g.items() if tune.BANDS[i] <= 125)


def test_places_that_disagree_move_the_geq_less():
    a, b = flat("left", f800=10), flat("left", f800=0)
    same = tune.suggest("left", [flat("left", f800=5)] * 2)["gains"][BAND[800]]
    assert abs(tune.suggest("left", [a, b])["gains"][BAND[800]]) < abs(same)


def test_every_answer_stays_inside_the_limits():
    import random

    r = random.Random(1)
    for _ in range(300):
        s = r.choice(list(tune.RANGE))
        g = tune.suggest(s, [{i: r.uniform(-40, 10) for i in tune.bands_for(s) if r.random() > .1} for _ in range(3)])["gains"]
        assert all(tune.CUT_DB <= v <= tune.BOOST_DB for v in g.values()) and set(g) <= set(tune.bands_for(s))


def test_mic_file():
    text = '"Sens Factor =-1.2dB, SERNO: XY12"\n' + "\n".join(f"{20 * 1.3 ** n:.2f}\t{n * .1:.2f}" for n in range(27))
    cal = tune.parse_mic_file(text)
    assert len(cal) == 27 and tune.mic_error(cal, 20) == 0 and tune.mic_error(cal, 16000) > 2
    for bad in ("", "hello", "20 0\n30 1"):
        with pytest.raises(ValueError):
            tune.parse_mic_file(bad)


# ---------------------------------------------------------------- through the app and the pretend desk


@pytest.fixture
def room(app, desk, monkeypatch):
    """A quiet room on 0.05 FOH, the mic on SPARE, and a window that plays the noise."""
    for k, v in {"SETTLE_S": 0.15, "LOW_S": 0.25, "HIGH_S": 0.25}.items():
        monkeypatch.setattr(tuner, k, v)
    desk.playing, desk.lag = False, 0.02
    desk.noise = lambda: app.noise
    stop = threading.Event()

    def window():
        while not stop.wait(0.01):
            if app.noise["on"]:
                app.tuner.ack = app.noise["n"]

    threading.Thread(target=window, daemon=True).start()
    for c in (23, 24):
        desk.values[f"line/ch{c}/aux12"] = .75
    desk.values["line/ch23/volume"] = desk.values["line/ch24/volume"] = .85
    desk.values["main/ch1/volume"] = .7
    desk.drop_all()
    wait(lambda: app.link.live and app.link.get("line/ch23/aux12") > .7, 8)
    app.set_control(True)
    do(app, lambda: app.ask_pa("own"))
    app.set_mic(4)
    wait(lambda: not app.signal(), 5)
    yield app
    stop.set()



def measure(app, *who):
    app.tune_do("measure", speakers=list(who), page="me")
    ask = app.snapshot()["ask"]
    app.confirm(ask["token"])
    wait(lambda: not app.busy, 60)
    return ask


def row(app, s):
    return next(x for x in app.snapshot()["tune"]["speakers"] if x["id"] == s)


def test_measure_apply_check_and_undo(room, desk):
    app, before = room, dict(desk.values)
    measure(app, "right", "sub")
    assert "Place 1 done" in app.message, app.message
    assert desk.values == before  # mutes, routing and the test dip all put back
    r = row(app, "right")
    assert r["proved"] and r["geq"] == 2 and row(app, "sub")["geq"] == 3
    assert r["gains"][BAND[3150]] <= -3 and row(app, "sub")["gains"][BAND[63]] <= -1.5
    with_warning = app.tune_do("apply") or app.snapshot()["ask"]
    assert "Three or more" in " ".join(with_warning["warnings"])
    desk.writes.clear()
    do(app, lambda: app.tune_do("apply"))
    assert desk.values["geq/ch2/gain23"] < .4 and desk.values["geq/ch3/on"] == 1
    assert all(k.startswith(("geq/ch2/", "geq/ch3/")) and 0.3 <= v <= 1.0 for k, v in desk.writes)
    measure(app, "right", "sub")
    r = row(app, "right")
    assert r["off_after"] < r["off_before"] * .75, (r["off_before"], r["off_after"])
    app.tune_do("save", name="Home")
    app.undo()
    wait(lambda: not app.busy)
    t = app.snapshot()["tune"]
    assert app.message == "Undone: GEQs set." and [x["name"] for x in t["tunes"]] == ["Home"]  # saved is saved
    assert not t["applied"] and t["places"] == 1 and row(app, "right")["after"] is None  # and it can be set again
    assert all(abs(desk.values[k] - v) < 1e-3 for k, v in before.items() if k.startswith("geq/"))


def test_finds_left_and_right_the_other_way_round(room, desk):
    desk.values |= {"geq/ch1/source": 2 / 22, "geq/ch2/source": 1 / 22}
    room.link.state |= {"geq/ch1/source": 1 / 22, "geq/ch2/source": 2 / 22}  # what the app believes is wrong
    measure(room, "left")
    assert row(room, "left")["geq"] == 2, room.message


def test_a_geq_that_does_nothing_is_not_trusted(room, desk):
    desk.values["geq/ch3/source"] = 15 / 22
    desk.values["geq/ch4/source"] = 13 / 22
    before = dict(desk.values)
    measure(room, "sub")
    assert "made no difference" in room.message and desk.values == before and row(room, "sub")["gains"] is None


def test_linked_left_and_right_get_one_answer(room, desk):
    desk.geq_pairs = [(1, 2)]
    measure(room, "left", "right")
    v = room.snapshot()["tune"]
    assert v["together"] and row(room, "left")["gains"] == row(room, "right")["gains"]


def test_a_gap_in_the_meters_is_waited_out(room, desk):
    """Wi-Fi drops a moment of meters now and then."""
    stop = threading.Event()

    def gaps():
        while not stop.wait(1.5):
            desk.silent = True
            time.sleep(0.5)
            desk.silent = False

    threading.Thread(target=gaps, daemon=True).start()
    try:
        measure(room, "sub")
    finally:
        stop.set()
        time.sleep(0.6)
        desk.silent = False
    assert "Place 1 done" in room.message, room.message


def test_stop_puts_the_band_back(room, desk):
    before = dict(desk.values)
    room.tune_do("measure", speakers=["left"], page="me")
    room.confirm(room.snapshot()["ask"]["token"])
    wait(lambda: room.tuner.progress > 0.1, 20)
    assert desk.values["line/ch1/mute"] == 1
    room.stop()
    wait(lambda: not room.busy)
    assert desk.values == before and not room.noise["on"] and row(room, "left")["curve"] is None


@pytest.mark.parametrize("times", [1, 9])
def test_a_lost_unmute_is_tried_again_and_said_if_it_never_works(room, desk, monkeypatch, times):
    real, lost = room.link.write, []

    def write(k, v):
        if k == "line/ch1/mute" and v == 0 and len(lost) < times:
            lost.append(k)
            room.link.state[k] = v  # we think it went
        else:
            real(k, v)

    monkeypatch.setattr(room.link, "write", write)
    monkeypatch.setattr(tuner, "ACK_S", 0.0)  # stops at the first noise
    measure(room, "left")
    assert desk.values["line/ch1/mute"] == (0 if times == 1 else 1)
    assert ("didn't take everything back" in room.message) == (times == 9)


def test_no_window_playing_is_said(room, monkeypatch):
    monkeypatch.setattr(tuner, "ACK_S", 0.3)
    room.tuner.ack = -1
    monkeypatch.setattr(type(room.tuner), "ack", property(lambda s: -1, lambda s, v: None), raising=False)
    measure(room, "left")
    assert "didn't play the noise" in room.message


def test_refuses_when_it_should(room, desk):
    with pytest.raises(Refused, match="speaker"):
        room.tune_do("measure", speakers=[], page="me")
    desk.move("line/ch4/aux3", .5)
    wait(lambda: "Glen IEM" in room.mic_problem())
    with pytest.raises(Refused, match="turned up in"):
        room.tune_do("measure", speakers=["left"], page="me")
    desk.move("line/ch4/aux3", 0.0)
    do(room, lambda: room.ask_pa("house"))
    with pytest.raises(Refused, match="0.05 FOH"):
        room.tune_do("measure", speakers=["sub"], page="me")


def test_a_tune_for_each_venue(room, desk):
    desk.move("geq/ch1/gain10", .4)
    wait(lambda: room.link.get("geq/ch1/gain10") < .41)
    room.tune_do("save", name="Surf club")
    do(room, lambda: room.tune_do("load", name="Flat"))
    assert desk.values["geq/ch1/gain10"] == pytest.approx(.5)
    do(room, lambda: room.tune_do("load", name="Surf club"))
    assert desk.values["geq/ch1/gain10"] == pytest.approx(.4, abs=1e-3)
    room.tune_do("forget", name="Surf club")
    assert room.snapshot()["tune"]["tunes"] == []


def test_only_the_geqs_on_our_speakers_can_be_written(room, desk):
    assert room.allowed("geq/ch1/gain5") and room.allowed("geq/ch4/on")
    assert not room.allowed("geq/ch5/gain5") and not room.allowed("geq/ch1/source") and not room.allowed("main/ch1/eq/eqgain1")
