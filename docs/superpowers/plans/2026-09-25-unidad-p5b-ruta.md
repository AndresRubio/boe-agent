# Unit P5b — the award route, stored and served as a bracket — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Store `regex-v1`'s route for every convocatoria with current grants, and print it in
`metricas` as a per-`nivel1` bracket of the four routes (R5 and R6 as sub-rows of the direct column), with the measured held-out
error printed under it every time. Never a single direct-award share.

**Architecture:**
- Migration `0027` adds four things:
  - the table `ruta_convocatoria` (key `(id_convocatoria, version)`, CHECK on `clase`);
  - the helper view `v_ruta_convocatoria`, one row per convocatoria with current grants,
    joined to the served version, a literal `'regex-v1'`;
  - the metric view `v_metrica_ruta`, wide, one row per `nivel1`;
  - two `v_cobertura` rows that count the unclassified.
- `db/rutas.py` classifies the titles and writes only what changed.
- `comandos/rutas.py` is the nineteenth entry point.
- `comandos/metricas.py` gets a body of its own for `v_metrica_ruta`, and the error block
  from `evaluar(cargar_prueba())`, computed before connecting.

**Tech Stack:**
- Python 3.12 with `uv`;
- `psycopg`;
- PostgreSQL 16 in test containers (tests marked `db`);
- pytest and pytest-bdd.

**Spec:**
- The design: [`docs/superpowers/specs/2026-09-25-unidad-p5b-ruta-design.md`](../specs/2026-09-25-unidad-p5b-ruta-design.md).
  DP5b-1..9 are the decisions and P5b-C1..C8 the acceptance criteria.
- The approved proposal: [`2026-09-25-unidad-p5b-ruta-en-horquilla-propuesta.md`](../specs/2026-09-25-unidad-p5b-ruta-en-horquilla-propuesta.md).

## Global Constraints

- **Checked when written (2026-09-25).** Every code block of Tasks 1–4 was assembled in a scratch
  copy of `main` at `d899834` (no `0026`, so `0023` was the previous `v_cobertura` definer):
  - the 45 new tests passed;
  - the 262 tests of the touched existing files passed;
  - four of the mutations below were run and turned red; the R5 one was corrected after it
    stayed green.
  After S6b, re-run everything: this check does not cover `0026`.
- **When.** This plan is built **after S6b is merged into `main`**. S6b takes migration
  `0026`, edits `comandos/metricas.py` and adds at least one `v_cobertura` row.
  - Nothing here may assume what `0026` contains.
  - Every step that edits an existing file names the **symbol** to edit, never a line number.
  - Re-read `comandos/metricas.py` and the latest `v_cobertura` definition before editing
    them.
- **Workspace.**
  - Work in the worktree `/Users/autobot/Desktop/projects/boe-agent/.claude/worktrees/p5b`,
    on branch `p5b-ruta`, and never in the main checkout or another worktree.
  - Run `uv sync --extra dev` once. Run tests with `uv run pytest -q <paths>`.
- **Commits.**
  - Author with `git -c user.name=AndresRubio -c user.email=2109109+AndresRubio@users.noreply.github.com commit`.
  - Stage by explicit path (`git add <path> …`), never `git add -A` or `.`.
  - Write messages in Spanish, like the repo's history.
  - Every message ends with exactly `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.
  - No `--no-verify`. No push.
- **No live requests.** Nothing touches BDNS or BOE.
- **No writes to 5433** (`postgresql://boe:boe@localhost:5433/boe`):
  - never run `comandos.rutas`, `aplicar` or any writing command against it;
  - running `rutas` there is the owner's call;
  - this plan does not need 5433 at all. If you read it anyway, use `SELECT` in a
    transaction you roll back.
- **Frozen migrations.**
  - `0001`–`0025` are frozen on 5433, and `0026` belongs to S6b: never edit any of them.
  - P5b writes **only** `migraciones/0027_ruta_convocatoria.sql`. It is unapplied anywhere
    persistent, so Tasks 1 and 2 may both write it before it is committed for good.
- **The classifier and its data are fixed.**
  - Do not modify `src/boe_agent/dominio/clasificador_ruta.py`,
    `src/boe_agent/datos/ruta_concesion_prueba.csv` or
    `src/boe_agent/datos/ruta_concesion_etiquetas.csv`.
  - The test that pins `regex-v1`'s held-out matrix must stay green.
- **Names, exact:**
  - the table `ruta_convocatoria`;
  - the views `v_ruta_convocatoria` and `v_metrica_ruta`;
  - the `v_cobertura` figures `convocatoria sin ruta clasificada` and
    `dinero de convocatoria sin ruta`;
  - the module `boe_agent.db.rutas` (`clasificar_rutas`, `ResultadoRutas`);
  - the entry point `boe_agent.comandos.rutas`;
  - `VERSION = "regex-v1"` and `METODO = "regex"`, imported from `clasificador_ruta` and
    never redefined.
- **No share anywhere.** Neither `rutas` nor the route block of `metricas` prints a `%`. The
  route block prints pairs `n/N` and `e/E`. The `v_cobertura` companions keep their
  existing form.
- **House style.**
  - Identifiers, docstrings, messages and SQL comments are in Spanish.
  - Docstrings carry a `Por qué:` paragraph where the reason is not obvious, as in the
    neighbouring modules.
  - Migration headers explain themselves in lettered sections.
- **Suite.**
  - Run the full suite **in the foreground**: `uv run pytest -q`, with the Bash timeout set
    to 600000 ms. If one run exceeds that, split it: `tests/db`, `tests/comandos`, `tests/bdd`,
    then the rest.
  - **Never** poll a background task with `until tail … | grep passed` loops. The harness
    appends `[exited with code N]` as the last line, so such loops never end.
- **Mutation checks.** Every load-bearing test gets one mutation that must turn it red.
  - macOS BSD `sed -i` can silently no-op, so **never use `sed -i` for a mutation**. Use the
    helper below, which refuses an ambiguous or absent target and restores byte-identically.
  - Save it once as `mutar.py` in your scratchpad directory (or `/tmp/p5b-mutacion/` if you
    have none). `$MUT` below is its directory.

```python
"""mutar.py <dir> aplicar <fichero> <viejo> <nuevo>  |  mutar.py <dir> restaurar <fichero>"""
import hashlib
import sys
from pathlib import Path

directorio, accion, fichero = Path(sys.argv[1]), sys.argv[2], Path(sys.argv[3])
copia = directorio / fichero.as_posix().replace("/", "__")
if accion == "aplicar":
    viejo, nuevo = sys.argv[4].encode(), sys.argv[5].encode()
    datos = fichero.read_bytes()
    assert datos.count(viejo) == 1, f"{viejo!r} aparece {datos.count(viejo)} veces en {fichero}"
    directorio.mkdir(parents=True, exist_ok=True)
    copia.write_bytes(datos)
    fichero.write_bytes(datos.replace(viejo, nuevo))
    assert fichero.read_bytes() != datos
    print("mutado", fichero, hashlib.sha256(datos).hexdigest()[:12])
else:
    datos = copia.read_bytes()
    fichero.write_bytes(datos)
    assert hashlib.sha256(fichero.read_bytes()).digest() == hashlib.sha256(datos).digest()
    copia.unlink()
    print("restaurado", fichero, hashlib.sha256(datos).hexdigest()[:12])
```

  Usage: `uv run python $MUT/mutar.py $MUT aplicar <file> '<old>' '<new>'`, run the test and
  see it FAIL, then `uv run python $MUT/mutar.py $MUT restaurar <file>` and see it PASS again.
  Finally run `git diff --stat` and check that no mutated file is left changed.

---

### Task 1: Preconditions, the table and its writer

**Files:**
- Create: `migraciones/0027_ruta_convocatoria.sql`: the header, covering the whole migration,
  and the table.
- Create: `src/boe_agent/db/rutas.py`.
- Create: `tests/db/test_rutas.py`.
- Create: `tests/db/test_ruta_convocatoria_texto.py`.

**Interfaces:**
- Produces:
  - `boe_agent.db.rutas.clasificar_rutas(conn, *, clasificar=clasificador_ruta.clasificar,
    version: str = VERSION, metodo: str = METODO) -> ResultadoRutas`. It never commits.
  - `ResultadoRutas(version: str, convocatorias_vigentes: int, nuevas: int, cambiadas: int,
    sin_cambios: int, retenidas: int, con_varios_titulos: Cuota)`.
  - The test constants `DIRECTA`, `GRUPOS`, `ABIERTA` and `ICO`, and the seeding helper
    `_g(i, id_convocatoria, titulo, *, valid_from=…, valid_to=None, **cambios)`, all in
    `tests/db/test_rutas.py`. Tasks 2–4 import them.

- [ ] **Step 1: Preconditions.** Run:

```bash
cd /Users/autobot/Desktop/projects/boe-agent/.claude/worktrees/p5b
git status --short                      # expect empty
git log --oneline -1 main
git merge main                          # a merge, never a rebase
ls migraciones/ | tail -4
```

  Expected: `migraciones/0026_*.sql` exists (S6b), and **no** `0027_*` exists.
  - If `0026` is missing, **stop** and report: S6b is not merged yet.
  - If the merge conflicts in a file you did not write, stop and report.

  Then record the baseline. Run `uv sync --extra dev`, then `uv run pytest -q` (foreground,
  timeout 600000). Write down the `passed / deselected / xfailed` line; Task 5 needs it.

- [ ] **Step 2: Write the failing text test** `tests/db/test_ruta_convocatoria_texto.py`

```python
"""Ataduras de texto de `migraciones/0027_ruta_convocatoria.sql` (unidad P5b,
diseño `docs/superpowers/specs/2026-09-25-unidad-p5b-ruta-design.md`,
criterios P5b-C1, C3 y C5).

- **la CHECK de `clase` son exactamente las cuatro de `CLASES`**: el SQL no
  puede importar Python, así que la CHECK lleva literales y esto los ata;
- **`0027` no borra ni reescribe nada**.

Se lee el `.sql` sin comentarios (`tests/apoyo/migracion_texto.py`). Sin
base de datos: no lleva `db`.
"""

from __future__ import annotations

import re

from boe_agent.dominio.ruta_concesion import CLASES
from tests.apoyo.migracion_texto import (
    RAIZ,
    literales_de_constraint,
    sin_comentarios,
    ultima_que_define,
)

MIGRACION = RAIZ / "migraciones" / "0027_ruta_convocatoria.sql"
CHECK_CLASE = "ruta_convocatoria_clase_es_una_de_las_cuatro"


def _crudo(camino) -> str:
    return camino.read_text(encoding="utf-8")


class TestLaTabla:
    def test_la_migracion_existe(self):
        assert MIGRACION.is_file()

    def test_la_check_de_clase_son_las_cuatro_de_clases(self):
        camino = ultima_que_define(CHECK_CLASE)
        assert sorted(literales_de_constraint(_crudo(camino), CHECK_CLASE)) == sorted(CLASES)

    def test_ni_borra_ni_reescribe(self):
        sql = sin_comentarios(_crudo(MIGRACION))
        for palabra in ("DELETE", "UPDATE", "TRUNCATE", "DROP", "ALTER", "INSERT"):
            assert not re.search(rf"\b{palabra}\b", sql, flags=re.IGNORECASE), (
                f"`0027` contiene {palabra}: sólo crea una tabla y vistas"
            )
```

- [ ] **Step 3: Write the failing DB tests** `tests/db/test_rutas.py`

