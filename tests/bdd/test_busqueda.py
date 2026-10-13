"""Bindings de pytest-bdd para la unidad P3 ("toda grafía encuentra su
entidad"): `CREU ROJA`, `CRUZ VERMELLA` y `CRUZ ROJA ESPAÃ‘OLA` resuelven a
`Q2866001G` y a nadie más, una consulta corrompida encuentra lo mismo que
la limpia sin que ninguna grafía cruda se toque, y el informe de
`comandos.buscar` nombra la consulta y las cuatro cuentas sin un solo
porcentaje. Criterios P3-C1, C2, C4 y C6 del diseño
(`docs/superpowers/specs/2026-09-23-unidad-p3-busqueda-design.md` §4).

## La regla que ordena todos los pasos de este fichero

Cada `Then` lanza su propio `SELECT` contra `buscar_entidades`,
`buscar_convocatorias` o `entidad_nombre`, y donde afirma una cifra de la
fixtura la CALCULA leyendo el fichero en el propio paso, nunca la copia del
diseño. Los `When` sólo dicen qué se busca. La excepción declarada es el
escenario 3: su objeto *es* el informe impreso por `buscar._informar`, así
que ese `Then` lee la salida de `capsys`; los cuatro conjuntos que se le
pasan salen de `SELECT`s propios de este fichero, no de `_main`, y la
cuenta de convocatorias que el resumen debe decir sale de otro `SELECT`.

## Por qué la base se migra hasta `0017` y `0018` se aplica DESPUÉS

"Lo crudo no se toca" sólo es falsable si `0018` corre sobre grafías que ya
existen: aplicada sobre una base vacía, un `UPDATE entidad_nombre` metido
en la migración no tocaría ninguna fila y el escenario 2 seguiría verde.
Así que el `Given` migra una copia de `migraciones/` sin `0018`, siembra,
proyecta, confirma, y sólo entonces aplica el directorio real -- la misma
maniobra que hacía `tests/db/test_busqueda.py::TestLoCrudoNoSeToca`, reescrita
aquí; aquella clase se borró el 2026-10-13, cuando la huella de `0018` pasó a
fijarse en `tests/db/test_migraciones_congeladas.py`.

## Por qué hay un señuelo

Con una sola entidad sembrada, "exactamente una entidad" no puede fallar.
El señuelo es una concesión sintética, derivada de un registro real de la
fixtura con otro NIF, otro `id_persona` y la grafía `FUNDACION CASA ROJA`:
comparte `ROJA` con Cruz Roja y ninguna otra palabra, así que una consulta
que se quedase sólo con `ROJA` lo devolvería también.

## Por qué este módulo reimplementa su propio andamiaje

Mismo motivo que `tests/bdd/test_tipo_entidad.py`: es un fichero de test,
no una librería compartida. La siembra de `concesion` es un `INSERT`
directo -- la proyección lee `concesion`, no L0 ni la red -- y cada fila
sale del parser real sobre el registro verbatim de la fixtura.

Los `.feature` viven en `tests/bdd/features/unidades/`. Registro fijo:
palabras clave en inglés, sustantivos del dominio en español y literales;
comentarios y docstrings en español.
"""

import copy
import json
import re
import shutil
from pathlib import Path

import pytest
from pytest_bdd import given, scenarios, then, when

from boe_agent.comandos import buscar
from boe_agent.db import entidades
from boe_agent.db.migraciones import DIRECTORIO_POR_DEFECTO, aplicar
from boe_agent.parseo.concesiones import (
    PARSER_VERSION,
    Concesion,
    indice_de_instrumentos,
    parsear,
)
from tests.db.test_busqueda import DEPENDEN_DE_0018

scenarios("features/unidades/unidad-p3-toda-grafia-encuentra-su-entidad.feature")

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"

F_CRUZ_ROJA = "concesiones_nif_Q2866001G.json"

NIF_CRUZ_ROJA = "Q2866001G"
CLAVE_CRUZ_ROJA = f"nif:{NIF_CRUZ_ROJA}"

NIF_SENUELO = "B12345674"

SOURCE_URL = "https://fixture/bdd-unidad-p3"

#: Las tres consultas del criterio de la unidad (diseño §4, P3-C1).
CONSULTAS_DE_LA_UNIDAD = ("CREU ROJA", "CRUZ VERMELLA", "CRUZ ROJA ESPAÃ‘OLA")

#: Un nombre que ninguna grafía de la población contiene: el control
#: negativo del escenario 1.
CONSULTA_SIN_GRAFIA = "ZZZQXJ"

CORROMPIDA = "ESPA¿OLA"
LIMPIA = "ESPAÑOLA"

