"""Punto de entrada de sólo lectura que imprime `v_cobertura`.

Capa `comandos/`: abre la conexión y la cierra. **No aplica ninguna
migración** -- el tercer modo de sólo lectura del proyecto, junto a
`barrido --completitud` y `comandos/conciliacion.py`. Aplicar migraciones
congela sus checksums, comentarios incluidos, para siempre; ese gesto se
reserva al propietario, no a quien sólo quiere leer una cifra.

Invariantes:
- Toda fila sale como `numerador/denominador = porcentaje [poblacion]`,
  nunca como un porcentaje suelto: el par va siempre delante, y quien
  quiera el cociente tiene el denominador a la vista.
  `db.entidades.Cuota` es la única definición de esa regla, incluido el
  `sin denominador` que se imprime en lugar del cociente cuando la
  población está vacía.
- Sale siempre con 0, **salvo cuando el esquema está a medias (sale con
  2)**: una cobertura mala es una cifra publicada, pero una cobertura que
  no se ha podido leer no es ninguna cifra.

Spec: `docs/superpowers/specs/2026-09-22-unidad-s8-vistas-design.md`.
"""

from boe_agent.db.conexion import conectar
from boe_agent.db.entidades import Cuota
from boe_agent.db.lectura import leer
from boe_agent.db.migraciones import EsquemaIncompleto

#: Las tablas base que `v_cobertura` puede necesitar leer -- el grano es la
#: tabla, no la vista, porque `exigir_tablas` documenta que un esquema a
#: medio migrar falla más tarde y con otro error si sólo se comprobara la
#: vista.
TABLAS_EXIGIDAS = (
    "v_cobertura",
    "concesion",
    "cuarentena",
    "l0_paginas",
    "contrato",
    "contrato_cuarentena",
    "organo",
    "observaciones_boe",
    "entidad",  # desde `0016`: las tres filas de `tipo_entidad`
    "v_ventanas_barridas",  # desde `0017`: `ventanas del mes barridas`
    "cola_de_trabajo",  # desde `0021`: las dos filas `dias en dead_letter`
    # `ruta_convocatoria` y `v_ruta_convocatoria` (`0027`) no están, aunque
    # las dos compañeras de la ruta las leen. Por qué: exigirlas haría salir
    # `cobertura` con 2 en 5433 hasta que el dueño aplique `0027`; y no hace
    # falta, porque el cuerpo de `v_cobertura` que las lee lo crea `0027`
    # junto con ellas, así que esa vista no puede existir sin la tabla.
    # `l0_documentos`, que lee `formalizaciones de L0 sin contrato ni
    # cuarentena` desde `0032`, tampoco, y por lo mismo: la crea `0009`, antes
    # que ninguna `v_cobertura`. Exigirla la sumaría además a la unión que
    # `pregunta/esquema.RELACIONES_PAGINAS` tiene que igualar, y con ella a los
    # permisos del rol de las páginas, que hoy no lee `l0_documentos`.
)

CONSULTA = "SELECT * FROM v_cobertura ORDER BY libro, figura, ventana NULLS FIRST"


def leer_cobertura(conn) -> list[tuple]:
    """Las filas de `v_cobertura` en el orden del informe. Lanza
    `EsquemaIncompleto` (sin envolverla) si falta una tabla. No cierra
    `conn`; la transacción la deshace `leer`.

    Por qué existe: la página `/cobertura` de la demo lee lo mismo que este
    comando, y dos copias de la consulta divergirían."""
    return leer(conn, tablas=TABLAS_EXIGIDAS, consulta=CONSULTA)


def lineas(filas) -> list[str]:
    """Cada fila de `v_cobertura` como `libro/figura[/ventana]:
    numerador/denominador = porcentaje [poblacion]`, nunca un porcentaje sin
    su par. No toca la base y no sale a la red.

    Por qué: reutiliza `Cuota.porcentaje`, que ya decide que una cuota sobre
    una población vacía no es un 0 % -- una segunda cuenta aquí sería una
    segunda definición libre de divergir de la primera. Devuelve líneas y no
    imprime para que la demo pinte exactamente lo que el comando imprime."""
    salida = []
    for libro, figura, ventana, numerador, denominador, poblacion in filas:
        cuota = Cuota(numerador, denominador, poblacion)
        etiqueta = f"{libro}/{figura}" if ventana is None else f"{libro}/{figura}/{ventana}"
        porcentaje = (
            "sin denominador" if cuota.porcentaje is None else f"{cuota.porcentaje:.3f}%"
        )
        salida.append(
            f"{etiqueta}: {cuota.numerador}/{cuota.denominador} = "
            f"{porcentaje}  [{cuota.poblacion}]"
        )
    return salida


def informar(filas) -> None:
    """Imprime `lineas(filas)`, una por línea. No toca la base."""
    for linea in lineas(filas):
        print(linea)


#: El nombre antiguo, para quien lo importara antes de que `comandos/cola.py`
#: lo necesitara público (2026-09-23).
_informar = informar


def _main() -> None:
    """Lee `v_cobertura` de la base configurada en `BOE_AGENT_DSN` e
    imprime cada fila. **No aplica ninguna migración y no escribe nada**:
    lo que necesita del esquema lo comprueba `db.lectura.leer`, y si falta
    algo lo dice y sale distinto de cero. Cierra siempre la conexión.
    No sale a la red.

    Transacción: la deshace `leer` con `rollback()` -- este comando no
    confirma nada porque no cambia nada.

    Por qué: aplicar migraciones congela sus checksums para siempre, y ese
    gesto se reserva al propietario, no a quien sólo quiere leer una cifra;
    una cobertura mala sigue siendo una cifra publicada, así que `_main`
    sale siempre con 0 salvo cuando el esquema está a medias."""
    import sys

    conn = conectar()
    try:
        filas = leer_cobertura(conn)
    except EsquemaIncompleto as exc:
        print(f"no se puede leer la cobertura: {exc}", file=sys.stderr)
        raise SystemExit(2) from exc
    finally:
        conn.close()

    informar(filas)


if __name__ == "__main__":
    _main()
