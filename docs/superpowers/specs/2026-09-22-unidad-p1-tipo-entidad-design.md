# Unit P1 — `tipo_entidad`, the curated `Q` list, and what stays open. Design, 2026-09-22

The first post-processing unit. `03-entidades.md` §Mapping drew a prefix → type mapping and
said *"`tipo_entidad` is created when the curated list exists as data and a code path
applies it — not before"*. This unit creates both: two CSVs in `src/boe_agent/datos/`, a
stdlib loader in `dominio/`, one migration that adds the column and its quota rows, and the
existing `entidades` projection carrying the value. **No new entry point**, no network, and
**`V` stays exactly where the owner left it** (D-1, open): `sin_clasificar`, counted.

**Zero live requests were spent on this document.** Every figure comes from read-only
`SELECT`s over the dev database on 5433 — January 2025, `concesion` current rows
(41,170 rows, €976,437,322.50 of `importe`, 27,374 `entidad` rows of which 27,339 carry a
NIF) — or from a prior measurement cited with its date and its denominator. Nothing was
written: no migration applied, no row changed.

Implements [`postproceso/IMPLEMENTATION-ORDER.md`](postproceso/IMPLEMENTATION-ORDER.md) §P1
as amended 2026-09-22 (the buyer mapping's rows were filled the same day by the first real
run, `PROGRESS.md` §23, so what is left of P1 is `tipo_entidad`, `Q`'s curation and D-1).
Mapping design: [`storage/03-entidades.md`](storage/03-entidades.md) §Mapping and
[`postproceso/01-derivadas.md`](postproceso/01-derivadas.md). Sibling mapping, whose shape
this copies: [`2026-09-22-unidad-s7-organo-design.md`](2026-09-22-unidad-s7-organo-design.md)
§3.4.

---

## 1. The population, measured 2026-09-22 on January 2025

### 1.1 Money by NIF prefix, so the mapping's stakes are visible

Over the 41,170 current `concesion` rows with a NIF (`importe`, share of the €976.4M total):

| prefix | records | distinct NIFs | € | share | design block says |
|---|---:|---:|---:|---:|---|
| `B` | 17,525 | 15,165 | 441,917,544.31 | 45.27% | empresa |
| `P` | 3,845 | 2,186 | 203,842,094.83 | 20.88% | administracion |
| `G` | 2,662 | 2,185 | 127,235,400.86 | 13.03% | sin_animo_lucro |
| `A` | 4,870 | 1,000 | 89,020,955.82 | 9.12% | empresa |
| `F` | 1,171 | 960 | 38,572,078.08 | 3.95% | empresa |
| `V` | 1,013 | 685 | 28,087,707.33 | 2.88% | **sin_clasificar** (D-1 open) |
| `Q` | 1,044 | 496 | 14,083,898.34 | 1.44% | **curated list; rest sin_clasificar** |
| `E` | 2,814 | 2,240 | 11,722,013.12 | 1.20% | empresa |
| `J` | 2,734 | 2,039 | 9,273,982.87 | 0.95% | empresa |
| `H` | 95 | 92 | 5,792,631.18 | 0.59% | otros |
| `R` | 249 | 170 | 3,424,994.52 | 0.35% | sin_animo_lucro |
| `S` | 159 | 77 | 3,080,749.51 | 0.32% | administracion |
| `N` | 33 | 32 | 127,935.27 | 0.013% | *no entry* |
| `U` | 4 | 3 | 53,447.35 | 0.005% | empresa |
| `W` | 5 | 5 | 12,201.54 | 0.001% | *no entry* |
| `C` | 2 | 2 | 6,636.65 | 0.001% | *no entry* |
| `D` | 1 | 1 | 612.68 | 0.000% | *no entry* |
| `Y` | 1 | 1 | 83.25 | 0.000% | not a legal person (`forma_juridica IS NULL`) |

**The prefix table resolves 95.68% of January's money on its own** (everything but `V`,
`Q`, `N`, `W`, `C`, `D`, `Y`). The unit's whole difficulty is inside the remaining 4.32%,
and 2.88 of those points are `V`, which this unit does not touch by decision.

