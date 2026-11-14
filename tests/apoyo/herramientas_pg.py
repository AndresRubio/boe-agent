"""Las herramientas de Postgres de las pruebas: `pg_dump` y `pg_restore` dentro del contenedor.

`herramientas_del_contenedor` arma el `Herramientas` de `boe_agent.db.volcados` que
corre cada programa con `docker exec -i` en el contenedor de la sesión
(`tests/conftest.py`, `id_contenedor`). Así las pruebas usan las herramientas de
la versión 16, las de la imagen, y no las que haya en la máquina de quien las corre.

Por qué `-e NOMBRE` sin valor: `docker exec` toma entonces la variable de su propio
entorno, que es donde `volcados` deja la conexión. La clave no pasa nunca por la
línea de órdenes.

Sólo biblioteca estándar, `psycopg` y `boe_agent`, como los demás de `apoyo/`.
"""

from psycopg.conninfo import conninfo_to_dict, make_conninfo

from boe_agent.db.volcados import Herramientas

#: Las variables de conexión que `volcados` pone en el entorno del hijo.
VARIABLES_DE_CONEXION = ("PGHOST", "PGPORT", "PGUSER", "PGPASSWORD", "PGDATABASE")

#: La dirección del servidor vista desde dentro del contenedor.
HOST_DEL_CONTENEDOR = "127.0.0.1"
PUERTO_DEL_CONTENEDOR = "5432"


def traducir_al_contenedor(dsn: str) -> str:
    """`dsn` con el host y el puerto del propio contenedor, y el mismo usuario, clave y base.

    Por qué: el DSN de la prueba apunta al puerto que Docker publica en la máquina,
    y las herramientas, que corren dentro, ven el servidor en su 5432."""
    partes = conninfo_to_dict(dsn)
    partes["host"] = HOST_DEL_CONTENEDOR
    partes["port"] = PUERTO_DEL_CONTENEDOR
    return make_conninfo("", **partes)


def herramientas_del_contenedor(id_contenedor: str) -> Herramientas:
    """Las herramientas que corren dentro del contenedor `id_contenedor` con `docker exec -i`."""
    prefijo = ["docker", "exec", "-i"]
    for variable in VARIABLES_DE_CONEXION:
        prefijo += ["-e", variable]
    return Herramientas(
        prefijo=(*prefijo, id_contenedor),
        traducir_dsn=traducir_al_contenedor,
    )
