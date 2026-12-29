"""The line builders of the read-only reports: each gives exactly what its print function writes.

The web paints those lines, so a difference would make a page say something else than its command. No
database: rows are hand written in the shape of each view. The expected lines are literal because the print
functions only print the builder's lines, and comparing them with each other cannot fail.

`metrics._inform` also prints `COMMITMENTS_LABEL`, which the web page already carries.
"""

from datetime import date
from decimal import Decimal

from boe_agent.commands import search, coverage, dossier, metrics, delays
from boe_agent.db import dossier as db_dossier
from boe_agent.domain.commitments import COMMITMENTS_LABEL

COVERAGE_ROWS = [
    ("grants", "windows of the month swept", "2025-01", Decimal(31), Decimal(31),
     "days of the month"),
    ("contracts", "quarantine", None, Decimal(0), Decimal(0), "notices"),
]

DELAY_ROWS = delays.Reading(
    [
        ("2025-01", 10, 1, 3, 9, 12, 31, 31, 40, False),
        ("2025-02", 5, 0, 2, 7, 7, 28, 28, 7, True),
    ],
    # One grantor in January, none in February.
    [("2025-01", 7, "ESTADO", "ministerio uno", None, 10, 1, 3, 9, 12, 40, False)],
    [("grants", "negative delay", 0, 15, "current grants")],
)

SEARCH_RESULTS = {
    "entities": [("nif:Q2866001G", "Q2866001G", "CRUZ ROJA", 2, 9)],
    "grantors": [],
    "buyers": [("Q2826000H", 1)],
    "calls": [(7, "AYUDAS", 3)],
    "awardees": [
        ("nif:A08435356", "A08435356", "SUMINISTROS", 1, 2, True, None, None),
        (None, "****1234*", "PERSON", None, None, False, "BOE-B-2025-1", "2"),
    ],
}


EXPECTED_COVERAGE = [
    "grants/windows of the month swept/2025-01: 31/31 = 100.000%  [days of the month]",
    "contracts/quarantine: 0/0 = no denominator  [notices]",
]

EXPECTED_DELAYS = [
    (
        "2025-01: 10 grants, delay min 1 · p50 3 · p90 9 · max 12 days; horizon 40 days "
        "[31/31 swept windows]"
    ),
    (
        "2025-02: 5 grants, delay min 0 · p50 2 · p90 7 · max 7 days; horizon 7 days "
        "[28/28 swept windows] · p90 CENSORED"
    ),
    (
        "## delay per grantor, 2025-01: 1 grantor with 10/10 of the month's grants;"
        " horizon 40 days [31/31 swept windows]"
    ),
    (
        "   grantor_id · grantor · grants · min_delay · delay_p50 · delay_p90"
        " · max_delay · p90_censored"
    ),
    "   7 · ESTADO › ministerio uno · 10 · 1 · 3 · 9 · 12 · no",
    (
        "## delay per grantor, 2025-02: 0 grantors with 0/5 of the month's grants;"
        " horizon 7 days [28/28 swept windows]"
    ),
    "   (no rows)",
    "companion figures [grants]:",
    "   negative delay: 0/15 = 0.000%  [current grants]",
]

EXPECTED_SEARCH = [
    '"cruz roja": 1 entities · 0 grantors · 1 buyers · 1 calls · 2 awardees',
    "entities:",
    "  nif:Q2866001G  CRUZ ROJA  (2/9)",
    "grantors: (none)",
    "buyers:",
    "  Q2826000H  (1)",
    "calls:",
    "  7  AYUDAS  (3)",
    "awardees:",
    "  nif:A08435356  SUMINISTROS  (1/2)",
    "  —  PERSON  ****1234*  BOE-B-2025-1 lot 2  no dossier: masked NIF",
]

EXPECTED_DOSSIER = [
    "# nif:Q2866001G  CRUZ ROJA  · kind nonprofit",
    "also…",
    "grant spellings (1): CRUZ ROJA ×3",
    "## grants: 2 current · 150.00 aid_equivalent · 2025-01-02..2025-01-30",
    "   by grantor (1 rows)",
    "   level1 · level2 · level3 · grants · aid_equivalent",
    "   ESTADO · MIN · DG · 2 · 150.00",
    "   by call (1 rows)",
    "   call_id · call_title · grants · aid_equivalent",
    "   7 · AYUDAS · 2 · 150.00",
    "## contracts: awardee_nif = Q2866001G · 1 current · 10.00 own_amount · 1 notices",
    "   by buyer (1 rows)",
    "   buyer_nif · buyer · contracts · own_amount",
    "   Q2826000H · BUYER · 1 · 10.00",
    "   by notice (1 rows)",
    "   document_id · lot · own_amount",
    "   BOE-B-2025-9 · - · 10.00",
    "   shared (1 rows)",
    "   document_id · lot · awardees · lot_amount",
    "   BOE-B-2025-8 · 1 · 2 · 99.00",
    "   lot_amount is the whole lot's, not this awardee's; it is not added to own_amount",
    "## coverage",
    "period swept [grants]:",
    "grants/windows of the month swept/2025-01: 31/31 = 100.000%  [days of the month]",
    "period observed [contracts]: no window with a summary",
    "companion figures:",
    "contracts/quarantine: 0/0 = no denominator  [notices]",
    "WARNING: grants and contracts are two ledgers and are never added here.",
    "The figures cover only the periods above: outside them there is no",
    "\"zero\", only \"not looked at\".",
]

