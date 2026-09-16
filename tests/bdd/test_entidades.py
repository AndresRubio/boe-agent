"""Bindings de pytest-bdd para las puertas de aceptación de la unidad 5
("la dimensión de entidades"): un NIF es una entidad sean las grafías que
sean, la cuota de no atribuidos es computable y no es cero, la bandera de
UTE sobre población real, la dimensión no se vacía ni se borra nunca, y
todo el enganche -- `python -m boe_agent.comandos.entidades` incluido -- corre
sin tocar la red.

## La regla que ordena todos los pasos de este fichero

**Un criterio de aceptación no se acredita con el parte de la cosa que se
está juzgando.** En la unidad 4, el escenario de "la cuarentena se
reprocesa sin red" certificaba el reproceso leyendo la contabilidad del
propio conductor: suprimir la reproyección entera dejaba los dieciséis
escenarios en verde con dos registros en `concesion` donde debía haber
291. Aquí eso significa que **ningún `Then` mira un campo de
`ResultadoEntidades`**: cada uno lanza su propio `SELECT` contra `entidad`
y `entidad_nombre`, y donde hay una cifra la recuenta contra `concesion`
con una segunda consulta. `ResultadoEntidades` es el informe de la
proyección sobre sí misma, y no puede ser a la vez la cifra y la prueba de
la cifra.

## Ninguna cifra de grafías

Ningún escenario afirma un número de grafías. "42" era propiedad de una
ventana móvil y el histórico completo del mismo NIF da 133. Lo que se
afirma es la **relación** -- las grafías retenidas son exactamente los
`beneficiario_raw` distintos de `concesion` vigente --, que es más fuerte
que cualquier cardinal y no caduca cuando la fuente se mueva. El ">1" que
la acompaña es un control positivo, no un cardinal: sin él la relación se
cumpliría sobre una sola grafía.

## Por qué se siembra `concesion` con un INSERT directo

Mismo motivo que `tests/db/test_entidades.py`: la proyección lee `concesion`,
no L0 ni la red, y sembrar por `concesiones_versionadas.guardar_concesiones` obligaría a
trocear cada fixtura en ventanas de un día (`VentanaAjena` rechaza un lote
con dos fechas). Lo que sí se conserva es el parser real: cada fila sale
de `parseo.concesiones.parsear` sobre el registro verbatim de la fixtura,
así que `nif_beneficiario` es el que extrae el código de producción y no
uno escrito a mano aquí.

Este módulo no depende de ningún otro fichero de test para su andamiaje
-- mismo criterio que `tests/bdd/test_ingesta_de_un_dia.py` y
`tests/bdd/test_proyeccion.py` --, así que reimplementa sus propios helpers
aunque `tests/db/test_entidades.py` tenga versiones equivalentes: son
ficheros de test, no una librería compartida, y una dependencia entre
tandas podría romper ésta por un cambio pensado sólo para la otra.

**Excepción, deliberada y única**: el escáner de imports de red
(`nombres_de_red_importados`) sí se importa, de `tests/apoyo/escaner_red.py` y
no de ningún otro fichero de test. Este módulo, `tests/db/test_entidades.py`,
`tests/bdd/test_proyeccion.py` y `tests/comandos/test_proyeccion.py` afirmaban la
misma regla por separado -- cuatro copias, no tres, y una de ellas (la de
`test_proyeccion.py`) nunca corregida en su sitio durante dos unidades
(instancia #21 de `PROGRESS.md` §13) mientras las otras tres la
arreglaban cada una por su cuenta. Eso es justo lo que el argumento de
arriba no cubre: el andamiaje de fixtures puede reinventarse sin riesgo
porque nadie afirma la misma fixture dos veces esperando que no diverjan;
una regla de aceptación sí se afirma dos veces con esa esperanza, y aquí
ya falló una vez.

Los `.feature` viven en `tests/bdd/features/unidades/`. Registro fijo:
palabras clave en inglés, sustantivos del dominio en español y literales;
comentarios y docstrings en español.
"""

import copy
import inspect
import json
import re
import socket
from decimal import Decimal
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

import httpx
import psycopg
import pytest
from tests.apoyo.escaner_red import nombres_de_red_importados
from pytest_bdd import given, parsers, scenarios, then, when

from boe_agent.red import cliente as red_cliente
from boe_agent.db import entidades
from boe_agent.comandos import entidades as comando_entidades
from boe_agent.db.conexion import conectar
from boe_agent.db.migraciones import DIRECTORIO_POR_DEFECTO, aplicar
from boe_agent.parseo.concesiones import (
    PARSER_VERSION,
    Concesion,
    indice_de_instrumentos,
    parsear,
)

scenarios("features/unidades/unidad-5-un-nif-es-una-entidad.feature")
scenarios("features/unidades/unidad-5-la-cuota-de-no-atribuidos-es-computable.feature")
scenarios("features/unidades/unidad-5-la-bandera-de-ute.feature")
scenarios("features/unidades/unidad-5-la-dimension-no-se-vacia-ni-se-borra.feature")
scenarios("features/unidades/unidad-5-la-dimension-no-lleva-red.feature")


FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"

#: Las tres fixturas de la unidad, por su nombre, para que una renombrada
#: rompa aquí y no desaparezca en silencio.
F_CRUZ_ROJA = "concesiones_nif_Q2866001G.json"
F_UTE = "concesiones_nif_U02560001.json"
F_DIA_SIN_NIF = "organizaciones_2025-11-20.json"

SOURCE_URL = "https://fixture/bdd-unidad-5"

#: La pareja real de NIF distintos que publican el mismo nombre en
#: `organizaciones_2025-11-20.json` ("COMUNIDAD DE REGANTES DEL CANAL DE
#: LA MA", truncado así por la propia fuente). Medida sobre el fichero:
#: es la ÚNICA del día, sobre 2.207 NIF distintos.
NIFS_DEL_MISMO_NOMBRE = ("G14062277", "G37221959")


def _cargar(nombre: str) -> dict:
    return json.loads((FIXTURES / nombre).read_text(encoding="utf-8"))


def _indice_instrumentos() -> dict[str, int]:
    return indice_de_instrumentos(
        [(t["id"], t["descripcion"]) for t in _cargar("instrumentos.json")]
    )


INSTRUMENTOS = _indice_instrumentos()


def _concesiones(nombre: str) -> list[Concesion]:
    """Las `Concesion` de una fixtura, por el parser real.

    Se exige que **todas** parseen: si alguna cayera en cuarentena, la
    población del escenario sería más pequeña que la que su texto declara
    y las cifras de aceptación dejarían de cuadrar sin que nada lo
    dijera."""
    concesiones = []
    for registro in copy.deepcopy(_cargar(nombre)["registros"]):
        resultado = parsear(registro, instrumentos=INSTRUMENTOS)
        assert isinstance(resultado, Concesion), resultado
        concesiones.append(resultado)
    return concesiones


