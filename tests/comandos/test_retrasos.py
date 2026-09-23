"""El punto de entrada de sólo lectura de P2: `python -m boe_agent.comandos.retrasos`.

Dos frentes, uno por clase. `TestSoloLee` fija la disciplina de sólo
lectura -- ninguna migración, ninguna vista creada sobre un esquema a
medias, salida 2 nombrando lo que falta, ninguna red. `TestLaLineaDelMes`
fija el formato de diseño §3.4: cada mes sale con sus cuatro retrasos, su
horizonte y sus ventanas barridas en la misma línea, con la marca de
censura cuando toca y sin un solo porcentaje.

La base llega migrada entera (fixture `conn`) y se siembra con INSERT
directos, mismo motivo que `tests/db/test_vistas.py` da. Los cuantiles
esperados se calculan aquí a partir de lo sembrado, con la definición de
`percentile_disc`, no se copian de la salida.
"""

import math
import shutil
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path

import pytest

from boe_agent.comandos import retrasos
from boe_agent.db import migraciones
from boe_agent.db.migraciones import DIRECTORIO_POR_DEFECTO, aplicar
from boe_agent.fuentes.bdns import ENDPOINT_CONCESIONES
from tests.apoyo.escaner_red import nombres_de_red_importados

pytestmark = pytest.mark.db

SOURCE_URL = "https://fixture/comandos-retrasos"
PARSER_VERSION = "test-comandos-retrasos"


class ConexionQueNoSeCierra:
    """`_main` cierra en su `finally` la conexión que abre, y el test
    necesita seguir leyendo la base después. Misma forma que
    `tests/comandos/test_cobertura.py`."""

    def __init__(self, conn):
        self._conn = conn

    def __getattr__(self, nombre):
        return getattr(self._conn, nombre)

    def close(self):
        pass


def _sembrar_concesiones(conn, dia: str, retrasos_en_dias: list[int]) -> None:
    """Una concesión vigente por retraso, concedida `dia` y dada de alta
    `retraso` días después."""
    concedida = date.fromisoformat(dia)
    with conn.cursor() as cur:
        for indice, retraso in enumerate(retrasos_en_dias):
            clave = 920_000 + concedida.toordinal() % 1_000 * 100 + indice
            cur.execute(
                "INSERT INTO concesion (id, cod_concesion, fecha_concesion,"
                " fecha_alta, nif_beneficiario, beneficiario_raw, id_persona,"
                " importe, ayuda_equivalente, ayuda_supera_importe, instrumento,"
                " instrumento_raw, id_convocatoria, numero_convocatoria,"
                " convocatoria, nivel1, nivel2, nivel3, tiene_proyecto,"
                " content_hash, fila_hash, source_url, parser_version) VALUES"
                " (%s, %s, %s, %s, 'Q2866001G', 'ENTIDAD BENEFICIARIA', 5543201,"
                " %s, %s, false, 1, 'SUBVENCION', 1, 'NC1', 'CONVOCATORIA',"
                " 'ESTADO', 'MINISTERIO DE X', 'DIRECCION GENERAL DE Y', false,"
                " %s, %s, %s, %s)",
                (
                    clave,
                    f"V{clave}",
                    concedida,
                    concedida + timedelta(days=retraso),
                    Decimal("100.00"),
                    Decimal("100.00"),
                    f"{clave:064x}",
                    f"{clave:064x}",
                    SOURCE_URL,
                    PARSER_VERSION,
                ),
            )


def _sembrar_ventana_barrida(conn, ventana: str, recogida: str) -> None:
    """Una página de L0 de BDNS de `ventana`, recogida a mediodía UTC de
    `recogida`: el horizonte se mide contra esa fecha."""
    conn.execute(
        "INSERT INTO l0_paginas (fuente, endpoint, ventana, page_size,"
        " total_elements, pagina, fetched_at, contenido, content_hash, registros,"
        " registros_descartados, source_url, parser_version) VALUES"
        " ('bdns', %s, %s, 100, 1, 0, %s, '{}', %s, 1, 0, %s, %s)",
        (ENDPOINT_CONCESIONES, ventana, f"{recogida}T12:00:00Z",
         f"{abs(hash((ventana, recogida))):064x}", SOURCE_URL, PARSER_VERSION),
    )


def _percentil_disc(valores: list[int], fraccion: float) -> int:
    """`percentile_disc`: el primer valor ordenado cuya posición acumulada
    alcanza `fraccion`."""
    ordenados = sorted(valores)
    return ordenados[max(math.ceil(fraccion * len(ordenados)), 1) - 1]


def _linea_esperada(mes, lags, ventanas, dias_del_mes, horizonte) -> str:
    p90 = _percentil_disc(lags, 0.9)
    parte_horizonte = (
        "horizonte sin ventanas barridas" if horizonte is None
        else f"horizonte {horizonte} días"
    )
    linea = (
        f"{mes}: {len(lags)} concesiones, retraso min {min(lags)}"
        f" · p50 {_percentil_disc(lags, 0.5)} · p90 {p90} · max {max(lags)} días;"
        f" {parte_horizonte} [{ventanas}/{dias_del_mes} ventanas barridas]"
    )
    if horizonte is not None and p90 >= horizonte:
        linea += " · p90 CENSURADO"
    return linea


