"""El conductor de la cola de trabajo: encolar un rango de días, procesarlos
uno a uno por el barrido de su fuente, volver a barrer los ya hechos y ver
cómo está un calendario.

    python -m boe_agent.comandos.cola encolar  bdns 2025-01-01 2025-01-31
    python -m boe_agent.comandos.cola procesar bdns --maximo 31
    python -m boe_agent.comandos.cola estado   bdns 2025-01-01 2025-01-31
    python -m boe_agent.comandos.cola rebarrer bdns 2025-01-01 2025-01-31

Capa `comandos/`. Es el decimosexto punto de entrada y **no añade nada al
día**: cada ventana que reclama la pasa por el barrido público de su fuente
(`barrido.barrer` o `barrido_boe.barrer` con `desde = hasta = ventana`), que
ya sondea, pagina, respeta la pausa del `Cliente` y escribe su libro. Lo que
este módulo añade es lo que el barrido no tenía: que el día fallido vuelva a
intentarse solo, con espera creciente, y que el que agota sus intentos se
quede **a la vista** en `dead_letter`. Todo lo de debajo de `barrer` no sabe
nada de la cola, y la cola no sabe nada de páginas.

Invariantes:
- Un día es `hecho` si y sólo si los motivos de salida del barrido sobre ese
  día (`motivos_de_salida` de su módulo) salen vacíos -- la misma decisión que
  pone en rojo el código de salida del barrido, no una segunda.
- Un bug (`BUGS_QUE_NO_SE_ANOTAN` del barrido) no es un día reintentable:
  se anota con `fallar` y sube crudo. Cualquier otra excepción sube sin
  anotar y deja la fila `en_curso`; la recoge el arrendamiento.
- Se reclama **un día cada vez** y se abre **un `Cliente` por proceso** (DO1-8).
- `estado` es de sólo lectura, y eso incluye **no aplicar migraciones**:
  comprueba las tablas con `exigir_tablas` y sale con 2 si falta alguna.
- Ninguna cifra sale suelta: todo es un par `n/m [poblacion]`.

Spec: `docs/superpowers/specs/2026-09-23-unidad-o1-cola-design.md` (§2.4, §5).
"""

import logging
import sys
import time
from datetime import date, datetime, timezone

import psycopg
from psycopg import sql

# Un comando importa aquí a otros tres, como `barrido_boe` importa a
# `recogida_boe`: `AGENTS.md` prohíbe que alguien de DEBAJO importe
# `comandos/`, no que un conductor reutilice el barrido de otro. `cobertura`
# aporta el formato de una fila de `v_cobertura`, para que haya uno solo.
from boe_agent.comandos import barrido, barrido_boe, cobertura
from boe_agent.db import cola
from boe_agent.db.conexion import conectar
from boe_agent.db.migraciones import (
    DIRECTORIO_POR_DEFECTO,
    EsquemaIncompleto,
    aplicar,
    exigir_tablas,
)
from boe_agent.dominio.calendario import describir, dias_del_rango
from boe_agent.red.cliente import Cliente

#: `cola.trabajo` (diseño 2026-10-20-registro): cada día que sale de la cola, con
#: su estado al cerrarse y, si falló, el motivo que va a su fila.
log = logging.getLogger("boe_agent.comandos.cola")  # no `__name__`: bajo `python -m` vale `__main__`

#: Hasta dónde se copia el motivo de un fallo en `cola.trabajo` (la fila lo
#: guarda entero).
LARGO_DEL_ERROR = 400

_NIVEL_DEL_ESTADO = {
    cola.ESTADO_HECHO: logging.INFO,
    cola.ESTADO_FALLIDO: logging.WARNING,
    cola.ESTADO_DEAD_LETTER: logging.ERROR,
}


def _registrar_trabajo(trabajo: cola.Trabajo, estado: str, empieza: float,
                       error: str | None = None) -> None:
    log.log(_NIVEL_DEL_ESTADO.get(estado, logging.WARNING), "cola.trabajo",
            extra={"campos": {"fuente": trabajo.fuente, "ventana": trabajo.ventana,
                              # Las veces que se ha intentado el día, ésta incluida, como la
                              # línea de `_informar_trabajo`; la fila cuenta los fallos.
                              "estado": estado, "intentos": trabajo.intentos + 1,
                              # Con tope, como el de la proyección: el de un sumario ilegible
                              # copia el elemento que no entendió.
                              "error": None if error is None else error[:LARGO_DEL_ERROR],
                              "segundos": round(time.monotonic() - empieza, 3)}})

