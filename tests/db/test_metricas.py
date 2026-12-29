"""Comportamiento de las ocho vistas de métrica
(`migraciones/0019_metricas.sql` y `0026_procedimiento.sql`, criterios
P7-C1..C3 del diseño `2026-09-23-unidad-p7-metricas-design.md` §3).

Casi todo sintético a propósito, sembrado con los ayudantes de
`tests/db/test_vistas.py` (INSERT directo en `concesion`/`contrato`/`entidad`;
`proyectar_convocantes`/`proyectar_organos` sólo dejan la fila de dimensión
que la vista necesita). Los importes son distintos entre sí para que una
suma equivocada no coincida por accidente, y cada clase lleva al menos una
lápida que no debe contar en nada.

La excepción es la fixtura del BOE entera (`tests/fixtures/boe/anuncios/`,
70 contratos desde S9d), parseada y guardada como en
`tests/db/test_contratos.py::TestLaFixturaEnteraEntra`: lo que se afirma de
ella se calcula de las filas guardadas en `contrato` (`_lotes_guardados`,
sin pasar por las vistas), o se dice de dónde sale.
"""

import glob
from datetime import datetime, timezone
from decimal import Decimal

import pytest

from boe_agent.db import contratos
from boe_agent.db.convocantes import proyectar_convocantes
from boe_agent.db.entidades import DerivaNifIdPersona, EntidadHundida, proyectar_entidades
from boe_agent.db.ficha import leer_ficha
from boe_agent.db.organos import proyectar_organos
from boe_agent.dominio.mascara import contiene_mascara
from boe_agent.parseo import anuncios
from boe_agent.parseo.anuncios import ContratoEnCuarentena
from tests.db.test_vistas import (
    ORGANO_DOS,
    ORGANO_UNO,
    _sembrar_cada_caso,
    _sembrar_concesiones,
    _sembrar_contratos,
    _sembrar_entidad,
    _todo,
)
from tests.apoyo.periodo import leer_con_periodo

pytestmark = pytest.mark.db


@pytest.fixture
def conn(conexion_migrada):
    return conexion_migrada


def _fila_unica(conn, consulta: str, parametros=()):
    filas = _todo(conn, consulta, parametros)
    assert len(filas) == 1, filas
    return filas[0]


def _lapida(conn, tabla: str, condicion: str) -> None:
    with conn.cursor() as cur:
        cur.execute(f"UPDATE {tabla} SET valid_to = now() WHERE {condicion}")


def _g(i: int, **cambios) -> dict:
    """Una concesión con identidad propia (`id`, hashes) a partir de `i`."""
    base = {
        "id": 910_000 + i,
        "cod_concesion": f"M{910_000 + i}",
        "content_hash": f"{910_000 + i:064x}",
        "fila_hash": f"{910_000 + i:064x}",
    }
    base.update(cambios)
    return base


class TestConcentracionPorConvocante:
    """**P7-C1.** Un convocante, tres beneficiarios {60, 30, 10}: uno con
    NIF y dos sin NIF con `id_persona` distinto. Clavar por NIF solo
    fundiría los dos `idp:` y daría 2 beneficiarios."""

    @pytest.fixture
    def sembrada(self, conn):
        _sembrar_concesiones(
            conn,
            [
                _g(0, nif_beneficiario="A08435356", id_persona=1001,
                   importe=Decimal("60"), ayuda_equivalente=Decimal("60")),
                _g(1, nif_beneficiario=None, id_persona=2002,
                   importe=Decimal("30"), ayuda_equivalente=Decimal("30")),
                _g(2, nif_beneficiario=None, id_persona=3003,
                   importe=Decimal("10"), ayuda_equivalente=Decimal("10")),
                # La lápida: un cuarto beneficiario que no debe existir.
                _g(3, nif_beneficiario="B96863766", id_persona=4004,
                   importe=Decimal("9000"), ayuda_equivalente=Decimal("9000")),
            ],
        )
        _lapida(conn, "concesion", "id = 910003")
        proyectar_convocantes(conn)
        conn.commit()
        return conn

    def test_la_fila_es_exacta(self, sembrada):
        fila = _fila_unica(
            sembrada,
            "SELECT libro, concesiones, beneficiarios, euros, euros_top1,"
            " euros_top3, hhi FROM v_metrica_concentracion_convocante",
        )
        assert fila == (
            "concesiones", 3, 3, Decimal("100"), Decimal("60"), Decimal("100"),
            Decimal("4600.00"),
        )

    def test_los_sin_nif_cuentan_por_id_persona(self, sembrada):
        claves = [
            c for (c,) in _todo(
                sembrada,
                "SELECT clave FROM v_metrica_dependencia_beneficiario ORDER BY clave",
            )
        ]
        assert claves == ["idp:2002", "idp:3003", "nif:A08435356"]

    def test_la_dependencia_del_beneficiario(self, sembrada):
        convocante = _todo(sembrada, "SELECT id FROM convocante")[0][0]
        fila = _fila_unica(
            sembrada,
            "SELECT libro, concesiones, convocantes, euros,"
            " euros_convocante_principal, convocante_principal"
            " FROM v_metrica_dependencia_beneficiario WHERE clave = 'nif:A08435356'",
        )
        assert fila == ("concesiones", 1, 1, Decimal("60"), Decimal("60"), convocante)


