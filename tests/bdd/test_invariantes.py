"""Bindings de pytest-bdd para los cuatro invariantes de diseño del
proyecto: 'forma antes que estado', 'nada filtra hasta probarlo', 'un
conteo fallido nunca es cero' y 'un vacío sospechoso es un error'.

Los `.feature` en tests/bdd/features/invariantes/ llevan el registro que fija
la decisión 3 del diseño: palabras clave en inglés, sustantivos de dominio
en español, verbatim. Este módulo (comentarios y docstrings) sigue la
convención del resto de la suite: español, como los ficheros que ata.

Ver docs/superpowers/specs/2026-09-12-bdd-gherkin-design.md.
"""

import json
import warnings
from datetime import date
from pathlib import Path

import httpx
import pytest
from psycopg import sql
from pytest_bdd import given, parsers, scenarios, then, when

from boe_agent.db.migraciones import DIRECTORIO_POR_DEFECTO, aplicar
from boe_agent.db.taxonomias import LoteMenguado, LoteVacio, cargar
from boe_agent.fuentes.bdns import VentanaVacia, contar_concesiones, recorrer_dia
from boe_agent.red.cliente import (
    AusenciaEsperada,
    BloqueoWAF,
    Cliente,
    RespuestaInvalida,
)

scenarios("features/invariantes/forma-antes-que-estado.feature")
scenarios("features/invariantes/conteo-fallido-nunca-es-cero.feature")
scenarios("features/invariantes/nada-filtra-hasta-probarlo.feature")
scenarios("features/invariantes/vacio-sospechoso-es-error.feature")

URL_PRUEBA = "https://example.test/api"

# ---------------------------------------------------------------------------
# forma-antes-que-estado.feature
# ---------------------------------------------------------------------------

# Copia mínima de la página real de bloqueo del WAF (ver tests/red/test_cliente.py):
# deliberadamente independiente de ese módulo, para que esta suite no
# dependa de otra suite de test para su propio fixture.
PAGINA_WAF_BDD = (
    "<html>\n\t<head>\n\t\t<title>P&aacute;gina Rechazada</title>\n"
    "\t</head>\n\t<body><h1>Acceso Denegado</h1>\n"
    "<b>Explicaci&oacute;n:</b> La petici\xf3n realizada incumple alguna "
    "pol\xedtica de seguridad de la organizaci\xf3n</body></html>"
).encode("iso-8859-1")


@given("a response with status 200 and the WAF rejection page as body", target_fixture="contexto")
def _dado_waf():
    return {"status": 200, "cuerpo": PAGINA_WAF_BDD}


@given(
    "a response with status 200 and body leading whitespace followed by the WAF rejection page",
    target_fixture="contexto",
)
def _dado_waf_con_espacios():
    return {"status": 200, "cuerpo": b"\n  \t" + PAGINA_WAF_BDD}


@given(
    "a response with status 200 and a valid UTF-8 JSON body containing a non-ASCII character",
    target_fixture="contexto",
)
def _dado_utf8():
    cuerpo = '{"content":[{"beneficiario":"CRUZ ROJA ESPAÑOLA"}],"advertencia":"x"}'
    return {"status": 200, "cuerpo": cuerpo.encode("utf-8")}


@given(
    "a response with status 500 and a latin-1 body that is not valid UTF-8",
    target_fixture="contexto",
)
def _dado_latin1_error():
    # \xf3 ('ó' en latin-1) no es una secuencia UTF-8 válida por sí sola: si
    # algo llegase a intentar decodificarla como UTF-8, lanzaría
    # UnicodeDecodeError. El paso 4 (status >= 400) debe interceptarla antes.
    cuerpo = "Error de servidor: petici\xf3n rechazada".encode("latin-1")
    return {"status": 500, "cuerpo": cuerpo}


@given("a response with status 200 and the JSON scalar 'null' as body", target_fixture="contexto")
def _dado_escalar():
    return {"status": 200, "cuerpo": b"null"}


@given(
    "a response with status 200 and a paged envelope without 'advertencia'",
    target_fixture="contexto",
)
def _dado_sobre_sin_advertencia():
    return {"status": 200, "cuerpo": b'{"content":[],"totalElements":0}'}


@given("a response with status 404 and an empty body", target_fixture="contexto")
def _dado_404():
    return {"status": 404, "cuerpo": b""}


