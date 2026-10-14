"""Comportamiento del sorteo de la muestra de P4
(`tests/fixtures/muestrear_ruta_concesion.py`): cuotas por estrato, sin
duplicados, título tal cual lo guarda el almacén, determinismo por semilla
(C2), lápidas fuera, cabecera del CSV y la señal de tratamientos
honoríficos.

Cada test siembra sus propias convocatorias con un INSERT directo en
`concesion`, con la misma base mínima que `tests/db/test_vistas.py`. Las
poblaciones (70/65/80/12) son sintéticas a propósito: más de 60 en tres
estratos para que la cuota corte, y menos de 20 en OTROS para ver que un
estrato corto devuelve lo que tiene.
"""

import csv
from decimal import Decimal

import pytest

from boe_agent.db.migraciones import DIRECTORIO_POR_DEFECTO, aplicar
from tests.fixtures.muestrear_ruta_concesion import (
    CABECERA,
    escribir_csv,
    muestrear,
    senalar_honorificos,
)

pytestmark = pytest.mark.db

POBLACION = {"ESTADO": 70, "AUTONOMICA": 65, "LOCAL": 80, "OTROS": 12}


@pytest.fixture
def conn(conexion_bd):
    aplicar(conexion_bd, DIRECTORIO_POR_DEFECTO)
    return conexion_bd


def _fila(indice: int, id_convocatoria: int, convocatoria: str, nivel1: str) -> dict:
    return {
        "id": 900_000 + indice,
        "cod_concesion": f"V{900_000 + indice}",
        "fecha_concesion": "2025-01-15",
        "fecha_alta": "2025-01-16",
        "nif_beneficiario": "Q2866001G",
        "beneficiario_raw": "ENTIDAD BENEFICIARIA",
        "id_persona": 5_543_201,
        "importe": Decimal("100.00"),
        "ayuda_equivalente": Decimal("100.00"),
        "ayuda_supera_importe": False,
        "instrumento": 1,
        "instrumento_raw": "SUBVENCION",
        "id_convocatoria": id_convocatoria,
        "numero_convocatoria": f"NC{id_convocatoria}",
        "convocatoria": convocatoria,
        "descripcion_cooficial": None,
        "nivel1": nivel1,
        "nivel2": "NIVEL 2",
        "nivel3": "NIVEL 3",
        "codigo_invente": None,
        "url_br": None,
        "tiene_proyecto": False,
        "content_hash": f"{900_000 + indice:064x}",
        "fila_hash": f"{900_000 + indice:064x}",
        "source_url": "https://fixture/muestreo",
        "parser_version": "test-muestreo",
        "valid_to": None,
    }


def _sembrar(conn, convocatorias: list[tuple[int, str, str, bool]]) -> None:
    """`(id_convocatoria, convocatoria, nivel1, lapida)`: cada convocatoria
    con 1 o 2 concesiones (alterna); `lapida` cierra todas sus filas."""
    filas: list[dict] = []
    for id_conv, titulo, nivel1, lapida in convocatorias:
        for _ in range(1 + id_conv % 2):
            fila = _fila(len(filas), id_conv, titulo, nivel1)
            if lapida:
                fila["valid_to"] = "2099-01-01T00:00:00+00"
            filas.append(fila)
    columnas = list(filas[0].keys())
    marcadores = ", ".join(f"%({c})s" for c in columnas)
    with conn.cursor() as cur:
        cur.executemany(
            f"INSERT INTO concesion ({', '.join(columnas)}) VALUES ({marcadores})",
            filas,
        )


def _poblacion() -> list[tuple[int, str, str, bool]]:
    convocatorias = []
    siguiente = 1000
    for nivel1, n in POBLACION.items():
        for i in range(n):
            convocatorias.append((siguiente, f"CONVOCATORIA {nivel1} {i}", nivel1, False))
            siguiente += 1
    return convocatorias


@pytest.fixture
def sembrada(conn):
    _sembrar(conn, _poblacion())
    return conn


