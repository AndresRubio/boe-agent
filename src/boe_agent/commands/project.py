"""Projects the BDNS pages in L0 (`l0_pages`) onto `grants` in L1, with no network.

Importing this module must not load `httpx`, not even transitively.
- One transaction per window: one commit at the end, rollback if anything raises.
- A record's quarantine is written in that same transaction, and afterwards each
  record of the window has a single open judgement.
- A shrunk day applies only when confirmed, and only up to its bound. A person
  applies the rest with `--accept-shrinkage`.
- A grant that L0 holds under two days stays under the newest observation.
- Three guards: per window, per range, and `_NOT_RECORDED`, which aborts the run.

The rules are in docs/ingestion.md.
"""

import logging
import sys
from collections.abc import Callable, Sequence
from datetime import date, datetime, timedelta
from typing import NamedTuple

import psycopg

from boe_agent.commands.arguments import read_day, read_range
from boe_agent.db import (
    versioned_grants,
    counts,
    quarantine,
    shrinkages,
    redacted_pages,
    taxonomies,
)
from boe_agent.db.versioned_grants import L0Provenance
from boe_agent.db.writing import open_for_writing
from boe_agent.db.shrinkages import ProjectedSnapshot
from boe_agent.db.redacted_pages import DeclaredTotal, L0Record
from boe_agent.domain.calendar import range_days, describe
from boe_agent.domain.errors import IngestError
from boe_agent.sources.bdns import GRANTS_ENDPOINT, EmptyWindow, grant_id_of
from boe_agent.parsing.grants import (
    PARSER_VERSION,
    Grant,
    NaturalPersonInL1,
    QuarantinedRecord,
    EmptyInstrumentTaxonomy,
    instrument_index,
    parse,
)

#: Events: `projection.window`, `projection.window_failed`, `projection.stopped`
#: and `projection.range`.
log = logging.getLogger("boe_agent.commands.project")  # not `__name__`: under `python -m` it is `__main__`

#: Cap on the failure message kept in the summary: a list of ids has no bound.
ERROR_LENGTH = 400

#: Above this share of quarantined records a window writes nothing. Chosen so the
#: acceptance day (289 of 291 quarantined) still commits. The real ceiling is
#: `⌊0.995·n⌋/n`: a large window can lose almost everything and commit.
QUARANTINE_THRESHOLD = 0.995

#: Time between the walk that left a day smaller and a later complete observation
#: of the same total that confirms it. 12 h, not 24: a daily re-sweep can start a
#: few minutes early. Not "two calendar days": 23:59 and 00:01 would pass.
CONFIRMATION_WAIT = timedelta(hours=12)

#: The `daily_counts` actions that are a complete observation of the day. A
#: `failure` did not finish, and `empty` carries no total.
CONFIRMING_ACTIONS = counts.COMPLETE_ACTIONS

#: Population of `QUARANTINE_THRESHOLD`, printed in the message. These are not all
#: the day's records: natural persons are filtered out before L0.
QUARANTINE_POPULATION = "organisation records that L0 holds for the window"

#: Share of what the range has read that may be quarantined before the run stops.
#: The worst window measured forces a floor on it: 150 of 4,596 = 3.26 %.
RANGE_QUARANTINE_THRESHOLD = 0.05

#: Records read before the range share means anything: under `1/0.05 = 20`, one
#: quarantined record exceeds it. Known gap: below this floor nobody sees 6 of
#: 18 = 33 %.
MIN_TO_JUDGE_RANGE_SHARE = 20

#: A range of one window is already judged by the window guard. Known gap: a
#: one-day run never reaches two windows.
MIN_WINDOWS_TO_JUDGE_RANGE = 2

#: Population of `RANGE_QUARANTINE_THRESHOLD`: only the windows that were
#: projected, so it carries how many they are.
RANGE_QUARANTINE_POPULATION = (
    "organisation records that L0 held for the {day_windows} "
    "window(s) of the range that were projected"
)

class ExcessiveQuarantine(IngestError):
    """The window quarantined more than `QUARANTINE_THRESHOLD`: nothing is written.

    It counts as a failed window and the run goes on, since the cause can be one
    day's (an instrument the taxonomy lacks). On an empty table no other guard sees
    this: `EmptyBatch` needs current versions and `ShrunkWindow` tombstones.
    """


class RangeQuarantineShareExceeded(IngestError):
    """The range quarantined more than `RANGE_QUARANTINE_THRESHOLD`: the run stops.

    Nothing is undone, since each window commits its own. `projected`,
    `with_failure` and `not_attempted` say where to resume, and `summary` is the
    partial summary that `project_range` fills in.
    """

    def __init__(
        self,
        message: str,
        *,
        records_read: int,
        quarantined: int,
        projected: tuple[str, ...],
        not_attempted: tuple[str, ...],
        with_failure: tuple[str, ...],
    ) -> None:
        super().__init__(message)
        self.records_read = records_read
        self.quarantined = quarantined
        self.projected = projected
        self.not_attempted = not_attempted
        self.with_failure = with_failure
        #: Derived, not passed in, so the two cannot disagree. It picks the caption.
        self.whole_range_attempted: bool = not not_attempted
        #: `None` when the guard is called on its own, without `project_range`.
        self.summary: dict | None = None


