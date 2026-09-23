"""El punto de entrada de sólo lectura de F1: `python -m boe_agent.comandos.ficha`.

Criterios F1-C3 (lo impreso), C7, C9, C10 y C11 del diseño
(`docs/superpowers/specs/2026-09-23-unidad-f1-ficha-design.md` §2.4, §5).
La población es la de `tests/db/test_ficha.py`, sembrada con su fixture.
"""

import shutil
from pathlib import Path

import pytest

from boe_agent.comandos import ficha as comando
from boe_agent.db import entidades
from boe_agent.db.entidades import Cuota
from boe_agent.db.migraciones import DIRECTORIO_POR_DEFECTO, aplicar
# `conn` y `sembrada` son fixtures: importarlas las registra en este módulo.
from tests.db.test_ficha import NIF_AMBOS, NIF_SOLO_BOE, _concesion, conn, sembrada  # noqa: F401
from tests.db.test_vistas import (
    _sembrar_concesiones,
    _sembrar_observacion_boe,
    _sembrar_ventana_barrida,
)

pytestmark = pytest.mark.db


class ConexionQueNoSeCierra:
    def __init__(self, conn):
        self._conn = conn

    def __getattr__(self, nombre):
        return getattr(self._conn, nombre)

    def close(self):
        pass


def _ejecutar(monkeypatch, capsys, conn, *argumentos) -> tuple[int, list[str], str]:
    monkeypatch.setattr("sys.argv", ["ficha", *argumentos])
    if conn is not None:
        monkeypatch.setattr(comando, "conectar", lambda: ConexionQueNoSeCierra(conn))
    codigo = 0
    try:
        comando._main()
    except SystemExit as salida:
        codigo = salida.code
    capturado = capsys.readouterr()
    return codigo, capturado.out.splitlines(), capturado.err


def _no_conectes():
    raise AssertionError("este camino no debe conectar")


class TestSinConectar:
    def test_sin_argumento_sale_con_2(self, monkeypatch, capsys):
        monkeypatch.setattr(comando, "conectar", _no_conectes)
        codigo, salida, error = _ejecutar(monkeypatch, capsys, None)
        assert codigo == 2 and "uso:" in error and salida == []

    @pytest.mark.parametrize("entrada", ["****0891*", "fundaci*"])
    def test_enmascarado_sale_con_2(self, monkeypatch, capsys, entrada):
        monkeypatch.setattr(comando, "conectar", _no_conectes)
        codigo, salida, error = _ejecutar(monkeypatch, capsys, None, entrada)
        assert codigo == 2 and error.strip() == comando.MENSAJE_ENMASCARADO and salida == []


class TestEsquemaIncompleto:
    def test_sin_0018_un_texto_sale_con_2_nombrando_la_funcion(
        self, conexion_bd, monkeypatch, capsys, tmp_path
    ):
        hasta_0017 = tmp_path / "migraciones"
        hasta_0017.mkdir()
        for fichero in Path(DIRECTORIO_POR_DEFECTO).glob("*.sql"):
            if fichero.name[:4] < "0018":
                shutil.copy(fichero, hasta_0017 / fichero.name)
        aplicar(conexion_bd, hasta_0017)
        conexion_bd.commit()
        codigo, _, error = _ejecutar(monkeypatch, capsys, conexion_bd, "cruz roja")
        assert codigo == 2 and "buscar_entidades" in error
        assert conexion_bd.execute(
            "SELECT to_regprocedure('buscar_entidades(text)') IS NULL"
        ).fetchone() == (True,)


class TestLaFicha:
    def test_dos_totales_y_ninguna_suma_impresa(self, sembrada, monkeypatch, capsys):
        codigo, salida, _ = _ejecutar(monkeypatch, capsys, sembrada, NIF_AMBOS)
        texto = "\n".join(salida)
        assert codigo == 0
        assert "1234.56 ayuda_equivalente" in texto
        assert "7000.00 importe_adjudicacion" in texto
        assert "8234.56" not in texto

    def test_el_orden_de_las_secciones(self, sembrada, monkeypatch, capsys):
        _, salida, _ = _ejecutar(monkeypatch, capsys, sembrada, NIF_AMBOS)
        indice = {
            clave: next(i for i, l in enumerate(salida) if l.startswith(clave))
            for clave in ("# nif:", "## concesiones", "## contratos", "## cobertura", "AVISO")
        }
        assert list(indice.values()) == sorted(indice.values())

    def test_toda_companera_sin_ventana_se_imprime(self, sembrada, monkeypatch, capsys):
        esperadas = sembrada.execute(
            "SELECT count(*) FROM v_cobertura WHERE ventana IS NULL"
        ).fetchone()[0]
        sembrada.rollback()
        _, salida, _ = _ejecutar(monkeypatch, capsys, sembrada, NIF_AMBOS)
        inicio = salida.index("compañeras:")
        fin = next(i for i, l in enumerate(salida) if l.startswith("AVISO"))
        assert fin - inicio - 1 == esperadas

    def test_solo_contratos_sale_con_0(self, sembrada, monkeypatch, capsys):
        codigo, salida, _ = _ejecutar(monkeypatch, capsys, sembrada, NIF_SOLO_BOE)
        assert codigo == 0
        assert f"# nif:{NIF_SOLO_BOE}  (sin fila en entidad)" in salida
        assert "## concesiones: 0 vigentes" in salida

    def test_ningun_libro_sale_con_1_y_dice_el_periodo(self, sembrada, monkeypatch, capsys):
        codigo, salida, _ = _ejecutar(monkeypatch, capsys, sembrada, "Q2866001G")
        assert codigo == 1
        assert salida[0] == "ningún libro tiene filas para nif:Q2866001G"
        assert "## cobertura" in salida

    def test_una_idp_no_tiene_contratos(self, sembrada, monkeypatch, capsys):
        codigo, salida, _ = _ejecutar(monkeypatch, capsys, sembrada, "asociacion sin nif")
        assert codigo == 0
        assert "   no aplica: sin NIF, el BOE sólo se cruza por NIF" in salida


