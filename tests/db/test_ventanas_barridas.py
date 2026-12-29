"""`v_ventanas_barridas` cuenta un día sólo si su recorte de L0 cuadra
(`migraciones/0045_ventanas_que_cuadran.sql`, ALM-1 de la revisión local del
2026-11-13).

`guardar_pagina` confirma cada página por separado, así que un recorrido que se
corta a medio día deja en L0 sus primeras páginas. Hasta `0045` la vista contaba
ese día como barrido, y `ventanas del mes barridas` decía 28/28 de un febrero al
que le faltaba medio día mientras `leer_ventana` se negaba a leerlo. Aquí se fija
lo que `0045` promete:

- febrero de 2025 con 27 días enteros y el 14 con la página 0 de 2 da 27/28, y
  28/28 en cuanto se guarda la página 1;
- cada forma de no cuadrar de `tests/db/test_cobertura_recorte.py` deja la ventana
  fuera de la cuenta, en los mismos casos en que `paginas_redactadas.cobertura`
  se niega a declararla, y la ventana de control cuenta;
- `v_cobertura`, que ahora lee el recorte de `v_recorte_l0`, da las filas del
  cuerpo de `0043` creado como vista temporal: sobre la siembra de
  `tests/db/test_cobertura_periodo.py` con cada periodo de
  `test_cobertura_barata.py`, y sobre cada forma de no cuadrar.
"""

from __future__ import annotations

from collections import Counter
from datetime import date, timedelta
from decimal import Decimal

import pytest

from boe_agent.db import paginas_redactadas
from boe_agent.db.paginas_redactadas import (
    CoberturaIrreconciliable,
    cobertura,
    guardar_pagina,
    leer_ventana,
)
from boe_agent.fuentes import bdns
from tests.apoyo.migracion_texto import RAIZ, cuerpo_de_vista
from tests.db.test_cobertura_barata import PERIODOS
from tests.db.test_cobertura_periodo import (  # noqa: F401 -- `sembrada` y `con_un_contrato_sin_anuncio` son fixtures
    CONSULTA_TEXTO,
    con_un_contrato_sin_anuncio,
    sembrada,
)
from tests.db.test_cobertura_recorte import FORMAS_DE_NO_CUADRAR, _recoger
from tests.apoyo.periodo import leer_con_periodo

pytestmark = pytest.mark.db

SOURCE_URL = "https://www.infosubvenciones.es/bdnstrans/api/concesiones/busqueda"
CORTADO = "2025-02-14"


def _guardar(conn, ventana: str, pagina: int, total: int) -> None:
    """Una página de dos organizaciones a `page_size=2`, con ids propios de la
    ventana y de la página."""
    base = int(ventana.replace("-", "")) * 10 + pagina * 2
    guardar_pagina(
        conn,
        fuente=paginas_redactadas.FUENTE_BDNS,
        endpoint=bdns.ENDPOINT_CONCESIONES,
        ventana=ventana,
        page_size=2,
        pagina=pagina,
        total_elements=total,
        registros=[
            {"id": base, "beneficiario": "A28000000 ORG UNO", "importe": 10.5},
            {"id": base + 1, "beneficiario": "B28000001 ORG DOS", "importe": 20.0},
        ],
        descartados=0,
        source_url=SOURCE_URL,
    )


def _barridas(conn, mes: str) -> tuple:
    """`(numerador, denominador)` de `ventanas del mes barridas` en `v_cobertura`
    para `mes`, que tiene que coincidir con la fila de `v_ventanas_barridas`."""
    (fila,) = conn.execute(
        "SELECT numerador, denominador FROM v_cobertura"
        " WHERE libro = 'concesiones' AND figura = 'ventanas del mes barridas'"
        "   AND ventana = %s",
        (mes,),
    ).fetchall()
    directa = conn.execute(
        "SELECT ventanas_barridas, dias_del_mes FROM v_ventanas_barridas WHERE mes = %s",
        (mes,),
    ).fetchall()
    assert directa == [tuple(int(cifra) for cifra in fila)]
    return fila


