# Web demo

The demo shows the same figures as the commands in a browser, with a chat beside them. It is a FastAPI application that reads a restored copy of the database and never writes to it. It was built for one person showing it on a shared screen, listens on 127.0.0.1 only, and has no accounts. The interface is in English, and the chat also takes questions in Spanish.

To start it, follow the [deployment guide](../deploy/README.md).

## Pages

| Route | What it shows |
|---|---|
| `/` | what is loaded: swept days and summary completeness per month, and how fresh the copy is |
| `/coverage` | the output of `coverage` |
| `/metrics` | the output of `metrics` |
| `/delays` | the output of `delays` |
| `/search?q=` | the output of `search` |
| `/dossier?q=`, `/dossier/{nif}` | one recipient by name or by NIF (Spanish tax ID) |
| `/ask?q=` | the chat, with three example questions, explained in [chat.md](chat.md) |

`/coverage` and `/metrics` take a period, as `?since=2025-01&until=2025-03`. `until` without `since` is an error.

| Answer | When |
|---|---|
| 400 | an invalid period or input |
| 404 | nothing matches |
| 429 | the chat quota is used up |
| 503 | the database does not answer, a query passes its limit, a table or permission is missing, or the chat is busy |

An error page names the class of the error and nothing more. A database message can carry a row.

## How a page is drawn

A page draws the lines that the command prints. The web runs the same reading code, takes the text and turns it into cards, tables and bars. A figure on the page is therefore the figure in the terminal, digit for digit, and a test can compare them.

This has a cost. The figures appear unformatted, some titles are the names of database views, and the web has to parse text that the commands had just built from data. A stranger will find `/metrics` hard to read. Changing it is in [status.md](status.md#next-steps).

Bars take their colour from the percentage already printed. For a figure that should be low, green is under 1%, amber under 10% and red above. For completeness the scale is reversed. Grey means that high or low says nothing about quality.

The pages have their styles inline, load nothing from other hosts and work without JavaScript. The only script tells the reader that the model is thinking.

## People on the pages

- The NIF of a natural person is masked the way BDNS masks it and is never a link.
- `/search` and `/dossier` refuse a text that could be a person's NIF, or that has seven digits in a row, before connecting. Otherwise a visitor could guess hidden digits and see which guess finds a row. This also refuses phone numbers and some dates.
- The NIF of a buyer has no link. Its dossier would show what it won, which is almost always nothing.
- Every run of spaces or line breaks in a typed text becomes one space. A line break used to let a crafted link draw a line that looked like a real figure.

The names of sole traders that BOE publishes do appear. The reasons are in [scope-and-privacy.md](scope-and-privacy.md).

## Freshness and reload

The header tells when the last pipeline run ended, its result and the last loaded day. It marks the copy as late when that day is more than two days back. If the copy has no run recorded, or the record cannot be read, it says that instead.

The pipeline replaces the database while the web is running. At most once a minute, a background thread compares three things: when the server started, which database is behind the name, and the latest run. If one changed, it reads again the values kept in memory: the block with the loaded period, the closed lists that the chat checks, and the NIFs of the buyers. After a failure it waits twice as long, up to 32 times the first wait, and the pages keep answering with what they had. A change of schema needs a restart.

## Limits

| Limit | Value |
|---|---|
| One statement of a page | 30 s |
| Reading the closed lists at start | 5 min |
| Memory of the database container | 2 GiB |
| Time the database may take to become healthy | 10 min before a failed check counts |
| Text of a question | 500 characters |
| Cell in a chat answer | cut at 500 characters |

Each request opens its own connection, and the endpoints are ordinary functions.

## Latency

`/metrics` and `/coverage` without a period read stored figures and are fast. `/delays` and `/dossier` read their coverage lines from the same stored figures and compute the rest on every visit: the delays of each month and grantor, and the totals of the recipient. The dossier finds the recipient's grants through an index on their NIF (migration `0050`). The other pages compute everything on every visit.

| Page | Time | Conditions |
|---|---|---|
| `/metrics`, no period | 2.4 to 3.0 s | 2026-12-28, load average 4 to 34 |
| `/coverage`, no period | 0.13 to 0.20 s | the same |
| `/metrics`, three months | 12.03 s | 2026-12-28, a test copy, load average about 3 |
| `/coverage`, three months | 4.51 s | the same |
| `/` | 0.6 s | 2026-12-27, load average 7 |
| `/search` | 1.9 s | the same |
| `/delays` | 3.3 to 6.4 s | 2027-01-01, load average 7 to 13 |
| `/dossier` of a large recipient, with the old grant query | 9.0 to 23.9 s | the same |

Before they read the stored coverage, `/delays` took 23.2 s and that dossier 38.9 s (2026-12-27, load average 7), and on a busy machine they answered 503. The low end of each range was measured from the host and the high end through the packaged web on port 8000 later the same day, when the same read from the host was also slower. What is left of the dossier's time is the recipient's own totals: on a copy without the index of migration `0050`, each of its three grant queries reads the whole table twice. With the index, those three queries took 0.03 to 0.14 s together for the same recipient in a test database holding the copy's grants and entities (2027-01-01). A freshly restored copy is also slow until its data is in memory.

## Decisions

The pages reuse the commands' text so that one definition of each figure exists. Two readers of the same view, one for the terminal and one for the web, were rejected because they would drift apart.

There is no JavaScript framework and no HTMX. A form that loads a full page is enough for one question at a time.

The demo reads its own copy. Reading the ingest database was rejected: a visitor's query would compete with a load, and the chat's role would live beside the originals.

Figures with a period are not stored. There are too many combinations, and the live views answer in seconds.

`/delays` and `/dossier` read the stored coverage. Keeping them live was rejected: the coverage view alone took 27.9 s on the demo copy against 0.01 s for its stored copy (2027-01-01), which left both pages at the 30-second limit. The copy is a restored dump, so its stored coverage matches the rows the rest of the page reads.

The dossier's grants are found from the key. The query used to work out the key of every current grant and then keep those of one recipient, which read the whole table and could use no index. It now starts from the NIF or the BDNS person id inside the key. Storing each recipient's totals was rejected: an index makes the live read fast enough, and a live figure is never older than the rows.
