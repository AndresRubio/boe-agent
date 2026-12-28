"""Una base migrada, sembrada y con los roles de la demo, y la app sobre ella."""

from decimal import Decimal
from html.parser import HTMLParser

import pytest
from fastapi.testclient import TestClient

from boe_agent.db.convocantes import proyectar_convocantes
from boe_agent.db.organos import proyectar_organos
from boe_agent.pregunta import esquema
from boe_agent.web.app import Configuracion, crear_app
from tests.apoyo.base_demo import aplicar_roles, dsn_de_rol
from tests.apoyo.cifras_guardadas import recalcular
from tests.db.test_metricas import _g
from tests.db.test_vistas import (
    _sembrar_concesiones, _sembrar_contratos, _sembrar_entidad, _sembrar_ventana_barrida,
)

#: Un contrato de un adjudicatario con forma de persona física (DW-11).
DNI = "12345678Z"


@pytest.fixture
def demo(conexion_migrada, dsn_contenedor):
    conn = conexion_migrada
    _sembrar_entidad(conn, "Q2866001G", "CRUZ ROJA ESPAÑOLA", "sin_clasificar")
    _sembrar_concesiones(conn, [_g(1), _g(2, ayuda_equivalente=Decimal("50.00"))])
    _sembrar_contratos(conn, [
        {},
        {"documento_id": "BOE-B-2025-9001", "nif_adjudicatario": DNI,
         "adjudicatario_raw": "PERSONA FISICA DE PRUEBA"},
    ])
    # Una ventana barrida: sin ella `v_cobertura` no tiene filas de periodo y `/` sale vacía.
    _sembrar_ventana_barrida(conn, "2025-01-15", "2025-01-20 06:00:00+00")
    # Una segunda entidad que casa con "cruz": `/ficha?q=cruz` da candidatas.
    _sembrar_entidad(conn, "G28197564", "CRUZ BLANCA DE PRUEBA", "sin_clasificar")
    # La proyección de órganos: el órgano del contrato sembrado (`Q2826000H`) es el
    # que la app lee para no enlazarlo (DW-17).
    proyectar_organos(conn)
    # Y la de convocantes: sin ella las dos concesiones no tienen convocante y
    # `/retrasos` no pinta ninguna fila por convocante (A6).
    proyectar_convocantes(conn)
    conn.commit()
    # `/metricas` y `/cobertura` leen sin periodo las cifras guardadas de la siembra.
    recalcular(conn)
    aplicar_roles(conn)
    base = conn.info.dbname
    dsn_paginas = dsn_de_rol(dsn_contenedor, base, esquema.ROL_PAGINAS)
    dsn_chat = dsn_de_rol(dsn_contenedor, base, esquema.ROL_CHAT)
    app = crear_app(Configuracion(dsn_paginas=dsn_paginas, dsn_chat=dsn_chat))
    return {"admin": conn, "dsn_paginas": dsn_paginas, "dsn_chat": dsn_chat,
            "cliente": TestClient(app)}


#: Los elementos HTML sin etiqueta de cierre: no abren nivel dentro de una línea.
_VACIOS = frozenset({
    "area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta",
    "source", "track", "wbr",
})


class _Lineas(HTMLParser):
    """El texto de cada elemento `class="ln"`, con todos sus descendientes,
    en el orden del documento (diseño de la interfaz §1, §4)."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.lineas: list[str] = []
        self._pila: list[bool] = []  # por cada elemento abierto: ¿abre una línea?
        self._dentro = 0

    def handle_starttag(self, tag, attrs):
        if tag in _VACIOS:
            return
        es_linea = "ln" in (dict(attrs).get("class") or "").split()
        if es_linea:
            assert self._dentro == 0, "una línea dentro de otra"
            self.lineas.append("")
            self._dentro += 1
        self._pila.append(es_linea)

    def handle_endtag(self, tag):
        if tag in _VACIOS:
            return
        assert self._pila, f"</{tag}> sin abrir"
        if self._pila.pop():
            self._dentro -= 1

    def handle_data(self, data):
        if self._dentro:
            self.lineas[-1] += data


def lineas_de(html: str) -> list[str]:
    """El texto exacto de cada elemento `class="ln"` de una página, en orden:
    sus descendientes incluidos (los separadores ocultos también) y
    desescapado. Una página sin líneas da `[]`.

    Por qué un analizador y no una expresión regular: una línea lleva
    etiquetas anidadas (enlaces, partes, celdas) y la que la cierra es la de
    su mismo nivel, no la primera que aparezca."""
    lector = _Lineas()
    lector.feed(html)
    lector.close()
    assert lector._dentro == 0, "una línea sin cerrar"
    return lector.lineas


def partido(lineas: list[str]) -> list[str]:
    """Como en `tests/comandos/test_lineas.py`: un aviso de varias líneas sale como varias."""
    return [trozo for linea in lineas for trozo in linea.split("\n")]
