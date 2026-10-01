"""S9d, diseño §2.2.2: borra en 5433 la fila cerrada que dejó la lectura vieja de
BOE-B-2025-385 (el segundo adjudicatario archivado como lote 2), en una transacción.

Sin argumentos: sólo lee y lista. Con `--borrar`: borra esa fila, comprueba
rowcount y hace commit. Aborta si no es exactamente una fila, si sigue habiendo
una fila vigente en el lote 2, o si el lote 1 no tiene ya sus dos adjudicatarios.
Se corre **después** de `proyeccion_boe` con `anuncios_l1/6`.
"""

import sys
from decimal import Decimal

import psycopg

DSN = "postgresql://boe:boe@localhost:5433/boe"
DOC = "BOE-B-2025-385"
BORRAR = sys.argv[1:] == ["--borrar"]
if sys.argv[1:] not in ([], ["--borrar"]):
    sys.exit("uso: s9d_borra_385.py [--borrar]")

with psycopg.connect(DSN) as conn:
    conn.read_only = not BORRAR
    filas = conn.execute(
        "SELECT version_id, lote, nif_adjudicatario, importe_adjudicacion, valid_from, valid_to,"
        " parser_version FROM contrato WHERE documento_id = %s ORDER BY lote, valid_from",
        (DOC,)).fetchall()
    for f in filas:
        print(" ", f)
    cerradas_2 = [f for f in filas if f[1] == "2" and f[5] is not None]
    vigentes_2 = [f for f in filas if f[1] == "2" and f[5] is None]
    vigentes_1 = sorted(f[2] for f in filas if f[1] == "1" and f[5] is None)
    print(f"cerradas en el lote 2: {len(cerradas_2)}; vigentes en el lote 2: {len(vigentes_2)};"
          f" vigentes en el lote 1: {vigentes_1}")
    if len(cerradas_2) != 1 or vigentes_2 or vigentes_1 != ["A81608077", "B78891421"]:
        sys.exit("ABORTO: no es el estado esperado tras reproyectar con /6; no se borra nada")
    _, _, nif, importe, _, _, version = cerradas_2[0]
    if nif != "A81608077" or importe != Decimal("2017174.00") or version == "anuncios_l1/6":
        sys.exit(f"ABORTO: la fila cerrada no es la esperada ({nif}, {importe}, {version}); no se borra nada")
    if not BORRAR:
        print("en seco: nada borrado (repite con --borrar)")
        sys.exit(0)
    with conn.transaction():
        cur = conn.execute(
            "DELETE FROM contrato WHERE version_id = %s AND documento_id = %s AND lote = '2'"
            " AND valid_to IS NOT NULL", (cerradas_2[0][0], DOC))
        if cur.rowcount != 1:
            raise SystemExit(f"ABORTO: rowcount {cur.rowcount}; rollback")
    conn.commit()
    print(f"borrada 1 fila cerrada (version_id {cerradas_2[0][0]}); commit hecho")
