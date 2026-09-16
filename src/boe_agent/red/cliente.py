"""Cliente HTTP con validación de forma antes que estado.

La mayoría de los modos de fallo de esta API devuelven HTTP 200: el WAF
responde una página HTML en latin-1, un parámetro desconocido se ignora en
silencio y vuelve la tabla entera sin filtrar, un cuerpo de error llega en
latin-1 donde los de éxito son UTF-8, un 204 trae cero bytes, y una consulta
cara contesta JSON válido diciendo que la base está en mantenimiento. Confiar
en el status code produce números confiados y equivocados, así que la forma del
cuerpo se valida antes -- la escalera numerada de `_get_json_una_vez` está
ordenada a propósito y no se reordena. Lista completa: `AGENTS.md`;
caracterización: `ingestion/02-api-bdns.md` y `06-validation.md`.
"""

from collections.abc import Callable
import json
import time

import httpx

from boe_agent.dominio.errores import ErrorIngesta

#: Identifica el proyecto ante una API pública de la administración, sin
#: datos personales: esta cabecera se envía en cada petición y este
#: repositorio puede ser público. Solo ASCII: httpx exige codificar las
#: cabeceras como ASCII y rechaza con UnicodeEncodeError si no lo son.
USER_AGENT = "boe-agent/0.1 (+https://github.com/boe-agent; auditoria de gasto publico)"

#: Ambos contratos de fuente piden JSON explícitamente
#: (docs/superpowers/specs/ingestion/02-api-bdns.md y 03-api-boe.md). No es
#: decorativo: el 404 de BOE en domingo está caracterizado específicamente
#: bajo esta cabecera, y el valor por defecto de httpx (`*/*`) no es ese
#: contrato.
ACCEPT = "application/json"

#: Intervalo mínimo entre los **comienzos** de dos peticiones, en segundos.
#:
#: La restricción 13 dice que la fuente es un servicio público de una
#: administración y que el ritmo es parte del diseño. Hasta la unidad 6 el
#: proyecto la cumplía sobre el **0,6 %** de su tráfico: el único `time.sleep`
#: de camino feliz en todo `src/` estaba en `recorrer_grandes_beneficiarios`
#: (15 peticiones por conciliación), mientras el barrido del año --2.024-2.297
#: páginas más 365 sondas, ~4 h, ~14 GB-- iba tan rápido como la red lo
#: sirviera.
#:
#: Vive aquí y no en cada recorrido porque éste es el único punto por el que
#: pasan las tres poblaciones de peticiones del proyecto: un `pausa=` en
#: `recorrer_dia` dejaría fuera las sondas de `contar_dia`, habría que
#: enhebrarlo por tres firmas, y un endpoint nuevo nacería sin él.
#:
#: Valor medido: 149 peticiones seguidas al agregado sin pausa no produjeron
#: ningún 429, y de ahí se fijó 1,0 s como ritmo del proyecto.
PAUSA_POR_DEFECTO = 1.0


class ErrorFuente(ErrorIngesta):
    """Base de todos los errores al obtener datos de una fuente."""


class BloqueoWAF(ErrorFuente):
    """El WAF rechazó la petición: cuerpo HTML, sea cual sea el status."""


class AusenciaEsperada(ErrorFuente):
    """El recurso legítimamente no existe (p. ej. BOE en domingo)."""


class RespuestaInvalida(ErrorFuente):
    """Hubo respuesta, pero el cuerpo no tiene la forma que exigimos."""


#: Se reintentan los fallos transitorios o de forma. Nunca la ausencia
#: legítima del recurso (AusenciaEsperada no está en esta tupla).
_REINTENTABLES = (BloqueoWAF, RespuestaInvalida, httpx.TransportError)


