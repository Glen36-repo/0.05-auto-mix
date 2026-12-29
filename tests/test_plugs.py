"""The Plugin Host's racks and the safety net, against the pretend desk and a made-up Plugin Host."""

from __future__ import annotations

import time
from typing import Any

import pytest

from auto_mix.core import AutoMix, Refused
from auto_mix.desk.link import WriteRefused
from auto_mix.desk.sim import FakeDesk
from auto_mix.plugs import Plugs
from auto_mix.web.server import actions
from auto_mix.web.tablet import SCREEN

from .conftest import wait


class Host:
    """What the Plugin Host tells its own screen, on its first port only."""

    def __init__(self) -> None:
        self.up, self.sound, self.running, self.rev = True, True, True, 1
        self.racks = [self.rack("s1", "STEW", 0, 25), self.rack("s7", "JAMIE GTR", 6, 26)]
        self.levels = {"s1": [-20.0, -20.0, -21.0, -21.0, -100.0], "s7": [-18.0, -18.0, -18.0, -18.0, -100.0]}
        self.asked = 0

    @staticmethod
    def rack(rack_id: str, name: str, src: int, out: int, **more: Any) -> dict[str, Any]:
        return {"id": rack_id, "name": name, "in": src, "out": out, "stereo": False, "mute": False, "fader": 0.0,
                "plugins": []} | more

    def __call__(self, port: int, path: str) -> Any:
        self.asked += 1
        if not self.up or port != 8805:
            return None
        if path == "/api/state":
            return {"host": True, "rev": self.rev, "version": "0.5.0", "inputs": self.racks}
        return {"rev": self.rev, "sound": self.sound, "running": self.running, "strips": self.levels}

    def change(self, **rack: Any) -> None:
        self.racks[0] |= rack
        self.rev += 1


@pytest.fixture
def host(app: AutoMix) -> Host:
    h = Host()
    app.plugs.fetch = h
    wait(lambda: len(app.plugs.racks) == 2 and not app.plugs.down(), what="Plugin Host found")
    return h


def lr(desk: FakeDesk, c: int) -> float:
    return desk.values[f"line/ch{c}/lr"]


def rack(app: AutoMix, rack_id: str = "s1") -> dict[str, Any]:
    return next(r for r in app.snapshot()["plugins"]["racks"] if r["id"] == rack_id)


def on(app: AutoMix, desk: FakeDesk, rack_id: str = "s1") -> None:
    """Control on, the return out of Main as on a desk set up dry, then onto its plugins."""
    app.set_control(True)
    app.plugs.switch(rack_id, False)
    app.plugs.switch(rack_id, True)
    src, back = next((r["ch"][0], r["back"][0]) for r in app.plugs.racks if r["id"] == rack_id)
    wait(lambda: lr(desk, src) == 0.0 and lr(desk, back) == 1.0, what="on its plugins")


def test_finds_the_host_and_says_where_each_rack_is(app, desk, host):
    p = app.snapshot()["plugins"]
    assert p["found"] and not p["down"] and p["version"] == "0.5.0" and not p["armed"]
    assert [(r["name"], r["from"], r["back"]) for r in p["racks"]] == [("STEW", [1], [26]), ("JAMIE GTR", [7], [27])]
    assert rack(app)["where"] == "both"  # the pretend desk starts with every channel in Main
    assert not desk.writes


def test_view_only_changes_nothing(app, desk, host):
    with pytest.raises(Refused, match="View only"):
        app.plugs.switch("s1", True)
    assert not desk.writes


def test_plugins_and_back_to_dry(app, desk, host):
    on(app, desk)
    assert lr(desk, 1) == 0.0 and lr(desk, 26) == 1.0
    assert desk.values["line/ch26/volume"] == pytest.approx(desk.values["line/ch1/volume"], abs=1e-4)
    assert desk.values["line/ch26/mute"] == desk.values["line/ch1/mute"] == 0.0
    assert desk.values["line/ch26/pan"] == pytest.approx(desk.values["line/ch1/pan"])
    p = app.snapshot()["plugins"]
    assert p["on"] == ["STEW"] and p["armed"] and not p["alarm"]
    # nothing else on the channel's own strip was touched
    assert {k for k, _ in desk.writes if k.startswith("line/ch1/")} == {"line/ch1/lr"}
    app.plugs.switch("s1", False)
    wait(lambda: lr(desk, 1) == 1.0 and lr(desk, 26) == 0.0, what="dry")
    assert rack(app)["where"] == "dry"
    with pytest.raises(Refused, match="already dry"):
        app.plugs.switch("s1", False)


