# Unit S8 — The serving views. Design, 2026-09-22

Three views and one rule: **nothing is served without the numbers that say how much of it
is missing.** `v_concesion_rollup` is the surface anyone may aggregate, and it does not
contain `importe`. `v_adjudicacion` is the same for contracts. `v_cobertura` is the table of
companions — quarantine rate, unattributed share, discard count, soft-flag rate — each one a
numerator, a denominator and the name of its population, and **never a percentage**.

**Zero live requests were spent on this document.** Every figure comes from one of three
places, named at the figure: the development database on port **5433**, read-only, with
migrations `0001`–`0008` applied (BDNS January 2025 — it holds **no** BOE table); the 47
announcement XMLs in `tests/fixtures/boe/anuncios/` under `boe_agent.parseo.anuncios`; or a
prior measurement cited with its date and its denominator. **Nothing was written anywhere**,
no migration was applied, and no testcontainer was needed for the measurements below.

Implements [`storage/IMPLEMENTATION-ORDER.md`](storage/IMPLEMENTATION-ORDER.md) §S8.
Model: [`storage/01-model.md`](storage/01-model.md) §"Serving views".
Amounts: [`storage/02-importes.md`](storage/02-importes.md) §Enforcement.
Coverage: [`ingestion/06-validation.md`](ingestion/06-validation.md) §"Coverage as a
published number", and [`ingestion/IMPLEMENTATION-ORDER.md`](ingestion/IMPLEMENTATION-ORDER.md)
§10, with which this unit pairs.

**S8 sits on top of S5 and S7.** S5 is built (`0012`, `PROGRESS.md` §20) and applied to no
persistent database. **S7 is designed and not yet finished**
([`2026-09-22-unidad-s7-organo-design.md`](2026-09-22-unidad-s7-organo-design.md) and its
plan); this design takes its tables as that design specifies them and **says so wherever a
view needs something S7 does not provide**. `0014` cannot be written before `0013` exists:
see §6 and decision **DS8-7**.

---

## 1. The populations, measured 2026-09-22

### 1.1 Population A — the development database, read-only

`postgresql://boe:boe@localhost:5433/boe`, `SET default_transaction_read_only = on`,
migrations `0001`–`0008`. Sixteen tables; `convocante`, `organo`, `contrato`,
`l0_documentos` and `observaciones_boe` are **not among them**, so no figure below about a
contract or a payer dimension comes from here.

| figure | numerator / denominator | value |
|---|---|---:|
| current `concesion` rows | `count(*) WHERE valid_to IS NULL` | **41,170** |
| versions stored | `count(*)` | **41,170** |
| tombstones | `count(*) WHERE valid_to IS NOT NULL` | **0** |
| `fecha_concesion` span | min/max over current rows | **2025-01-01 … 2025-01-31** |
| unattributed rows | `nif_beneficiario IS NULL` / current rows | **2,943 / 41,170 = 7.148 %** |
| unattributed money | `sum(ayuda_equivalente) FILTER (…)` / `sum(ayuda_equivalente)` | **182,354.99 / 733,729,335.83 € = 0.0249 %** |
| soft flag | `ayuda_supera_importe` / current rows | **0 / 41,170 = 0.000 %** |
| quarantine | rows in `cuarentena` | **0**, of which open **0** |
| entities | `count(*) FROM entidad` | **27,374** |
| L0 pages | `count(*) FROM l0_paginas` | **271** over **34** ventanas |
| L0 discards, all ventanas | `sum(registros_descartados)` / `sum(registros + registros_descartados)` | **2,428,540 / 2,470,568 = 98.299 %** *(2026-09-23: inflated by 422 / 700 — this sums every stored fetch, and page 0 of 2026-09-04 was stored twice; unit S8b, `0023`)* |
| L0 discards, January only | same, `ventana LIKE '2025-01%'` | **2,427,385 / 2,468,555 = 98.332 %** |

**The two discard figures are two populations and the table holds both.** The 34 ventanas
run from `2025-01-01` to `2026-09-05`: January's 31 days plus the three fixture days unit 2
and unit 6 captured. A discard rate quoted without saying which is a different claim by
0.033 points — small here, and the mechanism that makes it small is nothing more than the
extra days being tiny.

**A measured equality that must not become an assumption.** For **31 of 31** January
ventanas, `sum(l0_paginas.registros)` equals `count(*)` of current `concesion` rows with
`fecha_concesion = ventana`, and **0** ventanas have no rows. That is not an invariant: it
holds because the sweep's window parameter is `fechaDesde`/`fechaHasta` over
`fechaConcesion` and each window is one day. `l0_paginas.ventana` carries **no** CHECK
restricting it to a single ISO date — `cuarentena`, `l0_documentos`, `observaciones_boe` and
`contrato_cuarentena` all have one, and `l0_paginas` does not — so `'2025-01-01/2025-01-31'`
is a legal value there today. **Therefore no view may write `ventana::date`**, and criterion
**C10** exists to keep it that way.

### 1.2 Population B — the announcement fixtures

