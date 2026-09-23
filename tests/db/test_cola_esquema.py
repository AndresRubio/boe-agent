"""Esquema de `cola_de_trabajo` (`migraciones/0021_cola_de_trabajo.sql`,
unidad O1, diseño `2026-09-23-unidad-o1-cola-design.md` §2.1 y §4).

Cada CHECK salta con su nombre, la clave primaria rechaza el mismo día
encolado dos veces, y `en_curso ⇔ reclamada_en` se comprueba en las dos
direcciones: un reclamo sin hora y una hora sin reclamo. Con un control
positivo delante -- los cinco estados entran --, porque sin él toda la clase
de rechazos pasaría porque no entra nada. Y con el mismo cierre que
`tests/db/test_observaciones_boe_esquema.py`: la lista de restricciones que
este fichero clasifica se compara contra `pg_constraint`, para que una CHECK
añadida sin clasificar no pase inadvertida.

Los INSERT son crudos, sin pasar por `db/cola.py` (que llega en la tarea 2):
lo que se comprueba aquí es que la BASE rechaza, no que el módulo se acuerde
de comprobar.
"""

from __future__ import annotations

import psycopg
import pytest

from boe_agent.db.migraciones import DIRECTORIO_POR_DEFECTO, aplicar

pytestmark = pytest.mark.db

TABLA = "cola_de_trabajo"

#: Diseño §2.1, en el orden de la tabla: (columna, tipo, admite nulo).
COLUMNAS = [
    ("fuente", "text", "NO"),
    ("ventana", "text", "NO"),
    ("estado", "text", "NO"),
    ("intentos", "integer", "NO"),
    ("ultimo_error", "text", "YES"),
    ("disponible_en", "timestamp with time zone", "NO"),
    ("reclamada_en", "timestamp with time zone", "YES"),
    ("actualizado_en", "timestamp with time zone", "NO"),
]

#: Las seis CHECK del diseño §2.1, cada una con un test abajo que la hace
#: saltar sola.
CHECKS = {
    "cola_de_trabajo_fuente_en_el_conjunto_cerrado",
    "cola_de_trabajo_estado_en_el_conjunto_cerrado",
    "cola_de_trabajo_ventana_es_iso",
    "cola_de_trabajo_intentos_no_negativos",
    "cola_de_trabajo_error_no_vacio",
    "cola_de_trabajo_en_curso_lleva_reclamada_en",
}

#: DO1-4: el conjunto de la spec, ni uno más.
ESTADOS = ("pendiente", "en_curso", "hecho", "fallido", "dead_letter")


@pytest.fixture
def conn(conexion_bd):
    aplicar(conexion_bd, DIRECTORIO_POR_DEFECTO)
    return conexion_bd


def _fila(conn, **cambios):
    """Un INSERT crudo de un día de BDNS pendiente, con `cambios` encima.

    `reclamada_en` va a NULL y `estado` a `pendiente`: la única combinación
    que no puede violar la coherencia de `en_curso`, para que cada test de
    rechazo viole UNA restricción y sea ésa la que se nombre (PostgreSQL
    evalúa las CHECK de una tabla por orden alfabético de nombre).
    """
    fila = {
        "fuente": "bdns",
        "ventana": "2025-01-15",
        "estado": "pendiente",
        "intentos": 0,
        "ultimo_error": None,
        "reclamada_en": None,
    }
    fila.update(cambios)
    with conn.cursor() as cur:
        cur.execute(
            f"INSERT INTO {TABLA}"
            " (fuente, ventana, estado, intentos, ultimo_error, reclamada_en)"
            " VALUES (%(fuente)s, %(ventana)s, %(estado)s, %(intentos)s,"
            " %(ultimo_error)s, %(reclamada_en)s)",
            fila,
        )


class TestLasColumnas:
    def test_son_las_del_diseno_en_su_orden_y_nulabilidad(self, conn):
        with conn.cursor() as cur:
            cur.execute(
                "SELECT column_name, data_type, is_nullable"
                " FROM information_schema.columns WHERE table_name = %s"
                " ORDER BY ordinal_position",
                (TABLA,),
            )
            assert cur.fetchall() == COLUMNAS

    def test_no_hay_ultima_pagina(self, conn):
        # DO1-3: la reanudación se deriva de L0 (`reanudacion_almacenada`);
        # una columna sería una segunda afirmación sobre el mismo hecho.
        # Separado del conjunto cerrado para que el fallo nombre la regla.
        assert "ultima_pagina" not in {c for c, _, _ in COLUMNAS}
        with pytest.raises(psycopg.errors.UndefinedColumn):
            with conn.cursor() as cur:
                cur.execute(f"SELECT ultima_pagina FROM {TABLA}")
        conn.rollback()

    def test_los_defaults_dejan_una_fila_pendiente_y_disponible(self, conn):
        with conn.cursor() as cur:
            cur.execute(
                f"INSERT INTO {TABLA} (fuente, ventana) VALUES ('boe', '2025-01-15')"
                " RETURNING estado, intentos, ultimo_error, reclamada_en,"
                "           disponible_en <= now(), actualizado_en IS NOT NULL"
            )
            assert cur.fetchone() == ("pendiente", 0, None, None, True, True)

    def test_la_clave_primaria_es_fuente_y_ventana(self, conn):
        with conn.cursor() as cur:
            cur.execute(
                "SELECT a.attname FROM pg_index i"
                " JOIN pg_class t ON t.oid = i.indrelid"
                " JOIN unnest(i.indkey) WITH ORDINALITY AS k(attnum, n) ON true"
                " JOIN pg_attribute a ON a.attrelid = t.oid AND a.attnum = k.attnum"
                " WHERE t.relname = %s AND i.indisprimary ORDER BY k.n",
                (TABLA,),
            )
            assert [f[0] for f in cur.fetchall()] == ["fuente", "ventana"]

    def test_el_indice_de_lo_reclamable_es_parcial(self, conn):
        with conn.cursor() as cur:
            cur.execute(
                "SELECT indexdef FROM pg_indexes"
                " WHERE tablename = %s AND indexname = 'cola_de_trabajo_reclamable_idx'",
                (TABLA,),
            )
            (definicion,) = cur.fetchone()
        assert "(fuente, disponible_en)" in definicion
        # Los tres estados que `reclamar` puede devolver; `hecho` y
        # `dead_letter` no engordan el índice.
        for estado in ("pendiente", "fallido", "en_curso"):
            assert f"'{estado}'" in definicion, definicion
        for estado in ("hecho", "dead_letter"):
            assert f"'{estado}'" not in definicion, definicion


