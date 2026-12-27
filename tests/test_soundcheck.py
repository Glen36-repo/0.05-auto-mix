"""The soundcheck against made-up bands. Time is made up too, so ten minutes of playing takes a second."""

from __future__ import annotations

import math
import random

import pytest

from auto_mix.desk.scale import fader_db, fader_raw
from auto_mix.levels import power, to_db
from auto_mix.soundcheck import LIMIT_DB, Monitor, Overall, Part, Send, Soundcheck

TARGETS = {"stew": -1.5, "chris": -1.5, "gtr": -7.5, "gtr2": -7.5, "bass": -5.5, "drums": -4.5}
FADERS = {"stew": -3.0, "chris": -2.0, "gtr": -17.0, "gtr2": -18.0, "bass": -10.0, "drums": -12.5}
LEVELS = {"stew": -22.0, "chris": -25.0, "gtr": -16.0, "gtr2": -15.5, "bass": -17.0, "drums": -21.0}
KINDS = {"stew": "vox", "chris": "vox", "gtr": "gtr", "gtr2": "gtr", "bass": "bass", "drums": "drums"}
CH = {n: i + 1 for i, n in enumerate(TARGETS)}


class Band:
    """Plays, and holds the desk's faders."""

    def __init__(self, mode="fly", overall=None, faders=None, targets=None, only=None):
        self.levels, self.targets = dict(LEVELS), dict(TARGETS | (targets or {}))
        self.names = only or list(TARGETS)
        self.on = set(self.names)
        faders = FADERS | (faders or {})
        self.desk = {f"line/ch{CH[n]}/volume": fader_raw(faders[n]) for n in self.names}
        self.start = dict(self.desk)
        if overall:
            self.desk |= {k: fader_raw(v) for k, v in overall.faders.items()}
        parts = [Part(n, n.upper(), KINDS[n], [CH[n]], {f"line/ch{CH[n]}/volume": faders[n]}) for n in self.names]
        self.sc = Soundcheck(parts, lambda i: self.targets[i], mode, overall)
        self.pairs = False  # the meters come two at a time, as they can over Wi-Fi
        self.t, self.rng, self.moves, self.room = 0.0, random.Random(1), [], 134.0
        self.spill, self.raw, self.slack = -42.0, {}, 0.25

    def level_off(self):
        return self.spill + self.rng.uniform(-2, 2)

    def level(self, n):
        k, t = KINDS[n], self.t
        if n not in self.on:
            return self.level_off() if k == "vox" else -90.0
        if k == "vox":
            line = (t * 0.2 + CH[n] * 0.3) % 1 < 0.7
            return self.levels[n] + 2 * math.sin(t * 3) + self.rng.uniform(-1, 1) if line else self.level_off()
        if k == "drums":
            return self.levels[n] + 5 - 16 * ((t * 2) % 1)
        return self.levels[n] + math.sin(t) + self.rng.uniform(-1, 1)

    def fader(self, n):
        return fader_db(self.desk[f"line/ch{CH[n]}/volume"])

    def play(self, seconds):
        for _ in range(round(seconds * 20)):
            if self.sc.state != "running":
                return
            self.t += 0.05
            lv = {CH[n]: self.level(n) for n in self.names}
            spl = None
            if self.sc.overall:
                spl = self.at_mic(lv)
            at = self.t if not self.pairs else math.floor(self.t * 10 + 1e-6) / 10
            for k, raw in self.sc.frame(at, lv, spl, self.raw):
                down = self.sc.state == "stopped" and raw <= self.desk[k]
                assert down or abs(fader_db(raw) - fader_db(self.desk[k])) < self.slack, "a jump"
                self.moves.append((self.t, k, raw))
                self.desk[k] = raw

    def at_mic(self, lv):
        band = to_db(sum(power(lv[CH[n]] + self.fader(n)) for n in self.names))
        return self.room + fader_db(self.desk["main/ch1/volume"]) + band

    def balance(self):
        """Each part's level against the band's 0, from the true levels."""
        true = {n: self.levels[n] + self.fader(n) for n in self.names}
        inst = [n for n in self.names if KINDS[n] != "vox"]
        line = to_db(sum(power(true[n]) for n in inst) / sum(power(self.targets[n]) for n in inst))
        return {n: true[n] - line - self.targets[n] for n in self.names}


