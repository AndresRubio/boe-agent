"""El punto de entrada de sólo lectura de S8: `python -m boe_agent.comandos.cobertura`.

Dos frentes, uno por clase. `TestSoloLee` fija la disciplina de sólo
lectura -- ninguna migración, ningún fallo silencioso sobre un esquema a
medias, ninguna fila escrita -- que es lo único que un punto de entrada
aporta y `db/` no ve. `TestLaFraseQueLeeElOperador` fija el formato: cada
cifra sale con su numerador, su denominador y el nombre de su población, y
nunca un porcentaje suelto.

El periodo (A8b, diseño `2026-10-17-unidad-a8b-cobertura-periodo-design.md`
DA8b-6): `TestLosArgumentos` sin base, `TestElPeriodo` sobre dos meses
sembrados, `TestSinLaMigracionDeA8b` sobre una base sin `0036`. Cada
`_main` recibe sus argumentos: sin ellos leería los de pytest.

La base llega migrada hasta `0014` (fixture `conn`) y se siembra con INSERT
directos, mismo motivo que `tests/db/test_vistas.py` da: pasar por la
proyección o por la ingesta mediría esas unidades, no este comando.
"""

import re
import shutil
from decimal import Decimal
from pathlib import Path

import pytest
from psycopg import sql

from boe_agent.comandos import cobertura
from boe_agent.db import migraciones
from boe_agent.db.migraciones import DIRECTORIO_POR_DEFECTO, aplicar
from tests.apoyo.cifras_guardadas import quitar, recalcular
from tests.comandos.test_metricas import ConexionQueAnota
from tests.db.test_metricas import _g
from tests.db.test_periodo import _anunciar
from tests.db.test_vistas import (
    _sembrar_concesiones,
    _sembrar_contratos,
    _sembrar_observacion_boe,
    _sembrar_ventana_barrida,
)

pytestmark = pytest.mark.db

SOURCE_URL = "https://fixture/comandos-cobertura"
PARSER_VERSION = "test-comandos-cobertura"


class ConexionQueNoSeCierra:
    """`_main` cierra en su `finally` la conexión que abre, y el test
    necesita seguir leyendo la base después. Misma forma que
    `tests/comandos/test_organos.py`."""

    def __init__(self, conn):
        self._conn = conn

    def __getattr__(self, nombre):
        return getattr(self._conn, nombre)

    def close(self):
        pass


def _sembrar_concesion(conn, *, nif_beneficiario="Q2866001G", ayuda="100.00") -> None:
    with conn.cursor() as cur:
        cur.execute(
            "INSERT INTO concesion (id, cod_concesion, fecha_concesion,"
            " fecha_alta, nif_beneficiario, beneficiario_raw, id_persona,"
            " importe, ayuda_equivalente, ayuda_supera_importe, instrumento,"
            " instrumento_raw, id_convocatoria, numero_convocatoria,"
            " convocatoria, nivel1, nivel2, nivel3, tiene_proyecto,"
            " content_hash, fila_hash, source_url, parser_version) VALUES"
            " (900001, 'V900001', '2025-01-15', '2025-01-16', %s,"
            " 'ENTIDAD BENEFICIARIA', 5543201, %s, %s, false, 1,"
            " 'SUBVENCION', 1, 'NC1', 'CONVOCATORIA', 'ESTADO',"
            " 'MINISTERIO DE X', 'DIRECCION GENERAL DE Y', false,"
            " %s, %s, %s, %s)",
            (
                nif_beneficiario,
                Decimal(ayuda),
                Decimal(ayuda),
                f"{900001:064x}",
                f"{900001:064x}",
                SOURCE_URL,
                PARSER_VERSION,
            ),
        )


def _sembrar_l0_pagina(conn, ventana: str, registros: int, registros_descartados: int) -> None:
    page_size = max(100, registros + registros_descartados)
    with conn.cursor() as cur:
        cur.execute(
            "INSERT INTO l0_paginas (fuente, endpoint, ventana, page_size,"
            " total_elements, pagina, contenido, content_hash, registros,"
            " registros_descartados, source_url, parser_version) VALUES"
            " ('bdns', 'concesiones', %s, %s, %s, 0, '{}', %s, %s, %s, %s, %s)",
            (
                ventana,
                page_size,
                registros + registros_descartados,
                f"{abs(hash(ventana)):064x}",
                registros,
                registros_descartados,
                SOURCE_URL,
                PARSER_VERSION,
            ),
        )


