"""Los dos roles de la demo (diseño §3, *Done when*): lo que permiten y lo
que niegan, sobre una base migrada con `roles_demo.sql` aplicado.

Lo negado por los valores por defecto de PostgreSQL (sin GRANT no hay
SELECT; `pg_read_file` pide `pg_read_server_files`) se fija sin mutación;
lo que depende de una línea del fichero lleva la suya (informe de la tarea).
"""

import psycopg
import pytest
from psycopg import errors

from boe_agent.db.conexion import conectar
from boe_agent.db.migraciones import DIRECTORIO_POR_DEFECTO, aplicar
from boe_agent.pregunta import esquema
from tests.apoyo.base_demo import aplicar_roles, dsn_de_rol
from tests.db.test_vistas import _sembrar_contratos

pytestmark = pytest.mark.db

NEGADO = (errors.InsufficientPrivilege, errors.ReadOnlySqlTransaction)


@pytest.fixture
def base(conexion_bd, dsn_contenedor):
    aplicar(conexion_bd, DIRECTORIO_POR_DEFECTO)
    _sembrar_contratos(conexion_bd, [{}])
    conexion_bd.commit()
    aplicar_roles(conexion_bd)
    nombre = conexion_bd.info.dbname
    return {
        "admin": conexion_bd,
        "paginas": dsn_de_rol(dsn_contenedor, nombre, esquema.ROL_PAGINAS),
        "chat": dsn_de_rol(dsn_contenedor, nombre, esquema.ROL_CHAT),
    }


def _como(dsn: str, consulta: str, parametros=None):
    conn = conectar(dsn)
    try:
        return conn.execute(consulta, parametros).fetchall()
    finally:
        conn.rollback()
        conn.close()


def _privilegios(admin, consulta: str, parametros) -> list:
    return admin.execute(consulta, parametros).fetchall()


class TestLoPermitido:
    @pytest.mark.parametrize("relacion", esquema.RELACIONES_PAGINAS)
    def test_las_paginas_leen_su_lista(self, base, relacion):
        _como(base["paginas"], f"SELECT count(*) FROM (SELECT * FROM {relacion}) AS t")

    @pytest.mark.parametrize("relacion", (*esquema.RELACIONES_CHAT, *esquema.SOLO_EL_ROL_CHAT))
    def test_el_chat_lee_su_lista(self, base, relacion):
        _como(base["chat"], f"SELECT count(*) FROM (SELECT * FROM {relacion}) AS t")

    def test_el_chat_lee_el_dia_de_un_anuncio(self, base):
        _como(base["chat"], "SELECT documento_id, ventana FROM l0_documentos")

    @pytest.mark.parametrize("rol", ("paginas", "chat"))
    def test_el_representante_del_lote_se_calcula(self, base, rol):
        # `representa_al_lote` ordena por clave_adjudicatario(text,text): sin EXECUTE, falla.
        # (v_adjudicacion no tiene columna `clave`: verificación, 2026-10-03.)
        assert _como(base[rol], "SELECT representa_al_lote FROM v_adjudicacion")

    @pytest.mark.parametrize("rol", ("paginas", "chat"))
    def test_toda_la_cobertura_se_calcula(self, base, rol):
        assert _como(base[rol], "SELECT * FROM v_cobertura")

    @pytest.mark.parametrize("rol", ("paginas", "chat"))
    @pytest.mark.parametrize("funcion", [f for f in esquema.FUNCIONES if f.startswith("buscar_")])
    def test_las_busquedas_se_ejecutan(self, base, rol, funcion):
        _como(base[rol], f"SELECT * FROM {funcion.replace('(text)', '')}(%s)", ("prueba",))