EXPECTED_CANDIDATES = [
    "\"cruz\": 3 keys match; a dossier needs exactly one.",
    "   nif:Q2866001G · CRUZ ROJA · grants 1 spellings, 2 times",
    "   … and 2 more",
    "ask again with the NIF: python -m boe_agent.commands.dossier <NIF>",
]

EXPECTED_METRICS_WITHOUT_ROWS = [
    # The period block of everything loaded, with no period rows.
    "## period: everything loaded, no month filter",
    (
        "dates: a grant counts in the month of its award day, and a contract in the month"
        " of the day the BOE published its notice (two different events)"
    ),
    "period swept [grants]:",
    "   none",
    "period observed [contracts]: no window with a summary",
    "## v_metric_grantor_concentration [grants] (0 rows)",
    "(no rows)",
    "companion figures [grants]:",
    "   x: 1/2 = 50.000%  [p]",
    "## v_metric_beneficiary_dependency [grants] (0 rows)",
    "(no rows)",
    "companion figures [grants]:",
    "   x: 1/2 = 50.000%  [p]",
    "## v_metric_repeated_pairs [grants] (0 rows)",
    "(no rows)",
    "companion figures [grants]:",
    "   x: 1/2 = 50.000%  [p]",
    "## v_metric_composition [grants, contracts] (0 rows)",
    "WARNING: counting records is not counting euros, and a grant is not spending.",
    "Health and defence are funded through the budget and contracts, not through",
    "grants: a chart of priorities made from grants alone is wrong in a known",
    "direction, and has to say so wherever it is shown.",
    "(no rows)",
    "companion figures [grants]:",
    "   x: 1/2 = 50.000%  [p]",
    "companion figures [contracts]:",
    "   y: 0/0 = no denominator  [q]",
    "## v_metric_month_end [grants] (0 rows)",
    "(no rows)",
    "companion figures [grants]:",
    "   x: 1/2 = 50.000%  [p]",
    "## v_metric_buyer_concentration [contracts] (0 rows)",
    "(no rows)",
    "companion figures [contracts]:",
    "   y: 0/0 = no denominator  [q]",
    "## v_metric_buyer_concentration_top3 [contracts] (0 rows)",
    "(no rows)",
    "companion figures [contracts]:",
    "   y: 0/0 = no denominator  [q]",
    "## v_metric_awardee_dependency [contracts] (0 rows)",
    "(no rows)",
    "companion figures [contracts]:",
    "   y: 0/0 = no denominator  [q]",
    "## v_metric_buyer_awardee_pairs [contracts] (0 rows)",
    "(no rows)",
    "companion figures [contracts]:",
    "   y: 0/0 = no denominator  [q]",
    "## v_metric_overlap [contracts] (0 rows)",
    "(no rows)",
    "companion figures [contracts]:",
    "   y: 0/0 = no denominator  [q]",
    "## v_metric_procedure [contracts] (0 rows)",
    "(no rows)",
    "companion figures [contracts]:",
    "   y: 0/0 = no denominator  [q]",
    # Each with its warning and, after those of `v_coverage`, its own companion of `v_coverage_pages`.
    "## v_metric_cpv [contracts] (0 rows)",
    "WARNING: a notice with several CPV codes counts in each of them, so notices,",
    "lots and euros do not add up across rows. Within a row each lot counts once; the",
    "totals, once per lot, are in v_metric_procedure.",
    "(no rows)",
    "companion figures [contracts]:",
    "   y: 0/0 = no denominator  [q]",
    "   lot without a readable CPV: 0/3 = 0.000%  [current lots]",
    "## v_metric_sme [contracts] (0 rows)",
    "WARNING: sme counts the awards whose awardee carries the sentence «El adjudicatario es",
    "una PYME.» in the notice. BOE publishes no \"no\": without the mark the notice does not say it",
    "about that awardee, which does not mean it is not an SME. sme_lots and sme_euros are the",
    "lots with every awardee marked, and mixed those with some marked and others not.",
    "(no rows)",
    "companion figures [contracts]:",
    "   y: 0/0 = no denominator  [q]",
    "   awardee without an SME mark: 1/4 = 25.000%  [current contracts]",
    "## v_metric_route [grants] (0 rows)",
    "(no rows)",
    "companion figures [grants]:",
    "   x: 1/2 = 50.000%  [p]",
    (
        "not computable: purpose — the grants table has no such column; it will come when calls are "
        "ingested"
    ),
    (
        "not computable: lots nobody won — the contracts table only keeps awarded lots; lots without an "
        "award and withdrawals are not stored"
    ),
]


