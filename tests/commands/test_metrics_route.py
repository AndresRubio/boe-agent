"""The award route block of `commands/metrics.py`, without a database.

The measured errors are computed from the packaged test files on each run, January first and February
second, and are never added.
"""

from decimal import Decimal

import pytest

from boe_agent.commands import metrics
from boe_agent.domain.route_classifier import VERSION, Classification, evaluate
from boe_agent.domain.award_route import load_test_set, load_february_test_set


def _row(level1: str, version: str = VERSION, **field_values) -> tuple:
    columns, _ = metrics.COLUMNS["v_metric_route"]
    base: dict[str, object] = dict.fromkeys(columns, 0)
    base.update(version=version, level1=level1, **field_values)
    return ("grants", *(base[c] for c in columns))


STATUS = _row(
    "ESTADO",
    calls=3, euros=Decimal("1180.00"),
    direct_award_calls=2, direct_award_euros=Decimal("180.00"),
    r5_calls=1, r5_euros=Decimal("30.00"),
    undetermined_calls=1, undetermined_euros=Decimal("1000.00"),
)


HEADER = (
    f"   award route by title ({VERSION}), per level1, over the calls with a classified"
    " route (the rest are in the companion figures): calls n/N"
    " · euros e/E, side by side; never a single share"
)


@pytest.fixture(scope="module")
def evaluations():
    return evaluate(load_test_set())


@pytest.fixture(scope="module")
def labellers():
    return metrics._labellers(load_test_set())


@pytest.fixture(scope="module")
def january(evaluations, labellers):
    return metrics.Measure("January 2025", evaluations, labellers)


@pytest.fixture(scope="module")
def february():
    test_set = load_february_test_set()
    return metrics.Measure("February 2025", evaluate(test_set), metrics._labellers(test_set))


class TestTheError:
    def test_per_stratum_with_n_and_the_range_name(self, january):
        lines = metrics._error_lines(january)
        state = next(l for l in lines if l.startswith("      ESTADO (54): "))
        assert "direct (title) precision 3/3 · recall 3/9" in state
        everything = next(l for l in lines if l.startswith("      ALL (174): "))
        assert "direct (title) precision 29/29 · recall 29/43" in everything
        assert "      OTROS: 0 calls in the test set, no measured error" in lines
        assert not any("direct_award" in l for l in lines)

    def test_direct_is_a_floor_measured_on_the_test_set_labelled_state(self, january):
        last = metrics._error_lines(january)[-1]
        assert last == (
            "   direct (title) is a floor for ESTADO, AUTONOMICA and LOCAL: precision 29/29"
            " (in the test, everything it marked as direct was direct) and recall 29/43"
            " (in the test it missed the rest); in ESTADO, recall 3/9"
        )

    def test_the_floor_strata_come_from_the_evaluations(self, january):
        without_local = tuple(
            e._replace(rows=0) if e.stratum == "LOCAL" else e for e in january.evaluations
        )
        last = metrics._error_lines(january._replace(evaluations=without_local))[-1]
        assert last.startswith("   direct (title) is a floor for ESTADO and AUTONOMICA: ")
        all_measured = tuple(e for e in january.evaluations if e.stratum != "OTROS")
        last = metrics._error_lines(january._replace(evaluations=all_measured))[-1]
        assert last.startswith("   direct (title) is a floor: precision 29/29")

    def test_it_is_computed_not_copied(self, january):
        never_direct = evaluate(
            load_test_set(), classify=lambda title: Classification("undetermined", "none")
        )
        last = metrics._error_lines(january._replace(evaluations=never_direct))[-1]
        assert last.startswith(
            "   direct (title) is NOT a floor for ESTADO, AUTONOMICA and LOCAL: precision 0/0"
        )
        assert "recall 0/43" in last


