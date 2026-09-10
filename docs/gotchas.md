# Gotchas

Traps that will cost time. The first four apply to the in-scope legislation corpus; the rest are procurement-only and marked.

---

## 1. Text endpoints are XML-only `verified-live`

`/legislacion-consolidada/id/{id}`, `/metadata-eli`, `/texto` and `/texto/bloque/{id}` advertise `application/xml` **only**. Asking for JSON returns **HTTP 400**, not a fallback:

```
<text>No soportado ningún mime type de la cabecera Accept.</text>
```

Meanwhile summaries, metadata, análisis, block index and auxiliary tables *do* serve JSON. So a pipeline written against the JSON endpoints will work right up until it touches the actual legal text.

**Plan for XML from the start.** Validate against the published XSDs.

---

## 2. Consolidated law changes — versions are not optional

A consolidated text is a *snapshot* that gets amended. If chunks and citations don't carry the consolidation version, answers silently drift as the source updates, and a citation that was correct becomes wrong without anything failing.

Keep version history (`law_version` in the agreed data model). An answer must be able to say *which consolidation* it relied on.

---

## 3. Don't iterate dates

The daily gazette (`/boe/sumario/{fecha}`) exposes **no bulk dump** — a historical corpus would mean one HTTP request per publication date. Consolidated legislation avoids this entirely: the search endpoint paginates with `offset`/`limit` and filters by last-update date with `from`/`to`.

Use the watermark pattern. See [design-decisions.md](design-decisions.md).

---

## 4. Advance the watermark only on full success

A partial failure that advances the watermark creates a permanent silent gap. Advance only when a run completes fully; derive idempotency from **content hashing**, not from trusting the watermark.

---

## ⛔ 5. `expediente` is not a primary key `primary`

*Procurement only.*

The *número de expediente* is unique only **within a single contracting body**; the official spec explicitly warns it repeats across different *órganos de contratación*.

Key on **`(órgano de contratación ID, número de expediente)`**. PLACSP supplies the identifiers: `ID OC en PLACSP`, `NIF OC`, and **DIR3** code.

---

## ⛔ 6. Unzip Atom archives oldest-first or lose data `primary`

*Procurement only.*

Every ZIP of a given syndication contains a base atom file with the **same filename** (e.g. `licitacionesPerfilesContratanteCompleto3.atom`), and the files form a **backwards-linked chain**, each pointing to the next-older one.

Extract newest-first into one directory → the chain head is **silently overwritten** and the link graph breaks. No error is raised.

Also: datasets of different types cannot be processed together, and each temporally discontinuous span needs its own processing run.

---

## ⛔ 7. Absence is not absence `primary`

*Procurement only, but the principle generalises.*

**OIRESCON's 2021 annual supervision report** (IAS 2021, repeating IAS 2020) states there is **no control or verification** of the information each contracting body publishes, and **neither quantitative nor qualitative uniformity** in the open data published by PLACSP and the regional platforms — with deficiencies concentrated in contract-programming publicity and the **execution phase**.

A July 2016 analysis by **Transparencia Internacional España** with the Observatorio de Contratación Pública found **majority non-compliance** with the legal publication duty.

> PLACSP is not a census. Absence of a record is not evidence of absence of a contract.

Any analysis must be phrased over *what was published*.

---

## ⛔ 8. CPV codes are unreliable `primary`

*Procurement only.*

Civio found CPV codes **frequently absent**, and when present **often not automatically resolvable** to a contract category — requiring automated plus manual cleaning. The declared contract-type field was itself frequently wrong or missing.

---

## ⛔ 9. UTE joint ventures break supplier deduplication `primary`

*Procurement only.*

Participation shares are **not obtainable from public data**: the Hacienda registry of UTE deeds is not public, and Civio's freedom-of-information request *plus* appeal to the Consejo de Transparencia **both failed**.

Civio's fallback: report a company's directly-awarded amount separately from amounts where it merely participates via a UTE. **77 UTEs** could not be decomposed automatically and were resolved by hand.

Awardee identifiers carry an explicit type — `NIF` / `UTE` / `Otros` — so naive NIF-based dedup is wrong by construction.

---

## ⛔ 10. The minor-contract tail is PDFs `primary`

*Procurement only.*

**Recomendación 2/2020** of the Junta Consultiva de Contratación of the Canary Islands found that a very widespread practice for publishing `contratos menores` is a **quarterly PDF or spreadsheet file**; that PDF is not reusable because it is unstructured; that some spreadsheet formats are proprietary rather than open; and that the practice **may fail the LCSP's legal requirements**, preventing aggregation by awardee or across periods longer than a quarter.

This matters disproportionately: minor contracts are the highest-volume category and the one most associated with **contract splitting**. The most interesting signal sits in the least machine-readable data.

---

## ⛔ 11. Thresholds move — apply period-correct values `primary`

*Procurement only.*

Any splitting detector must use the thresholds **in force at the time of the contract**:

| Regime | Works | Other contracts |
|---|---|---|
| TRLCSP (pre-2017) | €50,000 | €18,000 |
| Ley 9/2017 | €40,000 | €15,000 |

VAT excluded in both cases.

---

## ⛔ 12. Lot structure is unpredictable `primary`

*Procurement only.*

Lot (`lote`) information in BOE contract announcements has **no predictable structure** — Civio extracted it manually and modelled one row per lot, so their database of 8,058 contracts contains substantially more rows than contracts. Municipalities also sometimes publish several distinct contracts in a single announcement.
