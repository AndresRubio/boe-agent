# P4 labelling guide: how the 200 award-route labels were assigned

> 2026-09-24. The owner delegated the labelling of `src/boe_agent/datos/ruta_concesion_etiquetas.csv`
> to Claude ("it is going to be your duty. Do it the best you can if you have doubts say it").
> This guide was written **before** any row was labelled *(corrected 2026-09-25: after reading
> the 200 titles, and before labelling any of them; `PROGRESS.md` §34 says so)*, and every label cites the rule that
> produced it. Classes and their meanings: [`postproceso/03-clasificacion.md`](postproceso/03-clasificacion.md).

## 0. What these labels are, and what they are not

- **The labeller is a model** (`etiquetador = claude-opus-5-5`), not a person with legal
  training. An evaluation against these labels measures the classifier's agreement **with
  this guide as applied by Claude**, not with an expert. A human spot-check of a random
  subset is what turns that into a statement about truth (§5).
- **The labeller is not independent of P5.** The same kind of model may later write the
  regex classifier. To limit leakage, labelling was done **without reading** any classifier,
  regex or pattern list from earlier measurements (`ingestion/08-measurements.md` was not
  opened), and from the **title alone**, which is what the classifier sees.
- **Title only.** No outside knowledge of a specific programme is used (for example, what
  one knows about how Kit Digital or MOVES III is actually awarded). General knowledge of
  Spanish grant **vocabulary** is used: what "nominativa", "bases reguladoras" or
  "concurrencia competitiva" mean. The label is what a careful reader can determine from
  the title; when the title does not say, the answer is `sin_determinar`.

## 1. Rules, in order; the first one that applies decides

| Rule | When | Class |
|---|---|---|
| **R1** | The title names the instrument as a *convenio* (`convenio`, `conveni`, `convenio de colaboración`, `Convenio Público`). | `convenio` |
| **R1+D** | As R1, and the title **also** says the grant is direct (`nominativa`, `concesión directa`, `excepcional`, `excluida de concurrencia`). | `convenio`, flagged |
| **R2** | Explicit direct award: `concesión directa`, `subvención directa`, `subvenciones directas`, `nominativa/-o/-ament`, `previstas nominativamente`, `excepcional`. **Not** a programme name (`Línea Directa de Innovación`) and **not** the EU farm term `pagos directos` / `ayudas directas a la agricultura` (R4). | `concesion_directa` |
| **R3** | Explicit competition: `concurrencia competitiva`, `concurso`, `premios`. | `concurrencia_competitiva` |
| **R4** | Open to every eligible applicant but explicitly **not** competitive: `concurrencia no competitiva`, or EU CAP direct payments (`pagos directos`, `ayudas directas a la agricultura y la ganadería`, the PEPAC young-farmer complementary payment). | `concurrencia_competitiva`, flagged |
| **R5** | An allocation whose amount a norm or a plenary agreement sets per recipient, with no call: allocations to municipal political groups, and the unconditioned funding of parties represented in a parliament. | `concesion_directa` |
| **R6** | The title names **one** recipient (an organisation, or one named facility, event or project) and has no competitive vocabulary. | `concesion_directa` |
| **R7** | The title announces an open call to an unnamed, plural class of applicants: `se convoca(n)`, `convocatoria`, `bases reguladoras`, `se abre la convocatoria`, `que las convoca`. | `concurrencia_competitiva` |
| **R8** | None of the above: a bare description ("Ayudas para …"), a financial instrument (ICO lines, guarantees, *reafianzamiento*), a reference to a norm with no procedure (a Real Decreto or a Real Decreto-ley), or a resolution that grants or denies. | `sin_determinar` |

Confidence is written next to the rule: `alta` (the title says it in so many words),
`media` (the rule's inference is normal but not stated), `baja` (the title's signals
conflict, or it is truncated).

## 2. Why each non-obvious rule is the way it is

