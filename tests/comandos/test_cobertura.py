"""El punto de entrada de sólo lectura de S8: `python -m boe_agent.comandos.cobertura`.

Dos frentes, uno por clase. `TestSoloLee` fija la disciplina de sólo
lectura -- ninguna migración, ningún fallo silencioso sobre un esquema a
medias, ninguna fila escrita -- que es lo único que un punto de entrada
aporta y `db/` no ve. `TestLaFraseQueLeeElOperador` fija el formato: cada
cifra sale con su numerador, su denominador y el nombre de su población, y
nunca un porcentaje suelto.

La base llega migrada hasta `0014` (fixture `conn`) y se siembra con INSERT
directos, mismo motivo que `tests/db/test_vistas.py` da: pasar por la
proyección o por la ingesta mediría esas unidades, no este comando.
"""

from decimal import Decimal

import pytest

from boe_agent.comandos import cobertura
from boe_agent.db import migraciones
from boe_agent.db.migraciones import DIRECTORIO_POR_DEFECTO, aplicar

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
def conn(conexion_bd, monkeypatch):
    """Conexión migrada hasta `0014`, con `conectar` de `cobertura`
    sustituido: `_main` no debe volver a aplicar nada sobre ella."""
    aplicar(conexion_bd, DIRECTORIO_POR_DEFECTO)
    monkeypatch.setattr(
        cobertura, "conectar", lambda: ConexionQueNoSeCierra(conexion_bd)
    )
    return conexion_bd


class TestSoloLee:
    def test_no_aplica_migraciones(self, conn, monkeypatch):
        def _rota(*args, **kwargs):
            raise AssertionError("cobertura._main no debe aplicar migraciones")

        monkeypatch.setattr(migraciones, "aplicar", _rota)

        cobertura._main()  # no debe llamar a `aplicar`; si lo hace, `_rota` revienta

    def test_exige_la_tabla_de_entidades_que_lee_0016(self):
        # `0016` hace que `v_cobertura` lea `entidad`; un esquema sin ella
        # tiene que fallar por nombre en `exigir_tablas`, no más tarde.
        assert "entidad" in cobertura.TABLAS_EXIGIDAS

    def test_exige_la_vista_de_ventanas_que_lee_0017(self):
        # Revisión de P2: la fila `ventanas del mes barridas` lee
        # `v_ventanas_barridas`; mismo motivo que `entidad` arriba.
        assert "v_ventanas_barridas" in cobertura.TABLAS_EXIGIDAS

    def test_exige_la_cola_que_lee_0021(self):
        # O1: las filas `dias en dead_letter` leen `cola_de_trabajo`; mismo
        # motivo que `entidad` arriba.
        assert "cola_de_trabajo" in cobertura.TABLAS_EXIGIDAS

    def test_con_el_esquema_a_medias_dice_que_falta_y_sale_distinto_de_cero(
        self, conexion_bd, monkeypatch
    ):
        # Sin ninguna migración aplicada: ni siquiera existe `v_cobertura`.
        monkeypatch.setattr(
            cobertura, "conectar", lambda: ConexionQueNoSeCierra(conexion_bd)
        )

        with pytest.raises(SystemExit) as info:
            cobertura._main()

        assert info.value.code != 0

    def test_no_escribe_ni_una_fila(self, conn):
        _sembrar_concesion(conn)
        conn.commit()  # confirmada aparte: el rollback de `_main` es del suyo, no de esto
        migraciones_antes = _contar(conn, "migracion")
        concesiones_antes = _contar(conn, "concesion")

        cobertura._main()

        assert _contar(conn, "migracion") == migraciones_antes
        assert _contar(conn, "concesion") == concesiones_antes


class TestLaFraseQueLeeElOperador:
    def _lineas(self, capsys) -> list[str]:
        salida = capsys.readouterr().out
        return [linea for linea in salida.splitlines() if linea.strip()]

    def test_cada_cifra_sale_con_su_denominador(self, conn, capsys):
        _sembrar_concesion(conn)

        cobertura._main()

        for linea in self._lineas(capsys):
            assert "/" in linea.split("=")[0], linea

    def test_cada_cifra_nombra_su_poblacion(self, conn, capsys):
        _sembrar_concesion(conn)

        cobertura._main()

        for linea in self._lineas(capsys):
            assert linea.rstrip().endswith("]"), linea
            assert "[" in linea, linea

    def test_ninguna_linea_trae_un_porcentaje_sin_su_par(self, conn, capsys):
        _sembrar_concesion(conn)

        cobertura._main()

        for linea in self._lineas(capsys):
            if "%" in linea:
                izquierda, _, _ = linea.partition("=")
                assert "/" in izquierda, linea

    def test_una_poblacion_vacia_dice_sin_denominador_y_no_cero_por_ciento(
        self, conn, capsys
    ):
        # `contrato` y `contrato_cuarentena` quedan vacías a propósito: la
        # fila «contratos/cuarentena» tiene denominador 0.
        cobertura._main()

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

        cobertura._main()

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

        cobertura._main()  # no debe lanzar SystemExit
