from __future__ import annotations

import json
import random
import time

import pytest

from auto_mix.core import Refused
from auto_mix.levels import Levels
from auto_mix.settings import Settings, SettingsError, check, defaults

from .conftest import do, wait


def part(app, i):
    return next(p for p in app.snapshot()["parts"] if p["id"] == i)


def feed(app, seconds=14.0):
    """Give the meters a long history at once, so tests don't wait for real playing."""
    now = time.monotonic()
    app.levels.clear()
    plays = {1: -22, 2: -24, 3: -23, 6: -17, 7: -16, 8: -15.5, 9: -21, 10: -21}
    for i in range(int(seconds * 20)):
        wobble = 4 if i // 5 % 2 else -4  # voices move about; steady noise is not a voice
        app.levels.add(now - seconds + i / 20, {c: plays.get(c, -96.0) + (wobble if c < 4 else 0) for c in range(1, 33)})


# ---------------------------------------------------------------- view only


def test_starts_view_only_and_view_only_never_writes(app, desk):
    app.ask_preset("acoustic")
    app.flip_mute("drums")
    app.set_target("stew", 2)
    for act in (lambda: app.ask_pa("own"), app.undo):
        with pytest.raises(Refused):
            act()
    assert app.settings.preset["name"] == "Acoustic wedding" and "drums" in app.settings.preset["mutes"]
    assert desk.writes == []


# ---------------------------------------------------------------- PA toggle


def test_pa_toggle_both_ways_and_undo(app, desk):
    assert app.desk_pa() == "house"
    app.set_control(True)
    do(app, lambda: app.ask_pa("own"))
    assert app.desk_pa() == "own"
    assert [desk.values[k] for k in ("line/ch6/lr", "aux/ch11/mute", "aux/ch12/mute")] == [0, 0, 0]
    # bass leaves Main before the sub and cab come on
    assert [k for k, _ in desk.writes] == ["line/ch6/lr", "aux/ch11/mute", "aux/ch12/mute"]
    desk.writes.clear()
    app.ask_pa("house")
    assert "all the way down" in " ".join(app.snapshot()["ask"]["warnings"])
    do(app, lambda: app.ask_pa("house"))
    assert [k for k, _ in desk.writes] == ["aux/ch11/mute", "aux/ch12/mute", "line/ch6/lr"] and app.desk_pa() == "house"
    app.undo()
    wait(lambda: not app.busy)
    assert app.desk_pa() == "own"


def test_desk_matching_neither_pa_is_said(app, desk):
    desk.move("aux/ch11/mute", 0.0)
    wait(lambda: app.desk_pa() is None)
    assert app.snapshot()["pa"]["on_desk"] is None
    with pytest.raises(Refused):
        app.ask_learn()


def test_warns_when_someone_is_playing(app):
    wait(app.signal)
    app.set_control(True)
    app.ask_pa("own")
    assert "playing right now" in app.snapshot()["ask"]["warnings"][0]


# ---------------------------------------------------------------- mutes


def test_mute_also_takes_the_part_out_of_sub_and_cab_but_not_monitors(app, desk):
    app.set_control(True)
    app.flip_mute("drums")
    wait(lambda: not app.busy)
    v = desk.values
    assert v["line/ch9/mute"] == v["line/ch10/mute"] == 1 and v["line/ch9/assign_aux11"] == v["line/ch10/assign_aux11"] == 0
    assert all(v[f"line/ch9/assign_aux{a}"] == 1 for a in range(1, 17) if a != 11)
    assert part(app, "drums")["status"] == "muted"
    app.flip_mute("drums")
    wait(lambda: not app.busy)
    assert v["line/ch9/mute"] == 0 and v["line/ch9/assign_aux11"] == 1 and "drums" not in app.settings.preset["mutes"]


def test_says_when_a_muted_part_is_still_in_the_sub(app, desk):
    app.set_control(True)
    do(app, lambda: app.ask_pa("own"))
    app.flip_mute("drums")
    wait(lambda: not app.busy)
    desk.move("line/ch9/assign_aux11", 1.0)
    wait(lambda: part(app, "drums")["status"] == "still in sub")


