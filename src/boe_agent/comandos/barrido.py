"""El barrido de días de BDNS: sondear cada día, comparar contra lo que L0
sostiene y volver a paginar sólo lo que haya cambiado.

Capa `comandos/`. Conduce: abre la conexión, recorre el rango, confirma una
vez por día e imprime. No decide qué es un dato válido. BDNS no publica marca
de modificación y corrige hacia atrás, así que la única forma de enterarse es
volver a preguntar; la sonda `pageSize=1` cuesta una petición y devuelve el
mismo `totalElements` que el recorrido entero.

Invariantes:
- La línea base de "¿cambió este día?" es `paginas_redactadas.cobertura()`,
  nunca un conteo del libro: compararse con lo que uno mismo anotó dejaría en
  "sin cambios" para siempre el día cuyo re-paginado se cayó a mitad.
- Un 0 de la sonda no es nunca un conteo: es `vacia` si L0 no tiene nada de
  ese día y `fallo` si lo tiene, porque entonces es una contradicción. Una sola
  excepción: una persona que ha mirado la fuente aceptó el día vacío
  (`proyeccion --aceptar-merma AAAA-MM-DD 0`) y esa aceptación es más nueva que la
  página más nueva de L0; entonces el 0 ya no contradice a nadie y es `vacia`.
- Lo que se anota de cada día, en la `accion` del libro:
      ingerida     la ventana no tenía nada en L0; se trajo entera
      repaginada   L0 tenía algo que no cuadraba con la sonda; se rehízo
      sin_cambios  L0 cuadraba; no se escribió nada, pero consta que se miró
      vacia        la fuente declara el día sin registros y L0 tampoco tiene
                   nada suyo; es el único sitio del sistema donde eso consta
      fallo        no se pudo terminar, o lo declarado contradice lo
                   almacenado; si falló la sonda no hay conteo, y si falló lo
                   de después el conteo se anota y el motivo va en
                   `error_accion`
- El día que nunca se intentó no tiene fila: sólo `completitud_del_rango` lo
  ve, y por eso el código de salida se decide sobre el rango y no sobre el
  bucle. Un barrido relanzado sobre lo que faltaba no puede salir con 0
  callando los días anteriores.
- `--completitud` es de sólo lectura, y eso incluye **no aplicar
  migraciones**: comprueba las tablas con `exigir_tablas`.
- Garantiza el NÚMERO de registros de cada ventana barrida, no su contenido:
  una corrección que no mueva el conteo es invisible a la sonda.

Spec: `docs/superpowers/specs/ingestion/09-orquestacion.md`.
"""

import logging
import sys
import time
from collections.abc import Callable
from datetime import date
from typing import NamedTuple

import httpx
import psycopg

from boe_agent.comandos.ingesta_de_un_dia import ingerir_dia
from boe_agent.db import conteos, mermas, paginas_redactadas
from boe_agent.db.conexion import conectar
from boe_agent.db.escritura import abrir
from boe_agent.db.migraciones import EsquemaIncompleto, exigir_tablas
from boe_agent.dominio.calendario import describir, dias_del_rango, tramos
from boe_agent.dominio.errores import ErrorIngesta
from boe_agent.fuentes import bdns
from boe_agent.red.cliente import Cliente, RespuestaInvalida

#: `barrido.dia` y `barrido.rango` (diseño 2026-10-20-registro): lo que el libro
#: anota, más los segundos de cada día, para el panel de la ingesta.
log = logging.getLogger("boe_agent.comandos.barrido")  # no `__name__`: bajo `python -m` vale `__main__`

#: Lo que un día puede lanzar sin tumbar el barrido: se anota como fallo y se
#: sigue. El fallo de transporte no es `ErrorIngesta` y hace falta nombrarlo
#: aparte: un corte de red dejaría el resto del rango sin barrer. Todo lo demás
#: es un bug, y un bug tragado aquí es un día saltado con parte de salud.
_FALLOS_DE_UN_DIA = (ErrorIngesta, httpx.TransportError)

#: La excepción a lo anterior: `ErrorIngesta` que describen un bug **nuestro**
#: --el filtro de alcance sin aplicar, o L0 devolviendo bytes que no son los
#: que se hashearon-- y no una anomalía de la fuente. Se comprueban **antes**
#: que `_FALLOS_DE_UN_DIA` y suben crudas: repetirlas mil veces no las arregla.
_BUGS_QUE_NO_SE_ANOTAN = (
    paginas_redactadas.PersonaFisicaEnL0,
    paginas_redactadas.ContenidoAlterado,
)

