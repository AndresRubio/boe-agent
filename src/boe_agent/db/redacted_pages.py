"""L0 for BDNS grants: one row per HTTP page, append-only.

Stores the organisations that survive the natural-person filter, serialised
again by us, not the server's raw bytes.

- No network.
- No natural person from BDNS reaches disk, in any layer.
- `content_hash` is the sha256 of our serialisation, so `serialize_canonical`
  must be deterministic and the column must be `text`.
- A row's `source_url` returns more records than the row holds: it reproduces
  the request, not the stored content.
"""

import json
from collections.abc import Collection
from datetime import datetime
from typing import TYPE_CHECKING, NamedTuple

import psycopg
from psycopg import sql

from boe_agent.domain.canonical import canonical_hash, serialize_canonical
from boe_agent.domain.errors import IngestError, HardStop
from boe_agent.sources import bdns

#: `canonical_hash` and `serialize_canonical` are called unqualified here, so a
#: monkeypatch on this module intercepts them.

#: Version of the filter and serialiser that produced the bytes. It tells a new
#: serialiser, which would make every page look corrected, from a source change.
PARSER_VERSION = "concesiones_l0/1"

#: Value of the `source` column. The BOE has its own table, `l0_documents`.
SOURCE_BDNS = "bdns"

#: BDNS honours `pageSize=10000`, which makes a large day far faster to walk
#: (docs/measurements.md). Tests use 200 to get pagination from a small day.
DEFAULT_PAGE_SIZE = 10000

#: Public so `sweep` can check the table exists. Composed with `sql.Identifier`
#: because tests swap it to reproduce a `jsonb` column.
TABLE_NAME = "l0_pages"

#: CHECKs that describe a source anomaly: more rows than asked for, or than the
#: window declares. The API silently drops unknown parameters.
_SOURCE_CHECKS = frozenset(
    {
        "l0_pages_fit_in_their_page",
        "l0_pages_not_beyond_window",
        # `_read_envelope` checks the total is an integer, not that it is sane.
        "l0_pages_total_elements_not_negative",
    }
)

#: CHECKs only this module can break. They propagate outside `IngestError`,
#: which the orchestrator reads as "note it and go on".
_CHECKS_OF_THIS_CODE = frozenset(
    {
        "l0_pages_page_not_negative",
        "l0_pages_page_size_positive",
        "l0_pages_records_not_negative",
        "l0_pages_discarded_not_negative",
        "l0_pages_page_not_empty",
        "l0_pages_hash_is_sha256_hex",
        # `sweep` writes it from `day.isoformat()`, so it is the caller's fault.
        "l0_pages_window_is_iso_date",
    }
)

#: The newest `fetched_at` of a window's observations declaring another total,
#: that is, its last change of total. The view `l0_snapshot` (0043) repeats it in
#: SQL; if they diverge, view and code count different windows.
_LAST_TOTAL_CHANGE = (
    "SELECT max(fetched_at) FROM {t} "
    "WHERE source = %s AND endpoint = %s AND day_window = %s "
    "AND total_elements <> %s"
)

#: Every state `save_page` returns. `ingest_day` counts pages by state from this list, so a new
#: state is not a `KeyError` in the middle of a long download.
PAGE_STATES = ("new", "unchanged", "modified", "recounted", "redeclared")


class InconsistentPage(IngestError):
    """The row to write breaks a CHECK of `l0_pages` that the source can break,
    such as returning more rows than asked for. An unclassified CHECK propagates
    as raised."""


class IrreconcilableCoverage(IngestError):
    """No coverage can be declared for a window, so no number is given: it has no
    observation, what is stored does not add up to what the source declared, or
    the source contradicts itself."""


class AlteredContent(HardStop):
    """What Postgres returns for `content` is not what was hashed, or `records`
    does not match it.

    `records` adds up the published coverage, and `content_hash` is what lets a
    parser fix replay from L0. A `jsonb` column would break it silently."""


