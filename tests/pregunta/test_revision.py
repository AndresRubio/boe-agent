"""La revisión del SQL del modelo antes de correrlo (C12, diseño 2026-10-18 §3 y §4).

Las consultas de los casos son las que el modelo escribió en la segunda ronda
(`docs/superpowers/specs/2026-10-18-c9-segunda-ronda/`), con su id."""

import pytest

from boe_agent.pregunta import evaluacion, instrucciones, revision
from boe_agent.pregunta.revision import revisar

P12 = ("SELECT count(id) AS concesiones, sum(ayuda_equivalente) AS ayuda_equivalente FROM concesion"
       " WHERE valid_to IS NULL AND nif_beneficiario = 'X' GROUP BY 1")
I10 = ("SELECT count(DISTINCT a.documento_id) AS anuncios_publicados, sum(a.importe_propio) AS"
       " total_dinero_adjudicado FROM v_adjudicacion a JOIN v_anuncio_publicado ap USING"
       " (documento_id) WHERE ap.fecha >= DATE '2025-05-01' AND ap.fecha < DATE '2025-06-01'"
       " GROUP BY 1")
I01 = ("SELECT '2025-02' AS mes, count(DISTINCT id) AS concesiones, sum(ayuda_equivalente) AS"
       " ayuda_equivalente FROM concesion WHERE valid_to IS NULL AND nivel1 = 'COMUNIDAD AUTONOMA'"
       " GROUP BY 1")
P11 = ("WITH anuncios_febrero AS (SELECT documento_id FROM v_anuncio_publicado WHERE fecha >="
       " DATE '2025-02-01' AND fecha < DATE '2025-03-01') SELECT sum(a.importe_lote) FROM"
       " v_adjudicacion a JOIN anuncios_febrero af ON a.documento_id = af.documento_id")
I14 = ("SELECT COUNT(DISTINCT lote) AS lotes_adjudicados, SUM(importe_lote) AS"
       " total_dinero_adjudicado FROM v_adjudicacion WHERE importe_lote > 10000000 GROUP BY lote"
       " ORDER BY total_dinero_adjudicado DESC")
P20 = ("SELECT count(t1.id) AS concesiones, sum(t1.ayuda_equivalente) AS ayuda_equivalente FROM"
       " concesion AS t1 JOIN v_concesion_rollup AS t2 ON t1.id = t2.id WHERE t2.nivel2 ="
       " 'Diputación Provincial de Barcelona' AND t1.valid_to IS NULL")
P28 = ("SELECT count(t1.id) AS concesiones_vigentes, max(t1.ayuda_equivalente) AS"
       " mayor_ayuda_equivalente FROM concesion AS t1 JOIN entidad AS t2 ON t1.nif_beneficiario ="
       " t2.nif WHERE t1.valid_to IS NULL AND t2.nombre_preferido LIKE '%Universidad de Granada%'")
I07 = ("SELECT count(DISTINCT a.documento_id) AS lotes_adjudicados, sum(a.importe_lote) FILTER"
       " (WHERE a.representa_al_lote) AS total_dinero_lotes FROM v_adjudicacion a JOIN"
       " v_anuncio_publicado ap ON a.documento_id = ap.documento_id WHERE a.adjudicatario_raw LIKE"
       " '%ADIF%' GROUP BY 1")


def _limpia(sql):
    r = revisar(sql)
    return (r.sql, r.disparadas, r.problemas) == (sql, (), ())


# --- GROUP BY por posición sobre un agregado --------------------------------------------

