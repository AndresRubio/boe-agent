"""The alerts of a pipeline run: their stable keys, which are new and the text of `alert.txt`.

Not an entry point, and pure: `commands/pipeline.py` reads the database and passes the rows in.

A quarantine cause is new when its `OpenCause.is_new` says so; any other key, when the previous
run that was not refused did not have it. A key never carries a person's data or the message of an
exception: it names a day, an error class, a quarantine cause, the NIF of a public body or a
grantor's levels.
"""

import hashlib
import re
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass

from boe_agent.commands import queue
from boe_agent.commands.run_sources_state import BDNS, BOE, BY_NAME
from boe_agent.db import queue as db_queue
from boe_agent.db import contracts, runs, quarantine
from boe_agent.db.entities import BodyWithoutKind

#: The longest `alert.txt`: it has to fit in a system notification.
ALERT_LENGTH = 400

#: Consecutive runs stopped on the same day that make a repeated stop, this one included.
RUNS_FOR_REPEATED_STOP = 3

#: Days closed with the same error class that make serial failures.
MIN_SERIAL_FAILURES = 2

#: A BDNS quarantine `detail` that is a field name and can go into a key as it is.
_DETAIL_THAT_IS_A_FIELD = re.compile(r"[A-Za-z_][A-Za-z0-9_.]{0,59}")

#: Five digits in a row: a `detail` shaped like a field can then be an identifier, such as the
#: NIE `X1234567L`, and goes as a fingerprint.
_IDENTIFIER_DIGITS = re.compile(r"[0-9]{5}")

#: Characters of the fingerprint of a `detail` that is not a field.
FINGERPRINT_LENGTH = 8


@dataclass(frozen=True)
class Alert:
    """One matter for the owner, by its stable key, and whether it is new."""

    key: str
    new: bool


def key_detail(detail: str) -> str:
    """`detail` if it is a field name without five digits in a row, or a fingerprint of it.

    Some details carry a value or a PostgreSQL message. The fingerprint is stable, so the same
    detail keeps the same key and is not new again."""
    if (_DETAIL_THAT_IS_A_FIELD.fullmatch(detail)
        and not _IDENTIFIER_DIGITS.search(detail)):
        return detail
    return hashlib.sha256(detail.encode("utf-8")).hexdigest()[:FINGERPRINT_LENGTH]


def bdns_quarantines(causes: Iterable[quarantine.OpenCause]) -> dict[str, bool]:
    """`quarantine:bdns:<invariant>:<detail>` of each open cause, with its `is_new`."""
    return {
        f"quarantine:bdns:{c.invariant}:{key_detail(c.detail)}": c.is_new
        for c in causes
    }


def boe_quarantines(causes: Iterable[contracts.OpenCause]) -> dict[str, bool]:
    """`quarantine:boe:<invariant>` of each open cause, with its `is_new`.

    No `detail`: a BOE notice's is a sentence that can carry a NIF."""
    return {f"quarantine:boe:{c.invariant}": c.is_new for c in causes}


def inconsistent_buyers(inconsistent: Iterable[tuple[str, tuple[str, ...]]]) -> set[str]:
    """`inconsistent_buyer:<nif>` of each buyer in `BuyersResult.inconsistent`."""
    return {f"{BOE.inconsistent_prefix}{nif}" for nif, _codes in inconsistent}


def inconsistent_grantors(inconsistent: Iterable[tuple[str, tuple[str, ...]]]) -> set[str]:
    """`inconsistent_grantor:<levels>` of each grantor in `GrantorsResult.inconsistent`."""
    return {f"{BDNS.inconsistent_prefix}{levels}" for levels, _codes in inconsistent}


def previous_inconsistent(source: str, previous: Iterable[str]) -> set[str]:
    """The inconsistency keys of `source` among `previous`, for a run whose recomputation
    of that dimension did not run."""
    prefix = BY_NAME[source].inconsistent_prefix
    return {key for key in previous if key.startswith(prefix)}


def unclassified_q(bodies: Iterable[BodyWithoutKind], outside: frozenset[str]) -> set[str]:
    """`unclassified_q:<nif>` of each `Q` body with no kind that is not in `outside`.

    Those in `outside` (`entity_kind.outside_bodies()`) were looked at and left out on purpose."""
    return {f"unclassified_q:{o.nif}" for o in bodies if o.nif not in outside}


def dead_letter(source: str, rows: Iterable[db_queue.OpenRow]) -> set[str]:
    """`dead_letter:<source>:<day_window>` of each row in `dead_letter`."""
    return {
        f"dead_letter:{source}:{row.day_window}"
        for row in rows
        if row.state == db_queue.STATE_DEAD_LETTER
    }


