# Stored figures for the demo's pages: implementation plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** `/metricas` and `/cobertura` without a period read sixteen materialized views that every restore recomputes, so the demo pages stop recomputing from `concesion` on each load.

**Architecture:** Migration `0048` creates `mv_<x> AS SELECT * FROM v_<x>` for the sixteen relations. One `db/` module names them. The two readers take `guardadas=True` from the web only. The three restore paths refuse a copy with an unfilled materialized view.

**Tech Stack:** Python 3.12, psycopg 3, PostgreSQL 16, FastAPI, pytest (`db` tests need Docker), bash.

**Spec:** `docs/superpowers/specs/2026-12-27-cifras-guardadas-design.md`

## Global Constraints

- Worktree `.claude/worktrees/cifras-guardadas`, branch `claude/cifras-guardadas`. Never touch 5433 or 5434. Verification happens on clones.
- The migration is `migraciones/0048_cifras_guardadas.sql`. `0001`–`0047` are frozen, so edit none of them. (Written as `0047`; renumbered `0048` on 2026-12-28, when PROGRESS §134 took `0047` on `main`, and §134 and O-29 likewise became §135 and O-30.)
- Stored names are `mv_` + the view name without its `v_` prefix: `mv_cobertura`, `mv_cobertura_paginas`, `mv_metrica_<x>` for each of the fourteen in `metricas.VISTAS`.
- Readers default to `guardadas=False`. Only `web/app.py` passes `True`. With a period, the live views are read whatever `guardadas` says.
- No fallback to the live views when a stored view is missing or unfilled.
- The chat is untouched: `pregunta/esquema.py`'s `RELACIONES_CHAT`, `VISTAS` and `HUELLA` stay byte for byte.
- No new runtime dependency. Domain names in Spanish. Comments short, per `CODING_STANDARDS.md`.
- Before each commit, `scripts/check.sh`. A `noqa` or `type: ignore` names its code and says why.

## Review Focus

1. A test database seeded after migration: the stored views hold the rows from when the migration ran. Every web test that reads `/metricas` or `/cobertura` must refresh first (Task 3, the `demo` fixture).
2. A copy without `0048`, with the new web: `/metricas` and `/cobertura` answer the existing 503 naming `mv_… (migración 0048)` (Task 2 test).
3. `roles_demo.sql` run on a copy without `0048` must not stop at the new grants (Task 3 test).
4. A restore whose source views were never filled: the copy check refuses it (Task 4 tests).
5. `/metricas?desde=2025-01` on the new web reads the live views and prints what it printed before (Task 2 test).

---

### Task 1: Migration `0048` and the module that names the stored views

**Files:**
- Create: `migraciones/0048_cifras_guardadas.sql`
- Create: `src/boe_agent/db/cifras_guardadas.py`
- Modify: `src/boe_agent/db/migraciones.py` (`MIGRACION_DE_RELACION`)
- Test: `tests/db/test_cifras_guardadas.py`

**Interfaces:**
- Produces, in `db/cifras_guardadas.py` (stdlib only, no imports from `comandos/`):
  - `PREFIJO = "mv_"`
  - `def guardada(vista: str) -> str`: `"v_x"` → `"mv_x"`. Raises `ValueError` for a name without the `v_` prefix.
  - `VISTAS_GUARDADAS: tuple[str, ...]`: the sixteen live names, in this order: `"v_cobertura"`, `"v_cobertura_paginas"`, then the fourteen of `metricas.VISTAS` written out in the same order (the module may not import `comandos/`).
  - `RELACIONES_GUARDADAS: tuple[str, ...] = tuple(guardada(v) for v in VISTAS_GUARDADAS)`
- `MIGRACION_DE_RELACION` gains each `mv_` name → `"0048"`.

- [ ] **Step 1: Write the failing tests** in `tests/db/test_cifras_guardadas.py`:
  - `test_guardada_quita_v_y_pone_mv` (pure): `guardada("v_metrica_pyme") == "mv_metrica_pyme"`; `guardada("concesion")` raises `ValueError`.
  - `test_vistas_guardadas_son_las_de_metricas_y_las_dos_de_cobertura` (pure): `VISTAS_GUARDADAS == ("v_cobertura", "v_cobertura_paginas", *metricas.VISTAS)`.
  - `test_la_migracion_crea_una_vista_materializada_por_relacion` (`db`, `conexion_migrada`): `{r for (r,) in SELECT matviewname FROM pg_matviews WHERE schemaname='public'} == set(RELACIONES_GUARDADAS)`, and each is `ispopulated`.
  - `test_cada_guardada_tiene_las_columnas_de_su_vista` (`db`): for each pair, `[(attname, format_type(atttypid, atttypmod))]` from `pg_attribute` (`attnum > 0 AND NOT attisdropped ORDER BY attnum`) is equal for `v_x` and `mv_x`.
  - `test_cada_guardada_da_las_filas_de_su_vista` (`db`): seed with the fixtures `tests/web/conftest.py`'s `demo` uses (`_sembrar_concesiones`, `_sembrar_contratos`, `_sembrar_entidad`, `_sembrar_ventana_barrida`, `proyectar_organos`, `proyectar_convocantes`), `REFRESH MATERIALIZED VIEW` each, then `SELECT * FROM v EXCEPT ALL SELECT * FROM mv` and the reverse both return 0 rows, for all sixteen, and at least `mv_cobertura` and `mv_metrica_concentracion_convocante` have rows.
  - `test_migracion_de_relacion_nombra_0048`: `migraciones.MIGRACION_DE_RELACION[g] == "0048"` for every `g` in `RELACIONES_GUARDADAS`.
