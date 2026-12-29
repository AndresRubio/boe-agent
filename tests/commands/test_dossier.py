"""`python -m boe_agent.commands.dossier`: what it prints and when it connects.

The population is that of `tests/db/test_dossier.py`, seeded with its fixture.
"""

from dataclasses import replace
from decimal import Decimal

import pytest

from boe_agent.commands import dossier as command
from boe_agent.db import entities
from boe_agent.db import dossier as db_dossier
from boe_agent.domain.share import Share
from boe_agent.domain.commitments import COMMITMENTS_LABEL
# `conn` and `seeded` are fixtures: importing them registers them here.
from tests.db.test_dossier import (  # noqa: F401 -- `conn` and `seeded` are fixtures
    NIF_BOTH,
    NIF_BOE_ONLY,
    _grant,
    _contract,
    conn,
    seeded,
)
# The CPV and SME seed under another name, over this module's `conn`.
from tests.db.test_sme_cpv_pages import A as ALPHA
from tests.db.test_sme_cpv_pages import B as BETA
from tests.db.test_sme_cpv_pages import C as GAMMA
from tests.db.test_sme_cpv_pages import seeded as seeded_cpv  # noqa: F401 -- a fixture, registered by import
from tests.db.test_views import (
    _seed_grants,
    _seed_contracts,
    _seed_boe_observation,
    _seed_swept_window,
)
from tests.support.connections import UnclosableConnection

pytestmark = pytest.mark.db


def _execute(monkeypatch, capsys, conn, *arguments) -> tuple[int | str | None, list[str], str]:
    monkeypatch.setattr("sys.argv", ["dossier", *arguments])
    if conn is not None:
        monkeypatch.setattr(command, "connect_db", lambda: UnclosableConnection(conn))
    code: int | str | None = 0
    try:
        command._main()
    except SystemExit as stop:
        code = stop.code
    captured = capsys.readouterr()
    return code, captured.out.splitlines(), captured.err


def _do_not_connect():
    raise AssertionError("this path must not connect")


class TestWithoutConnecting:
    def test_without_an_argument_it_exits_2(self, monkeypatch, capsys):
        monkeypatch.setattr(command, "connect_db", _do_not_connect)
        code, output, error = _execute(monkeypatch, capsys, None)
        assert code == 2 and "usage:" in error and output == []

    @pytest.mark.parametrize("entry", ["****0891*", "fundaci*"])
    def test_a_masked_value_exits_2(self, monkeypatch, capsys, entry):
        monkeypatch.setattr(command, "connect_db", _do_not_connect)
        code, output, error = _execute(monkeypatch, capsys, None, entry)
        assert code == 2 and error.strip() == command.MASKED_MESSAGE and output == []


class TestIncompleteSchema:
    @pytest.mark.usefixtures("migrated_connection")
    def test_without_masking_function_a_text_exits_2_naming_it(
        self, db_connection, monkeypatch, capsys
    ):
        # The base without the function is the full one with it dropped: an older one already lacks
        # relations the dossier names first.
        db_connection.execute("DROP FUNCTION search_entities(text)")
        db_connection.commit()
        code, output, error = _execute(monkeypatch, capsys, db_connection, "cruz roja")
        assert code == 2 and output == []
        assert "search_entities(text)" in error

    @pytest.mark.usefixtures("migrated_connection")
    def test_without_name_search_a_text_exits_2_and_a_nif_exits_0(
        self, db_connection, monkeypatch, capsys
    ):
        # A lookup by NIF does not search by name, so it still works without the function.
        db_connection.execute("DROP FUNCTION search_awardees(text)")
        _seed_contracts(db_connection, [_contract(40, awardee_nif=NIF_BOE_ONLY)])
        db_connection.commit()

        code, _, error = _execute(monkeypatch, capsys, db_connection, "suministros")
        assert code == 2
        assert "search_awardees(text)" in error

        code, output, _ = _execute(monkeypatch, capsys, db_connection, NIF_BOE_ONLY)
        assert code == 0 and output[0] == f"# nif:{NIF_BOE_ONLY}  (no row in entities)"


