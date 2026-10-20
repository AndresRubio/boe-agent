# Unit G1 — the chat's first batch of guardrails. Design, 2026-10-09

This unit builds what the research of 2026-10-08
([`2026-10-08-guardrails-chat-investigacion.md`](2026-10-08-guardrails-chat-investigacion.md))
ranked first and found to need no owner decision: items 1, 2, 3, 12 and 13 of its list, plus
the retry-text invariant it noted. Everything that needs a number or a policy from the owner
(the aggregation threshold K, AST validation and its dependency, unanswerable evaluation
questions, a second model turn, captcha, Prompt Guard) stays out and is listed in §5.

The chat's design is still `2026-10-01-demo-web-design.md` §5; this unit adds to it and
changes no figure, no prompt (the huella `3ef39f777eb8` stays) and no migration.

## 1. Measured first (5434, `boe_demo_chat`, 2026-10-09, read-only)

`EXPLAIN (FORMAT JSON)` total cost of the 30 reference queries of
`datos/preguntas_demo.csv` on the January–February 2025 copy: from 38 (p03) to 145,514
(p12, p28); median about 15,000. Pathological shapes a model can write: `concesion a,
concesion b` **124,961,094**; `concesion CROSS JOIN entidad` 71,017,876; the two ledgers
joined by NIF 420,166; `generate_series(1, 300000)` 3,000 (cheap for the planner and 300 MB
for the backend: the cost gate does not replace `temp_file_limit` and the row cap).

So a cap of 10,000,000 is 70× the costliest legitimate query today and 7× under the
cheapest cross join. A full year is about six times the rows, so the margin for a scan
stays above 10×. The planner's cost is not time (its own documentation says so): the cap is
generous on purpose and the role's `statement_timeout` of 10 s stays the real clock.

## 2. What is built

1. The cost gate (`pregunta/coste.py`, pure; `flujo.py`): after the pre-check and before
   the named cursor, `ejecucion.plan` runs and `coste.revisar(plan, coste_maximo)` reads the
   root's `Total Cost`. Over the cap → `resultado "cara"`, and the one shared retry gets the
   hint *la consulta es demasiado cara (coste estimado N, el máximo es M); escribe una más
   barata*. The plan already fetched is handed to `libros.libros_leidos` instead of a second
   `EXPLAIN`, which saves one round trip per answered question. A syntax or
   permission error now surfaces at the `EXPLAIN`, with the same retry it had.
   `BOE_DEMO_COSTE_MAXIMO` overrides the default (`0` disables the gate).
2. The retry text is bounded (`instrucciones.reintento`): the Postgres error handed back
   to the model is cut at 400 characters. Invariant written down: the model only ever sees
   its own output and Postgres' error text, never a row (design §5.1 already made that so;
   this names it).
3. A quota and one slot (`web/cupo.py`, pure, stdlib; `web/app.py`): per client address,
   at most `BOE_DEMO_PREGUNTAS_POR_MINUTO` (default 6) questions in a sliding minute; in
   all, at most `BOE_DEMO_PREGUNTAS_POR_DIA` (default 500) per UTC day; and one question
   at a time reaches the model: a second one while the slot is taken is answered at once,
   not queued. The slot is checked first and the quota inside it, so a 503 for a taken slot
   spends nothing. Over quota → 429 with `Retry-After`; slot taken → 503 with
   `Retry-After: 5`. Both are full pages in the chat's own template, with the question kept
   in the box. Once a day the addresses that did not come back are forgotten.
   The address is `request.client.host`, or the first value of the header named in
   `BOE_DEMO_CABECERA_IP` when a proxy in front is trusted (empty by default: a client
   cannot pick its own address). That proxy must **overwrite** the header with the address
   it sees, not append to what the client sent: with an appending proxy the client's own
   first value is read and it can change address at will (the day and the slot still
   hold); `LEEME.md` says so. Only `/preguntar` with a question that would reach the model
   is counted: an empty form, an over-long question, a demo without a model or a copy that
   does not answer (the 503 comes before the quota) costs nothing.
