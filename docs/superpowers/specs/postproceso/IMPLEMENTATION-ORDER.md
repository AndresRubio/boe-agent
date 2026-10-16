# Implementation order — post-processing

Runs after the storage units. Each is independently testable.

> **State on 5433, 2026-10-16:** `0001`–`0033` are applied and frozen there (`tests/db/test_migraciones_congeladas.py`; `0032` and `0033` on 2026-10-16, PROGRESS §55). Every "unapplied" or "applied to no persistent database" below is as written on its date and annotated with the date it stopped being true.

### P1. Mapping tables
`tipo_entidad` prefix mapping; buyer -> `dominio_politica`. Published as data. **This item
previously said "curated `Q`/`V` exceptions" as if both prefixes were equally curable —
corrected 2026-09-13** (`../storage/00-decisions.md` decision 18, `../storage/03-entidades.md`
§Mapping): `Q` does resolve well via a curated list (25 distinct NIFs -> 95% of `Q`'s money,
measured on a 12-day sample); `V` does not — **420 distinct NIFs in 12 days, only 16
repeating**, with 71.1% of `V`'s money sitting in single-film companies that mint a new NIF
every time. A curated list for `V` would be stale before this unit shipped it. What to do
with `tipo_entidad` for `V` is an **open owner decision, `PLAN.md` D-1** — build `Q`'s
curation here, but do not build a `V` curation as if the same premise held for it without
that decision first. *(2026-10-16, E13: the open question, with its options (a)–(d), is unit
5's `_medido.md` D-1; the plan's D-1 only records that the curation premise is refuted. Both
are copied in [`../../notas-citadas/unidad-5-entidades/`](../../notas-citadas/unidad-5-entidades/).)*
**The buyer mapping's mechanism is no longer P1's — amended 2026-09-22.** Unit S7 built it
(`../storage/IMPLEMENTATION-ORDER.md` §S7, `PROGRESS.md` §21): the published CSV
`src/boe_agent/datos/dominio_politica.csv`, keyed on `<departamento codigo>` and **not** on
`nif_organo`, its codomain `finalidad`'s integer id, the explicit unknown `0`, and the
mapped-share quota that makes the unknown visible. What stays here is `tipo_entidad`, the
curated `Q` list, D-1 for `V` — **and filling the buyer mapping's rows**, which S7 shipped
with one of twelve observed departamentos mapped, by decision (design DS7-5). The owner may
fill them first; if he does not, they are P1's. S7 also created
`src/boe_agent/datos/`, so `03-entidades.md` §Mapping's *"there is no data directory
anywhere in this repository"* has stopped being true and `tipo_entidad`'s curated list has
a home waiting.

**Done when:** `Q2866001G` types as `sin_animo_lucro`; **the buyer mapping's rows are
filled or their absence is a recorded decision** — the clause that used to read *"an
unmapped buyer yields an explicit unknown, not a null that disappears"* is **already
satisfied and tested elsewhere**, by S7's C6 (`tests/db/test_organos.py`, `TestElDominioDesconocidoSeCuenta`; the Gherkin
scenario *el dominio desconocido se cuenta* was retired by Decision B on 2026-10-15, §51: a departamento with no CSV row gives
`dominio_politica = 0`, the row exists, and the share prints over `[órganos vigentes]`), so
P1 must not claim to build it; `V` has whatever treatment D-1 settles on, not a curated
list assumed by default.

**Built 2026-09-22** ([design](../2026-09-22-unidad-p1-tipo-entidad-design.md),
`PROGRESS.md` §24; migration `0016`, `dominio/tipo_entidad.py`, the two CSVs in
`src/boe_agent/datos/`). Status against the done-when:
- **`Q2866001G` types as `sin_animo_lucro`** — via the curated exception file, not a prefix
  row (the prefix file has no `Q` row on purpose); pinned by
  `tests/dominio/test_tipo_entidad.py` and the Gherkin feature
  `unidad-p1-el-tipo-sin-clasificar-se-cuenta.feature`.
