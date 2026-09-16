"""Punto de entrada de la unidad 1: cargar las 8 taxonomías de BDNS.

    python -m boe_agent.comandos.taxonomias

Vivía dentro de `boe_agent.db.taxonomias`, que es lo que hacía de ese
módulo de almacén el único sitio donde `conexion` y `migraciones` se
importaban para conducir y no para guardar. Aquí no cambia nada de lo que
hace: abre la conexión, aplica las migraciones pendientes y llama a
`cargar_todas`. Lo que cambia es que ahora se ve desde fuera que es un
comando, y que `db/taxonomias.py` ha dejado de saber que existe.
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
            # Se informa de cada tabla según termina: si la quinta falla, las
            # cuatro anteriores son estado real y duradero. Con el bucle de
            # impresión al final, la excepción atravesaba el `finally` y el
            # operador no se enteraba de ninguna.
            cargar_todas(
                conn,
                cliente,
                al_completar=lambda tabla, contadores: print(f"{tabla}: {contadores}"),
            )
    finally:
        conn.close()


if __name__ == "__main__":
    _main()
