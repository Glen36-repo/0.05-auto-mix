"""Updates: looks for a newer release on GitHub, and installs it when Glen presses Update.

The repo is private, so this needs the key in keystore.py. It looks once, shortly after the app opens; no internet is
not a problem. Nothing is downloaded until Update is pressed, and never while Control is on or something is running.
The installer's SHA-256 has to match the one GitHub gives. The same idea as DMX Suite's `dmx_suite/update.py`.

Hand-over: `run_installer` starts the installer silently with /UPDATE=1. Once Windows has had its Yes, the installer
makes the mutex STARTED (installer/auto-mix.iss). It waits for CLOSING, which this app holds until it's gone, then
installs and opens the app again. If the answer is No, nothing has changed and the app stays open.
"""

from __future__ import annotations

import ctypes
import hashlib
import json
import logging
import os
import re
import subprocess
import threading
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from pathlib import Path
from typing import Any

from . import __version__, keystore

RELEASES = "https://api.github.com/repos/Glen36-repo/0.05-auto-mix/releases?per_page=10"
ASSET = re.compile(r"0\.05-AUTO-MIX-Setup-[\d.]+\.exe")
STARTED, CLOSING = "0.05AutoMixUpdate", "0.05AutoMixClosing"
CHECK_AFTER_S = 15.0

log = logging.getLogger(__name__)


def version(v: str) -> tuple[int, ...]:
    return tuple(int(x) for x in v.removeprefix("v").split("."))


def _get(url: str, key: str, kind: str, timeout: float) -> Any:
    req = urllib.request.Request(url, headers={"Accept": kind, "User-Agent": "0.05-AUTO-MIX"})
    # unredirected: GitHub sends the download on to another server, which must not be given the key
    req.add_unredirected_header("Authorization", f"Bearer {key}")
    return urllib.request.urlopen(req, timeout=timeout)


def latest(key: str) -> dict[str, Any] | None:
    """The newest release with an installer: {version, name, url, digest}. None if nothing is released yet."""
    with _get(os.environ.get("AUTO_MIX_UPDATE_URL") or RELEASES, key, "application/vnd.github+json", 8) as r:
        for rel in json.load(r):
            for a in rel["assets"]:
                if not rel["draft"] and not rel["prerelease"] and ASSET.fullmatch(a["name"]):
                    return {"version": rel["tag_name"].removeprefix("v"), "name": a["name"], "url": a["url"],
                            "digest": a.get("digest") or ""}
    return None


def download(file: dict[str, Any], key: str, folder: Path) -> Path:
    """The installer, in `folder` (emptied first). ValueError if it isn't exactly the file GitHub lists."""
    folder.mkdir(parents=True, exist_ok=True)
    for old in folder.iterdir():
        old.unlink()
    part, got = folder / "download.part", hashlib.sha256()
    with _get(file["url"], key, "application/octet-stream", 30) as r, open(part, "wb") as f:
        while chunk := r.read(1 << 18):
            got.update(chunk)
            f.write(chunk)
    if file["digest"] != f"sha256:{got.hexdigest()}":
        part.unlink()
        raise ValueError("the download was damaged")
    return part.rename(folder / file["name"])


def _started() -> bool:  # Windows only
    k32 = getattr(ctypes, "WinDLL")("kernel32", use_last_error=True)  # noqa: B009
    k32.OpenMutexW.restype = ctypes.c_void_p
    h = k32.OpenMutexW(0x00100000, False, STARTED)
    if h:
        k32.CloseHandle(ctypes.c_void_p(h))
        return True
    return getattr(ctypes, "get_last_error")() != 2  # noqa: B009  anything but "not found": there, but an administrator's


def _hold_closing() -> None:  # Windows only. Never closed: Windows drops it when the app has really gone
    getattr(ctypes, "windll").kernel32.CreateMutexW(None, False, CLOSING)  # noqa: B009


