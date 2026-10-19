"""Las tres métricas de contratos de A5 (`migraciones/0035_metricas_contratos.sql`,
diseño `docs/superpowers/specs/2026-10-17-unidad-a5-metricas-contratos-design.md`
§4): el top-3 del órgano, la dependencia del adjudicatario y los pares
órgano→adjudicatario.

Sintético, sembrado con los ayudantes de `tests/db/test_vistas.py` y con el día
del BOE de cada anuncio en `l0_documentos` (`tests/db/test_periodo.py::_anunciar`).
Las cifras esperadas se derivan a mano en el docstring de `sembrada`; los
importes son distintos entre sí para que una suma equivocada no cuadre por azar.
"""

import shutil
from decimal import Decimal

import pytest
from psycopg import sql

from boe_agent.db.conexion import conectar
from boe_agent.db.migraciones import DIRECTORIO_POR_DEFECTO, aplicar
from boe_agent.pregunta import esquema
from tests.apoyo.base_demo import (
    ROLES_SQL,
    RELACIONES_DE_0039,
    VISTAS_DE_0038,
    aplicar_roles,
    dsn_de_rol,
    roles_sin,
)
from tests.db.test_periodo import ENERO, FEBRERO, _anunciar
from tests.db.test_vistas import ORGANO_DOS, ORGANO_UNO, _sembrar_contratos

pytestmark = pytest.mark.db

#: Las tres vistas de `0035`.
NUEVAS = (
    "v_metrica_concentracion_organo_top3",
    "v_metrica_dependencia_adjudicatario",
    "v_metrica_pares_organo_adjudicatario",
)

#: Un tercer órgano, sin ningún adjudicatario con clave.
ORGANO_TRES = "S2830149G"

A = "A08435356"
B = "B96863766"
C = "B12345674"
G = "G28197564"
H = "B84840685"

#: `(documento, lote, NIF, nombre, importe, órgano, día del BOE)`. El reparto,
#: en el docstring de `sembrada`.
FILAS = (
    ("BOE-B-2025-9201", None, A, "ALFA, S.A.", "500.00", ORGANO_UNO, "2025-01-10"),
    ("BOE-B-2025-9202", None, B, "BETA, S.L.", "300.00", ORGANO_UNO, "2025-01-11"),
    ("BOE-B-2025-9203", "1", G, "GE, S.A.", "120.00", ORGANO_UNO, "2025-01-12"),
    # El mismo adjudicatario en minúsculas, en otro lote del mismo anuncio.
    ("BOE-B-2025-9203", "2", G.lower(), "GE, S.A.", "80.00", ORGANO_UNO, "2025-01-12"),
    ("BOE-B-2025-9204", None, C, "CE, S.L.", "200.00", ORGANO_UNO, "2025-01-13"),
    ("BOE-B-2025-9205", None, "****6603*", "PERSONA ENMASCARADA", "70.00", ORGANO_UNO,
     "2025-01-14"),
    # Un lote de tres adjudicatarios con clave, el mismo techo.
    ("BOE-B-2025-9206", "1", A, "ALFA, S.A.", "1000.00", ORGANO_UNO, "2025-01-15"),
    ("BOE-B-2025-9206", "1", B, "BETA, S.L.", "1000.00", ORGANO_UNO, "2025-01-15"),
    ("BOE-B-2025-9206", "1", H, "HACHE, S.L.", "1000.00", ORGANO_UNO, "2025-01-15"),
    ("BOE-B-2025-9207", None, A, "ALFA, S.A.", "500.00", ORGANO_DOS, "2025-01-16"),
    ("BOE-B-2025-9208", None, B, "BETA, S.L.", "400.00", ORGANO_DOS, "2025-02-03"),
    ("BOE-B-2025-9209", None, B, "BETA, S.L.", "50.00", ORGANO_UNO, "2025-02-04"),
    ("BOE-B-2025-9210", None, None, "PERSONA SIN NIF", "76.00", ORGANO_TRES, "2025-01-17"),
    # Un contrato de A sin comprador: no entra en ninguna de las tres.
    ("BOE-B-2025-9211", None, A, "ALFA, S.A.", "33.00", None, "2025-01-18"),
    # La lápida: no cuenta en nada.
    ("BOE-B-2025-9299", None, A, "ALFA, S.A.", "99999.00", ORGANO_UNO, "2025-02-05"),
)


