from __future__ import annotations

import hashlib
import json
import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from auto_mix import keystore, update

from .conftest import wait
from .test_web import post, url  # noqa: F401 - a fixture

KEY = "github_pat_0123456789abcdefghij"
SETUP = b"MZ pretend installer" * 1000
NAME = "0.05-AUTO-MIX-Setup-9.0.0.exe"


@pytest.fixture
def github(monkeypatch, tmp_path):
    """A pretend GitHub: wants the key, and sends the download on to another address that must not see it."""
    g = {"digest": "sha256:" + hashlib.sha256(SETUP).hexdigest(), "code": 200, "leaked": False, "releases": None}

    class H(BaseHTTPRequestHandler):
        def do_GET(self):
            here, auth = f"http://127.0.0.1:{srv.server_port}", self.headers.get("Authorization")
            body = SETUP
            if self.path == "/file":
                g["leaked"] = g["leaked"] or bool(auth)
            elif auth != f"Bearer {KEY}" or g["code"] != 200:
                return self.send_error(401 if auth != f"Bearer {KEY}" else g["code"])
            elif self.path == "/asset":
                self.send_response(302)
                self.send_header("Location", here + "/file")
                return self.end_headers()
            else:
                a = [{"name": NAME, "url": here + "/asset", "digest": g["digest"]}]
                body = json.dumps(g["releases"] if g["releases"] is not None else [
                    {"tag_name": "v10.0.0", "draft": False, "prerelease": True, "assets": a},
                    {"tag_name": "v9.0.0", "draft": False, "prerelease": False, "assets": a}]).encode()
            self.send_response(200)
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *a):
            pass

    srv = HTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    monkeypatch.setenv("AUTO_MIX_UPDATE_URL", f"http://127.0.0.1:{srv.server_port}/")
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "local"))
    if sys.platform != "win32":  # Windows does this for real
        monkeypatch.setattr(keystore, "_dpapi", lambda name, raw: raw[::-1])
    yield g
    srv.shutdown()


def updater(tmp_path, blocked=lambda: "", hook=lambda p: True):
    u = update.Updater(tmp_path, blocked)
    u.hook = hook
    return u


def test_key_then_update(github, tmp_path):
    got = []
    u = updater(tmp_path, hook=lambda p: got.append((p.name, p.read_bytes())) or True)
    assert not u.check() and "Paste" in u.text and not u.has_key
    u.set_key(f"  {KEY}\n")
    assert u.has_key and u.found["version"] == "9.0.0" and keystore.load() == KEY
    assert KEY.encode() not in keystore.path().read_bytes() and KEY not in json.dumps(u.view())
    u.install()
    wait(lambda: got)
    assert got == [(NAME, SETUP)] and not github["leaked"]


def test_a_refused_key_is_not_kept_and_the_old_one_stays(github, tmp_path):
    u = updater(tmp_path)
    for bad in ("hello", KEY + "x", "a\r\nHost: evil"):
        u.set_key(bad)
        assert keystore.load() is None and not u.has_key and u.text
    u.set_key(KEY)
    u.set_key(KEY + "x")
    assert keystore.load() == KEY and u.has_key


@pytest.mark.parametrize("code, says", [(404, "can't see"), (500, "500"), (403, "later")])
def test_github_problems_are_said_plainly(github, tmp_path, code, says):
    github["code"] = code
    u = updater(tmp_path)
    assert not u.check(KEY) and says in u.text and u.found is None


def test_offline_and_nothing_released(github, tmp_path, monkeypatch):
    u = updater(tmp_path)
    github["releases"] = []
    assert u.check(KEY) and u.text == "Up to date."
    monkeypatch.setenv("AUTO_MIX_UPDATE_URL", "http://127.0.0.1:9/")
    assert not u.check(KEY) and "internet" in u.text


@pytest.mark.parametrize("digest", ["", "sha256:" + "0" * 64])
def test_a_wrong_file_is_never_run(github, tmp_path, digest):
    ran = []
    github["digest"] = digest
    u = updater(tmp_path, hook=lambda p: ran.append(p) or True)
    u.set_key(KEY)
    u.install()
    wait(lambda: u.state == "idle")
    assert "damaged" in u.text and not ran


def test_not_while_anything_is_running(github, tmp_path):
    ran, answers = [], ["", "The soundcheck is running."]
    u = updater(tmp_path, blocked=lambda: answers.pop(0), hook=lambda p: ran.append(p) or True)
    u.set_key(KEY)
    u.install()
    wait(lambda: u.state == "idle")
    assert "soundcheck" in u.text and not ran


def test_saying_no_to_windows_leaves_it_running(github, tmp_path):
    u = updater(tmp_path, hook=lambda p: False)
    u.set_key(KEY)
    u.install()
    wait(lambda: u.state == "idle")
    assert "nothing was changed" in u.text


def test_run_installer(tmp_path, monkeypatch):
    real, seen, code = update.subprocess.Popen, [], "raise SystemExit(1)"
    monkeypatch.setattr(update.subprocess, "Popen", lambda argv: seen.append(argv) or real([sys.executable, "-c", code]))

    def run(**k):
        return update.run_installer(tmp_path / "s.exe", hold=lambda: None, **k)

    assert run(started=lambda: False) is False and "/UPDATE=1" in seen[0]
    code = "import time; time.sleep(5)"
    assert run(started=lambda: True) is True
    assert run(wait_s=0.1, started=lambda: False) is False


def test_blocked_with_control_on_and_from_the_screen(app, url, github):  # noqa: F811
    ran = []
    app.updater.hook = lambda p: ran.append(p) or True
    code, d = post(url, "update_key", {"key": KEY})
    assert code == 200 and d["update"]["found"] == "9.0.0" and KEY not in json.dumps(d)
    app.control = True
    assert "Control is on" in post(url, "update")[1]["update"]["text"] and not ran
    app.control = False
    post(url, "update")
    wait(lambda: ran)
    assert all(KEY not in t for _, t in app.events)
