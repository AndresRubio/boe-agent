# Unit P3 — Full-text search. Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** `spanish` FTS over names and descriptions with one immutable SQL normaliser
applied on both sides, expression GIN indexes (no new columns), four `buscar_*` SQL
functions, and the read-only `comandos.buscar` reporter (fourteenth entry point). Done when
`CREU ROJA`, `CRUZ VERMELLA` and `CRUZ ROJA ESPAÃ‘OLA` all return `Q2866001G`.

Spec: [`2026-09-23-unidad-p3-busqueda-design.md`](../specs/2026-09-23-unidad-p3-busqueda-design.md). §4 is the done-when table.

## Global Constraints
Identical to P2's plan: Spanish names/docstrings in the house order; **never edit
`0001`–`0017`**; **never run anything against 5433** (read-only `SELECT`s allowed to measure);
mutation-test everything, restore byte-identical; commit by explicit path as `AndresRubio`
with the exact trailer `Co-Authored-By: Claude Fable 5.1 <noreply@anthropic.com>`; nothing
pushed by a task; **no `CREATE EXTENSION`**, no new dependency.

## File Structure
| File | Responsibility |
|---|---|
| `migraciones/0018_busqueda.sql` (create) | `normalizar_busqueda`, six GIN expression indexes, four `buscar_*` functions. No `UPDATE`. |
| `src/boe_agent/comandos/buscar.py` (create) | Reporter via `db/lectura.leer` (four calls). |
| `tests/db/test_busqueda.py` (create) | C1–C5 behaviour, `@pytest.mark.db`; seeds the Cruz Roja fixture the way `tests/db/test_entidades.py` does and projects `entidades`. |
| `tests/db/test_busqueda_texto.py` (create) | Pure text tests over `0018`: five families present, normaliser called in every function and index, no `UPDATE`/`DELETE`. |
| `tests/comandos/test_buscar.py` (create) | C6. |
| `tests/apoyo/test_puntos_de_entrada.py`, `AGENTS.md`, `docs/superpowers/specs/arquitectura.md` (modify) | fourteen. |
| `tests/db/test_vistas_esquema.py` / `test_concesiones_versionadas.py` / `test_entidades_esquema.py` etc. (modify if they pin index lists) | The new indexes are classified as non-restricting where a list exists (`INDICES_QUE_NO_RESTRINGEN` in `db/concesiones_versionadas.py` for `concesion`). |
| BDD (create) | `unidad-p3-toda-grafia-encuentra-su-entidad.feature` + `tests/bdd/test_busqueda.py`. |
| Docs (modify) | `postproceso/02-busqueda.md` (dated notes: built; `lote`/`anuncio` never existed; extensions not needed), `postproceso/IMPLEMENTATION-ORDER.md` §P3, `estado-actual.md`, `AGENTS.md` state line, `PROGRESS.md` §26 above §25. |

Task order: 1 → 2 strictly; 3 and 4 after 2 in parallel, neither commits.

