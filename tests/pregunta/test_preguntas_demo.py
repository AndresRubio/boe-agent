"""Las preguntas de evaluación de la demo (diseño §6): su forma, el reparto en
dos tramos y que ninguna sea un ejemplo del prompt, ni por texto ni por
plantilla de SQL."""

from collections import Counter

from boe_agent.pregunta import evaluacion, instrucciones
from boe_agent.pregunta.guarda import comprobar


def test_la_forma():
    preguntas = evaluacion.cargar_preguntas()
    assert 26 <= len(preguntas) <= 34
    assert len({p.id for p in preguntas}) == len(preguntas)
    tramos = Counter(p.tramo for p in preguntas)
    assert set(tramos) == {"desarrollo", "reservado"}
    assert 8 <= tramos["reservado"] <= 12
    assert sum(p.sql_referencia is None for p in preguntas) >= 2
    for p in preguntas:
        if p.sql_referencia is not None:
            comprobar(p.sql_referencia)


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
