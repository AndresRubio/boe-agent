# Unit P4 — The labelled evaluation set: the sample, the file, the loader. Design, 2026-09-23

`03-clasificacion.md`: *"The labelled set is the deliverable. Without it there is no error
bar, no way to tell whether a model helps, and no defence of the headline number."* The
labels are a human's — the owner's — and this unit does not invent them. What it builds is
everything around them: a **deterministic, stratified sample** drawn from what the store
holds, a **version-controlled file** with the label column empty, and a **loader that
refuses to serve an evaluation over unlabelled rows**. P5 evaluates the regex against this
file once the owner has filled it.

**Zero live requests.** Figures are read-only `SELECT`s on the dev database (January 2025,
41,170 current grants), 2026-09-23. Nothing was written.

Spec: [`postproceso/03-clasificacion.md`](postproceso/03-clasificacion.md);
[`postproceso/IMPLEMENTATION-ORDER.md`](postproceso/IMPLEMENTATION-ORDER.md) §P4.

---

## 1. The population, measured 2026-09-23

### 1.1 What a "convocatoria" is in this store

`convocatoria` (the call) has no table; the store holds grants, each carrying
`id_convocatoria` and the call's title `convocatoria` (median 108 characters, min 5, max
255). January 2025 has **1,132 distinct `id_convocatoria`**, one title each (the pair count
equals the id count), none NULL:

| `nivel1` | distinct convocatorias | grants |
|---|---:|---:|
| LOCAL | 682 | 5,644 |
| AUTONOMICA | 316 | 11,243 |
| ESTADO | 114 | 24,032 |
| OTROS | 20 | 251 |

`03-clasificacion.md` says *ESTATAL / AUTONOMICA / LOCAL* — the store's values are
`ESTADO`, `AUTONOMICA`, `LOCAL`, `OTROS` (S5, `02-busqueda.md`). Four strata, not three.

### 1.2 What the titles say — a measurement, not a classifier

Whole-title regexes over the 1,132 distinct titles, **to size the strata, never to label**:

| `nivel1` | `concurrencia competitiva` | `directa` | `convenio` | `nominativ` | titles |
|---|---:|---:|---:|---:|---:|
| LOCAL | 27 | 41 | 127 | 110 | 682 |
| AUTONOMICA | 3 | 14 | 37 | 14 | 316 |
| ESTADO | 2 | 13 | 0 | 0 | 114 |
| OTROS | 0 | 1 | 1 | 0 | 20 |

Most titles say nothing about the route (`Ayudas a la inversión en materia de productos
vinícolas 2019-2023`), which is why `sin_determinar` is a class and why the 34.5% / 7.8%
figures of `08-measurements.md` remain unpublishable until the error rate is measured **per
stratum**: LOCAL titles say `convenio` and `nominativa` far more often than ESTADO ones,
so a regex's recall plausibly differs by stratum — the exact artefact the spec warns of.

### 1.3 The person-name risk in a title

