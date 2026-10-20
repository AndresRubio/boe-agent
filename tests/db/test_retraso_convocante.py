"""El retraso de publicación por convocante de A6
(`migraciones/0038_retraso_convocante.sql`, diseño
`docs/superpowers/specs/2026-10-19-unidad-a6-retraso-por-convocante-design.md` §4).

Sintético, sembrado con los ayudantes de `tests/db/test_vistas.py`. El reparto,
en el docstring de `sembrada`; los cuantiles esperados se derivan ahí a mano con
la definición de `percentile_disc`, no se copian de la salida.
"""

import shutil

import pytest

from boe_agent.db.conexion import conectar
from boe_agent.db.migraciones import DIRECTORIO_POR_DEFECTO, aplicar
from boe_agent.pregunta import esquema
from tests.apoyo.base_demo import RELACIONES_DE_0039, ROLES_SQL, aplicar_roles, dsn_de_rol, roles_sin
from tests.db.test_vistas import (
    _concesiones_con_retrasos,
    _sembrar_concesiones,
    _sembrar_ventana_barrida,
)

pytestmark = pytest.mark.db

#: Los dos convocantes sembrados, con el triple crudo de sus concesiones.
UNO = ("ESTADO", "MINISTERIO UNO", "DIRECCION GENERAL UNO")
DOS = ("AUTONOMICA", "COMUNIDAD DOS", "CONSEJERIA DOS")
#: Un triple que ninguna grafía conoce: su concesión no tiene convocante.
SIN_GRAFIA = ("LOCAL", "AYUNTAMIENTO SIN FILA", None)


@pytest.fixture
def conn(conexion_migrada):
    return conexion_migrada


def _convocante(conn, triple: tuple) -> int:
    """Un convocante con una grafía igual a `triple`: la unión de
    `v_concesion_rollup` es por el triple crudo."""
    nivel1, nivel2, nivel3 = triple
    convocante_id = conn.execute(
        "INSERT INTO convocante (nivel1, nivel2, nivel3, concesiones_vigentes,"
        " ayuda_equivalente_vigente, grafias) VALUES (%s, %s, %s, 0, 0, 1) RETURNING id",
        (nivel1.lower(), nivel2.lower(), nivel3.lower() if nivel3 else None),
    ).fetchone()[0]
    conn.execute(
        "INSERT INTO convocante_grafia (convocante_id, nivel1_raw, nivel2_raw, nivel3_raw,"
        " veces) VALUES (%s, %s, %s, %s, 1)",
        (convocante_id, nivel1, nivel2, nivel3),
    )
    return convocante_id


def _de(triple: tuple, filas: list[dict]) -> list[dict]:
    nivel1, nivel2, nivel3 = triple
    for fila in filas:
        fila.update(nivel1=nivel1, nivel2=nivel2, nivel3=nivel3)
    return filas


@pytest.fixture
def sembrada(conn):
    """Enero de 2025, con el horizonte en 30 días: la ventana del 31 recogida
    el 2 de marzo (30 días) y la del 1, mucho más tarde; el horizonte es el
    mínimo. Febrero, sin ninguna ventana barrida.

    - UNO, enero: retrasos `{1, 10}` → min 1 · p50 1 · p90 10 · max 10, dos
      concesiones; p90 10 < 30, sin censura. Y una versión CERRADA de una de
      ellas (mismo `id`) con 500 días, que no cuenta.
    - DOS, enero: `{5, 40, 40}` → min 5 · p50 40 · p90 40 · max 40, tres
      concesiones; p90 40 >= 30, censurado.
    - Sin convocante, enero: una concesión de 7 días, fuera de la vista.
    - UNO, febrero: `{3}`, sin horizonte y sin marca (los dos NULOS).

    `v_retraso_publicacion` cuenta seis concesiones en enero (2 + 3 + 1) y una
    en febrero."""
    uno, dos = _convocante(conn, UNO), _convocante(conn, DOS)
    _sembrar_ventana_barrida(conn, "2025-01-31", "2025-03-02T12:00:00Z")
    _sembrar_ventana_barrida(conn, "2025-01-01", "2026-09-14T12:00:00Z")
    de_uno = _de(UNO, _concesiones_con_retrasos([("2025-01-10", [1, 10])]))
    cerrada = dict(de_uno[1], fecha_alta="2026-05-25", valid_from="2026-01-01T00:00:00Z",
                   valid_to="2026-02-01T00:00:00Z", fila_hash=f"{999_001:064x}")
    # La cerrada va en su propia siembra: `_sembrar_concesiones` toma las
    # columnas de la primera fila, y las demás no nombran `valid_to`.
    _sembrar_concesiones(conn, [cerrada])
    _sembrar_concesiones(conn, [
        *de_uno,
        *_de(DOS, _concesiones_con_retrasos([("2025-01-20", [5, 40, 40])], desde=10)),
        *_de(SIN_GRAFIA, _concesiones_con_retrasos([("2025-01-12", [7])], desde=20)),
        *_de(UNO, _concesiones_con_retrasos([("2025-02-05", [3])], desde=30)),
    ])
    return conn, uno, dos


