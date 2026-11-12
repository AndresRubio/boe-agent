"""`db.conexion.conectar`: cada conexión arranca con el JIT apagado
(`OPCIONES_DE_SESION`) y conserva las `options` que traiga su DSN o, si no
trae ninguna, las de `PGOPTIONS`."""

from __future__ import annotations

from urllib.parse import quote

import pytest

from boe_agent.db.conexion import conectar

pytestmark = pytest.mark.db


def _ajuste(conn, nombre: str) -> str:
    (valor,) = conn.execute(f"SHOW {nombre}").fetchone()
    return valor


def test_arranca_con_el_jit_apagado(dsn_contenedor):
    conn = conectar(dsn_contenedor)
    try:
        assert _ajuste(conn, "jit") == "off"
        # Al arrancar, no con un `SET`: un `ROLLBACK` no lo deshace.
        conn.rollback()
        assert _ajuste(conn, "jit") == "off"
    finally:
        conn.close()


def test_conserva_pgoptions_si_el_dsn_no_trae_opciones(dsn_contenedor, monkeypatch):
    monkeypatch.setenv("PGOPTIONS", "-c statement_timeout=1234")
    conn = conectar(dsn_contenedor)
    try:
        assert _ajuste(conn, "statement_timeout") == "1234ms"
        assert _ajuste(conn, "jit") == "off"
    finally:
        conn.close()


def test_conserva_las_opciones_del_dsn(dsn_contenedor):
    separador = "&" if "?" in dsn_contenedor else "?"
    dsn = f"{dsn_contenedor}{separador}options={quote('-c statement_timeout=4321')}"
    conn = conectar(dsn)
    try:
        assert _ajuste(conn, "statement_timeout") == "4321ms"
        assert _ajuste(conn, "jit") == "off"
    finally:
        conn.close()