class NaturalPersonInL0(HardStop):
    """A page about to be written holds a natural person.

    The source filters them (`bdns.filter_natural_persons`); this checks at the
    edge of disk that it ran. It shares the predicate, so it cannot catch a wrong
    definition of natural person."""


def _verify_no_natural_persons(canonical: str, day_window: str, page: int) -> None:
    """Raise `NaturalPersonInL0` if a natural person is still in the text to be
    written. The message gives window, page and position but no value of the
    record: it ends up in `work_queue.last_error` and in traces."""
    for position, record in enumerate(json.loads(canonical)):
        # Raises `MissingBeneficiary` on a missing field: also fails closed.
        if bdns.is_natural_person(record):
            raise NaturalPersonInL0(
                f"page {page} of window {day_window} has at least one masked "
                f"beneficiary, the first at position {position} (from 0), about "
                f"to be written to L0: the scope filter was not applied; nothing "
                f"is written"
            )


def _verify_round_trip(
    cur,
    row_id: int,
    canonical: str,
    hash_: str,
    records: int,
    day_window: str,
    page: int,
) -> None:
    """Reread the inserted row and raise `AlteredContent` if `content` does not
    come back byte for byte, with the stored hash and record count."""
    cur.execute(
        sql.SQL(
            "SELECT content, content_hash, records FROM {t} WHERE id = %s"
        ).format(t=sql.Identifier(TABLE_NAME)),
        (row_id,),
    )
    read_back, read_hash, records_read = cur.fetchone()
    if not isinstance(read_back, str):
        raise AlteredContent(
            f"page {page} of {day_window} comes back from the database as "
            f"{type(read_back).__name__} and not as text: the 'content' column "
            f"stores a reinterpreted value (jsonb?) and not bytes, so the "
            f"recorded hash does not describe what is stored"
        )
    if read_back != canonical or canonical_hash(read_back) != read_hash or read_hash != hash_:
        raise AlteredContent(
            f"page {page} of {day_window} does not come back as written: the "
            f"sha256 of what is stored is {canonical_hash(read_back)} and the "
            f"recorded content_hash is {read_hash}"
        )
    # Counted over what the database returned, not over the input list.
    stored = len(json.loads(read_back))
    if stored != records_read or records_read != records:
        raise AlteredContent(
            f"page {page} of {day_window} claims {records_read} records and its "
            f"stored content has {stored} ({records} were written): the column "
            f"that adds up coverage does not describe the row"
        )


