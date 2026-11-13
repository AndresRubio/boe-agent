"""Las reglas de capas de `AGENTS.md` («Architecture»), sobre `src/boe_agent/`
entero: el paquete en el que vive un fichero es lo primero que dice qué puede
importar.

Las siete reglas, con las palabras de `AGENTS.md`:

1. `dominio`: *«Nothing under `dominio/` may acquire a dependency»*. Sólo la
   librería estándar, y de `boe_agent` sólo `dominio/`.
2. `red`: *«Knows no source»*, *«must not learn about BDNS or BOE»*. Nada de
   `fuentes/`, `parseo/`, `db/`, `comandos/`, `pregunta/` ni `web/`.
3. `comandos`: *«Nothing below `comandos/` imports it»*. Ningún módulo de
   `dominio/`, `red/`, `fuentes/`, `parseo/`, `db/` ni `pregunta/` importa
   `comandos/`. Las dos excepciones que `AGENTS.md` escribe no están por
   debajo: un comando que importa el ayudante puro de otro comando, y `web/`,
   que usa los lectores de `comandos/`.
4. `pregunta`: *«imports only db/ and dominio/»*, dentro de `boe_agent` (y su
   propio paquete). El `httpx` de `pregunta/traductor.py` hacia Ollama es la
   excepción escrita, y no es de `boe_agent`.
5. `web`: *«only comandos/web.py imports it»*, desde fuera de `web/`.
6. `fuentes`: *«must not do HTTP handling, retries or status branching»*. La
   parte que se lee en los imports: ninguna librería de red directa
   (`SEGMENTOS_DE_RED`: `httpx`, `http`, `socket`); la red le llega por
   `red/`, que sí puede importar.
7. `web_importa`: *«`web/` imports `db/`, `dominio/`, `pregunta/` and the
   readers and line-builders of `comandos/`»*. Dentro de `boe_agent`, nada
   más (ni `red/`, ni `fuentes/`, ni `parseo/`); qué lectores de `comandos/`
   usa no lo decide un import.

El fichero comprueba además que `escritura.abrir` es la única llamada a
`aplicar` de `src/`, leyendo las llamadas y no los imports
(`TestSoloEscrituraAplicaMigraciones`).

Cómo se lee: `tests.apoyo.importaciones`, con `ast.walk` (un import dentro de
una función cuenta: `comandos/web.py` importa `web/` dentro de `_main`) y los
relativos resueltos contra el paquete del fichero (`from ..red import cliente`
es `boe_agent.red.cliente`). Cada regla es una función pura de (módulo que
importa, nombre importado), así que el control positivo es una fuente
sintética por regla que tiene que salir marcada: la guarda no puede pasar en
verde por no mirar.

Lo que no ve: un nombre de módulo dentro de una cadena
(`importlib.import_module("boe_agent...")`, `resources.files("boe_agent.datos")`,
que es como `dominio/` lee sus CSV de `datos/`). Hoy ningún módulo importa
código del proyecto así.
"""

from __future__ import annotations

import ast
import sys
from pathlib import Path
from typing import NamedTuple

import pytest

from tests.apoyo.escaner_red import SEGMENTOS_DE_RED
from tests.apoyo.importaciones import importaciones, modulo_absoluto, modulo_y_paquete

SRC = Path(__file__).resolve().parents[2] / "src"

DEBAJO_DE_COMANDOS = frozenset({"dominio", "red", "fuentes", "parseo", "db", "pregunta"})
RED_NO_CONOCE = frozenset({"fuentes", "parseo", "db", "comandos", "pregunta", "web"})
PREGUNTA_SOLO_IMPORTA = frozenset({"pregunta", "db", "dominio"})
WEB_SOLO_IMPORTA = frozenset({"web", "db", "dominio", "pregunta", "comandos"})
ENTRADA_DE_WEB = "boe_agent.comandos.web"


def _capa(nombre: str) -> str | None:
    """`dominio`, `red`, ... para un nombre de `boe_agent`; `""` para el
    paquete raíz; `None` fuera del proyecto."""
    partes = nombre.split(".")
    if partes[0] != "boe_agent":
        return None
    return partes[1] if len(partes) > 1 else ""


def _dominio(modulo: str, nombre: str) -> str | None:
    if _capa(modulo) != "dominio":
        return None
    capa = _capa(nombre)
    if capa is None:
        if nombre.split(".")[0] in sys.stdlib_module_names:
            return None
        return "dominio/ sólo importa la librería estándar"
    if capa != "dominio":
        return f"dominio/ no importa otro paquete de boe_agent ({capa or 'la raíz'})"
    return None


