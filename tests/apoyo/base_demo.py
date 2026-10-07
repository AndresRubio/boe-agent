"""Una base de prueba con las migraciones y los roles de la demo, y el DSN
de cada rol (diseño de la demo §3). Los roles son del clúster y no de la
base: `roles_demo.sql` es idempotente, así que cada test lo aplica a su base
sin pisar a otro."""

from pathlib import Path
from urllib.parse import quote, urlsplit, urlunsplit

from psycopg import sql

from boe_agent.pregunta import esquema

ROLES_SQL = Path(__file__).parents[2] / "despliegue" / "roles_demo.sql"
CLAVE = "clave-de-prueba"


def aplicar_roles(conn) -> None:
    """Corre `roles_demo.sql` en la base de `conn`, pone `CLAVE` a los dos
    roles y confirma. `conn` es de un superusuario."""
    conn.execute(ROLES_SQL.read_text(encoding="utf-8"))
    for rol in (esquema.ROL_PAGINAS, esquema.ROL_CHAT):
        conn.execute(
            sql.SQL("ALTER ROLE {} PASSWORD {}").format(sql.Identifier(rol), sql.Literal(CLAVE))
        )
    conn.commit()


def dsn_de_rol(dsn_contenedor: str, base: str, rol: str) -> str:
    """El DSN de `rol` (con `CLAVE`) a la base `base` del contenedor."""
    partes = urlsplit(dsn_contenedor)
    netloc = f"{rol}:{quote(CLAVE)}@{partes.hostname}:{partes.port}"
    return urlunsplit(partes._replace(netloc=netloc, path=f"/{base}"))