class TestWhoLabelled:
    """Who labelled comes from the test rows, and an all `claude-*` set says no person reviewed it.

    `Measure.month` is written by hand next to each file: a test file has no award dates."""

    def test_a_model_labelled_the_packaged_file(self, january):
        assert january.labellers == ("claude-opus-5-5",)
        assert metrics._error_lines(january)[0] == (
            f"   measured error of {VERSION} on the test set (174 calls from January"
            " 2025 labelled by claude-opus-5-5, a model, not reviewed by a person;"
            " not the population above):"
        )

    def test_it_comes_from_the_rows_not_a_constant(self):
        rows = load_test_set()
        others = tuple(
            e._replace(labeller="ana.perez" if i % 2 else "claude-other")
            for i, e in enumerate(rows)
        )
        assert metrics._labellers(others) == ("ana.perez", "claude-other")

    def test_a_person_among_labellers_leaves_partly_a_model(self, january):
        # A mix keeps the warning: part of the labels are still unreviewed.
        mix = january._replace(labellers=("ana.perez", "claude-opus-5-5"))
        header = metrics._error_lines(mix)[0]
        assert (
            "(174 calls from January 2025 labelled by ana.perez, claude-opus-5-5,"
            " partly a model, not reviewed by a person; not the population above):"
        ) in header

    def test_without_claude_only_the_values(self, january):
        header = metrics._error_lines(january._replace(labellers=("ana.perez",)))[0]
        assert header.endswith("labelled by ana.perez; not the population above):")


class TestTheRange:
    def test_four_routes_r5_and_r6_apart_and_no_percentage(self, january, february):
        lines = metrics._route_lines([STATUS], (january, february))
        assert lines[0] == HEADER
        assert all(l.startswith("   ") for l in lines)
        assert not any("%" in l for l in lines)
        i = lines.index("   ESTADO: 3 calls · 1180.00 €")
        assert lines[i + 1:i + 7] == [
            "      direct (title): 2/3 calls · 180.00/1180.00 €",
            "         of which R5, allocations fixed per recipient: 1/3 calls · 30.00/1180.00 €",
            "         of which R6, one named recipient (inferred, not stated): 0/3 calls · 0/1180.00 €",
            "      competitive: 0/3 calls · 0/1180.00 €",
            "      agreement: 0/3 calls · 0/1180.00 €",
            "      undetermined: 1/3 calls · 1000.00/1180.00 €",
        ]
        error = next(j for j, l in enumerate(lines) if l.startswith(f"   measured error of {VERSION}"))
        assert error > i + 6
        assert not any("stated in the title" in l for l in lines)

    def test_another_version_has_neither_range_nor_error(self, january, february):
        rows = [_row("ESTADO", version="regex-v0")]
        assert metrics._route_lines(rows, (january, february)) == [
            f"   the view serves regex-v0 and the classifier in the code is {VERSION}:"
            " its measured error is not the view's, and the range is not printed without it"
        ]

    def test_a_new_version_does_not_inherit_the_regex_v1_error(self, monkeypatch, january, february):
        # The packaged test set measures regex-v1: a newer version does not claim it, even if served.
        monkeypatch.setattr(metrics, "VERSION", "regex-v2")
        rows = [_row("ESTADO", version="regex-v2")]
        assert metrics._route_lines(rows, (january, february)) == [
            "   the classifier in the code is regex-v2 and the packaged test set"
            " measures regex-v1: a new version does not inherit that error (its test"
            " is that of other months), and the range is not printed without it"
        ]


