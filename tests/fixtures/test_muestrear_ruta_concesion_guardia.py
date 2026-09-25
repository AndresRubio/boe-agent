"""La guarda de `tests/fixtures/muestrear_ruta_concesion.py` contra
sobrescribir un fichero ya etiquetado (MINOR 7 de la revisión final de P5).

Sin base de datos: prueba la función de guarda directamente con `tmp_path`,
al contrario que `tests/db/test_muestrear_ruta_concesion.py` (marcado `db`).
`--prueba` sin ruta escribiría el sorteo sin etiquetar encima del conjunto de
prueba fijado, pero el fichero de desarrollo de P4 corre el mismo riesgo con
su ruta por defecto -- la guarda no distingue entre los dos.
"""

from __future__ import annotations

from pathlib import Path

from tests.fixtures.muestrear_ruta_concesion import CABECERA, _ruta_ya_etiquetada

_CABECERA_TXT = ",".join(CABECERA)


def _escribir(tmp_path: Path, filas: list[str]) -> Path:
    ruta = tmp_path / "objetivo.csv"
    ruta.write_text("\n".join([_CABECERA_TXT, *filas]) + "\n", encoding="utf-8")
    return ruta


def test_fichero_ausente_no_esta_etiquetado(tmp_path):
    assert _ruta_ya_etiquetada(tmp_path / "no_existe.csv") is False


def test_fichero_sin_ninguna_etiqueta_no_esta_etiquetado(tmp_path):
    ruta = _escribir(tmp_path, ["1,ESTADO,A,,,,", "2,LOCAL,B,,,,"])
    assert _ruta_ya_etiquetada(ruta) is False


def test_fichero_con_una_sola_etiqueta_ya_cuenta(tmp_path):
    ruta = _escribir(
        tmp_path,
        ["1,ESTADO,A,,,,", "2,LOCAL,B,convenio,owner,2026-09-24,nota"],
    )
    assert _ruta_ya_etiquetada(ruta) is True