@given(
    "a response with status 404 and the WAF rejection page as body",
    target_fixture="contexto",
)
def _dado_404_con_pagina_waf():
    """El único caso que distingue el orden del paso 2 y el del paso 3.

    Todas las demás escenas de esta feature dejan el par 2-3 sin fijar: la
    del WAF trae un 200, así que el peldaño del 404 no se ejecuta se ponga
    donde se ponga, y la del 404 trae el cuerpo vacío, que no empieza por
    `<html`. Medido el 2026-09-16 bajando el paso 2 por debajo del 3: la
    tanda entera seguía verde.
    """
    return {"status": 404, "cuerpo": PAGINA_WAF_BDD}


@given("a response with status 204 and an empty body", target_fixture="contexto")
def _dado_204_vacio():
    return {"status": 204, "cuerpo": b""}


@given("a response with status 204 and a whitespace-only body", target_fixture="contexto")
def _dado_204_solo_espacios():
    # Espejo de tests/red/test_cliente.py::TestCuerpoVacio.test_cuerpo_de_solo_espacios_tambien_se_rechaza:
    # el paso 5 compara `contenido.strip()`, no `contenido` a secas, así que
    # espacios-y-nada-más tiene que caer por el mismo peldaño que un cuerpo
    # de longitud cero.
    return {"status": 204, "cuerpo": b"   \n\t  "}


def _ejecutar(contexto, *, exige_advertencia, reintentos=1):
    intentos = {"n": 0}

    def handler(request):
        intentos["n"] += 1
        return httpx.Response(contexto["status"], content=contexto["cuerpo"])

    cliente = Cliente(transport=httpx.MockTransport(handler), reintentos=reintentos, espera_base=0)
    try:
        contexto["valor"] = cliente.get_json(URL_PRUEBA, exige_advertencia=exige_advertencia)
    except Exception as exc:
        contexto["error"] = exc
    finally:
        cliente.cerrar()
    contexto["intentos"] = intentos["n"]


@when("the client requests the JSON")
def _pide_json(contexto):
    _ejecutar(contexto, exige_advertencia=False)


@when("the client requests the JSON demanding 'advertencia'")
def _pide_json_advertencia(contexto):
    _ejecutar(contexto, exige_advertencia=True)


@when("the client requests the JSON allowing 5 retries")
def _pide_json_con_reintentos(contexto):
    _ejecutar(contexto, exige_advertencia=False, reintentos=5)


@then("it is rejected as a WAF block")
def _rechazado_waf(contexto):
    assert isinstance(contexto.get("error"), BloqueoWAF)


@then("the data decodes and keeps the non-ASCII character")
def _decodifica_ok(contexto):
    assert "error" not in contexto
    assert contexto["valor"]["content"][0]["beneficiario"].endswith("ESPAÑOLA")


@then("it is rejected as an invalid response, never as a decoding error")
def _rechazado_invalida_sin_decodificar(contexto):
    """Cubre dos peldaños distintos de la escalera de forma-antes-que-estado
    que comparten la misma garantía -- el mensaje nombra el status y nunca
    habla de JSON/UTF-8 -- porque en ninguno de los dos se llega a intentar
    decodificar: el paso 4 (status >= 400) intercepta el cuerpo en latin-1
    antes de decodificar, y el paso 5 (cuerpo vacío) intercepta un 204/200
    sin cuerpo antes de decodificar. Generalizado sobre `contexto["status"]`
    en vez de un valor fijo para poder atar los dos casos al mismo step."""
    error = contexto.get("error")
    assert isinstance(error, RespuestaInvalida)
    assert str(contexto["status"]) in str(error)
    assert "UTF-8" not in str(error)
    assert "JSON" not in str(error)


@then("it is rejected as an invalid response")
def _rechazado_invalida(contexto):
    assert isinstance(contexto.get("error"), RespuestaInvalida)


@then("it is rejected as an expected absence")
def _rechazado_ausencia(contexto):
    assert isinstance(contexto.get("error"), AusenciaEsperada)


@then("the request is attempted only once")
def _un_solo_intento(contexto):
    assert contexto["intentos"] == 1


@then("the request is attempted 5 times")
def _cinco_intentos(contexto):
    """La consecuencia que hace visible el orden, no sólo el tipo de error.

    Un bloqueo del WAF es transitorio y se reintenta; una ausencia esperada
    no. Si el paso 2 cayera por debajo del 3, este mismo cuerpo saldría por
    `AusenciaEsperada` **con un solo intento**, y un día que la fuente no
    llegó a servir quedaría anotado como un día que legítimamente no existe.
    """
    assert contexto["intentos"] == 5


