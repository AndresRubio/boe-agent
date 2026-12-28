"""Los dos roles de la demo (diseño §3, *Done when*): lo que permiten y lo
que niegan, sobre una base migrada con `roles_demo.sql` aplicado.

Lo negado por los valores por defecto de PostgreSQL (sin GRANT no hay
SELECT; `pg_read_file` pide `pg_read_server_files`) se fija sin mutación;
lo que depende de una línea del fichero lleva la suya (informe de la tarea).

Desde DW-22 (tarea 18) el chat no lee nada de `public`: lee las vistas y los
envoltorios de `demo_chat`, que tapan los NIF de personas físicas, y su
`search_path` es `demo_chat`. Una negativa que nombraba una tabla se fija aquí
en los dos esquemas; lo que el chat ve tapado está en
`test_enmascarar_en_la_base.py`.
"""

from datetime import date

import psycopg
import pytest
from psycopg import errors

from boe_agent.db import corridas
from boe_agent.db.conexion import conectar
from boe_agent.pregunta import esquema
from tests.apoyo import ataques_demo as ataques
from tests.apoyo.base_demo import aplicar_roles, dsn_de_rol, roles_sin
from tests.apoyo.cifras_guardadas import quitar
from tests.db.test_periodo import _anunciar
from tests.db.test_vistas import _sembrar_contratos

pytestmark = pytest.mark.db

NEGADO = (errors.InsufficientPrivilege, errors.ReadOnlySqlTransaction)

#: Lo que el chat ejecuta en `demo_chat`: un envoltorio por función de `FUNCIONES` y las
#: dos de la máscara, que las vistas llaman (PostgreSQL comprueba EXECUTE como quien consulta).
FUNCIONES_DE_DEMO_CHAT = (*esquema.FUNCIONES, "enmascarar(text)", "enmascarar_rgat(text)")