- **The buyer mapping's rows were filled the same day** by the first real run
  (`PROGRESS.md` §23): seven departamentos seen, six rows, `5140` Hacienda unmapped on
  purpose, `con dominio 6/7`.
- **`V` is D-1, still open.** It maps to `sin_clasificar` by an explicit row whose `nota`
  says so; no `V` curation was built.
Spec: [01](01-derivadas.md)

### P2. Arithmetic derivations
`retraso_publicacion`, `es_ute`, `nombre_preferido`.
**Done when:** `retraso_publicacion` equals `fechaAlta` − `fechaConcesion` per record,
and the distribution is reported per award month with its truncation clearly marked.
**Not** "reproduces min 21 / max 221" — those figures were withdrawn 2026-09-12 as
unreproducible, and a sampled 2025 day reaches 416 days.

**Built 2026-09-23** ([design](../2026-09-23-unidad-p2-retraso-design.md), `PROGRESS.md`
§25; migration `0017`, `comandos/retrasos.py`). Status against the done-when:
- **`retraso_publicacion` equals `fechaAlta` − `fechaConcesion` per record** — by
  construction: a generated stored column on `concesion`, tested per current row, and an
  `INSERT` naming it is refused (`GeneratedAlways`).
- **The distribution is reported per award month with its truncation marked in the row** —
  `v_retraso_publicacion` carries `horizonte_dias` and `p90_censurado` beside the
  `percentile_disc` quantiles, and the reporter prints the horizon on the same line.
- **The withdrawn figures were not reproduced**, and none is replaced: January 2025's
  min 0 · p50 54 · p90 151 · max 616 (41,170 rows, horizon 591) is one month observed late,
  not a population fact. `es_ute` and `nombre_preferido` were already unit 5's.
Spec: [01](01-derivadas.md)

### P3. Full-text search
`spanish` FTS over descriptions, entity names (including every variant), body names. Normalised form indexed beside the raw for mojibake.
**Done when:** searching `CREU ROJA`, `CRUZ VERMELLA` and `CRUZ ROJA ESPAÃ‘OLA` all return `Q2866001G`.

**Built 2026-09-23** ([design](../2026-09-23-unidad-p3-busqueda-design.md), `PROGRESS.md`
§26; migration `0018`, `comandos/buscar.py`). `0018` is written and **unapplied on 5433** *(applied and frozen there on 2026-09-23)*.
Status against the done-when:
- **The three queries return `Q2866001G`** — `buscar_entidades('CREU ROJA')`,
  `('CRUZ VERMELLA')` and `('CRUZ ROJA ESPAÃ‘OLA')` each return exactly one row, `nif =
  'Q2866001G'`, over the Cruz Roja fixture (1,925 records, 133 spellings) projected by
  `entidades`; pinned by `tests/db/test_busqueda.py` and the Gherkin feature
  `unidad-p3-toda-grafia-encuentra-su-entidad.feature` (retired by Decision B on 2026-10-15, `PROGRESS.md`
  §51; `tests/db/test_busqueda.py` and `tests/comandos/test_buscar.py` carry it).
- **The criterion was strengthened in execution.** As designed, it did not catch dropping the
  `Ã‘` replacement: with both the index and the query broken the same way, the corrupted
  query still met the corrupted spelling. It now also requires **the corrupted query to
  return the same row and the same counts as the clean one** (`CRUZ ROJA ESPAÑOLA`), and a
  decoy entity, `FUNDACION CASA ROJA` (shares `ROJA`, not `CREU` or `CRUZ`), is seeded so
  that "exactly one row" can fail — with a single entity seeded it could not.
- **`ESPAÑOLACUENCA` cannot match, by construction**: it is one word in the source (a real
  spelling of the fixture, 32 records), search works on lexemes, and no normaliser splits it.
  The `ESPAÑOLA` count is therefore taken by whole-word regex, not by substring.
- **Mojibake is six families, not five**: the fixture holds `ESPA&XD1OLA` 14 times, and
  `normalizar_busqueda` handles it (`765c0f3`).
Spec: [02](02-busqueda.md)