def _red(modulo: str, nombre: str) -> str | None:
    if _capa(modulo) == "red" and _capa(nombre) in RED_NO_CONOCE:
        return f"red/ no conoce ninguna fuente ni nada de encima: importa {_capa(nombre)}/"
    return None


def _comandos(modulo: str, nombre: str) -> str | None:
    if _capa(modulo) in DEBAJO_DE_COMANDOS and _capa(nombre) == "comandos":
        return f"nada por debajo de comandos/ lo importa, y {_capa(modulo)}/ está por debajo"
    return None


def _pregunta(modulo: str, nombre: str) -> str | None:
    capa = _capa(nombre)
    if _capa(modulo) == "pregunta" and capa is not None and capa not in PREGUNTA_SOLO_IMPORTA:
        return f"pregunta/ sólo importa db/ y dominio/ de boe_agent, y esto es {capa or 'la raíz'}"
    return None


def _web(modulo: str, nombre: str) -> str | None:
    if _capa(nombre) == "web" and _capa(modulo) != "web" and modulo != ENTRADA_DE_WEB:
        return "sólo comandos/web.py importa web/"
    return None


def _fuentes(modulo: str, nombre: str) -> str | None:
    if _capa(modulo) == "fuentes" and _capa(nombre) is None and nombre.split(".")[0] in SEGMENTOS_DE_RED:
        return f"fuentes/ no hace HTTP: la red le llega por red/, y esto es {nombre}"
    return None


def _web_importa(modulo: str, nombre: str) -> str | None:
    capa = _capa(nombre)
    if _capa(modulo) == "web" and capa is not None and capa not in WEB_SOLO_IMPORTA:
        return f"web/ sólo importa db/, dominio/, pregunta/ y comandos/ de boe_agent, y esto es {capa or 'la raíz'}"
    return None


REGLAS = {
    "dominio": _dominio,
    "red": _red,
    "comandos": _comandos,
    "pregunta": _pregunta,
    "web": _web,
    "fuentes": _fuentes,
    "web_importa": _web_importa,
}


class Violacion(NamedTuple):
    regla: str
    modulo: str
    linea: int
    nombre: str
    motivo: str

    def __str__(self) -> str:
        return f"{self.modulo}:{self.linea} importa {self.nombre} -- {self.motivo}"


def violaciones(modulo: str, paquete: str, codigo: str) -> list[Violacion]:
    """Cada import de `codigo` que rompe alguna de las siete reglas."""
    salida = []
    for imp in importaciones(codigo, paquete):
        for nombre_regla, regla in REGLAS.items():
            motivo = regla(modulo, imp.nombre)
            if motivo:
                salida.append(Violacion(nombre_regla, modulo, imp.linea, imp.nombre, motivo))
    return salida


def _modulos_de_src() -> list[tuple[str, str, Path]]:
    return [(*modulo_y_paquete(ruta, SRC), ruta) for ruta in sorted((SRC / "boe_agent").rglob("*.py"))]


class TestElArbolDeVerdad:
    def test_ningun_modulo_de_src_rompe_una_regla(self):
        rotas = [
            str(v)
            for modulo, paquete, ruta in _modulos_de_src()
            for v in violaciones(modulo, paquete, ruta.read_text(encoding="utf-8"))
        ]
        assert rotas == []

    def test_el_barrido_recorre_todas_las_capas_que_nombran_las_reglas(self):
        """Control del descubrimiento: si la ruta de `src/` se rompiera, el
        test de arriba compararía una lista vacía contra otra."""
        capas = {_capa(modulo) for modulo, _, _ in _modulos_de_src()}
        nombradas = DEBAJO_DE_COMANDOS | RED_NO_CONOCE | PREGUNTA_SOLO_IMPORTA | WEB_SOLO_IMPORTA
        assert nombradas <= capas, nombradas - capas


