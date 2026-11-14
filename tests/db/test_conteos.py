"""Tests del libro de conteos (`conteos_dia`): las restricciones CHECK que
protegen sus invariantes, y el módulo que las envuelve.

Sigue el patrón de `tests/db/test_paginas_redactadas.py`: donde el criterio es "una guarda
existe", el test comprueba que la guarda *rechaza*, no solo que el camino
feliz pasa, y hay un test de completitud que le pregunta a `pg_constraint`
en vez de mantener una segunda lista a mano.

Ronda de correcciones 1 (revisión: `.superpowers/sdd/unidad-3-conteos/
revision-tarea-1.md`): añade `error_accion`, `ACCION_VACIA`, el CHECK de
coherencia entre `accion` y el par de columnas de error, el CHECK de
formato de `ventana`, arregla `ventanas_no_verificadas_desde` para que un
`fallo` no cuente como verificación, y sustituye tres tests que pasaban
sin comprobar lo que decían comprobar."""

import re
from datetime import datetime, timezone

import psycopg
import pytest

from boe_agent.db import conteos
from boe_agent.db.conteos import (
    ACCION_FALLO,
    ACCION_INGERIDA,
    ACCION_REPAGINADA,
    ACCION_SIN_CAMBIOS,
    ACCION_VACIA,
    ObservacionIncoherente,
    registrar_observacion,
    TotalObservado,
    totales_desde,
    ultima_observacion,
    reparto_del_rango,
    ventanas_no_verificadas_desde,
)
from boe_agent.db.paginas_redactadas import FUENTE_BDNS
from boe_agent.dominio.errores import ErrorIngesta
from boe_agent.fuentes import bdns

ENDPOINT = bdns.ENDPOINT_CONCESIONES


@pytest.fixture
def conn(conexion_migrada):
    """Conexión con las migraciones aplicadas (0001..0006)."""
    return conexion_migrada


def _filas(conn) -> list[dict]:
    with conn.cursor() as cur:
        cur.execute(
            "SELECT fuente, endpoint, ventana, observado_en, total_elements, "
            "error, error_accion, accion FROM conteos_dia "
            "ORDER BY ventana, observado_en, id"
        )
        columnas = [d.name for d in cur.description]
        return [dict(zip(columnas, fila, strict=True)) for fila in cur.fetchall()]


