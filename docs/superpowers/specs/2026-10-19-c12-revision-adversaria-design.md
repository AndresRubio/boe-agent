# C12 reviewed adversarially: findings and fixes. 2026-10-19

Branch `c12-revision-adversaria`, cut from `main` at `a5e175d` and fast-forwarded to `6d3e008`. It reviews
the check of the model's SQL that C12 added (`pregunta/revision.py`, commit `9879492`, PROGRESS §64,
design [`2026-10-18-unidad-c12-revision-del-sql-design.md`](2026-10-18-unidad-c12-revision-del-sql-design.md)).
Nobody but its author had read it. PROGRESS §66 has the numbers and the score.

## What was tried

- Every `sql` in `ejemplos_prompt.csv` and every non-empty `sql_referencia` in `preguntas_demo.csv` (50
  queries), both as written and after `guarda.comprobar`. None is rewritten or sent back, before or after
  the fixes below.
- About 70 hand-written probes: equality on codes and keys (`nivel1 = 'ESTADO'`, `nif = 'A…'`,
  `libro = 'concesiones'`, `version = 'regex-v1'`, `mes = '2025-02'`), `representa_al_lote` as `WHERE`,
  `FILTER`, through an alias, a CTE or a subquery, `GROUP BY` with mixed lists, windows, `GROUP BY 1, 2`,
  `ORDER BY 1`, `UNION`, `HAVING`, `FETCH`, and the three patterns inside literals and comments.
- A random test of the rewrite: 3,000 select lists built from 21 items (aggregates, columns, constants,
  windows, subqueries, `ARRAY[…]`, `$$…$$`, `E'…'`), each with a positional `GROUP BY` and a random tail,
  planned by Postgres with `EXPLAIN` over a `VALUES` list as `boe_demo_chat` on the scoring copy (no table
  read). For each one it compares what Postgres says with what the check does.
- Every model query in the score files of round 2 and C12 (`2026-10-18-c9-segunda-ronda/`,
  `2026-10-18-c12-revision/`), to look for misses with a real failure behind them.

## Findings

1. Valid SQL sent back when a comma sits inside brackets or an unmasked string (fixed). The select list
   was split on every comma at its parenthesis depth, and the mask covered only `'…'`, `"…"` and comments.
   So `ARRAY[1, 2]`, `$$a, b$$` and `E'a\', b'` each added an item, the positions shifted, and a valid
   `GROUP BY 1, 3` landed on `count(*)`. In the random test, 12 of 3,000 queries that Postgres plans were
   sent back, every one with such a comma. Brackets now count as depth, and the mask covers `E'…'` strings
   (with `\'` inside) and dollar-quoted strings (`$$…$$`, `$q$…$q$`). The same seed now sends back none.
2. The same strings broke the name check both ways (fixed by the same mask). `SELECT $$ nivel2 = 'x' $$`
   and `SELECT E'it\'s nivel2 = '` were sent back as a name compared as it is. After
   `ILIKE E'%d\'hebron%'` the quote parity flipped, so a real `nivel2 = 'x'` later in the query went unseen.
3. The retry hint was cut (fixed for one form, open for several). `instrucciones.reintento` cuts what
   goes back to the model at `LARGO_MAXIMO_ERROR` (400 characters). Each name column had its own message
   with the full search form, so `nivel2 = 'a' AND nivel3 = 'b'` repeated the convocante form, and with the
   lot message the hint reached 451 characters. Columns of the same form now share one message, and a
   single column's message is byte-identical to before. Two different forms still go over: 411 characters
   without the lot message, 524 with it, and the cut eats the end of the last form. No score file has a
   query with two name forms.
4. The rewrite is safe. It drops a `GROUP BY` only when a position points at an item with a top-level
   aggregate call and every item has one, and Postgres rejects every such query. In the random test it
   fired on 335 queries before the fixes and 375 after (same seed), each one an error before and planned
   after, and never on a query Postgres accepts. The span it cuts holds digits, commas, spaces and whole
   comments, so what `guarda.comprobar` checked (one statement, starting with `SELECT`, `WITH` or `(`)
   still holds. One oddity: `GROUP BY 1, 2, 3` over two aggregates is dropped too, though position 3 alone
   was already an error.
5. The flow keeps its limits. A send-back uses the single existing retry; on the second attempt the query
   runs as written. `linea_de_registro` keeps its keys and logs the SQL that ran. The hint is built from
   constants and column names, never from the model's literal, and the page passes `error` and `sql`
   through `chat_texto`, which masks NIFs, as before. The cost gate plans the rewritten SQL, which is what
   runs. The rate limit (`web/cupo.py`) counts questions and holds its single seat for the whole question,
   so a send-back's extra model call costs no quota. One cost stays: if the retry never runs (less than
   `MINIMO_REINTENTO` left, or the model does not answer), the page shows `revisada` with SQL that never
   ran. With findings 1 and 2 fixed, no known valid query reaches that state.
6. Misses, left alone. The name check misses `'x' = nivel2`, `nivel2::text = 'x'`, `nivel2 IN (…)`,
   `nivel2 = E'x'`, `upper(unaccent(nivel2))` and `"t".nivel2`. The lot check misses
   `sum(coalesce(importe_lote, 0))`, `sum(importe_lote::numeric)`, `avg(importe_lote)`, a filtered and an
   unfiltered sum in one query, and `WHERE NOT representa_al_lote`. None of these forms appears in the
   score files: their name comparisons and lot sums are the ones C12 already catches, so widening the check
   has no measured failure behind it.
7. One send-back that follows the prompt's letter. `sum(importe_lote) … WHERE adjudicatarios_del_lote = 1`
   is sent back, although a lot with one awardee is not repeated. The prompt says `importe_lote` is never
   summed without the filter, so the check does what the prompt says.

## Mutations

Six mutations against the code as merged, each file restored byte-identical (sha256): treating windows and
subqueries as aggregates, catching `ILIKE`, ignoring `representa_al_lote`, sending back on the second
attempt, unmasking comments, and dropping a `GROUP BY` over a mixed list. All six went red. Four more
against the fixes (brackets, `E'…'`, dollar quotes, one message per form): each new test went red under
one of them.

## Open for the owner

- Whether the check's own hint may go past `LARGO_MAXIMO_ERROR`. The cap (G1 §2.2) exists because a
  Postgres error can echo the query; the check's text carries no data. Letting it through would touch
  `instrucciones.reintento`, which G1's tests pin.
- Whether any miss in finding 6 is worth catching before a score shows it.

## Score

One run of `desarrollo` at `7b2c911`, same model (`boe-demo-gemma4:27f0f04ff1fd`) and scoring copy as C12:
14/22 on the first try and 18/22 with the retry, the same outcome as C12 on every question. The check fired
on the same three, p11 (lots) and p20 and p28 (names). Output:
[`2026-10-19-c12-revision-adversaria/`](2026-10-19-c12-revision-adversaria/). The other slices were not
scored: `reservado`, `inedito` and `inedito2` were named in C12's brief, and another session is measuring a
blind slice.
