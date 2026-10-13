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
  contrasta" es el árbol entero (`tests/` y `src/`): un barrido por `def
  nombres_de_red_importados` y por `SEGMENTOS_DE_RED = ...` fuera de
  `tests/apoyo/escaner_red.py` tiene que salir vacío. Es la red que hace
  imposible que este trabajo de consolidación se deshaga solo: antes de
  esta tarea esa misma búsqueda encontraba **cuatro** definiciones, no
  una, y ninguna prueba de comportamiento lo habría visto -- las cuatro
  calculaban lo mismo salvo por el defecto de la más vieja.
- `TestLosImportadoresComparten`: cada módulo de `tests/` que importa algo
  del escáner tiene que tener, literalmente, los mismos objetos. Se
  compara identidad de objeto (`is`), no comportamiento: dos funciones
  que hoy calculan lo mismo pueden divergir mañana sin que ningún test de
  comportamiento lo vea venir hasta que alguien construya el valor exacto
  donde difieren -- que es exactamente cómo la regla débil de
  `tests/comandos/test_proyeccion.py` y la fuerte de los otros tres convivieron sin
  que la suite lo notara durante dos unidades. Los importadores **se
  descubren** leyendo los imports de cada fichero, no se listan: la
  primera versión listaba los cuatro de la consolidación, y hoy son más.
- `TestDominioSoloImportaEstandar`: `dominio/` sólo importa la estándar, y
  de la estándar nada de red.

*2026-10-13.* Las dos primeras clases existieron con esos nombres hasta
`9bd0e4f` (2026-09-22), que las quitó entre "los que rastreaban el árbol de
tests buscando copias del escáner de red", por mirar el texto del fuente; el
docstring se quedó describiéndolas. La revisión de tests del 2026-10-13
(§1.5) pidió que volvieran, y vuelven sobre `ast` en vez de expresiones
regulares: un `def` o una asignación, no una línea que se le parezca.
"""

from __future__ import annotations

import ast
import importlib
import operator
import sys
from pathlib import Path

import pytest

from tests.apoyo import escaner_red
from tests.apoyo.escaner_red import (
    PAQUETE_DE_RED,
    SEGMENTOS_DE_RED,
    nombres_de_red_importados,
)
from tests.apoyo.importaciones import importaciones, modulo_absoluto, modulo_y_paquete

RAIZ = Path(__file__).resolve().parents[2]
ESCANER = RAIZ / "tests" / "apoyo" / "escaner_red.py"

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
        """El control positivo real: `comandos.proyeccion`,
        `comandos.proyeccion_boe` y **todo** `db/` pasan limpios. Un almacén
        no sale a la red -- los bucles de descarga viven en `comandos/` --
        así que un import de red bajo `db/` es una regresión de capa, no una
        excepción. Las dos proyecciones leen L0 y escriben L1 sin pedir nada
        a nadie."""
        import pkgutil

        from boe_agent import db
        from boe_agent.comandos import proyeccion, proyeccion_boe

        rutas = [Path(proyeccion.__file__), Path(proyeccion_boe.__file__)]
        rutas += [Path(db.__path__[0]) / f"{m.name}.py" for m in pkgutil.iter_modules(db.__path__)]
        assert len(rutas) > 5
        for ruta in rutas:
            codigo = ruta.read_text(encoding="utf-8")
            assert nombres_de_red_importados(codigo) == [], (
                f"{ruta.name} importa un nombre de red: ni `db/` ni una "
                f"proyección hablan con la red"
            )


class TestConstanteCompartida:
    """La forma de la constante en su único sitio. Los importadores llaman a
    `nombres_de_red_importados`, que ya la usa por dentro; si alguno la trae
    por su cuenta, `TestLosImportadoresComparten` compara también su
    identidad."""

    def test_la_constante_es_el_conjunto_esperado(self):
        assert SEGMENTOS_DE_RED == {"http", "httpx", "socket"}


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


#: Los dos nombres de la regla. Nadie fuera de `tests/apoyo/escaner_red.py`
#: puede definirlos, con o sin `_` delante: `_nombres_de_red_importados` era
#: el nombre de la copia débil de `tests/comandos/test_proyeccion.py`.
_NOMBRES_DE_LA_REGLA = frozenset({"nombres_de_red_importados", "SEGMENTOS_DE_RED"})


def _definiciones(codigo: str) -> list[str]:
    """Cada sitio de `codigo` que DEFINE la función o la constante del
    escáner: un `def` (también un método) o una asignación al nombre.
    Importarlas no es definirlas."""
    salida = []
    for nodo in ast.walk(ast.parse(codigo)):
        if isinstance(nodo, (ast.FunctionDef, ast.AsyncFunctionDef)):
            nombres = [nodo.name]
        elif isinstance(nodo, ast.Assign):
            nombres = [n.id for t in nodo.targets for n in ast.walk(t) if isinstance(n, ast.Name)]
        elif isinstance(nodo, (ast.AnnAssign, ast.AugAssign)) and isinstance(nodo.target, ast.Name):
            nombres = [nodo.target.id]
        else:
            continue
        salida += [f"{nodo.lineno}: {n}" for n in nombres if n.lstrip("_") in _NOMBRES_DE_LA_REGLA]
    return salida


class TestNingunaOtraDefinicionSobreviveEnElArbol:
    """La red de completitud: ver el docstring del módulo. Se lee cada `.py`
    de `tests/` y de `src/` con `ast` -- nunca por comportamiento: un test de
    comportamiento no distingue "hay una sola definición" de "hay cuatro que
    hoy calculan lo mismo"."""

    def test_fuera_de_escaner_red_nadie_define_la_funcion_ni_la_constante(self):
        copias = {}
        for ruta in sorted([*(RAIZ / "tests").rglob("*.py"), *(RAIZ / "src").rglob("*.py")]):
            if ruta == ESCANER:
                continue
            encontradas = _definiciones(ruta.read_text(encoding="utf-8"))
            if encontradas:
                copias[str(ruta.relative_to(RAIZ))] = encontradas
        assert copias == {}, (
            f"{copias} vuelve(n) a definir la función o la constante del escáner "
            f"de red en vez de importarlas de tests/apoyo/escaner_red.py: "
            f"exactamente la forma en que este árbol llegó a sostener cuatro "
            f"copias de la misma regla, una de ellas sin el arreglo de las otras "
            f"tres (instancia #21, PROGRESS.md §13)"
        )

    def test_el_barrido_ve_las_dos_definiciones_del_fichero_canonico(self):
        """Control positivo sobre el fichero de verdad: si el detector dejara
        de ver un `def` o una asignación, el test de arriba pasaría vacío; y
        si `escaner_red.py` se moviera sin mover `ESCANER`, también."""
        encontradas = _definiciones(ESCANER.read_text(encoding="utf-8"))
        assert [d.split(": ")[1] for d in encontradas] == [
            "SEGMENTOS_DE_RED",
            "nombres_de_red_importados",
        ]

    @pytest.mark.parametrize(
        "codigo",
        [
            "def _nombres_de_red_importados(codigo):\n    return []\n",
            "class Andamiaje:\n    def nombres_de_red_importados(self, codigo):\n        return []\n",
            "SEGMENTOS_DE_RED = frozenset({'http', 'httpx'})\n",
            "_SEGMENTOS_DE_RED: set[str] = {'socket'}\n",
        ],
        ids=["def-privado", "metodo", "constante", "constante-anotada"],
    )
    def test_el_barrido_ve_una_copia_en_cualquier_forma(self, codigo):
        assert _definiciones(codigo) != []

    def test_importarla_no_es_definirla(self):
        codigo = "from tests.apoyo.escaner_red import SEGMENTOS_DE_RED, nombres_de_red_importados\n"
        assert _definiciones(codigo) == []


_MODULO_ESCANER = escaner_red.__name__


def _lo_que_importa_del_escaner(codigo: str, paquete: str) -> list[tuple[str | None, str]]:
    """`(nombre en el escáner, nombre local)` por cada cosa que `codigo` liga
    **en su nivel de módulo** desde `tests.apoyo.escaner_red`, en cualquiera
    de las tres formas (`from ... import x as y`, `from tests.apoyo import
    escaner_red`, `import tests.apoyo.escaner_red`); `None` es el módulo
    entero. Sólo el nivel de módulo, porque es lo único que queda como
    atributo del módulo y se puede comparar: un import dentro de una función
    lo resuelve Python contra `sys.modules` en cada llamada, sin copia
    posible."""
    pares: list[tuple[str | None, str]] = []
    for nodo in ast.parse(codigo).body:
        if isinstance(nodo, ast.ImportFrom):
            modulo = modulo_absoluto(nodo, paquete)
            for alias in nodo.names:
                if modulo == _MODULO_ESCANER:
                    pares.append((alias.name, alias.asname or alias.name))
                elif f"{modulo}.{alias.name}" == _MODULO_ESCANER:
                    pares.append((None, alias.asname or alias.name))
        elif isinstance(nodo, ast.Import):
            for alias in nodo.names:
                if alias.name == _MODULO_ESCANER:
                    # Sin alias, `import a.b.c` liga `a`, y el módulo se
                    # alcanza por la cadena de atributos `a.b.c`.
                    pares.append((None, alias.asname or alias.name))
    return pares


def _importadores() -> dict[str, list[tuple[str | None, str]]]:
    """`{módulo de tests/: lo que importa del escáner}`, descubierto."""
    salida = {}
    for ruta in sorted((RAIZ / "tests").rglob("*.py")):
        if ruta == ESCANER:
            continue
        modulo, paquete = modulo_y_paquete(ruta, RAIZ)
        pares = _lo_que_importa_del_escaner(ruta.read_text(encoding="utf-8"), paquete)
        if pares:
            salida[modulo] = pares
    return salida


class TestLosImportadoresComparten:
    """Identidad de objeto, no comportamiento -- la pieza que un test de
    comportamiento no puede dar. Ver el docstring del módulo."""

    def test_cada_importador_tiene_los_mismos_objetos(self):
        importadores = _importadores()
        # Control positivo: este mismo fichero importa del escáner, así que
        # un descubrimiento que no viera nada no pasa por vacío.
        assert __name__ in importadores, sorted(importadores)
        distintos = []
        for nombre_modulo, pares in importadores.items():
            modulo = importlib.import_module(nombre_modulo)
            for original, local in pares:
                esperado = escaner_red if original is None else getattr(escaner_red, original)
                if operator.attrgetter(local)(modulo) is not esperado:
                    distintos.append(f"{nombre_modulo}.{local}")
        assert distintos == [], (
            f"{distintos} no es el objeto de tests/apoyo/escaner_red.py: alguien "
            f"lo importó y luego lo tapó con su propia copia"
        )

    def test_el_descubrimiento_ve_las_tres_formas_y_la_relativa(self):
        codigo = (
            "from tests.apoyo.escaner_red import nombres_de_red_importados as n\n"
            "from tests.apoyo import escaner_red\n"
            "import tests.apoyo.escaner_red\n"
            "from ..apoyo.escaner_red import SEGMENTOS_DE_RED\n"
            "from tests.apoyo.migracion_texto import RAIZ\n"
            "def f():\n    from tests.apoyo.escaner_red import PAQUETE_DE_RED\n"
        )
        assert _lo_que_importa_del_escaner(codigo, "tests.comandos") == [
            ("nombres_de_red_importados", "n"),
            (None, "escaner_red"),
            (None, "tests.apoyo.escaner_red"),
            ("SEGMENTOS_DE_RED", "SEGMENTOS_DE_RED"),
        ]


#: `dominio/`, y el paquete contra el que se resuelven sus relativos.
RAIZ_DOMINIO = RAIZ / "src" / "boe_agent" / "dominio"
PAQUETE_DOMINIO = "boe_agent.dominio"


def _lo_que_sobra_en_dominio(codigo: str, paquete: str = PAQUETE_DOMINIO) -> list[str]:
    """Lo que un módulo de `dominio/` no puede importar: nada fuera de la
    estándar y de `boe_agent.dominio`, y de la estándar nada de red."""
    fuera = [
        f"{i.linea}: {i.nombre}"
        for i in importaciones(codigo, paquete)
        if not (
            i.nombre == "boe_agent.dominio"
            or i.nombre.startswith("boe_agent.dominio.")
            or i.nombre.split(".")[0] in sys.stdlib_module_names
        )
    ]
    return fuera + [f"red: {n}" for n in nombres_de_red_importados(codigo)]


class TestDominioSoloImportaEstandar:
    """`dominio/` es la hoja del grafo de imports (`AGENTS.md`): nada ahí puede
    adquirir una dependencia. Se comprueba con `ast`, módulo a módulo, contra
    `sys.stdlib_module_names`.

    *2026-10-13* (revisión de tests, §1.7): la primera versión miraba sólo el
    `body` del módulo, así que un import dentro de una función pasaba, y daba
    por `dominio` todo import relativo, así que `from ..red import cliente`
    pasaba también. Ahora lee con `tests.apoyo.importaciones` (`ast.walk`, los
    relativos resueltos contra el paquete). Y la estándar no basta: `socket` y
    `http.client` son de la estándar, y `dominio/` no habla con la red --
    `red/` es la única capa que la toca, y todas las demás importan
    `dominio/` --, así que se le pasa además el escáner de este fichero."""

    def test_cada_modulo_de_dominio_importa_solo_la_estandar_y_nada_de_red(self):
        rutas = sorted(RAIZ_DOMINIO.rglob("*.py"))
        assert len(rutas) > 5, rutas
        infractores = {
            str(ruta.relative_to(RAIZ)): sobra
            for ruta in rutas
            if (sobra := _lo_que_sobra_en_dominio(ruta.read_text(encoding="utf-8")))
        }
        assert infractores == {}

    @pytest.mark.parametrize(
        "codigo",
        [
            "import psycopg\n",
            "def f():\n    import psycopg\n",
            "class C:\n    from boe_agent.db import conexion\n",
            "from ..red import cliente\n",
            "def f():\n    from ..red import cliente\n",
            "from .. import fuentes\n",
            "import socket\n",
            "def f():\n    import http.client\n",
        ],
        ids=[
            "tercero", "tercero-en-funcion", "otra-capa-en-clase", "relativo-a-red",
            "relativo-a-red-en-funcion", "relativo-al-paquete-padre", "socket",
            "http-client-en-funcion",
        ],
    )
    def test_la_guarda_ve_cada_forma(self, codigo):
        assert _lo_que_sobra_en_dominio(codigo) != []

    @pytest.mark.parametrize(
        "codigo",
        [
            "from __future__ import annotations\n",
            "import re\nfrom datetime import date\n",
            "from . import nif\n",
            "from .errores import ErrorIngesta\n",
            "from boe_agent.dominio.mascara import MASCARA\n",
        ],
    )
    def test_y_deja_pasar_lo_que_es_de_dominio_o_de_la_estandar(self, codigo):
        assert _lo_que_sobra_en_dominio(codigo) == []
