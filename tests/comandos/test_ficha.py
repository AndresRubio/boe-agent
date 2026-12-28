"""El punto de entrada de sólo lectura de F1: `python -m boe_agent.comandos.ficha`.

Criterios F1-C3 (lo impreso), C7, C9, C10 y C11 del diseño
(`docs/superpowers/specs/2026-09-23-unidad-f1-ficha-design.md` §2.4, §5).
La población es la de `tests/db/test_ficha.py`, sembrada con su fixture.
Criterios P3b-C8, C9, C11 y C12 (lo impreso) del diseño de P3b en
`TestPorNombre` y `TestEsquemaIncompleto`.
"""

import shutil
from dataclasses import replace
from decimal import Decimal
from pathlib import Path

import pytest

from boe_agent.comandos import ficha as comando
from boe_agent.db import entidades
from boe_agent.db import ficha as db_ficha
from boe_agent.db.entidades import Cuota
from boe_agent.db.migraciones import DIRECTORIO_POR_DEFECTO, aplicar
from boe_agent.dominio.compromisos import ETIQUETA_COMPROMISOS
# `conn` y `sembrada` son fixtures: importarlas las registra en este módulo.
from tests.db.test_ficha import (  # noqa: F401 -- `conn` y `sembrada` son fixtures
    NIF_AMBOS,
    NIF_SOLO_BOE,
    _concesion,
    _contrato,
    conn,
    sembrada,
)
# La siembra de A2b+A3b con otro nombre, sobre el `conn` de este módulo.
from tests.db.test_cpv_pyme_paginas import A as ALFA
from tests.db.test_cpv_pyme_paginas import B as BETA
from tests.db.test_cpv_pyme_paginas import C as CE
from tests.db.test_cpv_pyme_paginas import sembrada as sembrada_cpv  # noqa: F401 -- una fixture, registrada al importarla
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
    @pytest.mark.usefixtures("conexion_migrada")
    def test_sin_0018_un_texto_sale_con_2_nombrando_la_funcion(
        self, conexion_bd, monkeypatch, capsys
    ):
        # A2b+A3b (DAb-5): una base hasta `0017` ya no llega a la función,
        # porque le faltan las relaciones de `0039` y la ficha las nombra
        # antes. La base sin la función es la completa a la que se le quita,
        # como en la de `0024`.
        conexion_bd.execute("DROP FUNCTION buscar_entidades(text)")
        conexion_bd.commit()
        codigo, salida, error = _ejecutar(monkeypatch, capsys, conexion_bd, "cruz roja")
        assert codigo == 2 and salida == []
        assert "buscar_entidades(text) (migración 0018)" in error

    @pytest.mark.usefixtures("conexion_migrada")
    def test_sin_0024_un_texto_sale_con_2_y_un_nif_sale_con_0(
        self, conexion_bd, monkeypatch, capsys
    ):
        # P3b-C8, la mitad de la ficha. Mutación: dejar la función fuera de
        # `FUNCIONES_EXIGIDAS` -> `UndefinedFunction` en vez de salida 2.
        #
        # S9c: la ficha por NIF lee `importe_propio` de `v_adjudicacion`
        # (`0029`), así que ya no hay una base hasta `0023` que la sirva; la
        # base sin la función es la completa a la que se le quita.
        conexion_bd.execute("DROP FUNCTION buscar_adjudicatarios(text)")
        _sembrar_contratos(conexion_bd, [_contrato(40, nif_adjudicatario=NIF_SOLO_BOE)])
        conexion_bd.commit()

        codigo, _, error = _ejecutar(monkeypatch, capsys, conexion_bd, "suministros")
        assert codigo == 2
        assert "buscar_adjudicatarios(text) (migración 0024)" in error

        codigo, salida, _ = _ejecutar(monkeypatch, capsys, conexion_bd, NIF_SOLO_BOE)
        assert codigo == 0 and salida[0] == f"# nif:{NIF_SOLO_BOE}  (sin fila en entidad)"

    @pytest.mark.parametrize("entrada", [NIF_SOLO_BOE, "suministros"])
    def test_sin_0039_un_nif_y_un_texto_salen_con_2_nombrando_sus_relaciones(
        self, conexion_bd, monkeypatch, capsys, tmp_path, entrada
    ):
        # A2b+A3b (DAb-5). Una base en `0028` no tiene las relaciones de `0039`
        # que lee la ficha, y la comprobación de tablas las nombra antes que la
        # función de `0029` (eso lo fija
        # `tests/db/test_lectura.py::test_exigir_funciones_nombra_la_de_0029`).
        # Sin ella, el primer `SELECT` fallaría con `UndefinedColumn`.
        hasta_0028 = tmp_path / "migraciones"
        hasta_0028.mkdir()
        for fichero in Path(DIRECTORIO_POR_DEFECTO).glob("*.sql"):
            if fichero.name[:4] < "0029":
                shutil.copy(fichero, hasta_0028 / fichero.name)
        aplicar(conexion_bd, hasta_0028)
        conexion_bd.commit()

        codigo, salida, error = _ejecutar(monkeypatch, capsys, conexion_bd, entrada)

        assert codigo == 2 and salida == []
        for relacion in ("v_adjudicacion_pyme", "v_cobertura_paginas", "v_cpv_anuncio"):
            assert f"{relacion} (migración 0039)" in error, relacion
        assert "UndefinedColumn" not in error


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
        # Las de `v_cobertura` y, desde A2b+A3b (DAb-2), las de `v_cobertura_paginas`.
        esperadas = sembrada.execute(
            "SELECT (SELECT count(*) FROM v_cobertura WHERE ventana IS NULL)"
            " + (SELECT count(*) FROM v_cobertura_paginas WHERE ventana IS NULL)"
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


#: Las líneas que añade A2b+A3b al bloque de contratos de `_ficha_sintetica`,
#: y a su cobertura.
NUEVAS_DE_CONTRATOS = [
    "   qué se compró, por código CPV del anuncio (2 filas)",
    "   cpv_codigo · cpv_etiquetas · anuncios · lotes",
    "   45000000 · Trabajos de construcción · 1 · 1",
    "   - · - · 1 · 1",
    "   un anuncio con varios códigos cuenta en cada código; estas filas no se suman",
    "   adjudicaciones con marca PYME: 1/2 = 50.000%  [sus contratos vigentes]",
    "   sin marca: el anuncio no dice si el adjudicatario es PYME; el BOE no publica un «no»",
    "   marca PYME por adjudicación (2 filas)",
    "   documento_id · lote · marca_pyme",
    "   BOE-B-2025-9301 · - · sí",
    "   BOE-B-2025-9304 · 1 · sin marca",
]
NUEVAS_DE_COBERTURA = [
    "contratos/adjudicatario sin marca PYME: 1/2 = 50.000%  [contratos vigentes]",
    "contratos/lote sin CPV legible: 1/2 = 50.000%  [lotes vigentes]",
]

#: Lo que `lineas_ficha` daba para `_ficha_sintetica()` antes de A2b+A3b,
#: sacado del código de `d11e863` con estas mismas filas.
ANTES = [
    "# nif:A08435356  (sin fila en entidad)",
    "grafías del BOE (1): ALFA, S.A. ×2",
    "## concesiones: 0 vigentes",
    "   (sin filas)",
    "## contratos: nif_adjudicatario = A08435356 · 2 vigentes · 100.00 importe_propio"
    " · 2 anuncios",
    "   por órgano (1 filas)",
    "   nif_organo · organo · contratos · importe_propio",
    "   Q2826000H · ORGANO · 2 · 100.00",
    "   por anuncio (2 filas)",
    "   documento_id · lote · importe_propio",
    "   BOE-B-2025-9301 · - · 100.00",
    "   BOE-B-2025-9304 · 1 · -",
    "   compartidos (1 filas)",
    "   documento_id · lote · adjudicatarios · importe_lote",
    "   BOE-B-2025-9304 · 1 · 2 · 1000.00",
    "   importe_lote es el del lote entero, no suyo; no se suma a importe_propio",
    "## cobertura",
    "periodo barrido [concesiones]:",
    "   ninguno",
    "periodo observado [contratos]: ninguna ventana con sumario",
    "compañeras:",
    "contratos/cuarentena: 0/3 = 0.000%  [anuncios]",
    "AVISO: concesiones y contratos son dos libros y aquí no se suman nunca.",
    "Las cifras cubren sólo los periodos de arriba: fuera de ellos no hay",
    '"cero", hay "no mirado".',
]


def _ficha_sintetica(**nuevos) -> db_ficha.Ficha:
    """Una ficha con un lote propio y uno compartido; `nuevos` son los campos
    de A2b+A3b, del bloque de contratos salvo `companeras_paginas`."""
    paginas = nuevos.pop("companeras_paginas", None)
    contratos = db_ficha.BloqueContratos(
        nif="A08435356", n=2, importe_propio=Decimal("100.00"), anuncios=2,
        por_organo=(("Q2826000H", "ORGANO", 2, Decimal("100.00")),),
        por_anuncio=(("BOE-B-2025-9301", None, Decimal("100.00")),
                     ("BOE-B-2025-9304", "1", None)),
        compartidos=(("BOE-B-2025-9304", "1", 2, Decimal("1000.00")),),
        **nuevos,
    )
    return db_ficha.Ficha(
        cabecera=db_ficha.Cabecera("nif:A08435356", None, None),
        grafias_concesiones=(), grafias_boe=(("ALFA, S.A.", 2),),
        concesiones=db_ficha.BloqueConcesiones(0, Decimal(0), None, None, (), ()),
        contratos=contratos,
        companeras=(("contratos", "cuarentena", None, Decimal(0), Decimal(3), "anuncios"),),
        periodo=(),
        **({} if paginas is None else {"companeras_paginas": paginas}),
    )


def _partido(lineas: list[str]) -> list[str]:
    return [trozo for linea in lineas for trozo in linea.split("\n")]


def _nuevas_de_contratos(salida: list[str]) -> list[str]:
    """Las líneas de A2b+A3b del bloque de contratos: de la agrupación por
    CPV a la cobertura."""
    assert "   qué se compró, por código CPV del anuncio (" in "\n".join(salida)
    inicio = next(i for i, l in enumerate(salida)
                  if l.startswith("   qué se compró, por código CPV del anuncio ("))
    assert "## cobertura" in salida
    return salida[inicio:salida.index("## cobertura")]


class TestElCpvYLaMarcaPyme:
    """A2b+A3b (DAb-4): la ficha añade líneas y no cambia ninguna."""

    def test_las_lineas_de_siempre_no_cambian(self):
        antes = _partido(comando.lineas_ficha(_ficha_sintetica()))
        assert antes == ANTES

        despues = _partido(comando.lineas_ficha(_ficha_sintetica(
            por_cpv=(("45000000", "Trabajos de construcción", 1, 1), (None, None, 1, 1)),
            con_marca_pyme=1,
            marca_por_adjudicacion=(("BOE-B-2025-9301", None, True),
                                    ("BOE-B-2025-9304", "1", None)),
            companeras_paginas=(
                ("contratos", "adjudicatario sin marca PYME", None, Decimal(1), Decimal(2),
                 "contratos vigentes"),
                ("contratos", "lote sin CPV legible", None, Decimal(1), Decimal(2),
                 "lotes vigentes"),
            ),
        )))
        nuevas = NUEVAS_DE_CONTRATOS + NUEVAS_DE_COBERTURA
        assert [l for l in despues if l not in nuevas] == ANTES
        assert len(despues) == len(ANTES) + len(nuevas)
        importe_lote = ANTES.index(
            "   importe_lote es el del lote entero, no suyo; no se suma a importe_propio")
        assert despues[importe_lote + 1:importe_lote + 1 + len(NUEVAS_DE_CONTRATOS)] == (
            NUEVAS_DE_CONTRATOS)
        assert despues[-3 - len(NUEVAS_DE_COBERTURA):-3] == NUEVAS_DE_COBERTURA

    def test_ficha_de_a_con_marcas_mezcladas(self, sembrada_cpv, monkeypatch, capsys):
        codigo, salida, _ = _ejecutar(monkeypatch, capsys, sembrada_cpv, ALFA)
        assert codigo == 0
        assert _nuevas_de_contratos(salida) == [
            "   qué se compró, por código CPV del anuncio (3 filas)",
            "   cpv_codigo · cpv_etiquetas · anuncios · lotes",
            "   45000000 · Trabajos de construcción · 2 · 2",
            "   50700000 · Servicios de reparación y mantenimiento de equipos de edificios · 1 · 1",
            "   71000000 · Servicios de ingeniería · 1 · 1",
            "   un anuncio con varios códigos cuenta en cada código; estas filas no se suman",
            "   adjudicaciones con marca PYME: 3/4 = 75.000%  [sus contratos vigentes]",
            "   sin marca: el anuncio no dice si el adjudicatario es PYME; el BOE no publica"
            " un «no»",
            "   marca PYME por adjudicación (4 filas)",
            "   documento_id · lote · marca_pyme",
            "   BOE-B-2025-9303 · 2 · sin marca",
            "   BOE-B-2025-9301 · - · sí",
            "   BOE-B-2025-9307 · - · sí",
            "   BOE-B-2025-9304 · 1 · sí",
        ]
        # A comparte 9304/1 con B: lo nuevo va tras la nota de los compartidos.
        assert salida[salida.index("   qué se compró, por código CPV del anuncio (3 filas)")
                      - 1] == (
            "   importe_lote es el del lote entero, no suyo; no se suma a importe_propio")
        assert "AVISO: concesiones y contratos son dos libros y aquí no se suman nunca." in salida
        aviso = salida.index(
            "AVISO: concesiones y contratos son dos libros y aquí no se suman nunca.")
        # 4 de las 11 filas vigentes de la siembra, 36,364 %.
        assert salida[aviso - 2:aviso] == [
            "contratos/adjudicatario sin marca PYME: 4/11 = 36.364%  [contratos vigentes]",
            "contratos/lote sin CPV legible: 1/8 = 12.500%  [lotes vigentes]",
        ]

    def test_ficha_de_c_toda_marcada(self, sembrada_cpv, monkeypatch, capsys):
        codigo, salida, _ = _ejecutar(monkeypatch, capsys, sembrada_cpv, CE)
        assert codigo == 0
        assert _nuevas_de_contratos(salida) == [
            "   qué se compró, por código CPV del anuncio (2 filas)",
            "   cpv_codigo · cpv_etiquetas · anuncios · lotes",
            "   45000000 · Trabajos de construcción · 1 · 1",
            "   50700000 · Servicios de reparación y mantenimiento de equipos de edificios · 1 · 1",
            "   un anuncio con varios códigos cuenta en cada código; estas filas no se suman",
            "   adjudicaciones con marca PYME: 2/2 = 100.000%  [sus contratos vigentes]",
        ]

    def test_ficha_de_b_sin_marca(self, sembrada_cpv, monkeypatch, capsys):
        codigo, salida, _ = _ejecutar(monkeypatch, capsys, sembrada_cpv, BETA)
        assert codigo == 0
        assert _nuevas_de_contratos(salida) == [
            "   qué se compró, por código CPV del anuncio (2 filas)",
            "   cpv_codigo · cpv_etiquetas · anuncios · lotes",
            "   71000000 · Servicios de arquitectura, construcción, ingeniería e inspección"
            " | Servicios de ingeniería · 2 · 2",
            "   45000000 · Trabajos de construcción · 1 · 1",
            "   un anuncio con varios códigos cuenta en cada código; estas filas no se suman",
            "   adjudicaciones con marca PYME: 0/2 = 0.000%  [sus contratos vigentes]",
            "   sin marca: el anuncio no dice si el adjudicatario es PYME; el BOE no publica"
            " un «no»",
        ]
        assert not any(l.startswith("   marca PYME por adjudicación") for l in salida)


class TestLasLineasEnLaWeb:
    """RV-6 (DR-2): la página pinta las líneas del comando, pero no puede dar
    órdenes de terminal como siguiente paso; con `en_la_web` las dos líneas
    que las daban nombran lo que hay en la página."""

    CANDIDATAS = db_ficha.Candidatas(
        filas=(("nif:B12345674", "FUNDACION ALCORNOQUE", 1, 1, None, None),),
        total=1)

    def test_la_linea_sin_ficha_no_da_una_orden_de_terminal(self):
        linea = comando.linea_sin_ficha("alcornoque", 2, en_la_web=True)
        assert "python -m" not in linea
        assert linea == (
            "además casan 2 adjudicaciones del BOE con NIF enmascarado o ausente;"
            " sin ficha (la búsqueda de la página los lista con el mismo texto)"
        )

    def test_las_candidatas_no_dan_una_orden_de_terminal(self):
        salida = comando.lineas_candidatas("alcornoque", self.CANDIDATAS, en_la_web=True)
        assert salida[-1] == "repite con el NIF: cada clave de la lista enlaza a su ficha"
        assert not any("python -m" in linea for linea in salida)

    def test_lineas_salida_pasa_en_la_web_a_las_dos(self):
        lineas, codigo = comando.lineas_salida(
            "alcornoque", db_ficha.Ninguna(sin_ficha=1), None, en_la_web=True)
        assert codigo == 1
        assert not any("python -m" in linea for linea in lineas)
        lineas, codigo = comando.lineas_salida(
            "alcornoque", self.CANDIDATAS, None, en_la_web=True)
        assert codigo == 1
        assert not any("python -m" in linea for linea in lineas)

    def test_cada_tabla_tapa_sus_valores_antes_de_cortarlos(self):
        """El mismo texto largo en cada columna de las siete tablas, con lo que hay
        que tapar a caballo del corte."""
        largo = "A" * 91 + " SECRETO123 Y MÁS TEXTO"
        f = _ficha_sintetica(por_cpv=((largo, largo, 1, 1),), con_marca_pyme=1,
                             marca_por_adjudicacion=((largo, largo, True),))
        assert isinstance(f.contratos, db_ficha.BloqueContratos)
        f = replace(
            f,
            concesiones=replace(f.concesiones, n=1,
                                por_convocante=((largo, largo, largo, 1, Decimal(1)),),
                                por_convocatoria=((1, largo, 1, Decimal(1)),)),
            contratos=replace(f.contratos,
                              por_organo=((largo, largo, 1, Decimal(1)),),
                              por_anuncio=((largo, largo, Decimal(1)),),
                              compartidos=((largo, largo, 2, Decimal(1)),)))
        salida = "\n".join(comando.lineas_ficha(
            f, tapar=lambda texto: texto.replace("SECRETO123", "**********")))
        assert "SECRE" not in salida
        assert salida.count("A" * 91 + " *******…") == 14
        assert "\n".join(comando.lineas_ficha(f)).count("A" * 91 + " SECRETO…") == 14

    def test_sin_el_parametro_el_comando_imprime_lo_de_siempre(self):
        assert 'python -m boe_agent.comandos.buscar "alcornoque"' in comando.linea_sin_ficha(
            "alcornoque", 1)
        assert comando.lineas_candidatas("alcornoque", self.CANDIDATAS)[-1] == (
            "repite con el NIF: python -m boe_agent.comandos.ficha <NIF>"
        )