#: Bugs of ours, not anomalies of the source. Recording them would leave the
#: window looking processed, so they abort the run.
_UNRECORDED_BUGS = (NaturalPersonInL1, versioned_grants.InconsistentRow)

#: The taxonomies are not loaded. It aborts too: every day would fail the same way,
#: and `windows_with_failure` keeps names, not reasons.
_UNRECORDED_OPERATION_ERRORS = (EmptyInstrumentTaxonomy,)

#: The end of a run, not a window failure. Listed in `_NOT_RECORDED` so the type
#: holds it wherever the call sits.
_UNRECORDED_RUN_END = (RangeQuarantineShareExceeded,)

#: What a window raises that takes the whole run down.
_NOT_RECORDED = (
    _UNRECORDED_BUGS
    + _UNRECORDED_OPERATION_ERRORS
    + _UNRECORDED_RUN_END
)


class WindowResult(NamedTuple):
    """What projecting a window did.

    `records_read == new + unchanged + corrected + reparsed + displaced +
    quarantined`. `tombstones`, `reopened` and `replaced` stay outside that sum.
    """

    day_window: str
    records_read: int
    new: int
    unchanged: int
    corrected: int
    reparsed: int
    displaced: int
    tombstones: int
    quarantined: int
    reopened: int
    replaced: int


def _verify_quarantine_rate(*, day_window: str, records_read: int, quarantined: int) -> None:
    """Raise `ExcessiveQuarantine` if more than the threshold was quarantined.

    `quarantined` counts the parser's and the store's rejections, the figure
    `WindowResult` publishes. Called before the commit, so raising leaves no row.
    A window that read nothing is not judged.
    """
    if records_read == 0:
        return
    if quarantined <= QUARANTINE_THRESHOLD * records_read:
        return
    raise ExcessiveQuarantine(
        f"projecting {day_window!r} quarantined {quarantined} of "
        f"the {records_read} {QUARANTINE_POPULATION} "
        f"({quarantined / records_read:.3%}), above the quarantine "
        f"threshold ({QUARANTINE_THRESHOLD:.1%}): nothing is written, not even "
        f"the quarantine. A day the source published and of which almost "
        f"nothing can be written is a broken day, not an empty one, and "
        f"committing it would leave `grants` without it while the run exits "
        f"with code 0. The usual cause is a taxonomy that does not cover what "
        f"the source published that day: check it before retrying"
    )


def _verify_range_quarantine_share(
    *,
    records_read: int,
    quarantined: int,
    projected: tuple[str, ...],
    not_attempted: tuple[str, ...],
    with_failure: tuple[str, ...] = (),
) -> None:
    """Raise `RangeQuarantineShareExceeded` if the range is over its quarantine share.

    Both counts add up the `projected` windows only: a failed one wrote nothing.
    `not_attempted` is the contiguous tail of the range. The message tells a run
    stopped halfway apart from a range that was attempted whole.
    """
    if len(projected) < MIN_WINDOWS_TO_JUDGE_RANGE:
        return
    if records_read < MIN_TO_JUDGE_RANGE_SHARE:
        return
    if quarantined <= RANGE_QUARANTINE_THRESHOLD * records_read:
        return
    attempted = tuple(sorted(projected + with_failure))
    failed = (
        f", of which {len(with_failure)} failed ({', '.join(with_failure)})"
        if with_failure
        else ""
    )
    # Merging the two outcomes would send the operator after a window that does not exist.
    if not_attempted:
        head = f"the run stops at {projected[-1]!r}"
        pending = (
            f"{len(not_attempted)} window(s) have NOT been attempted "
            f"({not_attempted[0]}..{not_attempted[-1]})"
        )
        outcome = (
            "**The range is not complete and cannot be read as if it were.** What "
            "was already committed stays written, with its quarantine: each "
            "window commits on its own and this quota cannot undo it. All it "
            "does is stop writing more."
        )
        closure = "Look at it before resuming from the first window that was not attempted"
    else:
        head = f"the range ends at {projected[-1]!r} above the quota"
        pending = "no window is left to attempt"
        outcome = (
            "**The whole range was attempted: this is not a run stopped halfway, "
            "it is a range that ends dirty.** What is written stays written, with "
            "its quarantine: each window committed on its own and this quota "
            "undoes nothing."
        ) + (
            f" The {len(with_failure)} that failed are still not projected, so it "
            "is not complete on that side either."
            if with_failure
            else ""
        )
        closure = (
            "There is no pending window to resume from: the rate is what needs "
            "looking at, and what the quarantine holds comes back with "
            "--reprocess-quarantine, with no network, once the cause is "
            "fixed"
        )
    raise RangeQuarantineShareExceeded(
        f"{head}: the range has "
        f"{quarantined} of the {records_read} "
        f"{RANGE_QUARANTINE_POPULATION.format(day_windows=len(projected))} in "
        f"quarantine ({quarantined / records_read:.3%}), above the range "
        f"quarantine quota ({RANGE_QUARANTINE_THRESHOLD:.1%}). "
        f"{len(attempted)} window(s) were attempted "
        f"({attempted[0]}..{attempted[-1]}){failed}; {pending}. "
        f"{outcome} One day going to quarantine is a matter for the window; the "
        f"whole range going means something of ours does not read what the "
        f"source publishes: a taxonomy not fully loaded, or a change at the "
        f"source that the parser does not follow yet. {closure}",
        records_read=records_read,
        quarantined=quarantined,
        projected=projected,
        not_attempted=not_attempted,
        with_failure=with_failure,
    )


