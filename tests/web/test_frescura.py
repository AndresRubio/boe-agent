"""La línea de frescura (T2c, diseño §12.4): pura, un texto por estado."""

from datetime import UTC, date, datetime

from boe_agent.db import corridas
from boe_agent.db.corridas import SinCorridas, UltimaCorrida
from boe_agent.web.frescura import ATRASO_TOLERADO, TEXTO_DEL_RESULTADO, linea

INVIERNO = datetime(2026, 11, 14, 8, 12, tzinfo=UTC)  # 09:12 en Madrid (UTC+1)
VERANO = datetime(2026, 7, 14, 8, 12, tzinfo=UTC)  # 10:12 en Madrid (UTC+2)
LEIDA = datetime(2026, 11, 15, 10, 0, tzinfo=UTC)  # dos días después de 2026-11-13, en Madrid


def test_hay_un_texto_para_cada_resultado_que_registra_la_tuberia():
    assert set(TEXTO_DEL_RESULTADO) == set(corridas.RESULTADOS)


def test_cada_resultado_dice_su_texto():
    esperado = {
        corridas.AL_DIA: "al día",
        corridas.INCOMPLETA: "incompleta",
        corridas.FALLIDA: "fallida",
        corridas.PARADA_DURA: "parada por un dato incoherente",
        corridas.RECHAZADA: "rechazada",
    }
    assert TEXTO_DEL_RESULTADO == esperado
    for resultado, texto in esperado.items():
        estado = UltimaCorrida(INVIERNO, resultado, date(2026, 11, 13), LEIDA)
        assert linea(estado) == (
            f"Última corrida de la tubería: 2026-11-14 09:12 (hora de Madrid), {texto}. "
            "Datos al día hasta el 2026-11-13."
        )


def test_sin_ninguna_corrida_al_dia_lo_dice():
    estado = UltimaCorrida(INVIERNO, corridas.FALLIDA, None, LEIDA)
    assert linea(estado) == (
        "Última corrida de la tubería: 2026-11-14 09:12 (hora de Madrid), fallida. "
        "Ninguna corrida ha quedado al día todavía."
    )


def test_la_hora_es_la_de_madrid_en_verano():
    verano = linea(UltimaCorrida(VERANO, corridas.AL_DIA, date(2026, 7, 13), VERANO))
    assert "2026-07-14 10:12 (hora de Madrid)" in verano


def test_la_hora_cruza_la_medianoche_de_madrid():
    tarde = datetime(2026, 11, 14, 23, 30, tzinfo=UTC)
    texto = linea(UltimaCorrida(tarde, corridas.AL_DIA, date(2026, 11, 14), tarde))
    assert "2026-11-15 00:30" in texto


def test_sin_tabla_o_vacia_la_copia_se_cargo_a_mano():
    esperado = "Esta copia no registra ninguna corrida de la tubería: sus datos se cargaron a mano."
    assert linea(SinCorridas(corridas.SIN_TABLA)) == esperado
    assert linea(SinCorridas(corridas.VACIA)) == esperado


def test_sin_permiso_dice_que_no_deja_leer():
    assert linea(SinCorridas(corridas.SIN_PERMISO)) == (
        "Esta copia no deja a la web leer sus corridas."
    )


def test_a_dos_dias_la_linea_no_dice_nada_de_atraso():
    assert ATRASO_TOLERADO == 2
    estado = UltimaCorrida(INVIERNO, corridas.AL_DIA, date(2026, 11, 13), LEIDA)
    assert linea(estado).endswith("Datos al día hasta el 2026-11-13.")


def test_a_tres_dias_la_linea_dice_que_van_atrasados():
    leida = datetime(2026, 11, 16, 10, 0, tzinfo=UTC)
    estado = UltimaCorrida(INVIERNO, corridas.AL_DIA, date(2026, 11, 13), leida)
    assert linea(estado).endswith(
        "Datos al día hasta el 2026-11-13, hace 3 días: "
        "más atrasados de lo que deja la corrida diaria.")


def test_el_atraso_se_cuenta_en_el_dia_de_madrid_no_en_el_de_utc():
    # 23:30 UTC de invierno ya es el día siguiente en Madrid: un día más de atraso.
    leida = datetime(2026, 11, 15, 23, 30, tzinfo=UTC)
    estado = UltimaCorrida(INVIERNO, corridas.AL_DIA, date(2026, 11, 13), leida)
    assert "hace 3 días" in linea(estado)


def test_sin_ninguna_al_dia_el_atraso_no_cambia_la_frase():
    leida = datetime(2027, 1, 1, 10, 0, tzinfo=UTC)
    estado = UltimaCorrida(INVIERNO, corridas.FALLIDA, None, leida)
    assert linea(estado).endswith("Ninguna corrida ha quedado al día todavía.")
