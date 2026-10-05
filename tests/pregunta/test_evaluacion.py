"""Comparar el resultado de una respuesta con el de la referencia (diseño §6)."""

from datetime import date, datetime
from decimal import Decimal

from boe_agent.pregunta.evaluacion import Pregunta, coincide, puntuar
from boe_agent.pregunta.flujo import Respuesta

REF = [("A", Decimal("10.004")), ("B", Decimal("2"))]


def test_igual():
    assert coincide(REF, [("A", Decimal("10.00")), ("B", 2)], orden=False, decimales=2)


def test_otro_orden_de_filas_vale_si_no_se_pide_orden():
    assert coincide(REF, list(reversed(REF)), orden=False, decimales=2)
    assert not coincide(REF, list(reversed(REF)), orden=True, decimales=2)


def test_otras_columnas_y_otro_orden_de_columnas():
    candidata = [(Decimal("10"), "A", "extra"), (Decimal("2"), "B", "extra")]
    assert coincide(REF, candidata, orden=True, decimales=2)


def test_falta_una_columna():
    assert not coincide(REF, [("A",), ("B",)], orden=False, decimales=2)


def test_un_numero_distinto():
    assert not coincide(REF, [("A", Decimal("10.02")), ("B", 2)], orden=False, decimales=2)


def test_otra_cuenta_de_filas():
    assert not coincide(REF, REF[:1], orden=False, decimales=2)


def test_fechas():
    assert coincide([(date(2025, 1, 1),)], [(datetime(2025, 1, 1),)], orden=False, decimales=2)


def _p(sql, orden=False):
    return Pregunta("p01", "desarrollo", "¿?", sql, orden, 2, "")


def test_sin_respuesta_acierta_sin_sql():
    assert puntuar(_p(None), Respuesta("¿?", "sin_sql"), lambda s: []).acierto
    assert not puntuar(_p(None), Respuesta("¿?", "filas", sql="SELECT 1"), lambda s: []).acierto


def test_primer_intento():
    leer = {"REF": [(1,)], "C": [(1,)]}.__getitem__
    p = puntuar(_p("REF"), Respuesta("¿?", "filas", sql="C", intento=2), leer)
    assert (p.acierto, p.primer_intento) == (True, False)


def test_un_error_no_acierta():
    assert not puntuar(_p("REF"), Respuesta("¿?", "error", sql="C"), lambda s: [(1,)]).acierto