def test_reverb_and_music_mutes(app, desk):
    app.set_control(True)
    for i in ("reverb", "music"):
        app.flip_mute(i)
        wait(lambda: not app.busy)
    v = desk.values
    assert v["fxreturn/ch1/mute"] == v["fxreturn/ch3/mute"] == 1 and v["fxreturn/ch2/mute"] == 0
    assert v["line/ch23/mute"] == v["line/ch24/mute"] == 1 and v["line/ch24/assign_aux11"] == 0


# ---------------------------------------------------------------- learn, presets


def test_learn_saves_faders_mutes_and_targets_then_recalls_them(app, desk):
    feed(app)
    do(app, app.ask_learn)
    learned = app.settings.preset["learned"]["house"]
    assert learned["faders"]["line/ch1/volume"] == pytest.approx(.672) and desk.writes == []
    feed(app)
    p = part(app, "stew")
    assert p["target"] == pytest.approx(p["now"], abs=0.3) and p["status"] == "on target"

    # someone changes the mix; the preset brings it back
    app.set_control(True)
    desk.move("line/ch1/volume", .3)
    desk.move("line/ch3/mute", 1.0)
    wait(lambda: app.link.get("line/ch1/volume") < .31 and app.link.get("line/ch3/mute") > 0)
    do(app, lambda: app.ask_preset("full"))
    assert desk.values["line/ch1/volume"] == pytest.approx(.672, abs=1e-3) and desk.values["line/ch3/mute"] == 0
    steps = [v for k, v in desk.writes if k == "line/ch1/volume"]
    assert len(steps) >= 4 and steps == sorted(steps)  # glided, not jumped
    app.undo()
    wait(lambda: not app.busy)
    assert desk.values["line/ch1/volume"] == pytest.approx(.3, abs=1e-3) and desk.values["line/ch3/mute"] == 1


def test_learn_skips_parts_that_did_not_play(app, desk):
    feed(app, 6)
    before = dict(app.settings.preset["targets"]["house"])
    app.ask_learn()
    assert "Not heard" in " ".join(app.snapshot()["ask"]["warnings"])
    do(app, app.ask_learn)
    assert app.settings.preset["targets"]["house"] == before


def test_main_is_not_moved_but_a_difference_is_said(app, desk):
    do(app, app.ask_learn)
    app.set_control(True)
    desk.move("main/ch1/volume", .7)
    desk.move("line/ch1/volume", .3)
    wait(lambda: app.link.get("main/ch1/volume") > .69 and app.link.get("line/ch1/volume") < .31)
    app.ask_preset("full")
    assert "Main was at" in " ".join(app.snapshot()["ask"]["warnings"])
    do(app, lambda: app.ask_preset("full"))
    assert desk.values["main/ch1/volume"] == pytest.approx(.7) and not [k for k, _ in desk.writes if k.startswith("main")]


def test_every_write_is_on_the_short_list(app, desk):
    do(app, app.ask_learn)
    app.set_control(True)
    for ask, what in ((app.ask_pa, "own"), (app.ask_preset, "acoustic"), (app.ask_preset, "full"), (app.ask_pa, "house")):
        do(app, lambda ask=ask, what=what: ask(what))
    ours = {1, 2, 3, 6, 7, 8, 9, 10, 11, 13, 23, 24}
    for k, _ in desk.writes:
        assert app.allowed(k)
        if k.startswith("line/"):
            assert int(k.split("/")[1][2:]) in ours


# ---------------------------------------------------------------- hands, stop, trouble


