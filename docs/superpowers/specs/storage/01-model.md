# Model

The model has two ledgers, one entity dimension and two payer dimensions that cannot be joined. The ledgers are never summed together ([ingestion decision 1](../ingestion/00-decisions.md)).

## Grants — BDNS

```
concesion
  id                     bigint     source id
  cod_concesion          text
  fecha_concesion        date       award date
  fecha_alta             date       publication date
  nif_beneficiario       text    -> entidad        (nullable; unidentified bucket)
  beneficiario_raw       text       name as published, retained verbatim
  importe                numeric    DETAIL ONLY - see 02-importes
  ayuda_equivalente      numeric    AUTHORITATIVE
  instrumento            int     -> instrumento
  finalidad              int     -> finalidad      (nullable, invariant: 100%)
  id_convocatoria        bigint  -> convocatoria
  nivel1 nivel2 nivel3   text       payer, normalised key + raw retained
  url_br                 text       link back to the BOE disposition
```

One `concesión` is one award. Grants have no lot concept.

> **`finalidad` in the sketch above is not a column of `concesion`, and has never been
> one.** Measured 2026-09-22 against the development database's `information_schema`: 30
> columns, none of them `finalidad`. The header of `migraciones/0007_l1_concesiones.sql`
> says `id_convocatoria` *"portará `finalidad` cuando se ingieran convocatorias"*, so the
> arrow is a plan drawn as if it were a column. Unit S8 (`PROGRESS.md` §22) found this while
> deciding what `v_concesion_rollup` may expose, and **recorded the serving consequence
> under §"Serving views"**. The grants block stays as drawn, with this note, because
> removing the line would erase the plan along with the error.

> **The `-> entidad` arrows are references, not declared foreign keys** (unit 5, integration
> task, 2026-09-13). That finished the O2 spec amendment, which had only reached
> [03-entidades.md](03-entidades.md) and
> [ingestion/00-decisions.md](../ingestion/00-decisions.md). There are two reasons, and only
> the second is new:
>
> 1. A FK inverts the write order. `concesiones_versionadas.guardar_concesiones` writes
>    `concesion` knowing nothing about entities. With the FK, L1 would stop being writable
>    until a dimension **derived from L1** were populated, which makes a derived table a
>    precondition of the table it derives from (`PLAN.md` D4). The schema task measured this
>    against a real Postgres 16 with migrations 0001-0008 applied, and wrote it up with its
>    breakdown in `migraciones/0008_entidades.sql`: adding a `UNIQUE (nif)` and the FK takes
>    `pytest -m db` from 506 green to **111 failures**, all of them `concesion` rows
>    inserted by tests that know nothing about entities.
> 2. Since the O2 amendment the FK cannot even be declared as drawn. `entidad` is no longer
>    keyed by `nif` alone (the no-NIF bucket is one entity per `idPersona`), so
>    `nif_beneficiario` has no single-column unique target to point at.
>
> A test takes its place: after projecting, every non-null `nif_beneficiario` of a current
> `concesion` row has a row in `entidad`. Anyone can audit it, and it leaves the dependency
> the right way round. The same applies to `contrato.nif_adjudicatario` below. *(That read
> `lote.nif_adjudicatario` until 2026-09-22. There is no `lote` table and there never was;
> see the amendment under Contracts. Only the table's name changed, and the property is the
> same.)*

## Contracts — BOE

