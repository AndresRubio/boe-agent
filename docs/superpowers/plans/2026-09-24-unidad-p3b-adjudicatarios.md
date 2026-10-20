# Unit P3b — "The awardee is found by name" Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Make BOE contract awardees searchable by name: a `buscar_adjudicatarios(text)` SQL function in migration `0024`, a fifth corpus in `buscar`, and name lookup across both ledgers in `ficha`.

**Architecture:** One SQL function over the GIN index `0018` already built on `contrato.adjudicatario_raw`: full NIFs group under `upper(nif_adjudicatario)`, masked or NIF-less rows come back one row per contract, never aggregated. `comandos/buscar.py` prints it as the last corpus. `db/ficha.resolver` runs `buscar_entidades` and `buscar_adjudicatarios` in one snapshot and merges hits by `clave`; masked hits are never candidates but are counted and reported.

**Tech Stack:** Python 3.12, psycopg 3, PostgreSQL 16, pytest + testcontainers (`db` marker), pytest-bdd.

**Spec:** `docs/superpowers/specs/2026-09-24-unidad-p3b-adjudicatarios-design.md` (criteria P3b-C1…C14 in §5).

## Global Constraints

- Work in the worktree `/Users/autobot/Desktop/projects/boe-agent/.claude/worktrees/p3b` (branch `p3b-adjudicatarios`). Run every command from there. Never `cd` to the main checkout.
- Git identity: `git -c user.name=AndresRubio -c user.email=2109109+AndresRubio@users.noreply.github.com commit ...`. Every commit message ends with the exact line `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`. Commit by explicit path (`git add <paths>`), never `git add -A`.
- Commit subjects are in Spanish, in the house style: `P3b, tarea N: <qué cambia y por qué>`.
- Code, comments, docstrings, identifiers and user-facing strings are in Spanish, matching the surrounding files. Docs (`PROGRESS.md`, specs) are in English.
- **Never** touch the dev database on port 5433 with anything but read-only `SELECT`s, never apply a migration there, never run anything that calls BDNS or BOE live. `0024` is applied on 5433 only by the owner.
- Migrations `0001`–`0023` must not be edited (0001–0022 are frozen on 5433 by checksum; `0023` belongs to S8b). `0018`'s comment "tiene índice y ninguna función" is corrected in `0024`'s header, not in `0018`.
- The two ledgers are never summed, neither money nor counts. No output line and no sort key may add a grants figure to a contracts figure.
- A masked NIF (`*` anywhere) is never grouped, joined, compared or merged with anything; masked hits are one row per `contrato` row.
- Every new test must be shown to fail under its criterion's mutation (spec §5), then the mutation reverted byte-identically (`git diff --stat` shows only intended files). macOS BSD `sed -i` needs `sed -i ''` and can silently no-op: after applying a mutation, `git diff` must show it.
- Python is CPython 3.12 (the worktree's `.venv` was created with `uv sync --extra dev --python 3.12`; the suite's recorded figures are on 3.12.13). Run tests with `uv run pytest <path> -q` (the `db` marker needs Docker; it is enabled by default in this repo). The full offline suite is `uv run pytest -q`.

---

## File structure

| File | Change | Responsibility |
|---|---|---|
| `migraciones/0024_buscar_adjudicatarios.sql` | create | the function, and the header correcting `0018` §(f) |
| `tests/db/test_adjudicatarios.py` | create | behaviour of the function: C1–C6, C14 |
| `tests/db/test_adjudicatarios_texto.py` | create | text bindings of `0024`: same expression as the index, `STABLE`/`sql`, nothing but one function |
| `tests/db/test_busqueda.py`, `tests/comandos/test_buscar.py`, `tests/bdd/test_busqueda.py` | modify | their "base without `0018`" copies must also leave out `0024`, which depends on it |
| `src/boe_agent/db/lectura.py` | modify | `MIGRACION_DE_FUNCION` and `nombrar_ausentes`: one place that says which migration a missing search function comes from |
| `src/boe_agent/comandos/buscar.py` | modify | fifth corpus |
| `tests/comandos/test_buscar.py` | modify | C7, C8 (buscar half), updated summary lines |
| `src/boe_agent/db/ficha.py` | modify | `resolver` merges both searches; `sin_ficha` on the three results |
| `src/boe_agent/comandos/ficha.py` | modify | candidate lines per ledger, the `sin ficha` line, new no-match message |
| `tests/db/test_ficha.py`, `tests/comandos/test_ficha.py`, `tests/bdd/test_ficha.py` | modify | C8 (ficha half)–C12, F1 tests whose wording changes |
| `tests/bdd/features/unidades/unidad-p3b-el-adjudicatario-se-busca-por-su-nombre.feature`, `tests/bdd/test_adjudicatarios.py` | create | C13 |
| `PROGRESS.md`, `AGENTS.md`, `docs/superpowers/specs/estado-actual.md`, `docs/superpowers/specs/postproceso/IMPLEMENTATION-ORDER.md`, the P3 and F1 specs | modify | documentation |

---

### Task 1: `0024` — the function, its behaviour and its text bindings

**Files:**
- Create: `migraciones/0024_buscar_adjudicatarios.sql`
- Create: `tests/db/test_adjudicatarios.py`
- Create: `tests/db/test_adjudicatarios_texto.py`
- Modify: `tests/db/test_busqueda.py` (the `0018`-less copy in `TestLoCrudoNoSeToca`)
- Modify: `tests/comandos/test_buscar.py` (the `0018`-less copy in `TestSoloLee`)
- Modify: `tests/bdd/test_busqueda.py` (the `0018`-less copy in the `Given` at line ~184 and the `Given` at ~214)

**Interfaces:**
- Produces: SQL `buscar_adjudicatarios(texto text) RETURNS TABLE (clave text, nif text, nombre text, grafias_coincidentes bigint, adjudicaciones bigint, con_ficha boolean, documento_id text, lote text)`.
- Produces: `tests/db/test_busqueda.py::DEPENDEN_DE_0018 = ("0018", "0024")`: the migration-number prefixes a "base without `0018`" must leave out; imported by the two other test files.

- [ ] **Step 1: Fix the three "base without `0018`" tests first (they break as soon as `0024` exists)**

`0024` calls `normalizar_busqueda`, which `0018` creates. Three tests copy every migration except `0018` into a temp directory and apply it, so with `0024` present that apply fails. In `tests/db/test_busqueda.py`, add below `NIF_CRUZ_ROJA = "Q2866001G"`:

```python
#: Las migraciones que una base "sin `0018`" tiene que dejar fuera: `0018` y
#: las que llaman a lo que crea. `0024` (P3b) define `buscar_adjudicatarios`
#: con `normalizar_busqueda`, así que sin `0018` no se puede aplicar.
DEPENDEN_DE_0018 = ("0018", "0024")
```

In `TestLoCrudoNoSeToca.test_aplicar_0018_no_cambia_ninguna_grafia`, replace

```python
            if not fichero.name.startswith("0018"):
```

with

```python
            if not fichero.name.startswith(DEPENDEN_DE_0018):
```

and replace

```python
        assert aplicar(conexion_bd, DIRECTORIO_POR_DEFECTO) == ["0018_busqueda"]
```

with

```python
        assert aplicar(conexion_bd, DIRECTORIO_POR_DEFECTO) == [
            "0018_busqueda", "0024_buscar_adjudicatarios"
        ]
```

In `tests/comandos/test_buscar.py`, change the import line `from tests.db.test_busqueda import NIF_CRUZ_ROJA, _sembrar_senuelo` to `from tests.db.test_busqueda import DEPENDEN_DE_0018, NIF_CRUZ_ROJA, _sembrar_senuelo`, and in `test_sobre_una_base_sin_0018_sale_con_2_nombra_la_funcion_y_no_crea_nada` replace `if not fichero.name.startswith("0018"):` with `if not fichero.name.startswith(DEPENDEN_DE_0018):`.

In `tests/bdd/test_busqueda.py`, add `from tests.db.test_busqueda import DEPENDEN_DE_0018` to the imports, replace `if not fichero.name.startswith("0018"):` with `if not fichero.name.startswith(DEPENDEN_DE_0018):`, and replace `assert aplicar(contexto["conn"], DIRECTORIO_POR_DEFECTO) == ["0018_busqueda"]` with

```python
    assert aplicar(contexto["conn"], DIRECTORIO_POR_DEFECTO) == [
        "0018_busqueda", "0024_buscar_adjudicatarios"
    ]
```

(These three still pass before `0024` exists? No: the `aplicar` assertions will list only `0018_busqueda`. That is expected; they go green in Step 5.)

- [ ] **Step 2: Write the behaviour tests**

Create `tests/db/test_adjudicatarios.py`:

