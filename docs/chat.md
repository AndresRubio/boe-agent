# Chat

The `/ask` page turns a question into one SQL query, runs it and shows the rows. It is right six or seven times in ten: of 40 new questions, whose author never saw the prompt, it answered 28, 23 of them at the first attempt. The page therefore presents the query as a draft to be checked, next to pages whose figures come from tested views.

The model writes the query and a short explanation. It never sees a row and never states a figure. All figures on the page come from Postgres.

## The path of a question

1. The question is limited to 500 characters and has to pass the quota.
2. The model receives the fixed instructions, the schema and 25 worked examples, and returns JSON with an explanation and the SQL, in that order. It may return no SQL when the data cannot answer.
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
| Compares a name or a department with `=`, `LIKE` or `IN`, where a search is needed | sent back | runs with a warning |
| Adds up the money of a lot once per awardee, through a join, in the query or in a subquery | sent back | runs with a warning |
| Puts grants and contracts in one column with `UNION` | sent back | runs with a warning |
| Adds a figure of grants to one of contracts with `+` | sent back | runs with a warning |
| Uses a value that does not exist in a closed list | sent back | runs with a warning |
| Uses a NIF (tax ID) that the question never gave | sent back | runs with a warning |
| Groups by the position of an aggregate | corrected, or sent back | runs with a warning |

The check on the money of a lot sends back every sum of `lot_amount` over a join with the awards, even when a filter leaves one awardee per lot and the figure is right. A join by the notice alone, an `OR` or a `CASE` undoes such a filter, and the check cannot tell. The message gives a form that adds each lot once: `contract_lots` alone, with its lots picked by a subquery. If the second attempt keeps a right query, it runs with a warning it does not deserve. The only exception is `represents_lot`, the mark of `v_award`. The check accepts it wherever it filters, even if an `OR` undoes it. It also misses an amount that a subquery computes before it is added up, such as `coalesce(lot_amount, 0) AS euros`.

An answer with no rows, or with only zeros and nulls, is marked as empty. That matters because a wrong filter looks the same as "there was no money".

## Roles and masking

| Role | Used for | Limits |
|---|---|---|
| `boe_demo_chat` | the model's SQL | 10 s per statement, 2 s waiting for a lock, 256 MB of temporary files, 16 MB of `work_mem`, 4 connections, no parallel workers |
| `boe_demo_pages` | the pages | 30 s per statement |
| `boe_demo_definer` | owns the masked objects | cannot log in |

The chat role sees only the schema `demo_chat`. It has 32 relations that repeat the project's tables and views, the seven flat ones the prompt shows, and search functions that look through the masked text. Every text column has the NIF of natural persons masked. The flat relations are written in `demo_flat`, a schema the chat cannot open, and `demo_chat` holds their masked copy. They join and group by the real NIF, because two persons can share a mask, and the rows of the totals and of the awards come out in the order of the masked one. `v_award` has its own copy there for the same reason: the database's view orders the awardees of a lot by the real NIF. The schema leaves out the row hashes, since a hash of the full row would let a reader confirm a guessed NIF. It also leaves out two money columns that invite wrong sums.

The coverage figures are read under their own limit of 30 seconds. If they do not arrive, the answer appears without them and says so.

## What the model is shown

The prompt describes 11 relations, and seven of them exist only for the model. Each has one grain and carries its own names and dates, so most questions need no join:

| Relation | A row is |
|---|---|
| `current_grants` | a current grant, with its grantor, beneficiary, call and award route |
| `contract_lots` | a lot of a contract notice, with the money of the lot |
| `contract_awards` | an awardee of a lot, with what it won alone |
| `grantor_totals`, `beneficiary_totals`, `buyer_totals`, `awardee_totals` | an organisation, with the totals of all its grants or contracts |

The other four are the overlap between the two ledgers, the month-end figures, the publication delay and the coverage. The chat role can still read the rest of `demo_chat`, which the reference queries of the evaluation use, but the prompt does not mention it.

`awardee_totals` and any ranking of awardees leave out the awards whose notice gives no usable NIF. In January and February 2025 they are 165 of 1,648, with 305.9 million euros won alone: 78 give no NIF and 87 give one that BOE printed masked. A search by name does find them. It can also bring in a UTE that carries the name of one of its members.

