"""El punto de entrada de sólo lectura de P7: `python -m boe_agent.comandos.metricas`.

Criterio P7-C5 del diseño
(`docs/superpowers/specs/2026-09-23-unidad-p7-metricas-design.md` §2.1, §3).
`TestElInforme` fija la forma: catorce cabeceras en orden, un bloque de
compañeras tras CADA métrica, las cuotas como pares, el aviso entre la
cabecera de la composición y sus filas, y las dos ausencias nombradas;
y la horquilla de la ruta con su error medido antes de sus compañeras.
`TestSoloLee` fija la disciplina de sólo lectura.

El periodo (A8, diseño `2026-10-16-unidad-a8-periodo-design.md` DA8-1, DA8-4,
DA8-5): `TestLosArgumentos` y `TestUnUsoMalSaleConDos` sin base;
`TestElBloqueDelPeriodo` sobre filas escritas a mano; `TestUnaSolaTransaccion` y
`TestElPeriodoSobreDosMeses` sobre la base. Las tres de A5 (`0035`, diseño
`2026-10-17-unidad-a5-metricas-contratos-design.md`): `TestLasMetricasDeA5` y
`TestSinLaMigracionDeA5`. Las dos de A2b y A3b (`0039`, diseño
`2026-10-19-unidad-a2b-a3b-paginas-design.md` DAb-3, DAb-5), sobre la siembra de
`tests/db/test_cpv_pyme_paginas.py`: `TestLosBloquesDelCpvYLasPyme` y
`TestSinLaMigracionDeA2b`.

La población es la de `tests/db/test_metricas.py` (un convocante con
{60, 30, 10}, dos de ellos sin NIF), más un contrato con órgano y una
entidad para el NIF que aparece en los dos libros, sembrada con los
ayudantes de `tests/db/test_vistas.py`. Toda siembra se confirma antes de
`_main`: `leer` deshace la transacción tras cada lectura.
"""

import re
import shutil
from datetime import date
from itertools import takewhile
from decimal import Decimal
from pathlib import Path

import pytest
from psycopg import sql

from boe_agent.comandos import metricas
from boe_agent.db import migraciones
from boe_agent.db.cifras_guardadas import VISTAS_GUARDADAS
from boe_agent.db.convocantes import proyectar_convocantes
from boe_agent.db.entidades import Cuota
from boe_agent.db.ficha import CONSULTA_PERIODO
from boe_agent.dominio.compromisos import ETIQUETA_COMPROMISOS
from boe_agent.db.migraciones import DIRECTORIO_POR_DEFECTO, aplicar
from boe_agent.db.organos import proyectar_organos
from boe_agent.db.rutas import clasificar_rutas
from tests.apoyo.cifras_guardadas import quitar, recalcular
from tests.apoyo.escaner_red import nombres_de_red_importados
# `sembrada` es una fixture: importarla la registra en este módulo, con otro
# nombre porque este módulo ya tiene la suya.
from tests.db.test_cpv_pyme_paginas import sembrada as sembrada_cpv  # noqa: F401 -- una fixture, registrada al importarla
from tests.db.test_metricas import _g
from tests.db.test_periodo import _anunciar
from tests.db.test_vistas import (
    _sembrar_concesiones,
    _sembrar_contratos,
    _sembrar_entidad,
    _sembrar_observacion_boe,
    _sembrar_ventana_barrida,
)

pytestmark = pytest.mark.db

#: El orden y los libros del diseño §2, escritos aquí y no leídos del módulo.
ESPERADO = (
    ("v_metrica_concentracion_convocante", ("concesiones",)),
    ("v_metrica_dependencia_beneficiario", ("concesiones",)),
    ("v_metrica_pares_repetidos", ("concesiones",)),
    ("v_metrica_composicion", ("concesiones", "contratos")),
    ("v_metrica_fin_de_mes", ("concesiones",)),
    ("v_metrica_concentracion_organo", ("contratos",)),
    ("v_metrica_concentracion_organo_top3", ("contratos",)),
    ("v_metrica_dependencia_adjudicatario", ("contratos",)),
    ("v_metrica_pares_organo_adjudicatario", ("contratos",)),
    ("v_metrica_solapamiento", ("contratos",)),
    ("v_metrica_procedimiento", ("contratos",)),
    # A2b y A3b (`0039`, DAb-3): tras la mezcla de procedimientos.
    ("v_metrica_cpv", ("contratos",)),
    ("v_metrica_pyme", ("contratos",)),
    ("v_metrica_ruta", ("concesiones",)),
)


#: El tope del coordinador, escrito aquí y no leído de `metricas.MAXIMO_FILAS`.
MAXIMO_FILAS_ESPERADO = 20


class ConexionQueNoSeCierra:
    """`_main` cierra la conexión que abre; el test sigue leyendo."""

    def __init__(self, conn):
        self._conn = conn

    def __getattr__(self, nombre):
        return getattr(self._conn, nombre)

    def close(self):
        pass


def _uno(conn, consulta: str, parametros=()):
    """La primera fila de `consulta`, y la transacción deshecha: `leer_metricas`
    exige una conexión sin transacción abierta (`leer_varias`), y una lectura
    del test antes de `_main` no puede dejarle una. Toda siembra se confirma
    antes."""
    try:
        with conn.cursor() as cur:
            cur.execute(consulta, parametros)
            return cur.fetchone()
    finally:
        conn.rollback()


def _ejecutar(capsys, argumentos: list[str] | None = None) -> list[str]:
    """`_main` con `argumentos` (ninguno: todo lo cargado), nunca con el
    `sys.argv` de pytest."""
    metricas._main(argumentos or [])
    return capsys.readouterr().out.splitlines()


def _bloques(lineas: list[str]) -> list[list[str]]:
    """Cada bloque de métrica empieza en una línea `## v_metrica_`; el último
    acaba donde empiezan las líneas `no computable:`. El bloque `## periodo`
    que va antes (A8) no es de ninguna métrica y no entra."""
    bloques = []
    for linea in lineas:
        if linea.startswith("## periodo"):
            continue
        if linea.startswith("## "):
            bloques.append([linea])
        elif linea.startswith("no computable:"):
            break
        elif bloques:
            bloques[-1].append(linea)
    return bloques


def _companeras(bloque: list[str], libro: str) -> list[str]:
    inicio = bloque.index(f"compañeras [{libro}]:")
    fin = inicio + 1
    while fin < len(bloque) and bloque[fin].startswith("   ") and not bloque[fin].startswith("compañeras"):
        fin += 1
    return bloque[inicio + 1:fin]


@pytest.fixture
def conn(conexion_migrada, monkeypatch):
    monkeypatch.setattr(metricas, "conectar", lambda: ConexionQueNoSeCierra(conexion_migrada))
    return conexion_migrada


@pytest.fixture
def sembrada(conn):
    _sembrar_concesiones(
        conn,
        [
            _g(0, nif_beneficiario="A08435356", id_persona=1001,
               importe=Decimal("60"), ayuda_equivalente=Decimal("60")),
            _g(1, nif_beneficiario=None, id_persona=2002,
               importe=Decimal("30"), ayuda_equivalente=Decimal("30")),
            _g(2, nif_beneficiario=None, id_persona=3003,
               importe=Decimal("10"), ayuda_equivalente=Decimal("10")),
        ],
    )
    _sembrar_contratos(conn, [{"nif_adjudicatario": "A08435356"}])
    _sembrar_entidad(conn, "A08435356", "EMPRESA DE PRUEBA", "empresa")
    proyectar_convocantes(conn)
    proyectar_organos(conn)
    clasificar_rutas(conn)
    conn.commit()
    return conn