def test_the_return_follows_its_channel(app, desk, host):
    on(app, desk)
    desk.move("line/ch1/volume", 0.5)  # a hand on the desk
    wait(lambda: abs(desk.values["line/ch26/volume"] - 0.5) < 1e-4, what="the return followed the fader")
    desk.move("line/ch1/mute", 1.0)
    wait(lambda: desk.values["line/ch26/mute"] == 1.0, what="the return followed the mute")
    desk.move("line/ch1/pan", 0.3)
    wait(lambda: abs(desk.values["line/ch26/pan"] - 0.3) < 1e-4, what="the return followed the pan")
    assert lr(desk, 1) == 0.0 and lr(desk, 26) == 1.0


def test_a_return_the_desk_wont_move_isnt_hammered(app, desk, host):
    on(app, desk)
    desk.ignore.add("line/ch26/pan")
    desk.move("line/ch1/pan", 0.2)
    time.sleep(1.5)
    assert len([k for k, _ in desk.writes if k == "line/ch26/pan"]) <= 10


@pytest.mark.parametrize("what, why", [("up", "stopped answering"), ("sound", "sound is off"), ("running", "sound card stopped")])
def test_falls_back_to_dry_when_the_host_stops(app, desk, host, what, why):
    on(app, desk)
    setattr(host, what, False)
    wait(lambda: lr(desk, 1) == 1.0 and lr(desk, 26) == 0.0, what="back to dry")
    r = rack(app)
    assert r["where"] == "dry" and why in r["fell"]["why"] and "went back to dry" in app.message
    # and it stays dry when the Plugin Host comes back
    setattr(host, what, True)
    wait(lambda: not app.plugs.down(), what="host back")
    assert lr(desk, 1) == 1.0 and lr(desk, 26) == 0.0 and rack(app)["fell"]
    app.plugs.switch("s1", True)
    wait(lambda: lr(desk, 1) == 0.0 and lr(desk, 26) == 1.0, what="on its plugins again")
    assert not rack(app)["fell"]


def test_falls_back_when_the_host_hears_nothing_of_a_channel_the_desk_hears(app, desk, host):
    on(app, desk, "s7")  # a guitar: steady, about -16 on the desk's meter
    host.levels["s7"] = [-100.0, -100.0, -100.0, -100.0, -100.0]
    wait(lambda: lr(desk, 7) == 1.0 and lr(desk, 27) == 0.0, what="back to dry")
    assert "can't hear the desk" in rack(app, "s7")["fell"]["why"]


def test_falls_back_when_nothing_comes_out_of_a_rack(app, desk, host):
    on(app, desk, "s7")
    host.levels["s7"] = [-16.0, -16.0, -100.0, -100.0, -100.0]
    wait(lambda: lr(desk, 7) == 1.0, what="back to dry")
    assert "nothing is coming out" in rack(app, "s7")["fell"]["why"]


def test_a_quiet_channel_is_not_a_dead_rack(app, desk, host):
    on(app, desk, "s7")
    desk.plays[7] = (-60.0, 0.0)  # nobody playing: the rack's meters are down too
    host.levels["s7"] = [-100.0, -100.0, -100.0, -100.0, -100.0]
    time.sleep(2.5)
    assert lr(desk, 7) == 0.0 and lr(desk, 27) == 1.0 and not rack(app, "s7")["fell"]


def test_with_control_off_it_warns_and_waits(app, desk, host):
    on(app, desk)
    app.set_control(False)
    n = len(desk.writes)
    host.up = False
    wait(lambda: app.plugs.down(), what="host gone")
    p = app.snapshot()["plugins"]
    assert "only reach the PA through the Plugin Host" in p["alarm"] and not p["armed"]
    assert len(desk.writes) == n and lr(desk, 1) == 0.0
    app.set_control(True)
    wait(lambda: lr(desk, 1) == 1.0 and lr(desk, 26) == 0.0, what="back to dry once Control is on")


