"""`python -m boe_agent.commands.metrics`: the report's shape, its read-only discipline and its period.

The population is that of `tests/db/test_metrics.py` (one grantor with {60, 30, 10}, two of them without a
NIF) plus a contract with a buyer and an entity for the NIF that is in both ledgers. Every seed is committed
before `_main`, because a read rolls the transaction back.
"""

from datetime import date
from itertools import takewhile
from decimal import Decimal
from pathlib import Path

import pytest
from psycopg import sql

from boe_agent.commands import metrics
from boe_agent.db import migrations
from boe_agent.db.stored_figures import STORED_VIEWS
from boe_agent.db.grantors import project_grantors
from boe_agent.domain.share import Share
from boe_agent.db.dossier import PERIOD_QUERY
from boe_agent.domain.commitments import COMMITMENTS_LABEL
from boe_agent.db.buyers import project_buyers
from boe_agent.db.routes import classify_routes
from tests.support.stored_figures import remove, recompute
from tests.support.network_scanner import imported_network_names
# `seeded` is a fixture: importing it registers it here, renamed because this module has its own.
from tests.db.test_sme_cpv_pages import seeded as seeded_cpv  # noqa: F401 -- a fixture, registered by import
from tests.db.test_metrics import _grant
from tests.db.test_period import _add_notice
from tests.db.test_views import (
    _seed_grants,
    _seed_contracts,
    _seed_entity,
    _seed_boe_observation,
    _seed_swept_window,
)
from tests.support.connections import UnclosableConnection

pytestmark = pytest.mark.db

#: The views in report order with their ledgers, written here and not read from the module.
EXPECTED = (
    ("v_metric_grantor_concentration", ("grants",)),
    ("v_metric_beneficiary_dependency", ("grants",)),
    ("v_metric_repeated_pairs", ("grants",)),
    ("v_metric_composition", ("grants", "contracts")),
    ("v_metric_month_end", ("grants",)),
    ("v_metric_buyer_concentration", ("contracts",)),
    ("v_metric_buyer_concentration_top3", ("contracts",)),
    ("v_metric_awardee_dependency", ("contracts",)),
    ("v_metric_buyer_awardee_pairs", ("contracts",)),
    ("v_metric_overlap", ("contracts",)),
    ("v_metric_procedure", ("contracts",)),
    ("v_metric_cpv", ("contracts",)),
    ("v_metric_sme", ("contracts",)),
    ("v_metric_route", ("grants",)),
)


#: The row cap, written here and not read from `metrics.MAX_ROWS`.
EXPECTED_MAX_ROWS = 20


def _one(conn, query: str, parameters=()):
    """The first row of `query`, rolled back: `read_metrics` needs a connection with no open
    transaction."""
    try:
        with conn.cursor() as cur:
            cur.execute(query, parameters)
            return cur.fetchone()
    finally:
        conn.rollback()


def _execute(capsys, arguments: list[str] | None = None) -> list[str]:
    """`_main` with `arguments` (none: everything loaded), never with pytest's `sys.argv`."""
    metrics._main(arguments or [])
    return capsys.readouterr().out.splitlines()


def _blocks(lines: list[str]) -> list[list[str]]:
    """One block per `## v_metric_` line, up to the `not computable:` lines. The period block before
    them belongs to no metric."""
    blocks = []
    for line in lines:
        if line.startswith("## period"):
            continue
        if line.startswith("## "):
            blocks.append([line])
        elif line.startswith("not computable:"):
            break
        elif blocks:
            blocks[-1].append(line)
    return blocks


def _companions(block: list[str], ledger: str) -> list[str]:
    start = block.index(f"companion figures [{ledger}]:")
    end_at = start + 1
    while end_at < len(block) and block[end_at].startswith("   ") and not block[end_at].startswith("companion figures"):
        end_at += 1
    return block[start + 1:end_at]


@pytest.fixture
def conn(migrated_connection, monkeypatch):
    monkeypatch.setattr(metrics, "connect_db", lambda: UnclosableConnection(migrated_connection))
    return migrated_connection


@pytest.fixture
def seeded(conn):
    _seed_grants(
        conn,
        [
            _grant(0, beneficiary_nif="A08435356", person_id=1001,
                   face_amount=Decimal("60"), aid_equivalent=Decimal("60")),
            _grant(1, beneficiary_nif=None, person_id=2002,
                   face_amount=Decimal("30"), aid_equivalent=Decimal("30")),
            _grant(2, beneficiary_nif=None, person_id=3003,
                   face_amount=Decimal("10"), aid_equivalent=Decimal("10")),
        ],
    )
    _seed_contracts(conn, [{"awardee_nif": "A08435356"}])
    _seed_entity(conn, "A08435356", "EMPRESA DE PRUEBA", "company")
    project_grantors(conn)
    project_buyers(conn)
    classify_routes(conn)
    conn.commit()
    return conn


