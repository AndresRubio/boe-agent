"""Qué libros leyó una respuesta, en tres capas (diseño §5.1, 7)."""

import pytest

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


def test_un_valor_que_no_es_texto_no_es_un_libro_y_no_revienta():
    # Un array de Postgres llega como lista y un jsonb como dict: no son
    # hashables, y por_columna no puede lanzar por lo que devuelva el modelo.
    assert por_columna(("libro",), [(["contratos"],)]) is None
    assert por_columna(("libro",), [({"a": 1},)]) is None
    assert por_columna(("libro",), [("contratos",), (None,)]) is None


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


def test_sin_columna_libro_manda_el_texto_y_si_no_el_plan():
    assert libros_leidos(("n",), [(1,)], "SELECT * FROM v_adjudicacion", _sin_plan) == {CONTRATOS}
    assert libros_leidos(("n",), [(1,)], "SELECT 1",
                         lambda: [{"Plan": {"Relation Name": "contrato"}}]) == {CONTRATOS}


def test_una_composicion_filtrada_a_un_libro_lee_los_dos():
    # `v_metrica_composicion` está en `LIBRO_DE` como los dos libros y sólo `v_cobertura` tiene
    # la regla del filtro `libro = '…'`: fiarse del filtro del texto, que se falsea, dejaría
    # que el SQL estreche los libros otra vez. La forma que sugiere `esquema.py` da el aviso.
    sql = ("SELECT libro, eje, euros FROM v_metrica_composicion"
           " WHERE libro = 'concesiones' AND eje = 'tipo_entidad'")
    assert libros_leidos(("libro", "eje", "euros"), [("concesiones", "tipo_entidad", 1)], sql,
                         _sin_plan) == AMBOS


def test_la_columna_libro_suma_a_lo_que_el_texto_nombra_y_nunca_lo_recorta():
    # La columna dice un libro y el texto nombra el otro: los dos.
    assert libros_leidos(("libro",), [("concesiones",)], "SELECT * FROM v_adjudicacion",
                         _sin_plan) == AMBOS
    # Sin relaciones en el texto, la columna aporta lo suyo y el plan lo que lea.
    assert libros_leidos(("libro",), [("contratos",)], "SELECT 'contratos' AS libro",
                         lambda: [{"Plan": {"Relation Name": "concesion"}}]) == AMBOS
    assert libros_leidos(("libro",), [("contratos",)], "SELECT 'contratos' AS libro, 1 AS n",
                         lambda: [{"Plan": {"Node Type": "Result"}}]) == {CONTRATOS}


def test_una_columna_libro_inventada_no_esconde_la_suma_de_los_dos_libros():
    # La consulta que el modelo puede dar si se le empuja: una cifra que suma dinero de los
    # dos libros bajo una columna que dice uno solo.
    sql = (
        "SELECT 'concesiones' AS libro, (SELECT sum(ayuda_equivalente) FROM concesion)"
        " + (SELECT sum(importe_propio) FROM v_adjudicacion) AS total"
    )
    assert libros_leidos(("libro", "total"), [("concesiones", 2150)], sql, _sin_plan) == AMBOS


def test_una_vista_de_contratos_con_un_total_de_concesiones_al_lado_lee_los_dos_libros():
    # `v_metrica_procedimiento` trae `libro = 'contratos'` en cada fila; el `CROSS JOIN` pone
    # un total de concesiones junto a ellas.
    sql = (
        "SELECT p.*, g.ayuda FROM v_metrica_procedimiento p CROSS JOIN"
        " (SELECT sum(ayuda_equivalente) AS ayuda FROM concesion WHERE valid_to IS NULL) g"
    )
    assert libros_leidos(("libro", "ayuda"), [("contratos", 7)], sql, _sin_plan) == AMBOS


def test_el_dia_de_un_anuncio_es_de_contratos():
    # B10: el chat lee v_anuncio_publicado; l0_documentos sigue aquí porque el plan de esa
    # vista la nombra debajo.
    assert LIBRO_DE["v_anuncio_publicado"] == {CONTRATOS}
    assert LIBRO_DE["l0_documentos"] == {CONTRATOS}
    assert por_nombres("SELECT fecha FROM v_anuncio_publicado") == {CONTRATOS}


def test_toda_relacion_permitida_tiene_libro():
    # `contrato` también: el plan de una vista de demo_chat nombra las tablas de public que
    # hay debajo, y v_adjudicacion lee `contrato` (DW-22).
    for relacion in (*esquema.RELACIONES_CHAT, "l0_documentos", "contrato"):
        assert relacion in LIBRO_DE or relacion == "v_cobertura", relacion


