"""Cada puntero de un docstring a una sección de la spec (`spec, «Título»`,
`su sección «Título»` o `` `pagina.md`, «Título» ``) nombra un título que existe
en `docs/superpowers/`: en la página que el puntero nombra, o en alguna si no
nombra ninguna.

Los casos de muchas funciones viven en la spec y el docstring sólo apunta a
ellos (`CODING_STANDARDS.md`, "Comments and docstrings"): si alguien renombra
un título, el puntero se queda sin destino y nada más se pone rojo.
"""

from pathlib import Path
import re

RAIZ = Path(__file__).resolve().parents[2]
DOCS = RAIZ / "docs" / "superpowers"

#: Lo que introduce un puntero y el título entre comillas angulares. El título
#: puede partirse entre dos líneas de un docstring o de un comentario.
PUNTERO = re.compile(r"(?:spec,|sección|`(?P<pagina>[^`\s]+\.md)`,)\s+(?:#\s*)?«(?P<titulo>[^»]+)»")
#: El salto de línea de un título partido, con su sangría y su `#` si lo hay.
PARTIDO = re.compile(r"\s*\n\s*(?:#\s*)?")
TITULO = re.compile(r"^#{1,6}\s+(.*\S)\s*$", re.MULTILINE)


def punteros(texto: str) -> list[tuple[str | None, str]]:
    """La página, si la nombra, y el título de cada puntero de `texto`, el
    título en una sola línea."""
    return [
        (hallado["pagina"], PARTIDO.sub(" ", hallado["titulo"]).strip())
        for hallado in PUNTERO.finditer(texto)
    ]


def titulos_de(pagina: str | None, por_pagina: dict[str, set[str]]) -> set[str]:
    """Los títulos entre los que se busca un puntero: los de `pagina`, que
    puede venir con sus carpetas a medias (`storage/05-versionado.md`), o los
    de todas si el puntero no nombra ninguna. Un título igual en otra página no
    sostiene a un puntero que nombra la suya. Un nombre que llevan dos páginas
    (`README.md`) vale por las dos: el puntero no dice cuál."""
    if pagina is None:
        return set().union(*por_pagina.values())
    final = "/" + pagina.removeprefix("docs/superpowers/")
    return set().union(*(ts for ruta, ts in por_pagina.items() if ("/" + ruta).endswith(final)))


def existe(titulo: str, titulos: set[str]) -> bool:
    """Un puntero puede citar un título sin su paréntesis final: «The page
    store» vale para `## The page store (`db/paginas_redactadas.py`)`. Y vale
    para un título que la página escribe entre comillas angulares."""
    return (
        titulo in titulos
        or f"«{titulo}»" in titulos
        or any(t.startswith(titulo + " (") for t in titulos)
    )


def sin_destino(apuntan: list[tuple[str, str | None, str]], por_pagina: dict[str, set[str]]) -> list[str]:
    """Los punteros `(fichero, página o None, título)` cuyo título no existe
    donde se busca, cada uno como una línea para el mensaje."""
    return [
        f"{ruta}: «{titulo}»" + (f" en `{pagina}`" if pagina else "")
        for ruta, pagina, titulo in apuntan
        if not existe(titulo, titulos_de(pagina, por_pagina))
    ]


def _titulos_de_los_docs() -> dict[str, set[str]]:
    """Los títulos de cada página, por su ruta desde `docs/superpowers/`."""
    return {
        pagina.relative_to(DOCS).as_posix(): set(TITULO.findall(pagina.read_text(encoding="utf-8")))
        for pagina in DOCS.rglob("*.md")
    }


def test_un_puntero_partido_entre_dos_lineas_se_lee_entero():
    assert punteros("razones: spec, «Resuming an\n    interrupted day».") == [(None, "Resuming an interrupted day")]
    assert punteros("# `x.md`, «What `f`\n        # records».") == [("x.md", "What `f` records")]
    assert punteros("dice «no» y sigue") == []


def test_un_puntero_que_nombra_su_pagina_solo_vale_en_ella():
    por_pagina = {
        "specs/storage/00-decisions.md": {"Decision 16"},
        "plans/2026-09-25-plan.md": {"Decision 16", "Task 3"},
        "specs/ingestion/README.md": {"Reading order"},
        "specs/storage/README.md": {"The tables"},
    }
    assert titulos_de("storage/00-decisions.md", por_pagina) == {"Decision 16"}
    assert titulos_de("docs/superpowers/specs/storage/00-decisions.md", por_pagina) == {"Decision 16"}
    assert titulos_de("README.md", por_pagina) == {"Reading order", "The tables"}
    assert titulos_de("decisions.md", por_pagina) == set()
    assert titulos_de("no-existe.md", por_pagina) == set()
    assert titulos_de(None, por_pagina) == {"Decision 16", "Task 3", "Reading order", "The tables"}


def test_un_titulo_que_solo_esta_en_otra_pagina_deja_al_puntero_sin_destino():
    por_pagina = {"specs/x.md": {"Otro"}, "plans/p.md": {"El título"}}
    assert sin_destino([("a.py", "x.md", "El título")], por_pagina) == ["a.py: «El título» en `x.md`"]
    assert sin_destino([("a.py", None, "El título"), ("a.py", "x.md", "Otro")], por_pagina) == []
    assert sin_destino([("a.py", None, "Ninguno")], por_pagina) == ["a.py: «Ninguno»"]


def test_un_titulo_que_no_existe_no_vale():
    titulos = {"The page store (`db/paginas_redactadas.py`)", "The current cut"}
    assert existe("The current cut", titulos)
    assert existe("The page store", titulos)
    assert not existe("The current", titulos)
    assert not existe("The page", titulos)
    assert existe("Hallazgo", {"«Hallazgo»"})


def test_cada_puntero_a_la_spec_nombra_un_titulo_que_existe():
    por_pagina = _titulos_de_los_docs()
    apuntan = [
        (fichero.relative_to(RAIZ).as_posix(), pagina, titulo)
        for carpeta in ("src", "tests")
        for fichero in sorted((RAIZ / carpeta).rglob("*.py"))
        if fichero != Path(__file__).resolve()
        for pagina, titulo in punteros(fichero.read_text(encoding="utf-8"))
    ]
    assert len(apuntan) > 50, "el patrón ya no encuentra los punteros: esta guarda no prueba nada"
    assert sum(pagina is not None for _, pagina, _ in apuntan) > 3, "ningún puntero nombra ya su página"
    rotos = sin_destino(apuntan, por_pagina)
    assert not rotos, "punteros a un título que no existe en la spec:\n  " + "\n  ".join(rotos)