```
contrato                        -- migraciones/0010_l1_contratos.sql + 0013_organos.sql + 0026_procedimiento.sql + 0034_cpv_pyme.sql
  version_id             bigint GENERATED PK
  documento_id           text       BOE-B-YYYY-NNNNN, the announcement's natural key
  lote                   text       extracted from the label, NOT from position; NULL = no lots
  adjudicatario_raw      text       name as published, retained verbatim
  nif_adjudicatario      text    -> entidad   NULLABLE; may arrive MASKED (4 of 30)
  importe_adjudicacion   numeric    the selected offer, and only that
  nif_organo             text    -> organo    NULLABLE  (0013, unit S7)
  organo_raw             text               NULLABLE  (0013)
  nuts_organo            text               NULLABLE  (0013) -- of the BUYER
  departamento_codigo    text               NULLABLE  (0013)
  departamento_raw       text               NULLABLE  (0013)
  procedimiento_codigo   text               NULLABLE  (0026, unit S6b) -- <analisis>/<procedimiento codigo>
  procedimiento_raw      text               NULLABLE  (0026)
  tipo_contrato_codigo   text               NULLABLE  (0026) -- <analisis>/<tipo codigo>
  tipo_contrato_raw      text               NULLABLE  (0026)
  cpv_codigos            text[]             NULLABLE  (0034, A2) -- each <analisis>/<materias_cpv> line's 8 digits, in order
  cpv_raw                text               NULLABLE  (0034) -- that element's text, verbatim
  es_pyme                boolean            true or NULL, never false (0034, A3) -- NULL = the announcement does not say
  fila_hash              text       sha256 of the normalised row
```

**One `contrato` row is one award to one awardee on one lot**, and `adjudicatario_raw` is
`NOT NULL`, so the deserted-lot signal decision 11 promised is **not** a null-awardee row
here. An announcement with no awardees at all goes to `contrato_cuarentena` under
`sin_adjudicatarios`, one of that table's three known invariants. S7 did not re-derive what
happens to a *single* deserted lot inside an otherwise awarded announcement, and this page
makes no claim about it.

**`lote` comes from the label**, never from position. Lot numbering is sparse and zero-padded (`12.01, 12.02, 12.05, 12.08`), so pairing awardees to values by position would misattribute amounts whenever one side omits an entry.

> **This sketch drew two tables, `anuncio` and `lote`, until 2026-09-22, and neither has
> ever existed.** Unit 8 built `contrato` and `contrato_cuarentena`
> (`migraciones/0010_l1_contratos.sql`). The reaffirmation of [decision
> 16](00-decisions.md), *winners and final amounts only*, collapsed the announcement/lot
> pair into one row per award, and the buyer fell out along with the bid fields that
> decision was actually about. `nif_organo`, `organo_raw`, `nuts` and the departamento were
> on no table at all. Nothing recorded the loss, because nothing tested for it. Unit S7's
> design found it on 2026-09-22 while looking for the L1 its dimension was supposed to
> `GROUP BY`, and the `ALTER TABLE` in `0013` put the buyer back. The five columns are
> **nullable**: 29 of 29 formalizaciones in the fixture corpus publish a
> `1. Poder adjudicador` block, but 4 of 47 announcements publish none. The block is
> optional in the template, so a formalización without a buyer must be **storable and
> counted**, never quarantined. `dominio_politica` is *not* among the five; see below.
>
> Other fields the old sketch carried (`modalidad`, `procedimiento`, `cpv`,
> `fecha_envio_anuncio`, `descripcion`, `fecha_adjudicacion`, `es_pyme`) have **no column on
> `contrato` today** either. They are listed here so that a later reader looking for one
> knows it is absent, and does not search for it elsewhere. Nobody has re-derived whether
> each was a deliberate scope call or an unrecorded loss like the buyer's, and S7 did not
> widen its scope to find out.

> *2026-09-25, unit S6b: `procedimiento` has columns now (code and label), and so does the contract type (`<tipo>`), from `0026`. The others in that list still have none.*

