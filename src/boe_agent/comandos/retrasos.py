"""Punto de entrada de sólo lectura que imprime `v_retraso_publicacion`, el
retraso por convocante de `v_retraso_convocante` y sus compañeras.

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
- Tras los meses, una sección por mes con el retraso por convocante (A6,
  DA6-3): su cabecera dice cuántas concesiones del mes tienen convocante
  (`n/N`), el horizonte del mes y sus ventanas barridas; cada fila lleva su
  `p90_censurado` (`sí`, `no`, `-` sin ventana barrida). Las filas van por
  concesiones de mayor a menor y luego por `convocante_id`: por tamaño,
  nunca por retraso. Como mucho `MAXIMO_FILAS`; si se corta, un pie dice
  cuántas faltan y una línea empareja las concesiones mostradas con las del
  mes que tienen convocante. **Ningún retraso se compara con un plazo
  legal**: ningún fichero del repositorio lo cita (A6b, del dueño).
- Al final, `compañeras [concesiones]:` con todas las filas de ese libro de
  `v_cobertura` sin ventana, en la forma de `comandos/metricas.py`. Son de
  todo lo cargado: este comando no toma periodo.
- Ningún porcentaje en una línea de retraso: la vista sirve días y cuentas.
  Los dos que salen son pares con su población (las filas mostradas, las
  compañeras).
- Sale siempre con 0, **salvo cuando el esquema está a medias (sale con
  2)**, nombrando lo que falta.

Spec: `docs/superpowers/specs/2026-09-23-unidad-p2-retraso-design.md` §3.4;
`docs/superpowers/specs/2026-10-19-unidad-a6-retraso-por-convocante-design.md`.
"""

from typing import NamedTuple

# `comandos/metricas.py`: los ayudantes puros de un comando hermano
# (AGENTS.md): la consulta de las compañeras y su bloque, con el mismo texto
# que el informe de métricas.
from boe_agent.comandos.metricas import CONSULTA_COMPANERAS, lineas_companeras
from boe_agent.db.conexion import conectar
from boe_agent.db.entidades import Cuota
from boe_agent.db.lectura import leer_varias
from boe_agent.db.migraciones import EsquemaIncompleto

#: Las relaciones que las consultas nombran, `v_ventanas_barridas` y las
#: tablas base de los retrasos -- el grano es la tabla, por el mismo motivo
#: que `comandos/cobertura.py` da. No están `v_concesion_rollup` ni lo que
#: lee `v_cobertura`: una vista no existe sin ellas, y esta lista es también
#: la de los permisos del rol de las páginas (`RELACIONES_PAGINAS`).
TABLAS_EXIGIDAS = (
    "v_retraso_publicacion",
    "v_ventanas_barridas",  # revisión de P2: `v_retraso_publicacion` la une
    "v_retraso_convocante",  # A6 (`0038`)
    "v_cobertura",  # A6: las compañeras
    "concesion",
    "l0_paginas",
    "convocante",
    "convocante_grafia",
)

CONSULTA = "SELECT * FROM v_retraso_publicacion ORDER BY mes"

#: El retraso por convocante con los tres niveles de su nombre, en el orden
#: de las secciones: por tamaño y, a igual tamaño, por id (DA6-3).
CONSULTA_POR_CONVOCANTE = (
    "SELECT r.mes, r.convocante_id, c.nivel1, c.nivel2, c.nivel3, r.concesiones,"
    " r.retraso_min, r.retraso_p50, r.retraso_p90, r.retraso_max, r.horizonte_dias,"
    " r.p90_censurado"
    " FROM v_retraso_convocante r JOIN convocante c ON c.id = r.convocante_id"
    " ORDER BY r.mes, r.concesiones DESC, r.convocante_id"
)

#: Las filas por convocante que cada sección imprime, como `metricas`.
MAXIMO_FILAS = 20

#: La etiqueta de la cuota que acompaña a un mes recortado, escrita una vez:
#: `web/forma.py` la lista entre las neutras (RV-6), y una copia a mano
#: dejaría de casar si `MAXIMO_FILAS` cambiara.
ETIQUETA_RECORTE = f"concesiones en las {MAXIMO_FILAS} filas"

COLUMNAS_POR_CONVOCANTE = (
    "convocante_id", "convocante", "concesiones", "retraso_min", "retraso_p50",
    "retraso_p90", "retraso_max", "p90_censurado",
)


class Lectura(NamedTuple):
    """Lo que el informe lee, de una misma instantánea: las filas de
    `v_retraso_publicacion`, las de `CONSULTA_POR_CONVOCANTE` y las
    compañeras sin ventana (`CONSULTA_COMPANERAS`)."""

    meses: list[tuple]
    por_convocante: list[tuple]
    companeras: list[tuple]


