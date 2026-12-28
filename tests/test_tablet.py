"""The tablet's way in, and every hand move it can make, on the pretend desk."""

from __future__ import annotations

import json
import time
import urllib.error
import urllib.request

import pytest

from auto_mix.core import AutoMix, Refused
from auto_mix.desk.scale import fader_db, fader_raw
from auto_mix.hands import KINDS, Hands

from .conftest import do, wait

PINNED = 0.02


@pytest.fixture
def hands(app):
    """Control on, and everything tried already."""
    app.tablets.d["tried"] = list(KINDS)
    app.set_control(True)
    return app.hands


@pytest.fixture
def way(app):
    app.tablets.port = 0
    app.tablets.do("on")
    app.tablets.port = app.tablets._srv.server_address[1]
    return f"http://127.0.0.1:{app.tablets.port}"


def ask(url, path, body=None, key="", **headers):
    head = {"X-Auto-Mix": "1"} | ({"Authorization": f"Bearer {key}"} if key else {})
    head |= {k.replace("_", "-"): v for k, v in headers.items()}
    r = urllib.request.Request(url + path, None if body is None else json.dumps(body).encode(), headers=head)
    try:
        with urllib.request.urlopen(r, timeout=5) as x:
            return x.status, json.load(x)
    except urllib.error.HTTPError as e:
        return e.code, e.read()


def add(app, url):
    app.tablets.do("pin")
    return ask(url, "/tablet/pair", {"pin": app.tablets.view()["pin"], "name": "Lenovo"})[1]["key"]


def row(app, mix, item):
    return next(m for m in app.hands.view()["mixes"] if m["id"] == mix)["rows"][item]


def db(desk, key):
    return fader_db(desk.values[key])


def seen(desk, key, value, tol=1e-3):
    wait(lambda: abs(desk.values[key] - value) < tol, what=f"{key} at {value}, is {desk.values[key]}")


# ------------------------------------------------------------------ who gets in


def test_off_until_turned_on_and_stays_on(app, desk, tmp_path):
    assert not app.tablets.is_open and app.snapshot()["tablet"]["pin"] is None
    app.tablets.port = 0
    app.tablets.do("on")
    assert app.tablets.is_open and json.loads(app.tablets.path.read_text())["on"]
    again = AutoMix(app.settings.folder, "x", host="127.0.0.1", port=desk.port)
    assert again.tablets.d["on"]
    app.tablets.do("off")
    assert not app.tablets.is_open


def test_nothing_without_the_pin(app, way, desk):
    assert ask(way, "/tablet/hello")[1]["app"] == "auto-mix" and not ask(way, "/tablet/hello")[1]["known"]
    for path in ("/tablet/state", "/tablet/events", "/tablet/meters", "/api/state", "/api/log", "/api/events", "/"):
        assert ask(way, path)[0] == 401, path
    assert ask(way, "/tablet/do/control", {"on": True})[0] == 401 and ask(way, "/api/do/control", {"on": True})[0] == 401
    assert ask(way, "/tablet/state", key="nope")[0] == 401
    assert ask(way, "/tablet/pair", {"pin": "", "name": "x"})[0] == 401  # no PIN has been asked for
    assert not app.control and desk.writes == []


def test_pin_works_once_and_not_after_wrong_tries(app, way):
    key = add(app, way)
    assert ask(way, "/tablet/state", key=key)[0] == 200 and app.tablets.view()["pin"] is None
    assert key not in app.tablets.path.read_text()
    assert app.snapshot()["tablet"]["tablets"][0]["name"] == "Lenovo"
    app.tablets.do("pin")
    pin = app.tablets.view()["pin"]
    for _ in range(5):
        assert app.tablets.pair("x", "x") is None
    assert app.tablets.pair(pin, "x") is None and app.tablets.view()["pin"] is None
    app.tablets.do("forget", app.tablets.view()["tablets"][0]["id"])
    assert ask(way, "/tablet/state", key=key)[0] == 401


