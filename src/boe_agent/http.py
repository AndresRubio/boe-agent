"""Cliente HTTP con validación de forma antes que estado.

Esta API tiene tres modos de fallo que devuelven HTTP 200: un bloqueo del
WAF llega como página HTML en latin-1; un parámetro de consulta desconocido
se ignora en silencio y se devuelve la tabla completa sin filtrar; un
cuerpo de error llega en una codificación distinta a la de éxito (UTF-8).
Confiar en el status code produce números confiados y equivocados.

Por eso la forma del cuerpo se valida antes que el status code. Ver
docs/superpowers/specs/ingestion/06-validation.md.
"""

from collections.abc import Callable
import json
import time

import httpx

from boe_agent.errores import ErrorIngesta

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


class Cliente:
    """Cliente HTTP de solo lectura que valida forma antes que estado."""

    def __init__(
        self,
        *,
        transport: httpx.BaseTransport | None = None,
        reintentos: int = 3,
        espera_base: float = 0.5,
        timeout: float = 60.0,
    ) -> None:
        if reintentos < 1:
            raise ValueError(f"reintentos debe ser >= 1, no {reintentos}")
        self._reintentos = reintentos
        self._espera_base = espera_base
        self._http = httpx.Client(
            transport=transport,
            timeout=timeout,
            headers={"User-Agent": USER_AGENT, "Accept": ACCEPT},
        )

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

    def _get_json_una_vez(
        self, url: str, params: dict | None, *, exige_advertencia: bool
    ) -> tuple[dict | list, str]:
        # 1. La petición y la lectura del cuerpo como bytes crudos.
        response = self._http.get(url, params=params)
        contenido = response.content

        # 2. Forma antes que estado: un bloqueo del WAF llega como HTML con
        #    status 200. Esta comprobación precede a cualquier otra.
        #
        #    `lstrip()` copia el cuerpo entero, y se acepta a sabiendas: el
        #    paso 1 ya lo materializó completo en memoria con `.content`,
        #    así que no hay copia que ahorrar. Recortar antes de limpiar
        #    (`contenido[:N].lstrip()`) sí cambiaría el comportamiento: un
        #    prefijo de espacios más largo que N escondería el `<html` que
        #    viene detrás y el bloqueo se colaría como dato. Detectarlo
        #    siempre vale más que ahorrar una copia que no cuesta nada.
        inicio = contenido.lstrip()[:16].lower()
        if inicio.startswith(b"<html") or inicio.startswith(b"<!doctype html"):
            raise BloqueoWAF(f"el WAF bloqueó la petición a {url}")

        # 3. Ausencia legítima del recurso (p. ej. BOE en domingo).
        if response.status_code == 404:
            raise AusenciaEsperada(f"{url} no existe (404)")

        # 4. Cualquier otro error HTTP.
        if response.status_code >= 400:
            raise RespuestaInvalida(f"{url} devolvió el status {response.status_code}")

        # 5. Cuerpo vacío con un status que no es de error: un cuarto modo
        #    de fallo, real y no hipotético (hallazgo del 2026-09-12,
        #    docs/superpowers/specs/ingestion/02-api-bdns.md). `?vpd=ZZZ`
        #    en /finalidades devuelve 204, Content-Type application/json,
        #    cero bytes. Es más traicionero que los pasos 3 y 4 porque 204
        #    es éxito -- nunca dispara el paso 4 -- y el cuerpo no está
        #    mal formado: sencillamente no está. Sin esta comprobación, el
        #    paso 6 fallaría con JSONDecodeError y el mensaje acusaría
        #    "no es JSON UTF-8 válido", el diagnóstico equivocado: no hay
        #    nada que decodificar, y un operador que lo lea se pondría a
        #    buscar un bug de codificación que no existe. Un cuerpo de
        #    solo espacios se trata igual -- tampoco es JSON y tampoco es
        #    dato -- por eso se compara `contenido.strip()` y no
        #    `contenido` a secas. Para el cuarto invariante del proyecto
        #    ("un resultado vacío es un error, no un dato"), esto es esa
        #    trampa disfrazada de éxito.
        #
        #    RespuestaInvalida sigue en _REINTENTABLES a propósito: el
        #    módulo ya trata un sobre truncado como transitorio, y un
        #    cuerpo vacío es el caso límite de un truncamiento. Es una
        #    decisión, no un olvido.
        if not contenido.strip():
            raise RespuestaInvalida(
                f"{url} devolvió el status {response.status_code} con el cuerpo vacío"
            )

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
