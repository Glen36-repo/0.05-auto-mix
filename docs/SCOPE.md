# Scope (agreed with Glen, 22/12/2026)

An app for the gig PC that sets the FOH mix on the StudioLive 24R at soundcheck, to targets saved from a mix Glen likes, then locks. No riding of vocals during songs.

1. Own app, own MCP server. Dark mixer look, DMX Suite colours.
2. Toggle at the top: 0.05 FOH / House FOH. No automatic detection.
3. No bass in Main on our own PA. Sub (FOH left) and bass cab (FOH right) are both FOH. A house PA takes Main left / right only, so neither is used there.
4. Target faders: dB against the whole band without vocals = 0. Average loudness, not peaks. Drums aren't the reference.
5. Presets hold targets, mutes, FOH level and ceiling. Any preset works on either PA.
6. Learn (save this mix) and Analyse (vocal level differences, left / right guitars; Fix or Keep each).
7. Soundcheck both ways: on the fly (about 5 minutes of mucking around) and step by step.
8. Instruments are a list in the settings file, so keys can be added without code.

| | 0.05 FOH | House FOH |
|---|---|---|
| BASS to Main | Off | On |
| Sub (mix 11), Bass Cab (mix 12) | On | Muted |
| Overall level moves | Main, sub and cab together | Main only |

## Stages
1. **Done, not yet tried on the desk:** link, Mix screen, PA toggle, presets with mutes, Learn, Undo, STOP, read-only MCP.
2. Auto faders at soundcheck (both ways), drift, Analyse from desk meters. Limits: 6 dB either way, slow, only channels with signal, stop on a sudden jump.
3. FOH level with the Sonarworks mic, with a ceiling. Speaker check.
4. USB audio: true loudness, tone, clarity, EQ and compression suggestions.

Before stage 2: sub and bass cab changed from Pre1 to Post once, with levels reset, at a rehearsal.