def _count_reopened(outcome: str) -> int:
    """1 if `outcome` says a resolved quarantine row was reopened, 0 for the other two.

    An unknown outcome raises `AssertionError`: counting it as zero would claim a
    record of the rejection that may not exist.
    """
    if outcome == quarantine.QUARANTINE_REOPENED:
        return 1
    if outcome in quarantine.QUARANTINE_OUTCOMES:
        return 0
    raise AssertionError(
        f"quarantine.put_in_quarantine returned an outcome this module does not "
        f"know how to handle: {outcome!r}. The known ones are "
        f"{sorted(quarantine.QUARANTINE_OUTCOMES)}. Counting it as one of them "
        f"would claim, without knowing it, that the record is on file"
    )


def _quarantine_unreachable(rejection: versioned_grants.Rejection) -> None:
    """The `save_grants` callback for an empty batch, which has nothing to reject."""
    raise AssertionError(
        f"the quarantine callback was called with an empty batch (rejection "
        f"id={rejection.id}): an empty batch cannot produce a rejection"
    )


#: A record's full L0 coordinates. `page` and `position` alone are not enough: a
#: reordered or re-paginated window puts another record there. `origin_id` can be
#: `None`, and a current `id` misleads when the store rejected the new version.
_Coordinate = tuple[int, int, int, datetime]  # (page_size, page, position, fetched_at)


def _close_quarantines_rejudged_by_this_pass(
    conn: psycopg.Connection,
    *,
    day_window: str,
    written: set[_Coordinate],
    displaced: set[_Coordinate],
    current_pages: dict[int, tuple[int, datetime]],
) -> int:
    """Close the pending quarantine rows that this pass judged again.

    A row is resolved when its coordinate was `written`, and replaced when it was
    `displaced` or its page observation or `parser_version` is no longer current.
    Returns how many were replaced. The transaction is the caller's, the same
    one as the write that justifies the mark.
    """
    replaced = 0
    for row in quarantine.quarantine_pending(conn, day_window=day_window):
        if (row.source, row.endpoint) != (redacted_pages.SOURCE_BDNS, GRANTS_ENDPOINT):
            continue
        if (row.page_size, row.page, row.position, row.fetched_at) in written:
            quarantine.mark_resolved(conn, quarantine_id=row.id)
        elif (row.page_size, row.page, row.position, row.fetched_at) in displaced:
            quarantine.mark_replaced(conn, quarantine_id=row.id)
            replaced += 1
        elif (
            current_pages.get(row.page) != (row.page_size, row.fetched_at)
            or row.parser_version != PARSER_VERSION
        ):
            quarantine.mark_replaced(conn, quarantine_id=row.id)
            replaced += 1
    return replaced


def shrinkage_anchor(
    last: ProjectedSnapshot | None, declared_total: DeclaredTotal | None
) -> int | None:
    """The total a shrinkage is measured against: the last projected snapshot's.

    With no such row (a window projected before migration 0044) it is the total L0
    declared before the current one. Neither derived alternative works: the previous
    total strands a partial recovery (10, 3, 5), and the largest one ever sizes the
    bound with a shrinkage applied long ago.
    """
    if last is not None:
        return last.total_elements
    return None if declared_total is None else declared_total.previous_total


def confirmed_shrinkage(
    declared_total: DeclaredTotal | None,
    rows: Sequence[counts.ObservedTotal],
) -> bool:
    """Whether the source has said the smaller total twice.

    `rows` are the `daily_counts` rows after the current snapshot. The newest one
    with a total must declare the snapshot's total, and so must a complete
    observation made `CONFIRMATION_WAIT` or more after it.
    """
    if declared_total is None:
        return False
    with_total = [row for row in rows if row.total_elements is not None]
    if not with_total or with_total[-1].total_elements != declared_total.total_elements:
        return False
    time_limit = declared_total.observed_at + CONFIRMATION_WAIT
    return any(
        row.action in CONFIRMING_ACTIONS
        and row.total_elements == declared_total.total_elements
        and row.observed_at >= time_limit
        for row in rows
    )


def consented_tombstones(
    declared_total: DeclaredTotal | None,
    anchor: int | None,
    rows: Sequence[counts.ObservedTotal],
) -> int:
    """How many tombstones the window's shrinkage allows: `anchor - total`, or 0.

    0 unless the shrinkage is confirmed. Natural persons are inside that difference
    too, so more organisation tombstones than that do not come from the shrinkage,
    and a shrinkage mixed with new records goes over the bound. Once applied, the
    anchor moves to the new total and the bound returns to 0.
    """
    if declared_total is None or anchor is None or anchor <= declared_total.total_elements:
        return 0
    if not confirmed_shrinkage(declared_total, rows):
        return 0
    return anchor - declared_total.total_elements