```python
"""`db/rutas.py` (unidad P5b, criterios P5b-C1 y P5b-C2 del diseño
`docs/superpowers/specs/2026-09-25-unidad-p5b-ruta-design.md`).

Una fila por convocatoria con concesiones vigentes y versión, igual a
`clasificar(título)`; una segunda pasada no escribe (ni `xmin` ni
`clasificado_en` se mueven); un título cambiado reescribe sólo su fila; la
fila de una convocatoria que se quedó sin concesiones vigentes se queda; dos
versiones de una convocatoria conviven; la tabla rechaza una quinta clase.

Sembrado con `_sembrar_concesiones` de `tests/db/test_vistas.py`: cada
llamada tiene que llevar las mismas claves en todas sus filas (las columnas
salen de la primera), y por eso `_g` pone siempre `valid_from` y `valid_to`.
"""

import psycopg
import pytest

from boe_agent.db.entidades import Cuota
from boe_agent.db.migraciones import DIRECTORIO_POR_DEFECTO, aplicar
from boe_agent.db.rutas import ResultadoRutas, clasificar_rutas
from boe_agent.dominio.clasificador_ruta import METODO, VERSION, Clasificacion, clasificar
from tests.db.test_vistas import _sembrar_concesiones, _todo

pytestmark = pytest.mark.db

#: Títulos cuya clase con `regex-v1` está comprobada: R2, R5, R7 y ninguna.
DIRECTA = "RESOLUCION DE CONCESION DIRECTA DE UNA SUBVENCION AL CONSORCIO X"
GRUPOS = "ASIGNACION A LOS GRUPOS POLITICOS MUNICIPALES 2025"
ABIERTA = "CONVOCATORIA DE AYUDAS PARA LA MODERNIZACION DEL COMERCIO"
ICO = "LINEA ICO EMPRESAS Y EMPRENDEDORES 2025"

POBLACION = "convocatorias con concesiones vigentes"


def _g(i: int, id_convocatoria: int, titulo: str, *,
       valid_from: str = "2025-01-16 00:00:00+00", valid_to: str | None = None,
       **cambios) -> dict:
    """Una concesión con identidad propia a partir de `i`."""
    base = {
        "id": 940_000 + i,
        "cod_concesion": f"R{940_000 + i}",
        "content_hash": f"{940_000 + i:064x}",
        "fila_hash": f"{940_000 + i:064x}",
        "id_convocatoria": id_convocatoria,
        "convocatoria": titulo,
        "valid_from": valid_from,
        "valid_to": valid_to,
    }
    base.update(cambios)
    return base


def _filas(conn) -> list[tuple]:
    return sorted(_todo(
        conn, "SELECT id_convocatoria, version, clase, regla, metodo FROM ruta_convocatoria"
    ))


def _marcas(conn) -> dict[int, tuple]:
    """`id_convocatoria -> (xmin, clasificado_en)` de las filas de `VERSION`:
    si una fila se reescribe, su `xmin` cambia aunque los valores no."""
    return {
        i: (xmin, en)
        for i, xmin, en in _todo(
            conn,
            "SELECT id_convocatoria, xmin::text, clasificado_en FROM ruta_convocatoria"
            " WHERE version = %s",
            (VERSION,),
        )
    }


@pytest.fixture
def conn(conexion_bd):
    aplicar(conexion_bd, DIRECTORIO_POR_DEFECTO)
    return conexion_bd


@pytest.fixture
def sembrada(conn):
    _sembrar_concesiones(conn, [
        _g(0, 1, DIRECTA),
        _g(1, 1, DIRECTA),
        _g(2, 2, GRUPOS),
        _g(3, 3, ABIERTA),
        # Una convocatoria cuya única concesión ya no es vigente.
        _g(4, 4, ICO, valid_to="2025-01-20 00:00:00+00"),
    ])
    conn.commit()
    return conn


class TestUnaFilaPorConvocatoriaVigente:
    def test_la_fila_es_la_de_clasificar_el_titulo(self, sembrada):
        resultado = clasificar_rutas(sembrada)
        esperadas = sorted(
            (i, VERSION, clasificar(t).clase, clasificar(t).regla, METODO)
            for i, t in ((1, DIRECTA), (2, GRUPOS), (3, ABIERTA))
        )
        assert _filas(sembrada) == esperadas
        assert [f[3] for f in esperadas] == ["R2", "R5", "R7"]
        assert resultado == ResultadoRutas(VERSION, 3, 3, 0, 0, 0, Cuota(0, 3, POBLACION))

    def test_una_convocatoria_sin_concesion_vigente_no_da_fila(self, sembrada):
        clasificar_rutas(sembrada)
        assert 4 not in {f[0] for f in _filas(sembrada)}


class TestUnaSegundaPasadaNoEscribe:
    def test_ni_xmin_ni_clasificado_en_se_mueven(self, sembrada):
        clasificar_rutas(sembrada)
        sembrada.commit()
        antes = _marcas(sembrada)
        sembrada.rollback()
        resultado = clasificar_rutas(sembrada)
        sembrada.commit()
        assert _marcas(sembrada) == antes
        assert (resultado.nuevas, resultado.cambiadas, resultado.sin_cambios) == (0, 0, 3)


class TestUnTituloCambiado:
    def test_reescribe_solo_esa_fila(self, sembrada):
        clasificar_rutas(sembrada)
        sembrada.commit()
        antes = _marcas(sembrada)
        with sembrada.cursor() as cur:
            cur.execute(
                "UPDATE concesion SET valid_to = '2025-02-01 00:00:00+00'"
                " WHERE id = %s AND valid_to IS NULL",
                (940_003,),
            )
        _sembrar_concesiones(sembrada, [_g(10, 3, ICO, valid_from="2025-02-01 00:00:00+00")])
        sembrada.commit()
        resultado = clasificar_rutas(sembrada)
        sembrada.commit()
        despues = _marcas(sembrada)
        assert (resultado.nuevas, resultado.cambiadas, resultado.sin_cambios) == (0, 1, 2)
        assert despues[1] == antes[1] and despues[2] == antes[2]
        assert despues[3] != antes[3]
        assert (3, VERSION, "sin_determinar", "ninguna", METODO) in _filas(sembrada)


class TestVariosTitulosVigentes:
    def test_toma_el_de_la_version_mas_reciente_y_lo_cuenta(self, sembrada):
        _sembrar_concesiones(sembrada, [
            _g(20, 5, ICO, valid_from="2025-01-10 00:00:00+00"),
            _g(21, 5, GRUPOS, valid_from="2025-01-30 00:00:00+00"),
        ])
        sembrada.commit()
        resultado = clasificar_rutas(sembrada)
        assert (5, VERSION, "concesion_directa", "R5", METODO) in _filas(sembrada)
        assert resultado.con_varios_titulos == Cuota(1, 4, POBLACION)


class TestSinConcesionesVigentes:
    def test_la_fila_se_queda_y_se_cuenta_retenida(self, sembrada):
        clasificar_rutas(sembrada)
        sembrada.commit()
        with sembrada.cursor() as cur:
            cur.execute(
                "UPDATE concesion SET valid_to = '2025-02-01 00:00:00+00'"
                " WHERE id_convocatoria = 2 AND valid_to IS NULL"
            )
        sembrada.commit()
        resultado = clasificar_rutas(sembrada)
        assert (2, VERSION, "concesion_directa", "R5", METODO) in _filas(sembrada)
        assert (resultado.convocatorias_vigentes, resultado.retenidas) == (2, 1)


class TestLasVersionesConviven:
    def test_dos_versiones_de_cada_convocatoria(self, sembrada):
        clasificar_rutas(sembrada)
        clasificar_rutas(
            sembrada,
            clasificar=lambda titulo: Clasificacion("sin_determinar", "ninguna"),
            version="regex-prueba",
            metodo="prueba",
        )
        filas = _filas(sembrada)
        assert len(filas) == 6
        assert [f for f in filas if f[1] == "regex-prueba"] == [
            (i, "regex-prueba", "sin_determinar", "ninguna", "prueba") for i in (1, 2, 3)
        ]
        assert [f[0] for f in filas if f[1] == VERSION] == [1, 2, 3]


_INSERTAR = (
    "INSERT INTO ruta_convocatoria (id_convocatoria, version, clase, regla, metodo)"
    " VALUES (%(id)s, %(version)s, %(clase)s, %(regla)s, %(metodo)s)"
)
_VALIDA = {"id": 1, "version": "v", "clase": "convenio", "regla": "R1", "metodo": "regex"}


class TestLaTabla:
    def test_la_check_rechaza_una_quinta_clase(self, conn):
        with pytest.raises(psycopg.errors.CheckViolation):
            conn.execute(_INSERTAR, {**_VALIDA, "clase": "otra"})
        conn.rollback()

    def test_la_clave_rechaza_dos_filas_de_una_version(self, conn):
        conn.execute(_INSERTAR, _VALIDA)
        with pytest.raises(psycopg.errors.UniqueViolation):
            conn.execute(_INSERTAR, _VALIDA)
        conn.rollback()

    @pytest.mark.parametrize("columna", ["version", "regla", "metodo"])
    def test_ninguna_cadena_vacia(self, conn, columna):
        with pytest.raises(psycopg.errors.CheckViolation):
            conn.execute(_INSERTAR, {**_VALIDA, columna: ""})
        conn.rollback()

    def test_clasificado_en_se_pone_solo(self, conn):
        conn.execute(_INSERTAR, _VALIDA)
        assert _todo(conn, "SELECT clasificado_en IS NOT NULL FROM ruta_convocatoria") == [(True,)]
        conn.rollback()
```

- [ ] **Step 4: Run them and check they fail**

Run: `uv run pytest -q tests/db/test_ruta_convocatoria_texto.py tests/db/test_rutas.py`

Expected: FAIL. The text test fails with `assert MIGRACION.is_file()` and "ninguna migración …
declara CONSTRAINT"; the DB module fails with `ModuleNotFoundError: No module named
'boe_agent.db.rutas'`.

- [ ] **Step 5: Write the migration** `migraciones/0027_ruta_convocatoria.sql`: the whole
  header plus the table. Task 2 appends the views below it.

```sql
-- 0027_ruta_convocatoria.sql -- la ruta de concesión de cada convocatoria,
-- guardada por versión del clasificador y servida como horquilla (unidad P5b).
--
-- Diseño: `docs/superpowers/specs/2026-09-25-unidad-p5b-ruta-design.md`
-- (§1 medido, §3 DP5b-1..9, §4 criterios P5b-C1..C8). Propuesta aprobada por
-- el dueño el 2026-09-25: `2026-09-25-unidad-p5b-ruta-en-horquilla-propuesta.md`
-- (PROGRESS §35, decisiones 1 y 2). Es el paso 4 de
-- `postproceso/03-clasificacion.md`.
--
-- ## (a) La tabla: una fila por (convocatoria, versión)
--
-- `ruta_convocatoria` guarda lo que `regex-v1` (o una versión posterior) lee
-- en el título de cada convocatoria con concesiones vigentes: la clase, la
-- regla de la guía de P4 que la decidió, el método y la versión. La clave es
-- `(id_convocatoria, version)` para que dos versiones convivan (DP5b-1): la
-- medida de `regex-v1` no se hereda, y una versión nueva no pisa la anterior.
-- La CHECK de `clase` lleva los cuatro literales de
-- `boe_agent.dominio.ruta_concesion.CLASES`; el SQL no puede importar
-- Python, y `tests/db/test_ruta_convocatoria_texto.py` ata las dos listas.
-- `regla` no lleva CHECK de valores: una versión posterior puede traer
-- reglas nuevas. El título no se guarda: título y versión determinan la
-- fila, y el título está en `concesion`.
--
-- ## (b) Derivada, recomputable, nunca borrada
--
-- La escribe `python -m boe_agent.comandos.rutas` (`db/rutas.py`), que sólo
-- escribe las filas nuevas o cambiadas: una fila que no cambia no recibe ni
-- un `UPDATE`. Si el título de una convocatoria cambia en la fuente, su fila
-- de la misma versión se reescribe en su sitio, como las dimensiones
-- derivadas (`entidad`, `convocante`). Una convocatoria que se queda sin
-- concesiones vigentes conserva su fila: no se borra nada, y no se sirve
-- porque las vistas parten de las concesiones vigentes (DP5b-5).
--
-- ## (c) `v_ruta_convocatoria`: la versión servida, en un solo sitio
--
-- Una fila por (convocatoria, nivel1) con concesiones vigentes, leída de
-- `v_concesion_rollup` (sin `importe`), con su clase y su regla de la
-- versión SERVIDA, que es el literal `'regex-v1'` (DP5b-2). Una versión
-- nueva es una migración que re-crea esta vista pequeña con las mismas
-- columnas; `tests/db/test_ruta_convocatoria_texto.py` ata el literal a
-- `clasificador_ruta.VERSION`, así que cambiar la versión en el código sin
-- esa migración pone la suite en rojo. Sin fila de esa versión, `clase` sale
-- NULO: la convocatoria no desaparece (DP5b-4). No hay tabla `convocatoria`:
-- título y `nivel1` salen de las concesiones vigentes. Una convocatoria en
-- dos `nivel1` contaría una vez en cada uno; en 5433, lectura sólo
-- (2026-09-25), 0 de 1.135.
--
-- ## (d) `v_metrica_ruta`: la horquilla, nunca una cuota
--
-- Una fila por (versión, nivel1): convocatorias y euros (`ayuda_equivalente`)
-- de las convocatorias CON ruta, y por cada una de las cuatro clases su par
-- de convocatorias y euros, lado a lado. R5 (asignaciones a grupos
-- políticos) y R6 (un destinatario nombrado) salen además en su propio par,
-- los dos dentro de `concesion_directa`. Ningún porcentaje y ninguna cifra de
-- cobertura, como en `0019`: la vista empieza por `libro` y lo que deja fuera
-- lo cuenta `v_cobertura`. El dueño descartó la cuota única de concesión
-- directa (PROGRESS §35, decisión 2): en ESTADO, `sin_determinar` reúne
-- 170,3 M€ de 294,1 M€ (lectura sólo en 5433, 2026-09-25), y una cuota de
-- directas sería una cuota de la minoría del dinero que el título deja leer.
--
-- ## (e) Dos compañeras nuevas en `v_cobertura`
--
-- `convocatoria sin ruta clasificada` y `dinero de convocatoria sin ruta`:
-- lo que `v_metrica_ruta` deja fuera, en convocatorias y en euros. La vista
-- se re-crea entera con `CREATE OR REPLACE VIEW`: el cuerpo de la migración
-- anterior que la definía va aquí carácter por carácter, y las dos filas se
-- añaden detrás. `tests/db/test_ruta_convocatoria_texto.py` busca esa
-- migración anterior al ejecutarse, sin nombrarla, y ata el prefijo.
--
-- ## (f) Enero de 2025 en 5433, lectura sólo (2026-09-25)
--
-- 41.178 concesiones vigentes en 1.135 convocatorias; 0 con más de un título
-- vigente; 0 en más de un `nivel1`. Esta migración no está aplicada allí:
-- aplicarla, y correr `rutas`, es decisión del dueño.

CREATE TABLE ruta_convocatoria (
  id_convocatoria bigint      NOT NULL,
  version         text        NOT NULL,
  clase           text        NOT NULL,
  regla           text        NOT NULL,
  metodo          text        NOT NULL,
  clasificado_en  timestamptz NOT NULL DEFAULT now(),
  CONSTRAINT ruta_convocatoria_pk PRIMARY KEY (id_convocatoria, version),
  CONSTRAINT ruta_convocatoria_clase_es_una_de_las_cuatro
    CHECK (clase IN ('concesion_directa', 'concurrencia_competitiva', 'convenio', 'sin_determinar')),
  CONSTRAINT ruta_convocatoria_version_no_vacia CHECK (version <> ''),
  CONSTRAINT ruta_convocatoria_regla_no_vacia CHECK (regla <> ''),
  CONSTRAINT ruta_convocatoria_metodo_no_vacio CHECK (metodo <> '')
);
```

- [ ] **Step 6: Write** `src/boe_agent/db/rutas.py`

```python
"""La ruta de concesión de cada convocatoria, guardada (unidad P5b).

Capa `db/`: recibe una conexión abierta, lee los títulos de `concesion`,
los clasifica con `boe_agent.dominio.clasificador_ruta` y escribe
`ruta_convocatoria`. No abre ni cierra la conexión, **no confirma** y no
sale a la red: clasifica títulos, nada más.

Invariantes:
- Una fila por `(id_convocatoria, version)`; nunca `DELETE` ni `TRUNCATE`.
- Una fila que no cambia no se escribe: ni `INSERT` ni `UPDATE`, así que su
  `xmin` y su `clasificado_en` no se mueven.
- La fila de una convocatoria que ya no tiene concesiones vigentes se queda
  (`retenidas`); no se sirve porque las vistas de `0027` parten de las
  concesiones vigentes.
- Con varios títulos vigentes en una convocatoria, se clasifica el de la
  versión más reciente (`valid_from DESC, version_id DESC`) y se cuentan.

Spec: `docs/superpowers/specs/2026-09-25-unidad-p5b-ruta-design.md`
(DP5b-1, DP5b-5, DP5b-6).
"""

from __future__ import annotations

from typing import NamedTuple

import psycopg

from boe_agent.db.entidades import Cuota
from boe_agent.dominio.clasificador_ruta import METODO, VERSION, clasificar

#: La población de `con_varios_titulos`; la misma frase que la compañera
#: `convocatoria sin ruta clasificada` de `v_cobertura` (`0027`).
POBLACION = "convocatorias con concesiones vigentes"

