"""Punto de entrada de sólo lectura que imprime `v_retraso_publicacion`.

Capa `comandos/`: abre la conexión y la cierra. **No aplica ninguna
migración** -- el cuarto modo de sólo lectura del proyecto, junto a
`barrido --completitud`, `comandos/conciliacion.py` y
`comandos/cobertura.py`. Aplicar migraciones congela sus checksums,
comentarios incluidos, para siempre; ese gesto se reserva al propietario,
no a quien sólo quiere leer una cifra.

Invariantes:
- Cada mes de concesión sale con sus cuatro retrasos (min, p50, p90, max)
  en días, **y siempre con su horizonte de truncación y su
  `[barridas/días del mes ventanas barridas]` en la misma línea**: un p90
  sin el horizonte contra el que se midió no es una cifra que se pueda
  leer. Si el p90 alcanza el horizonte, la línea lo dice (`p90 CENSURADO`).
- Ningún porcentaje: la vista sirve días y cuentas, y aquí no se divide
  nada.
- Sale siempre con 0, **salvo cuando el esquema está a medias (sale con
  2)**, nombrando lo que falta.

Spec: `docs/superpowers/specs/2026-09-23-unidad-p2-retraso-design.md` §3.4.
"""

from boe_agent.db.conexion import conectar
from boe_agent.db.lectura import leer
from boe_agent.db.migraciones import EsquemaIncompleto

#: La vista, la vista de ventanas que ella lee y las dos tablas base -- el
#: grano es la tabla, por el mismo motivo que `comandos/cobertura.py` da.
TABLAS_EXIGIDAS = (
    "v_retraso_publicacion",
    "v_ventanas_barridas",  # revisión de P2: `v_retraso_publicacion` la une
    "concesion",
    "l0_paginas",
)

CONSULTA = "SELECT * FROM v_retraso_publicacion ORDER BY mes"


def leer_retrasos(conn) -> list[tuple]:
    """Las filas de `v_retraso_publicacion` por mes. Lanza `EsquemaIncompleto`
    (sin envolverla) si falta una tabla. No cierra `conn`."""
    return leer(conn, tablas=TABLAS_EXIGIDAS, consulta=CONSULTA)


def lineas_retrasos(filas) -> list[str]:
    """Una línea por mes de concesión con sus retrasos, su horizonte y sus
    ventanas barridas. Pura: no toca la base y no sale a la red.

    Por qué: el horizonte va en la línea y no en una nota aparte porque un
    cuantil de retraso sin la ventana de observación que lo trunca se lee
    como un hecho completo cuando no lo es. Un mes con cero concesiones no
    puede llegar aquí: la vista agrupa filas vigentes de `concesion`, y un
    mes sin ninguna no forma grupo."""
    salida = []
    for (
        mes,
        concesiones,
        retraso_min,
        retraso_p50,
        retraso_p90,
        retraso_max,
        ventanas_barridas,
        dias_del_mes,
        horizonte_dias,
        p90_censurado,
    ) in filas:
        horizonte = (
            "horizonte sin ventanas barridas"
            if horizonte_dias is None
            else f"horizonte {horizonte_dias} días"
        )
        linea = (
            f"{mes}: {concesiones} concesiones, retraso min {retraso_min}"
            f" · p50 {retraso_p50} · p90 {retraso_p90} · max {retraso_max} días;"
            f" {horizonte} [{ventanas_barridas}/{dias_del_mes} ventanas barridas]"
        )
        if p90_censurado:
            linea += " · p90 CENSURADO"
        salida.append(linea)
    return salida


def _informar(filas) -> None:
    """Imprime `lineas_retrasos(filas)`. No toca la base."""
    for linea in lineas_retrasos(filas):
        print(linea)


def _main() -> None:
    """Lee `v_retraso_publicacion` de la base configurada en `BOE_AGENT_DSN`
    e imprime cada mes. **No aplica ninguna migración y no escribe nada**:
    lo que necesita del esquema lo comprueba `db.lectura.leer`, y si falta
    algo lo nombra y sale con 2. Cierra siempre la conexión. No sale a la
    red.

    Transacción: la deshace `leer` con `rollback()` -- este comando no
    confirma nada porque no cambia nada.

    Por qué: aplicar migraciones congela sus checksums para siempre, y ese
    gesto se reserva al propietario, no a quien sólo quiere leer una cifra."""
    import sys

    conn = conectar()
    try:
        filas = leer_retrasos(conn)
    except EsquemaIncompleto as exc:
        print(f"no se pueden leer los retrasos: {exc}", file=sys.stderr)
        raise SystemExit(2) from exc
    finally:
        conn.close()

    _informar(filas)


if __name__ == "__main__":
    _main()