class TestElInforme:
    def test_las_cabeceras_en_orden_con_su_libro(self, sembrada, capsys):
        lineas = _ejecutar(capsys)
        cabeceras = [l.rsplit(" (", 1)[0] for l in lineas if l.startswith("## ")]
        # A8: el bloque del periodo va antes de la primera métrica.
        assert cabeceras == ["## periodo: todo lo cargado, sin filtro de meses"] + [
            f"## {v} [{', '.join(ls)}]" for v, ls in ESPERADO
        ]

    def test_tras_cada_metrica_sus_companeras_y_despues_de_las_filas(self, sembrada, capsys):
        bloques = _bloques(_ejecutar(capsys))
        assert len(bloques) == len(ESPERADO)
        for bloque, (vista, libros) in zip(bloques, ESPERADO):
            assert bloque[0].startswith(f"## {vista} ")
            primera = min(bloque.index(f"compañeras [{l}]:") for l in libros)
            filas = [i for i, l in enumerate(bloque[:primera]) if l.startswith("   ")]
            # Hay filas de la métrica, y todas van antes de las compañeras.
            assert filas, bloque
            assert all(l.startswith("   ") or l.startswith("compañeras")
                       for l in bloque[primera:]), bloque
            for libro in libros:
                companeras = _companeras(bloque, libro)
                assert companeras, (vista, libro)
                if libro == "concesiones":
                    assert any(c.startswith("   no atribuidos: ") for c in companeras)
                else:
                    assert any(c.startswith("   adjudicatario sin clave: ") for c in companeras)

    def test_las_companeras_en_la_forma_de_cobertura(self, sembrada, capsys):
        bloques = _bloques(_ejecutar(capsys))
        num, den, pob = _uno(
            sembrada,
            "SELECT numerador, denominador, poblacion FROM v_cobertura"
            " WHERE libro = 'concesiones' AND figura = 'no atribuidos' AND ventana IS NULL",
        )
        cuota = Cuota(num, den, pob)
        assert f"   no atribuidos: {num}/{den} = {cuota.porcentaje:.3f}%  [{pob}]" in (
            _companeras(bloques[0], "concesiones")
        )

    def test_la_concentracion_del_convocante_sale_como_pares(self, sembrada, capsys):
        lineas = _ejecutar(capsys)
        convocante, euros, top1, top3, hhi = _uno(
            sembrada,
            "SELECT convocante_id, euros, euros_top1, euros_top3, hhi"
            " FROM v_metrica_concentracion_convocante",
        )
        p1 = Cuota(top1, euros, "").porcentaje
        p3 = Cuota(top3, euros, "").porcentaje
        assert f"top1 = {top1}/{euros} = {p1:.3f}%" == "top1 = 60/100 = 60.000%"
        assert (
            f"   {convocante} · 3 · 3 · {euros} · top1 = {top1}/{euros} = {p1:.3f}%"
            f" · top3 = {top3}/{euros} = {p3:.3f}% · {hhi}"
        ) in lineas
        assert str(hhi) == "4600.00"

    def test_el_aviso_entre_la_cabecera_y_las_filas_de_la_composicion(self, sembrada, capsys):
        lineas = _ejecutar(capsys)
        cabecera = next(i for i, l in enumerate(lineas)
                        if l.startswith("## v_metrica_composicion [concesiones, contratos] ("))
        aviso = metricas.AVISO_PRIORIDADES.splitlines()
        assert 1 <= len(aviso) <= 4
        assert "sanidad" in metricas.AVISO_PRIORIDADES.lower()
        assert "defensa" in metricas.AVISO_PRIORIDADES.lower()
        assert lineas[cabecera + 1:cabecera + 1 + len(aviso)] == aviso
        primera_fila = next(
            i for i in range(cabecera + 1, len(lineas)) if lineas[i].startswith("   tipo_entidad")
            or lineas[i].startswith("   nivel1")
        )
        assert primera_fila > cabecera + len(aviso)

    def test_las_ausencias_nombradas_y_la_ruta_ya_no(self, sembrada, capsys):
        # S6b quitó "mezcla de procedimientos" (ahora es una vista); P5b quita
        # "ruta de concesión" (ahora es `v_metrica_ruta`).
        lineas = _ejecutar(capsys)
        ausencias = [l for l in lineas if l.startswith("no computable: ")]
        assert [a.split(" — ")[0] for a in ausencias] == [
            "no computable: finalidad",
            "no computable: lotes desiertos",
        ]
        assert all(len(a.split(" — ")[1]) > 10 for a in ausencias)
        assert not any("ruta de concesión" in a for a in ausencias)
        assert not any("procedimiento" in l for l in ausencias)

    def test_la_ultima_linea_es_la_etiqueta_de_los_compromisos(self, sembrada, capsys):
        # A9: el comando la imprime una vez, al final, tras las ausencias;
        # `lineas_informe` (lo que pinta la web) no la lleva: la página la
        # tiene de `base.html`, y con las dos saldría dos veces.
        lineas = _ejecutar(capsys)
        assert lineas[-1] == ETIQUETA_COMPROMISOS
        assert lineas.count(ETIQUETA_COMPROMISOS) == 1
        assert lineas[-2].startswith("no computable: ")

    def test_la_horquilla_con_su_error_y_despues_sus_companeras(self, sembrada, capsys):
        bloques = _bloques(_ejecutar(capsys))
        bloque = next(b for b in bloques if b[0].startswith("## v_metrica_ruta "))
        (euros,) = _uno(sembrada, "SELECT euros FROM v_metrica_ruta")
        assert bloque[0] == "## v_metrica_ruta [concesiones] (1 filas)"
        assert f"   ESTADO: 1 convocatorias · {euros} €" in bloque
        assert f"      concurrencia_competitiva: 1/1 convocatorias · {euros}/{euros} €" in bloque
        assert bloque[1].startswith(
            "   ruta de concesión según el título (regex-v1), por nivel1, sobre las convocatorias"
            " con ruta clasificada (las que no la tienen, en las compañeras): "
        )
        error = next(i for i, l in enumerate(bloque) if l.startswith("   error medido de regex-v1"))
        assert error < bloque.index("compañeras [concesiones]:")
        # Quién etiquetó, leído por `_main` de las filas de prueba empaquetadas.
        assert "etiquetadas por claude-opus-5-5, un modelo, sin revisar por una persona;" in (
            bloque[error]
        )
        assert (
            "   convocatoria sin ruta clasificada: 0/1 = 0.000%"
            "  [convocatorias con concesiones vigentes]"
        ) in _companeras(bloque, "concesiones")

    def test_una_base_vacia_imprime_cabeceras_sin_filas_y_companeras(self, conn, capsys):
        bloques = _bloques(_ejecutar(capsys))
        assert [b[0] for b in bloques] == [
            f"## {v} [{', '.join(ls)}] (0 filas)" for v, ls in ESPERADO
        ]
        for bloque, (_vista, libros) in zip(bloques, ESPERADO):
            assert "(sin filas)" in bloque
            for libro in libros:
                companeras = _companeras(bloque, libro)
                assert companeras
                assert all("0/0 = sin denominador" in c for c in companeras
                           if "no atribuidos" in c)

    def test_la_mezcla_de_procedimientos_sale_con_sus_filas_y_su_companera(
        self, conn, capsys
    ):
        # S6b. Una fila por código y la nula como `-`; y entre las compañeras
        # de `contratos`, la de la fila nula, como par.
        _sembrar_contratos(
            conn,
            [
                {"procedimiento_codigo": "3", "procedimiento_raw": "Negociado sin publicidad",
                 "tipo_contrato_codigo": None, "tipo_contrato_raw": None},
                {"procedimiento_codigo": None, "procedimiento_raw": None,
                 "tipo_contrato_codigo": None, "tipo_contrato_raw": None},
            ],
        )
        conn.commit()
        bloque = next(
            b for b in _bloques(_ejecutar(capsys))
            if b[0].startswith("## v_metrica_procedimiento ")
        )
        assert bloque[0] == "## v_metrica_procedimiento [contratos] (2 filas)"
        assert "   3 · Negociado sin publicidad · 1 · 1 · 1000.00 · 0" in bloque
        assert "   - · - · 1 · 1 · 1000.00 · 0" in bloque
        assert (
            "   lote sin procedimiento: 1/2 = 50.000%  "
            "[lotes vigentes]"
        ) in _companeras(bloque, "contratos")


class TestCuotaSinNumerador:
    """P7 (medido 2026-09-25, base de desarrollo): `v_metrica_concentracion_organo`
    da `euros_top1` NULL cuando el único adjudicatario de un órgano llega
    enmascarado -- `max(euros) FILTER (WHERE NOT sin_clave)` sin ninguna
    fila que pase el filtro (S2830149G: un contrato, `euros_sin_clave =
    euros = 76047.78`, `adjudicatarios = 0`). `Cuota.porcentaje` hace
    `float(numerador)` sin comprobar `None` antes: con un numerador `None`
    y denominador no vacío lanzaba `TypeError`, no "sin denominador". No
    toca la base: `_cuota` y `_fila` son funciones puras, sin fixture `conn`."""

    def test_la_fila_del_organo_enmascarado_no_lanza(self):
        fila = (
            "contratos", "S2830149G", 1, 0, Decimal("76047.78"),
            Decimal("76047.78"), None, None, Decimal("0"),
        )
        assert metricas._fila("v_metrica_concentracion_organo", fila) == (
            "   S2830149G · 1 · 0 · 76047.78 · 76047.78 ·"
            " top1 = -/76047.78 = sin clave · - · 0"
        )


class TestLosLotesCompartidos:
    """S9c (DS9c-2, diseño §2.2). `euros_compartidos`, columna que `0029`
    añade al final de `v_metrica_concentracion_organo` y de
    `v_metrica_solapamiento`, sale impresa en las dos.

    Cifras distintivas: un lote de 9000.00 con dos adjudicatarios con clave
    y otro de 500.00 de uno solo; 9500.00 es el total del órgano."""

    @staticmethod
    def _bloque(lineas, vista):
        return next(b for b in _bloques(lineas) if b[0].startswith(f"## {vista} "))

    def test_las_dos_vistas_imprimen_euros_compartidos(self, conn, capsys):
        _sembrar_contratos(
            conn,
            [
                {"documento_id": "BOE-B-2025-80001", "lote": "1",
                 "nif_adjudicatario": "A08435356", "adjudicatario_raw": "EMPRESA A",
                 "importe_adjudicacion": Decimal("9000.00"), "fila_hash": f"{80_001:064x}"},
                {"documento_id": "BOE-B-2025-80001", "lote": "1",
                 "nif_adjudicatario": "B12345674", "adjudicatario_raw": "EMPRESA B",
                 "importe_adjudicacion": Decimal("9000.00"), "fila_hash": f"{80_002:064x}"},
                {"documento_id": "BOE-B-2025-80002", "lote": None,
                 "nif_adjudicatario": "A08435356", "adjudicatario_raw": "EMPRESA A",
                 "importe_adjudicacion": Decimal("500.00"), "fila_hash": f"{80_003:064x}"},
            ],
        )
        # Desde `0046` (ALM-2) un NIF sale en el solapamiento sólo con una
        # concesión vigente: una para cada uno.
        _sembrar_concesiones(conn, [
            _g(0, nif_beneficiario="A08435356", importe=Decimal("40"),
               ayuda_equivalente=Decimal("40")),
            _g(1, nif_beneficiario="B12345674", importe=Decimal("7"),
               ayuda_equivalente=Decimal("7")),
        ])
        conn.commit()

        lineas = _ejecutar(capsys)

        organo = self._bloque(lineas, "v_metrica_concentracion_organo")
        assert organo[1].endswith(" · hhi · euros_compartidos")
        assert (
            "   Q2826000H · 3 · 2 · 9500.00 · 0 · top1 = 500.00/9500.00 = 5.263%"
            " · 10000.00 · 9000.00"
        ) in organo
        solapamiento = self._bloque(lineas, "v_metrica_solapamiento")
        assert solapamiento[1].endswith(" · euros_concesiones · euros_compartidos")
        assert "   A08435356 · 2 · 500.00 · 1 · 40 · 9000.00" in solapamiento
        assert "   B12345674 · 1 · 0 · 1 · 7 · 9000.00" in solapamiento

    def test_un_organo_cuyos_adjudicatarios_con_clave_solo_tienen_lotes_compartidos(
        self, conn, capsys
    ):
        # Deuda de la revisión de la tarea 3. Un adjudicatario con clave cuyos
        # lotes son todos compartidos tiene dinero propio 0: el órgano da
        # `euros_top1 = 0` y `hhi = NULL` (no hay dinero propio que repartir).
        # `metricas` lo imprime como el par `0/7000.00` y `-`, sin lanzar, y
        # `euros_compartidos` dice a quién pertenece el dinero: 7000.00 de
        # 7000.00, el de un lote que ningún adjudicatario reparte. Es cierto
        # y no se parece a "ningún adjudicatario con clave" (`-/n = sin
        # clave`): hay dos, y no tienen dinero propio.
        _sembrar_contratos(
            conn,
            [
                {"documento_id": "BOE-B-2025-80010", "lote": "1",
                 "nif_adjudicatario": "A08435356", "adjudicatario_raw": "EMPRESA A",
                 "importe_adjudicacion": Decimal("7000.00"), "fila_hash": f"{80_010:064x}"},
                {"documento_id": "BOE-B-2025-80010", "lote": "1",
                 "nif_adjudicatario": "B12345674", "adjudicatario_raw": "EMPRESA B",
                 "importe_adjudicacion": Decimal("7000.00"), "fila_hash": f"{80_011:064x}"},
            ],
        )
        conn.commit()
        assert _uno(
            conn, "SELECT euros_top1, hhi FROM v_metrica_concentracion_organo"
        ) == (Decimal("0"), None)

        organo = self._bloque(_ejecutar(capsys), "v_metrica_concentracion_organo")

        assert organo[0] == "## v_metrica_concentracion_organo [contratos] (1 filas)"
        assert (
            "   Q2826000H · 2 · 2 · 7000.00 · 0 · top1 = 0/7000.00 = 0.000% · - · 7000.00"
        ) in organo


