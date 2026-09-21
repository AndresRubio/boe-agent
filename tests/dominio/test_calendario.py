"""La aritmética de calendario del dominio: el rango explícito y sus tramos.

No toca base de datos ni red; es la única copia de estas funciones, así que
los cuatro comandos que antes las duplicaban se prueban aquí de una vez."""

from datetime import date

import pytest

from boe_agent.dominio.calendario import describir, dias_del_rango, tramos


class TestDiasDelRango:
    def test_un_solo_dia_es_un_dia(self):
        """Los dos extremos están incluidos, así que `[d, d]` es `[d]` y no
        una lista vacía."""
        assert dias_del_rango(date(2025, 1, 31), date(2025, 1, 31)) == [date(2025, 1, 31)]

    def test_cruza_el_fin_de_mes_por_aritmetica_de_fechas(self):
        """El 31 de enero y el 1 de febrero son contiguos aunque sus cadenas
        no se parezcan: nunca se suma sobre el texto."""
        assert dias_del_rango(date(2024, 2, 28), date(2024, 3, 1)) == [
            date(2024, 2, 28),
            date(2024, 2, 29),
            date(2024, 3, 1),
        ]

    def test_un_rango_invertido_lanza_en_vez_de_devolver_vacio(self):
        """Cero días recorridos informarían "0 días, 0 fallos": un parte de
        salud sobre un rango que nadie ha mirado."""
        with pytest.raises(ValueError, match="al revés"):
            dias_del_rango(date(2025, 2, 2), date(2025, 1, 30))


class TestTramos:
    def test_agrupa_lo_contiguo_y_corta_en_el_hueco(self):
        assert tramos(
            ["2025-01-31", "2025-02-01", "2025-02-03"]
        ) == [("2025-01-31", "2025-02-01"), ("2025-02-03", "2025-02-03")]

    def test_sin_dias_no_hay_tramos(self):
        assert tramos([]) == []


class TestDescribir:
    def test_lleva_el_tipo_ademas_del_mensaje(self):
        """Una fila del libro que sólo dijera `''` no sirve para decidir
        nada, y una excepción sin mensaje existe."""
        assert describir(ValueError("")) == "ValueError: "
        assert describir(KeyError("k")) == "KeyError: 'k'"