def test_undo_puts_a_switch_back(app, desk, host):
    on(app, desk)
    desk.writes.clear()
    t = time.monotonic()
    app.undo()
    wait(lambda: not app.busy and lr(desk, 1) == 1.0 and lr(desk, 26) == 0.0, what="undone")
    assert time.monotonic() - t < 1.0  # no fade: on the real desk a fade left the channel out of Main for 4.5 s
    assert rack(app)["where"] == "dry"
    keys = [k for k, _ in desk.writes]
    assert keys.index("line/ch1/lr") < keys.index("line/ch26/lr")  # its own strip is back before the return goes


def test_undoing_dry_goes_back_to_plugins_only_if_they_are_there(app, desk, host):
    on(app, desk)
    app.plugs.switch("s1", False)
    wait(lambda: lr(desk, 1) == 1.0 and lr(desk, 26) == 0.0, what="dry")
    host.sound = False
    wait(lambda: app.plugs.down() != "", what="the sound going off")
    with pytest.raises(Refused, match="Not yet"):
        app.undo()
    assert lr(desk, 1) == 1.0 and lr(desk, 26) == 0.0
    host.sound = True
    wait(lambda: app.plugs.down() == "", what="the sound coming back")
    app.undo()
    wait(lambda: lr(desk, 1) == 0.0 and lr(desk, 26) == 1.0, what="back on its plugins")


def test_dry_leaves_the_return_muted_and_down(app, desk, host):
    on(app, desk)
    app.plugs.switch("s1", False)
    wait(lambda: lr(desk, 26) == 0.0 and desk.values["line/ch26/mute"] == 1.0 and desk.values["line/ch26/volume"] == 0.0,
         what="the return put away")
    assert desk.values["line/ch1/mute"] == 0.0 and desk.values["line/ch1/volume"] > 0.1  # the channel's own strip isn't touched
    app.plugs.switch("s1", True)
    wait(lambda: lr(desk, 26) == 1.0 and desk.values["line/ch26/mute"] == 0.0, what="on its plugins again, and heard")
    host.sound = False
    wait(lambda: lr(desk, 1) == 1.0 and desk.values["line/ch26/mute"] == 1.0 and desk.values["line/ch26/volume"] == 0.0,
         what="the same after the safety net")


def test_a_return_on_a_mic_input_is_refused(app, desk, host):
    """On the real desk, 29/12/2026: the returns were still on analogue inputs, one of them on a singer's mic."""
    app.set_control(True)
    desk.values["line/ch26/inputsrc"] = 0.0
    app.link.state["line/ch26/inputsrc"] = 0.0
    assert "isn't set to USB" in rack(app)["problem"]
    with pytest.raises(Refused, match="USB"):
        app.plugs.switch("s1", True)
    app.link.state["line/ch26/inputsrc"] = 0.667
    assert rack(app)["problem"] == ""


def master(app, desk, host, **more):
    """A master rack: mixes 13 and 14 as a stereo Subgroup out on USB 53 and 54, back on channels 29 and 30."""
    for k, v in ({"aux/ch13/lr_assign": 1.0, "aux/ch14/lr_assign": 1.0, "aux/ch13/busmode": 0.5, "aux/ch14/busmode": 0.5,
                 "line/ch29/lr": 0.0, "line/ch30/lr": 0.0, "line/ch29/assign_aux13": 0.0, "line/ch29/assign_aux14": 0.0,
                 "line/ch30/assign_aux13": 0.0, "line/ch30/assign_aux14": 0.0, "line/ch29/inputsrc": 0.667,
                 "line/ch30/inputsrc": 0.667} | more).items():
        desk.values[k] = v
        app.link.state[k] = v
    host.racks = [Host.rack("m", "MASTER", 52, 28, stereo=True)]
    host.levels = {"m": [-12.0, -12.0, -10.0, -10.0, -3.0]}
    host.rev += 1
    wait(lambda: [r["id"] for r in app.plugs.racks] == ["m"], what="the master rack")


