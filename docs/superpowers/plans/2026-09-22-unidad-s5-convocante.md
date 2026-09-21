# Unit S5 — The `convocante` payer dimension. Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Give the BDNS payer a normalised key. One `convocante` row per normalised
`(nivel1, nivel2, nivel3)`, every observed raw triple retained beside it, `codigo_invente`
where the source publishes one — recomputed from the current rows of `concesion` by upsert,
never versioned, never `DELETE`d, never touching the network. Collects the deferral
`migraciones/0007_l1_concesiones.sql` comment (d) hands to S5 by name.

**Architecture:** Exactly `entidad`'s shape, one dimension over. A pure key function in
`dominio/convocante.py` (stdlib only, no dependencies — `dominio/` are the leaves of the
import graph). A new migration `0012_convocantes.sql` creating two tables, the key as a
**generated** column so no `INSERT` can disagree with it. A projection in
`db/convocantes.py` that reads a `GROUP BY` over current `concesion`, normalises in
Python, and upserts. A tenth entry point in `comandos/convocantes.py` that owns the
connection, the migrations and the printing. **`concesion` is not modified and there is no
foreign key in either direction** — `01-model.md`'s write-order reason applies to the payer
exactly as it does to the recipient.

**Tech Stack:** Python 3.12, `uv` only (never pip). `psycopg[binary]`. `pytest`,
`pytest-bdd`, `testcontainers` (`postgres:16-alpine`). Stdlib only in `dominio/`. **No new
dependency** — `AGENTS.md` requires asking before adding one.

Spec: [`2026-09-22-unidad-s5-convocante-design.md`](../specs/2026-09-22-unidad-s5-convocante-design.md).
Read it first; this plan implements it and does not restate its reasoning. The design's §5
is the done-when table, and every mutation step below points at a row of it.

## Global Constraints

- **Domain names are Spanish, never translated** (`convocante`, `grafia`, `nivel1`,
  `codigo_invente`). English only for lineage columns. **All comments and docstrings in
  Spanish**, matching every file you touch.
- **The comment-style guide is binding.** Module docstring ≤ 15 lines, in the order *what
  it is · layer and what it does not do · `Invariantes:` · `Spec:`*. Function docstrings
  contract-first, with a `Por qué:` block of ≤ 4 lines **at the end**.
  `Transacción: del llamante.` / `Transacción: commitea por dentro.` / `No sale a la red.`
  are literal lines. `#:` blocks ≤ 4 lines. **No history, no test names in a docstring, at
  most one spec reference per docstring.**
- **Nothing is pushed.** Commit locally only.
- **No new runtime dependency.** `httpx` and `psycopg[binary]` are the whole list.
- **No network.** This unit issues zero HTTP requests. There is no `red` test in it.
- **Every test is mutation-tested before it is committed:** break the production behaviour
  it pins, run it, confirm red, restore. **Mutate the sentence the operator reads**, not
  only the number in it (`pruebas.md`), and give every published population a quantity.
- **A migration, once applied, is frozen** — its checksum covers the whole file, comments
  included. **Never edit `0001`–`0011`.** Add `0012`. The first run of the new command
  applies it and freezes it forever.
- `BOE_AGENT_DSN` defaults silently to port 5432 while the dev database listens on
  **5433**. Export it. **Do not run the new command against the dev database** as part of
  this plan: `0009`–`0011` are unapplied there and any command would apply all four.
- Test commands: `uv run pytest -q` (offline), `uv run pytest -m db -q` (needs Docker).

---

## File Structure

| File | Responsibility |
|---|---|
| `src/boe_agent/dominio/convocante.py` (create) | `clave_convocante`: the pure normaliser and the only definition of the payer key. Stdlib only, imports nothing from the package. |
| `migraciones/0012_convocantes.sql` (create) | `convocante` and `convocante_grafia`, the generated `clave`, the CHECKs. Never edits `0001`–`0011`. |
| `src/boe_agent/db/convocantes.py` (create) | `proyectar_convocantes`: the `GROUP BY` over current `concesion`, the upsert, the guards, the quotas. Layer `db/`. |
| `src/boe_agent/comandos/convocantes.py` (create) | `python -m boe_agent.comandos.convocantes`. The **tenth** entry point. |
| `AGENTS.md` (modify) | `**Nine entry points**` → `**Ten entry points**`, and the new command in the list and in Commands. |
| `docs/superpowers/specs/arquitectura.md` (modify) | Line 34: *"nine of them"* → ten, plus the new name. |
| `docs/superpowers/specs/storage/01-model.md` (modify) | The `convocante` sketch becomes the two-table grain actually built. |
| `docs/superpowers/specs/storage/IMPLEMENTATION-ORDER.md` (modify) | §S5 gains its **Done when**, which it does not have today. |
| `tests/dominio/test_convocante.py` (create) | The normaliser. Pure, no marks. |
| `tests/db/test_convocantes_esquema.py` (create) | Every CHECK fires, by name. `@pytest.mark.db`. |
| `tests/db/test_convocantes.py` (create) | Projection behaviour, guards, idempotence, quotas. `@pytest.mark.db`. |
| `tests/comandos/test_convocantes.py` (create) | Conductor, transaction order, the printed sentence. `@pytest.mark.db`. |
| `tests/bdd/features/unidades/unidad-s5-*.feature` (create) | The acceptance gates C1, C2, C6. |
| `tests/bdd/test_convocantes.py` (create) | Step definitions for the above. |

---

## Task 1: The key, as one pure function

**Files:**
- Create: `src/boe_agent/dominio/convocante.py`
- Test: `tests/dominio/test_convocante.py`

**Interfaces:**
- Consumes: nothing. `dominio/` are the leaves of the import graph and this module imports
  nothing at all, not even from the standard library.
- Produces: `clave_convocante(nivel1: str, nivel2: str | None, nivel3: str | None) -> tuple[str, str | None, str | None]`, and `SEPARADOR` / `AUSENTE` as the two control characters the migration's generated column uses.

- [ ] **Step 1: Write the failing tests**