#: Qué barrido procesa cada `fuente` de la cola. Módulos y no funciones: se
#: leen `barrer`, `motivos_de_salida` y `BUGS_QUE_NO_SE_ANOTAN` en el momento
#: de usarlos, de un mismo sitio, así que no pueden desemparejarse.
_BARRIDOS = {"bdns": barrido, "boe": barrido_boe}

#: El libro de `v_cobertura` donde vive la compañera `dias en dead_letter` de
#: cada fuente (`0021`).
_LIBROS = {"bdns": "concesiones", "boe": "contratos"}

#: Lo que `estado` necesita poder leer: la cola y la vista que la publica.
TABLAS_DE_ESTADO = (cola.TABLA, "v_cobertura")

_FIGURA_DEAD_LETTER = "dias en dead_letter"

_CONSULTA_COMPANERA = (
    "SELECT libro, figura, ventana, numerador, denominador, poblacion "
    "FROM v_cobertura WHERE libro = %s AND figura = %s "
    "ORDER BY ventana NULLS FIRST"
)

_USO = (
    "uso: python -m boe_agent.comandos.cola encolar  bdns|boe AAAA-MM-DD AAAA-MM-DD\n"
    "     python -m boe_agent.comandos.cola procesar bdns|boe [--maximo N]\n"
    "     python -m boe_agent.comandos.cola estado   bdns|boe AAAA-MM-DD AAAA-MM-DD\n"
    "     python -m boe_agent.comandos.cola reabrir  bdns|boe AAAA-MM-DD AAAA-MM-DD\n"
    "     python -m boe_agent.comandos.cola rebarrer bdns|boe AAAA-MM-DD AAAA-MM-DD\n"
    "  (encolar, procesar, reabrir y rebarrer aplican las migraciones pendientes; "
    "estado no, y no sale a la red; exporta BOE_AGENT_DSN: el puerto por defecto es 5432 "
    "y la base de desarrollo escucha en 5433)"
)


def _pares(reparto: dict[str, int], poblacion: str) -> list[str]:
    """Cada grupo de `reparto` como `grupo: n/total [poblacion]`, en el
    orden en que `db.cola.reparto` los da. No toca la base.

    Por qué el total en cada par: "3 fallidos" no es una cifra; "3/31 [dias
    del rango]" sí, y el denominador es el calendario, no las filas."""
    total = sum(reparto.values())
    return [f"{grupo}: {n}/{total} [{poblacion}]" for grupo, n in reparto.items()]


def encolar(conn: psycopg.Connection, *, fuente: str, desde: date, hasta: date) -> None:
    """Encola cada día de `[desde, hasta]` para `fuente` y lo dice en una
    línea: `n/total nuevas, m ya encoladas`.

    Lanza `ValueError` si el rango va al revés (`dias_del_rango`).
    Transacción: confirma la de `db.cola.encolar`, que no lo hace. No sale a
    la red.

    Por qué no reabre: `encolar(..., reabrir=True)` es la única salida de
    `dead_letter` y es una decisión de una persona; este conductor no la
    toma por ella."""
    ventanas = [dia.isoformat() for dia in dias_del_rango(desde, hasta)]
    cuenta = cola.encolar(conn, fuente=fuente, ventanas=ventanas)
    conn.commit()
    print(
        f"{cuenta['nuevas']}/{len(ventanas)} nuevas, "
        f"{cuenta['ya_encoladas']} ya encoladas"
    )


