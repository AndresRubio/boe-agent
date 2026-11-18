"""El conductor de sólo lectura que comparten los informes de `comandos/`:
recibe una conexión abierta, comprueba el esquema, consulta y devuelve filas.

Invariantes:
- No abre ni cierra la conexión, no aplica migraciones y no escribe.
- El esquema se comprueba antes de consultar: lo que falta sale como
  `EsquemaIncompleto` con su nombre, nunca como un `UndefinedTable` a mitad
  del `SELECT`.
- La transacción se deshace siempre al salir, también tras una excepción:
  una conexión `idle in transaction` fija `xmin` y frena el vacuum.

Spec: `docs/superpowers/specs/2026-09-23-unidad-p2-retraso-design.md` §3
(nota de revisión).
"""

from collections.abc import Mapping, Sequence

import psycopg
from psycopg import sql
from psycopg.pq import TransactionStatus

from boe_agent.db.migraciones import EsquemaIncompleto, exigir_tablas

#: Las funciones de una lista que no existen, en el orden de la lista.
#: `exigir_tablas` sólo ve relaciones (`to_regclass`): sin esta consulta, una
#: función ausente saldría como `UndefinedFunction` a mitad del `SELECT`.
CONSULTA_FUNCIONES_AUSENTES = (
    "SELECT f FROM unnest(%s::text[]) WITH ORDINALITY AS u(f, orden)"
    " WHERE to_regprocedure(f) IS NULL ORDER BY orden"
)

#: La migración que crea cada función: con ella, el mensaje de un esquema a
#: medias dice qué falta aplicar.
MIGRACION_DE_FUNCION = {
    "buscar_entidades(text)": "0018",
    "buscar_convocantes(text)": "0018",
    "buscar_organos(text)": "0018",
    "buscar_convocatorias(text)": "0018",
    "buscar_adjudicatarios(text)": "0024",
    "clave_adjudicatario(text,text)": "0029",
}


#: La función por la que se sabe si `0029` está aplicada. `0029` no crea
#: tablas (añade columnas a vistas que ya existen) y `exigir_tablas` sólo ve
#: relaciones: esta función es lo único suyo que `to_regprocedure` ve.
FUNCION_DE_0029 = "clave_adjudicatario(text,text)"


def nombrar_ausentes(filas: Sequence[tuple]) -> str:
    """Las filas de `CONSULTA_FUNCIONES_AUSENTES` como `"<función> (migración
    NNNN)"`, separadas por comas.

    Cada función lleva su migración: desde `0024` una base puede tener unas
    funciones de búsqueda y no otras, y nombrar una sola migración para
    todas mandaría a aplicar lo que ya está."""
    return ", ".join(f"{fila[0]} (migración {MIGRACION_DE_FUNCION[fila[0]]})" for fila in filas)


def exigir_funciones(
    conn: psycopg.Connection, *, tablas: Sequence[str], firmas: Sequence[str]
) -> None:
    """Lanza `EsquemaIncompleto` con las `firmas` que la base no tiene, cada
    una con su migración y en el orden recibido.

    Comprueba antes las `tablas`: si falta una, el error nombra la tabla.

    Transacción: la de `leer`, deshecha al salir."""
    ausentes = leer(
        conn,
        tablas=tablas,
        consulta=CONSULTA_FUNCIONES_AUSENTES,
        parametros=(list(firmas),),
    )
    if ausentes:
        raise EsquemaIncompleto(f"faltan funciones en la base: {nombrar_ausentes(ausentes)}")


def leer(
    conn: psycopg.Connection,
    *,
    tablas: Sequence[str],
    consulta: str,
    parametros: Sequence | None = None,
) -> list[tuple]:
    """Devuelve las filas de `consulta`; `parametros` van a `execute`, nunca
    interpolados en el texto. Si falta alguna de `tablas`, lanza
    `EsquemaIncompleto` antes de ejecutar nada.

    Transacción: la deshace al salir, también tras una excepción."""
    try:
        exigir_tablas(conn, tablas)
        with conn.cursor() as cur:
            cur.execute(consulta, parametros)
            return cur.fetchall()
    finally:
        conn.rollback()


def leer_varias(
    conn: psycopg.Connection,
    *,
    tablas: Sequence[str],
    consultas: Mapping[str, tuple[str, Sequence | Mapping | None]],
    ajustes: Mapping[str, str] | None = None,
) -> dict[str, list[tuple]]:
    """Ejecuta `consultas` (nombre -> `(consulta, parametros)`) en una sola
    transacción `REPEATABLE READ, READ ONLY` y devuelve `{nombre: filas}`.
    Con `leer`, una proyección que confirme entre dos consultas daría una
    cifra de un estado junto a un denominador de otro.

    `ajustes` (nombre -> valor) valen sólo dentro de la transacción. Quien
    llama construye cada valor de un dato ya validado (una `date`), nunca del
    texto de un usuario.

    Lanza `ValueError` si `conn` está en `autocommit` o tiene una transacción
    abierta, y `EsquemaIncompleto` si falta alguna de `tablas`.

    Transacción: la abre y la deshace al salir, también tras una excepción."""
    if conn.autocommit:
        raise ValueError("leer_varias necesita autocommit=False: no hay instantánea que fijar")
    if conn.info.transaction_status != TransactionStatus.IDLE:
        raise ValueError(
            "leer_varias necesita una conexión sin transacción abierta:"
            " SET TRANSACTION sólo vale como primera sentencia"
        )
    try:
        with conn.cursor() as cur:
            cur.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
            # `set_config` no sirve aquí: `despliegue/roles_demo.sql` se lo quita
            # a los roles de la demo, y un ajuste propio (con punto) se pone
            # sin privilegio. `SET` no admite parámetros, así que el nombre va
            # como identificador y el valor como literal.
            for nombre, valor in (ajustes or {}).items():
                cur.execute(
                    sql.SQL("SET LOCAL {} = {}").format(
                        sql.Identifier(*nombre.split(".")), sql.Literal(valor)
                    )
                )
        exigir_tablas(conn, tablas)
        resultados: dict[str, list[tuple]] = {}
        with conn.cursor() as cur:
            for nombre, (consulta, parametros) in consultas.items():
                cur.execute(consulta, parametros)
                resultados[nombre] = cur.fetchall()
        return resultados
    finally:
        conn.rollback()