def save_page(
    conn: psycopg.Connection,
    *,
    source: str,
    endpoint: str,
    day_window: str,
    page_size: int,
    page: int,
    total_elements: int,
    records: list[dict],
    discarded: int,
    source_url: str,
) -> str:
    """Store a page in L0, commit, and return `"new"`, `"unchanged"` (writes nothing),
    `"modified"` (content), `"recounted"` (discards) or `"redeclared"` (declared total). The
    strongest change wins. Raises `NaturalPersonInL0`, `InconsistentPage`, `AlteredContent`, or
    `ValueError` under autocommit. One page is one commit, with a rollback on any exception."""
    if conn.autocommit:
        raise ValueError(
            "save_page needs a connection with autocommit=False: the commit "
            "per page depends on controlling the transaction explicitly"
        )

    canonical = serialize_canonical(records)
    # Before the database: if the guard fires there is nothing to undo.
    _verify_no_natural_persons(canonical, day_window, page)
    hash_ = canonical_hash(canonical)

    try:
        with conn.cursor() as cur:
            # The last observation of this page. `now()` is the start of the
            # transaction, so ties on `fetched_at` break by `id`. It also brings
            # the window's last change of total, to save a round trip.
            cur.execute(
                sql.SQL(
                    "SELECT content_hash, discarded_records, "
                    "total_elements, fetched_at, ("
                    + _LAST_TOTAL_CHANGE
                    + ") FROM {t} "
                    "WHERE source = %s AND endpoint = %s AND day_window = %s "
                    "AND page_size = %s AND page = %s "
                    "ORDER BY fetched_at DESC, id DESC LIMIT 1"
                ).format(t=sql.Identifier(TABLE_NAME)),
                (
                    source, endpoint, day_window, total_elements,
                    source, endpoint, day_window, page_size, page,
                ),
            )
            previous = cur.fetchone()

            if previous is not None:
                (
                    previous_hash,
                    previous_discarded,
                    previous_total,
                    previous_seen_at,
                    last_change,
                ) = previous
                # Dropping any column lets a published figure go stale. The last
                # condition: no change of total since this page was last seen.
                if (
                    previous_hash == hash_
                    and previous_discarded == discarded
                    and previous_total == total_elements
                    and (last_change is None or last_change <= previous_seen_at)
                ):
                    # Zero writes: an extra INSERT would pass unnoticed and move
                    # the observation date of data nobody looked at again.
                    conn.rollback()
                    return "unchanged"

            cur.execute(
                sql.SQL(
                    "INSERT INTO {t} "
                    "(source, endpoint, day_window, page_size, page, "
                    "total_elements, content, content_hash, records, "
                    "discarded_records, source_url, parser_version) "
                    "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s) "
                    "RETURNING id"
                ).format(t=sql.Identifier(TABLE_NAME)),
                (
                    source,
                    endpoint,
                    day_window,
                    page_size,
                    page,
                    total_elements,
                    canonical,
                    hash_,
                    len(records),
                    discarded,
                    source_url,
                    PARSER_VERSION,
                ),
            )
            row = cur.fetchone()
            assert row is not None  # INSERT ... RETURNING returns its row
            (row_id,) = row
            _verify_round_trip(
                cur, row_id, canonical, hash_, len(records), day_window, page
            )
    except psycopg.errors.CheckViolation as exc:
        conn.rollback()
        # An unclassified CHECK propagates: when in doubt, let it show.
        if exc.diag.constraint_name not in _SOURCE_CHECKS:
            raise
        raise InconsistentPage(
            f"page {page} of window {day_window} (page_size {page_size}, "
            f"{len(records)} records and {discarded} discards over a declared "
            f"total of {total_elements}) does not match what the source was "
            f"asked for or what it declares: {exc.diag.constraint_name}"
        ) from exc
    except Exception:
        conn.rollback()
        raise
    conn.commit()
    if previous is None:
        return "new"
    # From the strongest claim to the weakest.
    if previous_hash != hash_:
        return "modified"
    if previous_discarded != discarded:
        return "recounted"
    return "redeclared"


class _PrefixRow(NamedTuple):
    """What `stored_resumption` needs of each stored page. The field names are
    the column names, and `content` is left out: it would be gigabytes."""

    page: int
    total_elements: int
    records: int
    discarded_records: int
    content_hash: str


def stored_resumption(
    conn: psycopg.Connection,
    *,
    day_window: str,
    source: str,
    endpoint: str,
    page_size: int,
) -> bdns.Resumption | None:
    """Where to resume a half-walked day, or `None` for "walk it all".

    Resumable: a contiguous prefix from page 0, at least two pages of this
    `page_size`, all declaring one `total_elements` and not reaching it. The
    transaction is the caller's."""
    with conn.cursor() as cur:
        columns = sql.SQL(", ").join(
            sql.Identifier(c) for c in _PrefixRow._fields
        )
        cur.execute(
            sql.SQL(
                "SELECT DISTINCT ON (page) {columns} FROM {t} "
                "WHERE source = %s AND endpoint = %s AND day_window = %s "
                "AND page_size = %s "
                "ORDER BY page, fetched_at DESC, id DESC"
            ).format(t=sql.Identifier(TABLE_NAME), columns=columns),
            (source, endpoint, day_window, page_size),
        )
        rows = [_PrefixRow(*f) for f in cur.fetchall()]

    if len(rows) < 2:
        return None
    if [f.page for f in rows] != list(range(len(rows))):
        return None
    if len({f.total_elements for f in rows}) != 1:
        return None

    total = rows[0].total_elements
    received = sum(f.records + f.discarded_records for f in rows)
    if received >= total:
        return None

    control = rows[-1]
    return bdns.Resumption(
        control_page=control.page,
        received_before=received - (control.records + control.discarded_records),
        total_elements=total,
        content_hash=control.content_hash,
        discarded=control.discarded_records,
    )