def _contar(conn, tabla: str) -> int:
    with conn.cursor() as cur:
        cur.execute(f"SELECT count(*) FROM {tabla}")
        return cur.fetchone()[0]


@pytest.fixture
def conn(conexion_migrada, monkeypatch):
    """Conexión migrada hasta `0014`, con `conectar` de `cobertura`
    sustituido: `_main` no debe volver a aplicar nada sobre ella."""
    monkeypatch.setattr(
        cobertura, "conectar", lambda: ConexionQueNoSeCierra(conexion_migrada)
    )
    return conexion_migrada


class TestSoloLee:
    def test_no_aplica_migraciones(self, conn, monkeypatch):
        def _rota(*args, **kwargs):
            raise AssertionError("cobertura._main no debe aplicar migraciones")

        monkeypatch.setattr(migraciones, "aplicar", _rota)
        # También el nombre en `cobertura`: un `from … import aplicar` lo ataría
        # al original y esquivaría el parche de arriba.
        monkeypatch.setattr(cobertura, "aplicar", _rota, raising=False)

        cobertura._main([])  # no debe llamar a `aplicar`; si lo hace, `_rota` revienta

    def test_exige_la_vista_de_ventanas_que_lee_0017(self):
        # Revisión de P2: la fila `ventanas del mes barridas` lee
        # `v_ventanas_barridas`; un esquema sin ella tiene que fallar por
        # nombre en `exigir_tablas`, no más tarde.
        assert "v_ventanas_barridas" in cobertura.TABLAS_EXIGIDAS

    def test_exige_la_cola_que_lee_0021(self):
        # O1: las filas `dias en dead_letter` leen `cola_de_trabajo`; mismo
        # motivo que `v_ventanas_barridas` arriba.
        assert "cola_de_trabajo" in cobertura.TABLAS_EXIGIDAS

    def test_con_el_esquema_a_medias_dice_que_falta_y_sale_distinto_de_cero(
        self, conexion_bd, monkeypatch
    ):
        # Sin ninguna migración aplicada: ni siquiera existe `v_cobertura`.
        monkeypatch.setattr(
            cobertura, "conectar", lambda: ConexionQueNoSeCierra(conexion_bd)
        )

        with pytest.raises(SystemExit) as info:
            cobertura._main([])

        assert info.value.code != 0

    def test_no_escribe_ni_una_fila(self, conn):
        _sembrar_concesion(conn)
        conn.commit()  # confirmada aparte: el rollback de `_main` es del suyo, no de esto
        migraciones_antes = _contar(conn, "migracion")
        concesiones_antes = _contar(conn, "concesion")

        cobertura._main([])

        assert _contar(conn, "migracion") == migraciones_antes
        assert _contar(conn, "concesion") == concesiones_antes