```python
"""Comportamiento de `migraciones/0024_buscar_adjudicatarios.sql` (unidad
P3b): el adjudicatario del BOE se busca por su nombre. Criterios P3b-C1 a
C6 y C14 del diseño
(`docs/superpowers/specs/2026-09-24-unidad-p3b-adjudicatarios-design.md`
§2.1, §5); las ataduras de texto viven en
`tests/db/test_adjudicatarios_texto.py`.

## De dónde sale cada población

- **Sintética**, con `_sembrar_contratos` de `tests/db/test_vistas.py`: cada
  test nombra lo que siembra. Las palabras (`ZORZALERA`, `ALCORNOQUE`) no
  existen en ningún otro sitio, para que una cuenta no pueda cuadrar por
  casualidad.
- **La fixtura del BOE**: los 30 contratos de `tests/fixtures/boe/anuncios/`,
  parseados y guardados como en `tests/db/test_contratos.py`
  (`TestLaFixturaEnteraEntra`). Lo que se afirma de ella se calcula de las
  filas guardadas, nunca se copia.
"""

import glob
from decimal import Decimal

import pytest

from boe_agent.db import contratos
from boe_agent.db.migraciones import DIRECTORIO_POR_DEFECTO, aplicar
from boe_agent.parseo import anuncios
from boe_agent.parseo.anuncios import ContratoEnCuarentena
from tests.db.test_busqueda import _escaneos_de_indice
from tests.db.test_vistas import _sembrar_contratos

pytestmark = pytest.mark.db


def _buscar(conn, texto: str) -> list[dict]:
    with conn.cursor() as cur:
        cur.execute("SELECT * FROM buscar_adjudicatarios(%s)", (texto,))
        columnas = [d.name for d in cur.description]
        filas = [dict(zip(columnas, f, strict=True)) for f in cur.fetchall()]
    conn.rollback()
    return filas


def _contrato(i: int, **cambios) -> dict:
    """Un contrato vigente con documento y hash propios: `_sembrar_contratos`
    numera desde 0 en cada llamada, así que la numeración va aquí."""
    base = {"documento_id": f"BOE-B-2025-{93_000 + i}", "fila_hash": f"{93_000 + i:064x}"}
    base.update(cambios)
    return base


@pytest.fixture
def conn(conexion_bd):
    aplicar(conexion_bd, DIRECTORIO_POR_DEFECTO)
    conexion_bd.commit()
    return conexion_bd


class TestLaFormaDeLaFila:
    def test_las_columnas_en_su_orden(self, conn):
        _sembrar_contratos(conn, [_contrato(0, adjudicatario_raw="ZORZALERA, S.L.",
                                            nif_adjudicatario="B84840685")])
        conn.commit()
        (fila,) = _buscar(conn, "zorzalera")
        assert list(fila) == [
            "clave", "nif", "nombre", "grafias_coincidentes", "adjudicaciones",
            "con_ficha", "documento_id", "lote",
        ]
        assert fila == {
            "clave": "nif:B84840685", "nif": "B84840685", "nombre": "ZORZALERA, S.L.",
            "grafias_coincidentes": 1, "adjudicaciones": 1, "con_ficha": True,
            "documento_id": None, "lote": None,
        }


class TestUnNifEsUnaFila:
    # P3b-C1. Mutación: agrupar por `nif_adjudicatario` crudo -> dos filas.
    def test_minusculas_y_mayusculas_son_el_mismo_nif(self, conn):
        _sembrar_contratos(conn, [
            _contrato(0, adjudicatario_raw="ZORZALERA, S.L.", nif_adjudicatario="B84840685"),
            _contrato(1, adjudicatario_raw="Zorzalera SL", nif_adjudicatario="b84840685"),
        ])
        conn.commit()
        (fila,) = _buscar(conn, "zorzalera")
        assert (fila["clave"], fila["nif"]) == ("nif:B84840685", "B84840685")
        assert (fila["grafias_coincidentes"], fila["adjudicaciones"]) == (2, 2)


class TestLoEnmascaradoNoSeAgrupa:
    # P3b-C2. Mutación: agrupar las enmascaradas por `(nombre, nif)` -> una fila.
    def test_misma_mascara_y_mismo_nombre_son_dos_filas(self, conn):
        _sembrar_contratos(conn, [
            _contrato(0, adjudicatario_raw="Alcornoque Garcia", nif_adjudicatario="****0891*"),
            _contrato(1, adjudicatario_raw="Alcornoque Garcia", nif_adjudicatario="****0891*",
                      lote="2"),
        ])
        conn.commit()
        filas = _buscar(conn, "alcornoque")
        assert [(f["documento_id"], f["lote"]) for f in filas] == [
            ("BOE-B-2025-93000", None), ("BOE-B-2025-93001", "2"),
        ]
        for f in filas:
            assert (f["clave"], f["con_ficha"], f["nif"]) == (None, False, "****0891*")
            assert (f["grafias_coincidentes"], f["adjudicaciones"]) == (1, 1)
            assert f["nombre"] == "Alcornoque Garcia"

    def test_sin_nif_es_una_fila_sin_ficha(self, conn):
        _sembrar_contratos(conn, [
            _contrato(0, adjudicatario_raw="Alcornoque Perez", nif_adjudicatario=None),
        ])
        conn.commit()
        (fila,) = _buscar(conn, "alcornoque")
        assert (fila["clave"], fila["nif"], fila["con_ficha"]) == (None, None, False)
        assert fila["documento_id"] == "BOE-B-2025-93000"

    def test_las_de_nif_completo_van_antes_a_igual_cuenta(self, conn):
        _sembrar_contratos(conn, [
            _contrato(0, adjudicatario_raw="Alcornoque Garcia", nif_adjudicatario="****0891*"),
            _contrato(1, adjudicatario_raw="ALCORNOQUE, S.A.", nif_adjudicatario="A08435356"),
        ])
        conn.commit()
        assert [f["con_ficha"] for f in _buscar(conn, "alcornoque")] == [True, False]


class TestSoloVigentes:
    # P3b-C3. Mutación: quitar `valid_to IS NULL` -> la enterrada aparece.
    def test_una_version_enterrada_no_casa(self, conn):
        _sembrar_contratos(conn, [
            _contrato(0, adjudicatario_raw="ZORZALERA, S.L.", nif_adjudicatario="B84840685"),
            _contrato(1, adjudicatario_raw="ZORZALERA ANTIGUA, S.L.",
                      nif_adjudicatario="A08435356"),
        ])
        conn.execute(
            "UPDATE contrato SET valid_to = now() WHERE documento_id = 'BOE-B-2025-93001'"
        )
        conn.commit()
        assert [f["clave"] for f in _buscar(conn, "zorzalera")] == ["nif:B84840685"]


class TestUsaElIndice:
    # P3b-C4. Mutación: quitar `normalizar_busqueda` de la expresión -> no hay
    # `Bitmap Index Scan` sobre `contrato_busqueda_idx`.
    def test_entra_por_contrato_busqueda_idx(self, conn):
        _sembrar_contratos(conn, [_contrato(0, adjudicatario_raw="ZORZALERA, S.L.")])
        conn.commit()
        assert "contrato_busqueda_idx" in _escaneos_de_indice(
            conn, "SELECT * FROM buscar_adjudicatarios('zorzalera')"
        )


class TestLaConsultaVacia:
    # P3b-C5. Mutación: casar con `ILIKE '%' || $1 || '%'` -> '' lo devuelve todo.
    @pytest.mark.parametrize("consulta", ["", "de la"])
    def test_cero_filas(self, conn, consulta):
        _sembrar_contratos(conn, [
            _contrato(0, adjudicatario_raw="SERVICIOS DE LA ZORZALERA, S.L."),
        ])
        conn.commit()
        assert _buscar(conn, consulta) == []


class TestElNombre:
    # P3b-C6. Mutación: elegir entre todas las grafías, o con `max` -> otro nombre.
    def test_la_grafia_que_casa_mas_veces_no_la_que_mas_se_ve(self, conn):
        _sembrar_contratos(conn, [
            _contrato(0, adjudicatario_raw="ACME ZORZALERA SL", nif_adjudicatario="B84840685"),
            _contrato(1, adjudicatario_raw="ACME SL", nif_adjudicatario="B84840685"),
            _contrato(2, adjudicatario_raw="ACME SL", nif_adjudicatario="B84840685"),
            _contrato(3, adjudicatario_raw="ACME SL", nif_adjudicatario="B84840685"),
        ])
        conn.commit()
        (fila,) = _buscar(conn, "zorzalera")
        assert fila["nombre"] == "ACME ZORZALERA SL"
        # Sólo cuentan las filas que casan: una grafía, una adjudicación.
        assert (fila["grafias_coincidentes"], fila["adjudicaciones"]) == (1, 1)

    def test_el_empate_va_al_menor_por_punto_de_codigo(self, conn):
        _sembrar_contratos(conn, [
            _contrato(0, adjudicatario_raw="ZORZALERA SL", nif_adjudicatario="B84840685"),
            _contrato(1, adjudicatario_raw="ZORZALERA SL", nif_adjudicatario="B84840685"),
            _contrato(2, adjudicatario_raw="ZORZALERA BETA SL", nif_adjudicatario="B84840685"),
            _contrato(3, adjudicatario_raw="ZORZALERA ALFA SL", nif_adjudicatario="B84840685"),
            _contrato(4, adjudicatario_raw="ZORZALERA ALFA SL", nif_adjudicatario="B84840685"),
        ])
        conn.commit()
        (fila,) = _buscar(conn, "zorzalera")
        assert fila["nombre"] == "ZORZALERA ALFA SL"
        assert (fila["grafias_coincidentes"], fila["adjudicaciones"]) == (3, 5)


class TestSinDinero:
    def test_ninguna_columna_lleva_el_importe(self, conn):
        _sembrar_contratos(conn, [
            _contrato(0, adjudicatario_raw="ZORZALERA, S.L.",
                      importe_adjudicacion=Decimal("4321.09")),
        ])
        conn.commit()
        (fila,) = _buscar(conn, "zorzalera")
        assert Decimal("4321.09") not in fila.values()


class TestLaFixturaDelBoe:
    # P3b-C14. Mutación: quitar la rama de las enmascaradas -> las filas
    # enmascaradas de la fixtura no se encuentran.
    @pytest.fixture
    def fixtura(self, conn):
        guardados = 0
        for ruta in sorted(glob.glob("tests/fixtures/boe/anuncios/*.xml")):
            identificador = ruta.split("/")[-1][:-4]
            texto = open(ruta, encoding="utf-8").read()
            try:
                salida = anuncios.parsear(texto, identificador)
            except anuncios.NoEsUnaFormalizacion:
                continue
            assert not isinstance(salida, ContratoEnCuarentena), identificador
            for contrato in salida:
                contratos.guardar_contrato(conn, contrato, source_url="https://www.boe.es/x")
                guardados += 1
        conn.commit()
        assert guardados == 30
        return conn

    def test_cada_contrato_se_encuentra_por_su_nombre(self, fixtura):
        with fixtura.cursor() as cur:
            cur.execute(
                "SELECT documento_id, lote, adjudicatario_raw, nif_adjudicatario"
                " FROM contrato WHERE valid_to IS NULL ORDER BY documento_id, lote"
            )
            guardadas = cur.fetchall()
        fixtura.rollback()
        enmascaradas = [g for g in guardadas if g[3] is None or "*" in g[3]]
        # La fixtura lleva enmascaradas, o el test no probaría la mitad de C14.
        assert enmascaradas, "la fixtura no trae ningún NIF enmascarado"

        for documento_id, lote, nombre, nif in guardadas:
            filas = _buscar(fixtura, nombre)
            if nif is None or "*" in nif:
                propias = [f for f in filas
                           if (f["documento_id"], f["lote"]) == (documento_id, lote)]
                assert len(propias) == 1, (documento_id, nombre)
                assert propias[0]["con_ficha"] is False and propias[0]["clave"] is None
            else:
                claves = {f["clave"] for f in filas}
                assert f"nif:{nif.upper()}" in claves, (documento_id, nombre)
```

Note for the implementer: `_escaneos_de_indice` is imported from `tests/db/test_busqueda.py`; it runs `SET LOCAL enable_seqscan = off` and returns the set of index names under `Bitmap Index Scan` nodes, then rolls back.

- [ ] **Step 3: Write the text-binding tests**

Create `tests/db/test_adjudicatarios_texto.py`:

```python
"""Ataduras de texto de `migraciones/0024_buscar_adjudicatarios.sql` (unidad
P3b). El índice `contrato_busqueda_idx` de `0018` sólo sirve a una consulta
cuya expresión es la suya carácter por carácter; se comprueba contra el
texto de `0018`, no contra una copia escrita aquí. Y `0024` sólo crea una
función: ni índice, ni tabla, ni escritura.
"""

import re

from tests.apoyo.migracion_texto import RAIZ, sin_comentarios

MIGRACION = RAIZ / "migraciones" / "0024_buscar_adjudicatarios.sql"
BUSQUEDA = RAIZ / "migraciones" / "0018_busqueda.sql"


def _sql() -> str:
    return sin_comentarios(MIGRACION.read_text(encoding="utf-8"))


def _expresion_del_indice() -> str:
    """La expresión de `contrato_busqueda_idx` tal y como la escribe `0018`."""
    sql = sin_comentarios(BUSQUEDA.read_text(encoding="utf-8"))
    sentencia = re.search(
        r"CREATE\s+INDEX\s+contrato_busqueda_idx\s+ON\s+contrato\s+USING\s+gin\s*\((.*?)\)\s*WHERE",
        sql, flags=re.DOTALL | re.IGNORECASE,
    )
    assert sentencia, "`0018` ya no define contrato_busqueda_idx como se esperaba"
    return re.sub(r"\s+", " ", sentencia.group(1)).strip()


def _cuerpo() -> str:
    encontrada = re.search(
        r"CREATE\s+FUNCTION\s+buscar_adjudicatarios\s*\(.*?\$\$(.*?)\$\$",
        _sql(), flags=re.DOTALL | re.IGNORECASE,
    )
    assert encontrada, "`0024` no define buscar_adjudicatarios"
    return encontrada.group(1)


class TestLaFuncion:
    def test_la_columna_con_la_expresion_del_indice(self):
        # Sin la expresión idéntica el índice no sirve y sólo `EXPLAIN` lo diría.
        cuerpo = re.sub(r"\s+", " ", _cuerpo())
        expresion = _expresion_del_indice().replace(
            "adjudicatario_raw", "c.adjudicatario_raw"
        )
        assert expresion in cuerpo

    def test_la_consulta_pasa_por_el_normalizador(self):
        assert "plainto_tsquery('spanish', normalizar_busqueda($1))" in _cuerpo()

    def test_solo_vigentes(self):
        assert re.search(r"c\.valid_to\s+IS\s+NULL", _cuerpo(), re.IGNORECASE)

    def test_es_stable_y_sql(self):
        firma = re.search(
            r"CREATE\s+FUNCTION\s+buscar_adjudicatarios\s*\(.*?\)(.*?)\$\$",
            _sql(), flags=re.DOTALL | re.IGNORECASE,
        ).group(1)
        plana = re.sub(r"\s+", " ", firma.upper())
        assert "STABLE" in plana and "LANGUAGE SQL" in plana


class TestSoloUnaFuncion:
    def test_una_sola_sentencia_create_y_ninguna_escritura(self):
        sql = _sql().upper()
        assert len(re.findall(r"\bCREATE\b", sql)) == 1
        for palabra in ("INDEX", "TABLE", "VIEW", "EXTENSION", "UPDATE", "DELETE",
                        "INSERT", "TRUNCATE", "DROP", "ALTER"):
            assert not re.search(rf"\b{palabra}\b", sql), palabra

    def test_no_lee_el_importe(self):
        assert "importe" not in _cuerpo().lower()
```

- [ ] **Step 4: Run both new test files and see them fail**

Run: `uv run pytest tests/db/test_adjudicatarios.py tests/db/test_adjudicatarios_texto.py -q`
Expected: FAIL: `UndefinedFunction: function buscar_adjudicatarios(unknown) does not exist` in the db tests, and `FileNotFoundError` for `0024_buscar_adjudicatarios.sql` in the text tests.

- [ ] **Step 5: Write the migration**

Create `migraciones/0024_buscar_adjudicatarios.sql`:

```sql
-- 0024_buscar_adjudicatarios.sql -- el adjudicatario del BOE se busca por su
-- nombre: una función, `buscar_adjudicatarios(text)`, sobre el índice que
-- `0018` ya construyó y ninguna función usaba. Ni índice, ni tabla, ni una
-- fila escrita.
--
-- Diseño: `docs/superpowers/specs/2026-09-24-unidad-p3b-adjudicatarios-design.md`
-- (§1 medido, §2.1 la función, §5 criterios P3b-C1..C14).
--
-- ## (a) Lo que `0018` dejó dicho, y ya no es verdad
--
-- La cabecera de `0018`, §(f), dice que `contrato.adjudicatario_raw` "tiene
-- índice y ninguna función en v1". `0018` está aplicada y congelada en 5433
-- y su checksum cubre el fichero entero, comentarios incluidos: no se puede
-- corregir allí. Se corrige aquí: desde `0024` la función existe, y es ésta.
--
-- ## (b) La expresión es la del índice, carácter por carácter
--
-- `contrato_busqueda_idx` indexa `to_tsvector('spanish',
-- normalizar_busqueda(adjudicatario_raw))` sobre `valid_to IS NULL`. El
-- planificador sólo lo usa si la consulta repite esa expresión; una que
-- difiera en una llamada sigue devolviendo lo mismo, recorriendo la tabla
-- entera, y sólo un `EXPLAIN` lo diría
-- (`tests/db/test_adjudicatarios_texto.py` lo ata al texto de `0018`).
--
-- ## (c) Dos clases de fila
--
-- El adjudicatario no tiene dimensión: su única identidad es la cadena del
-- NIF, y la ficha (F1) cruza contratos por `upper(nif_adjudicatario)`
-- porque el parser del BOE no pasa el NIF a mayúsculas.
--
-- - **NIF completo** (no nulo y sin `*`): una fila por
--   `upper(nif_adjudicatario)`, con `clave = 'nif:' || upper(...)`, la
--   cuenta de grafías que casan, la de filas vigentes que casan, y como
--   `nombre` la grafía QUE CASA más frecuente (empate: la menor con
--   `COLLATE "C"`). El nombre es de presentación: no se guarda.
-- - **NIF enmascarado o ausente**: UNA FILA POR CONTRATO, sin agregar
--   nunca. Agruparlas por nombre y máscara juntaría contratos de anuncios
--   distintos bajo una persona física supuesta y los contaría: un perfil
--   por persona, que F1 (DF1-5) y la regla "never re-identify" de
--   `AGENTS.md` rechazan. Una máscara no se compara, no se cruza y no se
--   funde con ningún NIF completo ni con `entidad`. Llevan `clave` NULL,
--   `con_ficha` falso, y su `documento_id` y `lote` para que cada fila diga
--   de qué anuncio sale.
--
-- ## (d) Ni dinero ni ranking
--
-- No devuelve ningún importe: la búsqueda lleva a la ficha, no suma nada.
-- El orden es determinista y sin ranking (`0018` §(h)); una consulta vacía
-- o hecha de palabras vacías devuelve cero filas (`0018` §(g)).

CREATE FUNCTION buscar_adjudicatarios(texto text)
RETURNS TABLE (
  clave                text,
  nif                  text,
  nombre               text,
  grafias_coincidentes bigint,
  adjudicaciones       bigint,
  con_ficha            boolean,
  documento_id         text,
  lote                 text
)
LANGUAGE sql STABLE
AS $$
  WITH coincidentes AS (
    SELECT c.documento_id, c.lote, c.adjudicatario_raw, c.nif_adjudicatario,
           (c.nif_adjudicatario IS NOT NULL
            AND position('*' IN c.nif_adjudicatario) = 0) AS completo
    FROM contrato c
    WHERE c.valid_to IS NULL
      AND to_tsvector('spanish', normalizar_busqueda(c.adjudicatario_raw))
          @@ plainto_tsquery('spanish', normalizar_busqueda($1))
  ),
  por_grafia AS (
    SELECT upper(nif_adjudicatario) AS nif_mayusculas, adjudicatario_raw, count(*) AS veces
    FROM coincidentes
    WHERE completo
    GROUP BY 1, 2
  ),
  por_nif AS (
    SELECT nif_mayusculas,
           count(*) AS grafias,
           sum(veces)::bigint AS filas,
           (array_agg(adjudicatario_raw
                      ORDER BY veces DESC, adjudicatario_raw COLLATE "C"))[1] AS preferida
    FROM por_grafia
    GROUP BY nif_mayusculas
  )
  SELECT r.*
  FROM (
    SELECT 'nif:' || nif_mayusculas, nif_mayusculas, preferida, grafias, filas,
           true, NULL::text, NULL::text
    FROM por_nif
    UNION ALL
    SELECT NULL::text, nif_adjudicatario, adjudicatario_raw, 1::bigint, 1::bigint,
           false, documento_id, lote
    FROM coincidentes
    WHERE NOT completo
  ) AS r (clave, nif, nombre, grafias_coincidentes, adjudicaciones, con_ficha,
          documento_id, lote)
  ORDER BY r.adjudicaciones DESC, r.con_ficha DESC, r.clave, r.nombre COLLATE "C",
           r.nif, r.documento_id, r.lote
$$;
```

- [ ] **Step 6: Run the new tests and the three repaired ones**

Run: `uv run pytest tests/db/test_adjudicatarios.py tests/db/test_adjudicatarios_texto.py tests/db/test_busqueda.py tests/db/test_busqueda_texto.py tests/comandos/test_buscar.py::TestSoloLee tests/bdd/test_busqueda.py -q`
Expected: all PASS. If `TestUsaElIndice` fails because the plan shows a `Function Scan`, the function was not inlined: check it is `LANGUAGE sql STABLE`, not `STRICT`, not `SECURITY DEFINER`, and has one statement.

- [ ] **Step 7: Mutation checks (each must turn its test red; revert byte-identically after each)**

The migration is untracked until Step 8, so `git checkout` cannot restore it. Before the first mutation, `cp migraciones/0024_buscar_adjudicatarios.sql "$TMPDIR/0024.orig"`. For each mutation: apply it, confirm with `diff "$TMPDIR/0024.orig" migraciones/0024_buscar_adjudicatarios.sql` that it applied, run the named test and see it FAIL, then `cp "$TMPDIR/0024.orig" migraciones/0024_buscar_adjudicatarios.sql` and `cmp` the two (no output = byte-identical).