@pytest.mark.parametrize("entrada, salida", (
    (P12, P12.removesuffix(" GROUP BY 1")),
    (I10, I10.removesuffix(" GROUP BY 1")),
    ("SELECT count(*) AS n, sum(x) AS s FROM t group by 1, 2", "SELECT count(*) AS n, sum(x) AS s FROM t"),
    ("SELECT count(*) AS n FROM t GROUP BY 1 ORDER BY 1 DESC LIMIT 1",
     "SELECT count(*) AS n FROM t ORDER BY 1 DESC LIMIT 1"),
    ("SELECT round(sum(x) / count(*), 2) AS media FROM t GROUP BY 1 HAVING count(*) > 0",
     "SELECT round(sum(x) / count(*), 2) AS media FROM t HAVING count(*) > 0"),
    ("WITH a AS (SELECT count(*) AS n FROM t GROUP BY 1) SELECT n FROM a",
     "WITH a AS (SELECT count(*) AS n FROM t) SELECT n FROM a"),
))
def test_un_group_by_de_solo_agregados_se_quita(entrada, salida):
    r = revisar(entrada)
    assert (r.sql, r.disparadas, r.problemas) == (salida, (revision.QUITADO,), ())


def test_i07_quita_el_group_by_y_ademas_devuelve_el_nombre():
    r = revisar(I07)
    assert r.sql == I07.removesuffix(" GROUP BY 1")
    assert r.disparadas == (revision.QUITADO, revision.NOMBRE)


@pytest.mark.parametrize("sql", (
    I01,                                                          # el 1 es una constante
    "SELECT d.fecha AS dia, count(*) AS n FROM t d GROUP BY 1 ORDER BY 2 DESC LIMIT 1",  # p06
    "SELECT count(*) AS n FROM t GROUP BY nivel1",                # por nombre, no por posición
    "SELECT (SELECT count(*) FROM t) AS n FROM u GROUP BY 1",    # una subconsulta escalar
    "SELECT count(*) OVER () AS n FROM t GROUP BY 1",            # una ventana: que hable Postgres
    "SELECT count(*) AS n, 'sum()' AS t FROM x GROUP BY 2",       # un literal no es un agregado
    "SELECT count(*) AS n FROM t -- GROUP BY 1\n",               # dentro de un comentario
    "SELECT nivel2, count(*) AS n FROM t GROUP BY 1",
    # Una coma que no separa la lista del SELECT (revisión adversaria de C12): sin contarla,
    # el 3 caería en count(*) y una consulta que Postgres acepta volvería al modelo.
    "SELECT ARRAY[1, 2] AS a, count(*) AS n, nivel1 FROM t GROUP BY 1, 3",
    "SELECT $$a, b$$ AS a, count(*) AS n, nivel1 FROM t GROUP BY 1, 3",
    "SELECT E'a\\', b' AS a, count(*) AS n, nivel1 FROM t GROUP BY 1, 3",
))
def test_lo_que_el_group_by_deja_pasar(sql):
    assert _limpia(sql)


@pytest.mark.parametrize("sql, numero", (
    ("SELECT nivel2, count(*) AS n FROM t GROUP BY 1, 2", 2),
    ("SELECT sum(x) AS s FROM t GROUP BY 1, nivel2", 1),         # no todo es por posición
))
def test_un_group_by_sobre_un_agregado_que_no_se_puede_quitar_se_devuelve(sql, numero):
    r = revisar(sql)
    assert (r.sql, r.disparadas) == (sql, (revision.AGRUPA_AGREGADO,))
    (problema,) = r.problemas
    assert f"GROUP BY {numero}" in problema and "agregado" in problema


# --- sum(importe_lote) sin representa_al_lote --------------------------------------------

@pytest.mark.parametrize("sql", (
    P11, I14,
    "SELECT sum(importe_lote) FROM v_adjudicacion WHERE lote_sin_clave = FALSE",   # p21
    "SELECT sum(DISTINCT a.importe_lote) AS s FROM v_adjudicacion a",
))
def test_una_suma_de_lotes_sin_el_filtro_se_devuelve(sql):
    r = revisar(sql)
    assert (r.sql, r.disparadas) == (sql, (revision.LOTE,))
    (problema,) = r.problemas
    assert "representa_al_lote" in problema and instrucciones.SUMA_DE_LOTES in problema


