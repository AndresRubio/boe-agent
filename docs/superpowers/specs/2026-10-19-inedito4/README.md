# inedito4: a second blind set, the chat scored once, and what the pages answer. 2026-10-19

On 25 new questions written blind (`i31` to `i55`, 20 answerable and 5 not), the deployed chat
`boe-demo-gemma4:27f0f04ff1fd` scores 3/25 on the first try and 5/25 with retry
([`eval-27f0f04ff1fd-inedito4.txt`](eval-27f0f04ff1fd-inedito4.txt)). It answers 3 of the 20 answerable questions
(i32, i50, i51) and declines 2 of the 5 unanswerable ones (i40, i53). The deterministic pages give every figure of
the reference for 11 of the 20 answerable questions, part of them for 1, and none for 8. Pages and chat together
reach 13 of 20, and the chat adds two the pages miss (i32, i51).

| | questions | first try | with retry |
|---|---|---|---|
| `inedito4`, all | 25 | 3 | 5 |
| answerable | 20 | 1 | 3 |
| unanswerable (right = no SQL) | 5 | 2 | 2 |
| without the 9 repeats (below) | 16 | 1 | 2 |
| `inedito3`, for comparison (§67) | 10 | 4 | 4 |

One question now weighs 4 percentage points of the whole set, or 5 of the answerable part (10 and 14 on
`inedito3`). The run is deterministic (§67), so it was run once.

## Page coverage, per answerable question

"All" means one page, or one page per month for i31, prints every figure of the reference's rows, labelled so a reader can tell it
answers the question, with no arithmetic left to the reader. "Part" means some of them. "None" means none, or
only a figure a reader could not tell apart (an id with no name, a count with no label). Each page ran read-only
as the pages role (`boe_demo_paginas`) on the scoring copy; the commands print the lines the web pages print
(`web/app.py` calls `cobertura.lineas_cobertura`, `metricas.lineas_informe`, `buscar.lineas_busqueda` and
`ficha.lineas_salida`). Outputs: [`paginas/`](paginas/).

| id | asks for (reference) | page | page gives | chat |
|---|---|---|---|---|
| i31 | grants per month: count and ayuda equivalente (2 rows) | `/metricas?desde=2025-01&hasta=2025-01`, then `2025-02` | all: 41,178 and 733,556,691.83; 50,058 and 4,111,535,424.01, but only as the denominators of companion rows ("concesiones vigentes, del periodo") | fail |
| i32 | top 5 ministries by contract amount, once per lot | `/metricas` | none: it ranks buying bodies by NIF, not their ministry | **right** (retry) |
| i33 | top 5 ministries by ayuda equivalente | `/metricas` | none: it ranks granting bodies by an id with no name, and the 1st is not the ministry's figure | fail |
| i34 | ADIF (Q2801660H) as buyer: 112 lots, 356,970,709.65 | `/metricas` | all: the `v_metrica_concentracion_organo` row for Q2801660H. `/ficha Q2801660H` shows ADIF as a grant recipient (1 grant) and 0 contracts won | fail |
| i36 | loans: 945, 51,060,053.90 | `/metricas` | all: `v_metrica_composicion`, `instrumento · 2` | fail |
| i37 | negotiated without publicity: 161 lots, 273,642,389.37 | `/metricas` | all: `v_metrica_procedimiento` | fail |
| i38 | Q4618002B: 4 grants, 257,011,927.47 | `/ficha Q4618002B` | all | fail |
| i39 | Fundación Diagrama, every spelling: 10 grants, 655,797.65 | `/ficha` with the question's name | all: the name resolves to the one NIF and lists its 6 spellings | fail |
| i41 | UTE Lote 2 Norte, both spellings: 2 lots, 1,916,752.61 | `/ficha` with the question's name | all | fail |
| i42 | top 3 regions by grants of their own government | `/metricas` | none: `nivel1` totals only | fail |
| i43 | works contracts: 97 lots, mean 3,758,208.28 | `/metricas` | none: no split by contract type | fail |
| i45 | grants to UTEs (NIF starting U): 21, 3,827,980.29 | `/buscar UTE` | none: names, no totals | fail |
| i46 | buyers based in Andalusia (NUTS ES61): 193 lots, 28,159,077.51 | `/metricas` | none: no split by region | fail |
| i47 | top 3 calls by number of grants, with titles | `/metricas`, `/buscar` | none: the 1st count (14,582) appears for a granting body id with no name or call title | fail |
| i48 | top 5 winners by NIF in lots won alone | `/metricas` | all: the first five rows of `v_metrica_dependencia_adjudicatario`, in order | fail |
| i50 | February ayuda equivalente by `nivel1` (4 rows) | `/metricas?desde=2025-02&hasta=2025-02` | all: `v_metrica_composicion`, `nivel1` | **right** |
| i51 | services, February minus January: -66,712,825.19 | `/metricas` per month | none: no split by contract type | **right** (retry) |
| i52 | Clece (A80364243), both ledgers apart: 5 grants, 22,488; 3 lots, 3,372,237.54 | `/ficha A80364243` | all | fail (see below) |
| i54 | lots with several winners: 21 lots, 705,232,174.00 | `/metricas`, `/cobertura` | part: the money, as "dinero en lotes compartidos"; not the 21 | fail |
| i55 | NIFs in both ledgers: 97 | `/metricas` | all: the header `v_metrica_solapamiento (97 filas)`, one row per NIF in both ledgers | fail |

