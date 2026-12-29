"""El libro de observaciones del BOE: append-only, y el camino sin cambios
no emite SQL.

Lo que esta tabla existe para contestar, y `l0_documentos` no puede:
**qué días de un rango se intentaron alguna vez**. Un domingo del BOE
devuelve 404 y no deja ni un byte en L0, así que allí `sin_edicion` y
`nunca_intentado` son la misma ausencia -- 4 días de los 31 de enero de
2025 (13%) y 52 de los 365 del año (14,2%).
"""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

import psycopg
import pytest

from boe_agent.db import observaciones_boe as obs

pytestmark = pytest.mark.db

#: Enero de 2025 entero, el mes medido: 31 días, 4 domingos (05, 12, 19 y
#: 26), 27 días de publicación.
ENERO = [(date(2025, 1, 1) + timedelta(days=n)).isoformat() for n in range(31)]
DOMINGOS = ["2025-01-05", "2025-01-12", "2025-01-19", "2025-01-26"]
SIN_5A = ["2025-01-01", "2025-01-06", "2025-01-07"]


@pytest.fixture
def conn(conexion_migrada):
    """Conexión con las migraciones aplicadas (0001..0011)."""
    return conexion_migrada


def _completo(conn, ventana="2025-01-08", **cambios):
    argumentos = {
        "ventana": ventana,
        "desenlace": obs.DESENLACE_COMPLETO,
        "sumario_id": "BOE-S-2025-7",
        "declarados": 42,
        "almacenados": 42,
    }
    argumentos.update(cambios)
    return obs.registrar_observacion(conn, **argumentos)


class TestRegistrarUnaObservacion:
    # Que la primera vez devuelva `"nueva"` lo afirma
    # `test_tras_el_rechazo_la_conexion_sigue_sirviendo`: el rechazo no
    # escribe nada, así que su `_completo` es la primera observación del día.

    def test_lo_registrado_vuelve_entero(self, conn):
        _completo(conn)
        o = obs.ultima_observacion(conn, ventana="2025-01-08")
        assert (o["desenlace"], o["sumario_id"], o["declarados"], o["almacenados"],
                o["error"]) == ("completo", "BOE-S-2025-7", 42, 42, None)

    def test_un_dia_nunca_observado_es_None(self, conn):
        assert obs.ultima_observacion(conn, ventana="2025-01-08") is None

    def test_el_dia_sin_edicion_queda_registrado_sin_cifras(self, conn):
        """El agujero que esta tabla existe para tapar, dicho en un test.

        Un domingo del BOE no deja nada en `l0_documentos`. Aquí deja una
        fila, y la fila **no declara cero**: nadie declaró nada, porque no
        hubo edición que declarase.
        """
        obs.registrar_observacion(
            conn, ventana="2025-01-05", desenlace=obs.DESENLACE_SIN_EDICION
        )
        o = obs.ultima_observacion(conn, ventana="2025-01-05")
        assert (o["desenlace"], o["declarados"], o["almacenados"],
                o["sumario_id"]) == ("sin_edicion", None, None, None)

    def test_el_dia_sin_5a_declara_cero_y_no_es_lo_mismo(self, conn):
        """Medido: 3 de los 27 días de publicación de enero de 2025 (11%).

        La diferencia con el test de arriba es toda la tabla: uno es una
        edición que declaró CERO anuncios de contratación, el otro es que no
        hubo edición. Los dos son observaciones con éxito.

        **La restricción que `0006` no pudo dar.** En el libro de BDNS,
        `conteos_dia_total_elements_positivo` declara inescribible un día
        con edición y cero anuncios, y por eso este libro no puede ser aquél.
        Se fija por comportamiento y no por el texto de
        `observaciones_boe_desenlace_coherente`, que sí lleva un
        `declarados > 0` -- para `completo` e `incompleto`, donde un cero
        declarado sería el otro desenlace --: un test textual daría rojo
        sobre una tabla correcta. Lo que hay que demostrar es que el día
        real entra."""
        obs.registrar_observacion(
            conn, ventana="2025-01-07", desenlace=obs.DESENLACE_SIN_5A,
            sumario_id="BOE-S-2025-6", declarados=0, almacenados=0,
        )
        o = obs.ultima_observacion(conn, ventana="2025-01-07")
        assert (o["desenlace"], o["declarados"]) == ("sin_5a", 0)

    def test_un_dia_incompleto_conserva_las_dos_cifras(self, conn):
        """Un día parcial tiene que verse parcial: 41 de 42, no "hubo un
        problema"."""
        _completo(conn, desenlace=obs.DESENLACE_INCOMPLETO, almacenados=41)
        o = obs.ultima_observacion(conn, ventana="2025-01-08")
        assert (o["declarados"], o["almacenados"]) == (42, 41)