def test_other_sites_and_outsiders_stay_out(app, way):
    key = add(app, way)
    assert ask(way, "/tablet/state", key=key, Host="evil.example")[0] == 403
    assert ask(way, "/tablet/state", key=key, Origin="http://evil.example")[0] == 403
    assert ask(way, "/tablet/do/stop", {}, key=key, X_Auto_Mix="0")[0] == 403


def test_the_tablet_gets_the_screen_but_not_the_pcs_own_buttons(app, way, desk):
    key = add(app, way)
    app.tablets.do("pin")
    state = ask(way, "/api/state", key=key)[1]
    assert state["tablet"] is None and app.tablets.view()["pin"] not in json.dumps(state)
    for name in ("tablet", "update", "update_check", "speakers", "tune", "noise_playing", "mic", "calibrate"):
        assert ask(way, f"/api/do/{name}", {"what": "pin"}, key=key)[0] == 404, name
    assert ask(way, "/api/do/control", {"on": True}, key=key)[0] == 200 and app.control
    r = urllib.request.Request(way + "/", headers={"Cookie": f"auto_mix_tablet={key}"})
    with urllib.request.urlopen(r) as page:
        assert b"AUTO MIX" in page.read()


def test_turning_it_off_ends_what_is_open(app, way):
    key = add(app, way)
    r = urllib.request.Request(way + "/tablet/events", headers={"Authorization": f"Bearer {key}"})
    r = urllib.request.urlopen(r, timeout=3)
    assert b"strips" in r.readline()
    app.tablets.do("off")
    while r.readline():  # ends, or this test times out
        pass


# ------------------------------------------------------------------ faders


def test_one_press_is_one_db(app, desk, hands):
    was = db(desk, "line/ch1/volume")
    hands.do("fader", {"mix": "main", "id": "stew", "by": 1})
    hands.do("fader", {"mix": "main", "id": "stew", "by": 1})  # before the desk has repeated the first
    seen(desk, "line/ch1/volume", fader_raw(was + 2))
    assert row(app, "main", "stew")["db"] == pytest.approx(was + 2, abs=0.06)
    app.undo()  # both presses are one move
    wait(lambda: not app.busy, what="undone")
    assert db(desk, "line/ch1/volume") == pytest.approx(was, abs=PINNED)


def test_view_only_and_stop(app, desk):
    with pytest.raises(Refused, match="Control"):
        app.hands.do("fader", {"mix": "main", "id": "stew", "by": 1})
    app.set_control(True)
    app.stop()
    with pytest.raises(Refused, match="Control"):
        app.hands.do("mute", {"mix": "main", "id": "stew", "on": True})
    assert desk.writes == []


def test_main_takes_the_sub_and_cab_along_on_our_pa_only(app, desk, hands):
    do(app, lambda: app.ask_pa("own")) if app.desk_pa() != "own" else None
    keys = ("main/ch1/volume", "aux/ch11/volume", "aux/ch12/volume")
    was = [db(desk, k) for k in keys]
    hands.do("fader", {"mix": "main", "by": -3})
    for k, w in zip(keys, was, strict=True):
        seen(desk, k, fader_raw(w - 3), 2e-3)
    hands.do("fader", {"mix": "main", "to": -100})
    for k in keys:
        seen(desk, k, 0.0)
    hands.do("fader", {"mix": "main", "to": was[0]})  # back up from off, still as far apart
    for k, w in zip(keys, was, strict=True):
        seen(desk, k, fader_raw(w), 2e-3)
    hands.do("fader", {"mix": "main", "to": 10})
    wait(lambda: max(db(desk, k) for k in keys) > 9.9, what="at the top")
    assert max(db(desk, k) for k in keys) <= 10
    assert db(desk, keys[1]) - db(desk, keys[0]) == pytest.approx(was[1] - was[0], abs=0.1)
    do(app, lambda: app.ask_pa("house"))
    sub = desk.values["aux/ch11/volume"]
    hands.do("fader", {"mix": "main", "by": -2})
    wait(lambda: desk.writes[-1][0] == "main/ch1/volume", what="Main only")
    assert desk.values["aux/ch11/volume"] == sub


