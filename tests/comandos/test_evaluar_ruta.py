"""`comandos/evaluar_ruta.py`: tres bloques (enero, febrero, desarrollo), pares y nunca un
porcentaje suelto, ninguna conexión, y salida 2 con un fichero inservible.
Los cargadores se sustituyen: el test no puntúa el conjunto de prueba (DP5-5)."""

from __future__ import annotations

import ast
from datetime import date
from pathlib import Path

import pytest

from boe_agent.comandos import evaluar_ruta
from boe_agent.dominio.ruta_concesion import Etiqueta, Par


def _etiquetas(titulo_base: str):
    filas: list[Etiqueta] = []
    for nivel1 in ("ESTADO", "AUTONOMICA", "LOCAL"):
        for _ in range(30):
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
    monkeypatch.setattr(evaluar_ruta, "cargar_prueba_febrero", lambda: _etiquetas("f"))
    monkeypatch.setattr(evaluar_ruta, "cargar_etiquetas", lambda: _etiquetas("d"))


def test_tres_bloques_enero_febrero_y_desarrollo_en_ese_orden(sin_base, capsys):
    evaluar_ruta._main()
    salida = capsys.readouterr().out
    i = salida.index("prueba de enero (primera medida de regex-v1): 90 convocatorias")
    j = salida.index("prueba de febrero (segunda medida de regex-v1): 90 convocatorias")
    k = salida.index("desarrollo (vista al escribir la regex; optimista): 90 convocatorias")
    assert i < j < k
    assert salida.index("clasificador: regex regex-v1") < i


def test_cada_estrato_y_todos_salen_en_cada_bloque(sin_base, capsys):
    evaluar_ruta._main()
    salida = capsys.readouterr().out
    for estrato in ("ESTADO", "AUTONOMICA", "LOCAL", "TODOS"):
        assert salida.count(f"  {estrato}: ") == 3
    assert salida.count("  OTROS: 0 convocatorias (sin filas)") == 3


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
    # MINOR 6: antes este test se probaba a sí mismo (`roto()` inventaba el
    # mensaje que luego afirmaba). Aquí se fuerza el cargador real a leer un
    # CSV mal formado (vía `ruta_concesion._leer`) y se comprueba el mensaje
    # que produce de verdad el cargador de P5.
    from boe_agent.dominio import ruta_concesion

    real_leer = ruta_concesion._leer
    malo = (
        "id_convocatoria,nivel1,convocatoria,ruta_concesion,etiquetador,fecha_etiqueta,nota\n"
        "1,ESTADO,A,mala_clase,x,2026-09-25,\n"
    )

    def falso_leer(ruta, nombre):
        if nombre == ruta_concesion._NOMBRE_PRUEBA:
            return malo
        return real_leer(ruta, nombre)

    monkeypatch.setattr(ruta_concesion, "_leer", falso_leer)
    ruta_concesion.cargar_prueba.cache_clear()
    try:
        with pytest.raises(SystemExit) as salida:
            evaluar_ruta._main()
        assert salida.value.code == 2
        assert "ruta_concesion_prueba.csv" in capsys.readouterr().err
    finally:
        ruta_concesion.cargar_prueba.cache_clear()


def test_fichero_de_prueba_ausente_sale_con_2(monkeypatch, capsys):
    # IMPORTANT/MINOR 6: un fichero empaquetado ausente lanzaba
    # `FileNotFoundError` sin capturar (traceback, exit 1). Debe salir con 2
    # nombrando el fichero, igual que un CSV inválido.
    def ausente():
        raise FileNotFoundError(
            "[Errno 2] No such file or directory: 'ruta_concesion_prueba.csv'"
        )

    monkeypatch.setattr(evaluar_ruta, "cargar_prueba", ausente)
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
    monkeypatch.setattr(evaluar_ruta, "cargar_prueba_febrero", lambda: _etiquetas("f"))
    monkeypatch.setattr(evaluar_ruta, "cargar_etiquetas", lambda: _etiquetas("d"))
    with pytest.raises(SystemExit) as salida:
        evaluar_ruta._main()
    assert salida.value.code == 2
    assert "prueba de enero" in capsys.readouterr().err


