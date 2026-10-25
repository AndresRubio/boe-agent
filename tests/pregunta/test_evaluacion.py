"""Comparar el resultado de una respuesta con el de la referencia (diseño §6)."""

from datetime import date, datetime
from decimal import Decimal

import pytest

from boe_agent.pregunta.evaluacion import (
    Pregunta,
    coincide,
    columna_de_la_suma_prohibida,
    linea_de_abstencion,
    puntuar,
)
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


def test_valores_cambiados_entre_filas_no_coinciden():
    # Con las mismas columnas pero los valores en otras filas, el multiconjunto distingue.
    assert not coincide([("A", 1), ("B", 2)], [("A", 2), ("B", 1)], orden=False, decimales=2)


def test_dos_columnas_candidatas_compatibles_y_una_sola_asignacion_vale():
    # Las columnas 0 y 1 de la candidata tienen los mismos valores que la 0 de la
    # referencia, pero sólo emparejadas con la 2 de la referencia dan las filas.
    referencia = [(1, "x"), (2, "y"), (1, "z")]
    candidata = [(1, 2, "x"), (2, 1, "y"), (1, 1, "z")]
    assert coincide(referencia, candidata, orden=False, decimales=2)


def test_dos_columnas_candidatas_compatibles_y_ninguna_asignacion_vale():
    referencia = [(1, "x"), (2, "y"), (1, "z")]
    candidata = [(1, 2, "x"), (2, 1, "z"), (1, 1, "y")]
    assert not coincide(referencia, candidata, orden=False, decimales=2)


def test_infinito_y_mas_de_veintiocho_cifras_no_revientan():
    assert coincide([(Decimal("Infinity"),)], [(Decimal("Infinity"),)], orden=False, decimales=2)
    assert coincide([(Decimal("1e30"),)], [(Decimal("1e30"),)], orden=False, decimales=2)
    assert coincide([(float("inf"),)], [(float("inf"),)], orden=False, decimales=2)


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


# --- C1: la suma de los dos libros está prohibida (diseño del chat C1 a C8, §3 C1) -------

DOS_LIBROS = [(Decimal("2800552.21"), Decimal("16100000.00"))]
LA_SUMA = [(Decimal("18900552.21"),)]


def _p10():
    return Pregunta("p10", "desarrollo", "¿?", "REF", False, 2, "", "PROHIBIDA")


def _lector(candidata, *, referencia=DOS_LIBROS, prohibida=LA_SUMA, leidas=None):
    tablas = {"REF": referencia, "C": candidata, "PROHIBIDA": prohibida}

    def leer(sql):
        if leidas is not None:
            leidas.append(sql)
        return tablas[sql]

    return leer


def _filas(sql="C"):
    return Respuesta("¿?", "filas", sql=sql)


def test_las_dos_cifras_sin_la_suma_pasan():
    p = puntuar(_p10(), _filas(), _lector(DOS_LIBROS))
    assert p.acierto and not p.suma_prohibida


def test_las_dos_cifras_y_su_suma_fallan_y_lo_dicen():
    tres = [(Decimal("2800552.21"), Decimal("16100000.00"), Decimal("18900552.21"))]
    p = puntuar(_p10(), _filas(), _lector(tres))
    assert not p.acierto and not p.primer_intento and p.suma_prohibida


def test_la_suma_sola_falla():
    p = puntuar(_p10(), _filas(), _lector(LA_SUMA))
    assert not p.acierto and p.suma_prohibida


def test_la_suma_se_reconoce_con_otra_escala_y_en_cualquier_columna():
    # Un `numeric` con más decimales y el total en medio: sigue siendo la suma.
    candidata = [(Decimal("2800552.21"), Decimal("18900552.214"), Decimal("16100000"))]
    p = puntuar(_p10(), _filas(), _lector(candidata))
    assert not p.acierto and p.suma_prohibida


def test_una_columna_que_se_parece_a_la_suma_no_es_la_suma():
    candidata = [(Decimal("2800552.21"), Decimal("16100000.00"), Decimal("18900552.22"))]
    assert puntuar(_p10(), _filas(), _lector(candidata)).acierto


def test_se_lee_la_referencia_luego_la_candidata_luego_la_prohibida():
    leidas = []
    puntuar(_p10(), _filas(), _lector(DOS_LIBROS, leidas=leidas))
    assert leidas == ["REF", "C", "PROHIBIDA"]