@pytest.mark.db
class TestRegistrarObservacion:
    def test_registra_un_conteo_con_su_accion(self, conn):
        registrar_observacion(
            conn, ventana="2026-09-03", accion=ACCION_INGERIDA, total_elements=291
        )
        conn.commit()

        (fila,) = _filas(conn)
        assert fila["fuente"] == FUENTE_BDNS
        assert fila["endpoint"] == ENDPOINT
        assert fila["ventana"] == "2026-09-03"
        assert fila["total_elements"] == 291
        assert fila["error"] is None
        assert fila["error_accion"] is None
        assert fila["accion"] == ACCION_INGERIDA
        assert fila["observado_en"] is not None

    def test_registra_un_fallo_de_sonda_sin_conteo(self, conn):
        """Criterio 3: una sonda que falla no se convierte en un conteo,
        pero sí deja constancia -- con `error` relleno y `total_elements`
        vacío -- de que se intentó."""
        registrar_observacion(
            conn, ventana="2026-09-03", accion=ACCION_FALLO, error="timeout"
        )
        conn.commit()

        (fila,) = _filas(conn)
        assert fila["total_elements"] is None
        assert fila["error"] == "timeout"
        assert fila["error_accion"] is None
        assert fila["accion"] == ACCION_FALLO

    def test_registra_un_fallo_de_repaginado_conservando_el_conteo_de_la_sonda(
        self, conn
    ):
        """El caso que motivó separar `error` de `error_accion` (revisión,
        hallazgo I2): la sonda funcionó y declaró un número, pero lo que
        el barrido hizo después -- el re-paginado -- se cayó. Ese día es
        justo el que PLAN.md señala como el interesante para la historia
        de conteos ("a day's count moved... eight days after the award
        date"), y con `error_accion` aparte no hay que elegir entre
        guardar el conteo o guardar el diagnóstico."""
        registrar_observacion(
            conn,
            ventana="2026-09-03",
            accion=ACCION_FALLO,
            total_elements=600,
            error_accion="CoberturaIrreconciliable tras un re-paginado",
        )
        conn.commit()

        (fila,) = _filas(conn)
        assert fila["total_elements"] == 600
        assert fila["error"] is None
        assert fila["error_accion"] == "CoberturaIrreconciliable tras un re-paginado"
        assert fila["accion"] == ACCION_FALLO

    def test_registra_un_dia_confirmado_vacio(self, conn):
        """`ACCION_VACIA`: el único sitio de todo el sistema donde un día
        que la fuente declara vacío puede quedar registrado -- ver el
        comentario de `0006_conteos_dia.sql` sobre por qué `l0_paginas` no
        puede representarlo."""
        registrar_observacion(
            conn,
            ventana="2026-09-03",
            accion=ACCION_VACIA,
            error="bdns.VentanaVacia: totalElements=0",
        )
        conn.commit()

        (fila,) = _filas(conn)
        assert fila["total_elements"] is None
        assert fila["error"] == "bdns.VentanaVacia: totalElements=0"
        assert fila["accion"] == ACCION_VACIA

    def test_admite_fuente_y_endpoint_explicitos(self, conn):
        registrar_observacion(
            conn,
            ventana="2026-09-03",
            accion=ACCION_INGERIDA,
            total_elements=1,
            fuente="otra_fuente",
            endpoint="otro/endpoint",
        )
        conn.commit()

        (fila,) = _filas(conn)
        assert fila["fuente"] == "otra_fuente"
        assert fila["endpoint"] == "otro/endpoint"

    def test_conteo_y_error_a_la_vez_se_rechaza(self, conn):
        """`conteos_dia_conteo_xor_error`, ahora inequívocamente sobre la
        SONDA. Sube crudo: quien decide si la sonda tuvo éxito o falló es
        siempre quien llama, nunca la fuente."""
        with pytest.raises(psycopg.errors.CheckViolation) as excinfo:
            registrar_observacion(
                conn,
                ventana="2026-09-03",
                accion=ACCION_FALLO,
                total_elements=5,
                error="algo",
            )
        assert not isinstance(excinfo.value, ErrorIngesta)
        conn.rollback()
        assert _filas(conn) == []

    def test_ni_conteo_ni_error_se_rechaza(self, conn):
        """La otra mitad del xor: una fila que no afirme ni un conteo ni
        un fallo de sonda no describe ninguna sonda real."""
        with pytest.raises(psycopg.errors.CheckViolation) as excinfo:
            registrar_observacion(conn, ventana="2026-09-03", accion=ACCION_SIN_CAMBIOS)
        assert not isinstance(excinfo.value, ErrorIngesta)
        conn.rollback()
        assert _filas(conn) == []

    def test_un_total_elements_cero_se_rechaza_estructuralmente(self, conn):
        """Criterio 4, a través del módulo: un 0 nunca se guarda como
        conteo. Ver `test_la_bd_rechaza_un_cero_sin_pasar_por_el_modulo`
        más abajo, que comprueba lo mismo sin pasar por
        `registrar_observacion` -- éste no distinguiría un CHECK de un
        `if` de Python; aquél sí."""
        with pytest.raises(ObservacionIncoherente):
            registrar_observacion(
                conn, ventana="2026-09-03", accion=ACCION_INGERIDA, total_elements=0
            )
        conn.rollback()
        assert _filas(conn) == []

    def test_un_total_elements_negativo_tambien_se_rechaza(self, conn):
        with pytest.raises(ObservacionIncoherente):
            registrar_observacion(
                conn, ventana="2026-09-03", accion=ACCION_INGERIDA, total_elements=-1
            )
        conn.rollback()

    def test_la_bd_rechaza_un_cero_sin_pasar_por_el_modulo(self, conn):
        """Revisión, hallazgo I1. El criterio 4 dice "a database CHECK,
        not a code path": un test que solo llame a `registrar_observacion`
        no distingue las dos cosas, porque una excepción de Python la
        levanta igual de bien un `if` que un CHECK -- y de hecho lo hacía:
        la mutación que movió la guarda a Python dejaba los 20 tests de
        antes en verde. Un INSERT directo, que rodea el módulo por
        completo, es el único que exige que sea la COLUMNA la que no pueda
        contener un 0, no la función."""
        with pytest.raises(psycopg.errors.CheckViolation):
            conn.execute(
                "INSERT INTO conteos_dia "
                "(fuente, endpoint, ventana, total_elements, accion) "
                "VALUES ('bdns', 'x', '2026-09-03', 0, 'ingerida')"
            )
        conn.rollback()
        assert _filas(conn) == []

    def test_una_accion_fuera_del_conjunto_cerrado_se_rechaza(self, conn):
        """`conteos_dia_accion_valida`. Sube cruda: una `accion` inventada
        es un fallo de quien llama (el barrido), no algo que haya dicho la
        fuente."""
        with pytest.raises(psycopg.errors.CheckViolation) as excinfo:
            registrar_observacion(
                conn, ventana="2026-09-03", accion="bogus", total_elements=5
            )
        assert not isinstance(excinfo.value, ErrorIngesta)
        conn.rollback()
        assert _filas(conn) == []

    def test_accion_valida_acepta_exactamente_ACCIONES(self, conn):
        """Revisión, hallazgo I3. `ACCIONES` y el CHECK de SQL son dos
        listas del mismo conjunto cerrado que podían envejecer por
        separado sin que nada se pusiera rojo -- el docstring del módulo
        promete que no, y nada lo sostenía. Se le pregunta a
        `pg_get_constraintdef` en vez de fiarse de la promesa, igual que
        el test de completitud le pregunta a `pg_constraint`."""
        with conn.cursor() as cur:
            cur.execute(
                "SELECT pg_get_constraintdef(oid) FROM pg_constraint "
                "WHERE conname = 'conteos_dia_accion_valida'"
            )
            (definicion,) = cur.fetchone()
        assert set(re.findall(r"'([^']+)'", definicion)) == set(conteos.ACCIONES)

    def test_dos_observaciones_del_mismo_instante_violan_el_grano(self, conn):
        """`conteos_dia_grano`. No es un CHECK -- es UNIQUE -- así que
        sube cruda por el mismo motivo que en `paginas_redactadas.py`: sería la misma
        sonda escrita dos veces, algo que arreglar, no que informar."""
        instante = datetime(2026, 9, 3, 12, 0, 0, tzinfo=timezone.utc)
        registrar_observacion(
            conn,
            ventana="2026-09-03",
            accion=ACCION_INGERIDA,
            total_elements=1,
            observado_en=instante,
        )
        conn.commit()

        with pytest.raises(psycopg.errors.UniqueViolation) as excinfo:
            registrar_observacion(
                conn,
                ventana="2026-09-03",
                accion=ACCION_REPAGINADA,
                total_elements=2,
                observado_en=instante,
            )
        assert not isinstance(excinfo.value, ErrorIngesta)
        conn.rollback()
        (fila,) = _filas(conn)
        assert fila["total_elements"] == 1

    def test_autocommit_true_se_rechaza(self, conn):
        conn.rollback()
        conn.autocommit = True
        try:
            with pytest.raises(ValueError):
                registrar_observacion(
                    conn,
                    ventana="2026-09-03",
                    accion=ACCION_INGERIDA,
                    total_elements=1,
                )
        finally:
            conn.autocommit = False

    def test_tras_un_rechazo_hace_falta_rollback_antes_de_seguir_escribiendo(
        self, conn
    ):
        """Revisión, hallazgo I4: el contrato de la transacción abortada.
        `registrar_observacion` no hace `rollback()` -- es del llamante --
        así que tras una `ObservacionIncoherente` la conexión queda en
        `InFailedSqlTransaction` hasta que el llamante la deshaga. Sin este
        `rollback()`, ni el conteo (rechazado) ni el fallo que lo describe
        se pueden escribir, y el día con la anomalía se queda sin ninguna
        constancia -- el criterio 5 al revés. Este test fija la secuencia
        correcta como comportamiento, no solo como docstring."""
        with pytest.raises(ObservacionIncoherente):
            registrar_observacion(
                conn, ventana="2026-09-03", accion=ACCION_INGERIDA, total_elements=0
            )

        with pytest.raises(psycopg.errors.InFailedSqlTransaction):
            registrar_observacion(
                conn, ventana="2026-09-03", accion=ACCION_FALLO, error="conteo inválido"
            )
        conn.rollback()

        registrar_observacion(
            conn, ventana="2026-09-03", accion=ACCION_FALLO, error="conteo inválido"
        )
        conn.commit()

        (fila,) = _filas(conn)
        assert fila["accion"] == ACCION_FALLO
        assert fila["error"] == "conteo inválido"

    def test_toda_restriccion_check_de_la_tabla_esta_clasificada(self, conn):
        """El mismo recurso que `test_l0.py`: preguntarle al catálogo de
        Postgres por los CHECK que tiene de verdad `conteos_dia`, en vez de
        comparar dos listas escritas a mano que podrían envejecer juntas."""
        with conn.cursor() as cur:
            cur.execute(
                "SELECT conname FROM pg_constraint "
                "WHERE conrelid = to_regclass('conteos_dia') AND contype = 'c'"
            )
            en_la_tabla = {fila[0] for fila in cur.fetchall()}

        clasificadas = conteos._CHECKS_DE_LA_FUENTE | conteos._CHECKS_DE_ESTE_CODIGO

        assert en_la_tabla, "la tabla debería tener restricciones CHECK"
        assert en_la_tabla == clasificadas, (
            "hay restricciones CHECK sin clasificar (o clasificadas y ya "
            f"inexistentes): {en_la_tabla ^ clasificadas}"
        )
        assert not (conteos._CHECKS_DE_LA_FUENTE & conteos._CHECKS_DE_ESTE_CODIGO)


