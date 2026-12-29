"""Projects the BOE notices in L0 (`l0_documents`) onto `contracts` in L1, with no network.

- No function takes a `Client`, and importing this does not load `httpx`.
- A formalization gives contracts, a tender gives nothing, and what awards but
  cannot be understood goes to quarantine, a notice with a refused lot included.
- Every guard counts formalizations, not notices.
- An empty window is an error unless the source says why (`SourceEmptiedWindow`).
- Each window commits on its own, and projecting again is idempotent.
- One current contract per notice, lot and awardee.
"""

from __future__ import annotations

import logging
import sys
from collections.abc import Callable
from datetime import date
from typing import NamedTuple, NoReturn

from boe_agent.commands.arguments import read_day, read_range

# A private helper of `project`, imported so the rule that keeps a failure message
# out of an event has one copy.
from boe_agent.commands.project import _event_fields
from boe_agent.db import contracts as db_contracts
from boe_agent.db import verbatim_documents as docs
from boe_agent.db import boe_observations
from boe_agent.db.writing import open_for_writing
from boe_agent.domain.calendar import range_days, describe
from boe_agent.domain.errors import IngestError
from boe_agent.parsing import notices
from boe_agent.parsing.grants import NaturalPersonInL1

#: The `projection.*` events with `source` boe. `projection.empty` is a day the
#: BOE left empty, which is not a failure.
log = logging.getLogger("boe_agent.commands.project_boe")  # not `__name__`: under `python -m` it is `__main__`

#: Cap on the failure message kept in the summary.
ERROR_LENGTH = 400

#: Share of the formalizations read by a range that stops the run. A chosen value:
#: the measured corpus admits a real rate of up to 9.81 %, so this guard reports
#: and does not certify.
BOE_RANGE_QUARANTINE_THRESHOLD = 0.25

#: A range of one window is already judged by the day guard, and the weakest day
#: holds one notice. Known gap: 31 one-day runs never reach the quota.
MIN_WINDOWS_TO_JUDGE_RANGE = 2

#: Below this the only rate above 25 % is 1 of 1, a whole day that the day guard
#: already stops. It is not statistical significance.
MIN_FORMALIZATIONS_TO_JUDGE_RANGE = 2

#: Population of the day guard, printed in the message: tenders award nothing and
#: cannot be quarantined.
DAY_QUARANTINE_POPULATION = "formalizations that L0 held for the window"

#: Population of the range quota: only the windows that were projected, so it
#: carries how many they are.
BOE_RANGE_QUARANTINE_POPULATION = (
    "formalizations that L0 held for the {day_windows} window(s) of the range "
    "that were projected"
)


#: Quarantine invariant of a notice with a lot the database refuses. The parser
#: sets the other three values that the constraint from `0028` allows.
INVARIANT_INCOHERENT_CONTRACT = "inconsistent_contract"

#: A repeated awardee key in a lot takes the invariant the parser uses when it
#: cannot say who the awardees are.
INVARIANT_DUPLICATE_KEY = "no_awardees"


class WindowWithoutDocuments(IngestError):
    """L0 has nothing for the day and the source has not said why. Fetch it first."""


#: The `boe_observations` outcomes that explain a day with no notices. The others
#: say there were notices, or that nothing could be found out.
SOURCE_EMPTY_OUTCOMES = {
    boe_observations.OUTCOME_NO_EDITION: "the BOE published no summary that day",
    boe_observations.OUTCOME_NO_5A: "that day's summary has no section 5A",
}


class SourceEmptiedWindow(Exception):
    """L0 has no notice of that day and the last BOE observation says why.

    An exception, not a `Result` of zeros, so it is never counted as a projected
    window. Not an `IngestError`, so it is never counted as a failure.
    """

    def __init__(self, day_window: str, outcome: str) -> None:
        super().__init__(
            f"{day_window}: 0 notices in L0 and the last BOE observation is {outcome}"
            f" ({SOURCE_EMPTY_OUTCOMES[outcome]})"
        )
        self.day_window = day_window
        self.outcome = outcome