def acceptance_covers_snapshot(
    accepted_item: shrinkages.AcceptedShrinkage | None,
    declared_total: DeclaredTotal | None,
    noted_at: datetime | None,
) -> bool:
    """Whether a person's acceptance covers the whole shrinkage of this snapshot.

    It must name the snapshot's total and be newer than the last projected
    snapshot: one projection spends it. Otherwise the bound would stay at every
    current version and a later burial by a bug of ours would pass unguarded.
    An acceptance of 0 is handled before the snapshot is read.
    """
    return (
        accepted_item is not None
        and declared_total is not None
        and accepted_item.total_elements == declared_total.total_elements
        and (noted_at is None or noted_at < accepted_item.accepted_at)
    )


def _shrinkage_bound(
    conn: psycopg.Connection, day_window: str, declared_total: DeclaredTotal | None
) -> int:
    """`consented_tombstones` with its inputs read from the database.

    The transaction is the caller's.
    """
    if declared_total is None:
        return 0
    return consented_tombstones(
        declared_total,
        shrinkage_anchor(shrinkages.last_projected_snapshot(conn, day_window=day_window), declared_total),
        counts.totals_since(conn, day_window=day_window, since=declared_total.observed_at),
    )


def _read_snapshot(declared_total: DeclaredTotal | None) -> ProjectedSnapshot | None:
    """The snapshot a pass read, `None` if L0 has no observation of the window."""
    if declared_total is None:
        return None
    return ProjectedSnapshot(declared_total.total_elements, declared_total.observed_at)


def _note_snapshot(
    conn: psycopg.Connection, day_window: str, snapshot: ProjectedSnapshot | None
) -> None:
    """Record the snapshot this pass read, the anchor of the next shrinkage.

    It runs in the window's transaction, so it stays only if the pass commits.
    """
    if snapshot is not None:
        shrinkages.record_projected_snapshot(conn, day_window=day_window, snapshot=snapshot)


class _Pass(NamedTuple):
    """What one pass over a window did.

    `reopened` is a subset of `quarantined`, and `replaced` counts rows of earlier
    passes. `written` and `displaced` are coordinates of records, and
    `current_pages` maps each page to its current `(page_size, fetched_at)`:
    `reprocess_quarantine` classifies each row with them.
    """

    breakdown: dict
    records_read: int
    quarantined: int
    reopened: int
    replaced: int
    written: set[_Coordinate]
    displaced: set[_Coordinate]
    current_pages: dict[int, tuple[int, datetime]]


def _project_empty_batch(
    conn: psycopg.Connection,
    day_window: str,
    *,
    consented: int,
    snapshot: ProjectedSnapshot | None,
) -> _Pass:
    """The pass of a window with no record to write, or accepted as empty.

    Buries the current versions that `consented` covers (`save_grants` refuses the
    rest with `EmptyBatch`) and records `snapshot`. Pending quarantine is closed:
    its record is no longer in the source. The transaction is the caller's.
    """
    breakdown = versioned_grants.save_grants(
        conn,
        day_window=day_window,
        grants=[],
        provenance_by_id={},
        quarantine_record=_quarantine_unreachable,
        quarantined_ids=(),
        consented_tombstones=consented,
    )
    replaced = _close_quarantines_rejudged_by_this_pass(
        conn, day_window=day_window, written=set(), displaced=set(), current_pages={}
    )
    _note_snapshot(conn, day_window, snapshot)
    return _Pass(breakdown, 0, 0, 0, replaced, set(), set(), {})


