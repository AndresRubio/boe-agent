"""The prompt of the demo chat: its rules, its examples and the order of its messages.

The examples in `data/prompt_examples.csv` share no question and no SQL template with the
evaluation questions, so a model is never scored on what it was shown. `fingerprint`
identifies the prompt a model is scored with, and `FINGERPRINT` is today's, pinned by a test.
"""

import csv
import hashlib
import io
import json
import re
from dataclasses import dataclass
from importlib import resources
from pathlib import Path

from boe_agent.db.dossier import PERIOD_FIGURES
from boe_agent.chat.translator import Message

#: The figures of `v_coverage` per ledger, in alphabetical order. A database test requires them
#: to be the view's, so a migration that adds one fails until the prompt names it.
COVERAGE_FIGURES = {
    "contracts": (
        "L0 formalizations with neither contract nor quarantine", "awardee without a key",
        "buyer missing from buyers", "buyer without a policy domain", "contract without a buyer",
        "contract without a publication date", "days in dead_letter", "lot awarded at 0.00 euros",
        "lot with several awardees", "lot without a procedure", "money in shared lots",
        "money without a key", "quarantine", "quarantine with a current contract",
        "summary completeness", "windows whose latest observation failed", "withdrawn money",
        "withdrawn records",
    ),
    "grants": (
        "L0 discards", "L0 windows not reflected in L1", "aid above face amount",
        "beneficiary missing from entities", "beneficiary without an entity kind",
        "call without a classified route", "days in dead_letter", "grantor missing from grantors",
        "money of beneficiaries without a kind", "money of calls without a route", "negative delay",
        "quarantine", "quarantine with a current grant", "unattributed grants",
        "unattributed money", "windows of the month swept", "withdrawn money", "withdrawn records",
    ),
}

#: How each kind of name is searched. A filter, not a join: a join repeats rows when a name
#: matches twice. `sql_review` repeats these forms when it sends back a query that compares a
#: name as it is. An awardee goes by its written name: `search_awardees` would lose the contracts
#: that give no NIF, among them those of many UTEs. A department has no search function, and a
#: visitor writes it without its capitals.
HOW_TO_SEARCH = {
    "grantors": "grantor_id IN (SELECT id FROM search_grantors('text'))",
    "beneficiary": "beneficiary_nif IN (SELECT nif FROM search_entities('text'))",
    "buyers": "buyer_nif IN (SELECT buyer_nif FROM search_buyers('text'))",
    "awardee": "normalize_search(awardee) LIKE '%' || normalize_search('text') || '%'",
    "department": "normalize_search(department) LIKE '%' || normalize_search('text') || '%'",
}

#: What a question in Spanish calls the things the schema names in English, as in
#: `docs/glossary.md`.
QUESTION_WORDS = {
    "subvención": "grant",
    "concesión": "grant",
    "contrato": "contract",
    "convocante": "grantor",
    "órgano de contratación": "buyer",
    "beneficiario": "beneficiary",
    "adjudicatario": "awardee",
    "entidad": "entity",
    "convocatoria": "call",
    "anuncio": "notice",
    "lote": "lot",
    "procedimiento": "procedure",
    "vigente": "current",
    "ministerio, comunidad autónoma o ayuntamiento": "administration",
}

