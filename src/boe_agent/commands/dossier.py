"""Read-only dossier of one recipient: `python -m boe_agent.commands.dossier <NIF | text>`.

It prints the spellings, the grants, the contracts, the coverage of both ledgers and a warning.

- The two ledgers are never added. A shared lot shows the whole lot's amount apart and unsummed.
- A masked or missing NIF has no dossier: it is only counted.
- The figures are commitments. `_main` prints that label, not `output_lines`: the web already has it.
- Exits 0 with a dossier; 1 on no match, several, or a key without rows; 2 without an argument, with
  `*`, or with an incomplete schema. No migration, no write, no network.

The line builders are pure and the `/dossier` page reuses them. See docs/coverage-and-metrics.md.
"""

import sys
from collections.abc import Callable

from boe_agent.commands import coverage
from boe_agent.db import dossier
from boe_agent.db.connection import connect_db
from boe_agent.domain.share import Share
from boe_agent.db.migrations import IncompleteSchema
from boe_agent.domain.commitments import COMMITMENTS_LABEL
from boe_agent.domain.dossier_input import Masked, classify

USAGE = 'usage: python -m boe_agent.commands.dossier <NIF | text>   (e.g. Q2866001G or "cruz roja")'

MASKED_MESSAGE = (
    "the input contains '*': a masked NIF does not identify a person"
    " and the search uses no wildcards; no dossier is built"
)

WARNING_NOTE = (
    "WARNING: grants and contracts are two ledgers and are never added here.\n"
    "The figures cover only the periods above: outside them there is no\n"
    '"zero", only "not looked at".'
)


def no_dossier_line(text: str, n: int, *, on_web: bool = False) -> str:
    """How many contracts matched without a full NIF, so a dossier opened by name is not read as the only
    match. With `on_web` the next step is the page's search, not a terminal command."""
    how = (
        "the search on the page lists them with the same text"
        if on_web
        else f'python -m boe_agent.commands.search "{text}"'
    )
    return (
        f"{n} BOE awards with a masked or missing NIF also match;"
        f" no dossier ({how})"
    )


#: The note under the CPV grouping.
CPV_NOTE = "a notice with several codes counts under each code; these rows do not add up"

#: BOE prints a sentence for an SME and nothing otherwise, so a missing mark is not a "no".
NO_FLAG_NOTE = 'no mark: the notice does not say whether the awardee is an SME; BOE publishes no "no"'

MAX_ROWS = 20

#: A call title can run to hundreds of characters: a cell is cut here with `…`.
TEXT_WIDTH = 100

#: The dossier's relations plus those of `v_coverage`, which would otherwise fail with another error.
REQUIRED_TABLES = tuple(dict.fromkeys(dossier.REQUIRED_TABLES + coverage.REQUIRED_TABLES))

#: What the `/dossier` page needs, which reads the stored coverage.
STORED_REQUIRED_TABLES = dossier.STORED_REQUIRED_TABLES


#: Applied to a value before it is cut: a cut through a NIF leaves digits that no longer look like one.
Redact = Callable[[str], str]


def _value(v, redact: Redact = str) -> str:
    if v is None:
        return "-"
    text = redact(str(v))
    return text if len(text) <= TEXT_WIDTH else text[: TEXT_WIDTH - 1] + "…"


def _grouping_lines(
    title: str, columns: tuple[str, ...], rows: tuple[tuple, ...], redact: Redact
) -> list[str]:
    output = [f"   {title} ({len(rows)} rows)", "   " + " · ".join(columns)]
    output.extend("   " + " · ".join(_value(v, redact) for v in row) for row in rows[:MAX_ROWS])
    if len(rows) > MAX_ROWS:
        output.append(f"   … and {len(rows) - MAX_ROWS} more rows")
    return output


def _spelling_lines(label: str, spellings: tuple[tuple[str, int], ...]) -> list[str]:
    if not spellings:
        return []
    fragments = " · ".join(f"{name} ×{occurrences}" for name, occurrences in spellings)
    return [f"{label} ({len(spellings)}): {fragments}"]


