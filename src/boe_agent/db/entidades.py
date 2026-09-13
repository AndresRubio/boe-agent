"""La dimensión de entidades: un `GROUP BY` sobre `concesion` vigente que
mantiene `entidad` y `entidad_nombre`.

## Lo que la hace distinta de todo lo demás del proyecto

`entidad` **no refleja ninguna tabla de la fuente**. Las taxonomías
(`0002`) están versionadas porque reflejan una tabla de BDNS que puede
cambiar bajo nuestros pies; `concesion` lo está porque BDNS corrige
registros. Esto es una proyección: **su historia ya está en la historia de
`concesion`**, y versionarla la guardaría dos veces, con la posibilidad de
que las dos copias discrepen -- que es la forma en la que este proyecto
genera Críticos. Por eso es **derivada y recomputable**
(`postproceso/01-derivadas.md`: *"All derived columns are rebuildable from
L1 with no network traffic. A mapping change is a re-run, not a
re-ingest"*).

**La tensión que eso abre, resuelta y no esquivada.** "Nada se borra
nunca" protege observaciones de la fuente, y una dimensión recomputable
parece pedir `TRUNCATE`. No lo pide:

- La reconstrucción es **upsert**. Nunca `TRUNCATE`, nunca `DELETE`; hay
  un test que espía las sentencias, y desde la ronda de arreglo 1 lo hace
  sobre una pasada que recorre **los cuatro** caminos de escritura --
  promoción, liberación, alta y retención a cero --, porque el escenario
  anterior sólo recorría el de alta y un `DELETE` en cualquiera de los otros
  tres pasaba con la tanda en verde.
- Una entidad que deja de aparecer en el L1 vigente **conserva su fila**,
  con sus contadores a cero. Una versión histórica de `concesion` todavía
  la referencia.
- **`entidad_nombre` nunca pierde una grafía ya observada**, aunque
  ninguna fila vigente la lleve. Es literalmente para lo que existe la
  tabla.
- **`veces` cuenta filas vigentes** (`valid_to IS NULL`), para que sea
  consistente con cualquier total de dinero calculado sobre el mismo
  criterio. Una grafía retenida cuya única fila fue superseded tiene
  `veces = 0` y **sigue estando**.

`migraciones/0008_entidades.sql` documenta las dos últimas y **no puede
imponerlas** (no hay CHECK que exprese "no me borres"). Las impone este
módulo y las vigila `tests/test_entidades.py::TestNadaSeBorraNunca`.

## `nombre_preferido`: donde es más fácil violar la decisión 2

La variante más frecuente, **por frecuencia sobre cadenas exactas**. Jamás
por parecido, ni normalizando acentos, ni pasando a mayúsculas para
"unificar", ni con `LIKE`. `Q2866001G` aparece bajo 133 grafías en cuatro
idiomas y con cinco familias de mojibake; emparejar nombres rompería una
entidad en decenas o fundiría dos distintas, y **los dos errores son
invisibles**.

**El empate se rompe por el orden de puntos de código de la cadena**
(`sorted` de Python sobre `str`), y eso es una decisión, no un descuido:

- Tiene que estar roto de forma determinista o la dimensión no es
  recomputable -- y "recomputable" es su única justificación para no estar
  versionada. Sin desempate, dos ejecuciones sobre los mismos datos pueden
  dar `nombre_preferido` distinto según el orden en que la base devuelva
  las filas, y eso no se ve hasta comparar dos ejecuciones.
- **No se delega en `ORDER BY` de SQL**: la colación de PostgreSQL depende
  de `lc_collate` de la base, así que la misma tabla proyectada en dos
  bases distintas daría dos nombres preferidos distintos. El orden de
  puntos de código no depende de la configuración de nadie.
- **No es emparejar nombres.** Ordenar no funde nada: las dos grafías
  empatadas siguen siendo dos filas de `entidad_nombre` con su `veces`.
  Sólo se elige cuál se muestra.

## La guarda del lote vacío, y por qué no reutiliza la de `taxonomias`

Si una proyección sobre un L1 que **sí tiene filas** produce cero
entidades, es un error, no la orden de vaciar la dimensión. Y si produce
cero entidades sobre un L1 vacío mientras la dimensión sostiene recuentos,
también: aplicarlo pondría a cero todos los `veces` y devolvería un
reparto de aspecto normal. En la unidad 4 una reconciliación devolvió
`True` mientras **289 de los 291 registros vivos del día se enterraban con
lápidas**; una sola palabra editada en una descripción bastaba.

`taxonomias.LoteVacio`/`LoteMenguado` son las hermanas de estas dos
guardas, y aun así **no se reutilizan ni se heredan**. El motivo es
estructural y está medido, no es de estilo: `boe_agent.db.taxonomias`
importa `boe_agent.http.Cliente`, así que heredar de sus excepciones
metería un cliente HTTP en el grafo de importación de la proyección --
justo la propiedad que la restricción 4 de esta unidad convierte en
estructural ("si el cliente no está en el ámbito, no se puede llamar").
`tests/test_entidades.py::TestSinRedEstructural` fija las dos mitades: que
este módulo no importa `taxonomias`, y que `taxonomias` sí arrastra un
cliente -- para que el día que deje de hacerlo alguien vuelva a decidir
esto en vez de heredar el argumento caducado.

Lo que sí se hereda es la doctrina, palabra por palabra: se cuentan
**supervivientes, no llegadas** (un lote de tamaño normal cuyas claves no
son las vigentes tumba la dimensión entera mientras el contador de filas
dice que todo va bien), el umbral es una **proporción** de lo ya
almacenado y no un suelo fijo, y **no hay bandera ni variable de entorno
para saltárselo**.

**Y la guarda mide RECUENTOS, no cadenas distintas** (ronda de arreglo 1,
C-1). La primera versión contaba una grafía como superviviente si estaba en
el lote, sin mirar cuántas filas vigentes la llevaban: enterrando 1.792 de
las 1.925 filas de `Q2866001G` y dejando viva una fila por grafía,
`suma(veces)` caía un 93,1 % y la guarda no decía nada. Superviviente es
ahora `min(veces_antes, veces_después)` -- lo que queda **de lo que
había** --, así que el crecimiento no puede tapar una pérdida.

La otra mitad de C-1 tiene su propia respuesta, distinta a propósito: una
catástrofe concentrada en **una** entidad es pequeña vista desde la tabla
entera, y un rechazo por entidad al mismo umbral es inusable porque el
92,4 % de las entidades de un día real tienen una sola concesión. Se
cuenta, se publica con su denominador y se avisa -- ver `EntidadHundida`.

## La frontera de errores: lo que esta proyección rechaza por fila

`l1.py` tiene `cuarentena` para las filas que no puede escribir; aquí no
hay tabla equivalente, y aun así hace falta la distinción, porque **esta
proyección es de toda la tabla**: un fallo por una fila deja la dimensión
entera sin poder construirse mientras esa fila siga vigente en L1. Una
grafía que no cabe en el índice se aparta, se cuenta y se avisa
(`GrafiaInretenible`), con el mismo criterio que `l1.Rechazo` -- *una fila
inescribible es un hecho sobre esa fila, no sobre la ventana*. Sólo cuando
una entidad se queda sin **ninguna** grafía escribible aborta, y entonces
lo hace con nombre y dentro de `ErrorIngesta`
(`EntidadSinGrafiaRetenible`).

## Nada de red, y nada de re-extraer NIF

Ninguna función de este módulo recibe un `Cliente` ni importa
`boe_agent.http`. **Lo que eso vale, con precisión, separando lo
garantizado de lo meramente probable** (revisión de costuras, M-3; la
redacción es suya):

*Lo garantizado:* la proyección **no construye ni recibe un cliente HTTP**
-- `test_ninguna_funcion_publica_declara_un_parametro_cliente` exige la
lista exacta de parámetros de las funciones públicas, así que un parámetro
de más rompe aunque se llame `sesion` o `descargador` --, no importa
`taxonomias` (que sí arrastra un cliente, con su control positivo), y no
llama a `connect` / `connect_ex` / `create_connection`.

*Lo meramente probable:* **cualquier otro transporte sobre los módulos que
psycopg ya deja en el grafo -- `_socket.sendto`, `asyncio.open_connection`,
un `AF_UNIX`, un descriptor heredado -- es invisible a las dos guardas.**
Medido: un `sendto` UDP real dentro de `proyectar_entidades`, **sin
ninguna sentencia `import`**, deja la tanda entera en verde. `socket`,
`ssl`, `asyncio` y `urllib.parse` están en `sys.modules` en cuanto se
importa este módulo, arrastrados por psycopg.

No se entra en una carrera armamentística contra esa lista: se dice qué
cubre cada guarda. Una guarda que promete más de lo que da es peor que
ninguna, porque el siguiente no vuelve a mirarla. Tampoco importa `boe_agent.nif`, y eso también es
deliberado: `concesion.nif_beneficiario` **ya es** el resultado de esa
extracción (`0007`, apartado (c)), y volver a extraerlo aquí desde
`beneficiario_raw` crearía la segunda copia de la lógica que
`boe_agent.nif` existe para impedir. `forma_juridica` y `es_ute` son
columnas generadas del esquema: este módulo no las calcula ni las escribe.

## La transacción es del llamante

Como `l0.py`, `conteos.py` y `l1.py` -- y **no** como `taxonomias.py`, que
comitea por dentro. Ninguna función de aquí hace `commit()` ni
`rollback()`, ni siquiera cuando lanza: quien conduzca la proyección puede
querer escribir otras cosas en la misma transacción, y una función que la
cerrase por su cuenta se las llevaría por delante. Consecuencia que hay que
tener delante, la misma que documentan `l1` y `conteos`: **si algo de aquí
lanza después de haber tocado la base, la conexión queda en
`InFailedSqlTransaction` hasta que el llamante haga `rollback()`**. Las
dos guardas de lote corren **antes** de escribir nada, así que no dependen
de que el llamante deshaga.

## El techo de memoria, dicho y no corregido

`proyectar_entidades` carga en memoria el agregado de todo `concesion`
vigente (una fila por entidad y grafía, no una por concesión) y todas las
filas de `entidad_nombre`. Es el mismo techo que `l1.vigentes` ya tiene
declarado para una ventana, a mayor escala. Se declara en vez de paginar
porque el agregado es órdenes de magnitud menor que la tabla y porque
paginar la resolución de claves -- que necesita ver todos los `id_persona`
a la vez para decidir a qué entidad va cada uno -- exigiría dos pasadas y
una tabla temporal; hoy nadie lo pide.
"""

