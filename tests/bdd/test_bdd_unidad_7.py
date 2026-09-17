"""Bindings de pytest-bdd para las puertas de aceptación de la unidad 7
(«descubrimiento y descarga del BOE»).

Los tres ficheros `.feature` de la unidad cubren los **nueve** criterios
del §4 del diseño, más una forma que el plan no pudo enumerar porque se
midió después de escribirlo:

* el conjunto declarado se almacena entero (criterios 1, 2, 7, 8 y 9, y el
  día cuya 5A cuelga de `texto`);
* un día incompleto no sale cero (criterio 6, con su contrapeso);
* el domingo se observa (criterios 3, 4 y 5).

## La regla que ordena este fichero

**Un criterio de aceptación no se acredita con el parte de la cosa que se
está juzgando.** Aquí eso tiene una forma concreta y es la razón de ser del
criterio 1: los dos lados de la comparación no pueden salir del mismo
recorrido. El lado declarado lo lee `declarados_en_crudo` con una expresión
regular **sobre los bytes que el transporte sirvió**, sin tocar
`identificadores_5a`; el lado almacenado sale de un `SELECT` sobre
`l0_documentos`. Derivar los dos del recorrido deja invisible para el
criterio justo el defecto que el criterio existe para cazar -- el mismo
límite de predicado que `paginas_redactadas.py` documenta para
`PersonaFisicaEnL0`.

Lo mismo vale para el criterio 7: las sentencias se cuentan interponiendo
una conexión que las apunta, no creyéndole a `guardar_documento` cuando
dice `"sin_cambios"`.

## La población, y cómo cada escenario puede fallar

Todo corre sobre `tests/fixtures/boe/`, capturado en vivo el 2026-09-16 con
toda persona física fabricada (D7-7). Las cifras de la fixtura están
medidas y se afirman como control positivo, para que una fixtura que derive
rompa estos escenarios en vez de jubilarlos en silencio: 46 anuncios
declarados el 2025-03-12, 7 de sus 15 departamentos de la 5A colgando un
objeto suelto de `item`, y 1 anuncio el 2025-08-15 colgando de `texto`.

## Andamiaje propio

Mismo criterio que `test_ingesta_de_un_dia.py`, `test_backfill.py` y los
demás: este módulo no depende de ningún otro fichero de test para su
andamiaje aunque `tests/comandos/test_recogida_boe.py` tenga ayudantes
equivalentes. Son ficheros de test, no una librería, y una dependencia
entre tandas podría romper ésta por un cambio pensado para la otra.

No sale ni un socket salvo en el escenario `@red`, que la tanda por defecto
deselecciona (`addopts = -m 'not red'`).

Registro fijo: palabras clave en inglés, sustantivos del dominio en español
y literales; comentarios y docstrings en español. Las etiquetas van en los
escenarios y nunca en la Feature.
"""

from __future__ import annotations

import hashlib
import json
import re
import sys
from datetime import date
from pathlib import Path

import httpx
import pytest
from pytest_bdd import given, parsers, scenarios, then, when

from boe_agent.comandos import recogida_boe
from boe_agent.db import documentos_integros as docs
from boe_agent.db.migraciones import DIRECTORIO_POR_DEFECTO, aplicar
from boe_agent.fuentes import boe
from boe_agent.red import cliente as red_cliente
from boe_agent.red.cliente import AusenciaEsperada, BloqueoWAF, Cliente

scenarios("features/unidades/unidad-7-el-conjunto-declarado-se-almacena-entero.feature")
scenarios("features/unidades/unidad-7-un-dia-incompleto-no-sale-cero.feature")
scenarios("features/unidades/unidad-7-el-domingo-se-observa.feature")


FIXTURA = Path(__file__).resolve().parents[1] / "fixtures" / "boe"

#: El día normal y el día ligero, por su nombre, para que una fixtura
#: renombrada rompa aquí y no desaparezca en silencio.
DIA_NORMAL = date(2025, 3, 12)
DIA_CON_TEXTO = date(2025, 8, 15)
DOMINGO = date(2025, 3, 9)

#: El anuncio del que habla el §4.2 del diseño y el único que el escenario
#: `@red` pide a la fuente real.
ANUNCIO_MEDIDO = "BOE-B-2025-8957"
ANUNCIO_DEL_TEXTO = "BOE-B-2025-29615"

#: Medido sobre la fixtura comiteada. Son controles positivos: si la
#: fixtura deriva, estos escenarios rompen en vez de dejar de comprobar.
DECLARADOS_20250312 = 46
DEPARTAMENTOS_5A_20250312 = 15
DEPARTAMENTOS_CON_OBJETO_SUELTO = 7


# ---------------------------------------------------------------------------
# El lado declarado: bytes crudos y una expresión regular, nunca el recorrido
# ---------------------------------------------------------------------------

#: Una cabecera de sección del sumario tal y como está escrita en el
#: fichero: la sangría la fija `capturar_unidad_7.py` (`indent=1`), y a esa
#: profundidad sólo hay secciones -- los departamentos cuelgan dos niveles
#: más adentro y llevan nueve espacios.
_CABECERA_DE_SECCION = re.compile(r'^ {7}"codigo": "([^"]+)",$', re.MULTILINE)

#: La forma de un identificador de anuncio del BOE. Es la del §4 del diseño.
_IDENTIFICADOR = re.compile(r"BOE-B-\d{4}-\d+")


