"""Over an empty population `Share.percentage` is `None`, not `0.0`, which the operator reads as
"no denominator"."""

from boe_agent.domain.share import Share


def test_an_empty_population_gives_none_and_not_zero():
    assert Share(0, 0, "no population").percentage is None
    assert Share(1, 2, "half").percentage == 50.0
