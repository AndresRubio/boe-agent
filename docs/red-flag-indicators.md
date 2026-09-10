# ⛔ Procurement red-flag indicators

**Out of current scope.** Retained because it's a well-grounded methodology spine that would be expensive to rediscover. Do not build this until the legislation product exists.

---

## Use the OCP taxonomy — do not invent indicators `primary`

**Open Contracting Partnership**, *Red Flags for Procurement*, December 2024. Lead author **Camila Salazar**. Licensed **CC BY-NC-SA 4.0**. Supersedes OCP's 2016 *Red Flags for Integrity* guide.

- **73 numbered indicators, R001–R073**
- Each mapped to explicit **OCDS field paths**, with definition, calculation methodology, and unit of analysis (contracting process / bidder / buyer / market)
- Grouped into five categories: **low transparency · low competition · fraud · collusion risk · bid rigging**

Source PDF: `open-contracting.org/wp-content/uploads/2024/12/OCP2024-RedFlagProcurement-1.pdf`

---

## R018 — Single bid received

**Category:** low competition.

**Rule:** flag a contracting process when the tenderer count equals **1** *and* the procurement method is **competitive**.

**Required OCDS fields:**
```
tender/procurementMethod          # 'open' or 'selective'
tender/numberOfTenderers          # OR
tender/tenderers/id               # OR
bids/details/tenderers/id
```

**Why it's credible:** the European Commission's **Single Market Scorecard** uses the proportion of single-bid tenders as one of its **12 public-procurement performance indicators** — giving an EU-official baseline to benchmark against rather than a homemade metric.

Relevant official finding for Spain: **Recommendation COM(2016) 518 final** (27 July 2016, p. 5) identified a **low rate of contract-notice publication** and **relatively high use of the negotiated procedure without prior publication** versus other member states.

---

## R011 — Contract splitting (fraccionamiento)

**Rule:** flag a group of processes where two or more procedures from the **same buyer**, for the **same item category**, are advertised within a **short window** (e.g. three months), each at a value **just below the competitive threshold** — window length and proximity band (e.g. 1%, 2%) configurable per jurisdiction.

**Required OCDS fields:**
```
tender/procurementMethod(Details)
tender/items/classification/id  +  /scheme
tender/value/amount  +  currency
tender/tenderPeriod/startDate
buyer/procuringEntity  id + name
```

**⚠ Requires an external input the procurement feed does not contain:** the national competitive thresholds, which must be supplied separately and applied **period-correct** (see [gotchas.md](gotchas.md#-11-thresholds-move--apply-period-correct-values)).

The guide names Spanish investigations by **Civio** and **eldiario.es** as real-world illustrations of this pattern.

---

## Cardinal — existing implementation

OCP maintains **Cardinal**, an open-source library and CLI that computes red-flag indicators **directly from OCDS data**, including:

- a `prepare` command for data-quality correction
- global configuration to exclude specific procurement methods
- configurable threshold values
- a notebook to test whether a given OCDS publication has the fields needed for common flags

**Build on it or consciously differentiate — do not silently reimplement it.**

---

## Calibration

OCP's practical false-positive check: **if a flag fires on ~90% of procedures, the indicator needs recalibration** — it does not mean 90% of procurement is suspect.

---

## Other indicator sources

A citable list drawn from national and regional audit bodies (**Tribunal de Cuentas**, OCEX), OECD integrity studies and **Flash Eurobarometer 428** (Dec 2015):

- Unjustified restriction of competition
- Direct award of additional contracts absent unforeseeable circumstances
- Contract scope modification outside a procurement procedure
- Tender specifications tailored to specific bidders
- Artificial contract splitting to escape publicity/competition rules
- Breach of transparency/publication duties
- Vague selection and award criteria
- Evaluation without checking conflicts of interest