def test_lets_go_of_a_fader_moved_by_hand(app, desk):
    do(app, app.ask_learn)
    app.set_control(True)
    app.glide_s = 1.0
    for c in (1, 2):
        desk.move(f"line/ch{c}/volume", .1)
    wait(lambda: app.link.get("line/ch2/volume") < .11)
    app.ask_preset("full")
    app.confirm(app.snapshot()["ask"]["token"])
    time.sleep(0.4)
    for v in (.7, .8, .88, .9, .9):  # a hand drags
        desk.move("line/ch1/volume", v)
        time.sleep(0.08)
    wait(lambda: not app.busy)
    assert desk.values["line/ch1/volume"] == pytest.approx(.9) and desk.values["line/ch2/volume"] == pytest.approx(.694, abs=1e-3)
    assert "moved by hand" in app.message


def test_a_network_stall_during_a_glide_is_not_a_hand(app, desk):
    do(app, app.ask_learn)
    app.set_control(True)
    app.glide_s = 2.0
    for c in (1, 9):
        desk.move(f"line/ch{c}/volume", .1)
    wait(lambda: app.link.get("line/ch9/volume") < .11)
    app.ask_preset("full")
    app.confirm(app.snapshot()["ask"]["token"])
    time.sleep(0.4)
    desk.stall(1.2)
    wait(lambda: not app.busy, 8)
    assert "by hand" not in app.message and desk.values["line/ch1/volume"] == pytest.approx(.672, abs=1e-3)
    assert desk.values["line/ch10/volume"] == pytest.approx(.463, abs=1e-3)


def test_stop_halts_a_glide_and_undo_still_works(app, desk):
    do(app, app.ask_learn)
    app.set_control(True)
    app.glide_s = 1.5
    desk.move("line/ch1/volume", .1)
    wait(lambda: app.link.get("line/ch1/volume") < .11)
    app.ask_preset("full")
    app.confirm(app.snapshot()["ask"]["token"])
    time.sleep(0.5)
    app.stop()
    wait(lambda: not app.busy)
    held = desk.values["line/ch1/volume"]
    assert .1 < held < .6 and not app.control
    time.sleep(0.3)
    assert desk.values["line/ch1/volume"] == held
    app.undo()
    wait(lambda: not app.busy)
    assert desk.values["line/ch1/volume"] == pytest.approx(.1, abs=1e-3)


def test_a_change_the_desk_ignores_is_reported(app, desk):
    app.set_control(True)
    desk.ignore = {"aux/ch12/mute"}
    do(app, lambda: app.ask_pa("own"))
    assert "didn't take 1 of 3" in app.message and "aux/ch12/mute" in app.message


def test_an_old_question_cannot_be_confirmed(app):
    app.set_control(True)
    app.ask_pa("own")
    token = app.snapshot()["ask"]["token"]
    app.cancel()
    with pytest.raises(Refused):
        app.confirm(token)


def test_losing_the_desk_mid_change_is_said(app, desk):
    do(app, app.ask_learn)
    app.set_control(True)
    app.glide_s = 2.0
    desk.move("line/ch1/volume", .1)
    wait(lambda: app.link.get("line/ch1/volume") < .11)
    app.ask_preset("full")
    app.confirm(app.snapshot()["ask"]["token"])
    time.sleep(0.4)
    desk.stop()
    wait(lambda: not app.busy)
    assert "Lost the desk part way" in app.message and not app.control


# ---------------------------------------------------------------- levels and settings


def test_level_ignores_gaps_and_single_hits():
    steady, gappy = Levels(), Levels()
    for i in range(300):
        steady.add(i / 20, {1: -20.0})
        gappy.add(i / 20, {1: -20.0 if i % 3 else -90.0})
    assert steady.average([1])[0] == pytest.approx(-20) and gappy.average([1])[0] == pytest.approx(-20)
    assert gappy.average([1])[1] == pytest.approx(10, abs=0.2)
    gappy.add(15.0, {1: 0.0})  # one hit
    assert gappy.average([1])[0] < -16