class TestReejecutar:
    def test_la_misma_observacion_no_escribe_nada(self, conn):
        """Idempotencia de la casa, igual que `guardar_documento` y
        `guardar_pagina`: cero SQL, y `observado_en` sin mover -- moverlo
        diría que se volvió a observar lo que no se volvió a mirar."""
        _completo(conn)
        with conn.cursor() as cur:
            cur.execute("SELECT observado_en FROM observaciones_boe")
            antes = cur.fetchone()[0]
        assert _completo(conn) == "sin_cambios"
        with conn.cursor() as cur:
            cur.execute("SELECT count(*), max(observado_en) FROM observaciones_boe")
            n, despues = cur.fetchone()
        assert (n, despues) == (1, antes)

    def test_la_misma_observacion_no_deja_la_lectura_abierta(self, conn):
        _completo(conn)
        assert _completo(conn) == "sin_cambios"
        assert conn.info.transaction_status == psycopg.pq.TransactionStatus.IDLE

    def test_la_misma_observacion_con_otro_instante_tampoco_escribe(self, conn):
        """El instante no es parte de lo observado.

        Sin esto, un barrido que pasase `observado_en` explícito escribiría
        una fila por pasada sobre días que no han cambiado, y un mes
        re-barrido cinco veces tendría 155 filas describiendo 31 hechos."""
        _completo(conn)
        assert _completo(
            conn, observado_en=datetime(2026, 9, 18, tzinfo=timezone.utc)
        ) == "sin_cambios"
        with conn.cursor() as cur:
            cur.execute("SELECT count(*) FROM observaciones_boe")
            assert cur.fetchone()[0] == 1

    def test_un_desenlace_distinto_anade_observacion(self, conn):
        _completo(conn, desenlace=obs.DESENLACE_INCOMPLETO, almacenados=41)
        assert _completo(conn) == "cambiada"
        with conn.cursor() as cur:
            cur.execute("SELECT count(*) FROM observaciones_boe")
            assert cur.fetchone()[0] == 2

    def test_la_observacion_vieja_se_conserva_intacta(self, conn):
        """Append-only: el día que estuvo incompleto siguió estándolo, y eso
        no se borra al completarlo."""
        _completo(conn, desenlace=obs.DESENLACE_INCOMPLETO, almacenados=41)
        _completo(conn)
        with conn.cursor() as cur:
            cur.execute(
                "SELECT desenlace, almacenados FROM observaciones_boe ORDER BY id"
            )
            assert cur.fetchall() == [("incompleto", 41), ("completo", 42)]

    def test_una_cifra_distinta_con_el_mismo_desenlace_tambien_escribe(self, conn):
        """El desenlace solo no es la observación.

        Un día que pasa de 41-de-42 a 20-de-42 sigue siendo `incompleto` y ha
        cambiado de verdad; comparar sólo `desenlace` lo daría por "sin
        cambios" y perdería el empeoramiento."""
        _completo(conn, desenlace=obs.DESENLACE_INCOMPLETO, almacenados=41)
        assert _completo(
            conn, desenlace=obs.DESENLACE_INCOMPLETO, almacenados=20
        ) == "cambiada"

    def test_un_fallo_con_otro_diagnostico_escribe(self, conn):
        obs.registrar_observacion(
            conn, ventana="2025-01-08", desenlace=obs.DESENLACE_FALLO,
            error="TransportError",
        )
        assert obs.registrar_observacion(
            conn, ventana="2025-01-08", desenlace=obs.DESENLACE_FALLO,
            error="SumarioIlegible",
        ) == "cambiada"


