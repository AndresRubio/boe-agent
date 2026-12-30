# Loading months

How to load or re-sweep a range of months from BDNS (grants) and BOE (contracts) in the development database (port 5433) and carry the result to the demo copy (port 5434). Run the steps in order. Start each only when the previous check holds.

## Who decides

Step 2 sends requests to BDNS and BOE, and steps 2 to 9 write 5433. Both need the owner's explicit word for this range. A refusal from a permission policy is a stop: ask the owner again for that same command.

The scheduled run (`es.boe-agent.pipeline`, 09:00) takes the same run lock, so whichever comes second exits 3. For a load that spans 09:00, remove the job and install it again afterwards ([deploy/README.md](../deploy/README.md)):

```bash
launchctl bootout gui/$UID/es.boe-agent.pipeline
```

## Setup

```bash
export BOE_AGENT_DSN=postgresql://boe:boe@localhost:5433/boe
FROM=2025-07-01 TO=2025-12-31                  # the range, inclusive
```

Commands below are bare names for `uv run python -m boe_agent.commands.<name>`. N is the number of days in the range.

## Steps

### 1. The database is up and backed up

```bash
docker start boe-agent-db-1        # if docker ps does not list it
docker exec boe-agent-db-1 pg_dump -U boe -d boe -Fc > deploy/data/boe-5433-before-<what>.dump
```

`deploy/data/` is git-ignored. Done when the dump exists and is not empty.

### 2. Fill the raw store through the work queue (live)

```bash
queue state bdns $FROM $TO          # read-only: queued, done, failed
queue state boe  $FROM $TO
queue enqueue bdns $FROM $TO        # $TO must be yesterday or earlier in Madrid
queue enqueue boe  $FROM $TO
queue process bdns --max N 2> "$TMPDIR/queue-bdns.jsonl"
queue process boe  --max N 2> "$TMPDIR/queue-boe.jsonl"
```

Run the two `process` commands one after the other (run lock). For planning only: 122 days took about 15.5 min for BDNS and 80 min for BOE (2025-03 to 2025-06, run 2026-10-25), and 184 days about 2 h 54 min and 2 h 28 min (2025-07 to 2025-12, run 2026-10-26). The client sends about one request per second, and a few very large days dominate BDNS.

Done when `process` exits 0 and `queue state` shows every day `done` for both sources, with no `failed` and no `dead_letter`. When it exits 1, the last lines name the days left.

| What happened to a day | What to do |
|---|---|
| `failed` | It is retried with backoff. Run `process` again |
| `dead_letter`, after repeated failures | A person decides, then `queue reopen` |
| Back to `pending` because the client hit a firewall block page | The next run claims it again |
| Back to `pending` because of a hard stop, such as a natural person found in the raw store | Fix the cause first, or every run stops on it |

### 3. Project BDNS to L1

```bash
project $FROM $TO
```

Records that break a rule go to `quarantine`:

```sql
SELECT day_window, invariant, detail, count(*) FROM quarantine
WHERE resolved_at IS NULL GROUP BY 1, 2, 3 ORDER BY 1;
```

Done when the summary shows no failed windows and every quarantined row has a known cause. The known open one is a beneficiary name containing an asterisk (`value_out_of_range`). Write a new cause into [status.md](status.md) before step 4.

A window that fails with `ShrunkWindow` or `EmptyBatch` is a day with fewer records than before and not yet confirmed. The pipeline confirms it from a complete observation at least 12 hours later that declares the same total. By hand, run `project` for that day again after the next probe. A person who checked the source can accept one day:

```bash
project --accept-shrinkage YYYY-MM-DD TOTAL "reason"     # TOTAL is the new total, or 0 for a day now empty
queue reopen bdns YYYY-MM-DD YYYY-MM-DD                  # after accepting 0, to clear its dead_letter
```