RULES = (
    'Answer only with a JSON object {"explanation": ..., "sql": ...}.',
    "sql is ONE PostgreSQL 16 query that starts with SELECT or WITH, or null if the data"
    " cannot answer the question.",
    "explanation says what the query does, in the language of the question; it never gives"
    " figures, because you write it before the rows exist.",
    "In a question in Spanish,"
    f" {', '.join(f'{spanish} is {english}' for spanish, english in QUESTION_WORDS.items())}."
    " Grantors and beneficiaries belong to grants; buyers and awardees, to contracts.",
    "Almost every question needs one relation: pick the one whose row is what is counted or"
    " added up, and filter it. Do not join relations or write WITH if one is enough.",
    "An organisation or call given by its name is found with its search function, never by"
    f" comparing the name with =. Grantor: {HOW_TO_SEARCH['grantors']}."
    f" Beneficiary: {HOW_TO_SEARCH['beneficiary']}."
    " Call: call_id IN (SELECT call_id FROM search_calls('text'))."
    f" Buyer: {HOW_TO_SEARCH['buyers']}. Awardee: {HOW_TO_SEARCH['awardee']}."
    f" Department: {HOW_TO_SEARCH['department']}."
    " Words inside a name or a title: ILIKE '%word%'.",
    "To rank organisations over all the data, use their *_totals relation. With a filter,"
    " group by their id or NIF, show max(name) and leave out the null NIF. Order every"
    " ranking with DESC NULLS LAST and LIMIT.",
    "How many of a total, or which part of it, takes two columns over the same rows:"
    " count(*) FILTER (WHERE condition) AS part, count(*) AS total, or the same with sum.",
    "A question about one figure returns one row: no GROUP BY, ORDER BY or LIMIT.",
    "How good or complete the data are is read from v_coverage (numerator, denominator),"
    " by ledger and figure, with day_window IS NULL, except"
    f" {' and '.join(PERIOD_FIGURES)}, which only come per window ('YYYY-MM' and 'YYYY-MM-DD')."
    f" Contract figures: {'; '.join(COVERAGE_FIGURES['contracts'])}."
    f" Grant figures: {'; '.join(COVERAGE_FIGURES['grants'])}.",
    "Grants and contracts are two ledgers: never add a figure of one to a figure of the other.",
    "The data hold what was awarded, to whom and when. They do not hold payments, bids, bidders,"
    " salaries, staff, people in charge, politics, execution or forecasts: sql is null.",
)

#: Today's prompt: `fingerprint` of the schema text the chat reads on a migrated database with
#: `demo_roles.sql`, and the examples. A database test fails when a rule, a description, a
#: column of a chat view or an example changes it. The baked model's name carries it.
FINGERPRINT = "8491e7a547c4"

_DATA_PACKAGE = "boe_agent.data"
_EXAMPLES_NAME = "prompt_examples.csv"


@dataclass(frozen=True)
class Example:
    question: str
    sql: str | None
    explanation: str


def load_examples(*, path: Path | None = None) -> tuple[Example, ...]:
    """The rows of `prompt_examples.csv` (`question,sql,explanation`); an empty `sql` is
    `None`. Raises `ValueError` if a column or a field is missing or left over."""
    text = (path.read_text(encoding="utf-8") if path is not None else
            resources.files(_DATA_PACKAGE).joinpath(_EXAMPLES_NAME).read_text(
                encoding="utf-8"))
    reader = csv.DictReader(io.StringIO(text))
    if reader.fieldnames != ["question", "sql", "explanation"]:
        raise ValueError(f"{_EXAMPLES_NAME}: columns {reader.fieldnames}")
    examples = []
    for f in reader:
        if None in f or None in f.values():
            raise ValueError(f"{_EXAMPLES_NAME}, line {reader.line_num}: "
                             "missing or extra fields")
        examples.append(Example(f["question"].strip(), f["sql"].strip() or None,
                                f["explanation"].strip()))
    return tuple(examples)


def _system(schema_text: str) -> str:
    """The system message. It names no period: the data says which months are loaded, and a
    period here would force a new bake after every load."""
    rules = "\n".join(f"- {rule}" for rule in RULES)
    return (
        "You translate questions about Spanish public spending into PostgreSQL SQL. There are"
        " two ledgers: grants (subsidies, BDNS) and contracts (BOE, section 5A). The rows of"
        " v_coverage that have a window say which months are loaded"
        f" ({', '.join(PERIOD_FIGURES)}).\n\nRules:\n{rules}\n\n"
        f"Schema (relation — what a row is; columns):\n{schema_text}"
    )


