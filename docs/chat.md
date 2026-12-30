# Chat

The `/ask` page turns a question into one SQL query, runs it and shows the rows. It is right in a small minority of cases: on its last blind set it answered 3 of 25 questions at the first attempt and 5 of 25 with its retry. The page therefore presents the query as a draft to be checked, next to pages whose figures come from tested views.

The model writes the query and a short explanation. It never sees a row and never states a figure. All figures on the page come from Postgres.

## The path of a question

1. The question is limited to 500 characters and has to pass the quota.
2. The model receives the fixed instructions, the schema and nine worked examples, and returns JSON with the SQL and an explanation. It may return no SQL when the data cannot answer.
3. The guard checks the text of the query.
4. The review looks for known mistakes.
5. Postgres estimates the cost. Above 10,000,000 planner units the query is refused.
6. The query runs in a read-only transaction and returns at most 200 rows.
7. The page adds the coverage figures of the ledgers that the query read.

There are at most two model calls within 120 seconds. The second gets the mistake, or Postgres' error cut at 400 characters. A query refused by the guard is not retried.

## Guard and review

The guard accepts one statement that starts with `SELECT`, `WITH` or an opening parenthesis. It refuses 31 function names, among them the ones that run SQL written inside a string or write to the server log. On the Mac the database roles are the real barrier and the guard is a second one. On Amazon RDS an administrator cannot revoke those system functions, so there the guard is the only barrier for them.

The review knows the mistakes the model has made:

| Mistake | First attempt | Second attempt |
|---|---|---|
| Adds a contract lot once per awardee | sent back | runs with a warning |
| Compares a name with `=` or `LIKE`, where the search functions are needed | sent back | runs with a warning |
| Puts grants and contracts in one column with `UNION` | sent back | runs with a warning |
| Uses a value that does not exist in a closed list | sent back | runs with a warning |
| Uses a NIF (tax ID) that the question never gave | sent back | runs with a warning |
| Groups by the position of an aggregate | corrected, or sent back | runs with a warning |

An answer with no rows, or with only zeros and nulls, is marked as empty. That matters because a wrong filter looks the same as "there was no money".

## Roles and masking

| Role | Used for | Limits |
|---|---|---|
| `boe_demo_chat` | the model's SQL | 10 s per statement, 2 s waiting for a lock, 256 MB of temporary files, 16 MB of `work_mem`, 4 connections, no parallel workers |
| `boe_demo_pages` | the pages | 30 s per statement |
| `boe_demo_definer` | owns the masked objects | cannot log in |

The chat role sees only the schema `demo_chat`. It has 32 relations that repeat the project's tables and views with the NIF of natural persons masked in every text, plus search functions that look through the masked text. It leaves out the row hashes, since a hash of the full row would let a reader confirm a guessed NIF. It also leaves out two money columns that invite wrong sums.

The coverage figures are read under their own limit of 30 seconds. If they do not arrive, the answer appears without them and says so.

## Prompt and model

The prompt is baked into an Ollama model, and the model's name ends with the prompt's fingerprint: the first 12 characters of a SHA-256 over the instructions and the examples. The current one is `81f5f46e7994`. The web refuses to start if the model carries a different prompt.

Settings: temperature 0, 8,192 tokens of context, at most 512 tokens of output, and a JSON schema that the output has to follow. The model stays in memory. The demo runs `gemma4` (8.0B parameters, Q4_K_M) through a local Ollama, and no question leaves the machine.

## Quotas

One question reaches the model at a time, and another one meanwhile gets a 503. An address can ask 6 per minute, and everyone together 500 per UTC day; above that the answer is a 429. `BOE_DEMO_QUESTIONS_PER_MINUTE` and `BOE_DEMO_QUESTIONS_PER_DAY` change the limits. Behind a proxy, `BOE_DEMO_IP_HEADER` names the header with the visitor's address, and the proxy has to overwrite that header.

## How it is evaluated

`evaluate_questions` sends each question through the same path a visitor uses. It compares the rows with those of a reference query. A question that the data cannot answer counts as right only when the model writes no SQL. Adding both ledgers counts as wrong whatever the total.

The questions are in `src/boe_agent/data/demo_questions.csv`, in slices. The honest slices are the blind ones, whose author had never seen the prompt. The others were seen while the prompt was being improved. A slice is scored once per prompt.

Scores of `gemma4` with prompt `27f0f04ff1fd`, on a copy holding January and February 2025, measured by 2026-10-19:

| Slice | First attempt | With the retry |
|---|---|---|
| development | 14/22 | 18/22 |
| held_out | 4/10 | 5/10 |
| unseen | 4/10 | 4/10 |
| unseen2 | 3/10 | 3/10 |
| unseen3, blind | 4/10 | 4/10 |
| unseen4, blind | 3/25 | 5/25 |

In `unseen4`, 20 questions had an answer and the chat got 1 at the first attempt and 3 with the retry. The other two hits were questions it rightly declined, of five. The median answer took 10.4 seconds and the longest 45.5.

The rename to English changed the prompt, so three prompts were scored on the same two months, on 2026-12-29 and 2026-12-30. Each cell gives the first attempt and then the retry:

| Slice | Spanish names, `a4e4116658fd` | English names, `dff07ba652ba` | English names and vocabulary, `81f5f46e7994` |
|---|---|---|---|
| development | 15/22, 17/22 | 9/22, 13/22 | 14/22, 16/22 |
| held_out | 4/10, 5/10 | 4/10, 5/10 | 5/10, 5/10 |
| unseen4 | 2/25, 3/25 | 2/25, 4/25 | 2/25, 4/25 |

Most questions are in Spanish. With English names alone, the model answered questions about "convocantes" (grantors) with the buyers of contracts. The last prompt, in use today, has one more rule that says which English name each Spanish word stands for. `unseen4` is no longer blind, because this is its fourth prompt.

For the same 20 answerable questions, the ordinary pages held every figure asked for in 11, and part of it in one. That is why the page points there.

Wrong answers rarely look wrong. Of 48 failed answers that carried SQL, 40 returned rows, and 13 of those had found nothing.

## Model choice

An earlier prompt was run on three models on 2026-10-06, with 20 development questions and 10 held out:

| Model | Development, first / retry | Held out, first / retry |
|---|---|---|
| gemma4 | 13/20, 14/20 | 5/10, 5/10 |
| qwen2.5-coder 7b | 9/20, 11/20 | 3/10, 4/10 |
| qwen2.5-coder 3b | 6/20, 6/20 | 4/10, 4/10 |

The small AWS instance cannot hold `gemma4`. There, qwen2.5-coder 3b with prompt `27f0f04ff1fd` scored 8/22 and 10/22 on the development slice on 2026-10-25, with a median of 44.2 seconds. LFM2.5 with 1.2B parameters scored 0/22 on 2026-10-27.

## Tracing

With `BOE_TRACES_ENDPOINT` set, each model call sends its prompt, its raw answer and its token counts to a local Phoenix. The text is not masked, so tracing is for development and evaluation and stays off wherever visitors type.

## Decisions

The chat stays, labelled as a draft. Two rounds of prompt work raised the development score and left the unseen ones where they were, so a third round was rejected. A stronger model or more pages are the options left, and they are open in [status.md](status.md#open-owner-decisions).

Masking happens in the database. Masking on the page alone was rejected, because the model could still filter or total by a person's NIF.

The model keeps writing an explanation, although leaving it out made answers 26 to 45% faster. With most answers wrong, the explanation helps a reader notice.

A local model was chosen over a hosted one to keep questions on the machine. The model sits behind one interface, so another can replace it.
