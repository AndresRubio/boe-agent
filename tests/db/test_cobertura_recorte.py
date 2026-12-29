"""`v_cobertura` sobre el mismo recorte de L0 que el código
(`migraciones/0043_recorte_de_l0.sql`, R-2, diseño B6 §2.5).

`0040` leía el recorte vigente de L0 con una copia de sus dos primeros pasos y
sin el tercero: no cortaba donde acaba el día ni miraba que las páginas
declararan un solo total y sumaran hasta él. `0043` lo calcula una vez
(`recorte_l0`) con la regla de `paginas_redactadas._recorte_vigente`. Aquí se
fija lo que su cabecera promete:

- sobre la siembra de `tests/db/test_cobertura_periodo.py`, el cuerpo de `0040`,
  creado como vista temporal, y la vista viva dan las mismas filas como texto,
  sin periodo y con cada periodo de `test_cobertura_barata.py`. Sólo difiere,
  a propósito, la `poblacion` de `ventanas de L0 sin reflejo en L1`, que ahora
  dice qué pasa con una ventana que no cuadra;
- un día que perdió una página (600 registros a `page_size=200` que encogen a
  380) se lee como reflejado y su fila de `descartes de L0` es la de
  `paginas_redactadas.cobertura`, sin la página vieja que sigue en L0;
- una ventana cuyo recorte no cuadra cuenta en el numerador de `ventanas de L0
  sin reflejo en L1` aunque L1 tenga tantos registros como suma L0, y
  `paginas_redactadas.cobertura` se niega a declararla. Cada forma de no
  cuadrar tiene su caso: dos totales, una suma corta, una observación más allá
  de su final, una página anterior al último cambio de total (un día que
  encoge y vuelve a crecer con el recorrido cortado, N-2 de la revisión de
  puerta) y un recorte vacío.

Las lecturas de la primera prueba van cada una en su propia transacción,
deshecha al final (`leer_con_periodo` de `tests/db/test_periodo.py`).
"""

from __future__ import annotations

from collections import Counter

import pytest

from boe_agent.db import paginas_redactadas
from boe_agent.db.paginas_redactadas import CoberturaIrreconciliable, cobertura
from boe_agent.comandos.ingesta_de_un_dia import ingerir_dia
from boe_agent.comandos.proyeccion import proyectar_ventana
from tests.apoyo import servidor_concesiones
from tests.apoyo.migracion_texto import RAIZ, cuerpo_de_vista
from tests.db.test_cobertura_barata import PERIODOS
from tests.db.test_cobertura_periodo import (  # noqa: F401 -- `sembrada` y `con_un_contrato_sin_anuncio` son fixtures
    CONSULTA_TEXTO,
    FIGURA_REFLEJO,
    con_la_poblacion_de_0043,
    con_un_contrato_sin_anuncio,
    sembrada,
)
from tests.db.test_vistas import _sembrar_concesiones, _sembrar_recogida
from tests.fuentes.test_bdns import cliente_con
from tests.apoyo.periodo import leer_con_periodo
from tests.apoyo.dia_en_l0 import cargar_taxonomia_instrumentos

pytestmark = pytest.mark.db

VENTANA = servidor_concesiones.DIA.isoformat()


def _crear_la_de_0040(conn) -> None:
    """`v_cobertura_0040`: el cuerpo de `0040` como vista temporal de la sesión."""
    texto = (RAIZ / "migraciones" / "0040_cobertura_barata.sql").read_text(encoding="utf-8")
    conn.execute(f"CREATE TEMP VIEW v_cobertura_0040 {cuerpo_de_vista(texto, 'v_cobertura')}")
    conn.commit()


@pytest.mark.parametrize("periodo", PERIODOS, ids=str)
def test_las_filas_de_0040_salvo_la_poblacion_del_reflejo(con_un_contrato_sin_anuncio, periodo):
    conn = con_un_contrato_sin_anuncio
    _crear_la_de_0040(conn)
    antes = leer_con_periodo(conn, CONSULTA_TEXTO.format("v_cobertura_0040"), PERIODOS[periodo])
    despues = leer_con_periodo(conn, CONSULTA_TEXTO.format("v_cobertura"), PERIODOS[periodo])
    assert antes, "la siembra no da ninguna fila"
    esperadas = Counter(con_la_poblacion_de_0043(antes))
    assert Counter(despues) == esperadas, (
        f"sobran {dict(Counter(despues) - esperadas)}, faltan {dict(esperadas - Counter(despues))}")


def _fila(conn, figura: str, ventana: str | None) -> tuple | None:
    """`(numerador, denominador)` de la fila de `figura` de `v_cobertura`, o
    `None` si esa ventana no tiene fila."""
    filas = conn.execute(
        "SELECT numerador, denominador FROM v_cobertura"
        " WHERE libro = 'concesiones' AND figura = %s AND ventana IS NOT DISTINCT FROM %s",
        (figura, ventana),
    ).fetchall()
    assert len(filas) <= 1, filas
    return filas[0] if filas else None


