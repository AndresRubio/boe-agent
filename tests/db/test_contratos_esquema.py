"""Cada CHECK de `0010` salta, y cada uno está clasificado."""

from __future__ import annotations

import psycopg
import pytest

from boe_agent.db import contratos
from boe_agent.db.migraciones import DIRECTORIO_POR_DEFECTO, aplicar
from tests.parseo.test_anuncios import CAMPOS_DE_L1

pytestmark = pytest.mark.db

HASH_OK = "b" * 64


@pytest.fixture
def conn(conexion_bd):
    aplicar(conexion_bd, DIRECTORIO_POR_DEFECTO)
    return conexion_bd


def _fila(conn, **cambios):
    fila = {
        "documento_id": "BOE-B-2025-8960",
        "lote": None,
        "adjudicatario_raw": "Suministros Fabricados Uno, S.A.",
        "nif_adjudicatario": "A08435356",
        "importe_adjudicacion": "4526.60",
        "fila_hash": HASH_OK,
        "source_url": "https://www.boe.es/x",
        "parser_version": "anuncios_l1/2",
    }
    fila.update(cambios)
    with conn.cursor() as cur:
        cur.execute(
            "INSERT INTO contrato (documento_id, lote, adjudicatario_raw,"
            " nif_adjudicatario, importe_adjudicacion,"
            " fila_hash, source_url, parser_version) VALUES"
            " (%(documento_id)s, %(lote)s, %(adjudicatario_raw)s,"
            " %(nif_adjudicatario)s, %(importe_adjudicacion)s,"
            " %(fila_hash)s, %(source_url)s,"
            " %(parser_version)s)",
            fila,
        )


class TestLaFilaValidaEntra:
    """Control positivo: sin él, toda esta clase pasa porque nada entra."""

    def test_una_fila_sin_lote_entra(self, conn):
        _fila(conn)

    def test_una_fila_con_lote_entra(self, conn):
        _fila(conn, lote="001")

    def test_un_nif_enmascarado_entra(self, conn):
        # **La divergencia con BDNS.** `0007` prohíbe el `*` en cuatro
        # columnas porque allí una máscara significa persona física y el
        # proyecto no las persiste. Aquí el BOE conserva a todos sus
        # adjudicatarios por decisión del propietario, y **4 de 30** NIF
        # medidos vienen enmascarados. Una CHECK como la de `0007` habría
        # rechazado el 13% de las filas válidas.
        _fila(conn, nif_adjudicatario="****6603*")


class TestLaTablaNoTieneColumnaParaLaPuja:
    """El mismo cierre que `TestL1NoLlevaNadaDeLaPuja`, un nivel más abajo.

    Hace falta aquí además de en el parser porque una columna puede entrar en
    la tabla sin pasar por `Contrato`: una migración posterior que la añada
    *«por si acaso»* dejaría verde el test del parser. La decisión 16
    (`specs/storage/00-decisions.md`) descarta `valor_oferta_mayor_coste`,
    `valor_oferta_menor_coste`, `numero_ofertas_recibidas` y
    `numero_ofertas_pymes`; el propietario la reafirmó el 2026-09-17.
    """

    def _columnas(self, conn, tabla: str) -> list[str]:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT column_name FROM information_schema.columns"
                " WHERE table_name = %s ORDER BY ordinal_position",
                (tabla,),
            )
            return [f[0] for f in cur.fetchall()]

    def test_el_conjunto_de_columnas_esta_cerrado(self, conn):
        # `CAMPOS_DE_L1` importado y no copiado: la lista blanca vive en un
        # solo sitio de verdad. Copiada aquí, las dos podrían separarse --
        # ruidosamente, pero separarse-- y el comentario que dice "un solo
        # sitio" sería falso.
        assert self._columnas(conn, "contrato") == [
            "version_id",
            *CAMPOS_DE_L1,
            "valid_from",
            "valid_to",
            "ingested_at",
            "source_url",
            "parser_version",
        ]

    def test_la_cuarentena_tampoco_tiene_columna_para_la_puja(self, conn):
        """La hermana por la que se colaría lo que las otras dos cierran.

        `contrato` y `Contrato` están cerrados; `contrato_cuarentena` no lo
        estaba, así que una migración podía añadirle `ofertas_recibidas` con
        los dos tests en verde. Queda dicho también que `parcial` es `jsonb`
        libre: lo que va ahí son RECUENTOS de lo que no se entendió
        (`{"adjudicatarios": n, "importes": n}`), nunca valores de oferta --
        eso no lo puede fijar una lista de columnas, y por eso se dice aquí."""
        assert self._columnas(conn, "contrato_cuarentena") == [
            "id",
            "fuente",
            "endpoint",
            "ventana",
            "documento_id",
            "fetched_at",
            "invariante",
            "detalle",
            "parcial",
            "parser_version",
            "detectada_en",
            "resuelta_en",
        ]


