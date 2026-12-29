"""Punto de entrada: cargar las 8 taxonomías de BDNS.

    python -m boe_agent.comandos.taxonomias

Abre la conexión configurada en `BOE_AGENT_DSN`, aplica las migraciones
pendientes y carga las 8 taxonomías. Sin argumentos.

`cargar_todas` vive aquí y no en `db/taxonomias`: es el bucle que une la
fuente con el almacén (pide, aplana y llama a `cargar` tabla por tabla), y un
almacén que toma un `Cliente` y pagina es un almacén que sale a la red.
"""

from collections.abc import Callable

import psycopg

from boe_agent.db.escritura import abrir
from boe_agent.db.taxonomias import cargar
from boe_agent.fuentes import bdns
from boe_agent.red.cliente import Cliente

USO = (
    "uso: python -m boe_agent.comandos.taxonomias\n"
    "  (sin argumentos; pide las 8 taxonomías a BDNS, aplica las migraciones pendientes "
    "y las guarda en la base de BOE_AGENT_DSN)"
)


def cargar_todas(
    conn: psycopg.Connection,
    cliente: Cliente,
    al_completar: Callable[[str, dict], None] | None = None,
) -> dict[str, dict]:
    """Trae y carga las 8 taxonomías de `bdns.TAXONOMIAS`, en orden y
    secuencialmente (nada de concurrencia contra la API). `regiones` llega
    como árbol y se aplana con `bdns.aplanar_regiones` antes de cargarla;
    el resto ya son la lista plana que `cargar` espera.

    El `source_url` que se guarda es la URL efectiva que devolvió
    `traer_taxonomia`, la que se pidió de verdad, con `vpd=GE`. La de
    `url_taxonomia(nombre)` lo omite y describiría otra petición.

    `al_completar(tabla, contadores)`, si se pasa, se llama según cada tabla
    termina: `cargar` confirma por tabla, así que lo cargado antes de un
    fallo es estado real y duradero, y un informe emitido sólo al final se lo
    lleva por delante la excepción.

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
    """Aplica migraciones pendientes y carga las 8 taxonomías contra la base
    de `BOE_AGENT_DSN`. Antes de aplicar toma el cerrojo de corrida; si otra
    corrida lo tiene, el comando sale con 3 (`registro.correr`)."""
    conn = abrir()
    try:
        with Cliente() as cliente:
            # Cada tabla se informa según termina: si una falla, las anteriores
            # ya se vieron.
            cargar_todas(
                conn,
                cliente,
                al_completar=lambda tabla, contadores: print(f"{tabla}: {contadores}"),
            )
    finally:
        conn.close()


if __name__ == "__main__":
    from boe_agent.comandos import registro

    registro.correr("taxonomias", _main, uso=USO, sin_argumentos=True)
