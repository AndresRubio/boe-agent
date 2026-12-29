"""The `department -> purpose` map behind `buyer.policy_domain`.

- The key is the `departamento` code the source publishes, never the name; the other columns are documentation.
- A repeated row or a non-integer purpose is a file error, not a silent 0.
- `domain_of` is total: an absent code or `None` gives `UNMAPPED_DOMAIN`."""

from __future__ import annotations

import csv
import functools
from importlib import resources
from pathlib import Path

#: `0` means no row in the map. Published purpose ids run from 1 to 21 (measured).
UNMAPPED_DOMAIN = 0

_DATA_PACKAGE = "boe_agent.data"
_CSV_NAME = "policy_domain.csv"


@functools.cache
def load_domains(*, path: Path | None = None) -> dict[str, int]:
    """The `department_code -> purpose` map of the published CSV, cached per `path`.

    Raises `ValueError` on a purpose that is not a positive integer, a repeated or blank code, or a short row."""
    if path is not None:
        text = path.read_text(encoding="utf-8")
    else:
        text = (
            resources.files(_DATA_PACKAGE).joinpath(_CSV_NAME).read_text(encoding="utf-8")
        )

    lookup: dict[str, int] = {}
    reader = csv.DictReader(text.splitlines())
    for row in reader:
        try:
            code = row["department_code"].strip()
        except (TypeError, ValueError, AttributeError, KeyError) as exc:
            raise ValueError(
                f"incomplete row in {_CSV_NAME}: {row!r}"
            ) from exc
        if not code:
            raise ValueError(
                f"blank department_code in {_CSV_NAME}: {row!r}"
            )
        if code in lookup:
            raise ValueError(
                f"department code repeated in {_CSV_NAME}: {code!r}"
            )
        try:
            purpose = int(row["purpose"])
        except (TypeError, ValueError) as exc:
            raise ValueError(
                f"purpose is not an integer in {_CSV_NAME} for {code!r}: "
                f"{row['purpose']!r}"
            ) from exc
        if purpose <= 0:
            raise ValueError(
                f"purpose is not positive in {_CSV_NAME} for {code!r}: "
                f"{purpose}. 0 is UNMAPPED_DOMAIN, reserved for "
                f"\"no row\" and not writable from the file"
            )
        lookup[code] = purpose
    return lookup


def domain_of(code: str | None) -> int:
    """The purpose of the department, or `UNMAPPED_DOMAIN`.

    It never raises: the map is incomplete on purpose."""
    if code is None:
        return UNMAPPED_DOMAIN
    return load_domains().get(code, UNMAPPED_DOMAIN)
