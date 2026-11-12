"""La aritmética de calendario del dominio: el rango explícito y sus tramos.

No toca base de datos ni red; es la única copia de estas funciones, así que
los cuatro comandos que antes las duplicaban se prueban aquí de una vez."""

from datetime import date, datetime, timezone

import pytest

from boe_agent.dominio.calendario import (
    ayer_en_madrid,
    describir,
    dias_del_rango,
    hoy_en_madrid,
    tramos,
)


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


def _utc(año: int, mes: int, dia: int, hora: int, minuto: int) -> datetime:
    return datetime(año, mes, dia, hora, minuto, tzinfo=timezone.utc)


class TestHoyEnMadrid:
    """Diseño T1 §2.6: un día no ha terminado hasta que termina en Madrid, y
    la base corre en `Etc/UTC` (`SHOW timezone` en 5433, 2026-11-11)."""

    def test_las_23_30_utc_de_noviembre_ya_son_el_dia_siguiente_en_madrid(self):
        assert hoy_en_madrid(_utc(2026, 11, 11, 23, 30)) == date(2026, 11, 12)

    def test_en_verano_el_dia_cambia_a_las_22_utc(self):
        """Con el horario de verano Madrid va dos horas por delante: el borde
        está a las 22:00 UTC y no a las 23:00."""
        assert hoy_en_madrid(_utc(2026, 7, 1, 21, 59)) == date(2026, 7, 1)
        assert hoy_en_madrid(_utc(2026, 7, 1, 22, 0)) == date(2026, 7, 2)

    def test_un_ahora_sin_zona_se_rechaza(self):
        """Sin zona no se sabe qué instante es: `astimezone` lo leería en la
        hora local de la máquina, que es justo lo que esto existe para evitar."""
        with pytest.raises(ValueError, match="zona"):
            hoy_en_madrid(datetime(2026, 11, 11, 23, 30))

    def test_sin_ahora_lee_el_reloj(self):
        assert type(hoy_en_madrid()) is date


class TestAyerEnMadrid:
    def test_es_el_dia_anterior_al_de_madrid_y_no_al_de_utc(self):
        """El último día que una ventana puede cerrar: a las 23:30 UTC del 11
        de noviembre ya es 12 en Madrid, así que ayer es el 11."""
        assert ayer_en_madrid(_utc(2026, 11, 11, 23, 30)) == date(2026, 11, 11)
