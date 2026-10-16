# Unit A8 — A period for the metrics, and every report states its own. Design, 2026-10-16

`pendientes.md` A8: *"No period filters, and the metric views have no period grain: once more
months load, every figure mixes them."* And B8: *"`metricas` and the chat never state their
period; the prompt and the header hard-code enero y febrero de 2025."* The owner asked for
them to be done before the rest of 2025 loads (O-2), so that the first figure computed over
twelve months can be asked for one month and says which months it covers.

**Zero live requests were spent on this document.** Every figure is a read-only `SELECT` on
5433 (January–February 2025, `0001`–`0032` applied), taken 2026-10-16 after `0032` was
applied (O-1, same day).

---

## 1. Measured

### 1.1 The two dates

| ledger | date | where | measured |
|---|---|---|---|
| concesiones | `fecha_concesion` (award day) | `concesion`, `v_concesion_rollup`; indexed on current rows (`0007`) | 2025-01: 41,178 grants, €733,556,691.83 · 2025-02: 50,058, €4,111,535,424.01 |
| contratos | the BOE publication day | **not on `contrato` nor `v_adjudicacion`**. Only `l0_documentos.ventana` of the announcement (`endpoint = 'anuncio'`), one row per download | 1,238 current announcements; **0** with more than one `ventana`; **0** current contracts whose announcement is missing from L0. 2025-01: 635 announcements, 825 rows, €1,059,115,831.20 once per lot · 2025-02: 603, 823, €970,640,476.86 — sum €2,029,756,308.06, the whole-store figure |

The two ledgers are dated by **different events** (award vs publication). That is B10 and it
stays: a period means "grants awarded in it" and "contracts published in it", and the output
says so in words.

### 1.2 What has a period today

- `v_metrica_fin_de_mes` and `v_retraso_publicacion` are per award month; `v_cobertura` carries
  `ventanas del mes barridas` per month (`ventana = 'YYYY-MM'`) and `completitud del sumario`
  per BOE day. The other eight metric views have no date at all.
- `ficha` already states its period **from data** (`periodo barrido [concesiones]:` the month
  rows, `periodo observado [contratos]: N ventanas con sumario, first..last`).
- Hard-coded: the chat prompt (`pregunta/instrucciones.py`, "de enero y febrero de 2025", inside
  the fingerprint `3ef39f777eb8`), `web/plantillas/base.html` (`· ene–feb 2025` on every page),
  and the route-error measures (`metricas.py`, "enero de 2025"/"febrero de 2025": those are the
  labelled test sets' months, which is correct — they are not the data's period).

### 1.3 Who reads the metric views

`comandos/metricas.py` (ten read transactions, D5), the web `/metricas` page (the same
functions, role `boe_demo_paginas`), and the chat (role `boe_demo_chat`, which may not call
`set_config`: `despliegue/roles_demo.sql` revokes it from PUBLIC). The chat's schema text is
read from column names and descriptions, not view bodies.

## 2. Decisions

**DA8-1. The period is whole months, `AAAA-MM`.** `metricas [AAAA-MM [AAAA-MM]]`: none = all
that is loaded; one = that month; two = that range, inclusive. Months because every coverage
figure with a period is monthly (BDNS) or daily (BOE), `v_metrica_fin_de_mes` measures calendar
month ends, and `v_metrica_pares_repetidos` counts distinct months — a period cut mid-month
would make each of those a partial figure without saying so. Reversible: a day grain can be
added later behind the same setting.

**DA8-2. The period reaches the views as two transaction-local settings, read by one helper
view.** Views take no parameters, and functions would mean nine bodies copied into functions
(D2), new signatures in `roles_demo.sql`'s wrappers and in the chat's grants. Instead:

- `SET LOCAL boe.periodo_desde = 'AAAA-MM-01'` and `SET LOCAL boe.periodo_hasta = <first day of
  the month after>` (half-open), issued by the reader inside its one read-only transaction. A
  custom setting needs no privilege to `SET`, so the pages role can; the chat's guard admits
  only a `SELECT`, and `set_config` is revoked, so the chat cannot.
- `v_periodo(desde date, hasta date)`: one row, `nullif(current_setting('boe.periodo_desde',
  true), '')::date` and the same for `hasta`; NULL when unset (or reset to `''` after a
  `SET LOCAL` ends). A view inside a view runs with the owner's rights, so no grant is needed.
- `v_anuncio_publicado(documento_id, fecha date)`: `SELECT DISTINCT documento_id,
  ventana::date FROM l0_documentos WHERE endpoint = 'anuncio'` — the contracts' date, named
  once.
