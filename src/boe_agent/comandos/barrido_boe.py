"""El barrido del BOE: recorrer un rango de días, recoger cada uno y dejar
en el libro de observaciones una fila que diga cómo salió.

    python -m boe_agent.comandos.barrido_boe 2025-01-01 2025-01-31
    python -m boe_agent.comandos.barrido_boe --completitud 2025-01-01 2025-01-31
    python -m boe_agent.comandos.barrido_boe --re-observar 2025-01-01 2025-01-31

Es a `recogida_boe` lo que `barrido` es a `ingesta_de_un_dia`, y **sólo
recoge**: la proyección a L1 sigue siendo `proyeccion_boe`, un comando
aparte (D9-7). La asimetría que lo justifica está medida en la unidad 6: el
barrido de enero costó 22 minutos y la proyección 7 segundos, así que
re-proyectar es gratis y volver a recoger no lo es. Fundirlos acopla una
operación barata a una cara y obliga a pagar la cara para repetir la barata.

## Por qué hace falta un libro y no basta con L0

Dentro de un día, la cobertura del BOE es una diferencia de conjuntos exacta
contra el sumario almacenado, y no cuesta red. **A lo largo de un rango no
hay nada en `l0_documentos` que atestigüe que un día llegó a intentarse**:
un domingo contesta 404 y `recoger_dia` vuelve antes de escribir un byte, de
modo que allí `sin_edicion` y `nunca_intentado` son la misma ausencia. Son 4
de los 31 días de enero de 2025 (13%) y 52 de los 365 del año (14,2%): sin
el libro, "hemos barrido el mes" es indemostrable. Por eso cada vuelta del
bucle termina en `observaciones_boe.registrar_observacion`, y por eso el
parte del rango se lee del libro y no de los contadores del bucle.

## Los cinco desenlaces, y los dos que no pueden fundirse

    completo     el sumario declaró N > 0 anuncios 5A y están todos
    incompleto   el sumario declaró N > 0 y falta alguno
    sin_5a       hubo edición y declaró CERO anuncios de contratación
    sin_edicion  se pidió, contestó 404, y es domingo
    fallo        el día no se pudo cerrar; lleva diagnóstico

`sin_5a` y `sin_edicion` son **hechos distintos sobre el día** -- el primero
publicó y no tenía nada que contratar (medido el 2025-01-01, y no es raro: 3
de los 27 días de publicación de enero de 2025, el 11%), el segundo no
publicó-- y el operador que busque días sin edición no puede encontrarse
dentro un miércoles que sí publicó. La separación no es una convención de
este módulo: la impone `observaciones_boe_desenlace_coherente`, que exige
`declarados IS NULL` en uno y `declarados = 0` en el otro.

## `SumarioIlegible` aborta el rango (D9-5)

Es la decisión incómoda de esta unidad y se dice entera. Por su contrato,
`fuentes.boe.SumarioIlegible` dice *la fuente emitió una forma que no
conocemos*: es una anomalía de la fuente, hereda de `ErrorIngesta`, y por
esa puerta entraría en el conjunto de "anótalo y sigue". **Se la excluye a
propósito.** Un mes que la encuentra veinte días no ha encontrado veinte
días malos: ha encontrado un cambio de esquema, y anotarlos uno a uno como
`fallo` produce treinta y una filas de diagnóstico correcto sobre un solo
defecto, más las peticiones que cuesta descubrirlo. Y no es un suceso
rutinario del que haya que poder informar sin parar: los **31 sumarios de
enero de 2025 en vivo (medido el 2026-09-17) no produjeron ni uno**.

**La trampa, que es de orden de cláusulas.** `SinSeccion5A` y
`SumarioIlegible` son hermanas y **ninguna hereda de la otra**, justamente
para que un `except` de una no se lleve la otra por delante. Aquí el riesgo
es el simétrico: `_BUGS_QUE_NO_SE_ANOTAN` tiene que comprobarse **antes** que
`_FALLOS_DE_UN_DIA`, porque `SumarioIlegible` es un `ErrorIngesta` y el
segundo `except` se la tragaría entera, convirtiendo el cambio de esquema en
un día anotado con parte de salud. El orden es lo único que separa las dos
lecturas, y tiene test propio.

## Lo que la cobertura de un rango puede decir, y lo que no

**Nunca `completo`, siempre `completo contra el sumario que la fuente
sirvió`** (§3.3 del diseño de la unidad 9). No hay segundo testigo del
sumario: el sumario ES la declaración y ES el documento, así que si el BOE
declara de menos --el caso de la forma `texto`, que contribuyó cero en
silencio mientras existió el recorrido viejo-- nuestro almacén coincide
exactamente con la declaración corta y esto informaría del 100%. La frase es
una constante de este módulo (`COBERTURA`) porque es texto publicado que un
test tiene que poder exigir, y la unidad 6 midió lo que pasa cuando el
nombre de una población se puede cambiar por otro que significa lo contrario
sin que nada se ponga rojo.
"""

import sys
from collections.abc import Callable
from datetime import date
from typing import NamedTuple

import httpx
import psycopg

from boe_agent.comandos import recogida_boe

