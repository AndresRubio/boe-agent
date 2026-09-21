"""Bindings de pytest-bdd para las puertas de aceptación de la unidad 2
("fetch + L0 de un día de BDNS"): el día pedido es el día recibido, la
cobertura se cuadra o no se publica, un bug no es una anomalía de la
fuente, y ninguna persona física llega a disco.

Los `.feature` viven en tests/bdd/features/unidades/, que es donde el diseño
coloca las puertas por unidad, frente a tests/bdd/features/invariantes/ para
las cuatro reglas transversales. El registro es el mismo que fija la
decisión 3 del diseño -- palabras clave en inglés, sustantivos de dominio
en español, verbatim -- y los comentarios y docstrings de este módulo
siguen en español, como el resto de la suite.

`@db` va en los escenarios que lo necesitan y nunca en la Feature: dos de
los cuatro ficheros no tocan Postgres en absoluto y el cuarto lo toca a
medias, así que subir la etiqueta arrastraría un contenedor detrás de
escenarios que no lo usan.

Ver docs/superpowers/specs/2026-09-12-bdd-gherkin-design.md y PROGRESS.md §11.
"""

import json
import warnings
from contextlib import contextmanager
from datetime import date

import httpx
import psycopg
import pytest
from pytest_bdd import given, parsers, scenarios, then, when

from tests.apoyo import servidor_concesiones
from boe_agent.comandos.ingesta_de_un_dia import ingerir_dia
from boe_agent.db import paginas_redactadas
from boe_agent.db.paginas_redactadas import (
    CoberturaIrreconciliable,
    PaginaIncoherente,
    PersonaFisicaEnL0,
    cobertura,
    guardar_pagina,
)
from boe_agent.db.migraciones import DIRECTORIO_POR_DEFECTO, aplicar
from boe_agent.dominio.errores import ErrorIngesta
from boe_agent.fuentes import bdns
from boe_agent.fuentes.bdns import (
    BeneficiarioAusente,
    FiltroDeFechaIgnorado,
    PaginacionIncompleta,
    contar_concesiones,
    recorrer_dia,
)
from boe_agent.red.cliente import BloqueoWAF, Cliente

scenarios("features/unidades/unidad-2-el-dia-pedido-es-el-dia-recibido.feature")
scenarios("features/unidades/unidad-2-cobertura-o-ninguna-cifra.feature")
scenarios("features/unidades/unidad-2-un-bug-no-es-una-anomalia-de-la-fuente.feature")
scenarios("features/unidades/unidad-2-ninguna-persona-fisica-llega-a-disco.feature")


UNA_ORGANIZACION = {"id": 1, "beneficiario": "A28000000 ORG UNO", "importe": 10.5}
OTRA_ORGANIZACION = {"id": 2, "beneficiario": "B28000001 ORG DOS", "importe": 20.0}
UNA_PERSONA_FISICA = {"id": 3, "beneficiario": "****1234* NOMBRE APELLIDO"}

SOURCE_URL_BDD = (
    "https://www.infosubvenciones.es/bdnstrans/api/concesiones/busqueda"
    "?page=0&pageSize=200&fechaDesde=03%2F09%2F2026&fechaHasta=03%2F09%2F2026"
)


@contextmanager
def _cliente_con(handler):
    """Cliente sobre un MockTransport, cerrado siempre al salir. Se define
    aquí y no se importa de tests/fuentes/test_bdns.py a propósito: esta suite no
    debe depender de otra suite de tests para su propio andamiaje, igual
    que tests/bdd/test_invariantes.py se copia la página del WAF."""
    cliente = Cliente(transport=httpx.MockTransport(handler), reintentos=1)
    try:
        yield cliente
    finally:
        cliente.cerrar()


@pytest.fixture
def conn(conexion_bd):
    """Conexión con las migraciones ya aplicadas -- mismo patrón que
    tests/db/test_paginas_redactadas.py y tests/bdd/test_invariantes.py, redefinido aquí
    porque tests/conftest.py no se toca."""
    aplicar(conexion_bd, DIRECTORIO_POR_DEFECTO)
    return conexion_bd


