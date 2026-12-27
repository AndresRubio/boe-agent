# Unit S9c — "Several winners in one lot" Design, 2026-10-01

> **Status: built and merged (`14bea0f`, 2026-10-01); `0029` applied on 5433 and the 213 false versions deleted there (`PROGRESS.md` §40).** Design revised after an adversarial review (2026-10-01). Asked for by the owner,
> 2026-09-30/10-01, after the January–February BOE re-projection exposed the bug. Five
> decisions are the owner's (§6).

## 1. What happened, measured

`contrato` keeps one current row per `(documento_id, coalesce(lote,'-'))`
(`contrato_vigente_unico`, `0010:141-142`; `db/contratos.py::_vigente`). The parser emits one
`Contrato` per winner per lot. When a lot has several winners, each save closes the previous
winner's row (the rows hash differently, `anuncios.py:307-308`), so only the last stays
current, and every re-projection swaps them again.

Measured on 5433 after S9b's re-projection (2026-09-30/10-01, read-only):

- parsed 1,648 contracts, 1,542 current: 106 winners missing;
- 20 lots in 4 announcements have several winners, 126 winner rows: `BOE-B-2025-6071` (6 lots,
  72 winners), `BOE-B-2025-2696` (5 lots, 35), `BOE-B-2025-105` (8 lots, 17, all at 0,00),
  `BOE-B-2025-1075` (1 lot, 2);
- 220 closed contract versions: 213 were closed by a different winner of the same lot
  (the swapping, from the two runs of 2026-09-30) and 7 by the same winner (S6b's reparse,
  2026-09-25, legitimate);
- in every announcement the number of `Nombre` fields in the winners block equals the number
  of winners parsed: no winner is dropped by the parser, so 106 is exact;
- 87 winners carry a masked NIF (`****1234*`); no lot has the same mask twice;
- the key of §2.1 is unique over all 1,648 parsed contracts.

Money. In these framework agreements each lot holds numbered contracts ("Contrato
01/2025"…), one per winner, and the BOE prints a "Valor de la oferta seleccionada" per contract.
In 19 of the 20 lots it prints the same figure for every contract of the lot: the
agreement's ceiling for the lot, shared by its winners (lot 10 of 6071: 26 winners, each at
€190,000,000; lot 1 of 2696: 7 at €91,200,000). Summed per winner, 6071 and 2696 alone would
add €9.09B; counted once per lot, €0.68B. One lot (1075 lot 1) prints two different
amounts (€26,174,725 and €26,255,000); the parser keeps one amount per lot
(`anuncios.py:283-299`) and gives both winners the last one.

Lot-less announcements that number their contracts (4 announcements, 12 contracts, e.g.
`BOE-B-2025-417`): the parser files each contract as its own lot. Three of them print
different amounts per contract (separate awards, correctly summed). One, `BOE-B-2025-385`, is a
framework agreement printing the same €2,017,174 for both winners, so its ceiling is counted
twice (€2.02M). Named, not fixed (§5).

No step ever closes a contract without replacing it (the only `SET valid_to` is followed
by an INSERT, `db/contratos.py:232-261`), so `v_cobertura`'s contracts `registros retirados`
can only be 0, and a winner a correction drops would stay current forever.

## 2. What S9c builds

### 2.1 The grain: one current row per announcement, lot and winner

- The winner key, defined once, as an `IMMUTABLE` SQL function in `0029`:
  `clave_adjudicatario(nif text, nombre text)` = `nombre` when `nif IS NULL OR nif LIKE '%*%'`,
  else `upper(nif)`. A masked NIF is not a NIF (DS9c-4); `upper` because the source varies
  case (`0025` §(b)). The index, `db/contratos.py`, the `v_cobertura` grouping and the
  representative-row ordering all call it. Ordering uses `COLLATE "C"`.
