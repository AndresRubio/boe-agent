"""Lo que `migraciones/0029_varios_adjudicatarios.sql` cambia en el grano de
`contrato`, contra una base con todas las migraciones (unidad S9c, diseño
`docs/superpowers/specs/2026-10-01-unidad-s9c-varios-adjudicatarios-design.md`,
§2.1).

- **la clave del adjudicatario** se define una vez, en SQL:
  `clave_adjudicatario(nif, nombre)` es el nombre cuando el NIF falta o está
  enmascarado (una máscara no es un NIF, DS9c-4) y `upper(nif)` si no;
- **dos adjudicatarios de un lote conviven** como filas vigentes: es lo que
  `0010` no dejaba, y por eso se pisaban en cada corrida;
- **el mismo adjudicatario no se duplica**: el mismo NIF con otra caja o con
  otro nombre choca, igual que antes chocaba el mismo lote.

Los INSERT son crudos, como en `test_contratos_esquema.py`, cuyo ayudante se
reutiliza: lo que se prueba es el esquema, no `db/contratos.py`.
"""

from __future__ import annotations

import psycopg
import pytest

from boe_agent.db.migraciones import DIRECTORIO_POR_DEFECTO, aplicar
from tests.db.test_contratos_esquema import _fila

pytestmark = pytest.mark.db


@pytest.fixture
def conn(conexion_bd):
    aplicar(conexion_bd, DIRECTORIO_POR_DEFECTO)
    return conexion_bd


def _clave(conn, nif, nombre):
    return conn.execute(
        "SELECT clave_adjudicatario(%s::text, %s::text)", (nif, nombre)
    ).fetchone()[0]


def _vigentes(conn) -> int:
    return conn.execute(
        "SELECT count(*) FROM contrato WHERE valid_to IS NULL"
    ).fetchone()[0]


class TestLaClaveDelAdjudicatario:
    def test_sin_nif_la_clave_es_el_nombre(self, conn):
        assert _clave(conn, None, "Suministros Uno, S.A.") == "Suministros Uno, S.A."

    @pytest.mark.parametrize("mascara", ["****1234*", "A0843*356", "*"])
    def test_un_nif_enmascarado_no_es_un_nif_y_la_clave_es_el_nombre(self, conn, mascara):
        # DS9c-4: 87 adjudicatarios de enero y febrero de 2025 llevan la
        # máscara, y ningún lote la repite; pero dos máscaras iguales de dos
        # personas distintas son posibles, así que la máscara no identifica.
        assert _clave(conn, mascara, "Ana Pérez") == "Ana Pérez"

    def test_un_nif_es_la_clave_en_mayusculas(self, conn):
        # `upper` porque la fuente varía la caja (`0025` §(b)).
        assert _clave(conn, "a08435356", "Lo que sea") == "A08435356"
        assert _clave(conn, "A08435356", "Otro nombre") == "A08435356"

    def test_es_inmutable(self, conn):
        # Sin `IMMUTABLE` no puede ir en la expresión de un índice.
        (volatilidad,) = conn.execute(
            "SELECT provolatile FROM pg_proc WHERE proname = 'clave_adjudicatario'"
        ).fetchone()
        assert volatilidad == "i"


class TestUnContratoVigentePorAnuncioLoteYAdjudicatario:
    def test_dos_adjudicatarios_de_un_lote_conviven_vigentes(self, conn):
        _fila(conn, lote="1", nif_adjudicatario="A08435356")
        _fila(conn, lote="1", nif_adjudicatario="B46066361",
              adjudicatario_raw="Otra Empresa, S.L.")
        assert _vigentes(conn) == 2

    @pytest.mark.parametrize(
        "cambios",
        [
            {"nif_adjudicatario": "a08435356"},
            {"adjudicatario_raw": "SUMINISTROS FABRICADOS UNO SA"},
        ],
        ids=["otra_caja", "otro_nombre"],
    )
    def test_el_mismo_nif_choca_aunque_cambie_la_caja_o_el_nombre(self, conn, cambios):
        _fila(conn, lote="1")
        with pytest.raises(psycopg.errors.UniqueViolation) as exc:
            _fila(conn, lote="1", **cambios)
        assert exc.value.diag.constraint_name == "contrato_vigente_unico"

    def test_dos_mascaras_distintas_con_nombres_distintos_conviven(self, conn):
        _fila(conn, lote="1", nif_adjudicatario="****1234*", adjudicatario_raw="Ana Pérez")
        _fila(conn, lote="1", nif_adjudicatario="****5678*", adjudicatario_raw="Luis Gómez")
        assert _vigentes(conn) == 2

    def test_la_misma_mascara_con_dos_nombres_tambien_convive(self, conn):
        # La máscara no es un NIF: la clave es el nombre, y son dos.
        _fila(conn, lote="1", nif_adjudicatario="****1234*", adjudicatario_raw="Ana Pérez")
        _fila(conn, lote="1", nif_adjudicatario="****1234*", adjudicatario_raw="Luis Gómez")
        assert _vigentes(conn) == 2

    def test_sin_nif_el_mismo_nombre_choca(self, conn):
        _fila(conn, nif_adjudicatario=None, adjudicatario_raw="Ana Pérez")
        with pytest.raises(psycopg.errors.UniqueViolation) as exc:
            _fila(conn, nif_adjudicatario=None, adjudicatario_raw="Ana Pérez")
        assert exc.value.diag.constraint_name == "contrato_vigente_unico"

    def test_el_mismo_adjudicatario_en_dos_lotes_convive(self, conn):
        _fila(conn, lote="1")
        _fila(conn, lote="2")
        assert _vigentes(conn) == 2

    def test_el_indice_lleva_la_clave_y_sigue_siendo_parcial(self, conn):
        (definicion,) = conn.execute(
            "SELECT indexdef FROM pg_indexes WHERE indexname = 'contrato_vigente_unico'"
        ).fetchone()
        assert "UNIQUE" in definicion
        assert "clave_adjudicatario(nif_adjudicatario, adjudicatario_raw)" in definicion
        assert "COALESCE(lote, '-'::text)" in definicion
        assert "WHERE (valid_to IS NULL)" in definicion
