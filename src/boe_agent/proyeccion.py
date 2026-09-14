"""El conductor: proyecta L0 sobre L1, y demuestra el criterio de
aceptación de la unidad -- *"los registros en cuarentena se reprocesan
desde L0 sin ninguna llamada de red"*.

Ninguna función de este módulo recibe un `Cliente`, y el fichero **no
importa `httpx` ni `boe_agent.http`**. No es una promesa de docstring:
`tests/test_proyeccion.py::TestSinRedEstructural` lee las propias
importaciones del módulo con `ast.parse` sobre su fuente, así que un
futuro `import httpx` rompe la tanda en vez de pasar desapercibido. La
propiedad real que esto sostiene -- igual que ya lo dicen `db/l1.py` y
`parseo/concesiones.py` de sí mismos -- es estructural y no transitiva:
importar este módulo carga `boe_agent.db.l1` y
`boe_agent.parseo.concesiones`, que a su vez arrastran `httpx` y
`boe_agent.http` de forma transitiva (vía `es_persona_fisica` de
`fuentes.bdns`); eso es una fuga ya conocida y fuera de alcance de esta
tarea. Lo que sí es cierto, y es lo que importa, es que ninguna función de
aquí tiene un `Cliente` en su ámbito, así que no hay nada a lo que llamar.

## Qué hace `proyectar_ventana`

1. Lee la ventana de L0 (`l0.leer_ventana`).
2. Si L0 no sostiene nada: si L1 tampoco sostiene nada de esa ventana, el
   resultado es a cero y no hay error. Si L1 **sí** sostiene algo, se deja
   que `l1.guardar_concesiones` lance `LoteVacio` -- no se adelanta aquí
   ni se traga.
3. Lee los `instrumentos` vigentes de la base y construye el índice con
   `parseo.concesiones.indice_de_instrumentos`. Si no hay ni una fila
   vigente, ese constructor lanza `TaxonomiaInstrumentosVacia` y aquí no
   se parsea ni se cuarentena nada: ver "El silencio que no se compone",
   más abajo.
4. Parsea cada registro. Una `Concesion` va al lote. Un
   `RegistroEnCuarentena` se manda a `l1.poner_en_cuarentena` con las
   coordenadas L0 del registro, en el momento en que se descubre -- antes
   de llamar a `guardar_concesiones` --, porque si el paso 5 falla después
   de escribir cuarentenas, esas cuarentenas tienen que deshacerse con
   ellas: de ahí que todo viva en una única transacción por ventana.
   `PersonaFisicaEnL1` **no se captura**: sube en crudo y aborta la
   ventana. Mismo criterio que `barrido._BUGS_QUE_NO_SE_ANOTAN`, y por el
   mismo motivo -- es un bug nuestro, no una anomalía de la fuente, y
   anotarlo como si fuera un resultado lo convertiría en una ventana
   "procesada".
5. Llama a `l1.guardar_concesiones` con el lote de `Concesion` que
   sobrevivió al parseo. El callback `cuarentenar` que exige esa firma
   escribe, para cada `Rechazo`, la fila de cuarentena correspondiente con
   las coordenadas L0 de esa concesión (`l0_por_id`, construido durante el
   parseo).
5b. Cierra las filas de cuarentena pendientes de la ventana cuyo registro
   **esta pasada** ha dejado escrito, en la misma transacción -- ver
   `_cerrar_las_cuarentenas_que_esta_pasada_ha_escrito`.
5c. Mide la **tasa de cuarentena** de la ventana con el numerador ya
   completo (pasos 4 y 5) y el denominador de lo que L0 sostenía, y
   rechaza la ventana entera si supera `UMBRAL_CUARENTENA` --
   `CuarentenaExcesiva`, todavía dentro de la transacción, así que no
   queda escrita ni una de las filas que acaba de contar.
6. Devuelve el reparto de estados de `guardar_concesiones` más
   `cuarentenados` -- la suma de lo que se cuarentenó en el paso 4 y en el
   paso 5 -- y `reabiertas`, cuántas de esas cuarentenas cayeron sobre una
   fila que ya estaba resuelta (`l1.CUARENTENA_REABIERTA`).

Y, atravesando los pasos 4 y 5, **los ids que el parser apartó se le
nombran al almacén** (`ids_cuarentenados`). Sin eso, `guardar_concesiones`
no puede saber que existen -- un `RegistroEnCuarentena` no produce
`Concesion` -- y su paso de lápidas los da por ausentes de la fuente: la
revisión de rama completa lo midió enterrando 289 de las 291 concesiones
vigentes de un día con una palabra cambiada en una descripción de la
taxonomía `instrumentos`, y devolviéndolas como `nuevas` a la pasada
siguiente. Ver `l1.guardar_concesiones` y `l1.VentanaMenguada`.

**Todo en una transacción por ventana.** Una ventana a medias no puede
quedar confirmada: `conn.commit()` una vez, al final; `conn.rollback()` si
algo sube -- incluidas `PersonaFisicaEnL1` y `l1.FilaIncoherente`, que se
relanzan tal cual después de deshacer lo escrito.

## Las excepciones que NO se anotan

`_BUGS_QUE_NO_SE_ANOTAN` son dos -- igual que en "Añadidos del
coordinador" del brief de la tarea de la unidad 4:

- `parseo.concesiones.PersonaFisicaEnL1` -- la restricción del propietario.
- `l1.FilaIncoherente` -- describe siempre un bug de nuestro código, nunca
  una anomalía de la fuente.

Y desde la unidad 6 hay una tercera, en una tupla aparte porque **no es un
bug sino un error de operación**: `TaxonomiaInstrumentosVacia`. Desde la
ronda D de arreglos hay una cuarta, en una tercera tupla y por un tercer
motivo -- **no describe una ventana, describe el final de la corrida**:
`CuotaDeCuarentenaDeRangoExcedida`. Las cuatro juntas son `_NO_SE_ANOTA`.

Las cuatro abortan la ventana **y la corrida entera**: `proyectar` (el
barrido multi-ventana) las deja subir sin capturarlas, igual que
`barrido.barrer` no captura las suyas. Cualquier otro `ErrorIngesta` sí se
anota como un fallo de esa ventana concreta, y el barrido sigue con la
siguiente -- `CuarentenaExcesiva` entre ellos.

## El silencio que no se compone (unidad 6, C-42)

Las dos guardas que esta unidad añadió existen por un hueco que **ninguna
de las que ya había podía ver**, y que sólo aparece sobre una tabla
virgen, que es exactamente donde vive un backfill:

1. `_leer_instrumentos_vigentes` devolvía `[]` sobre una taxonomía sin
   cargar, `indice_de_instrumentos([])` devolvía `{}`, y con el índice
   vacío **todo** registro salía `INVARIANTE_INSTRUMENTO`.
2. El lote llegaba vacío a `l1.guardar_concesiones`, pero `LoteVacio` sólo
   salta si L1 **sostiene** versiones vigentes de esa ventana: sobre
   `concesion` vacía, no salta.
3. Sin lápidas que poner, `VentanaMenguada` ni se evalúa.
4. `entidades._verificar_no_vacia` sobre una `concesion` vacía devuelve
   sin lanzar, y está documentado como deliberado.

Cuatro guardas individualmente correctas componiendo un silencio: 365
ventanas "procesadas", 0 fallos, `concesion` vacía, ~1,2 M filas de
cuarentena y tres procesos saliendo con código 0.
`TaxonomiaInstrumentosVacia` nombra la causa y `CuarentenaExcesiva` cubre
el caso general -- cualquier otro motivo por el que una ventana se vaya
entera a cuarentena --, y la segunda no hace redundante a la primera: sin
ella, un backfill con la taxonomía sin cargar produciría 365 fallos
idénticos cuyo motivo no aparece en ningún resumen.

## La cuota de cuarentena de RANGO (ronda C de arreglos)

Y quedaba un tercer silencio, que era el que las dos guardas de arriba
decían de sí mismas que no cubrían: **juzgan cada ventana por separado**.
Medido con la tasa que `UMBRAL_CUARENTENA` confirma a propósito
(4.573 de 4.596): 365 ventanas "procesadas", 0 fallos, **1.669.145 filas
en cuarentena, 8.395 escritas** y `_main` saliendo con 0. Ninguna ventana
hizo nada prohibido; el rango entero sí.

`UMBRAL_CUARENTENA_RANGO` lo cierra: la cuota de lo que el rango ha
llegado a leer que puede quedarse en cuarentena, evaluada **después de
cada ventana** (o sea, sobre cada prefijo), con **dos** suelos -- uno de
denominador (`MINIMO_PARA_JUZGAR_CUOTA_DE_RANGO`) y uno de número de
ventanas (`MINIMO_DE_VENTANAS_PARA_JUZGAR_EL_RANGO`, porque un rango de
una ventana es una ventana y ya tiene juez) -- y su propia población
(`POBLACION_CUARENTENA_RANGO`, que **no** es la de la ventana: las
ventanas que fallaron no aportan denominador). Cuando salta, la corrida
se para, dice qué se proyectó y qué no se intentó, y `_main` sale con
código distinto de cero -- ver `CuotaDeCuarentenaDeRangoExcedida` para lo
que esta guarda **no** puede hacer, que es deshacer lo ya confirmado.

**Qué cierra y qué no, que no es lo mismo** (medido en la revisión de la
ronda C y comprobado en la D): acota el daño **por invocación**. Las
mismas 365 ventanas al 99,4996 %, corridas **de una en una** -- `python -m
boe_agent.proyeccion D D`, 365 veces --, siguen dando 0 paradas, 0 salidas
distintas de cero y los mismos 1.669.145 / 8.395, porque ninguna llega a
dos ventanas; y por el camino de rangos, 182 reanudaciones ciegas por
`sin_intentar[0]` restituyen ese mismo daño con 182 salidas distintas de
cero. El silencio de una sola corrida está cerrado; el del año no.

## `reprocesar_cuarentena`

Reprocesa, ventana por ventana, las filas de `cuarentena` con
`resuelta_en IS NULL`. Para cada ventana con pendientes, vuelve a
proyectarla entera (`proyectar_ventana`) -- **no** una a una: pasarle a
`l1.guardar_concesiones` un lote con sólo los registros recién arreglados
haría que su paso de lápidas enterrase todo lo demás que ya estaba vigente
en esa ventana, por no venir en ese lote parcial (ver el docstring de
`guardar_concesiones`: "todo `id` vigente cuya `fecha_concesion` es la
ventana y que no viene en `concesiones` se cierra"). Reproyectar la
ventana entera es idempotente para lo que ya estaba bien -- sale
`sin_cambios` -- y admite lo que ahora sí parsea, sin arriesgar nada de lo
demás.

Cada fila pendiente se marca resuelta si y sólo si **esta pasada la ha
escrito de verdad** en `concesion` -- por sus coordenadas L0 (página,
posición), no por si su `id` está vigente. La marca la pone la propia
reproyección, dentro de su transacción
(`_cerrar_las_cuarentenas_que_esta_pasada_ha_escrito`), y no este bucle
después: así la resolución y la escritura que la justifica entran o no
entran juntas, y `proyectar_ventana` -- que es lo que corre un barrido
diario -- deja de escribir cuarentena sin cerrarla nunca (revisión de
rama completa, Minor 7 y Minor 9). Aquí lo que queda es **clasificar**
cada pendiente para el reparto.

Revisión, C-1: mirar la vigencia del `id` es un proxy que miente en un
caso real: `guardar_concesiones` deja todo `Rechazo` del almacén fuera
del paso de lápidas, así que un `id` que ya tenía versión vigente sigue
vigente con esa versión ANTERIOR aunque la corrección que motivó el
reproceso se haya rechazado otra vez. Marcar esa fila "resuelta" cerraría
el único registro de que ese día sigue incompleto, y la corrección se
perdería sin que nada lo dijera -- ver el docstring de
`reprocesar_cuarentena` para el reparto completo (`admitidas`,
`siguen_en_cuarentena`, `sin_id_origen`, `sin_observacion_vigente`).

`poner_en_cuarentena` (dentro de `proyectar_ventana`) ya se encarga, sin
ayuda de este módulo, de la otra mitad del contrato -- "si sigue en
cuarentena y el `parser_version` es distinto, añade una fila nueva": es
exactamente lo que hace de todos modos al reparsear cada registro con el
parser actual, porque el grano de `cuarentena` incluye `parser_version` y
el `ON CONFLICT` de esa función ya decide si es un replay, una fila nueva
o una fila resuelta que hay que reabrir (ver `l1.poner_en_cuarentena`).

**Sin red**: `reprocesar_cuarentena` no hace nada que `proyectar_ventana`
no haga ya, y esa función no importa un cliente HTTP -- ver la cabecera de
este módulo.
"""

