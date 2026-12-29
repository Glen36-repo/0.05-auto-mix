# 0.05 AUTO MIX: notes for Claude

Owner: Glen (bass, sound, lights). Plain, short Australian English on screen. Scope: `docs/SCOPE.md`. Desk facts: `docs/DESK.md`.

## Rules that must not be loosened
- Never write preamp gain, 48V, a monitor's (every aux except 11 and 12) level, mute, pan or on / off switches, channel or Main EQ, compression, a pan in any mix or any mute on Main. The GEQs on our own speakers are the one exception (Glen, 23/12/2026): bands and on / off only, only from Tune PA. What it suggests is 6 dB down and 3 dB up at most. `FORBIDDEN` in `desk/link.py` is the backstop; `AutoMix.allowed` is the short list. A part's pan in Main (`line/chN/pan`) is allowed since 24/12/2026 (Glen), only when a preset goes on the desk or is undone, never in a soundcheck, and never for a linked pair. Monitor sends (`line/chN/auxM`) are allowed since 27/12/2026 (Glen: "i want it to be able to do the monitor mixes too"), only in a soundcheck or its undo, only ones that are already up, never from a preset. From the tablet (Glen, 28/12/2026: "All of those plus EQ and compression"), a finger may also move monitor levels and mutes, effects levels and sends, pan, a channel's EQ and compression, and mute MAIN: only through `hands.py`, only kinds `ask_try` has passed on the real desk, and `NEVER_BY_HAND` is its backstop. For the Plugin Host's racks (Glen, 28/12/2026, `plugs.py`): `lr` on a rack's channel and its return, and the return's fader, mute and pan, which only ever copy the channel's. For a master rack (Glen, 29/12/2026: a rack fed from a mix that's a Subgroup): that mix's `lr_assign` and its return's `lr`, nothing else on either. A new kind of write needs Glen's OK, a pretend-desk test, then a test on the real desk with amps off.
- Starts View only. PA, preset, soundcheck, speaker check and Tune PA are shown and confirmed first. STOP always works.
- Faders and monitor sends move by themselves only while a soundcheck runs: 6 dB either way at most, a singer in a monitor 3 dB up at most. After it locks, nothing does. No live vocal riding. The one other thing that moves by itself is the plugins' safety net (Glen, 28/12/2026): with Control on, a rack whose Plugin Host has stopped goes back to dry, and stays there until someone presses Plugins. It never goes onto plugins by itself.
- Quieter things first, faders next, louder things last.
- Never store or log the desk's access code (`permissions/`).
- Updates only when Glen presses Update, never with Control on or anything running.
- MCP is read-only until Glen says otherwise.
- The tablet's way in (`web/tablet.py`) is off until Glen turns it on: home network only, a PIN that works once, keys kept as hashes. It never gets updates, noise, the FOH mic or its own switch.
- This repo is public (Glen, 27/12/2026): no keys, serial numbers, addresses or personal details in code, docs, tests or commit messages.

## Layout
`desk/protocol.py` packets, `desk/link.py` live connection, `desk/scale.py` measured fader scale, `desk/sim.py` pretend 24R, `levels.py` loudness average, `settings.py` band and presets, `soundcheck.py` the automatic soundcheck (no network, no clock: test it with made-up bands), `analyse.py`, `speakers.py`, `tune.py` GEQ sums only, `tuner.py` measures and sets them, `match.py` left / right, sub, cab and crossover sums, `core.py` joins it all to the desk, `update.py` updates from GitHub releases (a new `__version__` on main makes one, once the build passes), `hands.py` what a finger on the tablet may move, `plugs.py` the Plugin Host's racks and the way back to dry, `desk/strip.py` EQ and compressor scales, `web/tablet.py` the tablet's way in, `tablet/` the Android app itself (its own README), `web/` screen, `mcp_server.py` Claude, `installer/` Windows setup file (`try.ps1` installs and uses it on GitHub's Windows machine).

## Checks
`ruff check auto_mix tests && mypy auto_mix && python -m pytest -q`. The app needs only the standard library; keep it that way. No build step for the screen.

## Traps
- On the fly, `_follow` works everything out again twice a second. The 0 line comes from where the faders started, or they'd chase their own moves.
- Monitors are Pre1, so they hear the preamp, not the processing: monitor sums use raw levels (`Levels.preamp`), FOH sums don't. A mix that isn't Pre1 is left alone.
- Learn keeps a pair for each monitor send: the send, and how loud the part was. `was` beside a number is what was learned before it was touched up.
- A desk mute in Main doesn't mute the sub or bass cab, so a mute also writes `assign_aux11/12` (1 = on, 0 = muted, opposite way round to `mute`).
- Sub and bass cab are Pre1 for now: the channel fader does nothing in them. `_level_key` handles both.
- The 0 line is the band's loudness divided by the same parts' targets, so it's right whoever has been heard. Don't use a plain sum: faders would chase it.
- Part levels are measured before the fader, so moving a fader never changes the measurement.
- BASS on our PA is set by its sends to 11 and 12 while those are Pre1, by its channel fader once they are Post.
- Tune PA's noise is played by the open window, not the app: `noise.js` says `noise_playing` once a band is sounding, and `tuner.py` waits for it.
- Tune PA's levels have every fader on the noise's way taken off (`_base`), so PC music's level doesn't matter. The drums share tops and sub, the bass shares sub and cab: only those pairs can cancel.
- Nobody knows yet if a pan in Main turns the pans in stereo monitor mixes. `_monitors_followed` reads the desk after each pan change and puts ours back if so.
- Undo puts settings back too. Anything saved for keeps (venue GEQs, mic, usual levels) has to be left out of that, in `AutoMix.undo`.
- The desk's address changes. Find it by broadcast.
- The desk repeats our own fader moves back, exactly and in order, but sometimes seconds late. `Echoes` in `soundcheck.py` tells those from a hand on the fader. The pretend desk does the same (`lag`, `stall`).
- `plugs.py` watches the Plugin Host on this PC only (its screen's ports, 8805 on). On another PC it would need a way in of its own. Its racks are kept in `plugins.json`, so a rack can go back to dry after the Plugin Host and this app have both been closed.
- A rack's return follows its channel ten times a second from what the desk last said, not from what we sent, so a late echo can move it back for a moment. Everything else must keep writing the channel's own keys, never the return's.
