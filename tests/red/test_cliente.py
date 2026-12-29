"""El contrato de validación: tres modos de fallo que devuelven HTTP 200.

Ver docs/superpowers/specs/ingestion/06-validation.md
"""

from contextlib import contextmanager
import gzip
import json

import httpx
import pytest

from boe_agent.red.cliente import (
    PARADA_POR_BLOQUEO,
    PARADA_POR_TOPE,
    PAUSA_POR_DEFECTO,
    AusenciaEsperada,
    BloqueoWAF,
    Cliente,
    ClienteParado,
    Parada,
    RespuestaInvalida,
)
from tests.apoyo.registro import capturado

# La página real que devuelve BDNS cuando el WAF rechaza, con HTTP 200.
PAGINA_WAF = (
    "<html>\n\t<head>\n\t\t<title>P&aacute;gina Rechazada</title>\n"
    "\t\t<link rel='stylesheet' type='text/css' "
    "HREF='https://webpub2.igae.hacienda.gob.es/public/include/css/apm.css'>\n"
    "\t</head>\n\t<body><h1>Acceso Denegado</h1>\n"
    "<b>Explicaci&oacute;n:</b> La petici\xf3n realizada incumple alguna "
    "pol\xedtica de seguridad de la organizaci\xf3n"
    "</body></html>"
).encode("iso-8859-1")

# El 404 real de BOE en domingo: cuerpo XML aunque se pida JSON.
NO_HAY_BOLETIN = (
    b'<?xml version="1.0" encoding="utf-8"?>\n<response>\n  <status>\n'
    b"    <code>404</code>\n    <text>La informaci\xc3\xb3n solicitada no existe"
    b"</text>\n  </status>\n</response>"
)

# El sexto modo de fallo, tal cual lo midió el proyecto el 2026-09-13
# (02-api-bdns.md, «A fifth failure mode»): una consulta cara no da timeout,
# contesta esto a los ~60 s con HTTP 200, `application/json` y 165 bytes
# UTF-8. Lo importa también tests/fuentes/test_bdns.py.
CUERPO_MANTENIMIENTO = (
    '{"codigo":"ERR_MANTENIMIENTO_BBDD","error":"Aplicación en Mantenimiento. '
    "Lo sentimos, la aplicación no está disponible en estos momentos. "
    'Inténtelo más tarde."}'
).encode("utf-8")


@contextmanager
def cliente_con(handler, **opciones):
    """Cliente de prueba sobre un MockTransport, cerrado siempre al salir
    del bloque `with` -- mismo protocolo de gestor de contexto que usa
    Cliente en producción (http.py), y el mismo helper que tests/fuentes/test_bdns.py.

    Devolver un Cliente sin cerrar fugaba un httpx.Client por test, en el
    fichero que precisamente afirma (TestCicloDeVida) que cerrar importa.

    `reintentos=1` por defecto: la mayoría de estos tests comprueban una
    sola pasada por la escalera de validación. Los que ejercitan el backoff
    pasan sus propios `reintentos`/`espera_base` por `opciones`.
    """
    cliente = Cliente(
        transport=httpx.MockTransport(handler), **{"reintentos": 1, **opciones}
    )
    try:
        yield cliente
    finally:
        cliente.cerrar()


class TestBloqueoWAF:
    """El HTML con 200, con espacios delante y con 404 (una sola petición: es un
    bloqueo, no una ausencia), y el conteo que nunca se convierte en cero,
    los fija `tests/bdd/features/invariantes/` desde la decisión B
    (2026-10-14): eran el mismo caso en las dos capas."""

    def test_doctype_tambien_cuenta_como_html(self):
        cuerpo = b"<!doctype html><html><body>Estado HTTP 404</body></html>"
        with cliente_con(lambda r: httpx.Response(200, content=cuerpo)) as c:
            with pytest.raises(BloqueoWAF):
                c.get_json("https://example.test/api")

    def test_un_bloqueo_se_pide_una_sola_vez(self):
        """Diseño T1 §2.1. Reintentar una página de bloqueo sólo insiste
        contra el bloqueo; con `reintentos=3` sale una petición y sube
        `BloqueoWAF`, no la negativa del cliente ya parado."""
        intentos = {"n": 0}

        def handler(request):
            intentos["n"] += 1
            return httpx.Response(200, content=PAGINA_WAF)

        with cliente_con(handler, reintentos=3, espera_base=0) as c:
            with pytest.raises(BloqueoWAF):
                c.get_json("https://example.test/api")
        assert intentos["n"] == 1

    def test_tras_un_bloqueo_la_siguiente_peticion_no_sale(self):
        """El cliente queda parado: lo que se le pida después, por la puerta
        que sea, lanza `ClienteParado` sin llegar al transporte."""
        vistas: list[str] = []

        def handler(request):
            vistas.append(str(request.url))
            return httpx.Response(200, content=PAGINA_WAF)

        with cliente_con(handler, reintentos=3, espera_base=0) as c:
            with pytest.raises(BloqueoWAF):
                c.get_json("https://example.test/api/concesiones")
            with pytest.raises(ClienteParado):
                c.get_texto("https://example.test/api/otra")
            assert c.parada == Parada(PARADA_POR_BLOQUEO, 1)
        assert vistas == ["https://example.test/api/concesiones"]


