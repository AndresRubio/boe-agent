"""Bindings de pytest-bdd para la unidad F1 ("dos libros, nunca una suma").
Criterio F1-C12 del diseño
(`docs/superpowers/specs/2026-09-23-unidad-f1-ficha-design.md` §5). Cada
escenario cae bajo la mutación de C3, C1 o C4 respectivamente.
"""

from decimal import Decimal

import pytest
from pytest_bdd import given, parsers, scenarios, then, when

from boe_agent.comandos import ficha as comando
from boe_agent.db import entidades
from boe_agent.db.migraciones import DIRECTORIO_POR_DEFECTO, aplicar
from tests.db.test_vistas import _sembrar_concesiones, _sembrar_contratos

scenarios("features/unidades/unidad-f1-dos-libros-nunca-una-suma.feature")

NIF = "A08435356"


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
    estado = {"conn": conexion_bd, "conexiones": 0}

    def conectar():
        estado["conexiones"] += 1
        return _SinCerrar(conexion_bd)

    monkeypatch.setattr(comando, "conectar", conectar)
    return estado


def _concesion(i, **cambios):
    base = {"id": 920_000 + i, "cod_concesion": f"G{920_000 + i}",
            "content_hash": f"{920_000 + i:064x}", "fila_hash": f"{920_000 + i:064x}"}
    base.update(cambios)
    return base


@given("an entity with grants of 1234.56 and contracts of 7000.00")
def _dado_ambos(contexto):
    conn = contexto["conn"]
    _sembrar_concesiones(conn, [
        _concesion(0, nif_beneficiario=NIF, id_persona=7001, beneficiario_raw=f"{NIF} EMPRESA",
                   ayuda_equivalente=Decimal("1000.00"), importe=Decimal("1000.00")),
        _concesion(1, nif_beneficiario=NIF, id_persona=7001, beneficiario_raw=f"{NIF} EMPRESA",
                   ayuda_equivalente=Decimal("234.56"), importe=Decimal("234.56")),
    ])
    _sembrar_contratos(conn, [
        {"documento_id": "BOE-B-2025-92000", "fila_hash": f"{92_000:064x}", "nif_adjudicatario": NIF,
         "importe_adjudicacion": Decimal("4000.00")},
        {"documento_id": "BOE-B-2025-92001", "fila_hash": f"{92_001:064x}", "nif_adjudicatario": NIF,
         "importe_adjudicacion": Decimal("3000.00")},
    ])
    entidades.proyectar_entidades(conn)
    conn.commit()


@given(parsers.parse('three entities whose names share "{palabra}"'))
def _dado_tres(contexto, palabra):
    conn = contexto["conn"]
    _sembrar_concesiones(conn, [
        _concesion(i, nif_beneficiario=nif, id_persona=7100 + i,
                   beneficiario_raw=f"{nif} FUNDACION {palabra} {i}")
        for i, nif in enumerate(["A08435356", "B12345674", "Q2866001G"])
    ])
    entidades.proyectar_entidades(conn)
    conn.commit()


def _pedir(contexto, monkeypatch, capsys, entrada):
    monkeypatch.setattr("sys.argv", ["ficha", entrada])
    contexto["codigo"] = 0
    try:
        comando._main()
    except SystemExit as salida:
        contexto["codigo"] = salida.code
    capturado = capsys.readouterr()
    contexto["salida"] = capturado.out
    contexto["error"] = capturado.err


@when("its dossier is printed")
def _cuando_ficha(contexto, monkeypatch, capsys):
    _pedir(contexto, monkeypatch, capsys, NIF)


@when(parsers.parse('the dossier of "{entrada}" is asked for'))
def _cuando_pide(contexto, monkeypatch, capsys, entrada):
    _pedir(contexto, monkeypatch, capsys, entrada)


@then(parsers.parse('the grants block reads "{texto}"'))
@then(parsers.parse('the contracts block reads "{texto}"'))
def _entonces_lee(contexto, texto):
    assert texto in contexto["salida"]


@then(parsers.parse('"{texto}" appears nowhere in the output'))
def _entonces_no_aparece(contexto, texto):
    assert texto not in contexto["salida"]


@then(parsers.parse("the exit code is {codigo:d}"))
def _entonces_codigo(contexto, codigo):
    assert contexto["codigo"] == codigo


@then("nothing was read from the database")
def _entonces_sin_conexion(contexto):
    assert contexto["conexiones"] == 0


@then("the output lists the 3 candidates and prints no dossier")
def _entonces_candidatas(contexto):
    lineas = contexto["salida"].splitlines()
    assert lineas[0].startswith('"zorzalera": 3 entidades coinciden')
    assert len([l for l in lineas if l.startswith("   nif:")]) == 3
    assert not any(l.startswith("## ") for l in lineas)
