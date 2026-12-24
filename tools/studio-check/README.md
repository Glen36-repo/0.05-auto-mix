# 0.05 STUDIO 192 CHECK

Can AUTO MIX follow the Studio 192 the way it follows the 24R? PreSonus's own phone and iPad apps control it through a PC running Universal Control, so there should be a way in. This finds it.

- Looks for the Studio 192's broadcast, then for doors PreSonus's own programs have open on this PC. A StudioLive is left alone.
- Reads the settings, then says what changes while Glen moves things by hand: channel fader, a monitor mix, mute, Main, and the meters.
- **It only listens.** There is no code in it that changes a setting. Access codes are dropped, never saved.
- Everything goes in `Studio 192 check <date>.txt` beside the program.

`python try.py` builds it (mingw, zlib) and tries it against AUTO MIX's pretend desk. 

**First run on the real Studio 192 (25/12/2026, v1.0):** PreSonusHardwareAccessService.exe answers on this PC only (127.0.0.1:49668 that day), accepts the sign-in (`SubscriptionReply`) and sends one `ZM` packet. v1.0 couldn't open it. v1.1 reads it as zipped JSON: a guess from the name, neither open-source library knows it. The broadcast came from 192.168.1.26:49667, and that port didn't answer.
