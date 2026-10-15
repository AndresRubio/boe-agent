# Unit P5b — "The award route, stored and served as a bracket". Design, 2026-09-25

**Built 2026-09-25** (`PROGRESS.md` §37). `0027` unapplied on 5433. *(Applied and frozen there
the same day, 2026-09-25, by `migracion.aplicada_en` as `PROGRESS.md` §48 reads it; annotated
2026-10-15.)*

**Approved proposal:** [`2026-09-25-unidad-p5b-ruta-en-horquilla-propuesta.md`](2026-09-25-unidad-p5b-ruta-en-horquilla-propuesta.md)
(the owner's decisions 1 and 2, `PROGRESS.md` §35). **Plan:**
[`../plans/2026-09-25-unidad-p5b-ruta.md`](../plans/2026-09-25-unidad-p5b-ruta.md).
**Roadmap:** step 4 of [`postproceso/03-clasificacion.md`](postproceso/03-clasificacion.md)
(*"Persist `ruta_concesion`, `metodo_clasificacion`, `version_clasificador`"*) and the
award-route line of [`postproceso/04-metricas.md`](postproceso/04-metricas.md).

**Migration `0027`.** `0026` is S6b's, planned in parallel. P5b is built **after S6b is
merged**, and nothing here assumes what `0026` contains. **Zero live requests and zero writes
to 5433** were spent on this document.

## 1. Measured (read-only, 5433, 2026-09-25)

Every figure is from a `SELECT` in a read-only session on
`postgresql://boe:boe@localhost:5433/boe`. The classifier figures come from running
`clasificar` (`regex-v1`) in Python over the titles read. Nothing was written.

| fact | value |
|---|---|
| `migracion` rows / newest | 25 / `0025_metricas_nif_adjudicatario` |
| current `concesion` rows / distinct `id_convocatoria` | 41,178 / **1,135** |
| convocatorias with more than one distinct title among current rows | **0** (also 0 across all versions) |
| convocatorias whose current rows span more than one `nivel1` | **0** |
| convocatorias whose only rows are non-current | 0 (35 of 41,213 rows are non-current) |
| longest current title | 255 characters |
| `ruta_convocatoria`, `v_ruta_convocatoria`, `v_metrica_ruta` | none exist |

Per `nivel1`, current grants: ESTADO 114 convocatorias · €294,112,029.12; AUTONOMICA 317 ·
€220,368,241.29; LOCAL 684 · €215,265,682.02; OTROS 20 · €3,810,739.40. Total
€733,556,691.83.

**The proposal's preview reproduces exactly** (convocatorias; € millions):

| nivel1 | directa | of which R5 | convenio | competitiva | sin_determinar |
|---|---|---|---|---|---|
| ESTADO | 9 · 32.8 | 1 · 2.7 | 0 · 0 | 62 · 91.0 | 43 · 170.3 |
| AUTONOMICA | 16 · 17.9 | 1 · 2.0 | 37 · 41.0 | 138 · 95.1 | 126 · 66.4 |
| LOCAL | 280 · 24.6 | 123 · 12.0 | 138 · 8.8 | 124 · 55.0 | 142 · 126.8 |
| OTROS | 0 · 0 | 0 · 0 | 1 · 0.3 | 18 · 3.5 | 1 · 0.0 |

Rules over the 1,135 titles: `ninguna` 312, R7 270, R2 154, R1 152, R5 125, R3 55, **R6 26**,
R1+D 24, R4 9, R4-PAC 8.

**The held-out error, recomputed at runtime** (`evaluar(cargar_prueba())`, no database). It
matches `PROGRESS.md` §35: `concesion_directa` precision 29/29 and recall 29/43 over all
strata; ESTADO 3/3 and **3/9**, AUTONOMICA 2/2 and 2/3, LOCAL 24/24 and 24/31. **OTROS has 0
held-out rows**, so its bracket has no measured error.

## 2. Settled by the owner (not reopened)

- Build on `regex-v1`. The guide's labels do not change.
- The headline is **a bracket**. Per `nivel1`, side by side: direct from the title (with R5 as
  its own sub-row), convenio, competitive and `sin_determinar`. Each is given as convocatorias
  and as euros (`ayuda_equivalente` over current grants). **Never a single direct-award
  share.**
- `regex-v1`'s measured held-out error is printed next to the bracket every time. It shows
  precision and recall per stratum as pairs with n, calls the direct count a **floor**, and
  shows ESTADO's recall of 3/9. It is computed at runtime from the packaged held-out file
  (no database), never hard-coded.
- Storage is a table keyed by `(id_convocatoria, version)`, so versions coexist. It holds
  `clase, regla, metodo, version, clasificado_en`, with a CHECK on `clase` against the four
  classes.
- The command that fills the table classifies titles only and makes no request. **Running
  it on 5433 is the owner's call.**

## 3. Decisions taken here

**Irreversible once `0027` is applied** (it freezes the checksum): DP5b-1, 2, 3, 4 and 7.
**Reversible** (Python, or a later migration): DP5b-5, 6, 8 and 9.

- **DP5b-1 — the table (irreversible).**
  - `ruta_convocatoria (id_convocatoria bigint, version text, clase text, regla text,
    metodo text, clasificado_en timestamptz DEFAULT now())`, all `NOT NULL`, with
    `PRIMARY KEY (id_convocatoria, version)`.
  - Named CHECKs:
    - `ruta_convocatoria_clase_es_una_de_las_cuatro` (the four literals);
    - `ruta_convocatoria_version_no_vacia`;
    - `ruta_convocatoria_regla_no_vacia`;
    - `ruta_convocatoria_metodo_no_vacio`.
  - The proposal said the classes "come from `CLASES` through a CHECK". SQL cannot import
    Python, so the CHECK carries literals and a text test binds them to `CLASES`, as
    `test_mascara.py` does for `MASCARA`.
  - The title is not stored: `(title, version)` determines the row, and the title is in
    `concesion`.
  - There is no CHECK on `regla`'s values, because a later version may add rules.
- **DP5b-2 — how the served version is picked (irreversible shape, changeable by a later
  migration).**
  - The helper view `v_ruta_convocatoria` joins `ruta_convocatoria` on
    `version = 'regex-v1'`, a literal. A text test binds the literal to
    `clasificador_ruta.VERSION`. So a `regex-v2` fails the suite until its unit ships a
    migration that re-points this one small view (`CREATE OR REPLACE`, same columns), and
    nothing else needs re-creating.
  - Rejected: "the version of the latest run". `clasificado_en` only moves on rows that
    changed, so "latest" would depend on what changed. And it would take a run ledger.
- **DP5b-3 — the population and the grain (irreversible).** `v_ruta_convocatoria` is one row
  per `(id_convocatoria, nivel1)` over current grants. It reads `v_concesion_rollup` (no
  `importe`), with `concesiones`, `euros` = `sum(ayuda_equivalente)`, and `clase, regla,
  version` from a `LEFT JOIN`.
  - There is no `convocatoria` table, so the title and `nivel1` come from the current grants.
  - A convocatoria spanning two strata would count once in each (measured 0 of 1,135).
  - A `GROUP BY` view cannot be updated, so an `INSERT` into it fails, as the house's other
    views do.
- **DP5b-4 — the unclassified are counted, not dropped (irreversible).**
  - A convocatoria with current grants and no row of the served version comes out with
    `clase` NULL. `v_metrica_ruta` excludes it, as `0019` excludes grants without
    `convocante_id`.
  - `v_cobertura` gains two `concesiones` rows that count what is excluded:
    - `convocatoria sin ruta clasificada`: the count of `clase IS NULL` over
      `convocatorias con concesiones vigentes`;
    - `dinero de convocatoria sin ruta`: the euros over `euros de ayuda_equivalente
      vigentes`.
  - `metricas` already prints the concesiones companions after every metric. `0027`
    re-creates `v_cobertura` from **the latest definition at build time** (S6b's `0026`, if
    it re-created it), copied character for character, with the two branches appended.
- **DP5b-5 — no current grants (reversible).** A row whose convocatoria no longer has current
  grants is **kept**, never `DELETE`d. It is not served, and `rutas` reports it as
  `retenidas`.
- **DP5b-6 — the writer is a new entry point, `comandos.rutas` (the nineteenth).**
  - Why not a subcommand:
    - `evaluar_ruta` is database-free by test (an `ast` import check);
    - `metricas` is read-only.
  - Like `entidades`/`convocantes`, `rutas` applies pending migrations, recomputes in one
    transaction and commits.
  - **Idempotent:**
    - it reads the rows of its version and classifies the latest current title of each
      convocatoria (`valid_from DESC, version_id DESC`);
    - it writes only new or changed rows (`INSERT … ON CONFLICT … DO UPDATE`);
    - an unchanged row gets **no write**, so its `xmin` and `clasificado_en` stay put, and
      that is tested.
  - It prints counts and one pair (convocatorias with more than one current title). It
    prints **no class distribution**, so no share is printed outside the bracket.
- **DP5b-7 — `v_metrica_ruta`, wide (irreversible).**
  - One row per `(version, nivel1)`: `libro, version, nivel1, convocatorias, euros`, then
    `convocatorias_<clase>, euros_<clase>` for the four classes in `ORDEN_CLASES` order. The
    R5 pair `convocatorias_r5, euros_r5` and the R6 pair `convocatorias_r6, euros_r6` (both
    subsets of `concesion_directa`) come right after the direct pair.
  - Both pairs are printed as sub-rows of the direct column (DP5b-9).
  - Like `0019`, it holds no coverage predicate and no percentage.
  - The literals `'R5'` and `'R6'` are bound by a text test to rule names in `clasificador_ruta`.
- **DP5b-8 — the report (reversible).**
  - `v_metrica_ruta` is appended to `metricas.VISTAS`, with a body of its own inside the
    same loop step, so its companions still follow it.
  - **No percentage anywhere in the block.** Each cell is `n/N convocatorias · e/E €`.
  - The direct column is labelled `directa (título)`, with two sub-rows, each with its pair
    of convocatorias and euros (DP5b-9).
  - Under the rows comes the held-out error block: per stratum, the four classes as
    precision `a/b` and recall `c/d`, with n.
  - Then the floor sentence, printed only while direct precision is `n/n` with `n > 0` (and
    if it ever is not, it says so instead), with ESTADO's recall.
  - The error is computed **before connecting**. A packaged file that fails to load exits 2
    before any output, so the bracket is never printed without it.
  - If the view serves a version other than `VERSION`, the rows and the error are replaced
    by one line naming both versions.
  - The line `no computable: ruta de concesión` goes away.
  - `TABLAS_EXIGIDAS` gains `v_ruta_convocatoria` and `ruta_convocatoria`. So **`metricas`
    exits 2 on any base without `0027`, including 5433 until the owner applies it**, as P7
    chose for bases without `0019`.
- **DP5b-9 — the direct column and its sub-rows (reversible).** It is the class
  `concesion_directa`, so it includes **R6** (one named recipient; 26 of January's
  convocatorias). R6 is inferred from the title, not stated in it, so the column is never
  labelled "stated in the title".
  - *Ruled 2026-09-25 by the controller, to whom the owner left the call.* The headline
    column is `directa (título)`, with two sub-rows, each with its convocatorias and euros
    pairs:
    - `de ellas R5, asignaciones fijadas por destinatario`;
    - `de ellas R6, un destinatario nombrado (inferido, no dicho)`.
  - Both sub-rows are inside the direct column, never added to it.

## 4. Acceptance criteria

- **P5b-C1.** `ruta_convocatoria` refuses a fifth class, and two versions of one convocatoria
  coexist. The CHECK's literals equal `CLASES` (text test).
- **P5b-C2.** `rutas` writes one row per convocatoria with current grants, equal to
  `clasificar(title)`. A second run writes nothing (`xmin` unchanged). A changed title
  rewrites that row only. A convocatoria that lost its current grants keeps its row.
- **P5b-C3.** `v_ruta_convocatoria` serves only `regex-v1` rows, and its literal equals
  `VERSION` (text test).
- **P5b-C4.** Over a seeded base:
  - `v_metrica_ruta` gives the exact per-`nivel1` pairs;
  - R5 and R6 are inside the direct pair and also in their own pairs;
  - an unclassified convocatoria is absent from it and present in the two new `v_cobertura`
    rows.
- **P5b-C5.** `0027`'s `v_cobertura` body starts with the previous definer's, character for
  character, and adds exactly the two rows. The previous definer is found at test time, never
  named.
- **P5b-C6.** Every enumeration of the metric views, the serving views and the concesiones
  companions includes the new ones: the schema, C13, `TestLasCompaneras`, BDD and the report
  tests.
- **P5b-C7.** `metricas` prints the bracket for each `nivel1` with the error block computed
  from `evaluar(cargar_prueba())`, with no `%` in the block. The direct column reads
  `directa (título)`, with the R5 and R6 sub-rows. A version mismatch prints the
  refusal line. `no computable: ruta de concesión` is gone.
- **P5b-C8.** `rutas` is the nineteenth entry point: `AGENTS.md` says so, and it imports
  nothing from `red`.

## 5. Open for the owner

1. **Run `rutas` on 5433.** It applies `0026` and `0027` there and freezes them. Until then,
   `metricas` exits 2 on 5433.
*(R6 was question 2 until the controller's ruling of 2026-09-25, now DP5b-9.)*
