"""The kind of an entity, from the prefix of its NIF plus a curated list of `Q` numbers.

- `Q` has no prefix row: a `Q` that is not curated is `UNCLASSIFIED`.
- Every exception starts with `Q` and none is `UNCLASSIFIED`.
- `kind_of` is total: `None` and a NIF without a row give `UNCLASSIFIED`."""

from __future__ import annotations

import csv
import functools
from importlib import resources
from pathlib import Path

from boe_agent.domain.nif import LEGAL_PERSON_LETTERS

#: The closed set, compared with the CHECK of migration `0016` in `TestTheCodomainIsWrittenOnce`.
UNCLASSIFIED = "unclassified"
KINDS = frozenset({"company", "nonprofit", "administration", "other", UNCLASSIFIED})

_DATA_PACKAGE = "boe_agent.data"
_PREFIXES_CSV_NAME = "entity_kind_prefixes.csv"
_EXCEPTIONS_CSV_NAME = "entity_kind_exceptions.csv"
_OUTSIDE_CSV_NAME = "entity_kind_left_out.csv"


def _read_packaged_csv(name: str, path: Path | None) -> str:
    if path is not None:
        return path.read_text(encoding="utf-8")
    return resources.files(_DATA_PACKAGE).joinpath(name).read_text(encoding="utf-8")


@functools.cache
def load_prefixes(*, path: Path | None = None) -> dict[str, str]:
    """The `prefix -> kind` map of the published CSV, cached per `path`.

    Raises `ValueError` on an unknown kind, a prefix outside `LEGAL_PERSON_LETTERS`, a `Q` row, a repeat or a blank."""
    text = _read_packaged_csv(_PREFIXES_CSV_NAME, path)
    lookup: dict[str, str] = {}
    reader = csv.DictReader(text.splitlines())
    for row in reader:
        try:
            prefix = row["prefix"].strip()
        except (TypeError, ValueError, AttributeError, KeyError) as exc:
            raise ValueError(
                f"incomplete row in {_PREFIXES_CSV_NAME}: {row!r}"
            ) from exc
        if not prefix:
            raise ValueError(
                f"blank prefix in {_PREFIXES_CSV_NAME}: {row!r}"
            )
        if prefix == "Q":
            raise ValueError(
                f"a Q row is forbidden in {_PREFIXES_CSV_NAME}: a Q that is not curated "
                "is unclassified by default and cannot have a prefix row"
            )
        if prefix not in LEGAL_PERSON_LETTERS:
            raise ValueError(
                f"prefix {prefix!r} is not in LEGAL_PERSON_LETTERS "
                f"in {_PREFIXES_CSV_NAME}"
            )
        if prefix in lookup:
            raise ValueError(
                f"prefix repeated in {_PREFIXES_CSV_NAME}: {prefix!r}"
            )
        kind = (row.get("kind") or "").strip()
        if kind not in KINDS:
            raise ValueError(
                f"kind {kind!r} is not one of KINDS in {_PREFIXES_CSV_NAME} "
                f"for {prefix!r}"
            )
        lookup[prefix] = kind
    return lookup


@functools.cache
def load_exceptions(*, path: Path | None = None) -> dict[str, str]:
    """The `nif -> kind` map of the curated `Q` list, cached per `path`.

    Raises `ValueError` on an unknown or `UNCLASSIFIED` kind, a NIF that does not start with `Q`, a repeat or a blank."""
    text = _read_packaged_csv(_EXCEPTIONS_CSV_NAME, path)
    lookup: dict[str, str] = {}
    reader = csv.DictReader(text.splitlines())
    for row in reader:
        try:
            nif = row["nif"].strip()
        except (TypeError, ValueError, AttributeError, KeyError) as exc:
            raise ValueError(
                f"incomplete row in {_EXCEPTIONS_CSV_NAME}: {row!r}"
            ) from exc
        if not nif:
            raise ValueError(
                f"blank nif in {_EXCEPTIONS_CSV_NAME}: {row!r}"
            )
        if not nif.startswith("Q"):
            raise ValueError(
                f"nif {nif!r} does not start with Q in {_EXCEPTIONS_CSV_NAME}: "
                "exceptions are only for Q"
            )
        if nif in lookup:
            raise ValueError(
                f"nif repeated in {_EXCEPTIONS_CSV_NAME}: {nif!r}"
            )
        kind = (row.get("kind") or "").strip()
        if kind not in KINDS:
            raise ValueError(
                f"kind {kind!r} is not one of KINDS in {_EXCEPTIONS_CSV_NAME} "
                f"for {nif!r}"
            )
        if kind == UNCLASSIFIED:
            raise ValueError(
                f"exception {nif!r} has kind unclassified in "
                f"{_EXCEPTIONS_CSV_NAME}: a curated row cannot say "
                "\"I do not know\""
            )
        lookup[nif] = kind
    return lookup


def outside_bodies(*, path: Path | None = None) -> frozenset[str]:
    """The `Q` numbers left out of the curated list on purpose, because their name does not say what they are.

    The scheduled pipeline leaves them out of its report."""
    text = _read_packaged_csv(_OUTSIDE_CSV_NAME, path)
    return frozenset(row["nif"].strip() for row in csv.DictReader(text.splitlines()))


def kind_of(nif: str | None) -> str:
    """The entity kind of `nif`: the curated exception, else the prefix, else `UNCLASSIFIED`.

    It never raises: a `KeyError` on an uncurated NIF would stop the projection."""
    if nif is None:
        return UNCLASSIFIED
    exceptions = load_exceptions()
    if nif in exceptions:
        return exceptions[nif]
    prefixes = load_prefixes()
    # `nif[:1]` and not `nif[0]`: total includes the empty string.
    return prefixes.get(nif[:1], UNCLASSIFIED)