def test_learn_does_not_save_wireless_hiss_as_the_singer(app):
    feed(app, 0.1)
    app.link.on_levels = None
    time.sleep(0.2)
    rng, now = random.Random(2), time.monotonic()
    app.levels.clear()
    for i in range(240):
        lv = {c: {6: -17, 7: -16, 8: -15.5, 9: -21, 10: -21}.get(c, -96.0) for c in range(1, 33)}
        app.levels.add(now - 15 + i / 16, lv | {1: -19.8 + rng.uniform(-1.6, 2.0)})
    assert part(app, "stew")["status"] == "hiss" and part(app, "stew")["now"] is None
    before = app.settings.preset["targets"]["house"]["stew"]
    app.ask_learn()
    assert "STEW" in " ".join(app.snapshot()["ask"]["warnings"])
    do(app, app.ask_learn)
    assert app.settings.preset["targets"]["house"]["stew"] == before
    # hiss on its own isn't someone playing, so the speaker check can run
    app.levels.clear()
    for i in range(240):
        app.levels.add(now - 15 + i / 16, {c: -96.0 for c in range(1, 33)} | {1: -19.8 + rng.uniform(-1.6, 2.0)})
    assert not app.signal()


def test_one_instrument_on_its_own_shows_as_playing(app):
    app.link.on_levels = None
    now = time.monotonic()
    app.levels.clear()
    for i in range(200):
        app.levels.add(now - 12 + i / 16, {c: -23.5 if c == 7 else -96.0 for c in range(1, 33)})
    assert part(app, "jamie_gtr")["status"] == "playing"


def test_band_line_holds_when_most_of_the_band_stops(app):
    feed(app)
    app.link.on_levels = None
    feed(app)
    first = app._measure("house")[1]
    now = time.monotonic()
    app.levels.clear()
    for i in range(280):
        app.levels.add(now - 14 + i / 20, {c: -16.0 if c == 7 else -96.0 for c in range(1, 33)})
    assert app._measure("house")[1] == first


def test_settings_survive_restart_and_a_broken_file_is_kept(tmp_path):
    s = Settings(tmp_path)
    s.save_as("Pub, no drums")
    assert Settings(tmp_path).preset["name"] == "Pub, no drums"
    with pytest.raises(SettingsError):
        s.save_as("pub, NO drums")
    s.path.write_text("{oops", "utf8")
    again = Settings(tmp_path)
    assert again.problem and again.active == "full" and list(tmp_path.glob("settings.broken-*.json"))


def test_settings_cannot_point_at_a_monitor_mix():
    d = defaults()
    d["low_mixes"][0]["mix"] = 3
    with pytest.raises(SettingsError):
        check(d)


def test_adding_keys_needs_no_code(app, tmp_path):
    d = json.loads(json.dumps(app.settings.d))
    d["parts"].append({"id": "keys", "name": "KEYS", "kind": "keys", "channels": [14, 15]})
    check(d)
    app.settings.d = d
    assert part(app, "keys")["target"] == -8.5 and app.allowed("line/ch15/volume")


# ------------------------------------------------------------------ pans

def _pan_scene(app, desk) -> None:
    """Learn Full band with the guitars wide, then Acoustic with ACOUSTIC to one side."""
    do(app, lambda: app.ask_pa("house")) if app.desk_pa() != "house" else None
    app.ask_learn()
    app.confirm(app.snapshot()["ask"]["token"])
    app.ask_preset("acoustic")
    desk.move("line/ch11/pan", 0.7)
    desk.move("line/ch2/pan", 0.3)
    wait(lambda: abs(app.link.get("line/ch2/pan") - 0.3) < 1e-3, what="pan seen")
    app.ask_learn()
    lines = app.snapshot()["ask"]["lines"]
    assert any(x.startswith("Pans: CHRIS L 40") and "ACOUSTIC R 40" in x for x in lines), lines
    app.confirm(app.snapshot()["ask"]["token"])


