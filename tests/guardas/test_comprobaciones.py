"""Las comprobaciones automáticas (gancho de git, trabajo de GitHub Actions y la
capa de humo que `AGENTS.md` y `pruebas.md` escriben en literal) siguen haciendo
lo que dicen: ruff, mypy y la suite sin red.

Los ficheros se leen como texto: el proyecto no depende de un lector de YAML, y
lo que se fija es casi siempre una línea por comando, que el texto dice sin ambigüedad.
Los `uses:` del flujo son la excepción. YAML acepta la clave en varias formas, así que
`usos_de` los lee con una expresión y se para en la línea que no sabe leer, y sus formas
tienen sus propias pruebas."""

import os
import re
import shlex
import tomllib
from pathlib import Path

import pytest

from tests.apoyo.trozos import VARIABLE

RAIZ = Path(__file__).resolve().parents[2]
GANCHO = RAIZ / ".githooks" / "pre-commit"
FLUJO = RAIZ / ".github" / "workflows" / "comprobaciones.yml"
DEPENDABOT = RAIZ / ".github" / "dependabot.yml"
VERSION_PYTHON = RAIZ / ".python-version"
PYPROJECT = RAIZ / "pyproject.toml"
AGENTS = RAIZ / "AGENTS.md"
PRUEBAS = RAIZ / "docs" / "superpowers" / "specs" / "pruebas.md"


ACCIONES_ACEPTADAS = {"actions/checkout", "astral-sh/setup-uv"}
# `\b` en vez de un ancla al principio: la clave puede ir tras `- `, bajo un `- name:`, entre
# llaves, con espacios de más o entre comillas. Toda línea que nombre `uses` tiene que leerse.
PALABRA_USES = re.compile(r"\buses\b")
USO = re.compile(r"""\buses["']?\s*:\s*["']?([^\s@]+)@([^\s"',}]+)""")
VERSION_COMENTADA = re.compile(r"#\s*(v\d+(?:\.\d+)*)$")
LATEST_KNOWN = re.compile(r"""version:\s*["']?latest-known["']?""")


def lineas_de_comandos(texto: str) -> list[str]:
    """Las líneas sin comentarios, recortadas, para buscar comandos enteros."""
    return [linea.strip() for linea in texto.splitlines()
            if linea.strip() and not linea.strip().startswith("#")]


def usos_de(texto: str) -> list[tuple[str, str, str | None]]:
    """Cada `uses:` del texto como (acción, referencia, versión del comentario de su línea).

    Una línea que nombra `uses` sin que salga de ella una `acción@referencia` para la guarda,
    porque lo que no sabe leer no puede darlo por bueno: el valor en la línea siguiente, una
    acción local, una clave explícita (`? uses`), o la palabra en el nombre de un paso."""
    usos: list[tuple[str, str, str | None]] = []
    for linea in lineas_de_comandos(texto):
        leidos = USO.findall(linea)
        assert len(leidos) == len(PALABRA_USES.findall(linea)), f"`uses` sin leer: {linea!r}"
        version = VERSION_COMENTADA.search(linea)
        usos += [(accion, ref, version[1] if version else None) for accion, ref in leidos]
    return usos


def usos_del_flujo() -> list[tuple[str, str, str | None]]:
    return usos_de(FLUJO.read_text(encoding="utf-8"))


def pasos_de_setup_uv_sin_latest_known(texto: str) -> int:
    """Cuántos pasos de setup-uv no llevan `version: latest-known`. Un paso empieza en una
    línea `- ` y llega hasta la siguiente, así que la línea tiene que estar en su propio paso."""
    pasos: list[list[str]] = []
    for linea in lineas_de_comandos(texto):
        if linea.startswith("- ") or not pasos:
            pasos.append([])
        pasos[-1].append(linea)
    return sum(1 for paso in pasos
               if any(accion == "astral-sh/setup-uv" for accion, _, _ in usos_de("\n".join(paso)))
               and not any(LATEST_KNOWN.fullmatch(linea) for linea in paso))


