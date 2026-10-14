# Unit F1 — "The entity dossier" Design, 2026-09-23

The first read surface keyed on **one recipient**: `python -m boe_agent.comandos.ficha
<NIF | texto>` prints what one organisation received as grants and won as contracts, in two
blocks that are **never summed**, followed by every ledger-wide coverage line of both
ledgers and the periods actually swept. The seventeenth entry point and the eighth
read-only one: it applies no migration, writes nothing and never goes to the network.
*(Amended 2026-09-23, final review: this line said "the seventh read-only one".
`cola estado` (O1) is read-only too and had not been counted; `ficha` is the eighth.)*

**No migration.** The unit is a Python reader over tables and views that exist since
`0021`; nothing it adds is frozen by applying anything, so every choice below is reversible
by an edit. A later unit that needs the dossier in SQL (an API, a chat agent) moves it into a
migration then, once its shape has met a reader.

**Zero live requests were spent on this document.** Everything measured is read-only SQL on
5433 (2026-09-23) or code read by line.

Spec lineage: `postproceso/04-metricas.md` and P7's rule that coverage comes from
`v_cobertura` and no other query; `storage/00-decisions.md` (the two ledgers are never
cross-summed); `AGENTS.md` (organisations only, never unmask, never re-identify; seventeen
entry points after this unit). Chosen with the owner in a brainstorming session on
2026-09-23: recipients only, NIF or name as input, ledger coverage plus swept period, a
Python reader with no migration, coverage lines at the end, and a 0-match note instead of a
BOE name search.

## 1. What exists, measured (read-only, 5433, 2026-09-23)

### 1.1 Only grants have an entity dimension

`entidad` (27,383 rows after the first queue pass, `1152ffa`; 35 keyed `idp:<id_persona>`) is derived from current
`concesion` alone (`migraciones/0008`). A BOE awardee exists only as
`contrato.nif_adjudicatario` / `adjudicatario_raw`. The dossier therefore crosses the two
ledgers **by the NIF string**, not by a shared key.

The two sides normalise differently: `dominio/nif.py` uppercases (`_normalizado_no_vacio`),
while `parseo/anuncios.py` stores the buyer-side and awardee NIF as `strip().rstrip(".")`
with no case change. The 7 current `contrato` rows are all uppercase, but nothing enforces it,
so the contracts match is `upper(nif_adjudicatario) = %s` (DF1-4).

### 1.2 No entity is in both ledgers yet

Of the 7 current contracts, 6 carry a NIF with no `entidad` row and 1 is masked
(`****0891*`). **0 entities appear in both ledgers today.** The property this unit exists to
enforce — two totals, never their sum — is exercised on 5433 only after the BOE backfill; the
tests seed an entity in both.

### 1.3 The populations a dossier shows

| case | rows on 5433 |
|---|---|
| `Q2866001G` (Cruz Roja) | 6 current grants, 5 payers, 6 convocatorias, `ayuda_equivalente` 806564.49, 2025-01-10..2025-01-31, 3 grafías |
| `A78053147` (Telefónica Soluciones) | 0 grants, no `entidad` row; 1 contract, `BOE-B-2025-949` lote 2, 2157000.00, buyer `Q2828001D` |
| `A63422141` | 1,531 current grants — the largest recipient with a NIF |
| `buscar_entidades('fundacion')` | 148 matches |

`concesion.ayuda_equivalente`, `concesion.fecha_concesion` and
`contrato.importe_adjudicacion` are `NOT NULL`; `contrato.nif_adjudicatario` is nullable.

### 1.4 The coverage rows

`v_cobertura` serves 23 ledger-wide rows (`ventana IS NULL`) since `0022`: 13 for
`concesiones`, 10 for `contratos` (19 before `0022`, which landed while this design was
written). Nothing in this unit pins the count: it prints whatever rows the view serves. The period rows carry a `ventana`:

- `concesiones` / `ventanas del mes barridas`: one row per award month — today `2025-01`
  31/31 and `2026-09` 3/30.
- `contratos` / `completitud del sumario`: one row per BOE day with a summary — today
  `2025-01-15` 18/18.

### 1.5 What exists to reuse

- `db/lectura.leer(conn, tablas, consulta, parametros)`: checks the schema, runs one query,
  always rolls back.