> *2026-10-16, A2 + A3: `cpv` has columns now (`cpv_codigos`, `cpv_raw`, from `<materias_cpv>`) and so does `es_pyme` (`true` or `NULL`), from `0034`, on `contrato` only: `v_adjudicacion` does not serve them yet (the chat's fingerprint; `pendientes.md` A2b, A3b). `modalidad`, `fecha_envio_anuncio`, `descripcion` and `fecha_adjudicacion` still have none.*

## System columns (English)

Present on every ingested table:

```
content_hash   valid_from   valid_to   ingested_at
source_url     parser_version
```

See [05-versionado.md](05-versionado.md).

## Payer dimensions — two, unjoinable

```
organo                          -- BOE  (migraciones/0013_organos.sql)
  nif_organo          text PK       the NIF the source publishes. No normaliser.
  departamento_codigo text          nullable; in conflict it is REFUSED, never arbitrated
  dominio_politica    integer NOT NULL  DERIVED; 0 = not mapped. See 04
  contratos_vigentes           integer  DERIVED, recomputed whole
  importe_adjudicacion_vigente numeric  DERIVED, recomputed whole
  grafias                      integer  DERIVED, recomputed whole

organo_grafia                   -- BOE, every observed (name, NUTS, departamento) of one NIF
  nif_organo              text      -> organo(nif_organo)   (a real FK; both tables are ours)
  organo_raw              text         verbatim; NULL = published a NIF and no name
  nuts_raw                text         verbatim; NULL = not published
  departamento_codigo_raw text         verbatim; NULL = not published
  departamento_raw        text         verbatim; NULL = not published
  clave_grafia            text GENERATED  the four raw values, \x1F-joined, \x1E for absent
  veces                   integer      current contrato rows, 0 when retained
  PRIMARY KEY (nif_organo, clave_grafia)

convocante                      -- BDNS  (migraciones/0012_convocantes.sql)
  id            bigserial PK
  nivel1        text NOT NULL    normalised by dominio/convocante.py
  nivel2 nivel3 text             normalised; NULL = the source published no level
  clave         text GENERATED   nivel1 \x1F coalesce(nivel2,\x1E) \x1F coalesce(nivel3,\x1E)
                                 UNIQUE. This is the natural key.
  codigo_invente text            NULLABLE - nothing depends on it
  concesiones_vigentes      integer  DERIVED, recomputed whole
  ayuda_equivalente_vigente numeric  DERIVED, recomputed whole
  grafias                   integer  DERIVED, recomputed whole

convocante_grafia               -- BDNS, the raw triples that fold into one payer
  convocante_id bigint        -> convocante   (a real FK; both tables are ours)
  nivel1_raw    text NOT NULL    verbatim from the source
  nivel2_raw nivel3_raw  text    verbatim; NULL = not published
  clave_grafia  text GENERATED   same shape, over the raw triple. UNIQUE.
  veces         integer          current concesion rows, 0 when retained
  PRIMARY KEY (convocante_id, clave_grafia)
```

> **This sketch drew `organo` as one table with `nombre` and `nuts` as scalar columns and
> `dominio_politica` as `text`, until 2026-09-22.** Unit S7 built the two tables above, and
> a measurement over the 47 announcement fixtures forced each of the three differences
> (design §1.3, §3.2, §3.4):
>
> 1. **`nombre` is not a function of the NIF.** 3 of 26 NIFs publish under two names:
>    `Q2826000H` (AEAT: *Dirección del Servicio de Gestión Económica* and *Delegación
>    Especial … en Cataluña*), `Q2801660H` (*ADIF - Presidencia* and *ADIF -Consejo de
>    Administración*) and `Q2820002J` (*Dirección General del CIEMAT* and *Secretaría
>    General del CIEMAT*). These are different internal units of one legal person, not
>    spelling drift, and each publishes under that person's single NIF. The source's own
>    grain is finer than its own key.
> 2. **`nuts` is not one either.** 1 of 26 has two: `Q2826000H` again, with `ES300` and
>    `ES511`. A scalar column would have to arbitrate between two correct published values,
>    or abort the projection the way `ConvocanteIncoherente` does, on 3 of 26 payers whose
>    data is right. So both columns move to the child table, and `organo` keeps only what
>    the corpus shows to be single-valued per NIF. The name of a buyer is now a query over
>    `organo_grafia`. *(2026-11-12, unit T1b: `ConvocanteIncoherente` no longer exists. A
>    payer with two INVENTE codes is written with no code and listed in `incoherentes`;
>    design `2026-11-11-unidad-t1-endurecimiento-design.md` §2.11.)*
> 3. **`dominio_politica` is an `integer` `finalidad` id, not `text`, and it is not on the
>    contract row.** [04-taxonomias.md](04-taxonomias.md) gives both reasons.
>
> **There is no generated `clave` on `organo` and no normaliser anywhere in S7.** S5 needed
> both because BDNS publishes no payer key. BOE publishes one, and S7 compares it for
> equality. Measured on the same corpus: 0 of 26 buyer NIFs fail `dominio.nif.CIF`, 0 carry
> a mask, and normalising the 29 distinct names by whitespace and case folds **0** of them.
> In place of a FK from `contrato`, S7 has the same coverage test S5 has, split into two
> quotas because `nif_organo` is nullable (§4.1 of the S7 design, and `04-taxonomias.md`).

> **This sketch drew `convocante` as one table with a single `nivel3_raw` column and a
> three-column natural key, until 2026-09-22.** Unit S5 built the two tables above, and each
> difference changes what the tables can hold:
>
> 1. **The raw triple is retained for all three levels, not only the third.** Retaining one
>    level raw and normalising the other two loses exactly the evidence a later reader would
>    need to check the normalisation. The rule in `05-scope-rules.md` is to retain what the
>    source published, and the source published a triple.
> 2. **The key is a generated column, not `UNIQUE (nivel1, nivel2, nivel3)`.** Two of the
>    three levels are nullable and Postgres treats NULLs as distinct by default, so the
>    three-column `UNIQUE` would have constrained nothing on precisely the fragile rows.
>    Measured 2026-09-22: **12 of 421 January payers have a null `nivel3`**, and each could
>    have been inserted twice in silence. The generated column follows the pattern of
>    `entidad.clave` from `0008`, for the same reasons.
> 3. **Spellings live in their own table**, mirroring `entidad` / `entidad_nombre`. The
>    dimension is derived and recomputable by upsert, never `DELETE`d, and a payer that
>    stops appearing keeps its row with its counters at zero.
>
> There is still **no FK in either direction between `concesion` and `convocante`**, for the
> write-order reason given for `-> entidad` above. The coverage test takes its place: after
> a recompute, every current `concesion` row's raw triple has a row in `convocante_grafia`.

**The `codigo_invente` null share has three populations and three denominators.** The line
above said *"67.8% null"* with no population. That figure comes from a 12-day 2025 corpus
([`ingestion/05-scope-rules.md`](../ingestion/05-scope-rules.md)) and still stands. Unit S5
measured two more on 2026-09-22, read-only:

| population | `codigo_invente` null |
|---|---:|
| 12-day 2025 corpus (`05-scope-rules.md`, on record) | **67.8%** |
| dev DB, January 2025, current `concesion` rows | **26,575 of 41,170 (64.55%)** |
| fixture `concesiones_2026-09-03.json`, organisation rows | **199 of 291 (68.38%)** |

The three land near each other, and they are **not the same measurement**. Counted per
payer, the share is all-or-nothing: 66 of the 421 January payers carry a code on every row,
355 on none, and **0 payers disagree with themselves**. That is why the column needs no
arbitration rule, and why the projection will refuse instead of arbitrating the day that
count is 1.

BDNS publishes no payer NIF, so the two ledgers share no key. Every headline metric uses a single ledger anyway.

## Serving views

Unit S8 built these (`migraciones/0014_vistas.sql`, 2026-09-22; `PROGRESS.md` §22,
[design](../2026-09-22-unidad-s8-vistas-design.md)). **`0014` is applied to no persistent
database** *(applied and frozen on 5433 on 2026-09-22, §23)*, so what follows describes a
shipped and tested migration, not a reading of a database.

- `v_concesion_rollup`: every domain column of `concesion` except `importe`, plus
  `convocante_id`. It exposes `ayuda_equivalente`, **not** `importe`.
- `v_adjudicacion`: one row per current `contrato` row, **dropping none**, with a boolean
  `adjudicatario_sin_clave` (NIF null **or** masked) and the buyer's `dominio_politica` in
  three states (NULL = no buyer, `0` = buyer whose departamento has no mapping row, else the
  `finalidad` id).
- `v_cobertura`: tall, with columns
  `libro, figura, ventana, numerador, denominador, poblacion`. It publishes pairs and a
  population name, **never a rate**.

> **This block said three other things until 2026-09-22, and executing S8 contradicted all
> three.**
>
> 1. It said `v_adjudicacion` was *"lots where `nif_adjudicatario IS NOT NULL`"*. That was
>    written against the `lote` table drawn above, which **has never existed**. The real
>    table is `contrato`, where a row **is** an award (`adjudicatario_raw` is `NOT NULL` and
>    an unawarded lot never becomes a row), so a null or masked NIF says only that the
>    source published no usable key. Measured on the 47 announcement fixtures: **0 of 30**
>    rows have a null NIF and **4 of 30** carry a mask (`****6603*`, 13.33 %). Today the
>    filter would drop nothing the corpus can show. That is exactly why the corpus cannot
>    justify it, and why it would silently discard awards the day a null NIF arrives. `0014`
>    ships **no awardee filter**; it publishes, flagged, the awards the old sentence meant
>    to exclude. Design decision DS8-2, owner-reversible (O-S8-3).
> 2. It said `v_cobertura` published *"quarantine rate, unattributed share, discard counts,
>    soft-flag rates"*, four **rates**. What was built publishes `numerador`, `denominador`
>    and `poblacion` and **no percentage at all**. The rule comes from `db.entidades.Cuota`:
>    a share without its population is a number nobody can audit, and a figure over an empty
>    population is a row with denominator `0`, never a `0 %`. And the **soft-flag companion
>    does not exist for contracts**. `ayuda_supera_importe` is a `concesion` column
>    comparing `importe` against `ayuda_equivalente`, and `contrato` has one money column.
>    The row is absent by design, and filling it with a zero would be the most convincing
>    way to invent a companion (design C8).
> 3. **`finalidad` in the `concesion` sketch above does not exist as a column.** Confirmed
>    against the dev database's `information_schema` (30 columns, none of them `finalidad`);
>    the header of `0007` says `id_convocatoria` will carry it *when convocatorias are
>    ingested*. Fixing the grants sketch is not S8's job, but S8 found the **serving**
>    consequence and records it here, dated 2026-09-22: **"money by `finalidad`"
>    (`../postproceso/04-metricas.md`) is not computable from what is stored**. Nor is the
>    100 % `finalidad` coverage invariant of `06-validation.md` *as a stored figure*: that
>    invariant is an ingestion-time check over the source's own response, and no view can
>    re-derive it.

Every published figure is accompanied by its coverage numbers ([ingestion 06](../ingestion/06-validation.md)).

> **Open item, dated 2026-09-22.** `l0_paginas.ventana` carries **no ISO-date CHECK**, while
> `conteos_dia`, `cuarentena`, `l0_documentos`, `contrato_cuarentena` and
> `observaciones_boe` all do. So `'2025-01-01/2025-01-31'` is a legal value there today, and
> **no view may write `ventana::date`**. `v_cobertura` therefore serves `ventana` as `text`,
> and design criterion C10 keeps it that way. Either a `0015` adds the CHECK and the grain
> becomes a date, or the column stays free and every consumer keeps parsing text. This page
> does not decide which.
