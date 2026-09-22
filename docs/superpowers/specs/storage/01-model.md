# Model

Two ledgers, one entity dimension, two unjoinable payer dimensions. Never cross-summed ([ingestion decision 1](../ingestion/00-decisions.md)).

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

One `concesión` is one award. No lot concept.

> **The `-> entidad` arrows are references, not declared foreign keys** (unit 5, integration
> task, 2026-09-13 — completing the O2 spec amendment, which had only reached
> [03-entidades.md](03-entidades.md) and [ingestion/00-decisions.md](../ingestion/00-decisions.md)).
> Two reasons, and only the second is new:
>
> 1. A FK inverts the write order. `concesiones_versionadas.guardar_concesiones` writes `concesion` knowing
>    nothing about entities; with the FK, L1 would stop being writable until a dimension
>    **derived from L1** were populated — which makes a derived table a precondition of the
>    table it derives from (`PLAN.md` D4). Measured — by the schema task, against a real
>    Postgres 16 with migrations 0001-0008 applied, and written up with its breakdown in
>    `migraciones/0008_entidades.sql`: adding a `UNIQUE (nif)` and the FK takes `pytest -m db`
>    from 506 green to **111 failures**, all of them `concesion` rows inserted by tests that
>    know nothing about entities.
> 2. Since the O2 amendment it is not even declarable as drawn. `entidad` is no longer keyed
>    by `nif` alone — the no-NIF bucket is one entity per `idPersona` — so `nif_beneficiario`
>    has no single-column unique target to point at.
>
> What replaces it is a test, not a hope: after projecting, every non-null `nif_beneficiario`
> of a current `concesion` row has a row in `entidad`. Auditable, and without inverting the
> dependency. The same applies to `lote.nif_adjudicatario` below.

## Contracts — BOE

```
contrato                        -- migraciones/0010_l1_contratos.sql + 0013_organos.sql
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
  fila_hash              text       sha256 of the normalised row
```

**One `contrato` row is one award to one awardee on one lot**, and `adjudicatario_raw` is
`NOT NULL` — so the deserted-lot signal decision 11 promised is **not** a null-awardee row
here. An announcement with no awardees at all goes to `contrato_cuarentena` under
`sin_adjudicatarios`, one of that table's three known invariants; what happens to a
*single* deserted lot inside an otherwise awarded announcement S7 did not re-derive and
this page does not claim.

**`lote` comes from the label**, never from position. Lot numbering is sparse and zero-padded (`12.01, 12.02, 12.05, 12.08`); pairing awardees to values positionally would misattribute amounts on any one-sided omission.

> **This sketch drew two tables, `anuncio` and `lote`, until 2026-09-22, and neither has
> ever existed.** Unit 8 built `contrato` and `contrato_cuarentena`
> (`migraciones/0010_l1_contratos.sql`): [decision 16](00-decisions.md)'s reaffirmation —
> *winners and final amounts only* — collapsed the announcement/lot pair into one row per
> award, and the **buyer fell out with the bid fields that decision was actually about**.
> `nif_organo`, `organo_raw`, `nuts` and the departamento were on no table at all. Nothing
> recorded the loss, because nothing tested for it; unit S7's design found it on
> 2026-09-22 while looking for the L1 its dimension was supposed to `GROUP BY`, and
> `0013`'s `ALTER TABLE` is what put the buyer back. The five columns are **nullable**: 29
> of 29 formalizaciones in the fixture corpus publish a `1. Poder adjudicador` block, but
> 4 of 47 announcements publish none, so the block is optional in the template and a
> formalización without a buyer must be **storable and counted**, never quarantined.
> `dominio_politica` is *not* among them — see below.
>
> Other fields the old sketch carried — `modalidad`, `procedimiento`, `cpv`,
> `fecha_envio_anuncio`, `descripcion`, `fecha_adjudicacion`, `es_pyme` — have **no column
> on `contrato` today** either. They are named here so that a later reader looking for one
> knows it is absent rather than misplaced; whether each is a deliberate scope call or an
> unrecorded loss like the buyer's has not been re-derived, and S7 did not widen its scope
> to do so.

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
> each of the three differences was forced by a measurement over the 47 announcement
> fixtures (design §1.3, §3.2, §3.4):
>
> 1. **`nombre` is not a function of the NIF.** 3 of 26 NIFs publish under two names —
>    `Q2826000H` (AEAT: *Dirección del Servicio de Gestión Económica* and *Delegación
>    Especial … en Cataluña*), `Q2801660H` (*ADIF - Presidencia* and *ADIF -Consejo de
>    Administración*) and `Q2820002J` (*Dirección General del CIEMAT* and *Secretaría
>    General del CIEMAT*). These are not spelling drift: they are different internal units
>    of one legal person, each publishing under that person's single NIF. **The source's own
>    grain is finer than its own key.**
> 2. **`nuts` is not one either.** 1 of 26 — `Q2826000H` again, `ES300` and `ES511`. A
>    scalar column would have to arbitrate between two correct published values, or abort
>    the projection the way `ConvocanteIncoherente` does, on 3 of 26 payers whose data is
>    right. So both columns move to the child table and `organo` keeps only what the corpus
>    shows to be single-valued per NIF. The name of a buyer is now a query over
>    `organo_grafia`, not a column.
> 3. **`dominio_politica` is an `integer` `finalidad` id, not `text`, and it is not on the
>    contract row** — see [04-taxonomias.md](04-taxonomias.md) for both reasons.
>
> **There is no generated `clave` on `organo` and no normaliser anywhere in S7.** S5 needed
> both because BDNS publishes no payer key; BOE publishes one, and it is compared for
> equality. Measured on the same corpus: 0 of 26 buyer NIFs fail `dominio.nif.CIF`, 0 carry
> a mask, and normalising the 29 distinct names by whitespace and case folds **0** of them.
> What replaces a FK from `contrato` is the same coverage test S5 has, in two quotas rather
> than one, because `nif_organo` is nullable — §4.1 of the S7 design, and `04-taxonomias.md`.