- `buscar_entidades(text)` (`0018`): `TABLE(clave, nif, nombre_preferido,
  grafias_coincidentes, veces_coincidentes)`.
- `comandos/cobertura.informar(filas)`: the one public formatter of a `v_cobertura` row
  (`libro/figura[/ventana]: n/d = p%  [poblacion]`, `sin denominador` for an empty
  population). `comandos/cola.py` already imports it; the import rule forbids lower layers
  from importing `comandos/`, not one entry point from reusing another's printer.
- `dominio/mascara.contiene_mascara`, and the NIF patterns in `dominio/nif.py`.

## 2. What F1 builds

### 2.1 `dominio/entrada_ficha.py` — what the user typed

Stdlib only; no I/O. One function, `clasificar(texto: str) -> Nif | Enmascarado | Texto`
(frozen dataclasses):

- an input where `contiene_mascara` holds — a `*` in any position — is `Enmascarado`,
  checked **first**, so `****0891*` never reaches the NIF patterns and a pasted
  `****1234* NOMBRE APELLIDO` never reaches the name search. This also refuses a wildcard
  such as `fundaci*`; that is deliberate, since `buscar_entidades` ignores wildcards anyway
  and the message names both readings (§2.4);
- after removing spaces and uppercasing, an input matching any pattern of `dominio/nif.py`
  (DNI, NIE, CIF, K/L/M) is `Nif(valor)` with the normalised value;
- anything else non-empty is `Texto(valor)` with the stripped input.

A DNI or NIE shape is classified `Nif` like any other; the database decides whether rows
exist. BDNS natural persons never reach disk, and a BOE sole trader's NIF is masked at the
source, so an unmasked personal NIF finds nothing to profile.

### 2.2 `db/lectura.leer_varias` — one snapshot

New beside `leer`, which stays as it is:
`leer_varias(conn, *, tablas, consultas: Mapping[str, tuple[str, Sequence | None]]) ->
dict[str, list[tuple]]`. Refuses (`ValueError`) a connection in `autocommit` or with a
transaction already open, since `SET TRANSACTION` only works as a transaction's first
statement. Runs `SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY` first, then
checks `tablas` with `exigir_tablas` inside the same transaction, runs every query, and
`rollback()`s on the way out, also when it raises.

Why: a dossier is six or seven queries. With `leer`, each one sees its own snapshot, so a
projection committed between two of them yields totals and coverage lines that describe
different data — a figure published beside a denominator of another state. One transaction
at `REPEATABLE READ` makes the whole dossier one state.

### 2.3 `db/ficha.py` — the reader

Layer `db/`: receives an open connection, reads, returns frozen dataclasses. Opens and
closes nothing, applies nothing, writes nothing, imports nothing from `comandos/`.

`TABLAS_EXIGIDAS = ("entidad", "entidad_nombre", "concesion", "contrato", "v_cobertura")`
and `FUNCIONES_EXIGIDAS = ("buscar_entidades(text)",)`, checked with `to_regprocedure` as
`comandos/buscar.py` does.

**`resolver(conn, entrada: Nif | Texto) -> Unica | Candidatas | Ninguna`**

- `Nif(v)` → `Unica(clave=f"nif:{v}")` without a query: a contract-only NIF has no `entidad`
  row and still gets a dossier.
- `Texto(t)` → `buscar_entidades(t)`: one row → `Unica(clave)`; zero → `Ninguna`; two or
  more → `Candidatas(filas[:20], total)`, ordered by `veces_coincidentes DESC, clave`. It
  never picks one.

**`leer_ficha(conn, clave) -> Ficha`**, all through one `leer_varias`:

| part | source | shape |
|---|---|---|
| cabecera | `entidad` by `clave` | `clave`, `nombre_preferido`, `tipo_entidad`, or `None` if no row |
| grafías de concesiones | `entidad_nombre` by `entidad_clave` | `(nombre_raw, veces)` by `veces DESC` |
| grafías del BOE | current `contrato` by NIF | `(adjudicatario_raw, count)` — empty for `idp:` |
| concesiones: totales | current `concesion` attributed to `clave` by the rule of §2.3.1 | `n`, `sum(ayuda_equivalente)`, `min/max(fecha_concesion)` |
| concesiones: por convocante | same, `GROUP BY nivel1, nivel2, nivel3` | `n`, `sum(ayuda_equivalente)`, by euros `DESC` |
| concesiones: por convocatoria | same, `GROUP BY id_convocatoria, convocatoria` | the same |
| contratos: totales | current `contrato` where `upper(nif_adjudicatario) = nif` | `n`, `sum(importe_adjudicacion)`, `count(DISTINCT documento_id)` |
| contratos: por órgano | same, `GROUP BY nif_organo, organo_raw` | `n`, `sum(importe_adjudicacion)` |
| contratos: por anuncio | same, rows | `documento_id`, `lote`, `importe_adjudicacion` |
| compañeras | `v_cobertura WHERE ventana IS NULL` | every such row, `ORDER BY libro, figura` |
| periodo | `v_cobertura WHERE figura IN ('ventanas del mes barridas', 'completitud del sumario')` | the period rows, `ORDER BY libro, ventana` |

#### 2.3.1 Which grants are the entity's

The same rule `db/entidades.py::_resolver` uses to build the dimension, restated in SQL over
current `concesion`: a row with a NIF belongs to `nif:<NIF>`; a row **without** one belongs
to `nif:<min NIF seen with its id_persona in current concesion>` if there is one, else to
`nif:<entidad.nif>` of the stored entity with that `id_persona` if there is one, else to
`idp:<id_persona>`. Filtering by `nif_beneficiario` alone would drop the second and third
cases from a dossier while the dimension counts them; on 5433 they are 0 of 2,943 NIF-less
rows today, and a seeded test holds the rule anyway. The check that ties the two together:
after `proyectar_entidades`, a dossier's grant count equals the sum of its `entidad_nombre.veces`.
*(Amended 2026-09-23, Task 3 review: the equality holds outside `DerivaNifIdPersona` drift.
When one NIF shows up with two `id_persona`, `_resolver` attributes the NIF-less row through
the entity stored **before** the projection, and the projection then keeps only the smaller
`id_persona`. After that, nothing stored links the old `id_persona` to the NIF, so no SQL can
rebuild the link and the dossier puts the row under `idp:N`. A test pins this:
`test_bajo_deriva_nif_id_persona_la_ficha_y_la_dimension_se_separan`.)*

For an `idp:` clave the contracts part is `NoAplica` (not an empty result) and no contract
query runs. Groupings return every row; the 20-row cap is the printer's, with the true count
kept.

Money is `ayuda_equivalente` for grants and `importe_adjudicacion` for contracts; `importe`
is never read (the existing guard `tests/guardas/test_importe_no_se_agrega.py` scans the
new module). **No field of `Ficha` holds a figure computed from both ledgers.**

### 2.4 `comandos/ficha.py` — the seventeenth entry point

`_main()`: joins `sys.argv[1:]` with spaces, classifies, connects only when there is
something to read, prints, exits.

Output order, fixed:

1. `# <clave>  <nombre_preferido>  · tipo <tipo_entidad>` — or `(sin fila en entidad)`;
   then `grafías` for each source that has any.
2. `## concesiones: <n> vigentes · <euros> ayuda_equivalente · <desde>..<hasta>`, then
   `por convocante` and `por convocatoria`, each `(<total> filas)` with at most 20 printed
   and `… y N filas más`. Zero rows print `(sin filas)`.
3. `## contratos: nif_adjudicatario = <nif> · <n> vigentes · <euros> importe_adjudicacion`,
   then `por órgano` and `por anuncio`, same cap. For `idp:`:
   `no aplica: sin NIF, el BOE sólo se cruza por NIF`.
4. `## cobertura`, then `periodo barrido [concesiones]` (the award-month rows),
   `periodo observado [contratos]` (`<k> ventanas con sumario, <primera>..<última>`, derived
   from the `completitud del sumario` rows, or `ninguna`), then **every** ledger-wide row,
   printed by `cobertura.informar`.
5. `AVISO`: the two ledgers are never summed here, and the figures cover only the periods
   above — outside them there is no zero, only nothing looked at.

Exit codes and messages:

| case | output | exit | connects |
|---|---|---|---|
| no argument | usage on stderr | 2 | no |
| `Enmascarado` | `la entrada contiene '*': un NIF enmascarado no identifica a una persona y la búsqueda no usa comodines; no se hace ficha` on stderr | 2 | no |
| schema incomplete | `no se puede hacer la ficha: <what is missing>` on stderr | 2 | yes |
| `Ninguna` | `"<texto>": ninguna entidad coincide` + `sólo se buscan por nombre beneficiarios de concesiones; un adjudicatario del BOE se encuentra por NIF` | 1 | yes |
| `Candidatas` | `"<texto>": <total> entidades coinciden; la ficha necesita una.` + up to 20 `clave · nombre · grafías, veces` + `repite con el NIF` | 1 | yes |
| `Nif` with no row in either ledger | `ningún libro tiene filas para nif:<v>` + section 4 (periods and coverage) | 1 | yes |
| dossier printed | as above | 0 | yes |

> *Amended 2026-09-24 by P3b: `Ninguna` now prints `"<texto>": ninguna entidad ni
> adjudicatario coincide`, and the note about finding an awardee by NIF is gone;
> `Candidatas` prints `<total> claves coinciden` with each ledger's counts on its own; any
> outcome reached by name prints `además casan N adjudicaciones del BOE con NIF enmascarado
> o ausente; …` when such hits exist.*

## 3. What F1 does not build

- **A name search over BOE awardees.** `ficha telefonica` answers 0 matches, with the note
  that says why; `ficha A78053147` works. Searching `adjudicatario_raw` waits for the BOE
  backfill, when there are enough names to test it against.
  *(Superseded 2026-09-24 by P3b: `ficha telefonica` now searches BOE awardees too.)*
- **Payer and buyer dossiers** (`convocante`, `organo`): a later unit.
- **A per-entity quarantine count.** `cuarentena` stores no NIF, only a pointer to the raw
  page; counting an entity's quarantined records would need a new `v_cobertura` branch that
  takes a NIF and reads raw JSON.
- **Any coverage figure of its own.** Every coverage line is a `v_cobertura` row; the one
  derived line (`<k> ventanas con sumario, <primera>..<última>`) counts rows of that view.
- **A migration.** None.

## 4. The guards, and what each refuses

- **The two-totals property**: `Ficha` has no cross-ledger field, and the command's output is
  checked for the absence of the grants+contracts sum on a seeded entity in both.
- **No masked dossier**: classification runs before `conectar`; a test patches `conectar` to
  raise and requires exit 2.
- **Coverage from one place**: the only `v_cobertura` consumer in the command is
  `cobertura.informar` plus the period summary; a test fails if a coverage row is dropped.
- **One snapshot**: `leer_varias` sets the isolation level as its first statement.
- **Entry points**: `tests/apoyo/test_puntos_de_entrada.py` goes from 16 to 17.

## 5. Done when — falsifiable, each with its mutation