class TestLoNegadoAlChat:
    @pytest.mark.parametrize("consulta", (
        # OVERRIDING SYSTEM VALUE: `contrato.version_id` es GENERATED ALWAYS, y sin él el
        # INSERT fallaría por eso (GeneratedAlways) antes de llegar al sólo-lectura.
        "INSERT INTO contrato OVERRIDING SYSTEM VALUE SELECT * FROM contrato LIMIT 0",
        "UPDATE contrato SET lote = 'x'",
        "DELETE FROM contrato",
        "WITH d AS (DELETE FROM contrato RETURNING *) SELECT count(*) FROM d",
        "SELECT * FROM contrato FOR UPDATE",
        "CREATE TABLE intrusa (x int)",
        "CREATE TEMP TABLE intrusa (x int)",
    ))
    def test_no_escribe(self, base, consulta):
        with pytest.raises(NEGADO):
            _como(base["chat"], consulta)

    @pytest.mark.parametrize("relacion", (
        "l0_paginas", "conteos_dia", "observaciones_boe", "cola_de_trabajo", "migracion",
    ))
    def test_no_lee_lo_que_no_esta_en_la_lista(self, base, relacion):
        with pytest.raises(errors.InsufficientPrivilege):
            _como(base["chat"], f"SELECT * FROM {relacion}")

    def test_no_lee_el_texto_de_un_anuncio(self, base):
        with pytest.raises(errors.InsufficientPrivilege):
            _como(base["chat"], "SELECT contenido FROM l0_documentos")

    def test_no_lee_ficheros(self, base):
        with pytest.raises(errors.InsufficientPrivilege):
            _como(base["chat"], "SELECT pg_read_file('/etc/passwd')")

    @pytest.mark.parametrize("consulta", (
        # Vuelca la base entera a XML en memoria: lo que tumbó la copia (2026-10-05).
        "SELECT database_to_xml(true, true, '')",
        # Las demás de la familia `*_to_xml*`, por consulta, por tabla y por esquema.
        "SELECT query_to_xml('SELECT 1', true, true, '')",
        "SELECT table_to_xml('contrato'::regclass, true, true, '')",
        "SELECT schema_to_xml('public', true, true, '')",
        "SELECT database_to_xmlschema(true, true, '')",
    ))
    def test_no_vuelca_a_xml(self, base, consulta):
        with pytest.raises(errors.InsufficientPrivilege):
            _como(base["chat"], consulta)

    def test_no_escribe_en_el_wal(self, base):
        # Un SELECT que emite mensajes lógicos escribe WAL (cerca de 1 GB medido).
        with pytest.raises(errors.InsufficientPrivilege):
            _como(base["chat"], "SELECT pg_logical_emit_message(false, 'x', 'y')")

    @pytest.mark.parametrize("consulta", (
        "SELECT pg_advisory_lock(1)",
        "SELECT pg_try_advisory_lock(1)",
        "SELECT pg_advisory_xact_lock(1)",
    ))
    def test_no_toma_candados_de_aviso(self, base, consulta):
        # Un candado de sesión sobrevive al ROLLBACK y lo comparten las conexiones del
        # mismo rol: PUBLIC los ejecuta por defecto (revisión de la tarea 8, A16).
        with pytest.raises(errors.InsufficientPrivilege):
            _como(base["chat"], consulta)

    def test_no_cambia_sus_ajustes(self, base):
        with pytest.raises(errors.InsufficientPrivilege):
            _como(base["chat"], "SELECT set_config('statement_timeout', '0', false)")

    @pytest.mark.parametrize("funcion", ("pg_terminate_backend", "pg_cancel_backend"))
    def test_no_mata_ni_cancela_otra_conexion_del_chat(self, base, funcion):
        # Sin el REVOKE, un rol sí puede señalar a otro backend del MISMO rol (medido).
        otra = conectar(base["chat"])
        try:
            (pid,) = otra.execute("SELECT pg_backend_pid()").fetchone()
            otra.rollback()
            with pytest.raises(errors.InsufficientPrivilege):
                _como(base["chat"], f"SELECT {funcion}(%s)", (pid,))
        finally:
            otra.close()

    def test_no_mata_las_conexiones_de_las_paginas(self, base):
        paginas = conectar(base["paginas"])
        try:
            (pid,) = paginas.execute("SELECT pg_backend_pid()").fetchone()
            with pytest.raises(errors.InsufficientPrivilege):
                _como(base["chat"], "SELECT pg_terminate_backend(%s)", (pid,))
        finally:
            paginas.close()

    def test_una_consulta_de_mas_de_diez_segundos_se_corta(self, base):
        with pytest.raises(errors.QueryCanceled):
            _como(base["chat"], "SELECT pg_sleep(11)")

    def test_no_llena_el_disco(self, base):
        # 20 millones de enteros ordenados con 16 MB de work_mem: el tmp pasa de 256 MB.
        with pytest.raises(errors.ConfigurationLimitExceeded):
            _como(base["chat"], "SELECT count(*) FROM (SELECT g FROM generate_series(1, 20000000) g"
                                " ORDER BY g DESC) AS s")


class TestLosAjustes:
    @pytest.mark.parametrize("rol, ajuste, valor", (
        ("paginas", "statement_timeout", "30s"),
        ("chat", "statement_timeout", "10s"),
        ("chat", "temp_file_limit", "256MB"),
        ("chat", "work_mem", "16MB"),
        ("paginas", "default_transaction_read_only", "on"),
        ("chat", "default_transaction_read_only", "on"),
        ("paginas", "idle_in_transaction_session_timeout", "30s"),
        ("chat", "idle_in_transaction_session_timeout", "30s"),
    ))
    def test_cada_rol_tiene_el_suyo(self, base, rol, ajuste, valor):
        assert _como(base[rol], f"SHOW {ajuste}") == [(valor,)]