def test_on_the_fly_sets_everyone_and_locks():
    b = Band()
    b.play(120)
    assert b.sc.state == "locked", b.sc.view()["prompt"]
    err = b.balance()
    vox = [err[n] for n in ("stew", "chris")]
    assert all(abs(err[n]) < 1.5 for n in ("gtr", "gtr2", "bass")), err  # drums' peaky average is measured differently here
    assert abs(vox[0] - vox[1]) < 1.0, err  # the two singers match each other
    assert all(abs(b.fader(n) - FADERS[n]) <= LIMIT_DB + 0.1 for n in FADERS)


def test_on_the_fly_it_corrects_slowly_while_the_band_plays():
    b = Band(faders={"gtr": -12.0, "bass": -15.0})
    b.play(12)
    assert b.moves and b.moves[0][0] < 11 and b.sc.state == "running"  # not 20 seconds, and not all at once
    assert abs(b.fader("gtr") - -12.0) < 1.6
    first = {}
    for t, k, raw in b.moves:
        if k in first:
            assert abs(fader_db(raw) - fader_db(first[k][1])) <= 0.31 * (t - first[k][0]) + 0.05
        first.setdefault(k, (t, raw))
    b.play(20)
    b.levels["gtr2"] += 4  # someone turns their amp up half way through
    before = b.fader("gtr2")
    b.play(100)
    assert b.sc.state == "locked" and b.fader("gtr2") < before - 2 and abs(b.balance()["gtr2"]) < 1.7


def test_a_quiet_verse_turns_nobody_up():
    b = Band()
    b.on -= {"chris"}  # so it keeps going
    b.play(70)
    was = {n: b.fader(n) for n in ("gtr", "stew")}
    b.levels["gtr"] -= 9
    b.levels["stew"] -= 6
    b.play(25)
    assert b.sc.state == "running" and all(b.fader(n) < v + 1.6 for n, v in was.items())


def test_uneven_singing_isnt_chased_and_it_still_locks():
    """Louder and quieter by 3 dB, about every half a minute."""
    b = with_monitors({})
    real = b.level
    b.level = lambda n: real(n) + (3.0 * math.sin(b.t / 5 + CH[n]) if KINDS[n] == "vox" else 0.0)
    b.play(150)
    assert b.sc.state == "locked", b.sc.view()["prompt"]
    ways = [r for _, k, r in b.moves if k == f"line/ch{CH['stew']}/volume"]
    turns = sum((c - x) * (x - a) < 0 for a, x, c in zip(ways, ways[1:], ways[2:], strict=False))
    assert turns <= 3


def test_nothing_moves_after_lock():
    b = Band()
    b.play(120)
    n = len(b.moves)
    b.levels["stew"] += 6
    b.play(60)
    assert len(b.moves) == n


def test_any_order_and_the_same_answer():
    a, b = Band(), Band()
    a.play(150)
    for who in (["gtr"], ["gtr", "drums"], ["bass", "drums", "stew"], ["gtr2", "bass", "gtr", "chris"], list(TARGETS)):
        b.on = set(who)
        b.play(40)
    assert b.sc.state == "locked"
    assert abs((a.fader("stew") - a.fader("chris")) - (b.fader("stew") - b.fader("chris"))) < 1.0
    assert abs((a.fader("gtr") - a.fader("bass")) - (b.fader("gtr") - b.fader("bass"))) < 1.0


def test_spill_is_not_singing():
    b = Band()
    b.on -= {"stew", "chris"}
    b.play(120)
    v = {c["id"]: c for c in b.sc.view()["cards"]}
    assert v["stew"]["state"] == v["chris"]["state"] == "not heard" and b.fader("stew") == pytest.approx(-3.0)
    assert b.sc.view()["prompt"]["big"] in ("STEW", "CHRIS") and "sing over the band" in b.sc.view()["prompt"]["under"]


def hissing(b, n):
    """A wireless receiver with its mic off, as measured on the real desk: -20 dB, give or take 2."""
    real = b.level
    b.off = {n}
    b.level = lambda m: -19.8 + b.rng.uniform(-1.6, 2.0) if m in b.off else real(m)