@pytest.mark.parametrize("sql", (
    "SELECT sum(importe_lote) FILTER (WHERE representa_al_lote) AS euros FROM v_adjudicacion",
    "SELECT sum(importe_lote) AS euros FROM v_adjudicacion WHERE representa_al_lote",
    "SELECT sum(importe_propio) AS euros FROM v_adjudicacion",
    "SELECT 'sum(importe_lote)' AS texto",
))
def test_lo_que_la_suma_de_lotes_deja_pasar(sql):
    assert _limpia(sql)


# --- Un nombre comparado tal cual ------------------------------------------------------

@pytest.mark.parametrize("sql, columna, forma", (
    (P20, "nivel2", "convocante"),
    (P28, "nombre_preferido", "beneficiario"),
    ("SELECT 1 FROM v_adjudicacion a WHERE a.adjudicatario_raw LIKE '%Indra Sistemas, S.A.%'",
     "adjudicatario_raw", "adjudicatario"),                                       # i19
    ("SELECT 1 FROM v_concesion_rollup WHERE beneficiario_raw = 'CRUZ ROJA'",
     "beneficiario_raw", "beneficiario"),
    ("SELECT 1 FROM entidad_nombre WHERE nombre_raw like '%once%'", "nombre_raw", "beneficiario"),
    ("SELECT 1 FROM convocante WHERE nivel3='AYUNTAMIENTO DE VIGO'", "nivel3", "convocante"),
    ("SELECT 1 FROM convocante_grafia WHERE nivel2_raw = 'x'", "nivel2_raw", "convocante"),
    ("SELECT 1 FROM v_adjudicacion WHERE organo_raw LIKE '%Defensa%'", "organo_raw", "organo"),
    ("SELECT 1 FROM organo_grafia WHERE departamento_raw = 'x'", "departamento_raw", "organo"),
    ("SELECT 1 FROM entidad WHERE lower(nombre_preferido) LIKE '%granada%'",
     "nombre_preferido", "beneficiario"),
    # Tras una cadena E'…' con una comilla escapada, lo que sigue vuelve a ser SQL.
    ("SELECT 1 FROM concesion WHERE descripcion ILIKE E'%d\\'hebron%' AND nivel2 = 'x'",
     "nivel2", "convocante"),
))
def test_un_nombre_comparado_tal_cual_se_devuelve(sql, columna, forma):
    r = revisar(sql)
    assert (r.sql, r.disparadas) == (sql, (revision.NOMBRE,))
    (problema,) = r.problemas
    assert columna in problema and instrucciones.COMO_SE_BUSCA[forma] in problema


def test_dos_nombres_de_la_misma_columna_dan_un_solo_problema():
    r = revisar("SELECT 1 FROM entidad WHERE nombre_preferido LIKE '%a%' OR nombre_preferido = 'b'")
    assert len(r.problemas) == 1


@pytest.mark.parametrize("forma", ("beneficiario", "convocante", "organo"))  # las de más de una
def test_las_columnas_de_una_misma_forma_dan_un_solo_problema(forma):
    # Revisión adversaria de C12: nivel2 y nivel3 juntas repetían la forma del convocante, y con
    # la suma de lotes el mensaje pasaba de LARGO_MAXIMO_ERROR y el reintento lo cortaba.
    columnas = [c for c, f in revision.COLUMNAS_DE_NOMBRE.items() if f == forma]
    donde = " AND ".join(f"{c} {'LIKE' if i % 2 else '='} 'x'" for i, c in enumerate(columnas))
    r = revisar(f"SELECT sum(importe_lote) FROM t WHERE {donde}")
    assert r.disparadas == (revision.LOTE, revision.NOMBRE)
    (lote, nombre) = r.problemas
    assert all(c in nombre for c in columnas)
    assert nombre.count(instrucciones.COMO_SE_BUSCA[forma]) == 1
    assert len(revision.pista(r)) <= instrucciones.LARGO_MAXIMO_ERROR


