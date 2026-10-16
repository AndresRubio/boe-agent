# Unit A2 + A3 — plan, 2026-10-16

Design: [`../specs/2026-10-16-unidad-a2-a3-cpv-pyme-design.md`](../specs/2026-10-16-unidad-a2-a3-cpv-pyme-design.md).
Branch `a2-a3`, worktree `.claude/worktrees/a2-a3`, from `main` `56446b4`.

Rules for every task (`AGENTS.md`, `pruebas.md`): failing test first; each new test seen red
under one mutation of the code it guards, then the code restored byte-identical (`touch` the
file after restoring; run pytest with `PYTHONDONTWRITEBYTECODE=1`); a mutation that makes a
migration fail to apply proves nothing. Commit by explicit path, author
`AndresRubio <2109109+AndresRubio@users.noreply.github.com>`, trailer
`Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`. Never connect to 5433 or any live
API. Run tests with `uv run pytest` from the worktree, foreground, Bash timeout 600000.

## Task 1 — the parser (`parseo/anuncios.py`, `anuncios_l1/7`)

1. `Contrato` gains `cpv_codigos: tuple[str, ...] | None`, `cpv_raw: str | None` and
   `es_pyme: bool | None`, after `tipo_contrato_raw` and before `fila_hash`; `fila_hash`
   covers the three. `PARSER_VERSION = "anuncios_l1/7"`, with its line in the version comment.
2. CPV (DA2-1, DA2-2): `ELEMENTO_CPV = "analisis/materias_cpv"`, read from the tree like
   S6b's two. Text verbatim, `None` if absent or empty; codes from each non-empty line's leading
   eight digits followed by a space, in order, duplicates kept; any non-empty line without them
   → codes `None`, text kept.
3. `es_pyme` (DA3-1): a constant for the sentence; in the existing `_PAR` pass over the
   awardees' block, an unlabelled pair whose value without its trailing full stop is the
   sentence marks that group `True`; otherwise `None`. Never `False`.
4. Tests in `tests/parseo/test_anuncios.py`: `CAMPOS_DE_L1` grows by the three names; the
   version pin `/7`; CPV one line, several lines, absent element, empty element, an unparsable
   line (codes `None`, text kept); `es_pyme` true on the right awardee only in a multi-awardee
   announcement (and in a lot announcement), `None` without the sentence, an unlabelled pair
   with other text is not the sentence, both templates (root 12 and root 5) if the fixtures
   allow; `fila_hash` changes when only `es_pyme` or only the CPV text changes. Use the
   committed fixtures in `tests/fixtures/boe/` where they carry the case (check them first:
   measure how many fixture formalizaciones carry the sentence and `<materias_cpv>`), and small
   inline XML otherwise. Update the module docstring's invariants.

## Task 2 — migration `0034_cpv_pyme.sql` and the store

1. `migraciones/0034_cpv_pyme.sql`: header in the house style (what, why, the design §, the
   measured figures, what it costs: DA-6); `ALTER TABLE contrato ADD COLUMN cpv_codigos text[],
   ADD COLUMN cpv_raw text, ADD COLUMN es_pyme boolean`; CHECKs `contrato_cpv_raw_no_vacio`,
   `contrato_cpv_codigos_no_vacio` (`cardinality(cpv_codigos) > 0`), `contrato_es_pyme_solo_si`
   (`CHECK (es_pyme)`). **No view is touched** (DA-4).
2. `db/contratos.py`: `guardar_contrato` writes the three (a tuple of codes becomes a list for
   psycopg); decide whether the new CHECKs belong in `_CHECKS_DE_LA_FUENTE` (read what it means
   first) and say why in the commit.
3. Tests: `tests/db/test_contratos_esquema.py` closed set grows by exactly the three, in
   `0034`'s order (a `COLUMNAS_DE_A2_A3`-style constant like the existing ones); the three
   CHECKs reject `''`, `'{}'` and `false`; a round trip stores and reads back codes, text and
   `es_pyme`; re-saving the same contract is `sin_cambios` with zero writes; a row written by
   `/6` and re-saved by `/7` is `reparseado`. `tests/db/test_definiciones_vigentes.py` must pass
   unedited; if one of its rules does not fit, stop and report.
4. Chat guard: a test (or an existing one, named in the commit) showing the chat's schema text
   is unchanged by `0034` — `v_adjudicacion`'s columns are the same before and after — so the
   fingerprint `3ef39f777eb8` holds. `despliegue/roles_demo.sql` and `pregunta/` are not edited.

## Task 3 — documents (controller)

`storage/00-decisions.md` (decision 16, dated note: three names), `storage/01-model.md` and
`storage/04-taxonomias.md` (dated notes), `hechos-medidos.md` (the design's §2 figures),
`pendientes.md` (A2, A3 done for storage; A2b, A3b; O-7: apply `0034` on 5433 and re-project),
`estado-actual.md`, `AGENTS.md` current-state block, `PROGRESS.md` new section, `notas-citadas`
"Cited by" refs if `parseo/anuncios.py` or `db/contratos.py` lines shift.

## Task 4 — verify on a clone (controller)

The verify skill's clone of 5433: old tree vs new tree, `proyeccion_boe 2025-01-01 2025-02-28`,
the design's §4 counts, `metricas` identical before and after. 5433 itself is never written.
