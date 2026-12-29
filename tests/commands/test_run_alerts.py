"""A run's alerts (`commands/run_alerts.py`): their keys, which are new and the text of
`alert.txt`. No database: the rows are built here with the types the `db/` readers return."""

import re
from datetime import datetime, timezone
from decimal import Decimal

import pytest

from boe_agent.commands import run_alerts as alerts
from boe_agent.commands.run_alerts import Alert
from boe_agent.db import contracts, quarantine
from boe_agent.db.queue import OpenRow
from boe_agent.db.entities import BodyWithoutKind
from boe_agent.domain.entity_kind import outside_bodies

INSTANT = datetime(2026, 11, 13, 7, 0, tzinfo=timezone.utc)


def _row(day_window: str, state: str, last_error: str | None = None) -> OpenRow:
    return OpenRow(day_window, state, 1, last_error, INSTANT, False)


def _public_body(nif: str) -> BodyWithoutKind:
    return BodyWithoutKind(nif, "ORGANISMO DE PRUEBA (SINTETICO)", "2025-03", Decimal("2000000"))


# --- The keys ----------------------------------------------------------------


def test_quarantines_carry_their_new_mark_and_boe_carries_no_detail():
    bdns = alerts.bdns_quarantines([
        quarantine.OpenCause("unknown_instrument", "instrumento", 3, INSTANT, True),
        quarantine.OpenCause("value_out_of_range", "importe", 1, INSTANT, False),
    ])
    boe = alerts.boe_quarantines([contracts.OpenCause("no_awardees", 2, INSTANT, True)])

    assert bdns == {
        "quarantine:bdns:unknown_instrument:instrumento": True,
        "quarantine:bdns:value_out_of_range:importe": False,
    }
    assert boe == {"quarantine:boe:no_awardees": True}


def test_a_detail_that_is_not_a_field_goes_as_a_fingerprint():
    """A rejection by the store puts PostgreSQL's message in `detail`."""
    detail = 'duplicate key value violates unique constraint "grants_pkey" marker-777'
    cause = quarantine.OpenCause("store_rejection", detail, 1, INSTANT, True)

    [key] = alerts.bdns_quarantines([cause])
    [another] = alerts.bdns_quarantines([cause._replace(open_rows=4)])

    assert "marker-777" not in key and " " not in key
    assert key == another
    assert key.startswith("quarantine:bdns:store_rejection:")
    assert len(key.rsplit(":", 1)[1]) == alerts.FINGERPRINT_LENGTH
    assert alerts.key_detail("fechaConcesion") == "fechaConcesion"
    assert alerts.key_detail("person_id is 5") != "person_id is 5"


@pytest.mark.parametrize("detail", [
    "_internal",                # starts with an underscore
    "beneficiario.nif",         # has a dot
    "c" * 60,                   # sixty characters, the maximum
    "anualidad2024",            # four digits in a row are not an identifier
])
def test_a_field_goes_as_is(detail):
    assert alerts.key_detail(detail) == detail


@pytest.mark.parametrize("detail", [
    "2024anualidad",            # starts with a digit
    "c" * 61,                   # one more than the maximum
    "X1234567L",                # a NIE, shaped like a field
    "field12345",               # five digits in a row
])
def test_what_is_not_a_field_goes_as_a_fingerprint(detail):
    fingerprint = alerts.key_detail(detail)
    assert fingerprint != detail
    assert len(fingerprint) == alerts.FINGERPRINT_LENGTH


def test_incoherent_by_nif_and_by_levels():
    assert alerts.inconsistent_buyers([("S2800001A", ("E1", "L2"))]) == {
        "inconsistent_buyer:S2800001A"
    }
    assert alerts.inconsistent_grantors([("ESTADO / MINISTERIO / (ausente)", ("E1", "E2"))]) == {
        "inconsistent_grantor:ESTADO / MINISTERIO / (ausente)"
    }


def test_the_previous_runs_incoherent_ones_by_source():
    previous = frozenset({
        "inconsistent_buyer:S2800001A", "inconsistent_grantor:A / B / C",
        "dead_letter:boe:2026-11-01",
    })
    assert alerts.previous_inconsistent("boe", previous) == {"inconsistent_buyer:S2800001A"}
    assert alerts.previous_inconsistent("bdns", previous) == {"inconsistent_grantor:A / B / C"}


def test_a_q_from_the_outside_list_is_not_a_warning():
    outside = outside_bodies()
    set_aside = sorted(outside)[0]

    keys = alerts.unclassified_q([_public_body(set_aside), _public_body("Q2826004J")], outside)

    assert keys == {"unclassified_q:Q2826004J"}


def test_dead_letter_only_from_dead_rows():
    rows = [
        _row("2026-11-01", "dead_letter", "KeyError: x"),
        _row("2026-11-02", "failed", "ConnectError: "),
        _row("2026-11-03", "pending"),
    ]
    assert alerts.dead_letter("bdns", rows) == {"dead_letter:bdns:2026-11-01"}


def test_repeated_stop_needs_this_one_and_the_previous_two_on_the_same_day():
    day = "2026-11-10"
    assert alerts.repeated_stop("bdns", day, [day, day]) == {f"repeated_stop:bdns:{day}"}
    assert alerts.repeated_stop("bdns", day, [day, day, "2026-11-01"]) == {
        f"repeated_stop:bdns:{day}"
    }
    assert alerts.repeated_stop("bdns", day, [day]) == set()
    assert alerts.repeated_stop("bdns", day, [day, None]) == set()
    assert alerts.repeated_stop("bdns", day, ["2026-11-09", day]) == set()
    assert alerts.repeated_stop("bdns", None, [None, None]) == set()