_COLUMNAS = list(Concesion._fields) + ["source_url", "parser_version"]


def _sembrar(conn, concesiones: list[Concesion]) -> None:
    """Escribe versiones vigentes de `concesion` directamente. Ver la
    cabecera del módulo para por qué no pasa por `concesiones_versionadas.guardar_concesiones`."""
    marcadores = ", ".join(f"%({c})s" for c in _COLUMNAS)
    with conn.cursor() as cur:
        cur.executemany(
            f"INSERT INTO concesion ({', '.join(_COLUMNAS)}) VALUES ({marcadores})",
            [
                {**c._asdict(), "source_url": SOURCE_URL, "parser_version": PARSER_VERSION}
                for c in concesiones
            ],
        )


def _enterrar(conn, ids) -> int:
    """Pone lápida a las versiones vigentes de esos `id`: es lo que hace el
    paso de lápidas de `concesiones_versionadas` cuando la fuente deja de
    publicar un registro,
    y lo que hizo de más en el incidente de la unidad 4 (289 de 291)."""
    with conn.cursor() as cur:
        cur.execute(
            "UPDATE concesion SET valid_to = now() "
            "WHERE valid_to IS NULL AND id = ANY(%s)",
            (list(ids),),
        )
        return cur.rowcount


# --- lo que dice la BASE, que es lo único que acredita aquí --------------------


def _filas_de_entidad(conn) -> list[tuple]:
    with conn.cursor() as cur:
        cur.execute(
            "SELECT clave, nif, id_persona, nombre_preferido, "
            "       nombre_preferido_fuente, forma_juridica, es_ute "
            "FROM entidad ORDER BY clave"
        )
        return cur.fetchall()


def _filas_de_grafia(conn) -> list[tuple]:
    with conn.cursor() as cur:
        cur.execute(
            "SELECT id, entidad_clave, nombre_raw, fuente, veces "
            "FROM entidad_nombre ORDER BY id"
        )
        return cur.fetchall()


def _instantanea(conn) -> tuple[list[tuple], list[tuple]]:
    """Las dos tablas enteras, `veces` incluido.

    Contar filas no sirve: el daño del que protegen las dos guardas es
    justamente poner `veces = 0` en todas las grafías **sin** borrar
    ninguna fila, así que un recuento de filas no distingue la dimensión
    intacta de la dimensión arrasada."""
    return _filas_de_entidad(conn), _filas_de_grafia(conn)


def _grafias_de(conn, clave: str) -> dict[str, int]:
    with conn.cursor() as cur:
        cur.execute(
            "SELECT nombre_raw, veces FROM entidad_nombre WHERE entidad_clave = %s",
            (clave,),
        )
        return dict(cur.fetchall())


def _recuento_por_beneficiario(conn, clave: str | None = None) -> dict[str, int]:
    """`beneficiario_raw -> filas vigentes`, directamente de `concesion`.

    Es la segunda consulta que hace falta para que un `Then` no tenga que
    creerse lo que la proyección dice de sí misma: la relación se
    comprueba entre dos tablas, no entre una tabla y un contador.

    **Con `clave`, se acota a las filas que ESA entidad reclama** (revisión
    de dientes, m-6): las que traen su NIF, más las que no traen ninguno y
    llevan su `id_persona` -- que es la otra forma de pertenecer a una
    entidad con NIF. Antes comparaba las grafías de una entidad contra el
    agregado de `concesion` entera: correcto sobre una fixtura de un solo
    NIF, y falso en silencio el día que alguien apunte estos pasos a una
    población con dos. La corrección de una aserción no puede depender de
    una propiedad de la fixtura que el paso no dice.

    Sin `clave`, toda la tabla, que es lo que hace falta donde lo que se
    afirma es "ninguna fila vigente de NINGUNA entidad lleva esta grafía"."""
    if clave is None:
        donde, parametros = "", ()
    elif clave.startswith("nif:"):
        nif = clave.removeprefix("nif:")
        with conn.cursor() as cur:
            cur.execute("SELECT id_persona FROM entidad WHERE clave = %s", (clave,))
            fila = cur.fetchone()
        assert fila is not None, clave
        donde = (
            " AND (nif_beneficiario = %s "
            "      OR (nif_beneficiario IS NULL AND id_persona = %s))"
        )
        parametros = (nif, fila[0])
    else:
        donde = " AND nif_beneficiario IS NULL AND id_persona = %s"
        parametros = (int(clave.removeprefix("idp:")),)
    with conn.cursor() as cur:
        cur.execute(
            "SELECT beneficiario_raw, count(*) FROM concesion "
            f"WHERE valid_to IS NULL{donde} GROUP BY beneficiario_raw",
            parametros,
        )
        return dict(cur.fetchall())


def _mas_frecuente(recuentos: dict[str, int]) -> str:
    """La grafía más frecuente, empate roto por orden de puntos de código.

    Copia deliberada, y no una importación, de la regla de
    `_Entidad.nombre_preferido`: lo que este paso necesita es **recalcular
    la respuesta desde la tabla** para poder contrastarla con la que
    escribió la proyección, no volver a llamar al código que la escribió.
    Importarla convertiría el paso en una tautología."""
    return min(recuentos.items(), key=lambda par: (-par[1], par[0]))[0]


