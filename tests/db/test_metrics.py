"""Behaviour of the metric views.

Almost everything is synthetic, seeded by direct INSERT with the helpers of `test_views.py`. The
amounts differ so that a wrong sum cannot match by accident, and each class has at least one
tombstone that must count nowhere. The exception is the whole BOE fixture, parsed and saved: what
is claimed of it is computed from the stored rows and not from the views.
"""

import glob
from datetime import datetime, timezone
from decimal import Decimal

import pytest

from boe_agent.db import contracts
from boe_agent.db.grantors import project_grantors
from boe_agent.db.entities import NifPersonIdDrift, SlumpedEntity, project_entities
from boe_agent.db.dossier import read_dossier
from boe_agent.db.buyers import project_buyers
from boe_agent.domain.mask import contains_mask
from boe_agent.parsing import notices
from boe_agent.parsing.notices import QuarantinedContract
from tests.db.test_views import (
    BUYER_TWO,
    BUYER_ONE,
    _seed_every_case,
    _seed_grants,
    _seed_contracts,
    _seed_entity,
    _everything,
)
from tests.support.period import read_with_period

pytestmark = pytest.mark.db


@pytest.fixture
def conn(migrated_connection):
    return migrated_connection


def _only_row(conn, query: str, parameters=()):
    rows = _everything(conn, query, parameters)
    assert len(rows) == 1, rows
    return rows[0]


def _tombstone_row(conn, table_name: str, condition: str) -> None:
    with conn.cursor() as cur:
        cur.execute(f"UPDATE {table_name} SET valid_to = now() WHERE {condition}")


def _grant(i: int, **changes) -> dict:
    """A grant with its own identity (`id`, hashes) derived from `i`."""
    base = {
        "id": 910_000 + i,
        "grant_code": f"M{910_000 + i}",
        "content_hash": f"{910_000 + i:064x}",
        "row_hash": f"{910_000 + i:064x}",
    }
    base.update(changes)
    return base


class TestConcentrationByGrantor:
    """One grantor and three beneficiaries {60, 30, 10}: one with a NIF and two without it, with
    different `person_id`. Keying by NIF alone would merge those two."""

    @pytest.fixture
    def seeded(self, conn):
        _seed_grants(
            conn,
            [
                _grant(0, beneficiary_nif="A08435356", person_id=1001,
                       face_amount=Decimal("60"), aid_equivalent=Decimal("60")),
                _grant(1, beneficiary_nif=None, person_id=2002,
                       face_amount=Decimal("30"), aid_equivalent=Decimal("30")),
                _grant(2, beneficiary_nif=None, person_id=3003,
                       face_amount=Decimal("10"), aid_equivalent=Decimal("10")),
                # The tombstone: a fourth beneficiary that must not exist.
                _grant(3, beneficiary_nif="B96863766", person_id=4004,
                       face_amount=Decimal("9000"), aid_equivalent=Decimal("9000")),
            ],
        )
        _tombstone_row(conn, "grants", "id = 910003")
        project_grantors(conn)
        conn.commit()
        return conn

    def test_the_row_is_exact(self, seeded):
        row = _only_row(
            seeded,
            "SELECT ledger, grants, beneficiaries, euros, top1_euros,"
            " top3_euros, hhi FROM v_metric_grantor_concentration",
        )
        assert row == (
            "grants", 3, 3, Decimal("100"), Decimal("60"), Decimal("100"),
            Decimal("4600.00"),
        )

    def test_those_without_nif_count_by_person_id(self, seeded):
        keys = [
            c for (c,) in _everything(
                seeded,
                "SELECT key FROM v_metric_beneficiary_dependency ORDER BY key",
            )
        ]
        assert keys == ["idp:2002", "idp:3003", "nif:A08435356"]

    def test_beneficiary_dependency(self, seeded):
        grantor = _everything(seeded, "SELECT id FROM grantors")[0][0]
        row = _only_row(
            seeded,
            "SELECT ledger, grants, grantors, euros,"
            " main_grantor_euros, main_grantor"
            " FROM v_metric_beneficiary_dependency WHERE key = 'nif:A08435356'",
        )
        assert row == ("grants", 1, 1, Decimal("60"), Decimal("60"), grantor)


