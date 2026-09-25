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
    assert bloque[0].startswith("   ruta de concesión según el título (regex-v1), por nivel1,"
                                " sobre las convocatorias con ruta clasificada ")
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
    assert "directa (título) precisión 3/3 · exhaustividad 3/9" in estado
    assert any(l.startswith("   directa (título) es un suelo para ") for l in bloque)


@then("the held-out error says its labels are a model's reading, not checked by a person")
def _entonces_etiquetas(contexto):
    bloque = _bloque_ruta(contexto["lineas"])
    cabecera = next(l for l in bloque if l.startswith("   error medido de "))
    assert "etiquetadas por claude-opus-5-5, un modelo, sin revisar por una persona;" in cabecera


@then("the route block carries no percentage")
def _entonces_sin_porcentaje(contexto):
    assert not any("%" in l for l in _bloque_ruta(contexto["lineas"]))


@then("the grants companions after the route block count 1 of 3 convocatorias without a route")
def _entonces_companera(contexto):
    assert (
        "   convocatoria sin ruta clasificada: 1/3 = 33.333%"
        "  [convocatorias con concesiones vigentes]"
    ) in _companeras_de_la_ruta(contexto["lineas"])