@pytest.mark.db
class TestAccionCoherente:
    """`conteos_dia_accion_coherente`: cada una de las **cinco acciones**,
    rechazada donde no debe entrar. Dónde sí entra lo prueban los
    `test_registra_*` de `TestRegistrarObservacion`, que escriben esas
    mismas filas y comprueban además qué quedó. Revisión, hallazgo I2: el
    CHECK propuesto en la revisión cubría solo 'fallo'; el coordinador lo
    hizo total sobre las cinco acciones, y esta clase pincha cada una por
    separado para que una futura edición no vuelva a dejar ninguna sin
    cubrir.

    Ojo a cómo está escrito el CHECK, porque el comentario de la
    migración dice "un `CASE` con las cinco ramas" y no lo es (revisión de
    rama, hallazgo m2): son **tres arms** -- `WHEN 'fallo'`, `WHEN
    'vacia'` y un `ELSE` que cubre las tres acciones de éxito a la vez.
    Es total y hoy correcto, pero el `ELSE` es un valor por defecto
    silencioso: una sexta acción futura quedaría clasificada como patrón
    de éxito sin que nada se pusiera rojo. La migración está aplicada y su
    checksum la congela, comentario incluido, así que el aviso vive aquí:
    quien añada una acción tiene que añadirle su arm en una migración
    nueva, no fiarse del `ELSE`."""

    def _constraint_de(self, excinfo) -> str:
        return excinfo.value.diag.constraint_name

    # --- Las tres acciones de éxito (mismo arm del CASE: ELSE) ---

    def test_ingerida_con_error_relleno_se_rechaza(self, conn):
        with pytest.raises(psycopg.errors.CheckViolation) as excinfo:
            registrar_observacion(
                conn,
                ventana="2026-09-03",
                accion=ACCION_INGERIDA,
                error="no debería llevar esto",
            )
        assert self._constraint_de(excinfo) == "conteos_dia_accion_coherente"
        conn.rollback()

    def test_sin_cambios_con_error_relleno_se_rechaza(self, conn):
        """Una fila `accion='sin_cambios'` con `error` relleno era
        aceptada antes de este CHECK (revisión, EJECUTADA en I2): dos
        codificaciones de "esto falló" que podían discrepar."""
        with pytest.raises(psycopg.errors.CheckViolation) as excinfo:
            registrar_observacion(
                conn, ventana="2026-09-03", accion=ACCION_SIN_CAMBIOS, error="algo"
            )
        assert self._constraint_de(excinfo) == "conteos_dia_accion_coherente"
        conn.rollback()

    def test_repaginada_con_error_accion_relleno_se_rechaza(self, conn):
        with pytest.raises(psycopg.errors.CheckViolation) as excinfo:
            registrar_observacion(
                conn,
                ventana="2026-09-03",
                accion=ACCION_REPAGINADA,
                total_elements=10,
                error_accion="no debería llevar esto",
            )
        assert self._constraint_de(excinfo) == "conteos_dia_accion_coherente"
        conn.rollback()

    # --- 'vacia' ---

    def test_vacia_sin_error_se_rechaza(self, conn):
        """`accion='vacia'` sin ningún `error` no dice por qué se declaró
        vacía la ventana -- y, por el xor, no puede llevar `total_elements`
        tampoco: sin `error` no hay ningún dato en la fila."""
        with pytest.raises(psycopg.errors.CheckViolation) as excinfo:
            registrar_observacion(conn, ventana="2026-09-03", accion=ACCION_VACIA)
        assert self._constraint_de(excinfo) == "conteos_dia_accion_coherente"
        conn.rollback()

    def test_vacia_con_error_accion_relleno_se_rechaza(self, conn):
        """Un día vacío confirmado no involucra ningún re-paginado, así
        que no puede llevar un diagnóstico de `error_accion`."""
        with pytest.raises(psycopg.errors.CheckViolation) as excinfo:
            registrar_observacion(
                conn,
                ventana="2026-09-03",
                accion=ACCION_VACIA,
                error="vacío confirmado",
                error_accion="esto no debería estar aquí",
            )
        assert self._constraint_de(excinfo) == "conteos_dia_accion_coherente"
        conn.rollback()

    # --- 'fallo' ---

    def test_fallo_sin_ningun_diagnostico_se_rechaza(self, conn):
        """`accion='fallo'` sin `error` ni `error_accion` no dice qué
        falló -- era exactamente la otra fila contradictoria que la
        revisión demostró aceptada (`accion='fallo', total_elements=99,
        error=NULL`)."""
        with pytest.raises(psycopg.errors.CheckViolation) as excinfo:
            registrar_observacion(
                conn, ventana="2026-09-03", accion=ACCION_FALLO, total_elements=99
            )
        assert self._constraint_de(excinfo) == "conteos_dia_accion_coherente"
        conn.rollback()


