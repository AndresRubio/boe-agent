# A9, B11, B13 — three cheap fixes the owner sees. Design and plan, 2026-10-16

`pendientes.md` §2–§3. The owner asked for the app to be finished on January–February 2025
before more months load (PROGRESS §55, memory), and for these three first. No migration, no
live request. Every figure below is a read-only `SELECT` on 5433 (`0001`–`0033`), 2026-10-16.

## A9 — "commitments, not disbursements" is printed nowhere

`ingestion/00-decisions.md` decision 5: *"Commitments, not disbursements, labelled
everywhere"*; and §"What it measures": *"Every published figure carries that label."* `grep`
finds the label in no source file.

**Decision.** One constant, in a module both `comandos/` and `web/` may import under
`AGENTS.md`'s layering (look where `AVISO_PRIORIDADES` lives and whether `dominio/` fits
better), worded in Spanish like the house's other notices, e.g.:

> Las cifras son compromisos (concesiones otorgadas, contratos formalizados), no pagos: lo
> concedido o adjudicado no es lo que llegó a pagarse.

Printed:

- by every command that prints money — at least `metricas`, `ficha` and `conciliacion` (find
  any other with `git grep -l 'euros\|ayuda_equivalente\|importe' src/boe_agent/comandos`);
  ingestion runs' summaries (`barrido_boe`, `cola`, `proyeccion*`) are operational reports, not
  published figures, and stay as they are;
- on every web page, once, in the base template, so a page that shows a figure cannot omit it;
- **not** in the chat's prompt (it would change the fingerprint `3ef39f777eb8`, C8's bundle).
  The chat page shows it through the base template like every page.

## B11 — `proyeccion_boe` counts days with no edition as failures, so every range exits 1

`proyectar_ventana` raises `VentanaSinDocumentos` when L0 holds no announcement for the day,
and `proyectar` counts it in `fallos`, so `proyeccion_boe 2025-01-01 2025-02-28` exits 1 with
11 "failed" windows (PROGRESS §40). The store already says why those days are empty: the latest
`observaciones_boe` row of each is `sin_edicion` (2025-01-05, -12, -19, -26, 02-02, -09, -16,
-23: Sundays) or `sin_5a` (2025-01-01, -06, -07: a summary with zero 5A announcements). 48
days are `completo`; 0 `incompleto` or `fallo`.

The invariant in the module docstring stands — *"ese día no tuvo contratos" y "ese día no se ha
recogido" son afirmaciones distintas* — and the fix makes the code tell them apart instead of
calling both a failure:

- a day with no announcements in L0 whose **latest** observation is `sin_edicion` or `sin_5a`
  is **empty by the source**: not a failure, counted in the range summary under its own key
  (e.g. `vacias_por_la_fuente`, with the days listed), contributes no formalisations to any
  rate, and does not change the exit code;
- a day with no announcements and **any other** latest observation (none, `fallo`,
  `incompleto`, `completo`) is still `VentanaSinDocumentos`, a failure — "not collected", or
  L0 disagreeing with its own observation, which is worse;
- the single-day path (`proyeccion_boe 2025-01-05`) says the same thing and exits 0 for an
  empty-by-the-source day.

Expected on 5433 (checked on a clone, never on 5433 itself: `proyeccion_boe` is `[writes]`):
`proyeccion_boe 2025-01-01 2025-02-28` exits 0, 11 empty by the source, 0 failures, 1,648
contracts `sin_cambios`.

## B13 — `/metricas` shows the first 20 rows by key, not by money

`metricas.COLUMNAS` orders every view by its key (`convocante_id`, `clave`, `nif_organo`, …)
and `MAXIMO_FILAS = 20` cuts there, so the 20 rows shown are the lowest ids, not the largest
amounts. Order by money, then the key as tie-break, so two runs agree:

| view | order |
|---|---|
| concentracion_convocante, dependencia_beneficiario, pares_repetidos, concentracion_organo, procedimiento | `euros DESC`, then the current key |
| composicion | `libro, eje, euros DESC, valor` (each axis stays together) |
| solapamiento | `euros_contratos DESC, euros_concesiones DESC, nif` — the two ledgers are never summed, not even to sort |
| fin_de_mes | `mes` (a time series) |
| ruta | unchanged (a fixed nivel1 order) |

`NULL` euros, if a view can produce them, go last (`NULLS LAST`).

## Plan (one subagent, tests first)

1. B13: the order in `COLUMNAS`; tests that the rows printed are the largest by money with the
   key breaking ties, per view; the web page shows the same lines.
2. B11: `observaciones_boe`'s latest row read once per empty day (a `db/` function, not SQL in
   `comandos/`); the summary key; the single-day path; tests for the two empty-by-the-source
   outcomes, the not-collected case, the `completo`-but-empty contradiction, and the exit code.
3. A9: the constant, its printing in each money command and in `base.html`; tests that each
   command's output and every page carry it, and that the chat's fingerprint is unchanged.
4. Each test seen red under one mutation, restored byte-identical. Full suite at the end.