```python
# tests/dominio/test_convocante.py
"""La clave del convocante: qué funde y, sobre todo, qué NO funde.

Los valores de los casos salen de la población medida (diseño §1.2, §1.3),
no de ejemplos inventados: `ALICANTE/ALACANT` y `ÁLAMO, EL` son dos de las
406 grafías de `nivel3` de enero de 2025, y son justamente las que una
normalización más agresiva estropearía."""

import pytest

from boe_agent.dominio.convocante import AUSENTE, SEPARADOR, clave_convocante


class TestFundeLaGrafiaQueEsLaMismaCadena:
    def test_colapsa_los_espacios_interiores_y_los_de_los_bordes(self):
        assert clave_convocante("ESTADO", "X", "  A   B ") == clave_convocante(
            "ESTADO", "X", "A B"
        )

    def test_ignora_las_mayusculas(self):
        assert clave_convocante("ESTADO", "X", "A B") == clave_convocante(
            "estado", "x", "a b"
        )

    def test_el_nivel1_tambien_se_normaliza(self):
        assert clave_convocante(" AUTONOMICA ", None, None) == clave_convocante(
            "autonomica", None, None
        )


class TestNoFundeLoQueNadieHaDemostradoQueSeaLoMismo:
    def test_los_acentos_distinguen(self):
        # Medido: quitar acentos funde 0 de las 406 grafías de `nivel3`.
        # Su beneficio es cero y su coste no lo es.
        assert clave_convocante("LOCAL", "X", "ÁLAMO") != clave_convocante(
            "LOCAL", "X", "ALAMO"
        )

    def test_la_puntuacion_distingue(self):
        # `ALICANTE/ALACANT` es un nombre bilingüe: la barra es parte del
        # nombre, no un separador que haya que limpiar.
        assert clave_convocante("LOCAL", "X", "ALICANTE/ALACANT") != clave_convocante(
            "LOCAL", "X", "ALICANTE ALACANT"
        )

    def test_el_articulo_invertido_no_se_reordena(self):
        assert clave_convocante("LOCAL", "X", "ÁLAMO, EL") != clave_convocante(
            "LOCAL", "X", "EL ÁLAMO"
        )

    def test_el_nivel3_solo_no_es_la_clave(self):
        # 406 grafías de nivel3 dan 421 pares (nivel2, nivel3): al menos 15
        # nombres de tercer nivel se repiten bajo segundos niveles distintos.
        assert clave_convocante("LOCAL", "A", "SERVICIOS") != clave_convocante(
            "LOCAL", "B", "SERVICIOS"
        )


class TestLaAusenciaNoEsUnValor:
    def test_ninguno_y_la_cadena_vacia_son_la_misma_ausencia(self):
        assert clave_convocante("ESTADO", None, None) == clave_convocante(
            "ESTADO", "", "   "
        )

    def test_la_ausencia_no_se_confunde_con_un_nivel_publicado(self):
        assert clave_convocante("ESTADO", "X", None) != clave_convocante(
            "ESTADO", "X", "X"
        )

    def test_la_ausencia_se_representa_como_none_no_como_cadena(self):
        assert clave_convocante("ESTADO", None, None) == ("estado", None, None)


class TestLosSeparadoresNoPuedenAparecerEnUnNivel:
    def test_son_caracteres_de_control_distintos_entre_si(self):
        assert SEPARADOR != AUSENTE
        assert len(SEPARADOR) == 1 and len(AUSENTE) == 1
        assert ord(SEPARADOR) < 0x20 and ord(AUSENTE) < 0x20

    def test_un_nivel1_vacio_es_un_error_no_una_clave(self):
        # `concesion.nivel1` es NOT NULL y no vacío (`0007`). Una clave con
        # el primer nivel vacío sería una clave de pagador sin pagador.
        with pytest.raises(ValueError):
            clave_convocante("   ", None, None)


class TestEsTotalYDeterminista:
    def test_el_mismo_triple_da_siempre_la_misma_clave(self):
        uno = clave_convocante("ESTADO", "MINISTERIO", "DIRECCIÓN GENERAL")
        otro = clave_convocante("ESTADO", "MINISTERIO", "DIRECCIÓN GENERAL")
        assert uno == otro

    def test_no_mira_mas_alla_de_su_propio_triple(self):
        # No hay estado, ni caché, ni comparación con otros convocantes: la
        # decisión 2 prohíbe emparejar por parecido y aquí no hay con qué.
        assert clave_convocante("A", None, None) == ("a", None, None)
```

- [ ] **Step 2: Run them and confirm they fail**

Run: `uv run pytest tests/dominio/test_convocante.py -q`
Expected: FAIL — `ModuleNotFoundError: No module named 'boe_agent.dominio.convocante'`.

- [ ] **Step 3: Implement**

```python
# src/boe_agent/dominio/convocante.py
"""La clave normalizada del convocante de BDNS: un triple de niveles.

Capa `dominio/`: función pura, sin dependencias -- ni siquiera de la
librería estándar. No abre nada, no sale a la red y no compara un
convocante con otro.

Invariantes:
- Es total y determinista: el mismo triple da siempre la misma clave.
- Funde sólo grafías de la MISMA cadena (espacios y caja). Nunca acentos,
  puntuación ni orden de palabras: no hay medición que lo justifique.
- Un nivel ausente es `None`, nunca la cadena vacía. Son ausencia, no valor.

Spec: `docs/superpowers/specs/storage/01-model.md`.
"""

#: Separa los tres niveles dentro de la clave que construye la columna
#: generada de `0012`. U+001F (unit separator): no es un valor que un nivel
#: pueda tener, y una CHECK de la tabla lo comprueba en vez de suponerlo.
SEPARADOR = "\x1f"

#: Marca "este nivel no lo publicó la fuente". U+001E (record separator).
#: No es la cadena vacía a propósito: `0007` prohíbe el nivel vacío para que
#: ausencia y valor no se confundan, y aquí se mantiene esa distinción.
AUSENTE = "\x1e"


def _nivel(valor: str | None) -> str | None:
    """Un nivel normalizado, o `None` si la fuente no publicó nada.

    Colapsa los espacios (interiores y de los bordes) y baja la caja con
    `casefold`. Nada más: ni acentos, ni puntuación, ni reordenaciones.

    Por qué: sobre la población medida, cada rung por encima de estos dos
    funde exactamente cero grafías y estropea cadenas que sí están en el
    corpus -- `ALICANTE/ALACANT` partido en dos topónimos reales."""
    if valor is None:
        return None
    normalizado = " ".join(valor.split()).casefold()
    return normalizado or None


def clave_convocante(
    nivel1: str, nivel2: str | None, nivel3: str | None
) -> tuple[str, str | None, str | None]:
    """El triple normalizado que identifica a un convocante. Levanta
    `ValueError` si el primer nivel queda vacío tras normalizar.

    No sale a la red.

    Por qué el primer nivel es un error y los otros dos no: `concesion`
    exige `nivel1` no nulo y no vacío, así que un triple sin él no viene de
    la fuente. Los otros dos sí faltan en la fuente y su ausencia es un
    dato."""
    primero = _nivel(nivel1)
    if primero is None:
        raise ValueError("un convocante sin `nivel1` no es un convocante")
    return primero, _nivel(nivel2), _nivel(nivel3)
```

