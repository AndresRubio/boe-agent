"""El periodo de `v_cobertura` (`migraciones/0036_cobertura_periodo.sql`, unidad A8b,
diseño `docs/superpowers/specs/2026-10-17-unidad-a8b-cobertura-periodo-design.md` §4).

Quien lee pone los dos ajustes de `0033` (`SET LOCAL boe.periodo_desde` y
`boe.periodo_hasta`) y cada fila periodizada de `v_cobertura` cuenta sólo lo
del periodo: concesiones por `fecha_concesion`, registros de BDNS y días por su
`ventana`, contratos por el día del BOE de su anuncio. Su `poblacion` lleva
entonces `cobertura.MARCA_DEL_PERIODO` detrás; sin periodo, ni la marca ni
ninguna otra cosa cambia: las filas de `0032`, byte a byte, y una más
(`contrato sin fecha de publicación`, DA8b-5).

La siembra (`sembrada`) cubre cada rama en enero y en febrero de 2025, con
cifras distintas en cada mes, y las ventanas de L0, los días de la cola y los
del BOE de un mes posterior (septiembre de 2026, como las tres de L0-dev en
5433). Las cifras esperadas de cada figura, a mano, están en `CIFRAS`, y de
dónde sale cada una en el docstring de `sembrada`. Las filas de `0032` se leen
de su cuerpo, creado como vista temporal en la misma base (`v_cobertura_0032`).

Cada lectura va en su propia transacción, deshecha al final (`_leer` de
`tests/db/test_periodo.py`): el periodo de una no llega a la siguiente.
"""

from __future__ import annotations

import hashlib
import shutil
from collections import Counter
from decimal import Decimal

import pytest
from psycopg import sql

from boe_agent.comandos.cobertura import MARCA_DEL_PERIODO
from boe_agent.db.conexion import conectar
from boe_agent.db.convocantes import proyectar_convocantes
from boe_agent.db.migraciones import DIRECTORIO_POR_DEFECTO, aplicar
from boe_agent.db.organos import proyectar_organos
from boe_agent.db.rutas import clasificar_rutas
from boe_agent.pregunta import ejecucion, esquema
from tests.apoyo.base_demo import RELACIONES_DE_0039, VISTAS_DE_0038, aplicar_roles, dsn_de_rol
from tests.apoyo.migracion_texto import RAIZ, cuerpo_de_vista
from tests.db.test_periodo import _leer
from tests.db.test_vistas import (
    CADA_CASO,
    FORMALIZACION,
    LICITACION,
    ORGANO_DOS,
    ORGANO_UNO,
    _adjudicacion,
    _cuarentenar_registro,
    _sembrar_cada_caso,
    _sembrar_concesiones,
    _sembrar_contratos,
    _sembrar_entidad,
    _sembrar_observacion_boe,
    _sembrar_recogida,
)

pytestmark = pytest.mark.db

ENERO = ("2025-01-01", "2025-02-01")
FEBRERO = ("2025-02-01", "2025-03-01")
SEPTIEMBRE_DE_2026 = ("2026-09-01", "2026-10-01")
#: De enero de 2025 a septiembre de 2026: todo lo sembrado con fecha.
TODO_LO_SEMBRADO = ("2025-01-01", "2026-10-01")
SIN_DATOS = ("2024-01-01", "2024-02-01")

ALFA = "A08435356"
BETA = "B96863766"
#: Sin fila en `entidad`.
CE = "Q2866001G"

#: La recogida de cada página de L0 sembrada: posterior a todas sus ventanas,
#: así que `v_ventanas_barridas` las cuenta todas como barridas.
RECOGIDA = "2026-09-14T10:00:00Z"

#: Un lote entero retirado (8105 lote 3): su única versión está cerrada.
RETIRADO_ENTERO = ("BOE-B-2025-8105", "3", ALFA, "ALFA, S.A.", "55.00", ORGANO_UNO, "1")
#: El contrato de `con_un_contrato_sin_anuncio`, sin fila en `l0_documentos`.
SIN_ANUNCIO = ("BOE-B-2025-8199", None, ALFA, "ALFA, S.A.", "77.00", ORGANO_DOS, "1")

#: El día del BOE de cada anuncio de L0 (8103, descargado dos veces); 8140 es
#: una licitación, el resto formalizaciones.
DIAS = {
    "BOE-B-2025-8101": "2025-01-01",
    "BOE-B-2025-8102": "2025-01-20",
    "BOE-B-2025-8103": "2025-01-31",
    "BOE-B-2025-8160": "2025-01-15",
    "BOE-B-2025-8140": "2025-01-25",
    "BOE-B-2025-8104": "2025-02-01",
    "BOE-B-2025-8105": "2025-02-14",
    "BOE-B-2025-8106": "2025-02-20",
    "BOE-B-2025-8107": "2025-02-28",
    "BOE-B-2025-8108": "2025-02-05",
    "BOE-B-2025-8150": "2025-02-11",
    "BOE-B-2025-8170": "2025-02-12",
}