class _EspiaSQL:
    """Registra cada sentencia que llega a Postgres, `execute` y
    `executemany`.

    Las dos, porque el upsert de grafías se emite con `executemany`: un
    espía que sólo mirase `execute` no vería la escritura más grande de
    todas, y "ningún DELETE" sería cierto de un espía ciego y no de la
    proyección."""

    def __init__(self, monkeypatch):
        self.sentencias: list[str] = []
        original_execute = psycopg.Cursor.execute
        original_executemany = psycopg.Cursor.executemany

        def _texto(cur, query) -> str:
            return query if isinstance(query, str) else query.as_string(cur)

        def espiar(cur, query, params=None, **kwargs):
            self.sentencias.append(_texto(cur, query))
            return original_execute(cur, query, params, **kwargs)

        def espiar_muchos(cur, query, params_seq, **kwargs):
            self.sentencias.append(_texto(cur, query))
            return original_executemany(cur, query, params_seq, **kwargs)

        monkeypatch.setattr(psycopg.Cursor, "execute", espiar)
        monkeypatch.setattr(psycopg.Cursor, "executemany", espiar_muchos)

    #: **No se clasifica por la primera palabra** (revisión de dientes,
    #: m-2): `-- limpieza\nDELETE FROM ...` y un `WITH x AS (DELETE FROM ...
    #: RETURNING id) SELECT ...` son borrados de verdad que llegan a
    #: Postgres, y los dos pasaban de largo por un `startswith("DELETE")`.
    #: "Ningún DELETE" era una propiedad del espía y no de la proyección.
    #: Se quitan los comentarios primero -- para que un verbo citado dentro
    #: de uno no dé falso positivo -- y se busca como palabra completa en
    #: cualquier posición.
    _COMENTARIO_DE_LINEA = re.compile(r"--[^\n]*")
    _COMENTARIO_DE_BLOQUE = re.compile(r"/\*.*?\*/", re.S)

    @classmethod
    def _sin_comentarios(cls, sentencia: str) -> str:
        return cls._COMENTARIO_DE_LINEA.sub(
            " ", cls._COMENTARIO_DE_BLOQUE.sub(" ", sentencia)
        )

    def contienen(self, verbo: str) -> list[str]:
        """Las sentencias que contienen `verbo` como palabra completa, en
        cualquier posición."""
        patron = re.compile(rf"\b{verbo}\b", re.I)
        return [s for s in self.sentencias if patron.search(self._sin_comentarios(s))]

    def de_tipo(self, verbo: str) -> list[str]:
        """Las que EMPIEZAN por `verbo`. Se conserva para el canario de los
        `INSERT`, donde lo que se quiere saber es qué clase de sentencia se
        emitió y no si la palabra aparece dentro."""
        return [s for s in self.sentencias if s.lstrip().upper().startswith(verbo)]


# El escáner de imports de red ya no se define aquí. Este fichero tenía su
# propia copia de la regla fuerte (primer o último segmento, con
# `socket`), letra por letra idéntica a la de tests/db/test_entidades.py --
# una tercera copia de la misma regla, contando la de
# tests/bdd/test_proyeccion.py, más la original débil de
# tests/comandos/test_proyeccion.py que nunca se corrigió en su sitio (instancia
# #21 de PROGRESS.md §13). La limpieza de la unidad 5 consolidó las
# cuatro en tests/apoyo/escaner_red.py; nombres_de_red_importados se importa de
# ahí.


def _otra_conexion(dsn_contenedor: str, conn) -> psycopg.Connection:
    """Una segunda conexión a la MISMA base que usa el escenario.

    Copia deliberada de `tests/conftest.py::_con_base_de_datos` -- mismo
    motivo que el resto del andamiaje de este módulo --, y existe para una
    sola pregunta: **¿está confirmado?**. Lo que la conexión del escenario
    ve puede ser su propia transacción abierta; lo que ve una segunda
    conexión es lo que sobrevive al proceso."""
    partes = urlsplit(dsn_contenedor)
    return conectar(urlunsplit(partes._replace(path=f"/{conn.info.dbname}")))


class _ConexionQueNoSeCierra:
    """La conexión que ve el CLI: `_main` cierra la que abre, y el
    escenario necesita seguir leyendo la base después."""

    def __init__(self, conn):
        self._conn = conn

    def __getattr__(self, nombre):
        return getattr(self._conn, nombre)

    def close(self):
        pass


@pytest.fixture
def conn(conexion_bd):
    """Conexión con las migraciones ya aplicadas (0001..0008) -- mismo
    patrón que `tests/bdd/test_ingesta_de_un_dia.py` y `tests/bdd/test_proyeccion.py`,
    redefinido aquí porque `tests/conftest.py` no se toca."""
    aplicar(conexion_bd, DIRECTORIO_POR_DEFECTO)
    return conexion_bd


# ---------------------------------------------------------------------------
# Given: las poblaciones
# ---------------------------------------------------------------------------


@given("the concesiones of the NIF Q2866001G are current in L1", target_fixture="contexto")
def _dado_cruz_roja(conn):
    """La población verbatim del criterio 1. **No se dice cuántas grafías
    trae**: el número es propiedad de la ventana capturada, y afirmarlo
    aquí es justo lo que este fichero no hace."""
    concesiones = _concesiones(F_CRUZ_ROJA)
    _sembrar(conn, concesiones)
    return {"conn": conn, "concesiones": concesiones}


@given(
    parsers.parse("the {cuantas:d} concesiones of the NIF U02560001 are current in L1"),
    target_fixture="contexto",
)
def _dado_ute(conn, cuantas):
    concesiones = _concesiones(F_UTE)
    assert len(concesiones) == cuantas
    _sembrar(conn, concesiones)
    return {"conn": conn, "concesiones": concesiones}


@given(
    parsers.parse(
        "the {cuantas:d} organisations of the day {dia} are current in L1"
    ),
    target_fixture="contexto",
)
def _dado_dia_sin_nif(conn, cuantas, dia):
    concesiones = _concesiones(F_DIA_SIN_NIF)
    assert len(concesiones) == cuantas
    assert _cargar(F_DIA_SIN_NIF)["dia"] == dia
    _sembrar(conn, concesiones)
    return {"conn": conn, "concesiones": concesiones}


@given("a base with the migraciones applied and nothing in L1", target_fixture="contexto")
def _dado_base_recien_migrada(conn):
    """El primer contrapeso, y no es decoración: una guarda escrita como
    "si el lote está vacío, lanza" pasaría los dos escenarios de rechazo y
    dejaría la primera ejecución de todas sin camino de vuelta."""
    with conn.cursor() as cur:
        cur.execute("SELECT count(*) FROM concesion")
        assert cur.fetchone()[0] == 0
    return {"conn": conn, "concesiones": []}


def _proyectar_y_enterrar(conn, cuales) -> dict:
    """Deja la dimensión proyectada, entierra lo que se le diga y devuelve
    el contexto con la instantánea de **después de enterrar**, que es la
    que el paso de "no se ha escrito nada" tiene que ver intacta."""
    concesiones = _concesiones(F_CRUZ_ROJA)
    _sembrar(conn, concesiones)
    entidades.proyectar_entidades(conn)
    a_enterrar = cuales(concesiones)
    enterradas = _enterrar(conn, [c.id for c in a_enterrar])
    assert enterradas == len(a_enterrar), (enterradas, len(a_enterrar))
    return {
        "conn": conn,
        "concesiones": concesiones,
        "enterradas": a_enterrar,
        "instantanea": _instantanea(conn),
    }


@given(
    "a projected dimensión, and then every concesion buried in L1",
    target_fixture="contexto",
)
def _dado_todo_enterrado(conn):
    return _proyectar_y_enterrar(conn, lambda cs: cs)


@given(
    "a projected dimensión, and then all but a handful of its concesiones buried",
    target_fixture="contexto",
)
def _dado_casi_todo_enterrado(conn):
    """"Casi todo" se define por las **grafías supervivientes**, que es lo
    que mira `UMBRAL_MERMA`, y no por el número de filas: se dejan vivas
    las concesiones de tres grafías y se entierra el resto."""

    def _casi_todas(concesiones):
        vivas = sorted({c.beneficiario_raw for c in concesiones})[:3]
        return [c for c in concesiones if c.beneficiario_raw not in vivas]

    return _proyectar_y_enterrar(conn, _casi_todas)


