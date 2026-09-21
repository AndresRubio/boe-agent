"""La clave del convocante: qué funde y, sobre todo, qué NO funde.

Los valores de los casos salen de la población medida (diseño §1.2, §1.3),
no de ejemplos inventados: `ALICANTE/ALACANT` y `ÁLAMO, EL` son dos de las
406 grafías de `nivel3` de enero de 2025, y son justamente las que una
normalización más agresiva estropearía."""

import pytest

from boe_agent.dominio.convocante import AUSENTE, SEPARADOR, clave_convocante


class TestFundeLaGrafiaQueEsLaMismaCadena:
    def test_colapsa_los_espacios_interiores_y_los_de_los_bordes(self):
        assert clave_convocante("ESTADO", "X", "  A   B ") == clave_convocante(
            "ESTADO", "X", "A B"
        )

    def test_ignora_las_mayusculas(self):
        assert clave_convocante("ESTADO", "X", "A B") == clave_convocante(
            "estado", "x", "a b"
        )

    def test_el_nivel1_tambien_se_normaliza(self):
        assert clave_convocante(" AUTONOMICA ", None, None) == clave_convocante(
            "autonomica", None, None
        )


class TestNoFundeLoQueNadieHaDemostradoQueSeaLoMismo:
    def test_los_acentos_distinguen(self):
        # Medido: quitar acentos funde 0 de las 406 grafías de `nivel3`.
        # Su beneficio es cero y su coste no lo es.
        assert clave_convocante("LOCAL", "X", "ÁLAMO") != clave_convocante(
            "LOCAL", "X", "ALAMO"
        )

    def test_la_puntuacion_distingue(self):
        # `ALICANTE/ALACANT` es un nombre bilingüe: la barra es parte del
        # nombre, no un separador que haya que limpiar.
        assert clave_convocante("LOCAL", "X", "ALICANTE/ALACANT") != clave_convocante(
            "LOCAL", "X", "ALICANTE ALACANT"
        )

    def test_el_articulo_invertido_no_se_reordena(self):
        assert clave_convocante("LOCAL", "X", "ÁLAMO, EL") != clave_convocante(
            "LOCAL", "X", "EL ÁLAMO"
        )

    def test_el_nivel3_solo_no_es_la_clave(self):
        # 406 grafías de nivel3 dan 421 pares (nivel2, nivel3): al menos 15
        # nombres de tercer nivel se repiten bajo segundos niveles distintos.
        assert clave_convocante("LOCAL", "A", "SERVICIOS") != clave_convocante(
            "LOCAL", "B", "SERVICIOS"
        )


class TestLaAusenciaNoEsUnValor:
    def test_ninguno_y_la_cadena_vacia_son_la_misma_ausencia(self):
        assert clave_convocante("ESTADO", None, None) == clave_convocante(
            "ESTADO", "", "   "
        )

    def test_la_ausencia_no_se_confunde_con_un_nivel_publicado(self):
        assert clave_convocante("ESTADO", "X", None) != clave_convocante(
            "ESTADO", "X", "X"
        )

    def test_la_ausencia_se_representa_como_none_no_como_cadena(self):
        assert clave_convocante("ESTADO", None, None) == ("estado", None, None)


class TestLosSeparadoresNoPuedenAparecerEnUnNivel:
    def test_son_caracteres_de_control_distintos_entre_si(self):
        assert SEPARADOR != AUSENTE
        assert len(SEPARADOR) == 1 and len(AUSENTE) == 1
        assert ord(SEPARADOR) < 0x20 and ord(AUSENTE) < 0x20

    def test_un_nivel1_vacio_es_un_error_no_una_clave(self):
        # `concesion.nivel1` es NOT NULL y no vacío (`0007`). Una clave con
        # el primer nivel vacío sería una clave de pagador sin pagador.
        with pytest.raises(ValueError):
            clave_convocante("   ", None, None)


class TestEsTotalYDeterminista:
    def test_el_mismo_triple_da_siempre_la_misma_clave(self):
        uno = clave_convocante("ESTADO", "MINISTERIO", "DIRECCIÓN GENERAL")
        otro = clave_convocante("ESTADO", "MINISTERIO", "DIRECCIÓN GENERAL")
        assert uno == otro

    def test_no_mira_mas_alla_de_su_propio_triple(self):
        # No hay estado, ni caché, ni comparación con otros convocantes: la
        # decisión 2 prohíbe emparejar por parecido y aquí no hay con qué.
        assert clave_convocante("A", None, None) == ("a", None, None)