#: `(libro, figura) -> (sin periodo, enero, febrero)`, cada uno `(numerador,
#: denominador)`, a mano desde el docstring de `sembrada`. Son las 31 filas
#: sin ventana que siguen el periodo (diseño §1.2).
CIFRAS = {
    ("concesiones", "cuarentena"): ((5, 9), (1, 4), (4, 5)),
    ("concesiones", "cuarentena con concesion vigente"): ((3, 5), (1, 1), (2, 4)),
    ("concesiones", "no atribuidos"): ((2, 7), (1, 4), (1, 3)),
    ("concesiones", "dinero no atribuido"): ((8, 625), (5, 115), (3, 510)),
    ("concesiones", "bandera blanda"): ((1, 7), (0, 4), (1, 3)),
    ("concesiones", "descartes de L0"): ((5, 16), (1, 4), (4, 7)),
    ("concesiones", "ventanas de L0 sin reflejo en L1"): ((3, 6), (1, 2), (1, 3)),
    ("concesiones", "sin convocante en la dimension"): ((1, 7), (0, 4), (1, 3)),
    ("concesiones", "dinero de beneficiario sin tipo"): ((510, 610), (10, 110), (500, 500)),
    ("concesiones", "beneficiario sin fila en entidad"): ((1, 5), (0, 3), (1, 2)),
    ("concesiones", "retraso negativo"): ((1, 7), (0, 4), (1, 3)),
    ("concesiones", "dias en dead_letter"): ((1, 4), (1, 2), (0, 2)),
    ("concesiones", "registros retirados"): ((1, 8), (0, 4), (1, 4)),
    ("concesiones", "dinero retirado"): ((120, 745), (0, 115), (120, 630)),
    ("concesiones", "convocatoria sin ruta clasificada"): ((1, 3), (1, 3), (1, 2)),
    ("concesiones", "dinero de convocatoria sin ruta"): ((50, 625), (40, 115), (10, 510)),
    ("contratos", "cuarentena"): ((3, 10), (2, 4), (1, 6)),
    ("contratos", "cuarentena con contrato vigente"): ((1, 3), (1, 2), (0, 1)),
    ("contratos", "formalizaciones de L0 sin contrato ni cuarentena"): ((1, 11), (0, 4), (1, 7)),
    ("contratos", "adjudicatario sin clave"): ((6, 17), (3, 8), (3, 9)),
    ("contratos", "dinero sin clave"): ((140, 4990), (100, 1850), (40, 3140)),
    ("contratos", "ventanas cuya última observación es fallo"): ((2, 6), (1, 2), (0, 2)),
    ("contratos", "comprador sin fila en organo"): ((0, 17), (0, 8), (0, 9)),
    ("contratos", "contrato sin comprador"): ((0, 17), (0, 8), (0, 9)),
    ("contratos", "dias en dead_letter"): ((3, 5), (0, 1), (2, 3)),
    ("contratos", "registros retirados"): ((2, 19), (1, 9), (1, 10)),
    ("contratos", "dinero retirado"): ((55, 5045), (0, 1850), (55, 3195)),
    ("contratos", "lote sin procedimiento"): ((1, 11), (0, 5), (1, 6)),
    ("contratos", "lote adjudicado en 0,00 euros"): ((2, 11), (0, 5), (2, 6)),
    ("contratos", "lote con varios adjudicatarios"): ((5, 11), (2, 5), (3, 6)),
    ("contratos", "dinero en lotes compartidos"): ((1550, 4990), (750, 1850), (800, 3140)),
}

#: Las tres filas sin ventana que no tienen fecha, escritas por su nombre: una
#: figura nueva tiene que elegir (diseño §4). Sus cifras, en `sembrada`, con y
#: sin periodo.
SIN_FECHA = {
    ("concesiones", "beneficiario sin tipo de entidad"): (1, 2),
    ("contratos", "comprador sin dominio mapeado"): (1, 2),
    ("contratos", "contrato sin fecha de publicación"): (0, 17),
}

#: Las filas con ventana de `sembrada`: `(libro, figura) -> {ventana: (n, d)}`.
POR_VENTANA = {
    ("concesiones", "descartes de L0"): {
        "2025-01-10": (1, 3), "2025-01-31": (0, 1), "2025-02-01": (1, 3), "2025-02-14": (3, 3),
        "2025-02-20": (0, 1), "2026-09-03": (0, 5),
    },
    ("concesiones", "ventanas del mes barridas"): {
        "2025-01": (2, 31), "2025-02": (3, 28), "2026-09": (1, 30),
    },
    ("contratos", "completitud del sumario"): {
        "2025-01-02": (5, 5), "2025-02-01": (2, 2), "2025-02-04": (3, 4), "2026-09-06": (1, 1),
    },
}

#: La fila nueva de `0036` (DA8b-5) en `con_un_contrato_sin_anuncio`, como texto.
FILA_NUEVA = (
    "contratos", "contrato sin fecha de publicación", None, "1", "18",
    "contratos vigentes (sin anuncio en L0: fuera de todo periodo)",
)