# Tres símbolos de `comandos.barrido`, y **dos de ellos son privados**. Se
# importan en vez de copiarse, y conviene decir por qué se hizo así y qué lo
# cambiaría.
#
# - `dias_del_rango` es puro (`date` dentro, `list[date]` fuera), no sabe
#   nada de BDNS y su guarda del rango invertido es exactamente la que esta
#   unidad necesita. Copiarla sería tener dos guardas del mismo error que
#   pueden divergir; y su docstring lleva pegada la medición que la
#   justifica (`32/13/2025` devolviendo 200 y 7 registros de otro día), que
#   es la clase de cosa que se pierde al mover una función a un sitio
#   "neutral".
# - `_tramos` y `_describir` son privados de aquel módulo, así que esto es
#   alcanzar por encima de su valla. Se acepta a sabiendas: los dos son
#   puros y de una sola idea, y la alternativa --una copia-- es la que este
#   proyecto lleva dos unidades demostrando que envejece. **Lo que lo
#   cambiaría es un tercer llamante**: con tres, el sitio correcto deja de
#   ser "el módulo donde nacieron" y los tres se suben a un módulo común
#   (candidato, no hecho aquí, porque moverlos hoy toca `barrido.py` y sus
#   tests para no ganar nada que este barrido pueda aprovechar).
#
# `AGENTS.md` permite expresamente que un comando importe los auxiliares
# puros de otro; lo que prohíbe es que alguien de debajo importe `comandos/`,
# y eso sigue intacto.
from boe_agent.comandos.barrido import _describir, _tramos, dias_del_rango
from boe_agent.db import documentos_integros as docs
from boe_agent.db import observaciones_boe as obs
from boe_agent.db.conexion import conectar
from boe_agent.db.migraciones import (
    DIRECTORIO_POR_DEFECTO,
    EsquemaIncompleto,
    aplicar,
    exigir_tablas,
)
from boe_agent.dominio.errores import ErrorIngesta
from boe_agent.fuentes import boe
from boe_agent.red.cliente import Cliente

#: Lo que un día puede lanzar sin tumbar el barrido: se anota como `fallo`,
#: se sigue con el día siguiente y el resumen lo cuenta.
#:
#: Es el mismo par que `barrido._FALLOS_DE_UN_DIA` y por el mismo motivo.
#: `ErrorIngesta` sola no llega: **un fallo de transporte no es
#: `ErrorIngesta`**. `Cliente` lo reintenta y, agotados los reintentos, lo
#: vuelve a lanzar crudo, así que un corte de red de dos segundos en mitad de
#: un mes dejaría 30 días sin barrer y una excepción cruda en la consola --
#: que es lo que "un día que falla no aborta el barrido" prohíbe.
#:
#: Lo que **no** entra: todo lo demás. Un `KeyError`, un `ValueError` de uso
#: de la API interna o un fallo de la base son bugs, y un bug tragado por el
#: `except` de un orquestador se convierte en un día saltado con parte de
#: salud. Suben crudos y paran el barrido.
_FALLOS_DE_UN_DIA = (ErrorIngesta, httpx.TransportError)

#: La excepción a lo anterior (D9-5): `ErrorIngesta` que no se anotan como
#: día malo porque describen un problema del RANGO. Se comprueban **antes** y
#: suben crudas.
#:
#: `barrido` tiene aquí dos miembros de BDNS (`PersonaFisicaEnL0`,
#: `ContenidoAlterado`) y **ninguno tiene forma BOE**: en el borde del BOE no
#: corre ningún filtro de personas físicas, así que no hay filtro
#: sin aplicar que cazar. Lo que el BOE tiene en su lugar es
#: `SumarioIlegible`, y el porqué de que esté aquí --con lo que tiene de
#: incómodo, porque por contrato es una anomalía de la fuente-- está en el
#: docstring del módulo.
#:
#: **No entra `SinSeccion5A`**, que es su hermana y no su subclase: un día
#: publicado sin contratación es un desenlace legítimo, y de hecho ni
#: siquiera llega hasta aquí porque `recoger_dia` la convierte en
#: `Resultado(sin_5a=True)` antes de devolver.
#:
#: **Tampoco entra `documentos_integros.DocumentoIncoherente`**: describe una
#: CHECK que viola la FUENTE (un `documento_id` con forma rara, un año que no
#: cuadra con la ventana), es un día malo y no un esquema cambiado, y se
#: anota como `fallo` con su diagnóstico.
_BUGS_QUE_NO_SE_ANOTAN = (boe.SumarioIlegible,)

#: Nombre del contador del resumen para cada desenlace del libro. Explícito,
#: como `barrido._CONTADOR` y `paginas_redactadas._CONTADOR`: **un desenlace
#: nuevo tiene que romper aquí** en vez de dejar de contarse en silencio.
#: `test_cada_desenlace_del_libro_tiene_su_contador` compara este diccionario
#: contra `observaciones_boe.DESENLACES`, así que la promesa está pinchada.
_CONTADOR = {
    obs.DESENLACE_COMPLETO: "completos",
    obs.DESENLACE_INCOMPLETO: "incompletos",
    obs.DESENLACE_SIN_5A: "sin_5a",
    obs.DESENLACE_SIN_EDICION: "sin_edicion",
    obs.DESENLACE_FALLO: "fallos",
}

#: Los desenlaces que AFIRMAN que ese día hubo edición y que la recogimos.
#: Son exactamente los que `completitud_del_rango` no se cree sin
#: preguntárselo a `l0_documentos`.
#:
#: `sin_edicion` no está, y la asimetría es deliberada: no hay nada que
#: `l0_documentos` pueda sostener de un día que no publicó -- el 404 no deja
#: bytes-- así que preguntarle sería pedirle que confirme una ausencia. Es la
#: misma asimetría que `barrido.completitud_del_rango` tiene con `vacia`.
#: `fallo` tampoco: ya cuenta como motivo por sí solo.
_DESENLACES_QUE_AFIRMAN_EDICION = frozenset({
    obs.DESENLACE_COMPLETO, obs.DESENLACE_INCOMPLETO, obs.DESENLACE_SIN_5A,
})

