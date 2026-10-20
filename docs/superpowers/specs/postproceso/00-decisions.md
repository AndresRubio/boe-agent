# Post-processing decisions (step 4)

| # | Decision |
|---|---|
| 19 | **No embeddings in v1.** Postgres full-text search (`spanish`) over short text, plus structured filters. |
| 20 | **Award route: labelled set first, regex second, model only if measured to be needed.** Stored with method and version; published with error bars. |

## 19 - no vector layer

Step 4 originally called for "semantic and bm search in some hybrid search". The corpus does not support the semantic half.

| Source | Text per unit | Verdict |
|---|---|---|
| BDNS `descripcion` | 116 chars median, p90 233, **hard-truncated at 255** | a title |
| BOE 5A `<texto>` | ~2,900 chars | `<dt>/<dd>` form fields, already columnised |
| BOE-A via `urlBR` | ~150,000 chars | real prose, but **10 distinct docs at 9.7% coverage** |

Across 6,000 concesiones spanning 12 days of 2025, `urlBR` resolved to a BOE id in only **9.7%** of records and yielded **10 distinct dispositions**, two of which accounted for 505 of 582 references. That is too few to count as a corpus.

Embedding 116-character truncated titles costs real money and adds close to nothing over stemmed lexical matching on the same strings: this text is template-generated, so two titles meaning the same thing almost always share words.

> An earlier claim in this project that there were "~57k prose documents" was wrong. It was asserted before the text was measured.

Ollama's role therefore reduces to two bounded jobs: the award-route classifier (only if decision 20 calls for it) and NL -> SQL for the chat step.

> *Built 2026-09-23 (unit P3, `IMPLEMENTATION-ORDER.md` §P3, `PROGRESS.md` §26): **full-text
> search only.** `migraciones/0018_busqueda.sql` gives `spanish` FTS over names and
> descriptions through one `IMMUTABLE` normaliser and six expression GIN indexes, with no
> extension and no vector layer; `0018` is written and unapplied on 5433 *(applied and frozen there on 2026-09-23)*. **Fuzzy matching is
> not part of it.** `pg_trgm` (and `unaccent`, `fuzzystrmatch`) are available on the dev
> server and not installed; adding trigram similarity needs `CREATE EXTENSION`, which needs
> privileges this project does not assume, so it would be an **owner decision**, not a
> unit's. There is no relevance corpus either, so no ranking beyond a deterministic order.*

## 20 - award route classification

**BDNS does not code the award procedure.** Six candidate filter parameters (`tipoConvocatoria`, `procedimiento`, `procedimientoConcesion`, `tipoProcedimiento`, `concesionDirecta`, `formaConcesion`) all return the unfiltered 70,210 baseline, identical to a `ZZZbogus` control. No reference endpoint exists. A differential test verified this, with `tipoAdministracion=C` returning 2,022 to prove the test valid.

So the route must be derived from the 116-char `descripcion`. It is the **only genuinely uncertain classification in the project**; everything else arrives coded.

It matters because it produced the strongest grants finding: **ESTADO 34.5% direct awards vs LOCAL 7.8%**, a 4.4x difference. That figure currently comes from a regex with unmeasured precision, and it varies by exactly the dimension used to slice it. That is how spurious findings are manufactured.

### Procedure

1. **Hand-label ~200 convocatorias, stratified by `nivel1`**: the claim is a difference across that dimension, and an error rate differing between strata would fabricate the result
2. Run the regex against the labels; report **precision and recall per class**
3. Consider Ollama **only then**, evaluated on the same labels. If the regex is adequate, a model adds cost and non-determinism for nothing
4. Store `metodo_clasificacion` and `version_clasificador` alongside the result, so a re-run can be compared with the old result and never silently overwrites it

The labelled set is the deliverable, not the classifier.

### Classes

`concurrencia_competitiva` · `concesion_directa` · `convenio` · `sin_determinar`

`convenio` is separate because it is a distinct legal instrument, not a direct award. An earlier regex pass bucketed 19.7% of calls there.

### Publication rule

Never a bare percentage. Always `34.5% (±x, n=…, clasificador v1)`, with `sin_determinar` counted separately, the same treatment quarantine rate, unattributed share and `sin_clasificar` get.
