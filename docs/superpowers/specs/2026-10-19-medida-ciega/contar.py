"""Resumen de las tres pasadas por tramo: puntuaciones, mínimo, máximo, media y aciertos por pregunta."""
import re, sys
from pathlib import Path
OUT = Path(sys.argv[1])
TRAMOS = ["desarrollo", "reservado", "inedito", "inedito2", "inedito3"]
LINEA = re.compile(r"^(\w+): (acierto|fallo) \(intento (\d)")
REPETIDAS = {"i26": "i19", "i29": "i09"}
print("boe-demo-gemma4:27f0f04ff1fd · tres pasadas por tramo · primer intento / con reintento\n")
for t in TRAMOS:
    pasadas = []
    for k in (1, 2, 3):
        texto = (OUT / f"eval-27f0f04ff1fd-{t}-r{k}.txt").read_text(encoding="utf-8")
        filas = {m[1]: (m[2] == "acierto" and m[3] == "1", m[2] == "acierto")
                 for m in map(LINEA.match, texto.splitlines()) if m}
        resumen = re.search(r"^primer intento (\d+)/(\d+) · con reintento (\d+)/(\d+)$", texto, re.M)
        assert resumen, (t, k)
        assert int(resumen[1]) == sum(a for a, _ in filas.values()), (t, k)
        assert int(resumen[3]) == sum(b for _, b in filas.values()), (t, k)
        assert int(resumen[2]) == len(filas), (t, k)
        pasadas.append(filas)
    n = len(pasadas[0])
    assert all(p.keys() == pasadas[0].keys() for p in pasadas)
    for i, nombre in ((0, "primer intento"), (1, "con reintento")):
        v = [sum(f[i] for f in p.values()) for p in pasadas]
        print(f"{t:<11} {nombre:<15} {v[0]:>2} {v[1]:>2} {v[2]:>2} de {n} · mín {min(v)} máx {max(v)}"
              f" media {sum(v)/3:.2f}")
    if t == "inedito3":
        ocho = [q for q in pasadas[0] if q not in REPETIDAS]
        for i, nombre in ((0, "primer intento"), (1, "con reintento")):
            v = [sum(p[q][i] for q in ocho) for p in pasadas]
            print(f"{'  sin i26 e i29':<11} {nombre:<15} {v[0]:>2} {v[1]:>2} {v[2]:>2} de {len(ocho)} ·"
                  f" mín {min(v)} máx {max(v)} media {sum(v)/3:.2f}")
    print("  por pregunta (aciertos de 3, primer intento / con reintento):")
    for q in pasadas[0]:
        a = sum(p[q][0] for p in pasadas); b = sum(p[q][1] for p in pasadas)
        nota = f"  (repite {REPETIDAS[q]})" if t == "inedito3" and q in REPETIDAS else ""
        print(f"    {q}  {a}/3  {b}/3{nota}")
    print()