class TestUnDiaQuePerdioUnaPagina:
    """600 registros a `page_size=200` (tres páginas) encogen a 380 (dos): la
    página 2 vieja sigue en L0 declarando 600 y el código ya no la lee
    (diseño B6 §2.1). Se proyecta una sola vez, después del encogimiento, así
    que L1 empieza vacía y ninguna guarda de lápidas interviene."""

    @pytest.fixture
    def encogido(self, conexion_migrada):
        conn = conexion_migrada
        with cliente_con(servidor_concesiones.servidor()) as cliente:
            ingerir_dia(conn, cliente, servidor_concesiones.DIA, page_size=200)
        with cliente_con(servidor_concesiones.servidor(
                servidor_concesiones.registros_del_dia()[:380])) as cliente:
            ingerir_dia(conn, cliente, servidor_concesiones.DIA, page_size=200)
        cargar_taxonomia_instrumentos(conn)
        proyectar_ventana(conn, ventana=VENTANA)
        return conn

    def test_la_pagina_vieja_sigue_en_l0_y_el_codigo_no_la_lee(self, encogido):
        """La premisa: si la página 2 no estuviera, los tests de abajo no
        probarían nada."""
        vieja = encogido.execute(
            "SELECT total_elements FROM l0_paginas WHERE ventana = %s AND pagina = 2",
            (VENTANA,)).fetchall()
        assert vieja == [(servidor_concesiones.TOTAL,)]
        assert cobertura(encogido, ventana=VENTANA)["paginas"] == 2

    def test_cuenta_como_reflejado(self, encogido):
        assert _fila(encogido, FIGURA_REFLEJO, None) == (0, 1)

    def test_sus_descartes_son_los_de_la_cobertura_del_codigo(self, encogido):
        esperada = cobertura(encogido, ventana=VENTANA)
        assert esperada["recibidos"] == 380
        assert _fila(encogido, "descartes de L0", VENTANA) == (
            esperada["descartados"], esperada["recibidos"])
        # La fila global es la de esta única ventana.
        assert _fila(encogido, "descartes de L0", None) == (
            esperada["descartados"], esperada["recibidos"])


def _recoger(conn, ventana: str, fetched_at: str, *, registros: int, total: int,
             pagina: int = 0, page_size: int = 2) -> None:
    _sembrar_recogida(conn, ventana, fetched_at=fetched_at, registros=registros,
                      descartados=0, total_elements=total, pagina=pagina,
                      page_size=page_size)


def _en_l1(conn, ventana: str, cuantas: int, *, desde: int) -> None:
    """`cuantas` concesiones vigentes en `ventana`, con ids a partir de `desde`:
    lo que hace que, comparando sólo cuentas, la ventana parezca reflejada."""
    _sembrar_concesiones(conn, [
        {"id": desde + i, "cod_concesion": f"R{desde + i}", "fecha_concesion": ventana}
        for i in range(cuantas)])


#: Cada forma de no cuadrar, con las páginas de L0 que la producen. Todas a
#: `page_size=2`. `registros` es lo que suma el recorte, y L1 recibe tantas
#: concesiones, de modo que sin mirar `cuadra` la ventana parecería reflejada.
#: `(página, registros, total declarado, instante)` por observación.
FORMAS_DE_NO_CUADRAR = {
    # Un total distinto entre las páginas del recorte, con la suma en su sitio:
    # la página 1, vieja, declara 5; la 0, nueva, declara 4 y 2 + 2 suman 4.
    "dos totales": ([(1, 2, 5, "2026-09-14 10:00+00"), (0, 2, 4, "2026-09-14 11:00+00")], 4),
    # Un recorrido interrumpido: el total es el mismo y la suma se queda corta.
    "suma corta": ([(0, 2, 4, "2026-09-14 10:00+00")], 2),
    # La observación más nueva, la página 1, empieza en el registro 2 de un día
    # que declara 2. Sin mirarlo, el recorte (la página 0) cuadra solo: 2 = 2.
    "pagina mas alla de su final": (
        [(0, 2, 2, "2026-09-14 10:00+00"), (1, 1, 2, "2026-09-14 11:00+00")], 2),
    # Un día de 4 que encoge a 2 y vuelve a 4 con un recorrido cortado tras la
    # página 0: la página 1 es de antes del encogimiento (las 11:00 declaran 2).
    # Un solo total y 2 + 2 = 4, así que sin mirar el último cambio de total el
    # recorte cuadraría con una página que el recorrido vigente no alcanzó
    # (diseño B6 §2.1, la revisión de puerta, N-2).
    "pagina anterior al ultimo cambio de total": (
        [(0, 2, 4, "2026-09-14 10:00+00"), (1, 2, 4, "2026-09-14 10:00+00"),
         (0, 2, 2, "2026-09-14 11:00+00"), (0, 2, 4, "2026-09-14 12:00+00")], 4),
}


