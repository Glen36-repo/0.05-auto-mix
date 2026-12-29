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
All written on the real desk, checked with a second connection and put back (22 and 23/12/2026, amps off). 35 of 35 steps passed on 23/12, and none of the 19,777 settings differed afterwards.

| Key | Meaning |
|---|---|
| `line/chN/volume`, `mute`, `lr` | fader, mute, into Main |
| `line/chN/assign_aux11`, `12` | into sub / cab: 1 on, 0 muted |
| `line/ch6/aux11`, `aux12` | BASS into sub / cab |
| `aux/ch11`, `12` `/mute`, `/volume` | sub / cab mute and master |
| `fxreturn/chN/mute` | reverb, delay |
| `main/ch1/volume` | overall level |
| `line/chN/pan` | 0 to 1. JAMIE GTR is 0, CHRIS GTR is 1. **Read only so far: writing it (app 0.5.0) is not tried on the real desk yet** |
| `line/chN/auxM` | how much goes to a monitor. **Read only so far: writing it (app 0.7.0) is not tried on the real desk yet** |
| `aux/chM/auxpremode` | where a mix listens: 0 is Pre1. Read only |

### Gain reduction (not decoded yet)
Comes as `MS` / `redu`, about 20 a second, same layout as `levl`. PreSonus doesn't document it and neither open project decodes it. `/api/reduction` on the running app gives the latest as it came, next to the levels. To find Main's: PC music on, Main compressor on, pull the threshold down in Universal Control and see which value follows its meter.

### Output delay and Main compressor (read from the desk's settings 23/12, never written)
`main/ch1/busdelay`, `aux/ch11/busdelay`, `aux/ch12/busdelay`: all 0. Scale unknown. No output has a polarity key, only channels do. `main/ch1/comp/`: `on` 1, `threshold` 0.695, `ratio` 0, `attack` 1, `release` 1, `makeup` 0.1, and `reduction` 1.0 (perhaps gain reduction, 1 = none). `main/ch1/limit/`: on, threshold 0.595.

### GEQs (read from the desk's settings, not written on the real desk yet)
`geq/chN/gain1` to `gain31` (0.5 = 0 dB, taken to be 15 dB either way), `on`, `source`. By their sources: 1 and 2 are Main left and right, 3 is mix 11 (sub), 4 is mix 12 (cab). 1 and 2 were on, the rest off, all flat. `ston` is 1 on all of them, which may mean they are linked in pairs. Tune PA works out which GEQ is on which speaker, and what is linked, by dipping a band.

## How it behaves (23/12/2026)
- A linked pair moves together, whichever side is written: DRUMS 9+10, PC music 23+24.
- It repeats every change back to everyone, us included, exactly and in order. Usually 40 to 300 ms later. Once, in 80 seconds of moving, nothing came for 2.7 s and then all of it did.
- Faders come back as one block holding every fader, so a block can still show another fader's old position.
- 8 faders at 10 moves a second each, for 4 s at a time: no trouble, no dropped connection.
- **PC asleep = link lost** (23/12, 9:10): the PC went into standby and the desk closed the connection. The app was back 6 s after it woke. The PC was on Wi-Fi all day; use a cable at gigs.
- The app found it by itself and followed it through all of this with no drops.

- Through app 0.2.1 (23/12/2026): PA toggle both ways, Learn, preset glide, Undo, and letting go of STEW when a second connection pulled it down part way. All passed. A finger on a real fader hasn't been seen yet, but the desk can't tell the difference.

## Meters with a real signal (bass, 23/12/2026)
- About 16 to 20 frames a second. Rows hold 30 inputs, but only 1 to 24 make sense: 25 copies another channel and reads full scale.
- BASS played normally: raw average -23.8 dBFS, after processing -23.5, peaks -17.1. Hard hits reach -9.4 raw and the channel's limiter holds them at about -17. One hit fills a single frame, so the meters are fast.
- **STEW's wireless with the mic off: steady hiss**, -11 dBFS raw, -19.8 after processing, moving less than 4 dB in 8 s. Gone when the mic is on. That is as loud as singing, so `hiss()` in `levels.py` looks for it.
- Main's meter row (7, stage 0) is after the Main fader; stages 2 to 5 are before it. Aux rows (4, stages 2 to 5) hold 12 mixes, before their masters. The app takes entry 11 as the sub and 12 as the cab: **not checked with sound yet**.
- Other mics with nobody singing: -64 (Chris), -75 (Jamie).

## The FOH mic
On channel 22, named REF MIC (Glen, 23/12/2026; SPARE was the first idea). 48V on, muted, fader down, gain 0.177. A muted channel still shows the mic on its raw meter: about -64 dBFS in a quiet room. Its send to CAL is up (0.31), and so are its sends to FX A and B (0.41, 0.38).