@pytest.mark.parametrize("mode", ["fly", "steps"])
def test_wireless_hiss_is_not_singing(mode):
    b, ref = Band(mode), Band(mode)
    ref.play(300)
    hissing(b, "stew")
    b.play(150)
    card = next(c for c in b.sc.view()["cards"] if c["id"] == "stew")
    assert card["state"] == "hiss" and b.fader("stew") == pytest.approx(-3.0) and b.sc.state == "running"
    assert b.sc.view()["prompt"]["big"] == "STEW" and "switched on" in b.sc.view()["prompt"]["under"]
    b.off = set()  # he switches it on and sings
    b.play(60)
    assert b.sc.part("stew").set_level is not None or b.sc.state == "locked"
    b.play(60)
    assert b.sc.state == "locked" and b.fader("stew") == pytest.approx(ref.fader("stew"), abs=1.2)


def test_switching_the_mic_off_after_being_set_changes_nothing():
    b = Band()
    b.on -= {"chris"}
    hissing(b, "stew")
    b.off = set()
    b.play(60)
    was = b.fader("stew")
    b.off = {"stew"}
    b.play(60)
    assert b.fader("stew") == pytest.approx(was, abs=0.6) and b.sc.state == "running"


def test_singing_without_the_band_does_not_count():
    b = Band()
    b.on = {"stew"}
    b.play(60)
    assert b.sc.part("stew").heard == 0


def test_noodling_first_then_playing_properly():
    b, ref = Band(), Band()
    ref.play(150)
    b.levels["gtr"] -= 14
    b.on = {"gtr", "drums", "bass", "gtr2"}
    b.play(30)
    b.levels["gtr"] += 14
    b.on = set(TARGETS)
    b.play(120)
    assert b.sc.state == "locked" and abs((b.fader("gtr") - b.fader("bass")) - (ref.fader("gtr") - ref.fader("bass"))) < 1.5


def test_loud_comes_down_before_quiet_goes_up():
    b = Band("steps", targets={"gtr": -14.0, "gtr2": 0.0})
    b.play(120)
    downs = [t for t, k, _ in b.moves if k == f"line/ch{CH['gtr']}/volume"]
    ups = [t for t, k, _ in b.moves if k == f"line/ch{CH['gtr2']}/volume"]
    assert b.fader("gtr") < FADERS["gtr"] and b.fader("gtr2") > FADERS["gtr2"]
    assert downs and ups and max(downs) <= min(ups)


def test_never_more_than_6_db_and_says_so():
    b = Band(faders={"stew": -20.0})
    b.play(120)
    assert b.fader("stew") == pytest.approx(-14.0, abs=0.1) and b.sc.part("stew").short > 1
    assert "limit" in next(c for c in b.sc.view()["cards"] if c["id"] == "stew")["note"]


def test_fader_all_the_way_down_waits_for_a_hand():
    b = Band(faders={"bass": -84.0})
    b.play(120)
    assert b.sc.state == "running" and b.sc.view()["prompt"]["big"] == "BASS" and "Bring it up" in b.sc.view()["prompt"]["under"]
    b.desk[f"line/ch{CH['bass']}/volume"] = fader_raw(-12.0)
    b.sc.fader_moved(f"line/ch{CH['bass']}/volume", fader_raw(-12.0))
    b.play(60)
    assert b.sc.state == "locked" and abs(b.fader("bass") - -12.0) <= 6.1


def test_the_desk_repeating_our_own_moves_is_not_a_hand():
    b = Band()
    while len(b.moves) < 30:
        b.play(0.1)
    for _, key, raw in [m for m in b.moves if m[0] > b.t - 0.5]:
        b.sc.fader_moved(key, raw)
    assert not any(p.by_hand for p in b.sc.parts)


def test_a_network_stall_is_not_a_hand():
    """Seen on the real 24R: nothing came back for 2.7 seconds, then all of it."""
    b = Band()
    while len(b.moves) < 30:
        b.play(0.1)
    late = [m for m in b.moves]
    b.play(2.7)
    late += [m for m in b.moves if m not in late]
    for _, key, raw in late:
        b.sc.fader_moved(key, round(raw * 65535) / 65535)
    assert not any(p.by_hand for p in b.sc.parts)


