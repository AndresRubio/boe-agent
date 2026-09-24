# Unit P5 — "The award-route classifier, scored once" Design, 2026-09-24

P5 is the fifth step of the post-processing roadmap
([`postproceso/IMPLEMENTATION-ORDER.md`](postproceso/IMPLEMENTATION-ORDER.md) §P5):
*"Regex, scored against P4. Precision and recall per class **and per stratum**. Done when:
the error rate is measured."* A regex reads a BDNS call's title and returns one of the four
award-route classes. It is then scored against labels it has never seen, separately for each
`nivel1`, because the indicative finding (ESTADO 34.5 % vs LOCAL 7.8 % direct awards) is a
difference across `nivel1`. If the classifier errs differently by stratum, that finding is an
artifact ([`postproceso/03-clasificacion.md`](postproceso/03-clasificacion.md)).

**Approved by the owner in a design session, 2026-09-24.** The decisions in §6 marked
*owner* are theirs.

**Zero live requests were spent on this document.** Everything measured was read-only SQL on
5433 (2026-09-24), or files read line by line.

## 1. What exists, measured

### 1.1 There is no earlier classifier to score

[`ingestion/08-measurements.md`](ingestion/08-measurements.md) §"Award route" reports
*"Direct/nominative share: ESTADO 34.5 % · AUTONOMICA 21.6 % · LOCAL 7.8 %"* from a "regex
heuristic" over **3,000 convocatorias of 2026**. The regex itself is not in the repository,
only its results, so it cannot be scored. P5 writes a new one.

### 1.2 The labels

- **Development set.** `src/boe_agent/datos/ruta_concesion_etiquetas.csv` holds 200 January
  2025 convocatorias (60 ESTADO · 60 AUTONOMICA · 60 LOCAL · 20 OTROS), labelled 200/200 by
  Claude on 2026-09-24 at the owner's delegation. The labels follow
  [`2026-09-24-p4-guia-de-etiquetado.md`](2026-09-24-p4-guia-de-etiquetado.md), and a blind
  second reading agreed 199/200 (`PROGRESS.md` §34).
- **The owner's P4 decisions** (§34): the four classes stay, and convenios stay a class of
  their own even when the title also says the grant is direct.
- **No person has checked the labels.** The owner accepted them and deferred the spot-check.

### 1.3 The population left for a held-out set (read-only, 5433, 2026-09-24)

1,135 distinct `id_convocatoria` have current grants (`valid_to IS NULL`):
684 LOCAL · 317 AUTONOMICA · 114 ESTADO · 20 OTROS. (P4 counted 1,132 on 2026-09-23; the
queue re-swept January in between.) Once the 200 development ids are excluded, **624 LOCAL ·
257 AUTONOMICA · 54 ESTADO · 0 OTROS** remain.

### 1.4 What exists to reuse

- `dominio/ruta_concesion.py`:
  - `CLASES`, `NIVELES`, `Etiqueta` and `Par`;
  - `cargar_etiquetas(ruta=…)`, which validates;
  - `balance`, where a stratum with no rows reads `0/0` and is exempt, since `0 < 30`;
  - `conjunto_evaluable` (DP4-4).
- `tests/fixtures/muestrear_ruta_concesion.py`, the deterministic P4 draw: `md5(id ||
  ':' || semilla)` per stratum, read-only, the honorific guard included.
- `tests/apoyo/test_puntos_de_entrada.py` checks that `AGENTS.md` states the real number of
  entry points (**seventeen** today, `NUMEROS` goes up to seventeen).

## 2. What P5 builds

### 2.1 The held-out set, `src/boe_agent/datos/ruta_concesion_prueba.csv`

- **The draw.** The P4 draw script gains an exclusion (the ids of the development file) and
  runs with seed **`p5-prueba-2026-09-24`**. The quotas are **ESTADO 54** (every one left),
  **AUTONOMICA 60**, **LOCAL 60** and **OTROS 0** (none left). The result has the same seven
  columns as the development file. The draw runs twice on 5433, and the two files must be
  byte-identical, as in P4. Titles the honorific guard flags are reviewed before committing,
  as in P4.