def _project_without_transaction(conn: psycopg.Connection, day_window: str) -> _Pass:
    """`project_window` without its commit or rollback.

    A person's acceptance comes before the automatic rule. An accepted 0 projects
    the window empty without reading L0, which may not reconcile or may still hold
    the old day. Its snapshot then has total 0 and the acceptance's instant, so a
    later walk with records does not look like a drop.
    """
    accepted_item = shrinkages.current_acceptance(conn, day_window=day_window)
    if accepted_item is not None and accepted_item.total_elements == 0:
        return _project_empty_batch(
            conn,
            day_window,
            consented=versioned_grants.count_current(conn, day_window=day_window),
            snapshot=ProjectedSnapshot(0, accepted_item.accepted_at),
        )
    records = redacted_pages.read_window(conn, day_window=day_window)
    # `read_window` already refused a snapshot that does not reconcile, so this
    # cannot raise `IrreconcilableCoverage`.
    declared_total = redacted_pages.current_declared_total(conn, day_window=day_window)
    if acceptance_covers_snapshot(
        accepted_item, declared_total, shrinkages.last_note_at(conn, day_window=day_window)
    ):
        consented = versioned_grants.count_current(conn, day_window=day_window)
    else:
        consented = _shrinkage_bound(conn, day_window, declared_total)
    if not records:
        return _project_empty_batch(
            conn, day_window, consented=consented, snapshot=_read_snapshot(declared_total)
        )

    instruments = instrument_index(taxonomies.current_instruments(conn))

    grants: list[Grant] = []
    #: Each record's L0 `source_url` and `fetched_at`. The second decides which of
    #: two copies of an `id` seen under two days is the newer one.
    provenance_by_id: dict[int, L0Provenance] = {}
    l0_by_id: dict[int, L0Record] = {}
    coordinate_by_id: dict[int, _Coordinate] = {}
    current_pages: dict[int, tuple[int, datetime]] = {}
    parser_quarantined = 0
    reopened = 0
    #: The ids the parser set aside, so `save_grants` does not bury them as absent.
    #: Known gap: a record whose `id` cannot be read is not here, and its current
    #: version does get a tombstone.
    quarantined_ids: set[int] = set()

    for l0_record in records:
        # All records of a page share `page_size` and `fetched_at`.
        current_pages[l0_record.page] = (
            l0_record.page_size,
            l0_record.fetched_at,
        )
        result = parse(l0_record.record, instruments=instruments)
        # `NaturalPersonInL1` is not caught: it is our bug and aborts the window.
        if isinstance(result, Grant):
            grants.append(result)
            provenance_by_id[result.id] = L0Provenance(
                l0_record.source_url, l0_record.fetched_at
            )
            l0_by_id[result.id] = l0_record
            coordinate_by_id[result.id] = (
                l0_record.page_size,
                l0_record.page,
                l0_record.position,
                l0_record.fetched_at,
            )
            continue
        parser_rejection: QuarantinedRecord = result
        # `put_in_quarantine` takes an `int` id, and a record can be here because
        # its own is not one.
        origin_id = grant_id_of(l0_record.record)
        if origin_id is not None:
            quarantined_ids.add(origin_id)
        outcome = quarantine.put_in_quarantine(
            conn,
            source=redacted_pages.SOURCE_BDNS,
            endpoint=GRANTS_ENDPOINT,
            day_window=day_window,
            page_size=l0_record.page_size,
            page=l0_record.page,
            fetched_at=l0_record.fetched_at,
            position=l0_record.position,
            origin_id=origin_id,
            invariant=parser_rejection.invariant,
            detail=parser_rejection.detail,
            partial=parser_rejection.partial,
            parser_version=PARSER_VERSION,
        )
        reopened += _count_reopened(outcome)
        parser_quarantined += 1

    def _quarantine_rejection(rejection: versioned_grants.Rejection) -> None:
        """Quarantine a rejection from the store, with the L0 coordinates of its record."""
        nonlocal reopened
        l0_record = l0_by_id[rejection.id]
        outcome = quarantine.put_in_quarantine(
            conn,
            source=redacted_pages.SOURCE_BDNS,
            endpoint=GRANTS_ENDPOINT,
            day_window=day_window,
            page_size=l0_record.page_size,
            page=l0_record.page,
            fetched_at=l0_record.fetched_at,
            position=l0_record.position,
            origin_id=rejection.id,
            invariant=rejection.invariant,
            detail=rejection.detail,
            partial=None,
            parser_version=PARSER_VERSION,
        )
        reopened += _count_reopened(outcome)

    breakdown = versioned_grants.save_grants(
        conn,
        day_window=day_window,
        grants=grants,
        provenance_by_id=provenance_by_id,
        quarantine_record=_quarantine_rejection,
        quarantined_ids=quarantined_ids,
        consented_tombstones=consented,
    )
    quarantined = parser_quarantined + len(breakdown["rejections"])
    # Inside the transaction, so raising leaves none of the quarantine rows just counted.
    _verify_quarantine_rate(
        day_window=day_window, records_read=len(records), quarantined=quarantined
    )
    # Neither rejected nor displaced records were written. A displaced one was
    # judged from another day's newer observation, so its row closes as replaced.
    not_written = {rejection.id for rejection in breakdown["rejections"]} | breakdown["displaced_ids"]
    written = {
        coordinate
        for id_, coordinate in coordinate_by_id.items()
        if id_ not in not_written
    }
    displaced = {
        coordinate_by_id[id_] for id_ in breakdown["displaced_ids"]
    }
    replaced = _close_quarantines_rejudged_by_this_pass(
        conn,
        day_window=day_window,
        written=written,
        displaced=displaced,
        current_pages=current_pages,
    )
    _note_snapshot(conn, day_window, _read_snapshot(declared_total))
    return _Pass(
        breakdown, len(records), quarantined, reopened, replaced, written,
        displaced, current_pages,
    )


def _project_window_with_detail(
    conn: psycopg.Connection,
    day_window: str,
    *,
    before: Callable[[], None] | None = None,
) -> tuple[WindowResult, _Pass]:
    """`project_window`, also returning the whole `_Pass`.

    `before` runs first and inside the same transaction, so the projection sees
    what it writes and both commit or roll back together.
    """
    try:
        if before is not None:
            before()
        pass_run = _project_without_transaction(conn, day_window)
    except Exception:
        conn.rollback()
        raise
    conn.commit()
    breakdown = pass_run.breakdown
    result = WindowResult(
        day_window=day_window,
        records_read=pass_run.records_read,
        new=breakdown["new"],
        unchanged=breakdown["unchanged"],
        corrected=breakdown["corrected"],
        reparsed=breakdown["reparsed"],
        displaced=breakdown["displaced"],
        tombstones=breakdown["tombstones"],
        quarantined=pass_run.quarantined,
        reopened=pass_run.reopened,
        replaced=pass_run.replaced,
    )
    return result, pass_run