class TestLaFraseQueLeeElOperador:
    def _lineas(self, capsys) -> list[str]:
        salida = capsys.readouterr().out
        return [linea for linea in salida.splitlines() if linea.strip()]

    def test_cada_cifra_sale_con_su_denominador(self, conn, capsys):
        _sembrar_concesion(conn)

        cobertura._main([])

        for linea in self._lineas(capsys):
            assert "/" in linea.split("=")[0], linea

    def test_cada_cifra_nombra_su_poblacion(self, conn, capsys):
        _sembrar_concesion(conn)

        cobertura._main([])

        for linea in self._lineas(capsys):
            assert linea.rstrip().endswith("]"), linea
            assert "[" in linea, linea

    def test_una_poblacion_vacia_dice_sin_denominador_y_no_cero_por_ciento(
        self, conn, capsys
    ):
        # `contrato` y `contrato_cuarentena` quedan vacías a propósito: la
        # fila «contratos/cuarentena» tiene denominador 0.
        cobertura._main([])

        salida = capsys.readouterr().out
        lineas_cuarentena = [
            linea for linea in salida.splitlines() if linea.startswith("contratos/cuarentena:")
        ]
        assert len(lineas_cuarentena) == 1, salida
        assert "0/0 = sin denominador" in lineas_cuarentena[0]
        assert "0.000%" not in lineas_cuarentena[0]
        assert "0%" not in lineas_cuarentena[0]
        # 4/30 y 4/26 son afirmaciones distintas: la población tiene que ser
        # la de ESTA fila, no la de otra con el mismo numerador/denominador.
        assert lineas_cuarentena[0].endswith(
            "[anuncios del BOE intentados (con contrato vigente o cuarentena abierta,"
            " cada uno una vez)]"
        ), lineas_cuarentena[0]
        # `0030` (S9e): su compañera, con nada en cuarentena, también es 0/0.
        companera = [
            linea for linea in salida.splitlines()
            if linea.startswith("contratos/cuarentena con contrato vigente:")
        ]
        assert len(companera) == 1, salida
        assert "0/0 = sin denominador" in companera[0]

    def test_las_lineas_por_ventana_van_rotuladas_con_su_ventana(self, conn, capsys):
        _sembrar_l0_pagina(conn, "2025-01-15", registros=9, registros_descartados=1)

        cobertura._main([])

        salida = capsys.readouterr().out
        lineas_ventana = [
            linea for linea in salida.splitlines()
            if linea.startswith("concesiones/descartes de L0/2025-01-15:")
        ]
        assert len(lineas_ventana) == 1, salida
        assert lineas_ventana[0].endswith(
            "[registros recibidos de BDNS en la ventana]"
        ), lineas_ventana[0]

    def test_sale_con_cero_aunque_la_cobertura_sea_mala(self, conn):
        # Un 100 % de concesiones sin `nif_beneficiario` es una cifra
        # publicada, no un fallo de este comando.
        _sembrar_concesion(conn, nif_beneficiario=None)

        cobertura._main([])  # no debe lanzar SystemExit


# --- el periodo (A8b) ------------------------------------------------------------

#: La línea de las fechas, escrita aquí y no leída del módulo.
FECHAS = (
    "fechas: una concesión cuenta en el mes de su día de concesión, y un contrato en el"
    " del día en que el BOE publicó su anuncio (dos sucesos distintos)"
)
USO = "uso: python -m boe_agent.comandos.cobertura [AAAA-MM [AAAA-MM]]"


class TestLosArgumentos:
    """Los de `metricas` (DA8-1): sin meses, todo lo cargado; uno, ese mes; dos,
    de uno a otro. Uno mal escrito, al revés o de más sale con 2 y el uso,
    antes de conectar."""

    @pytest.mark.parametrize("argumentos", [
        ["2025-13"], ["2025-1"], ["2025-03", "2025-01"], ["2025-01", "2025-02", "2025-03"],
    ])
    def test_sale_con_2_y_el_uso_sin_conectar(self, monkeypatch, capsys, argumentos):
        def _no(*args, **kwargs):
            raise AssertionError("con un periodo mal escrito no se conecta")

        monkeypatch.setattr(cobertura, "conectar", _no)
        with pytest.raises(SystemExit) as info:
            cobertura._main(argumentos)
        assert info.value.code == 2
        captura = capsys.readouterr()
        assert captura.out == ""
        assert USO in captura.err


@pytest.fixture
def dos_meses(conn):
    """Una concesión sin NIF el 10 de enero y otra con NIF el 10 de febrero;
    un contrato cuyo anuncio salió el 15 de enero; las ventanas de BDNS del 15
    de enero y del 3 de febrero, barridas."""
    _sembrar_concesiones(conn, [
        {"fecha_concesion": "2025-01-10", "fecha_alta": "2025-03-05", "nif_beneficiario": None},
        {"fecha_concesion": "2025-02-10", "fecha_alta": "2025-03-05"},
    ])
    _sembrar_contratos(conn, [{"documento_id": "BOE-B-2025-9101"}])
    _anunciar(conn, "BOE-B-2025-9101", "2025-01-15")
    _sembrar_observacion_boe(conn, "2025-01-15", declarados=1, almacenados=1)
    _sembrar_ventana_barrida(conn, "2025-01-15", "2025-02-20 06:00:00+00")
    _sembrar_ventana_barrida(conn, "2025-02-03", "2025-02-20 06:00:00+00")
    conn.commit()
    return conn