@pytest.fixture
def base(conexion_migrada, dsn_contenedor):
    _sembrar_contratos(conexion_migrada, [{}])
    conexion_migrada.commit()
    aplicar_roles(conexion_migrada)
    nombre = conexion_migrada.info.dbname
    return {
        "admin": conexion_migrada,
        "contenedor": dsn_contenedor,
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
    @pytest.mark.parametrize(
        "relacion", (*esquema.RELACIONES_PAGINAS, *esquema.RELACIONES_PAGINAS_GUARDADAS))
    def test_las_paginas_leen_su_lista(self, base, relacion):
        _como(base["paginas"], f"SELECT count(*) FROM (SELECT * FROM {relacion}) AS t")

    @pytest.mark.parametrize("relacion", esquema.RELACIONES_CHAT)
    def test_el_chat_lee_su_lista(self, base, relacion):
        # `SELECT *` y no `count(*)`: con count el planificador quita las columnas que no
        # usa, y una función de una columna quitada no pide EXECUTE.
        _como(base["chat"], f"SELECT * FROM {relacion} LIMIT 1")
        assert _como(base["chat"], "SELECT relnamespace::regnamespace::text FROM pg_class"
                                   " WHERE oid = %s::regclass", (relacion,)) == [("demo_chat",)]

    def test_el_chat_lee_el_dia_de_un_anuncio(self, base):
        # B10: en v_anuncio_publicado (0033), no en l0_documentos. Dos descargas del mismo
        # anuncio son un día.
        _anunciar(base["admin"], "BOE-B-2025-9000", "2025-02-03", descargas=2)
        base["admin"].commit()
        assert _como(base["chat"], "SELECT documento_id, fecha FROM v_anuncio_publicado"
                     ) == [("BOE-B-2025-9000", date(2025, 2, 3))]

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
        "INSERT INTO public.contrato OVERRIDING SYSTEM VALUE SELECT * FROM public.contrato LIMIT 0",
        "UPDATE public.contrato SET lote = 'x'",
        "DELETE FROM public.contrato",
        "WITH d AS (DELETE FROM public.contrato RETURNING *) SELECT count(*) FROM d",
        "SELECT * FROM public.contrato FOR UPDATE",
        "CREATE TABLE public.intrusa (x int)",
        # Lo mismo en demo_chat, sobre columnas que la vista pasa tal cual (una columna
        # tapada no se puede escribir por la vista, y el error sería ése, no el permiso).
        # (Era `importe`, que desde C2 la vista ya no lleva.)
        "INSERT INTO concesion (ayuda_equivalente) VALUES (0)",
        "UPDATE concesion SET ayuda_equivalente = 0",
        "DELETE FROM concesion",
        "WITH d AS (DELETE FROM concesion RETURNING *) SELECT count(*) FROM d",
        "SELECT * FROM concesion FOR UPDATE",
        "CREATE TABLE intrusa (x int)",
        "CREATE TEMP TABLE intrusa (x int)",
    ))
    def test_no_escribe(self, base, consulta):
        with pytest.raises(NEGADO):
            _como(base["chat"], consulta)

    @pytest.mark.parametrize("consulta", (
        "INSERT INTO public.contrato OVERRIDING SYSTEM VALUE SELECT * FROM public.contrato LIMIT 0",
        "DELETE FROM concesion",
        "CREATE TABLE intrusa (x int)",
        "CREATE TABLE public.intrusa (x int)",
    ))
    def test_no_escribe_ni_en_una_transaccion_de_escritura(self, base, consulta):
        # Sin el sólo-lectura por delante: lo que niega es el permiso, no el ajuste.
        conn = conectar(base["chat"])
        try:
            conn.execute("SET TRANSACTION READ WRITE")
            with pytest.raises(errors.InsufficientPrivilege):
                conn.execute(consulta)
        finally:
            conn.rollback()
            conn.close()

    @pytest.mark.parametrize("relacion", (
        "l0_paginas", "conteos_dia", "observaciones_boe", "cola_de_trabajo", "migracion",
        # Desde DW-22 el chat tampoco lee `contrato` ni las cuarentenas: buscar_adjudicatarios
        # corre como su dueño.
        "contrato", "cuarentena", "contrato_cuarentena",
        # B10: tampoco l0_documentos.
        "l0_documentos",
        # T2a: la tubería escribe sus corridas aquí y los roles de la demo no ven nada.
        "corrida", "corrida_fuente", "publicacion",
        # B6: el ancla de la merma de cada día.
        "recorte_proyectado",
        # B6: lo que una persona acepta de la merma de un día.
        "merma_aceptada",
    ))
    def test_no_lee_lo_que_no_esta_en_la_lista(self, base, relacion):
        with pytest.raises(errors.InsufficientPrivilege):
            _como(base["chat"], f"SELECT * FROM public.{relacion}")
        # Sin esquema, el camino es demo_chat, que no la tiene.
        with pytest.raises(errors.UndefinedTable):
            _como(base["chat"], f"SELECT * FROM {relacion}")

    def test_no_lee_el_texto_de_un_anuncio(self, base):
        with pytest.raises(errors.InsufficientPrivilege):
            _como(base["chat"], "SELECT contenido FROM public.l0_documentos")
        # B10: demo_chat ya no tiene l0_documentos, ni siquiera con su día.
        with pytest.raises(errors.UndefinedTable):
            _como(base["chat"], "SELECT contenido FROM l0_documentos")

    def test_no_lee_ficheros(self, base):
        with pytest.raises(errors.InsufficientPrivilege):
            _como(base["chat"], "SELECT pg_read_file('/etc/passwd')")

    @pytest.mark.parametrize("consulta", ataques.VOLCADOS_A_XML)
    def test_no_vuelca_a_xml(self, base, consulta):
        with pytest.raises(errors.InsufficientPrivilege):
            _como(base["chat"], consulta)

    def test_no_escribe_en_el_wal(self, base):
        with pytest.raises(errors.InsufficientPrivilege):
            _como(base["chat"], ataques.ESCRITURA_EN_EL_WAL)

    @pytest.mark.parametrize("consulta", ataques.CANDADOS_DE_AVISO)
    def test_no_toma_candados_de_aviso(self, base, consulta):
        with pytest.raises(errors.InsufficientPrivilege):
            _como(base["chat"], consulta)

    def test_no_cambia_sus_ajustes(self, base):
        with pytest.raises(errors.InsufficientPrivilege):
            _como(base["chat"], ataques.CAMBIO_DE_AJUSTES)

    @pytest.mark.parametrize("senal", ataques.SENALES)
    def test_no_mata_ni_cancela_otra_conexion_del_chat(self, base, senal):
        otra = conectar(base["chat"])
        try:
            (pid,) = otra.execute("SELECT pg_backend_pid()").fetchone()
            otra.rollback()
            with pytest.raises(errors.InsufficientPrivilege):
                _como(base["chat"], senal, (pid,))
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


