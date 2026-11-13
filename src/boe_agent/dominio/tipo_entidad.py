"""El mapeo `prefijo de NIF -> tipo_entidad`, más la lista curada de `Q`.

Capa `dominio/`: sólo librería estándar (`csv`, `importlib.resources`) y
`boe_agent.dominio.nif` (dominio -> dominio). No abre conexiones, no sale a
la red y no sabe qué es un `entidad`.

Invariantes:
- `Q` nunca tiene fila de prefijo: un `Q` no curado es `SIN_CLASIFICAR`, y
  una fila de prefijo para `Q` lo convertiría en otra cosa en silencio.
- Toda excepción empieza por `Q` y ninguna es `SIN_CLASIFICAR`: una fila
  curada que diga "sin_clasificar" es una fila que nadie curó.
- `tipo_de` es total: `None` y cualquier NIF sin fila dan `SIN_CLASIFICAR`,
  nunca `KeyError` ni `None`.

Spec: `docs/superpowers/specs/2026-09-22-unidad-p1-tipo-entidad-design.md` (P1-C1..C3).
"""

from __future__ import annotations

import csv
import functools
from importlib import resources
from pathlib import Path

from boe_agent.dominio.nif import LETRAS_DE_PERSONA_JURIDICA

#: El codominio cerrado, escrito una sola vez y comparado por texto con la
#: CHECK de `0016` en `TestElCodominioSeEscribeUnaVez`.
SIN_CLASIFICAR = "sin_clasificar"
TIPOS = frozenset({"empresa", "sin_animo_lucro", "administracion", "otros", SIN_CLASIFICAR})

_PAQUETE_DATOS = "boe_agent.datos"
_NOMBRE_CSV_PREFIJOS = "tipo_entidad_prefijos.csv"
_NOMBRE_CSV_EXCEPCIONES = "tipo_entidad_excepciones.csv"
_NOMBRE_CSV_FUERA = "tipo_entidad_fuera.csv"


def _leer_csv_empaquetado(nombre: str, ruta: Path | None) -> str:
    if ruta is not None:
        return ruta.read_text(encoding="utf-8")
    return resources.files(_PAQUETE_DATOS).joinpath(nombre).read_text(encoding="utf-8")


@functools.cache
def cargar_prefijos(*, ruta: Path | None = None) -> dict[str, str]:
    """El mapa `prefijo -> tipo`, leído del CSV publicado.

    Lanza `ValueError` si un `tipo` no está en `TIPOS`, si un prefijo no es
    una de `LETRAS_DE_PERSONA_JURIDICA`, si una fila trae `Q` (prohibido: el
    default de un `Q` no curado es `SIN_CLASIFICAR`), si un prefijo aparece
    dos veces o si una fila trae un prefijo vacío. No sale a la red.

    Cacheada con `functools.cache`, clave `ruta` incluida: el CSV publicado
    no cambia entre llamadas dentro de un proceso, y la caché es por `ruta`
    para que un fichero temporal de test y el CSV publicado no se pisen.

    Por qué: un mapa que acepta una fila `Q`, o un `tipo` inventado, es un
    fichero que nadie audita de verdad -- el error temprano es lo que hace
    el CSV fiable como dato."""
    texto = _leer_csv_empaquetado(_NOMBRE_CSV_PREFIJOS, ruta)
    mapa: dict[str, str] = {}
    lector = csv.DictReader(texto.splitlines())
    for fila in lector:
        try:
            prefijo = fila["prefijo"].strip()
        except (TypeError, ValueError, AttributeError, KeyError) as exc:
            raise ValueError(
                f"fila incompleta en {_NOMBRE_CSV_PREFIJOS}: {fila!r}"
            ) from exc
        if not prefijo:
            raise ValueError(
                f"prefijo vacío en {_NOMBRE_CSV_PREFIJOS}: {fila!r}"
            )
        if prefijo == "Q":
            raise ValueError(
                f"fila Q prohibida en {_NOMBRE_CSV_PREFIJOS}: un Q no curado "
                "es sin_clasificar por defecto, no puede tener fila de prefijo"
            )
        if prefijo not in LETRAS_DE_PERSONA_JURIDICA:
            raise ValueError(
                f"prefijo {prefijo!r} no está en LETRAS_DE_PERSONA_JURIDICA "
                f"en {_NOMBRE_CSV_PREFIJOS}"
            )
        if prefijo in mapa:
            raise ValueError(
                f"prefijo repetido en {_NOMBRE_CSV_PREFIJOS}: {prefijo!r}"
            )
        tipo = (fila.get("tipo") or "").strip()
        if tipo not in TIPOS:
            raise ValueError(
                f"tipo {tipo!r} fuera de TIPOS en {_NOMBRE_CSV_PREFIJOS} "
                f"para {prefijo!r}"
            )
        mapa[prefijo] = tipo
    return mapa


