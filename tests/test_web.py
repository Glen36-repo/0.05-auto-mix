from __future__ import annotations

import asyncio
import json
import urllib.error
import urllib.request

import pytest

from auto_mix.web.server import serve

from .conftest import wait


@pytest.fixture
def url(app):
    srv = serve(app, 0)
    yield f"http://127.0.0.1:{srv.server_address[1]}"
    srv.shutdown()


def post(url, name, body=None, headers=None):
    r = urllib.request.Request(f"{url}/api/do/{name}", json.dumps(body or {}).encode(),
                               headers={"X-Auto-Mix": "1"} | (headers or {}))
    try:
        with urllib.request.urlopen(r) as x:
            return x.status, json.load(x)
    except urllib.error.HTTPError as e:
        return e.code, e.read()


def test_other_sites_cannot_press_our_buttons(url, desk):
    assert post(url, "control", {"on": True}, {"X-Auto-Mix": "0"})[0] == 403
    assert post(url, "control", {"on": True}, {"Host": "evil.example"})[0] == 403
    assert post(url, "nope")[0] == 404 and post(url, "target", {"id": "stew"})[0] == 400


def test_static_stays_inside_its_folder(url):
    for path in ("/../server.py", "/..%2fserver.py", "//etc/passwd"):
        with pytest.raises(urllib.error.HTTPError):
            urllib.request.urlopen(url + path)


def test_claude_reads_but_has_no_way_to_change_anything(url, desk):
    pytest.importorskip("mcp")
    from auto_mix.mcp_server import build

    server = build(int(url.rsplit(":", 1)[1]))
    names = {t.name for t in asyncio.run(server.list_tools())}
    assert names == {"get_status", "get_mix", "list_presets", "get_log", "get_soundcheck", "get_analysis", "get_tune",
                     "get_learned"}
    assert "STEW" in str(asyncio.run(server.call_tool("get_mix", {})))
    assert desk.writes == []


def test_live_meters(app, url, desk):
    wait(lambda: app.link.meters_at > 0)
    m = app.meters()
    assert m["parts"]["jamie_gtr"] == pytest.approx(-16, abs=3) and m["parts"]["acoustic"] < -90
    # Main shows what goes out, so it follows the Main fader
    desk.move("main/ch1/volume", 0.6)
    before = m["main"]
    wait(lambda: (app.meters()["main"] or -99) > before + 5)
    # muted sub: nothing goes out
    assert m["low"]["sub"] is None
    desk.move("aux/ch11/mute", 0.0)
    wait(lambda: app.meters()["low"]["sub"] is not None)
    assert -45 < app.meters()["low"]["sub"] < -10
    with urllib.request.urlopen(url + "/api/meters", timeout=3) as r:
        assert "parts" in json.loads(r.readline().removeprefix(b"data: "))
    desk.silent = True
    wait(lambda: app.meters()["main"] is None)


def test_the_screen(app, url, desk):
    sync = pytest.importorskip("playwright.sync_api")
    with sync.sync_playwright() as pw:
        try:
            browser = pw.chromium.launch()
        except sync.Error:
            pytest.skip("no browser here")
        page = browser.new_page(viewport={"width": 1280, "height": 840})
        errors: list[str] = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.goto(url)
        sync.expect(page.locator("#link")).to_have_text("24R live")
        assert page.locator(".strip").count() == 9
        sync.expect(page.get_by_role("button", name="House FOH")).to_have_attribute("aria-pressed", "true")
        page.wait_for_function("document.querySelector('.strip.gtr .meter em').style.bottom.includes('%')")
        bars = page.locator(".strip .meter i")
        gtr, aco = (bars.nth(n).evaluate("e => parseFloat(e.style.clipPath.slice(6))") for n in (3, 7))
        assert gtr < 40 and aco == 100  # guitar showing, acoustic silent
        # view only: the toggle explains itself and nothing moves
        page.get_by_role("button", name="0.05 FOH").click()
        sync.expect(page.locator("#msg")).to_contain_text("Turn Control on")
        assert desk.writes == []
        page.locator("#control").click()
        page.get_by_role("button", name="0.05 FOH").click()
        page.get_by_role("button", name="Do it").click()
        wait(lambda: app.desk_pa() == "own" and not app.busy)
        sync.expect(page.locator("#bassto")).to_have_text("Sub + Bass Cab")
        page.get_by_role("button", name="Mute DRUMS").click()
        sync.expect(page.locator(".strip.drums .chip")).to_have_text("MUTED")
        page.get_by_label("STEW target in dB").focus()
        page.keyboard.press("ArrowUp")
        wait(lambda: app.settings.preset["targets"]["own"]["stew"] == -1.0)
        # the wheel moves the fader it's over, and only that one
        chris = app.settings.preset["targets"]["own"]["chris"]
        page.locator(".strip .fader").nth(0).hover()
        for _ in range(4):
            page.mouse.wheel(0, 100)
        wait(lambda: app.settings.preset["targets"]["own"]["stew"] == -3.0)
        page.mouse.wheel(0, -200)
        page.locator(".strip .fader").nth(1).hover()
        page.mouse.wheel(0, -100)
        wait(lambda: app.settings.preset["targets"]["own"]["chris"] == chris + 0.5)
        assert app.settings.preset["targets"]["own"]["stew"] == -2.0
        page.locator("#saveas").click()
        page.get_by_label("Name").fill("Pub")
        page.keyboard.press("Enter")
        sync.expect(page.get_by_role("button", name="Pub")).to_have_attribute("aria-pressed", "true")
        # soundcheck: start, change to step by step and back, stop
        page.get_by_role("button", name="AUTO", exact=True).click()
        page.get_by_role("button", name="START").click()
        page.get_by_role("button", name="Start", exact=True).click()
        sync.expect(page.locator("#badge")).to_have_text("AUTO RUNNING")
        page.get_by_role("button", name="Step by step").click()
        sync.expect(page.locator(".steps")).to_contain_text("Band balance")
        page.get_by_role("button", name="Skip", exact=True).click()
        page.get_by_role("button", name="On the fly").click()
        page.get_by_role("button", name="ACOUSTIC, Not heard").click()
        wait(lambda: app.check.part("acoustic").skipped)
        page.locator(".bigstop").click()
        sync.expect(page.locator("#soundcheck h1")).to_have_text("STOPPED")
        page.get_by_role("button", name="Set up mic").click()
        page.get_by_label("Desk channel").select_option("4")
        wait(lambda: app._mic_raw(5.0) is not None)
        page.get_by_label("Sound level meter reading").fill("95")
        page.get_by_role("button", name="Calibrate", exact=True).click()
        wait(lambda: app.mic_problem() == "")
        page.locator("#micdlg").get_by_role("button", name="Close").click()
        page.get_by_role("button", name="Analyse", exact=True).click()
        page.locator("#analyse").get_by_role("button", name="Analyse").click()
        wait(lambda: app.analysis is not None)
        page.get_by_role("button", name="Mix", exact=True).click()
        page.locator("#stop").click()
        sync.expect(page.locator("#control")).to_have_text("View only")
        assert errors == []
        browser.close()