class TestLosCincoEstadosEntran:
    """Control positivo: sin él, la clase de rechazos pasaría porque no
    entra nada."""

    @pytest.mark.parametrize("estado", [e for e in ESTADOS if e != "en_curso"])
    def test_un_estado_sin_reclamo_entra(self, conn, estado):
        _fila(conn, estado=estado)

    def test_en_curso_entra_con_su_hora_de_reclamo(self, conn):
        _fila(conn, estado="en_curso", reclamada_en="2026-09-23T10:00:00Z")

    def test_las_dos_fuentes_entran_el_mismo_dia(self, conn):
        _fila(conn, fuente="bdns")
        _fila(conn, fuente="boe")

    def test_un_fallo_entra_con_su_error_y_sus_intentos(self, conn):
        _fila(conn, estado="fallido", intentos=3, ultimo_error="TransportError")


class TestCadaCheckSalta:
    @pytest.mark.parametrize(
        "cambios, restriccion",
        [
            # DO1-2: `bdns_convocatorias` no tiene ingesta; un tercer valor
            # es una migración nueva.
            ({"fuente": "bdns_convocatorias"},
             "cola_de_trabajo_fuente_en_el_conjunto_cerrado"),
            ({"fuente": "BDNS"}, "cola_de_trabajo_fuente_en_el_conjunto_cerrado"),
            # DO1-4: ningún sexto estado.
            ({"estado": "cancelado"}, "cola_de_trabajo_estado_en_el_conjunto_cerrado"),
            ({"estado": "fallo"}, "cola_de_trabajo_estado_en_el_conjunto_cerrado"),
            # La misma etiqueta ISO que el resto de libros de la casa.
            ({"ventana": "15/01/2025"}, "cola_de_trabajo_ventana_es_iso"),
            ({"ventana": "2025-1-15"}, "cola_de_trabajo_ventana_es_iso"),
            ({"ventana": "2025-01"}, "cola_de_trabajo_ventana_es_iso"),
            ({"intentos": -1}, "cola_de_trabajo_intentos_no_negativos"),
            # Un diagnóstico vacío no distingue nada.
            ({"estado": "fallido", "intentos": 1, "ultimo_error": ""},
             "cola_de_trabajo_error_no_vacio"),
        ],
    )
    def test_la_restriccion_nombrada_es_la_que_salta(self, conn, cambios, restriccion):
        with pytest.raises(psycopg.errors.CheckViolation) as exc:
            _fila(conn, **cambios)
        assert exc.value.diag.constraint_name == restriccion


class TestEnCursoSiYSoloSiReclamadaEn:
    """`en_curso ⇔ reclamada_en`, en las dos direcciones (diseño §4)."""

    def test_un_reclamo_sin_hora_se_rechaza(self, conn):
        # Sin hora, el arrendamiento (§2.3) no sabría cuándo caduca: la fila
        # quedaría `en_curso` para siempre.
        with pytest.raises(psycopg.errors.CheckViolation) as exc:
            _fila(conn, estado="en_curso", reclamada_en=None)
        assert exc.value.diag.constraint_name == "cola_de_trabajo_en_curso_lleva_reclamada_en"

    @pytest.mark.parametrize("estado", [e for e in ESTADOS if e != "en_curso"])
    def test_una_hora_sin_reclamo_se_rechaza(self, conn, estado):
        with pytest.raises(psycopg.errors.CheckViolation) as exc:
            _fila(conn, estado=estado, reclamada_en="2026-09-23T10:00:00Z")
        assert exc.value.diag.constraint_name == "cola_de_trabajo_en_curso_lleva_reclamada_en"


class TestElMismoDiaNoSeEncolaDosVeces:
    def test_la_clave_primaria_rechaza_el_duplicado(self, conn):
        _fila(conn)
        with pytest.raises(psycopg.errors.UniqueViolation) as exc:
            _fila(conn, estado="hecho")
        assert exc.value.diag.constraint_name == "cola_de_trabajo_pkey"


class TestLasRestriccionesEstanClasificadas:
    def test_ninguna_check_queda_sin_clasificar(self, conn):
        with conn.cursor() as cur:
            cur.execute(
                "SELECT conname FROM pg_constraint c JOIN pg_class t"
                " ON t.oid = c.conrelid WHERE t.relname = %s AND c.contype = 'c'",
                (TABLA,),
            )
            assert {f[0] for f in cur.fetchall()} == CHECKS