@pytest.mark.parametrize("sql", (
    "SELECT 1 FROM v_adjudicacion WHERE " + instrucciones.PREDICADO_ADJUDICATARIO,
    "SELECT sum(importe_propio) FROM v_adjudicacion WHERE adjudicatario_raw ILIKE '%acciona%'",  # p23
    "SELECT 1 FROM concesion WHERE nivel1 = 'ESTADO'",                           # lista cerrada
    "SELECT 1 FROM concesion c JOIN convocante v ON v.nivel2 = c.nivel2",       # una unión
    "SELECT 1 FROM concesion WHERE nivel2 <> 'x' AND nivel3 >= 'y' AND nivel2 != 'z'",
    "SELECT 1 FROM entidad WHERE nombre_preferido NOT LIKE '%x%'",
    "SELECT 'nivel2 = ''a''' AS t",
    "SELECT 1 FROM t WHERE xnivel2 = 'a'",
    "SELECT $$ nivel2 = 'x' $$ AS t",                                            # entre dólares
    "SELECT $q$nivel2 LIKE 'x'$q$ AS t",
    "SELECT E'l\\'hospitalet' AS t, 'nivel2 = ' AS u",                          # E'…' escapada
))
def test_lo_que_el_nombre_deja_pasar(sql):
    assert _limpia(sql)


# --- Los dos libros en una columna -------------------------------------------------------

#: Lo que qwen2.5-coder 3b contestó a p10 el 2026-10-25 (`medicion-desarrollo-2026-10-25.txt`,
#: rama aws-demo): la ayuda de concesiones y el importe de contratos bajo una sola cabecera.
P10_UNION = ("SELECT sum(ayuda_equivalente) AS ayuda_equivalente FROM concesion WHERE"
             " nif_beneficiario = 'A28006104' AND valid_to IS NULL UNION SELECT sum(importe_propio)"
             " AS importe_propio FROM v_adjudicacion WHERE nif_adjudicatario = 'A28006104'")


@pytest.mark.parametrize("sql", (
    P10_UNION,
    P10_UNION.replace(" UNION ", " UNION ALL "),
    P10_UNION.replace(" UNION ", "\nunion\n"),
    # La suma de la unión es la suma de los dos libros en una cifra.
    f"SELECT sum(ayuda_equivalente) AS total FROM ({P10_UNION}) t",
    # Por una CTE, el texto sigue nombrando las dos tablas.
    "WITH g AS (SELECT ayuda_equivalente AS e FROM concesion WHERE valid_to IS NULL),"
    " k AS (SELECT importe_propio AS e FROM v_adjudicacion) SELECT e FROM g UNION ALL SELECT e FROM k",
    # Las dos columnas de la vista que cruza los libros, apiladas en una.
    "SELECT euros_concesiones FROM v_metrica_solapamiento WHERE nif = 'A28006104'"
    " UNION ALL SELECT euros_contratos FROM v_metrica_solapamiento WHERE nif = 'A28006104'",
    "(SELECT sum(ayuda_equivalente) FROM v_concesion_rollup) UNION (SELECT"
    " sum(importe_lote) FILTER (WHERE representa_al_lote) FROM v_adjudicacion)",
))
def test_un_union_de_los_dos_libros_se_devuelve(sql):
    r = revisar(sql)
    assert (r.sql, r.disparadas) == (sql, (revision.LIBROS_EN_UNA_COLUMNA,))
    (problema,) = r.problemas
    assert "UNION" in problema and "CROSS JOIN" in problema
    assert revision.junta_libros(sql)