def test_a_wrong_number_never_reaches_the_desk(app, desk, hands):
    for b in ({"by": 7}, {"by": float("nan")}, {"to": float("inf")}, {"to": float("nan")}, {"to": "loud"}):
        with pytest.raises((ValueError, Refused)):
            hands.do("fader", {"mix": "main", "id": "stew"} | b)
    for b in ({"mix": "nope", "id": "stew"}, {"mix": "main", "id": "nope"}):
        with pytest.raises(Refused):
            hands.do("fader", b | {"by": 1})
    assert desk.writes == []


# ------------------------------------------------------------------ mutes, TALK and BREAK


def test_mute_goes_out_of_the_sub_too(app, desk, hands):
    preset = list(app.settings.preset["mutes"])
    hands.do("mute", {"mix": "main", "id": "drums", "on": True})
    for k, v in (("line/ch9/mute", 1), ("line/ch10/mute", 1), ("line/ch9/assign_aux11", 0)):
        seen(desk, k, v)
    assert row(app, "main", "drums")["mute"] and app.settings.preset["mutes"] == preset  # a mute mid-gig isn't the preset
    hands.do("mute", {"mix": "main", "id": "drums", "on": False})
    seen(desk, "line/ch9/assign_aux11", 1)


def test_main_mute_brings_back_only_what_was_on(app, desk, hands):
    do(app, lambda: app.ask_pa("own")) if app.desk_pa() != "own" else None
    hands.do("mute", {"mix": "cab", "on": True})
    hands.do("mute", {"mix": "main", "on": True})
    seen(desk, "main/ch1/mute", 1)
    seen(desk, "aux/ch11/mute", 1)
    assert app.pa == "own"
    hands.do("mute", {"mix": "main", "on": False})
    seen(desk, "aux/ch11/mute", 0)
    assert desk.values["aux/ch12/mute"] == 1 and desk.values["main/ch1/mute"] == 0


def test_talk_and_break(app, desk, hands):
    before = dict(desk.values)
    hands.do("talk", {"on": True})
    seen(desk, "fxreturn/ch2/mute", 1)
    assert hands.view()["talk"] and desk.values["line/ch1/mute"] == 0
    hands.do("talk", {"on": False})
    seen(desk, "fxreturn/ch2/mute", 0)
    hands.do("break", {"on": True})
    seen(desk, "line/ch10/mute", 1)
    assert hands.view()["break"] and desk.values["line/ch23/mute"] == 0
    assert all(desk.values[f"line/ch{c}/mute"] == 1 for c in (1, 2, 3, 6, 7, 8, 9))
    hands.do("break", {"on": False})
    wait(lambda: {k: v for k, v in desk.values.items() if before[k] != v} == {}, what="all as it was")
    hands.do("talk", {"on": True})
    app.undo()
    wait(lambda: not app.busy, what="undone")
    assert not hands.view()["talk"]


def test_break_can_be_taken_off_after_the_app_restarts(app, desk, hands):
    before = dict(desk.values)
    hands.do("break", {"on": True})
    seen(desk, "line/ch10/mute", 1)
    again = Hands(app, json.loads(app.tablets.path.read_text("utf8")), lambda: None)
    assert again.is_on("break") and not again.is_on("talk")
    again.do("break", {"on": False})
    wait(lambda: {k: v for k, v in desk.values.items() if before[k] != v} == {}, what="all as it was")
    old = json.loads(app.tablets.path.read_text("utf8"))
    old["group"]["break"]["at"] -= 13 * 3600                           # last night's
    assert not Hands(app, old, lambda: None).is_on("break")


