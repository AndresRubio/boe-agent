# What to do with the chat. Options for the owner, 2026-10-19

*(Decided 2026-10-19 by the owner: "the first one by now, I will go with better later". Option 3 is `pendientes.md` C13; the stronger model is C14, deferred.)*

Recommendation: present the chat as a draft query that the user checks, and make the deterministic pages
(`/metricas`, `/cobertura`, `/retrasos`, `/buscar`, `/ficha`) the main interface (option 3). It costs a
template change, leaves the model and its fingerprint alone, and three of the six questions the chat got wrong
on the blind set already have a page that answers them. Before any further work on the chat's score, write
one larger blind set. A stronger model (option 1) is the experiment that set should judge if the chat has to
answer on its own. Simpler views (option 2) cost the most and have the weakest evidence.

## Where the chat stands

Every number here comes from PROGRESS §62 to §67 and the files they link. The deployed model is
`boe-demo-gemma4:27f0f04ff1fd`: gemma4 (8.0B parameters, Q4_K_M), the prompt with fingerprint `27f0f04ff1fd`, and
C12's code-side check of the SQL (PROGRESS §64, fixed in §66).

- On `inedito3`, the only question set written without sight of the prompt or the check, the chat scores 4/10
  on the first try and 4/10 with retry. It declines all three unanswerable questions (i28, i29, i30) and
  answers one of the seven answerable ones right (i25). Without i26 and i29, which repeat earlier questions,
  it is 3/8 (§67).
- Three runs per set gave byte-identical SQL, check messages and verdicts. The model is deterministic at
  `temperature 0`, so re-running measures nothing. Spread can only come from new questions (§67).
- Two prompt rounds did not move the unseen sets. Round 1 (§62, `6e4150687978`) dropped the development score
  from 13/18 to 10/18 like for like. Round 2 (§63, `27f0f04ff1fd`) brought development to 14/22 on the first try but
  left `inedito` and `reservado` where they were, and the lot rule it added had no visible effect.
- C12 gained four questions with retry, all on sets seen while it was built. The one held-out gain, p21, is a
  question its brief named by id (§64, with the 2026-10-19 correction). On `inedito3` it fired twice (the `GROUP BY` rewrite on i24, the name
  send-back on i26) and neither question passed. First try and with retry are equal there.
- Declines are less steady than `inedito3` suggests. On the two older unseen sets, scored with the same model
  in §67, the chat declines 1 of 3 unanswerable questions in `inedito` and 2 of 3 in `inedito2`, and answers
  3 of 7 and 1 of 7 answerable ones right. Both sets had been seen while the prompt or C12 was built, so they
  are not clean, but they are the only other unseen-at-writing evidence.
- Five of the six `inedito3` failures return rows (run 1 of [`2026-10-19-medida-ciega/`](2026-10-19-medida-ciega/)).
  Only i21 ends in a Postgres error, so most wrong answers look like answers.

## The six failures, and what the prompt already says about them

The prompt's rules are in `pregunta/instrucciones.py` (`REGLAS`) and its examples in
`datos/ejemplos_prompt.csv`. For three of the six failures the prompt states the rule the model broke.

| question | what the model did (run 1) | what the prompt already says |
|---|---|---|
| i21, who gave grants to the Universidad de Cantabria, by payer | joined `concesion` to `convocante` on `convocante_id`; Postgres error | "concesion no tiene convocante_id (v_concesion_rollup sí)". The payer's names (`nivel1` to `nivel3`) sit on `concesion` itself |
| i22, grants and money of MOVES Proyectos Singulares II | searched `instrumento_raw` for the programme name | free text such as `convocatoria` is compared with `ILIKE`; calls are found with `buscar_convocatorias` |
| i23, top five ministries by contract money | ranked buying bodies (`organo_raw`) by `importe_propio` | a set of lots is summed as `sum(importe_lote) FILTER (WHERE representa_al_lote)`. Nothing says which column holds the ministry, and the question's "ministerios u organismos" allows the body reading |
| i24, open-procedure award notices in February 2025 | filtered `tipo_contrato_raw = 'Abierto'` | one sentence names `procedimiento_raw` and `tipo_contrato_raw` together and gives `'Abierto'` and `'Servicios'` as examples in a single list, without saying which value belongs to which column |
| i26, Indra Sistemas on its own, without its joint ventures | after C12's send-back, matched the name and grouped by `adjudicatario_raw`, so Indra came out as five rows | the awardee predicate is a substring match on the normalised name, which also catches Indra's joint venture. §64 left this conflict between the rule (C3) and i19's reference open |
| i27, autonomous communities with grants over a million euros | dropped `nivel1 = 'AUTONOMICA'` and counted calls instead of grants | example 8 has the same shape with `nivel1 = 'ESTADO'`. The value `'AUTONOMICA'` appears nowhere in the prompt |