#: Nombre del contador del resumen para cada `accion` del libro. Explícito,
#: como `paginas_redactadas._CONTADOR`: una acción nueva tiene que romper aquí
#: en vez de dejar de contarse en silencio.
_CONTADOR = {
    conteos.ACCION_INGERIDA: "ingeridas",
    conteos.ACCION_REPAGINADA: "repaginadas",
    conteos.ACCION_SIN_CAMBIOS: "sin_cambios",
    conteos.ACCION_VACIA: "vacias",
    conteos.ACCION_FALLO: "fallos",
}


class ResultadoDia(NamedTuple):
    """Lo que le pasó a un día, tal y como se anota en el libro. Viaja entero
    al callback de progreso para que quien informa no tenga que recomponerlo
    de argumentos sueltos.

    Los dos motivos de fallo van en columnas distintas porque la diferencia es
    operativa:

    - `error`: por qué la **sonda** no dio número. No hay conteo que anotar y
      el día se reintenta en el siguiente barrido.
    - `error_accion`: por qué falló **lo de después** de una sonda que sí dio
      número. El conteo se anota igualmente -- es justo el día que movió lo
      bastante como para disparar el re-paginado, y perderlo sería tirar el
      dato por el que se hizo la petición.

    El texto tiene que bastar para decidir: un re-paginado muerto en un timeout
    se reintenta, y un día que sigue sin cuadrar tras una pasada no se puede
    re-paginar en bucle. Para quien lea el libro, ese texto es lo único que los
    distingue."""

    ventana: str
    accion: str
    total_elements: int | None
    error: str | None = None
    error_accion: str | None = None


def _sondear(cliente: Cliente, dia: date) -> int:
    """El conteo que la fuente declara para `dia`.

    Lanza `bdns.VentanaVacia` si declara 0 y `RespuestaInvalida` si declara un
    negativo. Una petición a la fuente; no escribe nada.

    Por qué: **un 0 no es nunca un conteo**. La columna no puede guardarlo, un
    día vacío tampoco es representable en L0 --aceptarlo dejaría al barrido
    intentando ingerir un día imposible en cada pasada-- y un `totalElements: 0`
    con status 200 es indistinguible de un fallo silencioso de esta API. Un
    negativo no es un día vacío sino una respuesta sin sentido."""
    total = bdns.contar_dia(cliente, dia)
    if total == 0:
        raise bdns.VentanaVacia(
            f"la fuente declara 0 registros para la ventana "
            f"{dia.isoformat()}: un resultado vacío es un estado de error, "
            f"no un dato, y un 0 no se guarda nunca como conteo"
        )
    if total < 0:
        raise RespuestaInvalida(
            f"la fuente declara {total} registros para la ventana "
            f"{dia.isoformat()}: no es un conteo"
        )
    return total


def _hay_observaciones(conn: psycopg.Connection, *, ventana: str) -> bool:
    """¿Tiene L0 alguna observación de `ventana`, cuadre o no?

    Delega en `paginas_redactadas.tiene_observaciones`, donde vive el
    conocimiento de la tabla. No sale a la red.

    Por qué: el barrido lo necesita para dos decisiones. Qué `accion` anotar
    cuando hay que traer el día (`ingerida` si no había nada, `repaginada` si lo
    que había no cuadraba); deducirlo de los contadores de `ingerir_dia` falla
    con un día ya traído con otro `pageSize`. Y si un 0 declarado es un hecho o
    una contradicción."""
    return paginas_redactadas.tiene_observaciones(
        conn,
        ventana=ventana,
        fuente=paginas_redactadas.FUENTE_BDNS,
        endpoint=bdns.ENDPOINT_CONCESIONES,
    )


def _cero_aceptado(conn: psycopg.Connection, *, ventana: str) -> bool:
    """¿Aceptó una persona que `ventana` está vacía, y sigue valiendo? Es la
    aceptación vigente de `db/mermas.py` (más nueva que la página más nueva de L0,
    y sin una observación completa del libro con registros después) con total 0. No
    sale a la red; no escribe nada.

    Por qué: sólo entonces el 0 de la sonda deja de contradecir a L0, que sigue
    guardando el día viejo porque no puede representar uno vacío."""
    aceptada = mermas.aceptacion_vigente(conn, ventana=ventana)
    return aceptada is not None and aceptada.total_elements == 0


