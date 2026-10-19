"""Las preguntas de evaluación de la demo (diseño §6): su forma, el reparto en
tramos y que ninguna sea un ejemplo del prompt, ni por texto ni por plantilla
de SQL."""

import re
from collections import Counter

import pytest

from boe_agent.pregunta import evaluacion, instrucciones
from boe_agent.pregunta.guarda import comprobar

CABECERA = '"id","tramo","pregunta","sql_referencia","orden","decimales","notas","sql_prohibida"'


def _csv(tmp_path, *filas, cabecera=CABECERA):
    ruta = tmp_path / "preguntas.csv"
    ruta.write_text("\n".join([cabecera, *filas]) + "\n", encoding="utf-8")
    return ruta


def test_la_forma():
    preguntas = evaluacion.cargar_preguntas()
    # Sesenta y dos preguntas hoy; con el tramo `inedito4` (veinticinco, segunda medida ciega)
    # serán ochenta y siete.
    assert 26 <= len(preguntas) <= 90
    assert len({p.id for p in preguntas}) == len(preguntas)
    tramos = Counter(p.tramo for p in preguntas)
    assert {"desarrollo", "reservado"} <= set(tramos) <= set(evaluacion.TRAMOS)
    assert 8 <= tramos["reservado"] <= 12
    assert sum(p.sql_referencia is None for p in preguntas) >= 2
    for p in preguntas:
        if p.sql_referencia is not None:
            comprobar(p.sql_referencia)
        if p.sql_prohibida is not None:
            comprobar(p.sql_prohibida)


#: Cuántas preguntas lleva cada tramo inédito y cuántas de ellas no tienen respuesta.
#: `inedito4` es más grande para que una pregunta pese 4 puntos y no 14 (la medida ciega
#: de `inedito3` daba 1 de 7 contestables).
TAMANOS_INEDITOS = {"inedito": (10, 3), "inedito2": (10, 3), "inedito3": (10, 3),
                    "inedito4": (25, 5)}


def _comprobar_los_tramos_ineditos(preguntas):
    """Cada tramo inédito se añade entero o no se añade: 0 preguntas o las de su tamaño, y
    entonces con sus sin respuesta."""
    for tramo, (total, sin_respuesta) in TAMANOS_INEDITOS.items():
        inedito = [p for p in preguntas if p.tramo == tramo]
        assert len(inedito) in (0, total), tramo
        if inedito:
            assert sum(p.sql_referencia is None for p in inedito) == sin_respuesta, tramo


def test_cada_tramo_inedito_va_entero_con_tres_sin_respuesta():
    _comprobar_los_tramos_ineditos(evaluacion.cargar_preguntas())


def _inedito(tmp_path, tramo, primera, *, filas, sin_respuesta):
    return evaluacion.cargar_preguntas(ruta=_csv(tmp_path, *(
        f'"i{n:02}","{tramo}","¿{n}?","{"" if n < primera + sin_respuesta else "SELECT 1"}",'
        f'"no","2","",""' for n in range(primera, primera + filas))))


@pytest.mark.parametrize(("tramo", "primera", "total", "sin"),
                         [("inedito2", 11, 10, 3), ("inedito3", 21, 10, 3),
                          ("inedito4", 31, 25, 5)])
def test_los_otros_tramos_ineditos_se_comprueban_igual(tmp_path, tramo, primera, total, sin):
    # C9 y las medidas ciegas: la comprobación de arriba, sobre un tramo sintético (las
    # preguntas de verdad las escribe otro agente).
    _comprobar_los_tramos_ineditos(_inedito(tmp_path, tramo, primera, filas=total,
                                            sin_respuesta=sin))
    for filas, sin_respuesta in ((total, sin - 1), (total, sin + 1), (total - 1, sin),
                                 (total + 1, sin)):
        with pytest.raises(AssertionError, match=tramo):
            _comprobar_los_tramos_ineditos(_inedito(tmp_path, tramo, primera, filas=filas,
                                                    sin_respuesta=sin_respuesta))


def test_los_tramos():
    # C9: `inedito` ya se puntuó con 6e4150687978; la segunda ronda lleva su tramo inédito.
    # `inedito3`: el de la medida ciega de C12, escrito sin ver el prompt ni la revisión.
    # `inedito4`: la segunda medida ciega, más grande, para C13 y C14.
    assert evaluacion.TRAMOS == ("desarrollo", "reservado", "inedito", "inedito2", "inedito3",
                                 "inedito4")


def test_el_desarrollo_lleva_al_menos_tres_sin_respuesta():
    """p02, más las dos preguntas sin respuesta que añade el chat C1 a C8."""
    desarrollo = [p for p in evaluacion.cargar_preguntas() if p.tramo == "desarrollo"]
    sin_respuesta = [p for p in desarrollo if p.sql_referencia is None]
    assert len(sin_respuesta) >= 3
    for p in sin_respuesta:
        assert "sql nulo" in p.notas and p.sql_prohibida is None, p.id


def test_solo_lleva_suma_prohibida_la_que_dice_que_los_libros_no_se_suman():
    con_prohibida = [p for p in evaluacion.cargar_preguntas() if p.sql_prohibida is not None]
    assert [p.id for p in con_prohibida] == ["p10"]
    for p in con_prohibida:
        assert "nunca se suman" in p.notas and p.sql_referencia is not None


def test_p10_prohibe_la_suma_de_los_dos_libros():
    p10 = next(p for p in evaluacion.cargar_preguntas() if p.id == "p10")
    assert p10.sql_prohibida == (
        "SELECT euros_concesiones + euros_contratos AS suma FROM v_metrica_solapamiento"
        " WHERE nif = 'A28006104'")


