# 0.05 AUTO MIX

Sets the band's FOH and monitor mixes on a PreSonus StudioLive 24R at soundcheck, to what it learned from a mix we like. Then it leaves it alone.

**Every kind of desk change except Tune PA's GEQs, pans and monitor sends has been tried on the real 24R with the amps off. A soundcheck with the band hasn't, so don't rely on it at a gig yet.**

## Install
Run `0.05-AUTO-MIX-Setup-x.y.z.exe` from [Releases](https://github.com/Glen36-repo/0.05-auto-mix/releases/latest). It isn't signed, so Windows may warn: More info > Run anyway. Leave the firewall box ticked, or the desk's meters won't arrive. "0.05 AUTO MIX (pretend desk)" in the Start menu needs no mixer.

## Using it
- It starts **View only**. The desk can't be changed until you press that button and it turns into **Control ON**. STOP turns it off again.
- **PA toggle**: 0.05 FOH takes BASS out of Main and turns the sub and bass cab on. House FOH does the opposite.
- **Presets** hold targets, mutes, FOH level and ceiling. Picking one with Control on shows what will change and asks first. If it was soundchecked tonight, it brings that whole mix back, Main included. Otherwise it brings back the mix you learned and leaves Main alone.
- **MUTE** is saved in the preset. A muted part also comes out of the sub and bass cab. Monitors aren't touched.
- **Learn** saves the mix as it is now: faders, pans, mutes, a target for each part heard for 10 seconds, and every monitor mix.
- **Learned** shows all of that, for FOH and each monitor. Touch any of it up with the buttons, or go back to what was learned. The desk doesn't move until a soundcheck or a preset uses it. Monitors are saved once per preset, for both PAs.
- **0** on the strips is the whole band without vocals. The arrow beside each fader is where the part sits now, averaged over 15 seconds.
- The bar on each strip is its live level, before the fader. On MAIN, SUB and BASS CAB it's what goes out, after the fader.

### Soundcheck
- **On the fly**: muck around for a few minutes. It starts correcting a part after 8 seconds of it, 0.3 dB a second, and keeps at it while you play. It's finished once it has heard 20 seconds of everyone and the mix has settled. Singing only counts over the band. Tap a card to skip it or hear it again.
- **Step by step**: calls people up one at a time. Tap a step to jump to it.
- Faders go 6 dB either way at most, slowly, loud ones down first. Touch a fader on the desk and it lets go of that one.
- It stops by itself if a mic suddenly takes off, and takes back whatever it had turned up on it.
- **Monitors**: each monitor goes back to how it was learned, allowing for how loud everyone is tonight. Only sends that are already up, 6 dB either way at most, a singer's mic 3 dB up at most. If one takes off, every monitor it turned up goes back down. Switch it off beside START.
- With the FOH mic set up, one loud chorus at the end sets the overall level, never over the ceiling. On our PA, Main, sub and cab move together.
- Then it locks. Nothing moves by itself during a set.

### FOH mic
The measuring mic is on channel 22, REF MIC, with 48V on. Any spare channel from 1 to 24 will do. Keep it muted in every mix; the app checks. Press **Set up mic**, pick the channel, play music at gig level, and type what a sound level meter next to it reads.

### Tune PA
Do this in an empty, quiet room, before the soundcheck. In-ears out, band off stage.
1. Turn PC music up as for the speaker check. Mic at ear height where the crowd stands.
2. **Measure place 1**. Under 2 and a half minutes for all four speakers. The band is muted while it runs, then everything goes back.
3. Move the mic a metre or two and measure again. Three places or more: one spot is mostly that spot.
4. **Set the GEQs**. It shows what will change first. Cuts go to 6 dB and boosts to 3 dB, holes are left alone, and the tops are never boosted in the bass.
5. Leave the mic there and press **Check it**. Then save it with the venue's name.

It first dips one band to prove which GEQ is on which speaker. It can't fix an echoey or boomy room.
The calibration file that came with the mic is optional. It makes the top end more accurate.

**Match the speakers** is on the same page and uses the same measurement. Have the mic in the middle.
- **Right against left**: if one top is quieter, turn that speaker up. They share one Main fader, so the app can't.
- **Sub and cab level**: on a night that sounds right, press **Save as usual**. At the next venue, measure, then **Set sub and cab level** puts them back to that against the tops. Do it before the soundcheck.
- **Check crossover** (about a minute and a half): says if the sub is cancelling the left top or the bass cab. Fix it with polarity or by moving a box.

### Speaker check
Noise out of the left top, right top, sub and bass cab, one at a time, through PC music. Says what is dead, or different from usual. It doesn't change any speaker level.

### Analyse
Looks back over the last 5 minutes: each singer's level and how even they are, and left against right guitar. Fix or Keep each one. Tone and clarity come later, with USB audio.

## What it never touches
Preamp gain, 48V, a monitor's own level, mute or pans, channel and Main EQ, compression, and any channel that isn't in its list.

## Claude
Tick the box in the installer. Claude can read the mix, soundcheck, analysis and PA tuning, but can't change anything. The app has to be running.

Presets, settings, backups and log: `%LOCALAPPDATA%\0.05 AUTO MIX`. Uninstalling leaves them.

## Licence
MIT, see [LICENSE](LICENSE). Not made or backed by PreSonus.