def _ritmo(pausa: float | None, *, va_a_la_fuente: bool) -> float:
    """El intervalo mínimo entre peticiones con el que nace un cliente.

    **El ritmo sólo se apaga inyectando un `transport`**, y no hay otra forma.
    Un cliente con transporte inyectado no habla con ningún servicio: es un
    `httpx.MockTransport`. Los ~1.500 tests offline ya lo inyectan todos, y
    ninguno de los cuatro llamantes de producción (`barrido`, `taxonomias`,
    `paginas_redactadas`, `conciliacion`) pasa transporte.

    En un cliente que **sí** va a la fuente, `pausa` por debajo de
    `PAUSA_POR_DEFECTO` es un `ValueError`, no una opción -- la diferencia con
    un `pausa=0` corriente, que se copia y se pega igual de bien que la llamada
    desnuda y encima parece deliberado (misma razón que la decisión D6-1 para
    rechazar una bandera en `aplicar()`). Subirlo sí se puede: ir más despacio
    con una administración nunca es un error.
    """
    if pausa is None:
        return PAUSA_POR_DEFECTO if va_a_la_fuente else 0.0
    if pausa < 0:
        raise ValueError(f"pausa debe ser >= 0, no {pausa}")
    if va_a_la_fuente and pausa < PAUSA_POR_DEFECTO:
        raise ValueError(
            f"pausa={pausa} baja el ritmo por debajo de los "
            f"{PAUSA_POR_DEFECTO} s del proyecto en un cliente que va a la "
            f"fuente real. El ritmo no se apaga desde aquí: la fuente es un "
            f"servicio público de una administración (restricción 13) y el "
            f"barrido del año le pide miles de peticiones. Para un test, "
            f"inyecta un transport; para ir más despacio, sube la pausa"
        )
    return pausa


def _espera_pendiente(pausa: float, ultima: float | None, ahora: float) -> float:
    """Lo que falta para que se cumpla el intervalo mínimo, o 0.

    **Entre comienzos, no entre respuesta y petición.** El coste de una
    petición lo manda el offset: pasados ~400.000 una página cuesta 11-14 s, y
    un hueco ciego de 1 s tras cada respuesta añadiría ~40 minutos al año
    entero sin pedirle a la fuente ni una petición menos por segundo. Medir
    desde el comienzo de la anterior acota el ritmo a lo que de verdad protege
    y hace que **componga** con cualquier espera de arriba (el backoff de
    `_con_reintentos`, la pausa de un recorrido) en vez de sumarse a ella.
    """
    if not pausa or ultima is None:
        return 0.0
    return max(0.0, pausa - (ahora - ultima))


