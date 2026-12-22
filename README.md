# 0.05 AUTO MIX

Sets the band's FOH mix on a PreSonus StudioLive 24R at soundcheck, to targets learned from a mix we like. Then it leaves it alone.

**Stage 1 (this version):** live Mix screen, 0.05 FOH / House FOH toggle, presets with mutes, Learn, Undo, STOP, and a read-only connection for Claude. AUTO, Soundcheck and Analyse come in stage 2.

## Start it
Needs Python 3.12 on the PC. Nothing else to install.
- **Try it (pretend desk).bat**: no mixer needed.
- **Start AUTO MIX.bat**: finds the 24R on the network by itself. If Windows Firewall asks, allow it on private networks, or the meters won't arrive.

It opens in the browser. For its own window: `py -3.12 -m pip install pywebview`.

## Using it
- It starts **View only**. The desk can't be changed until you press **View only** and it turns into **Control ON**. STOP turns it off again.
- **PA toggle**: 0.05 FOH takes BASS out of Main and turns the sub and bass cab on. House FOH does the opposite.
- **Presets**: with Control on, picking one shows what will change and asks first. It sets the mutes, and glides the faders to the mix you learned.
- **MUTE** is saved in the preset. A muted part is also taken out of the sub and bass cab. Monitors aren't touched.
- **Learn** saves the mix as it is now into the preset and PA showing: faders, mutes, and a target for each part heard for 10 seconds.
- **0** on the strips is the whole band without vocals, averaged over 15 seconds.

## What it never touches
Preamp gain, 48V, monitor mixes, and any channel that isn't in its list. This version also doesn't move Main, or the sub and bass cab levels. It tells you if they differ from when you pressed Learn.

## Claude
`py -3.12 -m pip install "mcp>=2.3"`, then add the command `py -3.12 -m auto_mix mcp` with this folder as the working folder. The app has to be running. Read-only.

Settings, backups and log: `%LOCALAPPDATA%\0.05 AUTO MIX`.
