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

## Publication rule

Never a bare percentage:

```
concesión directa, ESTATAL:  34.5%  (±x, n=…, clasificador v1)
sin_determinar:              y%
```

Same discipline as quarantine rate, unattributed share and `sin_clasificar` — the uncertainty appears beside the number, not in a methodology page.

## Current status

The 34.5% / 21.6% / 7.8% figures in [../ingestion/08-measurements.md](../ingestion/08-measurements.md) come from a regex over 3,000 convocatorias with **no labelled set and no measured error**. They are indicative only and must not be published until step 1 above is done.
