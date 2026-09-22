"""Bindings de pytest-bdd para la unidad P1 ("el tipo sin clasificar se
cuenta"): `Q2866001G` tipa como `sin_animo_lucro` sólo a través de la lista
curada (`Q` no tiene fila de prefijo), un prefijo sin mapeo se escribe como
`sin_clasificar` y nunca `NULL`, y el comando nombra la población de la
cuota (`entidades con NIF`, no `entidades`).

## La regla que ordena todos los pasos de este fichero

**Ningún `Then` mira un campo de `ResultadoEntidades`**, con la única
excepción declarada del escenario 3: ahí el objeto de la prueba *es* el
informe impreso por `_informar`, así que ese `Then` lee la salida de
`capsys` -- no `ResultadoEntidades` directamente -- y no hay una segunda
fuente independiente que pedirle a la impresión misma. Los otros dos
escenarios lanzan su propio `SELECT` contra `entidad`, contra el fichero de
prefijos o contra `v_cobertura`, nunca contra el resultado de la
proyección.

## Por qué este módulo reimplementa su propio andamiaje

Mismo motivo que `tests/bdd/test_entidades.py`: es un fichero de test, no
una librería compartida, y una dependencia entre tandas podría romper ésta
por un cambio pensado sólo para la otra. La siembra de `concesion` es un
`INSERT` directo -- la proyección lee `concesion`, no L0 ni la red -- y la
fila de Cruz Roja sale del parser real sobre la fixtura verbatim, así que
`nif_beneficiario` es el que extrae el código de producción y no uno
escrito a mano aquí.

Los `.feature` viven en `tests/bdd/features/unidades/`. Registro fijo:
palabras clave en inglés, sustantivos del dominio en español y literales;
comentarios y docstrings en español.
"""

import copy
import json
from decimal import Decimal
from pathlib import Path

import pytest
from pytest_bdd import given, scenarios, then, when

from boe_agent.comandos import entidades as comando_entidades
from boe_agent.db import entidades
from boe_agent.db.migraciones import DIRECTORIO_POR_DEFECTO, aplicar
from boe_agent.dominio import tipo_entidad as dominio_tipo_entidad
from boe_agent.parseo.concesiones import (
    PARSER_VERSION,
    Concesion,
    indice_de_instrumentos,
    parsear,
)

scenarios("features/unidades/unidad-p1-el-tipo-sin-clasificar-se-cuenta.feature")

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"

F_CRUZ_ROJA = "concesiones_nif_Q2866001G.json"

#: NIF sintético con prefijo `N` -- entidad extranjera, sin fila en el
#: fichero de prefijos: ni `sin_clasificar` por regla explícita (como `V`)
#: ni curado (no empieza por `Q`), así que cae en el default total de
#: `tipo_de`.
NIF_N = "N0085425G"

SOURCE_URL = "https://fixture/bdd-unidad-p1"


def _cargar(nombre: str) -> dict:
    return json.loads((FIXTURES / nombre).read_text(encoding="utf-8"))


def _indice_instrumentos() -> dict[str, int]:
    return indice_de_instrumentos(
        [(t["id"], t["descripcion"]) for t in _cargar("instrumentos.json")]
    )


INSTRUMENTOS = _indice_instrumentos()


def _concesiones(nombre: str) -> list[Concesion]:
    concesiones = []
    for registro in copy.deepcopy(_cargar(nombre)["registros"]):
        resultado = parsear(registro, instrumentos=INSTRUMENTOS)
        assert isinstance(resultado, Concesion), resultado
        concesiones.append(resultado)
    return concesiones


_COLUMNAS = list(Concesion._fields) + ["source_url", "parser_version"]


def _sembrar(conn, concesiones: list[Concesion]) -> None:
    marcadores = ", ".join(f"%({c})s" for c in _COLUMNAS)
    with conn.cursor() as cur:
        cur.executemany(
            f"INSERT INTO concesion ({', '.join(_COLUMNAS)}) VALUES ({marcadores})",
            [
                {**c._asdict(), "source_url": SOURCE_URL, "parser_version": PARSER_VERSION}
                for c in concesiones
            ],
        )


def _fila_n(base: Concesion) -> Concesion:
    """Una `Concesion` sintética con NIF `N0085425G`, derivada de una real
    para conservar el resto de campos válidos frente al esquema. Sintética
    y declarada: la población real de la fixtura de Cruz Roja no trae
    ningún prefijo `N`."""
    return base._replace(
        id=base.id + 900_000_001,
        cod_concesion=f"{base.cod_concesion}-N",
        nif_beneficiario=NIF_N,
        beneficiario_raw=f"{NIF_N} ENTIDAD EXTRANJERA DE PRUEBA (SINTETICA)",
        id_persona=base.id_persona + 900_000_001,
        ayuda_equivalente=Decimal("250.50"),
    )


