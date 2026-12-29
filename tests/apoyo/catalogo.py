"""Lo que el catálogo de Postgres dice de una tabla, para las pruebas de
completitud del esquema."""

#: Los cinco tipos de restricción. Filtrar sólo por `c` dejaría escapar UNIQUE,
#: FOREIGN KEY y PRIMARY KEY.
_TIPOS_DE_RESTRICCION = ["c", "u", "f", "p", "x"]


def restricciones_e_indices_de(conn, tabla: str) -> set[str]:
    """Los nombres de las restricciones de `tabla` y de sus índices, también
    los sueltos, que `pg_constraint` no lista. Un `NOT NULL` no tiene nombre:
    lo mira `columnas_not_null_de`."""
    with conn.cursor() as cur:
        cur.execute(
            "SELECT conname FROM pg_constraint "
            "WHERE conrelid = to_regclass(%s) AND contype = ANY(%s)",
            (tabla, _TIPOS_DE_RESTRICCION),
        )
        restricciones = {fila[0] for fila in cur.fetchall()}
        cur.execute(
            "SELECT c.relname FROM pg_index i "
            "JOIN pg_class c ON c.oid = i.indexrelid "
            "WHERE i.indrelid = to_regclass(%s)",
            (tabla,),
        )
        indices = {fila[0] for fila in cur.fetchall()}
    return restricciones | indices


def columnas_not_null_de(conn, tabla: str) -> set[str]:
    with conn.cursor() as cur:
        cur.execute(
            "SELECT attname FROM pg_attribute "
            "WHERE attrelid = to_regclass(%s) AND attnum > 0 "
            "AND NOT attisdropped AND attnotnull",
            (tabla,),
        )
        return {fila[0] for fila in cur.fetchall()}


def tablas_de(conn) -> set[str]:
    """Las tablas del esquema en curso."""
    with conn.cursor() as cur:
        cur.execute(
            "SELECT tablename FROM pg_tables WHERE schemaname = current_schema()"
        )
        return {fila[0] for fila in cur.fetchall()}
