# Award route classification

The only genuinely uncertain derived value in the project.

## Why it has to be inferred

**BDNS does not code the award procedure.** Differential-tested against the 2025 convocatorias baseline of 70,210:

```
tipoConvocatoria=1        -> 70,210   (unfiltered)
procedimiento=1           -> 70,210
procedimientoConcesion=1  -> 70,210
tipoProcedimiento=1       -> 70,210
concesionDirecta=true     -> 70,210
formaConcesion=1          -> 70,210
ZZZbogus=1     (control)  -> 70,210
tipoAdministracion=C      ->  2,022   <- proves the test is valid
```

No reference endpoint exists (`tiposconvocatoria`, `procedimientos`, `formasconcesion`, `tiposprocedimiento` all error).

So the route comes from the 116-character `descripcion`, and nowhere else.

## Classes

| Class | Meaning |
|---|---|
| `concurrencia_competitiva` | open competitive call |
| `concesion_directa` | awarded directly, bypassing concurrence |
| `convenio` | collaboration agreement — a **distinct legal instrument**, not a direct award |
| `sin_determinar` | text insufficient |

`convenio` is separate on purpose. An early regex pass put 19.7% of calls there, and folding them into `concesion_directa` would inflate the headline.

## Why this needs an evaluation set rather than a good regex

The finding at stake is **ESTADO 34.5% vs LOCAL 7.8%** — a 4.4x difference in the rate of bypassing competition.

That claim is a *difference across `nivel1`*. If the classifier's error rate also differs across `nivel1` — entirely plausible, since state and local bodies write their call titles differently — then the finding is an artifact of the classifier, not of Spanish administration. A single overall accuracy figure would not detect this.

Hence: **stratified labelling, per-stratum error rates.**

## Procedure

1. **Label ~200 convocatorias by hand, stratified by `nivel1`** (ESTATAL / AUTONOMICA / LOCAL)
2. Run the regex; report **precision and recall per class and per stratum**
3. Only if the regex is inadequate, evaluate Ollama **on the same labels**. A model that does not beat the regex adds cost and non-determinism for nothing
4. Persist `ruta_concesion`, `metodo_clasificacion`, `version_clasificador`

The labelled set is the deliverable. Without it there is no error bar, no way to tell whether a model helps, and no defence of the headline number.

### Built 2026-09-23 (unit P4, scaffold — labels are the owner's)

Design: [`../2026-09-23-unidad-p4-etiquetas-design.md`](../2026-09-23-unidad-p4-etiquetas-design.md).

- **Four strata, not three.** Step 1 above said *"ESTATAL / AUTONOMICA / LOCAL"* (kept as
  written until 2026-09-23); the store's `nivel1` values are `ESTADO`, `AUTONOMICA`,
  `LOCAL` and `OTROS`.
- **The population.** The store holds **1,132** distinct `id_convocatoria` for January 2025
  (one title each, none NULL): LOCAL **682**, AUTONOMICA **316**, ESTADO **114**, OTROS **20**.
  A convocatoria has no table; it is the `(id_convocatoria, convocatoria)` pair on current grants.
- **The draw.** `tests/fixtures/muestrear_ruta_concesion.py`, a read-only capture script
  (not an entry point), orders each stratum by `md5(id_convocatoria::text || ':' || semilla)`
  with seed `p4-2026-09-23` and takes **60 ESTADO, 60 AUTONOMICA, 60 LOCAL and all 20 OTROS**
  — 200 rows. Deterministic: two runs on 5433 gave byte-identical files.
- **The file.** `src/boe_agent/datos/ruta_concesion_etiquetas.csv`, columns
  `id_convocatoria,nivel1,convocatoria,ruta_concesion,etiquetador,fecha_etiqueta,nota`,
  shipped with **200 rows and 0 labels**. The loader is `boe_agent.dominio.ruta_concesion`
  (`CLASES`, `cargar_etiquetas`, `balance`, `conjunto_evaluable`).