CONSULTA = ("SELECT libro, figura, ventana, numerador, denominador, poblacion"
            " FROM v_cobertura")
#: Las filas como texto: `numeric` con su escala, para comparar byte a byte.
CONSULTA_TEXTO = ("SELECT libro, figura, ventana, numerador::text, denominador::text,"
                  " poblacion FROM {}")


FIGURA_REFLEJO = "ventanas de L0 sin reflejo en L1"
#: Lo que `0043` (R-2) añade a la `poblacion` de `FIGURA_REFLEJO`, y nada más.
COLA_DE_LA_POBLACION = ", y una ventana cuyo recorte no cuadra cuenta como sin reflejo)"


def con_la_poblacion_de_0043(filas) -> list:
    """Las filas de una vista anterior de `v_cobertura` (`0032`, `0036`, `0040`)
    con la única diferencia que `0043` introduce: el texto de la `poblacion` de
    `FIGURA_REFLEJO`, que ahora dice qué pasa con una ventana cuyo recorte no
    cuadra. Cada fila lleva la figura en la posición 1 y la `poblacion` al
    final, sea cual sea la forma de la fila. Falla si el texto que cambia no es
    el que `0040` y sus anteriores escribían: no disfraza otras diferencias."""
    cambiadas = []
    for fila in filas:
        if fila[1] == FIGURA_REFLEJO:
            assert fila[-1].count("no se ven)") == 1, fila[-1]
            fila = (*fila[:-1], fila[-1].replace("no se ven)", "no se ven" + COLA_DE_LA_POBLACION))
        cambiadas.append(tuple(fila))
    return cambiadas


def _por_clave(filas: list) -> dict:
    """`(libro, figura, ventana) -> (numerador, denominador, poblacion)`."""
    salida = {(l, f, v): (n, d, p) for l, f, v, n, d, p in filas}
    assert len(salida) == len(filas), "dos filas con la misma clave"
    return salida


def _cifras(conn, periodo=None) -> dict:
    return _por_clave(_leer(conn, CONSULTA, periodo))


def _cifras_con(conn, ajustes: dict[str, str]) -> dict:
    """`_cifras` con sólo los ajustes de `ajustes` puestos (`SET LOCAL`), en una
    transacción deshecha al final."""
    try:
        for nombre, valor in ajustes.items():
            conn.execute(sql.SQL("SET LOCAL {} = {}").format(
                sql.Identifier(*nombre.split(".")), sql.Literal(valor)))
        return _por_clave(conn.execute(CONSULTA).fetchall())
    finally:
        conn.rollback()


def _sin_ventana(cifras: dict) -> dict:
    return {(l, f): par for (l, f, v), par in cifras.items() if v is None}


def _con_ventana(cifras: dict) -> dict:
    salida: dict = {}
    for (l, f, v), (n, d, _) in cifras.items():
        if v is not None:
            salida.setdefault((l, f), {})[v] = (n, d)
    return salida


def _par(n, d) -> tuple[Decimal, Decimal]:
    return Decimal(n), Decimal(d)


def _c(i: int, dia: str, nif: str | None, euros: str, convocatoria: int, **cambios) -> dict:
    """Una concesión vigente con identidad propia (`id`, `cod_concesion`, hashes)."""
    fila = {
        "id": 930_000 + i,
        "cod_concesion": f"P{930_000 + i}",
        "content_hash": f"{930_000 + i:064x}",
        "fila_hash": f"{930_000 + i:064x}",
        "fecha_concesion": dia,
        "fecha_alta": "2025-03-05",
        "nif_beneficiario": nif,
        "importe": Decimal(euros),
        "ayuda_equivalente": Decimal(euros),
        "id_convocatoria": convocatoria,
        "numero_convocatoria": f"NC{convocatoria}",
        "convocatoria": {1: "CONVOCATORIA", 2: "OTRA CONVOCATORIA",
                         3: "TERCERA CONVOCATORIA"}[convocatoria],
    }
    fila.update(cambios)
    return fila


def _version_cerrada(i: int, id_: int, dia: str, euros: str, desde: str, hasta: str) -> dict:
    """Una versión cerrada del registro `id_` (su `cod_concesion` es `P<id_>`)."""
    return {
        "id": id_, "cod_concesion": f"P{id_}",
        "content_hash": f"{940_000 + i:064x}", "fila_hash": f"{940_000 + i:064x}",
        "fecha_concesion": dia, "fecha_alta": "2025-03-05",
        "nif_beneficiario": ALFA, "importe": Decimal(euros), "ayuda_equivalente": Decimal(euros),
        "valid_from": desde, "valid_to": hasta,
    }