class TestCabeceras:
    def test_pide_json_explicitamente(self):
        """Ambos contratos de fuente especifican `Accept: application/json`
        (specs/ingestion/02-api-bdns.md, 03-api-boe.md), y el 404 de BOE en
        domingo está caracterizado *específicamente* bajo esa cabecera: sin
        ella el cliente enviaba `accept: */*`, que es el valor por defecto de
        httpx y no el contrato que la fase 2 da por supuesto."""
        vistos = {}

        def handler(request):
            vistos["accept"] = request.headers.get("accept")
            vistos["user-agent"] = request.headers.get("user-agent")
            return httpx.Response(200, content=b"[]")

        with cliente_con(handler) as c:
            c.get_json("https://example.test/api")

        assert vistos["accept"] == "application/json"
        # La cabecera de identificación no debe perderse al añadir Accept.
        assert vistos["user-agent"].startswith("boe-agent/")
        # Quien administre la API tiene que poder llegar al proyecto desde su registro.
        assert "+https://github.com/AndresRubio/boe-agent;" in vistos["user-agent"]


class TestCodificacion:
    def test_un_json_en_latin1_con_200_no_se_lee_como_dato(self):
        """El tercer modo de fallo, por la puerta de JSON: BDNS manda en
        latin-1 sus cuerpos de error y de bloqueo, y en UTF-8 los de éxito.
        Un 200 con JSON bien formado pero en latin-1 no se decodifica a la
        brava: caer a latin-1 aquí fabricaría texto plausible -- `ESPAÑOLA`
        saldría igual -- desde bytes que la fuente no mandó como éxito. La
        puerta de texto lo prueba en `test_cliente_texto.py`."""
        cuerpo = '{"content":[{"beneficiario":"Q2866001G CRUZ ROJA ESPAÑOLA"}],"advertencia":"x"}'
        en_latin1 = cuerpo.encode("latin-1")
        # Lo único que falla es la codificación: leído en latin-1, es el
        # mismo sobre que la puerta acepta en UTF-8 (el escenario «A success
        # body in UTF-8 decodes correctly» de forma-antes-que-estado.feature).
        assert json.loads(en_latin1.decode("latin-1")) == json.loads(cuerpo)

        with cliente_con(lambda r: httpx.Response(200, content=en_latin1)) as c:
            with pytest.raises(RespuestaInvalida, match="UTF-8"):
                c.get_json("https://example.test/api")


class TestFormaDeRespuesta:
    def test_taxonomia_devuelve_array_desnudo(self):
        """Los endpoints de taxonomía no usan el sobre paginado."""
        cuerpo = b'[{"id":1,"descripcion":"JUSTICIA"}]'
        with cliente_con(lambda r: httpx.Response(200, content=cuerpo)) as c:
            d = c.get_json("https://example.test/api/finalidades")
        assert isinstance(d, list) and d[0]["descripcion"] == "JUSTICIA"

    def test_total_elements_lee_el_sobre(self):
        cuerpo = b'{"content":[],"totalElements":19692438,"advertencia":"x"}'
        with cliente_con(lambda r: httpx.Response(200, content=cuerpo)) as c:
            assert c.total_elements("https://example.test/api") == 19692438

    def test_total_elements_ausente_es_error_no_cero(self):
        cuerpo = b'{"content":[],"advertencia":"x"}'
        with cliente_con(lambda r: httpx.Response(200, content=cuerpo)) as c:
            with pytest.raises(RespuestaInvalida):
                c.total_elements("https://example.test/api")


