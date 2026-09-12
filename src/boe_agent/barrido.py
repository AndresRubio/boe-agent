"""El barrido de días: sondear cada día, comparar contra lo que L0
sostiene de verdad, y volver a paginar solo lo que haya cambiado.

BDNS no expone ninguna marca de modificación y sus datos están
"sometidos a correcciones": un día ya ingerido puede ganar registros
semanas o meses después (medido: +13,9% en 24 horas ocho días después de
la fecha de concesión, y un día de hace catorce meses ganando un
registro). La única manera de enterarse es preguntar por el día otra vez.
Hacerlo trayéndolo entero costaría cientos de peticiones por día; la
sonda de `pageSize=1` cuesta una y devuelve el mismo `totalElements` que
el recorrido completo (medido sobre cinco tamaños de página en dos días
distintos).

**La línea base es `l0.cobertura()`, nunca un conteo guardado en el libro
de conteos.** Esa decisión está tomada en
`.superpowers/sdd/unidad-3-conteos/PLAN.md` y aquí no se rediscute, pero
conviene tener delante por qué, porque el atajo es tentador: si la
comparación fuera contra el último conteo que este mismo barrido anotó,
un día cuya sonda funcionó pero cuyo re-paginado se cayó a mitad volvería
a sondear el mismo número, coincidiría consigo mismo y quedaría "sin
cambios" para siempre sobre un agujero. Preguntarle a la tabla lo que de
verdad tiene es lo que hace que ese día se cure solo.

El libro de conteos (`db.conteos`) no es entonces la línea base, sino la
constancia: qué se sondeó, cuándo, y qué se hizo al respecto -- lo único
que L0 no puede contestar, porque un día comprobado y sin cambios no
escribe nada en L0. Un día cada vez, con su propio commit y su propio
informe, para que una caída a mitad del barrido deje escrito todo lo que
llegó a hacerse.

Qué se anota de cada día, en la `accion` del libro:

    ingerida     la ventana no tenía nada en L0; se trajo entera
    repaginada   L0 tenía algo que no cuadraba con la sonda; se rehízo
    sin_cambios  L0 cuadraba; no se escribió nada, pero consta que se miró
    vacia        la fuente declara el día sin registros **y L0 tampoco
                 tiene nada suyo**. Un 0 no se guarda nunca como conteo, y
                 un día vacío no es representable en L0, así que esta fila
                 es el único sitio de todo el sistema donde eso puede
                 constar. Si L0 sí tiene registros del día, el mismo 0 es
                 una contradicción y se anota como `fallo`
    fallo        no se pudo terminar, o lo declarado contradice lo
                 almacenado. Si falló la sonda no hay conteo; si falló lo
                 de después, el conteo de la sonda se anota igualmente y
                 el motivo va en `error_accion`

Este módulo depende de que `db.conteos` ofrezca las cinco acciones y el
parámetro `error_accion`.

**Qué garantiza este barrido, y qué no** -- dicho aquí porque es lo que
la unidad 4 va a dar por sabido. Garantiza que, para cada ventana del
rango barrido, L0 está al día en el **número** de registros que la fuente
declara. No garantiza que esté al día en su **contenido**: una corrección
en el sitio que no mueva el conteo es invisible a la sonda y hoy no hay
nada que la detecte (ver `barrer`). Y `fallos: 0` significa "ningún día
dejó una contradicción ni un error sin resolver", no "todo se volvió a
descargar".
"""

import sys
from collections.abc import Callable
from datetime import date, timedelta
from typing import NamedTuple

import httpx
import psycopg
from psycopg import sql

from boe_agent.db import conteos, l0
from boe_agent.db.conexion import conectar
from boe_agent.db.migraciones import DIRECTORIO_POR_DEFECTO, aplicar
from boe_agent.errores import ErrorIngesta
from boe_agent.fuentes import bdns
from boe_agent.http import Cliente, RespuestaInvalida

