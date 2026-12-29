"""El almacén de documentos enteros: append-only, y el camino sin cambios
no emite SQL.

Hermano de `tests/db/test_paginas_redactadas.py`, con la diferencia que
justifica que sean dos tablas: aquí no corre ningún filtro en el borde, así
que lo almacenado son los bytes que mandó la fuente y el hash es sobre ellos.
"""

import hashlib

import psycopg
import pytest

from boe_agent.db import documentos_integros as docs

pytestmark = pytest.mark.db

DOC = '<?xml version="1.0"?><documento><metadatos/></documento>'


@pytest.fixture
def conn(conexion_migrada):
    """Conexión con las migraciones aplicadas (0001..0009)."""
    return conexion_migrada


def _guardar(conn, contenido=DOC, documento_id="BOE-B-2025-8957", ventana="2025-03-12"):
    return docs.guardar_documento(
        conn, fuente=docs.FUENTE_BOE, endpoint=docs.ENDPOINT_ANUNCIO,
        ventana=ventana, documento_id=documento_id,
        contenido=contenido, source_url="https://www.boe.es/x",
    )


class TestGuardarUnDocumento:
    def test_la_primera_vez_es_nuevo(self, conn):
        assert _guardar(conn) == "nuevo"

    def test_los_bytes_vuelven_identicos(self, conn):
        _guardar(conn)
        with conn.cursor() as cur:
            cur.execute("SELECT contenido FROM l0_documentos")
            assert cur.fetchone()[0] == DOC

    def test_el_hash_es_el_de_los_bytes_almacenados(self, conn):
        _guardar(conn)
        with conn.cursor() as cur:
            cur.execute("SELECT contenido, content_hash FROM l0_documentos")
            contenido, h = cur.fetchone()
        assert h == hashlib.sha256(contenido.encode("utf-8")).hexdigest()

    def test_la_version_del_almacen_queda_registrada(self, conn):
        _guardar(conn)
        with conn.cursor() as cur:
            cur.execute("SELECT parser_version FROM l0_documentos")
            assert cur.fetchone()[0] == docs.PARSER_VERSION


class TestReejecutar:
    def test_el_mismo_documento_no_escribe_nada(self, conn):
        _guardar(conn)
        with conn.cursor() as cur:
            cur.execute("SELECT fetched_at FROM l0_documentos")
            antes = cur.fetchone()[0]
        assert _guardar(conn) == "sin_cambios"
        with conn.cursor() as cur:
            cur.execute("SELECT count(*), max(fetched_at) FROM l0_documentos")
            n, despues = cur.fetchone()
        # Ni una fila nueva, ni `fetched_at` movido: el camino sin cambios
        # no emite SQL, así que no puede mentir sobre cuándo se observó.
        assert (n, despues) == (1, antes)

    def test_el_mismo_documento_no_deja_la_lectura_abierta(self, conn):
        """`fetched_at` es `now()`, que es la hora en que empezó la transacción:
        con la lectura abierta, el documento siguiente llevaría la hora de éste,
        anterior a la de su propia descarga."""
        _guardar(conn)
        assert _guardar(conn) == "sin_cambios"
        assert conn.info.transaction_status == psycopg.pq.TransactionStatus.IDLE

    def test_un_documento_cambiado_anade_observacion_y_conserva_la_vieja(self, conn):
        _guardar(conn)
        assert _guardar(conn, contenido=DOC.replace("<metadatos/>", "<metadatos>x</metadatos>")) == "modificado"
        with conn.cursor() as cur:
            cur.execute("SELECT count(*) FROM l0_documentos")
            assert cur.fetchone()[0] == 2

    def test_la_observacion_vieja_conserva_sus_bytes(self, conn):
        """Append-only dicho como se lee: la primera observación sigue ahí,
        byte a byte, después de que la fuente corrigiese el documento."""
        _guardar(conn)
        cambiado = DOC.replace("<metadatos/>", "<metadatos>x</metadatos>")
        _guardar(conn, contenido=cambiado)
        with conn.cursor() as cur:
            cur.execute("SELECT contenido FROM l0_documentos ORDER BY id")
            assert [f[0] for f in cur.fetchall()] == [DOC, cambiado]


