"""Las secciones numeradas de `PROGRESS.md`: ningún número se repite, y de §20 en adelante
la más nueva va primero.

Dos ramas en paralelo toman el mismo número siguiente, y la segunda en fusionarse tiene que
renumerar la suya; si no lo hace, nada más lo nota. Por debajo de §20 el orden es otro: §1 a
§13b van como se escribieron, y §14b, §14 y §19 cierran el fichero (lo dice su cabecera).
"""

import re
from collections import Counter
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[2]
PROGRESS = RAIZ / "PROGRESS.md"

#: Una línea que empieza como un encabezado numerado, esté bien escrito o no.
EMPIEZA_NUMERADA = re.compile(r"^## \d", re.MULTILINE)
#: Un encabezado de sección bien escrito: `## 115. Título` o `## 13b. Título`.
SECCION = re.compile(r"^## (\d+)([a-z]?)\. ", re.MULTILINE)
#: Desde este número hacia arriba, la sección más nueva va primero.
DESDE = 20


def secciones(texto: str) -> list[tuple[int, str]]:
    """Los números de sección de `texto` en el orden del fichero, como (115, "") o (13, "b")."""
    return [(int(numero), letra) for numero, letra in SECCION.findall(texto)]


def repetidas(numeros: list[tuple[int, str]]) -> list[tuple[int, str]]:
    return sorted(n for n, veces in Counter(numeros).items() if veces > 1)


def fuera_de_orden(numeros: list[tuple[int, str]]) -> list[tuple[tuple[int, str], tuple[int, str]]]:
    """Cada par de secciones seguidas, de `DESDE` en adelante, en que la de abajo no es más vieja."""
    altas = [n for n in numeros if n[0] >= DESDE]
    return [(arriba, abajo) for arriba, abajo in zip(altas, altas[1:]) if abajo >= arriba]


def test_cada_encabezado_numerado_se_lee():
    """Un encabezado que la expresión no lee quedaría fuera de las otras dos pruebas."""
    texto = PROGRESS.read_text(encoding="utf-8")
    assert len(EMPIEZA_NUMERADA.findall(texto)) == len(secciones(texto))


def test_ningun_numero_de_seccion_se_repite():
    assert repetidas(secciones(PROGRESS.read_text(encoding="utf-8"))) == []


def test_de_la_veinte_en_adelante_la_mas_nueva_va_primero():
    assert fuera_de_orden(secciones(PROGRESS.read_text(encoding="utf-8"))) == []


class TestLasReglasSobreTextoInventado:
    def test_un_numero_repetido(self):
        texto = "## 116. Una rama\n\n## 116. Otra rama\n\n## 115. Antes\n"
        assert repetidas(secciones(texto)) == [(116, "")]

    def test_una_letra_hace_otro_numero(self):
        assert repetidas(secciones("## 13. Una\n## 13b. Otra\n")) == []

    def test_la_mas_nueva_debajo(self):
        texto = "## 115. Antes\n\n## 116. Después\n\n## 114. Más antes\n"
        assert fuera_de_orden(secciones(texto)) == [((115, ""), (116, ""))]

    def test_un_hueco_vale(self):
        """La rama que fusiona primero puede llevar un número por encima de otra aún abierta."""
        assert fuera_de_orden(secciones("## 117. Una\n\n## 115. Otra\n")) == []

    def test_por_debajo_de_veinte_no_se_mira_el_orden(self):
        texto = "## 1. Uno\n## 2. Dos\n## 21. Nueva\n## 20. Vieja\n## 14. Cierre\n## 19. Cierre\n"
        assert fuera_de_orden(secciones(texto)) == []

    def test_un_encabezado_sin_punto_no_se_lee(self):
        texto = "## 116 Sin punto\n## 115. Con punto\n"
        assert len(EMPIEZA_NUMERADA.findall(texto)) == 2
        assert secciones(texto) == [(115, "")]