def messages(schema_text: str, examples, question: str) -> list[Message]:
    """The system message, each example as question and answer, and the question."""
    output = [Message("system", _system(schema_text))]
    for e in examples:
        output.append(Message("user", e.question))
        output.append(Message("assistant", json.dumps(
            {"explanation": e.explanation, "sql": e.sql}, ensure_ascii=False)))
    output.append(Message("user", question))
    return output


#: The longest error sent back to the model. A Postgres error can repeat the whole query with
#: its hint; the model sees its own output and this text, never a row.
MAX_ERROR_LENGTH = 400


def retry(raw: str, error: str) -> list[Message]:
    """The two messages added for the only retry; `error` is cut at `MAX_ERROR_LENGTH`
    characters with `…`."""
    if len(error) > MAX_ERROR_LENGTH:
        error = error[:MAX_ERROR_LENGTH] + "…"
    return [
        Message("assistant", raw),
        Message("user", f"That answer failed: {error}. Fix it and answer with the same JSON."),
    ]


def fingerprint(schema_text: str, examples) -> str:
    """Twelve hex digits of the sha256 of what the model always reads."""
    h = hashlib.sha256(_system(schema_text).encode("utf-8"))
    for e in examples:
        h.update(json.dumps([e.question, e.sql, e.explanation],
                            ensure_ascii=False).encode())
    return h.hexdigest()[:12]


class DifferentPrompt(ValueError):
    """The model has a baked prompt other than the one the app would send."""


def baked_prefix(system: str, model_messages, schema_text: str, examples) -> int:
    """How many of the first messages of `messages(...)` the model already carries.

    0 without `model_messages`, whatever its `system`, which the app's replaces;
    `1 + 2 × examples` when both equal the app's; anything else raises `DifferentPrompt`
    with the expected fingerprint.
    """
    brought = list(model_messages)
    if not brought:
        return 0
    expected = messages(schema_text, examples, "")[:-1]
    if [Message("system", system), *brought] != expected:
        raise DifferentPrompt(
            "the model carries a prompt other than the app's (fingerprint"
            f" {fingerprint(schema_text, examples)}):"
            " bake it again with `python -m boe_agent.commands.modelfile`")
    return len(expected)


def _literal(text: str) -> str:
    """A multi-line Modelfile literal; three quotes in a row would close it."""
    if '"""' in text:
        raise ValueError("the text contains three quotes in a row: it does not fit in a"
                         " Modelfile literal")
    return f'"""{text}"""'


def modelfile(base: str, schema_text: str, examples, *, num_ctx: int, num_predict: int) -> str:
    """The Modelfile that bakes the prompt into a model derived from `base`: the system
    message as `SYSTEM`, each example as a `MESSAGE` and the options as `PARAMETER`.
    Raises `ValueError` if a text holds three double quotes in a row."""
    prefix = messages(schema_text, examples, "")[:-1]
    lines = [
        f"# Frozen prompt of the demo, fingerprint {fingerprint(schema_text, examples)};"
        " generated by boe_agent.commands.modelfile.",
        "# A Modelfile stores no KV cache: it fixes the prompt and the options, nothing else.",
        f"FROM {base}",
        f"PARAMETER num_ctx {num_ctx}",
        "PARAMETER temperature 0",
        f"PARAMETER num_predict {num_predict}",
        f"SYSTEM {_literal(prefix[0].content)}",
    ]
    lines += [f"MESSAGE {m.role} {_literal(m.content)}" for m in prefix[1:]]
    return "\n".join(lines) + "\n"


def baked_name(base: str, fingerprint: str) -> str:
    """`boe-demo-<base in lower case, without :latest or punctuation>:<fingerprint>`."""
    clean = re.sub(r"[^a-z0-9]", "", base.lower().removesuffix(":latest"))
    return f"boe-demo-{clean}:{fingerprint}"
