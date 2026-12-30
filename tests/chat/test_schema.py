"""The lists of the demo and the permissions block they generate."""

import re
from pathlib import Path

from boe_agent.db import runs
from boe_agent.chat import schema

ROLES_SQL = Path(__file__).parents[2] / "deploy" / "demo_roles.sql"


def test_the_roles_file_holds_the_block_the_code_generates():
    text = ROLES_SQL.read_text(encoding="utf-8")
    start = text.index(schema.START_MARKER) + len(schema.START_MARKER) + 1
    end_at = text.index(schema.END_MARKER)
    assert text[start:end_at] == schema.permissions_block()


def test_every_relation_the_model_sees_has_its_line():
    for relation in schema.CHAT_RELATIONS:
        line = schema.DESCRIPTIONS[relation]
        assert line and len(line) <= 160 and "\n" not in line, relation
    assert set(schema.DESCRIPTIONS) == set(schema.CHAT_RELATIONS)


def test_what_the_chat_does_not_see():
    # The day of a notice comes from v_published_notice, not l0_documents.
    outside = {"contracts", "quarantine", "contract_quarantine", "l0_pages", "l0_documents",
               "daily_counts", "boe_observations", "work_queue", "migrations", "chunk",
               "runs", "run_sources", "publish", "projected_snapshots",
               "accepted_shrinkages"}
    assert outside.isdisjoint(schema.CHAT_RELATIONS)
    assert "l0_documents" not in schema.DESCRIPTIONS
    assert "l0_documents" not in schema.permissions_block()
    assert "v_published_notice" in schema.VIEWS


def test_the_composition_says_how_to_read_it():
    # Each axis splits the same money of its ledger: adding axes or ledgers multiplies it.
    line = schema.DESCRIPTIONS["v_metric_composition"]
    for word in ("grants", "instrument", "level1", "entity_kind", "contracts",
                 "policy_domain", "ledger", "axis", "do not add axes or ledgers"):
        assert word in line, word


def _privileges_and_list(block: str) -> tuple[list[str], list[str]]:
    """The `GRANT` lines of the block and those of the chat list, without the `SET` that opens
    it or the `';` that closes it."""
    lines = block.splitlines()
    start = lines.index(f"SET {schema.CHAT_RELATIONS_SETTING} = '")
    assert lines[-1] == "';"
    return lines[:start], lines[start + 1:-1]


def _column_privilege(table_name: str, columns: tuple[str, ...]) -> str:
    return (f"DO $$ BEGIN IF to_regclass('public.{table_name}') IS NOT NULL THEN"
            f" GRANT SELECT ({', '.join(columns)}) ON public.{table_name}"
            f" TO {schema.PAGES_ROLE}; END IF; END $$;")


def _stored_privilege(relation: str) -> str:
    return (f"DO $$ BEGIN IF to_regclass('public.{relation}') IS NOT NULL THEN"
            f" GRANT SELECT ON public.{relation} TO {schema.PAGES_ROLE}; END IF; END $$;")


def test_the_web_reads_its_columns_of_runs_and_no_others():
    assert schema.PAGE_COLUMNS["runs"] == runs.WEB_COLUMNS
    assert set(schema.PAGE_COLUMNS) == {"runs"}
    assert "runs" not in schema.PAGE_RELATIONS


def test_the_block_has_a_conditional_line_per_column_table():
    grants, _ = _privileges_and_list(schema.permissions_block())
    lines = [l for l in grants if l.startswith("DO $$")]
    assert lines == [
        *(_column_privilege(t, c) for t, c in schema.PAGE_COLUMNS.items()),
        *(_stored_privilege(r) for r in sorted(schema.STORED_PAGE_RELATIONS)),
    ]
    assert "IF to_regclass('public.runs') IS NOT NULL" in lines[0]
    assert "GRANT SELECT (id, today, finished_at, result) ON public.runs" in lines[0]


def test_the_block_grants_nothing_outside_the_lists():
    grants, _ = _privileges_and_list(schema.permissions_block())
    allowed = {
        *(f"GRANT SELECT ON public.{r} TO {schema.PAGES_ROLE};"
          for r in schema.PAGE_RELATIONS),
        *(_column_privilege(t, c) for t, c in schema.PAGE_COLUMNS.items()),
        *(_stored_privilege(r) for r in schema.STORED_PAGE_RELATIONS),
        *(f"GRANT EXECUTE ON FUNCTION public.{f} TO {schema.PAGES_ROLE};"
          for f in schema.FUNCTIONS),
        # The chat reads nothing of public: it only executes what its views call.
        *(f"GRANT EXECUTE ON FUNCTION public.{f} TO {schema.CHAT_ROLE};"
          for f in schema.CHAT_VIEW_FUNCTIONS),
        # The owner of the wrappers executes the list with its own rights.
        *(f"GRANT EXECUTE ON FUNCTION public.{f} TO {schema.DEFINER_ROLE};"
          for f in schema.FUNCTIONS),
    }
    assert set(grants) == allowed and len(grants) == len(allowed)


def test_the_chat_list_is_what_the_model_sees():
    # One line per relation, in order, with the columns it does not see after a `-`: what the DO
    # of demo_roles.sql turns into the demo_chat views.
    _, listing = _privileges_and_list(schema.permissions_block())
    assert listing == [
        " ".join((r, *(f"-{c}" for c in schema.NON_CHAT_COLUMNS.get(r, ()))))
        for r in sorted(schema.CHAT_RELATIONS)
    ]


def test_the_columns_outside_the_chat():
    assert schema.NON_CHAT_COLUMNS == {
        "grants": ("content_hash", "row_hash", "face_amount"),
        "v_award": ("award_amount",)}
    _, listing = _privileges_and_list(schema.permissions_block())
    assert "grants -content_hash -row_hash -face_amount" in listing
    assert "v_award -award_amount" in listing
    assert "grants" not in listing and "v_award" not in listing
    assert set(schema.NON_CHAT_COLUMNS) <= set(schema.CHAT_RELATIONS)


def test_no_description_names_a_column_the_chat_cannot_see():
    # No relation names its own, and `award_amount` appears in none (`buyers` names
    # current_award_amount, another column). «the face amount» of v_grant_rollup is an idea,
    # not a column.
    for relation, columns in schema.NON_CHAT_COLUMNS.items():
        for column_name in columns:
            assert not re.search(rf"(?<!\w){column_name}(?!\w)", schema.DESCRIPTIONS[relation])
    for name, line in schema.DESCRIPTIONS.items():
        assert not re.search(r"(?<!\w)award_amount(?!\w)", line), name


def test_the_buyer_one_says_its_total_counts_each_lot_once():
    line = schema.DESCRIPTIONS["buyers"]
    assert "current_award_amount" in line and "each lot once" in line


def test_the_published_notice_says_some_notices_have_no_contract():
    # The model counted v_published_notice alone, which has every downloaded notice.
    line = schema.DESCRIPTIONS["v_published_notice"]
    assert "with or without a current contract" in line
    assert "to count contracts or notices with a contract, join it to v_award" in line