def _filas_l0(conn) -> int:
    """Número de filas en l0_paginas. No se hace rollback antes de
    preguntar: si la transacción hubiera quedado abortada, este SELECT
    revienta en vez de esconderlo, que es justo lo que interesa saber."""
    with conn.cursor() as cur:
        cur.execute("SELECT count(*) FROM l0_paginas")
        return cur.fetchone()[0]


# ---------------------------------------------------------------------------
# unidad-2-el-dia-pedido-es-el-dia-recibido.feature
# y los escenarios de recorrido de ninguna-persona-fisica-llega-a-disco
# (ninguno necesita base de datos)
# ---------------------------------------------------------------------------


@given(
    parsers.parse("the day {dia} is served in pages of {page_size:d}"),
    target_fixture="contexto_recorrido",
)
def _dado_dia_servido(dia, page_size):
    """El servidor no se monta aquí, sino en el paso `When`: los `And` que
    siguen mutan un registro de la lista, y un servidor ya construido
    sobre la lista original no vería esas mutaciones."""
    return {
        "dia": date.fromisoformat(dia),
        "page_size": page_size,
        "registros": servidor_concesiones.registros_del_dia(),
        "paginas": [],
        "pedidas": [],
    }


@given("one record in the first page carries another day's 'fechaConcesion'")
def _dado_registro_de_otro_dia(contexto_recorrido):
    registros = contexto_recorrido["registros"]
    registros[7] = {**registros[7], "fechaConcesion": "2025-01-15"}


@given("one record in the first page carries no 'fechaConcesion' at all")
def _dado_registro_sin_fecha(contexto_recorrido):
    registros = contexto_recorrido["registros"]
    registros[3] = {k: v for k, v in registros[3].items() if k != "fechaConcesion"}


@given("one record in the first page carries no 'beneficiario' at all")
def _dado_registro_sin_beneficiario(contexto_recorrido):
    registros = contexto_recorrido["registros"]
    registros[11] = {k: v for k, v in registros[11].items() if k != "beneficiario"}


@given(
    "'concesiones/busqueda' ignores the date filter and answers with the whole table",
    target_fixture="contexto_recorrido",
)
def _dado_tabla_sin_filtrar():
    """El parámetro de fecha descartado: la respuesta trae la tabla, no el
    día. Los cien primeros registros sí son del día pedido y los
    quinientos siguientes no, de modo que la página 0 llega contaminada a
    partir del registro 100. Se construye así, y no con un registro suelto
    de otro día, porque lo que tiene que quedar fijado es que se comprueba
    *cada* registro de la página: mirar solo el primero dejaría pasar esta
    página entera."""
    registros = servidor_concesiones.registros_del_dia()
    for desplazamiento, indice in enumerate(range(100, len(registros))):
        otro_dia = date(2025, 1, 1).replace(day=1 + desplazamiento % 28)
        registros[indice] = {
            **registros[indice],
            "fechaConcesion": otro_dia.isoformat(),
        }
    return {
        "dia": servidor_concesiones.DIA,
        "page_size": 200,
        "registros": registros,
        "paginas": [],
        "pedidas": [],
    }


@given(
    "'concesiones/busqueda' ignores 'page' and answers page 0 every time",
    target_fixture="contexto_recorrido",
)
def _dado_page_descartado():
    """La forma que toma un `page` que dejó de reconocerse: el servidor
    devuelve siempre la página 0. Las longitudes sumarían 600 en tres
    vueltas -- exactamente el `totalElements` declarado --, así que el
    criterio de la suma pasaría con dos tercios del día sin descargar."""
    registros = servidor_concesiones.registros_del_dia()
    pedidas: list = []

    def handler(request):
        page_size = int(request.url.params.get("pageSize", 20))
        pedidas.append((int(request.url.params.get("page", 0)), page_size))
        cuerpo = servidor_concesiones.sobre(registros, pagina=0, page_size=page_size)
        return httpx.Response(
            200,
            content=json.dumps(cuerpo, ensure_ascii=False).encode("utf-8"),
            headers={"Content-Type": "application/json"},
        )

    return {
        "dia": servidor_concesiones.DIA,
        "page_size": 200,
        "handler": handler,
        "paginas": [],
        "pedidas": pedidas,
    }


