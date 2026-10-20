"""El periodo de las métricas (`migraciones/0033_periodo.sql`, unidad A8,
diseño `docs/superpowers/specs/2026-10-16-unidad-a8-periodo-design.md` §3;
las tres de `0035`, A5, llevan el mismo predicado).

Quien lee pone `SET LOCAL boe.periodo_desde` y `boe.periodo_hasta` (meses
enteros, semiabierto) y cada métrica filtra las filas que agrega: concesiones
por `fecha_concesion`, contratos por el día del BOE de su anuncio
(`l0_documentos`). Sin ajuste, cada vista da lo de siempre: eso lo fijan,
vista a vista y sin tocarse, `tests/db/test_metricas.py` y los demás tests de
comportamiento, que leen sin periodo; aquí, que sin ajuste sea lo mismo que un
periodo que cubre todo lo sembrado, y que un contrato sin anuncio en L0 no se
pierda cuando nadie pide periodo.

La siembra (`dos_meses`) reutiliza los ayudantes de `tests/db/test_metricas.py`
y de `tests/db/test_vistas.py`: los diez lotes de `_sembrar_cada_caso`, siete
anuncios repartidos entre enero y febrero de 2025, y dos contratos más; cinco
concesiones de un convocante a tres beneficiarios, también en los dos meses.
Hay una concesión y un anuncio el 1 de enero y otros el 1 de febrero: los
bordes del semiabierto. Las cifras esperadas se derivan en el docstring de
`dos_meses`.

Cada test lee en una transacción que termina en `rollback`: el periodo de una
no llega a la siguiente.
"""

import hashlib
from decimal import Decimal

import psycopg
import pytest
from psycopg import sql

from boe_agent.db.conexion import conectar
from boe_agent.db.convocantes import proyectar_convocantes
from boe_agent.db.organos import proyectar_organos
from boe_agent.db.rutas import clasificar_rutas
from boe_agent.pregunta import esquema
from tests.apoyo.base_demo import aplicar_roles, dsn_de_rol
from tests.db.test_metricas import _g
from tests.db.test_vistas import (
    CADA_CASO,
    ORGANO_DOS,
    ORGANO_UNO,
    _adjudicacion,
    _sembrar_cada_caso,
    _sembrar_concesiones,
    _sembrar_contratos,
    _sembrar_entidad,
)

pytestmark = pytest.mark.db

#: Las catorce métricas: las nueve de `0033`, las tres de contratos de `0035`
#: (A5, DA5-4) y las dos de `0039` (A2b+A3b). Escritas aquí y no enumeradas: una métrica más tendría que
#: decidir qué es "en el periodo" (DA8-3), y
#: `tests/db/test_metricas_esquema.py` ya pone rojo el número.
METRICAS = (
    "v_metrica_concentracion_convocante",
    "v_metrica_dependencia_beneficiario",
    "v_metrica_pares_repetidos",
    "v_metrica_composicion",
    "v_metrica_fin_de_mes",
    "v_metrica_concentracion_organo",
    "v_metrica_solapamiento",
    "v_metrica_procedimiento",
    "v_metrica_ruta",
    "v_metrica_concentracion_organo_top3",
    "v_metrica_dependencia_adjudicatario",
    "v_metrica_pares_organo_adjudicatario",
    "v_metrica_cpv",
    "v_metrica_pyme",
)

#: `(desde, hasta)`: el primer día del primer mes y el primero del mes
#: siguiente al último, como los pondrá el lector (DA8-2).
ENERO = ("2025-01-01", "2025-02-01")
FEBRERO = ("2025-02-01", "2025-03-01")
LOS_DOS = ("2025-01-01", "2025-03-01")
SIN_DATOS = ("2024-01-01", "2024-02-01")

ALFA = "A08435356"
BETA = "B96863766"
#: El beneficiario por defecto de `_sembrar_concesiones`.
CE = "Q2866001G"

#: El día del BOE de cada anuncio sembrado. 8101 y 8104 caen en el primer día
#: de su mes; 8103 se descargó dos veces (dos filas de L0, un anuncio).
DIAS = {
    "BOE-B-2025-8101": "2025-01-01",
    "BOE-B-2025-8102": "2025-01-20",
    "BOE-B-2025-8103": "2025-01-31",
    "BOE-B-2025-8109": "2025-01-10",
    "BOE-B-2025-8104": "2025-02-01",
    "BOE-B-2025-8105": "2025-02-14",
    "BOE-B-2025-8106": "2025-02-20",
    "BOE-B-2025-8107": "2025-02-28",
    "BOE-B-2025-8108": "2025-02-05",
}