# ---------------------------------------------------------------------------
# conteo-fallido-nunca-es-cero.feature
# ---------------------------------------------------------------------------


@given(
    "a 'total_elements' request that the server answers with a WAF block",
    target_fixture="contexto_conteo",
)
def _dado_conteo_waf():
    cliente = Cliente(
        transport=httpx.MockTransport(lambda r: httpx.Response(200, content=PAGINA_WAF_BDD)),
        reintentos=1,
        espera_base=0,
    )
    return {"cliente": cliente}


@given(
    "three 'finalidad' counts to add up, where the second one fails",
    target_fixture="contexto_conteo",
)
def _dado_tres_conteos_falla_el_segundo():
    llamadas = {"n": 0}

    def handler(request):
        llamadas["n"] += 1
        if llamadas["n"] == 2:
            return httpx.Response(500, content=b"Internal Server Error")
        return httpx.Response(
            200, content=b'{"content":[],"totalElements":10,"advertencia":"x"}'
        )

    cliente = Cliente(transport=httpx.MockTransport(handler), reintentos=1, espera_base=0)
    return {"cliente": cliente, "llamadas": llamadas, "ids_finalidad": [12, 15, 21]}


@when("the client asks for the count")
def _pide_conteo(contexto_conteo):
    cliente = contexto_conteo["cliente"]
    try:
        contexto_conteo["valor"] = cliente.total_elements(URL_PRUEBA)
    except Exception as exc:
        contexto_conteo["error"] = exc
    finally:
        cliente.cerrar()


@when("the caller tries to accumulate the total")
def _acumula_total(contexto_conteo):
    cliente = contexto_conteo["cliente"]
    total = 0
    # Patrón de acumulación tal cual lo haría un llamante real: sumar
    # `total_elements` de varios 'finalidad' en un bucle. Desde la unidad 2
    # sí hay funciones de producción que acumulan (`bdns.recorrer_dia` suma
    # las longitudes de `content` contra `totalElements`, y `paginas_redactadas.cobertura`
    # suma páginas contra el total registrado); las dos descansan en el
    # mismo contrato que este escenario protege -- Cliente.total_elements
    # lanza, nunca devuelve 0 -- y ninguna de las dos toma el camino de
    # este bucle, así que se conserva tal cual.
    try:
        for id_ in contexto_conteo["ids_finalidad"]:
            total += cliente.total_elements(URL_PRUEBA, params={"finalidad": id_})
        contexto_conteo["valor"] = total
    except Exception as exc:
        contexto_conteo["error"] = exc
    finally:
        cliente.cerrar()


@then("it raises instead of returning a count")
def _lanza_no_cuenta(contexto_conteo):
    assert isinstance(contexto_conteo.get("error"), BloqueoWAF)
    assert "valor" not in contexto_conteo


@then("it raises before completing the sum")
def _lanza_antes_de_sumar(contexto_conteo):
    assert isinstance(contexto_conteo.get("error"), RespuestaInvalida)
    # Se detiene en la segunda llamada: la tercera nunca llega a hacerse.
    assert contexto_conteo["llamadas"]["n"] == 2


@then("no partial or zero-filled total is produced")
def _sin_total_parcial(contexto_conteo):
    assert "valor" not in contexto_conteo


# ---------------------------------------------------------------------------
# nada-filtra-hasta-probarlo.feature (@red -- toca la API real de BDNS)
# ---------------------------------------------------------------------------

# Mismo día que tests/fuentes/test_filtros_diferenciales.py, y por el mismo motivo:
# ya asentado (sin riesgo de truncamiento por publicación tardía) y probado
# en vivo con un finalidad real no vacío. "Day-scoped, never year-scoped":
# ver docs/superpowers/specs/ingestion/08-measurements.md:133 y
# docs/superpowers/specs/ingestion/04-sync.md:63.
DIA_BDD = "15/07/2025"
MES_DESDE_BDD = "01/07/2025"
MES_HASTA_BDD = "31/07/2025"
# La cifra documentada (26143) no se duplica aquí como constante: vive en
# una sola parte, el texto del .feature, y este step la recibe ya
# parseada como argumento. Ver el comentario junto al escenario en
# nada-filtra-hasta-probarlo.feature.