@when("the day is traversed")
def _recorre_el_dia(contexto_recorrido):
    handler = contexto_recorrido.get("handler") or servidor_concesiones.servidor(
        contexto_recorrido["registros"], pedidas=contexto_recorrido["pedidas"]
    )
    with _cliente_con(handler) as cliente:
        # Se acota a las excepciones de las que tratan estos escenarios,
        # igual que en tests/bdd/test_invariantes.py: un `except Exception`
        # absorbería un fallo de programación ajeno y lo dejaría pasar por
        # el rechazo esperado.
        try:
            contexto_recorrido["resumen"] = recorrer_dia(
                cliente,
                dia=contexto_recorrido["dia"],
                page_size=contexto_recorrido["page_size"],
                al_recibir=contexto_recorrido["paginas"].append,
            )
        except (
            FiltroDeFechaIgnorado,
            PaginacionIncompleta,
            BeneficiarioAusente,
        ) as exc:
            contexto_recorrido["error"] = exc


@then("it is rejected as an ignored date filter")
def _rechazado_filtro_de_fecha(contexto_recorrido):
    assert isinstance(contexto_recorrido.get("error"), FiltroDeFechaIgnorado)
    # Rechazar es lanzar, no devolver: sin esto un recorrido que lanzara y
    # aun así entregara un resumen pasaría por bueno.
    assert "resumen" not in contexto_recorrido


@then("it is rejected as an absent beneficiario")
def _rechazado_beneficiario_ausente(contexto_recorrido):
    assert isinstance(contexto_recorrido.get("error"), BeneficiarioAusente)
    assert "resumen" not in contexto_recorrido


@then("no page is handed to the store")
def _ninguna_pagina_al_almacen(contexto_recorrido):
    assert contexto_recorrido["paginas"] == []


@then("only one page was ever requested")
def _una_sola_pagina_pedida(contexto_recorrido):
    """El recorrido se detiene en la página 0. Sin la comprobación de
    fecha pediría las tres y entregaría al almacén tres páginas de
    registros de otros días bajo la etiqueta `ventana` de este."""
    assert contexto_recorrido["pedidas"] == [(0, contexto_recorrido["page_size"])]


@then("it is rejected as an incomplete pagination naming the repeated record")
def _rechazado_por_pagina_repetida(contexto_recorrido):
    """Se comprueba el mensaje, no solo el tipo: `PaginacionIncompleta`
    tiene cuatro brazos y este escenario es de uno concreto. Sin mirar el
    mensaje, una guarda distinta que saltara por otra razón daría el
    escenario por verde."""
    error = contexto_recorrido.get("error")
    assert isinstance(error, PaginacionIncompleta)
    assert "mismo registro" in str(error)
    assert "resumen" not in contexto_recorrido


@then("the refusal comes at the repetition, not from a sum that would have matched")
def _rechazo_en_la_repeticion(contexto_recorrido):
    """Dos peticiones: la página 0 y la que la repite. El recorrido no
    llega a la tercera, que es donde la suma de longitudes habría
    alcanzado exactamente `totalElements` y el criterio 1 habría dado el
    día por completo con dos tercios sin descargar. La segunda aserción
    deja anclado que la trampa sigue siendo aritméticamente posible sobre
    esta fixture: si dejara de serlo, el escenario seguiría en verde sin
    probar nada."""
    assert len(contexto_recorrido["pedidas"]) == 2
    assert servidor_concesiones.TOTAL == contexto_recorrido["page_size"] * 3