class TestLasMetricasDeA5:
    """A5 (`0035`, diseño DA5-5): los tres bloques justo detrás de
    `v_metrica_concentracion_organo`, cada uno con sus compañeras de contratos,
    y las cuotas como pares `n/d = %`.

    La siembra: un lote de 9.000,00 compartido por A y B (`BOE-B-2025-80001`)
    y uno de 500,00 sólo de A (`BOE-B-2025-80002`), ninguno con anuncio en L0.
    El órgano: 9.500,00 de lotes; A tiene 500,00 de dinero propio y B, 0; top-3
    = 500,00 + 0 = 500,00, el 5,263 %. A: 2 contratos, 1 órgano, principal
    500,00 de 500,00, compartido 9.000,00. B sólo tiene el lote compartido:
    principal 0 de 0, que es `sin denominador` y no un 0 %, y ningún órgano
    principal (`-`). Los pares: sin ningún día en L0, sus meses son nulos
    (`-`), nunca 0."""

    @pytest.fixture
    def con_un_lote_compartido(self, conn):
        _sembrar_contratos(
            conn,
            [
                {"documento_id": "BOE-B-2025-80001", "lote": "1",
                 "nif_adjudicatario": "A08435356", "adjudicatario_raw": "EMPRESA A",
                 "importe_adjudicacion": Decimal("9000.00"), "fila_hash": f"{80_001:064x}"},
                {"documento_id": "BOE-B-2025-80001", "lote": "1",
                 "nif_adjudicatario": "B12345674", "adjudicatario_raw": "EMPRESA B",
                 "importe_adjudicacion": Decimal("9000.00"), "fila_hash": f"{80_002:064x}"},
                {"documento_id": "BOE-B-2025-80002", "lote": None,
                 "nif_adjudicatario": "A08435356", "adjudicatario_raw": "EMPRESA A",
                 "importe_adjudicacion": Decimal("500.00"), "fila_hash": f"{80_003:064x}"},
            ],
        )
        conn.commit()
        return conn

    def test_los_tres_bloques_detras_del_organo(self, con_un_lote_compartido, capsys):
        cabeceras = [l.split(" [")[0] for l in _ejecutar(capsys) if l.startswith("## v_")]
        organo = cabeceras.index("## v_metrica_concentracion_organo")
        assert cabeceras[organo + 1:organo + 4] == [f"## {v}" for v in VISTAS_DE_A5]

    def test_el_top3_sale_como_par(self, con_un_lote_compartido, capsys):
        bloque = _bloque(_ejecutar(capsys), "v_metrica_concentracion_organo_top3")
        assert bloque[:3] == [
            "## v_metrica_concentracion_organo_top3 [contratos] (1 filas)",
            "   nif_organo · adjudicatarios · euros · top3 = euros_top3/euros",
            "   Q2826000H · 2 · 9500.00 · top3 = 500.00/9500.00 = 5.263%",
        ]
        assert bloque[3] == "compañeras [contratos]:"
        assert any(c.startswith("   adjudicatario sin clave: ")
                   for c in _companeras(bloque, "contratos"))

    def test_la_dependencia_sale_como_par_y_el_solo_compartido_sin_denominador(
        self, con_un_lote_compartido, capsys
    ):
        bloque = _bloque(_ejecutar(capsys), "v_metrica_dependencia_adjudicatario")
        assert bloque[:4] == [
            "## v_metrica_dependencia_adjudicatario [contratos] (2 filas)",
            "   nif · contratos · organos · euros · principal = euros_organo_principal/euros"
            " · organo_principal · euros_compartidos",
            "   A08435356 · 2 · 1 · 500.00 · principal = 500.00/500.00 = 100.000%"
            " · Q2826000H · 9000.00",
            "   B12345674 · 1 · 1 · 0 · principal = 0/0 = sin denominador · - · 9000.00",
        ]
        assert bloque[4] == "compañeras [contratos]:"

    def test_los_pares_salen_con_sus_cuentas(self, con_un_lote_compartido, capsys):
        bloque = _bloque(_ejecutar(capsys), "v_metrica_pares_organo_adjudicatario")
        assert bloque[:4] == [
            "## v_metrica_pares_organo_adjudicatario [contratos] (2 filas)",
            "   nif_organo · nif · contratos · anuncios · meses_distintos · euros"
            " · euros_compartidos",
            "   Q2826000H · A08435356 · 2 · 2 · - · 500.00 · 9000.00",
            "   Q2826000H · B12345674 · 1 · 1 · - · 0 · 9000.00",
        ]
        assert bloque[4] == "compañeras [contratos]:"


class TestElTope:
    """Como mucho `MAXIMO_FILAS_ESPERADO` filas por vista, con la cuenta
    verdadera en la cabecera: veinte filas impresas no se leen como veinte."""

    def test_veinticinco_beneficiarios_veinte_filas_y_la_cuenta_verdadera(self, conn, capsys):
        _sembrar_concesiones(
            conn,
            [_g(i, nif_beneficiario=None, id_persona=6000 + i,
                importe=Decimal(i + 1), ayuda_equivalente=Decimal(i + 1))
             for i in range(25)],
        )
        proyectar_convocantes(conn)
        conn.commit()
        (cuantas,) = _uno(conn, "SELECT count(*) FROM v_metrica_dependencia_beneficiario")
        assert cuantas == 25

        bloques = _bloques(_ejecutar(capsys))

        dependencia = bloques[1]
        assert dependencia[0] == (
            "## v_metrica_dependencia_beneficiario [concesiones] (25 filas)"
        )
        fin = dependencia.index("compañeras [concesiones]:")
        filas = dependencia[2:fin]  # tras la cabecera y la línea de columnas
        assert filas[-1] == "   … y 5 filas más"
        assert len(filas[:-1]) == MAXIMO_FILAS_ESPERADO
        # Una vista con una sola fila no lleva la línea del resto.
        assert bloques[0][0].endswith("(1 filas)")
        assert not any(l.startswith("   … y ") for l in bloques[0])

    def test_las_veinte_impresas_son_las_de_mas_dinero(self, conn, capsys):
        # B13 (diseño `2026-10-16-arreglos-baratos-design.md`): con el orden
        # por clave salían los `idp:` más bajos (1..20 €), no los mayores.
        # Dos beneficiarios empatan en 25 €: la clave decide cuál va primero.
        _sembrar_concesiones(
            conn,
            [_g(i, nif_beneficiario=None, id_persona=6000 + i,
                importe=Decimal(min(i + 1, 25)), ayuda_equivalente=Decimal(min(i + 1, 25)))
             for i in range(26)],
        )
        proyectar_convocantes(conn)
        conn.commit()

        dependencia = _bloques(_ejecutar(capsys))[1]

        fin = dependencia.index("compañeras [concesiones]:")
        filas = dependencia[2:fin - 1]
        assert dependencia[fin - 1] == "   … y 6 filas más"
        claves_y_euros = [(f.split(" · ")[0].strip(), f.split(" · ")[3]) for f in filas]
        assert claves_y_euros == (
            [("idp:6024", "25"), ("idp:6025", "25")]
            + [(f"idp:{6000 + i}", f"{i + 1}") for i in range(23, 5, -1)]
        )


#: El orden por dinero de cada vista (B13), escrito aquí y no leído de
#: `metricas.COLUMNAS`: la columna de dinero de mayor a menor y la clave
#: actual para desempatar. La composición, por libro y eje, y dentro de cada
#: eje por dinero; el solapamiento, por los dos libros uno tras otro, nunca
#: sumados. `fin_de_mes` (una serie) y `ruta` (un orden fijo) no cambian y no
#: están aquí.
ORDEN_POR_DINERO = {
    "v_metrica_concentracion_convocante": lambda f: (-f["euros"], f["convocante_id"]),
    "v_metrica_dependencia_beneficiario": lambda f: (-f["euros"], f["clave"]),
    "v_metrica_pares_repetidos": lambda f: (-f["euros"], f["convocante_id"], f["clave"]),
    "v_metrica_composicion": lambda f: (f["libro"], f["eje"], -f["euros"], f["valor"]),
    "v_metrica_concentracion_organo": lambda f: (-f["euros"], f["nif_organo"]),
    "v_metrica_concentracion_organo_top3": lambda f: (-f["euros"], f["nif_organo"]),
    "v_metrica_dependencia_adjudicatario": lambda f: (-f["euros"], f["nif"]),
    "v_metrica_pares_organo_adjudicatario": lambda f: (-f["euros"], f["nif_organo"], f["nif"]),
    "v_metrica_solapamiento": lambda f: (
        -f["euros_contratos"], -f["euros_concesiones"], f["nif"]),
    "v_metrica_procedimiento": lambda f: (-f["euros"], f["procedimiento_codigo"]),
}