class RangeStop(IngestError):
    """Common base of the two guards that stop the run.

    Neither undoes anything: what was committed stays, with its quarantine.
    `projected`, `with_failure` and `not_attempted` say where to resume, and
    `partials` counts the quarantined notices that had lots written.
    """

    #: A run stopped halfway and a range attempted whole need different things from
    #: the operator, so each subclass words both captions.
    PARTIAL_CAPTION = "PARTIAL summary (the run stopped, the range is NOT complete)"
    WHOLE_CAPTION = "COMPLETE summary BUT DIRTY (the whole range was attempted)"

    def __init__(
        self,
        message: str,
        *,
        formalizations: int,
        quarantined: int,
        partials: int = 0,
        projected: tuple[str, ...],
        not_attempted: tuple[str, ...],
        with_failure: tuple[str, ...],
    ) -> None:
        super().__init__(message)
        self.formalizations = formalizations
        self.quarantined = quarantined
        #: The subset of `quarantined` with some lot written or already current.
        self.partials = partials
        self.projected = projected
        self.not_attempted = not_attempted
        self.with_failure = with_failure
        #: Derived, not passed in, so the two cannot disagree.
        self.whole_range_attempted: bool = not not_attempted
        #: `None` when the guard is called on its own. Without a default the exit
        #: path of a stopped run raises `AttributeError`.
        self.summary: dict | None = None

    def caption(self) -> str:
        """The summary's caption for this outcome."""
        return self.WHOLE_CAPTION if self.whole_range_attempted else self.PARTIAL_CAPTION


class WholeDayQuarantined(RangeStop):
    """Every formalization of a day was quarantined whole: the run stops.

    Partial notices do not count, or one refused lot would stop a year; the range
    share measures that loss. No minimum denominator, since a day can hold a single
    formalization. The range share cannot replace this: one lost day among thirty
    clean days of 15 is 15 of 450 = 3.33 %.
    """

    PARTIAL_CAPTION = (
        "PARTIAL summary (the run stopped on a whole day in quarantine, "
        "the range is NOT complete)"
    )
    WHOLE_CAPTION = (
        "COMPLETE summary BUT WITH A WHOLE DAY IN QUARANTINE (the whole range "
        "was attempted; the day that went whole is the last one)"
    )


class RangeQuarantineShareExceeded(RangeStop):
    """The range quarantined more than `BOE_RANGE_QUARANTINE_THRESHOLD`: the run stops.

    `WholeDayQuarantined` judges each day alone, so a month losing half of every
    day passes it.
    """

    PARTIAL_CAPTION = (
        "PARTIAL summary (the run stopped on the range quota, the range is "
        "NOT complete)"
    )
    WHOLE_CAPTION = (
        "COMPLETE summary BUT ABOVE THE QUOTA (the whole range was attempted; "
        "it did not stop halfway, but it is not clean)"
    )


#: `NaturalPersonInL1` aborts and is never quarantined: a quarantine row is still
#: persistence, which the owner forbids. No BOE path raises it today.
_UNRECORDED_BUGS = (NaturalPersonInL1,)

#: The two run stops end the run, they do not describe a day. A tuple holds them,
#: not the position of an `except`.
_UNRECORDED_RUN_STOPS = (RangeStop,)

#: What a window raises that takes the whole run down.
_NOT_RECORDED = _UNRECORDED_BUGS + _UNRECORDED_RUN_STOPS

#: What is recorded as a window failure. An allow list, so a new `IngestError`
#: aborts by default. `InconsistentContract` never leaves a window: `project_window`
#: quarantines its notice.
_WINDOW_FAILURES = (WindowWithoutDocuments,)


class Result(NamedTuple):
    """What projecting a window did.

    `resolved` and `withdrawn` stand alone. `reopened` and `partials` are subsets
    of `quarantined`, `reparsed` and `unchanged` of `contracts`, and `replaced` of
    `withdrawn`.
    """

    day_window: str
    documents: int
    formalizations: int
    without_award: int
    contracts: int
    unchanged: int
    quarantined: int
    resolved: int = 0
    reopened: int = 0
    partials: int = 0
    reparsed: int = 0
    withdrawn: int = 0
    replaced: int = 0


