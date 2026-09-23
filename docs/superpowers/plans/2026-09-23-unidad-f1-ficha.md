# Plan — Unit F1, "The entity dossier" (2026-09-23)

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development
> (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use
> checkbox (`- [ ]`) syntax for tracking.

**Goal:** `python -m boe_agent.comandos.ficha <NIF | texto>` prints one recipient's grants
and contracts in two blocks that are never summed, then every ledger-wide `v_cobertura` row
and the swept periods, applying no migration and writing nothing.

**Architecture:** three layers, no migration. `dominio/entrada_ficha.py` classifies the
input (NIF / masked / text); `db/lectura.leer_varias` reads many queries in one
`REPEATABLE READ READ ONLY` snapshot; `db/ficha.py` resolves the entity and returns a frozen
`Ficha`; `comandos/ficha.py` (entry point seventeen) prints it through
`cobertura.informar`.

**Tech stack:** Python 3.12, psycopg 3, pytest + testcontainers (`db` marker), pytest-bdd.
`uv` only.

Design: `docs/superpowers/specs/2026-09-23-unidad-f1-ficha-design.md` (criteria F1-C1…C13,
§5). Five tasks, strictly in order; each depends on the previous commit.

## Global constraints

- Every task: failing tests first; **one mutation per criterion**, observed red, restored
  **byte-identical** (`git diff --stat` empty for the source file afterwards), re-run green.
  macOS BSD `sed -i` can no-op silently: a run that stays green after a mutation must be
  re-checked by `git diff` before it is believed.
- Commit by **explicit path**, never `git add -A`, with identity
  `-c user.name=AndresRubio -c user.email=2109109+AndresRubio@users.noreply.github.com` and
  the trailer exactly `Co-Authored-By: Claude Fable 5.1 <noreply@anthropic.com>` — not your
  own model name. Commit messages in Spanish, in the house style of `git log`.
- **No live requests. No writes to 5433.** `BOE_AGENT_DSN` must not point at 5433 while
  tests run; the suite uses testcontainers. Task 5's acceptance runs are read-only against
  5433 by construction (the command applies nothing).
- **No migration** is written in this unit. `migraciones/` must show no diff.
- Runtime dependencies stay `httpx` and `psycopg[binary]`.
- Money: grants `ayuda_equivalente`, contracts `importe_adjudicacion`. **Never read or
  aggregate `importe`** (`tests/guardas/test_importe_no_se_agrega.py` scans `src/`).
- Spanish docstrings in house order: what · raises · Transacción · No sale a la red · Por qué.
  Domain names in Spanish, never translated.
- Nothing under `db/` or `dominio/` imports `comandos/`.

## File map

| file | action | responsibility |
|---|---|---|
| `src/boe_agent/dominio/entrada_ficha.py` | create | classify the input: `Nif` / `Enmascarado` / `Texto` |
| `tests/dominio/test_entrada_ficha.py` | create | F1-C1, F1-C2 |
| `src/boe_agent/db/lectura.py` | modify | add `leer_varias` (one snapshot) |
| `tests/db/test_lectura.py` | create | F1-C8 |
| `src/boe_agent/db/ficha.py` | create | `resolver`, `leer_ficha`, the dataclasses |
| `tests/db/test_ficha.py` | create | F1-C3 (data), C4, C5, C6, C7 (data), C13 |
| `src/boe_agent/comandos/ficha.py` | create | entry point seventeen: exits and printing |
| `tests/comandos/test_ficha.py` | create | F1-C3 (printed), C7, C9, C10, C11, exit codes |
| `tests/bdd/features/unidades/unidad-f1-dos-libros-nunca-una-suma.feature` | create | F1-C12 |
| `tests/bdd/test_ficha.py` | create | the feature's steps |
| `tests/apoyo/test_puntos_de_entrada.py` | modify | `"seventeen": 17` |
| `AGENTS.md` | modify | seventeen entry points, command line, read-only list |
| `PROGRESS.md`, `docs/superpowers/specs/estado-actual.md`, `docs/superpowers/specs/arquitectura.md` | modify | Task 5 |

---

### Task 1: `dominio/entrada_ficha.py` — what the user typed

**Files:**
- Create: `src/boe_agent/dominio/entrada_ficha.py`
- Test: `tests/dominio/test_entrada_ficha.py`

**Interfaces:**
- Consumes: `boe_agent.dominio.nif` (`DNI`, `NIE`, `CIF`, `K`, `L`, `M` compiled patterns),
  `boe_agent.dominio.mascara.contiene_mascara(valor: str) -> bool`.
- Produces: frozen dataclasses `Nif(valor: str)`, `Enmascarado()`, `Texto(valor: str)`, and
  `clasificar(texto: str) -> Nif | Enmascarado | Texto` (raises `ValueError` on empty or
  whitespace-only input).

- [ ] **Step 1: Write the failing tests**

```python
"""Tests de `boe_agent.dominio.entrada_ficha`: qué escribió quien pide una
ficha. Criterios F1-C1 y F1-C2 del diseño
(`docs/superpowers/specs/2026-09-23-unidad-f1-ficha-design.md` §2.1, §5).

Offline: ni base ni red. Lo que defienden: que lo enmascarado se reconoce
ANTES que cualquier forma de NIF y antes de cualquier búsqueda, y que un NIF
escrito de cualquier manera llega normalizado.
"""

import pytest

from boe_agent.dominio.entrada_ficha import Enmascarado, Nif, Texto, clasificar


class TestLoEnmascaradoNoTieneFicha:
    @pytest.mark.parametrize(
        "entrada",
        [
            "****0891*",  # la forma del BOE medida en 5433
            "*1234*",
            "****1234* NOMBRE APELLIDO",  # un nombre de BDNS pegado tal cual
            "  ****0891*  ",
            "fundaci*",  # un comodín: la búsqueda no lo usa, y se rechaza igual
        ],
    )
    def test_cualquier_asterisco_es_enmascarado(self, entrada):
        assert clasificar(entrada) == Enmascarado()

    def test_la_mascara_se_mira_antes_que_la_forma_de_nif(self):
        # Sin asterisco sería un CIF válido; con él no puede llegar a serlo.
        assert clasificar("Q2866001G*") == Enmascarado()


class TestUnNifLlegaNormalizado:
    @pytest.mark.parametrize(
        "entrada",
        ["Q2866001G", " q2866001g ", "Q 2866001 G", "q2866001G"],
    )
    def test_un_cif_escrito_de_cualquier_manera(self, entrada):
        assert clasificar(entrada) == Nif("Q2866001G")

    @pytest.mark.parametrize(
        "entrada, esperado",
        [
            ("12345678z", "12345678Z"),  # forma de DNI
            ("x1234567l", "X1234567L"),  # forma de NIE
            ("A78053147", "A78053147"),
        ],
    )
    def test_toda_forma_publicada_es_nif(self, entrada, esperado):
        assert clasificar(entrada) == Nif(esperado)


class TestLoDemasEsTexto:
    @pytest.mark.parametrize(
        "entrada, esperado",
        [
            ("cruz roja", "cruz roja"),
            ("  fundacion  ", "fundacion"),
            ("Q2866001", "Q2866001"),  # le falta el dígito de control: no es forma de NIF
        ],
    )
    def test_texto_recortado(self, entrada, esperado):
        assert clasificar(entrada) == Texto(esperado)

    @pytest.mark.parametrize("entrada", ["", "   "])
    def test_vacio_lanza(self, entrada):
        with pytest.raises(ValueError):
            clasificar(entrada)
```

- [ ] **Step 2: Run to verify they fail**

Run: `uv run pytest tests/dominio/test_entrada_ficha.py -q`
Expected: collection error, `ModuleNotFoundError: No module named 'boe_agent.dominio.entrada_ficha'`.

- [ ] **Step 3: Implement**

```python
"""Qué escribió quien pide una ficha: un NIF, algo enmascarado o un texto.

Capa `dominio/`: sólo stdlib y las dos hojas que ya definen lo que aquí se
reconoce -- `dominio/nif.py` (las formas de NIF) y `dominio/mascara.py` (el
carácter de máscara). Ni abre nada ni sale a la red.

Invariantes:
- Lo enmascarado se reconoce ANTES que cualquier forma de NIF y antes de
  cualquier búsqueda: `****0891*` no llega a los patrones y
  `****1234* NOMBRE APELLIDO` no llega a `buscar_entidades`.
- Un `*` en cualquier posición es `Enmascarado`, también un comodín como
  `fundaci*`: la búsqueda no usa comodines, y el mensaje del comando nombra
  las dos lecturas.
- Nunca se desenmascara ni se intenta completar un NIF.

Spec: `docs/superpowers/specs/2026-09-23-unidad-f1-ficha-design.md` §2.1.
"""

from __future__ import annotations

from dataclasses import dataclass

from boe_agent.dominio import nif as formas
from boe_agent.dominio.mascara import contiene_mascara


@dataclass(frozen=True)
class Nif:
    """Una entrada con forma de NIF publicado, sin espacios y en mayúsculas."""

    valor: str


@dataclass(frozen=True)
class Enmascarado:
    """Una entrada con `*`: no identifica a nadie y no se busca."""


@dataclass(frozen=True)
class Texto:
    """Todo lo demás: un nombre que se busca, recortado de espacios."""

    valor: str


#: Las seis formas de `dominio/nif.py`, en su orden allí.
_FORMAS = (formas.DNI, formas.NIE, formas.CIF, formas.K, formas.L, formas.M)


def clasificar(texto: str) -> Nif | Enmascarado | Texto:
    """Clasifica lo que el usuario escribió. Lanza `ValueError` si `texto`
    queda vacío tras `strip()`. No sale a la red.

    Por qué la máscara va primero: un NIF enmascarado no identifica a una
    persona -- una misma máscara cubre a varios autónomos -- y agrupar por él
    sería perfilar personas físicas. Mirarla después de las formas de NIF
    dejaría que un día una forma nueva la aceptara."""
    recortado = texto.strip()
    if not recortado:
        raise ValueError("la entrada de la ficha no puede estar vacía")
    if contiene_mascara(recortado):
        return Enmascarado()
    compacto = "".join(recortado.split()).upper()
    if any(forma.match(compacto) for forma in _FORMAS):
        return Nif(compacto)
    return Texto(recortado)
```

- [ ] **Step 4: Run to verify they pass**

Run: `uv run pytest tests/dominio/test_entrada_ficha.py -q`
Expected: all pass.

- [ ] **Step 5: Mutations (each observed red, then restored byte-identical)**

- F1-C1: move the `if contiene_mascara(...)` block below the NIF check → `test_la_mascara_se_mira_antes_que_la_forma_de_nif` still passes (no pattern accepts `*`), so ALSO try replacing `contiene_mascara(recortado)` with `recortado.startswith("*")` → `fundaci*` and `Q2866001G*` go red.
- F1-C2: drop `.upper()` → the lowercase cases go red.
- Drop `"".join(recortado.split())` (use `recortado`) → `"Q 2866001 G"` goes red.

- [ ] **Step 6: Commit**

```bash
git -c user.name=AndresRubio -c user.email=2109109+AndresRubio@users.noreply.github.com commit \
  src/boe_agent/dominio/entrada_ficha.py tests/dominio/test_entrada_ficha.py \
  -m "F1, tarea 1: \`dominio/entrada_ficha.py\` clasifica lo que se pide: un \`*\` en cualquier posición es \`Enmascarado\` antes de mirar ninguna forma de NIF, un NIF llega sin espacios y en mayúsculas, y lo demás es texto" \
  -m "Co-Authored-By: Claude Fable 5.1 <noreply@anthropic.com>"
```

(New files must be `git add`ed by path first: `git add src/boe_agent/dominio/entrada_ficha.py tests/dominio/test_entrada_ficha.py`.)

---

### Task 2: `db/lectura.leer_varias` — one snapshot

**Files:**
- Modify: `src/boe_agent/db/lectura.py` (append after `leer`; update the module docstring's
  second paragraph to name `comandos/ficha.py` as the one that needed a single snapshot)
- Test: `tests/db/test_lectura.py` (create; `leer` has no test file of its own today)

**Interfaces:**
- Consumes: `boe_agent.db.migraciones.exigir_tablas(conn, tablas)`.
- Produces: `leer_varias(conn: psycopg.Connection, *, tablas: Sequence[str],
  consultas: Mapping[str, tuple[str, Sequence | Mapping | None]]) -> dict[str, list[tuple]]`.
  Raises `ValueError` on `autocommit=True` or on a connection whose
  `info.transaction_status` is not `IDLE`; raises `EsquemaIncompleto` unwrapped.

- [ ] **Step 1: Write the failing tests**

```python
"""Tests de `boe_agent.db.lectura.leer_varias`: varias consultas, una sola
instantánea. Criterio F1-C8 del diseño
(`docs/superpowers/specs/2026-09-23-unidad-f1-ficha-design.md` §2.2, §5).
"""

import psycopg
import pytest
from psycopg.pq import TransactionStatus

from boe_agent.db.lectura import leer_varias
from boe_agent.db.migraciones import DIRECTORIO_POR_DEFECTO, EsquemaIncompleto, aplicar

pytestmark = pytest.mark.db


@pytest.fixture
def conn(conexion_bd):
    aplicar(conexion_bd, DIRECTORIO_POR_DEFECTO)
    conexion_bd.commit()
    return conexion_bd


class TestUnaSolaInstantanea:
    def test_lee_en_repeatable_read_y_solo_lectura(self, conn):
        filas = leer_varias(
            conn,
            tablas=("concesion",),
            consultas={
                "aislamiento": ("SHOW transaction_isolation", None),
                "solo_lectura": ("SHOW transaction_read_only", None),
            },
        )
        assert filas == {"aislamiento": [("repeatable read",)], "solo_lectura": [("on",)]}

    def test_deja_la_conexion_sin_transaccion(self, conn):
        leer_varias(conn, tablas=("concesion",), consultas={"uno": ("SELECT 1", None)})
        assert conn.info.transaction_status == TransactionStatus.IDLE

    def test_deshace_tambien_cuando_lanza(self, conn):
        with pytest.raises(psycopg.errors.UndefinedColumn):
            leer_varias(
                conn, tablas=("concesion",), consultas={"mal": ("SELECT no_existe FROM concesion", None)}
            )
        assert conn.info.transaction_status == TransactionStatus.IDLE

    def test_una_escritura_confirmada_entre_dos_consultas_no_se_ve(self, conn, conexion_bd):
        conn.execute("CREATE TABLE prueba_instantanea (x int)")
        conn.commit()
        otra = psycopg.connect(conexion_bd.info.dsn, autocommit=True)

        class ConsultasQueEscribenEnMedio(dict):
            """Al pedir la segunda consulta, otra conexión ya ha confirmado una fila."""

            def items(self):
                primera, segunda = list(super().items())
                yield primera
                otra.execute("INSERT INTO prueba_instantanea VALUES (1)")
                yield segunda

        try:
            resultado = leer_varias(
                conn,
                tablas=("prueba_instantanea",),
                consultas=ConsultasQueEscribenEnMedio(
                    antes=("SELECT count(*) FROM prueba_instantanea", None),
                    despues=("SELECT count(*) FROM prueba_instantanea", None),
                ),
            )
            assert resultado == {"antes": [(0,)], "despues": [(0,)]}
            # Y fuera de la lectura la fila sí está: la escritura ocurrió.
            assert conn.execute("SELECT count(*) FROM prueba_instantanea").fetchone() == (1,)
            conn.rollback()
        finally:
            otra.close()


class TestLoQueRechaza:
    def test_rechaza_autocommit(self, conn):
        conn.autocommit = True
        try:
            with pytest.raises(ValueError):
                leer_varias(conn, tablas=(), consultas={"uno": ("SELECT 1", None)})
        finally:
            conn.autocommit = False

    def test_rechaza_una_transaccion_abierta(self, conn):
        conn.execute("SELECT 1")
        with pytest.raises(ValueError):
            leer_varias(conn, tablas=(), consultas={"uno": ("SELECT 1", None)})
        conn.rollback()

    def test_esquema_incompleto_sin_envolver_y_sin_transaccion(self, conn):
        with pytest.raises(EsquemaIncompleto):
            leer_varias(conn, tablas=("no_existe",), consultas={"uno": ("SELECT 1", None)})
        assert conn.info.transaction_status == TransactionStatus.IDLE
```

The interleaved-write test relies on `leer_varias` iterating `consultas.items()` exactly
once, in order — state it in the docstring.

- [ ] **Step 2: Run to verify they fail**

Run: `uv run pytest tests/db/test_lectura.py -q`
Expected: `ImportError: cannot import name 'leer_varias'`.

- [ ] **Step 3: Implement (append to `src/boe_agent/db/lectura.py`)**

```python
from collections.abc import Mapping

from psycopg.pq import TransactionStatus


def leer_varias(
    conn: psycopg.Connection,
    *,
    tablas: Sequence[str],
    consultas: Mapping[str, tuple[str, Sequence | Mapping | None]],
) -> dict[str, list[tuple]]:
    """Ejecuta `consultas` (nombre -> `(consulta, parametros)`, recorridas
    una sola vez y en su orden con `.items()`) dentro de UNA transacción
    `REPEATABLE READ, READ ONLY` y devuelve `{nombre: filas}`. Comprueba
    `tablas` con `exigir_tablas` dentro de esa misma transacción, antes de
    la primera consulta. No cierra `conn`. No sale a la red.

    Lanza `ValueError` si `conn` está en `autocommit` o ya tiene una
    transacción abierta: `SET TRANSACTION` sólo vale como primera sentencia
    de una transacción, y en `autocommit` no hay transacción que fijar.
    Lanza `EsquemaIncompleto` (sin envolverla) si falta alguna tabla.

    Transacción: la abre esta función y la deshace con `rollback()` al
    salir, también cuando lanza -- no cambia nada, así que no confirma nada.

    Por qué: `leer` deshace tras cada consulta, así que N llamadas ven N
    estados. Una ficha son muchas consultas, y si una proyección confirma
    entre dos de ellas, los totales y las compañeras describirían datos
    distintos: una cifra publicada junto a un denominador de otro estado."""
    if conn.autocommit:
        raise ValueError("leer_varias necesita autocommit=False: no hay instantánea que fijar")
    if conn.info.transaction_status != TransactionStatus.IDLE:
        raise ValueError(
            "leer_varias necesita una conexión sin transacción abierta:"
            " SET TRANSACTION sólo vale como primera sentencia"
        )
    try:
        with conn.cursor() as cur:
            cur.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
        exigir_tablas(conn, tablas)
        resultados: dict[str, list[tuple]] = {}
        with conn.cursor() as cur:
            for nombre, (consulta, parametros) in consultas.items():
                cur.execute(consulta, parametros)
                resultados[nombre] = cur.fetchall()
        return resultados
    finally:
        conn.rollback()
```

Place the two new imports with the existing ones at the top of the module (`Mapping` next to
`Sequence`; `TransactionStatus` after `import psycopg`).

- [ ] **Step 4: Run to verify they pass**

Run: `uv run pytest tests/db/test_lectura.py -q`
Expected: all pass (needs Docker).

- [ ] **Step 5: Mutations**

- Delete the `SET TRANSACTION` line → the isolation test and the interleaved-write test go red.
- Change `REPEATABLE READ` to `READ COMMITTED` → the interleaved-write test goes red (`despues` sees 1).
- Remove `conn.rollback()` from `finally` → both "sin transacción" tests go red.
- Remove the `transaction_status` check → `test_rechaza_una_transaccion_abierta` goes red.

- [ ] **Step 6: Commit**

```bash
git add tests/db/test_lectura.py
git -c user.name=AndresRubio -c user.email=2109109+AndresRubio@users.noreply.github.com commit \
  src/boe_agent/db/lectura.py tests/db/test_lectura.py \
  -m "F1, tarea 2: \`leer_varias\` lee muchas consultas en una sola instantánea REPEATABLE READ de sólo lectura: una fila confirmada por otra conexión entre dos consultas no se ve, y la conexión sale siempre sin transacción" \
  -m "Co-Authored-By: Claude Fable 5.1 <noreply@anthropic.com>"
```

---

### Task 3: `db/ficha.py` — resolve and read

**Files:**
- Create: `src/boe_agent/db/ficha.py`
- Test: `tests/db/test_ficha.py`

**Interfaces:**
- Consumes: `leer`, `leer_varias` (Task 2); `Nif`, `Texto` (Task 1);
  `EsquemaIncompleto`; the SQL function `buscar_entidades(text)`;
  `boe_agent.db.entidades.proyectar_entidades(conn)` in tests only.
- Produces (Task 4 relies on every name):
  - `TABLAS_EXIGIDAS: tuple[str, ...]`, `FUNCIONES_EXIGIDAS: tuple[str, ...]`,
    `MAXIMO_CANDIDATAS = 20`, `FIGURAS_DE_PERIODO = ("ventanas del mes barridas", "completitud del sumario")`
  - `Unica(clave: str)`, `Candidatas(filas: tuple[tuple, ...], total: int)` — each fila is
    `(clave, nombre_preferido, grafias_coincidentes, veces_coincidentes)` — `Ninguna()`
  - `Cabecera(clave: str, nombre_preferido: str | None, tipo_entidad: str | None)`
  - `BloqueConcesiones(n: int, ayuda_equivalente: Decimal, desde: date | None, hasta: date | None, por_convocante: tuple[tuple, ...], por_convocatoria: tuple[tuple, ...])`
    — `por_convocante` rows `(nivel1, nivel2, nivel3, n, ayuda_equivalente)`,
    `por_convocatoria` rows `(id_convocatoria, convocatoria, n, ayuda_equivalente)`
  - `BloqueContratos(nif: str, n: int, importe_adjudicacion: Decimal, anuncios: int, por_organo: tuple[tuple, ...], por_anuncio: tuple[tuple, ...])`
    — `por_organo` rows `(nif_organo, organo_raw, n, importe_adjudicacion)`,
    `por_anuncio` rows `(documento_id, lote, importe_adjudicacion)`
  - `NoAplica(motivo: str = "sin NIF, el BOE sólo se cruza por NIF")`
  - `Ficha(cabecera, grafias_concesiones: tuple[tuple[str, int], ...], grafias_boe: tuple[tuple[str, int], ...], concesiones: BloqueConcesiones, contratos: BloqueContratos | NoAplica, companeras: tuple[tuple, ...], periodo: tuple[tuple, ...])`
    with property `vacia -> bool`. `companeras` and `periodo` rows are `v_cobertura`'s six
    columns in order `(libro, figura, ventana, numerador, denominador, poblacion)` — the
    shape `cobertura.informar` takes.
  - `resolver(conn, entrada: Nif | Texto) -> Unica | Candidatas | Ninguna`
  - `leer_ficha(conn, clave: str, *, tablas: Sequence[str] = TABLAS_EXIGIDAS) -> Ficha`

- [ ] **Step 1: Write the failing tests**

```python
"""Tests de `boe_agent.db.ficha`: la ficha de una entidad, leída en una sola
instantánea. Criterios F1-C3 (los datos), C4, C5, C6, C7 (los datos) y C13
del diseño (`docs/superpowers/specs/2026-09-23-unidad-f1-ficha-design.md`
§2.3, §5).

## La población

Todo sembrado, nada copiado de 5433: en la base de desarrollo ninguna
entidad está en los dos libros, así que "dos totales y ninguna suma" sólo es
falsable sobre filas sembradas. Cada entidad sembrada lleva su propio
`id_persona`: con uno compartido, `proyectar_entidades` repartiría las filas
sin NIF entre NIF distintos y el test mediría otra cosa. Las siembras se
CONFIRMAN antes de leer, porque `leer_varias` rechaza una transacción abierta.

Las cantidades son distintivas a propósito (1234.56, 7000.00) para que su
suma, 8234.56, no pueda aparecer por casualidad.
"""

from decimal import Decimal

import pytest

from boe_agent.db import entidades, ficha
from boe_agent.db.migraciones import DIRECTORIO_POR_DEFECTO, aplicar
from boe_agent.dominio.entrada_ficha import Nif, Texto
from tests.db.test_vistas import _sembrar_concesiones, _sembrar_contratos

pytestmark = pytest.mark.db

NIF_AMBOS = "A08435356"  # concesiones y contratos
NIF_SOLO_BOE = "A78053147"  # sólo contratos, sin fila en entidad
NIF_OTRA = "B12345674"


def _concesion(i: int, **cambios) -> dict:
    """Una concesión vigente con id, hashes y cod propios: `_sembrar_concesiones`
    numera desde 0 en cada llamada, así que la numeración va aquí."""
    base = {
        "id": 910_000 + i,
        "cod_concesion": f"F{910_000 + i}",
        "content_hash": f"{910_000 + i:064x}",
        "fila_hash": f"{910_000 + i:064x}",
    }
    base.update(cambios)
    return base


def _contrato(i: int, **cambios) -> dict:
    base = {"documento_id": f"BOE-B-2025-{91_000 + i}", "fila_hash": f"{91_000 + i:064x}"}
    base.update(cambios)
    return base


@pytest.fixture
def conn(conexion_bd):
    aplicar(conexion_bd, DIRECTORIO_POR_DEFECTO)
    conexion_bd.commit()
    return conexion_bd


@pytest.fixture
def sembrada(conn):
    """Una entidad en los dos libros, otra sólo en concesiones, un contrato
    con el NIF en minúsculas y una entidad `idp:` sin NIF."""
    _sembrar_concesiones(
        conn,
        [
            _concesion(0, nif_beneficiario=NIF_AMBOS, id_persona=1001,
                       beneficiario_raw=f"{NIF_AMBOS} EMPRESA DE PRUEBA SA",
                       ayuda_equivalente=Decimal("1000.00"), importe=Decimal("1000.00"),
                       nivel1="ESTADO", nivel2="MINISTERIO A", nivel3="DG A",
                       id_convocatoria=11, convocatoria="CONVOCATORIA ONCE",
                       fecha_concesion="2025-01-10"),
            _concesion(1, nif_beneficiario=NIF_AMBOS, id_persona=1001,
                       beneficiario_raw=f"{NIF_AMBOS} EMPRESA DE PRUEBA SA",
                       ayuda_equivalente=Decimal("234.56"), importe=Decimal("234.56"),
                       nivel1="LOCAL", nivel2="AYUNTAMIENTO B", nivel3="AYUNTAMIENTO B",
                       id_convocatoria=12, convocatoria="CONVOCATORIA DOCE",
                       fecha_concesion="2025-01-20"),
            _concesion(2, nif_beneficiario=NIF_OTRA, id_persona=1002,
                       beneficiario_raw=f"{NIF_OTRA} OTRA ENTIDAD",
                       ayuda_equivalente=Decimal("50.00"), importe=Decimal("50.00")),
            _concesion(3, nif_beneficiario=None, id_persona=1003,
                       beneficiario_raw="ASOCIACION SIN NIF",
                       ayuda_equivalente=Decimal("75.00"), importe=Decimal("75.00")),
        ],
    )
    _sembrar_contratos(
        conn,
        [
            _contrato(0, nif_adjudicatario=NIF_AMBOS, adjudicatario_raw="EMPRESA DE PRUEBA, S.A.",
                      importe_adjudicacion=Decimal("4000.00"), lote="1"),
            _contrato(1, nif_adjudicatario=NIF_AMBOS.lower(), adjudicatario_raw="Empresa de Prueba SA",
                      importe_adjudicacion=Decimal("3000.00"), lote=None),
            _contrato(2, nif_adjudicatario=NIF_SOLO_BOE, adjudicatario_raw="SOLO BOE, S.A.U",
                      importe_adjudicacion=Decimal("2157000.00")),
        ],
    )
    entidades.proyectar_entidades(conn)
    conn.commit()
    return conn


class TestDosTotalesNuncaUnaSuma:
    def test_cada_libro_trae_su_total(self, sembrada):
        f = ficha.leer_ficha(sembrada, f"nif:{NIF_AMBOS}")
        assert (f.concesiones.n, f.concesiones.ayuda_equivalente) == (2, Decimal("1234.56"))
        assert (f.contratos.n, f.contratos.importe_adjudicacion) == (2, Decimal("7000.00"))

    def test_ningun_campo_guarda_la_suma(self, sembrada):
        f = ficha.leer_ficha(sembrada, f"nif:{NIF_AMBOS}")
        suma = Decimal("8234.56")

        def valores(objeto):
            if hasattr(objeto, "__dataclass_fields__"):
                for nombre in objeto.__dataclass_fields__:
                    yield from valores(getattr(objeto, nombre))
            elif isinstance(objeto, tuple):
                for v in objeto:
                    yield from valores(v)
            else:
                yield objeto

        assert suma not in list(valores(f))


class TestResolver:
    def test_un_nif_no_consulta_nada(self):
        assert ficha.resolver(None, Nif("Q2866001G")) == ficha.Unica("nif:Q2866001G")

    def test_cero_una_y_varias(self, sembrada):
        assert ficha.resolver(sembrada, Texto("zorzalera")) == ficha.Ninguna()
        assert ficha.resolver(sembrada, Texto("otra entidad")) == ficha.Unica(f"nif:{NIF_OTRA}")

    def test_varias_nunca_elige(self, conn):
        _sembrar_concesiones(
            conn,
            [
                _concesion(i, nif_beneficiario=nif, id_persona=2000 + i,
                           beneficiario_raw=f"{nif} FUNDACION ZORZALERA {i}")
                for i, nif in enumerate(["A08435356", "B12345674", "Q2866001G"])
            ],
        )
        entidades.proyectar_entidades(conn)
        conn.commit()
        r = ficha.resolver(conn, Texto("zorzalera"))
        assert isinstance(r, ficha.Candidatas)
        assert r.total == 3 and len(r.filas) == 3
        assert {fila[0] for fila in r.filas} == {"nif:A08435356", "nif:B12345674", "nif:Q2866001G"}

    def test_mas_de_veinte_se_cortan_y_la_cuenta_es_la_verdadera(self, conn):
        nifs = [f"B{n:07d}{'ABCDEFGHIJ'[n % 10]}" for n in range(1_000_000, 1_000_025)]
        _sembrar_concesiones(
            conn,
            [
                _concesion(i, nif_beneficiario=nif, id_persona=3000 + i,
                           beneficiario_raw=f"{nif} COOPERATIVA ZORZALERA")
                for i, nif in enumerate(nifs)
            ],
        )
        entidades.proyectar_entidades(conn)
        conn.commit()
        r = ficha.resolver(conn, Texto("zorzalera"))
        assert r.total == 25 and len(r.filas) == ficha.MAXIMO_CANDIDATAS == 20
```

The `B…` NIFs in the last test must pass the
`concesion` NIF CHECK; if one is refused, build them from the CIF pattern
`^[A-HJ-NP-SUVW][0-9]{7}[0-9A-J]$` (the check digit is not validated).

```python
class TestUnaEntidadSinNif:
    def test_no_aplica_y_no_consulta_contratos(self, sembrada, monkeypatch):
        vistas = []
        original = ficha.leer_varias

        def espia(conn, *, tablas, consultas):
            vistas.extend(consultas.keys())
            return original(conn, tablas=tablas, consultas=consultas)

        monkeypatch.setattr(ficha, "leer_varias", espia)
        f = ficha.leer_ficha(sembrada, "idp:1003")
        assert f.contratos == ficha.NoAplica()
        assert f.concesiones.n == 1
        assert not any(nombre.startswith("contratos") or nombre == "grafias_boe" for nombre in vistas)


class TestContratos:
    def test_un_nif_en_minusculas_en_el_boe_aparece(self, sembrada):
        f = ficha.leer_ficha(sembrada, f"nif:{NIF_AMBOS}")
        assert {fila[0] for fila in f.contratos.por_anuncio} == {"BOE-B-2025-91000", "BOE-B-2025-91001"}

    def test_solo_contratos_tiene_ficha(self, sembrada):
        assert ficha.resolver(sembrada, Nif(NIF_SOLO_BOE)) == ficha.Unica(f"nif:{NIF_SOLO_BOE}")
        f = ficha.leer_ficha(sembrada, f"nif:{NIF_SOLO_BOE}")
        assert f.cabecera == ficha.Cabecera(f"nif:{NIF_SOLO_BOE}", None, None)
        assert f.concesiones.n == 0
        assert (f.contratos.n, f.contratos.importe_adjudicacion) == (1, Decimal("2157000.00"))
        assert f.grafias_boe == (("SOLO BOE, S.A.U", 1),)
        assert not f.vacia

    def test_ningun_libro(self, sembrada):
        assert ficha.leer_ficha(sembrada, "nif:Q2866001G").vacia


class TestLasConcesionesSonLasDeLaDimension:
    def test_una_fila_sin_nif_con_el_id_persona_de_un_nif_es_de_ese_nif(self, conn):
        _sembrar_concesiones(
            conn,
            [
                _concesion(0, nif_beneficiario=NIF_OTRA, id_persona=4001,
                           beneficiario_raw=f"{NIF_OTRA} OTRA ENTIDAD",
                           ayuda_equivalente=Decimal("10.00"), importe=Decimal("10.00")),
                _concesion(1, nif_beneficiario=None, id_persona=4001,
                           beneficiario_raw="OTRA ENTIDAD",
                           ayuda_equivalente=Decimal("5.00"), importe=Decimal("5.00")),
            ],
        )
        entidades.proyectar_entidades(conn)
        conn.commit()
        f = ficha.leer_ficha(conn, f"nif:{NIF_OTRA}")
        assert (f.concesiones.n, f.concesiones.ayuda_equivalente) == (2, Decimal("15.00"))

    def test_la_cuenta_de_cada_ficha_es_la_suma_de_sus_veces(self, sembrada):
        claves = [fila[0] for fila in sembrada.execute("SELECT clave FROM entidad").fetchall()]
        sembrada.rollback()
        assert claves
        for clave in claves:
            veces = sembrada.execute(
                "SELECT coalesce(sum(veces), 0) FROM entidad_nombre WHERE entidad_clave = %s",
                (clave,),
            ).fetchone()[0]
            sembrada.rollback()
            assert ficha.leer_ficha(sembrada, clave).concesiones.n == veces, clave


class TestLasCompanerasYElPeriodo:
    def test_toda_fila_sin_ventana_y_solo_ellas(self, sembrada):
        esperadas = sembrada.execute(
            "SELECT libro, figura, ventana, numerador, denominador, poblacion"
            " FROM v_cobertura WHERE ventana IS NULL ORDER BY libro, figura"
        ).fetchall()
        sembrada.rollback()
        f = ficha.leer_ficha(sembrada, f"nif:{NIF_AMBOS}")
        assert list(f.companeras) == esperadas
        assert {fila[0] for fila in f.companeras} == {"concesiones", "contratos"}

    def test_el_periodo_son_las_filas_con_ventana_de_sus_dos_figuras(self, sembrada):
        f = ficha.leer_ficha(sembrada, f"nif:{NIF_AMBOS}")
        assert all(fila[1] in ficha.FIGURAS_DE_PERIODO and fila[2] is not None for fila in f.periodo)
```

- [ ] **Step 2: Run to verify they fail**

Run: `uv run pytest tests/db/test_ficha.py -q`
Expected: `ImportError: cannot import name 'ficha' from 'boe_agent.db'` (module missing).

- [ ] **Step 3: Implement `src/boe_agent/db/ficha.py`**

```python
"""La ficha de una entidad: lo que recibió en concesiones y lo que ganó en
contratos, en dos bloques que no se suman nunca, más las filas de
`v_cobertura` de los dos libros, todo leído en la misma instantánea.

Capa `db/`: recibe una conexión abierta, lee y devuelve dataclasses
congeladas. No abre ni cierra la conexión, no aplica ninguna migración, no
escribe nada, no sale a la red y no importa nada de `comandos/`.

Invariantes:
- Ningún campo de `Ficha` guarda una cifra calculada con los dos libros.
- El dinero de concesiones es `ayuda_equivalente` y el de contratos
  `importe_adjudicacion`; `importe` no se lee.
- Una concesión es de una `clave` por la misma regla con la que
  `db/entidades.py::_resolver` construye la dimensión (diseño §2.3.1):
  así la cuenta de una ficha es la suma de las `veces` de sus grafías.
- Un contrato es de un NIF si `upper(nif_adjudicatario)` lo es: el
  parser del BOE no pasa el NIF a mayúsculas.
- Una entidad `idp:` no tiene bloque de contratos (`NoAplica`) y no se
  lanza ninguna consulta a `contrato` por ella.
- Las compañeras y el periodo son filas de `v_cobertura` tal cual; esta
  ficha no define ninguna cifra de cobertura propia.

Spec: `docs/superpowers/specs/2026-09-23-unidad-f1-ficha-design.md` §2.3.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

import psycopg

from boe_agent.db.lectura import leer, leer_varias
from boe_agent.db.migraciones import EsquemaIncompleto
from boe_agent.dominio.entrada_ficha import Nif, Texto

#: Las relaciones que lee la ficha. `comandos/ficha.py` les suma las de
#: `comandos/cobertura.py`, porque `v_cobertura` lee muchas más.
TABLAS_EXIGIDAS = ("entidad", "entidad_nombre", "concesion", "contrato", "v_cobertura")

#: `exigir_tablas` sólo mira relaciones: una base migrada hasta `0017`
#: tiene todas las tablas y no la función, y sin esto el primer `SELECT`
#: fallaría con `UndefinedFunction` en vez de decir qué falta.
FUNCIONES_EXIGIDAS = ("buscar_entidades(text)",)

CONSULTA_FUNCIONES_AUSENTES = (
    "SELECT f FROM unnest(%s::text[]) WITH ORDINALITY AS u(f, orden)"
    " WHERE to_regprocedure(f) IS NULL ORDER BY orden"
)

MAXIMO_CANDIDATAS = 20

#: Las dos figuras de `v_cobertura` que dicen qué días se miraron.
FIGURAS_DE_PERIODO = ("ventanas del mes barridas", "completitud del sumario")


@dataclass(frozen=True)
class Unica:
    clave: str


@dataclass(frozen=True)
class Candidatas:
    filas: tuple[tuple, ...]
    total: int


@dataclass(frozen=True)
class Ninguna:
    pass


@dataclass(frozen=True)
class Cabecera:
    clave: str
    nombre_preferido: str | None
    tipo_entidad: str | None


@dataclass(frozen=True)
class BloqueConcesiones:
    n: int
    ayuda_equivalente: Decimal
    desde: date | None
    hasta: date | None
    por_convocante: tuple[tuple, ...]
    por_convocatoria: tuple[tuple, ...]


@dataclass(frozen=True)
class BloqueContratos:
    nif: str
    n: int
    importe_adjudicacion: Decimal
    anuncios: int
    por_organo: tuple[tuple, ...]
    por_anuncio: tuple[tuple, ...]


@dataclass(frozen=True)
class NoAplica:
    motivo: str = "sin NIF, el BOE sólo se cruza por NIF"


@dataclass(frozen=True)
class Ficha:
    cabecera: Cabecera
    grafias_concesiones: tuple[tuple[str, int], ...]
    grafias_boe: tuple[tuple[str, int], ...]
    concesiones: BloqueConcesiones
    contratos: BloqueContratos | NoAplica
    companeras: tuple[tuple, ...]
    periodo: tuple[tuple, ...]

    @property
    def vacia(self) -> bool:
        """Ningún libro tiene filas para esta clave."""
        sin_contratos = isinstance(self.contratos, NoAplica) or self.contratos.n == 0
        return self.concesiones.n == 0 and sin_contratos


#: Las concesiones vigentes de `%(clave)s`, por la regla de
#: `db/entidades.py::_resolver`: con NIF, la del NIF; sin él, la del menor
#: NIF visto con su `id_persona` en `concesion` vigente; si no hay, la de la
#: entidad almacenada con ese `id_persona`; si tampoco, `idp:`. Los dos
#: `LEFT JOIN` no multiplican filas: `nif_de_idp` agrupa por `id_persona` y
#: `entidad.id_persona` es único (`entidad_id_persona_unico`).
_PROPIAS = """
WITH nif_de_idp AS (
    SELECT id_persona, min(nif_beneficiario) AS nif
    FROM concesion
    WHERE valid_to IS NULL AND nif_beneficiario IS NOT NULL
    GROUP BY id_persona
),
propias AS (
    SELECT c.*
    FROM concesion c
    LEFT JOIN nif_de_idp p
      ON c.nif_beneficiario IS NULL AND p.id_persona = c.id_persona
    LEFT JOIN entidad e
      ON c.nif_beneficiario IS NULL AND e.id_persona = c.id_persona AND e.nif IS NOT NULL
    WHERE c.valid_to IS NULL
      AND CASE
            WHEN c.nif_beneficiario IS NOT NULL THEN 'nif:' || c.nif_beneficiario
            WHEN p.nif IS NOT NULL THEN 'nif:' || p.nif
            WHEN e.nif IS NOT NULL THEN 'nif:' || e.nif
            ELSE 'idp:' || c.id_persona
          END = %(clave)s
)
"""

_CONSULTAS_COMUNES = {
    "cabecera": (
        "SELECT clave, nombre_preferido, tipo_entidad FROM entidad WHERE clave = %(clave)s"
    ),
    "grafias_concesiones": (
        "SELECT nombre_raw, veces FROM entidad_nombre"
        " WHERE entidad_clave = %(clave)s AND veces > 0 ORDER BY veces DESC, nombre_raw"
    ),
    "concesiones": _PROPIAS + (
        "SELECT count(*), coalesce(sum(ayuda_equivalente), 0),"
        " min(fecha_concesion), max(fecha_concesion) FROM propias"
    ),
    "por_convocante": _PROPIAS + (
        "SELECT nivel1, nivel2, nivel3, count(*), sum(ayuda_equivalente) FROM propias"
        " GROUP BY nivel1, nivel2, nivel3 ORDER BY 5 DESC, 1, 2, 3"
    ),
    "por_convocatoria": _PROPIAS + (
        "SELECT id_convocatoria, convocatoria, count(*), sum(ayuda_equivalente) FROM propias"
        " GROUP BY id_convocatoria, convocatoria ORDER BY 4 DESC, 1"
    ),
    "companeras": (
        "SELECT libro, figura, ventana, numerador, denominador, poblacion FROM v_cobertura"
        " WHERE ventana IS NULL ORDER BY libro, figura"
    ),
    "periodo": (
        "SELECT libro, figura, ventana, numerador, denominador, poblacion FROM v_cobertura"
        " WHERE ventana IS NOT NULL AND figura = ANY(%(figuras)s) ORDER BY libro, ventana"
    ),
}

_DEL_NIF = "FROM contrato WHERE valid_to IS NULL AND upper(nif_adjudicatario) = %(nif)s"

_CONSULTAS_DE_CONTRATOS = {
    "grafias_boe": (
        f"SELECT adjudicatario_raw, count(*) {_DEL_NIF}"
        " GROUP BY adjudicatario_raw ORDER BY 2 DESC, 1"
    ),
    "contratos": (
        "SELECT count(*), coalesce(sum(importe_adjudicacion), 0), count(DISTINCT documento_id)"
        f" {_DEL_NIF}"
    ),
    "contratos_por_organo": (
        f"SELECT nif_organo, organo_raw, count(*), sum(importe_adjudicacion) {_DEL_NIF}"
        " GROUP BY nif_organo, organo_raw ORDER BY 4 DESC, 1, 2"
    ),
    "contratos_por_anuncio": (
        f"SELECT documento_id, lote, importe_adjudicacion {_DEL_NIF}"
        " ORDER BY importe_adjudicacion DESC, documento_id, lote"
    ),
}


def resolver(conn: psycopg.Connection | None, entrada: Nif | Texto) -> Unica | Candidatas | Ninguna:
    """De lo que se pidió a una clave, a una lista de candidatas o a nada.
    Un `Nif` se resuelve sin consultar (una clave `nif:` que sólo tenga
    contratos no tiene fila en `entidad` y aun así tiene ficha); un `Texto`
    pasa por `buscar_entidades`. Lanza `EsquemaIncompleto` si falta una
    tabla o la función. No sale a la red.

    Transacción: la de `leer`, deshecha tras cada lectura.

    Por qué nunca elige: con varias coincidencias, quedarse con la primera
    sería publicar la ficha de alguien que el usuario no pidió."""
    if isinstance(entrada, Nif):
        return Unica(f"nif:{entrada.valor}")
    ausentes = leer(
        conn,
        tablas=TABLAS_EXIGIDAS,
        consulta=CONSULTA_FUNCIONES_AUSENTES,
        parametros=(list(FUNCIONES_EXIGIDAS),),
    )
    if ausentes:
        nombres = ", ".join(fila[0] for fila in ausentes)
        raise EsquemaIncompleto(f"faltan las funciones de búsqueda: {nombres} (migración 0018)")
    filas = leer(
        conn,
        tablas=TABLAS_EXIGIDAS,
        consulta=(
            "SELECT clave, nombre_preferido, grafias_coincidentes, veces_coincidentes"
            " FROM buscar_entidades(%s) ORDER BY veces_coincidentes DESC, clave"
        ),
        parametros=(entrada.valor,),
    )
    if not filas:
        return Ninguna()
    if len(filas) == 1:
        return Unica(filas[0][0])
    return Candidatas(tuple(filas[:MAXIMO_CANDIDATAS]), len(filas))


def leer_ficha(
    conn: psycopg.Connection, clave: str, *, tablas: Sequence[str] = TABLAS_EXIGIDAS
) -> Ficha:
    """Lee la ficha de `clave` (`nif:X` o `idp:N`) en una sola instantánea
    con `leer_varias`. Lanza `EsquemaIncompleto` si falta alguna de
    `tablas`. No sale a la red.

    Transacción: la de `leer_varias`, `REPEATABLE READ` y deshecha al salir.

    Por qué una sola instantánea: los totales y las compañeras tienen que
    describir el mismo estado de la base."""
    nif = clave.removeprefix("nif:") if clave.startswith("nif:") else None
    parametros = {"clave": clave, "nif": nif, "figuras": list(FIGURAS_DE_PERIODO)}
    consultas = dict(_CONSULTAS_COMUNES)
    if nif is not None:
        consultas.update(_CONSULTAS_DE_CONTRATOS)
    filas = leer_varias(
        conn,
        tablas=tablas,
        consultas={
            nombre: (sql, parametros if "%(" in sql else None)
            for nombre, sql in consultas.items()
        },
    )

    cabecera = filas["cabecera"]
    n, euros, desde, hasta = filas["concesiones"][0]
    contratos: BloqueContratos | NoAplica = NoAplica()
    if nif is not None:
        m, importe, anuncios = filas["contratos"][0]
        contratos = BloqueContratos(
            nif, m, importe, anuncios,
            tuple(filas["contratos_por_organo"]), tuple(filas["contratos_por_anuncio"]),
        )
    return Ficha(
        cabecera=Cabecera(clave, *cabecera[0][1:]) if cabecera else Cabecera(clave, None, None),
        grafias_concesiones=tuple(filas["grafias_concesiones"]),
        grafias_boe=tuple(filas.get("grafias_boe", ())),
        concesiones=BloqueConcesiones(
            n, euros, desde, hasta,
            tuple(filas["por_convocante"]), tuple(filas["por_convocatoria"]),
        ),
        contratos=contratos,
        companeras=tuple(filas["companeras"]),
        periodo=tuple(filas["periodo"]),
    )
```

A query without placeholders gets `None`, not the dict: psycopg is not asked to reconcile
parameters with a text that names none. Queries that name only some keys of the dict are
fine — psycopg reads the keys the text names.

- [ ] **Step 4: Run to verify they pass**

Run: `uv run pytest tests/db/test_ficha.py tests/guardas/test_importe_no_se_agrega.py -q`
Expected: all pass.

- [ ] **Step 5: Mutations**

- F1-C3: add `total: Decimal = Decimal(0)` to `Ficha` and set it to
  `euros + contratos.importe_adjudicacion` → `test_ningun_campo_guarda_la_suma` red.
- F1-C4: in `resolver`, replace `return Candidatas(...)` with `return Unica(filas[0][0])` → `test_varias_nunca_elige` red.
- F1-C5: always `consultas.update(_CONSULTAS_DE_CONTRATOS)` → `test_no_aplica_y_no_consulta_contratos` red.
- F1-C6: `upper(nif_adjudicatario)` → `nif_adjudicatario` in `_DEL_NIF` → `test_un_nif_en_minusculas_en_el_boe_aparece` red.
- F1-C7: make `resolver` look a `Nif` up in `entidad` and return `Ninguna` without a row → `test_solo_contratos_tiene_ficha` red on its first assertion.
- F1-C13: replace the `CASE … END = %(clave)s` with `c.nif_beneficiario = %(nif)s OR (c.nif_beneficiario IS NULL AND 'idp:' || c.id_persona = %(clave)s)` → the two tests of `TestLasConcesionesSonLasDeLaDimension` red.

- [ ] **Step 6: Commit**

```bash
git add src/boe_agent/db/ficha.py tests/db/test_ficha.py
git -c user.name=AndresRubio -c user.email=2109109+AndresRubio@users.noreply.github.com commit \
  src/boe_agent/db/ficha.py tests/db/test_ficha.py \
  -m "F1, tarea 3: \`db/ficha.py\` resuelve un NIF sin consultar y un texto por \`buscar_entidades\` sin elegir nunca, y lee en una instantánea dos bloques sin campo común: las concesiones por la regla de la dimensión (la cuenta es la suma de sus \`veces\`), los contratos por \`upper(nif_adjudicatario)\`, y nada del BOE para una \`idp:\`" \
  -m "Co-Authored-By: Claude Fable 5.1 <noreply@anthropic.com>"
```

---

### Task 4: `comandos/ficha.py` — entry point seventeen, the feature

**Files:**
- Create: `src/boe_agent/comandos/ficha.py`
- Create: `tests/comandos/test_ficha.py`
- Create: `tests/bdd/features/unidades/unidad-f1-dos-libros-nunca-una-suma.feature`
- Create: `tests/bdd/test_ficha.py`
- Modify: `tests/apoyo/test_puntos_de_entrada.py` (`NUMEROS` gains `"seventeen": 17`)
- Modify: `AGENTS.md` — `**Sixteen entry points**` → `**Seventeen entry points**`; the list
  gains `` `comandos.ficha` (17) `` after `` `comandos.cola` (16) ``; the command block gains
  `uv run python -m boe_agent.comandos.ficha "cruz roja"  # one recipient: grants and contracts, never summed, read-only`
  after the `metricas` line; the sentence "except `--completitud`, `conciliacion`,
  `cobertura`, `retrasos`, `buscar`, `metricas` and `cola estado`" gains `ficha`.

**Interfaces:**
- Consumes: everything Task 3 produces; `clasificar`, `Enmascarado` (Task 1);
  `boe_agent.comandos.cobertura.informar(filas)` and `cobertura.TABLAS_EXIGIDAS`;
  `boe_agent.db.conexion.conectar()`.
- Produces: `_main()`, `informar(f: Ficha) -> None`, constants `USO`, `MENSAJE_ENMASCARADO`,
  `NOTA_SIN_COINCIDENCIAS`, `AVISO`, `MAXIMO_FILAS = 20`, `ANCHO_TEXTO = 100`,
  `TABLAS_EXIGIDAS`.

- [ ] **Step 1: Write the failing command tests `tests/comandos/test_ficha.py`**

```python
"""El punto de entrada de sólo lectura de F1: `python -m boe_agent.comandos.ficha`.

Criterios F1-C3 (lo impreso), C7, C9, C10 y C11 del diseño
(`docs/superpowers/specs/2026-09-23-unidad-f1-ficha-design.md` §2.4, §5).
La población es la de `tests/db/test_ficha.py`, sembrada con su fixture.
"""

import shutil
from pathlib import Path

import pytest

from boe_agent.comandos import ficha as comando
from boe_agent.db import entidades
from boe_agent.db.migraciones import DIRECTORIO_POR_DEFECTO, aplicar
# `conn` y `sembrada` son fixtures: importarlas las registra en este módulo.
from tests.db.test_ficha import NIF_AMBOS, NIF_SOLO_BOE, _concesion, conn, sembrada  # noqa: F401
from tests.db.test_vistas import _sembrar_concesiones

pytestmark = pytest.mark.db


class ConexionQueNoSeCierra:
    def __init__(self, conn):
        self._conn = conn

    def __getattr__(self, nombre):
        return getattr(self._conn, nombre)

    def close(self):
        pass


def _ejecutar(monkeypatch, capsys, conn, *argumentos) -> tuple[int, list[str], str]:
    monkeypatch.setattr("sys.argv", ["ficha", *argumentos])
    if conn is not None:
        monkeypatch.setattr(comando, "conectar", lambda: ConexionQueNoSeCierra(conn))
    codigo = 0
    try:
        comando._main()
    except SystemExit as salida:
        codigo = salida.code
    capturado = capsys.readouterr()
    return codigo, capturado.out.splitlines(), capturado.err


def _no_conectes():
    raise AssertionError("este camino no debe conectar")


class TestSinConectar:
    def test_sin_argumento_sale_con_2(self, monkeypatch, capsys):
        monkeypatch.setattr(comando, "conectar", _no_conectes)
        codigo, salida, error = _ejecutar(monkeypatch, capsys, None)
        assert codigo == 2 and "uso:" in error and salida == []

    @pytest.mark.parametrize("entrada", ["****0891*", "fundaci*"])
    def test_enmascarado_sale_con_2(self, monkeypatch, capsys, entrada):
        monkeypatch.setattr(comando, "conectar", _no_conectes)
        codigo, salida, error = _ejecutar(monkeypatch, capsys, None, entrada)
        assert codigo == 2 and error.strip() == comando.MENSAJE_ENMASCARADO and salida == []


class TestEsquemaIncompleto:
    def test_sin_0018_un_texto_sale_con_2_nombrando_la_funcion(
        self, conexion_bd, monkeypatch, capsys, tmp_path
    ):
        hasta_0017 = tmp_path / "migraciones"
        hasta_0017.mkdir()
        for fichero in Path(DIRECTORIO_POR_DEFECTO).glob("*.sql"):
            if fichero.name[:4] < "0018":
                shutil.copy(fichero, hasta_0017 / fichero.name)
        aplicar(conexion_bd, hasta_0017)
        conexion_bd.commit()
        codigo, _, error = _ejecutar(monkeypatch, capsys, conexion_bd, "cruz roja")
        assert codigo == 2 and "buscar_entidades" in error
        assert conexion_bd.execute(
            "SELECT to_regprocedure('buscar_entidades(text)') IS NULL"
        ).fetchone() == (True,)


class TestLaFicha:
    def test_dos_totales_y_ninguna_suma_impresa(self, sembrada, monkeypatch, capsys):
        codigo, salida, _ = _ejecutar(monkeypatch, capsys, sembrada, NIF_AMBOS)
        texto = "\n".join(salida)
        assert codigo == 0
        assert "1234.56 ayuda_equivalente" in texto
        assert "7000.00 importe_adjudicacion" in texto
        assert "8234.56" not in texto

    def test_el_orden_de_las_secciones(self, sembrada, monkeypatch, capsys):
        _, salida, _ = _ejecutar(monkeypatch, capsys, sembrada, NIF_AMBOS)
        indice = {
            clave: next(i for i, l in enumerate(salida) if l.startswith(clave))
            for clave in ("# nif:", "## concesiones", "## contratos", "## cobertura", "AVISO")
        }
        assert list(indice.values()) == sorted(indice.values())

    def test_toda_companera_sin_ventana_se_imprime(self, sembrada, monkeypatch, capsys):
        esperadas = sembrada.execute(
            "SELECT count(*) FROM v_cobertura WHERE ventana IS NULL"
        ).fetchone()[0]
        sembrada.rollback()
        _, salida, _ = _ejecutar(monkeypatch, capsys, sembrada, NIF_AMBOS)
        inicio = salida.index("compañeras:")
        fin = next(i for i, l in enumerate(salida) if l.startswith("AVISO"))
        assert fin - inicio - 1 == esperadas

    def test_solo_contratos_sale_con_0(self, sembrada, monkeypatch, capsys):
        codigo, salida, _ = _ejecutar(monkeypatch, capsys, sembrada, NIF_SOLO_BOE)
        assert codigo == 0
        assert f"# nif:{NIF_SOLO_BOE}  (sin fila en entidad)" in salida
        assert "## concesiones: 0 vigentes" in salida

    def test_ningun_libro_sale_con_1_y_dice_el_periodo(self, sembrada, monkeypatch, capsys):
        codigo, salida, _ = _ejecutar(monkeypatch, capsys, sembrada, "Q2866001G")
        assert codigo == 1
        assert salida[0] == "ningún libro tiene filas para nif:Q2866001G"
        assert "## cobertura" in salida

    def test_una_idp_no_tiene_contratos(self, sembrada, monkeypatch, capsys):
        codigo, salida, _ = _ejecutar(monkeypatch, capsys, sembrada, "asociacion sin nif")
        assert codigo == 0
        assert "   no aplica: sin NIF, el BOE sólo se cruza por NIF" in salida


class TestCandidatas:
    def test_ninguna_sale_con_1_y_dice_por_que(self, sembrada, monkeypatch, capsys):
        codigo, salida, _ = _ejecutar(monkeypatch, capsys, sembrada, "zorzalera")
        assert codigo == 1
        assert salida == ['"zorzalera": ninguna entidad coincide', comando.NOTA_SIN_COINCIDENCIAS]

    def test_varias_sale_con_1_con_veinte_y_la_cuenta(self, conn, monkeypatch, capsys):
        nifs = [f"B{n:07d}{'ABCDEFGHIJ'[n % 10]}" for n in range(1_000_000, 1_000_025)]
        _sembrar_concesiones(
            conn,
            [
                _concesion(i, nif_beneficiario=nif, id_persona=3000 + i,
                           beneficiario_raw=f"{nif} COOPERATIVA ZORZALERA")
                for i, nif in enumerate(nifs)
            ],
        )
        entidades.proyectar_entidades(conn)
        conn.commit()
        codigo, salida, _ = _ejecutar(monkeypatch, capsys, conn, "zorzalera")
        assert codigo == 1
        assert salida[0] == '"zorzalera": 25 entidades coinciden; la ficha necesita una.'
        assert len([l for l in salida if l.startswith("   nif:")]) == 20
        assert "   … y 5 más" in salida


class TestElTope:
    def test_veinticinco_convocatorias_imprimen_veinte(self, conn, monkeypatch, capsys):
        _sembrar_concesiones(
            conn,
            [
                _concesion(i, nif_beneficiario=NIF_AMBOS, id_persona=5001,
                           id_convocatoria=100 + i, convocatoria=f"CONVOCATORIA {i}")
                for i in range(25)
            ],
        )
        entidades.proyectar_entidades(conn)
        conn.commit()
        _, salida, _ = _ejecutar(monkeypatch, capsys, conn, NIF_AMBOS)
        assert "   por convocatoria (25 filas)" in salida
        assert "   … y 5 filas más" in salida
```

- [ ] **Step 2: Write the feature and its steps**

`tests/bdd/features/unidades/unidad-f1-dos-libros-nunca-una-suma.feature`:

```gherkin
Feature: dos libros, nunca una suma
  Una ficha dice lo que una organización recibió en concesiones y lo que
  ganó en contratos. Son dos libros con coberturas casi opuestas, y aquí
  no se suman nunca: cada bloque lleva su total y ninguna línea lleva los
  dos. Un NIF enmascarado no identifica a una persona y no tiene ficha, y
  un nombre que casa con varias entidades no elige ninguna.

  @db
  Scenario: An entity in both ledgers shows two totals and no sum
    Given an entity with grants of 1234.56 and contracts of 7000.00
    When its dossier is printed
    Then the grants block reads "1234.56 ayuda_equivalente"
    And the contracts block reads "7000.00 importe_adjudicacion"
    And "8234.56" appears nowhere in the output

  @db
  Scenario: A masked NIF gets no dossier
    When the dossier of "****0891*" is asked for
    Then the exit code is 2
    And nothing was read from the database

  @db
  Scenario: An ambiguous name picks no entity
    Given three entities whose names share "ZORZALERA"
    When the dossier of "zorzalera" is asked for
    Then the exit code is 1
    And the output lists the 3 candidates and prints no dossier
```

`tests/bdd/test_ficha.py`:

```python
"""Bindings de pytest-bdd para la unidad F1 ("dos libros, nunca una suma").
Criterio F1-C12 del diseño
(`docs/superpowers/specs/2026-09-23-unidad-f1-ficha-design.md` §5). Cada
escenario cae bajo la mutación de C3, C1 o C4 respectivamente.
"""

from decimal import Decimal

import pytest
from pytest_bdd import given, parsers, scenarios, then, when

from boe_agent.comandos import ficha as comando
from boe_agent.db import entidades
from boe_agent.db.migraciones import DIRECTORIO_POR_DEFECTO, aplicar
from tests.db.test_vistas import _sembrar_concesiones, _sembrar_contratos

scenarios("features/unidades/unidad-f1-dos-libros-nunca-una-suma.feature")

NIF = "A08435356"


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
    estado = {"conn": conexion_bd, "conexiones": 0}

    def conectar():
        estado["conexiones"] += 1
        return _SinCerrar(conexion_bd)

    monkeypatch.setattr(comando, "conectar", conectar)
    return estado


def _concesion(i, **cambios):
    base = {"id": 920_000 + i, "cod_concesion": f"G{920_000 + i}",
            "content_hash": f"{920_000 + i:064x}", "fila_hash": f"{920_000 + i:064x}"}
    base.update(cambios)
    return base


@given("an entity with grants of 1234.56 and contracts of 7000.00")
def _dado_ambos(contexto):
    conn = contexto["conn"]
    _sembrar_concesiones(conn, [
        _concesion(0, nif_beneficiario=NIF, id_persona=7001, beneficiario_raw=f"{NIF} EMPRESA",
                   ayuda_equivalente=Decimal("1000.00"), importe=Decimal("1000.00")),
        _concesion(1, nif_beneficiario=NIF, id_persona=7001, beneficiario_raw=f"{NIF} EMPRESA",
                   ayuda_equivalente=Decimal("234.56"), importe=Decimal("234.56")),
    ])
    _sembrar_contratos(conn, [
        {"documento_id": "BOE-B-2025-92000", "fila_hash": f"{92_000:064x}", "nif_adjudicatario": NIF,
         "importe_adjudicacion": Decimal("4000.00")},
        {"documento_id": "BOE-B-2025-92001", "fila_hash": f"{92_001:064x}", "nif_adjudicatario": NIF,
         "importe_adjudicacion": Decimal("3000.00")},
    ])
    entidades.proyectar_entidades(conn)
    conn.commit()


@given(parsers.parse('three entities whose names share "{palabra}"'))
def _dado_tres(contexto, palabra):
    conn = contexto["conn"]
    _sembrar_concesiones(conn, [
        _concesion(i, nif_beneficiario=nif, id_persona=7100 + i,
                   beneficiario_raw=f"{nif} FUNDACION {palabra} {i}")
        for i, nif in enumerate(["A08435356", "B12345674", "Q2866001G"])
    ])
    entidades.proyectar_entidades(conn)
    conn.commit()


def _pedir(contexto, monkeypatch, capsys, entrada):
    monkeypatch.setattr("sys.argv", ["ficha", entrada])
    contexto["codigo"] = 0
    try:
        comando._main()
    except SystemExit as salida:
        contexto["codigo"] = salida.code
    capturado = capsys.readouterr()
    contexto["salida"] = capturado.out
    contexto["error"] = capturado.err


@when("its dossier is printed")
def _cuando_ficha(contexto, monkeypatch, capsys):
    _pedir(contexto, monkeypatch, capsys, NIF)


@when(parsers.parse('the dossier of "{entrada}" is asked for'))
def _cuando_pide(contexto, monkeypatch, capsys, entrada):
    _pedir(contexto, monkeypatch, capsys, entrada)


@then(parsers.parse('the grants block reads "{texto}"'))
@then(parsers.parse('the contracts block reads "{texto}"'))
def _entonces_lee(contexto, texto):
    assert texto in contexto["salida"]


@then(parsers.parse('"{texto}" appears nowhere in the output'))
def _entonces_no_aparece(contexto, texto):
    assert texto not in contexto["salida"]


@then(parsers.parse("the exit code is {codigo:d}"))
def _entonces_codigo(contexto, codigo):
    assert contexto["codigo"] == codigo


@then("nothing was read from the database")
def _entonces_sin_conexion(contexto):
    assert contexto["conexiones"] == 0


@then("the output lists the 3 candidates and prints no dossier")
def _entonces_candidatas(contexto):
    lineas = contexto["salida"].splitlines()
    assert lineas[0].startswith('"zorzalera": 3 entidades coinciden')
    assert len([l for l in lineas if l.startswith("   nif:")]) == 3
    assert not any(l.startswith("## ") for l in lineas)
```

- [ ] **Step 3: Add `"seventeen": 17` to `NUMEROS` in `tests/apoyo/test_puntos_de_entrada.py`, then run everything new to verify it fails**

Run: `uv run pytest tests/comandos/test_ficha.py tests/bdd/test_ficha.py tests/apoyo/test_puntos_de_entrada.py -q`
Expected: import errors for `boe_agent.comandos.ficha`; the entry-point test still green
(AGENTS.md says sixteen and there are sixteen).

- [ ] **Step 4: Implement `src/boe_agent/comandos/ficha.py`**

```python
"""El punto de entrada de sólo lectura de F1:
`python -m boe_agent.comandos.ficha <NIF | texto>`.

Imprime la ficha de UNA entidad: cabecera y grafías, el bloque de
concesiones, el bloque de contratos, las filas de `v_cobertura` de los dos
libros con los periodos barridos, y el aviso. **No aplica ninguna migración,
no escribe nada y no sale a la red.** Los dos bloques no se suman en
ninguna línea.

Salidas: 0 ficha impresa; 1 ninguna coincidencia, varias, o un NIF sin
filas en ningún libro; 2 sin argumento, entrada con `*`, o esquema
incompleto. Las dos primeras de 2 salen sin conectar.

Spec: `docs/superpowers/specs/2026-09-23-unidad-f1-ficha-design.md` §2.4.
"""

import sys

from boe_agent.comandos import cobertura
from boe_agent.db import ficha
from boe_agent.db.conexion import conectar
from boe_agent.db.migraciones import EsquemaIncompleto
from boe_agent.dominio.entrada_ficha import Enmascarado, clasificar

USO = 'uso: python -m boe_agent.comandos.ficha <NIF | texto>   (p. ej. Q2866001G o "cruz roja")'

MENSAJE_ENMASCARADO = (
    "la entrada contiene '*': un NIF enmascarado no identifica a una persona"
    " y la búsqueda no usa comodines; no se hace ficha"
)

NOTA_SIN_COINCIDENCIAS = (
    "sólo se buscan por nombre beneficiarios de concesiones;"
    " un adjudicatario del BOE se encuentra por NIF"
)

AVISO = (
    "AVISO: concesiones y contratos son dos libros y aquí no se suman nunca.\n"
    "Las cifras cubren sólo los periodos de arriba: fuera de ellos no hay\n"
    '"cero", hay "no mirado".'
)

MAXIMO_FILAS = 20

#: Un título de convocatoria llega a cientos de caracteres; en una fila se
#: corta aquí con `…`, y la fila sigue diciendo su id.
ANCHO_TEXTO = 100

#: Las de la ficha más las de `v_cobertura`: sin las segundas, un esquema a
#: medias fallaría dentro de la vista con otro error.
TABLAS_EXIGIDAS = tuple(dict.fromkeys(ficha.TABLAS_EXIGIDAS + cobertura.TABLAS_EXIGIDAS))


def _valor(v) -> str:
    if v is None:
        return "-"
    texto = str(v)
    return texto if len(texto) <= ANCHO_TEXTO else texto[: ANCHO_TEXTO - 1] + "…"


def _agrupacion(titulo: str, columnas: tuple[str, ...], filas: tuple[tuple, ...]) -> None:
    print(f"   {titulo} ({len(filas)} filas)")
    print("   " + " · ".join(columnas))
    for fila in filas[:MAXIMO_FILAS]:
        print("   " + " · ".join(_valor(v) for v in fila))
    if len(filas) > MAXIMO_FILAS:
        print(f"   … y {len(filas) - MAXIMO_FILAS} filas más")


def _grafias(etiqueta: str, grafias: tuple[tuple[str, int], ...]) -> None:
    if grafias:
        partes = " · ".join(f"{nombre} ×{veces}" for nombre, veces in grafias)
        print(f"{etiqueta} ({len(grafias)}): {partes}")


def _cobertura(f: ficha.Ficha) -> None:
    """Los periodos y todas las compañeras, con el formateador de
    `comandos/cobertura.py`: una sola forma de imprimir una fila de
    `v_cobertura` en toda la casa."""
    print("## cobertura")
    print("periodo barrido [concesiones]:")
    barridos = [fila for fila in f.periodo if fila[0] == "concesiones"]
    if barridos:
        cobertura.informar(barridos)
    else:
        print("   ninguno")
    observadas = [fila for fila in f.periodo if fila[0] == "contratos"]
    if observadas:
        print(
            f"periodo observado [contratos]: {len(observadas)} ventanas con sumario,"
            f" {observadas[0][2]}..{observadas[-1][2]}"
        )
    else:
        print("periodo observado [contratos]: ninguna ventana con sumario")
    print("compañeras:")
    cobertura.informar(f.companeras)


def informar(f: ficha.Ficha) -> None:
    """Imprime la ficha en el orden fijo del diseño §2.4. No devuelve nada,
    no toca la base y no sale a la red.

    Por qué no hay línea de total: los dos libros no se suman, y una línea
    que los juntara sería la única forma de que la ficha lo hiciera."""
    cab = f.cabecera
    if cab.nombre_preferido is None:
        print(f"# {cab.clave}  (sin fila en entidad)")
    else:
        print(f"# {cab.clave}  {cab.nombre_preferido}  · tipo {cab.tipo_entidad}")
    _grafias("grafías de concesiones", f.grafias_concesiones)
    _grafias("grafías del BOE", f.grafias_boe)

    c = f.concesiones
    if c.n == 0:
        print("## concesiones: 0 vigentes")
        print("   (sin filas)")
    else:
        print(f"## concesiones: {c.n} vigentes · {c.ayuda_equivalente} ayuda_equivalente"
              f" · {c.desde}..{c.hasta}")
        _agrupacion("por convocante",
                    ("nivel1", "nivel2", "nivel3", "concesiones", "ayuda_equivalente"),
                    c.por_convocante)
        _agrupacion("por convocatoria",
                    ("id_convocatoria", "convocatoria", "concesiones", "ayuda_equivalente"),
                    c.por_convocatoria)

    k = f.contratos
    if isinstance(k, ficha.NoAplica):
        print("## contratos")
        print(f"   no aplica: {k.motivo}")
    elif k.n == 0:
        print(f"## contratos: nif_adjudicatario = {k.nif} · 0 vigentes")
        print("   (sin filas)")
    else:
        print(f"## contratos: nif_adjudicatario = {k.nif} · {k.n} vigentes"
              f" · {k.importe_adjudicacion} importe_adjudicacion · {k.anuncios} anuncios")
        _agrupacion("por órgano",
                    ("nif_organo", "organo", "contratos", "importe_adjudicacion"), k.por_organo)
        _agrupacion("por anuncio",
                    ("documento_id", "lote", "importe_adjudicacion"), k.por_anuncio)

    _cobertura(f)
    print(AVISO)


def _candidatas(texto: str, r: ficha.Candidatas) -> None:
    print(f'"{texto}": {r.total} entidades coinciden; la ficha necesita una.')
    for clave, nombre, grafias, veces in r.filas:
        print(f"   {clave} · {nombre} · {grafias} grafías, {veces} veces")
    if r.total > len(r.filas):
        print(f"   … y {r.total - len(r.filas)} más")
    print("repite con el NIF: python -m boe_agent.comandos.ficha <NIF>")


def _main() -> None:
    """Lee `sys.argv[1:]` unido con espacios, lo clasifica y, si hay algo
    que leer, conecta a `BOE_AGENT_DSN`, resuelve y lee la ficha en una
    sola instantánea. Sale como dice el docstring del módulo. **No aplica
    ninguna migración y no escribe nada.** Cierra siempre la conexión. No
    sale a la red.

    Transacción: las de `db.ficha`, deshechas siempre.

    Por qué lo enmascarado sale antes de conectar: rechazarlo después de
    leer ya habría consultado la base por un valor que no identifica a
    nadie."""
    texto = " ".join(sys.argv[1:])
    if not texto.strip():
        print(USO, file=sys.stderr)
        raise SystemExit(2)
    entrada = clasificar(texto)
    if isinstance(entrada, Enmascarado):
        print(MENSAJE_ENMASCARADO, file=sys.stderr)
        raise SystemExit(2)

    conn = conectar()
    try:
        resolucion = ficha.resolver(conn, entrada)
        leida = None
        if isinstance(resolucion, ficha.Unica):
            leida = ficha.leer_ficha(conn, resolucion.clave, tablas=TABLAS_EXIGIDAS)
    except EsquemaIncompleto as exc:
        print(f"no se puede hacer la ficha: {exc}", file=sys.stderr)
        raise SystemExit(2) from exc
    finally:
        conn.close()

    if isinstance(resolucion, ficha.Ninguna):
        print(f'"{texto.strip()}": ninguna entidad coincide')
        print(NOTA_SIN_COINCIDENCIAS)
        raise SystemExit(1)
    if isinstance(resolucion, ficha.Candidatas):
        _candidatas(texto.strip(), resolucion)
        raise SystemExit(1)
    if leida.vacia:
        print(f"ningún libro tiene filas para {leida.cabecera.clave}")
        _cobertura(leida)
        raise SystemExit(1)
    informar(leida)


if __name__ == "__main__":
    _main()
```

- [ ] **Step 5: Run the new tests; then update `AGENTS.md` and watch the guard**

Run: `uv run pytest tests/comandos/test_ficha.py tests/bdd/test_ficha.py -q` → all pass.
Run: `uv run pytest tests/apoyo/test_puntos_de_entrada.py -q` → **red**: AGENTS.md says
sixteen and there are seventeen. Apply the four `AGENTS.md` edits listed under **Files**,
re-run → green.

- [ ] **Step 6: Mutations**

- F1-C3 (printed): add a line `print(f"total: {c.ayuda_equivalente + k.importe_adjudicacion}")` in `informar` → `test_dos_totales_y_ninguna_suma_impresa` and the first scenario red.
- F1-C9: print `_cobertura(f)` before the concesiones block → `test_el_orden_de_las_secciones` red; filter `f.companeras` to `libro == "concesiones"` → `test_toda_companera_sin_ventana_se_imprime` red.
- F1-C10: `filas[:MAXIMO_FILAS]` → `filas` → `test_veinticinco_convocatorias_imprimen_veinte` red.
- F1-C11: move `entrada = clasificar(texto)` and its `Enmascarado` check below `conn = conectar()` → `test_enmascarado_sale_con_2` and the second scenario red.
- F1-C1 via the feature: make `clasificar` return `Texto` for masked input → second scenario red.
- F1-C4 via the feature: make `resolver` return `Unica(filas[0][0])` for many → third scenario red.

- [ ] **Step 7: Commit**

```bash
git add src/boe_agent/comandos/ficha.py tests/comandos/test_ficha.py \
  tests/bdd/features/unidades/unidad-f1-dos-libros-nunca-una-suma.feature tests/bdd/test_ficha.py
git -c user.name=AndresRubio -c user.email=2109109+AndresRubio@users.noreply.github.com commit \
  src/boe_agent/comandos/ficha.py tests/comandos/test_ficha.py \
  tests/bdd/features/unidades/unidad-f1-dos-libros-nunca-una-suma.feature tests/bdd/test_ficha.py \
  tests/apoyo/test_puntos_de_entrada.py AGENTS.md \
  -m "F1, tarea 4: \`comandos/ficha.py\` es el decimoséptimo punto de entrada y el séptimo de sólo lectura: la cabecera, las concesiones, los contratos, toda fila de \`v_cobertura\` sin ventana con los periodos, y el aviso, sin una línea que sume los dos libros; lo enmascarado sale con 2 sin conectar y un nombre ambiguo con 1 sin elegir" \
  -m "Co-Authored-By: Claude Fable 5.1 <noreply@anthropic.com>"
```

---

### Task 5: Documentation, the full suite, and the read-only acceptance on 5433

**Files:**
- Modify: `PROGRESS.md`, `docs/superpowers/specs/estado-actual.md`,
  `docs/superpowers/specs/arquitectura.md` (only if it counts entry points — check with
  `grep -n -i 'sixteen\|dieciséis\|16' docs/superpowers/specs/arquitectura.md`).

- [ ] **Step 1: Full offline suite, fresh**

Run: `uv run pytest -q` (with `BOE_AGENT_DSN` unset or pointing away from 5433).
Expected: all pass; record the exact `passed / deselected / xfailed` line.

- [ ] **Step 2: Read-only acceptance on 5433**

```bash
export BOE_AGENT_DSN=postgresql://boe:boe@localhost:5433/boe
uv run python -m boe_agent.comandos.ficha "cruz roja"; echo "exit $?"
uv run python -m boe_agent.comandos.ficha A78053147; echo "exit $?"
uv run python -m boe_agent.comandos.ficha fundacion; echo "exit $?"
uv run python -m boe_agent.comandos.ficha A63422141 | head -40; echo "exit ${PIPESTATUS[0]}"
uv run python -m boe_agent.comandos.ficha '****0891*'; echo "exit $?"
```

Compare each figure against a `SELECT` of your own on 5433 (read-only), **not** against the
design's table, which is a measurement of one moment. At design time they were: Cruz Roja
6 · 806564.49 exit 0; `A78053147` 0 grants, 1 contract, 2157000.00, exit 0; `fundacion`
148 candidates exit 1; `A63422141` 1,531 grants exit 0; masked exit 2. Before and after,
`SELECT count(*) FROM migracion` must be unchanged (the command applies nothing).

- [ ] **Step 3: `PROGRESS.md`**

A new `## 30. Unit F1 — "The entity dossier". Built 2026-09-23` inserted **above** §29, in
the house structure: design link; what was built (one bullet per file, as §29 does); the
commits table; "What the execution found" (numbered, true things only — include whatever
the mutations or the 5433 run showed that the design did not predict); the suite line from
Step 1; "What is left": payer and buyer dossiers; a BOE name search (the GIN index
`contrato_busqueda_idx` from `0018` already exists and no `buscar_*` reads it); the
two-totals property on real data waits for the BOE backfill. Update the header's dated state
line (one sentence) and the suite count line.

- [ ] **Step 4: `estado-actual.md`**

A row in the Built table: `| F1 | the entity dossier | dominio/entrada_ficha.py, db/lectura.leer_varias, db/ficha.py, comandos/ficha.py (read-only, seventeenth entry point); no migration |`,
and add `ficha` to the "Read-only modes and migrations" paragraph's list, with a dated
italic note recording the previous wording, as that section does for every earlier addition.

- [ ] **Step 5: Commit**

```bash
git -c user.name=AndresRubio -c user.email=2109109+AndresRubio@users.noreply.github.com commit \
  PROGRESS.md docs/superpowers/specs/estado-actual.md \
  -m "F1 cierra: la documentación registra la ficha (sin migración, decimoséptimo punto de entrada), lo que la ejecución encontró, la suite fresca y la aceptación de sólo lectura en 5433" \
  -m "Co-Authored-By: Claude Fable 5.1 <noreply@anthropic.com>"
```

(Add `docs/superpowers/specs/arquitectura.md` to the path list if Step 4's grep required an
edit there.)

---

## Self-review against the design

| design | task |
|---|---|
| §2.1 `clasificar`, F1-C1, C2 | 1 |
| §2.2 `leer_varias`, F1-C8 | 2 |
| §2.3 `resolver`, `leer_ficha`, §2.3.1, F1-C3 (data), C4, C5, C6, C7, C13 | 3 |
| §2.4 output, exit codes, F1-C3 (printed), C9, C10, C11, C12; entry point 17 | 4 |
| §5 read-only acceptance; documentation | 5 |
| §3 non-goals (no BOE name search, no payer/buyer dossiers, no migration) | global constraints + Task 5 "What is left" |