from __future__ import annotations

import warnings
from contextlib import contextmanager
from decimal import Decimal
from typing import NamedTuple

import psycopg
from psycopg import sql

from boe_agent.db.conexion import conectar
from boe_agent.db.migraciones import DIRECTORIO_POR_DEFECTO, aplicar
from boe_agent.errores import ErrorIngesta

#: El libro del que salen las grafías que proyecta este módulo. `entidad`
#: no lleva fuente a propósito -- una entidad puede verse en los dos libros
#: y es *"the only thing joining the two ledgers"* (`01-model.md`) --, pero
#: una GRAFÍA sí es de un libro concreto. Hoy sólo existe `concesion`, que
#: es BDNS; cuando exista la tabla de BOE, su proyección escribirá aquí
#: `'boe'` sin tocar estas filas, porque el grano de `entidad_nombre`
#: incluye `fuente`.
FUENTE = "bdns"

#: Se rechaza una proyección que conserve menos recuentos vigentes que
#: esta proporción de los que había antes. El mismo **razonamiento** que
#: `taxonomias.UMBRAL_MERMA` y `l1.UMBRAL_MERMA`: una proporción de lo ya
#: almacenado no necesita revisarse nunca según la dimensión crece,
#: mientras que un suelo fijo es una segunda copia de la verdad que se
#: queda desfasada.
#:
#: **El valor coincide hoy con los otros dos y no tiene por qué** (revisión
#: de costuras, m-3). La versión anterior de este comentario decía "el
#: mismo valor y el mismo razonamiento", lo que lo presentaba como una
#: verdad compartida mientras el código lo trata como tres políticas
#: independientes -- y quien lo leyera después no podía saber cuál de las
#: dos lecturas era la buena. Son independientes a propósito: protegen
#: poblaciones distintas (una tabla de taxonomía, una ventana de un día, la
#: dimensión entera), y ajustar una no debería mover las otras. Por eso no
#: hay ninguna atadura entre las tres constantes, y no debe haberla.
UMBRAL_MERMA = 0.8

#: Por debajo de este tamaño en bytes, una grafía cabe **siempre** en
#: `entidad_nombre_grano`, sea cual sea su entidad. No es el techo: es el
#: umbral por debajo del cual no hace falta preguntar.
#:
#: Medido contra Postgres 16 real, con texto **incompresible** y por
#: búsqueda binaria sobre el tamaño: la suma de los tres octet_length del
#: trío tiene que ser <= 2.687 bytes (`clave`=12B -> nombre máximo 2.671B;
#: `clave`=200B -> 2.483B; `clave`=500B -> 2.183B: la suma sale 2.687 en
#: los tres). `clave` está acotada por el esquema -- `'nif:'` más un NIF de
#: 9 caracteres, o `'idp:'` más un bigint -- así que nunca pasa de ~28
#: bytes, y 2.650 deja margen de sobra.
#:
#: **Y por qué esto NO es el límite, que es lo importante**: PostgreSQL
#: comprime el dato antes de medir la tupla del índice, así que
#: `'A' * 4000` **sí** cabe y 4.000 caracteres de ruido no. Un tope
#: estático rechazaría grafías que la base puede guardar, y perder una
#: grafía que la base sí puede guardar es lo único que esta tabla no puede
#: permitirse (`0008`). Por eso esto sólo decide **a quién hay que
#: preguntar**; quien decide es la base, en `_cribar_grafias_inretenibles`.
LIMITE_SEGURO_GRAFIA_BYTES = 2650

#: La clave del `pg_advisory_xact_lock` que serializa las proyecciones
#: (revisión de costuras, M-7). Un literal y no un hash del nombre del
#: módulo: `hash()` de Python depende de `PYTHONHASHSEED`, así que dos
#: procesos podrían tomar candados distintos y creerse a salvo.
#:
#: Es **de transacción**: se suelta solo en el `COMMIT` o el `ROLLBACK` del
#: llamante, así que no hay ningún camino en el que se quede tomado -- ni
#: siquiera si la proyección lanza. Y se toma **lo primero de todo**, antes
#: de leer nada, que es lo que evita el interbloqueo entre dos pasadas que
#: promuevan entidades en distinto orden.
CLAVE_DE_CANDADO = 50_008_0001

_TABLA_CONCESION = "concesion"
_TABLA_ENTIDAD = "entidad"
_TABLA_ENTIDAD_NOMBRE = "entidad_nombre"

#: La restricción diferida de `0008`: `entidad.nombre_preferido` tiene que
#: ser una grafía observada de esa misma entidad. Se comprueba a propósito
#: dentro de `proyectar_entidades` -- ver `_forzar_la_restriccion_diferida`.
_RESTRICCION_DIFERIDA = "entidad_nombre_preferido_observado"

#: Los nombres de las tres poblaciones que este módulo publica. Van como
#: constantes y viajan dentro de cada `Cuota` porque `_constraints.md` 6 lo
#: exige: una cifra sin su denominador y el nombre de su población no
#: afirma nada comprobable -- "84,2 %" le costó a una sesión anterior una
#: decisión equivocada, porque 505/600 sobre el día entero son 199/291
#: sobre las organizaciones, que es la única población que llega a L1.
POBLACION_CONCESIONES = (
    "concesiones vigentes de BDNS (concesion WHERE valid_to IS NULL), "
    "no registros recibidos de la API"
)
POBLACION_DINERO = (
    "ayuda_equivalente de las concesiones vigentes de BDNS "
    "(concesion WHERE valid_to IS NULL); ayuda_equivalente y no importe, "
    "que para instrumentos de GARANTÍA sobrestima hasta 16,7x"
)
POBLACION_ENTIDADES = "filas de la dimensión entidad (todas las procedencias)"
POBLACION_ENTIDADES_CON_NIF = (
    "entidades de la dimensión con NIF (entidad WHERE nif IS NOT NULL)"
)
POBLACION_RECUENTOS = (
    "recuentos vigentes que la dimensión sostenía antes de esta pasada "
    "(suma de entidad_nombre.veces > 0 de este libro)"
)

#: Los cuatro textos de arriba se comparan **literalmente** en
#: `tests/test_entidades.py::TestLosNombresDePoblacionDicenLaVerdad`, igual
#: que `tests/test_mascara.py` compara el patrón de la CHECK contra la
#: constante. Es la única forma de comprobar que una cadena **dice la
#: verdad**: la revisión midió que sustituir `POBLACION_CONCESIONES` por
#: exactamente el denominador equivocado del incidente del «84,2 %»
#: -- *"registros recibidos de la API el día entero"* -- dejaba la tanda
#: entera en verde, porque los tests que la vigilaban afirmaban
#: `isinstance(str)` y `.strip()`.


class DimensionVacia(ErrorIngesta):
    """La proyección produjo cero entidades y aplicarla vaciaría una
    dimensión que sostiene recuentos. No se escribe nada.

    Es el cuarto invariante del proyecto ("un resultado vacío es un error,
    no un dato") en la dimensión derivada, y la hermana de
    `taxonomias.LoteVacio` y `l1.LoteVacio`. El daño concreto no es
    teórico: aplicar un lote vacío pondría `veces = 0` en **todas** las
    grafías, dejaría todo ranking de entidades a cero y devolvería un
    reparto de aspecto perfectamente normal. En la unidad 4, la versión de
    este mismo fallo enterró 289 de los 291 registros vivos de un día
    mientras la reconciliación devolvía `True`.

    Cubre las dos maneras de llegar ahí, y el mensaje las distingue porque
    el arreglo es distinto:

    - **L1 tiene filas vigentes y no salió ninguna entidad.** Es un bug de
      este módulo o de la consulta: cada fila vigente de `concesion` trae
      `beneficiario_raw` e `id_persona` NOT NULL, así que siempre produce
      una entidad.
    - **L1 no tiene ninguna fila vigente y la dimensión sí tiene
      recuentos.** Es el caso de la unidad 4: algo enterró la tabla entera.
      La dimensión se deja intacta.

    Lo que **no** es un error, y por eso la guarda no es "si el lote está
    vacío, lanza": proyectar sobre una base recién migrada, donde no hay
    nada que destruir. Eso devuelve un reparto a cero. Sin esa distinción,
    la primera ejecución de todas no tendría camino de vuelta -- que es
    exactamente lo que `l1.LoteVacio` documenta para su propio caso.
    """


class DimensionMenguada(ErrorIngesta):
    """La proyección conservaría menos grafías con recuento de las que
    `UMBRAL_MERMA` permite. No se escribe nada.

    `DimensionVacia` sólo detecta el extremo. Una proyección que trae tres
    de las 133 grafías de una entidad no está vacía, y aun así pone a cero
    las otras 130 y devuelve un reparto de aspecto normal. Es el mismo
    fallo visto en un punto intermedio, y tiene los mismos dos precedentes:
    `taxonomias.LoteMenguado` y `l1.VentanaMenguada`.

    **Cuenta supervivientes, no llegadas.** Contar lo que llega no dice
    nada sobre lo que se conserva: un lote de 133 grafías nuevas para
    entidades nuevas cumpliría cualquier comparación de tamaño y dejaría
    las 133 anteriores a cero. Superviviente es una grafía que tenía
    `veces > 0` y sigue teniéndolo -- mirando su clave **después** de las
    promociones, para que una entidad que adquiere un NIF (y por tanto
    cambia de clave) no cuente como pérdida.

    **Qué hacer si la desaparición es real.** Si BDNS retirase de verdad
    casi todo, esta guarda lo rechazaría una y otra vez, y no hay bandera,
    variable de entorno ni parámetro para saltársela: la ausencia de escape
    es deliberada, porque el escape dejaría pasar también todos los
    vaciados accidentales futuros. La salida es la misma que en sus dos
    hermanas: comprobar contra la fuente que la desaparición es real,
    dejar registrada la decisión donde este proyecto las registra, y
    aplicarla como un cambio deliberado y revisado -- **no** bajando
    `UMBRAL_MERMA` para que quepa un caso, que lo deja bajado para todos
    los demás.
    """


