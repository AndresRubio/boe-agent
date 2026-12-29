"""`pg_dump` and `pg_restore` for the tests, run inside the session's container with
`docker exec -i`, so they are the image's version 16 and not the machine's.

`-e NAME` without a value makes `docker exec` take the variable from its own environment,
where `dumps` leaves it, so the password never reaches the command line.
"""

from psycopg.conninfo import conninfo_to_dict, make_conninfo

from boe_agent.db.dumps import Tools

#: The connection variables `dumps` sets in the child's environment.
CONNECTION_VARIABLES = ("PGHOST", "PGPORT", "PGUSER", "PGPASSWORD", "PGDATABASE")

#: The server's address seen from inside the container.
CONTAINER_HOST = "127.0.0.1"
CONTAINER_PORT = "5432"


def translate_to_container(dsn: str) -> str:
    """`dsn` with the container's own host and port: the test's DSN names the port Docker
    publishes on the machine."""
    parts = conninfo_to_dict(dsn)
    parts["host"] = CONTAINER_HOST
    parts["port"] = CONTAINER_PORT
    return make_conninfo("", **parts)


def container_tools(container_id: str) -> Tools:
    """The tools that run inside container `container_id`."""
    prefix = ["docker", "exec", "-i"]
    for variable in CONNECTION_VARIABLES:
        prefix += ["-e", variable]
    return Tools(
        prefix=(*prefix, container_id),
        translate_dsn=translate_to_container,
    )