The pattern behind §63 and §64 holds on the blind set: gemma4 breaks rules the prompt states. More wording
did not fix that in two rounds, and a code check fixed it only on the errors it was written for.

## Option 1: a stronger model behind the same check

Code. For a local model, nothing: `comandos.modelfile` bakes the current prompt into
any Ollama model (DW-19) and `evaluar_preguntas` scores it. For a hosted model (Bedrock or the Anthropic API),
a second implementation of the `Traductor` protocol in `pregunta/traductor.py`. The design kept this door open
on purpose (DW-7: "the model sits behind one interface so Bedrock or the Anthropic API can replace it by
configuration"). C12, the guards, the cost gate and the rate limit stay as they are.

Fingerprint. Nothing changes. `HUELLA` covers the schema text, the rules and the examples,
so a new model with the same prompt keeps `27f0f04ff1fd`. The baked model gets a new name. The prompt was
tuned on gemma4, and its token count changes with the tokenizer (4,524 tokens for gemma4 against 4,558 for
qwen on the old prompt, §44). It now takes 4,801 of 8,192 tokens.

Cost:

- Local: the M1 Pro has 16 GB of unified memory, and gemma4's real footprint is about 9.6 GB (§44, corrected
  2026-10-06). No model larger than gemma4 has been measured on this machine, and the room for one is small.