class TestTheDossier:
    def test_two_totals_and_no_sum_printed(self, seeded, monkeypatch, capsys):
        code, output, _ = _execute(monkeypatch, capsys, seeded, NIF_BOTH)
        text = "\n".join(output)
        assert code == 0
        assert "1234.56 aid_equivalent" in text
        assert "7000.00 own_amount" in text
        assert "8234.56" not in text

    def test_a_shared_lot_shows_in_its_own_block_not_in_own_money(
        self, conn, monkeypatch, capsys
    ):
        # 500.00 of its own and a 9000.00 lot with two awardees: 9500.00 appears nowhere in the block.
        _seed_contracts(conn, [
            _contract(50, awardee_nif=NIF_BOTH, award_amount=Decimal("500.00"),
                      lot="1"),
            _contract(51, awardee_nif=NIF_BOTH, award_amount=Decimal("9000.00"),
                      lot="1", awardee_raw="EMPRESA DE PRUEBA, S.A."),
            _contract(51, awardee_nif="B12345674", award_amount=Decimal("9000.00"),
                      lot="1", awardee_raw="SOCIO, S.L.", row_hash=f"{91_199:064x}"),
        ])
        conn.commit()

        code, output, _ = _execute(monkeypatch, capsys, conn, NIF_BOTH)

        text = "\n".join(output)
        assert code == 0
        assert f"## contracts: awardee_nif = {NIF_BOTH} · 2 current" \
               " · 500.00 own_amount · 2 notices" in text
        assert "award_amount" not in text
        start = output.index("   shared (1 rows)")
        assert output[start + 1] == "   document_id · lot · awardees · lot_amount"
        assert output[start + 2] == "   BOE-B-2025-91051 · 1 · 2 · 9000.00"
        # (`v_coverage` does carry 9500.00, the total of the database, after the contracts block.)
        assert "9500.00" not in "\n".join(output[:output.index("## coverage")])
        # The shared block sits inside the contracts one, before the coverage.
        assert output.index("## contracts: awardee_nif = " + NIF_BOTH
                            + " · 2 current · 500.00 own_amount · 2 notices") < start \
            < output.index("## coverage")

    def test_the_last_line_is_the_commitments_label(
        self, seeded, monkeypatch, capsys
    ):
        # Once, after the warning. `output_lines` leaves it out: the web page carries it.
        code, output, _ = _execute(monkeypatch, capsys, seeded, NIF_BOTH)
        assert code == 0
        assert output[-1] == COMMITMENTS_LABEL
        assert output.count(COMMITMENTS_LABEL) == 1



    def test_without_a_shared_lot_there_is_no_block(self, seeded, monkeypatch, capsys):
        _, output, _ = _execute(monkeypatch, capsys, seeded, NIF_BOTH)
        assert not any(l.startswith("   shared (") for l in output)

    def test_the_order_of_the_sections(self, seeded, monkeypatch, capsys):
        _, output, _ = _execute(monkeypatch, capsys, seeded, NIF_BOTH)
        index = {
            key: next(i for i, l in enumerate(output) if l.startswith(key))
            for key in ("# nif:", "## grants", "## contracts", "## coverage", "WARNING: ")
        }
        assert list(index.values()) == sorted(index.values())

    def test_every_companion_without_a_window_is_printed(self, seeded, monkeypatch, capsys):
        # Those of `v_coverage` and those of `v_coverage_pages`.
        expected = seeded.execute(
            "SELECT (SELECT count(*) FROM v_coverage WHERE day_window IS NULL)"
            " + (SELECT count(*) FROM v_coverage_pages WHERE day_window IS NULL)"
        ).fetchone()[0]
        seeded.rollback()
        _, output, _ = _execute(monkeypatch, capsys, seeded, NIF_BOTH)
        start = output.index("companion figures:")
        end_at = next(i for i, l in enumerate(output) if l.startswith("WARNING: "))
        assert end_at - start - 1 == expected

    def test_contracts_only_exits_0(self, seeded, monkeypatch, capsys):
        code, output, _ = _execute(monkeypatch, capsys, seeded, NIF_BOE_ONLY)
        assert code == 0
        assert f"# nif:{NIF_BOE_ONLY}  (no row in entities)" in output
        assert "## grants: 0 current" in output

    def test_no_ledger_exits_1_and_says_the_period(self, seeded, monkeypatch, capsys):
        code, output, _ = _execute(monkeypatch, capsys, seeded, "Q2866001G")
        assert code == 1
        assert output[0] == "no ledger has rows for nif:Q2866001G"
        assert "## coverage" in output
        assert output[-1] == COMMITMENTS_LABEL

    def test_an_idp_has_no_contracts(self, seeded, monkeypatch, capsys):
        code, output, _ = _execute(monkeypatch, capsys, seeded, "asociacion sin nif")
        assert code == 0
        assert "   not applicable: no NIF, BOE is only matched by NIF" in output


