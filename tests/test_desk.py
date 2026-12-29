from __future__ import annotations

import socket
import struct
import time

import pytest

from auto_mix.desk import protocol as p
from auto_mix.desk.link import DeskLink, WriteRefused, discover
from auto_mix.desk.scale import fader_db, fader_raw
from auto_mix.desk.sim import FakeDesk

from .conftest import wait


def link(desk: FakeDesk, **kw) -> DeskLink:
    ln = DeskLink("t", host="127.0.0.1", port=desk.port, **kw)
    ln.start()
    wait(lambda: ln.live, what="live")
    return ln


@pytest.mark.parametrize("pct,db", [(88.03, 5.29), (80.31, 2.25), (73.75, -.34), (62.55, -4.74), (54.83, -7.78), (47.10, -11.82),
                                    (37.07, -20.52), (27.03, -29.23), (14.29, -40.73), (100, 10), (0, -84)])
def test_fader_scale_matches_universal_control(pct, db):
    assert fader_db(pct / 100) == pytest.approx(db, abs=0.05)
    assert fader_raw(db) == pytest.approx(pct / 100, abs=0.002)


def test_write_packet_is_the_one_the_24r_accepted():
    assert p.set_value("line/ch4/mute", 1.0) == (b"UC\x00\x01" + struct.pack("<H", 6 + 20) + b"PV\x68\x00\x65\x00"
                                                 + b"line/ch4/mute\0\0\0" + struct.pack("<f", 1.0))


def test_splitter_survives_any_cut_and_rubbish():
    stream = p.keep_alive() + b"junk" + p.set_value("line/ch1/volume", .5) + p.want_meters(5000)
    for size in (1, 3, 7, 1000):
        s, got = p.Splitter(), []
        for i in range(0, len(stream), size):
            got += s.feed(stream[i:i + size])
        assert [c for c, _ in got] == ["KA", "PV", "UM"]


def test_bad_packets_raise_not_crash():
    for f in (p.meters, p.ubjson, p.state):
        with pytest.raises(p.ProtocolError):
            f(b"\x01")


@pytest.mark.parametrize("chunked", [True, False])
def test_reads_state_without_the_access_code(chunked):
    d = FakeDesk(chunked=chunked).start()
    ln = link(d)
    assert ln.state["line/ch6/username"] == "BASS" and ln.get("aux/ch11/volume") == pytest.approx(.5472, abs=1e-4)
    assert not [k for k in ln.state if "permission" in k]
    ln.stop()
    d.stop()


def test_follows_hand_moves(desk):
    moves = []
    ln = link(desk, on_fader=lambda k, v: moves.append(k))
    desk.move("line/ch4/volume", .7461)
    desk.move("line/ch4/mute", 1.0)
    wait(lambda: ln.get("line/ch4/mute") == 1.0 and abs(ln.get("line/ch4/volume") - .7461) < 1e-3)
    assert moves == ["line/ch4/volume"]
    ln.stop()


def test_nothing_is_written_by_looking(desk):
    ln = link(desk)
    wait(lambda: ln.meters_at)
    ln.fetch_state()
    ln.stop()
    assert desk.writes == []


@pytest.mark.parametrize("key", ["line/ch1/preampgain", "line/ch1/48v", "fxreturn/ch1/aux3", "line/ch1/aux12_pan",
                                 "line/ch1/assign_aux3", "aux/ch3/mute",
                                 "aux/ch3/volume", "aux/ch11/auxpremode", "main/ch1/mute", "line/ch1/aux3_pan",
                                 "line/ch1/stereopan", "global/auxmutemode"])
def test_gain_phantom_monitors_and_routing_can_never_be_written(desk, key):
    ln = link(desk, allowed=lambda k: True)  # even if the app's own list said yes
    with pytest.raises(WriteRefused):
        ln.write(key, 0.0)
    ln.stop()
    assert desk.writes == []


def test_lost_when_desk_goes_quiet_then_comes_back(desk):
    ln = link(desk)
    wait(lambda: ln.meters_at)
    desk.silent = True
    wait(lambda: ln.status == "lost", 6, "noticed")
    desk.silent = False
    desk.values["line/ch1/volume"] = .2
    wait(lambda: ln.live, 6, "back")
    assert ln.get("line/ch1/volume") == pytest.approx(.2) and ln.drops == 1
    ln.stop()


def test_finds_the_desk_by_its_broadcast():
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    import threading

    def shout():
        time.sleep(0.2)
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as u:
            for model in (b"StudioLive 16R", b"StudioLive 24R"):
                u.sendto(b"UC\x00\x01" + b"\0" * 28 + model + b"\0AUD\0SN" + model[-3:] + b"\0", ("127.0.0.1", port))

    threading.Thread(target=shout).start()
    found = discover(3, port=port)
    assert found and found[0] == "127.0.0.1" and found[2] == "SN24R"


def test_an_announcement_that_led_nowhere_is_passed_over():
    """Universal Control on the same PC announces the desk too, from a port that isn't the desk's (29/12/2026)."""
    import threading

    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    pkt = b"UC\x00\x01" + b"\0" * 28 + b"StudioLive 24R\0AUD\0SN24R\0"
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as other, socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as desk:
        other.bind(("127.0.0.1", 0))
        desk.bind(("127.0.0.1", 0))

        def shout():
            for _ in range(3):
                time.sleep(0.2)
                other.sendto(pkt, ("127.0.0.1", port))
            desk.sendto(pkt, ("127.0.0.1", port))

        t = threading.Thread(target=shout)
        t.start()
        found = discover(3, port=port, skip={("127.0.0.1", other.getsockname()[1])})
        t.join()
        assert found and found[1] == desk.getsockname()[1]
