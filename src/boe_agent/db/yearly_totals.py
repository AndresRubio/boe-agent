"""One fiscal year's totals in L1, and what quarantine withholds from it, to
reconcile against the yearly aggregate of BDNS.

- Sums `aid_equivalent`, never `face_amount`, and joins by NIF or `idPersona`,
  never by name.
- Reads only. The transaction is the caller's.
"""

import json
from datetime import date
from decimal import Decimal
from typing import NamedTuple

import psycopg

from boe_agent.db.versioned_grants import TABLE_NAME
from boe_agent.db.quarantine import QUARANTINE
from boe_agent.db.redacted_pages import TABLE_NAME as L0_TABLE
from boe_agent.domain.share import Share
from boe_agent.domain.nif import extract_nif


class L1Total(NamedTuple):
    """What L1 holds for one key and year.

    `person_ids` shows whether the `idPersona` of `grandesbeneficiarios` and of
    `concesiones/busqueda` are one identifier."""

    aid_equivalent: Decimal
    grants: int
    person_ids: tuple[int, ...]


class L1Totals(NamedTuple):
    """The totals of a year by the two keys allowed. Never by name."""

    fiscal_year: int
    by_nif: dict[str, L1Total]
    by_person_id: dict[int, L1Total]


class WithheldCell(NamedTuple):
    """A pending quarantine row (the latest of its record), resolved against the
    raw L0 record it points to.

    `quarantine` stores only a reference. A missing value is not zero: the record
    could not be normalised. The name is never carried, only the NIF read from
    it."""

    day_window: str
    invariant: str
    nif: str | None
    person_id: int | None
    aid_equivalent: Decimal | None


def withheld_population_name(fiscal_year: int) -> str:
    """One row per record: the latest, and none for a record L1 already holds in
    its own cell (`quarantine_retention`)."""
    return (
        f"pending quarantine rows with window in {fiscal_year} (the latest of "
        f"each record, without those with a current grant in their same cell)"
    )


class QuarantineRetention(NamedTuple):
    """What we withhold from a year, with its coverage attached.

    It stores the cells and no counts, so a figure cannot be handed over without
    its denominator. Its rows and those of the aggregate are two populations."""

    fiscal_year: int
    cells: tuple[WithheldCell, ...]

    @property
    def population(self) -> str:
        return withheld_population_name(self.fiscal_year)

    @property
    def rows(self) -> int:
        """The denominator of everything published here."""
        return len(self.cells)

    @property
    def day_windows(self) -> tuple[str, ...]:
        """The days of the year with a withheld row, which shows whether the loss
        is concentrated."""
        return tuple(sorted({c.day_window for c in self.cells}))

    @property
    def money(self) -> Decimal:
        """The withheld euros that could be read. See
        `with_readable_amount_share` for what could not."""
        return sum(
            (c.aid_equivalent for c in self.cells if c.aid_equivalent is not None),
            Decimal(0),
        )

    @property
    def with_readable_amount_share(self) -> Share:
        return Share(
            sum(1 for c in self.cells if c.aid_equivalent is not None),
            self.rows,
            self.population,
        )

    @property
    def attributable_share(self) -> Share:
        """Rows with both a key and an amount. Below 100 % there is withheld money
        that no entity is charged with."""
        return Share(
            sum(
                1
                for c in self.cells
                if c.aid_equivalent is not None
                and (c.nif is not None or c.person_id is not None)
            ),
            self.rows,
            self.population,
        )

    @property
    def by_nif(self) -> dict[str, Decimal]:
        return self._index(lambda c: c.nif)

    @property
    def by_person_id(self) -> dict[int, Decimal]:
        return self._index(lambda c: c.person_id)

    def _index(self, key_of) -> dict:
        index: dict = {}
        for cell in self.cells:
            key = key_of(cell)
            if key is None or cell.aid_equivalent is None:
                continue
            index[key] = index.get(key, Decimal(0)) + cell.aid_equivalent
        return index

    def withheld_from(self, *, nif: str | None, person_id: int | None) -> Decimal:
        """The withheld euros of one entity. NIF rules and `idPersona` only
        rescues: the two endpoints' keys are not proven to be one identifier.
        A 0 is measured, qualified by `attributable_share`."""
        if nif is not None:
            return self.by_nif.get(nif, Decimal(0))
        if person_id is not None:
            return self.by_person_id.get(person_id, Decimal(0))
        return Decimal(0)


def _require_aggregate_transaction(conn: psycopg.Connection, function: str) -> None:
    """Raise `RuntimeError` under autocommit: the transaction is the caller's.

    Not `require_transaction`, which raises `ValueError`: tests pin this one."""
    if conn.autocommit:
        raise RuntimeError(
            f"{function} needs a connection with autocommit=False: the caller "
            f"opens and closes the transaction"
        )


def l1_totals(conn: psycopg.Connection, *, fiscal_year: int) -> L1Totals:
    """The current totals of `fiscal_year` (the year of `grant_date`) by NIF and
    by `idPersona`. `RuntimeError` under autocommit."""
    _require_aggregate_transaction(conn, "l1_totals")
    since = date(fiscal_year, 1, 1)
    until = date(fiscal_year + 1, 1, 1)
    with conn.cursor() as cur:
        cur.execute(
            f"""
            SELECT beneficiary_nif,
                   person_id,
                   sum(aid_equivalent),
                   count(*)
              FROM {TABLE_NAME}
             WHERE valid_to IS NULL
               AND grant_date >= %s
               AND grant_date < %s
             GROUP BY beneficiary_nif, person_id
            """,
            (since, until),
        )
        rows = cur.fetchall()

    by_nif: dict[str, L1Total] = {}
    by_person_id: dict[int, L1Total] = {}
    for nif, person_id, total, grants in rows:
        if nif is not None:
            _accumulate(by_nif, nif, total, grants, person_id)
        _accumulate(by_person_id, person_id, total, grants, person_id)
    return L1Totals(
        fiscal_year=fiscal_year, by_nif=by_nif, by_person_id=by_person_id
    )