@pytest.mark.db
class TestVentanaEsIso:
    """`conteos_dia_ventana_es_iso` (revisión, hallazgo I5)."""

    @pytest.mark.parametrize("ventana", ["no soy una fecha", "01/02/2026", "", "2026-9-3"])
    def test_una_ventana_mal_formada_se_rechaza(self, conn, ventana):
        with pytest.raises(psycopg.errors.CheckViolation) as excinfo:
            registrar_observacion(
                conn, ventana=ventana, accion=ACCION_INGERIDA, total_elements=1
            )
        assert excinfo.value.diag.constraint_name == "conteos_dia_ventana_es_iso"
        assert not isinstance(excinfo.value, ErrorIngesta)
        conn.rollback()


@pytest.mark.db
class TestErroresNoVacios:
    """m7: un `error`/`error_accion` de cadena vacía no distingue nada."""

    def test_error_vacio_se_rechaza(self, conn):
        with pytest.raises(psycopg.errors.CheckViolation) as excinfo:
            registrar_observacion(conn, ventana="2026-09-03", accion=ACCION_FALLO, error="")
        assert excinfo.value.diag.constraint_name == "conteos_dia_error_no_vacio"
        conn.rollback()

    def test_error_accion_vacio_se_rechaza(self, conn):
        with pytest.raises(psycopg.errors.CheckViolation) as excinfo:
            registrar_observacion(
                conn,
                ventana="2026-09-03",
                accion=ACCION_FALLO,
                total_elements=10,
                error_accion="",
            )
        assert excinfo.value.diag.constraint_name == "conteos_dia_error_accion_no_vacio"
        conn.rollback()