class TestLaDependenciaEligeAlPrincipal:
    def test_dos_convocantes_el_de_mas_dinero_es_el_principal(self, conn):
        _sembrar_concesiones(
            conn,
            [
                _g(0, nivel3="DG UNO", importe=Decimal("70"), ayuda_equivalente=Decimal("70")),
                _g(1, nivel3="DG DOS", importe=Decimal("25"), ayuda_equivalente=Decimal("25")),
                _g(2, nivel3="DG DOS", importe=Decimal("5"), ayuda_equivalente=Decimal("5")),
            ],
        )
        proyectar_convocantes(conn)
        uno = _todo(
            conn, "SELECT DISTINCT convocante_id FROM v_concesion_rollup WHERE nivel3 = 'DG UNO'"
        )[0][0]
        fila = _fila_unica(
            conn,
            "SELECT concesiones, convocantes, euros, euros_convocante_principal,"
            " convocante_principal FROM v_metrica_dependencia_beneficiario",
        )
        assert fila == (3, 2, Decimal("100"), Decimal("70"), uno)


class TestParesRepetidos:
    """**P7-C2.** `meses_distintos` cuenta meses de concesión, no filas."""

    def test_un_par_en_dos_meses_lee_dos(self, conn):
        _sembrar_concesiones(
            conn,
            [
                _g(0, fecha_concesion="2025-01-10", fecha_alta="2025-01-11"),
                _g(1, fecha_concesion="2025-01-20", fecha_alta="2025-01-21"),
                _g(2, fecha_concesion="2025-02-03", fecha_alta="2025-02-04"),
            ],
        )
        proyectar_convocantes(conn)
        fila = _fila_unica(
            conn,
            "SELECT libro, clave, concesiones, meses_distintos, euros"
            " FROM v_metrica_pares_repetidos",
        )
        assert fila == ("concesiones", "nif:Q2866001G", 3, 2, Decimal("300.00"))

    def test_un_par_en_un_mes_lee_uno(self, conn):
        _sembrar_concesiones(
            conn,
            [
                _g(0, fecha_concesion="2025-01-10", fecha_alta="2025-01-11"),
                _g(1, fecha_concesion="2025-01-20", fecha_alta="2025-01-21"),
                # La lápida en otro mes no abre un segundo mes.
                _g(2, fecha_concesion="2025-03-03", fecha_alta="2025-03-04"),
            ],
        )
        _lapida(conn, "concesion", "id = 910002")
        proyectar_convocantes(conn)
        fila = _fila_unica(
            conn, "SELECT concesiones, meses_distintos FROM v_metrica_pares_repetidos"
        )
        assert fila == (2, 1)


class TestComposicion:
    """**P7-C3.** Dinero en `ayuda_equivalente`; el eje `tipo_entidad` suma
    sólo las concesiones cuyo NIF tiene fila en `entidad`."""

    @pytest.fixture
    def sembrada(self, conn):
        _sembrar_entidad(conn, "B96863766", "EMPRESA CON TIPO", "empresa")
        _sembrar_concesiones(
            conn,
            [
                # PRÉSTAMO: `importe` 1.000, `ayuda_equivalente` 100.
                _g(0, nif_beneficiario="B96863766", instrumento=2,
                   instrumento_raw="PRESTAMO", importe=Decimal("1000"),
                   ayuda_equivalente=Decimal("100")),
                # Sin fila en `entidad`: fuera del eje de tipo, dentro de nivel1.
                _g(1, nif_beneficiario="A08435356", nivel1="LOCAL",
                   importe=Decimal("7"), ayuda_equivalente=Decimal("7")),
                # Lápida.
                _g(2, nif_beneficiario="B96863766", importe=Decimal("50000"),
                   ayuda_equivalente=Decimal("50000")),
            ],
        )
        _lapida(conn, "concesion", "id = 910002")
        conn.commit()
        return conn

    def _eje(self, conn, eje: str) -> dict:
        return {
            valor: (libro, filas, euros)
            for libro, valor, filas, euros in _todo(
                conn,
                "SELECT libro, valor, filas, euros FROM v_metrica_composicion"
                " WHERE eje = %s",
                (eje,),
            )
        }

    def test_el_instrumento_suma_ayuda_equivalente(self, sembrada):
        assert self._eje(sembrada, "instrumento")["2"] == (
            "concesiones", 1, Decimal("100"),
        )

    def test_tipo_entidad_solo_suma_las_unidas(self, sembrada):
        assert self._eje(sembrada, "tipo_entidad") == {
            "empresa": ("concesiones", 1, Decimal("100")),
        }

    def test_nivel1_incluye_la_que_no_tiene_entidad(self, sembrada):
        assert self._eje(sembrada, "nivel1") == {
            "ESTADO": ("concesiones", 1, Decimal("100")),
            "LOCAL": ("concesiones", 1, Decimal("7")),
        }

    def test_dominio_politica_de_contratos_sin_el_nulo(self, conn):
        _sembrar_contratos(
            conn,
            [
                {"nif_organo": "Q1111111A", "departamento_codigo": "ZZZZZ",
                 "importe_adjudicacion": Decimal("12.06")},
                {"nif_organo": "Q1111111A", "departamento_codigo": "ZZZZZ",
                 "importe_adjudicacion": Decimal("88888")},
            ],
        )
        _lapida(conn, "contrato", "documento_id = 'BOE-B-2025-9001'")
        proyectar_organos(conn)
        # Un comprador que `organo` no conoce: sembrado DESPUÉS de proyectar.
        _sembrar_contratos(
            conn,
            [{"documento_id": "BOE-B-2025-9500", "fila_hash": f"{9_500:064x}",
              "nif_organo": "Q9999999X", "importe_adjudicacion": Decimal("500")}],
        )
        # Su dominio es NULO y no entra; su compañera ya está en
        # `v_cobertura` ('comprador sin fila en organo'; el contrato sin
        # `nif_organo` tiene la suya, 'contrato sin comprador', en `0020`).
        assert self._eje(conn, "dominio_politica") == {
            "0": ("contratos", 1, Decimal("12.06")),
        }