@pytest.fixture
def conn(conexion_migrada):
    return conexion_migrada


def _anunciar(conn, documento_id: str, dia: str, *, descargas: int = 1) -> None:
    """Una fila de `l0_documentos` por descarga del anuncio, con su día."""
    for vez in range(descargas):
        conn.execute(
            "INSERT INTO l0_documentos (fuente, endpoint, ventana, documento_id,"
            " fetched_at, contenido, content_hash, source_url, parser_version)"
            " VALUES ('boe', 'anuncio', %s, %s, %s, '<xml/>', %s,"
            " 'https://www.boe.es/x', 'test-periodo')",
            (dia, documento_id, f"2026-09-14T10:0{vez}:00Z",
             hashlib.sha256(f"{documento_id}/{vez}".encode()).hexdigest()),
        )


def _leer(conn, consulta: str, periodo: tuple[str, str] | None = None) -> list:
    """Las filas de `consulta` en una transacción propia, con el periodo puesto
    como lo pondrá el lector (`SET LOCAL`, el valor como literal: `SET` no
    admite parámetros), y deshecha al final."""
    try:
        if periodo is not None:
            desde, hasta = periodo
            conn.execute(sql.SQL("SET LOCAL boe.periodo_desde = {}").format(sql.Literal(desde)))
            conn.execute(sql.SQL("SET LOCAL boe.periodo_hasta = {}").format(sql.Literal(hasta)))
        return conn.execute(consulta).fetchall()
    finally:
        conn.rollback()


def _ordenadas(filas: list) -> list:
    """Sin orden propio en las vistas, y con NULOS que `sorted` no compara."""
    return sorted(filas, key=repr)


@pytest.fixture
def dos_meses(conn):
    """Enero y febrero de 2025 en los dos libros (`sembrar_dos_meses`)."""
    return sembrar_dos_meses(conn)


def sembrar_dos_meses(conn):
    """Enero y febrero de 2025 en los dos libros. Una función y no sólo la
    fixture: `tests/db/test_periodo_rapido.py` siembra lo mismo en una base
    sin `0037`.

    Concesiones, un convocante (la base de `_sembrar_concesiones`):

    ===  ==========  ======  =====  ============
    g    día         NIF     euros  convocatoria
    ===  ==========  ======  =====  ============
    0    2025-01-01  ALFA    60     1
    1    2025-01-31  BETA    10     1
    2    2025-02-01  BETA    500    1
    3    2025-02-28  ALFA    5      1
    4    2025-02-10  CE      7      2
    ===  ==========  ======  =====  ============

    Enero: 2 concesiones, 70 €; top-1 ALFA (60). Febrero: 3, 512 €; top-1 BETA
    (500). Todo: 582 €; top-1 BETA (510).

    Contratos: los diez lotes de `_sembrar_cada_caso` (su docstring da el
    dinero), 8108 (BETA, órgano uno, 2.000, propio) y 8109 (CE, órgano dos, 3,
    propio), fechados por `DIAS`. Enero: 8101, 8102, 8103, 8109. Febrero:
    8104-8108. ALFA, BETA y CE tienen fila en `entidad`."""
    for nif, nombre in ((ALFA, "EMPRESA ALFA"), (BETA, "EMPRESA BETA"), (CE, "ENTIDAD CE")):
        _sembrar_entidad(conn, nif, nombre, "empresa")
    concesiones = (
        (ALFA, "2025-01-01", "60", 1),
        (BETA, "2025-01-31", "10", 1),
        (BETA, "2025-02-01", "500", 1),
        (ALFA, "2025-02-28", "5", 1),
        (CE, "2025-02-10", "7", 2),
    )
    _sembrar_concesiones(
        conn,
        [
            _g(i, nif_beneficiario=nif, fecha_concesion=dia, fecha_alta="2025-03-05",
               importe=Decimal(euros), ayuda_equivalente=Decimal(euros),
               id_convocatoria=convocatoria, numero_convocatoria=f"NC{convocatoria}",
               convocatoria="CONVOCATORIA" if convocatoria == 1 else "OTRA CONVOCATORIA")
            for i, (nif, dia, euros, convocatoria) in enumerate(concesiones)
        ],
    )
    _sembrar_cada_caso(conn)
    _sembrar_contratos(
        conn,
        [
            _adjudicacion(40, ("BOE-B-2025-8108", None, BETA, "BETA, S.L.", "2000.00",
                               ORGANO_UNO, "1")),
            _adjudicacion(41, ("BOE-B-2025-8109", None, CE, "ENTIDAD CE", "3.00",
                               ORGANO_DOS, "1")),
        ],
    )
    assert {caso[0] for caso in CADA_CASO} | {"BOE-B-2025-8108", "BOE-B-2025-8109"} == set(DIAS)
    for documento_id, dia in DIAS.items():
        _anunciar(conn, documento_id, dia, descargas=2 if documento_id.endswith("8103") else 1)
    proyectar_convocantes(conn)
    proyectar_organos(conn)
    clasificar_rutas(conn)
    conn.commit()
    return conn


