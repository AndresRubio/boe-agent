# Legal and ethics

Short, and non-negotiable. Getting this wrong turns a portfolio project into a liability.

---

## BOE reuse terms `primary`

Reuse of BOE data is governed by **the agency's own reuse conditions in its *aviso legal***:

`https://www.boe.es/informacion/aviso_legal/index.php#reutilizacion`

**Not** by a named open licence on the API page. The documentation states that **merely reusing the information constitutes acceptance of those conditions**.

Read them before publishing anything derived. Do not assume public-domain or CC-style freedoms.

> **To verify:** Spain's general public-sector information reuse law (Ley 37/2007, and the transposition of the EU Open Data Directive) sits behind these conditions. This research did not extract its specific terms — check before relying on any general reuse right.

---

## GDPR applies

BOE and procurement records contain **personal data about identifiable individuals** — names of officials, awardees, individuals in appointments, sanctions, grants.

The source being public does **not** exempt a derived product. Aggregating, indexing, embedding and re-publishing that data is processing, and it is exactly the kind of processing where "it was already public" is not a defence.

Practical minimums:
- Don't build features whose purpose is profiling named individuals
- Don't embed personal data you don't need for the retrieval task
- Be able to explain your lawful basis if asked

---

## ⛔ How to phrase findings — procurement `primary`

If the project ever produces risk indicators, the framing is prescribed by the methodology you'd be using.

The Open Contracting Partnership states it explicitly:

> **A red flag is a risk signal, not evidence of wrongdoing.**

And requires results to remain interpretable as one of **three outcomes**:

1. Not illicit at all
2. Not illicit, but suboptimal for value-for-money or competition
3. Illicit

### What this means in the interface, not the footnotes

- Describe the **pattern**, with parameters: *"three awards to the same supplier within 60 days, each 2% below the threshold"*
- **Link the source records** so anyone can check
- **Name the indicator** and its configuration
- **Make the false-positive rate visible**
- **Do not name individuals.** Do not assert intent. Do not use the word "fraud" about a specific case.

This framing belongs in the UI where a reader sees the flag — not buried in a methodology page nobody opens.

---

## A note on the access product

The in-scope product — making legislation answerable — carries a different but real risk: **stating the law incorrectly**.

Mitigations already agreed in the design:
- Every assertion cites article + ELI + consolidation version
- Refuse when retrieval is weak rather than guess
- Deterministic citation checks before any LLM judgement
- Never present output as legal advice

The `estados-consolidacion` auxiliary table gives ground truth for whether a provision is in force — use it, so the system doesn't answer about repealed law as if current.