#: El nombre de la población de la cobertura, **entero y con su salvedad
#: dentro**. Nunca `completo` a secas (§3.3): no hay segundo testigo del
#: sumario, así que lo único que esta cifra puede afirmar es que nuestro
#: almacén coincide con lo que la fuente declaró. Si el BOE declarase de
#: menos, coincidiríamos con la declaración corta y publicaríamos el 100%.
#:
#: Está aquí, y no escrita en cada `print`, por la misma razón que
#: `barrido.MOTIVO_SIN_RESPALDO` y `proyeccion.POBLACION_CUARENTENA`: es
#: texto publicado que un test tiene que poder exigir. Los tests lo escriben
#: **literal** en vez de importarlo, porque una aserción que importa la
#: constante que vigila sobrevive a cambiarla.
COBERTURA = "completo contra el sumario que la fuente sirvió"

#: La frase que dice POR QUÉ un día que el libro da por recogido no cuenta
#: como cubierto. Igual que `barrido.MOTIVO_SIN_RESPALDO`, y por la lección
#: que aquélla aprendió a golpes: nombrar el día no basta, porque sobre un
#: rango de un solo día todos los motivos lo nombran. Hace falta decir por
#: qué, y esto es lo único que ningún otro motivo dice.
MOTIVO_SIN_RESPALDO = "constan recogidos en el libro y l0_documentos no los sostiene"

#: Lo que `--completitud` necesita poder LEER. Se comprueba con
#: `exigir_tablas` en vez de fabricarse con `aplicar` (candidato #44): un
#: modo de sólo lectura que aplica migraciones congela sus checksums para
#: siempre, que es la acción más irreversible del proyecto.
#:
#: **Las dos siempre, aunque el rango preguntado sólo llegue a tocar una.**
#: Sobre un libro vacío no se consulta `l0_documentos` ni una vez, así que
#: exigir sólo el libro dejaría pasar en verde la base recién migrada para
#: estallar más tarde, con un `UndefinedTable` crudo, sobre la que tiene
#: datos. Derivadas de quien es dueño de cada tabla, no escritas a mano.
TABLAS_DE_COMPLETITUD = (obs.TABLA, docs.TABLA)


class ResultadoDia(NamedTuple):
    """Lo que le pasó a un día, tal y como se anota en el libro, más lo que
    el libro no guarda pero el operador necesita ver.

    Viaja entero al callback de progreso --igual que `barrido.ResultadoDia`--
    para que quien informa no tenga que recomponerlo de argumentos sueltos.

    `estado` es lo que devolvió `registrar_observacion` (`nueva`, `cambiada`
    o `sin_cambios`) y no se guarda en ninguna columna: es la diferencia
    entre "este día dice algo nuevo" y "este día dice lo mismo que la última
    vez y no se ha escrito ni una sentencia". `omitidos` tampoco: son los
    anuncios que ya estaban en disco y **no se volvieron a pedir**, o sea la
    factura que este proyecto NO le pasó al BOE en esta pasada. Las dos son
    cifras de la pasada, no del día, y por eso no están en `0011`.
    """

    ventana: str
    desenlace: str
    sumario_id: str | None
    declarados: int | None
    almacenados: int | None
    error: str | None = None
    omitidos: int = 0
    estado: str | None = None


def _observacion_del_resultado(ventana: str, r: recogida_boe.Resultado) -> ResultadoDia:
    """Traduce el `Resultado` de un día recogido al desenlace que se anota.

    **Total y explícita**, en el estilo de `_CONTADOR`: cada rama nombra el
    hecho que representa y lo que no encaja en ninguna **levanta**, en vez de
    caer por un `else` en el desenlace más benévolo. Es la lección de
    `conteos_dia_accion_coherente`: una clasificación parcial no falla, se
    queda callada.

    Las cuatro ramas, y la quinta que no es una rama:

    - `sin_edicion`: sin sumario y **sin cifras**. Un 0 aquí diría "declaró
      cero", que es `sin_5a`.
    - `sin_5a`: hubo edición --luego hay identificador-- y `declarados = 0`.
    - `completo`: `declarados > 0` y no falta ninguno.
    - `incompleto`: `declarados > 0` y falta alguno.
    - lo demás: `ValueError`. En particular **un día con `declarados == 0`
      que no es `sin_5a` ni `sin_edicion` es una contradicción**, no un
      `completo`: el cero declarado ya tiene una representación y dos
      representaciones del mismo hecho son dos respuestas a una sola
      pregunta. Que las dos banderas sean ciertas a la vez también levanta:
      son los dos hechos que toda esta unidad existe para separar.

    **Lo que se anota en `almacenados` es `declarados - len(faltan)`, no
    `Resultado.almacenados`, y no es un detalle.** Las dos cifras cuentan
    poblaciones distintas: la columna de `0011` es *cuántos de los
    declarados tiene L0* (lo dice su comentario) y `Resultado.almacenados`
    es *cuántos anuncios hay en L0 para esa ventana*, declarados o no. Son
    iguales casi siempre y **divergen en un caso real**: un día cuyo sumario
    encoge --porque se reeditó, o porque nuestro recorrido de ayer vio más
    que el de hoy-- deja en L0 más anuncios de los que hoy se declaran, y
    entonces `Resultado.almacenados > declarados` viola a la vez las ramas
    `completo` y `incompleto` de la CHECK. Con la diferencia de conjuntos,
    que es lo que `faltan` ya calcula, ese día se anota como `completo` --
    todo lo declarado está-- y la cifra dice la verdad sobre su población.

    **La coherencia no se reimplementa aquí.** Quien decide si una fila es
    coherente es `observaciones_boe_desenlace_coherente`, que es total sobre
    los cinco desenlaces y está congelada. Este mapeo produce filas y la base
    las acepta o las rechaza; no hay una segunda copia de las reglas en
    Python que pueda divergir de la que manda. Lo que sí hay son tests que
    meten las cinco ramas en una Postgres de verdad.
    """
    if r.sin_edicion and r.sin_5a:
        raise ValueError(
            f"{ventana}: el día se declara a la vez sin edición y sin sección "
            f"5A, y son dos hechos distintos que nunca son ciertos a la vez: "
            f"uno dice que el BOE no publicó y el otro que publicó sin "
            f"contratación"
        )
    if r.sin_edicion:
        # Sin cifras: nadie declaró nada, porque no hubo edición que
        # declarase. Es la fila que `0011` existe para poder escribir.
        return ResultadoDia(
            ventana, obs.DESENLACE_SIN_EDICION, None, None, None,
            omitidos=r.omitidos,
        )
    if r.sin_5a:
        return ResultadoDia(
            ventana, obs.DESENLACE_SIN_5A, r.sumario_id, 0, 0,
            omitidos=r.omitidos,
        )
    if r.declarados > 0:
        almacenados = r.declarados - len(r.faltan)
        desenlace = (
            obs.DESENLACE_COMPLETO if not r.faltan else obs.DESENLACE_INCOMPLETO
        )
        return ResultadoDia(
            ventana, desenlace, r.sumario_id, r.declarados, almacenados,
            omitidos=r.omitidos,
        )
    raise ValueError(
        f"{ventana}: el día declara {r.declarados} anuncios sin ser sin_5a ni "
        f"sin_edicion, y eso no es ningún desenlace de {sorted(obs.DESENLACES)}: "
        f"un cero declarado con edición es 'sin_5a' y sin edición es "
        f"'sin_edicion'; esto es una contradicción, no un día completo"
    )