class TestCadaCheckSalta:
    @pytest.mark.parametrize(
        "cambios, restriccion",
        [
            ({"fila_hash": "corto"}, "contrato_fila_hash_es_sha256_hex"),
            ({"importe_adjudicacion": "0"}, "contrato_importe_positivo"),
            ({"importe_adjudicacion": "-1"}, "contrato_importe_positivo"),
            ({"documento_id": "BDNS-1"}, "contrato_documento_es_un_anuncio"),
            ({"lote": "uno"}, "contrato_lote_es_numerico"),
            ({"adjudicatario_raw": ""}, "contrato_adjudicatario_no_vacio"),
        ],
    )
    def test_la_restriccion_nombrada_es_la_que_salta(self, conn, cambios, restriccion):
        with pytest.raises(psycopg.errors.CheckViolation) as exc:
            _fila(conn, **cambios)
        assert exc.value.diag.constraint_name == restriccion


class TestElImporteEsUnNumeroYNoSoloPositivo:
    """`> 0` no dice "es un número", y `numeric` tiene dos valores que no lo son.

    PostgreSQL admite `'NaN'` e `'Infinity'` en una columna `numeric`, y en el
    orden de `numeric` NaN compara como **mayor** que cualquier finito: un
    `importe_adjudicacion > 0` desnudo los deja pasar a los dos. Es la misma
    corrección que la revisión C1 le hizo a `concesion_importes_no_negativos`
    en `0007`, y aquí pesa más porque un contrato tiene una sola columna de
    dinero.

    El test no se queda en que la fila no entra: comprueba **por qué importa**,
    que es que un `sum()` sobre la tabla siga siendo un número. Sin la guarda,
    una sola fila lo convierte todo en NaN sin que nada se queje.
    """

    @pytest.mark.parametrize("valor", ["NaN", "Infinity"])
    def test_ni_nan_ni_infinito_entran(self, conn, valor):
        with pytest.raises(psycopg.errors.CheckViolation) as exc:
            _fila(conn, importe_adjudicacion=valor)
        assert exc.value.diag.constraint_name == "contrato_importe_positivo"

    def test_y_por_eso_el_agregado_sigue_siendo_un_numero(self, conn):
        _fila(conn)
        conn.commit()
        with pytest.raises(psycopg.errors.CheckViolation):
            _fila(conn, documento_id="BOE-B-2025-9001", importe_adjudicacion="NaN")
        conn.rollback()
        with conn.cursor() as cur:
            cur.execute("SELECT sum(importe_adjudicacion) FROM contrato")
            suma = cur.fetchone()[0]
        assert not suma.is_nan(), suma


class TestUnSoloContratoVigentePorLote:
    def test_dos_filas_vivas_del_mismo_lote_se_rechazan(self, conn):
        _fila(conn)
        with pytest.raises(psycopg.errors.UniqueViolation):
            _fila(conn)

    def test_pero_una_cerrada_y_una_viva_conviven(self, conn):
        _fila(conn)
        with conn.cursor() as cur:
            cur.execute("UPDATE contrato SET valid_to = now()")
        _fila(conn)
        with conn.cursor() as cur:
            cur.execute("SELECT count(*) FROM contrato")
            assert cur.fetchone()[0] == 2

    def test_lotes_distintos_del_mismo_documento_conviven(self, conn):
        _fila(conn, lote="1")
        _fila(conn, lote="2")
        with conn.cursor() as cur:
            cur.execute("SELECT count(*) FROM contrato WHERE valid_to IS NULL")
            assert cur.fetchone()[0] == 2


class TestLasRestriccionesEstanClasificadas:
    def test_ninguna_queda_sin_clasificar(self, conn):
        with conn.cursor() as cur:
            cur.execute(
                "SELECT conname FROM pg_constraint c JOIN pg_class t"
                " ON t.oid = c.conrelid WHERE t.relname = 'contrato'"
                " AND c.contype = 'c'"
            )
            en_la_base = {f[0] for f in cur.fetchall()}
        clasificadas = contratos._CHECKS_DE_LA_FUENTE | contratos._CHECKS_DE_ESTE_CODIGO
        assert en_la_base == clasificadas

    def test_las_dos_familias_son_disjuntas(self):
        assert not (contratos._CHECKS_DE_LA_FUENTE & contratos._CHECKS_DE_ESTE_CODIGO)


class TestNoHayCheckDeMascara:
    def test_ninguna_restriccion_prohibe_el_asterisco(self, conn):
        """Lo contrario de `0007`, y dicho como test y no sólo como comentario.

        Si alguien copiase la CHECK de `concesion` a esta tabla "por
        coherencia", rechazaría las 4 de 30 filas cuyo NIF el BOE enmascara.
        """
        with conn.cursor() as cur:
            cur.execute(
                "SELECT pg_get_constraintdef(c.oid) FROM pg_constraint c"
                " JOIN pg_class t ON t.oid = c.conrelid"
                " WHERE t.relname = 'contrato' AND c.contype = 'c'"
            )
            definiciones = [f[0] for f in cur.fetchall()]
        con_mascara = [d for d in definiciones if "*" in d and "LIKE" in d.upper()]
        assert con_mascara == [], con_mascara
