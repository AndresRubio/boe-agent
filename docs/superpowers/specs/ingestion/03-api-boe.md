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

**Sundays return 404 with an XML body even under `Accept: application/json`.** That is an expected absence, not a failure. Holidays publish normally (1 January returned 200), **but publishing is not the same as having a 5A**: 2025-01-01 returned a valid summary with sections `1`, `2A`, `2B`, `3` and no announcements section at all (measured 2026-09-16). A weekday 200 guarantees nothing to contract.

## Announcement XML

`<metadatos>` · `<analisis>` (coded `modalidad`, `tipo`, `procedimiento`, `materias_cpv`, structure the HTML does not have) · `<texto>` as `<dt>`/`<dd>` pairs of numbered EU-form fields.

## The summary's own shape is not a schema either — measured 2026-09-16

The summary has the same defect class as the section below, one layer up. Its
shape is as unstable as the announcement's field numbering, for the same reason:
a serialiser emits whatever the data happened to be that day.

The summary has two real artefacts, and neither shows up on a normal Wednesday.

1. **Collapse.** A node with several siblings is a list; a node with one is a
   bare object. Measured on `item`: 7 of 15 departments on 2025-03-12 and 6 of 14
   on 2025-06-11. Measured on `departamento`, `texto` and `item` at once on
   2025-08-15, a light day with a single 5A department: all three bare. A walk
   that guards with `isinstance(x, dict)` and skips what fails loses **15.2%** of
   a normal day in silence. Iterating a bare object yields its *keys*, which are
   strings, so the naive walk raises and only the careful-looking one loses data.
2. **Nesting.** A department hangs its items from `item` **or** from `texto`
   (`departamento → texto → item`). Both days the unit-7 design was built on
   carry zero `texto`; 2025-08-15 carries nothing else. `epigrafe` is a third
   level (96 instances over four days, twice nested under `texto`) and appears
   only in sections 1/2A/2B/3, never in 5A/5B/5C.

**The rule.** Normalise list-or-bare at *every* level: the collapse is a
property of the serialiser, so any node can show it. Enumerate the nesting shapes
you have measured and **raise on anything else**, naming the keys you did find.
The failure this rule stops raises nothing: `departamento.get("item")` returns
`None` for a shape you have not seen, and that department contributes zero,
without a word, to a count somebody publishes.

Figures and populations: `hechos-medidos.md`, BOE section. Full derivation:
`docs/superpowers/specs/2026-09-16-unidad-7-boe-design.md` §1.1 and §1.4.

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

> A number-based parser silently dropped **11.4%** of announcements, among them a **€4.9M award to CLECE SEGURIDAD S.A.**, and reported a single-bidder rate of 45% where the correct figure is 33.1%. It raised no error and logged nothing.

**Pair on the lot number, never on position.** Lot numbering is sparse and zero-padded (`12.01, 12.02, 12.03, 12.04, 12.05, 12.08, 12.11 …`), and the numeric suffix equals the lot number (`12.08` is Lote 08). Awardee and value lists happen to skip the same lots, so positional pairing works today, but a single omission on one side would silently attach an awardee to another lot's amount. Extract the lot number and join on it. Assert that counts match ([06](06-validation.md)).

## Time boundary

| Period | Scheme |
|---|---|
| 2018–present | numbered `N.N)`, `Adjudicatarios:` heading, current parser |
| 2015 and earlier | lettered: `1. Entidad adjudicadora`, `a) Organismo:`, **different parser** |

The break is LCSP 9/2017, in force March 2018. Pre-2018 is a different legal regime with different thresholds and procedure categories, so those records are not comparable even once parsed, and they are **out of scope**.

## Encoding

BOE HTML is latin-1 (the index page renders `ContrataciÃ³n` when read as UTF-8). BOE XML is UTF-8.
