"""The read-only GitHub key that lets the private apps see their updates, scrambled by Windows for this user alone.

`%LOCALAPPDATA%\\0.05\\github.key` is shared: Studio Mix Live reads the same file, so it's pasted once per PC.
The file is the key as UTF-8 through DPAPI (CryptProtectData, no entropy, no flags). Never log it or show it.
"""

from __future__ import annotations

import ctypes
import os
import sys
from pathlib import Path


def path() -> Path:
    return Path(os.environ.get("LOCALAPPDATA") or Path.home() / ".local/share") / "0.05" / "github.key"


class _Blob(ctypes.Structure):
    _fields_ = [("size", ctypes.c_uint32), ("data", ctypes.c_void_p)]


def _dpapi(name: str, raw: bytes) -> bytes:
    if sys.platform != "win32":
        raise OSError("the key can only be kept on Windows")
    held = ctypes.create_string_buffer(raw, len(raw))
    given, got = _Blob(len(raw), ctypes.addressof(held)), _Blob()
    if not getattr(ctypes.windll.crypt32, name)(ctypes.byref(given), None, None, None, None, 0, ctypes.byref(got)):
        raise OSError("Windows couldn't open the key")
    try:
        return ctypes.string_at(got.data, got.size)
    finally:
        ctypes.windll.kernel32.LocalFree(ctypes.c_void_p(got.data))


def save(key: str) -> None:
    path().parent.mkdir(parents=True, exist_ok=True)
    path().write_bytes(_dpapi("CryptProtectData", key.encode()))


def load() -> str | None:
    """None if there isn't one, or it was made by another Windows user."""
    try:
        return _dpapi("CryptUnprotectData", path().read_bytes()).decode()
    except (OSError, ValueError):
        return None
