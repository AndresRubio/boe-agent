"""El CPV de cada anuncio y la marca PYME de cada adjudicación en las páginas
(A2b y A3b, `migraciones/0039_cpv_pyme_paginas.sql`, diseño
`docs/superpowers/specs/2026-10-19-unidad-a2b-a3b-paginas-design.md` §4).

Sintético, sembrado con los ayudantes de `tests/db/test_vistas.py` y con el día
del BOE de cada anuncio en `l0_documentos` (`tests/db/test_periodo.py::_anunciar`).
Las cifras esperadas se derivan a mano en el docstring de `sembrada`; los
importes son distintos entre sí para que una suma equivocada no cuadre por azar.
"""

import re
import shutil
from decimal import Decimal

import psycopg
import pytest
from psycopg import sql

from boe_agent.db.conexion import conectar
from boe_agent.db.migraciones import DIRECTORIO_POR_DEFECTO, aplicar
from boe_agent.pregunta import esquema
from tests.apoyo.base_demo import (
    RELACIONES_DE_0039,
    ROLES_SQL,
    aplicar_roles,
    dsn_de_rol,
    roles_sin,
)
from tests.db.test_periodo import ENERO, FEBRERO, _anunciar, _leer
from tests.db.test_vistas import ORGANO_DOS, ORGANO_UNO, _sembrar_contratos

pytestmark = pytest.mark.db

UNO, DOS = ORGANO_UNO, ORGANO_DOS
A, B, C, G = "A08435356", "B96863766", "B12345674", "G28197564"
#: Enmascarado: su clave es el nombre.
H = "****6603*"
L45 = "45000000 Trabajos de construcción"
L71 = "71000000 Servicios de arquitectura, construcción, ingeniería e inspección"
L71B = "71000000 Servicios de ingeniería"
L507 = "50700000 Servicios de reparación y mantenimiento de equipos de edificios"

#: `(documento, lote, nif, nombre, importe, órgano, día, cpv_codigos, cpv_raw, es_pyme)`.
FILAS = (
    ("BOE-B-2025-9301", None, A, "ALFA, S.A.", "100.00", UNO, "2025-01-10", ["45000000"], L45, True),
    ("BOE-B-2025-9302", None, B, "BETA, S.L.", "200.00", UNO, "2025-01-11",
     ["45000000", "71000000"], f"{L45}\n{L71}", None),
    ("BOE-B-2025-9303", "1", C, "CE, S.L.", "300.00", UNO, "2025-01-12", ["50700000"], L507, True),
    ("BOE-B-2025-9303", "2", A, "ALFA, S.A.", "400.00", UNO, "2025-01-12", ["50700000"], L507, None),
    # Un código repetido, y la etiqueta de la primera línea no es la menor.
    ("BOE-B-2025-9304", "1", A, "ALFA, S.A.", "1000.00", UNO, "2025-02-03",
     ["71000000", "71000000"], f"{L71B}\n{L71}", True),
    ("BOE-B-2025-9304", "1", B, "BETA, S.L.", "1000.00", UNO, "2025-02-03",
     ["71000000", "71000000"], f"{L71B}\n{L71}", None),
    ("BOE-B-2025-9305", "1", C, "CE, S.L.", "600.00", DOS, "2025-02-04", ["45000000"], L45, True),
    ("BOE-B-2025-9305", "1", G, "GE, S.A.", "600.00", DOS, "2025-02-04", ["45000000"], L45, True),
    # Una lista ilegible: códigos NULL, el texto se queda (DA2-2 del diseño de A2/A3).
    # Dos adjudicatarios, H sin marca y G marcado, para que la compañera cuente
    # el lote y no sus filas; y el primer día de febrero, para que un periodo
    # que tomara su `hasta` como incluido metiera 9306 también en enero.
    ("BOE-B-2025-9306", None, H, "PERSONA ENMASCARADA", "50.00", DOS, "2025-02-01",
     None, "TEXTO SIN CODIGO", None),
    ("BOE-B-2025-9306", None, G, "GE, S.A.", "50.00", DOS, "2025-02-01",
     None, "TEXTO SIN CODIGO", True),
    # Sin comprador: en la métrica del CPV y en las dos compañeras, no en `v_metrica_pyme`.
    ("BOE-B-2025-9307", None, A, "ALFA, S.A.", "33.00", None, "2025-01-13", ["45000000"], L45, True),
    # Cerrada tras insertarla: no cuenta en nada.
    ("BOE-B-2025-9399", None, A, "ALFA, S.A.", "99999.00", UNO, "2025-02-06", ["45000000"], L45, True),
)

