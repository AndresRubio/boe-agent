"""Bindings de pytest-bdd para tres de los cuatro invariantes de diseño del
proyecto: 'forma antes que estado', 'un conteo fallido nunca es cero' y 'un
vacío sospechoso es un error' (este último, en su grano de ventana).

El cuarto, 'nada filtra hasta probarlo', no tiene `.feature` desde la
decisión B (2026-10-14, una sola copia de cada test): sus escenarios `@red`
repetían contra BDNS en vivo lo que ya pide
`tests/fuentes/test_filtros_diferenciales.py`, que comprueba además cada
extremo de la ventana de fechas por separado. Por lo mismo, el grano de lote
de 'un vacío sospechoso' vive sólo en `tests/db/test_taxonomias.py::TestCargar`.

Los `.feature` en tests/bdd/features/invariantes/ llevan el registro que fija
la decisión 3 del diseño: palabras clave en inglés, sustantivos de dominio
en español, verbatim. Este módulo (comentarios y docstrings) sigue la
convención del resto de la suite: español, como los ficheros que ata.

Ver docs/superpowers/specs/2026-09-12-bdd-gherkin-design.md.
"""

import json
from datetime import date

import httpx
from pytest_bdd import given, scenarios, then, when

from boe_agent.fuentes.bdns import VentanaVacia, recorrer_dia
from boe_agent.red.cliente import (
    AusenciaEsperada,
    BloqueoWAF,
    Cliente,
    RespuestaInvalida,
    PARADA_POR_BLOQUEO,
    Parada,
)

scenarios("features/invariantes/forma-antes-que-estado.feature")
scenarios("features/invariantes/conteo-fallido-nunca-es-cero.feature")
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
    # El paso 5 compara `contenido.strip()`, no `contenido` a secas, así que
    # espacios-y-nada-más tiene que caer por el mismo peldaño que un cuerpo
    # de longitud cero. Este escenario es lo único que lo fija: con
    # `if not contenido:` el cuerpo caería al paso 6, que también lanza
    # RespuestaInvalida, pero hablando de JSON y sin nombrar el status, y eso
    # sólo lo mira el `Then` de abajo. El test unitario gemelo, que sólo
    # miraba el tipo, se fue con la decisión B (2026-10-14).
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
        contexto["parada"] = cliente.parada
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


@then("the client stops at the block")
def _parado_por_el_bloqueo(contexto):
    """La consecuencia que hace visible el orden, no sólo el tipo de error.

    Un bloqueo para el cliente a la primera petición (diseño T1 §2.1); una
    ausencia esperada no lo para. Si el paso 2 cayera por debajo del 3, este
    mismo cuerpo saldría por `AusenciaEsperada` con el cliente en pie, y un
    día que la fuente no llegó a servir quedaría anotado como un día que
    legítimamente no existe.
    """
    assert contexto["parada"] == Parada(PARADA_POR_BLOQUEO, 1)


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


@then("it raises before completing the sum")
def _lanza_antes_de_sumar(contexto_conteo):
    assert isinstance(contexto_conteo.get("error"), RespuestaInvalida)
    # Se detiene en la segunda llamada: la tercera nunca llega a hacerse.
    assert contexto_conteo["llamadas"]["n"] == 2


@then("no partial or zero-filled total is produced")
def _sin_total_parcial(contexto_conteo):
    assert "valor" not in contexto_conteo


# ---------------------------------------------------------------------------
# vacio-sospechoso-es-error.feature, grano de ventana (sin base de datos)
# ---------------------------------------------------------------------------
#
# El recorrido negándose a dar por bueno un día que la fuente declara vacío.
# No necesita Postgres -- el recorrido tiene que rechazar *antes* de que
# nada llegue al almacén --. El grano de lote del mismo invariante (el
# cargador de taxonomías negándose a aplicar un lote) vive en
# tests/db/test_taxonomias.py::TestCargar desde la decisión B.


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
