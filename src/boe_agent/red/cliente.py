"""Cliente HTTP con validación de forma antes que estado.

Capa `red/`. No sabe de ninguna fuente concreta.

Invariantes:
- La mayoría de los modos de fallo de esta API devuelven HTTP 200 (WAF en
  HTML, parámetro ignorado en silencio, 204 con cuerpo vacío, JSON válido
  de mantenimiento): confiar en el status code produce números confiados y
  equivocados, así que la forma del cuerpo se valida antes.
- La escalera numerada de `_get_json_una_vez`/`_traer_cuerpo` está ordenada
  a propósito y no se reordena.
- Un bloqueo del WAF no se reintenta: para el cliente, y un cliente parado no
  vuelve a pedir (`Cliente.parada`). El tope, si lo hay, también lo para.

Spec: `docs/superpowers/specs/ingestion/02-api-bdns.md`.
"""

from collections.abc import Callable
from dataclasses import dataclass
import json
import logging
import time
from urllib.parse import urlsplit

import httpx

# Definidas en `dominio/errores.py` para que importarlas no cargue `httpx`;
# se reexportan aquí, donde se lanzan. `ErrorFuente` no se usa en este módulo:
# el alias redundante es la forma de declarar la reexportación.
from boe_agent.dominio.errores import (
    AusenciaEsperada,
    BloqueoWAF,
    ClienteParado,
    ErrorFuente as ErrorFuente,
    RespuestaInvalida,
)

#: Identifica el proyecto ante una API pública de la administración con la
#: dirección de su repositorio, sin correo ni teléfono: va en cada petición.
#: Solo ASCII: httpx codifica así las cabeceras y rechaza el resto con
#: `UnicodeEncodeError`.
USER_AGENT = "boe-agent/0.1 (+https://github.com/AndresRubio/boe-agent; auditoria de gasto publico)"

#: Ambos contratos de fuente piden JSON explícitamente
#: (docs/superpowers/specs/ingestion/02-api-bdns.md y 03-api-boe.md). El 404 de
#: BOE en domingo está caracterizado bajo esta cabecera, y el valor por
#: defecto de httpx (`*/*`) no es ese contrato.
ACCEPT = "application/json"

#: Intervalo mínimo entre los comienzos de dos peticiones, en segundos.
#: Respetar el ritmo de un servicio público es una restricción del dueño; vive
#: aquí y no en cada recorrido porque es el único punto por el que pasan
#: las tres poblaciones de peticiones del proyecto. 149 peticiones seguidas
#: sin pausa no produjeron ningún 429; de ahí 1,0 s.
PAUSA_POR_DEFECTO = 1.0


#: Se reintentan los fallos transitorios o de forma. Nunca la ausencia
#: legítima del recurso (`AusenciaEsperada` no está en esta tupla), ni un
#: bloqueo del WAF: la primera página de bloqueo para el cliente, y repetir la
#: petición sólo insiste contra el bloqueo (diseño 2026-11-11-unidad-t1-endurecimiento §2.1). Tampoco
#: `ClienteParado`, que es la negativa de un cliente ya parado.
_REINTENTABLES = (RespuestaInvalida, httpx.TransportError)

#: Los 4xx que hablan del momento y no de la petición: se repiten, como un 5xx.
_RECHAZOS_TEMPORALES = frozenset({408, 429})

#: Lo más que se espera por un `Retry-After`, en segundos. Si la fuente pide
#: más, la petición se da por fallida: repetirla antes sería no hacerle caso.
ESPERA_MAXIMA_PEDIDA = 60.0

#: Los dos motivos de `Parada`: una página de bloqueo del WAF, o el tope de
#: peticiones con el que nació el cliente.
PARADA_POR_BLOQUEO = "bloqueo"
PARADA_POR_TOPE = "tope"


@dataclass(frozen=True)
class Parada:
    """Por qué se paró un cliente y cuántas peticiones llevaba enviadas,
    reintentos incluidos."""

    motivo: str
    peticiones: int