def reabrir(conn: psycopg.Connection, *, fuente: str, desde: date, hasta: date) -> None:
    """Reabre los días de `[desde, hasta]` que estén en `dead_letter` para
    `fuente` (vuelven a `pendiente` con `intentos = 0`) y lo dice en una
    línea: `n/total reabiertos [dias del rango]`. Los días que no estaban en
    la cola se encolan también, como `pendiente`.

    Lanza `ValueError` si el rango va al revés (`dias_del_rango`).

    Transacción: confirma la de `db.cola.encolar`, que no lo hace. No sale a
    la red.

    Por qué existe como subcomando: `dead_letter` sólo se abandona por una
    decisión de una persona (DO1-9, `db/cola.py`), y esa persona no tiene
    por qué abrir un intérprete de Python para tomarla; el rango escrito en
    la línea de comandos es la decisión."""
    ventanas = [dia.isoformat() for dia in dias_del_rango(desde, hasta)]
    cuenta = cola.encolar(conn, fuente=fuente, ventanas=ventanas, reabrir=True)
    conn.commit()
    print(f"{cuenta['reabiertas']}/{len(ventanas)} reabiertos [dias del rango]")


def rebarrer(conn: psycopg.Connection, *, fuente: str, desde: date, hasta: date) -> None:
    """Re-arma los días de `[desde, hasta]` que estén `hecho` para `fuente`
    (vuelven a `pendiente` con `intentos = 0`), encola los que no estaban, y
    lo dice en una línea: `n/total nuevas, m/total rearmadas [dias del rango]`. Un
    `en_curso`, un `fallido` o un `dead_letter` del rango no se toca.

    Lanza `ValueError` si el rango va al revés (`dias_del_rango`).

    Transacción: confirma la de `db.cola.encolar`, que no lo hace. No sale a
    la red: sale `procesar`, un día cada vez, por el `barrer` de la fuente,
    que vuelve a sondear el día y sólo re-pagina si su conteo se movió
    (`ingestion/04-sync.md`).

    Por qué existe: un día `hecho` no se vuelve a reclamar nunca, y la fuente
    sigue moviéndose detrás de él -- BDNS ha registrado una concesión 562
    días después de su fecha (`hechos-medidos.md`), y retira otras --. Con
    `encolar` el re-barrido diario sólo barre los días que nunca se habían
    encolado; con éste, el rango entero."""
    ventanas = [dia.isoformat() for dia in dias_del_rango(desde, hasta)]
    cuenta = cola.encolar(conn, fuente=fuente, ventanas=ventanas, rebarrer=True)
    conn.commit()
    print(
        f"{cuenta['nuevas']}/{len(ventanas)} nuevas, "
        f"{cuenta['rearmadas']}/{len(ventanas)} rearmadas [dias del rango]"
    )


def _disponible_en(conn: psycopg.Connection, trabajo: cola.Trabajo) -> datetime:
    """El `disponible_en` que `fallar` acaba de escribir, leído de la fila y
    no recalculado: la hora la puso el reloj de Postgres. Deshace la lectura.
    No sale a la red."""
    try:
        with conn.cursor() as cur:
            cur.execute(
                sql.SQL(
                    "SELECT disponible_en FROM {t} WHERE fuente = %s AND ventana = %s"
                ).format(t=sql.Identifier(cola.TABLA)),
                (trabajo.fuente, trabajo.ventana),
            )
            fila = cur.fetchone()
            # La fila del trabajo existe: se reclamó de la cola, `fallar` la
            # acaba de escribir y la cola nunca borra.
            assert fila is not None
            (disponible,) = fila
    finally:
        conn.rollback()
    return disponible


def _informar_trabajo(
    conn: psycopg.Connection, trabajo: cola.Trabajo, estado: str
) -> None:
    """Una línea por día procesado: `bdns 2025-01-03: hecho (intentos 1)`.

    `intentos` cuenta las veces que se ha intentado el día **incluida ésta**
    (`trabajo.intentos` son los fallos de antes del reclamo): un día hecho a
    la primera dice 1, y un fallido dice lo mismo que su fila."""
    cabeza = f"{trabajo.fuente} {trabajo.ventana}: {estado}"
    intentos = f"(intentos {trabajo.intentos + 1})"
    if estado == cola.ESTADO_FALLIDO:
        disponible = _disponible_en(conn, trabajo).astimezone(timezone.utc)
        print(f"{cabeza}, disponible {disponible.isoformat()} {intentos}")
    else:
        print(f"{cabeza} {intentos}")


