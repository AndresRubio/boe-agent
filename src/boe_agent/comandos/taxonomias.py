"""Punto de entrada de la unidad 1: cargar las 8 taxonomías de BDNS.

    python -m boe_agent.comandos.taxonomias

Abre la conexión configurada en `BOE_AGENT_DSN`, aplica las migraciones
pendientes y carga las 8 taxonomías. Sin argumentos.

`cargar_todas` vive aquí y no en `db/taxonomias`: es el bucle que une la
fuente con el almacén --pide, aplana y llama a `cargar` tabla por tabla--, y
un almacén que toma un `Cliente` y pagina es un almacén que sale a la red.
"""

from collections.abc import Callable

import psycopg

from boe_agent.db.conexion import conectar
from boe_agent.db.migraciones import DIRECTORIO_POR_DEFECTO, aplicar
from boe_agent.db.taxonomias import cargar
from boe_agent.fuentes import bdns
from boe_agent.red.cliente import Cliente


def cargar_todas(
    conn: psycopg.Connection,
    cliente: Cliente,
    al_completar: Callable[[str, dict], None] | None = None,
) -> dict[str, dict]:
    """Trae y carga las 8 taxonomías de `bdns.TAXONOMIAS`, en orden y
    secuencialmente (nada de concurrencia contra la API). `regiones` llega
    como árbol y se aplana con `bdns.aplanar_regiones` antes de cargarla;
    el resto ya son la lista plana que `cargar` espera.

    El `source_url` que se guarda es la URL *efectiva* que devolvió
    `traer_taxonomia` -- la que se pidió de verdad, con `vpd=GE` --, no
    `url_taxonomia(nombre)`, que lo omite y describiría otra petición.

    `al_completar(tabla, contadores)`, si se pasa, se llama según cada tabla
    termina y no al final: `cargar` confirma por tabla, así que lo cargado
    antes de un fallo es estado real y duradero, y un informe emitido sólo al
    final se lo lleva por delante la excepción.

    Devuelve el dict de contadores de `cargar` por nombre de tabla.
    """
    resultados = {}
    for nombre in bdns.TAXONOMIAS:
        datos, url_efectiva = bdns.traer_taxonomia(cliente, nombre)
        registros = bdns.aplanar_regiones(datos) if nombre == "regiones" else datos
        contadores = cargar(conn, nombre, registros, url_efectiva)
        resultados[nombre] = contadores
        if al_completar is not None:
            al_completar(nombre, contadores)
    return resultados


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
    from boe_agent.comandos import registro

    registro.correr("taxonomias", _main)