def test_each_preset_brings_its_own_pans_and_undo_puts_them_back(app, desk):
    _pan_scene(app, desk)
    app.set_control(True)
    monitors = {k: v for k, v in desk.values.items() if k.endswith("_pan")}
    do(app, lambda: app.ask_preset("full"))
    assert desk.values["line/ch11/pan"] == pytest.approx(0.5, abs=1e-3)
    assert desk.values["line/ch2/pan"] == pytest.approx(0.5, abs=1e-3)
    assert desk.values["line/ch7/pan"] == 0.0 and "didn't" not in app.message
    do(app, lambda: app.ask_preset("acoustic"))
    assert desk.values["line/ch2/pan"] == pytest.approx(0.3, abs=1e-3)
    app.undo()
    wait(lambda: not app.busy, what="undone")
    assert desk.values["line/ch2/pan"] == pytest.approx(0.5, abs=1e-3)
    assert app.settings.active == "full"
    assert {k: v for k, v in desk.values.items() if k.endswith("_pan")} == monitors


def test_pans_are_kept_for_each_pa(app, desk):
    _pan_scene(app, desk)
    assert "house" in app.settings.preset["learned"] and "own" not in app.settings.preset["learned"]
    assert app.settings.preset["learned"]["house"]["pans"]["line/ch2/pan"] == pytest.approx(0.3, abs=1e-3)


def test_if_the_monitors_turn_too_the_pans_go_back_and_it_says_so(app, desk):
    _pan_scene(app, desk)
    desk.pans_follow = True
    moved = [k for k in desk.values if k.startswith(("line/ch2/", "line/ch11/")) and k.endswith("_pan")]
    for k in moved:
        desk.move(k, desk.values[k.split("aux")[0] + "pan"])
    wait(lambda: all(abs(app.link.get(k) - desk.values[k]) < 1e-3 for k in moved), what="monitor pans seen")
    app.set_control(True)
    do(app, lambda: app.ask_preset("full"))
    assert desk.values["line/ch2/pan"] == pytest.approx(0.3, abs=1e-3)
    assert desk.values["line/ch2/aux3_pan"] == pytest.approx(0.3, abs=1e-3)
    assert "Pans were put back" in app.message and "didn't come back" not in app.message


def test_linked_pairs_and_monitor_pans_can_never_be_written(app, desk):
    assert app.allowed("line/ch1/pan") and not app.allowed("line/ch9/pan") and not app.allowed("line/ch4/pan")
    for key in ("line/ch1/aux3_pan", "line/ch1/stereopan", "aux/ch3/pan", "main/ch1/pan", "fxreturn/ch1/pan", "line/ch9/pan"):
        with pytest.raises(PermissionError):
            app.link.write(key, 0.5)
    desk.move("line/ch1/link", 1.0)  # linked on the desk later
    wait(lambda: app.link.get("line/ch1/link") > 0.5, what="link seen")
    assert not app.allowed("line/ch1/pan")


def test_a_mix_saved_without_pans_leaves_them_alone(app, desk):
    _pan_scene(app, desk)
    del app.settings.d["presets"]["full"]["learned"]["house"]["pans"]
    desk.move("line/ch1/volume", 0.5)
    wait(lambda: abs(app.link.get("line/ch1/volume") - 0.5) < 1e-3, what="fader seen")
    app.set_control(True)
    app.ask_preset("full")
    ask = app.snapshot()["ask"]
    assert any("before pans were kept" in w for w in ask["warnings"]) and not any("pan:" in x for x in ask["lines"])
    app.confirm(ask["token"])
    wait(lambda: not app.busy, what="done")
    assert desk.values["line/ch2/pan"] == pytest.approx(0.3, abs=1e-3)


def test_the_strip_shows_the_pan_and_what_the_preset_has(app, desk):
    _pan_scene(app, desk)
    by = {p["id"]: p for p in app.snapshot()["parts"]}
    assert (by["chris"]["pan"], by["chris"]["pan_saved"]) == ("L 40", "L 40")
    assert by["jamie_gtr"]["pan"] == "L 100" and by["drums"]["pan"] is None
    desk.move("line/ch2/pan", 0.5)
    wait(lambda: {p["id"]: p for p in app.snapshot()["parts"]}["chris"]["pan"] == "C", what="pan shown")