- [ ] **Step 4: Run and confirm pass**

Run: `uv run pytest tests/dominio/ -q`
Expected: PASS, and the pre-existing `dominio` tests still pass.

Then confirm the leaf rule by hand — `dominio/` may not acquire a dependency:
`grep -n '^import\|^from' src/boe_agent/dominio/convocante.py` must print **nothing**,
and `uv run pytest tests/guardas/ -q` must stay green.

- [ ] **Step 5: Mutation-test** (design §5, C3 and C4)

For each, break it, confirm red, restore:
1. Delete `.casefold()` → `test_ignora_las_mayusculas` must fail.
2. Delete `" ".join(valor.split())`, leaving `valor.casefold()` → `test_colapsa_los_espacios_interiores_y_los_de_los_bordes` must fail.
3. Add accent stripping (`unicodedata.normalize('NFKD', …)` + drop combining) → `test_los_acentos_distinguen` must fail. **This one is the point of the whole task**: it must be seen failing, because it is the change someone will propose.
4. Return `""` instead of `None` for an absent level → `test_la_ausencia_se_representa_como_none_no_como_cadena` must fail.
5. Make `_nivel("")` return `""` rather than `None` → `test_ninguno_y_la_cadena_vacia_son_la_misma_ausencia` must fail.

- [ ] **Step 6: Commit**

```
git add src/boe_agent/dominio/convocante.py tests/dominio/test_convocante.py
git -c user.name=AndresRubio -c user.email=2109109+AndresRubio@users.noreply.github.com commit
```
Subject, Spanish narrative, in the style of `git log --oneline -10`.

---

## Task 2: Migration `0012` and its schema tests

**Files:**
- Create: `migraciones/0012_convocantes.sql`
- Test: `tests/db/test_convocantes_esquema.py`

**Interfaces:**
- Consumes: nothing from Python. The generated `clave` re-implements Task 1's *encoding*
  (not its normalisation) in SQL, deliberately — the normalised values arrive already
  normalised, and the database only joins them.
- Produces: tables `convocante`, `convocante_grafia`.

- [ ] **Step 1: Write the migration**

Header first, in Spanish, ≤ the house shape: what the table is, which spec line it
implements, **which population every figure in it was measured on and on what date**, and
what it deliberately does not do. A migration freezes on first apply, so a loose figure in
it can never be corrected.