def test_cuotas_por_estrato(sembrada):
    filas = muestrear(sembrada)
    cuenta = {}
    for _, nivel1, _ in filas:
        cuenta[nivel1] = cuenta.get(nivel1, 0) + 1
    assert cuenta == {"ESTADO": 60, "AUTONOMICA": 60, "LOCAL": 60, "OTROS": 12}
    assert [n for _, n, _ in filas] == (
        ["ESTADO"] * 60 + ["AUTONOMICA"] * 60 + ["LOCAL"] * 60 + ["OTROS"] * 12
    )


def test_sin_duplicados_y_titulo_tal_cual(sembrada):
    filas = muestrear(sembrada)
    ids = [i for i, _, _ in filas]
    assert len(ids) == len(set(ids))
    guardados = {i: (n, t) for i, t, n, _ in _poblacion()}
    for id_conv, nivel1, titulo in filas:
        assert guardados[id_conv] == (nivel1, titulo)


def test_misma_semilla_misma_lista(sembrada):
    assert muestrear(sembrada) == muestrear(sembrada)


def test_otra_semilla_otra_lista(sembrada):
    assert muestrear(sembrada) != muestrear(sembrada, semilla="otra-semilla")


def test_una_lapida_no_entra(conn):
    _sembrar(conn, [(1, "VIGENTE", "OTROS", False), (2, "CERRADA", "OTROS", True)])
    assert muestrear(conn) == [(1, "OTROS", "VIGENTE")]


def test_escribir_csv(tmp_path):
    ruta = tmp_path / "etiquetas.csv"
    escribir_csv([(7, "LOCAL", "AYUDAS, «varias»")], ruta)
    with ruta.open(encoding="utf-8", newline="") as f:
        lector = csv.DictReader(f)
        assert tuple(lector.fieldnames) == CABECERA
        filas = list(lector)
    assert filas == [
        {
            "id_convocatoria": "7",
            "nivel1": "LOCAL",
            "convocatoria": "AYUDAS, «varias»",
            "ruta_concesion": "",
            "etiquetador": "",
            "fecha_etiqueta": "",
            "nota": "",
        }
    ]
    assert ruta.read_bytes().startswith(b"id_convocatoria,nivel1,convocatoria,")
    assert b"\r" not in ruta.read_bytes()


def test_senala_honorificos():
    persona = (1, "ESTADO", "Subvención nominativa a D. Fulano")
    donacion = (2, "LOCAL", "DONACIÓN A LA CIUDAD DE MADRID")
    dona = (3, "LOCAL", "Premio a DOÑA Mengana")
    don = (4, "LOCAL", "Residencia San Miguel- Don Miguel Revuelta, año 2025")
    imas_d = (5, "ESTADO", "AYUDAS DE I+D DE CDTI (2025)")
    real_decreto = (6, "ESTADO", "Ayudas del R.D. 1234/2024 a la vivienda")
    dna = (7, "LOCAL", "Beca a Dña Zutana por estudios")
    minuscula = (8, "LOCAL", "premio a don Perengano")
    assert senalar_honorificos(
        [persona, donacion, dona, don, imas_d, real_decreto, dna, minuscula]
    ) == [persona, dona, don, dna, minuscula]


def test_excluir_saca_esos_ids_y_la_cuota_se_llena_con_otros(sembrada):
    primero = muestrear(sembrada)
    fuera = tuple(f[0] for f in primero if f[1] == "ESTADO")[:10]
    filas = muestrear(sembrada, excluir=fuera)
    assert not {f[0] for f in filas} & set(fuera)
    # ESTADO tiene 70: sin esos 10 quedan 60, justo la cuota.
    assert sum(1 for f in filas if f[1] == "ESTADO") == 60


def test_una_cuota_cero_no_devuelve_filas_de_ese_estrato(sembrada):
    cuotas = {"ESTADO": 5, "AUTONOMICA": 5, "LOCAL": 5, "OTROS": 0}
    filas = muestrear(sembrada, cuotas=cuotas)
    assert sum(1 for f in filas if f[1] == "OTROS") == 0
    assert len(filas) == 15
