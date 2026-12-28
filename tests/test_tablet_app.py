"""The tablet's own screens (tablet/), in a browser, working the pretend desk through the real way in."""

from __future__ import annotations

import importlib.util
import threading
import time
from pathlib import Path

import pytest

from auto_mix.desk.scale import fader_db
from auto_mix.hands import KINDS

from .conftest import wait


@pytest.fixture
def pg(app, desk):
    sync = pytest.importorskip("playwright.sync_api")
    spec = importlib.util.spec_from_file_location("dev", Path(__file__).parent.parent / "tablet/dev.py")
    dev = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(dev)
    app.tablets.d["tried"] = list(KINDS)
    app.tablets.port = 0
    app.tablets.do("on")
    app.tablets.port = app.tablets._srv.server_address[1]
    app.set_control(True)
    srv = dev.serve(0, {8766: app.tablets.port, 8830: 1, 8505: 1})     # nothing answers on 1
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    with sync.sync_playwright() as pw:
        try:
            browser = pw.chromium.launch()
        except sync.Error:
            pytest.skip("no browser here")
        page = browser.new_context(viewport={"width": 1280, "height": 800}, has_touch=True).new_page()
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.goto(f"http://127.0.0.1:{srv.server_address[1]}/")
        page.click("[data-do=add][data-id=auto]")                      # it found Auto Mix by itself
        app.tablets.do("pin")
        for k in app.tablets.view()["pin"]:
            page.click(f"[data-k='{k}']")
        page.click("text=OK")
        page.wait_for_selector("text=/Connected to/")
        page.click("nav >> text=Home")
        page.wait_for_selector(".strip .cap")
        yield page
        browser.close()
        assert not errors
    srv.shutdown()


def level(desk, key="line/ch1/volume"):
    return fader_db(desk.values[key])


def middle(page, what):
    b = page.locator(what).first.bounding_box()
    return b["x"] + b["width"] / 2, b["y"] + b["height"] / 2


def test_home_with_only_auto_mix_running(app, desk, pg):
    assert pg.locator(".strip .plate").all_inner_texts()[0].startswith("STEW")
    text = pg.locator("#app").inner_text()
    assert "DMX Suite isn't connected" in text and "Plugin Host isn" in text
    assert pg.locator("[data-what=blackout]").is_disabled() and pg.locator("[data-do=allDry]").is_disabled()
    was = level(desk)
    pg.click("[aria-label='STEW up']")
    wait(lambda: abs(level(desk) - was - 1) < 0.15, what="up 1 dB")
    for _ in range(3):
        pg.click("[aria-label='STEW down']")
    wait(lambda: abs(level(desk) - was + 2) < 0.2, what="three quick presses, 3 dB")
    pg.click(".strip >> nth=0 >> text=Mute")
    wait(lambda: desk.values["line/ch1/mute"] > 0.5, what="muted")
    pg.wait_for_selector(".strip >> nth=0 >> text=MUTED")
    pg.click("[data-what=talk]")
    wait(lambda: desk.values["fxreturn/ch1/mute"] > 0.5, what="effects off")


def test_a_fader_moves_with_the_finger_and_a_tap_never_jumps_it(app, desk, pg):
    was = level(desk)
    b = pg.locator("[data-f='m/main/stew']").bounding_box()
    pg.mouse.click(b["x"] + b["width"] / 2, b["y"] + b["height"] * 0.9)
    time.sleep(0.4)
    assert abs(level(desk) - was) < 0.05
    x, y = middle(pg, "[data-f='m/main/stew'] .cap")
    pg.mouse.move(x, y)
    pg.mouse.down()
    for i in range(1, 11):
        pg.mouse.move(x, y + 8 * i)
        time.sleep(0.02)
    held = middle(pg, "[data-f='m/main/stew'] .cap")[1]
    assert abs(held - y - 80) < 3                                      # under the finger
    pg.mouse.up()
    wait(lambda: level(desk) < was - 4, what="down with the finger")
    end = level(desk)
    time.sleep(1.5)                                                    # and it stays there once the desk's own word is back
    assert abs(middle(pg, "[data-f='m/main/stew'] .cap")[1] - held) < 3 and abs(level(desk) - end) < 0.05
    pg.click("nav >> text=Mixer")
    pg.click("[data-do=undo]")
    wait(lambda: abs(level(desk) - was) < 0.05, what="undone")