def _duplicate_keys(keys: list[tuple[str | None, str]]) -> list[tuple[str | None, str]]:
    """The `(lot, key)` pairs that appear more than once, in order of first repeat.

    Two rows with one key in a lot would close each other on every run.
    """
    seen: set[tuple[str | None, str]] = set()
    repeated: list[tuple[str | None, str]] = []
    for pair in keys:
        if pair in seen and pair not in repeated:
            repeated.append(pair)
        seen.add(pair)
    return repeated


def _count_reopened(outcome: str) -> int:
    """1 if `outcome` says a resolved row broke again, 0 for the other two known ones.

    An unknown value raises `AssertionError`, as in `project._count_reopened`.
    """
    if outcome == db_contracts.QUARANTINE_REOPENED:
        return 1
    if outcome in db_contracts.QUARANTINE_OUTCOMES:
        return 0
    raise AssertionError(
        f"db/contracts.py::put_in_quarantine returned an outcome this module "
        f"does not know how to handle: {outcome!r}. The known ones are "
        f"{sorted(db_contracts.QUARANTINE_OUTCOMES)}"
    )


def project_window(conn, day_window: str) -> Result:
    """Project every notice of a fetched window onto L1.

    Commits per contract and per quarantine row (`db/contracts.py`), and projecting
    again writes nothing. A refused lot sends the notice to quarantine once and
    the other lots are written. Only a notice mode that says it awards nothing
    closes rows: a missing, empty, unknown or `Otros` mode closes nothing.
    """
    rows = docs.notices_of(conn, day_window)
    if not rows:
        _why_empty(conn, day_window)

    # Read before touching anything, so closing quarantine costs no UPDATE per
    # notice written and an unchanged day still issues no write.
    pending_at_start = {
        document_id for document_id, _, _ in db_contracts.quarantine_pending(conn, day_window)
    }

    formalizations = without_award = written = unchanged = quarantined = 0
    resolved = reopened = partials = reparsed = withdrawn = replaced = 0
    for document_id, content, source_url, fetched_at in rows:
        try:
            output = notices.parse(content, document_id)
        except notices.NotAFormalization as signal:
            without_award += 1
            if not signal.says_no_award:
                # No mode, an empty one, `Otros` or an unknown one does not say
                # the notice awards nothing, and closing on it would treat
                # silence as a statement.
                continue
            # Today's reading says the notice awards nothing (new bytes or a
            # better parser), so what is current closes. It reads before writing,
            # so a tender with no contracts sends nothing.
            withdrawn += len(db_contracts.close_absent(conn, document_id, []))
            # A pending row said this formalization was not understood, and there
            # is no formalization now.
            if document_id in pending_at_start:
                resolved += db_contracts.mark_quarantine_resolved(
                    conn, day_window=day_window, document_id=document_id
                )
            continue

        formalizations += 1
        if isinstance(output, notices.QuarantinedContract):
            outcome = db_contracts.put_in_quarantine(
                conn, output, source=docs.SOURCE_BOE,
                endpoint=docs.NOTICE_ENDPOINT, day_window=day_window,
                fetched_at=fetched_at,
            )
            # All three outcomes mean a pending row exists, so all three count.
            quarantined += 1
            reopened += _count_reopened(outcome)
            continue

        keys = db_contracts.keys(conn, output)
        repeated = _duplicate_keys(keys)
        if repeated:
            # Nothing written or closed: with two rows of one key there is no
            # telling which is right.
            outcome = db_contracts.put_in_quarantine(
                conn,
                notices.QuarantinedContract(
                    document_id, INVARIANT_DUPLICATE_KEY,
                    "; ".join(
                        f"lot {lot or 'with no number'}: repeated awardee "
                        f"key {key!r}"
                        for lot, key in repeated
                    ),
                    None,
                ),
                source=docs.SOURCE_BOE, endpoint=docs.NOTICE_ENDPOINT,
                day_window=day_window, fetched_at=fetched_at,
            )
            quarantined += 1
            reopened += _count_reopened(outcome)
            continue

        rejected: list[db_contracts.InconsistentContract] = []
        lots_with_new_key: set[str | None] = set()
        # Lots of this notice written or already current: `written` spans the
        # whole window and cannot tell whether the notice is partial.
        notice_lots_written = 0
        for contract in output:
            try:
                state = db_contracts.save_contract(
                    conn, contract, source_url=source_url, fetched_at=fetched_at
                )
            except db_contracts.InconsistentContract as exc:
                # `save_contract` rolled that lot back; the others still commit.
                rejected.append(exc)
                continue
            written += 1
            notice_lots_written += 1
            if state == db_contracts.CONTRACT_UNCHANGED:
                unchanged += 1
            elif state == db_contracts.CONTRACT_REPARSED:
                reparsed += 1
            elif state == db_contracts.CONTRACT_NEW:
                lots_with_new_key.add(contract.lot)

        # With refused lots too: a refusal leaves only its own lot untouched.
        closed_entries = db_contracts.close_absent(
            conn, document_id, keys,
            rejected_lots=[exc.lot for exc in rejected],
        )
        withdrawn += len(closed_entries)
        replaced += sum(1 for lot, _ in closed_entries if lot in lots_with_new_key)

        if rejected:
            # One row per notice, however many lots: the BOE quarantine is per
            # document. `partial` is `None` because L1 already holds what was saved.
            outcome = db_contracts.put_in_quarantine(
                conn,
                notices.QuarantinedContract(
                    document_id, INVARIANT_INCOHERENT_CONTRACT,
                    "; ".join(
                        f"lot {exc.lot or 'with no number'}: {exc.constraint_name}" for exc in rejected
                    ),
                    None,
                ),
                source=docs.SOURCE_BOE, endpoint=docs.NOTICE_ENDPOINT,
                day_window=day_window, fetched_at=fetched_at,
            )
            quarantined += 1
            reopened += _count_reopened(outcome)
            # Partial only if some lot was written.
            if notice_lots_written:
                partials += 1
            # Skips the step below on purpose: writing the good lots does not fix
            # the notice, and its pending row still says something true.
            continue

        # Only when this pass wrote it, never merely because the `document_id` is
        # current: in BDNS that proxy was measured to lie.
        if document_id in pending_at_start:
            resolved += db_contracts.mark_quarantine_resolved(
                conn, day_window=day_window, document_id=document_id
            )

    return Result(
        day_window, len(rows), formalizations, without_award,
        written, unchanged, quarantined, resolved, reopened, partials,
        reparsed, withdrawn, replaced,
    )


