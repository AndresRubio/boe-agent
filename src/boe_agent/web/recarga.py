"""La recarga de lo que la web lee al arrancar y puede cambiar bajo ella:
el bloque del periodo del chat, las listas cerradas y el sello de la copia.

Capa `web/`, de biblioteca estándar: no abre ninguna conexión, corre los
lectores que le dan. Cada petición llama a `tocar`; como mucho una vez por
`intervalo` arranca, en un hilo demonio, una comprobación del sello, y sólo si
cambió lee de nuevo y sustituye `actual` con una asignación.

Invariantes:
- Una visita nunca espera a la comprobación: `tocar` sólo mira el reloj y, a
  lo sumo, lanza el hilo.
- Una sola comprobación a la vez, y la siguiente no empieza hasta pasada la
  espera desde que empezó la anterior (la primera cuenta desde la construcción).
  La espera es un `intervalo`; tras cada comprobación fallida se dobla, hasta
  `intervalo * MULTIPLO_MAXIMO`, y la primera que acaba bien la devuelve a un
  `intervalo`.
- Si algo falla, `actual` queda como estaba y la marca de "en marcha" se
  limpia: la siguiente comprobación, pasada la espera, lo intenta otra vez.
  Un evento de fallo lleva el paso (`sello`, `lectura`, o `hilo` si el hilo no
  arrancó) y la clase de la excepción, nunca su texto (el de psycopg puede traer
  la conexión). Ni la comprobación ni `tocar` lanzan: la petición que tocó no
  acaba en un 500 por una recarga.
- Sin sello inicial (`Cargado.sello is None`) no se vigila nada.

Spec: `docs/superpowers/specs/2026-11-12-unidad-t2-tuberia-mac-design.md` §12.2.
"""

import logging
import threading
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass

from boe_agent.db import corridas

INTERVALO = 60.0  # segundos entre dos comprobaciones, como mucho una por minuto
#: Lo más que crece la espera tras fallos seguidos: 32 intervalos, media hora larga.
#: Una lectura que falla siempre (una copia más lenta que `LIMITE_LISTAS`, un
#: rol sin una relación del chat) repetiría cada minuto los dos recorridos de
#: `concesion` y tendría ocupada una de las cuatro conexiones del chat.
MULTIPLO_MAXIMO = 32
NOMBRE_DEL_HILO = "boe-recarga"

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class Cargado:
    """Lo que la web leyó de la copia al arrancar y puede cambiar: el sello,
    las líneas del periodo y las listas cerradas del chat."""

    sello: corridas.Sello | None
    periodo: tuple[str, ...]
    listas_cerradas: Mapping[str, Mapping[str, frozenset[str]]]


def en_hilo(tarea: Callable[[], None]) -> None:
    """Corre `tarea` en un hilo demonio con nombre (`boe-recarga`): una recarga
    a medias no debe impedir que la web se pare."""
    threading.Thread(target=tarea, name=NOMBRE_DEL_HILO, daemon=True).start()


class Recarga:
    """Guarda el `Cargado` que sirve la web y lo sustituye cuando la copia cambia."""

    def __init__(
        self,
        inicial: Cargado,
        *,
        leer_sello: Callable[[], corridas.Sello],
        leer: Callable[[], tuple[Cargado, float]],
        intervalo: float = INTERVALO,
        reloj: Callable[[], float] = time.monotonic,
        iniciar: Callable[[Callable[[], None]], None] = en_hilo,
    ) -> None:
        self.actual = inicial
        self._leer_sello = leer_sello
        self._leer = leer
        self._intervalo = intervalo
        self._reloj = reloj
        self._iniciar = iniciar
        self._candado = threading.Lock()
        self._en_marcha = False
        self._ultima = reloj()
        self._espera = intervalo

    def tocar(self) -> None:
        """Arranca una comprobación si toca; no espera a que acabe."""
        if self.actual.sello is None:
            return
        with self._candado:
            ahora = self._reloj()
            if self._en_marcha or ahora - self._ultima < self._espera:
                return
            self._en_marcha = True
            self._ultima = ahora
        try:
            self._iniciar(self._comprobar)
        except Exception as e:
            # Si el hilo no arranca, nadie limpiaría la marca y no habría más
            # comprobaciones; y la petición que tocó no ha de acabar en un 500 por ello.
            with self._candado:
                self._en_marcha = False
            self._fallo("hilo", e)

    def _comprobar(self) -> None:
        """Compara el sello y, si cambió, lee y sustituye; nunca lanza."""
        paso = "sello"
        try:
            empezada = self._reloj()
            sello = self._leer_sello()
            if sello == self.actual.sello:
                self._espera = self._intervalo
                return
            paso = "lectura"
            nuevo, listas_s = self._leer()
            cambio = [
                parte for parte in ("arranque", "base", "corrida")
                if getattr(sello, parte) != getattr(self.actual.sello, parte)
            ]
            self.actual = nuevo
            self._espera = self._intervalo
            log.info("web.recarga", extra={"campos": {
                "cambio": cambio,
                "periodo_lineas": len(nuevo.periodo),
                "listas_s": listas_s,
                "segundos": round(self._reloj() - empezada, 3),
            }})
        except Exception as e:
            # Se captura todo: un hilo que lanza imprime su traza, con el mensaje de psycopg.
            self._fallo(paso, e)
        finally:
            with self._candado:
                self._en_marcha = False

    def _fallo(self, paso: str, error: Exception) -> None:
        """Dobla la espera (hasta su tope) y deja `web.recarga_fallida` con el
        paso, la clase y la espera nueva. La marca la limpia quien llama."""
        with self._candado:
            self._espera = min(self._espera * 2, self._intervalo * MULTIPLO_MAXIMO)
            espera = self._espera
        log.warning("web.recarga_fallida", extra={"campos": {
            "paso": paso, "excepcion": type(error).__name__, "espera_s": espera}})
