"""The band, the presets and what was learned: one JSON file the user can also edit by hand.

Who is in the band is a list here, not code. Adding keys is adding a part.
"""

from __future__ import annotations

import copy
import json
import os
import re
import time
from pathlib import Path
from typing import Any

PAS = {"own": "0.05 FOH", "house": "House FOH"}
KINDS = ("vox", "gtr", "bass", "keys", "drums", "pad", "other")
TARGET_MIN, TARGET_MAX = -20.0, 5.0
START_TARGET = {"vox": -1.5, "gtr": -7.5, "bass": -5.5, "keys": -8.5, "drums": -4.5, "pad": -8.5, "other": -8.5}
BACKUPS = 10


class SettingsError(ValueError):
    pass


def _preset(name: str, targets: dict[str, float], mutes: list[str], level: float, ceiling: float) -> dict[str, Any]:
    # learned: per PA, the desk as it was when Learn was pressed. tonight: the same, from the last soundcheck.
    # monitors: by desk mix, each part's send in dB and how loud its preamp was with it. The same on both PAs.
    # level and ceiling: dB at the FOH mic. Starting values only, change them on the Mix screen.
    return {"name": name, "targets": {"own": dict(targets), "house": dict(targets)}, "mutes": mutes, "learned": {}, "tonight": {},
            "level": {"own": level, "house": level}, "ceiling": ceiling, "kept": {}, "monitors": {}}


def defaults() -> dict[str, Any]:
    parts: list[dict[str, Any]] = [
        {"id": "stew", "name": "STEW", "kind": "vox", "channels": [1]},
        {"id": "chris", "name": "CHRIS", "kind": "vox", "channels": [2]},
        {"id": "jamie", "name": "JAMIE", "kind": "vox", "channels": [3]},
        {"id": "jamie_gtr", "name": "JAMIE GTR", "kind": "gtr", "channels": [7]},
        {"id": "chris_gtr", "name": "CHRIS GTR", "kind": "gtr", "channels": [8]},
        # sub_only: on our own PA this part stays out of Main and comes from the sub and bass cab
        {"id": "bass", "name": "BASS", "kind": "bass", "channels": [6], "sub_only": True},
        {"id": "drums", "name": "DRUMS", "kind": "drums", "channels": [9, 10]},
        {"id": "acoustic", "name": "ACOUSTIC", "kind": "gtr", "channels": [11]},
        {"id": "pad", "name": "PAD", "kind": "pad", "channels": [13]},
    ]
    full = {p["id"]: START_TARGET[p["kind"]] for p in parts} | {"acoustic": -6.5}
    acoustic = full | {"stew": 1.0, "chris": 1.0, "jamie": 1.0, "bass": -6.0, "drums": -9.0, "acoustic": -2.0}
    return {
        "version": 2,
        "desk": {"model": "StudioLive 24R", "serial": None, "host": None},
        "parts": parts,
        "extras": [
            {"id": "reverb", "name": "Reverb", "fxreturns": [1, 3]},
            {"id": "delay", "name": "Delay", "fxreturns": [2]},
            {"id": "music", "name": "PC music", "channels": [23, 24]},
        ],
        "low_mixes": [{"id": "sub", "name": "SUB", "mix": 11}, {"id": "cab", "name": "BASS CAB", "mix": 12}],
        "presets": {
            "full": _preset("Full band", full, ["pad"], 96.0, 100.0),
            "acoustic": _preset("Acoustic wedding", acoustic, ["jamie_gtr", "chris_gtr", "pad", "delay"], 82.0, 90.0),
            "outside": _preset("Outside", full | {"bass": -4.5}, ["pad"], 99.0, 102.0),
        },
        "active": "full",
        # the measuring mic goes into a spare desk channel. offset: what turns its meter into dB in the room
        "mic": {"channel": None, "offset": None, "gain": None, "at": None},
        "noise_from": "music",  # which extra the PC's sound comes in on, for the speaker check
        "speakers_usual": None,
        "match_usual": {},  # sub and cab against the tops, dB, on a night that sounded right
        "tunes": {},  # saved GEQ settings, one for each venue
    }


def upgrade(d: dict[str, Any]) -> dict[str, Any]:
    """Fill in what an older settings file didn't have."""
    new = defaults()
    if isinstance(d.get("presets"), dict):
        for p in d["presets"].values():
            for k, v in _preset("", {}, [], 96.0, 100.0).items():
                p.setdefault(k, v)
    return {k: v for k, v in new.items() if k not in ("parts", "extras", "low_mixes", "presets", "active")} | d | {"version": 2}