def _anunciar(conn, documento_id: str, dia: str, *, descargas: int = 1) -> list:
    """Una fila de `l0_documentos` por descarga; devuelve sus `fetched_at`."""
    contenido = LICITACION if documento_id.endswith("8140") else FORMALIZACION
    recogidas = []
    for vez in range(descargas):
        fetched_at = f"2026-09-14T10:0{vez}:00Z"
        conn.execute(
            "INSERT INTO l0_documentos (fuente, endpoint, ventana, documento_id,"
            " fetched_at, contenido, content_hash, source_url, parser_version)"
            " VALUES ('boe', 'anuncio', %s, %s, %s, %s, %s,"
            " 'https://www.boe.es/x', 'test-cobertura-periodo')",
            (dia, documento_id, fetched_at, contenido,
             hashlib.sha256(f"{documento_id}/{vez}".encode()).hexdigest()),
        )
        recogidas.append(fetched_at)
    return recogidas


def _cuarentenar_anuncio(conn, documento_id: str, dia: str, fetched_at: str) -> None:
    conn.execute(
        "INSERT INTO contrato_cuarentena (fuente, endpoint, ventana, documento_id,"
        " fetched_at, invariante, detalle, parser_version)"
        " VALUES ('boe', 'anuncio', %s, %s, %s, 'sin_importe', 'sintetico',"
        " 'test-cobertura-periodo')",
        (dia, documento_id, fetched_at),
    )


def _encolar(conn, fuente: str, dias: dict[str, str]) -> None:
    for dia, estado in dias.items():
        muerto = estado == "dead_letter"
        conn.execute(
            "INSERT INTO cola_de_trabajo (fuente, ventana, estado, intentos, ultimo_error)"
            " VALUES (%s, %s, %s, %s, %s)",
            (fuente, dia, estado, 5 if muerto else 0, "TransportError" if muerto else None),
        )