@given(
    "a projected dimensión, and then one of its concesiones buried in L1",
    target_fixture="contexto",
)
def _dado_una_grafia_enterrada(conn):
    """El segundo contrapeso: una guarda que rechaza toda pérdida protege
    exactamente lo mismo que una que no existe. Se entierran las filas de
    **una sola** grafía -- la menos frecuente, para que la pérdida sea la
    más pequeña posible -- y la proyección tiene que aplicarse."""

    def _una_grafia(concesiones):
        recuentos: dict[str, list] = {}
        for c in concesiones:
            recuentos.setdefault(c.beneficiario_raw, []).append(c)
        elegida = min(recuentos.items(), key=lambda par: (len(par[1]), par[0]))
        return elegida[1]

    contexto = _proyectar_y_enterrar(conn, _una_grafia)
    contexto["grafia_perdida"] = contexto["enterradas"][0].beneficiario_raw
    return contexto


@given("every socket and the HTTP client are rigged to explode if touched")
def _dado_red_rota(contexto, monkeypatch):
    """Cuatro andamios independientes, cada uno capaz de tumbar el
    escenario por su cuenta: el constructor de sockets de la librería
    estándar, **la clase de socket en sí** (`connect`/`connect_ex`), y los
    constructores de `httpx.Client` y de `boe_agent.red.cliente.Cliente`.

    La clase, y no sólo el atributo del módulo, porque parchear
    `socket.socket` sustituye **el nombre en el módulo** y no la clase: un
    `from socket import socket as _sock` ligado en tiempo de import
    conserva la clase original y se salta ese andamio. Es la forma exacta
    que la unidad 4 midió escapándose. Por eso la clase se captura y se
    parchea ANTES de sustituir el atributo del módulo."""

    def _explota(*_args, **_kwargs):
        raise AssertionError(
            "se ha intentado tocar la red durante una proyección que es "
            "derivada y recomputable, y que por tanto no la necesita"
        )

    clase_socket = socket.socket
    monkeypatch.setattr(clase_socket, "connect", _explota)
    monkeypatch.setattr(clase_socket, "connect_ex", _explota)
    monkeypatch.setattr(socket, "socket", _explota)
    monkeypatch.setattr(httpx.Client, "__init__", _explota)
    monkeypatch.setattr(red_cliente.Cliente, "__init__", _explota)


@given(parsers.parse('a source fragment that reads "{fragmento}"'), target_fixture="contexto_red")
def _dado_fragmento(fragmento):
    return {"codigo": fragmento}


@given("the source of boe_agent.db.entidades", target_fixture="contexto_red")
def _dado_fuente_del_modulo():
    return {"codigo": Path(entidades.__file__).read_text(encoding="utf-8")}


@given("the source of boe_agent.comandos.entidades", target_fixture="contexto_red")
def _dado_fuente_del_enganche():
    """El fichero del `python -m`, que desde que el `_main` salió de
    `db/entidades.py` es **otro fichero** y no lo cubre el escenario de
    arriba. Es quien importa `conexion` y `migraciones`, así que es el que
    más cerca está de poder arrastrar un cliente sin querer."""
    return {"codigo": Path(comando_entidades.__file__).read_text(encoding="utf-8")}


def _funciones_publicas_del_modulo() -> dict[str, object]:
    """Las funciones públicas de `boe_agent.db.entidades`, **derivadas del
    módulo** y no de una lista escrita a mano.

    Revisión de dientes, M-2: la lista literal que había aquí ya estaba
    caduca -- le faltaba `cuota_de_utes`, pública desde la ronda de arreglo
    de la tarea 5 -- y su gemela de `tests/db/test_entidades.py` sí la tenía,
    así que las dos copias de la misma verdad ya discrepaban. Es el defecto
    que esta unidad persiguió un piso más abajo en `boe_agent.dominio.nif` y
    `boe_agent.dominio.mascara`. Una lista que enumera lo que existe envejece cada
    vez que alguien añade algo, y nadie se entera hasta que importa: añadir
    un `cuota_de_prueba(conn, cliente)` dejaba la tanda entera en verde con
    la restricción 4 incumplida en el fichero.

    Se filtra por `__module__` para no recoger lo que el módulo importa
    (`conectar`, `aplicar`): lo que se vigila es su superficie, no la de sus
    dependencias."""
    return {
        nombre: funcion
        for nombre, funcion in inspect.getmembers(entidades, inspect.isfunction)
        if funcion.__module__ == entidades.__name__ and not nombre.startswith("_")
    }


@given("the public functions of boe_agent.db.entidades", target_fixture="contexto_red")
def _dadas_las_funciones_publicas():
    return {"publicas": _funciones_publicas_del_modulo()}


# ---------------------------------------------------------------------------
# When
# ---------------------------------------------------------------------------


def _proyectar(contexto) -> None:
    try:
        contexto["resultado"] = entidades.proyectar_entidades(contexto["conn"])
    except entidades.ErrorIngesta as exc:  # DimensionVacia / DimensionMenguada
        contexto["error"] = exc


@when("the entidad dimension is projected")
def _proyecta(contexto):
    _proyectar(contexto)


@when("the entidad dimension is projected again")
def _proyecta_otra_vez(contexto):
    _proyectar(contexto)


@when("the entidad dimension is projected again with every statement spied on")
def _proyecta_espiada(contexto, monkeypatch):
    contexto["espia"] = _EspiaSQL(monkeypatch)
    _proyectar(contexto)


@when("the dimensión is recomputed through python -m boe_agent.comandos.entidades")
def _corre_el_cli(contexto, monkeypatch, capsys):
    """El enganche entero, que es el camino que un operador corre de
    verdad: aplica migraciones, proyecta y **confirma** -- el CLI es el
    llamante, y la transacción es del llamante.

    `migraciones.aplicar` termina con un `rollback()` deliberado, así que
    lo sembrado tiene que estar confirmado antes o desaparece bajo los
    pies de la proyección."""
    contexto["conn"].commit()
    monkeypatch.setattr(
        comando_entidades, "conectar", lambda: _ConexionQueNoSeCierra(contexto["conn"])
    )
    comando_entidades._main()
    contexto["salida"] = capsys.readouterr().out


@when("it is scanned for an import of the network client")
def _escanea(contexto_red):
    contexto_red["colados"] = nombres_de_red_importados(contexto_red["codigo"])


# ---------------------------------------------------------------------------
# Then: un NIF es una entidad
# ---------------------------------------------------------------------------


