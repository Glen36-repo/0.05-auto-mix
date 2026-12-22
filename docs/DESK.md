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
| `main/ch1/volume` | overall level | **Not yet** |
| `aux/ch11/volume`, `aux/ch12/volume` | sub / cab master | **Not yet** |
| `line/ch6/aux11`, `aux12` | BASS into sub / cab | **Not yet** |
| `line/ch23/lr`, `ch24/lr` | PC music into Main, speaker check | **Not yet** |

## Test list for the real desk, amps off, scene saved first
1. Look only: finds the desk, right names, meters move, PA shown correctly.
2. Each "Not yet" row above, one at a time, checked in Universal Control, then undone.
3. Preset glide on real channels. Grab a fader part way.
4. Pull the network cable during a soundcheck, plug it back in.
5. Many fader writes for 10 minutes: does the desk keep the connection?
6. Does the raw input meter (stage 0) of a muted SPARE follow the mic? Are the meters peak or average?
7. `line/chN/pan`: is that the key, and is 0 left?
8. When the app moves a fader, does the desk send back exactly the same value, and how soon? (`HAND_RAW`, `ECHO_S`)
9. Is a Main / aux master fader's scale the same as a channel's?
Then with amps on, quietly: calibration, speaker check, a full soundcheck with the band.
