"""Un argumento mal escrito para el comando antes de que abra la base.

Un comando que escribe aplica al conectar las migraciones pendientes, y eso no
se deshace: una fecha imposible o un rango al revés tienen que verse antes."""

import importlib
import sys
from datetime import date

import pytest

from boe_agent.comandos import argumentos

USO = "uso: un comando AAAA-MM-DD AAAA-MM-DD"


class TestLeer:
    def test_un_dia_y_un_rango(self):
        assert argumentos.leer_dia("2025-01-31", USO) == date(2025, 1, 31)
        assert argumentos.leer_rango("2025-01-01", "2025-01-31", USO) == (
            date(2025, 1, 1), date(2025, 1, 31))

    def test_un_rango_de_un_solo_dia_vale(self):
        assert argumentos.leer_rango("2025-01-01", "2025-01-01", USO) == (
            date(2025, 1, 1), date(2025, 1, 1))

    @pytest.mark.parametrize("texto", ["2025-13-45", "32/13/2025", "--reobservar", ""])
    def test_un_dia_imposible_ensena_el_uso(self, texto):
        with pytest.raises(SystemExit) as salida:
            argumentos.leer_dia(texto, USO)
        assert USO in str(salida.value.code)

    def test_un_rango_al_reves_dice_por_que_y_ensena_el_uso(self):
        with pytest.raises(SystemExit) as salida:
            argumentos.leer_rango("2025-01-31", "2025-01-01", USO)
        assert "el rango va al revés" in str(salida.value.code)
        assert USO in str(salida.value.code)


AL_REVES = ["2025-01-31", "2025-01-01"]
IMPOSIBLE = ["2025-01-01", "2025-13-45"]


@pytest.mark.parametrize("comando, argv", [
    *((comando, rango) for comando in ("barrido", "barrido_boe", "proyeccion", "proyeccion_boe")
      for rango in (AL_REVES, IMPOSIBLE)),
    ("barrido", ["--completitud", *AL_REVES]),
    ("barrido_boe", ["--completitud", *AL_REVES]),
    ("barrido_boe", ["--re-observar", *AL_REVES]),
    *(("cola", [orden, "bdns", *AL_REVES])
      for orden in ("encolar", "estado", "reabrir", "rebarrer")),
    ("proyeccion_boe", ["2025-13-45"]),
    ("recogida_boe", ["2025-13-45"]),
    ("recogida_boe", ["--re-observar", "2025-13-45"]),
    ("ingesta_de_un_dia", ["32/13/2025"]),
    ("conciliacion", ["dos mil"]),
    ("conciliacion", ["-2025"]),
])
def test_un_argumento_mal_escrito_no_abre_la_base(monkeypatch, comando, argv):
    def no_abre(*_args, **_kwargs):
        raise AssertionError("abrió la base con un argumento mal escrito")

    modulo = importlib.import_module(f"boe_agent.comandos.{comando}")
    monkeypatch.setattr(modulo, "abrir", no_abre, raising=False)
    monkeypatch.setattr(modulo, "conectar", no_abre, raising=False)
    # `conciliacion` importa `conectar` dentro de su `_main`.
    monkeypatch.setattr("boe_agent.db.conexion.conectar", no_abre)
    monkeypatch.setattr(sys, "argv", [comando, *argv])

    with pytest.raises(SystemExit) as salida:
        modulo._main()

    assert f"uso: python -m boe_agent.comandos.{comando}" in str(salida.value.code)