@then(
    parsers.parse(
        "{recibidos:d} records are received, {registros:d} stored and "
        "{descartados:d} discarded by scope"
    )
)
def _resumen_del_recorrido(contexto_recorrido, recibidos, registros, descartados):
    """La cara positiva del alcance. Sin ella, tres guardas que solo saben
    rechazar quedarían satisfechas por un filtro que tirase el día entero:
    lo que hay que sostener es que descarta *y cuenta*."""
    resumen = contexto_recorrido["resumen"]
    assert resumen["recibidos"] == recibidos
    assert resumen["registros"] == registros
    assert resumen["descartados"] == descartados
    # Y lo que se entrega al almacén es lo mismo que dice el resumen, no
    # una cifra paralela: la suma por página tiene que cuadrar con él.
    assert sum(len(p.registros) for p in contexto_recorrido["paginas"]) == registros
    assert sum(p.descartados for p in contexto_recorrido["paginas"]) == descartados


# ---------------------------------------------------------------------------
# unidad-2-el-dia-pedido-es-el-dia-recibido.feature, escenario @red
# (toca la API real de BDNS)
# ---------------------------------------------------------------------------

#: El día de la fixture, en el formato que exige BDNS, y el mismo día con
#: el día y el mes intercambiados. El segundo no es un formato inválido
#: que la API rechace: es una fecha perfectamente legible que designa otro
#: día. Por eso `_fecha_bdns` existe y la conversión vive en un solo sitio.
DIA_RED = "03/09/2026"
DIA_RED_INTERCAMBIADO = "09/03/2026"
#: La cifra documentada (124471) no se duplica aquí: vive en el texto del
#: .feature y llega al step ya parseada, igual que el 26143 de
#: nada-filtra-hasta-probarlo.feature.


@given(
    "the live 'concesiones/busqueda' counts for 2026-09-03",
    target_fixture="contexto_fecha_red",
)
def _dado_conteos_en_vivo():
    with Cliente(reintentos=3, timeout=60.0) as cliente:
        yield {"cliente": cliente}


@when("counting the day as dd/mm/yyyy and the same day with day and month swapped")
def _cuenta_las_dos_fechas(contexto_fecha_red):
    cliente = contexto_fecha_red["cliente"]
    contexto_fecha_red["correcto"] = contar_concesiones(
        cliente, fechaDesde=DIA_RED, fechaHasta=DIA_RED
    )
    contexto_fecha_red["intercambiado"] = contar_concesiones(
        cliente, fechaDesde=DIA_RED_INTERCAMBIADO, fechaHasta=DIA_RED_INTERCAMBIADO
    )


@then("the two counts are non-negative integers and they differ")
def _los_dos_conteos_diferen(contexto_fecha_red):
    """La relación que siempre tiene que sostenerse, y la única que puede
    tumbar el escenario: las dos fechas designan días distintos, así que
    sus conteos no pueden ser el mismo número. Si algún día BDNS empezara
    a rechazar `09/03/2026`, la llamada lanzaría y este escenario se
    pondría en rojo -- que es lo correcto: la trampa que documenta
    `FiltroDeFechaIgnorado` habría cambiado y su docstring dejaría de ser
    cierto."""
    correcto = contexto_fecha_red["correcto"]
    intercambiado = contexto_fecha_red["intercambiado"]
    for medido in (correcto, intercambiado):
        assert isinstance(medido, int) and not isinstance(medido, bool)
        assert medido >= 0
    assert correcto != intercambiado


@then(
    parsers.parse(
        "the swapped day is reported against the documented figure of "
        "{documentado:d} records, warning only if it drifts more than 5%"
    )
)
def _reporta_el_dia_intercambiado(contexto_fecha_red, documentado):
    """No falla por deriva: BDNS es "de naturaleza dinámica ... sometidos a
    correcciones", y una cifra absoluta afirmada aquí se pondría roja por
    motivos correctos, se silenciaría y dejaría de proteger nada. Se
    informa como UserWarning con las tres cifras y se sigue."""
    medido = contexto_fecha_red["intercambiado"]
    gap = abs(medido - documentado) / documentado
    if gap > 0.05:
        warnings.warn(
            f"deriva en {DIA_RED_INTERCAMBIADO}: documentado={documentado}, "
            f"medido={medido}, gap={gap:.1%}",
            UserWarning,
            stacklevel=1,
        )


# ---------------------------------------------------------------------------
# unidad-2-cobertura-o-ninguna-cifra.feature (@db)
# ---------------------------------------------------------------------------


