# Scheduled pipeline

`python -m boe_agent.commands.pipeline` refreshes both ledgers from start to finish: it backs up, asks BDNS (grants) and BOE (contracts) for new days, projects them, recomputes the dimensions and publishes a fresh copy for the demo. It takes no arguments and waits for no one. This page says what one run does and what happens when a part of it fails.

The command contacts public services and writes the database. By hand, only the owner launches it. A Mac job can start it every day; whether that job is installed is in [status.md](status.md).

## What one run does

1. It takes the run lock. A second run finds it held and exits with 3.
2. It compares the database's migrations with the ones in the code. If they differ it refuses to run. The pipeline never applies a migration.
3. It repairs the demo copy if an earlier run was killed while switching it.
4. It takes a full backup of the ingest database and reads it back whole. It keeps the last seven. Without a good backup nothing else runs.
5. It closes the attempts that a dead run left open, so a day that always kills the process ends up in `dead_letter`.
6. It plans the days. BDNS gets every new day up to yesterday plus the last 180 days again. BOE gets its new days, because a published gazette does not change.
7. Once a week it reopens days that failed for temporary reasons and reloads the BDNS taxonomies.
8. It fills BDNS and then BOE.
9. Once a week, if BDNS gave no trouble, it goes back over BDNS days older than 180 days.
10. It projects the days whose stored pages changed, and any that an earlier run left unprojected.
11. It recomputes the dimensions of each source that projected.
12. It checks the gate and writes one row in `runs` and one per source in `run_sources`.
13. If the gate allows it, it publishes.
14. It writes a report and a notice of at most 400 characters.

BDNS is asked again for 180 days because grants keep arriving for months. The evidence is in [measurements.md](measurements.md#how-long-bdns-days-keep-growing).

## Stopping early

Filling works in passes of at most 1,000 requests per source, retries included. Another pass starts only when the last one hit that cap, closed at least one day, and left days to claim.

| Stop | Cause | What happens next |
|---|---|---|
| `blocked` | BDNS answers with its firewall's block page | The client sends nothing more to that source. A later run on the same day skips it. The unfinished day goes back to the queue without losing an attempt. |
| `cap` | 1,000 requests in the pass | The next pass or the next run continues |
| `consecutive_failures` | three days in a row fail | The source rests until the next run |
| hard stop | the source broke an assumption the code depends on | The run ends as `hard_stop` and a person has to look |

A stop in one source does not stop the other. A failed day is retried after 5, 10, 20 and 40 minutes, and the fifth failure moves it to `dead_letter`.

When a BDNS day comes back smaller than before, the old rows stay until the source confirms the lower count at least 12 hours later or a person accepts it. See [ingestion.md](ingestion.md).

## The gate and the results

Before filling, the run counts the current rows of each ledger. Afterwards it subtracts the rows it closed on purpose. If a ledger ends below that number, something was lost and the run fails.

| Result | Meaning | Publishes |
|---|---|---|
| `up_to_date` | everything planned was done | yes |
| `incomplete` | days are still pending, unprojected or stopped | yes |
| `failed` | a step broke or a ledger shrank | no |
| `hard_stop` | a source broke an assumption | no |
| `refused` | the schema does not match the code, or the configuration is incomplete | no |

An incomplete run publishes because its data is correct as far as it goes. The demo shows the result and the last loaded day next to the figures.

The command exits 0 after an up-to-date run that also published, 1 after any other finished run, 2 when it refused and 3 when the lock was held.

## Publishing the copies

The demo never reads the ingest database. Publishing makes a dump without privileges and without an unused table, and then:

- if the demo database is running, restores the dump beside the served one, compares the two, and swaps their names. The demo keeps answering until the swap. If a comparison or a rename fails, the old copy stays in place;
- replaces `boe_demo.dump`, which a new demo database is built from.

If the demo database is stopped, only the dump is replaced. Each destination leaves a row in `publications`. A failed publication does not undo the ingest.

## Alerts

The notice marks what is new since the previous run. It covers new quarantine causes, days in `dead_letter`, the same failure on two or more days, a source that stops on the same day in three runs, unprojected days, a shrunken ledger, inconsistent buyers or grantors, public bodies that need an entity kind, taxonomy problems, and failures of the backup, the copy or the publication.

Reports and events carry the class of an error and leave its message out, since a database message can quote a row.

## Running it on a Mac

The job `es.boe-agent.pipeline` starts at 09:00 and at login. Its script, under `deploy/mac/`, does the following:

- waits up to 300 seconds for Docker and the database;
- keeps the Mac awake and starts the container `boe-pipeline` from the image `boe-pipeline:pinned`, which holds one fixed commit;
- stops it after 21,600 seconds awake, about six hours, with 60 seconds to close;
- shows the notice in the Notification Center and keeps a log in `~/Library/Logs/boe-agent`.

| Exit code of the script | Meaning |
|---|---|
| 0, 1, 2, 3 | the command's own |
| 69 | Docker or the database did not answer |
| 124 | the deadline passed |
| 128 plus a signal | someone stopped it |

The environment file named by `BOE_PIPELINE_ENV_FILE` must have mode 600. The container connects as `boe_pipeline`, a role that reads, inserts and updates rows and cannot create, alter or delete anything. Installation is in the [deployment guide](../deploy/README.md).

## What each failure leaves

| Failure | State afterwards |
|---|---|
| The backup fails | No source was asked and no ledger row changed |
| BDNS blocks | BOE goes on. The BDNS days wait for the next run |
| The process is killed while filling | The day in progress is charged one attempt by the next run. No row is written in `runs` |
| A projection fails for one day | The day is kept with its reason and tried again next time |
| The restore or the comparison fails | The demo keeps the copy it had |
| Killed during the swap | The next run undoes it before anything else |
| `docker stop` gets no answer | The container's name stays taken and blocks later starts until someone removes it |

## Limits

- A run that dies before writing its row appears only in the script's log.
- The pipeline has no way to alert outside the Mac.
- Two runs on one day both repeat the 180-day sweep.
- The pipeline on AWS does not exist. The demo there receives a dump.

## Decisions

One command chains the steps, and the operating system starts it. A workflow engine was rejected: the queue in Postgres already gives claims, retries and leases, and an engine would be one more service to run.

BDNS gets the last 180 days again every day. A shorter window of 120 days was dropped after days between 123 and 180 days old were seen gaining records.

The pipeline refuses to run on a different schema and leaves migrations to a person, because an applied migration can never be edited again.

The copy is rebuilt beside the served one. Restoring over it was rejected, since the demo would be down for minutes and a failed restore would leave nothing.