@pytest.fixture
def conn(conexion_migrada):
    return conexion_migrada


def _contrato(i: int, documento_id, lote, nif, nombre, importe, organo) -> dict:
    """Una fila de `contrato` con las mismas claves en todas (`_sembrar_contratos`
    toma las columnas de la primera)."""
    return {
        "documento_id": documento_id, "lote": lote, "nif_adjudicatario": nif,
        "adjudicatario_raw": nombre, "importe_adjudicacion": Decimal(importe),
        "nif_organo": organo, "fila_hash": f"{92_000 + i:064x}",
    }


def _leer(conn, consulta: str, periodo: tuple[str, str] | None = None) -> list:
    """Como `tests/db/test_periodo.py::_leer`: una transacción propia, el
    periodo con `SET LOCAL`, deshecha al final."""
    try:
        if periodo is not None:
            desde, hasta = periodo
            conn.execute(sql.SQL("SET LOCAL boe.periodo_desde = {}").format(sql.Literal(desde)))
            conn.execute(sql.SQL("SET LOCAL boe.periodo_hasta = {}").format(sql.Literal(hasta)))
        return conn.execute(consulta).fetchall()
    finally:
        conn.rollback()


@pytest.fixture
def sembrada(conn):
    """Las filas de `FILAS`, cada anuncio con su día en L0, y la lápida cerrada.

    Órgano uno (Q2826000H). Dinero de lotes: 500 + 300 + 120 + 80 + 200 + 70
    (máscara) + 1.000 (9206, una vez) + 50 = 2.320. Propio por adjudicatario con
    clave: A 500 (9206 es compartido: 0), B 300 + 50 = 350, G 120 + 80 = 200, C
    200, H 0. Cinco adjudicatarios con clave; top-3 = 500 + 350 + 200 = 1.050
    (G y C empatan en 200 por el tercer puesto: entra uno, nunca los dos, o
    serían 1.250).

    Órgano dos (S2801213F): A 500, B 400; 900, top-3 900 (sólo hay dos).
    Órgano tres (S2830149G): un contrato sin NIF de 76: 0 adjudicatarios, top-3
    nulo. 9211 (A, 33, sin `nif_organo`) no está en ninguna vista.

    Por adjudicatario: A, 3 contratos (9201, 9206, 9207) en 2 órganos, propio
    500 + 500, el principal empata y va el `nif_organo` menor, Q2826000H;
    compartido 1.000. B, 4 contratos (9202, 9206, 9209, 9208), propio 350 + 400,
    principal S2801213F (el dinero manda, no el NIF); compartido 1.000. C, 1,
    200. G, 2 (los dos lotes de 9203), 200. H, 1, sólo el lote compartido:
    propio 0, compartido 1.000, y ningún órgano principal (nulo), porque
    ninguno le da dinero propio.

    Enero: todo menos 9208, 9209 y la lápida. Febrero: 9208 y 9209."""
    _sembrar_contratos(conn, [_contrato(i, *fila[:-1]) for i, fila in enumerate(FILAS)])
    for documento_id, dia in dict((f[0], f[-1]) for f in FILAS).items():
        _anunciar(conn, documento_id, dia)
    conn.execute("UPDATE contrato SET valid_to = now() WHERE documento_id = 'BOE-B-2025-9299'")
    conn.commit()
    return conn


class TestElTop3DelOrgano:
    CONSULTA = "SELECT * FROM v_metrica_concentracion_organo_top3 ORDER BY nif_organo"

    def test_las_filas_son_exactas(self, sembrada):
        assert _leer(sembrada, self.CONSULTA) == [
            ("contratos", ORGANO_UNO, 5, Decimal("2320.00"), Decimal("1050.00")),
            ("contratos", ORGANO_DOS, 2, Decimal("900.00"), Decimal("900.00")),
            ("contratos", ORGANO_TRES, 0, Decimal("76.00"), None),
        ]

    def test_top1_top3_y_euros_en_orden_contra_la_concentracion(self, sembrada):
        # El mismo denominador y los mismos adjudicatarios que
        # `v_metrica_concentracion_organo`, y top1 <= top3 <= euros (DA5-2).
        filas = _leer(
            sembrada,
            "SELECT t.nif_organo, t.adjudicatarios, c.adjudicatarios, t.euros, c.euros,"
            "       c.euros_top1, t.euros_top3"
            "  FROM v_metrica_concentracion_organo_top3 AS t"
            "  FULL JOIN v_metrica_concentracion_organo AS c USING (nif_organo)"
            " ORDER BY nif_organo",
        )
        assert len(filas) == 3
        for organo, adj, adj_c, euros, euros_c, top1, top3 in filas:
            assert (adj, euros) == (adj_c, euros_c), organo
            if top1 is None:
                assert top3 is None, organo
            else:
                assert top1 <= top3 <= euros, organo