def _procesar_uno(
    conn: psycopg.Connection, cliente: Cliente, trabajo: cola.Trabajo
) -> str:
    """Pasa `trabajo` por el barrido de su fuente y lo cierra: `completar` si
    los motivos de salida del barrido sobre ese día salen vacíos, `fallar`
    con ellos unidos por `; ` si no. Devuelve el estado en que queda.

    Relanza lo de `BUGS_QUE_NO_SE_ANOTAN` después de anotarlo con `fallar`
    (con `describir` del bug como error) y de imprimir su línea. Cualquier
    otra excepción sube sin tocar la fila, que queda `en_curso` hasta que
    caduque su arrendamiento.

    Transacción: `barrer` confirma la del día; `completar`/`fallar`, la suya.
    Ante un bug se deshace lo que el barrido dejara a medias **antes** de
    `fallar`, que confirma: si no, confirmaría también eso. Sale a la red a
    través de `barrer`.

    Por qué los motivos del barrido y no el contador de fallos: son la
    decisión que ya pone el barrido en rojo, releída del libro y de L0 --
    un día que el libro da por traído y L0 no sostiene no es `hecho`
    aunque el bucle no haya visto fallar nada."""
    modulo = _BARRIDOS[trabajo.fuente]
    dia = date.fromisoformat(trabajo.ventana)
    empieza = time.monotonic()
    try:
        resumen = modulo.barrer(conn, cliente, desde=dia, hasta=dia)
    except modulo.BUGS_QUE_NO_SE_ANOTAN as bug:
        conn.rollback()
        error = describir(bug)
        estado = cola.fallar(conn, trabajo, error=error)
        _registrar_trabajo(trabajo, estado, empieza, error)
        _informar_trabajo(conn, trabajo, estado)
        raise
    motivos = modulo.motivos_de_salida(resumen)
    if motivos:
        error = "; ".join(motivos)
        estado = cola.fallar(conn, trabajo, error=error)
        _registrar_trabajo(trabajo, estado, empieza, error)
        return estado
    cola.completar(conn, trabajo)
    _registrar_trabajo(trabajo, cola.ESTADO_HECHO, empieza)
    return cola.ESTADO_HECHO


def procesar(
    conn: psycopg.Connection, cliente: Cliente, *, fuente: str, maximo: int | None
) -> bool:
    """Reclama días de `fuente` de uno en uno y los procesa hasta que la cola
    no da ninguno o se llega a `maximo`. Imprime una línea por día y, al
    final, el reparto de las ventanas procesadas; o `nada que procesar`.

    Devuelve True si todos los días procesados acabaron `hecho` (también si
    no hubo ninguno), False si alguno acabó `fallido` o `dead_letter`. Lanza
    lo que `_procesar_uno` relanza, sin reparto final.

    Transacción: `reclamar`, `completar` y `fallar` confirman la suya y
    `barrer` la del día; el reparto final sólo lee y se deshace. Sale a la
    red a través de `barrer`.

    Por qué un día cada vez: el reclamo confirma antes de empezar, y un
    proceso que se llevara diez y muriese en el primero dejaría nueve
    `en_curso` tres horas sin que nadie los hiciera (DO1-8)."""
    procesadas: list[str] = []
    limpio = True
    while maximo is None or len(procesadas) < maximo:
        reclamados = cola.reclamar(conn, fuente=fuente, n=1)
        if not reclamados:
            break
        [trabajo] = reclamados
        procesadas.append(trabajo.ventana)
        estado = _procesar_uno(conn, cliente, trabajo)
        _informar_trabajo(conn, trabajo, estado)
        if estado != cola.ESTADO_HECHO:
            limpio = False

    if not procesadas:
        print("nada que procesar")
        return True

    distintas = list(dict.fromkeys(procesadas))
    try:
        reparto = cola.reparto(conn, fuente=fuente, ventanas=distintas)
    finally:
        conn.rollback()
    print("; ".join(_pares(reparto, "ventanas procesadas")))
    return limpio