def _accumulate(destination: dict, key, total: Decimal, grants: int, person_id: int):
    """Add to `destination[key]`: one NIF can come under several `idPersona`."""
    prior = destination.get(key)
    if prior is None:
        destination[key] = L1Total(total, grants, (person_id,))
        return
    destination[key] = L1Total(
        prior.aid_equivalent + total,
        prior.grants + grants,
        prior.person_ids + (person_id,),
    )


#: Identifies a record in `quarantine` (alias `q`): its `origin_id`, else its L0
#: coordinates. `v_coverage` (0032) holds the same key; a test ties the two.
_QUARANTINED_RECORD_KEY = (
    "coalesce('id:' || q.origin_id, 'l0:' || q.page_size || '/' || q.page"
    " || '/' || q.fetched_at || '/' || q.position)"
)


def quarantine_retention(
    conn: psycopg.Connection, *, fiscal_year: int
) -> QuarantineRetention:
    """What `quarantine` withholds from `fiscal_year`, resolved against L0.

    One cell per record, from its latest pending row, leaving out a record whose
    current version is in the same reconciliation cell. A record without a
    readable amount or key is counted but not attributed. `RuntimeError` under
    autocommit."""
    _require_aggregate_transaction(conn, "quarantine_retention")
    since = f"{fiscal_year:04d}-01-01"
    until = f"{fiscal_year + 1:04d}-01-01"
    with conn.cursor() as cur:
        cur.execute(
            f"""
            SELECT c.day_window,
                   c.invariant,
                   l.id,
                   c.position,
                   live.beneficiary_nif,
                   live.person_id
              FROM (SELECT DISTINCT ON (q.day_window, {_QUARANTINED_RECORD_KEY}) q.*
                      FROM {QUARANTINE} q
                     WHERE q.resolved_at IS NULL
                       AND q.day_window >= %s
                       AND q.day_window <  %s
                     ORDER BY q.day_window, {_QUARANTINED_RECORD_KEY},
                              q.fetched_at DESC, q.id DESC) c
              JOIN {L0_TABLE} l
                ON  l.source     = c.source
                AND l.endpoint   = c.endpoint
                AND l.day_window    = c.day_window
                AND l.page_size  = c.page_size
                AND l.page     = c.page
                AND l.fetched_at = c.fetched_at
              LEFT JOIN LATERAL (
                   SELECT v.beneficiary_nif, v.person_id
                     FROM {TABLE_NAME} v
                    WHERE v.id = c.origin_id
                      AND v.valid_to IS NULL
                      AND v.grant_date >= %s
                      AND v.grant_date <  %s
                    LIMIT 1
             ) live ON true
             ORDER BY c.id
            """,
            (since, until, date.fromisoformat(since), date.fromisoformat(until)),
        )
        rows = cur.fetchall()
        positions: dict[int, set[int]] = {}
        for _, _, l0_id, position, _, _ in rows:
            positions.setdefault(l0_id, set()).add(position)
        records = _l0_records(cur, positions)

    cells = []
    for day_window, invariant, l0_id, position, current_nif, current_person_id in rows:
        record = records.get((l0_id, position), {})
        beneficiary = record.get("beneficiario")
        cell = WithheldCell(
            day_window=day_window,
            invariant=invariant,
            nif=extract_nif(beneficiary) if isinstance(beneficiary, str) else None,
            person_id=_integer(record.get("idPersona")),
            aid_equivalent=_euros_or_none(record.get("ayudaEquivalente")),
        )
        if not _in_current_cell(cell, current_nif, current_person_id):
            cells.append(cell)
    return QuarantineRetention(fiscal_year=fiscal_year, cells=tuple(cells))


def _l0_records(
    cur: psycopg.Cursor, positions: dict[int, set[int]]
) -> dict[tuple[int, int], dict]:
    """The raw record at each requested `(l0_pages id, position)`, numbers as the
    text L0 holds. A position past its page is absent.

    Pages are decoded here because `::jsonb` rejects some that L0 holds (a NUL,
    a `NaN`, half a UTF-16 pair)."""
    records = {}
    for l0_id, requested in positions.items():
        cur.execute(f"SELECT content FROM {L0_TABLE} WHERE id = %s", (l0_id,))
        row = cur.fetchone()
        assert row is not None  # `l0_id` comes from a JOIN, and nothing is deleted
        page = json.loads(row[0], parse_float=str, parse_int=str)
        for position in requested:
            if position < len(page):
                records[l0_id, position] = page[position]
    return records


def _in_current_cell(
    cell: WithheldCell, current_nif: str | None, current_person_id: int | None
) -> bool:
    """Whether the current version (`None, None` if there is none) falls in the
    same reconciliation cell as `cell`: its NIF, else its `idPersona`, as in
    `withheld_from`."""
    if cell.nif is not None:
        return current_nif == cell.nif
    if cell.person_id is not None:
        return current_person_id == cell.person_id
    return False


def _integer(value: object) -> int | None:
    """The integer `value` writes as text, or `None`."""
    try:
        return int(value) if isinstance(value, str) else None
    except ValueError:
        return None


def _euros_or_none(value: object) -> Decimal | None:
    """The amount, or `None` if absent or unreadable, which is normal in
    quarantine and shows in `with_readable_amount_share`."""
    if not isinstance(value, str):
        return None
    try:
        euros = Decimal(value)
    except ArithmeticError:
        return None
    # A summed `NaN` would turn the whole year into `NaN`.
    return euros if euros.is_finite() else None
