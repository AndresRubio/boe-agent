"""Tests de `tests.apoyo.escaner_red`: la única definición de "qué nombre
importado cuenta como red" del proyecto.

Mismo modelo que `tests/dominio/test_mascara.py`, y las mismas tres tandas, ninguna
de ellas de sobra:

- `TestFormasDetectadas`/`TestFormasPermitidas`: tabla de verdad sobre
  fragmentos de código sueltos -- offline, sin fixture ni base de datos.
  La primera cubre las nueve formas prohibidas de las que da cuenta la
  instancia #21 de `PROGRESS.md` §13 (`import socket`, `from socket
  import socket as _sock`, `import http.client`, entre otras); la segunda
  es el control positivo -- formas que se parecen y no lo son -- sin el
  cual "primer o último segmento" podría degradar en silencio a una
  comprobación por subcadena.
- `TestNingunaOtraDefinicionSobreviveEnElArbol`: la pieza que
  `TestElPatronDeLaMigracionNoSeMueveSinElCodigo` es en `test_mascara.py`
  para la máscara, adaptada -- aquí no hay ninguna migración SQL con la
  que contrastar la constante, así que el "texto contra el que se
  contrasta" es el árbol de test entero: un barrido por `def
  nombres_de_red_importados` y por `SEGMENTOS_DE_RED = frozenset` fuera de
  `tests/apoyo/escaner_red.py` tiene que salir vacío. Es la red que hace
  imposible que este trabajo de consolidación se deshaga solo: antes de
  esta tarea esa misma búsqueda encontraba **cuatro** definiciones, no
  una, y ninguna prueba de comportamiento lo habría visto -- las cuatro
  calculaban lo mismo salvo por el defecto de la más vieja.
- `TestLosImportadoresComparten`: los cuatro ficheros que necesitan la
  regla -- `tests/comandos/test_proyeccion.py`, `tests/bdd/test_proyeccion.py`,
  `tests/db/test_entidades.py`, `tests/bdd/test_entidades.py` -- tienen que
  importar, literalmente, la misma función y la misma constante. Se
  compara identidad de objeto (`is`), no comportamiento: dos funciones
  que hoy calculan lo mismo pueden divergir mañana sin que ningún test de
  comportamiento lo vea venir hasta que alguien construya el valor exacto
  donde difieren -- que es exactamente cómo la regla débil de
  `tests/comandos/test_proyeccion.py` y la fuerte de los otros tres convivieron sin
  que la suite lo notara durante dos unidades.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from tests.apoyo.escaner_red import (
    PAQUETE_DE_RED,
    SEGMENTOS_DE_RED,
    nombres_de_red_importados,
)
from tests.apoyo.migracion_texto import RAIZ

#: Las diez formas que tienen que detectarse -- las cinco de la primera
#: versión de la regla (unidad 4, revisión C-2), las tres de la instancia
#: #21 (`import socket`, el alias, `import http.client`), el alias sobre
#: `Cliente` que la tarea 6 añadió, y la relativa al paquete de red que el
#: renombrado de 2026-09-16 hizo necesaria.
FORMAS_PROHIBIDAS = [
    "import httpx",
    "import boe_agent.red.cliente",
    "from boe_agent.red import cliente",
    "from boe_agent.red.cliente import Cliente",
    "from .http import Cliente",
    "from boe_agent.red.cliente import Cliente as _c",
    "from ..red import cliente",
    "import socket",
    "from socket import socket as _sock",
    "import http.client",
]


class TestFormasDetectadas:
    """Tabla de verdad: cada una de las nueve formas prohibidas tiene que
    devolver una lista no vacía, cada una capaz de fallar por su cuenta."""

    @pytest.mark.parametrize("fragmento", FORMAS_PROHIBIDAS)
    def test_cada_forma_prohibida_se_detecta(self, fragmento):
        assert nombres_de_red_importados(fragmento) != []

    def test_las_tres_formas_de_la_instancia_21_se_detectan_juntas(self):
        """La instancia #21 de `PROGRESS.md` §13, en un solo fragmento:
        con la regla que `tests/comandos/test_proyeccion.py` sostuvo sin corregir
        durante dos unidades (último segmento, sin `socket`), ninguna de
        las tres se veía. Aquí se comprueban las tres a la vez, no sólo
        una a una, porque la instancia real (`boe_agent/db/entidades.py`
        pegado con las tres formas, medido en la revisión de la tarea 6)
        las mezclaba en el mismo módulo."""
        codigo = "import socket\nfrom socket import socket as _sock\nimport http.client\n"
        colados = nombres_de_red_importados(codigo)
        # "socket" aparece dos veces en el fuente (el `import` normal y el
        # `module` del `ImportFrom`, ambos con el mismo `alias.name`), pero
        # los candidatos se acumulan en un `set` antes de filtrar: un
        # nombre repetido no duplica la entrada en el resultado.
        assert colados == ["http.client", "socket"]


class TestFormasPermitidas:
    """Control positivo: código legítimo, parecido a una forma prohibida
    en la superficie, que NO tiene que detectarse. Sin esto, una mutación
    que cambiase "primer o último segmento" por "subcadena en cualquier
    posición" seguiría pasando todo `TestFormasDetectadas` -- las nueve
    formas prohibidas también contienen la subcadena -- y sólo se vería
    aquí."""

    @pytest.mark.parametrize(
        "fragmento",
        [
            "import re",
            "import psycopg",
            "from pathlib import Path",
            "from boe_agent.db import paginas_redactadas, concesiones_versionadas",
            "from decimal import Decimal",
        ],
    )
    def test_un_import_normal_del_proyecto_no_se_marca(self, fragmento):
        assert nombres_de_red_importados(fragmento) == []

    @pytest.mark.parametrize(
        "fragmento",
        [
            "import mi_httpx_interno",
            "from paquete import httpxutil",
            "import socketio",
            "from acme.sockets import Fabrica",
        ],
    )
    def test_un_segmento_que_solo_contiene_la_subcadena_no_se_marca(self, fragmento):
        """`httpxutil`, `socketio`, `mi_httpx_interno`... ningún segmento
        de estos nombres es EXACTAMENTE `http`, `httpx` o `socket` -- lo es
        una subcadena. `nombre.split(".")` seguido de una intersección de
        conjuntos exige igualdad exacta; una implementación que comparase
        con `in` (subcadena) marcaría las cuatro, y es precisamente la
        clase de regresión que no se ve mirando sólo las formas
        prohibidas: todas las de `TestFormasDetectadas` seguirían
        detectándose igual con esa mutación."""
        assert nombres_de_red_importados(fragmento) == []

    def test_los_modulos_de_produccion_que_no_deben_hablar_con_la_red_pasan_limpios(self):
        """El control positivo real y no fabricado: los dos módulos que
        esta regla existe para vigilar -- `boe_agent.comandos.proyeccion` y
        `boe_agent.db.entidades` -- pasan hoy, con la regla fuerte, tal y
        como pasaban antes con cada una de las cuatro copias."""
        from boe_agent.comandos import proyeccion
        from boe_agent.db import entidades

        for modulo in (proyeccion, entidades):
            codigo = Path(modulo.__file__).read_text(encoding="utf-8")
            assert nombres_de_red_importados(codigo) == [], (
                f"{modulo.__name__} importa un nombre de red: la regla "
                f"fuerte tiene que seguir viendo estos dos módulos limpios, "
                f"o el control positivo ha dejado de significar algo"
            )


#: Los cuatro ficheros que, antes de esta tarea, sostenían su propia copia
#: de la regla -- la débil incluida. Se declaran por nombre de módulo y no
#: por ruta porque lo que se compara más abajo es el objeto que cada uno
#: tiene ligado en su propio espacio de nombres tras el `import`.
_MODULOS_IMPORTADORES = (
    "tests.comandos.test_proyeccion",
    "tests.bdd.test_proyeccion",
    "tests.db.test_entidades",
    "tests.bdd.test_entidades",
)


class TestLosImportadoresComparten:
    """Identidad de objeto, no comportamiento -- la pieza que un test de
    comportamiento no puede dar. Ver el docstring del módulo."""

    @pytest.mark.parametrize("nombre_modulo", _MODULOS_IMPORTADORES)
    def test_importa_la_misma_funcion(self, nombre_modulo):
        import importlib

        modulo = importlib.import_module(nombre_modulo)
        assert modulo.nombres_de_red_importados is nombres_de_red_importados


class TestNingunaOtraDefinicionSobreviveEnElArbol:
    """La red de completitud: ninguna migración SQL define esta regla, así
    que no hay un `.sql` contra el que contrastar la constante como hace
    `test_mascara.py`. Lo que sí puede desviarse -- y ya lo hizo, cuatro
    veces -- es que alguien vuelva a escribir la función o la constante en
    vez de importarla. Este barrido lee cada `.py` de `tests/` como TEXTO
    (nunca por comportamiento: un test de comportamiento no distingue "hay
    una sola definición" de "hay cuatro que hoy calculan lo mismo") y
    exige que ninguna, fuera de `tests/apoyo/escaner_red.py`, declare la función
    o la constante."""

    _DEF_FUNCION = re.compile(r"^def _?nombres_de_red_importados\b", re.MULTILINE)
    _DEF_CONSTANTE = re.compile(r"^_?SEGMENTOS_DE_RED\s*=\s*frozenset", re.MULTILINE)

    def test_ningun_otro_fichero_de_test_redefine_la_funcion_o_la_constante(self):
        sospechosos = []
        for ruta in sorted(RAIZ.glob("tests/**/*.py")):
            if ruta == RAIZ / "tests" / "apoyo" / "escaner_red.py":
                continue
            texto = ruta.read_text(encoding="utf-8")
            if self._DEF_FUNCION.search(texto) or self._DEF_CONSTANTE.search(texto):
                sospechosos.append(str(ruta.relative_to(RAIZ)))
        assert sospechosos == [], (
            f"{sospechosos} vuelve(n) a definir la función o la constante del "
            f"escáner de red en vez de importarla de tests/apoyo/escaner_red.py: "
            f"exactamente la forma en que este árbol llegó a sostener cuatro "
            f"copias de la misma regla, una de ellas sin el arreglo de las "
            f"otras tres (instancia #21, PROGRESS.md §13)"
        )

    def test_el_barrido_ve_una_definicion_fabricada(self):
        """Canario del barrido de arriba: si el patrón dejara de acertar,
        el test anterior pasaría vacío para siempre y no por ausencia real
        de copias. Se ejercita la forma sin tocar ningún fichero real."""
        texto_con_funcion = "otra_cosa = 1\n\n\ndef nombres_de_red_importados(x):\n    pass\n"
        texto_con_constante = 'SEGMENTOS_DE_RED = frozenset({"http"})\n'
        texto_limpio = "import re\n\n\ndef otra_funcion():\n    pass\n"
        assert self._DEF_FUNCION.search(texto_con_funcion)
        assert self._DEF_CONSTANTE.search(texto_con_constante)
        assert not self._DEF_FUNCION.search(texto_limpio)
        assert not self._DEF_CONSTANTE.search(texto_limpio)

    def test_el_barrido_real_encuentra_solo_el_fichero_canonico(self):
        """El reverso positivo del primer test: la definición sí tiene que
        aparecer, exactamente una vez, en `tests/apoyo/escaner_red.py`. Si
        `escaner_red.py` se excluyera por error del barrido de arriba (o
        se moviera de sitio sin actualizar la exclusión), este test es el
        que lo diría -- el primero pasaría vacío por la razón equivocada."""
        encontrados = []
        for ruta in sorted(RAIZ.glob("tests/**/*.py")):
            texto = ruta.read_text(encoding="utf-8")
            if self._DEF_FUNCION.search(texto) or self._DEF_CONSTANTE.search(texto):
                encontrados.append(str(ruta.relative_to(RAIZ)))
        assert encontrados == ["tests/apoyo/escaner_red.py"]


class TestConstanteCompartida:
    """Ninguno de los cuatro importadores necesita `SEGMENTOS_DE_RED` por
    su cuenta -- todos llaman a `nombres_de_red_importados`, que ya la usa
    por dentro --, así que no hay una identidad de la constante que
    comprobar en ellos. Lo que se afirma aquí es sólo la forma de la
    constante en su único sitio."""

    def test_la_constante_es_el_conjunto_esperado(self):
        assert SEGMENTOS_DE_RED == {"http", "httpx", "socket"}

    def test_la_constante_ya_no_nombra_al_cliente_del_proyecto(self):
        """`"http"` está ahí por `http.client` de la estándar, no por
        nosotros. Hasta 2026-09-16 valía para las dos cosas porque el
        módulo se llamaba `boe_agent.red.http`; era gratis y era frágil."""
        assert "cliente" not in SEGMENTOS_DE_RED


class TestLaGuardaNoDependeDeComoSeLlameElModulo:
    """El cambio de 2026-09-16, y el test que impide deshacerlo sin querer.

    Mientras el cliente se llamó `boe_agent.red.http`, `"http"` lo cazaba de
    paso. Renombrarlo a `cliente` dejó la regla anterior **ciega a las
    cuatro formas**, sin ponerse roja: medido antes de cambiarla, las cuatro
    devolvían `[]`. Una guarda que depende de cómo se llame hoy el fichero
    que vigila deja de vigilarlo el día que alguien lo renombra por buenas
    razones.

    La regla mira ahora el **paquete**, que es la propiedad que de verdad se
    quiere vigilar: `red/` es la única capa que puede abrir un socket
    (`arquitectura.md`), se llame su módulo como se llame."""

    @pytest.mark.parametrize(
        "modulo", ["cliente", "http", "transporte", "loquesea_de_manana"]
    )
    def test_cualquier_modulo_del_paquete_de_red_se_caza(self, modulo):
        # El nombre del módulo es deliberadamente una variable: si alguien
        # vuelve a atar la regla a una palabra concreta, tres de estos
        # cuatro casos se ponen rojos.
        assert nombres_de_red_importados(f"import {PAQUETE_DE_RED}.{modulo}")
        assert nombres_de_red_importados(
            f"from {PAQUETE_DE_RED}.{modulo} import Cliente"
        )
        assert nombres_de_red_importados(f"from {PAQUETE_DE_RED} import {modulo}")

    def test_un_paquete_que_solo_empieza_igual_no_se_caza(self):
        """`boe_agent.redaccion` empieza por `boe_agent.red` como cadena, y
        no se caza: la comparación lleva el punto (`boe_agent.red.`), así
        que corta en la frontera de segmento aunque esté escrita como un
        prefijo de texto.

        **Con control positivo.** Un `== []` a secas lo cumple también una
        función rota que no cace nada, así que el caso negativo va con un
        nombre hermano que SÍ tiene que cazarse: si el escáner se quedara
        mudo, la segunda afirmación lo delata. Es la disciplina que las
        sondas del D6-9 llevan escrita (`PROGRESS.md` §14b): una casilla
        vacía sin control positivo no prueba nada."""
        assert nombres_de_red_importados("import boe_agent.redaccion") == []
        # Control positivo: mismo prefijo, pero dentro del paquete.
        assert nombres_de_red_importados("import boe_agent.red.accion") != []

    def test_cualquier_ultimo_segmento_red_se_caza_aunque_no_sea_el_paquete(self):
        """El peldaño 3 mira el último segmento, así que `from foo import
        red` se caza aunque `foo.red` no sea nuestro paquete.

        Es un falso positivo, y es el lado seguro: un falso positivo pone
        roja una guarda y alguien lo mira; un falso negativo deja pasar un
        socket sin que nadie se entere. Se escribe porque el peldaño existe
        para la forma relativa (`from ..red import cliente`), que llega aquí
        indistinguible de ésta -- `nodo.module` vale `"red"` en las dos."""
        assert nombres_de_red_importados("from foo import red") != []

    def test_lo_que_esta_regla_no_caza_y_por_que(self):
        """`from .cliente import Cliente` -- la forma relativa **dentro** de
        `red/` -- no se caza, y es deliberado.

        Sólo puede escribirla un hermano de `cliente.py`, es decir un módulo
        que ya está en la capa de red; el escáner nunca se apunta a `red/`,
        sino a los módulos que NO deben hablar con la red. Desde `db/` o
        `comandos/` la forma relativa es `from ..red import cliente`, cuyo
        `nodo.module` vale `"red"` -- y ésa sí está en FORMAS_PROHIBIDAS.

        Se escribe el límite en vez de dejarlo implícito: la instancia #21
        fue exactamente un hueco que nadie había puesto por escrito.

        **Con control positivo**, por lo mismo que el test de arriba: la
        segunda afirmación es la forma que este hueco NO alcanza, y se pone
        roja si el escáner deja de cazar del todo."""
        assert nombres_de_red_importados("from .cliente import Cliente") == []
        # Control positivo: la forma relativa que sí llega desde fuera.
        assert nombres_de_red_importados("from ..red import cliente") != []