> *2026-09-24, unit P3b ([design](../2026-09-24-unidad-p3b-adjudicatarios-design.md),
> `PROGRESS.md` §32): the index `contrato_busqueda_idx`, left without a function by `0018`,
> is served by `buscar_adjudicatarios` in `0024` — a fifth corpus. Masked or NIF-less
> awardees come back one row per contract and never get a dossier.*

### P4. Labelled evaluation set — **built 2026-09-23 as scaffold**
~200 convocatorias hand-labelled, stratified by `nivel1`.
**Done when:** the set exists, is version-controlled, and per-stratum counts are balanced enough to measure a difference.
Spec: [03](03-clasificacion.md)

*Status 2026-09-23:* exists and is version-controlled — **yes**
(`src/boe_agent/datos/ruta_concesion_etiquetas.csv`, 200 rows); per-stratum counts balanced —
**60 / 60 / 60** ESTADO / AUTONOMICA / LOCAL, OTROS **20 = all** of that stratum;
**labels: 0 of 200 — the owner's.** P5 is blocked on them.

*2026-09-24:* **200 of 200 labelled by Claude**, delegated by the owner, following a written guide ([`../2026-09-24-p4-guia-de-etiquetado.md`](../2026-09-24-p4-guia-de-etiquetado.md)). A blind second reading agreed 199/200. `PROGRESS.md` §34.

### P5. Award-route classifier v1 — **built 2026-09-25**
*Blocked 2026-09-23 on P4's labels (0 of 200).* *Unblocked 2026-09-24 (§34): the regex must not be derived from the labelling guide, or it must be scored on a fresh draw labelled by that guide.*

*Decided by the owner 2026-09-24: **P5 waits for more data.** The 200 P4 labels become the development set. The test set is a fresh draw from months other than January 2025, labelled with the P4 guide **before any regex is written**, and the regex is scored on it once. So P5 waits on the 2025 BDNS backfill, which is the owner's to launch. Two facts behind the decision: the regex behind the indicative 34.5 % / 7.8 % is not in the repository (only its results, over 2026 convocatorias), so there is nothing to score; and January 2025 has only 54 unlabelled ESTADO convocatorias and no OTROS left (read-only on 5433: 1,135 convocatorias with current grants, 684 LOCAL · 317 AUTONOMICA · 114 ESTADO · 20 OTROS).*
Regex, scored against P4. Precision and recall per class **and per stratum**.
**Done when:** the error rate is measured. If it differs materially across strata, the 34.5%/7.8% finding is not publishable as-is.
Spec: [03](03-clasificacion.md)

*Built 2026-09-25 (`PROGRESS.md` §35; supersedes the note above that P5 "waits for more data": the owner chose to continue with a January held-out set, DP5-1). **Done when — met:** the error rate is measured. Held-out, `regex-v1`: 159/174; `concesion_directa` precision 29/29, recall 29/43, and the recall **differs across strata** (ESTADO 3/9, AUTONOMICA 2/3, LOCAL 24/31). The 34.5 %/7.8 % figures stay unpublishable regardless: they come from an unscored regex (`03-clasificacion.md` step 1), so there is nothing here that certifies them. Whether the stratum difference measured here is "material", and whether P6 is needed, is the owner's call. The real test on other months comes later (DP5-9).*

*Decided by the owner 2026-09-25 (`PROGRESS.md` §35): **`regex-v1` is adequate to build on.** Its direct count is served as a floor, with the measured error beside it, in a bracket of the four routes and never as a single share. That is unit P5b ([proposal](../2026-09-25-unidad-p5b-ruta-en-horquilla-propuesta.md)), which completes step 4 of [03](03-clasificacion.md). P6 waits until there is more than one month of data.*

*Built 2026-09-25 as unit P5b (`PROGRESS.md` §37): step 4 of [03](03-clasificacion.md) is done — `ruta_convocatoria` stores the route per version, and `v_metrica_ruta` serves the bracket; `0027` unapplied on 5433* *(applied and frozen there on 2026-09-25)*.

