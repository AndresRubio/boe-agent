# Unit P1 — `tipo_entidad` and the curated `Q` list. Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Give every `entidad` row a `tipo_entidad` from a mapping published as data
(a prefix file and a curated `Q` exception file), with `sin_clasificar` as the explicit,
counted unknown (never `NULL`, never a `KeyError`), written by the existing `entidades`
projection and published as two quotas in the command and three rows of `v_cobertura`.
`Q2866001G` types as `sin_animo_lucro`. `V` stays `sin_clasificar` by an explicit row
(owner decision D-1 stays open). No new entry point, no network, no dependency.

**Architecture:** `dominio/tipo_entidad.py` mirrors `dominio/dominio_politica.py` (stdlib
`csv` + `importlib.resources`, cached loaders, a total lookup). `migraciones/0016_tipo_entidad.sql`
adds the column with its CHECK and re-creates `v_cobertura` with three more rows.
`db/entidades.py::_upsert_entidades` names the column on insert and update, and
`ResultadoEntidades` gains two quotas that `comandos/entidades.py` prints.

**Tech Stack:** Python 3.12, `uv` only. `psycopg[binary]`, `pytest`, `pytest-bdd`,
`testcontainers`. Stdlib only in `dominio/`.

Spec: [`2026-09-22-unidad-p1-tipo-entidad-design.md`](../specs/2026-09-22-unidad-p1-tipo-entidad-design.md).
Read it first. Its §5 is the done-when table; every mutation step below points at a row.

## Global Constraints

- Domain names are Spanish, never translated. All comments and docstrings in Spanish.
  Module docstring ≤ 15 lines in the house order (*what it is · layer and what it does not
  do · `Invariantes:` · `Spec:`*); function docstrings contract-first with a `Por qué:` of
  ≤ 4 lines at the end; `Transacción: del llamante.` / `No sale a la red.` are literal lines.
- **Never edit `0001`–`0015`.** All fifteen are applied and frozen on the dev database.
  Add `0016` only. `git diff --stat migraciones/` must show only `0016`.
- **Do not run any command against the dev database (5433).** Every test uses a
  testcontainer. Read-only `SELECT`s on 5433 are allowed to measure, nothing else.
- **Every test is mutation-tested before it is committed**: break the production behaviour
  it pins, run, confirm red, restore byte-identical (`git diff` empty on the restored
  file). Mutate the sentence the operator reads, not only the number. Assert the wrong
  value is absent, not only that the right one is present.
- Commit locally by explicit path, author
  `-c user.name=AndresRubio -c user.email=2109109+AndresRubio@users.noreply.github.com`,
  Spanish narrative subject line, body ending with
  `Co-Authored-By: Claude Fable 5.1 <noreply@anthropic.com>`. **Nothing is pushed.**
- Do not add rows to either CSV from memory. The twenty exception rows are the ones the
  design names (§3.1), all observed in January 2025.
- Test commands: `uv run pytest tests/dominio -q -p no:cacheprovider` (pure),
  `uv run pytest tests/db/test_entidades_esquema.py -q -p no:cacheprovider` etc. (Docker).
  The full suite is ≈ 6 minutes; run it once, in Task 5.

---

## File Structure