#: Lo que un día puede lanzar sin que eso tumbe el barrido: se anota como
#: fallo, se sigue con el día siguiente y el resumen lo cuenta.
#:
#: `ErrorIngesta` es la base de los fallos esperados de ingesta, pero no
#: llega: **un fallo de transporte no es `ErrorIngesta`**. `http.Cliente`
#: lo reintenta y, agotados los reintentos, lo vuelve a lanzar crudo
#: (`_REINTENTABLES` incluye `httpx.TransportError` pero no lo envuelve).
#: Un corte de red de dos segundos en mitad de un barrido del histórico
#: dejaría 1.700 días sin barrer y una excepción cruda en la consola, que
#: es exactamente lo que "un día que falla no aborta el barrido" prohíbe.
#: Por eso se nombra aquí, aunque obligue a este módulo a conocer `httpx`:
#: la alternativa -- envolverlo en `http.py` -- es un cambio en un fichero
#: que esta tarea no puede tocar, y queda anotado en el informe.
#:
#: Lo que **no** entra: cualquier otra excepción. Un `KeyError`, un
#: `ValueError` de uso de la API interna o un fallo de la base de datos
#: son bugs, y un bug tragado por el `except` de un orquestador se
#: convierte en un día saltado con parte de salud. Suben crudos y paran el
#: barrido, igual que `l0._CHECKS_DE_ESTE_CODIGO` sube crudo.
_FALLOS_DE_UN_DIA = (ErrorIngesta, httpx.TransportError)

#: La excepción a lo anterior: `ErrorIngesta` que describen un bug
#: **nuestro** y no una anomalía de la fuente. Se comprueban antes y suben
#: crudas, tumbando el barrido.
#:
#: `l0` ya dejó escrito el razonamiento en `_CHECKS_DE_ESTE_CODIGO`: "la
#: unidad 3 es el orquestador, y su `except ErrorIngesta` significa 'la
#: fuente devolvió algo raro: anótalo y sigue'. Un hash roto entrando por
#: esa puerta se saltaría la página y el proceso continuaría con la
#: función estropeada". Estas dos entran por esa puerta por herencia, y no
#: deben:
#:
#: - `PersonaFisicaEnL0` salta cuando el filtro de alcance **no se ha
#:   aplicado**. Protege la restricción vinculante del proyecto (ninguna
#:   persona física en ninguna capa), así que un día anotado como "malo" y
#:   1.715 reintentos más con el mismo filtro roto es exactamente el
#:   tratamiento equivocado. No hay fuga -- la guarda corre antes de tocar
#:   la base --, pero sí hay un programa roto aporreando una API pública
#:   detrás de un WAF.
#: - `ContenidoAlterado` dice que lo que Postgres devuelve no son los
#:   bytes que se hashearon. De esa afirmación depende que la unidad 4
#:   pueda re-parsear L0 sin red; seguir barriendo es seguir escribiendo
#:   filas que nadie podrá volver a leer.
#:
#: Que estén aquí y no en `l0` como excepciones ajenas a `ErrorIngesta` es
#: una decisión de esta unidad: son fallos esperados *de ingesta* para
#: quien los lanza, y bugs para quien orquesta.
_BUGS_QUE_NO_SE_ANOTAN = (l0.PersonaFisicaEnL0, l0.ContenidoAlterado)

#: Nombre del contador del resumen para cada `accion` del libro.
#: Explícito, como `l0._CONTADOR`: una acción nueva tiene que romper aquí
#: en vez de dejar de contarse en silencio.
_CONTADOR = {
    conteos.ACCION_INGERIDA: "ingeridas",
    conteos.ACCION_REPAGINADA: "repaginadas",
    conteos.ACCION_SIN_CAMBIOS: "sin_cambios",
    conteos.ACCION_VACIA: "vacias",
    conteos.ACCION_FALLO: "fallos",
}