#: Una versión anterior de 9301/A, ya cerrada, con otra marca y otro CPV: en
#: 5433 hay 7 adjudicaciones vigentes con una versión cerrada así. Una unión
#: que no exigiera `valid_to IS NULL` daría a 9301/A dos filas y dos marcas.
VERSION_CERRADA = ("BOE-B-2025-9301", None, A, "ALFA, S.A.", "100.00", UNO, "2025-01-10",
                   ["50700000"], L507, None)


@pytest.fixture
def conn(conexion_migrada):
    return conexion_migrada


def _contrato(i: int, documento_id, lote, nif, nombre, importe, organo, _dia,
              cpv_codigos, cpv_raw, es_pyme) -> dict:
    """Una fila de `contrato` con las mismas claves en todas (`_sembrar_contratos`
    toma las columnas de la primera)."""
    return {
        "documento_id": documento_id, "lote": lote, "nif_adjudicatario": nif,
        "adjudicatario_raw": nombre, "importe_adjudicacion": Decimal(importe),
        "nif_organo": organo, "cpv_codigos": cpv_codigos, "cpv_raw": cpv_raw,
        "es_pyme": es_pyme, "fila_hash": f"{93_000 + i:064x}",
    }


@pytest.fixture
def sembrada(conn):
    """Las filas de `FILAS`, cada anuncio con su día en L0, 9399 cerrada y
    `VERSION_CERRADA` debajo de la vigente de 9301/A.

    Once filas vigentes, ocho lotes (9301, 9302, 9303/1, 9303/2, 9304/1,
    9305/1, 9306, 9307) y siete anuncios. 9304/1 lo comparten A (marcado) y B
    (sin marca): un lote mixto de 1.000. 9305/1 lo comparten C y G, los dos
    marcados: un lote todo marcado de 600. 9306 lo comparten H (sin marca) y G
    (marcado): un lote mixto de 50. Enero: 9301, 9302, 9303 y 9307; febrero:
    9304, 9305 y 9306, éste el día 1.

    El CPV por anuncio: 9301, 9305 y 9307 en 45000000; 9302 en 45000000 y
    71000000 (la etiqueta larga); 9303 en 50700000; 9304 en 71000000 una vez,
    con la etiqueta de su primera línea, «Servicios de ingeniería»; 9306 sin
    ninguno. Lotes sin CPV legible: 9306, 1 de 8 (enero 0 de 5, febrero 1 de 3),
    un lote aunque tenga dos filas.

    Sin marca PYME: 9302 (B), 9303/2 (A), 9304/1 (B) y 9306 (H), 4 de 11 filas
    (enero 9302 y 9303/2, 2 de 5; febrero 9304/1 B y 9306 H, 2 de 6)."""
    # La cerrada va antes y con sus fechas: el índice único de las vigentes no la ve.
    _sembrar_contratos(conn, [{
        **_contrato(len(FILAS), *VERSION_CERRADA),
        "valid_from": "2026-01-01T00:00:00Z", "valid_to": "2026-02-01T00:00:00Z",
    }])
    _sembrar_contratos(conn, [_contrato(i, *fila) for i, fila in enumerate(FILAS)])
    for documento_id, dia in dict((f[0], f[6]) for f in FILAS).items():
        _anunciar(conn, documento_id, dia)
    conn.execute("UPDATE contrato SET valid_to = now() WHERE documento_id = 'BOE-B-2025-9399'")
    conn.commit()
    return conn