import sys
from collections.abc import Callable
from datetime import date, datetime, timedelta
from typing import NamedTuple

import psycopg
from psycopg import sql

from boe_agent.db import l0, l1
from boe_agent.db.conexion import conectar
from boe_agent.db.l0 import RegistroL0
from boe_agent.db.migraciones import DIRECTORIO_POR_DEFECTO, aplicar
from boe_agent.errores import ErrorIngesta
from boe_agent.fuentes.bdns import ENDPOINT_CONCESIONES
from boe_agent.parseo.concesiones import (
    PARSER_VERSION,
    Concesion,
    PersonaFisicaEnL1,
    RegistroEnCuarentena,
    TaxonomiaInstrumentosVacia,
    indice_de_instrumentos,
    parsear,
)

#: Fracción de lo que una ventana **trajo** que puede acabar en cuarentena
#: sin que la ventana se rechace. Por encima de esto, `CuarentenaExcesiva`:
#: no se escribe nada y la ventana cuenta como fallo.
#:
#: **El número está derivado de lo que este repositorio ha medido, no
#: elegido redondo.** Las tres únicas tasas de cuarentena que existen
#: medidas, todas sobre la misma población -- las 291 organizaciones del
#: día de la fixture, la única que ha llegado nunca a L1 --:
#:
#:   * taxonomía completa: **0 de 291 (0 %)** -- el día sano (`leidos=291,
#:     nuevas=291, cuarentenados=0`; ver
#:     `docs/superpowers/specs/ingestion/08-measurements.md`
#:     §"Projection L0 -> L1", que es donde vive esa medición versionada);
#:   * taxonomía a la que le falta `GARANTÍA`, la familia más pequeña del
#:     día: **2 de 291 (0,69 %)**;
#:   * taxonomía a la que le falta el instrumento dominante: **289 de 291
#:     (99,312 %)** -- y ésta es la parte que fija el umbral, porque **no
#:     es una anomalía que este repositorio quiera rechazar**: es su
#:     criterio de aceptación de la unidad 4 (*"los registros en cuarentena
#:     se reprocesan desde L0 sin ninguna llamada de red"*), demostrado por
#:     una veintena de tests y un `.feature`. Ese día se confirma a
#:     propósito: las 289 filas de cuarentena con sus coordenadas L0 son el
#:     camino de vuelta, e `ids_cuarentenados` impide que las lápidas se
#:     lleven lo que ya estaba vigente.
#:
#: Así que 99,312 % es un **techo medido y sostenido**, y el umbral tiene
#: que quedar justo por encima: 0,995 deja pasar 289/291 y rechaza 290/291
#: (99,656 %). Lo que esto NO cubre, dicho en voz alta: una ventana puede
#: perder hasta el 99,4 % de lo que trajo y seguir confirmándose. Bajar el
#: umbral exige antes mover el escenario de aceptación de la unidad 4 al
#: hueco de `GARANTÍA` (2/291 = 0,69 %), y esa es una decisión del
#: propietario, no de esta guarda.
#:
#: **Ese «99,4 %» es el techo de una ventana de 291 filas, y se escribió
#: cuando 291 era la única población que existía** (unidad 4). La frase se
#: conserva porque su población es cierta; lo que le faltaba es el
#: denominador a la escala a la que esta guarda va a correr. Porque el
#: techo no es una constante: es `⌊0,995·n⌋ / n`, que **crece con n**
#: hacia el 99,5 %. Medido sobre los dos mega-días que la unidad 6
#: recorrió enteros (`db/l0.py:979`, `db/l1.py:185`):
#:
#:     ventana                leídos   pasa hasta          en %   rechaza
#:     fixture 2026-09-03        291          289    99,3127 %       290
#:     mega-día 2025-12-01     4.291        4.269    99,4873 %     4.270
#:     mega-día 2025-11-03     4.596        4.573    99,4996 %     4.574
#:
#: Y ésta es la cifra que no estaba escrita en ninguna parte del código:
#: sobre 2025-11-03 --el mayor día del año **por registros de la fuente**
#: (2.199.126, `AGENTS.md`), que no es el mayor por organizaciones de L0:
#: ahí 2025-06-30 trae 5.186--, **4.573 concesiones pueden irse a
#: cuarentena y la ventana se confirma igual**, escribiendo 23 filas, con
#: la corrida saliendo con código 0. No son 289: son **quince veces más**.
#: El porcentaje casi no se mueve (99,3127 % -> 99,4996 %) y la magnitud
#: se multiplica por quince, que es exactamente por qué un techo publicado
#: en porcentaje sin su denominador no dice lo que el lector cree que
#: dice. (`PROGRESS.md` §13 ya lo tenía medido; el sitio donde se toma la
#: decisión, que es este comentario, no.)
#:
#: **El valor del umbral no cambia por esto y no se cambia aquí.** Sigue
#: siendo el que deja pasar el 289/291 que la unidad 4 confirma a
#: propósito, y bajarlo sigue exigiendo mover antes ese escenario de
#: aceptación al hueco de `GARANTÍA`: decisión del propietario. Lo que
#: cambia es que el precio está escrito a la escala a la que se va a
#: pagar. Lo que esta guarda **no** es, y también hace falta decirlo: una
#: cuota de cuarentena de RANGO. Juzga cada ventana por separado, así que
#: 365 días al 99 % pasan uno a uno. *(Ese hueco está cerrado desde la
#: ronda C de arreglos por `UMBRAL_CUARENTENA_RANGO`, que es otra guarda,
#: con otra población y otro denominador; esta frase se queda porque sigue
#: describiendo lo que **esta** constante hace y lo que no.)*
#:
#: **Y la guarda tiene población a esa escala desde la ronda A de
#: arreglos** (`TestElUmbralDeCuarentenaEstaDerivado`, los casos de 4.291
#: y 4.596). Hasta entonces toda la población de `leidos` en sus tests era
#: `{0, 1, 291}` -- la cara 4 del defecto de la casa: una rama a la que no
#: llega población lo pasa todo sin existir. Medido: `UMBRAL_CUARENTENA =
#: 0.9954`, que a 291 se comporta **exactamente igual** (pasa 289, rechaza
#: 290, y el mensaje sigue diciendo 99,5 %), pasaba la tanda entera
#: mientras a 4.596 dejaba perder una fila más.
#:
#: **Sin suelo, y derivado también.** `l1.MINIMO_PARA_JUZGAR_MERMA` existe
#: porque con su umbral UNA sola lápida -- el caso ordinario -- hundía toda
#: ventana pequeña. Aquí no hace falta: con 0,995, una sola cuarentena sólo
#: supera el umbral si la ventana trajo **un** registro, y una ventana que
#: trajo uno y lo cuarentenó es exactamente el caso que esta guarda existe
#: para cazar (cero escrito con la fuente publicando), no un falso
#: positivo. Una ventana de 200 registros necesita cuarentenar los 200.
UMBRAL_CUARENTENA = 0.995

#: El nombre de la población de `UMBRAL_CUARENTENA`, literal y en el
#: mensaje (restricción 5 de la unidad 6: toda cifra publicada lleva su
#: denominador y el nombre de su población). No son "los registros del
#: día": las personas físicas se filtran en el borde de ingesta y no
#: llegan a L0, así que el denominador es lo que L0 sostiene.
POBLACION_CUARENTENA = "registros de organización que L0 sostiene para la ventana"

