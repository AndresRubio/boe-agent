"""Reconciles L1's totals per entity against `grandesbeneficiarios`, summing
`aid_equivalent`, and publishes its coverage with a denominator.

The column is deliberate: `ayudaETotal` matches the sum of `ayudaEquivalente` to
the cent in 19 of 19 (entity, year) cells measured, and that of `face_amount` in
17 of 19. Each row of the aggregate is one (entity, fiscal year) and carries no
NIF field: the NIF is the first token of `beneficiary`.

No count without its denominator, "could not compare" is never zero, nothing is
matched by name (the keys are the NIF and `idPersona`), and no discrepancy without
the share our own quarantine explains.
"""

from __future__ import annotations

from decimal import Decimal
from typing import NamedTuple

import psycopg

from boe_agent.db.versioned_grants import TABLE_NAME
from boe_agent.db.quarantine import QUARANTINE
from boe_agent.db.yearly_totals import (
    QuarantineRetention,
    L1Totals,
    quarantine_retention,
    l1_totals,
)
from boe_agent.domain.share import Share
from boe_agent.db.redacted_pages import TABLE_NAME as L0_TABLE
from boe_agent.domain.commitments import COMMITMENTS_LABEL
from boe_agent.domain.errors import IngestError
from boe_agent.sources import bdns
from boe_agent.domain.nif import extract_nif

#: The four states of a row of the aggregate. Every row falls in exactly one.
MATCHES = "matches"
DISAGREES = "disagrees"
NO_COUNTERPART = "no counterpart in L1"
NO_KEY = "no key to cross on"

#: The only two keys allowed for crossing: an entity's name is not one.
NIF_KEY = "nif"
PERSON_ID_KEY = "person_id"


class EmptyPopulation(IngestError):
    """The aggregate brought no row of the fiscal year asked for.

    It covers 2022-2026, so a year in that range with no rows is a source failure.
    With denominator zero every share would read like a source that is down.
    """


class InconsistentCell(IngestError):
    """A cell claims both that it had no key to cross on and that L1 matched it."""


class _BaseCell(NamedTuple):
    """The fields of `Cell`, apart because `NamedTuple` forbids redefining `__new__`."""

    nif: str | None
    person_id: int | None
    fiscal_year: int
    source: Decimal
    l1: Decimal | None
    key: str | None
    person_id_in_l1: bool | None
    withheld: Decimal | None


class Cell(_BaseCell):
    """A row of the aggregate resolved against L1.

    `l1 is None` means no counterpart, unlike `Decimal(0)`, which says L1 holds
    zero euros for it. `withheld is None` means no key to attribute quarantine
    with, unlike a looked-up 0. It has no default, so nobody can skip the lookup.
    """

    __slots__ = ()

    def __new__(
        cls, nif, person_id, fiscal_year, source, l1, key, person_id_in_l1, withheld
    ):
        cell = super().__new__(
            cls,
            nif,
            person_id,
            fiscal_year,
            source,
            l1,
            key,
            person_id_in_l1,
            withheld,
        )
        if key is None and l1 is not None:
            raise InconsistentCell(
                f"a cell of fiscal year {fiscal_year} says it has no key to cross "
                f"on and yet carries an L1 total ({l1}): one of the two is false"
            )
        if (key is None) != (withheld is None):
            raise InconsistentCell(
                f"a cell of fiscal year {fiscal_year} has key={key!r} and "
                f"withheld={withheld!r}: with a key, what our quarantine withholds "
                f"is measured and is at least zero; without one nothing can be "
                f"attributed to it"
            )
        return cell

    @classmethod
    def _make(cls, iterable):
        # NamedTuple's `_make` and `_replace` bypass `__new__` and its check.
        return cls(*iterable)

    @property
    def state(self) -> str:
        """Derived, never stored, so a cell cannot be labelled against its content."""
        if self.key is None:
            return NO_KEY
        if self.l1 is None:
            return NO_COUNTERPART
        return MATCHES if self.l1 == self.source else DISAGREES

    @property
    def difference(self) -> Decimal | None:
        """`source - l1`, or `None` with no counterpart.

        Subtracting from an absence would pass the whole amount off as a
        difference and top the list with entities never compared.
        """
        return None if self.l1 is None else self.source - self.l1

    @property
    def unretained_difference(self) -> Decimal | None:
        """The part of the difference our quarantine does not explain.

        It can be negative, and is published so: L1 then holds grants of that
        entity that the aggregate does not count.
        """
        difference = self.difference
        if difference is None:
            return None
        # A counterpart implies a key, and a key makes `__new__` require `withheld`.
        assert self.withheld is not None
        return difference - self.withheld

    def line(self) -> str:
        """This cell's line in the report, always with what quarantine withholds."""
        head = f"    {self.nif or self.person_id}: source {self.source}"
        if self.l1 is None:
            return (
                f"{head} - L1 has nothing of theirs; "
                f"withheld in our quarantine {self.withheld}"
            )
        return (
            f"{head} - L1 {self.l1} = {self.difference}; "
            f"withheld in our quarantine {self.withheld}, "
            f"unexplained {self.unretained_difference}"
        )