def project_window(conn: psycopg.Connection, *, day_window: str) -> WindowResult:
    """Project one window from L0 onto L1 and commit it, or roll back and re-raise.

    Raises what `read_window` and `save_grants` raise (`EmptyBatch`,
    `ForeignWindow`, `UnreadableForeignDay`...), `ExcessiveQuarantine` and our own
    bugs. `conn.autocommit` must be `False`.
    """
    result, _pass_run = _project_window_with_detail(conn, day_window)
    return result


class InvalidAcceptance(IngestError):
    """The total a person wants to accept cannot be accepted: nothing is written.

    Nobody saw it in L0, a later probe contradicts it, or it is 0 for a day the
    source has not declared empty. Accepting it would bury records the source
    still publishes.
    """


def _ledger_says_zero(row: dict | None, last_page: datetime) -> bool:
    """Whether the newest `daily_counts` row says the source declared 0 after `last_page`.

    That is `empty`, or a `failure` with no total whose error is `EmptyWindow`. The
    class is read from the text because `commands/queue` imports `httpx` and this
    module must not. `describe` puts the class before the colon.
    """
    if row is None or row["observed_at"] <= last_page:
        return False
    if row["action"] == counts.ACTION_EMPTY:
        return True
    return (
        row["action"] == counts.ACTION_FAILED
        and row["total_elements"] is None
        and row["error"] is not None
        and row["error"].split(":", 1)[0] == EmptyWindow.__name__
    )


def _require_source_declared_zero(conn: psycopg.Connection, day_window: str) -> None:
    """Raise `InvalidAcceptance` unless the source declared 0 after L0's newest page.

    Without this a mistyped 0 on a healthy day buries the whole day. A window with
    no page in L0 has nothing to bury and passes.
    """
    last_page = redacted_pages.last_seen_page(conn, day_window=day_window)
    if last_page is None:
        return
    if not _ledger_says_zero(counts.last_observation(conn, day_window=day_window), last_page):
        raise InvalidAcceptance(
            f"{day_window}: the last `daily_counts` observation after L0's newest page "
            f"did not declare 0 records for the window, so there is no empty day to "
            f"accept. A 0 is accepted when the probe gives 0 and L0 still holds the day"
        )


def _require_source_not_contradicting(
    conn: psycopg.Connection, day_window: str, declared_total: DeclaredTotal, total: int
) -> None:
    """Raise `InvalidAcceptance` if a later probe declared a total other than `total`.

    Any action with a total counts, `failure` included: a walk that fails after
    the probe leaves the last thing the source said.
    """
    with_total = [
        row
        for row in counts.totals_since(
            conn, day_window=day_window, since=declared_total.observed_at
        )
        if row.total_elements is not None
    ]
    if with_total and with_total[-1].total_elements != total:
        last = with_total[-1]
        raise InvalidAcceptance(
            f"{day_window}: the latest probe ({last.observed_at.isoformat()}), after L0's "
            f"current snapshot, declares {last.total_elements} records and you ask to "
            f"accept {total}: the source does not confirm that total"
        )


def _require_acceptable_total(conn: psycopg.Connection, day_window: str, total: int) -> None:
    """Raise `InvalidAcceptance` unless `total` is acceptable.

    That is 0 when the source declared 0, or the current snapshot's total when no
    later probe contradicts it and L1 does not reflect it yet. A 0 does not read
    the snapshot, which may not reconcile.
    """
    if total == 0:
        _require_source_declared_zero(conn, day_window)
        return
    declared_total = redacted_pages.current_declared_total(conn, day_window=day_window)
    if declared_total is None:
        raise InvalidAcceptance(
            f"{day_window}: L0 holds no observation of the window, so there is no total "
            f"{total} to accept; only the snapshot's total or 0 can be accepted"
        )
    if declared_total.total_elements != total:
        raise InvalidAcceptance(
            f"{day_window}: L0's current snapshot declares {declared_total.total_elements} "
            f"records and you ask to accept {total}; only that total or 0 can be accepted"
        )
    _require_source_not_contradicting(conn, day_window, declared_total, total)
    # A snapshot that is already the anchor has no shrinkage, and the acceptance
    # would never be spent.
    if shrinkages.last_projected_snapshot(conn, day_window=day_window) == ProjectedSnapshot(
        declared_total.total_elements, declared_total.observed_at
    ):
        raise InvalidAcceptance(
            f"{day_window}: L1 already reflects L0's current snapshot ({total} records): "
            f"there is no shrinkage to accept"
        )


def accept_shrinkage_and_project(
    conn: psycopg.Connection, *, day_window: str, total_elements: int, reason: str
) -> WindowResult:
    """Record a person's acceptance of `total_elements` for the day and project it.

    Both go in one transaction, committed here: if anything raises,
    `InvalidAcceptance` included, not even the acceptance stays.
    """

    def accept() -> None:
        _require_acceptable_total(conn, day_window, total_elements)
        shrinkages.accept_shrinkage(
            conn, day_window=day_window, total_elements=total_elements, reason=reason
        )

    result, _pass_run = _project_window_with_detail(conn, day_window, before=accept)
    return result


