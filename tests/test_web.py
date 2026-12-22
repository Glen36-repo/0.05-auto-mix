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
    assert names == {"get_status", "get_mix", "list_presets", "get_log"}
    assert "STEW" in str(asyncio.run(server.call_tool("get_mix", {})))
    assert desk.writes == []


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
        page.locator("#saveas").click()
        page.get_by_label("Name").fill("Pub")
        page.keyboard.press("Enter")
        sync.expect(page.get_by_role("button", name="Pub")).to_have_attribute("aria-pressed", "true")
        page.locator("#stop").click()
        sync.expect(page.locator("#control")).to_have_text("View only")
        assert errors == []
        browser.close()