@pytest.fixture
def sembrada(conexion_migrada):
    """Los dos libros en enero y febrero de 2025, y L0, la cola y el BOE también
    en septiembre de 2026.

    Concesiones vigentes (`_c`), fecha de alta el 5 de marzo salvo g5:

    ===  ==========  =====  =====  ====  =======================================
    g    día         NIF    euros  conv  además
    ===  ==========  =====  =====  ====  =======================================
    0    2025-01-10  ALFA   60     1
    1    2025-01-31  BETA   10     1
    2    2025-01-15  -      5      2     no atribuida
    3    2025-02-01  BETA   500    1     una versión cerrada antes, 2025-01-25, 450
    4    2025-02-10  CE     7      3     CE sin fila en `entidad`
    5    2025-02-20  -      3      3     importe 2 (bandera), alta el 19 (retraso
                                         negativo), otro `nivel2` (sin convocante)
    6    2025-01-20  ALFA   40     3
    ===  ==========  =====  =====  ====  =======================================

    Enero: 4 concesiones, 115 €; febrero: 3, 510 €. ALFA es `empresa` y BETA
    `sin_clasificar` (1 de 2 entidades con NIF). La convocatoria 3 se siembra
    después de `clasificar_rutas`, así que no tiene ruta, y concede en los dos
    meses; la 1 también, con ruta. W1 es un registro retirado: dos versiones
    cerradas, la de enero (20, 100 €) y la última, de febrero (3, 120 €).
    Últimas versiones: enero g0, g1, g2, g6 (115 €); febrero g3, g4, g5, W1
    (630 €, 120 retirados). Con el filtro antes del `DISTINCT ON`, enero vería
    como últimas la versión cerrada de g3 y la primera de W1.

    Cuarentena de BDNS, abierta: q1 en 2025-01-10 con el `id` de g0 y dos filas
    (dos `parser_version`, un registro); q2 en 2025-02-14 sin `id`; q3 en
    2025-02-20 con el `id` de g5; q4 en 2025-02-01 con el `id` de g3 y q5 en
    2025-02-01 sin `id`. Los registros intentados son los de las concesiones
    vigentes más q2 y q5: enero 4, febrero 5.

    El 1 de febrero es el borde de los dos periodos de un mes: cada tabla que
    `v_cobertura` filtra por el texto de `ventana` tiene una fila ese día (q4 y
    q5, una página de L0, un día de cada cola y una observación del BOE), así
    que un `<` escrito `<=` la mete en enero y un `>=` escrito `>` la saca de
    febrero.

    L0 de BDNS, una página por ventana, `(registros, descartados)`: 2025-01-10
    (2, 1), 2025-01-31 (1, 0), 2025-02-01 (2, 1), 2025-02-14 (0, 3), 2025-02-20
    (1, 0), 2026-09-03 (5, 0). En L1 cada una tiene 1, 1, 2 (g3 y q5), 1 (q2),
    1 y 0 registros: sin reflejo 2025-01-10, 2025-02-14 y 2026-09-03.

    Contratos: los de `_sembrar_cada_caso` (su docstring da los lotes) y 8108
    (BETA, 2.000, febrero); retirados, el de GAMMA en 8103 lote 1 (el lote
    sigue vivo) y 8105 lote 3 entero (55 €). Por `DIAS`, enero tiene 8101,
    8102 y 8103 (8 filas, 5 lotes, 1.850 €) y febrero 8104-8108 (9 filas, 6
    lotes, 3.140 €). Cuarentena abierta en 8160 (enero, sin contrato), 8103
    (enero, con contratos) y 8170 (febrero, sin contrato). 8150 (febrero) es
    una formalización en L0 sin contrato ni cuarentena.

    BOE, la última observación de cada día: 2025-01-02 completo 5/5,
    2025-01-03 fallo, 2025-02-01 completo 2/2, 2025-02-04 incompleto 3/4 (tras
    un fallo), 2026-09-05 fallo, 2026-09-06 completo 1/1. Cola de BDNS:
    2025-01-05 en `dead_letter`, 2025-01-06, 2025-02-01 y 2025-02-07 hechos;
    del BOE: 2025-01-08 hecho, 2025-02-01 y 2025-02-09 en `dead_letter`,
    2025-02-10 pendiente, 2026-09-11 en `dead_letter`."""
    conn = conexion_migrada
    _sembrar_entidad(conn, ALFA, "EMPRESA ALFA", "empresa")
    _sembrar_entidad(conn, BETA, "EMPRESA BETA", "sin_clasificar")
    _sembrar_concesiones(conn, [
        _c(0, "2025-01-10", ALFA, "60", 1),
        _c(1, "2025-01-31", BETA, "10", 1),
        _c(2, "2025-01-15", None, "5", 2),
        _c(3, "2025-02-01", BETA, "500", 1),
    ])
    proyectar_convocantes(conn)
    clasificar_rutas(conn)
    _sembrar_concesiones(conn, [
        _c(4, "2025-02-10", CE, "7", 3),
        _c(5, "2025-02-20", None, "3", 3, importe=Decimal("2"), ayuda_supera_importe=True,
           fecha_alta="2025-02-19", nivel2="MINISTERIO DE Z"),
        _c(6, "2025-01-20", ALFA, "40", 3),
    ])
    _sembrar_concesiones(conn, [
        _version_cerrada(0, 930_003, "2025-01-25", "450", "2026-09-01", "2026-09-02"),
        _version_cerrada(1, 930_100, "2025-01-20", "100", "2026-09-01", "2026-09-05"),
        _version_cerrada(2, 930_100, "2025-02-03", "120", "2026-09-05", "2026-09-10"),
    ])
    for ventana, registros, descartados in (
        ("2025-01-10", 2, 1), ("2025-01-31", 1, 0), ("2025-02-01", 2, 1), ("2025-02-14", 0, 3),
        ("2025-02-20", 1, 0), ("2026-09-03", 5, 0),
    ):
        _sembrar_recogida(conn, ventana, fetched_at=RECOGIDA, registros=registros,
                          descartados=descartados, total_elements=registros + descartados)
    for parser in ("p1", "p2"):
        _cuarentenar_registro(conn, id_origen=930_000, fetched_at=RECOGIDA,
                              ventana="2025-01-10", parser_version=parser)
    _cuarentenar_registro(conn, id_origen=None, fetched_at=RECOGIDA, ventana="2025-02-14",
                          posicion=1)
    _cuarentenar_registro(conn, id_origen=930_005, fetched_at=RECOGIDA, ventana="2025-02-20")
    _cuarentenar_registro(conn, id_origen=930_003, fetched_at=RECOGIDA, ventana="2025-02-01")
    _cuarentenar_registro(conn, id_origen=None, fetched_at=RECOGIDA, ventana="2025-02-01",
                          posicion=1)

    _sembrar_cada_caso(conn)
    _sembrar_contratos(conn, [
        _adjudicacion(40, ("BOE-B-2025-8108", None, BETA, "BETA, S.L.", "2000.00",
                           ORGANO_UNO, "1")),
        _adjudicacion(41, RETIRADO_ENTERO, valid_to="2026-09-23"),
    ])
    assert {caso[0] for caso in CADA_CASO} <= set(DIAS)
    recogidas = {documento_id: _anunciar(conn, documento_id, dia,
                                         descargas=2 if documento_id.endswith("8103") else 1)
                 for documento_id, dia in DIAS.items()}
    for documento_id in ("BOE-B-2025-8160", "BOE-B-2025-8103", "BOE-B-2025-8170"):
        _cuarentenar_anuncio(conn, documento_id, DIAS[documento_id], recogidas[documento_id][0])

    _sembrar_observacion_boe(conn, "2025-01-02", declarados=5, almacenados=5,
                             observado_en="2025-01-02 10:00:00+00")
    _sembrar_observacion_boe(conn, "2025-01-03", desenlace="fallo",
                             observado_en="2025-01-03 10:00:00+00")
    _sembrar_observacion_boe(conn, "2025-02-01", declarados=2, almacenados=2,
                             observado_en="2025-02-01 10:00:00+00")
    _sembrar_observacion_boe(conn, "2025-02-04", desenlace="fallo",
                             observado_en="2025-02-04 10:00:00+00")
    _sembrar_observacion_boe(conn, "2025-02-04", declarados=4, almacenados=3,
                             observado_en="2025-02-04 11:00:00+00")
    _sembrar_observacion_boe(conn, "2026-09-05", desenlace="fallo",
                             observado_en="2026-09-05 10:00:00+00")
    _sembrar_observacion_boe(conn, "2026-09-06", declarados=1, almacenados=1,
                             observado_en="2026-09-06 10:00:00+00")
    _encolar(conn, "bdns", {"2025-01-05": "dead_letter", "2025-01-06": "hecho",
                            "2025-02-01": "hecho", "2025-02-07": "hecho"})
    _encolar(conn, "boe", {"2025-01-08": "hecho", "2025-02-01": "dead_letter",
                           "2025-02-09": "dead_letter",
                           "2025-02-10": "pendiente", "2026-09-11": "dead_letter"})
    proyectar_organos(conn)
    conn.commit()
    return conn