- `0029`: drop `contrato_vigente_unico`, create it on `(documento_id, coalesce(lote,'-'),
  clave_adjudicatario(nif_adjudicatario, adjudicatario_raw)) WHERE valid_to IS NULL`. It cannot
  fail on current data (the old key was narrower).
- `db/contratos.py`: `_vigente` and the closing `UPDATE` in `guardar_contrato` match on the
  three-part key; `vigentes()` orders by it.
- Duplicate-key guard. Before writing anything for an announcement, `proyectar_ventana`
  checks that its parsed keys are unique. If not, the whole announcement goes to quarantine
  (`sin_adjudicatarios`, `detalle` naming the repeated key) and nothing is written. Without
  this, two rows with one key would swap on every run, the bug this unit fixes.
- Closing the absent, per lot (new). After an announcement's lots are written,
  `cerrar_ausentes` closes the current rows of that announcement that the parse no longer
  contains, lot by lot:
  - in a lot with no rejected row (S9b), keys absent from the parse are closed;
  - every current row of a lot that no longer appears in the parse is closed;
  - a lot with a rejected row is never touched (a row not understood is not absent);
  - the parser-quarantine path closes nothing.
  It reads the current keys first and issues an `UPDATE` only when there is something to
  close, so a clean re-run still writes nothing. It returns the closed keys; the window's
  result and the range summary report them as `retirados`, and separately as `sustituidos`
  those in a lot where the same pass inserted a new key. Closing is the table's usual
  `SET valid_to = now()`; nothing is deleted.
- *(Added 2026-11-16, `PROGRESS.md` §106, R-9.)* An announcement whose latest reading has a
  modality that says it awards nothing (`anuncios.MODALIDADES_SIN_ADJUDICACION`: `Licitación`)
  brings no lot, so `cerrar_ausentes` with no keys closes every current row of it, and
  they count as `retirados`. A modality that is missing, empty or unknown closes nothing: the
  reading says the announcement is not a formalisation it understands, not that it awards
  nothing. `Otros` and `Adjudicación` close nothing either; on 5433 `Otros` holds a
  formalisation and corrections of formalisations.
- A key change is a new row plus a closed one, not `modificado`: name-only to NIF, a fixed
  typo in a name-only winner, a NIF that loses its mask. It shows as `sustituidos`. So the
  parser must not change how `lote`, `adjudicatario_raw` or `nif_adjudicatario` are extracted;
  a test pins every fixture's keys.
  One exception, at the owner's word on 2026-11-17 (ING-2, `PROGRESS.md` §111, parser `anuncios_l1/8`): the
  names the parser reads from the raw XML with a regex (`adjudicatario_raw`, `organo_raw`, the department) are
  unescaped as an XML parser would give them, so a published `A & B` is stored as `A & B` and no longer as
  `A &amp; B`. The raw name is a name-only winner's key, so those rows change key on the next projection and
  show as `sustituidos`; a winner with a NIF keeps its key and is re-versioned as `reparseado`. The fixtures'
  keys stay pinned, since none of their names holds an entity.

### 2.2 Money counted once per lot