class TestReport:
    def test_the_headers_in_order_with_their_ledger(self, seeded, capsys):
        lines = _execute(capsys)
        headers = [l.rsplit(" (", 1)[0] for l in lines if l.startswith("## ")]
        # The period block goes before the first metric.
        assert headers == ["## period: everything loaded, no month filter"] + [
            f"## {v} [{', '.join(ls)}]" for v, ls in EXPECTED
        ]

    def test_after_each_metric_its_companions_and_after_the_rows(self, seeded, capsys):
        blocks = _blocks(_execute(capsys))
        assert len(blocks) == len(EXPECTED)
        for block, (view_name, ledgers) in zip(blocks, EXPECTED):
            assert block[0].startswith(f"## {view_name} ")
            first_view = min(block.index(f"companion figures [{l}]:") for l in ledgers)
            rows = [i for i, l in enumerate(block[:first_view]) if l.startswith("   ")]
            # The metric has rows, and they all go before the companion figures.
            assert rows, block
            assert all(l.startswith("   ") or l.startswith("companion figures")
                       for l in block[first_view:]), block
            for ledger in ledgers:
                companions = _companions(block, ledger)
                assert companions, (view_name, ledger)
                if ledger == "grants":
                    assert any(c.startswith("   unattributed grants: ") for c in companions)
                else:
                    assert any(c.startswith("   awardee without a key: ") for c in companions)

    def test_the_companions_in_coverage_shape(self, seeded, capsys):
        blocks = _blocks(_execute(capsys))
        num, denom, pop = _one(
            seeded,
            "SELECT numerator, denominator, population FROM v_coverage"
            " WHERE ledger = 'grants' AND figure = 'unattributed grants' AND day_window IS NULL",
        )
        share = Share(num, denom, pop)
        assert f"   unattributed grants: {num}/{denom} = {share.percentage:.3f}%  [{pop}]" in (
            _companions(blocks[0], "grants")
        )

    def test_grantor_concentration_comes_out_as_pairs(self, seeded, capsys):
        lines = _execute(capsys)
        grantor, euros, top1, top3, hhi = _one(
            seeded,
            "SELECT grantor_id, euros, top1_euros, top3_euros, hhi"
            " FROM v_metric_grantor_concentration",
        )
        p1 = Share(top1, euros, "").percentage
        p3 = Share(top3, euros, "").percentage
        assert f"top1 = {top1}/{euros} = {p1:.3f}%" == "top1 = 60/100 = 60.000%"
        assert (
            f"   {grantor} · 3 · 3 · {euros} · top1 = {top1}/{euros} = {p1:.3f}%"
            f" · top3 = {top3}/{euros} = {p3:.3f}% · {hhi}"
        ) in lines
        assert str(hhi) == "4600.00"

    def test_the_warning_sits_between_header_and_composition_rows(self, seeded, capsys):
        lines = _execute(capsys)
        header = next(i for i, l in enumerate(lines)
                      if l.startswith("## v_metric_composition [grants, contracts] ("))
        warning = metrics.PRIORITIES_WARNING.splitlines()
        assert 1 <= len(warning) <= 4
        assert "health" in metrics.PRIORITIES_WARNING.lower()
        assert "defence" in metrics.PRIORITIES_WARNING.lower()
        assert lines[header + 1:header + 1 + len(warning)] == warning
        first_row = next(
            i for i in range(header + 1, len(lines)) if lines[i].startswith("   entity_kind")
            or lines[i].startswith("   level1")
        )
        assert first_row > header + len(warning)

    def test_the_named_absences_and_no_longer_the_route(self, seeded, capsys):
        lines = _execute(capsys)
        absences = [l for l in lines if l.startswith("not computable: ")]
        assert [a.split(" — ")[0] for a in absences] == [
            "not computable: purpose",
            "not computable: lots nobody won",
        ]
        assert all(len(a.split(" — ")[1]) > 10 for a in absences)
        assert not any("award route" in a for a in absences)
        assert not any("procedure" in l for l in absences)

    def test_the_last_line_is_the_commitments_label(self, seeded, capsys):
        # Printed once, last. `report_lines` leaves it out because the web page already carries it.
        lines = _execute(capsys)
        assert lines[-1] == COMMITMENTS_LABEL
        assert lines.count(COMMITMENTS_LABEL) == 1
        assert lines[-2].startswith("not computable: ")

    def test_the_range_with_its_error_and_then_its_companions(self, seeded, capsys):
        blocks = _blocks(_execute(capsys))
        block = next(b for b in blocks if b[0].startswith("## v_metric_route "))
        (euros,) = _one(seeded, "SELECT euros FROM v_metric_route")
        assert block[0] == "## v_metric_route [grants] (1 rows)"
        assert f"   ESTADO: 1 calls · {euros} €" in block
        assert f"      competitive: 1/1 calls · {euros}/{euros} €" in block
        assert block[1].startswith(
            "   award route by title (regex-v1), per level1, over the calls with a classified"
            " route (the rest are in the companion figures): "
        )
        error = next(i for i, l in enumerate(block) if l.startswith("   measured error of regex-v1"))
        assert error < block.index("companion figures [grants]:")
        # The labeller comes from the packaged test rows.
        assert "labelled by claude-opus-5-5, a model, not reviewed by a person;" in (
            block[error]
        )
        assert (
            "   call without a classified route: 0/1 = 0.000%"
            "  [calls with current grants]"
        ) in _companions(block, "grants")

    def test_an_empty_db_prints_headers_without_rows_and_companions(self, conn, capsys):
        blocks = _blocks(_execute(capsys))
        assert [b[0] for b in blocks] == [
            f"## {v} [{', '.join(ls)}] (0 rows)" for v, ls in EXPECTED
        ]
        for block, (_view, ledgers) in zip(blocks, EXPECTED):
            assert "(no rows)" in block
            for ledger in ledgers:
                companions = _companions(block, ledger)
                assert companions
                assert all("0/0 = no denominator" in c for c in companions
                           if "unattributed grants" in c)

    def test_the_procedure_mix_shows_its_rows_and_its_companion(
        self, conn, capsys
    ):
        # One row per code, the null one as `-`, and its pair among the companion figures.
        _seed_contracts(
            conn,
            [
                {"procedure_code": "3", "procedure_raw": "Negociado sin publicidad",
                 "contract_type_code": None, "contract_type_raw": None},
                {"procedure_code": None, "procedure_raw": None,
                 "contract_type_code": None, "contract_type_raw": None},
            ],
        )
        conn.commit()
        block = next(
            b for b in _blocks(_execute(capsys))
            if b[0].startswith("## v_metric_procedure ")
        )
        assert block[0] == "## v_metric_procedure [contracts] (2 rows)"
        assert "   3 · Negociado sin publicidad · 1 · 1 · 1000.00 · 0" in block
        assert "   - · - · 1 · 1 · 1000.00 · 0" in block
        assert (
            "   lot without a procedure: 1/2 = 50.000%  "
            "[current lots]"
        ) in _companions(block, "contracts")


class TestShareWithoutNumerator:
    """A buyer whose only awardee has a masked NIF has a NULL `top1_euros` in the view. It prints as
    `no key` and must not raise. No database."""

    def test_the_masked_buyer_row_does_not_raise(self):
        row = (
            "contracts", "S2830149G", 1, 0, Decimal("76047.78"),
            Decimal("76047.78"), None, None, Decimal("0"),
        )
        assert metrics._row("v_metric_buyer_concentration", row) == (
            "   S2830149G · 1 · 0 · 76047.78 · 76047.78 ·"
            " top1 = -/76047.78 = no key · - · 0"
        )