class TestPeriod:
    def test_both_non_empty_period_lines_are_printed(self, seeded, monkeypatch, capsys):
        # One swept window and one BOE observation in January, so both period figures have a row.
        _seed_swept_window(seeded, "2025-01-15", "2025-02-01T12:00:00Z")
        _seed_boe_observation(
            seeded, "2025-01-15", declared=3, stored=3,
            observed_at="2025-01-15T10:00:00Z",
        )
        seeded.commit()
        swept = seeded.execute(
            "SELECT ledger, figure, day_window, numerator, denominator, population"
            " FROM v_coverage WHERE ledger = 'grants'"
            "   AND figure = 'windows of the month swept' AND day_window = '2025-01'"
        ).fetchone()
        seeded.rollback()
        assert swept is not None
        ledger, figure, day_window, numerator, denominator, population = swept
        share = Share(numerator, denominator, population)
        percentage = "no denominator" if share.percentage is None else f"{share.percentage:.3f}%"
        swept_line = (
            f"{ledger}/{figure}/{day_window}: {share.numerator}/{share.denominator} = "
            f"{percentage}  [{share.population}]"
        )

        _, output, _ = _execute(monkeypatch, capsys, seeded, NIF_BOTH)
        assert swept_line in output
        assert (
            "period observed [contracts]: 1 windows with a summary,"
            " 2025-01-15..2025-01-15" in output
        )


class TestCandidates:
    def test_none_exits_1_and_says_why(self, seeded, monkeypatch, capsys):
        code, output, _ = _execute(monkeypatch, capsys, seeded, "zorzalera")
        assert code == 1
        assert output == ['"zorzalera": no entity or awardee matches']

    def test_several_exit_1_with_twenty_and_the_count(self, conn, monkeypatch, capsys):
        nifs = [f"B{n:07d}{'ABCDEFGHIJ'[n % 10]}" for n in range(1_000_000, 1_000_025)]
        _seed_grants(
            conn,
            [
                _grant(i, beneficiary_nif=nif, person_id=3000 + i,
                       beneficiary_raw=f"{nif} COOPERATIVA ZORZALERA")
                for i, nif in enumerate(nifs)
            ],
        )
        entities.project_entities(conn)
        conn.commit()
        code, output, _ = _execute(monkeypatch, capsys, conn, "zorzalera")
        assert code == 1
        assert output[0] == '"zorzalera": 25 keys match; a dossier needs exactly one.'
        assert len([l for l in output if l.startswith("   nif:")]) == 20
        assert "   … and 5 more" in output


