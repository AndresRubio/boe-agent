# Storage

Everything lives in one Postgres database, in three levels. L0 holds what the sources sent. L1 holds the ledgers, parsed and versioned. The rest is derived and can be rebuilt from L1.

There are two ledgers: `grants`, from the BDNS register, and `contracts`, from the BOE gazette. They are never added together. A grant and a contract are different facts, and one euro can appear in both.

| Level | Tables | Written by |
|---|---|---|
| L0 | `l0_pages`, `l0_documents` | The download |
| L1 | `grants`, `contracts`, `quarantine`, `contract_quarantine`, the eight taxonomies | The projection, or the taxonomy load |
| Derived | `entities`, `grantors`, `buyers` and their spelling tables, `call_routes` | Recompute commands. See [dimensions](dimensions.md) |
| Control | `daily_counts`, `boe_observations`, `work_queue`, `projected_snapshots`, `accepted_shrinkages`, `runs`, `run_sources`, `publications` | [Ingestion](ingestion.md) and the [pipeline](pipeline.md) |

## L0, one store per source

The two sources need opposite treatment, so each has its own table.

`l0_pages` holds BDNS pages after natural persons have been removed ([why](scope-and-privacy.md)). A page is therefore not the original bytes. It is stored as canonical JSON, with sorted keys and the records in their original order, next to the number of records dropped and the total declared.

`l0_documents` holds BOE summaries and notices exactly as received.

Both add a row only when something changed. Saving identical content issues no write at all. An old row stays, so L0 is the history of what each source said and when.

To read a BDNS day, the code takes the page size and total of the newest observation and keeps the newest copy of each page. It then requires that:

- the pages are contiguous
- they declare one total and add up to it
- no page is older than the last change of total

If any condition fails the day counts as not covered. Pages from two different walks are not mixed.

## L1, append only

A current row has `valid_to IS NULL`. A change closes that row and inserts another. Nothing is deleted: a record that disappears from the source has its last version closed, which this project calls a tombstone. An unchanged record issues no SQL.

Each version carries its origin: `source_url`, `parser_version`, `ingested_at`, `valid_from` and `valid_to`.

### Grants

The key is the BDNS `id`, unique among current rows. Two hashes tell apart the reasons for a difference:

| `content_hash` (source record) | `row_hash` (parsed row) | State |
|---|---|---|
| Same | Same | Unchanged |
| Different | Any | Corrected by the source |
| Same | Different | Reparsed: our parser changed |

Without the second hash, a parser fix would find the same source content and leave the wrong row in place.

A day is one transaction. New versions, quarantine and tombstones are committed together or not at all, and the tombstones go last.

### Contracts

The key is the notice, the lot and the awardee. The awardee is identified by tax number, or by the published name when the number is missing or masked. Lots awarded to several companies have one row for each.

`contracts` has a `row_hash` and no `content_hash`. To tell a correction from a parser change, the code compares the time of the stored document with the start of the current version. Each contract commits on its own, so a rejected lot does not undo the others.

An awardee that is no longer in the notice has its row closed. This does not happen in a lot where a row was rejected, since the missing awardee may be the rejected one.

`contracts` has no foreign key to the entities. The BOE can be loaded first, and the coverage figures count what has no match.

## Quarantine

A record that cannot be stored goes to `quarantine` or `contract_quarantine`. The row holds the reason and the L0 coordinates of the record. It never holds a copy of the content.

| Grants | Contracts |
|---|---|
| `unknown_instrument`, `missing_required_field`, `invalid_type`, `invalid_date`, `value_out_of_range` | `unreadable_xml`, `no_awardees`, `no_amount`, `inconsistent_contract` |

An open row has `resolved_at IS NULL`. There is one open judgement per record: projecting the day again closes the ones that no longer apply and reopens any that came back. After a parser fix, `project --reprocess-quarantine` projects again the days that hold open rows, without using the network.

Quarantined records are part of the denominator of the coverage figures. See [coverage and metrics](coverage-and-metrics.md).

## Where rows are updated in place

- `work_queue`, whose rows are locks and counters and not something a source published.
- Derived tables, which are rebuilt by upsert. Their history is the history of the ledger.
- Stored figures, the materialized views whose name starts with `mv_`. Only a migration or a database restore fills them.

A quarantine row is also updated once, when it is resolved or reopened.

## Constraints as a second check

The database repeats the rules the code enforces: no mask character in a grant's recipient, amounts that are finite and not negative, dates in ISO form, status words from a closed list. A `numeric` column accepts `NaN`, and one `NaN` would turn every sum into `NaN`, so the amount checks exclude it by name.

When the database refuses a row, the code separates two cases. A constraint about the source's data sends the record to quarantine. A constraint about our own values is a bug, and the error is raised.

## Migrations

Files are named `NNNN_*.sql` and applied in filename order. Each file and its row in the `migrations` table commit together.

The table stores the sha256 of the whole file, comments included. If an applied file is edited or missing, the next run raises `AlteredMigration` and applies nothing. A change to the schema is always a new file. A test also pins the hash of every file already applied to the main database ([testing](testing.md)).

Files 0001 to 0048 are written in Spanish and frozen. They create tables such as `concesion` and `contrato`. File 0049 renames every table, column and view to English, and with them the stored status words, error names and alert keys. Free text already stored, such as the notes of a quarantined record, stays in Spanish, and so do parser versions such as `anuncios_l1/8`. To see an object as it is today, read its last definition and then its new name in 0049. File 0050 adds an index on the NIF of the current grants, which the dossier reads through.

Commands that write apply pending migrations first. Read-only commands never do: they check that the tables they need exist and name the missing ones. [Commands](commands.md) says which is which.

## Decisions

There are two raw tables. One shared table was rejected. BDNS must be redacted before it is stored and the BOE must stay byte for byte, and a page of a query and a published document have different keys.

Versions are closed and kept. Overwriting was rejected because BDNS gives no modification date. The closed versions are the only evidence that a public body changed a grant.

There is no constraint against overlapping version dates. The unique index on the current row already prevents the harmful case, two current versions of one record.

Applied migrations stay in Spanish. Translating the old files was rejected because it would change their checksums, and databases that already applied them would refuse to run. One renaming file keeps both true.

There is no ORM. The queries depend on Postgres features such as partial indexes, `SKIP LOCKED` and generated columns, and plain SQL shows what runs.
