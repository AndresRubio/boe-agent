# Unit P5b — "The award route, stored and served as a bracket". PROPOSAL, 2026-09-25, approved by the owner the same day

> **Approved 2026-09-25** (`PROGRESS.md` §35): the owner judged `regex-v1` adequate to build on (§5.1) and chose the bracket as the headline (§5.2). §5.4 is settled: the guide's R2 list stays as it is for January. §5.3 (storage) is settled in the design. The migration number is `0027`, after S6b's `0026`.

> **Status: proposal only.** Drafted while the owner was away (2026-09-25), under the standing
> instruction to keep working "with the implementation and more specs definitions". It has
> not been through a design session. The decisions in §5 are the owner's and are open. No
> plan and no code exist.

P5 measured `regex-v1` once (`PROGRESS.md` §35):
- **held-out agreement:** 159/174;
- **`concesion_directa`:** precision 29/29, recall 29/43, uneven across strata (ESTADO 3/9,
  LOCAL 24/31).

The roadmap's step 4 (*"Persist `ruta_concesion`, `metodo_clasificacion`,
`version_clasificador`"*) and the metric P7 prints as `no computable: ruta de concesión` are
still open. P5b is the proposal for both, **conditional on the owner judging `regex-v1`
adequate** (P5's open question 1). If P6 comes first, P5b waits for P6.

**Zero live requests were spent on this document.** The preview in §1 is `regex-v1` run
read-only over 5433 (2026-09-25).

## 1. What the metric would show today (preview; predictions, not truth)

`regex-v1` over the 1,135 January 2025 convocatorias with current grants. R5, the
political-group allocations, is split out of `concesion_directa`, as the independent
evaluation proposed (§35):

| nivel1 | calls | direct in title | of which R5 | convenio | competitive | sin_determinar |
|---|---|---|---|---|---|---|
| ESTADO | 114 | 9 | 1 | 0 | 62 | 43 |
| AUTONOMICA | 317 | 16 | 1 | 37 | 138 | 126 |
| LOCAL | 684 | 280 | 123 | 138 | 124 | 142 |
| OTROS | 20 | 0 | 0 | 1 | 18 | 1 |

By money (`ayuda_equivalente`, current grants), **`sin_determinar` holds most of it**:
- ESTADO: €170.3M of €294.1M (57.9 %), mostly ICO credit lines and guarantee programmes,
  whose route a title cannot show;
- LOCAL: €126.8M of €215.3M (58.9 %).

A single "direct-award share" would be a share of the minority of money the classifier can
read. That is the strongest argument for the bracket.

## 2. What P5b would build (my recommendation)

- **Storage.** The next free migration adds `ruta_convocatoria`: `(id_convocatoria, clase,
  regla, metodo, version, clasificado_en)`, with one current row per `(id_convocatoria,
  version)`. The classes come from `CLASES` through a CHECK. It is written by a new command
  that classifies every convocatoria with current grants. It classifies titles only and makes
  no request.
- **A metric view, `v_metrica_ruta`,** in P7's discipline:
  - `libro` first;
  - per `nivel1`, four columns side by side (**direct in title**, of which **R5**,
    **convenio**, **competitive**, **sin_determinar**), each as `convocatorias` and `euros`;
  - never one share;
  - the `v_cobertura` companions after it.
- **The measured error next to it, always.** `comandos/metricas.py` prints, under the
  bracket, `regex-v1`'s held-out recall and precision per stratum (from P5's pinned matrix),
  with n. It also says in words that the direct count is a **floor** (precision 29/29,
  recall 29/43) and that ESTADO's recall was 3/9.
- The `no computable: ruta de concesión` line goes away.

## 3. What P5b would not build

- a single "direct-award share";
- any statistical correction of the predicted counts for recall (n = 9 labelled ESTADO direct
  awards cannot support one);
- a ranking of convocantes by route;
- a new regex version: `regex-v2`, if wanted, is its own unit, tested on other months.

## 4. Risks

- **It prints numbers from a classifier the owner may still judge inadequate.** That is why
  P5b is conditional (§5.1).
- **The convenio column** inherits the owner's P4 decision (convenios separate). Under Ley
  38/2003 art. 28, as the controller reads it (not verified in the repository), many
  convenios channel nominative, direct grants. The bracket makes that visible instead of
  hiding it.
- **One month only.** The bracket describes January 2025 until the backfill.

## 5. Open decisions (the owner's)

1. **Build P5b on `regex-v1` now, or first decide P6** (a local model), or `regex-v2`.
2. **The headline framing:** the bracket (recommended), or one share. The evaluator's
   question 1 in §35.
3. **Storage:** a table keyed by `(id_convocatoria, version)` (recommended, so versions
   coexist), or a column on an existing table. There is no `convocatoria` table today.
4. **Should the guide's R2 list first gain "ayudas directas" and "nominales"** (P5's open
   question 3)? It would change the labels and the measured recall, not the regex.