class IdPersonaNoPositivo(ErrorIngesta):
    """`concesion` vigente sostiene un `id_persona` que no es positivo. No
    se escribe nada.

    Es la segunda mitad de C-1 de la revisión de costuras. La primera está
    donde tiene que estar -- `concesion_id_persona_positivo` en `0007` y su
    espejo en `l1._revisar_escribible`, que manda la fila a `cuarentena` --,
    así que por el camino normal este valor ya no llega a L1. Esto cubre lo
    que aquello no puede: **las filas que se escribieron antes de que esa
    guarda existiera**. Sin esto, una de ellas mataba la proyección con una
    `CheckViolation` cruda, fuera de `ErrorIngesta`, con la transacción rota
    y de forma permanente -- toda pasada posterior abortaba igual, porque
    esta proyección es de toda la tabla y no tiene ventana que aislar.

    Con esto el fallo sigue siendo permanente hasta que alguien arregle el
    dato, y ésa es la diferencia que importa: es **nombrado, dentro de la
    frontera de errores, antes de escribir nada y con la transacción del
    llamante viva**, y el mensaje dice qué `id` de `concesion` hay que
    mirar. Un fallo permanente y diagnosticable se arregla; uno permanente
    y anónimo se abandona."""


class DimensionIncoherente(ErrorIngesta):
    """Una restricción de `entidad` o `entidad_nombre` rechazó una fila que
    esta proyección intentó escribir.

    Es la hermana de `l1.FilaIncoherente` y existe por el mismo motivo, con
    la misma inversión deliberada: **describe un bug nuestro y aun así se
    reetiqueta**. El contrato de todo lo demás del proyecto (`l1`,
    `taxonomias`, `conteos`) es que un fallo esperado de ingesta llega como
    `ErrorIngesta`; un llamante que capture `ErrorIngesta` no veía pasar
    ninguno de los cuatro caminos que la revisión de costuras inventarió en
    M-6, porque todos subían como excepción cruda de psycopg.

    **Lo que esta clase NO arregla, y hay que decirlo**: la transacción del
    llamante queda rota igual (`InFailedSqlTransaction`), porque el error
    llega de la base después de haber escrito. Lo que cambia es que el
    llamante puede **reconocerlo** y hacer `rollback()` en su manejador de
    `ErrorIngesta` en vez de dejar subir una excepción que su contrato no
    nombra. Es exactamente lo que hace `l1.FilaIncoherente`, y el
    diagnóstico que aporta es el mismo: la restricción por su nombre."""


class EntidadSinGrafiaRetenible(ErrorIngesta):
    """Una entidad se queda sin ninguna grafía que el índice pueda guardar.
    No se escribe nada.

    Es el extremo de `GrafiaInretenible`: mientras a la entidad le quede una
    grafía escribible, la larga se rechaza y la proyección sigue (es el
    trato de `l1.Rechazo`: *una fila inescribible es un hecho sobre esa
    fila, no sobre la ventana*). Si no le queda ninguna, no hay
    `nombre_preferido` que escribir -- la columna es NOT NULL y
    `entidad_nombre_preferido_observado` exige que sea una grafía observada
    --, así que la entidad no es escribible y sus concesiones se quedarían
    sin fila en `entidad`. Eso rompería la referencia que sustituye a la
    FOREIGN KEY de `01-model.md`, y prefiero un error con nombre y
    `ErrorIngesta` antes que una entidad que desaparece en silencio.

    Se lanza **antes de escribir nada en la dimensión**, así que la
    transacción del llamante sigue viva y `entidad`/`entidad_nombre` quedan
    como estaban. El matiz de "nada" es de la revisión de costuras (m-7) y
    es real: `_cribar_grafias_inretenibles` corre antes que las dos guardas
    de lote y, cuando hay alguna grafía candidata, ejecuta un
    `CREATE TEMP TABLE ... ON COMMIT DROP`. Es DDL dentro de la transacción
    del llamante -- transaccional, invisible fuera de la sesión y retirada
    en el `COMMIT` --, pero es una escritura, y decirlo es más barato que
    que alguien la descubra depurando."""


class GrafiaInretenible(UserWarning):
    """Una grafía observada no cabe en `entidad_nombre_grano` y no se
    guarda. Se cuenta, se publica y se avisa; no aborta.

    `concesion.beneficiario_raw` es `text` sin tope y el índice del grano es
    un btree, que no admite una tupla de más de ~2.704 bytes. `0008` deja
    dicho el techo y elige **no** poner límite de longitud a la columna,
    porque inventar un número que la fuente no da sería fabricar un dato.

    Lo que la revisión midió es que el daño era mucho mayor que «se pierde
    esa grafía»: el `ProgramLimitExceeded` subía **fuera de `ErrorIngesta`**,
    con la transacción del llamante rota, y como esta proyección es de toda
    la tabla y no tiene ventana ni cuarentena, **toda la dimensión** dejaba
    de poder construirse mientras esa fila siguiera vigente en L1. Un
    beneficiario con un nombre largo bloqueaba el proyecto entero.

    Quien decide si cabe es **la base y no una constante**: PostgreSQL
    comprime antes de medir, así que 4.000 caracteres repetitivos caben y
    4.000 de ruido no. Ver `_cribar_grafias_inretenibles`."""


class EntidadHundida(UserWarning):
    """Una entidad pierde más de `1 - UMBRAL_MERMA` de sus recuentos
    vigentes en una sola pasada. Se cuenta, se publica y se avisa; no
    rechaza.

    **Por qué no rechaza, y está medido.** `DimensionMenguada` mira la tabla
    entera, así que una catástrofe concentrada en una sola entidad -- que es
    lo único que importa para un ranking de entidades, que es para lo que
    existe esta dimensión -- puede ser pequeña vista desde arriba: la
    revisión midió un −92,7 % de `Q2866001G` que es sólo un −38,4 % de la
    tabla. Pero un rechazo **por entidad** al mismo umbral es inusable:
    sobre `organizaciones_2025-11-20.json`, **2.068 de las 2.238 entidades
    (92,4 %) tienen una sola concesión**, así que retirar un solo registro
    de cualquiera de ellas es una pérdida del 100 % de esa entidad y
    tumbaría la proyección entera -- sin bandera para saltárselo, que es
    justamente el daño permanente que la propia revisión llama irrecuperable
    en otro sitio.

    Así que las dos magnitudes se tratan distinto y a propósito: la global
    **rechaza** (es la hermana de `taxonomias.LoteMenguado` y
    `l1.VentanaMenguada`), y la de una entidad **se publica con su
    denominador** -- `ResultadoEntidades.peor_hundimiento` y
    `entidades_hundidas` -- y se avisa. Un hundimiento por entidad deja de
    ser silencioso sin convertir la dimensión en irreconstruible."""


class DerivaNifIdPersona(UserWarning):
    """El 1:1 entre NIF e `idPersona` dejó de cumplirse en los datos.

    Medido 1:1 exacto sobre 23.922 NIF distintos, en los dos sentidos, con
    **cero violaciones** (`_medido.md` Q4). La unidad 4 guardó `id_persona`
    en `concesion` **precisamente** para que esta unidad pudiera contrastar
    su propia extracción de NIF contra la agrupación que hace la propia
    BDNS, en vez de fiarse a ciegas de una de las dos.

    Es **advertencia de deriva, no aborto** (`PLAN.md` D-5): el mismo trato
    que el proyecto da ya a las cifras absolutas de la API en vivo. Abortar
    dejaría que un campo **sin contrato público** -- `idPersona` es un id
    interno de BDNS que ni siquiera publica BOE -- tumbase una ventana
    entera.

    Qué hace la proyección cuando salta, y por qué así:

    - **Un `idPersona` con varios NIF**: cada NIF sigue siendo su propia
      entidad (la decisión 2 no se toca: el NIF es la clave donde lo hay).
      El `idPersona` se guarda en **una sola** de ellas, la del NIF menor
      en orden de puntos de código, porque `entidad_id_persona_unico` no
      admite dos. Las demás quedan con `id_persona` NULL: se pierde un
      puntero de vuelta, no un dato -- las filas de `concesion` conservan
      su `id_persona` intacto.
    - **Un NIF con varios `idPersona`**: la entidad es una sola (la del
      NIF) y guarda el `idPersona` menor. Los demás no caben en la fila.

    Las dos resoluciones son deterministas a propósito: la dimensión tiene
    que ser recomputable, y un desempate por orden de llegada la rompería.
    """


class Cuota(NamedTuple):
    """Una cifra publicada, con su denominador y el nombre de su población
    **pegados al valor**.

    Existe para que no se pueda publicar un porcentaje suelto: la
    restricción 6 de la unidad lo exige, y el tipo la convierte en algo que
    no se puede incumplir por descuido. `numerador` y `denominador` son
    `int` para recuentos y `Decimal` para dinero -- nunca `float`, que para
    importes perdería exactitud."""

    numerador: int | Decimal
    denominador: int | Decimal
    poblacion: str

    @property
    def porcentaje(self) -> float | None:
        """`None` cuando el denominador es cero, **no** `0.0`.

        Una cuota sobre una población vacía no es "0 %": es una cuota sin
        denominador. Devolver cero publicaría una cifra tranquilizadora
        donde no hay nada medido, que es la forma exacta del defecto que
        este proyecto lleva veintiún veces registrado."""
        if not self.denominador:
            return None
        return float(self.numerador) * 100 / float(self.denominador)


class ResultadoEntidades(NamedTuple):
    """El reparto de una proyección, con las **seis** cuotas que la unidad
    publica: `peor_hundimiento`, `cuota_recuentos_conservados`,
    `cuota_no_atribuidos`, `cuota_dinero_no_atribuido`,
    `cuota_nif_sin_forma_juridica` y `cuota_utes`.

    (Revisión de rama, M-8, corregido 2026-09-13: este docstring, el de
    `proyectar_entidades` y el de `_informar` decían **"las tres cuotas"**.
    Las dos últimas se añadieron tarde -- m-6 de la revisión -- y ningún
    docstring se movió con ellas. Importa porque una de las dos huérfanas
    era `cuota_nif_sin_forma_juridica`, que es justo la cifra que la
    decisión O1.3 del propietario obliga a contar y publicar: el módulo la
    calculaba y la imprimía, y su propio titular la dejaba fuera de la
    cuenta.)

    `concesiones_vigentes` es el denominador de todo lo demás y por eso
    viaja aquí: un reparto sin él no permite comprobar que la suma cuadra."""

    concesiones_vigentes: int
    entidades_nuevas: int
    entidades_actualizadas: int
    entidades_promovidas: int
    entidades_liberadas: int
    entidades_retenidas: int
    entidades_hundidas: int
    grafias_nuevas: int
    grafias_actualizadas: int
    grafias_retenidas_a_cero: int
    grafias_inretenibles: int
    peor_hundimiento: Cuota
    cuota_recuentos_conservados: Cuota
    cuota_no_atribuidos: Cuota
    cuota_dinero_no_atribuido: Cuota
    cuota_nif_sin_forma_juridica: Cuota
    cuota_utes: Cuota