class TestLaDependenciaDelAdjudicatario:
    def test_las_filas_son_exactas(self, sembrada):
        # Ni la máscara ni el NIF nulo tienen fila: no son un adjudicatario.
        assert _leer(
            sembrada, "SELECT * FROM v_metrica_dependencia_adjudicatario ORDER BY nif"
        ) == [
            ("contratos", A, 3, 2, Decimal("1000.00"), Decimal("500.00"), ORGANO_UNO,
             Decimal("1000.00")),
            ("contratos", C, 1, 1, Decimal("200.00"), Decimal("200.00"), ORGANO_UNO,
             Decimal("0")),
            ("contratos", H, 1, 1, Decimal("0"), Decimal("0"), None,
             Decimal("1000.00")),
            ("contratos", B, 4, 2, Decimal("750.00"), Decimal("400.00"), ORGANO_DOS,
             Decimal("1000.00")),
            ("contratos", G, 2, 1, Decimal("200.00"), Decimal("200.00"), ORGANO_UNO,
             Decimal("0")),
        ]


class TestLosParesOrganoAdjudicatario:
    CONSULTA = "SELECT * FROM v_metrica_pares_organo_adjudicatario ORDER BY nif_organo, nif"

    def test_las_filas_son_exactas(self, sembrada):
        # G: dos lotes de un anuncio, 2 contratos y 1 anuncio. B en el órgano
        # uno: 9202 (enero), 9206 (enero) y 9209 (febrero), 3 anuncios en 2 meses.
        assert _leer(sembrada, self.CONSULTA) == [
            ("contratos", ORGANO_UNO, A, 2, 2, 1, Decimal("500.00"), Decimal("1000.00")),
            ("contratos", ORGANO_UNO, C, 1, 1, 1, Decimal("200.00"), Decimal("0")),
            ("contratos", ORGANO_UNO, H, 1, 1, 1, Decimal("0"), Decimal("1000.00")),
            ("contratos", ORGANO_UNO, B, 3, 3, 2, Decimal("350.00"), Decimal("1000.00")),
            ("contratos", ORGANO_UNO, G, 2, 1, 1, Decimal("200.00"), Decimal("0")),
            ("contratos", ORGANO_DOS, A, 1, 1, 1, Decimal("500.00"), Decimal("0")),
            ("contratos", ORGANO_DOS, B, 1, 1, 1, Decimal("400.00"), Decimal("0")),
        ]

    def test_un_par_sin_ningun_dia_en_l0_sigue_con_los_meses_nulos(self, conn):
        # DA5-3: un anuncio sin fila en L0 no añade ningún mes, y el par no
        # desaparece por eso; sin ningún mes conocido, `meses_distintos` es nulo
        # y no 0: lo que falta no se imprime como cero.
        _sembrar_contratos(conn, [_contrato(0, "BOE-B-2025-9301", None, A, "ALFA, S.A.",
                                            "10.00", ORGANO_UNO)])
        conn.commit()
        assert _leer(conn, self.CONSULTA) == [
            ("contratos", ORGANO_UNO, A, 1, 1, None, Decimal("10.00"), Decimal("0")),
        ]

    def test_un_contrato_sin_comprador_no_entra(self, sembrada):
        # 9211: A, sin `nif_organo`. Ningún par sin órgano, y A sigue con sus
        # tres contratos en dos órganos (las cifras exactas, más arriba).
        assert _leer(sembrada, "SELECT count(*) FROM v_metrica_pares_organo_adjudicatario"
                               " WHERE nif_organo IS NULL") == [(0,)]
        assert _leer(sembrada, "SELECT contratos, organos, euros"
                               "  FROM v_metrica_dependencia_adjudicatario"
                               f" WHERE nif = '{A}'") == [(3, 2, Decimal("1000.00"))]

    def test_un_anuncio_con_dos_dias_cuenta_su_mes_y_no_infla_nada(self, conn):
        # 0 en 5433 (diseño §1), pero la forma del agregado lo admite: el
        # anuncio se descargó un 31 de enero y otra vez un 1 de febrero. Sin
        # periodo, dos meses de publicación y un solo contrato; en cada mes,
        # entra (`0033` (b)) y cuenta sólo ese mes.
        _sembrar_contratos(conn, [_contrato(0, "BOE-B-2025-9302", None, A, "ALFA, S.A.",
                                            "10.00", ORGANO_UNO)])
        _anunciar(conn, "BOE-B-2025-9302", "2025-01-31")
        _anunciar(conn, "BOE-B-2025-9302", "2025-02-01")
        conn.commit()
        consulta = ("SELECT contratos, anuncios, meses_distintos, euros"
                    "  FROM v_metrica_pares_organo_adjudicatario")
        assert _leer(conn, consulta) == [(1, 1, 2, Decimal("10.00"))]
        assert _leer(conn, consulta, ENERO) == [(1, 1, 1, Decimal("10.00"))]
        assert _leer(conn, consulta, FEBRERO) == [(1, 1, 1, Decimal("10.00"))]