class TestSinPeriodoNadaCambia:
    def test_sin_ajuste_es_lo_mismo_que_un_periodo_que_lo_cubre_todo(self, dos_meses):
        # Una vista que ignorase el periodo también pasaría aquí; que cada una
        # lo lee lo prueba, vista a vista, `TestUnPeriodoSinDatos` (visto rojo
        # quitando el predicado de una vista de cada libro).
        for vista in METRICAS:
            sin = _ordenadas(_leer(dos_meses, f"SELECT * FROM {vista}"))
            assert sin, f"{vista}: sin filas, la comparación no miraría nada"
            assert sin == _ordenadas(_leer(dos_meses, f"SELECT * FROM {vista}", LOS_DOS)), vista

    def test_un_contrato_sin_anuncio_en_l0_cuenta_cuando_no_hay_periodo(self, conn):
        # Diseño DA8-2: sin periodo, un contrato no se pierde por no tener su
        # anuncio en L0. Con periodo, no tiene fecha y no está en ninguno.
        _sembrar_entidad(conn, ALFA, "EMPRESA ALFA", "empresa")
        _sembrar_concesiones(conn, [_g(0, nif_beneficiario=ALFA)])
        _sembrar_contratos(conn, [{"nif_adjudicatario": ALFA}])
        proyectar_organos(conn)
        conn.commit()
        consultas = {
            "v_metrica_procedimiento": "SELECT * FROM v_metrica_procedimiento",
            "v_metrica_concentracion_organo": "SELECT * FROM v_metrica_concentracion_organo",
            "v_metrica_solapamiento": "SELECT * FROM v_metrica_solapamiento",
            "v_metrica_composicion": "SELECT * FROM v_metrica_composicion"
                                     " WHERE libro = 'contratos'",
        }
        for vista, consulta in consultas.items():
            assert len(_leer(conn, consulta)) == 1, vista
            assert _leer(conn, consulta, LOS_DOS) == [], vista


class TestUnPeriodoSinDatos:
    @pytest.mark.parametrize("vista", METRICAS)
    def test_ninguna_fila(self, dos_meses, vista):
        assert _leer(dos_meses, f"SELECT * FROM {vista}"), vista
        assert _leer(dos_meses, f"SELECT * FROM {vista}", SIN_DATOS) == []


