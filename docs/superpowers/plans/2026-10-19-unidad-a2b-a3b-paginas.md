# A2b + A3b plan: CPV and the SME mark on the pages (`0039`, not applied), 2026-10-19

Design: [`../specs/2026-10-19-unidad-a2b-a3b-paginas-design.md`](../specs/2026-10-19-unidad-a2b-a3b-paginas-design.md)
(DAb-1 to DAb-5 are the decisions shared by both halves, DA2b-n those of CPV, DA3b-n those of
the SME mark). Worktree `.claude/worktrees/a2b-a3b-paginas`, branch `a2b-a3b-paginas`, cut from
`main` `449ebe8`. Never touch the main checkout, 5433 or 5434 from Tasks 1 to 4, and make no
network request.

## Rules for every task

- Read `AGENTS.md` first. Tests first: write each new test, run it, see it red for the right
  reason (an assertion about the missing view, column or line, never an import error or a SQL
  syntax error), then make it green.
- One mutation per new test, by occurrence, then restore byte-identical:

  ```bash
  export PYTHONDONTWRITEBYTECODE=1
  mutar() {  # mutar FICHERO N VIEJO NUEVO: replace the N-th occurrence of VIEJO
    uv run python - "$@" <<'EOF'
  import pathlib, sys
  f, n, viejo, nuevo = sys.argv[1], int(sys.argv[2]), sys.argv[3], sys.argv[4]
  p = pathlib.Path(f); t = p.read_text(encoding="utf-8"); i = -1
  for _ in range(n):
      i = t.index(viejo, i + 1)
  p.write_text(t[:i] + nuevo + t[i + len(viejo):], encoding="utf-8")
  EOF
  }
  cp F "$TMPDIR/F.orig"; shasum -a 256 F        # before
  mutar F 1 'viejo' 'nuevo'; uv run pytest <the test> -x   # must be red on an assertion
  cp "$TMPDIR/F.orig" F; shasum -a 256 F; touch F # same hash as before
  ```

  A mutation that leaves invalid SQL or Python proves nothing: the test must fail on its
  assertion. Count occurrences with `grep -n` before choosing N: the Spanish header of `0039`
  and docstrings may quote the same text, and mutating a comment proves nothing either. Where
  this plan says "the 1st", it counts SQL bodies in the order the plan writes them; adjust N to
  the real file. Record each mutation and its red test in the task's commit message body.
- `0039` is unfrozen while this branch lives, so Tasks 1 and 2 edit it freely. Never edit
  `0001` to `0038`, and never apply anything to 5433 or 5434.
- Every printed string below is exact. If an implementation detail forces another byte, change
  the test and say so in the commit body; never loosen a test to make it pass.
- Commit by explicit path at the end of each task:
  `git add <paths> && git -c user.name=AndresRubio -c user.email=2109109+AndresRubio@users.noreply.github.com commit -F <message file> <paths>` (the paths without a separator before them: the commit
  hook reads a spaced double hyphen anywhere in the command as a prose dash),
  the message in Spanish in the house style (`A2b+A3b, tarea N: …`), ending with the line
  `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.
- Before each commit: the task's own tests, then `uv run ruff check` and `uv run mypy`.

## The seed (shared by Tasks 1, 2 and 4)

Task 1 creates `tests/db/test_cpv_pyme_paginas.py` with these constants and a `sembrada`
fixture, built like `tests/db/test_metricas_contratos.py`: `conexion_migrada`,
`tests.db.test_vistas._sembrar_contratos` (it takes any `contrato` column, so pass `cpv_codigos`,
`cpv_raw`, `es_pyme`, `nif_organo` and a distinct `fila_hash` per row), and
`tests.db.test_periodo._anunciar` for each announcement's BOE day. The last row is closed
afterwards with `UPDATE contrato SET valid_to = now() WHERE documento_id = 'BOE-B-2025-9399'`.

```python
UNO, DOS = "Q2826000H", "S2801213F"          # tests.db.test_vistas.ORGANO_UNO / ORGANO_DOS
A, B, C, G = "A08435356", "B96863766", "B12345674", "G28197564"
H = "****6603*"                               # masked: its key is the name
L45 = "45000000 Trabajos de construcción"
L71 = "71000000 Servicios de arquitectura, construcción, ingeniería e inspección"
L71B = "71000000 Servicios de ingeniería"
L507 = "50700000 Servicios de reparación y mantenimiento de equipos de edificios"