class TestDependencyPicksTheMainOne:
    def test_two_grantors_the_one_with_more_money_is_the_main(self, conn):
        _seed_grants(
            conn,
            [
                _grant(0, level3="DG UNO", face_amount=Decimal("70"), aid_equivalent=Decimal("70")),
                _grant(1, level3="DG DOS", face_amount=Decimal("25"), aid_equivalent=Decimal("25")),
                _grant(2, level3="DG DOS", face_amount=Decimal("5"), aid_equivalent=Decimal("5")),
            ],
        )
        project_grantors(conn)
        one = _everything(
            conn, "SELECT DISTINCT grantor_id FROM v_grant_rollup WHERE level3 = 'DG UNO'"
        )[0][0]
        row = _only_row(
            conn,
            "SELECT grants, grantors, euros, main_grantor_euros,"
            " main_grantor FROM v_metric_beneficiary_dependency",
        )
        assert row == (3, 2, Decimal("100"), Decimal("70"), one)


class TestRepeatedPairs:
    """`distinct_months` counts grant months, not rows."""

    def test_a_pair_in_two_months_reads_two(self, conn):
        _seed_grants(
            conn,
            [
                _grant(0, grant_date="2025-01-10", registration_date="2025-01-11"),
                _grant(1, grant_date="2025-01-20", registration_date="2025-01-21"),
                _grant(2, grant_date="2025-02-03", registration_date="2025-02-04"),
            ],
        )
        project_grantors(conn)
        row = _only_row(
            conn,
            "SELECT ledger, key, grants, distinct_months, euros"
            " FROM v_metric_repeated_pairs",
        )
        assert row == ("grants", "nif:Q2866001G", 3, 2, Decimal("300.00"))

    def test_a_pair_in_one_month_reads_one(self, conn):
        _seed_grants(
            conn,
            [
                _grant(0, grant_date="2025-01-10", registration_date="2025-01-11"),
                _grant(1, grant_date="2025-01-20", registration_date="2025-01-21"),
                # A tombstone in another month opens no second month.
                _grant(2, grant_date="2025-03-03", registration_date="2025-03-04"),
            ],
        )
        _tombstone_row(conn, "grants", "id = 910002")
        project_grantors(conn)
        row = _only_row(
            conn, "SELECT grants, distinct_months FROM v_metric_repeated_pairs"
        )
        assert row == (2, 1)


class TestComposition:
    """Money is `aid_equivalent`; the `entity_kind` axis adds only the grants whose NIF has a row
    in `entities`."""

    @pytest.fixture
    def seeded(self, conn):
        _seed_entity(conn, "B96863766", "EMPRESA CON TIPO", "company")
        _seed_grants(
            conn,
            [
                # A loan: `face_amount` 1,000, `aid_equivalent` 100.
                _grant(0, beneficiary_nif="B96863766", instrument=2,
                       instrument_raw="PRESTAMO", face_amount=Decimal("1000"),
                       aid_equivalent=Decimal("100")),
                # No row in `entities`: out of the kind axis, inside `level1`.
                _grant(1, beneficiary_nif="A08435356", level1="LOCAL",
                       face_amount=Decimal("7"), aid_equivalent=Decimal("7")),
                # Tombstone.
                _grant(2, beneficiary_nif="B96863766", face_amount=Decimal("50000"),
                       aid_equivalent=Decimal("50000")),
            ],
        )
        _tombstone_row(conn, "grants", "id = 910002")
        conn.commit()
        return conn

    def _axis(self, conn, axis: str) -> dict:
        return {
            value: (ledger, rows, euros)
            for ledger, value, rows, euros in _everything(
                conn,
                "SELECT ledger, value, rows, euros FROM v_metric_composition"
                " WHERE axis = %s",
                (axis,),
            )
        }

    def test_the_instrument_adds_aid_equivalent(self, seeded):
        assert self._axis(seeded, "instrument")["2"] == (
            "grants", 1, Decimal("100"),
        )

    def test_entity_kind_adds_only_the_joined_ones(self, seeded):
        assert self._axis(seeded, "entity_kind") == {
            "company": ("grants", 1, Decimal("100")),
        }

    def test_level1_includes_the_one_without_an_entity(self, seeded):
        assert self._axis(seeded, "level1") == {
            "ESTADO": ("grants", 1, Decimal("100")),
            "LOCAL": ("grants", 1, Decimal("7")),
        }

    def test_policy_domain_of_contracts_without_the_null(self, conn):
        _seed_contracts(
            conn,
            [
                {"buyer_nif": "Q1111111A", "department_code": "ZZZZZ",
                 "award_amount": Decimal("12.06")},
                {"buyer_nif": "Q1111111A", "department_code": "ZZZZZ",
                 "award_amount": Decimal("88888")},
            ],
        )
        _tombstone_row(conn, "contracts", "document_id = 'BOE-B-2025-9001'")
        project_buyers(conn)
        # A buyer `buyers` does not know: seeded after projecting.
        _seed_contracts(
            conn,
            [{"document_id": "BOE-B-2025-9500", "row_hash": f"{9_500:064x}",
              "buyer_nif": "Q9999999X", "award_amount": Decimal("500")}],
        )
        # Its domain is NULL and stays out; `v_coverage` holds its companion.
        assert self._axis(conn, "policy_domain") == {
            "0": ("contracts", 1, Decimal("12.06")),
        }