@pytest.mark.parametrize("sql", (
    # La referencia de p10: cada libro en su columna.
    "SELECT euros_concesiones, euros_contratos FROM v_metrica_solapamiento WHERE nif = 'A28006104'",
    # Un UNION dentro de un solo libro.
    "SELECT sum(ayuda_equivalente) FROM concesion WHERE nivel1 = 'ESTADO' AND valid_to IS NULL"
    " UNION ALL SELECT sum(ayuda_equivalente) FROM v_concesion_rollup WHERE nivel1 = 'LOCAL'",
    "SELECT numerador FROM v_cobertura WHERE libro = 'contratos' AND figura = 'a' AND ventana IS NULL"
    " UNION ALL SELECT numerador FROM v_cobertura WHERE libro = 'contratos' AND figura = 'b'"
    " AND ventana IS NULL",
    # INTERSECT y EXCEPT sólo dan valores de un lado: no apilan un libro sobre otro.
    "SELECT nif_beneficiario FROM concesion INTERSECT SELECT nif_adjudicatario FROM v_adjudicacion",
    "SELECT nif_beneficiario FROM concesion EXCEPT SELECT nif_adjudicatario FROM v_adjudicacion",
    # Los dos libros sin UNION: cada uno en su columna (la forma de i52).
    "SELECT g.e, c.i FROM (SELECT sum(ayuda_equivalente) AS e FROM concesion) g CROSS JOIN"
    " (SELECT sum(importe_propio) AS i FROM v_adjudicacion) c",
    # La palabra en un literal, en un comentario o dentro de otro nombre no es un UNION.
    "SELECT 'union' AS x, ayuda_equivalente FROM concesion, v_adjudicacion",
    "SELECT ayuda_equivalente FROM concesion -- union con v_adjudicacion\n",
    "SELECT reunion_union FROM concesion CROSS JOIN v_adjudicacion",
))
def test_lo_que_los_dos_libros_en_una_columna_deja_pasar(sql):
    assert _limpia(sql)
    assert not revision.junta_libros(sql)


# --- Juntas -------------------------------------------------------------------------------

def test_varios_problemas_caben_juntos_en_el_mensaje_de_reintento():
    # El reintento corta en LARGO_MAXIMO_ERROR: la suma de lotes y un nombre de cada forma
    # tienen que llegar enteros si vienen dos.
    for forma, columna in (("convocante", "nivel2"), ("beneficiario", "nombre_preferido"),
                           ("organo", "organo_raw"), ("adjudicatario", "adjudicatario_raw")):
        r = revisar(f"SELECT sum(importe_lote) FROM t WHERE {columna} = 'x'")
        assert len(r.problemas) == 2
        assert len(revision.pista(r)) <= instrucciones.LARGO_MAXIMO_ERROR, forma
        # Y el UNION de los dos libros con un nombre de cada forma.
        r = revisar(f"{P10_UNION} AND {columna} = 'x'")
        assert len(r.problemas) == 2
        assert len(revision.pista(r)) <= instrucciones.LARGO_MAXIMO_ERROR, forma


def test_ninguna_referencia_ni_ningun_ejemplo_dispara_nada():
    # La revisión pide lo que el prompt pide: una respuesta como las de referencia pasa entera.
    consultas = [p.sql_referencia for p in evaluacion.cargar_preguntas() if p.sql_referencia]
    consultas += [e.sql for e in instrucciones.cargar_ejemplos() if e.sql]
    assert len(consultas) > 40
    assert [sql for sql in consultas if not _limpia(sql)] == []


# --- Un valor fuera de una lista cerrada (diseño 2026-10-25 D4) ---------------------------

#: Las listas tal como `esquema.listas_cerradas` las lee de la copia con enero–junio
#: (2026-10-25): `convocante` guarda `nivel1` en minúsculas.
NIVELES = frozenset({"AUTONOMICA", "ESTADO", "LOCAL", "OTROS"})
PROCEDIMIENTOS = frozenset({"Abierto", "Negociado sin publicidad", "Negociado con publicidad",
                            "Restringido"})
