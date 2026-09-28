"""Tests de `boe_agent.dominio.tipo_entidad`: el mapeo publicado como dato.

Puros, sin marcas -- no abren conexión ni tocan la red. `cargar_prefijos` y
`cargar_excepciones` leen los CSV empaquetados y `tipo_de` nunca revienta con
`KeyError`.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from tests.apoyo.escaner_red import nombres_de_red_importados
from tests.apoyo.migracion_texto import literales_de_constraint

from boe_agent.db.migraciones import DIRECTORIO_POR_DEFECTO

from boe_agent.dominio.tipo_entidad import (
    SIN_CLASIFICAR,
    TIPOS,
    cargar_excepciones,
    cargar_prefijos,
    tipo_de,
)

#: El CSV de prefijos entero, fila a fila: cambiar una es cambiar este test,
#: a propósito.
PREFIJOS_PUBLICADOS = {
    "A": "empresa",
    "B": "empresa",
    "C": "empresa",
    "D": "empresa",
    "E": "empresa",
    "F": "empresa",
    "J": "empresa",
    "U": "empresa",
    "G": "sin_animo_lucro",
    "R": "sin_animo_lucro",
    "P": "administracion",
    "S": "administracion",
    "H": "otros",
    "V": "sin_clasificar",
}

#: El CSV de excepciones entero, fila a fila.
EXCEPCIONES_PUBLICADAS = {
    "Q0332001G": "administracion",  # febrero de 2025, umbral de 1 M€
    "Q0700451H": "otros",
    "Q0818001J": "administracion",
    "Q0876006H": "administracion",  # febrero de 2025, umbral de 1 M€
    "Q0921001D": "otros",  # febrero de 2025, umbral de 1 M€
    "Q0968272E": "administracion",
    "Q1500336A": "administracion",
    "Q2802152E": "administracion",
    "Q2818002D": "administracion",
    "Q2818058F": "administracion",
    "Q2861004F": "otros",
    "Q2863007G": "otros",  # febrero de 2025, umbral de 1 M€
    "Q2866001G": "sin_animo_lucro",
    "Q2871007G": "otros",
    "Q2878009F": "sin_animo_lucro",
    "Q2918001E": "administracion",
    "Q3667002D": "administracion",
    "Q3918001C": "administracion",
    "Q4421002I": "otros",
    "Q4618001D": "administracion",  # febrero de 2025, umbral de 1 M€
    "Q4618002B": "administracion",
    "Q4718001C": "administracion",
    "Q5350015C": "administracion",  # febrero de 2025, umbral de 1 M€
    "Q5850011G": "administracion",
    "Q5855012J": "otros",  # febrero de 2025, umbral de 1 M€
    "Q5855029D": "administracion",  # febrero de 2025, umbral de 1 M€
    "Q5856176B": "otros",  # febrero de 2025, umbral de 1 M€
    "Q6250003H": "administracion",  # febrero de 2025, umbral de 1 M€
    "Q7855055E": "otros",  # febrero de 2025, umbral de 1 M€
    "Q8255003I": "sin_animo_lucro",
    "Q8650002B": "administracion",
    "Q9655801J": "otros",  # febrero de 2025, umbral de 1 M€
}


class TestElMapaEsUnDato:
    def test_los_prefijos_se_cargan_del_csv_empaquetado(self):
        assert cargar_prefijos() == PREFIJOS_PUBLICADOS

    def test_las_excepciones_se_cargan_del_csv_empaquetado(self):
        assert cargar_excepciones() == EXCEPCIONES_PUBLICADAS

    def test_q_no_tiene_fila_de_prefijo_a_proposito(self):
        # El default de un Q no curado es sin_clasificar: una fila de
        # prefijo para Q lo convertiría en otra cosa en silencio.
        assert "Q" not in cargar_prefijos()

    def test_v_es_sin_clasificar_por_una_fila_explicita(self):
        # P1-C3: la fila existe, no es sólo el fallback.
        assert cargar_prefijos()["V"] == SIN_CLASIFICAR

    def test_todo_valor_de_prefijos_esta_en_tipos(self):
        assert set(cargar_prefijos().values()) <= TIPOS

    def test_todo_valor_de_excepciones_esta_en_tipos(self):
        assert set(cargar_excepciones().values()) <= TIPOS

    def test_ninguna_excepcion_es_sin_clasificar(self):
        assert SIN_CLASIFICAR not in cargar_excepciones().values()

    def test_hay_exactamente_cinco_tipos(self):
        assert len(TIPOS) == 5


class TestCruzRoja:
    def test_cruz_roja_tipa_como_sin_animo_lucro(self):
        # P1-C1, el done-when de la unidad.
        assert tipo_de("Q2866001G") == "sin_animo_lucro"

    def test_un_q_no_curado_es_sin_clasificar(self):
        assert tipo_de("Q9999999Z") == SIN_CLASIFICAR

    def test_la_excepcion_gana_sobre_el_prefijo_y_el_prefijo_no_existe(self):
        # La victoria de la excepción no es vacía: el prefijo Q no tiene
        # fila, así que sólo la excepción puede dar sin_animo_lucro.
        assert "Q" not in cargar_prefijos()
        assert tipo_de("Q2866001G") == "sin_animo_lucro"


class TestElDesconocidoEsExplicito:
    @pytest.mark.parametrize(
        "nif",
        [None, "", "N0085425G", "W0000000A", "Y1920043V", "12345678Z"],
    )
    def test_da_el_centinela_y_no_none_ni_keyerror(self, nif):
        resultado = tipo_de(nif)
        assert resultado == SIN_CLASIFICAR
        assert resultado is not None


class TestElFicheroMalFormadoSeQueja:
    def _prefijos(self, tmp_path, contenido):
        ruta = tmp_path / "tipo_entidad_prefijos.csv"
        ruta.write_text(contenido, encoding="utf-8")
        return ruta

    def _excepciones(self, tmp_path, contenido):
        ruta = tmp_path / "tipo_entidad_excepciones.csv"
        ruta.write_text(contenido, encoding="utf-8")
        return ruta

    def test_un_tipo_desconocido_en_prefijos_es_un_error(self, tmp_path):
        ruta = self._prefijos(
            tmp_path,
            "prefijo,tipo,nota\nA,persona_fisica,x\n",
        )
        with pytest.raises(ValueError):
            cargar_prefijos(ruta=ruta)

    def test_un_prefijo_fuera_de_letras_de_persona_juridica_es_un_error(self, tmp_path):
        ruta = self._prefijos(
            tmp_path,
            "prefijo,tipo,nota\nK,empresa,x\n",
        )
        with pytest.raises(ValueError):
            cargar_prefijos(ruta=ruta)

    def test_una_fila_q_en_prefijos_es_un_error(self, tmp_path):
        ruta = self._prefijos(
            tmp_path,
            "prefijo,tipo,nota\nQ,sin_animo_lucro,x\n",
        )
        with pytest.raises(ValueError):
            cargar_prefijos(ruta=ruta)

    def test_una_fila_repetida_en_prefijos_es_un_error(self, tmp_path):
        ruta = self._prefijos(
            tmp_path,
            "prefijo,tipo,nota\nA,empresa,x\nA,empresa,y\n",
        )
        with pytest.raises(ValueError):
            cargar_prefijos(ruta=ruta)

    def test_una_clave_vacia_en_prefijos_es_un_error(self, tmp_path):
        ruta = self._prefijos(
            tmp_path,
            "prefijo,tipo,nota\n,empresa,x\n",
        )
        with pytest.raises(ValueError):
            cargar_prefijos(ruta=ruta)

    def test_un_tipo_desconocido_en_excepciones_es_un_error(self, tmp_path):
        ruta = self._excepciones(
            tmp_path,
            "nif,nombre_observado,tipo,nota\nQ1234567A,X,persona_fisica,x\n",
        )
        with pytest.raises(ValueError):
            cargar_excepciones(ruta=ruta)

    def test_una_excepcion_que_no_empieza_por_q_es_un_error(self, tmp_path):
        ruta = self._excepciones(
            tmp_path,
            "nif,nombre_observado,tipo,nota\nB1234567A,X,empresa,x\n",
        )
        with pytest.raises(ValueError):
            cargar_excepciones(ruta=ruta)

    def test_una_excepcion_sin_clasificar_es_un_error(self, tmp_path):
        ruta = self._excepciones(
            tmp_path,
            "nif,nombre_observado,tipo,nota\nQ1234567A,X,sin_clasificar,x\n",
        )
        with pytest.raises(ValueError):
            cargar_excepciones(ruta=ruta)

    def test_una_clave_repetida_en_excepciones_es_un_error(self, tmp_path):
        ruta = self._excepciones(
            tmp_path,
            "nif,nombre_observado,tipo,nota\n"
            "Q1234567A,X,empresa,x\n"
            "Q1234567A,Y,otros,y\n",
        )
        with pytest.raises(ValueError):
            cargar_excepciones(ruta=ruta)

    def test_una_clave_vacia_en_excepciones_es_un_error(self, tmp_path):
        ruta = self._excepciones(
            tmp_path,
            "nif,nombre_observado,tipo,nota\n,X,empresa,x\n",
        )
        with pytest.raises(ValueError):
            cargar_excepciones(ruta=ruta)


class TestSinRed:
    def test_el_modulo_no_importa_nada_fuera_de_estandar(self):
        ruta = Path(__file__).resolve().parents[2] / "src" / "boe_agent" / "dominio" / "tipo_entidad.py"
        codigo = ruta.read_text(encoding="utf-8")
        assert nombres_de_red_importados(codigo) == []


class TestElCodominioSeEscribeUnaVez:
    def test_la_check_de_0016_lleva_exactamente_los_tipos_del_modulo(self):
        """**P1-C4.** El codominio de `tipo_entidad` está escrito dos
        veces -- `TIPOS` en este módulo y la CHECK
        `entidad_tipo_en_el_conjunto_cerrado` de `0016` -- y la segunda es
        la copia que no se puede evitar (una CHECK no puede llamar a
        Python). Este test las compara como **texto**, no por
        comportamiento: un test de comportamiento no puede detectar una
        duplicación, porque dos copias se comportan igual hasta el día
        exacto en que divergen.

        Es el mismo instrumento que
        `test_las_diecisiete_letras_de_la_orden_se_escriben_una_sola_vez`
        (`tests/dominio/test_nif.py`), aplicado a una CHECK en vez de a una
        columna generada. La longitud se afirma aparte: un literal repetido
        en la CHECK pasaría la igualdad de conjuntos.

        Se le pasa sólo la sentencia que declara la CHECK:
        `cuerpo_de_constraint` recorta hasta la siguiente `CONSTRAINT` o el
        final del fichero, y en `0016` detrás viene `v_cobertura`, cuyos
        literales (`'concesiones'`, `'entidades con NIF'`...) entrarían
        como si fueran del codominio."""
        sql = (DIRECTORIO_POR_DEFECTO / "0016_tipo_entidad.sql").read_text(
            encoding="utf-8"
        )
        nombre = "entidad_tipo_en_el_conjunto_cerrado"
        (sentencia,) = [s for s in sql.split(";") if f"CONSTRAINT {nombre}" in s]
        literales = literales_de_constraint(sentencia, nombre)
        assert set(literales) == TIPOS, (
            f"la CHECK entidad_tipo_en_el_conjunto_cerrado lleva "
            f"{sorted(set(literales))}, pero boe_agent.dominio.tipo_entidad "
            f"define TIPOS={sorted(TIPOS)}: el esquema y la única definición "
            f"del codominio ya no coinciden"
        )
        assert len(literales) == 5
