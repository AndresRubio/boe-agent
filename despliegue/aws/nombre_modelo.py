"""El nombre del modelo horneado que la instancia crea en su primer arranque: el
de `boe_agent.pregunta.instrucciones.nombre_horneado(MODELO_BASE, HUELLA)`.

Por qué se lee el texto de `instrucciones.py` y no se importa: este proyecto de uv
(`despliegue/aws`) no depende de `boe_agent` y la AMI ni lo tiene. Por qué un módulo
sin Pulumi: la prueba de la suite raíz lo carga por su ruta para comprobar que su
nombre coincide con el del código, y `infra.py` importa `pulumi` al cargarse.

Por qué existe: el nombre estaba escrito a mano en `infra.py`, y cada cambio del prompt
en `main` movía la huella sin que nada lo avisara; el primer arranque paraba luego en
la comprobación de `modelfile.err` («el prompt cambió»)."""

import re
from pathlib import Path

#: La raíz del repositorio, por la ubicación de este fichero y no por el directorio actual.
RAIZ = Path(__file__).resolve().parents[2]
FUENTE_HUELLA = RAIZ / "src" / "boe_agent" / "pregunta" / "instrucciones.py"
MODELO_BASE = "qwen2.5-coder:3b"

_LINEA_HUELLA = re.compile(r'^HUELLA = "([0-9a-f]{12})"$', re.MULTILINE)


def leer_huella(fuente: Path = FUENTE_HUELLA) -> str:
    """La huella de `HUELLA = "<12 hex>"` en `fuente`. Lanza `ValueError` si esa
    línea no aparece exactamente una vez."""
    coincidencias = _LINEA_HUELLA.findall(fuente.read_text(encoding="utf-8"))
    if len(coincidencias) != 1:
        raise ValueError(f'{fuente}: se esperaba una sola línea HUELLA = "<12 hex>" y hay '
                         f"{len(coincidencias)}")
    return coincidencias[0]


def nombre_horneado(base: str, huella: str) -> str:
    """`boe-demo-<base en minúsculas, sin :latest ni signos>:<huella>`; la misma regla
    que `instrucciones.nombre_horneado` (la prueba de la suite raíz las iguala)."""
    limpio = re.sub(r"[^a-z0-9]", "", base.lower().removesuffix(":latest"))
    return f"boe-demo-{limpio}:{huella}"


def modelo_horneado(base: str = MODELO_BASE, fuente: Path = FUENTE_HUELLA) -> str:
    """El nombre del modelo horneado de `base` con la huella que `fuente` declara hoy."""
    return nombre_horneado(base, leer_huella(fuente))
