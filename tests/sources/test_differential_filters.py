"""Differential tests of the BDNS filters against the live API, marked `network`.

BDNS drops a parameter it does not recognise and answers 200 with the whole table, so only this notices a filter that
stopped filtering. No absolute figure is asserted, only relations. See docs/sources/bdns.md."""

import time

import pytest

from boe_agent.sources.bdns import (
    count_grants,
    count_large_beneficiaries,
    taxonomy_url,
)
from boe_agent.network.client import Client, InvalidResponse

#: One settled day and not a year: a count filtered by purpose over 2025 timed out five times in a row.
#: On this day the unfiltered total was 26.143 and `finalidad=12` gave 447 (2026-09-12).
DAY = "15/07/2025"

#: Widens the window at the `fechaHasta` end.
NEXT_DAY = "16/07/2025"

#: Widens it at the `fechaDesde` end: if `fechaDesde` died, both windows would mean "everything up to DAY".
#: That day has records of its own, so the assertion cannot pass on an empty day.
PREVIOUS_DAY = "14/07/2025"


@pytest.mark.network
def test_purpose_and_date_window_really_filter():
    """An unknown `finalidad` gives 0, a real one less than the day, and each end of the date window moves the count.

    No call is wrapped in `try`: a failed count is never a zero."""
    with Client(retries=3, timeout=60.0) as client:
        base = count_grants(client, fechaDesde=DAY, fechaHasta=DAY)
        unknown = count_grants(
            client, ZZZbogus=1, fechaDesde=DAY, fechaHasta=DAY
        )
        bogus = count_grants(
            client, finalidad=999, fechaDesde=DAY, fechaHasta=DAY
        )
        real = count_grants(
            client, finalidad=12, fechaDesde=DAY, fechaHasta=DAY
        )
        two_days = count_grants(
            client, fechaDesde=DAY, fechaHasta=NEXT_DAY
        )
        two_days_ago = count_grants(
            client, fechaDesde=PREVIOUS_DAY, fechaHasta=DAY
        )

    print(f"\nbase (no filter, {DAY}) = {base}")
    print(f"ZZZbogus=1 (a parameter BDNS does not know) = {unknown}")
    print(f"finalidad=999 (does not exist) = {bogus}")
    print(f"finalidad=12 (real) = {real}")
    print(f"{DAY}..{NEXT_DAY} (two days, fechaHasta widened) = {two_days}")
    print(f"{PREVIOUS_DAY}..{DAY} (two days, fechaDesde widened) = {two_days_ago}")

    # The relations below would pass with floats too.
    assert isinstance(base, int), f"the count is not an integer: {base!r}"
    assert unknown == base, (
        "a parameter BDNS does not know must return the unfiltered base: otherwise the API changed its main "
        "failure mode and the whole differential test has to be redone"
    )
    assert bogus == 0, "a purpose id that does not exist must give 0, not the unfiltered base"
    assert real > 0, "finalidad=12 is a real id, there must be grants that day"
    assert real < base, "a real filter must reduce the count"
    assert two_days > base, "two days must count more than one, or fechaHasta is not filtering"
    assert two_days_ago > base, "two days must count more than one, or fechaDesde is not filtering"


@pytest.mark.network
def test_an_invalid_vpd_returns_no_usable_response():
    """`vpd` selects no content, yet `vpd=ZZZ` answers 204 with no body.

    If it began to be ignored instead, the stored `source_url` could no longer say which vertical was asked for. The
    status is not asserted: any failure to deliver data counts. `retries=1` because the failure is deterministic."""
    with Client(retries=1) as client:
        for name in ("purposes", "instruments", "beneficiary_types"):
            url = taxonomy_url(name)
            with pytest.raises(InvalidResponse):
                client.get_json(url, params={"vpd": "ZZZ"})


#: A large organisation present in every measured year of `grandesbeneficiarios`: the Spanish Red Cross.
LARGE_NIF = "Q2866001G"

#: Same length and shape and nobody's NIF: a real filter returns 0 and an ignored one the whole table.
BOGUS_NIF = "ZZZZZZZZZ"

#: Seconds between requests, to a public service.
PAUSE = 1.0


@pytest.mark.network
def test_large_beneficiary_filters_do_what_they_seem_to_do():
    """In `grandesbeneficiarios`, `nifCif` filters and `ejercicio` does not, although it is a field of every row.

    The reconciliation pages the whole aggregate for that reason. `ejercicio=1999` has no row, which rules out
    "it filters and 2025 is nearly everything". The misspelled name measures the unfiltered table."""
    with Client(retries=3, timeout=60.0) as client:
        base = count_large_beneficiaries(client)
        time.sleep(PAUSE)
        real_year = count_large_beneficiaries(client, ejercicio=2025)
        time.sleep(PAUSE)
        nonexistent_year = count_large_beneficiaries(client, ejercicio=1999)
        time.sleep(PAUSE)
        real_nif = count_large_beneficiaries(client, nifCif=LARGE_NIF)
        time.sleep(PAUSE)
        bogus_nif = count_large_beneficiaries(client, nifCif=BOGUS_NIF)
        time.sleep(PAUSE)
        misspelled_name = count_large_beneficiaries(client, ZZZnifCif=LARGE_NIF)

    print(f"\nbase (no filter) = {base}")
    print(f"ejercicio=2025 = {real_year}")
    print(f"ejercicio=1999 (no row at all) = {nonexistent_year}")
    print(f"nifCif={LARGE_NIF} = {real_nif}")
    print(f"nifCif={BOGUS_NIF} (bogus) = {bogus_nif}")
    print(f"ZZZnifCif={LARGE_NIF} (misspelled name) = {misspelled_name}")

    assert base > 0, "the aggregate is never legitimately empty"
    assert bogus_nif == 0, "a nifCif that is nobody's must give 0, not the whole table"
    assert 0 < real_nif < base, "a real nifCif must reduce the count"
    assert misspelled_name == base, (
        "a misspelled parameter name must return the unfiltered table: otherwise the API changed its main failure "
        "mode and the whole differential test has to be redone"
    )
    assert real_year == base, (
        "`ejercicio` does not filter grandesbeneficiarios. If this fails the source has started to filter by year and "
        "`commands/reconcile.py::reconcile_fiscal_year`, which pages everything and splits in Python, can be simplified"
    )
    assert nonexistent_year == base, "`ejercicio=1999` has no row: a filter would give 0"
