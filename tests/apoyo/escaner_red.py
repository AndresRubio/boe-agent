"""La única definición de "qué nombre importado cuenta como red", en un
solo sitio.

## Por qué existía por triplicado -- en realidad, por cuadruplicado

`tests/comandos/test_proyeccion.py` (unidad 4) escribió la primera versión: prohibía
`http`/`httpx` mirando sólo el **último segmento** del nombre importado.
Bastaba para las formas que esa tarea probó, pero dejaba pasar tres formas
reales -- `import socket`, `from socket import socket as _sock` e `import
http.client` (su último segmento es `client`, no `http`) -- porque ninguna
de las tres termina en `http` ni en `httpx`. Es la instancia #21 de
`PROGRESS.md` §13: *"la escena de 'no hay llamadas de red' fue esquivada por
un import con alias"*.

La misma unidad 4 encontró el hueco en su propia revisión de aceptación y lo
arregló -- pero **pegando una segunda copia** en `tests/bdd/test_proyeccion.py`
en vez de corregir la primera: mirar el primer **o** último segmento, y
añadir `socket` a la lista de nombres prohibidos. Esa copia lo dice de su
propio puño: *"Copia deliberada de
`tests/comandos/test_proyeccion.py::_nombres_de_red_importados` (misma lógica, mismo
motivo para no importarla)... Hoy las dos copias divergen"*. A partir de ahí
el árbol sostenía dos definiciones de la misma regla, una de ellas con un
agujero conocido y nunca cerrado en el sitio donde se abrió.

La unidad 5 no lo heredó mejor: `tests/db/test_entidades.py` y
`tests/bdd/test_entidades.py` pegaron cada una su propia copia de la versión
*fuerte* (primer-o-último segmento, con `socket`) -- la primera midiendo en
producción que la regla débil dejaba pasar las tres formas pegadas en
`boe_agent/db/entidades.py` con `65 passed`, la segunda razonando lo mismo
sobre sí misma. Las dos citan el motivo del proyecto para no compartir
ficheros de test entre sí (`tests/bdd/test_entidades.py`, docstring del
módulo: *"son ficheros de test, no una librería compartida"*) -- válido para
andamiaje de fixtures que cada tanda puede permitirse reinventar, y que aquí
se aplicó a una regla que **no** puede permitirse dos copias: es exactamente
la clase de invariante que ya protagonizó un Critical en este proyecto
cuando vivía repetida (`boe_agent.dominio.mascara`, sobre el carácter de máscara).

Resultado, medido al empezar esta tarea de limpieza: **cuatro** definiciones
de la misma función en el árbol -- `tests/comandos/test_proyeccion.py` (la débil,
nunca corregida en su sitio), `tests/bdd/test_proyeccion.py`,
`tests/db/test_entidades.py` y `tests/bdd/test_entidades.py` (las tres fuertes,
idénticas entre sí letra por letra). La instancia #21 seguía abierta en el
único fichero que un lector de `PROGRESS.md` §13 iría a mirar, aunque el
comportamiento llevara dos unidades arreglado al lado.

## Qué hace este módulo

Consolida las cuatro en una: la regla **fuerte** (primer o último segmento,
con `socket`), porque es la única que cierra la instancia #21. Cada uno de
los cuatro ficheros de arriba importa `nombres_de_red_importados` de aquí en
vez de escribir su propia copia -- así que sólo hay un sitio donde la regla
puede volver a desviarse, y `tests/apoyo/test_escaner_red.py` comprueba que las
cuatro importaciones son de verdad la misma función (identidad de objeto),
no una copia que hoy calcula lo mismo.

Es la misma excepción que `tests/apoyo/migracion_texto.py` ya es a la regla de "un
fichero de test no es una librería compartida": esa regla protege el
andamiaje de cada tanda (fixtures, cargadores, formas de línea) para que un
cambio pensado para una tanda no rompa otra por accidente. No protege -- y
nunca protegió -- una propiedad de aceptación que varias tandas afirman por
separado sobre el mismo hecho: eso es precisamente lo que
`boe_agent.dominio.mascara` y `tests/apoyo/migracion_texto.py` existen para dejar de
duplicar.

## 2026-09-16: la regla dejó de depender de cómo se llame el módulo

`red/http.py` pasó a `red/cliente.py`, y eso destapó que la regla **fuerte**
tenía una debilidad que nadie había visto porque nunca se había puesto a
prueba: cazaba al cliente del proyecto por la palabra `http`, que estaba en
`SEGMENTOS_DE_RED` por `http.client` de la librería estándar. Las dos cosas
compartían una entrada. Era gratis mientras el fichero se llamó así.

Medido antes de tocar nada, aplicando la regla anterior a los nombres nuevos:

    import boe_agent.red.cliente                    -> []
    from boe_agent.red.cliente import Cliente       -> []
    from boe_agent.red import cliente               -> []
    from boe_agent.red.cliente import Cliente as _c -> []

**Las cuatro formas, ciegas, y la tanda entera en verde.** Una guarda que
depende de cómo se llame hoy el fichero que vigila deja de vigilarlo el día
que alguien lo renombra por buenas razones -- y no se pone roja al hacerlo,
que es lo que la separa de un test que falla.

La regla mira ahora el **paquete** (`PAQUETE_DE_RED`), que es la propiedad
que de verdad se quiere vigilar: `red/` es la única capa que puede abrir un
socket (`docs/superpowers/specs/arquitectura.md`), se llame su módulo
`cliente`, `http` o como se llame mañana.
`TestLaGuardaNoDependeDeComoSeLlameElModulo` parametriza justamente el
nombre del módulo, así que si alguien vuelve a atar la regla a una palabra
concreta, tres de sus cuatro casos se ponen rojos -- y el cuarto, `http`, no,
porque es el que la versión atada al nombre acertaba por casualidad.

Sin dependencias fuera de la librería estándar (`ast`), por el mismo motivo
que los dos módulos citados arriba: cualquier fichero de test tiene que
poder importar esto sin arrastrar pytest-bdd, psycopg ni las fixtures de
ningún otro fichero.
"""

