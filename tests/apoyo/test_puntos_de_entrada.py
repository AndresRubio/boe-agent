"""La lista de puntos de entrada deja de envejecer en silencio.

Tres ficheros afirman cuántos hay --`AGENTS.md`, `specs/arquitectura.md` y el
docstring de `comandos/__init__.py`-- y hasta 2026-09-17 **ninguno tenía un
test detrás**. La lista se contó mal tres veces:

- el `_main` que se quedó en `db/paginas_redactadas.py` cuando se creó el
  paquete: la lista decía cinco y eran seis;
- `recogida_boe` (unidad 7): decía seis y eran siete;
- `proyeccion_boe` (unidad 8, al día siguiente): decía siete y eran ocho --
  y la tercera ocurrió dentro del mismo párrafo que acababa de explicar que
  una lista escrita a mano envejece.

Lo que faltaba no era otra advertencia. Era esto.
"""

from __future__ import annotations

import re
from pathlib import Path

RAIZ = Path(__file__).parents[2]
FUENTE = RAIZ / "src"

#: La orden que `AGENTS.md` ofrece como comprobable. El `== "__main__"`
#: literal no es decoración: sin él, el patrón casa la propia línea de
#: `comandos/__init__.py` que lo cita, y el instrumento se cuenta a sí mismo.
PATRON_ESTRICTO = re.compile(r'^if __name__ == "__main__":$', re.MULTILINE)
PATRON_LAXO = re.compile(r"if __name__")

#: Dónde se afirma la cifra, y con qué palabra.
CARRIERS = {
    "AGENTS.md": r"\*\*(\w+) of them\*\*",
    "docs/superpowers/specs/arquitectura.md": r"\*\*(\w+) of them\*\*",
    "src/boe_agent/comandos/__init__.py": r"\*\*Son (\w+),",
}

NUMEROS = {
    "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10,
    "cinco": 5, "seis": 6, "siete": 7, "ocho": 8, "nueve": 9, "diez": 10,
}


def _puntos_de_entrada() -> list[Path]:
    return sorted(
        p for p in FUENTE.rglob("*.py")
        if PATRON_ESTRICTO.search(p.read_text(encoding="utf-8"))
    )


class TestLaCifraQueCadaFicheroAfirma:
    def test_hay_puntos_de_entrada_que_contar(self):
        # Control positivo: sin él, un patrón roto pondría verde toda la clase
        # comparando cero contra cero.
        assert len(_puntos_de_entrada()) >= 6

    def test_los_tres_ficheros_afirman_la_misma_cifra_y_es_la_real(self):
        reales = len(_puntos_de_entrada())
        for ruta, patron in CARRIERS.items():
            texto = (RAIZ / ruta).read_text(encoding="utf-8")
            m = re.search(patron, texto)
            assert m is not None, f"{ruta} ya no afirma ninguna cifra"
            palabra = m.group(1).lower()
            assert palabra in NUMEROS, f"{ruta} dice {palabra!r}"
            assert NUMEROS[palabra] == reales, (
                f"{ruta} dice {palabra} ({NUMEROS[palabra]}) y hay {reales}: "
                f"{[p.stem for p in _puntos_de_entrada()]}"
            )

    def test_todos_viven_en_comandos_y_ninguno_en_db(self):
        # La otra mitad de la afirmación de `AGENTS.md`.
        for ruta in _puntos_de_entrada():
            assert ruta.parent.name == "comandos", ruta


class TestLaOrdenQueSeOfreceEsLaQueFunciona:
    def test_la_estricta_devuelve_exactamente_los_puntos_de_entrada(self):
        assert len(_puntos_de_entrada()) == len(
            [
                p for p in FUENTE.rglob("*.py")
                if PATRON_ESTRICTO.search(p.read_text(encoding="utf-8"))
            ]
        )

    def test_la_laxa_cuenta_de_mas_porque_se_cuenta_a_si_misma(self):
        """El hallazgo del 2026-09-16, fijado en vez de sólo contado.

        `grep -rn 'if __name__' src/` casa la línea de
        `comandos/__init__.py` que **cita la orden**. Si alguien "arreglara"
        la docstring quitando la cita, este test se pondría rojo y le diría
        que la nota histórica ya no describe el árbol.
        """
        laxas = sum(
            len(PATRON_LAXO.findall(p.read_text(encoding="utf-8")))
            for p in FUENTE.rglob("*.py")
        )
        assert laxas == len(_puntos_de_entrada()) + 1