class TestFinDeMes:
    def test_ultimo_dia_y_ultimos_tres(self, conn):
        dias = {1: "1", 29: "20", 30: "300", 31: "4000"}
        _sembrar_concesiones(
            conn,
            [
                _g(i, fecha_concesion=f"2025-01-{d:02d}", fecha_alta="2025-02-01",
                   importe=Decimal(e), ayuda_equivalente=Decimal(e))
                for i, (d, e) in enumerate(dias.items())
            ]
            + [
                # Lápida el día 31.
                _g(9, fecha_concesion="2025-01-31", fecha_alta="2025-02-01",
                   importe=Decimal("50000"), ayuda_equivalente=Decimal("50000")),
            ],
        )
        _lapida(conn, "concesion", "id = 910009")
        fila = _fila_unica(conn, "SELECT * FROM v_metrica_fin_de_mes")
        assert fila == (
            "concesiones", "2025-01", 4, Decimal("4321"), Decimal("4000"),
            Decimal("4320"),
        )

    def test_el_ultimo_dia_sale_del_mes_y_no_del_dato(self, conn):
        # Febrero sin concesiones el 28: el último día observado (27) no
        # es el último día del mes.
        _sembrar_concesiones(
            conn,
            [_g(0, fecha_concesion="2025-02-27", fecha_alta="2025-03-01",
                importe=Decimal("5"), ayuda_equivalente=Decimal("5"))],
        )
        fila = _fila_unica(
            conn,
            "SELECT euros_ultimo_dia, euros_ultimos_3_dias FROM v_metrica_fin_de_mes",
        )
        assert fila == (Decimal("0"), Decimal("5"))


class TestConcentracionPorOrgano:
    def test_el_enmascarado_no_es_un_adjudicatario(self, conn):
        _sembrar_contratos(
            conn,
            [
                {"nif_adjudicatario": "A08435356", "importe_adjudicacion": Decimal("300")},
                {"nif_adjudicatario": "B96863766", "importe_adjudicacion": Decimal("100")},
                {"nif_adjudicatario": "****6603*", "importe_adjudicacion": Decimal("50")},
                {"nif_adjudicatario": None, "importe_adjudicacion": Decimal("7")},
                {"nif_adjudicatario": "B96863766", "importe_adjudicacion": Decimal("99999")},
            ],
        )
        _lapida(conn, "contrato", "documento_id = 'BOE-B-2025-9004'")
        fila = _fila_unica(conn, "SELECT * FROM v_metrica_concentracion_organo")
        # hhi sobre lo que tiene clave: 0,75² + 0,25² = 0,625.
        # `euros_compartidos` (`0029`): cada contrato es su propio lote.
        assert fila == (
            "contratos", "Q2826000H", 4, 2, Decimal("457"), Decimal("57"),
            Decimal("300"), Decimal("6250.00"), Decimal("0"),
        )

    def test_el_organo_solo_con_enmascarados_no_tiene_top1(self, conn):
        # P7 (medido 2026-09-25, base de desarrollo: S2830149G). Con el
        # único adjudicatario enmascarado, `adjudicatarios` sale en 0 y
        # `euros_top1` en NULL -- `max(euros) FILTER (WHERE NOT sin_clave)`
        # sin ninguna fila que pase el filtro. `comandos/metricas.py` tiene
        # que imprimir ese NULL sin lanzar (tests/comandos/test_metricas.py,
        # TestCuotaSinNumerador).
        _sembrar_contratos(
            conn,
            [{"nif_adjudicatario": "****0891*", "importe_adjudicacion": Decimal("76047.78")}],
        )
        fila = _fila_unica(conn, "SELECT * FROM v_metrica_concentracion_organo")
        assert fila == (
            "contratos", "Q2826000H", 1, 0, Decimal("76047.78"), Decimal("76047.78"),
            None, None, Decimal("0"),
        )

    def test_un_nif_en_minusculas_es_el_mismo_adjudicatario(self, conn):
        # P7b-C1. El parser del BOE no pasa el NIF a mayúsculas (DF1-4):
        # `b96863766` es `B96863766`. Mutación: quitar `upper()` en `0025`
        # -> tres adjudicatarios y otro hhi.
        _sembrar_contratos(
            conn,
            [
                {"nif_adjudicatario": "A08435356", "importe_adjudicacion": Decimal("300")},
                {"nif_adjudicatario": "B96863766", "importe_adjudicacion": Decimal("100")},
                {"nif_adjudicatario": "b96863766", "importe_adjudicacion": Decimal("50")},
            ],
        )
        conn.commit()
        fila = _fila_unica(conn, "SELECT * FROM v_metrica_concentracion_organo")
        # hhi sobre {300, 150} de 450: (2/3)² + (1/3)² = 5/9 -> 5555.56.
        assert fila == (
            "contratos", "Q2826000H", 3, 2, Decimal("450"), Decimal("0"),
            Decimal("300"), Decimal("5555.56"), Decimal("0"),
        )


