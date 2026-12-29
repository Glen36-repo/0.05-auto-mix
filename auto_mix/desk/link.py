"""The live link to the desk: find it, follow it, and (only for allowed settings) change it.

One background thread owns the sockets. `state` always holds the desk's current values; meters come about 20 times a
second. If the desk goes quiet or changes address, the link says so and finds it again by its broadcast.
"""

from __future__ import annotations

import logging
import re
import select
import socket
import threading
import time
from collections.abc import Callable, Collection
from typing import Any

from . import protocol as p
from .scale import meter_db

log = logging.getLogger(__name__)

CONNECT_S = 5.0
STATE_S = 10.0
NOT_IT_S = 30.0  # an announcement that led nowhere isn't followed again for this long
QUIET_S = 3.0  # no meters for this long, after they had been coming: the link is gone
# Never written, whatever the allowed list says.
# Mixes 11 (sub) and 12 (Bass Cab) are the band's own speakers. The others are monitors: there it may only change how much of
# a channel goes in (line/chN/auxM), and the app's list only has that while a soundcheck sets them or it's undone. Never a
# monitor's own level, mute, pan or a send's switch. On Main, only the fader.
# The only pan it may write is a channel's own in Main (line/chN/pan), never one in a mix.
FORBIDDEN = re.compile(r"preampgain|digitalgain|10db_boost|48v|phantom|^(?!line/).*/aux\d+$|assign_aux(?!1[12]$)\d+$"
                       r"|^aux/ch(?!1[12]/(?:mute|volume)$|\d+/lr_assign$)|^(?!line/ch\d+/pan$).*pan$|/eq/|/comp/|/gate/|^geq/ch\d+/(?!gain\d+$|on$)|permissions|presets|global/|main/(?!ch1/volume$)")
# The same for what someone moved with a finger on the tablet (hands.py, Glen 28/12/2026): there also a monitor's level and mute,
# MAIN's mute, and a channel's EQ and compression.
NEVER_BY_HAND = re.compile(
    r"preampgain|digitalgain|10db_boost|48v|phantom|^(?!line/).*/aux\d+$|assign_aux(?!1[12]$)\d+$|^aux/(?!ch\d+/(?:mute|volume)$)"
    r"|^(?!line/ch\d+/pan$).*pan$|^(?!line/).*/(?:eq|comp)/|/eq/eqtype|/gate/|^geq/|permissions|presets|global/"
    r"|main/(?!ch1/(?:volume|mute)$)")

SEND_OR_FADER = re.compile(r"/(volume|aux\d+)$")


class WriteRefused(PermissionError):
    pass


def discover(timeout: float, model: str = "StudioLive 24R", serial: str | None = None,
             port: int = p.DISCOVERY_PORT, skip: Collection[tuple[str, int]] = ()) -> tuple[str, int, str] | None:
    """Wait for the desk's broadcast. (address, port, serial) or None. `skip`: ones that turned out not to be the desk."""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as u:
        u.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            u.bind(("", port))
        except OSError as e:
            log.warning("can't listen for the desk: %s", e)
            time.sleep(min(timeout, 1.0))
            return None
        end = time.monotonic() + timeout
        while (left := end - time.monotonic()) > 0:
            u.settimeout(left)
            try:
                data, (host, from_port) = u.recvfrom(4096)
            except OSError:
                return None
            found = p.discovery(data)
            if found and found[0] == model and (serial is None or found[1] == serial) and (host, from_port) not in skip:
                return host, from_port, found[1]
    return None


