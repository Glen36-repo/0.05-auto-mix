"""Build studio-check with mingw and try it against AUTO MIX's pretend desk, on Windows itself or under wine."""

import json
import os
import socket
import subprocess
import sys
import threading
import time
import zlib
from pathlib import Path

HERE = Path(__file__).parent
sys.path.insert(0, str(HERE.parent.parent))
from auto_mix.desk import protocol  # noqa: E402
from auto_mix.desk.sim import FakeDesk, _tree  # noqa: E402


class FakeStudio(FakeDesk):
    """Sends its settings as zipped text (ZM), the way the real Studio 192's service answered on 25/12/2026."""

    broken = False

    def _send_state(self, c: socket.socket) -> None:
        z = zlib.compress(json.dumps(_tree(self.values), indent=1).encode())
        c.sendall(protocol.packet(b"ZM", len(z).to_bytes(4, "little") + (b"\1\2\3" + z[9:] if self.broken else z)))


OUT = Path(os.environ.get("OUT", HERE / "out")).resolve()
OUT.mkdir(exist_ok=True, parents=True)
EXE = OUT / "studio-check.exe"
WIN = sys.platform == "win32"
cxx = os.environ.get("CXX", "x86_64-w64-mingw32-g++")
subprocess.run([cxx, "-O2", "-std=c++17", "-static", "-s", "-Wall", "-Wextra", "-Wno-missing-field-initializers",
                "studio_check.cpp", "-o", str(EXE), "-lz", "-lws2_32", "-liphlpapi"], cwd=HERE, check=True)
env = None if WIN else {"PATH": os.environ["PATH"], "HOME": os.environ["HOME"], "WINEDEBUG": "-all",
                        "WINEPREFIX": os.environ.get("WINEPREFIX", "/tmp/lt-wine")}


def run(*args: str) -> tuple[str, str]:
    for f in OUT.glob("*.txt"):
        f.unlink()
    r = subprocess.run([*([] if WIN else ["wine"]), str(EXE), *args], env=env, capture_output=True, text=True, timeout=120,
                       stdin=subprocess.DEVNULL)
    files = list(OUT.glob("*.txt"))
    return r.stdout, files[0].read_text("latin1") if files else ""


bad = 0


def check(name: str, ok: bool, got: str = "") -> None:
    global bad
    print("ok   " if ok else "FAIL ", name)
    if not ok:
        bad = 1
        print(got[-3000:])


for how in ("in pieces", "in one go", "as zipped text"):
    desk = FakeStudio() if how == "as zipped text" else FakeDesk(chunked=how == "in pieces")
    desk.values["permissions/access_code"] = "SECRET-1234"
    desk.values["line/ch1/username"] = 'STEW "S"'
    desk.start()
    stop = threading.Event()

    def hands(desk=desk, stop=stop) -> None:  # someone moving faders
        while not stop.wait(0.4):
            desk.move("line/ch1/volume", 0.3 + 0.4 * (time.time() % 1))
            desk.move("line/ch1/aux3", 0.2 + 0.4 * (time.time() % 1))

    threading.Thread(target=hands, daemon=True).start()
    out, rep = run("--yes", "--step", "1500", "--host", "127.0.0.1", "--port", str(desk.port))
    stop.set()
    check(f"reads the settings {how}", f"got {len(desk.values) - 1} settings" in out, out)
    check("sees a fader and a monitor send move",
          "line/ch1/aux3" in out and "fader block 0/0 no. 1" in out and "YES." in out, out)
    check("meters", "meters are coming" in out, out)
    check("names in the file, access code not",
          'line/ch1/username = "STEW "S""' in rep and "SECRET" not in rep + out and "permissions" not in rep, rep)
    check("never wrote to it", desk.writes == [], str(desk.writes))
    desk.stop()

# found by its broadcast, beside a 24R that must be left alone
desk = FakeDesk()
desk.start()
stop = threading.Event()


def shout() -> None:
    for_studio, for_24r = (socket.socket(socket.AF_INET, socket.SOCK_DGRAM) for _ in range(2))
    for_studio.bind(("127.0.0.1", desk.port))
    head = b"UC\x00\x01" + b"\0" * 28
    while not stop.wait(0.5):
        for_24r.sendto(head + b"StudioLive 24R\0AUD\0SN2\0", ("127.0.0.1", 47809))
        for_studio.sendto(head + b"Studio 192\0AUD\0SN1\0", ("127.0.0.1", 47809))


threading.Thread(target=shout, daemon=True).start()
out, rep = run("--yes", "--step", "500")
stop.set()
check("finds it by its broadcast", "Trying Studio 192 (broadcast)... got" in out, out)
check("leaves the 24R alone", "Trying StudioLive" not in out and "Heard: StudioLive 24R" in out, out)
desk.stop()
desk = FakeStudio()
desk.broken = True
desk.start()
out, rep = run("--yes", "--step", "500", "--host", "127.0.0.1", "--port", str(desk.port))
check("settings it can't open: says so, and keeps the first bytes",
      "didn't unzip" in out and "starts " in rep and "as PC]" in rep, out + rep)
desk.stop()
out, rep = run("--yes", "--host", "127.0.0.1", "--port", "9")
check("nothing there", "NOT YET" in out, out)
sys.exit(bad)