def test_two_fingers_two_faders(app, desk, pg):
    was = level(desk), level(desk, "line/ch2/volume")
    pg.evaluate("""async () => {
      const at = (k) => document.querySelector(`[data-f='m/main/${k}']`), wait = () => new Promise((r) => setTimeout(r, 40));
      const send = (k, id, type, y) => at(k).dispatchEvent(
        new PointerEvent(type, { pointerId: id, clientX: 10, clientY: 300 + y, bubbles: true }));
      send('stew', 11, 'pointerdown', 0); send('chris', 12, 'pointerdown', 0);
      for (let i = 1; i < 9; i++) { send('stew', 11, 'pointermove', 6 * i);
        send('chris', 12, 'pointermove', 9 * i); await wait(); }
      send('stew', 11, 'pointerup', 0); send('chris', 12, 'pointerup', 0);
    }""")
    wait(lambda: level(desk) < was[0] - 2 and level(desk, "line/ch2/volume") < was[1] - 3, what="both moved")


def test_one_channel_and_a_monitor(app, desk, pg):
    pg.click("nav >> text=Mixer")
    pg.click(".plate >> nth=0")
    q = desk.values["line/ch1/eq/eqgain2"]
    pg.click("[data-by='1'][data-key='q/stew/gain2']")
    wait(lambda: desk.values["line/ch1/eq/eqgain2"] > q + 0.02, what="EQ up 1 dB")
    pg.click("[data-v=Compression]")
    pg.click("[data-by='-1'][data-key='q/stew/threshold']")
    pg.click("text=Done")
    pg.click(".mix >> nth=1")                                          # the first monitor
    pg.wait_for_selector(".page.blue")
    mix = next(m for m in app.hands.mixes() if m["kind"] == "monitor")
    key = f"line/ch1/aux{mix['auxes'][0]}"
    was = level(desk, key)
    pg.click("[aria-label='STEW down']")
    wait(lambda: level(desk, key) < was - 0.8, what="only the monitor's own level")


def test_lock_and_losing_auto_mix(app, desk, pg):
    pg.click("text=Lock")
    was = level(desk)
    pg.click("[aria-label='STEW up']")
    x, y = middle(pg, "[data-f='m/main/stew'] .cap")
    pg.mouse.move(x, y)
    pg.mouse.down()
    pg.mouse.move(x, y + 60)
    pg.mouse.up()
    time.sleep(0.5)
    assert abs(level(desk) - was) < 0.05
    pg.click("text=Unlock")
    app.tablets.close()
    pg.wait_for_selector("text=Auto Mix Live isn't connected", timeout=15000)
    app.tablets.start()
    pg.wait_for_selector(".strip .cap >> visible=true", timeout=15000)  # back by itself, no PIN
    pg.wait_for_selector("text=Auto Mix Live isn't connected", state="detached", timeout=15000)


def test_auto_mixs_own_screen_from_another_machine(app, desk, pg):
    """Some of what a browser can do is only there on localhost, so this one goes by the PC's own address."""
    from auto_mix.web.tablet import COOKIE, addresses

    if not addresses():
        pytest.skip("no network here")
    url = f"http://{addresses()[0]}:{app.tablets.port}"
    app.tablets.do("pin")
    key = app.tablets.pair(app.tablets.view()["pin"], "Second")
    page = pg.context.new_page()
    pg.context.add_cookies([{"name": COOKIE, "value": key, "url": url}])
    page.goto(url)
    page.wait_for_selector("#strips >> text=STEW")
    page.close()


def test_another_pc_and_back_without_a_new_pin(app, desk, pg, monkeypatch):
    from auto_mix.web import tablet

    pg.click(".logo")
    mine = app.tablets.d["tablets"]
    monkeypatch.setattr(tablet.socket, "gethostname", lambda: "OTHER-PC")   # the same program on another PC, that hasn't met it
    app.tablets.close()
    app.tablets.d["tablets"] = []
    app.tablets.start()
    pg.wait_for_selector("[data-do=add][data-id=auto]", timeout=20000)
    monkeypatch.undo()
    app.tablets.d["tablets"] = mine
    pg.wait_for_selector("text=/Connected to/", timeout=20000)