#: Emite los eventos `http.*` del registro (diseño 2026-10-20-registro): la
#: salud de la fuente. Sin ellos, un reintento que acaba bien no deja rastro,
#: y el WAF o el mantenimiento de BDNS sólo se ven si agotan los reintentos.
log = logging.getLogger(__name__)


def _donde(url: str) -> dict[str, str]:
    """El servidor y la ruta de `url`, sin la consulta: los paneles agrupan por
    ruta, y los parámetros (página, fechas) harían de cada petición un grupo."""
    partes = urlsplit(url)
    return {"host": partes.hostname or "", "ruta": partes.path}


def _ritmo(pausa: float | None, *, va_a_la_fuente: bool) -> float:
    """El intervalo mínimo entre peticiones con el que nace un cliente.

    Lanza `ValueError` si `pausa` es negativa, o si es menor que
    `PAUSA_POR_DEFECTO` en un cliente que va a la fuente real.

    El ritmo sólo se apaga inyectando un `transport` (ningún llamante de
    producción lo hace). Bajarlo con `pausa=` en un cliente real se rechaza a
    propósito, para que no se copie y pegue como si fuera una opción
    cualquiera; subirlo sí se admite.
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


def _espera_pedida(response: httpx.Response) -> float | None:
    """Los segundos de la cabecera `Retry-After`, o `None` si no viene o no es
    un entero. La forma de fecha no se lee, y manda la espera propia: no está
    medido si BDNS o el BOE mandan alguna de las dos."""
    pedida = response.headers.get("Retry-After", "").strip()
    return float(pedida) if pedida.isascii() and pedida.isdigit() else None


def _espera_para_repetir(exc: Exception, propia: float) -> float | None:
    """Los segundos que hay que esperar para repetir la petición que acabó en
    `exc`: `propia`, o los que pidió la fuente si son más. `None` si no se
    repite."""
    if not isinstance(exc, RespuestaInvalida):
        return propia
    pedida = exc.espera_pedida or 0.0
    if not exc.repetible or pedida > ESPERA_MAXIMA_PEDIDA:
        return None
    return max(propia, pedida)


def _espera_pendiente(pausa: float, ultima: float | None, ahora: float) -> float:
    """Segundos que faltan para el intervalo mínimo, o 0.

    `ultima` es el comienzo de la petición anterior (reloj monótono), o
    `None` si no ha salido ninguna: la primera nunca espera.

    El intervalo se mide entre comienzos, no entre respuesta y petición: así
    compone con cualquier espera de arriba (el backoff de `_con_reintentos`,
    la pausa de un recorrido) en vez de sumarse a ella.
    """
    if not pausa or ultima is None:
        return 0.0
    return max(0.0, pausa - (ahora - ultima))


class Cliente:
    """Cliente HTTP de solo lectura que valida forma antes que estado.

    También guarda el ritmo con el que se le pide a la fuente
    (`PAUSA_POR_DEFECTO`, `_ritmo`) y el estado de parada: tras una página de
    bloqueo, o al llegar a `tope` peticiones, no vuelve a salir a la red
    (`parada`)."""

    def __init__(
        self,
        *,
        transport: httpx.BaseTransport | None = None,
        reintentos: int = 3,
        espera_base: float = 0.5,
        timeout: float = 60.0,
        pausa: float | None = None,
        tope: int | None = None,
    ) -> None:
        if reintentos < 1:
            raise ValueError(f"reintentos debe ser >= 1, no {reintentos}")
        if tope is not None and tope < 1:
            raise ValueError(
                f"tope debe ser None o un entero >= 1, no {tope}: un cliente "
                f"que no puede pedir nada no sirve para nada"
            )
        self._reintentos = reintentos
        self._espera_base = espera_base
        self._pausa = _ritmo(pausa, va_a_la_fuente=transport is None)
        #: El número máximo de peticiones, o `None` sin tope. El llamante lo
        #: pone: `red/` no sabe de fuentes ni de corridas.
        self._tope = tope
        #: Las peticiones enviadas, reintentos incluidos.
        self._peticiones = 0
        #: `None` mientras el cliente pueda pedir.
        self._parada: Parada | None = None
        #: Comienzo de la última petición, en el reloj monótono. `None`
        #: mientras no haya salido ninguna: la primera nunca espera.
        self._ultima_peticion: float | None = None
        #: Lo que esperó la última petición por el ritmo, para `http.respuesta`.
        self._espera_del_turno = 0.0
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

    @property
    def parada(self) -> Parada | None:
        """`None` mientras el cliente pueda pedir; la `Parada` desde el
        bloqueo o el tope que lo paró. Se lee, no se cambia: un cliente parado
        no se rearma."""
        return self._parada

    @property
    def peticiones(self) -> int:
        """Las peticiones enviadas por este cliente, reintentos incluidos."""
        return self._peticiones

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
        solicitada: la que compuso httpx con `params` incluidos, leída de la
        petición que de verdad salió, no reensamblada a mano aquí.

        Sirve para registrar procedencia: guardar `source_url` sin sus
        parámetros describe una petición distinta de la que se hizo, y al
        repetirla devuelve otro recorte o la tabla entera.
        """
        return self._con_reintentos(
            lambda: self._get_json_una_vez(
                url, params, exige_advertencia=exige_advertencia
            )
        )

    def total_elements(self, url: str, params: dict | None = None) -> int:
        return self._con_reintentos(lambda: self._total_elements_una_vez(url, params))

    def _con_reintentos[T](self, intentar: Callable[[], T]) -> T:
        """Ejecuta `intentar` reintentando los fallos transitorios o de
        forma. Un sobre truncado y un 500 reciben el mismo trato, se
        detecten en get_json o en total_elements. Un bloqueo del WAF no está
        entre ellos: para el cliente (`_REINTENTABLES`). Un rechazo de la
        petición misma sube al primer intento (`_espera_para_repetir`)."""
        for intento in range(1, self._reintentos + 1):
            try:
                return intentar()
            except _REINTENTABLES as exc:
                motivo = {"motivo": type(exc).__name__, "intento": intento,
                          "reintentos": self._reintentos}
                espera = _espera_para_repetir(exc, self._espera_base * (2 ** (intento - 1)))
                if intento == self._reintentos or espera is None:
                    log.error("http.agotado", extra={"campos": motivo})
                    raise
                log.warning("http.reintento", extra={"campos": {**motivo, "espera_s": espera}})
                if espera:
                    time.sleep(espera)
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
        self._espera_del_turno = espera

    def _parar(self, motivo: str, url: str) -> None:
        """Deja el cliente parado y lo anota en `http.parada`, con el servidor
        y la ruta de `url` y sin la consulta. Ninguna petición posterior sale
        (`_traer_cuerpo`)."""
        self._parada = Parada(motivo, self._peticiones)
        log.log(
            logging.ERROR if motivo == PARADA_POR_BLOQUEO else logging.WARNING,
            "http.parada",
            extra={"campos": {"motivo": motivo, **_donde(url),
                              "peticiones": self._peticiones}},
        )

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

        Los comparten la puerta de JSON y la de texto: una copia en cada una
        deriva, como ya pasó con el peldaño 5 (cuerpo vacío).
        """
        # Antes del peldaño 0, la parada: un cliente parado no vuelve a salir
        # a la red, venga la petición del bucle que venga. Es lo que hace que
        # un bloqueo cueste una petición y no una por cada día que quede.
        if self._parada is not None:
            raise ClienteParado(
                f"el cliente está parado ({self._parada.motivo} tras "
                f"{self._parada.peticiones} peticiones): no se pide {url}"
            )
        # Y el tope, contado antes de enviar y aquí, por donde pasan también
        # los reintentos: la petición número `tope + 1` no sale.
        if self._tope is not None and self._peticiones >= self._tope:
            self._parar(PARADA_POR_TOPE, url)
            raise ClienteParado(
                f"el cliente llegó a su tope de {self._tope} peticiones: "
                f"no se pide {url}"
            )

        # 0. El ritmo va aquí, en la única función que de verdad sale a la red,
        #    para que lo tengan las tres poblaciones de peticiones del proyecto
        #    y también los reintentos.
        self._esperar_turno()
        self._peticiones += 1

        sale = time.monotonic()
        try:
            response = self._http.get(url, params=params)
        except httpx.DecodingError as exc:
            # Un cuerpo comprimido que llegó dañado es una respuesta mal
            # formada. No es un `TransportError`: sin esto no se reintenta.
            raise RespuestaInvalida(
                f"el cuerpo de {url} no se pudo descomprimir: {exc}"
            ) from exc
        contenido = response.content
        # Antes de la escalera, para anotar el hecho crudo también cuando un
        # peldaño lo rechaza. El tiempo es el de pedir y leer el cuerpo entero,
        # sin la espera del ritmo, que va aparte.
        log.info("http.respuesta", extra={"campos": {
            **_donde(str(response.request.url)), "estado": response.status_code,
            "bytes": len(contenido), "ms": round((time.monotonic() - sale) * 1000),
            "espera_ritmo_ms": round(self._espera_del_turno * 1000)}})

        # 2. Forma antes que estado: un bloqueo del WAF llega como HTML con
        #    status 200, así que esto precede a cualquier otra comprobación.
        #    Recortar antes de limpiar (`contenido[:N].lstrip()`) sí cambiaría
        #    el comportamiento: un prefijo de espacios más largo que N
        #    escondería el `<html`. El cliente se para antes de lanzar.
        inicio = contenido.lstrip()[:16].lower()
        if inicio.startswith(b"<html") or inicio.startswith(b"<!doctype html"):
            self._parar(PARADA_POR_BLOQUEO, url)
            raise BloqueoWAF(f"el WAF bloqueó la petición a {url}")

        # 3. Ausencia legítima del recurso (p. ej. BOE en domingo).
        if response.status_code == 404:
            raise AusenciaEsperada(f"{url} no existe (404)")

        # 4. Cualquier otro error HTTP. Un 4xx rechaza esta petición y no se repite,
        #    salvo los dos que hablan del momento.
        if response.status_code >= 400:
            raise RespuestaInvalida(
                f"{url} devolvió el status {response.status_code}",
                repetible=response.status_code >= 500
                or response.status_code in _RECHAZOS_TEMPORALES,
                espera_pedida=_espera_pedida(response),
            )

        # 5. Cuerpo vacío con status que no es de error (`?vpd=ZZZ` en
        #    /finalidades devuelve 204, JSON, cero bytes). Más traicionero que
        #    3 y 4 porque 204 es éxito y el cuerpo no está mal formado,
        #    sencillamente no está; sin esto el paso 6 acusaría "no es JSON
        #    UTF-8 válido", el diagnóstico equivocado. Sigue en
        #    `_REINTENTABLES` a propósito: es el caso límite de un sobre
        #    truncado, que el módulo ya trata como transitorio.
        if not contenido.strip():
            raise RespuestaInvalida(
                f"{url} devolvió el status {response.status_code} con el cuerpo vacío"
            )

        return contenido, response

    def _get_texto_una_vez(self, url: str, params: dict | None) -> tuple[str, str]:
        contenido, response = self._traer_cuerpo(url, params)

        # Los cuerpos de éxito son UTF-8; no se cae a latin-1: fabricaría
        # texto plausible desde bytes rotos, y el content_hash de L0 se
        # calcularía sobre esa fabricación en vez de lo que mandó la fuente.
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
        except ValueError as exc:
            # `UnicodeDecodeError`, `JSONDecodeError` y el `ValueError` a secas
            # de un entero de más de 4.300 cifras.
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

        # La URL se toma de la petición que realmente salió (httpx ya compuso
        # ahí `params`): lo que se registra como procedencia debe ser lo que
        # se pidió.
        return datos, str(response.request.url)