class ResultadoDia(NamedTuple):
    """Lo que le pasó a un día del barrido, tal y como se anota en el
    libro. Viaja entero al callback de progreso -- igual que
    `bdns.PaginaConcesiones` viaja entero a `al_recibir` -- para que quien
    informa no tenga que recomponerlo de varios argumentos sueltos.

    Los dos motivos de fallo van en columnas distintas porque son cosas
    distintas, y la diferencia es operativa:

    - `error` es por qué la **sonda** no dio número. No hay conteo que
      anotar, y el día se vuelve a intentar en el siguiente barrido.
    - `error_accion` es por qué falló **lo que se hizo después** de una
      sonda que sí dio número. El conteo se anota igualmente: es
      justamente el día cuyo conteo se movió lo bastante como para
      disparar el re-paginado, o sea el día que el historial de conteos
      existe para registrar. Perderlo por el fallo de lo que vino después
      sería tirar el dato por el que se hizo la petición.

    Y el texto tiene que ser lo bastante concreto como para actuar: un
    re-paginado que murió en un timeout se reintenta en el siguiente
    barrido, mientras que un día que sigue sin cuadrar después de una
    pasada **no** se puede re-paginar en bucle. Quien lea el libro tiene
    que poder distinguirlos, y lo único que se lo dice es este texto."""

    ventana: str
    accion: str
    total_elements: int | None
    error: str | None = None
    error_accion: str | None = None


def dias_del_rango(desde: date, hasta: date) -> list[date]:
    """Los días de `[desde, hasta]`, los dos extremos incluidos.

    Aritmética de `date` y `timedelta`, nunca de cadenas, y esto es una
    guarda, no un detalle de estilo: **esta unidad es la primera del
    proyecto que fabrica fechas** en vez de leerlas de un fixture, y la
    fuente no avisa cuando una sale mal. Medido en vivo el 2026-09-12,
    `fechaDesde=fechaHasta=32/13/2025` no da error: BDNS hace rodar el
    desbordamiento hacia adelante y responde 200 con 7 registros del
    2026-02-01. Un conteo real, verosímil, y de otro día. Con `date` esa
    fecha no se puede ni construir.

    Un rango al revés no devuelve una lista vacía: lanza. Un barrido de
    cero días informaría "0 días, 0 fallos" -- un parte de salud sobre un
    rango que nadie ha mirado, que es justamente el falso "todo en orden"
    que esta unidad existe para impedir."""
    if hasta < desde:
        raise ValueError(
            f"el rango va al revés: desde={desde.isoformat()} es posterior "
            f"a hasta={hasta.isoformat()}; un barrido de cero días "
            f"informaría de que todo está en orden sin haber mirado nada"
        )
    return [desde + timedelta(days=n) for n in range((hasta - desde).days + 1)]


