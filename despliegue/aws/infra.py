"""Los recursos de la demo en AWS (diseño 2026-10-13-demo-aws §3). Esta tarea
trae el script del primer arranque; la tarea 2 añade los recursos y `crear`."""

from pathlib import Path

#: El modelo horneado con la huella del prompt congelado (DA-1) y su base.
MODELO = "boe-demo-qwen25coder3b:3ef39f777eb8"
MODELO_BASE = "qwen2.5-coder:3b"
PLANTILLA = Path(__file__).with_name("arranque.sh.plantilla")


def renderizar_arranque(*, bucket: str, region: str, modelo: str, modelo_base: str,
                        revision: str) -> str:
    """El script del primer arranque con sus cinco marcas `@@…@@` rellenas.
    Lanza `ValueError` si queda alguna.

    Por qué marcas `@@…@@` y no `string.Template`: el script es bash y usa `$`."""
    texto = PLANTILLA.read_text()
    valores = {"BUCKET": bucket, "REGION": region, "MODELO": modelo,
               "MODELO_BASE": modelo_base, "REVISION": revision}
    for clave, valor in valores.items():
        texto = texto.replace(f"@@{clave}@@", valor)
    if "@@" in texto:
        raise ValueError("el script del arranque conserva una marca @@…@@ sin rellenar")
    return texto
