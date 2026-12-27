"""Las vistas materializadas de `0047` y el módulo que las nombra
(`docs/superpowers/specs/2026-12-27-cifras-guardadas-design.md`)."""

from decimal import Decimal

import pytest
from psycopg import sql

from boe_agent.comandos import metricas
from boe_agent.db.cifras_guardadas import RELACIONES_GUARDADAS, VISTAS_GUARDADAS, guardada
from boe_agent.db.convocantes import proyectar_convocantes
from boe_agent.db.migraciones import MIGRACION_DE_RELACION
from boe_agent.db.organos import proyectar_organos
from tests.db.test_metricas import _g
from tests.db.test_vistas import (
    _sembrar_concesiones, _sembrar_contratos, _sembrar_entidad, _sembrar_ventana_barrida,
)


def test_guardada_quita_v_y_pone_mv():
    assert guardada("v_metrica_pyme") == "mv_metrica_pyme"
    with pytest.raises(ValueError):
        guardada("concesion")


def test_vistas_guardadas_son_las_de_metricas_y_las_dos_de_cobertura():
    assert VISTAS_GUARDADAS == ("v_cobertura", "v_cobertura_paginas", *metricas.VISTAS)


def test_migracion_de_relacion_nombra_0047():
    assert {r: MIGRACION_DE_RELACION.get(r) for r in RELACIONES_GUARDADAS} == dict.fromkeys(
        RELACIONES_GUARDADAS, "0047")


@pytest.mark.db
def test_la_migracion_crea_una_vista_materializada_por_relacion(conexion_migrada):
    creadas = dict(conexion_migrada.execute(
        "SELECT matviewname, ispopulated FROM pg_matviews WHERE schemaname = 'public'"
    ).fetchall())
    assert creadas == dict.fromkeys(RELACIONES_GUARDADAS, True)


def _columnas(conn, relacion: str) -> list[tuple[str, str]]:
    # De `pg_attribute`: `information_schema.columns` no lista vistas materializadas.
    return conn.execute(
        "SELECT attname, format_type(atttypid, atttypmod) FROM pg_attribute"
        " WHERE attrelid = %s::regclass AND attnum > 0 AND NOT attisdropped ORDER BY attnum",
        (relacion,),
    ).fetchall()


@pytest.mark.db
def test_cada_guardada_tiene_las_columnas_de_su_vista(conexion_migrada):
    for vista in VISTAS_GUARDADAS:
        assert _columnas(conexion_migrada, guardada(vista)) == _columnas(
            conexion_migrada, vista), vista


@pytest.fixture
def sembrada(conexion_migrada):
    """Lo que siembra la fixture `demo` de `tests/web/conftest.py`, sin roles ni app."""
    conn = conexion_migrada
    _sembrar_entidad(conn, "Q2866001G", "CRUZ ROJA ESPAÑOLA", "sin_clasificar")
    _sembrar_concesiones(conn, [_g(1), _g(2, ayuda_equivalente=Decimal("50.00"))])
    _sembrar_contratos(conn, [
        {},
        {"documento_id": "BOE-B-2025-9001", "nif_adjudicatario": "12345678Z",
         "adjudicatario_raw": "PERSONA FISICA DE PRUEBA"},
    ])
    _sembrar_ventana_barrida(conn, "2025-01-15", "2025-01-20 06:00:00+00")
    _sembrar_entidad(conn, "G28197564", "CRUZ BLANCA DE PRUEBA", "sin_clasificar")
    proyectar_organos(conn)
    proyectar_convocantes(conn)
    conn.commit()
    return conn


@pytest.mark.db
def test_cada_guardada_da_las_filas_de_su_vista(sembrada):
    for relacion in RELACIONES_GUARDADAS:
        sembrada.execute(sql.SQL("REFRESH MATERIALIZED VIEW {}").format(sql.Identifier(relacion)))
    for vista in VISTAS_GUARDADAS:
        viva, fija = sql.Identifier(vista), sql.Identifier(guardada(vista))
        for una, otra in ((viva, fija), (fija, viva)):
            sobrantes = sembrada.execute(sql.SQL(
                "SELECT * FROM {} EXCEPT ALL SELECT * FROM {}").format(una, otra)).fetchall()
            assert sobrantes == [], vista
    # Sin filas, las dos diferencias darían vacío comparando nada.
    for relacion in ("mv_cobertura", "mv_metrica_concentracion_convocante"):
        assert sembrada.execute(sql.SQL("SELECT count(*) FROM {}").format(
            sql.Identifier(relacion))).fetchone()[0] > 0, relacion