class TestSolapamiento:
    def test_un_nif_en_los_dos_libros_y_otro_en_uno(self, conn):
        _sembrar_entidad(conn, "A08435356", "EMPRESA EN LOS DOS", "empresa")
        _sembrar_concesiones(
            conn,
            [
                _g(0, nif_beneficiario="A08435356", importe=Decimal("40"),
                   ayuda_equivalente=Decimal("40")),
                _g(1, nif_beneficiario="A08435356", importe=Decimal("2"),
                   ayuda_equivalente=Decimal("2")),
                _g(2, nif_beneficiario="A08435356", importe=Decimal("70000"),
                   ayuda_equivalente=Decimal("70000")),
            ],
        )
        _lapida(conn, "concesion", "id = 910002")
        _sembrar_contratos(
            conn,
            [
                {"nif_adjudicatario": "A08435356", "importe_adjudicacion": Decimal("1000")},
                # Sólo en contratos: sin fila en `entidad`.
                {"nif_adjudicatario": "B96863766", "importe_adjudicacion": Decimal("5")},
            ],
        )
        conn.commit()
        assert _todo(conn, "SELECT * FROM v_metrica_solapamiento") == [
            ("contratos", "A08435356", 1, Decimal("1000"), 2, Decimal("42"), Decimal("0")),
        ]

    def test_un_nif_en_minusculas_en_el_boe_se_encuentra_con_su_entidad(self, conn):
        # P7b-C2. Mutación: quitar `upper()` del SELECT o del GROUP BY de
        # `0025` -> la fila minúscula no se une a `entidad` o sale aparte.
        # Desde `0046` (ALM-2) la vista no se une a `entidad`: la fila
        # minúscula tiene que unirse a la concesión del mismo NIF.
        _sembrar_entidad(conn, "A08435356", "EMPRESA EN LOS DOS", "empresa")
        _sembrar_concesiones(
            conn,
            [_g(0, nif_beneficiario="A08435356", importe=Decimal("40"),
                ayuda_equivalente=Decimal("40"))],
        )
        _sembrar_contratos(
            conn,
            [
                {"nif_adjudicatario": "A08435356", "importe_adjudicacion": Decimal("1000")},
                {"nif_adjudicatario": "a08435356", "importe_adjudicacion": Decimal("7")},
            ],
        )
        conn.commit()
        assert _todo(conn, "SELECT * FROM v_metrica_solapamiento") == [
            ("contratos", "A08435356", 2, Decimal("1007"), 1, Decimal("40"), Decimal("0")),
        ]


class TestSolapamientoExigeUnaConcesionVigente:
    """ALM-2 de la revisión local del 2026-11-13 (`0046`). `entidad` conserva la
    fila de un NIF cuyas concesiones desaparecen (`db/entidades.py`), y hasta
    `0046` la vista decidía "en los dos libros" uniéndose a `entidad`: sin
    periodo listaba ese NIF con 0 concesiones y 0 euros, y con periodo no. Diez
    concesiones de otro NIF mantienen la dimensión por encima de su guarda de
    merma cuando la de B84840685 se retira."""

    RETIRADO = "B84840685"

    @pytest.fixture
    def con_la_concesion_retirada(self, conn):
        _sembrar_concesiones(
            conn,
            [_g(i, nif_beneficiario="Q2866001G") for i in range(10)]
            + [_g(10, nif_beneficiario=self.RETIRADO, id_persona=4242,
                  importe=Decimal("1000"), ayuda_equivalente=Decimal("1000"))],
        )
        _sembrar_contratos(conn, [{"nif_adjudicatario": self.RETIRADO}])
        proyectar_entidades(conn)
        conn.commit()
        assert _todo(conn, "SELECT nif FROM v_metrica_solapamiento") == [(self.RETIRADO,)]
        _lapida(conn, "concesion", "id = 910010")
        with pytest.warns(EntidadHundida):
            proyectar_entidades(conn)
        conn.commit()
        return conn

    def test_entidad_conserva_la_fila(self, con_la_concesion_retirada):
        """La premisa: el NIF sigue en `entidad` sin ninguna concesión vigente."""
        assert _todo(con_la_concesion_retirada,
                     "SELECT clave FROM entidad WHERE nif = %s", (self.RETIRADO,)) == [
            (f"nif:{self.RETIRADO}",)]

    @pytest.mark.parametrize("periodo", (None, ("2025-01-01", "2026-01-01")), ids=str)
    def test_el_nif_no_sale(self, con_la_concesion_retirada, periodo):
        # Aquí y no arriba: `test_periodo` importa `_g` de este fichero.

        assert leer_con_periodo(con_la_concesion_retirada,
                     "SELECT * FROM v_metrica_solapamiento", periodo) == []


def _p(documento_id: str, lote, importe: str, codigo, texto, nif="A08435356") -> dict:
    """Una fila de `contrato` con su procedimiento. Las cuatro claves van en
    todas: `_sembrar_contratos` toma las columnas de la primera fila."""
    return {
        "documento_id": documento_id, "lote": lote,
        "importe_adjudicacion": Decimal(importe), "nif_adjudicatario": nif,
        "procedimiento_codigo": codigo, "procedimiento_raw": texto,
        "tipo_contrato_codigo": None, "tipo_contrato_raw": None,
    }