@given("the live 'concesiones/busqueda' count for 2025-07-15", target_fixture="contexto_red")
def _dado_endpoint_red():
    with Cliente(reintentos=3, timeout=60.0) as cliente:
        yield {"cliente": cliente}


@when("counting with a bogus 'finalidad' id")
def _cuenta_finalidad_bogus(contexto_red):
    contexto_red["bogus"] = contar_concesiones(
        contexto_red["cliente"], finalidad=999, fechaDesde=DIA_BDD, fechaHasta=DIA_BDD
    )


@when("counting with a real 'finalidad' id and with no filter at all")
def _cuenta_finalidad_real_y_base(contexto_red):
    contexto_red["real"] = contar_concesiones(
        contexto_red["cliente"], finalidad=12, fechaDesde=DIA_BDD, fechaHasta=DIA_BDD
    )
    contexto_red["base"] = contar_concesiones(
        contexto_red["cliente"], fechaDesde=DIA_BDD, fechaHasta=DIA_BDD
    )


@when("counting the day alone and counting the whole of July 2025, both unfiltered")
def _cuenta_dia_y_mes(contexto_red):
    contexto_red["dia"] = contar_concesiones(
        contexto_red["cliente"], fechaDesde=DIA_BDD, fechaHasta=DIA_BDD
    )
    contexto_red["mes"] = contar_concesiones(
        contexto_red["cliente"], fechaDesde=MES_DESDE_BDD, fechaHasta=MES_HASTA_BDD
    )


@when("counting with an unrecognised parameter and with no filter at all")
def _cuenta_parametro_desconocido(contexto_red):
    contexto_red["con_parametro_desconocido"] = contar_concesiones(
        contexto_red["cliente"], ZZZbogus=1, fechaDesde=DIA_BDD, fechaHasta=DIA_BDD
    )
    contexto_red["base"] = contar_concesiones(
        contexto_red["cliente"], fechaDesde=DIA_BDD, fechaHasta=DIA_BDD
    )


@when("counting the day with no filter at all")
def _cuenta_dia_sin_filtro(contexto_red):
    contexto_red["dia"] = contar_concesiones(
        contexto_red["cliente"], fechaDesde=DIA_BDD, fechaHasta=DIA_BDD
    )


@then("the count is exactly 0")
def _cuenta_es_cero(contexto_red):
    assert contexto_red["bogus"] == 0


@then("the filtered count is strictly greater than 0 and strictly less than the unfiltered count")
def _filtrado_entre_cero_y_base(contexto_red):
    assert 0 < contexto_red["real"] < contexto_red["base"]


@then("the day's count is strictly less than the month's count")
def _dia_menor_que_mes(contexto_red):
    assert contexto_red["dia"] < contexto_red["mes"]


@then("both counts are equal, documenting the trap")
def _parametro_desconocido_no_filtra(contexto_red):
    assert contexto_red["con_parametro_desconocido"] == contexto_red["base"]


@then(
    parsers.parse(
        "the count is a non-negative integer, reported against the documented "
        "figure of {documentado:d} records, warning only if it drifts more than 5%"
    )
)
def _reporta_contra_lo_documentado(contexto_red, documentado):
    """No falla por deriva -- BDNS es "de naturaleza dinámica ... sometidos
    a correcciones" -- solo por una relación rota. La deriva se informa
    como UserWarning con las tres cifras (documentada, medida, porcentaje)
    y nunca tira el escenario abajo.

    La relación que sí tiene que sostenerse siempre -- y por tanto puede
    hacer fallar el escenario -- es que lo medido sea un conteo válido: un
    entero no negativo. Sin esta aserción el escenario no tiene ninguna
    forma de fallar por sí mismo (sería vacuo por construcción) si
    `contar_concesiones` empezara a devolver, por ejemplo, `None` o un
    conteo negativo sin lanzar."""
    medido = contexto_red["dia"]
    assert isinstance(medido, int) and not isinstance(medido, bool)
    assert medido >= 0

    gap = abs(medido - documentado) / documentado
    if gap > 0.05:
        warnings.warn(
            f"deriva en 2025-07-15: documentado={documentado}, medido={medido}, "
            f"gap={gap:.1%}",
            UserWarning,
            stacklevel=1,
        )


# ---------------------------------------------------------------------------
# vacio-sospechoso-es-error.feature (@db -- Postgres real vía testcontainers)
# ---------------------------------------------------------------------------