def _barrer_dia(
    conn: psycopg.Connection, cliente: Cliente, dia: date, *, page_size: int
) -> ResultadoDia:
    """Sondea `dia`, lo compara contra L0, lo re-pagina si hace falta y
    devuelve lo que hay que anotar -- también cuando sale mal.

    No lanza nada de `_FALLOS_DE_UN_DIA`: lo convierte en `ResultadoDia`.
    Transacción: deshace la del día que falla; el resto es del llamante.

    Por qué los fallos se devuelven en vez de subir: un día que falla no puede
    tumbar el barrido, y dónde falló decide qué se anota (ver `ResultadoDia`).
    El conteo de un día re-paginado es el del recorrido, no el de la sonda:
    entre una y otro pasan segundos en los que el día puede moverse, y el libro
    cuenta lo que de verdad se trajo.

    Después de re-paginar se vuelve a preguntar por la cobertura --sin esa
    segunda consulta, el barrido informaría "todo en orden" de un día que L0
    sigue sin poder declarar-- y **sólo se re-pagina una vez**. Basta para que
    `cobertura` cuadre, también en el día que **encoge perdiendo una página
    entera**: esa página deja de pedirse y su última observación se queda en L0
    declarando el total viejo, pero queda más allá del final que declara la
    observación más nueva y el recorte no la lee (diseño B6 §2.1). Lo que no
    cuadra tras una pasada, un recorrido que la fuente deja a medias, se anota
    como fallo con su motivo y el barrido sigue.

    Por qué: antes de B6 el día que perdía una página no convergía nunca, volvía
    a pedir todas sus páginas en cada barrido y dejaba el código de salida en
    rojo indefinidamente."""
    ventana = dia.isoformat()

    try:
        declarado = _sondear(cliente, dia)
    except bdns.VentanaVacia as exc:
        # Un cero significa dos cosas opuestas según lo que L0 tenga. Si la
        # ventana nunca se vio es un hecho comprobado (`vacia`, que no deja el
        # cron en rojo); si L0 ya sostiene registros es una contradicción que
        # pide mirada humana, y llamarla `vacia` sería informar de normalidad
        # mientras `cobertura` publica la cifra vieja.
        #
        # No se re-pagina en ninguno de los dos casos: traer un día que la
        # fuente declara vacío sólo puede volver a lanzar `VentanaVacia`. El día
        # contradictorio seguirá dando `fallo` mientras dure la contradicción,
        # porque cerrarlo es decidir qué se hace con lo que L0 ya tiene y eso no
        # es una decisión de un barrido automático. Lo decide una persona, y
        # cuando lo ha hecho (y ni L0 ni el libro han vuelto a traer registros
        # desde) el 0 es un hecho comprobado: `vacia`, y la cola cierra el día
        # (diseño B6 §2.3).
        if _hay_observaciones(conn, ventana=ventana) and not _cero_aceptado(
            conn, ventana=ventana
        ):
            return ResultadoDia(
                ventana, conteos.ACCION_FALLO, None, error=describir(exc)
            )
        return ResultadoDia(ventana, conteos.ACCION_VACIA, None, error=describir(exc))
    except _FALLOS_DE_UN_DIA as exc:
        # Aquí no hace falta la cláusula de `_BUGS_QUE_NO_SE_ANOTAN`: la sonda
        # es una petición HTTP y una comparación, no toca ni el filtro de
        # alcance ni la base, así que no puede lanzar ninguno de los dos.
        return ResultadoDia(ventana, conteos.ACCION_FALLO, None, error=describir(exc))

    try:
        return _resolver_dia(conn, cliente, dia, declarado, page_size=page_size)
    except _BUGS_QUE_NO_SE_ANOTAN:
        # Antes que el `except` de abajo: el orden de las cláusulas es lo
        # único que separa "anótalo y sigue" de "para, esto es nuestro".
        raise
    except _FALLOS_DE_UN_DIA as exc:
        # La transacción puede haber quedado abierta (`cobertura` lee y no
        # cierra) o abortada (si lo que falló fue la base). Sin este
        # rollback, la anotación fallaría a su vez y el día se quedaría sin
        # ninguna fila: ni el conteo, ni el motivo.
        conn.rollback()
        # El conteo de la sonda se anota igualmente: ver `ResultadoDia`.
        return ResultadoDia(
            ventana,
            conteos.ACCION_FALLO,
            declarado,
            error_accion=describir(exc),
        )


