"""Reads a migration as text, to tie the code to what the schema actually says.

One module, because two copies of the same SQL cutting logic agree until the day one is
fixed and the other is not. Standard library only.
"""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]

#: What `constraints_mentioning` returns for a guard written inline on a column, without
#: `CONSTRAINT name`. PostgreSQL accepts it and names it itself, so it cannot be listed.
NO_NAME = "<unnamed inline guard on a column>"


def constraint_definition(constraint: str) -> tuple[str, str]:
    """`(sql, name)` of the last migration that declares `constraint`: its text, and the name it
    has there, which is the older one when a later migration renamed it.

    None declaring it is a failure: a skip would leave the constant unchecked with exit 0.
    """
    name = re.escape(constraint)
    declared = re.compile(rf"(?<!RENAME )\bCONSTRAINT\s+{name}\b")
    renamed = re.compile(rf"\bRENAME CONSTRAINT\s+(\w+)\s+TO\s+{name}\b")
    for file in sorted((ROOT / "migrations").glob("*.sql"), reverse=True):
        sql = file.read_text(encoding="utf-8")
        clean = without_comments(sql)
        if declared.search(clean):
            return sql, constraint
        if match := renamed.search(clean):
            return constraint_definition(match[1])
    raise AssertionError(
        f"no migration in migrations/ declares CONSTRAINT {constraint!r}. A test compares "
        f"it with the Python constant that mirrors it, so its absence is a failure"
    )


def without_comments(sql: str) -> str:
    """`sql` without its `--` line comments, keeping the line breaks.

    The comments quote patterns and constraint names, which would count as schema. A `--`
    after an odd number of quotes on its line is inside a string. No `/* */` support.
    """
    kept = []
    for line in sql.split("\n"):
        cutoff = None
        for pos in range(len(line) - 1):
            if line[pos : pos + 2] == "--" and line.count("'", 0, pos) % 2 == 0:
                cutoff = pos
                break
        kept.append(line if cutoff is None else line[:cutoff])
    return "\n".join(kept)


def constraint_body(sql: str, name: str) -> str:
    """The SQL of constraint `name`, from its name to the next `CONSTRAINT`, without comments.

    A fixed window would take in part of the next constraint. Raises `AssertionError`
    when the constraint is not there, so a missing guard never passes.
    """
    clean = without_comments(sql)
    marker = f"CONSTRAINT {name}"
    assert marker in clean, f"there is no {marker!r} in the SQL (outside comments)"
    rest = clean[clean.index(marker) + len(marker) :]
    following = rest.find("CONSTRAINT ")
    return rest if following == -1 else rest[:following]


#: An object's name as a `CREATE` or `DROP` may write it: bare or with `public.`, quoted
#: or not.
OBJECT_NAME = r'(?:"?public"?\s*\.\s*)?"?{}"?(?![\w$])'

_VIEW_MARKER = r"CREATE\s+(?:OR\s+REPLACE\s+)?(?:MATERIALIZED\s+)?VIEW\s+(?:IF\s+NOT\s+EXISTS\s+)?" + OBJECT_NAME
_VIEW_DROP = r"\bDROP\s+(?:MATERIALIZED\s+)?VIEW\s+(?:IF\s+EXISTS\s+)?"


def _statement_end(sql: str, since: int = 0) -> int:
    """The position of the first `;` from `since` outside a `'...'` literal or a `$tag$`
    body, or `len(sql)`. `sql` comes without comments."""
    pos = since
    while pos < len(sql):
        character = sql[pos]
        if character == "'":
            closure = sql.find("'", pos + 1)
            pos = len(sql) if closure == -1 else closure + 1
            continue
        label = re.match(r"\$\w*\$", sql[pos:]) if character == "$" else None
        if label:
            closure = sql.find(label.group(0), pos + len(label.group(0)))
            pos = len(sql) if closure == -1 else closure + len(label.group(0))
            continue
        if character == ";":
            return pos
        pos += 1
    return len(sql)


def _last_creating(creation_marker: str, drop_match: str, name: str, kind: str) -> Path:
    """The highest numbered migration whose last mention of `name` creates it.

    A later `DROP` is a failure, like no definition at all. A `DROP ... CASCADE` of
    something it depends on is invisible here (`tests/db/test_live_definitions.py`).
    """
    creates = re.compile(creation_marker.format(re.escape(name)), re.IGNORECASE)
    named = re.compile(OBJECT_NAME.format(re.escape(name)), re.IGNORECASE)
    happenings: list[tuple[Path, str]] = []
    for sql in sorted((ROOT / "migrations").glob("*.sql")):
        clean = without_comments(sql.read_text(encoding="utf-8"))
        in_file = [(m.start(), "CREATE") for m in creates.finditer(clean)]
        for m in re.finditer(drop_match, clean, re.IGNORECASE):
            # A DROP's list reaches its `;`: `DROP VIEW a, b CASCADE`.
            listing = clean[m.end() : _statement_end(clean, m.end())]
            if any(named.match(item.strip()) for item in listing.split(",")):
                in_file.append((m.start(), "DROP"))
        happenings += [(sql, happening) for _, happening in sorted(in_file)]
    assert happenings, (
        f"no migration in migrations/ declares the {kind} {name!r}. A test compares its body "
        f"with the Python constant that mirrors it, so its absence is a failure"
    )
    last_file, last_happening = happenings[-1]
    assert last_happening == "CREATE", (
        f"{last_file.name} drops the {kind} {name!r} and nothing creates it again: "
        f"what is compared is no longer in the schema"
    )
    return last_file


