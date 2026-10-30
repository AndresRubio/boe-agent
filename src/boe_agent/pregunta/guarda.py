"""La comprobación previa del SQL del modelo (diseño de la demo §5.1, 4).

Capa `pregunta/`, pura. Casi todo lo que mira es una cortesía que da un mensaje
claro, no la guarda: la guarda es el rol `boe_demo_chat` (§3), y lo que el modelo
escribe corre siempre como sentencia preparada, que no admite dos órdenes. Por eso
aquí no se analiza SQL: un `;` dentro de un literal también se rechaza, y una CTE
que escribe pasa (la para el rol).

La excepción son las funciones de `FUNCIONES_VETADAS` (diseño 2026-10-29-demo-aws-rds
§6): en RDS el administrador no es superusuario y los REVOKE de `roles_demo.sql` sobre
`pg_catalog` no se aplican (medido el 2026-10-29), así que para ellas esta comprobación
es la guarda. En el Docker del Mac el REVOKE sigue debajo."""

import re

#: Las funciones que el SQL del modelo no puede nombrar en ninguna parte de su texto: las
#: 29 de `pg_catalog` que `roles_demo.sql` le quita a PUBLIC y las dos que corren SQL
#: escrito en una cadena sin que el fichero las quite. `tests/db/test_guarda_sin_revokes.py`
#: comprueba que la lista cubre todo lo que el fichero revoca.
FUNCIONES_VETADAS = (
    "set_config", "pg_terminate_backend", "pg_cancel_backend", "pg_logical_emit_message",
    "cursor_to_xml", "cursor_to_xmlschema", "database_to_xml", "database_to_xml_and_xmlschema",
    "database_to_xmlschema", "query_to_xml", "query_to_xml_and_xmlschema", "query_to_xmlschema",
    "schema_to_xml", "schema_to_xml_and_xmlschema", "schema_to_xmlschema", "table_to_xml",
    "table_to_xml_and_xmlschema", "table_to_xmlschema",
    "pg_advisory_lock", "pg_advisory_lock_shared", "pg_advisory_unlock",
    "pg_advisory_unlock_all", "pg_advisory_unlock_shared", "pg_advisory_xact_lock",
    "pg_advisory_xact_lock_shared", "pg_try_advisory_lock", "pg_try_advisory_lock_shared",
    "pg_try_advisory_xact_lock", "pg_try_advisory_xact_lock_shared",
    "ts_stat", "ts_rewrite",
)

_COMENTARIO = re.compile(r"\A\s*(?:--[^\n]*(?:\n|\Z)|/\*.*?\*/)", re.S)
_INICIO = re.compile(r"\A(?:(?:select|with)\b|\()", re.I)
#: Lo que PostgreSQL deja dentro de un nombre sin comillas: una vetada sólo cuenta si no
#: es parte de otro nombre (`set_configuracion` pasa). Con comillas o con esquema delante
#: también cuenta: ni `"` ni `.` son de esta clase. Por qué sin `$`, que PostgreSQL deja
#: dentro de un nombre: junto a uno vetado es el de una cadena entre dólares
#: (`$a$set_config$a$`), y un nombre como `set_config$x` no lo necesita ninguna pregunta.
_LETRA_DE_NOMBRE = r"[A-Za-z0-9_]"
_VETADA = re.compile(
    rf"(?<!{_LETRA_DE_NOMBRE})({'|'.join(FUNCIONES_VETADAS)})(?!{_LETRA_DE_NOMBRE})", re.I)
#: `U&"…"` y `U&'…'` deletrean con escapes cualquier nombre o cadena: `U&"\0073et_config"`.
_UNICODE = re.compile(rf"(?<!{_LETRA_DE_NOMBRE})u&[\"']", re.I)


class Rechazo(Exception):
    """Una consulta que la comprobación previa no deja pasar; `regla` dice cuál."""

    def __init__(self, regla: str):
        super().__init__(regla)
        self.regla = regla


def comprobar(sql: str) -> str:
    """`sql` sin los comentarios ni espacios del principio y sin un `;`
    final, si es una sola sentencia que empieza por `SELECT`, `WITH` o `(`.
    Si no, o si nombra una función de `FUNCIONES_VETADAS` o escribe con `U&`,
    lanza `Rechazo`."""
    texto = sql
    while (m := _COMENTARIO.match(texto)):
        texto = texto[m.end():]
    texto = texto.strip()
    if texto.endswith(";"):
        texto = texto[:-1].rstrip()
    if not texto:
        raise Rechazo("la consulta está vacía")
    if ";" in texto:
        raise Rechazo("más de una sentencia")
    if not _INICIO.match(texto):
        raise Rechazo("no empieza por SELECT, WITH ni (")
    if _UNICODE.search(texto):
        raise Rechazo("escribe un nombre o una cadena con U&, que puede deletrear cualquier función")
    if (vetada := _VETADA.search(texto)):
        raise Rechazo(f"nombra {vetada.group(1).lower()}, una función que la demo no deja usar")
    return texto