@pytest.fixture
def con_un_contrato_sin_anuncio(sembrada):
    """`sembrada` y 8199: un contrato vigente (ALFA, órgano dos, 77 €, un lote
    sin número) cuyo anuncio no está en `l0_documentos`."""
    _sembrar_contratos(sembrada, [_adjudicacion(42, SIN_ANUNCIO)])
    sembrada.commit()
    return sembrada


def _crear_la_de_0032(conn) -> None:
    """`v_cobertura_0032`: el cuerpo de `0032` como vista temporal de la sesión."""
    texto = (RAIZ / "migraciones" / "0032_cuarentena_por_registro_y_reflejo.sql").read_text(
        encoding="utf-8")
    conn.execute(f"CREATE TEMP VIEW v_cobertura_0032 {cuerpo_de_vista(texto, 'v_cobertura')}")
    conn.commit()


class TestSinPeriodoLasFilasDe0032:
    def test_cada_fila_de_0032_byte_a_byte_y_una_mas(self, con_un_contrato_sin_anuncio):
        # DA8b-1, como texto: `numeric` con su escala, `poblacion` entera.
        conn = con_un_contrato_sin_anuncio
        _crear_la_de_0032(conn)
        antes = Counter(con_la_poblacion_de_0043(
            _leer(conn, CONSULTA_TEXTO.format("v_cobertura_0032"))))
        despues = Counter(_leer(conn, CONSULTA_TEXTO.format("v_cobertura")))
        # Las 33 sin ventana de `0032` y las 13 por ventana de `POR_VENTANA`.
        assert sum(antes.values()) == 33 + 13
        assert despues - antes == Counter([FILA_NUEVA])
        assert antes - despues == Counter()


class TestCadaCifraPorMes:
    @pytest.mark.parametrize("clave", CIFRAS, ids=lambda clave: "/".join(clave))
    def test_sin_periodo_en_enero_y_en_febrero(self, sembrada, clave):
        todo, enero, febrero = CIFRAS[clave]
        for periodo, esperado in ((None, todo), (ENERO, enero), (FEBRERO, febrero)):
            numerador, denominador, poblacion = _sin_ventana(_cifras(sembrada, periodo))[clave]
            assert (numerador, denominador) == _par(*esperado), (periodo, clave)
            assert poblacion.endswith(MARCA_DEL_PERIODO) == (periodo is not None), poblacion

    def test_las_filas_con_ventana_son_las_del_periodo(self, sembrada):
        assert _con_ventana(_cifras(sembrada)) == {
            clave: {v: _par(*par) for v, par in ventanas.items()}
            for clave, ventanas in POR_VENTANA.items()
        }
        for periodo, mes in ((ENERO, "2025-01"), (FEBRERO, "2025-02"),
                             (SEPTIEMBRE_DE_2026, "2026-09")):
            assert _con_ventana(_cifras(sembrada, periodo)) == {
                clave: {v: _par(*par) for v, par in ventanas.items() if v.startswith(mes)}
                for clave, ventanas in POR_VENTANA.items()
            }, mes


class TestUnPeriodoQueLoCubreTodo:
    def test_las_mismas_cifras_y_la_marca_en_las_31(self, sembrada):
        sin = _cifras(sembrada)
        con = _cifras(sembrada, TODO_LO_SEMBRADO)
        assert sin.keys() == con.keys()
        assert {k: (n, d) for k, (n, d, _) in con.items()} == {
            k: (n, d) for k, (n, d, _) in sin.items()}
        marcadas = {k for k, (_, _, p) in con.items() if p.endswith(MARCA_DEL_PERIODO)}
        assert marcadas == {(l, f, None) for l, f in CIFRAS}
        for clave in marcadas:
            assert con[clave][2] == sin[clave][2] + MARCA_DEL_PERIODO, clave
        assert {(l, f) for l, f, v in con.keys() - marcadas if v is None} == set(SIN_FECHA)
        assert not any(p.endswith(MARCA_DEL_PERIODO) for _, _, p in sin.values())