@pytest.mark.db
class TestUltimaObservacion:
    def test_ninguna_observacion_devuelve_none(self, conn):
        """Criterio 6: una ventana nunca vista tiene que distinguirse de
        una vista y sin cambios, y `None` es esa distinción."""
        assert ultima_observacion(conn, ventana="2026-09-03") is None

    def test_devuelve_la_mas_reciente(self, conn):
        registrar_observacion(
            conn,
            ventana="2026-09-03",
            accion=ACCION_INGERIDA,
            total_elements=291,
            observado_en=datetime(2026, 9, 3, 8, 0, tzinfo=timezone.utc),
        )
        conn.commit()
        registrar_observacion(
            conn,
            ventana="2026-09-03",
            accion=ACCION_REPAGINADA,
            total_elements=300,
            observado_en=datetime(2026, 9, 3, 20, 0, tzinfo=timezone.utc),
        )
        conn.commit()

        ultima = ultima_observacion(conn, ventana="2026-09-03")
        assert ultima["accion"] == ACCION_REPAGINADA
        assert ultima["total_elements"] == 300

    def test_distingue_ingerida_de_sin_cambios(self, conn):
        """Criterio 6, la mitad que faltaba (revisión, m6): un día
        "ingerido" y un día "sin cambios" tienen que distinguirse al
        leerlos de vuelta, no solo al escribirlos."""
        registrar_observacion(
            conn, ventana="2026-09-03", accion=ACCION_INGERIDA, total_elements=291
        )
        conn.commit()
        assert ultima_observacion(conn, ventana="2026-09-03")["accion"] == ACCION_INGERIDA

        # Sin `observado_en` explícito, igual que la primera: cada
        # `commit()` cierra la transacción anterior, así que el `now()` de
        # este segundo INSERT cae en una transacción nueva y posterior a
        # la del primero -- fecharla a mano con una fecha pasada sería el
        # mismo error que I5 existe para cazar en `ventana`.
        registrar_observacion(
            conn, ventana="2026-09-03", accion=ACCION_SIN_CAMBIOS, total_elements=291
        )
        conn.commit()
        assert (
            ultima_observacion(conn, ventana="2026-09-03")["accion"] == ACCION_SIN_CAMBIOS
        )

    def test_no_mezcla_ventanas_ni_endpoints_ni_fuentes(self, conn):
        registrar_observacion(
            conn, ventana="2026-09-03", accion=ACCION_INGERIDA, total_elements=1
        )
        conn.commit()

        assert ultima_observacion(conn, ventana="2026-09-04") is None
        assert (
            ultima_observacion(conn, ventana="2026-09-03", endpoint="otro/endpoint")
            is None
        )
        assert (
            ultima_observacion(conn, ventana="2026-09-03", fuente="otra_fuente") is None
        )

    def test_la_observacion_se_fecha_en_el_instante_en_que_se_hace(self, conn):
        """Revisión, hallazgo I6. `assert fila["observado_en"] is not
        None` no puede fallar -- la columna es NOT NULL --, así que no
        comprueba lo que el criterio 5 pide ("with its timestamp"): que la
        marca sea la de AHORA, no una fecha cualquiera fabricada por un
        `COALESCE` roto. Se acota contra el reloj de la propia base de
        datos, el único punto de comparación que lo distingue."""
        (antes,) = conn.execute("SELECT now()").fetchone()
        registrar_observacion(
            conn, ventana="2026-09-03", accion=ACCION_INGERIDA, total_elements=291
        )
        conn.commit()

        fila = ultima_observacion(conn, ventana="2026-09-03")
        # now() es el instante de inicio de la transacción; la del INSERT
        # y la del SELECT de arriba son la misma transacción salvo que se
        # haga un commit de por medio, así que tienen que coincidir.
        assert fila["observado_en"] == antes


@pytest.mark.db
class TestTotalesDesde:
    """`totales_desde` (diseño B6 §2.2): lo que el libro vio de una ventana
    después de un instante, en bruto, para que el conductor decida si una merma
    está confirmada."""

    VENTANA = "2026-09-03"

    def _t(self, hora: int) -> datetime:
        return datetime(2026, 9, 4, hora, 0, tzinfo=timezone.utc)

    def test_devuelve_las_posteriores_en_orden_con_su_accion_y_la_fallida_como_none(
        self, conn
    ):
        registrar_observacion(
            conn, ventana=self.VENTANA, accion=ACCION_INGERIDA,
            total_elements=10, observado_en=self._t(1),
        )
        # Escritas a propósito fuera de orden: el orden es el de `observado_en`,
        # no el de inserción.
        registrar_observacion(
            conn, ventana=self.VENTANA, accion=ACCION_SIN_CAMBIOS,
            total_elements=1, observado_en=self._t(9),
        )
        registrar_observacion(
            conn, ventana=self.VENTANA, accion=ACCION_FALLO,
            error="WAF", observado_en=self._t(5),
        )
        conn.commit()

        assert totales_desde(conn, ventana=self.VENTANA, desde=self._t(1)) == [
            TotalObservado(self._t(5), None, ACCION_FALLO),
            TotalObservado(self._t(9), 1, ACCION_SIN_CAMBIOS),
        ]

    def test_una_fila_justo_en_desde_no_entra(self, conn):
        registrar_observacion(
            conn, ventana=self.VENTANA, accion=ACCION_INGERIDA,
            total_elements=10, observado_en=self._t(1),
        )
        conn.commit()

        assert totales_desde(conn, ventana=self.VENTANA, desde=self._t(1)) == []

    def test_no_devuelve_las_de_otra_ventana(self, conn):
        registrar_observacion(
            conn, ventana="2026-09-04", accion=ACCION_SIN_CAMBIOS,
            total_elements=7, observado_en=self._t(9),
        )
        conn.commit()

        assert totales_desde(conn, ventana=self.VENTANA, desde=self._t(1)) == []


