# A5: the contract metrics the grants side already has (top-3, dependency, repeat pairs). Design, 2026-10-17

`pendientes.md` §2, A5: *"Contract metrics lack top-3, funder dependency and repeat buyer→winner
pairs; none is listed as 'no computable'."* `postproceso/04-metricas.md` §Concentration asks for
all three "in both ledgers". The grants side has had them since P7 (`0019`); the contracts side
has only `v_metrica_concentracion_organo` (top-1 and HHI). Group 3 of the order the owner accepted
on 2026-10-16 ("finish the app on January–February first"). One migration, `0035`; no parser
change, no live request, no re-projection.

Every figure below is a read-only `SELECT` on 5433 (`0001`–`0033` applied), 2026-10-17, over
`v_adjudicacion` (1,648 current contract rows, 185 buyers).

## 1. Measured

- Rows with a usable awardee key (`NOT adjudicatario_sin_clave`): **1,483 of 1,648**, **942**
  distinct upper-cased NIFs. The 165 without a key are `v_cobertura`'s `adjudicatario sin clave`
  (165/1,648) and their money is `dinero sin clave` (€305,883,832.99 of €2,029,756,308.06).
- No row has a NULL `nif_organo` (`contrato sin comprador` 0/1,648).
- Awardees by number of buyers: 1 → 827, 2 → 85, 3 → 19, 4 → 6, 5 → 3, 6 → 1, 8 → 1. So
  115 of 942 keyed awardees sell to more than one buyer; in 7 of them the principal buyer holds
  less than half of the awardee's own money.
- 52 keyed awardees win only shared lots, so their own money (`importe_propio`, NULL on a
  shared lot by `0029` (f)) is 0.
- Buyers by keyed awardees: 1 → 59, 2 → 29, 3 → 19, 4+ → 70; 8 buyers have no keyed awardee
  at all (their `euros_top1` is NULL today).
- Top-3 against top-1, for the four largest buyers by money: Q2801660H 33.4% vs 14.6%, S2817015G
  15.4% vs 7.0%, S2800811H 43.4% vs 19.2%, S2801401G 52.6% vs 33.8%. The largest, S2801213F
  (€676,960,000.00), has top-1 = top-3 = 0: all its money is one lot shared by 39 awardees.
- There are 1,107 pairs (buyer, keyed awardee). 118 span more than one announcement, **31** span both
  months, and 89 have several lots in one announcement (a repeat inside one tender, not across
  tenders). The largest two-month pair: Q2801660H → A28512598 (Siemens Rail Automation),
  2 announcements, €22,035,177.77.
- Each announcement has exactly one publication day (§55's measure: 0 current announcements with
  more than one `ventana`, 0 without one).

## 2. Decisions

### DA5-1 Three new views; no existing view changes (reversible until `0035` is applied)