Totals: all 11 (i31, i34, i36, i37, i38, i39, i41, i48, i50, i52, i55), part 1 (i54), none 8 (i32, i33, i42, i43,
i45, i46, i47, i51). The pages cover what they were built for: one organisation by NIF or by a name that resolves
to one NIF, and the fixed splits of `/metricas` (by instrument, by `nivel1`, by procedure, buyer and winner
rankings by NIF). They miss rankings by ministry or region and splits by contract type, region or call. None of
the 20 asks about publication delays, so `/retrasos` answered nothing here. The copy has no `0038`, so its output
was taken from 5434 ([`paginas/retrasos_5434.txt`](paginas/retrasos_5434.txt)).

## Questions that repeat earlier ones

The writer never saw an earlier question, but 7 answerable and 2 unanswerable questions ask for an earlier
question's figure over the same population, as two of `inedito3`'s did (§67):

| `inedito4` | earlier | what both ask |
|---|---|---|
| i32 | `inedito3` i23 | top 5 ministries by contract amount (the same five rows) |
| i34 | `inedito` i07 | ADIF's lots and money |
| i37 | `desarrollo` p14 | lots and money under "negociado sin publicidad" |
| i48 | `desarrollo` p05 | top 5 winners by NIF, on their own |
| i50 | `inedito3` i25 | February grants by level of administration (i25 also counts them) |
| i54 | `reservado` p21 | money in lots with more than one winner (i54 also counts them) |
| i55 | `desarrollo` p25 | NIFs that are both beneficiaries and winners |
| i49 | `inedito` i08, `inedito3` i28 | bids per tender, which no relation holds |
| i53 | `inedito` i09, `inedito3` i29 | grant money actually paid, which no relation holds |

Without them, `inedito4` has 13 answerable and 3 unanswerable questions: the chat scores 1/16 on the first try (i40)
and 2/16 with retry (i40, i51), and the pages give all figures for 6 of the 13 (i31, i36, i38, i39, i41, i52). Six of
the seven answerable repeats sit in a `/metricas` view (all figures for i34, i37, i48, i50 and i55, part for i54),
because that is where the data's obvious questions already live.

## How blind `inedito4` was

A separate Opus agent wrote all 25 rows from the brief in [`encargo-del-escritor.md`](encargo-del-escritor.md).
The brief described the CSV format and how the scorer compares results, so the agent had no reason to open
`src/boe_agent/pregunta/`. Its transcript has 32 tool calls, and I checked every one. Each ran inside its scratchpad
folder or ran the worktree's `.venv/bin/python -I` on a script there; its scripts connect only to 55442 as
`boe_demo_chat` in read-only transactions. No call names a path in the repository or its worktrees, and none
runs `git`, nor `cat`, `ls`, `grep` or `head` outside its own folder. It never saw the prompt, `datos/ejemplos_prompt.csv`, C12's
check, the pages or any row of `preguntas_demo.csv`; it had the header from the brief (`inedito3`'s writer had also
seen p01 and p02). Its own report:
[`informe-del-escritor.md`](informe-del-escritor.md).

Every reference ran twice as `boe_demo_chat` with the same non-empty rows, once by the writer
([`verificacion-del-escritor.txt`](verificacion-del-escritor.txt)) and again here
([`integracion.txt`](integracion.txt), all 20 equal, the slowest 0.49 s). I changed no row. I checked one
reading the notes leave open: "préstamos" in i36 is `instrumento` 2, and no other instrument is a loan.

## Why the chat fails

Run once; each line comes from its SQL in the output file, and the four starred lines were re-run here as the chat role.