```sql
-- 0012_convocantes.sql -- la dimensión de pagador de BDNS (S5).
--
-- Recoge el aplazamiento que `0007_l1_concesiones.sql`, apartado (d), deja
-- dicho con nombre: allí `nivel1`/`nivel2`/`nivel3` se guardan CRUDOS y la
-- clave normalizada "es otra unidad (S5)". Esta es.
--
-- Qué NO hace, y es deliberado:
--
--   (a) NO toca `concesion`. Ni columna nueva, ni FK en ninguno de los dos
--   sentidos. El motivo es el que `01-model.md` da para `-> entidad`: una
--   FK invierte el orden de escritura y dejaría L1 sin poder escribirse
--   hasta que estuviera poblada una tabla DERIVADA de L1. Lo que sustituye
--   a la FK es un test: tras proyectar, todo triple crudo de una
--   `concesion` vigente tiene fila en `convocante_grafia`.
--
--   (b) NO versiona. Estas dos tablas son derivadas y recomputables: su
--   historia ya está en la de `concesion`. Sin `content_hash`, sin
--   `valid_from`, sin `valid_to`, sin lápida. Una lápida aquí no
--   significaría nada: un convocante no desaparece de la fuente, deja de
--   aparecer entre las filas vigentes, y eso ya se ve en su recuento a cero.
--
--   (c) NO pone CHECK sobre los valores de `nivel1`. En las dos poblaciones
--   medidas son cuatro y sólo cuatro (ESTADO, AUTONOMICA, LOCAL, OTROS),
--   y aun así no se cierra el conjunto: el día que la fuente publique un
--   quinto, un CHECK en un fichero congelado aborta la proyección y no hay
--   más remedio que otra migración. En su lugar el comando PUBLICA el
--   recuento de primeros niveles distintos, para que un quinto se vea.
--
-- Población y denominador de las cifras de este fichero, medidas el
-- 2026-09-22 en lectura contra la base de desarrollo (enero de 2025
-- cargado, `PROGRESS.md` §16), sobre las 41.170 filas VIGENTES de
-- `concesion` -- no sobre los 2.468.555 registros recibidos, que incluyen
-- 2.427.385 personas físicas descartadas en el borde y que nunca llegan
-- aquí. Donde se compara con la fixture de un día
-- (`tests/fixtures/concesiones_2026-09-03.json`, 291 organizaciones de 600
-- recibidas) se dice cuál es cuál: son mediciones distintas, no la misma
-- cifra redondeada de dos maneras.
--
--   421 convocantes distintos de 41.170 filas vigentes.
--   `nivel2` NULL en 0 de 41.170 (y en 0 de 291): el esquema lo permite,
--     la población no lo ha enseñado nunca, y sus tests son sintéticos.
--   `nivel3` NULL en 251 de 41.170 (0,610 %) = 12 de los 421 convocantes.
--   `codigo_invente` NULL en 26.575 de 41.170 (64,55 %); lo llevan 66 de
--     los 421 convocantes (15,68 %). En la fixture, 199 de 291 (68,38 %).
--     La cifra de corpus que cita `05-scope-rules.md` (67,8 %) es una
--     TERCERA población, de 12 días de 2025: se compara, no se sustituye.
--   `codigo_invente` en conflicto dentro de un convocante: 0 de 421 y 0 de
--     48. Por eso vive aquí como columna llana -- y por eso el proyector
--     RECHAZA en vez de arbitrar el día que sean dos.
--
-- La decisión portante: la clave es una columna GENERADA, no una UNIQUE de
-- tres columnas. Una UNIQUE de tres columnas no restringe nada cuando dos
-- son nulables -- en Postgres los NULL son distintos entre sí por defecto,
-- así que los 12 convocantes con `nivel3` NULL podrían insertarse dos
-- veces y la restricción lo permitiría, en silencio, justo sobre las filas
-- frágiles. Se descartan las dos alternativas: `NULLS NOT DISTINCT`
-- clavaría un mínimo de Postgres 15 dentro de un fichero que nadie podrá
-- editar, y un centinela de cadena vacía re-crearía en `convocante` el bug
-- que `0007` prohíbe con `concesion_nivel3_no_vacio`. La columna generada
-- es el patrón de `entidad.clave` (`0008`), por sus mismos motivos: la
-- calcula la base, así que ningún INSERT puede escribirla distinta, y le
-- da al upsert una sola columna sobre la que arbitrar.

CREATE TABLE convocante (
  id             bigserial PRIMARY KEY,

  -- Los tres niveles YA normalizados por `dominio.convocante`. La base no
  -- normaliza: sólo junta. Una copia de la normalización en SQL sería una
  -- segunda definición de la clave, y divergiría.
  nivel1         text NOT NULL,
  nivel2         text,
  nivel3         text,

  -- La clave. `\x1f` separa niveles; `\x1e` marca el nivel que la fuente
  -- no publicó. Ninguno de los dos puede aparecer dentro de un nivel, y
  -- las CHECK de abajo lo comprueban en vez de suponerlo: medido, 0 de las
  -- 1.251 cadenas de nivel del corpus lleva ningún carácter de control.
  clave          text GENERATED ALWAYS AS (
                   nivel1 || E'\x1F' ||
                   coalesce(nivel2, E'\x1E') || E'\x1F' ||
                   coalesce(nivel3, E'\x1E')
                 ) STORED,

  -- El `codigoInvente` de la fuente donde lo hay. Nullable en 355 de los
  -- 421 convocantes medidos (84,32 %), y nada depende de él
  -- (`05-scope-rules.md`): es un puente futuro, no una clave.
  codigo_invente text,

  -- Recuentos de la proyección, recalculados enteros en cada pasada. Son
  -- de la población VIGENTE: un convocante que deja de aparecer conserva
  -- su fila con estos a cero, nunca se borra.
  concesiones_vigentes      integer NOT NULL,
  ayuda_equivalente_vigente numeric NOT NULL,
  grafias                   integer NOT NULL,

  CONSTRAINT convocante_clave_unica UNIQUE (clave),
  CONSTRAINT convocante_nivel1_no_vacio CHECK (nivel1 <> ''),
  CONSTRAINT convocante_nivel2_no_vacio CHECK (nivel2 IS NULL OR nivel2 <> ''),
  CONSTRAINT convocante_nivel3_no_vacio CHECK (nivel3 IS NULL OR nivel3 <> ''),
  CONSTRAINT convocante_niveles_sin_control
    CHECK (coalesce(nivel1, '') || coalesce(nivel2, '') || coalesce(nivel3, '')
           !~ '[\x00-\x1f]'),
  CONSTRAINT convocante_codigo_invente_no_vacio
    CHECK (codigo_invente IS NULL OR codigo_invente <> ''),
  CONSTRAINT convocante_concesiones_no_negativas CHECK (concesiones_vigentes >= 0),
  CONSTRAINT convocante_grafias_positivas CHECK (grafias >= 1),
  -- Ni NaN ni Infinity: en el orden de `numeric`, NaN compara como MAYOR
  -- que cualquier finito, así que un `>= 0` desnudo los deja pasar y una
  -- sola fila así convierte en NaN el `sum()` de toda la tabla. La forma
  -- es la de `0007`, literal, porque está medida: `x = x` NO sirve -- en
  -- `numeric`, al revés que en IEEE, `NaN = NaN` es `true` --, y `<> 'NaN'`
  -- sí. Es la guarda que `0010` no llevaba y `0007` sí.
  CONSTRAINT convocante_ayuda_finita
    CHECK (ayuda_equivalente_vigente >= 0
           AND ayuda_equivalente_vigente <> 'NaN'
           AND ayuda_equivalente_vigente < 'Infinity')
);

CREATE TABLE convocante_grafia (
  convocante_id  bigint NOT NULL REFERENCES convocante(id),

  -- El triple CRUDO, verbatim de la fuente. Es lo que `01-model.md` y
  -- `05-scope-rules.md` piden retener, para los tres niveles y no sólo
  -- para el tercero.
  nivel1_raw     text NOT NULL,
  nivel2_raw     text,
  nivel3_raw     text,

  clave_grafia   text GENERATED ALWAYS AS (
                   nivel1_raw || E'\x1F' ||
                   coalesce(nivel2_raw, E'\x1E') || E'\x1F' ||
                   coalesce(nivel3_raw, E'\x1E')
                 ) STORED,

  veces          integer NOT NULL,

  CONSTRAINT convocante_grafia_grano PRIMARY KEY (convocante_id, clave_grafia),
  CONSTRAINT convocante_grafia_nivel1_no_vacio CHECK (nivel1_raw <> ''),
  CONSTRAINT convocante_grafia_nivel2_no_vacio
    CHECK (nivel2_raw IS NULL OR nivel2_raw <> ''),
  CONSTRAINT convocante_grafia_nivel3_no_vacio
    CHECK (nivel3_raw IS NULL OR nivel3_raw <> ''),
  CONSTRAINT convocante_grafia_veces_no_negativas CHECK (veces >= 0)
);

-- El único índice que una consulta de verdad necesita: el join desde
-- `concesion` es por el triple CRUDO, con igualdad exacta y sin evaluar
-- ninguna normalización en SQL.
CREATE UNIQUE INDEX convocante_grafia_por_triple
  ON convocante_grafia (clave_grafia);
```