class TestCuerpoVacio:
    """El cuarto modo de fallo: 204 con cuerpo vacío. Ver el hallazgo del
    2026-09-12 en docs/superpowers/specs/ingestion/02-api-bdns.md --
    ?vpd=ZZZ en /finalidades devuelve 204, Content-Type application/json,
    cero bytes. Es un éxito de status, así que el paso 4 no dispara; y no
    hay cuerpo mal formado que decodificar, así que el mensaje no puede
    hablar de JSON inválido.

    El 204 de cero bytes y el de sólo espacios, con esos dos asertos sobre
    el mensaje, los fija `forma-antes-que-estado.feature` desde la decisión
    B (2026-10-14)."""

    def test_200_con_cuerpo_vacio_tambien_es_respuesta_invalida(self):
        """La escalera reacciona a la ausencia de cuerpo, no al 204
        concretamente: un 200 vacío es igual de inservible."""
        with cliente_con(lambda r: httpx.Response(200, content=b"")) as c:
            with pytest.raises(RespuestaInvalida) as excinfo:
                c.get_json("https://example.test/api/finalidades")
        assert "200" in str(excinfo.value)
        assert "JSON" not in str(excinfo.value)

    def test_cuerpo_malformado_pero_no_vacio_sigue_siendo_json_invalido(self):
        """El diagnóstico de JSON inválido no desaparece: sigue siendo el
        correcto para un cuerpo no vacío pero ilegible."""
        with cliente_con(lambda r: httpx.Response(200, content=b"no soy json")) as c:
            with pytest.raises(RespuestaInvalida) as excinfo:
                c.get_json("https://example.test/api/finalidades")
        assert "JSON" in str(excinfo.value)


class TestElCuerpoDeMantenimiento:
    """El sexto modo de fallo: `ERR_MANTENIMIENTO_BBDD`, HTTP 200 y JSON
    válido. Pasa los peldaños 2 a 7 sin rozar ninguno -- no es HTML, no es
    un error HTTP, no está vacío, es UTF-8, es un objeto -- y hoy lo para
    el peldaño 8, `exige_advertencia`.

    El aserto mira el mensaje y no sólo el tipo: sin el peldaño 8, la
    lectura de `totalElements` lo rechazaría igual, con otro diagnóstico, y
    lo que este test fija es qué peldaño lo para hoy.

    Fija el comportamiento de hoy y nada más. Si este cuerpo merece peldaño
    y excepción propios, si debe dejar de reintentarse a ~60 s el intento, o
    si `exige_advertencia` deja de ser opcional son decisiones abiertas del
    propietario (D6-6, 02-api-bdns.md); cuando se tomen, esto cambia con
    ellas."""

    def test_un_conteo_no_lo_lee_como_una_cifra(self):
        assert len(CUERPO_MANTENIMIENTO) == 165, "el cuerpo medido, al byte"
        intentos = {"n": 0}

        def handler(request):
            intentos["n"] += 1
            return httpx.Response(
                200,
                content=CUERPO_MANTENIMIENTO,
                headers={"content-type": "application/json"},
            )

        # Los reintentos por defecto, que son los de producción, sin dormir.
        with Cliente(transport=httpx.MockTransport(handler), espera_base=0) as c:
            with pytest.raises(RespuestaInvalida, match="advertencia"):
                c.total_elements("https://example.test/api")
        # Se reintenta como cualquier forma inválida: en vivo, ~180 s por
        # día antes de anotarlo como fallo.
        assert intentos["n"] == 3


class TestConstruccion:
    def test_reintentos_menor_que_uno_lanza_value_error(self):
        """reintentos=0 dejaría el bucle sin ejecutar el cuerpo: es un
        error de uso, no un estado alcanzable en tiempo de ejecución."""
        with pytest.raises(ValueError):
            Cliente(reintentos=0)


class TestElTope:
    """Diseño T1 §2.1: `Cliente(tope=N)` cuenta cada petición antes de
    enviarla, reintentos incluidos, y la número `N + 1` no sale."""

    def test_con_tope_2_y_tres_reintentos_salen_dos_peticiones(self):
        intentos = {"n": 0}

        def handler(request):
            intentos["n"] += 1
            return httpx.Response(500, content=b"Internal Server Error")

        with cliente_con(handler, reintentos=3, espera_base=0, tope=2) as c:
            with pytest.raises(ClienteParado):
                c.get_json("https://example.test/api")
            assert c.parada == Parada(PARADA_POR_TOPE, 2)
            assert c.peticiones == 2
        assert intentos["n"] == 2

    def test_un_tope_menor_que_uno_lanza_value_error(self):
        """Un cliente con tope 0 no podría pedir nunca: es un error de uso."""
        with pytest.raises(ValueError, match="tope"):
            Cliente(tope=0)

    def test_sin_tope_no_hay_parada(self):
        with cliente_con(lambda r: httpx.Response(200, content=b"[]")) as c:
            for _ in range(5):
                c.get_json("https://example.test/api")
            assert c.parada is None
            assert c.peticiones == 5


