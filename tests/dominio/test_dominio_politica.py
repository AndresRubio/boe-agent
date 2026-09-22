"""Tests de `boe_agent.dominio.dominio_politica`: el mapeo publicado como dato.

Puros, sin marcas -- no abren conexión ni tocan la red. `cargar_dominios`
lee el CSV empaquetado y `dominio_de` nunca revienta con `KeyError`.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from boe_agent.dominio.dominio_politica import (
    DOMINIO_SIN_MAPEAR,
    cargar_dominios,
    dominio_de,
)

#: El CSV entero, fila a fila: cambiar una es cambiar este test, a propósito.
MAPA_PUBLICADO = {
    "4335": 9,   # Sanidad -> SANIDAD
    "4110": 11,  # Cultura -> CULTURA
    "6110": 2,   # Defensa -> DEFENSA
    "7320": 3,   # Interior -> SEGURIDAD CIUDADANA E INSTITUCIONES PENITENCIARIAS
    "9575": 16,  # Transición Ecológica -> INFRAESTRUCTURAS
    "9586": 16,  # Transportes -> INFRAESTRUCTURAS
    "9590": 10,  # Educación, FP y Deportes -> EDUCACIÓN
}

RUTA_FINALIDADES = Path(__file__).resolve().parents[1] / "fixtures" / "finalidades.json"


def _ids_de_finalidad() -> set[int]:
    datos = json.loads(RUTA_FINALIDADES.read_text(encoding="utf-8"))
    return {fila["id"] for fila in datos}


class TestElMapaEsUnDato:
    def test_se_carga_del_csv_empaquetado(self):
        mapa = cargar_dominios()
        assert mapa == MAPA_PUBLICADO

    def test_hacienda_no_tiene_fila_a_proposito(self):
        # 5140 apareció en el BOE del 2025-01-15 y no está en el CSV: ninguna
        # `finalidad` es "administración general", y forzar 18 (otras
        # actuaciones de carácter económico) atribuiría dinero sobre un cajón.
        assert "5140" not in MAPA_PUBLICADO
        assert dominio_de("5140") == DOMINIO_SIN_MAPEAR

    def test_la_clave_es_el_codigo_y_no_el_nombre(self):
        # Decisión 2 prohíbe emparejar por nombre. El nombre es documentación.
        mapa = cargar_dominios()
        assert dominio_de("4335") == 9
        # El nombre publicado en el CSV no es una clave válida.
        assert dominio_de("Ministerio de Sanidad") == DOMINIO_SIN_MAPEAR

    def test_cada_finalidad_del_csv_es_una_finalidad_de_verdad(self):
        # El codominio son los ids de `tests/fixtures/finalidades.json`.
        ids_validos = _ids_de_finalidad()
        mapa = cargar_dominios()
        assert set(mapa.values()) <= ids_validos
        assert 9 in ids_validos


class TestElDesconocidoEsExplicito:
    def test_un_codigo_sin_fila_da_el_centinela_y_no_none(self):
        assert dominio_de("0000") == DOMINIO_SIN_MAPEAR
        assert dominio_de("0000") is not None

    def test_un_codigo_ausente_da_el_centinela_y_no_revienta(self):
        # P1: «an explicit unknown, not a null that disappears».
        assert dominio_de(None) == DOMINIO_SIN_MAPEAR

    def test_el_centinela_no_es_ninguna_finalidad(self):
        # Los ids de `finalidades` son 1..21, medido. El 0 no colisiona.
        assert DOMINIO_SIN_MAPEAR == 0
        assert DOMINIO_SIN_MAPEAR not in _ids_de_finalidad()


class TestElFicheroMalFormadoSeQueja:
    def test_una_finalidad_no_entera_es_un_error_no_un_cero(self, tmp_path, monkeypatch):
        ruta = tmp_path / "dominio_politica.csv"
        ruta.write_text(
            "departamento_codigo,departamento_nombre,finalidad,nota\n"
            "4335,Ministerio de Sanidad,nueve,x\n",
            encoding="utf-8",
        )
        with pytest.raises(ValueError):
            cargar_dominios(ruta=ruta)

    def test_un_codigo_repetido_es_un_error_y_no_gana_el_ultimo(self, tmp_path):
        ruta = tmp_path / "dominio_politica.csv"
        ruta.write_text(
            "departamento_codigo,departamento_nombre,finalidad,nota\n"
            "4335,Ministerio de Sanidad,9,x\n"
            "4335,Otro nombre,1,y\n",
            encoding="utf-8",
        )
        with pytest.raises(ValueError):
            cargar_dominios(ruta=ruta)

    def test_un_codigo_con_espacios_no_carga_silenciosamente(self, tmp_path):
        # C2: ' 4335 ' no es '4335' -- sin `.strip()` carga una clave que
        # `dominio_de("4335")` nunca alcanza.
        ruta = tmp_path / "dominio_politica.csv"
        ruta.write_text(
            "departamento_codigo,departamento_nombre,finalidad,nota\n"
            " 4335 ,Ministerio de Sanidad,9,x\n",
            encoding="utf-8",
        )
        assert cargar_dominios(ruta=ruta) == {"4335": 9}

    def test_un_codigo_vacio_es_un_error(self, tmp_path):
        ruta = tmp_path / "dominio_politica.csv"
        ruta.write_text(
            "departamento_codigo,departamento_nombre,finalidad,nota\n"
            ",Ministerio de Sanidad,9,x\n",
            encoding="utf-8",
        )
        with pytest.raises(ValueError):
            cargar_dominios(ruta=ruta)

    def test_una_finalidad_negativa_es_un_error(self, tmp_path):
        ruta = tmp_path / "dominio_politica.csv"
        ruta.write_text(
            "departamento_codigo,departamento_nombre,finalidad,nota\n"
            "4335,Ministerio de Sanidad,-3,x\n",
            encoding="utf-8",
        )
        with pytest.raises(ValueError):
            cargar_dominios(ruta=ruta)

    def test_una_finalidad_cero_es_un_error(self, tmp_path):
        # 0 es DOMINIO_SIN_MAPEAR, reservado para "sin fila": el CSV no
        # puede escribirlo.
        ruta = tmp_path / "dominio_politica.csv"
        ruta.write_text(
            "departamento_codigo,departamento_nombre,finalidad,nota\n"
            "4335,Ministerio de Sanidad,0,x\n",
            encoding="utf-8",
        )
        with pytest.raises(ValueError):
            cargar_dominios(ruta=ruta)

    def test_una_fila_corta_da_valueerror_no_typeerror(self, tmp_path):
        # C4: el docstring promete ValueError; una fila corta le da al lector
        # `None` en las columnas que faltan, y eso reventaba con TypeError.
        ruta = tmp_path / "dominio_politica.csv"
        ruta.write_text(
            "departamento_codigo,departamento_nombre,finalidad,nota\n"
            "4335\n",
            encoding="utf-8",
        )
        with pytest.raises(ValueError):
            cargar_dominios(ruta=ruta)


class TestElMapaSeCachea:
    def test_dos_llamadas_devuelven_el_mismo_objeto(self):
        # C5: sin caché, cada `dominio_de` reabre y reparsea el CSV.
        assert cargar_dominios() is cargar_dominios()
