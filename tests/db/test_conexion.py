"""`db.conexion.conectar`: cada conexión arranca con el JIT apagado
(`OPCIONES_DE_SESION`) y conserva las `options` que traiga su DSN o, si no
trae ninguna, las de `PGOPTIONS`."""

from __future__ import annotations

from urllib.parse import quote

import pytest

from boe_agent.db.conexion import DsnAusente, conectar, dsn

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


@pytest.mark.parametrize("valor", [None, "", "   "], ids=["sin_definir", "vacia", "en_blanco"])
def test_sin_direccion_dsn_lanza_y_nombra_la_variable_y_el_puerto(monkeypatch, valor):
    """Diseño T1 §2.9: el valor por defecto apuntaba a `localhost:5432`, donde la
    base de desarrollo no escucha. Ahora quien no dice a qué base va, no va."""
    if valor is None:
        monkeypatch.delenv("BOE_AGENT_DSN", raising=False)
    else:
        monkeypatch.setenv("BOE_AGENT_DSN", valor)

    with pytest.raises(DsnAusente, match="BOE_AGENT_DSN") as excinfo:
        dsn()
    assert "5433" in str(excinfo.value)


def test_conectar_sin_cadena_ni_variable_no_abre_nada(monkeypatch):
    monkeypatch.delenv("BOE_AGENT_DSN", raising=False)
    with pytest.raises(DsnAusente):
        conectar()


def test_con_la_variable_dsn_la_devuelve(monkeypatch):
    monkeypatch.setenv("BOE_AGENT_DSN", "postgresql://alguien@algun-sitio:1/base")
    assert dsn() == "postgresql://alguien@algun-sitio:1/base"
