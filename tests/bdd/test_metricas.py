"""Bindings de pytest-bdd para la unidad P7 ("ninguna métrica sin sus
compañeras"): la concentración de un convocante {60, 30, 10} es exacta y
sus dos beneficiarios sin NIF cuentan por idPersona, el informe de
`comandos.metricas` imprime cada métrica con sus compañeras, el aviso antes
de la composición y las cuotas como pares, y ninguna vista `v_metrica_*`
define una cifra de cobertura. Criterios P7-C1, C5 y C6 del diseño
(`docs/superpowers/specs/2026-09-23-unidad-p7-metricas-design.md` §2, §3).

## La regla que ordena todos los pasos de este fichero

Cada `Then` lanza su propio `SELECT` o lee su propia salida capturada; los
`When` sólo dicen qué se lee. La siembra se reescribe aquí, sin importar
los ayudantes de `tests/db/`: el escenario tiene que entenderse leyendo
este fichero. Toda siembra se confirma antes de `_main`, porque
`db.lectura.leer` deshace la transacción tras cada lectura.
"""

import re
from decimal import Decimal

import pytest
from pytest_bdd import given, scenarios, then, when

from boe_agent.comandos import metricas
from boe_agent.db.convocantes import proyectar_convocantes
from boe_agent.db.migraciones import DIRECTORIO_POR_DEFECTO, aplicar
from tests.apoyo.p7 import PROHIBIDOS

scenarios("features/unidades/unidad-p7-ninguna-metrica-sin-sus-companeras.feature")

SOURCE_URL = "https://fixture/bdd-unidad-p7"
PARSER_VERSION = "bdd-unidad-p7"
PATRON_METRICA = r"v\_metrica\_%"


def _todo(conn, consulta: str, parametros=()):
    with conn.cursor() as cur:
        cur.execute(consulta, parametros)
        return cur.fetchall()


def _concesion(i: int, nif, id_persona: int, euros: str) -> dict:
    """Una concesión vigente mínima que las CHECK de `0007` aceptan; todas
    del mismo convocante (mismos `nivel1..3`)."""
    return {
        "id": 970_000 + i,
        "cod_concesion": f"P7{970_000 + i}",
        "fecha_concesion": "2025-01-15",
        "fecha_alta": "2025-01-16",
        "nif_beneficiario": nif,
        "beneficiario_raw": "BENEFICIARIO SINTETICO",
        "id_persona": id_persona,
        "importe": Decimal(euros),
        "ayuda_equivalente": Decimal(euros),
        "ayuda_supera_importe": False,
        "instrumento": 1,
        "instrumento_raw": "SUBVENCION",
        "id_convocatoria": 1,
        "numero_convocatoria": "NC1",
        "convocatoria": "CONVOCATORIA",
        "descripcion_cooficial": None,
        "nivel1": "ESTADO",
        "nivel2": "MINISTERIO DE X",
        "nivel3": "DIRECCION GENERAL DE Y",
        "codigo_invente": None,
        "url_br": None,
        "tiene_proyecto": False,
        "content_hash": f"{970_000 + i:064x}",
        "fila_hash": f"{970_000 + i:064x}",
        "source_url": SOURCE_URL,
        "parser_version": PARSER_VERSION,
    }


class ConexionQueNoSeCierra:
    """`_main` cierra la conexión que abre; el escenario sigue leyendo."""

    def __init__(self, conn):
        self._conn = conn

    def __getattr__(self, nombre):
        return getattr(self._conn, nombre)

    def close(self):
        pass


def _bloques(lineas: list[str]) -> list[list[str]]:
    """Cada bloque empieza en una línea `## `; lo anterior al primero se
    descarta."""
    bloques = []
    for linea in lineas:
        if linea.startswith("## "):
            bloques.append([linea])
        elif bloques:
            bloques[-1].append(linea)
    return bloques


@pytest.fixture
def conn(conexion_bd):
    aplicar(conexion_bd, DIRECTORIO_POR_DEFECTO)
    return conexion_bd


# ---------------------------------------------------------------------------
# Given
# ---------------------------------------------------------------------------


@given(
    "a convocante with current grants to three recipients of 60, 30 and 10 euros,"
    " two of them without NIF and with different idPersona",
    target_fixture="contexto",
)
def _dado_convocante(conn):
    filas = [
        _concesion(0, "A08435356", 1001, "60"),
        _concesion(1, None, 2002, "30"),
        _concesion(2, None, 3003, "10"),
    ]
    columnas = list(filas[0])
    with conn.cursor() as cur:
        cur.executemany(
            f"INSERT INTO concesion ({', '.join(columnas)})"
            f" VALUES ({', '.join(f'%({c})s' for c in columnas)})",
            filas,
        )
    proyectar_convocantes(conn)
    conn.commit()
    return {"conn": conn}


