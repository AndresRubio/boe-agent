"""Las líneas del registro de eventos (`boe_agent.comandos.registro`), leídas
como las leería un panel: JSON, una por línea, por el manejador de verdad.

Por qué aquí y no en cada fichero: la forma de la línea es una sola regla que
afirman `red/`, los comandos y la web, y dos copias del lector divergirían el
día que cambie el sobre.
"""

from collections.abc import Iterator
from contextlib import contextmanager
import io
import json
import logging

from boe_agent.comandos import registro


class Eventos:
    """Lo que el registro escribió mientras duró `capturado`."""

    def __init__(self, flujo: io.StringIO) -> None:
        self._flujo = flujo

    @property
    def texto(self) -> str:
        """Las líneas tal cual, para buscar lo que no debe aparecer."""
        return self._flujo.getvalue()

    def todos(self) -> list[dict]:
        return [json.loads(linea) for linea in self.texto.splitlines() if linea.strip()]

    def de(self, evento: str) -> list[dict]:
        return [e for e in self.todos() if e["evento"] == evento]


@contextmanager
def capturado(componente: str = "prueba", nivel: str = "DEBUG") -> Iterator[Eventos]:
    """Configura el registro hacia un búfer y lo deja como estaba al salir."""
    raiz = logging.getLogger(registro.RAIZ)
    antes = (list(raiz.handlers), raiz.level, raiz.propagate)
    flujo = io.StringIO()
    registro.configurar(componente, flujo=flujo, entorno={registro.VARIABLE_NIVEL: nivel})
    try:
        yield Eventos(flujo)
    finally:
        manejadores, nivel_antes, propaga = antes
        for h in list(raiz.handlers):
            raiz.removeHandler(h)
        for h in manejadores:
            raiz.addHandler(h)
        raiz.setLevel(nivel_antes)
        raiz.propagate = propaga