def _ingerir(conn, registros=None, *, dia, page_size):
    with _cliente_con(servidor_concesiones.servidor(registros)) as cliente:
        return ingerir_dia(conn, cliente, dia, page_size=page_size)


@given(
    parsers.parse("the day {dia} was ingested whole in pages of {page_size:d}"),
    target_fixture="contexto_cobertura",
)
def _dado_dia_ingerido_entero(conn, dia, page_size):
    _ingerir(conn, dia=date.fromisoformat(dia), page_size=page_size)
    return {"conn": conn, "ventana": dia}


@given(
    parsers.parse(
        "the day {dia} was ingested in pages of {page_size:d} with the third "
        "page blocked by the WAF"
    ),
    target_fixture="contexto_cobertura",
)
def _dado_dia_a_medias(conn, dia, page_size):
    """El día parcial que la decisión de confirmar por página produce a
    propósito: las dos primeras páginas están confirmadas y son
    observaciones válidas, y la ventana no puede declarar cobertura
    mientras esté a medias."""

    def alterar(numero, cuerpo):
        if numero == 2:
            return httpx.Response(200, content=b"<html>Rechazada</html>")
        return cuerpo

    with _cliente_con(servidor_concesiones.servidor(alterar=alterar)) as cliente:
        with pytest.raises(BloqueoWAF):
            ingerir_dia(
                conn, cliente, date.fromisoformat(dia), page_size=page_size
            )
    return {"conn": conn, "ventana": dia}


@given(
    parsers.parse(
        "the day {dia} was ingested whole in pages of {page_size:d} and then "
        "re-ingested after shrinking to {encogido:d} records"
    ),
    target_fixture="contexto_cobertura",
)
def _dado_dia_que_encoge(conn, dia, page_size, encogido):
    """Reproducción del Critical de la ronda 2: las páginas 0 y 1 reciben
    observación nueva y la página 2 ya no existe en la fuente, pero su
    observación vieja sigue en la tabla. Sumar la última observación de
    cada página da 580 para un día de 380."""
    jornada = date.fromisoformat(dia)
    _ingerir(conn, dia=jornada, page_size=page_size)
    _ingerir(
        conn,
        servidor_concesiones.registros_del_dia()[:encogido],
        dia=jornada,
        page_size=page_size,
    )
    return {"conn": conn, "ventana": dia}


@given(
    parsers.parse(
        "the day {dia} was ingested in pages of {chico:d} and then again in "
        "one page of {grande:d}"
    ),
    target_fixture="contexto_cobertura",
)
def _dado_dia_en_dos_recortes(conn, dia, chico, grande):
    jornada = date.fromisoformat(dia)
    _ingerir(conn, dia=jornada, page_size=chico)
    _ingerir(conn, dia=jornada, page_size=grande)
    return {"conn": conn, "ventana": dia}


@given("nothing has been ingested", target_fixture="contexto_cobertura")
def _dado_nada_ingerido(conn):
    assert _filas_l0(conn) == 0
    return {"conn": conn, "ventana": "2026-01-01"}


def _pedir_cobertura(contexto):
    try:
        contexto["cobertura"] = cobertura(
            contexto["conn"], ventana=contexto["ventana"]
        )
    except CoberturaIrreconciliable as exc:
        contexto["error"] = exc


@when("the coverage of that ventana is asked for")
def _pide_cobertura(contexto_cobertura):
    _pedir_cobertura(contexto_cobertura)


@when("the coverage of an unknown ventana is asked for")
def _pide_cobertura_desconocida(contexto_cobertura):
    _pedir_cobertura(contexto_cobertura)


@then(
    parsers.parse(
        "it refuses as irreconcilable, naming the {tiene:d} it holds against "
        "the {declarado:d} the source declares"
    )
)
def _rechaza_nombrando_las_dos_cifras(contexto_cobertura, tiene, declarado):
    """El mensaje tiene que llevar las dos cifras: un operador que lea "no
    cuadra" a secas no sabe por dónde empezar."""
    error = contexto_cobertura.get("error")
    assert isinstance(error, CoberturaIrreconciliable)
    assert str(tiene) in str(error) and str(declarado) in str(error)