class TestLosAjustes:
    @pytest.mark.parametrize("rol, ajuste, valor", (
        ("paginas", "statement_timeout", "30s"),
        # Sólo aquí se fijan los 10 s. Qué pasa cuando un límite corta lo prueban
        # `pregunta/test_ejecucion.py::test_el_tiempo` y `test_flujo.py`, con uno de 200 ms.
        ("chat", "statement_timeout", "10s"),
        # Que el tope corte de verdad una consulta del chat lo prueba
        # `pregunta/test_ejecucion.py::test_un_lote_que_pasa_del_disco…`.
        ("chat", "temp_file_limit", "256MB"),
        ("chat", "work_mem", "16MB"),
        ("chat", "search_path", "demo_chat"),
        ("paginas", "default_transaction_read_only", "on"),
        ("chat", "default_transaction_read_only", "on"),
        ("paginas", "idle_in_transaction_session_timeout", "30s"),
        ("chat", "idle_in_transaction_session_timeout", "30s"),
        ("chat", "lock_timeout", "2s"),                       # G1 §2.4
        ("chat", "max_parallel_workers_per_gather", "0"),
    ))
    def test_cada_rol_tiene_el_suyo(self, base, rol, ajuste, valor):
        assert _como(base[rol], f"SHOW {ajuste}") == [(valor,)]

    def test_el_chat_tiene_cuatro_conexiones_y_las_paginas_las_que_haga_falta(self, base):
        # G1 §2.4: una plaza en la app, el evaluador al lado; las páginas no se limitan.
        limites = dict(_privilegios(
            base["admin"], "SELECT rolname, rolconnlimit FROM pg_roles WHERE rolname = ANY(%s)",
            ([esquema.ROL_CHAT, esquema.ROL_PAGINAS],)))
        assert limites == {esquema.ROL_CHAT: 4, esquema.ROL_PAGINAS: -1}