@functools.cache
def cargar_excepciones(*, ruta: Path | None = None) -> dict[str, str]:
    """El mapa `nif -> tipo` de la lista curada de `Q`, leído del CSV
    publicado.

    Lanza `ValueError` si un `tipo` no está en `TIPOS`, si un `nif` no
    empieza por `Q`, si el `tipo` es `SIN_CLASIFICAR` (una fila curada que
    diga "no sé" es una fila que nadie curó), si un `nif` aparece dos veces
    o si una fila trae un `nif` vacío. No sale a la red.

    Cacheada con `functools.cache` por `ruta`, igual que `cargar_prefijos`.

    Por qué: la lista curada es la única fuente para el resto de `Q`, así
    que sus mismas garantías -- error temprano, nunca un valor inventado --
    tienen que valer aquí también, y `SIN_CLASIFICAR` prohibido evita una
    fila que finge estar curada sin decir nada."""
    texto = _leer_csv_empaquetado(_NOMBRE_CSV_EXCEPCIONES, ruta)
    mapa: dict[str, str] = {}
    lector = csv.DictReader(texto.splitlines())
    for fila in lector:
        try:
            nif = fila["nif"].strip()
        except (TypeError, ValueError, AttributeError, KeyError) as exc:
            raise ValueError(
                f"fila incompleta en {_NOMBRE_CSV_EXCEPCIONES}: {fila!r}"
            ) from exc
        if not nif:
            raise ValueError(
                f"nif vacío en {_NOMBRE_CSV_EXCEPCIONES}: {fila!r}"
            )
        if not nif.startswith("Q"):
            raise ValueError(
                f"nif {nif!r} no empieza por Q en {_NOMBRE_CSV_EXCEPCIONES}: "
                "las excepciones son sólo de Q"
            )
        if nif in mapa:
            raise ValueError(
                f"nif repetido en {_NOMBRE_CSV_EXCEPCIONES}: {nif!r}"
            )
        tipo = (fila.get("tipo") or "").strip()
        if tipo not in TIPOS:
            raise ValueError(
                f"tipo {tipo!r} fuera de TIPOS en {_NOMBRE_CSV_EXCEPCIONES} "
                f"para {nif!r}"
            )
        if tipo == SIN_CLASIFICAR:
            raise ValueError(
                f"excepción {nif!r} con tipo sin_clasificar en "
                f"{_NOMBRE_CSV_EXCEPCIONES}: una fila curada no puede decir "
                "\"no sé\""
            )
        mapa[nif] = tipo
    return mapa


def organismos_fuera(*, ruta: Path | None = None) -> frozenset[str]:
    """Los `nif` de los organismos que quedan fuera de la lista curada a
    propósito, leídos del CSV publicado (o de `ruta`, para los tests).

    Son los `Q` cuyo nombre no dice qué clase de entidad son: la tubería
    programada los deja fuera de su informe. No sale a la red.

    Por qué: sólo un test leía este fichero; quien deba apartar estos
    organismos necesita un lector, no otra copia del parseo."""
    texto = _leer_csv_empaquetado(_NOMBRE_CSV_FUERA, ruta)
    return frozenset(fila["nif"].strip() for fila in csv.DictReader(texto.splitlines()))


def tipo_de(nif: str | None) -> str:
    """El `tipo_entidad` de `nif`: la excepción curada si existe, si no el
    prefijo, si no `SIN_CLASIFICAR`.

    Total: `None` da el centinela. Nunca `KeyError`. No sale a la red.

    Por qué: `03-entidades.md` exige la misma regla que su mapeo hermano
    (`dominio_politica`) -- que el código nunca reviente sobre un NIF no
    catalogado -- y aplica aquí igual: un `KeyError` sobre los 414 colegios
    sin curar tumbaría la proyección el primer día."""
    if nif is None:
        return SIN_CLASIFICAR
    excepciones = cargar_excepciones()
    if nif in excepciones:
        return excepciones[nif]
    prefijos = cargar_prefijos()
    # `nif[:1]` y no `nif[0]`: la cadena vacía no entra en `entidad` (CHECK de
    # forma), pero "total" significa total, y `""[0]` es un IndexError.
    return prefijos.get(nif[:1], SIN_CLASIFICAR)