def test_putting_a_fader_back_where_it_was_counts_as_a_hand():
    b = Band()
    b.on -= {"chris"}
    b.play(60)
    key = f"line/ch{CH['gtr']}/volume"
    assert abs(b.fader("gtr") - FADERS["gtr"]) > 0.5
    b.desk[key] = b.start[key]
    b.sc.fader_moved(key, b.start[key])
    assert b.sc.part("gtr").by_hand


def test_lets_go_of_a_fader_touched_after_it_was_set():
    b = Band()
    b.on -= {"chris"}
    b.play(60)
    key = f"line/ch{CH['stew']}/volume"
    b.desk[key] = fader_raw(-9.0)
    b.sc.fader_moved(key, fader_raw(-9.0))
    b.on.add("chris")
    b.play(90)
    assert b.fader("stew") == pytest.approx(-9.0, abs=0.05) and b.sc.part("stew").by_hand and b.sc.state == "locked"


@pytest.mark.parametrize("rise", ["feedback", "jump"])
def test_stops_by_itself_when_a_mic_takes_off(rise):
    b = Band()
    b.on -= {"chris"}
    b.play(60)
    assert b.sc.state == "running"
    b.levels["stew"] = -1.0 if rise == "feedback" else -6.0
    n = len(b.moves)
    b.play(6)
    assert b.sc.state == "stopped" and "STEW" in b.sc.reason and len(b.moves) <= n + 80
    held = dict(b.desk)
    b.play(10)
    assert b.desk == held


def test_feedback_is_turned_back_down_even_behind_a_limiter():
    b = Band(overall=foh())
    b.levels["stew"] = -27.0  # quiet singer: gets turned up
    b.on -= {"chris"}
    b.play(60)
    assert b.fader("stew") > -2.0
    b.raw = {CH["stew"]: -0.5}  # the preamp is full, the limiter holds the channel down
    b.play(2)
    assert b.sc.state == "stopped" and b.fader("stew") == pytest.approx(-3.0, abs=0.05)
    assert b.fader("gtr") != pytest.approx(FADERS["gtr"], abs=0.05)  # the others hold


def test_a_gap_in_the_meters_is_not_playing_time():
    b = Band()
    b.play(5)
    heard = b.sc.part("gtr").heard
    b.t += 600
    b.play(1)
    assert b.sc.part("gtr").heard < heard + 2


def test_skip_and_no_singers_or_no_band():
    b = Band()
    b.on -= {"gtr2", "stew"}
    b.sc.skip("gtr2")
    b.sc.skip("stew")
    b.play(90)
    assert b.sc.state == "locked" and b.fader("stew") == pytest.approx(-3.0)
    v = Band(only=["stew", "chris"])
    v.play(120)
    assert v.sc.state == "locked" and abs((v.levels["stew"] + v.fader("stew")) - (v.levels["chris"] + v.fader("chris"))) < 1


# ---------------------------------------------------------------- step by step


def test_step_by_step_calls_people_up_in_order():
    b, called = Band("steps"), []
    for _ in range(400):
        big = b.sc.view()["prompt"]["big"]
        if not called or called[-1] != big:
            called.append(big)
        what, pid = b.sc.now_step
        band = {n for n in TARGETS if KINDS[n] != "vox"}
        b.on = {"inst": {pid}, "band": band, "vox": band | {pid}}.get(what, set(TARGETS))
        b.play(0.5)
    assert b.sc.state == "locked"
    called = [c for c in called if c not in ("SETTING", "LOCKING")]
    assert called == ["DRUMS", "BASS", "GTR", "GTR2", "WHOLE BAND", "STEW", "CHRIS", "LOCKED"]
    err = b.balance()
    assert abs(err["stew"] - err["chris"]) < 1 and abs(err["gtr"] - err["bass"]) < 1.5


def test_change_from_on_the_fly_to_step_by_step_keeps_what_is_set():
    b = Band()
    b.on -= {"chris"}
    b.play(60)
    set_already = {p.id for p in b.sc.parts if p.set_level is not None}
    assert "stew" in set_already and "chris" not in set_already
    b.sc.set_mode("steps")
    assert b.sc.now_step == ("vox", "chris")
    b.on.add("chris")
    b.play(30)
    assert b.sc.state == "locked"