def _resolver_dia(
    conn: psycopg.Connection,
    cliente: Cliente,
    dia: date,
    declarado: int,
    *,
    page_size: int,
) -> ResultadoDia:
    """Compara `declarado` contra lo que L0 sostiene y actúa. Ver
    `_barrer_dia`, que es quien convierte lo que esto lance en la fila de
    fallo que corresponda."""
    ventana = dia.isoformat()
    try:
        almacenada = paginas_redactadas.cobertura(conn, ventana=ventana)
    except paginas_redactadas.CoberturaIrreconciliable:
        # Único sitio del barrido donde se sigue usando la conexión tras
        # tragarse una excepción: si la negativa vino de un fallo de la base, la
        # transacción queda abortada y la siguiente sentencia se llevaría por
        # delante el barrido entero. No descarta trabajo de nadie -- `barrer`
        # exige la conexión sin transacción en curso y de este día no se ha
        # escrito nada.
        conn.rollback()
        almacenada = None

    if almacenada is not None and almacenada["total_elements"] == declarado:
        return ResultadoDia(ventana, conteos.ACCION_SIN_CAMBIOS, declarado, None)

    accion = (
        conteos.ACCION_REPAGINADA
        if _hay_observaciones(conn, ventana=ventana)
        else conteos.ACCION_INGERIDA
    )
    resumen = ingerir_dia(conn, cliente, dia, page_size=page_size)
    # Si esto lanza, el día se anota como fallo: se re-paginó una vez y
    # sigue sin poder declarar cobertura. Un día que sólo perdió páginas ya no
    # lanza: su observación vieja queda fuera del recorte (diseño B6 §2.1).
    paginas_redactadas.cobertura(conn, ventana=ventana)
    return ResultadoDia(ventana, accion, resumen["total_elements"], None)


#: Las acciones del libro que AFIRMAN que el día quedó traído. Son
#: exactamente las que `completitud_del_rango` no se cree sin
#: preguntárselo a L0.
_ACCIONES_QUE_AFIRMAN_COBERTURA = frozenset(
    {conteos.ACCION_INGERIDA, conteos.ACCION_REPAGINADA, conteos.ACCION_SIN_CAMBIOS}
)

#: Lo que `completitud_del_rango` necesita poder LEER, comprobado con
#: `exigir_tablas` en vez de fabricado con `aplicar`. **Las dos siempre**:
#: sobre un libro vacío `l0_paginas` no se toca, y exigir sólo el libro dejaría
#: pasar en verde la base recién migrada para estallar luego sobre la que tiene
#: datos. Derivadas de quien es dueño de cada tabla, no escritas a mano.
TABLAS_DE_COMPLETITUD = (conteos.TABLA, paginas_redactadas.TABLA)


def completitud_del_rango(
    conn: psycopg.Connection,
    *,
    desde: date,
    hasta: date,
    fuente: str = paginas_redactadas.FUENTE_BDNS,
    endpoint: str = bdns.ENDPOINT_CONCESIONES,
) -> dict:
    """En qué estado está cada día de `[desde, hasta]`, sin ambigüedad.

    Cinco estados que son una **partición** del calendario: suman exactamente
    `dias_pedidos`, y la propia función lanza `ValueError` si dejan de sumarlo.
    Transacción: del llamante, y deja abierta la de lectura. **No sale a la
    red**: preguntar por un año entero cuesta cero peticiones.

    - `cubiertos`: el libro dice que el día se trajo (`ingerida`, `repaginada`
      o `sin_cambios`) **y L0 puede declarar su cobertura**.
    - `vacios`: el libro dice `vacia`.
    - `fallidos`: el libro dice `fallo`.
    - `nunca_intentados`: **el día no tiene ninguna fila en el libro**. Es el
      modo de fallo dominante a 365 días.
    - `sin_respaldo_en_l0`: el libro AFIRMA que el día se trajo y
      `paginas_redactadas.cobertura` se niega a declararlo.

    Por qué existe la quinta rama: "cubierto" es *hay observación **y L0 la
    sostiene***, y fundir en ella el caso contrario sería creerse el libro
    porque el libro es lo que se está leyendo. A `vacia` no se le pregunta a L0,
    y la asimetría es deliberada: esa contradicción ya está impedida al escribir
    --`_barrer_dia` anota `fallo`--, mientras que "cubierto" afirma algo sobre
    el CONTENIDO de L0 que puede dejar de ser cierto después.

    El denominador es el calendario, no las filas: un año sobre un libro vacío
    da `nunca_intentados: 365` y un año de `vacia` da `vacios: 365`; las dos
    tienen `cubiertos: 0` y sólo una es completa."""
    dias = dias_del_rango(desde, hasta)
    ventanas = [dia.isoformat() for dia in dias]
    reparto = conteos.reparto_del_rango(
        conn, ventanas=ventanas, fuente=fuente, endpoint=endpoint
    )

    cubiertas: list[str] = []
    vacias: list[str] = []
    fallidas: list[str] = []
    nunca: list[str] = []
    sin_respaldo: list[str] = []

    for ventana in ventanas:
        accion = reparto[ventana]
        if accion is None:
            nunca.append(ventana)
        elif accion == conteos.ACCION_VACIA:
            vacias.append(ventana)
        elif accion == conteos.ACCION_FALLO:
            fallidas.append(ventana)
        elif accion in _ACCIONES_QUE_AFIRMAN_COBERTURA:
            try:
                paginas_redactadas.cobertura(
                    conn, ventana=ventana, fuente=fuente, endpoint=endpoint
                )
            except paginas_redactadas.CoberturaIrreconciliable:
                sin_respaldo.append(ventana)
            else:
                cubiertas.append(ventana)
        else:  # pragma: no cover - el conjunto de acciones es cerrado
            # Explícito, como `_CONTADOR`: una acción nueva tiene que romper
            # aquí en vez de desaparecer del reparto y hacer que las cinco
            # ramas dejen de sumar el denominador en silencio.
            raise ValueError(
                f"la ventana {ventana!r} tiene la accion {accion!r}, que "
                f"esta función no sabe clasificar"
            )

    # Las cifras, aparte y con su tipo: el resultado mezcla enteros, listas y
    # un booleano, y la comprobación de abajo sólo suma enteros.
    cifras: dict[str, int] = {
        "dias_pedidos": len(dias),
        "cubiertos": len(cubiertas),
        "vacios": len(vacias),
        "fallidos": len(fallidas),
        "nunca_intentados": len(nunca),
        "sin_respaldo_en_l0": len(sin_respaldo),
    }
    resultado = {
        "desde": desde.isoformat(),
        "hasta": hasta.isoformat(),
        **cifras,
        "ventanas_fallidas": fallidas,
        "ventanas_sin_respaldo_en_l0": sin_respaldo,
        "tramos_nunca_intentados": tramos(nunca),
        "completo": not (nunca or fallidas or sin_respaldo),
    }

    # La partición, comprobada donde se construye: si las cinco ramas dejaran
    # de sumar el denominador, la cifra publicada tendría un agujero silencioso
    # del tamaño de la diferencia.
    repartidos = (
        cifras["cubiertos"]
        + cifras["vacios"]
        + cifras["fallidos"]
        + cifras["nunca_intentados"]
        + cifras["sin_respaldo_en_l0"]
    )
    if repartidos != cifras["dias_pedidos"]:
        raise ValueError(
            f"el reparto de [{desde.isoformat()}, {hasta.isoformat()}] "
            f"clasifica {repartidos} días de los {cifras['dias_pedidos']} "
            f"del calendario: faltan {cifras['dias_pedidos'] - repartidos}"
        )
    return resultado