@then(parsers.parse("entidad holds exactly one row, and its nif is {nif}"))
def _una_sola_entidad(contexto, nif):
    filas = _filas_de_entidad(contexto["conn"])
    assert len(filas) == 1, filas
    (clave, nif_leido, *_resto) = filas[0]
    assert nif_leido == nif
    assert clave == f"nif:{nif}"
    contexto["clave"] = clave


@then("its grafías are exactly the distinct beneficiario_raw of its current concesiones")
def _la_relacion_de_grafias(contexto):
    """La **relación**, nunca un cardinal. Que el conjunto coincida es más
    fuerte que cualquier número: "133" lo cumplirían también 133 cadenas
    equivocadas."""
    conn = contexto["conn"]
    esperadas = set(_recuento_por_beneficiario(conn, contexto["clave"]))
    assert set(_grafias_de(conn, contexto["clave"])) == esperadas
    contexto["grafias_esperadas"] = esperadas


@then("more than one grafía was retained, so the relation is not met by a single nombre")
def _hay_mas_de_una_grafia(contexto):
    """Control positivo de la aserción anterior, y no un cardinal
    disfrazado: sin él la relación se cumpliría sobre una sola grafía y el
    escenario pasaría sobre una población que no ejercita nada."""
    assert len(contexto["grafias_esperadas"]) > 1


@then("the veces of every grafía equal the current concesiones that carry it")
def _las_veces_cuadran(contexto):
    conn = contexto["conn"]
    assert _grafias_de(conn, contexto["clave"]) == _recuento_por_beneficiario(
        conn, contexto["clave"]
    )


@then("its nombre_preferido is the grafía that most current concesiones carry")
def _el_nombre_preferido_es_el_mas_frecuente(contexto):
    conn = contexto["conn"]
    esperado = _mas_frecuente(_recuento_por_beneficiario(conn, contexto["clave"]))
    with conn.cursor() as cur:
        cur.execute(
            "SELECT nombre_preferido FROM entidad WHERE clave = %s", (contexto["clave"],)
        )
        (preferido,) = cur.fetchone()
    assert preferido == esperado
    # Y es una grafía observada, no una cadena fabricada por el camino.
    assert preferido in contexto["grafias_esperadas"]


@then(
    parsers.parse(
        "{primero} and {segundo} are two rows of entidad, each keyed by its own nif"
    )
)
def _dos_nifs_dos_entidades(contexto, primero, segundo):
    """Un nombre no es jamás una clave. La pareja es real y está medida:
    los dos NIF publican el mismo nombre en `organizaciones_2025-11-20.json`."""
    assert (primero, segundo) == NIFS_DEL_MISMO_NOMBRE
    conn = contexto["conn"]
    # Primero, que la trampa existe en esta población: si la fuente dejara
    # de publicar el mismo nombre bajo los dos NIF, el escenario pasaría
    # sin ejercitar nada y hay que enterarse.
    with conn.cursor() as cur:
        cur.execute(
            "SELECT nif_beneficiario, beneficiario_raw FROM concesion "
            "WHERE valid_to IS NULL AND nif_beneficiario = ANY(%s)",
            ([primero, segundo],),
        )
        publicados = dict(cur.fetchall())
    assert set(publicados) == {primero, segundo}, publicados
    sin_nif = {nif: raw.split(" ", 1)[-1] for nif, raw in publicados.items()}
    assert sin_nif[primero] == sin_nif[segundo], sin_nif

    with conn.cursor() as cur:
        cur.execute(
            "SELECT clave, nif FROM entidad WHERE nif = ANY(%s) ORDER BY nif",
            ([primero, segundo],),
        )
        filas = cur.fetchall()
    assert filas == [(f"nif:{primero}", primero), (f"nif:{segundo}", segundo)]
    contexto["pareja"] = publicados


@then("each of them keeps its own grafía, and neither carries the other's")
def _cada_uno_su_grafia(contexto):
    conn = contexto["conn"]
    for nif, raw in contexto["pareja"].items():
        otras = {r for n, r in contexto["pareja"].items() if n != nif}
        grafias = _grafias_de(conn, f"nif:{nif}")
        assert raw in grafias, (nif, grafias)
        assert not (otras & set(grafias)), (nif, grafias)


# ---------------------------------------------------------------------------
# Then: la cuota de no atribuidos
# ---------------------------------------------------------------------------


def _recuento_no_atribuidos(conn) -> tuple[int, int]:
    """El numerador y el denominador recontados **contra `concesion`**, que
    es la segunda opinión que hace que el paso no sea una tautología."""
    with conn.cursor() as cur:
        cur.execute(
            "SELECT count(*) FILTER (WHERE nif_beneficiario IS NULL), count(*) "
            "FROM concesion WHERE valid_to IS NULL"
        )
        return cur.fetchone()


@then(
    parsers.parse(
        "the cuota of no atribuidos is {numerador:d} of {denominador:d}, "
        "recounted against concesion"
    )
)
def _la_cuota_cuadra(contexto, numerador, denominador):
    conn = contexto["conn"]
    assert _recuento_no_atribuidos(conn) == (numerador, denominador)
    cuota = entidades.cuota_de_no_atribuidos(conn)
    assert (cuota.numerador, cuota.denominador) == (numerador, denominador)
    contexto["cuota"] = cuota


@then("the cuota is not zero, and it names its population")
def _la_cuota_no_es_cero(contexto):
    """Las dos mitades de la restricción 6. El "no es cero" es lo que
    separa esta fixtura de la de las unidades 2-4, donde la cuota es 0 % y
    un escenario que la afirmara pasaría para siempre sin vigilar nada."""
    cuota = contexto["cuota"]
    assert cuota.numerador > 0
    assert cuota.porcentaje is not None and cuota.porcentaje > 0
    assert round(cuota.porcentaje, 3) == 5.257
    assert "concesion WHERE valid_to IS NULL" in cuota.poblacion
    assert "no registros recibidos de la API" in cuota.poblacion


@then("it is computable again without projecting anything")
def _es_computable_sin_reproyectar(contexto):
    """"Computable" quiere decir esto y no otra cosa: se le puede
    preguntar a la base en cualquier momento, sin volver a proyectar. Se
    vuelve a preguntar y tiene que dar lo mismo."""
    conn = contexto["conn"]
    antes = _instantanea(conn)
    assert entidades.cuota_de_no_atribuidos(conn) == contexto["cuota"]
    assert _instantanea(conn) == antes, "preguntar por la cuota ha escrito algo"


