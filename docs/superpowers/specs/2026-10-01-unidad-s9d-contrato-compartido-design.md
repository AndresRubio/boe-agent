# Unit S9d — "One contract, several winners, no lots" Design, 2026-10-01

> **Status: built and merged (`3718478`, 2026-10-01; pushed by the owner 2026-10-02); re-projected on 5433 and 385's old row deleted there (`PROGRESS.md` §41).** Asked for by the owner, 2026-10-01: after S9c's review the controller
> listed its own shortcuts and the owner asked to fix them ("fix sins if possible"), choosing
> **"Fix it now"** for `BOE-B-2025-385`, **"Commit it as a record"** for the 5433 cleanup
> script, **"Delete it after re-projecting"** for 385's old row, and **"Merge locally only"**.

## 1. What was measured (5433, read-only, 2026-10-01)

The winners block numbers its entries `R.N.f` or `R.L.C.f`. The second-level header (`R.N`)
says what `N` is. Over all 1,238 formalizations in L0 for January–February 2025:

| second-level header in the winners block | announcements |
|---|---|
| none (`R.f`, one winner, no lots) | 960 |
| `R.L Lote L:` — real lots; contracts below as `R.L.C Contrato <id>:` | 274 |
| `R.N Contrato <id>:` — no lots; one entry per contract | 4 (`-11`, `-385`, `-417`, `-589`) |

No announcement mixes the two headers; no `Contrato` id is empty. In the 4 lot-less ones the
parser stores `N` as `lote` (pre-existing: "each contract filed as its own lot", S9c §1). In
three of them every entry names a different contract (`9900775.01`…`.04`; `CPP 03/2024 AB - 1/2/3`;
`1585 LOTE 2/1586 LOTE 3`, …) and prints its own value: separate awards, summed correctly.
**`BOE-B-2025-385` is the only one where two entries name the same contract**
(`esDONES/2024/0001`, an *acuerdo marco* with two winners): it is one contract with two
winners, filed as lots 1 and 2, so its €2,017,174.00 is counted twice.

The same shape inside a real lot is already handled: `BOE-B-2025-1075` lot 1 has two
entries naming `CPP 01/2024 AB (DCCPI/OCPI)` and S9c counts that lot once.

## 2. What S9d builds

### 2.1 Parser (`anuncios_l1/6`)

When the winners block's second-level headers are `Contrato <id>` (not `Lote`), entries that
name the **same** `<id>` (stripped of spaces and the final `:`) are one contract: each gets as
`lote` the **lowest** `N` among the entries with that id. An empty id never groups (task review,
2026-10-01: 0 empty ids is a measurement of two months, not an invariant). Nothing else changes:

- amounts are still matched per entry on the `N.f`/`L.C.f` segments (S9c), so each winner
  keeps its own value; the lot's money counts once through `importe_lote` (DS9c-2);
- entries with distinct ids keep their own `N` (no change for `-11`, `-417`, `-589`);
- announcements with `Lote` headers or no header are untouched.

Why the id and not the amounts: two separate contracts can print equal amounts; the id is
what the BOE uses to say "this contract". Why the lowest `N`: it is already the `lote` of the
first winner's stored row, so only the later winners move, and it does not depend on text order.

`PARSER_VERSION` goes to `/6`. On 5433 the expected effect is exactly one key change:
385's second winner moves from lot `2` to lot `1` (`nuevo`), and lot `2` disappears
(`retirados` 1, its own lot, so not `sustituidos`).

### 2.2 After merge, on 5433

1. `proyeccion_boe 2025-01-01 2025-02-28`. Expected: 1,648 contracts — 1,647 unchanged,
   1 `nuevo` (385's second winner in lot `1`) — 1 `retirado` (its old lot-`2` row),
   0 `sustituidos`, 0 quarantined, the 11 expected window failures.
2. Delete the one closed row it leaves (owner, 2026-10-01): `documento_id = 'BOE-B-2025-385'`,
   `lote = '2'`, `valid_to IS NOT NULL`, and no current row in that lot; abort unless exactly 1.
   Same reasoning as DS9c-3: a row the parser made up, not something the BOE withdrew. Not a
   migration.
3. `cobertura`, `metricas`: `dinero retirado` 0, `registros retirados` 0, `lote con varios
   adjudicatarios` 21/1,541, money total €2,031,773,482.06 − €2,017,174.00 =
   **€2,029,756,308.06**.

### 2.3 The shortcuts the owner asked to fix

- **Tests left out of S9c** (final review "leave", owner "fix"): a winner listed at lot level
  (`R.L.f`) whose values exist only per contract → `sin_importe`; template B (root `5`) through
  `_segmentos`; the duplicate-key guard with a name-only key and a masked-NIF key, through
  `proyectar_ventana`.
- **Schema preflight**: `ficha` and `metricas` on a database without `0029` fail with
  `UndefinedColumn`. `clave_adjudicatario(text,text)` joins `MIGRACION_DE_FUNCION` (`0029`) and
  both readers check it, so they exit 2 naming `0029` like every other incomplete schema.
- **A record of the 5433 deletions**: `docs/superpowers/registros/` keeps the S9c script (213
  rows) and the S9d one (1 row), each with its dry-run and real output. Kept as documents, not
  in the package and not run by tests.

## 3. Tests

- Parser: a `BOE-B-2025-385` fixture (names fabricated, D7-7) gives 2 contracts, both lot `"1"`,
  each €2,017,174.00; a synthetic variant with distinct ids keeps lots `"1"` and `"2"`; every
  other fixture's keys and amounts unchanged (S9c's pinned list still holds); the three tests
  of §2.3.
- DB: the 385 fixture projected gives one lot with 2 winners, `representa_al_lote` once,
  `importe_lote` 2,017,174.00 counted once in `v_cobertura`'s total.
- Preflight: `ficha <NIF>`, `ficha <texto>` and `metricas` on a base migrated to `0028` exit 2
  naming `clave_adjudicatario(text,text) (migración 0029)`.

## 4. What S9d does not do

- It does not relabel the lot-less contract indices of `-11`, `-417`, `-589` as `NULL`: their
  money is right and changing `lote` would re-key them for no figure.
- No new migration: `0029` is frozen on 5433 and nothing in the schema changes.

## 5. Decisions

| # | decision | whose |
|---|---|---|
| DS9d-1 | fix 385 now | **owner**, 2026-10-01 |
| DS9d-2 | group lot-less entries by contract id; lot = lowest `N`; an empty id never groups | controller, on §1's measurement |
| DS9d-3 | delete 385's old lot-2 row after re-projecting | **owner**, 2026-10-01 |
| DS9d-4 | keep the deletion scripts as records in `docs/superpowers/registros/` | **owner**, 2026-10-01 |
| DS9d-5 | merge locally, do not push | **owner**, 2026-10-01 |
