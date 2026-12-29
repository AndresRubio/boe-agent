"""The real records of the fixture, and the calls to the versioned L1 store and its
quarantine with their usual arguments."""

import copy
from collections.abc import Collection, Mapping
from datetime import date, datetime, timezone
from decimal import Decimal
from typing import Any

from boe_agent.db import versioned_grants
from boe_agent.db.versioned_grants import L0Provenance, save_grants
from boe_agent.db.quarantine import put_in_quarantine
from boe_agent.db.redacted_pages import canonical_hash, serialize_canonical
from boe_agent.sources.bdns import is_natural_person
from boe_agent.parsing.grants import HASHED_AS, PARSER_VERSION, Grant

from tests.support.grants import load

DAY_WINDOW = "2026-09-03"
OTHER_WINDOW = "2026-09-04"
SOURCE_URL = (
    "https://www.infosubvenciones.es/bdnstrans/api/concesiones/busqueda"
    "?fechaDesde=03%2F09%2F2026&fechaHasta=03%2F09%2F2026&pageSize=200&page=0"
)

#: The L0 page the quarantine rows point at, which a six column foreign key requires.
FETCHED_AT = "2026-09-03T12:00:00+00:00"

#: The L0 observation instant, for tests where which record is newer does not matter.
L0_INSTANT = datetime(2026, 9, 3, 12, tzinfo=timezone.utc)


def organisations(n: int | None = None) -> list[dict]:
    """The fixture's organisation records, deep copied, since tests mutate the raw record."""
    records = load("grants_2026-09-03.json")["registros"]
    organisations = [r for r in records if not is_natural_person(r)]
    return copy.deepcopy(organisations if n is None else organisations[:n])


class Collector:
    """The tests' `quarantine_record`: it keeps what it was given."""

    def __init__(self):
        self.received: list[versioned_grants.Rejection] = []

    def __call__(self, rejection: versioned_grants.Rejection) -> None:
        self.received.append(rejection)


def save(
    conn,
    grants: list[Grant],
    *,
    day_window: str = DAY_WINDOW,
    quarantine_record=None,
    quarantined_ids: Collection[int] = (),
    consented_tombstones: int = 0,
    provenance_by_id: Mapping[int, L0Provenance] | None = None,
) -> dict:
    return save_grants(
        conn,
        day_window=day_window,
        grants=grants,
        provenance_by_id=(
            {c.id: L0Provenance(SOURCE_URL, L0_INSTANT) for c in grants}
            if provenance_by_id is None
            else provenance_by_id
        ),
        quarantine_record=Collector() if quarantine_record is None else quarantine_record,
        quarantined_ids=quarantined_ids,
        consented_tombstones=consented_tombstones,
    )


def rehash_row(grant: Grant) -> Grant:
    """Recomputes `row_hash` from the row's own values, as `parse` does, to build a
    `reparsed` row. `test_the_tests_rehashing_reproduces_the_parsers` holds it to the parser.
    """
    field_values = {
        field_name: getattr(grant, field_name)
        for field_name in Grant._fields
        if field_name not in ("content_hash", "row_hash")
    }
    hashable_rows = {
        HASHED_AS[name]: str(value) if isinstance(value, (Decimal, date)) else value
        for name, value in field_values.items()
    }
    return grant._replace(
        row_hash=canonical_hash(serialize_canonical([hashable_rows]))
    )


def grant_rows(conn, id_: int | None = None) -> list[dict]:
    """Every version of the grants, in a stable order. `version_id` and `ingested_at` tell
    "wrote nothing" from "rewrote the same"."""
    columns = (
        "version_id",
        "id",
        "grant_code",
        "face_amount",
        "level1",
        "content_hash",
        "row_hash",
        "valid_from",
        "valid_to",
        "ingested_at",
        "parser_version",
    )
    with conn.cursor() as cur:
        query = f"SELECT {', '.join(columns)} FROM grants"
        parameters: tuple = ()
        if id_ is not None:
            query += " WHERE id = %s"
            parameters = (id_,)
        query += " ORDER BY id, version_id"
        cur.execute(query, parameters)
        return [dict(zip(columns, row, strict=True)) for row in cur.fetchall()]


# --- quarantine --------------------------------------------------------------


def insert_l0_page(conn, *, page: int = 0, page_size: int = 200) -> None:
    """The L0 page the quarantine rows of these tests point at."""
    conn.execute(
        "INSERT INTO l0_pages (source, endpoint, day_window, page_size, page, "
        "total_elements, fetched_at, content, content_hash, records, "
        "discarded_records, source_url, parser_version) "
        "VALUES ('bdns', 'concesiones/busqueda', %s, %s, %s, 1, %s, '[]', %s, "
        "1, 0, %s, 'concesiones_l0/1') "
        "ON CONFLICT ON CONSTRAINT l0_pages_grain DO NOTHING",
        (DAY_WINDOW, page_size, page, FETCHED_AT, "c" * 64, SOURCE_URL),
    )


def quarantine_record(conn, **overrides) -> str:
    """`put_in_quarantine` with a valid row, changed by `overrides`."""
    # `Any` because `overrides` may set any field.
    arguments: dict[str, Any] = {
        "source": "bdns",
        "endpoint": "concesiones/busqueda",
        "day_window": DAY_WINDOW,
        "page_size": 200,
        "page": 0,
        "fetched_at": FETCHED_AT,
        "position": 0,
        "origin_id": 156987168,
        "invariant": "unknown_instrument",
        "detail": "instrumento='A TEXT THAT DOES NOT MATCH'",
        "partial": None,
        "parser_version": PARSER_VERSION,
    }
    arguments.update(overrides)
    return put_in_quarantine(conn, **arguments)


def version_by_id(conn) -> dict[int, int]:
    """`id -> version_id` of the current rows: correcting one record must change no other."""
    return {row["id"]: row["version_id"] for row in grant_rows(conn) if row["valid_to"] is None}


ZERO_BREAKDOWN = {
    "new": 0,
    "unchanged": 0,
    "corrected": 0,
    "reparsed": 0,
    "displaced": 0,
    "tombstones": 0,
    "rejections": [],
    "displaced_ids": set(),
}


def expected_breakdown(**changes) -> dict:
    return {**ZERO_BREAKDOWN, **changes}


# --- the mask mirror ---------------------------------------------------------

#: An organisation with an asterisk that is not leading: it passes the scope filter and the
#: parser, and `grants_beneficiary_not_masked` (`NOT LIKE '%*%'`) refuses it.
ORG_WITH_ASTERISK = "J44511038 ASOCIACION ESTRELLA * DEL MAR"
#: A real mask has its asterisks first.
MASKED_PERSON = "***7919** PERSONA SINTETICA 001"