def test_redo_and_skip_a_step():
    b = Band("steps")
    b.sc.skip_step()
    assert b.sc.part("drums").skipped and b.sc.now_step == ("inst", "bass")
    b.play(200)
    assert b.sc.state == "locked"
    c = Band("steps")
    with pytest.raises(ValueError, match="band balance"):
        c.sc.go_to(5)  # a singer before there is anything to compare with
    assert [s["state"] for s in c.sc.view()["steps"]] == ["now"] + ["next"] * 7
    with pytest.raises(ValueError):
        c.sc.step = 4
        c.sc.skip_step()  # nothing heard yet


# ---------------------------------------------------------------- overall level


def foh(target=96.0, ceiling=100.0, main=-18.0):
    return Overall(target, ceiling, {"main/ch1/volume": main, "aux/ch11/volume": -8.0})


def spl(b, seconds=20):
    """True average at the mic with the band playing."""
    tot = n = 0
    for _ in range(seconds * 20):
        b.t += 0.05
        tot += power(b.at_mic({CH[x]: b.level(x) for x in b.names}))
        n += 1
    return to_db(tot / n)


@pytest.mark.parametrize("quiet", [-4.0, 3.0])
def test_overall_level_reaches_the_target_and_moves_everything_together(quiet):
    b = Band(overall=foh())
    b.room = 134.0
    b.room += 96.0 + quiet - spl(b)  # the band starts this far from the target
    b.play(240)
    assert b.sc.state == "locked", b.sc.view()["foh"]
    assert spl(b) == pytest.approx(96.0, abs=1.6)
    off = b.sc.overall.offset
    assert fader_db(b.desk["main/ch1/volume"]) == pytest.approx(-18 + off, abs=0.05)
    assert fader_db(b.desk["aux/ch11/volume"]) == pytest.approx(-8 + off, abs=0.05)


def test_ceiling_wins_over_the_target():
    b = Band(overall=foh(target=99.0, ceiling=99.0))
    b.room += 95.0 - spl(b)
    b.play(240)
    assert b.sc.state == "locked" and spl(b) < 98.6 and "ceiling" in b.sc.overall.note


def test_overall_never_more_than_6_db():
    b = Band(overall=foh())
    b.room += 80.0 - spl(b)
    b.play(240)
    assert b.sc.state == "locked" and b.sc.overall.offset == pytest.approx(6.0) and "6 dB limit" in b.sc.overall.note


def test_moving_main_by_hand_ends_the_overall_step():
    b = Band(overall=foh())
    b.room += 91.0 - spl(b)
    while b.sc.overall.phase != "move" and b.t < 400:
        b.play(0.5)
    b.play(1)
    b.desk["main/ch1/volume"] = fader_raw(-10.0)
    b.sc.fader_moved("main/ch1/volume", fader_raw(-10.0))
    b.play(5)
    assert b.sc.state == "locked" and fader_db(b.desk["main/ch1/volume"]) == pytest.approx(-10.0, abs=0.05)


# ---------------------------------------------------------------- monitors


def with_monitors(gains, **k):
    """`gains`: how much hotter each preamp is tonight than when the monitor was learned."""
    b = Band(**k)
    b.preamp = {n: LEVELS[n] + 3 for n in b.names}  # what the raw meter says when it plays like it did then
    start = {"stew": -4.0, "chris": -6.0, "gtr": -12.0, "drums": -14.0}
    sends = [Send(n, {f"line/ch{CH[n]}/aux3": v}, v, b.preamp[n]) for n, v in start.items()]
    wedge = [Send("stew", {"line/ch1/aux5": 0.0}, 0.0, b.preamp["stew"])]
    b.sc.monitors = [Monitor("3", "IEM", sends), Monitor("5", "WEDGE", wedge)]
    b.desk |= {k: fader_raw(v) for m in b.sc.monitors for s in m.sends for k, v in s.faders.items()}
    frame = b.sc.frame

    def heard(t, lv, spl, raw):
        return frame(t, lv, spl, {CH[n]: lv[CH[n]] + 3 + gains.get(n, 0.0) for n in b.names} | raw)

    b.sc.frame = heard
    return b