| File | Responsibility |
|---|---|
| `src/boe_agent/datos/tipo_entidad_prefijos.csv` (create) | `prefijo,tipo,nota`. Fourteen rows: `A B C D E F J U → empresa`, `G R → sin_animo_lucro`, `P S → administracion`, `H → otros`, `V → sin_clasificar`. **No `Q`, no `N`, no `W` row.** |
| `src/boe_agent/datos/tipo_entidad_excepciones.csv` (create) | `nif,nombre_observado,tipo,nota`. The twenty `Q` rows of design §3.1. |
| `src/boe_agent/dominio/tipo_entidad.py` (create) | `TIPOS`, `SIN_CLASIFICAR`, `cargar_prefijos`, `cargar_excepciones`, `tipo_de`. Stdlib only. |
| `migraciones/0016_tipo_entidad.sql` (create) | `ALTER TABLE entidad ADD COLUMN tipo_entidad …` + CHECK `entidad_tipo_en_el_conjunto_cerrado` + index; `CREATE OR REPLACE VIEW v_cobertura` = `0014`'s body + three rows. |
| `src/boe_agent/db/entidades.py` (modify) | Upsert names `tipo_entidad`; `cuota_de_sin_clasificar`, `cuota_de_dinero_sin_clasificar`; two fields on `ResultadoEntidades`. |
| `src/boe_agent/comandos/entidades.py` (modify) | Two more printed lines. |
| `src/boe_agent/comandos/cobertura.py` (modify) | `TABLAS_EXIGIDAS` gains `"entidad"`. |
| `tests/dominio/test_tipo_entidad.py` (create) | Loader and lookup; the text pin of `0016`'s CHECK to `TIPOS`. Pure. |
| `tests/db/test_entidades_esquema.py` (modify) | The column, its default, its CHECK by name. |
| `tests/db/test_entidades.py` (modify) | The value is written and re-written; the two quotas against independent SQL. |
| `tests/db/test_vistas.py` (modify) | The three new rows; the companions closed set. |
| `tests/comandos/test_cobertura.py` (modify, if it pins a row count) | |
| `tests/bdd/features/unidades/unidad-p1-el-tipo-sin-clasificar-se-cuenta.feature` + `tests/bdd/test_tipo_entidad.py` (create) | Acceptance gates P1-C1, P1-C2, P1-C6. |
| Docs (modify) | `storage/03-entidades.md` §Mapping, `postproceso/01-derivadas.md`, `postproceso/IMPLEMENTATION-ORDER.md` §P1, `storage/00-decisions.md` row 18, `estado-actual.md` (Built table + frozen paragraph), `AGENTS.md` state line, `PROGRESS.md` §24. |

Task order: 1, 2 and 3 strictly in that order (2 imports `TIPOS` from 1; 3 needs the
column from 2). Tasks 4 and 5 come after 3 and may run in parallel. Neither commits: the
conductor commits them together.

---

## Task 1: The mapping, published as data

**Files:** the two CSVs, `src/boe_agent/dominio/tipo_entidad.py`, `tests/dominio/test_tipo_entidad.py`.

**Interfaces:**
```python
SIN_CLASIFICAR = "sin_clasificar"
TIPOS = frozenset({"empresa", "sin_animo_lucro", "administracion", "otros", SIN_CLASIFICAR})
def cargar_prefijos(*, ruta: Path | None = None) -> dict[str, str]: ...
def cargar_excepciones(*, ruta: Path | None = None) -> dict[str, str]: ...
def tipo_de(nif: str | None) -> str: ...
```

- [ ] **Step 1: Write the two CSVs.** Prefix rows exactly as File Structure says, `nota`
  citing Orden EHA/451/2008 (arts. 2–5) per letter, and for `V` the D-1 sentence. Exception
  rows: the twenty of design §3.1 with the NIF, the name as observed (design §1.2 table
  lists them by name; the NIFs are in the design's provenance query; re-read them from
  5433 with a read-only `SELECT nif, nombre_preferido FROM entidad WHERE nif IN (...)`, do
  not type them from memory), the `tipo`, and a `nota` naming the legal nature (public
  university / organismo público / corporación de derecho público / asociación de utilidad
  pública). Quote fields containing commas.