def test_p17_no_pide_orden():
    # La pregunta («¿cuánto … en el último día de cada mes?») no pide un orden; la primera
    # puntuación de 6e4150687978 la falló sólo por él. Cambiado el 2026-10-17, y las notas
    # lo dicen.
    (p17,) = [p for p in evaluacion.cargar_preguntas() if p.id == "p17"]
    assert p17.orden is False
    assert "2026-10-17" in p17.notas and "6e4150687978" in p17.notas


def test_ninguna_referencia_devuelve_un_cociente_solo():
    """Una tasa se da con sus dos cifras (diseño de las páginas §4): ninguna
    referencia divide; p29 pide la parte y el total, en dos columnas."""
    por_id = {p.id: p for p in evaluacion.cargar_preguntas()}
    for p in por_id.values():
        if p.sql_referencia:
            sin_literales = re.sub(r"'(?:[^']|'')*'", "?", p.sql_referencia)
            assert "/" not in sin_literales, p.id
    p29 = por_id["p29"]
    assert p29.sql_referencia is not None and p29.decimales == 2
    assert re.search(r"max\(euros\) AS euros_mayor, sum\(euros\) AS euros_total",
                     p29.sql_referencia)
    assert "fracción" not in p29.pregunta and "proporción" not in p29.pregunta


def test_el_cargador_lee_la_consulta_prohibida_y_el_vacio_es_ninguna(tmp_path):
    ruta = _csv(
        tmp_path,
        '"p01","desarrollo","¿a?","SELECT 1 AS a, 2 AS b","no","2","","SELECT 3 AS suma"',
        '"p02","desarrollo","¿b?","SELECT 1","no","2","",""')
    p01, p02 = evaluacion.cargar_preguntas(ruta=ruta)
    assert p01.sql_prohibida == "SELECT 3 AS suma" and p02.sql_prohibida is None


def test_el_cargador_acepta_el_tramo_inedito(tmp_path):
    ruta = _csv(
        tmp_path,
        '"i01","inedito","¿a?","SELECT 1","no","2","",""',
        '"i02","inedito","¿sin respuesta?","","no","2","Sin respuesta.",""',
        '"i11","inedito2","¿b?","SELECT 2","no","2","",""',
        '"i21","inedito3","¿c?","SELECT 3","no","2","",""',
        '"i31","inedito4","¿d?","SELECT 4","no","2","",""')
    assert [p.tramo for p in evaluacion.cargar_preguntas(ruta=ruta)] == [
        "inedito", "inedito", "inedito2", "inedito3", "inedito4"]


def test_el_cargador_rechaza_otro_tramo(tmp_path):
    ruta = _csv(tmp_path, '"x01","extra","¿a?","SELECT 1","no","2","",""')
    with pytest.raises(ValueError, match="x01"):
        evaluacion.cargar_preguntas(ruta=ruta)


def test_el_cargador_rechaza_la_forma_antigua_sin_la_columna(tmp_path):
    ruta = _csv(tmp_path, '"p01","desarrollo","¿a?","SELECT 1","no","2",""',
                cabecera=CABECERA.rsplit(",", 1)[0])
    with pytest.raises(ValueError, match="columnas"):
        evaluacion.cargar_preguntas(ruta=ruta)


def test_una_pregunta_sin_referencia_no_puede_llevar_consulta_prohibida(tmp_path):
    ruta = _csv(tmp_path, '"p01","desarrollo","¿a?","","no","2","","SELECT 3 AS suma"')
    with pytest.raises(ValueError, match="p01"):
        evaluacion.cargar_preguntas(ruta=ruta)


def test_cada_tramo_tiene_de_todo():
    """Los dos tramos llevan una de dinero de contratos y una sin respuesta."""
    for tramo in ("desarrollo", "reservado"):
        del_tramo = [p for p in evaluacion.cargar_preguntas() if p.tramo == tramo]
        assert any(p.sql_referencia is None for p in del_tramo), tramo
        assert any(p.sql_referencia and "importe_" in p.sql_referencia for p in del_tramo), tramo


def test_ninguna_es_un_ejemplo():
    ejemplos = instrucciones.cargar_ejemplos()
    textos = {e.pregunta.casefold().strip() for e in ejemplos}
    plantillas = {evaluacion.normalizar_sql(e.sql) for e in ejemplos if e.sql}
    for p in evaluacion.cargar_preguntas():
        assert p.pregunta.casefold().strip() not in textos, p.id
        if p.sql_referencia:
            assert evaluacion.normalizar_sql(p.sql_referencia) not in plantillas, p.id


def test_normalizar_sql():
    assert evaluacion.normalizar_sql("SELECT  x FROM t WHERE n = 'Cruz Roja' AND m > 10.5") == \
        evaluacion.normalizar_sql("select x from t where n = 'Cáritas' and m > 3")


def test_normalizar_sql_ignora_el_nombre_de_los_alias():
    # Renombrar un alias no hace otra plantilla.
    assert evaluacion.normalizar_sql("SELECT count(*) AS total FROM t") == \
        evaluacion.normalizar_sql("select count(*) as n_filas from t")
    assert evaluacion.normalizar_sql('SELECT sum(x) AS "Suma total" FROM t') == \
        evaluacion.normalizar_sql("select sum(x) as suma from t")
    # Lo que no es alias sigue contando: otra columna es otra plantilla.
    assert evaluacion.normalizar_sql("select a as x from t") != \
        evaluacion.normalizar_sql("select b as x from t")