| mutation | test that must fail |
|---|---|
| C1: `SELECT upper(nif_adjudicatario) AS nif_mayusculas` → `SELECT nif_adjudicatario AS nif_mayusculas` | `TestUnNifEsUnaFila` |
| C2: replace the second `UNION ALL` branch with a `GROUP BY adjudicatario_raw, nif_adjudicatario` aggregate returning `count(*)` as `adjudicaciones`, `min(documento_id)`, `min(lote)` | `TestLoEnmascaradoNoSeAgrupa::test_misma_mascara_y_mismo_nombre_son_dos_filas` |
| C3: delete `WHERE c.valid_to IS NULL` and turn the next `AND` into `WHERE` | `TestSoloVigentes` |
| C4: in the `coincidentes` CTE, `normalizar_busqueda(c.adjudicatario_raw)` → `upper(c.adjudicatario_raw)` | `TestUsaElIndice`, `TestLaFuncion::test_la_columna_con_la_expresion_del_indice` |
| C5: replace the `to_tsvector(...) @@ plainto_tsquery(...)` predicate with `c.adjudicatario_raw ILIKE '%' || $1 || '%'` | `TestLaConsultaVacia` |
| C6a: `ORDER BY veces DESC, adjudicatario_raw COLLATE "C"` → `ORDER BY adjudicatario_raw COLLATE "C" DESC` | `TestElNombre::test_el_empate_va_al_menor_por_punto_de_codigo` |
| C6b: make `por_grafia` read `FROM contrato WHERE valid_to IS NULL AND nif_adjudicatario IS NOT NULL AND position('*' IN nif_adjudicatario) = 0` instead of `FROM coincidentes WHERE completo` (all spellings, not matching ones) | `TestElNombre::test_la_grafia_que_casa_mas_veces_no_la_que_mas_se_ve` |
| C14: delete the `UNION ALL` and its masked branch (the second `SELECT … FROM coincidentes WHERE NOT completo`) | `TestLaFixturaDelBoe` (the fixture's masked rows are no longer found) |

Also mutate the text test's premise once: in the migration, `plainto_tsquery('spanish', normalizar_busqueda($1))` → `plainto_tsquery('spanish', $1)`; `TestLaFuncion::test_la_consulta_pasa_por_el_normalizador` must fail.

- [ ] **Step 8: Commit**

```bash
git add migraciones/0024_buscar_adjudicatarios.sql tests/db/test_adjudicatarios.py tests/db/test_adjudicatarios_texto.py tests/db/test_busqueda.py tests/comandos/test_buscar.py tests/bdd/test_busqueda.py
git -c user.name=AndresRubio -c user.email=2109109+AndresRubio@users.noreply.github.com commit -m "P3b, tarea 1: \`0024\` crea \`buscar_adjudicatarios\` sobre el índice que \`0018\` dejó sin función: un NIF completo es una fila por \`upper(nif)\` con su grafía que casa más frecuente, lo enmascarado es una fila por contrato y nunca se agrupa, sólo vigentes, sin dinero; las tres bases \"sin \`0018\`\" dejan fuera también \`0024\`

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 2: `buscar` — the fifth corpus

**Files:**
- Modify: `src/boe_agent/db/lectura.py` (after `CONSULTA_FUNCIONES_AUSENTES`)
- Modify: `src/boe_agent/comandos/buscar.py`
- Modify: `tests/comandos/test_buscar.py`
- Modify: `tests/db/test_lectura.py` (it exists; append a class)

**Interfaces:**
- Consumes: SQL `buscar_adjudicatarios(text)` from Task 1 (8 columns, in that order).
- Produces: `boe_agent.db.lectura.MIGRACION_DE_FUNCION: dict[str, str]` mapping each search function's regprocedure text to its migration number (`"buscar_entidades(text)": "0018"`, …, `"buscar_adjudicatarios(text)": "0024"`), and `boe_agent.db.lectura.nombrar_ausentes(filas: Sequence[tuple]) -> str` returning e.g. `"buscar_adjudicatarios(text) (migración 0024)"`, entries joined with `", "`. Used by Task 3.

- [ ] **Step 1: Write the failing tests**

Append to `tests/db/test_lectura.py` (it has no `pytestmark = db` requirement for this class, because the helper is pure; put the class at the end of the file and give it no fixtures):

```python
class TestNombrarAusentes:
    def test_cada_funcion_con_su_migracion_en_el_orden_recibido(self):
        from boe_agent.db.lectura import nombrar_ausentes

        assert nombrar_ausentes([("buscar_adjudicatarios(text)",), ("buscar_entidades(text)",)]) == (
            "buscar_adjudicatarios(text) (migración 0024),"
            " buscar_entidades(text) (migración 0018)"
        )

    def test_las_cinco_funciones_de_busqueda_tienen_migracion(self):
        from boe_agent.db.lectura import MIGRACION_DE_FUNCION

        assert MIGRACION_DE_FUNCION == {
            "buscar_entidades(text)": "0018",
            "buscar_convocantes(text)": "0018",
            "buscar_organos(text)": "0018",
            "buscar_convocatorias(text)": "0018",
            "buscar_adjudicatarios(text)": "0024",
        }
```

(If `tests/db/test_lectura.py` has a module-level `pytestmark = pytest.mark.db`, these two tests still run under it; they just don't use a connection. That is fine.)

In `tests/comandos/test_buscar.py`:

1. Change the module docstring's "las cuatro cuentas" to "las cinco cuentas", and add a bullet to "De dónde sale cada población": `- **Adjudicatarios del BOE**: filas de `contrato` con `_sembrar_contratos`, por INSERT directo; ninguna se proyecta, porque `buscar_adjudicatarios` lee `contrato` tal cual.`
2. Replace the constants:

```python
CORPUS = ("entidades", "convocantes", "órganos", "convocatorias", "adjudicatarios")
```

and add to `FUNCION`: `"adjudicatarios": "buscar_adjudicatarios",`.

3. In `test_el_resumen_de_creu_roja`, the expected first line becomes:

```python
        assert lineas[0] == (
            f'"CREU ROJA": 1 entidades · 0 convocantes · 0 órganos'
            f" · {convocatorias} convocatorias · 0 adjudicatarios"
        )
```

and add `assert _cuenta(cruz_roja, "adjudicatarios", "CREU ROJA") == 0` next to the other two zero assertions.

4. In `test_un_corpus_vacio_dice_ninguna_y_nada_mas`, the expected list gains a last element `"adjudicatarios: (ninguna)"`.

5. In `test_las_filas_de_convocantes_organos_y_convocatorias`, the expected summary becomes `'"alcornoque": 0 entidades · 1 convocantes · 1 órganos · 1 convocatorias · 0 adjudicatarios'`.

6. Add to `TestElInforme`:

```python
    def test_las_tres_formas_de_fila_de_adjudicatarios(self, conn, monkeypatch, capsys):
        # P3b-C7. Sintético: un NIF completo con dos grafías, un enmascarado
        # con lote y uno sin NIF; los tres dicen `ALCORNOCAL`.
        _sembrar_contratos(conn, [
            {"documento_id": "BOE-B-2025-94000", "fila_hash": f"{94_000:064x}",
             "adjudicatario_raw": "ALCORNOCAL, S.L.", "nif_adjudicatario": "B84840685"},
            {"documento_id": "BOE-B-2025-94001", "fila_hash": f"{94_001:064x}",
             "adjudicatario_raw": "Alcornocal SL", "nif_adjudicatario": "b84840685"},
            {"documento_id": "BOE-B-2025-94002", "fila_hash": f"{94_002:064x}",
             "adjudicatario_raw": "Alcornocal Garcia", "nif_adjudicatario": "****0891*",
             "lote": "2"},
            {"documento_id": "BOE-B-2025-94003", "fila_hash": f"{94_003:064x}",
             "adjudicatario_raw": "Alcornocal Perez", "nif_adjudicatario": None},
        ])
        conn.commit()

        lineas = _ejecutar(monkeypatch, capsys, "alcornocal")

        assert lineas[0].endswith(" · 3 adjudicatarios")
        assert _seccion(lineas, "adjudicatarios") == [
            "adjudicatarios:",
            "  nif:B84840685  ALCORNOCAL, S.L.  (2/2)",
            "  —  Alcornocal Garcia  ****0891*  BOE-B-2025-94002 lote 2  sin ficha: NIF enmascarado",
            "  —  Alcornocal Perez  BOE-B-2025-94003  sin ficha: sin NIF",
        ]

    def test_veinticinco_enmascarados_imprimen_veinte_y_cuentan_veinticinco(
        self, conn, monkeypatch, capsys
    ):
        # P3b-C7, el tope. Mutación: contar después de cortar -> "20 adjudicatarios".
        _sembrar_contratos(conn, [
            {"documento_id": f"BOE-B-2025-{95_000 + i}", "fila_hash": f"{95_000 + i:064x}",
             "adjudicatario_raw": "Alcornocal Garcia", "nif_adjudicatario": "****0891*"}
            for i in range(25)
        ])
        conn.commit()

        lineas = _ejecutar(monkeypatch, capsys, "alcornocal")

        assert lineas[0].endswith(" · 25 adjudicatarios")
        assert len(_seccion(lineas, "adjudicatarios")) == 1 + MAXIMO_FILAS_ESPERADO
```

(`ALCORNOCAL, S.L.` and `Alcornocal SL` tie at one row each; the name goes to the smaller by code point, `ALCORNOCAL, S.L.`; uppercase sorts before lowercase in `"C"`.)

7. Add to `TestSoloLee`:

```python
    def test_sobre_una_base_sin_0024_sale_con_2_y_nombra_0024(
        self, conexion_bd, monkeypatch, tmp_path, capsys
    ):
        # P3b-C8, la mitad de `buscar`. Mutación: dejar la función fuera de
        # `FUNCIONES_EXIGIDAS` -> `UndefinedFunction` en vez de salida 2.
        hasta_0023 = tmp_path / "migraciones"
        hasta_0023.mkdir()
        for fichero in Path(DIRECTORIO_POR_DEFECTO).glob("*.sql"):
            if fichero.name[:4] < "0024":
                shutil.copy(fichero, hasta_0023 / fichero.name)
        aplicar(conexion_bd, hasta_0023)
        conexion_bd.commit()
        monkeypatch.setattr(buscar, "conectar", lambda: ConexionQueNoSeCierra(conexion_bd))
        monkeypatch.setattr("sys.argv", ["buscar", "CREU ROJA"])

        with pytest.raises(SystemExit) as info:
            buscar._main()

        assert info.value.code == 2
        error = capsys.readouterr().err
        assert "buscar_adjudicatarios(text) (migración 0024)" in error
        assert "buscar_entidades" not in error
        assert _uno(
            conexion_bd, "SELECT to_regprocedure('buscar_adjudicatarios(text)') IS NULL"
        )[0] is True
```

8. In `test_sobre_una_base_sin_0018_sale_con_2_nombra_la_funcion_y_no_crea_nada`, keep `assert "buscar_entidades" in capsys.readouterr().err`; it still holds (the message now reads `buscar_entidades(text) (migración 0018), …`).

- [ ] **Step 2: Run them and see them fail**

Run: `uv run pytest tests/comandos/test_buscar.py tests/db/test_lectura.py -q`
Expected: FAIL: `ImportError: cannot import name 'nombrar_ausentes'`; summary lines without `adjudicatarios`; `KeyError: 'adjudicatarios'` in `_seccion`.

- [ ] **Step 3: Implement the helper in `db/lectura.py`**

Below `CONSULTA_FUNCIONES_AUSENTES`, add:

```python
#: De qué migración sale cada función de búsqueda, para que el mensaje de
#: un esquema a medias diga qué falta aplicar y no sólo qué falta. Una sola
#: definición para `comandos/buscar.py` y `db/ficha.py`, como la consulta
#: de arriba.
MIGRACION_DE_FUNCION = {
    "buscar_entidades(text)": "0018",
    "buscar_convocantes(text)": "0018",
    "buscar_organos(text)": "0018",
    "buscar_convocatorias(text)": "0018",
    "buscar_adjudicatarios(text)": "0024",
}


def nombrar_ausentes(filas: Sequence[tuple]) -> str:
    """Las filas de `CONSULTA_FUNCIONES_AUSENTES`, en su orden, como
    `"<función> (migración NNNN)"` separadas por comas. No toca la base.

    Por qué la migración va con cada función: desde `0024` una base puede
    tener unas funciones de búsqueda y no otras, y "migración 0018" dicho
    de todas a la vez mandaría a aplicar lo que ya está."""
    return ", ".join(f"{fila[0]} (migración {MIGRACION_DE_FUNCION[fila[0]]})" for fila in filas)
```

(`Sequence` is already imported in `lectura.py` from `collections.abc`; confirm, and add it if not.)

- [ ] **Step 4: Implement the fifth corpus in `comandos/buscar.py`**

1. Module docstring: "busca un texto en los cuatro corpus de P3" → "busca un texto en los cinco corpus de P3 y P3b"; the invariant's summary becomes `"<texto>": N entidades · N convocantes · N órganos · N convocatorias · N adjudicatarios`; "Lo que casa lo deciden las cuatro funciones `buscar_*` de `0018`" → "las cinco funciones `buscar_*` (cuatro de `0018`, una de `0024`)"; the `Spec:` line gains `; P3b: docs/superpowers/specs/2026-09-24-unidad-p3b-adjudicatarios-design.md §2.2`.
2. `TABLAS_EXIGIDAS`: replace its comment's last sentence ("`contrato` no está: sólo lo indexa `0018`, ninguna `buscar_*` lo lee.") with "`contrato` la lee `buscar_adjudicatarios` (`0024`)." and append `"contrato",` to the tuple.
3. `FUNCIONES_EXIGIDAS`: append `"buscar_adjudicatarios(text)",`; its comment's "Las funciones de `0018`" → "Las funciones de `0018` y `0024`".
4. `CORPUS`: append `("adjudicatarios", "SELECT * FROM buscar_adjudicatarios(%s)"),`.
5. Add after `_fila_convocatoria`:

```python
def _fila_adjudicatario(fila) -> str:
    """Un NIF completo, como una entidad: clave, nombre y
    `(grafías/adjudicaciones)`. Una fila sin NIF completo es un contrato:
    sin clave (`—`), su NIF tal y como se publicó si lo hay, su anuncio y
    por qué no tiene ficha."""
    clave, nif, nombre, grafias, adjudicaciones, con_ficha, documento_id, lote = fila
    if con_ficha:
        return f"  {clave}  {nombre}  ({grafias}/{adjudicaciones})"
    anuncio = documento_id if lote is None else f"{documento_id} lote {lote}"
    if nif is None:
        return f"  —  {nombre}  {anuncio}  sin ficha: sin NIF"
    return f"  —  {nombre}  {nif}  {anuncio}  sin ficha: NIF enmascarado"
```

6. `FORMATO`: add `"adjudicatarios": _fila_adjudicatario,`.
7. In `_main`, import `nombrar_ausentes` (`from boe_agent.db.lectura import CONSULTA_FUNCIONES_AUSENTES, leer, nombrar_ausentes`) and replace

```python
            nombres = ", ".join(fila[0] for fila in ausentes)
            raise EsquemaIncompleto(
                f"faltan las funciones de búsqueda: {nombres} (migración 0018)"
            )
```

with

```python
            raise EsquemaIncompleto(
                f"faltan las funciones de búsqueda: {nombrar_ausentes(ausentes)}"
            )
```

and in `_main`'s docstring "las funciones de `0018` una consulta a `to_regprocedure`" → "las funciones de `0018` y `0024` una consulta a `to_regprocedure`".

- [ ] **Step 5: Run the tests**

Run: `uv run pytest tests/comandos/test_buscar.py tests/db/test_lectura.py tests/bdd/test_busqueda.py -q`
Expected: PASS. If `tests/bdd/test_busqueda.py` asserts a four-count summary line, update its expected line the same way as item 3 of Step 1 (append ` · 0 adjudicatarios`, or the true count if its seeds contain matching `contrato` rows; compute it, do not guess).

- [ ] **Step 6: Mutation checks**

| mutation | test that must fail |
|---|---|
| C7: in `_informar`, count after the cap: `len(resultados[c][:MAXIMO_FILAS])` | `test_veinticinco_enmascarados_imprimen_veinte_y_cuentan_veinticinco` |
| C7: swap the two `sin ficha:` suffixes in `_fila_adjudicatario` | `test_las_tres_formas_de_fila_de_adjudicatarios` |
| C8: remove `"buscar_adjudicatarios(text)",` from `FUNCIONES_EXIGIDAS` | `test_sobre_una_base_sin_0024_sale_con_2_y_nombra_0024` (it raises `UndefinedFunction` instead of exit 2) |
| `nombrar_ausentes`: hard-code `(migración 0018)` again | `test_sobre_una_base_sin_0024_sale_con_2_y_nombra_0024` and `TestNombrarAusentes` |

Revert each with `git checkout -- <file>` and confirm `git diff` is empty for that file.

- [ ] **Step 7: Commit**

```bash
git add src/boe_agent/db/lectura.py src/boe_agent/comandos/buscar.py tests/comandos/test_buscar.py tests/db/test_lectura.py tests/bdd/test_busqueda.py
git -c user.name=AndresRubio -c user.email=2109109+AndresRubio@users.noreply.github.com commit -m "P3b, tarea 2: \`buscar\` tiene un quinto corpus, los adjudicatarios del BOE, el último de la línea de resumen con su cuenta verdadera; un NIF completo sale como una entidad y lo enmascarado o sin NIF como su anuncio con \"sin ficha\"; una base sin \`0024\` sale con 2 diciendo qué migración falta, que ahora se nombra por función

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

(Drop `tests/bdd/test_busqueda.py` from `git add` if Step 5 did not change it.)

---

### Task 3: `ficha` — a name across both ledgers

**Files:**
- Modify: `src/boe_agent/db/ficha.py` (`FUNCIONES_EXIGIDAS`, the three result dataclasses, `resolver`, a new `_fundir`)
- Modify: `src/boe_agent/comandos/ficha.py` (`NOTA_SIN_COINCIDENCIAS` removed, `_candidatas`, `informar`, `_main`)
- Modify: `tests/db/test_ficha.py`, `tests/comandos/test_ficha.py`, `tests/bdd/test_ficha.py`

**Interfaces:**
- Consumes: `buscar_adjudicatarios(text)` (Task 1); `lectura.nombrar_ausentes` (Task 2).
- Produces:
  - `ficha.Unica(clave: str, sin_ficha: int = 0)`, `ficha.Candidatas(filas: tuple[tuple, ...], total: int, sin_ficha: int = 0)`, `ficha.Ninguna(sin_ficha: int = 0)`: defaults keep F1's `Unica("nif:X")` and `Ninguna()` equal to what they were.
  - `Candidatas.filas`: tuples `(clave, nombre, grafias_concesiones, veces_concesiones, grafias_contratos, adjudicaciones)`; a ledger with no hit has `None` in both of its positions.
  - `comandos.ficha.informar(f: Ficha, *, aviso_sin_ficha: str | None = None) -> None`.
  - `comandos.ficha.linea_sin_ficha(texto: str, n: int) -> str`.

- [ ] **Step 1: Write the failing db tests**

In `tests/db/test_ficha.py`:

1. Add to the module docstring: `Criterios P3b-C8 (la mitad de la ficha), C9, C10, C11 y C12 (los datos) del diseño de P3b (`docs/superpowers/specs/2026-09-24-unidad-p3b-adjudicatarios-design.md` §2.3, §5) en `TestPorNombreEnLosDosLibros`.`
2. `test_cero_una_y_varias` stays. `test_varias_nunca_elige` stays; add after its last assert: `assert all(len(fila) == 6 for fila in r.filas)`.
3. Append:

```python
class TestPorNombreEnLosDosLibros:
    def test_solo_contratos_se_encuentra_por_su_nombre(self, sembrada):
        # P3b-C9. `SOLO BOE, S.A.U` sólo está en `contrato`. Mutación: el
        # resolver sin `buscar_adjudicatarios` -> `Ninguna`.
        assert ficha.resolver(sembrada, Texto("solo boe")) == ficha.Unica(f"nif:{NIF_SOLO_BOE}")

    def test_el_mismo_nif_en_los_dos_libros_es_una_clave(self, sembrada):
        # P3b-C10. `EMPRESA DE PRUEBA` casa con la entidad de `NIF_AMBOS` y con
        # sus dos contratos (uno con el NIF en minúsculas). Mutación: no
        # fundir por `clave` -> `Candidatas` con la misma clave dos veces.
        assert ficha.resolver(sembrada, Texto("empresa de prueba")) == ficha.Unica(
            f"nif:{NIF_AMBOS}"
        )

    def test_una_entidad_y_otro_adjudicatario_son_dos_candidatas(self, conn):
        # P3b-C11. A sólo en concesiones, B sólo en contratos, los dos
        # `ALCORNOQUE`. Mutaciones: elegir la primera -> `Unica`; ordenar por
        # la suma de las cuentas -> B primero (3 adjudicaciones > 1 vez).
        _sembrar_concesiones(conn, [
            _concesion(0, nif_beneficiario=NIF_OTRA, id_persona=4001,
                       beneficiario_raw=f"{NIF_OTRA} FUNDACION ALCORNOQUE"),
        ])
        _sembrar_contratos(conn, [
            _contrato(10 + i, nif_adjudicatario=NIF_SOLO_BOE,
                      adjudicatario_raw="ALCORNOQUE OBRAS, S.A.")
            for i in range(3)
        ])
        entidades.proyectar_entidades(conn)
        conn.commit()
        r = ficha.resolver(conn, Texto("alcornoque"))
        assert isinstance(r, ficha.Candidatas) and r.total == 2
        assert r.filas == (
            (f"nif:{NIF_OTRA}", f"{NIF_OTRA} FUNDACION ALCORNOQUE", 1, 1, None, None),
            (f"nif:{NIF_SOLO_BOE}", "ALCORNOQUE OBRAS, S.A.", None, None, 1, 3),
        )

    def test_la_clave_en_los_dos_libros_lleva_las_dos_cuentas_por_separado(self, conn):
        # P3b-C10/C11: la fila fundida no suma: guarda cada libro en su sitio.
        _sembrar_concesiones(conn, [
            _concesion(0, nif_beneficiario=NIF_AMBOS, id_persona=4101,
                       beneficiario_raw=f"{NIF_AMBOS} ALCORNOQUE SA"),
            _concesion(1, nif_beneficiario=NIF_OTRA, id_persona=4102,
                       beneficiario_raw=f"{NIF_OTRA} ALCORNOQUE DOS"),
        ])
        _sembrar_contratos(conn, [
            _contrato(20, nif_adjudicatario=NIF_AMBOS, adjudicatario_raw="ALCORNOQUE, S.A."),
            _contrato(21, nif_adjudicatario=NIF_AMBOS, adjudicatario_raw="ALCORNOQUE, S.A."),
        ])
        entidades.proyectar_entidades(conn)
        conn.commit()
        r = ficha.resolver(conn, Texto("alcornoque"))
        fundida = next(f for f in r.filas if f[0] == f"nif:{NIF_AMBOS}")
        assert fundida[2:] == (1, 1, 1, 2)

    def test_lo_enmascarado_no_es_candidata_pero_se_cuenta(self, conn):
        # P3b-C12 (los datos). Mutación: contar como candidatas las filas sin
        # ficha -> `Candidatas`; no contarlas -> `sin_ficha == 0`.
        _sembrar_contratos(conn, [
            _contrato(30, nif_adjudicatario="****0891*", adjudicatario_raw="Alcornoque Garcia"),
            _contrato(31, nif_adjudicatario=None, adjudicatario_raw="Alcornoque Perez"),
        ])
        conn.commit()
        assert ficha.resolver(conn, Texto("alcornoque")) == ficha.Ninguna(sin_ficha=2)

        _sembrar_contratos(conn, [
            _contrato(32, nif_adjudicatario=NIF_SOLO_BOE, adjudicatario_raw="ALCORNOQUE, S.A."),
        ])
        conn.commit()
        assert ficha.resolver(conn, Texto("alcornoque")) == ficha.Unica(
            f"nif:{NIF_SOLO_BOE}", sin_ficha=2
        )

    def test_un_nif_sigue_sin_consultar(self):
        assert ficha.resolver(None, Nif(NIF_SOLO_BOE)) == ficha.Unica(f"nif:{NIF_SOLO_BOE}")
```

- [ ] **Step 2: Write the failing command tests**

In `tests/comandos/test_ficha.py`:

1. Docstring: add `Criterios P3b-C8, C9, C11 y C12 (lo impreso) del diseño de P3b en `TestPorNombre` y `TestEsquemaIncompleto`.`
2. Add `from tests.db.test_ficha import _contrato` to the existing import from `tests.db.test_ficha` (keep `conn, sembrada` and the `noqa`), and `_sembrar_contratos` to the import from `tests.db.test_vistas`.
3. `TestCandidatas.test_ninguna_sale_con_1_y_dice_por_que` becomes:

```python
    def test_ninguna_sale_con_1_y_dice_por_que(self, sembrada, monkeypatch, capsys):
        codigo, salida, _ = _ejecutar(monkeypatch, capsys, sembrada, "zorzalera")
        assert codigo == 1
        assert salida == ['"zorzalera": ninguna entidad ni adjudicatario coincide']
```

4. In `test_varias_sale_con_1_con_veinte_y_la_cuenta`, the first-line assertion becomes `assert salida[0] == '"zorzalera": 25 claves coinciden; la ficha necesita una.'`.
5. Add to `TestEsquemaIncompleto`:

```python
    def test_sin_0024_un_texto_sale_con_2_y_un_nif_sale_con_0(
        self, conexion_bd, monkeypatch, capsys, tmp_path
    ):
        # P3b-C8, la mitad de la ficha. Mutación: dejar la función fuera de
        # `FUNCIONES_EXIGIDAS` -> `UndefinedFunction` en vez de salida 2.
        hasta_0023 = tmp_path / "migraciones"
        hasta_0023.mkdir()
        for fichero in Path(DIRECTORIO_POR_DEFECTO).glob("*.sql"):
            if fichero.name[:4] < "0024":
                shutil.copy(fichero, hasta_0023 / fichero.name)
        aplicar(conexion_bd, hasta_0023)
        _sembrar_contratos(conexion_bd, [_contrato(40, nif_adjudicatario=NIF_SOLO_BOE)])
        conexion_bd.commit()

        codigo, _, error = _ejecutar(monkeypatch, capsys, conexion_bd, "suministros")
        assert codigo == 2
        assert "buscar_adjudicatarios(text) (migración 0024)" in error

        codigo, salida, _ = _ejecutar(monkeypatch, capsys, conexion_bd, NIF_SOLO_BOE)
        assert codigo == 0 and salida[0] == f"# nif:{NIF_SOLO_BOE}  (sin fila en entidad)"
```

6. Append:

```python
class TestPorNombre:
    def test_solo_contratos_por_nombre_imprime_su_ficha(self, sembrada, monkeypatch, capsys):
        # P3b-C9.
        codigo, salida, _ = _ejecutar(monkeypatch, capsys, sembrada, "solo boe")
        assert codigo == 0
        assert salida[0] == f"# nif:{NIF_SOLO_BOE}  (sin fila en entidad)"
        assert "## contratos: nif_adjudicatario = " + NIF_SOLO_BOE in "\n".join(salida)

    def test_las_candidatas_dicen_cada_libro_por_separado(self, conn, monkeypatch, capsys):
        # P3b-C11, lo impreso. Mutación: ordenar por la suma -> el contrato
        # primero; una línea con "4" (1 + 3) sería la suma.
        _sembrar_concesiones(conn, [
            _concesion(0, nif_beneficiario="B12345674", id_persona=4201,
                       beneficiario_raw="B12345674 FUNDACION ALCORNOQUE"),
        ])
        _sembrar_contratos(conn, [
            _contrato(50 + i, nif_adjudicatario=NIF_SOLO_BOE,
                      adjudicatario_raw="ALCORNOQUE OBRAS, S.A.")
            for i in range(3)
        ])
        entidades.proyectar_entidades(conn)
        conn.commit()
        codigo, salida, _ = _ejecutar(monkeypatch, capsys, conn, "alcornoque")
        assert codigo == 1
        assert salida == [
            '"alcornoque": 2 claves coinciden; la ficha necesita una.',
            "   nif:B12345674 · B12345674 FUNDACION ALCORNOQUE"
            " · concesiones 1 grafías, 1 veces",
            f"   nif:{NIF_SOLO_BOE} · ALCORNOQUE OBRAS, S.A. · contratos 1 grafías, 3 adjudicaciones",
            "repite con el NIF: python -m boe_agent.comandos.ficha <NIF>",
        ]

    def test_solo_enmascarado_sale_con_1_y_lo_dice(self, conn, monkeypatch, capsys):
        # P3b-C12. Mutación: no imprimir la línea -> falta.
        _sembrar_contratos(conn, [
            _contrato(60, nif_adjudicatario="****0891*", adjudicatario_raw="Alcornoque Garcia"),
        ])
        conn.commit()
        codigo, salida, _ = _ejecutar(monkeypatch, capsys, conn, "alcornoque")
        assert codigo == 1
        assert salida == [
            '"alcornoque": ninguna entidad ni adjudicatario coincide',
            comando.linea_sin_ficha("alcornoque", 1),
        ]
        assert salida[1] == (
            "además casan 1 adjudicaciones del BOE con NIF enmascarado o ausente;"
            ' sin ficha (python -m boe_agent.comandos.buscar "alcornoque")'
        )

    def test_una_ficha_con_un_enmascarado_de_mas_lo_dice_tras_la_cabecera(
        self, sembrada, monkeypatch, capsys
    ):
        # P3b-C12. Mutación: imprimir la línea tras el AVISO -> no es la segunda.
        _sembrar_contratos(sembrada, [
            _contrato(61, nif_adjudicatario="****0891*", adjudicatario_raw="Solo Boe Garcia"),
        ])
        sembrada.commit()
        codigo, salida, _ = _ejecutar(monkeypatch, capsys, sembrada, "solo boe")
        assert codigo == 0
        assert salida[0] == f"# nif:{NIF_SOLO_BOE}  (sin fila en entidad)"
        assert salida[1] == comando.linea_sin_ficha("solo boe", 1)
```

In `tests/bdd/test_ficha.py`, `_entonces_candidatas`: `'"zorzalera": 3 entidades coinciden'` → `'"zorzalera": 3 claves coinciden'`.

- [ ] **Step 3: Run them and see them fail**

Run: `uv run pytest tests/db/test_ficha.py tests/comandos/test_ficha.py tests/bdd/test_ficha.py -q`
Expected: FAIL: `TypeError` on `Ninguna(sin_ficha=2)` / `Unica(..., sin_ficha=2)`, `AttributeError: linea_sin_ficha`, `Ninguna` for `"solo boe"`, old wording.

- [ ] **Step 4: Implement `db/ficha.py`**

1. Docstring: add an invariant bullet: `- Un texto se busca en los dos libros (`buscar_entidades` y `buscar_adjudicatarios`, P3b) y las coincidencias se funden por `clave`; una coincidencia sin NIF completo nunca es candidata, pero se cuenta en `sin_ficha`. Las cuentas de los dos libros van en columnas separadas y nunca se suman, tampoco para ordenar.` and a second `Spec:` line for P3b §2.3.
2. Imports: `from boe_agent.db.lectura import CONSULTA_FUNCIONES_AUSENTES, leer, leer_varias, nombrar_ausentes`.
3. `FUNCIONES_EXIGIDAS = ("buscar_entidades(text)", "buscar_adjudicatarios(text)")`.
4. The three result dataclasses:

```python
@dataclass(frozen=True)
class Unica:
    """Lo pedido es una sola clave (`nif:X` o `idp:N`). `sin_ficha` cuenta
    los contratos que también casaron sin NIF completo (P3b)."""

    clave: str
    sin_ficha: int = 0


@dataclass(frozen=True)
class Candidatas:
    """Lo pedido coincide con varias claves: las primeras
    `MAXIMO_CANDIDATAS` y `total`, la cuenta verdadera. Cada fila es
    `(clave, nombre, grafias_concesiones, veces_concesiones,
    grafias_contratos, adjudicaciones)`, con `None` en el par del libro en
    el que no casó."""

    filas: tuple[tuple, ...]
    total: int
    sin_ficha: int = 0


@dataclass(frozen=True)
class Ninguna:
    """Lo pedido no coincide con ninguna clave; `sin_ficha` cuenta los
    contratos que casaron sin NIF completo."""

    sin_ficha: int = 0
```

5. Add above `resolver`:

```python
def _fundir(
    en_concesiones: Sequence[tuple], en_contratos: Sequence[tuple]
) -> tuple[list[tuple], int]:
    """Funde por `clave` las filas de `buscar_entidades` (`clave, nombre,
    grafías, veces`) y las de `buscar_adjudicatarios` (sus ocho columnas) y
    devuelve `(candidatas ordenadas, sin_ficha)`. No toca la base.

    Por qué el orden es lexicográfico y no una suma: concesiones primero
    (`veces` descendente), después contratos (`adjudicaciones`
    descendente), después la clave. Sumar las dos cuentas para ordenar
    sería sumar los dos libros."""
    por_clave: dict[str, list] = {}
    for clave, nombre, grafias, veces in en_concesiones:
        por_clave[clave] = [clave, nombre, grafias, veces, None, None]
    sin_ficha = 0
    for clave, _nif, nombre, grafias, adjudicaciones, con_ficha, _doc, _lote in en_contratos:
        if not con_ficha:
            sin_ficha += 1
            continue
        fila = por_clave.setdefault(clave, [clave, nombre, None, None, None, None])
        fila[4], fila[5] = grafias, adjudicaciones

    def orden(f: list) -> tuple:
        return (f[3] is None, -(f[3] or 0), f[5] is None, -(f[5] or 0), f[0])

    return [tuple(f) for f in sorted(por_clave.values(), key=orden)], sin_ficha
```

6. Replace the `Texto` branch of `resolver` (everything after `return Unica(f"nif:{entrada.valor}")`) with:

```python
    ausentes = leer(
        conn,
        tablas=TABLAS_EXIGIDAS,
        consulta=CONSULTA_FUNCIONES_AUSENTES,
        parametros=(list(FUNCIONES_EXIGIDAS),),
    )
    if ausentes:
        raise EsquemaIncompleto(f"faltan las funciones de búsqueda: {nombrar_ausentes(ausentes)}")
    filas = leer_varias(
        conn,
        tablas=TABLAS_EXIGIDAS,
        consultas={
            "concesiones": (
                "SELECT clave, nombre_preferido, grafias_coincidentes, veces_coincidentes"
                " FROM buscar_entidades(%s)",
                (entrada.valor,),
            ),
            "contratos": ("SELECT * FROM buscar_adjudicatarios(%s)", (entrada.valor,)),
        },
    )
    candidatas, sin_ficha = _fundir(filas["concesiones"], filas["contratos"])
    if not candidatas:
        return Ninguna(sin_ficha)
    if len(candidatas) == 1:
        return Unica(candidatas[0][0], sin_ficha)
    return Candidatas(tuple(candidatas[:MAXIMO_CANDIDATAS]), len(candidatas), sin_ficha)
```

and update `resolver`'s docstring: "un `Texto` pasa por `buscar_entidades`" → "un `Texto` pasa por `buscar_entidades` y `buscar_adjudicatarios` en una sola instantánea (`leer_varias`) y se funde por clave (`_fundir`)"; "Transacción: la de `leer`, deshecha tras cada lectura." → "Transacción: la de `leer` para comprobar las funciones y la de `leer_varias` para las dos búsquedas, deshechas las dos."

- [ ] **Step 5: Implement `comandos/ficha.py`**

1. Delete `NOTA_SIN_COINCIDENCIAS`.
2. Add after `AVISO`:

```python
def linea_sin_ficha(texto: str, n: int) -> str:
    """La línea que dice cuántos contratos casaron sin NIF completo: no
    tienen ficha, y sin esta línea una ficha abierta por nombre se leería
    como si el nombre sólo hubiera casado con ella."""
    return (
        f"además casan {n} adjudicaciones del BOE con NIF enmascarado o ausente;"
        f' sin ficha (python -m boe_agent.comandos.buscar "{texto}")'
    )
```

3. `informar(f: ficha.Ficha, *, aviso_sin_ficha: str | None = None) -> None`: right after the header `print` (the `if cab.nombre_preferido is None: … else: …` block), add

```python
    if aviso_sin_ficha is not None:
        print(aviso_sin_ficha)
```

Docstring: add "Si llega `aviso_sin_ficha`, va justo después de la cabecera (P3b §2.4)."
4. Replace `_candidatas` with:

```python
def _candidata(fila: tuple) -> str:
    clave, nombre, grafias_c, veces_c, grafias_k, adjudicaciones = fila
    partes = [clave, _valor(nombre)]
    if veces_c is not None:
        partes.append(f"concesiones {grafias_c} grafías, {veces_c} veces")
    if adjudicaciones is not None:
        partes.append(f"contratos {grafias_k} grafías, {adjudicaciones} adjudicaciones")
    return "   " + " · ".join(partes)


def _candidatas(texto: str, r: ficha.Candidatas) -> None:
    print(f'"{texto}": {r.total} claves coinciden; la ficha necesita una.')
    for fila in r.filas:
        print(_candidata(fila))
    if r.total > len(r.filas):
        print(f"   … y {r.total - len(r.filas)} más")
    print("repite con el NIF: python -m boe_agent.comandos.ficha <NIF>")
```

5. In `_main`, after the `try/except/finally`, replace the three outcome blocks with:

```python
    buscado = texto.strip()
    sin_ficha = None
    if resolucion.sin_ficha:
        sin_ficha = linea_sin_ficha(buscado, resolucion.sin_ficha)

    if isinstance(resolucion, ficha.Ninguna):
        print(f'"{buscado}": ninguna entidad ni adjudicatario coincide')
        if sin_ficha:
            print(sin_ficha)
        raise SystemExit(1)
    if isinstance(resolucion, ficha.Candidatas):
        _candidatas(buscado, resolucion)
        if sin_ficha:
            print(sin_ficha)
        raise SystemExit(1)
    if leida.vacia:
        print(f"ningún libro tiene filas para {leida.cabecera.clave}")
        if sin_ficha:
            print(sin_ficha)
        _cobertura(leida)
        raise SystemExit(1)
    informar(leida, aviso_sin_ficha=sin_ficha)
```

6. Module docstring: wherever it describes the no-match case or says a BOE awardee is found only by NIF, say instead that a name is searched in both ledgers (P3b) and masked hits are reported by one line and never get a dossier. Add the P3b spec to its `Spec:` line.

- [ ] **Step 6: Run the tests**

Run: `uv run pytest tests/db/test_ficha.py tests/comandos/test_ficha.py tests/bdd/test_ficha.py tests/db/test_lectura.py -q`
Expected: PASS.

- [ ] **Step 7: Mutation checks**

| mutation | test that must fail |
|---|---|
| C9: in `resolver`, pass `[]` instead of `filas["contratos"]` to `_fundir` | `test_solo_contratos_se_encuentra_por_su_nombre`, `test_solo_contratos_por_nombre_imprime_su_ficha` |
| C10: in `_fundir`, replace `por_clave.setdefault(clave, …)` with appending a new list under a fresh key (`por_clave[f"{clave}#k"] = [clave, nombre, None, None, grafias, adjudicaciones]`) | `test_el_mismo_nif_en_los_dos_libros_es_una_clave` |
| C11a: `return Unica(candidatas[0][0], sin_ficha)` for any non-empty list | `test_una_entidad_y_otro_adjudicatario_son_dos_candidatas` |
| C11b: `orden` returns `(-((f[3] or 0) + (f[5] or 0)), f[0])` | `test_una_entidad_y_otro_adjudicatario_son_dos_candidatas`, `test_las_candidatas_dicen_cada_libro_por_separado` |
| C12a: in `_fundir`, drop `sin_ficha += 1` | `test_lo_enmascarado_no_es_candidata_pero_se_cuenta`, `test_solo_enmascarado_sale_con_1_y_lo_dice` |
| C12b: in `informar`, move the `aviso_sin_ficha` print to after `print(AVISO)` | `test_una_ficha_con_un_enmascarado_de_mas_lo_dice_tras_la_cabecera` |
| C8: `FUNCIONES_EXIGIDAS = ("buscar_entidades(text)",)` | `test_sin_0024_un_texto_sale_con_2_y_un_nif_sale_con_0` |

Revert each with `git checkout -- <file>`; `git diff` must be empty for the mutated file.

- [ ] **Step 8: Commit**

```bash
git add src/boe_agent/db/ficha.py src/boe_agent/comandos/ficha.py tests/db/test_ficha.py tests/comandos/test_ficha.py tests/bdd/test_ficha.py
git -c user.name=AndresRubio -c user.email=2109109+AndresRubio@users.noreply.github.com commit -m "P3b, tarea 3: \`ficha <texto>\` busca en los dos libros en una instantánea y funde por clave: quien sólo gana contratos tiene ficha por su nombre, el mismo NIF en los dos libros es una candidata con cada cuenta en su sitio y el orden no las suma; lo enmascarado nunca es candidata, se cuenta y se dice en una línea tras la cabecera

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 4: The Gherkin feature

**Files:**
- Create: `tests/bdd/features/unidades/unidad-p3b-el-adjudicatario-se-busca-por-su-nombre.feature`
- Create: `tests/bdd/test_adjudicatarios.py`

**Interfaces:**
- Consumes: `comandos.ficha._main`, `comandos.ficha.linea_sin_ficha` (Task 3); `tests.db.test_vistas._sembrar_concesiones`, `_sembrar_contratos`.

- [ ] **Step 1: Write the feature**

```gherkin
Feature: el adjudicatario se busca por su nombre
  Una empresa que sólo gana contratos del BOE se encuentra por su nombre y
  tiene ficha, igual que una que recibe concesiones. Si el nombre casa en
  los dos libros con el mismo NIF, es una sola clave. Un adjudicatario con
  el NIF enmascarado se cuenta y se dice, pero no tiene ficha: una máscara
  no identifica a nadie.

  @db
  Scenario: A company that only wins contracts is found by name
    Given a contract won by "B84840685" as "TPF GETINSA EUROESTUDIOS, S.L"
    When the dossier of "getinsa" is asked for
    Then the exit code is 0
    And the dossier is the one of "nif:B84840685"

  @db
  Scenario: One NIF in both ledgers is one key
    Given an entity "A08435356" with a grant as "A08435356 ALCORNOQUE SA"
    And a contract won by "a08435356" as "Alcornoque, S.A."
    When the dossier of "alcornoque" is asked for
    Then the exit code is 0
    And the dossier is the one of "nif:A08435356"

  @db
  Scenario: A masked awardee is counted and gets no dossier
    Given a contract won by "****0891*" as "Soluciones Alcornocales"
    When the dossier of "alcornocales" is asked for
    Then the exit code is 1
    And the output says 1 masked or missing awardees matched
    And no dossier is printed
```

- [ ] **Step 2: Write the bindings**

```python
"""Bindings de pytest-bdd para la unidad P3b ("el adjudicatario se busca
por su nombre"). Criterio P3b-C13 del diseño
(`docs/superpowers/specs/2026-09-24-unidad-p3b-adjudicatarios-design.md`
§5). Cada escenario cae bajo la mutación de C9, C10 o C12 respectivamente.
"""

import pytest
from pytest_bdd import given, parsers, scenarios, then, when

from boe_agent.comandos import ficha as comando
from boe_agent.db import entidades
from boe_agent.db.migraciones import DIRECTORIO_POR_DEFECTO, aplicar
from tests.db.test_vistas import _sembrar_concesiones, _sembrar_contratos

scenarios("features/unidades/unidad-p3b-el-adjudicatario-se-busca-por-su-nombre.feature")


class _SinCerrar:
    def __init__(self, conn):
        self._conn = conn

    def __getattr__(self, nombre):
        return getattr(self._conn, nombre)

    def close(self):
        pass


@pytest.fixture
def contexto(conexion_bd, monkeypatch):
    aplicar(conexion_bd, DIRECTORIO_POR_DEFECTO)
    conexion_bd.commit()
    monkeypatch.setattr(comando, "conectar", lambda: _SinCerrar(conexion_bd))
    return {"conn": conexion_bd, "contratos": 0}


@given(parsers.parse('a contract won by "{nif}" as "{nombre}"'))
def _dado_contrato(contexto, nif, nombre):
    conn = contexto["conn"]
    n = 96_000 + contexto["contratos"]
    contexto["contratos"] += 1
    _sembrar_contratos(conn, [{"documento_id": f"BOE-B-2025-{n}", "fila_hash": f"{n:064x}",
                               "nif_adjudicatario": nif, "adjudicatario_raw": nombre}])
    conn.commit()


@given(parsers.parse('an entity "{nif}" with a grant as "{nombre}"'))
def _dado_entidad(contexto, nif, nombre):
    conn = contexto["conn"]
    _sembrar_concesiones(conn, [{
        "id": 930_000, "cod_concesion": "H930000", "content_hash": f"{930_000:064x}",
        "fila_hash": f"{930_000:064x}", "nif_beneficiario": nif, "id_persona": 9301,
        "beneficiario_raw": nombre,
    }])
    entidades.proyectar_entidades(conn)
    conn.commit()


@when(parsers.parse('the dossier of "{entrada}" is asked for'))
def _cuando_pide(contexto, monkeypatch, capsys, entrada):
    monkeypatch.setattr("sys.argv", ["ficha", entrada])
    contexto["codigo"] = 0
    try:
        comando._main()
    except SystemExit as salida:
        contexto["codigo"] = salida.code
    contexto["salida"] = capsys.readouterr().out.splitlines()
    contexto["entrada"] = entrada


@then(parsers.parse("the exit code is {codigo:d}"))
def _entonces_codigo(contexto, codigo):
    assert contexto["codigo"] == codigo


@then(parsers.parse('the dossier is the one of "{clave}"'))
def _entonces_ficha_de(contexto, clave):
    assert contexto["salida"][0].startswith(f"# {clave}  ")


@then(parsers.parse("the output says {n:d} masked or missing awardees matched"))
def _entonces_sin_ficha(contexto, n):
    assert comando.linea_sin_ficha(contexto["entrada"], n) in contexto["salida"]


@then("no dossier is printed")
def _entonces_sin_ficha_impresa(contexto):
    assert not any(l.startswith("#") for l in contexto["salida"])
```

(`_sembrar_concesiones` fills every other column from its base row; check its signature in `tests/db/test_vistas.py`; if it requires `ayuda_equivalente`/`importe`, add `"ayuda_equivalente": Decimal("10.00"), "importe": Decimal("10.00")` and import `Decimal`.)

- [ ] **Step 3: Run it**

Run: `uv run pytest tests/bdd/test_adjudicatarios.py -q`
Expected: 3 passed (Tasks 1–3 are in). To see the scenarios fail first, apply C9's mutation from Task 3 Step 7 (scenario 1 fails), C10's (scenario 2 fails), C12a's (scenario 3 fails), one at a time, reverting each with `git checkout -- src/boe_agent/db/ficha.py`.

- [ ] **Step 4: Commit**

```bash
git add tests/bdd/features/unidades/unidad-p3b-el-adjudicatario-se-busca-por-su-nombre.feature tests/bdd/test_adjudicatarios.py
git -c user.name=AndresRubio -c user.email=2109109+AndresRubio@users.noreply.github.com commit -m "P3b, tarea 4: la feature \`el adjudicatario se busca por su nombre\`: quien sólo gana contratos tiene ficha por su nombre, el mismo NIF en los dos libros es una clave, y un enmascarado se cuenta y no tiene ficha

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 5: Documentation and the full suite

**Files:**
- Modify: `PROGRESS.md` (header state line, suite line, new §32 inserted above §31)
- Modify: `AGENTS.md` (line 13's migration state; the `buscar` example comment at line 33)
- Modify: `docs/superpowers/specs/estado-actual.md` (Built table row; a paragraph on `0024` unapplied)
- Modify: `docs/superpowers/specs/postproceso/IMPLEMENTATION-ORDER.md` (a dated note under P3)
- Modify: `docs/superpowers/specs/2026-09-23-unidad-p3-busqueda-design.md` (dated note in §2.3)
- Modify: `docs/superpowers/specs/2026-09-23-unidad-f1-ficha-design.md` (dated notes in §2.4's `Ninguna`/`Candidatas` rows, §3's first bullet, DF1-7)

- [ ] **Step 1: Run the full offline suite fresh**

Run: `uv run pytest -q 2>&1 | tail -5`
Expected: all pass; record the exact `N passed, M deselected, K xfailed` line. The previous figure is 2,784 passed, 11 deselected, 1 xfailed. If anything fails, stop and fix it in the task that owns it before writing any document.

- [ ] **Step 2: Verify the read-only claims against 5433 (read-only SELECTs only)**

Run, from the worktree:

```bash
uv run python - <<'EOF'
import psycopg
with psycopg.connect("postgresql://boe:boe@localhost:5433/boe") as c:
    c.read_only = True
    print(c.execute("SELECT count(*) FROM migracion").fetchone())
    print(c.execute("SELECT to_regprocedure('buscar_adjudicatarios(text)')").fetchone())
    c.rollback()
EOF
```

Expected: `(22,)` and `(None,)`, so `0023` and `0024` are unapplied. Do not run `buscar` or `ficha` against 5433: they would exit 2, which is the documented state, and nothing more is learned.

- [ ] **Step 3: Write `PROGRESS.md` §32, above §31**

Insert before the line `## 31. Unit F1 — "The entity dossier". Built 2026-09-23`:

```markdown
## 32. Unit P3b — "The awardee is found by name". Built 2026-09-24

A fifth search corpus. Design:
[`docs/superpowers/specs/2026-09-24-unidad-p3b-adjudicatarios-design.md`](docs/superpowers/specs/2026-09-24-unidad-p3b-adjudicatarios-design.md);
plan: `docs/superpowers/plans/2026-09-24-unidad-p3b-adjudicatarios.md`. Migration `0024`
adds `buscar_adjudicatarios(text)` over the index `0018` built and no function used; `buscar`
prints it as its last corpus; `ficha <texto>` searches both ledgers in one snapshot and merges
hits by `clave`, so a company that only wins contracts is found by name. **`0024` is written
and unapplied on 5433** (with `0023`): until the owner runs a writing command there, `buscar`
and `ficha <texto>` exit 2 naming `0024`, and `ficha <NIF>` works as before. No new entry
point: seventeen, eight read-only.

### What was built

| commit | subject |
|---|---|
<one row per commit on the branch, `git log --format='| \`%h\` | %s |' main..HEAD`, oldest first>

### Decisions taken with the owner (2026-09-24)

- This unit before payer/buyer dossiers, a dashboard or a chat surface.
- Masked or NIF-less hits are shown, never given a dossier — and listed **one contract per
  row, never aggregated**: grouping by name and mask would build a count per presumed natural
  person (DF1-5, "never re-identify"). The owner chose this after the design first proposed
  grouping.
- Approach A, a SQL function in `0024`, accepting that `buscar` exits 2 on 5433 until `0024`
  is applied.

### What it cannot prove yet

0 NIFs are in both ledgers on 5433 (7 contracts, 1 masked): the merge (C10, C11) is proven on
seeded rows until the BOE backfill. C14 runs over the 30-contract fixture.

### Test suite

<the exact line from Step 1>, offline on CPython 3.12.
```

Fill both `<…>` placeholders with real output, and never leave them in the file.

Update the header: append to the `**State:**` paragraph, after F1's parenthesis,
`*(2026-09-24: **unit P3b built** — BOE awardees searchable by name: `buscar_adjudicatarios` in migration `0024` (**written, unapplied on 5433**, with `0023`), a fifth corpus in `buscar`, and `ficha <texto>` across both ledgers merged by `clave`; masked hits one row per contract, never aggregated, never a dossier. §32.)*`
and replace the `Test suite:` line's leading figure with the Step 1 figure, keeping the history: `**<N> passed, <M> deselected, <K> xfailed** offline on CPython 3.12 (2026-09-24, with P3b, §32; 2,784 after F1 and S8b, …`.

- [ ] **Step 4: The other documents**

- `AGENTS.md` line 13: `… `0023` (S8b, …) is written and **unapplied** there;` → `… `0023` (S8b, …) and `0024` (P3b, `buscar_adjudicatarios`) are written and **unapplied** there;`. Line 33's comment: `# FTS over names and descriptions, read-only` → `# FTS over names, descriptions and BOE awardees, read-only`.
- `estado-actual.md`: add a row after F1's: `| P3b | the awardee search | migration `0024`: `buscar_adjudicatarios`; a fifth corpus in `comandos/buscar.py`; `ficha <texto>` across both ledgers (`db/ficha.resolver`) |`, and after the `0019` paragraph block add: `**`0024_buscar_adjudicatarios.sql` (P3b) was written 2026-09-24 and is unapplied on 5433**, like `0023`: the next writing command applies and freezes both. It adds one function and writes no row. Until then `buscar` and `ficha <texto>` exit 2 there naming `0024`; `ficha <NIF>` is unaffected. PROGRESS.md §32.`
- `postproceso/IMPLEMENTATION-ORDER.md`, at the end of §P3's block (before `### P4.`): `> *2026-09-24, unit P3b ([design](../2026-09-24-unidad-p3b-adjudicatarios-design.md), `PROGRESS.md` §32): the index `contrato_busqueda_idx`, left without a function by `0018`, is served by `buscar_adjudicatarios` in `0024` — a fifth corpus. Masked or NIF-less awardees come back one row per contract and never get a dossier.*`
- P3 spec §2.3, after its first paragraph: `> *Amended 2026-09-24: there are five functions. P3b added `buscar_adjudicatarios` in `0024` over `contrato_busqueda_idx` ([design](2026-09-24-unidad-p3b-adjudicatarios-design.md)).*`
- F1 spec: under §2.4's exit-code table, `> *Amended 2026-09-24 by P3b: `Ninguna` now prints `"<texto>": ninguna entidad ni adjudicatario coincide`, and the note about finding an awardee by NIF is gone; `Candidatas` prints `<total> claves coinciden` with each ledger's counts on its own; any outcome reached by name prints `además casan N adjudicaciones del BOE con NIF enmascarado o ausente; …` when such hits exist.*`; after §3's first bullet: `  *(Superseded 2026-09-24 by P3b: `ficha telefonica` now searches BOE awardees too.)*`; after DF1-7: ` *(Superseded 2026-09-24 by P3b.)*`

- [ ] **Step 5: Check no stale claim remains**

Run: `grep -rn "cuatro corpus\|four corpora\|ninguna función en v1\|un adjudicatario del BOE se encuentra por NIF" src tests docs AGENTS.md PROGRESS.md | grep -v "^docs/superpowers/plans/"`
Expected: only the frozen `migraciones/0018_busqueda.sql` (not in the grep paths) and quoted history (lines that say the old text was true "until 2026-09-24"). Fix any live claim.

- [ ] **Step 6: Run the suite once more and commit**

Run: `uv run pytest -q 2>&1 | tail -3`; the figure must match what §32 says.

```bash
git add PROGRESS.md AGENTS.md docs/superpowers/specs/estado-actual.md docs/superpowers/specs/postproceso/IMPLEMENTATION-ORDER.md docs/superpowers/specs/2026-09-23-unidad-p3-busqueda-design.md docs/superpowers/specs/2026-09-23-unidad-f1-ficha-design.md
git -c user.name=AndresRubio -c user.email=2109109+AndresRubio@users.noreply.github.com commit -m "P3b, tarea 5: documentación: §32 en PROGRESS, \`0024\` escrita y sin aplicar en 5433 junto a \`0023\`, la fila de P3b en el estado actual, y P3 y F1 enmendados con fecha: cinco funciones de búsqueda, y la ficha ya busca adjudicatarios por su nombre

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```