def _why_empty(conn, day_window: str) -> NoReturn:
    """Raise `SourceEmptiedWindow` or `WindowWithoutDocuments` for an empty window.

    The last observation decides: a Sunday that failed and was later seen with no
    summary is empty, and the other order leaves it unknown.
    """
    last = boe_observations.last_observation(conn, day_window=day_window)
    outcome = None if last is None else last["outcome"]
    if outcome in SOURCE_EMPTY_OUTCOMES:
        raise SourceEmptiedWindow(day_window, outcome)
    if outcome is None:
        observation = "the day has no BOE observation"
    else:
        observation = f"the last BOE observation is {outcome!r}"
        if outcome in (boe_observations.OUTCOME_COMPLETE,
                       boe_observations.OUTCOME_INCOMPLETE):
            observation += ", which says there were notices: L0 contradicts its own observation"
    raise WindowWithoutDocuments(
        f"{day_window}: there are no notices in l0_documents and {observation}. "
        f"Fetch it first with `fetch_boe {day_window}`."
    )


def _verify_day_not_wholly_quarantined(
    *,
    day_window: str,
    formalizations: int,
    quarantined: int,
    partials: int = 0,
    projected: tuple[str, ...] = (),
    not_attempted: tuple[str, ...] = (),
    with_failure: tuple[str, ...] = (),
) -> None:
    """Raise `WholeDayQuarantined` if every formalization was quarantined whole.

    `partials` had lots written and do not count. A day with no formalizations,
    one that only published tenders, is not judged.
    """
    if formalizations == 0:
        return
    if quarantined - partials < formalizations:
        return
    raise WholeDayQuarantined(
        f"the run stops at {day_window!r}: {quarantined} of the "
        f"{formalizations} {DAY_QUARANTINE_POPULATION} ended in quarantine "
        f"({quarantined / formalizations:.3%}), that is the whole day. This "
        f"guard has no minimum denominator on purpose: the weakest day this "
        f"repository holds has a single notice (2025-08-15), and a day that "
        f"awarded and of which not one award is understood is a broken day, "
        f"not a day without contracts. Committing it and going on is the "
        f"signature of many days 'succeeding' with no contract. "
        f"{_resumption_phrase(projected, not_attempted, with_failure)} What "
        f"the quarantine holds comes back with no network once the cause is "
        f"fixed: L0 keeps the exact bytes and projecting the window again "
        f"costs zero requests",
        formalizations=formalizations,
        quarantined=quarantined,
        partials=partials,
        projected=projected,
        not_attempted=not_attempted,
        with_failure=with_failure,
    )