> **`convocante_grafia_por_triple` is UNIQUE across the whole table, not per
> `convocante_id`.** That is the constraint that makes coverage a function: one raw triple
> belongs to exactly one payer. Without it the projection could attach the same spelling to
> two payers and C1 would still pass.

- [ ] **Step 2: Write the failing schema tests**

`tests/db/test_convocantes_esquema.py`, in the shape of `test_entidades_esquema.py`: raw
`conn.execute` inserts, each asserting the **named** constraint rejects, never just "something
failed". The `conn` fixture applies `0001`..`0012`.

Cover, one test each: the generated `clave` rejects an `INSERT` that names it; two payers
differing only in `nivel3 IS NULL` vs `nivel3 = 'X'` both insert and are two rows; the same
normalised triple twice violates `convocante_clave_unica`; a `nivel2 = ''` is rejected by
name; a level containing `\x1f` is rejected by `convocante_niveles_sin_control`; `'NaN'` is
rejected by `convocante_ayuda_finita`; `grafias = 0` is rejected; a grafía whose
`convocante_id` does not exist is rejected by the FK; the same raw triple under two payers
violates `convocante_grafia_por_triple`.

```python
def test_dos_convocantes_solo_se_distinguen_por_la_ausencia_del_tercer_nivel(self, conn):
    # 12 de los 421 convocantes medidos tienen `nivel3` NULL. Con una
    # UNIQUE de tres columnas esta pareja se insertaría dos veces sin
    # protestar; con la clave generada son dos filas distintas y una
    # repetición de cualquiera de las dos sí choca.
    _insertar(conn, nivel3=None)
    _insertar(conn, nivel3="x")
    conn.commit()
    assert _contar(conn) == 2
    with pytest.raises(psycopg.errors.UniqueViolation) as exc:
        _insertar(conn, nivel3=None)
    assert "convocante_clave_unica" in str(exc.value)
```

- [ ] **Step 3: Run and confirm failure**

Run: `uv run pytest tests/db/test_convocantes_esquema.py -q -m db`
Expected: FAIL — `relation "convocante" does not exist` before the migration is in place;
after Step 1, PASS. Run Step 2's tests **before** writing the migration if the order allows
it; if not, the confirmation of failure is done by mutation in Step 5 instead, and say so.

- [ ] **Step 4: Confirm the migration is well-formed and additive**

- `uv run pytest tests/db/test_migraciones.py -q -m db` — the checksum runner accepts the
  new file and still rejects an edit to an applied one.
- `git diff --stat migraciones/` must show **only** `0012_convocantes.sql` added.
- Confirm by grep that `0012` contains no `ALTER TABLE concesion` and no `REFERENCES concesion`.

- [ ] **Step 5: Mutation-test the schema** (design §5, C4)

1. Change `coalesce(nivel3, E'\x1E')` to `coalesce(nivel3, '')` in both generated columns → `test_dos_convocantes_solo_se_distinguen_por_la_ausencia_del_tercer_nivel` must fail. *(Executed 2026-09-22: **this mutation cannot make any test fail**, and the reason is a guard written three lines above it. `convocante_nivel3_no_vacio` forbids the empty string, so the pair the mutation is meant to collide — `(n1, n2, NULL)` against `(n1, n2, '')` — cannot both exist: the second is rejected at INSERT. The collision is unreachable by any valid insert, so the sentinel's value here is not that it is testable but that it survives a future weakening of that CHECK. The distinction it protects is still tested, on `clave_convocante` in Task 1 (C4's first half), where no CHECK intervenes.)*
2. Drop `convocante_niveles_sin_control` → its test must fail.
3. Drop the `UNIQUE` from `convocante_grafia_por_triple` → the two-payers-one-spelling test must fail.
4. Weaken `convocante_ayuda_finita` to `CHECK (ayuda_equivalente_vigente >= 0)` alone → the `'NaN'` test must fail. Measured on Postgres 16: `'NaN'::numeric >= 0` is `true`, so the bare comparison genuinely lets NaN through and this mutation bites. A mutation to `x = x` must **also** be run and seen to bite, because `NaN = NaN` is `true` in `numeric` and that is the wrong guard someone will write.

- [ ] **Step 6: Commit** — `migraciones/0012_convocantes.sql`, `tests/db/test_convocantes_esquema.py`, by explicit path.

---

## Task 3: The projection

**Files:**
- Create: `src/boe_agent/db/convocantes.py`
- Test: `tests/db/test_convocantes.py`

**Interfaces:**
- Consumes: `boe_agent.dominio.convocante.clave_convocante`, `boe_agent.dominio.errores.ErrorIngesta`, `psycopg`.
- Produces: `proyectar_convocantes(conn) -> ResultadoConvocantes`; `Cuota` (numerador, denominador, poblacion, `.porcentaje`); exceptions `DimensionVacia`, `DimensionMenguada`, `ConvocanteIncoherente`; `UMBRAL_MERMA`.
- Does **not** produce: anything that opens a connection, prints, or talks to the network.

- [ ] **Step 1: Write the failing tests**

