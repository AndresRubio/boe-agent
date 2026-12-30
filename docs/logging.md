# Event log

Every command writes a log of events to stderr, one JSON object per line. The report a person reads goes to stdout and is unchanged by the log. Nothing is written to a file by the program; Docker, the pipeline's script or the shell keeps the stream.

`BOE_AGENT_LOG_LEVEL` sets the lowest level that is written.

## Format

| Field | Content |
|---|---|
| `ts` | UTC time |
| `level` | `INFO`, `WARNING` or `ERROR` |
| `logger` | the module that emitted it |
| `event` | the name, as in the catalogue |
| `component` | the command that is running |
| `execution` | 12 hexadecimal characters, the same in every line of one process |

The fields of the event follow. With `execution` you can go from a failed day to the HTTP requests behind it.

A module emits with `logging.getLogger(__name__).info("event.name", extra={"fields": {...}})`. Only an entry point configures the output, through `event_log`, so importing the library prints nothing. `--help` emits no events, except in `web`.

## Catalogue

### Every command

| Event | Level | Main fields |
|---|---|---|
| `command.start` | INFO | process id, arguments of dated commands |
| `command.end` | INFO on 0; WARNING on a held lock, SIGTERM or Ctrl-C; ERROR otherwise | `exit_code`, `seconds` |
| `command.exception` | ERROR | class of the exception |

### HTTP

| Event | Level | Main fields |
|---|---|---|
| `http.response` | INFO | host, path without query, status, bytes, milliseconds, time spent waiting for the pace |
| `http.retry` | WARNING | reason, attempt, wait |
| `http.exhausted` | ERROR | reason, attempts |
| `http.stopped` | ERROR on a block, WARNING on the cap | reason, host, path, requests sent |

After `http.stopped` that client sends nothing more.

### Ingestion and projection

| Event | Level | Main fields |
|---|---|---|
| `sweep.day` | INFO; WARNING on failure or an incomplete day | source, day, counts, outcome |
| `sweep.range` | INFO; WARNING if incomplete | source, summary, completeness |
| `queue.job` | INFO when done; WARNING when failed or given back; ERROR on `dead_letter` | source, day, state, attempts, error cut at 400 characters |
| `projection.window` | INFO | source, day, rows read, new, corrected, quarantined |
| `projection.window_failed` | ERROR | source, day, class of the error |
| `projection.empty` | INFO | day, outcome |
| `projection.stopped` | ERROR | source, day, reason |
| `projection.range` | INFO; WARNING if a day failed | source, range, summary |

### Pipeline

| Event | Level | Main fields |
|---|---|---|
| `pipeline.step` | INFO | step, source, seconds and the step's counts |
| `pipeline.end` | INFO | result, whether it published, number of new alerts |

### Web and chat

| Event | Level | Main fields |
|---|---|---|
| `web.ready` | INFO | model, prompt fingerprint, tokens, limits, seconds to start |
| `web.request` | INFO; ERROR on 5xx | method, route template, status, milliseconds |
| `web.error` | ERROR | route, class of the exception |
| `web.reload` | INFO | what changed in the copy, seconds |
| `web.reload_failed` | WARNING | step, class of the exception, wait before the next check |
| `chat.question` | INFO when it found something; WARNING otherwise | masked question and SQL, result, rows, attempt, reviews, caveats, ledgers, seconds, model |
| `chat.rejection` | WARNING | reason (too long, no model, busy, or one of the two quotas), status |

## What is never logged

- a database row
- the query string of a visitor's request
- the visitor's address
- a Postgres message, since it can quote a row
- a natural person's tax ID, an email address, a Spanish phone number or an IBAN, when it is written in a form the mask recognises

A question is logged with those last four masked. A personal name typed into the chat stays in the log, because nothing recognises names reliably. Whether to keep the text of questions at all in a public deployment is an open decision in [status.md](status.md#open-owner-decisions).

One leak of a lesser kind is known: the `error` text of `queue.job` and `sweep.day` can contain the full address of a request to BDNS or BOE. Those addresses carry dates and page numbers.

## CloudWatch

On AWS, the log of the web container can be sent to the group `/boe-demo/web`, which keeps 90 days. The [AWS guide](../deploy/aws/README.md) has the commands.

- `demo.sh cloudwatch` turns it on or off.
- Docker's `awslogs` driver sends it without blocking, with a 1 MB buffer. If CloudWatch is slow, lines are lost and the page still answers.
- Five saved queries cover questions, requests, errors, refusals and starts.
- The database's log stays out. It can hold the chat's SQL without a mask.

A request line takes about 245 bytes and a question line 654 on average. At the chat's daily limit that is an estimated 16.2 MB a month. None of this has run on AWS yet.

## Decisions

The log goes to stderr. A log file was rejected, because each environment already has a way to keep a stream and a file would need rotation inside the program.

The events carry the class of an exception. Full messages would be easier to debug and were rejected, since Postgres quotes values in its errors.

Shipping only the web container's log was chosen over an agent that collects everything. An agent would also have picked up the unmasked SQL.