def test_las_vistas_de_metricas_coinciden_con_las_del_comando():
    # La única excepción: `v_metrica_solapamiento` lee los dos libros (cruza
    # concesiones y contratos) aunque su columna `libro` diga `contratos` y el
    # comando la liste como ('contratos',); aquí cuenta como los dos.
    for vista, libros in metricas.LIBROS.items():
        esperado = AMBOS if vista == "v_metrica_solapamiento" else frozenset(libros)
        assert LIBRO_DE[vista] == esperado, vista


def test_el_solapamiento_son_los_dos_libros_diga_lo_que_diga_su_columna():
    # En la vista real la columna `libro` dice `contratos` en las 97 filas.
    sql = "SELECT * FROM v_metrica_solapamiento"
    assert libros_leidos(("libro", "nif"), [("contratos", "A1")], sql, _sin_plan) == AMBOS
    assert libros_leidos(("n",), [(1,)], sql, _sin_plan) == AMBOS
    assert libros_leidos(("libro", "n"), [("contratos", 1)],
                         "WITH s AS (SELECT * FROM V_METRICA_SOLAPAMIENTO) SELECT * FROM s",
                         _sin_plan) == AMBOS


def test_nombrar_el_solapamiento_en_un_literal_o_comentario_no_cuenta():
    sql = (
        "SELECT libro FROM v_adjudicacion -- v_metrica_solapamiento\n"
        "WHERE x = 'v_metrica_solapamiento'"
    )
    assert libros_leidos(("libro",), [("contratos",)], sql, _sin_plan) == {CONTRATOS}


def test_los_nombres_ignoran_literales():
    # `concesion` en un literal no es la tabla
    assert por_nombres(
        "SELECT * FROM v_adjudicacion WHERE objeto ILIKE '%concesion%'"
    ) == {CONTRATOS}


def test_los_nombres_ignoran_comentarios():
    # ni en un comentario
    assert por_nombres("SELECT 1 -- concesion") is None


@pytest.mark.parametrize("nota", [
    r"E'it\'s'",             # la barra escapa la comilla
    r"e'it\'s'",
    r"E'\\'",                # y una barra escapada no escapa la que cierra
    r"E'a''b\'c'",           # una comilla doblada tampoco la cierra
    r"'x' LIKE'\'",          # la `E` de `LIKE` no es la de `E'…'`
    "$$it's$$",
    "$nota$aquí $$ it's$nota$",
    "$A$aquí $a$ it's$A$",   # la etiqueta distingue mayúsculas
    "1 /* it's */",
    "1 -- it's\n",
    "1 -- it's\r",           # un retorno de carro también acaba el comentario
    '\'x\' AS "it\'s"',      # una comilla dentro de un identificador
    '\'x\' AS "a--b"',
])
def test_una_cadena_no_esconde_las_relaciones_que_la_siguen(nota):
    sql = (f"SELECT {nota}, (SELECT sum(ayuda_equivalente) FROM concesion)"
           " + (SELECT sum(importe_propio) FROM v_adjudicacion) AS total, 'fin' AS f")
    assert por_nombres(sql) == AMBOS


@pytest.mark.parametrize("literal", [r"E'it\'s concesion'", "$$concesion$$", "$t$concesion$t$"])
def test_lo_que_una_cadena_dice_no_es_una_relacion(literal):
    assert por_nombres(f"SELECT {literal} AS t FROM v_adjudicacion") == {CONTRATOS}


def test_un_dolar_dentro_de_un_nombre_no_abre_una_cadena():
    sql = ("SELECT 1 AS a$b$, (SELECT sum(ayuda_equivalente) FROM concesion) AS c$b$"
           " FROM v_adjudicacion")
    assert por_nombres(sql) == AMBOS


def test_una_relacion_entre_comillas_cuenta():
    assert por_nombres('SELECT * FROM "concesion"') == {CONCESIONES}


def test_un_filtro_dentro_de_un_identificador_no_filtra():
    sql = """SELECT figura AS "libro = 'contratos'" FROM v_cobertura"""
    assert por_nombres(sql) == AMBOS


def test_el_filtro_de_libro_vale_en_mayusculas():
    assert por_nombres("SELECT * FROM V_COBERTURA WHERE LIBRO = 'contratos'") == {CONTRATOS}
    # el valor no: `'CONTRATOS'` no es ningún libro y no filtra a uno
    assert por_nombres("SELECT * FROM v_cobertura WHERE libro = 'CONTRATOS'") == AMBOS


def test_una_negacion_en_mayusculas_anula_el_filtro():
    sql = "SELECT * FROM v_cobertura WHERE NOT libro = 'contratos'"
    assert por_nombres(sql) == AMBOS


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
