"""Punto de entrada de la unidad 1: cargar las 8 taxonomías de BDNS.

    python -m boe_agent.comandos.taxonomias

Abre la conexión configurada en `BOE_AGENT_DSN`, aplica las migraciones
pendientes y carga las 8 taxonomías. Sin argumentos.
"""

from boe_agent.db.conexion import conectar
from boe_agent.db.migraciones import DIRECTORIO_POR_DEFECTO, aplicar
from boe_agent.db.taxonomias import cargar_todas
from boe_agent.red.cliente import Cliente


def _main() -> None:
    """Punto de entrada: aplica migraciones pendientes y carga las 8
    taxonomías contra la base configurada en BOE_AGENT_DSN. Un script, no
    un CLI: sin argparse, sin opciones."""
    conn = conectar()
    try:
        aplicar(conn, DIRECTORIO_POR_DEFECTO)
        with Cliente() as cliente:
            # Se informa de cada tabla según termina, no al final: si una
            # falla, las anteriores ya se vieron y no se pierden en la
            # excepción.
            cargar_todas(
                conn,
                cliente,
                al_completar=lambda tabla, contadores: print(f"{tabla}: {contadores}"),
            )
    finally:
        conn.close()


if __name__ == "__main__":
    _main()