class TestEndOfMonth:
    def test_last_day_and_last_three(self, conn):
        days = {1: "1", 29: "20", 30: "300", 31: "4000"}
        _seed_grants(
            conn,
            [
                _grant(i, grant_date=f"2025-01-{d:02d}", registration_date="2025-02-01",
                       face_amount=Decimal(e), aid_equivalent=Decimal(e))
                for i, (d, e) in enumerate(days.items())
            ]
            + [
                # Tombstone on day 31.
                _grant(9, grant_date="2025-01-31", registration_date="2025-02-01",
                       face_amount=Decimal("50000"), aid_equivalent=Decimal("50000")),
            ],
        )
        _tombstone_row(conn, "grants", "id = 910009")
        row = _only_row(conn, "SELECT * FROM v_metric_month_end")
        assert row == (
            "grants", "2025-01", 4, Decimal("4321"), Decimal("4000"),
            Decimal("4320"),
        )

    def test_the_last_day_comes_from_the_month_and_not_from_the_data(self, conn):
        # February with no grant on the 28th: the last day seen is not the last day of the month.
        _seed_grants(
            conn,
            [_grant(0, grant_date="2025-02-27", registration_date="2025-03-01",
                    face_amount=Decimal("5"), aid_equivalent=Decimal("5"))],
        )
        row = _only_row(
            conn,
            "SELECT last_day_euros, last_3_days_euros FROM v_metric_month_end",
        )
        assert row == (Decimal("0"), Decimal("5"))


class TestConcentrationByBuyer:
    def test_the_masked_one_is_not_an_awardee(self, conn):
        _seed_contracts(
            conn,
            [
                {"awardee_nif": "A08435356", "award_amount": Decimal("300")},
                {"awardee_nif": "B96863766", "award_amount": Decimal("100")},
                {"awardee_nif": "****6603*", "award_amount": Decimal("50")},
                {"awardee_nif": None, "award_amount": Decimal("7")},
                {"awardee_nif": "B96863766", "award_amount": Decimal("99999")},
            ],
        )
        _tombstone_row(conn, "contracts", "document_id = 'BOE-B-2025-9004'")
        row = _only_row(conn, "SELECT * FROM v_metric_buyer_concentration")
        # hhi over what has a key: 0.75² + 0.25² = 0.625. Each contract is its own lot.
        assert row == (
            "contracts", "Q2826000H", 4, 2, Decimal("457"), Decimal("57"),
            Decimal("300"), Decimal("6250.00"), Decimal("0"),
        )

    def test_a_buyer_with_only_masked_ones_has_no_top1(self, conn):
        # Measured on the development database. With only a masked awardee, `awardees` is 0 and
        # `top1_euros` NULL, which the report has to print without raising.
        _seed_contracts(
            conn,
            [{"awardee_nif": "****0891*", "award_amount": Decimal("76047.78")}],
        )
        row = _only_row(conn, "SELECT * FROM v_metric_buyer_concentration")
        assert row == (
            "contracts", "Q2826000H", 1, 0, Decimal("76047.78"), Decimal("76047.78"),
            None, None, Decimal("0"),
        )

    def test_a_lowercase_nif_is_the_same_awardee(self, conn):
        # The BOE parser does not upper case the NIF: `b96863766` is `B96863766`.
        _seed_contracts(
            conn,
            [
                {"awardee_nif": "A08435356", "award_amount": Decimal("300")},
                {"awardee_nif": "B96863766", "award_amount": Decimal("100")},
                {"awardee_nif": "b96863766", "award_amount": Decimal("50")},
            ],
        )
        conn.commit()
        row = _only_row(conn, "SELECT * FROM v_metric_buyer_concentration")
        # hhi over {300, 150} of 450: (2/3)² + (1/3)² = 5/9 -> 5555.56.
        assert row == (
            "contracts", "Q2826000H", 3, 2, Decimal("450"), Decimal("0"),
            Decimal("300"), Decimal("5555.56"), Decimal("0"),
        )


