"""Base común de los fallos esperados de ingesta.

Define `ErrorIngesta`, de la que deriva todo error de fuente, de migración
o de lote inaceptable, para que el orquestador pueda escribir un solo
`except` para "un fallo de ingesta esperado".

También define la jerarquía de los errores de fuente (`ErrorFuente` y sus
tres hijas), que `red/cliente.py` lanza y reexporta. Viven aquí y no allí
porque `fuentes/` y, a través de ella, `db/` y `comandos/` las lanzan o las
capturan, e importarlas desde `red/cliente.py` cargaba `httpx` en módulos que
no salen a la red: era la fuga que medía el `xfail` de
`tests/comandos/test_proyeccion.py::TestPurezaEstructural` (2026-10-14).
"""


class ErrorIngesta(Exception):
    """Un fallo esperado al ingerir datos: la fuente no devolvió lo que
    debía, una migración ya aplicada no cuadra con su fichero, o un lote es
    inaceptable.

    "Esperado" quiere decir previsto y nombrado, no inofensivo: son
    condiciones que el sistema reconoce y sobre las que puede informar.
    Quedan fuera a propósito los errores de uso de la API interna -- el
    `ValueError` de `autocommit=True` o de `reintentos=0` -- y los bugs:
    esos no deben colarse en el `except` del orquestador, porque no son
    algo de lo que informar, sino algo que arreglar.
    """


class ErrorFuente(ErrorIngesta):
    """Base de todos los errores al obtener datos de una fuente."""


class BloqueoWAF(ErrorFuente):
    """El WAF rechazó la petición: cuerpo HTML, sea cual sea el status."""


class AusenciaEsperada(ErrorFuente):
    """El recurso legítimamente no existe (p. ej. BOE en domingo)."""


class RespuestaInvalida(ErrorFuente):
    """Hubo respuesta, pero el cuerpo no tiene la forma que exigimos."""