def repeated_stop(source: str, stopped_day: str | None,
                  previous: Sequence[str | None]) -> set[str]:
    """`repeated_stop:<source>:<day>` if this run and the two previous rows of the source
    (`previous`, newest first) stopped on `stopped_day`."""
    prior = RUNS_FOR_REPEATED_STOP - 1
    if stopped_day is None or len(previous) < prior:
        return set()
    if all(day == stopped_day for day in previous[:prior]):
        return {f"repeated_stop:{source}:{stopped_day}"}
    return set()


def serial_failures(source: str, errors: Iterable[str | None]) -> set[str]:
    """`serial_failures:<source>:<class>` of each error class that closed at least
    `MIN_SERIAL_FAILURES` days in this run. `errors` are those days' `last_error`."""
    classes = Counter(queue.error_class(error) for error in errors)
    return {
        f"serial_failures:{source}:{name}"
        for name, days in classes.items()
        if name and days >= MIN_SERIAL_FAILURES
    }


def unprojected(source: str, days: Iterable[str]) -> set[str]:
    """`unprojected:<source>:<day>` of each day the run leaves unprojected."""
    return {f"unprojected:{source}:{day}" for day in days}


def hard_stop(source: str, error_class: str) -> str:
    """`hard_stop:<source>:<class>`."""
    return f"hard_stop:{source}:{error_class}"


def failed_step(source: str, step: str, error_class: str) -> str:
    """`failed_step:<source>:<step>:<class>`."""
    return f"failed_step:{source}:{step}:{error_class}"


def shrunk(ledger: str) -> str:
    """`shrunk:<ledger>`: the ledger has fewer current rows than its closures explain."""
    return f"shrunk:{ledger}"


def taxonomies(error_class: str) -> str:
    """`taxonomies:<class>`: the weekly load of the taxonomies failed."""
    return f"taxonomies:{error_class}"


def copy(error_class: str) -> str:
    """`backup:<class>`: the backup of 5433 failed and the run wrote nothing but its row."""
    return f"backup:{error_class}"


def repair(error_class: str) -> str:
    """`repair:<class>`: undoing a half-made change of the local copy failed."""
    return f"repair:{error_class}"


def local_copy_stopped() -> str:
    """`local_copy_stopped`: nothing accepted a TCP connection where the local copy (5434) is.

    It is an alert because a mistyped DSN looks the same as a copy the owner stopped, and the
    copy would then never refresh. New only when the previous run did not have it."""
    return "local_copy_stopped"


def publication(destination: str, error_class: str) -> str:
    """`publish:<destination>:<class>`: publishing to `dump` or `local_copy` failed."""
    return f"publish:{destination}:{error_class}"


def with_new(alerts: Iterable[Alert], keys: Iterable[str]) -> tuple[Alert, ...]:
    """`alerts` plus each of `keys` as new, sorted by key.

    For the failures of the local copy and the dump: the run exits 1 every day they repeat, and
    a silent alert would hide that the demo is still not published."""
    everything = {alert.key: alert.new for alert in alerts}
    everything.update(dict.fromkeys(keys, True))
    return tuple(Alert(key, everything[key]) for key in sorted(everything))


def compose(quarantines: Mapping[str, bool], others: Iterable[str],
            previous: frozenset[str]) -> tuple[Alert, ...]:
    """The run's alerts, sorted by key. A quarantine is new as `quarantines` says; one of
    `others`, if it is not in `previous`."""
    alerts = dict(quarantines)
    for key in others:
        alerts[key] = key not in previous
    return tuple(Alert(key, alerts[key]) for key in sorted(alerts))


def text(run_id: int | None, result: str, alerts: Sequence[Alert]) -> str:
    """The text of `alert.txt`: empty for an `up_to_date` run with nothing new, or else at most
    `ALERT_LENGTH` characters with the run, its result and the new keys that fit.

    Only the new ones: a notification that repeats yesterday's stops being read."""
    new = [a.key for a in alerts if a.new]
    if result == runs.UP_TO_DATE and not new:
        return ""
    number = "with no row" if run_id is None else str(run_id)
    count = "1 new alert" if len(new) == 1 else f"{len(new)} new alerts"
    head = f"boe-agent: run {number} {result}; {count}"
    if not new:
        return f"{head}."
    full = f"{head}: {', '.join(new)}."
    if len(full) <= ALERT_LENGTH:
        return full
    for shown in range(len(new) - 1, 0, -1):
        shortened = f"{head}: {', '.join(new[:shown])} and {len(new) - shown} more."
        if len(shortened) <= ALERT_LENGTH:
            return shortened
    return f"{head}; the list is in the run's report."


def unfinished_text(reason: str) -> str:
    """The text of `alert.txt` for a run that did not finish, so the wrapper does not post the
    previous run's alert. It does not say whether the row was written: that depends on where the
    exception happened."""
    return (
        f"boe-agent: a run did not finish, it ended with {reason}; the runs table says whether "
        f"it wrote its row, and the log says where."
    )
