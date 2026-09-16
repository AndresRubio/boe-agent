"""Base común de los fallos esperados de ingesta.

Las unidades de la fase 1 (cliente HTTP, ejecutor de migraciones, carga de
taxonomías) se construyeron en paralelo y cada una definió su jerarquía de
excepciones sin relación con las demás. El resultado es que no había forma
de escribir un solo `except` para "un fallo de ingesta esperado", que es
exactamente lo que el orquestador de la fase 2 necesita. Cada módulo nuevo
encarece introducirlo después.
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
