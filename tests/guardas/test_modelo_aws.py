"""El modelo de la demo en AWS lleva la huella del prompt de hoy, y ningún fichero vivo del
despliegue nombra un modelo con otra (diseño 2026-10-13-demo-aws §3).

Por qué aquí: `despliegue/aws` es otro proyecto de uv, fuera de esta suite, y `main` puede
cambiar el prompt (y con él `HUELLA`) sin correrlo. Si el nombre del modelo de AWS quedaba
escrito a mano, el primer arranque paraba en la comprobación de `modelfile.err` («el prompt
cambió»), y nada lo avisaba. Con esta prueba, `main` se pone en rojo el día que la huella se
mueve y algún fichero vivo sigue nombrando la anterior.

Por qué se carga `despliegue/aws/nombre_modelo.py` por su ruta: no tiene dependencias, y
`infra.py` (que lo usa) importa `pulumi`, que esta suite no instala."""

import importlib.util
import re
from pathlib import Path

import pytest

from boe_agent.pregunta import instrucciones

RAIZ = Path(__file__).resolve().parents[2]
DESPLIEGUE = RAIZ / "despliegue"
BASE_AWS = "qwen2.5-coder:3b"
#: Un modelo horneado con su huella: `boe-demo-<base sin signos>:<12 hex>`.
ETIQUETA = re.compile(r"boe-demo-[a-z0-9]+:([0-9a-f]{12})\b")


def cargar_nombre_modelo():
    ruta = DESPLIEGUE / "aws" / "nombre_modelo.py"
    especificacion = importlib.util.spec_from_file_location("nombre_modelo_aws", ruta)
    assert especificacion is not None and especificacion.loader is not None
    modulo = importlib.util.module_from_spec(especificacion)
    especificacion.loader.exec_module(modulo)
    return modulo


def ficheros_vivos() -> list[Path]:
    """Los que hoy dicen cómo se despliega: los LEEME, el código de `despliegue/aws`
    (`*.py`, `*.sh`, `arranque.sh.plantilla`) y los compose. Sin `tests/` de AWS, cuyo
    `OTRO_MODELO` finge un prompt distinto a propósito."""
    aws = DESPLIEGUE / "aws"
    return sorted({
        aws / "LEEME.md", DESPLIEGUE / "LEEME.md", *aws.glob("*.py"), *aws.glob("*.sh*"),
        *DESPLIEGUE.glob("*.yml")})


def etiquetas_ajenas(texto: str, huella: str) -> list[str]:
    """Las etiquetas `boe-demo-…:<12 hex>` de `texto` que no acaban en `huella`."""
    return [e.group(0) for e in ETIQUETA.finditer(texto) if e.group(1) != huella]


def test_el_modelo_de_aws_es_el_nombre_horneado_de_la_huella_de_hoy():
    derivado = cargar_nombre_modelo()
    assert derivado.MODELO_BASE == BASE_AWS
    assert derivado.modelo_horneado() == instrucciones.nombre_horneado(
        BASE_AWS, instrucciones.HUELLA)


def test_la_huella_que_lee_aws_es_la_del_modulo_importado():
    assert cargar_nombre_modelo().leer_huella() == instrucciones.HUELLA


def test_ningun_fichero_vivo_del_despliegue_nombra_un_modelo_de_otra_huella():
    ajenas = {f.relative_to(RAIZ).as_posix(): etiquetas_ajenas(
        f.read_text(encoding="utf-8"), instrucciones.HUELLA) for f in ficheros_vivos()}
    assert {fichero: e for fichero, e in ajenas.items() if e} == {}, (
        f"la huella de hoy es {instrucciones.HUELLA}: cambia esas etiquetas")


def test_el_rastreo_ve_los_ficheros_y_las_etiquetas():
    # Que la prueba de arriba mire algo: los ficheros existen y el patrón casa con lo real.
    nombres = {f.relative_to(RAIZ).as_posix() for f in ficheros_vivos()}
    assert {"despliegue/LEEME.md", "despliegue/aws/LEEME.md", "despliegue/aws/infra.py",
            "despliegue/aws/arranque.sh.plantilla", "despliegue/aws/demo.sh",
            "despliegue/docker-compose.demo.yml", "despliegue/compose.aws.yml"} <= nombres
    assert all(f.is_file() for f in ficheros_vivos())
    texto = (DESPLIEGUE / "LEEME.md").read_text(encoding="utf-8")
    assert ETIQUETA.search(texto) is not None


@pytest.mark.parametrize(("texto", "ajenas"), [
    ("`boe-demo-qwen25coder3b:3ef39f777eb8`", ["boe-demo-qwen25coder3b:3ef39f777eb8"]),
    ("ollama create boe-demo-gemma4:6e4150687978 -f x", ["boe-demo-gemma4:6e4150687978"]),
    ("boe-demo-gemma4:27f0f04ff1fd", []),                       # la de hoy
    ("la huella pasó a `6e4150687978`", []),                    # historia, sin el prefijo
    ("boe-demo-x y boe-demo-gemma4:latest", []),                # sin huella de 12 hex
])
def test_el_patron_ve_solo_las_etiquetas_con_prefijo(texto, ajenas):
    assert etiquetas_ajenas(texto, "27f0f04ff1fd") == ajenas
