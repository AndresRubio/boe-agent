"""Servidor de fixtures para `concesiones/busqueda`.

Sirve la fixture del día 2026-09-03 (`tests/fixtures/concesiones_2026-09-03.json`)
paginándola según el `page`/`pageSize` que pida el cliente, y montando el
sobre paginado real de BDNS (`content`, `totalElements`, `totalPages`,
`last`, `number`, `size`, `advertencia`).

Pagina de verdad en vez de devolver siempre el mismo cuerpo: una
paginación que pidiera dos veces la página 0, o que se detuviera en la
primera, pasaría inadvertida contra un servidor que ignora `page`.

Vive en su propio módulo, y no dentro de un `test_*.py`, porque lo usan
dos ficheros de test -- el de la fuente y el del almacén L0 -- y el
troceado en páginas es justo el contrato que los dos comprueban: dos
copias podrían divergir sin que nada lo notase.

Los 309 registros con `beneficiario` que empieza por `*` son sintéticos.
Ver `tests/fixtures/README.md`.
"""

import json
from datetime import date
from pathlib import Path

import httpx

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"

#: El día capturado, en los dos formatos que conviven: ISO para la ventana
#: que se guarda en L0, dd/mm/yyyy para la petición a BDNS.
DIA = date(2026, 9, 3)
DIA_BDNS = "03/09/2026"

#: Medidos sobre la fixture el 2026-09-12. Son las cifras que hacen
#: falsificables los criterios de la unidad 2: un filtro que no filtre
#: no puede producir 291, y un contador de descartes que devuelva 0 no
#: puede producir 309.
TOTAL = 600
ORGANIZACIONES = 291
PERSONAS_FISICAS = 309

#: Descartes por página con pageSize=200, tal y como salieron de la
#: descarga real: 95 + 85 + 129 = 309. Que el reparto por página sea el
#: real, y no tres tercios iguales, es lo que hace que la suma pruebe algo.
DESCARTES_POR_PAGINA_200 = (95, 85, 129)
SUPERVIVIENTES_POR_PAGINA_200 = (105, 115, 71)

ADVERTENCIA = (
    "Los datos son de naturaleza dinámica y están sometidos a correcciones."
)


def documento() -> dict:
    return json.loads(
        (FIXTURES / "concesiones_2026-09-03.json").read_text(encoding="utf-8")
    )


def registros_del_dia() -> list[dict]:
    """Copia fresca de los 600 registros, en el orden en que los devolvió
    el servidor. Fresca porque algunos tests los mutan."""
    return documento()["registros"]


def sobre(registros: list[dict], *, pagina: int, page_size: int) -> dict:
    """El sobre paginado que devolvería BDNS para esa página."""
    trozo = registros[pagina * page_size : (pagina + 1) * page_size]
    total_paginas = max(1, -(-len(registros) // page_size))
    return {
        "content": trozo,
        "totalElements": len(registros),
        "totalPages": total_paginas,
        "last": pagina >= total_paginas - 1,
        "number": pagina,
        "size": page_size,
        "advertencia": ADVERTENCIA,
    }


def servidor(registros: list[dict] | None = None, *, pedidas: list | None = None,
             alterar=None):
    """Handler para `httpx.MockTransport`.

    `pedidas` recoge, si se pasa, los `(page, pageSize)` solicitados: sirve
    para comprobar que se pide cada página una sola vez y en orden.

    `alterar(numero, sobre) -> sobre | httpx.Response` permite a un test
    inyectar un fallo en una página concreta (truncarla, cambiarle el
    `totalElements`, devolver HTML del WAF) sin reescribir el servidor.
    """
    if registros is None:
        registros = registros_del_dia()

    def handler(request: httpx.Request) -> httpx.Response:
        params = request.url.params
        pagina = int(params.get("page", 0))
        page_size = int(params.get("pageSize", 20))
        if pedidas is not None:
            pedidas.append((pagina, page_size))
        cuerpo = sobre(registros, pagina=pagina, page_size=page_size)
        if alterar is not None:
            cuerpo = alterar(pagina, cuerpo)
            if isinstance(cuerpo, httpx.Response):
                return cuerpo
        return httpx.Response(
            200,
            content=json.dumps(cuerpo, ensure_ascii=False).encode("utf-8"),
            headers={"Content-Type": "application/json"},
        )

    return handler