def _verify_range_quarantine_share(
    *,
    formalizations: int,
    quarantined: int,
    partials: int = 0,
    projected: tuple[str, ...],
    not_attempted: tuple[str, ...] = (),
    with_failure: tuple[str, ...] = (),
) -> None:
    """Raise `RangeQuarantineShareExceeded` if the range is over its quarantine share.

    Both counts add up the `projected` windows. Partial quarantines count too:
    `partials` is only named in the message and kept on the exception.
    """
    if len(projected) < MIN_WINDOWS_TO_JUDGE_RANGE:
        return
    if formalizations < MIN_FORMALIZATIONS_TO_JUDGE_RANGE:
        return
    if quarantined <= BOE_RANGE_QUARANTINE_THRESHOLD * formalizations:
        return
    head = (
        f"the range ends at {projected[-1]!r} above the quota"
        if not not_attempted
        else f"the run stops at {projected[-1]!r}"
    )
    raise RangeQuarantineShareExceeded(
        f"{head}: the range has {quarantined} of the {formalizations} "
        f"{BOE_RANGE_QUARANTINE_POPULATION.format(day_windows=len(projected))} "
        f"in quarantine ({quarantined / formalizations:.3%})"
        f"{_of_which_with_lots_written(partials)}, above "
        f"the range quarantine quota "
        f"({BOE_RANGE_QUARANTINE_THRESHOLD:.1%}, a chosen value and not a "
        f"derived figure: the BOE corpus is 29 formalizations with 0 "
        f"events and admits up to 9.81 %). "
        f"{_resumption_phrase(projected, not_attempted, with_failure)} One day "
        f"going to quarantine is a matter for the day guard; a quarter of the "
        f"range going means something of ours does not read what the BOE "
        f"publishes: a change at the source that the parser does not follow "
        f"yet. What the quarantine holds comes back with no network once the "
        f"cause is fixed",
        formalizations=formalizations,
        quarantined=quarantined,
        partials=partials,
        projected=projected,
        not_attempted=not_attempted,
        with_failure=with_failure,
    )


def _of_which_with_lots_written(partials: int) -> str:
    """`", P of them with lots written"` when there are any, else nothing."""
    return f", {partials} of them with lots written" if partials else ""