#: El orden de antes (por la clave), para comprobar que la siembra lo
#: distingue del de ahora: si los dos coincidieran, la prueba no vería nada.
ORDEN_POR_CLAVE = {
    "v_metrica_concentracion_convocante": lambda f: (f["convocante_id"],),
    "v_metrica_dependencia_beneficiario": lambda f: (f["clave"],),
    "v_metrica_pares_repetidos": lambda f: (f["convocante_id"], f["clave"]),
    "v_metrica_composicion": lambda f: (f["libro"], f["eje"], f["valor"]),
    "v_metrica_concentracion_organo": lambda f: (f["nif_organo"],),
    "v_metrica_concentracion_organo_top3": lambda f: (f["nif_organo"],),
    "v_metrica_dependencia_adjudicatario": lambda f: (f["nif"],),
    "v_metrica_pares_organo_adjudicatario": lambda f: (f["nif_organo"], f["nif"]),
    "v_metrica_solapamiento": lambda f: (f["nif"],),
    "v_metrica_procedimiento": lambda f: (f["procedimiento_codigo"],),
}

#: Lo que desempata cada vista tras el dinero: dos filas que lo comparten
#: tienen que existir, o el desempate no se ve.
EMPATE = {
    "v_metrica_concentracion_convocante": lambda f: f["euros"],
    "v_metrica_dependencia_beneficiario": lambda f: f["euros"],
    "v_metrica_pares_repetidos": lambda f: f["euros"],
    "v_metrica_composicion": lambda f: (f["libro"], f["eje"], f["euros"]),
    "v_metrica_concentracion_organo": lambda f: f["euros"],
    "v_metrica_concentracion_organo_top3": lambda f: f["euros"],
    "v_metrica_dependencia_adjudicatario": lambda f: f["euros"],
    "v_metrica_pares_organo_adjudicatario": lambda f: f["euros"],
    "v_metrica_solapamiento": lambda f: f["euros_contratos"],
    "v_metrica_procedimiento": lambda f: f["euros"],
}


class TestElOrdenPorDinero:
    """B13: cada vista sale de mayor a menor dinero, con la clave de antes
    como desempate, para que el tope de `MAXIMO_FILAS` corte por las cifras
    grandes y dos corridas coincidan. La población: cinco convocantes y cinco
    beneficiarios con dinero en orden distinto al de sus claves y con
    empates; cinco lotes en tres órganos, cuatro adjudicatarios y cuatro
    procedimientos, también con empates. Los cuatro adjudicatarios tienen
    concesión (desde `0046`, ALM-2, el solapamiento la exige), y dos empatan
    en contratos, para que el solapamiento desempate por el segundo libro."""

    @pytest.fixture
    def poblada(self, conn):
        concesiones = [
            # (nivel1, nivel3, beneficiario, euros)
            ("LOCAL", "DG A", {"nif_beneficiario": "A08435356", "id_persona": 7001}, "100"),
            ("ESTADO", "DG B", {"nif_beneficiario": "B12345674", "id_persona": 7002}, "300"),
            ("ESTADO", "DG C", {"nif_beneficiario": "G28197564", "id_persona": 7003}, "50"),
            ("ESTADO", "DG C", {"id_persona": 7004}, "50"),
            ("AUTONOMICA", "DG D", {"id_persona": 7005}, "100"),
            ("ESTADO", "DG B", {"nif_beneficiario": "B96863766", "id_persona": 7006}, "50"),
        ]
        _sembrar_concesiones(conn, [
            _g(i, nivel1=nivel1, nivel3=nivel3,
               **{"nif_beneficiario": None, **beneficiario},
               importe=Decimal(euros), ayuda_equivalente=Decimal(euros))
            for i, (nivel1, nivel3, beneficiario, euros) in enumerate(concesiones)
        ])
        lotes = [
            # (órgano, adjudicatario, euros, procedimiento)
            ("Q2826000H", "A08435356", "1000.00", "1"),
            ("S2830149G", "B12345674", "5000.00", "2"),
            ("Q2866001G", "B96863766", "1000.00", "3"),
            ("Q2826000H", "G28197564", "1000.00", "4"),
            ("Q2866001G", "G28197564", "1000.00", "4"),
            # Tres lotes más de 700,00 en un cuarto órgano y en el procedimiento 2
            # (A5, revisión), que no tocan los empates de arriba: con ocho pares la
            # ordenación de PostgreSQL deja de ser una inserción estable, y sin el
            # NIF como último desempate los pares empatados de un mismo órgano salen
            # desordenados (visto rojo quitándolo). Con cinco pares el orden natural
            # del agregado ya era (órgano, NIF), y quitar el NIF no se veía.
            ("Q2801660H", "A28017895", "700.00", "2"),
            ("Q2801660H", "B28015865", "700.00", "2"),
            ("Q2801660H", "A80907397", "700.00", "2"),
        ]
        _sembrar_contratos(conn, [
            {"documento_id": f"BOE-B-2025-{81_000 + i}", "nif_organo": organo,
             "nif_adjudicatario": nif, "importe_adjudicacion": Decimal(euros),
             "procedimiento_codigo": codigo, "procedimiento_raw": f"procedimiento {codigo}",
             "fila_hash": f"{81_000 + i:064x}"}
            for i, (organo, nif, euros, codigo) in enumerate(lotes)
        ])
        for nif in ("A08435356", "B12345674", "B96863766", "G28197564"):
            _sembrar_entidad(conn, nif, f"EMPRESA {nif}", "empresa")
        proyectar_convocantes(conn)
        proyectar_organos(conn)
        conn.commit()
        return conn

    @pytest.mark.parametrize("vista", ORDEN_POR_DINERO)
    def test_de_mayor_a_menor_dinero_y_la_clave_desempata(self, poblada, vista):
        columnas = ("libro", *metricas.COLUMNAS[vista][0])
        filas = [dict(zip(columnas, f)) for f in metricas.leer_metricas(poblada).filas[vista]]

        assert len(filas) >= 3, filas
        # La siembra distingue los dos órdenes y tiene un empate de dinero.
        assert sorted(filas, key=ORDEN_POR_CLAVE[vista]) != sorted(
            filas, key=ORDEN_POR_DINERO[vista])
        empates = [EMPATE[vista](f) for f in filas]
        assert len(set(empates)) < len(empates), filas
        assert filas == sorted(filas, key=ORDEN_POR_DINERO[vista])


class TestSoloLee:
    def test_sobre_una_base_hasta_0018_sale_con_2_y_nombra_la_vista(
        self, conexion_bd, monkeypatch, tmp_path, capsys
    ):
        hasta_0018 = tmp_path / "migraciones"
        hasta_0018.mkdir()
        # Hasta `0018` inclusive, como dice el nombre: desde `0033` (A8) ya no
        # basta con quitar `0019`, porque `0033` re-crea las nueve métricas con
        # `CREATE OR REPLACE` y en una base sin `0019` las crearía todas.
        for fichero in Path(DIRECTORIO_POR_DEFECTO).glob("*.sql"):
            if fichero.name[:4] < "0019":
                shutil.copy(fichero, hasta_0018 / fichero.name)
        aplicar(conexion_bd, hasta_0018)
        conexion_bd.commit()
        monkeypatch.setattr(metricas, "conectar", lambda: ConexionQueNoSeCierra(conexion_bd))

        with pytest.raises(SystemExit) as info:
            metricas._main([])

        assert info.value.code == 2
        assert "v_metrica_concentracion_convocante" in capsys.readouterr().err
        # Y no la creó: en una base hasta `0018` no existe ninguna métrica.
        # Hasta S9c la base era "todas menos `0019`" y el testigo,
        # `v_metrica_composicion`, que `0029` re-crea; desde `0033` (A8), que
        # re-crea las nueve, la base es la del nombre del test.
        assert _uno(conexion_bd, "SELECT to_regclass('v_metrica_fin_de_mes') IS NULL")[0]

    def test_sobre_una_base_sin_0027_sale_con_2_y_nombra_la_ruta(
        self, conexion_bd, monkeypatch, tmp_path, capsys
    ):
        sin_0027 = tmp_path / "migraciones"
        sin_0027.mkdir()
        # Hasta `0026` inclusive: `0028` (S9b) re-crea `v_cobertura` con las
        # filas de la ruta, así que depende de `v_ruta_convocatoria`.
        for fichero in Path(DIRECTORIO_POR_DEFECTO).glob("*.sql"):
            if fichero.name[:4] < "0027":
                shutil.copy(fichero, sin_0027 / fichero.name)
        aplicar(conexion_bd, sin_0027)
        conexion_bd.commit()
        monkeypatch.setattr(metricas, "conectar", lambda: ConexionQueNoSeCierra(conexion_bd))

        with pytest.raises(SystemExit) as info:
            metricas._main([])

        assert info.value.code == 2
        assert "v_metrica_ruta" in capsys.readouterr().err

    def test_sobre_una_base_sin_0029_sale_con_2_y_nombra_lo_que_falta(
        self, conexion_bd, monkeypatch, tmp_path, capsys
    ):
        # S9d, tarea 2. `0028` tiene las vistas de antes, pero `euros_compartidos`
        # de dos de ellas sale de `0029`: sin comprobar el esquema, el primer
        # `SELECT` fallaría con `UndefinedColumn`. Desde A5 una base sin `0029`
        # tampoco tiene las tres vistas de `0035`, que leen sus columnas, y
        # `metricas` ya no comprueba la función de `0029` aparte: el mensaje
        # nombra las vistas con su migración. Que la función de `0029` se nombre
        # con la suya lo sigue fijando `tests/comandos/test_ficha.py`.
        hasta_0028 = tmp_path / "migraciones"
        hasta_0028.mkdir()
        for fichero in Path(DIRECTORIO_POR_DEFECTO).glob("*.sql"):
            if fichero.name[:4] < "0029":
                shutil.copy(fichero, hasta_0028 / fichero.name)
        aplicar(conexion_bd, hasta_0028)
        conexion_bd.commit()
        monkeypatch.setattr(metricas, "conectar", lambda: ConexionQueNoSeCierra(conexion_bd))

        with pytest.raises(SystemExit) as info:
            metricas._main([])

        assert info.value.code == 2
        error = capsys.readouterr().err
        for vista in VISTAS_DE_A5:
            assert f"{vista} (migración 0035)" in error, vista
        assert "UndefinedColumn" not in error

    def test_no_aplica_migraciones_y_sale_con_cero(self, conn, monkeypatch, capsys):
        def _rota(*args, **kwargs):
            raise AssertionError("metricas._main no debe aplicar migraciones")

        monkeypatch.setattr(migraciones, "aplicar", _rota)
        monkeypatch.setattr(metricas, "aplicar", _rota, raising=False)

        _ejecutar(capsys)  # retorno normal: salida 0

    def test_no_importa_nada_de_red(self):
        codigo = Path(metricas.__file__).read_text(encoding="utf-8")
        assert nombres_de_red_importados(codigo) == []
        assert "boe_agent.red" not in codigo