@pytest.mark.parametrize(("texto", "esperado"), [
    ("- uses: a/b@c", [("a/b", "c", None)]),
    ("-  uses: a/b@c", [("a/b", "c", None)]),
    ("- name: paso\n  uses: a/b@c", [("a/b", "c", None)]),
    ("- {uses: a/b@c}", [("a/b", "c", None)]),
    ("- {uses: a/b@c, with: {version: x}}", [("a/b", "c", None)]),
    ('- "uses": a/b@c', [("a/b", "c", None)]),
    ("- 'uses': a/b@c", [("a/b", "c", None)]),
    ("- uses : a/b@c", [("a/b", "c", None)]),
    ('- uses: "a/b@c"', [("a/b", "c", None)]),
    ("- uses: 'a/b@c'", [("a/b", "c", None)]),
    ("- uses: a/b@c # v7.0.1", [("a/b", "c", "v7.0.1")]),
    ("- uses: a/b@c #v7", [("a/b", "c", "v7")]),
    ("- uses: a/b@c # v7.0.1 vieja", [("a/b", "c", None)]),
    ("- reuses: a/b@c", []),
    ("- name: usestamp", []),
])
def test_usos_de_lee_la_clave_en_cada_forma_que_yaml_acepta(
        texto: str, esperado: list[tuple[str, str, str | None]]) -> None:
    """Cada forma ejercita una alternativa de `USO`, `PALABRA_USES` o `VERSION_COMENTADA`: sin
    ella, su caso deja de leerse, se lee otra referencia o la guarda se para. Las dos últimas
    llevan `uses` pegado a otra palabra, que no es la clave."""
    assert usos_de(texto) == esperado


@pytest.mark.parametrize("texto", [
    "- uses:\n    a/b@c",
    "- uses: ./accion-local",
    "- uses: ./accion-local # a/b@c",
    "? uses\n: a/b@c",
    "- name: el paso que uses",
])
def test_usos_de_se_para_en_lo_que_no_sabe_leer(texto: str) -> None:
    """GitHub correría las tres primeras, y la guarda no puede decir qué acción ni qué versión."""
    with pytest.raises(AssertionError, match="sin leer"):
        usos_de(texto)


@pytest.mark.parametrize(("texto", "sin"), [
    ("- uses: astral-sh/setup-uv@c\n  with:\n    version: latest-known", 0),
    ('- uses: astral-sh/setup-uv@c\n  with:\n    version: "latest-known"', 0),
    ("- uses: astral-sh/setup-uv@c\n  with:\n    version: 'latest-known'", 0),
    ("- uses: astral-sh/setup-uv@c", 1),
    ("- uses: actions/checkout@c\n  with:\n    version: latest-known\n- uses: astral-sh/setup-uv@c", 1),
])
def test_pasos_de_setup_uv_sin_latest_known_mira_cada_paso(texto: str, sin: int) -> None:
    """Las comillas que usa la documentación de setup-uv valen, y una línea en otro paso no cuenta."""
    assert pasos_de_setup_uv_sin_latest_known(texto) == sin


def test_el_gancho_existe_y_es_ejecutable() -> None:
    """Git sólo lanza un gancho que existe y tiene el bit de ejecución."""
    assert GANCHO.is_file()
    assert os.access(GANCHO, os.X_OK)


def test_el_gancho_empieza_con_shebang_y_corta_al_primer_fallo() -> None:
    """Sin `set -e`, un ruff que falla no impediría que mypy dejara pasar el commit."""
    lineas = lineas_de_comandos(GANCHO.read_text(encoding="utf-8"))
    assert GANCHO.read_text(encoding="utf-8").startswith("#!/bin/sh\n")
    assert "set -e" in lineas


def test_el_gancho_corre_ruff_y_mypy_y_no_la_suite() -> None:
    """Sólo lo rápido: la suite tarda y necesita Docker, va en el trabajo de CI."""
    lineas = lineas_de_comandos(GANCHO.read_text(encoding="utf-8"))
    assert "uv run --frozen ruff check" in lineas
    assert "uv run --frozen mypy" in lineas
    assert not any("pytest" in linea for linea in lineas)


def test_el_flujo_corre_ruff_mypy_y_la_suite_sin_red() -> None:
    """Los tres comandos que AGENTS.md pide que pasen antes de dar algo por hecho."""
    lineas = lineas_de_comandos(FLUJO.read_text(encoding="utf-8"))
    assert "- run: uv run ruff check" in lineas
    assert "- run: uv run mypy" in lineas
    assert "- run: uv run pytest -n auto" in lineas