class TestElCpvDelAnuncio:
    def test_las_filas_son_exactas(self, sembrada):
        # 9304 una vez pese al repetido, con la etiqueta de su primera línea;
        # 9306 (lista ilegible) y 9399 (cerrada) no están.
        assert _leer(sembrada, "SELECT * FROM v_cpv_anuncio ORDER BY documento_id, cpv_codigo") == [
            ("BOE-B-2025-9301", "45000000", "Trabajos de construcción"),
            ("BOE-B-2025-9302", "45000000", "Trabajos de construcción"),
            ("BOE-B-2025-9302", "71000000",
             "Servicios de arquitectura, construcción, ingeniería e inspección"),
            ("BOE-B-2025-9303", "50700000",
             "Servicios de reparación y mantenimiento de equipos de edificios"),
            ("BOE-B-2025-9304", "71000000", "Servicios de ingeniería"),
            ("BOE-B-2025-9305", "45000000", "Trabajos de construcción"),
            ("BOE-B-2025-9307", "45000000", "Trabajos de construcción"),
        ]


class TestLaMarcaPorAdjudicacion:
    def test_una_fila_por_fila_de_v_adjudicacion(self, sembrada):
        columnas = "documento_id, coalesce(lote, '-'), adjudicatario_raw"
        orden = f"ORDER BY {columnas}"
        adjudicaciones = _leer(sembrada, f"SELECT {columnas} FROM v_adjudicacion {orden}")
        marca = {(f[0], f[1] or "-", f[3]): f[9] for f in FILAS}
        assert len(adjudicaciones) == 11
        assert _leer(
            sembrada, f"SELECT {columnas}, es_pyme FROM v_adjudicacion_pyme {orden}"
        ) == [(*fila, marca[fila]) for fila in adjudicaciones]


class TestLasCompaneras:
    CONSULTA = "SELECT * FROM v_cobertura_paginas ORDER BY figura"

    def test_sin_periodo(self, sembrada):
        assert _leer(sembrada, self.CONSULTA) == [
            # 9306 G suma una fila marcada: 4 de 11 (eran 10).
            ("contratos", "adjudicatario sin marca PYME", None, Decimal("4"), Decimal("11"),
             "contratos vigentes"),
            ("contratos", "lote sin CPV legible", None, Decimal("1"), Decimal("8"),
             "lotes vigentes"),
        ]

    def test_con_periodo(self, sembrada):
        consulta = "SELECT figura, numerador, denominador, poblacion FROM v_cobertura_paginas"
        assert sorted(_leer(sembrada, consulta, ENERO)) == [
            ("adjudicatario sin marca PYME", Decimal("2"), Decimal("5"),
             "contratos vigentes, del periodo"),
            ("lote sin CPV legible", Decimal("0"), Decimal("5"), "lotes vigentes, del periodo"),
        ]
        # Febrero: 9304/1 A y B, 9305/1 C y G, 9306 H y G; sin marca B y H.
        assert sorted(_leer(sembrada, consulta, FEBRERO)) == [
            ("adjudicatario sin marca PYME", Decimal("2"), Decimal("6"),
             "contratos vigentes, del periodo"),
            ("lote sin CPV legible", Decimal("1"), Decimal("3"), "lotes vigentes, del periodo"),
        ]

    def test_las_columnas_son_las_de_v_cobertura(self, conn):
        consulta = (
            "SELECT column_name, data_type FROM information_schema.columns"
            " WHERE table_name = %s ORDER BY ordinal_position"
        )
        paginas = conn.execute(consulta, ("v_cobertura_paginas",)).fetchall()
        assert paginas
        assert paginas == conn.execute(consulta, ("v_cobertura",)).fetchall()


