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
import re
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


def _lineas_de_mes(capsys) -> list[str]:
    """Las líneas de mes de la salida (`AAAA-MM: …`): desde A6 les siguen las
    secciones por convocante y las compañeras."""
    return [l for l in _lineas(capsys) if re.match(r"[0-9]{4}-[0-9]{2}: ", l)]


@pytest.fixture
def conn(conexion_migrada, monkeypatch):
    """Conexión migrada entera, con `conectar` de `retrasos` sustituido."""
    monkeypatch.setattr(retrasos, "conectar", lambda: ConexionQueNoSeCierra(conexion_migrada))
    return conexion_migrada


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
        conn.commit()  # A6: `leer_varias` pide una conexión sin transacción abierta

        retrasos._main()

        esperada = _linea_esperada("2025-01", LAGS, 1, 31, horizonte)
        assert "CENSURADO" not in esperada
        assert _lineas_de_mes(capsys) == [esperada]

    def test_un_p90_que_alcanza_el_horizonte_sale_censurado(self, conn, capsys):
        p90 = _percentil_disc(LAGS, 0.9)
        recogida = date(2025, 1, 31) + timedelta(days=p90)  # horizonte == p90
        _sembrar_ventana_barrida(conn, "2025-01-31", recogida.isoformat())
        _sembrar_ventana_barrida(conn, "2025-01-01", "2026-09-14")
        _sembrar_concesiones(conn, "2025-01-10", LAGS)
        conn.commit()  # A6: `leer_varias` pide una conexión sin transacción abierta

        retrasos._main()

        esperada = _linea_esperada("2025-01", LAGS, 2, 31, p90)
        assert esperada.endswith(" · p90 CENSURADO")
        assert _lineas_de_mes(capsys) == [esperada]

    def test_un_mes_sin_ventana_barrida_lo_dice(self, conn, capsys):
        _sembrar_concesiones(conn, "2025-02-10", [1, 10])
        conn.commit()

        retrasos._main()

        esperada = _linea_esperada("2025-02", [1, 10], 0, 28, None)
        assert _lineas_de_mes(capsys) == [esperada]
        assert "horizonte sin ventanas barridas [0/28 ventanas barridas]" in esperada
        assert "CENSURADO" not in esperada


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

    def test_no_aplica_migraciones_y_sale_con_cero(self, conn, monkeypatch):
        def _rota(*args, **kwargs):
            raise AssertionError("retrasos._main no debe aplicar migraciones")

        monkeypatch.setattr(migraciones, "aplicar", _rota)
        # También el nombre en `retrasos`: un `from … import aplicar` lo ataría
        # al original y esquivaría el parche de arriba.
        monkeypatch.setattr(retrasos, "aplicar", _rota, raising=False)

        retrasos._main()  # retorno normal: salida 0

    def test_no_importa_nada_de_red(self):
        codigo = Path(retrasos.__file__).read_text(encoding="utf-8")
        assert nombres_de_red_importados(codigo) == []
        assert "boe_agent.red" not in codigo
        assert "import red" not in codigo


# --- A6: por convocante, y las compañeras -----------------------------------------
#
# Diseño `2026-10-19-unidad-a6-retraso-por-convocante-design.md` DA6-3. Las clases
# puras construyen la `Lectura` a mano; la de la base siembra con los ayudantes de
# `tests/db/test_retraso_convocante.py`.

CABECERA_DE_COLUMNAS = (
    "   convocante_id · convocante · concesiones · retraso_min · retraso_p50"
    " · retraso_p90 · retraso_max · p90_censurado"
)

#: Febrero: un convocante con 3 de las 4 concesiones del mes, sin ventana barrida.
#: Marzo: 2 concesiones, ninguna con convocante.
MESES = [
    ("2025-02", 4, 1, 1, 3, 3, 0, 28, None, None),
    ("2025-03", 2, 0, 0, 1, 1, 31, 31, 200, False),
]
POR_CONVOCANTE = [
    ("2025-02", 7, "estado", "ministerio uno", "direccion general uno", 3, 1, 1, 3, 3,
     None, None),
]
COMPANERAS = [
    ("concesiones", "retraso negativo", 0, 6, "concesiones vigentes"),
    ("concesiones", "sin convocante en la dimension", 3, 6, "concesiones vigentes"),
    ("contratos", "contrato sin comprador", 0, 9, "contratos vigentes"),
]