def _resumption_phrase(
    projected: tuple[str, ...],
    not_attempted: tuple[str, ...],
    with_failure: tuple[str, ...],
) -> str:
    """What the operator needs in order to resume, worded for each of the two outcomes.

    `not_attempted` is the contiguous tail of the range.
    """
    attempted = tuple(sorted(projected + with_failure))
    failed = (
        f", of which {len(with_failure)} failed ({', '.join(with_failure)})"
        if with_failure
        else ""
    )
    finished = (
        f"{len(attempted)} window(s) were attempted "
        f"({attempted[0]}..{attempted[-1]}){failed}; "
        if attempted
        else ""
    )
    if not_attempted:
        return (
            f"{finished}{len(not_attempted)} window(s) have NOT been attempted "
            f"({not_attempted[0]}..{not_attempted[-1]}). **The range is not "
            f"complete and cannot be read as if it were.** What was already "
            f"committed stays written, with its quarantine: each window commits "
            f"on its own and this does not undo it, it only stops writing more. "
            f"Resume from {not_attempted[0]} once the cause has been looked at."
        )
    return (
        f"{finished}no window is left to attempt. **The whole range was "
        f"attempted: this is not a run stopped halfway, it is a range that "
        f"ends dirty.** There is no pending window to resume from: the rate is "
        f"what needs looking at."
    )


_ZERO_SUMMARY: dict = {
    "day_windows": 0,
    "documents": 0,
    "formalizations": 0,
    "without_award": 0,
    "contracts": 0,
    "unchanged": 0,
    "quarantined": 0,
    "resolved": 0,
    "reopened": 0,
    "partials": 0,
    "reparsed": 0,
    "withdrawn": 0,
    "replaced": 0,
    "failures": 0,
    "windows_with_failure": [],
    "failure_reasons": {},
    "source_empty_days": {},
}


def _partial_snapshot(summary: dict) -> dict:
    """A copy of the running summary to travel with the exception that stops the run.

    The three mutable values are copied too: `dict()` is shallow.
    """
    snapshot = dict(summary)
    snapshot["windows_with_failure"] = list(summary["windows_with_failure"])
    snapshot["failure_reasons"] = dict(summary["failure_reasons"])
    snapshot["source_empty_days"] = dict(summary["source_empty_days"])
    return snapshot


def project_range(
    conn,
    since: date,
    until: date,
    *,
    on_complete: Callable[[Result], None] | None = None,
) -> dict:
    """Project `[since, until]` window by window and return the summary.

    Each window commits on its own. A `_WINDOW_FAILURES` error fails that window
    and the run goes on. A day the source left empty goes to `source_empty_days`
    and adds no denominator. Both stopping guards run after every window, the day
    one first, so the verdict depends on the order of the windows.
    """
    summary = dict(_ZERO_SUMMARY)
    summary["windows_with_failure"] = []
    summary["failure_reasons"] = {}
    summary["source_empty_days"] = {}
    days = range_days(since, until)
    #: The projected windows, in order: both guards name them when they stop.
    projected: list[str] = []

    for index, day in enumerate(days):
        day_window = day.isoformat()
        try:
            result = project_window(conn, day_window)
        except _NOT_RECORDED:
            # First, so widening the allow list below cannot start recording
            # `NaturalPersonInL1`.
            raise
        except SourceEmptiedWindow as emptied:
            summary["source_empty_days"][day_window] = emptied.outcome
            log.info("projection.empty", extra={"fields": {
                "source": "boe", "day_window": day_window, "outcome": emptied.outcome}})
            continue
        except _WINDOW_FAILURES as exc:
            summary["failures"] += 1
            summary["windows_with_failure"].append(day_window)
            # `_WINDOW_FAILURES` holds no psycopg error, so `describe` copies none.
            summary["failure_reasons"][day_window] = describe(exc)[:ERROR_LENGTH]
            log.error("projection.window_failed", extra={"fields": {
                "source": "boe", "day_window": day_window, "reason": type(exc).__name__}})
            continue

        summary["day_windows"] += 1
        projected.append(day_window)
        summary["documents"] += result.documents
        summary["formalizations"] += result.formalizations
        summary["without_award"] += result.without_award
        summary["contracts"] += result.contracts
        summary["unchanged"] += result.unchanged
        summary["quarantined"] += result.quarantined
        summary["resolved"] += result.resolved
        summary["reopened"] += result.reopened
        summary["partials"] += result.partials
        summary["reparsed"] += result.reparsed
        summary["withdrawn"] += result.withdrawn
        summary["replaced"] += result.replaced
        log.info("projection.window",
                 extra={"fields": {"source": "boe", **result._asdict()}})
        if on_complete is not None:
            on_complete(result)

        # Outside the `try` above: this ends the run, it is not a window failure. It
        # follows `on_complete`, so the window that triggered it is printed first.
        not_attempted = tuple(d.isoformat() for d in days[index + 1 :])
        try:
            _verify_day_not_wholly_quarantined(
                day_window=day_window,
                formalizations=result.formalizations,
                quarantined=result.quarantined,
                partials=result.partials,
                projected=tuple(projected),
                not_attempted=not_attempted,
                with_failure=tuple(summary["windows_with_failure"]),
            )
            _verify_range_quarantine_share(
                formalizations=summary["formalizations"],
                quarantined=summary["quarantined"],
                partials=summary["partials"],
                projected=tuple(projected),
                not_attempted=not_attempted,
                with_failure=tuple(summary["windows_with_failure"]),
            )
        except RangeStop as stop:
            # The partial summary travels with the exception so `_main` can print it.
            stop.summary = _partial_snapshot(summary)
            log.error("projection.stopped", extra={"fields": {
                "source": "boe", "reason": type(stop).__name__, "day_window": day_window,
                **_event_fields(stop.summary)}})
            raise

    log.log(logging.WARNING if summary["failures"] else logging.INFO, "projection.range",
            extra={"fields": {"source": "boe", "since": since.isoformat(),
                              "until": until.isoformat(),
                              **_event_fields(summary)}})
    return summary


