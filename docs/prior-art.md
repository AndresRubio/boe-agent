# Prior art

What others already built, what they learned the hard way, and what they couldn't solve. Mostly procurement-side, but the methodology lessons generalise.

---

## Civio — `civio.es/contratacion/metodologia/` `primary`

A Spanish civic-tech organisation with a published methodology for a public-works contracting database. The most useful single document in this research, because it is an honest account of what broke.

### Their source selection

They **evaluated both candidate sources and chose the BOE over the Plataforma de Contratación del Estado**, on the grounds that the **BOE covers a wider range of administrations**.

Specifically they used BOE **section 5A** — *publicidad de las formalizaciones de los contratos*, the mandatory publicity of contract formalizations published after signature.

### Their ingestion path

Bulk-download years of BOE → filter to section 5A → **parse the XML version of each announcement rather than the HTML**.

The reason for XML is worth carrying: the XML exposes the **`Análisis` metadata block**, which is far easier to read from XML fields than by parsing an HTML table.

### What defeated them

| Problem | Outcome |
|---|---|
| **CPV codes** | Frequently absent; often not automatically resolvable to a contract category. Declared contract-type field frequently wrong or missing. Required automated **plus manual** cleaning rounds. |
| **UTE participation shares** | Impossible. Hacienda's registry is not public; their FOI request **and** appeal to the Consejo de Transparencia **both failed**. Fallback: report direct awards separately from UTE-participation awards. **77 UTEs** decomposed by hand. |
| **Lot structure** | No predictable structure — extracted manually. Data model duplicates each contract into one row per lot, so 8,058 contracts produce substantially more rows. Municipalities sometimes publish several distinct contracts in one announcement. |

### How they grounded their analysis

They explicitly used **named prior literature rather than ad-hoc indicators**:

- The **CNMC** guide and report on public procurement and competition
- The **European Commission's EU anti-corruption report** (which has a section devoted to public procurement)
- **Alejandro Ferrando Gamir**, *Mapping high-level corruption risks in Spanish public procurement*, produced at the **Corruption Research Center Budapest**

This is the pattern to copy: cite an established indicator taxonomy, don't invent one.

---

## Regulator and oversight findings

### OIRESCON — Informe Anual de Supervisión 2021 `primary`

Spain's own procurement supervision regulator, repeating a finding already made in IAS 2020:

- **No control or verification exists** over the information each contracting body publishes
- **Neither quantitative nor qualitative uniformity** in the open data published by PLACSP and the regional platforms
- Information is missing or hard to identify, with deficiencies concentrated in **contract-programming publicity** and the **contract execution phase**

The regulator is on record that the data is incomplete. That's unusually useful — it means you can state the limitation with an official citation rather than as an opinion.

### Transparencia Internacional España + Observatorio de Contratación Pública, July 2016 `primary`

Analysis of Spanish public institutions' compliance with the legal duty to publish contracts and tenders on PLACSP found **majority non-compliance**.

### Junta Consultiva de Contratación de Canarias — Recomendación 2/2020 `primary`

On `contratos menores`: a very widespread practice is publishing a **quarterly PDF or spreadsheet**; PDF is **not reusable** because it is unstructured; some spreadsheet formats are proprietary rather than open; the practice **may fail the LCSP's legal requirements** and prevents aggregation by awardee or across periods longer than a quarter.

An official body acknowledging the PDF problem — again, citable rather than merely observed.

### European Commission — COM(2016) 518 final `primary`

27 July 2016, p. 5. Identifies for Spain a **low rate of publication of contract notices** and **relatively high use of the negotiated procedure without prior publication** compared with other member states.

---

## What this means for a portfolio project

Two things worth internalising:

1. **Every hard problem here has already defeated a well-resourced team.** Reproducing Civio's cleaning work is not a failure; claiming to have solved UTE resolution would be a red flag to anyone who knows the domain.
2. **The honest framing is the differentiator.** Naming these limitations, with citations, is what separates a system from a demo.