class TestReintentos:
    def test_reintenta_y_acaba_saliendo(self):
        intentos = {"n": 0}

        def handler(request):
            intentos["n"] += 1
            if intentos["n"] < 3:
                return httpx.Response(500, content=b"Internal Server Error")
            return httpx.Response(200, content=b'[{"id":1}]')

        with cliente_con(handler, reintentos=3, espera_base=0) as c:
            assert c.get_json("https://example.test/api") == [{"id": 1}]
        assert intentos["n"] == 3

    def test_ausencia_esperada_no_se_reintenta(self):
        # Con el cuerpo XML real del domingo (`NO_HAY_BOLETIN`): es el único
        # test de la suite que lo sirve, y el que caza un peldaño 2 que
        # tomara cualquier `<` por una página del WAF. Por eso sigue aquí
        # tras la decisión B (2026-10-14), al lado de su escenario gemelo de
        # forma-antes-que-estado.feature, que sirve el 404 con el cuerpo vacío.
        intentos = {"n": 0}

        def handler(request):
            intentos["n"] += 1
            return httpx.Response(404, content=NO_HAY_BOLETIN)

        with cliente_con(handler, reintentos=5, espera_base=0) as c:
            with pytest.raises(AusenciaEsperada):
                c.get_json("https://example.test/api")
        assert intentos["n"] == 1, "un domingo no mejora reintentándolo"

    def test_500_se_reintenta_y_acaba_en_respuesta_invalida(self):
        """Un 500 persistente se reintenta y, agotados los intentos,
        se distingue de un bloqueo WAF: es RespuestaInvalida."""
        intentos = {"n": 0}

        def handler(request):
            intentos["n"] += 1
            return httpx.Response(500, content=b"Internal Server Error")

        with cliente_con(handler, reintentos=2, espera_base=0) as c:
            with pytest.raises(RespuestaInvalida):
                c.get_json("https://example.test/api")
        assert intentos["n"] == 2

    def test_error_de_transporte_se_reintenta(self):
        """Un timeout de conexión (httpx.TransportError) es transitorio
        y se reintenta igual que una forma inválida."""
        intentos = {"n": 0}

        def handler(request):
            intentos["n"] += 1
            if intentos["n"] < 2:
                raise httpx.ConnectTimeout("tiempo de conexión agotado", request=request)
            return httpx.Response(200, content=b"[{\"id\":1}]")

        with cliente_con(handler, reintentos=2, espera_base=0) as c:
            assert c.get_json("https://example.test/api") == [{"id": 1}]
        assert intentos["n"] == 2

    @pytest.mark.parametrize("pedir", ["get_json", "get_texto"])
    def test_un_cuerpo_comprimido_danado_se_reintenta(self, pedir):
        """`httpx.DecodingError` no es un `TransportError`: sin traducirlo no
        lo atrapan ni los reintentos ni el barrido día a día."""
        intentos = {"n": 0}

        def handler(request):
            intentos["n"] += 1
            cuerpo = gzip.compress(b"[1]")
            if intentos["n"] < 2:
                cuerpo = b"\x00\x00" + cuerpo[2:]
            return httpx.Response(200, headers={"Content-Encoding": "gzip"},
                                  stream=httpx.ByteStream(cuerpo))

        with cliente_con(handler, reintentos=2, espera_base=0) as c:
            assert getattr(c, pedir)("https://example.test/api") in ([1], "[1]")
        assert intentos["n"] == 2

    def test_un_cuerpo_danado_siempre_acaba_en_respuesta_invalida(self):
        def handler(request):
            return httpx.Response(200, headers={"Content-Encoding": "gzip"},
                                  stream=httpx.ByteStream(b"esto no es gzip"))

        with cliente_con(handler, reintentos=2, espera_base=0) as c:
            with pytest.raises(RespuestaInvalida, match="example.test/api"):
                c.get_json("https://example.test/api")
            assert c.peticiones == 2

    def test_un_entero_que_python_no_convierte_es_respuesta_invalida(self):
        """Más de 4.300 cifras: `json.loads` lanza un `ValueError` que no es
        `JSONDecodeError`."""
        with cliente_con(lambda _: httpx.Response(200, content=b"[" + b"9" * 5000 + b"]")) as c:
            with pytest.raises(RespuestaInvalida, match="no es JSON"):
                c.get_json("https://example.test/api")

    def test_espera_base_cero_no_duerme(self, monkeypatch):
        """La suite de tests no puede dormir de verdad: espera_base=0
        debe desactivar el sleep por completo, no dormir 0 segundos.
        El contador de intentos prueba que la lista vacía es la guarda
        de espera_base, no la ausencia de reintentos."""
        llamadas = []
        monkeypatch.setattr(
            "boe_agent.red.cliente.time.sleep", lambda segundos: llamadas.append(segundos)
        )
        intentos = {"n": 0}

        def handler(request):
            intentos["n"] += 1
            return httpx.Response(500, content=b"Internal Server Error")

        with cliente_con(handler, reintentos=3, espera_base=0) as c:
            with pytest.raises(RespuestaInvalida):
                c.get_json("https://example.test/api")
        assert llamadas == []
        assert intentos["n"] == 3

    def test_el_backoff_dobla_en_cada_intento(self, monkeypatch):
        """espera_base * 2 ** (intento - 1): 0.5, 1.0, 2.0. No hay cuarto
        sleep porque el cuarto intento es el último.

        Se necesitan tres sleeps (reintentos=4), no dos: con solo dos
        puntos [0.5, 1.0], un backoff exponencial y uno lineal
        (espera_base * intento) son indistinguibles — ambos dan
        0.5*1, 0.5*2. Con un tercero divergen: exponencial da 2.0,
        lineal daría 1.5."""
        llamadas = []
        monkeypatch.setattr(
            "boe_agent.red.cliente.time.sleep", lambda segundos: llamadas.append(segundos)
        )
        with cliente_con(
            lambda r: httpx.Response(500, content=b"Internal Server Error"),
            reintentos=4,
            espera_base=0.5,
        ) as c:
            with pytest.raises(RespuestaInvalida):
                c.get_json("https://example.test/api")
        assert llamadas == [0.5, 1.0, 2.0]


    @pytest.mark.parametrize("estado", [400, 401, 403, 410, 422])
    def test_un_rechazo_se_pide_una_sola_vez(self, estado):
        """La fuente ya dijo que no a esa petición: repetirla igual sólo le
        cuesta dos peticiones más a un servicio público."""
        with cliente_con(lambda _: httpx.Response(estado, content=b"{}"),
                         reintentos=3, espera_base=0) as c:
            with pytest.raises(RespuestaInvalida, match=str(estado)):
                c.get_json("https://example.test/api")
            assert c.peticiones == 1

    @pytest.mark.parametrize("estado", [408, 429, 500, 503])
    def test_un_fallo_temporal_si_se_repite(self, estado):
        with cliente_con(lambda _: httpx.Response(estado, content=b"{}"),
                         reintentos=3, espera_base=0) as c:
            with pytest.raises(RespuestaInvalida, match=str(estado)):
                c.get_json("https://example.test/api")
            assert c.peticiones == 3

    @pytest.mark.parametrize("estado, pedida, esperas", [
        (429, "7", [7.0, 7.0]),
        (503, "7", [7.0, 7.0]),
        # Menos que la espera propia: manda la propia.
        (429, "1", [2.0, 4.0]),
        # La forma de fecha no se lee, ni un valor sin sentido.
        (429, "Wed, 21 Oct 2026 07:28:00 GMT", [2.0, 4.0]),
        (429, "-5", [2.0, 4.0]),
        (429, None, [2.0, 4.0]),
    ])
    def test_espera_lo_que_pide_retry_after(self, monkeypatch, estado, pedida, esperas):
        llamadas = []
        monkeypatch.setattr("boe_agent.red.cliente.time.sleep", llamadas.append)
        cabeceras = {} if pedida is None else {"Retry-After": pedida}
        with cliente_con(lambda _: httpx.Response(estado, content=b"{}", headers=cabeceras),
                         reintentos=3, espera_base=2.0) as c:
            with pytest.raises(RespuestaInvalida):
                c.get_json("https://example.test/api")
        assert llamadas == esperas

    def test_una_espera_pedida_demasiado_larga_no_se_acorta(self, monkeypatch):
        """Repetir antes de lo que la fuente pide sería no hacerle caso: el
        cliente deja la petición por fallida."""
        llamadas = []
        monkeypatch.setattr("boe_agent.red.cliente.time.sleep", llamadas.append)
        with cliente_con(lambda _: httpx.Response(429, content=b"{}",
                                                  headers={"Retry-After": "3600"}),
                         reintentos=3, espera_base=0.5) as c:
            with pytest.raises(RespuestaInvalida, match="429"):
                c.get_json("https://example.test/api")
            assert c.peticiones == 1
        assert llamadas == []


