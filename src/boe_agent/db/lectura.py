"""El conductor de sólo lectura que comparten los informes de `comandos/`.

Capa `db/`: recibe una conexión abierta, comprueba el esquema, consulta y
devuelve filas. **No abre ni cierra la conexión, no aplica ninguna
migración y no escribe nada.** Existe porque `comandos/cobertura.py` y
`comandos/retrasos.py` llevaban la misma secuencia copiada -- exigir,
consultar, leer, deshacer --, y dos copias de un modo de sólo lectura se
comportan igual hasta el día en que una deja la transacción abierta y la
otra no. `comandos/buscar.py` (P3) es el tercero, y el primero que le pasa
parámetros: el texto que busca el usuario.

`comandos/ficha.py` (F1) es el cuarto, y el primero que necesita que varias
consultas compartan una sola instantánea: `leer_varias` abre UNA transacción
`REPEATABLE READ, READ ONLY` para todas ellas, en vez de una por consulta.
`comandos/metricas.py` (A8) la usa también, y le pasa además los dos ajustes
del periodo (`ajustes`), que sólo valen dentro de esa transacción; desde A8b
también `comandos/cobertura.py`, cuando se le pide un periodo.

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

from collections.abc import Mapping, Sequence

import psycopg
from psycopg import sql
from psycopg.pq import TransactionStatus

from boe_agent.db.migraciones import EsquemaIncompleto, exigir_tablas

#: Las funciones de una lista que NO existen, en el orden de la lista; se
#: ejecuta con `leer(..., parametros=(list(firmas),))`. Existe porque
#: `exigir_tablas` sólo mira relaciones (`to_regclass`): una base con todas
#: las tablas y sin las funciones de `0018` fallaría con `UndefinedFunction`
#: a mitad del `SELECT` en vez de decir qué falta. Una sola definición, la
#: que usa `exigir_funciones` (y con ella `buscar`, `ficha` y `metricas`).
CONSULTA_FUNCIONES_AUSENTES = (
    "SELECT f FROM unnest(%s::text[]) WITH ORDINALITY AS u(f, orden)"
    " WHERE to_regprocedure(f) IS NULL ORDER BY orden"
)

#: De qué migración sale cada función de búsqueda, para que el mensaje de
#: un esquema a medias diga qué falta aplicar y no sólo qué falta. Una sola
#: definición, como la consulta de arriba.
MIGRACION_DE_FUNCION = {
    "buscar_entidades(text)": "0018",
    "buscar_convocantes(text)": "0018",
    "buscar_organos(text)": "0018",
    "buscar_convocatorias(text)": "0018",
    "buscar_adjudicatarios(text)": "0024",
    "clave_adjudicatario(text,text)": "0029",
}


#: La función que marca `0029` (no crea tablas: añade columnas a vistas que
#: una base `0028` ya tiene). Una sola definición para `db/ficha.py` y
#: `comandos/metricas.py`.
FUNCION_DE_0029 = "clave_adjudicatario(text,text)"


def nombrar_ausentes(filas: Sequence[tuple]) -> str:
    """Las filas de `CONSULTA_FUNCIONES_AUSENTES`, en su orden, como
    `"<función> (migración NNNN)"` separadas por comas. No toca la base.

    Por qué la migración va con cada función: desde `0024` una base puede
    tener unas funciones de búsqueda y no otras, y "migración 0018" dicho
    de todas a la vez mandaría a aplicar lo que ya está."""
    return ", ".join(f"{fila[0]} (migración {MIGRACION_DE_FUNCION[fila[0]]})" for fila in filas)


def exigir_funciones(
    conn: psycopg.Connection, *, tablas: Sequence[str], firmas: Sequence[str]
) -> None:
    """Lanza `EsquemaIncompleto` nombrando, con su migración, las `firmas`
    que la base no tiene (`"<función> (migración NNNN)"`, en el orden
    recibido). Comprueba antes las `tablas` con `leer`, así que una tabla
    ausente se nombra a ella y no a la función. No escribe nada.

    Transacción: la de `leer`, deshecha al salir.

    Por qué la función de `0029` marca la migración: `0029` no crea tablas,
    añade columnas a vistas que ya existen en una base `0028`, y
    `exigir_tablas` sólo mira relaciones; el primer `SELECT` de una columna
    nueva fallaría con `UndefinedColumn` en vez de decir qué falta aplicar.
    `clave_adjudicatario(text,text)` es lo único que `0029` crea y que
    `to_regprocedure` ve."""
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


def leer_varias(
    conn: psycopg.Connection,
    *,
    tablas: Sequence[str],
    consultas: Mapping[str, tuple[str, Sequence | Mapping | None]],
    ajustes: Mapping[str, str] | None = None,
) -> dict[str, list[tuple]]:
    """Ejecuta `consultas` (nombre -> `(consulta, parametros)`, recorridas
    una sola vez y en su orden con `.items()`) dentro de UNA transacción
    `REPEATABLE READ, READ ONLY` y devuelve `{nombre: filas}`. Comprueba
    `tablas` con `exigir_tablas` dentro de esa misma transacción, antes de
    la primera consulta. No cierra `conn`. No sale a la red.

    `ajustes` (nombre -> valor, p. ej. `{"boe.periodo_desde": "2025-01-01"}`)
    se ponen con `SET LOCAL` justo tras fijar la transacción y antes de
    comprobar ni consultar nada, así que valen para todas las consultas y
    para ninguna después: `SET LOCAL` acaba con la transacción. `SET` no
    admite parámetros, así que el nombre va como identificador y el valor
    como literal de `psycopg.sql`, nunca pegados al texto; quien llama
    construye el valor de un dato ya validado (una `date`), no del texto de
    un usuario. `SET LOCAL` y no `set_config`: `roles_demo.sql` le quita
    `set_config` a los roles de la demo, y un ajuste propio (con punto) se
    pone sin privilegio.

    Lanza `ValueError` si `conn` está en `autocommit` o ya tiene una
    transacción abierta: `SET TRANSACTION` sólo vale como primera sentencia
    de una transacción, y en `autocommit` no hay transacción que fijar.
    Lanza `EsquemaIncompleto` (sin envolverla) si falta alguna tabla.

    Transacción: la abre esta función y la deshace con `rollback()` al
    salir, también cuando lanza -- no cambia nada, así que no confirma nada.

    Por qué: `leer` deshace tras cada consulta, así que N llamadas ven N
    estados. Una ficha son muchas consultas, y si una proyección confirma
    entre dos de ellas, los totales y las compañeras describirían datos
    distintos: una cifra publicada junto a un denominador de otro estado."""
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