def check(d: dict[str, Any]) -> None:
    """Refuse a settings file that could make the app touch the wrong thing."""
    try:
        ids = [x["id"] for x in d["parts"] + d["extras"]]
        chans = [c for x in d["parts"] + d["extras"] for c in x.get("channels", [])]
        if len(set(ids)) != len(ids):
            raise SettingsError("two parts share an id")
        if len(set(chans)) != len(chans):
            raise SettingsError("two parts share a desk channel")
        if any(not isinstance(c, int) or not 1 <= c <= 24 for c in chans):
            raise SettingsError("desk channels are 1 to 24, the ones the 24R sends meters for")
        if any(p["kind"] not in KINDS or not p["channels"] for p in d["parts"]):
            raise SettingsError("every part needs a known kind and at least one channel")
        if any(m["mix"] not in (11, 12) for m in d["low_mixes"]):
            raise SettingsError("only mixes 11 (sub) and 12 (Bass Cab) can be used, the others are monitors")
        if d["active"] not in d["presets"]:
            raise SettingsError("the active preset doesn't exist")
        ch = d["mic"]["channel"]
        if ch is not None and (not isinstance(ch, int) or not 1 <= ch <= 24 or ch in chans):
            raise SettingsError("the FOH mic needs a desk channel of its own")
        for pr in d["presets"].values():
            if not 50 <= pr["ceiling"] <= 115 or any(not 50 <= v <= pr["ceiling"] for v in pr["level"].values()):
                raise SettingsError(f"preset {pr.get('name')}: the FOH level has to be under its ceiling")
            if set(pr["targets"]) != set(PAS) or not isinstance(pr["mutes"], list) or not isinstance(pr["learned"], dict):
                raise SettingsError(f"preset {pr.get('name')} is incomplete")
            for m in pr["monitors"].values():
                for v in m["sends"].values():
                    if any(x is not None and not isinstance(x, int | float) for x in (v["send"], v["level"], v["was"])):
                        raise SettingsError(f"preset {pr.get('name')}: a monitor level isn't a number")
    except (KeyError, TypeError, AttributeError) as e:
        raise SettingsError(f"settings file is incomplete: {e}") from e


def data_dir() -> Path:
    base = os.environ.get("LOCALAPPDATA")
    return (Path(base) if base else Path.home() / ".local/share") / "0.05 AUTO MIX"


class Settings:
    def __init__(self, folder: Path) -> None:
        self.folder, self.path = folder, folder / "settings.json"
        self.problem = ""
        self.d = defaults()
        if self.path.exists():
            try:
                loaded = upgrade(json.loads(self.path.read_text("utf8")))
                check(loaded)
                self.d = loaded
            except (OSError, ValueError, AttributeError) as e:  # includes SettingsError and bad JSON
                kept = self.path.with_name(f"settings.broken-{time.strftime('%Y%m%d-%H%M%S')}.json")
                os.replace(self.path, kept)
                self.problem = f"The settings file couldn't be used ({e}). Kept as {kept.name}; starting from the standard band."

    def save(self) -> None:
        check(self.d)
        self.folder.mkdir(parents=True, exist_ok=True)
        if self.path.exists():
            backups = self.folder / "backups"
            backups.mkdir(exist_ok=True)
            (backups / f"settings-{time.strftime('%Y%m%d-%H%M%S')}.json").write_bytes(self.path.read_bytes())
            for old in sorted(backups.glob("settings-*.json"))[:-BACKUPS]:
                old.unlink()
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.d, indent=2, ensure_ascii=False), "utf8")
        os.replace(tmp, self.path)

    @property
    def parts(self) -> list[dict[str, Any]]:
        return self.d["parts"]

    @property
    def extras(self) -> list[dict[str, Any]]:
        return self.d["extras"]

    @property
    def low_mixes(self) -> list[dict[str, Any]]:
        return self.d["low_mixes"]

    @property
    def active(self) -> str:
        return self.d["active"]

    @property
    def preset(self) -> dict[str, Any]:
        return self.d["presets"][self.active]

    def item(self, item_id: str) -> dict[str, Any]:
        for x in self.parts + self.extras:
            if x["id"] == item_id:
                return x
        raise KeyError(item_id)

    def target(self, part: dict[str, Any], pa: str) -> float:
        return float(self.preset["targets"][pa].get(part["id"], START_TARGET[part["kind"]]))

    def save_as(self, name: str) -> str:
        """Copy the active preset under a new name and make it active. What was learned is copied too."""
        name = " ".join(name.split())[:30]
        if not name:
            raise SettingsError("the preset needs a name")
        if any(p["name"].lower() == name.lower() for p in self.d["presets"].values()):
            raise SettingsError(f"there is already a preset called {name}")
        slug = base = re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_") or "preset"
        n = 2
        while slug in self.d["presets"]:
            slug, n = f"{base}_{n}", n + 1
        self.d["presets"][slug] = copy.deepcopy(self.preset) | {"name": name}
        self.d["active"] = slug
        self.save()
        return slug
