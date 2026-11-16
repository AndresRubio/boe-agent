# CODING_STANDARDS.md

A review agent reads this file when reviewing a diff. It holds the judgement calls no linter can make; ruff, mypy and the tests own everything mechanical, and `AGENTS.md` owns the repository's rules. Check a diff against each rule below and report every hit.

## Factual claims

Every factual claim a diff adds to a doc, docstring, comment or test name (about the data, a tool's behaviour, or what a test covers) names the command or file that proves it, or says in words that it is unmeasured. A test name's proof is its assertions. Run or read that proof for each claim.

Example, 2026-11-03: a docstring and a PROGRESS section said the database holds no contact details to mask, while 49 of 51 BOE XML fixtures contain `@`. A recommendation against a library rested on behaviour nobody had run, and the docs page that was read did not cover it. Example, 2026-11-04: `test_un_trozo_dice_cuantos_tests_deja_fuera` only looked for the word `deselected`, and a mutation that reported the wrong count survived.

## Completeness words

"Every", "all", "cannot", "never" and "no false positives" in a report or a PROGRESS section match the evidence listed next to them. Count what the evidence covers and compare it with the word.

Example, 2026-11-03: a report said "every form" for a live check whose question held six of the forms. Another said "no false positives" about a sweep with 622 changes outside the files it had looked at closely, most of them never read. Example, 2026-11-04: a PROGRESS section said a loaded runner "cannot" cut a retry that still had a 10 s limit, and nothing had measured it.

## Mask and validator tests

Every lookaround, alternative and branch of a new regex or sanitizer has a test that goes red without it. Probe each one with `tests/apoyo/mutar.py` (`uv run python -m tests.apoyo.mutar FICHERO VIEJO NUEVO -- tests/x.py -q`). A survivor means a missing test or dead code.

Example, 2026-11-03: an IBAN pattern's left border and a `.upper()` that did nothing both survived.

## Exception text in events and rows

When a broad `except` (`Exception`, or any base a `psycopg.Error` inherits) writes the exception's text into an event's `campos` or a stored row, check what a `psycopg.Error` would put there. Its message can quote a database row or carry the DSN (`comandos/registro.py`), and `AGENTS.md` bars a psycopg message from events. Record a psycopg error as its class and SQLSTATE only, and have a test raise one with a marker in its message and assert the marker is absent.

Example, 2026-11-12: the new `except Exception` of `cola procesar` copied `describir(exc)` into the `cola.trabajo` event and the queue row, so a psycopg error's message reached both (pull request 2, fixed in `bfa0d1d` with its test). The task review missed it, and the whole-branch review found it.

## Rows closed on a parser's signal

When a diff closes, retires, tombstones or resolves stored rows because a parser raised or returned a signal, list every input that produces that signal: find each raise or return site and read its condition. Rows close only on an input that states the fact the closure records, such as a modality that names a tender. A missing tag, an empty field, an unknown value or a cut-off document closes nothing, because `AGENTS.md` treats a suspiciously empty result as an error state, and a test feeds each of those inputs and asserts the current rows stay. The pipeline's shrink gate lets a wrong closure through: `menguadas` in `comandos/proyeccion_de_corrida.py` subtracts each source's `cerradas_del_resumen` (`comandos/fuentes_de_corrida.py`: BOE's `retirados`, BDNS's `lapidas`), so closures counted there never mark a ledger as shrunk, and the run can still publish (`_resultado` in `comandos/tuberia.py`).

Example, 2026-11-16: the RV-2 and R-9 fixes resolved quarantine rows and retired contracts whenever `anuncios.parsear` raised `NoEsUnaFormalizacion`, and it raised that for a missing or empty `<modalidad>` tag as well, so one announcement without the tag would have retired all its contracts. The author missed it twice and so did the first review; the second review found it (PROGRESS §106, fixed with `MODALIDADES_SIN_ADJUDICACION`).

## Specs that describe the old behaviour

`AGENTS.md` makes `docs/superpowers/specs/` the source of truth, so a spec that still describes what the diff changed will lead the next agent to change the code back. For each behaviour the diff changes, search the specs for the function, table, column or rule it touches and read every hit, in other units' designs as well as the one the diff implements. A spec the diff makes false gets a dated note in the same diff, placed where the old text sits and naming the unit, as in `*(Added 2026-11-16, PROGRESS.md §106, R-9.)*`. Plans under `docs/superpowers/plans/`, `PROGRESS.md` sections and the dated measurements in `hechos-medidos.md` record their own date and stay as written.

Example, 2026-11-16: R-9 made `cerrar_ausentes` close every current contract of an announcement whose modality says it awards nothing. The S9c design (`2026-10-01-unidad-s9c-varios-adjudicatarios-design.md`) lists each case in which that function closes rows, and the diff left it without the new one. R-9 had no design of its own, and the gap was found only because the review prompt named S9c.

## Unused branches

The YAGNI rule in `AGENTS.md` also covers branches no current caller reaches, such as handling for a data shape the code never produces. A branch that only a test reaches by patching the producer is such a branch.

Example, 2026-11-03: a helper recursed into lists although every field of the log line is flat, and its test had to monkeypatch the producer to reach that code.
