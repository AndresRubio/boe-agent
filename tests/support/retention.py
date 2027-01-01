"""Quarantined L0 records for what reads the retention.

`quarantine` holds a reference to the L0 observation, never a copy, so each row needs its
page. No record here is a real person's.
"""

from datetime import date

from boe_agent.domain.canonical import canonical_hash, serialize_canonical
from boe_agent.domain.nif import extract_nif
from boe_agent.parsing.grants import Grant

from tests.support.grants import F_UTE, grants_of

SOURCE_URL = "https://fixture/reconciliation"

#: The L0 page the quarantine rows point at.
Q_WINDOW = "2025-11-03"
Q_FETCHED_AT = "2026-09-13T10:00:00+00:00"


def seed_l0(conn, records: list[dict], *, day_window: str = Q_WINDOW) -> None:
    """An L0 page holding `records`, serialized as the project does."""
    content = serialize_canonical(records)
    conn.execute(
        "INSERT INTO l0_pages (source, endpoint, day_window, page_size, page, "
        "total_elements, fetched_at, content, content_hash, records, "
        "discarded_records, source_url, parser_version) "
        "VALUES ('bdns', 'concesiones/busqueda', %s, 10000, 0, %s, %s, %s, %s, "
        "%s, 0, %s, 'concesiones_l0/1')",
        (
            day_window,
            len(records),
            Q_FETCHED_AT,
            content,
            canonical_hash(content),
            len(records),
            SOURCE_URL,
        ),
    )


def quarantine_position(
    conn, position: int, *, day_window: str = Q_WINDOW, resolved: bool = False
) -> None:
    conn.execute(
        "INSERT INTO quarantine (source, endpoint, day_window, page_size, page, "
        "fetched_at, position, origin_id, invariant, detail, parser_version, "
        "resolved_at) VALUES ('bdns', 'concesiones/busqueda', %s, 10000, 0, %s, "
        "%s, NULL, 'value_out_of_range', 'non-leading asterisk in "
        "beneficiary', 'grants/1', CASE WHEN %s THEN now() END)",
        (day_window, Q_FETCHED_AT, position, resolved),
    )


def l0_record(beneficiary: str, aid_text, person_id: int) -> dict:
    """A raw `concesiones/busqueda` record with the three fields retention reads."""
    record = {
        "id": 900000 + person_id,
        "beneficiario": beneficiary,
        "idPersona": person_id,
        "fechaConcesion": Q_WINDOW,
    }
    if aid_text is not None:
        record["ayudaEquivalente"] = aid_text
    return record


#: A later observation of the same page, for a record quarantined in both.
Q_NEW_FETCHED_AT = "2026-10-01T10:00:00+00:00"


def seed_observation(conn, records: list[dict], *, fetched_at: str) -> None:
    """`seed_l0` with the observation time named."""
    content = serialize_canonical(records)
    conn.execute(
        "INSERT INTO l0_pages (source, endpoint, day_window, page_size, page, "
        "total_elements, fetched_at, content, content_hash, records, "
        "discarded_records, source_url, parser_version) "
        "VALUES ('bdns', 'concesiones/busqueda', %s, 10000, 0, %s, %s, %s, %s, "
        "%s, 0, %s, 'concesiones_l0/1')",
        (Q_WINDOW, len(records), fetched_at, content, canonical_hash(content),
         len(records), SOURCE_URL),
    )


def quarantine_record(conn, position: int, *, origin_id, fetched_at: str = Q_FETCHED_AT):
    conn.execute(
        "INSERT INTO quarantine (source, endpoint, day_window, page_size, page, "
        "fetched_at, position, origin_id, invariant, detail, parser_version) "
        "VALUES ('bdns', 'concesiones/busqueda', %s, 10000, 0, %s, %s, %s, "
        "'value_out_of_range', 'synthetic', 'concesiones/1')",
        (Q_WINDOW, fetched_at, position, origin_id),
    )


def current_of(record: dict, **changes) -> Grant:
    """A current version of the same record, in its reconciliation cell (NIF, `idPersona`,
    day) except for `changes`, shaped like a real grant of the fixture."""
    base = grants_of(F_UTE)[0]._replace(
        id=record["id"],
        beneficiary_nif=extract_nif(record["beneficiario"]),
        beneficiary_raw=record["beneficiario"],
        person_id=record["idPersona"],
        grant_date=date.fromisoformat(Q_WINDOW),
        registration_date=date.fromisoformat(Q_WINDOW),
    )
    return base._replace(**changes)
