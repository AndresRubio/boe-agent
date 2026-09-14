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

#: Intervalo mínimo entre los **comienzos** de dos peticiones, en segundos.
#:
#: La restricción 13 dice que la fuente es un servicio público de una
#: administración y que el ritmo es parte del diseño. Hasta la revisión de
#: costuras de la unidad 6 el proyecto la cumplía sobre el **0,6 %** de su
#: tráfico: el único `time.sleep` de un camino feliz en todo `src/` estaba
#: dentro de `recorrer_grandes_beneficiarios` -- 15 peticiones por corrida
#: de conciliación --, mientras que el barrido del año (2.024-2.297
#: páginas más 365 sondas de `contar_dia`, ~4 h, ~14 GB) iba tan rápido
#: como la red lo sirviera. No fue una decisión de nadie: `http.py` era el
#: fichero que ninguna tarea de la unidad podía tocar, y la suma de dos
#: abstenciones individualmente correctas dejó el hueco.
#:
#: Vive aquí y no en cada recorrido porque éste es el único punto por el
#: que pasan las tres poblaciones de peticiones del proyecto. Un `pausa=`
#: en `recorrer_dia` dejaría fuera las sondas de `contar_dia`, habría que
#: enhebrarlo por tres firmas, y un endpoint nuevo nacería sin él. En el
#: cliente no hay que acordarse.
#:
#: El valor sale de lo medido en la tarea 5 de la unidad: 149 peticiones
#: seguidas al agregado sin pausa no produjeron ningún 429, y de ahí se
#: fijó 1,0 s como ritmo del proyecto.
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

    **Cómo se apaga el ritmo en un test, y por qué apagarlo no es el
    camino fácil en producción.**

    Se apaga inyectando un `transport`, y no hay otra forma. Un cliente
    con `transport` inyectado no habla con ningún servicio: es un
    `httpx.MockTransport`, que es un objeto de test. Los ~1.500 tests
    offline de este proyecto ya lo inyectan todos -- no hubo que tocar
    ninguno -- y ninguno de los cuatro llamantes de producción
    (`barrido`, `taxonomias`, `l0`, `conciliacion`) pasa transporte.

    Y en un cliente que **sí** va a la fuente el ritmo no se puede bajar:
    `pausa` por debajo de `PAUSA_POR_DEFECTO` es un `ValueError`, no una
    opción. Esto es deliberado y es la diferencia con un `pausa=0`
    corriente, que se copia y se pega igual de bien que la llamada
    desnuda y encima parece deliberado (la misma razón por la que la
    decisión D6-1 rechazó una bandera en `aplicar()`). Subirlo sí se
    puede: ir más despacio con una administración nunca es un error.

    El único gesto capaz de dejar sin ritmo a una corrida real es
    sustituir el transporte de la fuente por otro, y quien hace eso ya no
    está hablando con la fuente."""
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
    petición lo manda el offset, no el `pageSize`: pasados ~400.000 de
    offset una página cuesta 11-14 s. Un hueco ciego de 1 s tras cada
    respuesta le añadiría ~40 minutos al año entero sin pedirle a la
    fuente ni una petición menos por segundo. Medir desde el comienzo de
    la anterior acota el ritmo a lo que de verdad protege -- una petición
    por segundo como mucho -- y, de paso, hace que este ritmo **componga**
    con cualquier espera que ya hubiera arriba (el backoff de
    `_con_reintentos`, o la pausa de un recorrido) en vez de sumarse a
    ella."""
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

    def _get_json_una_vez(
        self, url: str, params: dict | None, *, exige_advertencia: bool
    ) -> tuple[dict | list, str]:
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
