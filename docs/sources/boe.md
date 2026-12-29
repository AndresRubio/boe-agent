# The BOE source

BOE (Boletín Oficial del Estado) is Spain's official gazette. Section 5A holds public procurement notices, and it is the only source of the contracts ledger. In a sample of 438 notices, 436 came from state-level bodies, so this ledger covers central government and says little about regions and town councils.

## Two documents

| Document | Address | Format |
|---|---|---|
| Daily summary | `https://www.boe.es/datosabiertos/api/boe/sumario/YYYYMMDD` | JSON |
| Notice | `https://www.boe.es/diario_boe/xml.php?id=BOE-B-YYYY-N` | XML, UTF-8 |

A day costs one request for the summary and one per notice, about 49 notices on a normal day. The gazette's HTML pages are not used: they are latin-1 and lack the coded analysis block.

`src/boe_agent/sources/boe.py` reads the summary, `src/boe_agent/commands/fetch_boe.py` collects a day, and `src/boe_agent/parsing/notices.py` turns a stored notice into contracts.

## The summary

The path is `data.sumario.diario[].seccion[]`. The section with code `5A` lists departments, and each holds its items directly or under `texto`. An item's `identificador` is the notice number.

The service writes a list with a single element as a bare object, at every level. A reader that expects lists loses 15.2% of a normal day without any error. The code accepts both forms and rejects any other.

| What arrives | Meaning |
|---|---|
| 404 on a Sunday | No edition that day. The request is always sent, since an extraordinary Sunday edition can exist |
| 404 on any other day | An anomaly, reported as a failure |
| A summary without section 5A | A real day with zero notices. 1 January 2025 is one |
| Section 5A present and empty, or an item without identifier | An error: the shape is unknown |

Notice identifiers must come from the section. Section 5B uses the same `BOE-B` prefix, so searching the summary for that pattern finds 104 identifiers on a day with 46 procurement notices.

A missing notice can also arrive as well-formed XML with status 200 and a 404 written inside. The root element must be `<documento>`.

## Which notices are contracts

The `modalidad` field says what a notice announces. Over the 25,894 notices stored on 2026-11-16:

| Modality | Notices | Treatment |
|---|---|---|
| `Formalización contrato` (contract signed) | 17,968 | Parsed into contracts |
| `Licitación` (call for tenders) | 7,308 | States no award. Any contract or quarantine row stored earlier for the same notice is closed |
| `Otros` | 609 | Skipped |
| `Adjudicación` (award before signature) | 5 | Skipped |
| Empty | 4 | Skipped |

## Reading a notice

The body is a list of headings and values (`dt` and `dd`). Numbering differs between templates: the awardee is field 12 in most notices and field 5 in others (156 and 20 of 176 sampled). A parser tied to the numbers lost 11.4% of that sample, one contract of 4.9 million euros included. The parser finds the headings `Adjudicatarios`, `Valor de las ofertas` and `Poder adjudicador` (contracting authority) by their text.

Inside a block, the number still tells who belongs to what. With `12` as the root, `12.1)` is a contract without lots and `12.1.1)` is a contract inside lot 1. The awardee and the amount are paired by those segments and never by their position in the list.

The rules for money are:

- Only the offer marked as selected counts. The highest and lowest offers are not stored.
- A contract takes its own amount. It takes the amount of its lot only when no contract in the lot has one.
- The text must match the whole Spanish format, such as `1.234,56 euros`. An amount that cannot be read sends the notice to quarantine.
- `0,00` is stored as published. Framework agreements and concessions are often announced that way. A negative amount is refused.

Some notices have no lots and list several companies under headings such as `Contrato <id>`. Companies that repeat the same identifier share one contract, so they are stored under one lot number, the lowest of the group. An empty identifier never groups anything.

When several companies share one lot amount, each has a row and the amount is repeated on each. Adding rows would count that money more than once. The view that counts it once is described in [coverage and metrics](../coverage-and-metrics.md).

Names are unescaped once, because the notice is read as raw text. The columns ending in `_raw` hold the published spelling. A numeric reference to an illegal character makes the notice unreadable.

## Fields stored

| Column of `contracts` | Origin |
|---|---|
| `document_id`, `lot` | Notice number and lot, null when there are no lots |
| `awardee_raw`, `awardee_nif`, `award_amount` | Winner and amount. The NIF (tax number) can be missing or masked |
| `buyer_nif`, `buyer_raw`, `buyer_nuts` | Contracting authority and its NUTS region code |
| `department_code`, `department_raw` | Department, from the notice metadata |
| `procedure_code`, `procedure_raw`, `contract_type_code`, `contract_type_raw` | From the analysis block, stored without mapping |
| `cpv_codes`, `cpv_raw` | CPV, the EU procurement vocabulary. If one line cannot be read the codes are null and the text is kept |
| `is_sme` | True when the notice says that the winner is a small or medium company, otherwise null |

`is_sme` is never false. The notice has a sentence for the positive case and stays silent otherwise, and silence is not a "no".

CPV codes are often coarse, at division or group level. More detailed codes that appear only in free text are not read. The number of bids, the award date and the description have no column.

## When a notice cannot be used

| Quarantine reason | Cause |
|---|---|
| `unreadable_xml` | The XML does not parse or holds an illegal character reference |
| `no_awardees` | No awardee block or name, or one awardee twice in a lot |
| `no_amount` | A contract without a readable amount |
| `inconsistent_contract` | The database refused one of the lots |

The original document stays stored, so fixing the parser is enough to recover it. See [storage](../storage.md).

## Limits

The parser covers the notice form used since the procurement act of 2017 (Ley 9/2017) took effect in March 2018. Earlier notices have another layout and are out of scope. Lots declared void do not appear in the ledger, since it only holds awards. PLACSP, the central procurement platform, is not read.

## Decisions

Fields are found by heading. Numbered fields looked simpler and were rejected because the two templates number them differently and the loss was silent.

The whole notice is kept. Publication in the gazette is a legal duty, so the document is stored exactly as received. Storing only the parsed fields was rejected because each new field would need a new download.

A missing SME mark is null. Storing false was rejected because it would turn a template that omits the sentence into a claim about the company.

Zero amounts are stored. Quarantining them as suspicious was rejected after reading them: the gazette does publish them for contracts without a fixed cost. A coverage figure counts them.