class TestSharedLots:
    """`shared_euros` is printed by both views. A 9000.00 lot with two keyed awardees and a 500.00 one
    with a single one: 9500.00 is the buyer's total."""

    @staticmethod
    def _block(lines, view_name):
        return next(b for b in _blocks(lines) if b[0].startswith(f"## {view_name} "))

    def test_both_views_print_shared_euros(self, conn, capsys):
        _seed_contracts(
            conn,
            [
                {"document_id": "BOE-B-2025-80001", "lot": "1",
                 "awardee_nif": "A08435356", "awardee_raw": "EMPRESA A",
                 "award_amount": Decimal("9000.00"), "row_hash": f"{80_001:064x}"},
                {"document_id": "BOE-B-2025-80001", "lot": "1",
                 "awardee_nif": "B12345674", "awardee_raw": "EMPRESA B",
                 "award_amount": Decimal("9000.00"), "row_hash": f"{80_002:064x}"},
                {"document_id": "BOE-B-2025-80002", "lot": None,
                 "awardee_nif": "A08435356", "awardee_raw": "EMPRESA A",
                 "award_amount": Decimal("500.00"), "row_hash": f"{80_003:064x}"},
            ],
        )
        # A NIF is in the overlap only with a current grant: one for each.
        _seed_grants(conn, [
            _grant(0, beneficiary_nif="A08435356", face_amount=Decimal("40"),
                   aid_equivalent=Decimal("40")),
            _grant(1, beneficiary_nif="B12345674", face_amount=Decimal("7"),
                   aid_equivalent=Decimal("7")),
        ])
        conn.commit()

        lines = _execute(capsys)

        buyer = self._block(lines, "v_metric_buyer_concentration")
        assert buyer[1].endswith(" · hhi · shared_euros")
        assert (
            "   Q2826000H · 3 · 2 · 9500.00 · 0 · top1 = 500.00/9500.00 = 5.263%"
            " · 10000.00 · 9000.00"
        ) in buyer
        overlap = self._block(lines, "v_metric_overlap")
        assert overlap[1].endswith(" · grants_euros · shared_euros")
        assert "   A08435356 · 2 · 500.00 · 1 · 40 · 9000.00" in overlap
        assert "   B12345674 · 1 · 0 · 1 · 7 · 9000.00" in overlap

    def test_a_buyer_whose_keyed_awardees_only_have_shared_lots(
        self, conn, capsys
    ):
        # Keyed awardees whose lots are all shared have no own money: `top1_euros = 0` and `hhi` NULL.
        # That prints as the pair `0/7000.00`, not as `no key`: there are two of them, and
        # `shared_euros` says where the 7000.00 are.
        _seed_contracts(
            conn,
            [
                {"document_id": "BOE-B-2025-80010", "lot": "1",
                 "awardee_nif": "A08435356", "awardee_raw": "EMPRESA A",
                 "award_amount": Decimal("7000.00"), "row_hash": f"{80_010:064x}"},
                {"document_id": "BOE-B-2025-80010", "lot": "1",
                 "awardee_nif": "B12345674", "awardee_raw": "EMPRESA B",
                 "award_amount": Decimal("7000.00"), "row_hash": f"{80_011:064x}"},
            ],
        )
        conn.commit()
        assert _one(
            conn, "SELECT top1_euros, hhi FROM v_metric_buyer_concentration"
        ) == (Decimal("0"), None)

        buyer = self._block(_execute(capsys), "v_metric_buyer_concentration")

        assert buyer[0] == "## v_metric_buyer_concentration [contracts] (1 rows)"
        assert (
            "   Q2826000H · 2 · 2 · 7000.00 · 0 · top1 = 0/7000.00 = 0.000% · - · 7000.00"
        ) in buyer


class TestProcedureAndSharedLotMetrics:
    """The three blocks right after the buyer concentration, with shares as pairs.

    A 9000.00 lot shared by A and B and a 500.00 lot of A alone, neither with a notice in L0. B only has
    the shared lot, so its main buyer share is 0 of 0 and it has no main buyer; the pairs' months are
    null."""

    @pytest.fixture
    def with_a_shared_lot(self, conn):
        _seed_contracts(
            conn,
            [
                {"document_id": "BOE-B-2025-80001", "lot": "1",
                 "awardee_nif": "A08435356", "awardee_raw": "EMPRESA A",
                 "award_amount": Decimal("9000.00"), "row_hash": f"{80_001:064x}"},
                {"document_id": "BOE-B-2025-80001", "lot": "1",
                 "awardee_nif": "B12345674", "awardee_raw": "EMPRESA B",
                 "award_amount": Decimal("9000.00"), "row_hash": f"{80_002:064x}"},
                {"document_id": "BOE-B-2025-80002", "lot": None,
                 "awardee_nif": "A08435356", "awardee_raw": "EMPRESA A",
                 "award_amount": Decimal("500.00"), "row_hash": f"{80_003:064x}"},
            ],
        )
        conn.commit()
        return conn

    def test_the_three_blocks_behind_the_buyer(self, with_a_shared_lot, capsys):
        headers = [l.split(" [")[0] for l in _execute(capsys) if l.startswith("## v_")]
        buyer = headers.index("## v_metric_buyer_concentration")
        assert headers[buyer + 1:buyer + 4] == [f"## {v}" for v in PROCEDURE_AND_SHARED_VIEWS]

    def test_the_top3_comes_out_as_a_pair(self, with_a_shared_lot, capsys):
        block = _block(_execute(capsys), "v_metric_buyer_concentration_top3")
        assert block[:3] == [
            "## v_metric_buyer_concentration_top3 [contracts] (1 rows)",
            "   buyer_nif · awardees · euros · top3 = top3_euros/euros",
            "   Q2826000H · 2 · 9500.00 · top3 = 500.00/9500.00 = 5.263%",
        ]
        assert block[3] == "companion figures [contracts]:"
        assert any(c.startswith("   awardee without a key: ")
                   for c in _companions(block, "contracts"))

    def test_dependency_is_a_pair_and_shared_only_has_no_denominator(
        self, with_a_shared_lot, capsys
    ):
        block = _block(_execute(capsys), "v_metric_awardee_dependency")
        assert block[:4] == [
            "## v_metric_awardee_dependency [contracts] (2 rows)",
            "   nif · contracts · buyers · euros · main = main_buyer_euros/euros"
            " · main_buyer · shared_euros",
            "   A08435356 · 2 · 1 · 500.00 · main = 500.00/500.00 = 100.000%"
            " · Q2826000H · 9000.00",
            "   B12345674 · 1 · 1 · 0 · main = 0/0 = no denominator · - · 9000.00",
        ]
        assert block[4] == "companion figures [contracts]:"

    def test_the_pairs_come_out_with_their_tallies(self, with_a_shared_lot, capsys):
        block = _block(_execute(capsys), "v_metric_buyer_awardee_pairs")
        assert block[:4] == [
            "## v_metric_buyer_awardee_pairs [contracts] (2 rows)",
            "   buyer_nif · nif · contracts · notices · distinct_months · euros"
            " · shared_euros",
            "   Q2826000H · A08435356 · 2 · 2 · - · 500.00 · 9000.00",
            "   Q2826000H · B12345674 · 1 · 1 · - · 0 · 9000.00",
        ]
        assert block[4] == "companion figures [contracts]:"


class TestTheCap:
    """At most `EXPECTED_MAX_ROWS` rows per view, with the true count in the header."""

    def test_twenty_five_beneficiaries_twenty_rows_and_the_true_count(self, conn, capsys):
        _seed_grants(
            conn,
            [_grant(i, beneficiary_nif=None, person_id=6000 + i,
                    face_amount=Decimal(i + 1), aid_equivalent=Decimal(i + 1))
             for i in range(25)],
        )
        project_grantors(conn)
        conn.commit()
        (count,) = _one(conn, "SELECT count(*) FROM v_metric_beneficiary_dependency")
        assert count == 25

        blocks = _blocks(_execute(capsys))

        dependency = blocks[1]
        assert dependency[0] == (
            "## v_metric_beneficiary_dependency [grants] (25 rows)"
        )
        end_at = dependency.index("companion figures [grants]:")
        rows = dependency[2:end_at]  # after the header and the column line
        assert rows[-1] == "   … and 5 more rows"
        assert len(rows[:-1]) == EXPECTED_MAX_ROWS
        # A view with a single row has no line for the rest.
        assert blocks[0][0].endswith("(1 rows)")
        assert not any(l.startswith("   … and ") for l in blocks[0])

    def test_the_twenty_printed_are_those_with_most_money(self, conn, capsys):
        # Sorted by key, the lowest `person_no:` ids (1..20 euros) would be printed. Two beneficiaries
        # tie at 25 euros, so the key decides between them.
        _seed_grants(
            conn,
            [_grant(i, beneficiary_nif=None, person_id=6000 + i,
                    face_amount=Decimal(min(i + 1, 25)), aid_equivalent=Decimal(min(i + 1, 25)))
             for i in range(26)],
        )
        project_grantors(conn)
        conn.commit()

        dependency = _blocks(_execute(capsys))[1]

        end_at = dependency.index("companion figures [grants]:")
        rows = dependency[2:end_at - 1]
        assert dependency[end_at - 1] == "   … and 6 more rows"
        keys_and_euros = [(f.split(" · ")[0].strip(), f.split(" · ")[3]) for f in rows]
        assert keys_and_euros == (
            [("idp:6024", "25"), ("idp:6025", "25")]
            + [(f"idp:{6000 + i}", f"{i + 1}") for i in range(23, 5, -1)]
        )