class TestUnaVentanaQueNoCuadra:
    """El recorte de la ventana no cuadra: L0 no puede declarar cuántos
    registros tiene, así que cuenta como sin reflejo aunque L1 tenga tantos
    como suma el recorte (diseño B6 §2.5, DB6-8). `cobertura` del código se
    niega en los mismos casos."""

    @pytest.fixture(params=FORMAS_DE_NO_CUADRAR, ids=str)
    def con_una_que_no_cuadra(self, request, conexion_migrada):
        """La ventana que no cuadra y una de control que sí, las dos con L1 al
        nivel de lo que suma su recorte."""
        conn = conexion_migrada
        observaciones, suma = FORMAS_DE_NO_CUADRAR[request.param]
        for pagina, registros, total, instante in observaciones:
            _recoger(conn, "2025-03-01", instante, registros=registros, total=total,
                     pagina=pagina)
        _en_l1(conn, "2025-03-01", suma, desde=910_000)
        # Control: una página, 2 de 2.
        _recoger(conn, "2025-03-02", "2026-09-14 10:00+00", registros=2, total=2)
        _en_l1(conn, "2025-03-02", 2, desde=920_000)
        return conn

    def test_cuenta_en_el_numerador(self, con_una_que_no_cuadra):
        assert _fila(con_una_que_no_cuadra, FIGURA_REFLEJO, None) == (1, 2)

    def test_la_cobertura_del_codigo_se_niega(self, con_una_que_no_cuadra):
        with pytest.raises(CoberturaIrreconciliable):
            cobertura(con_una_que_no_cuadra, ventana="2025-03-01")
        assert cobertura(con_una_que_no_cuadra, ventana="2025-03-02")["registros"] == 2

    def test_la_de_control_da_los_mismos_descartes_que_el_codigo(self, con_una_que_no_cuadra):
        esperada = cobertura(con_una_que_no_cuadra, ventana="2025-03-02")
        assert _fila(con_una_que_no_cuadra, "descartes de L0", "2025-03-02") == (
            esperada["descartados"], esperada["recibidos"])


class TestUnDiaQueRegresaAlTotalViejo:
    """El control de la forma `pagina anterior al ultimo cambio de total`: el
    mismo día, pero con el recorrido completo (la página 1 vuelve a observarse
    después del encogimiento). Cuadra y no cuenta en el numerador, y
    `paginas_redactadas.cobertura` lo declara: la regla no puede negar un día que
    sí se recorrió entero."""

    @pytest.fixture
    def recorrido_entero(self, conexion_migrada):
        conn = conexion_migrada
        for pagina, registros, total, instante in (
            (0, 2, 4, "2026-09-14 10:00+00"), (1, 2, 4, "2026-09-14 10:00+00"),
            (0, 2, 2, "2026-09-14 11:00+00"), (0, 2, 4, "2026-09-14 12:00+00"),
            (1, 2, 4, "2026-09-14 12:30+00"),
        ):
            _recoger(conn, "2025-03-01", instante, registros=registros, total=total,
                     pagina=pagina)
        _en_l1(conn, "2025-03-01", 4, desde=910_000)
        return conn

    def test_cuadra_y_no_cuenta_en_el_numerador(self, recorrido_entero):
        assert cobertura(recorrido_entero, ventana="2025-03-01")["recibidos"] == 4
        assert _fila(recorrido_entero, FIGURA_REFLEJO, None) == (0, 1)


class TestUnRecorteVacio:
    """La única observación de la ventana es la página 1 de un día que declara
    2 a `page_size=2`: empieza en el registro 2, más allá de su final, y el
    recorte queda sin páginas. La ventana cuenta, y no sale con una fila de
    descartes que no sabe cuánto suma."""

    @pytest.fixture
    def vacia(self, conexion_migrada):
        conn = conexion_migrada
        _recoger(conn, "2025-03-01", "2026-09-14 10:00+00", registros=1, total=2, pagina=1)
        return conn

    def test_cuenta_en_el_numerador_y_en_el_denominador(self, vacia):
        assert _fila(vacia, FIGURA_REFLEJO, None) == (1, 1)

    def test_no_tiene_fila_propia_de_descartes(self, vacia):
        con_ventana = vacia.execute(
            "SELECT ventana, numerador FROM v_cobertura"
            " WHERE figura = 'descartes de L0' AND ventana IS NOT NULL").fetchall()
        assert con_ventana == []

    def test_no_suma_nada_a_los_descartes_globales(self, vacia):
        assert _fila(vacia, "descartes de L0", None) == (0, 0)

    def test_la_cobertura_del_codigo_se_niega(self, vacia):
        with pytest.raises(CoberturaIrreconciliable, match="más allá de su propio final"):
            paginas_redactadas.cobertura(vacia, ventana="2025-03-01")