#: (documento, lote, nif, nombre, importe, órgano, día, cpv_codigos, cpv_raw, es_pyme)
FILAS = (
    ("BOE-B-2025-9301", None, A, "ALFA, S.A.", "100.00", UNO, "2025-01-10", ["45000000"], L45, True),
    ("BOE-B-2025-9302", None, B, "BETA, S.L.", "200.00", UNO, "2025-01-11",
     ["45000000", "71000000"], f"{L45}\n{L71}", None),
    ("BOE-B-2025-9303", "1", C, "CE, S.L.", "300.00", UNO, "2025-01-12", ["50700000"], L507, True),
    ("BOE-B-2025-9303", "2", A, "ALFA, S.A.", "400.00", UNO, "2025-01-12", ["50700000"], L507, None),
    # A duplicate code, and the first line's label is not the lowest one.
    ("BOE-B-2025-9304", "1", A, "ALFA, S.A.", "1000.00", UNO, "2025-02-03",
     ["71000000", "71000000"], f"{L71B}\n{L71}", True),
    ("BOE-B-2025-9304", "1", B, "BETA, S.L.", "1000.00", UNO, "2025-02-03",
     ["71000000", "71000000"], f"{L71B}\n{L71}", None),
    ("BOE-B-2025-9305", "1", C, "CE, S.L.", "600.00", DOS, "2025-02-04", ["45000000"], L45, True),
    ("BOE-B-2025-9305", "1", G, "GE, S.A.", "600.00", DOS, "2025-02-04", ["45000000"], L45, True),
    # An unreadable list: codes NULL, text kept (DA2-2 of the A2/A3 design).
    ("BOE-B-2025-9306", None, H, "PERSONA ENMASCARADA", "50.00", DOS, "2025-02-05",
     None, "TEXTO SIN CODIGO", None),
    # No buyer: in the CPV metric and both companions, not in `v_metrica_pyme`.
    ("BOE-B-2025-9307", None, A, "ALFA, S.A.", "33.00", None, "2025-01-13", ["45000000"], L45, True),
    # Closed after insertion: counts nowhere.
    ("BOE-B-2025-9399", None, A, "ALFA, S.A.", "99999.00", UNO, "2025-02-06", ["45000000"], L45, True),
)
```

Hand-derived facts, written into the fixture's docstring: 10 current rows, 8 lots (9301, 9302,
9303/1, 9303/2, 9304/1, 9305/1, 9306, 9307), 7 announcements. 9304/1 is shared by A (marked) and
B (silent): a mixed lot of €1,000.00. 9305/1 is shared by C and G, both marked: an all-marked lot
of €600.00. January holds 9301, 9302, 9303 and 9307; February 9304, 9305 and 9306. `ENERO`,
`FEBRERO` and `_leer` come from `tests.db.test_periodo` (or the copy in
`test_metricas_contratos.py`).

## Task 1: `0039`, the helper views and the companions

Files: `migraciones/0039_cpv_pyme_paginas.sql` (new), `src/boe_agent/db/migraciones.py`,
`tests/db/test_cpv_pyme_paginas.py` (new), `tests/db/test_definiciones_vigentes.py`,
`tests/comandos/test_metricas.py` (only `test_cada_relacion_sale_de_su_migracion`).

### Tests first

In `tests/db/test_cpv_pyme_paginas.py`:

1. `TestElCpvDelAnuncio.test_las_filas_son_exactas`: `SELECT * FROM v_cpv_anuncio ORDER BY
   documento_id, cpv_codigo` equals

   ```python
   [("BOE-B-2025-9301", "45000000", "Trabajos de construcción"),
    ("BOE-B-2025-9302", "45000000", "Trabajos de construcción"),
    ("BOE-B-2025-9302", "71000000", "Servicios de arquitectura, construcción, ingeniería e inspección"),
    ("BOE-B-2025-9303", "50700000", "Servicios de reparación y mantenimiento de equipos de edificios"),
    ("BOE-B-2025-9304", "71000000", "Servicios de ingeniería"),
    ("BOE-B-2025-9305", "45000000", "Trabajos de construcción"),
    ("BOE-B-2025-9307", "45000000", "Trabajos de construcción")]
   ```

   (9304 once despite the duplicate, with its first line's label; 9306 absent; 9399 absent).
   Mutations, one per run: drop `DISTINCT ON (k.documento_id, x.cpv_codigo)` (8 rows);
   `WHERE k.valid_to IS NULL` → `WHERE true` (9399 appears); the 1st `'(?n)^'` → `'^'` (9302's
   labels change).
2. `TestLaMarcaPorAdjudicacion.test_una_fila_por_fila_de_v_adjudicacion`: `SELECT documento_id,
   lote, adjudicatario_raw, es_pyme FROM v_adjudicacion_pyme` equals the same columns of
   `v_adjudicacion` (10 rows) with `es_pyme` taken from `FILAS` row by row, H included. Mutation:
   the 1st `= clave_adjudicatario(a.nif_adjudicatario, a.adjudicatario_raw)` →
   `= clave_adjudicatario(k.nif_adjudicatario, k.adjudicatario_raw)` (14 rows).
3. `TestLasCompaneras.test_sin_periodo`: `SELECT * FROM v_cobertura_paginas ORDER BY figura`
   equals

   ```python
   [("contratos", "adjudicatario sin marca PYME", None, Decimal("4"), Decimal("10"), "contratos vigentes"),
    ("contratos", "lote sin CPV legible", None, Decimal("1"), Decimal("8"), "lotes vigentes")]
   ```

   Mutations: the 1st `c.documento_id IS NULL` → `c.documento_id IS NOT NULL` (7/8);
   `es_pyme IS NULL` → `es_pyme` (6/10).
4. `TestLasCompaneras.test_con_periodo`: under `ENERO`, `0/5 [lotes vigentes, del periodo]` and
   `2/5 [contratos vigentes, del periodo]`; under `FEBRERO`, `1/3` and `2/5` with the same
   populations. Mutation: delete the 2nd `|| (SELECT marca FROM v_periodo)` (the population
   loses its mark).
5. `TestLasCompaneras.test_las_columnas_son_las_de_v_cobertura`: `(column_name, data_type)` from
   `information_schema.columns` ordered by `ordinal_position` is the same for
   `v_cobertura_paginas` and `v_cobertura`. Mutation: `'lote sin CPV legible'::text` →
   `'lote sin CPV legible'::varchar` (the `UNION` resolves `figura` to `character varying`).
   A cast removed from one branch's numerator would prove nothing: the `UNION` would still
   resolve the column to `numeric` from the other branch.

In `tests/db/test_definiciones_vigentes.py`:

6. `TestElPeriodoSeLeeUnaVez.test_las_doce_metricas_y_la_cobertura_leen_el_periodo`: the required
   set gains `"v_cobertura_paginas"`. This extends an existing test and needs no mutation of
   its own: `test_ninguna_vista_une_v_periodo` already checks every view that reads `v_periodo`,
   and test 4 goes red for a companion that ignores the period.
7. `TestElDesempatePorPuntoDeCodigo.test_la_etiqueta_del_cpv_desempata_con_collate_c`: the
   `pg_get_viewdef` of `v_cpv_anuncio`, whitespace collapsed, has `COLLATE "C"` inside its
   `ORDER BY` (write the regex against the real output). Mutation: delete ` COLLATE "C"`.

In `tests/comandos/test_metricas.py`, `test_cada_relacion_sale_de_su_migracion`: the expected
`MIGRACION_DE_RELACION` gains `v_cpv_anuncio`, `v_adjudicacion_pyme` and `v_cobertura_paginas`
→ `"0039"`. Each `CREATE VIEW` must match its regex (`CREATE VIEW <name> (?:AS|\()`).

### Implementation

`migraciones/0039_cpv_pyme_paginas.sql`: a Spanish header in the form of `0035` and `0038`,
sections (a) to (f): (a) what was measured (design §1, with its provenance); (b) five views
outside `esquema.VISTAS`, the chat's fingerprint `27f0f04ff1fd` unchanged (DAb-1); (c) the codes
and their labels (DA2b-1); (d) the mark per award (DA3b-1); (e) the companions outside
`v_cobertura` and why (DAb-2, DA3b-3), "sin marca" never read as "no PYME"; (f) the period
(`0037`'s contract predicate) and what does not change. Task 2 adds the metric sections. Bodies:

```sql
CREATE VIEW v_cpv_anuncio (documento_id, cpv_codigo, cpv_etiqueta) AS
SELECT DISTINCT ON (k.documento_id, x.cpv_codigo)
       k.documento_id,
       x.cpv_codigo,
       substring(k.cpv_raw FROM ('(?n)^' || x.cpv_codigo || ' (.*)$'))
  FROM contrato AS k
  CROSS JOIN LATERAL unnest(k.cpv_codigos) AS x(cpv_codigo)
 WHERE k.valid_to IS NULL
 ORDER BY k.documento_id, x.cpv_codigo,
          substring(k.cpv_raw FROM ('(?n)^' || x.cpv_codigo || ' (.*)$')) COLLATE "C";

CREATE VIEW v_adjudicacion_pyme AS
SELECT a.*, k.es_pyme
  FROM v_adjudicacion AS a
  JOIN contrato AS k
    ON k.valid_to IS NULL
   AND k.documento_id = a.documento_id
   AND coalesce(k.lote, '-') = coalesce(a.lote, '-')
   AND clave_adjudicatario(k.nif_adjudicatario, k.adjudicatario_raw)
       = clave_adjudicatario(a.nif_adjudicatario, a.adjudicatario_raw);

CREATE VIEW v_cobertura_paginas (libro, figura, ventana, numerador, denominador, poblacion) AS
SELECT 'contratos'::text, 'lote sin CPV legible'::text, NULL::text,
       count(*) FILTER (WHERE a.representa_al_lote AND c.documento_id IS NULL)::numeric,
       count(*) FILTER (WHERE a.representa_al_lote)::numeric,
       'lotes vigentes' || (SELECT marca FROM v_periodo)
  FROM v_adjudicacion AS a
  LEFT JOIN (SELECT DISTINCT documento_id FROM v_cpv_anuncio) AS c
    ON c.documento_id = a.documento_id
 WHERE (SELECT desde IS NULL AND hasta IS NULL FROM v_periodo)
    OR a.documento_id IN (SELECT documento_id FROM v_anuncio_publicado
                           WHERE fecha >= coalesce((SELECT desde FROM v_periodo), '-infinity'::date)
                             AND fecha < coalesce((SELECT hasta FROM v_periodo), 'infinity'::date))
UNION ALL
SELECT 'contratos', 'adjudicatario sin marca PYME', NULL,
       count(*) FILTER (WHERE es_pyme IS NULL)::numeric,
       count(*)::numeric,
       'contratos vigentes' || (SELECT marca FROM v_periodo)
  FROM v_adjudicacion_pyme
 WHERE (SELECT desde IS NULL AND hasta IS NULL FROM v_periodo)
    OR documento_id IN (SELECT documento_id FROM v_anuncio_publicado
                         WHERE fecha >= coalesce((SELECT desde FROM v_periodo), '-infinity'::date)
                           AND fecha < coalesce((SELECT hasta FROM v_periodo), 'infinity'::date));
```

`db/migraciones.MIGRACION_DE_RELACION` gains the three names → `"0039"`.

### Run, then commit

```bash
uv run pytest -n auto tests/db/test_cpv_pyme_paginas.py tests/db/test_definiciones_vigentes.py \
  tests/db/test_migraciones_congeladas.py tests/comandos/test_metricas.py tests/pregunta
```

Commit `migraciones/0039_cpv_pyme_paginas.sql src/boe_agent/db/migraciones.py
tests/db/test_cpv_pyme_paginas.py tests/db/test_definiciones_vigentes.py
tests/comandos/test_metricas.py`: "A2b+A3b, tarea 1: 0039 (sin aplicar) con el CPV de cada
anuncio, la marca PYME de cada adjudicación y las dos compañeras fuera de v_cobertura".

## Task 2: `0039`, the two metric views

Files: `migraciones/0039_cpv_pyme_paginas.sql`, `src/boe_agent/db/migraciones.py`,
`tests/db/test_cpv_pyme_paginas.py`, `tests/db/test_metricas_esquema.py`,
`tests/db/test_definiciones_vigentes.py`, `tests/db/test_periodo.py`,
`tests/comandos/test_metricas.py`.

### Tests first

In `tests/db/test_cpv_pyme_paginas.py` (rows `ORDER BY cpv_codigo NULLS LAST` and `ORDER BY
nif_organo`):

1. `TestLaMetricaCpv.test_sin_periodo`: `SELECT * FROM v_metrica_cpv` equals

   ```python
   [("contratos", "45000000", "Trabajos de construcción", 4, 4, Decimal("933.00")),
    ("contratos", "50700000", "Servicios de reparación y mantenimiento de equipos de edificios",
     1, 2, Decimal("700.00")),
    ("contratos", "71000000",
     "Servicios de arquitectura, construcción, ingeniería e inspección | Servicios de ingeniería",
     2, 2, Decimal("1200.00")),
    ("contratos", None, None, 1, 1, Decimal("50.00"))]
   ```

   (45: 9301, 9302, 9305, 9307 → 100 + 200 + 600 + 33; 71: 9302 and 9304 → 200 + 1,000; the
   `NULL` row is 9306). Mutations, one per run: `count(DISTINCT a.documento_id)` →
   `count(a.documento_id)` (45 gives 5 announcements); the 2nd `FILTER (WHERE
   a.representa_al_lote)` of the file, `lotes` of `v_metrica_cpv` (the 1st is the companion's
   denominator), → `FILTER (WHERE true)` (45 gives 5 lots); `LEFT JOIN v_cpv_anuncio` →
   `JOIN v_cpv_anuncio` (no `NULL` row).
2. `TestLaMetricaCpv.test_con_periodo`: `ENERO` gives 45 `(3, 3, 333.00)`, 50700000 `(1, 2,
   700.00)`, 71000000 with the single label `"Servicios de arquitectura, construcción, ingeniería
   e inspección"` `(1, 1, 200.00)`, no `NULL` row. `FEBRERO` gives 45 `(1, 1, 600.00)`, 71000000
   `"Servicios de ingeniería"` `(1, 1, 1000.00)` and the `NULL` row `(1, 1, 50.00)`. Mutation:
   the 3rd `(SELECT desde IS NULL AND hasta IS NULL FROM v_periodo)` of the file (the companion
   holds the first two) → `true`.
3. `TestLaMetricaCpv.test_no_se_suma_entre_codigos`: the sum of `lotes` over the rows is 9 and the
   sum of `lotes` of `v_metrica_procedimiento` is 8 (9302 counts under two codes); the sum of
   `euros` is 2,883.00 against 2,683.00. This pins the documented non-additivity; its mutation is
   the `DISTINCT ON` one of Task 1, seen here too (the sums become 10 and 3,883.00).
4. `TestLaMetricaPyme.test_sin_periodo`: `SELECT * FROM v_metrica_pyme` equals

   ```python
   [("contratos", UNO, 6, 3, 5, 2, Decimal("2000.00"), Decimal("400.00"), Decimal("1000.00")),
    ("contratos", DOS, 3, 2, 2, 1, Decimal("650.00"), Decimal("600.00"), Decimal("0"))]
   ```

   (UNO: lots 9301 all marked, 9302 none, 9303/1 all, 9303/2 none, 9304/1 mixed; DOS: 9305/1 all,
   9306 none; 9307 has no buyer and is absent). Mutations, one per run: the 1st `FILTER (WHERE
   adjudicaciones_pyme = adjudicaciones)` → `FILTER (WHERE adjudicaciones_pyme > 0)` (UNO
   `lotes_pyme` 3); `adjudicaciones_pyme > 0` and the `AND` after it deleted, in one edit (UNO
   mixed 1,600.00); `count(*) FILTER (WHERE es_pyme)` → `count(*)` (`contratos_pyme`
   equals `contratos`); `WHERE nif_organo IS NOT NULL` → `WHERE true` (a third row).
5. `TestLaMetricaPyme.test_con_periodo_y_suma_por_meses`: `ENERO` gives only
   `("contratos", UNO, 4, 2, 4, 2, 1000.00, 400.00, 0)`; `FEBRERO` gives
   `("contratos", UNO, 2, 1, 1, 0, 1000.00, 0, 1000.00)` and DOS as without a period; every
   column of January plus February equals the figure without a period, per buyer. Mutation:
   the 4th `(SELECT desde IS NULL AND hasta IS NULL FROM v_periodo)` of the file → `true`.

Elsewhere:

6. `tests/db/test_metricas_esquema.py`: `COLUMNAS` gains `v_metrica_cpv` (`libro text,
   cpv_codigo text, cpv_etiquetas text, anuncios bigint, lotes bigint, euros numeric`) and
   `v_metrica_pyme` (`libro text, nif_organo text, contratos bigint, contratos_pyme bigint, lotes
   bigint, lotes_pyme bigint, euros numeric, euros_lotes_pyme numeric, euros_lotes_mixtos
   numeric`), in the file's own format. Red until the views exist.
7. `tests/db/test_definiciones_vigentes.py`: `CUANTAS_METRICAS = 14`, with its comment naming
   `0039`. The other catalog rules (`libro` first, no coverage predicate, upper-cased NIF, period
   read once) must pass unchanged for the two views.
8. `tests/db/test_periodo.py`: `METRICAS` gains both names (its comment says fourteen);
   `TestSinPeriodoNadaCambia` and `TestUnPeriodoSinDatos` then cover them (their seed has no CPV
   and no mark, so `v_metrica_cpv` has its `NULL` row and `v_metrica_pyme` its buyers).
9. `test_cada_relacion_sale_de_su_migracion`: gains `v_metrica_cpv` and `v_metrica_pyme`.

### Implementation

Append to `0039`, with header sections for DA2b-2, DA2b-3 and DA3b-2 (code-level grouping and
why no division names; euros kept and not additive across codes; "PYME" lot means every awardee
marked, `bool_and` skips `NULL`; `coalesce(…, 0)`; nothing read as "no PYME"):

```sql
CREATE VIEW v_metrica_cpv AS
SELECT 'contratos'::text AS libro,
       c.cpv_codigo,
       string_agg(DISTINCT c.cpv_etiqueta, ' | ' ORDER BY c.cpv_etiqueta) AS cpv_etiquetas,
       count(DISTINCT a.documento_id)                          AS anuncios,
       count(*) FILTER (WHERE a.representa_al_lote)            AS lotes,
       sum(a.importe_lote) FILTER (WHERE a.representa_al_lote) AS euros
  FROM v_adjudicacion AS a
  LEFT JOIN v_cpv_anuncio AS c ON c.documento_id = a.documento_id
 WHERE (SELECT desde IS NULL AND hasta IS NULL FROM v_periodo)
    OR a.documento_id IN (SELECT documento_id FROM v_anuncio_publicado
                           WHERE fecha >= coalesce((SELECT desde FROM v_periodo), '-infinity'::date)
                             AND fecha < coalesce((SELECT hasta FROM v_periodo), 'infinity'::date))
 GROUP BY c.cpv_codigo;

CREATE VIEW v_metrica_pyme AS
SELECT 'contratos'::text AS libro,
       nif_organo,
       sum(adjudicaciones)::bigint                                  AS contratos,
       sum(adjudicaciones_pyme)::bigint                             AS contratos_pyme,
       count(*)                                                     AS lotes,
       count(*) FILTER (WHERE adjudicaciones_pyme = adjudicaciones) AS lotes_pyme,
       sum(euros)                                                   AS euros,
       coalesce(sum(euros) FILTER (WHERE adjudicaciones_pyme = adjudicaciones), 0)
                                                                    AS euros_lotes_pyme,
       coalesce(sum(euros) FILTER (WHERE adjudicaciones_pyme > 0
                                     AND adjudicaciones_pyme < adjudicaciones), 0)
                                                                    AS euros_lotes_mixtos
  FROM (SELECT nif_organo,
               documento_id,
               coalesce(lote, '-')                                 AS lote,
               count(*)                                            AS adjudicaciones,
               count(*) FILTER (WHERE es_pyme)                     AS adjudicaciones_pyme,
               sum(importe_lote) FILTER (WHERE representa_al_lote) AS euros
          FROM v_adjudicacion_pyme
         WHERE nif_organo IS NOT NULL
           AND ((SELECT desde IS NULL AND hasta IS NULL FROM v_periodo)
                OR documento_id IN (SELECT documento_id FROM v_anuncio_publicado
                                     WHERE fecha >= coalesce((SELECT desde FROM v_periodo), '-infinity'::date)
                                       AND fecha < coalesce((SELECT hasta FROM v_periodo), 'infinity'::date)))
         GROUP BY nif_organo, documento_id, coalesce(lote, '-')) AS l
 GROUP BY nif_organo;
```

`MIGRACION_DE_RELACION` gains the two names → `"0039"`.

### Run, then commit

```bash
uv run pytest -n auto tests/db tests/comandos/test_metricas.py tests/pregunta
```

Commit the seven files: "A2b+A3b, tarea 2: v_metrica_cpv y v_metrica_pyme en 0039; catorce
métricas".

## Task 3: the `metricas` report, `/metricas`, the pages role and the chat-blindness test

Files: `src/boe_agent/comandos/metricas.py`, `src/boe_agent/web/app.py`,
`src/boe_agent/web/forma.py`, `src/boe_agent/pregunta/libros.py`,
`src/boe_agent/pregunta/esquema.py`, `despliegue/roles_demo.sql`, `tests/apoyo/base_demo.py`,
`tests/comandos/test_metricas.py`, `tests/db/test_cpv_pyme_paginas.py`, `tests/web/test_paginas.py`,
`tests/web/test_app.py`, `tests/web/test_forma.py`, and the partial-base fixes listed below.

### Tests first

In `tests/comandos/test_metricas.py` (the DB ones on Task 1's `sembrada`, imported):

1. `test_las_dos_vistas_van_tras_el_procedimiento`: in `lineas_informe` over `leer_metricas`,
   the `## v_metrica_` headers read `… procedimiento …`, then `## v_metrica_cpv [contratos] (4
   filas)`, then `## v_metrica_pyme [contratos] (2 filas)`, then `## v_metrica_ruta …`. Mutation:
   swap the two entries in `VISTAS`.
2. `test_el_bloque_del_cpv`: the lines from `## v_metrica_cpv` up to `compañeras [contratos]:`
   are the header, `AVISO_CPV` (one element, several lines), and

   ```
      cpv_codigo · cpv_etiquetas · anuncios · lotes · euros
      71000000 · Servicios de arquitectura, construcción, ingeniería e inspección | Servicios de ingeniería · 2 · 2 · 1200.00
      45000000 · Trabajos de construcción · 4 · 4 · 933.00
      50700000 · Servicios de reparación y mantenimiento de equipos de edificios · 1 · 2 · 700.00
      - · - · 1 · 1 · 50.00
   ```

   and the block's companions end with `   lote sin CPV legible: 1/8 = 12.500%  [lotes vigentes]`.
   Mutation: the `AVISOS` entry of `v_metrica_cpv` removed.
3. `test_el_bloque_de_las_pyme`: the column line and the two rows

   ```
      nif_organo · contratos · pyme = contratos_pyme/contratos · lotes · lotes_pyme = lotes_pyme/lotes · euros · euros_pyme = euros_lotes_pyme/euros · mixtos = euros_lotes_mixtos/euros
      Q2826000H · 6 · pyme = 3/6 = 50.000% · 5 · lotes_pyme = 2/5 = 40.000% · 2000.00 · euros_pyme = 400.00/2000.00 = 20.000% · mixtos = 1000.00/2000.00 = 50.000%
      S2801213F · 3 · pyme = 2/3 = 66.667% · 2 · lotes_pyme = 1/2 = 50.000% · 650.00 · euros_pyme = 600.00/650.00 = 92.308% · mixtos = 0/650.00 = 0.000%
   ```

   after `AVISO_PYME`, and the block's companions end with `   adjudicatario sin marca PYME:
   4/10 = 40.000%  [contratos vigentes]`. Mutation: the `mixtos` entry of `PARES` removed.
4. `test_cada_companera_propia_sale_una_vez_y_en_su_bloque`: each of the two figures appears in
   exactly one line of the report, inside its own view's block. Mutation: pass every row of
   `companeras_paginas` to every block.
5. `test_con_periodo_las_propias_van_con_las_del_periodo`: with `ENERO`, the CPV block's
   companions sit under `compañeras [contratos] (del periodo):` and include `   lote sin CPV
   legible: 0/5 = 0.000%  [lotes vigentes, del periodo]`. Mutation: in `leer_metricas`, read
   `v_cobertura_paginas` outside the period's transaction (a separate `leer` call).
6. `test_las_companeras_propias_son_las_de_la_vista`: `SELECT DISTINCT figura FROM
   v_cobertura_paginas` equals the union of `COMPANERAS_PROPIAS`' values. Mutation: rename one
   figure in the map.
7. `TestSinLaMigracionDeA2b` (a base up to `0038`): `metricas._main([])` and
   `metricas._main(["2025-01"])` exit 2 with empty stdout, and stderr names `v_cobertura_paginas
   (migración 0039)`, `v_metrica_cpv (migración 0039)` and `v_metrica_pyme (migración 0039)`.
   Mutation: drop `v_cobertura_paginas` from `TABLAS_EXIGIDAS`.
8. Rewrite `TestSinLaMigracionDeA8b` (design DAb-5): on a base up to `0035`, with and without a
   period, exit 2 naming `0039`'s relations; the docstring says why the "usual report" arm is gone
   and that `cobertura`'s tests keep `0036`'s period check.

In `tests/db/test_cpv_pyme_paginas.py`:

9. `TestElChatNoVeLoQueAnade0039`, in the shape of `test_retraso_convocante.py`'s: the roles file
   minus `roles_sin(RELACIONES_DE_0039)` loses exactly `len(RELACIONES_DE_0039)` lines, each
   `GRANT SELECT ON public.<name> TO boe_demo_paginas;`, and no other line names them; the chat's
   schema text read with the chat role on a base up to `0038` equals the one after applying
   `0039`; it contains neither `cpv` nor `pyme` (case-insensitive). Mutation: add `"v_metrica_cpv"`
   to `esquema.VISTAS` (the fingerprint pin goes red as well).
10. `test_el_rol_de_las_paginas_lee_las_nuevas`: with the pages DSN, `SELECT count(*)` on each
    relation of `RELACIONES_DE_0039` succeeds. Mutation: delete its line from the generated block.

In `tests/web/`:

11. `test_paginas.py::test_metricas_pinta_cpv_y_pyme_con_el_rol_de_las_paginas`: the `demo` seed
    has two single-awardee contracts of €1,000.00 of Q2826000H, with no CPV and no mark (check
    `tests/web/conftest.py` before trusting this), so the page has `## v_metrica_cpv [contratos]
    (1 filas)` with `   - · - · 2 · 2 · 2000.00`, `## v_metrica_pyme [contratos] (1 filas)` with
    `   Q2826000H · 2 · pyme = 0/2 = 0.000% · 2 · lotes_pyme = 0/2 = 0.000% · 2000.00 · euros_pyme
    = 0/2000.00 = 0.000% · mixtos = 0/2000.00 = 0.000%`, and the two companions `2/2 = 100.000%`.
    Mutation: drop `companeras_paginas` from the call in `web/app.py` (pass `[]`).
12. `test_forma.py`: the companion line `   adjudicatario sin marca PYME: 766/1648 = 46.481%
    [contratos vigentes]` forms a neutral measure; `   lote sin CPV legible: 1/8 = 12.500%  [lotes
    vigentes]` keeps the default sense. Mutation: drop `"marca PYME"` from `ETIQUETAS_NEUTRAS`.

### Implementation

- `comandos/metricas.py`: `VISTAS` inserts `"v_metrica_cpv"` and `"v_metrica_pyme"` after
  `"v_metrica_procedimiento"`; `TABLAS_EXIGIDAS` gains `"v_cobertura_paginas"`; `LIBROS`;
  `COLUMNAS` (`"euros DESC NULLS LAST, cpv_codigo"` and `"euros DESC NULLS LAST, nif_organo"`)
  with a comment that `v_metrica_cpv`'s three counts do not add across rows; `PARES` (design
  DAb-3); `AVISOS = {"v_metrica_composicion": AVISO_PRIORIDADES, "v_metrica_cpv": AVISO_CPV,
  "v_metrica_pyme": AVISO_PYME}` replacing the `if`; `COMPANERAS_PROPIAS`;
  `CONSULTA_COMPANERAS_PAGINAS` (`SELECT libro, figura, numerador, denominador, poblacion FROM
  v_cobertura_paginas WHERE ventana IS NULL ORDER BY libro, figura`); `Lectura.companeras_paginas`
  read inside `leer_metricas`' single `leer_varias`; `lineas_informe(…, companeras_paginas)` as a
  required keyword, each block passing `companeras + its own rows` to `lineas_companeras`.
  Update the module docstring (fourteen views, the new invariants). The two warnings, exactly:

  ```python
  AVISO_CPV = (
      "AVISO: un anuncio con varios códigos CPV cuenta en cada uno de ellos, así que anuncios,\n"
      "lotes y euros no se suman entre filas. Dentro de una fila cada lote cuenta una vez; los\n"
      "totales, una vez por lote, están en v_metrica_procedimiento."
  )
  AVISO_PYME = (
      "AVISO: pyme cuenta las adjudicaciones cuyo anuncio dice «El adjudicatario es una PYME.».\n"
      "El BOE no publica un «no»: una adjudicación sin la marca es de un anuncio que no lo dice,\n"
      "no de una empresa que no sea PYME. lotes_pyme y euros_pyme son los lotes con todos sus\n"
      "adjudicatarios marcados, y mixtos los que tienen unos marcados y otros no."
  )
  ```

  Check that no continuation line matches another rule of `web/forma.formar` (none ends in `:`,
  none starts with `#` or holds ` · `).
- Every caller of `lineas_informe` (the web app and about nine test call sites) passes
  `companeras_paginas`; test callers that build `filas` by hand add the two new views. Tests
  that count twelve blocks or list `VISTAS` literally move to fourteen. Any other existing test
  whose expected output changes is a regression of the twelve older blocks: stop and report it.
- `web/app.py`: pass `leida.companeras_paginas`.
- `web/forma.py`: `ETIQUETAS_NEUTRAS` gains `"marca PYME"`, with a line in its comment.
- `pregunta/libros.py`: `LIBRO_DE` gains both views → `_K`.
- `pregunta/esquema.py`: `RELACIONES_PAGINAS` gains `v_cobertura_paginas`, `v_metrica_cpv` and
  `v_metrica_pyme`, and its comment names `0039`. Regenerate the block, never by hand:

  ```bash
  uv run python - <<'EOF'
  from pathlib import Path
  from boe_agent.pregunta import esquema
  p = Path("despliegue/roles_demo.sql"); t = p.read_text(encoding="utf-8")
  i = t.index(esquema.MARCA_INICIO) + len(esquema.MARCA_INICIO) + 1
  j = t.index(esquema.MARCA_FIN)
  p.write_text(t[:i] + esquema.bloque_de_permisos() + t[j:], encoding="utf-8")
  EOF
  git diff despliegue/roles_demo.sql   # exactly three new GRANT lines
  ```

  (adjust the slice to however `tests/db/test_roles_demo.py` reads the block; the diff must show
  only the three lines).
- `tests/apoyo/base_demo.py`: `RELACIONES_DE_0039 = ("v_cobertura_paginas", "v_metrica_cpv",
  "v_metrica_pyme")`, with a comment like `VISTAS_DE_0038`'s.
- Partial-base fixes: every `aplicar_roles(…)` on a base that stops before `0039` adds
  `RELACIONES_DE_0039` to `sin`. Today: `tests/web/test_app.py:44`,
  `tests/db/test_contratos_esquema.py:378`, `tests/db/test_metricas_contratos.py:317`,
  `tests/db/test_cobertura_periodo.py:632`, `tests/db/test_periodo_rapido.py:127` and both calls
  in `tests/db/test_retraso_convocante.py` (line 198: its "after `0038`" base stops before
  `0039` too). Find others with `grep -rn 'aplicar_roles(' tests` and the partial-base pattern
  `grep -rn '< "00' tests`. In `tests/web/test_app.py::test_la_cobertura_con_periodo_en_una_base_sin_0036_es_un_503_que_la_nombra`,
  `/cobertura` keeps its assertions and `/metricas` now asserts a 503 naming `v_metrica_cpv
  (migración 0039)`.

### Run, then commit

```bash
uv run pytest -n auto tests/comandos tests/web tests/pregunta tests/db
```

Commit every file touched: "A2b+A3b, tarea 3: metricas y /metricas sirven el CPV y la marca PYME
con sus compañeras; el chat no ve 0039 (huella 27f0f04ff1fd)".

## Task 4: `ficha` and `/ficha`

Files: `src/boe_agent/db/ficha.py`, `src/boe_agent/comandos/ficha.py`,
`src/boe_agent/pregunta/esquema.py`, `despliegue/roles_demo.sql`, `tests/apoyo/base_demo.py`,
`tests/db/test_ficha_cpv_pyme.py` (new), `tests/comandos/test_ficha.py`,
`tests/db/test_lectura.py`, `tests/web/test_paginas.py`.

### Tests first

In `tests/db/test_ficha_cpv_pyme.py`, on Task 1's `sembrada` (imported), with
`leer_ficha(conn, "nif:…", tablas=comandos.ficha.TABLAS_EXIGIDAS)`:

1. `test_lo_que_compro_y_la_marca_de_a`: for `A`, `contratos.por_cpv` is

   ```python
   (("45000000", "Trabajos de construcción", 2, 2),
    ("50700000", "Servicios de reparación y mantenimiento de equipos de edificios", 1, 1),
    ("71000000", "Servicios de ingeniería", 1, 1))
   ```

   `con_marca_pyme` is 3 of `n` 4, and `marca_por_adjudicacion` is
   `(("BOE-B-2025-9303", "2", None), ("BOE-B-2025-9301", None, True), ("BOE-B-2025-9307", None,
   True), ("BOE-B-2025-9304", "1", True))` (own money 400, 100, 33, then the shared lot).
   Mutation: in the CPV query, `ORDER BY 4 DESC, 3 DESC, 1` → `ORDER BY 1`.
2. `test_b_por_cpv_y_sin_marca`: for `B`, `por_cpv` is `(("71000000", "Servicios de
   arquitectura, construcción, ingeniería e inspección | Servicios de ingeniería", 2, 2),
   ("45000000", "Trabajos de construcción", 1, 1))` and `con_marca_pyme` 0. Mutation: the 1st
   `count(DISTINCT a.documento_id)` → `count(a.documento_id)` in that query.
3. `test_las_companeras_de_las_paginas`: `companeras_paginas` holds the two rows of Task 1's test
   3 (with `ventana` `None`). Mutation: drop the query from `_CONSULTAS_COMUNES`.

In `tests/comandos/test_ficha.py`:

4. `test_las_lineas_de_siempre_no_cambian`: build a `Ficha` with a `BloqueContratos` that has
   `compartidos` and none of the new fields; then the same with `por_cpv`, `con_marca_pyme`,
   `marca_por_adjudicacion` and `companeras_paginas` filled. Removing the new lines from the
   second output gives exactly the first, and the new contract lines sit right after the
   `importe_lote es el del lote entero…` line. Mutation: `con_marca_pyme: int | None = None` →
   `= 0` in the dataclass.
5. `test_ficha_de_a_con_marcas_mezcladas` (DB, `_ejecutar` on the seed with `A`): the output
   contains, in this order and consecutively, the fourteen lines of design DAb-4's example, and the
   coverage block ends its companions with `contratos/lote sin CPV legible: 1/8 = 12.500%  [lotes
   vigentes]` and `contratos/adjudicatario sin marca PYME: 4/10 = 40.000%  [contratos vigentes]`.
   Mutation: show the per-award list whenever `con_marca_pyme < n`.
6. `test_ficha_de_c_toda_marcada`: for `C`, the new contract lines are exactly

   ```
      qué se compró, por código CPV del anuncio (2 filas)
      cpv_codigo · cpv_etiquetas · anuncios · contratos
      45000000 · Trabajos de construcción · 1 · 1
      50700000 · Servicios de reparación y mantenimiento de equipos de edificios · 1 · 1
      un anuncio con varios códigos cuenta en cada código; estas filas no se suman
      adjudicaciones con marca PYME: 2/2 = 100.000%  [sus contratos vigentes]
   ```

   Mutation: print the `sin marca:` line always.
7. `test_ficha_de_b_sin_marca`: for `B`, the CPV lines of test 2, then
   `   adjudicaciones con marca PYME: 0/2 = 0.000%  [sus contratos vigentes]` and the `sin marca:`
   line, and no `marca PYME por adjudicación` line. Mutation: the list's condition
   `0 < con_marca_pyme < n` → `con_marca_pyme < n`.
8. Rewrite `TestEsquemaIncompleto.test_sin_0018_un_texto_sale_con_2_nombrando_la_funcion`: a full
   base with `DROP FUNCTION buscar_entidades(text)` (as the `0024` test does), exit 2 naming
   `buscar_entidades(text) (migración 0018)`. If a dependency blocks the `DROP`, stop and report.
9. Rewrite `test_sin_0029_un_nif_y_un_texto_salen_con_2_nombrando_la_funcion` (both entries):
   on a `0028` base, exit 2 naming `v_adjudicacion_pyme (migración 0039)`, `v_cobertura_paginas
   (migración 0039)` and `v_cpv_anuncio (migración 0039)`, with no `UndefinedColumn`; rename it
   to say so. Mutation: drop `v_cpv_anuncio` from `ficha.TABLAS_EXIGIDAS`.

In `tests/db/test_lectura.py`:

10. `test_exigir_funciones_nombra_la_de_0029`: on a `0028` base, `exigir_funciones(conn,
    tablas=("v_adjudicacion", "contrato"), firmas=(FUNCION_DE_0029,))` raises `EsquemaIncompleto`
    with `clave_adjudicatario(text,text) (migración 0029)`. It keeps the pin that test 9 used to
    hold. Mutation: map the function to `"0028"` in `MIGRACION_DE_FUNCION`.

In `tests/web/test_paginas.py`:

11. `test_la_ficha_pinta_el_cpv_y_la_marca`: `/ficha?q=A08435356` on the `demo` seed shows
    `   - · - · 1 · 1` in a table under `qué se compró, por código CPV del anuncio (1 filas)`, the
    measure `adjudicaciones con marca PYME: 0/1 = 0.000%  [sus contratos vigentes]` with the
    neutral sense, and the two companions. Derive the figures from the seed again before writing
    them. Mutation: drop the CPV grouping from `lineas_ficha`.

### Implementation

- `db/ficha.py`: `TABLAS_EXIGIDAS` gains `"v_adjudicacion_pyme"`, `"v_cpv_anuncio"`,
  `"v_cobertura_paginas"`. `_CONSULTAS_COMUNES` gains `"companeras_paginas"` (the six columns of
  `v_cobertura_paginas`, `WHERE ventana IS NULL ORDER BY libro, figura`). `_CONSULTAS_DE_CONTRATOS`
  gains:

  ```sql
  -- contratos_por_cpv
  SELECT c.cpv_codigo,
         string_agg(DISTINCT c.cpv_etiqueta, ' | ' ORDER BY c.cpv_etiqueta),
         count(DISTINCT a.documento_id), count(*)
    FROM v_adjudicacion AS a
    LEFT JOIN v_cpv_anuncio AS c ON c.documento_id = a.documento_id
   WHERE upper(a.nif_adjudicatario) = %(nif)s
   GROUP BY c.cpv_codigo
   ORDER BY 4 DESC, 3 DESC, 1 NULLS LAST
  -- contratos_marca_pyme
  SELECT documento_id, lote, es_pyme FROM v_adjudicacion_pyme
   WHERE upper(nif_adjudicatario) = %(nif)s
   ORDER BY importe_propio DESC NULLS LAST, documento_id, lote
  ```

  `BloqueContratos` gains `por_cpv: tuple[tuple, ...] = ()`, `con_marca_pyme: int | None = None`,
  `marca_por_adjudicacion: tuple[tuple, ...] = ()`; `leer_ficha` sets `con_marca_pyme` to the
  number of `True` in `contratos_marca_pyme`. `Ficha` gains `companeras_paginas: tuple[tuple,
  ...] = ()`. Update the module docstring's invariants (the ficha still defines no coverage
  figure: both rows are read from a view).
