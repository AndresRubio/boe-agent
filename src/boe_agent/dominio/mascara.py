"""El carácter con el que BDNS enmascara a una persona física y los dos
predicados que se derivan de él: la única definición de "qué es una máscara" y
de "posición inicial" frente a "en cualquier posición" en todo el proyecto.

`fuentes/bdns.py`, `parseo/concesiones.py` y `db/concesiones_versionadas.py`
importan de aquí en vez de escribir cada uno su copia, y
`tests/dominio/test_mascara.py` comprueba por identidad de objeto que siguen siendo las
mismas funciones. Las tres copias existieron, y el hueco entre ellas es el
Critical C-1 de la unidad 4: la CHECK del esquema se ensanchó de `'*%'` (sólo
prefijo) a `'%*%'` (cualquier posición) sin que el predicado de Python se
moviera con ella, y dejó pasar como `Concesion` válida --que la base
rechazaba-- un nombre de organización legítimo con un asterisco en medio,
abortando la ventana entera y para siempre. Relato completo:
`db/concesiones_versionadas.py`, cabecera de
`RESTRICCIONES_ESPEJADAS_EN_PYTHON`.

**Lo que este módulo NO decide**: qué significa "persona física" ni qué hacer
con una fila que lleva la máscara (lanzar, cuarentenar, descartar antes de L0).
Sólo dice qué carácter es y en qué posición está; el significado es de quien
pregunta.

**El espejo de `db/concesiones_versionadas.py` sigue siendo un espejo**, no una
llamada al parser: `_revisar_escribible` aplica estos predicados por su cuenta
antes de escribir en vez de fiarse de que el parser ya los aplicó, porque si el
parser se equivocara tiene que poder atraparlo. Compartir la definición cierra
el hueco del Critical; no toca esa última línea de defensa.

Sin dependencias fuera de la librería estándar, como todo `dominio/`: lo importa
`parseo/concesiones.py`, que es un parser puro y no debe arrastrar
`httpx`/`boe_agent.red.cliente` ni `psycopg`
(`tests/parseo/test_concesiones.py::TestPurezaEstructural`).
"""

#: El carácter con el que BDNS enmascara el nombre de una persona física
#: (`"****1234* NOMBRE APELLIDO"`), y el mismo que las cuatro
#: `CHECK ... NOT LIKE '%*%'` de `migraciones/0007_l1_concesiones.sql`
#: rechazan en cualquier posición.
MASCARA = "*"


def es_mascara_inicial(valor: str) -> bool:
    """True si `valor`, recortado de espacios, empieza por `MASCARA`: el patrón
    exacto con el que BDNS oculta el nombre de una persona física.

    Se recorta **antes** de mirar el prefijo. Medido sobre 2.622 registros de
    seis días (ver `fuentes/bdns.py::es_persona_fisica`): BDNS rellena otros
    campos con espacios (`"ES - ESPAÑA "`), y si algún día lo hiciera también
    aquí, un `startswith` pelado convertiría a esa persona en organización.
    """
    return valor.strip().startswith(MASCARA)


def contiene_mascara(valor: str) -> bool:
    """True si `MASCARA` aparece en cualquier posición: el espejo exacto de
    `NOT LIKE '%*%'`.

    Superconjunto de `es_mascara_inicial` --el prefijo es un caso particular--
    pero no al revés, y esa diferencia es justo la que separa "persona física"
    (se aborta, Global Constraint 1) de "fila inescribible" (cuarentena,
    `INVARIANTE_VALOR_FUERA_DE_RANGO`) en `parseo/concesiones.py` y en
    `db/concesiones_versionadas.py::_revisar_escribible`.
    """
    return MASCARA in valor
