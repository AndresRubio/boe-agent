# Coding standards

A reviewer reads this file next to a diff and reports every hit. It holds the judgement no linter can make. ruff, mypy and the tests own everything mechanical, and [AGENTS.md](AGENTS.md) owns the repository's rules.

## Claims name their proof

Every factual claim a diff adds, about the data, a tool or what a test covers, names the command or file that proves it, or says it is unmeasured. Read or run that proof. A test name is a claim, and its assertions are the proof.

A docstring once said the database held no contact details to mask. 49 of the 51 BOE fixtures contained an `@`.

## Completeness words match the evidence

"Every", "all", "cannot" and "never" match the evidence listed next to them. Count what it covers and compare.

## Comments say what the code cannot

A comment holds the reason for a choice, a rule from outside the code, what breaks when the line changes, or a gap left open on purpose. For each comment line, ask what a maintainer would lose without it. Report the line when the answer is nothing.

- A module docstring says what the module is for in a sentence or two, then its invariants.
- A function docstring opens with what the function returns or does. After that come the errors a caller must handle and, in `db/`, who owns the transaction.
- A test's name says what it checks. Its docstring adds only what the name cannot say, such as why its data can make it fail.
- History belongs to git. A comment carries no account of what the code did before and no unit or review code.
- No list of callers. `grep` finds them, and the list goes stale.

Look twice at a comment over 3 lines, a function docstring over 6 or a module docstring over 12. Reasoning that needs a paragraph belongs in `docs/`. `uv run python -m tests.support.same_code BASE` proves that a change touches comments only.

## Every branch of a mask or validator has a test

Each alternative, lookaround and branch of a new regex or sanitizer has a test that goes red without it. Probe it with `tests/support/mutate.py`. A mutation that survives means a missing test or dead code.

## Exception text stays out of events and rows

A `psycopg.Error` message can quote a database row or carry the connection string. When a broad `except` writes the exception's text to an event or a stored row, record a psycopg error as its class and SQLSTATE, and have a test raise one with a marker and check the marker is absent.

## Rows close only on a stated fact

When a diff closes, withdraws or resolves stored rows because a parser raised or returned a signal, list every input that produces the signal. Rows close only on an input that states the fact, such as a notice whose kind says it awards nothing. A missing tag, an empty field, an unknown value or a cut-off document closes nothing, and a test feeds each of them and checks the current rows stay.

One change closed all the contracts of any notice that lacked a tag. Two reviews missed it.

## The docs move with the behaviour

Search `docs/` for each function, table, column or rule whose behaviour a diff changes. A page the diff makes false changes in the same diff.

## No unused branches

No handling for a data shape the code never produces, and no option nobody passes. A branch that only a test reaches, by patching the producer, is one of these.
