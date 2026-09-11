# Entity dimension

The only thing joining the two ledgers. **NIF is the sole key** ([ingestion decision 2](../ingestion/00-decisions.md)).

```
entidad
  nif                text PK
  forma_juridica     char(1)    OBJECTIVE - the NIF prefix, as published
  tipo_entidad       text       DERIVED   - see mapping below
  nombre_preferido   text       most frequent observed variant, display only
  es_ute             boolean    forma_juridica = 'U'

entidad_nombre                  every observed spelling
  nif    text -> entidad
  nombre_raw  text
  fuente      text              bdns | boe
  veces       int
```

`entidad_nombre` exists because Cruz Roja's 372 records carry **42 distinct spellings** across four languages plus three mojibake corruptions (`ESPAÃ‘OLA`, `ESPAÐOLA`, `ESPA&XD1OLA`). Names are display-only and never a key; retaining the variants lets a candidate-match table be built later without re-fetching.

## Legal form is not entity type

The prefix is reliable as **legal form** and unreliable as **entity type**. Observed across 726 organisation beneficiaries:

| prefix | n | contents |
|---|---|---|
| `G` | 255 | FUNDACION TRIANGULO · FUNDACION SECRETARIADO GITANO · asociaciones |
| `B` | 150 | S.L. |
| `P` | 139 | AYUNTAMIENTO DE … |
| `A` | 82 | S.A. |
| `F` | 40 | cooperativas (SCCL) |
| `Q` | 17 | **MIXED** — UNIVERSIDADE DA CORUÑA · SEGURIDAD SOCIAL · **CRUZ ROJA ESPAÑOLA** · a state school |
| `V` | 12 | **MIXED** — GRUPO MUNICIPAL VOX / PSOE / PP / COMPROMIS · COMITE DISCAPACIDAD |
| `J` | 8 | sociedades civiles |
| `H` | 6 | comunidades de propietarios |
| `E` | 6 | comunidades de bienes |
| `R` | 6 | **CARITAS DIOCESANA** · JUVENTUD OBRERA CRISTIANA · HIJAS DE LA CRUZ |
| `U` | 4 | UTEs — **including as grant recipients**, not only contract awardees |
| `S` | 1 | RED FERROVIARIA VASCA |

Three consequences:

1. **`Q` cannot classify Cruz Roja.** It shares the prefix with SEGURIDAD SOCIAL and a state school. "Q = NGO" would count ministries as NGOs; "Q = public body" would classify Cruz Roja as government.
2. **`R` is a category easily missed** — religious institutions, including Cáritas. Between them, Cruz Roja (`Q`) and Cáritas (`R`) are arguably Spain's two largest NGOs and **neither is in `G`**. A "G = NGO" rule misses both.
3. **UTEs receive grants**, so the UTE rule is not contracts-only.

## Mapping

```
A B E F J U  -> empresa
G R          -> sin_animo_lucro
P S          -> administracion
H            -> otros
Q V          -> curated exception list; unresolved -> sin_clasificar
```

The exception list is **published as data alongside the code**: Cruz Roja -> `sin_animo_lucro`, Seguridad Social -> `administracion`, municipal party groups -> their own category if wanted.

Curation rather than heuristics because `Q` and `V` are 29 of 726 records and the high-value entities are few and stable. Regexing "CRUZ ROJA" out of a name field would be exactly the name-matching decision 2 forbids.

`sin_clasificar` is **counted and published** like the quarantine and unattributed shares.

## Unidentifiable recipients

A synthetic entity per source holds records with no usable NIF — 4% of BOE awardees carry masked NIFs (`****6112*`), and `Supeim, S.L.` proves masking does **not** imply a natural person in BOE.

Body-level totals stay correct; entity rankings carry an explicit unattributed share.

## UTEs

`forma_juridica = 'U'`, `es_ute = true`, **never decomposed**. Participation shares are not public — Civio's FOI request and appeal both failed. A UTE's awards belong to the UTE.