from __future__ import annotations

import ast

#: Los nombres de **librería** que valen por "esto puede hablar con la red":
#: `httpx` (el cliente de terceros), `http` (la estándar: `http.client`) y
#: `socket` (el transporte que hay debajo de los dos). Ver el docstring del
#: módulo para la historia de por qué la primera versión de esta constante
#: sólo tenía `{"http", "httpx"}` y por qué eso dejaba pasar la instancia
#: #21 de `PROGRESS.md` §13.
#:
#: **Ya no contiene el cliente del proyecto.** Hasta 2026-09-16 el módulo se
#: llamaba `boe_agent.red.http` y `"http"` lo cazaba de paso, gratis. Era una
#: economía frágil: renombrarlo a `cliente` dejaba la guarda pasando sin
#: mirar, porque ni el primer ni el último segmento de
#: `boe_agent.red.cliente` es una palabra de red. Una guarda que depende de
#: cómo se llame hoy el fichero que vigila deja de vigilarlo el día que
#: alguien lo renombra por buenas razones -- y no se pone roja al hacerlo.
SEGMENTOS_DE_RED = frozenset({"http", "httpx", "socket"})

#: El paquete de red del proyecto. La regla mira **el paquete, no el nombre
#: del módulo**: cualquier cosa que cuelgue de aquí abre sockets, se llame
#: `cliente`, `http` o como se llame mañana. Es la única capa que puede
#: abrirlos (`docs/superpowers/specs/arquitectura.md`), así que el paquete
#: es la propiedad que se quiere vigilar y el nombre del módulo nunca lo
#: fue.
PAQUETE_DE_RED = "boe_agent.red"