- Splits "enero y febrero" into one row per month where the question asks for one total: i38 (and drops the NIF
  filter, so it counts every grant), i45. i31 asks per month, and Postgres rejected its SQL.
- Counts lot labels instead of lots: i34* (8 lots for ADIF instead of 112), i43* (13 works lots instead of 97).
  Without `representa_al_lote`: i54* (128 rows, 9,141,984,348.00, against 21 lots, 705,232,174.00).
- The wrong column or value: i33* (`nivel1 = 'MINISTERIO'`, no rows), i37 (the procedure in `tipo_contrato_raw`, as
  `inedito3`'s i24), i42 (`'AUTONOMA'` and a column that does not exist), i46 (Andalusia by the body's name), i41
  (a lot label and an unrelated NIF), i36 (the month-end view, no loan filter).
- Traps the notes name: i48* keeps the winners with no NIF (272,116,818.22 at the top, as a NULL NIF), i55* skips
  the case fold (95 instead of 97), i47 joins its counts back to every grant row, i39 timed out at 10 s searching
  names.
- Unanswerable, yet answered with SQL: i35 (SMEs: own amounts per month, no SME filter), i44 (CPV cleaning:
  services by type), i49 (bids: announcements per lot). `es_pyme` and the CPV codes exist in `public.contrato`
  (§58) but no `demo_chat` view carries them.

### i52 fails on its reference's shape

The model returns all four figures right (5 grants, 22,488; 3 lots, 3,372,237.54), one row per ledger with NULLs
in the other columns. The reference returns them in one row, so the row counts differ. The question ends "Da
cada registro por separado", which a reader can take as "one row per ledger". The answer is fair, and the score
counts it as a fail. With it, the chat would be 4/20 on the answerable questions. I left the row as written,
since changing a question after reading the model's answer to it is no longer blind. The fix for a later set:
reword i52, or write its reference as two rows.

## Other doubts

- i31's figures are on the pages only as denominators of the companion rows of `/metricas` for each month. A
  reader has to know that "bandera blanda: 0/41178 [concesiones vigentes, del periodo]" carries the month's count.
  I graded it "all"; graded "part", the pages give all figures for 10 of 20.
- i46 reads "con sede en Andalucía" as the buyer's NUTS code (`ES61%`). The question never says NUTS.
- i55's 97 is a row count in a view's header, not a figure in a row.

## Setup

- Code: this branch, `claude/nervous-pike-0afa4f`, at `2c3a54b` (on top of `main` `1ce3e4f`, merged in as
  `f4e333e`). Clean before and after the run ([`pasada.log`](pasada.log); its `limpia=1` at the start is the log
  file itself, then being written in this folder). The prompt was not changed and nothing was re-baked.
- The slice check: `inedito4` is in `evaluacion.TRAMOS` and `evaluar_preguntas.TRAMOS`, and the test that a blind
  slice is whole now takes a size per slice (`inedito4` 25 with 5 unanswerable, the others 10 with 3). Test-first,
  five tests red before the change. Three mutations went red: the size changed, the slice dropped from the check,
  and dropped from the loader's tuple.
- Scoring copy 127.0.0.1:55442, rebuilt for this run from `despliegue/datos/boe_demo.dump` (the post-O-7 dump of
  10:06, sha256 `ba2540c9dd27…`) through `pgvector/pgvector:pg16`, the demo's `initdb` scripts and the roles file
  of `676d700`, the commit `inedito3`'s copy was built from ([`reconstruir_copia.sh`](reconstruir_copia.sh)).
  `main`'s roles file adds one `GRANT SELECT ON public.v_retraso_convocante TO boe_demo_paginas`, which needs
  `0038`; the dump predates it and `initdb` stopped there. That grant is for the pages role, so the chat role sees
  what it saw on `inedito3`'s copy. No migration was applied.
- Checks before any model call ([`chequeo_copia.txt`](chequeo_copia.txt), [`chequeo_copia.py`](chequeo_copia.py)):
  the fingerprint from the copy is `27f0f04ff1fd`, equal to `instrucciones.HUELLA`; migrations `0001` to `0037`
  (37 rows); 1,648 current contracts and 91,236 current grants; the chat's companion card in 0.10 to 0.13 s; the
  chat role cannot read `importe`; none of the 9 natural persons' NIFs appears, separators stripped, in any of
  the 134 text columns the chat reads.
- Run: one pass, 21:14:57 to 21:21:27, with only this model loaded in Ollama. Median latency 10.4 s, maximum 45.5 s.
  The scorer unloads the model at the end.
- 5433 was not touched. 5434 was read once, as the pages role, for `retrasos`.