`tests/db/test_convocantes.py`, `@pytest.mark.db`. The population for every test is built
by inserting rows into `concesion` directly (the projection's only input), and each test
states in a comment where its values come from. Classes, one behaviour each:

```python
class TestElTripleCrudoSiempreTieneConvocante:
    def test_cobertura_del_cien_por_cien_por_construccion(self, conn):
        # C1. La `IS NOT DISTINCT FROM` es portante: con `=` esta consulta
        # pasa en vacío justo sobre los convocantes con `nivel3` NULL, que
        # son 12 de los 421 medidos.
        _sembrar_concesiones(conn, TRIPLES_MEDIDOS)
        proyectar_convocantes(conn)
        with conn.cursor() as cur:
            cur.execute("""
                SELECT count(*) FROM concesion c
                WHERE c.valid_to IS NULL AND NOT EXISTS (
                  SELECT 1 FROM convocante_grafia g
                  WHERE g.nivel1_raw = c.nivel1
                    AND g.nivel2_raw IS NOT DISTINCT FROM c.nivel2
                    AND g.nivel3_raw IS NOT DISTINCT FROM c.nivel3)
            """)
            assert cur.fetchone()[0] == 0

class TestLaClaveFundeLasGrafiasYSoloEsas:
    def test_dos_grafias_de_lo_mismo_son_un_convocante_con_dos_grafias(self, conn): ...
    def test_dos_organismos_distintos_no_se_funden(self, conn): ...

class TestCodigoInvente:
    def test_se_conserva_cuando_todas_las_filas_coinciden(self, conn): ...
    def test_dos_valores_distintos_no_se_arbitran_se_rechazan(self, conn):
        # C5. Medido: 0 de 421 y 0 de 48. Sintético a propósito, y el
        # umbral es "cualquier desacuerdo" porque no hay distribución
        # sobre la que calibrar otra cosa.
        ...
    def test_un_rechazo_no_deja_nada_escrito(self, conn): ...

class TestNuncaBorra:
    def test_un_convocante_que_deja_de_aparecer_conserva_su_fila_a_cero(self, conn): ...
    def test_conserva_tambien_sus_grafias(self, conn): ...

class TestLasGuardas:
    def test_una_proyeccion_vacia_es_un_error(self, conn): ...
    def test_una_merma_por_debajo_del_umbral_se_rechaza_entera(self, conn): ...
    def test_no_hay_bandera_para_saltarse_la_guarda(self, conn):
        import inspect
        assert "forzar" not in inspect.signature(proyectar_convocantes).parameters

class TestEsRecomputable:
    def test_dos_pasadas_seguidas_no_mueven_ningun_id(self, conn): ...
    def test_la_segunda_pasada_no_cambia_ningun_recuento(self, conn): ...

class TestLasCuotasLlevanDenominador:
    def test_cada_cuota_nombra_su_poblacion(self, conn): ...
    def test_una_poblacion_vacia_da_none_y_no_cero(self, conn): ...
```

- [ ] **Step 2: Run and confirm failure**

Run: `uv run pytest tests/db/test_convocantes.py -q -m db`
Expected: FAIL — `ModuleNotFoundError: No module named 'boe_agent.db.convocantes'`.

- [ ] **Step 3: Implement**

Module docstring, ≤ 15 lines, in the house order:

> *The docstring dictated below is **19 lines**, against this plan's own ≤ 15 rule (§ the
> binding comment-style note). It was kept as dictated on 2026-09-22 rather than cut,
> because every line it exceeds by is an invariant, and a plan that dictates text verbatim
> and a rule that text breaks is a contradiction in the plan, not in the module. Noted so
> the next reader does not "fix" one of them at random.*

```python
"""La dimensión de pagador de BDNS: un `GROUP BY` sobre `concesion` vigente
que mantiene `convocante` y `convocante_grafia`.

Capa `db/`. Proyección **derivada y recomputable**, no un libro: su
historia ya está en la de `concesion`, y por eso no está versionada. No
sale a la red y no normaliza aquí -- la clave la da `dominio.convocante`.

Invariantes:
- Un convocante es un triple de niveles normalizado. Nunca se emparejan
  dos convocantes por parecido: la clave es una función de un solo triple.
- Se reconstruye por upsert: nunca `DELETE`, nunca `TRUNCATE`. Lo que deja
  de aparecer conserva su fila, con sus recuentos a cero.
- Un resultado vacío o menguado es un error: no se escribe nada y no hay
  bandera para saltárselo.
- Un `codigo_invente` en conflicto dentro de un convocante se rechaza; no
  se arbitra.
- Transacción: del llamante.

Spec: `docs/superpowers/specs/storage/01-model.md`.
"""
```

Then, in order:

- `#:` blocks (≤ 4 lines each) for `UMBRAL_MERMA = 0.8`, the advisory-lock literal (a fixed
  integer, **never** `hash()` of a module name — `PYTHONHASHSEED` would give two processes
  two different locks), and the population names.
- `Cuota` and `ResultadoConvocantes` as `NamedTuple`s. `Cuota.porcentaje` returns `None`,
  not `0.0`, when the denominator is zero.
- `_exigir_transaccion(conn, "proyectar_convocantes")`, copied in shape from
  `db/entidades.py`.
- `_agregado_de_l1(conn)`: one query, the projection's whole input.

```sql
SELECT nivel1, nivel2, nivel3,
       count(*)                            AS veces,
       sum(ayuda_equivalente)              AS ayuda,
       array_agg(DISTINCT codigo_invente)
         FILTER (WHERE codigo_invente IS NOT NULL) AS codigos
FROM concesion
WHERE valid_to IS NULL
GROUP BY nivel1, nivel2, nivel3
```

  421 rows out of 41,170 on the measured population. Ordering is **not** taken from the
  database: the Python side sorts by the normalised key's code points, because
  `ORDER BY` collation is not determinism.

- `proyectar_convocantes(conn)`: take the advisory transaction lock, read the aggregate,
  fold the raw triples onto `clave_convocante(...)`, raise `ConvocanteIncoherente` on more
  than one distinct non-null `codigo_invente` within a fold, compare the new current counts
  against the stored ones and raise `DimensionVacia` / `DimensionMenguada` **before writing
  anything**, then upsert `convocante` (`ON CONFLICT (clave) DO UPDATE`), set
  `concesiones_vigentes = 0` / `ayuda_equivalente_vigente = 0` on stored payers absent from
  this pass, and upsert `convocante_grafia` (`ON CONFLICT (convocante_id, clave_grafia)
  DO UPDATE SET veces = excluded.veces`), retaining absent spellings at `veces = 0`.

Each public function's docstring: contract first, `Transacción: del llamante.` and
`No sale a la red.` as literal lines, and a `Por qué:` block of ≤ 4 lines at the end.

- [ ] **Step 4: Run and confirm pass**

Run: `uv run pytest tests/db/ -q -m db`
Expected: PASS, and every pre-existing `db` test still passes — nothing in this task
touches `concesion`.

- [ ] **Step 5: Mutation-test** (design §5, C1, C2, C5, C6, C7, C8)

