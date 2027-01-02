# Measurements

These figures were measured and are worth keeping, because repeating them costs time or requests to a public service. Each one has its date. Do not quote one without it: BDNS (grants) adds, moves and removes records for years.

Figures that a later measurement replaced are left out.

## What is loaded

Read from the ingest database after the loads of 2026-12-22 (contracts) and 2026-12-27 (grants). It covers 2025-01-01 to 2026-12-20.

| Figure | Value |
|---|---|
| Current grants | 1,684,100 |
| Money granted to recipients with a published NIF (tax ID), as `aid_equivalent` | €70,221,086,472.19 |
| Part of it without an entity kind | €1,106,153,293.25 (1.575%) |
| Grantors | 2,135 |
| Calls | 86,908 |
| Grant records in quarantine | 927 |
| BDNS days done | 719 of 719 |
| Days whose stored pages are not fully reflected in the projected rows | 35 of 716 |
| Current contracts | 23,820 |
| Contract money, once per lot | €27,146,410,178.73 |
| Part of it without an awardee key | 10.170% |
| Buyers | 471 |
| BOE notices in quarantine | 35 |

By award year, when each period was loaded:

| Period | Grants | Money | Measured |
|---|---|---|---|
| 2025 | 1,007,532 | €43,027,101,507.67 | 2026-10-26 |
| January to October 2026 | 469,029 | €19,842,134,562.14 | 2026-10-27 |

## How BDNS behaves

| Fact | Measured |
|---|---|
| 2025 held 19,688,482 records. A day or two before it held 19,692,438, so a closed year can shrink | 2026-09-13 |
| About 63% of the 2025 records are transport grants, almost all to individuals, with a median of €88.50 | 2026-09 |
| Organisations were 4.878% of the records of July to December 2025, and 6.148% of those of January to October 2026 | 2026-10-26, 2026-10-27 |
| The largest day of 2025 is 2025-11-03, with 2,199,126 records in 220 pages of 10,000 | 2026-09-13 |
| The offset sets the cost of a page. Past about 400,000 a request takes 11 to 14 s, whether it returns 200 rows or 10,000 | 2026-09-13 |
| That largest day takes about 41 minutes with pages of 10,000 and would take about 35 hours with pages of 200 | 2026-09-13 |
| Counting all of 2025 without a filter took 2.52 s. With a filter by purpose it failed after 60.2 s | 2026-09-13 |
| Foreign natural persons that BDNS left unmasked: 29 of 29,413 surviving records (0.099%), over 12 days | 2026-09-13 |

### How long BDNS days keep growing

Measured on 2026-12-21, from the first fetch of each day to a second one on 2026-12-02.

| Age of the day when first fetched | Days | Growth of its record count |
|---|---|---|
| 3–6 days | 4 | +82.52% |
| 7–13 days | 7 | +73.22% |
| 14–20 days | 6 | +6.91% |
| 36–40 days | 3 | +239.76% |
| 47 days | 1 | +8.73% |
| 281–349 days | 6 | +0.25% |
| 370–614 days | 34 | +0.02% |

One day accounts for most of the 36–40 row: it went from 2,997 to 186,000 records. Ages from 48 to 280 days are missing from the table because no day of those ages was fetched twice. Separately, three days of June 2026 grew between 123–125 and 178–180 days of age.

### Blocks

BDNS's firewall answered with its block page after these many requests:

| Date | Requests |
|---|---|
| 2026-12-21 | 15 |
| 2026-12-22 | 7 |
| 2026-12-22, at night | 18 |
| 2026-12-23 | 186 |
| 2026-12-27 | 522 and no block |

Nobody knows what triggers it.

### Publication delay

Days from the award to its registration, measured on 2026-10-19:

| Award month | Grants | Minimum | Median | 90th percentile | Maximum |
|---|---|---|---|---|---|
| 2025-01 | 41,178 | 0 | 54 | 151 | 624 |
| 2025-02 | 50,058 | 0 | 34 | 292 | 590 |

## How BOE behaves