- [ ] **Step 2: Run them.** `uv run pytest tests/db/test_cifras_guardadas.py -q`. Expected: import error or failures.
- [ ] **Step 3: Write `0048_cifras_guardadas.sql`.** A short header comment in the style of `0046` (what, why, the design path), then sixteen `CREATE MATERIALIZED VIEW mv_<x> AS SELECT * FROM v_<x>;` (with data, the default). Write `db/cifras_guardadas.py` and the `MIGRACION_DE_RELACION` entries.
- [ ] **Step 4: Run the tests, then `tests/db/` migration tests.** `uv run pytest tests/db/test_cifras_guardadas.py tests/db/test_migraciones.py tests/db/test_migraciones_congeladas.py -q`. Expected: pass. Do not add `0048` to `CONGELADAS`: it is not applied on 5433.
- [ ] **Step 5: `scripts/check.sh`, then commit.** `git commit -m "0048: dieciséis vistas materializadas con las cifras de las páginas sin periodo"`

### Task 2: The two readers read the stored views when asked

**Files:**
- Modify: `src/boe_agent/comandos/metricas.py`, `src/boe_agent/comandos/cobertura.py`
- Test: `tests/comandos/test_metricas.py`, `tests/comandos/test_cobertura.py` (the `db` tests that read; add to whichever file holds `leer_metricas` / `leer_cobertura` tests)

**Interfaces:**
- Consumes: `cifras_guardadas.guardada`, `RELACIONES_GUARDADAS`.
- Produces:
  - `metricas.leer_metricas(conn, periodo: Periodo | None = None, *, guardadas: bool = False) -> Lectura`
  - `metricas.TABLAS_EXIGIDAS_GUARDADAS: tuple[str, ...]`: the `mv_` names of what the no-period stored read uses (the fourteen views and the two coverage views).
  - `cobertura.leer_cobertura(conn, periodo: Periodo | None = None, *, guardadas: bool = False) -> list[tuple]`
  - `cobertura.TABLAS_EXIGIDAS_GUARDADAS: tuple[str, ...] = ("mv_cobertura",)`
- The stored read differs from the live one only in the relation after `FROM`. Build each query from its relation name (for example `_consulta(vista, relacion)`, and the companion and period queries as functions of the coverage relation), with no string replacement on finished SQL.