LISTAS = {
    "nivel1": {"concesion": NIVELES, "v_concesion_rollup": NIVELES,
               "convocante": frozenset(v.lower() for v in NIVELES)},
    "procedimiento_raw": {"v_adjudicacion": PROCEDIMIENTOS},
    "procedimientos_raw": {"v_metrica_procedimiento": PROCEDIMIENTOS},
    "tipo_contrato_raw": {"v_adjudicacion": frozenset({
        "Servicios", "Suministros", "Obras", "Mixto - Suministros", "Mixto - Servicios",
        "Mixto - Obras"})},
}

#: Lo que el modelo escribió en las corridas de `27f0f04ff1fd` (i41, i01 y una de inedito4).
I41 = "SELECT count(*) AS convocatorias FROM v_concesion_rollup WHERE nivel1 = 'MINISTERIO'"
I01_LISTA = I01
I48 = ("SELECT count(DISTINCT documento_id) AS n FROM v_adjudicacion WHERE tipo_contrato_raw ="
       " 'Negociado sin publicidad'")


@pytest.mark.parametrize("sql, columna, valor", (
    (I41, "nivel1", "MINISTERIO"),
    (I01_LISTA, "nivel1", "COMUNIDAD AUTONOMA"),
    (I48, "tipo_contrato_raw", "Negociado sin publicidad"),
    ("SELECT 1 FROM v_concesion_rollup r WHERE r.nivel1 = 'Estado'", "nivel1", "Estado"),
    ("SELECT 1 FROM v_adjudicacion WHERE procedimiento_raw IN ('Abierto', 'Directo')",
     "procedimiento_raw", "Directo"),
    ("SELECT 1 FROM v_metrica_procedimiento WHERE procedimientos_raw = 'Menor'",
     "procedimientos_raw", "Menor"),
))
def test_un_valor_que_no_esta_en_la_lista_se_devuelve(sql, columna, valor):
    r = revisar(sql, listas=LISTAS)
    assert (r.sql, r.disparadas) == (sql, (revision.VALOR_FUERA_DE_LISTA,))
    (problema,) = r.problemas
    assert problema.startswith(f"{columna} no vale '{valor}'")
    for relacion, valores in LISTAS[columna].items():
        assert relacion in problema and all(v in problema for v in valores)


def test_el_mensaje_agrupa_las_relaciones_con_los_mismos_valores():
    (problema,) = revisar(I41, listas=LISTAS).problemas
    assert problema == ("nivel1 no vale 'MINISTERIO': en concesion y v_concesion_rollup,"
                        " AUTONOMICA, ESTADO, LOCAL u OTROS; en convocante, autonomica, estado,"
                        " local u otros")


def test_dos_valores_malos_de_una_columna_van_en_un_mensaje():
    sql = "SELECT 1 FROM concesion WHERE nivel1 = 'MINISTERIO' OR nivel1 IN ('AUTONOMA', 'LOCAL')"
    (problema,) = revisar(sql, listas=LISTAS).problemas
    assert problema.startswith("nivel1 no vale 'MINISTERIO' ni 'AUTONOMA':")


def test_una_comilla_doblada_en_el_literal_se_lee_entera():
    (problema,) = revisar("SELECT 1 FROM concesion WHERE nivel1 = 'O''HARA'", listas=LISTAS).problemas
    assert "'O'HARA'" in problema


