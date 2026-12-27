"""An older published version updates itself to the newest one through the real GitHub. For GitHub's Windows machine only:
`python tools/try_real_update.py <studio | auto-mix | dmx> <old version>`.
"""
import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request
import winreg
from pathlib import Path

PF, LOCAL = Path(os.environ["ProgramFiles"]), Path(os.environ["LOCALAPPDATA"])
APPS = {  # repo, setup, program, port, uninstall id, header, Claude's copies
    "studio": ("0.05-Studio", "0.05-Studio-Mix-Live", PF / "0.05 Studio Mix Live/0.05 Studio Mix Live.exe", 8775,
               "6E0B5C14-92D7-4B0E-A8A3-005A192C0505", "X-Studio", ("0.05 Studio Mix Live.exe", "--mcp")),
    "auto-mix": ("0.05-auto-mix", "0.05-AUTO-MIX", PF / "0.05 AUTO MIX/0.05 AUTO MIX.exe", 8765,
                 "B7A5D0C2-3F4E-4C1B-8E57-005A0D31C505", "X-Auto-Mix", ("auto-mix.exe", "mcp")),
    "dmx": ("0.05-dmx-suite", "0.05-DMX-Suite", PF / "0.05 DMX Suite/0.05 DMX Suite.exe", 8505,
            "6E3C1B52-0D5A-4F7B-9C61-005D4A1E0505", "", ("dmx-suite.exe", "mcp")),
}
kind, old = sys.argv[1:3]
repo, setup, app, port, uid, header, claude = APPS[kind]
token = ""


def call(path, body=None):
    h = {"Content-Type": "application/json", "X-DMX-Token": token} | ({header: "1"} if header else {})
    req = urllib.request.Request(f"http://127.0.0.1:{port}{path}", None if body is None else json.dumps(body).encode(), h)
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.load(r)


def installed():
    key = rf"Software\Microsoft\Windows\CurrentVersion\Uninstall\{{{uid}}}_is1"
    with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, key, 0, winreg.KEY_READ | winreg.KEY_WOW64_64KEY) as k:
        return winreg.QueryValueEx(k, "DisplayVersion")[0]


def wait(what, ok, seconds=180):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        try:
            if got := ok():
                return got
        except (OSError, ValueError):
            pass
        time.sleep(1)
    raise SystemExit(f"waited {seconds} s for: {what}")


def state():
    return call("/api/update") if kind == "dmx" else call("/api/state")["update"]


def look():
    if kind == "studio":
        answer = call("/api/do", {"do": "updateCheck"})
    elif kind == "auto-mix":
        answer = call("/api/do/update_check", {})["update"]
    else:
        answer = state()
    print("looked:", answer, "->", state(), flush=True)
    return state().get("latest") if kind == "dmx" and state().get("newer") else state().get("found")


exe = f"{setup}-Setup-{old}.exe"
urllib.request.urlretrieve(f"https://github.com/Glen36-repo/{repo}/releases/download/v{old}/{exe}", exe)
subprocess.run([str(Path(exe).resolve()), "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART"], check=True)
print("installed", installed(), flush=True)
subprocess.Popen([str(app)])
wait("the app to open", state)
copies = [subprocess.Popen([str(app.with_name(claude[0])), claude[1]], stdin=subprocess.PIPE, stdout=subprocess.DEVNULL)]
time.sleep(20)
print("Claude's copy is", "running" if copies[0].poll() is None else "not running", flush=True)
print("by itself after opening:", state(), flush=True)
for _ in range(12):  # the machine's address is shared, so GitHub may say it's been asked too often
    if look():
        break
    time.sleep(60)
else:
    raise SystemExit("never offered")
if kind == "studio":
    print(call("/api/do", {"do": "updateNow"}))
elif kind == "auto-mix":
    print(call("/api/do/update", {})["update"])
else:
    token = (LOCAL / "0.05 DMX Suite/run/app_token").read_text("utf8").split()[1]
    try:
        print(call("/api/update/install", {"save": True}))
    except urllib.error.HTTPError as e:
        raise SystemExit(e.read().decode()) from e
seen = []


def done():
    if installed() != old:
        return True
    u = state() if kind != "dmx" else call("/api/state")["update"]
    if u not in seen:
        seen.append(u)
        print(u, flush=True)
    if "Not updated" in str(u):
        raise SystemExit("failed")
    return False


wait("the new version to be installed", done)
wait("the app to open again", state)
print("updated itself from", old, "to", installed(), "through the real GitHub")
