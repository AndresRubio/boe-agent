"""Comportamiento de `migraciones/0024_buscar_adjudicatarios.sql` (unidad
P3b): el adjudicatario del BOE se busca por su nombre. Criterios P3b-C1 a
C6 y C14 del diseño
(`docs/superpowers/specs/2026-09-24-unidad-p3b-adjudicatarios-design.md`
§2.1, §5); las ataduras de texto viven en
`tests/db/test_adjudicatarios_texto.py`.

## De dónde sale cada población

- **Sintética**, con `_sembrar_contratos` de `tests/db/test_vistas.py`: cada
  test nombra lo que siembra. Las palabras (`ZORZALERA`, `ALCORNOQUE`) no
  existen en ningún otro sitio, para que una cuenta no pueda cuadrar por
  casualidad.
- **La fixtura del BOE**: los 70 contratos de `tests/fixtures/boe/anuncios/`
  (los 30 de la captura de la unidad 7, los 38 de los dos anuncios de S9c,
  2696 y 1075, con varios adjudicatarios por lote, y los 2 de 385, el
  contrato sin lotes con dos adjudicatarios de S9d), parseados y guardados
  como en `tests/db/test_contratos.py` (`TestLaFixturaEnteraEntra`). Lo que
  se afirma de ella se calcula de las filas guardadas, nunca se copia.
"""

import glob
from datetime import datetime, timezone
from decimal import Decimal

import pytest

from boe_agent.db import contratos
from boe_agent.db.migraciones import DIRECTORIO_POR_DEFECTO, aplicar
from boe_agent.parseo import anuncios
from boe_agent.parseo.anuncios import ContratoEnCuarentena
from tests.db.test_busqueda import _escaneos_de_indice
from tests.db.test_vistas import _sembrar_contratos

pytestmark = pytest.mark.db


def _buscar(conn, texto: str) -> list[dict]:
    with conn.cursor() as cur:
        cur.execute("SELECT * FROM buscar_adjudicatarios(%s)", (texto,))
        columnas = [d.name for d in cur.description]
        filas = [dict(zip(columnas, f, strict=True)) for f in cur.fetchall()]
    conn.rollback()
    return filas


def _contrato(i: int, **cambios) -> dict:
    """Un contrato vigente con documento y hash propios: `_sembrar_contratos`
    numera desde 0 en cada llamada, así que la numeración va aquí."""
    base = {"documento_id": f"BOE-B-2025-{93_000 + i}", "fila_hash": f"{93_000 + i:064x}"}
    base.update(cambios)
    return base


@pytest.fixture
def conn(conexion_bd):
    aplicar(conexion_bd, DIRECTORIO_POR_DEFECTO)
    conexion_bd.commit()
    return conexion_bd


class TestLaFormaDeLaFila:
    def test_las_columnas_en_su_orden(self, conn):
        _sembrar_contratos(conn, [_contrato(0, adjudicatario_raw="ZORZALERA, S.L.",
                                            nif_adjudicatario="B84840685")])
        conn.commit()
        (fila,) = _buscar(conn, "zorzalera")
        assert list(fila) == [
            "clave", "nif", "nombre", "grafias_coincidentes", "adjudicaciones",
            "con_ficha", "documento_id", "lote",
        ]
        assert fila == {
            "clave": "nif:B84840685", "nif": "B84840685", "nombre": "ZORZALERA, S.L.",
            "grafias_coincidentes": 1, "adjudicaciones": 1, "con_ficha": True,
            "documento_id": None, "lote": None,
        }


class TestUnNifEsUnaFila:
    # P3b-C1. Mutación: agrupar por `nif_adjudicatario` crudo -> dos filas.
    def test_minusculas_y_mayusculas_son_el_mismo_nif(self, conn):
        _sembrar_contratos(conn, [
            _contrato(0, adjudicatario_raw="ZORZALERA, S.L.", nif_adjudicatario="B84840685"),
            _contrato(1, adjudicatario_raw="Zorzalera SL", nif_adjudicatario="b84840685"),
        ])
        conn.commit()
        (fila,) = _buscar(conn, "zorzalera")
        assert (fila["clave"], fila["nif"]) == ("nif:B84840685", "B84840685")
        assert (fila["grafias_coincidentes"], fila["adjudicaciones"]) == (2, 2)


