"""Sorteo de la muestra de etiquetas de P4 (`ruta_concesion`).

**Existe para que la muestra versionada tenga procedencia reproducible.**
`src/boe_agent/datos/ruta_concesion_etiquetas.csv` es lo que esto escribe;
con la misma semilla y el mismo almacén sale el mismo fichero (C2).

No se ejecuta al importarse, `pytest` no lo recoge y no es un punto de
entrada de `src/`:

```
BOE_AGENT_DSN=... uv run python tests/fixtures/muestrear_ruta_concesion.py [ruta.csv]
```

Sólo lee: la transacción se deshace siempre. Imprime la cuenta por estrato
en stdout y, en stderr, los títulos con tratamiento honorífico (`D.`,
`DOÑA`...), que pueden nombrar a una persona y hay que mirar antes de
comitear el fichero.
"""

from __future__ import annotations

import csv
import json
import re
import sys
from pathlib import Path

SEMILLA = "p4-2026-09-23"
CUOTAS = {"ESTADO": 60, "AUTONOMICA": 60, "LOCAL": 60, "OTROS": 20}
CABECERA = (
    "id_convocatoria",
    "nivel1",
    "convocatoria",
    "ruta_concesion",
    "etiquetador",
    "fecha_etiqueta",
    "nota",
)
#: `D.`/`Dña.` con punto y `Don`/`Doña` como palabra, en cualquier caja. La forma
#: `D` sin punto se retiró tras la primera pasada real: marcaba `I+D` y `R.D.`;
#: y `\b` se cambió por "ni letra ni punto delante" porque `R.D.` seguía
#: casando por su segunda `D.`.
HONORIFICO = re.compile(r"(?<![\w.])(D\.|D[ñn]a\.?|Don|Do[ñn]a)\s", re.IGNORECASE)

RAIZ = Path(__file__).resolve().parents[2]
RUTA_POR_DEFECTO = RAIZ / "src" / "boe_agent" / "datos" / "ruta_concesion_etiquetas.csv"

_CONSULTA = """
WITH convocatorias AS (
    SELECT DISTINCT id_convocatoria, nivel1, convocatoria
    FROM concesion
    WHERE valid_to IS NULL AND nivel1 = ANY(%(estratos)s)
), ordenadas AS (
    SELECT id_convocatoria, nivel1, convocatoria,
           md5(id_convocatoria::text || ':' || %(semilla)s) AS huella,
           row_number() OVER (
               PARTITION BY nivel1
               ORDER BY md5(id_convocatoria::text || ':' || %(semilla)s), id_convocatoria
           ) AS puesto
    FROM convocatorias
)
SELECT id_convocatoria, nivel1, convocatoria
FROM ordenadas
WHERE puesto <= (%(cuotas)s::jsonb ->> nivel1)::int
ORDER BY array_position(%(estratos)s, nivel1), huella, id_convocatoria
"""


def muestrear(
    conn, *, semilla: str = SEMILLA, cuotas: dict[str, int] = CUOTAS
) -> list[tuple[int, str, str]]:
    """Sortea, por estrato `nivel1`, `cuotas[nivel1]` convocatorias vigentes
    (`valid_to IS NULL`) ordenadas por `md5(id || ':' || semilla)`.

    Devuelve `(id_convocatoria, nivel1, convocatoria)` en el orden de
    `cuotas` y, dentro de cada estrato, por la huella. Un estrato con menos
    convocatorias que su cuota devuelve las que tiene (en enero, OTROS
    tiene exactamente 20). La semilla va como parámetro, nunca interpolada.
    """
    estratos = list(cuotas)
    with conn.cursor() as cur:
        cur.execute(
            _CONSULTA,
            {"estratos": estratos, "semilla": semilla, "cuotas": json.dumps(cuotas)},
        )
        return [tuple(f) for f in cur.fetchall()]


def senalar_honorificos(filas) -> list[tuple]:
    """Las filas cuyo título lleva un tratamiento (`D.`, `Dña`, `DON`,
    `DOÑA`) como palabra suelta: posible persona física."""
    return [f for f in filas if HONORIFICO.search(f[2])]


def escribir_csv(filas, ruta: Path) -> None:
    """Escribe la cabecera y las filas con las cuatro columnas de etiqueta
    vacías, en UTF-8 y con saltos `\\n`."""
    ruta = Path(ruta)
    ruta.parent.mkdir(parents=True, exist_ok=True)
    with ruta.open("w", encoding="utf-8", newline="") as f:
        escritor = csv.writer(f, lineterminator="\n")
        escritor.writerow(CABECERA)
        for id_convocatoria, nivel1, convocatoria in filas:
            escritor.writerow((id_convocatoria, nivel1, convocatoria, "", "", "", ""))


def main(argv: list[str]) -> int:
    from boe_agent.db.conexion import conectar

    ruta = Path(argv[1]) if len(argv) > 1 else RUTA_POR_DEFECTO
    conn = conectar()
    try:
        filas = muestrear(conn)
    finally:
        conn.rollback()
        conn.close()
    escribir_csv(filas, ruta)
    for estrato in CUOTAS:
        print(f"{estrato}: {sum(1 for f in filas if f[1] == estrato)}")
    print(f"total: {len(filas)} -> {ruta}")
    for fila in senalar_honorificos(filas):
        print(f"honorífico: {fila[0]} {fila[2]}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