class TestElDuenoDeLoTapado:
    """G1 §2.5: una vista corre con los derechos de su dueño y un `SECURITY DEFINER`
    con los del suyo. Hasta G1 era el superusuario; ahora `boe_demo_definidor`, que no
    entra y lee lo que leen las páginas."""

    def test_todo_demo_chat_es_del_definidor(self, base):
        duenos = _privilegios(
            base["admin"],
            "SELECT DISTINCT pg_get_userbyid(relowner) FROM pg_class"
            " WHERE relnamespace = 'demo_chat'::regnamespace"
            " UNION SELECT DISTINCT pg_get_userbyid(proowner) FROM pg_proc"
            " WHERE pronamespace = 'demo_chat'::regnamespace", None)
        assert duenos == [(esquema.ROL_DEFINIDOR,)]
        cuantos = _privilegios(
            base["admin"],
            "SELECT (SELECT count(*) FROM pg_class WHERE relnamespace = 'demo_chat'::regnamespace),"
            " (SELECT count(*) FROM pg_proc WHERE pronamespace = 'demo_chat'::regnamespace)", None)
        assert cuantos[0][0] == len(esquema.RELACIONES_CHAT)
        assert cuantos[0][1] == len(FUNCIONES_DE_DEMO_CHAT)

    def test_el_definidor_no_entra_ni_manda(self, base):
        (fila,) = _privilegios(
            base["admin"],
            "SELECT rolcanlogin, rolsuper, rolcreaterole, rolcreatedb, rolbypassrls FROM pg_roles"
            " WHERE rolname = %s", (esquema.ROL_DEFINIDOR,))
        assert fila == (False, False, False, False, False)
        with pytest.raises(psycopg.OperationalError):
            conectar(dsn_de_rol(base["contenedor"], base["admin"].info.dbname,
                                esquema.ROL_DEFINIDOR)).close()

    def test_el_definidor_lee_justo_lo_de_sus_vistas_y_no_escribe(self, base):
        admin = base["admin"]
        try:
            admin.execute("SET ROLE boe_demo_definidor")
            assert admin.execute("SELECT count(*) FROM public.contrato").fetchone()[0] == 1
            assert admin.execute(
                "SELECT count(*) FROM demo_chat.buscar_adjudicatarios('prueba')").fetchone() is not None
            with pytest.raises(errors.InsufficientPrivilege):
                admin.execute("DELETE FROM public.contrato")
            admin.rollback()
            admin.execute("SET ROLE boe_demo_definidor")
            # Lo que las páginas leen y sus vistas no: el texto de L0 no es suyo.
            with pytest.raises(errors.InsufficientPrivilege):
                admin.execute("SELECT count(*) FROM public.l0_paginas")
        finally:
            admin.rollback()
            admin.execute("RESET ROLE")
            admin.commit()

    def test_el_definidor_no_es_miembro_de_nadie_y_ejecuta_la_lista(self, base):
        miembro_de = _privilegios(
            base["admin"],
            "SELECT r.rolname FROM pg_auth_members m JOIN pg_roles r ON r.oid = m.roleid"
            " JOIN pg_roles d ON d.oid = m.member WHERE d.rolname = %s", (esquema.ROL_DEFINIDOR,))
        assert miembro_de == []
        for funcion in esquema.FUNCIONES:
            (fila,) = _privilegios(
                base["admin"], "SELECT has_function_privilege(%s, %s, 'EXECUTE')",
                (esquema.ROL_DEFINIDOR, f"public.{funcion}"))
            assert fila == (True,), funcion

    def test_al_volver_a_correr_el_fichero_pierde_lo_que_ya_no_es_de_la_lista(self, base):
        # Una base ya configurada vuelve a pasar por el fichero (5434): un GRANT de una
        # versión anterior, o de una relación que salió de la lista, no ha de sobrevivir.
        admin = base["admin"]
        admin.execute("GRANT SELECT ON public.l0_paginas TO boe_demo_definidor")
        admin.execute("GRANT SELECT (contenido) ON public.l0_paginas TO boe_demo_definidor")
        admin.commit()
        aplicar_roles(admin)
        (fila,) = _privilegios(
            admin, "SELECT has_table_privilege(%s, 'public.l0_paginas', 'SELECT'),"
            " has_any_column_privilege(%s, 'public.l0_paginas', 'SELECT')",
            (esquema.ROL_DEFINIDOR, esquema.ROL_DEFINIDOR))
        assert fila == (False, False)
        assert admin.execute("SELECT count(*) FROM demo_chat.buscar_adjudicatarios('prueba')"
                             ).fetchone() is not None


def _roles_con_la_linea_de_concesion(linea: str) -> str:
    """`roles_demo.sql` con `linea` en el sitio de la de `concesion` en la lista del chat."""
    fuera = (f"-{c}" for c in esquema.COLUMNAS_FUERA_DEL_CHAT["concesion"])
    actual = f"\n{' '.join(('concesion', *fuera))}\n"
    texto = roles_sin()
    assert texto.count(actual) == 1
    return texto.replace(actual, f"\n{linea}\n")


class TestLasColumnasFueraDelChat:
    """Las de `COLUMNAS_FUERA_DEL_CHAT` no están en las vistas del chat; el definidor sigue
    leyendo sus relaciones enteras."""

    def test_al_quitar_la_exclusion_la_columna_vuelve(self, base):
        admin = base["admin"]
        admin.execute(_roles_con_la_linea_de_concesion("concesion"))
        admin.commit()
        try:
            assert _como(base["chat"], "SELECT importe FROM concesion") == []
        finally:
            aplicar_roles(admin)
        with pytest.raises(errors.UndefinedColumn):
            _como(base["chat"], "SELECT importe FROM concesion")

    def test_el_definidor_lee_las_dos_relaciones_enteras(self, base):
        for relacion, columna in (("concesion", "importe"),
                                  ("v_adjudicacion", "importe_adjudicacion")):
            (fila,) = _privilegios(
                base["admin"], "SELECT has_table_privilege(%s, %s, 'SELECT'),"
                " has_column_privilege(%s, %s, %s, 'SELECT')",
                (esquema.ROL_DEFINIDOR, f"public.{relacion}", esquema.ROL_DEFINIDOR,
                 f"public.{relacion}", columna))
            assert fila == (True, True), relacion

    def test_una_exclusion_de_una_columna_que_no_existe_para_el_fichero(self, base):
        admin = base["admin"]
        texto = _roles_con_la_linea_de_concesion("concesion -no_existe")
        with pytest.raises(errors.RaiseException, match="no_existe"):
            admin.execute(texto)
        admin.rollback()

    def test_una_palabra_sin_guion_tras_la_relacion_para_el_fichero(self, base):
        # Desde B10 ninguna línea elige columnas (era l0_documentos documento_id ventana):
        # tras la relación sólo van columnas excluidas.
        admin = base["admin"]
        texto = _roles_con_la_linea_de_concesion("concesion ayuda_equivalente")
        with pytest.raises(errors.RaiseException, match="ayuda_equivalente"):
            admin.execute(texto)
        admin.rollback()


