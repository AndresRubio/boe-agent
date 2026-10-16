# A5 plan: three contract metric views (`0035`), the reporter and the pages role

Design: [`../specs/2026-10-17-unidad-a5-metricas-contratos-design.md`](../specs/2026-10-17-unidad-a5-metricas-contratos-design.md).
Branch `a5-metricas-contratos`, cut from `main` `c138cab`. Tests first; each new test seen red
under one mutation and the file restored byte-identical (`shasum` before and after, `touch` after
restoring, `PYTHONDONTWRITEBYTECODE=1`). Commit by explicit path.

## Task 1. `0035_metricas_contratos.sql` and its database tests

1. Write the failing tests in `tests/db/test_metricas.py` (or a new
   `tests/db/test_metricas_contratos.py` if that file's fixtures fit better), with numbers
   computed by hand, covering design §4's cases for the three views.
2. Extend the schema tests: `COLUMNAS` drives `tests/db/test_metricas_esquema.py`, so it goes
   red until both the migration and `COLUMNAS` exist; `tests/db/test_periodo.py`'s per-view
   equalities include the three.
3. A test that the chat's schema text (`pregunta.esquema.texto_del_esquema`) is the same before
   and after `0035`, in the shape of §58's `TestElChatNoVeLoQueAnade0034`.
4. Write `migraciones/0035_metricas_contratos.sql`: a header that states the design's
   decisions (DA5-1 to DA5-4) and why, then the three `CREATE VIEW`s. Use `0033`'s period
   predicate verbatim. `meses_distintos` in its own aggregate (DA5-3).
5. Run `tests/db/test_metricas*.py tests/db/test_periodo.py tests/db/test_definiciones_vigentes.py`
   and every test that guards migration text or the lot rule.

## Task 2. Reporter, pages role, chat libro map, web page

1. Failing tests in `tests/comandos/test_metricas.py` (and `tests/web/` for `/metricas`): the
   three blocks after `v_metrica_concentracion_organo`, each followed by `compañeras
   [contratos]:`, `top3 = n/d = %` and `principal = n/d = %`, `0/0 = sin denominador` for an
   awardee with only shared lots.
2. `comandos/metricas.py`: `VISTAS`, `TABLAS_EXIGIDAS`, `LIBROS`, `COLUMNAS`, `PARES`, with a
   comment on `euros_compartidos` (never added, never summed across rows). Update the module
   docstring's "nine".
3. `pregunta/esquema.py` `RELACIONES_PAGINAS`; regenerate `despliegue/roles_demo.sql`'s block
   with `bloque_de_permisos()` (never by hand); `pregunta/libros.py` `LIBRO_DE`.
4. Run `tests/comandos tests/web tests/pregunta tests/db/test_roles_demo.py`.

## Task 3. Controller: clone check, docs, PROGRESS §59, full suite, review

- Clone of 5433 (verify skill): apply `0034` + `0035`, run `metricas`, compare the old blocks
  byte for byte, check the new ones against design §1.
- Docs: `postproceso/04-metricas.md` (table and a dated note), `pendientes.md` (A5 done; O-7
  becomes "apply `0034` and `0035`"; the C8 note about folding `euros_top3`), `estado-actual.md`,
  `hechos-medidos.md`, AGENTS.md if it counts views, PROGRESS §59.
- Full offline suite fresh, `ruff check`, `mypy`; adversarial review; fixes; merge.
