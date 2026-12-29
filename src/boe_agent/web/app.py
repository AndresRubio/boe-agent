"""La demo: las páginas de sólo lectura y el chat
(diseño 2026-10-01-demo-web §4, §5).

Capa `web/`, a la altura de `comandos/`: importa `db/`, `dominio/`,
`pregunta/` y los lectores y constructores de líneas de `comandos/`; nada
la importa. Cada página abre su conexión como `boe_demo_paginas` y la
cierra al acabar: ninguna conexión se comparte entre peticiones (§3, 4).
Los endpoints son `def` (AGENTS.md: sin async); FastAPI los corre en su
pool de hilos.

Invariantes:
- Una página pinta las líneas que imprime su comando, ni una más ni una menos
  (§4.1), con el NIF de cada persona física enmascarado por la regla del
  chat, `enlaces.enmascarar_personas`. El comando lo sigue imprimiendo entero.
- Una persona física no tiene enlace ni ficha.
"""

import json
import logging
import re
import time
from collections.abc import Callable
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from pathlib import Path

import psycopg
from psycopg.conninfo import make_conninfo
from fastapi import Depends, FastAPI, Request
from fastapi.responses import HTMLResponse
from fastapi.templating import Jinja2Templates
from markupsafe import escape
from starlette.exceptions import HTTPException as StarletteHTTPException

from boe_agent.comandos import buscar, cobertura, ficha, metricas, retrasos
from boe_agent.db import corridas
from boe_agent.db import ficha as db_ficha
from boe_agent.db.conexion import conectar
from boe_agent.db.lectura import leer, leer_varias
from boe_agent.db.migraciones import EsquemaIncompleto
from boe_agent.dominio.compromisos import ETIQUETA_COMPROMISOS
from boe_agent.dominio.entrada_ficha import Enmascarado, Nif, Texto, clasificar
from boe_agent.pregunta import coste, esquema, flujo, revision
from boe_agent.web import cupo, enlaces, frescura, maqueta, recarga
from boe_agent.web.cupo import Cupo
from boe_agent.web.forma import formar

PLANTILLAS = Jinja2Templates(directory=str(Path(__file__).parent / "plantillas"))

#: Emite `web.peticion`, `web.error`, `chat.pregunta` y `chat.rechazo` (diseño
#: 2026-10-20-registro). Ninguno lleva la consulta de la URL, la dirección del
#: visitante ni una fila: el chat tapa lo suyo antes de emitirlo.
log = logging.getLogger(__name__)