#: El último segmento de `PAQUETE_DE_RED`, para los imports **relativos**:
#: `from ..red import cliente` deja `nodo.module` en `"red"`, sin el paquete
#: que resuelven los puntos, así que la comparación por prefijo no lo ve.
SEGMENTO_DEL_PAQUETE_DE_RED = PAQUETE_DE_RED.rsplit(".", 1)[-1]


def nombres_de_red_importados(codigo_fuente: str) -> list[str]:
    """Los nombres importados en `codigo_fuente` cuyo **primer o último**
    segmento es uno de `SEGMENTOS_DE_RED`, en cualquier forma sintáctica:
    `import x`, `import a.b`, `from a import b`, relativo (`from .b import
    c`, `from . import b`) o con alias (`from socket import socket as
    _sock`).

    Mirar los segmentos de los EXTREMOS acierta en las nueve formas
    comprobadas en `tests/apoyo/test_escaner_red.py` sin tener que resolver los
    imports relativos contra el paquete del fichero: el último segmento
    caza `boe_agent.red.cliente`, y `from boe_agent.red import cliente` se caza por
    el `alias.name`, que es a la vez su primer y su último segmento; el
    primero caza `http.client` y `socket.socket`. Comparar el nombre completo
    contra un conjunto de nombres literales -- la primerísima versión de esta
    regla, en la unidad 4 -- deja pasar `from boe_agent.red import cliente`
    (`nodo.module` vale `"boe_agent.red"`, el paquete, no el módulo importado;
    valía `"boe_agent"` cuando `http` colgaba de la raíz, y la forma sigue
    colándose igual) y cualquier import relativo (`nodo.module` nunca incluye
    el paquete que resuelven los puntos). Mirar sólo el ÚLTIMO segmento -- la versión que quedó
    escrita en `tests/comandos/test_proyeccion.py` y nunca se corrigió en su sitio,
    instancia #21 de `PROGRESS.md` §13 -- acierta en esas formas pero deja
    pasar `import socket`, `from socket import socket as _sock` e `import
    http.client` (su último segmento es `client`, no `http`).

    Se miran `alias.name` y **no** `alias.asname`: un import con alias
    (`from socket import socket as _sock`) tiene que colarse por el nombre
    ORIGINAL, no por el nombre local que el alias le da -- si se mirase
    `asname`, ese mismo import pasaría por delante de cualquier guarda que
    parcheara un atributo de módulo (`monkeypatch.setattr(socket, "socket",
    ...)` no toca `_sock`, que ya apunta a la clase real), que es
    exactamente cómo se coló la instancia #21 la primera vez."""
    arbol = ast.parse(codigo_fuente)
    candidatos: set[str] = set()
    for nodo in ast.walk(arbol):
        if isinstance(nodo, ast.Import):
            candidatos.update(alias.name for alias in nodo.names)
        elif isinstance(nodo, ast.ImportFrom):
            if nodo.module:
                candidatos.add(nodo.module)
            # Los `names` de un `ImportFrom` son siempre identificadores
            # simples (nunca llevan un punto), así que aquí cada uno ES ya
            # su propio "primer y último segmento" -- por eso basta con
            # añadirlos tal cual, sin partir nada.
            candidatos.update(alias.name for alias in nodo.names)

    def _es_de_red(nombre: str) -> bool:
        segmentos = nombre.split(".")
        # 1. Librerías: por el primer o el último segmento.
        if SEGMENTOS_DE_RED & {segmentos[0], segmentos[-1]}:
            return True
        # 2. El cliente del proyecto: por su PAQUETE, no por su nombre.
        if nombre == PAQUETE_DE_RED or nombre.startswith(f"{PAQUETE_DE_RED}."):
            return True
        # 3. La forma relativa (`from ..red import cliente`), que deja
        #    `nodo.module` en `"red"` y no llega al prefijo de 2.
        return segmentos[-1] == SEGMENTO_DEL_PAQUETE_DE_RED

    return sorted(nombre for nombre in candidatos if _es_de_red(nombre))
