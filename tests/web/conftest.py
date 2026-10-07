"""Una base migrada, sembrada y con los roles de la demo, y la app sobre ella."""

import html as html_mod
import re
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient

from boe_agent.db.migraciones import DIRECTORIO_POR_DEFECTO, aplicar
from boe_agent.db.organos import proyectar_organos
from boe_agent.pregunta import esquema
from boe_agent.web.app import Configuracion, crear_app
from tests.apoyo.base_demo import aplicar_roles, dsn_de_rol
from tests.db.test_metricas import _g
from tests.db.test_vistas import (
    _sembrar_concesiones, _sembrar_contratos, _sembrar_entidad, _sembrar_ventana_barrida,
)

#: Un contrato de un adjudicatario con forma de persona física (DW-11).
DNI = "12345678Z"


@pytest.fixture
def demo(conexion_bd, dsn_contenedor):
    conn = conexion_bd
    aplicar(conn, DIRECTORIO_POR_DEFECTO)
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
    conn.commit()
    aplicar_roles(conn)
    base = conn.info.dbname
    dsn_paginas = dsn_de_rol(dsn_contenedor, base, esquema.ROL_PAGINAS)
    dsn_chat = dsn_de_rol(dsn_contenedor, base, esquema.ROL_CHAT)
    app = crear_app(Configuracion(dsn_paginas=dsn_paginas, dsn_chat=dsn_chat))
    return {"admin": conn, "dsn_paginas": dsn_paginas, "dsn_chat": dsn_chat,
            "cliente": TestClient(app)}


def lineas_de(html: str) -> list[str]:
    """Las líneas de texto del `<pre class="informe">` de una página, sin
    etiquetas y desescapadas."""
    m = re.search(r'<pre class="informe">(.*?)</pre>', html, re.S)
    assert m is not None, "la página no tiene informe"
    texto = html_mod.unescape(re.sub(r"<[^>]+>", "", m.group(1))).rstrip("\n")
    return texto.split("\n") if texto else []


def partido(lineas: list[str]) -> list[str]:
    """Como en `tests/comandos/test_lineas.py`: un aviso de varias líneas sale como varias."""
    return [trozo for linea in lineas for trozo in linea.split("\n")]
