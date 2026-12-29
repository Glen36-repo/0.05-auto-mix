# Changelog

## 0.9.0 (unreleased)
- **Plugins from here, with a safety net** (Glen, 28/12/2026). The Plugins button at the top lists the racks in the Plugin Host on this PC. Plugins puts a rack's return channel in Main and takes the channel's own strip out. Dry puts it back. Dry is the normal state, and any channel can have a rack, not only vocals.
- While a rack is on, its return copies the channel's fader, mute and pan. So the soundcheck, presets, the tablet and a hand on the desk all keep using the channel's own strip.
- **If the Plugin Host stops, its channels go back to dry by themselves**, in about a second and a half: when it stops answering, its sound goes off, its sound card stops, or the desk can hear a channel and the Plugin Host can't. They stay dry until you press Plugins again. This only works with Control on. With Control off it warns in red instead.
- It doesn't do a channel that also plays through the sub or bass cab yet (BASS, DRUMS on 0.05 FOH), and says so.
- The effects are still fed from the channel's own strip. Keep the return's effect sends and monitor sends off on the desk.
- If the whole PC dies nothing here can help: keep a scene in the desk with everything dry and recall it from UC Surface.
- **Tried on the real 24R on 28/12/2026, no speakers plugged in:** Plugins, Dry, the return following its channel, and going back to dry when the Plugin Host was closed all worked. Not tried yet: with a band playing, the Plugin Host's sound switched off, and a rack that goes silent.
- A rack is refused when its return channel's input isn't USB on the desk. On 29/12 the returns were found still on mic inputs, so the PA would have got a mic and not the plugins.
- Dry, and the safety net, leave the return muted with its fader down.
- **A plugin on the whole PA, as a test** (Glen, 29/12/2026). The 24R can't feed its Main outputs from the PC, so the band goes to a stereo Subgroup in place of Main, that goes out by USB to a rack in the Plugin Host, and comes back on two spare channels into Main. A rack fed from a mix (USB 41 to 56) shows here as "Mix 13 + 14 (the whole PA)". Plugins takes the mix out of Main and puts its return in. Dry, and the safety net, put the mix straight into Main. Refused if the mix isn't a Subgroup, the return isn't on USB, or the return feeds the mix. Not tried on the real desk. Presets, the speaker check and Tune PA don't know this layout yet: don't use them with it. Steps: docs/DESK.md.
- Finding the desk: an announcement that leads nowhere is passed over for half a minute. With the desk's network cable out, the laptop itself was heard announcing a StudioLive 24R (most likely Universal Control, by USB), and the app kept trying that.
- Undo of Plugins or Dry is now at once, like the press. On the desk it faded, and the channel was out of Main for four and a half seconds.

## 0.8.0 (28/12/2026)
- **The tablet's own app** is in `tablet/`: Home, Mixer, Plugins, and each program's own screen. It finds the programs by itself, whichever PC they're on, and greys out any that aren't running. Get it from this page's releases, tablet-v0.1.0.
- **The band's tablet can work the desk through the app** (Glen, 28/12/2026). Press Tablet at the top, turn it on, then Add a tablet and type the PIN on it. It's off until you do that, and only answers on your own network.
- From the tablet: every fader, 1 dB at a time or by dragging, mutes, monitor mixes, effects, pan, EQ and compression, and mute on MAIN. TALK turns the effects off, BREAK leaves only the PC's music. On 0.05 FOH, MAIN moves the sub and bass cab with it. Undo and STOP work as they do here, and it needs Control on.
- A mute from the tablet is only on the desk. The preset keeps what it had.
- **Not tried on the real desk yet:** monitor levels and mutes, monitor sends, effects levels, pan, EQ, compression and mute on MAIN. They stay off until you press "Try them on the desk" under Tablet, with the amps off. It tries each one on a spare channel, checks the desk took it, and puts it back.
- The app keeps looking for updates while it's open, every four hours. Before, it only looked once, after opening.

## 0.7.0 (27/12/2026)
- **The soundcheck sets the monitor mixes too.** Learn now saves every monitor mix as well: how much of each part goes to it, and how loud that part was. At a soundcheck, each monitor goes back to that. Someone singing quieter than when you learned it is turned up to match, and the other way round. Switch it off on the Soundcheck screen if you want the monitors left alone.
- It only moves sends that are already up, 6 dB either way at most, and a singer's mic only 3 dB up. Slowly, and before the loud chorus. If anything takes off, every monitor it turned up goes back down. Touch a send on the desk and it lets go of it. A monitor's own level, mutes and pans are never touched.
- A monitor that hasn't been learned, has been renamed, or isn't set to Pre 1 is left alone, and it says so. Press Learn once at rehearsal to start.
- **On the fly corrects the mix while you play** (Glen: "slowly correct the mix as we play"). Faders and monitors start moving once it has heard 8 seconds of a part, 0.3 dB a second, and it keeps listening and correcting. A quiet verse doesn't turn anyone up. It locks once it has heard 20 seconds of everyone and nothing has needed changing for 10. If someone is always up and down it gives that 45 seconds, then locks. Before, each fader waited 20 seconds, then moved once. Step by step hasn't changed.
- **New Learned screen.** Everything Learn saved: targets, faders and pans for FOH, and the sends for each monitor. Change any of it with the buttons. What was learned stays beside it, so you can go back. The desk doesn't move.
- The bottom bar with STOP stays on the screen when a page is long.
- **Not tried on the real desk yet:** moving monitor sends. Try it with the amps off first.