- Hosted: an API bill and an implementation of `Traductor`, and the question, the prompt and Postgres's error
  text (capped at `LARGO_MAXIMO_ERROR`, 400 characters) leave the machine. Rows never do: the model sees only
  what it wrote and the error text (`flujo.py`'s docstring). The answer page says today that the model "corre
  en este mismo equipo", so that line would change.
- The AWS account is on the free plan, whose largest type is `m7i-flex.large` with 8 GiB (DW-13). The AWS
  design on the unmerged branch `aws-demo` picks qwen2.5-coder 3b there (its DA-1, "Path C"). A stronger
  model on the Mac does not reach that deployment.
- One scoring pass over the five existing sets took about eight minutes in §67 (15 runs from 11:07:55 to
  11:30:48), plus about 21 s to load and warm the model.

Measurement. Write a new blind set first, as `inedito3` was written: a separate agent that never sees
the prompt, the examples, the check or earlier questions, with references run twice as `boe_demo_chat`. Then
score gemma4 and the candidate once each on it. One run is enough because both are deterministic. The five
existing sets still show regressions, but they cannot show gains.

Chance. Two other models have been scored, and both came out weaker:
qwen2.5-coder 7b got 9/20 on development and 3/10 (4/10 with retry) held out, and the 3b got 6/20 and 4/10,
against gemma4's 13/20 and 5/10 on the same prompt (§44). That prompt was tuned for gemma4, which favours it
by an amount nobody measured. No larger model has been scored. The failure table above is the best argument
for this option: in i21, i22 and i24 the rule is written down and gemma4 did not follow it. A larger model
is expected to follow written rules better, but nothing in the repository measures that yet. i23's ambiguous question and i26's conflicting rule
would not change with a better model.

## Option 2: simpler views for the model

Code. The chat sees 32 relations today (16 views and 16 tables in
`pregunta/esquema.py`), several of them for the same fact: a grant is in `concesion` and in
`v_concesion_rollup`, its payer in `convocante` and `convocante_grafia`. This option replaces them with a few
flat views with plain column names, for example one grants view that carries the payer's names, the call's
title and one money column, one contracts view with one money column already counted once per lot, and an
awardee view with one row per NIF. That means new views (migration `0038`, which the owner applies and
freezes on 5433, then a fresh dump for 5434, as O-7 did), new `VISTAS`, `TABLAS_DEL_CHAT` and `DESCRIPCIONES`,
rules and examples rewritten for the new names, and the NIF-masking views and tests in `demo_chat` extended to
the new relations. The awardee view is close to the register's unbuilt A item for awardees in `entidad`.

Fingerprint. A new one. The schema text is part of `HUELLA`, so the model is re-baked.

Cost. The most of the three options: a migration, a new fingerprint, a re-bake and a rewritten
prompt. The 49 reference queries in `preguntas_demo.csv` run as the chat role today, and those that name a relation
the chat no longer sees have to be rewritten or run under another role, which touches every old set.

Measurement. The same new blind set, written before the views exist and scored on the old schema
first, so its references do not lean on the new names. Then score once on the new views.

Chance. It is the only option that removes a wrong choice instead of
warning against it. It fits i21 (no join is needed if the payer's name is on the grant), i22 (no
`instrumento_raw` beside the call's title) and i27 (a level column whose values are listed). Two measured facts
argue against it. C2 hid `concesion.importe` and `v_adjudicacion.importe_adjudicacion`, and the trap stayed open
through a third column: `importe_lote` without the lot filter still sums to €10,466,508,482.06 against
€2,029,756,308.06, and p11 fails that way under both prompts (§62, and the comment on
`COLUMNAS_FUERA_DEL_CHAT`). And round 1's prompt and schema-text changes cut
the development score from 13/18 to 10/18 like for like (§62): changing what the model reads has hurt before.
It also leaves the model itself unchanged, the same model that ignored the rules in i21, i22 and i24.

## Option 3: the chat as a draft query, the pages first

Code. Templates and wording only. The answer page already shows the SQL open,
the explanation, the warnings and the loaded months (`web/plantillas/preguntar.html`). The change puts the
pages first in the navigation, calls the chat's answer a draft to check, and links each answer to the page
that answers that kind of question when one exists: `/ficha` for a NIF or one organisation, `/metricas` with a
month period for a breakdown, `/buscar` for a name. Tests in `tests/web/` cover the templates. No migration,
no change to `pregunta/`.

Fingerprint. Nothing changes. The prompt does not change and the model is not re-baked.

Cost. The least: one small unit of template work and its tests. It also matches the owner's rule
of 2026-10-16 to finish the whole app on January and February first, since the pages are the finished part.
The pages also do things the chat cannot: they take a month period (`/metricas?desde=&hasta=`,
`/cobertura?desde=&hasta=`), and the chat cannot set one (AGENTS.md).

Measurement. The chat's score does not change, so the measure is page coverage. For each answerable
question of a blind set, run the page read-only on the scoring copy and record whether it gives the
reference's figures, part of them, or none. A second, smaller check is whether a reader can see from the SQL
that an answer is wrong. That needs a person, and the six SQL texts above are a ready sample.

Chance. Its effect does not depend on the model getting better. Reading the page code (`comandos/ficha.py`, `comandos/buscar.py`,
`comandos/metricas.py`) against the six failures, without running the pages:

- i21: `/ficha Q3918001C` prints the university's grants "por convocante", with `nivel1`, `nivel2`, `nivel3`,
  count and `ayuda_equivalente`. The reference groups by `nivel3` alone.
- i24: `/metricas?desde=2025-02&hasta=2025-02` prints `v_metrica_procedimiento`, one row per procedure with
  notices, lots and euros counted once per lot. Contracts are dated by BOE publication day, as in the
  reference.
- i26: `/ficha` by name lists the candidates; by NIF (`A28599033`) it prints the count and `importe_propio` for
  `nif_adjudicatario`, the reference's own filter, with shared lots listed apart and not summed.
- i22, in part: `/buscar` lists the call and its number of grants, without the money.
- i23 and i27: no page. `/metricas` ranks buying bodies, not ministries, and splits grants by `nivel1` without a
  per-region count above a threshold.

None of these figures has been compared with the references. That comparison is the first step of the
measurement above. The risk is the five wrong answers that returned rows. Calling them drafts helps only a reader who can tell
`instrumento_raw` from the call's title, and a reader without the schema cannot, so the links to the pages
do more than the label.

## Other options the evidence supports

A larger blind set before anything else. `inedito3` has seven answerable questions, so one question is
fourteen points. Two of its ten repeat earlier questions even though its writer never saw them, because the
data invites them (§67). Every option needs a fresh set to be judged, and writing one changes no code and no
model. With deterministic runs, its size is the only thing that narrows the error.

Another prompt round. The evidence is against it: round 2 moved the unseen sets by zero (§63), and i21,
i22 and i24 broke rules the prompt already states. The one prompt defect the blind set exposed is the i24
sentence that mixes the values of two columns. That could be fixed in the next re-bake if one happens for
another reason, but it does not justify a round on its own.

Taking the chat out of the demo is the cheapest option, and the 1/7 supports it. It would throw away the part
that works: the chat declined all three unanswerable `inedito3` questions, and shows its SQL and its warnings. Option
3 keeps that, and costs little more.

## How the six failures split by option

"Plausible" means the option removes the cause the table names. Nothing here has been measured.

| question | 1: stronger model | 2: simpler views | 3: a page answers it |
|---|---|---|---|
| i21 (join on a missing column) | plausible: the rule is written | plausible: no join needed | yes, `/ficha` by NIF |
| i22 (wrong text column) | plausible: the rule is written | plausible: one title column | in part, `/buscar` (count, no money) |
| i23 (body instead of ministry, wrong money column) | the money column yes; the ambiguous question no | in part: a column named for the ministry | no |
| i24 (procedure filter on the contract-type column) | plausible, though the prompt mixes the two columns | plausible if each column lists its own values | yes, `/metricas` with February |
| i26 (Indra split into five spellings) | unlikely: the prompt's predicate catches the joint venture | only with a new awardee view by NIF | yes, `/ficha` by NIF |
| i27 (level filter dropped) | plausible: example 8 has the shape | plausible: a level column with listed values | no |

Option 1 plausibly fixes four, option 2 four with one more if the awardee view is built, and option 3 answers
three in full and one in part, without touching the model.

## Recommendation

Do option 3 now. It is cheap, leaves `27f0f04ff1fd` and the demo copy as they are, and rests on pages that
are built and tested. Have a separate agent write a blind set of twenty or more answerable questions while it
is built, and use that set first to check the pages' coverage. If the chat has to answer on its own later,
the same set judges a stronger model (option 1), and only a hosted model or a different machine leaves room for
one. Leave option 2 until a stronger model has been measured: it costs a migration and a new fingerprint, and
the one time columns were hidden from the model, the same mistake stayed open through another column.

## The decision for the owner

Do you accept the chat as a draft tool beside the pages, with no more work on its score until a larger blind
set exists? If you want it to answer on its own instead, the next question is whether the chat's questions and
prompt may go to a hosted model, since 16 GB leaves little room for a larger local one.

## Sources

- PROGRESS.md §62 to §67; §44 for the qwen comparison, the hardware and the memory figures.
- [`2026-10-19-medida-ciega/`](2026-10-19-medida-ciega/): `README.md`, `resumen.txt`, and
  `eval-27f0f04ff1fd-*-r1.txt` for the SQL, the declines and the failure kinds.
- [`pendientes.md`](pendientes.md) C9 and C12.
- [`2026-10-18-unidad-c12-revision-del-sql-design.md`](2026-10-18-unidad-c12-revision-del-sql-design.md),
  [`2026-10-19-c12-revision-adversaria-design.md`](2026-10-19-c12-revision-adversaria-design.md),
  [`2026-10-17-unidad-chat-c1-c8-design.md`](2026-10-17-unidad-chat-c1-c8-design.md),
  [`2026-10-01-demo-web-design.md`](2026-10-01-demo-web-design.md) (DW-7, DW-19) and
  [`2026-10-06-demo-latencia.md`](2026-10-06-demo-latencia.md).
- Code read, not run: `pregunta/esquema.py`, `pregunta/instrucciones.py`, `pregunta/flujo.py`,
  `datos/ejemplos_prompt.csv`, `datos/preguntas_demo.csv` (i21 to i30), `comandos/ficha.py`,
  `comandos/buscar.py`, `comandos/metricas.py`, `web/plantillas/preguntar.html`.