#: **La cuota de cuarentena de RANGO**: la fracción de lo que el rango ha
#: llegado a leer que puede quedarse en cuarentena antes de que la corrida
#: se pare. Es lo que `UMBRAL_CUARENTENA` dice de sí mismo que NO es --
#: *"juzga cada ventana por separado, así que 365 días al 99 % pasan uno a
#: uno"* --, medido: 365 ventanas a 4.573/4.596 (la tasa que la guarda de
#: ventana confirma) dan **365 ventanas "procesadas", 0 fallos, 1.669.145
#: filas en cuarentena, 8.395 escritas y salida 0**.
#:
#: **El valor está derivado de población medida, y ésta es la población**
#: -- las cinco ventanas que este repositorio ha proyectado de verdad con
#: la taxonomía completa. La tabla con su procedencia, su cobertura L0 y
#: su fecha de medición está versionada en
#: `docs/superpowers/specs/ingestion/08-measurements.md`
#: §"Projection L0 -> L1":
#:
#:     ventana       leídos  cuarentenados     tasa
#:     2026-09-03       291              0   0,0000 %   (fixture, unidad 4)
#:     2025-01-01     1.585              0   0,0000 %
#:     2025-06-30     5.186              0   0,0000 %
#:     2025-11-03     4.596            150   3,2637 %   (las 150 de D6-9)
#:     2025-12-01     4.291              0   0,0000 %
#:     -----------------------------------------------
#:     agregado      15.949            150   0,9405 %
#:
#: La derivación, en tres pasos y con su dependencia abierta:
#:
#: 1. **Cota inferior, forzada por la medición**: 3,2637 % (150/4.596,
#:    2025-11-03). Mientras **D6-9** esté sin decidir, esas 150 filas son
#:    producción, no una anomalía que rechazar, así que un rango que se
#:    comporte como el peor día real medido tiene que pasar. Y como esta
#:    cuota se evalúa por prefijos (ver `proyectar`), el peor prefijo
#:    posible es ese día solo: la cota es la del día, no la del agregado.
#: 2. **Margen, derivado también**: un día no es una cifra cerrada en este
#:    proyecto. La cota superior a 3σ de esa misma proporción binomial
#:    (`p ± 3·√(p(1−p)/n)` con `p = 150/4.596`) es **4,0500 %**.
#: 3. **Cota superior**: la guarda tiene que rechazar el año al 99,4996 %
#:    que la de ventana deja pasar, así que cualquier valor por debajo de
#:    0,994 lo caza. Entre 4,05 % y 99,4 % se toma el más ajustado que
#:    deja el suelo en un entero redondo: **0,05**, con
#:    `MINIMO_PARA_JUZGAR_CUOTA_DE_RANGO = 1/0,05 = 20`.
#:
#: **La dependencia, dicha donde se decide: D6-9 mueve este número.** Si
#: el propietario decide que esas 150 filas (NIF válido, ninguna con forma
#: de persona física, 195.964,71 € de 115.056.660,20 €) son normales,
#: 0,05 se queda: el peor día medido gasta el 65 % de la cuota. Si decide
#: que son un defecto nuestro -- la `CHECK (beneficiario_raw NOT LIKE
#: '%*%')` de `0007` rechazando lo que la fuente trunca --, entonces el
#: umbral tiene que bajar **por debajo de 3,2637 %** para que un rango que
#: sólo contenga ese día se pare, y el suelo sube con él (`1/U`). No se
#: decide aquí: se deja escrito qué cambia.
#:
#: **El precio, en filas y no sólo en porcentaje** (restricción 5), **con
#: su sesgo aplicado y no sólo sabido**: sobre un rango de **dos ventanas
#: o más** cuyo acumulado sea 4.596 --el tamaño de 2025-11-03, el día de
#: mayor tasa medida--, 0,05 deja perder **229 filas** (`⌊0,05·4.596⌋`)
#: antes de parar.
#:
#: Lo que esa frase NO dice, y hay que decirlo aquí porque el suelo sale
#: del mismo commit: **ese mismo día corrido como su propio rango no llega
#: nunca a esta cuota** (`MINIMO_DE_VENTANAS_PARA_JUZGAR_EL_RANGO = 2`), y
#: entonces el precio no es 229 sino el de la guarda de ventana: **4.573
#: de 4.596**. La cifra publicada en la ronda C decía «sobre el mayor día
#: real, 0,05 deja perder 229 filas de 4.596» y describía una corrida que
#: este código no puede hacer -- la misma forma de C-47, una aritmética
#: correcta cuyo sesgo conocido nunca se aplicó. Lo mide
#: `test_las_229_filas_no_son_el_precio_de_un_dia_corrido_solo`.
#:
#: *(«El mayor día real» era ambiguo justo donde se usa un denominador: a
#: escala de registros de la fuente el mayor día de 2025 es 2025-11-03
#: --2.199.126, `AGENTS.md`--, pero a escala de organizaciones de L0, que
#: es la población de esta guarda, la tabla de aquí arriba tiene a
#: 2025-06-30 con 5.186 por encima de sus 4.596. Lo que 2025-11-03 es sin
#: ambigüedad es **el día de mayor tasa medida**, que es lo que fija la
#: cota.)*
UMBRAL_CUARENTENA_RANGO = 0.05

#: Cuánto denominador tiene que haber acumulado el rango para que
#: `UMBRAL_CUARENTENA_RANGO` signifique algo. Por debajo no se juzga.
#:
#: **Derivado, como `l1.MINIMO_PARA_JUZGAR_MERMA` y por el mismo motivo**,
#: que es el que aquí sí aplica y en la guarda de ventana no: con la cuota
#: en 5 %, **una sola cuarentena** -- el caso ordinario, y medido: las 150
#: de D6-9 existen en producción -- supera la cuota mientras el rango
#: lleve menos de `1 / 0,05 = 20` registros leídos. Sin suelo, la primera
#: ventana con `leidos = 1, cuarentenados = 1` pararía la corrida en el
#: día 1, y la guarda sería de las que hay que desactivar para trabajar.
#: `UMBRAL_CUARENTENA` no necesita suelo porque a 0,995 esa misma
#: cuarentena suelta sólo supera el umbral si la ventana trajo un único
#: registro.
#:
#: El hueco que deja, dicho en voz alta: un rango que se para en su
#: primera ventana de menos de 20 registros no lo dice esta cuota. Lo dice
#: `UMBRAL_CUARENTENA`, que juzga esa ventana entera y a 1/1 lanza.
#:
#: **Y a 1/1 sólo.** Entre los dos suelos queda un hueco que ninguna de
#: las dos guardas ve: tres ventanas de 6 registros con 2 en cuarentena
#: cada una son **6 de 18 = 33,33 %** perdido, y ni el rango llega a este
#: suelo (18 < 20) ni ninguna ventana se acerca al 99,5 %. No es
#: alcanzable con la población real medida --el día más pequeño que este
#: repositorio ha proyectado trae 291 organizaciones--, así que el hueco
#: se declara en vez de cerrarse; lo fija
#: `test_el_hueco_entre_los_dos_suelos_esta_medido_y_no_supuesto`, para
#: que mover cualquiera de los dos suelos diga qué deja de ser cierto.
MINIMO_PARA_JUZGAR_CUOTA_DE_RANGO = 20

#: El **segundo** suelo, y el que no estaba en el encargo de este arreglo:
#: cuántas ventanas tiene que haber confirmado el rango para que esta
#: cuota diga algo que `UMBRAL_CUARENTENA` no diga ya.
#:
#: **Lo midió la tanda, no lo eligió el autor.** Con la cuota evaluándose
#: desde la primera ventana, el escenario de aceptación de la unidad 4
#: --289 de 291 a cuarentena, un día que este repositorio confirma A
#: PROPÓSITO porque esas filas con sus coordenadas L0 son el camino de
#: vuelta-- se paraba al correrlo como rango de un día, que es como lo
#: corre `tests/features/unidades/unidad-6-el-volumen-de-l1-se-mide-con-denominador.feature`.
#: Y ahí las dos guardas juzgan **el mismo número**: con una sola ventana
#: confirmada, `leidos` y `cuarentenados` del rango SON los de la ventana.
#: Dos umbrales distintos sobre la misma medición es una contradicción, y
#: encima sobre un valor que tiene decisión del propietario detrás (ver
#: `UMBRAL_CUARENTENA`: bajarlo exige mover antes ese escenario). Una
#: guarda que obliga a desactivarla para hacer el trabajo ordinario es la
#: forma exacta de guarda que este proyecto no quiere.
#:
#: Así que **2**: la cuota de rango sólo habla donde la de ventana calla,
#: que es sobre la COMPOSICIÓN de ventanas. Un rango de una ventana no es
#: un rango, es una ventana, y ya tiene juez.
#:
#: El precio, medido: el año al 99,4996 % ya no para en la ventana 1 sino
#: en la 2 -- 9.192 leídos, 46 filas escritas y 9.146 en cuarentena en vez
#: de 1.677.540 / 8.395 / 1.669.145. Sigue siendo 182 veces menos daño que
#: no tener la cuota **por invocación**, y ese calificativo es la mitad de
#: la cifra: `1.669.145 / 9.146 = 182,50` es lo que ahorra **una** llamada,
#: y reanudar a ciegas por `sin_intentar[0]` **restituye el daño entero en
#: 183 invocaciones, 182 de ellas con parada** (medido en la ronda D; la
#: 183ª es el día suelto que queda, que ningún rango juzga, y sale con 0).
#: Ahí el operador sí ve 182 salidas distintas de cero --no es el silencio
#: de antes--, pero la cuota acota el daño por invocación, no por trabajo.
#:
#: El hueco que deja, dicho en voz alta: **365 corridas de un día se
#: escapan enteras**, porque ninguna llega a dos ventanas. Esta cuota no
#: ve a través de invocaciones, igual que `UMBRAL_CUARENTENA` no ve a
#: través de ventanas. Y medido, con las mismas cifras que el silencio que
#: esta constante dice haber cerrado: 365 invocaciones de un día a
#: 4.573/4.596 dan **0 paradas, 0 salidas distintas de cero, 1.669.145 en
#: cuarentena y 8.395 escritas**. El escenario original, entero.
MINIMO_DE_VENTANAS_PARA_JUZGAR_EL_RANGO = 2

#: El nombre de la población de `UMBRAL_CUARENTENA_RANGO`, literal y en el
#: mensaje (restricción 5). **No es la misma población que
#: `POBLACION_CUARENTENA` y por eso no comparte constante**: el
#: denominador de rango suma sólo las ventanas que se llegaron a
#: proyectar. Una ventana que falló no escribió nada y no aporta `leidos`,
#: así que una cuota "del rango" sería una cifra sobre un denominador que
#: nadie ha leído -- la cara 5 del defecto de la casa, el cero-por-roto
#: leído como limpio.
#:
#: **Lleva dentro cuántas ventanas son** (`{ventanas}`, que se rellena con
#: `len(proyectadas)`) desde la ronda D, y no es cosmética: un nombre de
#: población sin cifra sólo se puede comprobar contra sí mismo. Medido en
#: la ronda C: sustituido por *"registros de organización proyectados de
#: TODO el rango pedido"* -- que es exactamente la lectura falsa que esta
#: constante existe para impedir --, la suite entera seguía verde, porque
#: las tres afirmaciones que lo miraban comparaban la constante consigo
#: misma. Con la cifra dentro, el texto se puede contrastar con la
#: aritmética que la guarda ejecuta: son 2 de las 10 ventanas pedidas, y lo
#: dice.
POBLACION_CUARENTENA_RANGO = (
    "registros de organización que L0 sostuvo para las {ventanas} "
    "ventana(s) del rango que se llegaron a proyectar"
)

#: El nombre de la tabla de la taxonomía que este conductor lee. Se
#: compone con `sql.Identifier`, igual que en `l0.py`/`l1.py`/
#: `taxonomias.py`, aunque hoy sea una constante: es el mismo hábito de
#: esta base de código, no una necesidad de este valor en concreto.
_TABLA_INSTRUMENTOS = "instrumentos"


