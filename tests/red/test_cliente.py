"""El contrato de validación: tres modos de fallo que devuelven HTTP 200.

Ver docs/superpowers/specs/ingestion/06-validation.md
"""

from contextlib import contextmanager
import json
import time

import httpx
import pytest

from boe_agent.red.cliente import (
    PAUSA_POR_DEFECTO,
    AusenciaEsperada,
    BloqueoWAF,
    Cliente,
    RespuestaInvalida,
)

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
    def test_html_con_200_no_es_dato(self):
        """El fallo que importa: status 200, cuerpo HTML, latin-1."""
        with cliente_con(lambda r: httpx.Response(200, content=PAGINA_WAF)) as c:
            with pytest.raises(BloqueoWAF):
                c.get_json("https://example.test/api")

    def test_html_con_espacios_delante_tambien_se_detecta(self):
        cuerpo = b"\n  \t" + PAGINA_WAF
        with cliente_con(lambda r: httpx.Response(200, content=cuerpo)) as c:
            with pytest.raises(BloqueoWAF):
                c.get_json("https://example.test/api")

    def test_doctype_tambien_cuenta_como_html(self):
        cuerpo = b"<!doctype html><html><body>Estado HTTP 404</body></html>"
        with cliente_con(lambda r: httpx.Response(200, content=cuerpo)) as c:
            with pytest.raises(BloqueoWAF):
                c.get_json("https://example.test/api")

    def test_el_bloqueo_nunca_se_convierte_en_cero(self):
        """Una cuenta fallida no es un cero. Ver 06-validation."""
        with cliente_con(lambda r: httpx.Response(200, content=PAGINA_WAF)) as c:
            with pytest.raises(BloqueoWAF):
                c.total_elements("https://example.test/api")


class TestAusenciaEsperada:
    def test_404_de_boe_es_ausencia_no_error(self):
        """Domingo: 404 con cuerpo XML aunque Accept sea JSON."""
        with cliente_con(lambda r: httpx.Response(404, content=NO_HAY_BOLETIN)) as c:
            with pytest.raises(AusenciaEsperada):
                c.get_json("https://www.boe.es/datosabiertos/api/boe/sumario/20260906")

    def test_404_con_cuerpo_vacio_sigue_siendo_ausencia_no_respuesta_invalida(self):
        """Fija el orden entre dos peldaños: el de 404 (paso 3) va
        deliberadamente *antes* que el de cuerpo vacío (paso 5). Un recurso
        ausente de verdad -- un domingo sin sumario -- legítimamente no
        trae cuerpo; si el peldaño de cuerpo vacío se colara por delante
        del de 404, ese domingo se convertiría en RespuestaInvalida, que
        está en _REINTENTABLES, y cada domingo se reintentaría tres veces
        contra una API pública antes de fallar con el diagnóstico
        equivocado. Quien mueva el peldaño de cuerpo vacío hacia arriba
        -- razonando, con la propia regla de este módulo ("forma antes que
        estado"), que debería ir primero -- necesita ver este test ponerse
        en rojo para saber qué acaba de romper."""
        with cliente_con(lambda r: httpx.Response(404, content=b"")) as c:
            with pytest.raises(AusenciaEsperada):
                c.get_json("https://www.boe.es/datosabiertos/api/boe/sumario/20260906")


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


class TestCodificacion:
    def test_json_utf8_se_decodifica(self):
        cuerpo = '{"content":[{"beneficiario":"Q2866001G CRUZ ROJA ESPAÑOLA"}],"advertencia":"x"}'
        with cliente_con(
            lambda r: httpx.Response(200, content=cuerpo.encode("utf-8"))
        ) as c:
            d = c.get_json("https://example.test/api")
        assert d["content"][0]["beneficiario"].endswith("ESPAÑOLA")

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
        # mismo sobre que el test de arriba acepta.
        assert json.loads(en_latin1.decode("latin-1")) == json.loads(cuerpo)

        with cliente_con(lambda r: httpx.Response(200, content=en_latin1)) as c:
            with pytest.raises(RespuestaInvalida, match="UTF-8"):
                c.get_json("https://example.test/api")