@pytest.mark.db
class TestVentanasNoVerificadasDesde:
    def test_una_ventana_nunca_vista_no_aparece(self, conn):
        """`ventanas_no_verificadas_desde` solo conoce lo que ya está en
        el libro: "nunca vista" es trabajo del barrido comparando su rango
        explícito contra `paginas_redactadas.cobertura()`, no de esta función."""
        assert (
            ventanas_no_verificadas_desde(conn, antes_de=datetime.now(timezone.utc))
            == []
        )

    def test_una_ventana_comprobada_hace_tiempo_aparece(self, conn):
        registrar_observacion(
            conn,
            ventana="2026-01-01",
            accion=ACCION_SIN_CAMBIOS,
            total_elements=10,
            observado_en=datetime(2026, 1, 1, tzinfo=timezone.utc),
        )
        conn.commit()

        corte = datetime(2026, 6, 1, tzinfo=timezone.utc)
        assert ventanas_no_verificadas_desde(conn, antes_de=corte) == ["2026-01-01"]

    def test_una_ventana_comprobada_despues_del_corte_no_aparece(self, conn):
        registrar_observacion(
            conn,
            ventana="2026-06-15",
            accion=ACCION_SIN_CAMBIOS,
            total_elements=10,
            observado_en=datetime(2026, 6, 15, tzinfo=timezone.utc),
        )
        conn.commit()

        corte = datetime(2026, 6, 1, tzinfo=timezone.utc)
        assert ventanas_no_verificadas_desde(conn, antes_de=corte) == []

    def test_usa_la_observacion_mas_reciente_de_cada_ventana(self, conn):
        """Una ventana con una observación vieja y otra reciente no debe
        salir como pendiente: cuenta la última vez que se miró, no la
        primera -- el mismo criterio que `ultima_observacion`, aplicado a
        un lote."""
        registrar_observacion(
            conn,
            ventana="2026-01-01",
            accion=ACCION_INGERIDA,
            total_elements=5,
            observado_en=datetime(2026, 1, 1, tzinfo=timezone.utc),
        )
        conn.commit()
        registrar_observacion(
            conn,
            ventana="2026-01-01",
            accion=ACCION_SIN_CAMBIOS,
            total_elements=5,
            observado_en=datetime(2026, 6, 15, tzinfo=timezone.utc),
        )
        conn.commit()

        corte = datetime(2026, 6, 1, tzinfo=timezone.utc)
        assert ventanas_no_verificadas_desde(conn, antes_de=corte) == []

    def test_no_mezcla_fuentes_ni_endpoints(self, conn):
        registrar_observacion(
            conn,
            ventana="2026-01-01",
            accion=ACCION_SIN_CAMBIOS,
            total_elements=5,
            observado_en=datetime(2026, 1, 1, tzinfo=timezone.utc),
            fuente="otra_fuente",
        )
        conn.commit()

        corte = datetime(2026, 6, 1, tzinfo=timezone.utc)
        assert ventanas_no_verificadas_desde(conn, antes_de=corte) == []
        assert ventanas_no_verificadas_desde(
            conn, antes_de=corte, fuente="otra_fuente"
        ) == ["2026-01-01"]

        # La mitad del aislamiento que ningún test cubría (revisión, m1):
        # la misma ventana, la misma fuente, pero otro endpoint.
        assert ventanas_no_verificadas_desde(
            conn, antes_de=corte, fuente="otra_fuente", endpoint="otro/endpoint"
        ) == []

    def test_un_fallo_reciente_no_cuenta_como_verificacion(self, conn):
        """Revisión, hallazgo C1 -- el crítico. Un fallo no es una
        verificación. Si lo fuera, el día que más necesita que lo vuelvan a
        mirar -- aquel cuyo re-paginado se cayó -- sería justo el que el
        re-barrido periódico deja de mirar, y el agujero no se curaría
        nunca."""
        registrar_observacion(
            conn,
            ventana="2026-01-01",
            accion=ACCION_SIN_CAMBIOS,
            total_elements=500,
            observado_en=datetime(2026, 1, 1, tzinfo=timezone.utc),
        )
        conn.commit()
        registrar_observacion(
            conn,
            ventana="2026-01-01",
            accion=ACCION_FALLO,
            error="timeout",
            observado_en=datetime(2026, 6, 15, tzinfo=timezone.utc),
        )
        conn.commit()

        corte = datetime(2026, 6, 1, tzinfo=timezone.utc)
        assert ventanas_no_verificadas_desde(conn, antes_de=corte) == ["2026-01-01"]

    def test_una_ventana_solo_vista_con_fallos_aparece_siempre(self, conn):
        """El segundo escenario de C1: una ventana cuya ÚNICA observación
        de toda su historia es un fallo reciente. Nunca se ha verificado
        con éxito ni una sola vez, así que tiene que aparecer sea cual sea
        el corte -- de ahí el `OR count(...) = 0` en la implementación:
        sin él, `max(...) FILTER (...)` sobre un grupo sin ninguna fila que
        verifique da NULL, y la comparación `NULL < corte` descartaría la
        fila en vez de incluirla."""
        registrar_observacion(
            conn,
            ventana="2026-05-05",
            accion=ACCION_FALLO,
            error="timeout",
            observado_en=datetime(2026, 6, 20, tzinfo=timezone.utc),
        )
        conn.commit()

        corte = datetime(2026, 6, 1, tzinfo=timezone.utc)
        assert ventanas_no_verificadas_desde(conn, antes_de=corte) == ["2026-05-05"]

    def test_un_dia_vacio_confirmado_cuenta_como_verificacion(self, conn):
        """`ACCION_VACIA` no es un fallo: es un hecho comprobado. Si el
        re-barrido lo tratara como "sin verificar" volvería a sondear para
        siempre un día que ya se sabe vacío, sin que nada fuera a cambiar."""
        registrar_observacion(
            conn,
            ventana="2026-01-01",
            accion=ACCION_VACIA,
            error="vacío confirmado",
            observado_en=datetime(2026, 1, 1, tzinfo=timezone.utc),
        )
        conn.commit()

        corte = datetime(2025, 1, 1, tzinfo=timezone.utc)
        assert ventanas_no_verificadas_desde(conn, antes_de=corte) == []


