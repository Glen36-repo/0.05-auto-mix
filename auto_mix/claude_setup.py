"""Add the app's read-only tools to Claude on this PC, or take them out.

Works for the standard Claude app and the Microsoft Store one. Everything else in Claude's settings is kept, and the old
file is saved beside it as .bak.
"""

from __future__ import annotations

import json
import os
import shutil
import sys
from pathlib import Path
from typing import Any

NAME = "0.05-auto-mix"
FILE = "claude_desktop_config.json"


def configs() -> list[Path]:
    found = []
    appdata, local = os.environ.get("APPDATA"), os.environ.get("LOCALAPPDATA")
    standard = Path(appdata) / "Claude" / FILE if appdata else None
    if standard and standard.is_file():
        found.append(standard)
    if local:
        found += sorted(Path(local, "Packages").glob(f"Claude_*/LocalCache/Roaming/Claude/{FILE}"))
    return found or ([standard] if standard and standard.parent.is_dir() else [])


def entry() -> dict[str, Any]:
    if getattr(sys, "frozen", False):
        return {"command": str(Path(sys.executable).with_name("auto-mix.exe")), "args": ["mcp"]}
    return {"command": sys.executable, "args": ["-m", "auto_mix", "mcp"]}


def change(config: Path, new: dict[str, Any] | None) -> bool:
    """Set our entry, or remove it when `new` is None. True if the file changed."""
    text = config.read_text("utf-8-sig").strip() if config.is_file() else ""
    data = json.loads(text) if text else {}
    servers = data.setdefault("mcpServers", {}) if isinstance(data, dict) else None
    if not isinstance(servers, dict):
        raise ValueError("not a Claude settings file")
    if servers.get(NAME) == new:
        return False
    if new is None:
        del servers[NAME]
    else:
        servers[NAME] = new
    if config.is_file():
        shutil.copy2(config, config.with_name(config.name + ".bak"))
    tmp = config.with_name(config.name + ".tmp")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", "utf8")
    os.replace(tmp, config)
    return True


def run(remove: bool = False) -> int:
    found, bad = configs(), 0
    if not found:
        print("Claude isn't installed on this PC.")
    for c in found:
        try:
            changed = change(c, None if remove else entry())
            print(f"{c}: {'changed. Restart Claude.' if changed else 'nothing to change'}")
        except (OSError, ValueError) as e:
            print(f"{c}: left alone ({e})")
            bad = 1
    return bad