def _observar_dia(
    conn: psycopg.Connection,
    cliente: Cliente,
    dia: date,
    *,
    re_observar: bool,
) -> ResultadoDia:
    """Recoge `dia` y devuelve lo que hay que anotar -- también cuando sale
    mal.

    Los fallos se devuelven como resultado en vez de subir porque **un día
    que falla no puede tumbar el barrido**: un mes de 31 días que muere en el
    cuarto por un corte de red de dos segundos deja 27 días sin mirar y nada
    escrito sobre los tres que sí se miraron.

    Lo que no se atrapa está en `_BUGS_QUE_NO_SE_ANOTAN` y se comprueba
    **antes**, que es lo único que separa "anótalo y sigue" de "para, esto es
    del rango".

    El `rollback` antes de devolver el fallo no es decorativo: `recoger_dia`
    deja una transacción de lectura abierta y puede dejarla **abortada** si
    lo que falló fue la base. Sin él, la anotación del día fallaría a su vez
    y el día se quedaría sin ninguna fila: ni el desenlace, ni el motivo.

    **Un `fallo` de este barrido no conserva el `sumario_id` aunque el
    sumario hubiera llegado**, y se dice porque `0011` deja esa rama libre
    precisamente para poder conservarlo: `recoger_dia` señala el fallo
    lanzando, y un `NamedTuple` no viaja dentro de una excepción. Lo que se
    averiguó no se pierde --si el sumario llegó a escribirse está en
    `l0_documentos`, que es donde se escribe **antes** de recorrer nada--,
    pero el libro no lo repite. Cerrarlo pide cambiar cómo `recoger_dia`
    informa de un fallo, y eso es una decisión de la unidad 7.
    """
    ventana = dia.isoformat()
    try:
        resultado = recogida_boe.recoger_dia(
            conn, cliente, dia, re_observar=re_observar
        )
    except _BUGS_QUE_NO_SE_ANOTAN:
        # **Antes** que el `except` de abajo, y ése es todo el asunto:
        # `SumarioIlegible` es un `ErrorIngesta`, así que con las cláusulas
        # al revés se anotaría como un día malo más y el cambio de esquema
        # que describe saldría del mes como treinta y una filas de
        # diagnóstico correcto sobre un solo defecto.
        conn.rollback()
        raise
    except _FALLOS_DE_UN_DIA as exc:
        conn.rollback()
        return ResultadoDia(
            ventana, obs.DESENLACE_FALLO, None, None, None,
            error=_describir(exc),
        )
    return _observacion_del_resultado(ventana, resultado)


def _l0_respalda(
    conn: psycopg.Connection, *, ventana: str, sumario_id: str | None, almacenados: int
) -> bool:
    """¿Sostiene `l0_documentos` lo que el libro afirma de este día?

    Dos preguntas, las dos sin red:

    1. **¿Está el sumario?** El orden de escritura de la unidad 7 lo guarda
       *antes* de recorrer la 5A, así que un día que el libro da por recogido
       y no tiene su sumario en L0 es una contradicción -- no puede haberse
       calculado ninguna diferencia de conjuntos contra un sumario que no
       está. Se compara el identificador, no la mera presencia de algo:
       `observaciones_boe_sumario_anio_concuerda_con_ventana` caza el día
       anotado bajo la ventana equivocada, y esto caza el sumario cambiado.
    2. **¿Hay al menos tantos anuncios como el libro dice?** Se compara `>=`
       y no `==` a propósito: L0 no borra nada, así que un día cuyo sumario
       encogió conserva los anuncios de la declaración larga y tener de más
       no contradice al libro. Tener de menos sí.

    **Es una comparación de cifras, no la diferencia de conjuntos**, y la
    diferencia importa lo bastante como para decirla. La cobertura exacta de
    un día es *qué identificadores declaró el sumario y cuáles están*, y eso
    exige volver a leer el sumario almacenado y recorrer su 5A. Aquí no se
    hace, y no es por el coste: es que el conjunto declarado **no es un regex
    sobre el sumario** -- medido sobre `sumario-20250312.json`,
    `BOE-B-\\d{4}-\\d+` devuelve 104 identificadores donde la 5A trae 46,
    porque la 5B usa el mismo prefijo y son otros 58; se pasa de 126%. El
    recorrido correcto es el de `fuentes.boe.identificadores_5a`, y hacerlo
    aquí pondría una segunda copia de la cobertura de nivel 1 al lado de la
    que `recoger_dia` ya calcula con una petición. Lo que esta función caza
    es lo que el libro NO puede desmentirse a sí mismo: que afirme haber
    recogido un día del que L0 no tiene nada.
    """
    sumarios = docs.documentos_de(conn, ventana, endpoint=docs.ENDPOINT_SUMARIO)
    if sumario_id is None or sumario_id not in sumarios:
        return False
    return len(docs.documentos_de(conn, ventana)) >= almacenados