class TestTheCap:
    def test_twenty_five_calls_print_twenty(self, conn, monkeypatch, capsys):
        _seed_grants(
            conn,
            [
                _grant(i, beneficiary_nif=NIF_BOTH, person_id=5001,
                       call_id=100 + i, call_title=f"CONVOCATORIA {i}")
                for i in range(25)
            ],
        )
        entities.project_entities(conn)
        conn.commit()
        _, output, _ = _execute(monkeypatch, capsys, conn, NIF_BOTH)
        assert "   by call (25 rows)" in output
        assert "   … and 5 more rows" in output
        # The printed rows and not only the footer: between the grouping header and the footer come the
        # column line and the rows.
        start = output.index("   by call (25 rows)")
        end_at = output.index("   … and 5 more rows")
        assert end_at - start - 2 == command.MAX_ROWS == 20


class TestByName:
    def test_contracts_only_by_name_prints_its_dossier(self, seeded, monkeypatch, capsys):
        code, output, _ = _execute(monkeypatch, capsys, seeded, "solo boe")
        assert code == 0
        assert output[0] == f"# nif:{NIF_BOE_ONLY}  (no row in entities)"
        assert "## contracts: awardee_nif = " + NIF_BOE_ONLY in "\n".join(output)

    def test_the_candidates_state_each_ledger_separately(self, conn, monkeypatch, capsys):
        # Sorted by the sum, the contract would come first, and "4" (1 + 3) would be the sum.
        _seed_grants(conn, [
            _grant(0, beneficiary_nif="B12345674", person_id=4201,
                   beneficiary_raw="B12345674 FUNDACION ALCORNOQUE"),
        ])
        _seed_contracts(conn, [
            _contract(50 + i, awardee_nif=NIF_BOE_ONLY,
                      awardee_raw="ALCORNOQUE OBRAS, S.A.")
            for i in range(3)
        ])
        entities.project_entities(conn)
        conn.commit()
        code, output, _ = _execute(monkeypatch, capsys, conn, "alcornoque")
        assert code == 1
        assert output == [
            '"alcornoque": 2 keys match; a dossier needs exactly one.',
            "   nif:B12345674 · B12345674 FUNDACION ALCORNOQUE"
            " · grants 1 spellings, 1 times",
            f"   nif:{NIF_BOE_ONLY} · ALCORNOQUE OBRAS, S.A. · contracts 1 spellings, 3 awards",
            "ask again with the NIF: python -m boe_agent.commands.dossier <NIF>",
        ]

    def test_masked_only_exits_1_and_says_so(self, conn, monkeypatch, capsys):
        _seed_contracts(conn, [
            _contract(60, awardee_nif="****0891*", awardee_raw="Alcornoque Garcia"),
        ])
        conn.commit()
        code, output, _ = _execute(monkeypatch, capsys, conn, "alcornoque")
        assert code == 1
        assert output == [
            '"alcornoque": no entity or awardee matches',
            command.no_dossier_line("alcornoque", 1),
        ]
        assert output[1] == (
            "1 BOE awards with a masked or missing NIF also match;"
            ' no dossier (python -m boe_agent.commands.search "alcornoque")'
        )

    def test_a_dossier_with_an_extra_masked_one_says_so_after_the_header(
        self, seeded, monkeypatch, capsys
    ):
        # The line is the second one, right after the header.
        _seed_contracts(seeded, [
            _contract(61, awardee_nif="****0891*", awardee_raw="Solo Boe Garcia"),
        ])
        seeded.commit()
        code, output, _ = _execute(monkeypatch, capsys, seeded, "solo boe")
        assert code == 0
        assert output[0] == f"# nif:{NIF_BOE_ONLY}  (no row in entities)"
        assert output[1] == command.no_dossier_line("solo boe", 1)
        assert output.count(command.no_dossier_line("solo boe", 1)) == 1

    def test_a_key_in_both_ledgers_is_not_summed_in_candidates(
        self, conn, monkeypatch, capsys
    ):
        # A merged key prints each count in its ledger's column, never their sum ("3").
        merged_nif, second_nif = "A00000001", "B00000002"
        _seed_grants(conn, [
            _grant(70, beneficiary_nif=merged_nif, person_id=4701,
                   beneficiary_raw=f"{merged_nif} ALCORNOQUE SA"),
            _grant(71, beneficiary_nif=second_nif, person_id=4702,
                   beneficiary_raw=f"{second_nif} ALCORNOQUE DOS"),
        ])
        _seed_contracts(conn, [
            _contract(70 + i, awardee_nif=merged_nif, awardee_raw="ALCORNOQUE, S.A.")
            for i in range(2)
        ])
        entities.project_entities(conn)
        conn.commit()
        code, output, _ = _execute(monkeypatch, capsys, conn, "alcornoque")
        assert code == 1
        merged_line = (
            f"   nif:{merged_nif} · {merged_nif} ALCORNOQUE SA"
            " · grants 1 spellings, 1 times · contracts 1 spellings, 2 awards"
        )
        assert merged_line in output
        assert not any("3 times" in l or "3 awards" in l for l in output)

    def test_the_candidates_also_say_the_no_dossier_ones(self, conn, monkeypatch, capsys):
        # The line about awards without a dossier comes with candidates too, not only with a dossier.
        _seed_grants(conn, [
            _grant(80, beneficiary_nif="A00000003", person_id=4801,
                   beneficiary_raw="A00000003 ALCORNOQUE UNO"),
            _grant(81, beneficiary_nif="B00000004", person_id=4802,
                   beneficiary_raw="B00000004 ALCORNOQUE DOS"),
        ])
        _seed_contracts(conn, [
            _contract(80, awardee_nif="****0891*", awardee_raw="Alcornoque Enmascarado"),
        ])
        entities.project_entities(conn)
        conn.commit()
        code, output, _ = _execute(monkeypatch, capsys, conn, "alcornoque")
        assert code == 1
        assert output[0] == '"alcornoque": 2 keys match; a dossier needs exactly one.'
        assert output[-2] == "ask again with the NIF: python -m boe_agent.commands.dossier <NIF>"
        assert output[-1] == command.no_dossier_line("alcornoque", 1)

    def test_the_empty_by_name_path_also_says_the_no_dossier_ones(
        self, seeded, monkeypatch, capsys
    ):
        # An empty dossier is reachable by name: the spelling outlives its grants. `seeded` and the ballast
        # row give 6 current counts before one is withdrawn, so the drop stays above the 80 % threshold.
        nif = "A00000009"
        _seed_grants(seeded, [
            _grant(50, beneficiary_nif=nif, person_id=1099,
                   beneficiary_raw="ZARAGATONA SA"),
            _grant(51, beneficiary_nif="B00000008", person_id=1098,
                   beneficiary_raw="BALLAST FOR THE THRESHOLD"),
        ])
        entities.project_entities(seeded)
        seeded.commit()
        seeded.execute(
            "UPDATE grants SET valid_to = now() WHERE beneficiary_nif = %s", (nif,)
        )
        seeded.commit()
        with pytest.warns(entities.SlumpedEntity):
            entities.project_entities(seeded)
        seeded.commit()
        _seed_contracts(seeded, [
            _contract(70, awardee_nif="****0891*",
                      awardee_raw="Zaragatona Enmascarada"),
        ])
        seeded.commit()

        code, output, _ = _execute(monkeypatch, capsys, seeded, "zaragatona")
        assert code == 1
        assert output[0] == f"no ledger has rows for nif:{nif}"
        assert command.no_dossier_line("zaragatona", 1) in output