class CuarentenaExcesiva(ErrorIngesta):
    """La ventana mandó a cuarentena más de `UMBRAL_CUARENTENA` de lo que
    trajo. No se escribe nada: la transacción entera se deshace.

    Es la hermana de `l1.VentanaMenguada` por el otro lado. Aquella mira
    lo que la ventana **entierra** de lo que ya estaba; ésta mira lo que la
    ventana **no consigue escribir** de lo que acaba de traer -- y es el
    caso que ninguna de las guardas existentes ve sobre una tabla virgen,
    que es justo donde vive un backfill: `LoteVacio` sólo salta si L1
    sostiene versiones vigentes de esa ventana, y `VentanaMenguada` sólo
    se evalúa si hay lápidas que poner. Con `concesion` vacía no hay ni lo
    uno ni lo otro, y el día entero podía irse a cuarentena con la corrida
    saliendo con código 0 (unidad 6, candidato C-42).

    **Distingue el cero-por-vacío del cero-por-roto**, que es lo que la
    restricción 6 de la unidad pide: si la ventana no trajo nada
    (`leidos == 0`), aquí no se juzga nada -- ese cero es de `LoteVacio` y
    de `conteos_dia.accion = 'vacia'`. Si trajo registros y no consiguió
    escribir ninguno, eso no es un día vacío: es un día roto, y lanza.

    Se anota como fallo de su ventana y el barrido sigue: a diferencia de
    `TaxonomiaInstrumentosVacia`, una tasa alta puede ser de un día y no
    de la corrida (la fuente publicó ese día un instrumento que la
    taxonomía todavía no tiene), así que matar los otros 364 días sería
    desproporcionado. Lo que no puede es pasar desapercibida: la ventana
    no se confirma, cuenta en `fallos` y `_main` sale con código distinto
    de cero.
    """


class CuotaDeCuarentenaDeRangoExcedida(ErrorIngesta):
    """El RANGO -- no una ventana -- se ha dejado en cuarentena más de
    `UMBRAL_CUARENTENA_RANGO` de lo que llegó a leer. **La corrida se
    para.**

    Es la hermana de `CuarentenaExcesiva` un nivel más arriba, y existe
    porque aquélla dice de sí misma lo que no cubre: juzga cada ventana
    por separado, así que 365 días al 99 % pasan uno a uno. Medido, con la
    tasa que la guarda de ventana confirma (4.573 de 4.596): 365 ventanas
    "procesadas", 0 fallos, 1.669.145 filas en cuarentena, 8.395 escritas
    y `_main` saliendo con 0.

    **Lo que esta guarda no puede hacer, y hay que decirlo donde se lee:
    deshacer.** Cada ventana hace su propio `commit` (`proyectar_ventana`),
    así que cuando esto se lanza lo ya confirmado sigue escrito -- con su
    cuarentena, que es el camino de vuelta desde L0. Lo único que hace al
    saltar es **dejar de escribir más** y que la corrida no pueda
    confundirse con un rango limpio: `_main` sale con código distinto de
    cero y el parte va rotulado.

    **Dos desenlaces, y no se rotulan igual** (`rango_intentado_entero`):
    si quedaban ventanas por intentar, la corrida se paró a mitad y el
    rango NO está completo -- se reanuda por la primera sin intentar. Si no
    quedaba ninguna, el rango se intentó entero y **termina** por encima de
    la cuota: no hay nada que reanudar y lo que hay que mirar es la tasa.
    Confundirlos manda al operador a buscar una ventana que no existe, que
    es lo que este mensaje hacía hasta la ronda D.

    No se anota como el fallo de una ventana, a diferencia de
    `CuarentenaExcesiva`: no describe un día, describe la corrida. Por eso
    `proyectar` la llama **fuera** del `try` que anota fallos **y** por eso
    está en `_NO_SE_ANOTA` (en su propia tupla,
    `_FIN_DE_CORRIDA_QUE_NO_SE_ANOTA`): la colocación sola dejaba la
    propiedad a merced de un movimiento inocente de nueve líneas.

    Lleva, en atributos y no sólo en el texto, lo que hace falta para
    reanudar: `proyectadas`, `con_fallo` y `sin_intentar` -- las tres
    listas exactas -- más `leidos`/`cuarentenados`. `resumen` lo rellena
    `proyectar` con el parte parcial acumulado hasta el corte."""

    def __init__(
        self,
        mensaje: str,
        *,
        leidos: int,
        cuarentenados: int,
        proyectadas: tuple[str, ...],
        sin_intentar: tuple[str, ...],
        con_fallo: tuple[str, ...],
    ) -> None:
        super().__init__(mensaje)
        self.leidos = leidos
        self.cuarentenados = cuarentenados
        self.proyectadas = proyectadas
        self.sin_intentar = sin_intentar
        self.con_fallo = con_fallo
        #: **El rango se intentó entero**: la cuota saltó sin que quedara
        #: ninguna ventana por intentar. Derivado de `sin_intentar` aquí, y
        #: no recibido, para que no puedan discrepar. Es la diferencia
        #: entre los dos desenlaces que el parte tiene que separar, y por
        #: la que `_main` elige rótulo.
        self.rango_intentado_entero: bool = not sin_intentar
        #: El parte parcial, que sólo `proyectar` puede componer. `None`
        #: cuando la guarda se llama suelta (los tests de aritmética).
        self.resumen: dict | None = None


#: Las dos excepciones que describen un bug nuestro y no una anomalía de
#: la fuente -- ver "Las excepciones que NO se anotan" en la cabecera
#: del módulo. Explícito y en un solo sitio, igual que
#: `barrido._BUGS_QUE_NO_SE_ANOTAN`, del que esto es la versión de esta
#: unidad: aquí no hay fallo de transporte que añadir (no hay red), así
#: que la lista se reduce a los dos bugs propios de la capa de parseo y
#: almacén.
_BUGS_QUE_NO_SE_ANOTAN = (PersonaFisicaEnL1, l1.FilaIncoherente)

#: El error de OPERACIÓN que tampoco se anota. No es un bug nuestro ni una
#: anomalía de la fuente: es que falta correr `db.taxonomias`. Se lista
#: aparte de `_BUGS_QUE_NO_SE_ANOTAN` justamente para no llamarle bug a lo
#: que no lo es, y comparte con aquellos el único rasgo que importa aquí:
#: **aborta la corrida entera**. Si la taxonomía está vacía para el día 1
#: de un backfill, lo está para los 365; anotar 365 fallos idénticos
#: entierra la causa donde nadie la lee (`ventanas_con_fallo` sólo guarda
#: nombres de ventana, no motivos).
_ERRORES_DE_OPERACION_QUE_NO_SE_ANOTAN = (TaxonomiaInstrumentosVacia,)

#: El final de corrida, que tampoco se anota **y por un tercer motivo**:
#: no describe una ventana, describe la corrida entera. Va aquí, y no en
#: las dos tuplas de arriba, porque no es un bug nuestro ni una taxonomía
#: sin cargar -- y va en alguna, en vez de quedarse fuera, porque hasta la
#: ronda D lo único que impedía que un `except ErrorIngesta` la degradase a
#: "fallo de ventana" era **dónde** está escrita la llamada a la guarda
#: (fuera del `try` del bucle). Medido entonces: lanzada desde dentro, el
#: final de la corrida se convertía en tres contadores y el bucle seguía.
#: Hacer inconstruible la omisión gana a añadir una comprobación: al estar
#: en `_NO_SE_ANOTA`, el `except` que la relanza va **antes** que el que
#: anota, así que la propiedad la sostiene el tipo y no la colocación.
_FIN_DE_CORRIDA_QUE_NO_SE_ANOTA = (CuotaDeCuarentenaDeRangoExcedida,)

#: Todo lo que sube en crudo desde una ventana y se lleva la corrida por
#: delante, por los tres motivos distintos de las tres tuplas de arriba.
_NO_SE_ANOTA = (
    _BUGS_QUE_NO_SE_ANOTAN
    + _ERRORES_DE_OPERACION_QUE_NO_SE_ANOTAN
    + _FIN_DE_CORRIDA_QUE_NO_SE_ANOTA
)


class ResultadoVentana(NamedTuple):
    """Lo que le pasó a una ventana al proyectarla.

    `leidos` es lo que L0 sostenía para esa ventana en el momento de leerla
    -- y la clave del test de reconciliación que "Añadidos del
    coordinador" exige: `leidos == nuevas + sin_cambios + corregidas +
    reparseadas + cuarentenados`. `lapidas` queda fuera de esa suma a
    propósito: describe registros **ausentes** del lote, no registros
    leídos en esta pasada.

    `cuarentenados` es la suma de dos orígenes distintos y no se
    distinguen aquí -- si hace falta separarlos, `l1.cuarentena_pendiente`
    tiene el detalle por fila --: los que el parser mandó a cuarentena
    antes de intentar escribir nada (`RegistroEnCuarentena`), y los que
    `l1.guardar_concesiones` rechazó ya con la fila delante
    (`Rechazo`, vía el callback `cuarentenar`).

    `reabiertas` es **un subconjunto de `cuarentenados`**, no un destino
    más, y por eso tampoco entra en la suma de la reconciliación: cuántas
    de las cuarentenas de esta pasada cayeron sobre una fila que ya
    estaba **resuelta** (`l1.CUARENTENA_REABIERTA`). Un número distinto
    de cero dice que algo que se había arreglado se ha vuelto a romper --
    una taxonomía que retrocede, una corrección de la fuente que se
    deshace --, que es el hecho que la revisión de rama completa
    (Critical 2) encontró desapareciendo sin dejar rastro: la fila nueva
    se la tragaba el `ON CONFLICT` de la vieja y el contador de
    `cuarentenados` seguía sumando."""

    ventana: str
    leidos: int
    nuevas: int
    sin_cambios: int
    corregidas: int
    reparseadas: int
    lapidas: int
    cuarentenados: int
    reabiertas: int


