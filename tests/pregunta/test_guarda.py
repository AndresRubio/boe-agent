"""La comprobación previa (diseño §5.1, 4): una cortesía, no la guarda."""

import pytest

from boe_agent.pregunta.guarda import FUNCIONES_VETADAS, Rechazo, comprobar


@pytest.mark.parametrize("entrada, salida", (
    ("SELECT 1", "SELECT 1"),
    ("select 1;", "select 1"),
    ("  -- comentario\nSELECT 1 ;  ", "SELECT 1"),
    ("/* uno */ /* dos */ WITH x AS (SELECT 1) SELECT * FROM x",
     "WITH x AS (SELECT 1) SELECT * FROM x"),
    ("(SELECT 1) UNION (SELECT 2)", "(SELECT 1) UNION (SELECT 2)"),
))
def test_lo_que_pasa(entrada, salida):
    assert comprobar(entrada) == salida


@pytest.mark.parametrize("entrada, regla", (
    ("", "la consulta está vacía"),
    ("-- sólo un comentario", "la consulta está vacía"),
    ("SELECT 1; SELECT 2", "más de una sentencia"),
    ("SELECT ';'", "más de una sentencia"),          # un `;` en un literal también
    ("DELETE FROM concesion", "no empieza por SELECT, WITH ni ("),
    ("SET statement_timeout = 0", "no empieza por SELECT, WITH ni ("),
    ("selectx 1", "no empieza por SELECT, WITH ni ("),
))
def test_lo_que_se_rechaza(entrada, regla):
    with pytest.raises(Rechazo) as exc:
        comprobar(entrada)
    assert exc.value.regla == regla


def test_una_cte_que_escribe_pasa_aqui_y_la_para_el_rol():
    # Documentado en el diseño: la guarda es el rol (tests/db/test_roles_demo.py).
    assert comprobar("WITH d AS (DELETE FROM contrato RETURNING *) SELECT 1")


#: Cada forma en que el modelo podría nombrar una función: en cualquier caja, entre
#: comillas, con su esquema, dentro de una CTE o de un WHERE, o dentro de una cadena.
FORMAS = (
    "SELECT {n}(1)",
    "SELECT {N}(1)",
    'SELECT "{n}"(1)',
    "SELECT pg_catalog.{n}(1)",
    'SELECT PG_CATALOG."{n}"(1)',
    "SELECT 1 FROM concesion WHERE {n}(1) IS NULL",
    "WITH x AS (SELECT {n}(1)) SELECT * FROM x",
    "SELECT '{n}'",
    "SELECT $a${n}$a$",
)


def test_son_las_29_del_fichero_de_roles_y_las_dos_que_corren_sql_de_una_cadena():
    assert len(FUNCIONES_VETADAS) == len(set(FUNCIONES_VETADAS)) == 31
    assert FUNCIONES_VETADAS[-2:] == ("ts_stat", "ts_rewrite")
    assert all(n == n.lower() for n in FUNCIONES_VETADAS)


@pytest.mark.parametrize("nombre", FUNCIONES_VETADAS)
@pytest.mark.parametrize("forma", FORMAS)
def test_rechaza_cada_funcion_vetada_en_cada_forma(nombre, forma):
    with pytest.raises(Rechazo) as exc:
        comprobar(forma.format(n=nombre, N=nombre.upper()))
    assert exc.value.regla == f"nombra {nombre}, una función que la demo no deja usar"


@pytest.mark.parametrize("entrada", (
    "SELECT U&\"\\0073et_config\"('work_mem', '1GB', true)",
    "SELECT u&'\\0073et_config'",
    "SELECT 1 FROM concesion WHERE nombre = U&'d\\0061t\\+000061'",
    # PostgreSQL lee el U& justo después de una cadena entre dólares.
    "SELECT $a$x$a$U&\"\\0073et_config\"",
))
def test_rechaza_lo_escrito_con_u_ampersand(entrada):
    with pytest.raises(Rechazo) as exc:
        comprobar(entrada)
    assert exc.value.regla == (
        "escribe un nombre o una cadena con U&, que puede deletrear cualquier función")


@pytest.mark.parametrize("entrada", (
    "SELECT mi_set_config_x FROM t",
    "SELECT set_configuracion FROM t",
    "SELECT pg_advisory_lockeo FROM t",
    "SELECT ts_statistic FROM t",
    "SELECT ts_rank(to_tsvector('simple', 'a'), 'a'::tsquery)",
    "SELECT nombre FROM concesion WHERE nombre ILIKE '%cruz roja%'",
    "SELECT 'ESU&' AS a",
))
def test_deja_pasar_nombres_que_solo_contienen_uno_vetado(entrada):
    assert comprobar(entrada) == entrada
