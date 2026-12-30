"""The check of the model's SQL before it runs.

Mostly a courtesy that gives a clear message: the barrier is the `boe_demo_chat` role, and
the model's SQL always runs as a prepared statement, which takes no second command. So SQL is
not parsed here: a `;` inside a literal is refused too, and a writing CTE passes.

The exception is `BANNED_FUNCTIONS`: on RDS the administrator is not a superuser and the
REVOKEs of `demo_roles.sql` on `pg_catalog` do not apply, so for those this check is the
only barrier.
"""

import re

#: Functions the model's SQL may not name anywhere in its text: the 29 of `pg_catalog` that
#: `demo_roles.sql` takes from PUBLIC, and two that run SQL written in a string. A test checks
#: the list covers everything the file revokes.
BANNED_FUNCTIONS = (
    "set_config", "pg_terminate_backend", "pg_cancel_backend", "pg_logical_emit_message",
    "cursor_to_xml", "cursor_to_xmlschema", "database_to_xml", "database_to_xml_and_xmlschema",
    "database_to_xmlschema", "query_to_xml", "query_to_xml_and_xmlschema", "query_to_xmlschema",
    "schema_to_xml", "schema_to_xml_and_xmlschema", "schema_to_xmlschema", "table_to_xml",
    "table_to_xml_and_xmlschema", "table_to_xmlschema",
    "pg_advisory_lock", "pg_advisory_lock_shared", "pg_advisory_unlock",
    "pg_advisory_unlock_all", "pg_advisory_unlock_shared", "pg_advisory_xact_lock",
    "pg_advisory_xact_lock_shared", "pg_try_advisory_lock", "pg_try_advisory_lock_shared",
    "pg_try_advisory_xact_lock", "pg_try_advisory_xact_lock_shared",
    "ts_stat", "ts_rewrite",
)

_COMMENT_PATTERN = re.compile(r"\A\s*(?:--[^\n]*(?:\n|\Z)|/\*.*?\*/)", re.S)
_START = re.compile(r"\A(?:(?:select|with)\b|\()", re.I)
#: What PostgreSQL allows inside an unquoted name, so a banned name only counts when it is not
#: part of another. No `$`: next to a banned name it belongs to a dollar-quoted string
#: (`$a$set_config$a$`).
_NAME_LETTER = r"[A-Za-z0-9_]"
_BANNED = re.compile(
    rf"(?<!{_NAME_LETTER})({'|'.join(BANNED_FUNCTIONS)})(?!{_NAME_LETTER})", re.I)
#: `U&"…"` and `U&'…'` spell any name or string with escapes: `U&"\0073et_config"`.
_UNICODE = re.compile(rf"(?<!{_NAME_LETTER})u&[\"']", re.I)


class Rejection(Exception):
    """A query the check does not let through; `rule` says which rule."""

    def __init__(self, rule: str):
        super().__init__(rule)
        self.rule = rule


def run_check(sql: str) -> str:
    """`sql` without leading comments and spaces and without a final `;`, if it is one statement
    starting with `SELECT`, `WITH` or `(`. Raises `Rejection` otherwise, or if it names a
    function of `BANNED_FUNCTIONS` or writes with `U&`."""
    text = sql
    while (m := _COMMENT_PATTERN.match(text)):
        text = text[m.end():]
    text = text.strip()
    if text.endswith(";"):
        text = text[:-1].rstrip()
    if not text:
        raise Rejection("the query is empty")
    if ";" in text:
        raise Rejection("more than one statement")
    if not _START.match(text):
        raise Rejection("does not start with SELECT, WITH or (")
    if _UNICODE.search(text):
        raise Rejection("writes a name or a string with U&, which can spell any function")
    if (banned := _BANNED.search(text)):
        raise Rejection(f"names {banned.group(1).lower()}, a function the demo does not allow")
    return text