class TestFormaDeRespuesta:
    def test_sobre_paginado_exige_advertencia(self):
        """BDNS incluye 'advertencia' en toda respuesta paginada."""
        sin = b'{"content":[],"totalElements":0}'
        with cliente_con(lambda r: httpx.Response(200, content=sin)) as c:
            with pytest.raises(RespuestaInvalida):
                c.get_json("https://example.test/api", exige_advertencia=True)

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

    def test_json_escalar_no_es_objeto_ni_array(self):
        """Un cuerpo 200 de 'null' (o un número, o una cadena) decodifica
        como JSON válido pero no tiene ninguna de las dos formas que este
        cliente entiende: ni el sobre paginado ni el array de taxonomía."""
        with cliente_con(lambda r: httpx.Response(200, content=b"null")) as c:
            with pytest.raises(RespuestaInvalida):
                c.get_json("https://example.test/api")


class TestCuerpoVacio:
    """El cuarto modo de fallo: 204 con cuerpo vacío. Ver el hallazgo del
    2026-09-12 en docs/superpowers/specs/ingestion/02-api-bdns.md --
    ?vpd=ZZZ en /finalidades devuelve 204, Content-Type application/json,
    cero bytes. Es un éxito de status, así que el paso 4 no dispara; y no
    hay cuerpo mal formado que decodificar, así que el mensaje no puede
    hablar de JSON inválido."""

    def test_204_con_cuerpo_vacio_es_respuesta_invalida(self):
        with cliente_con(lambda r: httpx.Response(204, content=b"")) as c:
            with pytest.raises(RespuestaInvalida) as excinfo:
                c.get_json("https://example.test/api/finalidades")
        assert "204" in str(excinfo.value)
        assert "JSON" not in str(excinfo.value)

    def test_200_con_cuerpo_vacio_tambien_es_respuesta_invalida(self):
        """La escalera reacciona a la ausencia de cuerpo, no al 204
        concretamente: un 200 vacío es igual de inservible."""
        with cliente_con(lambda r: httpx.Response(200, content=b"")) as c:
            with pytest.raises(RespuestaInvalida) as excinfo:
                c.get_json("https://example.test/api/finalidades")
        assert "200" in str(excinfo.value)
        assert "JSON" not in str(excinfo.value)

    def test_cuerpo_de_solo_espacios_tambien_se_rechaza(self):
        """Espacios en blanco tampoco son JSON, y tampoco son dato."""
        with cliente_con(lambda r: httpx.Response(204, content=b"   \n\t  ")) as c:
            with pytest.raises(RespuestaInvalida):
                c.get_json("https://example.test/api/finalidades")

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