class TestMezclaDeProcedimientos:
    """S6b. Una fila por `procedimiento_codigo` y la NULA también; `anuncios`
    y `lotes`, nunca "contratos"; los textos publicados bajo un código, todos."""

    def test_cada_codigo_una_fila_y_la_nula_tambien(self, conn):
        _sembrar_contratos(
            conn,
            [
                _p("BOE-B-2025-9100", None, "1000.00", "1", "Abierto"),
                # Un anuncio con dos lotes: un anuncio, dos lotes.
                _p("BOE-B-2025-9101", "1", "700.00", "3", "Negociado sin publicidad"),
                _p("BOE-B-2025-9101", "2", "300.00", "3", "Negociado sin publicidad",
                   nif="****6603*"),
                _p("BOE-B-2025-9102", None, "50.00", None, None),
                # El mismo código con otra grafía, y un NIF que no llegó.
                _p("BOE-B-2025-9103", None, "20.00", "1", "ABIERTO", nif=None),
                # La lápida: no cuenta en nada.
                _p("BOE-B-2025-9104", None, "9000.00", "3", "Negociado sin publicidad"),
            ],
        )
        _lapida(conn, "contrato", "documento_id = 'BOE-B-2025-9104'")
        filas = _todo(
            conn, "SELECT * FROM v_metrica_procedimiento ORDER BY procedimiento_codigo"
        )
        assert [f[:2] + f[3:] for f in filas] == [
            ("contratos", "1", 2, 2, Decimal("1020.00"), Decimal("20.00")),
            ("contratos", "3", 1, 2, Decimal("1000.00"), Decimal("300.00")),
            ("contratos", None, 1, 1, Decimal("50.00"), Decimal("0")),
        ]
        # Los textos de un código, todos y sin elegir; el orden depende de la
        # intercalación, así que se comparan como conjunto.
        assert sorted(filas[0][2].split(" | ")) == sorted(["Abierto", "ABIERTO"])
        assert filas[1][2] == "Negociado sin publicidad"
        assert filas[2][2] is None

    def test_la_fixtura_entera_desde_el_parser(self, conn):
        # Del XML a la vista: los 70 contratos de la fixtura entera, y cada
        # cifra calculada de las filas guardadas, lote a lote. 2696 no
        # publica procedimiento: sus cinco lotes van a la fila nula, una vez
        # cada uno, y no sus 35 adjudicatarios.
        # 70 = los 30 de la captura de la unidad 7 + los 35 de 2696 + los 3
        # de 1075 + los 2 de 385 (`TestLaFixturaEnteraEntra`).
        assert _guardar_la_fixtura_entera(conn) == 70
        esperadas = {}
        for (documento_id, _lote), lote in _lotes_guardados(conn).items():
            fila = esperadas.setdefault(
                lote["procedimiento"],
                {"anuncios": set(), "textos": set(), "lotes": 0,
                 "euros": Decimal("0"), "sin_clave": Decimal("0")},
            )
            fila["anuncios"].add(documento_id)
            fila["textos"] |= lote["textos"]
            fila["lotes"] += 1
            fila["euros"] += max(lote["importes"])
            if all(lote["sin_clave"]):
                fila["sin_clave"] += max(lote["importes"])
        servidas = _todo(conn, "SELECT * FROM v_metrica_procedimiento")
        assert len(servidas) == len(esperadas)
        for libro, codigo, textos, n_anuncios, lotes, euros, sin_clave in servidas:
            esperada = esperadas[codigo]
            assert (libro, n_anuncios, lotes, euros, sin_clave) == (
                "contratos", len(esperada["anuncios"]), esperada["lotes"],
                esperada["euros"], esperada["sin_clave"],
            ), codigo
            assert set(textos.split(" | ") if textos else ()) == esperada["textos"], codigo
        # Los lotes son menos que los contratos: los de 2696, 1075 lote 1 y
        # 385 comparten techo.
        assert sum(f[4] for f in servidas) < 70
        # Y la cifra exacta, derivada de las filas guardadas. El bucle de arriba
        # ya casa los lotes de cada fila, así que esto no detecta nada nuevo: es
        # la suma escrita como lo que es, para que la desigualdad no parezca la
        # única comprobación.
        assert sum(f[4] for f in servidas) == len(_lotes_guardados(conn))


def _guardar_la_fixtura_entera(conn) -> int:
    """Parsea y guarda todos los anuncios de `tests/fixtures/boe/anuncios/`,
    como `TestLaFixturaEnteraEntra`; devuelve cuántos contratos guardó.

    Por qué el directorio y no la captura de la unidad 7: con el grano de
    `0029` cada adjudicatario de un lote es su propio contrato vigente, así
    que 2696 y 1075 ya no se pisan, y son los únicos anuncios reales con un
    lote compartido."""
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
            contratos.guardar_contrato(
                conn, contrato, source_url="https://www.boe.es/x",
                fetched_at=datetime(2025, 3, 12, tzinfo=timezone.utc),
            )
            guardados += 1
    conn.commit()
    return guardados


def _lotes_guardados(conn) -> dict:
    """El oráculo: cada lote vigente, leído de `contrato` y no de una vista.

    Por qué: una cifra de la fixtura no se copia de una corrida; se recalcula
    aquí con Python, y la máscara con `dominio.mascara.contiene_mascara`, la
    misma regla que `LIKE '%*%'` sin ser su copia en SQL."""
    lotes: dict = {}
    for documento_id, lote, nif, importe, codigo, texto, organo in _todo(
        conn,
        "SELECT documento_id, coalesce(lote, '-'), nif_adjudicatario,"
        "       importe_adjudicacion, procedimiento_codigo, procedimiento_raw, nif_organo"
        "  FROM contrato WHERE valid_to IS NULL",
    ):
        actual = lotes.setdefault(
            (documento_id, lote),
            {"importes": [], "sin_clave": [], "procedimiento": codigo, "textos": set(),
             "organo": organo},
        )
        actual["importes"].append(importe)
        actual["sin_clave"].append(nif is None or contiene_mascara(nif))
        if texto is not None:
            actual["textos"].add(texto)
    return lotes