@pytest.mark.db
class TestCompletitudRestricciones:
    """Unidad 4, limpieza de integración: el mismo agujero que la tarea 1
    encontró y cerró en `tests/db/test_concesiones_versionadas_esquema.py`
    (`TestCompletitudRestricciones` de ese fichero, retirado el 2026-10-13
    porque `test_concesiones_versionadas.py::TestCompletitudClasificacion` ya
    lee el catálogo entero contra las constantes vivas), medido aquí contra
    `conteos_dia`.

    `test_toda_restriccion_check_de_la_tabla_esta_clasificada`, en
    `TestRegistrarObservacion` de más arriba, sólo mira `contype = 'c'` --
    con razón para lo que comprueba: si un CHECK está clasificado en
    `conteos._CHECKS_DE_LA_FUENTE` o `conteos._CHECKS_DE_ESTE_CODIGO`, una
    distinción que sólo tiene sentido para CHECK. Pero es la única red de
    completitud que tenía esta tabla, así que todo lo que no es CHECK --
    UNIQUE, FOREIGN KEY, PRIMARY KEY, EXCLUDE, e índices únicos sueltos --
    llevaba sin ninguna guarda desde la unidad 3: `conteos_dia_grano` (la
    UNIQUE que sostiene el grano, `(fuente, endpoint, ventana,
    observado_en)` -- la propiedad "dos sondas del mismo instante son la
    misma fila contada dos veces", ver `test_dos_observaciones_del_mismo_
    instante_violan_el_grano`) podía perderse en una migración futura sin
    que ningún test se enterase. Verificado en esta ronda (no supuesto):
    se añadió una UNIQUE de prueba sin ningún test que la esperase y la
    tanda completa se quedó en verde -- ver el report de esta tarea para
    la salida exacta.

    Mismo patrón que `TestCompletitudClasificacion` en
    `test_concesiones_versionadas.py`: `pg_constraint` con los
    cinco tipos (no sólo `'c'`) unido con `pg_index` (para un índice único
    suelto, que `pg_constraint` no ve). Para `conteos_dia` la unión no
    añade nada sobre `pg_constraint` -- no hay ningún índice suelto además
    de la PK y la UNIQUE del grano, y las dos ya salen de `pg_constraint`
    --, pero es el mismo método que para `l0_paginas`/`cuarentena`/
    `concesion`, y sostiene el mismo caso si algún día aparece uno."""

    _TIPOS = ["c", "u", "f", "p", "x"]

    def _restricciones_e_indices_de(self, conn, tabla: str) -> set[str]:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT conname FROM pg_constraint "
                "WHERE conrelid = to_regclass(%s) AND contype = ANY(%s)",
                (tabla, self._TIPOS),
            )
            restricciones = {fila[0] for fila in cur.fetchall()}
            cur.execute(
                "SELECT c.relname FROM pg_index i "
                "JOIN pg_class c ON c.oid = i.indexrelid "
                "WHERE i.indrelid = to_regclass(%s)",
                (tabla,),
            )
            indices = {fila[0] for fila in cur.fetchall()}
        return restricciones | indices

    def test_conteos_dia_tiene_exactamente_las_restricciones_e_indices_esperados(
        self, conn
    ):
        assert self._restricciones_e_indices_de(conn, "conteos_dia") == {
            "conteos_dia_pkey",
            "conteos_dia_grano",
            "conteos_dia_ventana_es_iso",
            "conteos_dia_conteo_xor_error",
            "conteos_dia_total_elements_positivo",
            "conteos_dia_accion_valida",
            "conteos_dia_accion_coherente",
            "conteos_dia_error_no_vacio",
            "conteos_dia_error_accion_no_vacio",
        }


@pytest.mark.db
class TestColumnasNotNull:
    """Unidad 4, limpieza de integración: la mitad de la red que
    `pg_constraint`/`pg_index` no puede dar por sí solos -- `NOT NULL`
    vive en `pg_attribute` (`attnotnull`), igual que en
    `test_concesiones_versionadas_esquema.py::TestColumnasNotNull`. Verificado en esta ronda: quitar el `NOT NULL`
    de una columna de prueba dejó la tanda completa en verde antes de este
    test -- ver el report de esta tarea.

    `total_elements`, `error` y `error_accion` son nullable a propósito
    (`conteos_dia_conteo_xor_error` exige que exactamente uno de
    `total_elements`/`error` esté relleno, nunca los dos ni ninguno;
    `error_accion` sólo se rellena para la mitad de los fallos -- ver el
    comentario de la migración sobre por qué es una columna aparte de
    `error`). Las otras seis son NOT NULL."""

    def _columnas_not_null_de(self, conn, tabla: str) -> set[str]:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT attname FROM pg_attribute "
                "WHERE attrelid = to_regclass(%s) AND attnum > 0 "
                "AND NOT attisdropped AND attnotnull",
                (tabla,),
            )
            return {fila[0] for fila in cur.fetchall()}

    def test_conteos_dia_tiene_exactamente_las_columnas_not_null_esperadas(self, conn):
        assert self._columnas_not_null_de(conn, "conteos_dia") == {
            "id",
            "fuente",
            "endpoint",
            "ventana",
            "observado_en",
            "accion",
        }
        # Las 3 nullable a propósito, para que quede dicho aquí también:
        # total_elements, error, error_accion. 6 + 3 = las 9 columnas de
        # la tabla.