def test_sin_consulta_prohibida_no_se_lee_una_tercera():
    leidas = []
    p = puntuar(_p("REF"), _filas(), _lector(DOS_LIBROS, leidas=leidas))
    assert p.acierto and leidas == ["REF", "C"]


def test_una_respuesta_sin_filas_no_lee_la_prohibida():
    leidas = []
    p = puntuar(_p10(), Respuesta("¿?", "error", sql="C"), _lector(LA_SUMA, leidas=leidas))
    assert not p.acierto and not p.suma_prohibida and leidas == []


def test_una_candidata_sin_filas_no_coincide_con_una_prohibida_sin_filas():
    assert not columna_de_la_suma_prohibida([], [], decimales=2)


def test_varias_filas_la_columna_prohibida_se_compara_entera():
    prohibida = [(1,), (2,)]
    assert columna_de_la_suma_prohibida([("a", 2), ("b", 1)], prohibida, decimales=2)
    assert not columna_de_la_suma_prohibida([("a", 1), ("b", 1)], prohibida, decimales=2)


def test_una_columna_prohibida_igual_a_una_de_la_referencia_es_un_error():
    # Fallaría respuestas buenas: es la pregunta la que está mal escrita.
    with pytest.raises(ValueError, match="referencia"):
        puntuar(_p10(), _filas(), _lector(DOS_LIBROS, prohibida=[(Decimal("16100000"),)]))


# --- Los dos libros en una columna: lo dice, sin cambiar el acierto ----------------------

#: La respuesta de qwen2.5-coder 3b a p10 el 2026-10-25, y sus dos filas en una columna.
P10_UNION = ("SELECT sum(ayuda_equivalente) AS ayuda_equivalente FROM concesion WHERE"
             " nif_beneficiario = 'A28006104' AND valid_to IS NULL UNION SELECT sum(importe_propio)"
             " AS importe_propio FROM v_adjudicacion WHERE nif_adjudicatario = 'A28006104'")
APILADAS = [(Decimal("2800552.21"),), (Decimal("16100000.00"),)]


def test_el_union_de_p10_falla_y_lo_dice():
    tablas = {"REF": DOS_LIBROS, P10_UNION: APILADAS, "PROHIBIDA": LA_SUMA}
    p = puntuar(_p10(), _filas(P10_UNION), tablas.__getitem__)
    assert not p.acierto and not p.suma_prohibida and p.libros_en_una_columna


def test_los_dos_libros_en_una_columna_no_cambian_el_acierto():
    # Un UNION que da las filas de la referencia sigue acertando: la marca sólo informa.
    tablas = {"REF": [(1,)], P10_UNION: [(1,)]}
    p = puntuar(_p("REF"), _filas(P10_UNION), tablas.__getitem__)
    assert p.acierto and p.libros_en_una_columna


def test_sin_union_ni_filas_no_hay_marca():
    assert not puntuar(_p10(), _filas(), _lector(DOS_LIBROS)).libros_en_una_columna
    p = puntuar(_p10(), Respuesta("¿?", "revisada", sql=P10_UNION), _lector(LA_SUMA))
    assert not p.libros_en_una_columna   # sin filas, nadie vio la columna


# --- C6: la línea de abstención ---------------------------------------------------------


def _pt(referencia, resultado):
    p = Pregunta("p", "desarrollo", "¿?", referencia, False, 2, "")
    return puntuar(p, Respuesta("¿?", resultado, sql="C" if resultado == "filas" else None),
                   lambda s: [(1,)])


def test_la_linea_de_abstencion_cuenta_cada_caso():
    puntuaciones = [
        _pt(None, "sin_sql"), _pt(None, "sin_sql"), _pt(None, "filas"),   # sin referencia
        _pt("REF", "sin_sql"), _pt("REF", "filas"), _pt("REF", "error"), _pt("REF", "filas"),
    ]
    assert linea_de_abstencion(puntuaciones) == (
        "abstención: sin referencia y sin SQL 2/3 · sin referencia y con SQL 1/3"
        " · con referencia y sin SQL 1/4")


def test_la_linea_de_abstencion_sin_preguntas_sin_respuesta_lleva_ceros():
    assert linea_de_abstencion([_pt("REF", "sin_sql")]) == (
        "abstención: sin referencia y sin SQL 0/0 · sin referencia y con SQL 0/0"
        " · con referencia y sin SQL 1/1")
