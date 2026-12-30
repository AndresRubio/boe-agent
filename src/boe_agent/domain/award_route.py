"""The award route labels: loads the CSVs and checks that a set is large enough to measure.

A model put them by reading each title (`labeller` says which) and no person has reviewed them, so a precision
measured on them says how much the regex agrees with that model.

- A labelled row has a `labeller` and an ISO `label_date`; an unlabelled one has neither.
- Figures are always `Pair`s, and no precision is published under `MIN_PER_STRATUM` labels in a stratum.
- A stratum with fewer rows than that is exempt, and the exemption is printed."""

from __future__ import annotations

import csv
import functools
import io
import re
from datetime import date
from importlib import resources
from pathlib import Path
from typing import NamedTuple

from boe_agent.domain.errors import IngestError

CLASSES = frozenset(
    {"competitive", "direct_award", "agreement", "undetermined"}
)
LEVELS = frozenset({"ESTADO", "AUTONOMICA", "LOCAL", "OTROS"})
#: The order in which the strata are printed.
_LEVEL_ORDER = ("ESTADO", "AUTONOMICA", "LOCAL", "OTROS")
#: Labels a stratum that is not exempt needs before a precision is published.
MIN_PER_STRATUM = 30

_DATA_PACKAGE = "boe_agent.data"
_CSV_NAME = "award_route_labels.csv"
_TEST_SET_NAME = "award_route_test.csv"
_FEBRUARY_TEST_SET_NAME = "award_route_test_february.csv"
_ISO_DATE = re.compile(r"\d{4}-\d{2}-\d{2}")


class UnlabelledSet(IngestError):
    """A stratum that is not exempt has fewer than `MIN_PER_STRATUM` labels."""


class Label(NamedTuple):
    """One row of a label CSV; the three optional fields are `None` while unlabelled."""

    call_id: int
    level1: str
    call_title: str
    award_route: str | None
    labeller: str | None
    label_date: date | None
    note: str


class Pair(NamedTuple):
    """A count with its denominator and the name of its population."""

    numerator: int
    denominator: int
    population: str

    @property
    def percentage(self) -> float | None:
        """`None` for a zero denominator, not `0.0`: a share of an empty population is not 0 %."""
        if not self.denominator:
            return None
        return self.numerator * 100 / self.denominator


def _read(path: Path | None, name: str) -> str:
    if path is not None:
        return path.read_text(encoding="utf-8")
    return resources.files(_DATA_PACKAGE).joinpath(name).read_text(encoding="utf-8")


def _optional(row: dict, field_name: str) -> str | None:
    value = (row.get(field_name) or "").strip()
    return value or None


def _id_of(row: dict, name: str) -> int:
    raw = (row.get("call_id") or "").strip()
    try:
        return int(raw)
    except ValueError as exc:
        raise ValueError(f"call_id is not an integer in {name}: {raw!r}") from exc


def _require_ownership(
    route_class: str | None, labeller: str | None, date_value: str | None, location: str
) -> None:
    """A label carries class, author and date, or none of the three."""
    if route_class is None:
        if labeller is not None or date_value is not None:
            raise ValueError(f"labeller/label_date without a label in {location}")
        return
    if route_class not in CLASSES:
        raise ValueError(f"award_route {route_class!r} is not one of CLASSES in {location}")
    if labeller is None:
        raise ValueError(f"label without labeller in {location}")
    if date_value is None:
        raise ValueError(f"label without label_date in {location}")


def _date_of(text: str | None, location: str) -> date | None:
    if text is None:
        return None
    if not _ISO_DATE.fullmatch(text):
        raise ValueError(f"label_date {text!r} is not ISO in {location}")
    try:
        return date.fromisoformat(text)
    except ValueError as exc:
        raise ValueError(f"label_date {text!r} is not valid in {location}") from exc


def _label_of(row: dict, call_ref: int, name: str) -> Label:
    location = f"{name} ({call_ref})"
    level1 = (row.get("level1") or "").strip()
    if level1 not in LEVELS:
        raise ValueError(f"level1 {level1!r} is not one of LEVELS in {location}")
    call_title = (row.get("call_title") or "").strip()
    if not call_title:
        raise ValueError(f"call_title is empty in {location}")
    route_class = _optional(row, "award_route")
    labeller = _optional(row, "labeller")
    date_value = _optional(row, "label_date")
    _require_ownership(route_class, labeller, date_value, location)
    return Label(call_ref, level1, call_title, route_class, labeller,
                 _date_of(date_value, location), (row.get("note") or "").strip())


def _load(name: str, path: Path | None) -> tuple[Label, ...]:
    labels: list[Label] = []
    seen: set[int] = set()
    for row in csv.DictReader(io.StringIO(_read(path, name), newline="")):
        call_ref = _id_of(row, name)
        if call_ref in seen:
            raise ValueError(f"call_id repeated in {name}: {call_ref}")
        seen.add(call_ref)
        labels.append(_label_of(row, call_ref, name))
    return tuple(labels)


@functools.cache
def load_labels(*, path: Path | None = None) -> tuple[Label, ...]:
    """The rows of the label CSV, in file order, as a tuple because the cache would share a list.

    Raises `ValueError` on a repeated or non-integer `call_id`, an unknown `level1` or class, an empty `call_title`,
    a label without author or date or the other way round, and a date that is not ISO."""
    return _load(_CSV_NAME, path)


@functools.cache
def load_test_set(*, path: Path | None = None) -> tuple[Label, ...]:
    """The rows of the test set, validated like `load_labels`.

    It is a separate file so the regex is measured once on calls nobody saw while writing it."""
    return _load(_TEST_SET_NAME, path)


@functools.cache
def load_february_test_set(*, path: Path | None = None) -> tuple[Label, ...]:
    """The rows of the February 2025 test set, validated like `load_labels`.

    `regex-v1` was first measured in January with the regex in view; another month shows whether it holds."""
    return _load(_FEBRUARY_TEST_SET_NAME, path)


def _exempt(rows: int) -> bool:
    return rows < MIN_PER_STRATUM


def balance(labels) -> dict[str, Pair]:
    """Per stratum, `labelled / rows` as a `Pair`, with the exemption in its population; an empty stratum is `0/0`."""
    output: dict[str, Pair] = {}
    for level in _LEVEL_ORDER:
        in_level = [e for e in labels if e.level1 == level]
        labelled = sum(1 for e in in_level if e.award_route is not None)
        population = f"sampled calls of {level}"
        if _exempt(len(in_level)):
            population += f" (exempt: n < {MIN_PER_STRATUM} rows)"
        output[level] = Pair(labelled, len(in_level), population)
    return output


def evaluable_set(labels) -> tuple[Label, ...]:
    """The labelled rows, if every stratum that is not exempt has `MIN_PER_STRATUM` labels.

    Raises `UnlabelledSet` naming each short stratum and each exempt one."""
    pairs = balance(labels)
    short = [
        f"{level} {p.numerator}/{p.denominator}"
        for level, p in pairs.items()
        if not _exempt(p.denominator) and p.numerator < MIN_PER_STRATUM
    ]
    if short:
        exempt = [
            f"{level} {p.numerator}/{p.denominator} (exempt: n < {MIN_PER_STRATUM} rows)"
            for level, p in pairs.items()
            if _exempt(p.denominator)
        ]
        message = (
            f"strata below {MIN_PER_STRATUM} labels: " + ", ".join(short)
        )
        if exempt:
            message += "; " + ", ".join(exempt)
        raise UnlabelledSet(message)
    return tuple(e for e in labels if e.award_route is not None)
