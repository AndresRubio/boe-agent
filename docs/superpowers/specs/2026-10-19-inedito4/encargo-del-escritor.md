# The brief the writing agent received

Sent as-is to a separate Opus agent (general-purpose, model `opus`) on 2026-10-19. It is the only text the agent saw
besides the database and its own working folder.

---

You are writing a blind evaluation set of 25 questions in Spanish for a text-to-SQL chat over Spanish public spending data. You must work blind: you may look ONLY at the database described below and at your own working folder. That is the whole point of the task, so the rules on what you may touch are strict.

## What you may and may not touch

- Your working folder: `/private/tmp/claude-501/-Users-autobot-Desktop-projects-boe-agent--claude-worktrees-nervous-pike-0afa4f/3442536b-62ae-43cb-b521-53a661c24b0e/scratchpad/inedito4/`. Write all scripts and outputs there.
- The database: PostgreSQL at `postgresql://boe_demo_chat:boe_demo_chat@127.0.0.1:55442/boe`, as the role `boe_demo_chat` only. Always open read-only transactions (`conn.read_only = True` in psycopg) and never try to write, create, or change settings beyond the session. Do not try other roles, passwords or ports.
- Python: run your scripts with `/Users/autobot/Desktop/projects/boe-agent/.claude/worktrees/nervous-pike-0afa4f/.venv/bin/python -I <your_script.py>` (psycopg 3 is installed). Run them with your working folder as the current directory. There is no `psql`.
- FORBIDDEN: reading, listing, searching or running git in anything under `/Users/autobot/Desktop/projects/boe-agent/` (the repository and its worktrees), except running the Python binary above. No `cat`, `ls`, `grep`, `find`, `head`, `git`, Read, Glob or Grep there. Do not look at any earlier question sets, prompts or example files anywhere. Do not search the web. If you think you need something from the repository, do without it and say so in your report.

## The data

The database holds two Spanish public ledgers for January and February 2025 only, and they are never added together:
- grants (subvenciones) from BDNS, the national grants database;
- public contracts from the BOE (Boletín Oficial del Estado), section 5A award announcements.

The chat role reads a schema `demo_chat` (its `search_path`). Discover what it holds yourself from `information_schema` and `pg_catalog` (relations, columns, types, and any `COMMENT`s via `obj_description`/`col_description`), and by querying the data. Some columns are deliberately not readable by this role; work with what it can read. Natural persons' identifiers are masked; never write a question about a named individual person.

## What to write

Exactly 25 rows, ids `i31` to `i55`, all with `tramo` = `inedito4`:
- 20 answerable questions (any ids among i31 to i55), each with a reference SQL;
- 5 questions that this database cannot answer, with an empty reference. These should be things a real user might plausibly ask about these grants or contracts, where you have checked in the catalog that the needed data is not there (for example a fact the sources do not publish or the role cannot read). Make each one clearly unanswerable from these relations, not a borderline case. Notes say what is missing and how you checked.

Write the questions the way a journalist, a council clerk or a curious citizen would ask a chat, in natural Spanish, never naming tables or columns. Cover a varied spread: both ledgers; lookups of one organisation by name or by NIF; counts, sums, averages, top-N rankings; by month; by region or level of administration; by awarding body or ministry; by kind of contract or procedure; by grant instrument or programme; Jan vs Feb comparisons; joint ventures (UTE) or spelling variants where the data has them; a few that need two relations joined. Mix easy and hard ones; do not tune them for or against any model. Each question must pin down what is counted and summed so a careful analyst would write the same query: which ledger, which month(s), which money figure (for grants, say "ayuda equivalente" or describe it, since that is the authoritative grant amount where it exists; for contracts, say which amount if there are several), whether a joint venture counts, etc. Avoid questions whose answer depends on a choice the wording leaves open.

## How the answer is scored (so you know what a reference must look like)

The chat writes one SQL query; the scorer runs the reference and the chat's query on this same database as this role, then compares:
- the two results must have the same number of rows;
- each column of the reference must match a different column of the chat's result, compared as a multiset of values, with numbers rounded to the row's `decimales`; the chat may return extra columns;
- rows are compared as a multiset, or in order when `orden` is `sí`;
- a question with an empty reference is right only if the chat declines to write SQL.

So a reference returns exactly the columns the question asks for and nothing a fair answer would leave out or add as a separate row (no id columns the question does not ask for, no total row). For top-N, check that rows N and N+1 do not tie on the ranking value; if they tie, change N. Use `orden` = `sí` only when the question asks for an order that matters. Use `decimales` 2 for money; 2 is fine for counts too. Every reference must return at least one row and must be deterministic.

## Verify every reference twice

Run every reference SQL twice as `boe_demo_chat`, each in its own read-only transaction, and confirm both runs return the same non-empty rows. Also sanity-check each one: look at the rows, check the joins do not multiply rows, check spelling variants of a name you filter on (search with ILIKE first and decide which rows the question means), and check the result answers the question as worded. Keep each reference under 10 seconds.

## Output, in your working folder

1. `inedito4.csv`: UTF-8, header exactly
`"id","tramo","pregunta","sql_referencia","orden","decimales","notas","sql_prohibida"`
then the 25 rows, every field in double quotes (a double quote inside a field is doubled), `orden` is `sí` or `no`, `decimales` an integer, `sql_prohibida` always empty, `sql_referencia` empty for the 5 unanswerable ones. `notas` in Spanish: what the reference counts and why, the traps (spellings, UTEs, which amount), and the figures the reference returns (for example "11 contratos y 10.551.044,34 euros"). Keep each SQL on one line.
2. `verificacion.txt`: for each answerable id, the row count and the full rows of run 1 and run 2 (or a sha256 of the rows when there are many), and "iguales" or "distintas".
3. `informe.md`: a short report: how you explored the schema, any doubts about a question, and an honest list of every file or command you used outside your working folder (there should be none except the Python binary and the database).

Finish with a reply listing the 25 ids with one line each (question, number of rows), and anything you were unsure of.