For each: break it, confirm red, restore.
1. Add `AND nivel3 IS NOT NULL` to the aggregate's `WHERE` → the coverage test must fail.
2. Rewrite the coverage query's `IS NOT DISTINCT FROM` as `=`, leaving the projection whole → the coverage test must **fail**. *(This step said the test must still pass, and that the `=` form "passes vacuously on the 12 null-`nivel3` payers". Executed 2026-09-22, the opposite: in `count(*) … WHERE NOT EXISTS (…)`, a null level makes `=` yield NULL, `NOT EXISTS` becomes true, and those rows are counted as orphans — so the `=` form raises a **false alarm on an intact projection**, 251 of 41,170 January rows. The operator is still load-bearing, for the opposite reason. Design §5, "C1's `IS NOT DISTINCT FROM`: right operator, wrong reason".)*
3. Replace `ConvocanteIncoherente` with `max(codigos)` → the conflict test must fail, and its sibling asserting **zero rows written** must fail too.
4. Replace the retain-at-zero branch with `DELETE` → `TestNuncaBorra` must fail.
5. Set `UMBRAL_MERMA = 0.0` → the shrink test must fail.
6. Change `Cuota.porcentaje` to return `0.0` on a zero denominator → its test must fail.
7. Turn the upsert into a plain `INSERT` → `test_dos_pasadas_seguidas_no_mueven_ningun_id` must fail.

- [ ] **Step 6: Commit** — `src/boe_agent/db/convocantes.py`, `tests/db/test_convocantes.py`.

---

## Task 4: The tenth entry point, and the two documents that claim there are nine

**Files:**
- Create: `src/boe_agent/comandos/convocantes.py`
- Modify: `AGENTS.md`, `docs/superpowers/specs/arquitectura.md`
- Test: `tests/comandos/test_convocantes.py`

**Interfaces:**
- Consumes: `db.conexion.conectar`, `db.migraciones.aplicar` + `DIRECTORIO_POR_DEFECTO`, `db.convocantes.proyectar_convocantes`.
- Produces: `python -m boe_agent.comandos.convocantes`. A script, not a CLI: no `argparse`, no options, no date range — the projection is of the whole current table.
- **Nothing imports this module.**

- [ ] **Step 1: Observe the entry-point guard failing before editing `AGENTS.md`**

`tests/apoyo/test_puntos_de_entrada.py` reads the word out of `AGENTS.md` and compares it
to a `grep` over `src/`. Write `comandos/convocantes.py` **first**, then run:

Run: `uv run pytest tests/apoyo/test_puntos_de_entrada.py -q`
Expected: FAIL — `AGENTS.md dice Nine y hay [...]` with ten names.

This is the mutation for design §5 C9, and it must be **seen failing** before `AGENTS.md`
is edited. An edit made before the failure was observed is an untested edit. (Its `NUMEROS`
map already contains `ten`; no test file changes.)

- [ ] **Step 2: Write the failing conductor tests**

`tests/comandos/test_convocantes.py`, `@pytest.mark.db`:

> *This task named `tests/comandos/test_entidades.py` as the sibling to mirror. **That file
> does not exist** — `comandos/entidades.py` has no test module of its own, which is itself
> worth knowing. `tests/comandos/test_ingesta_de_un_dia.py` was used instead, 2026-09-22:
> same layer, same fixtures, and it already tests a conductor's transaction order.*

```python
class TestElOrdenDeLasTransacciones:
    def test_aplica_migraciones_antes_de_proyectar(self, ...): ...
    def test_una_proyeccion_fallida_deja_el_esquema_puesto_y_la_dimension_intacta(self, ...): ...
    def test_cierra_siempre_la_conexion(self, ...): ...

class TestLaFraseQueLeeElOperador:
    def test_cada_cifra_sale_con_su_denominador(self, capsys, ...):
        # `pruebas.md`: se imprime `numerador/denominador` y DESPUÉS el
        # porcentaje, nunca el porcentaje solo.
        ...
    def test_cada_cuota_nombra_su_poblacion(self, capsys, ...):
        # 66/421 [convocantes vigentes] y 66/41170 [concesiones vigentes]
        # son dos afirmaciones distintas y se leen igual sin el corchete.
        ...
    def test_publica_cuantos_primeros_niveles_distintos_ha_visto(self, capsys, ...):
        # No hay CHECK sobre `nivel1` (diseño DS5-4): lo que hay es esta
        # cifra, para que un quinto valor se vea el día que llegue.
        ...
```

- [ ] **Step 3: Implement**

Mirror `comandos/entidades.py` exactly: a `_informar(resultado)` that prints the tally then
each `Cuota` as `numerador/denominador = porcentaje%  [poblacion]`, and a `_main()` that
opens the connection, `aplicar`s, projects, commits, prints, and closes in a `finally`.
`_main`'s docstring carries the literal line
`Transacción: **dos**, no una. `migraciones.aplicar` commitea por dentro; la de la proyección es de este script`
and a `Por qué:` block of ≤ 4 lines explaining the order.

The quotas to publish, each with its own denominator and population name:

| line | numerator / denominator | population |
|---|---|---|
| coverage | current `concesion` rows with a grafía / current `concesion` rows | `concesiones vigentes` |
| with `codigo_invente` | payers carrying one / payers | `convocantes vigentes` |
| more than one spelling | payers with `grafias > 1` / payers | `convocantes vigentes` |
| distinct `nivel1` | distinct first levels / payers | `convocantes vigentes` |
| retained at zero | payers with `concesiones_vigentes = 0` / payers | `convocantes vigentes` |

- [ ] **Step 4: Update the two documents that claim nine**

- `AGENTS.md` line 66: `**Nine entry points**` → `**Ten entry points**`, and add
  `comandos.convocantes` (10) to the list.
- `AGENTS.md` Commands block: add
  `uv run python -m boe_agent.comandos.convocantes   # recompute the payer dimension`,
  beside `comandos.entidades`.
- `docs/superpowers/specs/arquitectura.md` line 34: *"nine of them"* → ten, with the new
  name in its numbered list. **Both in this commit** — a count that lives in two documents
  and moves in one is this repository's recorded failure mode.

- [ ] **Step 5: Run and confirm pass**

Run: `uv run pytest tests/apoyo/test_puntos_de_entrada.py tests/comandos/ -q`
Then: `grep -rn 'if __name__ == "__main__"' src/ | wc -l` → **10**, and read the ten names
to confirm they are the ten `AGENTS.md` lists.

- [ ] **Step 6: Mutation-test** (design §5, C9, C10)