# ------------------------------------------------------------------ monitors, effects, sound


def test_monitor_sends_levels_and_mutes(app, desk, hands):
    mix = next(m for m in hands.view()["mixes"] if m["name"] == "GLEN IEM")["id"]
    was = desk.values["line/ch2/aux3"]
    hands.do("mute", {"mix": mix, "id": "chris", "on": True})
    seen(desk, "line/ch2/aux3", 0)
    assert row(app, mix, "chris") == {"db": pytest.approx(fader_db(was), abs=.1), "mute": True, "can": True}
    hands.do("fader", {"mix": mix, "id": "chris", "by": -2})  # muted: only what it comes back to
    assert desk.values["line/ch2/aux3"] == 0
    hands.do("mute", {"mix": mix, "id": "chris", "on": False})
    seen(desk, "line/ch2/aux3", fader_raw(fader_db(was) - 2), 2e-3)
    hands.do("mute", {"mix": mix, "on": True})
    seen(desk, "aux/ch3/mute", 1)
    hands.do("fader", {"mix": mix, "to": -10})
    seen(desk, "aux/ch3/volume", fader_raw(-10))
    assert not [k for k, _ in desk.writes if "assign" in k]


def test_effects_pan_eq_and_compression(app, desk, hands):
    apart = db(desk, "fxreturn/ch3/volume") - db(desk, "fxreturn/ch1/volume")
    hands.do("fader", {"mix": "main", "id": "reverb", "to": -12})
    seen(desk, "fxreturn/ch3/volume", fader_raw(-12 + apart), 2e-3)
    hands.do("fx_send", {"id": "stew", "fx": "delay", "to": -6})
    seen(desk, "line/ch1/FXB", fader_raw(-6))
    hands.do("pan", {"id": "stew", "to": -30})
    seen(desk, "line/ch1/pan", 0.35)
    with pytest.raises(Refused, match="pair"):
        hands.do("pan", {"id": "drums", "to": 0})
    hands.do("knob", {"id": "drums", "knob": "gain2", "by": -3})
    seen(desk, "line/ch10/eq/eqgain2", 0.4)
    hands.do("knob", {"id": "stew", "knob": "threshold", "to": 0.5})
    hands.do("switch", {"id": "stew", "which": "comp", "on": False})
    seen(desk, "line/ch1/comp/on", 0)
    s = next(x for x in hands.view()["strips"] if x["id"] == "stew")
    assert s["knobs"]["threshold"]["text"] == "\u221228.0 dB" and not s["switches"]["comp"] and s["bands"][1] == "Low shelf"
    old = [v for k, v in desk.writes if k == "line/ch1/comp/on"]
    app.undo()
    wait(lambda: not app.busy, what="undone")
    assert old and desk.values["line/ch1/comp/on"] == 1 and desk.values["line/ch1/comp/threshold"] == pytest.approx(.6, abs=1e-3)


def test_never_the_preamp_or_the_measuring_mic(app, desk, hands):
    app.settings.d["mic"]["channel"] = 4
    assert "ch4" not in [x["id"] for x in hands.items()] and "ch5" in [x["id"] for x in hands.items()]
    for key in ("line/ch4/volume", "line/ch1/preampgain", "line/ch1/48v", "line/ch1/assign_aux3", "main/ch1/eq/eqgain1",
                "line/ch1/gate/on", "line/ch1/lr", "aux/ch3/auxpremode", "geq/ch1/gain1"):
        assert hands.kind(key) is None, key
        hands._keys.add(key)
    for key in ("line/ch1/preampgain", "line/ch1/48v", "line/ch1/assign_aux3", "main/ch1/eq/eqgain1", "line/ch1/gate/on",
                "geq/ch1/gain1", "line/ch1/eq/eqtype1", "aux/ch3/auxpremode"):  # the link says no as well
        hands._keys.add(key)
        with pytest.raises(PermissionError):
            app.link.write(key, 0.5)


