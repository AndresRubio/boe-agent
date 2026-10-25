# Unit chat-vacias-y-fallos: what the chat says when a query fails or finds nothing (2026-10-25)

The 2026-10-25 review found that the chat's weakest path is a query that runs and finds nothing,
or a retry that fails: the page shows both as ordinary answers. This unit changes the flow and
the card, never the prompt: the fingerprint stays `27f0f04ff1fd`.

## 1. Measured

Recorded runs of `27f0f04ff1fd`: the second-round files in
[`2026-10-18-c9-segunda-ronda/`](2026-10-18-c9-segunda-ronda/) (desarrollo, reservado, inedito,
inedito2, inedito3) and [`2026-10-19-inedito4/eval-27f0f04ff1fd-inedito4.txt`](2026-10-19-inedito4/eval-27f0f04ff1fd-inedito4.txt).
Each failed answer's SQL was replayed read-only on the demo copy (5434) on 2026-10-25, while it
still held January–February (before §76 rebuilt it with January–June).

| Failed answers with SQL | 48 |
|---|---|
| ended `[filas]` | 40 |
| `[error]` / `[tiempo]` / `[sin_sql]` | 7 / 1 / 0 |
| of the 40: no row | 4 |
| of the 40: one row, every cell NULL or 0 | 9 |
| of the 48: a closed-list value that does not exist | 6 |
| of the 48: a NIF the question never gave | 1 |

So 13 of the 40 "answers with rows" found nothing, and the page presented them as results. The
six impossible values: `nivel1 = 'MINISTERIO'`, `'AUTONOMA'`, `'COMUNIDAD AUTONOMA'`, and
`tipo_contrato_raw = 'Negociado sin publicidad'` or `'Abierto'` (procedure values in the
contract-type column). The foreign NIF is `A08435356`, copied from the prompt's third example
into an answer about another company; on the demo that card read `lotes_adjudicados 0` with a
green dot and an INFO log line.

Closed lists on 5434 with January–June (2026-10-25): `nivel1` on `concesion`,
`v_concesion_rollup`, `v_ruta_convocatoria` and `v_metrica_ruta` is AUTONOMICA, ESTADO, LOCAL,
OTROS; on `convocante` the same four in lowercase. `procedimiento_raw` (and
`procedimientos_raw` of `v_metrica_procedimiento`): Abierto, Negociado sin publicidad,
Negociado con publicidad, Restringido, and NULL. `tipo_contrato_raw`: Servicios, Suministros,
Obras, Mixto - Suministros, Mixto - Servicios, Mixto - Obras, and NULL. A `SELECT DISTINCT` of
each takes 0.4 s on `v_concesion_rollup`, 0.2 s on `concesion` and under 10 ms on the rest.

## 2. Decisions

D1, `vacia`. A result with no row, or whose every cell is NULL or zero, is marked `vacia`
in `Respuesta`: the card shows a notice that says which of the two it is and why it usually
happens (a filter that does not match the data as written), the footer dot turns amber, and
`chat.pregunta` logs it at WARNING with the field `vacia`. No extra model call: the owner
declined a revise turn on zero rows on 2026-10-17 (OD-3).

D2, the warnings of attempt 2. The second attempt still runs flagged SQL (C12, point 5),
and the card now says what the check said: `Respuesta.advertencias` holds the problems of
attempt 2 that ran anyway, each under a label that says the revision warns of it and the query
ran regardless (attempt 2 may bring a problem attempt 1 did not have, so the label does not
claim it was sent back). The `UNION` of both ledgers keeps the warning C15 gave it, so it is
left out of `advertencias`.

D3, a retry that gives no query keeps attempt 1. When the model does not answer the
retry, declines it (`sql: null`) or returns something that is not the JSON asked for, the
first attempt is shown as it was, with one message, `MENSAJE_REINTENTO_FALLIDO`, that names
the cause: the model's error with its `detalle`, the model's explanation, or the invalid
output. `MENSAJE_SIN_TIEMPO` stays for the retry that never started. Two invalid outputs in a
row still show the second, since there is no query to keep.

D4, two new checks in `revision`, both sending the query back on attempt 1 like the four
of C12 and C15: a closed-list column (`nivel1`, `procedimiento_raw`, `procedimientos_raw`,
`tipo_contrato_raw`) compared with `=` or `IN` to a value that is in no relation's list, with
the hint listing each relation's values; and a NIF literal that the question does not give,
with the hint to search by the name the question gives. The lists are read from the copy by
`esquema.listas_cerradas` once at startup (`comandos/web.py`, `evaluar_preguntas`) and reach
`revisar` as an argument, so the module stays pure. A column inside `lower()` or another
wrapper passes, as does a comparison without a literal, an `E'…'` or dollar-quoted string,
`= ANY(ARRAY[…])`, a `CASE … WHEN` and a NIF inside a `LIKE` (the adversarial review listed
them; none appears in the recorded runs); the NIF check runs only when the question is known.
A relation with no rows has no list, so its column is not checked, and the two messages go
before the name message so that a hint cut at `LARGO_MAXIMO_ERROR` keeps them whole. The prompt already says these columns are closed lists and must never
list their values, so no example or reference fires the list check. Three references do fire
the NIF check (i26, i39, i41): a person wrote them with the database at hand and put the NIF
they looked up. The model has nowhere to look one up, so a NIF it writes without the question
giving it is a figure of its own, and the prompt's way is the name search. The check stays.

D5, left as found. A `cause` field for `error`, the `restante <= 0` check before attempt
1, and the helper for the seven `replace(base, …)` builds are simplifications the review
named; they change no behaviour and wait for a refactor of `flujo`.

## 3. Where

`pregunta/flujo.py` (D1, D2, D3), `pregunta/revision.py` and `pregunta/esquema.py` (D4),
`web/app.py`, `web/plantillas/preguntar.html` and `demo.css` (D1, D2), `comandos/web.py` and
`comandos/evaluar_preguntas.py` (the lists, and the evaluator prints `vacia` and the warnings).
Tests in the existing files of `tests/pregunta/` and `tests/web/`; the log catalogue in
[`2026-10-20-registro-design.md`](2026-10-20-registro-design.md) gains the field.
