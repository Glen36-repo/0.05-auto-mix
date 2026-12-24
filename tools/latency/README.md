# 0.05 LATENCY TEST

Times the 24R's or the Studio 192's USB there and back at each buffer size, and counts dropouts. It decides whether live plugins (FabFilter on the vocals) are worth building.

It's a separate program from AUTO MIX and never talks to the desk's controls. It only plays quiet noise (-26 dBFS peak) out of one USB channel and listens for it coming back.

## Use
1. Amps off, in-ears out. Close anything else using the desk's sound.
2. In Universal Control, pick a spare channel (26 unless told otherwise). Input source **USB**, Digital Send Options **Pre**, fader down, muted.
3. Run `latency-test.exe` and follow it. No cables needed on the 24R: the loop is inside the desk. The Studio 192 needs a cable from a line output to a line input (3 to 8).
4. The result is shown and saved beside the program. Put the channel's input source back.

`latency-test --help` lists the options. `--load` is how much of each buffer it keeps busy, standing in for plugins (30%).

## What the number is
Sound out of the PC, into the desk's channel, out of its USB send and back to the PC. A plugin on a live channel does the same two trips the other way round, so this is the extra delay on that vocal, before any delay of the plugin's own.

6 ms or less is good, up to 10 is OK in the PA with the monitors left on the dry channels, over that is slow. Those limits are a judgement, not a standard.

## Build and test
`./try.sh` (mingw; wine on Linux). `fake_asio.cpp` is a pretend 40 x 40 driver whose delay, faults and sound format are known. `asio_min.h` is our own copy of the driver interface; `ASIO_SDK=folder ./try.sh` checks it against Steinberg's.
**Not run on the real desk or a real Studio 192 yet.**