def leer_retrasos(conn) -> Lectura:
    """Los meses, el retraso por convocante y las compañeras, en UNA
    transacción de sólo lectura (`leer_varias`), que antes de la primera
    consulta comprueba `TABLAS_EXIGIDAS`. Lanza `EsquemaIncompleto` (sin
    envolverla) si falta una tabla; una base sin `0038` la nombra con su
    migración. No cierra `conn`.

    Por qué una sola: la cabecera de cada sección empareja las concesiones
    con convocante con las del mes, y las dos cuentas tienen que salir de los
    mismos datos."""
    leidas = leer_varias(conn, tablas=TABLAS_EXIGIDAS, consultas={
        "meses": (CONSULTA, None),
        "por_convocante": (CONSULTA_POR_CONVOCANTE, None),
        "companeras": (CONSULTA_COMPANERAS, None),
    })
    return Lectura(leidas["meses"], leidas["por_convocante"], leidas["companeras"])


def _horizonte(horizonte_dias) -> str:
    return (
        "horizonte sin ventanas barridas"
        if horizonte_dias is None
        else f"horizonte {horizonte_dias} días"
    )


def _censura(p90_censurado) -> str:
    return "-" if p90_censurado is None else ("sí" if p90_censurado else "no")


def _convocantes(n: int) -> str:
    return f"{n} convocante" if n == 1 else f"{n} convocantes"


def _seccion(mes_fila: tuple, filas: list[tuple]) -> list[str]:
    """La sección de un mes: cabecera, columnas, como mucho `MAXIMO_FILAS`
    filas y, si se cortan, el pie y la cuota de lo mostrado."""
    mes, concesiones, *_, ventanas_barridas, dias_del_mes, horizonte_dias, _ = mes_fila
    con_convocante = sum(fila[5] for fila in filas)
    salida = [
        f"## retraso por convocante, {mes}: {_convocantes(len(filas))} con"
        f" {con_convocante}/{concesiones} concesiones del mes; {_horizonte(horizonte_dias)}"
        f" [{ventanas_barridas}/{dias_del_mes} ventanas barridas]"
    ]
    if not filas:
        return salida + ["   (sin filas)"]
    salida.append("   " + " · ".join(COLUMNAS_POR_CONVOCANTE))
    mostradas = filas[:MAXIMO_FILAS]
    for (_, convocante_id, nivel1, nivel2, nivel3, n, retraso_min, retraso_p50,
         retraso_p90, retraso_max, _, p90_censurado) in mostradas:
        nombre = " › ".join(nivel for nivel in (nivel1, nivel2, nivel3) if nivel)
        salida.append(
            f"   {convocante_id} · {nombre} · {n} · {retraso_min} · {retraso_p50}"
            f" · {retraso_p90} · {retraso_max} · {_censura(p90_censurado)}"
        )
    if len(filas) > MAXIMO_FILAS:
        cuota = Cuota(sum(fila[5] for fila in mostradas), con_convocante,
                      "concesiones del mes con convocante")
        porcentaje = "sin denominador" if cuota.porcentaje is None else f"{cuota.porcentaje:.3f}%"
        salida += [
            f"   … y {len(filas) - MAXIMO_FILAS} filas más",
            f"   {ETIQUETA_RECORTE}: {cuota.numerador}/{cuota.denominador}"
            f" = {porcentaje}  [{cuota.poblacion}]",
        ]
    return salida


def lineas_retrasos(lectura: Lectura) -> list[str]:
    """Una línea por mes de concesión con sus retrasos, su horizonte y sus
    ventanas barridas; luego una sección por mes con el retraso por
    convocante (`_seccion`); al final las compañeras del libro de
    concesiones. Pura: no toca la base y no sale a la red.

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
    ) in lectura.meses:
        horizonte = _horizonte(horizonte_dias)
        linea = (
            f"{mes}: {concesiones} concesiones, retraso min {retraso_min}"
            f" · p50 {retraso_p50} · p90 {retraso_p90} · max {retraso_max} días;"
            f" {horizonte} [{ventanas_barridas}/{dias_del_mes} ventanas barridas]"
        )
        if p90_censurado:
            linea += " · p90 CENSURADO"
        salida.append(linea)
    for mes_fila in lectura.meses:
        salida += _seccion(mes_fila, [f for f in lectura.por_convocante if f[0] == mes_fila[0]])
    return salida + lineas_companeras("concesiones", lectura.companeras)


def _informar(lectura: Lectura) -> None:
    """Imprime `lineas_retrasos(lectura)`. No toca la base."""
    for linea in lineas_retrasos(lectura):
        print(linea)


def _main() -> None:
    """Lee los retrasos de la base configurada en `BOE_AGENT_DSN`
    e imprime cada mes. **No aplica ninguna migración y no escribe nada**:
    lo que necesita del esquema lo comprueba `db.lectura.leer_varias`, y si falta
    algo lo nombra y sale con 2. Cierra siempre la conexión. No sale a la
    red.

    Transacción: la deshace `leer_varias` con `rollback()` -- este comando no
    confirma nada porque no cambia nada.

    Por qué: aplicar migraciones congela sus checksums para siempre, y ese
    gesto se reserva al propietario, no a quien sólo quiere leer una cifra."""
    import sys

    conn = conectar()
    try:
        lectura = leer_retrasos(conn)
    except EsquemaIncompleto as exc:
        print(f"no se pueden leer los retrasos: {exc}", file=sys.stderr)
        raise SystemExit(2) from exc
    finally:
        conn.close()

    _informar(lectura)


if __name__ == "__main__":
    from boe_agent.comandos import registro

    registro.correr("retrasos", _main)