def _filas(conn) -> list[tuple]:
    return conn.execute(
        "SELECT mes, convocante_id, concesiones, retraso_min, retraso_p50, retraso_p90,"
        " retraso_max, horizonte_dias, p90_censurado FROM v_retraso_convocante"
        " ORDER BY mes, convocante_id"
    ).fetchall()


class TestElRetrasoPorConvocante:
    def test_una_fila_por_mes_y_convocante_con_sus_cuantiles(self, sembrada):
        conn, uno, dos = sembrada
        assert _filas(conn) == [
            ("2025-01", uno, 2, 1, 1, 10, 10, 30, False),
            ("2025-01", dos, 3, 5, 40, 40, 40, 30, True),
            ("2025-02", uno, 1, 3, 3, 3, 3, None, None),
        ]

    def test_los_cuantiles_son_valores_observados(self, sembrada):
        # `{1, 10}`: `percentile_disc(0.5)` da 1, `percentile_cont` daría 5,5.
        conn, uno, _ = sembrada
        p50 = conn.execute(
            "SELECT retraso_p50 FROM v_retraso_convocante WHERE mes = '2025-01'"
            " AND convocante_id = %s", (uno,),
        ).fetchone()[0]
        assert p50 == 1

    def test_una_version_cerrada_no_cuenta(self, sembrada):
        # Diseño §1: unidas por `id` a secas, la versión cerrada de 500 días
        # entraba en el grupo de UNO.
        conn, uno, _ = sembrada
        assert conn.execute(
            "SELECT concesiones, retraso_max FROM v_retraso_convocante"
            " WHERE mes = '2025-01' AND convocante_id = %s", (uno,),
        ).fetchone() == (2, 10)

    def test_una_concesion_sin_convocante_no_entra_y_la_compañera_la_cuenta(self, sembrada):
        conn, _, _ = sembrada
        assert conn.execute(
            "SELECT count(*) FROM v_retraso_convocante WHERE convocante_id IS NULL"
        ).fetchone()[0] == 0
        assert conn.execute(
            "SELECT numerador, denominador FROM v_cobertura"
            " WHERE libro = 'concesiones' AND figura = 'sin convocante en la dimension'"
        ).fetchone() == (1, 7)

    def test_el_horizonte_y_la_marca_son_los_del_mes(self, sembrada):
        # Lo esperado, a mano desde la siembra: enero tiene horizonte 30 y
        # febrero ninguno, en las dos vistas; UNO (p90 10) queda dentro y DOS
        # (p90 40) fuera. No se recalcula con la regla de la vista.
        conn, uno, dos = sembrada
        assert dict(conn.execute(
            "SELECT mes, horizonte_dias FROM v_retraso_publicacion").fetchall()
        ) == {"2025-01": 30, "2025-02": None}
        assert conn.execute(
            "SELECT mes, convocante_id, horizonte_dias, p90_censurado"
            "  FROM v_retraso_convocante ORDER BY mes, convocante_id"
        ).fetchall() == [
            ("2025-01", uno, 30, False),
            ("2025-01", dos, 30, True),
            ("2025-02", uno, None, None),
        ]

    def test_un_p90_igual_al_horizonte_sale_censurado(self, conn):
        # Revisión de A6: el borde. Un retraso igual al horizonte puede ser
        # el primero que no se ve, así que `>=`, como `0017`.
        tres = _convocante(conn, ("LOCAL", "AYUNTAMIENTO TRES", None))
        _sembrar_ventana_barrida(conn, "2025-03-31", "2025-04-30T12:00:00Z")  # horizonte 30
        _sembrar_concesiones(conn, _de(("LOCAL", "AYUNTAMIENTO TRES", None),
                                       _concesiones_con_retrasos([("2025-03-05", [30])])))
        assert conn.execute(
            "SELECT retraso_p90, horizonte_dias, p90_censurado FROM v_retraso_convocante"
            " WHERE convocante_id = %s", (tres,),
        ).fetchone() == (30, 30, True)

    def test_un_mes_sin_ventana_barrida_no_tiene_marca(self, sembrada):
        conn, _, _ = sembrada
        assert conn.execute(
            "SELECT horizonte_dias, p90_censurado FROM v_retraso_convocante"
            " WHERE mes = '2025-02'"
        ).fetchall() == [(None, None)]

    def test_los_convocantes_y_los_que_no_tienen_suman_el_mes(self, sembrada):
        conn, _, _ = sembrada
        assert conn.execute(
            "SELECT m.mes, m.concesiones,"
            "       (SELECT sum(concesiones) FROM v_retraso_convocante c WHERE c.mes = m.mes),"
            "       (SELECT count(*) FROM v_concesion_rollup r"
            "         WHERE r.convocante_id IS NULL"
            "           AND to_char(r.fecha_concesion, 'YYYY-MM') = m.mes)"
            "  FROM v_retraso_publicacion m ORDER BY m.mes"
        ).fetchall() == [("2025-01", 6, 5, 1), ("2025-02", 1, 1, 0)]