def test_a_master_rack_swaps_a_mix_for_its_return(app, desk, host):
    master(app, desk, host)
    r = rack(app, "m")
    assert (r["mix"], r["from"], r["back"], r["where"], r["problem"]) == ([13, 14], [], [29, 30], "dry", "")
    app.set_control(True)
    before = {k: v for k, v in desk.values.items() if k.startswith(("line/ch29/", "line/ch30/"))}
    desk.writes.clear()
    app.plugs.switch("m", True)
    mixes = lambda: {desk.values["aux/ch13/lr_assign"], desk.values["aux/ch14/lr_assign"]}  # noqa: E731
    backs = lambda: {lr(desk, 29), lr(desk, 30)}  # noqa: E731
    wait(lambda: mixes() == {0.0} and backs() == {1.0}, what="the mix out of Main and its return in")
    assert {k for k, _ in desk.writes} == {"aux/ch13/lr_assign", "aux/ch14/lr_assign", "line/ch29/lr", "line/ch30/lr"}
    assert app.snapshot()["plugins"]["armed"]
    time.sleep(0.5)                                      # nothing is copied to a master's return
    assert {k: v for k, v in desk.values.items() if k in before and not k.endswith("/lr")} == \
        {k: v for k, v in before.items() if not k.endswith("/lr")}
    host.up = False                                      # the Plugin Host goes: the whole PA is back in Main by itself
    wait(lambda: mixes() == {1.0} and backs() == {0.0}, what="the mix back in Main")
    keys = [k for k, _ in desk.writes]
    assert keys.index("aux/ch13/lr_assign", 4) < keys.index("line/ch29/lr", 4)      # the band first, then the return out
    assert "stopped answering" in rack(app, "m")["fell"]["why"]
    assert all(desk.values[f"line/ch29/{k}"] == before[f"line/ch29/{k}"] for k in ("mute", "volume"))


def test_a_master_rack_goes_dry_when_nothing_comes_out_and_undo_is_at_once(app, desk, host):
    master(app, desk, host)
    app.set_control(True)
    app.plugs.switch("m", True)
    wait(lambda: lr(desk, 29) == 1.0, what="on")
    app.undo()
    wait(lambda: desk.values["aux/ch13/lr_assign"] == 1.0 and lr(desk, 29) == 0.0, what="undone")
    app.plugs.switch("m", True)
    wait(lambda: lr(desk, 29) == 1.0, what="on again")
    host.levels = {"m": [-12.0, -12.0, -100.0, -100.0, -100.0]}          # the band goes in, nothing comes out
    wait(lambda: desk.values["aux/ch13/lr_assign"] == 1.0 and lr(desk, 29) == 0.0, what="back to dry")
    assert "nothing is coming out" in rack(app, "m")["fell"]["why"]


def test_what_a_master_rack_needs(app, desk, host):
    master(app, desk, host, **{"aux/ch13/busmode": 0.0})
    assert "isn't set as a Subgroup" in rack(app, "m")["problem"]
    master(app, desk, host, **{"line/ch30/assign_aux13": 1.0})
    assert "round and round" in rack(app, "m")["problem"]
    master(app, desk, host, **{"line/ch29/inputsrc": 0.0})
    assert "isn't set to USB" in rack(app, "m")["problem"]
    app.set_control(True)
    with pytest.raises(Refused):
        app.plugs.switch("m", True)
    for key in ("aux/ch13/lr_assign", "aux/ch13/volume", "aux/ch13/mute", "aux/ch1/lr_assign", "line/ch29/volume"):
        with pytest.raises(WriteRefused):                # not even its own mix while it has a problem, and never a monitor
            app.link.write(key, 0.0)
    master(app, desk, host)
    app.link.write("aux/ch13/lr_assign", 1.0)
    for key in ("aux/ch13/volume", "aux/ch13/mute", "aux/ch13/busmode", "aux/ch1/lr_assign", "line/ch29/volume",
                "line/ch29/mute"):
        with pytest.raises(WriteRefused):
            app.link.write(key, 0.0)


def test_what_it_wont_switch(app, desk, host):
    app.set_control(True)
    host.racks = [Host.rack("b", "BASS", 5, 27), Host.rack("d", "DRUMS", 8, 28, stereo=True), Host.rack("x", "CHRIS", 1, 6),
                  Host.rack("n", "NOWHERE", 2, -1)]
    host.rev += 1
    wait(lambda: len(app.plugs.racks) == 4, what="new racks")
    why = {r["name"]: r["problem"] for r in app.snapshot()["plugins"]["racks"]}
    assert "sub or bass cab" in why["BASS"] and "sub or bass cab" in why["DRUMS"]
    assert "in use on the desk" in why["CHRIS"] and "no way in or no way back" in why["NOWHERE"]
    for r in "bdxn":
        with pytest.raises(Refused):
            app.plugs.switch(r, True)
    assert not desk.writes
    with pytest.raises(Refused, match="no rack"):
        app.plugs.switch("gone", True)


