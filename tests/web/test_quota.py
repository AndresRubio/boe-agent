"""The chat's quota: the sliding minute per address, the UTC day and the single slot, with an
injected clock."""

import pytest

from boe_agent.web import quota
from tests.support.clock import Clock


def _clock(t=0.0):
    clock = Clock()
    clock.t = t
    return clock


def test_by_default_six_a_minute_and_five_hundred_a_day():
    assert (quota.PER_MINUTE, quota.PER_DAY) == (6, 500)


def test_the_seventh_in_a_minute_waits_and_another_address_does_not():
    clock = _clock()
    c = quota.Quota(per_minute=6, per_day=500, clock=clock)
    for _ in range(6):
        assert c.count("1.2.3.4") is None
    rejection = c.count("1.2.3.4")
    assert rejection.reason == "minute" and rejection.wait == 60
    assert c.count("5.6.7.8") is None
    clock.t = 61.0                       # the first one no longer counts
    assert c.count("1.2.3.4") is None


def test_the_wait_lasts_until_the_oldest_drops_out():
    clock = _clock()
    c = quota.Quota(per_minute=2, per_day=500, clock=clock)
    c.count("a")
    clock.t = 40.0
    c.count("a")
    assert c.count("a").wait == 20              # 60 - 40, rounded up


def test_the_day_is_shared_and_resets_at_utc_midnight():
    clock = _clock(t=86_400.0 * 3 + 86_000.0)      # 400 s before midnight
    c = quota.Quota(per_minute=1000, per_day=3, clock=clock)
    assert [c.count(d) for d in ("a", "b", "c")] == [None, None, None]
    rejection = c.count("d")
    assert rejection.reason == "day" and rejection.wait == 400
    clock.t += 400.0
    assert c.count("d") is None


def test_a_single_slot():
    c = quota.Quota(per_minute=6, per_day=500, clock=_clock())
    with c.slot() as is_free:
        assert is_free
        with c.slot() as second:
            assert not second
    with c.slot() as once_more:
        assert once_more


def test_the_slot_is_released_even_on_a_raise():
    c = quota.Quota(per_minute=6, per_day=500, clock=_clock())
    with pytest.raises(RuntimeError):
        with c.slot():
            raise RuntimeError("something")
    with c.slot() as is_free:
        assert is_free


def test_on_a_new_day_addresses_that_did_not_return_are_forgotten():
    clock = _clock()
    c = quota.Quota(per_minute=1, per_day=500, clock=clock)
    for d in ("a", "b", "c"):
        c.count(d)
    clock.t = 86_400.0 + 1.0
    c.count("d")
    # Memory is what is watched: without the cleanup yesterday's addresses would stay.
    assert set(c._by_address) == {"d"}
    assert c.count("a") is None                    # and "a" may ask again


def test_a_refused_address_does_not_spend_the_day():
    clock = _clock()
    c = quota.Quota(per_minute=1, per_day=2, clock=clock)
    c.count("a")
    assert c.count("a").reason == "minute"          # refused by the minute
    assert c.count("b") is None                     # the day still has room
    assert c.count("c").reason == "day"
