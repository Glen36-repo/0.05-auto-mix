"""Claude's way in: read-only for now. Asks the running app, so there is one link to the desk and one set of rules."""

from __future__ import annotations

import json
import urllib.request
from typing import Any

from .cli import DEFAULT_PORT


def _get(path: str, port: int) -> Any:
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}{path}", timeout=5) as r:
            return json.load(r)
    except OSError as e:
        raise RuntimeError("0.05 AUTO MIX isn't running on this PC. Start it first.") from e


def build(port: int = DEFAULT_PORT) -> Any:
    from mcp.server.mcpserver import MCPServer

    mcp = MCPServer("0.05-auto-mix", instructions=(
        "Reads the band's FOH mix from the 0.05 AUTO MIX app. Read-only: nothing here changes the desk or the app. "
        "Levels are dB compared with the whole band without vocals (0). They come from the desk's meters, not from the room."))

    @mcp.tool()
    def get_status() -> dict[str, Any]:
        """Desk link, whether the app may move the desk, which PA the desk is set for, the active preset and the last message."""
        s = _get("/api/state", port)
        return {k: s[k] for k in ("link", "control", "busy", "message", "signal", "pa", "preset", "can_undo", "ask")}

    @mcp.tool()
    def get_mix() -> dict[str, Any]:
        """Every part: target, level now, fader and status. Also effects and PC music mutes, Main, sub and bass cab."""
        s = _get("/api/state", port)
        return {k: s[k] for k in ("pa", "preset", "parts", "extras", "foh", "signal")}

    @mcp.tool()
    def list_presets() -> dict[str, Any]:
        """The presets, and which PAs each has a learned mix for."""
        s = _get("/api/state", port)
        return {"active": s["preset"]["id"], "presets": s["presets"]}

    @mcp.tool()
    def get_learned() -> dict[str, Any]:
        """What Learn saved for the active preset: targets, faders, pans and each monitor's sends. `was` is before touching up."""
        s = _get("/api/state", port)
        return {k: s[k] for k in ("preset", "learned")}

    @mcp.tool()
    def get_soundcheck() -> dict[str, Any]:
        """The soundcheck now or the last one: who is set, what is needed, monitors, FOH level. Also the mic and speaker check."""
        s = _get("/api/state", port)
        return {k: s[k] for k in ("soundcheck", "mic", "speakers")}

    @mcp.tool()
    def get_analysis() -> dict[str, Any]:
        """The last Analyse: vocals and guitars compared, and what it found. Empty until Analyse is pressed in the app."""
        return {"analysis": _get("/api/state", port)["analysis"]}

    @mcp.tool()
    def get_tune() -> dict[str, Any]:
        """Tune PA: each speaker's measured curve, target and GEQ (31 bands, dB), before and after, and the saved venues."""
        return {"tune": _get("/api/state", port)["tune"]}

    @mcp.tool()
    def get_log() -> list[dict[str, Any]]:
        """What the app did since it started, oldest first. `at` is seconds since 1970."""
        return _get("/api/log", port)

    return mcp


def main(port: int = DEFAULT_PORT) -> None:
    build(port).run()