# --- el periodo (A8) -----------------------------------------------------------

#: La línea de las fechas, escrita aquí y no leída del módulo.
FECHAS = (
    "fechas: una concesión cuenta en el mes de su día de concesión, y un contrato en el"
    " del día en que el BOE publicó su anuncio (dos sucesos distintos)"
)

#: Las dos cabeceras de las compañeras con un periodo (A8b, DA8b-6), escritas aquí.
NOTA_DEL_PERIODO = "(del periodo)"
NOTA_SIN_FECHA = "(de todo lo cargado, no tienen fecha)"


class TestLosArgumentos:
    """`leer_periodo` (DA8-1): meses enteros `AAAA-MM`; ninguno, uno o dos. Sin base."""

    def test_sin_argumentos_es_todo_lo_cargado(self):
        assert metricas.leer_periodo([]) is None

    def test_un_mes_es_ese_mes_semiabierto(self):
        periodo = metricas.leer_periodo(["2025-02"])
        assert periodo is not None
        assert (periodo.desde, periodo.hasta) == (date(2025, 2, 1), date(2025, 3, 1))
        assert periodo.meses() == ["2025-02"]
        assert periodo.ajustes() == {
            "boe.periodo_desde": "2025-02-01", "boe.periodo_hasta": "2025-03-01"}

    def test_dos_meses_los_dos_incluidos_y_diciembre_cambia_de_año(self):
        periodo = metricas.leer_periodo(["2024-12", "2025-02"])
        assert periodo is not None
        assert (periodo.desde, periodo.hasta) == (date(2024, 12, 1), date(2025, 3, 1))
        assert periodo.meses() == ["2024-12", "2025-01", "2025-02"]
        diciembre = metricas.leer_periodo(["2024-12"])
        assert diciembre is not None and diciembre.hasta == date(2025, 1, 1)

    def test_el_mismo_mes_dos_veces_es_un_mes(self):
        assert metricas.leer_periodo(["2025-02", "2025-02"]) == metricas.leer_periodo(["2025-02"])

    @pytest.mark.parametrize("argumentos", [
        ["2025-13"], ["2025-00"], ["2025-1"], ["25-01"], ["2025-01-01"], ["2025/01"],
        ["\uff12\uff10\uff12\uff15-01"], ["0000-01"], [""], [" 2025-01"], ["2025-01\n"],
        ["9999-12"], ["2025-01", "2025-13"],
    ])
    def test_un_mes_mal_escrito_no_es_un_periodo(self, argumentos):
        with pytest.raises(metricas.PeriodoNoValido):
            metricas.leer_periodo(argumentos)

    def test_al_reves_no_es_un_periodo_y_lo_dice(self):
        with pytest.raises(metricas.PeriodoNoValido, match="2025-03 es posterior a 2025-01"):
            metricas.leer_periodo(["2025-03", "2025-01"])

    def test_tres_meses_no_son_un_periodo(self):
        with pytest.raises(metricas.PeriodoNoValido, match="como mucho dos"):
            metricas.leer_periodo(["2025-01", "2025-02", "2025-03"])


class TestUnUsoMalSaleConDos:
    """Sin base: el periodo se lee antes de medir y de conectar."""

    @pytest.mark.parametrize("argumentos", [
        ["2025-13"], ["2025-03", "2025-01"], ["2025-01", "2025-02", "2025-03"],
    ])
    def test_sale_con_2_y_el_uso_sin_medir_ni_conectar(self, monkeypatch, capsys, argumentos):
        def _no(*args, **kwargs):
            raise AssertionError("con un periodo mal escrito no se mide ni se conecta")

        monkeypatch.setattr(metricas, "cargar_prueba", _no)
        monkeypatch.setattr(metricas, "conectar", _no)
        with pytest.raises(SystemExit) as info:
            metricas._main(argumentos)
        assert info.value.code == 2
        captura = capsys.readouterr()
        assert captura.out == ""
        assert (
            "uso: python -m boe_agent.comandos.metricas [AAAA-MM [AAAA-MM]]" in captura.err
        )


#: Filas del periodo como las da `CONSULTA_PERIODO` (por libro y ventana):
#: enero y marzo barridos, febrero no; tres días del BOE con sumario.
DEL_PERIODO = [
    ("concesiones", "ventanas del mes barridas", "2025-01", Decimal(31), Decimal(31),
     "dias del mes de concesion"),
    ("concesiones", "ventanas del mes barridas", "2025-03", Decimal(10), Decimal(31),
     "dias del mes de concesion"),
    ("contratos", "completitud del sumario", "2025-01-02", Decimal(5), Decimal(5), "anuncios"),
    ("contratos", "completitud del sumario", "2025-01-31", Decimal(4), Decimal(5), "anuncios"),
    ("contratos", "completitud del sumario", "2025-03-03", Decimal(2), Decimal(2), "anuncios"),
]

COMPANERAS = [("concesiones", "x", Decimal(1), Decimal(2), "p"),
              ("contratos", "y", Decimal(0), Decimal(0), "q")]


def _informe(periodo) -> list[str]:
    filas: dict[str, list[tuple]] = {vista: [] for vista in metricas.VISTAS}
    return metricas.lineas_informe(filas, COMPANERAS, (), del_periodo=DEL_PERIODO,
                                   companeras_paginas=[], periodo=periodo)


def _bloque_del_periodo(lineas: list[str]) -> list[str]:
    primera = next(i for i, l in enumerate(lineas) if l.startswith("## v_metrica_"))
    return lineas[:primera]


class TestElBloqueDelPeriodo:
    """DA8-4: antes de la primera métrica, siempre, lo pedido, las fechas y lo
    que dicen los datos. Sin base."""

    def test_sin_periodo_todo_lo_cargado(self):
        assert _bloque_del_periodo(_informe(None)) == [
            "## periodo: todo lo cargado, sin filtro de meses",
            FECHAS,
            "periodo barrido [concesiones]:",
            "concesiones/ventanas del mes barridas/2025-01: 31/31 = 100.000%"
            "  [dias del mes de concesion]",
            "concesiones/ventanas del mes barridas/2025-03: 10/31 = 32.258%"
            "  [dias del mes de concesion]",
            "periodo observado [contratos]: 3 ventanas con sumario, 2025-01-02..2025-03-03",
        ]

    def test_con_periodo_cada_mes_pedido_y_el_no_barrido_lo_dice(self):
        assert _bloque_del_periodo(_informe(metricas.leer_periodo(["2025-02", "2025-03"]))) == [
            "## periodo: 2025-02..2025-03 (2 meses pedidos)",
            FECHAS,
            "periodo barrido [concesiones]:",
            "concesiones/ventanas del mes barridas/2025-02: ninguna ventana barrida;"
            " no hay ceros, hay datos sin mirar",
            "concesiones/ventanas del mes barridas/2025-03: 10/31 = 32.258%"
            "  [dias del mes de concesion]",
            "periodo observado [contratos]: 1 ventanas con sumario, 2025-03-03..2025-03-03",
            "contratos/completitud del sumario/2025-02: ninguna ventana con sumario;"
            " no hay ceros, hay datos sin mirar",
        ]

    def test_un_mes_sin_sumario_entre_dos_que_lo_tienen_se_nombra(self):
        # Enero y marzo tienen días con sumario y febrero ninguno: la línea
        # de resumen, de 2025-01-02 a 2025-03-03, se leería como continua.
        assert _bloque_del_periodo(_informe(metricas.leer_periodo(["2025-01", "2025-03"])))[-2:] == [
            "periodo observado [contratos]: 3 ventanas con sumario, 2025-01-02..2025-03-03",
            "contratos/completitud del sumario/2025-02: ninguna ventana con sumario;"
            " no hay ceros, hay datos sin mirar",
        ]

    def test_un_mes_sin_nada_mirado(self):
        assert _bloque_del_periodo(_informe(metricas.leer_periodo(["2025-02"]))) == [
            "## periodo: 2025-02 (1 mes pedido)",
            FECHAS,
            "periodo barrido [concesiones]:",
            "concesiones/ventanas del mes barridas/2025-02: ninguna ventana barrida;"
            " no hay ceros, hay datos sin mirar",
            "periodo observado [contratos]: ninguna ventana con sumario",
            "contratos/completitud del sumario/2025-02: ninguna ventana con sumario;"
            " no hay ceros, hay datos sin mirar",
        ]

    def test_meses_seguidos_sin_datos_son_una_linea_con_su_cuenta(self):
        # El periodo más largo que `leer_periodo` admite: 119.976 meses
        # pedidos. Cada libro dice sus meses con datos y, entre ellos, cada
        # tramo de meses seguidos sin datos en UNA línea con su cuenta; el
        # bloque lo acotan los meses cargados, no los pedidos. Un mes solo
        # (febrero) sigue con su línea de un mes.
        bloque = _bloque_del_periodo(_informe(metricas.leer_periodo(["0001-01", "9998-12"])))
        assert bloque == [
            "## periodo: 0001-01..9998-12 (119976 meses pedidos)",
            FECHAS,
            "periodo barrido [concesiones]:",
            "concesiones/ventanas del mes barridas/0001-01..2024-12 (24288 meses):"
            " ninguna ventana barrida; no hay ceros, hay datos sin mirar",
            "concesiones/ventanas del mes barridas/2025-01: 31/31 = 100.000%"
            "  [dias del mes de concesion]",
            "concesiones/ventanas del mes barridas/2025-02: ninguna ventana barrida;"
            " no hay ceros, hay datos sin mirar",
            "concesiones/ventanas del mes barridas/2025-03: 10/31 = 32.258%"
            "  [dias del mes de concesion]",
            "concesiones/ventanas del mes barridas/2025-04..9998-12 (95685 meses):"
            " ninguna ventana barrida; no hay ceros, hay datos sin mirar",
            "periodo observado [contratos]: 3 ventanas con sumario, 2025-01-02..2025-03-03",
            "contratos/completitud del sumario/0001-01..2024-12 (24288 meses):"
            " ninguna ventana con sumario; no hay ceros, hay datos sin mirar",
            "contratos/completitud del sumario/2025-02: ninguna ventana con sumario;"
            " no hay ceros, hay datos sin mirar",
            "contratos/completitud del sumario/2025-04..9998-12 (95685 meses):"
            " ninguna ventana con sumario; no hay ceros, hay datos sin mirar",
        ]

    def test_sin_periodo_las_companeras_como_siempre(self):
        cabeceras = [l for l in _informe(None) if l.startswith("compañeras")]
        # Catorce métricas (A2b+A3b), la composición con dos libros: quince bloques.
        assert len(cabeceras) == 15
        assert set(cabeceras) == {"compañeras [concesiones]:", "compañeras [contratos]:"}


