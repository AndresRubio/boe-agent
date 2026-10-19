"""Comprobaciones de la copia de puntuación 55442 antes de llamar al modelo (solo lectura)."""
import re, time, psycopg
from boe_agent.dominio.nif import tiene_forma_de_persona_fisica
from boe_agent.pregunta.ejecucion import CONSULTA_COBERTURA

ADMIN = "postgresql://boe:boe_demo_admin@127.0.0.1:55442/boe"
CHAT = "postgresql://boe_demo_chat:boe_demo_chat@127.0.0.1:55442/boe"

with psycopg.connect(ADMIN) as a:
    a.read_only = True
    print("contrato vigentes", a.execute("SELECT count(*) FROM contrato WHERE valid_to IS NULL").fetchone()[0])
    print("concesion vigentes", a.execute("SELECT count(*) FROM concesion WHERE valid_to IS NULL").fetchone()[0])
    print("filas en migracion", a.execute("SELECT count(*) FROM migracion").fetchone()[0])
    nifs = set()
    for q in ("SELECT DISTINCT nif_adjudicatario FROM v_adjudicacion WHERE nif_adjudicatario IS NOT NULL",
              "SELECT DISTINCT nif_beneficiario FROM concesion WHERE nif_beneficiario IS NOT NULL"):
        for (n,) in a.execute(q):
            n2 = re.sub(r"[\s.\-]", "", n.upper())
            if tiene_forma_de_persona_fisica(n2):
                nifs.add(n2)
    print("NIF de persona fisica", len(nifs))

with psycopg.connect(CHAT) as c:
    c.read_only = True
    for k in (1, 2):
        t = time.perf_counter()
        filas = c.execute(CONSULTA_COBERTURA, (["contratos", "subvenciones"],)).fetchall()
        print(f"cobertura pasada {k}: {len(filas)} filas, {time.perf_counter()-t:.2f} s")
    c.rollback()
    try:
        c.execute("SELECT importe FROM concesion LIMIT 1"); print("FALLO: importe legible")
    except psycopg.Error as e:
        print("importe ilegible:", type(e).__name__); c.rollback()
    cols = c.execute("""SELECT table_name, column_name FROM information_schema.columns
        WHERE table_schema='demo_chat' AND data_type IN ('text','character','character varying')""").fetchall()
    print("columnas de texto", len(cols))
    pat = "(" + "|".join(sorted(nifs)) + ")"
    hallados = 0
    for t, col in cols:
        n = c.execute(f'SELECT count(*) FROM demo_chat."{t}" WHERE upper(regexp_replace("{col}", \'[[:space:].-]\', \'\', \'g\')) ~ %s', (pat,)).fetchone()[0]
        if n:
            hallados += n; print("  HALLADO", t, col, n)
    print("filas con NIF de persona fisica visibles al chat:", hallados)
