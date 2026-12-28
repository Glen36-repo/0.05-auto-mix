# 0.05 Tablet

The band's Android tablet. One app that works the 24R (through Auto Mix Live), the Plugin Host and DMX Suite, whichever PC each one is on. Any that aren't running are greyed out.

- The screens are plain web pages in `app/src/main/assets`: `app.js` draws them, `net.js` is how they reach the programs. No build step.
- The Android side (`app/src/main/java`) shows them full screen, does the network part, finds the programs, and opens a program's own screen under the tabs in a second web view that can't reach any of ours.
- To see it on a PC: `python tablet/dev.py`, then open the address it says. `tests/test_tablet_app.py` does that with a pretend desk.
- GitHub builds the app on every push that touches `tablet/` (Tablet app, `tablet-apk`).

Rules: home network only. It never keeps a press to send later. The programs decide what it may do, not this app.