def completitud_del_rango(
    conn: psycopg.Connection, *, desde: date, hasta: date
) -> dict:
    """En qué estado está cada día de `[desde, hasta]` **sin pedirle nada al
    BOE**.

    Es la cobertura de nivel 2 (§3.3): una afirmación sobre el CALENDARIO,
    que es lo único que se puede afirmar sobre un rango. Siete estados, y son
    una **partición** -- suman exactamente `dias_pedidos`, comprobado aquí
    mismo:

    - `completos`: el libro dice `completo` y L0 lo sostiene.
    - `sin_5a`: el libro dice `sin_5a` y L0 tiene el sumario. Día publicado
      con cero anuncios de contratación: **un éxito**, no un agujero, y esta
      fila es el único sitio del sistema donde ese cero queda como cifra.
    - `sin_edicion`: el libro dice `sin_edicion`. No se le pregunta a L0
      (ver `_DESENLACES_QUE_AFIRMAN_EDICION`).
    - `incompletos`: el libro dice `incompleto`. El sumario declaró anuncios
      que no están.
    - `fallidos`: el libro dice `fallo`.
    - `nunca_intentados`: **el día no tiene ninguna fila en el libro**. Es el
      modo de fallo dominante de un backfill y el que sin libro no tenía
      forma de salir a la luz, porque en L0 un domingo y un día sin mirar
      dejan el mismo rastro: ninguno.
    - `sin_respaldo_en_l0`: el libro afirma haber recogido el día y L0 no lo
      sostiene. Son dos afirmaciones que no pueden ser las dos ciertas, y
      creerse la del libro es publicar cobertura sobre un agujero.

    **El denominador es el calendario, no las filas.** Sale de
    `dias_del_rango`, que además rechaza un rango invertido: no hay forma de
    pedir un rango de cero días y que conteste "completo".

    **`cobertura_del_rango` decide y `dias_nunca_intentados` comprueba.** La
    segunda está escrita sobre la primera --"nunca intentado" es `None` en la
    cobertura-- así que llamarlas a las dos es pagar una consulta más (un
    `unnest` de 31 etiquetas) por un contraste: si las dos listas dejaran de
    coincidir, una de las dos definiciones habría cambiado bajo la otra y eso
    tiene que ser ruidoso. Es la misma razón por la que
    `observaciones_boe.cobertura_del_rango` reconstruye su diccionario desde
    el calendario en vez de desde lo que devolvió su consulta, con la
    mutación medida y anotada.

    **Y se mide igual que aquélla, porque el resultado es el mismo:** quitar
    el contraste **no pone ni un test rojo por sí solo**, porque hoy las dos
    respuestas no pueden discrepar. No es un agujero en la batería, es una
    guarda sin población -- y una rama a la que no llega población lo pasa
    todo sin existir. La población se fabrica haciendo mentir a
    `dias_nunca_intentados`
    (`test_si_las_dos_preguntas_del_libro_no_coinciden_se_para`), que es
    exactamente lo que pasaría el día que alguien le escriba su propia
    consulta en vez de derivarla de la cobertura.

    **Cuesta cero peticiones**: una consulta al libro por el rango entero,
    otra de contraste, y hasta dos a `l0_documentos` por cada día que el
    libro da por recogido. Preguntar por un año es gratis para la fuente.

    La transacción es del llamante: esto lee y no cierra nada.
    """
    dias = dias_del_rango(desde, hasta)
    ventanas = [dia.isoformat() for dia in dias]
    cobertura = obs.cobertura_del_rango(conn, ventanas=ventanas)
    nunca_segun_el_libro = obs.dias_nunca_intentados(conn, ventanas=ventanas)

    completos: list[str] = []
    sin_5a: list[str] = []
    sin_edicion: list[str] = []
    incompletos: list[str] = []
    fallidos: list[str] = []
    nunca: list[str] = []
    sin_respaldo: list[str] = []

    for ventana in ventanas:
        observacion = cobertura[ventana]
        if observacion is None:
            nunca.append(ventana)
            continue
        desenlace = observacion["desenlace"]
        if desenlace not in obs.DESENLACES:  # pragma: no cover - conjunto cerrado
            # Explícito, como `_CONTADOR`: un desenlace nuevo tiene que
            # romper aquí en vez de desaparecer del reparto y hacer que las
            # ramas dejen de sumar el denominador en silencio.
            raise ValueError(
                f"la ventana {ventana!r} tiene el desenlace {desenlace!r}, que "
                f"esta función no sabe clasificar"
            )
        if desenlace in _DESENLACES_QUE_AFIRMAN_EDICION and not _l0_respalda(
            conn,
            ventana=ventana,
            sumario_id=observacion["sumario_id"],
            almacenados=observacion["almacenados"] or 0,
        ):
            sin_respaldo.append(ventana)
        elif desenlace == obs.DESENLACE_COMPLETO:
            completos.append(ventana)
        elif desenlace == obs.DESENLACE_SIN_5A:
            sin_5a.append(ventana)
        elif desenlace == obs.DESENLACE_SIN_EDICION:
            sin_edicion.append(ventana)
        elif desenlace == obs.DESENLACE_INCOMPLETO:
            incompletos.append(ventana)
        else:
            fallidos.append(ventana)

    if sorted(nunca) != sorted(nunca_segun_el_libro):
        raise ValueError(
            f"el libro contesta dos cosas distintas sobre qué días de "
            f"[{desde.isoformat()}, {hasta.isoformat()}] no se han intentado "
            f"nunca: {len(nunca)} según la cobertura y "
            f"{len(nunca_segun_el_libro)} según dias_nunca_intentados"
        )

    resultado = {
        "desde": desde.isoformat(),
        "hasta": hasta.isoformat(),
        "dias_pedidos": len(dias),
        "poblacion": COBERTURA,
        "completos": len(completos),
        "sin_5a": len(sin_5a),
        "sin_edicion": len(sin_edicion),
        "incompletos": len(incompletos),
        "fallidos": len(fallidos),
        "nunca_intentados": len(nunca),
        "sin_respaldo_en_l0": len(sin_respaldo),
        "ventanas_incompletas": incompletos,
        "ventanas_fallidas": fallidos,
        "ventanas_sin_respaldo_en_l0": sin_respaldo,
        "tramos_nunca_intentados": _tramos(nunca),
        "completo": not (nunca or incompletos or fallidos or sin_respaldo),
    }

    # La partición, comprobada donde se construye: si las siete ramas dejaran
    # de sumar el denominador, la cifra publicada tendría un agujero
    # silencioso del tamaño de la diferencia.
    repartidos = sum(
        resultado[clave] for clave in (
            "completos", "sin_5a", "sin_edicion", "incompletos", "fallidos",
            "nunca_intentados", "sin_respaldo_en_l0",
        )
    )
    if repartidos != resultado["dias_pedidos"]:
        raise ValueError(
            f"el reparto de [{desde.isoformat()}, {hasta.isoformat()}] "
            f"clasifica {repartidos} días de los {resultado['dias_pedidos']} "
            f"del calendario: faltan {resultado['dias_pedidos'] - repartidos}"
        )
    return resultado