class _RelojFalso:
    """El `time` que ve el cliente en los tests del ritmo: el reloj sólo avanza
    cuando el test lo mueve o el cliente duerme, así que la carga de la máquina
    no cambia lo que pasa entre dos peticiones."""

    def __init__(self) -> None:
        self.ahora = 1000.0
        self.dormido: list[float] = []

    def monotonic(self) -> float:
        return self.ahora

    def sleep(self, segundos: float) -> None:
        self.dormido.append(segundos)
        self.ahora += segundos


@pytest.fixture
def reloj(monkeypatch):
    falso = _RelojFalso()
    monkeypatch.setattr("boe_agent.red.cliente.time", falso)
    return falso


class TestElRitmoContraLaFuente:
    """Restricción 13: la fuente es un servicio público de una
    administración, y el barrido del año son 2.024-2.297 páginas más 365
    sondas de `contar_dia`.

    El ritmo vive aquí, en el cliente, y no en cada recorrido, porque es
    el único punto por el que pasan **las tres** poblaciones de peticiones
    del proyecto. Un parámetro en `recorrer_dia` deja fuera las sondas, y
    un endpoint nuevo nacería sin ritmo -- que es exactamente cómo nació
    `recorrer_dia` sin él y `recorrer_grandes_beneficiarios` con él, sobre
    el 0,6 % del tráfico del año.
    """

    def test_un_cliente_que_va_a_la_fuente_nace_con_ritmo(self):
        """Sin `transport` inyectado el cliente habla con la fuente real,
        y nadie tiene que acordarse de pedir el ritmo: viene puesto."""
        c = Cliente()
        try:
            assert c.pausa == PAUSA_POR_DEFECTO
            assert PAUSA_POR_DEFECTO >= 1.0
        finally:
            c.cerrar()

    def test_un_transporte_inyectado_es_lo_que_apaga_el_ritmo(self):
        """Cómo se desactiva en test: inyectando el transporte, que es lo
        que los ~1.500 tests offline ya hacen. No hay que acordarse de
        nada y no hay ningún parámetro que copiar a producción."""
        with cliente_con(lambda r: httpx.Response(200, content=b"[]")) as c:
            assert c.pausa == 0.0

    @pytest.mark.parametrize("bajada", [0.0, 0.5])
    def test_el_ritmo_de_la_fuente_real_no_se_puede_bajar(self, bajada):
        """Y por qué desactivarlo no es el camino fácil en producción: en
        un cliente sin `transport` **no se puede**. `pausa=0` no es un
        atajo, es un `ValueError`."""
        with pytest.raises(ValueError) as excinfo:
            Cliente(pausa=bajada)
        assert "pausa" in str(excinfo.value)

    def test_el_ritmo_si_se_puede_subir(self):
        """Ir más despacio con la fuente nunca es un error."""
        c = Cliente(pausa=PAUSA_POR_DEFECTO * 2)
        try:
            assert c.pausa == PAUSA_POR_DEFECTO * 2
        finally:
            c.cerrar()

    def test_la_segunda_peticion_espera_lo_que_le_falte_al_intervalo(self, reloj):
        """El ritmo es un **intervalo mínimo entre peticiones**, no una
        espera ciega: la primera no espera y la segunda espera lo que le
        falte."""
        with cliente_con(
            lambda r: httpx.Response(200, content=b"[]"), pausa=0.05
        ) as c:
            c.get_json("https://example.test/api")
            assert reloj.dormido == []
            reloj.ahora += 0.02
            c.get_json("https://example.test/api")
        assert reloj.dormido == [pytest.approx(0.03)]

    def test_una_peticion_lenta_no_paga_ninguna_espera_de_mas(self, reloj):
        """Intervalo entre **comienzos**, no hueco entre respuesta y
        petición. Las peticiones del mega-día cuestan 11-14 s cada una
        pasados ~400.000 de offset: un hueco ciego les añadiría ~40 min al
        año entero sin proteger nada más. Y es lo que hace que el ritmo
        **componga** con cualquier pausa que ya hubiera arriba en vez de
        duplicarla."""

        def handler(request):
            reloj.ahora += 0.06
            return httpx.Response(200, content=b"[]")

        with cliente_con(handler, pausa=0.05) as c:
            c.get_json("https://example.test/api")
            c.get_json("https://example.test/api")
        assert reloj.dormido == []

    def test_el_ritmo_alcanza_tambien_a_total_elements(self, reloj):
        """Las 365 sondas de `contar_dia` del barrido del año entran por
        `total_elements`, no por `get_json`. Si el ritmo viviera en el
        recorrido de páginas, quedarían fuera."""
        sobre = b'{"advertencia":"x","totalElements":7,"content":[]}'
        with cliente_con(lambda r: httpx.Response(200, content=sobre), pausa=0.05) as c:
            c.total_elements("https://example.test/api")
            c.total_elements("https://example.test/api")
        assert reloj.dormido == [0.05]

    def test_el_reintento_tambien_pasa_por_el_ritmo(self, reloj):
        """Un reintento es otra petición a la misma administración. El
        backoff de `_con_reintentos` es otra cosa -- corre **tras** un
        fallo -- y los dos se suman sobre el mismo reloj sin duplicarse,
        porque el ritmo mide desde el comienzo de la petición anterior."""
        intentos = {"n": 0}

        def handler(request):
            intentos["n"] += 1
            if intentos["n"] < 2:
                return httpx.Response(500, content=b"Internal Server Error")
            return httpx.Response(200, content=b"[]")

        with cliente_con(handler, reintentos=2, espera_base=0, pausa=0.05) as c:
            assert c.get_json("https://example.test/api") == []
        assert reloj.dormido == [0.05]


