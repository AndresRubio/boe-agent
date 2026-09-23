# Plan — Unit S8b, "`descartes de L0` counts each page once" (2026-09-23)

Design: `docs/superpowers/specs/2026-09-23-unidad-s8b-descartes-design.md`. Two tasks, in
order. Every task follows the same rules:

- Write the failing tests first.
- Run one mutation per criterion, see it red, and restore the file byte-identical
  (`git diff --quiet` or `cmp`; macOS BSD `sed -i` can silently no-op, so a mutation that
  stays green is re-checked by reading the file).
- The relevant test files end green.
- Commit by explicit path, with identity
  `-c user.name=AndresRubio -c user.email=2109109+AndresRubio@users.noreply.github.com` and
  the trailer `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.
- No live requests. No writes to 5433 (the suite uses testcontainers; `BOE_AGENT_DSN` must
  not be pointed at 5433). **`0023` is not applied on 5433**: that is the owner's call.

## Task 1 — `migraciones/0023_descartes_vigentes.sql` + tests

- `0023`: a header in the house style: (a) the defect and its measure, (b) why per page and
  not per receipt, (c) the three steps of `_recorte_vigente` and which two SQL can do, (d) why
  `v_cobertura` is re-created whole and why this is the first re-creation that does not only
  append. Then `CREATE OR REPLACE VIEW v_cobertura` = `0022`'s body character for character,
  with each of the two `descartes de L0` `FROM l0_paginas` replaced by design §3's subquery
  `AS l0`, keeping `GROUP BY ventana` and the trailing comment on the per-ventana branch.
- `tests/db/test_descartes_vigentes_texto.py` (S8b-C6): the file exists; no
  `DELETE|UPDATE|TRUNCATE|DROP|ALTER|CREATE TABLE` outside comments; `0023` is the latest
  migration defining `v_cobertura`; the two `FROM (SELECT DISTINCT ON … ) AS l0` subqueries
  are character-identical; replacing each with `l0_paginas` gives `0022`'s body exactly; the
  subquery's tie-break `fetched_at DESC, id DESC` is the one `db/paginas_redactadas.py` uses
  (a tie against the Python text, so the two copies of the rule are held together).
- `tests/db/test_retiradas_texto.py`: `test_0022_es_la_ultima_que_define_v_cobertura` →
  `test_0022_define_v_cobertura` (the precedent `0022` set in `test_cola_texto.py`).
- `tests/db/test_vistas.py`, a new class `TestCadaPaginaCuentaUnaVez` (S8b-C1..C5) with
  seeded `l0_paginas` rows carrying **explicit `fetched_at`** (the grain is unique on
  `fetched_at`, and `now()` is constant inside a transaction):
  - C1/C2: one page fetched at t1 (e.g. 90 + 10) and at t2 (e.g. 95 + 11), with the other
    ventana untouched → the ventana row and the total row read the t2 figures once.
  - C3: a ventana at page_size 100 (pages 0 and 1) and later at 200 (page 0) → only the 200
    cut.
  - C4: for a seeded mix, with `endpoint = ENDPOINT_CONCESIONES` and consistent
    `total_elements` so `cobertura()` does not raise, every ventana row equals
    `paginas_redactadas.cobertura(conn, ventana=…)`'s `(descartados, recibidos)`.
  - C5: the same `(ventana, page_size, pagina)` under two endpoints → both count.
  - C7 with a re-fetch: the per-ventana rows sum to the total row.
  Existing tests stay as they are.
- Mutations (each observed red, then restored): the outer `DISTINCT ON` removed from the total
  branch only; the same on the per-ventana branch only; `fetched_at DESC` → `ASC`; the
  `JOIN … AS r` removed; `endpoint` removed from both `DISTINCT ON` keys; one population
  string of another branch changed (text test); one subquery copy changed by a space
  (text test).
- Run: `uv run pytest tests/db/test_vistas.py tests/db/test_descartes_vigentes_texto.py
  tests/db/test_retiradas_texto.py tests/db/test_cola_texto.py tests/db/test_migraciones.py
  tests/dominio/test_mascara.py tests/comandos/test_cobertura.py tests/bdd`.
- `git diff --stat migraciones/` shows only the new file.
- Commit: `migraciones/0023_descartes_vigentes.sql tests/db/test_descartes_vigentes_texto.py
  tests/db/test_retiradas_texto.py tests/db/test_vistas.py`.

## Task 2 — the record

- `PROGRESS.md`: §30 above §29 (what, why, measured before/after, who re-fetched, the
  owner-gated items). Add a header state line.
- `AGENTS.md`: `0023` written, unapplied on 5433.
- `docs/superpowers/specs/hechos-medidos.md`: a dated bullet. S8's 2,428,540 / 2,470,568 was
  inflated by one duplicated fixture page; the 2026-09-23 view read 2,880,491 / 2,931,013;
  the corrected figure is 2,428,117 / 2,469,875.
- Dated annotations, without rewriting what was measured:
  - S8 design §1.1, §3 property 3 and C7.
  - F1 design §7 ("a `0022`" → `0023`).
  - `PROGRESS.md` §22's figure table.
  - `IMPLEMENTATION-ORDER.md`'s unit-10 note.
- Full offline suite fresh (`uv run pytest`), then a critique of Task 1's code, fixes, commit.