def _verificar_tasa_de_cuarentena(*, ventana: str, leidos: int, cuarentenados: int) -> None:
    """Rechaza la ventana si más de `UMBRAL_CUARENTENA` de lo que trajo
    acabó en cuarentena. Ver `CuarentenaExcesiva`.

    `cuarentenados` es el numerador COMPLETO -- lo que apartó el parser
    más los `Rechazo` del almacén --, el mismo número que
    `ResultadoVentana.cuarentenados` publica. Que la guarda mida
    exactamente la cifra que se informa es deliberado: si midiera otra, la
    guarda y el parte podrían discrepar sin que nada fallase, que es la
    forma que tiene este proyecto de fallar.

    Se llama con la cuarentena ya escrita en la transacción y ANTES del
    `commit`: al lanzar no queda ni una fila, porque
    `_proyectar_ventana_con_detalle` deshace. Mismo sitio y mismo
    razonamiento que `l1._verificar_ventana_no_menguada`, que también
    lanza con el lote ya insertado.

    `leidos == 0` no se juzga: ese cero es el de la ventana vacía
    (`LoteVacio`, `conteos_dia.accion = 'vacia'`), no el de la ventana
    rota. Es la línea que la restricción 6 de la unidad 6 exige trazar --
    y **esa primera rama no tiene dientes, medido**: quitarla no pone
    ningún test en rojo, porque `0 <= UMBRAL * 0` ya es cierto y la
    comparación de abajo devuelve lo mismo. Lo que sí sostiene, y por eso
    se queda, es que la división del mensaje no pueda ser nunca por cero
    si algún día llega aquí un `cuarentenados > 0` con `leidos == 0` (hoy
    imposible: `_proyectar_sin_transaccion` sale antes si L0 no sostiene
    nada). Dicho en voz alta para que nadie la lea como una guarda.

    Función pura y con los tres números por parámetro -- no lee la base --
    para que el umbral y sus bordes se puedan probar sin Postgres, que es
    donde vive el riesgo de una guarda a la que no llega población."""
    if leidos == 0:
        return
    if cuarentenados <= UMBRAL_CUARENTENA * leidos:
        return
    raise CuarentenaExcesiva(
        f"la proyección de {ventana!r} mandó a cuarentena {cuarentenados} de "
        f"los {leidos} {POBLACION_CUARENTENA} "
        f"({cuarentenados / leidos:.3%}), por encima del umbral de "
        f"cuarentena ({UMBRAL_CUARENTENA:.1%}): no se escribe nada, ni la "
        f"cuarentena. Un día que la fuente publicó y del que no se consigue "
        f"escribir casi nada no es un día vacío, es un día roto -- y "
        f"confirmarlo dejaría `concesion` sin él mientras la corrida sale "
        f"con código 0. La causa habitual es una taxonomía que no cubre lo "
        f"que la fuente publicó ese día: mírala antes de reintentar"
    )


def _verificar_cuota_de_cuarentena_del_rango(
    *,
    leidos: int,
    cuarentenados: int,
    proyectadas: tuple[str, ...],
    sin_intentar: tuple[str, ...],
    con_fallo: tuple[str, ...] = (),
) -> None:
    """Para la corrida si el rango lleva en cuarentena más de
    `UMBRAL_CUARENTENA_RANGO` de lo que ha llegado a leer. Ver
    `CuotaDeCuarentenaDeRangoExcedida`.

    Los dos números son **acumulados del rango**, no de una ventana:
    `leidos` sólo suma las ventanas de `proyectadas` -- las que fallaron
    no escribieron nada y no aportan denominador, que es exactamente lo
    que `POBLACION_CUARENTENA_RANGO` dice --, y `cuarentenados` es el
    mismo numerador completo que publica el resumen. Que la guarda mida la
    cifra que se informa es deliberado, igual que en
    `_verificar_tasa_de_cuarentena`: si midiera otra, guarda y parte
    podrían discrepar sin que nada fallase.

    `proyectadas` y `sin_intentar` no son decoración del mensaje: son la
    diferencia entre "la corrida se paró" y "el rango está completo", y el
    operador las necesita para reanudar sin reproyectar lo que ya está.
    `sin_intentar` es siempre el cola contigua del rango, así que su
    primera y su última la describen entera.

    **Y son la diferencia entre los dos desenlaces**, que el mensaje separa
    porque exigen acciones distintas: con ventanas pendientes la corrida se
    paró a mitad y se reanuda por la primera sin intentar; con
    `sin_intentar` vacío --la cuota saltó en la última ventana, que es el
    desenlace más probable de un backfill real-- el rango se intentó entero
    y no hay nada que reanudar. Hasta la ronda D el texto decía las dos
    cosas a la vez y terminaba mandando a mirar una ventana que no existe.

    Los **dos suelos** están los dos aquí y son dos decisiones distintas:
    `MINIMO_DE_VENTANAS_PARA_JUZGAR_EL_RANGO` (esto es un rango o es una
    ventana con otro nombre) y `MINIMO_PARA_JUZGAR_CUOTA_DE_RANGO` (el
    denominador da para que un 5 % signifique algo).

    Función pura y con todo por parámetro -- no lee la base, no toca el
    resumen -- para que el umbral, los suelos y sus bordes se puedan probar
    sin Postgres a escalas que ninguna base de tests va a sostener: la
    población de estos tests va de 1 a 365.000 leídos."""
    if len(proyectadas) < MINIMO_DE_VENTANAS_PARA_JUZGAR_EL_RANGO:
        return
    if leidos < MINIMO_PARA_JUZGAR_CUOTA_DE_RANGO:
        return
    if cuarentenados <= UMBRAL_CUARENTENA_RANGO * leidos:
        return
    intentadas = tuple(sorted(proyectadas + con_fallo))
    fallidas = (
        f", de las que {len(con_fallo)} fallaron ({', '.join(con_fallo)})"
        if con_fallo
        else ""
    )
    # Los dos desenlaces, que NO son el mismo y no se cuentan igual. Ver
    # `CuotaDeCuarentenaDeRangoExcedida`: con ventanas pendientes la
    # corrida se paró a mitad y se reanuda; sin ninguna, el rango se
    # intentó entero y lo que hay que mirar es la tasa. Un texto que los
    # funda manda al operador a buscar una ventana que no existe.
    if sin_intentar:
        cabeza = f"la corrida se para en {proyectadas[-1]!r}"
        pendientes = (
            f"{len(sin_intentar)} ventana(s) NO se han intentado "
            f"({sin_intentar[0]}..{sin_intentar[-1]})"
        )
        desenlace = (
            "**El rango no está completo y no puede leerse como tal.** Lo ya "
            "confirmado sigue escrito, con su cuarentena: cada ventana hace "
            "su propio commit y esta cuota no lo puede deshacer -- lo que "
            "hace es dejar de escribir más."
        )
        cierre = "Mírala antes de reanudar por la primera ventana que no se intentó"
    else:
        cabeza = f"el rango se acaba en {proyectadas[-1]!r} por encima de la cuota"
        pendientes = "no queda ninguna ventana por intentar"
        desenlace = (
            "**El rango se intentó entero: esto no es una corrida parada a "
            "mitad, es un rango que termina sucio.** Lo escrito sigue "
            "escrito, con su cuarentena: cada ventana hizo su propio commit "
            "y esta cuota no deshace nada."
        ) + (
            f" Las {len(con_fallo)} que fallaron siguen sin proyectar, así "
            "que tampoco está completo por ese lado."
            if con_fallo
            else ""
        )
        cierre = (
            "No hay ninguna ventana pendiente por la que reanudar: lo que hay "
            "que mirar es la tasa, y lo que la cuarentena retiene vuelve con "
            "--reprocesar-cuarentena, sin red, en cuanto la causa esté "
            "arreglada"
        )
    raise CuotaDeCuarentenaDeRangoExcedida(
        f"{cabeza}: el rango lleva "
        f"{cuarentenados} de los {leidos} "
        f"{POBLACION_CUARENTENA_RANGO.format(ventanas=len(proyectadas))} en "
        f"cuarentena ({cuarentenados / leidos:.3%}), por encima de la cuota "
        f"de cuarentena de rango ({UMBRAL_CUARENTENA_RANGO:.1%}). Se "
        f"intentaron {len(intentadas)} ventana(s) "
        f"({intentadas[0]}..{intentadas[-1]}){fallidas}; {pendientes}. "
        f"{desenlace} Un día suelto que se va a cuarentena es "
        f"asunto de la ventana; que se vaya el rango entero significa que "
        f"algo de lo nuestro no lee lo que la fuente publica: la taxonomía "
        f"sin cargar del todo, o un cambio de la fuente que el parser "
        f"todavía no sigue. {cierre}",
        leidos=leidos,
        cuarentenados=cuarentenados,
        proyectadas=proyectadas,
        sin_intentar=sin_intentar,
        con_fallo=con_fallo,
    )


def _leer_instrumentos_vigentes(conn: psycopg.Connection) -> list[tuple[int, str]]:
    """Las filas vigentes (`valid_to IS NULL`) de la taxonomía
    `instrumentos`, en la forma `(id, descripcion)` que
    `parseo.concesiones.indice_de_instrumentos` espera.

    Consulta propia, y no una función de `db.taxonomias`: ese módulo sólo
    expone escritura (`cargar`/`cargar_todas`), no una lectura de una
    dimensión vigente -- la misma razón por la que `l1.py` tiene su propia
    `vigentes()` en vez de pedírsela a otro módulo.

    La transacción es del llamante: esto lee y no cierra nada."""
    with conn.cursor() as cur:
        cur.execute(
            sql.SQL("SELECT id, descripcion FROM {t} WHERE valid_to IS NULL").format(
                t=sql.Identifier(_TABLA_INSTRUMENTOS)
            )
        )
        return cur.fetchall()


def _id_origen_seguro(registro: dict) -> int | None:
    """El `id` de `registro`, si es un entero de verdad -- `None` en
    cualquier otro caso (ausente, de otro tipo, o `bool`, que en Python es
    subclase de `int`).

    `poner_en_cuarentena` ya sabe qué hacer con un entero que no cabe en
    su columna (lo omite y lo dice en `detalle`, ver su docstring); lo que
    no puede aceptar es un valor que no sea `int` en absoluto -- y un
    `RegistroEnCuarentena` puede producirse justamente porque `id` no lo
    es (`INVARIANTE_TIPO`, detalle="id")."""
    valor = registro.get("id")
    if isinstance(valor, int) and not isinstance(valor, bool):
        return valor
    return None


def _contar_reabierta(desenlace: str) -> int:
    """1 si `desenlace` dice que una fila de cuarentena **ya resuelta** se
    ha vuelto a abrir, 0 si es cualquiera de los otros dos desenlaces
    conocidos. Un desenlace que no sea ninguno de los tres lanza.

    Aquí es donde el conductor **atiende** el valor de retorno de
    `l1.poner_en_cuarentena`, que es la mitad del Critical 2 de la
    revisión de rama completa que vive en este fichero: los dos llamantes
    lo tiraban y sumaban 1 a `cuarentenados` igual, así que el contador
    afirmaba que había constancia cuando la fila nueva se la había tragado
    el `ON CONFLICT` de una fila ya resuelta. Ahora los tres desenlaces
    garantizan una fila pendiente (ver `l1.poner_en_cuarentena`) y el
    tercero, además, se cuenta.

    Un valor desconocido no se ignora ni se cuenta como cero: sería
    exactamente la forma de fallo que esta función existe para cerrar --
    un desenlace nuevo que nadie mira. Mismo criterio que
    `_cuarentenar_inalcanzable`."""
    if desenlace == l1.CUARENTENA_REABIERTA:
        return 1
    if desenlace in l1.DESENLACES_DE_CUARENTENA:
        return 0
    raise AssertionError(
        f"l1.poner_en_cuarentena ha devuelto un desenlace que este "
        f"conductor no sabe tratar: {desenlace!r}. Los conocidos son "
        f"{sorted(l1.DESENLACES_DE_CUARENTENA)}. Contarlo como uno de "
        f"ellos sería afirmar que hay constancia del registro sin saberlo"
    )