def _particion(lotes) -> dict:
    """Las cuatro partes del dinero (diseño §2.2), por órgano, de los lotes
    del oráculo: `propio` (lotes de un adjudicatario con clave), `sin_clave`
    (lotes sin ninguna clave), `compartido` (el resto de los lotes de varios)
    y `total`, cada lote por su mayor importe vigente.

    Por qué en Python: es la partición escrita otra vez, desde las filas de
    `contrato`, para que la de las vistas tenga contra qué compararse."""
    partes: dict = {}
    for lote in lotes.values():
        organo = partes.setdefault(
            lote["organo"],
            {"propio": Decimal("0"), "sin_clave": Decimal("0"),
             "compartido": Decimal("0"), "total": Decimal("0")},
        )
        importe = max(lote["importes"])
        organo["total"] += importe
        if all(lote["sin_clave"]):
            organo["sin_clave"] += importe
        elif len(lote["importes"]) > 1:
            organo["compartido"] += importe
        else:
            organo["propio"] += importe
    return partes


class TestElDineroDeUnLoteCompartidoCuentaUnaVez:
    """S9c (diseño §2.2): el dinero de un lote con varios adjudicatarios
    cuenta una vez, y se parte en propio + sin clave + compartido = total.
    Sobre los diez lotes de `tests/db/test_vistas.py::_sembrar_cada_caso`
    (su docstring da el reparto) y sobre la fixtura entera."""

    def test_la_concentracion_por_organo(self, conn):
        # Órgano uno: 13 filas vigentes (la versión cerrada de GAMMA no);
        # dos adjudicatarios con clave, A y B (las máscaras no). `euros_top1`
        # es el dinero propio de A (8101, 1.000; 8105 lote 1, 0); B no tiene
        # lote propio en este órgano, y su propio es 0. El HHI es sobre el
        # dinero propio: (1000/1000)² = 1. Órgano dos: un adjudicatario con
        # clave, B, propio 300 (8106) y compartido 800 (8107, representado
        # por su máscara: no es `sin clave`).
        _sembrar_cada_caso(conn)
        assert _todo(
            conn, "SELECT * FROM v_metrica_concentracion_organo ORDER BY nif_organo"
        ) == [
            ("contratos", ORGANO_UNO, 13, 2, Decimal("1890.00"), Decimal("140.00"),
             Decimal("1000.00"), Decimal("10000.00"), Decimal("750.00")),
            ("contratos", ORGANO_DOS, 3, 1, Decimal("1100.00"), Decimal("0"),
             Decimal("300.00"), Decimal("10000.00"), Decimal("800.00")),
        ]

    def test_propio_mas_sin_clave_mas_compartido_es_el_total(self, conn):
        _sembrar_cada_caso(conn)
        propio = dict(_todo(
            conn,
            "SELECT nif_organo, sum(importe_propio) FILTER (WHERE NOT adjudicatario_sin_clave)"
            "  FROM v_adjudicacion GROUP BY nif_organo",
        ))
        assert propio == {ORGANO_UNO: Decimal("1000.00"), ORGANO_DOS: Decimal("300.00")}
        filas = _todo(
            conn,
            "SELECT nif_organo, euros, euros_sin_clave, euros_compartidos"
            "  FROM v_metrica_concentracion_organo",
        )
        for organo, total, sin_clave, compartidos in filas:
            assert propio[organo] + sin_clave + compartidos == total, organo
        # En todo: 1.300 + 140 + 1.550 = 2.990.
        assert (
            sum(propio.values()), sum(f[2] for f in filas), sum(f[3] for f in filas),
            sum(f[1] for f in filas),
        ) == (Decimal("1300.00"), Decimal("140.00"), Decimal("1550.00"), Decimal("2990.00"))

    def test_la_mezcla_de_procedimientos_cuenta_lotes(self, conn):
        # Código 1: 8101 y 8106 (sin lotes, uno cada uno), 8102 (dos), 8105
        # (dos): seis lotes de cuatro anuncios; 1.000 + 70 + 30 + 0 + 0 +
        # 300. Código 3: 8103 (dos) y 8107: 500 + 250 + 800. Nulo: 8104, un
        # lote de dos adjudicatarios sin clave.
        _sembrar_cada_caso(conn)
        filas = _todo(
            conn, "SELECT * FROM v_metrica_procedimiento ORDER BY procedimiento_codigo"
        )
        assert [f[:2] + f[3:] for f in filas] == [
            ("contratos", "1", 4, 6, Decimal("1400.00"), Decimal("100.00")),
            ("contratos", "3", 2, 3, Decimal("1550.00"), Decimal("0")),
            ("contratos", None, 1, 1, Decimal("40.00"), Decimal("40.00")),
        ]

    def test_el_solapamiento_lleva_cada_lote_compartido_una_vez(self, conn):
        # A: cinco filas; propio 1.000 + 0; compartidos 500 + 250 + 0, cada
        # lote por su importe de lote. B: cinco filas; propio 300;
        # compartidos 500 + 250 (no sus 200) + 0 + 800. Desde `0046` (ALM-2)
        # un NIF sale sólo con una concesión vigente: una para cada uno.
        _sembrar_concesiones(conn, [
            _g(0, nif_beneficiario="A08435356", importe=Decimal("40"),
               ayuda_equivalente=Decimal("40")),
            _g(1, nif_beneficiario="B96863766", importe=Decimal("7"),
               ayuda_equivalente=Decimal("7")),
        ])
        _sembrar_cada_caso(conn)
        conn.commit()
        assert _todo(conn, "SELECT * FROM v_metrica_solapamiento ORDER BY nif") == [
            ("contratos", "A08435356", 5, Decimal("1000.00"), 1, Decimal("40"),
             Decimal("750.00")),
            ("contratos", "B96863766", 5, Decimal("300.00"), 1, Decimal("7"),
             Decimal("1550.00")),
        ]

    def test_la_composicion_por_dominio_suma_cada_lote_una_vez(self, conn):
        # El órgano dos lleva un departamento sin mapear (`0`).
        _sembrar_cada_caso(conn)
        proyectar_organos(conn)
        (dominio_uno,) = _todo(
            conn, "SELECT dominio_politica FROM organo WHERE nif_organo = %s", (ORGANO_UNO,)
        )[0]
        assert dominio_uno not in (None, 0)
        assert {
            valor: (filas, euros)
            for valor, filas, euros in _todo(
                conn,
                "SELECT valor, filas, euros FROM v_metrica_composicion"
                " WHERE libro = 'contratos' AND eje = 'dominio_politica'",
            )
        } == {
            str(dominio_uno): (13, Decimal("1890.00")),
            "0": (3, Decimal("1100.00")),
        }

    def test_en_la_fixtura_entera(self, conn):
        _guardar_la_fixtura_entera(conn)
        partes = _particion(_lotes_guardados(conn))
        servidas = {
            organo: (total, sin_clave, compartidos)
            for organo, total, sin_clave, compartidos in _todo(
                conn,
                "SELECT nif_organo, euros, euros_sin_clave, euros_compartidos"
                "  FROM v_metrica_concentracion_organo",
            )
        }
        assert set(servidas) == {o for o in partes if o is not None}
        for organo, (total, sin_clave, compartidos) in servidas.items():
            parte = partes[organo]
            assert (total, sin_clave, compartidos) == (
                parte["total"], parte["sin_clave"], parte["compartido"],
            ), organo
            assert parte["propio"] + sin_clave + compartidos == total, organo
        # En todo, contra `v_cobertura`.
        todo = {k: sum(p[k] for p in partes.values()) for k in
                ("propio", "sin_clave", "compartido", "total")}
        assert todo["propio"] + todo["sin_clave"] + todo["compartido"] == todo["total"]
        for figura, numerador in (("dinero sin clave", todo["sin_clave"]),
                                  ("dinero en lotes compartidos", todo["compartido"])):
            assert _todo(
                conn,
                "SELECT numerador, denominador FROM v_cobertura"
                " WHERE libro = 'contratos' AND figura = %s",
                (figura,),
            ) == [(numerador, todo["total"])], figura
        # Y lo que el BOE imprime en 2696: cinco techos de lote, uno por lote
        # (91.200.000 + 37.920.000 + 49.440.000 + 28.800.000 + 9.600.000), no
        # uno por adjudicatario; y 1075 lote 1, el mayor de sus dos importes
        # (26.174.725 y 26.255.000, diseño §1).
        assert _todo(
            conn,
            "SELECT documento_id, sum(importe_lote) FILTER (WHERE representa_al_lote)"
            "  FROM v_adjudicacion"
            " WHERE (documento_id = 'BOE-B-2025-1075' AND lote = '1')"
            "    OR documento_id = 'BOE-B-2025-2696'"
            " GROUP BY documento_id ORDER BY documento_id",
        ) == [
            ("BOE-B-2025-1075", Decimal("26255000.00")),
            ("BOE-B-2025-2696", Decimal("216960000.00")),
        ]