1. Revert `AGENTS.md` to `Nine` → `test_agents_md_afirma_la_cifra_real` must fail. Restore.
2. Delete the denominator from the coverage line, leaving the percentage → its test must fail.
3. Swap `[convocantes vigentes]` for `[concesiones vigentes]` on the `codigo_invente` line → the population test must fail. **This is `pruebas.md`'s rule**: the sentence, not only the number.
4. Delete the distinct-`nivel1` line entirely → its test must fail (a deleted report is the failure `pruebas.md` records surviving every numeric mutation).
5. Move `conn.commit()` above `proyectar_convocantes` → the failed-projection test must fail.

> *Executed 2026-09-22: **mutations 2, 3 and 5 did not go red against the tests as sketched
> above.** A dropped denominator, a swapped population name and a premature commit all
> survived, because the assertions as drafted checked that the expected substring was
> present rather than that the wrong one was absent, and the transaction test asserted on
> the exception rather than on the database. Each needed a stronger assertion, and the
> premature commit needed a new test as well —
> `test_confirma_la_proyeccion_tras_escribirla`. A mutation that does not bite is not a
> passing step; it is a test that was not yet a test.*

- [ ] **Step 7: Commit** — `src/boe_agent/comandos/convocantes.py`, `tests/comandos/test_convocantes.py`, `AGENTS.md`, `docs/superpowers/specs/arquitectura.md`, by explicit path.

---

## Task 5: The acceptance gates as Gherkin

**Files:**
- Create: `tests/bdd/features/unidades/unidad-s5-un-triple-crudo-siempre-tiene-convocante.feature`
- Create: `tests/bdd/features/unidades/unidad-s5-la-clave-funde-la-grafia-y-no-el-organismo.feature`
- Create: `tests/bdd/features/unidades/unidad-s5-la-dimension-nunca-borra.feature`
- Create: `tests/bdd/test_convocantes.py` (step definitions, one module for the group)

**Interfaces:** consumes everything from Tasks 1–4. No new production code.

- [ ] **Step 1: Write the features**

English keywords, Spanish domain nouns, verbatim, per `pruebas.md`. **Tag the scenarios,
not the features**, with `@db` — an untagged scenario that needs no database would still
drag a Postgres container behind it.

```gherkin
Feature: un triple crudo siempre tiene convocante
  Scenario: toda concesión vigente queda cubierta
    Given the current 'concesion' rows carry 3 distinct raw payer triples
    And one of them has a null 'nivel3'
    When the 'convocante' dimension is recomputed
    Then every current 'concesion' row has a row in 'convocante_grafia'
    And the command reports coverage with its denominator
```

> *The step text above is illustrative only. **Multi-line step phrasing of this shape is not
> valid for pytest-bdd's parser** — it reads one step per line and treats a continuation as
> a new, unmatched step. Executed 2026-09-22, every step was collapsed to a single line. The
> scenarios are otherwise the ones drawn here; see
> `tests/bdd/features/unidades/unidad-s5-*.feature` for the text that actually binds.*

- [ ] **Step 2: Write the step definitions**, Spanish comments and docstrings, one module for the group.

- [ ] **Step 3: Run and confirm they pass**

Run: `uv run pytest tests/bdd/ -q -m db`

- [ ] **Step 4: Mutation-test every scenario**

Per `pruebas.md`, no exceptions: a scenario never observed failing is a promise, not a test.
Reuse Task 3's mutations 1, 3 and 4 — one per feature — and confirm **each named scenario**
goes red, not merely that the run does.

- [ ] **Step 5: Commit** — the three feature files and the step module, by explicit path.

---

## Task 6: Amend what this unit settles

**Files:** `docs/superpowers/specs/storage/01-model.md`, `docs/superpowers/specs/storage/IMPLEMENTATION-ORDER.md`, `PROGRESS.md`.

**Interfaces:** none — this task produces corrections, not code.

- [ ] **Step 1: Correct `01-model.md`'s `convocante` sketch.** It shows one table with a
  single `nivel3_raw` column. What is built is two tables, the raw triple retained for all
  three levels, and the key as a generated column. Amend the block to what exists, in the
  style the file already uses for the `-> entidad` amendment: say what it said before and
  why it changed, do not silently overwrite. Its `codigo_invente` line says *"67.8% null"*
  — leave the corpus figure, and add the two populations this unit measured with their
  denominators and dates, marked as different populations.

- [ ] **Step 2: Give `IMPLEMENTATION-ORDER.md` §S5 a Done when.** It is the only S-unit
  without one. Write it from design §5 — coverage 100% with its denominator, the payer count
  produced from the row count, `codigo_invente` refused rather than arbitrated, never
  `DELETE`. **Each clause must name something that can fail**, and the section must say the
  normaliser's measured merge count is zero, so a later reader does not mistake a null
  result for an untested one.

- [ ] **Step 3: Record the run in `PROGRESS.md`**, as §16 records unit 6: the real numbers
  the first recompute produced, each with its denominator and its population, and the fact
  that `0012` is frozen from that moment. **Do not copy this plan's or the design's
  figures** — they are January 2025 read read-only on 2026-09-22 and the run is its own
  measurement.

- [ ] **Step 4: Confirm nothing else claims what this unit changed.**

```bash
grep -rn 'nine entry\|nine of them\|Nine entry' AGENTS.md docs/ src/
grep -rn 'nivel3_raw' docs/ src/ migraciones/
grep -rn 'convocante' docs/superpowers/specs/ | grep -v 2026-09-22
```
Every hit is either already amended by Task 4 or Step 1, or is a new one to amend here.

- [ ] **Step 5: Commit** — the three documents, by explicit path.

---

## What this plan does not do

Named so that a later reader does not take the silence for an oversight.

- **It does not build a serving view.** `v_concesion_rollup` and `v_cobertura` are S8.
- **It does not touch `parseo/concesiones.py`.** Its `_normalizar_instrumento` is the same
  three tokens as Task 1's `_nivel`, and folding them is design §6 R4 — reversible, small,
  with its own mutation, and not this unit's.
- **It does not backfill anything.** The projection is over whatever `concesion` already
  holds. `PROGRESS.md` §16 is one month and this unit does not change that.
- **It does not add a `nivel1` CHECK**, on purpose. Design DS5-4: the count is published
  instead, so a fifth value is reported rather than fatal.
- **It issues zero HTTP requests and has no `red` test.**