- [ ] **Step 1: Write the failing tests** (`db`, seeded as in Task 1, views refreshed):
  - `test_leer_metricas_guardadas_da_lo_mismo_que_en_vivo`: `leer_metricas(conn, guardadas=True) == leer_metricas(conn)` (the whole `Lectura`), and `lineas_informe` of both is equal.
  - `test_leer_metricas_con_periodo_lee_en_vivo_aunque_pida_guardadas`: seed, refresh, seed one more grant in the period, do not refresh; `leer_metricas(conn, periodo, guardadas=True) == leer_metricas(conn, periodo)` and it includes the new grant.
  - `test_leer_metricas_guardadas_sin_0048_nombra_0048`: drop the sixteen stored views (`DROP MATERIALIZED VIEW … CASCADE` in the test's own database); `leer_metricas(conn, guardadas=True)` raises `EsquemaIncompleto` whose text contains `mv_cobertura (migración 0048)`.
  - The same three for `leer_cobertura`.
  - `test_sin_guardadas_no_lee_las_guardadas`: after seeding one more grant without refreshing, `leer_metricas(conn)` sees it and `leer_metricas(conn, guardadas=True)` does not. This pins that the default stays live.
- [ ] **Step 2: Run them.** Expected: `TypeError` on `guardadas`.
- [ ] **Step 3: Implement.** With `guardadas` and no period: `tablas=TABLAS_EXIGIDAS_GUARDADAS`, and each query reads `guardada(<its live relation>)`. Otherwise the current code path, unchanged.
- [ ] **Step 4: Run the package.** `uv run pytest tests/comandos/test_metricas.py tests/comandos/test_cobertura.py -q -n auto`. Expected: pass.
- [ ] **Step 5: `scripts/check.sh`, commit.** `git commit -m "metricas y cobertura leen las cifras guardadas cuando se les pide y no hay periodo"`

### Task 3: The web reads the stored views, and the pages role may read them

**Files:**
- Modify: `src/boe_agent/web/app.py` (`pagina_metricas`, `pagina_cobertura`)
- Modify: `src/boe_agent/pregunta/esquema.py` (a conditional grant list, `bloque_de_permisos`)
- Modify: `despliegue/roles_demo.sql` (regenerate the generated block)
- Modify: `tests/apoyo/base_demo.py` (refresh helper), `tests/web/conftest.py` (`demo` calls it)
- Test: `tests/web/test_app.py`, `tests/db/test_roles_demo.py`, `tests/web/test_paginas.py`

**Interfaces:**
- Consumes: Task 2's `guardadas` parameter and `TABLAS_EXIGIDAS_GUARDADAS`; Task 1's `RELACIONES_GUARDADAS`.
- Produces:
  - `esquema.RELACIONES_PAGINAS_GUARDADAS = cifras_guardadas.RELACIONES_GUARDADAS`, granted in `bloque_de_permisos` as `DO $$ BEGIN IF to_regclass('public.<r>') IS NOT NULL THEN GRANT SELECT ON public.<r> TO boe_demo_paginas; END IF; END $$;`, sorted, after the `COLUMNAS_PAGINAS` lines. `RELACIONES_PAGINAS` keeps its plain grants and its members.
  - `tests/apoyo/base_demo.refrescar_guardadas(conn) -> None`: `REFRESH MATERIALIZED VIEW` each of `RELACIONES_GUARDADAS`, then `conn.commit()`.

- [ ] **Step 1: Write or change the failing tests.**
  - `tests/web/test_app.py`: the test at about line 62 that pins `RELACIONES_PAGINAS` against the readers' `TABLAS_EXIGIDAS` now pins `set(RELACIONES_PAGINAS) | set(RELACIONES_PAGINAS_GUARDADAS)` against the union of every reader's `TABLAS_EXIGIDAS` and `TABLAS_EXIGIDAS_GUARDADAS`.
  - `tests/db/test_roles_demo.py`: the test at about line 403 that lists what the pages role may read accepts the sixteen `mv_` names; a new `test_roles_demo_corre_en_una_copia_sin_0048`: in a migrated test database with the sixteen dropped, `aplicar_roles(conn)` succeeds.
  - `tests/web/test_paginas.py`: `test_metricas_lee_las_guardadas`: on the `demo` app, seed one more grant through `demo["admin"]` and commit without refreshing; `/metricas` does not show it, and `/metricas?desde=2025-01&hasta=2025-12` does (pick a period that covers the seeded grant's `fecha_concesion`). The same for `/cobertura`.
  - Regenerate the generated block and keep the existing test that compares `roles_demo.sql` with `bloque_de_permisos()` passing.
- [ ] **Step 2: Run them.** Expected: failures.
- [ ] **Step 3: Implement.** `app.py` passes `guardadas=True` in the two calls. Add the list and its grants in `esquema.py`. Regenerate the block in `roles_demo.sql` from `bloque_de_permisos()`, the way the existing test expects. The `demo` fixture calls `refrescar_guardadas(conn)` after its last seed and before `aplicar_roles`. Any other web test that seeds rows and then reads one of the two pages without a period calls it too: run `tests/web/` and fix each failure that way, never by passing `guardadas=False` in the app.
- [ ] **Step 4: Run.** `uv run pytest tests/web tests/db/test_roles_demo.py tests/pregunta -q -n auto`. Expected: pass, and `instrucciones.HUELLA` unchanged (`tests/pregunta` checks it).
- [ ] **Step 5: `scripts/check.sh`, commit.** `git commit -m "la web lee las cifras guardadas de /metricas y /cobertura, y el rol de las páginas puede leerlas"`

### Task 4: The three restore paths refuse an unfilled stored view

**Files:**
- Modify: `src/boe_agent/db/volcados.py` (`comprobar_copia`)
- Modify: `despliegue/initdb/10-restaurar.sh`, `despliegue/aws/arranque.sh.plantilla`
- Test: `tests/db/test_volcados.py`, `despliegue/aws/tests/test_arranque.py` (or whichever AWS test pins the boot script's restore lines), any test that pins `10-restaurar.sh`

**Interfaces:**
- `volcados.comprobar_copia` raises `CopiaDistinta("vistas materializadas sin llenar en la copia: <names, sorted, comma-separated>")` when `SELECT matviewname FROM pg_matviews WHERE schemaname = 'public' AND NOT ispopulated` on `conn_nueva` returns rows. Check it before the counts. It needs no list of names: any unfilled materialized view is a broken copy.
- Both scripts run, right after `pg_restore` and before the vacuum, one statement with `ON_ERROR_STOP=1` that raises when the same query returns a row: `DO $$ BEGIN IF EXISTS (SELECT FROM pg_matviews WHERE schemaname = 'public' AND NOT ispopulated) THEN RAISE EXCEPTION 'vistas materializadas sin llenar tras la restauración'; END IF; END $$`.

- [ ] **Step 1: Write the failing tests.**
  - `tests/db/test_volcados.py::test_comprobar_copia_rechaza_una_vista_materializada_sin_llenar`: two migrated databases with the same rows; in the copy, `REFRESH MATERIALIZED VIEW mv_metrica_pyme WITH NO DATA`; `comprobar_copia` raises `CopiaDistinta` whose text names `mv_metrica_pyme`.
  - The script tests: each script contains the check line (text pin, in the style of the existing pins for the `VACUUM` line), and the check comes after `pg_restore` and before `VACUUM`.
- [ ] **Step 2: Run them.** Expected: failures.
- [ ] **Step 3: Implement** the check in `comprobar_copia` and the line in both scripts, each with a one-line comment that says why.
- [ ] **Step 4: Run.** `uv run pytest tests/db/test_volcados.py -q` and `uv --directory despliegue/aws run pytest -q` (its boot tests need Docker and `ubuntu:latest`; its summary must list no skipped test). Expected: pass.
- [ ] **Step 5: `scripts/check.sh`, commit.** `git commit -m "las tres restauraciones rechazan una copia con una vista materializada sin llenar"`

### Task 5: Verify on clones (the session lead runs this, not a subagent)

- [ ] **Step 1: A clone of 5433 with `0048`.** Per `.claude/skills/verify/SKILL.md`: `verify-clone` on 55433 from a `pg_dump` of 5433 (start 5433 by name if it is stopped, and stop it again afterwards), then `migraciones.aplicar` from this branch on the clone. Record the time `0048` takes. On the clone: the sixteen `EXCEPT ALL` checks both ways give 0; `lineas_informe` from `leer_metricas(conn, guardadas=True)` equals the live one byte for byte (a short script under the scratchpad); `cobertura` likewise.
- [ ] **Step 2: A restore of the clone's dump, demo-shaped.** `pg_dump -Fc --exclude-table=chunk --no-privileges` of the clone, restored into a throwaway `pgvector/pgvector:pg16` container with `-m 2g` running this branch's `10-restaurar.sh` and `20-roles.sh` (mount `despliegue/` as the compose file does). Record restore and refresh times, and check the copy is healthy. `comandos/web.py` always listens on 8000, where the owner's demo web runs, so do not start it: time the pages in process instead, with a scratchpad script that builds `crear_app(Configuracion(...))` on the two roles' DSNs of the throwaway copy and calls `/metricas` and `/cobertura` through `fastapi.testclient.TestClient` (twice each, with and without a period), checking status 200.
- [ ] **Step 3: AWS restore cost.** Repeat the restore on the throttled stand-in of `.claude/skills/verify/copia-lenta.md`. Record the time. If it is far slower than on the Mac, report it with the fallback named in the design, and do not change the design without the owner.
- [ ] **Step 4: Clean up** the containers and the scratch files.

### Task 6: Docs, record, review

**Files:** `AGENTS.md` (dated exception to "no caching layer"), `docs/superpowers/specs/postproceso/04-metricas.md` ("Reading in one transaction"), `docs/superpowers/specs/comandos.md`, `docs/superpowers/specs/carga-de-meses.md` (step 10: the copy reports the stored views filled), `despliegue/LEEME.md`, `docs/superpowers/specs/pruebas.md` (the refresh helper), `docs/superpowers/specs/arquitectura.md` (the new `db/` module, if it lists them), `AGENTS.md`'s architecture `db/` line, `docs/superpowers/specs/pendientes.md` (O-28 built, not applied; a new O-30 with the design's six owner steps), `docs/superpowers/specs/estado-actual.md` (*Now*: migrations through `0048` written, `0047` the last applied), `docs/superpowers/specs/hechos-medidos.md` (Task 5's numbers), `PROGRESS.md` (a new §135 at the top of the newest-first sections).

- [ ] **Step 1:** Write them. Prose follows AGENTS.md's humanizer rule.
- [ ] **Step 2:** The full offline suite, `uv run pytest -n auto`, once. Record the count in §135.
- [ ] **Step 3:** One fresh review of the whole branch diff against `CODING_STANDARDS.md` and the design, by an opus reviewer. Fix what it finds. `scripts/check.sh`, commit.
- [ ] **Step 4:** Stop. Merging, pushing and applying `0048` wait for the owner.