#: `ESPAÑOLA` como PALABRA entera en sus siete formas: la limpia y las seis
#: familias. Palabra entera porque la búsqueda trabaja por lexemas:
#: `ESPAÑOLACUENCA`, una grafía real de la fixtura, contiene la cadena y no
#: es la palabra, y ningún normalizador la parte.
_PALABRA_ESPANOLA = re.compile(r"(?<!\w)ESPA(?:Ñ|¿|Ã¿|Ð|Ã‘|Ã\?|&XD1)OLA(?!\w)")

#: Las seis familias tal y como la fixtura corrompe `ESPAÑOLA`: el `Then`
#: comprueba que la población las lleva todas, o la cota no probaría nada.
_FAMILIAS = ("ESPA¿OLA", "ESPAÃ¿OLA", "ESPAÐOLA", "ESPAÃ‘OLA", "ESPAÃ?OLA", "ESPA&XD1OLA")

CONSULTA_INFORME = "CREU ROJA"

#: Cada corpus del informe y la función que lo sirve, en el orden del
#: resumen de `buscar._informar`.
FUNCIONES = (
    ("entidades", "buscar_entidades"),
    ("convocantes", "buscar_convocantes"),
    ("órganos", "buscar_organos"),
    ("convocatorias", "buscar_convocatorias"),
    ("adjudicatarios", "buscar_adjudicatarios"),
)


def _cargar(nombre: str) -> dict:
    return json.loads((FIXTURES / nombre).read_text(encoding="utf-8"))


def _beneficiarios_de_la_fixtura() -> set[str]:
    return {r["beneficiario"] for r in _cargar(F_CRUZ_ROJA)["registros"]}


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


def _senuelo(base: Concesion) -> Concesion:
    """Sintética y declarada: la fixtura no trae ninguna otra entidad."""
    return base._replace(
        id=base.id + 800_000_001,
        cod_concesion=f"{base.cod_concesion}-SENUELO",
        nif_beneficiario=NIF_SENUELO,
        beneficiario_raw=f"{NIF_SENUELO} FUNDACION CASA ROJA",
        id_persona=base.id_persona + 800_000_001,
    )


def _buscar_entidades(conn, texto: str) -> list[dict]:
    with conn.cursor() as cur:
        cur.execute("SELECT * FROM buscar_entidades(%s)", (texto,))
        columnas = [d.name for d in cur.description]
        return [dict(zip(columnas, f, strict=True)) for f in cur.fetchall()]


@pytest.fixture
def conn(conexion_bd):
    return conexion_bd


# ---------------------------------------------------------------------------
# Given
# ---------------------------------------------------------------------------


@given(
    "the concesiones of the NIF Q2866001G are current in L1 on a base without 0018",
    target_fixture="contexto",
)
def _dado_cruz_roja(conn, tmp_path):
    hasta_0017 = tmp_path / "migraciones"
    hasta_0017.mkdir()
    for fichero in DIRECTORIO_POR_DEFECTO.glob("*.sql"):
        if not fichero.name.startswith(DEPENDEN_DE_0018):
            shutil.copyfile(fichero, hasta_0017 / fichero.name)
    aplicar(conn, hasta_0017)
    with conn.cursor() as cur:
        cur.execute("SELECT to_regprocedure('buscar_entidades(text)') IS NULL")
        assert cur.fetchone()[0], "la base ya tiene 0018: el Given no probaría nada"
    concesiones = _concesiones(F_CRUZ_ROJA)
    _sembrar(conn, concesiones)
    return {"conn": conn, "base_del_senuelo": concesiones[0]}


@given("a decoy entidad that shares only ROJA with them is current in L1")
def _dado_senuelo(contexto):
    _sembrar(contexto["conn"], [_senuelo(contexto["base_del_senuelo"])])


@given("the entidad dimension is projected")
def _dado_proyectada(contexto):
    conn = contexto["conn"]
    entidades.proyectar_entidades(conn)
    conn.commit()  # la FK diferida de `0008` se comprueba aquí


@given("migration 0018 is applied over them")
def _dado_0018(contexto):
    assert aplicar(contexto["conn"], DIRECTORIO_POR_DEFECTO) == [
        "0018_busqueda", "0024_buscar_adjudicatarios"
    ]


# ---------------------------------------------------------------------------
# When
# ---------------------------------------------------------------------------


@when('each of "CREU ROJA", "CRUZ VERMELLA" and "CRUZ ROJA ESPAÃ‘OLA" is searched')
def _cuando_las_tres(contexto):
    contexto["consultas"] = CONSULTAS_DE_LA_UNIDAD


@when(
    'the corrupted spelling "ESPA¿OLA" and the clean spelling "ESPAÑOLA" are searched'
)
def _cuando_corrompida_y_limpia(contexto):
    contexto["consultas"] = (CORROMPIDA, LIMPIA)


