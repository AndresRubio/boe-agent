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

Con `--prueba` sortea en su lugar el conjunto de prueba de P5: el mismo
sorteo, con la semilla y las cuotas de P5, excluyendo las 200
convocatorias ya etiquetadas como desarrollo.

```
BOE_AGENT_DSN=... uv run python tests/fixtures/muestrear_ruta_concesion.py --prueba [ruta.csv]
```

Con `--febrero` sortea el conjunto de prueba de P5c: la semilla y las cuotas
de febrero, sólo convocatorias con una concesión vigente fechada entre el
2025-02-01 y el 2025-02-28 (`fecha_concesion`), y excluyendo los ids de los
dos ficheros de enero (desarrollo y prueba de P5). Es excluyente con
`--prueba`: sale con error si se pasan las dos.

```
BOE_AGENT_DSN=... uv run python tests/fixtures/muestrear_ruta_concesion.py --febrero [ruta.csv]
```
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

SEMILLA_PRUEBA = "p5-prueba-2026-09-24"
#: P5 (DP5-1): todo ESTADO que queda en enero tras las 200 de desarrollo (54),
#: 60 AUTONOMICA, 60 LOCAL; OTROS no tiene ninguna libre.
CUOTAS_PRUEBA = {"ESTADO": 54, "AUTONOMICA": 60, "LOCAL": 60, "OTROS": 0}
RUTA_PRUEBA = RAIZ / "src" / "boe_agent" / "datos" / "ruta_concesion_prueba.csv"

SEMILLA_FEBRERO = "p5c-febrero-2026-09-28"
#: P5c (DP5c-2): 60 por estrato de ESTADO, AUTONOMICA y LOCAL, y los 17 OTROS
#: que hay en febrero fuera de los dos ficheros de enero.
CUOTAS_FEBRERO = {"ESTADO": 60, "AUTONOMICA": 60, "LOCAL": 60, "OTROS": 17}
#: Ventana de `fecha_concesion` (DP5c-1), ambos extremos incluidos.
VENTANA_FEBRERO = ("2025-02-01", "2025-02-28")
RUTA_FEBRERO = RAIZ / "src" / "boe_agent" / "datos" / "ruta_concesion_prueba_febrero.csv"

_CONSULTA = """
WITH convocatorias AS (
    SELECT DISTINCT id_convocatoria, nivel1, convocatoria
    FROM concesion
    WHERE valid_to IS NULL AND nivel1 = ANY(%(estratos)s)
      AND NOT (id_convocatoria = ANY(%(excluir)s::bigint[]))
      AND (%(desde)s::date IS NULL
           OR fecha_concesion BETWEEN %(desde)s::date AND %(hasta)s::date)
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
    conn, *, semilla: str = SEMILLA, cuotas: dict[str, int] = CUOTAS,
    excluir: tuple[int, ...] = (), ventana: tuple[str, str] | None = None,
) -> list[tuple[int, str, str]]:
    """Sortea, por estrato `nivel1`, `cuotas[nivel1]` convocatorias vigentes
    (`valid_to IS NULL`) ordenadas por `md5(id || ':' || semilla)`.

    Devuelve `(id_convocatoria, nivel1, convocatoria)` en el orden de
    `cuotas` y, dentro de cada estrato, por la huella. Un estrato con menos
    convocatorias que su cuota devuelve las que tiene (en enero, OTROS
    tiene exactamente 20). La semilla va como parámetro, nunca interpolada.

    `excluir`: ids que no pueden salir (P5: las 200 de desarrollo). Vacío
    por defecto: el sorteo de P4 no cambia.

    `ventana`: `(desde, hasta)` ISO sobre `fecha_concesion`, extremos incluidos
    (P5c: febrero de 2025). `None` por defecto: la consulta recibe `desde` y
    `hasta` nulos y el filtro no actúa, así que P4 y P5, sobre los mismos
    datos, sortean lo mismo que antes. Por qué: P5c necesita otra población sin cambiar el sorteo de las
    dos anteriores; las fechas van como parámetros, nunca interpoladas.
    """
    estratos = list(cuotas)
    with conn.cursor() as cur:
        cur.execute(
            _CONSULTA,
            {"estratos": estratos, "semilla": semilla, "cuotas": json.dumps(cuotas),
             "excluir": list(excluir),
             "desde": ventana[0] if ventana else None,
             "hasta": ventana[1] if ventana else None},
        )
        return [tuple(f) for f in cur.fetchall()]


def _ruta_ya_etiquetada(ruta: Path) -> bool:
    """True si `ruta` existe y alguna de sus filas ya lleva `ruta_concesion`.

    Por qué (MINOR 7 de la revisión final de P5): `--prueba` sin ruta explícita
    escribe el sorteo sin etiquetar sobre el conjunto de prueba fijado de P5;
    el fichero de desarrollo de P4 corre el mismo riesgo con su ruta por
    defecto. Un fichero ausente no está etiquetado -- es el primer sorteo."""
    if not ruta.exists():
        return False
    with ruta.open(encoding="utf-8", newline="") as f:
        return any((fila.get("ruta_concesion") or "").strip() for fila in csv.DictReader(f))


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
    from boe_agent.dominio.ruta_concesion import cargar_etiquetas, cargar_prueba

    argumentos = [a for a in argv[1:] if a not in ("--prueba", "--febrero")]
    prueba = "--prueba" in argv[1:]
    febrero = "--febrero" in argv[1:]
    if prueba and febrero:
        print("--febrero y --prueba son excluyentes: cada uno es un sorteo distinto",
              file=sys.stderr)
        return 2
    ventana = None
    if febrero:
        semilla, cuotas, ventana = SEMILLA_FEBRERO, CUOTAS_FEBRERO, VENTANA_FEBRERO
        # Ni un id de enero puede volver a salir: ni los de desarrollo ni los de prueba.
        excluir = tuple(sorted(
            {e.id_convocatoria for e in cargar_etiquetas()}
            | {e.id_convocatoria for e in cargar_prueba()}
        ))
        destino = RUTA_FEBRERO
    elif prueba:
        semilla, cuotas = SEMILLA_PRUEBA, CUOTAS_PRUEBA
        excluir = tuple(e.id_convocatoria for e in cargar_etiquetas())
        destino = RUTA_PRUEBA
    else:
        semilla, cuotas, excluir, destino = SEMILLA, CUOTAS, (), RUTA_POR_DEFECTO
    ruta = Path(argumentos[0]) if argumentos else destino
    if _ruta_ya_etiquetada(ruta):
        print(
            f"{ruta} ya tiene etiquetas: no se sobrescribe con un sorteo sin etiquetar",
            file=sys.stderr,
        )
        return 1
    conn = conectar()
    try:
        filas = muestrear(
            conn, semilla=semilla, cuotas=cuotas, excluir=excluir, ventana=ventana
        )
    finally:
        conn.rollback()
        conn.close()
    escribir_csv(filas, ruta)
    for estrato in cuotas:
        print(f"{estrato}: {sum(1 for f in filas if f[1] == estrato)}")
    print(f"total: {len(filas)} -> {ruta}")
    for fila in senalar_honorificos(filas):
        print(f"honorífico: {fila[0]} {fila[2]}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
