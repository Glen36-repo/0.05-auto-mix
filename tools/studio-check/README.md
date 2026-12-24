# 0.05 STUDIO 192 CHECK

Can AUTO MIX follow the Studio 192 the way it follows the 24R? PreSonus's own phone and iPad apps control it through a PC running Universal Control, so there should be a way in. This finds it.

- Looks for the Studio 192's broadcast, then for doors PreSonus's own programs have open on this PC. A StudioLive is left alone.
- Reads the settings, then says what changes while Glen moves things by hand: channel fader, a monitor mix, mute, Main, and the meters.
- **It only listens.** There is no code in it that changes a setting. Access codes are dropped, never saved.
- Everything goes in `Studio 192 check <date>.txt` beside the program.

`python try.py` builds it (mingw, zlib) and tries it against AUTO MIX's pretend desk. **Not run on a real Studio 192 yet.**