### 1.2 `Q` on this population: the 12-day premise does not transfer

`03-entidades.md` measured, on the 12-day sample of 2026-09-13, that **25 `Q` NIFs resolve
95% of `Q`'s money**. On January 2025 the curve is much flatter:

| top-N `Q` NIFs by € | cumulative share of `Q` money |
|---:|---:|
| 10 | 47.38% |
| 25 | 59.05% |
| 50 | 68.49% |
| 100 | 80.59% |
| 200 | 93.57% |
| 496 (all) | 100% |

The reason is visible in the names, **measured by regex for this paragraph only, never
keyed on** (decision 2 forbids name matching in production, and `03-entidades.md` says
explicitly that characterising by name and keying by name must not be confused):

| what the name says | distinct NIFs | € | share of `Q` |
|---|---:|---:|---:|
| `INSTITUT` / `ESCOLA` / `ESCUELA` — public schools, almost all Catalan, `Q08…`/`Q58…` | 414 | 5,793,592.50 | 41.1% |
| universities | 13 | 3,486,355.49 | 24.8% |
| `CONSEJO REGULADOR` / `D.O.` — two rows, one of them the largest `Q` NIF of the month | 2 | 2,187,822.89 | 15.5% |
| public bodies by name (CSIC, ADIF-AV, port authority, consorcio, AECT…) | 6 | 849,981.17 | 6.0% |
| Cruz Roja | 1 | 806,564.49 | 5.7% |
| unresolved by any pattern | 55 | 556,899.90 | 4.0% |
| `COLEGIO OFICIAL` — professional bodies | 3 | 295,816.90 | 2.1% |
| sports federations | 2 | 106,865.00 | 0.8% |

Two consequences the sample could not show:

1. **A curated list of ~20 NIFs is still right, but it resolves ~60% of `Q`'s money here,
   not 95%.** The 12-day figure was dominated by one €85M grant (60.9% of that sample's
   `Q` money, `03-entidades.md`); without a single giant, `Q` is a long tail. The list
   is built from what is observed and largest, and the document says what it leaves out.
2. **The tail is 414 public schools that cannot be curated one by one** and must not be
   matched by name. They end as `sin_clasificar` — 41% of `Q`'s money, **0.59% of all
   money** — and the quota says so. Whether their NIF *digits* encode "school" is not
   published anywhere the repository can cite, so it is not a rule here (§7).

### 1.3 `V`, measured only to say why it is not touched

The 685 `V` NIFs: 27 read as `A.I.E.` (€7.95M, 28.3% of `V`), 83 as municipal party groups
(€3.77M, 13.4%), 575 as nothing recognisable (€16.37M, 58.3%). The 12-day refutation
holds in shape — mixed, un-curatable by NIF — and D-1 is the owner's. `V` maps to
`sin_clasificar` **explicitly**, with a row in the prefix file that says why, so that
the absence is a decision one can read and not a gap one has to notice.

### 1.4 The letters with no entry in the design block

`N` (32 NIFs, Portuguese `LDA` and Polish `SP. Z O.O.` transport firms by name) and `W`
(5) are *foreign entities* and *permanent establishments of non-residents* under the
Orden — a legal situation, not a legal form. They stay unmapped → `sin_clasificar`,
counted, as `03-entidades.md` asks.

`C` (2) and `D` (1) are different: **Orden EHA/451/2008 art. 3 assigns `C` to sociedades
colectivas and `D` to sociedades comanditarias**, both commercial companies under the
Código de Comercio, and the observed names agree (`… Y CIA SOCIEDAD COLECTIVA`, `… SRC`).
The design block left them out for lack of measurement, not because their type was in
doubt. This design maps **`C D → empresa`** in the prefix file with that citation in the
`nota` column. It is a departure from the block and it is recorded as reversible (DP1-7).