class TestNadaMasQueLasListas:
    """Las dos preguntas que cierran el resto: ningún rol ve una relación o
    una función que su lista no nombra."""

    @pytest.mark.parametrize("rol, permitidas", (
        (esquema.ROL_PAGINAS, esquema.RELACIONES_PAGINAS),
        (esquema.ROL_CHAT, (*esquema.RELACIONES_CHAT, *esquema.SOLO_EL_ROL_CHAT)),
    ))
    def test_relaciones(self, base, rol, permitidas):
        sobrantes = _privilegios(
            base["admin"],
            "SELECT relname FROM pg_class WHERE relnamespace = 'public'::regnamespace"
            " AND relkind IN ('r', 'v', 'm', 'p')"
            " AND has_table_privilege(%s, oid, 'SELECT') AND NOT relname = ANY(%s)",
            (rol, list(permitidas)),
        )
        assert sobrantes == []

    @pytest.mark.parametrize("rol, permitidas", (
        (esquema.ROL_PAGINAS, ()),
        (esquema.ROL_CHAT, ("l0_documentos",)),
    ))
    def test_ningun_permiso_de_columna_fuera_de_la_lista(self, base, rol, permitidas):
        # `has_table_privilege` no ve un GRANT sólo de columnas (medido con l0_documentos).
        sobrantes = _privilegios(
            base["admin"],
            "SELECT relname FROM pg_class WHERE relnamespace = 'public'::regnamespace"
            " AND relkind IN ('r', 'v', 'm', 'p')"
            " AND has_any_column_privilege(%s, oid, 'SELECT')"
            " AND NOT has_table_privilege(%s, oid, 'SELECT') AND NOT relname = ANY(%s)",
            (rol, rol, list(permitidas)),
        )
        assert sobrantes == []

    def test_public_no_ejecuta_ninguna_funcion_de_public(self, base):
        # En la base de prueba las únicas funciones de public son las 7 de FUNCIONES, y los
        # dos roles las tienen todas: sin esta prueba, quitar el REVOKE de PUBLIC no se vería.
        sobrantes = _privilegios(
            base["admin"],
            "SELECT oid::regprocedure::text FROM pg_proc"
            " WHERE pronamespace = 'public'::regnamespace"
            " AND has_function_privilege('public', oid, 'EXECUTE')",
            None,
        )
        assert sobrantes == []

    def test_public_no_ejecuta_las_funciones_de_xml_wal_ni_candados(self, base):
        # Todas las sobrecargas, no sólo las que prueban los tests de arriba: sin el bucle
        # del REVOKE sobre pg_proc, una sobrecarga olvidada se vería aquí.
        patrones = [
            r"%\_to\_xml", r"%\_to\_xmlschema", r"%\_to\_xml\_and\_xmlschema",
            r"pg\_advisory%", r"pg\_try\_advisory%",
        ]
        sobrantes = _privilegios(
            base["admin"],
            "SELECT oid::regprocedure::text FROM pg_proc"
            " WHERE pronamespace = 'pg_catalog'::regnamespace"
            " AND (proname LIKE ANY(%s) OR proname = 'pg_logical_emit_message')"
            " AND has_function_privilege('public', oid, 'EXECUTE')",
            (patrones,),
        )
        assert sobrantes == []

    @pytest.mark.parametrize("privilegio", ("CONNECT", "TEMPORARY"))
    def test_public_no_conecta_ni_crea_temporales(self, base, privilegio):
        assert _privilegios(
            base["admin"],
            "SELECT has_database_privilege('public', current_database(), %s)",
            (privilegio,),
        ) == [(False,)]

    @pytest.mark.parametrize("rol", (esquema.ROL_PAGINAS, esquema.ROL_CHAT))
    def test_funciones(self, base, rol):
        sobrantes = _privilegios(
            base["admin"],
            "SELECT oid::regprocedure::text FROM pg_proc"
            " WHERE pronamespace = 'public'::regnamespace"
            " AND has_function_privilege(%s, oid, 'EXECUTE')"
            " AND NOT oid::regprocedure::text = ANY(%s)",
            (rol, list(esquema.FUNCIONES)),
        )
        assert sobrantes == []

    def test_la_lista_de_funciones_es_la_que_llaman_las_vistas(self, base):
        llamadas = {fila[0] for fila in _privilegios(
            base["admin"],
            "SELECT DISTINCT p.oid::regprocedure::text"
            " FROM pg_depend d JOIN pg_rewrite r ON r.oid = d.objid"
            " JOIN pg_class v ON v.oid = r.ev_class JOIN pg_proc p ON p.oid = d.refobjid"
            " WHERE d.classid = 'pg_rewrite'::regclass AND d.refclassid = 'pg_proc'::regclass"
            " AND p.pronamespace = 'public'::regnamespace AND v.relname = ANY(%s)",
            (list({*esquema.RELACIONES_CHAT, *esquema.RELACIONES_PAGINAS}),),
        )}
        assert llamadas <= set(esquema.FUNCIONES)
        assert "clave_adjudicatario(text,text)" in llamadas
