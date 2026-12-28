"""La comprobación de las vistas materializadas en los dos scripts que restauran la copia.

Diseño `2026-12-27-cifras-guardadas-design.md` (*Building and checking a copy*).
"""

import subprocess
from pathlib import Path

import psycopg
import pytest

RAIZ = Path(__file__).resolve().parents[2]
COMPOSE = RAIZ / "despliegue" / "initdb" / "10-restaurar.sh"
AWS = RAIZ / "despliegue" / "aws" / "arranque.sh.plantilla"
MARCA = "FROM pg_matviews"


def _orden_de_la_comprobacion(script: Path) -> str:
    (linea,) = [li.strip() for li in script.read_text().splitlines() if MARCA in li]
    return linea


def test_el_primer_arranque_comprueba_las_vistas_entre_la_restauracion_y_el_vacuum():
    texto = COMPOSE.read_text()
    orden = [texto.index(paso) for paso in (
        "pg_restore --exit-on-error", MARCA, "-c 'VACUUM (ANALYZE)'")]
    assert orden == sorted(orden)
    assert "psql -v ON_ERROR_STOP=1" in texto[orden[0]:orden[1]]


@pytest.mark.db
@pytest.mark.parametrize("script", [COMPOSE, AWS], ids=["compose", "aws"])
def test_la_orden_del_script_falla_solo_con_una_vista_sin_llenar(script, conexion_migrada):
    """El SQL es el que bash entrega a `psql`: un `$$` sin escapar se vería aquí."""
    linea = _orden_de_la_comprobacion(script)
    # Un `psql` de mentira imprime su último argumento, el texto de `-c`.
    consulta = subprocess.run(
        ["bash", "-c", 'psql() { printf %s "${@: -1}"; }\npsql ' + linea[linea.index("-c "):]],
        capture_output=True, text=True, check=True,
    ).stdout

    conexion_migrada.execute(consulta)
    conexion_migrada.execute("REFRESH MATERIALIZED VIEW mv_metrica_pyme WITH NO DATA")
    with pytest.raises(psycopg.errors.RaiseException, match="vistas materializadas sin llenar"):
        conexion_migrada.execute(consulta)