def has_observations(
    conn: psycopg.Connection,
    *,
    day_window: str,
    source: str = SOURCE_BDNS,
    endpoint: str = bdns.GRANTS_ENDPOINT,
) -> bool:
    """Whether L0 holds any page of the window, whether or not it adds up.

    Unlike `coverage`, it tells "never ingested" from "does not add up": a
    declared zero is a fact for a day never seen and a contradiction otherwise.
    A boolean so nobody reads a page count as coverage."""
    with conn.cursor() as cur:
        cur.execute(
            sql.SQL(
                "SELECT EXISTS (SELECT 1 FROM {t} "
                "WHERE source = %s AND endpoint = %s AND day_window = %s)"
            ).format(t=sql.Identifier(TABLE_NAME)),
            (source, endpoint, day_window),
        )
        row = cur.fetchone()
        assert row is not None  # SELECT EXISTS returns one row
        (exists,) = row
    return exists


def last_seen_page(
    conn: psycopg.Connection,
    *,
    day_window: str,
    source: str = SOURCE_BDNS,
    endpoint: str = bdns.GRANTS_ENDPOINT,
) -> datetime | None:
    """The newest `fetched_at` of any page of the window, of any `page_size`,
    whether or not the snapshot adds up; `None` if there is none.

    A person's decision about the day is compared with this."""
    with conn.cursor() as cur:
        cur.execute(
            sql.SQL(
                "SELECT max(fetched_at) FROM {t} "
                "WHERE source = %s AND endpoint = %s AND day_window = %s"
            ).format(t=sql.Identifier(TABLE_NAME)),
            (source, endpoint, day_window),
        )
        row = cur.fetchone()
        assert row is not None  # an aggregate without GROUP BY returns one row
    return row[0]


def touched_windows(conn: psycopg.Connection, *, since: datetime) -> list[str]:
    """The BDNS windows with a page stored since `since` (inclusive), sorted.
    `since` needs a time zone.

    `fetched_at` is enough: `save_page` writes only on a change, so a window
    with no new page cannot project differently."""
    with conn.cursor() as cur:
        cur.execute(
            sql.SQL(
                "SELECT DISTINCT day_window FROM {t} "
                "WHERE source = %s AND endpoint = %s AND fetched_at >= %s"
            ).format(t=sql.Identifier(TABLE_NAME)),
            (SOURCE_BDNS, bdns.GRANTS_ENDPOINT, since),
        )
        return sorted(row[0] for row in cur.fetchall())


class _CurrentRowWithContent(NamedTuple):
    """A row of the current snapshot, with every column.

    The single source of column order: the content-less type and both SELECTs of
    `_current_snapshot` come from `_fields`. A hand-written list could swap
    `records` and `discarded_records` unnoticed."""

    page: int
    records: int
    discarded_records: int
    total_elements: int
    content: str
    fetched_at: datetime
    source_url: str


#: A type without the field, so reading `.content` is an `AttributeError`.
if TYPE_CHECKING:
    # mypy cannot read a `NamedTuple(...)` whose fields are not a literal list.
    class _CurrentRowWithoutContent(NamedTuple):
        page: int
        records: int
        discarded_records: int
        total_elements: int
        fetched_at: datetime
        source_url: str