_ZERO_SUMMARY: dict = {
    "day_windows": 0,
    "records_read": 0,
    "new": 0,
    "unchanged": 0,
    "corrected": 0,
    "reparsed": 0,
    "displaced": 0,
    "tombstones": 0,
    "quarantined": 0,
    "reopened": 0,
    "replaced": 0,
    "failures": 0,
    "windows_with_failure": [],
    "failure_reasons": {},
}


def _partial_snapshot(summary: dict) -> dict:
    """A copy of the running summary to travel with the exception that stops the run.

    The two mutable values are copied too: `dict()` is shallow.
    """
    snapshot = dict(summary)
    snapshot["windows_with_failure"] = list(summary["windows_with_failure"])
    snapshot["failure_reasons"] = dict(summary["failure_reasons"])
    return snapshot


def _event_fields(summary: dict) -> dict:
    """A summary's event fields: all but `failure_reasons`.

    An exception message can carry source text, so an event names only its class.
    """
    return {k: v for k, v in summary.items() if k != "failure_reasons"}


def project_range(
    conn: psycopg.Connection,
    since: date,
    until: date,
    *,
    on_complete: Callable[[WindowResult], None] | None = None,
) -> dict:
    """Project `[since, until]` window by window and return the summary.

    Each window commits on its own. An `IngestError` fails that window and the run
    goes on, with its cause in `failure_reasons`. `_NOT_RECORDED` propagates. The
    range share is judged after every window, so it stops before writing the rest,
    and the verdict depends on the order of the windows.
    """
    summary = dict(_ZERO_SUMMARY)
    summary["windows_with_failure"] = []
    summary["failure_reasons"] = {}
    days = range_days(since, until)
    #: The committed windows, in order: the range guard names them when it stops.
    projected: list[str] = []

    for index, day in enumerate(days):
        day_window = day.isoformat()
        try:
            result = project_window(conn, day_window=day_window)
        except _NOT_RECORDED:
            raise
        except IngestError as exc:
            summary["failures"] += 1
            summary["windows_with_failure"].append(day_window)
            # Only `IngestError` reaches here, so `describe` copies no psycopg message.
            summary["failure_reasons"][day_window] = describe(exc)[:ERROR_LENGTH]
            # The message goes to the summary only; the event gets the class.
            log.error("projection.window_failed", extra={"fields": {
                "source": "bdns", "day_window": day_window, "reason": type(exc).__name__}})
            continue
        summary["day_windows"] += 1
        projected.append(day_window)
        summary["records_read"] += result.records_read
        summary["new"] += result.new
        summary["unchanged"] += result.unchanged
        summary["corrected"] += result.corrected
        summary["reparsed"] += result.reparsed
        summary["displaced"] += result.displaced
        summary["tombstones"] += result.tombstones
        summary["quarantined"] += result.quarantined
        summary["reopened"] += result.reopened
        summary["replaced"] += result.replaced
        log.info("projection.window",
                 extra={"fields": {"source": "bdns", **result._asdict()}})
        if on_complete is not None:
            on_complete(result)

        # Outside the `try` above: this ends the run, it is not a window failure. It
        # follows `on_complete`, so the window that triggered it is printed first.
        try:
            _verify_range_quarantine_share(
                records_read=summary["records_read"],
                quarantined=summary["quarantined"],
                projected=tuple(projected),
                not_attempted=tuple(d.isoformat() for d in days[index + 1 :]),
                with_failure=tuple(summary["windows_with_failure"]),
            )
        except RangeQuarantineShareExceeded as exceeded:
            # The partial summary travels with the exception so `_main` can print it.
            exceeded.summary = _partial_snapshot(summary)
            log.error("projection.stopped", extra={"fields": {
                "source": "bdns", "reason": type(exceeded).__name__, "day_window": day_window,
                **_event_fields(exceeded.summary)}})
            raise

    log.log(logging.WARNING if summary["failures"] else logging.INFO, "projection.range",
            extra={"fields": {"source": "bdns", "since": since.isoformat(),
                              "until": until.isoformat(),
                              **_event_fields(summary)}})
    return summary