# ------------------------------------------------------------------ trying the new ones first


def test_new_controls_stay_off_until_tried(app, desk):
    app.set_control(True)
    for name, b in (("pan", {"id": "stew", "to": 10}), ("knob", {"id": "stew", "knob": "gain1", "by": 1}),
                    ("fader", {"mix": "mon3", "id": "stew", "by": -1}), ("mute", {"mix": "main", "on": True}),
                    ("fader", {"mix": "main", "id": "delay", "by": -1})):
        with pytest.raises(Refused, match="Try it on the desk first"):
            app.hands.do(name, b)
    assert desk.writes == []
    desk.playing = False
    wait(lambda: not app.signal(), timeout=20, what="quiet")
    before = dict(desk.values)
    desk.ignore.add("line/ch4/comp/gain")  # one thing this pretend desk won't do
    desk.values["line/ch4/mute"] = 1.0
    app.link.state["line/ch4/mute"] = 1.0
    before["line/ch4/mute"] = 1.0
    app.hands.ask_try()
    app.confirm(app.snapshot()["ask"]["token"])
    wait(lambda: not app.busy, timeout=60, what="tried")
    assert sorted(app.tablets.d["tried"]) == sorted(set(KINDS) - {"comp"}), app.message
    assert "comp/gain" in app.message and all(abs(desk.values[k] - v) < 1e-3 for k, v in before.items() if isinstance(v, float))
    app.hands.do("pan", {"id": "stew", "to": 10})
    with pytest.raises(Refused, match="compression"):
        app.hands.do("switch", {"id": "stew", "which": "comp", "on": False})


def test_not_tried_while_someone_plays(app, desk):
    app.set_control(True)
    wait(app.signal, what="playing")
    with pytest.raises(Refused, match="playing"):
        app.hands.ask_try()


def test_a_soundcheck_takes_it_as_a_hand_on_the_fader(app, desk, hands):
    do(app, lambda: app.ask_soundcheck("fly", False))
    wait(lambda: app.check and app.check.state == "running", what="soundcheck")
    p = next(p for p in app.check.parts if p.id == "jamie_gtr")
    hands.do("fader", {"mix": "main", "id": "jamie_gtr", "to": -3})  # not moved by it yet: a new place to start from
    wait(lambda: p.faders["line/ch7/volume"] == pytest.approx(-3, abs=.05), what="starts from there")
    assert not p.by_hand
    wait(lambda: abs(p.offset) > 0.2, timeout=40, what="the soundcheck moves it")
    hands.do("fader", {"mix": "main", "id": "jamie_gtr", "to": -6})
    wait(lambda: p.by_hand, what="let go")
    time.sleep(1.5)
    assert desk.values["line/ch7/volume"] == pytest.approx(fader_raw(-6), abs=1e-3)


def test_the_tablet_window_on_the_pc(app, desk, tmp_path):
    sync = pytest.importorskip("playwright.sync_api")
    from auto_mix.web.server import serve

    srv = serve(app, 0)
    app.tablets.port = 0
    with sync.sync_playwright() as pw:
        try:
            browser = pw.chromium.launch()
        except sync.Error:
            pytest.skip("no browser here")
        page = browser.new_page(viewport={"width": 1280, "height": 860})
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.goto(f"http://127.0.0.1:{srv.server_address[1]}/")
        page.click("#tablet")
        page.click("#tabon")
        page.wait_for_selector("text=Tablet is on")
        page.click("#tabadd")
        page.wait_for_selector("text=/PIN \\d{3} \\d{3}/")
        assert app.tablets.pair(app.tablets.view()["pin"], "Lenovo")
        page.wait_for_selector("text=/Lenovo, added/")
        page.screenshot(path=str(tmp_path / "tablet.png"))
        page.click("text=Forget")
        page.wait_for_selector("text=/Lenovo, added/", state="detached")
        assert not errors
        browser.close()
    srv.shutdown()