@then(
    "the entidades without nif are one per distinct idPersona of the concesiones without nif"
)
def _los_no_atribuidos_no_se_funden(contexto):
    conn = contexto["conn"]
    with conn.cursor() as cur:
        cur.execute(
            "SELECT DISTINCT id_persona FROM concesion "
            "WHERE valid_to IS NULL AND nif_beneficiario IS NULL"
        )
        esperados = {fila[0] for fila in cur.fetchall()}
        cur.execute("SELECT clave, id_persona FROM entidad WHERE nif IS NULL")
        filas = cur.fetchall()
    assert {idp for _clave, idp in filas} == esperados
    assert {clave for clave, _idp in filas} == {f"idp:{idp}" for idp in esperados}
    contexto["sin_nif"] = esperados


@then("there is more than one of them, and none of them carries a fabricated nif")
def _ni_uno_solo_ni_fabricado(contexto):
    """Control positivo y restricción a la vez. Fundirlos todos en "una
    entidad sintética por fuente" -- que es lo que pedía la spec antes de
    la decisión O2 -- daría exactamente 1, y rellenar `nif` con un cubo
    (`'SIN-NIF'`) daría un valor con forma de clave publicada que nadie
    publicó."""
    assert len(contexto["sin_nif"]) > 1
    conn = contexto["conn"]
    with conn.cursor() as cur:
        cur.execute(
            "SELECT count(*) FROM entidad e WHERE e.nif IS NOT NULL AND NOT EXISTS ("
            "  SELECT 1 FROM concesion c "
            "  WHERE c.valid_to IS NULL AND c.nif_beneficiario = e.nif)"
        )
        (fabricados,) = cur.fetchone()
    assert fabricados == 0


@then(
    "the cuota of dinero no atribuido is the ayuda_equivalente without nif over the "
    "total, recounted against concesion"
)
def _la_cuota_de_dinero_cuadra(contexto):
    conn = contexto["conn"]
    with conn.cursor() as cur:
        cur.execute(
            "SELECT coalesce(sum(ayuda_equivalente) FILTER "
            "         (WHERE nif_beneficiario IS NULL), 0), "
            "       coalesce(sum(ayuda_equivalente), 0) "
            "FROM concesion WHERE valid_to IS NULL"
        )
        esperado = cur.fetchone()
    cuota = entidades.cuota_de_dinero_no_atribuido(conn)
    assert (cuota.numerador, cuota.denominador) == esperado
    assert isinstance(cuota.numerador, Decimal) and isinstance(cuota.denominador, Decimal)
    contexto["cuota_dinero"] = cuota


@then(
    parsers.parse(
        "it is {porcentaje:f} per cent, a different figure from the {otro:f} per cent "
        "of the records"
    )
)
def _el_dinero_no_es_la_misma_cifra(contexto, porcentaje, otro):
    """Las dos cuotas **no son la misma cifra**, y ésa es toda la razón por
    la que son dos funciones: los no atribuidos de este día son
    proporcionalmente más numerosos que ricos, y publicar una en lugar de
    la otra da una impresión distinta del mismo día."""
    dinero = contexto["cuota_dinero"].porcentaje
    registros = entidades.cuota_de_no_atribuidos(contexto["conn"]).porcentaje
    # `Cuota.porcentaje` devuelve `None` POR DISEÑO cuando no hay
    # denominador, así que ese `None` es un valor esperable del dominio y no
    # un accidente: si llega, el paso tiene que decir qué propiedad se
    # incumplió y no morir con un TypeError dentro de `round` (revisión de
    # dientes, m-7).
    assert dinero is not None, contexto["cuota_dinero"]
    assert registros is not None, "la cuota de registros se quedó sin denominador"
    assert round(dinero, 3) == porcentaje
    assert round(registros, 3) == otro
    assert round(dinero, 3) != round(registros, 3)


@then("it names ayuda_equivalente in its population, never importe")
def _la_poblacion_del_dinero(contexto):
    poblacion = contexto["cuota_dinero"].poblacion
    assert "ayuda_equivalente" in poblacion
    assert "importe" in poblacion and "sobrestima" in poblacion


# ---------------------------------------------------------------------------
# Then: la bandera de UTE
# ---------------------------------------------------------------------------


@then(
    parsers.parse(
        "the row of entidad for {nif} has es_ute {bandera} and forma_juridica {letra}"
    )
)
def _la_bandera_de_ute(contexto, nif, bandera, letra):
    conn = contexto["conn"]
    with conn.cursor() as cur:
        cur.execute(
            "SELECT es_ute, forma_juridica FROM entidad WHERE nif = %s", (nif,)
        )
        filas = cur.fetchall()
    assert len(filas) == 1, filas
    ((es_ute, forma_juridica),) = filas
    assert es_ute is {"true": True, "false": False}[bandera]
    assert forma_juridica == letra
    contexto["nif_de_la_ute"] = nif


@then("its nif is the string the source published, written verbatim")
def _el_nif_es_el_publicado(contexto):
    """Lo único que la proyección aporta a una columna generada: escribir
    en `nif` lo que la fuente publicó, sin tocarlo. Se contrasta contra
    `concesion`, no contra la fixtura."""
    conn = contexto["conn"]
    with conn.cursor() as cur:
        cur.execute(
            "SELECT DISTINCT nif_beneficiario FROM concesion WHERE valid_to IS NULL"
        )
        publicados = {fila[0] for fila in cur.fetchall()}
    assert publicados == {contexto["nif_de_la_ute"]}


# ---------------------------------------------------------------------------
# Then: la dimensión no se vacía ni se borra
# ---------------------------------------------------------------------------


@then("it refuses as an empty dimensión over a base that holds recuentos")
def _rechaza_por_vacia(contexto):
    """Mismo listón que su hermano de la merma, y llega tarde: la ronda de
    arreglo subió aquel paso al nivel de la propiedad y **éste se quedó
    fijando la prosa** (`"grafías con recuento" in str(error)`), a un
    escenario de distancia (revisión de dientes, M-1).

    Dos defectos en una línea, y el segundo era el de fondo: la única cifra
    que ese mensaje nombraba eran las **133 grafías**, mientras la dimensión
    sostenía **1.925 recuentos**. Es la misma confusión de magnitud que fue
    el Crítico 1 de la proyección en `DimensionMenguada`, viva en
    `DimensionVacia` -- y el título del paso ya decía *"over a base that
    holds recuentos"* mientras el paso no recontaba nada.

    Ahora se recuentan las dos contra `entidad_nombre` y se exigen las dos
    en el mensaje. `DimensionVacia` nombra hoy las dos, en el orden que
    importa: lo que se destruiría son recuentos, y las grafías son sólo las
    filas donde viven."""
    error = contexto.get("error")
    assert isinstance(error, entidades.DimensionVacia), contexto.get("resultado")
    assert "resultado" not in contexto

    mensaje = str(error)
    recuentos, grafias = _lo_que_sostenia_la_dimension(contexto)
    assert str(recuentos) in mensaje, (recuentos, mensaje)
    assert str(grafias) in mensaje, (grafias, mensaje)
    # Y las dos son distinguibles en esta población, o exigirlas no
    # distinguiría una guarda de la otra (mismo control positivo que su
    # hermano).
    assert recuentos > grafias, (recuentos, grafias)


