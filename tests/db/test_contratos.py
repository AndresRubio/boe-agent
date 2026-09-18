"""El almacén de contratos: append-only, y el camino sin cambios no escribe."""

from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal

import pytest

from boe_agent.db import contratos
from boe_agent.db.migraciones import DIRECTORIO_POR_DEFECTO, aplicar
from boe_agent.parseo import anuncios
from boe_agent.parseo.anuncios import Contrato, ContratoEnCuarentena

pytestmark = pytest.mark.db


@pytest.fixture
def conn(conexion_bd):
    aplicar(conexion_bd, DIRECTORIO_POR_DEFECTO)
    return conexion_bd


def _contrato(**cambios) -> Contrato:
    base = {
        "documento_id": "BOE-B-2025-8960",
        "lote": None,
        "adjudicatario_raw": "Suministros Fabricados Uno, S.A.",
        "nif_adjudicatario": "A08435356",
        "importe_adjudicacion": Decimal("4526.60"),
        "fila_hash": "c" * 64,
    }
    base.update(cambios)
    return Contrato(**base)


def _guardar(conn, **cambios) -> str:
    return contratos.guardar_contrato(
        conn, _contrato(**cambios), source_url="https://www.boe.es/x"
    )


def _anclar(
    conn,
    *,
    documento_id: str = "BOE-B-2025-9999",
    ventana: str = "2025-03-12",
    fuente: str = "boe",
    endpoint: str = "anuncio",
) -> datetime:
    """Deja en L0 el documento del que una cuarentena va a colgar.

    Hace falta desde que `contrato_cuarentena_l0_documentos_fk` existe: una
    cuarentena es un puntero a los bytes exactos que la produjeron, y sin
    fila en `l0_documentos` ese puntero no apunta a nada. Antes estas pruebas
    inventaban las coordenadas y la base las aceptaba, que es justo lo que la
    FK vino a impedir. El camino real --`proyeccion_boe.proyectar_ventana`--
    nunca las inventó: saca las cinco de la propia fila de L0.

    Devuelve el `fetched_at` almacenado, que es la quinta coordenada.
    """
    fetched_at = datetime.now(timezone.utc)
    with conn.cursor() as cur:
        cur.execute(
            "INSERT INTO l0_documentos (fuente, endpoint, ventana,"
            " documento_id, fetched_at, contenido, content_hash, source_url,"
            " parser_version) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)",
            (fuente, endpoint, ventana, documento_id, fetched_at,
             "<x/>", "a" * 64, "https://www.boe.es/x", "boe_l0/1"),
        )
    conn.commit()
    return fetched_at


class TestGuardar:
    def test_la_primera_vez_es_nuevo(self, conn):
        assert _guardar(conn) == "nuevo"

    def test_vuelve_con_lo_que_se_guardo(self, conn):
        _guardar(conn)
        assert contratos.vigentes(conn, "BOE-B-2025-8960") == [
            ("BOE-B-2025-8960", None, "Suministros Fabricados Uno, S.A.",
             "A08435356", Decimal("4526.60"))
        ]


class TestLaProcedencia:
    def test_la_fila_guarda_la_version_del_parser_que_la_produjo(self, conn):
        """Sin esto, `contrato` era la única L1 cuyo `parser_version` no
        comprobaba nadie: `paginas_redactadas`, `taxonomias`,
        `concesiones_versionadas` y `documentos_integros` sí lo hacen."""
        _guardar(conn)
        with conn.cursor() as cur:
            cur.execute("SELECT parser_version, source_url FROM contrato")
            assert cur.fetchone() == (anuncios.PARSER_VERSION, "https://www.boe.es/x")


class TestReejecutar:
    def test_el_mismo_contrato_no_escribe_nada(self, conn):
        _guardar(conn)
        with conn.cursor() as cur:
            cur.execute("SELECT ingested_at FROM contrato")
            antes = cur.fetchone()[0]
        assert _guardar(conn) == "sin_cambios"
        with conn.cursor() as cur:
            cur.execute("SELECT count(*), max(ingested_at) FROM contrato")
            assert cur.fetchone() == (1, antes)

    def test_un_contrato_cambiado_cierra_el_viejo_y_lo_conserva(self, conn):
        _guardar(conn)
        assert _guardar(conn, importe_adjudicacion=Decimal("5000.00"),
                        fila_hash="d" * 64) == "modificado"
        with conn.cursor() as cur:
            cur.execute("SELECT count(*) FROM contrato")
            assert cur.fetchone()[0] == 2
            cur.execute(
                "SELECT importe_adjudicacion FROM contrato"
                " WHERE valid_to IS NOT NULL"
            )
            # El viejo sigue ahí, intacto: nada se borra.
            assert cur.fetchone()[0] == Decimal("4526.60")
            cur.execute(
                "SELECT importe_adjudicacion FROM contrato WHERE valid_to IS NULL"
            )
            assert cur.fetchone()[0] == Decimal("5000.00")

    def test_el_lote_nulo_no_colisiona_consigo_mismo(self, conn):
        # En Postgres dos NULL no colisionan en un UNIQUE. Sin el `coalesce`
        # del índice, los 27 de 30 anuncios sin lote se duplicarían en
        # silencio -- que es justo la mayoría de la población.
        _guardar(conn)
        _guardar(conn, importe_adjudicacion=Decimal("1.00"), fila_hash="e" * 64)
        with conn.cursor() as cur:
            cur.execute("SELECT count(*) FROM contrato WHERE valid_to IS NULL")
            assert cur.fetchone()[0] == 1