class TestUnSoloAjuste:
    """`metricas` y `cobertura` ponen siempre los dos ajustes; desde psql se
    puede poner uno. Uno solo es un periodo abierto por el otro lado, con la
    marca: `desde` sin `hasta`, de ese día en adelante; `hasta` sin `desde`,
    todo lo anterior a ese día. Ninguno toma el valor del otro."""

    def test_solo_desde_es_desde_ese_dia_en_adelante(self, sembrada):
        assert _cifras_con(sembrada, {"boe.periodo_desde": "2025-02-01"}) == _cifras(
            sembrada, ("2025-02-01", "9999-01-01"))

    def test_solo_hasta_es_todo_lo_anterior(self, sembrada):
        # En `sembrada` no hay nada antes de enero de 2025: es enero, con sus
        # cifras de `CIFRAS` y la marca.
        cifras = _cifras_con(sembrada, {"boe.periodo_hasta": "2025-02-01"})
        assert cifras == _cifras(sembrada, ENERO)
        assert {clave: (n, d) for clave, (n, d, p) in _sin_ventana(cifras).items()
                if clave in CIFRAS and p.endswith(MARCA_DEL_PERIODO)} == {
            clave: _par(*cifras_de[1]) for clave, cifras_de in CIFRAS.items()}


class TestUnPeriodoSinDatos:
    def test_cero_de_cero_ninguna_ventana_y_las_tres_sin_fecha_como_siempre(self, sembrada):
        cifras = _cifras(sembrada, SIN_DATOS)
        assert _con_ventana(cifras) == {}
        sin_ventana = _sin_ventana(cifras)
        assert {clave: (n, d) for clave, (n, d, _) in sin_ventana.items() if clave in CIFRAS} == {
            clave: _par(0, 0) for clave in CIFRAS}
        assert {clave: (n, d) for clave, (n, d, _) in sin_ventana.items()
                if clave not in CIFRAS} == {clave: _par(*par) for clave, par in SIN_FECHA.items()}


class TestLasAditivasSumanElTodo:
    """Diseño §1.3 y §4: mes a mes, numeradores y denominadores, cuentas y euros,
    suman la fila sin periodo. Septiembre de 2026 entra en la suma: las ventanas
    de L0, la cola y el BOE de ese mes no están en ningún periodo de 2025."""

    NO_SUMAN = {("concesiones", "convocatoria sin ruta clasificada")}

    def test_enero_febrero_y_septiembre_suman_sin_periodo(self, sembrada):
        sin = _sin_ventana(_cifras(sembrada))
        meses = [_sin_ventana(_cifras(sembrada, p)) for p in (ENERO, FEBRERO, SEPTIEMBRE_DE_2026)]
        for clave in CIFRAS.keys() - self.NO_SUMAN:
            for columna in (0, 1):
                assert sum(mes[clave][columna] for mes in meses) == sin[clave][columna], clave

    def test_una_convocatoria_de_dos_meses_cuenta_en_cada_uno_y_una_vez_en_el_todo(
        self, sembrada
    ):
        # Las convocatorias 1 (con ruta) y 3 (sin ella) conceden en enero y en
        # febrero; la 2, sólo en enero.
        clave = ("concesiones", "convocatoria sin ruta clasificada")
        cuentas = [_sin_ventana(_cifras(sembrada, p))[clave][:2] for p in (None, ENERO, FEBRERO)]
        assert cuentas == [_par(1, 3), _par(1, 3), _par(1, 2)]


class TestUnContratoSinAnuncio:
    """Diseño §4: un contrato cuyo anuncio no está en `l0_documentos` está en
    cada cifra de contratos sin periodo, en ninguna con periodo, y siempre en
    `contrato sin fecha de publicación`. 8199: una fila, un lote, 77 €, una clave
    vista, un anuncio con contrato."""

    SIN_PERIODO = {
        ("contratos", "cuarentena"): (3, 11),
        ("contratos", "adjudicatario sin clave"): (6, 18),
        ("contratos", "dinero sin clave"): (140, 5067),
        ("contratos", "comprador sin fila en organo"): (0, 18),
        ("contratos", "contrato sin comprador"): (0, 18),
        ("contratos", "registros retirados"): (2, 20),
        ("contratos", "dinero retirado"): (55, 5122),
        ("contratos", "lote sin procedimiento"): (1, 12),
        ("contratos", "lote adjudicado en 0,00 euros"): (2, 12),
        ("contratos", "lote con varios adjudicatarios"): (5, 12),
        ("contratos", "dinero en lotes compartidos"): (1550, 5067),
    }

    def _esperado(self, columna: int | None) -> dict:
        """Lo de `sembrada` (`columna` de `CIFRAS`, o lo de `SIN_PERIODO` si es
        `None`) y la fila nueva con 8199, sin periodo ni con él."""
        esperado = {clave: _par(*(self.SIN_PERIODO.get(clave, cifras[0]) if columna is None
                                  else cifras[columna]))
                    for clave, cifras in CIFRAS.items()}
        esperado.update({clave: _par(*par) for clave, par in SIN_FECHA.items()})
        esperado[("contratos", "contrato sin fecha de publicación")] = _par(1, 18)
        return esperado

    def test_en_todas_sin_periodo_en_ninguna_con_el_y_siempre_en_la_suya(
        self, con_un_contrato_sin_anuncio
    ):
        conn = con_un_contrato_sin_anuncio
        for periodo, columna in ((None, None), (ENERO, 1), (FEBRERO, 2), (TODO_LO_SEMBRADO, 0)):
            cifras = {clave: (n, d) for clave, (n, d, _) in _sin_ventana(_cifras(conn, periodo)).items()}
            assert cifras == self._esperado(columna), periodo


