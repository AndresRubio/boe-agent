# Status

State on 2026-12-31. This page tells what works, what is loaded, what would annoy you to find out alone, and which decisions wait for the owner.

## What is built

| Part | State |
|---|---|
| Ingestion of grants (BDNS) and contracts (BOE) | built and in use |
| Storage with history, quarantine and dimensions | built and in use |
| Coverage, metrics, delays, search, dossier | built and in use |
| Award-route classifier | built; its scores rest on unchecked labels |
| Reconciliation with BDNS's official list | built; last run against January 2025 data only |
| Daily pipeline on a Mac | built and tested; its daily job is not installed |
| Web demo and chat | built; run locally |
| AWS deployment | deployed on 2026-11-30 and switched off during its first boot; its pages and chat have never been checked there |

Not built: ingestion of calls, a model-based award-route classifier, a comparison with the legal publication deadline, and the pipeline on AWS.

## Data loaded

Both ledgers cover 2025-01-01 to 2026-12-20: 1,684,100 current grants and 23,820 current contracts. 927 grant records and 35 notices are in quarantine. Every BDNS day was asked for again up to 180 days back on 2026-12-27. More figures are in [measurements.md](measurements.md#what-is-loaded).

Migrations `0001` to `0049` are applied. `0049`, the rename to English, was applied on 2026-12-31. The demo copy was rebuilt from the ingest database the same day, and every table and stored figure in it matches. The pipeline image `boe-pipeline:pinned` was built that day from commit `3099d1a`, and the roles file of that commit was applied to the copy. The web on port 8000 was rebuilt on 2027-01-01 from a working tree that read the stored coverage on `/delays` and `/dossier` and still had the old grant query of the dossier.

`0050`, an index on the NIF of the current grants for the dossier, is written and applied nowhere. Applying it is the owner's step. The pipeline refuses to run, with exit 2, whenever the database and its own migration files differ. So a pipeline built from code that holds `0050` refuses until it is applied, and the pinned image, which was built before `0050` existed, refuses once it is applied and until it is rebuilt.

Nothing refreshes the data by itself today. Until the daily job is installed, or someone launches a run, the last day stays where it is.

## Known limits

### The figures

- Grants have no purpose. BDNS publishes it with the call, and calls are not ingested.
- Grants to natural persons are left out and only counted. The money they received is unknown here.
- The amounts are commitments. Nothing shows what was paid.
- 35 days hold an old copy of one to four grants that BDNS later moved to another date. They wait for the weekly deep pass.
- 10.170% of the contract money has no awardee key, because BOE printed no usable tax ID.
- Lots that nobody won are not stored, and neither are bids.
- A contract announced in BOE under `Otros` or `Adjudicación` never becomes a contract here. Two such notices with awardees are known.

### The award-route labels

A language model wrote all 571 labels that the classifier is scored against. A second reading by a model agreed on 199 of 200, which says the guide is clear. No person has checked any of them, and a sheet of 30 titles prepared for that is empty.

### The chat

It is wrong about three or four times in ten. On 2026-12-30, of 40 new questions whose author never saw the prompt, it got 23 at the first attempt and 28 with the retry. Before the flat relations, another 40 written the same way gave 8 and 10. All these scores come from a copy with January and February 2025 alone, while the demo holds two years, and nobody has scored the chat on that. A wrong answer usually returns plausible rows. It often takes 2026 for the future and says there are no data: on 2026-12-31 it refused 12 of 20 plain questions about 2026, and none of the same 20 about 2025. No scored question asks about 2026, so the scores do not show this. Asked for the largest contract and its winner, it leaves out the lots that several awardees share and does not say so. On the full copy, with 1.68 million grants, every example of the prompt ran within the 10-second limit on the Mac on 2026-12-30. The slowest took 6.1 seconds, and ranking every company by its grants in one query took 8.8 on a busy machine, so a small AWS instance may not finish those. See [chat.md](chat.md).

### The sources

- BDNS can block the client with a page that says "Página Rechazada" and status 200. The program stops asking BDNS for that day, keeps what it has and continues with BOE. The block has come after as few as 7 requests, and its cause is unknown.
- BDNS can move records between pages while a day is being read. The totals still add up, and a record can be missed until the day is read again.
- Three days that BDNS declared empty show as not swept.

### The parser and the names

- A malformed BOE amount such as `1.23,45` is read as 123.45. A second name in the same awardee block replaces the first. Both have only been seen in invented examples.
- The final dot of a name such as `ACME, S.A.` is dropped.
- A name longer than a Postgres index entry allows, 2,704 bytes, would stop the recomputation of grantors.
- The sweep commands accept a day that has not ended, and its count will be short.

### The demo

- The dossier of a large recipient still takes 9.0 to 23.9 seconds on the demo copy (2027-01-01, load average 7 to 13), because the copy lacks the index of migration `0050`. With that index the three grant queries of that dossier took 0.03 to 0.14 seconds together in a test database holding the copy's grants. The copy gets the index with a new dump, after `0050` is applied on 5433.
- `/metrics` shows raw figures and the names of database views. It also shows one buyer twice, because the gazette wrote its tax ID in both cases.
- Three metric views the chat can query (`v_metric_beneficiary_dependency`, `v_metric_overlap` and `v_metric_repeated_pairs`) can return rows in the order of the hidden tax IDs. So can `entities` and `entity_names`, which are stored in that order: in the demo copy, on 2026-12-31, `entities` held 19 people with a masked tax ID and 15 of the 18 steps from one to the next went up. The prompt mentions neither.
- Search has no period and does not forgive spelling mistakes.
- On the pages, a person's tax ID that starts with `K`, `L` or `M` stays readable if it was written with a separator. Three such names were known on 2026-11-17.
- A visitor can confirm some hidden digits of a person's tax ID when the source stored it in groups. This was accepted while the demo is private.
- There are no accounts. It should not face the internet as it is.

## Open owner decisions

| Subject | The choice |
|---|---|
| Migration `0050` | Apply it on 5433, which freezes it, rebuild `boe-pipeline:pinned` from a commit that holds it, and take a new dump so the demo copy gets the index and a fast dossier. The index is built with a plain `CREATE INDEX`, which blocks writes to `grants` while it runs. Or leave it unapplied: the dossier stays slow, and a pipeline built from code that holds `0050` exits 2. |
| Daily job | Install it and let it contact BDNS and BOE every morning, or keep launching runs by hand and accept stale data. |
| Old deploy folder | In the owner's checkout, the untracked `despliegue/` still holds six dumps from before the rename and `aws/Pulumi.demo.yaml`. Move the dumps to keep to `deploy/data/` and the Pulumi file to `deploy/aws/`, or leave them. An AWS deployment reads the Pulumi file from `deploy/aws/`. |
| Checking the labels | Have a person fill in the sheet of 30 titles, or publish the scores with their warning. |
| Reconciliation for 2025 | Spend about 15 requests to compare the full year with the official list, or keep the January result. |
| Ingesting calls | Add them and gain the purpose of each grant, or leave that question unanswered. It means more requests and new tables. |
| A better award-route classifier | Try a model, extend the patterns and score them on an unseen month, or keep the current misses. |
| Future of the chat | Keep it as a draft, pay for a stronger hosted model, use a larger local one (the Mac has 16 GB), or put the effort into more pages. |
| Columns the chat sees | Show it what each contract buys, its budget, the bids and whether the winner is an SME, or keep leaving those questions unanswered. |
| Mixed ledgers in the chat | Refuse a second attempt that puts grants and contracts in one column, or keep showing it with a warning. |
| Text of the questions | Keep masked questions in the production log to learn from them, or keep only their length and a hash. |
| Money of natural persons | Store the total that goes to them, which means a new column and asking BDNS again, or keep only the count. |
| Quarantined company grants | Relax the check that holds company records whose name contains an asterisk, or keep them out. On 2026-12-22 this was the case of all 724 grant records then in quarantine. |
| Legal deadline | Say which deadline applies and from which day, so that delays can be compared with it, or keep showing days alone. |
| Lots without a winner | Store them, which means changing the contracts table, or leave them out of every figure. |
| Search by period | Add a period to the search, or keep it over everything. |
| Empty days | Count a day that BDNS declared empty as swept, or keep it apart. |
| Withdrawn records | Settle whether a grant that disappears from BDNS was cancelled or corrected. Today it is closed, counted and left unexplained. |
| Tax IDs starting with `V` | Give them an entity kind, or leave them unclassified. |
| Buyers' policy domain | Extend the map from buyers to domains, or accept that most have none. |
| `Otros` notices | Read the ones that name awardees, or keep leaving them out. |
| One disputed lot | BOE gives two amounts for lot 1 of `BOE-B-2025-1075`, €26,174,725 and €26,255,000. Choose one or keep the current treatment. |
| Parser fixes | Count the malformed amounts and dropped dots, and then correct them. The dots change stored names, so all contracts would be projected again. |
| Unused `chunk` table | Drop it with the `vector` extension, or keep excluding it from each dump. |
| AWS deployment | Deploy the English version with a monthly limit of 12 USD and do its six checks, or stay local. |
| Size of the AWS database | If pages pass 30 seconds on the smallest class, keep it with those failures or run Postgres in Docker on the instance. |
| Memory on that database | Accept that one chat query can restart it, or refuse the functions known to cause it. Refusing them does not cover every case. |
| Repository page on GitHub | Set its description, topics and security alerts. |

## Next steps

1. Stop the chat from refusing questions about 2026, and add some to the scored questions. In a first try, today's date beside the question brought a query for all 40. Whether those queries are right was not checked.
2. Make the pages readable for a stranger: plain titles, names in place of codes, Spanish number format. The commands would hand typed data to the web, where today they hand text.
3. Offer something to run: screenshots and a small sample database.
4. Decide on the daily job and on the AWS deployment.