def _difference_size(cell: Cell) -> Decimal:
    """`abs(difference)` of a disagreeing cell, the sort key of the report."""
    difference = cell.difference
    assert difference is not None  # a disagreeing cell has a counterpart
    return abs(difference)


class ReconciliationResult(NamedTuple):
    """A reconciliation with its coverage attached: one cell per row of the population.

    No count is stored and every `Share` divides by the whole population. There is
    no "reconciles" flag: with L1 empty there are no discrepancies and no coverage,
    so `report()` prints all four states. `retention` has no default.
    """

    population: str
    fiscal_year: int
    cells: tuple[Cell, ...]
    retention: QuarantineRetention

    # ------------------------------------------------ the four states

    def _with_state(self, state: str) -> tuple[Cell, ...]:
        return tuple(c for c in self.cells if c.state == state)

    @property
    def rows(self) -> int:
        """The denominator of everything published here."""
        return len(self.cells)

    @property
    def matching(self) -> tuple[Cell, ...]:
        return self._with_state(MATCHES)

    @property
    def discrepancies(self) -> tuple[Cell, ...]:
        return self._with_state(DISAGREES)

    @property
    def without_counterpart(self) -> tuple[Cell, ...]:
        """Rows whose entity has no current grant in L1 for that year: all of them
        when L1 is not loaded.
        """
        return self._with_state(NO_COUNTERPART)

    @property
    def without_key(self) -> tuple[Cell, ...]:
        return self._with_state(NO_KEY)

    # -------------------------------------------------------- the shares

    @property
    def source_money(self) -> Decimal:
        """The `ayudaETotal` of the whole population, the money denominator."""
        return sum((c.source for c in self.cells), Decimal(0))

    @property
    def with_extractable_nif_share(self) -> Share:
        """Rows whose `beneficiary` yields a Spanish NIF: 32,665 of 32,934 =
        99.183 % over fiscal year 2025.
        """
        return Share(
            sum(1 for c in self.cells if c.nif is not None), self.rows, self.population
        )

    @property
    def money_with_extractable_nif_share(self) -> Share:
        """The same share in euros: the 269 rows of 2025 with no NIF carry
        387,541,216.28 €.
        """
        return Share(
            sum((c.source for c in self.cells if c.nif is not None), Decimal(0)),
            self.source_money,
            self.population,
        )

    @property
    def crossed_by_person_id_share(self) -> Share:
        """Rows crossed by `idPersona` for lack of a NIF, never added to the NIF ones."""
        return Share(
            sum(1 for c in self.cells if c.key == PERSON_ID_KEY),
            self.rows,
            self.population,
        )

    @property
    def covered_share(self) -> Share:
        """Coverage: rows that could be compared with something in L1."""
        return Share(
            sum(1 for c in self.cells if c.l1 is not None), self.rows, self.population
        )

    @property
    def covered_money_share(self) -> Share:
        return Share(
            sum((c.source for c in self.cells if c.l1 is not None), Decimal(0)),
            self.source_money,
            self.population,
        )

    @property
    def reconciled_share(self) -> Share:
        """Rows that match to the cent, over the whole population."""
        return Share(len(self.matching), self.rows, self.population)

    @property
    def reconciled_money_share(self) -> Share:
        return Share(
            sum((c.source for c in self.matching), Decimal(0)),
            self.source_money,
            self.population,
        )

    @property
    def person_id_coherence_share(self) -> Share:
        """Of the rows crossed by NIF with a counterpart, how many carry an
        `idPersona` that L1 ties to that NIF.

        The `idPersona` rescue assumes both endpoints use the same identifier,
        which is unmeasured. This checks it on every run, where both keys exist.
        """
        candidates = [c for c in self.cells if c.person_id_in_l1 is not None]
        return Share(
            sum(1 for c in candidates if c.person_id_in_l1),
            len(candidates),
            f"rows of {self.population} crossed by NIF with a counterpart",
        )

    # ------------------------------------- what we withhold

    @property
    def with_retention(self) -> tuple[Cell, ...]:
        """Cells our quarantine takes euros from, those with no counterpart included."""
        return tuple(c for c in self.cells if c.withheld)

    @property
    def discrepancies_with_retention_share(self) -> Share:
        """Rows that disagree and have our quarantine behind them.

        Over the whole population: over the discrepancies alone, one crossed row
        would read as the quarantine explaining 100 %.
        """
        return Share(
            sum(1 for c in self.discrepancies if c.withheld),
            self.rows,
            self.population,
        )

    @property
    def withheld_money_share(self) -> Share:
        """The year's euros that sit in our quarantine and not in L1."""
        return Share(
            sum((c.withheld for c in self.cells if c.withheld), Decimal(0)),
            self.source_money,
            self.population,
        )

    def report(self) -> str:
        """The report: all four states, coverage before discrepancies.

        It lists the 20 largest discrepancies and, before them, retained rows never
        compared. It ends with `COMMITMENTS_LABEL`: these are awards, not payments.
        """
        retained_without_comparing = tuple(
            c for c in self.with_retention if c.l1 is None
        )
        largest = sorted(
            self.discrepancies, key=_difference_size, reverse=True
        )[:20]
        return "\n".join(
            [
                f"Reconciliation of fiscal year {self.fiscal_year} against "
                f"grandesbeneficiarios, summing aid_equivalent.",
                f"Population: {self.population} -- {self.rows} rows, "
                f"{self.source_money} € declared by the source.",
                f"  with extractable NIF:     {_share(self.with_extractable_nif_share)}",
                f"  of the money, with NIF:   "
                f"{_share(self.money_with_extractable_nif_share)}",
                f"  rescued by idPersona:     "
                f"{_share(self.crossed_by_person_id_share)}",
                f"  NO COUNTERPART IN L1:     {len(self.without_counterpart)} "
                f"of {self.rows}",
                f"  no key to cross on:       {len(self.without_key)} of {self.rows}",
                f"  COVERAGE (compared):      {_share(self.covered_share)}",
                f"  money coverage:           {_share(self.covered_money_share)}",
                f"  MATCH to the cent:        {_share(self.reconciled_share)}",
                f"  of the money, matches:    {_share(self.reconciled_money_share)}",
                f"  disagree:                 {len(self.discrepancies)} "
                f"of {self.rows}",
                f"  idPersona coherence:      "
                f"{_share(self.person_id_coherence_share)}",
                f"OUR QUARANTINE for fiscal year {self.fiscal_year}: what is "
                f"missing from L1 because of us, not of BDNS.",
                f"Population: {self.retention.population} -- "
                f"{self.retention.rows} rows over "
                f"{len(self.retention.day_windows)} days, "
                f"{self.retention.money} € readable.",
                f"  with a readable amount:   "
                f"{_share(self.retention.with_readable_amount_share)}",
                f"  attributable to entity:   "
                f"{_share(self.retention.attributable_share)}",
                f"  of the money, withheld:   "
                f"{_share(self.withheld_money_share)}",
                # Not "disagree:", which must appear on the count line only.
                f"  disagreeing AND withheld: "
                f"{_share(self.discrepancies_with_retention_share)}",
                f"  withheld, not compared:   {len(retained_without_comparing)} "
                f"of {self.rows}",
                *[c.line() for c in retained_without_comparing[:20]],
                *[c.line() for c in largest],
                COMMITMENTS_LABEL,
            ]
        )