class TestElReceptorEsElDeEntidad:
    """ALM-3 de la revisión local del 2026-11-13 (`0046`). Una concesión sin NIF
    cuyo `idPersona` tiene NIF en otra concesión vigente es de ese NIF en
    `entidad` (`db/entidades.py::_resolver`) y en la ficha; hasta `0046` las
    métricas la clavaban por su `idPersona` y partían una organización en dos.
    G28197564 recibe 100 con NIF y 50 sin él, las dos con `idPersona` 4242, del
    mismo convocante."""

    NIF = "G28197564"

    @pytest.fixture
    def partida(self, conn):
        _sembrar_concesiones(conn, [
            _g(0, nif_beneficiario=self.NIF, id_persona=4242,
               importe=Decimal("100"), ayuda_equivalente=Decimal("100")),
            _g(1, nif_beneficiario=None, id_persona=4242,
               importe=Decimal("50"), ayuda_equivalente=Decimal("50")),
        ])
        proyectar_convocantes(conn)
        proyectar_entidades(conn)
        conn.commit()
        return conn

    def test_la_dependencia_da_una_fila_al_nif(self, partida):
        assert _todo(partida, "SELECT clave, concesiones, euros"
                              " FROM v_metrica_dependencia_beneficiario") == [
            (f"nif:{self.NIF}", 2, Decimal("150"))]

    def test_como_la_ficha(self, partida):
        f = leer_ficha(partida, f"nif:{self.NIF}")
        assert (f.concesiones.n, f.concesiones.ayuda_equivalente) == (2, Decimal("150"))

    def test_la_concentracion_cuenta_un_beneficiario(self, partida):
        assert _fila_unica(partida, "SELECT beneficiarios, euros, euros_top1"
                                    " FROM v_metrica_concentracion_convocante") == (
            1, Decimal("150"), Decimal("150"))

    def test_los_pares_dan_un_par(self, partida):
        assert _todo(partida, "SELECT clave, concesiones, euros"
                              " FROM v_metrica_pares_repetidos") == [
            (f"nif:{self.NIF}", 2, Decimal("150"))]

    def test_el_solapamiento_cuenta_las_dos(self, partida):
        _sembrar_contratos(partida, [{"nif_adjudicatario": self.NIF}])
        partida.commit()
        assert _todo(partida, "SELECT nif, concesiones, euros_concesiones"
                              " FROM v_metrica_solapamiento") == [
            (self.NIF, 2, Decimal("150"))]


