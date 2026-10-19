"""Cada referencia de inedito4, dos veces como boe_demo_chat en 55442, cada una en su transacción de sólo lectura."""
import csv, sys, time, psycopg
CHAT = "postgresql://boe_demo_chat:boe_demo_chat@127.0.0.1:55442/boe"
filas = list(csv.DictReader(open(sys.argv[1], encoding="utf-8")))
def leer(sql):
    with psycopg.connect(CHAT) as c:
        c.read_only = True
        t = time.perf_counter(); r = c.execute(sql).fetchall(); return r, time.perf_counter() - t
mal = 0
for f in filas:
    if not f["sql_referencia"]:
        print(f["id"], "sin respuesta"); continue
    r1, t1 = leer(f["sql_referencia"]); r2, t2 = leer(f["sql_referencia"])
    ok = r1 == r2 and len(r1) > 0
    mal += not ok
    print(f["id"], "iguales" if r1 == r2 else "DISTINTAS", len(r1), "filas", f"{max(t1,t2):.2f} s", r1)
print("fallos", mal)