class DeskLink:
    def __init__(self, client_id: str, *, host: str | None = None, port: int = p.CONTROL_PORT, model: str = "StudioLive 24R",
                 serial: str | None = None, allowed: Callable[[str], bool] = lambda key: False,
                 by_hand: Callable[[str], bool] = lambda key: False,
                 on_levels: Callable[[float, dict[int, float], dict[int, float]], None] | None = None,
                 on_fader: Callable[[str, float], None] | None = None) -> None:
        self.client_id, self.fixed_host, self.fixed_port = client_id, host, port
        self.model, self.serial, self.allowed, self.by_hand = model, serial, allowed, by_hand
        self.on_levels, self.on_fader = on_levels, on_fader
        self.status = "looking"  # looking | connecting | live | lost
        self.detail = ""
        self.address: tuple[str, int] | None = None
        self._not_it: dict[tuple[str, int], float] = {}
        self.state: dict[str, Any] = {}
        self.meters_at = 0.0
        self.meter_level: dict[tuple[int, int], tuple[int, ...]] = {}
        self.reduction: dict[tuple[int, int], tuple[int, ...]] = {}
        self.drops = 0
        self._sock: socket.socket | None = None
        self._send_lock = threading.Lock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    # ------------------------------------------------------------------ for the app

    @property
    def live(self) -> bool:
        return self.status == "live"

    def start(self) -> None:
        self._thread = threading.Thread(target=self._run, name="desk-link", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=5)

    def get(self, key: str, default: float = 0.0) -> float:
        v = self.state.get(key, default)
        return float(v) if isinstance(v, int | float) else default

    def write(self, key: str, value: float) -> None:
        """Change one desk setting. Refused unless it's on the app's own short list."""
        never = NEVER_BY_HAND if self.by_hand(key) else FORBIDDEN
        if never.search(key) or not self.allowed(key):
            raise WriteRefused(f"{key} is not something this app may change")
        if not 0.0 <= value <= 1.0:
            raise WriteRefused(f"{key}: {value} is out of range")
        with self._send_lock:
            if not self.live or self._sock is None:
                raise ConnectionError("the desk isn't connected")
            self._sock.sendall(p.set_value(key, value))
        self.state[key] = value

    def fetch_state(self) -> dict[str, Any]:
        """Ask the desk again on a separate connection: what it really holds, not what we think we sent."""
        if not self.address:
            raise ConnectionError("the desk isn't connected")
        with socket.create_connection(self.address, CONNECT_S) as s:
            s.settimeout(0.2)
            s.sendall(p.subscribe(self.client_id + "-check"))
            state = self._await_state(s, p.Splitter())[0]
            s.sendall(p.unsubscribe())
            return state

    # ------------------------------------------------------------------ the thread

    def _run(self) -> None:
        while not self._stop.is_set():
            try:
                where = None
                where = self._find()
                if where:
                    self._session(*where)
            except (OSError, p.ProtocolError) as e:
                if not self._stop.is_set():
                    # Universal Control on this PC announces a desk it reaches by USB, on a port that isn't the desk's and
                    # never sends settings (seen 29/12/2026, with the desk's network cable out). Leave that one for a while,
                    # so the desk's own announcement gets its turn.
                    if where and not self.fixed_host and not self.live:
                        self._not_it[where] = time.monotonic() + NOT_IT_S
                    if self.live:
                        self.drops += 1
                    self.status, self.detail = "lost", str(e)
                    log.warning("desk link: %s", e)
                    self._stop.wait(1.0)
        self.status = "lost"

    def _find(self) -> tuple[str, int] | None:
        if self.fixed_host:
            return self.fixed_host, self.fixed_port
        if self.status != "lost":
            self.status = "looking"
        now = time.monotonic()
        self._not_it = {k: t for k, t in self._not_it.items() if t > now}
        found = discover(4.0, self.model, self.serial, skip=self._not_it)
        if not found:
            self._not_it.clear()  # nothing else is announcing: the one that failed may be the desk after all
        return (found[0], found[1]) if found else None

    def _await_state(self, s: socket.socket, split: p.Splitter) -> tuple[dict[str, Any], list[tuple[str, bytes]]]:
        chunks, end = p.Chunks(), time.monotonic() + STATE_S
        while time.monotonic() < end and not self._stop.is_set():
            try:
                data = s.recv(65536)
            except TimeoutError:
                continue
            if not data:
                raise ConnectionError("the desk closed the connection")
            pkts = split.feed(data)
            for n, (code, body) in enumerate(pkts):
                whole = body[4:] if code == "ZB" else chunks.feed(body) if code == "CK" else None
                if whole:
                    return p.state(whole), pkts[n + 1:]
        raise ConnectionError("the desk didn't send its settings")

    def _session(self, host: str, port: int) -> None:
        self.status, self.detail = "connecting" if self.status != "lost" else "lost", f"{host}"
        split = p.Splitter()
        with socket.create_connection((host, port), CONNECT_S) as s, socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as u:
            s.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            s.settimeout(0.2)
            s.sendall(p.subscribe(self.client_id))
            state, rest = self._await_state(s, split)
            s.settimeout(5.0)
            u.bind((s.getsockname()[0], 0))
            u.setblocking(False)
            s.sendall(p.want_meters(u.getsockname()[1]))
            self.state, self.address = state, (host, port)
            self.meters_at = 0.0
            started, alive = time.monotonic(), 0.0
            with self._send_lock:
                self._sock = s
            self.status, self.detail = "live", host
            log.info("desk live at %s, %d settings", host, len(state))
            try:
                for code, body in rest:
                    self._packet(code, body)
                while not self._stop.is_set():
                    now = time.monotonic()
                    if now - alive >= 1.0:
                        alive = now
                        with self._send_lock:
                            s.sendall(p.keep_alive())
                    if self.meters_at and now - self.meters_at > QUIET_S:
                        raise ConnectionError("the desk stopped answering")
                    if not self.meters_at and now - started > 5.0 and not self.detail.startswith("no meters"):
                        self.detail = "no meters: Windows Firewall may be blocking this app"
                    for r in select.select([s, u], [], [], 0.2)[0]:
                        if r is u:
                            self._udp(u)
                            continue
                        data = s.recv(65536)
                        if not data:
                            raise ConnectionError("the desk closed the connection")
                        for code, body in split.feed(data):
                            self._packet(code, body)
                with self._send_lock:
                    s.sendall(p.unsubscribe())
            finally:
                with self._send_lock:
                    self._sock = None

    def _udp(self, u: socket.socket) -> None:
        while True:
            try:
                data = u.recv(65536)
            except (BlockingIOError, ConnectionResetError):
                return
            if data[:4] == p.MAGIC and data[6:8] == b"MS":
                self._packet("MS", data[12:])

    def _packet(self, code: str, body: bytes) -> None:
        try:
            if code == "PV":
                got = p.value_change(body)
                if got and not got[0].startswith("permissions/"):
                    self.state[got[0]] = got[1]
                    if self.on_fader and SEND_OR_FADER.search(got[0]):
                        self.on_fader(*got)
            elif code == "PS":
                z = body.find(b"\0")
                if z > 0 and not body.startswith(b"permissions/"):
                    self.state[body[:z].decode("utf8", "replace")] = body[z + 3:].rstrip(b"\0").decode("utf8", "replace")
            elif code == "MS":
                self._meters(*p.meters(body))
            elif code == "ZB":
                self.state = p.state(body[4:])  # e.g. after a scene recall on the desk
        except p.ProtocolError as e:
            log.debug("skipped a %s packet: %s", code, e)

    def _meters(self, kind: str, rows: dict[tuple[int, int], tuple[int, ...]]) -> None:
        if kind == "fdrs":
            for (src, _), vals in rows.items():
                name = p.SOURCES.get(src)
                for i, v in enumerate(vals if name else ()):
                    key = f"{name}/ch{i + 1}/volume"
                    raw = v / 65535
                    if abs(self.get(key, -1.0) - raw) > 1e-4:
                        self.state[key] = raw
                        if self.on_fader:
                            self.on_fader(key, raw)
        elif kind == "redu":
            self.reduction = rows  # gain reduction. Which row is whose isn't known yet: see docs/DESK.md
        elif kind == "levl":
            self.meters_at = time.monotonic()
            self.meter_level = rows
            # stage 5: after gate, compressor, EQ and limiter, before the fader. Stage 0: the raw input
            before = rows.get((0, 0), ())
            after = rows.get((0, 5))
            if after and self.on_levels:
                self.on_levels(self.meters_at, {i + 1: meter_db(v) for i, v in enumerate(after)},
                               {i + 1: meter_db(v) for i, v in enumerate(before)})