class TestLasCifrasAditivasSumanElTodo:
    """Diseño §3: `fin_de_mes`, los euros de `composicion` y los de
    `procedimiento`, mes a mes, suman lo de los dos meses sin periodo. Las
    concesiones y los anuncios del día 1 de cada mes cuentan en su mes y en
    ningún otro: el semiabierto."""

    def _por_clave(self, conn, consulta: str, periodo=None) -> dict:
        return {fila[:-1]: fila[-1] for fila in _leer(conn, consulta, periodo)}

    def _suma_por_meses(self, conn, consulta: str) -> dict:
        enero = self._por_clave(conn, consulta, ENERO)
        febrero = self._por_clave(conn, consulta, FEBRERO)
        assert enero and febrero, consulta
        return {
            clave: enero.get(clave, Decimal("0")) + febrero.get(clave, Decimal("0"))
            for clave in enero.keys() | febrero.keys()
        }

    def test_fin_de_mes_mes_a_mes(self, dos_meses):
        todo = _ordenadas(_leer(dos_meses, "SELECT * FROM v_metrica_fin_de_mes"))
        assert todo == [
            ("concesiones", "2025-01", 2, Decimal("70.00"), Decimal("10.00"), Decimal("10.00")),
            ("concesiones", "2025-02", 3, Decimal("512.00"), Decimal("5.00"), Decimal("5.00")),
        ]
        assert _leer(dos_meses, "SELECT * FROM v_metrica_fin_de_mes", ENERO) == [todo[0]]
        assert _leer(dos_meses, "SELECT * FROM v_metrica_fin_de_mes", FEBRERO) == [todo[1]]

    def test_composicion_euros_y_filas(self, dos_meses):
        for columna in ("euros", "filas"):
            consulta = f"SELECT libro, eje, valor, {columna} FROM v_metrica_composicion"
            todo = self._por_clave(dos_meses, consulta)
            assert todo == self._suma_por_meses(dos_meses, consulta)

    def test_procedimiento_euros_y_lotes(self, dos_meses):
        for columna in ("euros", "lotes", "euros_sin_clave", "anuncios"):
            consulta = f"SELECT procedimiento_codigo, {columna} FROM v_metrica_procedimiento"
            assert self._por_clave(dos_meses, consulta) == self._suma_por_meses(dos_meses, consulta)

    def test_procedimiento_en_cifras(self, dos_meses):
        # Enero: 8101 (1.000), 8102 (70 y 30, sin clave), 8109 (3); 8103 (500
        # y 250). Febrero: 8104 (40, sin clave, sin procedimiento, día 1), 8105
        # (0 y 0), 8106 (300), 8108 (2.000); 8107 (800).
        consulta = ("SELECT procedimiento_codigo, anuncios, lotes, euros, euros_sin_clave"
                    " FROM v_metrica_procedimiento")
        assert _ordenadas(_leer(dos_meses, consulta, ENERO)) == _ordenadas([
            ("1", 3, 4, Decimal("1103.00"), Decimal("100.00")),
            ("3", 1, 2, Decimal("750.00"), Decimal("0")),
        ])
        assert _ordenadas(_leer(dos_meses, consulta, FEBRERO)) == _ordenadas([
            ("1", 3, 4, Decimal("2300.00"), Decimal("0")),
            ("3", 1, 1, Decimal("800.00"), Decimal("0")),
            (None, 1, 1, Decimal("40.00"), Decimal("40.00")),
        ])