#: La frase que dice POR QUÉ un día que el libro da por traído no cuenta como
#: cubierto. Nombrada aparte porque es texto publicado que un test tiene que
#: poder exigir: nombrar el día no basta --sobre un rango de un solo día todos
#: los motivos lo nombran--, y esto es lo único que ningún otro motivo dice.
MOTIVO_SIN_RESPALDO = "constan traídos en el libro y L0 no los sostiene"


def motivos_de_salida(resumen: dict) -> list[str]:
    """Por qué este barrido no puede salir con código 0. Vacía si puede.

    No consulta nada: lee el resumen que se le pasa.

    Qué rama puede alcanzar cada llamante, dicho porque a una no llega ninguno
    ("no" significa que el llamante no puede producirla, no que no esté
    probada):

        rama                     barrer              --completitud
        fallos                   sí, redundante      no: `_main` la fija a 0
        dias != dias_pedidos     sí: cliente parado  no: `_main` las iguala
        nunca_intentados         sí                  sí
        fallidos (del libro)     sí                  sí
        sin_respaldo_en_l0       sí                  sí
        guarda de cierre         no con estas cinco  no

    Por qué se quedan estas dos. `fallos` es redundante por
    pertenencia --todo día que falló pasó por el libro-- pero dice otra cosa: lo
    que rompió ESTA invocación, frente a lo que consta roto de pasadas
    anteriores. `dias != dias_pedidos` pasa cuando el cliente se para y el bucle sale
    antes de acabar el rango (diseño T1 §2.1): dice hasta dónde llegó, y tiene
    que ser ruidosa en vez de salir en verde con un denominador más pequeño.

    Cada motivo lleva su denominador: "200 de 365", no "200"."""
    completitud = resumen["completitud"]
    motivos: list[str] = []

    if resumen["fallos"]:
        motivos.append(
            f"{resumen['fallos']} de {resumen['dias']} días fallaron: "
            f"{', '.join(resumen['ventanas_con_fallo'])}"
        )
    if resumen["dias"] != resumen["dias_pedidos"]:
        motivos.append(
            f"el barrido recorrió {resumen['dias']} días de los "
            f"{resumen['dias_pedidos']} del rango pedido"
        )
    if completitud["nunca_intentados"]:
        tramos = ", ".join(
            desde if desde == hasta else f"{desde}..{hasta}"
            for desde, hasta in completitud["tramos_nunca_intentados"]
        )
        motivos.append(
            f"{completitud['nunca_intentados']} de los "
            f"{completitud['dias_pedidos']} días de "
            f"[{completitud['desde']}, {completitud['hasta']}] no se han "
            f"intentado nunca: {tramos}"
        )
    # Los fallidos DEL RANGO, que no son los de `resumen["fallos"]`: ése cuenta
    # los que falló esta invocación, y éste incluye los que dejó fallidos una
    # pasada anterior. El rango no está completo por su culpa igual.
    if completitud["fallidos"]:
        motivos.append(
            f"{completitud['fallidos']} de los "
            f"{completitud['dias_pedidos']} días de "
            f"[{completitud['desde']}, {completitud['hasta']}] constan "
            f"fallidos en el libro: "
            f"{', '.join(completitud['ventanas_fallidas'])}"
        )
    if completitud["sin_respaldo_en_l0"]:
        motivos.append(
            f"{completitud['sin_respaldo_en_l0']} de los "
            f"{completitud['dias_pedidos']} días "
            f"{MOTIVO_SIN_RESPALDO}: "
            f"{', '.join(completitud['ventanas_sin_respaldo_en_l0'])}"
        )
    # La guarda de cierre: que `completo` sea falso y no haya ni un motivo
    # sería un bug de esta función -- salida cero sobre un rango que la consulta
    # acaba de declarar incompleto, el defecto entero por la puerta de atrás. No
    # se puede provocar con las cinco ramas de hoy; está para que una rama nueva
    # no se cuele en silencio.
    if not completitud["completo"] and not motivos:
        motivos.append(
            f"el rango [{completitud['desde']}, {completitud['hasta']}] no "
            f"está completo: {completitud['cubiertos']} cubiertos y "
            f"{completitud['vacios']} vacíos de {completitud['dias_pedidos']}"
        )
    return motivos