- Parser (DS9c-6): the amount is read per contract. A winner's group and a value's group
  are matched on the segments between the block root and the field (`L.C` in `R.L.C.f`); the
  root differs between blocks (12 vs 13) and templates, so it is not compared. The match is neither by order nor
  by the "Contrato NN" text. If a lot has only a lot-level value (`R.L.f`), every winner gets it
  (today's behaviour). If per-contract values exist and a winner's contract has none, the
  announcement goes to quarantine `sin_importe`, as a missing amount already does.
  *(Added 2026-12-27, PROGRESS.md §133: a contract whose own value is there and cannot be read goes there too. It
  does not take the lot's.)* A value whose
  contract has no winner is reported in `parcial`. `PARSER_VERSION` goes up; only rows whose
  amount changes are rewritten (`fila_hash` has no parser version), but every still-broken
  announcement gets a new quarantine row, because the quarantine grain includes the version.
- `v_adjudicacion` (`0029`, existing columns unchanged, appended):
  - `adjudicatarios_del_lote`: current winners of the row's `(documento_id, coalesce(lote,'-'))`;
  - `importe_lote`: the largest amount among the lot's current rows, on every row;
  - `representa_al_lote`: true on exactly one row per lot, the one with the lowest `clave_adjudicatario`
    (`COLLATE "C"`);
  - `lote_sin_clave`: true when every current winner of the lot is `adjudicatario_sin_clave`;
  - `importe_propio`: the row's amount when the lot has one winner, else `NULL`.
  **Rule:** `importe_lote` may only be summed under `representa_al_lote`, and only under
  lot-constant groupings and filters (announcement-level columns: organ, procedure, domain;
  `anuncios.py:291-295`), never under a per-winner filter.
- The partition of contract money (DS9c-2, DS9c-5). Every lot falls in exactly one part:
  - total = `sum(importe_lote) FILTER (WHERE representa_al_lote)`;
  - sin clave = the same, `AND lote_sin_clave` (single-winner lots with a keyless winner,
    and shared lots where no winner has a key);
  - compartidos = the same, `AND adjudicatarios_del_lote > 1 AND NOT lote_sin_clave`;
  - own, with key = `sum(importe_propio) FILTER (WHERE NOT adjudicatario_sin_clave)`.
  Identity: own + sin clave + compartidos = total. A test checks it on fixtures with every case.
  "Shared" is always written `adjudicatarios_del_lote > 1`, never `importe_propio IS NULL`
  (`tests/db/test_metricas_texto.py:114-118`).
- Where it applies:
  - `v_metrica_composicion` (contracts branch): `euros` = total.
  - `v_metrica_procedimiento`: `euros` = total, `euros_sin_clave` = sin clave, `lotes` =
    `count(*) FILTER (WHERE representa_al_lote)` (counts lot-less announcements too).
  - `v_metrica_concentracion_organo`: `euros` = total, `euros_sin_clave` = sin clave; the
    per-winner split (`euros_top1`, `hhi`, `con_clave`) from own-with-key; appended
    `euros_compartidos`. `adjudicatarios` counts keyed winners including those with only
    shared lots. `top1 = euros_top1/euros` has the shared money in its denominator; `hhi` is
    over own money only. Both said in the view's comment.
  - `v_metrica_solapamiento`: `euros_contratos` = `coalesce(own, 0)`; appended
    `euros_compartidos`: the NIF's shared lots, each lot's `importe_lote` once.
  - `organo.importe_adjudicacion_vigente` (`db/organos.py`) reads `v_adjudicacion` and sums the
    total (the raw-buyer grouping is lot-constant). `contratos_vigentes` counts winner rows: +106
    on 5433.
  - `ficha` (`db/ficha.py`, `comandos/ficha.py`) reads `v_adjudicacion`: `n` counts every
    winner row; the euro figure is own money (`importe_propio`, `NULLS LAST`), relabelled; a new
    "compartidos" block lists document, lot, `adjudicatarios_del_lote` and `importe_lote`.
  - `metricas` prints the new columns.
- `v_cobertura` (`0029` re-creates it from `0028`'s body with exactly these changes):
  - `dinero sin clave`: numerator sin clave, denominator total; population "euros adjudicados
    vigentes, una vez por lote";
  - `registros retirados` (contratos): at the key grain, counting keys with no current version over
    keys ever seen; population "adjudicaciones del BOE vistas alguna vez (documento, lote y
    adjudicatario)";
  - `dinero retirado` (contratos): at the lot grain, where a lot is retired only when none of its
    keys is current; its money is the largest last-version amount among its keys; numerator the
    retired lots' money, denominator total + that numerator. Withdrawing one winner from a live
    lot retires no money;
  - `lote sin procedimiento` and `lote adjudicado en 0,00 euros`: counted per lot
    (`representa_al_lote`; for 0,00, `importe_lote = 0`), population "lotes vigentes";
  - the `contratos vigentes` rows stay per winner row: each winner of a framework lot has its own
    contract;
  - appended: `'lote con varios adjudicatarios'` (shared lots / lots) and
    `'dinero en lotes compartidos'` (compartidos / total).

### 2.3 On 5433, after merge (DS9c-3)

1. One transaction, printed before commit: delete the closed versions that are (a) in the
   20 multi-winner lots of the 4 announcements, (b) closed by a successor in the same
   `(documento_id, coalesce(lote,'-'))` with `valid_from = valid_to` and a different winner
   key, and (c) whose own key is among the lot's keys in the latest parse. Print per-lot
   counts; **abort unless the total is exactly 213**. Not a migration (migrations never delete).
   It changes no published figure, only history: the only readers of closed rows are the two
   retirados rows, and none of the 213 counts as retired at either grain.
2. `proyeccion_boe 2025-01-01 2025-02-28` (applies `0029`). Expected: 106 `nuevo`; 1075 lot 1
   either one `reparseado` + one `nuevo` or one `nuevo` + one `sin_cambios` (the current row is
   the alphabetically last winner); 0 `retirados`; 1,648 current rows; the 11 no-edition /
   no-5A windows still exit 1.
3. `organos`, `cobertura`, `metricas`.

## 3. Tests

- Two real announcements become fixtures, copied byte-for-byte from L0: `BOE-B-2025-2696` (one
  ceiling per lot, several winners) and `BOE-B-2025-1075` (different amounts within a lot). A
  synthetic case covers a shared lot whose winners are all keyless, and one with a duplicated
  key.
- Text tests that pin last definers are reworded the way P5b did:
  `test_procedimiento_texto.py` :97 and :125, `test_metricas_nif_adjudicatario_texto.py` :42,
  `test_importe_cero_texto.py` (the companion's population). The new text test checks each body
  in `0029` equals its previous definer's with exactly the listed changes, that `v_adjudicacion`'s
  first `LIKE` is still the mask predicate (`tests/dominio/test_mascara.py:218-230`), and
  `test_metricas_texto.py`'s rules on the new metric bodies.

## 4. Implementation notes

- `Resultado` gains `retirados` and `sustituidos` with defaults; `_RESUMEN_CERO`, the range
  accumulation and the printouts carry them.
- Every read of `v_adjudicacion` now computes window functions over current rows (fine at 1.6k
  rows; to watch at the full backfill).

## 5. What S9c does not do

- No split of a shared lot's money between its winners: the BOE does not say how the ceiling
  will be used.
- No special case for lot-less framework agreements that number their contracts
  (`BOE-B-2025-385`, €2.02M counted twice).
- No change to the BDNS side; no new quarantine reason.
- Not covered: an announcement whose latest observation is no longer a formalization keeps its
  rows current; between per-row commits and `cerrar_ausentes`, a reader can briefly see a
  replaced winner beside its replacement.

## 6. Decisions

| # | decision | whose |
|---|---|---|
| DS9c-1 | the grain is `(documento_id, lote, winner key)`, key = NIF else name | owner, 2026-09-30 |
| DS9c-2 | a shared lot's money counts once per lot, at its largest printed amount; per-winner figures never sum it | owner, 2026-10-01 |
| DS9c-3 | delete the 213 false versions on 5433 | owner, 2026-09-30 |
| DS9c-4 | a masked NIF is not a NIF: the key falls back to the name | owner, 2026-10-01 |
| DS9c-5 | a shared lot whose winners all lack a key counts as `sin clave`, not shared | owner, 2026-10-01 |
| DS9c-6 | the parser reads the amount per contract, matched on the `L.C` segments | controller, following DS9c-2 |
| DS9c-7 | close absent winners lot by lot, read before write | controller: the new grain needs it; review I1/I3 |
| DS9c-8 | duplicate keys quarantine the announcement | controller: review C4 |
| DS9c-9 | `dinero retirado` stays at the lot grain | controller: review C1, follows DS9c-2 |