#: The lines the CPV and SME data add to the contracts block of `_synthetic_dossier`, and to its coverage.
NEW_CONTRACT_LINES = [
    "   what was bought, by the notice's CPV code (2 rows)",
    "   cpv_code · cpv_labels · notices · lots",
    "   45000000 · Trabajos de construcción · 1 · 1",
    "   - · - · 1 · 1",
    "   a notice with several codes counts under each code; these rows do not add up",
    "   awards with an SME mark: 1/2 = 50.000%  [its current contracts]",
    '   no mark: the notice does not say whether the awardee is an SME; BOE publishes no "no"',
    "   SME mark per award (2 rows)",
    "   document_id · lot · sme_mark",
    "   BOE-B-2025-9301 · - · yes",
    "   BOE-B-2025-9304 · 1 · no mark",
]
NEW_COVERAGE_LINES = [
    "contracts/awardee without an SME mark: 1/2 = 50.000%  [current contracts]",
    "contracts/lot without a readable CPV: 1/2 = 50.000%  [current lots]",
]

#: What `dossier_lines` gives for `_synthetic_dossier()` without any CPV or SME data.
USUAL_LINES = [
    "# nif:A08435356  (no row in entities)",
    "BOE spellings (1): ALFA, S.A. ×2",
    "## grants: 0 current",
    "   (no rows)",
    "## contracts: awardee_nif = A08435356 · 2 current · 100.00 own_amount"
    " · 2 notices",
    "   by buyer (1 rows)",
    "   buyer_nif · buyer · contracts · own_amount",
    "   Q2826000H · BUYER · 2 · 100.00",
    "   by notice (2 rows)",
    "   document_id · lot · own_amount",
    "   BOE-B-2025-9301 · - · 100.00",
    "   BOE-B-2025-9304 · 1 · -",
    "   shared (1 rows)",
    "   document_id · lot · awardees · lot_amount",
    "   BOE-B-2025-9304 · 1 · 2 · 1000.00",
    "   lot_amount is the whole lot's, not this awardee's; it is not added to own_amount",
    "## coverage",
    "period swept [grants]:",
    "   none",
    "period observed [contracts]: no window with a summary",
    "companion figures:",
    "contracts/quarantine: 0/3 = 0.000%  [notices]",
    "WARNING: grants and contracts are two ledgers and are never added here.",
    "The figures cover only the periods above: outside them there is no",
    '"zero", only "not looked at".',
]


