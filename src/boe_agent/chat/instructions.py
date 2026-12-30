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

#: How an awardee is searched by name: a substring of the normalized text, which keeps the
#: spellings without a NIF and the name of a UTE (`search_awardees` would lose them).
AWARDEE_PREDICATE = (
    "normalize_search(awardee_raw) LIKE '%' || normalize_search('text') || '%'"
)

#: The money of a set of lots: `lot_amount` repeats on every awardee of a lot, and only the
#: row that represents the lot counts it.
LOTS_SUM = "sum(lot_amount) FILTER (WHERE represents_lot)"

#: How each kind of name is searched. `sql_review` repeats these forms when it sends back a
#: query that compares a name as it is.
HOW_TO_SEARCH = {
    "grantors": "v_grant_rollup r JOIN search_grantors('text') b ON b.id = r.grantor_id",
    "beneficiary": "JOIN search_entities('text') e ON e.nif = beneficiary_nif",
    "buyers": "search_buyers('text'), which gives buyer_nif",
    "awardee": f"{AWARDEE_PREDICATE}, which ignores case and accents",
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
}

RULES = (
    'Answer only with a JSON object {"sql": ..., "explanation": ...}.',
    "sql is ONE PostgreSQL 16 query that starts with SELECT or WITH, or null if the data"
    " cannot answer the question.",
    "explanation says what the query does, in the language of the question; it never gives"
    " figures, because you write it before the rows exist.",
    "In a question in Spanish,"
    f" {', '.join(f'{spanish} is {english}' for spanish, english in QUESTION_WORDS.items())}."
    " Grantors and beneficiaries belong to grants; buyers and awardees, to contracts.",
    "The current rows are those with valid_to IS NULL; the views already apply that.",
    "The money of a grant is aid_equivalent.",
    "The contract money of an awardee is sum(own_amount); that of a set of lots (by buyer,"
    f" procedure, type or date) is {LOTS_SUM},"
    " or with WHERE represents_lot. Without that filter lot_amount is never added up: it"
    " repeats on every awardee of the lot, and a shared lot would count once for each.",
    "A name is never compared as it is with = or LIKE: the sources write it in capitals, in"
    f" lower case or abbreviated. Grantor: {HOW_TO_SEARCH['grantors']}."
    f" Beneficiary: {HOW_TO_SEARCH['beneficiary']}. Call:"
    f" search_calls('text'), which gives call_id. Buyer: {HOW_TO_SEARCH['buyers']}."
    f" Awardee: {HOW_TO_SEARCH['awardee']}.",
    "procedure_raw (and procedures_raw of v_metric_procedure) and contract_type_raw"
    " are closed lists: they are compared with = and their exact value ('Abierto', 'Negociado sin"
    " publicidad', 'Servicios'…). Free text (description, call_title…) is compared with"
    " ILIKE.",
    "Use only the columns the schema gives each relation. grants has no"
    " grantor_id (v_grant_rollup does); the v_metric_* views carry no names: a"
    " grantor_id is named by joining it to grantors.id, a key to entities.key.",
    "When grouping or ranking by a key (NIF, id), drop the null key with WHERE … IS NOT"
    " NULL and order with DESC NULLS LAST.",
    "A proportion is given with its two figures, the part and the total; the ratio goes beside"
    " them if asked for, never alone.",
    "How many of a total have a defect is read from v_coverage (numerator, denominator),"
    " by ledger and figure; the total is the row with day_window IS NULL, except"
    f" {' and '.join(PERIOD_FIGURES)}, which only come per window. Do not recompute it."
    f" Contract figures: {'; '.join(COVERAGE_FIGURES['contracts'])}."
    f" Grant figures: {'; '.join(COVERAGE_FIGURES['grants'])}.",
    "A grant is dated by grant_date, the day it was awarded; a contract, by"
    " the day the BOE published its notice (v_published_notice.day, joined by"
    " document_id), because the notice does not carry the day of the award: the same month is"
    " not the same event in the two ledgers.",
    "A month in text is written 'YYYY-MM', year and month in digits: month of"
    " v_publication_delay, v_metric_month_end and v_swept_windows, and day_window of"
    " v_coverage in windows of the month swept; the other windows are days, 'YYYY-MM-DD'.",
    "Grants and contracts are two ledgers: never add a figure of one to a figure of the other.",
    "The v_metric_* views already apply their rules: use them when they answer the question.",
    "Limit lists to what is asked for, with LIMIT.",
)

#: Today's prompt: `fingerprint` of the schema text the chat reads on a migrated database with
#: `demo_roles.sql`, and the examples. A database test fails when a rule, a description, a
#: column of a chat view or an example changes it. The baked model's name carries it.
FINGERPRINT = "81f5f46e7994"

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
            {"sql": e.sql, "explanation": e.explanation}, ensure_ascii=False)))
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