- **The owner's labelling procedure.**
  1. Open the CSV (any spreadsheet or editor that keeps UTF-8 and CSV quoting).
  2. For each row, set `ruta_concesion` to exactly one of `concurrencia_competitiva`,
     `concesion_directa`, `convenio`, `sin_determinar`; `etiquetador` to a name;
     `fecha_etiqueta` to the ISO date `YYYY-MM-DD`; `nota` optionally, free text.
  3. **Never edit** `id_convocatoria`, `nivel1` or `convocatoria`.
  4. A redraw is **a new seed and a new file**, never an edit of labelled rows.
  5. The loader refuses a label without `etiquetador` or `fecha_etiqueta` (and those
     without a label), a class outside the four, and a date that is not exactly
     `YYYY-MM-DD`; `conjunto_evaluable` refuses to serve an evaluation while any stratum has
     fewer than **30 labels** (`ConjuntoSinEtiquetar`, naming the strata). OTROS is exempt
     (DP4-4): it has only 20 rows, and the exemption is printed, not hidden.
- **The honorific guard.** A nominative call can name a person in its title. The draw flags
  titles matching `D.`/`Dña.` (with the dot) or `Don`/`Doña` as words in any case; the
  shipped file flags exactly two, both reviewed and kept — `188607` (`R.D.`, a Real Decreto)
  and `1024482` (an institution named after a person) — pinned in
  `tests/fixtures/test_poblaciones.py::HONORIFICOS_REVISADOS`, so a newly flagged title fails
  the suite until someone reviews it.
- **What P5 will do.** Run the regex over `conjunto_evaluable(cargar_etiquetas())` and report
  precision and recall **per class and per stratum**, the classes imported from `CLASES`.

## Publication rule

Never a bare percentage:

```
concesión directa, ESTATAL:  34.5%  (±x, n=…, clasificador v1)
sin_determinar:              y%
```

Same discipline as quarantine rate, unattributed share and `sin_clasificar` — the uncertainty appears beside the number, not in a methodology page.

## Current status

*2026-09-23:* the labelled set exists (unit P4) with **0 of 200 labels**; nothing on the award route is publishable yet.

*2026-09-24:* **200 of 200 labelled, by Claude, at the owner's delegation**, not by a person. The labels follow [`../2026-09-24-p4-guia-de-etiquetado.md`](../2026-09-24-p4-guia-de-etiquetado.md) (rules R1–R8 in precedence order). A blind second reading agreed on 199/200 (κ 0.993), which shows the guide is unambiguous, not that the labels are right. Because the guide was written from these titles, P5's classifier must not be derived from it, or must be scored on a fresh draw. `PROGRESS.md` §34 has the per-stratum counts. Still nothing on the award route is publishable. *The owner decided the same day: four classes, no fifth; convenios stay a class of their own, even when the title also says the grant is direct.*

*2026-09-25 (unit P5): `regex-v1` scored once on a January held-out set of 174 labelled before the regex existed: agreement 159/174; `concesion_directa` precision 29/29 but recall 29/43, and uneven across strata (ESTADO 3/9, AUTONOMICA 2/3, LOCAL 24/31). Steps 1 and 2 of the procedure above are done for January; step 3 (Ollama) waits on the owner's judgement of adequacy; step 4 (persisting the route) is not built. `PROGRESS.md` §35.*

*2026-09-25 (unit P5b): step 4 is built. `ruta_convocatoria` holds `clase`, `regla`, `metodo`, `version` and `clasificado_en` per `(id_convocatoria, version)` — the roadmap's `ruta_concesion`, `metodo_clasificacion` and `version_clasificador` under those names. `metricas` prints the four routes per stratum with `regex-v1`'s held-out error beneath, never one share. The publication rule above holds: no bare percentage. `PROGRESS.md` §37.*

*2026-09-28 (unit P5c): step 2 is done for a second month. `regex-v1`, unchanged, scored once on a fresh February draw of 197 labelled blind with the same guide: 174/197; `concesion_directa` precision 53/53, recall 53/76 (ESTADO 10/13, AUTONOMICA 15/19, LOCAL 25/41). Every error is a missed direct award: 16 R6 named recipients, 5 R2 abbreviations ("Subv Nom"), 1 R5 allocation to a political group, and one regex bug ("sense conveni" read as `convenio`). Step 3 still waits on the owner. `PROGRESS.md` §39.*

The 34.5% / 21.6% / 7.8% figures in [../ingestion/08-measurements.md](../ingestion/08-measurements.md) come from a regex over 3,000 convocatorias with **no labelled set and no measured error**. They are indicative only and must not be published until step 1 above is done.
