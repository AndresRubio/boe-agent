"""El punto de entrada de P5b: `python -m boe_agent.comandos.rutas` (DP5b-6,
criterio P5b-C8 del diseño `2026-09-25-unidad-p5b-ruta-design.md`).

Lo que fija `tests/db/test_rutas.py` es qué escribe `clasificar_rutas`; lo
que fija este fichero es el cableado: quién aplica las migraciones, que la
pasada se confirma, qué se imprime, y que no se imprime ningún reparto ni
ningún porcentaje (la horquilla es de `metricas`, al lado de su error).
"""

from pathlib import Path

import pytest

from boe_agent.comandos import rutas
from boe_agent.dominio.clasificador_ruta import VERSION
from tests.apoyo.escaner_red import nombres_de_red_importados
from tests.db.test_rutas import ABIERTA, DIRECTA, GRUPOS, _g
from tests.db.test_vistas import _sembrar_concesiones, _todo

pytestmark = pytest.mark.db


class ConexionQueNoSeCierra:
    """`_main` cierra la conexión que abre; el test sigue leyendo."""

    def __init__(self, conn):
        self._conn = conn

    def __getattr__(self, nombre):
        return getattr(self._conn, nombre)

    def close(self):
        pass


@pytest.fixture
def cli(conexion_bd, monkeypatch):
    monkeypatch.setattr(rutas, "conectar", lambda: ConexionQueNoSeCierra(conexion_bd))
    return conexion_bd


@pytest.fixture
def sembrada(cli, conexion_migrada):
    # `cli` y `conexion_migrada` son la misma conexión (tests/conftest.py).
    _sembrar_concesiones(conexion_migrada, [_g(0, 1, DIRECTA), _g(1, 2, GRUPOS), _g(2, 3, ABIERTA)])
    conexion_migrada.commit()
    return cli


def test_sobre_una_base_virgen_aplica_las_migraciones(cli, capsys):
    assert _todo(cli, "SELECT to_regclass('ruta_convocatoria')") == [(None,)]
    cli.rollback()
    rutas._main()
    assert _todo(cli, "SELECT count(*) FROM ruta_convocatoria") == [(0,)]
    assert capsys.readouterr().out.splitlines()[0] == (
        f"{VERSION}: 0 convocatorias con concesiones vigentes; 0 nuevas, 0 cambiadas,"
        " 0 sin cambios; 0 filas retenidas sin concesiones vigentes"
    )


def test_clasifica_confirma_e_imprime(sembrada, capsys):
    rutas._main()
    sembrada.rollback()  # lo que `_main` no hubiera confirmado desaparece aquí
    assert _todo(sembrada, "SELECT count(*) FROM ruta_convocatoria") == [(3,)]
    assert capsys.readouterr().out.splitlines() == [
        f"{VERSION}: 3 convocatorias con concesiones vigentes; 3 nuevas, 0 cambiadas,"
        " 0 sin cambios; 0 filas retenidas sin concesiones vigentes",
        "  con más de un título vigente: 0/3  [convocatorias con concesiones vigentes]",
        "  la horquilla y su error medido: python -m boe_agent.comandos.metricas",
    ]
    # La segunda pasada no cambia nada y lo dice con las mismas tres líneas:
    # ni ahí aparece un reparto por clase ni un porcentaje.
    rutas._main()
    assert capsys.readouterr().out.splitlines() == [
        f"{VERSION}: 3 convocatorias con concesiones vigentes; 0 nuevas, 0 cambiadas,"
        " 3 sin cambios; 0 filas retenidas sin concesiones vigentes",
        "  con más de un título vigente: 0/3  [convocatorias con concesiones vigentes]",
        "  la horquilla y su error medido: python -m boe_agent.comandos.metricas",
    ]


def test_no_importa_nada_de_red():
    codigo = Path(rutas.__file__).read_text(encoding="utf-8")
    assert nombres_de_red_importados(codigo) == []
    assert "boe_agent.red" not in codigo