def estado(conn: psycopg.Connection, *, fuente: str, desde: date, hasta: date) -> None:
    """Imprime el reparto de `[desde, hasta]` en la cola de `fuente`, un par
    por línea sobre `[dias del rango]`, y después la compañera `dias en
    dead_letter` de `v_cobertura` para el libro de esa fuente, con el
    formato de `comandos/cobertura.py`.

    Lanza `EsquemaIncompleto` si falta alguna de `TABLAS_DE_ESTADO`, antes de
    leer nada. **No aplica migraciones ni escribe nada.** Transacción: sólo
    lee y la deshace siempre. No sale a la red.

    Por qué la compañera va detrás: el reparto es sobre un rango; la cifra de
    `v_cobertura` es sobre toda la cola de la fuente, y es la que publican los
    informes. Enseñarlas juntas evita leer una por la otra."""
    ventanas = [dia.isoformat() for dia in dias_del_rango(desde, hasta)]
    try:
        exigir_tablas(conn, TABLAS_DE_ESTADO)
        reparto = cola.reparto(conn, fuente=fuente, ventanas=ventanas)
        with conn.cursor() as cur:
            cur.execute(_CONSULTA_COMPANERA, (_LIBROS[fuente], _FIGURA_DEAD_LETTER))
            companeras = cur.fetchall()
    finally:
        conn.rollback()

    for linea in _pares(reparto, "dias del rango"):
        print(linea)
    cobertura.informar(companeras)


def _argumentos(argv: list[str]) -> tuple[str, str, dict]:
    """`(subcomando, fuente, opciones)` de `argv` (sin el nombre del
    programa), o `SystemExit` con el uso. No toca la base.

    Por qué a mano y entero: sin argparse (casa), y una bandera mal escrita
    (`--max`) tiene que enseñar el uso, no procesar la cola entera."""
    if len(argv) < 2 or argv[1] not in _BARRIDOS:
        raise SystemExit(_USO)
    subcomando, fuente, resto = argv[0], argv[1], argv[2:]
    if subcomando in ("encolar", "estado", "reabrir", "rebarrer") and len(resto) == 2:
        try:
            desde, hasta = (date.fromisoformat(v) for v in resto)
        except ValueError as exc:
            raise SystemExit(f"{exc}\n{_USO}") from exc
        return subcomando, fuente, {"desde": desde, "hasta": hasta}
    if subcomando == "procesar" and not resto:
        return subcomando, fuente, {"maximo": None}
    if subcomando == "procesar" and len(resto) == 2 and resto[0] == "--maximo":
        try:
            maximo = int(resto[1])
        except ValueError:
            maximo = 0
        if maximo < 1:
            raise SystemExit(f"--maximo necesita un entero >= 1, no {resto[1]!r}\n{_USO}")
        return subcomando, fuente, {"maximo": maximo}
    raise SystemExit(_USO)


def _main() -> None:
    """Punto de entrada contra la base configurada en `BOE_AGENT_DSN`.

    `encolar`, `procesar`, `reabrir` y `rebarrer` aplican las migraciones
    pendientes: escriben, y el esquema que necesitan es suyo de crear.
    **`estado` no las aplica**:
    aplicarlas congelaría sus checksums -- fichero entero, comentarios
    incluidos -- para contestar una pregunta; si falta una tabla lo dice por
    stderr y sale con 2.

    Salida de `procesar`: 1 si algún día procesado acabó `fallido` o
    `dead_letter`, 0 si todos `hecho` o si no había nada que procesar.
    Cierra siempre la conexión. `procesar` sale a la red a través de
    `barrer`, con un único `Cliente` (la pausa y el `User-Agent` de casa)."""
    subcomando, fuente, opciones = _argumentos(sys.argv[1:])

    conn = conectar()
    try:
        if subcomando == "estado":
            # Aquí NO se llama a `aplicar`, y ese hueco es el punto.
            try:
                estado(conn, fuente=fuente, **opciones)
            except EsquemaIncompleto as falta:
                print(f"no se puede leer la cola: {falta}", file=sys.stderr)
                raise SystemExit(2) from falta
            return
        aplicar(conn, DIRECTORIO_POR_DEFECTO)
        if subcomando == "encolar":
            encolar(conn, fuente=fuente, **opciones)
            return
        if subcomando == "reabrir":
            reabrir(conn, fuente=fuente, **opciones)
            return
        if subcomando == "rebarrer":
            rebarrer(conn, fuente=fuente, **opciones)
            return
        with Cliente() as cliente:
            limpio = procesar(conn, cliente, fuente=fuente, **opciones)
    finally:
        conn.close()

    if not limpio:
        raise SystemExit(1)


if __name__ == "__main__":
    from boe_agent.comandos import registro

    registro.correr("cola", _main, argumentos=sys.argv[1:])
