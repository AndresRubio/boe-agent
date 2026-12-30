"""The guard of `sample_award_route.py` against overwriting a labelled file, without a database."""

from __future__ import annotations

from pathlib import Path

from tests.fixtures.sample_award_route import HEADER, _already_labelled_path

_HEADER_TXT = ",".join(HEADER)


def _write(tmp_path: Path, rows: list[str]) -> Path:
    route = tmp_path / "target.csv"
    route.write_text("\n".join([_HEADER_TXT, *rows]) + "\n", encoding="utf-8")
    return route


def test_a_missing_file_is_not_labelled(tmp_path):
    assert _already_labelled_path(tmp_path / "missing.csv") is False


def test_a_file_with_no_label_at_all_is_not_labelled(tmp_path):
    route = _write(tmp_path, ["1,ESTADO,A,,,,", "2,LOCAL,B,,,,"])
    assert _already_labelled_path(route) is False


def test_a_file_with_a_single_label_already_counts(tmp_path):
    route = _write(
        tmp_path,
        ["1,ESTADO,A,,,,", "2,LOCAL,B,convenio,owner,2026-09-24,note"],
    )
    assert _already_labelled_path(route) is True