class TestLaCoberturaDelRango:
    def test_el_calendario_manda_sobre_un_libro_vacio(self, conn):
        """31 días entran, 31 salen. Un `WHERE ... GROUP BY` devolvería cero
        filas sobre un libro vacío, y cero filas leídas como "nada que
        informar" es el barrido roto que sale en verde."""
        cobertura = obs.cobertura_del_rango(conn, ventanas=ENERO)
        assert len(cobertura) == 31
        assert all(v is None for v in cobertura.values())

    def test_el_orden_es_el_del_calendario(self, conn):
        assert list(obs.cobertura_del_rango(conn, ventanas=ENERO)) == ENERO

    def test_un_calendario_vacio_se_rechaza(self, conn):
        """Una cobertura de cero días no tiene nada que decir y lo diría en
        verde: el mismo motivo por el que `dias_del_rango` rechaza un rango
        invertido."""
        with pytest.raises(ValueError):
            obs.cobertura_del_rango(conn, ventanas=[])

    def test_devuelve_la_ultima_observacion_de_cada_dia(self, conn):
        _completo(conn, desenlace=obs.DESENLACE_INCOMPLETO, almacenados=41)
        _completo(conn)
        cobertura = obs.cobertura_del_rango(conn, ventanas=ENERO)
        assert cobertura["2025-01-08"]["desenlace"] == "completo"

    def test_los_dias_fuera_del_calendario_no_salen(self, conn):
        _completo(conn, ventana="2025-02-03", sumario_id="BOE-S-2025-29")
        assert "2025-02-03" not in obs.cobertura_del_rango(conn, ventanas=ENERO)

    def test_el_mes_medido_se_reparte_como_se_midio(self, conn):
        """Enero de 2025 entero, con los desenlaces que el mes produjo: 4
        domingos sin edición, 3 días con edición y cero 5A, 24 completos."""
        for ventana in ENERO:
            if ventana in DOMINGOS:
                obs.registrar_observacion(
                    conn, ventana=ventana, desenlace=obs.DESENLACE_SIN_EDICION)
            elif ventana in SIN_5A:
                obs.registrar_observacion(
                    conn, ventana=ventana, desenlace=obs.DESENLACE_SIN_5A,
                    sumario_id="BOE-S-2025-1", declarados=0, almacenados=0)
            else:
                _completo(conn, ventana=ventana, sumario_id="BOE-S-2025-7")

        cobertura = obs.cobertura_del_rango(conn, ventanas=ENERO)
        reparto = {}
        for o in cobertura.values():
            reparto[o["desenlace"]] = reparto.get(o["desenlace"], 0) + 1
        assert reparto == {"sin_edicion": 4, "sin_5a": 3, "completo": 24}
        assert obs.dias_nunca_intentados(conn, ventanas=ENERO) == []


