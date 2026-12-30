"""Tests of `boe_agent.domain.award_route`, the loader of the labelled calls.

Test CSVs are written to `tmp_path`; the packaged ones are always read, so a missing one fails the suite."""

from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest

from boe_agent.domain import award_route
from boe_agent.domain.errors import IngestError
from boe_agent.domain.award_route import (
    CLASSES,
    LEVELS,
    UnlabelledSet,
    Label,
    Pair,
    balance,
    load_labels,
    load_test_set,
    load_february_test_set,
    evaluable_set,
)

HEADER = "call_id,level1,call_title,award_route,labeller,label_date,note"


def _csv(tmp_path: Path, rows: list[str], name: str = "e.csv") -> Path:
    path = tmp_path / name
    path.write_text("\n".join([HEADER, *rows]) + "\n", encoding="utf-8")
    return path


def _rows(level: str, total: int, labelled: int, base: int) -> list[str]:
    output = []
    for i in range(total):
        if i < labelled:
            output.append(f"{base + i},{level},Ayudas {base + i},agreement,owner,2026-09-24,")
        else:
            output.append(f"{base + i},{level},Ayudas {base + i},,,,")
    return output


def _three_levels(labelled: int) -> list[str]:
    """60 rows for each of the three large levels, `labelled` of them labelled."""
    rows = []
    for n, level in enumerate(["ESTADO", "AUTONOMICA", "LOCAL"]):
        rows += _rows(level, 60, labelled, 1000 * (n + 1))
    return rows


class TestTheCodomainIsWrittenOnce:
    def test_the_four_levels(self):
        assert LEVELS == frozenset({"ESTADO", "AUTONOMICA", "LOCAL", "OTROS"})

    def test_an_unlabelled_set_is_an_ingest_error(self):
        assert issubclass(UnlabelledSet, IngestError)


class TestTheLoader:
    def test_a_valid_unlabelled_row(self, tmp_path):
        path = _csv(tmp_path, ["7,ESTADO,Ayudas a la pesca,,,,"])
        assert load_labels(path=path) == (
            Label(7, "ESTADO", "Ayudas a la pesca", None, None, None, ""),
        )

    def test_a_valid_labelled_row(self, tmp_path):
        path = _csv(tmp_path, ['8,LOCAL,"Becas, 2025",agreement,owner,2026-09-24,seen by hand'])
        assert load_labels(path=path) == (
            Label(8, "LOCAL", "Becas, 2025", "agreement", "owner", date(2026, 9, 24), "seen by hand"),
        )

    def test_a_title_with_a_newline_inside_quotes_is_preserved(self, tmp_path):
        # `splitlines()` over the whole text would glue a quoted title with a newline to the next row.
        path = _csv(tmp_path, ['9,ESTADO,"Ayudas a\nentidades",,,,'])
        assert load_labels(path=path) == (
            Label(9, "ESTADO", "Ayudas a\nentidades", None, None, None, ""),
        )

    @pytest.mark.parametrize(
        ("rows", "message"),
        [
            pytest.param(["1,ESTADO,A,,,,", "1,LOCAL,B,,,,"], "call_id repeated", id="repeated-id"),
            pytest.param(["x1,ESTADO,A,,,,"], "call_id is not an integer", id="id-not-integer"),
            pytest.param(["1,PROVINCIAL,A,,,,"], "is not one of LEVELS", id="unknown-level"),
            pytest.param(["1,ESTADO,A,grant,owner,2026-09-24,"], "is not one of CLASSES", id="unknown-class"),
            pytest.param(["1,ESTADO,A,agreement,,2026-09-24,"], "label without labeller", id="label-no-labeller"),
            pytest.param(["1,ESTADO,A,agreement,owner,,"], "label without label_date", id="label-no-date"),
            pytest.param(["1,ESTADO,A,,owner,,"], "without a label", id="labeller-no-label"),
            pytest.param(["1,ESTADO,A,,,2026-09-24,"], "without a label", id="date-no-label"),
            pytest.param(["1,ESTADO,A,agreement,owner,24/09/2026,"], "is not ISO", id="date-not-iso"),
            pytest.param(["1,ESTADO,A,agreement,owner,2026-9-24,"], "is not ISO", id="date-without-zeros"),
            pytest.param(["1,ESTADO,,,,,"], "call_title is empty", id="empty-title"),
        ],
    )
    def test_rejects(self, tmp_path, rows, message):
        with pytest.raises(ValueError, match=message):
            load_labels(path=_csv(tmp_path, rows))

    def test_cached_by_path(self, tmp_path):
        path = _csv(tmp_path, ["7,ESTADO,A,,,,"])
        assert load_labels(path=path) is load_labels(path=path)
        assert isinstance(load_labels(path=path), tuple)


class TestEveryLoader:
    @pytest.mark.parametrize("load", [load_test_set, load_february_test_set], ids=["test_set", "february"])
    def test_validates_like_the_development_one(self, tmp_path, load):
        path = _csv(tmp_path, ["1,ESTADO,Ayudas 1,agreement,claude-opus-5-5,2026-09-28,"])
        assert load(path=path)[0].award_route == "agreement"

    @pytest.mark.parametrize(
        ("load", "file_name"),
        [
            (load_test_set, "award_route_test.csv"),
            (load_february_test_set, "award_route_test_february.csv"),
        ],
        ids=["test_set", "february"],
    )
    def test_the_error_names_the_packaged_file(self, monkeypatch, load, file_name):
        monkeypatch.setattr(award_route, "_read", lambda path, name: HEADER + "\nx,ESTADO,A,,,,\n")
        load.cache_clear()
        try:
            with pytest.raises(ValueError, match=file_name):
                load()
        finally:
            load.cache_clear()

    def test_the_development_one_still_names_its_own(self, tmp_path):
        path = _csv(tmp_path, ["x,ESTADO,A,,,,"])
        with pytest.raises(ValueError, match="award_route_labels.csv"):
            load_labels(path=path)


