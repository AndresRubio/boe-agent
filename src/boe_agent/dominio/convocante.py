"""La clave normalizada del convocante de BDNS: un triple de niveles.

Capa `dominio/`: función pura, sin dependencias -- ni siquiera de la
librería estándar. No abre nada, no sale a la red y no compara un
convocante con otro.

Invariantes:
- Es total y determinista: el mismo triple da siempre la misma clave.
- Funde sólo grafías de la MISMA cadena (espacios y caja). Nunca acentos,
  puntuación ni orden de palabras: no hay medición que lo justifique.
- Un nivel ausente es `None`, nunca la cadena vacía. Son ausencia, no valor.

Spec: `docs/superpowers/specs/storage/01-model.md`.
"""

#: Separa los tres niveles dentro de la clave que construye la columna
#: generada de `0012`. U+001F (unit separator): no es un valor que un nivel
#: pueda tener, y una CHECK de la tabla lo comprueba en vez de suponerlo.
SEPARADOR = "\x1f"

#: Marca "este nivel no lo publicó la fuente". U+001E (record separator).
#: No es la cadena vacía a propósito: `0007` prohíbe el nivel vacío para que
#: ausencia y valor no se confundan, y aquí se mantiene esa distinción.
AUSENTE = "\x1e"


def _nivel(valor: str | None) -> str | None:
    """Un nivel normalizado, o `None` si la fuente no publicó nada.

    Colapsa los espacios (interiores y de los bordes) y baja la caja con
    `casefold`. Nada más: ni acentos, ni puntuación, ni reordenaciones.

    Por qué: sobre la población medida, cada rung por encima de estos dos
    funde exactamente cero grafías y estropea cadenas que sí están en el
    corpus -- `ALICANTE/ALACANT` partido en dos topónimos reales."""
    if valor is None:
        return None
    normalizado = " ".join(valor.split()).casefold()
    return normalizado or None


def clave_convocante(
    nivel1: str, nivel2: str | None, nivel3: str | None
) -> tuple[str, str | None, str | None]:
    """El triple normalizado que identifica a un convocante. Levanta
    `ValueError` si el primer nivel queda vacío tras normalizar.

    No sale a la red.

    Por qué el primer nivel es un error y los otros dos no: `concesion`
    exige `nivel1` no nulo y no vacío, así que un triple sin él no viene de
    la fuente. Los otros dos sí faltan en la fuente y su ausencia es un
    dato."""
    primero = _nivel(nivel1)
    if primero is None:
        raise ValueError("un convocante sin `nivel1` no es un convocante")
    return primero, _nivel(nivel2), _nivel(nivel3)