def _enero_con_veintidos() -> tuple[tuple, list[tuple]]:
    """Enero con 22 convocantes y 30 concesiones, todas con convocante: el
    primero con 9 (p90 40 contra un horizonte de 30, censurado), los otros 21
    con una cada uno (p90 1, sin censura), ya en el orden de la consulta."""
    mes = ("2025-01", 30, 0, 1, 40, 90, 31, 31, 30, True)
    filas = [("2025-01", 100, "local", "ayuntamiento cero", None, 9, 0, 5, 40, 90, 30, True)]
    filas += [("2025-01", 101 + i, "local", f"ayuntamiento {i + 1}", None, 1, 1, 1, 1, 1, 30,
               False) for i in range(21)]
    return mes, filas


class TestPorConvocante:
    def test_tras_los_meses_una_seccion_por_mes_y_al_final_las_companeras(self):
        lineas = retrasos.lineas_retrasos(retrasos.Lectura(MESES, POR_CONVOCANTE, COMPANERAS))

        assert lineas == [
            "2025-02: 4 concesiones, retraso min 1 · p50 1 · p90 3 · max 3 días;"
            " horizonte sin ventanas barridas [0/28 ventanas barridas]",
            "2025-03: 2 concesiones, retraso min 0 · p50 0 · p90 1 · max 1 días;"
            " horizonte 200 días [31/31 ventanas barridas]",
            "## retraso por convocante, 2025-02: 1 convocante con 3/4 concesiones del mes;"
            " horizonte sin ventanas barridas [0/28 ventanas barridas]",
            CABECERA_DE_COLUMNAS,
            "   7 · estado › ministerio uno › direccion general uno · 3 · 1 · 1 · 3 · 3 · -",
            "## retraso por convocante, 2025-03: 0 convocantes con 0/2 concesiones del mes;"
            " horizonte 200 días [31/31 ventanas barridas]",
            "   (sin filas)",
            "compañeras [concesiones]:",
            "   retraso negativo: 0/6 = 0.000%  [concesiones vigentes]",
            "   sin convocante en la dimension: 3/6 = 50.000%  [concesiones vigentes]",
        ]

    def test_un_mes_con_mas_de_veinte_convocantes_se_corta_y_lo_dice(self):
        mes, filas = _enero_con_veintidos()
        lineas = retrasos.lineas_retrasos(retrasos.Lectura([mes], filas, []))

        seccion = lineas[lineas.index(CABECERA_DE_COLUMNAS) - 1:]
        assert seccion[0] == (
            "## retraso por convocante, 2025-01: 22 convocantes con 30/30 concesiones del mes;"
            " horizonte 30 días [31/31 ventanas barridas]"
        )
        filas_impresas = seccion[2:2 + retrasos.MAXIMO_FILAS]
        assert filas_impresas[0] == "   100 · local › ayuntamiento cero · 9 · 0 · 5 · 40 · 90 · sí"
        assert filas_impresas[-1] == "   119 · local › ayuntamiento 19 · 1 · 1 · 1 · 1 · 1 · no"
        # Las 20 primeras suman 9 + 19 = 28 de las 30.
        assert seccion[2 + retrasos.MAXIMO_FILAS:] == [
            "   … y 2 filas más",
            "   concesiones en las 20 filas: 28/30 = 93.333%"
            "  [concesiones del mes con convocante]",
            "compañeras [concesiones]:",
        ]

    def test_la_cuota_de_lo_mostrado_es_sobre_las_concesiones_con_convocante(self):
        # Revisión de A6: con dos concesiones del mes sin convocante (32 en
        # total), la cabecera dice 30/32 y la cuota de las 20 filas, 28/30: su
        # población son las concesiones con convocante, no todas las del mes.
        mes, filas = _enero_con_veintidos()
        mes = (mes[0], 32, *mes[2:])
        lineas = retrasos.lineas_retrasos(retrasos.Lectura([mes], filas, []))

        assert any(l.startswith("## retraso por convocante, 2025-01: 22 convocantes con 30/32 ")
                   for l in lineas)
        assert "   concesiones en las 20 filas: 28/30 = 93.333%" \
            "  [concesiones del mes con convocante]" in lineas

    def test_veinte_convocantes_caben_sin_pie(self):
        mes, filas = _enero_con_veintidos()
        mes = (mes[0], 28, *mes[2:])
        lineas = retrasos.lineas_retrasos(retrasos.Lectura([mes], filas[:20], []))

        assert lineas[-2] == "   119 · local › ayuntamiento 19 · 1 · 1 · 1 · 1 · 1 · no"
        assert lineas[-1] == "compañeras [concesiones]:"

    def test_ninguna_linea_de_retraso_lleva_porcentaje(self):
        # Los dos `%` que salen son pares con su población: la cuota de las
        # filas mostradas y las compañeras (DA6-3).
        mes, filas = _enero_con_veintidos()
        lineas = retrasos.lineas_retrasos(
            retrasos.Lectura([mes, *MESES], filas + POR_CONVOCANTE, COMPANERAS))
        con_porcentaje = [l for l in lineas if "%" in l]
        assert con_porcentaje == [
            "   concesiones en las 20 filas: 28/30 = 93.333%"
            "  [concesiones del mes con convocante]",
            "   retraso negativo: 0/6 = 0.000%  [concesiones vigentes]",
            "   sin convocante en la dimension: 3/6 = 50.000%  [concesiones vigentes]",
        ]