#: Compañeras como las da `v_cobertura` con un periodo (`0036`): las que lo
#: siguieron llevan la marca en su población, y las que no tienen fecha, no.
COMPANERAS_CON_MARCA = [
    ("concesiones", "no atribuidos", Decimal(1), Decimal(4), "concesiones vigentes, del periodo"),
    ("concesiones", "tipo", Decimal(1), Decimal(2), "entidades con NIF"),
    ("concesiones", "z ultima", Decimal(0), Decimal(3), "concesiones vigentes, del periodo"),
    ("contratos", "sin dominio", Decimal(1), Decimal(2), "organos vigentes"),
    ("contratos", "sin clave", Decimal(0), Decimal(0), "contratos vigentes, del periodo"),
]


class TestLasCompanerasConPeriodo:
    """DA8b-6: con un periodo, el bloque de compañeras de cada libro se parte
    por la marca de su población (`cobertura.MARCA_DEL_PERIODO`): primero las
    del periodo, después las que no tienen fecha, cada una con su cabecera, y
    la población tal como la da la vista. La regla se lee de las filas. Sin
    base."""

    def test_cada_libro_en_dos_bloques_con_su_cabecera(self):
        filas: dict[str, list[tuple]] = {vista: [] for vista in metricas.VISTAS}
        lineas = metricas.lineas_informe(filas, COMPANERAS_CON_MARCA, (), del_periodo=DEL_PERIODO,
                                         companeras_paginas=[],
                                         periodo=metricas.leer_periodo(["2025-01"]))
        assert _bloque(lineas, "v_metrica_fin_de_mes")[2:] == [
            f"compañeras [concesiones] {NOTA_DEL_PERIODO}:",
            "   no atribuidos: 1/4 = 25.000%  [concesiones vigentes, del periodo]",
            "   z ultima: 0/3 = 0.000%  [concesiones vigentes, del periodo]",
            f"compañeras [concesiones] {NOTA_SIN_FECHA}:",
            "   tipo: 1/2 = 50.000%  [entidades con NIF]",
        ]
        assert _bloque(lineas, "v_metrica_procedimiento")[2:] == [
            f"compañeras [contratos] {NOTA_DEL_PERIODO}:",
            "   sin clave: 0/0 = sin denominador  [contratos vigentes, del periodo]",
            f"compañeras [contratos] {NOTA_SIN_FECHA}:",
            "   sin dominio: 1/2 = 50.000%  [organos vigentes]",
        ]
        cabeceras = [l for l in lineas if l.startswith("compañeras")]
        assert len(cabeceras) == 2 * 15

    def test_con_periodo_un_libro_sin_marca_va_entero_a_sin_fecha(self):
        # Revisión de A8b: con periodo, una fila sin marca nunca va bajo la
        # cabecera de siempre, que se leería como del periodo; aunque su libro
        # no tenga ninguna marcada.
        sin_marca_en_contratos = [f for f in COMPANERAS_CON_MARCA
                                  if f[0] == "concesiones" or not f[4].endswith(", del periodo")]
        filas: dict[str, list[tuple]] = {vista: [] for vista in metricas.VISTAS}
        lineas = metricas.lineas_informe(filas, sin_marca_en_contratos, (),
                                         del_periodo=DEL_PERIODO, companeras_paginas=[],
                                         periodo=metricas.leer_periodo(["2025-01"]))
        assert _bloque(lineas, "v_metrica_procedimiento")[2:] == [
            f"compañeras [contratos] {NOTA_DEL_PERIODO}:",
            f"compañeras [contratos] {NOTA_SIN_FECHA}:",
            "   sin dominio: 1/2 = 50.000%  [organos vigentes]",
        ]
        assert "compañeras [contratos]:" not in lineas
        assert "compañeras [concesiones]:" not in lineas

    def test_sin_ninguna_marca_un_bloque_como_siempre(self):
        # La tarjeta del chat llama a `lineas_companeras` con lo que lee sin
        # periodo: ninguna fila lleva la marca, y sale la cabecera de siempre.
        sin_marca = [f for f in COMPANERAS_CON_MARCA if not f[4].endswith(", del periodo")]
        assert metricas.lineas_companeras("contratos", sin_marca) == [
            "compañeras [contratos]:",
            "   sin dominio: 1/2 = 50.000%  [organos vigentes]",
        ]


class _CursorQueAnota:
    def __init__(self, cursor, conexion):
        self._cursor = cursor
        self._conexion = conexion

    def __enter__(self):
        self._cursor.__enter__()
        return self

    def __exit__(self, *exc):
        return self._cursor.__exit__(*exc)

    def execute(self, consulta, parametros=None):
        self._conexion.anotar(consulta)
        self._cursor.execute(consulta, parametros)
        return self

    def __getattr__(self, nombre):
        return getattr(self._cursor, nombre)


class ConexionQueAnota:
    """Anota cada sentencia en la transacción en curso; `rollback` y `commit`
    abren la siguiente. Lo que no anota, lo pasa a la conexión de verdad."""

    def __init__(self, conn):
        self._conn = conn
        self.transacciones: list[list[str]] = [[]]

    def __getattr__(self, nombre):
        return getattr(self._conn, nombre)

    def anotar(self, consulta) -> None:
        if isinstance(consulta, sql.Composable):
            consulta = consulta.as_string(self._conn)
        self.transacciones[-1].append(consulta)

    def cursor(self, *args, **kwargs):
        return _CursorQueAnota(self._conn.cursor(*args, **kwargs), self)

    def execute(self, consulta, *args, **kwargs):
        self.anotar(consulta)
        return self._conn.execute(consulta, *args, **kwargs)

    def rollback(self):
        self._conn.rollback()
        self.transacciones.append([])

    def commit(self):
        self._conn.commit()
        self.transacciones.append([])

    def close(self):
        pass


class TestUnaSolaTransaccion:
    """DA8-5: las catorce vistas, las compañeras de `v_cobertura` y las de
    `v_cobertura_paginas` (DAb-3) y el periodo, en UNA transacción, con los dos `SET LOCAL` antes de la primera, y ninguna otra:
    desde A5 no hay una comprobación aparte de la función de `0029`."""

    def _transacciones(self, conn, periodo) -> list[list[str]]:
        anotada = ConexionQueAnota(conn)
        metricas.leer_metricas(anotada, periodo)
        return [t for t in anotada.transacciones if t]

    def test_con_periodo_los_ajustes_antes_de_todas_las_lecturas(self, sembrada):
        (datos,) = self._transacciones(sembrada, metricas.leer_periodo(["2025-02"]))
        assert datos[0] == "SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY"
        assert datos[1:3] == [
            "SET LOCAL \"boe\".\"periodo_desde\" = '2025-02-01'",
            "SET LOCAL \"boe\".\"periodo_hasta\" = '2025-03-01'",
        ]
        lecturas = [*(f"FROM {vista} ORDER BY" for vista in metricas.VISTAS),
                    metricas.CONSULTA_COMPANERAS, metricas._consulta_companeras("v_cobertura_paginas"),
                    CONSULTA_PERIODO]
        for lectura in lecturas:
            assert sum(lectura in c for c in datos[3:]) == 1, lectura

    def test_sin_periodo_una_sola_y_sin_ajustes(self, sembrada):
        (datos,) = self._transacciones(sembrada, None)
        assert not any("SET LOCAL" in c for c in datos)
        for vista in metricas.VISTAS:
            assert sum(f"FROM {vista} ORDER BY" in c for c in datos) == 1, vista


@pytest.fixture
def dos_meses(conn):
    """Una concesión de 60 el 10 de enero y otra de 500 el 10 de febrero; un
    contrato cuyo anuncio publicó el BOE el 15 de enero; una ventana de BDNS
    barrida (2025-01-15) y un sumario del BOE (2025-01-15). Febrero no está
    barrido en ningún libro."""
    _sembrar_concesiones(conn, [
        _g(0, fecha_concesion="2025-01-10", fecha_alta="2025-03-05",
           importe=Decimal("60"), ayuda_equivalente=Decimal("60")),
        _g(1, fecha_concesion="2025-02-10", fecha_alta="2025-03-05",
           importe=Decimal("500"), ayuda_equivalente=Decimal("500")),
    ])
    _sembrar_contratos(conn, [{"documento_id": "BOE-B-2025-9101"}])
    _anunciar(conn, "BOE-B-2025-9101", "2025-01-15")
    _sembrar_ventana_barrida(conn, "2025-01-15", "2025-01-20 06:00:00+00")
    _sembrar_observacion_boe(conn, "2025-01-15", declarados=1, almacenados=1,
                             observado_en="2025-01-15 10:00:00+00")
    proyectar_convocantes(conn)
    proyectar_organos(conn)
    clasificar_rutas(conn)
    conn.commit()
    return conn