class TestElRitmoLlegaAlCaminoDelAnio:
    """Que el cliente sepa llevar el ritmo no basta: el encargo era que el
    **camino del año** lo tenga sin que nadie se acuerde de pedirlo.

    Esto lo lee del código fuente, no de una ejecución, porque la corrida
    del año no se puede ejecutar en un test: son ~2.400 peticiones a un
    servicio público y la lanza el propietario (decisión O6-2). Lo que sí
    se puede comprobar es la única forma que hay de perder el ritmo -- un
    `transport` inyectado -- y que ningún punto de entrada de producción
    la use."""

    def _construcciones_de_cliente(self):
        import ast
        from pathlib import Path

        raiz = Path(__file__).resolve().parents[2] / "src" / "boe_agent"
        for fichero in sorted(raiz.rglob("*.py")):
            arbol = ast.parse(fichero.read_text(encoding="utf-8"))
            for nodo in ast.walk(arbol):
                if not isinstance(nodo, ast.Call):
                    continue
                nombre = nodo.func
                llamado = (
                    nombre.id
                    if isinstance(nombre, ast.Name)
                    else nombre.attr
                    if isinstance(nombre, ast.Attribute)
                    else None
                )
                if llamado == "Cliente":
                    yield str(fichero.relative_to(raiz)), nodo

    def test_hay_construcciones_de_cliente_que_mirar(self):
        """Control positivo. Sin él, el test de abajo pasaría igual de bien
        si el escáner no encontrara nada -- la cara 4 del defecto de la
        casa: una rama a la que no llega población lo pasa todo sin
        existir.

        **Por ruta y no por nombre de fichero** (revisión de la reordenación
        del árbol): desde que existe `comandos/`, `taxonomias.py` es dos
        ficheros -- el almacén y su enganche -- y una comparación por
        basename daba por cubierto el que no construye ningún `Cliente`.
        Comparar rutas también dice **dónde** se construye, que es lo que
        esta clase vigila: los `Cliente` de producción los levanta quien
        conduce, no un módulo de almacén."""
        encontradas = list(self._construcciones_de_cliente())
        assert len(encontradas) >= 4, encontradas
        assert {f for f, _ in encontradas} >= {
            "comandos/barrido.py",
            "comandos/conciliacion.py",
            "comandos/ingesta_de_un_dia.py",
            "comandos/taxonomias.py",
        }

    def test_ningun_punto_de_entrada_de_produccion_se_quita_el_ritmo(self):
        """Las dos formas de perder el ritmo, las dos prohibidas en `src/`:
        inyectar un `transport` (lo apaga) y pasar `pausa` (que sólo puede
        subirlo, pero si alguien lo escribe aquí es que quiso tocarlo y
        conviene que esta prueba lo cuente)."""
        culpables = [
            (fichero, palabra.arg)
            for fichero, nodo in self._construcciones_de_cliente()
            for palabra in nodo.keywords
            if palabra.arg in ("transport", "pausa")
        ]
        assert culpables == [], (
            "un Cliente de producción con transport inyectado no lleva el "
            "ritmo de la restricción 13: " + repr(culpables)
        )


