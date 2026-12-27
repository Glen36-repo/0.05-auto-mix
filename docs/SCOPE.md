# Scope (agreed with Glen, 22/12/2026)

An app for the gig PC that sets the FOH mix on the StudioLive 24R at soundcheck, to targets saved from a mix Glen likes, then locks. No riding of vocals during songs.

1. Own app, own MCP server. Dark mixer look, DMX Suite colours.
2. Toggle at the top: 0.05 FOH / House FOH. No automatic detection.
3. No bass in Main on our own PA. Sub (FOH left) and bass cab (FOH right) are both FOH. A house PA takes Main left / right only, so neither is used there.
4. Target faders: dB against the whole band without vocals = 0. Average loudness, not peaks. Drums aren't the reference.
5. Presets hold targets, mutes, FOH level and ceiling. Any preset works on either PA.
6. Learn (save this mix, monitors included, shown on the Learned screen and touched up there) and Analyse (vocal level differences, left / right guitars; Fix or Keep each).
7. Soundcheck both ways: on the fly (about 5 minutes of mucking around) and step by step.
8. Instruments are a list in the settings file, so keys can be added without code.
9. The soundcheck sets the monitor mixes too, back to how they were learned (Glen, 27/12/2026).

| | 0.05 FOH | House FOH |
|---|---|---|
| BASS to Main | Off | On |
| Sub (mix 11), Bass Cab (mix 12) | On | Muted |
| Overall level moves | Main, sub and cab together | Main only |

## Stages
1. **Built:** link, Mix screen, PA toggle, presets with mutes, Learn, Undo, STOP, read-only MCP.
2. **Built:** automatic soundcheck (both ways), tonight's mix, Analyse from the desk meters.
3. **Built:** FOH level with the measuring mic and a ceiling, speaker check.
4. **Built, not tried on the desk yet:** Tune PA, which measures each speaker with noise and sets its GEQ (Glen, 23/12/2026).
5. USB audio: true loudness, tone, clarity, EQ and compression suggestions. Adding instruments from the screen.

Every kind of write but GEQs, pans and monitor sends has been tried on the real desk. What is left to test is at the end of DESK.md.

## Choices made while building the monitors, 0.7.0 (Glen can change any of them)
- A monitor that hasn't been learned is left alone. There's no recipe like Studio Mix Live's: on this desk people's in-ears are already set up.
- Monitors are saved per preset, the same for both PAs. Picking a preset doesn't move them, only a soundcheck does.
- A send that's off stays off, and one that was off when learned isn't turned on.

## Choices made while building stages 2 and 3 (Glen can change any of them)
- The measuring mic goes into a spare desk channel, not a USB interface. Its level is as good as the calibration: no A-weighting.
- While the sub and cab are Pre1, BASS is set by its sends to them. Drums in the sub don't follow the DRUMS fader until they are Post.
- FOH levels are starting numbers: Full band 96 / 100, Acoustic wedding 82 / 90, Outside 99 / 102 dB.
- A mix learned at another venue doesn't bring its Main level back. Only tonight's does.
- The speaker check reports. It doesn't trim speakers.
- Matching the sub and cab only works to a level Glen has saved. A textbook number told him to turn the cab's amp up 12 dB, so there isn't one.
- Tune PA aims for a usual live curve, warm at the bottom and gently falling at the top, not flat.
