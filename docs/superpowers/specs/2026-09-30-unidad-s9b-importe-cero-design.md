# Unit S9b — "Awards published at 0,00 euros" Design, 2026-09-30

> Status: built and merged (`7934242`, 2026-09-30); `0028` applied on 5433 (`PROGRESS.md` §40). Asked for by the owner, 2026-09-30: store the BOE's 0,00 as published
> ("Store 0.00 as published"), and fix the build so one rejected contract no longer drops
> the rest of its day.

## 1. What happened, measured

The owner loaded BOE January and February 2025 through the queue on 2026-09-30: 59/59 days
`hecho`, 1,815 documents in `l0_documentos`. `proyeccion_boe 2025-01-01 2025-02-28` then
exited 1: 36 windows projected (1,156 contracts, 0 quarantined) and 23 failed.

| failed windows | why |
|---|---|
| 8 Sundays | no edition (`observaciones_boe.desenlace = sin_edicion`), expected |
| 2025-01-01, -06, -07 | an edition with no section 5A (`sin_5a`), expected |
| 12 weekdays | every announcement stored (`completo`, e.g. 45/45), but a lot at 0,00 euros broke `contrato_importe_positivo`; `ContratoIncoherente` escaped `proyectar_ventana` and the rest of the window was never projected |

On those 12 days 492 contracts parse and 141 were written: 351 are missing, lost to 42
lots at 0,00.

The 0,00 is what the BOE publishes, not a parser error. Read from L0: "Valor de la oferta
seleccionada: 0,00 euros". Parsed in memory over all 1,764 stored announcements of the 48
publishing days (read-only, 2026-09-30): 1,238 formalizations, 1,648 contracts, 42 at
0,00 in 19 announcements (22 in `BOE-B-2025-105`), none negative, no other source CHECK
broken by any contract. By type: 25 Suministros, 17 Servicios. 25 of the 42 come from
announcements that say *acuerdo marco* (the money comes later, in the contracts based on
it); the rest include service concessions (a bar-cafetería, a restaurant with vending, paid
by users, not the administration) and zero-cost services (bank accounts for a mutual fund).
0,00 means "the buyer pays nothing at award", which is a fact about the award.

`0010`'s comment ("un contrato adjudicado en cero no es un dato, es el cuarto invariante")
was measured on one day, 2025-01-15 (minimum €4,526.60). Two months show it is wrong.

## 2. What S9b builds

### 2.1 Migration `0028_importe_cero.sql`

- `contrato`: drop `contrato_importe_positivo`, add `contrato_importe_no_negativo`
  `CHECK (importe_adjudicacion >= 0 AND importe_adjudicacion <> 'NaN' AND
  importe_adjudicacion < 'Infinity')`. The NaN/Infinity clauses stay for the reason `0010`
  gives. The name changes because a guard named "positivo" that admits zero is the
  project's characteristic defect (the guard saying one thing while enforcing another).
- `contrato_cuarentena`: drop and re-add `contrato_cuarentena_invariante_conocido`
  with one more value, `contrato_incoherente` (§2.2). The set stays closed.
- `v_cobertura`: re-created as `0027`'s body, character for character, plus one
  `contratos` row at the end:
  `'lote adjudicado en 0,00 euros'`, `count(*) FILTER (WHERE importe_adjudicacion = 0)` over
  `count(*)`, population `'lotes vigentes (filas vigentes de contrato)'`, `FROM
  v_adjudicacion`. `metricas` prints it after every contracts metric and `ficha` after the
  contracts block, with no code change (they print every `contratos` companion).
- No other view is re-created. `v_adjudicacion` (0026) and the two metric views (0025) keep
  their last definers.
- The header says `0010`'s comment is superseded and why, with the measurement above.

### 2.2 `proyeccion_boe`: a rejected lot no longer ends the window

In `proyectar_ventana`, `db_contratos.guardar_contrato` raising `ContratoIncoherente` for a
lot is caught per announcement:

- the announcement's other lots are still written (each commits on its own, as today);
- the announcement gets one row in `contrato_cuarentena` through
  `poner_en_cuarentena`, `invariante = 'contrato_incoherente'`, `detalle` naming each
  rejected lot and constraint (`lote 3: contrato_importe_no_negativo`), `parcial = NULL`;
- it counts once in `cuarentenados` and is not marked resolved in that pass;
- the window goes on to its next announcement.

`ContratoIncoherente` leaves `_FALLOS_DE_VENTANA`, since it no longer escapes a window. The
day and range quarantine guards see these announcements like any other quarantined
formalization. After `0028` no measured lot is incoherent, so this path is for the next
anomaly, not for the 42.

### 2.3 After merge (on 5433)

`proyeccion_boe 2025-01-01 2025-02-28` applies `0028` (every writing command applies pending
migrations) and re-projects: the 351 missing contracts come in as `nuevo`, the rest as
`sin_cambios`. Then `organos`, `cobertura`, `metricas`. The 11 no-edition / no-5A windows
still exit the range with 1, as designed.

## 3. What a 0,00 lot does downstream (traced 2026-09-30)

Nothing divides by an amount and nothing filters `> 0`. **Euro sums do not change; every
count includes the 0,00 lots.** The effects, view by view:

- `v_metrica_concentracion_organo`: `adjudicatarios` counts a winner at 0 €; where the
  only keyed winners are at 0 and some winner without a key has money, `euros_top1` becomes
  `0.00` (printed `0.000%`) instead of `sin clave`; where every winner is keyed and at 0,
  `euros` is 0, so `top1` prints `0.00/0.00 = sin denominador` and `hhi` prints `-`. All
  are true statements about real winners (final review, 2026-09-30).
- `v_metrica_solapamiento`: a NIF with grants and only 0 € contracts is an overlap with
  `euros_contratos 0.00`, a real public contract, printed as a pair.
- `v_metrica_composicion` and `v_metrica_procedimiento`: lot counts rise, euros do not.
- `ficha`: `n vigentes` includes them; they sort last.

Decided (controller): the metric views are not changed. A 0,00 award has a real winner
and a real buyer, so counting it is correct; hiding it would drop the winners decision 16
keeps. What was missing is the name, and §2.1's companion row gives it beside every
contracts figure.

## 4. Decisions

| # | decision | whose |
|---|---|---|
| DS9b-1 | store 0,00 as published | owner, 2026-09-30 |
| DS9b-2 | rename the CHECK to `contrato_importe_no_negativo` (≥ 0, finite) | controller |
| DS9b-3 | one `v_cobertura` companion naming lots at 0,00, by count | controller |
| DS9b-4 | metric views unchanged; the companion names the zero lots | controller |
| DS9b-5 | a rejected lot quarantines its announcement (`contrato_incoherente`) and the window goes on; the announcement's coherent lots are written | controller, following the owner's "fix the build" |
| DS9b-6 | re-project January and February after merge | owner asked for the load; applying `0028` on 5433 is the owner's |

## 5. What S9b does not do

- No parser change: `_importe` already returns `Decimal('0.00')` and quarantines only a
  missing amount.
  *(Added 2026-12-27, PROGRESS.md §133: since then the whole value must be the amount, so one with anything
  else in it is quarantined as well.)*
- No new `sin_importe` meaning: 0,00 is an amount, not a missing one.
- No split of framework agreements from concessions: the BOE text distinguishes them only in
  prose. A later unit could, from `tipo_contrato` and the *acuerdo marco* marker.