Asked for the largest contract and who won it, the chat ranks by `own_amount`, which is empty in a lot that several awardees share, and it does not say that it left those out. In January and February 2025 it answers 149.4 million euros, and the largest lot is one of 190 million shared by 26 awardees. Four of the five largest lots are shared. The data quality card under the answer gives the money in shared lots, 705.2 of 2,029.8 million euros, without linking it to the ranking. Asked for the largest lot, without the winner, the chat has ranked by the lot's money. [How it is evaluated](#how-it-is-evaluated) tells what was tried against this.

Beneficiaries are counted by `beneficiary_id`, BDNS's own number, because some have no NIF: 85 of the 58,620 of January and February 2025. A search by name goes by the NIF and does not find those. A buyer's NIF is put in capitals, since the gazette wrote one of them both ways and it came out as two buyers. The metric behind `/metrics` still shows those two. A notice without lots has `-` as its lot, so that joining the two contract relations keeps it.

The totals of grantors, beneficiaries and buyers read the stored figures, so they are as old as the copy.

The flat relations add no information. A contract's subject and budget, the size of the company and the bids it received stay out of the chat, so it cannot answer questions about them. Showing them is an [open decision](status.md#open-owner-decisions).

## Prompt and model

The prompt is baked into an Ollama model, and the model's name ends with the prompt's fingerprint: the first 12 characters of a SHA-256 over the instructions, the schema and the examples. The current one is `8491e7a547c4`. The web refuses to start if the model carries a different prompt.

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

Most questions are in Spanish. With English names alone, the model answered questions about "convocantes" (grantors) with the buyers of contracts. The last of the three has one more rule that says which English name each Spanish word stands for. `unseen4` is no longer blind, because this is its fourth prompt.

The flat relations came on 2026-12-30, and a code review the same day led to today's prompt. Same two months, same model:

| Slice | Before, `81f5f46e7994` | Flat relations, `758626389159` | Today, `8491e7a547c4` |
|---|---|---|---|
| development | 14/22, 16/22 | 15/22, 20/22 | 14/22, 18/22 |
| held_out | 5/10, 5/10 | 8/10, 8/10 | 8/10, 8/10 |
| unseen | 2/10, 2/10 | 8/10, 8/10 | 8/10, 8/10 |
| unseen2 | 3/10, 3/10 | 8/10, 8/10 | 8/10, 8/10 |
| unseen3 | 4/10, 5/10 | 6/10, 6/10 | 7/10, 7/10 |
| unseen4 | 2/25, 4/25 | 11/25, 12/25 | 13/25, 13/25 |
| unseen5 | 8/40, 10/40 | 21/40, 24/40 | 21/40, 25/40 |
| unseen6, blind | not scored | 22/40, 27/40 | 23/40, 28/40 |

`unseen6` is the fair measure of today's prompt. Its 40 questions, 32 of them with an answer in the data, were written after the review by an author who saw neither the prompt nor the earlier questions, and the prompt has not changed since they were scored. Today's prompt and the one before differ by one question there, so the fixes of the review neither raised nor lowered the score. They were made because the relations gave some wrong figures.

The scores above come from January and February 2025, and the demo holds 2025 and 2026. On 2026-12-31 the same 20 plain questions, ten on contracts and ten on grants, were asked about each year with today's prompt. The model wrote no SQL for 12 of the 20 about 2026, often saying that the year is in the future, and it wrote SQL for all 20 about 2025. Two additions were tried on those 40 questions, and neither is in the prompt:

| Beside the question | No SQL for 2025 | No SQL for 2026 |
|---|---|---|
| Nothing, as today | 0/20 | 12/20 |
| The loaded dates | 4/20 | 16/20 |
| Today's date | 0/20 | 0/20 |

This counts refusals only. Nobody checked whether the SQL was right.

`unseen5` was written the same way for the flat relations. The first version scored on it, `dcc89d2784e6`, got 23 at the first attempt and 25 with the retry. A review then found that an awardee searched by its NIF loses the contracts that give none. `758626389159` fixed that by searching the written name, so its 24 is a second look at the same questions. The change was made for the figures, and no rule or example was written from those answers.

The first four slices were read while the prompt was changed, so their gain is flattered. `unseen3` and `unseen4` were only counted. Across them, three nearly equal prompts got 21, 17 and 18 of 35 with the retry, so a difference of four questions between two prompts says nothing.

