"""Las dos guardas de lote de las dimensiones derivadas (`entidad`,
`convocante`, `organo`): una pasada vacía o menguada no se escribe.

Invariantes:
- No hay bandera para saltárselas.
- Son puras y corren antes de escribir: tras lanzar, la transacción del
  llamante sigue viva y la dimensión intacta.
- El mensaje dice de qué dimensión habla: las clases son las mismas para las
  tres, y el texto es lo único que las distingue.

Spec: `docs/superpowers/specs/storage/03-entidades.md`.
"""

from __future__ import annotations

from boe_agent.dominio.errores import ParadaDura


class DimensionVacia(ParadaDura):
    """La proyección salió vacía y aplicarla pondría a cero una dimensión que
    sostiene recuentos. No se escribe nada.

    Proyectar sobre una base recién migrada no es este error: no hay nada que
    destruir, y sin esa distinción la primera ejecución de todas no tendría
    camino de vuelta."""


class DimensionMenguada(ParadaDura):
    """La pasada conservaría menos recuentos vigentes de los que permite el
    umbral de su dimensión. No se escribe nada.

    `DimensionVacia` sólo ve el extremo: una pasada que trae parte de las
    claves no está vacía pero pone el resto a cero. Si la desaparición fuera
    real, hay que comprobarla contra la fuente y aplicarla como cambio
    deliberado, nunca bajando el umbral."""


def verificar_no_vacia(
    claves: int,
    *,
    vigentes: int,
    sostenidos: int,
    con_vigentes: str,
    sin_vigentes: str,
) -> None:
    """Lanza `DimensionVacia` si la pasada no trae ninguna clave y el libro
    tiene filas vigentes (mensaje `con_vigentes`) o la dimensión sostiene
    recuentos (mensaje `sin_vigentes`).

    Son dos mensajes porque el arreglo es distinto: un fallo de la proyección,
    o un libro enterrado."""
    if claves:
        return
    if vigentes > 0:
        raise DimensionVacia(con_vigentes)
    if sostenidos > 0:
        raise DimensionVacia(sin_vigentes)


def recuentos_supervivientes(antes: dict[str, int], despues: dict[str, int]) -> dict[str, int]:
    """Por clave, lo que queda de lo que había: `min(antes, después)`.

    No basta con que la clave siga en el lote: dejar viva una sola fila de
    cada una hundiría los recuentos sin que la guarda dijera nada. Y una clave
    nueva no compensa a otra que se hunde."""
    return {clave: min(veces, despues.get(clave, 0)) for clave, veces in antes.items()}


def verificar_no_menguada(
    supervivientes: int,
    anteriores: int,
    *,
    umbral: float,
    nombre_del_umbral: str,
    conserva: str,
    detalle: str = "",
) -> None:
    """Lanza `DimensionMenguada` si `supervivientes` baja de `umbral` por
    `anteriores`. `conserva` abre el mensaje: qué recuentos conserva la
    pasada y de qué dimensión."""
    if supervivientes >= umbral * anteriores:
        return
    raise DimensionMenguada(
        f"{conserva}, por debajo del {umbral:.0%} que exige "
        f"{nombre_del_umbral}.{detalle} No se escribe nada: dejar la "
        f"dimensión desactualizada es preferible a dejarla vaciada. No hay "
        f"ninguna bandera para saltarse esto"
    )