def _cuarentenar_inalcanzable(rechazo: l1.Rechazo) -> None:
    """El callback que se pasa a `guardar_concesiones` cuando el lote está
    vacío. No debería ser alcanzable: un lote vacío no tiene concesiones
    que pudieran rechazarse, así que si esto se llama es que
    `guardar_concesiones` ha dejado de tratar `concesiones=[]` como el
    camino de lote vacío. Comprobarlo con una excepción en vez de un
    `pass` silencioso es lo que impide que ese cambio pase desapercibido
    (misma disciplina que `l0._recorte_vigente` con sus "no debería ser
    alcanzable")."""
    raise AssertionError(
        f"cuarentenar invocado con el lote vacío (rechazo id={rechazo.id}): "
        f"no debería ser alcanzable -- un lote vacío no puede producir "
        f"ningún Rechazo"
    )


#: Coordenadas L0 **completas** de un registro dentro de una ventana:
#: `page_size` y `fetched_at` de la observación de su página, más `pagina`
#: y `posicion` dentro de ella. Cuatro de las seis columnas del grano de
#: `l0_paginas` (`fuente`/`endpoint` son constantes dentro de una
#: reproyección, así que sobran aquí).
#:
#: Identifican un registro sin depender de `id_origen` -- que puede ser
#: `None` (un `id` que no cabe en `bigint`, o que ni siquiera es un
#: entero) -- ni de si su `id` está vigente en L1, que es el proxy que
#: C-1 de la revisión demostró que miente (un `id` puede seguir vigente
#: con su versión ANTERIOR porque `guardar_concesiones` deja todo
#: `Rechazo` fuera del paso de lápidas).
#:
#: **Por qué CUATRO columnas y no dos.** La primera versión de esta
#: constante era `(pagina, posicion)`, y la re-revisión (N-1) demostró que
#: eso también miente: `l0.leer_ventana` resuelve por el RECORTE VIGENTE
#: de la ventana, no por la observación exacta que una fila de cuarentena
#: señaló, así que `(pagina, posicion)` identifica una POSICIÓN dentro de
#: la lectura de HOY, no el registro que se cuarentenó ayer. Dos vías
#: reproducidas contra una Postgres real, con el registro todavía roto en
#: las dos: reordenar el contenido de una página (misma `page_size`, nuevo
#: `fetched_at`) hace que una posición que antes tenía el registro roto
#: pase a tener otro; re-paginar a otro `page_size` (lo que hace
#: `l0.ingerir_dia`/`barrido` en cualquier barrido posterior) cambia qué
#: `pagina` existe siquiera. En las dos, comparar sólo `(pagina, posicion)`
#: haría creer que la fila se resolvió cuando lo que ocupa esa posición
#: hoy es otra cosa. `page_size` y `fetched_at` son el desempate: si
#: coinciden con los que la fila de cuarentena guardó, es -- por la
#: restricción `l0_paginas_grano` -- la misma fila de `l0_paginas`, byte a
#: byte, y sólo entonces la posición dentro de ella significa lo mismo que
#: significaba cuando se cuarentenó.
_Coordenada = tuple[int, int, int, datetime]  # (page_size, pagina, posicion, fetched_at)


def _cerrar_las_cuarentenas_que_esta_pasada_ha_escrito(
    conn: psycopg.Connection,
    *,
    ventana: str,
    escritas: set[_Coordenada],
    paginas_vigentes: dict[int, tuple[int, datetime]],
) -> None:
    """Marca resueltas las filas de cuarentena pendientes de `ventana`
    cuyo registro **esta pasada** ha dejado escrito en `concesion`, desde
    la misma observación de L0 que la fila señaló.

    Vive aquí -- dentro de la transacción de la ventana -- y no sólo en
    `reprocesar_cuarentena`, por dos motivos que la revisión de rama
    completa midió por separado:

    - Minor 7: `proyectar_ventana` escribía cuarentena y no la resolvía
      nunca. Tras romper una taxonomía, arreglarla y reproyectar con
      `proyectar_ventana` (que es lo que hace un barrido diario normal),
      el día quedaba con sus 291 vigentes y 289 filas de cuarentena
      todavía `resuelta_en IS NULL` sobre registros perfectamente
      escritos. El libro mentía en la dirección segura, pero mentía -- y
      esas filas muertas hacen que cada `reprocesar_cuarentena` posterior
      reproyecte ese día para siempre.
    - Minor 9: en `reprocesar_cuarentena` las marcas se confirmaban con
      el `commit` del final del bucle, con la proyección ya confirmada
      por su cuenta. Un fallo entre medias dejaba el día escrito y sus
      cuarentenas sin cerrar. Aquí la marca entra en la MISMA transacción
      que la escritura que la justifica: o las dos o ninguna.

    El criterio de qué se cierra es exactamente el de
    `reprocesar_cuarentena`, y por el mismo par de razones medidas: la
    coordenada L0 completa (no "¿está vigente su `id`?", que miente con
    un `Rechazo` del almacén; no `(pagina, posicion)` a solas, que miente
    con un reordenamiento o un re-paginado). Lo que no se hace aquí es
    **clasificar** lo que no se cierra: eso es el reparto de
    `reprocesar_cuarentena`, que es quien tiene una pregunta que
    contestar sobre cada fila pendiente."""
    for fila in l1.cuarentena_pendiente(conn, ventana=ventana):
        if paginas_vigentes.get(fila.pagina) != (fila.page_size, fila.fetched_at):
            continue
        if (fila.page_size, fila.pagina, fila.posicion, fila.fetched_at) in escritas:
            l1.marcar_resuelta(conn, id_cuarentena=fila.id)


def _proyectar_sin_transaccion(
    conn: psycopg.Connection, ventana: str
) -> tuple[dict, int, int, int, set[_Coordenada], dict[int, tuple[int, datetime]]]:
    """El cuerpo de `proyectar_ventana`, sin `commit`/`rollback`: eso es
    responsabilidad de quien llama, para que una ventana a medias nunca
    quede confirmada. Devuelve `(reparto, leidos, cuarentenados,
    reabiertas, escritas, paginas_vigentes)`.

    `reabiertas` es cuántas de esas cuarentenas cayeron sobre una fila que
    **ya estaba resuelta** -- ver `l1.poner_en_cuarentena` y
    `_contar_reabierta`. Es un subconjunto de `cuarentenados`, no un
    destino aparte, así que no entra en la reconciliación: el registro
    está en cuarentena en los dos casos.

    `escritas` es el conjunto de coordenadas completas (`_Coordenada`) de
    los registros de L0 que **esta pasada** ha dejado escritos de verdad
    en `concesion` -- ni rechazados por el parser ni por el almacén. Es lo
    que `reprocesar_cuarentena` necesita para decidir qué fila cerrar: no
    "¿su `id` está vigente?", sino "¿esta pasada lo escribió, de la MISMA
    observación que la cuarentena señaló?" (ver `_Coordenada`).

    `paginas_vigentes` es `{pagina: (page_size, fetched_at)}` de la
    observación que ESTA lectura considera vigente para cada página --
    independientemente de si algún registro suyo se escribió. Es lo que
    permite a `reprocesar_cuarentena` reconocer, ANTES de mirar
    `escritas`, que la observación que una fila de cuarentena señaló ya no
    es la vigente, y no fiarse de la posición en ese caso."""
    registros = l0.leer_ventana(conn, ventana=ventana)
    if not registros:
        reparto = l1.guardar_concesiones(
            conn,
            ventana=ventana,
            concesiones=[],
            source_url_por_id={},
            cuarentenar=_cuarentenar_inalcanzable,
            ids_cuarentenados=(),
        )
        return reparto, 0, 0, 0, set(), {}

    instrumentos = indice_de_instrumentos(_leer_instrumentos_vigentes(conn))

    concesiones: list[Concesion] = []
    source_url_por_id: dict[int, str] = {}
    l0_por_id: dict[int, RegistroL0] = {}
    coordenada_por_id: dict[int, _Coordenada] = {}
    paginas_vigentes: dict[int, tuple[int, datetime]] = {}
    cuarentenados_del_parser = 0
    reabiertas = 0
    #: Los `id` que la fuente publicó en esta ventana y que el parser
    #: apartó, para que `guardar_concesiones` no los dé por ausentes en el
    #: paso de lápidas (revisión de rama completa, Critical 1). Un
    #: registro cuyo `id` no se pudo leer siquiera (`_id_origen_seguro`
    #: devuelve `None`) no puede entrar aquí, y el hueco se dice en voz
    #: alta en vez de fingirse cerrado: sin `id` no hay nada que nombrarle
    #: al paso de lápidas, así que si ese mismo registro tenía una versión
    #: vigente, esa versión sí recibirá lápida. Lo que sí queda es su fila
    #: de `cuarentena` con las coordenadas L0, que es el único camino de
    #: vuelta que este caso admite.
    ids_cuarentenados: set[int] = set()

    for registro_l0 in registros:
        # Una entrada por página, no por registro -- todos los registros
        # de una misma `pagina` comparten `page_size`/`fetched_at`, así
        # que escribirla varias veces sería redundante, no incorrecta.
        paginas_vigentes[registro_l0.pagina] = (registro_l0.page_size, registro_l0.fetched_at)
        resultado = parsear(registro_l0.registro, instrumentos=instrumentos)
        # PersonaFisicaEnL1 no se captura aquí: sube en crudo y aborta la
        # ventana (ver la cabecera del módulo).
        if isinstance(resultado, Concesion):
            concesiones.append(resultado)
            source_url_por_id[resultado.id] = registro_l0.source_url
            l0_por_id[resultado.id] = registro_l0
            coordenada_por_id[resultado.id] = (
                registro_l0.page_size,
                registro_l0.pagina,
                registro_l0.posicion,
                registro_l0.fetched_at,
            )
            continue
        rechazo_del_parser: RegistroEnCuarentena = resultado
        id_origen = _id_origen_seguro(registro_l0.registro)
        if id_origen is not None:
            ids_cuarentenados.add(id_origen)
        desenlace = l1.poner_en_cuarentena(
            conn,
            fuente=l0.FUENTE_BDNS,
            endpoint=ENDPOINT_CONCESIONES,
            ventana=ventana,
            page_size=registro_l0.page_size,
            pagina=registro_l0.pagina,
            fetched_at=registro_l0.fetched_at,
            posicion=registro_l0.posicion,
            id_origen=id_origen,
            invariante=rechazo_del_parser.invariante,
            detalle=rechazo_del_parser.detalle,
            parcial=rechazo_del_parser.parcial,
            parser_version=PARSER_VERSION,
        )
        reabiertas += _contar_reabierta(desenlace)
        cuarentenados_del_parser += 1

    def _cuarentenar_rechazo(rechazo: l1.Rechazo) -> None:
        """El callback de `guardar_concesiones`: escribe la cuarentena de
        un `Rechazo` del almacén con las coordenadas L0 que sólo este
        conductor tiene -- `l0_por_id`, construido arriba durante el
        parseo. `rechazo.id` es el `id` de una `Concesion` que sí se
        pudo parsear (si no, no habría llegado al lote de
        `guardar_concesiones`), así que siempre está en `l0_por_id`."""
        nonlocal reabiertas
        registro_l0 = l0_por_id[rechazo.id]
        desenlace = l1.poner_en_cuarentena(
            conn,
            fuente=l0.FUENTE_BDNS,
            endpoint=ENDPOINT_CONCESIONES,
            ventana=ventana,
            page_size=registro_l0.page_size,
            pagina=registro_l0.pagina,
            fetched_at=registro_l0.fetched_at,
            posicion=registro_l0.posicion,
            id_origen=rechazo.id,
            invariante=rechazo.invariante,
            detalle=rechazo.detalle,
            parcial=None,
            parser_version=PARSER_VERSION,
        )
        reabiertas += _contar_reabierta(desenlace)

    reparto = l1.guardar_concesiones(
        conn,
        ventana=ventana,
        concesiones=concesiones,
        source_url_por_id=source_url_por_id,
        cuarentenar=_cuarentenar_rechazo,
        ids_cuarentenados=ids_cuarentenados,
    )
    cuarentenados = cuarentenados_del_parser + len(reparto["rechazos"])
    # Con el numerador ya completo -- parser y almacén -- y todavía dentro
    # de la transacción: si lanza, no queda escrita ni una de las filas de
    # cuarentena que acaba de contar.
    _verificar_tasa_de_cuarentena(
        ventana=ventana, leidos=len(registros), cuarentenados=cuarentenados
    )
    ids_rechazados = {rechazo.id for rechazo in reparto["rechazos"]}
    escritas = {
        coordenada
        for id_, coordenada in coordenada_por_id.items()
        if id_ not in ids_rechazados
    }
    _cerrar_las_cuarentenas_que_esta_pasada_ha_escrito(
        conn, ventana=ventana, escritas=escritas, paginas_vigentes=paginas_vigentes
    )
    return reparto, len(registros), cuarentenados, reabiertas, escritas, paginas_vigentes