class TestLaMetricaCpv:
    CONSULTA = "SELECT * FROM v_metrica_cpv ORDER BY cpv_codigo NULLS LAST"

    def test_sin_periodo(self, sembrada):
        # 45: 9301, 9302, 9305 y 9307, 100 + 200 + 600 + 33; 71: 9302 y 9304,
        # 200 + 1.000; la fila NULL es 9306.
        assert _leer(sembrada, self.CONSULTA) == [
            ("contratos", "45000000", "Trabajos de construcción", 4, 4, Decimal("933.00")),
            ("contratos", "50700000",
             "Servicios de reparación y mantenimiento de equipos de edificios",
             1, 2, Decimal("700.00")),
            ("contratos", "71000000",
             "Servicios de arquitectura, construcción, ingeniería e inspección"
             " | Servicios de ingeniería",
             2, 2, Decimal("1200.00")),
            ("contratos", None, None, 1, 1, Decimal("50.00")),
        ]

    def test_con_periodo(self, sembrada):
        assert _leer(sembrada, self.CONSULTA, ENERO) == [
            ("contratos", "45000000", "Trabajos de construcción", 3, 3, Decimal("333.00")),
            ("contratos", "50700000",
             "Servicios de reparación y mantenimiento de equipos de edificios",
             1, 2, Decimal("700.00")),
            ("contratos", "71000000",
             "Servicios de arquitectura, construcción, ingeniería e inspección",
             1, 1, Decimal("200.00")),
        ]
        assert _leer(sembrada, self.CONSULTA, FEBRERO) == [
            ("contratos", "45000000", "Trabajos de construcción", 1, 1, Decimal("600.00")),
            ("contratos", "71000000", "Servicios de ingeniería", 1, 1, Decimal("1000.00")),
            ("contratos", None, None, 1, 1, Decimal("50.00")),
        ]

    def test_no_se_suma_entre_codigos(self, sembrada):
        # 9302 cuenta bajo dos códigos: 9 lotes donde hay 8, y sus 200 dos veces.
        assert _leer(sembrada, "SELECT sum(lotes), sum(euros) FROM v_metrica_cpv") == [
            (9, Decimal("2883.00"))]
        assert _leer(sembrada, "SELECT sum(lotes), sum(euros) FROM v_metrica_procedimiento") == [
            (8, Decimal("2683.00"))]


class TestLaMetricaPyme:
    CONSULTA = "SELECT * FROM v_metrica_pyme ORDER BY nif_organo"

    def test_sin_periodo(self, sembrada):
        # UNO: 9301 y 9303/1 todo marcado, 9302 y 9303/2 sin marca, 9304/1
        # mixto. DOS: 9305/1 todo marcado (C y G), 9306 mixto (G marcado, H
        # no): 4 adjudicaciones, 3 marcadas, 600 todo marcado y 50 mixto. 9307
        # no tiene comprador y no está.
        assert _leer(sembrada, self.CONSULTA) == [
            ("contratos", UNO, 6, 3, 5, 2, Decimal("2000.00"), Decimal("400.00"),
             Decimal("1000.00")),
            ("contratos", DOS, 4, 3, 2, 1, Decimal("650.00"), Decimal("600.00"),
             Decimal("50.00")),
        ]

    def test_con_periodo_y_suma_por_meses(self, sembrada):
        enero = _leer(sembrada, self.CONSULTA, ENERO)
        febrero = _leer(sembrada, self.CONSULTA, FEBRERO)
        assert enero == [
            ("contratos", UNO, 4, 2, 4, 2, Decimal("1000.00"), Decimal("400.00"), Decimal("0")),
        ]
        assert febrero == [
            ("contratos", UNO, 2, 1, 1, 0, Decimal("1000.00"), Decimal("0"), Decimal("1000.00")),
            ("contratos", DOS, 4, 3, 2, 1, Decimal("650.00"), Decimal("600.00"),
             Decimal("50.00")),
        ]
        # Cada lote tiene un mes y un comprador: por comprador, enero más
        # febrero es lo de sin periodo, columna a columna.
        suma: dict[str, list] = {}
        for fila in enero + febrero:
            previa = suma.setdefault(fila[1], [0] * 7)
            suma[fila[1]] = [x + y for x, y in zip(previa, fila[2:])]
        assert [("contratos", organo, *cifras) for organo, cifras in sorted(suma.items())] == (
            _leer(sembrada, self.CONSULTA))