- `comandos/ficha.py`: after the `compartidos` lines, when `k.por_cpv`: the grouping `qué se
  compró, por código CPV del anuncio` with columns `cpv_codigo · cpv_etiquetas · anuncios ·
  contratos` (through `_lineas_agrupacion`) and the note line; when `k.con_marca_pyme is not
  None`: the measure line through `Cuota(…, "sus contratos vigentes")`, the `sin marca:` line if
  `con_marca_pyme < n`, and the list `marca PYME por adjudicación` (`documento_id · lote ·
  marca_pyme`, `sí` or `sin marca`) if `0 < con_marca_pyme < n`. `lineas_cobertura` appends
  `cobertura.lineas(f.companeras_paginas)` after `cobertura.lineas(f.companeras)`. Update the
  module docstring.
- `pregunta/esquema.py`: `RELACIONES_PAGINAS` gains `v_adjudicacion_pyme` and `v_cpv_anuncio`;
  regenerate `roles_demo.sql`'s block as in Task 3 (two new lines); `RELACIONES_DE_0039` gains the
  two names, so Task 3's tests 9 and 10 cover them.

### Run, then commit

```bash
uv run pytest -n auto tests/comandos tests/db tests/web tests/pregunta
```

Commit every file touched: "A2b+A3b, tarea 4: la ficha dice qué se compró y si el BOE marca
PYME cada adjudicación; las dos compañeras en su cobertura".