A window that fails with `UnreadableForeignDay` holds a copy of a grant whose current version is dated another day that the raw store cannot read now. It clears once that other day, named in the output, is swept to a complete cut. If it is stuck, re-arm it with `queue resweep` or `queue reopen` (live), then project both days. [ingestion.md](ingestion.md) explains these rules.

To read a quarantined record, search its raw page. `position` refers to the page BDNS served, not the redacted array that is stored, so search by field (here, the asterisk):

```sql
WITH pages AS (
  SELECT DISTINCT p.id, p.content
  FROM quarantine q JOIN l0_pages p USING (source, endpoint, day_window, page, fetched_at)
  WHERE q.resolved_at IS NULL AND q.day_window BETWEEN :'from' AND :'to'
)
SELECT r->>'beneficiario', left(r->>'convocatoria', 80)
FROM pages, jsonb_array_elements(content::jsonb) r
WHERE r->>'beneficiario' LIKE '%*%';
```

If a page holds something `jsonb` rejects (an escaped NUL, a bare `NaN`, half a UTF-16 pair), select `id` and `content` and parse them with Python's `json.loads`.

### 4. Recompute the BDNS dimensions

```bash
entities
grantors
routes
```

Done when each exits 0, `entities` reports its counts conserved (`n/n`), and `grantors` finds a payer for every current grant. A payer with two different official codes is written with none and listed.

### 5. Project BOE to L1

```bash
project_boe $FROM $TO
```

Done when the summary says the range is complete with no failed windows and every row in `contract_quarantine` has a known cause. Exit 1 has three meanings:

| Output says | Meaning |
|---|---|
| Complete, with quarantines below the quota | Finished but not clean. Read the quarantine |
| It names windows that failed | Real failures. Those days give no denominator |
| Partial | A guard stopped the run before the end |

Days without an edition (Sundays) or section 5A are listed as empty and are not failures.

### 6. Recompute the BOE buyers

```bash
buyers
```

Done when it exits 0. A buyer whose department codes point to different policy domains is written as unmapped and listed with its codes, for a person to decide whether a code needs a row in the domain CSV.

### 7. Check what was written (read-only)

```bash
sweep --completeness 2025-01-01 $TO          # from the first loaded day
sweep_boe --completeness 2025-01-01 $TO
coverage
metrics
```

Done when all four exit 0 and both completeness runs report no day left unattempted. After any writing command, also read the table it wrote:

```sql
SELECT to_char(grant_date, 'YYYY-MM') AS month, count(*)
FROM grants WHERE valid_to IS NULL GROUP BY 1 ORDER BY 1;

SELECT left(d.day_window, 7) AS month, count(*)
FROM contracts c
JOIN (SELECT DISTINCT document_id, day_window FROM l0_documents) d USING (document_id)
WHERE c.valid_to IS NULL GROUP BY 1 ORDER BY 1;
```

Run SQL read-only. `psql` replaces `:'from'` only in input read from stdin, so pipe those queries in:

```bash
docker exec -i boe-agent-db-1 psql -U boe -d boe -v from=$FROM -v to=$TO <<'SQL'
SET default_transaction_read_only = on;
-- the query
SQL
```

### 8. Extend the curated list of public bodies

Each NIF (tax ID) starting with `Q` with no entity kind and at least 1 million euros of current `aid_equivalent` needs a decision. List them (writes nothing):

```bash
uv run python -c "from boe_agent.db.connection import connect_db; from boe_agent.db.entities import unclassified_q_bodies; c = connect_db(); [print(*o, sep='\t') for o in unclassified_q_bodies(c)]; c.close()"
```

The columns are NIF, observed name, first award month and aid. A name that states its legal nature gets a row in `src/boe_agent/data/entity_kind_exceptions.csv`, any other in `entity_kind_left_out.csv` beside it. Read that file first: it records the bodies already left out. Pin each new row in the published lists of `tests/domain/test_entity_kind.py`, run that test, then run `entities` again. Done when every NIF listed is in the left-out file.

