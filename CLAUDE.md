# 0.05 AUTO MIX: notes for Claude

Owner: Glen (bass, sound, lights). Plain, short Australian English on screen. Scope: `docs/SCOPE.md`. Desk facts: `docs/DESK.md`.

## Rules that must not be loosened
- Never write preamp gain, 48V, monitor mixes (every aux except 11 and 12) or Main. `FORBIDDEN` in `desk/link.py` is the backstop; `AutoMix.allowed` is the short list. A new kind of write needs Glen's OK, a pretend-desk test, then a test on the real desk with amps off.
- Starts View only. PA and preset changes are shown and confirmed first. STOP always works.
- Quieter things first, faders next, louder things last.
- Never store or log the desk's access code (`permissions/`).
- MCP is read-only until Glen says otherwise.

## Layout
`desk/protocol.py` packets, `desk/link.py` live connection, `desk/scale.py` measured fader scale, `desk/sim.py` pretend 24R, `levels.py` loudness average, `settings.py` band and presets, `core.py` everything the app does, `web/` screen, `mcp_server.py` Claude.

## Checks
`ruff check auto_mix tests && mypy auto_mix && python -m pytest -q`. The app needs only the standard library; keep it that way. No build step for the screen.

## Traps
- A desk mute in Main doesn't mute the sub or bass cab, so a mute also writes `assign_aux11/12` (1 = on, 0 = muted, opposite way round to `mute`).
- Sub and bass cab are Pre1 for now: the channel fader does nothing in them. `_level_key` handles both.
- The desk's address changes. Find it by broadcast.
- The desk repeats our own fader moves back; `_fader_moved` tells those from a hand on the fader.