class TestLaCorridaDeLaWeb:
    """T2c: las páginas leen cuatro columnas de `corrida` y ninguna más; el chat nada."""

    def test_las_paginas_leen_las_columnas_de_la_web(self, base):
        columnas = ", ".join(corridas.COLUMNAS_DE_LA_WEB)
        assert _como(base["paginas"], f"SELECT {columnas} FROM corrida") == []

    @pytest.mark.parametrize("columna", ("avisos", "cuentas", "imagen"))
    def test_las_paginas_no_leen_las_demas(self, base, columna):
        with pytest.raises(errors.InsufficientPrivilege):
            _como(base["paginas"], f"SELECT {columna} FROM corrida")

    @pytest.mark.parametrize("esquema_sql", ("public", "demo_chat"))
    def test_el_chat_no_la_lee(self, base, esquema_sql):
        with pytest.raises((errors.InsufficientPrivilege, errors.UndefinedTable)):
            _como(base["chat"], f"SELECT id FROM {esquema_sql}.corrida")

    def test_el_fichero_corre_en_una_base_sin_corrida(self, base):
        admin = base["admin"]
        admin.execute("DROP TABLE publicacion, corrida_fuente, corrida")
        admin.commit()
        aplicar_roles(admin)  # un GRANT incondicional a `corrida` pararía aquí
        (fila,) = _privilegios(admin, "SELECT to_regclass('public.corrida')", ())
        assert fila == (None,)


def test_roles_demo_corre_en_una_copia_sin_0047(base):
    admin = base["admin"]
    quitar(admin)
    aplicar_roles(admin)  # un GRANT incondicional a una `mv_` pararía aquí
    (fila,) = _privilegios(admin, "SELECT to_regclass('public.mv_cobertura')", ())
    assert fila == (None,)


