# BOE request contract

No auth. Two calls, chained.

```
# 1. discovery
GET https://www.boe.es/datosabiertos/api/boe/sumario/20250911   Accept: application/json
    -> data.sumario.diario[0].seccion[] -> codigo == "5A" -> identificador "BOE-B-*"

# 2. one fetch per announcement
GET https://www.boe.es/diario_boe/xml.php?id=BOE-B-2026-29375   -> XML
```

**Unavoidably N+1.** The summary carries identifiers and `url_xml` links but not award data, so it is 1 summary + ~49 announcement fetches per publication day.

**Sundays return 404 with an XML body even under `Accept: application/json`** — expected absence, not failure. Holidays publish normally (1 January returned 200).

## Announcement XML

`<metadatos>` · `<analisis>` (coded `modalidad`, `tipo`, `procedimiento`, `materias_cpv` — structure that does **not** exist in the HTML) · `<texto>` as `<dt>`/`<dd>` pairs of numbered EU-form fields.

## Field numbers are not a schema

Two template families coexist **inside the same modalidad**:

| Template | Awardee | Value | Offers | Sampled |
|---|---|---|---|---|
| A | `12.x` | `13.x` | `11.x` | 156/176 |
| B | `5.x` | `6.x` | `4.x` | 20/176 |

Both gain a level when lots exist (`12.1.1` vs `12.1`). *Licitación* announcements renumber entirely against *formalización*.

### The parsing rule

**Anchor on the block heading label, then inherit its numeric root for children.**

The heading `Adjudicatarios:` was present in **176/176** announcements while the numeric root varied (12 -> 156, 5 -> 20). Label-anchored extraction recovered 100%.

> A number-based parser silently dropped **11.4%** of announcements — including a **€4.9M award to CLECE SEGURIDAD S.A.** — and reported a single-bidder rate of 45% where the correct figure is 33.1%. It raised no error and logged nothing.

**Pair on the lot number, never on position.** Lot numbering is sparse and zero-padded — `12.01, 12.02, 12.03, 12.04, 12.05, 12.08, 12.11 …` — and the numeric suffix equals the lot number (`12.08` is Lote 08). Awardee and value lists happen to skip the same lots, so positional pairing works today, but a single omission on one side would silently attach an awardee to another lot's amount. Extract the lot number and join on it. Assert that counts match ([06](06-validation.md)).

## Time boundary

| Period | Scheme |
|---|---|
| 2018–present | numbered `N.N)`, `Adjudicatarios:` heading — current parser |
| 2015 and earlier | lettered: `1. Entidad adjudicadora`, `a) Organismo:` — **different parser** |

The break is LCSP 9/2017, in force March 2018. Pre-2018 is a different legal regime with different thresholds and procedure categories, so those records are not comparable even once parsed. **Out of scope.**

## Encoding

BOE HTML is latin-1 (the index page renders `ContrataciÃ³n` when read as UTF-8). BOE XML is UTF-8.