def _proyectar_ventana_con_detalle(
    conn: psycopg.Connection, ventana: str
) -> tuple[ResultadoVentana, set[_Coordenada], dict[int, tuple[int, datetime]]]:
    """El cuerpo real de `proyectar_ventana` -- transacción resuelta
    (`commit`/`rollback`) incluida --, devolviendo además lo que
    `_proyectar_sin_transaccion` calcula para que `reprocesar_cuarentena`
    pueda decidir qué fila cerrar sin mirar la vigencia del `id` (C-1) ni
    fiarse de una posición cuya observación ya no es la vigente (N-1):
    `escritas` y `paginas_vigentes`. `proyectar_ventana` es el envoltorio
    público que descarta esos dos valores."""
    try:
        (
            reparto,
            leidos,
            cuarentenados,
            reabiertas,
            escritas,
            paginas_vigentes,
        ) = _proyectar_sin_transaccion(conn, ventana)
    except Exception:
        conn.rollback()
        raise
    conn.commit()
    resultado = ResultadoVentana(
        ventana=ventana,
        leidos=leidos,
        nuevas=reparto["nuevas"],
        sin_cambios=reparto["sin_cambios"],
        corregidas=reparto["corregidas"],
        reparseadas=reparto["reparseadas"],
        lapidas=reparto["lapidas"],
        cuarentenados=cuarentenados,
        reabiertas=reabiertas,
    )
    return resultado, escritas, paginas_vigentes


def proyectar_ventana(conn: psycopg.Connection, *, ventana: str) -> ResultadoVentana:
    """Proyecta una ventana de L0 sobre L1. Ver la cabecera del módulo
    para los seis pasos.

    Lanza lo que lancen `l0.leer_ventana` o `l1.guardar_concesiones` --
    entre otras, `l1.LoteVacio` (una ventana vacía sobre L1 poblada) y
    `l1.VentanaAjena` -- sin adelantarlas ni tragarlas: es responsabilidad
    de quien orquesta (`proyectar`) decidir qué hacer con ellas. Las dos
    excepciones de `_BUGS_QUE_NO_SE_ANOTAN` reciben el mismo trato aquí --
    suben tal cual, después de deshacer la transacción -- y sólo se
    distinguen de las demás en `proyectar`, donde importa no anotarlas.

    Precondición: `conn.autocommit` debe ser `False` -- lo exigen
    `l1.guardar_concesiones`/`l1.poner_en_cuarentena`, que son quienes
    tocan la base aquí."""
    resultado, _escritas, _paginas_vigentes = _proyectar_ventana_con_detalle(conn, ventana)
    return resultado


def _dias_del_rango(desde: date, hasta: date) -> list[date]:
    """Los días de `[desde, hasta]`, los dos extremos incluidos. Mismo
    razonamiento y misma forma que `barrido.dias_del_rango`: aritmética de
    `date`/`timedelta`, nunca de cadenas, y un rango al revés lanza en vez
    de barrer cero días con aplomo."""
    if hasta < desde:
        raise ValueError(
            f"el rango va al revés: desde={desde.isoformat()} es posterior "
            f"a hasta={hasta.isoformat()}; una proyección de cero ventanas "
            f"informaría de que todo está en orden sin haber mirado nada"
        )
    return [desde + timedelta(days=n) for n in range((hasta - desde).days + 1)]


_RESUMEN_CERO: dict = {
    "ventanas": 0,
    "leidos": 0,
    "nuevas": 0,
    "sin_cambios": 0,
    "corregidas": 0,
    "reparseadas": 0,
    "lapidas": 0,
    "cuarentenados": 0,
    "reabiertas": 0,
    "fallos": 0,
    "ventanas_con_fallo": [],
}


def _parte_parcial(resumen: dict) -> dict:
    """Una **instantánea** del resumen acumulado, para que viaje con la
    excepción que para la corrida.

    Instantánea y no el diccionario vivo: un parte ya emitido no puede
    cambiar porque alguien siga escribiendo en el resumen. Hoy nadie
    escribe después del corte --`proyectar` relanza en la misma línea--,
    así que la copia no se ve desde fuera; existe como función para que se
    pueda ver desde un test, que es la diferencia entre una propiedad y una
    costumbre. `ventanas_con_fallo` se copia aparte porque `dict()` es
    superficial y esa lista es la única mutable del resumen."""
    parte = dict(resumen)
    parte["ventanas_con_fallo"] = list(resumen["ventanas_con_fallo"])
    return parte


def proyectar(
    conn: psycopg.Connection,
    desde: date,
    hasta: date,
    *,
    al_completar: Callable[[ResultadoVentana], None] | None = None,
) -> dict:
    """Proyecta `[desde, hasta]` ventana a ventana y devuelve el resumen.

    Cada ventana se confirma por su cuenta (`proyectar_ventana` hace su
    propio `commit`), así que una caída a mitad de rango deja escrito todo
    lo que llegó a proyectarse -- misma forma que `barrido.barrer`.

    Un `ErrorIngesta` de una ventana concreta (`LoteVacio`, `VentanaAjena`,
    `CoberturaIrreconciliable`, ...) se anota como `fallo` de esa ventana y
    el barrido sigue con la siguiente. Las dos excepciones de
    `_BUGS_QUE_NO_SE_ANOTAN` **no** se anotan: suben en crudo y abortan la
    corrida entera, igual que `barrido._BUGS_QUE_NO_SE_ANOTAN` -- son bugs
    nuestros, y anotarlas convertiría la ventana en "procesada".

    Si se pasa, `al_completar(resultado)` se llama según cada ventana se
    confirma, no al final -- misma razón que en `barrido.barrer`.

    **La cuota de cuarentena de rango se evalúa después de CADA ventana**,
    no al final, y la decisión tiene un argumento y no una preferencia:
    evaluar después de cada ventana es evaluar cada **prefijo** del rango,
    y el rango entero es uno de ellos -- el último. Así que detecta todo lo
    que detectaría una evaluación al final y además para antes de escribir
    las ventanas que quedaban. Al final, con 365 días ya confirmados, el
    parte llegaría tarde para lo único que esta guarda puede hacer, que es
    dejar de escribir: deshacer no puede (cada ventana ya hizo su commit).

    El precio, dicho en voz alta: **un mismo conjunto de ventanas da
    veredicto distinto según el orden**. Diez ventanas al 90 % al principio
    de 2025 paran la corrida en la primera; las mismas diez al final quedan
    diluidas por los 355 días limpios (9.000 de 365.000 = 2,47 %) y no la
    paran. La cuota juzga el prefijo tal y como es, no como habría acabado.
    Y lo que ya está escrito sigue escrito: `CuotaDeCuarentenaDeRangoExcedida`
    no es un `rollback`, es un "no sigo"."""
    resumen = dict(_RESUMEN_CERO)
    resumen["ventanas_con_fallo"] = []
    dias = _dias_del_rango(desde, hasta)
    #: Las ventanas que se han **confirmado**, en orden. No es
    #: `resumen["ventanas"]` (que es un recuento) ni el complementario de
    #: `ventanas_con_fallo`: es lo que la cuota de rango necesita nombrar
    #: exactamente cuando para la corrida.
    proyectadas: list[str] = []

    for indice, dia in enumerate(dias):
        ventana = dia.isoformat()
        try:
            resultado = proyectar_ventana(conn, ventana=ventana)
        except _NO_SE_ANOTA:
            raise
        except ErrorIngesta:
            resumen["fallos"] += 1
            resumen["ventanas_con_fallo"].append(ventana)
            continue
        resumen["ventanas"] += 1
        proyectadas.append(ventana)
        resumen["leidos"] += resultado.leidos
        resumen["nuevas"] += resultado.nuevas
        resumen["sin_cambios"] += resultado.sin_cambios
        resumen["corregidas"] += resultado.corregidas
        resumen["reparseadas"] += resultado.reparseadas
        resumen["lapidas"] += resultado.lapidas
        resumen["cuarentenados"] += resultado.cuarentenados
        resumen["reabiertas"] += resultado.reabiertas
        if al_completar is not None:
            al_completar(resultado)

        # Fuera del `try` de arriba a propósito: esto no es el fallo de una
        # ventana que se anota y se sigue, es el final de la corrida. Y
        # después de `al_completar`, para que quien lee la salida vea la
        # ventana que la disparó y no un corte a oscuras.
        try:
            _verificar_cuota_de_cuarentena_del_rango(
                leidos=resumen["leidos"],
                cuarentenados=resumen["cuarentenados"],
                proyectadas=tuple(proyectadas),
                sin_intentar=tuple(d.isoformat() for d in dias[indice + 1 :]),
                con_fallo=tuple(resumen["ventanas_con_fallo"]),
            )
        except CuotaDeCuarentenaDeRangoExcedida as excedida:
            # El parte parcial viaja con la excepción: es lo que `_main`
            # imprime rotulado, y sin él la única salida de una corrida
            # parada sería la palabra `None` (medido en la ronda C: el
            # bloque se podía borrar entero con la suite en verde).
            excedida.resumen = _parte_parcial(resumen)
            raise

    return resumen