def range_quarantine(conn, day_windows) -> list[tuple[str, str, str, str]]:
    """Each pending quarantine row of `day_windows`: window, `document_id`,
    invariant and detail.

    Only the windows this run projected, so a report does not claim another day's
    rows as its own. The transaction is the caller's.
    """
    rows = []
    for day_window in day_windows:
        for document_id, invariant, detail in db_contracts.quarantine_pending(
            conn, day_window
        ):
            rows.append((day_window, document_id, invariant, detail))
    return rows


def _report_quarantine(rows: list[tuple[str, str, str, str]]) -> None:
    """Name each quarantined row on stderr."""
    for day_window, document_id, invariant, detail in rows:
        print(f"  {day_window} {document_id}: {invariant} -- {detail}", file=sys.stderr)


def _inform(result: Result) -> None:
    """Print one line per window.

    Each subset sits in the parentheses of the number that contains it, so they are
    not added up.
    """
    print(
        f"{result.day_window}: {result.documents} notices read from L0 -> "
        f"{result.formalizations} formalizations, "
        f"{result.without_award} without award, "
        f"{result.contracts} contracts ({result.unchanged} unchanged, "
        f"{result.reparsed} reparsed), "
        f"{_withdrawn(result)}, "
        f"{result.quarantined} in quarantine "
        f"({result.reopened} of them had already been marked resolved, "
        f"{result.partials} with lots written), "
        f"{result.resolved} quarantines resolved"
    )


def _withdrawn(result: Result) -> str:
    """The closed current contracts and, in parentheses, those replaced by another awardee."""
    return (
        f"{result.withdrawn} withdrawn "
        f"({result.replaced} replaced by another awardee)"
    )