@given("the migrated base", target_fixture="contexto")
def _dado_base(conn):
    return {"conn": conn}


# ---------------------------------------------------------------------------
# When
# ---------------------------------------------------------------------------


@when("the concentration view is read")
def _cuando_concentracion(contexto):
    contexto["filas"] = _todo(
        contexto["conn"],
        "SELECT libro, beneficiarios, euros_top1, euros_top3, hhi"
        " FROM v_metrica_concentracion_convocante",
    )


@when("the metricas report is printed")
def _cuando_informe(contexto, monkeypatch, capsys):
    monkeypatch.setattr(metricas, "conectar", lambda: ConexionQueNoSeCierra(contexto["conn"]))
    metricas._main()
    contexto["lineas"] = capsys.readouterr().out.splitlines()


@when("the definition of every v_metrica view is read")
def _cuando_definiciones(contexto):
    contexto["definiciones"] = dict(
        _todo(
            contexto["conn"],
            "SELECT viewname, pg_get_viewdef(viewname::regclass, true) FROM pg_views"
            " WHERE schemaname = current_schema() AND viewname LIKE %s",
            (PATRON_METRICA,),
        )
    )


# ---------------------------------------------------------------------------
# Then
# ---------------------------------------------------------------------------


@then("it serves 3 beneficiarios, euros_top1 60, euros_top3 100 and hhi 4600")
def _entonces_concentracion(contexto):
    assert contexto["filas"] == [
        ("concesiones", 3, Decimal("60"), Decimal("100"), Decimal("4600")),
    ]


@then(
    "the two recipients without NIF are two rows of the dependency view with keys"
    " starting idp:"
)
def _entonces_idp(contexto):
    claves = [
        c for (c,) in _todo(
            contexto["conn"],
            "SELECT clave FROM v_metrica_dependencia_beneficiario"
            " WHERE clave LIKE %s ORDER BY clave",
            ("idp:%",),
        )
    ]
    assert claves == ["idp:2002", "idp:3003"]


@then("every metric block is followed by a companions line before the next metric block")
def _entonces_companeras(contexto):
    bloques = _bloques(contexto["lineas"])
    assert len(bloques) == 9, [b[0] for b in bloques]
    for bloque in bloques:
        assert any(l.startswith("compañeras [") for l in bloque[1:]), bloque[0]


@then("the composition block prints the priorities caveat before its first data row")
def _entonces_aviso(contexto):
    bloque = next(
        b for b in _bloques(contexto["lineas"]) if b[0].startswith("## v_metrica_composicion ")
    )
    texto = "\n".join(bloque)
    assert metricas.AVISO_PRIORIDADES in texto
    posicion_aviso = texto.index(metricas.AVISO_PRIORIDADES)
    # La primera fila de datos: la primera línea sangrada tras la de columnas.
    sangradas = [l for l in bloque[1:] if l.startswith("   ")]
    assert len(sangradas) >= 2, bloque
    assert posicion_aviso < texto.index(sangradas[1])
    assert posicion_aviso < texto.index(sangradas[0])


@then("the grants companions block carries no atribuidos as a pair and no bare percentage")
def _entonces_pares(contexto):
    lineas = contexto["lineas"]
    inicio = lineas.index("compañeras [concesiones]:")
    bloque = []
    for linea in lineas[inicio + 1:]:
        if not linea.startswith("   "):
            break
        bloque.append(linea)
    atribuidos = [l for l in bloque if "no atribuidos:" in l]
    assert atribuidos and all(re.search(r"\d+/\d+", l) for l in atribuidos), bloque
    for linea in bloque:
        # Cada `%` va precedido de `n/d = `.
        assert linea.count("%") == len(re.findall(r"\d+/\d+ = [\d.]+%", linea)), linea


@then("none contains a coverage predicate")
def _entonces_sin_cobertura(contexto):
    # Los ocho patrones de `tests/apoyo/p7.py`, los mismos que
    # `tests/db/test_definiciones_vigentes.py` aplica al texto de cada última
    # definición; aquí sobre lo que PostgreSQL devuelve de verdad.
    encontrados = [
        (vista, nombre, encontrado.group(0))
        for vista, definicion in contexto["definiciones"].items()
        for nombre, patron in PROHIBIDOS.items()
        for encontrado in [re.search(patron, definicion, flags=re.IGNORECASE)]
        if encontrado
    ]
    assert encontrados == []


@then("there are nine such views")
def _entonces_nueve(contexto):
    (cuenta,) = _todo(
        contexto["conn"],
        "SELECT count(*) FROM pg_views WHERE schemaname = current_schema()"
        " AND viewname LIKE %s",
        (PATRON_METRICA,),
    )[0]
    assert cuenta == 9 == len(contexto["definiciones"])