def _synthetic_dossier(**new_fields) -> db_dossier.Dossier:
    """A dossier with an own lot and a shared one; `new_fields` are the CPV and SME fields of the contracts
    block, and `page_companions`."""
    pages = new_fields.pop("page_companions", None)
    contracts = db_dossier.ContractBlock(
        nif="A08435356", n=2, own_amount=Decimal("100.00"), notices=2,
        by_buyer=(("Q2826000H", "BUYER", 2, Decimal("100.00")),),
        by_notice=(("BOE-B-2025-9301", None, Decimal("100.00")),
                   ("BOE-B-2025-9304", "1", None)),
        shared=(("BOE-B-2025-9304", "1", 2, Decimal("1000.00")),),
        **new_fields,
    )
    return db_dossier.Dossier(
        header=db_dossier.Header("nif:A08435356", None, None),
        grant_spellings=(), boe_spellings=(("ALFA, S.A.", 2),),
        grants=db_dossier.GrantBlock(0, Decimal(0), None, None, (), ()),
        contracts=contracts,
        companions=(("contracts", "quarantine", None, Decimal(0), Decimal(3), "notices"),),
        period=(),
        **({} if pages is None else {"page_companions": pages}),
    )


def _single_lines(lines: list[str]) -> list[str]:
    return [chunk for line in lines for chunk in line.split("\n")]


def _cpv_and_sme_section(output: list[str]) -> list[str]:
    """The lines from the CPV grouping to the coverage."""
    assert "   what was bought, by the notice's CPV code (" in "\n".join(output)
    start = next(i for i, l in enumerate(output)
                 if l.startswith("   what was bought, by the notice's CPV code ("))
    assert "## coverage" in output
    return output[start:output.index("## coverage")]


