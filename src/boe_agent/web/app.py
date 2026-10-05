"""La demo: las páginas de sólo lectura y, desde la tarea 11, el chat
(diseño 2026-10-01-demo-web §4, §5).

Capa `web/`, a la altura de `comandos/`: importa `db/`, `dominio/`,
`pregunta/` y los lectores y constructores de líneas de `comandos/`; nada
la importa. Cada página abre su conexión como `boe_demo_paginas` y la
cierra al acabar: ninguna conexión se comparte entre peticiones (§3, 4).
Los endpoints son `def` y no `async def` (AGENTS.md: sin async); FastAPI
los corre en su pool de hilos.

Invariante: una página pinta las líneas que imprime su comando, ni una más
ni una menos (§4.1).
"""

from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

import psycopg
from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse
from fastapi.templating import Jinja2Templates

from boe_agent.comandos import cobertura, retrasos
from boe_agent.db import ficha as db_ficha
from boe_agent.db.conexion import conectar
from boe_agent.db.migraciones import EsquemaIncompleto
from boe_agent.web import enlaces

PLANTILLAS = Jinja2Templates(directory=str(Path(__file__).parent / "plantillas"))
PLANTILLAS.env.filters["enlazar"] = enlaces.enlazar
PLANTILLAS.env.filters["chat"] = enlaces.para_el_chat


@dataclass(frozen=True)
class Configuracion:
    """Lo que la app necesita, leído del entorno por `comandos/web.py`."""

    dsn_paginas: str
    dsn_chat: str


def crear_app(config: Configuracion) -> FastAPI:
    """La app con sus rutas. No conecta hasta la primera petición."""
    app = FastAPI(title="boe-agent · demo", docs_url=None, redoc_url=None, openapi_url=None)

    @contextmanager
    def conexion():
        conn = conectar(config.dsn_paginas)
        try:
            yield conn
        finally:
            conn.close()

    def pagina(request, titulo, lineas, *, formulario=None, valor="", estado=200):
        return PLANTILLAS.TemplateResponse(
            request,
            "lineas.html",
            {"titulo": titulo, "lineas": lineas, "formulario": formulario, "valor": valor},
            status_code=estado,
        )

    @app.exception_handler(EsquemaIncompleto)
    def esquema_incompleto(request: Request, exc: EsquemaIncompleto):
        return pagina(request, "a la copia le falta esquema", [str(exc)], estado=503)

    @app.exception_handler(psycopg.OperationalError)
    def base_sin_respuesta(request: Request, exc: psycopg.OperationalError):
        # Sólo el nombre de la clase: el mensaje puede llevar el DSN o datos.
        # Cubre la copia parada o inalcanzable y `QueryCanceled` (el
        # `statement_timeout` de 30 s de las páginas).
        return pagina(
            request, "la base de la demo no responde", [type(exc).__name__], estado=503)

    @app.get("/", response_class=HTMLResponse)
    def inicio(request: Request):
        with conexion() as conn:
            filas = cobertura.leer_cobertura(conn)
        periodo = [fila for fila in filas if fila[1] in db_ficha.FIGURAS_DE_PERIODO]
        return pagina(request, "qué hay cargado", cobertura.lineas(periodo))

    @app.get("/cobertura", response_class=HTMLResponse)
    def pagina_cobertura(request: Request):
        with conexion() as conn:
            filas = cobertura.leer_cobertura(conn)
        return pagina(request, "cobertura", cobertura.lineas(filas))

    @app.get("/retrasos", response_class=HTMLResponse)
    def pagina_retrasos(request: Request):
        with conexion() as conn:
            filas = retrasos.leer_retrasos(conn)
        return pagina(request, "retrasos de publicación", retrasos.lineas_retrasos(filas))

    return app
