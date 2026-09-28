# Unit P5c — "`regex-v1` scored on February" Design, 2026-09-28

> **Status: built 2026-09-28** (`PROGRESS.md` §39).

P5 scored `regex-v1` once, on a January 2025 held-out set, and said the real test would be
on other months (DP5-9). February 2025 is now loaded (`PROGRESS.md` §38). P5c draws a fresh
February set, labels it blind with the same guide, and scores `regex-v1` on it once. The
result answers what the January score could not: whether the regex's errors, and their
unevenness across `nivel1`, hold in a month it was not written from. Whether that makes P6
necessary stays the owner's call.

**Asked for by the owner, 2026-09-28** ("go", after being told the method: a fresh February
draw, labelled with the unchanged guide before the regex's answers are seen, scored once).
The owner decided the same day that the guide's R2 list does not change (§38). The other
decisions below are the controller's, taken at the owner's delegation, and are marked so.

**Zero live requests.** Everything measured is read-only SQL on 5433 (2026-09-28).

## 1. What exists, measured

- `regex-v1` (`dominio/clasificador_ruta.py`), scored once on `datos/ruta_concesion_prueba.csv`
  (174 January calls): 159/174; `concesion_directa` precision 29/29, recall 29/43; ESTADO
  recall 3/9, LOCAL 24/31 (§35). A test pins that confusion matrix.
- The labelling guide, [`2026-09-24-p4-guia-de-etiquetado.md`](2026-09-24-p4-guia-de-etiquetado.md),
  rules R1–R8, unchanged since 2026-09-24 except dated notes.
- `tests/fixtures/muestrear_ruta_concesion.py`: the deterministic draw
  (`md5(id || ':' || semilla)` per stratum, read-only, the honorific guard), with a `--prueba`
  mode for P5.
- `comandos/evaluar_ruta.py` prints the January held-out block, then the development block.
  `comandos/metricas.py` prints the bracket and, beneath it, `regex-v1`'s January held-out
  error, computed at run time, guarded by `VERSION_DE_LA_PRUEBA`.

**The February population** (5433, 2026-09-28): calls with at least one current grant
(`valid_to IS NULL`) whose `fecha_concesion` is in February 2025, minus the 374 January
labelled ids (200 development + 174 held-out):

| `nivel1` | February calls | not labelled in January | of which with no January grant |
|---|---|---|---|
| ESTADO | 122 | **64** | 64 |
| AUTONOMICA | 679 | **645** | 584 |
| LOCAL | 1,414 | **1,409** | 1,363 |
| OTROS | 25 | **17** | 17 |

No call has more than one `nivel1` or more than one title among its current rows, so a call's
title and stratum are the same whichever month's rows are read.

## 2. What P5c builds

### 2.1 The draw

- `muestrear_ruta_concesion.py` gains a `--febrero` mode: seed **`p5c-febrero-2026-09-28`**,
  quotas **ESTADO 60 · AUTONOMICA 60 · LOCAL 60 · OTROS 17** (all of OTROS), excluding the ids
  of both January files, and restricted to calls with a current grant dated
  2025-02-01..2025-02-28. The P4 and P5 draws are unchanged: their queries receive no date
  window.
- Run twice on 5433; the two outputs must be byte-identical. Honorific hits are reviewed
  before committing, as in P4.
- The unlabelled draw is committed first, then the labels, so `git log` shows the draw was
  not chosen after seeing labels.
- File: **`src/boe_agent/datos/ruta_concesion_prueba_febrero.csv`**, the same seven columns as
  the January files.

### 2.2 Blind labelling *(controller)*

The controller has read `regex-v1` and has seen its February output for named calls (§38),
so it neither labels nor settles disagreements. The protocol:

1. **Pass A**, the label of record: a fresh Opus instance, working in a scratch directory
   outside the repository that holds only a copy of the guide and a three-column CSV
   (`id_convocatoria, nivel1, convocatoria`). It is told not to open any repository file and
   reports every file it read. `etiquetador = claude-opus-5-5`, `nota` =
   `R<n> · <confianza> · <motivo>`, as in January.
2. **Pass B**, the blind second reading: another fresh Opus instance, the same two inputs,
   never Pass A's output.
3. **Settling** (guide §4): a third fresh Opus instance receives the guide and, for each
   disagreement only, the title and both readings. It changes Pass A's label only when the
   guide, read again, supports the other reading; a genuine ambiguity keeps `sin_determinar`
   or the lower confidence.
4. The agreement figure, κ, and every disagreement with its settlement go into `PROGRESS.md`.

The guide is used as it stands (owner, 2026-09-28): R2's list does not grow.

### 2.3 Order

The labelled file is committed **before** anything scores February. Until that commit the
controller runs neither `clasificar` nor `evaluar_ruta` on the drawn titles. The branch's
`git log` is the evidence, and the final review checks it.

### 2.4 Loader

`ruta_concesion.cargar_prueba_febrero(*, ruta=None)` loads the file with the same validation
as `cargar_prueba`. `conjunto_evaluable` applies unchanged: OTROS (17 < 30) is scored and
printed as exempt.

### 2.5 The score

- `evaluar_ruta` prints three blocks: January held-out (`prueba de enero (primera medida de
  regex-v1)`), **February held-out (`prueba de febrero (segunda medida de regex-v1)`)**, then
  development. Exit codes unchanged; a February file that fails validation exits 2 and names
  the file.
- A test pins February's confusion matrix per stratum for `VERSION == "regex-v1"`, copied from
  the one scoring run, as the January test does.

### 2.6 `metricas` *(controller)*

Beneath the bracket, the held-out error is printed **once per month**, January then February,
each block naming its month and labeller, as today's January block does. The months are never
pooled into one figure: the two sets were drawn from different populations with different
quotas. Each block carries its own floor line ("`directa (título)` es un suelo …") only if its
own `concesion_directa` precision is `n/n` with `n > 0` over TODOS;
otherwise its line says the figure is not a floor in that month, with the precision pair. The
`VERSION_DE_LA_PRUEBA` guard covers both blocks.

*Corrected 2026-09-28 (Task 4 review): this said "`n/n` with `n > 0` in every stratum it measured". The code keeps P5b's rule, `n/n` with `n > 0` over TODOS. The two are **not equivalent in general**: they differ when a stratum has rows and precision `0/0`, which fails the original rule and passes TODOS (and `0/0` is precision unmeasured, not perfect). Neither month has such a stratum, so the output is the same today (final review, 2026-09-28).*

## 3. What P5c does not build

- **No change to the regex**, and no new `VERSION`. Whatever February shows is reported, not
  fixed; a `regex-v2` would need a third, unseen set.
- No pooled two-month score, no pass mark (DP5-6 stands), no P6.
- No migration, no entry point, no request.

## 4. Decisions

| # | decision | whose |
|---|---|---|
| DP5c-1 | February population = calls with a current grant dated in February, minus both January files | controller |
| DP5c-2 | quotas 60/60/60 + all 17 OTROS; seed `p5c-febrero-2026-09-28` | controller |
| DP5c-3 | three fresh Opus instances label, re-read and settle; the controller does none of it | controller |
| DP5c-4 | R2 unchanged | **owner**, 2026-09-28 |
| DP5c-5 | labels committed before any February scoring | controller, following P5 §2.1 |
| DP5c-6 | `metricas` prints each month's error separately, never pooled, each with its own floor line | controller |
| DP5c-7 | no regex change in this unit | controller, following DP5-5 |

## 5. What this design cannot prove

- **That the labels are right.** They are model readings of a written guide; no person has
  checked them (§34, §35).
- **More than two months.** February's titles are a second sample, not the year.
- **Independence from January.** 61 AUTONOMICA and 46 LOCAL calls in the population also had
  January grants; recurring programmes make the months related populations.
- **A tight ESTADO figure.** 60 of 64 calls; one error moves a recall or precision by several points.