def reprocess_quarantine(conn: psycopg.Connection, *, day_window: str | None = None) -> dict:
    """Project again every window with pending quarantine rows, with no network.

    Returns how each pending row ended: admitted, displaced, still quarantined,
    without origin id, or without its current observation. A window that raises
    `IngestError` counts in `failures` and keeps its rows. Each window commits.
    """
    pending = quarantine.quarantine_pending(conn, day_window=day_window)
    day_windows = sorted({row.day_window for row in pending})

    summary = {
        "day_windows": 0,
        "admitted": 0,
        "still_quarantined": 0,
        "without_origin_id": 0,
        "without_current_observation": 0,
        "displaced": 0,
        "reopened": 0,
        "replaced": 0,
        "failures": 0,
    }

    for day_window in day_windows:
        pending_rows = [row for row in pending if row.day_window == day_window]
        try:
            result, pass_run = _project_window_with_detail(conn, day_window)
        except _NOT_RECORDED:
            raise
        except IngestError as exc:
            summary["failures"] += 1
            log.error("projection.window_failed", extra={"fields": {
                "source": "bdns", "day_window": day_window, "reason": type(exc).__name__,
                "reprocessing": True}})
            continue

        summary["reopened"] += result.reopened
        summary["replaced"] += result.replaced
        for row in pending_rows:
            if pass_run.current_pages.get(row.page) != (row.page_size, row.fetched_at):
                summary["without_current_observation"] += 1
                continue
            coordinate = (row.page_size, row.page, row.position, row.fetched_at)
            if coordinate in pass_run.written:
                # The pass already marked the row, in the transaction that wrote it.
                summary["admitted"] += 1
            elif coordinate in pass_run.displaced:
                # The pass closed it as replaced: no longer quarantined.
                summary["displaced"] += 1
            elif row.origin_id is None:
                summary["without_origin_id"] += 1
            else:
                summary["still_quarantined"] += 1
        conn.commit()
        summary["day_windows"] += 1

    return summary


def _inform(result: WindowResult) -> None:
    """Print one line per window, as each commits."""
    print(
        f"{result.day_window}: {result.records_read} read, "
        f"{result.new} new, {result.unchanged} unchanged, "
        f"{result.corrected} corrected, {result.reparsed} reparsed, "
        f"{result.displaced} displaced, {result.tombstones} tombstones, "
        f"{result.quarantined} quarantined, "
        f"{result.reopened} reopened, {result.replaced} replaced"
    )


USAGE = (
    "usage: python -m boe_agent.commands.project YYYY-MM-DD YYYY-MM-DD\n"
    "       python -m boe_agent.commands.project --reprocess-quarantine\n"
    '       python -m boe_agent.commands.project --accept-shrinkage YYYY-MM-DD TOTAL "reason"\n'
    "  (TOTAL: the total the source declares for the day, or 0 if it declares it empty)"
)


def _accept_shrinkage_arguments(arguments: Sequence[str]) -> tuple[str, int, str] | None:
    """`(day_window, total, reason)` for `--accept-shrinkage`, `None` for another order.

    Exits with the usage if that order is malformed. Called before connecting.
    """
    if not arguments or arguments[0] != "--accept-shrinkage":
        return None
    if len(arguments) != 4:
        raise SystemExit(USAGE)
    _, day_text, total_text, reason = arguments
    day_window = read_day(day_text, USAGE).isoformat()
    if not (total_text.isascii() and total_text.isdigit()):
        raise SystemExit(f"{total_text!r} is not a total (an integer, 0 or more)\n{USAGE}")
    if not reason.strip():
        raise SystemExit(f"the reason cannot be blank\n{USAGE}")
    return day_window, int(total_text), reason.strip()


def _main() -> None:
    """Project a range of days, reprocess the quarantine, or accept a shrinkage.

    Arguments are checked before connecting. Exits non-zero if a window failed, if
    the range quota stopped or exceeded the run, or if TOTAL cannot be accepted.
    """
    accept = _accept_shrinkage_arguments(sys.argv[1:])
    reprocess = sys.argv[1:] == ["--reprocess-quarantine"]
    if accept is None and not reprocess:
        if len(sys.argv) != 3:
            raise SystemExit(USAGE)
        since, until = read_range(sys.argv[1], sys.argv[2], USAGE)

    conn = open_for_writing()
    try:
        if accept is not None:
            accepted_window, accepted_total, reason = accept
            try:
                result = accept_shrinkage_and_project(
                    conn,
                    day_window=accepted_window,
                    total_elements=accepted_total,
                    reason=reason,
                )
            except _NOT_RECORDED:
                raise
            except IngestError as exc:
                raise SystemExit(
                    f"the shrinkage of {accepted_window} was not accepted, nothing was written: "
                    f"{describe(exc)[:ERROR_LENGTH]}"
                ) from exc
            _inform(result)
            return
        if reprocess:
            summary = reprocess_quarantine(conn)
            print(summary)
            if summary["failures"]:
                raise SystemExit(f"{summary['failures']} window(s) failed to reprocess")
            return

        try:
            summary = project_range(conn, since, until, on_complete=_inform)
        except RangeQuarantineShareExceeded as exceeded:
            # A range attempted whole and left dirty is not partial: calling it so
            # sends the operator to resume from a window that does not exist.
            caption = (
                "COMPLETE summary BUT ABOVE THE QUOTA (the whole range was "
                "attempted; it did not stop halfway, but it is not clean)"
                if exceeded.whole_range_attempted
                else "PARTIAL summary (the run stopped, the range is NOT complete)"
            )
            print(f"{caption}: {exceeded.summary}")
            raise SystemExit(str(exceeded)) from exceeded
        print(summary)
    finally:
        conn.close()

    if summary["failures"]:
        raise SystemExit(
            f"{summary['failures']} of {summary['day_windows'] + summary['failures']} "
            f"windows failed: {', '.join(summary['windows_with_failure'])}"
        )


if __name__ == "__main__":
    from boe_agent.commands import event_log

    event_log.run_command("project", _main, usage=USAGE, arguments=sys.argv[1:])