class TestLaClaveEsLaDeLaDimension:
    """La regla de `v_concesion_clave` (`0046`) y la de `_resolver` en Python,
    sobre las mismas filas: cada clave de `entidad` tiene en la vista tantas
    concesiones vigentes como suman sus `veces`. Cada rama de la regla tiene su
    fila: con NIF propio; sin NIF, del menor NIF visto con su `idPersona`; sin
    NIF y sin ninguna concesión vigente con NIF, del NIF que `entidad` guardaba
    para su `idPersona`; y sin ninguno, `idp:`."""

    @pytest.fixture
    def con_cada_rama(self, conn):
        _sembrar_concesiones(conn, [
            # El menor de dos NIF con el mismo `idPersona`.
            _g(0, nif_beneficiario="B96863766", id_persona=5001),
            _g(1, nif_beneficiario="A08435356", id_persona=5001),
            _g(2, nif_beneficiario=None, id_persona=5001),
            # El NIF que sólo `entidad` guarda: su concesión con NIF se retira.
            _g(3, nif_beneficiario="Q2866001G", id_persona=5002),
            _g(4, nif_beneficiario=None, id_persona=5002),
            _g(5, nif_beneficiario=None, id_persona=5002),
            # Sin ninguno.
            _g(6, nif_beneficiario=None, id_persona=5003),
            # Lastre, para que la retirada no hunda la dimensión.
            *(_g(10 + i, nif_beneficiario="G28197564", id_persona=5004) for i in range(10)),
        ])
        # Dos NIF con el `idPersona` 5001: `entidad` avisa y da el `idPersona`
        # al menor. La regla de la clave no cambia por eso.
        with pytest.warns(DerivaNifIdPersona):
            proyectar_entidades(conn)
        conn.commit()
        _lapida(conn, "concesion", "id = 910003")
        with pytest.warns(EntidadHundida), pytest.warns(DerivaNifIdPersona):
            proyectar_entidades(conn)
        conn.commit()
        return conn

    def test_cada_clave_cuenta_sus_veces(self, con_cada_rama):
        en_la_vista = dict(_todo(
            con_cada_rama, "SELECT clave, count(*) FROM v_concesion_clave GROUP BY clave"))
        veces = dict(_todo(
            con_cada_rama,
            "SELECT entidad_clave, sum(veces) FROM entidad_nombre WHERE veces > 0"
            " GROUP BY entidad_clave"))
        assert en_la_vista == veces == {
            "nif:A08435356": 2, "nif:B96863766": 1, "nif:Q2866001G": 2,
            "idp:5003": 1, "nif:G28197564": 10,
        }


def _indices_del_plan(plan: dict) -> set[str]:
    """Los índices que lee cualquier nodo de `plan`, `InitPlan` y `SubPlan` incluidos."""
    nombres = {plan["Index Name"]} if "Index Name" in plan else set()
    for hijo in plan.get("Plans", []):
        nombres |= _indices_del_plan(hijo)
    return nombres


class TestLaBusquedaLeePorSusIndices:
    """La tabla de búsqueda de `v_concesion_clave` (`0046` (c)) lee las vigentes
    sin NIF y, por cada uno de sus `idPersona`, el menor NIF de las vigentes con
    NIF, por los dos índices parciales que crea `0046`. Sin el segundo, el `min`
    de cada `idPersona` es una lectura entera de `concesion`. 3.000 concesiones de
    300 `idPersona` con NIF y 30 sin NIF, y `ANALYZE`, para que el planificador
    elija por sus estimaciones."""

    @pytest.fixture
    def sembrada(self, conn):
        _sembrar_concesiones(conn, [
            _g(i, nif_beneficiario=f"A{i % 300:08d}", id_persona=7000 + i % 300)
            for i in range(3_000)
        ] + [
            _g(3_000 + i, nif_beneficiario=None, id_persona=7000 + i)
            for i in range(30)
        ])
        conn.commit()
        conn.execute("ANALYZE concesion")
        return conn

    def test_lee_por_los_dos_indices_parciales(self, sembrada):
        try:
            sembrada.execute("SET LOCAL jit = off")
            fila = sembrada.execute(
                "EXPLAIN (FORMAT JSON) SELECT * FROM v_concesion_clave").fetchone()
        finally:
            sembrada.rollback()
        assert fila is not None
        assert {"concesion_id_persona_sin_nif_actual_idx",
                "concesion_id_persona_con_nif_actual_idx"} <= _indices_del_plan(fila[0][0]["Plan"])