class TestCobertura:
    def test_devuelve_los_identificadores_almacenados_de_la_ventana(self, conn):
        _guardar(conn, documento_id="BOE-B-2025-1")
        _guardar(conn, documento_id="BOE-B-2025-2")
        assert docs.documentos_de(conn, "2025-03-12") == {"BOE-B-2025-1", "BOE-B-2025-2"}

    def test_no_mezcla_ventanas(self, conn):
        _guardar(conn, documento_id="BOE-B-2025-1")
        docs.guardar_documento(
            conn, fuente=docs.FUENTE_BOE, endpoint=docs.ENDPOINT_ANUNCIO,
            ventana="2025-06-11", documento_id="BOE-B-2025-9",
            contenido=DOC, source_url="https://x")
        assert docs.documentos_de(conn, "2025-03-12") == {"BOE-B-2025-1"}

    def test_el_sumario_no_cuenta_como_anuncio(self, conn):
        """La cobertura es una diferencia de conjuntos contra los anuncios que
        el sumario declara. Si el propio sumario se colase en el conjunto
        almacenado, la diferencia daría por completo un día al que le falta
        justo un anuncio."""
        docs.guardar_documento(
            conn, fuente=docs.FUENTE_BOE, endpoint=docs.ENDPOINT_SUMARIO,
            ventana="2025-03-12", documento_id="BOE-S-2025-61",
            contenido=DOC, source_url="https://x")
        _guardar(conn, documento_id="BOE-B-2025-1")
        assert docs.documentos_de(conn, "2025-03-12") == {"BOE-B-2025-1"}

    def test_una_ventana_sin_nada_es_un_conjunto_vacio(self, conn):
        assert docs.documentos_de(conn, "2025-03-12") == set()


class TestLoQueLaFuentePuedeRomper:
    def test_un_anio_que_no_es_el_de_la_ventana_es_DocumentoIncoherente(self, conn):
        """El identificador lo declara el sumario, así que un año que no cuadra
        es una anomalía de la fuente: entra en `ErrorIngesta` y el conductor
        puede anotarlo y seguir."""
        with pytest.raises(docs.DocumentoIncoherente):
            _guardar(conn, documento_id="BOE-B-2024-8957")

    def test_un_hash_roto_no_se_disfraza_de_error_de_la_fuente(self, conn, monkeypatch):
        """Un sha256 que no lo es describe que NUESTRA función está rota. Sube
        crudo, fuera de `ErrorIngesta`: entrando por la puerta del
        `except ErrorIngesta` del conductor, el proceso seguiría saltándose
        documentos con la función estropeada."""
        import psycopg

        monkeypatch.setattr(docs, "hash_documento", lambda contenido: "nope")
        with pytest.raises(psycopg.errors.CheckViolation) as exc:
            _guardar(conn)
        assert not isinstance(exc.value, docs.DocumentoIncoherente)
        assert exc.value.diag.constraint_name == "l0_documentos_hash_es_sha256_hex"


class TestLeerLosAnunciosDeUnaVentana:
    def test_devuelve_lo_almacenado_con_su_procedencia(self, conn):
        _guardar(conn, documento_id="BOE-B-2025-1")
        filas = docs.anuncios_de(conn, "2025-03-12")
        assert [(f[0], f[1], f[2]) for f in filas] == [
            ("BOE-B-2025-1", DOC, "https://www.boe.es/x")
        ]

    def test_de_dos_observaciones_del_mismo_documento_devuelve_la_ultima(self, conn):
        # Una fila de L0 no se sustituye nunca, así que un documento corregido
        # por la fuente tiene dos. Proyectar las dos escribiría dos versiones
        # de L1 en la misma pasada, la segunda pisando a la primera por nada.
        _guardar(conn, documento_id="BOE-B-2025-1")
        nuevo = DOC.replace("<metadatos/>", "<metadatos>corregido</metadatos>")
        _guardar(conn, contenido=nuevo, documento_id="BOE-B-2025-1")
        filas = docs.anuncios_de(conn, "2025-03-12")
        assert len(filas) == 1
        assert filas[0][1] == nuevo

    def test_no_mezcla_ventanas(self, conn):
        _guardar(conn, documento_id="BOE-B-2025-1")
        assert docs.anuncios_de(conn, "2025-06-11") == []


def _instante(conn):
    """El reloj de la base, en una transacción propia que se cierra: la
    siguiente escritura empieza después y su `now()` es posterior."""
    (ahora,) = conn.execute("SELECT clock_timestamp()").fetchone()
    conn.rollback()
    return ahora


class TestVentanasTocadas:
    def test_ventanas_tocadas_ve_el_dia_con_un_anuncio_cambiado_y_no_el_identico(self, conn):
        dia_a, dia_b = "2025-03-12", "2025-03-13"
        antes = _instante(conn)
        _guardar(conn, documento_id="BOE-B-2025-1", ventana=dia_a)
        _guardar(conn, documento_id="BOE-B-2025-2", ventana=dia_b)
        desde = _instante(conn)

        cambiado = DOC.replace("<metadatos/>", "<metadatos>corregido</metadatos>")
        _guardar(conn, contenido=cambiado, documento_id="BOE-B-2025-1", ventana=dia_a)
        assert _guardar(conn, documento_id="BOE-B-2025-2", ventana=dia_b) == "sin_cambios"

        assert docs.ventanas_tocadas(conn, desde=desde) == [dia_a]
        assert docs.ventanas_tocadas(conn, desde=antes) == [dia_a, dia_b]
