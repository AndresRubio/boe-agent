# C12: a code-side check of the model's SQL before it runs. Design, 2026-10-18

Built on branch `chat-c12`, cut from `chat-r2` (`ad88c98`). Item C12 of
[`pendientes.md`](pendientes.md). Two prompt rounds (PROGRESS §62 and §63) showed gemma4 breaking
rules the prompt already states, and the held-out slices stayed at 4/10. This unit stops adding
wording and checks the SQL in code instead. The prompt does not change: `instrucciones.HUELLA`
stays `27f0f04ff1fd`, so the baked `boe-demo-gemma4:27f0f04ff1fd` is reused as it is. *(2026-10-18, built and scored once: PROGRESS §64.)*

## 1. What round 2 wrote

Read from the tracked outputs in [`2026-10-18-c9-segunda-ronda/`](2026-10-18-c9-segunda-ronda/).
They show only the last attempt of each question, so a pattern that a first attempt wrote and the
retry fixed is not visible there.

- Positional `GROUP BY` over an aggregate: p12, i07, i10 and i19 end in Postgres's
  `aggregate functions are not allowed in GROUP BY`: the select list holds only aggregates and the
  query ends in `GROUP BY 1`. i01 also ends in `GROUP BY 1`, but its first item is a constant
  (`'2025-02' AS mes`), which Postgres accepts; that one ran.
- `sum(importe_lote)` with no `representa_al_lote`: p11, i14 and p21. i07 wrote
  `sum(a.importe_lote) FILTER (WHERE a.representa_al_lote)`, which is the rule.
- A name compared as it is: p20 `t2.nivel2 = 'Diputación Provincial de Barcelona'`, p28
  `t2.nombre_preferido LIKE '%Universidad de Granada%'`, i07 `a.adjudicatario_raw LIKE '%ADIF%'`,
  i19 `a.adjudicatario_raw LIKE '%Indra Sistemas, S.A.%'`. p12's last attempt filters on a
  made-up NIF (`'NIF_DE_FUNDACION_ONCE'`), which no name check can see.

## 2. Measured for this design

On 2026-10-18, as `boe_demo_chat` on the scoring copy (`127.0.0.1:55442`), read-only.

- The text columns the chat sees that hold a name of a person or organisation: `adjudicatario_raw`
  (`v_adjudicacion`), `nombre_preferido` (`entidad`), `nombre_raw` (`entidad_nombre`),
  `beneficiario_raw` (`v_concesion_rollup`), `nivel2` and `nivel3` (`concesion`, `convocante`,
  `v_concesion_rollup`), `nivel2_raw` and `nivel3_raw` (`convocante_grafia`), `organo_raw`
  (`v_adjudicacion`, `organo_grafia`) and `departamento_raw` (same two). `nivel1` is left out: it
  is a closed list (`ESTADO`, `COMUNIDAD AUTONOMA`, …) and p18's reference compares it with `=`.
- The search functions in `demo_chat`: `buscar_entidades`, `buscar_convocantes`,
  `buscar_convocatorias`, `buscar_organos`, `buscar_adjudicatarios`, and `normalizar_busqueda`.
- `sqlglot` is not a dependency (`pyproject.toml`, `uv.lock`). AGENTS.md asks before adding one,
  so the check is regexes over a masked copy of the text, with self-tests (§4).
- Every reference SQL and every prompt example (52 questions, 9 examples) holds none of the three
  patterns as this design defines them, with one exception that shaped it: p23's reference is
  `adjudicatario_raw ILIKE '%acciona%'`.

## 3. Decisions

1. The check enforces only what the prompt already says. A stricter check would send back
   answers that follow the prompt. So the name check catches `=` and `LIKE`, which the rule names
   ("Un nombre nunca se compara tal cual con = ni con LIKE"), and leaves `ILIKE` alone: the prompt
   does not forbid it and p23's reference uses it. The brief asked for `ILIKE` too; this is the
   one place the design departs from it.
2. It runs in `flujo.preguntar`, after `guarda.comprobar` and before the connection
   opens. It costs no database time.
3. There is one rewrite. A `GROUP BY` whose items are all column numbers, under a `SELECT` whose
   items all hold an aggregate call (and no subquery or `OVER`), is removed. Postgres would reject
   that query whatever the numbers were, and without the clause an all-aggregate select returns
   the one row the question asked for. Any other positional reference to an aggregate item is
   sent back.
4. On the first attempt a lot sum with no filter, a name compared as it is, or a
   positional reference that cannot be dropped goes back to the model through the existing single
   retry (`instrucciones.reintento`), with one message per problem naming the rule. The flow
   records the attempt as the new result `revisada`, so if the retry never happens (no time left,
   or the model does not answer) the page shows the SQL and the reason, as it does for `cara`.
5. On the second attempt the check only rewrites: whatever it would send back runs as it is.
   The check is advice the model gets once; a false positive must not cost an answer the model
   wrote twice.
6. The messages reuse the prompt's own wording. The search forms (`buscar_entidades`, the
   `buscar_convocantes` join, `buscar_organos`, and `PREDICADO_ADJUDICATARIO` for awardees) move
   into constants of `instrucciones` that the rule string is built from, so the prompt text and
   `HUELLA` do not change. Awardees point at the prompt's predicate, not at
   `buscar_adjudicatarios`, which C3 measured to lose spellings without a NIF and UTE names.
7. The flow keeps which checks fired: `Respuesta` gains `revisiones`, one entry per check that fired,
   with its attempt. `evaluar_preguntas` prints them under each question; `linea_de_registro`
   keeps its keys.

*(Amended 2026-10-25, PROGRESS §75: a fourth check, `dos libros en una columna`. On 2026-10-25
qwen2.5-coder 3b answered p10 with a `UNION` of the grant sum and the contract sum, two figures
under one header that the `suma prohibida` check could not see. A `UNION` in a query whose text
names relations of both ledgers (`revision.junta_libros`, with `libros.por_nombres`) now goes back
to the model on the first attempt, like the other three, and runs on the second (point 5). It
departs from point 1: the prompt forbids summing the two ledgers but never names `UNION`, and
naming it would move the fingerprint. The answer card shows its own warning for such rows, and the
evaluator prints a line without changing the score. No reference query and no prompt example
fires it.)*

## 4. How the text is read

`revision.py` masks the SQL first: the inside of each `'…'` literal and `"…"` identifier is
filled, and each `--` or `/* */` comment becomes spaces, all at the same length, so offsets in the
mask are offsets in the original and a rewrite edits the original text. Parenthesis depth is then
computed per character. A `GROUP BY` is matched to the nearest `SELECT` before it at the same depth;
its select list runs to the first `FROM` at that depth and is split on commas at that depth.

Known gaps, accepted: dollar-quoted strings and `E'…'` escapes are not masked; the lot check
passes a query that mentions `representa_al_lote` anywhere, even in an unrelated place; the name
check sees only a literal on the right and a bare or `lower`/`upper`/`unaccent`-wrapped column on
the left, so `IN (…)`, `= ANY` and `NOT LIKE` pass.

## 5. Scoring

Once per slice, from a detached checkout of the committed check, against the same model and copy as
round 2. No change after the scores. The outputs go to `2026-10-18-c12-revision/` with a
per-question comparison against round 2.