@then(
    "it refuses as irreconcilable, distinguishing 'not ingested' from "
    "'having no registros'"
)
def _rechaza_distinguiendo_no_ingerida(contexto_cobertura):
    """Un cero con aspecto de dato es el cuarto invariante del proyecto al
    revés, y en la capa de lectura. La distinción tiene que estar en el
    mensaje, no solo en el tipo de la excepción."""
    error = contexto_cobertura.get("error")
    assert isinstance(error, CoberturaIrreconciliable)
    assert "no se ha ingerido" in str(error)
    assert "no tener registros" in str(error)


@then(
    parsers.parse(
        "it refuses as irreconcilable, naming both declared totals, "
        "{uno:d} and {otro:d}"
    )
)
def _rechaza_nombrando_los_dos_totales(contexto_cobertura, uno, otro):
    error = contexto_cobertura.get("error")
    assert isinstance(error, CoberturaIrreconciliable)
    assert str(uno) in str(error) and str(otro) in str(error)


@then("no coverage figure is produced")
def _sin_cifra_de_cobertura(contexto_cobertura):
    assert "cobertura" not in contexto_cobertura


@then(
    parsers.parse(
        "the coverage is {registros:d} organisations and {descartados:d} "
        "personas físicas over {total:d} declared"
    )
)
def _la_cobertura_cuadra(contexto_cobertura, registros, descartados, total):
    medida = contexto_cobertura["cobertura"]
    assert (medida["registros"], medida["descartados"]) == (registros, descartados)
    assert medida["total_elements"] == total
    # La frase publicable exige que los dos sumandos den el universo
    # declarado; si no, no habría cobertura que declarar.
    assert medida["recibidos"] == registros + descartados == total


@then(
    parsers.parse(
        "it is stated over the {paginas:d} page of {page_size:d} alone, not "
        "over the {mezcladas:d} pages of both slices"
    )
)
def _sobre_el_recorte_vigente(contexto_cobertura, paginas, page_size, mezcladas):
    """Lo que distingue el recorte vigente de la mezcla es el número de
    páginas: sumar las dos particiones daría cuatro y 477/523/1000. Las
    cuatro filas siguen en la tabla -- L0 no borra nada --, así que la
    comprobación es que la cobertura mira una sola partición, no que las
    otras hayan desaparecido."""
    medida = contexto_cobertura["cobertura"]
    assert (medida["paginas"], medida["page_size"]) == (paginas, page_size)
    assert _filas_l0(contexto_cobertura["conn"]) == mezcladas


@then(
    parsers.parse(
        "it is stated over the {paginas:d} pages of {page_size:d} that were "
        "ingested"
    )
)
def _sobre_las_paginas_ingeridas(contexto_cobertura, paginas, page_size):
    medida = contexto_cobertura["cobertura"]
    assert (medida["paginas"], medida["page_size"]) == (paginas, page_size)


# ---------------------------------------------------------------------------
# unidad-2-un-bug-no-es-una-anomalia-de-la-fuente.feature (@db)
# y los escenarios de persistencia de ninguna-persona-fisica-llega-a-disco
# ---------------------------------------------------------------------------

#: Nombre de la restricción que se añade en vivo para el escenario del
#: CHECK sin clasificar. Se comprueba dentro del propio paso que no está en
#: ninguna de las dos listas: si alguien la clasificara, el escenario
#: dejaría de probar lo que dice probar y tiene que enterarse.
CHECK_SIN_CLASIFICAR = "l0_paginas_prueba_sin_clasificar"


def _contexto_de_pagina(conn, **cambios):
    base = {
        "conn": conn,
        "registros": [UNA_ORGANIZACION],
        "descartados": 1,
        "page_size": 200,
        "pagina": 0,
        "total_elements": 2,
    }
    return {**base, **cambios}