class _Entidad:
    """Una entidad en construcción: lo que se sabe de ella antes de
    escribirla. No es parte de la API pública."""

    __slots__ = ("clave", "nif", "id_persona", "grafias")

    def __init__(self, clave: str, nif: str | None) -> None:
        self.clave = clave
        self.nif = nif
        self.id_persona: int | None = None
        self.grafias: dict[str, int] = {}

    @property
    def nombre_preferido(self) -> str:
        """La grafía más frecuente; el empate se rompe por orden de puntos
        de código. Ver la cabecera del módulo para por qué así y por qué no
        con `ORDER BY`."""
        return min(self.grafias.items(), key=lambda par: (-par[1], par[0]))[0]


def _exigir_transaccion(conn: psycopg.Connection, funcion: str) -> None:
    """Precondición de todo lo que escribe aquí, igual que en
    `l0.guardar_pagina`, `conteos.registrar_observacion`,
    `l1.guardar_concesiones` y `migraciones.aplicar`: sin
    `autocommit=False` no hay transacción que el llamante controle, y la
    atomicidad "una proyección, un commit" dejaría de existir sin que nada
    fallara."""
    if conn.autocommit:
        raise ValueError(
            f"{funcion} exige conn.autocommit is False: la transacción es "
            f"del llamante, y sin ella una proyección a medias quedaría "
            f"escrita"
        )


# --- lectura ------------------------------------------------------------------


def _concesiones_vigentes(conn: psycopg.Connection) -> int:
    with conn.cursor() as cur:
        cur.execute(
            sql.SQL("SELECT count(*) FROM {t} WHERE valid_to IS NULL").format(
                t=sql.Identifier(_TABLA_CONCESION)
            )
        )
        return cur.fetchone()[0]


def _agregado_de_l1(conn: psycopg.Connection) -> list[tuple]:
    """Una fila por (NIF, `id_persona`, grafía) con su recuento de filas
    **vigentes** y su suma de `ayuda_equivalente`. El `GROUP BY` lo hace la
    base: es lo que la tabla sabe hacer mejor, y devuelve órdenes de
    magnitud menos filas que `concesion`.

    **Trae el dinero porque es UNA SOLA SENTENCIA, y por tanto una sola
    instantánea** (revisión de costuras, M-1). `conectar()` no fija nivel de
    aislamiento, así que la conexión está en `READ COMMITTED` y **cada
    sentencia toma su propia instantánea**. Con las cifras repartidas entre
    cuatro lecturas de `concesion`, un `ResultadoEntidades` llegó a publicar
    `concesiones_vigentes=8` junto a `cuota_no_atribuidos=41/48`: seis
    cifras de las que **no hubo ningún instante en que todas fueran
    ciertas a la vez**, y la pasada devolvía éxito. Publicar eso es
    exactamente lo que `_constraints.md` 6 existe para impedir -- el
    denominador está para que la cifra sea comprobable, y uno de otra
    instantánea la hace incomprobable sin que nada se ponga rojo.

    Ahora `concesiones_vigentes` y las dos cuotas sobre `concesion` salen
    **de estas filas**, no de tres consultas más. Las funciones públicas
    `cuota_de_*` siguen existiendo y siguen consultando la base -- cada una
    es una sentencia, luego internamente consistente --, pero la proyección
    ya no las usa para construir su reparto."""
    with conn.cursor() as cur:
        cur.execute(
            sql.SQL(
                "SELECT nif_beneficiario, id_persona, beneficiario_raw, count(*), "
                "       sum(ayuda_equivalente) "
                "FROM {t} WHERE valid_to IS NULL "
                "GROUP BY nif_beneficiario, id_persona, beneficiario_raw"
            ).format(t=sql.Identifier(_TABLA_CONCESION))
        )
        return cur.fetchall()


def _entidades_almacenadas(conn: psycopg.Connection) -> dict[str, tuple]:
    """`clave -> (nif, id_persona)` de lo que ya hay en la dimensión."""
    with conn.cursor() as cur:
        cur.execute(
            sql.SQL("SELECT clave, nif, id_persona FROM {t}").format(
                t=sql.Identifier(_TABLA_ENTIDAD)
            )
        )
        return {clave: (nif, idp) for clave, nif, idp in cur.fetchall()}


def _grafias_almacenadas(conn: psycopg.Connection) -> list[tuple]:
    """`(id, entidad_clave, nombre_raw, fuente, veces)` de las grafías **de
    este libro**.

    Se leen todas las de `FUENTE`, no sólo las de recuento positivo: una
    grafía retenida a cero que vuelve a observarse es una actualización, no
    un alta, y contarla como alta fabricaría una primera aparición que no
    ocurrió.

    **Y se filtra por `fuente`, que es el arreglo de M-4 de la revisión.**
    Sin el filtro, esta proyección leía también las grafías `'boe'`, ninguna
    de las cuales puede estar en su lote -- así que las ponía todas a cero y,
    pasado el umbral, `DimensionMenguada` la bloqueaba a sí misma para
    siempre: medido, **una sola** grafía de BOE sobre dos de BDNS bastaba.
    La constante `FUENTE` prometía que los dos libros no se tocan; ahora es
    verdad en las dos direcciones."""
    with conn.cursor() as cur:
        cur.execute(
            sql.SQL(
                "SELECT id, entidad_clave, nombre_raw, fuente, veces FROM {t} "
                "WHERE fuente = %s"
            ).format(t=sql.Identifier(_TABLA_ENTIDAD_NOMBRE)),
            (FUENTE,),
        )
        return cur.fetchall()


# --- resolución de claves -----------------------------------------------------


def _resolver(
    agregado: list[tuple], almacenadas: dict[str, tuple]
) -> tuple[dict[str, _Entidad], dict[str, str]]:
    """Del agregado de L1 a las entidades, con sus claves ya decididas.

    Devuelve `(entidades_por_clave, promociones)`, donde `promociones` va
    de la clave `idp:N` que ya existe a la clave `nif:X` que le
    corresponde ahora."""
    _verificar_id_persona_positivo(agregado)

    nifs_por_id_persona: dict[int, set[str]] = {}
    for nif, id_persona, _nombre, _veces, _dinero in agregado:
        if nif is not None:
            nifs_por_id_persona.setdefault(id_persona, set()).add(nif)

    #: "Una clave publicada no se desaprende". Si la dimensión ya tiene un
    #: NIF para este `id_persona` y esta pasada no lo trae, es más probable
    #: que sea un hueco de la fuente que una corrección -- el esquema
    #: permite el retroceso mecánicamente y la decisión de no hacerlo es de
    #: aquí (`0008`, apartado (4), último párrafo).
    nif_almacenado_por_id_persona = {
        idp: nif for nif, idp in almacenadas.values() if nif is not None and idp
    }

    def _nif_del_cubo(id_persona: int) -> str | None:
        """El NIF al que pertenece una fila SIN NIF propio, si su
        `id_persona` tiene uno por algún otro lado."""
        del_lote = nifs_por_id_persona.get(id_persona)
        if del_lote:
            return min(del_lote)
        return nif_almacenado_por_id_persona.get(id_persona)

    entidades: dict[str, _Entidad] = {}
    id_personas_por_clave: dict[str, set[int]] = {}
    for nif, id_persona, nombre, veces, _dinero in agregado:
        efectivo = nif if nif is not None else _nif_del_cubo(id_persona)
        clave = f"nif:{efectivo}" if efectivo is not None else f"idp:{id_persona}"
        entidad = entidades.get(clave)
        if entidad is None:
            entidad = entidades[clave] = _Entidad(clave, efectivo)
        entidad.grafias[nombre] = entidad.grafias.get(nombre, 0) + veces
        id_personas_por_clave.setdefault(clave, set()).add(id_persona)

    _asignar_id_persona(entidades, id_personas_por_clave)

    promociones = _promociones_seguras(entidades, almacenadas)
    _un_solo_dueno_por_id_persona(entidades)
    # Una promoción cuyo destino acaba de perder el `id_persona` sobre el
    # que se calculó ya no es la misma promoción: se retira.
    promociones = {
        vieja: nueva
        for vieja, nueva in promociones.items()
        if entidades[nueva].id_persona == int(vieja.removeprefix("idp:"))
    }
    return entidades, promociones


def _verificar_id_persona_positivo(agregado: list[tuple]) -> None:
    """C-1 de la revisión de costuras, segunda mitad. Ver
    `IdPersonaNoPositivo` para por qué existe además de la CHECK de `0007`
    y de su espejo en `l1._revisar_escribible`."""
    malos = sorted({fila[1] for fila in agregado if fila[1] is not None and fila[1] <= 0})
    if not malos:
        return
    raise IdPersonaNoPositivo(
        f"concesion vigente sostiene {len(malos)} id_persona no positivo(s) "
        f"{malos[:5]}: `entidad` construye su clave primaria generada sobre "
        f"ese valor ('idp:' || id_persona) y `entidad_id_persona_positivo` "
        f"lo rechaza. No se escribe nada. Esas filas son anteriores a "
        f"`concesion_id_persona_positivo`; hay que reprocesarlas desde L0, "
        f"donde el parser las mandará ahora a cuarentena"
    )