#: The money order of each view, written here and not read from `metrics.COLUMNS`. The overlap sorts by one
#: ledger and then the other, never by their sum. `month_end` and `route` have a fixed order.
ORDER_BY_MONEY = {
    "v_metric_grantor_concentration": lambda f: (-f["euros"], f["grantor_id"]),
    "v_metric_beneficiary_dependency": lambda f: (-f["euros"], f["key"]),
    "v_metric_repeated_pairs": lambda f: (-f["euros"], f["grantor_id"], f["key"]),
    "v_metric_composition": lambda f: (f["ledger"] != "grants", f["axis"], -f["euros"], f["value"]),
    "v_metric_buyer_concentration": lambda f: (-f["euros"], f["buyer_nif"]),
    "v_metric_buyer_concentration_top3": lambda f: (-f["euros"], f["buyer_nif"]),
    "v_metric_awardee_dependency": lambda f: (-f["euros"], f["nif"]),
    "v_metric_buyer_awardee_pairs": lambda f: (-f["euros"], f["buyer_nif"], f["nif"]),
    "v_metric_overlap": lambda f: (
        -f["contracts_euros"], -f["grants_euros"], f["nif"]),
    "v_metric_procedure": lambda f: (-f["euros"], f["procedure_code"]),
}

#: The order by key, to check that the seed tells the two orders apart.
ORDER_BY_KEY = {
    "v_metric_grantor_concentration": lambda f: (f["grantor_id"],),
    "v_metric_beneficiary_dependency": lambda f: (f["key"],),
    "v_metric_repeated_pairs": lambda f: (f["grantor_id"], f["key"]),
    "v_metric_composition": lambda f: (f["ledger"] != "grants", f["axis"], f["value"]),
    "v_metric_buyer_concentration": lambda f: (f["buyer_nif"],),
    "v_metric_buyer_concentration_top3": lambda f: (f["buyer_nif"],),
    "v_metric_awardee_dependency": lambda f: (f["nif"],),
    "v_metric_buyer_awardee_pairs": lambda f: (f["buyer_nif"], f["nif"]),
    "v_metric_overlap": lambda f: (f["nif"],),
    "v_metric_procedure": lambda f: (f["procedure_code"],),
}

#: What ties in each view: two rows must share it or the tie-break is not exercised.
TIE = {
    "v_metric_grantor_concentration": lambda f: f["euros"],
    "v_metric_beneficiary_dependency": lambda f: f["euros"],
    "v_metric_repeated_pairs": lambda f: f["euros"],
    "v_metric_composition": lambda f: (f["ledger"], f["axis"], f["euros"]),
    "v_metric_buyer_concentration": lambda f: f["euros"],
    "v_metric_buyer_concentration_top3": lambda f: f["euros"],
    "v_metric_awardee_dependency": lambda f: f["euros"],
    "v_metric_buyer_awardee_pairs": lambda f: f["euros"],
    "v_metric_overlap": lambda f: f["contracts_euros"],
    "v_metric_procedure": lambda f: f["euros"],
}


class TestOrderByMoney:
    """Every view comes out by money, largest first, and the key breaks ties, so the cap keeps the
    largest figures and two runs agree. Money runs against the keys and has ties. All four awardees hold
    a grant, which the overlap requires, and two tie in contract money."""

    @pytest.fixture
    def populated(self, conn):
        grants = [
            # (level1, level3, beneficiary, euros)
            ("LOCAL", "DG A", {"beneficiary_nif": "A08435356", "person_id": 7001}, "100"),
            ("ESTADO", "DG B", {"beneficiary_nif": "B12345674", "person_id": 7002}, "300"),
            ("ESTADO", "DG C", {"beneficiary_nif": "G28197564", "person_id": 7003}, "50"),
            ("ESTADO", "DG C", {"person_id": 7004}, "50"),
            ("AUTONOMICA", "DG D", {"person_id": 7005}, "100"),
            ("ESTADO", "DG B", {"beneficiary_nif": "B96863766", "person_id": 7006}, "50"),
        ]
        _seed_grants(conn, [
            _grant(i, level1=level1, level3=level3,
                   **{"beneficiary_nif": None, **beneficiary},
                   face_amount=Decimal(euros), aid_equivalent=Decimal(euros))
            for i, (level1, level3, beneficiary, euros) in enumerate(grants)
        ])
        lots = [
            # (buyer, awardee, euros, procedure)
            ("Q2826000H", "A08435356", "1000.00", "1"),
            ("S2830149G", "B12345674", "5000.00", "2"),
            ("Q2866001G", "B96863766", "1000.00", "3"),
            ("Q2826000H", "G28197564", "1000.00", "4"),
            ("Q2866001G", "G28197564", "1000.00", "4"),
            # Three tied lots of one more buyer: with eight pairs PostgreSQL's sort is no longer a stable
            # insertion, so dropping the NIF tie-break shows. With five pairs it did not.
            ("Q2801660H", "A28017895", "700.00", "2"),
            ("Q2801660H", "B28015865", "700.00", "2"),
            ("Q2801660H", "A80907397", "700.00", "2"),
        ]
        _seed_contracts(conn, [
            {"document_id": f"BOE-B-2025-{81_000 + i}", "buyer_nif": buyer,
             "awardee_nif": nif, "award_amount": Decimal(euros),
             "procedure_code": code, "procedure_raw": f"procedimiento {code}",
             "row_hash": f"{81_000 + i:064x}"}
            for i, (buyer, nif, euros, code) in enumerate(lots)
        ])
        for nif in ("A08435356", "B12345674", "B96863766", "G28197564"):
            _seed_entity(conn, nif, f"EMPRESA {nif}", "company")
        project_grantors(conn)
        project_buyers(conn)
        conn.commit()
        return conn

    @pytest.mark.parametrize("view_name", ORDER_BY_MONEY)
    def test_by_money_descending_and_the_key_breaks_ties(self, populated, view_name):
        columns = ("ledger", *metrics.COLUMNS[view_name][0])
        rows = [dict(zip(columns, f)) for f in metrics.read_metrics(populated).rows[view_name]]

        assert len(rows) >= 3, rows
        # The seed tells both orders apart and has a money tie.
        assert sorted(rows, key=ORDER_BY_KEY[view_name]) != sorted(
            rows, key=ORDER_BY_MONEY[view_name])
        ties = [TIE[view_name](f) for f in rows]
        assert len(set(ties)) < len(ties), rows
        assert rows == sorted(rows, key=ORDER_BY_MONEY[view_name])


