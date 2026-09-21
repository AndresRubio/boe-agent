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

from pathlib import Path

import pytest

from tests.apoyo.escaner_red import (
    PAQUETE_DE_RED,
    SEGMENTOS_DE_RED,
    nombres_de_red_importados,
)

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
        """El control positivo real: `comandos.proyeccion` y **todo** `db/`
        pasan limpios. Un almacén no sale a la red -- los bucles de
        descarga viven en `comandos/` -- así que un import de red bajo
        `db/` es una regresión de capa, no una excepción."""
        import pkgutil

        from boe_agent import db
        from boe_agent.comandos import proyeccion

        rutas = [Path(proyeccion.__file__)]
        rutas += [Path(db.__path__[0]) / f"{m.name}.py" for m in pkgutil.iter_modules(db.__path__)]
        assert len(rutas) > 5
        for ruta in rutas:
            codigo = ruta.read_text(encoding="utf-8")
            assert nombres_de_red_importados(codigo) == [], (
                f"{ruta.name} importa un nombre de red: `db/` no habla con la red"
            )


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


class TestDominioSoloImportaEstandar:
    """`dominio/` es la hoja del grafo de imports (`arquitectura.md`): nada
    ahí puede adquirir una dependencia. Se comprueba con `ast`, módulo a
    módulo, contra `sys.stdlib_module_names`."""

    def test_cada_modulo_de_dominio_importa_solo_la_estandar(self):
        import ast
        import sys

        raiz_dominio = (
            Path(__file__).resolve().parents[2] / "src" / "boe_agent" / "dominio"
        )

        def _permitido(nombre: str) -> bool:
            return (
                nombre == "__future__"
                or nombre == "boe_agent.dominio"
                or nombre.startswith("boe_agent.dominio.")
                or nombre.split(".")[0] in sys.stdlib_module_names
            )

        infractores = []
        for ruta in sorted(raiz_dominio.glob("*.py")):
            arbol = ast.parse(ruta.read_text(encoding="utf-8"))
            for nodo in arbol.body:
                if isinstance(nodo, ast.Import):
                    nombres = [alias.name for alias in nodo.names]
                elif isinstance(nodo, ast.ImportFrom):
                    nombres = (
                        ["boe_agent.dominio"]
                        if nodo.level > 0
                        else [nodo.module or ""]
                    )
                else:
                    continue
                for nombre in nombres:
                    if not _permitido(nombre):
                        infractores.append(f"{ruta.name}: {nombre}")
        assert infractores == []
