# C13: the chat as a draft query beside the pages. Design, 2026-10-19

The owner chose this on 2026-10-19 ("the first one by now, I will go with better later"), as option 3 of
[`2026-10-19-chat-opciones.md`](2026-10-19-chat-opciones.md). On the blind set `inedito3` the chat answers 1 of 7
answerable questions right, and five of its six wrong answers return rows that look like answers (PROGRESS §67).
This unit changes what the site says about the chat and where it sends the reader. It changes nothing the model
reads: the prompt, the examples, the schema text and the fingerprint `27f0f04ff1fd` stay, and so does
`boe-demo-gemma4:27f0f04ff1fd`. No migration, no change under `pregunta/`.

## Decisions

1. The home page leads with the pages. Its shortcuts (`accesos` in `lineas.html`) put Buscar first and
   highlighted, add Ficha (today missing from the list), and move Preguntar to the end, unhighlighted, with a text
   that calls its answer a draft. The navigation bar already lists Preguntar last and does not change.
2. The chat page says its answer is a draft. The subtitle says the model proposes a query, that with new
   questions it is often wrong, that a wrong answer can look right, and that the pages compute each figure with
   fixed rules. The third step of "Cómo funciona" becomes checking the query.
3. Every answer card carries a "Borrador" chip in its header, next to the question. A card is every answer
   except the three outcomes without one (`pregunta_larga`, `cupo`, `ocupado`).
4. Every answer card that ran or tried SQL ends with a block that points to the pages ("Comprobar en las
   páginas"): Ficha, Buscar, Métricas and Cobertura, each with one line on what it answers. A card where the model
   declined (`sin_sql`) has no such block: the pages cannot answer what the data lacks.
5. A NIF in the question becomes a direct link to its ficha in that block, under the rules every other link
   follows: never a natural person's NIF (DW-11; the question is already masked, G1 §2.6), never a buying body's
   NIF (DW-17, `sin_enlace`), and only what `enlaces.es_enlazable` accepts. A new pure function,
   `enlaces.nifs_enlazables`, returns those NIFs in order, once each, with the same token rule as `enlazar`.
6. No figure on the page. The footer promises "Cada cifra sale tal como la calcula boe-agent, sin cifras
   añadidas", and the fixed descriptions carry no figure (`lineas.html`, §1 of the interface design). So the page
   says the model is often wrong and does not quote 1 of 7.

## What is not in this unit

- Matching a question to a page by its words (a month to `/metricas?desde=`, a name to `/buscar?q=`). Only the
  NIF is unambiguous enough to link without guessing.
- Measuring page coverage on a blind set, which the options document proposes. It needs a new blind set written
  by a separate agent and the pages run against the scoring copy, the same blind set that `pendientes.md`
  C14 needs first. It is its own piece of work.

## Tests

Template tests without a database, as `tests/web/test_chat_plantilla.py` already does: the chip on every card and
on none of the three outcomes without one; the block on a card with rows and with an error, and not on `sin_sql`;
a company NIF in the question linked to `/ficha/<NIF>`, a masked person and a buying body not; the home page's
shortcut order and its single highlighted entry. Unit tests for `nifs_enlazables`. Each new test is seen red under
one mutation, and the file is restored byte-identical.

## Built, 2026-10-19

On branch `claude/chat-opciones-4f700c`, as designed above, with no PROGRESS section yet: the session building A6
takes §68, and this unit's section goes in when the two branches meet.

- `enlaces.nifs_enlazables` (pure), `fichas_de_la_pregunta` in `contexto_del_chat`, the chip and the
  `r-comprobar` block in `preguntar.html`, the new subtitle and third step, the six shortcuts in `lineas.html`,
  and their styles in `demo.css` (the shortcut grid goes from five columns to three).
- 45 new test cases: 16 in `tests/web/test_enlaces.py`, 26 in `test_chat_plantilla.py` and 3 in the new
  `test_inicio_plantilla.py`. Eighteen mutations (four in `enlaces.py`, one in `app.py`, eight in
  `preguntar.html`, five in `lineas.html`) each turned a test red, and each file was restored byte-identical
  (sha256). Suite 4,343 passed, 7 deselected (`tests/db` 1,802, the rest 2,541), 45 more than §67's 4,298;
  `ruff check` and `mypy` clean.
- In the browser, on the demo copy (5434) with `boe-demo-gemma4:27f0f04ff1fd`: the home page shows the six
  shortcuts with Buscar highlighted. i21's question failed as in the blind run (Postgres rejected
  `t1.convocante_id`), and its card offered "Ficha de Q3918001C"; that ficha lists the university's 7 grants by
  payer. A question with Indra's NIF (`A28599033`) returned 11 contracts and 10551044.34 on the first try, i26's
  reference figures, with "Ficha de A28599033" beside it. At 375 px wide neither page scrolls sideways. No
  console or server errors.