The store never persists a natural person from BDNS and nothing from either source puts one
in git (`tests/fixtures/README.md`). Titles are calls, not beneficiaries, and the
individual filter discards individual grants before L1 — but a nominative call **can** name
its recipient in the title. The sample is drawn from calls whose grants reached L1
(organisations by the filter's own rule), and the draw script flags any title matching a
honorific pattern (`D\.`, `Dña\.`, `DON `, `DOÑA `) for the owner to review before the file
is committed. Measured on January 2025: **0 of 1,132** titles match it.

> *Corrected at the first real draw, 2026-09-23. The pattern as first written (`D` without
> a dot) flagged 3 of the 200 sampled titles — all false positives on `I+D` and `R.D.` — and
> missed `Residencia San Miguel- Don Miguel Revuelta` (mixed case). It now requires the dot on
> `D.`/`Dña.`, matches `Don`/`Doña` as words in any case, and flags exactly two titles in the
> shipped file: `188607` (`R.D.`, a Real Decreto) and `1024482` (an institution named after a
> person), both reviewed and kept — recorded
> in `tests/fixtures/test_poblaciones.py::HONORIFICOS_REVISADOS` so a new flagged title
> fails the suite until someone reviews it.*
>
> *Second correction, 2026-09-23, from a regex corpus added after the first: `\b` before
> `D.` accepted the dot of `R.D.`, so `188607` was flagged by its second `D.`. The pattern now
> requires neither a word character nor a dot before the honorific; `HONORIFICOS_REVISADOS`
> is `{1024482}` alone.*

---

## 2. What P4 builds

### 2.1 The draw — `tests/fixtures/muestrear_ruta_concesion.py`, a capture script, not an entry point

Like `capturar_unidad_5.py`: a script under `tests/fixtures/`, run by hand against
`BOE_AGENT_DSN`, **read-only**. It selects the distinct `(id_convocatoria, nivel1,
convocatoria)` of current grants, orders each stratum by
`md5(id_convocatoria::text || ':' || semilla)` with `semilla = 'p4-2026-09-23'`, takes the
first `N` per stratum, and writes the CSV of §2.2 with `ruta_concesion` empty. Deterministic:
the same store and seed give the same file. Quotas: **60 / 60 / 60** for ESTADO,
AUTONOMICA, LOCAL and **all 20** of OTROS — 200 rows, equal counts on the three strata the
headline compares, so a difference in error rate between them is measurable with the same
precision on each side.

### 2.2 The file — `src/boe_agent/datos/ruta_concesion_etiquetas.csv`

```
id_convocatoria,nivel1,convocatoria,ruta_concesion,etiquetador,fecha_etiqueta,nota
```

`ruta_concesion` ∈ `{concurrencia_competitiva, concesion_directa, convenio, sin_determinar}`
or **empty** (unlabelled). `etiquetador` and `fecha_etiqueta` are empty until a label
exists and mandatory once it does. `nota` is free text. The file ships **with 200 rows and
0 labels**, and that number is printed, never hidden.

### 2.3 The loader — `dominio/ruta_concesion.py`, stdlib only

- `CLASES = frozenset({...})` — the four classes, written once; P5 imports them.
- `cargar_etiquetas(*, ruta=None) -> list[Etiqueta]` (a `NamedTuple`): `ValueError` on a
  repeated `id_convocatoria`, a `nivel1` outside the four, a `ruta_concesion` outside
  `CLASES` or empty-vs-labelled inconsistency (label without `etiquetador`/`fecha`, or
  those without a label), a `fecha_etiqueta` that is not ISO.
- `balance(etiquetas) -> dict[str, Cuota]`: per stratum, `labelled / rows` with population
  `convocatorias muestreadas de <nivel1>` (`Cuota` from `db/entidades.py`? no — `dominio/`
  may not import `db/`; a local `NamedTuple` of the same three fields, and P7's reporter
  rule applies: pairs, never a rate).
- `conjunto_evaluable(etiquetas) -> list[Etiqueta]`: only labelled rows, and **raises
  `ConjuntoSinEtiquetar`** (an `ErrorIngesta`) when any stratum has fewer than
  `MINIMO_POR_ESTRATO = 30` labels — the guard P5 must hit before it prints a precision.

### 2.4 What it does not build
Labels. A classifier. An entry point (the draw is a fixture script; the loader is a
library). Anything from the 2025 baseline of 70,210 calls that the store does not hold.

---

## 3. Done when — falsifiable, each with its mutation

| # | Criterion | Mutation that must turn it red |
|---|---|---|
| **P4-C1** | The file exists, parses, has 200 rows: 60 ESTADO, 60 AUTONOMICA, 60 LOCAL, 20 OTROS, no repeated id, every `nivel1` in the four. | Delete a row → the count test red. Duplicate an id → loader red. |
| **P4-C2** | The draw is deterministic: running the script twice against the same base yields byte-identical output (tested on a seeded testcontainer with > 60 calls per stratum). | Order by `random()` → red. |
| **P4-C3** | An unlabelled set is not evaluable: `conjunto_evaluable` raises `ConjuntoSinEtiquetar` naming the strata below 30 on the shipped file; with 30 labels per stratum seeded in a tmp file it returns them. | Lower the minimum to 0 → red. Return the unlabelled rows → red. |
| **P4-C4** | A label without `etiquetador` or `fecha_etiqueta`, or a class outside `CLASES`, is refused at load. | Drop the check → red. |
| **P4-C5** | `balance` serves pairs with population names, never a rate; the shipped file reads `0/60`, `0/60`, `0/60`, `0/20` (OTROS with the suffix ` (exento: n < 30 filas)`, DP4-4). | Return a float → red. |
| **P4-C6** | No title in the shipped file matches the honorific pattern (`tests/fixtures/test_poblaciones.py` style guard). | Insert `D. ` in a title → red. |
| **P4-C7** | `0001`–`0019` untouched; no migration in this unit. | — |

## 4. Decisions
- **DP4-1** (reversible) 60/60/60/20 and seed `p4-2026-09-23`; redrawing is a new seed
  and a new file, never an edit of labelled rows.
- **DP4-2** (reversible) `MINIMO_POR_ESTRATO = 30`.
- **DP4-4** (reversible) a stratum with fewer than 30 rows in total is exempt from the
  minimum and says so in its population string; today that is OTROS (20 rows).
- **DP4-3** the file lives in `datos/` with the other curated data, not in
  `tests/fixtures/` (it is not a capture; it is a curated asset P5's code reads).

## 5. What this design cannot prove
Whether 60 per stratum gives a usable confidence interval — that depends on the observed
error rate, which needs the labels. And whether January 2025's calls represent 2025's:
they are the ones the store holds.

## 6. Provenance
`SELECT`s on 5433, 2026-09-23.