else:
    _CurrentRowWithoutContent = NamedTuple(
        "_CurrentRowWithoutContent",
        [
            (field_name, _CurrentRowWithContent.__annotations__[field_name])
            for field_name in _CurrentRowWithContent._fields
            if field_name != "content"
        ],
    )


class _CurrentSnapshot(NamedTuple):
    """The current snapshot of a window, already reconciled."""

    #: That of the most recent observation, the only one that counts.
    page_size: int
    #: One row per current page, in `page` order, all with one `total_elements`.
    #: `with_content` decides the row type.
    rows: list[_CurrentRowWithoutContent | _CurrentRowWithContent]
    pages: int
    records: int
    discarded: int
    total_elements: int


def _current_snapshot(
    conn: psycopg.Connection,
    *,
    day_window: str,
    source: str,
    endpoint: str,
    with_content: bool = False,
) -> _CurrentSnapshot | None:
    """The rows of `l0_pages` that count for a window now; `None` if it has no
    observation, `IrreconcilableCoverage` if they do not add up.

    The newest observation fixes `page_size` and total; the latest copy of each
    page counts; they must add up to the one total they declare; no page may
    predate the last change of total. The transaction is the caller's."""
    with conn.cursor() as cur:
        cur.execute(
            sql.SQL(
                "SELECT page_size, total_elements, page FROM {t} "
                "WHERE source = %s AND endpoint = %s AND day_window = %s "
                "ORDER BY fetched_at DESC, id DESC LIMIT 1"
            ).format(t=sql.Identifier(TABLE_NAME)),
            (source, endpoint, day_window),
        )
        row = cur.fetchone()
        if row is None:
            return None
        page_size, declared_total, newest_page = row
        # Checked here: an older page could declare the same total and make the
        # window add up by coincidence.
        if newest_page * page_size >= declared_total:
            raise IrreconcilableCoverage(
                f"window {day_window!r} at pageSize={page_size}: its newest "
                f"observation is page {newest_page} and declares a total of "
                f"{declared_total}, so it starts at record "
                f"{newest_page * page_size}, past its own end: the source "
                f"contradicts itself and there is no coverage to declare"
            )
        cur.execute(
            sql.SQL(_LAST_TOTAL_CHANGE).format(t=sql.Identifier(TABLE_NAME)),
            (source, endpoint, day_window, declared_total),
        )
        change_row = cur.fetchone()
        assert change_row is not None  # an aggregate without GROUP BY returns one row
        last_change = change_row[0]

        if with_content:
            row_cls: type[_CurrentRowWithContent] | type[_CurrentRowWithoutContent] = (
                _CurrentRowWithContent
            )
        else:
            row_cls = _CurrentRowWithoutContent
        # `sql.Identifier` per field: a bad join cannot give valid SQL in
        # another order.
        columns = sql.SQL(", ").join(sql.Identifier(c) for c in row_cls._fields)

        cur.execute(
            sql.SQL(
                "SELECT DISTINCT ON (page) {columns} "
                "FROM {t} "
                "WHERE source = %s AND endpoint = %s AND day_window = %s "
                "AND page_size = %s AND page * page_size < %s "
                "ORDER BY page, fetched_at DESC, id DESC"
            ).format(t=sql.Identifier(TABLE_NAME), columns=columns),
            (source, endpoint, day_window, page_size, declared_total),
        )
        rows = [row_cls(*f) for f in cur.fetchall()]

    if not rows:
        # Guards `min()`: a `ValueError` would escape `IngestError` and take down
        # the whole sweep.
        raise IrreconcilableCoverage(
            f"window {day_window!r} at pageSize={page_size} has no current row: "
            f"this should be unreachable, since the newest observation belongs "
            f"to this same snapshot"
        )

    total_min = min(f.total_elements for f in rows)
    total_max = max(f.total_elements for f in rows)
    if total_min != total_max:
        raise IrreconcilableCoverage(
            f"the {len(rows)} current pages of window {day_window!r} at "
            f"pageSize={page_size} declare different totalElements (from "
            f"{total_min} to {total_max}): observations of two states of the "
            f"source are mixed, so there is no coverage to declare"
        )

    if last_change is not None:
        old = next((f for f in rows if f.fetched_at < last_change), None)
        if old is not None:
            raise IrreconcilableCoverage(
                f"page {old.page} of window {day_window!r} at "
                f"pageSize={page_size} is from {old.fetched_at}, before the last "
                f"change of total of the window ({last_change}): the walk that "
                f"set the current total of {total_min} did not reach it, and what "
                f"it holds may be older. There is no coverage to declare: "
                f"paginating the day again reads it again"
            )

    records = sum(f.records for f in rows)
    discarded = sum(f.discarded_records for f in rows)
    received = records + discarded
    if received != total_max:
        raise IrreconcilableCoverage(
            f"window {day_window!r} at pageSize={page_size} adds up to "
            f"{received} records over its {len(rows)} current pages ({records} "
            f"organisations + {discarded} natural persons) against the "
            f"{total_max} the source declares: they do not match, so no coverage "
            f"is published. An interrupted walk leaves this; paginating the day "
            f"again completes it"
        )

    return _CurrentSnapshot(
        page_size=page_size,
        rows=rows,
        pages=len(rows),
        records=records,
        discarded=discarded,
        total_elements=total_max,
    )


