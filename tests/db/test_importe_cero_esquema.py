"""Lo que `migraciones/0028_importe_cero.sql` cambia, contra una base con
todas las migraciones (unidad S9b, diseño
`docs/superpowers/specs/2026-09-30-unidad-s9b-importe-cero-design.md`, §2.1).

- **un lote a 0,00 euros entra**: es lo que el BOE publica (42 de 1.648
  contratos de enero y febrero de 2025), no un error del parser (lo prueba
  por el camino de escritura real `test_contratos.py::…::test_un_importe_de_cero_se_guarda`,
  y aquí `TestLaCompaneraDelCero` siembra lotes a cero);
- **un céntimo negativo sigue sin entrar**, y la guarda que salta es
  `contrato_importe_no_negativo` (el negativo entero, `NaN` e `Infinity`
  los prueba `test_contratos_esquema.py`; que `contrato_importe_positivo`
  ya no exista lo dice su barrido de restricciones clasificadas);
- **`contrato_incoherente` es un invariante de cuarentena admitido, y el
  conjunto sigue cerrado**;
- **`v_cobertura` nombra los lotes a 0,00**: numerador, los vigentes a cero;
  denominador, los vigentes. Desde `0029` (S9c) cuenta lotes y no filas
  (un lote de varios adjudicatarios es un lote), y su población se llama
  "lotes vigentes"; aquí cada anuncio es un lote de una fila, así que las
  cuentas no cambian.

Los INSERT son crudos, como en `test_contratos_esquema.py`, cuyos
ayudantes se reutilizan: lo que se prueba es el esquema, no
`db/contratos.py`.
"""

from __future__ import annotations

import re
from decimal import Decimal

import psycopg
import pytest

from boe_agent.db.migraciones import DIRECTORIO_POR_DEFECTO, aplicar
from tests.db.test_contratos_esquema import _anclar, _cuarentena, _fila
from tests.db.test_vistas import _sembrar_contratos

pytestmark = pytest.mark.db


@pytest.fixture
def conn(conexion_bd):
    aplicar(conexion_bd, DIRECTORIO_POR_DEFECTO)
    return conexion_bd


class TestElImporte:
    def test_lo_que_no_es_un_importe_no_negativo_no_entra(self, conn):
        # El céntimo negativo, la frontera de `>= 0`. El negativo entero,
        # `NaN` e `Infinity` los rechaza `test_contratos_esquema.py`.
        with pytest.raises(psycopg.errors.CheckViolation) as exc:
            _fila(conn, importe_adjudicacion="-0.01")
        assert exc.value.diag.constraint_name == "contrato_importe_no_negativo"


class TestElInvariante:
    def test_contrato_incoherente_entra(self, conn):
        _anclar(conn)
        _cuarentena(conn, invariante="contrato_incoherente")
        with conn.cursor() as cur:
            cur.execute("SELECT invariante FROM contrato_cuarentena")
            assert cur.fetchall() == [("contrato_incoherente",)]

    @pytest.mark.parametrize(
        "invariante", ["xml_ilegible", "sin_adjudicatarios", "sin_importe"]
    )
    def test_los_tres_de_antes_siguen_entrando(self, conn, invariante):
        _anclar(conn)
        _cuarentena(conn, invariante=invariante)

    def test_el_conjunto_sigue_cerrado(self, conn):
        _anclar(conn)
        with pytest.raises(psycopg.errors.CheckViolation) as exc:
            _cuarentena(conn, invariante="otra_cosa")
        assert (
            exc.value.diag.constraint_name == "contrato_cuarentena_invariante_conocido"
        )

    def test_el_conjunto_es_exactamente_los_cuatro_que_escribe_el_parser(self, conn):
        # Rechazar `otra_cosa` no dice que no haya un quinto valor admitido:
        # con `'invariante_extra'` añadido a la CHECK la tanda entera seguía
        # verde (segunda verificación de los borrados de la ronda 2 de la
        # poda, 2026-10-14). Se lee la CHECK vigente en el catálogo; los
        # cuatro son los que `parseo/anuncios.py` escribe.
        with conn.cursor() as cur:
            cur.execute(
                "SELECT pg_get_constraintdef(oid) FROM pg_constraint"
                " WHERE conname = 'contrato_cuarentena_invariante_conocido'"
            )
            (definicion,) = cur.fetchone()
        assert set(re.findall(r"'([^']*)'", definicion)) == {
            "xml_ilegible",
            "sin_adjudicatarios",
            "sin_importe",
            "contrato_incoherente",
        }, definicion


class TestLaCompaneraDelCero:
    def _par(self, conn):
        with conn.cursor() as cur:
            cur.execute(
                "SELECT numerador, denominador, poblacion FROM v_cobertura"
                " WHERE libro = 'contratos'"
                "   AND figura = 'lote adjudicado en 0,00 euros'"
                "   AND ventana IS NULL"
            )
            return cur.fetchall()

    def test_cuenta_los_lotes_vigentes_a_cero_sobre_los_vigentes(self, conn):
        # Uno a cero y dos por encima, vigentes; y un cuarto a cero con su
        # versión cerrada, que no cuenta ni arriba ni abajo.
        _sembrar_contratos(
            conn,
            [
                {"documento_id": "BOE-B-2025-7401", "importe_adjudicacion": Decimal("0.00")},
                {"documento_id": "BOE-B-2025-7402", "importe_adjudicacion": Decimal("0.01")},
                {"documento_id": "BOE-B-2025-7403", "importe_adjudicacion": Decimal("4526.60")},
                {"documento_id": "BOE-B-2025-7404", "importe_adjudicacion": Decimal("0.00")},
            ],
        )
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE contrato SET valid_to = now() WHERE documento_id = 'BOE-B-2025-7404'"
            )
        assert self._par(conn) == [
            (Decimal("1"), Decimal("3"), "lotes vigentes"),
        ]

    def test_sin_contratos_la_fila_esta_y_da_cero_sobre_cero(self, conn):
        assert self._par(conn) == [
            (Decimal("0"), Decimal("0"), "lotes vigentes"),
        ]
