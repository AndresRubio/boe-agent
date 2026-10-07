"""La comprobación previa (diseño §5.1, 4): una cortesía, no la guarda."""

import pytest

from boe_agent.pregunta.guarda import Rechazo, comprobar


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
