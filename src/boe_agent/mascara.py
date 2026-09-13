"""El carácter con el que BDNS enmascara a una persona física, y los dos
predicados que se derivan de él: la única definición de "qué es una
máscara" y de "posición inicial" frente a "en cualquier posición" en todo
el proyecto.

Antes de esta unidad la misma definición vivía copiada -- no importada --
en tres sitios: `fuentes/bdns.py::es_persona_fisica` (el filtro de
alcance, que mira el PREFIJO), `parseo/concesiones.py` (que además
clasifica un asterisco NO inicial como `valor_fuera_de_rango`) y
`db/l1.py::_revisar_escribible` (el espejo en Python de las cuatro
`CHECK ... NOT LIKE '%*%'` de `migraciones/0007_l1_concesiones.sql`).
Coincidían porque nadie los había tocado a la vez, no porque nada los
atara -- y esta unidad tiene registrado el Critical que nace exactamente
de esa forma: la CHECK del esquema se ensanchó de `'*%'` (sólo el
prefijo) a `'%*%'` (cualquier posición) sin que el predicado que la
alimentaba se moviera con ella, y el hueco entre los dos dejó pasar como
`Concesion` válida -- que la base rechazaba -- un nombre de organización
legítimo con un asterisco en medio, abortando la ventana entera y para
siempre. Ver `db/l1.py`, cabecera de `RESTRICCIONES_ESPEJADAS_EN_PYTHON`,
para el relato completo de esa revisión (C-1).

Este módulo no repara ese incidente -- ya está reparado, por partida
triple -- sino que evita que pueda volver a abrirse en silencio:
`fuentes/bdns.py`, `parseo/concesiones.py` y `db/l1.py` importan
`MASCARA`/`es_mascara_inicial`/`contiene_mascara` de aquí en vez de
escribir cada uno su propia copia, así que sólo hay un sitio donde la
definición puede desviarse -- y `tests/test_mascara.py` comprueba que las
tres importaciones son de verdad las mismas funciones, no una copia que
hoy da el mismo resultado por casualidad.

**Lo que este módulo NO decide**: qué significa "persona física" ni qué
hacer con una fila que lleva la máscara -- eso lo sigue decidiendo cada
llamante (lanzar, poner en cuarentena, descartar antes de L0). Este
módulo sólo dice qué carácter es la máscara y en qué posición está; el
significado de esa posición es de quien pregunta.

**El espejo de `db/l1.py` sigue siendo un espejo, no una llamada al
parser.** Que las tres capas importen la misma definición del carácter y
de sus dos predicados no borra la duplicación deliberada de la
*comprobación*: `db/l1.py::_revisar_escribible` sigue aplicando estos
predicados por su cuenta, antes de escribir, en vez de confiar en que
`parseo/concesiones.py` ya los aplicó -- porque si el parser se
equivocara, el espejo tiene que poder atraparlo igual. Compartir la
definición cierra el hueco que abrió el Critical; no toca esa última
línea de defensa.

Sin dependencias fuera de la librería estándar, por el mismo motivo que
`boe_agent.canonico`: lo necesita `parseo/concesiones.py`, que es un
parser puro y no debe arrastrar `httpx`/`boe_agent.http` ni `psycopg`
(`tests/test_parseo_concesiones.py::TestPurezaEstructural`)."""

#: El carácter con el que BDNS enmascara el nombre de una persona física
#: (`"****1234* NOMBRE APELLIDO"`), y el mismo que las cuatro
#: `CHECK ... NOT LIKE '%*%'` de `migraciones/0007_l1_concesiones.sql`
#: rechazan en cualquier posición.
MASCARA = "*"


def es_mascara_inicial(valor: str) -> bool:
    """True si `valor`, recortado de espacios, empieza por `MASCARA`: el
    patrón exacto con el que BDNS oculta el nombre de una persona física.

    Se recorta antes de mirar el prefijo -- medido sobre 2.622 registros
    de seis días (ver `fuentes/bdns.py::es_persona_fisica`): BDNS rellena
    otros campos con espacios (`"ES - ESPAÑA "`, el `instrumento` de la
    fixture de pruebas), y si algún día lo hiciera también aquí, un
    `startswith` pelado convertiría a esa persona en organización."""
    return valor.strip().startswith(MASCARA)


def contiene_mascara(valor: str) -> bool:
    """True si `MASCARA` aparece en cualquier posición de `valor`: el
    espejo exacto de `NOT LIKE '%*%'`.

    Toda cadena para la que `es_mascara_inicial` es verdad también cumple
    ésta -- el prefijo es un caso particular de "en cualquier posición" --
    pero no al revés: un asterisco a mitad de un nombre de organización
    cumple ésta y no `es_mascara_inicial`, y esa diferencia es exactamente
    la que separa "persona física" (se aborta, Global Constraint 1) de
    "fila inescribible" (cuarentena, `INVARIANTE_VALOR_FUERA_DE_RANGO`) en
    `parseo/concesiones.py` y en `db/l1.py::_revisar_escribible`."""
    return MASCARA in valor
