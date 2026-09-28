"""El modo `--febrero` del sorteo (P5c, tarea 1), sin base de datos.

Una conexión falsa anota lo que `muestrear` manda al cursor: lo que importa
aquí son los parámetros de la consulta (ventana, semilla, cuotas, exclusiones),
no las filas. Nada de esto llama a `clasificar` ni a `evaluar`: hasta que las
etiquetas de febrero estén comiteadas nada puntúa esos títulos (DP5c-5).
"""

from __future__ import annotations

import json

import pytest

from boe_agent.dominio.ruta_concesion import cargar_etiquetas, cargar_prueba
from tests.fixtures import muestrear_ruta_concesion as m


class _Cursor:
    def __init__(self, conn):
        self._conn = conn

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def execute(self, sql, params):
        self._conn.llamadas.append((sql, params))

    def fetchall(self):
        return []


class _Conexion:
    def __init__(self):
        self.llamadas: list[tuple[str, dict]] = []
        self.cerrada = False

    def cursor(self):
        return _Cursor(self)

    def rollback(self):
        pass

    def close(self):
        self.cerrada = True


@pytest.fixture
def conexion(monkeypatch):
    conn = _Conexion()
    monkeypatch.setattr("boe_agent.db.conexion.conectar", lambda: conn)
    return conn


class TestConstantes:
    def test_los_valores_de_febrero(self):
        assert m.SEMILLA_FEBRERO == "p5c-febrero-2026-09-28"
        assert m.CUOTAS_FEBRERO == {"ESTADO": 60, "AUTONOMICA": 60, "LOCAL": 60, "OTROS": 17}
        assert m.VENTANA_FEBRERO == ("2025-02-01", "2025-02-28")
        assert m.RUTA_FEBRERO.name == "ruta_concesion_prueba_febrero.csv"
        assert m.RUTA_FEBRERO.parent == m.RUTA_PRUEBA.parent

    def test_la_semilla_de_febrero_no_es_la_de_enero(self):
        assert m.SEMILLA_FEBRERO not in {m.SEMILLA, m.SEMILLA_PRUEBA}


class TestMuestrearLaVentana:
    def test_sin_ventana_manda_desde_y_hasta_nulos(self):
        conn = _Conexion()
        m.muestrear(conn, semilla="s", cuotas={"ESTADO": 1})
        (_, params), = conn.llamadas
        assert params["desde"] is None
        assert params["hasta"] is None

    def test_con_ventana_manda_las_dos_fechas(self):
        conn = _Conexion()
        m.muestrear(conn, semilla="s", cuotas={"ESTADO": 1}, ventana=m.VENTANA_FEBRERO)
        (_, params), = conn.llamadas
        assert params["desde"] == "2025-02-01"
        assert params["hasta"] == "2025-02-28"

    def test_la_consulta_filtra_por_fecha_de_concesion(self):
        conn = _Conexion()
        m.muestrear(conn, semilla="s", cuotas={"ESTADO": 1}, ventana=m.VENTANA_FEBRERO)
        (sql, _), = conn.llamadas
        assert "%(desde)s::date IS NULL" in sql
        assert "fecha_concesion BETWEEN %(desde)s::date AND %(hasta)s::date" in sql


class TestMainFebrero:
    def test_pasa_semilla_cuotas_ventana_y_las_dos_exclusiones(self, conexion, tmp_path):
        ruta = tmp_path / "febrero.csv"
        assert m.main(["x", "--febrero", str(ruta)]) == 0
        (_, params), = conexion.llamadas
        desarrollo = {e.id_convocatoria for e in cargar_etiquetas()}
        enero = {e.id_convocatoria for e in cargar_prueba()}
        assert set(params["excluir"]) == desarrollo | enero
        assert len(params["excluir"]) == 374
        assert params["semilla"] == m.SEMILLA_FEBRERO
        assert json.loads(params["cuotas"]) == m.CUOTAS_FEBRERO
        assert params["desde"] == "2025-02-01"
        assert params["hasta"] == "2025-02-28"
        assert ruta.exists()
        assert conexion.cerrada

    def test_prueba_de_enero_no_lleva_ventana_y_excluye_solo_desarrollo(self, conexion, tmp_path):
        assert m.main(["x", "--prueba", str(tmp_path / "p.csv")]) == 0
        (_, params), = conexion.llamadas
        assert params["desde"] is None and params["hasta"] is None
        assert set(params["excluir"]) == {e.id_convocatoria for e in cargar_etiquetas()}
        assert params["semilla"] == m.SEMILLA_PRUEBA

    def test_p4_sin_modo_no_lleva_ventana_ni_exclusiones(self, conexion, tmp_path):
        assert m.main(["x", str(tmp_path / "d.csv")]) == 0
        (_, params), = conexion.llamadas
        assert params["desde"] is None and params["hasta"] is None
        assert params["excluir"] == []
        assert params["semilla"] == m.SEMILLA

    def test_febrero_y_prueba_son_excluyentes(self, conexion, tmp_path, capsys):
        ruta = tmp_path / "x.csv"
        assert m.main(["x", "--febrero", "--prueba", str(ruta)]) != 0
        err = capsys.readouterr().err
        assert "--febrero" in err and "--prueba" in err
        assert conexion.llamadas == []
        assert not ruta.exists()

    def test_no_sobrescribe_un_febrero_ya_etiquetado(self, conexion, tmp_path, capsys):
        ruta = tmp_path / "f.csv"
        ruta.write_text(
            ",".join(m.CABECERA) + "\n1,ESTADO,A,convenio,x,2026-09-28,R1 · alta · m\n",
            encoding="utf-8",
        )
        assert m.main(["x", "--febrero", str(ruta)]) == 1
        assert conexion.llamadas == []