- [ ] **Step 2: Failing tests** (`tests/dominio/test_tipo_entidad.py`, pure, no marks):
  - `TestElMapaEsUnDato`: both files load; `PREFIJOS_PUBLICADOS` and `EXCEPCIONES_PUBLICADAS`
    dicts pin every row (like `MAPA_PUBLICADO` in `test_dominio_politica.py`); `"Q" not in
    cargar_prefijos()`; `cargar_prefijos()["V"] == SIN_CLASIFICAR` (P1-C3); every value in
    both files is in `TIPOS`; no exception value is `SIN_CLASIFICAR`.
  - `TestCruzRoja`: `tipo_de("Q2866001G") == "sin_animo_lucro"` (P1-C1); a made-up `Q`
    NIF → `SIN_CLASIFICAR`; the exception wins over the prefix (assert the prefix table has
    no `Q` so the win is not vacuous).
  - `TestElDesconocidoEsExplicito`: `tipo_de(None)`, `tipo_de("N0085425G")`,
    `tipo_de("W0000000A")`, `tipo_de("Y1920043V")`, `tipo_de("12345678Z")` all equal
    `SIN_CLASIFICAR` and none is `None` (P1-C2).
  - `TestElFicheroMalFormadoSeQueja` (tmp files): unknown `tipo`; prefix not in
    `LETRAS_DE_PERSONA_JURIDICA` (e.g. `K`); a `Q` prefix row; an exception NIF not starting
    with `Q`; an exception with `tipo = sin_clasificar`; a repeated key; an empty key:
    each `pytest.raises(ValueError)`.
  - `TestSinRed`: the module imports nothing outside stdlib (reuse
    `tests.apoyo.escaner_red.nombres_de_red_importados` as `test_entidades.py` does).

- [ ] **Step 3: Implement** `dominio/tipo_entidad.py`, the shape of `dominio_politica.py`
  (cached per `ruta`, `DictReader`, `.strip()` on keys, raise early). Import
  `LETRAS_DE_PERSONA_JURIDICA` from `boe_agent.dominio.nif` (dominio → dominio is allowed).
  `tipo_de`: `None` → sentinel; exceptions by full NIF first; then prefix `nif[0]`; else
  sentinel. Never `KeyError`.

- [ ] **Step 4: Run** `uv run pytest tests/dominio -q -p no:cacheprovider`. Then verify the
  files ship: `uv build --wheel` and list the wheel's `boe_agent/datos/` entries; delete
  `dist/`.

- [ ] **Step 5: Mutation-test** (P1-C1, C2, C3): delete Cruz Roja's row → red; make
  `tipo_de` index the dict → `KeyError` red; return `None` → red; delete the `V` row → the
  file-presence test red while `tipo_de("V…")` still says `sin_clasificar` (that is the
  point of that test); drop the "no `Q` prefix row" refusal → red. Restore byte-identical.

- [ ] **Step 6: Commit** the four files.

---

## Task 2: Migration `0016`

**Files:** `migraciones/0016_tipo_entidad.sql`; `tests/db/test_entidades_esquema.py`;
`tests/dominio/test_tipo_entidad.py` (the text pin); `tests/db/test_vistas.py`;
`src/boe_agent/comandos/cobertura.py`; `tests/comandos/test_cobertura.py` if needed.

- [ ] **Step 1: Failing tests.**
  - Schema (`test_entidades_esquema.py`, new class `TestTipoEntidad`): a row inserted
    without the column reads `'sin_clasificar'`, not `NULL`; `'persona_fisica'` raises
    `CheckViolation` with `constraint_name == "entidad_tipo_en_el_conjunto_cerrado"`; `NULL`
    raises `NotNullViolation`; each of the five literals is accepted.
  - Text pin (`test_tipo_entidad.py`, class `TestElCodominioSeEscribeUnaVez`): read
    `migraciones/0016_tipo_entidad.sql`, `literales_de_constraint(sql,
    "entidad_tipo_en_el_conjunto_cerrado")` as a set equals `TIPOS` and has length 5 (P1-C4).
  - Views (`test_vistas.py`): extend `test_concesiones_trae_todas_sus_companeras`'s set with
    `"beneficiario sin tipo de entidad"`, `"dinero de beneficiario sin tipo"`,
    `"beneficiario sin fila en entidad"`. New class `TestElTipoSinClasificarSeCuenta`: seed
    two `entidad` rows (one `sin_clasificar`, one `empresa`) and three current `concesion`
    rows (one per entidad, plus one with a NIF that has no `entidad` row) and assert the
    three pairs and populations of design §3.3 exactly, in particular that the money
    denominator **excludes** the grant with no `entidad` row and the companion row counts
    it as `1/3` (P1-C7).
  - `tests/comandos/test_cobertura.py`: if a row count or figure set is pinned, extend it.