class TestCpvAndSmeFlag:
    """The CPV and SME data add lines and change none."""

    def test_the_usual_lines_do_not_change(self):
        before = _single_lines(command.dossier_lines(_synthetic_dossier()))
        assert before == USUAL_LINES

        after = _single_lines(command.dossier_lines(_synthetic_dossier(
            by_cpv=(("45000000", "Trabajos de construcción", 1, 1), (None, None, 1, 1)),
            with_sme_flag=1,
            flag_per_award=(("BOE-B-2025-9301", None, True),
                            ("BOE-B-2025-9304", "1", None)),
            page_companions=(
                ("contracts", "awardee without an SME mark", None, Decimal(1), Decimal(2),
                 "current contracts"),
                ("contracts", "lot without a readable CPV", None, Decimal(1), Decimal(2),
                 "current lots"),
            ),
        )))
        new = NEW_CONTRACT_LINES + NEW_COVERAGE_LINES
        assert [l for l in after if l not in new] == USUAL_LINES
        assert len(after) == len(USUAL_LINES) + len(new)
        lot_amount = USUAL_LINES.index(
            "   lot_amount is the whole lot's, not this awardee's; it is not added to own_amount")
        assert after[lot_amount + 1:lot_amount + 1 + len(NEW_CONTRACT_LINES)] == (
            NEW_CONTRACT_LINES)
        assert after[-3 - len(NEW_COVERAGE_LINES):-3] == NEW_COVERAGE_LINES

    def test_dossier_of_a_with_mixed_flags(self, seeded_cpv, monkeypatch, capsys):
        code, output, _ = _execute(monkeypatch, capsys, seeded_cpv, ALPHA)
        assert code == 0
        assert _cpv_and_sme_section(output) == [
            "   what was bought, by the notice's CPV code (3 rows)",
            "   cpv_code · cpv_labels · notices · lots",
            "   45000000 · Trabajos de construcción · 2 · 2",
            "   50700000 · Servicios de reparación y mantenimiento de equipos de edificios · 1 · 1",
            "   71000000 · Servicios de ingeniería · 1 · 1",
            "   a notice with several codes counts under each code; these rows do not add up",
            "   awards with an SME mark: 3/4 = 75.000%  [its current contracts]",
            '   no mark: the notice does not say whether the awardee is an SME; BOE publishes no "no"',
            "   SME mark per award (4 rows)",
            "   document_id · lot · sme_mark",
            "   BOE-B-2025-9303 · 2 · no mark",
            "   BOE-B-2025-9301 · - · yes",
            "   BOE-B-2025-9307 · - · yes",
            "   BOE-B-2025-9304 · 1 · yes",
        ]
        # A shares 9304/1 with B: the new lines go after the note on shared lots.
        assert output[output.index("   what was bought, by the notice's CPV code (3 rows)")
                      - 1] == (
            "   lot_amount is the whole lot's, not this awardee's; it is not added to own_amount")
        assert "WARNING: grants and contracts are two ledgers and are never added here." in output
        warning = output.index(
            "WARNING: grants and contracts are two ledgers and are never added here.")
        # 4 of the 11 current rows of the seed, 36.364 %.
        assert output[warning - 2:warning] == [
            "contracts/awardee without an SME mark: 4/11 = 36.364%  [current contracts]",
            "contracts/lot without a readable CPV: 1/8 = 12.500%  [current lots]",
        ]

    def test_dossier_of_c_fully_flagged(self, seeded_cpv, monkeypatch, capsys):
        code, output, _ = _execute(monkeypatch, capsys, seeded_cpv, GAMMA)
        assert code == 0
        assert _cpv_and_sme_section(output) == [
            "   what was bought, by the notice's CPV code (2 rows)",
            "   cpv_code · cpv_labels · notices · lots",
            "   45000000 · Trabajos de construcción · 1 · 1",
            "   50700000 · Servicios de reparación y mantenimiento de equipos de edificios · 1 · 1",
            "   a notice with several codes counts under each code; these rows do not add up",
            "   awards with an SME mark: 2/2 = 100.000%  [its current contracts]",
        ]

    def test_dossier_of_b_without_flag(self, seeded_cpv, monkeypatch, capsys):
        code, output, _ = _execute(monkeypatch, capsys, seeded_cpv, BETA)
        assert code == 0
        assert _cpv_and_sme_section(output) == [
            "   what was bought, by the notice's CPV code (2 rows)",
            "   cpv_code · cpv_labels · notices · lots",
            "   71000000 · Servicios de arquitectura, construcción, ingeniería e inspección"
            " | Servicios de ingeniería · 2 · 2",
            "   45000000 · Trabajos de construcción · 1 · 1",
            "   a notice with several codes counts under each code; these rows do not add up",
            "   awards with an SME mark: 0/2 = 0.000%  [its current contracts]",
            '   no mark: the notice does not say whether the awardee is an SME; BOE publishes no "no"',
        ]
        assert not any(l.startswith("   SME mark per award") for l in output)


