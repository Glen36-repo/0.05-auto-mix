"""UCNET, the StudioLive Series III network protocol: packets in and out. No sockets here.

Not documented by PreSonus. Worked out from featherbear/presonus-studiolive-api and jskeet's DigiMixer (both open
source) and confirmed on the band's 24R; see docs/DESK.md.
"""

from __future__ import annotations

import json
import struct
import zlib
from dataclasses import dataclass, field
from typing import Any

MAGIC = b"UC\x00\x01"
CONTROL_PORT = 53000
DISCOVERY_PORT = 47809
SOURCES = {0: "line", 1: "return", 2: "fxreturn", 3: "talkback", 4: "aux", 5: "fxbus", 6: "sub", 7: "main"}
_NUM = {0x69: ">b", 0x55: ">B", 0x49: ">h", 0x6C: ">i", 0x4C: ">q", 0x64: ">f", 0x44: ">d"}


class ProtocolError(ValueError):
    pass


def packet(code: bytes, data: bytes = b"") -> bytes:
    return MAGIC + struct.pack("<H", 6 + len(data)) + code + b"\x68\x00\x65\x00" + data


def json_packet(obj: dict[str, Any]) -> bytes:
    body = json.dumps(obj).encode()
    return packet(b"JM", struct.pack("<HH", len(body), 0) + body)


def subscribe(client_id: str) -> bytes:
    # These names are the combination confirmed to get live updates from the 24R.
    return json_packet({
        "id": "Subscribe", "clientName": "UC-Surface", "clientInternalName": "ucremoteapp", "clientType": "StudioLive API",
        "clientDescription": "0.05 AUTO MIX", "clientIdentifier": client_id,
        "clientOptions": "perm users levl redu rtan", "clientEncoding": 23106})


def unsubscribe() -> bytes:
    return json_packet({"id": "Unsubscribe"})


def keep_alive() -> bytes:
    return packet(b"KA")


def want_meters(udp_port: int) -> bytes:
    return packet(b"UM", struct.pack("<H", udp_port))


def set_value(key: str, value: float) -> bytes:
    return packet(b"PV", key.encode() + b"\0\0\0" + struct.pack("<f", value))


class Splitter:
    """Turns a TCP byte stream into (code, data) packets."""

    def __init__(self) -> None:
        self.buf = b""

    def feed(self, data: bytes) -> list[tuple[str, bytes]]:
        self.buf += data
        out = []
        while len(self.buf) >= 6:
            if self.buf[:4] != MAGIC:
                i = self.buf.find(MAGIC, 1)
                self.buf = self.buf[i:] if i > 0 else self.buf[-3:]
                if i <= 0:
                    break
                continue
            n = struct.unpack_from("<H", self.buf, 4)[0]
            if len(self.buf) < 6 + n:
                break
            out.append((self.buf[6:8].decode("latin1"), self.buf[12:6 + n]))
            self.buf = self.buf[6 + n:]
        return out


def ubjson(b: bytes) -> Any:
    """Decode the desk's state (Universal Binary JSON)."""
    i = 0

    def num() -> Any:
        nonlocal i
        fmt = _NUM.get(b[i])
        if fmt is None:
            raise ProtocolError(f"unknown type {b[i]:#x} at {i}")
        i += 1
        v = struct.unpack_from(fmt, b, i)[0]
        i += struct.calcsize(fmt)
        return v

    def text() -> str:
        nonlocal i
        n = num()
        s = b[i:i + n].decode("utf8", "replace")
        i += n
        return s

    def value() -> Any:
        nonlocal i
        t = b[i]
        if t == 0x7B:  # {
            i += 1
            obj = {}
            while b[i] != 0x7D:
                k = text()
                obj[k] = value()
            i += 1
            return obj
        if t == 0x5B:  # [
            i += 1
            arr = []
            while b[i] != 0x5D:
                arr.append(value())
            i += 1
            return arr
        if t == 0x53:  # S
            i += 1
            return text()
        if t in b"TFZ":
            i += 1
            return {0x54: True, 0x46: False, 0x5A: None}[t]
        return num()

    try:
        return value()
    except (IndexError, struct.error) as e:
        raise ProtocolError(f"state cut short at {i}") from e


def flatten(node: dict[str, Any], prefix: str = "") -> dict[str, Any]:
    """The state tree as {"line/ch1/volume": 0.67, ...}. Access codes and the device list are dropped here."""
    out: dict[str, Any] = {}
    if prefix.startswith("permissions/"):
        return out
    for k, v in (node.get("values") or {}).items():
        out[f"{prefix}{k}"] = v
    for k, child in (node.get("children") or {}).items():
        out.update(flatten(child, f"{prefix}{k}/"))
    return out


def state(compressed: bytes) -> dict[str, Any]:
    try:
        tree = ubjson(zlib.decompress(compressed))
    except zlib.error as e:
        raise ProtocolError("state did not unpack") from e
    if not isinstance(tree, dict) or tree.get("id") != "Synchronize":
        raise ProtocolError("not a full state")
    return flatten(tree)


@dataclass
class Chunks:
    """The state arrives in one ZB packet or several CK packets."""

    parts: list[bytes] = field(default_factory=list)

    def feed(self, data: bytes) -> bytes | None:
        offset, total, size = struct.unpack_from("<III", data, 4)
        if offset == 0:
            self.parts = []
        self.parts.append(data[16:])
        if offset + size < total:
            return None
        whole, self.parts = b"".join(self.parts), []
        return whole


def meters(data: bytes) -> tuple[str, dict[tuple[int, int], tuple[int, ...]]]:
    """An MS packet: ("levl" | "fdrs" | "redu", {(source, stage): values from channel 1})."""
    try:
        kind = data[:4].decode("latin1")
        n = struct.unpack_from("<H", data, 6)[0]
        vals = struct.unpack_from(f"<{n}H", data, 8)
        o = 8 + 2 * n
        rows = {}
        for r in range(data[o]):
            src, stage, off, count = struct.unpack_from("<BBHH", data, o + 1 + 6 * r)
            rows[(src, stage)] = vals[off:off + count]
        return kind, rows
    except (struct.error, IndexError) as e:
        raise ProtocolError("bad meter packet") from e


def value_change(data: bytes) -> tuple[str, float] | None:
    """A PV packet: (key, value), or None if it doesn't carry a number."""
    z = data.find(b"\0")
    if z < 0 or len(data) != z + 7:
        return None
    return data[:z].decode("utf8", "replace"), struct.unpack_from("<f", data, z + 3)[0]


def discovery(pkt: bytes) -> tuple[str, str] | None:
    """A desk's broadcast: (model, serial)."""
    if pkt[:4] != MAGIC or len(pkt) < 33:
        return None
    fields = [f.decode("utf8", "replace") for f in pkt[32:].split(b"\0")]
    if len(fields) < 3 or not fields[2]:
        return None
    return fields[0], fields[2]