def _salida(capsys, argumentos: list[str]) -> list[str]:
    cobertura._main(argumentos)
    return capsys.readouterr().out.splitlines()


class TestElPeriodo:
    def test_sin_periodo_las_lineas_de_siempre(self, dos_meses, capsys):
        with dos_meses.cursor() as cur:
            cur.execute("SELECT * FROM v_cobertura ORDER BY libro, figura, ventana NULLS FIRST")
            filas = cur.fetchall()
        dos_meses.rollback()
        lineas = _salida(capsys, [])
        assert lineas == cobertura.lineas(filas)
        assert "concesiones/no atribuidos: 1/2 = 50.000%  [concesiones vigentes]" in lineas

    def test_un_mes_con_su_cabecera_y_sus_cifras(self, dos_meses, capsys):
        lineas = _salida(capsys, ["2025-01"])
        assert lineas[:2] == ["## periodo: 2025-01 (1 mes pedido)", FECHAS]
        assert "concesiones/no atribuidos: 1/1 = 100.000%  [concesiones vigentes, del periodo]" in lineas
        assert "contratos/adjudicatario sin clave: 0/1 = 0.000%  [contratos vigentes, del periodo]" in lineas
        # De las dos ventanas barridas, sólo la de enero; y el mes, sólo enero.
        assert [l.split(":")[0] for l in lineas if "descartes de L0/" in l] == [
            "concesiones/descartes de L0/2025-01-15"]
        assert [l.split(":")[0] for l in lineas if "ventanas del mes barridas/" in l] == [
            "concesiones/ventanas del mes barridas/2025-01"]

    def test_dos_meses_con_su_rotulo(self, dos_meses, capsys):
        lineas = _salida(capsys, ["2025-01", "2025-02"])
        assert lineas[:2] == ["## periodo: 2025-01..2025-02 (2 meses pedidos)", FECHAS]
        assert "concesiones/no atribuidos: 1/2 = 50.000%  [concesiones vigentes, del periodo]" in lineas

    def test_los_ajustes_van_en_la_transaccion_de_la_lectura(self, dos_meses):
        anotada = ConexionQueAnota(dos_meses)
        cobertura.leer_cobertura(anotada, cobertura.leer_periodo(["2025-02"]))
        (lectura,) = [t for t in anotada.transacciones if t]
        assert lectura[:3] == [
            "SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY",
            "SET LOCAL \"boe\".\"periodo_desde\" = '2025-02-01'",
            "SET LOCAL \"boe\".\"periodo_hasta\" = '2025-03-01'",
        ]
        assert lectura[-1] == cobertura.CONSULTA

    def test_un_mes_pedido_sin_datos_lo_dice(self, dos_meses, capsys):
        # RV-5 (DR-1): antes, un mes sin barrer imprimía sus `0/0` y callaba.
        lineas = _salida(capsys, ["2025-04"])
        assert ("concesiones/ventanas del mes barridas/2025-04:"
                " ninguna ventana barrida; no hay ceros, hay datos sin mirar") in lineas
        assert ("contratos/completitud del sumario/2025-04:"
                " ninguna ventana con sumario; no hay ceros, hay datos sin mirar") in lineas

    def test_los_meses_seguidos_sin_datos_van_en_un_tramo(self, dos_meses, capsys):
        lineas = _salida(capsys, ["2025-03", "2025-05"])
        assert ("concesiones/ventanas del mes barridas/2025-03..2025-05 (3 meses):"
                " ninguna ventana barrida; no hay ceros, hay datos sin mirar") in lineas

    def test_un_mes_con_datos_en_los_dos_libros_no_lleva_lineas_de_hueco(self, dos_meses, capsys):
        # Enero tiene ventana barrida (2025-01-15) y día con sumario (el anuncio).
        lineas = _salida(capsys, ["2025-01"])
        assert not [linea for linea in lineas if cobertura.SIN_MIRAR in linea]