class TestOverlap:
    def test_one_nif_in_both_ledgers_and_another_in_one(self, conn):
        _seed_entity(conn, "A08435356", "EMPRESA EN LOS DOS", "company")
        _seed_grants(
            conn,
            [
                _grant(0, beneficiary_nif="A08435356", face_amount=Decimal("40"),
                       aid_equivalent=Decimal("40")),
                _grant(1, beneficiary_nif="A08435356", face_amount=Decimal("2"),
                       aid_equivalent=Decimal("2")),
                _grant(2, beneficiary_nif="A08435356", face_amount=Decimal("70000"),
                       aid_equivalent=Decimal("70000")),
            ],
        )
        _tombstone_row(conn, "grants", "id = 910002")
        _seed_contracts(
            conn,
            [
                {"awardee_nif": "A08435356", "award_amount": Decimal("1000")},
                # Only in contracts: no row in `entities`.
                {"awardee_nif": "B96863766", "award_amount": Decimal("5")},
            ],
        )
        conn.commit()
        assert _everything(conn, "SELECT * FROM v_metric_overlap") == [
            ("contracts", "A08435356", 1, Decimal("1000"), 2, Decimal("42"), Decimal("0")),
        ]

    def test_a_lowercase_nif_in_the_boe_is_found_with_its_entity(self, conn):
        # The view does not join `entities`: the lower case row has to join the grant of the
        # same NIF.
        _seed_entity(conn, "A08435356", "EMPRESA EN LOS DOS", "company")
        _seed_grants(
            conn,
            [_grant(0, beneficiary_nif="A08435356", face_amount=Decimal("40"),
                    aid_equivalent=Decimal("40"))],
        )
        _seed_contracts(
            conn,
            [
                {"awardee_nif": "A08435356", "award_amount": Decimal("1000")},
                {"awardee_nif": "a08435356", "award_amount": Decimal("7")},
            ],
        )
        conn.commit()
        assert _everything(conn, "SELECT * FROM v_metric_overlap") == [
            ("contracts", "A08435356", 2, Decimal("1007"), 1, Decimal("40"), Decimal("0")),
        ]


class TestOverlapRequiresACurrentGrant:
    """`entities` keeps the row of a NIF whose grants disappear, so "in both ledgers" must be
    decided by current grants. Ten grants of another NIF keep the dimension above its shrinkage
    guard when this one is withdrawn."""

    WITHDRAWN = "B84840685"

    @pytest.fixture
    def with_the_grant_withdrawn(self, conn):
        _seed_grants(
            conn,
            [_grant(i, beneficiary_nif="Q2866001G") for i in range(10)]
            + [_grant(10, beneficiary_nif=self.WITHDRAWN, person_id=4242,
                      face_amount=Decimal("1000"), aid_equivalent=Decimal("1000"))],
        )
        _seed_contracts(conn, [{"awardee_nif": self.WITHDRAWN}])
        project_entities(conn)
        conn.commit()
        assert _everything(conn, "SELECT nif FROM v_metric_overlap") == [(self.WITHDRAWN,)]
        _tombstone_row(conn, "grants", "id = 910010")
        with pytest.warns(SlumpedEntity):
            project_entities(conn)
        conn.commit()
        return conn

    def test_entity_keeps_the_row(self, with_the_grant_withdrawn):
        """The premise: the NIF is still in `entities` with no current grant."""
        assert _everything(with_the_grant_withdrawn,
                           "SELECT key FROM entities WHERE nif = %s", (self.WITHDRAWN,)) == [
            (f"nif:{self.WITHDRAWN}",)]

    @pytest.mark.parametrize("period", (None, ("2025-01-01", "2026-01-01")), ids=str)
    def test_the_nif_does_not_come_out(self, with_the_grant_withdrawn, period):
        # Here and not at the top: `test_period` imports `_grant` from this file.

        assert read_with_period(with_the_grant_withdrawn,
                                "SELECT * FROM v_metric_overlap", period) == []


def _p(document_id: str, lot, face_amount: str, code, text, nif="A08435356") -> dict:
    """A `contracts` row with its procedure. All keys go in every row, because `_seed_contracts`
    takes the columns from the first one."""
    return {
        "document_id": document_id, "lot": lot,
        "award_amount": Decimal(face_amount), "awardee_nif": nif,
        "procedure_code": code, "procedure_raw": text,
        "contract_type_code": None, "contract_type_raw": None,
    }