class TestCicloDeVida:
    def test_el_gestor_de_contexto_cierra_el_cliente_http(self):
        """Un cliente que hace miles de peticiones paginadas no puede
        dejar el pool de conexiones vivo hasta que el intérprete salga."""
        with cliente_con(lambda r: httpx.Response(200, content=b"[]")) as c:
            with c as ctx:
                assert ctx is c
                assert not c._http.is_closed
            assert c._http.is_closed


class TestRegistro:
    """Los eventos `http.*` (diseño 2026-10-20-registro): la salud de la fuente,
    que un reintento que acaba bien no dejaba ver."""

    def test_cada_respuesta_deja_su_linea_sin_la_consulta(self):
        with capturado() as eventos:
            with cliente_con(lambda r: httpx.Response(200, content=b'[{"id":1}]')) as c:
                c.get_json("https://example.test/api/concesiones", {"page": 3, "nif": "X"})
        [linea] = eventos.de("http.respuesta")
        assert linea["host"] == "example.test" and linea["ruta"] == "/api/concesiones"
        assert linea["estado"] == 200 and linea["bytes"] == 10 and linea["level"] == "INFO"
        assert isinstance(linea["ms"], int) and linea["espera_ritmo_ms"] == 0
        assert "page" not in eventos.texto and "nif" not in eventos.texto

    def test_un_waf_no_se_reintenta_y_deja_una_parada(self):
        """Diseño T1 §2.1: `http.reintento` ya no sale para un bloqueo, y
        `http.parada` dice por qué se paró el cliente y cuántas peticiones
        llevaba, sin la consulta."""
        with capturado() as eventos:
            with cliente_con(lambda r: httpx.Response(200, content=PAGINA_WAF),
                             reintentos=3, espera_base=0) as c:
                with pytest.raises(BloqueoWAF):
                    c.get_json("https://example.test/api/concesiones", {"page": 3})
        assert eventos.de("http.reintento") == []
        assert eventos.de("http.agotado") == []
        assert len(eventos.de("http.respuesta")) == 1
        [parada] = eventos.de("http.parada")
        assert (parada["motivo"], parada["host"], parada["ruta"], parada["peticiones"],
                parada["level"]) == ("bloqueo", "example.test", "/api/concesiones", 1, "ERROR")
        assert "page" not in eventos.texto

    def test_el_tope_deja_una_parada_en_warning(self):
        with capturado() as eventos:
            with cliente_con(lambda r: httpx.Response(200, content=b"[]"), tope=1) as c:
                c.get_json("https://example.test/api")
                with pytest.raises(ClienteParado):
                    c.get_json("https://example.test/api")
        [parada] = eventos.de("http.parada")
        assert (parada["motivo"], parada["peticiones"], parada["level"]) == ("tope", 1, "WARNING")

    def test_los_reintentos_agotados_dejan_un_error(self):
        with capturado() as eventos:
            with cliente_con(lambda r: httpx.Response(200, content=CUERPO_MANTENIMIENTO[:20]),
                             reintentos=2, espera_base=0) as c:
                with pytest.raises(RespuestaInvalida):
                    c.get_json("https://example.test/api")
        [agotado] = eventos.de("http.agotado")
        assert agotado["level"] == "ERROR" and agotado["motivo"] == "RespuestaInvalida"
        assert agotado["intento"] == 2 and agotado["reintentos"] == 2

    def test_un_corte_de_red_se_registra_sin_respuesta(self):
        def handler(request):
            raise httpx.ConnectError("sin red", request=request)

        with capturado() as eventos:
            with cliente_con(handler, reintentos=2, espera_base=0) as c:
                with pytest.raises(httpx.ConnectError):
                    c.get_json("https://example.test/api")
        assert eventos.de("http.respuesta") == []
        assert [e["motivo"] for e in eventos.de("http.reintento")] == ["ConnectError"]
        assert [e["motivo"] for e in eventos.de("http.agotado")] == ["ConnectError"]