@pytest.fixture
def conn(conexion_bd):
    aplicar(conexion_bd, DIRECTORIO_POR_DEFECTO)
    return conexion_bd


# ---------------------------------------------------------------------------
# Given
# ---------------------------------------------------------------------------


@given("the concesiones of the NIF Q2866001G are current in L1", target_fixture="contexto")
def _dado_cruz_roja(conn):
    _sembrar(conn, _concesiones(F_CRUZ_ROJA))
    return {"conn": conn}


@given(
    "a current concesion whose beneficiario NIF starts with N",
    target_fixture="contexto",
)
def _dado_nif_n(conn):
    base = _concesiones(F_CRUZ_ROJA)[0]
    _sembrar(conn, [_fila_n(base)])
    return {"conn": conn}


# ---------------------------------------------------------------------------
# When
# ---------------------------------------------------------------------------


@when("the entidad dimension is projected")
def _cuando_proyectado(contexto):
    contexto["resultado"] = entidades.proyectar_entidades(contexto["conn"])


@when("the entidad dimension is projected and the report is printed")
def _cuando_proyectado_e_informado(contexto, capsys):
    resultado = entidades.proyectar_entidades(contexto["conn"])
    contexto["resultado"] = resultado
    capsys.readouterr()  # descarta lo que hubiera antes de este paso
    comando_entidades._informar(resultado)
    contexto["salida"] = capsys.readouterr().out


# ---------------------------------------------------------------------------
# Then
# ---------------------------------------------------------------------------


@then("the entidad Q2866001G has tipo_entidad sin_animo_lucro")
def _entonces_cruz_roja_tipa(contexto):
    with contexto["conn"].cursor() as cur:
        cur.execute("SELECT tipo_entidad FROM entidad WHERE nif = %s", ("Q2866001G",))
        fila = cur.fetchone()
    assert fila is not None
    assert fila[0] == "sin_animo_lucro"


@then("the prefix file has no row for Q")
def _entonces_sin_fila_q():
    prefijos = dominio_tipo_entidad.cargar_prefijos()
    excepciones = dominio_tipo_entidad.cargar_excepciones()
    assert "Q" not in prefijos
    # El acierto no es vacío: la excepción existe y es la que decide.
    assert excepciones["Q2866001G"] == "sin_animo_lucro"


@then("that entidad has tipo_entidad sin_clasificar and not NULL")
def _entonces_n_sin_clasificar(contexto):
    with contexto["conn"].cursor() as cur:
        cur.execute("SELECT tipo_entidad FROM entidad WHERE nif = %s", (NIF_N,))
        fila = cur.fetchone()
    assert fila is not None
    assert fila[0] is not None
    assert fila[0] == "sin_clasificar"


@then(
    "v_cobertura serves beneficiario sin tipo de entidad as one over the entidades con NIF"
)
def _entonces_v_cobertura(contexto):
    conn = contexto["conn"]
    with conn.cursor() as cur:
        cur.execute(
            "SELECT numerador, denominador, poblacion FROM v_cobertura "
            "WHERE libro = %s AND figura = %s",
            ("concesiones", "beneficiario sin tipo de entidad"),
        )
        fila = cur.fetchone()
    assert fila is not None
    numerador, denominador, poblacion = fila
    with conn.cursor() as cur:
        cur.execute("SELECT count(*) FROM entidad WHERE nif IS NOT NULL")
        (total_con_nif,) = cur.fetchone()
    assert (numerador, denominador) == (1, total_con_nif)
    assert poblacion == "entidades con NIF"


@then("the printed line for sin tipo de entidad carries the population of entidades con NIF")
def _entonces_linea_impresa(contexto):
    salida = contexto["salida"]
    cuota = contexto["resultado"].cuota_sin_clasificar
    prefijo = f"  sin tipo de entidad: {cuota.numerador}/{cuota.denominador} = "
    lineas = [l for l in salida.splitlines() if l.startswith(prefijo)]
    assert len(lineas) == 1, salida
    assert lineas[0].endswith(f"[{entidades.POBLACION_ENTIDADES_CON_NIF}]"), lineas
    assert f"[{entidades.POBLACION_ENTIDADES}]" not in lineas[0]
