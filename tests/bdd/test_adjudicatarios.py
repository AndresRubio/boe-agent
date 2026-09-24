"""Bindings de pytest-bdd para la unidad P3b ("el adjudicatario se busca
por su nombre"). Criterio P3b-C13 del diseño
(`docs/superpowers/specs/2026-09-24-unidad-p3b-adjudicatarios-design.md`
§5). Cada escenario cae bajo la mutación de C9, C10 o C12 respectivamente.
"""

import pytest
from pytest_bdd import given, parsers, scenarios, then, when

from boe_agent.comandos import ficha as comando
from boe_agent.db import entidades
from boe_agent.db.migraciones import DIRECTORIO_POR_DEFECTO, aplicar
from tests.db.test_vistas import _sembrar_concesiones, _sembrar_contratos

scenarios("features/unidades/unidad-p3b-el-adjudicatario-se-busca-por-su-nombre.feature")


class _SinCerrar:
    def __init__(self, conn):
        self._conn = conn

    def __getattr__(self, nombre):
        return getattr(self._conn, nombre)

    def close(self):
        pass


@pytest.fixture
def contexto(conexion_bd, monkeypatch):
    aplicar(conexion_bd, DIRECTORIO_POR_DEFECTO)
    conexion_bd.commit()
    monkeypatch.setattr(comando, "conectar", lambda: _SinCerrar(conexion_bd))
    return {"conn": conexion_bd, "contratos": 0}


@given(parsers.parse('a contract won by "{nif}" as "{nombre}"'))
def _dado_contrato(contexto, nif, nombre):
    conn = contexto["conn"]
    n = 96_000 + contexto["contratos"]
    contexto["contratos"] += 1
    _sembrar_contratos(conn, [{"documento_id": f"BOE-B-2025-{n}", "fila_hash": f"{n:064x}",
                               "nif_adjudicatario": nif, "adjudicatario_raw": nombre}])
    conn.commit()


@given(parsers.parse('an entity "{nif}" with a grant as "{nombre}"'))
def _dado_entidad(contexto, nif, nombre):
    conn = contexto["conn"]
    _sembrar_concesiones(conn, [{
        "id": 930_000, "cod_concesion": "H930000", "content_hash": f"{930_000:064x}",
        "fila_hash": f"{930_000:064x}", "nif_beneficiario": nif, "id_persona": 9301,
        "beneficiario_raw": nombre,
    }])
    entidades.proyectar_entidades(conn)
    conn.commit()


@when(parsers.parse('the dossier of "{entrada}" is asked for'))
def _cuando_pide(contexto, monkeypatch, capsys, entrada):
    monkeypatch.setattr("sys.argv", ["ficha", entrada])
    contexto["codigo"] = 0
    try:
        comando._main()
    except SystemExit as salida:
        contexto["codigo"] = salida.code
    contexto["salida"] = capsys.readouterr().out.splitlines()
    contexto["entrada"] = entrada


@then(parsers.parse("the exit code is {codigo:d}"))
def _entonces_codigo(contexto, codigo):
    assert contexto["codigo"] == codigo


@then(parsers.parse('the dossier is the one of "{clave}"'))
def _entonces_ficha_de(contexto, clave):
    assert contexto["salida"][0].startswith(f"# {clave}  ")


@then(parsers.parse("the output says {n:d} masked or missing awardees matched"))
def _entonces_sin_ficha(contexto, n):
    assert comando.linea_sin_ficha(contexto["entrada"], n) in contexto["salida"]


@then("no dossier is printed")
def _entonces_sin_ficha_impresa(contexto):
    assert not any(l.startswith("#") for l in contexto["salida"])