`Y` (1 row, a natural person's NIE) already reads `forma_juridica IS NULL`, the objective
marker unit 5 built for exactly this population. `tipo_entidad` adds nothing to it and
says `sin_clasificar`; a `persona_fisica` value would duplicate an objective column with
a derived one.

---

## 2. Derived and recomputable, not versioned

`tipo_entidad` is a column of `entidad`, which `estado-actual.md` §"`entidad` is derived,
not versioned" already settles: no lineage columns, upsert only, recomputed from L1 by
`proyectar_entidades`. A mapping change is a re-run of `python -m boe_agent.comandos.entidades`,
never a re-ingest, which is what `01-derivadas.md` §Recomputation promises.

It is **not** a generated column, unlike `forma_juridica` and `es_ute`: a generated column
can only see its own row, and this value depends on two files. It is **not** on `concesion`
either, for the reason S7 gave for `dominio_politica`: denormalising a mapping onto a
versioned row makes its hash a function of the CSV, and one edited line would re-version
every grant of every school.

---

## 3. What P1 builds

### 3.1 The two files

`src/boe_agent/datos/tipo_entidad_prefijos.csv` — `prefijo,tipo,nota`:

```
A empresa · B empresa · C empresa · D empresa · E empresa · F empresa · J empresa · U empresa
G sin_animo_lucro · R sin_animo_lucro
P administracion · S administracion
H otros
V sin_clasificar   (D-1, open; the row exists so the absence is readable)
```

`Q` has **no row on purpose**: the default for an uncurated `Q` is `sin_clasificar`, and a
`Q` row would make it something else silently. `N` and `W` have no row either (§1.4). Every
row's `nota` cites the Orden article or the decision.

`src/boe_agent/datos/tipo_entidad_excepciones.csv` — `nif,nombre_observado,tipo,nota`,
the curated list. **Twenty rows, all observed in January 2025**, none from memory (S7's
rule: *"do not add rows from memory"*), each with the legal nature that decides the type:

| tipo | rows |
|---|---|
| `administracion` | the eight public universities (Cantabria, Valladolid, Burgos, Málaga, Vigo, Barcelona, Politècnica de València; Instituto Universitario General Gutiérrez Mellado, UNED), CSIC, ADIF-Alta Velocidad, Autoridad Portuaria de Vigo, CREAF (consorcio público), AECT Galicia–Norte de Portugal |
| `otros` | the corporaciones de derecho público: C.R.D.O. Jamón de Teruel, D.O.P. Oli de Mallorca, Colegio Oficial de Ingeniería Geomática y Topografía, Colegio Oficial de Ingenieros Técnicos Forestales |
| `sin_animo_lucro` | Cruz Roja Española, Federación Española de Bolos, Federación Galega de Automobilismo |

Corporaciones de derecho público are neither administration nor companies nor
associations; `otros` is the design block's bucket for `H` and it is the honest one here
(DP1-6, reversible). `TESORERO SCE` (`Q8855008B`, €141k) is left out: the name does not say
what it is, and a curated row that cannot cite its basis is a guess with a file extension.

### 3.2 The loader, stdlib only

`src/boe_agent/dominio/tipo_entidad.py`, the shape of `dominio_politica.py`:

- `TIPOS = frozenset({"empresa", "sin_animo_lucro", "administracion", "otros", "sin_clasificar"})`
  and `SIN_CLASIFICAR = "sin_clasificar"` — the closed codomain, written once, and pinned
  by a text test to the CHECK in `0016` the way `LETRAS_DE_PERSONA_JURIDICA` is pinned to
  `0008`.
- `cargar_prefijos(*, ruta=None) -> dict[str, str]` and
  `cargar_excepciones(*, ruta=None) -> dict[str, str]`, cached per `ruta`. Both raise
  `ValueError` on: a repeated key, an empty key, a `tipo` outside `TIPOS`, a prefix that is
  not one of `LETRAS_DE_PERSONA_JURIDICA`, an exception NIF that does not start with `Q`,
  and **an exception row whose `tipo` is `sin_clasificar`** — a curated row saying "unknown"
  is a row nobody curated.
- `tipo_de(nif: str | None) -> str`, **total**: `None` → `sin_clasificar`; the NIF's
  exception row if it has one; else its prefix's row; else `sin_clasificar`. **Never
  `KeyError`** — `03-entidades.md`'s note *"with teeth"*.

### 3.3 The column and its quota rows: migration `0016`

```sql
ALTER TABLE entidad
  ADD COLUMN tipo_entidad text NOT NULL DEFAULT 'sin_clasificar',
  ADD CONSTRAINT entidad_tipo_en_el_conjunto_cerrado
    CHECK (tipo_entidad IN ('empresa','sin_animo_lucro','administracion','otros','sin_clasificar'));
CREATE INDEX entidad_por_tipo ON entidad (tipo_entidad);
```

The `DEFAULT` is what lets the 27,374 rows already on 5433 gain the column, and it is the
truthful value for a row no projection has classified yet. It stays after the backfill:
the only writer is `_upsert_entidades`, which always names the column, so the default
never reaches a row through the code path.

The same file re-creates `v_cobertura` with three more rows — S8 wrote *"una fila más en
el `CREATE OR REPLACE` de una migración futura"* for exactly this, and `0014` is frozen:

| libro | figura | numerador / denominador | poblacion |
|---|---|---|---|
| concesiones | beneficiario sin tipo de entidad | `entidad` rows with `tipo_entidad = 'sin_clasificar'` / `entidad` rows with a NIF | `entidades con NIF` |
| concesiones | dinero de beneficiario sin tipo | `ayuda_equivalente` of current grants whose `entidad` row is `sin_clasificar` / of current grants with a NIF **and** an `entidad` row | `euros de ayuda_equivalente vigentes con fila en entidad` |
| concesiones | beneficiario sin fila en entidad | current grants with a NIF and no `entidad` row / current grants with a NIF | `concesiones vigentes con NIF` |

The third is the companion S8's rule demands for the second: the money row's join can
miss (dimension not yet projected), and a served absence carries its own count. `P7` may
compute a ratio from these pairs and may not define a fourth.

### 3.4 Where the value is written, and what the command prints

`db/entidades.py::_upsert_entidades` names `tipo_entidad = tipo_de(nif)` on insert **and**
on the `ON CONFLICT … DO UPDATE`, so a re-run after a CSV change moves every row. Two new
quotas ride `ResultadoEntidades` next to the six that exist — `cuota_sin_clasificar`
(`entidades con NIF`) and `cuota_dinero_sin_clasificar` (same pair as the view's money
row) — and `comandos/entidades.py` prints them as `numerador/denominador = % [poblacion]`,
never a bare percentage. **No new entry point** (`AGENTS.md` still says twelve).

---

## 4. The guards, and what each refuses

- **A file that lies is refused at load**, not at write: unknown `tipo`, a prefix outside
  the seventeen letters, a non-`Q` exception, a `sin_clasificar` exception, a repeated key.
- **The schema refuses a value outside the closed set** by name
  (`entidad_tipo_en_el_conjunto_cerrado`), and refuses `NULL`.
- **The codomain is written once.** The CHECK's literal list and `TIPOS` are compared by a
  test that reads the migration file.
- **Nothing here bypasses unit 5's guards**: `DimensionVacia`, `DimensionMenguada` and the
  advisory lock are untouched; the value is one more column in an upsert that already
  exists.

---

## 5. Done when — falsifiable, each with its mutation

| # | Criterion | Mutation that must turn it red |
|---|---|---|
| **P1-C1** | `Q2866001G` types as `sin_animo_lucro` (the order's own done-when), via the exception file and not via any prefix row. | Delete Cruz Roja's row → `sin_clasificar`, the test fails. Add a `Q,sin_animo_lucro` row to the prefix file → the loader must refuse it (a `Q` prefix row is forbidden) and that test fails if the refusal is removed. |
| **P1-C2** | An unmapped prefix never raises: `tipo_de("N0085425G") == "sin_clasificar"`, `tipo_de("W…")`, `tipo_de("Y1920043V")`, `tipo_de(None)` — all `sin_clasificar`, none `None`, none `KeyError`. | Make `tipo_de` index the dict → `KeyError`, fails. Return `None` → fails. |
| **P1-C3** | `V` is `sin_clasificar` **by a row**, not by absence: `cargar_prefijos()["V"] == "sin_clasificar"`. | Delete the `V` row → the presence test fails (the fallback still gives `sin_clasificar`, which is why the test reads the file and not `tipo_de`). |
| **P1-C4** | The codomain is one set in two places: the CHECK in `0016` lists exactly `TIPOS`. | Add `'persona_fisica'` to the CHECK only → the text-pin test fails. |
| **P1-C5** | After a projection every `entidad` row with a NIF has a `tipo_entidad` in `TIPOS`, none is `NULL`, and a NIF that matches a curated row carries that row's type while its prefix sibling does not. | Drop `tipo_entidad` from the upsert's `DO UPDATE` → the "second pass after a CSV change moves the row" test fails. |
| **P1-C6** | The command prints `sin tipo de entidad: n/d = % [entidades con NIF]` and the money line; both pairs equal independent `SELECT`s. | Delete the line → fails. Swap the population for `entidades` (including the NIF-less) → the population test fails; 1/27,339 and 1/27,374 are different claims. *Amended 2026-09-22 at execution: the printed population is `POBLACION_ENTIDADES_CON_NIF`, "entidades de la dimensión con NIF (entidad WHERE nif IS NOT NULL)", pinned by an older test, so the line ends with that longer string and `[entidades con NIF]` above is approximate; `v_cobertura`'s row uses the short `entidades con NIF`. Same population, two strings — cosmetic, but real (`PROGRESS.md` §24).* |
| **P1-C7** | `v_cobertura` serves the three new figures with the populations of §3.3, and `test_concesiones_trae_todas_sus_companeras`'s closed set grows by exactly those three. | Remove any one from the view → the closed-set test fails. Make the money denominator include grants with no `entidad` row → the companion test that seeds one such grant fails. |
| **P1-C8** | `0001`–`0015` are byte-identical (`git diff --stat` empty for `migraciones/` except `0016`), and `tests/db/test_migraciones.py` stays green. | Editing `0014` to add the rows instead → `MigracionAlterada` on 5433 and on the checksum test. |

---

## 6. Decisions

### Irreversible — take these before `0016` is first applied

The first `python -m boe_agent.comandos.entidades` against 5433 freezes `0016`.

- **DP1-1 — the column.** `entidad.tipo_entidad text NOT NULL DEFAULT 'sin_clasificar'`,
  CHECK on the five literals. Text and not an enum: adding a value is a new migration in
  both cases and text keeps the house form (`entidad_nombre.fuente`).
- **DP1-2 — five values, no `persona_fisica`.** `forma_juridica IS NULL AND nif IS NOT NULL`
  already says it objectively (§1.4).
- **DP1-3 — three `v_cobertura` rows** with the populations of §3.3, added by
  `CREATE OR REPLACE VIEW` in `0016`.

### Reversible — a CSV line, a re-run, no migration

- **DP1-4 — the twenty curated rows** and the ones left out (`TESORERO SCE`; the 414
  schools).
- **DP1-5 — `V → sin_clasificar` by an explicit row.** D-1 remains the owner's.
- **DP1-6 — corporaciones de derecho público → `otros`.**
- **DP1-7 — `C`, `D → empresa`**, departing from the design block on the Orden's own text.
- **DP1-8 — exceptions are `Q`-only** in the file's validation. Lifting it is one check.

---

## 7. What this design cannot prove

- Whether the `Q08…`/`Q58…` schools can be typed by a published rule on the NIF's digits.
  Nothing citable says so; until it does they are `sin_clasificar` and the quota shows 0.59%
  of money there.
- That the twenty rows' legal natures are current. They are stated from the entities'
  public nature as of the observed name; the `nota` column is where a correction goes.
- Anything about `V` beyond what §1.3 measured. D-1 is not this unit's to close.

## 8. Provenance

All figures: `SELECT`s on `postgresql://boe:boe@localhost:5433/boe`, 2026-09-22, January
2025 only, `valid_to IS NULL`. 12-day figures: `storage/03-entidades.md` (2026-09-13).