def _share(share: Share) -> str:
    """A share on one line with its denominator, never 0 % over an empty population."""
    percentage = share.percentage
    seen = "no denominator" if percentage is None else f"{percentage:.3f} %"
    return f"{share.numerator} of {share.denominator} ({seen})"


def population_name(fiscal_year: int) -> str:
    return f"grandesbeneficiarios rows with ejercicio={fiscal_year}"


def reconcile(
    rows: list[dict],
    *,
    fiscal_year: int,
    totals: L1Totals,
    retention: QuarantineRetention,
) -> ReconciliationResult:
    """Cross the aggregate's `rows` with L1's `totals`. Pure.

    `rows` holds every fiscal year, because the API drops its year parameter, so
    the split happens here. An empty `retention` is a valid answer; it has no
    default so that no result exists without looking.
    """
    if totals.fiscal_year != fiscal_year:
        raise ValueError(
            f"L1's totals are for fiscal year {totals.fiscal_year} and the "
            f"reconciliation asked for {fiscal_year}"
        )
    if retention.fiscal_year != fiscal_year:
        raise ValueError(
            f"the quarantine retention is for fiscal year {retention.fiscal_year} "
            f"and the reconciliation asked for {fiscal_year}: discounting one "
            f"year's quarantine from another's gap would invent explanations"
        )
    in_fiscal_year = [f for f in rows if f.get("ejercicio") == fiscal_year]
    if not in_fiscal_year:
        raise EmptyPopulation(
            f"the aggregate brings no row with ejercicio={fiscal_year}: a "
            f"reconciliation with no population is not one with zero coverage, it "
            f"is one that has not been done"
        )
    return ReconciliationResult(
        population=population_name(fiscal_year),
        fiscal_year=fiscal_year,
        cells=tuple(_resolve(f, totals, retention) for f in in_fiscal_year),
        retention=retention,
    )