*2026-09-28 (unit P5c, `PROGRESS.md` §39): the test on another month (DP5-9) is done. `regex-v1`, unchanged, scored once on a fresh February 2025 draw of 197 labelled blind: 174/197; `concesion_directa` precision 53/53, recall 53/76, by stratum ESTADO 10/13, AUTONOMICA 15/19, LOCAL 25/41. The lowest stratum is LOCAL, where in January it was ESTADO, but at these n neither February's stratum differences nor either stratum's change between the months can be told from chance. The direct count stays a floor in both months. Whether P6 is needed is still the owner's call.*

### P6. Ollama classifier — only if P5 is inadequate
Evaluated on the same labels. Skipped entirely if the regex suffices.
Spec: [03](03-clasificacion.md)

### P7. Metric views — **built 2026-09-23**
Concentration, timing, composition, contracts, data-quality. Every metric view exposes its own coverage numbers.
**Done when:** no metric can be rendered without joining `v_cobertura` for its `libro` —
every metric's quarantine, unattributed and unclassified companions come from **that view and
no other query**.
Spec: [04](04-metricas.md)

**Status 2026-09-23 — met, structurally.** Migration `0019` (unapplied on 5433; *applied and frozen there on 2026-09-23*) and
`comandos/metricas.py`; `PROGRESS.md` §27. The enforcement is not a convention: every metric
view carries the `v_metrica_` prefix and a leading `libro` column; a schema test enumerates
the prefix and requires `libro` first and `v_cobertura` companions for every libro served; a
text test asserts `0019` contains no coverage predicate; and the reporter prints
`compañeras [libro]:` with `v_cobertura`'s rows after every metric, from the same loop step.
**P7 defined no coverage figure** (the text test).

> *This said "no metric can be rendered without its quarantine / unattributed / unclassified
> companions" until 2026-09-22, when storage §S8 built the companions
> (`migraciones/0014_vistas.sql`, `PROGRESS.md` §22). P7 no longer owns both halves: S8
> publishes the two row-grain populations a metric is computed over (`v_concesion_rollup`,
> `v_adjudicacion`) and the companions as `numerador/denominador/poblacion` rows
> (`v_cobertura`). **P7 keeps every metric and the enforcement** — concentration, top-1/top-3,
> HHI, funder dependency, repeat pairs, `retraso_publicacion`, month-end concentration,
> procedure mix — and it may **not define a coverage figure of its own**. A second definition
> of "unattributed share", differing from `v_cobertura`'s by a predicate, is precisely the
> defect S8 exists to prevent; if a metric needs a companion that does not exist yet, the
> answer is a `v_cobertura` branch in a later migration, not a bespoke count in the metric
> view. Note that `v_cobertura` publishes **no percentage**, so a metric view computes its own
> ratio from the pair and carries the population name with it.*

> *2026-09-22, P1: `migraciones/0016_tipo_entidad.sql` added three `v_cobertura` rows —
> `beneficiario sin tipo de entidad`, `dinero de beneficiario sin tipo` and its companion
> `beneficiario sin fila en entidad` — by `CREATE OR REPLACE VIEW`, `0014` untouched. That
> is the "later migration" route above. P7 may compute a ratio from these pairs and still
> may not define a fourth.*
>
> *2026-09-23, P7 built: it computes ratios from those pairs in the reporter and defines no
> fourth — `0019` adds no `v_cobertura` row and no coverage predicate.*
>
> *2026-09-24, unit P7b ([design](../2026-09-24-unidad-p7b-nif-adjudicatario-design.md)): the
> awardee identity in the two BOE metric views is `upper(nif_adjudicatario)`, as in F1 and
> P3b; `0025`.*
>
> *2026-09-25, unit S6b ([design](../2026-09-25-unidad-s6b-procedimiento-propuesta.md)): an eighth metric view, `v_metrica_procedimiento`, replaces the `no computable: mezcla de procedimientos` line; `0026`.*

---

P1-P3 complete the queryable store. P4-P5 are what make the award-route finding publishable; skipping them means the most interesting grants number stays unusable. P6 may never be needed.