def test_febrero_bajo_el_minimo_sale_con_2(sin_base, monkeypatch, capsys):
    corto = tuple(
        e._replace(ruta_concesion=None, etiquetador=None, fecha_etiqueta=None) if i < 5 else e
        for i, e in enumerate(_etiquetas("f"))
    )
    monkeypatch.setattr(evaluar_ruta, "cargar_prueba_febrero", lambda: corto)
    with pytest.raises(SystemExit) as salida:
        evaluar_ruta._main()
    assert salida.value.code == 2
    assert "febrero" in capsys.readouterr().err


def test_febrero_ausente_sale_con_2_nombrando_febrero(sin_base, monkeypatch, capsys):
    def ausente():
        raise FileNotFoundError(
            "[Errno 2] No such file or directory: 'ruta_concesion_prueba_febrero.csv'"
        )

    monkeypatch.setattr(evaluar_ruta, "cargar_prueba_febrero", ausente)
    with pytest.raises(SystemExit) as salida:
        evaluar_ruta._main()
    assert salida.value.code == 2
    err = capsys.readouterr().err
    assert "febrero" in err and "ruta_concesion_prueba_febrero.csv" in err


def test_febrero_invalido_sale_con_2_nombrando_febrero(sin_base, monkeypatch, capsys):
    # Se fuerza el cargador real de febrero a leer un CSV con una clase mala.
    from boe_agent.dominio import ruta_concesion

    real_leer = ruta_concesion._leer
    malo = (
        "id_convocatoria,nivel1,convocatoria,ruta_concesion,etiquetador,fecha_etiqueta,nota\n"
        "1,ESTADO,A,mala_clase,x,2026-09-28,\n"
    )

    def falso_leer(ruta, nombre):
        if nombre == ruta_concesion._NOMBRE_PRUEBA_FEBRERO:
            return malo
        return real_leer(ruta, nombre)

    monkeypatch.setattr(ruta_concesion, "_leer", falso_leer)
    monkeypatch.setattr(evaluar_ruta, "cargar_prueba_febrero", ruta_concesion.cargar_prueba_febrero)
    ruta_concesion.cargar_prueba_febrero.cache_clear()
    try:
        with pytest.raises(SystemExit) as salida:
            evaluar_ruta._main()
        assert salida.value.code == 2
        err = capsys.readouterr().err
        assert "febrero" in err and "ruta_concesion_prueba_febrero.csv" in err
    finally:
        ruta_concesion.cargar_prueba_febrero.cache_clear()


#: El paquete real de `evaluar_ruta.py`: la base para resolver sus imports
#: relativos, igual que hace `importlib._bootstrap._resolve_name`.
_PAQUETE = "boe_agent.comandos"


def _modulos_importados(fuente: str):
    """Cada módulo que `fuente` importa, resuelto a su nombre absoluto: los
    imports relativos se resuelven contra `_PAQUETE` por su `level`, como
    hace el intérprete, no por una subcadena del texto."""
    arbol = ast.parse(fuente)
    for nodo in ast.walk(arbol):
        if isinstance(nodo, ast.Import):
            for alias in nodo.names:
                yield alias.name
        elif isinstance(nodo, ast.ImportFrom):
            if not nodo.level:
                if nodo.module:
                    yield nodo.module
                continue
            bits = _PAQUETE.rsplit(".", nodo.level - 1)
            assert len(bits) >= nodo.level, "import relativo más allá del paquete raíz"
            base = bits[0]
            yield f"{base}.{nodo.module}" if nodo.module else base


def test_no_importa_nada_de_db():
    """Ningún import de `evaluar_ruta.py`, directo o relativo, resuelve a
    `boe_agent.db` o a nada debajo: una subcadena en el texto no bastaría
    contra `from ..db import conexion` (sin `boe_agent.db` literal)."""
    fuente = Path(evaluar_ruta.__file__).read_text(encoding="utf-8")
    for modulo in _modulos_importados(fuente):
        assert modulo != "boe_agent.db" and not modulo.startswith("boe_agent.db."), modulo