@when('the buscar report is printed for "CREU ROJA"')
def _cuando_se_imprime(contexto, capsys):
    conn = contexto["conn"]
    resultados = {}
    with conn.cursor() as cur:
        for corpus, funcion in FUNCIONES:
            cur.execute(f"SELECT * FROM {funcion}(%s)", (CONSULTA_INFORME,))
            resultados[corpus] = cur.fetchall()
    capsys.readouterr()
    buscar._informar(CONSULTA_INFORME, resultados)
    contexto["lineas"] = [l for l in capsys.readouterr().out.splitlines() if l.strip()]


# ---------------------------------------------------------------------------
# Then
# ---------------------------------------------------------------------------


@then("each search returns exactly one entidad and its nif is Q2866001G")
def _entonces_una_entidad(contexto):
    conn = contexto["conn"]
    # El señuelo existe y `ROJA` sola lo alcanza: sin esto, "exactamente
    # una" podría ser verde porque el señuelo no se proyectó.
    assert {f["nif"] for f in _buscar_entidades(conn, "roja")} == {
        NIF_CRUZ_ROJA,
        NIF_SENUELO,
    }
    for consulta in contexto["consultas"]:
        filas = _buscar_entidades(conn, consulta)
        assert len(filas) == 1, (consulta, filas)
        assert filas[0]["nif"] == NIF_CRUZ_ROJA, (consulta, filas)


@then("a search for a name that no grafía contains returns no entidad")
def _entonces_control_negativo(contexto):
    conn = contexto["conn"]
    with conn.cursor() as cur:
        cur.execute(
            "SELECT count(*) FROM entidad_nombre WHERE upper(nombre_raw) LIKE %s",
            (f"%{CONSULTA_SIN_GRAFIA}%",),
        )
        assert cur.fetchone()[0] == 0
    assert _buscar_entidades(conn, CONSULTA_SIN_GRAFIA) == []


@then("both return Q2866001G with the same grafias_coincidentes and veces_coincidentes")
def _entonces_misma_fila(contexto):
    conn = contexto["conn"]
    corrompida, limpia = (_buscar_entidades(conn, c) for c in contexto["consultas"])
    assert [f["nif"] for f in corrompida] == [NIF_CRUZ_ROJA], corrompida
    assert [f["nif"] for f in limpia] == [NIF_CRUZ_ROJA], limpia
    assert (
        corrompida[0]["grafias_coincidentes"],
        corrompida[0]["veces_coincidentes"],
    ) == (limpia[0]["grafias_coincidentes"], limpia[0]["veces_coincidentes"])


@then(
    "that count is at least the number of fixture spellings carrying ESPAÑOLA as a"
    " whole word in any of its seven forms"
)
def _entonces_cota(contexto):
    esperadas = {b for b in _beneficiarios_de_la_fixtura() if _PALABRA_ESPANOLA.search(b)}
    # La población tiene que llevar las seis familias, o la cota no prueba
    # que las corrompidas cuenten.
    for familia in _FAMILIAS:
        assert any(familia in b for b in esperadas), familia
    conn = contexto["conn"]
    for consulta in contexto["consultas"]:
        (fila,) = _buscar_entidades(conn, consulta)
        assert fila["grafias_coincidentes"] >= len(esperadas), (consulta, fila)


@then(
    "every nombre_raw of Q2866001G in entidad_nombre is byte-identical to a"
    " beneficiario of the fixture"
)
def _entonces_crudo_intacto(contexto):
    with contexto["conn"].cursor() as cur:
        cur.execute(
            "SELECT nombre_raw FROM entidad_nombre WHERE entidad_clave = %s",
            (CLAVE_CRUZ_ROJA,),
        )
        grafias = [f[0] for f in cur.fetchall()]
    beneficiarios = _beneficiarios_de_la_fixtura()
    # Byte a byte: la comparación es de `bytes`, no de texto normalizado.
    assert {g.encode("utf-8") for g in grafias} == {
        b.encode("utf-8") for b in beneficiarios
    }
    assert len(grafias) == len(beneficiarios)
    assert any("¿" in g for g in grafias), "la población no lleva mojibake"


@then("the first printed line names the query and the four counts")
def _entonces_resumen(contexto):
    with contexto["conn"].cursor() as cur:
        cur.execute("SELECT count(*) FROM buscar_convocatorias(%s)", (CONSULTA_INFORME,))
        (convocatorias,) = cur.fetchone()
        cur.execute("SELECT count(*) FROM buscar_adjudicatarios(%s)", (CONSULTA_INFORME,))
        (adjudicatarios,) = cur.fetchone()
    assert contexto["lineas"][0] == (
        f'"{CONSULTA_INFORME}": 1 entidades · 0 convocantes · 0 órganos'
        f" · {convocatorias} convocatorias · {adjudicatarios} adjudicatarios"
    ), contexto["lineas"][:2]


@then("no printed line contains a percent sign")
def _entonces_sin_porcentaje(contexto):
    assert contexto["lineas"]
    assert all("%" not in l for l in contexto["lineas"])
