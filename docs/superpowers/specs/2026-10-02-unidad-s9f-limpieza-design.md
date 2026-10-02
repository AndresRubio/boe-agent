# Unit S9f — Tidy-up of the deferred review minors, Design, 2026-10-02

> **Status: built and merged locally (`67f28d4`, 2026-10-02, not pushed); `0031` applied on 5433 (`PROGRESS.md` §43).** Asked for by the owner, 2026-10-02 ("go ahead with 5, 6 and 7"), after
> the controller listed what was left once S9e was pushed: the S9e docs that still say "not
> pushed" (5), four minors deferred by S9c's and S9b's reviews (6), and two shortcuts S9e's
> final review left in tests (7). None of them moves a figure on 5433.

## 1. The items, as measured in the code

| # | where | what | change |
|---|---|---|---|
| 5 | `PROGRESS.md` header and §42, S9e design status | say "not pushed"; the owner pushed `1135455..b05edad` | reword |
| 6a | `tests/db/test_metricas.py:495` | `sum(lotes) < 70`: an inequality where the exact figure is derivable | assert `== len(_lotes_guardados(conn))`, keep `< 70` as the stated reason |
| 6b | `src/boe_agent/comandos/buscar.py:166-175` | builds its own `EsquemaIncompleto("faltan las funciones de búsqueda: …")` where `ficha` and `metricas` call `db/lectura.py::exigir_funciones` ("faltan funciones en la base: …") | `buscar` calls `exigir_funciones`; its printed prefix `no se puede buscar:` stays |
| 6c | `tests/comandos/test_proyeccion_boe.py:2215-2220`, `_ConexionQueAnota.escrituras` | classifies a write by its first word, so `WITH … UPDATE`, or a leading comment, is not a write | strip comments and look for `INSERT`/`UPDATE`/`DELETE` as whole words anywhere, as `tests/db/test_entidades.py:1457-1475` already does for its own scanner |
| 6d | `v_cobertura`, both `dinero retirado` rows (`0030` lines ~242-248 and ~260-272) | "the last version of each key" is `DISTINCT ON … ORDER BY …, valid_from DESC` with no tie-break; `CHECK (valid_to >= valid_from)` admits a zero-length version, so two versions of one key can share `valid_from` and the pick is arbitrary | `0031` adds `version_id DESC` after `valid_from DESC` in both rows (identity, so the later-inserted wins) |
| 7a | `tests/db/test_vistas.py`, `test_sin_cuarentena_abierta_la_companera_es_cero_entre_cero` | resolves quarantines with a raw `UPDATE` | resolve them through `db/contratos.py::marcar_cuarentena_resuelta` |
| 7b | `tests/db/test_varios_adjudicatarios_texto.py:261-278` and siblings | each migration's text test pins the exact list of later migrations that redefine its views, so every new definer edits its predecessors' tests | **kept**: it is the repo's tripwire that forces a row-by-row text test per redefinition (`test_procedimiento_texto.py`, `test_metricas_nif_adjudicatario_texto.py` do the same). Add a comment saying so where the list is pinned; `0031` extends the lists |

**Measured on 5433 (read-only, 2026-10-02):** 0 ties of `valid_from` within a key in `contrato`
or `concesion`, 0 zero-length versions. `0031` changes no figure there.

**Not in scope, seen on the way:** two `v_cobertura` rows (`completitud del sumario` and
`ventanas cuya última observación es fallo`) pick a window's
latest observation by `observado_en DESC` alone. They read other tables, and their tie
case was not asked for; named here so it is not lost.

## 2. `0031_desempate_dinero_retirado.sql`

`CREATE OR REPLACE VIEW v_cobertura` with `0030`'s body. The only changes are in the two
`ORDER BY`s that feed `dinero retirado`:

- `concesion ORDER BY cod_concesion, valid_from DESC, version_id DESC`;
- `contrato ORDER BY documento_id, coalesce(lote, '-'), clave_adjudicatario(…), valid_from DESC, version_id DESC`.

No DELETE, no other row, no other view.

**Why `version_id`:** it is each table's identity, so among versions with the same
`valid_from` it is the one inserted last, which is what "the last version" means.
`db/rutas.py` already orders versions by `valid_from DESC, version_id DESC`, so the repo
keeps one rule. The writers stamp `now()`, so a tie only happens inside one transaction,
where the zero-length version is the one closed and the later insert is the successor; the
tests also build the other insertion order (the long version first), which the writers
cannot produce, to show the pick follows insertion and not the amount (final review M4).

## 3. Tests

- **Text:** a new `tests/db/test_desempate_dinero_retirado_texto.py` pins `0031` row by row
  against `0030` (`FILAS_CAMBIADAS` = the two `dinero retirado` rows), on the model of
  `tests/db/test_cuarentena_parcial_texto.py`. Its predecessors' "later definers" lists gain
  `0031`.
- **Behaviour** (DB container), for each ledger:
  - Build a key with two closed versions sharing `valid_from` (one zero-length) and different
    amounts, and no current version, so the key is retired.
  - `dinero retirado`'s numerator is the amount of the one with the higher `version_id`.
  - Build it twice, inserting the amounts in opposite orders, so that the expected figure
    follows the insertion order and not the amount.
  - **Mutation:** drop the tie-break; a deterministic plan may still pass. If the mutation
    cannot be made red reliably, the report says so instead of claiming it.
- **6a, 6b, 6c, 7a:** the existing tests change as described; `buscar`'s tests pin the new
  message. 6c gets a unit test of `escrituras()` on `WITH x AS (UPDATE …) SELECT …` and on
  `-- c\nUPDATE …`.

## 4. On 5433

`proyeccion_boe 2025-01-01 2025-02-28` applies `0031`; expected all `sin cambios`.
`cobertura`: both `dinero retirado` rows unchanged (contracts `0`, grants as before).

## 5. Decisions

| # | decision | whose |
|---|---|---|
| DS9f-1 | do 5, 6 and 7 | **owner**, 2026-10-02 |
| DS9f-2 | 6d by migration (`0031`), since the view is the only place the rule lives | controller |
| DS9f-3 | 7b: keep the tripwire, document it | controller |
