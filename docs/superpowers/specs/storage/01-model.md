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

convocante                      -- BDNS
  id            bigserial PK
  nivel1 nivel2 nivel3  text     normalised; natural key
  nivel3_raw    text
  codigo_invente text            NULLABLE - 67.8% null, nothing depends on it
```

BDNS publishes no payer NIF, so there is no shared key. Every headline metric is single-ledger anyway.

## Serving views

- `v_concesion_rollup` — exposes `ayuda_equivalente`, **not** `importe`
- `v_adjudicacion` — lots where `nif_adjudicatario IS NOT NULL`
- `v_cobertura` — quarantine rate, unattributed share, discard counts, soft-flag rates

Every published figure is accompanied by its coverage numbers ([ingestion 06](../ingestion/06-validation.md)).