class TestElPeriodoNoSobreviveASuTransaccion:
    def test_la_transaccion_siguiente_lee_las_filas_de_0032(self, con_un_contrato_sin_anuncio):
        # `0033` (a): acabada una transacción con `SET LOCAL`, la sesión
        # devuelve '' y no NULO; `marca` y cada predicado lo leen como nada puesto.
        conn = con_un_contrato_sin_anuncio
        _crear_la_de_0032(conn)
        assert _leer(conn, "SELECT count(*) FROM v_cobertura", ENERO)
        assert _leer(conn, "SELECT current_setting('boe.periodo_desde', true)") == [("",)]
        assert _leer(conn, "SELECT desde, hasta, marca FROM v_periodo") == [(None, None, "")]
        antes = Counter(con_la_poblacion_de_0043(
            _leer(conn, CONSULTA_TEXTO.format("v_cobertura_0032"))))
        despues = Counter(_leer(conn, CONSULTA_TEXTO.format("v_cobertura")))
        assert despues - antes == Counter([FILA_NUEVA]) and not antes - despues


class TestLosRolesDeLaDemo:
    def test_las_paginas_ponen_el_periodo_y_leen_la_marca(self, sembrada, dsn_contenedor):
        # El rol de las páginas no lee `v_periodo` (`0033` (e)): la lee
        # `v_cobertura` con los derechos de su dueño.
        aplicar_roles(sembrada)
        paginas = conectar(dsn_de_rol(dsn_contenedor, sembrada.info.dbname, esquema.ROL_PAGINAS))
        try:
            cifras = _sin_ventana(_cifras(paginas, FEBRERO))
        finally:
            paginas.close()
        assert {clave for clave, (_, _, p) in cifras.items()
                if p.endswith(MARCA_DEL_PERIODO)} == set(CIFRAS)
        assert cifras[("concesiones", "no atribuidos")][:2] == _par(1, 3)

    def test_la_tarjeta_del_chat_lee_lo_de_0032_y_la_fila_nueva(
        self, con_un_contrato_sin_anuncio, dsn_contenedor
    ):
        # El chat no puede poner el periodo (`set_config` revocado, su guarda
        # sólo deja pasar un SELECT): su tarjeta lee lo de siempre.
        conn = con_un_contrato_sin_anuncio
        _crear_la_de_0032(conn)
        antes = con_la_poblacion_de_0043(
            _leer(conn, "SELECT libro, figura, numerador, denominador, poblacion"
                        " FROM v_cobertura_0032 WHERE ventana IS NULL"))
        aplicar_roles(conn)
        chat = conectar(dsn_de_rol(dsn_contenedor, conn.info.dbname, esquema.ROL_CHAT))
        try:
            tarjeta = ejecucion.cobertura_de(chat, {"concesiones", "contratos"})
        finally:
            chat.close()
        libro, figura, _, numerador, denominador, poblacion = FILA_NUEVA
        assert Counter(tarjeta) - Counter(antes) == Counter(
            [(libro, figura, Decimal(numerador), Decimal(denominador), poblacion)])
        assert not Counter(antes) - Counter(tarjeta)

    def test_el_texto_del_esquema_del_chat_no_cambia(self, conexion_bd, dsn_contenedor, tmp_path):
        # DA8b-1: `0036` no cambia ninguna columna, así que la huella del
        # prompt (`instrucciones.HUELLA`) tampoco. Antes, la base con las migraciones
        # anteriores a `0036`; después, la misma con `0036`. Los roles, enteros
        # las dos veces salvo las vistas de `0038` y `0039`, que la base no
        # tiene: `0036` no crea ninguna relación.
        def texto() -> str:
            aplicar_roles(conexion_bd, sin=VISTAS_DE_0038 + RELACIONES_DE_0039)
            chat = conectar(dsn_de_rol(dsn_contenedor, conexion_bd.info.dbname, esquema.ROL_CHAT))
            try:
                return esquema.texto_del_esquema(chat)
            finally:
                chat.close()

        anteriores = tmp_path / "migraciones"
        anteriores.mkdir()
        for fichero in sorted(DIRECTORIO_POR_DEFECTO.glob("*.sql")):
            if fichero.name < "0036":
                shutil.copy(fichero, anteriores / fichero.name)
        aplicar(conexion_bd, anteriores)
        conexion_bd.commit()
        antes = texto()
        shutil.copy(DIRECTORIO_POR_DEFECTO / "0036_cobertura_periodo.sql", anteriores)
        assert aplicar(conexion_bd, anteriores) == ["0036_cobertura_periodo"]
        conexion_bd.commit()
        assert texto() == antes
