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

## Unused branches

The YAGNI rule in `AGENTS.md` also covers branches no current caller reaches, such as handling for a data shape the code never produces. A branch that only a test reaches by patching the producer is such a branch.

Example, 2026-11-03: a helper recursed into lists although every field of the log line is flat, and its test had to monkeypatch the producer to reach that code.