def _crear_la_de_0043(conn) -> None:
    """`v_cobertura_0043`: el cuerpo de `0043` como vista temporal de la sesión."""
    texto = (RAIZ / "migraciones" / "0043_recorte_de_l0.sql").read_text(encoding="utf-8")
    conn.execute(f"CREATE TEMP VIEW v_cobertura_0043 {cuerpo_de_vista(texto, 'v_cobertura')}")
    conn.commit()


def _las_mismas_filas_que_0043(conn, periodo=None) -> None:
    _crear_la_de_0043(conn)
    antes = Counter(leer_con_periodo(conn, CONSULTA_TEXTO.format("v_cobertura_0043"), periodo))
    despues = Counter(leer_con_periodo(conn, CONSULTA_TEXTO.format("v_cobertura"), periodo))
    assert antes, "la siembra no da ninguna fila"
    assert despues == antes, f"sobran {dict(despues - antes)}, faltan {dict(antes - despues)}"


@pytest.mark.parametrize("periodo", PERIODOS, ids=str)
def test_v_cobertura_da_las_filas_de_0043(con_un_contrato_sin_anuncio, periodo):
    _las_mismas_filas_que_0043(con_un_contrato_sin_anuncio, PERIODOS[periodo])


@pytest.fixture
def febrero_con_un_dia_cortado(conexion_migrada):
    """Febrero de 2025: 27 días de 2 registros en una página, y el 14, que
    declara 4, sólo con su página 0."""
    conn = conexion_migrada
    dia = date(2025, 2, 1)
    while dia.month == 2:
        if dia.isoformat() == CORTADO:
            _guardar(conn, CORTADO, 0, total=4)
        else:
            _guardar(conn, dia.isoformat(), 0, total=2)
        dia += timedelta(days=1)
    return conn


class TestUnDiaCortado:
    def test_la_lectura_del_codigo_se_niega(self, febrero_con_un_dia_cortado):
        """La premisa: el día cortado es uno que la proyección rechaza."""
        with pytest.raises(CoberturaIrreconciliable):
            leer_ventana(febrero_con_un_dia_cortado, ventana=CORTADO)

    def test_no_cuenta_como_barrido(self, febrero_con_un_dia_cortado):
        assert _barridas(febrero_con_un_dia_cortado, "2025-02") == (Decimal(27), Decimal(28))

    def test_cuenta_en_cuanto_se_completa(self, febrero_con_un_dia_cortado):
        _guardar(febrero_con_un_dia_cortado, CORTADO, 1, total=4)
        assert _barridas(febrero_con_un_dia_cortado, "2025-02") == (Decimal(28), Decimal(28))


class TestCadaFormaDeNoCuadrar:
    """La regla de la vista y la de `paginas_redactadas.cobertura` sobre las mismas
    ventanas: la que el código se niega a declarar no cuenta, y la de control sí."""

    @pytest.fixture(params=FORMAS_DE_NO_CUADRAR, ids=str)
    def con_una_que_no_cuadra(self, request, conexion_migrada):
        conn = conexion_migrada
        observaciones, _suma = FORMAS_DE_NO_CUADRAR[request.param]
        for pagina, registros, total, instante in observaciones:
            _recoger(conn, "2025-03-01", instante, registros=registros, total=total,
                     pagina=pagina)
        _recoger(conn, "2025-03-02", "2026-09-14 10:00+00", registros=2, total=2)
        return conn

    def test_solo_cuenta_la_de_control(self, con_una_que_no_cuadra):
        with pytest.raises(CoberturaIrreconciliable):
            cobertura(con_una_que_no_cuadra, ventana="2025-03-01")
        assert cobertura(con_una_que_no_cuadra, ventana="2025-03-02")["registros"] == 2
        assert _barridas(con_una_que_no_cuadra, "2025-03") == (Decimal(1), Decimal(31))

    def test_v_cobertura_da_las_filas_de_0043(self, con_una_que_no_cuadra):
        _las_mismas_filas_que_0043(con_una_que_no_cuadra)
