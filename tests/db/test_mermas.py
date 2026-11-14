"""`db/mermas.py`: el ancla de la merma de un día, `recorte_proyectado` de `0044`
(diseño B6 §2.2, DB6-11). Todas necesitan Docker salvo la guarda de texto del
final, que lee el módulo."""

import re
from datetime import datetime, timezone
from pathlib import Path

import pytest
from psycopg import errors

from boe_agent.db import mermas
from boe_agent.db.mermas import RecorteProyectado

VENTANA = "2026-09-04"
T1 = datetime(2026, 9, 4, 8, tzinfo=timezone.utc)
T2 = datetime(2026, 9, 5, 8, tzinfo=timezone.utc)


@pytest.fixture
def conn(conexion_migrada):
    return conexion_migrada


def _filas(conn) -> int:
    with conn.cursor() as cur:
        cur.execute("SELECT count(*) FROM recorte_proyectado")
        (cuantas,) = cur.fetchone()
    return cuantas


@pytest.mark.db
def test_una_ventana_sin_filas_no_tiene_recorte(conn):
    assert mermas.ultimo_recorte_proyectado(conn, ventana=VENTANA) is None


@pytest.mark.db
def test_devuelve_la_fila_mas_nueva_de_su_ventana(conn):
    mermas.anotar_recorte_proyectado(conn, ventana=VENTANA, recorte=RecorteProyectado(10, T1))
    mermas.anotar_recorte_proyectado(conn, ventana=VENTANA, recorte=RecorteProyectado(1, T2))
    mermas.anotar_recorte_proyectado(
        conn, ventana="2026-09-05", recorte=RecorteProyectado(7, T2)
    )
    conn.commit()

    assert mermas.ultimo_recorte_proyectado(conn, ventana=VENTANA) == RecorteProyectado(1, T2)


@pytest.mark.db
def test_el_mismo_recorte_no_se_anota_dos_veces(conn):
    assert mermas.anotar_recorte_proyectado(
        conn, ventana=VENTANA, recorte=RecorteProyectado(10, T1)
    )
    assert not mermas.anotar_recorte_proyectado(
        conn, ventana=VENTANA, recorte=RecorteProyectado(10, T1)
    )
    conn.commit()

    assert _filas(conn) == 1


@pytest.mark.db
def test_el_mismo_total_en_otro_instante_si_se_anota(conn):
    """Un recorrido nuevo con el mismo total es otra observación: el ancla dice
    cuál leyó L1."""
    mermas.anotar_recorte_proyectado(conn, ventana=VENTANA, recorte=RecorteProyectado(10, T1))
    assert mermas.anotar_recorte_proyectado(
        conn, ventana=VENTANA, recorte=RecorteProyectado(10, T2)
    )
    conn.commit()

    assert _filas(conn) == 2


@pytest.mark.db
def test_compara_solo_con_la_fila_mas_nueva(conn):
    """10, 1 y otra vez 10 en el mismo instante que la primera: la fila más
    nueva es la de 1, así que la tercera se anota."""
    mermas.anotar_recorte_proyectado(conn, ventana=VENTANA, recorte=RecorteProyectado(10, T1))
    mermas.anotar_recorte_proyectado(conn, ventana=VENTANA, recorte=RecorteProyectado(1, T2))
    assert mermas.anotar_recorte_proyectado(
        conn, ventana=VENTANA, recorte=RecorteProyectado(10, T1)
    )
    conn.commit()

    assert _filas(conn) == 3


@pytest.mark.db
def test_con_autocommit_se_rechaza(conn):
    conn.commit()
    conn.autocommit = True
    try:
        with pytest.raises(ValueError, match="autocommit"):
            mermas.anotar_recorte_proyectado(
                conn, ventana=VENTANA, recorte=RecorteProyectado(10, T1)
            )
    finally:
        conn.autocommit = False
    assert _filas(conn) == 0


@pytest.mark.db
@pytest.mark.parametrize(
    "columna, valor",
    (("ventana", "04/09/2026"), ("total_elements", -1), ("fuente", ""), ("endpoint", "")),
)
def test_los_check_rechazan_una_fila_imposible(conn, columna, valor):
    filas = {"fuente": "bdns", "endpoint": "x", "ventana": VENTANA, "total_elements": 1}
    filas[columna] = valor
    with pytest.raises(errors.CheckViolation):
        conn.execute(
            "INSERT INTO recorte_proyectado (fuente, endpoint, ventana, total_elements,"
            " observada_en) VALUES (%(fuente)s, %(endpoint)s, %(ventana)s,"
            " %(total_elements)s, now())",
            filas,
        )


@pytest.mark.db
def test_toda_restriccion_e_indice_de_la_tabla_esta_clasificado(conn):
    """El catálogo de Postgres frente a las dos listas del módulo, como hacen
    `concesiones_versionadas` y `conteos`: quien añada una restricción decide de
    qué lado cae."""
    with conn.cursor() as cur:
        cur.execute(
            "SELECT conname FROM pg_constraint WHERE conrelid = to_regclass('recorte_proyectado')"
        )
        restricciones = {fila[0] for fila in cur.fetchall()}
        cur.execute(
            "SELECT c.relname FROM pg_index i JOIN pg_class c ON c.oid = i.indexrelid"
            " WHERE i.indrelid = to_regclass('recorte_proyectado')"
        )
        indices = {fila[0] for fila in cur.fetchall()}

    clasificadas = mermas.RESTRICCIONES_DE_ESTE_CODIGO | mermas.INDICES_QUE_NO_RESTRINGEN
    assert restricciones | indices == clasificadas
    assert not (mermas.RESTRICCIONES_DE_ESTE_CODIGO & mermas.INDICES_QUE_NO_RESTRINGEN)


def test_el_modulo_solo_inserta_y_lee():
    """`recorte_proyectado` es de sólo inserciones: el ancla es la fila más nueva,
    y una vieja no se corrige ni se borra. Busca las dos palabras en todo el
    fichero, comentarios incluidos, como `tests/guardas/test_corridas_solo_insertan.py`."""
    texto = Path(mermas.__file__).read_text(encoding="utf-8")
    assert re.findall(r"\b(UPDATE|DELETE)\b", texto, re.IGNORECASE) == []
