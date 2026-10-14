# Unit P7b — "One awardee identity in the metric views" Design, 2026-09-24

Two of P7's seven metric views read a BOE awardee's NIF as stored, case and all.
`v_metrica_concentracion_organo` groups a buyer's awardees by `nif_adjudicatario`, and
`v_metrica_solapamiento` joins `entidad.nif = nif_adjudicatario`. Everywhere else the project
takes the awardee's identity to be `upper(nif_adjudicatario)`:
- F1's dossier matches contracts that way (DF1-4), because the BOE parser does not uppercase;
- P3b's `buscar_adjudicatarios` (`0024`) groups that way;
- `entidad.nif` is uppercased by `dominio/nif.py`.

P7b makes the two views agree. Migration `0025` re-creates both with
`upper(nif_adjudicatario)`, and changes nothing else.

**Found, not requested.** The owner was away when this was found (2026-09-24), while the next
unit was being measured. It is built under the owner's standing instruction to fix what can
be fixed without their decision. It changes no decision of theirs: it applies DF1-4, which
F1 settled, to the two views that predate it. `0025` is written and **unapplied on 5433**,
together with `0023` and `0024`. Applying it is the owner's call.

**Zero live requests were spent on this document.** Everything measured was read-only SQL on
5433 (2026-09-24), or code read line by line.

## 1. What exists, measured (read-only, 5433, 2026-09-24)

- `migraciones/0019_metricas.sql` is frozen on 5433. Only two of its views read the awardee's
  NIF: `v_metrica_concentracion_organo` at lines 229-237 (`ELSE nif_adjudicatario END AS nif`)
  and `v_metrica_solapamiento` at lines 247-259 (`SELECT nif_adjudicatario AS nif`,
  `GROUP BY nif_adjudicatario`, `JOIN entidad AS e ON e.nif = k.nif`). No other view, and no
  module under `src/`, reads it without `upper()`: `db/ficha.py` and `0024` both use it.
- 5433 today holds 7 current `contrato` rows, 0 of them with a lowercase NIF (the 7 is the
  count measured read-only on 5433 on 2026-09-24 by the controller, recorded in
  `2026-09-24-unidad-p3b-adjudicatarios-design.md` §1.3). The BOE fixture
  (30 contracts) holds 0 too. **No figure served today is wrong**: the defect is latent, and
  it would show as soon as the source published a NIF in lowercase.
- What a lowercase NIF would do:
  - In `v_metrica_concentracion_organo`, `B96863766` and `b96863766` count as two awardees,
    so `adjudicatarios`, `euros_top1` and `hhi` all describe a buyer that is less
    concentrated than it is.
  - In `v_metrica_solapamiento`, the lowercase contract never meets its `entidad` row (the
    `JOIN` is inner), so the company silently drops out of the two-ledger overlap. That is
    the "vanish in silence" DF1-4 was written against.

## 2. What P7b builds

`migraciones/0025_metricas_nif_adjudicatario.sql` holds two `CREATE OR REPLACE VIEW`
statements and nothing else:
- `v_metrica_concentracion_organo`, identical to `0019`'s body except that
  `nif_adjudicatario` inside the `CASE` becomes `upper(nif_adjudicatario)`;
- `v_metrica_solapamiento`, identical to `0019`'s body except that both occurrences of
  `nif_adjudicatario` (the `SELECT` and the `GROUP BY`) become `upper(nif_adjudicatario)`.

The column names and types do not change, so `CREATE OR REPLACE VIEW` is valid and no other
object is touched. Padding is kept as it is. If `upper(nif_adjudicatario)` is replaced with
`nif_adjudicatario` in `0025`'s two bodies, the result is `0019`'s two bodies character for
character. That is the text binding in §4.

Why the view and not the parser: uppercasing at parse time would change the `fila_hash` of
stored rows and write new versions on the next projection. That is a data change with its own
reprocessing cost, for a rule that every reader already applies.

## 3. What P7b does not build

- No change to the BOE parser, to `contrato`, or to any stored row.
- No change to the other five metric views, to `v_adjudicacion` (its `adjudicatario_sin_clave`
  does not depend on case), or to `comandos/metricas.py`.
- No new entry point and no new metric.

## 4. Done when — falsifiable, each with its mutation

| # | criterion | mutation that must turn it red |
|---|---|---|
| P7b-C1 | a buyer with current contracts to `B96863766` (100) and `b96863766` (50) and to `A08435356` (300) reads `adjudicatarios 2`, `euros_top1 300`, and an `hhi` computed over {300, 150} | drop `upper()` in `0025`'s concentration view |
| P7b-C2 | an entity `A08435356` with grants, plus contracts to `A08435356` and `a08435356`, reads ONE `v_metrica_solapamiento` row: `nif A08435356`, both contracts, both amounts | drop `upper()` in the `SELECT` or in the `GROUP BY` of `0025`'s overlap view |
| P7b-C3 | `0025` is the last migration defining each of the two views, holds exactly two `CREATE OR REPLACE VIEW` statements and no `TABLE`, `FUNCTION`, `INSERT`, `UPDATE`, `DELETE`, `DROP` or `ALTER` | add any other statement |
| P7b-C4 | replacing `upper(nif_adjudicatario)` with `nif_adjudicatario` in each of `0025`'s two bodies gives `0019`'s body exactly (`cuerpo_de_vista`) | change anything else in a body |
| P7b-C5 | P7's text guards (no coverage predicate, `libro` first in every branch) hold for `0025` too | put `v_cobertura` or `nif_beneficiario IS NULL` in a body |

Existing P7 tests (`tests/db/test_metricas*.py`, `tests/comandos/test_metricas.py`,
`tests/bdd/test_metricas.py`) must pass unchanged. *(2026-10-15: `tests/bdd/test_metricas.py` was retired by
Decision B, `PROGRESS.md` §51; its checks are in `tests/db/test_metricas.py`, `tests/comandos/test_metricas.py` and
`tests/db/test_definiciones_vigentes.py`.)*

## 5. Decisions

- **DP7b-1 (irreversible once `0025` is applied):** the awardee identity in the two views is
  `upper(nif_adjudicatario)`. A later change is a body-only `CREATE OR REPLACE VIEW`.
- **DP7b-2 (reversible):** the fix goes in the views, not in the parser (§2).

## 6. What this design cannot prove

- That any real NIF will ever arrive in lowercase. 0 of 37 measured contracts did (37 = 7 on
  5433, `2026-09-24-unidad-p3b-adjudicatarios-design.md` §1.3, + 30 in the BOE fixture, §1
  above). The criterion is proven on seeded rows.
- That `upper()` is the whole normalisation. A NIF with spaces or a hyphen (no format CHECK
  exists on `nif_adjudicatario`) would still split. That is the same limit P3b and F1
  already have, and it is measurable only after the backfill.