def _un_solo_dueno_por_id_persona(entidades: dict[str, _Entidad]) -> None:
    """La invariante, en un solo sitio: **ningún `id_persona` se reclama
    dos veces en un lote**.

    C-2 de la revisión de costuras, y el hallazgo tiene su propia lección.
    El arreglo del Crítico anterior (no promover contra una clave ocupada)
    devolvía a la entidad del lote el `id_persona` **almacenado**, sin
    comprobar que ninguna otra entidad de ese mismo lote ya lo reclamaba.
    Cuando dos derivas se cruzaban sobre el mismo par, `_upsert_entidades`
    chocaba contra `entidad_id_persona_unico` con una `UniqueViolation`
    cruda, permanente y **después de haber escrito** -- que es justo lo que
    D-5 del PLAN prohíbe: *«advertencia de deriva, no aborto»*.

    Cerrar un Crítico abriendo a su hermano es lo que pasa cuando el
    arreglo toca una invariante compartida y la invariante no vive en
    ningún sitio. Ahora vive aquí, corre **siempre** -- no sólo en el
    camino que la rompió -- y hay un test que la afirma como invariante y
    no como síntoma.

    **Quién gana el empate: la clave menor en orden de puntos de código.**
    Determinista, que es lo que exige que la dimensión sea recomputable.

    Y esa regla sola ya protege lo único que había que proteger: una
    entidad `idp:N` **no puede** ceder su `id_persona` -- es parte de su
    clave generada, y quitárselo la dejaría inescribible --, y no hace
    falta ninguna excepción para ella porque `'idp:' < 'nif:'` en orden de
    puntos de código, así que un `idp:` siempre gana a un `nif:`. Los dos
    prefijos son los dos únicos que `0008` puede producir.

    *(La primera versión de este arreglo llevaba esa excepción escrita
    aparte. Una mutación que la borraba dejó la tanda entera en verde: era
    **código muerto**, porque `sorted` ya hacía lo mismo. Se quita en vez de
    taparla con un test que la fingiera alcanzable, y lo que se fija es el
    hecho del que depende -- el orden de los dos prefijos --, que es lo que
    se rompería si alguien los cambiara.)*"""
    duenyo: dict[int, str] = {}
    for clave, entidad in sorted(entidades.items()):
        id_persona = entidad.id_persona
        if id_persona is None:
            continue
        anterior = duenyo.get(id_persona)
        if anterior is None:
            duenyo[id_persona] = clave
            continue
        ganador, perdedor = sorted((anterior, clave))
        duenyo[id_persona] = ganador
        entidades[perdedor].id_persona = None
        warnings.warn(
            f"deriva NIF<->idPersona: el idPersona {id_persona} lo reclaman "
            f"{anterior} y {clave} en el mismo lote; se guarda en {ganador} y "
            f"{perdedor} queda sin id_persona. Las filas de concesion "
            f"conservan el suyo, así que no se pierde ningún dato -- sólo un "
            f"puntero de vuelta",
            DerivaNifIdPersona,
            stacklevel=4,
        )


def _promociones_seguras(
    entidades: dict[str, _Entidad], almacenadas: dict[str, tuple]
) -> dict[str, str]:
    """Las promociones `idp:N` -> `nif:X` que **se pueden hacer**, y el
    arreglo de la fila que no.

    C-2 de la revisión, y era un Crítico: `_promover` hace
    `UPDATE entidad SET nif = ...`, y como `clave` es generada eso cambia la
    PRIMARY KEY. Si `nif:X` **ya existe**, salta `entidad_pkey` con una
    `UniqueViolation` cruda -- fuera de `ErrorIngesta` --, después de haber
    escrito, con la transacción del llamante rota. Y el estado que lo
    dispara es persistente, así que la pasada siguiente abortaba igual: la
    dimensión dejaba de ser recomputable, que es la única justificación que
    D1 da para que `entidad` no esté versionada.

    *(La versión anterior de este código afirmaba en su docstring que lo que
    saltaría era `entidad_id_persona_unico`. Era falso, está medido como
    falso, y la afirmación se retira entera en vez de remendarse: una
    costura registrada con el choque equivocado es peor que no registrar
    nada, porque quien la lea buscará lo que no va a encontrar.)*

    Cuando la clave de destino ya está ocupada, esto **no promueve**: deja
    las dos filas donde están y le devuelve a la entidad del lote el
    `id_persona` que su fila ya tenía almacenado -- que puede ser otro, o
    ninguno --, para que el upsert no intente robarle el suyo al fantasma y
    chocar contra `entidad_id_persona_unico`. No se pierde nada: las grafías
    del fantasma siguen colgando de él por su FOREIGN KEY, y el fantasma
    aparece en `entidades_retenidas`. Se avisa como deriva, porque eso es lo
    que es: el mismo NIF publicado bajo un `idPersona` distinto del que
    tenía."""
    promociones: dict[str, str] = {}
    for clave, entidad in sorted(entidades.items()):
        if entidad.nif is None or entidad.id_persona is None:
            continue
        vieja = f"idp:{entidad.id_persona}"
        if vieja not in almacenadas:
            continue
        if clave not in almacenadas:
            promociones[vieja] = clave
            continue
        warnings.warn(
            f"deriva NIF<->idPersona: {clave} ya existe y el idPersona "
            f"{entidad.id_persona} sigue ocupado por {vieja}, así que no se "
            f"promueve: las dos filas se quedan donde están y {clave} "
            f"conserva el id_persona que ya tenía. Ninguna grafía se pierde",
            DerivaNifIdPersona,
            stacklevel=3,
        )
        entidad.id_persona = almacenadas[clave][1]
    return promociones


#: (La asignación de arriba ya no puede romper la invariante por sí sola:
#: `_un_solo_dueno_por_id_persona` corre después y siempre. Ver C-2.)


def _asignar_id_persona(
    entidades: dict[str, _Entidad], id_personas_por_clave: dict[str, set[int]]
) -> None:
    """Reparte los `id_persona` entre las entidades, con la restricción de
    que cada uno cabe en **una sola** fila (`entidad_id_persona_unico`).

    En los datos medidos esto es trivial -- 1:1 exacto sobre 23.922 NIF --
    y por eso todo lo que no sea trivial sale por `DerivaNifIdPersona`."""
    duenyo: dict[int, str] = {}
    for clave, id_personas in sorted(id_personas_por_clave.items()):
        for id_persona in id_personas:
            anterior = duenyo.get(id_persona)
            if anterior is None:
                duenyo[id_persona] = clave
            elif anterior != clave:
                ganador, perdedor = sorted((anterior, clave))
                duenyo[id_persona] = ganador
                warnings.warn(
                    f"deriva NIF<->idPersona: el idPersona {id_persona} "
                    f"aparece bajo {anterior} y {clave}; se guarda en "
                    f"{ganador} y {perdedor} queda sin id_persona. Las "
                    f"filas de concesion conservan el suyo",
                    DerivaNifIdPersona,
                    stacklevel=3,
                )

    suyos: dict[str, set[int]] = {}
    for id_persona, clave in duenyo.items():
        suyos.setdefault(clave, set()).add(id_persona)

    for clave, entidad in entidades.items():
        candidatos = suyos.get(clave, set())
        if len(candidatos) > 1:
            warnings.warn(
                f"deriva NIF<->idPersona: {clave} aparece con varios "
                f"idPersona ({sorted(candidatos)}); la fila guarda el menor. "
                f"Medido 1:1 sobre 23.922 NIF, en los dos sentidos, con cero "
                f"violaciones",
                DerivaNifIdPersona,
                stacklevel=3,
            )
        entidad.id_persona = min(candidatos) if candidatos else None


class _Cabe(Exception):
    """Señal interna: la grafía de prueba entró en el índice. Se usa para
    salir del `with conn.transaction()` deshaciendo el SAVEPOINT -- no se
    quiere dejar escrita la fila de prueba, sólo saber si cabía."""


def _cribar_grafias_inretenibles(
    conn: psycopg.Connection, entidades: dict[str, _Entidad]
) -> int:
    """Aparta las grafías que `entidad_nombre_grano` no puede guardar.
    Devuelve cuántas.

    **Quien decide si cabe es la base, no una constante**, y eso es la
    decisión de este arreglo. Un tope estático de bytes rechazaría grafías
    que la base sí puede guardar -- PostgreSQL comprime el dato antes de
    medir la tupla del índice, así que `'A' * 4000` cabe y 4.000 caracteres
    de ruido no --, y perder una grafía que cabe es lo único que esta tabla
    no puede permitirse (`0008`). `LIMITE_SEGURO_GRAFIA_BYTES` no decide
    nada: sólo dice **a quién hay que preguntar**, para que una población
    normal no pague una sola consulta de más (medido: el `beneficiario_raw`
    más largo de las tres fixturas son 136 bytes, así que el camino normal
    ni crea la tabla temporal).

    La pregunta se hace contra una tabla **temporal** con el mismo índice y
    dentro de un SAVEPOINT: la fila de prueba nunca llega a existir, y un
    fallo no rompe la transacción del llamante. No se pregunta contra
    `entidad_nombre` porque su FOREIGN KEY es inmediata y la entidad puede
    no existir todavía -- y en una primera pasada no existe ninguna.

    Se hace **antes de las guardas y antes de escribir nada**: una grafía
    apartada no puede ser `nombre_preferido`, y la entidad que se quede sin
    ninguna tiene que abortar antes de que la dimensión se toque."""
    candidatas = [
        (entidad, nombre)
        for entidad in entidades.values()
        for nombre in list(entidad.grafias)
        if len(nombre.encode("utf-8")) > LIMITE_SEGURO_GRAFIA_BYTES
    ]
    if not candidatas:
        return 0

    apartadas = 0
    with conn.cursor() as cur:
        cur.execute(
            "CREATE TEMP TABLE IF NOT EXISTS _entidad_nombre_cabe ("
            "  entidad_clave text, nombre_raw text, fuente text,"
            "  UNIQUE (entidad_clave, nombre_raw, fuente)"
            ") ON COMMIT DROP"
        )
        for entidad, nombre in candidatas:
            try:
                with conn.transaction():
                    cur.execute(
                        "INSERT INTO _entidad_nombre_cabe VALUES (%s, %s, %s)",
                        (entidad.clave, nombre, FUENTE),
                    )
                    raise _Cabe
            except _Cabe:
                continue
            except psycopg.errors.ProgramLimitExceeded:
                del entidad.grafias[nombre]
                apartadas += 1
                warnings.warn(
                    f"grafía inretenible en {entidad.clave}: "
                    f"{len(nombre.encode('utf-8'))} bytes no caben en "
                    f"entidad_nombre_grano. No se guarda esa grafía; la "
                    f"entidad y el resto de las suyas sí. El registro crudo "
                    f"sigue entero en concesion y en L0",
                    GrafiaInretenible,
                    stacklevel=3,
                )

    sin_nada = sorted(c for c, e in entidades.items() if not e.grafias)
    if sin_nada:
        raise EntidadSinGrafiaRetenible(
            f"{len(sin_nada)} entidad(es) se quedan sin ninguna grafía que "
            f"el índice pueda guardar: {sin_nada[:5]}. No se escribe nada -- "
            f"sin grafía no hay nombre_preferido, y sin entidad sus "
            f"concesiones se quedarían sin fila en entidad"
        )
    return apartadas


