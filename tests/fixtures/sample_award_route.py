"""Draws the calls to be labelled by `award_route`, reproducibly: one seed and one store give one file.

    BOE_AGENT_DSN=... uv run python tests/fixtures/sample_award_route.py [--test-set|--february] [path.csv]

Without a flag it draws the development sample, `src/boe_agent/data/award_route_labels.csv`.
`--test-set` draws the P5 test set without the development calls, and `--february` the P5c set over
grants dated in February 2025, without the calls of both January files.

It only reads and always rolls back. Counts per stratum go to stdout. Titles with a courtesy title go
to stderr: they may name a person and have to be read before the file is committed.
"""

from __future__ import annotations

import csv
import json
import re
import sys
from pathlib import Path

SEED = "p4-2026-09-23"
QUOTAS = {"ESTADO": 60, "AUTONOMICA": 60, "LOCAL": 60, "OTROS": 20}
HEADER = (
    "call_id",
    "level1",
    "call_title",
    "award_route",
    "labeller",
    "label_date",
    "note",
)
#: `D.` or `Dña.` with a full stop, or `Don` or `Doña` as a word. A bare `D` would flag `I+D`, and
#: the lookbehind keeps out the second `D.` of `R.D.`.
HONORIFIC = re.compile(r"(?<![\w.])(D\.|D[ñn]a\.?|Don|Do[ñn]a)\s", re.IGNORECASE)

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_PATH = ROOT / "src" / "boe_agent" / "data" / "award_route_labels.csv"

TEST_SET_SEED = "p5-prueba-2026-09-24"
#: Every ESTADO call left in January after the 200 of development (54), 60 AUTONOMICA and 60 LOCAL.
#: No OTROS call is left.
TEST_SET_QUOTAS = {"ESTADO": 54, "AUTONOMICA": 60, "LOCAL": 60, "OTROS": 0}
TEST_SET_PATH = ROOT / "src" / "boe_agent" / "data" / "award_route_test.csv"

FEBRUARY_SEED = "p5c-febrero-2026-09-28"
#: 60 each of ESTADO, AUTONOMICA and LOCAL, and the 17 OTROS of February outside the January files.
FEBRUARY_QUOTAS = {"ESTADO": 60, "AUTONOMICA": 60, "LOCAL": 60, "OTROS": 17}
#: Window of `grant_date`, both ends included.
FEBRUARY_WINDOW = ("2025-02-01", "2025-02-28")
FEBRUARY_PATH = ROOT / "src" / "boe_agent" / "data" / "award_route_test_february.csv"

_QUERY = """
WITH calls AS (
    SELECT DISTINCT call_id, level1, call_title
    FROM grants
    WHERE valid_to IS NULL AND level1 = ANY(%(strata)s)
      AND NOT (call_id = ANY(%(exclude)s::bigint[]))
      AND (%(since)s::date IS NULL
           OR grant_date BETWEEN %(since)s::date AND %(until)s::date)
), ranked AS (
    SELECT call_id, level1, call_title,
           md5(call_id::text || ':' || %(seed)s) AS fingerprint,
           row_number() OVER (
               PARTITION BY level1
               ORDER BY md5(call_id::text || ':' || %(seed)s), call_id
           ) AS place
    FROM calls
)
SELECT call_id, level1, call_title
FROM ranked
WHERE place <= (%(quotas)s::jsonb ->> level1)::int
ORDER BY array_position(%(strata)s, level1), fingerprint, call_id
"""


def sample(
    conn, *, seed: str = SEED, shares: dict[str, int] = QUOTAS,
    exclude: tuple[int, ...] = (), day_window: tuple[str, str] | None = None,
) -> list[tuple[int, str, str]]:
    """Draws `shares[level1]` current calls per stratum, ordered by `md5(id || ':' || seed)`.

    Returns `(call_id, level1, call_title)` in the order of `shares`, then by fingerprint. A stratum
    with fewer calls than its quota gives what it has. `exclude` holds ids that may not come out,
    `day_window` an inclusive ISO range over `grant_date`."""
    strata = list(shares)
    with conn.cursor() as cur:
        cur.execute(
            _QUERY,
            {"strata": strata, "seed": seed, "quotas": json.dumps(shares),
             "exclude": list(exclude),
             "since": day_window[0] if day_window else None,
             "until": day_window[1] if day_window else None},
        )
        return [tuple(f) for f in cur.fetchall()]


def _already_labelled_path(route: Path) -> bool:
    """Whether `route` exists and a row already has an `award_route`: a new draw must not overwrite
    labels."""
    if not route.exists():
        return False
    with route.open(encoding="utf-8", newline="") as f:
        return any((row.get("award_route") or "").strip() for row in csv.DictReader(f))


def flag_honorifics(rows) -> list[tuple]:
    """The rows whose title carries a courtesy title as a word: possibly a natural person."""
    return [f for f in rows if HONORIFIC.search(f[2])]


def write_csv(rows, route: Path) -> None:
    """Writes the header and the rows with the four label columns empty, UTF-8 with `\\n`."""
    route = Path(route)
    route.parent.mkdir(parents=True, exist_ok=True)
    with route.open("w", encoding="utf-8", newline="") as f:
        writer = csv.writer(f, lineterminator="\n")
        writer.writerow(HEADER)
        for call_id, level1, call_title in rows:
            writer.writerow((call_id, level1, call_title, "", "", "", ""))


def main(argv: list[str]) -> int:
    from boe_agent.db.connection import connect_db
    from boe_agent.domain.award_route import load_labels, load_test_set

    arguments = [a for a in argv[1:] if a not in ("--test-set", "--february")]
    test_set = "--test-set" in argv[1:]
    february = "--february" in argv[1:]
    if test_set and february:
        print("--february and --test-set are exclusive: each is a different draw",
              file=sys.stderr)
        return 2
    day_window = None
    if february:
        seed, shares, day_window = FEBRUARY_SEED, FEBRUARY_QUOTAS, FEBRUARY_WINDOW
        # No January id may come out again, from development or from the test set.
        exclude = tuple(sorted(
            {e.call_id for e in load_labels()}
            | {e.call_id for e in load_test_set()}
        ))
        destination = FEBRUARY_PATH
    elif test_set:
        seed, shares = TEST_SET_SEED, TEST_SET_QUOTAS
        exclude = tuple(e.call_id for e in load_labels())
        destination = TEST_SET_PATH
    else:
        seed, shares, exclude, destination = SEED, QUOTAS, (), DEFAULT_PATH
    route = Path(arguments[0]) if arguments else destination
    if _already_labelled_path(route):
        print(
            f"{route} already has labels: an unlabelled draw does not overwrite it",
            file=sys.stderr,
        )
        return 1
    conn = connect_db()
    try:
        rows = sample(
            conn, seed=seed, shares=shares, exclude=exclude, day_window=day_window
        )
    finally:
        conn.rollback()
        conn.close()
    write_csv(rows, route)
    for stratum in shares:
        print(f"{stratum}: {sum(1 for f in rows if f[1] == stratum)}")
    print(f"total: {len(rows)} -> {route}")
    for row in flag_honorifics(rows):
        print(f"honorific: {row[0]} {row[2]}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