FIXTURES_BDD = Path(__file__).resolve().parents[1] / "fixtures"
SOURCE_URL_FINALIDADES = "https://www.infosubvenciones.es/bdnstrans/api/finalidades"


def _finalidades_bdd() -> list[dict]:
    return json.loads((FIXTURES_BDD / "finalidades.json").read_text(encoding="utf-8"))


def _filas_bdd(conn, tabla: str) -> list[dict]:
    with conn.cursor() as cur:
        cur.execute(
            sql.SQL("SELECT id, valid_to FROM {} ORDER BY id, valid_from").format(
                sql.Identifier(tabla)
            )
        )
        return [{"id": fila[0], "valid_to": fila[1]} for fila in cur.fetchall()]


@pytest.fixture
def conn(conexion_bd):
    """Conexión con las migraciones ya aplicadas -- mismo patrón que
    tests/db/test_taxonomias.py, redefinido aquí porque tests/conftest.py no
    se toca (ver el brief de esta tarea)."""
    aplicar(conexion_bd, DIRECTORIO_POR_DEFECTO)
    return conexion_bd


@given("no 'finalidades' are loaded yet", target_fixture="carga")
def _dado_tabla_vacia(conn):
    assert _filas_bdd(conn, "finalidades") == []
    return {"conn": conn}


@given("the 'finalidades' taxonomy is loaded with all 21 records", target_fixture="carga")
def _dado_taxonomia_cargada(conn):
    registros = _finalidades_bdd()
    cargar(conn, "finalidades", registros, SOURCE_URL_FINALIDADES)
    return {"conn": conn, "registros": registros}


def _intentar_cargar_bdd(carga, lote):
    # Se acota a las dos excepciones de las que tratan estos escenarios. Un
    # `except Exception` a secas absorbería también un fallo de programación
    # ajeno a LoteVacio/LoteMenguado y lo dejaría pasar como si fuera el
    # rechazo esperado; acotado, ese fallo se propaga y el test revienta
    # visiblemente en vez de esconderse detrás de una aserción que por
    # casualidad seguía en verde.
    try:
        cargar(carga["conn"], "finalidades", lote, SOURCE_URL_FINALIDADES)
    except (LoteVacio, LoteMenguado) as exc:
        carga["error"] = exc


@when("the batch to load is empty")
def _cuando_lote_vacio(carga):
    _intentar_cargar_bdd(carga, [])


@when("the batch to load keeps only 3 of the 21 records")
def _cuando_lote_truncado(carga):
    _intentar_cargar_bdd(carga, carga["registros"][:3])


@when("the batch to load has 21 records whose ids are disjoint from the live ones")
def _cuando_lote_ids_ajenos(carga):
    # El agujero de C-1: mismo tamaño de lote, ids completamente distintos.
    # `len(registros) >= UMBRAL_MERMA * len(actuales)` se cumple igual, así
    # que solo la cuenta de supervivientes (no de llegadas) lo detecta.
    otros = [{**r, "id": r["id"] + 1000} for r in carga["registros"]]
    _intentar_cargar_bdd(carga, otros)


@then("loading raises LoteVacio")
def _entonces_lanza_lote_vacio(carga):
    assert isinstance(carga.get("error"), LoteVacio)


@then("loading raises LoteMenguado")
def _entonces_lanza_lote_menguado(carga):
    assert isinstance(carga.get("error"), LoteMenguado)


@then(
    parsers.parse(
        "loading raises LoteMenguado naming {supervivientes:d} survivors of {actuales:d}"
    )
)
def _entonces_lanza_lote_menguado_con_mensaje(carga, supervivientes, actuales):
    error = carga.get("error")
    assert isinstance(error, LoteMenguado)
    assert f"conserva {supervivientes} de las {actuales}" in str(error)


@then("the table stays empty")
def _entonces_tabla_vacia(carga):
    assert _filas_bdd(carga["conn"], "finalidades") == []