## Task 5 (controller): clone check, docs, PROGRESS, full suite, review

1. Clone check, following `.claude/skills/verify/SKILL.md`. Taking the `pg_dump` of 5433 may need
   the owner's word: if the session refuses it, stop and ask the owner, and try no other route.
   On the clone, run `migraciones.aplicar` (it applies `0039` only), then compare old against new
   with the skill's two-worktree method (`main` `449ebe8` and this branch): `metricas` and
   `metricas 2025-01` exit 0, the twelve older blocks are byte-identical, and the two new ones
   match design §5 (49 CPV rows with `anuncios` adding to 1,451; per-buyer sums 1,648 / 882 /
   1,541 / 845 / €2,029,756,308.06; the companions 0/1,541 and 766/1,648). `ficha` for
   `A28512598` and for one awardee in each SME case exits 0, and its old lines match `main`'s.
   Record the exact cents of `euros_lotes_pyme` and `euros_lotes_mixtos`. Read the chat's
   fingerprint with the chat role on the clone after `roles_demo.sql`: `27f0f04ff1fd`.
2. Docs, each a dated note or line, prose by the humanizer rules: `AGENTS.md` (migrations line:
   `0039` written, not applied, next new is `0040`; the `ficha` usage comment), `pendientes.md`
   (A2 and A3 rows: A2b and A3b served on the pages by `0039`; still left the chat with C8, the
   free-text codes and the wording-drift guard; a new O-9 row with design §3's five steps),
   `estado-actual.md`, `hechos-medidos.md` (design §1 with its provenance), and
   `postproceso/04-metricas.md` (the two metrics and their companions).
3. `PROGRESS.md` §71 above §70: what was built, the decisions by name, the clone figures, the
   suite count, O-9.
4. The full offline suite, fresh, then lint and types:

   ```bash
   export PYTHONDONTWRITEBYTECODE=1
   uv run pytest -n auto        # db tests need Docker; never with -m red
   uv run ruff check
   uv run mypy
   ```

5. An adversarial review of the branch against the design (one Opus subagent), fixes, the suite
   again, then the merge procedure of `AGENTS.md`: re-check `main` first, and leave applying
   `0039` (O-9) to the owner.