# --- guardas ------------------------------------------------------------------


def _verificar_no_vacia(
    vigentes: int,
    entidades: dict[str, _Entidad],
    grafias_con_recuento: int,
    recuentos_sostenidos: int = 0,
) -> None:
    if entidades:
        return
    if vigentes > 0:
        raise DimensionVacia(
            f"la proyección salió vacía sobre {vigentes} concesiones "
            f"vigentes: cada fila vigente trae beneficiario e id_persona, "
            f"así que cero entidades es un fallo de la proyección, no la "
            f"orden de vaciar la dimensión. Las dos cifras salen del MISMO "
            f"agregado (una sentencia, una instantánea), así que esto no "
            f"puede venir de una escritura concurrente"
        )
    if grafias_con_recuento > 0:
        # Las DOS magnitudes, y en este orden: lo que se destruiría son
        # RECUENTOS, y las grafías son sólo las filas donde viven. Nombrar
        # sólo las grafías fue el Crítico 1 de la ronda de arreglo un
        # escalón más allá, en `DimensionMenguada`: sobre `Q2866001G` son
        # 133 cadenas distintas y 1.925 recuentos, y quien lee "133" no
        # tiene forma de saber el tamaño de lo que se estaba a punto de
        # poner a cero.
        raise DimensionVacia(
            f"no hay ninguna concesión vigente y la dimensión sostiene "
            f"{recuentos_sostenidos} recuentos vigentes repartidos en "
            f"{grafias_con_recuento} grafías con recuento: aplicar esto los "
            f"pondría todos a cero y devolvería un reparto de aspecto "
            f"normal. No se escribe nada"
        )


def _verificar_no_menguada(
    supervivientes: int, anteriores: int, peor: Cuota | None
) -> None:
    """La guarda global, **sobre los recuentos** y no sobre el número de
    cadenas distintas.

    C-1 de la revisión, y era un Crítico: la versión anterior contaba una
    grafía como superviviente si estaba en el lote, con independencia de
    cuántas filas vigentes la llevaran. Enterrando 1.792 de las 1.925 filas
    de `Q2866001G` y dejando viva **una fila por grafía**, `suma(veces)`
    caía de 1.925 a 133 -- el 93,1 % de los recuentos -- y la guarda no
    decía nada, con el reparto informando `retenidas_a_cero=0`. Era
    literalmente el incidente de la unidad 4 que `DimensionMenguada` cita en
    su propio docstring.

    Superviviente es ahora `min(veces_antes, veces_después)`: lo que queda
    **de lo que había**. El crecimiento no es supervivencia, así que un lote
    que crece no puede tapar una pérdida."""
    if supervivientes >= UMBRAL_MERMA * anteriores:
        return
    detalle = (
        ""
        if peor is None
        else (
            f" El hundimiento mayor es {peor.poblacion}: "
            f"{peor.numerador}/{peor.denominador}."
        )
    )
    raise DimensionMenguada(
        f"la proyección conserva {supervivientes} de los {anteriores} "
        f"recuentos vigentes que sostenía la dimensión, por debajo del "
        f"{UMBRAL_MERMA:.0%} que exige UMBRAL_MERMA.{detalle} No se escribe "
        f"nada: dejar la dimensión desactualizada es preferible a dejarla "
        f"vaciada. No hay ninguna bandera para saltarse esto"
    )


# --- escritura ----------------------------------------------------------------


def _promover(conn: psycopg.Connection, promociones: dict[str, str]) -> int:
    """Una entidad del cubo sin NIF que adquiere uno cambia de clave, y sus
    grafías la siguen por `ON UPDATE CASCADE` (`0008`, apartado (4)).

    Se hace **antes** del upsert porque el upsert no ve este caso: la clave
    nueva no choca con la vieja, así que la PRIMARY KEY no dice nada de
    ella.

    Las promociones que llegan aquí son sólo las **seguras**: las que no
    chocan contra una clave ya ocupada. Quien las filtra es
    `_promociones_seguras`, y el porqué está entero en su docstring."""
    if not promociones:
        return 0
    with conn.cursor() as cur:
        cur.executemany(
            sql.SQL("UPDATE {t} SET nif = %(nif)s WHERE clave = %(vieja)s").format(
                t=sql.Identifier(_TABLA_ENTIDAD)
            ),
            [
                {"vieja": vieja, "nif": nueva.removeprefix("nif:")}
                for vieja, nueva in promociones.items()
            ],
        )
    return len(promociones)


def _liberar_id_persona(
    conn: psycopg.Connection,
    entidades: dict[str, _Entidad],
    almacenadas: dict[str, tuple],
    promociones: dict[str, str],
) -> int:
    """Suelta un `id_persona` de la fila que lo tiene cuando esta pasada se
    lo asigna a otra. Devuelve cuántas filas soltó.

    Sólo puede ocurrir con la deriva que describe `DerivaNifIdPersona`, y
    sin esto el upsert chocaría contra `entidad_id_persona_unico` y
    abortaría la proyección entera por un campo sin contrato público. Se
    libera **únicamente** de filas que tienen NIF: en una fila `idp:N` el
    `id_persona` es parte de la clave generada, así que ponerlo a NULL
    haría NULL la clave y la rechazaría su NOT NULL."""
    duenyo_nuevo = {
        entidad.id_persona: clave
        for clave, entidad in entidades.items()
        if entidad.id_persona is not None
    }
    a_liberar = [
        clave
        for clave, (nif, id_persona) in almacenadas.items()
        if nif is not None
        and id_persona is not None
        and clave not in promociones
        and duenyo_nuevo.get(id_persona, clave) != clave
    ]
    if not a_liberar:
        return 0
    with conn.cursor() as cur:
        cur.execute(
            sql.SQL("UPDATE {t} SET id_persona = NULL WHERE clave = ANY(%s)").format(
                t=sql.Identifier(_TABLA_ENTIDAD)
            ),
            (a_liberar,),
        )
    return len(a_liberar)


def _upsert_entidades(conn: psycopg.Connection, entidades: dict[str, _Entidad]) -> None:
    """Upsert, nunca `TRUNCATE` ni `DELETE`. Arbitra por `ON CONFLICT
    (clave)` y no por `ON CONFLICT (nif)`: `nif` no tiene índice único
    propio a propósito (`0008`, apartado (2)) y esa forma falla con *"there
    is no unique or exclusion constraint matching the ON CONFLICT
    specification"*.

    `clave`, `forma_juridica` y `es_ute` no se nombran: son generadas, y no
    hay ningún valor que quien inserta pueda escribir mal."""
    with conn.cursor() as cur:
        cur.executemany(
            sql.SQL(
                "INSERT INTO {t} "
                "  (nif, id_persona, nombre_preferido, nombre_preferido_fuente) "
                "VALUES (%(nif)s, %(id_persona)s, %(nombre)s, %(fuente)s) "
                "ON CONFLICT (clave) DO UPDATE SET "
                "  id_persona = EXCLUDED.id_persona, "
                "  nombre_preferido = EXCLUDED.nombre_preferido, "
                "  nombre_preferido_fuente = EXCLUDED.nombre_preferido_fuente, "
                # La marca de frescura se mueve también cuando los valores
                # no cambian: la pregunta que contesta es "¿de cuándo es
                # este resumen?", no "¿cuándo cambió". Ver `0008`.
                "  proyectada_en = now()"
            ).format(t=sql.Identifier(_TABLA_ENTIDAD)),
            [
                {
                    "nif": e.nif,
                    "id_persona": e.id_persona,
                    "nombre": e.nombre_preferido,
                    "fuente": FUENTE,
                }
                for e in entidades.values()
            ],
        )


def _upsert_grafias(conn: psycopg.Connection, entidades: dict[str, _Entidad]) -> None:
    with conn.cursor() as cur:
        cur.executemany(
            sql.SQL(
                "INSERT INTO {t} (entidad_clave, nombre_raw, fuente, veces) "
                "VALUES (%(clave)s, %(nombre)s, %(fuente)s, %(veces)s) "
                "ON CONFLICT (entidad_clave, nombre_raw, fuente) "
                "DO UPDATE SET veces = EXCLUDED.veces"
            ).format(t=sql.Identifier(_TABLA_ENTIDAD_NOMBRE)),
            [
                {
                    "clave": entidad.clave,
                    "nombre": nombre,
                    "fuente": FUENTE,
                    "veces": veces,
                }
                for entidad in entidades.values()
                for nombre, veces in entidad.grafias.items()
            ],
        )


def _retener_a_cero(conn: psycopg.Connection, ids: list[int]) -> None:
    """Una grafía que ya no lleva ninguna fila vigente **conserva su fila**
    y se queda con `veces = 0`. Es literalmente para lo que existe
    `entidad_nombre`, y `0008` admite el cero explícitamente en su CHECK
    (`veces >= 0`) para que esta fila sea escribible."""
    if not ids:
        return
    with conn.cursor() as cur:
        cur.execute(
            sql.SQL("UPDATE {t} SET veces = 0 WHERE id = ANY(%s)").format(
                t=sql.Identifier(_TABLA_ENTIDAD_NOMBRE)
            ),
            (ids,),
        )


def _forzar_la_restriccion_diferida(conn: psycopg.Connection) -> None:
    """`entidad_nombre_preferido_observado` es `DEFERRABLE INITIALLY
    DEFERRED` porque la dependencia entre las dos tablas es circular, y su
    precio -- dicho por la propia migración -- es que **el fallo llega en
    el `COMMIT`**, lejos de quien lo causó.

    Aquí se adelanta a propósito: si la proyección eligiera un
    `nombre_preferido` que no es una grafía observada de esa entidad -- que
    es exactamente lo que pasaría si alguien normalizara la cadena --, el
    error sale de `proyectar_entidades` y no del commit del conductor.
    Después se vuelve a diferir, **incondicionalmente y sin poder saber
    cómo estaba** (m-7 de la revisión, corregido aquí porque la versión
    anterior decía «para no cambiarle la conducta al resto de la transacción
    del llamante», que promete más de lo que hace): PostgreSQL no expone el
    estado de diferimiento de una restricción dentro de la transacción en
    curso, así que esto la deja en `DEFERRED`, que es su estado por defecto.
    Si el llamante la hubiera puesto `IMMEDIATE` a propósito, se la
    cambiaría sin decírselo. Hoy no lo hace nadie -- ningún otro módulo del
    proyecto nombra esta restricción -- y queda escrito en vez de
    afirmado al revés."""
    with conn.cursor() as cur:
        cur.execute(f"SET CONSTRAINTS {_RESTRICCION_DIFERIDA} IMMEDIATE")
        cur.execute(f"SET CONSTRAINTS {_RESTRICCION_DIFERIDA} DEFERRED")


