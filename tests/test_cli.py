from __future__ import annotations

import json

import pytest

from auto_mix import claude_setup
from auto_mix.cli import client_id


def test_claude_setup_keeps_everything_else(tmp_path, monkeypatch):
    store = tmp_path / "local/Packages/Claude_abc/LocalCache/Roaming/Claude"
    store.mkdir(parents=True)
    cfg = store / claude_setup.FILE
    cfg.write_text("\ufeff" + json.dumps({"theme": "dark", "mcpServers": {"dmx-suite": {"command": "x"}}}), "utf8")
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "local"))
    monkeypatch.setenv("APPDATA", str(tmp_path / "roaming"))
    assert claude_setup.run() == 0
    d = json.loads(cfg.read_text("utf8"))
    assert d["theme"] == "dark" and set(d["mcpServers"]) == {"dmx-suite", claude_setup.NAME}
    assert cfg.with_name(cfg.name + ".bak").exists()
    assert claude_setup.run(remove=True) == 0
    assert set(json.loads(cfg.read_text("utf8"))["mcpServers"]) == {"dmx-suite"}


def test_claude_setup_leaves_a_broken_file_alone(tmp_path, monkeypatch):
    (tmp_path / "Claude").mkdir()
    cfg = tmp_path / "Claude" / claude_setup.FILE
    cfg.write_text("{oops", "utf8")
    monkeypatch.setenv("APPDATA", str(tmp_path))
    monkeypatch.delenv("LOCALAPPDATA", raising=False)
    assert claude_setup.run() == 1 and cfg.read_text("utf8") == "{oops"


def test_client_id_is_made_once(tmp_path):
    assert client_id(tmp_path / "a") == client_id(tmp_path / "a") != client_id(tmp_path / "b")


@pytest.mark.parametrize("old", [1])
def test_settings_from_version_1_still_load(tmp_path, old):
    from auto_mix.settings import Settings, defaults

    d = defaults() | {"version": old}
    for k in ("mic", "noise_from", "speakers_usual"):
        del d[k]
    for p in d["presets"].values():
        for k in ("tonight", "level", "ceiling", "kept"):
            del p[k]
    d["presets"]["full"]["targets"]["own"]["stew"] = 3.0
    (tmp_path / "settings.json").write_text(json.dumps(d), "utf8")
    s = Settings(tmp_path)
    assert not s.problem and s.preset["targets"]["own"]["stew"] == 3.0 and s.preset["ceiling"] == 100.0