def _resolve(
    row: dict, totals: L1Totals, retention: QuarantineRetention
) -> Cell:
    """One row of the aggregate against L1's totals.

    The NIF rules and `idPersona` only rescues. A row with a NIF that L1 lacks has
    no counterpart and is not retried by `idPersona`: the two are not measured to
    be the same identifier across these endpoints.
    """
    beneficiary = row.get("beneficiario")
    nif = extract_nif(beneficiary) if isinstance(beneficiary, str) else None
    person_id = row.get("idPersona")
    if not isinstance(person_id, int) or isinstance(person_id, bool):
        person_id = None
    source = _euros(row.get("ayudaETotal"))

    if nif is not None:
        total = totals.by_nif.get(nif)
        return Cell(
            nif=nif,
            person_id=person_id,
            fiscal_year=totals.fiscal_year,
            source=source,
            l1=None if total is None else total.aid_equivalent,
            key=NIF_KEY,
            person_id_in_l1=(
                None
                if total is None or person_id is None
                else person_id in total.person_ids
            ),
            withheld=retention.withheld_from(nif=nif, person_id=None),
        )
    if person_id is not None:
        total = totals.by_person_id.get(person_id)
        return Cell(
            nif=None,
            person_id=person_id,
            fiscal_year=totals.fiscal_year,
            source=source,
            l1=None if total is None else total.aid_equivalent,
            key=PERSON_ID_KEY,
            person_id_in_l1=None,
            withheld=retention.withheld_from(nif=None, person_id=person_id),
        )
    return Cell(
        nif=None,
        person_id=None,
        fiscal_year=totals.fiscal_year,
        source=source,
        l1=None,
        key=None,
        person_id_in_l1=None,
        withheld=None,
    )


