"""El nombre del modelo horneado sale de la huella de `instrucciones.py` (`nombre_modelo.py`),
y `infra.MODELO` es ese nombre. La igualdad con `instrucciones.nombre_horneado` la prueba la
suite raíz (`tests/guardas/test_modelo_aws.py`): este proyecto no importa `boe_agent`."""

import re
from pathlib import Path

import pytest

import infra
import nombre_modelo

HUELLA_DE_PRUEBA = "0123456789ab"


def fuente_con(tmp_path: Path, texto: str) -> Path:
    ruta = tmp_path / "instrucciones.py"
    ruta.write_text(texto, encoding="utf-8")
    return ruta


def test_la_raiz_sale_de_la_ubicacion_del_fichero_y_no_del_directorio_actual():
    assert nombre_modelo.RAIZ == Path(__file__).resolve().parents[3]
    assert nombre_modelo.FUENTE_HUELLA.is_file()


def test_el_modelo_acaba_en_la_huella_que_declara_el_codigo():
    texto = nombre_modelo.FUENTE_HUELLA.read_text(encoding="utf-8")
    (huella,) = re.findall(r'^HUELLA = "([0-9a-f]{12})"$', texto, re.MULTILINE)
    assert infra.MODELO == f"boe-demo-qwen25coder3b:{huella}"
    assert infra.MODELO_BASE == "qwen2.5-coder:3b"


def test_lee_la_huella_de_la_fuente_que_se_le_da(tmp_path):
    fuente = fuente_con(tmp_path, f'#: la huella\nHUELLA = "{HUELLA_DE_PRUEBA}"\nOTRA = 1\n')
    assert nombre_modelo.leer_huella(fuente) == HUELLA_DE_PRUEBA
    assert nombre_modelo.modelo_horneado("qwen2.5-coder:3b", fuente) == (
        f"boe-demo-qwen25coder3b:{HUELLA_DE_PRUEBA}")


@pytest.mark.parametrize("texto", [
    "OTRA = 1\n",                                   # sin la línea
    'HUELLA = "0123456789a"\n',                     # 11 caracteres
    'HUELLA = "0123456789abc"\n',                   # 13
    'HUELLA = "0123456789AB"\n',                    # mayúsculas
    "HUELLA = '0123456789ab'\n",                    # comillas simples
    '    HUELLA = "0123456789ab"\n',                # con sangría
    'HUELLA = "0123456789ab"  # x\n',               # con resto de línea
])
def test_una_linea_que_no_es_exactamente_la_huella_lanza(tmp_path, texto):
    with pytest.raises(ValueError, match="HUELLA"):
        nombre_modelo.leer_huella(fuente_con(tmp_path, texto))


def test_dos_lineas_de_huella_lanzan(tmp_path):
    texto = f'HUELLA = "{HUELLA_DE_PRUEBA}"\nHUELLA = "ba9876543210"\n'
    with pytest.raises(ValueError, match="hay 2"):
        nombre_modelo.leer_huella(fuente_con(tmp_path, texto))


def test_una_fuente_que_falta_lanza(tmp_path):
    with pytest.raises(FileNotFoundError):
        nombre_modelo.leer_huella(tmp_path / "no_existe.py")


@pytest.mark.parametrize(("base", "esperado"), [
    ("qwen2.5-coder:3b", "boe-demo-qwen25coder3b:0123456789ab"),
    ("gemma4:latest", "boe-demo-gemma4:0123456789ab"),
    ("Gemma4", "boe-demo-gemma4:0123456789ab"),
])
def test_el_nombre_quita_latest_signos_y_mayusculas(base, esperado):
    assert nombre_modelo.nombre_horneado(base, HUELLA_DE_PRUEBA) == esperado
