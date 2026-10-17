# Cited working notes — what tracked files cite in `.superpowers/`

`.superpowers/` is ignored by git (`.gitignore`). It is the Superpowers plugin's scratch area:
one folder per unit built with subagent-driven development, under `.superpowers/sdd/`,
holding the unit's plan, the coordinator's measurements, each task's brief and report, and
every review. What is meant to last is in `docs/superpowers/`.

Specs, migrations and tests still cite those notes: by path
(`.superpowers/sdd/unidad-5-entidades/PLAN.md`), by bare name (`_medido.md` §4.3, `PLAN.md`
§O1) and by finding id (integration I-6, branch review m-14). A clone has none of them.
`PROGRESS.md` §14b counted sixteen such citations on 2026-09-14 and moved unit 6's decisions
into PROGRESS; the review of 2026-10-15 listed the rest as E9 (`../specs/pendientes.md`).
The frozen migrations cannot be edited, so instead of rewriting the citations, this
folder copies what they cite (some 400 of them). Copied 2026-10-16, PROGRESS §53.

## Resolving a citation

- A path `.superpowers/sdd/<unit>/<note>` resolves at `<unit>/<note>` here.
- For a bare name or id, the table below says which unit's note it means. Every copy lists,
  under each excerpt, the tracked lines that cite it (`Cited by:`), so `git grep` on a copy
  finds the citations too.
- A copy holds either the whole note or only the cited passages; its header says which.