def _lo_que_sostenia_la_dimension(contexto) -> tuple[int, int]:
    """`(recuentos, grafías distintas)` que la dimensión sostenía **antes**
    de esta pasada, leídos de la instantánea de `entidad_nombre`."""
    _entidades_antes, grafias_antes = contexto["instantanea"]
    return sum(veces for *_resto, veces in grafias_antes), len(grafias_antes)


@then(
    "it refuses as a menguada dimensión, naming what the dimensión held and what "
    "would survive"
)
def _rechaza_por_menguada(contexto):
    """El rojo tiene que llegar por el motivo correcto, y lo que el mensaje
    le debe a quien lo lee son **las dos cifras que comparó y el umbral**:
    sin ellas no se distingue una pérdida de tres de una de ciento treinta.

    **Las cifras, no el vocabulario.** La versión anterior de este paso
    exigía la palabra "supervivientes", y la ronda de arreglo la cambió a
    "recuentos" al cerrar su Crítico 1. Fijar la prosa de una excepción es
    exactamente la misma clase de error que afirmar un número de grafías:
    propiedad de la frase que alguien escribió, no de la guarda. Las dos
    cifras se recuentan aquí contra las tablas, así que la aserción sigue
    siendo falsable -- y es **más fuerte** que la que sustituye: la guarda
    vieja, que contaba grafías, nombraría 133 donde la dimensión sostenía
    1.925, y cae por este paso."""
    error = contexto.get("error")
    assert isinstance(error, entidades.DimensionMenguada), contexto.get("resultado")
    assert "resultado" not in contexto

    mensaje = str(error)
    sostenia, _grafias = _lo_que_sostenia_la_dimension(contexto)
    with contexto["conn"].cursor() as cur:
        cur.execute("SELECT count(*) FROM concesion WHERE valid_to IS NULL")
        (sobreviviria,) = cur.fetchone()
    assert str(sostenia) in mensaje, (sostenia, mensaje)
    assert str(sobreviviria) in mensaje, (sobreviviria, mensaje)
    assert f"{entidades.UMBRAL_MERMA:.0%}" in mensaje, mensaje


@then("the two figures it names are recuentos and not distinct grafías")
def _las_cifras_son_recuentos(contexto):
    """Control positivo de la población, y no una aserción de más: si cada
    grafía de esta fixtura llevara exactamente una fila, "recuentos" y
    "cadenas distintas" serían el mismo número y el paso anterior no podría
    distinguirlos -- pasaría igual con la guarda que el Crítico 1 arregló.
    Aquí no lo son: 1.925 recuentos sobre 133 grafías."""
    sostenia, grafias = _lo_que_sostenia_la_dimension(contexto)
    assert sostenia > grafias, (sostenia, grafias)


@then("entidad and entidad_nombre are byte for byte what they were, veces included")
def _nada_escrito(contexto):
    assert _instantanea(contexto["conn"]) == contexto["instantanea"]


@then("nothing is refused, and entidad and entidad_nombre are empty")
def _ni_rechazo_ni_filas(contexto):
    assert "error" not in contexto, contexto.get("error")
    assert _instantanea(contexto["conn"]) == ([], [])


@then("nothing is refused")
def _sin_rechazo(contexto):
    assert "error" not in contexto, contexto.get("error")


@then("the grafía that stopped appearing is still there, with veces zero")
def _la_grafia_se_retiene_a_cero(contexto):
    """"Nada se borra nunca" en su forma comprobable: la fila sigue, con
    `veces = 0`. Es literalmente para lo que existe `entidad_nombre` -- una
    versión histórica de `concesion` todavía la referencia."""
    conn = contexto["conn"]
    perdida = contexto["grafia_perdida"]
    with conn.cursor() as cur:
        cur.execute(
            "SELECT veces FROM entidad_nombre WHERE nombre_raw = %s", (perdida,)
        )
        filas = cur.fetchall()
    assert filas == [(0,)], (perdida, filas)
    # Y no queda ninguna fila vigente que la lleve, **en ninguna entidad**:
    # si quedara alguna, el cero no estaría demostrando la retención sino un
    # recuento cualquiera. Aquí la consulta va sin acotar a propósito (m-6):
    # lo que se afirma es sobre la tabla entera, no sobre esta entidad.
    assert perdida not in _recuento_por_beneficiario(conn)


@then("every other grafía keeps the veces of the concesiones that still carry it")
def _el_resto_cuadra_con_la_tabla(contexto):
    conn = contexto["conn"]
    clave = f"nif:{contexto['concesiones'][0].nif_beneficiario}"
    vigentes = _recuento_por_beneficiario(conn, clave)
    almacenadas = _grafias_de(conn, clave)
    assert {n: v for n, v in almacenadas.items() if v > 0} == vigentes


@then("no DELETE and no TRUNCATE reached the base, and the upserts did")
def _ni_delete_ni_truncate(contexto):
    """El canario está en la segunda mitad: sin exigir que los `INSERT`
    sí se vieran, "cero DELETE" sería cierto de un espía ciego y no de la
    proyección."""
    espia = contexto["espia"]
    for verbo in ("DELETE", "TRUNCATE", "DROP"):
        assert espia.contienen(verbo) == [], verbo
    assert espia.de_tipo("INSERT") != []
    assert any("ON CONFLICT" in s for s in espia.de_tipo("INSERT"))


# ---------------------------------------------------------------------------
# Then: sin red
# ---------------------------------------------------------------------------


@then("a network import is detected")
def _se_detecta_import(contexto_red):
    assert contexto_red["colados"] != []


@then("no network import is detected")
def _no_se_detecta_import(contexto_red):
    assert contexto_red["colados"] == []


@then("each of them declares exactly the parameters it is allowed to declare")
def _ninguna_funcion_recibe_un_cliente(contexto_red):
    """No basta con el import: una función podría recibir un objeto que
    construyó otro módulo. Se exige la lista **completa y exacta** de
    parámetros, así que uno de más rompe aquí aunque se llame `sesion` o
    `descargador`.

    **Por construcción, no por inventario** (M-2): se recorre lo que el
    módulo tiene hoy, así que una función pública nueva entra sola en la
    comprobación en vez de esperar a que alguien se acuerde de apuntarla.
    `conn` es el único parámetro que una función pública de aquí puede
    declarar; `_main` es el punto de entrada y no declara ninguno."""
    publicas = contexto_red["publicas"]
    # Canario: con el conjunto vacío -- un filtro mal escrito, un módulo
    # renombrado -- todo lo de abajo pasaría por vacuidad.
    assert publicas, entidades.__name__
    for nombre, funcion in sorted(publicas.items()):
        parametros = list(inspect.signature(funcion).parameters)
        assert parametros == ["conn"], (nombre, parametros)
    assert list(inspect.signature(comando_entidades._main).parameters) == []