def run_installer(setup: Path, wait_s: float = 150.0, started: Callable[[], bool] = _started,
                  hold: Callable[[], None] = _hold_closing) -> bool:
    """Start the installer and wait for the Yes to Windows. True once it's running: this app has to close now."""
    hold()
    p = subprocess.Popen([str(setup), "/SILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/FORCECLOSEAPPLICATIONS",
                          "/NORESTARTAPPLICATIONS", "/UPDATE=1"])
    end = time.monotonic() + wait_s
    while p.poll() is None:
        if started():
            return True
        if time.monotonic() > end:
            p.kill()
            break
        time.sleep(0.25)
    return False


class Updater:
    def __init__(self, folder: Path, blocked: Callable[[], str]) -> None:
        self.folder, self.blocked = folder / "updates", blocked  # why it can't install now, or ""
        self.hook: Callable[[Path], bool] | None = None  # set by the window: runs the installer, then closes the app
        self.found: dict[str, Any] | None = None
        self.state, self.text = "idle", ""  # idle | downloading | installing
        self.has_key = False
        self._lock = threading.Lock()

    def view(self) -> dict[str, Any]:
        return {"version": __version__, "found": self.found["version"] if self.found else None, "state": self.state,
                "text": self.text, "has_key": self.has_key, "can_install": self.hook is not None}

    def check(self, key: str | None = None) -> bool:
        """Look now. True if GitHub answered."""
        key = key or keystore.load()
        self.has_key = key is not None
        if key is None:
            self.text = "Paste the GitHub key to get updates."
            return False
        try:
            new = latest(key)
            self.found = new if new and version(new["version"]) > version(__version__) else None
        except urllib.error.HTTPError as e:
            self.text = {401: "GitHub doesn't accept the key. It may have run out: make a new one and paste it here.",
                         403: "GitHub said no for now. Try again later.",
                         404: "The key works but can't see Auto Mix. Give it the 0.05-auto-mix repository."}.get(
                             e.code, f"GitHub answered {e.code}. Try again later.")
            return False
        except (OSError, ValueError, KeyError, TypeError):
            self.text = "Couldn't reach GitHub. No internet?"
            return False
        self.text = f"{self.found['version']} is ready." if self.found else "Up to date."
        return True

    def check_later(self, after_s: float = CHECK_AFTER_S) -> None:
        def go() -> None:
            time.sleep(after_s)
            self.check()
            log.info("updates: %s", self.text)

        threading.Thread(target=go, name="update-check", daemon=True).start()

    def set_key(self, key: str) -> None:
        """Keep a pasted key, if GitHub takes it."""
        key = key.strip()
        if not re.fullmatch(r"[A-Za-z0-9_]{20,255}", key):
            self.text = "That doesn't look like a GitHub key. It starts with github_pat_."
        elif self.check(key):
            try:
                keystore.save(key)
            except OSError as e:
                self.has_key, self.text = False, f"The key works but wasn't kept: {e}"
        else:
            self.has_key = keystore.load() is not None

    def install(self) -> None:
        """Download, check and hand over, in the background."""
        found, hook = self.found, self.hook
        if found is None or hook is None:
            raise ValueError("no update to install here")
        with self._lock:
            why = self.blocked()
            if why or self.state != "idle":
                self.text = why or self.text
                return
            self.state, self.text = "downloading", f"Downloading {found['version']}\u2026"

        def go() -> None:
            try:
                setup = download(found, keystore.load() or "", self.folder)
                why = self.blocked()  # a soundcheck may have started meanwhile
                if why:
                    raise ValueError(why)
                self.state, self.text = "installing", "Say Yes to Windows, then the app closes and opens again."
                if not hook(setup):
                    raise ValueError("Windows wasn't given the OK, so nothing was changed")
            except Exception as e:  # whatever went wrong, the app carries on and says so
                log.warning("update failed: %s", e)
                self.state, self.text = "idle", f"Not updated: {e}"

        threading.Thread(target=go, name="update", daemon=True).start()
