"""A9: la etiqueta de la decisión 5 (`ingestion/00-decisions.md`): las cifras
son compromisos, no pagos. Pura.

La frase se escribe aquí entera, y no se lee del módulo, una sola vez: los
comandos y las páginas que la imprimen la toman de la constante, así que
cambiar su redacción es cambiar este test, a propósito."""

from boe_agent.dominio.compromisos import ETIQUETA_COMPROMISOS


def test_la_etiqueta_dice_compromisos_y_no_pagos():
    assert ETIQUETA_COMPROMISOS == (
        "Las cifras son compromisos (concesiones otorgadas, contratos formalizados),"
        " no pagos: lo concedido o adjudicado no es lo que llegó a pagarse."
    )


def test_es_una_sola_linea_sin_caracteres_que_escapar():
    # Una línea: el comando la imprime con un `print` y la página la pinta
    # tal cual, sin que `&`, `<` o comillas cambien al escaparla.
    assert "\n" not in ETIQUETA_COMPROMISOS
    assert not set("&<>\"'") & set(ETIQUETA_COMPROMISOS)
