"""Una base de prueba con las migraciones y los roles de la demo, y el DSN
de cada rol (diseño de la demo §3). Los roles son del clúster y no de la
base: `roles_demo.sql` es idempotente, así que cada test lo aplica a su base
sin pisar a otro."""

from collections.abc import Sequence
from pathlib import Path
from urllib.parse import quote, urlsplit, urlunsplit

from psycopg import sql

from boe_agent.db.conexion import conectar
from boe_agent.pregunta import esquema

ROLES_SQL = Path(__file__).parents[2] / "despliegue" / "roles_demo.sql"
CLAVE = "clave-de-prueba"

#: La vista de `0038` (A6) que el bloque generado concede al rol de las
#: páginas. Un test que aplica los roles a una base anterior a `0038` los
#: aplica sin ella (`roles_sin`): la vista no existe ahí y el `GRANT` fallaría.
VISTAS_DE_0038 = ("v_retraso_convocante",)

#: Las relaciones de `0039` (A2b+A3b) que el bloque generado concede al rol de
#: las páginas. Un test que aplica los roles a una base anterior a `0039` los
#: aplica sin ellas (`roles_sin`), por el mismo motivo que `VISTAS_DE_0038`.
#: `tests/db/test_cpv_pyme_paginas.py` exige que el chat no vea ninguna y que
#: el rol de las páginas las lea todas.
RELACIONES_DE_0039 = (
    "v_adjudicacion_pyme", "v_cobertura_paginas", "v_cpv_anuncio", "v_metrica_cpv",
    "v_metrica_pyme",
)


def roles_sin(relaciones: Sequence[str] = ()) -> str:
    """El texto de `roles_demo.sql` sin el `GRANT` del rol de las páginas de
    cada una de `relaciones`. Lanza `AssertionError` si alguna no tiene
    exactamente una línea que quitar.

    Por qué: el bloque generado concede sobre cada relación de las páginas, y
    un test que corre los roles en una base anterior a la migración que crea
    una de ellas (`0035`, A5) no puede concederla; quitar justo esas líneas
    deja el resto del fichero tal cual."""
    lineas = ROLES_SQL.read_text(encoding="utf-8").splitlines(keepends=True)
    quitar = {f"GRANT SELECT ON public.{r} TO {esquema.ROL_PAGINAS};\n" for r in relaciones}
    for linea in quitar:
        assert lineas.count(linea) == 1, linea
    return "".join(l for l in lineas if l not in quitar)


def aplicar_roles(conn, *, sin: Sequence[str] = ()) -> None:
    """Corre `roles_demo.sql` en la base de `conn` (sin los `GRANT` de las
    relaciones de `sin`, `roles_sin`), pone `CLAVE` a los dos roles y
    confirma. `conn` es de un superusuario."""
    conn.execute(roles_sin(sin))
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


def como(dsn: str, consulta: str, parametros=None) -> list[tuple]:
    """Las filas de `consulta` en una conexión propia a `dsn`, casi siempre el
    de un rol (`dsn_de_rol`)."""
    conn = conectar(dsn)
    try:
        return conn.execute(consulta, parametros).fetchall()
    finally:
        conn.rollback()
        conn.close()


def texto_del_esquema_del_chat(conn, dsn_contenedor: str, *, sin: Sequence[str] = ()) -> str:
    """Aplica los roles a la base de `conn` (`aplicar_roles`) y devuelve el
    texto del esquema que lee el rol del chat."""
    aplicar_roles(conn, sin=sin)
    chat = conectar(dsn_de_rol(dsn_contenedor, conn.info.dbname, esquema.ROL_CHAT))
    try:
        return esquema.texto_del_esquema(chat)
    finally:
        chat.close()
