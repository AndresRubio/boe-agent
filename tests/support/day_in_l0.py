"""The fixture's day (`grants_server`) put into L0, and the least needed to project it."""

from datetime import date, datetime, timezone

from boe_agent.db import versioned_grants, quarantine, redacted_pages, taxonomies
from boe_agent.db.versioned_grants import L0Provenance
from boe_agent.sources import bdns
from boe_agent.sources.bdns import is_natural_person
from boe_agent.parsing.grants import Grant
from tests.support import grants_server
from tests.support.grants import load, parse_all

DAY_WINDOW = grants_server.DAY.isoformat()
#: A second day, for scenarios that need a small one: shrinkage is judged as a percentage.
SMALL_WINDOW = "2026-09-04"
PAGE_SIZE = 200
#: The L0 instant given to hand seeded rows.
L0_INSTANT = datetime(2026, 9, 3, 12, tzinfo=timezone.utc)
SOURCE_URL_BASE = (
    "https://www.infosubvenciones.es/bdnstrans/api/concesiones/busqueda"
    "?page={page}&pageSize=200&fechaDesde=03%2F09%2F2026&fechaHasta=03%2F09%2F2026"
)

#: "SUBVENCIÓN Y ENTREGA DINERARIA SIN CONTRAPRESTACIÓN " in `instruments.json`, held by 289
#: of the day's 291 organisation records, so leaving it out forces a mass quarantine.
GRANT_INSTRUMENT_ID = 1


def save_page(
    conn, *, day_window: str, page: int, page_size: int, total: int, records: list[dict]
) -> None:
    """Writes an L0 page as the fetch does: natural persons left out and counted. No commit."""
    survivors = [r for r in records if not is_natural_person(r)]
    redacted_pages.save_page(
        conn,
        source=redacted_pages.SOURCE_BDNS,
        endpoint=bdns.GRANTS_ENDPOINT,
        day_window=day_window,
        page_size=page_size,
        page=page,
        total_elements=total,
        records=survivors,
        discarded=len(records) - len(survivors),
        source_url=SOURCE_URL_BASE.format(page=page),
    )


def load_fixture_into_l0(
    conn, *, page_size: int = PAGE_SIZE, records: list[dict] | None = None
) -> None:
    """Puts the pages of the fixture's day in L0, or of `records`, a variant of them."""
    if records is None:
        records = grants_server.day_records()
    for page, start in enumerate(range(0, len(records), page_size)):
        save_page(
            conn,
            day_window=DAY_WINDOW,
            page=page,
            page_size=page_size,
            total=len(records),
            records=records[start : start + page_size],
        )


def last_page_of(conn, day_window: str) -> datetime:
    """The `fetched_at` of the window's last observation. It rolls back, so commit first."""
    with conn.cursor() as cur:
        cur.execute("SELECT max(fetched_at) FROM l0_pages WHERE day_window = %s", (day_window,))
        (seen,) = cur.fetchone()
    conn.rollback()
    return seen


def load_instrument_taxonomy(
    conn,
    *,
    exclude_ids: frozenset[int] = frozenset(),
    redact: dict[int, str] | None = None,
) -> None:
    """Loads the `instruments` taxonomy without `exclude_ids`, with any description `redact`
    gives for an id."""
    records = [
        {**r, "descripcion": (redact or {}).get(r["id"], r["descripcion"])}
        for r in load("instruments.json")
        if r["id"] not in exclude_ids
    ]
    taxonomies.load(conn, "instruments", records, source_url="https://fixture/instruments")


def sample_grant(*, id_: int, grant_date: date) -> Grant:
    """A valid parsed grant from a fixture record, with this `id` and `grant_date`."""
    template = next(
        r for r in grants_server.day_records() if not is_natural_person(r)
    )
    (grant,) = parse_all(
        [{**template, "id": id_, "fechaConcesion": grant_date.isoformat()}]
    )
    return grant


def unexpected_rejection(rejection) -> None:
    """The `quarantine_record` for seeding a grant known to be valid."""
    raise AssertionError(f"unexpected quarantine of {rejection!r}")


