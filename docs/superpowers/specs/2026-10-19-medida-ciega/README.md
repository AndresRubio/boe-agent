# The blind measurement of the deployed chat. 2026-10-19

Model `boe-demo-gemma4:27f0f04ff1fd` (prompt `27f0f04ff1fd` with C12, the code-side check of the model's SQL, as
fixed in PROGRESS §66) was scored three times on each of the five question sets. Every run gave the same score,
and every question passed or failed the same way in all three. On the only set written without sight of the
prompt or the check, `inedito3`, the chat scores 4/10 on the first try and 4/10 with retry. It declines the
three unanswerable questions and answers one of the seven answerable ones.

| set | clean for C12 | first try (r1 r2 r3) | with retry (r1 r2 r3) | min, max, mean |
|---|---|---|---|---|
| `desarrollo` | no | 14 14 14 of 22 | 18 18 18 of 22 | 14, 14, 14 / 18, 18, 18 |
| `reservado` | no | 4 4 4 of 10 | 5 5 5 of 10 | 4, 4, 4 / 5, 5, 5 |
| `inedito` | no | 4 4 4 of 10 | 4 4 4 of 10 | 4, 4, 4 / 4, 4, 4 |
| `inedito2` | no | 3 3 3 of 10 | 3 3 3 of 10 | 3, 3, 3 / 3, 3, 3 |
| `inedito3` | yes | 4 4 4 of 10 | 4 4 4 of 10 | 4, 4, 4 / 4, 4, 4 |
| `inedito3` without i26 and i29 | yes | 3 3 3 of 8 | 3 3 3 of 8 | 3, 3, 3 / 3, 3, 3 |

Per question, each question passed in either all three runs or none: [`resumen.txt`](resumen.txt).

## Which sets can judge C12

Only `inedito3`. The other four were all seen while the prompt `27f0f04ff1fd` or the check was built:
`desarrollo` is the set the prompt was tuned on, `reservado`, `inedito` and `inedito2` had been scored before,
and C12's brief named failing held-out ids. A score on them says how the chat does on questions its builders had looked at. It cannot
say how it does on new ones.

`inedito3` has two questions that repeat earlier ones closely, although its writer never saw them:

- i26 asks how many contracts Indra Sistemas won on its own, and for how much. `inedito2`'s i19 asks the same
  thing. Both references return 11 contracts and 10,551,044.34 euros, and both notes name the AYSA joint venture
  (UTE) as the trap. i26 fails in all three runs, as i19 does.
- i29 asks how much of the grant money awarded in January 2025 has actually been paid. `inedito`'s i09 asks the
  same with nearly the same words. Both have no answer. i29 passes in all three runs and i09 fails in all three.

Leaving both out, `inedito3` is 3/8 on both counts.

## How blind `inedito3` was

A separate Opus agent wrote i21 to i30. Its transcript has 27 tool calls, and I checked all of them. In the
repository it ran one `head -3 src/boe_agent/datos/preguntas_demo.csv`, which shows the header and the rows p01
(Cruz Roja by NIF) and p02 (which party governs a diputación, no answer), and one Read of
`src/boe_agent/pregunta/evaluacion.py`. Everything else was scripts in a scratchpad that queried the scoring copy
(127.0.0.1:55442) as `boe_demo_chat` in read-only transactions. It ran no `git`, `grep`, `find`, `ls` or `cat` on
the repository, and it opened nothing under `src/boe_agent/pregunta/` other than `evaluacion.py`. So it never
saw the prompt, the examples, the check or i09 and i19. The two repeats came about because the data invites them:
Indra is the clearest company with many spellings and a joint venture, and payments are the plainest thing
the grant data lacks.

Each reference ran twice as the chat role with the same non-empty rows, once by the writer and again by the
integrating session. In i23 the 5th and 6th departments differ (78,454,234.61 and 44,062,646.93), and each
`departamento_codigo` has one spelling. In i24, "Abierto" is only `procedimiento_codigo` 1. The integrating
session changed one thing: i27 asks about "comunidades o ciudades autónomas", because its reference counts
Melilla. Its notes say so.

## Why the seven answerable `inedito3` questions fail

Only i25 passes. In run 1 the others fail on the model's SQL, and no failure comes from a reference that
gives the model no fair chance:

- i21 joins `concesion` to `convocante` on `convocante_id`, a column `concesion` does not have.
- i22 searches `instrumento_raw` for the programme name, which sits in `convocatoria`.
- i23 ranks contracting bodies by `importe_propio`, where the question asks for ministries.
- i24 filters `tipo_contrato_raw = 'Abierto'`, where the procedure is in `procedimiento_raw`.
- i26 groups by `adjudicatario_raw` after the check sent back the literal name comparison, so Indra comes out
  as five rows.
- i27 drops `nivel1 = 'AUTONOMICA'` and counts calls for applications instead of grants.

## The three runs are one run

The model is deterministic here. With every timing removed, runs 2 and 3 are byte-identical to run 1 on all
five sets: the same SQL, the same check messages and the same verdicts. Each per-question result on the four older sets also
matches the single C12 run of PROGRESS §64, attempt for attempt (and §66's for `desarrollo`). Repeating a run measures nothing new.
Spread can only come from new questions.

## Setup

- Code: a detached checkout of `676d700`, the merge of `main` `615a2c9` into this branch. Clean at the start and
  at the end ([`pasadas.log`](pasadas.log)). Nothing changed between runs.
- Scoring copy 127.0.0.1:55442 as `boe_demo_chat`. Ollama had only this model loaded at the start. Runs from 11:07:55 to 11:30:48,
  one at a time, run 1 on all five sets, then run 2, then run 3 ([`medir.sh`](medir.sh)).
- Output: `eval-27f0f04ff1fd-<set>-r<n>.txt`. Tally: [`contar.py`](contar.py), which checks its per-question
  counts against each file's own summary line.