class TestProcedureMix:
    """One row per `procedure_code`, the NULL one too; `notices` and `lots`, never "contracts";
    and every text published under a code."""

    def test_each_code_one_row_and_the_null_one_too(self, conn):
        _seed_contracts(
            conn,
            [
                _p("BOE-B-2025-9100", None, "1000.00", "1", "Abierto"),
                # One notice with two lots.
                _p("BOE-B-2025-9101", "1", "700.00", "3", "Negociado sin publicidad"),
                _p("BOE-B-2025-9101", "2", "300.00", "3", "Negociado sin publicidad",
                   nif="****6603*"),
                _p("BOE-B-2025-9102", None, "50.00", None, None),
                # The same code spelled otherwise, and a NIF that did not arrive.
                _p("BOE-B-2025-9103", None, "20.00", "1", "ABIERTO", nif=None),
                # The tombstone counts nowhere.
                _p("BOE-B-2025-9104", None, "9000.00", "3", "Negociado sin publicidad"),
            ],
        )
        _tombstone_row(conn, "contracts", "document_id = 'BOE-B-2025-9104'")
        rows = _everything(
            conn, "SELECT * FROM v_metric_procedure ORDER BY procedure_code"
        )
        assert [f[:2] + f[3:] for f in rows] == [
            ("contracts", "1", 2, 2, Decimal("1020.00"), Decimal("20.00")),
            ("contracts", "3", 1, 2, Decimal("1000.00"), Decimal("300.00")),
            ("contracts", None, 1, 1, Decimal("50.00"), Decimal("0")),
        ]
        # The order of the texts of a code depends on the collation, so compare them sorted.
        assert sorted(rows[0][2].split(" | ")) == sorted(["Abierto", "ABIERTO"])
        assert rows[1][2] == "Negociado sin publicidad"
        assert rows[2][2] is None

    def test_the_whole_fixture_from_the_parser(self, conn):
        # From XML to view, each figure computed lot by lot from the stored rows. 2696 publishes
        # no procedure: its five lots go to the null row once each, not its 35 awardees. 70 is
        # 30 notices of the first capture, 35 of 2696, 3 of 1075 and 2 of 385.
        assert _save_the_whole_fixture(conn) == 70
        expected = {}
        for (document_id, _batch), lot in _saved_lots(conn).items():
            row = expected.setdefault(
                lot["procedure"],
                {"notices": set(), "texts": set(), "lots": 0,
                 "euros": Decimal("0"), "without_key": Decimal("0")},
            )
            row["notices"].add(document_id)
            row["texts"] |= lot["texts"]
            row["lots"] += 1
            row["euros"] += max(lot["amounts"])
            if all(lot["without_key"]):
                row["without_key"] += max(lot["amounts"])
        served = _everything(conn, "SELECT * FROM v_metric_procedure")
        assert len(served) == len(expected)
        for ledger, code, texts, n_notices, lots, euros, without_key in served:
            code_row = expected[code]
            assert (ledger, n_notices, lots, euros, without_key) == (
                "contracts", len(code_row["notices"]), code_row["lots"],
                code_row["euros"], code_row["without_key"],
            ), code
            assert set(texts.split(" | ") if texts else ()) == code_row["texts"], code
        # The lots are fewer than the contracts: those of 2696, 1075 lot 1 and 385 share a
        # ceiling.
        assert sum(f[4] for f in served) < 70
        # The exact figure, so that the inequality is not the only check.
        assert sum(f[4] for f in served) == len(_saved_lots(conn))


def _save_the_whole_fixture(conn) -> int:
    """Parses and saves every notice of `tests/fixtures/boe/notices/` and returns how many
    contracts it saved. 2696 and 1075 are the only real notices with a shared lot."""
    saved = 0
    for path in sorted(glob.glob("tests/fixtures/boe/notices/*.xml")):
        identifier = path.split("/")[-1][:-4]
        text = open(path, encoding="utf-8").read()
        try:
            output = notices.parse(text, identifier)
        except notices.NotAFormalization:
            continue
        assert not isinstance(output, QuarantinedContract), identifier
        for contract in output:
            contracts.save_contract(
                conn, contract, source_url="https://www.boe.es/x",
                fetched_at=datetime(2025, 3, 12, tzinfo=timezone.utc),
            )
            saved += 1
    conn.commit()
    return saved


def _saved_lots(conn) -> dict:
    """The oracle: each current lot read from `contracts`, the mask judged in Python by
    `contains_mask`."""
    lots: dict = {}
    for document_id, lot, nif, face_amount, code, text, buyer in _everything(
        conn,
        "SELECT document_id, coalesce(lot, '-'), awardee_nif,"
        "       award_amount, procedure_code, procedure_raw, buyer_nif"
        "  FROM contracts WHERE valid_to IS NULL",
    ):
        held = lots.setdefault(
            (document_id, lot),
            {"amounts": [], "without_key": [], "procedure": code, "texts": set(),
             "buyers": buyer},
        )
        held["amounts"].append(face_amount)
        held["without_key"].append(nif is None or contains_mask(nif))
        if text is not None:
            held["texts"].add(text)
    return lots