def declarados_en_crudo(sumario_crudo: bytes) -> list[str]:
    """Los identificadores que la 5A declara, leídos del **texto crudo**.

    Es el lado declarado del criterio 1 y **no puede pasar por
    `identificadores_5a`**: si los dos lados de la igualdad salen del mismo
    recorrido, un defecto del recorrido los mueve a la vez y el criterio que
    existe para cazarlo pasa en verde.

    Se recorta la sección 5A por sus cabeceras de sección antes de buscar,
    porque la 5B publica identificadores con el mismo prefijo `BOE-B-`: una
    regla sobre el fichero entero daría 104 donde el día declara 46, y sería
    un criterio que falla siempre por la razón equivocada.

    **Levanta si no encuentra nada.** Un recorte que dejara de casar --
    porque alguien reserializara la fixtura con otra sangría -- devolvería
    un conjunto vacío, y el criterio 1 se convertiría en «nada es igual a
    nada» sin que nadie lo notara. Ésa es la forma exacta de escenario que
    esta unidad tiene prohibido escribir.
    """
    texto = sumario_crudo.decode("utf-8")
    cabeceras = list(_CABECERA_DE_SECCION.finditer(texto))
    if not cabeceras:
        raise AssertionError(
            "no se reconoció ninguna cabecera de sección en el sumario crudo: "
            "el recorte por sangría dejó de casar y el conjunto declarado "
            "saldría vacío"
        )
    for i, cabecera in enumerate(cabeceras):
        if cabecera.group(1) != boe.SECCION_CONTRATACION:
            continue
        fin = cabeceras[i + 1].start() if i + 1 < len(cabeceras) else len(texto)
        vistos: list[str] = []
        for ident in _IDENTIFICADOR.findall(texto[cabecera.end() : fin]):
            if ident not in vistos:
                vistos.append(ident)
        if not vistos:
            raise AssertionError("la 5A del sumario crudo no rindió ni un identificador")
        return vistos
    raise AssertionError(
        f"el sumario crudo no trae ninguna sección {boe.SECCION_CONTRATACION}"
    )


# ---------------------------------------------------------------------------
# La fixtura, y un recorrido propio para describirla
# ---------------------------------------------------------------------------


def _bytes_del_sumario(dia: date) -> bytes:
    return (FIXTURA / f"sumario-{dia.strftime('%Y%m%d')}.json").read_bytes()


def _bytes_del_anuncio(identificador: str) -> bytes:
    return (FIXTURA / "anuncios" / f"{identificador}.xml").read_bytes()


def _departamentos_5a(sumario_crudo: bytes) -> list[dict]:
    """Los departamentos de la 5A, con un recorrido **de este fichero**.

    Existe para poder afirmar cómo es la fixtura (cuántos departamentos
    cuelgan un objeto suelto) sin preguntárselo al módulo bajo juicio.
    """
    datos = json.loads(sumario_crudo.decode("utf-8"))
    diario = datos["data"]["sumario"]["diario"]
    diario = diario if isinstance(diario, list) else [diario]
    departamentos: list[dict] = []
    for dia in diario:
        secciones = dia.get("seccion")
        secciones = secciones if isinstance(secciones, list) else [secciones]
        for seccion in secciones:
            if seccion.get("codigo") != boe.SECCION_CONTRATACION:
                continue
            deps = seccion.get("departamento")
            departamentos += deps if isinstance(deps, list) else [deps]
    return departamentos


def _ids_de_departamento_con_objeto_suelto(sumario_crudo: bytes) -> list[str]:
    """Los identificadores que cuelgan de un `item` que llegó **suelto**.

    §1.1: el serializador del BOE emite una lista cuando hay varios hermanos
    y el objeto suelto cuando hay uno. Iterar el objeto suelto recorre sus
    **claves**, así que el recorrido defensivo se come el departamento
    entero en silencio.
    """
    return [
        dep["item"]["identificador"]
        for dep in _departamentos_5a(sumario_crudo)
        if isinstance(dep.get("item"), dict)
    ]


# ---------------------------------------------------------------------------
# El transporte simulado: sirve bytes de fixtura y apunta lo que sirvió
# ---------------------------------------------------------------------------

#: El sobre de error del BOE: XML bien formado con status 404. No es HTML,
#: así que el peldaño del WAF no lo toca y el de la ausencia esperada sí.
SOBRE_DE_ERROR = b"<response><status><code>404</code></status></response>"


