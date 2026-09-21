"""Base común de los fallos esperados de ingesta.

Define `ErrorIngesta`, de la que deriva todo error de fuente, de migración
o de lote inaceptable, para que el orquestador pueda escribir un solo
`except` para "un fallo de ingesta esperado".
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