def last_migration_with_view(view_name: str) -> Path:
    """The highest numbered migration that declares the view `view_name`. Fails when none
    does or the last one drops it."""
    return _last_creating(_VIEW_MARKER, _VIEW_DROP, view_name, "view")


def view_body(sql: str, view_name: str) -> str:
    """The SQL of view `view_name`, from its name to the closing `;`, without comments.
    Raises `AssertionError` when the view is not there."""
    clean = without_comments(sql)
    marker = re.search(_VIEW_MARKER.format(re.escape(view_name)), clean, re.IGNORECASE)
    assert marker is not None, f"there is no view {view_name!r} in the SQL (outside comments)"
    return clean[marker.end() : _statement_end(clean, marker.end())]


_FUNCTION_MARKER = r"CREATE\s+(?:OR\s+REPLACE\s+)?FUNCTION\s+" + OBJECT_NAME
_FUNCTION_DROP = r"\bDROP\s+FUNCTION\s+(?:IF\s+EXISTS\s+)?"


def last_migration_with_function(function: str) -> Path:
    """The highest numbered migration that declares `function`, as for a view. Dropping
    any overload counts as dropping it."""
    return _last_creating(_FUNCTION_MARKER, _FUNCTION_DROP, function, "function")


def function_body(sql: str, function: str) -> str:
    """The SQL inside `function`'s `$$ ... $$`, without comments.

    It ends at the closing `$$` because a function body holds its own `;`. Raises
    `AssertionError` when the function is missing or its body is not closed.
    """
    clean = without_comments(sql)
    marker = re.search(_FUNCTION_MARKER.format(re.escape(function)), clean, re.IGNORECASE)
    assert marker is not None, f"there is no function {function!r} in the SQL (outside comments)"
    rest = clean[marker.end() :]
    opening = rest.find("$$")
    assert opening != -1, f"the function {function!r} does not open its body with `$$`"
    closure = rest.find("$$", opening + 2)
    assert closure != -1, f"the `$$` opening the body of {function!r} is never closed"
    return rest[opening + 2 : closure]


def constraint_literals(sql: str, name: str) -> list[str]:
    """The single quoted strings in that constraint's body, in order."""
    return re.findall(r"'([^']*)'", constraint_body(sql, name))


def generated_column_body(sql: str, column_name: str) -> str:
    """The SQL inside `column_name`'s `GENERATED ALWAYS AS ( ... )`, without comments.

    A generated column can hold a copy of a Python constant, which only its text shows.
    Parentheses are counted up to the matching one. Raises `AssertionError` when the
    column is missing or not generated.
    """
    clean = without_comments(sql)
    marker = re.search(
        rf"^\s*{re.escape(column_name)}\s+[^\n]*?GENERATED\s+ALWAYS\s+AS\s*\(",
        clean,
        re.MULTILINE,
    )
    assert marker is not None, (
        f"there is no generated column {column_name!r} in the SQL (outside comments)"
    )
    depth = 0
    for pos in range(marker.end() - 1, len(clean)):
        if clean[pos] == "(":
            depth += 1
        elif clean[pos] == ")":
            depth -= 1
            if depth == 0:
                return clean[marker.end() : pos]
    raise AssertionError(f"the `GENERATED ALWAYS AS (` of {column_name!r} is never closed")


def generated_column_literals(sql: str, column_name: str) -> list[str]:
    """The single quoted strings in `column_name`'s generated expression, in order."""
    return re.findall(r"'([^']*)'", generated_column_body(sql, column_name))


def constraints_mentioning(sql: str, character: str) -> set[str]:
    """The names of the constraints, views and functions with `character` in a string literal.

    Any operator counts, not only `NOT LIKE`, because what makes a mask guard is that the
    mask character appears in it. A literal outside all three, such as an inline column
    `CHECK`, comes out as `NO_NAME`. Comments are removed first.
    """
    clean = without_comments(sql)
    markers = list(
        re.finditer(
            r"CONSTRAINT\s+(\w+)"
            r"|CREATE\s+(?:OR\s+REPLACE\s+)?VIEW\s+(\w+)"
            r"|CREATE\s+(?:OR\s+REPLACE\s+)?FUNCTION\s+(\w+)",
            clean,
            re.IGNORECASE,
        )
    )
    found = set()

    def _mentions(fragment: str) -> bool:
        return any(
            character in literal for literal in re.findall(r"'([^']*)'", fragment)
        )

    if _mentions(clean[: markers[0].start()] if markers else clean):
        found.add(NO_NAME)
    for i, match in enumerate(markers):
        end_at = markers[i + 1].start() if i + 1 < len(markers) else len(clean)
        region = clean[match.end() : end_at]
        if match.group(2) is not None:
            # A view ends at its `;`. Whatever follows is not its own.
            cutoff = region.find(";")
            if cutoff != -1:
                region, leftover = region[: cutoff + 1], region[cutoff + 1 :]
                if _mentions(leftover):
                    found.add(NO_NAME)
        elif match.group(3) is not None:
            # A function ends at the first `;` after the `$$` that closes its body, which
            # need not follow it directly: `$$ LANGUAGE sql STABLE;`.
            opening = region.find("$$")
            closure = region.find("$$", opening + 2) if opening != -1 else -1
            cutoff = region.find(";", closure + 2) if closure != -1 else -1
            if cutoff != -1:
                region, leftover = region[: cutoff + 1], region[cutoff + 1 :]
                if _mentions(leftover):
                    found.add(NO_NAME)
        if _mentions(region):
            found.add(
                match.group(1) or match.group(2) or match.group(3)
            )
    return found