#: Por convocatoria con concesiones vigentes: el título de la versión más
#: reciente y cuántos títulos distintos tiene vigentes.
CONSULTA_TITULOS = (
    "SELECT id_convocatoria,"
    " (array_agg(convocatoria ORDER BY valid_from DESC, version_id DESC))[1],"
    " count(DISTINCT convocatoria)"
    " FROM concesion WHERE valid_to IS NULL"
    " GROUP BY id_convocatoria ORDER BY id_convocatoria"
)

CONSULTA_EXISTENTES = (
    "SELECT id_convocatoria, clase, regla, metodo FROM ruta_convocatoria WHERE version = %s"
)

#: Sólo recibe filas nuevas o cambiadas: el `DO UPDATE` es el título que
#: cambió en la fuente, no una reescritura de todo.
ESCRITURA = (
    "INSERT INTO ruta_convocatoria (id_convocatoria, version, clase, regla, metodo)"
    " VALUES (%s, %s, %s, %s, %s)"
    " ON CONFLICT (id_convocatoria, version) DO UPDATE"
    " SET clase = EXCLUDED.clase, regla = EXCLUDED.regla,"
    " metodo = EXCLUDED.metodo, clasificado_en = now()"
)


class ResultadoRutas(NamedTuple):
    """Lo que hizo una pasada. No lleva ningún reparto por clase.

    Por qué: la horquilla se imprime en `metricas`, al lado de su error
    medido; un reparto aquí sería la cuota suelta que el dueño descartó."""

    version: str
    convocatorias_vigentes: int
    nuevas: int
    cambiadas: int
    sin_cambios: int
    retenidas: int
    con_varios_titulos: Cuota


def clasificar_rutas(
    conn: psycopg.Connection,
    *,
    clasificar=clasificar,
    version: str = VERSION,
    metodo: str = METODO,
) -> ResultadoRutas:
    """Clasifica el título de cada convocatoria con concesiones vigentes y
    escribe en `ruta_convocatoria` las filas de `version` nuevas o cambiadas.
    Transacción: del llamante, que confirma. No sale a la red.

    `clasificar`, `version` y `metodo` se inyectan sólo en los tests (dos
    versiones que conviven); el punto de entrada usa los de `regex-v1`.

    Por qué se lee lo que ya hay antes de escribir: una fila que no cambia
    no debe recibir ni un `UPDATE` -- la regla de la casa para lo que no
    cambia, y lo que hace que correr el comando dos veces sea inocuo."""
    with conn.cursor() as cur:
        cur.execute(CONSULTA_TITULOS)
        titulos = cur.fetchall()
        cur.execute(CONSULTA_EXISTENTES, (version,))
        existentes = {fila[0]: tuple(fila[1:]) for fila in cur.fetchall()}

    nuevas = cambiadas = 0
    escribir = []
    for id_convocatoria, titulo, _ in titulos:
        decision = clasificar(titulo)
        fila = (decision.clase, decision.regla, metodo)
        anterior = existentes.get(id_convocatoria)
        if anterior == fila:
            continue
        if anterior is None:
            nuevas += 1
        else:
            cambiadas += 1
        escribir.append((id_convocatoria, version, *fila))
    if escribir:
        with conn.cursor() as cur:
            cur.executemany(ESCRITURA, escribir)

    vigentes = {fila[0] for fila in titulos}
    return ResultadoRutas(
        version=version,
        convocatorias_vigentes=len(titulos),
        nuevas=nuevas,
        cambiadas=cambiadas,
        sin_cambios=len(titulos) - nuevas - cambiadas,
        retenidas=sum(1 for i in existentes if i not in vigentes),
        con_varios_titulos=Cuota(sum(1 for f in titulos if f[2] > 1), len(titulos), POBLACION),
    )
```

- [ ] **Step 7: Run them and check they pass**

Run: `uv run pytest -q tests/db/test_ruta_convocatoria_texto.py tests/db/test_rutas.py`
Expected: all PASS.

- [ ] **Step 8: Mutation checks** (with `mutar.py`; each must FAIL, then restore and PASS)

| test | file | old → new |
|---|---|---|
| `test_la_check_de_clase_son_las_cuatro_de_clases` | `migraciones/0027_ruta_convocatoria.sql` | `'convenio', 'sin_determinar'))` → `'convenios', 'sin_determinar'))` |
| `test_ni_xmin_ni_clasificado_en_se_mueven` | `src/boe_agent/db/rutas.py` | `if anterior == fila:` → `if anterior == fila and False:` |
| `test_reescribe_solo_esa_fila` | `src/boe_agent/db/rutas.py` | `" SET clase = EXCLUDED.clase, regla = EXCLUDED.regla,"` → `" SET clase = ruta_convocatoria.clase, regla = ruta_convocatoria.regla,"` |
| `test_toma_el_de_la_version_mas_reciente_y_lo_cuenta` | `src/boe_agent/db/rutas.py` | `valid_from DESC` → `valid_from ASC` |
| `test_la_fila_se_queda_y_se_cuenta_retenida` | `src/boe_agent/db/rutas.py` | `if i not in vigentes` → `if i in vigentes` |
| `test_la_check_rechaza_una_quinta_clase` | `migraciones/0027_ruta_convocatoria.sql` | `'concurrencia_competitiva', 'convenio'` → `'concurrencia_competitiva', 'convenio', 'otra'` |

Run the named test after each mutation (`-k <name>`). Restore, and confirm `git diff --stat`
shows only the files this task created.

- [ ] **Step 9: Commit**

```bash
git add migraciones/0027_ruta_convocatoria.sql src/boe_agent/db/rutas.py \
        tests/db/test_rutas.py tests/db/test_ruta_convocatoria_texto.py