def test_serial_failures_from_two_days_of_the_same_class():
    errors = ["ConnectError: ", "ConnectError: other", "KeyError: 'x'", None]

    assert alerts.serial_failures("bdns", errors) == {"serial_failures:bdns:ConnectError"}
    assert alerts.serial_failures("boe", ["ReadTimeout: a"]) == set()
    assert alerts.serial_failures("boe", [None, None]) == set()


def test_serial_psycopg_failures_go_by_class_without_the_sqlstate():
    errors = ["CheckViolation (sqlstate 23514)", "CheckViolation (sqlstate 23514)"]
    assert alerts.serial_failures("bdns", errors) == {"serial_failures:bdns:CheckViolation"}


def test_the_keys_of_a_step():
    assert alerts.unprojected("boe", ["2026-11-12"]) == {"unprojected:boe:2026-11-12"}
    assert alerts.hard_stop("bdns", "NaturalPersonInL1") == "hard_stop:bdns:NaturalPersonInL1"
    assert alerts.failed_step("bdns", "entities", "KeyError") == (
        "failed_step:bdns:entities:KeyError"
    )
    assert alerts.shrunk("grants") == "shrunk:grants"
    assert alerts.taxonomies("WAFBlock") == "taxonomies:WAFBlock"
    assert alerts.copy("UnreadableDump") == "backup:UnreadableDump"
    assert alerts.repair("OperationalError") == "repair:OperationalError"
    assert alerts.publication("local_copy", "DifferentCopy") == (
        "publish:local_copy:DifferentCopy"
    )


# --- Which are new -----------------------------------------------------------


def test_with_new_ones_it_marks_their_keys_new_even_if_already_there():
    """The demo's failures are new every day they repeat; the rest keep their mark."""
    prior = (Alert("repair:OperationalError", False), Alert("dead_letter:bdns:2026-10-03", False))

    together = alerts.with_new(prior, ["repair:OperationalError", "publish:dump:X"])

    assert together == (
        Alert("dead_letter:bdns:2026-10-03", False),
        Alert("publish:dump:X", True),
        Alert("repair:OperationalError", True),
    )


def test_quarantine_is_new_by_its_mark_and_the_others_by_the_previous_run():
    composed = alerts.compose(
        {"quarantine:bdns:a:b": True, "quarantine:boe:c": False},
        ["unprojected:bdns:2026-11-12", "dead_letter:boe:2026-11-01"],
        frozenset({"quarantine:bdns:a:b", "dead_letter:boe:2026-11-01"}),
    )

    assert composed == (
        Alert("dead_letter:boe:2026-11-01", False),
        Alert("quarantine:bdns:a:b", True),
        Alert("quarantine:boe:c", False),
        Alert("unprojected:bdns:2026-11-12", True),
    )


# --- The text of alert.txt ---------------------------------------------------


def test_up_to_date_with_nothing_new_leaves_the_warning_empty():
    assert alerts.text(7, "up_to_date", (Alert("dead_letter:bdns:2026-11-01", False),)) == ""


def test_up_to_date_with_something_new_warns():
    text = alerts.text(7, "up_to_date", (Alert("unclassified_q:Q2826004J", True),))
    assert text == "boe-agent: run 7 up_to_date; 1 new alert: unclassified_q:Q2826004J."


def test_a_run_not_left_up_to_date_warns_even_with_nothing_new():
    assert alerts.text(8, "incomplete", (Alert("x", False),)) == (
        "boe-agent: run 8 incomplete; 0 new alerts."
    )
    assert alerts.text(None, "refused", ()) == (
        "boe-agent: run with no row refused; 0 new alerts."
    )


def test_the_warning_stays_under_400_chars_and_says_how_many_are_left():
    new = tuple(Alert(f"unprojected:bdns:2026-{m:02d}-{d:02d}", True)
                for m in range(1, 4) for d in range(1, 29))

    text = alerts.text(9, "incomplete", new)

    assert len(text) <= alerts.ALERT_LENGTH
    assert text.startswith("boe-agent: run 9 incomplete; 84 new alerts: ")
    shown = text.split("new alerts: ", 1)[1].split(" and ")[0].split(", ")
    assert text.endswith(f" and {84 - len(shown)} more.")
    assert shown == [a.key for a in new[: len(shown)]]


def test_the_warning_of_an_unfinished_run_does_not_say_whether_it_has_a_row():
    """It does not know whether `register` committed: it gives no run number and points at the
    table."""
    text = alerts.unfinished_text("CheckViolation (sqlstate 23514)")
    assert text.startswith("boe-agent: a run did not finish, it ended with CheckViolation")
    assert "no row" not in text
    assert re.search(r"run \d", text) is None
    assert "the runs table says whether it wrote its row" in text
    assert len(text) <= alerts.ALERT_LENGTH


def test_a_key_that_does_not_fit_refers_to_the_report():
    long_alert = Alert("inconsistent_grantor:" + "N" * 500, True)

    text = alerts.text(9, "failed", (long_alert,))

    assert text == "boe-agent: run 9 failed; 1 new alert; the list is in the run's report."