def seed_current(conn, *, id_: int, grant_date: date, day_window: str) -> int:
    """Seeds in L1 a current version that L0 does not back, commits and returns its
    `version_id`, which tells this row from one reinserted with the same values."""
    grant = sample_grant(id_=id_, grant_date=grant_date)
    versioned_grants.save_grants(
        conn,
        day_window=day_window,
        grants=[grant],
        provenance_by_id={grant.id: L0Provenance("https://fixture/manual", L0_INSTANT)},
        quarantine_record=unexpected_rejection,
        quarantined_ids=(),
        consented_tombstones=0,
    )
    conn.commit()
    with conn.cursor() as cur:
        cur.execute("SELECT version_id FROM grants WHERE id = %s", (id_,))
        ((version_id,),) = cur.fetchall()
    return version_id


def load_small_day_into_l0(
    conn, *, day_window: str, count_rows: int, discarded: int = 0
) -> list[int]:
    """Writes and commits a new one page observation of `day_window` holding the first
    `count_rows` organisation records of the fixture, and returns their ids.

    `discarded` are declared natural persons L0 does not keep, so the snapshot adds up.
    Calling it again with fewer rows is a window that shrinks.
    """
    records = [
        {**r, "fechaConcesion": day_window}
        for r in grants_server.day_records()
        if not is_natural_person(r)
    ][:count_rows]
    redacted_pages.save_page(
        conn,
        source=redacted_pages.SOURCE_BDNS,
        endpoint=bdns.GRANTS_ENDPOINT,
        day_window=day_window,
        page_size=PAGE_SIZE,
        page=0,
        total_elements=len(records) + discarded,
        records=records,
        discarded=discarded,
        source_url=SOURCE_URL_BASE.format(page=0),
    )
    conn.commit()
    return [r["id"] for r in records]


def last_sequence_value(conn) -> int:
    """The quarantine id sequence's last value. An `ON CONFLICT DO NOTHING` that inserts
    nothing still consumes one, which a row count does not show."""
    with conn.cursor() as cur:
        cur.execute("SELECT last_value FROM quarantine_id_seq")
        (value,) = cur.fetchone()
    return value


def load_l0_with_a_nul_in_one_call(conn, *, page_size: int = PAGE_SIZE) -> int:
    """`load_fixture_into_l0` with a NUL byte in the first organisation's `call_title`, and
    returns that record's id.

    The parser does not check for NUL, so the store rejects it: the way to get a `Rejection`
    from the store without writing SQL.
    """
    records = grants_server.day_records()
    contaminated_id = next(r["id"] for r in records if not is_natural_person(r))
    records = [
        {**r, "convocatoria": r["convocatoria"] + "\x00"} if r["id"] == contaminated_id else r
        for r in records
    ]
    load_fixture_into_l0(conn, page_size=page_size, records=records)
    return contaminated_id


def _quarantine_row(conn, quarantine_id: int) -> quarantine.QuarantineRow:
    """A quarantine row by id, open or closed, which `quarantine_pending` would not return."""
    columns = ", ".join(quarantine.QuarantineRow._fields)
    with conn.cursor() as cur:
        cur.execute(f"SELECT {columns} FROM quarantine WHERE id = %s", (quarantine_id,))
        return quarantine.QuarantineRow(*cur.fetchone())


def require_replaced(conn, quarantine_id: int) -> None:
    """Closed as replaced, with the note after its `detail`, and not as accepted."""
    row = _quarantine_row(conn, quarantine_id)
    assert row.resolved_at is not None, f"row {quarantine_id} is still open"
    assert row.detail.endswith(quarantine.REPLACED_NOTE), row.detail


def require_accepted(conn, quarantine_id: int) -> None:
    """Closed as accepted: `resolved_at` set and no replaced note."""
    row = _quarantine_row(conn, quarantine_id)
    assert row.resolved_at is not None, f"row {quarantine_id} is still open"
    assert quarantine.REPLACED_NOTE not in row.detail, row.detail