#: El nombre de antes de O1, que siguen usando `_main` y los tests: la
#: función se hizo pública para `comandos/cola.py` (decide `completar` o
#: `fallar` con ella) y el alias evita mover nada más.
_motivos_de_salida = motivos_de_salida


def barrer(
    conn: psycopg.Connection,
    cliente: Cliente,
    *,
    desde: date,
    hasta: date,
    page_size: int = paginas_redactadas.PAGE_SIZE_POR_DEFECTO,
    al_completar: Callable[[ResultadoDia], None] | None = None,
) -> dict:
    """Barre `[desde, hasta]` día a día y devuelve el resumen.

    El resumen reparte los días por acción (`ingeridas`, `repaginadas`,
    `sin_cambios`, `vacias`, `fallos`) y lleva `dias` y `ventanas_con_fallo`.
    `vacias` va aparte de `fallos`: un día vacío confirmado no es algo que haya
    salido mal. Precondiciones: `conn.autocommit` False y sin transacción en
    curso; lanza `ValueError` si no. Transacción: confirma una vez por día,
    deshace la del día que falla y devuelve la conexión igual que la recibió.

    Y describe el RANGO, no sólo la invocación: los contadores de arriba los
    produce el propio bucle, así que ninguno puede delatar que el bucle cubriera
    menos días de los pedidos. A eso se añaden `desde`/`hasta`, `dias_pedidos`
    --el denominador, contado sobre el calendario-- y `completitud`, el reparto
    **releído del libro y de L0** al terminar: lo único del resumen que puede
    contradecir a los contadores, y por eso lo único que decide la salida.

    `al_completar(resultado)` se llama según cada día se confirma, no al final:
    lo anotado antes de un fallo es estado real, y un informe emitido sólo al
    devolver se lo lleva por delante la excepción.

    Con el cliente parado (`Cliente.parada`, un bloqueo del WAF o su tope)
    el bucle sale tras anotar ese día: los que quedan no tienen fila y
    `completitud` los cuenta como nunca intentados.

    Por qué la garantía es sobre el NÚMERO y no sobre el contenido: una
    corrección que no mueva el conteo es invisible a la sonda, y re-barrer no lo
    mitiga porque repite la misma sonda. Detectarlo exigiría volver a traer el
    día y comparar hashes aunque el conteo cuadre, que es una decisión de diseño
    del re-barrido periódico y no algo que colar aquí."""
    if conn.autocommit:
        raise ValueError(
            "barrer necesita una conexión con autocommit=False: el barrido "
            "confirma una vez por día, y con autocommit=True no hay "
            "transacción que controlar"
        )
    if conn.info.transaction_status != psycopg.pq.TransactionStatus.IDLE:
        raise ValueError(
            "barrer necesita una conexión sin transacción en curso: "
            "confirma una vez por día y deshace la del día que falla, así "
            "que arrastraría -- confirmándolo o descartándolo -- cualquier "
            "trabajo pendiente de quien llama"
        )
    dias = dias_del_rango(desde, hasta)

    # Los contadores y la lista de fallos, aparte y con su tipo, mientras el
    # bucle los mueve; el resumen que mezcla los dos se compone al terminar.
    contadores: dict[str, int] = {
        "dias": 0,
        "ingeridas": 0,
        "repaginadas": 0,
        "sin_cambios": 0,
        "vacias": 0,
        "fallos": 0,
    }
    ventanas_con_fallo: list[str] = []

    for dia in dias:
        empieza = time.monotonic()
        resultado = _barrer_dia(conn, cliente, dia, page_size=page_size)
        # Deliberadamente **fuera** de cualquier `except`: si anotar falla, el
        # barrido se cae. `_barrer_dia` ya convirtió en `ResultadoDia` todo lo
        # que la fuente puede hacer mal, así que lo único que queda aquí es que
        # la fila no case con lo que la tabla acepta -- un bug nuestro, y
        # tragarlo daría un barrido que sigue sin dejar constancia de nada.
        conteos.registrar_observacion(
            conn,
            ventana=resultado.ventana,
            accion=resultado.accion,
            total_elements=resultado.total_elements,
            error=resultado.error,
            error_accion=resultado.error_accion,
        )
        conn.commit()

        contadores["dias"] += 1
        contadores[_CONTADOR[resultado.accion]] += 1
        if resultado.accion == conteos.ACCION_FALLO:
            ventanas_con_fallo.append(resultado.ventana)
        # Después de confirmar: lo que se informa es lo que ya es
        # duradero, no lo que se espera que lo sea.
        log.log(
            logging.WARNING if resultado.accion == conteos.ACCION_FALLO else logging.INFO,
            "barrido.dia",
            extra={"campos": {"fuente": "bdns", **resultado._asdict(),
                              "segundos": round(time.monotonic() - empieza, 3)}})
        if al_completar is not None:
            al_completar(resultado)
        # Después de anotar el día: con el cliente parado (un bloqueo del WAF o
        # su tope), cada día que quedara pediría en balde y dejaría en el libro
        # una fila `ClienteParado`. El resto del rango queda sin intentar, y
        # `motivos_de_salida` lo dice por la rama `dias != dias_pedidos`.
        if cliente.parada is not None:
            break  # el cliente se paró: lo que queda del rango, sin pedir

    # El denominador se cuenta sobre el calendario, no sobre las vueltas del
    # bucle: si el bucle dejara de cubrir su rango, `dias` y `dias_pedidos` se
    # separarían y `_motivos_de_salida` lo convertiría en salida distinta de 0.
    resumen: dict[str, object] = {**contadores, "ventanas_con_fallo": ventanas_con_fallo}
    resumen["desde"] = desde.isoformat()
    resumen["hasta"] = hasta.isoformat()
    resumen["dias_pedidos"] = len(dias)
    # Releído del libro y de L0, no copiado de los contadores de arriba:
    # una cifra que se comprueba a sí misma no comprueba nada.
    completitud = completitud_del_rango(conn, desde=desde, hasta=hasta)
    resumen["completitud"] = completitud
    # En WARNING si el rango no quedó completo: es lo que pone la salida en rojo.
    completo = bool(completitud["completo"])
    log.log(logging.INFO if completo else logging.WARNING, "barrido.rango",
            extra={"campos": {"fuente": "bdns", **resumen}})
    # La lectura de completitud deja una transacción abierta (es del llamante,
    # y ni `reparto_del_rango` ni `paginas_redactadas.cobertura` la cierran).
    # `barrer` sí es dueña de la suya y devuelve la conexión como la exige a la
    # entrada.
    conn.rollback()
    return resumen