PC music is on in Glen IEM, C mon, Chris and J Mon, so speaker check noise goes there: in-ears out.

## EQ, compression and effects (28/12/2026)
Read off the desk's settings 22/12, never written: `line/chN/eq/` `eqallon`, `eqbandon1-4`, `eqgain1-4`, `eqfreq1-4`, `eqq1-4`, `eqtype1-4`; `line/chN/comp/` `on`, `threshold`, `ratio`, `attack`, `release`, `gain`. The scales are in `desk/strip.py`. From other people's notes, not looked for on ours: `line/chN/FXA` to `FXH`, how much goes to each effect. The EQ and compressor scales are only right for the desk's standard ones.

## Still to test
- **Plugins and the safety net** (app 0.9.0), amps off. On the desk first: each return channel (26 on) has its input on USB, is out of Main, out of every monitor, and has its effect sends off. Each rack's own channel has Digital Send on Pre.
  1. Open the Plugin Host, sound on. Open this app, Control on, press Plugins. Each rack should show its channel and return.
  2. Press Dry on each, then Plugins on one. On the desk: the channel is out of Main, the return is in, and the return's fader, mute and pan match the channel's.
  3. Move the channel's fader, mute it, pan it. The return should follow each within a moment.
  4. Close the Plugin Host. Within two seconds the channel is back in Main and the return is out, and the app says why.
  5. Open it again, sound on. It should stay dry until Plugins is pressed.
  6. Plugins again, then turn the Plugin Host's sound off. Dry again.
  7. Plugins again, then pull the USB cable from the desk while talking into the mic. Dry again.
  8. Undo after a switch puts it back. With Control off, closing the Plugin Host only shows the red warning.
  9. Does the desk's own meter for a return channel (25 to 32) read anything sensible? On 23/12 it didn't.
- **A plugin on the whole PA** (app 0.9.0, a test), speakers off. The desk can't feed Main's outputs from the PC (read 29/12/2026: no patch for them; PreSonus says USB only comes into input channels). So, on the desk, saved as a scene of its own:
  1. Mixes 13 and 14: linked, FlexMix mode Subgroup, unmuted, fader at 0 dB, talkback out. They go to the PC on USB 53 and 54 by themselves.
  2. Every channel that's in Main, and FX returns A to C: into that subgroup and out of Main. Nothing else changes on them.
  3. Channels 29 and 30: linked, input USB, in no mix and no group (never 13 / 14: that howls), effect sends off, EQ, gate and compressor off, unmuted, fader at 0 dB, out of Main to start with.
  4. In the Plugin Host: a stereo rack from channels 53 + 54, back on 29 + 30.
  5. Here: Control on, Plugins. The rack shows as "Mix 13 + 14 (the whole PA)". Plugins: the subgroup is out of Main and 29 / 30 are in. Dry: the other way round.
  6. Close the Plugin Host: within two seconds the subgroup is back in Main.
  7. To find out: what `busmode` reads for a Subgroup (0.5 is a guess), whether `assign_auxM` is what puts a channel in a subgroup, and whether `lr_assign` on a mix is its Main switch.
  8. Mixes 11 (sub) and 12 (Bass Cab) are fed from the channels, so they miss the plugin and lead the tops by the USB delay (7.0 ms at 128, plus the plugin). `busdelay` on each is there to match them. Not ours to write.
  9. Presets, the speaker check and Tune PA read and write channels' `lr`, and don't know this layout. Don't use them with it yet.
- **The tablet's controls**, amps off: Tablet, "Try them on the desk". It covers monitor sends, levels and mutes, effects, pan, mute on MAIN, EQ and compression, and says what didn't work.
- **Pans** (app 0.5.0): writing `line/chN/pan`, and whether it turns the pans in the stereo monitor mixes (Glen IEM, J Mon). Amps off.
- **Monitor sends** (app 0.7.0), amps off: Learn, pull a few sends down, soundcheck, check they come back, Undo. Is a stereo monitor (Glen IEM, J Mon) one mix or two on the desk, and does `aux/chM/link` say so?
1. Pull the network cable during a soundcheck, plug it back in.
2. 2 hours connected. Many fader writes for 10 minutes.
3. Is a Main / aux master fader's scale the same as a channel's?
4. GEQ writes: the scale, and whether 1 and 2, and 3 and 4, are linked.
5. Gain reduction: which value is Main's compressor, and its scale.

Then with amps on, quietly: calibration, speaker check, Tune PA, matching, a full soundcheck with the band.