def _motivos_de_salida(resumen: dict) -> list[str]:
    """Por qué este barrido no puede salir con código 0. Vacía si puede.

    Aparte de `_main` porque es la decisión, y una decisión de siete ramas
    necesita que las siete tengan población en los tests: una rama a la que
    no llega población lo pasa todo sin existir.

    **El código de salida es una función del RANGO, no del bucle.** Los
    contadores de `barrer` los produce el propio bucle --una vuelta, un
    incremento--, así que ninguno puede delatar que el bucle haya cubierto
    menos días de los pedidos: la cifra y lo que la cifra vigila salen del
    mismo sitio. Por eso las cinco últimas ramas miran `completitud`, que se
    relee del libro y de L0 cuando el bucle ha terminado. **Un barrido que
    recogió 20 de 31 días no sale 0**, y los 11 que nunca se intentaron
    cuentan contra el rango aunque el bucle no llegara a ellos: no tienen
    fila, y la ausencia de fila es lo que la primera consulta pregunta.

    **Cada motivo lleva su denominador y el nombre de su población**
    (invariante 6): "11 de 31 días de [2025-01-01, 2025-01-31]", nunca "11".

    Qué rama puede alcanzar cada llamante, dicho en voz alta porque a una no
    llega ninguno:

        rama                     barrer            --completitud
        fallos de la pasada      sí, redundante    no: `_main` la fija a 0
        dias != dias_pedidos     no: el bucle      no: `_main` las iguala
        nunca_intentados         sí                sí
        incompletos              sí                sí
        fallidos (del libro)     sí                sí
        sin_respaldo_en_l0       sí                sí
        guarda de cierre         no con estas seis no

    **La redundancia de la primera es deliberada.** Todo día de
    `resumen["fallos"]` pasó antes por `registrar_observacion` y su commit,
    así que `completitud["fallidos"]` lo recoge también. Lo que no es
    superconjunto es lo que cada una dice: la primera nombra lo que rompió
    ESTA invocación; la quinta, lo que consta roto en el libro, incluido lo
    que dejó fallido una pasada anterior. Sobre un mes ésa es la pregunta que
    separa "qué acabo de romper" de "qué está roto".
    """
    completitud = resumen["completitud"]
    total = completitud["dias_pedidos"]
    rango = f"[{completitud['desde']}, {completitud['hasta']}]"
    motivos: list[str] = []

    if resumen["fallos"]:
        motivos.append(
            f"{resumen['fallos']} de {resumen['dias']} días recorridos "
            f"fallaron: {', '.join(resumen['ventanas_con_fallo'])}"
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
            f"{completitud['nunca_intentados']} de los {total} días de "
            f"{rango} no se han intentado nunca: {tramos}"
        )
    if completitud["incompletos"]:
        motivos.append(
            f"{completitud['incompletos']} de los {total} días de {rango} "
            f"constan incompletos en el libro (el sumario declaró anuncios "
            f"que no están en L0): "
            f"{', '.join(completitud['ventanas_incompletas'])}"
        )
    # Los fallidos DEL RANGO, que no son los de `resumen["fallos"]`.
    if completitud["fallidos"]:
        motivos.append(
            f"{completitud['fallidos']} de los {total} días de {rango} "
            f"constan fallidos en el libro: "
            f"{', '.join(completitud['ventanas_fallidas'])}"
        )
    if completitud["sin_respaldo_en_l0"]:
        motivos.append(
            f"{completitud['sin_respaldo_en_l0']} de los {total} días de "
            f"{rango} {MOTIVO_SIN_RESPALDO}: "
            f"{', '.join(completitud['ventanas_sin_respaldo_en_l0'])}"
        )
    # La guarda de cierre: que `completo` sea falso y no haya ni un motivo
    # sería un bug de esta función -- salida cero sobre un rango que la
    # consulta acaba de declarar incompleto. No se puede provocar con las
    # seis ramas de hoy; está para que una rama nueva no se cuele en
    # silencio.
    if not completitud["completo"] and not motivos:
        motivos.append(
            f"el rango {rango} no está {COBERTURA}: "
            f"{completitud['completos']} completos, {completitud['sin_5a']} "
            f"sin sección 5A y {completitud['sin_edicion']} sin edición de "
            f"{total}"
        )
    return motivos