# --- las cuotas ---------------------------------------------------------------


def cuota_de_no_atribuidos(conn: psycopg.Connection) -> Cuota:
    """Las concesiones vigentes cuyo beneficiario no trae NIF español
    extraíble, sobre todas las concesiones vigentes.

    Es el cubo de no atribuidos de `05-scope-rules.md`, y no es un defecto:
    son, casi enteramente, gasto español fuera de España -- cooperación al
    desarrollo, centros de emigrantes, organismos internacionales. Medido
    sobre `organizaciones_2025-11-20.json`: **144 de 2.739 = 5,257 %**.

    Se calcula leyendo `concesion`, no la dimensión, y a propósito: es la
    cuota de la población que llega a L1, y la dimensión agrupa. La
    transacción es del llamante; esta función no escribe nada."""
    with conn.cursor() as cur:
        cur.execute(
            sql.SQL(
                "SELECT count(*) FILTER (WHERE nif_beneficiario IS NULL), count(*) "
                "FROM {t} WHERE valid_to IS NULL"
            ).format(t=sql.Identifier(_TABLA_CONCESION))
        )
        numerador, denominador = cur.fetchone()
    return Cuota(numerador, denominador, POBLACION_CONCESIONES)


def cuota_de_dinero_no_atribuido(conn: psycopg.Connection) -> Cuota:
    """La parte del dinero vigente cuya entidad no tiene NIF.

    `05-scope-rules.md` publica la cuota **junto a los rankings de
    entidades**, y lo que un ranking ordena es dinero: la cuota de
    registros y la de dinero pueden diferir en un orden de magnitud si los
    no atribuidos son pocos y grandes, que es justo la forma que tiene esta
    población (un solo beneficiario sin NIF acumula 114 concesiones).

    Sobre `ayuda_equivalente` y nunca sobre `importe`: para instrumentos de
    GARANTÍA, `importe` sobrestima hasta 16,7x (AGENTS.md)."""
    with conn.cursor() as cur:
        cur.execute(
            sql.SQL(
                "SELECT coalesce(sum(ayuda_equivalente) FILTER "
                "         (WHERE nif_beneficiario IS NULL), 0), "
                "       coalesce(sum(ayuda_equivalente), 0) "
                "FROM {t} WHERE valid_to IS NULL"
            ).format(t=sql.Identifier(_TABLA_CONCESION))
        )
        numerador, denominador = cur.fetchone()
    return Cuota(numerador, denominador, POBLACION_DINERO)


def cuota_de_nif_sin_forma_juridica(conn: psycopg.Connection) -> Cuota:
    """Las entidades que **tienen NIF y no es de una persona jurídica**,
    sobre todas las entidades de la dimensión.

    Es la población que la decisión O1.3 del propietario manda contar y
    publicar, con la enmienda de la integración: no sólo DNI y NIE, sino el
    superconjunto correcto, que añade `K`, `L` y `M` -- los tres prefijos
    que el RGAT reserva a personas físicas y que la clase de caracteres de
    `CIF` (`[A-HJ-NP-SUVW]`, que incluye el tramo `J-N`) acepta de buena
    fe.

    Se escribe como `nif IS NOT NULL AND forma_juridica IS NULL` **contra
    la columna generada**, sin pasar por ningún predicado de Python. Ésa es
    justo la razón por la que `0008` puso el asidero en el esquema: no
    depende de qué reconozca `boe_agent.nif` -- un `K12345678` con carácter
    de verificación numérico no tiene forma de K/L/M según el RGAT y el
    predicado dice `False`, pero `K` no está entre las diecisiete letras de
    la Orden EHA/451/2008 y la columna le da NULL igual, así que entra en
    la población de todos modos.

    **No aborta.** Era un aborto en la posición original de D7 y el
    propietario lo rebajó a cifra contada (O1): BDNS publica personas
    físicas extranjeras con nombre y apellidos y sin la máscara, y esconder
    esa cifra perdería el rastro del dinero. Lo que sigue siendo absoluto
    -- nunca desenmascarar, nunca guardar lo que la fuente ocultó -- lo
    imponen las dos CHECK de máscara de `0008`."""
    with conn.cursor() as cur:
        cur.execute(
            sql.SQL(
                "SELECT count(*) FILTER "
                "         (WHERE nif IS NOT NULL AND forma_juridica IS NULL), "
                "       count(*) FROM {t}"
            ).format(t=sql.Identifier(_TABLA_ENTIDAD))
        )
        numerador, denominador = cur.fetchone()
    return Cuota(numerador, denominador, POBLACION_ENTIDADES)


def cuota_de_utes(conn: psycopg.Connection) -> Cuota:
    """Las entidades marcadas como UTE, sobre las entidades **con NIF**.

    m-6 de la revisión, y el remedio no es mío: es el que el propietario ya
    eligió para el caso gemelo. `es_ute` es `left(nif, 1) = 'U'`, y
    `entidad_nif_es_una_forma_publicada` no establece que un valor **sea**
    un CIF español, sólo que tenga su **forma**: un identificador extranjero
    con forma `U` + 7 dígitos + `[0-9A-J]` entra en `nif` y sale con
    `es_ute = true` sin ser una Unión Temporal de Empresas. Está confirmado
    (`U1234567A SOCIETE ETRANGERE SARL`) y no tiene guarda posible --
    separar «CIF español» de «cadena con forma de CIF español» exige un dato
    que este proyecto no tiene.

    Lo que sí se puede hacer es lo que O1.3 hizo con una población
    igualmente indetectable: **contarla y publicarla con su denominador**,
    en vez de dejar un booleano afirmativo sin cifra y sin población. Un
    booleano no lleva denominador, y la restricción 6 dice que toda cifra
    publicada lleva el suyo.

    El denominador son las entidades **con NIF** y no todas: sin NIF no hay
    forma jurídica que mirar, así que `es_ute` es NULL, y meter esas filas
    abajo mezclaría «se sabe que no lo es» con «no hay dato» -- justo lo que
    `0008` razona al elegir NULL en vez de `false`. Medido sobre
    `organizaciones_2025-11-20.json`: 4 UTE."""
    with conn.cursor() as cur:
        cur.execute(
            sql.SQL(
                "SELECT count(*) FILTER (WHERE es_ute), count(*) "
                "FROM {t} WHERE nif IS NOT NULL"
            ).format(t=sql.Identifier(_TABLA_ENTIDAD))
        )
        numerador, denominador = cur.fetchone()
    return Cuota(numerador, denominador, POBLACION_ENTIDADES_CON_NIF)


# --- la proyección ------------------------------------------------------------


