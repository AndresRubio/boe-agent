"""Steps for projecting a day of BOE notices into contracts without losing an
award."""

import json
import re
from decimal import Decimal
from pathlib import Path

from pytest_bdd import given, parsers, scenarios, then, when

from boe_agent.commands import project_boe
from boe_agent.db import contracts
from boe_agent.db import verbatim_documents as docs
from boe_agent.parsing import notices

scenarios("features/workflows/parsing-loses-no-award.feature")

FIXTURE = Path(__file__).resolve().parents[1] / "fixtures" / "boe"
RENAMED_NOTICE = "BOE-B-2025-8960"


def _load(context, conn, day: str, count: int, *, rename: bool = False) -> None:
    # From the manifest and not from a filename prefix, which misses some of the
    # day's notices.
    manifest = json.loads((FIXTURE / "manifest.json").read_text(encoding="utf-8"))
    raw = {}
    for identifier in manifest[day]["saved"]:
        text = (FIXTURE / "notices" / f"{identifier}.xml").read_text(encoding="utf-8")
        if rename and identifier == RENAMED_NOTICE:
            text = text.replace("Adjudicatarios", "Agraciados")
        raw[identifier] = text
        docs.save_document(
            conn, source=docs.SOURCE_BOE, endpoint=docs.NOTICE_ENDPOINT,
            day_window=day, document_id=identifier, content=text,
            source_url=f"https://www.boe.es/diario_boe/xml.php?id={identifier}",
        )
    assert len(raw) == count
    context.update(day=day, raw=raw)


@given(parsers.parse("the {count:d} notices of {day} are stored"))
def _notices_stored(context, conn, count, day):
    _load(context, conn, day, count)


@given(
    parsers.parse(
        "the {count:d} notices of {day} are stored, one with its 'Adjudicatarios' "
        "heading renamed"
    )
)
def _notices_with_one_broken(context, conn, count, day):
    _load(context, conn, day, count, rename=True)


@given(
    parsers.parse(
        "the notice {identifier}, whose awardees are in section {section} instead of {usual}"
    )
)
def _unusual_section(context, identifier, section, usual):
    text = (FIXTURE / "regression" / f"{identifier}.xml").read_text(encoding="utf-8")
    heading = re.search(r"<dt>\s*(\d+)\.\s*Adjudicatarios", text)
    assert heading is not None and heading[1] == section != usual
    context.update(identifier=identifier, text=text)


@when("the notices of that day are projected")
def _projected(context, conn):
    context["result"] = project_boe.project_window(conn, context["day"])


@then("every formalization notice gives a contract and none is quarantined")
def _all_give_a_contract(context):
    result = context["result"]
    assert result.formalizations > 0
    assert result.quarantined == 0
    assert result.contracts >= result.formalizations


@then("tender notices are counted apart")
def _tenders_apart(context):
    result = context["result"]
    assert result.without_award > 0
    assert result.documents == result.formalizations + result.without_award


@then("there are as many contracts as names under 'Adjudicatarios' in the raw XML")
def _counts_add_up(context, conn):
    # Counted by regex, outside the parser under test.
    declared = 0
    for text in context["raw"].values():
        heading = re.search(r"<dt>\s*(\d+)\.\s*Adjudicatarios[^<]*</dt>\s*<dd>", text)
        if heading is None:
            continue
        declared += len(
            re.findall(rf"<dt>\s*{heading[1]}(?:\.\d+)+\)?\s*Nombre:?\s*</dt>", text)
        )
    assert declared > 0
    with conn.cursor() as cur:
        cur.execute("SELECT count(*) FROM contracts WHERE valid_to IS NULL")
        assert cur.fetchone() == (declared,)
    assert context["result"].contracts == declared


@then("that notice is quarantined with the reason")
def _broken_is_quarantined(context, conn):
    ((identifier, reason, detail, *_),) = contracts.quarantine_pending(conn, context["day"])
    assert identifier == RENAMED_NOTICE
    assert reason == "no_awardees"
    assert "Adjudicatarios" in detail


@then("the rest of the day is projected")
def _rest_projected(context):
    assert context["result"].contracts > 0
    assert context["result"].quarantined == 1


@then(parsers.parse("it gives exactly one contract of {amount} euros"))
def _one_contract(context, amount):
    (contract,) = notices.parse(context["text"], context["identifier"])
    assert contract.award_amount == Decimal(amount)
    assert contract.document_id == context["identifier"]