| Cited as | In | Copy |
|---|---|---|
| `PLAN.md` D1–D7; D-1, D-2, D-5–D-7 (the coordinator's answers); §O1, O1.1–O1.3, §O2 (the owner's decisions); I-6's note widening O1.3 to the K/L/M superset (plan lines 247–257) | specs, `0008`, unit 5's tests and fixtures | `unidad-5-entidades/PLAN.md` |
| D-1 "open", D-6 "left unmapped", D-7 "open" (the questions themselves) | specs, `0016`, `src/boe_agent/datos/tipo_entidad_prefijos.csv` | `unidad-5-entidades/_medido.md`, last section |
| `_medido.md` «La muestra», «Hallazgo fuera de guion», Q1, Q3, Q4 | `0008`, specs, unit 5's tests and fixtures | `unidad-5-entidades/_medido.md` |
| `_medido.md` §4–§4.3, §7.2, §7.3 | `0007`, specs, the `grandesbeneficiarios`, reconciliation and backfill tests | `unidad-6-backfill/_medido.md` |
| `_constraints.md` 1, 2, 6 | `0008`, unit 5's tests and fixtures | `unidad-5-entidades/_constraints.md` |
| `_constraints.md` 1 and «Restricción 2» in `tests/comandos/test_conciliacion.py` | that file | `unidad-6-backfill/_constraints.md` |
| `_lecciones.md`; `_estado-bd.md` | fixtures README; backfill and sweep tests | `unidad-5-entidades/_lecciones.md`; `unidad-6-backfill/_estado-bd.md` |
| unit 6's PLAN ("the PLAN says plainly"; «el PLAN de la unidad» in `test_conciliacion.py`) | a unit 6 feature, `test_conciliacion.py` | `unidad-6-backfill/PLAN.md` |
| `PLAN.md` "The load-bearing design decision", "the history of how counts move" | `0006`, `test_barrido.py`, `test_conteos.py`, PROGRESS | `unidad-3-conteos/PLAN.md` |
| integración / integration I-1–I-7 | `0008`, specs, unit 5's tests and fixtures | `unidad-5-entidades/tarea-integracion-brief.md` (what each item asked) and `tarea-integracion-report.md` (how it closed) |
| revisión de rama (2026-09-13), M-n and m-n | `0008`, specs, fixtures README | `unidad-5-entidades/revision-rama-documentacion.md`; M-5 "eje de costuras" is in `revision-rama-costuras.md`; `0008:602`, which gives no id, is in `arreglo-rama-documentacion-report.md` |
| revisión de dientes (unit 5) | unit 5's tests, `tests/apoyo/migracion_texto.py`, `test_mascara.py` | `unidad-5-entidades/revision-rama-dientes.md` |
| revisión de costuras (also "de la unidad 5" in `0007`) | `0007`, `test_entidades.py`, `test_concesiones_versionadas.py` | `unidad-5-entidades/revision-rama-costuras.md` |
| «la revisión», M-n and m-n, in `tests/db/test_entidades.py` | that file (`:1155` is the teeth review's M-2) | `unidad-5-entidades/revision-tarea-5.md` |
| «ronda de arreglo 1» in `tests/dominio/test_nif.py` | that file | `unidad-5-entidades/revision-tarea-1.md` |
| «revisión» M1–M6 and m1–m5 in `0008` and `test_entidades_esquema.py` | those files | `unidad-5-entidades/revision-tarea-2.md` |
| re-revisión Mayor 1–2, Menor 3–5 | `0008`, `test_entidades_esquema.py`, `test_mascara.py` | `unidad-5-entidades/rerevision-tarea-2.md` |
| «la re-revisión de la tarea 1» | `tests/fixtures/test_poblaciones.py` | `unidad-5-entidades/rerevision-tarea-1.md` (NUEVO-1) |
| unit 3's task 1 review: C1, I1–I6, m1, m6 | `0006`, `test_conteos.py`, PROGRESS | `unidad-3-conteos/revision-tarea-1.md` |
| unit 3's whole-branch review: C1, I1–I3, M1b, m1–m10; its re-review | `test_barrido.py`, `test_conteos.py`, PROGRESS | `unidad-3-conteos/revision-rama-completa.md`, `re-revision.md` |
| unit 4's task 1: the measurement; review C1–C3, I1–I7, m4; re-review N1–N7, R1, R2 | `0007`, `test_concesiones_versionadas_esquema.py` | `unidad-4-l1/tarea-1-brief.md`, `revision-tarea-1.md`, `rerevision-tarea-1.md` |
| unit 4's task 2 re-review (I2) | `test_paginas_redactadas.py`, PROGRESS | `unidad-4-l1/rerevision-tarea-2.md` |
| unit 4's task 3 re-review: N-1, N-3 | `tests/parseo/test_concesiones.py`, PROGRESS | `unidad-4-l1/rerevision-tarea-3.md` |
| unit 4's task 4 review: I-1, re-review rounds 1–3, NUEVO-1–4 | `test_concesiones_versionadas.py` | `unidad-4-l1/revision-tarea-4.md` |
| unit 4's task 5: review I-1–I-4, m-1–m-10; re-review N-1, m-11, m-12 (one note) | `test_proyeccion.py`, PROGRESS | `unidad-4-l1/revision-tarea-5.md` |
| unit 4's whole-branch review: Critical 1–2, Important 3–5, Minor 6–10 | `test_proyeccion.py`, `test_concesiones_versionadas.py`, `0010`, `db/contratos.py`, `test_contratos.py` | `unidad-4-l1/revision-rama-completa.md` |
| unit 4's acceptance review; its mask review's two Minors | `tests/bdd/test_proyeccion.py`, a unit 4 feature; PROGRESS | `unidad-4-l1/revision-aceptacion.md`; `unidad-4-l1/revision-mascara.md` |
| «el hallazgo mayor de la revisión de dientes» (unit 6) | `test_proyeccion.py:3104` | `unidad-6-backfill/revision-c-dientes.md` (H1) |

**One name, three meanings.** `D1` in `PLAN.md` (unit 5: `entidad` is derived, not
versioned) is not PROGRESS §9's audit defect D1 (truncated batches) nor `pendientes.md`'s D1
(code called only by tests). `pendientes.md`'s D-1 is unit 5's D-1.

## How far to trust a copy

- Every excerpt is verbatim. Each was cut by line range and compared byte for byte with its
  source on 2026-10-16: 117 excerpts in 34 notes, no difference.
- **The notes are not frozen records.** They were edited after they were cited. On
  2026-09-16 a rename sweep changed module names in 90 of 146 notes (PROGRESS §14b), so a
  module name in a copy can be newer than the sentence around it; a copy dated 2026-09-16
  was touched that day. Unit 3's `PLAN.md` was corrected after PROGRESS §12 quoted it
  (below).
- No copy holds a natural person's data. Every copied line was read for it, and nothing had
  to be cut.
  The DNI- and NIE-shaped values in the reviews are made-up test values (`12345678Z`,
  `X1234567L`, `K1234567A` …), and `***7919** PERSONA SINTETICA 001` is the committed
  fixture's own synthetic row.
- Two passages are not copied because the source holds NUL bytes: unit 4's
  `revision-tarea-4.md` N-2 and the original NUEVO-1 finding (source lines 258 and 678–721).
  `test_concesiones_versionadas.py:1868` therefore resolves to NUEVO-1's closure, not to the
  finding.

## Citations the copies show to be wrong

These were found while copying and checked against the sources. None is fixed here; `pendientes.md`
E13 holds them. *(2026-10-16, E13 done, PROGRESS §54: each wrong citation in a spec, a
test's docstring or comment, `tests/fixtures/README.md` or PROGRESS is annotated where it
stands, with the old wording kept, and two more "`PLAN.md` D-1" sites with it
(`postproceso/01-derivadas.md`, `storage/00-decisions.md`). Item 4 and `0007`'s half of item 8
are in frozen migrations and stay. Of item 5's three sites only the fixtures README puts
the citation beside the phrase; the two Python docstrings attach `_constraints.md` 1 to the
premise that note does hold, and are left. Item 11 was fixed with E9.)*

1. **"`PLAN.md` D-1" as an open owner decision.** The plan's D-1 only records that the
   curation premise for `V` is refuted. The open question, with options (a)–(d) and the
   `A.I.E.` suffix, is `_medido.md` D-1. Cited this way at
   `postproceso/IMPLEMENTATION-ORDER.md:15`, `postproceso/02-busqueda.md:117` and
   `storage/03-entidades.md:234`; `pendientes.md:85` says its text is in `PLAN.md`.
2. **"open — `PLAN.md` D-7"** (`storage/03-entidades.md:296`). The plan's D-7 decides it: a
   real population, `nifCif=U02560001`. The open wording is `_medido.md` D-7.
3. **The date slip** that `tests/fixtures/README.md:314` says the plan carries (`2026-11-20`)
   is corrected in the plan, which records the slip under «El coordinador se equivocó».
4. **23,922** is placed in «La muestra» by `0008:41`–`43`; it is in Q4.
5. **«en la duda, persona»** is quoted beside `_constraints.md` 1 (`tests/fixtures/README.md:400`,
   `guarda_persona_fisica.py:79`, `test_poblaciones.py:225`); neither unit's
   `_constraints.md` has the phrase.
6. **`_constraints.md` 6 for the duty to say where a test population comes from**
   (`test_entidades.py:12`, `test_entidades_esquema.py:15`): rule 6 is about denominators;
   that duty is in the same note's «El defecto de la casa» and in the plan's opening risk.
7. **"cuatro de ellos permanentes"** (`test_entidades.py:2341`): the seams review's table
   marks three of the five paths permanent.
8. **"Añadida por la revisión de costuras"** (`0007:210`, `test_concesiones_versionadas.py:2700`):
   the review was read-only and proposed the fix in `_revisar_escribible` or `_resolver`;
   the CHECK in `0007` was the fix round's choice.
9. **"mediana ~841 filas/día, 0,085 %"** (`test_concesiones_versionadas_esquema.py:905`) is
   attributed to unit 6's `_medido.md` §7.3, which does not have it (unit 6's task 3 report
   does, not copied).
