"""S9c, diseño §2.3.1: borra en 5433 las versiones cerradas falsas que dejó el
índice viejo (un vigente por anuncio y lote), en una transacción.

Sin argumentos: sólo lee y lista (ningún DELETE). Con `--borrar`: borra los
mismos version_id, comprueba rowcount y hace commit. Aborta si no son 213.

Una fila cerrada r es falsa si:
 (a) está en un lote con más de un adjudicatario en el parseo vigente de L0;
 (b) la cerró una sucesora s del mismo (documento_id, coalesce(lote,'-')) con
     s.valid_from = r.valid_to y otra clave de adjudicatario;
 (c) la clave de r está entre las claves de ese lote en el parseo vigente.
La clave es la de 0029 (`clave_adjudicatario`), aquí en Python porque 0029 aún
no está aplicada en 5433: el nombre si el NIF falta o lleva '*', si no upper(NIF).
"""

import collections
import sys

import psycopg

from boe_agent.db.documentos_integros import ENDPOINT_ANUNCIO, FUENTE_BOE
from boe_agent.parseo import anuncios

DSN = "postgresql://boe:boe@localhost:5433/boe"
ESPERADAS = 213
ANUNCIOS = {"BOE-B-2025-105", "BOE-B-2025-1075", "BOE-B-2025-2696", "BOE-B-2025-6071"}
LOTES = 20
BORRAR = sys.argv[1:] == ["--borrar"]
if sys.argv[1:] not in ([], ["--borrar"]):
    sys.exit("uso: s9c_limpieza.py [--borrar]")


def clave(nif, nombre):
    return nombre if nif is None or "*" in nif else nif.upper()


with psycopg.connect(DSN) as conn:
    conn.read_only = not BORRAR
    docs = [r[0] for r in conn.execute(
        "SELECT DISTINCT documento_id FROM contrato WHERE valid_to IS NOT NULL ORDER BY 1")]

    claves_parseo = {}  # (doc, lote) -> set de claves, sólo lotes con > 1 adjudicatario
    for doc in docs:
        fila = conn.execute(
            "SELECT contenido FROM l0_documentos WHERE fuente = %s AND endpoint = %s"
            " AND documento_id = %s ORDER BY fetched_at DESC LIMIT 1",
            (FUENTE_BOE, ENDPOINT_ANUNCIO, doc)).fetchone()
        if fila is None:
            sys.exit(f"{doc}: sin L0, no se puede decidir; aborto")
        r = anuncios.parsear(fila[0], doc)
        if isinstance(r, anuncios.ContratoEnCuarentena):
            continue
        por_lote = collections.defaultdict(set)
        for c in r:
            por_lote[c.lote or "-"].add(clave(c.nif_adjudicatario, c.adjudicatario_raw))
        n_por_lote = collections.Counter(c.lote or "-" for c in r)
        for lote, n in n_por_lote.items():
            if n > 1:
                claves_parseo[(doc, lote)] = por_lote[lote]

    filas = conn.execute(
        "SELECT version_id, documento_id, coalesce(lote,'-'), nif_adjudicatario,"
        " adjudicatario_raw, valid_from, valid_to FROM contrato"
        " WHERE documento_id = ANY(%s)", ([d for d, _ in claves_parseo] or [""],)).fetchall()
    por_grupo = collections.defaultdict(list)
    for f in filas:
        por_grupo[(f[1], f[2])].append(f)

    falsas, excluidas = collections.Counter(), collections.Counter()
    ids = []
    for (doc, lote), grupo in sorted(por_grupo.items()):
        if (doc, lote) not in claves_parseo:
            continue
        for v, _, _, nif, nombre, desde, hasta in grupo:
            if hasta is None:
                continue
            k = clave(nif, nombre)
            sucesora = any(s[5] == hasta and clave(s[3], s[4]) != k for s in grupo)
            if sucesora and k in claves_parseo[(doc, lote)]:
                ids.append(v)
                falsas[(doc, lote)] += 1
            else:
                excluidas[(doc, lote)] += 1

    print(f"lotes con varios adjudicatarios: {len(claves_parseo)} en "
          f"{len({d for d, _ in claves_parseo})} anuncios")
    for g in sorted(set(falsas) | set(excluidas)):
        print(f"  {g[0]} lote {g[1]}: falsas {falsas[g]}, cerradas que se quedan {excluidas[g]}")
    print(f"total falsas: {len(ids)} (esperadas {ESPERADAS}); "
          f"cerradas que se quedan en esos lotes: {sum(excluidas.values())}")
    if len(ids) != ESPERADAS:
        sys.exit("ABORTO: el total no es el esperado; no se borra nada")
    if {d for d, _ in claves_parseo} != ANUNCIOS or len(claves_parseo) != LOTES \
            or {d for d, _ in falsas} != ANUNCIOS or len(falsas) != LOTES:
        sys.exit("ABORTO: no son exactamente los 4 anuncios y 20 lotes; no se borra nada")
    if not BORRAR:
        print("en seco: nada borrado (repite con --borrar)")
        sys.exit(0)
    with conn.transaction():
        cur = conn.execute(
            "DELETE FROM contrato WHERE version_id = ANY(%s) AND valid_to IS NOT NULL", (ids,))
        if cur.rowcount != ESPERADAS:
            raise SystemExit(f"ABORTO: rowcount {cur.rowcount}; rollback")
    conn.commit()
    print(f"borradas {ESPERADAS} versiones cerradas falsas; commit hecho")