def _partition(lots) -> dict:
    """The parts of the money per buyer, from the oracle's lots: `own` (one keyed awardee),
    `without_key` (no key at all), `shared` and `total`, each lot by its highest current amount."""
    parts: dict = {}
    for lot in lots.values():
        buyer = parts.setdefault(
            lot["buyers"],
            {"own": Decimal("0"), "without_key": Decimal("0"),
             "shared": Decimal("0"), "total": Decimal("0")},
        )
        face_amount = max(lot["amounts"])
        buyer["total"] += face_amount
        if all(lot["without_key"]):
            buyer["without_key"] += face_amount
        elif len(lot["amounts"]) > 1:
            buyer["shared"] += face_amount
        else:
            buyer["own"] += face_amount
    return parts


class TestTheMoneyOfASharedLotCountsOnce:
    """The money of a lot with several awardees counts once, and splits as own + no key + shared
    = total. Over the lots of `_seed_every_case` and over the whole fixture."""

    def test_concentration_by_buyer(self, conn):
        # Buyer one: 13 current rows and two keyed awardees, A and B. `top1_euros` is A's own
        # money (8101); B has no lot of its own here, so the HHI over own money is 1. Buyer two:
        # B, own 300 (8106) and shared 800 (8107, represented by its mask).
        _seed_every_case(conn)
        assert _everything(
            conn, "SELECT * FROM v_metric_buyer_concentration ORDER BY buyer_nif"
        ) == [
            ("contracts", BUYER_ONE, 13, 2, Decimal("1890.00"), Decimal("140.00"),
             Decimal("1000.00"), Decimal("10000.00"), Decimal("750.00")),
            ("contracts", BUYER_TWO, 3, 1, Decimal("1100.00"), Decimal("0"),
             Decimal("300.00"), Decimal("10000.00"), Decimal("800.00")),
        ]

    def test_own_plus_no_key_plus_shared_is_the_total(self, conn):
        _seed_every_case(conn)
        own = dict(_everything(
            conn,
            "SELECT buyer_nif, sum(own_amount) FILTER (WHERE NOT awardee_without_key)"
            "  FROM v_award GROUP BY buyer_nif",
        ))
        assert own == {BUYER_ONE: Decimal("1000.00"), BUYER_TWO: Decimal("300.00")}
        rows = _everything(
            conn,
            "SELECT buyer_nif, euros, unkeyed_euros, shared_euros"
            "  FROM v_metric_buyer_concentration",
        )
        for buyer, total, without_key, shared in rows:
            assert own[buyer] + without_key + shared == total, buyer
        # Overall: 1,300 + 140 + 1,550 = 2,990.
        assert (
            sum(own.values()), sum(f[2] for f in rows), sum(f[3] for f in rows),
            sum(f[1] for f in rows),
        ) == (Decimal("1300.00"), Decimal("140.00"), Decimal("1550.00"), Decimal("2990.00"))

    def test_the_procedure_mix_counts_lots(self, conn):
        # Code 1: 8101, 8106, 8102 (two) and 8105 (two), six lots of four notices. Code 3: 8103
        # (two) and 8107. Null: 8104.
        _seed_every_case(conn)
        rows = _everything(
            conn, "SELECT * FROM v_metric_procedure ORDER BY procedure_code"
        )
        assert [f[:2] + f[3:] for f in rows] == [
            ("contracts", "1", 4, 6, Decimal("1400.00"), Decimal("100.00")),
            ("contracts", "3", 2, 3, Decimal("1550.00"), Decimal("0")),
            ("contracts", None, 1, 1, Decimal("40.00"), Decimal("40.00")),
        ]

    def test_the_overlap_carries_each_shared_lot_once(self, conn):
        # A: own 1,000, shared 500 + 250 + 0, each lot by its lot amount. B: own 300, shared
        # 500 + 250 (not its 200) + 0 + 800. A NIF comes out only with a current grant.
        _seed_grants(conn, [
            _grant(0, beneficiary_nif="A08435356", face_amount=Decimal("40"),
                   aid_equivalent=Decimal("40")),
            _grant(1, beneficiary_nif="B96863766", face_amount=Decimal("7"),
                   aid_equivalent=Decimal("7")),
        ])
        _seed_every_case(conn)
        conn.commit()
        assert _everything(conn, "SELECT * FROM v_metric_overlap ORDER BY nif") == [
            ("contracts", "A08435356", 5, Decimal("1000.00"), 1, Decimal("40"),
             Decimal("750.00")),
            ("contracts", "B96863766", 5, Decimal("300.00"), 1, Decimal("7"),
             Decimal("1550.00")),
        ]

    def test_composition_by_domain_adds_each_lot_once(self, conn):
        # Buyer two has an unmapped department (`0`).
        _seed_every_case(conn)
        project_buyers(conn)
        (one,) = _everything(
            conn, "SELECT policy_domain FROM buyers WHERE buyer_nif = %s", (BUYER_ONE,)
        )[0]
        assert one not in (None, 0)
        assert {
            value: (rows, euros)
            for value, rows, euros in _everything(
                conn,
                "SELECT value, rows, euros FROM v_metric_composition"
                " WHERE ledger = 'contracts' AND axis = 'policy_domain'",
            )
        } == {
            str(one): (13, Decimal("1890.00")),
            "0": (3, Decimal("1100.00")),
        }

    def test_over_the_whole_fixture(self, conn):
        _save_the_whole_fixture(conn)
        parts = _partition(_saved_lots(conn))
        served = {
            buyer: (total, without_key, shared)
            for buyer, total, without_key, shared in _everything(
                conn,
                "SELECT buyer_nif, euros, unkeyed_euros, shared_euros"
                "  FROM v_metric_buyer_concentration",
            )
        }
        assert set(served) == {o for o in parts if o is not None}
        for buyer, (total, without_key, shared) in served.items():
            part = parts[buyer]
            assert (total, without_key, shared) == (
                part["total"], part["without_key"], part["shared"],
            ), buyer
            assert part["own"] + without_key + shared == total, buyer
        # Overall, against `v_coverage`.
        everything = {k: sum(p[k] for p in parts.values()) for k in
                      ("own", "without_key", "shared", "total")}
        assert everything["own"] + everything["without_key"] + everything["shared"] == everything["total"]
        for figure, numerator in (("money without a key", everything["without_key"]),
                                  ("money in shared lots", everything["shared"])):
            assert _everything(
                conn,
                "SELECT numerator, denominator FROM v_coverage"
                " WHERE ledger = 'contracts' AND figure = %s",
                (figure,),
            ) == [(numerator, everything["total"])], figure
        # What the BOE prints in 2696, one ceiling per lot and not per awardee (91,200,000 +
        # 37,920,000 + 49,440,000 + 28,800,000 + 9,600,000), and the higher of the two amounts
        # of 1075 lot 1.
        assert _everything(
            conn,
            "SELECT document_id, sum(lot_amount) FILTER (WHERE represents_lot)"
            "  FROM v_award"
            " WHERE (document_id = 'BOE-B-2025-1075' AND lot = '1')"
            "    OR document_id = 'BOE-B-2025-2696'"
            " GROUP BY document_id ORDER BY document_id",
        ) == [
            ("BOE-B-2025-1075", Decimal("26255000.00")),
            ("BOE-B-2025-2696", Decimal("216960000.00")),
        ]


