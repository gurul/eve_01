"""log_repeat.Repeats: the first time in full, then doubling gaps with a count, and new again once it stayed away."""

from __future__ import annotations

import logging

import pytest

from eve_bridge.core import log_repeat
from eve_bridge.core.log_repeat import Repeats

LOG = logging.getLogger("test.log_repeat")


@pytest.fixture
def clock() -> list[float]:
    return [0.0]


@pytest.fixture
def repeats(clock: list[float], caplog: pytest.LogCaptureFixture) -> Repeats:
    caplog.set_level(logging.INFO, logger=LOG.name)
    return Repeats(LOG, clock=lambda: clock[0])


def lines(caplog: pytest.LogCaptureFixture) -> list[str]:
    return [r.getMessage() for r in caplog.records]


def test_first_in_full_then_counted_at_doubling_gaps(repeats, clock, caplog) -> None:
    for second in range(0, 1000):
        clock[0] = float(second)
        repeats.hit(logging.WARNING, "down", "down: %s", "x")
    said = lines(caplog)
    assert said[0] == "down: x"
    # 0 s, then due after 60, 120, 240 and 480 s more: 60, 180, 420 and 900
    assert said[1:] == [f"down: x [{n} more like this since the last such line]" for n in (59, 119, 239, 479)]
    # nothing is lost: every one was logged or counted, apart from those since the last line
    assert len(said) + 59 + 119 + 239 + 479 + repeats.clear() == 1000


def test_another_condition_is_never_held_back(repeats, caplog) -> None:
    assert repeats.hit(logging.WARNING, "a", "a") and repeats.hit(logging.INFO, "b", "b")
    assert not repeats.hit(logging.WARNING, "a", "a")
    assert lines(caplog) == ["a", "b"]


def test_a_condition_that_stayed_away_is_new_again_and_owns_up_to_what_it_held(repeats, clock, caplog) -> None:
    for _ in range(4):
        repeats.hit(logging.WARNING, "a", "a")
    clock[0] = log_repeat.FORGET_SECS + 1
    assert repeats.hit(logging.WARNING, "a", "a")
    assert lines(caplog) == ["a", "a [3 more like this since the last such line]"]


def test_clear_makes_the_next_one_full(repeats, caplog) -> None:
    repeats.hit(logging.WARNING, "a", "a")
    repeats.hit(logging.WARNING, "a", "a")
    assert repeats.clear() == 1
    assert repeats.hit(logging.WARNING, "a", "a")
    assert lines(caplog) == ["a", "a"]


def test_the_keys_stay_bounded(repeats) -> None:
    for n in range(log_repeat.MAX_KEYS * 2):
        repeats.hit(logging.INFO, f"k{n}", "x")
    assert len(repeats._seen) == log_repeat.MAX_KEYS