- **The labelling** uses the same guide and the same protocol:
  1. Claude's pass, each `nota` reading `R<n> · <confianza> · <motivo>`, with
     `etiquetador = claude-opus-5-5`;
  2. a blind second pass (a separate model instance given only the guide and the titles);
  3. disagreements settled by guide §4;
  4. the agreement figure and the disagreements recorded in `PROGRESS.md`.
- **The order is part of the design.** The labelled held-out file is committed **before**
  `dominio/clasificador_ruta.py` exists. The branch's `git log` is the evidence, and the final
  review checks it.
- **Loader.** `ruta_concesion.cargar_prueba()` loads the held-out file with the same
  validation. `cargar_etiquetas()` keeps loading the development file, unchanged.

### 2.2 `src/boe_agent/dominio/clasificador_ruta.py`, the classifier

- Standard library only, no I/O.
- `METODO = "regex"` and `VERSION = "regex-v1"`.
- `Clasificacion(clase: str, regla: str)` is a frozen dataclass. `clase` is always in
  `CLASES`, imported from `ruta_concesion` and never redefined.
- `clasificar(titulo: str) -> Clasificacion` works in two steps:
  1. **Normalise.** `casefold`, strip combining accents (NFKD), collapse whitespace. This is
     the only normaliser in Python. The SQL one in `0018` serves search and is not shared.
  2. **Match.** Walk an ordered tuple of `(regla, patrón, clase)`. The first match decides;
     no match gives `("sin_determinar", "ninguna")`.
- Patterns cover Spanish and the Catalan and Galician forms seen in the development set
  (`conveni`, `nominativament`).
- **Who writes it** (DP5-4). A subagent that is given the development CSV, the guide, and
  this design. It is **never given the held-out file**, and its brief forbids opening it. The
  guide may be used (DP5-7).
- **Not built:** repairing mojibake. The January titles read so far are clean, and a garbled
  title falls through to `sin_determinar`, where it is counted, not hidden.

### 2.3 The score, `evaluar` in `dominio/clasificador_ruta.py`

`evaluar(etiquetas, clasificar) -> Evaluacion` returns the following, for each stratum in
`ESTADO, AUTONOMICA, LOCAL, OTROS` order and for all strata together:
- **the confusion matrix**, labelled class × predicted class, as counts;
- **precision per class** as a `Par`: correct predictions of the class over all predictions of
  the class;
- **recall per class** as a `Par`: correct predictions of the class over all rows labelled with
  the class;
- **the direct-award share** as two `Par`s side by side: `concesion_directa` as labelled, and
  as predicted, each over the stratum's rows.

Every figure is a pair `numerador/denominador`. A zero denominator prints as `sin filas` and
never as `0 %`. `evaluar` takes only labelled rows (`conjunto_evaluable`), so it inherits the
30-per-stratum rule and the OTROS exemption.

### 2.4 `comandos/evaluar_ruta.py`, the report

`python -m boe_agent.comandos.evaluar_ruta` is the **eighteenth** entry point and the
**ninth** read-only one. It opens no connection, applies no migration and makes no request.
`AGENTS.md` adds it to the list of commands that apply no migration (`--completitud`, `conciliacion`, `cobertura`, `retrasos`, `buscar`, `metricas`, `cola estado`, `ficha`), and names it in its entry-point list.

It reads the two packaged files and prints two blocks, in this order:
1. `prueba (medida única de regex-v1): <n> convocatorias`, the held-out score;
2. `desarrollo (vista al escribir la regex; optimista): <n> convocatorias`.

Each block prints, per stratum, the matrix, precision and recall per class, and the
direct-award pair. Exit codes:
- **0**: printed;
- **2**: a file fails `cargar_*` validation, or `conjunto_evaluable` raises. The message
  names the file and the stratum.

### 2.5 The pinned score

A test holds the held-out confusion matrix per stratum for `VERSION == "regex-v1"`, copied
from the one scoring run. If a later change alters any cell, the suite fails until `VERSION`
changes. A new version cannot claim the held-out score: its test is the later one with other
months (DP5-9).

## 3. What P5 does not build