class TestReintentos:
    def test_reintenta_y_acaba_saliendo(self):
        intentos = {"n": 0}

        def handler(request):
            intentos["n"] += 1
            if intentos["n"] < 3:
                return httpx.Response(200, content=PAGINA_WAF)
            return httpx.Response(200, content=b'[{"id":1}]')

        with cliente_con(handler, reintentos=3, espera_base=0) as c:
            assert c.get_json("https://example.test/api") == [{"id": 1}]
        assert intentos["n"] == 3

    def test_agotados_los_reintentos_lanza(self):
        with cliente_con(
            lambda r: httpx.Response(200, content=PAGINA_WAF),
            reintentos=2,
            espera_base=0,
        ) as c:
            with pytest.raises(BloqueoWAF):
                c.get_json("https://example.test/api")

    def test_ausencia_esperada_no_se_reintenta(self):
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
        y se reintenta igual que un bloqueo WAF o una forma inválida."""
        intentos = {"n": 0}

        def handler(request):
            intentos["n"] += 1
            if intentos["n"] < 2:
                raise httpx.ConnectTimeout("tiempo de conexión agotado", request=request)
            return httpx.Response(200, content=b"[{\"id\":1}]")

        with cliente_con(handler, reintentos=2, espera_base=0) as c:
            assert c.get_json("https://example.test/api") == [{"id": 1}]
        assert intentos["n"] == 2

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
            return httpx.Response(200, content=PAGINA_WAF)

        with cliente_con(handler, reintentos=3, espera_base=0) as c:
            with pytest.raises(BloqueoWAF):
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
            lambda r: httpx.Response(200, content=PAGINA_WAF),
            reintentos=4,
            espera_base=0.5,
        ) as c:
            with pytest.raises(BloqueoWAF):
                c.get_json("https://example.test/api")
        assert llamadas == [0.5, 1.0, 2.0]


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

    def test_la_segunda_peticion_espera_lo_que_le_falte_al_intervalo(
        self, monkeypatch
    ):
        """El ritmo es un **intervalo mínimo entre peticiones**, no una
        espera ciega: la primera no espera y la segunda espera lo que le
        falte."""
        dormido = []
        monkeypatch.setattr(
            "boe_agent.red.cliente.time.sleep", lambda segundos: dormido.append(segundos)
        )
        with cliente_con(
            lambda r: httpx.Response(200, content=b"[]"), pausa=0.05
        ) as c:
            c.get_json("https://example.test/api")
            assert dormido == []
            c.get_json("https://example.test/api")
        assert len(dormido) == 1
        assert 0 < dormido[0] <= 0.05

    def test_una_peticion_lenta_no_paga_ninguna_espera_de_mas(self, monkeypatch):
        """Intervalo entre **comienzos**, no hueco entre respuesta y
        petición. Las peticiones del mega-día cuestan 11-14 s cada una
        pasados ~400.000 de offset: un hueco ciego les añadiría ~40 min al
        año entero sin proteger nada más. Y es lo que hace que el ritmo
        **componga** con cualquier pausa que ya hubiera arriba en vez de
        duplicarla."""
        dormido = []
        monkeypatch.setattr(
            "boe_agent.red.cliente.time.sleep", lambda segundos: dormido.append(segundos)
        )

        def handler(request):
            fin = time.monotonic() + 0.06
            while time.monotonic() < fin:
                pass
            return httpx.Response(200, content=b"[]")

        with cliente_con(handler, pausa=0.05) as c:
            c.get_json("https://example.test/api")
            c.get_json("https://example.test/api")
        assert dormido == []

    def test_el_ritmo_alcanza_tambien_a_total_elements(self, monkeypatch):
        """Las 365 sondas de `contar_dia` del barrido del año entran por
        `total_elements`, no por `get_json`. Si el ritmo viviera en el
        recorrido de páginas, quedarían fuera."""
        dormido = []
        monkeypatch.setattr(
            "boe_agent.red.cliente.time.sleep", lambda segundos: dormido.append(segundos)
        )
        sobre = b'{"advertencia":"x","totalElements":7,"content":[]}'
        with cliente_con(lambda r: httpx.Response(200, content=sobre), pausa=0.05) as c:
            c.total_elements("https://example.test/api")
            c.total_elements("https://example.test/api")
        assert len(dormido) == 1

    def test_el_reintento_tambien_pasa_por_el_ritmo(self, monkeypatch):
        """Un reintento es otra petición a la misma administración. El
        backoff de `_con_reintentos` es otra cosa -- corre **tras** un
        fallo -- y los dos se suman sobre el mismo reloj sin duplicarse,
        porque el ritmo mide desde el comienzo de la petición anterior."""
        dormido = []
        monkeypatch.setattr(
            "boe_agent.red.cliente.time.sleep", lambda segundos: dormido.append(segundos)
        )
        intentos = {"n": 0}

        def handler(request):
            intentos["n"] += 1
            if intentos["n"] < 2:
                return httpx.Response(200, content=PAGINA_WAF)
            return httpx.Response(200, content=b"[]")

        with cliente_con(handler, reintentos=2, espera_base=0, pausa=0.05) as c:
            assert c.get_json("https://example.test/api") == []
        assert len(dormido) == 1 and 0 < dormido[0] <= 0.05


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

    def test_cerrar_cierra_el_cliente_http(self):
        with cliente_con(lambda r: httpx.Response(200, content=b"[]")) as c:
            c.cerrar()
            assert c._http.is_closed