class TestLasCifrasGuardadas:
    """Con `guardadas` y sin periodo se lee `mv_cobertura` (`0048`). La siembra
    es la de `dos_meses`, que llega después de migrar: sin `recalcular`,
    `mv_cobertura` tiene las filas de una base vacía."""

    @pytest.fixture
    def recalculadas(self, dos_meses):
        recalcular(dos_meses)
        return dos_meses

    @staticmethod
    def _otra_de_enero_sin_nif(conn) -> None:
        _sembrar_concesiones(conn, [_g(
            2, fecha_concesion="2025-01-20", fecha_alta="2025-03-05", nif_beneficiario=None)])
        conn.commit()

    @staticmethod
    def _no_atribuidos(filas) -> tuple[int, int]:
        (par,) = [(f[3], f[4]) for f in filas if f[1] == "no atribuidos"]
        return par

    def test_leer_cobertura_guardadas_da_lo_mismo_que_en_vivo(self, recalculadas):
        guardada = cobertura.leer_cobertura(recalculadas, guardadas=True)
        viva = cobertura.leer_cobertura(recalculadas)
        assert guardada == viva
        assert self._no_atribuidos(viva) == (1, 2)

    def test_sin_guardadas_no_lee_la_guardada(self, recalculadas):
        antes = cobertura.leer_cobertura(recalculadas, guardadas=True)
        self._otra_de_enero_sin_nif(recalculadas)
        assert self._no_atribuidos(cobertura.leer_cobertura(recalculadas)) == (2, 3)
        assert cobertura.leer_cobertura(recalculadas, guardadas=True) == antes

    def test_leer_cobertura_con_periodo_lee_en_vivo_aunque_pida_guardadas(self, recalculadas):
        self._otra_de_enero_sin_nif(recalculadas)
        enero = cobertura.leer_periodo(["2025-01"])
        filas = cobertura.leer_cobertura(recalculadas, enero, guardadas=True)
        assert filas == cobertura.leer_cobertura(recalculadas, enero)
        assert self._no_atribuidos(filas) == (2, 2)

    def test_la_guardada_no_lee_la_vista_viva(self, recalculadas):
        antes = cobertura.leer_cobertura(recalculadas)
        recalculadas.execute(sql.SQL("ALTER VIEW v_cobertura RENAME TO sin_v_cobertura"))
        recalculadas.commit()
        assert cobertura.leer_cobertura(recalculadas, guardadas=True) == antes

    def test_leer_cobertura_guardadas_sin_0048_nombra_0048(self, recalculadas):
        quitar(recalculadas)
        with pytest.raises(migraciones.EsquemaIncompleto,
                           match=re.escape("mv_cobertura (migración 0048)")):
            cobertura.leer_cobertura(recalculadas, guardadas=True)
        # Las lecturas en vivo no piden `0048`.
        assert self._no_atribuidos(cobertura.leer_cobertura(recalculadas)) == (1, 2)
        enero = cobertura.leer_periodo(["2025-01"])
        assert self._no_atribuidos(
            cobertura.leer_cobertura(recalculadas, enero, guardadas=True)) == (1, 1)


class TestSinLaMigracionDeA8b:
    """Una base sin `0036` (O-7): sin periodo, las líneas de siempre; con
    periodo, sale con 2 nombrando `0036`, porque cada fila sería de todo lo
    cargado bajo la cabecera de un mes."""

    @pytest.fixture
    def hasta_0035(self, conexion_bd, monkeypatch, tmp_path):
        directorio = tmp_path / "migraciones"
        directorio.mkdir()
        for fichero in Path(DIRECTORIO_POR_DEFECTO).glob("*.sql"):
            if fichero.name[:4] < "0036":
                shutil.copy(fichero, directorio / fichero.name)
        aplicar(conexion_bd, directorio)
        conexion_bd.commit()
        monkeypatch.setattr(cobertura, "conectar", lambda: ConexionQueNoSeCierra(conexion_bd))
        return conexion_bd

    def test_con_periodo_sale_con_2_y_nombra_0036(self, hasta_0035, capsys):
        with pytest.raises(SystemExit) as info:
            cobertura._main(["2025-01"])
        assert info.value.code == 2
        captura = capsys.readouterr()
        assert captura.out == ""
        assert "migración 0036" in captura.err

    def test_sin_periodo_sale_con_0(self, hasta_0035, capsys):
        cobertura._main([])
        assert capsys.readouterr().out.startswith("concesiones/")
