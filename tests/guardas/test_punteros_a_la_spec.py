"""Cada puntero de un docstring a una sección de la spec (`spec, «Título»`,
`su sección «Título»` o `` `pagina.md`, «Título» ``) nombra un título que existe
en alguna página de `docs/superpowers/`.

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
PUNTERO = re.compile(r"(?:spec,|sección|\.md`,)\s+(?:#\s*)?«([^»]+)»")
#: El salto de línea de un título partido, con su sangría y su `#` si lo hay.
PARTIDO = re.compile(r"\s*\n\s*(?:#\s*)?")
TITULO = re.compile(r"^#{1,6}\s+(.*\S)\s*$", re.MULTILINE)


def punteros(texto: str) -> list[str]:
    """Los títulos a los que apunta `texto`, cada uno en una sola línea."""
    return [PARTIDO.sub(" ", titulo).strip() for titulo in PUNTERO.findall(texto)]


def existe(titulo: str, titulos: set[str]) -> bool:
    """Un puntero puede citar un título sin su paréntesis final: «The page
    store» vale para `## The page store (`db/paginas_redactadas.py`)`. Y vale
    para un título que la página escribe entre comillas angulares."""
    return (
        titulo in titulos
        or f"«{titulo}»" in titulos
        or any(t.startswith(titulo + " (") for t in titulos)
    )


def _titulos_de_los_docs() -> set[str]:
    return {
        titulo
        for pagina in DOCS.rglob("*.md")
        for titulo in TITULO.findall(pagina.read_text(encoding="utf-8"))
    }


def test_un_puntero_partido_entre_dos_lineas_se_lee_entero():
    assert punteros("razones: spec, «Resuming an\n    interrupted day».") == ["Resuming an interrupted day"]
    assert punteros("# `x.md`, «What `f`\n        # records».") == ["What `f` records"]
    assert punteros("dice «no» y sigue") == []


def test_un_titulo_que_no_existe_no_vale():
    titulos = {"The page store (`db/paginas_redactadas.py`)", "The current cut"}
    assert existe("The current cut", titulos)
    assert existe("The page store", titulos)
    assert not existe("The current", titulos)
    assert not existe("The page", titulos)
    assert existe("Hallazgo", {"«Hallazgo»"})


def test_cada_puntero_a_la_spec_nombra_un_titulo_que_existe():
    titulos = _titulos_de_los_docs()
    apuntan = [
        (fichero.relative_to(RAIZ).as_posix(), titulo)
        for carpeta in ("src", "tests")
        for fichero in sorted((RAIZ / carpeta).rglob("*.py"))
        if fichero != Path(__file__).resolve()
        for titulo in punteros(fichero.read_text(encoding="utf-8"))
    ]
    assert len(apuntan) > 50, "el patrón ya no encuentra los punteros: esta guarda no prueba nada"
    sin_destino = [f"{ruta}: «{titulo}»" for ruta, titulo in apuntan if not existe(titulo, titulos)]
    assert not sin_destino, "punteros a un título que no existe en la spec:\n  " + "\n  ".join(sin_destino)