def coverage_lines(entity: dossier.Dossier) -> list[str]:
    """The periods and every companion figure, in the shapes of `commands/coverage.py`."""
    output = ["## coverage", *coverage.period_lines(entity.period)]
    output.append("companion figures:")
    output.extend(coverage.lines(entity.companions))
    output.extend(coverage.lines(entity.page_companions))
    return output


def dossier_lines(
    entity: dossier.Dossier, *, no_dossier_warning: str | None = None, redact: Redact = str
) -> list[str]:
    """The dossier in its fixed order, with `no_dossier_warning` right after the header.

    No line totals both ledgers."""
    output = []
    header = entity.header
    if header.preferred_name is None:
        output.append(f"# {header.key}  (no row in entities)")
    else:
        output.append(f"# {header.key}  {header.preferred_name}  · kind {header.entity_kind}")
    if no_dossier_warning is not None:
        output.append(no_dossier_warning)
    output.extend(_spelling_lines("grant spellings", entity.grant_spellings))
    output.extend(_spelling_lines("BOE spellings", entity.boe_spellings))

    grants = entity.grants
    if grants.n == 0:
        output.extend(["## grants: 0 current", "   (no rows)"])
    else:
        output.append(f"## grants: {grants.n} current · {grants.aid_equivalent} aid_equivalent"
                      f" · {grants.since}..{grants.until}")
        output.extend(_grouping_lines(
            "by grantor",
            ("level1", "level2", "level3", "grants", "aid_equivalent"),
            grants.by_grantor, redact))
        output.extend(_grouping_lines(
            "by call",
            ("call_id", "call_title", "grants", "aid_equivalent"),
            grants.by_call, redact))

    contracts = entity.contracts
    if isinstance(contracts, dossier.NotApplicable):
        output.extend(["## contracts", f"   not applicable: {contracts.reason}"])
    elif contracts.n == 0:
        output.extend([f"## contracts: awardee_nif = {contracts.nif} · 0 current",
                       "   (no rows)"])
    else:
        output.append(f"## contracts: awardee_nif = {contracts.nif} · {contracts.n} current"
                      f" · {contracts.own_amount} own_amount · {contracts.notices} notices")
        output.extend(_grouping_lines(
            "by buyer", ("buyer_nif", "buyer", "contracts", "own_amount"),
            contracts.by_buyer, redact))
        output.extend(_grouping_lines(
            "by notice", ("document_id", "lot", "own_amount"), contracts.by_notice, redact))
        if contracts.shared:
            output.extend(_grouping_lines(
                "shared", ("document_id", "lot", "awardees", "lot_amount"),
                contracts.shared, redact))
            output.append(
                "   lot_amount is the whole lot's, not this awardee's; it is not added to own_amount")
        output.extend(_cpv_and_sme_lines(contracts, redact))

    output.extend(coverage_lines(entity))
    output.append(WARNING_NOTE)
    return output


def _cpv_and_sme_lines(block: dossier.ContractBlock, redact: Redact) -> list[str]:
    """What was bought, by the notice's CPV code, and the SME mark of the awards.

    The list per award only comes out when the marks are mixed: otherwise the pair says it all."""
    output = []
    if block.by_cpv:
        output.extend(_grouping_lines(
            "what was bought, by the notice's CPV code",
            ("cpv_code", "cpv_labels", "notices", "lots"), block.by_cpv, redact))
        output.append(f"   {CPV_NOTE}")
    if block.with_sme_flag is not None:
        share = Share(block.with_sme_flag, block.n, "its current contracts")
        percentage = (
            "no denominator" if share.percentage is None else f"{share.percentage:.3f}%"
        )
        output.append(f"   awards with an SME mark: {share.numerator}/{share.denominator}"
                      f" = {percentage}  [{share.population}]")
        if block.with_sme_flag < block.n:
            output.append(f"   {NO_FLAG_NOTE}")
        if 0 < block.with_sme_flag < block.n:
            output.extend(_grouping_lines(
                "SME mark per award", ("document_id", "lot", "sme_mark"),
                tuple((document_id, lot, "yes" if is_sme else "no mark")
                      for document_id, lot, is_sme in block.flag_per_award), redact))
    return output


