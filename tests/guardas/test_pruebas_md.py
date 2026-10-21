"""La tabla de carpetas de `docs/superpowers/specs/pruebas.md` sigue al árbol: cada
módulo de `tests/apoyo/` y cada guarda de `tests/guardas/` sale nombrado en su fila
(§73 añadió `registro` sin nombrarlo y nadie lo vio hasta la revisión de §74)."""

import re
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[2]
PRUEBAS_MD = RAIZ / "docs" / "superpowers" / "specs" / "pruebas.md"


def fila(carpeta: str) -> str:
    """La fila de la tabla cuya primera celda es la carpeta."""
    [linea] = [l for l in PRUEBAS_MD.read_text(encoding="utf-8").splitlines()
               if l.startswith(f"| `{carpeta}` |")]
    return linea


def nombrados(texto: str) -> set[str]:
    return set(re.findall(r"`([^`]+)`", texto))


def test_cada_modulo_de_apoyo_sale_en_su_fila():
    modulos = {p.stem for p in (RAIZ / "tests" / "apoyo").glob("*.py")
               if p.stem != "__init__" and not p.stem.startswith("test_")}
    assert modulos, "tests/apoyo sin módulos: la ruta está mal"
    assert modulos - nombrados(fila("tests/apoyo/")) == set()


def test_cada_guarda_sale_en_su_fila():
    guardas = {p.name for p in (RAIZ / "tests" / "guardas").glob("test_*.py")}
    assert guardas, "tests/guardas sin pruebas: la ruta está mal"
    assert guardas - nombrados(fila("tests/guardas/")) == set()


def test_la_fila_de_guardas_no_nombra_ficheros_que_ya_no_existen():
    citados = {n for n in nombrados(fila("tests/guardas/")) if re.fullmatch(r"test_\w+\.py", n)}
    assert {n for n in citados if not (RAIZ / "tests" / "guardas" / n).exists()} == set()
