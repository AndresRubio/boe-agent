"""La única aritmética de calendario del proyecto: un rango explícito de días,
su compresión a tramos contiguos y el día de hoy en Madrid.

Capa `dominio/`: sólo librería estándar. No abre conexiones, no sale a la red
y no sabe de qué libro salen los días que se le pasan.

Invariantes:
- Es la única copia de estas funciones. Vivían duplicadas en cuatro
  comandos y dos guardas del mismo error divergen; ésta es una sola.
- La contigüidad y el recorrido se deciden por aritmética de `date`, nunca de
  cadenas: la fuente no avisa cuando una fecha sale mal (`32/13/2025` no da
  error, rueda el desbordamiento y contesta 200 con registros de otro día), y
  el 31 de enero y el 1 de febrero son contiguos aunque sus dos cadenas no se
  parezcan en nada.
- Un rango invertido lanza `ValueError` en vez de devolver una lista vacía:
  cero días recorridos informarían de que todo está en orden sin haber mirado
  nada, que es exactamente el falso "todo en orden" que el barrido y la
  proyección existen para impedir.
- "Hoy" es el día de Madrid, nunca el de la máquina ni el de la base, que corre
  en `Etc/UTC`.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

#: La zona del calendario del proyecto (diseño T1 §2.6). Los datos de zonas
#: los pone el sistema: macOS los trae y la imagen base de
#: `despliegue/Dockerfile` también (comprobado el 2026-11-11 con
#: `--network none`, diseño T1 §1.8).
ZONA_DE_MADRID = ZoneInfo("Europe/Madrid")


def dias_del_rango(desde: date, hasta: date) -> list[date]:
    """Los días de `[desde, hasta]`, los dos extremos incluidos.

    Lanza `ValueError` si el rango va al revés, en vez de devolver una lista
    vacía. No sale a la red.

    Por qué: aritmética de `date`, nunca de cadenas, porque la fuente no avisa
    cuando una fecha sale mal -- `32/13/2025` no da error, rueda el
    desbordamiento y contesta 200 con registros de otro día. Y un rango de cero
    días informaría "0 días, 0 fallos": un parte de salud sobre un rango que
    nadie ha mirado."""
    if hasta < desde:
        raise ValueError(
            f"el rango va al revés: desde={desde.isoformat()} es posterior "
            f"a hasta={hasta.isoformat()}; un barrido de cero días "
            f"informaría de que todo está en orden sin haber mirado nada"
        )
    return [desde + timedelta(days=n) for n in range((hasta - desde).days + 1)]


def tramos(ventanas: list[str]) -> list[tuple[str, str]]:
    """Agrupa una lista **ordenada** de días ISO en tramos contiguos.

    No sale a la red.

    Por qué: a 365 días una lista suelta de 200 fechas es ilegible y una
    truncada es una mentira; el tramo es la lista entera comprimida a lo que un
    operador vuelve a pasarle al barrido tal cual. La contigüidad se decide por
    aritmética de `date`: el 31 de enero y el 1 de febrero son contiguos y sus
    dos cadenas no se parecen en nada."""
    agrupados: list[tuple[str, str]] = []
    for ventana in ventanas:
        actual = date.fromisoformat(ventana)
        if agrupados and date.fromisoformat(agrupados[-1][1]) + timedelta(days=1) == actual:
            agrupados[-1] = (agrupados[-1][0], ventana)
        else:
            agrupados.append((ventana, ventana))
    return agrupados


def describir(exc: BaseException) -> str:
    """El texto que va al libro. Lleva el tipo además del mensaje: los
    mensajes de esta base de código son explícitos, pero `ConnectError('')`
    existe y una fila que solo diga `''` no sirve para decidir nada."""
    return f"{type(exc).__name__}: {exc}"


def hoy_en_madrid(ahora: datetime | None = None) -> date:
    """El día del calendario en Madrid del instante `ahora`, o del reloj si
    no se pasa.

    Lanza `ValueError` si `ahora` no lleva zona. No sale a la red.

    Por qué Madrid: un día no ha terminado hasta que termina allí, y un día
    encolado antes de terminar se sondea a medio publicar (diseño T1 §2.3).
    Por qué rechazar un `ahora` sin zona: `astimezone` lo leería en la hora
    local de la máquina, y el día dependería de dónde corre el proceso."""
    if ahora is None:
        ahora = datetime.now(timezone.utc)
    elif ahora.tzinfo is None:
        raise ValueError(
            f"ahora={ahora!r} no lleva zona horaria: sin ella no se sabe qué "
            f"día es en Madrid"
        )
    return ahora.astimezone(ZONA_DE_MADRID).date()


def ayer_en_madrid(ahora: datetime | None = None) -> date:
    """El día anterior a `hoy_en_madrid(ahora)`: el último en que puede
    terminar una ventana. Lanza lo mismo que `hoy_en_madrid`."""
    return hoy_en_madrid(ahora) - timedelta(days=1)