class TestElChatNoVeLoQueAnade0039:
    """DAb-1: `0039` sólo añade relaciones que el chat no lee, y el texto del
    esquema que lee el chat (`pregunta/esquema.texto_del_esquema`, del que sale
    la huella del prompt, `instrucciones.HUELLA`) es el mismo antes y después, en la forma
    de `tests/db/test_retraso_convocante.py::TestElChatNoVeLoQueAnade0038`.

    Antes es una base con las migraciones anteriores a `0039` y los roles sin los
    `GRANT` de sus relaciones (`base_demo.roles_sin`), que en ella no existen;
    después, la misma base con `0039` y los roles enteros, como al desplegar."""

    def _texto_del_chat(self, conexion_bd, dsn_contenedor, sin: tuple[str, ...]) -> str:
        aplicar_roles(conexion_bd, sin=sin)
        conn = conectar(dsn_de_rol(dsn_contenedor, conexion_bd.info.dbname, esquema.ROL_CHAT))
        try:
            return esquema.texto_del_esquema(conn)
        finally:
            conn.close()

    def test_el_texto_del_esquema_del_chat_no_cambia(self, conexion_bd, dsn_contenedor, tmp_path):
        # Ninguna está en la lista del chat (y así ni en su `SET` del bloque generado).
        assert set(RELACIONES_DE_0039).isdisjoint(esquema.RELACIONES_CHAT)
        # Sin ellas, el fichero pierde exactamente una línea por relación, el
        # `GRANT` del rol de las páginas, y ninguna otra línea las nombra.
        lineas = ROLES_SQL.read_text(encoding="utf-8").splitlines()
        sin_ellas = roles_sin(RELACIONES_DE_0039).splitlines()
        assert len(lineas) - len(sin_ellas) == len(RELACIONES_DE_0039)
        concesiones = [f"GRANT SELECT ON public.{r} TO {esquema.ROL_PAGINAS};"
                       for r in sorted(RELACIONES_DE_0039)]
        assert [l for l in lineas if l not in sin_ellas] == concesiones
        nombre = re.compile(r"\b(?:" + "|".join(RELACIONES_DE_0039) + r")\b")
        assert [l for l in lineas if nombre.search(l)] == concesiones

        antes_de_0039 = tmp_path / "migraciones"
        antes_de_0039.mkdir()
        for fichero in sorted(DIRECTORIO_POR_DEFECTO.glob("*.sql")):
            if fichero.name < "0039":
                shutil.copy(fichero, antes_de_0039 / fichero.name)
        aplicar(conexion_bd, antes_de_0039)
        conexion_bd.commit()
        antes = self._texto_del_chat(conexion_bd, dsn_contenedor, RELACIONES_DE_0039)

        shutil.copy(DIRECTORIO_POR_DEFECTO / "0039_cpv_pyme_paginas.sql", antes_de_0039)
        assert aplicar(conexion_bd, antes_de_0039) == ["0039_cpv_pyme_paginas"]
        conexion_bd.commit()
        despues = self._texto_del_chat(conexion_bd, dsn_contenedor, ())

        assert despues == antes
        assert "cpv" not in despues.lower()
        assert "pyme" not in despues.lower()


def test_el_rol_de_las_paginas_lee_las_nuevas(conexion_migrada, dsn_contenedor):
    """DAb-1: el bloque generado de `roles_demo.sql` concede al rol de las
    páginas cada relación de `0039` que leen sus comandos. Una que faltara sería
    un 503 en `/metricas` (o en `/ficha`) el día del despliegue."""
    aplicar_roles(conexion_migrada)
    conn = conectar(
        dsn_de_rol(dsn_contenedor, conexion_migrada.info.dbname, esquema.ROL_PAGINAS))
    denegadas = []
    try:
        for relacion in RELACIONES_DE_0039:
            try:
                conn.execute(sql.SQL("SELECT count(*) FROM public.{}").format(
                    sql.Identifier(relacion))).fetchone()
            except psycopg.errors.InsufficientPrivilege:
                denegadas.append(relacion)
            finally:
                conn.rollback()
    finally:
        conn.close()
    assert RELACIONES_DE_0039
    assert denegadas == []