| Fact | Measured |
|---|---|
| Of 25,894 contract notices, 17,968 are formalizations, 7,308 tenders, 609 `Otros`, 5 `Adjudicación`, and 4 have no kind | 2026-11-16 |
| Two of the 609 `Otros` name awardees: one formalization and one correction. They never become contracts | 2026-11-16 |
| All 1,238 formalizations of January and February 2025 carry CPV codes, 1,451 in all | 2026-10-20 |
| BOE printed the SME sentence for 882 of 1,648 awardee rows of those months. No sentence states the opposite | 2026-10-20 |
| 165 of those 1,648 rows have no usable NIF: 78 give none and 87 give one BOE printed masked. They won 305.9 million euros alone, of 1,324.5 | 2026-12-31 |
| Adding the award amount once per awardee turns a €190M lot with 26 awardees into €4.94bn | 2026-10-19 |
| A notice fetched twice was identical byte for byte (one notice, two requests) | 2026-09-16 |
| In 4 of 29 formalizations the chosen bid exceeded the "highest" bid, because some fields hold unit prices. Bids cannot be compared between notices | 2026-09-17 |

## Reconciliation with the official list

Measured on 2026-09-13 against BDNS's list of large beneficiaries.

- 19 of 19 pairs of entity and year match to the cent by `aid_equivalent`; 17 of 19 by face amount.
- For 2025 the list has 32,934 entities, and 32,665 of them (99.18%) can be matched by key. They hold 99.00% of its money. The other 269 have €387,541,216.28.

## Load times

| Task | Time | Measured |
|---|---|---|
| BDNS, 299 days of 2026 | 2,346 s | 2026-10-27 |
| BOE, the same days | about 3 h 1 min | 2026-10-27 |
| BOE, 21 days | 16 min 32 s | 2026-12-22 |
| Projecting 678 days of grants again, with nothing new | 139 s | 2026-11-18 |
| Projecting 496 days of contracts again, on a clone | 55.5 s | 2026-11-18 |

## Page and database times

| Task | Time | Measured |
|---|---|---|
| `/metrics` with stored figures | 2.4 to 3.0 s | 2026-12-28 |
| `/metrics` before them, on a quiet machine | 27.1 to 27.7 s | 2026-12-27 |
| `/coverage` with stored figures | 0.13 to 0.20 s | 2026-12-28 |
| `/delays` with the stored coverage, load average 13 | 3.3 s | 2027-01-01 |
| `/dossier` of Q2866001G with the stored coverage and the old grant query, load average 13 | 9.0 to 9.8 s | 2027-01-01 |
| `/delays` through the packaged web on port 8000, load average 7 | 3.7 to 6.4 s | 2027-01-01 |
| `/dossier` of Q2866001G through the packaged web on port 8000, with the old grant query, load average 7 | 14.5 to 23.9 s | 2027-01-01 |
| The three grant queries of that dossier, old query, demo copy | 2.7, 2.8 and 3.2 s | 2027-01-01 |
| The same three, found from the key with the index of `0050`, in a test database with the copy's grants and entities | 0.03 to 0.14 s together | 2027-01-01 |
| Keys whose grant total differs between the old query's rule and the new one, of 399,925 keys over 1,684,100 current grants, in that test database | 0 | 2027-01-01 |
| The rows of `v_coverage` without a window, demo copy | 27.9 s | 2027-01-01 |
| The same rows of `mv_coverage` | 0.01 s | 2027-01-01 |
| Filling the 16 stored views, ingest database | 30.1 s | 2026-12-28 |
| Restoring the demo copy from a 416,893,390-byte dump | about 350 s | 2026-12-31 |

The ingest database was 2,667 MB on 2026-12-27, before the stored views. The demo copy is 2,613 MB with them, and they take 102 MB (2026-12-28).

After a restore, `VACUUM (ANALYZE)` makes the first reads faster than `ANALYZE` alone. The coverage read took 8.4 to 9.3 s against 13.5 to 13.9 s on the same copy (2026-12-22).

## A small cloud database

Measured on local stand-ins between 2026-10-29 and 2026-12-28, except where the text says RDS.

- With 1 GiB of memory and no swap, one query that builds a 1 GB text gets its process killed, and the whole server restarts. The same query passes with 2 GiB.
- With 1 GiB and a disk limited to 125 MB/s, restoring the demo dump and preparing it took 494 s.
- Limited to 11 MiB/s, close to what a `t4g.micro` has left after spending its burst, `/` failed on all 13 tries. That was measured on 2026-11-03, when `/` still read the whole coverage view.
- On a real RDS instance, the administrator could not revoke 40 signatures of system functions, under 29 names. The other statements of the role script worked (2026-10-29).

The chat's scores and times are in [chat.md](chat.md#how-it-is-evaluated).