class TestTheLinesOnTheWeb:
    """The page prints the command's lines, but with `on_web` none gives a terminal command as next step."""

    CANDIDATES = db_dossier.Candidates(
        rows=(("nif:B12345674", "FUNDACION ALCORNOQUE", 1, 1, None, None),),
        total=1)

    def test_the_no_dossier_line_gives_no_terminal_command(self):
        line = command.no_dossier_line("alcornoque", 2, on_web=True)
        assert "python -m" not in line
        assert line == (
            "2 BOE awards with a masked or missing NIF also match;"
            " no dossier (the search on the page lists them with the same text)"
        )

    def test_the_candidates_give_no_terminal_command(self):
        output = command.candidate_lines("alcornoque", self.CANDIDATES, on_web=True)
        assert output[-1] == "ask again with the NIF: each key in the list links to its dossier"
        assert not any("python -m" in line for line in output)

    def test_output_lines_pass_both_through_on_the_web(self):
        lines, code = command.output_lines(
            "alcornoque", db_dossier.NothingFound(without_dossier=1), None, on_web=True)
        assert code == 1
        assert not any("python -m" in line for line in lines)
        lines, code = command.output_lines(
            "alcornoque", self.CANDIDATES, None, on_web=True)
        assert code == 1
        assert not any("python -m" in line for line in lines)

    def test_each_table_masks_its_values_before_cutting_them(self):
        """The same long text in every column of the seven tables, with the value to mask across the cut."""
        long_text = "A" * 91 + " SECRETS123 AND MORE TEXT"
        entity = _synthetic_dossier(by_cpv=((long_text, long_text, 1, 1),), with_sme_flag=1,
                                    flag_per_award=((long_text, long_text, True),))
        assert isinstance(entity.contracts, db_dossier.ContractBlock)
        entity = replace(
            entity,
            grants=replace(entity.grants, n=1,
                           by_grantor=((long_text, long_text, long_text, 1, Decimal(1)),),
                           by_call=((1, long_text, 1, Decimal(1)),)),
            contracts=replace(entity.contracts,
                              by_buyer=((long_text, long_text, 1, Decimal(1)),),
                              by_notice=((long_text, long_text, Decimal(1)),),
                              shared=((long_text, long_text, 2, Decimal(1)),)))
        output = "\n".join(command.dossier_lines(
            entity, redact=lambda text: text.replace("SECRETS123", "**********")))
        assert "SECRE" not in output
        assert output.count("A" * 91 + " *******…") == 14
        assert "\n".join(command.dossier_lines(entity)).count("A" * 91 + " SECRETS…") == 14

    def test_without_the_parameter_the_command_prints_the_usual(self):
        assert 'python -m boe_agent.commands.search "alcornoque"' in command.no_dossier_line(
            "alcornoque", 1)
        assert command.candidate_lines("alcornoque", self.CANDIDATES)[-1] == (
            "ask again with the NIF: python -m boe_agent.commands.dossier <NIF>"
        )