- Storing a class per convocatoria (the roadmap's 03 step 4), a migration, or the
  direct-award metric in `metricas`. That is a later unit, once the regex is known to be
  adequate (DP5-2).
- A pass mark. The roadmap defines none, and this design does not invent one (DP5-6).
- An Ollama classifier (P6). It is decided only after this score, and it is the owner's call.

## 4. The guards

- `clasificar` never returns a class outside `CLASES`, over every title in both files.
- `evaluar_ruta` connects to nothing. The test replaces `psycopg.connect` with a function that
  raises, and the command still exits 0.
- The held-out ids and the development ids are disjoint, by test.
- The held-out labels pass the same tests as the development labels:
  - `etiquetador` is the model;
  - each class is the class of the rule its `nota` cites;
  - the quotas are 54/60/60/0.

## 5. Done when — falsifiable

| # | Criterion | How it fails |
|---|---|---|
| C1 | `ruta_concesion_prueba.csv`: 174 rows, 54/60/60/0, all labelled, disjoint from the development ids | Drop a row, or reuse a development id: red |
| C2 | The held-out labels' commit precedes the first commit that adds `clasificador_ruta.py` | Checked with `git log` at the final review |
| C3 | Every held-out and development `nota` names a rule whose class equals the label | Change one label by hand: red |
| C4 | `clasificar` passes one invented-title test per rule, plus the traps: `Línea Directa de Innovación` → not `concesion_directa`; `Ayudas directas a la agricultura y la ganadería` → not `concesion_directa`; `CONVENIO … SUBVENCIÓN NOMINATIVA` → `convenio` | Remove the rule, or reorder the convenio rule after the direct rule: red |
| C5 | `evaluar` on a hand-built set whose matrix, precision and recall were computed by hand | Swap numerator and denominator: red |
| C6 | The held-out matrix for `regex-v1` is pinned | Alter a pattern without bumping `VERSION`: red |
| C7 | `evaluar_ruta` exits 0 with no DSN and a raising `psycopg.connect`; exits 2 on a malformed file | Add a connection: red |
| C8 | `AGENTS.md` says **eighteen entry points**; `NUMEROS` knows `eighteen` | Leave AGENTS at seventeen: red |
| C9 | The draw is reproducible: two runs on 5433, byte-identical | Recorded in `PROGRESS.md`, as P4 did |

## 6. Decisions

- **DP5-1** *(owner)*. Score on a **January held-out set** now, and on other months later,
  when the whole system is ready. The owner first chose to wait for more data, then chose
  January "to keep going in the implementation".
- **DP5-2** *(owner)*. Scope: **the classifier and its score**. No storage and no metric.
- **DP5-3** *(owner, from P4)*. Four classes; convenios stay separate.
- **DP5-4**. The regex is written by a subagent that never reads the held-out file. The
  controller labelled that file and has seen its titles; the regex's author has not.
- **DP5-5**. The regex is scored on the held-out set **once**, and the result is pinned
  (§2.5).
- **DP5-6**. No invented threshold. P5 reports the numbers, whether the error differs across
  strata, and a reading. Adequacy, and whether P6 is needed, is the owner's call.
- **DP5-7**. The regex author may read the guide. Deriving from the guide was a problem only
  while the regex would be scored on the titles the guide was written from. On unseen titles,
  the score measures how well a regex reproduces the labelling standard, and that is what
  this unit can measure.
- **DP5-8**. The held-out set is labelled with the same guide and protocol as P4.
- **DP5-9** *(owner)*. The real test, on months other than January 2025, comes later, when the
  whole system is ready.

**Supersedes** the dated note of 2026-09-24 in `IMPLEMENTATION-ORDER.md` §P5, which says "P5
waits for more data". Execution adds a dated note beneath it.

## 7. What this design cannot prove

- **That the labels are right.** They are one model's reading of a written guide, checked by
  a second instance of the same model. No person has checked them (§1.2).
- **Anything beyond January 2025.** The score describes one month's titles.
- **A tight score for ESTADO.** With n = 54, one error moves ESTADO precision by several
  points.
- **OTROS on the held-out set.** It has no rows there; its only score is the optimistic
  development one.
- **Anything about the 34.5 % / 7.8 % figures.** Those came from a different regex, over a
  different year's calls.

## 8. Provenance

Measured 2026-09-24:
- the population and the remainder: read-only `SELECT` on 5433 (`migracion` count 25 before
  and after);
- `08-measurements.md` §"Award route", read for its figures and its source (the regex is
  absent);
- the P4 draw script, the loader, and the entry-point test, read line by line.
