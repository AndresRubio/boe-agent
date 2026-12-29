"""Read-only text search over five corpora: `python -m boe_agent.commands.search <text>`.

The words are joined with spaces, so quotes are optional.

- The first line gives the true count of each corpus. Below it, at most `MAX_ROWS` rows per corpus.
- The database functions decide what matches and in what order. Nothing is normalized or filtered here.
- No percentage: rows are counted, never divided.
- Exits 2 without a text or with an incomplete schema, naming what is missing. Applies no migration.

The search is described in docs/coverage-and-metrics.md.
"""

import sys

from boe_agent.db.connection import connect_db
from boe_agent.db.reading import require_functions, read_several
from boe_agent.db.migrations import IncompleteSchema

#: The tables the five functions read.
REQUIRED_TABLES = (
    "entities",
    "entity_names",
    "grantors",
    "grantor_spellings",
    "buyers",
    "buyer_spellings",
    "grants",
    "contracts",
)

#: Checked apart from the tables: a database can have every table and no search function.
REQUIRED_FUNCTIONS = (
    "search_entities(text)",
    "search_grantors(text)",
    "search_buyers(text)",
    "search_calls(text)",
    "search_awardees(text)",
)

#: `(header, query)` per corpus, in the order of the summary.
CORPUS = (
    ("entities", "SELECT * FROM search_entities(%s)"),
    ("grantors", "SELECT * FROM search_grantors(%s)"),
    ("buyers", "SELECT * FROM search_buyers(%s)"),
    ("calls", "SELECT * FROM search_calls(%s)"),
    ("awardees", "SELECT * FROM search_awardees(%s)"),
)

MAX_ROWS = 20

USAGE = 'usage: python -m boe_agent.commands.search <text>   (e.g. "cruz roja")'


def _entity_row(row) -> str:
    key, _nif, preferred_name, spellings, occurrences = row
    return f"  {key}  {preferred_name}  ({spellings}/{occurrences})"


def _grantor_row(row) -> str:
    id_, level1, level2, level3, spellings = row
    levels = " / ".join("-" if n is None else n for n in (level1, level2, level3))
    return f"  {id_}  {levels}  ({spellings})"


def _buyer_row(row) -> str:
    buyer_nif, spellings = row
    return f"  {buyer_nif}  ({spellings})"


def _call_row(row) -> str:
    call_id, call_title, grants = row
    return f"  {call_id}  {call_title}  ({grants})"


def _awardee_row(row) -> str:
    """A full NIF prints like an entity. Without one the row is a single contract: no key, its NIF as
    published if any, its notice and why it has no dossier."""
    key, nif, name, spellings, awards, with_dossier, document_id, lot = row
    if with_dossier:
        return f"  {key}  {name}  ({spellings}/{awards})"
    notice = document_id if lot is None else f"{document_id} lot {lot}"
    if nif is None:
        return f"  —  {name}  {notice}  no dossier: no NIF"
    return f"  —  {name}  {nif}  {notice}  no dossier: masked NIF"


ROW_FORMATS = {
    "entities": _entity_row,
    "grantors": _grantor_row,
    "buyers": _buyer_row,
    "calls": _call_row,
    "awardees": _awardee_row,
}


def read_search(conn, text: str) -> dict[str, list[tuple]]:
    """The rows of the five corpora for `text`, from one read-only snapshot, so a projection that commits
    halfway cannot split the result.

    Raises `IncompleteSchema` if something is missing. Transaction: rolled back."""
    require_functions(conn, tables=REQUIRED_TABLES, signatures=list(REQUIRED_FUNCTIONS))
    return read_several(
        conn,
        tables=REQUIRED_TABLES,
        queries={corpus: (query, (text,)) for corpus, query in CORPUS},
    )


def search_lines(text: str, results: dict[str, list[tuple]]) -> list[str]:
    """The summary line and, per corpus, its header and at most `MAX_ROWS` rows. The summary counts every
    match, so twenty printed rows are not read as twenty matches."""
    tallies = " · ".join(f"{len(results[c])} {c}" for c, _ in CORPUS)
    output = [f'"{text}": {tallies}']
    for corpus, _query in CORPUS:
        rows = results[corpus]
        if not rows:
            output.append(f"{corpus}: (none)")
            continue
        output.append(f"{corpus}:")
        output.extend(ROW_FORMATS[corpus](row) for row in rows[:MAX_ROWS])
    return output


def _inform(text: str, results: dict[str, list[tuple]]) -> None:
    """Prints `search_lines(text, results)`."""
    for line in search_lines(text, results):
        print(line)


def _main() -> None:
    """Searches the words of `sys.argv[1:]` in the `BOE_AGENT_DSN` database. Exits 2 without a text,
    before connecting, or with an incomplete schema.

    Matches are counted here over the whole result: the index bounds it, and a `count(*)` per corpus
    would run each search twice."""
    text = " ".join(sys.argv[1:])
    if not text.strip():
        print(USAGE, file=sys.stderr)
        raise SystemExit(2)

    conn = connect_db()
    try:
        results = read_search(conn, text)
    except IncompleteSchema as exc:
        print(f"cannot search: {exc}", file=sys.stderr)
        raise SystemExit(2) from exc
    finally:
        conn.close()

    _inform(text, results)


if __name__ == "__main__":
    from boe_agent.commands import event_log

    event_log.run_command("search", _main, usage=USAGE)