class TestElPeriodo:
    """DA5-4: el top-3, el principal y `meses_distintos` se calculan dentro
    del periodo."""

    def test_en_enero(self, sembrada):
        # Sin 9208 ni 9209. Órgano uno: 2.320 - 50 = 2.270; B 300; top-3 500 +
        # 300 + 200 = 1.000. Órgano dos: sólo A. B: 9202 y 9206, un órgano, y
        # el principal pasa a ser el uno.
        assert _leer(sembrada, TestElTop3DelOrgano.CONSULTA, ENERO) == [
            ("contratos", ORGANO_UNO, 5, Decimal("2270.00"), Decimal("1000.00")),
            ("contratos", ORGANO_DOS, 1, Decimal("500.00"), Decimal("500.00")),
            ("contratos", ORGANO_TRES, 0, Decimal("76.00"), None),
        ]
        assert _leer(
            sembrada,
            f"SELECT * FROM v_metrica_dependencia_adjudicatario WHERE nif = '{B}'", ENERO,
        ) == [("contratos", B, 2, 1, Decimal("300.00"), Decimal("300.00"), ORGANO_UNO,
               Decimal("1000.00"))]

    def test_un_par_en_dos_meses_es_uno_en_cada_mes(self, sembrada):
        consulta = ("SELECT contratos, anuncios, meses_distintos, euros, euros_compartidos"
                    "  FROM v_metrica_pares_organo_adjudicatario"
                    f" WHERE nif_organo = '{ORGANO_UNO}' AND nif = '{B}'")
        assert _leer(sembrada, consulta) == [(3, 3, 2, Decimal("350.00"), Decimal("1000.00"))]
        assert _leer(sembrada, consulta, ENERO) == [
            (2, 2, 1, Decimal("300.00"), Decimal("1000.00"))]
        assert _leer(sembrada, consulta, FEBRERO) == [(1, 1, 1, Decimal("50.00"), Decimal("0"))]

    @pytest.fixture
    def con_el_1_de_febrero(self, sembrada):
        """`sembrada` y un contrato más de A en el órgano dos, de 1.000,00, cuyo
        anuncio salió el 1 de febrero: el primer día fuera de enero. Un
        `f.fecha <= q.hasta` lo metería en enero (el par órgano dos-A tiene ya
        un anuncio de enero, 9207, así que también sus meses)."""
        _sembrar_contratos(sembrada, [_contrato(50, "BOE-B-2025-9212", None, A, "ALFA, S.A.",
                                                "1000.00", ORGANO_DOS)])
        _anunciar(sembrada, "BOE-B-2025-9212", "2025-02-01")
        sembrada.commit()
        return sembrada

    @pytest.mark.parametrize("vista", NUEVAS)
    @pytest.mark.parametrize("mes", [ENERO, FEBRERO], ids=["enero", "febrero"])
    def test_un_mes_es_la_vista_de_solo_ese_mes(self, con_el_1_de_febrero, vista, mes):
        # Diseño §4: la vista con un periodo es la vista sin periodo sobre sólo
        # los contratos de ese periodo. Los de fuera se cierran en una
        # transacción que se deshace; un anuncio cae entero en un mes, así que
        # ningún lote se parte.
        sembrada = con_el_1_de_febrero
        consulta = f"SELECT * FROM {vista}"
        con_periodo = sorted(_leer(sembrada, consulta, mes), key=repr)
        desde, hasta = mes
        try:
            sembrada.execute(
                "UPDATE contrato SET valid_to = now() WHERE valid_to IS NULL"
                " AND documento_id NOT IN (SELECT documento_id FROM l0_documentos"
                "                           WHERE ventana >= %s AND ventana < %s)",
                (desde, hasta),
            )
            solo_el_mes = sorted(sembrada.execute(consulta).fetchall(), key=repr)
        finally:
            sembrada.rollback()
        assert con_periodo, vista
        assert con_periodo == solo_el_mes, vista