- [ ] **Step 2: Write `0016`.** Header comment in the house style (why the column is not
  generated, why `DEFAULT` stays, why `v_cobertura` is re-created here and `0014` is not
  touched, populations of the three rows with the January 2025 figures from the design).
  Copy `0014`'s `v_cobertura` body verbatim and append the three `UNION ALL` branches:

  ```sql
  UNION ALL
  SELECT 'concesiones', 'beneficiario sin tipo de entidad', NULL,
         count(*) FILTER (WHERE tipo_entidad = 'sin_clasificar')::numeric,
         count(*)::numeric,
         'entidades con NIF'
    FROM entidad WHERE nif IS NOT NULL
  UNION ALL
  SELECT 'concesiones', 'dinero de beneficiario sin tipo', NULL,
         coalesce(sum(c.ayuda_equivalente) FILTER (WHERE e.tipo_entidad = 'sin_clasificar'), 0),
         coalesce(sum(c.ayuda_equivalente), 0),
         'euros de ayuda_equivalente vigentes con fila en entidad'
    FROM concesion c JOIN entidad e ON e.nif = c.nif_beneficiario
   WHERE c.valid_to IS NULL
  UNION ALL
  SELECT 'concesiones', 'beneficiario sin fila en entidad', NULL,
         count(*) FILTER (WHERE e.nif IS NULL)::numeric,
         count(*)::numeric,
         'concesiones vigentes con NIF'
    FROM concesion c LEFT JOIN entidad e ON e.nif = c.nif_beneficiario
   WHERE c.valid_to IS NULL AND c.nif_beneficiario IS NOT NULL
  ```
  `CREATE OR REPLACE VIEW v_cobertura (libro, figura, ventana, numerador, denominador, poblacion) AS …`
  with the same column list as `0014`. Add `"entidad"` to `cobertura.TABLAS_EXIGIDAS`.

- [ ] **Step 3: Run** the schema, vistas, cobertura and migraciones tests.

- [ ] **Step 4: Mutation-test** (P1-C4, C7, C8): add `'persona_fisica'` to the CHECK → pin
  test red; remove one branch → closed-set test red; change the money join to `LEFT JOIN` →
  the companion test red; `git diff --stat migraciones/` shows `0016` only.

- [ ] **Step 5: Commit** by explicit path.

---

## Task 3: The projection writes it, the command prints it

**Files:** `src/boe_agent/db/entidades.py`, `src/boe_agent/comandos/entidades.py`,
`tests/db/test_entidades.py`.

**Interfaces:** `ResultadoEntidades` gains `cuota_sin_clasificar: Cuota` and
`cuota_dinero_sin_clasificar: Cuota` (appended last; it is a `NamedTuple`, so keep positional
construction working). `cuota_de_sin_clasificar(conn) -> Cuota` over `POBLACION_ENTIDADES_CON_NIF`;
`cuota_de_dinero_sin_clasificar(conn) -> Cuota` with population
`"euros de ayuda_equivalente vigentes con fila en entidad"`. It is the same SQL as the view's
row, written once here and once in `0016` because a view cannot call Python; note that in
the docstring.

- [ ] **Step 1: Failing tests** (`test_entidades.py`, `@pytest.mark.db` like its
  neighbours): after `cruz_roja` projects, `Q2866001G`'s row reads `sin_animo_lucro` and no
  row reads `NULL`; a seeded `B…` NIF reads `empresa` and a seeded `N…` reads
  `sin_clasificar`; second pass after a CSV change moves the row: use a tmp exception
  file via `monkeypatch` on the loader's cache (call `cargar_excepciones.cache_clear()` and
  patch `_NOMBRE_CSV`/`ruta`, whichever the module exposes; do not edit the packaged file)
  and assert the type changed (P1-C5). The two quotas equal independent `SELECT`s and name
  their populations; the printed sentence contains `sin tipo de entidad:` and
  `[entidades con NIF]` and **not** `[entidades]` (P1-C6). `_informar` is tested through
  `capsys` as the existing quota lines are.