class TestLoQueNoSeSumaSeCalculaDentro:
    """Diseño §3: `meses_distintos`, el HHI y el top-1 salen de las filas del
    periodo, no del todo."""

    def test_un_par_en_dos_meses_es_uno_en_cada_mes(self, dos_meses):
        consulta = ("SELECT concesiones, meses_distintos, euros FROM v_metrica_pares_repetidos"
                    f" WHERE clave = 'nif:{ALFA}'")
        assert _leer(dos_meses, consulta) == [(2, 2, Decimal("65.00"))]
        assert _leer(dos_meses, consulta, ENERO) == [(1, 1, Decimal("60.00"))]
        assert _leer(dos_meses, consulta, FEBRERO) == [(1, 1, Decimal("5.00"))]

    def test_el_top1_y_el_hhi_del_convocante(self, dos_meses):
        consulta = ("SELECT beneficiarios, euros, euros_top1, hhi"
                    " FROM v_metrica_concentracion_convocante")
        ((beneficiarios, euros, top1, _),) = _leer(dos_meses, consulta)
        assert (beneficiarios, euros, top1) == (3, Decimal("582.00"), Decimal("510.00"))
        # Enero: ALFA 60, BETA 10 -> (6/7)² + (1/7)² = 0,755102… -> 7551,02.
        assert _leer(dos_meses, consulta, ENERO) == [
            (2, Decimal("70.00"), Decimal("60.00"), Decimal("7551.02")),
        ]

    def test_el_convocante_principal_y_su_dinero(self, dos_meses):
        consulta = ("SELECT concesiones, convocantes, euros, euros_convocante_principal"
                    f" FROM v_metrica_dependencia_beneficiario WHERE clave = 'nif:{BETA}'")
        assert _leer(dos_meses, consulta) == [(2, 1, Decimal("510.00"), Decimal("510.00"))]
        assert _leer(dos_meses, consulta, ENERO) == [(1, 1, Decimal("10.00"), Decimal("10.00"))]

    def test_el_top1_y_el_hhi_del_organo(self, dos_meses):
        # Sin periodo el órgano uno tiene a BETA arriba (8108, 2.000 propios)
        # y ALFA (1.000): HHI 5/9. En enero 8108 no está: ALFA arriba, sola
        # con dinero propio, HHI 10.000. 8 contratos: 8101, los dos de 8102 y
        # los cinco de 8103; dinero de lotes 1.000 + 70 + 30 + 500 + 250. El
        # órgano dos, sin periodo: BETA 300 propios y CE 3, HHI
        # (300² + 3²) / 303² = 90.009 / 91.809 -> 9.803,94; en enero sólo CE.
        consulta = "SELECT * FROM v_metrica_concentracion_organo ORDER BY nif_organo"
        assert _leer(dos_meses, consulta) == [
            ("contratos", ORGANO_UNO, 14, 2, Decimal("3890.00"), Decimal("140.00"),
             Decimal("2000.00"), Decimal("5555.56"), Decimal("750.00")),
            ("contratos", ORGANO_DOS, 4, 2, Decimal("1103.00"), Decimal("0"),
             Decimal("300.00"), Decimal("9803.94"), Decimal("800.00")),
        ]
        assert _leer(dos_meses, consulta, ENERO) == [
            ("contratos", ORGANO_UNO, 8, 2, Decimal("1850.00"), Decimal("100.00"),
             Decimal("1000.00"), Decimal("10000.00"), Decimal("750.00")),
            ("contratos", ORGANO_DOS, 1, 1, Decimal("3.00"), Decimal("0"),
             Decimal("3.00"), Decimal("10000.00"), Decimal("0")),
        ]

    def test_la_ruta_suma_las_concesiones_del_periodo(self, dos_meses):
        consulta = "SELECT nivel1, convocatorias, euros FROM v_metrica_ruta"
        assert _leer(dos_meses, consulta) == [("ESTADO", 2, Decimal("582.00"))]
        assert _leer(dos_meses, consulta, ENERO) == [("ESTADO", 1, Decimal("70.00"))]
        assert _leer(dos_meses, consulta, FEBRERO) == [("ESTADO", 2, Decimal("512.00"))]


class TestUnaConvocatoriaEnDosNivel1:
    """`v_ruta_convocatoria` tiene una fila por convocatoria y `nivel1`, así
    que una convocatoria con concesiones de dos `nivel1` repite su `clase`,
    `regla` y `version`; `v_metrica_ruta` las toma con `DISTINCT` antes de
    unirlas a cada concesión, o cada una contaría dos veces (0033 (d))."""

    def test_cada_nivel1_suma_sus_euros_una_vez(self, conn):
        _sembrar_concesiones(conn, [
            _g(0, fecha_concesion="2025-01-10", importe=Decimal("60"),
               ayuda_equivalente=Decimal("60"), nivel1="ESTADO"),
            _g(1, fecha_concesion="2025-02-10", importe=Decimal("10"),
               ayuda_equivalente=Decimal("10"), nivel1="AUTONOMICA"),
        ])
        clasificar_rutas(conn)
        conn.commit()
        # La premisa: una convocatoria, clasificada, en dos filas.
        assert _ordenadas(_leer(
            conn, "SELECT id_convocatoria, nivel1, clase IS NOT NULL FROM v_ruta_convocatoria"
        )) == [(1, "AUTONOMICA", True), (1, "ESTADO", True)]
        consulta = "SELECT nivel1, convocatorias, euros FROM v_metrica_ruta ORDER BY nivel1"
        cada_una = [("AUTONOMICA", 1, Decimal("10.00")), ("ESTADO", 1, Decimal("60.00"))]
        assert _leer(conn, consulta) == cada_una
        assert _leer(conn, consulta, LOS_DOS) == cada_una
        assert _leer(conn, consulta, ENERO) == [("ESTADO", 1, Decimal("60.00"))]


