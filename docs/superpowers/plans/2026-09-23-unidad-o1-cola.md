# Plan — Unit O1, "The work queue" (2026-09-23)

Design: `docs/superpowers/specs/2026-09-23-unidad-o1-cola-design.md`. Four tasks, strictly
in order (each depends on the previous one's commit). Every task: failing tests first, one
mutation per criterion observed red and restored byte-identical, full relevant test files
green, commit by explicit path with the trailer
`Co-Authored-By: Claude Fable 5.1 <noreply@anthropic.com>` and identity
`-c user.name=AndresRubio -c user.email=2109109+AndresRubio@users.noreply.github.com`.
No live requests, no writes to 5433 (`BOE_AGENT_DSN` must not point at it; the suite uses
testcontainers). Spanish docstrings in house order (what · raises · Transacción · No sale a
la red · Por qué).

## Task 1 — `migraciones/0021_cola_de_trabajo.sql` + text/schema tests

- The table, constraints and partial index of design §2.1, with a header comment in the
  house style (a-b-c sections: why a queue, why `ventana`, why no `ultima_pagina`, why
  `UPDATE` in place is allowed here and nowhere else).
- `CREATE OR REPLACE VIEW v_cobertura` = `0020`'s body verbatim + the two `dias en
  dead_letter` rows (design §2.1 table). Denominator `count(*)` of rows for that fuente;
  numerator `count(*) FILTER (WHERE estado = 'dead_letter')`; population strings exactly as
  the design.
- Tests: `tests/db/test_cola_esquema.py` (columns from `information_schema`, every CHECK
  observed by an insert that violates it, PK duplicate refused, `en_curso ⇔ reclamada_en`
  both directions); `tests/db/test_cola_texto.py` using `tests/apoyo/migracion_texto.py`
  (no `DELETE`/`TRUNCATE`/`DROP` in `0021`; `0020`'s `v_cobertura` body is a prefix of
  `0021`'s, i.e. earlier rows untouched); add the two figuras to
  `tests/db/test_vistas.py`'s pinned `figuras` set for `concesiones` (only `concesiones`
  is pinned there — check the test) and a seeded test: 1 `dead_letter` + 2 `hecho` for
  `bdns` → `1/3`; empty table → `0/0`, a row, not absent.
- Frozen check: `git diff --stat migraciones/` shows only the new file (O1-C8).
- Commit: `migraciones/0021_cola_de_trabajo.sql tests/db/test_cola_esquema.py
  tests/db/test_cola_texto.py tests/db/test_vistas.py`.

## Task 2 — `src/boe_agent/db/cola.py` + `tests/db/test_cola.py`

- Design §2.2–2.3 exactly: `Trabajo`, `TransicionInvalida(ErrorIngesta)`, constants
  `MAXIMO_INTENTOS = 5`, `ESPERA_BASE = timedelta(minutes=5)`, `ARRENDAMIENTO =
  timedelta(hours=3)`, functions `encolar(conn, *, fuente, ventanas, reabrir=False)`,
  `reclamar(conn, *, fuente, n=1, ahora=None)`, `completar`, `fallar`, `reparto`. All take
  `ahora: datetime | None` where time matters, so tests pin times without sleeping. Refuse
  `autocommit=True` with `ValueError` like `migraciones.aplicar`. `reclamar`, `completar`,
  `fallar` commit; `encolar` and `reparto` do not.
- Criteria O1-C1, C2, C3 (the dataclass path; the `v_cobertura` pair is Task 1's), C4, C6.
  O1-C1 needs **two connections** to the same test database: open a second
  `psycopg.connect(conexion_bd.info.dsn)`; first connection claims inside an open
  transaction (call the SQL directly or `reclamar` with a monkeypatched commit) and the
  second must return the other item within `SET statement_timeout = '2s'`.
- Mutations named in design §5; observe each red, restore, re-run green.
- Commit: `src/boe_agent/db/cola.py tests/db/test_cola.py`.

## Task 3 — `src/boe_agent/comandos/cola.py`, entry point sixteen, BDD feature

- Design §2.4. Sub-commands `encolar`, `procesar`, `estado`. `procesar` runs each item
  through `barrido.barrer(conn, cliente, desde=v, hasta=v)` / `barrido_boe.barrer(...)`;
  decide `completar` vs `fallar` from the resumen: expose the exit-motivo logic publicly
  (`barrido.motivos_de_salida(resumen)` and `barrido_boe.motivos_de_salida(resumen)` —
  rename the private functions and keep a one-line alias with the old name so nothing else
  moves), `fallar(error="; ".join(motivos))` when non-empty. A `_BUGS_QUE_NO_SE_ANOTAN`
  exception: `fallar` with its text, then re-raise. Output lines and exit codes exactly as
  §2.4. `estado` is read-only: `exigir_tablas`, exit 2 naming `cola_de_trabajo` if missing,
  never `aplicar` (O1-C9).
- `AGENTS.md`: "**Sixteen entry points**" + list item 16 `comandos.cola`; the
  "applies pending migrations first, except …" sentence gains `cola estado`;
  `tests/apoyo/test_puntos_de_entrada.py` `NUMEROS` gains `"sixteen": 16` — observe the
  guard red before the file exists (O1-C7).
- Tests `tests/comandos/test_cola.py`: O1-C5 with `tests/apoyo/servidor_concesiones.py`
  and `httpx.MockTransport` following `tests/comandos/test_barrido.py::_preparar_cli`
  (a clean day → `hecho` + `conteos_dia` row; a day whose handler raises a transport error
  → `fallido` with the motivo text); O1-C9; O1-C10 (exit 1 / 0 / `nada que procesar`).
  BOE path: one test with the BOE fixtures used by `tests/comandos/test_barrido_boe.py`.
- BDD: `tests/bdd/features/unidad-o1-ningun-dia-se-pierde-en-silencio.feature` with steps
  in the house pattern (look at `unidad-p7-*.feature` and its step file): a failed day is
  retried after its backoff; the fifth failure is dead-lettered and printed, never deleted;
  a stale lease is reclaimed.
- Commit: the command, the two `barrido*` renames, AGENTS.md, the entry-point test, the
  new tests, the feature and its steps.

## Task 4 — Documentation

- `PROGRESS.md`: new `## 29. Unit O1 — "The work queue". Built 2026-09-23` inserted
  **above** §28, in the house structure (design link, what was built, table of commits,
  "What the execution found", suite count after a fresh full run, "What is left": the first
  real `procesar` is the owner's; cron line example; `bdns_convocatorias`). Update the
  header state line (one sentence, dated) and the suite count.
- `AGENTS.md` state line (line ~13): `0021` written and unapplied on 5433; the append-only
  paragraph gains the dated exception for `cola_de_trabajo`.
- `docs/superpowers/specs/estado-actual.md`: a row for O1 in the Built table.
- `ingestion/IMPLEMENTATION-ORDER.md`: a short `### O1` block after unit 10 (or a dated note
  under unit 6) pointing at the design.
- Commit docs by path.