class TestReadsOnly:

    def test_it_applies_no_migrations_and_exits_zero(self, conn, monkeypatch, capsys):
        def _broken(*args, **kwargs):
            raise AssertionError("metrics._main must not apply migrations")

        monkeypatch.setattr(migrations, "apply", _broken)
        monkeypatch.setattr(metrics, "apply", _broken, raising=False)

        _execute(capsys)  # returns normally: exit 0

    def test_it_imports_nothing_from_the_network(self):
        code = Path(metrics.__file__).read_text(encoding="utf-8")
        assert imported_network_names(code) == []
        assert "boe_agent.network" not in code


# --- the period ----------------------------------------------------------------

#: The dates line, written here and not read from the module.
DATES = (
    "dates: a grant counts in the month of its award day, and a contract in the month"
    " of the day the BOE published its notice (two different events)"
)

#: The two headers of the companion figures under a period.
PERIOD_NOTE = "(of the period)"
NO_DATE_NOTE = "(over everything loaded, they have no date)"


class TestArguments:
    """`read_period`: whole `YYYY-MM` months, none, one or two. No database."""

    def test_without_arguments_it_is_everything_loaded(self):
        assert metrics.read_period([]) is None

    def test_one_month_is_that_half_open_month(self):
        period = metrics.read_period(["2025-02"])
        assert period is not None
        assert (period.since, period.until) == (date(2025, 2, 1), date(2025, 3, 1))
        assert period.months() == ["2025-02"]
        assert period.adjustments() == {
            "boe.period_since": "2025-02-01", "boe.period_until": "2025-03-01"}

    def test_two_months_both_included_and_december_changes_year(self):
        period = metrics.read_period(["2024-12", "2025-02"])
        assert period is not None
        assert (period.since, period.until) == (date(2024, 12, 1), date(2025, 3, 1))
        assert period.months() == ["2024-12", "2025-01", "2025-02"]
        december = metrics.read_period(["2024-12"])
        assert december is not None and december.until == date(2025, 1, 1)

    def test_the_same_month_twice_is_one_month(self):
        assert metrics.read_period(["2025-02", "2025-02"]) == metrics.read_period(["2025-02"])

    @pytest.mark.parametrize("arguments", [
        ["2025-13"], ["2025-00"], ["2025-1"], ["25-01"], ["2025-01-01"], ["2025/01"],
        ["\uff12\uff10\uff12\uff15-01"], ["0000-01"], [""], [" 2025-01"], ["2025-01\n"],
        ["9999-12"], ["2025-01", "2025-13"],
    ])
    def test_a_misspelled_month_is_not_a_period(self, arguments):
        with pytest.raises(metrics.InvalidPeriod):
            metrics.read_period(arguments)

    @pytest.mark.parametrize(("arguments", "reason"), [
        pytest.param(["2025-03", "2025-01"], "2025-03 is after 2025-01", id="reversed"),
        pytest.param(["2025-01", "2025-02", "2025-03"], "at most two months", id="three"),
    ])
    def test_reversed_or_three_months_are_refused_with_the_reason(self, arguments, reason):
        with pytest.raises(metrics.InvalidPeriod, match=reason):
            metrics.read_period(arguments)


class TestBadUsageExitsTwo:
    """The period is read before measuring and connecting. No database."""

    @pytest.mark.parametrize("arguments", [
        ["2025-13"], ["2025-03", "2025-01"], ["2025-01", "2025-02", "2025-03"],
    ])
    def test_it_exits_2_with_usage_without_measuring_or_connecting(self, monkeypatch, capsys, arguments):
        def _must_not_run(*args, **kwargs):
            raise AssertionError("a misspelt period must not measure or connect")

        monkeypatch.setattr(metrics, "load_test_set", _must_not_run)
        monkeypatch.setattr(metrics, "connect_db", _must_not_run)
        with pytest.raises(SystemExit) as info:
            metrics._main(arguments)
        assert info.value.code == 2
        capture = capsys.readouterr()
        assert capture.out == ""
        assert (
            "usage: python -m boe_agent.commands.metrics [YYYY-MM [YYYY-MM]]" in capture.err
        )


#: Period rows as `PERIOD_QUERY` gives them: January and March swept, February not, three BOE days.
OF_THE_PERIOD = [
    ("grants", "windows of the month swept", "2025-01", Decimal(31), Decimal(31),
     "days of the award month"),
    ("grants", "windows of the month swept", "2025-03", Decimal(10), Decimal(31),
     "days of the award month"),
    ("contracts", "summary completeness", "2025-01-02", Decimal(5), Decimal(5), "notices"),
    ("contracts", "summary completeness", "2025-01-31", Decimal(4), Decimal(5), "notices"),
    ("contracts", "summary completeness", "2025-03-03", Decimal(2), Decimal(2), "notices"),
]

COMPANIONS = [("grants", "x", Decimal(1), Decimal(2), "p"),
              ("contracts", "y", Decimal(0), Decimal(0), "q")]


def _report(period) -> list[str]:
    rows: dict[str, list[tuple]] = {view_name: [] for view_name in metrics.VIEWS}
    return metrics.report_lines(rows, COMPANIONS, (), in_period=OF_THE_PERIOD,
                                page_companions=[], period=period)


def _period_block(lines: list[str]) -> list[str]:
    first_view = next(i for i, l in enumerate(lines) if l.startswith("## v_metric_"))
    return lines[:first_view]