def _dossier() -> db_dossier.Dossier:
    return db_dossier.Dossier(
        header=db_dossier.Header("nif:Q2866001G", "CRUZ ROJA", "nonprofit"),
        grant_spellings=(("CRUZ ROJA", 3),),
        boe_spellings=(),
        grants=db_dossier.GrantBlock(
            n=2, aid_equivalent=Decimal("150.00"),
            since=date(2025, 1, 2), until=date(2025, 1, 30),
            by_grantor=(("ESTADO", "MIN", "DG", 2, Decimal("150.00")),),
            by_call=((7, "AYUDAS", 2, Decimal("150.00")),),
        ),
        contracts=db_dossier.ContractBlock(
            nif="Q2866001G", n=1, own_amount=Decimal("10.00"), notices=1,
            by_buyer=(("Q2826000H", "BUYER", 1, Decimal("10.00")),),
            by_notice=(("BOE-B-2025-9", None, Decimal("10.00")),),
            shared=(("BOE-B-2025-8", "1", 2, Decimal("99.00")),),
        ),
        companions=(COVERAGE_ROWS[1],),
        period=(COVERAGE_ROWS[0],),
    )


def _printed(capsys, function, *args, **kwargs) -> list[str]:
    function(*args, **kwargs)
    return capsys.readouterr().out.splitlines()


def _single_lines(lines: list[str]) -> list[str]:
    """A multi-line warning comes out as several lines."""
    return [chunk for line in lines for chunk in line.split("\n")]


def test_coverage(capsys):
    assert _single_lines(coverage.lines(COVERAGE_ROWS)) == EXPECTED_COVERAGE
    assert _printed(capsys, coverage.inform, COVERAGE_ROWS) == EXPECTED_COVERAGE


def test_delays(capsys):
    assert _single_lines(delays.delay_lines(DELAY_ROWS)) == EXPECTED_DELAYS
    assert _printed(capsys, delays._inform, DELAY_ROWS) == EXPECTED_DELAYS


def test_search(capsys):
    lines = search.search_lines("cruz roja", SEARCH_RESULTS)
    assert _single_lines(lines) == EXPECTED_SEARCH
    assert _printed(capsys, search._inform, "cruz roja", SEARCH_RESULTS) == EXPECTED_SEARCH


def test_dossier(capsys):
    entity = _dossier()
    assert _single_lines(dossier.dossier_lines(entity, no_dossier_warning="also…")) == EXPECTED_DOSSIER
    assert _printed(capsys, dossier.inform, entity, no_dossier_warning="also…") == EXPECTED_DOSSIER


def test_dossier_candidates(capsys):
    candidates = db_dossier.Candidates(
        rows=(("nif:Q2866001G", "CRUZ ROJA", 1, 2, None, None),), total=3, without_dossier=0
    )
    assert _single_lines(dossier.candidate_lines("cruz", candidates)) == EXPECTED_CANDIDATES
    assert _printed(capsys, dossier._candidates, "cruz", candidates) == EXPECTED_CANDIDATES


def test_output_of_a_single_dossier_exits_zero():
    entity = _dossier()
    lines, code = dossier.output_lines("Q2866001G", db_dossier.UniqueKey("nif:Q2866001G"), entity)
    assert code == 0
    assert lines == dossier.dossier_lines(entity)


def test_output_of_no_match_exits_one_and_counts_those_without_a_dossier():
    lines, code = dossier.output_lines("zz", db_dossier.NothingFound(without_dossier=2), None)
    assert code == 1
    assert lines == [
        '"zz": no entity or awardee matches',
        dossier.no_dossier_line("zz", 2),
    ]


def test_metrics_without_rows(capsys):
    """With every view empty the report still has headers, warnings, companion figures and absences."""
    rows = {view_name: [] for view_name in metrics.VIEWS}
    companions = [("grants", "x", Decimal(1), Decimal(2), "p"),
                  ("contracts", "y", Decimal(0), Decimal(0), "q")]
    pages = [("contracts", "awardee without an SME mark", Decimal(1), Decimal(4),
              "current contracts"),
             ("contracts", "lot without a readable CPV", Decimal(0), Decimal(3), "current lots")]
    lines = metrics.report_lines(rows, companions, (), in_period=[],
                                 page_companions=pages)
    assert _single_lines(lines) == EXPECTED_METRICS_WITHOUT_ROWS
    assert _printed(capsys, metrics._inform, rows, companions, (), in_period=[],
                    page_companions=pages) == (
        [*EXPECTED_METRICS_WITHOUT_ROWS, COMMITMENTS_LABEL]
    )


def test_an_impossible_measure_names_the_file():
    def failing():
        raise FileNotFoundError("not there")

    try:
        metrics.measure_it("January 2025", "x.csv", failing)
    except metrics.ImpossibleMeasure as exc:
        assert str(exc) == f"cannot measure the error of {metrics.VERSION} in x.csv: not there"
    else:
        raise AssertionError("measuring did not raise")