With the flat relations, the wrong answers of `unseen5` that show rows went from 23 to 16, and the questions without an answer in the data that still got SQL from 4 to 3, of 8. In `unseen6` today's prompt gives 11 wrong answers with rows, and SQL for 4 of the 8 questions without an answer. In `unseen4` those are still 4 of 5: when a column looks close to what is asked, the model uses it. The median answer took 3.6 seconds in `unseen5`, against 4.9 before.

These were tried the same day over the first four slices (52 questions, first attempt and then retry), each on top of the one it is compared with:

| Change | Without it | With it | Kept |
|---|---|---|---|
| Flat relations and rules written for them | 24, 26 | 32, 34 | yes |
| How to count in each description, awardee totals, and 22 examples where there were 11 | 32, 34 | 37, 44 | yes |
| The explanation before the SQL | 39, 42 | 41, 45 | yes, for a gain of 1 to 3 questions in each of three pairs |
| The columns of the relation sent back with a Postgres error | 41, 45 | 41, 45 | no |
| A retry when the query finds nothing | 41, 45 | 41, 45 | no |
| The Spanish word for each thing in the descriptions, and a longer rule on what the data lack | 41, 45 | 40, 43 | no |
| The loaded dates beside the question | 41, 45 | 41, 45 | no |
| An awardee searched by its written name, where `search_awardees` gave its NIF | 41, 45 | 39, 44 | yes, because it finds the contracts without a NIF |
| The most repeated of five answers, on development only | 16, 20 of 22 | 16, 20 of 22, five times slower | no |
| The model's own thinking, on 42 questions | about the same | medians of 9 to 27 seconds | no |

On 2026-12-31 another prompt, `275b81aff291`, was tried so that the largest contract would be the lot with the most money. Its example ranked `contract_lots` and listed every winner in a subquery, and a new rule said that `own_amount` leaves out the shared lots. It answered that question well. Over the seven slices before `unseen6`, 127 questions, it got 78 at the first attempt and 87 with the retry, where today's prompt gets 79 and 87. It gained three and two in `development`, stayed level in `held_out`, and lost four and two in the five `unseen` ones. One of the lost answers added up a buyer's lots through a join like the one in the example. It was not kept, and `unseen6` was not spent on it. A relation that carries the winners of each lot, so that no join is needed, has not been tried.

For the same 20 answerable questions, the ordinary pages held every figure asked for in 11, and part of it in one. That is why the page points there.

Wrong answers rarely look wrong. With an earlier prompt, 40 of 48 failed answers that carried SQL returned rows, and 13 of those had found nothing.

## Model choice

An earlier prompt was run on three models on 2026-10-06, with 20 development questions and 10 held out:

| Model | Development, first / retry | Held out, first / retry |
|---|---|---|
| gemma4 | 13/20, 14/20 | 5/10, 5/10 |
| qwen2.5-coder 7b | 9/20, 11/20 | 3/10, 4/10 |
| qwen2.5-coder 3b | 6/20, 6/20 | 4/10, 4/10 |

On 2026-12-30 `nimble:9b-q4_K_M` got 42 and 46 of the 52 questions of the first four slices with prompt `dcc89d2784e6`, where `gemma4` got 41 and 45. Its median answer took 3.8 seconds against 2.7, so the model stayed.

The small AWS instance cannot hold `gemma4`. There, qwen2.5-coder 3b with prompt `27f0f04ff1fd` scored 8/22 and 10/22 on the development slice on 2026-10-25, with a median of 44.2 seconds. LFM2.5 with 1.2B parameters scored 0/22 on 2026-10-27. Neither has been scored with today's prompt.

## Tracing

With `BOE_TRACES_ENDPOINT` set, each model call sends its prompt, its raw answer and its token counts to a local Phoenix. The text is not masked, so tracing is for development and evaluation and stays off wherever visitors type.

## Decisions

The chat stays, labelled as a draft. Two rounds of prompt wording raised the development score and left the unseen ones where they were. Giving the model simpler relations raised both. A stronger model or more pages are the options left, and they are open in [status.md](status.md#open-owner-decisions).

The flat relations live in `demo_roles.sql` and not in a migration. They are part of what the demo copy exposes, like the masks, and the ingest database has no use for them.

Masking happens in the database. Masking on the page alone was rejected, because the model could still filter or total by a person's NIF.

The model keeps writing an explanation, although leaving it out made answers 26 to 45% faster. With so many answers wrong, the explanation helps a reader notice.

A local model was chosen over a hosted one to keep questions on the machine. The model sits behind one interface, so another can replace it.