class TestThePeriodBlock:
    """Before the first metric: what was asked, the dates line and what the data covers. No database."""

    def test_without_period_everything_loaded(self):
        assert _period_block(_report(None)) == [
            "## period: everything loaded, no month filter",
            DATES,
            "period swept [grants]:",
            "grants/windows of the month swept/2025-01: 31/31 = 100.000%"
            "  [days of the award month]",
            "grants/windows of the month swept/2025-03: 10/31 = 32.258%"
            "  [days of the award month]",
            "period observed [contracts]: 3 windows with a summary, 2025-01-02..2025-03-03",
        ]

    def test_with_period_each_requested_month_and_the_unswept_one_says_so(self):
        assert _period_block(_report(metrics.read_period(["2025-02", "2025-03"]))) == [
            "## period: 2025-02..2025-03 (2 months requested)",
            DATES,
            "period swept [grants]:",
            "grants/windows of the month swept/2025-02: no swept window;"
            " these are not zeros, the data has not been looked at",
            "grants/windows of the month swept/2025-03: 10/31 = 32.258%"
            "  [days of the award month]",
            "period observed [contracts]: 1 windows with a summary, 2025-03-03..2025-03-03",
            "contracts/summary completeness/2025-02: no window with a summary;"
            " these are not zeros, the data has not been looked at",
        ]

    def test_a_month_without_summary_between_two_with_one_is_named(self):
        # January and March have days with a summary and February none: `first..last` alone would read
        # as continuous.
        assert _period_block(_report(metrics.read_period(["2025-01", "2025-03"])))[-2:] == [
            "period observed [contracts]: 3 windows with a summary, 2025-01-02..2025-03-03",
            "contracts/summary completeness/2025-02: no window with a summary;"
            " these are not zeros, the data has not been looked at",
        ]

    def test_a_month_with_nothing_looked_at(self):
        assert _period_block(_report(metrics.read_period(["2025-02"]))) == [
            "## period: 2025-02 (1 month requested)",
            DATES,
            "period swept [grants]:",
            "grants/windows of the month swept/2025-02: no swept window;"
            " these are not zeros, the data has not been looked at",
            "period observed [contracts]: no window with a summary",
            "contracts/summary completeness/2025-02: no window with a summary;"
            " these are not zeros, the data has not been looked at",
        ]

    def test_consecutive_months_without_data_are_one_line_with_count(self):
        # The longest period `read_period` takes, 119,976 months. Each run of months without data is one
        # line with its count, so the loaded months bound the block.
        block = _period_block(_report(metrics.read_period(["0001-01", "9998-12"])))
        assert block == [
            "## period: 0001-01..9998-12 (119976 months requested)",
            DATES,
            "period swept [grants]:",
            "grants/windows of the month swept/0001-01..2024-12 (24288 months):"
            " no swept window; these are not zeros, the data has not been looked at",
            "grants/windows of the month swept/2025-01: 31/31 = 100.000%"
            "  [days of the award month]",
            "grants/windows of the month swept/2025-02: no swept window;"
            " these are not zeros, the data has not been looked at",
            "grants/windows of the month swept/2025-03: 10/31 = 32.258%"
            "  [days of the award month]",
            "grants/windows of the month swept/2025-04..9998-12 (95685 months):"
            " no swept window; these are not zeros, the data has not been looked at",
            "period observed [contracts]: 3 windows with a summary, 2025-01-02..2025-03-03",
            "contracts/summary completeness/0001-01..2024-12 (24288 months):"
            " no window with a summary; these are not zeros, the data has not been looked at",
            "contracts/summary completeness/2025-02: no window with a summary;"
            " these are not zeros, the data has not been looked at",
            "contracts/summary completeness/2025-04..9998-12 (95685 months):"
            " no window with a summary; these are not zeros, the data has not been looked at",
        ]

    def test_without_period_companions_as_usual(self):
        headers = [l for l in _report(None) if l.startswith("companion figures")]
        # Fourteen metrics, the composition with two ledgers: fifteen blocks.
        assert len(headers) == 15
        assert set(headers) == {"companion figures [grants]:", "companion figures [contracts]:"}


#: Companion figures as `v_coverage` gives them under a period: those that followed it are marked.
COMPANIONS_WITH_FLAG = [
    ("grants", "unattributed grants", Decimal(1), Decimal(4), "current grants, in the period"),
    ("grants", "kind", Decimal(1), Decimal(2), "entities with a NIF"),
    ("grants", "z last", Decimal(0), Decimal(3), "current grants, in the period"),
    ("contracts", "no domain", Decimal(1), Decimal(2), "current buyers"),
    ("contracts", "no key", Decimal(0), Decimal(0), "current contracts, in the period"),
]


class TestCompanionsWithPeriod:
    """With a period each ledger's companion figures split by the mark of their population: first the
    period ones, then the undated. No database."""

    def test_each_ledger_in_two_blocks_with_its_header(self):
        rows: dict[str, list[tuple]] = {view_name: [] for view_name in metrics.VIEWS}
        lines = metrics.report_lines(rows, COMPANIONS_WITH_FLAG, (), in_period=OF_THE_PERIOD,
                                     page_companions=[],
                                     period=metrics.read_period(["2025-01"]))
        assert _block(lines, "v_metric_month_end")[2:] == [
            f"companion figures [grants] {PERIOD_NOTE}:",
            "   unattributed grants: 1/4 = 25.000%  [current grants, in the period]",
            "   z last: 0/3 = 0.000%  [current grants, in the period]",
            f"companion figures [grants] {NO_DATE_NOTE}:",
            "   kind: 1/2 = 50.000%  [entities with a NIF]",
        ]
        assert _block(lines, "v_metric_procedure")[2:] == [
            f"companion figures [contracts] {PERIOD_NOTE}:",
            "   no key: 0/0 = no denominator  [current contracts, in the period]",
            f"companion figures [contracts] {NO_DATE_NOTE}:",
            "   no domain: 1/2 = 50.000%  [current buyers]",
        ]
        headers = [l for l in lines if l.startswith("companion figures")]
        assert len(headers) == 2 * 15

    def test_with_period_a_ledger_without_flag_goes_whole_to_undated(self):
        # With a period an unmarked row never goes under the plain header, even when its ledger has no
        # marked row.
        unmarked_contracts = [f for f in COMPANIONS_WITH_FLAG
                              if f[0] == "grants" or not f[4].endswith(", in the period")]
        rows: dict[str, list[tuple]] = {view_name: [] for view_name in metrics.VIEWS}
        lines = metrics.report_lines(rows, unmarked_contracts, (),
                                     in_period=OF_THE_PERIOD, page_companions=[],
                                     period=metrics.read_period(["2025-01"]))
        assert _block(lines, "v_metric_procedure")[2:] == [
            f"companion figures [contracts] {PERIOD_NOTE}:",
            f"companion figures [contracts] {NO_DATE_NOTE}:",
            "   no domain: 1/2 = 50.000%  [current buyers]",
        ]
        assert "companion figures [contracts]:" not in lines
        assert "companion figures [grants]:" not in lines

    def test_without_any_flag_one_block_as_usual(self):
        # The chat card calls `companion_lines` on what it reads without a period.
        unmarked =  [f for f in COMPANIONS_WITH_FLAG if not f[4].endswith(", in the period")]
        assert metrics.companion_lines("contracts", unmarked) == [
            "companion figures [contracts]:",
            "   no domain: 1/2 = 50.000%  [current buyers]",
        ]


class _RecordingCursor:
    def __init__(self, cursor, connection):
        self._cursor = cursor
        self._connection = connection

    def __enter__(self):
        self._cursor.__enter__()
        return self

    def __exit__(self, *exc):
        return self._cursor.__exit__(*exc)

    def execute(self, query, parameters=None):
        self._connection.record_note(query)
        self._cursor.execute(query, parameters)
        return self

    def __getattr__(self, name):
        return getattr(self._cursor, name)


class RecordingConnection:
    """Records each statement in the current transaction; `rollback` and `commit` open the next."""

    def __init__(self, conn):
        self._conn = conn
        self.transactions: list[list[str]] = [[]]

    def __getattr__(self, name):
        return getattr(self._conn, name)

    def record_note(self, query) -> None:
        if isinstance(query, sql.Composable):
            query = query.as_string(self._conn)
        self.transactions[-1].append(query)

    def cursor(self, *args, **kwargs):
        return _RecordingCursor(self._conn.cursor(*args, **kwargs), self)

    def execute(self, query, *args, **kwargs):
        self.record_note(query)
        return self._conn.execute(query, *args, **kwargs)

    def rollback(self):
        self._conn.rollback()
        self.transactions.append([])

    def commit(self):
        self._conn.commit()
        self.transactions.append([])

    def close(self):
        pass