def coverage(
    conn: psycopg.Connection,
    *,
    day_window: str,
    source: str = SOURCE_BDNS,
    endpoint: str = bdns.GRANTS_ENDPOINT,
) -> dict:
    """The coverage of a window: `pages`, `page_size`, `total_elements`,
    `records` (organisations stored), `discarded` (natural persons) and
    `received`, their sum, equal to `total_elements`.

    Raises `IrreconcilableCoverage` instead of giving a number that does not add
    up. The transaction is the caller's: no rollback here."""
    snapshot = _current_snapshot(conn, day_window=day_window, source=source, endpoint=endpoint)
    if snapshot is None:
        raise IrreconcilableCoverage(
            f"window {day_window!r} of {source}/{endpoint} has no observation in "
            f"L0: it has not been ingested, which is not the same as having no "
            f"records"
        )

    return {
        "pages": snapshot.pages,
        "page_size": snapshot.page_size,
        "total_elements": snapshot.total_elements,
        "records": snapshot.records,
        "discarded": snapshot.discarded,
        "received": snapshot.records + snapshot.discarded,
    }


class L0Record(NamedTuple):
    """A record as L0 holds it now.

    `page`, `page_size` and `position` point back to it without copying it, and
    `fetched_at` and `source_url` are its provenance. `page_size` is part of the
    foreign key `quarantine` keeps against `l0_pages`."""

    record: dict
    page: int
    page_size: int
    fetched_at: datetime
    position: int
    source_url: str