class TestOneBlockPerMonth:
    """Each month's error is its own block with its own floor line, January first."""

    def test_two_blocks_january_first_each_with_its_month_and_labeller(self, january, february):
        lines = metrics._route_lines([STATUS], (january, february))
        headers = [l for l in lines if l.startswith(f"   measured error of {VERSION}")]
        assert headers == [
            f"   measured error of {VERSION} on the test set (174 calls from January"
            " 2025 labelled by claude-opus-5-5, a model, not reviewed by a person;"
            " not the population above):",
            f"   measured error of {VERSION} on the test set (197 calls from February"
            " 2025 labelled by claude-opus-5-5, a model, not reviewed by a person;"
            " not the population above):",
        ]
        assert lines.index(headers[0]) < lines.index(headers[1])
        # Each block is what `_error_lines` gives for its measure, with nothing in between.
        i = lines.index(headers[0])
        assert lines[i:] == metrics._error_lines(january) + metrics._error_lines(february)

    def test_february_figures_come_from_february(self, february):
        lines = metrics._error_lines(february)
        state = next(l for l in lines if l.startswith("      ESTADO (60): "))
        assert "direct (title) precision 10/10 · recall 10/13" in state
        everything = next(l for l in lines if l.startswith("      ALL (197): "))
        assert "direct (title) precision 53/53 · recall 53/76" in everything
        assert next(l for l in lines if l.startswith("      OTROS (17): "))

    def test_no_line_adds_the_two_months(self, january, february):
        lines = metrics._route_lines([STATUS], (january, february))
        everything = [l for l in lines if l.startswith("      ALL (")]
        assert [l.split(":")[0] for l in everything] == ["      ALL (174)", "      ALL (197)"]
        # Neither the joint n (174 + 197) nor the joint pair (29 + 53 = 82, 43 + 76 = 119).
        text = "\n".join(lines)
        assert "371" not in text
        assert "82/82" not in text and "82/119" not in text
        assert sum(l.count("ALL") for l in lines) == 2

    @staticmethod
    def _with_direct_3_of_4(measure):
        everything = measure.evaluations[-1]
        assert everything.stratum == "ALL"
        direct = everything.precision["direct_award"]._replace(numerator=3, denominator=4)
        lowered = everything._replace(precision={**everything.precision, "direct_award": direct})
        return measure._replace(evaluations=(*measure.evaluations[:-1], lowered))

    def test_each_block_decides_its_floor_line(self, january, february):
        # With the real data direct is n/n in both months, so a measure with 3/4 is built here.
        bad = self._with_direct_3_of_4(february)
        floors = [
            l for l in metrics._route_lines([STATUS], (january, bad))
            if l.startswith("   direct (title) ")
        ]
        assert len(floors) == 2
        assert floors[0].startswith(
            "   direct (title) is a floor for ESTADO, AUTONOMICA and LOCAL: precision 29/29"
        )
        assert floors[1] == (
            "   direct (title) is NOT a floor: precision 3/4 and recall 53/76;"
            " in ESTADO, recall 10/13"
        )
        # And the other way round: February's block does not follow January's.
        bad = self._with_direct_3_of_4(january)
        floors = [
            l for l in metrics._route_lines([STATUS], (bad, february))
            if l.startswith("   direct (title) ")
        ]
        assert floors[0].startswith(
            "   direct (title) is NOT a floor for ESTADO, AUTONOMICA and LOCAL: precision 3/4"
        )
        assert floors[1].startswith("   direct (title) is a floor: precision 53/53")

class TestNoErrorNoReport:
    @pytest.mark.parametrize(("loader", "file", "error"), [
        pytest.param("load_test_set", "award_route_test.csv",
                     ValueError("broken on purpose"), id="january-invalid"),
        pytest.param("load_february_test_set", "award_route_test_february.csv",
                     ValueError("February broken on purpose"), id="february-invalid"),
        pytest.param("load_february_test_set", "award_route_test_february.csv",
                     FileNotFoundError("February missing on purpose"), id="february-missing"),
    ])
    def test_a_broken_test_file_exits_2_before_connecting(self, monkeypatch, capsys, loader, file, error):
        def _broken():
            raise error

        def _do_not_connect():
            raise AssertionError("metrics must not connect without its measured error")

        monkeypatch.setattr(metrics, loader, _broken)
        monkeypatch.setattr(metrics, "connect_db", _do_not_connect)
        with pytest.raises(SystemExit) as info:
            metrics._main([])
        assert info.value.code == 2
        capture = capsys.readouterr()
        assert capture.out == ""
        assert f"cannot measure the error of {VERSION} in {file}: {error}" in capture.err