class TestASingleTransaction:
    """Every view, both coverage views and the period in one transaction, with both `SET LOCAL` first."""

    def _transactions(self, conn, period) -> list[list[str]]:
        noted = RecordingConnection(conn)
        metrics.read_metrics(noted, period)
        return [t for t in noted.transactions if t]

    def test_with_period_settings_come_before_all_reads(self, seeded):
        (data,) = self._transactions(seeded, metrics.read_period(["2025-02"]))
        assert data[0] == "SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY"
        assert data[1:3] == [
            "SET LOCAL \"boe\".\"period_since\" = '2025-02-01'",
            "SET LOCAL \"boe\".\"period_until\" = '2025-03-01'",
        ]
        reads = [*(f"FROM {view_name} ORDER BY" for view_name in metrics.VIEWS),
                 metrics.COMPANIONS_QUERY, metrics._companions_query("v_coverage_pages"),
                 PERIOD_QUERY]
        for reading in reads:
            assert sum(reading in c for c in data[3:]) == 1, reading

    def test_without_period_a_single_one_and_no_settings(self, seeded):
        (data,) = self._transactions(seeded, None)
        assert not any("SET LOCAL" in c for c in data)
        for view_name in metrics.VIEWS:
            assert sum(f"FROM {view_name} ORDER BY" in c for c in data) == 1, view_name


@pytest.fixture
def two_months(conn):
    """A 60 grant on January 10 and a 500 one on February 10, a contract published on January 15, and
    that day swept in BDNS and observed in BOE. February is not loaded in either ledger."""
    _seed_grants(conn, [
        _grant(0, grant_date="2025-01-10", registration_date="2025-03-05",
               face_amount=Decimal("60"), aid_equivalent=Decimal("60")),
        _grant(1, grant_date="2025-02-10", registration_date="2025-03-05",
               face_amount=Decimal("500"), aid_equivalent=Decimal("500")),
    ])
    _seed_contracts(conn, [{"document_id": "BOE-B-2025-9101"}])
    _add_notice(conn, "BOE-B-2025-9101", "2025-01-15")
    _seed_swept_window(conn, "2025-01-15", "2025-01-20 06:00:00+00")
    _seed_boe_observation(conn, "2025-01-15", declared=1, stored=1,
                          observed_at="2025-01-15 10:00:00+00")
    project_grantors(conn)
    project_buyers(conn)
    classify_routes(conn)
    conn.commit()
    return conn


class TestStoredFigures:
    """`saved` without a period reads the `mv_` views. The seed comes after migrating, so without
    `recompute` they hold the rows of an empty database."""

    @pytest.fixture
    def recomputed(self, two_months):
        recompute(two_months)
        return two_months

    @staticmethod
    def _add_january_grant(conn) -> None:
        _seed_grants(conn, [_grant(2, grant_date="2025-01-20", registration_date="2025-03-05")])
        conn.commit()

    @staticmethod
    def _january_grants(reading) -> int:
        """January's grants in `v_metric_month_end`."""
        return reading.rows["v_metric_month_end"][0][2]

    def test_read_saved_metrics_gives_the_same_as_live(self, recomputed):
        stored = metrics.read_metrics(recomputed, saved=True)
        live = metrics.read_metrics(recomputed)
        assert stored == live
        # Two empty readings would be equal without comparing anything.
        assert live.companions and live.in_period and live.page_companions
        assert self._january_grants(live) == 1
        measures = metrics.measures()
        reports = [
            metrics.report_lines(
                reading.rows, reading.companions, measures, in_period=reading.in_period,
                page_companions=reading.page_companions)
            for reading in (stored, live)
        ]
        assert reports[0] == reports[1]

    def test_without_saved_figures_it_does_not_read_them(self, recomputed):
        before = metrics.read_metrics(recomputed, saved=True)
        self._add_january_grant(recomputed)
        assert self._january_grants(metrics.read_metrics(recomputed)) == 2
        assert metrics.read_metrics(recomputed, saved=True) == before

    def test_read_metrics_with_period_reads_live_even_if_asked_for_saved(self, recomputed):
        self._add_january_grant(recomputed)
        january = metrics.read_period(["2025-01"])
        reading = metrics.read_metrics(recomputed, january, saved=True)
        assert reading == metrics.read_metrics(recomputed, january)
        assert self._january_grants(reading) == 2

    def test_stored_figures_read_no_live_view(self, recomputed):
        before = metrics.read_metrics(recomputed)
        # Renamed, a `v_` view is not found by a read that still asks for it.
        for view_name in STORED_VIEWS:
            recomputed.execute(sql.SQL("ALTER VIEW {} RENAME TO {}").format(
                sql.Identifier(view_name), sql.Identifier(f"sin_{view_name}")))
        recomputed.commit()
        assert metrics.read_metrics(recomputed, saved=True) == before

    def test_without_the_stored_views_it_names_the_missing_one(self, recomputed):
        remove(recomputed)
        with pytest.raises(migrations.IncompleteSchema,
                           match="mv_coverage"):
            metrics.read_metrics(recomputed, saved=True)
        # Live reads do not need the stored views.
        assert self._january_grants(metrics.read_metrics(recomputed)) == 1
        january = metrics.read_period(["2025-01"])
        assert self._january_grants(metrics.read_metrics(recomputed, january, saved=True)) == 1


def _block(lines: list[str], view_name: str) -> list[str]:
    return next(b for b in _blocks(lines) if b[0].startswith(f"## {view_name} "))


def _month_end_months(lines: list[str]) -> list[str]:
    return [l.split(" · ")[0].strip() for l in _block(lines, "v_metric_month_end")
            if l.startswith("   2025-")]


class TestThePeriodOverTwoMonths:
    """`_main` end to end: one month's figures are not everything's, and the period block follows."""

    def test_without_period_both_months(self, two_months, capsys):
        lines = _execute(capsys)
        assert _period_block(lines) == [
            "## period: everything loaded, no month filter",
            DATES,
            "period swept [grants]:",
            "grants/windows of the month swept/2025-01: 1/31 = 3.226%"
            "  [days of the award month]",
            "period observed [contracts]: 1 windows with a summary, 2025-01-15..2025-01-15",
        ]
        assert _month_end_months(lines) == ["2025-01", "2025-02"]
        assert _block(lines, "v_metric_buyer_concentration")[0].endswith("(1 rows)")
        assert "companion figures [contracts]:" in lines

    def test_february_without_the_january_contract(self, two_months, capsys):
        lines = _execute(capsys, ["2025-02"])
        assert _period_block(lines) == [
            "## period: 2025-02 (1 month requested)",
            DATES,
            "period swept [grants]:",
            "grants/windows of the month swept/2025-02: no swept window;"
            " these are not zeros, the data has not been looked at",
            "period observed [contracts]: no window with a summary",
            "contracts/summary completeness/2025-02: no window with a summary;"
            " these are not zeros, the data has not been looked at",
        ]
        assert _month_end_months(lines) == ["2025-02"]
        assert "   2025-02 · 1 · 500" in " ".join(_block(lines, "v_metric_month_end"))
        assert _block(lines, "v_metric_buyer_concentration")[0].endswith("(0 rows)")
        # February's companion figures too: January's contract is only counted by the undated one.
        companions = _block(lines, "v_metric_buyer_concentration")[2:]
        assert companions[0] == f"companion figures [contracts] {PERIOD_NOTE}:"
        assert ("   awardee without a key: 0/0 = no denominator"
                "  [current contracts, in the period]") in companions
        undated =  companions[companions.index(f"companion figures [contracts] {NO_DATE_NOTE}:"):]
        assert ("   contract without a publication date: 0/1 = 0.000%"
                "  [current contracts (without a notice in L0: outside every period)]") in undated
        assert ("   unattributed grants: 0/1 = 0.000%  [current grants, in the period]"
                in _block(lines, "v_metric_month_end"))
        assert "companion figures [contracts]:" not in lines

    def test_january_with_its_contract(self, two_months, capsys):
        lines = _execute(capsys, ["2025-01"])
        assert _month_end_months(lines) == ["2025-01"]
        assert _block(lines, "v_metric_buyer_concentration")[0].endswith("(1 rows)")
        assert ("   awardee without a key: 0/1 = 0.000%  [current contracts, in the period]"
                in _block(lines, "v_metric_buyer_concentration"))