- **R1 over R2.** [`03-clasificacion.md`](postproceso/03-clasificacion.md) makes `convenio` a class of its own "on
  purpose", because folding convenios into `concesion_directa` "would inflate the headline".
  So a title that is a convenio stays `convenio` even when it also says the grant is direct.
  Those rows are tagged `R1+D` so the owner can see them together.
- **R4 is a gap in the four classes.** A non-competitive open call does not bypass the
  call (anyone eligible may apply), so it is not `concesion_directa` as the spec defines it
  ("awarded directly, bypassing concurrence"). It is not competitive either. It goes to
  the nearest class, `concurrencia_competitiva`, tagged so it can be moved.
- **R5.** These allocations are neither called nor competed for. They are set per group by
  the body's own agreement or by law, which is a direct award in substance.
- **R6.** A competitive call needs more than one possible applicant, so a grant addressed to
  one named organisation is direct. When the title also says `convocatoria` (for example
  "CONVOCATORIA SUBVENCIÓN CLUB DEPORTIVO …"), the named recipient wins, with confidence
  `baja`.
- **R7 assumes the ordinary procedure.** Under the Ley General de Subvenciones, the ordinary
  procedure is competitive, and a call is its visible sign. Some open calls are in fact
  first-come or entitlement-based, and a title that does not say so cannot show it. R7 rows
  are therefore `media` unless the title says `concurrencia competitiva` (then R3).

## 3. Traps seen in the sample

- `Línea Directa de Innovación` (CDTI) is a product name, not a direct award: R8.
- `Ayudas directas a la agricultura y la ganadería` and `pagos directos` are EU CAP
  payments: R4.
- `Subvención directa a Residencia San Miguel- Don Miguel Revuelta` is an institution named
  after a person, not a natural-person recipient (see `HONORIFICOS_REVISADOS`): R2.

## 4. Second reading

After the first pass, a second model instance labelled the same 200 titles **blind** (the
guide and the titles, not the first pass). The agreement figure and every disagreement,
with how it was settled, are recorded in `PROGRESS.md` §34. Settling a disagreement
changes a label only when the guide, read again, supports the other reading. A genuine
ambiguity keeps `sin_determinar` or the lower confidence.

## 5. What the owner should check

1. Whether **R1+D** rows belong in `convenio` (the spec's rule) or in `concesion_directa`.
2. Whether **R4** rows (non-competitive open calls and CAP payments) should stay in
   `concurrencia_competitiva`, or whether the taxonomy needs a fifth class.
3. A random spot-check of about 30 rows (10 per main stratum), to measure agreement between
   a person and this guide.

> *Decided by the owner 2026-09-24: **the four classes stay** (no fifth class; R4 rows remain `concurrencia_competitiva`, flagged), and **convenios stay separate** (R1+D rows remain `convenio`). The headline's direct-award share therefore counts only what is not a convenio; convenios are reported beside it, never folded in.* *Item 3 stays open.* *Later the same day the owner accepted the labels as they stand ("rows are ok by now") **without** the spot-check; it is deferred, not done, so the labels remain unchecked by a person.*

> *Decided by the owner 2026-09-25 (`PROGRESS.md` §35): **R2's list does not change for the January labels.** Both January files keep their labels, so `regex-v1`'s one scoring run stays honest. Two phrases are recorded as **candidates for R2 in the next labelled set** (another month), where they would apply from the start: "línea de ayudas directas" (other than the CAP payments R4 names) and "subvenciones nominales". Item 3 becomes a sheet of 30 rows with the labels hidden, which the owner fills in when they choose.* *The same day the owner declined to fill it in and left the labels to Claude. Item 3 is not done, and a model's reading does not stand in for it.*

> *Decided by the owner 2026-09-28 (`PROGRESS.md` §38): **R2's list stays as it is for the February labelled set too.** The two candidates above are not added, so February is labelled by the same guide as January and the two months measure the same thing.*