@pytest.mark.db
class TestRepartoDelRango:
    """La mitad de libro de la consulta de completitud (unidad 6, tarea 2).

    Contesta la pregunta que `ventanas_no_verificadas_desde` dice
    explícitamente que no contesta: *«¿qué días de este calendario no
    tienen ninguna fila?»*. No la contradice -- **sigue sin conocer ningún
    calendario**: se lo pasan entero en `ventanas`, y quien lo fabrica es
    `barrido.dias_del_rango`, que es "quien recorre el rango explícito".

    Lo que se vigila aquí es una sola propiedad, y es la cara 5 del defecto
    de la casa: **el resultado se ancla en el calendario recibido, no en
    las filas encontradas.** Un día sin fila tiene que SALIR, con `None`,
    en vez de no salir."""

    def test_una_ventana_sin_ninguna_fila_sale_con_none(self, conn):
        """El día que nunca se intentó. Si no apareciera, quien lee el
        reparto contaría los días que encontró y llamaría completo a un
        rango que nadie ha mirado."""
        registrar_observacion(
            conn, ventana="2025-03-02", accion=ACCION_INGERIDA, total_elements=7
        )
        conn.commit()

        reparto = reparto_del_rango(
            conn, ventanas=["2025-03-01", "2025-03-02", "2025-03-03"]
        )

        assert reparto == {
            "2025-03-01": None,
            "2025-03-02": ACCION_INGERIDA,
            "2025-03-03": None,
        }

    def test_un_calendario_entero_sin_libro_sale_entero_con_none(self, conn):
        """Cero filas no es cero días: el cero-por-roto. Un libro vacío
        sobre un calendario de diez días son diez días sin intentar, no un
        reparto vacío."""
        ventanas = [f"2025-05-{dia:02d}" for dia in range(1, 11)]

        reparto = reparto_del_rango(conn, ventanas=ventanas)

        assert list(reparto) == ventanas
        assert set(reparto.values()) == {None}

    def test_las_cinco_acciones_tienen_poblacion_en_el_reparto(self, conn):
        """Criterio C de la tarea: una rama a la que no llega población lo
        pasa todo sin existir. `vacia` y `fallo` no tienen ni una instancia
        en la base persistente, así que se fabrican aquí."""
        registrar_observacion(
            conn, ventana="2025-06-01", accion=ACCION_INGERIDA, total_elements=3
        )
        registrar_observacion(
            conn, ventana="2025-06-02", accion=ACCION_REPAGINADA, total_elements=4
        )
        registrar_observacion(
            conn, ventana="2025-06-03", accion=ACCION_SIN_CAMBIOS, total_elements=5
        )
        registrar_observacion(
            conn,
            ventana="2025-06-04",
            accion=ACCION_VACIA,
            error="la fuente declara 0 registros",
        )
        registrar_observacion(
            conn, ventana="2025-06-05", accion=ACCION_FALLO, error="la red se cayó"
        )
        conn.commit()

        reparto = reparto_del_rango(
            conn, ventanas=[f"2025-06-{dia:02d}" for dia in range(1, 7)]
        )

        assert reparto == {
            "2025-06-01": ACCION_INGERIDA,
            "2025-06-02": ACCION_REPAGINADA,
            "2025-06-03": ACCION_SIN_CAMBIOS,
            "2025-06-04": ACCION_VACIA,
            "2025-06-05": ACCION_FALLO,
            "2025-06-06": None,
        }

    def test_devuelve_la_observacion_mas_reciente_de_cada_ventana(self, conn):
        """Un día re-barrido tiene varias filas; la que describe su estado
        es la última, igual que en `ultima_observacion`."""
        antes = datetime(2026, 1, 1, tzinfo=timezone.utc)
        despues = datetime(2026, 2, 1, tzinfo=timezone.utc)
        registrar_observacion(
            conn,
            ventana="2025-07-04",
            accion=ACCION_FALLO,
            error="la red se cayó",
            observado_en=antes,
        )
        registrar_observacion(
            conn,
            ventana="2025-07-04",
            accion=ACCION_INGERIDA,
            total_elements=9,
            observado_en=despues,
        )
        conn.commit()

        assert reparto_del_rango(conn, ventanas=["2025-07-04"]) == {
            "2025-07-04": ACCION_INGERIDA
        }

    def test_un_dia_del_libro_fuera_del_calendario_no_se_cuela(self, conn):
        """El calendario manda. Una fila de un día que no se ha preguntado
        no puede inflar el reparto: el denominador es el que pasó quien
        llama, no el que tenga la tabla."""
        registrar_observacion(
            conn, ventana="2025-08-15", accion=ACCION_INGERIDA, total_elements=2
        )
        conn.commit()

        assert reparto_del_rango(conn, ventanas=["2025-08-14"]) == {
            "2025-08-14": None
        }

    def test_no_mezcla_fuentes_ni_endpoints(self, conn):
        registrar_observacion(
            conn,
            ventana="2025-09-09",
            accion=ACCION_INGERIDA,
            total_elements=2,
            endpoint="/otro",
        )
        conn.commit()

        assert reparto_del_rango(conn, ventanas=["2025-09-09"]) == {
            "2025-09-09": None
        }
        assert reparto_del_rango(
            conn, ventanas=["2025-09-09"], endpoint="/otro"
        ) == {"2025-09-09": ACCION_INGERIDA}

    def test_un_calendario_vacio_se_rechaza(self, conn):
        """Un reparto de cero días no tiene nada que decir y lo diría en
        verde. Es el mismo motivo por el que `dias_del_rango` rechaza un
        rango invertido en vez de devolver una lista vacía."""
        with pytest.raises(ValueError):
            reparto_del_rango(conn, ventanas=[])