#: The three views between the buyer concentration and the overlap, written here.
PROCEDURE_AND_SHARED_VIEWS = (
    "v_metric_buyer_concentration_top3",
    "v_metric_awardee_dependency",
    "v_metric_buyer_awardee_pairs",
)


def _cpv_report(conn, period=None) -> list[str]:
    """`report_lines` over `read_metrics`, as `/metrics` prints it."""
    reading = metrics.read_metrics(conn, period)
    return metrics.report_lines(reading.rows, reading.companions, (),
                                in_period=reading.in_period,
                                page_companions=reading.page_companions, period=period)


class TestCpvAndSmeBlocks:
    """The CPV and SME blocks over the seed of `tests/db/test_sme_cpv_pages.py`, each with its warning,
    its pairs and its own companion figure after those of `v_coverage`."""

    def test_both_views_come_after_the_procedure(self, seeded_cpv):
        headers = [l for l in _cpv_report(seeded_cpv) if l.startswith("## v_metric_")]
        i = next(n for n, l in enumerate(headers)
                 if l.startswith("## v_metric_procedure "))
        assert headers[i + 1:i + 3] == [
            "## v_metric_cpv [contracts] (4 rows)",
            "## v_metric_sme [contracts] (2 rows)",
        ]
        assert headers[i + 3].startswith("## v_metric_route ")

    def test_the_cpv_block(self, seeded_cpv):
        block = _block(_cpv_report(seeded_cpv), "v_metric_cpv")
        end_at = block.index("companion figures [contracts]:")
        # 71: 1200 (9302 and 9304, with their two labels); 45: 933; 50700000: two lots of one notice;
        # the row without a code is 9306.
        assert block[:end_at] == [
            "## v_metric_cpv [contracts] (4 rows)",
            metrics.CPV_WARNING,
            "   cpv_code · cpv_labels · notices · lots · euros",
            "   71000000 · Servicios de arquitectura, construcción, ingeniería e inspección"
            " | Servicios de ingeniería · 2 · 2 · 1200.00",
            "   45000000 · Trabajos de construcción · 4 · 4 · 933.00",
            "   50700000 · Servicios de reparación y mantenimiento de equipos de edificios"
            " · 1 · 2 · 700.00",
            "   - · - · 1 · 1 · 50.00",
        ]
        assert block[-1] == "   lot without a readable CPV: 1/8 = 12.500%  [current lots]"

    def test_the_sme_block(self, seeded_cpv):
        block = _block(_cpv_report(seeded_cpv), "v_metric_sme")
        end_at = block.index("companion figures [contracts]:")
        assert block[:end_at] == [
            "## v_metric_sme [contracts] (2 rows)",
            metrics.SME_WARNING,
            "   buyer_nif · contracts · sme = sme_contracts/contracts · lots"
            " · sme_lots = sme_lots/lots · euros · sme_euros = sme_lots_euros/euros"
            " · mixed = mixed_lots_euros/euros",
            "   Q2826000H · 6 · sme = 3/6 = 50.000% · 5 · sme_lots = 2/5 = 40.000%"
            " · 2000.00 · sme_euros = 400.00/2000.00 = 20.000%"
            " · mixed = 1000.00/2000.00 = 50.000%",
            # 9306, of 50, is mixed (G marked, H not): 50/650 = 7.692 %.
            "   S2801213F · 4 · sme = 3/4 = 75.000% · 2 · sme_lots = 1/2 = 50.000%"
            " · 650.00 · sme_euros = 600.00/650.00 = 92.308% · mixed = 50.00/650.00 = 7.692%",
        ]
        assert block[-1] == "   awardee without an SME mark: 4/11 = 36.364%  [current contracts]"

    def test_both_warnings_say_what_is_not_read(self):
        # CPV rows do not add up, and a missing mark is not read as "not an SME".
        assert metrics.CPV_WARNING == (
            "WARNING: a notice with several CPV codes counts in each of them, so notices,\n"
            "lots and euros do not add up across rows. Within a row each lot counts once; the\n"
            "totals, once per lot, are in v_metric_procedure."
        )
        assert metrics.SME_WARNING == (
            # The mark belongs to each awardee, so one notice can mix marked and unmarked ones.
            "WARNING: sme counts the awards whose awardee carries the sentence «El adjudicatario es\n"
            "una PYME.» in the notice. BOE publishes no \"no\": without the mark the notice does not say it\n"
            "about that awardee, which does not mean it is not an SME. sme_lots and sme_euros are the\n"
            "lots with every awardee marked, and mixed those with some marked and others not."
        )


    def test_each_own_companion_appears_once_and_in_its_block(self, seeded_cpv):
        lines = _cpv_report(seeded_cpv)
        for figure, view_name in (("lot without a readable CPV", "v_metric_cpv"),
                                  ("awardee without an SME mark", "v_metric_sme")):
            with_it = [l for l in lines if l.startswith(f"   {figure}: ")]
            assert len(with_it) == 1, figure
            assert with_it[0] in _block(lines, view_name), figure

    def test_with_period_own_companions_go_with_the_period_ones(self, seeded_cpv):
        # January: 9301, 9302, 9303/1, 9303/2 and 9307, all with a readable CPV.
        block = _block(_cpv_report(seeded_cpv, metrics.read_period(["2025-01"])),
                       "v_metric_cpv")
        start = block.index(f"companion figures [contracts] {PERIOD_NOTE}:")
        in_period = list(takewhile(lambda l: not l.startswith("companion figures"),
                                   block[start + 1:]))
        assert ("   lot without a readable CPV: 0/5 = 0.000%  [current lots, in the period]"
                in in_period)

    def test_own_companions_are_the_views_ones(self, conn):
        # A new figure of `v_coverage_pages` cannot go unprinted.
        try:
            figures = {f for (f,) in conn.execute(
                "SELECT DISTINCT figure FROM v_coverage_pages").fetchall()}
        finally:
            conn.rollback()
        assert figures == {f for fs in metrics.OWN_COMPANIONS.values() for f in fs}
