"""El punto de entrada de sólo lectura de F1: `python -m boe_agent.comandos.ficha`.

Criterios F1-C3 (lo impreso), C7, C9, C10 y C11 del diseño
(`docs/superpowers/specs/2026-09-23-unidad-f1-ficha-design.md` §2.4, §5).
La población es la de `tests/db/test_ficha.py`, sembrada con su fixture.
Criterios P3b-C8, C9, C11 y C12 (lo impreso) del diseño de P3b en
`TestPorNombre` y `TestEsquemaIncompleto`.
"""

import shutil
from decimal import Decimal
from pathlib import Path

import pytest

from boe_agent.comandos import ficha as comando
from boe_agent.db import entidades
from boe_agent.db.entidades import Cuota
from boe_agent.db.migraciones import DIRECTORIO_POR_DEFECTO, aplicar
from boe_agent.dominio.compromisos import ETIQUETA_COMPROMISOS
# `conn` y `sembrada` son fixtures: importarlas las registra en este módulo.
from tests.db.test_ficha import (  # noqa: F401
    NIF_AMBOS,
    NIF_SOLO_BOE,
    _concesion,
    _contrato,
    conn,
    sembrada,
)
from tests.db.test_vistas import (
    _sembrar_concesiones,
    _sembrar_contratos,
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


def _ejecutar(monkeypatch, capsys, conn, *argumentos) -> tuple[int | str | None, list[str], str]:
    monkeypatch.setattr("sys.argv", ["ficha", *argumentos])
    if conn is not None:
        monkeypatch.setattr(comando, "conectar", lambda: ConexionQueNoSeCierra(conn))
    codigo: int | str | None = 0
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

    def test_sin_0024_un_texto_sale_con_2_y_un_nif_sale_con_0(
        self, conexion_bd, monkeypatch, capsys
    ):
        # P3b-C8, la mitad de la ficha. Mutación: dejar la función fuera de
        # `FUNCIONES_EXIGIDAS` -> `UndefinedFunction` en vez de salida 2.
        #
        # S9c: la ficha por NIF lee `importe_propio` de `v_adjudicacion`
        # (`0029`), así que ya no hay una base hasta `0023` que la sirva; la
        # base sin la función es la completa a la que se le quita.
        aplicar(conexion_bd, DIRECTORIO_POR_DEFECTO)
        conexion_bd.execute("DROP FUNCTION buscar_adjudicatarios(text)")
        _sembrar_contratos(conexion_bd, [_contrato(40, nif_adjudicatario=NIF_SOLO_BOE)])
        conexion_bd.commit()

        codigo, _, error = _ejecutar(monkeypatch, capsys, conexion_bd, "suministros")
        assert codigo == 2
        assert "buscar_adjudicatarios(text) (migración 0024)" in error

        codigo, salida, _ = _ejecutar(monkeypatch, capsys, conexion_bd, NIF_SOLO_BOE)
        assert codigo == 0 and salida[0] == f"# nif:{NIF_SOLO_BOE}  (sin fila en entidad)"

    @pytest.mark.parametrize("entrada", [NIF_SOLO_BOE, "suministros"])
    def test_sin_0029_un_nif_y_un_texto_salen_con_2_nombrando_la_funcion(
        self, conexion_bd, monkeypatch, capsys, tmp_path, entrada
    ):
        # S9d, tarea 2. Una base en `0028` tiene todas las relaciones y las
        # funciones de búsqueda, pero no las columnas de `0029`
        # (`importe_propio`...): sin la comprobación, el primer `SELECT`
        # fallaría con `UndefinedColumn`. Mutación: dejar la función fuera de
        # la ruta del NIF (o del texto) -> `UndefinedColumn` en vez de salida 2.
        hasta_0028 = tmp_path / "migraciones"
        hasta_0028.mkdir()
        for fichero in Path(DIRECTORIO_POR_DEFECTO).glob("*.sql"):
            if fichero.name[:4] < "0029":
                shutil.copy(fichero, hasta_0028 / fichero.name)
        aplicar(conexion_bd, hasta_0028)
        conexion_bd.commit()

        codigo, salida, error = _ejecutar(monkeypatch, capsys, conexion_bd, entrada)

        assert codigo == 2 and salida == []
        assert "clave_adjudicatario(text,text) (migración 0029)" in error
        assert conexion_bd.execute(
            "SELECT to_regprocedure('clave_adjudicatario(text,text)') IS NULL"
        ).fetchone() == (True,)


class TestLaFicha:
    def test_dos_totales_y_ninguna_suma_impresa(self, sembrada, monkeypatch, capsys):
        codigo, salida, _ = _ejecutar(monkeypatch, capsys, sembrada, NIF_AMBOS)
        texto = "\n".join(salida)
        assert codigo == 0
        assert "1234.56 ayuda_equivalente" in texto
        assert "7000.00 importe_propio" in texto
        assert "8234.56" not in texto

    def test_un_lote_compartido_sale_en_su_bloque_y_no_en_el_dinero_propio(
        self, conn, monkeypatch, capsys
    ):
        # S9c. 500.00 propio y 9000.00 de un lote con dos adjudicatarios:
        # la ficha imprime 2 vigentes, 500.00 de dinero propio y el lote en
        # `compartidos` con su importe entero; 9500.00 no aparece en ninguna
        # línea.
        _sembrar_contratos(conn, [
            _contrato(50, nif_adjudicatario=NIF_AMBOS, importe_adjudicacion=Decimal("500.00"),
                      lote="1"),
            _contrato(51, nif_adjudicatario=NIF_AMBOS, importe_adjudicacion=Decimal("9000.00"),
                      lote="1", adjudicatario_raw="EMPRESA DE PRUEBA, S.A."),
            _contrato(51, nif_adjudicatario="B12345674", importe_adjudicacion=Decimal("9000.00"),
                      lote="1", adjudicatario_raw="SOCIO, S.L.", fila_hash=f"{91_199:064x}"),
        ])
        conn.commit()

        codigo, salida, _ = _ejecutar(monkeypatch, capsys, conn, NIF_AMBOS)

        texto = "\n".join(salida)
        assert codigo == 0
        assert f"## contratos: nif_adjudicatario = {NIF_AMBOS} · 2 vigentes" \
               " · 500.00 importe_propio · 2 anuncios" in texto
        assert "importe_adjudicacion" not in texto
        inicio = salida.index("   compartidos (1 filas)")
        assert salida[inicio + 1] == "   documento_id · lote · adjudicatarios · importe_lote"
        assert salida[inicio + 2] == "   BOE-B-2025-91051 · 1 · 2 · 9000.00"
        # (`v_cobertura` sí lleva el 9500.00 del total de la base, y está
        # después del bloque de contratos.)
        assert "9500.00" not in "\n".join(salida[:salida.index("## cobertura")])
        # Va dentro del bloque de contratos, antes de la cobertura.
        assert salida.index("## contratos: nif_adjudicatario = " + NIF_AMBOS
                            + " · 2 vigentes · 500.00 importe_propio · 2 anuncios") < inicio \
            < salida.index("## cobertura")

    def test_la_ultima_linea_es_la_etiqueta_de_los_compromisos(
        self, sembrada, monkeypatch, capsys
    ):
        # A9: tras el aviso, una vez; `lineas_salida` (lo que pinta la web) no
        # la lleva, porque la página la tiene de `base.html`.
        codigo, salida, _ = _ejecutar(monkeypatch, capsys, sembrada, NIF_AMBOS)
        assert codigo == 0
        assert salida[-1] == ETIQUETA_COMPROMISOS
        assert salida.count(ETIQUETA_COMPROMISOS) == 1

    def test_una_ficha_vacia_tambien_lleva_la_etiqueta(self, sembrada, monkeypatch, capsys):
        codigo, salida, _ = _ejecutar(monkeypatch, capsys, sembrada, "Q2866001G")
        assert codigo == 1
        assert salida[-1] == ETIQUETA_COMPROMISOS

    def test_sin_lote_compartido_no_hay_bloque(self, sembrada, monkeypatch, capsys):
        _, salida, _ = _ejecutar(monkeypatch, capsys, sembrada, NIF_AMBOS)
        assert not any(l.startswith("   compartidos (") for l in salida)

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
        assert salida == ['"zorzalera": ninguna entidad ni adjudicatario coincide']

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
        assert salida[0] == '"zorzalera": 25 claves coinciden; la ficha necesita una.'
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


class TestPorNombre:
    def test_solo_contratos_por_nombre_imprime_su_ficha(self, sembrada, monkeypatch, capsys):
        # P3b-C9.
        codigo, salida, _ = _ejecutar(monkeypatch, capsys, sembrada, "solo boe")
        assert codigo == 0
        assert salida[0] == f"# nif:{NIF_SOLO_BOE}  (sin fila en entidad)"
        assert "## contratos: nif_adjudicatario = " + NIF_SOLO_BOE in "\n".join(salida)

    def test_las_candidatas_dicen_cada_libro_por_separado(self, conn, monkeypatch, capsys):
        # P3b-C11, lo impreso. Mutación: ordenar por la suma -> el contrato
        # primero; una línea con "4" (1 + 3) sería la suma.
        _sembrar_concesiones(conn, [
            _concesion(0, nif_beneficiario="B12345674", id_persona=4201,
                       beneficiario_raw="B12345674 FUNDACION ALCORNOQUE"),
        ])
        _sembrar_contratos(conn, [
            _contrato(50 + i, nif_adjudicatario=NIF_SOLO_BOE,
                      adjudicatario_raw="ALCORNOQUE OBRAS, S.A.")
            for i in range(3)
        ])
        entidades.proyectar_entidades(conn)
        conn.commit()
        codigo, salida, _ = _ejecutar(monkeypatch, capsys, conn, "alcornoque")
        assert codigo == 1
        assert salida == [
            '"alcornoque": 2 claves coinciden; la ficha necesita una.',
            "   nif:B12345674 · B12345674 FUNDACION ALCORNOQUE"
            " · concesiones 1 grafías, 1 veces",
            f"   nif:{NIF_SOLO_BOE} · ALCORNOQUE OBRAS, S.A. · contratos 1 grafías, 3 adjudicaciones",
            "repite con el NIF: python -m boe_agent.comandos.ficha <NIF>",
        ]

    def test_solo_enmascarado_sale_con_1_y_lo_dice(self, conn, monkeypatch, capsys):
        # P3b-C12. Mutación: no imprimir la línea -> falta.
        _sembrar_contratos(conn, [
            _contrato(60, nif_adjudicatario="****0891*", adjudicatario_raw="Alcornoque Garcia"),
        ])
        conn.commit()
        codigo, salida, _ = _ejecutar(monkeypatch, capsys, conn, "alcornoque")
        assert codigo == 1
        assert salida == [
            '"alcornoque": ninguna entidad ni adjudicatario coincide',
            comando.linea_sin_ficha("alcornoque", 1),
        ]
        assert salida[1] == (
            "además casan 1 adjudicaciones del BOE con NIF enmascarado o ausente;"
            ' sin ficha (python -m boe_agent.comandos.buscar "alcornoque")'
        )

    def test_una_ficha_con_un_enmascarado_de_mas_lo_dice_tras_la_cabecera(
        self, sembrada, monkeypatch, capsys
    ):
        # P3b-C12. Mutación: imprimir la línea tras el AVISO -> no es la segunda.
        _sembrar_contratos(sembrada, [
            _contrato(61, nif_adjudicatario="****0891*", adjudicatario_raw="Solo Boe Garcia"),
        ])
        sembrada.commit()
        codigo, salida, _ = _ejecutar(monkeypatch, capsys, sembrada, "solo boe")
        assert codigo == 0
        assert salida[0] == f"# nif:{NIF_SOLO_BOE}  (sin fila en entidad)"
        assert salida[1] == comando.linea_sin_ficha("solo boe", 1)
        assert salida.count(comando.linea_sin_ficha("solo boe", 1)) == 1

    def test_una_clave_en_los_dos_libros_no_suma_en_las_candidatas(
        self, conn, monkeypatch, capsys
    ):
        # Diseño §4, "No cross-ledger sum": una clave fundida imprime cada
        # cuenta en su columna, nunca su suma. Mutación: en `_candidata`,
        # imprimir `veces_c + adjudicaciones` para la clave fundida -> "3"
        # aparece donde debería decir "2 adjudicaciones".
        nif_fundida, nif_segunda = "A00000001", "B00000002"
        _sembrar_concesiones(conn, [
            _concesion(70, nif_beneficiario=nif_fundida, id_persona=4701,
                       beneficiario_raw=f"{nif_fundida} ALCORNOQUE SA"),
            _concesion(71, nif_beneficiario=nif_segunda, id_persona=4702,
                       beneficiario_raw=f"{nif_segunda} ALCORNOQUE DOS"),
        ])
        _sembrar_contratos(conn, [
            _contrato(70 + i, nif_adjudicatario=nif_fundida, adjudicatario_raw="ALCORNOQUE, S.A.")
            for i in range(2)
        ])
        entidades.proyectar_entidades(conn)
        conn.commit()
        codigo, salida, _ = _ejecutar(monkeypatch, capsys, conn, "alcornoque")
        assert codigo == 1
        linea_fundida = (
            f"   nif:{nif_fundida} · {nif_fundida} ALCORNOQUE SA"
            " · concesiones 1 grafías, 1 veces · contratos 1 grafías, 2 adjudicaciones"
        )
        assert linea_fundida in salida
        assert not any("3 veces" in l or "3 adjudicaciones" in l for l in salida)

    def test_las_candidatas_tambien_dicen_el_sin_ficha(self, conn, monkeypatch, capsys):
        # El aviso de `sin_ficha` sale "en toda salida" (P3b §2.4), no sólo
        # en un dossier. Mutación: quitar el `print(sin_ficha)` de la rama
        # `Candidatas` de `_main`.
        _sembrar_concesiones(conn, [
            _concesion(80, nif_beneficiario="A00000003", id_persona=4801,
                       beneficiario_raw="A00000003 ALCORNOQUE UNO"),
            _concesion(81, nif_beneficiario="B00000004", id_persona=4802,
                       beneficiario_raw="B00000004 ALCORNOQUE DOS"),
        ])
        _sembrar_contratos(conn, [
            _contrato(80, nif_adjudicatario="****0891*", adjudicatario_raw="Alcornoque Enmascarado"),
        ])
        entidades.proyectar_entidades(conn)
        conn.commit()
        codigo, salida, _ = _ejecutar(monkeypatch, capsys, conn, "alcornoque")
        assert codigo == 1
        assert salida[0] == '"alcornoque": 2 claves coinciden; la ficha necesita una.'
        assert salida[-2] == "repite con el NIF: python -m boe_agent.comandos.ficha <NIF>"
        assert salida[-1] == comando.linea_sin_ficha("alcornoque", 1)

    def test_el_camino_vacio_por_nombre_tambien_dice_el_sin_ficha(
        self, sembrada, monkeypatch, capsys
    ):
        # `leida.vacia` es alcanzable por nombre: una clave publicada no se
        # desaprende (`entidad_nombre` conserva la grafía aunque sus
        # concesiones dejen de ser vigentes) y, sin contratos de ese NIF,
        # queda vacía en los dos libros. `sembrada` más una fila de lastre
        # aportan 6 recuentos vigentes antes de retirar uno solo, para que
        # la baja no dispare `DimensionMenguada` (umbral 80%: 5/6 ≈ 83%).
        # Mutación: quitar el `print(sin_ficha)` de la rama `leida.vacia`.
        nif = "A00000009"
        _sembrar_concesiones(sembrada, [
            _concesion(50, nif_beneficiario=nif, id_persona=1099,
                       beneficiario_raw="ZARAGATONA SA"),
            _concesion(51, nif_beneficiario="B00000008", id_persona=1098,
                       beneficiario_raw="LASTRE PARA EL UMBRAL"),
        ])
        entidades.proyectar_entidades(sembrada)
        sembrada.commit()
        sembrada.execute(
            "UPDATE concesion SET valid_to = now() WHERE nif_beneficiario = %s", (nif,)
        )
        sembrada.commit()
        with pytest.warns(entidades.EntidadHundida):
            entidades.proyectar_entidades(sembrada)
        sembrada.commit()
        _sembrar_contratos(sembrada, [
            _contrato(70, nif_adjudicatario="****0891*",
                      adjudicatario_raw="Zaragatona Enmascarada"),
        ])
        sembrada.commit()

        codigo, salida, _ = _ejecutar(monkeypatch, capsys, sembrada, "zaragatona")
        assert codigo == 1
        assert salida[0] == f"ningún libro tiene filas para nif:{nif}"
        assert comando.linea_sin_ficha("zaragatona", 1) in salida