def _sondear(cliente: Cliente, dia: date) -> int:
    """El conteo que la fuente declara para `dia`, o una excepción.

    Va por `bdns.contar_dia` -- que recibe un `date` y formatea en el
    único sitio guardado -- y no por `contar_concesiones` con cadenas a
    mano: ver `dias_del_rango`.

    **Un 0 nunca es un conteo**: se lanza `VentanaVacia`, y quien llama lo
    anota como `vacia`. Tres razones que se apilan: la columna no puede
    guardarlo (`conteos_dia_total_elements_positivo`); un día vacío
    tampoco es representable en L0 (`l0_paginas_pagina_no_vacia` lo
    prohíbe y `recorrer_dia` lanza), así que aceptarlo como conteo dejaría
    al barrido intentando ingerir un día imposible en cada pasada; y desde
    aquí un `totalElements: 0` con status 200 es indistinguible de una de
    las cinco formas que tiene esta API de fallar sin decirlo.

    Un negativo es otra cosa: no es un día vacío, es una respuesta que no
    tiene sentido, y se trata como lo que es -- un fallo de la fuente.
    `_leer_sobre` comprueba que `totalElements` sea un entero, no que
    signifique algo, que es también por lo que `l0_paginas` necesita su
    propio CHECK contra los negativos."""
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

    Delega en `l0.tiene_observaciones`, que es donde vive el conocimiento
    de la tabla: hasta la ronda de correcciones esta función llevaba su
    propia consulta contra `l0._TABLA` -- un nombre privado de otro
    módulo --, y C1 la convirtió en una guarda de carga, así que ya no era
    un atajo aceptable.

    El barrido la necesita para dos decisiones distintas, y conviene
    verlas juntas porque la segunda es la que se nos pasó:

    1. Qué `accion` anotar cuando hay que traer el día: `ingerida` si no
       había nada, `repaginada` si lo que había no cuadraba. Deducirlo de
       los contadores de `ingerir_dia` ("todas las páginas nuevas"
       *parece* "nunca visto") acierta casi siempre, y se equivoca con un
       día ya traído con otro `pageSize`.
    2. Si un `totalElements: 0` es un hecho o una contradicción. Ver
       `_barrer_dia`."""
    return l0.tiene_observaciones(
        conn,
        ventana=ventana,
        fuente=l0.FUENTE_BDNS,
        endpoint=bdns.ENDPOINT_CONCESIONES,
    )


def _describir(exc: BaseException) -> str:
    """El texto que va al libro. Lleva el tipo además del mensaje: los
    mensajes de esta base de código son explícitos, pero `ConnectError('')`
    existe y una fila que solo diga `''` no sirve para decidir nada."""
    return f"{type(exc).__name__}: {exc}"


def _barrer_dia(
    conn: psycopg.Connection, cliente: Cliente, dia: date, *, page_size: int
) -> ResultadoDia:
    """Sondea `dia`, lo compara contra L0, lo re-pagina si hace falta, y
    devuelve lo que hay que anotar -- también cuando sale mal.

    Los fallos se devuelven como resultado en vez de subir porque **un
    día que falla no puede tumbar el barrido**, y porque dónde falló
    decide qué se anota: si falló la sonda no hay conteo, y si falló lo
    de después sí lo hay y sería un desperdicio perderlo. Ver
    `ResultadoDia`.

    Lo que no se atrapa es cualquier cosa fuera de `_FALLOS_DE_UN_DIA`:
    un bug tragado aquí se convertiría en un día saltado con parte de
    salud.

    **El conteo que se anota de un día re-paginado es el del recorrido, no
    el de la sonda.** Los dos pueden diferir, y no es un error: entre la
    sonda y el recorrido pasan segundos en los que el día puede moverse, y
    lo que el libro tiene que poder contar es lo que de verdad se trajo.
    La divergencia es información -- así es como se mide la velocidad a la
    que se mueve un día --, no algo que cuadrar.

    **Después de re-paginar se vuelve a preguntar por la cobertura, y solo
    se re-pagina una vez.** Preguntar es obligatorio: sin esa segunda
    consulta, el barrido informaría "re-paginado, todo en orden" de un día
    que L0 sigue sin poder declarar, que es el falso parte de salud que
    esta unidad existe para impedir. Y una sola vez, porque re-paginar
    vuelve a pedir todas las páginas del día, y eso basta para que
    `cobertura` vuelva a cuadrar en casi todos los casos, pero no en uno:

    - Un día que *crece* ocupando más páginas, o que *encoge sin perder
      ninguna*, converge con ese único re-paginado: `guardar_pagina`
      compara también el `total_elements` que declara la ventana, no
      solo el contenido y los descartes, así que ninguna página vigente
      se queda con el total anterior. Hasta la corrección de
      `l0.guardar_pagina` (unidad 3) no era así: un día multipágina que
      crecía no cuadraba nunca, por muchas veces que se re-paginase
      (medido entonces: tres pasadas seguidas sin mover nada), y este
      párrafo daba ese caso por un límite tan definitivo como el
      siguiente. Ya no lo es --
      `test_un_dia_multipagina_que_crece_vuelve_a_cuadrar` lo comprueba
      contra `cobertura`, no contra un contador.
    - Un día que *encoge perdiendo una página entera* no converge nunca:
      esa página deja de pedirse, su última observación se queda en L0
      declarando el total viejo mientras las demás declaran el nuevo, y
      `cobertura` ve dos totales conviviendo para siempre. No es un
      límite de la comparación de `guardar_pagina`: es que L0 no borra
      ni caduca ninguna observación, y arreglarlo exigiría que supiera
      hacerlo. Fijado en
      `test_un_dia_multipagina_que_pierde_una_pagina_no_cuadra_pero_no_se_da_por_bueno`.
      Y tiene coste, que conviene saber antes de programar un cron: ese
      día **vuelve a pedir todas sus páginas en cada barrido** (la sonda
      no cuadra, así que se re-pagina; el re-paginado no arregla nada) y
      deja el código de salida en rojo indefinidamente. Medido por la
      revisión de rama: tres barridos seguidos, dos peticiones de página
      cada uno, tres filas `fallo`.

    En ese único caso el día se anota como fallo con su motivo y el
    barrido sigue: se informa de lo que no se ha podido arreglar, en vez
    de arreglarlo mal o de callarlo."""
    ventana = dia.isoformat()

    try:
        declarado = _sondear(cliente, dia)
    except bdns.VentanaVacia as exc:
        # Un cero significa dos cosas opuestas según lo que L0 tenga, y
        # hay que preguntárselo antes de clasificar.
        #
        # Si la ventana nunca se vio, es un hecho comprobado: `vacia`, que
        # no cuenta como fallo, no deja el CLI en rojo y cuenta como
        # verificación para el re-barrido periódico. Un domingo sin
        # concesiones no puede tener un cron en rojo para siempre, y esta
        # fila es además el **único sitio de todo el sistema** donde ese
        # día puede constar: `l0_paginas_pagina_no_vacia` hace que una
        # ventana de cero registros no sea representable en L0.
        #
        # Si L0 **ya sostiene registros** de esa ventana, es una
        # contradicción: lo almacenado y lo declarado no pueden ser los
        # dos ciertos. O el día encogió a cero -- y entonces hay que
        # decidir qué se hace con lo que ya hay, decisión que no es de
        # este barrido -- o es una de las cinco formas que esta API tiene
        # de fallar sin decirlo (ver `_sondear`). Desde aquí no se
        # distinguen, y las dos piden mirada humana: `fallo`, para que
        # cuente en el parte y el CLI salga distinto de cero. Llamarlo
        # `vacia` era informar de normalidad mientras `l0.cobertura`
        # seguía publicando la cifra vieja -- el crítico C1 de la revisión
        # de rama, y la forma exacta del defecto de la casa.
        #
        # No se re-pagina en ninguno de los dos casos: traer un día que la
        # fuente declara vacío solo puede volver a lanzar `VentanaVacia`.
        # Y el día contradictorio seguirá dando `fallo` en cada barrido
        # mientras dure la contradicción -- el cron se queda en rojo. Es
        # deliberado y es el punto: nadie puede cerrar esto sin mirarlo,
        # porque cerrarlo significa decidir qué se hace con lo que L0 ya
        # tiene, y eso no es una decisión de un barrido automático.
        if _hay_observaciones(conn, ventana=ventana):
            return ResultadoDia(
                ventana, conteos.ACCION_FALLO, None, error=_describir(exc)
            )
        return ResultadoDia(ventana, conteos.ACCION_VACIA, None, error=_describir(exc))
    except _FALLOS_DE_UN_DIA as exc:
        # Aquí no hace falta la cláusula de `_BUGS_QUE_NO_SE_ANOTAN` que
        # sí lleva el bloque de abajo: la sonda es una petición HTTP y una
        # comparación, no toca ni el filtro de alcance ni la base de
        # datos, así que no puede lanzar ninguno de esos dos. Se comprobó
        # quitándola del otro sitio y aquí: allí dos tests se ponen rojos,
        # aquí ninguno. Una guarda que ningún test puede ejercitar es
        # precisamente lo que este proyecto no se puede permitir.
        return ResultadoDia(ventana, conteos.ACCION_FALLO, None, error=_describir(exc))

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
            error_accion=_describir(exc),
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
        almacenada = l0.cobertura(conn, ventana=ventana)
    except l0.CoberturaIrreconciliable:
        # El rollback no descarta nada de nadie: `barrer` exige que la
        # conexión llegue sin transacción en curso, el día anterior cerró
        # con `commit` y de este todavía no se ha escrito nada. Esa
        # precondición es justo lo que hace seguro este rollback -- sin
        # ella estaría tirando el trabajo pendiente del llamante, que es
        # el defecto por el que `l0.cobertura` tuvo que quitar el suyo.
        #
        # Y hace falta: este es
        # el único sitio del barrido donde se sigue usando la conexión
        # después de tragarse una excepción, así que si el motivo de la
        # negativa hubiera sido un fallo de la base (un `statement_timeout`
        # en esa consulta, por ejemplo), la transacción quedaría abortada y
        # la siguiente sentencia -- la de `_hay_observaciones` -- fallaría
        # con `InFailedSqlTransaction`, fuera ya del `except` de un día y
        # llevándose por delante el barrido entero.
        conn.rollback()
        almacenada = None

    if almacenada is not None and almacenada["total_elements"] == declarado:
        return ResultadoDia(ventana, conteos.ACCION_SIN_CAMBIOS, declarado, None)

    accion = (
        conteos.ACCION_REPAGINADA
        if _hay_observaciones(conn, ventana=ventana)
        else conteos.ACCION_INGERIDA
    )
    resumen = l0.ingerir_dia(conn, cliente, dia, page_size=page_size)
    # Si esto lanza, el día se anota como fallo: se re-paginó una vez y
    # sigue sin poder declarar cobertura.
    l0.cobertura(conn, ventana=ventana)
    return ResultadoDia(ventana, accion, resumen["total_elements"], None)


def barrer(
    conn: psycopg.Connection,
    cliente: Cliente,
    *,
    desde: date,
    hasta: date,
    page_size: int = l0.PAGE_SIZE_POR_DEFECTO,
    al_completar: Callable[[ResultadoDia], None] | None = None,
) -> dict:
    """Barre `[desde, hasta]` día a día y devuelve el resumen.

    El resumen reparte los días por acción (`ingeridas`, `repaginadas`,
    `sin_cambios`, `vacias`, `fallos`) y lleva además `dias` y
    `ventanas_con_fallo`. `vacias` va aparte de `fallos` a propósito: un
    día vacío confirmado no es algo que haya salido mal y no hay nada que
    reintentar.

    Secuencial, sin concurrencia, y medido: 30 sondas en 2,74 s (mediana
    31 ms), lo que pone el histórico entero (1.716 días) por debajo de
    tres minutos. `04-sync.md` permitiría concurrencia 2-4; sería
    complejidad comprada para nada.

    Si se pasa, `al_completar(resultado)` se llama según cada día se
    confirma, no al final -- misma razón y misma forma que
    `l0.ingerir_dia(al_completar=)`: cada día se confirma solo, así que lo
    anotado antes de un fallo es estado real y duradero, y un informe que
    solo se emitiera al devolver se lo llevaría por delante la excepción.

    **Un día que falla no tumba el barrido**, pero tampoco desaparece: se
    anota en el libro como `fallo` con su motivo, cuenta en `fallos` y en
    `ventanas_con_fallo`, y el CLI sale con código distinto de cero. Un
    barrido que se tragara el fallo de un día e informara "0 cambios"
    sería el falso "todo en orden" que esta unidad existe para impedir.

    Lo que este barrido **no** detecta, dicho para que nadie le atribuya
    de más: una corrección en el sitio que no cambie el número de
    registros del día es invisible a la sonda, porque la sonda solo
    pregunta cuántos hay.

    **Y hoy ese hueco no está mitigado.** Este docstring afirmaba que lo
    mitigaba el re-barrido periódico completo; no es cierto y la revisión
    de rama lo midió (tres pasadas seguidas sobre un día cuyo contenido
    había cambiado sin cambiar el conteo: cero peticiones de página, el
    hash de L0 intacto, tres `sin_cambios` en el libro). El re-barrido
    hace **la misma sonda y la misma comparación**, así que no puede ver
    lo que la sonda no ve, se ejecute una vez o mil.
    `conteos.ventanas_no_verificadas_desde` sí hace su trabajo -- devuelve
    la ventana --, pero devolvérsela a `barrer` produce otro
    `sin_cambios`.

    Una mitigación de verdad tendría que **volver a traer el día y
    comparar hashes aunque el conteo cuadre**: un modo "re-pagina aunque
    cuadre", que este barrido no tiene. Es una decisión de diseño para
    cuando se construya el re-barrido periódico (a qué ritmo, sobre qué
    días, a qué coste de peticiones), no algo que deba colarse aquí.

    De modo que la garantía de esta unidad, dicha entera para que la
    unidad 4 no se apoye en más de lo que hay: **L0 está al día en el
    *número* de registros de cada ventana del rango barrido**, no "L0
    está al día".

    Precondiciones: `conn.autocommit` debe ser False, y la conexión no
    puede traer una transacción en curso. El barrido confirma una vez por
    día y deshace la del día que falla, así que es dueño de la
    transacción: arrastraría lo que otro hubiera dejado pendiente."""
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

    resumen = {
        "dias": 0,
        "ingeridas": 0,
        "repaginadas": 0,
        "sin_cambios": 0,
        "vacias": 0,
        "fallos": 0,
        "ventanas_con_fallo": [],
    }

    for dia in dias:
        resultado = _barrer_dia(conn, cliente, dia, page_size=page_size)
        # Deliberadamente **fuera** de cualquier `except`: si anotar
        # falla, el barrido se cae. `_barrer_dia` ya ha convertido todo lo
        # que la fuente puede hacer mal en un `ResultadoDia`, así que lo
        # único que queda aquí es que la fila que este módulo construye no
        # case con lo que la tabla acepta -- un bug nuestro. Tragarlo
        # daría un barrido que sigue adelante sin dejar constancia de
        # nada, que es peor que pararse. Se observó de verdad: quitando la
        # guarda del 0 de `_sondear`, el CHECK de conteo positivo hizo
        # morir al barrido en el primer día, y eso es lo correcto.
        conteos.registrar_observacion(
            conn,
            ventana=resultado.ventana,
            accion=resultado.accion,
            total_elements=resultado.total_elements,
            error=resultado.error,
            error_accion=resultado.error_accion,
        )
        conn.commit()

        resumen["dias"] += 1
        resumen[_CONTADOR[resultado.accion]] += 1
        if resultado.accion == conteos.ACCION_FALLO:
            resumen["ventanas_con_fallo"].append(resultado.ventana)
        # Después de confirmar: lo que se informa es lo que ya es
        # duradero, no lo que se espera que lo sea.
        if al_completar is not None:
            al_completar(resultado)

    return resumen


def _informar(resultado: ResultadoDia) -> None:
    """Una línea por día, según se confirma.

    Un día con conteo lo enseña; uno sin él enseña el motivo, y el motivo
    de la sonda y el de lo que vino después se dicen por separado porque
    no se arreglan igual."""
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


def _main() -> None:
    """Punto de entrada: aplica las migraciones pendientes y barre un
    rango de días contra la base configurada en BOE_AGENT_DSN.

    Un script, no un CLI: sin argparse, sin opciones, igual que
    `l0._main`. El rango se pasa como dos fechas ISO
    (`python -m boe_agent.barrido 2026-09-01 2026-09-12`) y es explícito
    a propósito -- no hay "ventana activa" implícita que el script
    adivine.

    **Sale con código distinto de cero si algún día falló.** Es la mitad
    operativa del criterio 3: un barrido que se traga el fallo de un día
    y sale con 0 le dice a un cron que todo está en orden sobre un día
    del que no se sabe nada. El detalle de cada fallo ya se ha impreso
    según ocurría, y queda además en `conteos_dia`."""
    if len(sys.argv) != 3:
        raise SystemExit("uso: python -m boe_agent.barrido AAAA-MM-DD AAAA-MM-DD")
    desde = date.fromisoformat(sys.argv[1])
    hasta = date.fromisoformat(sys.argv[2])

    conn = conectar()
    try:
        aplicar(conn, DIRECTORIO_POR_DEFECTO)
        with Cliente() as cliente:
            resumen = barrer(
                conn, cliente, desde=desde, hasta=hasta, al_completar=_informar
            )
        print(resumen)
    finally:
        conn.close()

    if resumen["fallos"]:
        raise SystemExit(
            f"{resumen['fallos']} de {resumen['dias']} días fallaron: "
            f"{', '.join(resumen['ventanas_con_fallo'])}"
        )


if __name__ == "__main__":
    _main()
