"""La única definición de NIF español del proyecto.

Capa `dominio/`: sólo librería estándar. Reconoce formas (`DNI`/`NIE`/`CIF` y
los `K`/`L`/`M` de persona física), extrae el prefijo de `beneficiario` y
deriva `forma_juridica`/`es_ute`. No decide nada más: ni excepción, ni
cuarentena, ni base de datos, ni qué hacer con una persona física, ni
`tipo_entidad`.

Invariantes:
- Es la única copia en Python de esta lógica: una segunda copia diverge.
- `LETRAS_DE_PERSONA_JURIDICA` tiene gemela en SQL (columna generada); tocar
  una obliga a tocar la otra en el mismo commit.
- No se valida el dígito ni la letra de control.
- Lo que la fuente enmascaró no se desenmascara nunca: aquí sólo se reconocen
  formas, no se reconstruye ninguna.

Spec: `docs/superpowers/specs/postproceso/01-derivadas.md`.
"""

from __future__ import annotations

import re

#: Las tres formas que `beneficiario` puede traer como prefijo, espejo en
#: Python de la CHECK. No se valida el dígito de control. Ancla `\Z` y nunca
#: `$`: en Python `$` empareja también antes de un salto de línea final y el
#: `$` POSIX de PostgreSQL no -- con `$`, `'Q2866001G\n'` pasaría aquí y la
#: CHECK lo rechazaría.
DNI = re.compile(r"^[0-9]{8}[A-Z]\Z")
NIE = re.compile(r"^[XYZ][0-9]{7}[A-Z]\Z")
CIF = re.compile(r"^[A-HJ-NP-SUVW][0-9]{7}[0-9A-J]\Z")

#: Los tres prefijos que el RGAT (RD 1065/2007, arts. 19.2 y 20.2) reserva a
#: personas físicas: `K` menores de 14 años, `L` residentes en el extranjero,
#: `M` extranjeros sin NIE. Cuerpo de siete **alfanuméricos**, no sólo dígitos
#: como `NIE`, por eso tienen clase propia. `extraer_nif` no los usa: sólo
#: alimentan `tiene_forma_de_persona_fisica`.
K = re.compile(r"^K[0-9A-Z]{7}[A-Z]\Z")
L = re.compile(r"^L[0-9A-Z]{7}[A-Z]\Z")
M = re.compile(r"^M[0-9A-Z]{7}[A-Z]\Z")

#: Las diecisiete letras que la Orden EHA/451/2008 (arts. 2-5) asigna a
#: personas jurídicas y entidades sin personalidad; `K`, `L` y `M` no están,
#: son del RGAT. Única copia en Python: la gemela es la columna generada de la
#: migración, y tocar una obliga a tocar la otra en el mismo commit.
LETRAS_DE_PERSONA_JURIDICA = frozenset("ABCDEFGHJNPQRSUVW")


def extraer_nif(beneficiario: str) -> str | None:
    """El primer token de `beneficiario`, en mayúsculas, si empareja `DNI`,
    `NIE` o `CIF`; `None` si no. Una cadena vacía o de sólo espacios da `None`,
    no `IndexError`. No valida el dígito de control. No sale a la red.

    Por qué: "ningún token que mirar" y "un token que no empareja" son
    igualmente ausencia de NIF reconocible, así que se dicen con el mismo
    valor. Un NIF que no empareja da `None` y cae al cubo de no atribuidos,
    que es un entregable con denominador, no un silencio.
    """
    if not beneficiario.strip():
        return None
    primer_token = beneficiario.split()[0].upper()
    if DNI.match(primer_token) or NIE.match(primer_token) or CIF.match(primer_token):
        return primer_token
    return None


def _normalizado_no_vacio(nif: str) -> str:
    """`nif.strip().upper()`; lanza `ValueError` si queda vacío. Precondición
    común de `forma_juridica` y `tiene_forma_de_persona_fisica`.

    Por qué: las dos documentan su contrato como "un NIF ya extraído" sin
    comprobarlo, y el riesgo real es un llamante que pase el prefijo crudo de
    `beneficiario`: `"u40262008"` no se vería como UTE. Un NIF extraído nunca
    es `""`, y un predicado que vigila algo no puede contestar `False`.
    """
    nif = nif.strip().upper()
    if not nif:
        raise ValueError("nif no puede ser una cadena vacía o de sólo espacios")
    return nif


def forma_juridica(nif: str) -> str | None:
    """La letra inicial de `nif` cuando es una de `LETRAS_DE_PERSONA_JURIDICA`,
    y `None` en cualquier otro caso. Objetiva, sin interpretación: la letra
    publicada o nada -- el mapeo a tipo de entidad queda fuera. Normaliza y
    exige no vacío (`ValueError`). No sale a la red.

    Por qué: `None` es exactamente el NULL de la columna generada gemela. La
    población que hay que contar y publicar es `nif IS NOT NULL AND
    forma_juridica IS NULL`; devolver `nif[0]` sin condición la dejaría vacía
    por construcción y presentaría una `K` como forma jurídica.
    """
    nif = _normalizado_no_vacio(nif)
    inicial = nif[0]
    return inicial if inicial in LETRAS_DE_PERSONA_JURIDICA else None


def es_ute(nif: str) -> bool:
    """`True` si `forma_juridica(nif)` es `"U"`, el prefijo de las Uniones
    Temporales de Empresas. Normaliza y exige no vacío (`ValueError`). No sale
    a la red.

    Por qué: coincide con la columna generada gemela (`left(nif, 1) = 'U'`)
    sobre todo NIF no nulo. Una UTE recibe subvenciones y no se descompone
    nunca. Para una persona física da `False` y no NULL: NULL se reserva para
    "no hay dato", y no ser una UTE es conocimiento.

    Spec: `docs/superpowers/specs/storage/03-entidades.md`.
    """
    return forma_juridica(nif) == "U"


def tiene_forma_de_persona_fisica(nif: str) -> bool:
    """`True` si `nif` tiene forma de persona física: DNI, NIE o uno de los
    tres prefijos del RGAT (`K`, `L`, `M`). Normaliza y exige no vacío
    (`ValueError`). No sale a la red. Sólo el predicado: qué hacer con un
    `True` es de quien llama.

    Por qué: `K`/`L`/`M` cuentan porque la clase de caracteres de `CIF`
    (`[A-HJ-NP-SUVW]`, que incluye el tramo `J-N`) los acepta de buena fe como
    CIF; sin ellos este predicado respondía `False` sobre una persona física
    real que `extraer_nif` sí había extraído.
    """
    nif = _normalizado_no_vacio(nif)
    return bool(DNI.match(nif) or NIE.match(nif) or K.match(nif) or L.match(nif) or M.match(nif))