def barrer(
    conn: psycopg.Connection,
    cliente: Cliente,
    *,
    desde: date,
    hasta: date,
    re_observar: bool = False,
    al_completar: Callable[[ResultadoDia], None] | None = None,
) -> dict:
    """Barre `[desde, hasta]` día a día y devuelve el resumen.

    **Una fila por día y por pasada** -- o ninguna sentencia y `sin_cambios`
    si el día dice exactamente lo mismo que la última vez. Esa idempotencia
    es de `registrar_observacion` y este barrido depende de ella: sin ella,
    un mes re-barrido cinco veces tendría 155 filas describiendo 31 hechos.

    El resumen reparte los días por desenlace (`completos`, `incompletos`,
    `sin_5a`, `sin_edicion`, `fallos`), cuenta `omitidos` --los anuncios que
    ya estaban en disco y no se le volvieron a pedir al BOE, que es la
    factura que esta pasada NO le pasó a un servicio público-- y lleva
    `dias`, `ventanas_con_fallo` y cuatro claves que **no dependen del
    bucle**:

    - `desde` / `hasta`: el rango, en ISO. `{'dias': 20}` no dice qué 20.
    - `dias_pedidos`: el denominador, contado sobre `dias_del_rango`.
    - `completitud`: el reparto del rango **releído del libro y de L0**
      cuando el bucle ha terminado. Es lo único del resumen que puede
      contradecir a los contadores, y por eso lo único que sirve para decidir
      la salida.

    `re_observar` se **reenvía** a `recoger_dia` y no se decide aquí (D9-4):
    saltarse lo que ya está en disco es conocimiento de `documentos_integros`
    y vive una capa más abajo; ponerlo aquí dejaría al comando de un día
    pagando la factura entera. Por defecto se salta, que es lo correcto para
    un rango histórico cerrado y lo discutible para uno reciente -- de ahí la
    puerta explícita.

    `al_completar(resultado)` se llama según cada día se anota y confirma,
    **después** del commit: lo que se informa es lo que ya es duradero. Lo
    anotado antes de una caída es estado real, y un informe emitido sólo al
    devolver se lo lleva por delante la excepción.

    **Un día que falla no tumba el barrido** pero tampoco desaparece: se
    anota como `fallo` con su diagnóstico, cuenta en `fallos` y
    `ventanas_con_fallo`, y el CLI sale con código distinto de cero.
    `SumarioIlegible` sí lo tumba, a propósito (D9-5, ver el módulo), y sube
    cruda desde aquí: lo que ya se anotó queda anotado --cada día confirma lo
    suyo-- y el rango se para en vez de anotar treinta veces el mismo cambio
    de esquema.

    Precondición: `conn.autocommit` debe ser False. `registrar_observacion` y
    `guardar_documento` confirman lo suyo, y con `autocommit=True` no hay
    transacción que deshacer cuando un día falla a mitad -- justo lo que
    salva la fila del día siguiente.
    """
    if conn.autocommit:
        raise ValueError(
            "barrer necesita una conexión con autocommit=False: el barrido "
            "deshace la transacción del día que falla para que el siguiente "
            "pueda escribir su fila, y con autocommit=True no hay "
            "transacción que deshacer"
        )
    dias = dias_del_rango(desde, hasta)

    resumen = {
        "dias": 0,
        "completos": 0,
        "incompletos": 0,
        "sin_5a": 0,
        "sin_edicion": 0,
        "fallos": 0,
        "omitidos": 0,
        "ventanas_con_fallo": [],
    }

    for dia in dias:
        resultado = _observar_dia(conn, cliente, dia, re_observar=re_observar)
        # Deliberadamente **fuera** de cualquier `except`: si anotar falla, el
        # barrido se cae. `_observar_dia` ya convirtió todo lo que la fuente
        # puede hacer mal en un `ResultadoDia`, así que lo único que queda es
        # que la fila que este módulo construye no case con lo que la tabla
        # acepta -- un bug nuestro, y de los que `0011` está escrito para
        # cazar. Tragarlo daría un barrido que sigue sin dejar constancia de
        # nada, que es peor que pararse.
        estado = obs.registrar_observacion(
            conn,
            ventana=resultado.ventana,
            desenlace=resultado.desenlace,
            sumario_id=resultado.sumario_id,
            declarados=resultado.declarados,
            almacenados=resultado.almacenados,
            error=resultado.error,
        )
        resultado = resultado._replace(estado=estado)

        resumen["dias"] += 1
        resumen[_CONTADOR[resultado.desenlace]] += 1
        resumen["omitidos"] += resultado.omitidos
        if resultado.desenlace == obs.DESENLACE_FALLO:
            resumen["ventanas_con_fallo"].append(resultado.ventana)
        if al_completar is not None:
            al_completar(resultado)

    # El denominador se cuenta sobre el calendario, no sobre las vueltas del
    # bucle: si el bucle dejara de cubrir su rango, `dias` y `dias_pedidos` se
    # separarían y `_motivos_de_salida` lo convertiría en salida distinta de 0.
    resumen["desde"] = desde.isoformat()
    resumen["hasta"] = hasta.isoformat()
    resumen["dias_pedidos"] = len(dias)
    # Releído del libro y de L0, no copiado de los contadores de arriba: una
    # cifra que se comprueba a sí misma no comprueba nada.
    resumen["completitud"] = completitud_del_rango(conn, desde=desde, hasta=hasta)
    # La lectura de completitud deja una transacción abierta (es del
    # llamante, y ni `cobertura_del_rango` ni `documentos_de` la cierran).
    conn.rollback()
    return resumen