class TestLoEnmascaradoNoSeAgrupa:
    # P3b-C2. Mutación: agrupar las enmascaradas por `(nombre, nif)` -> una fila.
    def test_misma_mascara_y_mismo_nombre_son_dos_filas(self, conn):
        _sembrar_contratos(conn, [
            _contrato(0, adjudicatario_raw="Alcornoque Garcia", nif_adjudicatario="****0891*"),
            _contrato(1, adjudicatario_raw="Alcornoque Garcia", nif_adjudicatario="****0891*",
                      lote="2"),
        ])
        conn.commit()
        filas = _buscar(conn, "alcornoque")
        assert [(f["documento_id"], f["lote"]) for f in filas] == [
            ("BOE-B-2025-93000", None), ("BOE-B-2025-93001", "2"),
        ]
        for f in filas:
            assert (f["clave"], f["con_ficha"], f["nif"]) == (None, False, "****0891*")
            assert (f["grafias_coincidentes"], f["adjudicaciones"]) == (1, 1)
            assert f["nombre"] == "Alcornoque Garcia"

    def test_sin_nif_es_una_fila_sin_ficha(self, conn):
        _sembrar_contratos(conn, [
            _contrato(0, adjudicatario_raw="Alcornoque Perez", nif_adjudicatario=None),
        ])
        conn.commit()
        (fila,) = _buscar(conn, "alcornoque")
        assert (fila["clave"], fila["nif"], fila["con_ficha"]) == (None, None, False)
        assert fila["documento_id"] == "BOE-B-2025-93000"

    def test_las_de_nif_completo_van_antes_a_igual_cuenta(self, conn):
        _sembrar_contratos(conn, [
            _contrato(0, adjudicatario_raw="Alcornoque Garcia", nif_adjudicatario="****0891*"),
            _contrato(1, adjudicatario_raw="ALCORNOQUE, S.A.", nif_adjudicatario="A08435356"),
        ])
        conn.commit()
        assert [f["con_ficha"] for f in _buscar(conn, "alcornoque")] == [True, False]


class TestSoloVigentes:
    # P3b-C3. Mutación: quitar `valid_to IS NULL` -> la enterrada aparece.
    def test_una_version_enterrada_no_casa(self, conn):
        _sembrar_contratos(conn, [
            _contrato(0, adjudicatario_raw="ZORZALERA, S.L.", nif_adjudicatario="B84840685"),
            _contrato(1, adjudicatario_raw="ZORZALERA ANTIGUA, S.L.",
                      nif_adjudicatario="A08435356"),
        ])
        conn.execute(
            "UPDATE contrato SET valid_to = now() WHERE documento_id = 'BOE-B-2025-93001'"
        )
        conn.commit()
        assert [f["clave"] for f in _buscar(conn, "zorzalera")] == ["nif:B84840685"]


class TestUsaElIndice:
    # P3b-C4. Mutación: quitar `normalizar_busqueda` de la expresión -> no hay
    # `Bitmap Index Scan` sobre `contrato_busqueda_idx`.
    #
    # Con una sola fila el planificador prefiere `contrato_vigente_unico` o
    # `contrato_por_nif` -- índices parciales sobre `valid_to IS NULL` que a
    # esa escala devuelven la fila sin coste alguno -- y nunca llega a
    # `contrato_busqueda_idx` aunque la expresión sea idéntica a la del
    # índice: medido contra este contenedor, EXPLAIN. `entidad_nombre` no
    # tiene un índice parcial competidor así de barato, por eso a
    # `TestLaBusquedaUsaElIndice` (`tests/db/test_busqueda.py`) le basta una
    # fila. Aquí hacen falta señuelos y `ANALYZE` para que las estadísticas
    # reflejen la cardinalidad real y el planificador prefiera el GIN.
    def test_entra_por_contrato_busqueda_idx(self, conn):
        _sembrar_contratos(conn, [
            _contrato(0, adjudicatario_raw="ZORZALERA, S.L."),
            *[_contrato(i, adjudicatario_raw=f"SEÑUELO {i} SL", nif_adjudicatario=f"B{i:08d}")
              for i in range(1, 101)],
        ])
        conn.commit()
        with conn.cursor() as cur:
            cur.execute("ANALYZE contrato")
        conn.commit()
        assert "contrato_busqueda_idx" in _escaneos_de_indice(
            conn, "SELECT * FROM buscar_adjudicatarios('zorzalera')"
        )


class TestLaConsultaVacia:
    # P3b-C5. Mutación: casar con `ILIKE '%' || $1 || '%'` -> '' lo devuelve todo.
    @pytest.mark.parametrize("consulta", ["", "de la"])
    def test_cero_filas(self, conn, consulta):
        _sembrar_contratos(conn, [
            _contrato(0, adjudicatario_raw="SERVICIOS DE LA ZORZALERA, S.L."),
        ])
        conn.commit()
        assert _buscar(conn, consulta) == []


