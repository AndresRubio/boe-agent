"""El mapeo `departamento -> finalidad` que da `organo.dominio_politica`.

Capa `dominio/`: sólo librería estándar (`csv`, `importlib.resources`). No
abre conexiones, no sale a la red y no sabe qué es un `organo`.

Invariantes:
- La clave es el `<departamento codigo>` que publica la fuente, nunca el
  nombre: `departamento_nombre` es documentación, igual que `nota`.
- El mapa es un dato auditable, no un cálculo: una fila repetida o una
  `finalidad` no entera son errores de fichero, no un `0` silencioso.
- `dominio_de` es total: un código ausente del mapa o `None` da
  `DOMINIO_SIN_MAPEAR`, nunca `KeyError` ni `None`.

Spec: `docs/superpowers/specs/2026-09-22-unidad-s7-organo-design.md` (DS7-3..5).
"""

from __future__ import annotations

import csv
import functools
from importlib import resources
from pathlib import Path

#: `0` = "esta fuente no tiene fila en el mapa". No es ninguna `finalidad`:
#: los ids publicados de `finalidad` van de 1 a 21, medido.
DOMINIO_SIN_MAPEAR = 0

_PAQUETE_DATOS = "boe_agent.datos"
_NOMBRE_CSV = "dominio_politica.csv"


@functools.cache
def cargar_dominios(*, ruta: Path | None = None) -> dict[str, int]:
    """El mapa `departamento_codigo -> finalidad`, leído del CSV publicado.

    Lanza `ValueError` si una `finalidad` no es un entero mayor que cero,
    si un código aparece dos veces, si una fila trae un código vacío o si
    una fila corta hace que la lectura del CSV falle. No sale a la red.

    Cacheada con `functools.cache`, con clave `ruta` incluida: el CSV
    publicado no cambia entre llamadas dentro de un proceso, y sin caché
    `dominio_de` reabriría el fichero en cada NIF. La caché es por `ruta`,
    así que dos rutas distintas -- por ejemplo un fichero temporal de test
    y el CSV publicado -- no se pisan entre sí.

    Por qué: un mapa que se deja pisar por la última fila, o que acepta una
    `finalidad` no numérica sin quejarse, es un fichero que nadie audita de
    verdad -- el error temprano es lo que hace el CSV fiable como dato."""
    if ruta is not None:
        texto = ruta.read_text(encoding="utf-8")
    else:
        texto = (
            resources.files(_PAQUETE_DATOS).joinpath(_NOMBRE_CSV).read_text(encoding="utf-8")
        )

    mapa: dict[str, int] = {}
    lector = csv.DictReader(texto.splitlines())
    for fila in lector:
        try:
            codigo = fila["departamento_codigo"].strip()
        except (TypeError, ValueError, AttributeError, KeyError) as exc:
            raise ValueError(
                f"fila incompleta en {_NOMBRE_CSV}: {fila!r}"
            ) from exc
        if not codigo:
            raise ValueError(
                f"departamento_codigo vacío en {_NOMBRE_CSV}: {fila!r}"
            )
        if codigo in mapa:
            raise ValueError(
                f"código de departamento repetido en {_NOMBRE_CSV}: {codigo!r}"
            )
        try:
            finalidad = int(fila["finalidad"])
        except (TypeError, ValueError) as exc:
            raise ValueError(
                f"finalidad no entera en {_NOMBRE_CSV} para {codigo!r}: "
                f"{fila['finalidad']!r}"
            ) from exc
        if finalidad <= 0:
            raise ValueError(
                f"finalidad no positiva en {_NOMBRE_CSV} para {codigo!r}: "
                f"{finalidad}. 0 es DOMINIO_SIN_MAPEAR, reservado para "
                f"\"sin fila\" y no escribible desde el fichero"
            )
        mapa[codigo] = finalidad
    return mapa


def dominio_de(codigo: str | None) -> int:
    """La `finalidad` asociada al departamento, o `DOMINIO_SIN_MAPEAR`.

    Total: `None` y cualquier código sin fila dan el centinela, nunca
    `KeyError`. No sale a la red.

    Por qué: `03-entidades.md` §Mapping exige la misma regla para el mapeo
    hermano -- que el código nunca reviente sobre un valor no catalogado --
    y aplica aquí por la misma razón: un `KeyError` en un mapa incompleto a
    propósito (DS7-5) tumbaría la proyección el primer día."""
    if codigo is None:
        return DOMINIO_SIN_MAPEAR
    return cargar_dominios().get(codigo, DOMINIO_SIN_MAPEAR)