@then("all 21 previously live records still have 'valid_to' NULL")
def _entonces_sin_tombstones(carga):
    """Compara conjuntos de ids, no un recuento. `LoteMenguado` mide
    supervivientes -- estos ids concretos siguen vigentes -- no cuántas
    filas resulten vigentes por la razón que sea; el step tiene que medir
    lo mismo que la propiedad que protege, o certifica una cantidad
    correcta sobre los ids equivocados.

    Este es exactamente el hallazgo Critical de la ronda 2 de revisión: bajo
    la mutación C-1 (la guarda revertida a la fórmula de llegadas), el lote
    de ids ajenos tumba los 21 ids originales e inserta 21 ids nuevos, así
    que "hay 21 filas vigentes" sigue siendo cierto -- son las 21 filas
    equivocadas. Verificado a mano reproduciendo esa mutación (sin tocar
    src/boe_agent/db/taxonomias.py): con la aserción vieja de recuento el
    step pasaba; con esta, falla, sin apoyarse en ningún step hermano."""
    ids_originales = {r["id"] for r in carga["registros"]}
    filas = _filas_bdd(carga["conn"], "finalidades")
    vigentes = {f["id"] for f in filas if f["valid_to"] is None}
    assert vigentes == ids_originales


@then("no version event is recorded: no row is tombstoned and no row is added")
def _entonces_sin_evento_de_version(carga):
    """"Ningún evento de versión" quiere decir dos cosas a la vez -- ninguna
    fila tumbada (ni un UPDATE de valid_to) y ninguna fila nueva insertada
    -- no solo que el recuento total cuadre. Un recuento de 21 sigue
    cuadrando si, por ejemplo, alguna fila se tumbase y se reinsertase con
    el mismo id (dos filas para ese id, pero 21 igual si otra desapareciera
    del todo); esta aserción lo distingue mirando `valid_to` fila a fila,
    no solo `len(filas)`."""
    filas = _filas_bdd(carga["conn"], "finalidades")
    assert all(f["valid_to"] is None for f in filas), (
        "ninguna fila debía quedar tumbada: el lote se rechazó antes de escribir"
    )
    assert len(filas) == len(carga["registros"]), (
        "no debía aparecer ninguna fila nueva: el lote se rechazó antes de escribir"
    )


@then("the table still holds exactly 21 rows in total")
def _entonces_21_filas_en_total(carga):
    assert len(_filas_bdd(carga["conn"], "finalidades")) == 21


# ---------------------------------------------------------------------------
# vacio-sospechoso-es-error.feature, grano de ventana (sin base de datos)
# ---------------------------------------------------------------------------
#
# El mismo invariante que los escenarios de arriba, un grano más arriba:
# allí es el cargador negándose a aplicar un lote, aquí es el recorrido
# negándose a dar por bueno un día que la fuente declara vacío. Este no
# necesita Postgres -- el recorrido tiene que rechazar *antes* de que
# nada llegue al almacén --, y por eso `@db` bajó en el .feature de la
# Feature a los escenarios que sí lo necesitan.


@given(
    "'concesiones/busqueda' answers with 'totalElements' 0 for the day",
    target_fixture="contexto_ventana",
)
def _dado_ventana_vacia():
    sobre = {
        "content": [],
        "totalElements": 0,
        "totalPages": 0,
        "last": True,
        "number": 0,
        "size": 200,
        "advertencia": "de naturaleza dinámica ... sometidos a correcciones",
    }
    contexto = {"paginas": [], "peticiones": 0}

    def handler(request):
        contexto["peticiones"] += 1
        return httpx.Response(200, content=json.dumps(sobre).encode("utf-8"))

    contexto["cliente"] = Cliente(
        transport=httpx.MockTransport(handler), reintentos=1
    )
    return contexto


@when("the day is traversed")
def _recorre_la_ventana(contexto_ventana):
    try:
        contexto_ventana["resumen"] = recorrer_dia(
            contexto_ventana["cliente"],
            dia=date(2026, 9, 3),
            page_size=200,
            al_recibir=contexto_ventana["paginas"].append,
        )
    except VentanaVacia as exc:
        contexto_ventana["error"] = exc
    finally:
        contexto_ventana["cliente"].cerrar()


@then("it is rejected as a suspiciously empty ventana")
def _rechazada_ventana_vacia(contexto_ventana):
    assert isinstance(contexto_ventana.get("error"), VentanaVacia)


@then("no page is handed to the store")
def _ninguna_pagina_entregada(contexto_ventana):
    assert contexto_ventana["paginas"] == []


@then("no summary of zeros is returned")
def _sin_resumen_de_ceros(contexto_ventana):
    """Lo que hacía grave al defecto no era la ausencia de filas, sino el
    resumen en ceros con aspecto sano: el recorrido se declaraba completo
    sobre una ventana de la que no se sabe nada."""
    assert "resumen" not in contexto_ventana