class TestElChatNoVeLoQueAnade0035:
    """DA5-1: `0035` sólo añade vistas que el chat no lee, y el texto del esquema
    que lee el chat (`pregunta/esquema.texto_del_esquema`, del que sale la huella
    del prompt, `instrucciones.HUELLA`) es el mismo antes y después, en la forma de
    `tests/db/test_contratos_esquema.py::TestElChatNoVeLoQueAnade0034`. Sin
    esto, poner `euros_top3` en `v_metrica_concentracion_organo` "de paso"
    cambiaría la huella; eso va con el re-horneado de C8, que es del dueño.

    Antes es una base con las migraciones anteriores a `0035` y los roles de la
    demo sin los `GRANT` de las tres vistas (`base_demo.roles_sin`), que en ella
    no existen; después, la misma base con `0035` y los roles enteros, como se
    haría al desplegar."""

    def _texto_del_chat(self, conexion_bd, dsn_contenedor, sin: tuple[str, ...]) -> str:
        # Ni antes ni después hay `0038` ni `0039`: sus vistas tampoco se
        # conceden (A6, A2b+A3b).
        aplicar_roles(conexion_bd, sin=sin + VISTAS_DE_0038 + RELACIONES_DE_0039)
        conn = conectar(dsn_de_rol(dsn_contenedor, conexion_bd.info.dbname, esquema.ROL_CHAT))
        try:
            return esquema.texto_del_esquema(conn)
        finally:
            conn.close()

    def test_el_texto_del_esquema_del_chat_no_cambia(self, conexion_bd, dsn_contenedor, tmp_path):
        # Sin las nuevas, el fichero pierde exactamente tres líneas: un `GRANT` del
        # rol de las páginas por vista (`roles_sin` exige que cada una esté una vez),
        # y ninguna otra línea nombra las tres vistas.
        lineas = ROLES_SQL.read_text(encoding="utf-8").splitlines()
        assert len(lineas) - len(roles_sin(NUEVAS).splitlines()) == 3
        assert [l for l in lineas if any(f"public.{v} " in l for v in NUEVAS)] == [
            f"GRANT SELECT ON public.{v} TO {esquema.ROL_PAGINAS};" for v in sorted(NUEVAS)
        ]
        antes_de_0035 = tmp_path / "migraciones"
        antes_de_0035.mkdir()
        for fichero in sorted(DIRECTORIO_POR_DEFECTO.glob("*.sql")):
            if fichero.name < "0035":
                shutil.copy(fichero, antes_de_0035 / fichero.name)
        aplicar(conexion_bd, antes_de_0035)
        conexion_bd.commit()
        antes = self._texto_del_chat(conexion_bd, dsn_contenedor, NUEVAS)

        shutil.copy(DIRECTORIO_POR_DEFECTO / "0035_metricas_contratos.sql", antes_de_0035)
        assert aplicar(conexion_bd, antes_de_0035) == ["0035_metricas_contratos"]
        conexion_bd.commit()
        despues = self._texto_del_chat(conexion_bd, dsn_contenedor, ())

        assert despues == antes
        assert not any(vista in despues for vista in NUEVAS)
        # La línea de columnas de `v_metrica_concentracion_organo`, la que va
        # debajo de su nombre, sigue sin `euros_top3`.
        lineas = despues.splitlines()
        organo = next(i for i, l in enumerate(lineas)
                      if l.startswith("v_metrica_concentracion_organo — "))
        assert "euros_top1" in lineas[organo + 1] and "euros_top3" not in lineas[organo + 1]
        assert set(NUEVAS).isdisjoint(esquema.RELACIONES_CHAT)
