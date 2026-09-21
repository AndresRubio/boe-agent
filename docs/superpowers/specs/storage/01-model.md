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
anuncio
  identificador          text  PK   BOE-B-YYYY-NNNNN
  fecha_publicacion      date
  modalidad              text       Formalización contrato | Licitación | ...
  procedimiento          text       Abierto | Negociado sin publicidad | ...
  nif_organo             text    -> organo
  organo_raw             text
  cpv_principal          text
  fecha_envio_anuncio    date
  dominio_politica       text       DERIVED from nif_organo - see 04

lote
  anuncio_id             text    -> anuncio
  lote                   int        extracted from the label, NOT from position
  descripcion            text
  cpv                    text
  nuts                   text
  nif_adjudicatario      text    -> entidad   NULLABLE
  adjudicatario_raw      text               NULLABLE
  valor_oferta_seleccionada numeric         NULLABLE
  fecha_adjudicacion     date               NULLABLE
  es_pyme                boolean            NULLABLE - describes the winner
  PRIMARY KEY (anuncio_id, lote)
```

**A lot with a null awardee is an unawarded lot**, not missing data. That is the deserted-lot signal.

**`lote` comes from the label**, never from position. Lot numbering is sparse and zero-padded (`12.01, 12.02, 12.05, 12.08`); pairing awardees to values positionally would misattribute amounts on any one-sided omission.

## System columns (English)

Present on every ingested table:

```
content_hash   valid_from   valid_to   ingested_at
source_url     parser_version
```

See [05-versionado.md](05-versionado.md).

## Payer dimensions — two, unjoinable

```
organo                          -- BOE
  nif_organo   text PK
  nombre       text
  nuts         text
  dominio_politica text          DERIVED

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