class TransporteDeFixtura:
    """Un `httpx.MockTransport` que sirve la fixtura y guarda lo servido.

    Guarda los bytes por identificador porque el criterio 9 compara contra
    **los bytes que se recibieron**, no contra el fichero releído: releerlo
    dejaría fuera del lazo justamente el tramo (transporte -> decodificación
    -> almacenamiento) que el criterio existe para atar.
    """

    def __init__(self, dia: date, *, fallan: frozenset[str] = frozenset()):
        self.dia = dia
        self.fallan = fallan
        self.pedidas: list[str] = []
        self.servidos: dict[str, bytes] = {}
        self.sumario_crudo: bytes | None = None

    def __call__(self, request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        self.pedidas.append(url)
        if "/sumario/" in url:
            crudo = _bytes_del_sumario(self.dia)
            self.sumario_crudo = crudo
            return httpx.Response(200, content=crudo)
        identificador = url.rsplit("id=", 1)[-1]
        if identificador in self.fallan:
            return httpx.Response(404, content=SOBRE_DE_ERROR)
        crudo = _bytes_del_anuncio(identificador)
        self.servidos[identificador] = crudo
        return httpx.Response(200, content=crudo)

    def cliente(self) -> Cliente:
        """Un `Cliente` sobre este transporte.

        Se construye con `transport=`: `Cliente(pausa=0.0)` sin transporte
        levanta `ValueError`, porque un cliente que va a la fuente real no
        puede bajarse el ritmo.
        """
        return Cliente(transport=httpx.MockTransport(self), reintentos=1)


# ---------------------------------------------------------------------------
# La conexión que apunta cada sentencia (criterio 7)
# ---------------------------------------------------------------------------


class _CursorQueApunta:
    def __init__(self, cursor, sentencias: list[str]):
        self._cursor = cursor
        self._sentencias = sentencias

    def execute(self, consulta, parametros=None, **kwargs):
        self._sentencias.append(str(consulta))
        if parametros is None:
            return self._cursor.execute(consulta, **kwargs)
        return self._cursor.execute(consulta, parametros, **kwargs)

    def __enter__(self):
        self._cursor.__enter__()
        return self

    def __exit__(self, *info):
        return self._cursor.__exit__(*info)

    def __getattr__(self, nombre):
        return getattr(self._cursor, nombre)


class ConexionQueApunta:
    """Una conexión que anota el SQL que pasa por ella.

    El criterio 7 dice «cero INSERT», y creerle al `"sin_cambios"` que
    devuelve `guardar_documento` sería acreditar la cosa juzgada con su
    propio parte: una función que informase «sin cambios» mientras escribe
    pasaría igual de bien. Lo que se cuenta aquí son las sentencias que de
    verdad salieron.
    """

    def __init__(self, conn):
        self._conn = conn
        self.sentencias: list[str] = []

    def cursor(self, *args, **kwargs):
        return _CursorQueApunta(self._conn.cursor(*args, **kwargs), self.sentencias)

    def __getattr__(self, nombre):
        return getattr(self._conn, nombre)

    @property
    def inserts(self) -> list[str]:
        return [s for s in self.sentencias if s.lstrip().upper().startswith("INSERT")]


class ConexionQueNoSeCierra:
    """`_main` cierra en su `finally` la conexión que abre, y el escenario
    necesita seguir leyendo la base después. Mismo motivo y misma forma que
    en `tests/comandos/test_recogida_boe.py`."""

    def __init__(self, conn):
        self._conn = conn

    def __getattr__(self, nombre):
        return getattr(self._conn, nombre)

    def close(self):
        pass


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture
def contexto() -> dict:
    """El estado que los pasos se van pasando. Un diccionario, a propósito:
    nada aquí merece una clase."""
    return {}


@pytest.fixture
def conn(conexion_bd):
    """Conexión con las migraciones aplicadas (0001..0009).

    `aplicar` termina con un `rollback()` deliberado, así que se confirma
    aquí: lo que se siembre después tiene que encontrarse el esquema."""
    aplicar(conexion_bd, DIRECTORIO_POR_DEFECTO)
    conexion_bd.commit()
    return conexion_bd


def _anuncios_almacenados(conn, ventana: str) -> set[str]:
    """Lo que dice la TABLA, con su propio SELECT.

    No se usa `docs.documentos_de` a propósito en los `Then` de cobertura:
    es del mismo módulo que escribe, y el criterio 1 compara conjuntos
    justamente para no fiarse de un solo lado.
    """
    with conn.cursor() as cur:
        cur.execute(
            "SELECT DISTINCT documento_id FROM l0_documentos"
            " WHERE endpoint = 'anuncio' AND ventana = %s",
            (ventana,),
        )
        return {f[0] for f in cur.fetchall()}


def _sumarios_almacenados(conn, ventana: str) -> set[str]:
    with conn.cursor() as cur:
        cur.execute(
            "SELECT DISTINCT documento_id FROM l0_documentos"
            " WHERE endpoint = 'sumario' AND ventana = %s",
            (ventana,),
        )
        return {f[0] for f in cur.fetchall()}


def _filas(conn, ventana: str) -> list[tuple]:
    with conn.cursor() as cur:
        cur.execute(
            "SELECT documento_id, contenido, content_hash, fetched_at"
            " FROM l0_documentos WHERE ventana = %s ORDER BY documento_id",
            (ventana,),
        )
        return cur.fetchall()


# ---------------------------------------------------------------------------
# Given: las poblaciones
# ---------------------------------------------------------------------------


@given(
    parsers.parse(
        "the captured sumario of {marca} and its {cuantos:d} anuncios"
    )
)
def _dada_la_fixtura_del_dia(contexto, marca, cuantos):
    """El día capturado, servido por un transporte simulado.

    `cuantos` es un control positivo: lo que la fixtura declara está
    medido, y una fixtura que derive tiene que romper aquí.
    """
    dia = date.fromisoformat(marca)
    crudo = _bytes_del_sumario(dia)
    declarados = declarados_en_crudo(crudo)
    assert len(declarados) == cuantos, (
        f"la fixtura de {marca} declara {len(declarados)} anuncios, no {cuantos}"
    )
    contexto["dia"] = dia
    contexto["ventana"] = dia.isoformat()
    contexto["declarados"] = declarados
    contexto["transporte"] = TransporteDeFixtura(dia)


@given(
    parsers.parse(
        "the captured sumario of {marca}, whose único departamento hangs its "
        "item from texto"
    )
)
def _dada_la_fixtura_del_dia_con_texto(contexto, marca):
    dia = date.fromisoformat(marca)
    contexto["dia"] = dia
    contexto["ventana"] = dia.isoformat()
    contexto["declarados"] = declarados_en_crudo(_bytes_del_sumario(dia))
    contexto["transporte"] = TransporteDeFixtura(dia)


@given(
    parsers.parse(
        "the anuncio {identificador} answers 404, as one the sumario declared"
    )
)
def _dado_un_anuncio_que_falla(contexto, identificador):
    """El fallo es real: el transporte contesta 404 a un identificador que
    el sumario capturado declara de verdad. Un día incompleto tiene que
    encontrarse una descarga que falla, no una bandera que dice que falló.
    """
    assert identificador in contexto["declarados"], (
        f"{identificador} no está declarado en el sumario: el escenario "
        "estaría fallando una descarga que el día nunca pidió"
    )
    contexto["transporte"] = TransporteDeFixtura(
        contexto["dia"], fallan=frozenset({identificador})
    )
    contexto["que_falla"] = identificador


@given(parsers.parse("the día {marca} is already recogido whole"))
def _dado_el_dia_ya_recogido(contexto, conn, marca):
    assert marca == contexto["ventana"]
    with contexto["transporte"].cliente() as cliente:
        recogida_boe.recoger_dia(conn, cliente, contexto["dia"])
    contexto["conn"] = conn
    contexto["filas_antes"] = _filas(conn, contexto["ventana"])
    assert contexto["filas_antes"], "la primera recogida no dejó nada que comparar"
    # Dónde acaba la primera pasada en el cuaderno del transporte. El mismo
    # transporte sirve las dos, así que sin esta marca la segunda pasada se
    # contaría con las peticiones de la primera dentro.
    contexto["pedidas_de_la_primera"] = list(contexto["transporte"].pedidas)


@given(
    parsers.parse(
        "the domingo {marca} answers 404 on its sumario, as the manifiesto records"
    )
)
def _dado_el_domingo_sin_edicion(contexto, marca):
    dia = date.fromisoformat(marca)
    manifiesto = json.loads((FIXTURA / "manifiesto.json").read_text(encoding="utf-8"))
    registrado = manifiesto[marca]
    # Lo que se reproduce está en el manifiesto, no inventado aquí.
    assert registrado["estado"] == "sin_edicion"
    assert registrado["excepcion"] == "AusenciaEsperada"
    assert registrado["es_ausencia_de_edicion"] is True
    assert boe.es_ausencia_de_edicion(dia) is True
    _dado_un_404_en_el_sumario(contexto, dia)


@given(parsers.parse("the miércoles {marca} answers 404 on its sumario"))
def _dado_el_miercoles_con_404(contexto, marca):
    dia = date.fromisoformat(marca)
    # El contrapeso del domingo: este día NO está excusado por el predicado.
    assert boe.es_ausencia_de_edicion(dia) is False
    _dado_un_404_en_el_sumario(contexto, dia)


def _dado_un_404_en_el_sumario(contexto, dia: date) -> None:
    pedidas: list[str] = []

    def handler(request):
        pedidas.append(str(request.url))
        return httpx.Response(404, content=SOBRE_DE_ERROR)

    contexto["dia"] = dia
    contexto["ventana"] = dia.isoformat()
    contexto["handler"] = handler
    contexto["pedidas"] = pedidas


@given(parsers.parse("the domingo {marca} answers 200 with a sumario and its anuncio"))
def _dado_un_domingo_con_edicion(contexto, marca):
    """No hay captura de un domingo que conteste 200 -- ninguno lo hizo --,
    así que se le sirve el sumario del día ligero y su anuncio. Lo que el
    criterio 5 fija es que el predicado dice cuándo un 404 está excusado, no
    que no vaya a haber edición.
    """
    dia = date.fromisoformat(marca)
    assert boe.es_ausencia_de_edicion(dia) is True
    contexto["dia"] = dia
    contexto["ventana"] = dia.isoformat()
    contexto["transporte"] = TransporteDeFixtura(DIA_CON_TEXTO)
    contexto["declarados"] = declarados_en_crudo(_bytes_del_sumario(DIA_CON_TEXTO))


@given(
    parsers.parse(
        "the XML door of {identificador} answers {status:d} with a página del WAF"
    )
)
def _dada_la_puerta_con_html(contexto, identificador, status):
    """El bloqueo del WAF llega como HTML en latin-1, sea cual sea el
    status. Con 404 el escenario deja de ser decorativo: el peldaño de la
    forma tiene que ganarle al de la ausencia esperada."""
    cuerpo = (
        "<html><head><title>Página Rechazada</title></head>"
        "<body>Su petición ha sido rechazada</body></html>"
    ).encode("latin-1")
    contexto["identificador"] = identificador
    contexto["cliente"] = Cliente(
        transport=httpx.MockTransport(lambda _: httpx.Response(status, content=cuerpo)),
        reintentos=1,
    )


@given("the live BOE and a store armed to refuse any escritura")
def _dado_el_boe_en_vivo(contexto, monkeypatch):
    """La única puerta que sale a la red en este fichero, y está detrás de
    `@red`, que la tanda por defecto deselecciona.

    El almacén queda armado para levantar: la D7-7 pide que este escenario
    acredite la tubería **sin guardar** el documento, y armarlo lo comprueba
    en vez de prometerlo.
    """

    def _prohibido(*args, **kwargs):
        raise AssertionError(
            "este escenario no almacena nada: acaba de intentar escribir en L0"
        )

    monkeypatch.setattr(docs, "guardar_documento", _prohibido)
    contexto["transporte"] = _TransporteQueRecuerdaLosBytes()


class _TransporteQueRecuerdaLosBytes(httpx.HTTPTransport):
    """El transporte real, con los bytes de la respuesta apuntados al vuelo.

    Hace falta porque `get_texto` devuelve **texto ya decodificado** y lo
    que el criterio 9 ata es el otro extremo: los bytes del cable. Leerlos
    aquí es la única forma de tenerlos sin hacer una segunda petición, que
    además mediría otra cosa (la estabilidad entre descargas, que es la
    medición 1 del §4.1 y no ésta).
    """

    def __init__(self) -> None:
        super().__init__()
        self.cuerpos: list[bytes] = []

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        respuesta = super().handle_request(request)
        respuesta.read()
        self.cuerpos.append(respuesta.content)
        return respuesta


# ---------------------------------------------------------------------------
# When
# ---------------------------------------------------------------------------


@when(parsers.parse("the día {marca} is recogido"))
def _cuando_se_recoge_el_dia(contexto, conn, marca):
    assert marca == contexto["ventana"]
    with contexto["transporte"].cliente() as cliente:
        contexto["resultado"] = recogida_boe.recoger_dia(conn, cliente, contexto["dia"])
    contexto["conn"] = conn


@when(
    parsers.parse(
        "the día {marca} is recogido again through a conexión that writes down "
        "every sentencia"
    )
)
def _cuando_se_recoge_otra_vez(contexto, conn, marca):
    assert marca == contexto["ventana"]
    espia = ConexionQueApunta(conn)
    with contexto["transporte"].cliente() as cliente:
        contexto["resultado"] = recogida_boe.recoger_dia(
            espia, cliente, contexto["dia"]
        )
    contexto["espia"] = espia
    contexto["conn"] = conn


@when(parsers.parse("the día {marca} is recogido from the línea de órdenes"))
def _cuando_se_corre_el_mandato(contexto, conexion_bd, monkeypatch, capsys, marca):
    """El CLI entero, contra una base **virgen**: sobre una base ya migrada,
    quitarle el `aplicar` a `_main` dejaría esto en verde con la propiedad
    incumplida."""
    assert marca == contexto["ventana"]
    handler = contexto.get("handler")
    if handler is None:
        handler = contexto["transporte"]

    monkeypatch.setattr(
        recogida_boe, "conectar", lambda: ConexionQueNoSeCierra(conexion_bd)
    )
    monkeypatch.setattr(
        recogida_boe,
        "Cliente",
        lambda: Cliente(transport=httpx.MockTransport(handler), reintentos=1),
    )
    monkeypatch.setattr(sys, "argv", ["recogida_boe", marca])

    contexto["conn"] = conexion_bd
    try:
        recogida_boe._main()
    except SystemExit as salida:
        contexto["codigo"] = salida.code
        contexto["excepcion"] = None
    except Exception as exc:  # noqa: BLE001 -- el escenario juzga cuál llegó
        contexto["codigo"] = None
        contexto["excepcion"] = exc
    else:
        raise AssertionError("`_main` volvió sin levantar SystemExit")
    contexto["salida"] = capsys.readouterr()


@when("the anuncio is pedido through the cliente")
def _cuando_se_pide_el_anuncio(contexto):
    with contexto["cliente"] as cliente:
        try:
            cliente.get_texto(boe.url_anuncio(contexto["identificador"]))
        except Exception as exc:  # noqa: BLE001 -- el escenario juzga cuál llegó
            contexto["excepcion"] = exc
        else:
            contexto["excepcion"] = None


@when(parsers.parse("{identificador} is pedido once, at the ritmo of the proyecto"))
def _cuando_se_pide_en_vivo(contexto, identificador):
    """Una petición, con el ritmo del proyecto puesto a mano.

    Inyectar un transporte apaga la pausa (`_ritmo` la apaga porque un
    transporte inyectado significa `MockTransport` en los ~1.700 tests
    offline). Aquí el transporte inyectado sí va a la red, así que el ritmo
    se vuelve a poner explícitamente: la fuente es un servicio público de
    una administración.
    """
    transporte = contexto["transporte"]
    cliente = Cliente(
        transport=transporte,
        reintentos=1,
        pausa=red_cliente.PAUSA_POR_DEFECTO,
    )
    with cliente:
        contexto["texto"] = cliente.get_texto(boe.url_anuncio(identificador))
    contexto["identificador"] = identificador
    assert len(transporte.cuerpos) == 1, (
        f"se esperaba 1 petición y salieron {len(transporte.cuerpos)}"
    )
    contexto["crudo"] = transporte.cuerpos[0]


# ---------------------------------------------------------------------------
# Then: el conjunto declarado se almacena entero
# ---------------------------------------------------------------------------


@then("the identificadores in l0_documentos equal the conjunto the raw sumario declares")
def _entonces_los_conjuntos_son_iguales(contexto):
    crudo = contexto["transporte"].sumario_crudo
    assert crudo is not None, "no se llegó a pedir el sumario"
    declarados = set(declarados_en_crudo(crudo))
    almacenados = _anuncios_almacenados(contexto["conn"], contexto["ventana"])
    # Igualdad de conjuntos, nunca un recuento: almacenar el número correcto
    # de cosas equivocadas satisface un recuento.
    assert almacenados == declarados, {
        "declarados y no almacenados": sorted(declarados - almacenados),
        "almacenados y no declarados": sorted(almacenados - declarados),
    }


@then(
    parsers.parse(
        "that declared conjunto was read from the bytes served, by regex, and "
        "holds {cuantos:d} identificadores"
    )
)
def _entonces_el_conjunto_declarado_tiene_instancias(contexto, cuantos):
    """El control positivo del paso anterior: sin él, un recorte que dejara
    de casar pondría en verde un «vacío es igual a vacío»."""
    declarados = declarados_en_crudo(contexto["transporte"].sumario_crudo)
    assert len(declarados) == cuantos
    assert len(set(declarados)) == cuantos


@then(
    parsers.parse(
        "the {cuantos:d} anuncios whose departamento hangs a bare object are in "
        "l0_documentos, named one by one"
    )
)
def _entonces_los_objetos_sueltos_estan(contexto, cuantos):
    sueltos = _ids_de_departamento_con_objeto_suelto(contexto["transporte"].sumario_crudo)
    assert len(sueltos) == cuantos
    almacenados = _anuncios_almacenados(contexto["conn"], contexto["ventana"])
    # Por identificador y no por recuento: el criterio 2 existe para que un
    # recorrido que se coma los departamentos de objeto suelto se vea.
    faltan = [i for i in sueltos if i not in almacenados]
    assert faltan == [], f"anuncios de departamento suelto que no llegaron: {faltan}"


@then(
    parsers.parse(
        "the sumario still has {cuantos:d} such departamentos out of {total:d}, so "
        "the check has instances to make"
    )
)
def _entonces_la_fixtura_sigue_teniendo_objetos_sueltos(contexto, cuantos, total):
    """La fixtura dice cuántos tiene. Una que derivara a todo-listas rompe
    aquí en vez de jubilar el criterio 2 en silencio."""
    departamentos = _departamentos_5a(contexto["transporte"].sumario_crudo)
    assert len(departamentos) == total
    sueltos = [d for d in departamentos if isinstance(d.get("item"), dict)]
    assert len(sueltos) == cuantos


@then(
    parsers.parse(
        "{identificador} is in l0_documentos and it is the only anuncio of the día"
    )
)
def _entonces_el_anuncio_del_texto_esta(contexto, identificador):
    almacenados = _anuncios_almacenados(contexto["conn"], contexto["ventana"])
    assert almacenados == {identificador}


@then(
    parsers.parse(
        "the día is reported complete, {almacenados:d} de {declarados:d}, with "
        "nothing missing"
    )
)
def _entonces_el_dia_sale_completo(contexto, almacenados, declarados):
    resultado = contexto["resultado"]
    assert (resultado.almacenados, resultado.declarados) == (almacenados, declarados)
    assert resultado.faltan == []
    assert (resultado.sin_edicion, resultado.sin_5a) == (False, False)


@then(
    "the 5A of that sumario still hangs no item of its own, so the texto level is "
    "the only way in"
)
def _entonces_la_5a_solo_cuelga_de_texto(contexto):
    """El control positivo del día de `texto`: si la fixtura derivara a un
    departamento con `item`, el escenario pasaría sin ejercitar nunca el
    nivel que la §1.4 descubrió."""
    departamentos = _departamentos_5a(contexto["transporte"].sumario_crudo)
    assert len(departamentos) == 1
    unico = departamentos[0]
    assert unico.get("item") is None
    assert unico.get("texto") is not None
    # Y el nivel colapsa en los tres sitios a la vez: la sección trae el
    # departamento suelto, el departamento trae el `texto` suelto y el
    # `texto` trae el `item` suelto.
    assert isinstance(unico["texto"], dict)
    assert isinstance(unico["texto"]["item"], dict)


@then("not one INSERT was issued")
def _entonces_cero_inserts(contexto):
    inserts = contexto["espia"].inserts
    assert inserts == [], f"la re-ejecución escribió {len(inserts)} INSERT: {inserts[:2]}"
    # Y hubo sentencias: si no, el espía estaría verde por no haber mirado.
    assert contexto["espia"].sentencias, "no pasó ni una sentencia por el espía"


@then(
    parsers.parse(
        "every fetched_at is where it was, and the {cuantos:d} documentos are still there"
    )
)
def _entonces_fetched_at_no_se_movio(contexto, cuantos):
    despues = _filas(contexto["conn"], contexto["ventana"])
    assert len(despues) == cuantos
    # Fila a fila, `fetched_at` incluido: un `ingested_at` que se mueve dice
    # que se volvió a observar algo que no se volvió a mirar.
    assert despues == contexto["filas_antes"]


def _pedidas_de_la_segunda(contexto) -> list[str]:
    """Lo que la segunda pasada pidió, sin la primera dentro."""
    return contexto["transporte"].pedidas[len(contexto["pedidas_de_la_primera"]):]


@then(
    parsers.parse("only the sumario was pedido, and not one of the {cuantos:d} anuncios")
)
def _entonces_no_se_pidio_ni_un_anuncio(contexto, cuantos):
    """Lo que esta unidad paga por una re-ejecución está en el cable.

    El escenario de arriba cuenta INSERT y sale verde con las 46 descargas
    hechas, porque el camino sin cambios del almacén no escribe nada. Aquí
    se cuenta lo que de verdad salió por el transporte.
    """
    nuevas = _pedidas_de_la_segunda(contexto)
    anuncios = [u for u in nuevas if "/sumario/" not in u]
    assert anuncios == [], (
        f"la re-ejecución volvió a pedirle al BOE {len(anuncios)} de los "
        f"{cuantos} anuncios que ya tenía en disco: {anuncios[:3]}"
    )
    # El sumario sí se vuelve a pedir, y no es un descuido: de él sale el
    # conjunto declarado, y sin él la cobertura sería una creencia en vez de
    # una diferencia de conjuntos. Es una petición por día, no N.
    assert len(nuevas) == 1, nuevas


@then(
    parsers.parse(
        "the first pasada did ask for all {cuantos:d}, so the cuaderno counts what "
        "it claims to count"
    )
)
def _entonces_la_primera_pasada_si_pidio(contexto, cuantos):
    """El control positivo. Un cuaderno que hubiera dejado de apuntar --o un
    transporte que nunca se usó-- pondría el paso anterior en verde sin
    haber mirado nada."""
    primera = contexto["pedidas_de_la_primera"]
    anuncios = [u for u in primera if "/sumario/" not in u]
    assert len(anuncios) == cuantos
    assert len(set(anuncios)) == cuantos


@then(
    parsers.parse(
        "the resultado still says {almacenados:d} de {declarados:d} with "
        "{omitidos:d} omitidos, so a re-ejecución does not read as an empty día"
    )
)
def _entonces_la_reejecucion_no_parece_un_dia_vacio(
    contexto, almacenados, declarados, omitidos
):
    """La cuarta invariante del proyecto: un resultado vacío es un estado de
    error, no un dato.

    Una pasada que no pide nada y no escribe nada es donde más cerca está de
    romperse. El parte conserva su denominador y dice **cuántos se
    omitieron**, así que «el día ya estaba entero» no puede leerse como «el
    día no declaró nada», que es el día sin 5A y tiene su propia frase.
    """
    resultado = contexto["resultado"]
    assert (resultado.almacenados, resultado.declarados) == (almacenados, declarados)
    assert resultado.omitidos == omitidos
    assert resultado.faltan == []
    assert (resultado.sin_edicion, resultado.sin_5a) == (False, False)


@then("it is refused as a bloqueo del WAF, and never as an ausencia esperada")
def _entonces_bloqueo_del_waf(contexto):
    exc = contexto["excepcion"]
    assert isinstance(exc, BloqueoWAF), f"llegó {type(exc).__name__}: {exc}"
    # Y el 404 no ganó: forma antes que estado, también en la puerta de XML.
    assert not isinstance(exc, AusenciaEsperada)


@then(
    "for every anuncio the sha256 of the bytes received, the content_hash stored "
    "and the sha256 of the contenido read back are one and the same"
)
def _entonces_el_contenido_cuadra_por_tres_vias(contexto):
    servidos = contexto["transporte"].servidos
    comprobados = []
    for documento_id, contenido, content_hash, _fetched_at in _filas(
        contexto["conn"], contexto["ventana"]
    ):
        if documento_id not in servidos:
            continue  # el sumario; el criterio habla de los anuncios
        del_cable = hashlib.sha256(servidos[documento_id]).hexdigest()
        del_almacen = hashlib.sha256(contenido.encode("utf-8")).hexdigest()
        assert del_cable == content_hash == del_almacen, documento_id
        comprobados.append(content_hash)
    contexto["hashes"] = comprobados


@then(
    parsers.parse(
        "that identity was checked over {cuantos:d} anuncios, and every hash is a "
        "distinct sha256 hex"
    )
)
def _entonces_hubo_hashes_que_comprobar(contexto, cuantos):
    """El control positivo: una comparación sobre cero anuncios pasa
    siempre, y un hash constante la pasaría igual de bien."""
    hashes = contexto["hashes"]
    assert len(hashes) == cuantos
    assert len(set(hashes)) == cuantos
    assert all(re.fullmatch(r"[0-9a-f]{64}", h) for h in hashes)


# ---------------------------------------------------------------------------
# Then: un día incompleto no sale cero
# ---------------------------------------------------------------------------


@then(parsers.parse("the código de salida is {codigo:d}"))
def _entonces_el_codigo_de_salida(contexto, codigo):
    assert contexto["excepcion"] is None, contexto["excepcion"]
    assert contexto["codigo"] == codigo


@then(
    parsers.parse(
        "the parte names the cifra {cifra:d} with its denominador {denominador:d}"
    )
)
def _entonces_el_parte_lleva_denominador(contexto, cifra, denominador):
    """La cifra va con su denominador. Un recuento a secas no dice si
    faltaron dos de 46 o dos de dos, y es la mutación que este repositorio
    ha visto sobrevivir: cambiar el número de dentro, o borrar el parte
    entero, dejando el código de salida donde estaba."""
    salida = contexto["salida"]
    assert f"{cifra} de {denominador}" in salida.out + salida.err, (
        f"ni stdout ni stderr dicen «{cifra} de {denominador}»:\n"
        f"out={salida.out!r}\nerr={salida.err!r}"
    )


@then(parsers.parse("the parte names {identificador} as the one to ask for again"))
def _entonces_el_parte_nombra_lo_que_falta(contexto, identificador):
    salida = contexto["salida"]
    assert identificador in salida.err, (
        f"el parte no nombra {identificador}; un recuento a secas deja al "
        f"operador sin saber qué volver a pedir:\nerr={salida.err!r}"
    )
    assert "falta" in salida.err


@then("nothing is named as missing, and no parte parcial is printed")
def _entonces_no_hay_parte_parcial(contexto):
    salida = contexto["salida"]
    assert "falta" not in salida.err
    assert salida.err.strip() == ""


@then(
    parsers.parse(
        "l0_documentos holds {cuantos:d} anuncios of that día, counted with its own SELECT"
    )
)
def _entonces_la_tabla_tiene_tantos_anuncios(contexto, cuantos):
    almacenados = _anuncios_almacenados(contexto["conn"], contexto["ventana"])
    assert len(almacenados) == cuantos
    if "que_falla" in contexto:
        assert contexto["que_falla"] not in almacenados


# ---------------------------------------------------------------------------
# Then: el domingo se observa
# ---------------------------------------------------------------------------


@then("the parte says the día had no edición, and does not name the sección 5A")
def _entonces_el_parte_del_domingo(contexto):
    """Dos hechos distintos sobre un día y ninguno se lee como el otro: en
    una edición que no existe no hay sección que echar en falta."""
    salida = contexto["salida"]
    assert "sin edición" in salida.out, salida.out
    assert "5A" not in salida.out, salida.out


@then("the parte does not say the día had no edición")
def _entonces_el_parte_no_dice_sin_edicion(contexto):
    assert "sin edición" not in contexto["salida"].out, contexto["salida"].out


@then(
    parsers.parse(
        "exactly {cuantas:d} petición was issued, so the ausencia was observed and "
        "not supposed"
    )
)
def _entonces_se_pidio(contexto, cuantas):
    """Sin esta cuenta, el criterio 3 lo cumple un atajo de calendario que
    no pregunta nunca y que jamás vería una edición extraordinaria."""
    assert len(contexto["pedidas"]) == cuantas, contexto["pedidas"]
    assert "/sumario/" in contexto["pedidas"][0]


def _la_tabla_esta_vacia(contexto) -> None:
    with contexto["conn"].cursor() as cur:
        cur.execute("SELECT count(*) FROM l0_documentos")
        assert cur.fetchone()[0] == 0


@then("l0_documentos is empty, because there was no edición to store")
def _entonces_el_domingo_no_dejo_nada(contexto):
    _la_tabla_esta_vacia(contexto)


@then("l0_documentos is empty, because nothing was stored")
def _entonces_el_404_no_dejo_nada(contexto):
    _la_tabla_esta_vacia(contexto)


@then("the ausencia esperada propagates, and it is not a salida de código 0")
def _entonces_el_404_entre_semana_sube(contexto):
    exc = contexto["excepcion"]
    assert isinstance(exc, AusenciaEsperada), (
        f"llegó {type(exc).__name__ if exc else contexto['codigo']!r}"
    )
    # Y no llegó como SystemExit: un `_main` que saliera 0 aquí daría por
    # vacío un miércoles en el que el BOE se cayó.
    assert not isinstance(exc, SystemExit)
    assert contexto["codigo"] is None


@then(
    parsers.parse(
        "the anuncio declared for {marca} is in l0_documentos, together with its sumario"
    )
)
def _entonces_el_domingo_con_edicion_se_guardo(contexto, marca):
    assert marca == contexto["ventana"]
    almacenados = _anuncios_almacenados(contexto["conn"], marca)
    assert almacenados == set(contexto["declarados"])
    assert _sumarios_almacenados(contexto["conn"], marca)


# ---------------------------------------------------------------------------
# Then: el escenario en vivo
# ---------------------------------------------------------------------------


@then(
    "the sha256 of the bytes received equals the sha256 of the text that would be stored"
)
def _entonces_los_bytes_cuadran_en_vivo(contexto):
    """La identidad de tres vías del criterio 9, con el tramo que la fixtura
    no puede acreditar: los bytes que la fuente manda de verdad.

    `hash_documento` es la misma función con la que `guardar_documento`
    llena `content_hash`, así que comparar contra ella es comparar contra lo
    que se habría almacenado -- sin almacenarlo.
    """
    del_cable = hashlib.sha256(contexto["crudo"]).hexdigest()
    assert del_cable == docs.hash_documento(contexto["texto"])


@then("the cuerpo is an anuncio, and nothing was stored")
def _entonces_era_un_anuncio_y_no_se_guardo(contexto):
    # Levanta `DocumentoInesperado` si lo descargado fuese el sobre de error.
    boe.exigir_documento(contexto["texto"], contexto["identificador"])
    # Y el almacén sigue armado: si algo lo hubiera llamado, el paso
    # anterior habría muerto con el AssertionError que planta `_prohibido`.
    with pytest.raises(AssertionError, match="no almacena nada"):
        docs.guardar_documento(
            None, fuente="boe", endpoint="anuncio", ventana="2025-03-12",
            documento_id=contexto["identificador"], contenido="x", source_url="x",
        )