git -c user.name=AndresRubio -c user.email=2109109+AndresRubio@users.noreply.github.com commit -m "$(cat <<'EOF'
P5b, tarea 1: la tabla ruta_convocatoria (0027, clave (id_convocatoria, version), CHECK de clase atada a CLASES) y db/rutas.clasificar_rutas, que clasifica el título más reciente de cada convocatoria con concesiones vigentes y sólo escribe lo nuevo o cambiado; una segunda pasada no mueve ni xmin ni clasificado_en, y la fila de una convocatoria sin concesiones vigentes se queda

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>
EOF
)"
```

---

### Task 2: The two views and the two companions

**Files:**
- Modify: `migraciones/0027_ruta_convocatoria.sql`: append `v_ruta_convocatoria`,
  `v_metrica_ruta` and the re-created `v_cobertura`.
- Create: `tests/db/test_ruta_vistas.py`.
- Modify: `tests/db/test_ruta_convocatoria_texto.py`: add the view bindings.
- Modify: `tests/db/test_vistas.py`:
  - `TestLasCompaneras.test_concesiones_trae_todas_sus_companeras` (the concesiones figure
    set);
  - `test_cada_vista_de_servicio_tiene_libro_en_cobertura` (the C13 set).
- Modify: `tests/db/test_metricas_esquema.py`: `COLUMNAS`, the `sembrada` fixture, and the
  name and docstrings of `test_son_exactamente_las_siete`.
- Modify: `tests/bdd/test_metricas.py` and
  `tests/bdd/features/unidades/unidad-p7-ninguna-metrica-sin-sus-companeras.feature`: the
  step "there are seven such views".
- Maybe modify: whichever test still asserts that another migration is **the last** to define
  `v_cobertura` (Step 1 finds it).

**Interfaces:**
- Consumes: `clasificar_rutas`, `_g`, `DIRECTA`, `GRUPOS`, `ABIERTA`, `ICO` (Task 1).
- Produces:
  - `v_ruta_convocatoria(id_convocatoria, nivel1, concesiones, euros, clase, regla, version)`;
  - `v_metrica_ruta(libro, version, nivel1, convocatorias, euros,
    convocatorias_concesion_directa, euros_concesion_directa, convocatorias_r5, euros_r5,
    convocatorias_r6, euros_r6, convocatorias_concurrencia_competitiva,
    euros_concurrencia_competitiva, convocatorias_convenio, euros_convenio,
    convocatorias_sin_determinar, euros_sin_determinar)`, in exactly that column order;
  - the `v_cobertura` rows `('concesiones', 'convocatoria sin ruta clasificada')` and
    `('concesiones', 'dinero de convocatoria sin ruta')`, with `ventana` NULL.

- [ ] **Step 1: Find what re-creates `v_cobertura` today, and what counts views.** Run:

```bash
grep -ln "VIEW v_cobertura" migraciones/*.sql | tail -2
grep -rn 'ultima_que_define_vista("v_cobertura")' tests/
grep -rn "there are .* such views\|len(bloques) ==\|cuenta == " tests/bdd/test_metricas.py
grep -rn '"dias en dead_letter",' tests/db/test_vistas.py
```

  - Note which migration is the latest definer. It is `0023` if S6b did not re-create
    `v_cobertura`, or `0026` if it did.
  - Any test that asserts `ultima_que_define_vista("v_cobertura") == <a migration other than
    0027>` will go red when `0027` re-creates the view. Relax each one the way
    `tests/db/test_retiradas_texto.py::test_0022_define_v_cobertura` was relaxed: it asserts
    that its migration **defines** the view (`assert cuerpo_de_vista(_crudo(MIGRACION),
    "v_cobertura")`), with a comment that it was the last definer until `0027` (P5b). Keep
    the test's name if it still describes the check; otherwise rename it
    `test_00NN_define_v_cobertura`.
  - Count the `v_metrica_*` views the BDD step expects (7 before S6b; S6b may have added
    one). P5b adds exactly one.

- [ ] **Step 2: Write the failing view tests** `tests/db/test_ruta_vistas.py`

```python
"""Las vistas de `0027` (unidad P5b, criterios P5b-C3 y P5b-C4 del diseño
`docs/superpowers/specs/2026-09-25-unidad-p5b-ruta-design.md`).

La siembra: tres convocatorias de ESTADO (R2 con dos concesiones de 100 y
50, R5 de 30, sin determinar de 1.000), tres de LOCAL (convenio de 20, R7
de 7, R6 de 3) y una lápida de LOCAL de 900 que no cuenta en nada; se
clasifica, y DESPUÉS se siembra una de AUTONOMICA de 5, que queda sin ruta:
fuera de la horquilla y dentro de las compañeras.
"""

from decimal import Decimal

import psycopg
import pytest

from boe_agent.db.migraciones import DIRECTORIO_POR_DEFECTO, aplicar
from boe_agent.db.rutas import clasificar_rutas
from boe_agent.dominio.clasificador_ruta import VERSION
from tests.db.test_rutas import ABIERTA, DIRECTA, GRUPOS, ICO, _g
from tests.db.test_vistas import _sembrar_concesiones, _todo

pytestmark = pytest.mark.db

#: Títulos cuya clase con `regex-v1` está comprobada: R1, R6 y R3.
CONVENIO = "CONVENIO DE COLABORACION CON LA ENTIDAD Y"
ASOCIACION = "SUBVENCION A LA ASOCIACION DE VECINOS SAN ROQUE"
PREMIOS = "CONVOCATORIA DE PREMIOS 2025"

COLUMNAS = (
    "libro", "version", "nivel1", "convocatorias", "euros",
    "convocatorias_concesion_directa", "euros_concesion_directa",
    "convocatorias_r5", "euros_r5", "convocatorias_r6", "euros_r6",
    "convocatorias_concurrencia_competitiva", "euros_concurrencia_competitiva",
    "convocatorias_convenio", "euros_convenio",
    "convocatorias_sin_determinar", "euros_sin_determinar",
)
CERO = Decimal("0")


def _e(euros: str) -> dict:
    return {"importe": Decimal(euros), "ayuda_equivalente": Decimal(euros)}


@pytest.fixture
def conn(conexion_bd):
    aplicar(conexion_bd, DIRECTORIO_POR_DEFECTO)
    return conexion_bd


@pytest.fixture
def sembrada(conn):
    _sembrar_concesiones(conn, [
        _g(0, 1, DIRECTA, **_e("100.00")),
        _g(1, 1, DIRECTA, **_e("50.00")),
        _g(2, 2, GRUPOS, **_e("30.00")),
        _g(3, 3, ICO, **_e("1000.00")),
        _g(4, 4, CONVENIO, nivel1="LOCAL", **_e("20.00")),
        _g(5, 5, ABIERTA, nivel1="LOCAL", **_e("7.00")),
        _g(6, 6, ASOCIACION, nivel1="LOCAL", **_e("3.00")),
        _g(7, 7, ABIERTA, nivel1="LOCAL", valid_to="2025-01-20 00:00:00+00", **_e("900.00")),
    ])
    clasificar_rutas(conn)
    _sembrar_concesiones(conn, [_g(8, 8, PREMIOS, nivel1="AUTONOMICA", **_e("5.00"))])
    conn.commit()
    return conn


def _metrica(conn) -> dict[str, dict]:
    return {
        fila[2]: dict(zip(COLUMNAS, fila))
        for fila in _todo(conn, f"SELECT {', '.join(COLUMNAS)} FROM v_metrica_ruta")
    }


class TestLaVersionServida:
    def test_una_fila_por_convocatoria_vigente_y_otra_version_no_clasifica(self, sembrada):
        sembrada.execute(
            "INSERT INTO ruta_convocatoria (id_convocatoria, version, clase, regla, metodo)"
            " VALUES (8, 'regex-prueba', 'convenio', 'R1', 'prueba')"
        )
        filas = _todo(
            sembrada,
            "SELECT id_convocatoria, nivel1, concesiones, euros, clase, regla, version"
            " FROM v_ruta_convocatoria ORDER BY id_convocatoria",
        )
        assert filas == [
            (1, "ESTADO", 2, Decimal("150.00"), "concesion_directa", "R2", VERSION),
            (2, "ESTADO", 1, Decimal("30.00"), "concesion_directa", "R5", VERSION),
            (3, "ESTADO", 1, Decimal("1000.00"), "sin_determinar", "ninguna", VERSION),
            (4, "LOCAL", 1, Decimal("20.00"), "convenio", "R1", VERSION),
            (5, "LOCAL", 1, Decimal("7.00"), "concurrencia_competitiva", "R7", VERSION),
            (6, "LOCAL", 1, Decimal("3.00"), "concesion_directa", "R6", VERSION),
            (8, "AUTONOMICA", 1, Decimal("5.00"), None, None, None),
        ]
        sembrada.rollback()


class TestLaHorquilla:
    def test_estado(self, sembrada):
        assert _metrica(sembrada)["ESTADO"] == {
            "libro": "concesiones", "version": VERSION, "nivel1": "ESTADO",
            "convocatorias": 3, "euros": Decimal("1180.00"),
            "convocatorias_concesion_directa": 2, "euros_concesion_directa": Decimal("180.00"),
            "convocatorias_r5": 1, "euros_r5": Decimal("30.00"),
            "convocatorias_r6": 0, "euros_r6": CERO,
            "convocatorias_concurrencia_competitiva": 0, "euros_concurrencia_competitiva": CERO,
            "convocatorias_convenio": 0, "euros_convenio": CERO,
            "convocatorias_sin_determinar": 1, "euros_sin_determinar": Decimal("1000.00"),
        }

    def test_local(self, sembrada):
        assert _metrica(sembrada)["LOCAL"] == {
            "libro": "concesiones", "version": VERSION, "nivel1": "LOCAL",
            "convocatorias": 3, "euros": Decimal("30.00"),
            "convocatorias_concesion_directa": 1, "euros_concesion_directa": Decimal("3.00"),
            "convocatorias_r5": 0, "euros_r5": CERO,
            "convocatorias_r6": 1, "euros_r6": Decimal("3.00"),
            "convocatorias_concurrencia_competitiva": 1,
            "euros_concurrencia_competitiva": Decimal("7.00"),
            "convocatorias_convenio": 1, "euros_convenio": Decimal("20.00"),
            "convocatorias_sin_determinar": 0, "euros_sin_determinar": CERO,
        }

    def test_la_convocatoria_sin_ruta_no_esta(self, sembrada):
        assert set(_metrica(sembrada)) == {"ESTADO", "LOCAL"}

    def test_las_cuatro_clases_suman_el_total(self, sembrada):
        clases = ("concesion_directa", "concurrencia_competitiva", "convenio", "sin_determinar")
        for fila in _metrica(sembrada).values():
            assert sum(fila[f"convocatorias_{c}"] for c in clases) == fila["convocatorias"]
            assert sum(fila[f"euros_{c}"] for c in clases) == fila["euros"]


class TestLasCompanerasDeLaRuta:
    def _par(self, conn, figura):
        return _todo(
            conn,
            "SELECT numerador, denominador, poblacion FROM v_cobertura"
            " WHERE libro = 'concesiones' AND figura = %s AND ventana IS NULL",
            (figura,),
        )

    def test_la_convocatoria_sin_ruta_se_cuenta(self, sembrada):
        assert self._par(sembrada, "convocatoria sin ruta clasificada") == [
            (Decimal("1"), Decimal("7"), "convocatorias con concesiones vigentes")
        ]
        assert self._par(sembrada, "dinero de convocatoria sin ruta") == [
            (Decimal("5.00"), Decimal("1215.00"), "euros de ayuda_equivalente vigentes")
        ]

    def test_una_base_vacia_da_cero_sobre_cero(self, conn):
        assert self._par(conn, "convocatoria sin ruta clasificada") == [
            (CERO, CERO, "convocatorias con concesiones vigentes")
        ]
        assert self._par(conn, "dinero de convocatoria sin ruta") == [
            (CERO, CERO, "euros de ayuda_equivalente vigentes")
        ]


class TestNoSonActualizables:
    @pytest.mark.parametrize(
        "vista, columna, valor",
        [("v_ruta_convocatoria", "id_convocatoria", 1), ("v_metrica_ruta", "libro", "x")],
    )
    def test_insert_falla(self, conn, vista, columna, valor):
        with pytest.raises(psycopg.Error):
            conn.execute(f"INSERT INTO {vista} ({columna}) VALUES (%s)", (valor,))
        conn.rollback()
```

- [ ] **Step 3: Append the failing text bindings** to `tests/db/test_ruta_convocatoria_texto.py`.
  Extend the imports and add the classes below; the Task 1 content stays.

```python
from pathlib import Path

from boe_agent.dominio.clasificador_ruta import _REGLAS, VERSION
from tests.apoyo.migracion_texto import cuerpo_de_vista, ultima_que_define_vista
from tests.db.test_metricas_texto import PROHIBIDOS

_MARCA_COBERTURA = re.compile(r"CREATE\s+(?:OR\s+REPLACE\s+)?VIEW\s+v_cobertura\b", re.IGNORECASE)


def _anterior_que_define_v_cobertura() -> Path:
    """La migración de mayor número ANTERIOR a `0027` que define `v_cobertura`.
    Se busca y no se nombra: P5b se construye después de S6b (`0026`), y
    nada aquí supone si `0026` re-creó la vista o no."""
    previas = [
        p for p in sorted((RAIZ / "migraciones").glob("*.sql"))
        if p.name < MIGRACION.name and _MARCA_COBERTURA.search(sin_comentarios(_crudo(p)))
    ]
    assert previas, "ninguna migración anterior a 0027 define v_cobertura"
    return previas[-1]


class TestLasSentencias:
    def test_una_tabla_y_tres_vistas_en_este_orden(self):
        sentencias = [
            " ".join(s.split())
            for s in sin_comentarios(_crudo(MIGRACION)).split(";")
            if s.strip()
        ]
        assert [s.split(" (")[0].split(" AS")[0] for s in sentencias] == [
            "CREATE TABLE ruta_convocatoria",
            "CREATE VIEW v_ruta_convocatoria",
            "CREATE VIEW v_metrica_ruta",
            "CREATE OR REPLACE VIEW v_cobertura",
        ]


class TestLaVersionServida:
    def test_el_literal_es_la_version_del_codigo(self):
        camino = ultima_que_define_vista("v_ruta_convocatoria")
        cuerpo = cuerpo_de_vista(_crudo(camino), "v_ruta_convocatoria")
        assert re.findall(r"\bversion\s*=\s*'([^']*)'", cuerpo) == [VERSION], (
            "la versión que sirve `v_ruta_convocatoria` no es `clasificador_ruta.VERSION`:"
            " una versión nueva necesita la migración que re-crea esta vista (DP5b-2)"
        )


class TestLaHorquillaEnTexto:
    def _cuerpo(self) -> str:
        return cuerpo_de_vista(_crudo(MIGRACION), "v_metrica_ruta")

    def test_empieza_por_libro(self):
        assert re.match(
            r"\s*AS\s+SELECT\s+'concesiones'::text\s+AS\s+libro\s*,", self._cuerpo(),
            flags=re.IGNORECASE,
        )

    def test_las_clases_son_las_de_clases(self):
        assert set(re.findall(r"\bclase\s*=\s*'([^']*)'", self._cuerpo())) == CLASES

    def test_las_reglas_nombradas_existen_en_el_clasificador(self):
        reglas = set(re.findall(r"\bregla\s*=\s*'([^']*)'", self._cuerpo()))
        assert reglas == {"R5", "R6"}
        assert reglas <= {nombre for nombre, _, _ in _REGLAS}

    @pytest.mark.parametrize("vista", ["v_ruta_convocatoria", "v_metrica_ruta"])
    def test_ninguna_de_las_dos_define_cobertura(self, vista):
        cuerpo = cuerpo_de_vista(_crudo(MIGRACION), vista)
        for nombre, patron in PROHIBIDOS.items():
            encontrado = re.search(patron, cuerpo, flags=re.IGNORECASE)
            assert encontrado is None, f"{vista} contiene {nombre!r}: es de `v_cobertura`"
        assert not re.search(
            r"FILTER\s*\(\s*WHERE[^)]*\bIS\s+NULL\b", cuerpo, flags=re.IGNORECASE
        )


class TestLasDosCompaneras:
    def test_el_cuerpo_anterior_es_el_principio_y_se_anaden_dos_filas(self):
        anterior = cuerpo_de_vista(_crudo(_anterior_que_define_v_cobertura()), "v_cobertura").rstrip()
        nueva = cuerpo_de_vista(_crudo(MIGRACION), "v_cobertura")
        assert nueva.startswith(anterior), (
            "el cuerpo de `v_cobertura` en `0027` no empieza por el de la migración"
            " anterior que la definía: una fila anterior cambió"
        )
        anadido = nueva[len(anterior):]
        assert re.findall(r"SELECT\s+'(concesiones|contratos)',\s*'([^']*)'", anadido) == [
            ("concesiones", "convocatoria sin ruta clasificada"),
            ("concesiones", "dinero de convocatoria sin ruta"),
        ]
        assert anadido.count("UNION ALL") == 2
        assert "importe)" not in anadido and "sum(importe " not in anadido
```

  Add `import pytest` to the file's imports (the parametrized test needs it).

- [ ] **Step 4: Update the enumerations** (failing until Step 6):

  In `tests/db/test_vistas.py`,
  `TestLasCompaneras.test_concesiones_trae_todas_sus_companeras`, add to the expected set
  (after whatever S6b added):

```python
            # `0027` (unidad P5b, DP5b-4): las convocatorias con concesiones
            # vigentes sin ruta de la versión servida, y su dinero; lo que
            # `v_metrica_ruta` deja fuera.
            "convocatoria sin ruta clasificada",
            "dinero de convocatoria sin ruta",
```

  In `tests/db/test_vistas.py`, `test_cada_vista_de_servicio_tiene_libro_en_cobertura`, add
  to the expected set:

```python
            # `0027` (P5b): la ruta por convocatoria y su horquilla. Su libro
            # es `concesiones`; lo que no tiene ruta lo cuentan
            # `convocatoria sin ruta clasificada` y su dinero.
            "v_ruta_convocatoria",
            "v_metrica_ruta",
```

  In `tests/db/test_metricas_esquema.py`:
  - add to `COLUMNAS`:

```python
    "v_metrica_ruta": [
        "libro", "version", "nivel1", "convocatorias", "euros",
        "convocatorias_concesion_directa", "euros_concesion_directa",
        "convocatorias_r5", "euros_r5", "convocatorias_r6", "euros_r6",
        "convocatorias_concurrencia_competitiva", "euros_concurrencia_competitiva",
        "convocatorias_convenio", "euros_convenio",
        "convocatorias_sin_determinar", "euros_sin_determinar",
    ],
```

  - in the `sembrada` fixture, add `from boe_agent.db.rutas import clasificar_rutas` to the
    imports and call `clasificar_rutas(conn)` right before `conn.commit()`, so that
    `v_metrica_ruta` serves a row. The seed's default title `CONVOCATORIA` is R7;
  - rename `test_son_exactamente_las_siete` to `test_son_exactamente_las_de_columnas`, and
    change "siete" in the module docstring and in
    `test_las_siete_sirven_filas_en_la_siembra`'s name to "todas"
    (`test_todas_sirven_filas_en_la_siembra`).

  In `tests/bdd/test_metricas.py`, `_entonces_siete`: raise the expected count by one (to 8
  if S6b added no metric view), and rename the step and the function to match. In
  `unidad-p7-ninguna-metrica-sin-sus-companeras.feature`, change "there are seven such views"
  to the same new word ("there are eight such views"). Keep the Gherkin and the binding
  string identical.

  Relax the "last definer" test found in Step 1, if there is one.

- [ ] **Step 5: Run and check they fail**

Run: `uv run pytest -q tests/db/test_ruta_vistas.py tests/db/test_ruta_convocatoria_texto.py tests/db/test_vistas.py tests/db/test_metricas_esquema.py tests/bdd/test_metricas.py`
Expected: FAIL. The views do not exist yet (`UndefinedTable`, `AssertionError` from
`cuerpo_de_vista`), and the enumerations miss the new names.

- [ ] **Step 6: Append the two views to** `migraciones/0027_ruta_convocatoria.sql`, after
  the table:

```sql

CREATE VIEW v_ruta_convocatoria AS
SELECT c.id_convocatoria,
       c.nivel1,
       count(*)                 AS concesiones,
       sum(c.ayuda_equivalente) AS euros,
       r.clase,
       r.regla,
       r.version
  FROM v_concesion_rollup AS c
  LEFT JOIN ruta_convocatoria AS r
         ON r.id_convocatoria = c.id_convocatoria
        AND r.version = 'regex-v1'
 GROUP BY c.id_convocatoria, c.nivel1, r.clase, r.regla, r.version;

CREATE VIEW v_metrica_ruta AS
SELECT 'concesiones'::text AS libro,
       version,
       nivel1,
       count(*)   AS convocatorias,
       sum(euros) AS euros,
       count(*) FILTER (WHERE clase = 'concesion_directa')                                  AS convocatorias_concesion_directa,
       coalesce(sum(euros) FILTER (WHERE clase = 'concesion_directa'), 0)                   AS euros_concesion_directa,
       count(*) FILTER (WHERE clase = 'concesion_directa' AND regla = 'R5')                 AS convocatorias_r5,
       coalesce(sum(euros) FILTER (WHERE clase = 'concesion_directa' AND regla = 'R5'), 0)  AS euros_r5,
       count(*) FILTER (WHERE clase = 'concesion_directa' AND regla = 'R6')                 AS convocatorias_r6,
       coalesce(sum(euros) FILTER (WHERE clase = 'concesion_directa' AND regla = 'R6'), 0)  AS euros_r6,
       count(*) FILTER (WHERE clase = 'concurrencia_competitiva')                           AS convocatorias_concurrencia_competitiva,
       coalesce(sum(euros) FILTER (WHERE clase = 'concurrencia_competitiva'), 0)            AS euros_concurrencia_competitiva,
       count(*) FILTER (WHERE clase = 'convenio')                                           AS convocatorias_convenio,
       coalesce(sum(euros) FILTER (WHERE clase = 'convenio'), 0)                            AS euros_convenio,
       count(*) FILTER (WHERE clase = 'sin_determinar')                                     AS convocatorias_sin_determinar,
       coalesce(sum(euros) FILTER (WHERE clase = 'sin_determinar'), 0)                      AS euros_sin_determinar
  FROM v_ruta_convocatoria
 WHERE clase IS NOT NULL
 GROUP BY version, nivel1;
```

- [ ] **Step 7: Append the re-created `v_cobertura`** with this script. **Do not type the
  previous body by hand.** The script finds the latest definer before `0027`, copies its
  `CREATE OR REPLACE VIEW v_cobertura …` character for character up to the `;` that closes
  it, and appends the two branches. Save it in your scratchpad as `anadir_cobertura.py` and
  run `uv run python <scratchpad>/anadir_cobertura.py` from the worktree root.

```python
import re
import sys
from pathlib import Path

sys.path.insert(0, ".")
from tests.apoyo.migracion_texto import sin_comentarios  # noqa: E402

MIGRACION = Path("migraciones/0027_ruta_convocatoria.sql")
MARCA = re.compile(r"CREATE\s+(?:OR\s+REPLACE\s+)?VIEW\s+v_cobertura\b", re.IGNORECASE)
ANADIDO = """
-- ------------------------------------------ la ruta de concesión (0027, P5b)
-- `v_metrica_ruta` sólo sirve las convocatorias con ruta de la versión
-- servida; estas dos filas cuentan las que no la tienen, en convocatorias y
-- en euros, sobre la misma población (`v_ruta_convocatoria`).
UNION ALL
SELECT 'concesiones', 'convocatoria sin ruta clasificada', NULL,
       count(*) FILTER (WHERE clase IS NULL)::numeric,
       count(*)::numeric,
       'convocatorias con concesiones vigentes'
  FROM v_ruta_convocatoria
UNION ALL
SELECT 'concesiones', 'dinero de convocatoria sin ruta', NULL,
       coalesce(sum(euros) FILTER (WHERE clase IS NULL), 0),
       coalesce(sum(euros), 0),
       'euros de ayuda_equivalente vigentes'
  FROM v_ruta_convocatoria;
"""

assert not MARCA.search(sin_comentarios(MIGRACION.read_text(encoding="utf-8"))), \
    "0027 ya define v_cobertura: este script sólo se corre una vez"
previas = [
    p for p in sorted(Path("migraciones").glob("*.sql"))
    if p.name < MIGRACION.name and MARCA.search(sin_comentarios(p.read_text(encoding="utf-8")))
]
anterior = previas[-1]
lineas = anterior.read_text(encoding="utf-8").split("\n")
inicio = next(i for i, l in enumerate(lineas) if MARCA.search(sin_comentarios(l)))
for fin in range(inicio, len(lineas)):
    limpia = sin_comentarios(lineas[fin])
    if ";" in limpia:
        columna = limpia.index(";")
        break
else:
    raise SystemExit(f"{anterior.name}: la vista no se cierra con `;`")
cuerpo = "\n".join(lineas[inicio:fin] + [lineas[fin][:columna]])
MIGRACION.write_text(
    MIGRACION.read_text(encoding="utf-8").rstrip("\n") + "\n\n" + cuerpo + ANADIDO,
    encoding="utf-8",
)
print(f"copiado de {anterior.name}: líneas {inicio + 1}..{fin + 1}")
```

  Open the end of `0027` and read it once. The copied body must start with
  `CREATE OR REPLACE VIEW v_cobertura (libro, figura, ventana, numerador, denominador,
  poblacion) AS` and end with the two new branches.

- [ ] **Step 8: Run and check they pass**

Run: `uv run pytest -q tests/db/test_ruta_vistas.py tests/db/test_ruta_convocatoria_texto.py tests/db/test_rutas.py tests/db/test_vistas.py tests/db/test_vistas_esquema.py tests/db/test_metricas_esquema.py tests/db/test_metricas.py tests/db/test_metricas_texto.py tests/bdd/test_metricas.py tests/bdd/test_vistas.py tests/dominio/test_mascara.py tests/db/test_*_texto.py`
Expected: all PASS.

- [ ] **Step 9: Mutation checks**

| test | file | old → new |
|---|---|---|
| `test_una_fila_por_convocatoria_vigente_y_otra_version_no_clasifica` | `0027` | `AND r.version = 'regex-v1'` → `AND r.version IS NOT NULL` |
| `test_el_literal_es_la_version_del_codigo` | `0027` | `AND r.version = 'regex-v1'` → `AND r.version = 'regex-v0'` |
| `test_estado` | `0027` | `coalesce(sum(euros) FILTER (WHERE clase = 'concesion_directa' AND regla = 'R5'), 0)` → the same with `'R2'`. Mutate the euros, not the count: ESTADO has one R2 and one R5 convocatoria, so a count mutant stays green (checked) |
| `test_la_convocatoria_sin_ruta_se_cuenta` | `0027` | `count(*) FILTER (WHERE clase IS NULL)::numeric` → `count(*) FILTER (WHERE clase IS NOT NULL)::numeric` |
| `test_el_cuerpo_anterior_es_el_principio_y_se_anaden_dos_filas` | `0027` | `'retraso negativo'` → `'retraso negativa'`. It is a figure literal of the copied body. If `mutar.py` reports it more than once, pick another figure literal that occurs exactly once **outside comments** |
| `test_ninguna_de_las_dos_define_cobertura[v_metrica_ruta]` | `0027` | `WHERE clase IS NOT NULL` → `WHERE clase IS NOT NULL AND importe IS NOT NULL` (text test only; do not run the DB tests on this mutant) |

Restore each one and confirm `git diff --stat` shows only this task's files.

- [ ] **Step 10: Commit**

```bash
git add migraciones/0027_ruta_convocatoria.sql tests/db/test_ruta_vistas.py \
        tests/db/test_ruta_convocatoria_texto.py tests/db/test_vistas.py \
        tests/db/test_metricas_esquema.py tests/bdd/test_metricas.py \
        tests/bdd/features/unidades/unidad-p7-ninguna-metrica-sin-sus-companeras.feature
# plus the relaxed "last definer" test from Step 1, if any, by its path
git -c user.name=AndresRubio -c user.email=2109109+AndresRubio@users.noreply.github.com commit -m "$(cat <<'EOF'
P5b, tarea 2: v_ruta_convocatoria (una fila por convocatoria con concesiones vigentes, la versión servida es el literal regex-v1 atado a VERSION), v_metrica_ruta (la horquilla por nivel1: las cuatro clases lado a lado en convocatorias y euros, R5 y R6 en su propio par, sin porcentaje) y dos compañeras en v_cobertura, convocatoria sin ruta clasificada y su dinero; el cuerpo anterior de v_cobertura va copiado carácter a carácter y el test busca la migración anterior sin nombrarla

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>
EOF
)"
```

---

### Task 3: `comandos/rutas.py`, the nineteenth entry point

**Files:**
- Create: `src/boe_agent/comandos/rutas.py`.
- Create: `tests/comandos/test_rutas.py`.
- Modify: `tests/apoyo/test_puntos_de_entrada.py`: `NUMEROS` gains `"nineteen": 19`.
- Modify: `AGENTS.md`: the entry-point count and list, and the commands block.

**Interfaces:**
- Consumes: `clasificar_rutas`, `ResultadoRutas` (Task 1); the helpers of `tests/db/test_rutas.py`.
- Produces: `python -m boe_agent.comandos.rutas`, and `rutas._main()` and `rutas._informar(r)`.

- [ ] **Step 1: Check the count.** Run `grep -rn 'if __name__ == "__main__"' src/ | wc -l`.
  Expected: 18. If S6b added an entry point (19), P5b's is the twentieth: use "Twenty" /
  `"twenty": 20` below, and say twentieth in Task 5.

- [ ] **Step 2: Write the failing tests** `tests/comandos/test_rutas.py`

```python
"""El punto de entrada de P5b: `python -m boe_agent.comandos.rutas` (DP5b-6,
criterio P5b-C8 del diseño `2026-09-25-unidad-p5b-ruta-design.md`).

Lo que fija `tests/db/test_rutas.py` es qué escribe `clasificar_rutas`; lo
que fija este fichero es el cableado: quién aplica las migraciones, que la
pasada se confirma, qué se imprime, y que no se imprime ningún reparto ni
ningún porcentaje (la horquilla es de `metricas`, al lado de su error).
"""

from pathlib import Path

import pytest

from boe_agent.comandos import rutas
from boe_agent.db.migraciones import DIRECTORIO_POR_DEFECTO, aplicar
from boe_agent.dominio.clasificador_ruta import VERSION
from boe_agent.dominio.ruta_concesion import CLASES
from tests.apoyo.escaner_red import nombres_de_red_importados
from tests.db.test_rutas import ABIERTA, DIRECTA, GRUPOS, _g
from tests.db.test_vistas import _sembrar_concesiones, _todo

pytestmark = pytest.mark.db


class ConexionQueNoSeCierra:
    """`_main` cierra la conexión que abre; el test sigue leyendo."""

    def __init__(self, conn):
        self._conn = conn

    def __getattr__(self, nombre):
        return getattr(self._conn, nombre)

    def close(self):
        pass


@pytest.fixture
def cli(conexion_bd, monkeypatch):
    monkeypatch.setattr(rutas, "conectar", lambda: ConexionQueNoSeCierra(conexion_bd))
    return conexion_bd


@pytest.fixture
def sembrada(cli):
    aplicar(cli, DIRECTORIO_POR_DEFECTO)
    _sembrar_concesiones(cli, [_g(0, 1, DIRECTA), _g(1, 2, GRUPOS), _g(2, 3, ABIERTA)])
    cli.commit()
    return cli


def test_sobre_una_base_virgen_aplica_las_migraciones(cli, capsys):
    assert _todo(cli, "SELECT to_regclass('ruta_convocatoria')") == [(None,)]
    cli.rollback()
    rutas._main()
    assert _todo(cli, "SELECT count(*) FROM ruta_convocatoria") == [(0,)]
    assert capsys.readouterr().out.splitlines()[0] == (
        f"{VERSION}: 0 convocatorias con concesiones vigentes; 0 nuevas, 0 cambiadas,"
        " 0 sin cambios; 0 filas retenidas sin concesiones vigentes"
    )


def test_clasifica_confirma_e_imprime(sembrada, capsys):
    rutas._main()
    sembrada.rollback()  # lo que `_main` no hubiera confirmado desaparece aquí
    assert _todo(sembrada, "SELECT count(*) FROM ruta_convocatoria") == [(3,)]
    assert capsys.readouterr().out.splitlines() == [
        f"{VERSION}: 3 convocatorias con concesiones vigentes; 3 nuevas, 0 cambiadas,"
        " 0 sin cambios; 0 filas retenidas sin concesiones vigentes",
        "  con más de un título vigente: 0/3  [convocatorias con concesiones vigentes]",
        "  la horquilla y su error medido: python -m boe_agent.comandos.metricas",
    ]


def test_no_imprime_ningun_reparto_ni_porcentaje(sembrada, capsys):
    rutas._main()
    rutas._main()
    salida = capsys.readouterr().out
    assert "%" not in salida
    for clase in CLASES:
        assert clase not in salida


def test_no_importa_nada_de_red():
    codigo = Path(rutas.__file__).read_text(encoding="utf-8")
    assert nombres_de_red_importados(codigo) == []
    assert "boe_agent.red" not in codigo
```

  In `tests/apoyo/test_puntos_de_entrada.py`, add `"nineteen": 19` to `NUMEROS`.

- [ ] **Step 3: Run and check they fail**

Run: `uv run pytest -q tests/comandos/test_rutas.py tests/apoyo/test_puntos_de_entrada.py`
Expected: FAIL with `ImportError: cannot import name 'rutas'`. `test_agents_md_afirma_la_cifra_real`
still passes (18 = eighteen) until Step 4 adds the file.

- [ ] **Step 4: Write** `src/boe_agent/comandos/rutas.py`

```python
"""Punto de entrada que clasifica la ruta de concesión de cada convocatoria (P5b).

    python -m boe_agent.comandos.rutas

Capa `comandos/`: abre la conexión, aplica las migraciones pendientes,
conduce `db.rutas.clasificar_rutas`, confirma e imprime. Lee los títulos de
`concesion` y escribe `ruta_convocatoria`; **no hace ninguna petición**.

Invariantes:
- No imprime ningún reparto por clase ni ningún porcentaje: la horquilla es
  de `comandos/metricas.py`, al lado de su error medido, y una cuota suelta
  aquí sería la cifra única que el dueño descartó (PROGRESS §35, decisión 2).
- Correrlo dos veces seguidas no escribe nada la segunda vez.

Spec: `docs/superpowers/specs/2026-09-25-unidad-p5b-ruta-design.md` (DP5b-6).
"""

from boe_agent.db.conexion import conectar
from boe_agent.db.migraciones import DIRECTORIO_POR_DEFECTO, aplicar
from boe_agent.db.rutas import ResultadoRutas, clasificar_rutas


def _informar(resultado: ResultadoRutas) -> None:
    """Imprime lo que hizo la pasada: cuántas convocatorias, cuántas filas
    nuevas, cambiadas, sin cambios y retenidas, y el par de las que tienen
    más de un título vigente. No toca la base y no sale a la red."""
    varios = resultado.con_varios_titulos
    print(
        f"{resultado.version}: {resultado.convocatorias_vigentes} convocatorias con"
        f" concesiones vigentes; {resultado.nuevas} nuevas, {resultado.cambiadas} cambiadas,"
        f" {resultado.sin_cambios} sin cambios; {resultado.retenidas} filas retenidas sin"
        " concesiones vigentes"
    )
    print(
        f"  con más de un título vigente: {varios.numerador}/{varios.denominador}"
        f"  [{varios.poblacion}]"
    )
    print("  la horquilla y su error medido: python -m boe_agent.comandos.metricas")


def _main() -> None:
    """Aplica las migraciones pendientes, clasifica contra la base de
    `BOE_AGENT_DSN`, confirma e imprime. Cierra siempre la conexión.

    Transacción: dos, como `comandos/convocantes.py`. `aplicar` confirma por
    dentro; la de la clasificación la confirma este script.

    Por qué aplica migraciones: escribe en `ruta_convocatoria`, que es de
    `0027`. Correrlo contra la base de desarrollo congela esa migración, y
    por eso es decisión del dueño, no de quien construye."""
    conn = conectar()
    try:
        aplicar(conn, DIRECTORIO_POR_DEFECTO)
        resultado = clasificar_rutas(conn)
        conn.commit()
        _informar(resultado)
    finally:
        conn.close()


if __name__ == "__main__":
    _main()
```

- [ ] **Step 5: Update `AGENTS.md`**:
  - Replace `**Eighteen entry points**` with `**Nineteen entry points**`.
  - In the list that follows, replace ``and `comandos.evaluar_ruta` (18)`` by
    `` `comandos.evaluar_ruta` (18), `comandos.rutas` (19)``. Match the list's exact
    punctuation, which may be ``, `comandos.evaluar_ruta` (18). Full reasoning``.
  - In the `## Commands` block, add after the `evaluar_ruta` line:

```
uv run python -m boe_agent.comandos.rutas          # P5b: classify every convocatoria's title into ruta_convocatoria (writes; no request)
```

  `rutas` applies migrations, so it does **not** go in the read-only exception sentence.

- [ ] **Step 6: Run and check they pass**

Run: `uv run pytest -q tests/comandos/test_rutas.py tests/apoyo/test_puntos_de_entrada.py`
Expected: all PASS.

- [ ] **Step 7: Mutation checks**

| test | file | old → new |
|---|---|---|
| `test_clasifica_confirma_e_imprime` | `src/boe_agent/comandos/rutas.py` | `conn.commit()` → `conn.rollback()` |
| `test_sobre_una_base_virgen_aplica_las_migraciones` | `src/boe_agent/comandos/rutas.py` | `aplicar(conn, DIRECTORIO_POR_DEFECTO)` → `(lambda *a: None)(conn, DIRECTORIO_POR_DEFECTO)` |
| `test_no_imprime_ningun_reparto_ni_porcentaje` | `src/boe_agent/comandos/rutas.py` | `{varios.numerador}/{varios.denominador}"` → `{varios.numerador}/{varios.denominador} = {varios.porcentaje}%"` |
| `test_agents_md_afirma_la_cifra_real` | `AGENTS.md` | `**Nineteen entry points**` → `**Eighteen entry points**` |

- [ ] **Step 8: Commit**

```bash
git add src/boe_agent/comandos/rutas.py tests/comandos/test_rutas.py \
        tests/apoyo/test_puntos_de_entrada.py AGENTS.md
git -c user.name=AndresRubio -c user.email=2109109+AndresRubio@users.noreply.github.com commit -m "$(cat <<'EOF'
P5b, tarea 3: comandos.rutas, el decimonoveno punto de entrada. Aplica las migraciones, clasifica los títulos, confirma e imprime lo que hizo (nuevas, cambiadas, sin cambios, retenidas y el par de convocatorias con más de un título vigente); ningún reparto ni porcentaje, porque la horquilla es de metricas. Ninguna petición. AGENTS.md dice diecinueve

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>
EOF
)"
```

---

### Task 4: The bracket and its error in `metricas`

**Files:**
- Modify: `src/boe_agent/comandos/metricas.py`: the module docstring, the imports, `VISTAS`,
  `TABLAS_EXIGIDAS`, `LIBROS`, `COLUMNAS`, `NO_COMPUTABLES`, the new `_ETIQUETAS_RUTA`, `_SUBFILAS_DIRECTA`,
  `_par`, `_lineas_error` and `_lineas_ruta`, and `_informar` and `_main`.
- Create: `tests/comandos/test_metricas_ruta.py` (no database).
- Modify: `tests/comandos/test_metricas.py`: `ESPERADO`, `sembrada`, the absences test, and
  two new tests.
- Modify: `tests/bdd/test_metricas.py`: `_entonces_companeras`'s `len(bloques)` count.
- Create: `tests/bdd/features/unidades/unidad-p5b-la-horquilla-nunca-sin-su-error.feature`
  and `tests/bdd/test_ruta.py`.

**Interfaces:**
- Consumes:
  - `v_metrica_ruta` and its column order (Task 2);
  - `clasificar_rutas` (Task 1);
  - `evaluar`, `ORDEN_CLASES`, `VERSION` and `Clasificacion` from `clasificador_ruta`;
  - `cargar_prueba` and `ConjuntoSinEtiquetar` from `ruta_concesion`.
- Produces:
  - `metricas._lineas_ruta(filas: list[tuple], evaluaciones) -> list[str]`;
  - `metricas._lineas_error(evaluaciones) -> list[str]`;
  - `metricas._informar(filas, companeras, evaluaciones)`.

- [ ] **Step 1: Re-read** `src/boe_agent/comandos/metricas.py` in full, as S6b left it. Note
  what S6b changed in `VISTAS`, `NO_COMPUTABLES` and `_informar`, and keep all of it. P5b
  **appends** `v_metrica_ruta` as the **last** element of `VISTAS`, and removes only the
  `no computable: ruta de concesión` element.

- [ ] **Step 2: Write the failing unit tests** `tests/comandos/test_metricas_ruta.py`

```python
"""El bloque de la ruta de `comandos/metricas.py` (unidad P5b, criterio P5b-C7
del diseño `2026-09-25-unidad-p5b-ruta-design.md`), sin base de datos.

- La horquilla: las cuatro clases lado a lado por nivel1, R5 y R6 debajo de
  la directa, pares `n/N` y `e/E`, **ningún `%`**.
- El error medido sale de `evaluar(cargar_prueba())` al ejecutarse: con otro
  clasificador las cifras cambian, así que no están escritas a mano.
- Una versión servida distinta de `VERSION` no imprime ni horquilla ni error.
- Sin error medible, `_main` sale con 2 antes de conectar: la horquilla
  nunca sale sin su error.
"""

from decimal import Decimal

import pytest

from boe_agent.comandos import metricas
from boe_agent.dominio.clasificador_ruta import VERSION, Clasificacion, evaluar
from boe_agent.dominio.ruta_concesion import cargar_prueba


def _fila(nivel1: str, version: str = VERSION, **valores) -> tuple:
    columnas, _ = metricas.COLUMNAS["v_metrica_ruta"]
    base = dict.fromkeys(columnas, 0)
    base.update(version=version, nivel1=nivel1, **valores)
    return ("concesiones", *(base[c] for c in columnas))


ESTADO = _fila(
    "ESTADO",
    convocatorias=3, euros=Decimal("1180.00"),
    convocatorias_concesion_directa=2, euros_concesion_directa=Decimal("180.00"),
    convocatorias_r5=1, euros_r5=Decimal("30.00"),
    convocatorias_sin_determinar=1, euros_sin_determinar=Decimal("1000.00"),
)


@pytest.fixture(scope="module")
def evaluaciones():
    return evaluar(cargar_prueba())


class TestElError:
    def test_por_estrato_con_n(self, evaluaciones):
        lineas = metricas._lineas_error(evaluaciones)
        estado = next(l for l in lineas if l.startswith("      ESTADO (54): "))
        assert "concesion_directa precisión 3/3 · exhaustividad 3/9" in estado
        todos = next(l for l in lineas if l.startswith("      TODOS (174): "))
        assert "concesion_directa precisión 29/29 · exhaustividad 29/43" in todos
        assert "      OTROS: 0 convocatorias en prueba, sin error medido" in lineas

    def test_la_directa_es_un_suelo_y_se_dice_estado(self, evaluaciones):
        ultima = metricas._lineas_error(evaluaciones)[-1]
        assert ultima.startswith("   concesion_directa es un suelo: precisión 29/29")
        assert "exhaustividad 29/43" in ultima
        assert ultima.endswith("en ESTADO, exhaustividad 3/9")

    def test_se_calcula_y_no_se_copia(self):
        nunca_directa = evaluar(
            cargar_prueba(), clasificar=lambda titulo: Clasificacion("sin_determinar", "ninguna")
        )
        ultima = metricas._lineas_error(nunca_directa)[-1]
        assert ultima.startswith("   concesion_directa NO es un suelo: precisión 0/0")
        assert "exhaustividad 0/43" in ultima


class TestLaHorquilla:
    def test_cuatro_rutas_r5_y_r6_aparte_y_ningun_porcentaje(self, evaluaciones):
        lineas = metricas._lineas_ruta([ESTADO], evaluaciones)
        assert all(l.startswith("   ") for l in lineas)
        assert not any("%" in l for l in lineas)
        i = lineas.index("   ESTADO: 3 convocatorias · 1180.00 €")
        assert lineas[i + 1:i + 7] == [
            "      directa (título): 2/3 convocatorias · 180.00/1180.00 €",
            "         de ellas R5, asignaciones fijadas por destinatario: 1/3 convocatorias · 30.00/1180.00 €",
            "         de ellas R6, un destinatario nombrado (inferido, no dicho): 0/3 convocatorias · 0/1180.00 €",
            "      concurrencia_competitiva: 0/3 convocatorias · 0/1180.00 €",
            "      convenio: 0/3 convocatorias · 0/1180.00 €",
            "      sin_determinar: 1/3 convocatorias · 1000.00/1180.00 €",
        ]
        error = next(j for j, l in enumerate(lineas) if l.startswith(f"   error medido de {VERSION}"))
        assert error > i + 6
        assert not any("dicha en el título" in l for l in lineas)

    def test_otra_version_ni_horquilla_ni_error(self, evaluaciones):
        assert metricas._lineas_ruta([_fila("ESTADO", version="regex-v0")], evaluaciones) == [
            f"   la vista sirve regex-v0 y el clasificador del código es {VERSION}:"
            " su error medido no es el de la vista, y la horquilla no se imprime sin él"
        ]

    def test_la_ruta_ya_no_es_no_computable(self):
        assert not any("ruta de concesión" in l for l in metricas.NO_COMPUTABLES)


class TestSinErrorNoHayInforme:
    def test_un_fichero_de_prueba_roto_sale_con_2_antes_de_conectar(self, monkeypatch, capsys):
        def _roto():
            raise ValueError("fichero roto adrede")

        def _no_conectes():
            raise AssertionError("metricas no debe conectar sin su error medido")

        monkeypatch.setattr(metricas, "cargar_prueba", _roto)
        monkeypatch.setattr(metricas, "conectar", _no_conectes)
        with pytest.raises(SystemExit) as info:
            metricas._main()
        assert info.value.code == 2
        captura = capsys.readouterr()
        assert captura.out == ""
        assert f"no se puede medir el error de {VERSION}: fichero roto adrede" in captura.err
```

- [ ] **Step 3: Update the DB report tests** in `tests/comandos/test_metricas.py`:
  - append `("v_metrica_ruta", ("concesiones",)),` as the last element of `ESPERADO`;
  - add `from boe_agent.db.rutas import clasificar_rutas` and call `clasificar_rutas(conn)`
    in `sembrada` right before `conn.commit()`;
  - replace `test_las_cuatro_ausencias_nombradas` with the version below. If S6b changed the
    expected list, keep S6b's list and remove only `"no computable: ruta de concesión"`;
  - add the two new tests.

```python
    def test_las_ausencias_nombradas_y_la_ruta_ya_no(self, sembrada, capsys):
        lineas = _ejecutar(capsys)
        ausencias = [l for l in lineas if l.startswith("no computable: ")]
        assert [a.split(" — ")[0] for a in ausencias] == [
            "no computable: finalidad",
            "no computable: mezcla de procedimientos",
            "no computable: lotes desiertos",
        ]
        assert all(len(a.split(" — ")[1]) > 10 for a in ausencias)
        assert not any("ruta de concesión" in a for a in ausencias)

    def test_la_horquilla_con_su_error_y_despues_sus_companeras(self, sembrada, capsys):
        bloques = _bloques(_ejecutar(capsys))
        bloque = next(b for b in bloques if b[0].startswith("## v_metrica_ruta "))
        (euros,) = _uno(sembrada, "SELECT euros FROM v_metrica_ruta")
        assert bloque[0] == "## v_metrica_ruta [concesiones] (1 filas)"
        assert f"   ESTADO: 1 convocatorias · {euros} €" in bloque
        assert f"      concurrencia_competitiva: 1/1 convocatorias · {euros}/{euros} €" in bloque
        error = next(i for i, l in enumerate(bloque) if l.startswith("   error medido de regex-v1"))
        assert error < bloque.index("compañeras [concesiones]:")
        assert (
            "   convocatoria sin ruta clasificada: 0/1 = 0.000%"
            "  [convocatorias con concesiones vigentes]"
        ) in _companeras(bloque, "concesiones")
```

  In `class TestSoloLee`, add:

```python
    def test_sobre_una_base_sin_0027_sale_con_2_y_nombra_la_ruta(
        self, conexion_bd, monkeypatch, tmp_path, capsys
    ):
        sin_0027 = tmp_path / "migraciones"
        sin_0027.mkdir()
        for fichero in Path(DIRECTORIO_POR_DEFECTO).glob("*.sql"):
            if not fichero.name.startswith("0027"):
                shutil.copy(fichero, sin_0027 / fichero.name)
        aplicar(conexion_bd, sin_0027)
        conexion_bd.commit()
        monkeypatch.setattr(metricas, "conectar", lambda: ConexionQueNoSeCierra(conexion_bd))

        with pytest.raises(SystemExit) as info:
            metricas._main()

        assert info.value.code == 2
        assert "v_metrica_ruta" in capsys.readouterr().err
```

  In `tests/bdd/test_metricas.py`, `_entonces_companeras`: raise `len(bloques) == N` by one
  (to 8 if S6b added no metric view).

- [ ] **Step 4: Write the BDD feature**
  `tests/bdd/features/unidades/unidad-p5b-la-horquilla-nunca-sin-su-error.feature`

```gherkin
Feature: la ruta de concesión se sirve como horquilla, nunca sin su error
  El dueño decidió (PROGRESS §35) que la ruta de concesión no se publica
  como una cuota única de concesión directa. Se publica por nivel1 como una
  horquilla de las cuatro rutas, lado a lado, en convocatorias y en euros,
  en una columna "directa (título)" con dos subfilas: R5, asignaciones
  fijadas por destinatario, y R6, un destinatario nombrado, que el título
  deja inferir pero no dice.

  regex-v1 no se equivoca cuando dice directa, pero se le escapan muchas,
  sobre todo en ESTADO: su cifra de directas es un suelo, y su error medido
  en el conjunto de prueba sale debajo de la horquilla cada vez, calculado
  al ejecutarse.

  Una convocatoria con concesiones vigentes que aún no tiene ruta no
  desaparece: la cuenta `v_cobertura`, y sale entre las compañeras.

  @db
  Scenario: The bracket prints four routes per nivel1 with R5 and R6 apart, the measured error and no share
    Given two ESTADO convocatorias with current grants, one to political groups and one open call, classified, and a LOCAL convocatoria added after the classification
    When the metricas report is printed
    Then the route block prints ESTADO with directa (título) 1/2, of them R5 1/2 and R6 0/2
    And the route block prints the held-out error with ESTADO recall 3/9 and calls the direct count a floor
    And the route block carries no percentage
    And the grants companions after the route block count 1 of 3 convocatorias without a route
```

- [ ] **Step 5: Write the BDD bindings** `tests/bdd/test_ruta.py`

```python
"""Bindings de pytest-bdd para la unidad P5b ("la ruta de concesión se sirve
como horquilla, nunca sin su error"), criterios P5b-C4 y P5b-C7 del diseño
`docs/superpowers/specs/2026-09-25-unidad-p5b-ruta-design.md`.

Como en `tests/bdd/test_metricas.py`: la siembra se escribe aquí, sin los
ayudantes de `tests/db/`, y toda siembra se confirma antes de `_main`.
"""

from decimal import Decimal

import pytest
from pytest_bdd import given, scenarios, then, when

from boe_agent.comandos import metricas
from boe_agent.db.migraciones import DIRECTORIO_POR_DEFECTO, aplicar
from boe_agent.db.rutas import clasificar_rutas

scenarios("features/unidades/unidad-p5b-la-horquilla-nunca-sin-su-error.feature")

SOURCE_URL = "https://fixture/bdd-unidad-p5b"
PARSER_VERSION = "bdd-unidad-p5b"
GRUPOS = "ASIGNACION A LOS GRUPOS POLITICOS MUNICIPALES 2025"
ABIERTA = "CONVOCATORIA DE AYUDAS PARA LA MODERNIZACION DEL COMERCIO"


def _concesion(i: int, id_convocatoria: int, titulo: str, nivel1: str, euros: str) -> dict:
    return {
        "id": 980_000 + i,
        "cod_concesion": f"P5B{980_000 + i}",
        "fecha_concesion": "2025-01-15",
        "fecha_alta": "2025-01-16",
        "nif_beneficiario": "Q2866001G",
        "beneficiario_raw": "BENEFICIARIO SINTETICO",
        "id_persona": 5_543_201,
        "importe": Decimal(euros),
        "ayuda_equivalente": Decimal(euros),
        "ayuda_supera_importe": False,
        "instrumento": 1,
        "instrumento_raw": "SUBVENCION",
        "id_convocatoria": id_convocatoria,
        "numero_convocatoria": f"NC{id_convocatoria}",
        "convocatoria": titulo,
        "descripcion_cooficial": None,
        "nivel1": nivel1,
        "nivel2": "ORGANO DE X",
        "nivel3": "UNIDAD DE Y",
        "codigo_invente": None,
        "url_br": None,
        "tiene_proyecto": False,
        "content_hash": f"{980_000 + i:064x}",
        "fila_hash": f"{980_000 + i:064x}",
        "source_url": SOURCE_URL,
        "parser_version": PARSER_VERSION,
    }


def _insertar(conn, filas: list[dict]) -> None:
    columnas = list(filas[0])
    with conn.cursor() as cur:
        cur.executemany(
            f"INSERT INTO concesion ({', '.join(columnas)})"
            f" VALUES ({', '.join(f'%({c})s' for c in columnas)})",
            filas,
        )


class ConexionQueNoSeCierra:
    """`_main` cierra la conexión que abre; el escenario sigue leyendo."""

    def __init__(self, conn):
        self._conn = conn

    def __getattr__(self, nombre):
        return getattr(self._conn, nombre)

    def close(self):
        pass


def _bloque_ruta(lineas: list[str]) -> list[str]:
    """Las líneas entre la cabecera de `v_metrica_ruta` y sus compañeras."""
    inicio = next(i for i, l in enumerate(lineas) if l.startswith("## v_metrica_ruta "))
    fin = next(i for i in range(inicio + 1, len(lineas)) if lineas[i].startswith("compañeras ["))
    return lineas[inicio + 1:fin]


def _companeras_de_la_ruta(lineas: list[str]) -> list[str]:
    inicio = next(i for i, l in enumerate(lineas) if l.startswith("## v_metrica_ruta "))
    primera = lineas.index("compañeras [concesiones]:", inicio)
    salida = []
    for linea in lineas[primera + 1:]:
        if not linea.startswith("   "):
            break
        salida.append(linea)
    return salida


@pytest.fixture
def conn(conexion_bd):
    aplicar(conexion_bd, DIRECTORIO_POR_DEFECTO)
    return conexion_bd


@given(
    "two ESTADO convocatorias with current grants, one to political groups and one open call,"
    " classified, and a LOCAL convocatoria added after the classification",
    target_fixture="contexto",
)
def _dado(conn):
    _insertar(conn, [
        _concesion(0, 1, GRUPOS, "ESTADO", "30"),
        _concesion(1, 2, ABIERTA, "ESTADO", "70"),
    ])
    clasificar_rutas(conn)
    _insertar(conn, [_concesion(2, 3, ABIERTA, "LOCAL", "5")])
    conn.commit()
    return {"conn": conn}


@when("the metricas report is printed")
def _cuando_informe(contexto, monkeypatch, capsys):
    monkeypatch.setattr(metricas, "conectar", lambda: ConexionQueNoSeCierra(contexto["conn"]))
    metricas._main()
    contexto["lineas"] = capsys.readouterr().out.splitlines()


@then("the route block prints ESTADO with directa (título) 1/2, of them R5 1/2 and R6 0/2")
def _entonces_estado(contexto):
    bloque = _bloque_ruta(contexto["lineas"])
    i = bloque.index("   ESTADO: 2 convocatorias · 100 €")
    assert bloque[i + 1] == "      directa (título): 1/2 convocatorias · 30/100 €"
    assert bloque[i + 2] == "         de ellas R5, asignaciones fijadas por destinatario: 1/2 convocatorias · 30/100 €"
    assert bloque[i + 3] == (
        "         de ellas R6, un destinatario nombrado (inferido, no dicho): 0/2 convocatorias · 0/100 €"
    )


@then(
    "the route block prints the held-out error with ESTADO recall 3/9"
    " and calls the direct count a floor"
)
def _entonces_error(contexto):
    bloque = _bloque_ruta(contexto["lineas"])
    estado = next(l for l in bloque if l.startswith("      ESTADO (54): "))
    assert "concesion_directa precisión 3/3 · exhaustividad 3/9" in estado
    assert any(l.startswith("   concesion_directa es un suelo: ") for l in bloque)


@then("the route block carries no percentage")
def _entonces_sin_porcentaje(contexto):
    assert not any("%" in l for l in _bloque_ruta(contexto["lineas"]))


@then("the grants companions after the route block count 1 of 3 convocatorias without a route")
def _entonces_companera(contexto):
    assert (
        "   convocatoria sin ruta clasificada: 1/3 = 33.333%"
        "  [convocatorias con concesiones vigentes]"
    ) in _companeras_de_la_ruta(contexto["lineas"])
```

- [ ] **Step 6: Run and check they fail**

Run: `uv run pytest -q tests/comandos/test_metricas_ruta.py tests/comandos/test_metricas.py tests/bdd/test_ruta.py tests/bdd/test_metricas.py`
Expected: FAIL. `_lineas_error` and `_lineas_ruta` do not exist, the report has no
`v_metrica_ruta` block, and the ruta `no computable` line is still printed.

- [ ] **Step 7: Implement in** `src/boe_agent/comandos/metricas.py`. Edit by symbol and keep
  S6b's changes:

  1. Module docstring. Change "imprime las siete vistas `v_metrica_*`" to "imprime las vistas
     `v_metrica_*`". After the invariant about `NO_COMPUTABLES`, add this invariant:

```
- `v_metrica_ruta` (P5b) sale como horquilla: por nivel1, las cuatro rutas
  lado a lado en pares `n/N` y `e/E`, R5 y R6 debajo de la directa, **ningún
  porcentaje**, y debajo el error medido de `regex-v1` en el conjunto de
  prueba, calculado al ejecutarse con `evaluar(cargar_prueba())` ANTES de
  conectar: si no se puede calcular, sale con 2 sin imprimir nada.
```

  2. Imports, next to the existing ones:

```python
from boe_agent.dominio.clasificador_ruta import ORDEN_CLASES, VERSION, evaluar
from boe_agent.dominio.ruta_concesion import ConjuntoSinEtiquetar, cargar_prueba
```

  3. `VISTAS`: append `"v_metrica_ruta",` as the last element.
  4. `TABLAS_EXIGIDAS`: add `"v_ruta_convocatoria",` and `"ruta_convocatoria",` to the
     tuple of base relations after `VISTAS +`.
  5. `LIBROS`: add `"v_metrica_ruta": ("concesiones",),`.
  6. `COLUMNAS`: add

```python
    "v_metrica_ruta": (
        ("version", "nivel1", "convocatorias", "euros",
         "convocatorias_concesion_directa", "euros_concesion_directa",
         "convocatorias_r5", "euros_r5", "convocatorias_r6", "euros_r6",
         "convocatorias_concurrencia_competitiva", "euros_concurrencia_competitiva",
         "convocatorias_convenio", "euros_convenio",
         "convocatorias_sin_determinar", "euros_sin_determinar"),
        "array_position(ARRAY['ESTADO', 'AUTONOMICA', 'LOCAL', 'OTROS'], nivel1), nivel1"),
```

  7. `NO_COMPUTABLES`: delete the element that starts `"no computable: ruta de concesión`
     (both its string pieces).
  8. New code, after `_companeras`:

```python
#: El nombre de cada clase en la horquilla. `concesion_directa` incluye R6
#: (un destinatario nombrado), que el título deja inferir pero no dice: por
#: eso la columna es "directa (título)" y nunca "dicha en el título", y R5 y
#: R6 salen como subfilas con sus pares (DP5b-9; decisión del controlador,
#: delegada por el dueño, 2026-09-25).
_ETIQUETAS_RUTA = {
    "concesion_directa": "directa (título)",
    "concurrencia_competitiva": "concurrencia_competitiva",
    "convenio": "convenio",
    "sin_determinar": "sin_determinar",
}

#: Las dos subfilas de `directa (título)`, en este orden: (sufijo de columna
#: de `v_metrica_ruta`, nombre en el informe). Las dos están DENTRO de la
#: directa; no se suman a ella.
_SUBFILAS_DIRECTA = (
    ("r5", "de ellas R5, asignaciones fijadas por destinatario"),
    ("r6", "de ellas R6, un destinatario nombrado (inferido, no dicho)"),
)


def _par(numerador, denominador) -> str:
    """`n/d`, sin porcentaje: la horquilla no lleva ninguno."""
    return f"{numerador}/{denominador}"


def _lineas_error(evaluaciones) -> list[str]:
    """El error medido de `VERSION` en el conjunto de prueba, por estrato:
    las cuatro clases con precisión y exhaustividad en pares, con n; un
    estrato sin filas de prueba lo dice. La última línea dice si la cifra de
    directas es un suelo -- sólo si su precisión es `n/n` con `n > 0` -- con
    su exhaustividad y la de ESTADO.

    Por qué se calcula aquí y no se copia: el dueño pidió el error al lado
    de la horquilla cada vez, sacado del fichero empaquetado al ejecutarse;
    una cifra copiada seguiría ahí el día que dejara de ser verdad."""
    por_estrato = {e.estrato: e for e in evaluaciones}
    todos = por_estrato["TODOS"]
    lineas = [
        f"   error medido de {VERSION} en el conjunto de prueba ({todos.filas} convocatorias"
        " de enero de 2025 etiquetadas por Claude; no es la población de arriba):"
    ]
    for e in evaluaciones:
        if not e.filas:
            lineas.append(f"      {e.estrato}: 0 convocatorias en prueba, sin error medido")
            continue
        partes = [
            f"{clase} precisión {_par(e.precision[clase].numerador, e.precision[clase].denominador)}"
            f" · exhaustividad {_par(e.exhaustividad[clase].numerador, e.exhaustividad[clase].denominador)}"
            for clase in ORDEN_CLASES
        ]
        lineas.append(f"      {e.estrato} ({e.filas}): " + "; ".join(partes))
    p = todos.precision["concesion_directa"]
    r = todos.exhaustividad["concesion_directa"]
    estado = por_estrato["ESTADO"].exhaustividad["concesion_directa"]
    if p.denominador and p.numerador == p.denominador:
        lineas.append(
            f"   concesion_directa es un suelo: precisión {_par(p.numerador, p.denominador)}"
            f" (lo que marca como directa lo es) y exhaustividad {_par(r.numerador, r.denominador)}"
            f" (se le escapan las demás); en ESTADO, exhaustividad"
            f" {_par(estado.numerador, estado.denominador)}"
        )
    else:
        lineas.append(
            f"   concesion_directa NO es un suelo: precisión {_par(p.numerador, p.denominador)}"
            f" y exhaustividad {_par(r.numerador, r.denominador)}; en ESTADO, exhaustividad"
            f" {_par(estado.numerador, estado.denominador)}"
        )
    return lineas


def _lineas_ruta(filas: list[tuple], evaluaciones) -> list[str]:
    """La horquilla de `v_metrica_ruta` y, debajo, su error medido. Si la
    vista sirve otra versión que `VERSION`, una sola línea que lo dice: el
    error medido sería de otro clasificador, y la horquilla no sale sin él.
    Todas las líneas empiezan por tres espacios, como las filas de las demás
    vistas. No toca la base."""
    columnas, _ = COLUMNAS["v_metrica_ruta"]
    versiones = sorted({fila[1] for fila in filas})
    if versiones != [VERSION]:
        return [
            f"   la vista sirve {', '.join(versiones)} y el clasificador del código es {VERSION}:"
            " su error medido no es el de la vista, y la horquilla no se imprime sin él"
        ]
    lineas = [
        f"   ruta de concesión según el título ({VERSION}), por nivel1: convocatorias n/N"
        " · euros e/E, lado a lado; nunca una cuota única"
    ]
    for fila in filas:
        v = dict(zip(columnas, fila[1:]))
        n, e = v["convocatorias"], v["euros"]
        lineas.append(f"   {v['nivel1']}: {n} convocatorias · {e} €")
        for clase in ORDEN_CLASES:
            lineas.append(
                f"      {_ETIQUETAS_RUTA[clase]}: {_par(v[f'convocatorias_{clase}'], n)}"
                f" convocatorias · {_par(v[f'euros_{clase}'], e)} €"
            )
            if clase == "concesion_directa":
                for regla, nombre in _SUBFILAS_DIRECTA:
                    lineas.append(
                        f"         {nombre}: {_par(v[f'convocatorias_{regla}'], n)}"
                        f" convocatorias · {_par(v[f'euros_{regla}'], e)} €"
                    )
    lineas.extend(_lineas_error(evaluaciones))
    return lineas
```

  9. `_informar`: take a third parameter `evaluaciones`, and dispatch the route view to
     `_lineas_ruta` inside the same loop step. The current body's `if not filas_vista: … else:
     …` becomes the code below. Keep any S6b change to the generic branch.

```python
        if not filas_vista:
            print("(sin filas)")
        elif vista == "v_metrica_ruta":
            for linea in _lineas_ruta(filas_vista, evaluaciones):
                print(linea)
        else:
            print(_cabecera_columnas(vista))
            for fila in filas_vista[:MAXIMO_FILAS]:
                print(_fila(vista, fila))
            if len(filas_vista) > MAXIMO_FILAS:
                print(f"   … y {len(filas_vista) - MAXIMO_FILAS} filas más")
```

     Update the signature to `def _informar(filas: dict[str, list[tuple]], companeras:
     list[tuple], evaluaciones) -> None:`. Add one sentence to its docstring: "La ruta sale
     con su error medido debajo, del mismo paso del bucle."

  10. `_main`: make these its first statements, before `conn = conectar()`:

```python
    try:
        evaluaciones = evaluar(cargar_prueba())
    except (ValueError, FileNotFoundError, ConjuntoSinEtiquetar) as exc:
        print(f"no se puede medir el error de {VERSION}: {exc}", file=sys.stderr)
        raise SystemExit(2) from exc
```

      Change the final call to `_informar(filas, companeras, evaluaciones)`. Add to its
      docstring: "El error de `regex-v1` se mide antes de conectar: sin él no hay horquilla, y
      sin horquilla no se abre la base."

- [ ] **Step 8: Run and check they pass**

Run: `uv run pytest -q tests/comandos/test_metricas_ruta.py tests/comandos/test_metricas.py tests/bdd/test_ruta.py tests/bdd/test_metricas.py tests/comandos/test_evaluar_ruta.py tests/dominio/test_clasificador_ruta.py`
Expected: all PASS.

- [ ] **Step 9: Mutation checks** (file: `src/boe_agent/comandos/metricas.py`)

| test | old → new |
|---|---|
| `test_la_directa_es_un_suelo_y_se_dice_estado` | `r = todos.exhaustividad["concesion_directa"]` → `r = todos.precision["concesion_directa"]` |
| `test_se_calcula_y_no_se_copia` | `if p.denominador and p.numerador == p.denominador:` → `if True:` |
| `test_cuatro_rutas_r5_y_r6_aparte_y_ningun_porcentaje` (R5) | `            if clase == "concesion_directa":` → `            if clase == "nunca":` |
| `test_otra_version_ni_horquilla_ni_error` | `    if versiones != [VERSION]:` → `    if False:` |
| `test_un_fichero_de_prueba_roto_sale_con_2_antes_de_conectar` | `    except (ValueError, FileNotFoundError, ConjuntoSinEtiquetar) as exc:` → `    except (FileNotFoundError, ConjuntoSinEtiquetar) as exc:` |
| `test_la_horquilla_con_su_error_y_despues_sus_companeras` | `        elif vista == "v_metrica_ruta":` → `        elif vista == "nunca":` |
| `test_cuatro_rutas_r5_y_r6_aparte_y_ningun_porcentaje` (R6) | `    ("r6", "de ellas R6` → `    ("r5", "de ellas R6` |

- [ ] **Step 10: Commit**

```bash
git add src/boe_agent/comandos/metricas.py tests/comandos/test_metricas_ruta.py \
        tests/comandos/test_metricas.py tests/bdd/test_metricas.py tests/bdd/test_ruta.py \
        tests/bdd/features/unidades/unidad-p5b-la-horquilla-nunca-sin-su-error.feature
git -c user.name=AndresRubio -c user.email=2109109+AndresRubio@users.noreply.github.com commit -m "$(cat <<'EOF'
P5b, tarea 4: metricas imprime v_metrica_ruta como horquilla (por nivel1, las cuatro rutas lado a lado en pares de convocatorias y euros, R5 y R6 como subfilas de «directa (título)», ningún porcentaje) y debajo el error medido de regex-v1 en prueba, calculado al ejecutarse con evaluar(cargar_prueba()) antes de conectar: por estrato con n, la directa llamada suelo sólo mientras su precisión es n/n, y ESTADO 3/9. Una versión servida distinta no imprime horquilla; la línea no computable de la ruta desaparece; una base sin 0027 sale con 2

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>
EOF
)"
```

---

### Task 5: The full suite and the documents

**Files:**
- Modify: `PROGRESS.md`:
  - the `**State:**` paragraph, which gets a P5b parenthetical;
  - the `Test suite:` line;
  - a new section `## 37. Unit P5b — …`, inserted **above** the newest section present at
    build time (S6b's `## 36.` if it exists, otherwise `## 35.`).
- Modify: `docs/superpowers/specs/estado-actual.md`: a P5b row in the `## Built` table and a
  dated note.
- Modify: `docs/superpowers/specs/postproceso/IMPLEMENTATION-ORDER.md`: a dated note under
  `### P5.`.
- Modify: `docs/superpowers/specs/postproceso/03-clasificacion.md`: a dated line under
  `## Current status`.
- Modify: `docs/superpowers/specs/postproceso/04-metricas.md`:
  - a row for `v_metrica_ruta` in the table of the header note;
  - a dated note under `## Award route — grants`.
- Modify: `docs/superpowers/specs/arquitectura.md`: "**eighteen of them**" becomes
  "**nineteen of them**", `comandos.rutas` (19) is added to the list, and a dated note
  follows.
- Modify: `AGENTS.md`: the current-state sentence about migrations.
- Modify: `docs/superpowers/specs/2026-09-25-unidad-p5b-ruta-design.md`: a
  `**Built 2026-MM-DD**` status line under the title.

- [ ] **Step 1: Full suite, fresh, in the foreground** (timeout 600000; split by directory if
  needed, as in Global Constraints):

Run: `uv run pytest -q`
Expected: all pass. The count is the Task 1 baseline plus the tests this unit added. Record
the exact line; the documents below quote it. If anything fails, fix it before writing
documents.

- [ ] **Step 2: Check the diff against `main`.**
  - `git diff main --stat` touches only this plan's files.
  - `git diff main -- migraciones/` shows **only** the new `0027_ruta_convocatoria.sql`.
  - `grep -rn "ruta de concesión — gated" src/` returns nothing.

- [ ] **Step 3: Write `PROGRESS.md` §37.** Insert it immediately above the newest `## 3N.`
  heading, followed by `---` as between the other sections. Use the facts below. The suite
  numbers are the ones Step 1 printed.

```markdown
## 37. Unit P5b — "The award route, stored and served as a bracket". Built <date>

**What.** `regex-v1`'s route for every convocatoria with current grants is stored per version, and
`metricas` prints it as the bracket the owner chose (§35, decisions 1 and 2): per `nivel1`, the
four routes side by side in convocatorias and euros, R5 and R6 as sub-rows of "directa (título)", the held-out error underneath,
computed at runtime. Never a single direct-award share.
Design: [`2026-09-25-unidad-p5b-ruta-design.md`](docs/superpowers/specs/2026-09-25-unidad-p5b-ruta-design.md).
Plan: [`2026-09-25-unidad-p5b-ruta.md`](docs/superpowers/plans/2026-09-25-unidad-p5b-ruta.md).

**Built:**
- Migration `0027` (**written, unapplied on 5433**):
  - `ruta_convocatoria`, keyed by `(id_convocatoria, version)`, with a CHECK on `clase`
    bound to `CLASES` by a text test;
  - `v_ruta_convocatoria`, whose served version is the literal `regex-v1`, bound to
    `VERSION`;
  - `v_metrica_ruta`, wide, with `libro` first, no percentage, and R5 and R6 pairs inside
    the direct pair;
  - two `v_cobertura` rows, `convocatoria sin ruta clasificada` and its money. The previous
    body is copied character for character, and the text test finds the previous definer
    without naming it.
- `db/rutas.clasificar_rutas`: a second pass writes nothing (`xmin` is unchanged); a changed
  title rewrites its row only; a row whose convocatoria lost its current grants is kept.
- `comandos.rutas`, the <nineteenth> entry point. It writes and applies migrations, makes no
  request, and prints no share.
- `metricas`: the bracket, the error block, the version-mismatch line. The ruta
  `no computable` line is gone. **On a base without `0027`, `metricas` exits 2.**

**Expected on 5433 once the owner runs `rutas`** (the design's §1 preview, read-only on
2026-09-25; the SQL path has not been run there): ESTADO 114 convocatorias, directa 9 (R5 1),
convenio 0, competitiva 62, sin_determinar 43 (€170.3M of €294.1M); AUTONOMICA 317, 16 (1), 37,
138, 126; LOCAL 684, 280 (123), 138, 124, 142; OTROS 20, 0, 1, 18, 1. OTROS has no measured
error (0 held-out rows).

**For the owner:**
1. Run `python -m boe_agent.comandos.rutas` on 5433? It applies and freezes `0026` and
   `0027` there. Until then `metricas` exits 2 on 5433.
2. *(Decided 2026-09-25 by the controller, at the owner's delegation: the column is "directa
   (título)", with R5 and R6, one named recipient, inferred rather than stated, as sub-rows.)*

**Tests.** Full suite **<N> passed**, <D> deselected, <X> xfailed (<baseline> before this unit).
```

  Replace each `<…>` with the value measured in this build: the date, the entry-point ordinal
  from Task 3 Step 1, and the Step 1 counts. After the edit,
  `grep -n "<date>\|<N>\|<nineteenth>" PROGRESS.md` must return nothing.

  In the `**State:**` paragraph, append after the last parenthetical:
  `*(<date>: **unit P5b built** — `regex-v1`'s route stored per version in `ruta_convocatoria`
  and served by `metricas` as a per-`nivel1` bracket of the four routes, R5 and R6 as sub-rows, with the
  held-out error computed at runtime beneath it; `rutas` is the <nineteenth> entry point;
  migration `0027` **written, unapplied on 5433**. §37.)*`

  Update the `Test suite:` line: put the new count first, with "(<date>, with P5b, §37 — <k>
  tests added; …" in front of the existing history.

- [ ] **Step 4: Update the specs:**
  - `estado-actual.md`: add a row after P5's:
    `| P5b | the award route, stored and served as a bracket | migration `0027`: `ruta_convocatoria`, `v_ruta_convocatoria`, `v_metrica_ruta`, two `v_cobertura` rows; `db/rutas.py`; `comandos/rutas.py` (<nineteenth> entry point, writes, no request); the bracket and its held-out error in `comandos/metricas.py` |`.
    Add below the existing 2026-09-25 notes:
    `> *<date>: P5b is built (`PROGRESS.md` §37). `0027` is unapplied on 5433; running `rutas` there is the owner's call, and until then `metricas` exits 2 on 5433.*`
  - `IMPLEMENTATION-ORDER.md`, under `### P5.` after the last italic note:
    `*Built <date> as unit P5b (`PROGRESS.md` §37): step 4 of [03](03-clasificacion.md) is done — `ruta_convocatoria` stores the route per version, and `v_metrica_ruta` serves the bracket; `0027` unapplied on 5433.*`
  - `03-clasificacion.md`, `## Current status`, a new paragraph:
    `*<date> (unit P5b): step 4 is built. `ruta_convocatoria` holds `clase`, `regla`, `metodo`, `version` and `clasificado_en` per `(id_convocatoria, version)` — the roadmap's `ruta_concesion`, `metodo_clasificacion` and `version_clasificador` under those names. `metricas` prints the four routes per stratum with `regex-v1`'s held-out error beneath, never one share. The publication rule above holds: no bare percentage. `PROGRESS.md` §37.*`
  - `04-metricas.md`: add the row
    `| `v_metrica_ruta` | one row per (version, nivel1) with classified convocatorias | `version, nivel1, convocatorias, euros`, then `convocatorias_<clase>, euros_<clase>` for the four classes, with `convocatorias_r5/euros_r5` and `convocatorias_r6/euros_r6` inside `concesion_directa` |`
    to the header table. Under `## Award route — grants`, add:
    `*Note <date> (P5b): built — `v_metrica_ruta` (`0027`), printed by `metricas` as a bracket per `nivel1` with `regex-v1`'s held-out error beneath, computed at runtime; the unclassified are `v_cobertura`'s `convocatoria sin ruta clasificada` and its money. The `no computable:` line is gone. Never a single direct-award share (the owner, `PROGRESS.md` §35).*`
  - `arquitectura.md`:
    - change `**eighteen of them**` to `**nineteen of them**`;
    - replace `` `comandos.evaluar_ruta` (18, read-only, applies no migration, opens no connection).``
      with `` `comandos.evaluar_ruta` (18, read-only, applies no migration, opens no connection), `comandos.rutas` (19, writes `ruta_convocatoria`, applies migrations, makes no request).``;
    - add a note: `> *<date>, P5b: this paragraph read "**eighteen of them**" until unit P5b added `comandos.rutas` (19).*`
  - `AGENTS.md`: in the first paragraph, after the sentence that ends `so **0001–0025 are
    frozen** and the next migration is …`, make the text say what is true at build time:
    `0026` (S6b) and `0027` (P5b) are written and unapplied on 5433, and the next migration is
    `0028`. Keep S6b's wording if S6b already edited this sentence; only add P5b's part.
  - The design doc: under the title, add
    `**Built <date>** (`PROGRESS.md` §37). `0027` unapplied on 5433.`

  Use the same ordinal (nineteenth or twentieth) everywhere, as fixed in Task 3.

- [ ] **Step 5: Re-run the doc-bound tests**

Run: `uv run pytest -q tests/apoyo/test_puntos_de_entrada.py`
Expected: PASS. Then run `grep -rn "Eighteen entry points\|eighteen of them" AGENTS.md docs/superpowers/specs/arquitectura.md`.
Expected: no match, except inside the dated notes that record the old wording.

- [ ] **Step 6: Commit**

```bash
git add PROGRESS.md AGENTS.md docs/superpowers/specs/estado-actual.md \
        docs/superpowers/specs/postproceso/IMPLEMENTATION-ORDER.md \
        docs/superpowers/specs/postproceso/03-clasificacion.md \
        docs/superpowers/specs/postproceso/04-metricas.md \
        docs/superpowers/specs/arquitectura.md \
        docs/superpowers/specs/2026-09-25-unidad-p5b-ruta-design.md
git -c user.name=AndresRubio -c user.email=2109109+AndresRubio@users.noreply.github.com commit -m "$(cat <<'EOF'
P5b, documentos: PROGRESS §37 (qué se construyó, lo que 5433 mostrará cuando el dueño corra rutas, y la pregunta abierta: correr rutas en 5433, que congela 0026 y 0027; R6 sale como subfila por decisión del controlador), estado-actual, IMPLEMENTATION-ORDER, 03 y 04 de postproceso, arquitectura (diecinueve puntos de entrada) y AGENTS; 0027 escrita, sin aplicar en 5433

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>
EOF
)"
```

---

## Criteria → tasks

| criterion (design §4) | task |
|---|---|
| P5b-C1 the table, a fifth class refused, versions coexist, CHECK = `CLASES` | 1 |
| P5b-C2 the writer: equal to `clasificar`, idempotent (`xmin`), a changed title, rows retained | 1 |
| P5b-C3 `v_ruta_convocatoria` serves `regex-v1` only, and the literal = `VERSION` | 2 |
| P5b-C4 the exact bracket; R5 and R6 inside and apart; the unclassified in the companions | 2 |
| P5b-C5 the `v_cobertura` prefix, found at test time, plus exactly two rows | 2 |
| P5b-C6 every enumeration updated | 2 (views), 4 (report) |
| P5b-C7 the bracket and its runtime error, no `%`, the version-mismatch line, the ruta `no computable` gone | 4 |
| P5b-C8 the nineteenth entry point, in `AGENTS.md`, with no network import | 3 |
