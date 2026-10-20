"""Tests de `tests.apoyo.migracion_texto`: dónde vive la última definición de
una vista o una función, y dónde acaba su cuerpo.

Las ataduras de `test_ruta_convocatoria_texto.py`, `test_ventanas_barridas_texto.py`
y `dominio/test_mascara.py` comparan una constante de Python contra la última
definición de su objeto. Si esa búsqueda devuelve una definición que ya no
corre, la atadura compara contra un fantasma y sigue en verde. Aquí, sobre un
`migraciones/` sintético (`RAIZ` apuntado a `tmp_path`), los dos casos que la
versión anterior no veía (2026-10-14): una migración posterior que BORRA el
objeto, y un `;` dentro de un literal del cuerpo. Offline.
"""

from __future__ import annotations

import pytest

from tests.apoyo import migracion_texto
from tests.apoyo.migracion_texto import cuerpo_de_vista, ultima_que_define_funcion, ultima_que_define_vista


@pytest.fixture
def migraciones(tmp_path, monkeypatch):
    """Escribe `{nombre: sql}` en un `migraciones/` de usar y tirar."""
    (tmp_path / "migraciones").mkdir()
    monkeypatch.setattr(migracion_texto, "RAIZ", tmp_path)

    def escribir(ficheros: dict[str, str]) -> None:
        for nombre, sql in ficheros.items():
            (tmp_path / "migraciones" / nombre).write_text(sql, encoding="utf-8")

    return escribir


class TestUnObjetoBorradoNoTieneUltimaDefinicion:
    def test_una_vista_borrada_despues_es_un_rojo(self, migraciones):
        migraciones({
            "0001_a.sql": "CREATE VIEW v_x AS SELECT 1;\n",
            "0002_b.sql": "DROP VIEW v_x;\n",
        })
        with pytest.raises(AssertionError, match="0002_b.sql borra la vista 'v_x'"):
            ultima_que_define_vista("v_x")

    def test_borrada_y_recreada_en_la_misma_migracion_es_esa(self, migraciones):
        migraciones({
            "0001_a.sql": "CREATE VIEW v_x AS SELECT 1;\n",
            "0002_b.sql": "DROP VIEW v_x;\nCREATE VIEW v_x AS SELECT 2;\n",
        })
        assert ultima_que_define_vista("v_x").name == "0002_b.sql"

    def test_creada_y_luego_borrada_en_la_misma_migracion_es_un_rojo(self, migraciones):
        migraciones({"0001_a.sql": "CREATE VIEW v_x AS SELECT 1;\nDROP VIEW IF EXISTS v_x;\n"})
        with pytest.raises(AssertionError, match="borra"):
            ultima_que_define_vista("v_x")

    def test_cuenta_dentro_de_una_lista_cualificada(self, migraciones):
        migraciones({
            "0001_a.sql": "CREATE VIEW v_x AS SELECT 1;\n",
            "0002_b.sql": "DROP VIEW IF EXISTS v_otra, public.v_x CASCADE;\n",
        })
        with pytest.raises(AssertionError, match="borra"):
            ultima_que_define_vista("v_x")

    def test_borrar_otra_que_empieza_igual_no_cuenta(self, migraciones):
        migraciones({
            "0001_a.sql": "CREATE VIEW v_x AS SELECT 1;\n",
            "0002_b.sql": "DROP VIEW v_x_bis;\n",
        })
        assert ultima_que_define_vista("v_x").name == "0001_a.sql"

    def test_un_drop_en_un_comentario_no_cuenta(self, migraciones):
        migraciones({
            "0001_a.sql": "CREATE VIEW v_x AS SELECT 1;\n",
            "0002_b.sql": "-- un día habrá que hacer DROP VIEW v_x;\nSELECT 1;\n",
        })
        assert ultima_que_define_vista("v_x").name == "0001_a.sql"

    def test_una_funcion_borrada_es_un_rojo(self, migraciones):
        migraciones({
            "0001_a.sql": "CREATE FUNCTION f(t text) RETURNS text LANGUAGE sql AS $$ SELECT t $$;\n",
            "0002_b.sql": "DROP FUNCTION f(text);\n",
        })
        with pytest.raises(AssertionError, match="borra la función 'f'"):
            ultima_que_define_funcion("f")


class TestElCuerpoDeUnaVistaAcabaEnSuPuntoYComa:
    def test_un_punto_y_coma_dentro_de_un_literal_no_lo_corta(self):
        sql = "CREATE VIEW v_x AS SELECT 'a;b' AS c, 'it''s;' AS d, 2 AS e;\nSELECT 3;\n"
        cuerpo = cuerpo_de_vista(sql, "v_x")
        assert cuerpo.endswith("2 AS e")
        assert "SELECT 3" not in cuerpo

    def test_sin_punto_y_coma_llega_al_final(self):
        assert cuerpo_de_vista("CREATE VIEW v_x AS SELECT 1", "v_x").endswith("SELECT 1")
