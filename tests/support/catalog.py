"""What the Postgres catalog says about a table, for the schema completeness tests."""

#: All five constraint types: `c` alone would miss unique, foreign and primary keys.
_CONSTRAINT_TYPES = ["c", "u", "f", "p", "x"]


def constraints_and_indexes_of(conn, table_name: str) -> set[str]:
    """The names of `table_name`'s constraints and indexes, loose ones included. A `NOT NULL`
    has no name, so `not_null_columns_of` covers it."""
    with conn.cursor() as cur:
        cur.execute(
            "SELECT conname FROM pg_constraint "
            "WHERE conrelid = to_regclass(%s) AND contype = ANY(%s)",
            (table_name, _CONSTRAINT_TYPES),
        )
        constraints = {row[0] for row in cur.fetchall()}
        cur.execute(
            "SELECT c.relname FROM pg_index i "
            "JOIN pg_class c ON c.oid = i.indexrelid "
            "WHERE i.indrelid = to_regclass(%s)",
            (table_name,),
        )
        indexes = {row[0] for row in cur.fetchall()}
    return constraints | indexes


def not_null_columns_of(conn, table_name: str) -> set[str]:
    with conn.cursor() as cur:
        cur.execute(
            "SELECT attname FROM pg_attribute "
            "WHERE attrelid = to_regclass(%s) AND attnum > 0 "
            "AND NOT attisdropped AND attnotnull",
            (table_name,),
        )
        return {row[0] for row in cur.fetchall()}


def tables_of(conn) -> set[str]:
    """The tables of the current schema."""
    with conn.cursor() as cur:
        cur.execute(
            "SELECT tablename FROM pg_tables WHERE schemaname = current_schema()"
        )
        return {row[0] for row in cur.fetchall()}