@pytest.mark.parametrize("sql", (
    I41, I48,                                                   # sin listas no hay comprobación
    "SELECT 1 FROM concesion WHERE nivel1 = 'ESTADO'",
    "SELECT 1 FROM convocante WHERE nivel1 = 'estado'",        # vale en una relación: pasa
    "SELECT 1 FROM v_adjudicacion WHERE tipo_contrato_raw IN ('Obras', 'Mixto - Obras')",
    "SELECT 1 FROM concesion WHERE lower(nivel1) = 'estado'",  # envuelta: que hable Postgres
    "SELECT 1 FROM concesion WHERE nivel1 ILIKE '%estado%'",
    "SELECT 1 FROM concesion WHERE nivel1 <> 'MINISTERIO'",
    "SELECT 1 FROM convocante WHERE nivel1_raw = 'MINISTERIO'",  # otra columna
    "SELECT nivel1, count(*) FROM concesion GROUP BY nivel1",
    "SELECT 1 FROM concesion WHERE 'MINISTERIO' = nivel1",     # el literal a la izquierda no se lee
    "SELECT 1 FROM concesion WHERE descripcion = 'nivel1 = ''MINISTERIO'''",
))
def test_lo_que_la_lista_cerrada_deja_pasar(sql):
    r = revisar(sql, listas=None if sql in (I41, I48) else LISTAS)
    assert (r.sql, r.disparadas, r.problemas) == (sql, (), ())


# --- Un NIF que la pregunta no da (diseño 2026-10-25 D4) ----------------------------------

#: i41 en inedito4: el NIF del tercer ejemplo del prompt, copiado a otra pregunta.
I41_NIF = ("SELECT count(DISTINCT lote) AS lotes_adjudicados FROM v_adjudicacion WHERE"
           " nif_adjudicatario = 'A08435356'")
PREGUNTA_I41 = "¿Cuántos lotes ganó la UTE Lote 2 Norte en febrero?"


def test_un_nif_que_la_pregunta_no_da_se_devuelve():
    r = revisar(I41_NIF, pregunta=PREGUNTA_I41)
    assert (r.sql, r.disparadas) == (I41_NIF, (revision.NIF_NO_PREGUNTADO,))
    (problema,) = r.problemas
    assert problema == ("el SQL usa el NIF A08435356 y la pregunta no lo da: quita ese NIF y"
                        " busca por el nombre que da la pregunta")


def test_dos_nifs_ajenos_van_en_un_mensaje():
    sql = "SELECT 1 FROM entidad WHERE clave = 'nif:A08435356' OR nif = 'Q2866001G'"
    (problema,) = revisar(sql, pregunta="¿y Cruz Roja?").problemas
    assert problema.startswith("el SQL usa los NIF A08435356 y Q2866001G y la pregunta no los da")


@pytest.mark.parametrize("sql, pregunta", (
    (I41_NIF, ""),                                              # sin pregunta no hay comprobación
    (I41_NIF, "¿Cuántos lotes ganó A08435356?"),
    (I41_NIF, "¿Cuántos lotes ganó a08435356?"),
    (I41_NIF, "¿Cuántos lotes ganó el NIF A-08435356?"),
    (I41_NIF.replace("'A08435356'", "'nif:A08435356'"), "¿y A08435356?"),
    (I41_NIF.replace("'A08435356'", "'2025-01-01'"), PREGUNTA_I41),    # no es un NIF
    (I41_NIF.replace("'A08435356'", "'BOE-B-2025-9001'"), PREGUNTA_I41),
    (I41_NIF.replace("'A08435356'", "'%A08435356%'"), "¿y A08435356?"),
    ("SELECT 1 FROM entidad WHERE nombre_preferido ILIKE '%A08435356 S.A.%'", "¿y A08435356 S.A.?"),
))
def test_lo_que_el_nif_deja_pasar(sql, pregunta):
    r = revisar(sql, pregunta=pregunta)
    assert (r.sql, r.disparadas, r.problemas) == (sql, (), ())


def test_las_advertencias_son_los_problemas_menos_el_union():
    r = revisar(f"{P10_UNION} AND nivel1 = 'MINISTERIO'", listas=LISTAS)
    assert r.disparadas == (revision.VALOR_FUERA_DE_LISTA, revision.LIBROS_EN_UNA_COLUMNA)
    assert revision.advertencias(r) == (r.problemas[0],)
    assert revision.advertencias(revisar("SELECT 1")) == ()


