from __future__ import annotations

import hashlib
import json
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from auto_mix import update

from .conftest import wait
from .test_web import post, url  # noqa: F401 - a fixture

SETUP = b"MZ pretend installer" * 1000
NAME = "0.05-AUTO-MIX-Setup-9.0.0.exe"


@pytest.fixture
def github(monkeypatch):
    """A pretend GitHub: sends the download on to another address, as the real one does."""
    g = {"digest": "sha256:" + hashlib.sha256(SETUP).hexdigest(), "code": 200, "releases": None}

    class H(BaseHTTPRequestHandler):
        def do_GET(self):
            here = f"http://127.0.0.1:{srv.server_port}"
            body = SETUP
            if self.path == "/file":
                pass
            elif g["code"] != 200:
                return self.send_error(g["code"])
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
    yield g
    srv.shutdown()


def updater(tmp_path, blocked=lambda: "", hook=lambda p: True):
    u = update.Updater(tmp_path, blocked)
    u.hook = hook
    return u


def test_check_then_update(github, tmp_path):
    got = []
    u = updater(tmp_path, hook=lambda p: got.append((p.name, p.read_bytes())) or True)
    assert u.check() and u.found["version"] == "9.0.0"
    u.install()
    wait(lambda: got)
    assert got == [(NAME, SETUP)]


@pytest.mark.parametrize("code", [403, 404, 500])
def test_github_problems_are_said_plainly(github, tmp_path, code):
    github["code"] = code
    u = updater(tmp_path)
    assert not u.check() and str(code) in u.text and u.found is None


def test_offline_and_nothing_released(github, tmp_path, monkeypatch):
    u = updater(tmp_path)
    github["releases"] = []
    assert u.check() and u.text == "Up to date."
    monkeypatch.setenv("AUTO_MIX_UPDATE_URL", "http://127.0.0.1:9/")
    assert not u.check() and "internet" in u.text


@pytest.mark.parametrize("digest", ["", "sha256:" + "0" * 64])
def test_a_wrong_file_is_never_run(github, tmp_path, digest):
    ran = []
    github["digest"] = digest
    u = updater(tmp_path, hook=lambda p: ran.append(p) or True)
    u.check()
    u.install()
    wait(lambda: u.state == "idle")
    assert "damaged" in u.text and not ran


def test_not_while_anything_is_running(github, tmp_path):
    ran, answers = [], ["", "The soundcheck is running."]
    u = updater(tmp_path, blocked=lambda: answers.pop(0), hook=lambda p: ran.append(p) or True)
    u.check()
    u.install()
    wait(lambda: u.state == "idle")
    assert "soundcheck" in u.text and not ran


def test_saying_no_to_windows_leaves_it_running(github, tmp_path):
    u = updater(tmp_path, hook=lambda p: False)
    u.check()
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
    code, d = post(url, "update_check")
    assert code == 200 and d["update"]["found"] == "9.0.0"
    app.control = True
    assert "Control is on" in post(url, "update")[1]["update"]["text"] and not ran
    app.control = False
    post(url, "update")
    wait(lambda: ran)


def test_it_keeps_looking_while_open_but_not_during_an_update(tmp_path):
    u, seen = updater(tmp_path), []

    def look():
        seen.append(u.state)
        if len(seen) == 3:
            raise SystemExit  # ends the thread
        return {"message": ""}

    u.check = look
    u.state = "downloading"
    u.check_later(0, 0.02)
    time.sleep(0.2)
    assert not seen
    u.state = "idle"
    wait(lambda: len(seen) == 3)
