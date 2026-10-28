"""Punto de entrada de sólo lectura que imprime `v_cobertura`.

Capa `comandos/`: abre la conexión y la cierra. **No aplica ninguna
migración** -- el tercer modo de sólo lectura del proyecto, junto a
`barrido --completitud` y `comandos/conciliacion.py`. Aplicar migraciones
congela sus checksums, comentarios incluidos, para siempre; ese gesto se
reserva al propietario, no a quien sólo quiere leer una cifra.

Uso: `python -m boe_agent.comandos.cobertura [AAAA-MM [AAAA-MM]]`, los
argumentos de `metricas` (A8b, diseño
`2026-10-17-unidad-a8b-cobertura-periodo-design.md` DA8b-6): sin meses, todo
lo cargado; con uno, ese mes; con dos, de uno a otro, los dos incluidos. Un
mes mal escrito, un periodo al revés o más de dos argumentos salen con 2 y el
uso, antes de conectar.

Invariantes:
- Con un periodo, `v_cobertura` lo lee de los dos ajustes de `v_periodo`
  (`0036`), puestos con `SET LOCAL` en la transacción de la lectura
  (`lectura.leer_varias`); delante de las filas salen `## periodo: <rótulo>`
  y `LINEA_DE_FECHAS`. Cada fila sin ventana que siguió el periodo lo dice
  con `MARCA_DEL_PERIODO` al final de su población; las de ventana son las
  del periodo. Sin periodo, las líneas de siempre. Con periodo sobre una base
  sin `0036` sale con 2 nombrándola: ninguna fila llevaría la marca.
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

from collections.abc import Iterable

from boe_agent.db.conexion import conectar
from boe_agent.db.entidades import Cuota
from boe_agent.db.lectura import leer, leer_varias
from boe_agent.db.migraciones import EsquemaIncompleto
from boe_agent.dominio.periodo import LINEA_DE_FECHAS, Periodo, PeriodoNoValido, leer_periodo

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

#: Lo que lleva detrás la `poblacion` de cada fila sin ventana que siguió el
#: periodo (`0036`, A8b, DA8b-2): `v_periodo.marca` con un periodo puesto, y
#: `''` sin él. Las dos filas de las dimensiones y `contrato sin fecha de
#: publicación` no la llevan nunca; las filas con ventana tampoco, porque ya
#: nombran su día o su mes. Una copia del literal de `0036`, atada por
#: `tests/db/test_cobertura_texto.py`.
MARCA_DEL_PERIODO = ", del periodo"

#: Lo que dice `exigir_el_periodo` de una base sin `0036`.
SIN_EL_PERIODO = "v_cobertura no sigue el periodo: a la base le falta la migración 0036"

USO = (
    "uso: python -m boe_agent.comandos.cobertura [AAAA-MM [AAAA-MM]]"
    "   (sin meses: todo lo cargado; uno: ese mes; dos: de uno a otro, los dos incluidos)"
)


def exigir_el_periodo(poblaciones: Iterable[str]) -> None:
    """Lanza `EsquemaIncompleto` (`SIN_EL_PERIODO`) si ninguna de
    `poblaciones` (las de las filas sin ventana de `v_cobertura`, leídas con un
    periodo puesto) acaba en `MARCA_DEL_PERIODO`. No toca la base.

    Por qué de las filas: en una base sin `0036` `v_cobertura` no lee el
    periodo y sus cifras son de todo lo cargado; el rol de las páginas no lee
    `v_periodo` para preguntarlo (lo lee la vista con los derechos de su
    dueño), y concedérselo sería un cambio de `roles_demo.sql` (DA8b-6)."""
    if not any(poblacion.endswith(MARCA_DEL_PERIODO) for poblacion in poblaciones):
        raise EsquemaIncompleto(SIN_EL_PERIODO)


def leer_cobertura(conn, periodo: Periodo | None = None) -> list[tuple]:
    """Las filas de `v_cobertura` en el orden del informe; con `periodo`, sus
    dos ajustes (`Periodo.ajustes`) puestos con `SET LOCAL` en la misma
    transacción `REPEATABLE READ, READ ONLY` que la lectura (`leer_varias`).
    Lanza `EsquemaIncompleto` (sin envolverla) si falta una tabla, o si con
    `periodo` la base no tiene `0036` (`exigir_el_periodo`). No cierra
    `conn`; la transacción se deshace.

    Por qué sin periodo sigue con `leer`: es la lectura de siempre, una
    consulta en su propia transacción, y `leer_varias` exige una conexión sin
    transacción abierta, que no todo el que lee sin periodo tiene.

    Por qué existe: la página `/cobertura` de la demo lee lo mismo que este
    comando, y dos copias de la consulta divergirían."""
    if periodo is None:
        return leer(conn, tablas=TABLAS_EXIGIDAS, consulta=CONSULTA)
    filas = leer_varias(conn, tablas=TABLAS_EXIGIDAS, consultas={"cobertura": (CONSULTA, None)},
                        ajustes=periodo.ajustes())["cobertura"]
    exigir_el_periodo(fila[5] for fila in filas if fila[2] is None)
    return filas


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


#: La figura de `v_cobertura` de los meses barridos de BDNS, como la escribe
#: `0017`; la línea de un mes sin ventana barrida lleva la misma etiqueta.
FIGURA_MESES_BARRIDOS = "ventanas del mes barridas"

#: La figura de `v_cobertura` de los días del BOE con sumario; la línea de
#: un mes pedido sin ninguno lleva la misma etiqueta.
FIGURA_DIAS_CON_SUMARIO = "completitud del sumario"

#: Lo que dice la línea de un mes (o un tramo de meses) pedido sin datos.
SIN_MIRAR = "no hay ceros, hay datos sin mirar"


def _tramos(meses, con_datos) -> list[tuple[str, str, int, bool]]:
    """`meses` (`AAAA-MM`, seguidos y en orden: los de un periodo) en tramos
    `(primero, último, cuántos, con_datos)`: cada mes con datos, solo; los
    meses seguidos sin datos, en uno, que un mes con datos corta. Puro.

    Por qué: un periodo pedido puede tener decenas de miles de meses
    (`0001-01..9998-12`), y una línea por mes sin datos haría el bloque tan
    largo como lo pedido; así lo acotan los meses cargados."""
    tramos: list[list] = []
    for mes in meses:
        if mes in con_datos:
            tramos.append([mes, mes, 1, True])
        elif tramos and not tramos[-1][3]:
            tramos[-1][1] = mes
            tramos[-1][2] += 1
        else:
            tramos.append([mes, mes, 1, False])
    return [(primero, ultimo, cuantos, datos) for primero, ultimo, cuantos, datos in tramos]


def _linea_sin_datos(libro: str, figura: str, primero: str, ultimo: str, cuantos: int,
                     ninguna: str) -> str:
    """La línea de un tramo de meses pedidos sin datos: `libro/figura/mes:
    ninguna …; no hay ceros, …`, o con un tramo de varios, `…/primero..último
    (N meses): …`, con su cuenta."""
    meses = primero if cuantos == 1 else f"{primero}..{ultimo} ({cuantos} meses)"
    return f"{libro}/{figura}/{meses}: {ninguna}; {SIN_MIRAR}"


def lineas_periodo(filas, meses=None) -> list[str]:
    """El periodo que cubren los datos, de las filas con ventana de
    `ventanas del mes barridas` (concesiones, por mes) y `completitud del
    sumario` (contratos, por día del BOE): `periodo barrido [concesiones]:`
    con las filas de los meses en la forma de `lineas`, y `periodo observado
    [contratos]: N ventanas con sumario, primera..última`. No toca la base.

    Con `meses` (`AAAA-MM`, seguidos y en orden), sólo esos, y ninguno se calla: en
    cada libro, el mes pedido sin datos (sin ventana barrida; sin ningún día
    con sumario) lo dice en su línea en vez de faltar -- no hay ceros, hay
    datos sin mirar --, y los meses seguidos sin datos van en una sola línea
    con su cuenta (`_tramos`). Los días del BOE del resumen, sólo los de esos
    meses, y los meses sin ninguno, debajo: sin ellos `primera..última` se
    leería como continuo. Sin `meses`, todas las filas, y `   ninguno` si no
    hay.

    Por qué aquí: `comandos/ficha.py` y `comandos/metricas.py` escriben el
    mismo periodo, y dos copias de estas líneas divergirían."""
    barridos = [fila for fila in filas if fila[0] == "concesiones"]
    observadas = [fila for fila in filas if fila[0] == "contratos"]
    salida = ["periodo barrido [concesiones]:"]
    huecos_de_contratos: list[str] = []
    if meses is None:
        salida.extend(lineas(barridos) if barridos else ["   ninguno"])
    else:
        por_mes = {fila[2]: fila for fila in barridos}
        for primero, ultimo, cuantos, con_datos in _tramos(meses, por_mes):
            if con_datos:
                salida.extend(lineas([por_mes[primero]]))
            else:
                salida.append(_linea_sin_datos(
                    "concesiones", FIGURA_MESES_BARRIDOS, primero, ultimo, cuantos,
                    "ninguna ventana barrida"))
        pedidos = set(meses)
        observadas = [fila for fila in observadas if fila[2][:7] in pedidos]
        con_sumario = {fila[2][:7] for fila in observadas}
        huecos_de_contratos = [
            _linea_sin_datos("contratos", FIGURA_DIAS_CON_SUMARIO, primero, ultimo, cuantos,
                             "ninguna ventana con sumario")
            for primero, ultimo, cuantos, con_datos in _tramos(meses, con_sumario)
            if not con_datos
        ]
    if observadas:
        salida.append(
            f"periodo observado [contratos]: {len(observadas)} ventanas con sumario,"
            f" {observadas[0][2]}..{observadas[-1][2]}"
        )
    else:
        salida.append("periodo observado [contratos]: ninguna ventana con sumario")
    salida.extend(huecos_de_contratos)
    return salida


def _huecos_del_periodo(filas, meses) -> list[str]:
    """La línea de cada tramo de meses pedidos sin datos (RV-5): sin ventana
    barrida en concesiones, sin día con sumario en contratos. Las filas con
    ventana de `filas` ya son sólo las del periodo (`0036`), así que los
    huecos se saben sin otra consulta. Pura.

    Por qué: un mes no cargado imprimía sus `0/0 = sin denominador` y nada
    más, y un cero sobre datos sin mirar se lee como un cero; `metricas` ya
    lo dice en su bloque del periodo, con estas mismas líneas."""
    barridos = {f[2] for f in filas if f[0] == "concesiones" and f[1] == FIGURA_MESES_BARRIDOS}
    con_sumario = {
        f[2][:7] for f in filas
        if f[0] == "contratos" and f[1] == FIGURA_DIAS_CON_SUMARIO and f[2] is not None
    }
    salida = [
        _linea_sin_datos("concesiones", FIGURA_MESES_BARRIDOS, primero, ultimo, cuantos,
                         "ninguna ventana barrida")
        for primero, ultimo, cuantos, con_datos in _tramos(meses, barridos)
        if not con_datos
    ]
    salida.extend(
        _linea_sin_datos("contratos", FIGURA_DIAS_CON_SUMARIO, primero, ultimo, cuantos,
                         "ninguna ventana con sumario")
        for primero, ultimo, cuantos, con_datos in _tramos(meses, con_sumario)
        if not con_datos
    )
    return salida


def lineas_cobertura(filas, periodo: Periodo | None = None) -> list[str]:
    """Las líneas del comando: sin `periodo`, `lineas(filas)` y nada más; con
    él, `## periodo: <rótulo>` y `LINEA_DE_FECHAS` delante, y detrás de las
    filas los meses pedidos sin datos (`_huecos_del_periodo`). Pura.

    Por qué las dos líneas: con un periodo las cifras son de unos meses, y
    los dos libros se fechan por sucesos distintos; las mismas que abren el
    bloque del periodo de `metricas`."""
    if periodo is None:
        return lineas(filas)
    return [f"## periodo: {periodo.rotulo()}", LINEA_DE_FECHAS, *lineas(filas),
            *_huecos_del_periodo(filas, periodo.meses())]


def informar(filas) -> None:
    """Imprime `lineas(filas)`, una por línea. No toca la base."""
    for linea in lineas(filas):
        print(linea)


#: El nombre antiguo, para quien lo importara antes de que `comandos/cola.py`
#: lo necesitara público (2026-09-23).
_informar = informar


def _main(argv: list[str] | None = None) -> None:
    """Lee el periodo de `argv` (por defecto `sys.argv[1:]`; si no es uno, el
    motivo y `USO` por stderr y sale con 2, antes de conectar), lee
    `v_cobertura` de la base configurada en `BOE_AGENT_DSN` e imprime
    `lineas_cobertura`. **No aplica ninguna migración y no escribe nada**:
    lo que necesita del esquema lo comprueba `db.lectura`, y si falta algo
    lo dice y sale con 2. Cierra siempre la conexión. No sale a la red.

    Transacción: la de `leer_cobertura`, deshecha -- este comando no
    confirma nada porque no cambia nada.

    Por qué: aplicar migraciones congela sus checksums para siempre, y ese
    gesto se reserva al propietario, no a quien sólo quiere leer una cifra;
    una cobertura mala sigue siendo una cifra publicada, así que `_main`
    sale siempre con 0 salvo cuando el esquema está a medias."""
    import sys

    try:
        periodo = leer_periodo(sys.argv[1:] if argv is None else argv)
    except PeriodoNoValido as exc:
        print(f"{exc}\n{USO}", file=sys.stderr)
        raise SystemExit(2) from exc
    conn = conectar()
    try:
        filas = leer_cobertura(conn, periodo)
    except EsquemaIncompleto as exc:
        print(f"no se puede leer la cobertura: {exc}", file=sys.stderr)
        raise SystemExit(2) from exc
    finally:
        conn.close()

    for linea in lineas_cobertura(filas, periodo):
        print(linea)


if __name__ == "__main__":
    import sys

    from boe_agent.comandos import registro

    registro.correr("cobertura", _main, argumentos=sys.argv[1:])