def test_una_lista_y_la_suma_de_lotes_caben_juntas_en_el_reintento():
    r = revisar("SELECT sum(importe_lote) FROM v_adjudicacion WHERE tipo_contrato_raw = 'Abierto'",
                listas=LISTAS)
    assert len(r.problemas) == 2
    assert len(revision.pista(r)) <= instrucciones.LARGO_MAXIMO_ERROR


def test_ninguna_referencia_ni_ningun_ejemplo_dispara_las_listas():
    pares = [(p.pregunta, p.sql_referencia) for p in evaluacion.cargar_preguntas() if p.sql_referencia]
    pares += [(e.pregunta, e.sql) for e in instrucciones.cargar_ejemplos() if e.sql]
    assert len(pares) > 40
    assert [sql for pregunta, sql in pares
            if revision.VALOR_FUERA_DE_LISTA in revisar(sql, listas=LISTAS).disparadas] == []


def test_tres_referencias_buscan_por_un_nif_que_su_pregunta_no_da():
    """Las escribió una persona con la base delante: i26 (Indra), i39 (Fundación Diagrama) e
    i41 (la UTE) ponen el NIF que buscaron. El modelo no tiene dónde buscarlo, y un NIF que
    escribe sin que la pregunta lo dé es una cifra suya: justo lo que la comprobación devuelve.
    Ningún ejemplo del prompt lo hace."""
    con_nif = [p.id for p in evaluacion.cargar_preguntas() if p.sql_referencia
               and revision.NIF_NO_PREGUNTADO in revisar(p.sql_referencia, pregunta=p.pregunta).disparadas]
    assert con_nif == ["i26", "i39", "i41"]
    assert [e.sql for e in instrucciones.cargar_ejemplos() if e.sql
            and revisar(e.sql, pregunta=e.pregunta).disparadas] == []


# --- Lo que la revisión adversaria del 2026-10-25 enseñó --------------------------------

def test_una_relacion_sin_filas_no_tiene_lista_y_no_lanza():
    # Una copia con un libro sin cargar: `listas_cerradas` da conjuntos vacíos.
    sin_contratos = {"tipo_contrato_raw": {"v_adjudicacion": frozenset()}}
    assert _limpia_con("SELECT 1 FROM v_adjudicacion WHERE tipo_contrato_raw = 'Obras'", sin_contratos)
    a_medias = {"nivel1": {"concesion": frozenset(), "convocante": frozenset({"estado"})}}
    (problema,) = revisar("SELECT 1 FROM concesion WHERE nivel1 = 'MINISTERIO'", listas=a_medias).problemas
    assert problema == "nivel1 no vale 'MINISTERIO': en convocante, estado"


def _limpia_con(sql, listas):
    r = revisar(sql, listas=listas)
    return (r.sql, r.disparadas, r.problemas) == (sql, (), ())


def test_la_lista_y_el_nif_van_antes_que_el_nombre_y_llegan_enteros():
    # `instrucciones.reintento` corta la pista por el final: con los tres problemas a la vez
    # (los tres medidos), lo que se corta es el mensaje del nombre, el más largo.
    sql = ("SELECT sum(importe_propio) FROM v_adjudicacion WHERE adjudicatario_raw = 'Cruz Roja'"
           " AND nif_adjudicatario = 'A08435356' AND tipo_contrato_raw = 'Abierto'")
    r = revisar(sql, pregunta="¿cuánto ganó Cruz Roja?", listas=LISTAS)
    assert r.disparadas == (revision.VALOR_FUERA_DE_LISTA, revision.NIF_NO_PREGUNTADO, revision.NOMBRE)
    pista = revision.pista(r)
    assert len(pista) > instrucciones.LARGO_MAXIMO_ERROR
    cortada = pista[:instrucciones.LARGO_MAXIMO_ERROR]
    assert r.problemas[0] in cortada and r.problemas[1] in cortada