def _informar(resultado: ResultadoDia) -> None:
    """Una línea por día, según se confirma.

    Un día con conteo lo enseña; uno sin él enseña el motivo, y el de la sonda
    y el de lo que vino después se dicen por separado porque no se arreglan
    igual."""
    motivo = resultado.error_accion or resultado.error
    if resultado.accion == conteos.ACCION_FALLO:
        conteo = (
            "" if resultado.total_elements is None
            else f" (la sonda declaró {resultado.total_elements})"
        )
        print(f"{resultado.ventana}: FALLO{conteo} -- {motivo}")
    elif resultado.accion == conteos.ACCION_VACIA:
        print(f"{resultado.ventana}: vacia -- {motivo}")
    else:
        print(
            f"{resultado.ventana}: {resultado.accion} "
            f"({resultado.total_elements} registros)"
        )


def _informar_completitud(completitud: dict) -> None:
    """El parte del RANGO, con su denominador en cada línea.

    Por qué: toda cifra publicada lleva su denominador y el nombre de su
    población. "165" no es un resultado; "165 de 365 días de [2025-01-01,
    2025-12-31]" sí."""
    total = completitud["dias_pedidos"]
    print(
        f"completitud de [{completitud['desde']}, {completitud['hasta']}] "
        f"-- {total} días:"
    )
    for clave, nombre in (
        ("cubiertos", "cubiertos (L0 los sostiene)"),
        ("vacios", "vacíos confirmados por la fuente"),
        ("fallidos", "fallidos"),
        ("sin_respaldo_en_l0", "traídos según el libro y sin respaldo en L0"),
        ("nunca_intentados", "NUNCA INTENTADOS (no hay fila en el libro)"),
    ):
        print(f"  {completitud[clave]:>6} de {total}  {nombre}")
    for desde, hasta in completitud["tramos_nunca_intentados"]:
        print(f"  sin intentar: {desde} .. {hasta}")
    print(f"  completo: {completitud['completo']}")


