"""The draw of the labelling sample (`tests/fixtures/sample_award_route.py`).

The populations (70/65/80/12) are synthetic: over 60 in three strata so the quota
cuts, and under 20 in OTROS so a short stratum gives what it has.
"""

import csv
from decimal import Decimal

import pytest

from tests.fixtures.sample_award_route import (
    HEADER,
    write_csv,
    sample,
    flag_honorifics,
)

pytestmark = pytest.mark.db

POPULATION = {"ESTADO": 70, "AUTONOMICA": 65, "LOCAL": 80, "OTROS": 12}


@pytest.fixture
def conn(migrated_connection):
    return migrated_connection


def _row(index: int, call_id: int, call_title: str, level1: str) -> dict:
    return {
        "id": 900_000 + index,
        "grant_code": f"V{900_000 + index}",
        "grant_date": "2025-01-15",
        "registration_date": "2025-01-16",
        "beneficiary_nif": "Q2866001G",
        "beneficiary_raw": "BENEFICIARY ENTITY",
        "person_id": 5_543_201,
        "face_amount": Decimal("100.00"),
        "aid_equivalent": Decimal("100.00"),
        "aid_exceeds_face_amount": False,
        "instrument": 1,
        "instrument_raw": "SUBVENCION",
        "call_id": call_id,
        "call_number": f"NC{call_id}",
        "call_title": call_title,
        "co_official_description": None,
        "level1": level1,
        "level2": "LEVEL 2",
        "level3": "LEVEL 3",
        "invente_code": None,
        "url_br": None,
        "has_project": False,
        "content_hash": f"{900_000 + index:064x}",
        "row_hash": f"{900_000 + index:064x}",
        "source_url": "https://fixture/sampling",
        "parser_version": "test-sampling",
        "valid_to": None,
    }


def _seed(conn, calls: list[tuple[int, str, str, bool]]) -> None:
    """`(call_id, call_title, level1, tombstone)`: 1 or 2 grants each, alternating;
    `tombstone` closes them all."""
    rows: list[dict] = []
    for call_ref, title, level1, tombstone in calls:
        for _ in range(1 + call_ref % 2):
            row = _row(len(rows), call_ref, title, level1)
            if tombstone:
                row["valid_to"] = "2099-01-01T00:00:00+00"
            rows.append(row)
    columns = list(rows[0].keys())
    placeholders = ", ".join(f"%({c})s" for c in columns)
    with conn.cursor() as cur:
        cur.executemany(
            f"INSERT INTO grants ({', '.join(columns)}) VALUES ({placeholders})",
            rows,
        )


def _population() -> list[tuple[int, str, str, bool]]:
    calls = []
    next_id = 1000
    for level1, n in POPULATION.items():
        for i in range(n):
            calls.append((next_id, f"CONVOCATORIA {level1} {i}", level1, False))
            next_id += 1
    return calls


@pytest.fixture
def seeded(conn):
    _seed(conn, _population())
    return conn


def test_quotas_per_stratum(seeded):
    rows = sample(seeded)
    tally = {}
    for _, level1, _ in rows:
        tally[level1] = tally.get(level1, 0) + 1
    assert tally == {"ESTADO": 60, "AUTONOMICA": 60, "LOCAL": 60, "OTROS": 12}
    assert [n for _, n, _ in rows] == (
        ["ESTADO"] * 60 + ["AUTONOMICA"] * 60 + ["LOCAL"] * 60 + ["OTROS"] * 12
    )


def test_no_duplicates_and_the_title_as_is(seeded):
    rows = sample(seeded)
    ids = [i for i, _, _ in rows]
    assert len(ids) == len(set(ids))
    saved = {i: (n, t) for i, t, n, _ in _population()}
    for call_ref, level1, title in rows:
        assert saved[call_ref] == (level1, title)


def test_same_seed_same_list(seeded):
    assert sample(seeded) == sample(seeded)


def test_another_seed_another_list(seeded):
    assert sample(seeded) != sample(seeded, seed="another-seed")


def test_a_tombstone_does_not_go_in(conn):
    _seed(conn, [(1, "CURRENT", "OTROS", False), (2, "CLOSED", "OTROS", True)])
    assert sample(conn) == [(1, "OTROS", "CURRENT")]


def test_write_csv(tmp_path):
    route = tmp_path / "labels.csv"
    write_csv([(7, "LOCAL", "AYUDAS, «varias»")], route)
    with route.open(encoding="utf-8", newline="") as f:
        reader = csv.DictReader(f)
        assert tuple(reader.fieldnames) == HEADER
        rows = list(reader)
    assert rows == [
        {
            "call_id": "7",
            "level1": "LOCAL",
            "call_title": "AYUDAS, «varias»",
            "award_route": "",
            "labeller": "",
            "label_date": "",
            "note": "",
        }
    ]
    assert route.read_bytes().startswith(b"call_id,level1,call_title,")
    assert b"\r" not in route.read_bytes()


def test_it_flags_honorifics():
    person = (1, "ESTADO", "Subvención nominativa a D. Fulano")
    donation = (2, "LOCAL", "DONACIÓN A LA CIUDAD DE MADRID")
    dona = (3, "LOCAL", "Premio a DOÑA Mengana")
    don = (4, "LOCAL", "Residencia San Miguel- Don Miguel Revuelta, año 2025")
    rnd_i = (5, "ESTADO", "AYUDAS DE I+D DE CDTI (2025)")
    royal_decree = (6, "ESTADO", "Ayudas del R.D. 1234/2024 a la vivienda")
    dna = (7, "LOCAL", "Beca a Dña Zutana por estudios")
    lowercase = (8, "LOCAL", "premio a don Perengano")
    assert flag_honorifics(
        [person, donation, dona, don, rnd_i, royal_decree, dna, lowercase]
    ) == [person, dona, don, dna, lowercase]


def test_excluding_takes_those_ids_out_and_the_quota_fills_with_others(seeded):
    first = sample(seeded)
    outside = tuple(f[0] for f in first if f[1] == "ESTADO")[:10]
    rows = sample(seeded, exclude=outside)
    assert not {f[0] for f in rows} & set(outside)
    # ESTADO has 70: without those 10, 60 are left, exactly the quota.
    assert sum(1 for f in rows if f[1] == "ESTADO") == 60


def test_a_zero_quota_returns_no_rows_of_that_stratum(seeded):
    shares = {"ESTADO": 5, "AUTONOMICA": 5, "LOCAL": 5, "OTROS": 0}
    rows = sample(seeded, shares=shares)
    assert sum(1 for f in rows if f[1] == "OTROS") == 0
    assert len(rows) == 15