class TestElNombre:
    # P3b-C6. Mutación: elegir entre todas las grafías, o con `max` -> otro nombre.
    def test_la_grafia_que_casa_mas_veces_no_la_que_mas_se_ve(self, conn):
        _sembrar_contratos(conn, [
            _contrato(0, adjudicatario_raw="ACME ZORZALERA SL", nif_adjudicatario="B84840685"),
            _contrato(1, adjudicatario_raw="ACME SL", nif_adjudicatario="B84840685"),
            _contrato(2, adjudicatario_raw="ACME SL", nif_adjudicatario="B84840685"),
            _contrato(3, adjudicatario_raw="ACME SL", nif_adjudicatario="B84840685"),
        ])
        conn.commit()
        (fila,) = _buscar(conn, "zorzalera")
        assert fila["nombre"] == "ACME ZORZALERA SL"
        # Sólo cuentan las filas que casan: una grafía, una adjudicación.
        assert (fila["grafias_coincidentes"], fila["adjudicaciones"]) == (1, 1)

    # La colación por defecto del contenedor de test ya ordena byte a byte,
    # así que esto NO prueba `COLLATE "C"` en tiempo de ejecución (eso lo
    # ata `tests/db/test_adjudicatarios_texto.py` al texto de la migración)
    # -- prueba que el empate se resuelve con un orden determinista y no
    # con un `max` sin desempate.
    def test_el_empate_entre_grafias_igual_de_frecuentes_se_resuelve_siempre_igual(self, conn):
        _sembrar_contratos(conn, [
            _contrato(0, adjudicatario_raw="ZORZALERA SL", nif_adjudicatario="B84840685"),
            _contrato(1, adjudicatario_raw="ZORZALERA SL", nif_adjudicatario="B84840685"),
            _contrato(2, adjudicatario_raw="ZORZALERA BETA SL", nif_adjudicatario="B84840685"),
            _contrato(3, adjudicatario_raw="ZORZALERA ALFA SL", nif_adjudicatario="B84840685"),
            _contrato(4, adjudicatario_raw="ZORZALERA ALFA SL", nif_adjudicatario="B84840685"),
        ])
        conn.commit()
        (fila,) = _buscar(conn, "zorzalera")
        assert fila["nombre"] == "ZORZALERA ALFA SL"
        assert (fila["grafias_coincidentes"], fila["adjudicaciones"]) == (3, 5)


class TestSinDinero:
    def test_ninguna_columna_lleva_el_importe(self, conn):
        _sembrar_contratos(conn, [
            _contrato(0, adjudicatario_raw="ZORZALERA, S.L.",
                      importe_adjudicacion=Decimal("4321.09")),
        ])
        conn.commit()
        (fila,) = _buscar(conn, "zorzalera")
        assert Decimal("4321.09") not in fila.values()


class TestLaFixturaDelBoe:
    # P3b-C14. Mutación: quitar la rama de las enmascaradas -> las filas
    # enmascaradas de la fixtura no se encuentran.
    @pytest.fixture
    def fixtura(self, conn):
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
        # 30 de la captura de la unidad 7 + 35 de 2696 + 3 de 1075 + 2 de 385
        # (S9d); con el grano de `0029` ninguno pisa a otro.
        assert guardados == 70
        return conn

    def test_cada_contrato_se_encuentra_por_su_nombre(self, fixtura):
        with fixtura.cursor() as cur:
            cur.execute(
                "SELECT documento_id, lote, adjudicatario_raw, nif_adjudicatario"
                " FROM contrato WHERE valid_to IS NULL ORDER BY documento_id, lote"
            )
            guardadas = cur.fetchall()
        fixtura.rollback()
        enmascaradas = [g for g in guardadas if g[3] is None or "*" in g[3]]
        # La fixtura lleva enmascaradas, o el test no probaría la mitad de C14.
        assert enmascaradas, "la fixtura no trae ningún NIF enmascarado"

        for documento_id, lote, nombre, nif in guardadas:
            filas = _buscar(fixtura, nombre)
            if nif is None or "*" in nif:
                propias = [f for f in filas
                           if (f["documento_id"], f["lote"]) == (documento_id, lote)]
                assert len(propias) == 1, (documento_id, nombre)
                assert propias[0]["con_ficha"] is False and propias[0]["clave"] is None
            else:
                claves = {f["clave"] for f in filas}
                assert f"nif:{nif.upper()}" in claves, (documento_id, nombre)