class TestTheRecipientIsThatOfEntity:
    """A grant without a NIF whose `person_id` has one in another current grant belongs to that
    NIF, in `entities`, in the dossier and in the metrics. G28197564 receives 100 with a NIF and
    50 without it, both as `person_id` 4242 from one grantor."""

    NIF = "G28197564"

    @pytest.fixture
    def split_person(self, conn):
        _seed_grants(conn, [
            _grant(0, beneficiary_nif=self.NIF, person_id=4242,
                   face_amount=Decimal("100"), aid_equivalent=Decimal("100")),
            _grant(1, beneficiary_nif=None, person_id=4242,
                   face_amount=Decimal("50"), aid_equivalent=Decimal("50")),
        ])
        project_grantors(conn)
        project_entities(conn)
        conn.commit()
        return conn

    def test_dependency_gives_one_row_to_the_nif(self, split_person):
        assert _everything(split_person, "SELECT key, grants, euros"
                           " FROM v_metric_beneficiary_dependency") == [
            (f"nif:{self.NIF}", 2, Decimal("150"))]

    def test_like_the_dossier(self, split_person):
        f = read_dossier(split_person, f"nif:{self.NIF}")
        assert (f.grants.n, f.grants.aid_equivalent) == (2, Decimal("150"))

    def test_concentration_counts_a_beneficiary(self, split_person):
        assert _only_row(split_person, "SELECT beneficiaries, euros, top1_euros"
                         " FROM v_metric_grantor_concentration") == (
            1, Decimal("150"), Decimal("150"))

    def test_the_pairs_give_one_pair(self, split_person):
        assert _everything(split_person, "SELECT key, grants, euros"
                           " FROM v_metric_repeated_pairs") == [
            (f"nif:{self.NIF}", 2, Decimal("150"))]

    def test_the_overlap_counts_both(self, split_person):
        _seed_contracts(split_person, [{"awardee_nif": self.NIF}])
        split_person.commit()
        assert _everything(split_person, "SELECT nif, grants, grants_euros"
                           " FROM v_metric_overlap") == [
            (self.NIF, 2, Decimal("150"))]