class TestUnLoteCompartidoNoSeParte:
    """`0029` (f): las ventanas por lote de `v_adjudicacion` corren sobre todos
    los contratos vigentes y la fecha es del anuncio, así que un lote entra o
    sale entero. 8107 lote 1 (febrero) lo comparten BETA y una máscara, y su
    representante es la fila de la máscara: un filtro que la dejase fuera
    perdería el lote entero."""

    def test_cada_lote_compartido_entra_entero_en_su_mes(self, dos_meses):
        consulta = ("SELECT anuncios, lotes, euros FROM v_metrica_procedimiento"
                    " WHERE procedimiento_codigo = '3'")
        assert _leer(dos_meses, consulta, ENERO) == [(1, 2, Decimal("750.00"))]
        assert _leer(dos_meses, consulta, FEBRERO) == [(1, 1, Decimal("800.00"))]

    def test_sus_adjudicatarios_estan_todos_o_ninguno(self, dos_meses):
        # 8103 lote 1 (enero): BETA, ALFA y una máscara, 500 cada uno, el mismo techo.
        consulta = ("SELECT count(*), count(DISTINCT importe_lote) FROM v_adjudicacion"
                    " WHERE documento_id = 'BOE-B-2025-8103' AND lote = '1'")
        assert _leer(dos_meses, consulta) == [(3, 1)]
        consulta = ("SELECT nif, euros_compartidos FROM v_metrica_solapamiento ORDER BY nif")
        assert _leer(dos_meses, consulta, ENERO) == [
            (ALFA, Decimal("750.00")), (BETA, Decimal("750.00")),
        ]


class TestElSolapamientoPideLosDosLados:
    def test_cada_lado_por_su_fecha_y_los_dos_dentro(self, dos_meses):
        # CE: contrato en enero (8109), concesión en febrero: está sin periodo
        # y en ningún mes. ALFA y BETA, con los dos lados en cada mes.
        consulta = "SELECT * FROM v_metrica_solapamiento ORDER BY nif"
        assert _leer(dos_meses, consulta) == [
            ("contratos", ALFA, 5, Decimal("1000.00"), 2, Decimal("65.00"), Decimal("750.00")),
            ("contratos", BETA, 6, Decimal("2300.00"), 2, Decimal("510.00"), Decimal("1550.00")),
            ("contratos", CE, 1, Decimal("3.00"), 1, Decimal("7.00"), Decimal("0")),
        ]
        assert _leer(dos_meses, consulta, ENERO) == [
            ("contratos", ALFA, 3, Decimal("1000.00"), 1, Decimal("60.00"), Decimal("750.00")),
            ("contratos", BETA, 2, Decimal("0"), 1, Decimal("10.00"), Decimal("750.00")),
        ]
        assert _leer(dos_meses, consulta, FEBRERO) == [
            ("contratos", ALFA, 2, Decimal("0"), 1, Decimal("5.00"), Decimal("0")),
            ("contratos", BETA, 4, Decimal("2300.00"), 1, Decimal("500.00"), Decimal("800.00")),
        ]


class TestElPeriodoNoSobreviveASuTransaccion:
    def test_la_transaccion_siguiente_no_ve_ninguno(self, dos_meses):
        assert _leer(dos_meses, "SELECT desde, hasta FROM v_periodo") == [(None, None)]
        meses = "SELECT mes FROM v_metrica_fin_de_mes ORDER BY mes"
        assert _leer(dos_meses, meses, ENERO) == [("2025-01",)]
        # La misma conexión, otra transacción: la sesión ya no da NULO sino ''.
        assert _leer(
            dos_meses, "SELECT current_setting('boe.periodo_desde', true)"
        ) == [("",)]
        assert _leer(dos_meses, "SELECT desde, hasta FROM v_periodo") == [(None, None)]
        assert _leer(dos_meses, meses) == [("2025-01",), ("2025-02",)]


class TestLasPaginasPonenElPeriodo:
    """El rol de las páginas (`despliegue/roles_demo.sql`) pone los dos ajustes
    sin privilegio y lee una métrica filtrada: `v_periodo` llama sólo a
    `current_setting`, de `pg_catalog`, que el fichero no revoca."""

    def test_set_local_y_una_metrica_filtrada(self, dos_meses, dsn_contenedor):
        aplicar_roles(dos_meses)
        paginas = conectar(dsn_de_rol(dsn_contenedor, dos_meses.info.dbname, esquema.ROL_PAGINAS))
        try:
            assert _leer(paginas, "SELECT mes FROM v_metrica_fin_de_mes", FEBRERO) == [("2025-02",)]
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                _leer(paginas, "SELECT * FROM v_anuncio_publicado")
        finally:
            paginas.close()
