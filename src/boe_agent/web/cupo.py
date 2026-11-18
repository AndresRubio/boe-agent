"""El cupo del chat (diseño 2026-10-09-unidad-g1-guardrails-chat §2, punto 3):
cuántas preguntas por dirección en un minuto, cuántas en total por día UTC, y
una sola plaza ante el modelo.

Capa `web/`, pura y de biblioteca estándar: no sabe de HTTP ni de FastAPI;
`app.py` le pasa la dirección y traduce el rechazo a un 429 o un 503. El
reloj se inyecta para las pruebas y es `time.time` (segundos de época) por
defecto, porque el día es el de UTC.

Invariantes:
- Una pregunta rechazada no gasta nada: ni el minuto de su dirección ni el día.
- El minuto es deslizante (los últimos 60 s), no el minuto del reloj.
- La plaza no espera: quien la encuentra ocupada lo sabe en el acto. Un
  `with` que lanza la suelta igual.
- Las direcciones que no han preguntado en el último minuto se olvidan:
  la memoria crece con quien pregunta, no con quien preguntó.
"""

import math
import threading
import time
from collections import deque
from collections.abc import Callable
from contextlib import contextmanager
from dataclasses import dataclass

POR_MINUTO = 6
POR_DIA = 500
SEGUNDOS_DEL_DIA = 86_400
ESPERA_DE_LA_PLAZA = 5


@dataclass(frozen=True)
class Rechazo:
    """Por qué no entra (`"minuto"` o `"dia"`) y cuántos segundos enteros faltan."""

    motivo: str
    espera: int


class Cupo:
    def __init__(self, *, por_minuto: int = POR_MINUTO, por_dia: int = POR_DIA,
                 reloj: Callable[[], float] = time.time):
        self.por_minuto = por_minuto
        self.por_dia = por_dia
        self._reloj = reloj
        self._por_direccion: dict[str, deque[float]] = {}
        self._dia: int | None = None
        self._del_dia = 0
        self._candado = threading.Lock()
        self._plaza = threading.Lock()

    def contar(self, direccion: str) -> Rechazo | None:
        """Apunta una pregunta de `direccion` y devuelve `None`; o el `Rechazo`
        sin apuntar nada."""
        ahora = self._reloj()
        with self._candado:
            dia = int(ahora // SEGUNDOS_DEL_DIA)
            if dia != self._dia:
                self._dia, self._del_dia = dia, 0
                # Una vez al día se olvidan las direcciones que no han vuelto: sin esto,
                # cada dirección que preguntó una vez se quedaría mientras viva la app.
                self._por_direccion = {
                    d: cola for d, cola in self._por_direccion.items() if cola[-1] > ahora - 60}
            cola = self._por_direccion.get(direccion)
            if cola is not None:
                while cola and cola[0] <= ahora - 60:
                    cola.popleft()
                if not cola:
                    del self._por_direccion[direccion]
                    cola = None
            if cola is not None and len(cola) >= self.por_minuto:
                return Rechazo("minuto", math.ceil(cola[0] + 60 - ahora))
            if self._del_dia >= self.por_dia:
                return Rechazo("dia", math.ceil((dia + 1) * SEGUNDOS_DEL_DIA - ahora))
            self._por_direccion.setdefault(direccion, deque()).append(ahora)
            self._del_dia += 1
            return None

    @contextmanager
    def plaza(self):
        """`True` dentro del `with` si la plaza era libre (y queda tomada hasta
        salir); `False` si estaba ocupada."""
        libre = self._plaza.acquire(blocking=False)
        try:
            yield libre
        finally:
            if libre:
                self._plaza.release()