def proyectar_entidades(conn: psycopg.Connection) -> ResultadoEntidades:
    """Recomputa la dimensión entera desde `concesion` vigente y devuelve
    el reparto con las seis cuotas (ver `ResultadoEntidades`; decían "las
    tres" hasta la revisión de rama M-8, 2026-09-13).

    **Sobre todo `concesion` vigente, no sobre una ventana**, y es una
    decisión: un mismo beneficiario recibe concesiones en fechas distintas,
    así que una versión "por día" no podría calcular `veces` -- que cuenta
    filas vigentes de toda la tabla -- sin volver a leerla entera de todos
    modos. Una proyección incremental daría recuentos que sólo son
    correctos si se han proyectado todas las ventanas, en orden, sin
    repetir ninguna; ésta no depende de qué ventanas se hayan proyectado ni
    en qué orden, que es lo único que hace comparable la cifra publicada.

    La transacción es del llamante: esta función no comitea ni deshace. Las
    dos guardas de lote corren antes de escribir nada."""
    _exigir_transaccion(conn, "proyectar_entidades")
    _tomar_el_candado(conn)

    agregado = _agregado_de_l1(conn)
    almacenadas = _entidades_almacenadas(conn)
    grafias_previas = _grafias_almacenadas(conn)
    entidades, promociones = _resolver(agregado, almacenadas)

    # Las tres cifras sobre `concesion` salen del MISMO agregado, que es una
    # sola sentencia y por tanto una sola instantánea (M-1). No se vuelven a
    # consultar.
    vigentes = sum(fila[3] for fila in agregado)
    sin_nif_registros = sum(fila[3] for fila in agregado if fila[0] is None)
    dinero_total = sum((fila[4] for fila in agregado), Decimal(0))
    dinero_sin_nif = sum(
        (fila[4] for fila in agregado if fila[0] is None), Decimal(0)
    )

    # La criba va antes que las guardas y antes de escribir: una grafía
    # apartada no puede ser `nombre_preferido`, y una entidad que se quede
    # sin ninguna tiene que abortar con la dimensión intacta.
    inretenibles = _cribar_grafias_inretenibles(conn, entidades)

    con_recuento = [g for g in grafias_previas if g[4] > 0]
    _verificar_no_vacia(
        vigentes,
        entidades,
        len(con_recuento),
        sum(g[4] for g in con_recuento),
    )

    # Las claves de lo almacenado, vistas DESPUÉS de las promociones: una
    # entidad que adquiere un NIF cambia de clave, y contarla como pérdida
    # dispararía la guarda de merma sobre una mejora.
    def _clave_efectiva(clave: str) -> str:
        return promociones.get(clave, clave)

    del_lote = {
        (entidad.clave, nombre, FUENTE): veces
        for entidad in entidades.values()
        for nombre, veces in entidad.grafias.items()
    }

    # La merma, sobre RECUENTOS y no sobre cadenas distintas (C-1 de la
    # ronda anterior). Y por entidad además de en total, porque una
    # catástrofe concentrada en una sola entidad es pequeña vista desde la
    # tabla -- ver `EntidadHundida` para por qué la de una entidad se
    # publica en vez de rechazar.
    anteriores = supervivientes = 0
    antes_por_entidad: dict[str, int] = {}
    despues_por_entidad: dict[str, int] = {}
    for _id, clave, nombre, fuente, veces in con_recuento:
        efectiva = _clave_efectiva(clave)
        sobrevive = min(veces, del_lote.get((efectiva, nombre, fuente), 0))
        anteriores += veces
        supervivientes += sobrevive
        antes_por_entidad[efectiva] = antes_por_entidad.get(efectiva, 0) + veces
        despues_por_entidad[efectiva] = despues_por_entidad.get(efectiva, 0) + sobrevive

    hundidas = sorted(
        clave
        for clave, antes in antes_por_entidad.items()
        if despues_por_entidad[clave] < UMBRAL_MERMA * antes
    )
    peor = _peor_hundimiento(antes_por_entidad, despues_por_entidad)
    _verificar_no_menguada(supervivientes, anteriores, peor if hundidas else None)
    if hundidas:
        warnings.warn(
            f"{len(hundidas)} entidad(es) pierden más del "
            f"{1 - UMBRAL_MERMA:.0%} de sus recuentos vigentes en esta "
            f"pasada; la mayor caída es {peor.poblacion}: "
            f"{peor.numerador}/{peor.denominador}. La guarda global no "
            f"rechaza porque la pérdida es pequeña vista desde la tabla "
            f"entera: {supervivientes}/{anteriores}",
            EntidadHundida,
            stacklevel=2,
        )

    a_cero = [
        id_
        for id_, clave, nombre, fuente, _veces in con_recuento
        if (_clave_efectiva(clave), nombre, fuente) not in del_lote
    ]

    # Desde aquí se escribe, y desde aquí cualquier error de la base se
    # reetiqueta dentro de la frontera del proyecto (M-6). Ver
    # `DimensionIncoherente` para qué arregla y qué no.
    with _errores_de_la_dimension():
        promovidas = _promover(conn, promociones)
        liberadas = _liberar_id_persona(conn, entidades, almacenadas, promociones)
        _upsert_entidades(conn, entidades)
        _upsert_grafias(conn, entidades)
        _retener_a_cero(conn, a_cero)
        _forzar_la_restriccion_diferida(conn)

    # `previas` para altas/actualizaciones son TODAS las filas de `entidad`
    # (una entidad que escribió el otro libro ya existe, así que verla aquí
    # no es un alta). Para retenidas, sólo las que este libro conocía: si no,
    # cada proyección de BDNS contaría como «retenida» toda entidad que sólo
    # existe en BOE (m-8 de la revisión de costuras).
    previas = {_clave_efectiva(c) for c in almacenadas}
    previas_de_este_libro = {
        _clave_efectiva(clave) for _id, clave, _n, _f, _v in grafias_previas
    }
    trios_previos = {
        (_clave_efectiva(clave), nombre, fuente)
        for _id, clave, nombre, fuente, _veces in grafias_previas
    }
    return ResultadoEntidades(
        concesiones_vigentes=vigentes,
        entidades_nuevas=len(set(entidades) - previas),
        entidades_actualizadas=len(set(entidades) & previas),
        entidades_promovidas=promovidas,
        entidades_liberadas=liberadas,
        entidades_retenidas=len(previas_de_este_libro - set(entidades)),
        entidades_hundidas=len(hundidas),
        grafias_nuevas=len(set(del_lote) - trios_previos),
        grafias_actualizadas=len(set(del_lote) & trios_previos),
        grafias_retenidas_a_cero=len(a_cero),
        grafias_inretenibles=inretenibles,
        peor_hundimiento=peor,
        cuota_recuentos_conservados=Cuota(
            supervivientes, anteriores, POBLACION_RECUENTOS
        ),
        cuota_no_atribuidos=Cuota(sin_nif_registros, vigentes, POBLACION_CONCESIONES),
        cuota_dinero_no_atribuido=Cuota(dinero_sin_nif, dinero_total, POBLACION_DINERO),
        cuota_nif_sin_forma_juridica=cuota_de_nif_sin_forma_juridica(conn),
        cuota_utes=cuota_de_utes(conn),
    )


def _tomar_el_candado(conn: psycopg.Connection) -> None:
    """Serializa las proyecciones entre sí (M-7 de la revisión de costuras).

    Medido sin él: dos proyecciones concurrentes escriben **las dos**, sin
    error y sin bloqueo -- bajo `READ COMMITTED` no hay fallo de
    serialización --, y gana la última con una lectura anterior a la
    escritura de la otra. La dimensión es recomputable, así que el daño se
    repara con otra pasada; lo que no había era forma de saber que hacía
    falta. Y `_promover` hace un `UPDATE` de la clave primaria mientras
    `_liberar_id_persona` hace otro sobre `id_persona`: dos pasadas que
    promuevan en distinto orden podían además interbloquearse.

    Es un candado **de transacción** y se toma lo primero de todo, antes de
    leer nada: así no hay orden de adquisición que pueda cruzarse, y se
    suelta solo en el `COMMIT` o el `ROLLBACK` del llamante -- incluido el
    camino en el que la proyección lanza.

    De propina cierra m-1: a partir de aquí hay transacción abierta con
    seguridad, así que el `with conn.transaction()` de la criba es un
    SAVEPOINT y no un `BEGIN ... COMMIT` -- que es lo que sería sobre una
    conexión IDLE, y era una promesa que dependía de un orden de llamadas
    que no estaba escrito en ninguna parte."""
    with conn.cursor() as cur:
        cur.execute("SELECT pg_advisory_xact_lock(%s)", (CLAVE_DE_CANDADO,))


@contextmanager
def _errores_de_la_dimension():
    """Reetiqueta cualquier error de la base del tramo de escritura como
    `DimensionIncoherente`. Ver esa clase para qué arregla y qué no."""
    try:
        yield
    except psycopg.Error as exc:
        restriccion = getattr(exc.diag, "constraint_name", None) or "(sin nombre)"
        raise DimensionIncoherente(
            f"la dimensión rechazó una fila que esta proyección intentó "
            f"escribir: {restriccion}. La transacción del llamante queda "
            f"rota y hay que deshacerla; el diagnóstico es el nombre de la "
            f"restricción, y el original viaja como causa"
        ) from exc


def _peor_hundimiento(
    antes: dict[str, int], despues: dict[str, int]
) -> Cuota:
    """La entidad que peor lo lleva, con su denominador y su nombre.

    Se publica **siempre**, no sólo cuando hay hundimiento: en una pasada
    sana es la entidad con la menor proporción conservada, y saber cuál es
    la que más se mueve es exactamente lo que hace falta para leer la cifra
    global. El empate se rompe por clave, para que dos ejecuciones sobre los
    mismos datos publiquen la misma."""
    if not antes:
        return Cuota(0, 0, "ninguna entidad tenía recuentos antes de esta pasada")
    clave = min(antes, key=lambda c: (despues[c] / antes[c], c))
    return Cuota(
        despues[clave], antes[clave], f"recuentos vigentes de la entidad {clave}"
    )


def _informar(resultado: ResultadoEntidades) -> None:
    """El reparto y sus cuotas -- las **seis** que imprime el bucle de
    abajo --, cada una con su denominador y el nombre de su población.
    (Decía "las tres cuotas" hasta la revisión de rama M-8, 2026-09-13.)

    Se imprimen `numerador/denominador` y **después** el porcentaje, en ese
    orden y nunca el porcentaje solo: `_constraints.md` 6 lo exige, y el
    motivo tiene nombre propio en este proyecto -- "84,2 %" le costó a una
    sesión anterior una decisión equivocada porque nadie podía ver que el
    denominador era el día entero y no las organizaciones."""
    print(
        f"{resultado.concesiones_vigentes} concesiones vigentes; "
        f"entidades: {resultado.entidades_nuevas} nuevas, "
        f"{resultado.entidades_actualizadas} actualizadas, "
        f"{resultado.entidades_promovidas} promovidas, "
        f"{resultado.entidades_liberadas} liberadas, "
        f"{resultado.entidades_retenidas} retenidas, "
        f"{resultado.entidades_hundidas} hundidas; "
        f"grafías: {resultado.grafias_nuevas} nuevas, "
        f"{resultado.grafias_actualizadas} actualizadas, "
        f"{resultado.grafias_retenidas_a_cero} retenidas a cero, "
        f"{resultado.grafias_inretenibles} inretenibles"
    )
    for etiqueta, cuota in (
        ("recuentos conservados", resultado.cuota_recuentos_conservados),
        ("peor hundimiento", resultado.peor_hundimiento),
        ("no atribuidos", resultado.cuota_no_atribuidos),
        ("dinero no atribuido", resultado.cuota_dinero_no_atribuido),
        ("NIF sin forma jurídica", resultado.cuota_nif_sin_forma_juridica),
        ("UTEs", resultado.cuota_utes),
    ):
        porcentaje = (
            "sin denominador" if cuota.porcentaje is None else f"{cuota.porcentaje:.3f}%"
        )
        print(
            f"  {etiqueta}: {cuota.numerador}/{cuota.denominador} = "
            f"{porcentaje}  [{cuota.poblacion}]"
        )


def _main() -> None:
    """Punto de entrada: aplica las migraciones pendientes y recomputa la
    dimensión entera contra la base configurada en `BOE_AGENT_DSN`. Un
    script, no un CLI: sin argparse y sin opciones, igual que
    `taxonomias._main`.

        python -m boe_agent.db.entidades

    No toma rango de fechas, y eso es la API haciéndose visible: la
    proyección es de toda la tabla vigente, no de una ventana.

    **Son dos transacciones, no una** (revisión de costuras, m-6): la
    versión anterior de este docstring decía "confirma aquí, una sola vez",
    y `migraciones.aplicar` comitea por dentro. El orden es el correcto y no
    hay nada a medias -- una migración confirmada antes de una proyección
    fallida deja el esquema puesto y la dimensión intacta, que es lo
    deseable --, pero la frase describía una atomicidad que no existe. Lo
    que sí es cierto y es lo que importa: **la transacción de la proyección
    es del llamante**, y en este camino el llamante es este script."""
    conn = conectar()
    try:
        aplicar(conn, DIRECTORIO_POR_DEFECTO)
        resultado = proyectar_entidades(conn)
        conn.commit()
        _informar(resultado)
    finally:
        conn.close()


if __name__ == "__main__":
    _main()