class TestLoadFebruaryTestSet:
    def test_loads_two_unlabelled_rows(self, tmp_path):
        path = _csv(tmp_path, ["1,ESTADO,Ayudas 1,,,,", "2,LOCAL,Ayudas 2,,,,"])
        labels = load_february_test_set(path=path)
        assert [e.call_id for e in labels] == [1, 2]
        assert all(e.award_route is None for e in labels)
        assert isinstance(labels, tuple)

    def test_rejects_a_level1_outside_the_levels(self, tmp_path):
        path = _csv(tmp_path, ["1,MUNICIPAL,Ayudas 1,,,,"])
        with pytest.raises(ValueError, match="level1"):
            load_february_test_set(path=path)


class TestBalance:
    def test_pairs_per_stratum_with_population(self, tmp_path):
        path = _csv(tmp_path, _rows("ESTADO", 40, 35, 1000) + _rows("LOCAL", 3, 1, 2000))
        b = balance(load_labels(path=path))
        assert list(b) == ["ESTADO", "AUTONOMICA", "LOCAL", "OTROS"]
        assert b["ESTADO"] == Pair(35, 40, "sampled calls of ESTADO")
        assert b["AUTONOMICA"] == Pair(0, 0, "sampled calls of AUTONOMICA (exempt: n < 30 rows)")
        assert b["LOCAL"] == Pair(1, 3, "sampled calls of LOCAL (exempt: n < 30 rows)")
        for pair in b.values():
            assert isinstance(pair, Pair)
            assert not isinstance(pair.numerator, float)
            assert not isinstance(pair.denominator, float)

    def test_percentage_is_none_over_zero(self):
        assert Pair(0, 0, "x").percentage is None
        assert Pair(1, 4, "x").percentage == 25.0


class TestEvaluableSet:
    def test_five_per_stratum_names_the_short_ones(self, tmp_path):
        rows = _three_levels(5) + _rows("OTROS", 20, 5, 9000)
        with pytest.raises(UnlabelledSet) as exc:
            evaluable_set(load_labels(path=_csv(tmp_path, rows)))
        msg = str(exc.value)
        for level in ("ESTADO", "AUTONOMICA", "LOCAL"):
            assert level in msg
        assert "OTROS" in msg and "exempt" in msg

    def test_thirty_per_stratum_and_all_others_returns_the_labelled(self, tmp_path):
        rows = _three_levels(30) + _rows("OTROS", 20, 20, 9000)
        labels = load_labels(path=_csv(tmp_path, rows))
        evaluable = evaluable_set(labels)
        assert isinstance(evaluable, tuple)
        assert len(evaluable) == 110
        assert evaluable == tuple(e for e in labels if e.award_route is not None)

    def test_others_without_labels_is_exempt(self, tmp_path):
        rows = _three_levels(30) + _rows("OTROS", 20, 0, 9000)
        evaluable = evaluable_set(load_labels(path=_csv(tmp_path, rows)))
        assert len(evaluable) == 90
        assert all(e.level1 != "OTROS" for e in evaluable)


class TestThePackagedFile:
    def test_200_rows_all_labelled_and_evaluable(self):
        """Labelled by Claude for the owner with docs/labelling-guide.md."""
        labels = load_labels()
        assert len(labels) == 200
        assert all(e.award_route is not None for e in labels)
        b = balance(labels)
        assert [(p.numerator, p.denominator) for p in b.values()] == [
            (60, 60), (60, 60), (60, 60), (20, 20)
        ]
        assert len(evaluable_set(labels)) == 200

    @pytest.mark.parametrize("load", [load_labels, load_test_set], ids=["development", "test_set"])
    def test_the_labeller_says_it_is_a_model(self, load):
        # So that nobody takes these labels for those of a person.
        assert {e.labeller for e in load()} == {"claude-opus-5-5"}

    @pytest.mark.parametrize("load", [load_labels, load_test_set], ids=["development", "test_set"])
    def test_every_label_is_that_of_the_rule_its_note_cites(self, load):
        # A `note` starts with `R<n> · <confidence> · ` and the rule decides the class.
        rule_class = {
            "R1": "agreement", "R1+D": "agreement",
            "R2": "direct_award", "R5": "direct_award", "R6": "direct_award",
            "R3": "competitive", "R4": "competitive",
            "R7": "competitive",
            "R8": "undetermined",
        }
        assert set(rule_class.values()) == CLASSES
        for e in load():
            rule, confidence, reason = e.note.split(" · ", 2)
            assert rule_class[rule] == e.award_route, e.call_id
            assert confidence in {"high", "medium", "low"}, e.call_id
            assert reason.strip(), e.call_id

    def test_the_packaged_test_set_is_labelled_and_evaluable(self):
        labels = load_test_set()
        assert len(labels) == 174
        assert all(e.award_route is not None for e in labels)
        assert [(p.numerator, p.denominator) for p in balance(labels).values()] == [
            (54, 54), (60, 60), (60, 60), (0, 0)
        ]
        assert len(evaluable_set(labels)) == 174