def _informar(resultado: ResultadoDia) -> None:
    """Una línea por día, según se confirma.

    Cada desenlace se dice con su frase, y ninguna puede leerse como otra: el
    día sin edición no nombra la 5A --no hay sección que echar en falta en
    una edición que no existe-- y el día sin 5A nombra el cero con su
    contexto. Es la separación que `Seccion5AAusente` no tenía.
    """
    if resultado.desenlace == obs.DESENLACE_FALLO:
        print(f"{resultado.ventana}: FALLO -- {resultado.error}")
        return
    if resultado.desenlace == obs.DESENLACE_SIN_EDICION:
        print(f"{resultado.ventana}: sin edición (404 observado, no supuesto)")
        return
    if resultado.desenlace == obs.DESENLACE_SIN_5A:
        print(
            f"{resultado.ventana}: edición publicada sin sección 5A: "
            f"0 anuncios de contratación declarados"
        )
        return
    omitidos = (
        f", {resultado.omitidos} ya estaban en disco" if resultado.omitidos else ""
    )
    print(
        f"{resultado.ventana}: {resultado.desenlace} "
        f"({resultado.almacenados} de {resultado.declarados} anuncios "
        f"declarados{omitidos})"
    )


def _informar_completitud(completitud: dict) -> None:
    """El parte del RANGO, con su denominador en cada línea.

    Invariante 6: toda cifra publicada lleva su denominador y el nombre de su
    población. "24" no es un resultado; "24 de 31 días de [2025-01-01,
    2025-01-31]" sí. Y el nombre de la población de la cobertura es
    `COBERTURA` entero, con su salvedad dentro: no hay segundo testigo del
    sumario, así que esto no puede decir "completo" a secas sin afirmar algo
    que no ha comprobado nadie.
    """
    total = completitud["dias_pedidos"]
    print(
        f"completitud de [{completitud['desde']}, {completitud['hasta']}] "
        f"-- {total} días:"
    )
    for clave, nombre in (
        ("completos", f"días cuyo desenlace es «{COBERTURA}»"),
        ("sin_5a", "con edición y sin sección 5A (0 anuncios declarados)"),
        ("sin_edicion", "sin edición (404 observado, no supuesto)"),
        ("incompletos", "incompletos (el sumario declaró anuncios que faltan)"),
        ("fallidos", "fallidos"),
        ("sin_respaldo_en_l0", MOTIVO_SIN_RESPALDO),
        ("nunca_intentados", "NUNCA INTENTADOS (no hay fila en el libro)"),
    ):
        print(f"  {completitud[clave]:>6} de {total}  {nombre}")
    for desde, hasta in completitud["tramos_nunca_intentados"]:
        print(f"  sin intentar: {desde} .. {hasta}")
    print(f"  {COBERTURA}: {completitud['completo']}")


def _main() -> None:
    """Punto de entrada: aplica las migraciones pendientes y barre un rango
    de días del BOE contra la base configurada en `BOE_AGENT_DSN`.

    Un script, no un CLI: sin argparse, sin framework. Las dos fechas van en
    ISO y son explícitas a propósito -- no hay "ventana activa" implícita. Las
    banderas se comparan **enteras** y no por prefijo, igual que en
    `recogida_boe`: `--reobservar` mal escrita tiene que enseñar el uso y
    sobre todo no puede caer en silencio en el camino que salta, que es el
    que gasta menos y miente más si nadie lo pidió.

    **`--completitud` es de sólo lectura, y eso incluye no aplicar
    migraciones** (candidato #44, aprendido en `barrido`): `aplicar` antes del
    `if` convertiría una pregunta en la acción más irreversible del proyecto
    -- los checksums cubren el fichero entero, comentarios incluidos, y `0011`
    congela cinco desenlaces y ocho restricciones en cuanto se aplique. Lo
    que necesita de la base lo **comprueba** con `exigir_tablas`.

    **Exporta `BOE_AGENT_DSN`**: el valor por defecto apunta al puerto 5432 y
    la base de desarrollo escucha en el 5433.
    """
    modo_completitud = len(sys.argv) == 4 and sys.argv[1] == "--completitud"
    re_observar = len(sys.argv) == 4 and sys.argv[1] == "--re-observar"
    if not (modo_completitud or re_observar) and len(sys.argv) != 3:
        raise SystemExit(
            "uso: python -m boe_agent.comandos.barrido_boe AAAA-MM-DD AAAA-MM-DD\n"
            "     python -m boe_agent.comandos.barrido_boe --re-observar "
            "AAAA-MM-DD AAAA-MM-DD\n"
            "     python -m boe_agent.comandos.barrido_boe --completitud "
            "AAAA-MM-DD AAAA-MM-DD\n"
            "  (--re-observar vuelve a pedirle al BOE los anuncios que ya"
            " están en disco; --completitud no barre nada, no aplica"
            " migraciones y cuesta cero peticiones;"
            " exporta BOE_AGENT_DSN: el puerto por defecto es 5432 y la"
            " base de desarrollo escucha en 5433)"
        )
    desde = date.fromisoformat(sys.argv[-2])
    hasta = date.fromisoformat(sys.argv[-1])

    conn = conectar()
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
            # El modo que barre SÍ aplica las migraciones pendientes: va a
            # escribir en L0 y en el libro, así que el esquema que necesita es
            # suyo de crear. La asimetría con la rama de arriba es el punto.
            aplicar(conn, DIRECTORIO_POR_DEFECTO)
            with Cliente() as cliente:
                resumen = barrer(
                    conn, cliente, desde=desde, hasta=hasta,
                    re_observar=re_observar, al_completar=_informar,
                )
            print({c: v for c, v in resumen.items() if c != "completitud"})
            _informar_completitud(resumen["completitud"])
            motivos = _motivos_de_salida(resumen)
    finally:
        conn.close()

    if motivos:
        raise SystemExit("; ".join(motivos))


if __name__ == "__main__":
    _main()