class Cliente:
    """Cliente HTTP de solo lectura que valida forma antes que estado.

    **Y el sitio donde vive el ritmo con el que se le pide a la fuente.**
    Ver `PAUSA_POR_DEFECTO` y `_ritmo`."""

    def __init__(
        self,
        *,
        transport: httpx.BaseTransport | None = None,
        reintentos: int = 3,
        espera_base: float = 0.5,
        timeout: float = 60.0,
        pausa: float | None = None,
    ) -> None:
        if reintentos < 1:
            raise ValueError(f"reintentos debe ser >= 1, no {reintentos}")
        self._reintentos = reintentos
        self._espera_base = espera_base
        self._pausa = _ritmo(pausa, va_a_la_fuente=transport is None)
        #: Comienzo de la última petición, en el reloj monótono. `None`
        #: mientras no haya salido ninguna: la primera nunca espera.
        self._ultima_peticion: float | None = None
        self._http = httpx.Client(
            transport=transport,
            timeout=timeout,
            headers={"User-Agent": USER_AGENT, "Accept": ACCEPT},
        )

    @property
    def pausa(self) -> float:
        """El intervalo mínimo entre peticiones de este cliente, en
        segundos. Se lee, no se cambia: un cliente a medio recorrido no
        puede bajarse el ritmo."""
        return self._pausa

    def __enter__(self) -> "Cliente":
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.cerrar()

    def cerrar(self) -> None:
        """Cierra el cliente HTTP subyacente y libera sus conexiones."""
        self._http.close()

    def get_json(
        self, url: str, params: dict | None = None, *, exige_advertencia: bool = False
    ) -> dict | list:
        datos, _url_efectiva = self.get_json_con_url(
            url, params, exige_advertencia=exige_advertencia
        )
        return datos

    def get_json_con_url(
        self, url: str, params: dict | None = None, *, exige_advertencia: bool = False
    ) -> tuple[dict | list, str]:
        """Como `get_json`, pero devuelve además la URL efectivamente
        solicitada: la que compuso httpx con `params` incluidos, leída de
        la petición que de verdad salió, no reensamblada a mano aquí.

        Existe para poder registrar procedencia. Guardar como `source_url`
        una URL sin sus parámetros de consulta describe una petición
        distinta de la que se hizo: replayed, devuelve otro recorte o la
        tabla entera. En un sistema cuya propiedad rectora es la
        auditabilidad, eso es peor que no tener la columna.
        """
        return self._con_reintentos(
            lambda: self._get_json_una_vez(
                url, params, exige_advertencia=exige_advertencia
            )
        )

    def total_elements(self, url: str, params: dict | None = None) -> int:
        return self._con_reintentos(lambda: self._total_elements_una_vez(url, params))

    def _con_reintentos(self, intentar: Callable[[], object]) -> object:
        """Ejecuta `intentar` reintentando los fallos transitorios o de
        forma. Un sobre truncado o un bloqueo del WAF reciben el mismo
        trato, se detecten en get_json o en total_elements."""
        for intento in range(1, self._reintentos + 1):
            try:
                return intentar()
            except _REINTENTABLES:
                if intento == self._reintentos:
                    raise
                if self._espera_base:
                    time.sleep(self._espera_base * (2 ** (intento - 1)))
        raise AssertionError("inalcanzable: __init__ exige reintentos >= 1")

    def _esperar_turno(self) -> None:
        """Espera lo que falte para el intervalo mínimo y anota el
        comienzo de esta petición."""
        espera = _espera_pendiente(
            self._pausa, self._ultima_peticion, time.monotonic()
        )
        if espera > 0:
            time.sleep(espera)
        self._ultima_peticion = time.monotonic()

    def _total_elements_una_vez(self, url: str, params: dict | None) -> int:
        datos, _url_efectiva = self._get_json_una_vez(
            url, params, exige_advertencia=True
        )
        total = datos.get("totalElements") if isinstance(datos, dict) else None
        if not isinstance(total, int) or isinstance(total, bool):
            raise RespuestaInvalida(
                f"'totalElements' ausente o no entero en la respuesta de {url}"
            )
        return total

    def _traer_cuerpo(self, url: str, params: dict | None) -> tuple[bytes, httpx.Response]:
        """Los peldaños 0-5 de la escalera: los que no miran el formato.

        Los comparten la puerta de JSON y la de texto. Están aquí, y no
        copiados en cada una, porque una copia deriva: el peldaño 5 (cuerpo
        vacío) se añadió después que el resto, y en dos copias habría
        aterrizado en una sola.
        """
        # 0. El ritmo. Va aquí, en la única función que de verdad sale a
        #    la red, para que lo tengan las tres poblaciones de peticiones
        #    del proyecto -- las páginas de `recorrer_dia`, las sondas de
        #    `contar_dia` (que entran por `total_elements`, no por
        #    `get_json`) y el agregado de `grandesbeneficiarios` -- y
        #    también los reintentos, que son peticiones como las demás.
        self._esperar_turno()

        # 1. La petición y la lectura del cuerpo como bytes crudos.
        response = self._http.get(url, params=params)
        contenido = response.content

        # 2. Forma antes que estado: un bloqueo del WAF llega como HTML con
        #    status 200, así que esto precede a cualquier otra comprobación.
        #    `lstrip()` copia el cuerpo entero a sabiendas -- el paso 1 ya lo
        #    materializó con `.content`. Recortar antes de limpiar
        #    (`contenido[:N].lstrip()`) sí cambiaría el comportamiento: un
        #    prefijo de espacios más largo que N escondería el `<html`.
        inicio = contenido.lstrip()[:16].lower()
        if inicio.startswith(b"<html") or inicio.startswith(b"<!doctype html"):
            raise BloqueoWAF(f"el WAF bloqueó la petición a {url}")

        # 3. Ausencia legítima del recurso (p. ej. BOE en domingo).
        if response.status_code == 404:
            raise AusenciaEsperada(f"{url} no existe (404)")

        # 4. Cualquier otro error HTTP.
        if response.status_code >= 400:
            raise RespuestaInvalida(f"{url} devolvió el status {response.status_code}")

        # 5. Cuerpo vacío con status que no es de error. Real, no hipotético
        #    (2026-09-12, `02-api-bdns.md`): `?vpd=ZZZ` en /finalidades
        #    devuelve 204, Content-Type application/json, cero bytes. Más
        #    traicionero que los pasos 3 y 4 porque 204 es éxito y el cuerpo no
        #    está mal formado: sencillamente no está. Sin esto, el paso 6
        #    fallaría con JSONDecodeError acusando "no es JSON UTF-8 válido" --
        #    el diagnóstico equivocado, que manda al operador a buscar un bug
        #    de codificación inexistente. Se compara `contenido.strip()` para
        #    tratar igual un cuerpo de sólo espacios. Es el cuarto invariante
        #    ("un resultado vacío es un error, no un dato") disfrazado de éxito.
        #
        #    `RespuestaInvalida` sigue en `_REINTENTABLES` a propósito: un
        #    cuerpo vacío es el caso límite de un sobre truncado, que el módulo
        #    ya trata como transitorio. Es una decisión, no un olvido.
        if not contenido.strip():
            raise RespuestaInvalida(
                f"{url} devolvió el status {response.status_code} con el cuerpo vacío"
            )

        return contenido, response

    def _get_texto_una_vez(self, url: str, params: dict | None) -> tuple[str, str]:
        contenido, response = self._traer_cuerpo(url, params)

        # Los cuerpos de éxito son UTF-8; no se cae a latin-1. Caer aquí
        # fabricaría texto plausible desde bytes rotos, y el content_hash de
        # L0 se calcularía sobre esa fabricación en vez de sobre lo que la
        # fuente mandó.
        try:
            texto = contenido.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise RespuestaInvalida(f"el cuerpo de {url} no es UTF-8 válido: {exc}") from exc

        return texto, str(response.request.url)

    def get_texto(self, url: str, params: dict | None = None) -> str:
        """El cuerpo como texto. Para fuentes que no hablan JSON (BOE: XML)."""
        return self.get_texto_con_url(url, params)[0]

    def get_texto_con_url(self, url: str, params: dict | None = None) -> tuple[str, str]:
        """El texto y la URL que de verdad salió, para la procedencia."""
        return self._con_reintentos(lambda: self._get_texto_una_vez(url, params))

    def _get_json_una_vez(
        self, url: str, params: dict | None, *, exige_advertencia: bool
    ) -> tuple[dict | list, str]:
        contenido, response = self._traer_cuerpo(url, params)

        # 6. Los cuerpos de éxito son UTF-8; no se cae a latin-1 aquí.
        try:
            datos = json.loads(contenido.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise RespuestaInvalida(
                f"el cuerpo de {url} no es JSON UTF-8 válido: {exc}"
            ) from exc

        # 7. JSON válido no basta: solo entendemos el sobre paginado (dict)
        #    o el array de taxonomía (list). Un escalar (null, un número,
        #    una cadena) decodifica limpio pero no es ninguna de las dos.
        if not isinstance(datos, (dict, list)):
            raise RespuestaInvalida(f"el cuerpo de {url} no es un objeto ni un array JSON")

        # 8. El sobre paginado de BDNS siempre trae 'advertencia'; los
        #    arrays desnudos de taxonomía no llevan sobre y quedan exentos.
        if isinstance(datos, dict) and exige_advertencia and "advertencia" not in datos:
            raise RespuestaInvalida(f"falta 'advertencia' en la respuesta de {url}")

        # La URL se toma de la petición que realmente salió (httpx ya
        # compuso ahí `params`), no se reensambla a mano: lo que se
        # registra como procedencia debe ser lo que se pidió.
        return datos, str(response.request.url)