The 47 XMLs in `tests/fixtures/boe/anuncios/`, parsed with `boe_agent.parseo.anuncios` as it
stands in the working tree (`PARSER_VERSION = "anuncios_l1/3"` — S7's parser task has landed
in the tree while this was written; see §8's note on provenance).

| figure | value |
|---|---:|
| announcements that are formalizaciones | **29** of 47 |
| `contrato` rows they would produce | **30** |
| quarantined | **0** of 29 |
| rows with `nif_adjudicatario IS NULL` | **0** of 30 |
| rows with a **masked** NIF (contains `*`) | **4** of 30 = **13.33 %** |
| rows carrying a `lote` | **3** of 30 |
| rows with `importe_adjudicacion = 0` | **0** of 30 |

The 13.33 % is the figure `migraciones/0010_l1_contratos.sql`'s own header already records
(`****6603*`); it is restated here because it decides **DS8-2**, not because it is new.

Everything about the buyer — 26 distinct `nif_organo` over the 30 rows, 18 over the 29
announcements, 3 NIFs under two names, 1 under two NUTS — is **S7's measurement**, cited
from its design §1 and not re-derived here.

### 1.3 What neither population contains

No BOE row exists in any persistent database. There is no `contrato`, no `organo`, no
`observaciones_boe` row anywhere but a testcontainer. **Every contracts figure in this
document is therefore a definition with a fixture behind it, never a reading**, and §9 says
what that costs.

---

## 2. Where S8 ends and P7 begins

`postproceso/IMPLEMENTATION-ORDER.md` §P7 is *"metric views … no metric can be rendered
without its quarantine / unattributed / unclassified companions"*. The line between the two
units is a single sentence:

> **S8 publishes no metric.** It publishes the two populations a metric would be computed
> over, and the companions every metric will have to carry. P7 publishes the metrics and
> enforces the carrying.

Concretely, and so that neither unit builds the other's half:

| belongs to S8 | belongs to P7 |
|---|---|
| `v_concesion_rollup`, `v_adjudicacion` — row-grain, no aggregation | concentration, top-1/top-3, HHI, funder dependency, repeat pairs |
| `v_cobertura` — the companions, as numerator/denominator/population | `retraso_publicacion`, month-end concentration, procedure mix |
| the rule that `importe` is absent from the aggregation surface | money by `tipo_entidad`, by `finalidad`, by `nivel1`, by `instrumento` |
| the populations, with their names | the caveat text that must accompany a priorities chart |

**P7 may not define a coverage figure of its own.** A metric view joins `v_cobertura` or
takes its numbers from it; a second definition of "unattributed share" in a metric view is
the defect this unit exists to prevent, and it is the same defect as a second definition of
"changed" or of a denominator. The same rule applies backwards: **S8 does not restate the
figures that already have an owner in Python.** `comandos/conciliacion.py` owns the
reconciliation against `grandesbeneficiarios` and every quota in it; `db/entidades.py` owns
the unattributed and `forma_juridica` quotas as *printed*; `db/convocantes.py` and S7's
`db/organos.py` own the dimension coverage. §4.3 says which of those `v_cobertura`
deliberately does not carry, and why.

---

## 3. The three views

All three are **plain** views (§5), all three read only current rows, and none of them
aggregates anything except `v_cobertura`, whose aggregates *are* the denominators.

### 3.1 `v_concesion_rollup`

```sql
CREATE VIEW v_concesion_rollup AS
SELECT c.id,
       c.cod_concesion,
       c.fecha_concesion,
       c.fecha_alta,
       c.nif_beneficiario,
       c.beneficiario_raw,
       c.id_persona,
       c.ayuda_equivalente,          -- la única columna de dinero de esta vista
       c.ayuda_supera_importe,       -- la bandera blanda viaja con la fila
       c.instrumento,
       c.instrumento_raw,
       c.id_convocatoria,
       c.numero_convocatoria,
       c.convocatoria,
       c.descripcion_cooficial,
       c.nivel1, c.nivel2, c.nivel3,
       c.codigo_invente,
       g.convocante_id,              -- NULL = la dimensión aún no se ha proyectado
       c.tiene_proyecto,
       c.url_br
FROM concesion AS c
LEFT JOIN convocante_grafia AS g
       ON g.nivel1_raw = c.nivel1
      AND g.nivel2_raw IS NOT DISTINCT FROM c.nivel2
      AND g.nivel3_raw IS NOT DISTINCT FROM c.nivel3
WHERE c.valid_to IS NULL;
```

**The rule for the column list is one sentence, so that a closed-set test can hold it:**
every domain column of `concesion` except `importe`, plus `convocante_id`. No `version_id`,
no `content_hash`, no `fila_hash`, no `valid_from`/`valid_to`/`ingested_at`, no `source_url`,
no `parser_version` — the view is per *current row*, and lineage is per *version*. `id` is
the way back to the detail row, which is where `02-importes.md` says `importe` lives.

Three things that are decisions, not style:

- **`LEFT JOIN`, never `INNER`.** `convocante` is derived and recomputable and today exists
  in no persistent database. An inner join would make the money disappear until someone runs
  a projection — a serving view whose total depends on whether a *dimension* has been built
  is the failure this repository has recorded twice under other names.
- **`IS NOT DISTINCT FROM` on the nullable levels**, for the reason S5's design records after
  executing it: with `=`, the 12 January payers with a null `nivel3` (251 rows) match
  nothing and their `convocante_id` is silently NULL. The operator is copied from S5's
  coverage query on purpose; it is the same join.
- **No fan-out is possible**, and it is the schema that guarantees it, not care:
  `0012`'s `convocante_grafia_por_triple` is a UNIQUE index on `clave_grafia` **alone**, so a
  raw triple belongs to at most one payer. C2 asserts the row count anyway, because a guarantee
  nobody checks is a comment.

### 3.2 `v_adjudicacion`

```sql
CREATE VIEW v_adjudicacion AS
SELECT k.documento_id,
       k.lote,
       k.adjudicatario_raw,
       k.nif_adjudicatario,
       (k.nif_adjudicatario IS NULL
        OR k.nif_adjudicatario LIKE '%*%')  AS adjudicatario_sin_clave,
       k.importe_adjudicacion,
       k.nif_organo,
       k.organo_raw,
       k.nuts_organo,
       k.departamento_codigo,
       k.departamento_raw,
       o.dominio_politica                   -- NULL = sin fila en `organo`; 0 = sin mapear
FROM contrato AS k
LEFT JOIN organo AS o ON o.nif_organo = k.nif_organo
WHERE k.valid_to IS NULL;
```

- **There is no `WHERE nif_adjudicatario IS NOT NULL`,** although `01-model.md` §"Serving
  views" says *"lots where `nif_adjudicatario IS NOT NULL`"*. That sentence was written about
  a `lote` table that does not exist, where a null awardee meant a **deserted lot**. In
  `contrato`, which is what unit 8 built, a row **is** an award — `adjudicatario_raw` is `NOT
  NULL` and unawarded lots never become rows at all — and a null or masked NIF means only
  that the source did not publish a usable key. Measured: **0 of 30** fixture rows would be
  dropped by that filter today and **4 of 30** carry a mask, so the filter is a silent
  award-dropper that this corpus cannot see. Decision **DS8-2**; the model's line is amended
  by the plan's last task.
- **`adjudicatario_sin_clave` is computed once, here.** It is the contracts half of the
  unattributed share, and `v_cobertura` uses the same predicate. Two spellings of `LIKE
  '%*%'` in two files is how the two figures drift apart.
- **`dominio_politica` is not coalesced.** Three states must stay three:
  `NULL` (no buyer, or the `organo` dimension has not been projected), `0` (a buyer whose
  `departamento_codigo` has no row in `datos/dominio_politica.csv` — S7's explicit unknown),
  and `> 0` (mapped). `coalesce(o.dominio_politica, 0)` would fold "we never looked" into
  "we looked and found nothing", which is the exact distinction S7 built a sentinel for.
  Decision **DS8-3**.
- **There is no publication date, and nothing in this unit can add one.** See O-S8-1.

### 3.3 `v_cobertura`

Tall, not wide: one row per (`libro`, `figura`, `ventana`), with `ventana IS NULL` meaning
"the whole current population". A wide row of rates makes a new figure a schema change —
and in a checksum-frozen migration, a schema change is a new file.

```sql
CREATE VIEW v_cobertura (libro, figura, ventana, numerador, denominador, poblacion) AS
-- ---------------------------------------------------------------- concesiones
SELECT 'concesiones', 'cuarentena', NULL::text,
       (SELECT count(*) FROM cuarentena WHERE resuelta_en IS NULL)::numeric,
       ((SELECT count(*) FROM concesion WHERE valid_to IS NULL)
        + (SELECT count(*) FROM cuarentena WHERE resuelta_en IS NULL))::numeric,
       'registros de BDNS intentados (concesiones vigentes + cuarentena abierta)'
UNION ALL
SELECT 'concesiones', 'no atribuidos', NULL,
       count(*) FILTER (WHERE nif_beneficiario IS NULL)::numeric,
       count(*)::numeric,
       'concesiones vigentes'
  FROM concesion WHERE valid_to IS NULL
UNION ALL
SELECT 'concesiones', 'dinero no atribuido', NULL,
       coalesce(sum(ayuda_equivalente) FILTER (WHERE nif_beneficiario IS NULL), 0),
       coalesce(sum(ayuda_equivalente), 0),
       'euros de ayuda_equivalente vigentes'
  FROM concesion WHERE valid_to IS NULL
UNION ALL
SELECT 'concesiones', 'bandera blanda', NULL,
       count(*) FILTER (WHERE ayuda_supera_importe)::numeric,
       count(*)::numeric,
       'concesiones vigentes'
  FROM concesion WHERE valid_to IS NULL
UNION ALL
SELECT 'concesiones', 'descartes de L0', NULL,
       coalesce(sum(registros_descartados), 0)::numeric,
       coalesce(sum(registros + registros_descartados), 0)::numeric,
       'registros recibidos de BDNS'
  FROM l0_paginas
UNION ALL
SELECT 'concesiones', 'descartes de L0', ventana,        -- el mismo grano del libro diario
       sum(registros_descartados)::numeric,
       sum(registros + registros_descartados)::numeric,
       'registros recibidos de BDNS en la ventana'
  FROM l0_paginas GROUP BY ventana
-- ------------------------------------------------------------------ contratos
UNION ALL
SELECT 'contratos', 'cuarentena', NULL,
       (SELECT count(*) FROM contrato_cuarentena WHERE resuelta_en IS NULL)::numeric,
       ((SELECT count(*) FROM contrato WHERE valid_to IS NULL)
        + (SELECT count(*) FROM contrato_cuarentena WHERE resuelta_en IS NULL))::numeric,
       'anuncios del BOE intentados (contratos vigentes + cuarentena abierta)'
UNION ALL
SELECT 'contratos', 'adjudicatario sin clave', NULL,
       count(*) FILTER (WHERE nif_adjudicatario IS NULL
                           OR nif_adjudicatario LIKE '%*%')::numeric,
       count(*)::numeric,
       'contratos vigentes'
  FROM contrato WHERE valid_to IS NULL
UNION ALL
SELECT 'contratos', 'dinero sin clave', NULL,
       coalesce(sum(importe_adjudicacion) FILTER (WHERE nif_adjudicatario IS NULL
                                                     OR nif_adjudicatario LIKE '%*%'), 0),
       coalesce(sum(importe_adjudicacion), 0),
       'euros adjudicados vigentes'
  FROM contrato WHERE valid_to IS NULL
UNION ALL
SELECT 'contratos', 'comprador sin dominio mapeado', NULL,
       count(*) FILTER (WHERE dominio_politica = 0)::numeric,
       count(*)::numeric,
       'organos vigentes'
  FROM organo
UNION ALL
SELECT 'contratos', 'completitud del sumario', ventana,
       almacenados::numeric, declarados::numeric,
       'anuncios 5A declarados por el sumario de la ventana'
  FROM (SELECT DISTINCT ON (ventana) ventana, declarados, almacenados
          FROM observaciones_boe
         WHERE declarados IS NOT NULL
         ORDER BY ventana, observado_en DESC) AS u;
```

Four properties this shape has, each with a criterion behind it:

1. **No percentage column, ever.** `Cuota.porcentaje` in `db/entidades.py` returns `None`
   for a zero denominator *"because a quota over an empty population is not 0 %"*. A view
   cannot return `None` in a `float` column without inviting `0.0`, so the view publishes
   the pair and never the ratio. Every consumer divides, and every consumer therefore has to
   look at the denominator. Decision **DS8-4**, criterion **C5**.
2. **Every denominator comes from the figure's own query.** The quarantine denominator is
   *attempted* records, not stored ones: with the quarantined missing from the bottom, a day
   that quarantines everything reads 1/1 and looks perfect. S5's review made the same
   correction to `db/convocantes.py` — *"the coverage measures its denominator with its own
   query instead of the sum of the numerator"* — and this is that finding in SQL. **C6**, **C9**.
3. **The per-ventana rows and the whole-population row are the same figure at two grains**,
   and they must agree: measured, the 34 ventanas sum to 2,428,540 / 2,470,568, which is the
   `ventana IS NULL` row exactly. **C7**. *(2026-09-23, unit S8b: C7 held while both grains
   double-counted every re-fetched page of append-only `l0_paginas` — it proves the grains
   agree, not that either is right. `0023` makes both read the latest fetch of each page of
   the current cut, and S8b-C4 ties each ventana row to `paginas_redactadas.cobertura()`.)*
   A consumer that mixes the two grains double-counts,
   which is why `ventana` is in the grain and not a filter.
4. **`ventana` stays `text`.** §1.1: `l0_paginas.ventana` has no ISO-date CHECK, and
   `ventana::date` would turn a legal range value into a runtime error inside a serving view.
   **C10**.

---

## 4. The figure inventory

### 4.1 Computable today, and what from

Every row below is a `v_cobertura` row. "Measured" is population A or B of §1; a dash means
the table exists in no database yet.

| libro | figura | numerator | denominator | tables | measured |
|---|---|---|---|---|---|
| concesiones | cuarentena | `cuarentena` rows with `resuelta_en IS NULL` | those + current `concesion` | `cuarentena`, `concesion` | **0 / 41,170** (A) |
| concesiones | no atribuidos | current rows with `nif_beneficiario IS NULL` | current rows | `concesion` | **2,943 / 41,170** (A) |
| concesiones | dinero no atribuido | `sum(ayuda_equivalente)` of those | `sum(ayuda_equivalente)` | `concesion` | **182,354.99 / 733,729,335.83 €** (A) |
| concesiones | bandera blanda | current rows with `ayuda_supera_importe` | current rows | `concesion` | **0 / 41,170** (A) |
| concesiones | descartes de L0 (total) | `sum(registros_descartados)` | `sum(registros + registros_descartados)` | `l0_paginas` | **2,428,540 / 2,470,568** (A) *(withdrawn 2026-09-23: 422 / 700 double-counted; S8b, `0023`)* |
| concesiones | descartes de L0 (por ventana) | the same, grouped | the same, grouped | `l0_paginas` | 34 ventanas (A) |
| contratos | cuarentena | open `contrato_cuarentena` | those + current `contrato` | `contrato_cuarentena`, `contrato` | **0 / 30** (B, parsed not stored) |
| contratos | adjudicatario sin clave | current rows with NIF null **or** masked | current rows | `contrato` | **4 / 30** (B) |
| contratos | dinero sin clave | `sum(importe_adjudicacion)` of those | `sum(importe_adjudicacion)` | `contrato` | — |
| contratos | comprador sin dominio mapeado | `organo` rows with `dominio_politica = 0` | `organo` rows | `organo` (S7) | — |
| contratos | completitud del sumario (por ventana) | `almacenados` | `declarados` | `observaciones_boe` | — |

### 4.2 Cannot be computed from what is stored

Said plainly, because a missing figure invented is worse than a missing figure named.

- **`finalidad` on a grant.** `01-model.md` draws `finalidad int -> finalidad` on
  `concesion`; **the column does not exist** (confirmed against population A's
  `information_schema`, 30 columns, none of them `finalidad`). `0007`'s header says
  `id_convocatoria` *"portará `finalidad` cuando se ingieran convocatorias"*. So
  `v_concesion_rollup` cannot expose it, "money by `finalidad`" (`04-metricas.md`) is not
  computable, and neither is the **100 % `finalidad` coverage invariant** of
  `06-validation.md` as a *stored* figure — it is an ingestion-time check over the source's
  own response, not something a view can re-derive.
- **`dominio_politica` for a grant.** S7 keys the mapping on BOE's
  `departamento_codigo`. BDNS publishes no departamento and no buyer NIF. The *"common
  axis"* is therefore a contracts-only axis today; `04-taxonomias.md` describes both halves
  and only one exists.
- **The reconciliation delta against `grandesbeneficiarios`.** It needs 15 live requests.
  `comandos/conciliacion.py` owns it and is read-only; no view can hold it, and S8 does not
  try.
- **Quarantined euros.** Recoverable from `cuarentena.parcial->>'importe'`, and
  `conciliacion.RetencionCuarentena` already does exactly that, with the rule that a
  discrepancy is never printed without it. S8 does **not** add a second definition in SQL —
  see §4.3.
- **`sin_clasificar` / `sin_determinar` shares** (`04-metricas.md`): no classification table
  exists; P1 and P3 own them.
- **Deserted-lot rate.** `contrato` holds awards only; an unawarded lot never becomes a row,
  and the `lote` table that would have held one does not exist. Decision 16's removals
  (single-bidder rate, PYME participation, offer spread) are gone for the same reason and
  are on the record as decisions.
- **Procedure mix, CPV, NUTS of the lot, `es_pyme`, `fecha_envio_anuncio`.** All are in
  `01-model.md`'s `anuncio`/`lote` sketch; `contrato` carries none of them. `l0_documentos`
  keeps the bytes, so each is a future projection and never a re-fetch.
- **A publication date on a contract.** `contrato` has no date column of any kind, and S7
  adds none. Its only temporal columns are our own clock (`valid_from`, `ingested_at`). See
  O-S8-1.
- **A discard count for BOE.** There is none and there should be none:
  `07-layers.md` makes BOE's L0 raw bytes with no edge filter, so `l0_documentos` has no
  `registros_descartados` column to sum. The contracts analogue is `declarados − almacenados`
  in `observaciones_boe`, which is the "completitud del sumario" row.
- **A soft-flag rate for contracts.** There is one amount column,
  `valor_oferta_seleccionada` (`importe_adjudicacion` as built), so the flag has no second
  column to compare against. **The row must be absent, not zero**: a `0 / 30` soft-flag rate
  on contracts would assert that the check was run. **C8**.

### 4.3 Computable, and deliberately not in `v_cobertura`

Each of these already has exactly one definition, in Python, printed by a command. Copying it
into SQL would create a second definition that can drift, which is this repository's most
frequently recorded defect family.

| figure | its owner today |
|---|---|
| payer coverage, `codigo_invente`, distinct `nivel1` | `db/convocantes.py` → `comandos/convocantes.py` |
| buyer coverage, mapped share, distinct `dominio_politica` | S7's `db/organos.py` → `comandos/organos.py` |
| `nif IS NOT NULL AND forma_juridica IS NULL`, UTE share | `db/entidades.py` (owner decision O1.3) |
| reconciliation, retained quarantine euros, `idPersona` coherence | `comandos/conciliacion.py` |
| per-day BOE completeness over a **range** | `db/observaciones_boe.cobertura_del_rango` |

The one apparent exception is the last: `v_cobertura` publishes `declarados` and
`almacenados` **verbatim, per ventana, as the ledger stores them**. That is exposing a
column, not redefining a figure; the range-level roll-up, its "never attempted" bucket and
its outcome vocabulary stay in Python.

---

## 5. Plain views, not materialised — measured

`EXPLAIN (ANALYZE, BUFFERS)` against population A, 2026-09-22:

| query | plan | time |
|---|---|---:|
| the rollup's projection over 41,170 current rows | seq scan | **24.8 ms** |
| the four `concesion` aggregates of `v_cobertura` in one pass | seq scan + aggregate | **10.2 ms** |
| the per-ventana discard group-by over 271 `l0_paginas` rows | seq scan + hash aggregate | **0.3 ms** |

**The rollup's `LEFT JOIN` to `convocante_grafia` could not be measured** — the table does
not exist on 5433 — so 24.8 ms is the projection alone, and the join adds a hash probe
against at most a few hundred rows.

Materialising would buy at most those milliseconds and cost a staleness window plus a
`REFRESH` nobody runs: a serving view that can be stale is a figure that can be wrong while
every test is green. Plain, until a measurement says otherwise — and the measurement to
beat is in this table, not in an opinion. Criterion **C11** pins it: the views must reflect a
write made in the same transaction.

---

## 6. What `0014_vistas.sql` does, and does not

- It **creates three views and nothing else.** No table, no column, no index, no data.
- It **edits no earlier migration.** `0001`–`0013` are untouched; `0009`–`0013` are unapplied
  anywhere and `0001`–`0008` are frozen on 5433 since 2026-09-14.
- It **requires `0013`.** `v_adjudicacion` reads `contrato.nif_organo` and `organo`, and
  `v_cobertura` reads `organo.dominio_politica`; none exists before S7's migration. A view is
  validated at creation time, so `0014` applied without `0013` fails at `CREATE VIEW`, loudly
  and in a transaction — the right failure, but it means **S8 cannot land before S7**.
  Decision **DS8-7**.
- **Its view bodies freeze with the file.** This is the real price of putting views in a
  checksum-verified migration stream, and it is paid knowingly: a corrected view is a `0015`
  with `CREATE OR REPLACE VIEW`, and because `OR REPLACE` may only *append* columns in
  PostgreSQL, **removing or reordering a column needs `DROP VIEW` + `CREATE VIEW` in that
  later file**. Decision **DS8-1**.
- It is picked up by `tests/guardas/test_importe_no_se_agrega.py` for free: that guard already
  scans `migraciones/*.sql`, so `sum(importe)` inside a view is caught by a test that exists.
  What it does **not** catch is a bare `SELECT c.importe` in the rollup — the guard's own
  negative cases include `SELECT importe` on purpose — which is why **C1** is a closed-set
  test over the shipped view's columns and not a grep.

---

## 7. Done when — falsifiable, each with its mutation

A criterion whose mutation has not been run is not a criterion.

| # | Criterion | Mutation that must turn it red |
|---|---|---|
| **C1** | **`v_concesion_rollup` does not expose `importe`.** Its column set, read from `information_schema.columns`, is exactly the list in §3.1. | Add `c.importe` to the view → the closed-set test fails. Second mutation: add it as `c.importe AS importe_bruto` → it must **still** fail, because the test is a closed set and not a search for the word. |
| **C2** | **The rollup neither loses nor multiplies rows.** `count(*)` over it equals `count(*) FROM concesion WHERE valid_to IS NULL`, on a fixture with a payer under two grafías and a row whose `nivel3` is NULL. | Turn the `LEFT JOIN` into an `INNER JOIN` → with `convocante_grafia` empty the count drops to 0 and the test fails. Join on `nivel1` alone → the count rises above the denominator and it fails again. Replace `IS NOT DISTINCT FROM` with `=` → the null-`nivel3` row's `convocante_id` comes back NULL and its test fails. |
| **C3** | **`v_adjudicacion` drops no award.** A current `contrato` row with `nif_adjudicatario IS NULL` and one with a masked NIF both appear, and both carry `adjudicatario_sin_clave = true`. | Add `AND nif_adjudicatario IS NOT NULL` → the null-NIF row vanishes and its test fails. Drop the `LIKE '%*%'` half of `adjudicatario_sin_clave` → the masked row reads `false` and its test fails. **The null case is synthetic on purpose: 0 of 30 fixture rows have one** (§1.2), which is exactly why the filter cannot be justified by the corpus. |
| **C4** | **`dominio_politica` keeps three states.** A contract with no buyer reads NULL, a buyer whose departamento has no CSV row reads `0`, a mapped buyer reads its `finalidad` id. | `coalesce(o.dominio_politica, 0)` → the NULL test fails, and the test asserting the `0` row and the NULL row are **different** fails with it. |
| **C5** | **`v_cobertura` publishes no percentage**, and a figure over an empty population is a row with denominator `0`, not a `0 %`. | Add a `porcentaje` column → the closed-set column test fails. Replace the empty-population branch with a literal `0` numerator and denominator `1` → the empty test fails. |
| **C6** | **Every denominator comes from the figure's own query.** Each row's denominator equals an independent `count(*)`/`sum(...)` run by the test. | Make "no atribuidos" divide by `(SELECT count(*) FROM entidad)` → red. **The percentage would still look plausible under this mutation**, which is why the test compares against its own query and not against a figure. |
| **C7** | **The per-ventana rows sum to the whole-population row** for `descartes de L0`, numerator and denominator both. *(Blind to a shared double count — see S8b design §2.1.)* | Add `WHERE ventana >= '2025-01-02'` to the grouped branch → the sum test fails. Measured on population A: 34 ventanas summing to 2,428,540 / 2,470,568. |
| **C8** | **The companions are exactly the ones that exist.** `libro = 'concesiones'` has its quarantine, unattributed (rows and money), soft-flag and discard rows; `libro = 'contratos'` has its quarantine, unattributed (rows and money), mapped-domain and completeness rows **and no soft-flag row**. | Delete any branch → its presence test fails. **Add** a `('contratos','bandera blanda')` row reading `0 / 30` → the absence test fails. A companion that does not exist may not be invented, and a zero is the most convincing way to invent one. |
| **C9** | **The quarantine denominator counts what was attempted.** With 1 quarantined and 9 stored, the row reads `1 / 10`. | Make the denominator `count(*) FROM concesion` alone → it reads `1 / 9` and the test fails. |
| **C10** | **No view casts `l0_paginas.ventana` to `date`.** A row whose ventana is `'2025-01-01/2025-01-31'` — legal, since that column carries no ISO CHECK — is served without error. | Write `ventana::date` anywhere in `0014` → the range-ventana test fails with `invalid input syntax for type date`. |
| **C11** | **The views are plain and reflect the current transaction.** Insert a `concesion` row and read it back through `v_concesion_rollup` before committing. | `CREATE MATERIALIZED VIEW` → the same-transaction test fails. It also fails at `CREATE`, because a matview cannot be created inside the migration's own transaction and then queried as one. |
| **C12** | **`0014` is additive.** `git diff --stat migraciones/` shows only `0014_vistas.sql`, and the runner accepts it. | Edit `0013_organos.sql` and run `tests/db/test_migraciones.py -m db` → `MigracionAlterada`. Restore. |
| **C13** | **A serving surface without companions is not shippable.** For every view named `v_*` in `information_schema.views` except `v_cobertura`, the test maps it to a `libro` and asserts `v_cobertura` has that `libro`'s rows. | Add a fourth view over a ledger with no `v_cobertura` rows → red. This is "a figure rendered without its companion must fail", enforced at the only place S8 can enforce it: the shape of what it publishes. |

**Every figure in C7's and C9's cells is January's or the fixture's and will move.** They are
asserted against the test's own independent query, never against the literal — the literals
live in this document.

---

## 8. Decisions

### Irreversible — take these before `0014` is first applied

- **DS8-1.** The views live in the migration stream, so their bodies freeze on first apply.
  A correction is `0015`, and a column removal there needs `DROP VIEW` + `CREATE VIEW`
  because `CREATE OR REPLACE VIEW` may only append columns. The alternative — keeping view
  DDL outside migrations and re-applying it on every command — was rejected: it makes the
  served shape depend on when a command last ran, which is the staleness §5 refuses.
- **DS8-2.** `v_adjudicacion` has no awardee filter. `01-model.md`'s
  `nif_adjudicatario IS NOT NULL` was written about the `lote` table that does not exist.
- **DS8-3.** `dominio_politica` is never coalesced: NULL, `0` and `> 0` are three answers.
- **DS8-4.** `v_cobertura` publishes numerator, denominator and population — never a rate.
- **DS8-5.** `v_cobertura` is tall, with a nullable `ventana` in its grain. A new figure is a
  row in a later migration's `CREATE OR REPLACE`, not a new column on every consumer.
- **DS8-6.** The rollup's column rule is *every domain column of `concesion` except `importe`,
  plus `convocante_id`* — a rule a closed-set test can hold, rather than a curated list whose
  omissions all look deliberate.
- **DS8-7.** S8 depends on S7. `0014` is not written until `0013` exists.

### Reversible

- Which figures get a per-ventana branch. Today only `descartes de L0` and
  `completitud del sumario`, because those are the two ledgers that keep a per-day book.
- The order of the `UNION ALL` branches, and the exact Spanish of `poblacion`. The **text**
  of `poblacion` is asserted by tests, so changing it is a visible, cheap edit — which is
  the point of asserting it.
- Whether `codigo_invente`, `descripcion_cooficial` and `tiene_proyecto` belong on the
  rollup. DS8-6's rule puts them there; dropping them is a `0015`.

### Owner decisions — recommendations, not choices this design may take

- **O-S8-1. `v_adjudicacion` ships with no date, and no unit currently plans one.**
  `contrato` carries no `fecha_publicacion`; S7 adds five buyer columns and no date. Three
  options: (a) ship dateless — every contracts figure is then a stock, never a series;
  (b) derive the day by joining `l0_documentos` on `documento_id` and taking its `ventana`,
  which exists and is CHECKed to an ISO date, at the cost of a serving view reaching into L0
  and of an unmeasured assumption that a document has exactly one ventana; (c) add
  `fecha_publicacion` to `contrato` in the next unit that touches `parseo/anuncios.py`.
  **Recommended: (a) now, (c) next.** (b) buys a date by making a serving view depend on the
  raw layer and by assuming something no population can confirm — there is no BOE row in any
  database to measure it on.
- **O-S8-2. Whether S8 ships a command at all.** The views are DDL; the migration runner that
  every command already calls applies them, so **nothing in S8 needs an entry point to
  work**. Against that stands one measured fact: **there is no `psql` on this machine**
  (`command not found`, 2026-09-22), so today a view is unreadable without writing Python,
  and the house format for a published figure — `numerador/denominador [poblacion]` — lives
  in Python and nowhere else. **Recommended: yes, one read-only reporter**,
  `comandos/cobertura.py`, in the shape of `conciliacion`'s read-only mode: it **verifies**
  the tables with `exigir_tablas` instead of applying migrations, prints one line per
  `v_cobertura` row, and **always exits 0** — a 7.148 % unattributed share is a published
  figure, not a failure, and an automation that reads a non-zero exit would learn the
  opposite. It is the plan's last task and can be dropped whole without touching the views.
  Note the consequence either way: **`0014` reaches a database only when the owner next runs
  a command that applies migrations**, and until then the reporter says `EsquemaIncompleto`.
- **O-S8-3. Who fixes `01-model.md`'s serving-views section.** It names `lote`, a table that
  does not exist, and a filter DS8-2 refuses. The plan amends it in its documents task;
  if the owner would rather the model keep its original intent and `v_adjudicacion` change
  instead, that reverses DS8-2 and must be said before `0014` is applied.

---

## 9. What this design cannot prove

- **Nothing about contracts against real data.** No `contrato`, `organo`,
  `contrato_cuarentena` or `observaciones_boe` row exists in any persistent database. Every
  contracts figure here is a definition and a fixture; the first run is the owner's, and it
  is the first time `v_adjudicacion` will be looked at with rows under it.
- **Nothing about `v_cobertura` on a population with quarantine in it.** Population A has
  **0** quarantined rows — the same zero §16 of `PROGRESS.md` already flags for January — so
  C9's `1 / 10` is synthetic, and the quarantine rate has never been observed non-zero
  anywhere in this repository.
- **The soft-flag rate has never been non-zero either.** 0 of 41,170. The flag's whole
  justification (`02-importes.md`: guarantees, 16.7×) rests on the divergence of two columns
  that January does not show. The view publishes the rate so that the day it moves is
  visible; it cannot show that the rate works.
- **The rollup's join cost is unmeasured**, because `convocante_grafia` exists nowhere (§5).
- **Whether `0014` survives contact with `0013`.** S7 is being built in this working tree
  while this is written — `migraciones/0013_organos.sql` exists, untracked, and
  `PARSER_VERSION` already reads `anuncios_l1/3`. This design takes the column names from
  S7's **design**; if the built `0013` names a buyer column differently, `0014` fails at
  `CREATE VIEW`, which is the loud failure, not the silent one.

---

## 10. Provenance

| figure | source | date |
|---|---|---|
| every population-A figure | `postgresql://…:5433/boe`, `default_transaction_read_only`, migrations `0001`–`0008` | 2026-09-22 |
| every population-B figure | `tests/fixtures/boe/anuncios/*.xml` through `boe_agent.parseo.anuncios` (`anuncios_l1/3`) | 2026-09-22 |
| the three timings of §5 | `EXPLAIN (ANALYZE, BUFFERS)` on population A | 2026-09-22 |
| 4 of 30 masked awardee NIFs | already on record in `migraciones/0010_l1_contratos.sql`'s header; re-measured here | 2026-09-22 |
| the buyer's own figures | S7's design §1, cited, not re-derived | 2026-09-22 |
| `codigo_invente`, payer counts, the 421 | S5's design and `PROGRESS.md` §20, cited | 2026-09-22 |

**Zero live requests. Nothing written to any database. No migration applied.**

---

## 11. Amendments — the S8 review, 2026-09-22

`0014_vistas.sql` had been written but **applied nowhere**, so each of these is an edit to
that file rather than a `0015`. One amendment per decision the review changed; each says
what this document claimed and what was then measured against it. The body above is left
as it was written — these are the corrections, not a rewrite.

**A1 — 2026-09-22. §3.3's contracts quarantine denominator mixed two grains.**
This said the denominator was *"those + current `contrato`"* under the population
`'anuncios del BOE intentados'`. Measured: `contrato` is one row per **award**
(`(documento_id, lote)`, index `contrato_vigente_unico` in `0010`) and `contrato_cuarentena`
one row per **announcement**, so the two halves were added in different units and every
extra lote inflated the denominator — an announcement with three lotes plus one quarantined
announcement read `1 / 4` where the population's own words say `1 / 2`. Amended to
`count(DISTINCT documento_id)` on the contracts half, and the population text to
*"anuncios con contrato vigente + cuarentena abierta"*. **Why the corpus could not show it:
27 of the 47 fixture announcements declare no lote at all**, so on population B both forms
agree; the test that holds it is synthetic by necessity
(`test_la_cuarentena_de_contratos_cuenta_anuncios_y_no_lotes`).

**A2 — 2026-09-22. §3.3's `completitud del sumario` dropped every day that went dark, and
an older success masked a newer failure.**
This said the figure was *"the latest observation per ventana"*. Measured against `0011`'s
own CHECK: `declarados` is NULL in the two desenlaces that declare nothing — `'sin_edicion'`
(**4 of the 31 days of January 2025**) and `'fallo'` — and the `WHERE declarados IS NOT NULL`
sat **inside** the `DISTINCT ON`, so it selected the latest observation *with figures*, not
the latest observation. A ventana observed `incompleto 3/5` in the morning and `fallo` in
the evening kept publishing `3 / 5` as the day's state, and the failure appeared in no row
of the view at all. Amended: the filter moves **outside** the subquery, so a ventana whose
latest observation carries no `declarados` simply has no completitud row — `v_cobertura`
cannot serve `numerador 0 / denominador NULL` without breaking DS8-4's promise that both
sides are numbers. A day gone dark is instead counted by a new row,
`('contratos', 'ventanas cuya última observación es fallo', NULL, n_fallo,
n_ventanas_observadas, 'ventanas del BOE observadas')`. It does **not** cover
`'sin_edicion'`: a Sunday with no edition is not a lost day, and counting it here would
re-merge the two facts `0011` exists to separate.

**A3 — 2026-09-22. §3.1's rollup join hashed on `nivel1` alone.**
This said `IS NOT DISTINCT FROM` was *"copied, not re-invented"* from S5's coverage query,
and §9 recorded the join cost as unmeasured because `convocante_grafia` exists nowhere.
Measured, in a testcontainer, 2026-09-22 — the measurement §9 said this design could not
take: with three comparisons the planner can hash only on `nivel1` and drops the other two
into a per-row `Join Filter`. On 41,170 synthetic current rows with a single `nivel1` and
832 grafías — the worst case of that shape, **not** population A, which has four first
levels — `EXPLAIN (ANALYZE, BUFFERS)` reports
`Hash Cond: (c.nivel1 = g.nivel1_raw)` with `Rows Removed by Join Filter: 17,106,135` and
2,083 ms. Amended to one equality against the `clave_grafia` encoding, which lands on the
UNIQUE index `convocante_grafia_por_triple` that `0012` says it created for exactly this
join: `Hash Cond: ((c.nivel1 || … ) = g.clave_grafia)`, **no `Join Filter` line and no rows
removed**, 20.5 ms. Null semantics are identical, which is the whole risk: the encoding now
lives in two files, so `tests/db/test_vistas_esquema.py` reads both texts and compares the
two expressions on a row with NULL `nivel3` and a row with all three levels, rather than
trusting that they match.

**A4 — 2026-09-22. Two served NULLs had no companion row.**
§3.1 and §3.2 both publish a NULL that means something — `convocante_id` NULL is *"the payer
dimension does not know this triple"*, `dominio_politica` NULL with a present `nif_organo` is
*"the buyer dimension does not know this NIF"* (`organo.dominio_politica` is `NOT NULL` in
`0013`, so the NULL can only come from the `LEFT JOIN`) — and §4.1's inventory gave neither
a row. That is this design's own rule applied to itself: **nothing is served without the
numbers that say how much of it is missing.** Amended: `v_cobertura` gains
`('concesiones', 'sin convocante en la dimension', …, 'concesiones vigentes')` and
`('contratos', 'comprador sin fila en organo', …, 'contratos vigentes')`, each read from the
view that serves the NULL. Neither duplicates §4.3: `db/organos.py` publishes *contratos
with a buyer over contratos*, which is whether the announcement carried a NIF; this is
whether that NIF has a row in the dimension.

**A5 — 2026-09-22. §3.3's `'organos vigentes'` population counted retained-at-zero rows.**
This named the population *"organos vigentes"* while the query was `FROM organo` with no
filter. Measured against S7's own code: `db/organos.py` never deletes, and an órgano that
stops carrying current contracts **keeps its row** with `contratos_vigentes = 0`; its
`POBLACION_ORGANOS` is *"órganos vigentes de esta pasada"* and its
*"órganos conocidos (vigentes y retenidos)"* is a different, separately named denominator.
Under the unfiltered query the denominator grew with every retained órgano and the figure
measured the dimension's history instead of its state. Amended with
`WHERE contratos_vigentes > 0`, over both numerator and denominator. The alternative —
renaming the population to *"órganos conocidos"* — was rejected: the name already written is
the one that tells the truth.

**A6 — 2026-09-22. C2's `WHERE valid_to IS NULL` was pinned for the rollup and not for
`v_adjudicacion`.**
§7's C2 lists the tombstone mutation for `v_concesion_rollup` only, and C3 says nothing
about vigencia. Measured: deleting `WHERE k.valid_to IS NULL` from `v_adjudicacion` left
**45 of 45** tests green. No view changed; the criterion gained the mutation it was missing
(`TestLaVistaDeAdjudicacionNoSirveLapidas`), which asserts both that the tombstone is not
served and that neither contracts figure reading `v_adjudicacion` counts it.

**A7 — 2026-09-22. C13's failure message named the wrong rule.**
C13 asserts the view set equals three literals, which reads as *"a fourth view is
forbidden"*. It is not: what C13 enforces is that a serving surface arrives with its
companions. The assertion is unchanged; its message now says a fourth view needs its
`v_cobertura` libro, not that it may not exist.

**What did not change.** DS8-1 through DS8-7 all stand. No figure of §1 was re-measured and
none is restated here; the only new measurement is A3's, taken in a testcontainer on
synthetic rows and labelled as such. `0014` is still applied to no persistent database, and
the first reading of `v_cobertura` with rows under it is still the owner's.
