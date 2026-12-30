# How the award-route labels were assigned

The award-route classifier is scored against 571 labelled call titles in `src/boe_agent/data/award_route_*.csv`. A language model assigned every label with this guide, reading the title alone. The guide says what each label means and lets a person check them with [label-review-sheet.csv](label-review-sheet.csv): 30 titles with the labels hidden, still to be filled in.

The first rule that applies decides.

| Rule | When | Class |
|---|---|---|
| R1 | The title names a *convenio* (an agreement): `convenio`, `conveni` | `agreement` |
| R1+D | R1, and the title also says the grant is direct | `agreement`, flagged |
| R2 | It states a direct award: `concesión directa`, `subvención directa`, `nominativa`, `previstas nominativamente`, `excepcional` | `direct_award` |
| R3 | It states competition: `concurrencia competitiva`, `concurso`, `premios` | `competitive` |
| R4 | Open to every eligible applicant and expressly not competitive: `concurrencia no competitiva`, or the farm payments of the EU's common agricultural policy | `competitive`, flagged |
| R5 | A sum that a law or a council agreement sets for each recipient, with no call, such as payments to political groups | `direct_award` |
| R6 | It names one recipient, facility or event, with no competitive words | `direct_award` |
| R7 | It announces an open call to a class of applicants: `se convoca`, `convocatoria`, `bases reguladoras` | `competitive` |
| R8 | None of these: a bare description, a financial instrument, a reference to a law | `undetermined` |

Each label also carries a confidence: high when the title says it in so many words, medium when the inference is normal, low when the signals conflict or the title is cut off.

## Decisions

An agreement stays apart from a direct award even when the title says both. Folding them together would inflate the share of direct awards, so reports show agreements next to it.

There is no fifth class for open calls without competition. They do not skip the call, so they are not direct awards, and the flag lets anyone move them.

R2 does not include `línea de ayudas directas` or `subvenciones nominales`. They were found after the first labels were written, and adding them for later months would make the months measure different things.

A product name does not count as a rule word: `Línea Directa de Innovación` is a programme, so R8 applies.