class TestLoQueLaFuentePuedeRomper:
    def test_un_importe_de_cero_es_ContratoIncoherente(self, conn):
        with pytest.raises(contratos.ContratoIncoherente):
            _guardar(conn, importe_adjudicacion=Decimal("0"))

    def test_y_la_conexion_sigue_usable_despues(self, conn):
        # Sin el rollback, todo lo que viniera detrás moriría con
        # `InFailedSqlTransaction`: un fallo en el anuncio 3 de 46 produciría
        # 43 errores en cascada que no son suyos.
        with pytest.raises(contratos.ContratoIncoherente):
            _guardar(conn, importe_adjudicacion=Decimal("0"))
        assert _guardar(conn) == "nuevo"

    def test_un_hash_roto_NO_es_ContratoIncoherente(self, conn):
        # Es nuestro. Sube crudo para que no se lo trague el
        # `except ErrorIngesta` del conductor.
        import psycopg

        with pytest.raises(psycopg.errors.CheckViolation):
            _guardar(conn, fila_hash="no-es-un-sha256")


class TestCuarentena:
    def test_lo_que_no_se_entendio_queda_anotado(self, conn):
        fetched_at = _anclar(conn)
        contratos.poner_en_cuarentena(
            conn,
            ContratoEnCuarentena("BOE-B-2025-9999", "sin_importe", "no trae valor", None),
            fuente="boe", endpoint="anuncio", ventana="2025-03-12",
            fetched_at=fetched_at,
        )
        assert contratos.cuarentena_pendiente(conn, "2025-03-12") == [
            ("BOE-B-2025-9999", "sin_importe", "no trae valor")
        ]

    def test_conserva_lo_que_si_se_pudo_leer(self, conn):
        fetched_at = _anclar(conn)
        contratos.poner_en_cuarentena(
            conn,
            ContratoEnCuarentena(
                "BOE-B-2025-9999", "sin_importe", "x", {"adjudicatarios": 2}
            ),
            fuente="boe", endpoint="anuncio", ventana="2025-03-12",
            fetched_at=fetched_at,
        )
        with conn.cursor() as cur:
            cur.execute("SELECT parcial FROM contrato_cuarentena")
            assert cur.fetchone()[0] == {"adjudicatarios": 2}

    def test_un_invariante_desconocido_se_rechaza(self, conn):
        # Conjunto cerrado a propósito: uno nuevo obliga a pasar por la
        # migración, que es donde se decide si de verdad es nuevo.
        import psycopg

        with pytest.raises(psycopg.errors.CheckViolation):
            contratos.poner_en_cuarentena(
                conn,
                ContratoEnCuarentena("BOE-B-2025-9999", "me_lo_invento", "x", None),
                fuente="boe", endpoint="anuncio", ventana="2025-03-12",
                fetched_at=datetime.now(timezone.utc),
            )


class TestLaFixturaEnteraEntra:
    def test_los_30_contratos_de_la_fixtura_se_guardan(self, conn):
        """El corpus real contra el esquema real. Si alguna CHECK estuviera
        mal calibrada, lo dice aquí y no en producción."""
        import glob

        from boe_agent.parseo import anuncios

        guardados = 0
        for ruta in sorted(glob.glob("tests/fixtures/boe/anuncios/*.xml")):
            identificador = ruta.split("/")[-1][:-4]
            texto = open(ruta, encoding="utf-8").read()
            try:
                salida = anuncios.parsear(texto, identificador)
            except anuncios.NoEsUnaFormalizacion:
                continue
            assert not isinstance(salida, ContratoEnCuarentena), identificador
            for contrato in salida:
                assert contratos.guardar_contrato(
                    conn, contrato, source_url="https://www.boe.es/x"
                ) == "nuevo"
                guardados += 1
        assert guardados == 30