class TestTheKeyIsThatOfTheDimension:
    """The rule of `v_grant_key` and that of `_resolve` in Python over the same rows: each key of
    `entities` has as many current grants as its `occurrences` add up to. There is a row per
    branch: own NIF; the lowest NIF seen with its `person_id`; the NIF only `entities` still
    holds; and `idp:`."""

    @pytest.fixture
    def with_each_branch(self, conn):
        _seed_grants(conn, [
            # The lowest of two NIFs with the same `person_id`.
            _grant(0, beneficiary_nif="B96863766", person_id=5001),
            _grant(1, beneficiary_nif="A08435356", person_id=5001),
            _grant(2, beneficiary_nif=None, person_id=5001),
            # The NIF only `entities` holds: its grant with a NIF is withdrawn.
            _grant(3, beneficiary_nif="Q2866001G", person_id=5002),
            _grant(4, beneficiary_nif=None, person_id=5002),
            _grant(5, beneficiary_nif=None, person_id=5002),
            # Neither.
            _grant(6, beneficiary_nif=None, person_id=5003),
            # Ballast, so that the withdrawal does not sink the dimension.
            *(_grant(10 + i, beneficiary_nif="G28197564", person_id=5004) for i in range(10)),
        ])
        # Two NIFs for `person_id` 5001: the projection warns and gives it to the lowest.
        with pytest.warns(NifPersonIdDrift):
            project_entities(conn)
        conn.commit()
        _tombstone_row(conn, "grants", "id = 910003")
        with pytest.warns(SlumpedEntity), pytest.warns(NifPersonIdDrift):
            project_entities(conn)
        conn.commit()
        return conn

    def test_each_key_counts_its_times(self, with_each_branch):
        in_the_view = dict(_everything(
            with_each_branch, "SELECT key, count(*) FROM v_grant_key GROUP BY key"))
        occurrences = dict(_everything(
            with_each_branch,
            "SELECT entity_key, sum(occurrences) FROM entity_names WHERE occurrences > 0"
            " GROUP BY entity_key"))
        assert in_the_view == occurrences == {
            "nif:A08435356": 2, "nif:B96863766": 1, "nif:Q2866001G": 2,
            "idp:5003": 1, "nif:G28197564": 10,
        }


def _plan_indexes(plan: dict) -> set[str]:
    """The indexes any node of `plan` reads, `InitPlan` and `SubPlan` included."""
    names = {plan["Index Name"]} if "Index Name" in plan else set()
    for child in plan.get("Plans", []):
        names |= _plan_indexes(child)
    return names


class TestTheSearchReadsThroughItsIndexes:
    """The lookup table of `v_grant_key` reads through two partial indexes. Without the second,
    the `min` of each `person_id` is a full read of `grants`. 3,000 grants of 300 ids with a NIF
    and 30 without, analyzed so that the planner chooses by its estimates."""

    @pytest.fixture
    def seeded(self, conn):
        _seed_grants(conn, [
            _grant(i, beneficiary_nif=f"A{i % 300:08d}", person_id=7000 + i % 300)
            for i in range(3_000)
        ] + [
            _grant(3_000 + i, beneficiary_nif=None, person_id=7000 + i)
            for i in range(30)
        ])
        conn.commit()
        conn.execute("ANALYZE grants")
        return conn

    def test_it_reads_through_both_partial_indexes(self, seeded):
        try:
            seeded.execute("SET LOCAL jit = off")
            row = seeded.execute(
                "EXPLAIN (FORMAT JSON) SELECT * FROM v_grant_key").fetchone()
        finally:
            seeded.rollback()
        assert row is not None
        assert {"grants_person_id_without_nif_current_idx",
                "grants_person_id_with_nif_current_idx"} <= _plan_indexes(row[0][0]["Plan"])
