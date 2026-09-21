"""El carácter con el que BDNS enmascara a una persona física y los dos
predicados que se derivan de él: la única definición de "qué es una máscara"
y de "posición inicial" frente a "en cualquier posición" en todo el proyecto.

`fuentes/bdns.py`, `parseo/concesiones.py` y `db/concesiones_versionadas.py`
importan de aquí en vez de escribir cada uno su copia.

Invariantes:
- El patrón está atado a la CHECK del esquema (`'%*%'`, cualquier posición,
  `migraciones/0007_l1_concesiones.sql`): si la CHECK cambia, estas dos
  funciones cambian con ella o vuelven a divergir.
- Este módulo no decide qué significa "persona física" ni qué hacer con una
  fila enmascarada (lanzar, cuarentenar, descartar); sólo dice qué carácter
  es y en qué posición está.
- `db/concesiones_versionadas.py::_revisar_escribible` aplica estos
  predicados por su cuenta antes de escribir, sin fiarse de que el parser ya
  lo hizo: es la última línea de defensa, y compartir la definición no la
  sustituye.
- Nunca se desenmascara: no hay función que intente recuperar el valor
  oculto por `MASCARA`.

Spec: `docs/superpowers/specs/arquitectura.md`.
"""

#: El carácter con el que BDNS enmascara el nombre de una persona física
#: (`"****1234* NOMBRE APELLIDO"`), y el mismo que las cuatro
#: `CHECK ... NOT LIKE '%*%'` de `migraciones/0007_l1_concesiones.sql`
#: rechazan en cualquier posición.
MASCARA = "*"


def es_mascara_inicial(valor: str) -> bool:
    """True si `valor`, recortado de espacios, empieza por `MASCARA`: el patrón
    exacto con el que BDNS oculta el nombre de una persona física.

    Por qué: se recorta antes de mirar el prefijo porque BDNS rellena otros
    campos con espacios (`"ES - ESPAÑA "`); un `startswith` pelado
    convertiría a esa persona en organización si lo hiciera también aquí.
    """
    return valor.strip().startswith(MASCARA)


def contiene_mascara(valor: str) -> bool:
    """True si `MASCARA` aparece en cualquier posición: el espejo exacto de
    `NOT LIKE '%*%'`.

    Por qué: superconjunto de `es_mascara_inicial` (el prefijo es un caso
    particular) pero no al revés, y esa diferencia separa "persona física"
    de "fila inescribible" en `parseo/concesiones.py`.
    """
    return MASCARA in valor