class TestLasCifrasGuardadas:
    """Con `guardadas` y sin periodo se leen las `mv_` de `0048`. La siembra es
    la de `dos_meses`, que llega después de migrar: sin `recalcular`, las `mv_`
    tienen las filas de una base vacía."""

    @pytest.fixture
    def recalculadas(self, dos_meses):
        recalcular(dos_meses)
        return dos_meses

    @staticmethod
    def _otra_de_enero(conn) -> None:
        _sembrar_concesiones(conn, [_g(2, fecha_concesion="2025-01-20", fecha_alta="2025-03-05")])
        conn.commit()

    @staticmethod
    def _de_enero(leida) -> int:
        """Las concesiones de enero en `v_metrica_fin_de_mes`."""
        return leida.filas["v_metrica_fin_de_mes"][0][2]

    def test_leer_metricas_guardadas_da_lo_mismo_que_en_vivo(self, recalculadas):
        guardada = metricas.leer_metricas(recalculadas, guardadas=True)
        viva = metricas.leer_metricas(recalculadas)
        assert guardada == viva
        # Vacías las dos, serían iguales sin comparar nada.
        assert viva.companeras and viva.del_periodo and viva.companeras_paginas
        assert self._de_enero(viva) == 1
        medidas = metricas.medidas()
        informes = [
            metricas.lineas_informe(
                leida.filas, leida.companeras, medidas, del_periodo=leida.del_periodo,
                companeras_paginas=leida.companeras_paginas)
            for leida in (guardada, viva)
        ]
        assert informes[0] == informes[1]

    def test_sin_guardadas_no_lee_las_guardadas(self, recalculadas):
        antes = metricas.leer_metricas(recalculadas, guardadas=True)
        self._otra_de_enero(recalculadas)
        assert self._de_enero(metricas.leer_metricas(recalculadas)) == 2
        assert metricas.leer_metricas(recalculadas, guardadas=True) == antes

    def test_leer_metricas_con_periodo_lee_en_vivo_aunque_pida_guardadas(self, recalculadas):
        self._otra_de_enero(recalculadas)
        enero = metricas.leer_periodo(["2025-01"])
        leida = metricas.leer_metricas(recalculadas, enero, guardadas=True)
        assert leida == metricas.leer_metricas(recalculadas, enero)
        assert self._de_enero(leida) == 2

    def test_las_guardadas_no_leen_ninguna_vista_viva(self, recalculadas):
        antes = metricas.leer_metricas(recalculadas)
        # Con otro nombre, una lectura que aún pida una `v_` no la encuentra.
        for vista in VISTAS_GUARDADAS:
            recalculadas.execute(sql.SQL("ALTER VIEW {} RENAME TO {}").format(
                sql.Identifier(vista), sql.Identifier(f"sin_{vista}")))
        recalculadas.commit()
        assert metricas.leer_metricas(recalculadas, guardadas=True) == antes

    def test_leer_metricas_guardadas_sin_0048_nombra_0048(self, recalculadas):
        quitar(recalculadas)
        with pytest.raises(migraciones.EsquemaIncompleto,
                           match=re.escape("mv_cobertura (migración 0048)")):
            metricas.leer_metricas(recalculadas, guardadas=True)
        # Las lecturas en vivo no piden `0048`.
        assert self._de_enero(metricas.leer_metricas(recalculadas)) == 1
        enero = metricas.leer_periodo(["2025-01"])
        assert self._de_enero(metricas.leer_metricas(recalculadas, enero, guardadas=True)) == 1


def _bloque(lineas: list[str], vista: str) -> list[str]:
    return next(b for b in _bloques(lineas) if b[0].startswith(f"## {vista} "))


def _meses_de_fin_de_mes(lineas: list[str]) -> list[str]:
    return [l.split(" · ")[0].strip() for l in _bloque(lineas, "v_metrica_fin_de_mes")
            if l.startswith("   2025-")]


class TestElPeriodoSobreDosMeses:
    """`_main` de punta a punta: las cifras de un mes no son las de todo, y el
    bloque del periodo sale de los datos."""

    def test_sin_periodo_los_dos_meses(self, dos_meses, capsys):
        lineas = _ejecutar(capsys)
        assert _bloque_del_periodo(lineas) == [
            "## periodo: todo lo cargado, sin filtro de meses",
            FECHAS,
            "periodo barrido [concesiones]:",
            "concesiones/ventanas del mes barridas/2025-01: 1/31 = 3.226%"
            "  [dias del mes de concesion]",
            "periodo observado [contratos]: 1 ventanas con sumario, 2025-01-15..2025-01-15",
        ]
        assert _meses_de_fin_de_mes(lineas) == ["2025-01", "2025-02"]
        assert _bloque(lineas, "v_metrica_concentracion_organo")[0].endswith("(1 filas)")
        assert "compañeras [contratos]:" in lineas

    def test_febrero_sin_el_contrato_de_enero(self, dos_meses, capsys):
        lineas = _ejecutar(capsys, ["2025-02"])
        assert _bloque_del_periodo(lineas) == [
            "## periodo: 2025-02 (1 mes pedido)",
            FECHAS,
            "periodo barrido [concesiones]:",
            "concesiones/ventanas del mes barridas/2025-02: ninguna ventana barrida;"
            " no hay ceros, hay datos sin mirar",
            "periodo observado [contratos]: ninguna ventana con sumario",
            "contratos/completitud del sumario/2025-02: ninguna ventana con sumario;"
            " no hay ceros, hay datos sin mirar",
        ]
        assert _meses_de_fin_de_mes(lineas) == ["2025-02"]
        assert "   2025-02 · 1 · 500" in " ".join(_bloque(lineas, "v_metrica_fin_de_mes"))
        assert _bloque(lineas, "v_metrica_concentracion_organo")[0].endswith("(0 filas)")
        # A8b: las compañeras de febrero también. El contrato de enero no está
        # en ninguna del periodo, y la que no tiene fecha lo cuenta.
        companeras = _bloque(lineas, "v_metrica_concentracion_organo")[2:]
        assert companeras[0] == f"compañeras [contratos] {NOTA_DEL_PERIODO}:"
        assert ("   adjudicatario sin clave: 0/0 = sin denominador"
                "  [contratos vigentes, del periodo]") in companeras
        sin_fecha = companeras[companeras.index(f"compañeras [contratos] {NOTA_SIN_FECHA}:"):]
        assert ("   contrato sin fecha de publicación: 0/1 = 0.000%"
                "  [contratos vigentes (sin anuncio en L0: fuera de todo periodo)]") in sin_fecha
        assert ("   no atribuidos: 0/1 = 0.000%  [concesiones vigentes, del periodo]"
                in _bloque(lineas, "v_metrica_fin_de_mes"))
        assert "compañeras [contratos]:" not in lineas

    def test_enero_con_su_contrato(self, dos_meses, capsys):
        lineas = _ejecutar(capsys, ["2025-01"])
        assert _meses_de_fin_de_mes(lineas) == ["2025-01"]
        assert _bloque(lineas, "v_metrica_concentracion_organo")[0].endswith("(1 filas)")
        assert ("   adjudicatario sin clave: 0/1 = 0.000%  [contratos vigentes, del periodo]"
                in _bloque(lineas, "v_metrica_concentracion_organo"))


#: Las tres vistas de `0035` (A5), escritas aquí y no leídas del módulo.
VISTAS_DE_A5 = (
    "v_metrica_concentracion_organo_top3",
    "v_metrica_dependencia_adjudicatario",
    "v_metrica_pares_organo_adjudicatario",
)


class TestSinLaMigracionDeA5:
    """Una base sin `0035` (5433 hasta que el dueño la aplique, O-7): el
    informe no sale, con periodo o sin él, y el mensaje nombra las tres vistas
    con su migración (`MIGRACION_DE_RELACION`). Es lo que pasó con `0026` y
    `0027`: sus vistas entraron en `TABLAS_EXIGIDAS`, y `metricas` salía con 2
    en una base sin ellas hasta que el dueño las aplicó.

    Hasta A5 aquí se probaba una base sin `0033`: sin periodo daba el informe
    de siempre, y con periodo salía con 2 nombrando `v_periodo`. Una base sin
    `0033` no tiene `0035` (las vistas de `0035` leen `v_periodo`), así que ya
    no da informe con ni sin periodo, y `metricas` ya no exige `v_periodo`
    aparte."""

    @pytest.fixture
    def hasta_0034(self, conexion_bd, monkeypatch, tmp_path):
        directorio = tmp_path / "migraciones"
        directorio.mkdir()
        for fichero in Path(DIRECTORIO_POR_DEFECTO).glob("*.sql"):
            if fichero.name[:4] < "0035":
                shutil.copy(fichero, directorio / fichero.name)
        aplicar(conexion_bd, directorio)
        conexion_bd.commit()
        monkeypatch.setattr(metricas, "conectar", lambda: ConexionQueNoSeCierra(conexion_bd))
        return conexion_bd

    @pytest.mark.parametrize("argumentos", [[], ["2025-01"]], ids=["sin periodo", "con periodo"])
    def test_sale_con_2_y_nombra_las_tres_con_su_migracion(self, hasta_0034, capsys,
                                                             argumentos):
        with pytest.raises(SystemExit) as info:
            metricas._main(argumentos)
        assert info.value.code == 2
        captura = capsys.readouterr()
        assert captura.out == ""
        for vista in VISTAS_DE_A5:
            assert f"{vista} (migración 0035)" in captura.err, vista
        assert "UndefinedTable" not in captura.err


class TestSinLaMigracionDeA8b:
    """Una base sin `0036` (hasta `0035`). Hasta A2b+A3b, sin periodo daba el
    informe de siempre y con periodo salía con 2 nombrando `0036`, porque sus
    compañeras serían de todo lo cargado bajo la cabecera de un mes (DA8b-6).
    Una base sin `0036` tampoco tiene `0039`, así que ya no da informe con ni
    sin periodo: sale con 2 nombrando las relaciones de `0039` (diseño DAb-5).
    La comprobación del periodo de `0036` sigue probada en los tests de
    `cobertura`, que no leen `0039` (`tests/comandos/test_cobertura.py`)."""

    @pytest.fixture
    def hasta_0035(self, conexion_bd, monkeypatch, tmp_path):
        directorio = tmp_path / "migraciones"
        directorio.mkdir()
        for fichero in Path(DIRECTORIO_POR_DEFECTO).glob("*.sql"):
            if fichero.name[:4] < "0036":
                shutil.copy(fichero, directorio / fichero.name)
        aplicar(conexion_bd, directorio)
        conexion_bd.commit()
        monkeypatch.setattr(metricas, "conectar", lambda: ConexionQueNoSeCierra(conexion_bd))
        return conexion_bd

    @pytest.mark.parametrize("argumentos", [[], ["2025-01"]], ids=["sin periodo", "con periodo"])
    def test_sale_con_2_y_nombra_las_de_0039(self, hasta_0035, capsys, argumentos):
        with pytest.raises(SystemExit) as info:
            metricas._main(argumentos)
        assert info.value.code == 2
        captura = capsys.readouterr()
        assert captura.out == ""
        for relacion in RELACIONES_DE_METRICAS_EN_0039:
            assert f"{relacion} (migración 0039)" in captura.err, relacion