#: Una fuente sintética por regla, y la regla que tiene que marcarla. Se
#: escriben las formas que una guarda floja deja pasar: relativas, dentro de
#: una función o de una clase, y `from boe_agent import <capa>`.
MARCADAS = [
    ("dominio", "boe_agent.dominio.falso", "import httpx\n"),
    ("dominio", "boe_agent.dominio.falso", "def f():\n    import psycopg\n"),
    ("dominio", "boe_agent.dominio.falso", "from ..red import cliente\n"),
    ("dominio", "boe_agent.dominio.falso", "class C:\n    from .. import db\n"),
    ("dominio", "boe_agent.dominio.falso", "import boe_agent\n"),
    *[("red", "boe_agent.red.falso", f"from ..{capa} import algo\n") for capa in sorted(RED_NO_CONOCE)],
    ("red", "boe_agent.red.falso", "def f():\n    from boe_agent import fuentes\n"),
    *[
        ("comandos", f"boe_agent.{capa}.falso", "from boe_agent.comandos import cobertura\n")
        for capa in sorted(DEBAJO_DE_COMANDOS)
    ],
    ("comandos", "boe_agent.db.falso", "def f():\n    from ..comandos.cobertura import leer\n"),
    ("pregunta", "boe_agent.pregunta.falso", "from ..fuentes import bdns\n"),
    ("pregunta", "boe_agent.pregunta.falso", "def f():\n    from boe_agent.red.cliente import Cliente\n"),
    ("pregunta", "boe_agent.pregunta.falso", "from boe_agent import parseo\n"),
    ("web", "boe_agent.comandos.otro", "from boe_agent.web.app import crear_app\n"),
    ("web", "boe_agent.comandos.otro", "def _main():\n    from ..web import app\n"),
    ("web", "boe_agent.db.falso", "from .. import web\n"),
    ("web", "boe_agent", "from . import web\n"),
    ("fuentes", "boe_agent.fuentes.falso", "import httpx\n"),
    ("fuentes", "boe_agent.fuentes.falso", "def f():\n    from http import HTTPStatus\n"),
    ("fuentes", "boe_agent.fuentes.falso", "class C:\n    import socket\n"),
    ("fuentes", "boe_agent.fuentes.falso", "import http.client as cliente_http\n"),
    *[
        ("web_importa", "boe_agent.web.falso", f"from ..{capa} import algo\n")
        for capa in sorted({"red", "fuentes", "parseo"})
    ],
    ("web_importa", "boe_agent.web.falso", "def f():\n    from boe_agent.fuentes import bdns\n"),
    ("web_importa", "boe_agent.web.falso", "import boe_agent\n"),
]


class TestCadaReglaMarcaLoQueProhibe:
    @pytest.mark.parametrize(("regla", "modulo", "codigo"), MARCADAS)
    def test_la_fuente_sintetica_sale_marcada_por_su_regla(self, regla, modulo, codigo):
        paquete = modulo if modulo == "boe_agent" else modulo.rsplit(".", 1)[0]
        assert regla in {v.regla for v in violaciones(modulo, paquete, codigo)}

    def test_cada_regla_tiene_su_control(self):
        assert {regla for regla, _, _ in MARCADAS} == set(REGLAS)


#: Lo que `AGENTS.md` permite y una guarda demasiado ancha marcaría.
PERMITIDAS = [
    ("boe_agent.comandos.barrido_boe", "from boe_agent.comandos import recogida_boe\n"),
    ("boe_agent.web.app", "from boe_agent.comandos import buscar, cobertura\n"),
    ("boe_agent.comandos.web", "def _main():\n    from boe_agent.web.app import crear_app\n"),
    ("boe_agent.comandos.modelfile", "from boe_agent.comandos import web\n"),
    ("boe_agent.web.maqueta", "from boe_agent.web.forma import Bloque\n"),
    ("boe_agent.web.app", "from . import enlaces\n"),
    ("boe_agent.pregunta.esquema", "from boe_agent.db.migraciones import EsquemaIncompleto\n"),
    ("boe_agent.pregunta.flujo", "from boe_agent.pregunta import ejecucion\n"),
    ("boe_agent.pregunta.traductor", "import httpx\n"),
    ("boe_agent.red.cliente", "import httpx\nfrom boe_agent.dominio.errores import ErrorIngesta\n"),
    ("boe_agent.dominio.entrada_ficha", "from boe_agent.dominio import nif\nfrom . import mascara\n"),
    ("boe_agent.dominio.calendario", "from __future__ import annotations\nimport datetime\n"),
    ("boe_agent.fuentes.bdns", "from boe_agent.red.cliente import Cliente\nfrom urllib.parse import urlencode\n"),
    ("boe_agent.web.app", "from boe_agent.pregunta import flujo\nfrom fastapi import FastAPI\n"),
]


class TestYNoMarcaLoQuePermite:
    @pytest.mark.parametrize(("modulo", "codigo"), PERMITIDAS)
    def test_lo_permitido_pasa(self, modulo, codigo):
        assert violaciones(modulo, modulo.rsplit(".", 1)[0], codigo) == []

    def test_un_relativo_que_sale_del_paquete_raiz_no_se_clasifica_en_silencio(self):
        """`from ...x import y` en `boe_agent/dominio/` sube por encima de
        `boe_agent`: Python lo rechaza, y la guarda también, en vez de
        inventarle una capa."""
        nodo = ast.parse("from ...x import y").body[0]
        with pytest.raises(ValueError):
            modulo_absoluto(nodo, "boe_agent.dominio")