@given(
    parsers.parse(
        "a page carrying {cuantos:d} registros saved with a 'page_size' of "
        "{page_size:d}"
    ),
    target_fixture="contexto_pagina",
)
def _dado_pagina_que_no_cabe(conn, cuantos, page_size):
    """Más filas de las que se pidieron. Es lo que produciría un `pageSize`
    que dejara de reconocerse, que es el modo de fallo rector de esta
    API: un fallo esperado de la fuente, no un error de programación."""
    registros = [
        {"id": i, "beneficiario": f"A{i:08d} ORG {i}"} for i in range(cuantos)
    ]
    return _contexto_de_pagina(
        conn,
        registros=registros,
        descartados=0,
        page_size=page_size,
        total_elements=cuantos,
    )


@given(
    "our own hash function has been broken into returning something that is "
    "not a sha256",
    target_fixture="contexto_pagina",
)
def _dado_hash_roto(conn, monkeypatch):
    monkeypatch.setattr(paginas_redactadas, "hash_canonico", lambda _canonico: "no-es-un-sha256")
    return _contexto_de_pagina(conn)


@given(
    "the table carries a CHECK constraint that is in neither list",
    target_fixture="contexto_pagina",
)
def _dado_check_sin_clasificar(conn, monkeypatch):
    """La rama por defecto, y la única que ningún otro test alcanza. El
    test de completitud de tests/db/test_paginas_redactadas.py garantiza que ninguna
    restricción *se quede* sin clasificar; lo que se fija aquí es qué pasa
    mientras una lo esté, que es la ventana en la que alguien añade una
    restricción en una migración y todavía no ha decidido de qué lado cae.

    La restricción se añade en vivo, sobre la base efímera de este test,
    en vez de en una migración: una migración la dejaría puesta para todo
    el proyecto y el test de completitud -- con razón -- se pondría rojo."""
    clasificadas = paginas_redactadas._CHECKS_DE_LA_FUENTE | paginas_redactadas._CHECKS_DE_ESTE_CODIGO
    assert CHECK_SIN_CLASIFICAR not in clasificadas

    with conn.cursor() as cur:
        cur.execute(
            f"ALTER TABLE l0_paginas ADD CONSTRAINT {CHECK_SIN_CLASIFICAR} "
            f"CHECK (parser_version <> 'sin-clasificar')"
        )
    conn.commit()
    monkeypatch.setattr(paginas_redactadas, "PARSER_VERSION", "sin-clasificar")
    return _contexto_de_pagina(conn)


@given(
    "a page whose registros include a masked beneficiario",
    target_fixture="contexto_pagina",
)
def _dado_pagina_con_persona_fisica(conn):
    return _contexto_de_pagina(
        conn,
        registros=[UNA_ORGANIZACION, UNA_PERSONA_FISICA],
        descartados=0,
        total_elements=2,
    )


@given(
    "a page whose registros are all organisations but whose serialisation "
    "reintroduces a masked beneficiario",
    target_fixture="contexto_pagina",
)
def _dado_serializacion_que_reintroduce(conn, monkeypatch):
    """La lista que llega está limpia y el texto que se escribiría no lo
    está. Es la única forma en que una lista ya filtrada podría acabar
    poniendo una persona física en disco, y es exactamente lo que la
    guarda distingue por leer el texto y no la lista: comprobar la lista
    aquí daría verde y escribiría la máscara."""
    limpios = [UNA_ORGANIZACION, OTRA_ORGANIZACION]
    envenenado = json.dumps(
        [*limpios, UNA_PERSONA_FISICA],
        sort_keys=True,
        ensure_ascii=False,
        separators=(",", ":"),
    )
    monkeypatch.setattr(paginas_redactadas, "serializar_canonico", lambda _registros: envenenado)
    return _contexto_de_pagina(
        conn, registros=limpios, descartados=0, total_elements=2
    )