#: Lo que `metricas` lee de `0039` (A2b+A3b), escrito aquí y no leído del módulo:
#: las dos métricas y la vista de sus compañeras. Las dos auxiliares no: las
#: métricas las leen con los derechos de su dueño (DAb-3).
RELACIONES_DE_METRICAS_EN_0039 = ("v_cobertura_paginas", "v_metrica_cpv", "v_metrica_pyme")


class TestSinLaMigracionDeA2b:
    """Una base hasta `0038` (5433 hasta que el dueño aplique `0039`, O-9): el
    informe no sale, con periodo o sin él, y el mensaje nombra cada relación de
    `0039` que lee con su migración (DAb-5), como hizo sin `0035` (A5)."""

    @pytest.fixture
    def hasta_0038(self, conexion_bd, monkeypatch, tmp_path):
        directorio = tmp_path / "migraciones"
        directorio.mkdir()
        for fichero in Path(DIRECTORIO_POR_DEFECTO).glob("*.sql"):
            if fichero.name[:4] < "0039":
                shutil.copy(fichero, directorio / fichero.name)
        aplicar(conexion_bd, directorio)
        conexion_bd.commit()
        monkeypatch.setattr(metricas, "conectar", lambda: ConexionQueNoSeCierra(conexion_bd))
        return conexion_bd

    @pytest.mark.parametrize("argumentos", [[], ["2025-01"]], ids=["sin periodo", "con periodo"])
    def test_sale_con_2_y_nombra_las_tres_con_su_migracion(self, hasta_0038, capsys,
                                                             argumentos):
        with pytest.raises(SystemExit) as info:
            metricas._main(argumentos)
        assert info.value.code == 2
        captura = capsys.readouterr()
        assert captura.out == ""
        for relacion in RELACIONES_DE_METRICAS_EN_0039:
            assert f"{relacion} (migración 0039)" in captura.err, relacion
        assert "UndefinedTable" not in captura.err


def _informe_cpv(conn, periodo=None) -> list[str]:
    """`lineas_informe` sobre `leer_metricas`, como la pinta `/metricas`."""
    leida = metricas.leer_metricas(conn, periodo)
    return metricas.lineas_informe(leida.filas, leida.companeras, (),
                                   del_periodo=leida.del_periodo,
                                   companeras_paginas=leida.companeras_paginas, periodo=periodo)


class TestLosBloquesDelCpvYLasPyme:
    """DAb-3 sobre la siembra de `tests/db/test_cpv_pyme_paginas.py` (sus cifras,
    derivadas a mano en el docstring de su `sembrada`): los dos bloques tras
    `v_metrica_procedimiento`, cada uno con su aviso, sus pares y su compañera
    propia de `v_cobertura_paginas` tras las de `v_cobertura`."""

    def test_las_dos_vistas_van_tras_el_procedimiento(self, sembrada_cpv):
        cabeceras = [l for l in _informe_cpv(sembrada_cpv) if l.startswith("## v_metrica_")]
        i = next(n for n, l in enumerate(cabeceras)
                 if l.startswith("## v_metrica_procedimiento "))
        assert cabeceras[i + 1:i + 3] == [
            "## v_metrica_cpv [contratos] (4 filas)",
            "## v_metrica_pyme [contratos] (2 filas)",
        ]
        assert cabeceras[i + 3].startswith("## v_metrica_ruta ")

    def test_el_bloque_del_cpv(self, sembrada_cpv):
        bloque = _bloque(_informe_cpv(sembrada_cpv), "v_metrica_cpv")
        fin = bloque.index("compañeras [contratos]:")
        # 71: 1.200 (9302 y 9304, con sus dos etiquetas); 45: 933; 50700000:
        # 700 en dos lotes de un anuncio; la fila sin código, 9306.
        assert bloque[:fin] == [
            "## v_metrica_cpv [contratos] (4 filas)",
            metricas.AVISO_CPV,
            "   cpv_codigo · cpv_etiquetas · anuncios · lotes · euros",
            "   71000000 · Servicios de arquitectura, construcción, ingeniería e inspección"
            " | Servicios de ingeniería · 2 · 2 · 1200.00",
            "   45000000 · Trabajos de construcción · 4 · 4 · 933.00",
            "   50700000 · Servicios de reparación y mantenimiento de equipos de edificios"
            " · 1 · 2 · 700.00",
            "   - · - · 1 · 1 · 50.00",
        ]
        assert bloque[-1] == "   lote sin CPV legible: 1/8 = 12.500%  [lotes vigentes]"

    def test_el_bloque_de_las_pyme(self, sembrada_cpv):
        bloque = _bloque(_informe_cpv(sembrada_cpv), "v_metrica_pyme")
        fin = bloque.index("compañeras [contratos]:")
        assert bloque[:fin] == [
            "## v_metrica_pyme [contratos] (2 filas)",
            metricas.AVISO_PYME,
            "   nif_organo · contratos · pyme = contratos_pyme/contratos · lotes"
            " · lotes_pyme = lotes_pyme/lotes · euros · euros_pyme = euros_lotes_pyme/euros"
            " · mixtos = euros_lotes_mixtos/euros",
            "   Q2826000H · 6 · pyme = 3/6 = 50.000% · 5 · lotes_pyme = 2/5 = 40.000%"
            " · 2000.00 · euros_pyme = 400.00/2000.00 = 20.000%"
            " · mixtos = 1000.00/2000.00 = 50.000%",
            # 9306, de 50, es mixto (G marcado, H no): 50/650 = 7,692 %.
            "   S2801213F · 4 · pyme = 3/4 = 75.000% · 2 · lotes_pyme = 1/2 = 50.000%"
            " · 650.00 · euros_pyme = 600.00/650.00 = 92.308% · mixtos = 50.00/650.00 = 7.692%",
        ]
        assert bloque[-1] == "   adjudicatario sin marca PYME: 4/11 = 36.364%  [contratos vigentes]"

    def test_los_dos_avisos_dicen_lo_que_no_se_lee(self):
        # DAb-3: el CPV no se suma entre filas; la marca no se lee como "no PYME".
        assert metricas.AVISO_CPV == (
            "AVISO: un anuncio con varios códigos CPV cuenta en cada uno de ellos, así que"
            " anuncios,\nlotes y euros no se suman entre filas. Dentro de una fila cada lote"
            " cuenta una vez; los\ntotales, una vez por lote, están en v_metrica_procedimiento."
        )
        assert metricas.AVISO_PYME == (
            # La marca es de cada adjudicatario: en un anuncio puede haber
            # adjudicatarios marcados y sin marca.
            "AVISO: pyme cuenta las adjudicaciones cuyo adjudicatario lleva la frase «El"
            " adjudicatario es\nuna PYME.» en el anuncio. El BOE no publica un «no»: sin la"
            " marca, el anuncio no lo dice de\nese adjudicatario, lo que no quiere decir que no"
            " sea PYME. lotes_pyme y euros_pyme son los\nlotes con todos sus adjudicatarios"
            " marcados, y mixtos los que tienen unos marcados y otros no."
        )

    def test_cada_companera_propia_sale_una_vez_y_en_su_bloque(self, sembrada_cpv):
        lineas = _informe_cpv(sembrada_cpv)
        for figura, vista in (("lote sin CPV legible", "v_metrica_cpv"),
                              ("adjudicatario sin marca PYME", "v_metrica_pyme")):
            con_ella = [l for l in lineas if l.startswith(f"   {figura}: ")]
            assert len(con_ella) == 1, figura
            assert con_ella[0] in _bloque(lineas, vista), figura

    def test_con_periodo_las_propias_van_con_las_del_periodo(self, sembrada_cpv):
        # Enero: 9301, 9302, 9303/1, 9303/2 y 9307, todos con CPV legible.
        bloque = _bloque(_informe_cpv(sembrada_cpv, metricas.leer_periodo(["2025-01"])),
                         "v_metrica_cpv")
        inicio = bloque.index(f"compañeras [contratos] {NOTA_DEL_PERIODO}:")
        del_periodo = list(takewhile(lambda l: not l.startswith("compañeras"),
                                     bloque[inicio + 1:]))
        assert ("   lote sin CPV legible: 0/5 = 0.000%  [lotes vigentes, del periodo]"
                in del_periodo)

    def test_las_companeras_propias_son_las_de_la_vista(self, conn):
        # DAb-2: una figura nueva de `v_cobertura_paginas` no puede quedar sin imprimir.
        try:
            figuras = {f for (f,) in conn.execute(
                "SELECT DISTINCT figura FROM v_cobertura_paginas").fetchall()}
        finally:
            conn.rollback()
        assert figuras == {f for fs in metricas.COMPANERAS_PROPIAS.values() for f in fs}


def test_cada_relacion_sale_de_su_migracion():
    # Cada relación de `MIGRACION_DE_RELACION` la crea primero el fichero de su número: si
    # el número estuviera mal, el mensaje mandaría a aplicar una migración que no la trae.
    # Uno posterior puede volver a crearla: una `mv_` no admite `CREATE OR REPLACE`.
    # A6: `v_retraso_convocante` (`0038`) se crea con su lista de columnas, y
    # A2b+A3b (`0039`) las cinco de las páginas, con o sin ella.
    assert migraciones.MIGRACION_DE_RELACION == {
        **dict.fromkeys(VISTAS_DE_A5, "0035"), "v_retraso_convocante": "0038",
        **dict.fromkeys(("v_cpv_anuncio", "v_adjudicacion_pyme", "v_cobertura_paginas",
                         "v_metrica_cpv", "v_metrica_pyme"), "0039"),
        **dict.fromkeys(("mv_cobertura", "mv_cobertura_paginas",
                         *("mv_" + v.removeprefix("v_") for v in metricas.VISTAS)), "0048")}
    ficheros = sorted(Path(DIRECTORIO_POR_DEFECTO).glob("*.sql"))
    for relacion, numero in migraciones.MIGRACION_DE_RELACION.items():
        crean = [f.name[:4] for f in ficheros
                 if re.search(rf"CREATE (?:MATERIALIZED )?VIEW {relacion} (?:AS|\()", f.read_text(encoding="utf-8"))]
        assert crean[:1] == [numero], relacion