4. The chat role's connections (`roles_demo.sql`): `CONNECTION LIMIT 4`,
   `lock_timeout = '2s'`, `max_parallel_workers_per_gather = 0`. With one slot the chat
   needs one connection; four leave room for the evaluator next to the app.
5. The masking objects have an unprivileged owner (`roles_demo.sql`): a new
   `boe_demo_definidor` role, `NOLOGIN`, owns every view and function of `demo_chat`. A
   view runs with its owner's rights and a `SECURITY DEFINER` function with its owner's:
   until now both were the superuser's. It holds only what those need: `SELECT` on each
   `public` relation a chat view tapa (granted in the view loop, whole or the two columns of
   `l0_documentos`), `SELECT` on `public.contrato` (read by `buscar_adjudicatarios`),
   `USAGE` on both schemas and `EXECUTE` on the seven functions of the list (the generated
   block). Not `l0_paginas`, not the pages' list: a test checks it
   is a member of no role and cannot read L0 text. The file starts it from zero on every
   run (`REVOKE ALL` on `public`, as for the chat role, before granting again), so a grant
   from an earlier version or a relation that left the chat's list does not survive a
   re-run; tests enumerate its `public` grants against the lists and re-run the file.
6. The question is masked on the way back and in the log (`preguntar.html`,
   `web/app.py`, `comandos/web.py`): the box, the card's heading and the JSON line on stdout
   pass through `enmascarar_personas`; uvicorn's access log, which prints the URL with `q`,
   is off (the app prints its own line). The URL itself keeps the question (DW-15: an answer
   stays linkable); that is the owner's call to revisit, noted in §5.
   *(2026-10-20: the JSON line now goes to stderr as `chat.pregunta`, masked the same way;
   [`2026-10-20-registro-design.md`](2026-10-20-registro-design.md).)*

## 3. What does not change

The prompt, the examples, the huella and the scores (§44); the pre-check (the role is still
the guard); `MAXIMO_FILAS`; the pages. The evaluator goes through `flujo.preguntar`, so the
model's SQL meets the same gate there, with the same `BOE_DEMO_COSTE_MAXIMO` (the reference
queries, read with `leer_todo`, do not): a `"cara"` answer scores as a miss, which is what
the demo would show.

## 4. Tests (the seams)

- `coste.revisar`: pure, on plan JSON literals.
- `flujo.preguntar`: a cross join under a tiny cap → `"cara"` once, then the retry; the plan
  reaches `libros` (one `EXPLAIN` per question, counted on a wrapped connection).
- `instrucciones.reintento`: a long error is cut.
- `web/cupo.Cupo`: pure, with an injected clock: the sliding minute, the UTC day, the slot.
- `/preguntar` through `TestClient`: 429 and 503 pages, `Retry-After`, the exempt cases
  (including a copy that does not answer), a typed DNI absent from the page and from the
  log line.
- `comandos.evaluar_preguntas`: the environment's cost cap reaches `flujo.preguntar`; a
  malformed one exits with 2 before the model is touched.
- `roles_demo.sql`: the three settings, `rolconnlimit`, every `demo_chat` object owned by
  `boe_demo_definidor`, which cannot log in and is not a superuser, holds no `SELECT` on
  `public` outside the chat's list plus `contrato` (and no column grant outside
  `l0_documentos`), and loses a stray grant when the file runs again; everything the chat
  could do before it still can (the existing 117 tests).

## 5. Open for the owner

- The aggregation threshold K for natural persons, and whether to suppress small groups.
- AST validation (`pglast` GPL-3 or `sqlglot` MIT) in place of the lexical pre-check.
- Unanswerable questions in the evaluation set; a second "revise" turn.
- Captcha or proof-of-work, Prompt Guard: only if the demo becomes public.
- `POST` for `/preguntar` (the question would leave the URL) against DW-15's linkable answers.
- The default numbers (6/min, 500/day, cost 10,000,000) are starting points, all overridable.