def _main() -> None:
    """Punto de entrada: aplica las migraciones pendientes y barre un rango de
    días contra la base configurada en `BOE_AGENT_DSN`. Antes de aplicar toma
    el cerrojo de corrida; si otra corrida lo tiene, el comando sale con 3
    (`registro.correr`).

    Un script, no un CLI: sin argparse. El rango son dos fechas ISO, explícitas
    a propósito -- no hay "ventana activa" implícita. Sale con código distinto
    de cero si algún día falló o si el rango quedó incompleto.

        python -m boe_agent.comandos.barrido --completitud 2025-01-01 2025-12-31

    **`--completitud` es de sólo lectura, y eso incluye no aplicar
    migraciones**: lo que necesita de la base lo comprueba con `exigir_tablas`.
    Aplicarlas congelaría sus checksums --fichero entero, comentarios
    incluidos-- para siempre, que es la acción más irreversible del proyecto, y
    lo haría antes de leer una sola fila. Cuesta cero peticiones a BDNS.

    Por qué el código de salida mira el rango y no sólo el bucle: a 365 días el
    modo de fallo dominante no es el día que falló sino el día que no se
    intentó, y ése no lo cuenta `fallos`."""
    modo_completitud = len(sys.argv) == 4 and sys.argv[1] == "--completitud"
    if not modo_completitud and len(sys.argv) != 3:
        raise SystemExit(
            "uso: python -m boe_agent.comandos.barrido AAAA-MM-DD AAAA-MM-DD\n"
            "     python -m boe_agent.comandos.barrido --completitud "
            "AAAA-MM-DD AAAA-MM-DD"
        )
    desde = date.fromisoformat(sys.argv[-2])
    hasta = date.fromisoformat(sys.argv[-1])

    conn = conectar() if modo_completitud else abrir()
    try:
        if modo_completitud:
            # Aquí NO se llama a `aplicar`, y ese hueco es el punto: lo que
            # hace falta para contestar se comprueba, no se fabrica.
            try:
                exigir_tablas(conn, TABLAS_DE_COMPLETITUD)
            except EsquemaIncompleto as falta:
                raise SystemExit(str(falta)) from falta
            completitud = completitud_del_rango(conn, desde=desde, hasta=hasta)
            conn.rollback()
            _informar_completitud(completitud)
            motivos = _motivos_de_salida(
                {
                    "dias": completitud["dias_pedidos"],
                    "dias_pedidos": completitud["dias_pedidos"],
                    "fallos": 0,
                    "ventanas_con_fallo": [],
                    "completitud": completitud,
                }
            )
        else:
            # La conexión del modo que barre vino de `abrir`, que tomó el
            # cerrojo de corrida y aplicó las migraciones pendientes: va a
            # escribir en L0 y en el libro, así que el esquema que necesita es
            # suyo de crear. La asimetría con la rama de arriba es el punto.
            with Cliente() as cliente:
                resumen = barrer(
                    conn, cliente, desde=desde, hasta=hasta, al_completar=_informar
                )
            print({c: v for c, v in resumen.items() if c != "completitud"})
            _informar_completitud(resumen["completitud"])
            motivos = _motivos_de_salida(resumen)
    finally:
        conn.close()

    if motivos:
        raise SystemExit("; ".join(motivos))


if __name__ == "__main__":
    from boe_agent.comandos import registro

    registro.correr("barrido", _main, argumentos=sys.argv[1:])