@then("entidad and entidad_nombre hold the dimensión, read back from the tables")
def _el_cli_dejo_la_dimension(contexto, dsn_contenedor):
    """A la TABLA, y no al parte del CLI. Un `_main` que no proyectara nada
    e imprimiera un reparto a cero satisfaría cualquier comprobación sobre
    su salida.

    Y desde **otra conexión**, que es lo que distingue "escrito" de
    "confirmado": la conexión del escenario ve su propia transacción sin
    confirmar, así que quitarle el `commit()` a `_main` -- el único de todo
    el módulo, porque en este camino el llamante es el script -- la dejaría
    pasar igual. Una segunda conexión sólo ve lo confirmado."""
    conn = contexto["conn"]
    with _otra_conexion(dsn_contenedor, conn) as segunda:
        filas = _filas_de_entidad(segunda)
        assert len(filas) == 1, filas
        grafias = _grafias_de(segunda, filas[0][0])
        assert grafias == _recuento_por_beneficiario(segunda, filas[0][0])
        assert len(grafias) > 1


#: La forma que la restricción 6 le exige a toda cifra publicada:
#: `numerador/denominador`, **después** el porcentaje (o "sin denominador"),
#: y el nombre de la población entre corchetes. Es una forma, no un
#: inventario: vale para las tres cuotas que publicaba la tarea 5 y para las
#: seis que publica hoy, y seguirá valiendo para las que vengan.
_LINEA_DE_CUOTA = re.compile(
    r"^ {2}(?P<etiqueta>[^:]+): "
    r"(?P<numerador>-?[\d.]+)/(?P<denominador>-?[\d.]+) = "
    r"(?P<porcentaje>sin denominador|-?[\d.]+%)"
    r" {2}\[(?P<poblacion>.+)\]$"
)


#: La otra forma declarada de la salida: el **reparto**, cuyo denominador
#: (`N concesiones vigentes`) va en la misma línea que el desglose que lo
#: usa, y cuyas cifras van cada una pegada a lo que cuentan.
_CABECERA_DEL_REPARTO = re.compile(r"\d+ concesiones vigentes")
_ITEM_DEL_REPARTO = re.compile(r"\d+ [^\d,;]+")


def _es_linea_de_reparto(linea: str) -> bool:
    """La segunda de las **dos** formas que puede tomar una línea de la
    salida del CLI. Declararla es lo que permite exigir que no haya una
    tercera."""
    partes = linea.split("; ")
    if not _CABECERA_DEL_REPARTO.fullmatch(partes[0]):
        return False
    for grupo in partes[1:]:
        if ": " not in grupo:
            return False
        _nombre, items = grupo.split(": ", 1)
        if not all(_ITEM_DEL_REPARTO.fullmatch(i) for i in items.split(", ")):
            return False
    return True


@then("every cifra it published carries its denominador and the name of its población")
def _ninguna_cifra_sale_suelta(contexto):
    """La restricción 6 como **propiedad de la salida entera**, y no como
    un recuento de líneas.

    La versión anterior de este paso exigía `len(lineas) == 3`, y la ronda
    de arreglo lo puso rojo publicando tres cuotas más. Cuántas cifras
    publica el reparto es una decisión de la proyección que crece cuando
    aprende a medir algo nuevo: contarlas es afirmar una propiedad de la
    ventana, igual que afirmar un número de grafías. Lo que no puede
    cambiar es que ninguna salga suelta -- y eso se comprueba por la forma,
    sobre todas las líneas y en los dos sentidos."""
    salida = contexto["salida"]
    todas = salida.splitlines()
    lineas = [l for l in todas if l.startswith("  ")]
    # Canario: sin esto, un `_informar` que no imprimiera ninguna cuota
    # satisfaría por vacuidad todo lo que viene detrás.
    assert lineas, salida
    for linea in lineas:
        assert _LINEA_DE_CUOTA.match(linea), linea
        assert _LINEA_DE_CUOTA.match(linea)["poblacion"].strip(), linea
    # **Toda línea de la salida** es una de las DOS formas declaradas, y no
    # hay una tercera. Revisión de dientes, M-3: la versión anterior miraba
    # las líneas sangradas y, por el converso, las que llevan `%` -- así que
    # un `print(f"entidades sin clasificar: {n}")` pelado, sin sangría y sin
    # porcentaje, no entraba en ninguna de las dos y pasaba. Era la guarda
    # satisfecha mientras la propiedad se incumplía, sobre una de las dos
    # entregas de esta unidad.
    repartos = [l for l in todas if _es_linea_de_reparto(l)]
    for linea in todas:
        assert _LINEA_DE_CUOTA.match(linea) or _es_linea_de_reparto(linea), linea
    # Y el reparto es uno y va primero: dos cabeceras querrían decir que
    # alguien publicó una cifra que casa con la forma por accidente.
    assert len(repartos) == 1, repartos
    assert todas[0] == repartos[0], todas[:2]


@then(
    "the cuotas the unit publishes are among them, and no cuota without denominador "
    "reads as zero per cent"
)
def _las_cuotas_de_la_unidad_y_el_denominador_cero(contexto):
    """Las dos mitades que sí son del criterio y no del inventario.

    La primera: las cuotas que esta unidad entrega -- la de no atribuidos y
    la de su dinero -- siguen publicándose. Se nombran ellas, no su
    cardinal.

    La segunda: una cuota sobre una población vacía se publica como **sin
    denominador**, nunca como "0,000 %". Es la decisión de `Cuota.porcentaje`
    (`None` y no `0.0`) vista desde donde la lee un operador, y publicar un
    cero tranquilizador donde no hay nada medido es la forma exacta del
    defecto que este proyecto lleva veintiuna veces registrado. Hoy la
    ejercita `recuentos conservados: 0/0` en la primera pasada, así que la
    rama no es teórica."""
    lineas = [l for l in contexto["salida"].splitlines() if l.startswith("  ")]
    etiquetas = {_LINEA_DE_CUOTA.match(l)["etiqueta"] for l in lineas}
    assert {"no atribuidos", "dinero no atribuido"} <= etiquetas, etiquetas

    sin_denominador = [
        l for l in lineas if Decimal(_LINEA_DE_CUOTA.match(l)["denominador"]) == 0
    ]
    # Control positivo: que haya alguna, o la comprobación de abajo no
    # vigilaría nada en esta salida.
    assert sin_denominador, lineas
    for linea in sin_denominador:
        assert _LINEA_DE_CUOTA.match(linea)["porcentaje"] == "sin denominador", linea