class TestElPeriodo:
    def test_las_dos_lineas_de_periodo_no_vacio_se_imprimen(self, sembrada, monkeypatch, capsys):
        # Una ventana barrida de concesiones y una observación del BOE, las
        # dos en enero: las filas no vacías de las dos figuras de periodo
        # (F1-C7). `barrida` se construye con el mismo formateador que usa
        # `comandos/cobertura.py` para no fijar el porcentaje a mano.
        _sembrar_ventana_barrida(sembrada, "2025-01-15", "2025-02-01T12:00:00Z")
        _sembrar_observacion_boe(
            sembrada, "2025-01-15", declarados=3, almacenados=3,
            observado_en="2025-01-15T10:00:00Z",
        )
        sembrada.commit()
        barrida = sembrada.execute(
            "SELECT libro, figura, ventana, numerador, denominador, poblacion"
            " FROM v_cobertura WHERE libro = 'concesiones'"
            "   AND figura = 'ventanas del mes barridas' AND ventana = '2025-01'"
        ).fetchone()
        sembrada.rollback()
        assert barrida is not None
        libro, figura, ventana, numerador, denominador, poblacion = barrida
        cuota = Cuota(numerador, denominador, poblacion)
        porcentaje = "sin denominador" if cuota.porcentaje is None else f"{cuota.porcentaje:.3f}%"
        linea_barrida = (
            f"{libro}/{figura}/{ventana}: {cuota.numerador}/{cuota.denominador} = "
            f"{porcentaje}  [{cuota.poblacion}]"
        )

        _, salida, _ = _ejecutar(monkeypatch, capsys, sembrada, NIF_AMBOS)
        assert linea_barrida in salida
        assert (
            "periodo observado [contratos]: 1 ventanas con sumario,"
            " 2025-01-15..2025-01-15" in salida
        )


class TestCandidatas:
    def test_ninguna_sale_con_1_y_dice_por_que(self, sembrada, monkeypatch, capsys):
        codigo, salida, _ = _ejecutar(monkeypatch, capsys, sembrada, "zorzalera")
        assert codigo == 1
        assert salida == ['"zorzalera": ninguna entidad coincide', comando.NOTA_SIN_COINCIDENCIAS]

    def test_varias_sale_con_1_con_veinte_y_la_cuenta(self, conn, monkeypatch, capsys):
        nifs = [f"B{n:07d}{'ABCDEFGHIJ'[n % 10]}" for n in range(1_000_000, 1_000_025)]
        _sembrar_concesiones(
            conn,
            [
                _concesion(i, nif_beneficiario=nif, id_persona=3000 + i,
                           beneficiario_raw=f"{nif} COOPERATIVA ZORZALERA")
                for i, nif in enumerate(nifs)
            ],
        )
        entidades.proyectar_entidades(conn)
        conn.commit()
        codigo, salida, _ = _ejecutar(monkeypatch, capsys, conn, "zorzalera")
        assert codigo == 1
        assert salida[0] == '"zorzalera": 25 entidades coinciden; la ficha necesita una.'
        assert len([l for l in salida if l.startswith("   nif:")]) == 20
        assert "   … y 5 más" in salida


class TestElTope:
    def test_veinticinco_convocatorias_imprimen_veinte(self, conn, monkeypatch, capsys):
        _sembrar_concesiones(
            conn,
            [
                _concesion(i, nif_beneficiario=NIF_AMBOS, id_persona=5001,
                           id_convocatoria=100 + i, convocatoria=f"CONVOCATORIA {i}")
                for i in range(25)
            ],
        )
        entidades.proyectar_entidades(conn)
        conn.commit()
        _, salida, _ = _ejecutar(monkeypatch, capsys, conn, NIF_AMBOS)
        assert "   por convocatoria (25 filas)" in salida
        assert "   … y 5 filas más" in salida
        # Las filas impresas, no sólo el pie: sin el tope, la cuenta y el
        # `… y 5 filas más` salen igual. Entre la cabecera de la agrupación
        # y el pie van la línea de columnas y las filas.
        inicio = salida.index("   por convocatoria (25 filas)")
        fin = salida.index("   … y 5 filas más")
        assert fin - inicio - 2 == comando.MAXIMO_FILAS == 20