10. **PROGRESS §12 (`PROGRESS.md:1310`)** says unit 3's plan "still asserts the retracted
    claim verbatim". The plan was corrected afterwards; the copy shows the retraction.
11. **`pendientes.md`'s E9** called m-14 a `PLAN.md` id; it is a branch-review id.

## Cited, and not copied

- Pointers to a whole note for background, with no passage meant:
  `test_concesiones_versionadas_esquema.py:31` (unit 4's `tarea-1-report.md`, the
  implementer's report); `tests/bdd/test_proyeccion.py:35` and `PROGRESS.md:1995` (unit 4's
  `progress.md`, the coordinator's journal).
- Notes gone from disk (checked 2026-10-16):
  - `2026-09-23-unidad-f1-ficha/progress.md` (`PROGRESS.md:5116`): PROGRESS lists what stayed
    open; the full pre-review list is lost.
  - `2026-10-03-demo-web/eval-qwen2-5-coder-*.txt` (`PROGRESS.md:3652`): moved on 2026-10-07,
    tracked at `../specs/2026-10-06-demo-latencia/`.
  - The S9c and S9d fixture folders the two plans name: the fixtures are committed,
    `tests/fixtures/boe/anuncios/BOE-B-2025-2696.xml`, `-1075.xml` and `-385.xml`.
  - The final reviews of S9d and S9e ("final review I-1"): no note. PROGRESS §41 describes
    S9d's I-1 in full; §42 gives S9e's only by its fix.
- Ids that PROGRESS or a tracked spec defines itself: the audit's D1–D4 (§9), unit 2's C-1
  and C-2 (§9d), C-42 to C-57 (§15), unit 6's O6-x and D6-x (§14b), the mask unit's C-1
  (`tests/dominio/test_mascara.py:46`, described in §13 at `PROGRESS.md:1722`), and "revisión de
  tests de 2026-10-13" (`../specs/2026-10-13-revision-de-tests.md`).
- Findings described in full where they are cited, with no note named:
  `test_paginas_redactadas.py:1557` (unit 4's integration clean-up) and
  `tests/parseo/test_concesiones.py:1892` (the "toda conversión puede fallar" sweep).