> **This sketch drew `convocante` as one table with a single `nivel3_raw` column and a
> three-column natural key, until 2026-09-22.** What unit S5 built is the two tables above,
> and the difference is not cosmetic:
>
> 1. **The raw triple is retained for all three levels, not only the third.** Retaining one
>    level raw and normalising the other two loses exactly the evidence that would let a
>    later reader check the normalisation — and `05-scope-rules.md`'s rule is retention of
>    what the source published, which is a triple.
> 2. **The key is a generated column, not `UNIQUE (nivel1, nivel2, nivel3)`.** Two of the
>    three levels are nullable and Postgres treats NULLs as distinct by default, so the
>    three-column `UNIQUE` would have constrained nothing on precisely the fragile rows:
>    measured 2026-09-22, **12 of 421 January payers have a null `nivel3`**, and each could
>    have been inserted twice in silence. The generated column is `entidad.clave`'s pattern
>    from `0008`, for the same reasons.
> 3. **Spellings live in their own table**, mirroring `entidad` / `entidad_nombre`: the
>    dimension is derived and recomputable by upsert, never `DELETE`d, and a payer that
>    stops appearing keeps its row with its counters at zero.
>
> There is still **no FK in either direction between `concesion` and `convocante`**, for the
> write-order reason given for `-> entidad` above. What replaces it is the coverage test: after
> a recompute, every current `concesion` row's raw triple has a row in `convocante_grafia`.

**The `codigo_invente` null share: three populations, three denominators.** The line above
said *"67.8% null"* with no population. That corpus figure stands —
[`ingestion/05-scope-rules.md`](../ingestion/05-scope-rules.md), a 12-day 2025 corpus — and
unit S5 measured two more on 2026-09-22, read-only:

| population | `codigo_invente` null |
|---|---:|
| 12-day 2025 corpus (`05-scope-rules.md`, on record) | **67.8%** |
| dev DB, January 2025, current `concesion` rows | **26,575 of 41,170 (64.55%)** |
| fixture `concesiones_2026-09-03.json`, organisation rows | **199 of 291 (68.38%)** |

They land near each other and they are **not the same measurement**. Per payer rather than
per row it is all-or-nothing: 66 of the 421 January payers carry a code on every row, 355 on
none, and **0 payers disagree with themselves** — which is why the column needs no
arbitration rule, and why the projection refuses rather than arbitrates the day it is 1.

BDNS publishes no payer NIF, so there is no shared key. Every headline metric is single-ledger anyway.

## Serving views

- `v_concesion_rollup` — exposes `ayuda_equivalente`, **not** `importe`
- `v_adjudicacion` — lots where `nif_adjudicatario IS NOT NULL`
- `v_cobertura` — quarantine rate, unattributed share, discard counts, soft-flag rates

Every published figure is accompanied by its coverage numbers ([ingestion 06](../ingestion/06-validation.md)).
