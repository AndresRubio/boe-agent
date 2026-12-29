"""Base común de los fallos esperados de ingesta.

Define `ErrorIngesta`, de la que deriva todo error de fuente, de migración
o de lote inaceptable, para que el orquestador pueda escribir un solo
`except` para "un fallo de ingesta esperado".

También define la jerarquía de los errores de fuente (`ErrorFuente` y sus
cuatro hijas), que `red/cliente.py` lanza y reexporta. Viven aquí y no allí
porque `fuentes/`, `db/` y `comandos/` las lanzan o las capturan, e
importarlas desde `red/cliente.py` cargaría `httpx` en módulos que no salen a
la red.

`ParadaDura` es la base de los fallos que describen un bug nuestro: la lista
cerrada de once que fija `tests/guardas/test_paradas_duras.py`.

`CorridaEnCurso` la lanza `db/cerrojo.py` y la captura `comandos/registro.correr`
sin importar `db/`.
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
    """Hubo respuesta, pero el cuerpo no tiene la forma que exigimos.

    `repetible` es `False` cuando la fuente rechazó la petición misma (un 400,
    un 403): repetirla igual no cambia la respuesta. `espera_pedida` son los
    segundos de su cabecera `Retry-After`, o `None`."""

    def __init__(self, mensaje: str, *, repetible: bool = True,
                 espera_pedida: float | None = None) -> None:
        super().__init__(mensaje)
        self.repetible = repetible
        self.espera_pedida = espera_pedida


class ClienteParado(ErrorFuente):
    """El cliente se negó a pedir: un bloqueo del WAF o su tope de
    peticiones lo pararon antes, y un cliente parado ya no sale a la red.

    Es un `ErrorFuente` a propósito (diseño 2026-11-11-unidad-t1-endurecimiento §2.1): los manejadores de día
    existentes (`_FALLOS_DE_UN_DIA` de los dos barridos) convierten la
    petición negada en la fila `fallo` del día en su libro, y ningún bucle
    necesita una cláusula nueva. Qué significa la parada para una corrida lo
    decide quien lee `Cliente.parada`."""


class ParadaDura(ErrorIngesta):
    """Un fallo que describe un bug nuestro y no una anomalía de la fuente:
    lo que se escribió, o se iba a escribir, contradice una regla que el
    código tenía que cumplir.

    Sigue siendo un `ErrorIngesta`, así que ningún `except` existente cambia.
    Añade un nombre para la pregunta de quien corre sin nadie mirando: ¿esto se
    reintenta o se para? Bajo la cola el día vuelve a `pendiente` sin gastar un
    intento y la excepción sube.

    No se cuentan intentos: a la quinta corrida el día quedaría en
    `dead_letter` y la sexta seguiría como si nada, que es resolver la parada
    por agotamiento (diseño `2026-11-11-unidad-t1-endurecimiento-design.md`
    §2.4). La lista es cerrada: `tests/guardas/test_paradas_duras.py` compara
    las subclases con once nombres escritos.
    """


class CorridaEnCurso(ErrorIngesta):
    """Otra sesión tiene el cerrojo de corrida de esta base: hay otro comando
    escribiendo. No se ha escrito nada. Un comando a mano sale con 3
    (`comandos/registro.correr`)."""
