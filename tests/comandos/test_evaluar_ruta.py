"""`comandos/evaluar_ruta.py`: dos bloques (prueba primero), pares y nunca un
porcentaje suelto, ninguna conexión, y salida 2 con un fichero inservible.
Los cargadores se sustituyen: el test no puntúa el conjunto de prueba (DP5-5)."""

from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest

from boe_agent.comandos import evaluar_ruta
from boe_agent.dominio.ruta_concesion import Etiqueta, Par


def _etiquetas(titulo_base: str):
    filas = []
    for nivel1 in ("ESTADO", "AUTONOMICA", "LOCAL"):
        for i in range(30):
            n = len(filas) + 1
            filas.append(Etiqueta(n, nivel1, f"Premios {titulo_base} {n}", "concurrencia_competitiva",
                                  "x", date(2026, 9, 25), ""))
    return tuple(filas)


@pytest.fixture
def sin_base(monkeypatch):
    import psycopg

    def prohibido(*a, **k):
        raise AssertionError("evaluar_ruta no abre conexiones")

    monkeypatch.setattr(psycopg, "connect", prohibido)
    monkeypatch.delenv("BOE_AGENT_DSN", raising=False)
    monkeypatch.setattr(evaluar_ruta, "cargar_prueba", lambda: _etiquetas("p"))
    monkeypatch.setattr(evaluar_ruta, "cargar_etiquetas", lambda: _etiquetas("d"))


def test_dos_bloques_prueba_primero(sin_base, capsys):
    evaluar_ruta._main()
    salida = capsys.readouterr().out
    i = salida.index("prueba (medida única de regex-v1): 90 convocatorias")
    j = salida.index("desarrollo (vista al escribir la regex; optimista): 90 convocatorias")
    assert i < j
    assert "clasificador: regex regex-v1" in salida


def test_cada_estrato_y_todos_salen_en_cada_bloque(sin_base, capsys):
    evaluar_ruta._main()
    salida = capsys.readouterr().out
    for estrato in ("ESTADO", "AUTONOMICA", "LOCAL", "TODOS"):
        assert salida.count(f"  {estrato}: ") == 2
    assert salida.count("  OTROS: 0 convocatorias (sin filas)") == 2


def test_ningun_porcentaje_sin_su_par(sin_base, capsys):
    import re

    evaluar_ruta._main()
    for linea in capsys.readouterr().out.splitlines():
        for m in re.finditer(r"(\S+) = (\d+\.\d)%", linea):
            assert re.fullmatch(r"\d+/\d+", m.group(1)), linea


def test_formatear_par():
    assert evaluar_ruta.formatear_par(Par(8, 10, "p")) == "8/10 = 80.0%"
    assert evaluar_ruta.formatear_par(Par(0, 0, "p")) == "0/0 = sin filas"


def test_un_fichero_inservible_sale_con_2(monkeypatch, capsys):
    def roto():
        raise ValueError("id_convocatoria no entero en ruta_concesion_prueba.csv: 'x'")

    monkeypatch.setattr(evaluar_ruta, "cargar_prueba", roto)
    with pytest.raises(SystemExit) as salida:
        evaluar_ruta._main()
    assert salida.value.code == 2
    assert "ruta_concesion_prueba.csv" in capsys.readouterr().err


def test_bajo_el_minimo_sale_con_2(monkeypatch, capsys):
    # ESTADO conserva sus 30 filas y pierde 5 etiquetas (un estrato con menos de
    # 30 filas estaría exento, DP4-4, y no saldría con 2).
    corto = tuple(
        e._replace(ruta_concesion=None, etiquetador=None, fecha_etiqueta=None) if i < 5 else e
        for i, e in enumerate(_etiquetas("p"))
    )
    monkeypatch.setattr(evaluar_ruta, "cargar_prueba", lambda: corto)
    monkeypatch.setattr(evaluar_ruta, "cargar_etiquetas", lambda: _etiquetas("d"))
    with pytest.raises(SystemExit) as salida:
        evaluar_ruta._main()
    assert salida.value.code == 2
    assert "prueba" in capsys.readouterr().err


def test_no_importa_nada_de_db():
    fuente = Path(evaluar_ruta.__file__).read_text(encoding="utf-8")
    assert "boe_agent.db" not in fuente