def _quien_llama_a_aplicar() -> set[str]:
    """Los módulos de `src/boe_agent` que llaman a una función `aplicar`, por
    nombre suelto (`aplicar(...)`) o como atributo (`migraciones.aplicar(...)`).
    Lee el árbol sintáctico, así que también ve una llamada sin su import."""
    modulos = set()
    for modulo, _paquete, ruta in _modulos_de_src():
        for nodo in ast.walk(ast.parse(ruta.read_text(encoding="utf-8"))):
            if not isinstance(nodo, ast.Call):
                continue
            funcion = nodo.func
            nombre = (funcion.id if isinstance(funcion, ast.Name)
                      else funcion.attr if isinstance(funcion, ast.Attribute) else None)
            if nombre == "aplicar":
                modulos.add(modulo)
    return modulos


def _quien_importa_aplicar() -> set[str]:
    """Los módulos de `src/boe_agent` que importan el nombre
    `boe_agent.db.migraciones.aplicar`, con alias o sin él, a nivel de módulo
    o dentro de una función. Es la mitad del diseño §6 que no ven las
    llamadas: `from ...migraciones import aplicar as x; x(conn)` llama a `x`."""
    return {
        modulo
        for modulo, paquete, ruta in _modulos_de_src()
        if any(
            i.nombre == "boe_agent.db.migraciones.aplicar"
            for i in importaciones(ruta.read_text(encoding="utf-8"), paquete)
        )
    }


class TestSoloEscrituraAplicaMigraciones:
    """Diseño T1 §2.8, §5 y §6: `escritura.abrir` es la única llamada a
    `migraciones.aplicar` de `src/` y su módulo el único que importa el
    nombre, así que ningún comando escribe sin el cerrojo de corrida. Cada
    igualdad es también el control positivo: con la ruta mal puesta el
    conjunto saldría vacío."""

    def test_abrir_es_la_unica_que_llama_a_aplicar(self):
        assert _quien_llama_a_aplicar() == {"boe_agent.db.escritura"}

    def test_escritura_es_la_unica_que_importa_aplicar(self):
        assert _quien_importa_aplicar() == {"boe_agent.db.escritura"}


class TestLaTuberiaNoAplicaMigraciones:
    """Diseño T2a §2.9 y F3: `comandos/tuberia.py` comprueba el esquema con
    `migraciones.estado` y no aplica nada, así que no importa `db/escritura`
    (que aplica al abrir) ni el nombre `migraciones.aplicar`. Es más estrecha
    que prohibir `escritura` a medio `src/`: los doce comandos que escriben la
    importan arriba del módulo, y la tubería la carga a través de ellos.

    Una llamada como atributo, `migraciones.aplicar(...)`, no pasa por un
    import del nombre: la marca `_quien_llama_a_aplicar`, en
    `TestSoloEscrituraAplicaMigraciones`."""

    PROHIBIDOS = ("boe_agent.db.escritura", "boe_agent.db.migraciones.aplicar")

    @staticmethod
    def _prohibidos_de(codigo: str, paquete: str = "boe_agent.comandos") -> list[str]:
        return [
            i.nombre
            for i in importaciones(codigo, paquete)
            if i.nombre in TestLaTuberiaNoAplicaMigraciones.PROHIBIDOS
            or i.nombre.startswith("boe_agent.db.escritura.")
        ]

    def test_la_tuberia_no_importa_escritura(self):
        rutas = [ruta for modulo, _, ruta in _modulos_de_src() if modulo == "boe_agent.comandos.tuberia"]
        assert len(rutas) == 1, "el control de descubrimiento: la ruta de la tubería existe"
        assert self._prohibidos_de(rutas[0].read_text(encoding="utf-8")) == []

    @pytest.mark.parametrize("codigo", [
        "from boe_agent.db.escritura import abrir\n",
        "from boe_agent.db import escritura\n",
        "import boe_agent.db.escritura\n",
        "from ..db import escritura\n",
        "def f():\n    from boe_agent.db.migraciones import aplicar\n",
        "from boe_agent.db.migraciones import aplicar as a\n",
    ])
    def test_la_guarda_marca_lo_que_prohibe(self, codigo):
        assert self._prohibidos_de(codigo) != []

    def test_la_guarda_deja_pasar_estado(self):
        assert self._prohibidos_de("from boe_agent.db import migraciones\n"
                                   "from boe_agent.db.migraciones import estado\n") == []
