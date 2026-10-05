"""Qué libros leyó una respuesta, en tres capas (diseño §5.1, 7)."""

from boe_agent.comandos import metricas
from boe_agent.pregunta import esquema
from boe_agent.pregunta.libros import (
    CONCESIONES, CONTRATOS, LIBRO_DE, libros_leidos, por_columna, por_nombres, por_plan,
)

AMBOS = frozenset({CONCESIONES, CONTRATOS})


def _sin_plan():
    raise AssertionError("no debía hacer falta el plan")


def test_la_columna_libro_manda():
    assert por_columna(("libro", "n"), [("contratos", 1)]) == {CONTRATOS}
    assert por_columna(("libro",), []) is None
    assert por_columna(("n",), [(1,)]) is None


def test_los_nombres():
    assert por_nombres("SELECT * FROM v_adjudicacion") == {CONTRATOS}
    assert por_nombres("select sum(ayuda_equivalente) from concesion") == {CONCESIONES}
    assert por_nombres("SELECT * FROM buscar_entidades('x')") == {CONCESIONES}
    assert por_nombres("SELECT (buscar_adjudicatarios('x')).*") == {CONTRATOS}
    assert por_nombres("SELECT * FROM v_ventanas_barridas") == {CONCESIONES}
    assert por_nombres("SELECT 1") is None


def test_la_cobertura_por_su_filtro():
    assert por_nombres("SELECT * FROM v_cobertura WHERE libro = 'contratos'") == {CONTRATOS}
    assert por_nombres("SELECT * FROM v_cobertura") == AMBOS


def test_el_plan_como_ultimo_recurso():
    plan = [{"Plan": {"Node Type": "Hash Join", "Plans": [
        {"Node Type": "Seq Scan", "Relation Name": "concesion"},
        {"Node Type": "Seq Scan", "Relation Name": "l0_documentos"},
    ]}}]
    assert por_plan(plan) == AMBOS
    assert por_plan([{"Plan": {"Node Type": "Result"}}]) == frozenset()


def test_el_orden_de_las_capas():
    assert libros_leidos(("libro",), [("concesiones",)], "SELECT * FROM v_adjudicacion",
                         _sin_plan) == {CONCESIONES}
    assert libros_leidos(("n",), [(1,)], "SELECT * FROM v_adjudicacion", _sin_plan) == {CONTRATOS}
    assert libros_leidos(("n",), [(1,)], "SELECT 1",
                         lambda: [{"Plan": {"Relation Name": "contrato"}}]) == {CONTRATOS}


def test_toda_relacion_permitida_tiene_libro():
    for relacion in (*esquema.RELACIONES_CHAT, *esquema.SOLO_EL_ROL_CHAT, "l0_documentos"):
        assert relacion in LIBRO_DE or relacion == "v_cobertura", relacion


def test_las_vistas_de_metricas_coinciden_con_las_del_comando():
    for vista, libros in metricas.LIBROS.items():
        assert LIBRO_DE[vista] == frozenset(libros), vista


def test_los_nombres_ignoran_literales():
    # `concesion` en un literal no es la tabla
    assert por_nombres(
        "SELECT * FROM v_adjudicacion WHERE objeto ILIKE '%concesion%'"
    ) == {CONTRATOS}


def test_los_nombres_ignoran_comentarios():
    # ni en un comentario
    assert por_nombres("SELECT 1 -- concesion") is None


def test_cobertura_con_operadores_desiguales():
    # `<>` y `!=` filtran por exclusión: los dos libros
    assert por_nombres(
        "SELECT count(*) FROM v_cobertura "
        "WHERE libro <> 'contratos'"
    ) == AMBOS
    assert por_nombres(
        "SELECT count(*) FROM v_cobertura "
        "WHERE libro != 'contratos'"
    ) == AMBOS


def test_cobertura_con_not():
    # `NOT` en cualquier forma: los dos libros
    assert por_nombres(
        "SELECT * FROM v_cobertura WHERE NOT (libro = 'contratos')"
    ) == AMBOS


def test_cobertura_con_igualdad_sigue_siendo_uno():
    # `=` sigue filtrando a uno
    assert por_nombres(
        "SELECT * FROM v_cobertura WHERE libro = 'contratos'"
    ) == {CONTRATOS}


def test_un_guion_doble_dentro_de_un_literal_no_es_comentario():
    sql = "SELECT * FROM v_adjudicacion WHERE objeto = '--' AND 1 = 1 -- concesion"
    assert por_nombres(sql) == {CONTRATOS}
    assert por_nombres("SELECT '/*', * FROM concesion -- */ v_adjudicacion") == {CONCESIONES}


def test_cobertura_con_el_filtro_comentado_o_citado_lee_los_dos():
    assert por_nombres("SELECT * FROM v_cobertura -- WHERE libro = 'contratos'") == AMBOS
    assert por_nombres(
        "SELECT * FROM v_cobertura WHERE nota = 'libro = ''contratos'''"
    ) == AMBOS


def test_cobertura_con_or_lee_los_dos():
    assert por_nombres(
        "SELECT * FROM v_cobertura WHERE libro = 'contratos' OR figura = 'x'"
    ) == AMBOS
