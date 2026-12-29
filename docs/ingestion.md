# Ingestion

Ingestion copies each day of a source into a raw store (L0) and then projects that day into the ledger (L1). The first step uses the network and the second does not, so a parser fix never needs a new download. The tables are described in [storage](storage.md), and the scheduled run that drives all this in [pipeline](pipeline.md).

## The unit of work is a day

A window is one calendar day of one source, written `YYYY-MM-DD`. For BDNS, the grants register, it is the award day. For the BOE, the official gazette, it is the publication day.

A BDNS day does not stay still. Grants enter the register late: for the awards of January 2025 the median delay was 54 days and the longest 624 (measured 2026-10-19). Days also lose records when a body withdraws them. A published gazette does not change in this way.

| | BDNS | BOE |
|---|---|---|
| Past days | Checked again: the last 180 every day, older ones weekly | Fetched once |
| Day is complete when | Stored pages add up to the declared total | Every notice in the summary is stored |
| Commands | `sweep`, `project` | `sweep_boe`, `project_boe` |

## Sweeping BDNS

To check a day, the sweep asks for a page of size 1 and reads the total. If the total equals what L0 holds, the day is `unchanged` at the cost of one request. Otherwise the whole day is walked again.

The comparison uses the pages stored, never the last count written down. A count can be right while its pages are missing.

Every attempt adds a row to `daily_counts`:

| Action | Meaning |
|---|---|
| `ingested` | First full walk of the day |
| `repaginated` | The total differed and the day was walked again |
| `unchanged` | The total matched |
| `empty` | The source says zero and we hold nothing |
| `failure` | The attempt did not finish, or the source says zero for a day where we hold records |

`sweep --completeness` reports a range without writing or applying migrations. It sorts every calendar day into covered, empty, failed, never attempted, or recorded without stored pages. The groups must add up to the days in the range, so a day nobody tried cannot go unnoticed.

The probe sees changes in the number of records. An edit that keeps the count is missed until something else causes a new walk of that day.

## Observing the BOE

A Sunday without gazette leaves no document. Without a record of the visit, it would look the same as a day never fetched. `boe_observations` keeps that record:

| Outcome | Meaning |
|---|---|
| `complete` | Every notice declared is stored |
| `incomplete` | Some are missing |
| `no_5a` | The gazette came out without procurement notices |
| `no_edition` | No gazette, confirmed by a 404 on a Sunday |
| `failure` | The day could not be read |

A repeated visit downloads only the missing notices. `--re-observe` asks for all of them again. Completeness is measured against the summary the source served, which is the most this source allows us to claim.

## The work queue

`work_queue` has one row per source and day.

| State | Meaning |
|---|---|
| `pending` | Waiting |
| `in_progress` | Claimed by a process |
| `done` | Finished with no problem |
| `failed` | Failed, will be retried after a wait |
| `dead_letter` | Failed five times, waits for a person |

A worker claims one day with `FOR UPDATE SKIP LOCKED` and commits the claim before working, so no transaction stays open during a download. The claim expires after three hours, about four times the longest day measured. An expired claim is taken again and is not counted as a failure, because it only shows that a process died.

After each of the first four failures the day waits 5, 10, 20 and 40 minutes. The fifth puts it in `dead_letter`.

| Command | Effect |
|---|---|
| `queue enqueue` | Adds the days of a range that have no row |
| `queue resweep` | Puts days already `done` back to `pending` |
| `queue reopen` | Puts `dead_letter` days back to `pending` |
| `queue process` | Works through the queue |

Another subcommand reports the state of a range without writing. Exact syntax is in [commands](commands.md). A range must end before today in Madrid, because the current day is still changing.

A firewall block or a spent request cap is not the day's fault. The day goes back to the queue without losing an attempt. The same applies to a hard stop: an error that shows a bug of ours or an inconsistent store, where the run must end.

## Validation

Four rules apply everywhere.

The first is shape before status. A body is checked for what it is before its HTTP status is trusted. [The BDNS page](sources/bdns.md) explains why.

The second is that a parameter filters only after a test proves it. A made-up value must return zero and a valid one fewer records than no filter.

The third is that a failed count is never added up. An unanswered request aborts the total. Treating it as zero once produced "62.99% without code" where the truth was 0.000%.

The fourth is that an empty result is an error until explained. An empty batch is never applied.

A record that breaks a rule goes to quarantine with its reason, and the rest of the day continues. The exception is `aid_exceeds_face_amount`: aid larger than the nominal amount is unusual and can be true, so the grant is stored with a flag.

Too much quarantine means the parser or the source changed:

| Check | Limit | Effect |
|---|---|---|
| One BDNS day | Over 99.5% quarantined | Nothing is written for that day, it counts as failed and the run goes on |
| A BDNS range | Over 5%, from 2 days and 20 records | The run stops |
| One BOE day | Every contract notice quarantined | The run stops |
| A BOE range | Over 25%, from 2 days and 2 contract notices | The run stops |

These limits are chosen values, not measurements.

## When a day shrinks

A grant that disappears from its day gets a tombstone: its version is closed and kept. A truncated answer would look exactly like a mass withdrawal, so closing versions needs evidence.

If at least 80% of the day's current grants survive, or the day has fewer than five, the tombstones are applied. Beyond that, the day is applied only when the source has said the same thing twice:

1. Take the total that L0 declared at the last projection, and the lower total it declares now.
2. The newest count recorded for the day must state the lower total.
3. A complete observation made at least 12 hours after the newest stored page must state it too.
4. The number of tombstones must not exceed the difference between the two totals.

If any condition fails, nothing is written for the day and it stays failed. A person who has checked the source can then accept it:

```bash
uv run python -m boe_agent.commands.project --accept-shrinkage 2025-01-15 1234 "why it is right"
```

The acceptance names the total it covers and is stored in `accepted_shrinkages`. It stops being valid once the day is walked again. A day that drops to zero always needs this step, and only after the source has answered zero.

## One grant under two days

A body can correct an award date, and the grant then appears under another day while the old day's pages still hold it. The copy with the newest L0 observation wins. The older one is counted as displaced and writes nothing. If the other day cannot be read, the window waits.

## One writer

A command that writes takes a database lock for its whole run. A second one exits with code 3. The lock covers both sources because the derived tables use both.

## Decisions

The queue lives in Postgres. A message broker was rejected. There is one worker and a few hundred days, and the database already offers locking.

A day is probed before it is walked. Walking every recent day in full was rejected because of its cost to a public service. The price is the missed edit described above.

A large withdrawal needs two observations. A single lower total was rejected as proof, since the API can answer with a wrong body and status 200. A fixed limit with no way through was also rejected: real mass withdrawals exist and would block the day for good.

A person's acceptance is stored as a row. A flag to skip the check was rejected because it would leave no trace of who judged what. The row keeps the total and the reason.