### 9. Rebuild the demo copy

Keep the old dump under another name, then follow "Make the dump" and "Rebuild from scratch" in [deploy/README.md](../deploy/README.md):

```bash
mv deploy/data/boe_demo.dump deploy/data/boe_demo-<months>.dump
```

Wait for `healthy`, which took about 350 s on the real copy (2026-12-28). Done when 5434 answers the step 7 counts with the same figures as 5433, and every stored figure is filled. This returns two equal numbers:

```bash
docker exec boe-demo-db-1 psql -U boe -d boe -c "SELECT count(*) FILTER (WHERE ispopulated), count(*) FROM pg_matviews"
```

### 10. Check the web

Start the demo ([deploy/README.md](../deploy/README.md)). Done when `/`, `/metrics`, `/coverage`, `/delays`, `/search?q=`, `/dossier?q=` and `/ask?q=` answer 200, the home page shows the new months, and the chat answers one question about grants and one about contracts with rows.

### 11. Record

Put the figures in [measurements.md](measurements.md), and the loaded months, counts, quarantines and open items in [status.md](status.md). Take every number from this run's output or a fresh query. Records declared per sweep month, and grants per award month with those lacking a NIF:

```sql
WITH latest AS (
  SELECT DISTINCT ON (day_window) day_window, total_elements FROM daily_counts
  WHERE source = 'bdns' AND day_window BETWEEN :'from' AND :'to' AND error IS NULL
  ORDER BY day_window, observed_at DESC
)
SELECT left(day_window, 7) AS month, sum(total_elements) FROM latest GROUP BY 1 ORDER BY 1;

SELECT to_char(grant_date, 'YYYY-MM') AS month, count(*), sum(aid_equivalent),
       count(*) FILTER (WHERE beneficiary_nif IS NULL) AS without_nif,
       sum(aid_equivalent) FILTER (WHERE beneficiary_nif IS NULL) AS their_aid
FROM grants WHERE valid_to IS NULL AND grant_date BETWEEN :'from' AND :'to'
GROUP BY 1 ORDER BY 1;
```

Contracts and notices per publication month, then the money without a key, and the size:

```sql
SELECT left(d.day_window, 7) AS month, count(*) AS contracts, count(DISTINCT c.document_id) AS notices
FROM contracts c
JOIN (SELECT DISTINCT document_id, day_window FROM l0_documents) d USING (document_id)
WHERE c.valid_to IS NULL AND d.day_window BETWEEN :'from' AND :'to' GROUP BY 1 ORDER BY 1;

SELECT pg_size_pretty(pg_database_size('boe'));
```

```bash
for m in 2026-01 2026-02; do printf "$m "; coverage $m $m 2>/dev/null | grep '^contracts/money without a key:'; done
```

### 12. Finish

A load is committed straight to `main`, so no pull request runs the checks. A second reviewer reads the diff against `CODING_STANDARDS.md`, above all for explanations of a figure that name no query and are not marked unmeasured. Fix what it finds, then:

```bash
uv run python -m tests.support.select_tests -- -n auto
uv run pytest -n auto
```

Commit on the owner's word, once both runs exit 0 with Docker up (without it the database tests skip).

## Re-sweeping months already loaded

Only step 2 changes. `queue resweep bdns|boe $FROM $TO` re-arms done days and queues missing ones, and `queue process` then probes each day again and pages BDNS only where the count moved. To ask BOE again for notices already stored, use `sweep_boe --re-observe $FROM $TO`, which runs outside the queue. Then run steps 3 to 7, steps 8 to 11 if figures moved, and step 12 before any commit.

## Gotchas

A writing command applies pending migrations, which freezes them on 5433. Check first that `migrations/` holds no file newer than those pinned in `tests/db/test_frozen_migrations.py`, and settle any with the owner.

`docker compose up` from a worktree creates a new empty database. Start the existing containers by name.