## Task 1: Migration `0018`, the normaliser, the indexes, the functions
- [ ] Text tests first (`test_busqueda_texto.py`): the file contains the five family literals from design §1.1; every `CREATE INDEX` and every `CREATE FUNCTION buscar_*` body contains `normalizar_busqueda(`; the file contains no `UPDATE ` / `DELETE ` / `CREATE EXTENSION`.
- [ ] Behaviour tests (`test_busqueda.py`): C1 three queries → one row, `nif == 'Q2866001G'`; C2 `buscar_entidades('ESPAÑOLA')` returns Q2866001G with `grafias_coincidentes` ≥ number of fixture grafías containing any of the five families or `ESPAÑOLA` (compute from the fixture in the test), and `buscar_entidades('ESPA¿OLA')` also returns it (query-side normalisation); a negative control (`buscar_entidades('ZZZQXJ')` → 0 rows; `('')` → 0 rows; `('de la')` → 0 rows); `normalizar_busqueda` of each of the five spellings of `ESPAÑOLA` equals `normalizar_busqueda('ESPAÑOLA')` (parametrized); `normalizar_busqueda('Coruña')` == `'CORUÑA'` (accent stripped only where it is not `Ñ`); C4 mojibake row count in `entidad_nombre` unchanged by the migration (seed, count, apply `0018` on a base migrated to `0017` via a tmp copy without `0018`, count again, and the `nombre_raw` set identical); C5 `EXPLAIN (FORMAT JSON)` with `SET LOCAL enable_seqscan = off` over `SELECT * FROM entidad_nombre WHERE to_tsvector('spanish', normalizar_busqueda(nombre_raw)) @@ plainto_tsquery('spanish', normalizar_busqueda('CREU ROJA'))` contains `"Bitmap Index Scan"` naming the index; `buscar_convocantes`, `buscar_organos`, `buscar_convocatorias` each return a seeded match and not a non-match (seed via the helpers of `tests/db/test_vistas.py` for convocante/organo/concesion rows).
- [ ] Write `0018` (Spanish header: why one function, why IMMUTABLE and no `unaccent`, the family order longest-first, why `Ñ` is kept, why expression indexes and partial ones, what BOE contributes and why `lote`/`anuncio` are not there, the empty-query behaviour). Function bodies `LANGUAGE sql`. If any existing test pins index sets (grep `pg_indexes`/`indexname` in tests), classify the new indexes there.
- [ ] Run the two new files + `tests/db/test_migraciones.py` + `tests/db/test_entidades_esquema.py` + `tests/db/test_concesiones_versionadas.py` + `tests/db/test_concesiones_versionadas_esquema.py` + `tests/db/test_vistas_esquema.py`.
- [ ] Mutations per design C1–C5. Commit.

## Task 2: `comandos.buscar`, fourteenth entry point
- [ ] Tests first (`tests/comandos/test_buscar.py`, the shape of `test_retrasos.py`): summary line exact; up to 20 rows per corpus; entity rows show `clave`, `nombre_preferido`, `(g/v)`; no `%`; exit 2 with a base through `0017` only (tmp copy), naming the missing function or index. `exigir_tablas` checks tables and views only, so the command also checks the function with `to_regprocedure('buscar_entidades(text)') IS NOT NULL` and exits 2 naming it if NULL (add that check to the command, tested); exit 2 with no argument and a usage line on stderr; `aplicar` monkeypatched to raise.
- [ ] Implement with `db/lectura.leer` for the four queries (each `SELECT * FROM buscar_x(%s) LIMIT 20`, plus a count query per corpus, or count in Python over an unlimited fetch; pick the cheaper and say why). Text argument joined from `sys.argv[1:]` with spaces.
- [ ] C7: observe the entry-point guard failing, then `NUMEROS["fourteen"] = 14`, AGENTS.md (**Fourteen entry points**, list, Commands line `uv run python -m boe_agent.comandos.buscar "cruz roja"  # FTS over names and descriptions, read-only`, exceptions sentence gains `buscar`), arquitectura.md.
- [ ] Mutations per C6, C7. Commit.

## Task 3: Gherkin — do not commit
Feature `unidad-p3-toda-grafia-encuentra-su-entidad.feature`, three `@db` scenarios: (1) the three done-when queries each resolve to Q2866001G and to exactly one entidad; (2) a mojibake query finds clean spellings and a clean query finds mojibake ones, while the raw grafías are unchanged (own SELECT of `nombre_raw` set before/after); (3) the printed report names the query and the four counts and carries no `%`. Self-contained seeding (the fixture + `proyectar_entidades`), every `Then` its own SELECT. Mutation-test each.

## Task 4: Docs — do not commit
`02-busqueda.md` (dated: built; the corpus table of design §1.3; `lote.descripcion`/`anuncio.organo_raw` never existed, kept as a quote; extensions available/not installed/not needed; `tipo_entidad` is now available as a filter since P1), `IMPLEMENTATION-ORDER.md` §P3 built with done-when status, `00-decisions.md` decision 19 dated note, `estado-actual.md` (Built row; `0018` written, unapplied; read-only modes gain `buscar`), `AGENTS.md` state line, `PROGRESS.md` §26 with placeholders for Task 3 mutations and the suite count.

## What this plan does not do
Apply `0018` on 5433. Push. Rank. Install extensions. Touch `0001`–`0017`.