def _euros(value: object) -> Decimal:
    """`ayudaETotal` as a `Decimal` through its text, never `Decimal(float)`.

    The float's binary error would stop it matching a `numeric` to the cent.
    """
    if value is None:
        raise ValueError(
            "a grandesbeneficiarios row without 'ayudaETotal': with no amount "
            "there is nothing to reconcile, and a default 0 would make any "
            "entity that L1 also lacks match"
        )
    return Decimal(str(value))


# ------------------------------------------------------------ L1 side

#: Checked before reading, never created: this command applies no migrations.
#: Without `quarantine` a discrepancy could not be checked for its cause.
REQUIRED_TABLES = (TABLE_NAME, QUARANTINE, L0_TABLE)

#: Page size against the real source: 15 pages of about 1 s for 148,916 rows. The
#: pause between requests is `client.DEFAULT_PAUSE`.
PAGE_SIZE = 10000




def reconcile_fiscal_year(
    conn: psycopg.Connection,
    client,
    *,
    fiscal_year: int,
    page_size: int = PAGE_SIZE,
) -> ReconciliationResult:
    """Fetch the whole aggregate and cross it with L1.

    `?fiscal_year=` is silently dropped: asking for 2025 returns the 148,916 rows
    of all five years, not the 32,934 of 2025. The transaction is the caller's.
    """
    rows: list[dict] = []
    bdns.walk_large_beneficiaries(
        client, page_size=page_size, on_receive=rows.extend
    )
    return reconcile(
        rows,
        fiscal_year=fiscal_year,
        totals=l1_totals(conn, fiscal_year=fiscal_year),
        retention=quarantine_retention(conn, fiscal_year=fiscal_year),
    )


USAGE = "usage: python -m boe_agent.commands.reconcile <fiscal year>   (a year, e.g. 2025)"


def _main() -> None:
    """Reconcile one fiscal year and print the report.

    Writes nothing and applies no migrations, since applying them freezes their
    checksums; an incomplete schema exits 2. It sends 15 requests to the source.
    Exits non-zero unless coverage is complete and nothing disagrees.
    """
    import sys

    from boe_agent.db.connection import connect_db
    from boe_agent.db.migrations import IncompleteSchema, require_tables
    from boe_agent.network.client import Client

    if len(sys.argv) != 2 or not (sys.argv[1].isascii() and sys.argv[1].isdigit()):
        raise SystemExit(USAGE)
    fiscal_year = int(sys.argv[1])

    with connect_db() as conn:
        try:
            require_tables(conn, REQUIRED_TABLES)
        except IncompleteSchema as exc:
            print(f"cannot reconcile: {exc}", file=sys.stderr)
            raise SystemExit(2) from exc
        with Client(retries=3, timeout=60.0) as client:
            result = reconcile_fiscal_year(conn, client, fiscal_year=fiscal_year)
        conn.rollback()

    # `report()` prints the per-cell detail: it keeps what is withheld beside each
    # discrepancy.
    print(result.report())
    if result.covered_share.numerator != result.rows:
        raise SystemExit(1)
    if result.discrepancies:
        raise SystemExit(1)


if __name__ == "__main__":
    import sys

    from boe_agent.commands import event_log

    event_log.run_command("reconcile", _main, usage=USAGE, arguments=sys.argv[1:])
