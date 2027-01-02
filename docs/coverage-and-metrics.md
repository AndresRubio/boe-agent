# Coverage and metrics

Everything the project says about public spending comes from read-only SQL over the current rows of two ledgers: grants, from BDNS (the national grants database), and contracts, from BOE (the official gazette). The two ledgers are never added together. A figure without its coverage would hide what the sources failed to give, so each report prints both.

The commands in this page apply no migration and write nothing. They are listed in [commands.md](commands.md).

## Coverage

The view `v_coverage` has one row per figure: `ledger`, `figure`, `day_window`, `numerator`, `denominator`, `population`. The `coverage` command prints all of them.

- A figure is always a pair of numbers with the name of the population the second one counts. A percentage alone cannot tell 1 of 2 from 500,000 of 1,000,000.
- A denominator of zero prints as having no denominator. It never prints as 0%.
- A bad figure does not change the exit code. The command exits 0 whatever it finds, and 2 when the schema is incomplete or the period is invalid.

| Ledger | What its coverage rows count |
|---|---|
| Grants | rows in quarantine, days in `dead_letter`, windows of each month that were swept, windows stored but not reflected in the projected rows, withdrawn records and their money, recipients without an entity kind and their money, calls without a classified award route and their money, unattributed grants and money, records discarded because they belong to individuals, negative publication delays, aid above the face amount |
| Contracts | notices in quarantine, days in `dead_letter`, completeness of each day's summary, windows whose latest observation is a failure, formalization notices with neither a contract nor a quarantine row, awardees without a key and their money, money in lots shared by several awardees, lots awarded at 0.00 euros, lots without a procedure, buyers without a policy domain, withdrawn records and their money |

A window is one day of a source. "Swept" means the day was asked for and the stored pages add up to what the source declared. Quarantine and `dead_letter` are explained in [storage.md](storage.md) and [ingestion.md](ingestion.md).

A second view, `v_coverage_pages`, holds two figures that only the pages and the metrics report show: lots without a readable CPV code (the European classification of what was bought) and awardees without an SME mark.

## Periods

`coverage` and `metrics` accept one month or two, as `metrics 2025-01 2025-03`. The pages take the same period as `?since=2025-01&until=2025-03`. The command sets two values that last for one transaction, and `v_period` hands them to every view.

A grant belongs to the month of its award date. A contract belongs to the month BOE published it. When a requested month has nothing loaded, the report names it, so an empty month is never mistaken for a month without spending. Two coverage figures describe lookup tables and ignore the period. The others say in their label that they are limited to it.

## Metric views

| View | Ledger | What it answers |
|---|---|---|
| `v_metric_grantor_concentration` | grants | how much of a grantor's money its first and first three recipients take, with the HHI |
| `v_metric_beneficiary_dependency` | grants | how much of a recipient's money comes from its main grantor |
| `v_metric_repeated_pairs` | grants | which grantor and recipient meet again and again |
| `v_metric_composition` | both, in separate rows | money by entity kind, administration level, instrument and policy domain |
| `v_metric_month_end` | grants | how much is awarded in the last days of a month |
| `v_metric_route` | grants | money by award route, with the undetermined part visible |
| `v_metric_buyer_concentration`, `v_metric_buyer_concentration_top3` | contracts | how much of a buyer's money its first and first three awardees take |
| `v_metric_awardee_dependency` | contracts | how much of an awardee's money comes from its main buyer |
| `v_metric_buyer_awardee_pairs` | contracts | which buyer and awardee meet again and again |
| `v_metric_procedure` | contracts | money by award procedure |
| `v_metric_cpv` | contracts | money by CPV code |
| `v_metric_sme` | contracts | how much of a buyer's money goes to awardees marked as SMEs |
| `v_metric_overlap` | the crossing of both | who appears in both ledgers, with one money column per ledger |

The HHI (Herfindahl-Hirschman index, the sum of squared shares times 10,000) is the only derived number. Every other share is served as its two amounts.

Rules for reading them:

- Grant money is `aid_equivalent`. For guarantees the face amount overstates the aid by up to 16.7 times.
- Contract money is counted once per lot. A lot won jointly by several awardees stays out of each one's own money and appears as shared.
- The rows of `v_metric_cpv` do not add up to the total, because one notice can carry several codes.
- A missing SME mark means that BOE did not print the sentence. It does not mean the company is large.
- The figures are commitments. An award or a formalized contract says nothing about what was finally paid, and every report ends with that sentence.
- A ranking of ministries by grants shows who uses grants. Health and defence, for example, are mostly funded through other channels.

The `metrics` command reads everything in one transaction, prints up to 20 rows per view with the true row count, and puts the ledger's coverage figures below. It closes with what cannot be computed today: money by purpose, because calls are not ingested, and lots that nobody won, because only awarded lots are stored.

## Stored figures

Migration `0048` stores the results of the 14 metric views and the two coverage views as materialized views (`mv_` names). `/metrics` and `/coverage` read them when no period is given. `/delays` and `/dossier` read the two stored coverage views for their coverage lines, and their own figures from the live views. The commands, the chat and any request with a period read the live views.

Only the migration and `pg_restore` fill them. The demo database is always a restored dump, so its stored figures match its own rows. In the ingest database they go stale after the next load, and nothing reads them there. The gain is in [measurements.md](measurements.md#page-and-database-times).

## Publication delays

`delays` measures the days between a grant's award date and the date BDNS registered it. For each award month, and for each grantor within it, it prints the minimum, the median, the 90th percentile and the maximum, with the number of swept days and the observation horizon.

The horizon matters: a month observed 40 days later cannot show a delay of 60. When the 90th percentile reaches the horizon, the row is marked as censored. Grantors are ordered by number of grants, never by delay. No figure is compared with a legal deadline, because the project has not settled which one applies.

## Search and dossier

`search` looks a text up in five places: entities, grantors, buyers, calls and contract awardees. It uses Postgres full-text search in Spanish over normalized text, prints up to 20 rows for each with the true count, and does not rank. A misspelt name finds nothing.

`dossier` shows one recipient by its NIF (the Spanish tax ID) or by name: spellings, grants, contracts, shared lots, what was bought, SME marks and the coverage of both ledgers. If a name matches several entities it lists them. It refuses a masked NIF, and a recipient without a published NIF has no dossier.

## Award routes

BDNS does not say whether a grant was awarded directly or by competition, and direct awards are the ones an auditor asks about first. A classifier reads the title of the call and assigns `direct_award`, `competitive`, `agreement` or `undetermined`. It is a list of ordered patterns, version `regex-v1`, and `call_routes` records the rule that decided each call.

It was scored once on each of two sets of titles that it was not written from:

| Month of the calls | Correct | Direct awards: precision | Direct awards: recall |
|---|---|---|---|
| January 2025 | 159/174 | 29/29 | 29/43 |
| February 2025 | 174/197 | 53/53 | 53/76 |

When it said "direct" it agreed with the label every time, and it missed about a third of the direct awards. All the February errors were missed direct awards. Recall also changes by administration: for the central government it was 3/9 in January and 10/13 in February. The report therefore prints money for each of the four routes and each month's errors below, and never a single share of direct awards.

The labels behind these scores were written by a language model. A second blind reading, also by a model, agreed on 199 of 200 titles of the development set, which shows the labelling guide is clear and leaves open whether the labels are right. No person has checked them.

## Reconciliation

`reconcile` compares each recipient's yearly total with the official BDNS list of large beneficiaries. It sends requests to BDNS, so only the owner runs it. Recipients are matched by NIF and then by BDNS person id, never by name. Each pair ends as matching, differing, without a counterpart here, or without a usable key. The command exits 1 if anything differs or is not covered.

On 2026-09-13, 19 of 19 checked pairs of entity and year matched to the cent by `aid_equivalent`, and 17 of 19 by face amount.

## Decisions

Figures are pairs. Percentages alone were rejected because they hide small populations and unread days.

The stored figures are materialized views. Tables filled by a command were rejected because someone would forget to run it and the page would serve old numbers. Making the live views cheap enough was tried first and still left `/metrics` at about 27 seconds.

Search has no embeddings. Call titles are short and cut at 255 characters by the source, and few calls link to a longer document. Fuzzy matching was left out because it needs a Postgres extension.

The route classifier is a set of patterns. A pattern can be read and disputed, and a model-based one remains an open choice in [status.md](status.md#open-owner-decisions).