Adding `euros_top3` as a column of `v_metrica_concentracion_organo` would be the obvious place.
It is not taken: the chat reads that view, `texto_del_esquema` lists its columns from the catalog,
and any new column changes the prompt fingerprint `3ef39f777eb8`, which means re-baking and
re-scoring the model (C8, the owner's call). The new views are not in `esquema.VISTAS`, so the
chat never sees them and its fingerprint stays. The pages role reads them (`RELACIONES_PAGINAS`,
the generated block of `roles_demo.sql`).

| view | grain | columns after `libro` | pair printed |
|---|---|---|---|
| `v_metrica_concentracion_organo_top3` | one row per buyer with current contracts | `nif_organo, adjudicatarios, euros, euros_top3` | `top3 = euros_top3/euros` |
| `v_metrica_dependencia_adjudicatario` | one row per keyed awardee | `nif, contratos, organos, euros, euros_organo_principal, organo_principal, euros_compartidos` | `principal = euros_organo_principal/euros` |
| `v_metrica_pares_organo_adjudicatario` | one row per (buyer, keyed awardee) | `nif_organo, nif, contratos, anuncios, meses_distintos, euros, euros_compartidos` | none |

When C8 re-bakes the chat, `euros_top3` can move into `v_metrica_concentracion_organo` and the
first view can go; recorded in `pendientes.md` with C8.

### DA5-2 The money and the key are the ones `v_metrica_concentracion_organo` already uses

- The awardee key is `upper(nif_adjudicatario)` over rows with `NOT adjudicatario_sin_clave`;
  rows without a key are left out of every new view, and the companions already count them
  (`adjudicatario sin clave`, `dinero sin clave`). No new `v_cobertura` figure.
- **Own money** is `coalesce(sum(importe_propio), 0)`, as in `concentracion_organo` and
  `solapamiento`: a shared lot gives its awardees 0 own money.
- `euros` of the top-3 view is the buyer's total, `sum(importe_lote) FILTER (WHERE
  representa_al_lote)`, the same denominator `concentracion_organo` pairs `euros_top1` with, so
  `top1 ≤ top3 ≤ euros` holds row by row. `euros_top3` is the sum of the three largest own-money
  totals among the buyer's keyed awardees (ties broken by NIF, `COLLATE "C"`), NULL when the
  buyer has no keyed awardee, as `euros_top1` is.
- **`euros_compartidos`** in the two per-awardee views is
  `sum(importe_lote) FILTER (WHERE adjudicatarios_del_lote > 1)` per awardee (or pair), each
  shared lot once per awardee: the same per-key exception `0029` (h) makes for
  `v_metrica_solapamiento`. It is never added to `euros` and never summed across rows (at 5433 the
  sum across awardees is €9.14 billion, because S2801213F's €677M lot counts once per each of its
  39 awardees). `0035`'s header says so, and the reporter's comment.
- `organo_principal` is the buyer with the most own money, ties broken by `nif_organo`
  (`COLLATE "C"`); `euros_organo_principal` is that money. An awardee with only shared lots has
  `euros = 0` and prints `principal = 0/0 = sin denominador`. *(Amended 2026-10-17 after the
  review: its `organo_principal` is NULL, because a tie at zero own money would otherwise name
  the lowest buyer by NIF as if it were the real principal.)*

### DA5-3 Repeat pairs count announcements and months

- `contratos` is rows (as everywhere), `anuncios` is distinct `documento_id`: two lots of one
  tender won by the same awardee are 2 contracts and 1 announcement (89 pairs at 5433).
- `meses_distintos` is the number of distinct **publication** months of the pair's announcements
  (`v_anuncio_publicado`, the date `0033` gave contracts). It is computed in its own aggregate
  over distinct (pair, announcement) and joined back by the pair, so an announcement with two
  days could never inflate `contratos` or `euros` (`0033` (c)'s reason for its `IN` form). An
  announcement with no L0 row adds no month; 0 such at 5433. *(Amended 2026-10-17 after the
  review: a pair none of whose announcements has an L0 day gets NULL, printed `-`, never 0. A
  pair with only some of them counts the known months; a companion for announcements without
  an L0 row belongs with A8b.)*

### DA5-4 Period

Each view takes `0033`'s predicate on the `v_adjudicacion` rows it aggregates, in the same form
(`documento_id IN (… v_anuncio_publicado … v_periodo …)`, first arm "no period set"), so a lot
enters or leaves whole and `meses_distintos`, top-3 and the principal buyer are computed inside
the period. Without a period each view returns all loaded data.

### DA5-5 The reporter

- `comandos/metricas.py`: `VISTAS` gains the three right after `v_metrica_concentracion_organo`
  (top-3, dependency, pairs), with their `LIBROS` (`contratos`), `COLUMNAS` and `PARES`. Order
  by money: `euros DESC NULLS LAST` then the key(s). Every block keeps its companions.
- `TABLAS_EXIGIDAS` gains the three, so `RELACIONES_PAGINAS` and `roles_demo.sql`'s generated
  block gain them too (the tests that tie them stay green by regenerating, not by editing).
- `pregunta/libros.py`'s `LIBRO_DE` gains the three (its test requires it to match `LIBROS`);
  that map is pure code, not prompt text.
- `/metricas` renders the new blocks through the same lines (`web/forma.py`); the page needs
  nothing new beyond what the generic block already does.
- The number "nine views" in docstrings and docs becomes twelve where it counts `v_metrica_*`.

## 3. Irreversible

`0035` is frozen the first time a writing command applies it on 5433. It is written here and
**not applied**: applying it is the owner's (it joins O-7, since any writing command applies
`0034` and `0035` together). It adds three views and touches nothing else, so a later change is a
new `CREATE OR REPLACE` in a later migration.

## 4. What the tests fix

- Each view on a seeded database, numbers computed by hand: a buyer with four keyed awardees
  (top-3 = the three largest, the fourth excluded; tie at the third place broken by NIF); an
  unkeyed awardee (in `euros`, not in top-3, no dependency or pair row); a shared lot (own money
  0, `euros_compartidos` the lot's amount for each of its awardees, `euros` of the buyer counts
  it once); an awardee with two buyers (principal, tie by `nif_organo`); a pair with two lots in
  one announcement (`contratos` 2, `anuncios` 1) and a pair in two months (`meses_distintos` 2,
  and 1 under a one-month period).
- `top1 ≤ top3 ≤ euros` on every row, against `v_metrica_concentracion_organo`.
- Period: each view under a period equals the view over only that period's rows (the same
  equality `test_periodo.py` asserts for the nine).
- The chat's schema text is identical before and after `0035` (as §58's
  `TestElChatNoVeLoQueAnade0034`).
- The report: the three blocks in place, each followed by `compañeras [contratos]:`, pairs printed
  as `n/d = %`; the web page shows them.
- Each new test seen red under one mutation, restored byte-identical.

Checked on a clone of 5433 (the `verify` skill's procedure): `0034` + `0035` applied, `metricas`
exits 0, the nine old blocks print the same bytes as before, and the three new ones match §1.