class TestQueDiasNoSeIntentaronNunca:
    def test_sobre_un_libro_vacio_son_todos(self, conn):
        assert obs.dias_nunca_intentados(conn, ventanas=ENERO) == ENERO

    def test_un_domingo_registrado_deja_de_ser_nunca_intentado(self, conn):
        """**El corazón de la unidad.** Sin esta tabla, el domingo no deja
        rastro en ninguna parte y un mes barrido entero sigue sin poder
        demostrar que se barrió."""
        obs.registrar_observacion(
            conn, ventana="2025-01-05", desenlace=obs.DESENLACE_SIN_EDICION)
        faltan = obs.dias_nunca_intentados(conn, ventanas=ENERO)
        assert "2025-01-05" not in faltan
        assert len(faltan) == 30

    def test_un_dia_que_fallo_sigue_contando_como_intentado(self, conn):
        """Un fallo es una observación, no un hueco: el día se intentó y se
        sabe por qué no salió. Quien quiera volver a por él mira el
        desenlace, no esta lista -- confundir las dos cosas convertiría
        "nunca mirado" en "mirado y mal", que son dos partes distintos para
        el operador."""
        obs.registrar_observacion(
            conn, ventana="2025-01-08", desenlace=obs.DESENLACE_FALLO,
            error="TransportError")
        assert "2025-01-08" not in obs.dias_nunca_intentados(conn, ventanas=ENERO)

    def test_el_orden_es_el_del_calendario(self, conn):
        _completo(conn)
        assert obs.dias_nunca_intentados(conn, ventanas=ENERO) == [
            v for v in ENERO if v != "2025-01-08"
        ]

    def test_un_calendario_vacio_se_rechaza(self, conn):
        with pytest.raises(ValueError):
            obs.dias_nunca_intentados(conn, ventanas=[])


class TestLoQueLaFuentePuedeRomper:
    def test_un_sumario_con_otro_anio_es_ObservacionIncoherente(self, conn):
        """El identificador lo declara el sumario, así que un año que no
        cuadra con la ventana es una anomalía de la fuente: entra en
        `ErrorIngesta` y el conductor puede anotarla y seguir."""
        with pytest.raises(obs.ObservacionIncoherente):
            _completo(conn, sumario_id="BOE-S-2024-7")

    def test_un_sumario_mal_formado_es_ObservacionIncoherente(self, conn):
        with pytest.raises(obs.ObservacionIncoherente):
            _completo(conn, sumario_id="BOE-B-2025-7")

    def test_un_desenlace_inventado_no_se_disfraza_de_anomalia(self, conn):
        """Qué desenlace escribir lo decide siempre nuestro código. Sube
        crudo, fuera de `ErrorIngesta`: entrando por la puerta del
        `except ErrorIngesta` del conductor, un mes entero se anotaría como
        días con anomalías mientras el bug sigue ahí."""
        import psycopg

        with pytest.raises(psycopg.errors.CheckViolation) as exc:
            _completo(conn, desenlace="vacia")
        assert not isinstance(exc.value, obs.ObservacionIncoherente)

    def test_una_ventana_mal_formada_no_se_disfraza_de_anomalia(self, conn):
        """Sobre un día `sin_edicion`, que es el único que no lleva
        `sumario_id`: con uno relleno saltaría antes la CHECK del año --
        Postgres evalúa las de una tabla por orden alfabético de nombre-- y
        el test estaría comprobando la otra restricción."""
        import psycopg

        with pytest.raises(psycopg.errors.CheckViolation) as exc:
            obs.registrar_observacion(
                conn, ventana="08/01/2025", desenlace=obs.DESENLACE_SIN_EDICION)
        assert not isinstance(exc.value, obs.ObservacionIncoherente)
        assert exc.value.diag.constraint_name == "observaciones_boe_ventana_es_fecha_iso"

    def test_tras_el_rechazo_la_conexion_sigue_sirviendo(self, conn):
        """El rollback lo hace este módulo, no quien llama.

        `conteos.registrar_observacion` deja la conexión en
        `InFailedSqlTransaction` y lo documenta; aquí no, porque el día
        siguiente del barrido tiene que poder escribir su propia fila sin que
        el conductor recuerde una regla."""
        with pytest.raises(obs.ObservacionIncoherente):
            _completo(conn, sumario_id="BOE-S-2024-7")
        assert _completo(conn) == "nueva"
