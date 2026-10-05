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

from boe_agent.comandos import buscar, cobertura, ficha, metricas, retrasos
from boe_agent.db import ficha as db_ficha
from boe_agent.db.conexion import conectar
from boe_agent.db.migraciones import EsquemaIncompleto
from boe_agent.dominio.entrada_ficha import Enmascarado, Nif, Texto, clasificar
from boe_agent.web import enlaces

PLANTILLAS = Jinja2Templates(directory=str(Path(__file__).parent / "plantillas"))
PLANTILLAS.env.filters["enlazar"] = enlaces.enlazar
PLANTILLAS.env.filters["chat"] = enlaces.para_el_chat

#: DW-11 (el dueño, 2026-10-02): una demo en pantalla no hace fichas de personas.
MENSAJE_PERSONA = "la demo no muestra fichas de personas físicas"


def _es_de_persona(clave: str) -> bool:
    """`True` si `clave` (`nif:X`) es la de una persona física. Una clave
    `idp:N` no lleva NIF y no lo es."""
    # Una clave con `*` sería un NIF enmascarado: no llega a ficha aunque hoy
    # ninguna se resuelva así (la 0029 les deja la clave en NULL).
    return clave.startswith("nif:") and (
        "*" in clave or enlaces.es_nif_de_persona(clave[4:]))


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

    @app.exception_handler(psycopg.DataError)
    def entrada_no_valida(request: Request, exc: psycopg.DataError):
        # Lo que Postgres no acepta como texto (un NUL en `q`): culpa de la
        # entrada, no de la base. Sólo la clase, por lo mismo que arriba.
        return pagina(request, "la entrada no es válida", [type(exc).__name__], estado=400)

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

    @app.get("/metricas", response_class=HTMLResponse)
    def pagina_metricas(request: Request):
        try:
            medidas = metricas.medidas()
        except metricas.MedidaImposible as exc:
            return pagina(request, "métricas", [str(exc)], estado=503)
        with conexion() as conn:
            filas, companeras = metricas.leer_metricas(conn)
        return pagina(request, "métricas", metricas.lineas_informe(filas, companeras, medidas))

    @app.get("/buscar", response_class=HTMLResponse)
    def pagina_buscar(request: Request, q: str = ""):
        texto = q.strip()
        if not texto:
            return pagina(request, "buscar", [], formulario="buscar")
        with conexion() as conn:
            resultados = buscar.leer_busqueda(conn, texto)
        return pagina(
            request, "buscar", buscar.lineas_busqueda(texto, resultados),
            formulario="buscar", valor=texto)

    def lineas_de_ficha(texto: str) -> list[str]:
        """Lo que `comandos.ficha` imprimiría para `texto`, salvo las dos
        negativas de la demo: lo enmascarado (como el comando, antes de
        conectar) y un NIF de persona física, tecleado o resuelto (DW-11).

        Por qué `Texto` para `LANZAROTE`: `clasificar` lo da por `Nif` (las
        formas K, L y M aceptan cuerpos sin dígitos); sin dígito no es una
        persona ni un NIF, y se busca como un nombre (A1)."""
        entrada = clasificar(texto)
        if isinstance(entrada, Enmascarado):
            return [ficha.MENSAJE_ENMASCARADO]
        if isinstance(entrada, Nif):
            if enlaces.es_nif_de_persona(entrada.valor):
                return [MENSAJE_PERSONA]
            if not enlaces.es_enlazable(entrada.valor):
                entrada = Texto(texto)
        with conexion() as conn:
            resolucion = db_ficha.resolver(conn, entrada)
            leida = None
            if isinstance(resolucion, db_ficha.Unica):
                if _es_de_persona(resolucion.clave):
                    return [MENSAJE_PERSONA]
                leida = db_ficha.leer_ficha(
                    conn, resolucion.clave, tablas=ficha.TABLAS_EXIGIDAS)
        lineas, _codigo = ficha.lineas_salida(texto, resolucion, leida)
        return lineas

    @app.get("/ficha/{nif}", response_class=HTMLResponse)
    def ficha_por_nif(request: Request, nif: str):
        texto = nif.strip()
        if not texto:  # `clasificar` lanza con una entrada vacía
            return pagina(request, "ficha", [], formulario="ficha")
        return pagina(
            request, "ficha", lineas_de_ficha(texto), formulario="ficha", valor=texto)

    @app.get("/ficha", response_class=HTMLResponse)
    def ficha_por_texto(request: Request, q: str = ""):
        texto = q.strip()
        if not texto:
            return pagina(request, "ficha", [], formulario="ficha")
        return pagina(
            request, "ficha", lineas_de_ficha(texto), formulario="ficha", valor=texto)

    return app
