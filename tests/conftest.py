from __future__ import annotations

import time
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest

from auto_mix.core import AutoMix
from auto_mix.desk.sim import FakeDesk


def wait(ok: Callable[[], object], timeout: float = 5.0, what: str = "") -> None:
    end = time.monotonic() + timeout
    while not ok():
        assert time.monotonic() < end, f"timed out: {what}"
        time.sleep(0.02)


@pytest.fixture
def desk() -> Iterator[FakeDesk]:
    d = FakeDesk().start()
    yield d
    d.stop()


@pytest.fixture
def app(desk: FakeDesk, tmp_path: Path) -> Iterator[AutoMix]:
    a = AutoMix(tmp_path, "test-client", host="127.0.0.1", port=desk.port, glide_s=0.4)
    a.start()
    wait(lambda: a.link.live, what="desk live")
    yield a
    a.stop_app()


def do(app: AutoMix, ask: Callable[[], None]) -> None:
    """Ask, confirm, and wait for the desk to be done."""
    ask()
    snap = app.snapshot()
    assert snap["ask"], app.message
    app.confirm(snap["ask"]["token"])
    wait(lambda: not app.busy, what="change finished")