- [ ] **Step 2: Implement.** `_upsert_entidades`: add `tipo_entidad` to the column list,
  `%(tipo)s` to `VALUES`, `tipo_entidad = EXCLUDED.tipo_entidad` to `DO UPDATE`, `"tipo":
  tipo_de(e.nif)` to the params. The two quota functions next to `cuota_de_utes`. Wire both
  into `proyectar_entidades`'s return and into `_informar`'s tuple as
  `("sin tipo de entidad", …)` and `("dinero sin tipo de entidad", …)`. Update the
  `ResultadoEntidades` docstring ("las seis cuotas" → ocho) and the module docstring if it
  counts them.

- [ ] **Step 3: Run** `tests/db/test_entidades.py`, `tests/bdd/test_entidades.py`,
  `tests/comandos` (the command's existing tests).

- [ ] **Step 4: Mutation-test** (P1-C5, C6): drop `tipo_entidad` from `DO UPDATE` → the
  second-pass test red; delete the printed line → red; swap the population → red.

- [ ] **Step 5: Commit.**

---

## Task 4: The acceptance gates as Gherkin — **do not commit**

**Files:** `tests/bdd/features/unidades/unidad-p1-el-tipo-sin-clasificar-se-cuenta.feature`,
`tests/bdd/test_tipo_entidad.py`.

Three scenarios, `@db`, one step per line, English steps like the unit-5 features, every
`Then` its own `SELECT` (the rule at the top of `tests/bdd/test_entidades.py`): (1) Cruz
Roja's concesiones current → projected → `entidad.tipo_entidad = 'sin_animo_lucro'` for
`Q2866001G` and the prefix file has no `Q` row; (2) a seeded `N…` NIF → projected → its row
reads `sin_clasificar`, not `NULL`, and `v_cobertura` serves `beneficiario sin tipo de entidad`
as `1/n` over `entidades con NIF`; (3) the command's printed line names the population.
Reuse the seeding approach of `tests/bdd/test_entidades.py` (parser over the fixture, direct
INSERT). Mutation-test each `Then` (delete the exception row; return `NULL`; change the
population). Run `uv run pytest tests/bdd/test_tipo_entidad.py -q -p no:cacheprovider`.

---

## Task 5: Amend what this unit settles — **do not commit**

- `storage/03-entidades.md` §Mapping: a dated note that it is built (files, module, `0016`),
  the January 2025 measurement (§1.2 of the design: 25 NIFs → 59%, 414 schools), `C D →
  empresa` with the Orden citation, `V` explicit row. Keep old text as dated quotes.
- `postproceso/01-derivadas.md`: the `tipo_entidad` row and the "`tipo_entidad` and
  `dominio_politica`" section: built 2026-09-22.
- `postproceso/IMPLEMENTATION-ORDER.md` §P1: **Done**. `Q2866001G` types as
  `sin_animo_lucro`; the buyer rows were filled 2026-09-22 (§23); `V` = D-1, still open.
- `storage/00-decisions.md` row 18: dated note.
- `estado-actual.md`: Built table row `P1`; the frozen-migrations paragraph gains "`0016`
  written, **unapplied** on 5433 until the owner runs `entidades`".
- `AGENTS.md`: state line mentions `0016` pending; `entidades` command comment unchanged.
- `PROGRESS.md`: new `## 24. Unit P1 — "tipo_entidad and the curated Q list". Built 2026-09-22`
  inserted above §23, in the house form (what was built, the measured facts, decisions,
  mutations that did not bite if any, what is left: D-1, the schools, running `entidades`
  on 5433).
- Then run the full suite once: `uv run pytest -q -p no:cacheprovider`, record the
  count in PROGRESS §24 and the header line.

## What this plan does not do

This plan does not close D-1, type the 414 schools, add an entry point, touch `0001`–`0015`,
run anything on 5433 or push.
