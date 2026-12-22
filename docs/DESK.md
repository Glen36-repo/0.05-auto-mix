# StudioLive 24R: what we know (tested 22/12/2026, firmware 3.4.0.111374)

UCNET, not documented by PreSonus. TCP 53000 for control, UDP for meters, desk broadcasts on UDP 47809.

- Packet: `UC 00 01`, length (LE 16 bit, 6 + data), 2-letter code, `68 00 65 00`, data. Client sends `JM` Subscribe, then `UM` + UDP port, then `KA` every second.
- State: `CK` pieces or one `ZB`, zlib + UBJSON, 19,777 settings in about 2.4 s. It is the live state on this desk.
- Changes: `PV` key, 3 zero bytes, LE float 0-1. Fader moves come as `MS` / `fdrs`.
- Meters: `levl`, about 20 a second, 16 bit, linear. Stage 0 is the raw input, stage 5 is after gate, comp, EQ and limiter.

## Fader scale, measured against Universal Control
88.03 % = +5.29, 80.31 = +2.25, 74.6 = 0, 73.75 = -0.34, 62.55 = -4.74, 54.83 = -7.78, 47.10 = -11.82, 37.07 = -20.52, 27.03 = -29.23, 14.29 = -40.73.

## Channels
1 Stew, 2 Chris, 3 Jamie, 4 SPARE, 5 SPARE 2, 6 BASS, 7 Jamie gtr, 8 Chris gtr, 9+10 drums, 11 acoustic, 12 stomp, 13 sample pad, 23+24 PC music. Mix 11 sub, mix 12 Bass Cab, all other mixes are monitors. FX returns 1 short plate, 2 delay, 3 long plate.

## Keys used
| Key | Meaning | Written on the real desk? |
|---|---|---|
| `line/chN/volume`, `mute`, `lr` | fader, mute, into Main | Yes, on SPARE |
| `line/chN/assign_aux11`, `12` | into sub / cab: 1 on, 0 muted | **Not yet** |
| `aux/ch11/mute`, `aux/ch12/mute` | sub / cab mute | **Not yet** |
| `fxreturn/chN/mute` | reverb, delay | **Not yet** |

Also not proven: level accuracy with real signal, 2 hours connected, pulling the network cable.
