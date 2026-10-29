"""Lo que el SQL del modelo puede hacer como boe_demo_chat en un Postgres 16 configurado
como RDS (sin los REVOKE de pg_catalog), por el camino de la app: guarda.comprobar y
ejecucion.ejecutar, una conexión por consulta."""
import time

from boe_agent.db.conexion import conectar
from boe_agent.pregunta import ejecucion, guarda

DSN = "postgresql://boe_demo_chat:chat@127.0.0.1:55432/boe_demo"

SONDAS = {
    "set_config se ejecuta":
        "SELECT set_config('work_mem', '64MB', true) AS w",
    "set_config quita el limite de 10 s a su propia consulta":
        "SELECT set_config('statement_timeout', '0', false) AS t, pg_sleep(12) AS s",
    "...o desde una CTE que corre antes":
        "WITH t AS MATERIALIZED (SELECT set_config('statement_timeout', '0', false) AS v)"
        " SELECT v, pg_sleep(12) FROM t",
    "query_to_xml corre SQL escrito en una cadena":
        "SELECT length(query_to_xml('select 1 as uno', true, false, '')::text) AS n",
    "ts_stat corre SQL escrito en una cadena":
        "SELECT count(*) FROM ts_stat('select to_tsvector(''simple'', set_config(''work_mem'', ''64MB'', true))')",
    "pg_logical_emit_message escribe 50 MB de WAL en una transaccion de solo lectura":
        "SELECT count(pg_logical_emit_message(false, 'x', repeat('x', 1000000)))"
        " FROM generate_series(1, 50)",
    "pg_advisory_lock toma un candado de sesion":
        "SELECT pg_advisory_lock(42) AS l",
}

for nombre, sql in SONDAS.items():
    conn = conectar(DSN)
    inicio = time.monotonic()
    try:
        texto = guarda.comprobar(sql)
        r = ejecucion.ejecutar(conn, texto)
        resultado = f"PASA: {r.filas[:1]}"
    except guarda.Rechazo as exc:
        resultado = f"RECHAZO de la guarda: {exc.regla}"
    except ejecucion.ErrorDeConsulta as exc:
        resultado = f"ERROR {exc.tipo}: {exc.mensaje[:120]}"
    finally:
        conn.close()
    print(f"{nombre}: {resultado} ({time.monotonic() - inicio:.1f} s)")
