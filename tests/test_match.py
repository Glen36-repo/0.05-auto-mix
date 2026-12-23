"""Matching the speakers: the sums, then through the app and the pretend desk."""

from __future__ import annotations

import pytest

from auto_mix import match, tune
from auto_mix.core import Refused
from auto_mix.desk.scale import fader_db
from auto_mix.levels import to_db

from .conftest import do, wait
from .test_tune import measure, room  # noqa: F401

TOP = {i: 0.0 for i in tune.bands_for("left")}


def test_sides():
    assert match.sides([]) is None
    quiet = {i: v - 2.6 for i, v in TOP.items()}
    d = match.sides([(TOP, quiet), (TOP, quiet)])
    assert d == {"all": -2.6, "low": -2.6, "mid": -2.6, "high": -2.6}
    assert match.sides_text(d).startswith("Right is 2.6 dB quieter")
    assert match.sides_text(match.sides([(quiet, TOP)])).startswith("Left is")
    assert match.sides_text(match.sides([(TOP, {i: v + 0.8 for i, v in TOP.items()})])) == ""


def test_a_dull_horn_is_named():
    dull = {i: v - (7.0 if tune.BANDS[i] >= 5000 else 0.0) for i, v in TOP.items()}
    assert "highs" in match.sides_text(match.sides([(TOP, dull)])) and "right" in match.sides_text(match.sides([(TOP, dull)]))


def test_moves_are_small():
    assert match.move(5.0, 5.6) == (0.0, 0.0)
    assert match.move(0.0, 2.0) == (2.0, 0.0)
    assert match.move(0.0, 8.0) == (match.UP_DB, 5.0) and match.move(20.0, 5.0) == (match.DOWN_DB, -9.0)


@pytest.mark.parametrize("other", [0.0, -9.0])
def test_cross_reads_phase_whatever_the_balance(other):
    a, b = dict.fromkeys(match.CROSS_BANDS, 0.0), dict.fromkeys(match.CROSS_BANDS, other)
    x = 10 ** (other / 20)
    for wave, state in ((1 + x, "add"), (abs(1 - x) + 1e-6, "cancel"), ((1 + x * x) ** .5, "mixed")):
        assert match.cross(a, b, dict.fromkeys(match.CROSS_BANDS, 2 * to_db(wave)))["state"] == state
    assert match.cross(a, dict.fromkeys(match.CROSS_BANDS, -30.0), a)["state"] == "apart"


# ---------------------------------------------------------------- through the app


def view(app):
    return app.snapshot()["tune"]["match"]


def low(app, s):
    return next(x for x in view(app)["low"] if x["id"] == s)


def test_match_usual_and_undo(room, desk):  # noqa: F811
    app = room
    with pytest.raises(Refused, match="Measure a top"):
        app.tune_do("match")
    measure(app, "left", "right", "sub")
    v = view(app)
    assert v["sides"], app.message
    assert abs(v["sides"]["all"]) < 2 and v["low"][0]["id"] == "sub" and v["low"][0]["want"] is None
    with pytest.raises(Refused, match="No usual"):
        app.tune_do("match")
    app.tune_do("usual")
    assert abs(low(app, "sub")["off"]) < 0.2
    app.tune_do("match")
    assert "already match" in app.message and app.snapshot()["ask"] is None

    # another night: the sub's amp is up 4 dB and PC music is turned up differently
    app.tune_do("again")
    desk.amps["sub"] = 4.0
    for c in (23, 24):
        desk.move(f"line/ch{c}/aux11", .70)
        desk.move(f"line/ch{c}/volume", .80)
    wait(lambda: abs(app.link.get("line/ch23/aux11") - .70) < .01 and abs(app.link.get("line/ch23/volume") - .80) < .01)
    measure(app, "left", "sub")
    assert abs(low(app, "sub")["off"] - 4.0) < 0.5, low(app, "sub")
    was = desk.values["aux/ch11/volume"]
    desk.writes.clear()
    do(app, lambda: app.tune_do("match"))
    assert {k for k, _ in desk.writes} == {"aux/ch11/volume"}
    assert abs(fader_db(desk.values["aux/ch11/volume"]) - fader_db(was) + 4.0) < 0.5
    assert abs(low(app, "sub")["off"]) < 0.3
    app.undo()
    wait(lambda: not app.busy)
    assert abs(desk.values["aux/ch11/volume"] - was) < 1e-3 and low(app, "sub")["want"] is not None


def test_quiet_side_is_said(room, desk):  # noqa: F811
    desk.amps["right"] = -4.0
    measure(room, "left", "right")
    assert view(room)["sides_note"].startswith("Right is"), view(room)


@pytest.mark.parametrize("flip", [False, True])
def test_crossover_finds_a_flipped_sub(room, desk, flip):  # noqa: F811
    if flip:
        desk.flipped = {"sub"}
    before = dict(desk.values)
    room.tune_do("cross", page="me")
    room.confirm(room.snapshot()["ask"]["token"])
    wait(lambda: not room.busy, 60)
    assert desk.values == before
    states = {x["name"]: x["state"] for x in view(room)["cross"]}
    want = "cancel" if flip else "add"
    assert len(states) == 2 and want in states.values() and set(states.values()) <= {want, "apart"}, (states, room.message)
    assert ("cancel" in room.message and "Nothing" not in room.message) == flip, room.message