class TestElChatNoVeLoQueAnade0038:
    """DA6-1: `0038` sólo añade una vista que el chat no lee, y el texto del
    esquema que lee el chat (`pregunta/esquema.texto_del_esquema`, del que sale
    la huella del prompt) es el mismo antes y después, en la forma de
    `tests/db/test_metricas_contratos.py::TestElChatNoVeLoQueAnade0035`."""

    NUEVAS = ("v_retraso_convocante",)

    def _texto_del_chat(self, conexion_bd, dsn_contenedor, sin: tuple[str, ...]) -> str:
        # Ni antes ni después hay `0039`: sus relaciones tampoco se conceden (A2b+A3b).
        aplicar_roles(conexion_bd, sin=sin + RELACIONES_DE_0039)
        conn = conectar(dsn_de_rol(dsn_contenedor, conexion_bd.info.dbname, esquema.ROL_CHAT))
        try:
            return esquema.texto_del_esquema(conn)
        finally:
            conn.close()

    def test_el_texto_del_esquema_del_chat_no_cambia(self, conexion_bd, dsn_contenedor, tmp_path):
        # Sin la nueva, el fichero pierde exactamente una línea: el `GRANT` del
        # rol de las páginas, y ninguna otra línea nombra la vista.
        lineas = ROLES_SQL.read_text(encoding="utf-8").splitlines()
        assert len(lineas) - len(roles_sin(self.NUEVAS).splitlines()) == 1
        assert [l for l in lineas if "v_retraso_convocante" in l] == [
            f"GRANT SELECT ON public.v_retraso_convocante TO {esquema.ROL_PAGINAS};"
        ]
        antes_de_0038 = tmp_path / "migraciones"
        antes_de_0038.mkdir()
        for fichero in sorted(DIRECTORIO_POR_DEFECTO.glob("*.sql")):
            if fichero.name < "0038":
                shutil.copy(fichero, antes_de_0038 / fichero.name)
        aplicar(conexion_bd, antes_de_0038)
        conexion_bd.commit()
        antes = self._texto_del_chat(conexion_bd, dsn_contenedor, self.NUEVAS)

        shutil.copy(DIRECTORIO_POR_DEFECTO / "0038_retraso_convocante.sql", antes_de_0038)
        assert aplicar(conexion_bd, antes_de_0038) == ["0038_retraso_convocante"]
        conexion_bd.commit()
        despues = self._texto_del_chat(conexion_bd, dsn_contenedor, ())

        assert despues == antes