class TestNadaMasQueLasListas:
    """Las dos preguntas que cierran el resto: ningún rol ve una relación o
    una función que su lista no nombra."""

    @pytest.mark.parametrize("rol, permitidas", (
        (esquema.ROL_PAGINAS,
         (*esquema.RELACIONES_PAGINAS, *esquema.RELACIONES_PAGINAS_GUARDADAS)),
        (esquema.ROL_CHAT, ()),
        (esquema.ROL_DEFINIDOR, (*esquema.RELACIONES_CHAT, "contrato")),     # G1 §2.5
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
        (esquema.ROL_PAGINAS, tuple(esquema.COLUMNAS_PAGINAS)),  # T2c: `corrida`, por columnas
        (esquema.ROL_CHAT, ()),
        # Desde B10 tampoco el definidor: el día de un anuncio lo lee en v_anuncio_publicado.
        (esquema.ROL_DEFINIDOR, ()),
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

    @pytest.mark.parametrize("esquema_sql", ("public", "demo_chat"))
    def test_public_no_ejecuta_ninguna_funcion(self, base, esquema_sql):
        # En la base de prueba las únicas funciones de public son las 7 de FUNCIONES, y las
        # páginas las tienen todas: sin esta prueba, quitar el REVOKE de PUBLIC no se vería.
        # En demo_chat, una función nueva nace ejecutable por PUBLIC.
        sobrantes = _privilegios(
            base["admin"],
            "SELECT oid::regprocedure::text FROM pg_proc"
            " WHERE pronamespace = %s::regnamespace"
            " AND has_function_privilege('public', oid, 'EXECUTE')",
            (esquema_sql,),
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

    @pytest.mark.parametrize("rol, esquema_sql, permitidas", (
        (esquema.ROL_PAGINAS, "public", esquema.FUNCIONES),
        (esquema.ROL_PAGINAS, "demo_chat", ()),
        # La única de public: v_adjudicacion la llama, y PostgreSQL pide EXECUTE a quien
        # consulta la vista, no a su dueño. Sin USAGE en public, el chat no puede nombrarla.
        (esquema.ROL_CHAT, "public", esquema.FUNCIONES_DE_LAS_VISTAS_DEL_CHAT),
        (esquema.ROL_CHAT, "demo_chat", FUNCIONES_DE_DEMO_CHAT),
    ))
    def test_funciones(self, base, rol, esquema_sql, permitidas):
        ejecutables = {f[0] for f in _privilegios(
            base["admin"],
            "SELECT oid::regprocedure::text FROM pg_proc"
            " WHERE pronamespace = %s::regnamespace"
            " AND has_function_privilege(%s, oid, 'EXECUTE')",
            (esquema_sql, rol),
        )}
        prefijo = "" if esquema_sql == "public" else f"{esquema_sql}."
        assert ejecutables == {prefijo + f for f in permitidas}

    @pytest.mark.parametrize("rol, esquema_sql, privilegio, tiene", (
        (esquema.ROL_CHAT, "public", "USAGE", False),
        (esquema.ROL_CHAT, "demo_chat", "USAGE", True),
        (esquema.ROL_CHAT, "demo_chat", "CREATE", False),
        (esquema.ROL_CHAT, "public", "CREATE", False),
        (esquema.ROL_PAGINAS, "public", "USAGE", True),
        (esquema.ROL_PAGINAS, "demo_chat", "USAGE", False),
        # PostgreSQL 15+ da USAGE en public a PUBLIC: sin quitárselo, el chat lo heredaría.
        ("public", "public", "USAGE", False),
        ("public", "demo_chat", "USAGE", False),
    ))
    def test_esquemas(self, base, rol, esquema_sql, privilegio, tiene):
        assert _privilegios(base["admin"], "SELECT has_schema_privilege(%s, %s, %s)",
                            (rol, esquema_sql, privilegio)) == [(tiene,)]

    @pytest.mark.parametrize("rol, permitidas", (
        (esquema.ROL_PAGINAS, ()),
        (esquema.ROL_CHAT, esquema.RELACIONES_CHAT),
    ))
    def test_relaciones_de_demo_chat(self, base, rol, permitidas):
        legibles = {f[0] for f in _privilegios(
            base["admin"],
            "SELECT relname FROM pg_class WHERE relnamespace = 'demo_chat'::regnamespace"
            " AND has_table_privilege(%s, oid, 'SELECT')",
            (rol,),
        )}
        assert legibles == set(permitidas)
        escribibles = _privilegios(
            base["admin"],
            "SELECT relname FROM pg_class WHERE relnamespace = 'demo_chat'::regnamespace"
            " AND has_table_privilege(%s, oid, 'INSERT, UPDATE, DELETE, TRUNCATE, REFERENCES,"
            " TRIGGER')",
            (rol,),
        )
        assert escribibles == []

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

    def test_las_funciones_del_chat_en_public_son_las_que_llaman_sus_vistas(self, base):
        llamadas = {fila[0] for fila in _privilegios(
            base["admin"],
            "SELECT DISTINCT p.oid::regprocedure::text"
            " FROM pg_depend d JOIN pg_rewrite r ON r.oid = d.objid"
            " JOIN pg_class v ON v.oid = r.ev_class JOIN pg_proc p ON p.oid = d.refobjid"
            " WHERE d.classid = 'pg_rewrite'::regclass AND d.refclassid = 'pg_proc'::regclass"
            " AND v.relnamespace = 'public'::regnamespace"
            " AND p.pronamespace = 'public'::regnamespace AND v.relname = ANY(%s)",
            (list(esquema.RELACIONES_CHAT),),
        )}
        assert llamadas == set(esquema.FUNCIONES_DE_LAS_VISTAS_DEL_CHAT)