def reprocesar_cuarentena(conn: psycopg.Connection, *, ventana: str | None = None) -> dict:
    """Reprocesa las filas de `cuarentena` pendientes (`resuelta_en IS
    NULL`), agrupadas por ventana. Ver la cabecera del módulo para por qué
    reproyecta la ventana entera en vez de guardar un lote parcial.

    `ventana=None` reprocesa todas las ventanas que tengan algo pendiente;
    pasar una ventana concreta limita el reproceso a ella (y no hace nada
    si esa ventana no tiene pendientes).

    Devuelve `{'ventanas', 'admitidas', 'siguen_en_cuarentena',
    'sin_id_origen', 'sin_observacion_vigente', 'reabiertas', 'fallos'}`.

    `reabiertas` no es un reparto de las filas pendientes como los otros
    cuatro: es lo que las reproyecciones de este reproceso encontraron por
    su cuenta -- filas de cuarentena **ya resueltas** cuyo grano se ha
    vuelto a romper (`l1.CUARENTENA_REABIERTA`). Se informa aquí porque
    este es el camino que un operador ejecuta cuando cree que un día se
    puede recuperar, y "algo que dabas por arreglado no lo está" es
    precisamente lo que necesita saber antes de leer el resto del parte.

    **Una fila se marca resuelta si y sólo si ESTA reproyección la ha
    escrito de verdad en `concesion`, de la MISMA observación que la
    cuarentena señaló** -- comprobado por su coordenada L0 completa
    (`_proyectar_ventana_con_detalle` las devuelve en `escritas`; ver
    `_Coordenada`), nunca mirando si su `id` está vigente ni fiándose de
    `pagina`/`posicion` a solas. Dos motivos, medidos los dos:

    - Revisión, C-1: "¿está vigente?" es un proxy que miente en un caso
      real y documentado -- un `Rechazo` del almacén
      (`l1._revisar_escribible`, o el fondo de red de `DataError`) deja
      fuera del paso de lápidas al registro rechazado, así que si ya
      tenía una versión vigente, esa versión ANTERIOR sigue vigente sin
      que esta pasada haya escrito nada suyo.
    - Re-revisión, N-1: `(pagina, posicion)` a solas también miente,
      porque `l0.leer_ventana` resuelve por el RECORTE VIGENTE de la
      ventana, no por la observación exacta que la cuarentena señaló. Un
      reordenamiento dentro de una página (misma `page_size`, nuevo
      `fetched_at`) o un re-paginado a otro `page_size` cambian qué
      registro cae en cada posición sin que `pagina` ni `posicion`, por sí
      solas, lo delaten.

    Antes de mirar `escritas`, cada fila pendiente se contrasta contra
    `paginas_vigentes`: si la observación de su `pagina` que esta lectura
    considera vigente no coincide en `page_size` y `fetched_at` con la que
    la fila guardó, la posición ya no significa lo mismo y no se puede
    confiar en ella -- cuenta en `sin_observacion_vigente`, sin más
    comprobación.

    Las filas que sí se leen de la observación correcta pero esta pasada
    no ha escrito se reparten en dos contadores, y no en uno, porque son
    dos situaciones distintas para quien opera:

    - `siguen_en_cuarentena` -- sigue rota hoy, pero mañana podría no
      estarlo (una taxonomía que se complete, una corrección de la
      fuente). Se sabe su `id_origen`.
    - `sin_id_origen` -- `id_origen IS NULL`: el registro no dejó leer ni
      siquiera su propio `id` (`_id_origen_seguro`), o el `id` no cabía en
      la columna (`l1.poner_en_cuarentena`). El nombre describe un hecho
      de ESTA pasada, no una promesa: una fila así se reconcilia
      exactamente igual que cualquier otra en cuanto esta pasada la
      escribe -- entra en `admitidas`, no aquí --; lo único que falta es
      el `id` con el que un operador podría ir a mirarla mientras siga sin
      escribirse.

    Una ventana cuya reproyección lance un `ErrorIngesta` que no sea de
    `_BUGS_QUE_NO_SE_ANOTAN` cuenta en `fallos` y sus pendientes se dejan
    tal cual -- ninguna se marca resuelta, ni se reparte entre los demás
    contadores, porque no se sabe si lo están.
    `_BUGS_QUE_NO_SE_ANOTAN` sube en crudo, igual que en `proyectar`."""
    pendientes = l1.cuarentena_pendiente(conn, ventana=ventana)
    ventanas = sorted({fila.ventana for fila in pendientes})

    resumen = {
        "ventanas": 0,
        "admitidas": 0,
        "siguen_en_cuarentena": 0,
        "sin_id_origen": 0,
        "sin_observacion_vigente": 0,
        "reabiertas": 0,
        "fallos": 0,
    }

    for v in ventanas:
        pendientes_de_v = [fila for fila in pendientes if fila.ventana == v]
        try:
            resultado, escritas, paginas_vigentes = _proyectar_ventana_con_detalle(conn, v)
        except _NO_SE_ANOTA:
            raise
        except ErrorIngesta:
            resumen["fallos"] += 1
            continue

        resumen["reabiertas"] += resultado.reabiertas
        for fila in pendientes_de_v:
            if paginas_vigentes.get(fila.pagina) != (fila.page_size, fila.fetched_at):
                resumen["sin_observacion_vigente"] += 1
                continue
            coordenada = (fila.page_size, fila.pagina, fila.posicion, fila.fetched_at)
            if coordenada in escritas:
                # La marca ya la puso la reproyección, dentro de SU
                # transacción y con el mismo criterio
                # (`_cerrar_las_cuarentenas_que_esta_pasada_ha_escrito`).
                # Aquí sólo se cuenta: repetir el `marcar_resuelta` sería
                # una segunda copia de la decisión, y confirmarla en otra
                # transacción es justamente el Minor 9.
                resumen["admitidas"] += 1
            elif fila.id_origen is None:
                resumen["sin_id_origen"] += 1
            else:
                resumen["siguen_en_cuarentena"] += 1
        conn.commit()
        resumen["ventanas"] += 1

    return resumen


def _informar(resultado: ResultadoVentana) -> None:
    """Una línea por ventana, según se confirma -- misma forma que
    `barrido._informar`."""
    print(
        f"{resultado.ventana}: {resultado.leidos} leídos, "
        f"{resultado.nuevas} nuevas, {resultado.sin_cambios} sin_cambios, "
        f"{resultado.corregidas} corregidas, {resultado.reparseadas} reparseadas, "
        f"{resultado.lapidas} lapidas, {resultado.cuarentenados} cuarentenados, "
        f"{resultado.reabiertas} reabiertas"
    )


def _main() -> None:
    """Punto de entrada: aplica las migraciones pendientes y proyecta un
    rango de días -- o reprocesa la cuarentena pendiente -- contra la base
    configurada en `BOE_AGENT_DSN`.

    Un script, no un CLI: sin argparse, sin opciones, igual que
    `barrido._main`/`l0._main`.

        python -m boe_agent.proyeccion AAAA-MM-DD AAAA-MM-DD
        python -m boe_agent.proyeccion --reprocesar-cuarentena

    Sale con código distinto de cero si alguna ventana falló -- misma
    mitad operativa del criterio 3 que `barrido._main` -- y también si la
    cuota de cuarentena de rango habló, que son **dos** desenlaces
    distintos y se imprimen distinto: **PARCIAL** si la corrida se paró a
    mitad (quedaban ventanas por intentar, y el rango no puede leerse como
    completo) y **COMPLETO PERO POR ENCIMA DE LA CUOTA** si el rango se
    intentó entero y terminó sucio. Los dos salen con código distinto de
    cero; lo que cambia es lo que el operador tiene que hacer después.

    Los argumentos se validan **antes** de conectar -- mismo orden que
    `barrido._main` --, para que un uso incorrecto salga con un mensaje
    de ayuda sin haber tocado la base."""
    reprocesar = sys.argv[1:] == ["--reprocesar-cuarentena"]
    if not reprocesar:
        if len(sys.argv) != 3:
            raise SystemExit(
                "uso: python -m boe_agent.proyeccion AAAA-MM-DD AAAA-MM-DD "
                "[o --reprocesar-cuarentena]"
            )
        desde = date.fromisoformat(sys.argv[1])
        hasta = date.fromisoformat(sys.argv[2])

    conn = conectar()
    try:
        aplicar(conn, DIRECTORIO_POR_DEFECTO)

        if reprocesar:
            resumen = reprocesar_cuarentena(conn)
            print(resumen)
            if resumen["fallos"]:
                raise SystemExit(f"{resumen['fallos']} ventana(s) fallaron al reprocesar")
            return

        try:
            resumen = proyectar(conn, desde, hasta, al_completar=_informar)
        except CuotaDeCuarentenaDeRangoExcedida as excedida:
            # El parte va rotulado y el proceso sale con código distinto de
            # cero: una corrida parada a mitad no puede imprimir lo mismo
            # que una entera. Y los DOS desenlaces de la cuota tampoco se
            # rotulan igual -- un rango que se intentó entero y terminó
            # sucio no es un rango incompleto, y llamarlo PARCIAL es la
            # misma mentira de rótulo del otro lado. Ver
            # `CuotaDeCuarentenaDeRangoExcedida`.
            rotulo = (
                "resumen COMPLETO PERO POR ENCIMA DE LA CUOTA (el rango se "
                "intentó entero; no se paró a mitad, pero no está limpio)"
                if excedida.rango_intentado_entero
                else "resumen PARCIAL (la corrida se paró, el rango NO está completo)"
            )
            print(f"{rotulo}: {excedida.resumen}")
            raise SystemExit(str(excedida)) from excedida
        print(resumen)
    finally:
        conn.close()

    if resumen["fallos"]:
        raise SystemExit(
            f"{resumen['fallos']} de {resumen['ventanas'] + resumen['fallos']} "
            f"ventanas fallaron: {', '.join(resumen['ventanas_con_fallo'])}"
        )


if __name__ == "__main__":
    _main()
