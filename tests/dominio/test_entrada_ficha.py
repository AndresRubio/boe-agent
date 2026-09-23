"""Tests de `boe_agent.dominio.entrada_ficha`: qué escribió quien pide una
ficha. Criterios F1-C1 y F1-C2 del diseño
(`docs/superpowers/specs/2026-09-23-unidad-f1-ficha-design.md` §2.1, §5).

Offline: ni base ni red. Lo que defienden: que lo enmascarado se reconoce
ANTES que cualquier forma de NIF y antes de cualquier búsqueda, y que un NIF
escrito de cualquier manera llega normalizado.
"""

import pytest

from boe_agent.dominio.entrada_ficha import Enmascarado, Nif, Texto, clasificar


class TestLoEnmascaradoNoTieneFicha:
    @pytest.mark.parametrize(
        "entrada",
        [
            "****0891*",  # la forma del BOE medida en 5433
            "*1234*",
            "****1234* NOMBRE APELLIDO",  # un nombre de BDNS pegado tal cual
            "  ****0891*  ",
            "fundaci*",  # un comodín: la búsqueda no lo usa, y se rechaza igual
        ],
    )
    def test_cualquier_asterisco_es_enmascarado(self, entrada):
        assert clasificar(entrada) == Enmascarado()

    def test_la_mascara_se_mira_antes_que_la_forma_de_nif(self):
        # Sin asterisco sería un CIF válido; con él no puede llegar a serlo.
        assert clasificar("Q2866001G*") == Enmascarado()


class TestUnNifLlegaNormalizado:
    @pytest.mark.parametrize(
        "entrada",
        ["Q2866001G", " q2866001g ", "Q 2866001 G", "q2866001G"],
    )
    def test_un_cif_escrito_de_cualquier_manera(self, entrada):
        assert clasificar(entrada) == Nif("Q2866001G")

    @pytest.mark.parametrize(
        "entrada, esperado",
        [
            ("12345678z", "12345678Z"),  # forma de DNI
            ("x1234567l", "X1234567L"),  # forma de NIE
            ("A78053147", "A78053147"),
        ],
    )
    def test_toda_forma_publicada_es_nif(self, entrada, esperado):
        assert clasificar(entrada) == Nif(esperado)


class TestLoDemasEsTexto:
    @pytest.mark.parametrize(
        "entrada, esperado",
        [
            ("cruz roja", "cruz roja"),
            ("  fundacion  ", "fundacion"),
            ("Q2866001", "Q2866001"),  # le falta el dígito de control: no es forma de NIF
        ],
    )
    def test_texto_recortado(self, entrada, esperado):
        assert clasificar(entrada) == Texto(esperado)

    @pytest.mark.parametrize("entrada", ["", "   "])
    def test_vacio_lanza(self, entrada):
        with pytest.raises(ValueError):
            clasificar(entrada)
