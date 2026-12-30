"""`domain.period`: months come out as `YYYY-MM` with four digits for every year, on any system. The `strftime` of
glibc writes year 1 as `1` and that of macOS as `0001`."""

from __future__ import annotations

import re
from datetime import date

from boe_agent.domain.period import Period


def test_a_year_under_four_digits_is_zero_padded():
    assert Period(date(1, 1, 1), date(1, 2, 1)).months() == ["0001-01", "0001-02"]
    assert Period(date(999, 12, 1), date(1000, 1, 1)).months() == ["0999-12", "1000-01"]


def test_every_month_has_the_shape_read_period_accepts():
    months = Period(date(1, 1, 1), date(9998, 12, 1)).months()
    assert len(months) == 119_976
    assert all(re.fullmatch(r"[0-9]{4}-(?:0[1-9]|1[0-2])", m) for m in months)