@when("the page is saved")
def _guarda_la_pagina(contexto_pagina):
    # Acotado, igual que el resto de la suite: las tres excepciones de las
    # que tratan estos escenarios. Cualquier otra sube y revienta el test
    # a la vista, en vez de colarse como si fuera el rechazo esperado.
    try:
        contexto_pagina["estado"] = guardar_pagina(
            contexto_pagina["conn"],
            fuente=paginas_redactadas.FUENTE_BDNS,
            endpoint=bdns.ENDPOINT_CONCESIONES,
            ventana=servidor_concesiones.DIA.isoformat(),
            page_size=contexto_pagina["page_size"],
            pagina=contexto_pagina["pagina"],
            total_elements=contexto_pagina["total_elements"],
            registros=contexto_pagina["registros"],
            descartados=contexto_pagina["descartados"],
            source_url=SOURCE_URL_BDD,
        )
    except (PaginaIncoherente, PersonaFisicaEnL0, psycopg.errors.CheckViolation) as exc:
        contexto_pagina["error"] = exc


@then("it is refused as an incoherent página, inside the ErrorIngesta hierarchy")
def _rechazada_pagina_incoherente(contexto_pagina):
    error = contexto_pagina.get("error")
    assert isinstance(error, PaginaIncoherente)
    # Lo que hace útil el envoltorio: el `except ErrorIngesta` de la
    # unidad 3 tiene que poder capturarlo.
    assert isinstance(error, ErrorIngesta)
    assert "estado" not in contexto_pagina


@then("the message names the constraint that was violated")
def _el_mensaje_nombra_la_restriccion(contexto_pagina):
    """Envuelta no quiere decir anónima: el orquestador va a anotar esta
    página y seguir, así que la anotación tiene que decir qué restricción
    saltó o nadie podrá reconstruir después qué hizo la fuente."""
    mensaje = str(contexto_pagina["error"])
    nombradas = {c for c in paginas_redactadas._CHECKS_DE_LA_FUENTE if c in mensaje}
    assert nombradas == {"l0_paginas_cabe_en_su_pagina"}


@then("the CHECK violation propagates raw, outside the ErrorIngesta hierarchy")
def _sube_cruda(contexto_pagina):
    """Un bug no puede entrar por la puerta de "la fuente devolvió algo
    raro: anótalo y sigue". Si lo hiciera, la unidad 3 se saltaría la
    página y continuaría la descarga con la función estropeada."""
    error = contexto_pagina.get("error")
    assert isinstance(error, psycopg.errors.CheckViolation)
    assert not isinstance(error, ErrorIngesta)
    assert "estado" not in contexto_pagina


@then("it is refused as a persona física in L0")
def _rechazada_persona_fisica(contexto_pagina):
    error = contexto_pagina.get("error")
    assert isinstance(error, PersonaFisicaEnL0)
    assert "estado" not in contexto_pagina


@then("nothing is written")
def _nada_escrito(contexto_pagina):
    """Aquí la guarda salta *antes* de tocar la base de datos, así que la
    tabla vacía es afirmación nuestra y no de Postgres: retirar
    `_verificar_sin_personas_fisicas` escribe la fila y este paso se cae."""
    assert _filas_l0(contexto_pagina["conn"]) == 0


@then("nothing is written and the connection is left usable for the next page")
def _nada_escrito_y_conexion_utilizable(contexto_pagina):
    """Dos afirmaciones, y la segunda es la que pesa.

    Que la fila rechazada no esté es cosa de Postgres, no nuestra: una
    violación de CHECK no puede escribir. Lo que sí es nuestro es que la
    conexión vuelva utilizable -- `guardar_pagina` hace rollback antes de
    relanzar --, porque el orquestador de la unidad 3 captura el fallo
    envuelto y sigue con la página siguiente, y una conexión en
    transacción abortada tumbaría también esa página por un motivo que no
    tiene nada que ver con ella.

    Leer la tabla comprueba las dos cosas de una vez: sobre una
    transacción abortada la propia lectura lanza InFailedSqlTransaction.
    Se hace explícito con una segunda sentencia para que la intención no
    quede escondida en un efecto lateral de la primera. Verificado
    retirando el `conn.rollback()` del manejador de CheckViolation: los
    tres escenarios de este fichero se ponen en rojo."""
    conn = contexto_pagina["conn"]
    assert _filas_l0(conn) == 0
    with conn.cursor() as cur:
        cur.execute("SELECT 1")
        assert cur.fetchone() == (1,)