## 0.6.2 (27/12/2026)
- Installing, updating or uninstalling ends the copies Claude keeps running in the background, which could freeze Setup. Restart Claude afterwards to get its tools back.

## 0.6.1 (27/12/2026)
- Updates need no GitHub key: the code and its releases are public now, under the MIT licence.
- Install this one by hand. The ones after it come through the Updates button.

## 0.6.0 (27/12/2026)
- **Updates from inside the app.** The Updates button at the top. With internet and the GitHub key, the app looks for a new version shortly after it opens and offers it. It downloads, checks the file, updates and opens again. It never updates by itself, and not with Control on or a soundcheck, speaker check or Tune PA running. The desk keeps its mix.
- The key is pasted once per PC, kept scrambled by Windows for that user, and shared with Studio Mix Live. It's never shown, logged or given to Claude.
- This version still has to be installed by hand. The ones after it don't.

## 0.5.1 (25/12/2026)
- The scroll wheel moves the target fader it's over, half a dB a click. Like dragging it, this changes the target, not the desk.

## 0.5.0 (24/12/2026)
- **Pans are part of a preset**, separately for 0.05 FOH and House FOH. Learn saves them, a finished soundcheck keeps them in tonight's mix, putting a preset on the desk sets them with the faders, and Undo puts them back.
- They never move during a soundcheck.
- Each strip shows its pan. Yellow: the desk isn't where the preset has it.
- Linked pairs (DRUMS) are left alone.
- Monitor pans are never written. The app also reads the desk after every pan change: if the monitors' pans turned too, it puts the pans back and says so.
- A mix saved by an older version has no pans in it, so pans stay until you Learn it again.
- Pretend desk only so far.

## 0.4.0 (23/12/2026)
- **Match the speakers** (Tune PA page), worked out from the same measurement:
  - Right against left, overall and for the lows, mids and highs.
  - Sub and bass cab against the tops. Save as usual on a night that sounds right, then Set sub and cab level matches any venue to it: 6 dB down or 3 dB up at a time, on their masters.
  - Check crossover: whether the sub cancels the left top or the bass cab.
- The speaker check always says how far apart the tops are, and warns from 2 dB instead of 3.
- Tune PA plays the sub and bass cab's noise on one PC music channel, so they don't read 3 dB high.
- Tune PA waits out a gap in the desk's meters of up to 3 seconds instead of giving up.
- The desk's gain reduction meters are kept, ready to work out which one is Main's. Nothing shows them yet.
- Pretend desk only so far.

## 0.3.0 (23/12/2026)
- **Tune PA**: noise through one speaker at a time, one narrow band at a time, heard by the FOH mic in a few places. Shows the curve and the GEQ to fix it. Sets it, checks it, and Undo puts the old one back. Tested on the pretend desk only so far.
- GEQs can be saved for each venue. Flat is always there.
- The mic's calibration file can be loaded.
- The app may now also write the GEQs on our own speakers: the 31 bands and on / off. No other EQ.
- After any noise the app reads the desk again to prove the band and PC music are back as they were, tries once more if not, and says so if it still isn't right.
- Fixed: Undo no longer forgets the FOH mic if it was set up after the change being undone.

## 0.2.3 (23/12/2026)
- Live meters on every strip, and on MAIN, SUB and BASS CAB. The small arrow shows where the part sits in the mix, which the bar used to show.
- The PC stays awake while the app is open. Asleep, it drops the desk.

## 0.2.2 (23/12/2026)
- A wireless mic that's switched off can put out hiss as loud as the singer (STEW's does). The app now knows it isn't singing: the soundcheck, Learn, Analyse and the levels all ignore it, and the screen asks if the mic is on.
- One instrument playing on its own shows PLAYING, not NO SIGNAL.
- The FOH mic can only go on channels 1 to 24, the ones the 24R sends meters for.

## 0.2.1 (23/12/2026)
- Fixed: a short network stall could make the app think someone had grabbed every fader, and let go of them. Found on the real 24R.
- A hand on a send to the sub or bass cab is now noticed too.
- Every kind of desk change the app makes has now been tried on the real 24R, amps off.

## 0.2.0 (22/12/2026)
Stages 2 and 3. Tested on the pretend desk only, not yet on the real 24R.
- Automatic soundcheck, on the fly or step by step. Skip, redo, lock, Undo, stops by itself on feedback.
- Tonight's mix is kept for each preset and PA, so one tap brings it back between sets.
- Analyse: vocal levels and evenness, left against right guitar, Fix or Keep.
- FOH mic on a spare desk channel, calibration, overall level with a ceiling.
- Speaker check with noise, one speaker at a time.
- Windows installer.
- The app may now also write: Main's fader, the sub and bass cab master faders, BASS's sends to those two, and PC music in and out of Main (speaker check).

## 0.1.0 (22/12/2026)
First build, stage 1. Tested on the pretend desk only, not yet on the real 24R.
- Finds and follows the 24R, says when the link is lost, reconnects.
- Mix screen, PA toggle, presets with mutes, Learn, Undo, STOP, View only / Control on.
- Read-only connection for Claude: `get_status`, `get_mix`, `list_presets`, `get_log`.