class Cronometro:
    """Middleware ASGI: emite `web.peticion` por cada petición HTTP, con el
    método, la ruta de la plantilla (`/ficha/{nif}`: un NIF de persona tecleado
    en la URL no llega al registro), el estado y los milisegundos.

    Es `async def` en un proyecto sin async (AGENTS.md) porque el estado de la
    respuesta sólo se ve desde un middleware, y Starlette sólo los llama así."""

    def __init__(self, app) -> None:
        self.app = app

    async def __call__(self, scope, receive, send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        inicio = time.monotonic()
        estado = {"codigo": 500}

        async def enviar(mensaje) -> None:
            if mensaje["type"] == "http.response.start":
                estado["codigo"] = mensaje["status"]
            await send(mensaje)

        try:
            await self.app(scope, receive, enviar)
        finally:
            ruta = scope.get("route")
            codigo = estado["codigo"]
            log.log(logging.ERROR if codigo >= 500 else logging.INFO, "web.peticion",
                    extra={"campos": {
                        "metodo": scope.get("method", ""),
                        "ruta": getattr(ruta, "path", None) or "sin_ruta",
                        "estado": codigo,
                        "ms": round((time.monotonic() - inicio) * 1000)}})


# El conjunto de órganos no tiene valor por defecto y ha de ser un `frozenset`:
# una plantilla que lo olvide (o pase una variable ausente del contexto, un
# `Undefined` que itera como vacío) enlazaría todos los órganos en silencio;
# así falla en las pruebas.
def _conjunto(sin_enlace) -> frozenset[str]:
    if not isinstance(sin_enlace, frozenset):
        raise TypeError(f"sin_enlace ha de ser un frozenset, no {type(sin_enlace).__name__}")
    return sin_enlace


def _filtro_enlazar(texto, sin_enlace):
    """Lo que pinta una parte de una línea: primero se tapan las personas
    físicas y después se enlazan los NIF. Las líneas ya llegan tapadas enteras
    (`_tapadas`): ésta es la segunda capa."""
    return enlaces.para_el_chat(texto, sin_enlace=_conjunto(sin_enlace))


def _filtro_chat(texto, sin_enlace):
    return enlaces.para_el_chat(texto, sin_enlace=_conjunto(sin_enlace))


#: Lo más que una celda del chat enseña en pantalla: una fila puede traer un
#: valor de 1 MB y caben 201 filas bajo los límites del rol.
MAXIMO_DE_CELDA = 500


def _filtro_chat_texto(texto) -> str:
    """Lo que el modelo o Postgres escribieron (el SQL, un error, la salida
    cruda, un aviso), con las personas físicas enmascaradas y nada enlazado.

    El SQL y los mensajes de Postgres repiten datos (`invalid input syntax for
    type integer: "12345678Z"`), y un NIF en una ficha enlazada no tiene
    sentido dentro de un `<pre>`. Jinja lo escapa."""
    return enlaces.enmascarar_personas(texto)


def _filtro_celda(valor, sin_enlace):
    """Una celda del chat: `para_el_chat`, cortada a `MAXIMO_DE_CELDA`
    caracteres con `…`.

    Se corta después de enmascarar y se vuelve a enmascarar: cortar antes
    podría partir un DNI y dejar ocho de sus nueve caracteres a la vista,
    mientras que cortar después sólo parte una máscara (`****5`, nada que
    ocultar). Y un corte puede dejar al final una palabra de nueve caracteres
    que antes era la cabeza de una más larga (`12345678Z999` → `12345678Z`).
    Una celda cortada no se enlaza: lo que queda es el principio de un texto
    largo, no un NIF."""
    conjunto = _conjunto(sin_enlace)
    texto = enlaces.enmascarar_personas(valor)
    if len(texto) <= MAXIMO_DE_CELDA:
        return enlaces.enlazar(texto, sin_enlace=conjunto)
    return escape(enlaces.enmascarar_personas(texto[:MAXIMO_DE_CELDA]) + "…")


PLANTILLAS.env.filters["enlazar"] = _filtro_enlazar
PLANTILLAS.env.filters["chat"] = _filtro_chat
PLANTILLAS.env.filters["chat_texto"] = _filtro_chat_texto
PLANTILLAS.env.filters["celda"] = _filtro_celda

#: Una celda que es una cifra tal cual la imprime el comando (`2010449.44`,
#: `-3`, `100.000%`) o una razón con su cuenta (`top1 = 28223.34/28223.34 =
#: 100.000%`) se alinea a la derecha.
_CIFRA = re.compile(r"^-?[0-9][0-9.,]*%?$")
_RAZON = re.compile(r"^[a-z0-9_]+ = -?[0-9][0-9.,]*/-?[0-9][0-9.,]* = [0-9][0-9.]*%$")


def _es_cifra(texto) -> bool:
    texto = str(texto)
    return bool(_CIFRA.match(texto) or _RAZON.match(texto))


def _cifras_por_columna(celdas) -> frozenset[int]:
    """Los índices de columna en los que todas las celdas de `celdas`, pares
    `(índice, texto)`, son cifras: así se alinea también la cabecera."""
    columnas: dict[int, bool] = {}
    for i, texto in celdas:
        columnas[i] = columnas.get(i, True) and _es_cifra(texto)
    return frozenset(i for i, todas in columnas.items() if todas)


def _columnas_de_cifras(bloque) -> frozenset[int]:
    """Los índices de las columnas de una `tabla` cuyas celdas son todas
    cifras. El índice cuenta los separadores, como la plantilla. Un `-` es el
    hueco que imprime el comando (el NULL del chat): no decide la columna."""
    def celdas():
        for fila in bloque.extra.get("filas", ()):
            i = 0
            for parte in fila.partes:
                if parte.papel == "sep":
                    i += 1
                elif parte.papel == "celda" and parte.texto != "-":
                    yield i, parte.texto
    return _cifras_por_columna(celdas())


def _columnas_de_cifras_del_chat(filas) -> frozenset[int]:
    """Lo mismo para las filas que devuelve una consulta del chat. Un NULL no
    decide: una columna de sumas con huecos sigue siendo de cifras."""
    return _cifras_por_columna(
        (i, valor) for fila in filas for i, valor in enumerate(fila) if valor is not None)


PLANTILLAS.env.globals["columnas_de_cifras"] = _columnas_de_cifras
PLANTILLAS.env.globals["columnas_de_cifras_del_chat"] = _columnas_de_cifras_del_chat
# `base.html` la pone en toda página, así que una página con cifras no puede
# omitirla. Los constructores de líneas de los comandos no la llevan: no sale
# dos veces.
PLANTILLAS.env.globals["etiqueta_compromisos"] = ETIQUETA_COMPROMISOS

#: Cómo se reparten los bloques de cada página en tarjetas (diseño de la
#: interfaz §3).
_TARJETAS = {
    "inicio": maqueta.por_libro,
    "cobertura": maqueta.por_libro,
    "metricas": lambda bloques: maqueta.por_cabecera(bloques, frozenset({"seccion"})),
    "ficha": lambda bloques: maqueta.por_cabecera(bloques, frozenset({"seccion"})),
    "buscar": lambda bloques: maqueta.por_cabecera(bloques, frozenset({"grupo"})),
}


def _tapadas(lineas) -> list[str]:
    """`lineas` con cada persona física enmascarada, línea a línea.

    Tapa la línea entera, y antes de `formar`: `forma` parte una línea en
    piezas por espacios y signos (`## 12345678 Z` da `12345678` y ` Z`), y
    ninguna pieza, sola, es un NIF; tapada entera, la forma con espacio o con
    guiones no se escapa. La máscara no cambia la forma de una línea: sólo
    cambia caracteres de un NIF por `*`."""
    return [enlaces.enmascarar_personas(linea) for linea in lineas]


def contexto_de_pagina(titulo, lineas, *, clave, sin_enlace, activo=None, formulario=None,
                       valor="", estado=200, linea_de_frescura=None) -> dict:
    """Lo que `lineas.html` pinta: las líneas del comando, con las personas
    físicas tapadas (`_tapadas`), en bloques (`forma`) y en tarjetas
    (`maqueta`), la clave de la página y la entrada activa de la navegación.
    `valor`, lo tecleado que vuelve a la caja, sale tapado también: un DNI
    buscado no se repite en pantalla.

    Es función aparte porque las pruebas pintan la plantilla sin base ni
    petición y han de ver el mismo contexto que la app. `sin_enlace` no tiene
    valor por defecto: olvidarlo enlazaría los órganos en silencio.

    `linea_de_frescura` es la de `web.frescura.linea` de `/` y `/cobertura`
    (diseño 2026-11-12-unidad-t2-tuberia-mac §12.4), o `None` en las demás. No es una línea del comando (§4.1):
    no entra en `lineas`, ni se tapa ni se reparte en tarjetas."""
    lineas = _tapadas(lineas)
    valor = enlaces.enmascarar_personas(valor)
    bloques = formar(lineas)
    reparto = _TARJETAS.get(clave)
    tarjetas = reparto(bloques) if reparto else maqueta.por_cabecera(bloques, frozenset())
    return {"titulo": titulo, "lineas": lineas, "bloques": bloques, "tarjetas": tarjetas,
            "clave": clave, "activo": activo, "formulario": formulario, "valor": valor,
            "estado": estado, "sin_enlace": sin_enlace, "frescura": linea_de_frescura}


#: Lo más largo que puede ser una pregunta: el prompt fijo deja `MARGEN` fichas
#: de holgura en `NUM_CTX`, y una pregunta de miles de caracteres lo desbordaría
#: y Ollama truncaría por el principio, que es el esquema.
LARGO_MAXIMO_PREGUNTA = 500
MENSAJE_PREGUNTA_LARGA = (
    f"la pregunta es demasiado larga: como mucho {LARGO_MAXIMO_PREGUNTA} caracteres")

AVISO_DOS_LIBROS = "esta consulta leyó tablas de los dos libros; los dos libros nunca se suman"
#: El aviso de una respuesta con filas cuyo SQL apila los dos libros con `UNION`
#: (`revision.junta_libros`): la revisión la devolvió al modelo y el segundo intento
#: corrió tal cual (diseño 2026-10-18-unidad-c12-revision-del-sql §3, punto 5). Va en lugar de `AVISO_DOS_LIBROS`.
AVISO_LIBROS_EN_UNA_COLUMNA = (
    "esta consulta apila con UNION filas de concesiones y de contratos en una misma columna:"
    " son cifras de dos libros, que nunca se suman, aunque compartan cabecera")
#: Una respuesta `vacia` (diseño 2026-10-25): la consulta corrió y no encontró nada. La
#: causa más vista en las corridas es un filtro que no casa con los datos tal como están
#: escritos; la página lo dice para que un cero no se lea como un cero medido.
AVISO_SIN_FILAS = (
    "la consulta no encontró nada: ninguna fila. Suele ser un filtro que no casa con los datos"
    " tal como están escritos (un nombre, un valor de una lista, un NIF): compruébalo en las"
    " páginas antes de leerlo como un cero")
AVISO_SOLO_CEROS = (
    "la consulta no encontró nada: una fila de ceros y vacíos, que es lo que count y sum dan"
    " cuando el filtro no casa con ninguna fila. Compruébalo en las páginas antes de leerlo"
    " como un cero")
#: Delante de cada `advertencias` de la respuesta: lo que la revisión del SQL dice de
#: la consulta que corrió en el segundo intento. No dice que el primero lo tuviera: el
#: segundo intento puede traer un problema nuevo.
ROTULO_ADVERTENCIA = "la revisión del SQL avisa de esto, y la consulta corrió igual"

#: Las preguntas de ejemplo del chat (diseño de la interfaz §3): p16, p14 y
#: p25 de `datos/preguntas_demo.csv`, del tramo de desarrollo, que el gemma4
#: horneado contesta bien al primer intento. Ninguna del tramo reservado: un
#: ejemplo en pantalla no ha de ser una pregunta con la que se evalúa.
EJEMPLOS_DE_PREGUNTA = (
    "¿Cómo se llama el instrumento de ayuda con más concesiones vigentes?",
    "¿Cuántos lotes se adjudicaron por procedimiento negociado sin publicidad y cuánto dinero suman?",
    "¿Cuántos NIF son a la vez beneficiarios de concesiones y adjudicatarios de contratos?",
)

#: Qué dice la página de cada salida que no es una tabla (§9).
TITULO_DEL_RESULTADO = {
    "rechazada": "la comprobación previa la rechazó",
    "error": "Postgres la rechazó",
    "tiempo": "la consulta no acabó",
    "modelo": "no hubo respuesta del modelo",
    "salida_no_valida": "la salida del modelo no es el JSON pedido (sin interpretar)",
    "cara": "la consulta no corrió: es demasiado cara",
    "revisada": "la revisión del SQL la devolvió al modelo",
}

#: Las salidas que no son una respuesta del modelo ni de la base y van sin tarjeta
#: (una llamada de aviso con la pregunta en la caja): la pregunta larga y las del cupo.
SIN_TARJETA = ("pregunta_larga", "cupo", "ocupado")

#: Una demo en pantalla no hace fichas de personas.
MENSAJE_PERSONA = "la demo no muestra fichas de personas físicas"
#: Lo que `/buscar` contesta a una entrada que `enlaces.es_busqueda_de_persona`
#: da por un NIF de persona física, sin leer la base.
MENSAJE_BUSQUEDA_DE_PERSONA = (
    "la demo no busca NIF de personas físicas, ni nada con siete cifras seguidas,"
    " que pueden ser parte de uno")


def _es_de_persona(clave: str) -> bool:
    """`True` si `clave` no tiene ficha en la demo: la de una persona física
    (`nif:X`) o una `idp:N`.

    `idp:N` es un beneficiario al que BDNS ocultó el NIF, lo que hace con las
    personas físicas: tratarlo como una persona evita un expediente de alguien
    a quien no se puede identificar."""
    # Una clave con `*` sería un NIF enmascarado: no llega a ficha aunque hoy
    # ninguna se resuelva así (la 0029 les deja la clave en NULL).
    if clave.startswith("idp:"):
        return True
    return clave.startswith("nif:") and (
        "*" in clave or enlaces.es_nif_de_persona(clave[4:]))


def contexto_del_chat(valor, r, lineas, *, sin_enlace, periodo) -> dict:
    """Lo que `preguntar.html` pinta: la pregunta en la caja, la respuesta
    (`r`, o `None` sin pregunta), el bloque del periodo de los datos con que
    acaba su tarjeta (`periodo`, líneas de `metricas`) y las compañeras de
    los libros que leyó, como líneas y en bloques (`forma`) repartidos en
    tramos (`maqueta`). Unas y otras, con las personas tapadas (`_tapadas`).

    Es función aparte porque las pruebas pintan la plantilla con una
    `Respuesta` hecha a mano, sin base ni modelo. `periodo` no tiene valor por
    defecto: olvidarlo quitaría el periodo de cada tarjeta en silencio."""
    lineas = _tapadas(lineas)
    periodo = _tapadas(periodo)
    return {
        "titulo": "preguntar", "valor": valor, "r": r, "lineas": lineas,
        "periodo": periodo, "tramos_del_periodo": maqueta.tramos(formar(periodo)),
        "calidad": maqueta.tramos(formar(lineas)),
        # La ficha de cada NIF de la pregunta, con las reglas de `enlazar`
        # (nunca una persona ni un órgano de `sin_enlace`).
        "fichas_de_la_pregunta": (
            enlaces.nifs_enlazables(r.pregunta, sin_enlace=sin_enlace) if r is not None else ()),
        "dos_libros": r is not None and len(r.libros) == 2,
        "aviso_dos_libros": AVISO_DOS_LIBROS,
        "libros_en_una_columna": (r is not None and r.sql is not None
                                  and revision.junta_libros(r.sql)),
        "aviso_libros_en_una_columna": AVISO_LIBROS_EN_UNA_COLUMNA,
        "aviso_sin_filas": AVISO_SIN_FILAS,
        "aviso_solo_ceros": AVISO_SOLO_CEROS,
        "rotulo_advertencia": ROTULO_ADVERTENCIA,
        "titulo_del_resultado": TITULO_DEL_RESULTADO,
        "sin_tarjeta": SIN_TARJETA,
        "ejemplos": EJEMPLOS_DE_PREGUNTA,
        "sin_enlace": sin_enlace,
    }


#: Lo que dice la página cuando una pregunta no entra, sin tarjeta.
MENSAJE_CUPO_MINUTO = ("demasiadas preguntas seguidas desde esta dirección:"
                       " vuelve a intentarlo en {segundos} s")
MENSAJE_CUPO_DIA = "la demo ha agotado las preguntas de hoy: vuelve mañana"
MENSAJE_OCUPADO = "hay otra pregunta en marcha: vuelve a intentarlo en unos segundos"


def forma_del_periodo(ruta: str) -> str:
    """Lo que dice la página `ruta` de un periodo mal pedido, debajo del
    motivo."""
    return (
        f"el periodo se pide en meses AAAA-MM: {ruta}?desde=AAAA-MM (ese mes) o"
        f" {ruta}?desde=AAAA-MM&hasta=AAAA-MM (de uno a otro, los dos incluidos)"
    )


FORMA_DEL_PERIODO = forma_del_periodo("/metricas")


def leer_filas_del_periodo(conn) -> list[tuple]:
    """Las filas de `v_cobertura` que dicen qué días se miraron
    (`db.ficha.CONSULTA_PERIODO`), por libro y ventana. Lanza
    `EsquemaIncompleto` si a la copia le falta una tabla.

    No lee las demás figuras: varias recorren un libro entero.

    Transacción: la abre y la deshace al salir."""
    return leer_varias(
        conn, tablas=cobertura.TABLAS_EXIGIDAS,
        consultas={"periodo": (db_ficha.CONSULTA_PERIODO,
                               {"figuras": list(db_ficha.FIGURAS_DE_PERIODO)})},
    )["periodo"]


def leer_periodo_cargado(conn) -> tuple[str, ...]:
    """El bloque del periodo que imprime `metricas` sin periodo
    (`metricas.lineas_del_periodo`): `## periodo: …`, la línea de las fechas de
    los dos libros y lo que dicen las filas con ventana de `v_cobertura`
    (`db.ficha.CONSULTA_PERIODO`). Lanza `EsquemaIncompleto` si a la copia le
    falta una tabla. No cierra `conn`; la transacción se deshace.

    No se lee con cada pregunta: el chat no dice el periodo en el prompt. Lo
    lee `leer_cargado` al arrancar y en cada recarga (la copia puede cambiar
    bajo la web, `web.recarga`) y se sirve de `Recarga.actual`."""
    return tuple(metricas.lineas_del_periodo(leer_filas_del_periodo(conn), None))


def leer_cargado(conn_paginas, conn_chat, *,
                 reloj: Callable[[], float] = time.monotonic) -> tuple[recarga.Cargado, float]:
    """Lo que la web lee de la copia y puede cambiar, al arrancar
    (`comandos.web`) y en cada recarga (`web.recarga`): el sello con las
    páginas, el periodo con las páginas y las listas cerradas con el chat.
    Devuelve el `Cargado` y los segundos que tardaron las listas, con tres
    decimales. No cierra ninguna conexión; las transacciones se deshacen.

    El sello va primero: lo que se lee después sólo puede ser más nuevo que él.
    Si se leyera al final, un cambio entre las dos lecturas quedaría escondido
    tras un sello nuevo y la web serviría datos viejos sin saberlo. El
    `rollback` es porque el sello deja abierta la transacción de `conn_paginas`
    y `leer_periodo_cargado` abre la suya, de sólo lectura y con la instantánea
    fija.

    Las dos lecturas se llaman por el nombre del módulo, para que las pruebas
    las sustituyan."""
    sello = corridas.sello(conn_paginas)
    conn_paginas.rollback()
    periodo = leer_periodo_cargado(conn_paginas)
    antes = reloj()
    listas = esquema.listas_cerradas(conn_chat)
    listas_s = round(reloj() - antes, 3)
    return recarga.Cargado(sello=sello, periodo=periodo, listas_cerradas=listas), listas_s


def periodo_de_la_peticion(desde: str, hasta: str) -> metricas.Periodo | None:
    """El periodo de `?desde=&hasta=`, con la regla del comando
    (`metricas.leer_periodo`): ninguno, todo lo cargado; `desde` solo, ese
    mes; los dos, de uno a otro. Un valor vacío es un valor ausente (un
    formulario enviado sin rellenar). Lanza `metricas.PeriodoNoValido` con
    `hasta` sin `desde` o con lo que el comando rechaza.

    `hasta` solo se rechaza: no hay un primer mes del que contar, y "hasta
    febrero" leído como "sólo febrero" o como "desde el principio" sería una
    cifra de otro periodo que el pedido."""
    if hasta and not desde:
        raise metricas.PeriodoNoValido("hasta sin desde: el periodo empieza por desde")
    return metricas.leer_periodo([valor for valor in (desde, hasta) if valor])


#: Los parámetros de libpq de las dos conexiones de una recarga: diez segundos
#: para conectar, y una conexión muda se da por muerta tras unos 60 s (30 s sin
#: tráfico y tres sondas de 10 s). La recarga corre en su hilo y no hay otra
#: mientras dure: una red que pierde paquetes sin cortar (una conmutación de
#: RDS) la tendría esperando el keepalive del sistema, unas dos horas, sin un
#: evento. Una consulta lenta la cortan los `statement_timeout` de la base (30 s
#: las páginas, `esquema.LIMITE_LISTAS` las listas), y un servidor vivo contesta
#: a las sondas.
CONEXION_DE_LA_RECARGA = {"connect_timeout": 10, "keepalives": 1, "keepalives_idle": 30,
                          "keepalives_interval": 10, "keepalives_count": 3}


def conectar_para_recargar(dsn: str) -> psycopg.Connection:
    """Una conexión a `dsn` con `CONEXION_DE_LA_RECARGA` añadidos a lo que `dsn` traiga."""
    return conectar(make_conninfo(dsn, **CONEXION_DE_LA_RECARGA))


@dataclass(frozen=True)
class Configuracion:
    """Lo que la app necesita, leído del entorno por `comandos/web.py`.

    `cupo` es un `cupo.Cupo`, o `None` para uno con los valores por defecto;
    `cabecera_ip`, la cabecera de la que leer la dirección del cliente cuando
    hay un proxy de confianza delante (vacía: la de la conexión, y un cliente
    no elige la suya); `cargado`, lo leído de la copia con que arranca la app
    (`leer_cargado`: el sello, el bloque del periodo con que acaba cada
    tarjeta del chat y las listas cerradas de la revisión del SQL), que
    `Recarga` sustituye si la copia cambia."""

    dsn_paginas: str
    dsn_chat: str
    traductor: object | None = None
    esquema_texto: str = ""
    ejemplos: tuple = ()
    presupuesto: float = flujo.PRESUPUESTO
    coste_maximo: float = coste.COSTE_MAXIMO
    # `Cupo` y no `cupo.Cupo`: dentro de la clase, `cupo` es este campo.
    cupo: Cupo | None = None
    cabecera_ip: str = ""
    #: Por defecto sin sello, sin periodo y sin listas (que entonces no se comprueban). Sin
    #: sello la app no vigila la copia y sirve siempre lo de la configuración: un valor por
    #: defecto que vigilara haría que cada app de prueba recargara su periodo de la base a
    #: espaldas del test.
    cargado: recarga.Cargado = field(default_factory=lambda: recarga.Cargado(
        sello=None, periodo=(), listas_cerradas={}))


def _tapar_valores(valor):
    """`valor` leído de una línea JSON, con cada valor de texto, a cualquier
    profundidad, pasado por `enlaces.enmascarar_para_el_registro`. Las claves
    de un objeto se quedan como están."""
    if isinstance(valor, str):
        return enlaces.enmascarar_para_el_registro(valor)
    if isinstance(valor, dict):
        return {clave: _tapar_valores(v) for clave, v in valor.items()}
    if isinstance(valor, list):
        return [_tapar_valores(v) for v in valor]
    return valor


def linea_de_registro_tapada(r: flujo.Respuesta) -> str:
    """La línea de registro de `r` con cada valor de texto tapado: la pregunta que el
    visitante tecleó, el SQL que el modelo copió de ella y cualquier campo nuevo que
    llegue. Se tapan los NIF de personas físicas, los correos, los teléfonos y los
    IBAN (`enlaces.enmascarar_para_el_registro`).

    Se tapan los valores y nunca el texto de la línea: `json.dumps` escribe un salto
    de línea, un tabulador o un retorno como `\\n`, `\\t` o `\\r`. La `n` de
    `\\n12345678Z` pega el DNI a una letra y la máscara ya no ve su borde izquierdo,
    y en `\\n@x.es` el correo es `n@x.es`: su rótulo se comería la `n` y dejaría
    `\\[correo]`, que no es JSON. Cada valor, leído de vuelta, es el texto tal cual."""
    campos = _tapar_valores(json.loads(flujo.linea_de_registro(r)))
    return json.dumps(campos, ensure_ascii=False)


def registrar_pregunta(r: flujo.Respuesta) -> None:
    """`chat.pregunta`: los campos de `linea_de_registro_tapada`, más las
    revisiones, las advertencias y los libros leídos, que no llevan texto del
    visitante. INFO sólo con filas que encontraron algo: una respuesta `vacia`
    es un aviso, como las demás salidas."""
    campos = json.loads(linea_de_registro_tapada(r))
    campos["revisiones"] = len(r.revisiones)
    campos["advertencias"] = len(r.advertencias)
    campos["libros"] = sorted(r.libros)
    nivel = logging.INFO if r.resultado == "filas" and not r.vacia else logging.WARNING
    log.log(nivel, "chat.pregunta", extra={"campos": campos})


def registrar_rechazo(motivo: str, estado: int) -> None:
    """`chat.rechazo`: una pregunta que no llegó al modelo, y por qué."""
    log.warning("chat.rechazo", extra={"campos": {"motivo": motivo, "estado": estado}})


class _Sitio:
    """Lo que comparten las rutas de una app: su configuración, lo recargable de la
    copia y los órganos leídos de ella. Crearlo no conecta."""

    def __init__(self, config: Configuracion, *, reloj: Callable[[], float],
                 iniciar: Callable[[Callable[[], None]], None]) -> None:
        self.config = config
        self._reloj = reloj
        self.copia = recarga.Recarga(
            config.cargado, leer_sello=self._leer_sello, leer=self._leer_todo,
            reloj=reloj, iniciar=iniciar)
        #: Los NIF de `organo` con el sello con que se leyeron (`sin_enlace`).
        self._organos: tuple[corridas.Sello | None, frozenset[str]] | None = None

    @contextmanager
    def conexion(self):
        conn = conectar(self.config.dsn_paginas)
        try:
            yield conn
        finally:
            conn.close()

    def _leer_sello(self) -> corridas.Sello:
        conn = conectar_para_recargar(self.config.dsn_paginas)
        try:
            return corridas.sello(conn)
        finally:
            conn.close()

    def _leer_todo(self) -> tuple[recarga.Cargado, float]:
        conn_paginas = conectar_para_recargar(self.config.dsn_paginas)
        try:
            conn_chat = conectar_para_recargar(self.config.dsn_chat)
            try:
                return leer_cargado(conn_paginas, conn_chat, reloj=self._reloj)
            finally:
                conn_chat.close()
        finally:
            conn_paginas.close()

    def sin_enlace(self) -> frozenset[str]:
        """Los NIF de `organo`, leídos con el rol de las páginas la primera vez
        que una página los pide y guardados mientras el sello que sirve la
        recarga (`copia.actual.sello`) sea el mismo con que se leyeron (si no
        salen vacíos).

        El sello importa porque una recarga detecta que la copia cambió, y los
        órganos de la copia vieja no valen para la nueva. Se lee el sello antes
        que los NIF, y con él se guardan: si la recarga sustituye `actual`
        mientras se leen, quedan etiquetados con el sello viejo y la página
        siguiente los lee otra vez. Sin sello (`None`: la app no vigila la
        copia) se leen una vez.

        La lectura es perezosa: crear la app no conecta, y los 503 han de poder
        pintarse con la copia caída. Si la lectura falla no se guarda nada, y
        el error sigue su camino por los manejadores de abajo."""
        sello = self.copia.actual.sello
        guardado = self._organos
        if guardado is not None and guardado[0] == sello:
            return guardado[1]
        with self.conexion() as conn:
            filas = leer(
                conn, tablas=("organo",), consulta="SELECT nif_organo FROM organo")
        nifs = frozenset(fila[0].upper() for fila in filas if fila[0])
        # Un `organo` vacío (la copia aún sin proyectar) no se guarda: si
        # se guardara, todos los órganos saldrían enlazados mientras viva
        # la app. Se vuelve a leer en la página siguiente.
        if not nifs:
            return nifs
        self._organos = (sello, nifs)
        return nifs

    def pagina(self, request, titulo, lineas, *, clave, activo=None, formulario=None, valor="",
               estado=200, con_enlaces=True, linea_de_frescura=None):
        """`clave` elige la descripción fija y el reparto en tarjetas;
        `activo`, la entrada de la navegación resaltada (ninguna en las de
        error); `linea_de_frescura`, la de `/` y `/cobertura` (`web.frescura`)."""
        # Las páginas de error no leen la base para decidir qué se enlaza: la
        # copia puede ser justo lo que falla.
        sin = self.sin_enlace() if lineas and con_enlaces else frozenset()
        return PLANTILLAS.TemplateResponse(
            request,
            "lineas.html",
            contexto_de_pagina(titulo, lineas, clave=clave, activo=activo,
                               formulario=formulario, valor=valor, estado=estado,
                               sin_enlace=sin, linea_de_frescura=linea_de_frescura),
            status_code=estado,
        )


def _registrar_error(request: Request, exc: Exception) -> None:
    # `web.error`: sólo la clase y la ruta de la plantilla, como la página.
    ruta = request.scope.get("route")
    log.error("web.error", extra={"campos": {
        "ruta": getattr(ruta, "path", None) or "sin_ruta",
        "excepcion": type(exc).__name__}})


def _manejar_errores(app: FastAPI, sitio: _Sitio) -> None:
    """Las páginas de error, que no leen la base (`con_enlaces=False`)."""

    @app.exception_handler(EsquemaIncompleto)
    def esquema_incompleto(request: Request, exc: EsquemaIncompleto):
        _registrar_error(request, exc)
        return sitio.pagina(
            request, "a la copia le falta esquema", [str(exc)], clave="error", estado=503,
            con_enlaces=False)

    @app.exception_handler(psycopg.OperationalError)
    def base_sin_respuesta(request: Request, exc: psycopg.OperationalError):
        # Sólo el nombre de la clase: el mensaje puede llevar el DSN o datos.
        # Cubre la copia parada o inalcanzable y `QueryCanceled` (el
        # `statement_timeout` de 30 s de las páginas).
        _registrar_error(request, exc)
        return sitio.pagina(
            request, "la base de la demo no responde", [type(exc).__name__], clave="error",
            estado=503, con_enlaces=False)

    @app.exception_handler(psycopg.DataError)
    def entrada_no_valida(request: Request, exc: psycopg.DataError):
        # Lo que Postgres no acepta como texto (un NUL en `q`): culpa de la
        # entrada, no de la base. Sólo la clase, por lo mismo que arriba.
        _registrar_error(request, exc)
        return sitio.pagina(
            request, "la entrada no es válida", [type(exc).__name__], clave="error",
            estado=400, con_enlaces=False)

    @app.exception_handler(psycopg.Error)
    def base_a_medias(request: Request, exc: psycopg.Error):
        # Lo que no cubren los dos de arriba: un permiso, una columna o una
        # función que faltan en la copia. Sólo la clase, por lo mismo.
        _registrar_error(request, exc)
        return sitio.pagina(
            request, "la base de la demo no puede contestar", [type(exc).__name__],
            clave="error", estado=503, con_enlaces=False)

    @app.exception_handler(StarletteHTTPException)
    def ruta_desconocida(request: Request, exc: StarletteHTTPException):
        # Sin esto, una URL desconocida contesta el JSON de FastAPI
        # (`{"detail":"Not Found"}`) donde todo lo demás es una página. La
        # línea es fija: la ruta tecleada es entrada del visitante y no se
        # repite. Sin `web.error`: una URL desconocida es del visitante (o de
        # un escáner), no un fallo de la app, y `web.peticion` ya la registra
        # como `sin_ruta`.
        if exc.status_code == 404:
            return sitio.pagina(request, "esa página no existe",
                                ["404: ninguna página tiene esa dirección"], clave="error",
                                estado=404, con_enlaces=False)
        return sitio.pagina(request, "la petición no se puede atender", [str(exc.status_code)],
                            clave="error", estado=exc.status_code, con_enlaces=False)


def _servir_libros(app: FastAPI, sitio: _Sitio) -> None:
    """Las páginas que resumen los dos libros: `/`, `/cobertura`, `/retrasos` y `/metricas`."""

    @app.get("/", response_class=HTMLResponse)
    def inicio(request: Request):
        with sitio.conexion() as conn:
            filas = leer_filas_del_periodo(conn)
            ultima = corridas.ultima_corrida(conn)
        return sitio.pagina(request, "qué hay cargado", cobertura.lineas(filas),
                            clave="inicio", activo="inicio",
                            linea_de_frescura=frescura.linea(ultima))

    @app.get("/cobertura", response_class=HTMLResponse)
    def pagina_cobertura(request: Request, desde: str = "", hasta: str = ""):
        try:
            periodo = periodo_de_la_peticion(desde, hasta)
        except metricas.PeriodoNoValido as exc:
            return sitio.pagina(request, "cobertura", [str(exc), forma_del_periodo("/cobertura")],
                                clave="error", estado=400, con_enlaces=False)
        with sitio.conexion() as conn:
            filas = cobertura.leer_cobertura(conn, periodo, guardadas=True)
            ultima = corridas.ultima_corrida(conn)
        return sitio.pagina(request, "cobertura", cobertura.lineas_cobertura(filas, periodo),
                            clave="cobertura", activo="cobertura",
                            linea_de_frescura=frescura.linea(ultima))

    @app.get("/retrasos", response_class=HTMLResponse)
    def pagina_retrasos(request: Request):
        with sitio.conexion() as conn:
            filas = retrasos.leer_retrasos(conn)
        return sitio.pagina(request, "retrasos de publicación", retrasos.lineas_retrasos(filas),
                            clave="retrasos", activo="retrasos")

    @app.get("/metricas", response_class=HTMLResponse)
    def pagina_metricas(request: Request, desde: str = "", hasta: str = ""):
        try:
            periodo = periodo_de_la_peticion(desde, hasta)
        except metricas.PeriodoNoValido as exc:
            return sitio.pagina(request, "métricas", [str(exc), FORMA_DEL_PERIODO], clave="error",
                                estado=400, con_enlaces=False)
        try:
            medidas = metricas.medidas()
        except metricas.MedidaImposible as exc:
            return sitio.pagina(request, "métricas", [str(exc)], clave="error", estado=503,
                                con_enlaces=False)
        with sitio.conexion() as conn:
            leida = metricas.leer_metricas(conn, periodo, guardadas=True)
        lineas = metricas.lineas_informe(leida.filas, leida.companeras, medidas,
                                         del_periodo=leida.del_periodo,
                                         companeras_paginas=leida.companeras_paginas,
                                         periodo=periodo)
        return sitio.pagina(request, "métricas", lineas, clave="metricas", activo="metricas")


def lineas_de_ficha(sitio: _Sitio, texto: str) -> tuple[list[str], int]:
    """Lo que `comandos.ficha` imprimiría para `texto` (con el siguiente
    paso de la web, `en_la_web`) y el estado HTTP, salvo las dos negativas
    de la demo: lo enmascarado (como el comando, antes de conectar) y un NIF
    de persona física, tecleado, dentro del texto buscado
    (`enlaces.es_busqueda_de_persona`, antes de conectar) o resuelto.

    El estado es 404 cuando nada coincide (`Ninguna`), porque esa dirección
    no nombra ningún recurso; 200 en el resto, también las candidatas y la
    ficha vacía (páginas con contenido) y las dos negativas (una política
    de la demo, no un recurso ausente).

    `LANZAROTE` va como `Texto`: `clasificar` lo da por `Nif` (las formas
    K, L y M aceptan cuerpos sin dígitos); sin dígito no es una persona ni
    un NIF, y se busca como un nombre."""
    entrada = clasificar(texto)
    if isinstance(entrada, Enmascarado):
        return [ficha.MENSAJE_ENMASCARADO], 200
    if enlaces.es_busqueda_de_persona(texto):
        return [MENSAJE_PERSONA], 200
    if isinstance(entrada, Nif) and not enlaces.es_enlazable(entrada.valor):
        entrada = Texto(texto)
    with sitio.conexion() as conn:
        resolucion = db_ficha.resolver(conn, entrada)
        leida = None
        if isinstance(resolucion, db_ficha.Unica):
            if _es_de_persona(resolucion.clave):
                return [MENSAJE_PERSONA], 200
            leida = db_ficha.leer_ficha(
                conn, resolucion.clave, tablas=ficha.TABLAS_EXIGIDAS)
    lineas, _codigo = ficha.lineas_salida(
        texto, resolucion, leida, en_la_web=True, tapar=enlaces.enmascarar_personas)
    return lineas, 404 if isinstance(resolucion, db_ficha.Ninguna) else 200


def _en_una_linea(tecleado: str) -> str:
    """Lo tecleado con cada tramo de espacios y saltos de línea en un espacio.

    Las páginas repiten la búsqueda dentro de una línea del informe, y
    `forma.formar` parte el informe por saltos de línea: uno tecleado abriría
    una línea que el comando no imprime, con la cifra que quisiera el autor
    del enlace."""
    return " ".join(tecleado.split())


def _servir_fichas(app: FastAPI, sitio: _Sitio) -> None:
    """`/buscar` y `/ficha`, las páginas que leen lo que teclea el visitante."""

    @app.get("/buscar", response_class=HTMLResponse)
    def pagina_buscar(request: Request, q: str = ""):
        texto = _en_una_linea(q)
        if not texto:
            return sitio.pagina(request, "buscar", [], clave="buscar", formulario="buscar")
        # Antes de conectar, para que la cifra buena y la mala den lo mismo.
        if enlaces.es_busqueda_de_persona(texto):
            return sitio.pagina(request, "buscar", [MENSAJE_BUSQUEDA_DE_PERSONA], clave="buscar",
                                formulario="buscar", valor=texto)
        with sitio.conexion() as conn:
            resultados = buscar.leer_busqueda(conn, texto)
        return sitio.pagina(
            request, "buscar", buscar.lineas_busqueda(texto, resultados),
            clave="buscar", formulario="buscar", valor=texto)

    def pagina_de_ficha(request: Request, tecleado: str):
        texto = _en_una_linea(tecleado)
        if not texto:  # `clasificar` lanza con una entrada vacía
            return sitio.pagina(request, "ficha", [], clave="ficha", activo="ficha",
                                formulario="ficha")
        lineas, estado = lineas_de_ficha(sitio, texto)
        return sitio.pagina(
            request, "ficha", lineas, clave="ficha", activo="ficha",
            formulario="ficha", valor=texto, estado=estado)

    @app.get("/ficha/{nif}", response_class=HTMLResponse)
    def ficha_por_nif(request: Request, nif: str):
        return pagina_de_ficha(request, nif)

    @app.get("/ficha", response_class=HTMLResponse)
    def ficha_por_texto(request: Request, q: str = ""):
        return pagina_de_ficha(request, q)


class _Chat:
    """`/preguntar`: el cupo de una app y lo que hace con cada pregunta."""

    def __init__(self, sitio: _Sitio) -> None:
        self._sitio = sitio
        self._config = sitio.config
        self._cupo = self._config.cupo if self._config.cupo is not None else cupo.Cupo()

    def _direccion(self, request: Request) -> str:
        """De dónde viene la pregunta, para el cupo: la cabecera configurada
        (su primer valor: tras un proxy, el cliente va primero) o la conexión."""
        if self._config.cabecera_ip:
            valor = request.headers.get(self._config.cabecera_ip, "")
            if valor.strip():
                return valor.split(",")[0].strip()
        return request.client.host if request.client else ""

    def _responder(self, request, texto, r, *, cargado, sin=frozenset(), estado=200,
                   espera=None):
        lineas = []
        # Sin cobertura (se pasó del límite) no hay compañeras: sólo la cabecera
        # vacía de cada libro, y el aviso de la respuesta ya dice por qué.
        if r is not None and r.cobertura:
            for libro in sorted(r.libros):
                lineas.extend(metricas.lineas_companeras(libro, r.cobertura))
        cabeceras = {"Retry-After": str(espera)} if espera is not None else None
        # La pregunta vuelve tapada: un DNI tecleado no se repite en pantalla.
        valor = enlaces.enmascarar_personas(texto)
        if r is not None:
            r = replace(r, pregunta=enlaces.enmascarar_personas(r.pregunta))
        return PLANTILLAS.TemplateResponse(
            request, "preguntar.html",
            contexto_del_chat(valor, r, lineas, sin_enlace=sin, periodo=cargado.periodo),
            status_code=estado, headers=cabeceras)

    def preguntar(self, request: Request, q: str):
        # Una sola lectura de lo recargable por petición: el periodo de la tarjeta y las
        # listas de la revisión salen del mismo `Cargado`, aunque una recarga lo sustituya.
        cargado = self._sitio.copia.actual
        texto = q.strip()
        if len(texto) > LARGO_MAXIMO_PREGUNTA:
            # Ni modelo ni base: no hay nada que preguntar con eso.
            registrar_rechazo("pregunta_larga", 200)
            return self._responder(
                request, texto, flujo.Respuesta("", "pregunta_larga", error=MENSAJE_PREGUNTA_LARGA),
                cargado=cargado)
        if not texto:
            return self._responder(request, texto, None, cargado=cargado)
        if self._config.traductor is None:
            registrar_rechazo("sin_modelo", 200)
            return self._responder(
                request, texto, flujo.Respuesta(texto, "modelo", error="la demo arrancó sin modelo"),
                cargado=cargado)
        # La plaza y el cupo, antes de tocar el modelo: lo que no entra no
        # cuesta nada y lo sabe en el acto. La plaza primero: un 503, por plaza
        # ocupada o por la copia caída, no gasta el minuto ni el día.
        with self._cupo.plaza() as libre:
            if not libre:
                registrar_rechazo("ocupado", 503)
                return self._responder(
                    request, texto, flujo.Respuesta("", "ocupado", error=MENSAJE_OCUPADO),
                    cargado=cargado, estado=503, espera=cupo.ESPERA_DE_LA_PLAZA)
            # Antes de gastar el cupo y el tiempo del modelo: si la copia no
            # responde, el 503 sale ya, y sólo cuenta lo que llegaría al modelo.
            sin = self._sitio.sin_enlace()
            rechazo = self._cupo.contar(self._direccion(request))
            if rechazo is not None:
                mensaje = (MENSAJE_CUPO_MINUTO.format(segundos=rechazo.espera)
                           if rechazo.motivo == "minuto" else MENSAJE_CUPO_DIA)
                registrar_rechazo(f"cupo_{rechazo.motivo}", 429)
                return self._responder(
                    request, texto, flujo.Respuesta("", "cupo", error=mensaje),
                    cargado=cargado, estado=429, espera=rechazo.espera)
            r = flujo.preguntar(
                texto, traductor=self._config.traductor,
                conectar_chat=lambda: conectar(self._config.dsn_chat),
                esquema_texto=self._config.esquema_texto, ejemplos=self._config.ejemplos,
                presupuesto=self._config.presupuesto, coste_maximo=self._config.coste_maximo,
                listas_cerradas=cargado.listas_cerradas)
            registrar_pregunta(r)
        return self._responder(request, texto, r, cargado=cargado, sin=sin)


def _servir_chat(app: FastAPI, sitio: _Sitio) -> None:
    chat = _Chat(sitio)

    @app.get("/preguntar", response_class=HTMLResponse)
    def pagina_preguntar(request: Request, q: str = ""):
        return chat.preguntar(request, q)


def crear_app(config: Configuracion, *, reloj: Callable[[], float] = time.monotonic,
              iniciar: Callable[[Callable[[], None]], None] = recarga.en_hilo) -> FastAPI:
    """La app con sus rutas. No conecta hasta la primera petición.

    `reloj` e `iniciar` son las costuras de la recarga (`web.recarga.Recarga`): las
    pruebas dan un reloj que mueven ellas y un `iniciar` que corre la comprobación en
    el acto; en producción son el reloj monótono y un hilo demonio.

    Cada petición llama a `copia.tocar` (una dependencia global): la comprobación del
    sello y la recarga corren en un hilo y la visita no espera. El chat y los órganos
    leen lo que `copia.actual` sirve en ese momento."""
    sitio = _Sitio(config, reloj=reloj, iniciar=iniciar)
    app = FastAPI(title="boe-agent · demo", docs_url=None, redoc_url=None, openapi_url=None,
                  dependencies=[Depends(sitio.copia.tocar)])
    app.add_middleware(Cronometro)
    _manejar_errores(app, sitio)
    _servir_libros(app, sitio)
    _servir_fichas(app, sitio)
    _servir_chat(app, sitio)
    return app