def _main_one_window(conn, day_window: str) -> None:
    """Project one window and exit 1 on any quarantine.

    Not a one-day range, whose floors exist so as not to judge a single window. A
    day the source left empty exits 0.
    """
    try:
        r = project_window(conn, day_window)
    except SourceEmptiedWindow as emptied:
        log.info("projection.empty", extra={"fields": {
            "source": "boe", "day_window": day_window, "outcome": emptied.outcome}})
        print(f"{emptied}: empty at the source, not a failure; nothing to project")
        return
    log.info("projection.window", extra={"fields": {"source": "boe", **r._asdict()}})
    # Read while the connection is still open.
    pending = db_contracts.quarantine_pending(conn, day_window) if r.quarantined else []

    print(
        f"{r.day_window}: {r.documents} notices read from L0 -> "
        f"{r.formalizations} formalizations, {r.without_award} without award"
    )
    print(
        f"{r.day_window}: {r.contracts} contracts projected "
        f"({r.unchanged} unchanged, {r.reparsed} reparsed), "
        f"{_withdrawn(r)}"
    )
    if r.quarantined:
        print(
            f"{r.day_window}: {r.quarantined} of {r.formalizations} "
            f"formalizations in quarantine ({r.partials} with lots written)",
            file=sys.stderr,
        )
        for document_id, invariant, detail in pending:
            print(f"  {document_id}: {invariant} -- {detail}", file=sys.stderr)
        raise SystemExit(1)


def _main_one_range(conn, since: date, until: date) -> None:
    """Project a range and exit non-zero unless it ends clean.

    A stopped run prints a partial or whole caption, and a range that ends with
    failures or quarantine exits non-zero too. Every path prints the pending
    quarantine of what was projected.
    """
    stop: RangeStop | None = None
    try:
        summary = project_range(conn, since, until, on_complete=_inform)
        projected = _projected_windows(since, until, summary)
    except RangeStop as exceeded:
        stop = exceeded
        projected = list(exceeded.projected)

    pending = range_quarantine(conn, projected)

    if stop is not None:
        # `summary` exists only if `project_range` returned.
        print(f"{stop.caption()}: {stop.summary}")
        _report_quarantine(pending)
        raise SystemExit(str(stop))

    print(f"COMPLETE summary (the whole range was attempted and no guard stopped it): {summary}")
    _report_quarantine(pending)
    if summary["failures"]:
        # A failed window adds no denominator, so the rate can read 0 % with
        # nothing projected. Count over every day of the range, the empty ones too.
        attempted = (
            summary["day_windows"] + summary["failures"] + len(summary["source_empty_days"])
        )
        raise SystemExit(
            f"{summary['failures']} of {attempted} "
            f"windows failed and add NO denominator to any rate: "
            f"{', '.join(summary['windows_with_failure'])}"
        )
    if summary["quarantined"]:
        raise SystemExit(
            f"the range ended with {summary['quarantined']} of the "
            f"{summary['formalizations']} "
            f"{BOE_RANGE_QUARANTINE_POPULATION.format(day_windows=summary['day_windows'])} "
            f"in quarantine{_of_which_with_lots_written(summary['partials'])}: "
            f"under the quota, so the run did not stop, but it is not a clean "
            f"range and each row is named above"
        )


def _projected_windows(since: date, until: date, summary: dict) -> list[str]:
    """The windows a finished range projected: its days minus the failed and the empty."""
    not_projected = set(summary["windows_with_failure"]) | set(summary["source_empty_days"])
    return [
        d.isoformat() for d in range_days(since, until)
        if d.isoformat() not in not_projected
    ]


USAGE = "usage: python -m boe_agent.commands.project_boe YYYY-MM-DD [YYYY-MM-DD]"


def _main() -> None:
    """Project one day or a range.

    Arguments are checked before connecting, so a usage error leaves the database
    untouched.
    """
    if len(sys.argv) not in (2, 3):
        print(USAGE, file=sys.stderr)
        raise SystemExit(2)
    is_a_range = len(sys.argv) == 3
    if is_a_range:
        since, until = read_range(sys.argv[1], sys.argv[2], USAGE)
    else:
        since = until = read_day(sys.argv[1], USAGE)

    conn = open_for_writing()
    try:
        if is_a_range:
            _main_one_range(conn, since, until)
        else:
            _main_one_window(conn, since.isoformat())
    finally:
        conn.close()


if __name__ == "__main__":
    from boe_agent.commands import event_log

    event_log.run_command("project_boe", _main, usage=USAGE, arguments=sys.argv[1:])