def test_not_while_the_host_is_down_or_the_rack_is_muted(app, desk, host):
    app.set_control(True)
    app.plugs.switch("s1", False)
    wait(lambda: lr(desk, 26) == 0.0, what="dry")
    host.change(mute=True)
    wait(lambda: app.plugs.racks[0]["mute"], what="muted")
    with pytest.raises(Refused, match="muted"):
        app.plugs.switch("s1", True)
    host.change(mute=False)
    host.sound = False
    wait(lambda: app.plugs.down(), what="sound off")
    with pytest.raises(Refused, match="sound is off"):
        app.plugs.switch("s1", True)
    assert lr(desk, 1) == 1.0 and lr(desk, 26) == 0.0


def test_only_a_racks_own_channels_may_be_written(app, desk, host):
    app.set_control(True)
    for key in ("line/ch28/lr", "line/ch2/lr", "line/ch26/aux5", "line/ch1/pan_x", "line/ch26/preampgain",
                "line/ch26/eq/eqgain1"):
        with pytest.raises(WriteRefused):
            app.link.write(key, 0.0)
    app.link.write("line/ch26/lr", 0.0)
    wait(lambda: lr(desk, 26) == 0.0, what="written")


def test_racks_are_remembered_for_when_the_host_isnt_there(app, desk, host, tmp_path):
    on(app, desk)
    later = Plugs(app, tmp_path, fetch=lambda port, path: None)
    assert [(r["name"], r["ch"], r["back"]) for r in later.racks] == [("STEW", [1], [26]), ("JAMIE GTR", [7], [27])]
    assert later.down() == "the Plugin Host isn't open on this PC" and later.where(later.racks[0]) == "plugins"
    later.tick(1000.0)  # a new copy of the app, Control on, the Plugin Host never seen: dry
    wait(lambda: lr(desk, 1) == 1.0 and lr(desk, 26) == 0.0, what="back to dry")


def test_the_screen_and_the_tablet_can_press_it(app, desk, host):
    app.set_control(True)
    actions(app)["plugins"]({"rack": "s1", "on": False})
    wait(lambda: lr(desk, 26) == 0.0, what="dry")
    assert rack(app)["where"] == "dry" and "plugins" in SCREEN


def test_the_plugins_screen(app, desk, host, tmp_path):
    sync = pytest.importorskip("playwright.sync_api")
    from auto_mix.web.server import serve
    srv = serve(app, 0)
    try:
        with sync.sync_playwright() as pw:
            try:
                browser = pw.chromium.launch()
            except sync.Error:
                pytest.skip("no browser here")
            page = browser.new_page(viewport={"width": 1280, "height": 840})
            errors: list[str] = []
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.goto(f"http://127.0.0.1:{srv.server_address[1]}")
            sync.expect(page.locator("#link")).to_have_text("24R live")
            page.locator("#control").click()
            page.locator("#plugs").click()
            sync.expect(page.locator("#plughost")).to_contain_text("is running with its sound on")
            row = page.locator("#pluglist li").filter(has_text="STEW")
            sync.expect(row).to_contain_text("Channel 1, back on 26. Both are in Main. Pick one.")
            row.get_by_role("button", name="Dry").click()
            sync.expect(row).to_contain_text("Dry")
            row.get_by_role("button", name="Plugins").click()
            sync.expect(row).to_contain_text("On its plugins")
            sync.expect(page.locator("#plugs")).to_have_text("Plugins: 1 on")
            sync.expect(page.locator("#plughost")).to_contain_text("The safety net is watching.")
            wait(lambda: lr(desk, 1) == 0.0 and lr(desk, 26) == 1.0, what="on its plugins")
            if shots := __import__("os").environ.get("SHOTS"):
                page.screenshot(path=f"{shots}/plugins-on.png")
            host.up = False
            sync.expect(row).to_contain_text("Went back to dry at")
            sync.expect(page.locator("#plugbad")).to_contain_text("STEW went back to dry")
            wait(lambda: lr(desk, 1) == 1.0 and lr(desk, 26) == 0.0, what="dry")
            if shots:
                page.screenshot(path=f"{shots}/went-dry.png")
            page.locator("#plugdlg [data-close]").click()
            sync.expect(page.locator("#plugbad")).to_be_visible()
            assert not errors
            browser.close()
    finally:
        srv.shutdown()
