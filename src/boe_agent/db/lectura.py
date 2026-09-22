"""El conductor de sólo lectura que comparten los informes de `comandos/`.

Capa `db/`: recibe una conexión abierta, comprueba el esquema, consulta y
devuelve filas. **No abre ni cierra la conexión, no aplica ninguna
migración y no escribe nada.** Existe porque `comandos/cobertura.py` y
`comandos/retrasos.py` llevaban la misma secuencia copiada -- exigir,
consultar, leer, deshacer --, y dos copias de un modo de sólo lectura se
comportan igual hasta el día en que una deja la transacción abierta y la
otra no. `comandos/buscar.py` (P3) es el tercero, y el primero que le pasa
parámetros: el texto que busca el usuario.

Invariantes:
- El esquema se comprueba ANTES de consultar: un esquema a medias sale como
  `EsquemaIncompleto` nombrando lo que falta, nunca como un `UndefinedTable`
  a mitad del `SELECT`.
- La transacción que abre la primera consulta se deshace siempre al salir,
  también cuando lanza: quien sólo lee no confirma nada, y una conexión
  `idle in transaction` fija `xmin` y frena el vacuum.
- No importa nada de `comandos/` (nada lo hace).

Spec: `docs/superpowers/specs/2026-09-23-unidad-p2-retraso-design.md` §3
(nota de revisión).
"""

from collections.abc import Sequence

import psycopg

from boe_agent.db.migraciones import exigir_tablas


def leer(
    conn: psycopg.Connection,
    *,
    tablas: Sequence[str],
    consulta: str,
    parametros: Sequence | None = None,
) -> list[tuple]:
    """Comprueba con `exigir_tablas` que `tablas` existen, ejecuta
    `consulta` con `parametros` (si los hay, como parámetros de `execute`,
    nunca interpolados en el texto) y devuelve todas sus filas. Lanza
    `EsquemaIncompleto` (sin envolverla) si falta alguna tabla, antes de
    ejecutar nada. No cierra `conn`. No sale a la red.

    Transacción: la abre la primera sentencia y se deshace con `rollback()`
    al salir, también cuando lanza -- esta función no cambia nada, así que
    no hay nada que confirmar.

    Por qué: un informe de sólo lectura que encuentra la base a medias sólo
    tiene dos salidas honestas, contestar sobre lo que hay o decir qué falta
    y parar; qué hacer con la segunda (mensaje, código de salida) es del
    punto de entrada, que es quien sabe a quién se lo dice."""
    try:
        exigir_tablas(conn, tablas)
        with conn.cursor() as cur:
            cur.execute(consulta, parametros)
            return cur.fetchall()
    finally:
        conn.rollback()
