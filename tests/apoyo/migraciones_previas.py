"""Una base parada justo antes de una migración, para comparar lo que cambia
al aplicarla."""

import shutil
from pathlib import Path

from boe_agent.db.migraciones import DIRECTORIO_POR_DEFECTO, aplicar


def aplicar_anteriores_a(conn, tmp_path: Path, numero: str) -> Path:
    """Aplica a `conn` (vacía) las migraciones anteriores a `numero` (`"0041"`)
    y confirma. Devuelve el directorio que las tiene, al que `aplicar_una`
    añade la siguiente."""
    anteriores = tmp_path / "migraciones"
    anteriores.mkdir()
    for fichero in sorted(DIRECTORIO_POR_DEFECTO.glob("*.sql")):
        if fichero.name < numero:
            shutil.copy(fichero, anteriores / fichero.name)
    aplicar(conn, anteriores)
    conn.commit()
    return anteriores


def aplicar_una(conn, anteriores: Path, migracion: str) -> None:
    """Añade `migracion` (su nombre de fichero) a `anteriores`, la aplica,
    exige que sea la única nueva y confirma."""
    shutil.copy(DIRECTORIO_POR_DEFECTO / migracion, anteriores)
    assert aplicar(conn, anteriores) == [migracion.removesuffix(".sql")]
    conn.commit()