def test_los_trabajos_del_flujo_cubren_todos_los_trozos() -> None:
    """Los trozos parten la suite por el nombre del test (`tests/apoyo/trozos.py`): si la lista
    no fuera de 1 a M, los tests de los trozos que faltan no correrían en ningún trabajo, y el
    flujo seguiría en verde. Con `fail-fast: false`, un fallo no cancela los otros trozos y
    se ven todos los tests rojos, como cuando la suite era un solo trabajo."""
    texto = FLUJO.read_text(encoding="utf-8")
    lista = re.search(r"^\s*trozo: \[([0-9, ]+)\]$", texto, re.MULTILINE)
    total = re.search(rf"^\s*{VARIABLE}: \$\{{\{{ matrix\.trozo \}}\}}/([0-9]+)$", texto, re.MULTILINE)
    assert lista and total, "el flujo ya no escribe la lista de trozos o su total"
    assert [int(n) for n in lista[1].split(",")] == list(range(1, int(total[1]) + 1))
    assert "fail-fast: false" in lineas_de_comandos(texto)


def test_el_flujo_instala_con_el_bloqueo_y_sin_fijar_otro_python() -> None:
    """`--locked` falla si `uv.lock` no casa con `pyproject.toml`; el Python sale de `.python-version`."""
    texto = FLUJO.read_text(encoding="utf-8")
    assert "- run: uv sync --extra dev --locked" in lineas_de_comandos(texto)
    assert "python-version:" not in texto
    assert "actions/setup-python" not in texto


def test_el_flujo_nunca_lanza_las_pruebas_contra_la_api_real() -> None:
    """`-m red` pega a BDNS y BOE, que son servicios públicos: sólo lo lanza la dueña."""
    texto = FLUJO.read_text(encoding="utf-8")
    assert "-m red" not in texto
    assert "-m modelo" not in texto


def test_el_flujo_corre_en_main_en_cada_pull_request_y_a_mano_con_permisos_minimos() -> None:
    """`push` y `pull_request` tienen refs distintas, así que la concurrencia no cancela una
    con la otra: con `push` en todas las ramas, cada commit de un pull request corría el flujo
    dos veces. `push` mira sólo `main`, y una rama sin pull request se comprueba a mano
    (`workflow_dispatch`). Nada más lo dispara: ni las etiquetas ni `pull_request_target`, que
    corre con los permisos del repositorio base. Lectura del repositorio y nada más, y una
    ejecución nueva cancela la anterior de la misma ref."""
    lineas = lineas_de_comandos(FLUJO.read_text(encoding="utf-8"))
    disparadores = lineas[lineas.index("on:") + 1:lineas.index("permissions:")]
    assert disparadores == ["push:", "branches: [main]", "pull_request:", "workflow_dispatch:"]
    assert "permissions:" in lineas
    assert "contents: read" in lineas
    assert "concurrency:" in lineas
    assert "cancel-in-progress: true" in lineas


def test_el_flujo_solo_usa_las_acciones_aceptadas_y_cada_una_en_una_version() -> None:
    """Una acción nueva entra en `ACCIONES_ACEPTADAS` en el mismo cambio que en el flujo, y
    un trabajo que se quedara en otra versión de una acción lo pone en rojo."""
    usos = usos_del_flujo()
    assert {accion for accion, _, _ in usos} == ACCIONES_ACEPTADAS
    for nombre in ACCIONES_ACEPTADAS:
        versiones = {(ref, version) for accion, ref, version in usos if accion == nombre}
        assert len(versiones) == 1, (nombre, versiones)


def test_cada_accion_va_fijada_a_un_commit_con_su_version_al_lado() -> None:
    """Una etiqueta se puede mover, y las de `actions/checkout` no son inmutables. Un commit no
    se mueve. El comentario `# v…` al final de la línea dice qué versión es. Nada ata el commit
    a su comentario: los mantiene juntos que Dependabot cambia los dos a la vez."""
    for accion, ref, version in usos_del_flujo():
        assert re.fullmatch(r"[0-9a-f]{40}", ref), f"{accion}@{ref}"
        assert version, f"{accion}@{ref} sin `# v…` al final de su línea"