- Migration **`0033_periodo.sql`** creates those two and re-creates the nine `v_metrica_*`
  views with the body of their last definition plus **only** the period predicate, applied
  **before** any aggregation or window: grants `(p.desde IS NULL OR fecha_concesion >=
  p.desde) AND (p.hasta IS NULL OR fecha_concesion < p.hasta)`; contracts the same on the
  announcement's `fecha`, written so that with no period set the predicate is true **without**
  reading `v_anuncio_publicado` (a contract is never dropped by the join when no period is
  asked for). Columns, names and order do not change, so the chat's schema text and its
  fingerprint do not change, and `CUANTAS_METRICAS` stays 9.
- With nothing set every view returns exactly what it returns today. That is the property the
  tests pin first.

Irreversible part: `0033` freezes when the first writing command runs on 5433 (the owner's,
O-7 below). Everything else is reversible.

**DA8-3. Per view, what "in the period" means** (each filter goes on the rows that are
aggregated, never on the result):

| view | filtered rows |
|---|---|
| `concentracion_convocante`, `dependencia_beneficiario`, `pares_repetidos`, `composicion` (grant branches), `fin_de_mes`, `ruta` | grants awarded in the period |
| `concentracion_organo`, `procedimiento`, `composicion` (contracts branch) | contracts whose announcement was published in the period; a lot is whole, because the lot's window functions in `v_adjudicacion` run before the filter and the date is per announcement |
| `solapamiento` | each side by its own date; a NIF is in the view only if it has both in the period |

`v_metrica_ruta` beside its error: the error is measured on fixed labelled months and keeps
saying which; that line does not move with the period.

**DA8-4. Companions.** `v_cobertura` keeps no period (re-creating its 0032 body with a
predicate on every row is a unit of its own, A8b). So a filtered report prints:

1. a **period block** before the first metric, from data: the requested months; for
   concesiones the `ventanas del mes barridas` rows of the months in the period (the same lines
   `ficha` prints), and for contratos the `completitud del sumario` days in the period
   (`N ventanas con sumario, first..last`). A month in the period with no swept window is
   printed as such — "no hay ceros: hay datos sin mirar" — never left out;
2. the metrics, each followed by its companions as today, under the header
   `compañeras [<libro>] (de todo lo cargado, no sólo del periodo):` when a period is set.

Unfiltered, the period block still prints (B8: the report states its period from data); the
companions' header is unchanged.

**DA8-5. One snapshot.** `leer_metricas` moves to `lectura.leer_varias` (one `REPEATABLE READ
READ ONLY` transaction): the settings must hold for every query, and D5 (ten transactions)
goes with it.

**DA8-6. The web.** `/metricas?desde=AAAA-MM&hasta=AAAA-MM` (either may be absent; `hasta`
alone is refused like `desde > hasta`), a malformed value is a 400 page saying what form is
expected. The page body stays "the lines the command prints". `base.html` loses `· ene–feb
2025`: the header has no data source to state a period from, and the home page already shows
what is loaded.

**DA8-7. Not in this unit, recorded in `pendientes.md`:**

- **The chat's period sentence** (B8's chat half) and its dating of contracts vs grants (B10):
  any edit to the prompt changes the fingerprint, so the model is re-baked and re-scored — the
  owner's call, bundled with C8.
- **`buscar`**: four of its five corpora are dimensions with no date; only
  `buscar_convocatorias` and `buscar_adjudicatarios` count things that have one, and changing
  their signatures reaches the chat's wrappers. Left as A8c.
- **`v_cobertura` per period**: A8b.

## 3. What the tests pin

- With no setting, each of the nine views returns the same rows as before `0033` (seeded
  fixture, compared to the rows the previous definitions return in the same database).
- A period covering everything returns the same rows as no period; a period with no data
  returns zero rows from every view.
- Additive figures split by month and sum back: `fin_de_mes`, `composicion` euros, `procedimiento`
  euros per month equal the unfiltered figures; non-additive ones (`hhi`, top-1, `meses_distintos`)
  are computed inside the period (a seeded pair across two months has `meses_distintos = 1`
  under either month and 2 unfiltered).
- A shared lot is never split: under a period, its winners all appear or none do.
- `solapamiento` under a period requires both sides inside it.
- After a `SET LOCAL` transaction ends, a new transaction on the same connection sees no
  period (the `''` case).
- The rules in `test_definiciones_vigentes.py` hold on `0033`'s definitions with no edit.
- The CLI: argument forms, exit 2 on malformed or inverted months, the period block's lines,
  the companions' header under a period, every query in one transaction.
- `0032` enters `CONGELADAS` and its own text checks
  (`test_cuarentena_por_registro_y_reflejo_texto.py`) are deleted in the same change
  (`pruebas.md`).

## 4. Verification on 5433 (read-only, before `0033` is applied there)

`0033` is not applied on 5433 by this unit. The same check as O-1: run `0033`'s body inside a
transaction that rolls back, set the period, and compare `metricas 2025-01` + `metricas 2025-02`
against the unfiltered figures of §1.1 (euros per month, once per lot for contracts).
