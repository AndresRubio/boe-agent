"""La tabla de corridas de `0042` (unidad T2a, diseño de T2 §2.1): tres tablas
de sólo inserciones, y los `CHECK` que cierran sus conjuntos."""

from __future__ import annotations

import psycopg
import pytest
from psycopg import errors

pytestmark = pytest.mark.db

#: La expresión SQL de cada columna de una `corrida` válida.
_BASE = {
    "maquina": "'mac'",
    "imagen": "'abc1234'",
    "empezada_en": "now() - interval '1 minute'",
    "hoy": "current_date",
    "semanal": "false",
    "resultado": "'al_dia'",
    "avisos": "'{}'",
    "cuentas": "'{}'",
}


def _corrida(conn: psycopg.Connection, **cambios: str) -> int:
    """Inserta una `corrida` válida; `cambios` trae la expresión SQL de cada
    columna que difiere. Devuelve su `id`."""
    valores = {**_BASE, **cambios}
    columnas = ", ".join(valores)
    expresiones = ", ".join(valores.values())
    fila = conn.execute(
        f"INSERT INTO corrida ({columnas}) VALUES ({expresiones}) RETURNING id"  # noqa: S608
    ).fetchone()
    assert fila is not None
    return fila[0]


def _fuente(
    conn: psycopg.Connection, corrida_id: int, fuente: str, parada: str | None = None
) -> None:
    conn.execute(
        "INSERT INTO corrida_fuente (corrida_id, fuente, desde, hasta, omitida, pasadas,"
        " peticiones, parada, dia_parado, dias_cerrados, dias_hechos, dias_repaginados,"
        " parada_dura, corte_de_proyeccion, proyeccion_terminada, sin_proyectar)"
        " VALUES (%s, %s, '2026-11-01', '2026-11-03', NULL, 1, 10, %s, NULL, 3, 3, NULL, NULL,"
        " now(), true, '{2026-11-03}')",
        (corrida_id, fuente, parada),
    )


def test_una_corrida_con_sus_dos_fuentes_y_una_publicacion_entran(conexion_migrada):
    conn = conexion_migrada
    cid = _corrida(conn)
    _fuente(conn, cid, "bdns")
    _fuente(conn, cid, "boe")
    conn.execute(
        "INSERT INTO publicacion (corrida_id, destino, sha256, bytes)"
        " VALUES (%s, 'volcado', 'x', 1)",
        (cid,),
    )
    cuentas = [
        conn.execute(f"SELECT count(*) FROM {tabla}").fetchone()[0]  # noqa: S608
        for tabla in ("corrida", "corrida_fuente", "publicacion")
    ]
    assert cuentas == [1, 2, 1]


def test_un_resultado_fuera_de_los_cinco_se_rechaza(conexion_migrada):
    with pytest.raises(errors.CheckViolation):
        _corrida(conexion_migrada, resultado="'publicada'")


def test_acabar_antes_de_empezar_se_rechaza(conexion_migrada):
    with pytest.raises(errors.CheckViolation):
        _corrida(conexion_migrada, empezada_en="now() + interval '1 hour'")


def test_una_parada_fuera_del_conjunto_se_rechaza(conexion_migrada):
    cid = _corrida(conexion_migrada)
    with pytest.raises(errors.CheckViolation):
        _fuente(conexion_migrada, cid, "bdns", parada="cap")


def test_una_fuente_por_corrida(conexion_migrada):
    cid = _corrida(conexion_migrada)
    _fuente(conexion_migrada, cid, "bdns")
    with pytest.raises(errors.UniqueViolation):
        _fuente(conexion_migrada, cid, "bdns")


def test_una_publicacion_vacia_se_rechaza(conexion_migrada):
    cid = _corrida(conexion_migrada)
    with pytest.raises(errors.CheckViolation):
        conexion_migrada.execute(
            "INSERT INTO publicacion (corrida_id, destino, sha256, bytes)"
            " VALUES (%s, 'volcado', 'x', 0)",
            (cid,),
        )


def test_una_maquina_desconocida_se_rechaza(conexion_migrada):
    with pytest.raises(errors.CheckViolation):
        _corrida(conexion_migrada, maquina="'pc'")
