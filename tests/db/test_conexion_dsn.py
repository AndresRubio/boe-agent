"""`db.conexion.dsn` y `conectar` sin dirección: lanzan `DsnAusente` antes de
abrir nada.

Viven aparte de `test_conexion.py` porque no necesitan Docker y ese fichero
lleva la marca `db` de módulo entero. Sin la marca, la capa rápida que corre
`scripts/check.sh` antes de cada commit también los ejecuta."""

from __future__ import annotations

import pytest

from boe_agent.db.conexion import DsnAusente, conectar, dsn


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