def send(b, n, mix=3):
    return fader_db(b.desk[f"line/ch{CH[n]}/aux{mix}"])


@pytest.mark.parametrize("mode", ["fly", "steps"])
def test_monitors_go_back_to_how_they_were_learned(mode):
    b = with_monitors({"stew": -2.0, "gtr": 4.0, "drums": 9.0}, mode=mode)
    b.play(400)
    assert b.sc.state == "locked", b.sc.view()["prompt"]
    # raw loudness is the made-up average, a little off the round number, so a dB either way
    assert send(b, "stew") == pytest.approx(-2.0, abs=1.2) and send(b, "stew", 5) == pytest.approx(2.0, abs=1.2)
    assert send(b, "gtr") == pytest.approx(-16.0, abs=1.2)
    assert send(b, "drums") == pytest.approx(-20.0, abs=0.05)  # 6 dB at most
    mons = [i for i, (_, k, _) in enumerate(b.moves) if "/aux" in k]
    faders = [i for i, (_, k, _) in enumerate(b.moves) if k.endswith("/volume")]
    assert min(mons) > max(faders) if mode == "steps" else min(mons) < max(faders)  # on the fly they move together
    ups = [k for _, k, _ in b.moves if "/aux3" in k]
    assert ups.index("line/ch1/aux3") > max(i for i, k in enumerate(ups) if k == f"line/ch{CH['drums']}/aux3")


@pytest.mark.parametrize("mode", ["fly", "steps"])
@pytest.mark.parametrize("late", [0.0, 0.05])
def test_meters_that_come_in_pairs_still_move_everything(mode, late):
    b = with_monitors({"stew": -2.0, "gtr": 4.0}, mode=mode)
    b.pairs, b.t = True, late
    b.play(400)
    assert b.sc.state == "locked"
    assert send(b, "gtr") == pytest.approx(-16.0, abs=1.2) and send(b, "stew") == pytest.approx(-2.0, abs=1.2)


def test_a_singers_mic_only_goes_up_3_db_in_a_monitor():
    b = with_monitors({"stew": -9.0})
    b.play(400)
    assert send(b, "stew") == pytest.approx(-1.0, abs=0.05)
    s = b.sc.view()["monitors"][0]["sends"][0]
    assert "low: limit reached" in s["note"]


def test_a_touched_up_send_is_what_it_aims_for():
    b = with_monitors({})
    b.sc.monitors[0].sends[2].send -= 4.0
    b.play(400)
    assert send(b, "gtr") == pytest.approx(-16.0, abs=1.2)


def test_a_send_moved_by_hand_is_let_go_and_feedback_takes_the_monitors_back():
    b = with_monitors({"stew": -3.0, "chris": -3.0, "gtr": 5.0})
    while b.sc.monitors[0].sends[2].offset > -1:
        b.play(0.05)
        assert b.sc.state == "running"
    b.desk[f"line/ch{CH['gtr']}/aux3"] = fader_raw(-5.0)
    b.sc.fader_moved(f"line/ch{CH['gtr']}/aux3", fader_raw(-5.0))
    while b.sc.monitors[0].sends[0].offset < 1.5:
        b.play(0.05)
        assert b.sc.state == "running"
    assert send(b, "gtr") == pytest.approx(-5.0, abs=0.05)
    b.raw = {CH["chris"]: -0.5}
    b.play(1)
    assert b.sc.state == "stopped" and "monitors" in b.sc.reason
    assert send(b, "stew") == pytest.approx(-4.0, abs=0.05) and send(b, "chris") == pytest.approx(-6.0, abs=0.05)


def test_monitors_can_be_skipped_and_done_again():
    b = with_monitors({"gtr": 4.0}, mode="steps")
    while b.sc.now_step[0] != "mon":
        b.play(0.05)
    i = b.sc.step
    b.sc.skip_step()
    assert all(m.state == "skipped" for m in b.sc.monitors) and send(b, "gtr") == pytest.approx(-12, abs=0.05)
    b.sc.go_to(i)
    b.play(60)
    assert b.sc.state == "locked" and send(b, "gtr") == pytest.approx(-16, abs=1.2)