| # | criterion | mutation that must turn it red |
|---|---|---|
| F1-C1 | `clasificar` returns `Enmascarado` for `****0891*`, `*1234*`, `****1234* NOMBRE APELLIDO` and `fundaci*`, before any NIF pattern or search | move the mask check after the NIF check, or narrow it to `es_mascara_inicial` |
| F1-C2 | `clasificar(" q2866001g ")` is `Nif("Q2866001G")`; `cruz roja` is `Texto` | drop the `upper()` |
| F1-C3 | a seeded entity with grants (euros *a*) and contracts (euros *b*) gets both totals; no `Ficha` field equals *a + b*, and *a + b* appears nowhere in the printed text | add a `total` field that sums both |
| F1-C4 | `resolver` gives `Ninguna` / `Unica` / `Candidatas(total=N)` for 0 / 1 / N seeded matches, and never `Unica` for N > 1 | return the first candidate |
| F1-C5 | an `idp:` entity gets `NoAplica` for contracts, and no contract query runs | query contracts with `nif = NULL` |
| F1-C6 | a contract stored with a lowercase NIF appears in the uppercase NIF's dossier | compare without `upper()` |
| F1-C7 | a contract-only NIF gets a dossier with 0 grants and exit 0 | resolve a NIF through `entidad` |
| F1-C8 | inside `leer_varias`, `SHOW transaction_isolation` is `repeatable read`, and after it the connection is idle, not in a transaction | drop the `SET TRANSACTION`, or the `rollback()` |
| F1-C9 | the printed coverage section holds every `v_cobertura` row with `ventana IS NULL`, and it comes after both blocks | filter the rows by libro, or print coverage first |
| F1-C10 | a grouping of 25 rows prints 20, `(25 filas)` and `… y 5 filas más` | print all rows |
| F1-C11 | no argument and masked input exit 2 without calling `conectar`; a base without `buscar_entidades` exits 2 naming it and creates nothing | classify after connecting; skip the `to_regprocedure` check |
| F1-C13 | a NIF-less grant whose `id_persona` also appears with NIF X is in `nif:X`'s dossier, and after `proyectar_entidades` every seeded dossier's grant count equals the sum of its `entidad_nombre.veces` | filter grants by `nif_beneficiario = X` only |
| F1-C12 | *(2026-10-15: the feature was retired by Decision B, `PROGRESS.md` §51; its three checks are `tests/comandos/test_ficha.py`'s `TestLaFicha`, `TestSinConectar` and `TestCandidatas`.)* the Gherkin feature `unidad-f1-dos-libros-nunca-una-suma.feature` passes: two totals and no sum; a masked NIF gets no dossier; an ambiguous name picks no entity | — (each scenario fails under C3's, C1's and C4's mutations) |

**Read-only acceptance on 5433** (after the build, no migration applied, nothing written):
`ficha "cruz roja"` → 6 vigentes · 806564.49, exit 0; `ficha A78053147` → 0 grants, 1
contract, 2157000.00, exit 0; `ficha fundacion` → 148 candidates, exit 1; `ficha A63422141`
→ 1,531 vigentes with capped groupings, exit 0; `ficha '****0891*'` → exit 2.

## 6. Decisions

### Irreversible

None. No migration, no stored row; every decision below is an edit away.

### Reversible

- **DF1-1** Recipients only; payer and buyer dossiers are a later unit.
- **DF1-2** Python reader, no migration; SQL form deferred to the first unit that needs it.
- **DF1-3** Coverage: all ledger-wide rows of both ledgers, after the data, through
  `cobertura.informar`; no subset chosen.
- **DF1-4** The contracts match is `upper(nif_adjudicatario) = <NIF>`: the BOE parser does
  not uppercase, and a lowercase NIF would otherwise vanish from a dossier in silence.
- **DF1-5** A masked input is refused before connecting (exit 2): one mask can cover several
  sole traders, and grouping by it profiles natural persons.
- **DF1-6** A NIF with rows in neither ledger exits 1 and still prints the periods, so "not
  found" is scoped to what was swept.
- **DF1-7** No BOE name search; the 0-match message names the limit.
  *(Superseded 2026-09-24 by P3b.)*

## 7. What this design cannot prove

- **That the two-totals property holds on real data.** 0 entities are in both ledgers on
  5433; the property is proven on seeded rows until the BOE backfill.
- **That a dossier is complete for its entity.** 2,943 of 41,178 current grants (7.147%)
  have no NIF and can belong to anyone; they are in the coverage lines, not in any dossier.
- **That the `descartes de L0` coverage line is right.** Measured while designing this unit:
  `l0_paginas` holds 321 rows for 270 distinct pages, 51 pages re-fetched on 2026-09-23 are
  counted twice, and the pair reads 2,880,491 / 2,931,013 against 2,469,875 received counting
  the latest copy of each page. The dossier prints the row as `v_cobertura` serves it; the
  fix is a separate unit. The re-fetch was the first real queue pass (`0a5dfbf`: six days
  re-paginated because the source moved), and `0022` is now taken, so the fix is a `0023`.
  *(2026-09-23: the fix is unit S8b, `migraciones/0023_descartes_vigentes.sql`, written and
  unapplied on 5433. Of the 51, 50 were re-fetched on 2026-09-23 and 1 is a fixture page
  stored twice on 2026-09-12.)*

## 8. Provenance

Every figure in §1 is a read-only `SELECT` on 5433 on 2026-09-23 through a `read_only`
psycopg connection; code references are to `main` at `b21bc7c`.