def test_setup_uv_instala_el_uv_que_conoce_su_version() -> None:
    """Sin `version`, setup-uv baja el último uv publicado, y el CI cambiaría de uv sin un
    commit. Con `latest-known` baja el más nuevo cuya suma de comprobación trae la versión
    fijada de setup-uv, así que el uv sólo cambia cuando ella cambia."""
    assert any(accion == "astral-sh/setup-uv" for accion, _, _ in usos_del_flujo())
    assert pasos_de_setup_uv_sin_latest_known(FLUJO.read_text(encoding="utf-8")) == 0


def test_dependabot_propone_cada_semana_las_versiones_nuevas_de_las_acciones() -> None:
    """Fijadas a un commit, las acciones no se mueven solas. Dependabot abre cada semana un solo
    pull request con todas las nuevas, commit y comentario juntos, y el flujo lo comprueba. Se
    fija el fichero entero: otra entrada en `updates` u otro grupo abrirían más de uno."""
    assert lineas_de_comandos(DEPENDABOT.read_text(encoding="utf-8")) == [
        "version: 2",
        "updates:",
        "- package-ecosystem: github-actions",
        'directory: "/"',
        "schedule:",
        "interval: weekly",
        "groups:",
        "acciones:",
        'patterns: ["*"]',
    ]


def test_python_version_es_3_12_y_casa_con_mypy_y_ruff() -> None:
    """El CI toma el Python de `.python-version`; mypy y ruff deben mirar a la misma versión."""
    version = VERSION_PYTHON.read_text(encoding="utf-8").strip()
    config = tomllib.loads(PYPROJECT.read_text(encoding="utf-8"))["tool"]
    assert version == "3.12"
    assert config["mypy"]["python_version"] == version
    assert config["ruff"]["target-version"] == "py" + version.replace(".", "")


def test_la_capa_de_humo_excluye_lo_de_addopts_mas_db() -> None:
    """`AGENTS.md` y `pruebas.md` escriben la capa de humo con sus marcas en
    literal, y un `-m` en la línea de órdenes sustituye al de `addopts`: si
    `addopts` ganara una marca nueva y los documentos no, la capa de humo
    documentada correría esos tests sin que nada lo delatara."""
    config = tomllib.loads(PYPROJECT.read_text(encoding="utf-8"))["tool"]
    addopts = shlex.split(config["pytest"]["ini_options"]["addopts"])
    esperada = "not db and " + addopts[addopts.index("-m") + 1]
    for doc in (AGENTS, PRUEBAS):
        expresiones = re.findall(r"-m ([\"'])(.+?)\1", doc.read_text(encoding="utf-8"))
        assert expresiones, f"{doc.name} ya no escribe la capa de humo"
        for _, expresion in expresiones:
            assert expresion == esperada, f"{doc.name}: {expresion!r} != {esperada!r}"


def test_los_tests_red_modelo_e_imagen_siguen_deseleccionados() -> None:
    """La confesión del 2026-10-28: `pytest -n auto -q` no imprime la cuenta de
    deseleccionados, así que si alguien quitara el `addopts` los tests `red`
    (BDNS y BOE en vivo) correrían sin que la salida lo delatara."""
    config = tomllib.loads(PYPROJECT.read_text(encoding="utf-8"))["tool"]
    addopts = config["pytest"]["ini_options"]["addopts"]
    assert "not red" in addopts and "not modelo" in addopts and "not imagen" in addopts


def test_el_flujo_corre_tambien_la_suite_de_aws_con_su_bloqueo() -> None:
    """`despliegue/aws` es otro proyecto de uv (pulumi): la suite de la raíz no lo recoge.
    Con `ubuntu:latest` descargada, las pruebas del arranque corren en vez de saltarse. Su
    caché de uv sale sólo de su bloqueo: con la llave por defecto comparte caché con los otros
    trabajos, que la guardan antes, y restaura paquetes que no instala."""
    lineas = lineas_de_comandos(FLUJO.read_text(encoding="utf-8"))
    assert lineas.count("cache-dependency-glob: despliegue/aws/uv.lock") == 1
    pasos = [
        "- run: docker pull ubuntu:latest",
        "- run: uv --directory despliegue/aws sync --locked",
        "- run: uv --directory despliegue/aws run pytest",
    ]
    assert all(paso in lineas for paso in pasos), pasos
    assert [lineas.index(paso) for paso in pasos] == sorted(lineas.index(paso) for paso in pasos)
    assert "uv --directory despliegue/aws run pytest" in AGENTS.read_text(encoding="utf-8")