def inform(entity: dossier.Dossier, *, no_dossier_warning: str | None = None) -> None:
    """Prints `dossier_lines`."""
    for line in dossier_lines(entity, no_dossier_warning=no_dossier_warning):
        print(line)


def _candidate(row: tuple, redact: Redact) -> str:
    key, name, grant_spellings, grant_times, contract_spellings, awards = row
    fragments = [key, _value(name, redact)]
    if grant_times is not None:
        fragments.append(f"grants {grant_spellings} spellings, {grant_times} times")
    if awards is not None:
        fragments.append(f"contracts {contract_spellings} spellings, {awards} awards")
    return "   " + " · ".join(fragments)


def candidate_lines(
    text: str, found: dossier.Candidates, *, on_web: bool = False, redact: Redact = str
) -> list[str]:
    """The matching keys, their true count and how to ask again for one: on the web each key is a link."""
    output = [f'"{text}": {found.total} keys match; a dossier needs exactly one.']
    output.extend(_candidate(row, redact) for row in found.rows)
    if found.total > len(found.rows):
        output.append(f"   … and {found.total - len(found.rows)} more")
    output.append(
        "ask again with the NIF: each key in the list links to its dossier"
        if on_web
        else "ask again with the NIF: python -m boe_agent.commands.dossier <NIF>"
    )
    return output


def _candidates(text: str, found: dossier.Candidates) -> None:
    for line in candidate_lines(text, found):
        print(line)


def output_lines(
    searched: str, resolution, loaded, *, on_web: bool = False, redact: Redact = str
) -> tuple[list[str], int]:
    """What `_main` prints after reading, and its exit code. `loaded` is the dossier, or `None` unless the
    resolution is a `UniqueKey`.

    The `/dossier` page prints exactly this, so it cannot drop the count of contracts without a dossier or
    the coverage of an empty one. `redact` applies to each value before it is cut."""
    without_dossier = (
        no_dossier_line(searched, resolution.without_dossier, on_web=on_web)
        if resolution.without_dossier
        else None
    )
    extra = [without_dossier] if without_dossier else []
    if isinstance(resolution, dossier.NothingFound):
        return [f'"{searched}": no entity or awardee matches', *extra], 1
    if isinstance(resolution, dossier.Candidates):
        return [*candidate_lines(searched, resolution, on_web=on_web, redact=redact),
                *extra], 1
    if loaded.is_empty:
        return [f"no ledger has rows for {loaded.header.key}", *extra,
                *coverage_lines(loaded)], 1
    return dossier_lines(loaded, no_dossier_warning=without_dossier, redact=redact), 0


def _main() -> None:
    """Builds the dossier of `sys.argv[1:]` from the `BOE_AGENT_DSN` database, with the exit codes of the
    module docstring. A masked input is refused before connecting: it identifies nobody."""
    text = " ".join(sys.argv[1:])
    if not text.strip():
        print(USAGE, file=sys.stderr)
        raise SystemExit(2)
    entry = classify(text)
    if isinstance(entry, Masked):
        print(MASKED_MESSAGE, file=sys.stderr)
        raise SystemExit(2)

    conn = connect_db()
    try:
        resolution = dossier.resolve(conn, entry)
        loaded = None
        if isinstance(resolution, dossier.UniqueKey):
            loaded = dossier.read_dossier(conn, resolution.key, tables=REQUIRED_TABLES)
    except IncompleteSchema as exc:
        print(f"cannot build the dossier: {exc}", file=sys.stderr)
        raise SystemExit(2) from exc
    finally:
        conn.close()

    lines, code = output_lines(text.strip(), resolution, loaded)
    for line in lines:
        print(line)
    if loaded is not None:
        # Only after a dossier: the other answers print no money.
        print(COMMITMENTS_LABEL)
    if code:
        raise SystemExit(code)


if __name__ == "__main__":
    from boe_agent.commands import event_log

    event_log.run_command("dossier", _main, usage=USAGE)
