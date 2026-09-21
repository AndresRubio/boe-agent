"""La única aritmética de calendario del proyecto: un rango explícito de días
y su compresión a tramos contiguos.

Capa `dominio/`: sólo librería estándar. No abre conexiones, no sale a la red
y no sabe de qué libro salen los días que se le pasan.

Invariantes:
- Es la única copia de estas tres funciones. Vivían duplicadas en cuatro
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
"""

from __future__ import annotations

from datetime import date, timedelta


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