class TestElInformeEntero:
    def test_los_convocantes_salen_por_concesiones_y_luego_por_id(self, conn, capsys):
        from tests.db.test_retraso_convocante import UNO, DOS, _convocante, _de
        from tests.db.test_vistas import _concesiones_con_retrasos
        from tests.db.test_vistas import _sembrar_concesiones as _sembrar

        tres = ("LOCAL", "AYUNTAMIENTO TRES", None)
        uno, dos, otro = _convocante(conn, UNO), _convocante(conn, DOS), _convocante(conn, tres)
        _sembrar(conn, [
            *_de(UNO, _concesiones_con_retrasos([("2025-01-10", [4])])),
            *_de(DOS, _concesiones_con_retrasos([("2025-01-11", [2, 6])], desde=10)),
            *_de(tres, _concesiones_con_retrasos([("2025-01-12", [1, 9])], desde=20)),
        ])
        conn.commit()

        retrasos._main()

        lineas = _lineas(capsys)
        indice = lineas.index(CABECERA_DE_COLUMNAS)
        assert lineas[indice - 1].startswith(
            "## retraso por convocante, 2025-01: 3 convocantes con 5/5 concesiones del mes;")
        assert [l.split(" · ")[0].strip() for l in lineas[indice + 1:indice + 4]] == [
            str(dos), str(otro), str(uno)]
        assert lineas[indice + 1] == (
            f"   {dos} · autonomica › comunidad dos › consejeria dos · 2 · 2 · 2 · 6 · 6 · -")
        assert lineas[indice + 4] == "compañeras [concesiones]:"
        assert "   sin convocante en la dimension: 0/5 = 0.000%  [concesiones vigentes]" in (
            lineas[indice + 5:])

    def test_sobre_una_base_sin_0038_sale_con_2_y_nombra_la_vista_y_su_migracion(
        self, conexion_bd, monkeypatch, tmp_path, capsys
    ):
        hasta_0037 = tmp_path / "migraciones"
        hasta_0037.mkdir()
        for fichero in Path(DIRECTORIO_POR_DEFECTO).glob("*.sql"):
            if fichero.name < "0038":
                shutil.copy(fichero, hasta_0037 / fichero.name)
        aplicar(conexion_bd, hasta_0037)
        conexion_bd.commit()
        monkeypatch.setattr(retrasos, "conectar", lambda: ConexionQueNoSeCierra(conexion_bd))

        with pytest.raises(SystemExit) as info:
            retrasos._main()

        assert info.value.code == 2
        assert "v_retraso_convocante (migración 0038)" in capsys.readouterr().err