def read_window(
    conn: psycopg.Connection,
    *,
    day_window: str,
    source: str = SOURCE_BDNS,
    endpoint: str = bdns.GRANTS_ENDPOINT,
) -> list[L0Record]:
    """The records of the current snapshot, in page and position order.

    Raises `IrreconcilableCoverage` rather than return a list that does not add
    up, and `AlteredContent` if `content` is not text. Unlike `coverage`, a
    window never ingested gives `[]`. It recounts instead of trusting the
    `records` column. The transaction is the caller's."""
    snapshot = _current_snapshot(
        conn, day_window=day_window, source=source, endpoint=endpoint, with_content=True
    )
    if snapshot is None:
        return []

    records: list[L0Record] = []
    for row in snapshot.rows:
        assert isinstance(row, _CurrentRowWithContent)  # asked with `with_content=True`
        if not isinstance(row.content, str):
            raise AlteredContent(
                f"page {row.page} of {day_window!r} comes back from the database "
                f"as {type(row.content).__name__} and not as text: the 'content' "
                f"column stores a reinterpreted value (jsonb?) and not bytes, so "
                f"what it claims to hold cannot be trusted"
            )
        for position, record in enumerate(json.loads(row.content)):
            records.append(
                L0Record(
                    record=record,
                    page=row.page,
                    # Of the current snapshot: a window can hold several sizes.
                    page_size=snapshot.page_size,
                    fetched_at=row.fetched_at,
                    position=position,
                    source_url=row.source_url,
                )
            )

    if len(records) != snapshot.records:
        raise IrreconcilableCoverage(
            f"window {day_window!r} declares {snapshot.records} records in its "
            f"current snapshot, but the list built from 'content' has "
            f"{len(records)}: the column that counts coverage does not describe "
            f"what is stored (see `AlteredContent`)"
        )
    return records


class DeclaredTotal(NamedTuple):
    """What the source declared for a window: the snapshot's total, the newest
    `fetched_at` of its pages, and `previous_total`.

    `previous_total` is the total of the newest observation older than the oldest
    page of the snapshot, or `None`: the fallback anchor of the shrinkage check
    for a window no projection has recorded yet."""

    total_elements: int
    observed_at: datetime
    previous_total: int | None


def current_declared_total(
    conn: psycopg.Connection,
    *,
    day_window: str,
    source: str = SOURCE_BDNS,
    endpoint: str = bdns.GRANTS_ENDPOINT,
) -> DeclaredTotal | None:
    """The window's `DeclaredTotal`, or `None` if it has no observation. Raises
    `IrreconcilableCoverage` if the snapshot does not add up.

    A walk that moves the total rewrites every page it reaches, so what is older
    than the oldest page of the snapshot is the state it replaced. The
    transaction is the caller's."""
    snapshot = _current_snapshot(conn, day_window=day_window, source=source, endpoint=endpoint)
    if snapshot is None:
        return None
    with conn.cursor() as cur:
        cur.execute(
            sql.SQL(
                "SELECT total_elements FROM {t} "
                "WHERE source = %s AND endpoint = %s AND day_window = %s "
                "AND fetched_at < %s "
                "ORDER BY fetched_at DESC, id DESC LIMIT 1"
            ).format(t=sql.Identifier(TABLE_NAME)),
            (source, endpoint, day_window, min(f.fetched_at for f in snapshot.rows)),
        )
        previous = cur.fetchone()
    return DeclaredTotal(
        snapshot.total_elements,
        max(f.fetched_at for f in snapshot.rows),
        None if previous is None else previous[0],
    )


def observations_of(
    conn: psycopg.Connection,
    *,
    day_window: str,
    ids: Collection[int],
    source: str = SOURCE_BDNS,
    endpoint: str = bdns.GRANTS_ENDPOINT,
) -> dict[int, datetime] | None:
    """The `fetched_at` of the page holding each of `ids` in the window's
    snapshot; absent ids are left out. An id on two pages takes the later one.

    `None` if the window has no observation or does not add up, which the caller
    must tell from "not held" (`UnreadableForeignDay`). Pages past the end do not
    count. The transaction is the caller's."""
    try:
        snapshot = _current_snapshot(
            conn,
            day_window=day_window,
            source=source,
            endpoint=endpoint,
            with_content=True,
        )
    except IrreconcilableCoverage:
        return None
    if snapshot is None:
        return None

    wanted = set(ids)
    seen_at: dict[int, datetime] = {}
    for row in snapshot.rows:
        assert isinstance(row, _CurrentRowWithContent)  # asked with `with_content=True`
        for record in json.loads(row.content):
            id_ = bdns.grant_id_of(record)
            if id_ is not None and id_ in wanted:
                seen_at[id_] = row.fetched_at
    return seen_at