def _lineas(capsys) -> list[str]:
    return [l for l in capsys.readouterr().out.splitlines() if l.strip()]


@pytest.fixture
def conn(conexion_bd, monkeypatch):
    """Conexión migrada entera, con `conectar` de `retrasos` sustituido."""
    aplicar(conexion_bd, DIRECTORIO_POR_DEFECTO)
    monkeypatch.setattr(retrasos, "conectar", lambda: ConexionQueNoSeCierra(conexion_bd))
    return conexion_bd


LAGS = [0, 54, 151, 616]


class TestLaLineaDelMes:
    def test_la_linea_de_un_mes_con_horizonte_sin_censura(self, conn, capsys):
        # La recogida se elige para que el horizonte quede por encima del
        # p90 sembrado: un cuantil de verdad, sin marca.
        p90 = _percentil_disc(LAGS, 0.9)
        recogida = date(2025, 1, 31) + timedelta(days=p90 + 10)
        horizonte = (recogida - date(2025, 1, 31)).days
        _sembrar_ventana_barrida(conn, "2025-01-31", recogida.isoformat())
        _sembrar_concesiones(conn, "2025-01-10", LAGS)

        retrasos._main()

        esperada = _linea_esperada("2025-01", LAGS, 1, 31, horizonte)
        assert "CENSURADO" not in esperada
        assert _lineas(capsys) == [esperada]

    def test_un_p90_que_alcanza_el_horizonte_sale_censurado(self, conn, capsys):
        p90 = _percentil_disc(LAGS, 0.9)
        recogida = date(2025, 1, 31) + timedelta(days=p90)  # horizonte == p90
        _sembrar_ventana_barrida(conn, "2025-01-31", recogida.isoformat())
        _sembrar_ventana_barrida(conn, "2025-01-01", "2026-09-14")
        _sembrar_concesiones(conn, "2025-01-10", LAGS)

        retrasos._main()

        esperada = _linea_esperada("2025-01", LAGS, 2, 31, p90)
        assert esperada.endswith(" · p90 CENSURADO")
        assert _lineas(capsys) == [esperada]

    def test_un_mes_sin_ventana_barrida_lo_dice(self, conn, capsys):
        _sembrar_concesiones(conn, "2025-02-10", [1, 10])

        retrasos._main()

        esperada = _linea_esperada("2025-02", [1, 10], 0, 28, None)
        assert _lineas(capsys) == [esperada]
        assert "horizonte sin ventanas barridas [0/28 ventanas barridas]" in esperada
        assert "CENSURADO" not in esperada

    def test_ningun_porcentaje_en_la_salida(self, conn, capsys):
        _sembrar_ventana_barrida(conn, "2025-01-31", "2025-02-20")
        _sembrar_concesiones(conn, "2025-01-10", LAGS)
        _sembrar_concesiones(conn, "2025-02-10", [1, 10])

        retrasos._main()

        salida = capsys.readouterr().out
        assert salida.strip()
        assert "%" not in salida


class TestSoloLee:
    def test_sobre_una_base_sin_0017_sale_con_2_nombra_la_vista_y_no_crea_nada(
        self, conexion_bd, monkeypatch, tmp_path, capsys
    ):
        hasta_0016 = tmp_path / "migraciones"
        hasta_0016.mkdir()
        # Hasta `0016` inclusive: las posteriores a `0017` dependen de ella
        # (`0020` redefine `v_cobertura` con `retraso_publicacion`).
        for fichero in Path(DIRECTORIO_POR_DEFECTO).glob("*.sql"):
            if fichero.name < "0017":
                shutil.copy(fichero, hasta_0016 / fichero.name)
        aplicar(conexion_bd, hasta_0016)
        monkeypatch.setattr(
            retrasos, "conectar", lambda: ConexionQueNoSeCierra(conexion_bd)
        )

        with pytest.raises(SystemExit) as info:
            retrasos._main()

        assert info.value.code == 2
        assert "v_retraso_publicacion" in capsys.readouterr().err
        with conexion_bd.cursor() as cur:
            cur.execute("SELECT to_regclass('v_retraso_publicacion') IS NULL")
            assert cur.fetchone()[0] is True

    def test_exige_la_vista_de_ventanas_que_lee_la_suya(self):
        # Revisión de P2: `v_retraso_publicacion` lee `v_ventanas_barridas`;
        # un esquema sin ella tiene que fallar por nombre en `exigir_tablas`,
        # no más tarde en el `SELECT`.
        assert "v_ventanas_barridas" in retrasos.TABLAS_EXIGIDAS

    def test_no_aplica_migraciones_y_sale_con_cero(self, conn, monkeypatch):
        def _rota(*args, **kwargs):
            raise AssertionError("retrasos._main no debe aplicar migraciones")

        monkeypatch.setattr(migraciones, "aplicar", _rota)

        retrasos._main()  # retorno normal: salida 0

    def test_no_importa_nada_de_red(self):
        codigo = Path(retrasos.__file__).read_text(encoding="utf-8")
        assert nombres_de_red_importados(codigo) == []
        assert "boe_agent.red" not in codigo
        assert "import red" not in codigo
