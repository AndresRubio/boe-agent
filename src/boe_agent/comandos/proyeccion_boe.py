"""El conductor de la unidad 8, extendido a un RANGO por la unidad 9:
L0 de documentos -> L1 de contratos.

    python -m boe_agent.comandos.proyeccion_boe 2025-01-15                 # una ventana
    python -m boe_agent.comandos.proyeccion_boe 2025-01-01 2025-01-31      # un mes

**No sale a la red, nunca.** Lee lo que la unidad 7 almacenó en
`l0_documentos` y escribe en `contrato`. Ni este módulo ni ninguna función
suya recibe un `Cliente`, y el fichero no importa `httpx` ni
`boe_agent.red.cliente`; no es una promesa de docstring, lo lee con
`ast.parse` `tests/comandos/test_proyeccion_boe.py::TestSinRedEstructural`, y
`TestPurezaEstructural` comprueba en un intérprete limpio que importarlo
tampoco los carga de forma transitiva -- cosa que `comandos.proyeccion` sí
hace y tiene declarada como fuga conocida.

Reprocesar un día es gratis y no molesta a la fuente: es la razón de que L0
exista, y la asimetría medida por la unidad 6 (22 minutos de barrido contra 7
segundos de proyección) es la que decide **D9-7**, recogida y proyección en
dos órdenes separadas. Fusionarlas es la simplificación tentadora y acopla en
silencio una operación barata a una cara.

## Qué cuenta como qué

Tres destinos, y ninguno se confunde con otro:

- **Formalización** -> uno o más contratos en L1.
- **Licitación** (y `Otros`) -> nada, y **no es un defecto**: convoca, no
  adjudica. 16 de los 47 anuncios medidos. Se cuenta aparte para que el
  operador vea que se miraron.
- **Adjudica y no se entiende** -> cuarentena, con las coordenadas de L0 para
  poder reprocesarla sin red.

La población de todas las guardas de este módulo son las **formalizaciones**,
no los anuncios: una licitación que no produce contrato no es un fallo, y
meterla en el denominador diluiría la tasa con exactamente la mitad del día
que nunca puede ir a cuarentena.

## Una ventana vacía es un error

Proyectar un día que no se ha recogido devolvería ceros, y "ese día no tuvo
contratos" es una afirmación distinta de "ese día no se ha recogido". Es el
cuarto invariante del proyecto: un resultado vacío es un estado de error.

## D9-6: el primer mes corre bajo una guarda que INFORMA, no que certifica

La decisión, y su razón, porque es lo que el diseño de la unidad 9 §5.3 deja
abierto y aquí se cierra: **el mes ES la medición**, así que ninguna guarda de
este módulo puede pretender certificar una tasa buena. Lo que puede hacer, y
hace, es parar una desbocada.

La aritmética de §5.2 es la razón y se cita aquí porque es donde se lee. Todo
el corpus de cuarentena del BOE son **29 formalizaciones con 0 eventos** (la
pasada de la unidad 8 sobre los 47 anuncios comiteados de dos días). La cota
binomial exacta de una cola para 0 eventos en n intentos es `1 − α^(1/n)`:

    población                 95 %        99 %
    29 formalizaciones     9,81 %     14,68 %
    47 anuncios             6,18 %      9,33 %
    30 contratos            9,50 %     14,23 %

**El corpus es compatible con una tasa real de hasta el 9,81 %.** Un cero no
da cota inferior ninguna y da una superior floja, así que de ahí no se deriva
un umbral: se deriva un **suelo por debajo del cual un umbral estaría
refutando lo que la evidencia admite**.

Y por eso el 0,05 de `proyeccion.UMBRAL_CUARENTENA_RANGO` **no se puede pedir
prestado**, por tres motivos distintos y ninguno de redondeo:

1. Está **por debajo** de lo que la evidencia admite (0,05 < 0,0981). Sería una
   guarda calibrada para parar el primer mes por comportarse como el corpus
   que la justifica.
2. Su denominador es otro: en BDNS son **filas de un día** (15.949 organizaciones
   sobre cinco ventanas), aquí son **formalizaciones de un día**, que son
   decenas.
3. Un día flojo del BOE trae **un solo anuncio** (2025-08-15), y sobre un
   denominador de 1 una tasa por día sólo puede valer 0 % o 100 %. **Y ese
   día es todavía más flojo de lo que §5.2 dice**: su único anuncio,
   `BOE-B-2025-29615`, es una *licitación*, así que trae **cero**
   formalizaciones y no llega a ninguna guarda. El diseño lo cita como "un
   día de una formalización"; medido sobre la fixtura comiteada, son cero.
   El argumento no cambia --un denominador de decenas no admite el umbral de
   una fuente de miles-- pero la cifra sí, y el proyecto existe para no
   heredar cifras sin comprobarlas.

Los suelos de la unidad 6 (`MINIMO_PARA_JUZGAR_CUOTA_DE_RANGO = 20`,
`MINIMO_DE_VENTANAS_PARA_JUZGAR_EL_RANGO = 2`) están calibrados para miles por
día; copiarlos sobre una fuente de decenas por día reproduce el hueco de
aquélla a otra escala -- los suyos dejan una banda del 33 % que ninguna de sus
dos guardas ve.

## Las tres guardas de §5.3, que son tres y no tres opciones

**Abortar, terminar e informar no son tres opciones: son tres guardas**, y la
unidad 6 tiene una instancia medida (C-50) de las dos primeras fundidas en un
mensaje. Una corrida que se para en la ventana 2 de 31 y una que termina y
avisa necesitan cosas distintas del operador, así que los rótulos son
distintos y se prueban distintos.

1. **Por día, PARA el rango** -- `DiaEnteroEnCuarentena`. Un día cuyas
   formalizaciones acaban *enteras* en cuarentena. Sin suelo de denominador
   que lo excuse: es la firma de C-42 (cuatro guardas correctas componiendo un
   silencio sobre 365 días) a una escala que un día del BOE sí alcanza: un
   día de una sola formalización la alcanza con un solo anuncio mal leído.
2. **Por rango, PARA la corrida** -- `CuotaDeCuarentenaDeRangoExcedida`. Una
   tasa acumulada sobre dos suelos, que nombra qué ventanas se proyectaron y
   cuáles no se intentaron, y sale con código distinto de cero.
3. **Siempre, pase lo que pase** -- `_informar_la_cuarentena`. Cada registro
   en cuarentena con su `documento_id` y el invariante que rompió,
   reprocesable desde L0 sin red. Es *"la mitad del §9 que se puede cerrar
   hoy"*, y se puede cerrar porque L0 guarda los bytes exactos: volver a
   proyectar la ventana entera cuesta cero peticiones.

## Lo que NO se anota como fallo de ventana

`PersonaFisicaEnL1` **aborta en crudo, nunca se cuarentena**, y el camino de
rango no es una excepción: una fila en cuarentena sigue siendo persistencia, y
un `except ErrorIngesta` de rango convertiría la restricción vinculante del
propietario en un contador. Hoy ningún parser del BOE la lanza --por decisión
del propietario no corre filtro de persona física en el borde del BOE
(`05-scope-rules.md`)--, y por eso mismo está nombrada por **tipo** y no
sostenida por dónde está escrito el `except`: el día que un control de máscara
entre en `parseo/anuncios.py` o en `db/contratos.py`, el rango ya está a salvo.

Dos capas, y la redundancia es deliberada:

- `_NO_SE_ANOTA` se relanza **antes** que nada, así que la propiedad la
  sostiene el tipo y no la colocación (unidad 6: lanzada desde dentro del
  `try`, el final de una corrida se convertía en tres contadores y el bucle
  seguía).
- lo que sí se anota es una **lista blanca** (`_FALLOS_DE_VENTANA`), no una
  negra: un `ErrorIngesta` que nadie ha escrito todavía aborta por defecto en
  vez de contarse como "día procesado".

## Reanudable y re-ejecutable

Cada ventana confirma por su cuenta, así que una parada a mitad deja escrito
lo que llegó a proyectarse -- con su cuarentena, que es el camino de vuelta.
Volver a proyectar el rango entero es idempotente: lo que ya está sale
`sin_cambios` y no emite ni una escritura (`db/contratos.py` no mueve
`ingested_at` de lo que no ha cambiado), y una cuarentena que sigue rota sobre
la misma observación y el mismo parser tampoco añade una fila. La excepción,
que se cuenta y no se esconde: un anuncio que se dio por resuelto y vuelve a
romperse **reabre** su fila y suma en `reabiertas`. Por eso el parte de una parada nombra
`sin_intentar` con su primera y su última: se reanuda por ahí, y reproyectar de
más no cuesta nada salvo segundos.
"""

from __future__ import annotations

import sys
from collections.abc import Callable
from datetime import date, timedelta
from typing import NamedTuple

from boe_agent.db import contratos as db_contratos
from boe_agent.db import documentos_integros as docs
from boe_agent.db.conexion import conectar
from boe_agent.db.migraciones import DIRECTORIO_POR_DEFECTO, aplicar
from boe_agent.dominio.errores import ErrorIngesta
from boe_agent.parseo import anuncios
from boe_agent.parseo.concesiones import PersonaFisicaEnL1

#: **La cuota de cuarentena de RANGO del BOE. Es intención declarada, no una
#: cifra derivada, y se dice aquí porque es donde se lee.**
#:
#: Lo que la medición sí fija es un **suelo**, no este valor: el corpus entero
#: son 29 formalizaciones con 0 eventos, y `1 − α^(1/n)` lo hace compatible con
#: una tasa real de hasta **9,81 % al 95 %** y **14,68 % al 99 %** (§5.2 del
#: diseño de la unidad 9). Cualquier umbral por debajo de esas cifras pararía
#: el primer mes por comportarse como el único corpus que tenemos, que es
#: justamente lo que una guarda que informa no puede hacer. El 0,05 de
#: `proyeccion.UMBRAL_CUARENTENA_RANGO` está por debajo de la mitad.
#:
#: Y hay un segundo suelo, de muestreo: esta cuota se evalúa por prefijos, y el
#: prefijo más corto que llega a juzgarse son dos ventanas. Con el tamaño
#: medido (29 formalizaciones en dos días) y una tasa real en la cota del
#: 9,81 %, la banda a 3σ de esa misma proporción binomial
#: (`p + 3·√(p(1−p)/n)` con n = 29) llega al **26,4 %**. O sea: un prefijo de
#: dos días puede enseñar una cuarta parte de sus formalizaciones en cuarentena
#: sin que nada esté roto, sólo por ser dos días de decenas.
#:
#: **Qué se declara, entonces, y en una frase que no es aritmética:** que
#: perder **una de cada cuatro** formalizaciones de lo que el rango ha llegado
#: a leer ya no es una anomalía de la fuente sino que algo nuestro no lee lo
#: que el BOE publica. Ese es el juicio, y es del propietario; 0,25 es su
#: número. No se deriva de las 29 formalizaciones y no se debe presentar como
#: si se derivara.
#:
#: **El techo**: tiene que refutar la firma de C-42 compuesta sobre un mes --
#: muchos días "con éxito" y casi ningún contrato. A 0,25, treinta y un días
#: que se dejasen la mitad de sus formalizaciones paran en el segundo. Lo que
#: **no** hace, y es la mitad de la frase: no certifica nada. Un mes al 20 %
#: pasa entero y sale por el parte de la guarda 3, que es lo que D9-6 quiere --
#: **el mes es la medición**, y el número que produzca es el que se usará para
#: sustituir este valor por uno derivado.
UMBRAL_CUARENTENA_RANGO_BOE = 0.25

#: El primer suelo: cuántas ventanas tiene que haber **confirmado** el rango
#: para que esta cuota diga algo que la guarda de día no diga ya. **Intención
#: declarada**, y la intención es: *la cuota de rango sólo habla de la
#: COMPOSICIÓN de ventanas*.
#:
#: Un rango de una ventana no es un rango, es una ventana, y ya tiene juez --
#: el mismo razonamiento de `proyeccion.MINIMO_DE_VENTANAS_PARA_JUZGAR_EL_RANGO`,
#: que no se copia por ser 2 sino por ser el motivo. Aquí hay además un motivo
#: propio del BOE: el día más flojo que este repositorio sostiene
#: (2025-08-15) trae **un anuncio**, y sobre un denominador de 1 una tasa por
#: día sólo vale 0 % o 100 % -- si es que llega a 1, porque ese anuncio
#: concreto es una licitación y el día trae cero formalizaciones. Una cuota
#: que juzgara una sola ventana estaría poniendo un porcentaje sobre una
#: población que no admite porcentajes.
#:
#: **El hueco que deja, y es el único que dejan los dos suelos juntos**: un
#: rango de una sola ventana no llega a esta cuota, así que 31 invocaciones de
#: un día cada una recorren un mes sucio sin que esta guarda hable ni una vez.
#: Es el hueco que la unidad 6 midió y declaró (365 corridas de un día se
#: escapan enteras). Aquí es **más pequeño que allí y hay que decir por qué**:
#: la guarda de día no tiene suelo y para una ventana suelta si se fue entera,
#: y `_main` de una sola ventana ya sale con código distinto de cero **ante
#: cualquier cuarentena**. Lo que se escapa de verdad es un día que cuarentena
#: casi todo y proyecta algo, corrido solo: sale con código 1 y sin la frase de
#: rango. Lo fija `test_el_unico_hueco_de_los_suelos_esta_debajo_del_suelo_de_ventanas`.
MINIMO_DE_VENTANAS_PARA_JUZGAR_EL_RANGO = 2

#: El segundo suelo: cuánto denominador tiene que haber acumulado el rango
#: para que la cuota signifique algo. **Intención declarada, y la intención
#: aquí NO es "que un porcentaje sea estadísticamente significativo"** --
#: sobre decenas por día no lo es nunca, y decir lo contrario sería la misma
#: cifra prestada de BDNS con otro nombre.
#:
#: La intención es: **el suelo se pone donde las dos guardas dejan de
#: solaparse**. Con el denominador a 1, la única forma de superar el 25 % es
#: `1 de 1`, y eso es un día entero en cuarentena que la guarda de día ya para
#: sin suelo ninguno. A 2 la cuota empieza a decir algo que la otra no dice.
#:
#: **Y por eso, a diferencia de la unidad 6, entre los dos suelos no queda
#: banda ciega.** Aquélla tiene una medida del 33 % (tres ventanas de 6
#: registros con 2 en cuarentena cada una: 6 de 18, y ni el rango llega a 20 ni
#: ninguna ventana se acerca al 99,5 %). Aquí, para escaparse de las dos
#: guardas haría falta un rango con `formalizaciones < 2` y más del 25 % en
#: cuarentena, y las dos únicas formas son `1 de 1` --que la guarda de día
#: para-- y `0 de 0` --que no es nada--. No queda ninguna.
#: `test_entre_los_dos_suelos_no_queda_banda_ciega` lo enumera en vez de
#: afirmarlo.
#:
#: **El precio**: la cuota puede parar un rango de dos ventanas que sólo haya
#: leído 2 formalizaciones y cuarentenado 1. Es un gatillo corto, y es
#: deliberado -- reproyectar cuesta segundos, y la alternativa es declarar una
#: banda ciega como hizo la unidad 6.
MINIMO_DE_FORMALIZACIONES_PARA_JUZGAR_EL_RANGO = 2

#: El nombre de la población de la guarda de día, literal y en el mensaje
#: (invariante 6: toda cifra publicada lleva su denominador y el nombre de su
#: población). **Formalizaciones, no anuncios**: las licitaciones no adjudican
#: y no pueden ir a cuarentena, así que meterlas en el denominador diluiría la
#: tasa con la mitad del día que nunca puede fallar.
POBLACION_CUARENTENA_DIA = "formalizaciones que L0 sostuvo para la ventana"

#: El nombre de la población de `UMBRAL_CUARENTENA_RANGO_BOE`. **No es la misma
#: que la del día y por eso no comparte constante**: el denominador de rango
#: suma sólo las ventanas que se llegaron a proyectar. Una ventana que falló
#: --un día que nunca se recogió-- no leyó nada y no aporta denominador
#: (invariante 3: un recuento fallido no se pliega como cero).
#:
#: **Lleva dentro cuántas ventanas son** (`{ventanas}`, rellenado con
#: `len(proyectadas)`), y no es cosmética: es la lección 7 de la unidad 6 --
#: un nombre de población sin cifra se puede sustituir por uno que signifique
#: lo contrario y la tanda sigue verde, porque toda afirmación que lo mire
#: estará comparando la constante consigo misma. Con la cifra dentro, *"de
#: TODO el rango pedido"* se contradice sola. Lo comprueba contra la
#: aritmética, escribiendo el texto a mano,
#: `test_el_nombre_de_la_poblacion_se_comprueba_contra_la_aritmetica`.
POBLACION_CUARENTENA_RANGO_BOE = (
    "formalizaciones que L0 sostuvo para las {ventanas} ventana(s) del rango "
    "que se llegaron a proyectar"
)


class VentanaSinDocumentos(ErrorIngesta):
    """No hay nada de ese día en L0. Recógelo antes de proyectarlo."""


class ParadaDelRango(ErrorIngesta):
    """Lo común a las dos guardas que **paran la corrida**: no describen un
    día que salió mal, describen el final de la corrida.

    Existe como clase base y no como dos excepciones sueltas porque `_main`
    tiene que tratarlas igual en todo menos en la frase: las dos rotulan el
    parte, las dos salen con código distinto de cero, y las dos tienen que
    distinguir **los dos desenlaces** que la unidad 6 fundió en C-50.

    **Lo que ninguna de las dos puede hacer, y hay que decirlo donde se lee:
    deshacer.** `proyectar_ventana` confirma cada contrato y cada cuarentena
    según los escribe, así que cuando esto sube lo ya confirmado sigue escrito
    -- con su cuarentena, que es el camino de vuelta desde L0. Lo único que
    hace al saltar es **dejar de escribir más** y que la corrida no se pueda
    confundir con un rango limpio.

    Lleva, en atributos y no sólo en el texto, lo que hace falta para reanudar:
    `proyectadas`, `con_fallo` y `sin_intentar`, las tres listas exactas.
    """

    #: Los dos rótulos, que son la mitad del asunto: **una corrida que se paró
    #: en la ventana 2 de 31 y una que se intentó entera necesitan cosas
    #: distintas del operador**. Cada subclase los redefine con su frase.
    ROTULO_PARCIAL = "resumen PARCIAL (la corrida se paró, el rango NO está completo)"
    ROTULO_ENTERO = "resumen COMPLETO PERO SUCIO (el rango se intentó entero)"

    def __init__(
        self,
        mensaje: str,
        *,
        formalizaciones: int,
        cuarentenados: int,
        proyectadas: tuple[str, ...],
        sin_intentar: tuple[str, ...],
        con_fallo: tuple[str, ...],
    ) -> None:
        super().__init__(mensaje)
        self.formalizaciones = formalizaciones
        self.cuarentenados = cuarentenados
        self.proyectadas = proyectadas
        self.sin_intentar = sin_intentar
        self.con_fallo = con_fallo
        #: **El rango se intentó entero**: la guarda saltó sin que quedara
        #: ninguna ventana por intentar. Derivado de `sin_intentar` aquí, y no
        #: recibido, para que no puedan discrepar.
        self.rango_intentado_entero: bool = not sin_intentar
        #: El parte parcial, que sólo `proyectar` puede componer. `None`
        #: cuando la guarda se llama suelta (los tests de aritmética). Sin el
        #: valor por defecto esto es un `AttributeError` en el camino de salida
        #: de una corrida parada, que es el peor sitio para tenerlo.
        self.resumen: dict | None = None

    def rotulo(self) -> str:
        """El rótulo del parte, según el desenlace. Confundirlos manda al
        operador a buscar una ventana que no existe."""
        return self.ROTULO_ENTERO if self.rango_intentado_entero else self.ROTULO_PARCIAL


class DiaEnteroEnCuarentena(ParadaDelRango):
    """Un día se fue **entero** a cuarentena: todas sus formalizaciones, sin
    que ninguna llegara a `contrato`. **La corrida se para.**

    Es la primera de las tres guardas de §5.3 y la que **no lleva suelo de
    denominador ninguno**: el día más flojo que este repositorio sostiene
    (2025-08-15) trae **un anuncio**, y "la única formalización del día no se
    entendió" es exactamente la firma de C-42 --cuatro guardas individualmente
    correctas componiendo un silencio-- a una escala que un día del BOE sí
    alcanza. Ponerle un suelo sería escribir "a partir de tantas
    formalizaciones nos importa", y no hay tal cifra.

    (Ese día, medido sobre la fixtura, trae **cero** formalizaciones: su único
    anuncio es una licitación. El diseño §5.2 lo cita como un día de una
    formalización. No cambia la decisión --un día de una sí existe en cuanto
    el BOE publique una-- pero la cifra del diseño está mal y queda dicho.)

    **No es lo mismo que la cuota de rango y no se puede fundir con ella.**
    Aquélla juzga el acumulado y puede diluirse: treinta días limpios detrás
    esconden un día entero perdido (1 de 30 días a 15 formalizaciones son
    15 de 450 = 3,33 %, muy por debajo del 25 %). Esta no se diluye porque no
    acumula.

    `sin_adjudicacion` no entra: un día que sólo publicó licitaciones tiene
    cero formalizaciones y aquí no se juzga -- ese cero es el del día sin
    adjudicaciones, no el del día roto. Es la misma distinción que
    `proyeccion.CuarentenaExcesiva` hace entre el cero por vacío y el cero por
    roto, y se prueba igual."""

    ROTULO_PARCIAL = (
        "resumen PARCIAL (la corrida se paró en un día entero en cuarentena, "
        "el rango NO está completo)"
    )
    ROTULO_ENTERO = (
        "resumen COMPLETO PERO CON UN DÍA ENTERO EN CUARENTENA (el rango se "
        "intentó entero; el día que se fue entero es el último)"
    )


class CuotaDeCuarentenaDeRangoExcedida(ParadaDelRango):
    """El RANGO --no un día-- se ha dejado en cuarentena más de
    `UMBRAL_CUARENTENA_RANGO_BOE` de las formalizaciones que llegó a leer.
    **La corrida se para.**

    Segunda de las tres guardas de §5.3, y la que existe porque la de día dice
    de sí misma lo que no cubre: juzga cada día por separado, así que un mes
    entero perdiendo la mitad de cada día pasa día a día. Los dos suelos y el
    umbral son **intención declarada** y cada uno dice por qué en su propia
    constante.

    **Dos desenlaces, y no se rotulan igual** (`rango_intentado_entero`): si
    quedaban ventanas por intentar, la corrida se paró a mitad y el rango NO
    está completo -- se reanuda por la primera sin intentar. Si no quedaba
    ninguna, el rango se intentó entero y **termina** por encima de la cuota:
    no hay nada que reanudar y lo que hay que mirar es la tasa."""

    ROTULO_PARCIAL = (
        "resumen PARCIAL (la corrida se paró por la cuota de rango, el rango "
        "NO está completo)"
    )
    ROTULO_ENTERO = (
        "resumen COMPLETO PERO POR ENCIMA DE LA CUOTA (el rango se intentó "
        "entero; no se paró a mitad, pero no está limpio)"
    )


#: La restricción vinculante del propietario, nombrada por **tipo**.
#: `PersonaFisicaEnL1` aborta en crudo y **nunca** se cuarentena: una fila en
#: cuarentena sigue siendo persistencia, y anotarla como fallo de ventana la
#: convertiría en un contador. Hoy ningún camino del BOE la lanza --no corre
#: filtro de persona física en su borde, por decisión del propietario
#: (`05-scope-rules.md`)--, y está aquí precisamente por eso: el día que un
#: control de máscara entre en `parseo/anuncios.py` o en `db/contratos.py`, el
#: camino de rango ya está a salvo sin que nadie se acuerde de volver.
_BUGS_QUE_NO_SE_ANOTAN = (PersonaFisicaEnL1,)

#: Las dos paradas de corrida. No se anotan como fallo de una ventana **por
#: otro motivo**: no describen un día, describen el final de la corrida. Van
#: en una tupla y no sostenidas por dónde está escrita la llamada, porque la
#: unidad 6 midió que la colocación sola deja la propiedad a merced de un
#: movimiento inocente de nueve líneas.
_PARADAS_DE_CORRIDA_QUE_NO_SE_ANOTAN = (ParadaDelRango,)

#: Todo lo que sube en crudo desde una ventana y se lleva la corrida por
#: delante, por los dos motivos distintos de las dos tuplas de arriba.
_NO_SE_ANOTA = _BUGS_QUE_NO_SE_ANOTAN + _PARADAS_DE_CORRIDA_QUE_NO_SE_ANOTAN

#: Lo que sí se anota como fallo de una ventana y deja seguir el rango, y es
#: una **lista blanca**: un `ErrorIngesta` que todavía no existe aborta por
#: defecto en vez de contarse como "día procesado". Una lista negra sólo
#: prohíbe los nombres que alguien previó.
#:
#: - `VentanaSinDocumentos`: ese día no se ha recogido. Es un agujero de
#:   cobertura, no una anomalía del parseo, y matar los otros 30 días por él
#:   sería desproporcionado -- un mes con domingos sin edición los trae por
#:   diseño.
#: - `db_contratos.ContratoIncoherente`: una CHECK que **la fuente** puede
#:   violar (importe no positivo, lote no numérico, adjudicatario vacío). La
#:   regla del proyecto ante una anomalía de la fuente es anotarla y seguir.
_FALLOS_DE_VENTANA = (VentanaSinDocumentos, db_contratos.ContratoIncoherente)


class Resultado(NamedTuple):
    """Lo que le pasó a una ventana al proyectarla.

    `resueltas` es el contador que la unidad 9 añadió y no es un destino más:
    cuántas filas de `contrato_cuarentena` que estaban **pendientes al empezar
    esta pasada** han quedado cerradas porque esta misma pasada escribió sus
    contratos. Es el contador que prueba que reprocesar funciona, y sin él el
    parte de cuarentena seguiría nombrando lo ya arreglado.

    `reabiertas` es su inverso y **es un subconjunto de `cuarentenados`**, no
    un destino aparte: de los anuncios que hoy van a cuarentena, cuántos ya se
    habían dado por resueltos alguna vez. "Se ha roto algo nuevo" y "se ha
    vuelto a romper lo que dábamos por arreglado" son dos frases distintas y
    sólo una de ellas dice que una corrección no aguantó. Tirar el desenlace
    que `poner_en_cuarentena` devuelve --un `bool` que los dos llamantes de
    BDNS tiraban-- es la mitad de lo que hizo invisible el defecto Critical 2
    de la unidad 4."""

    ventana: str
    documentos: int
    formalizaciones: int
    sin_adjudicacion: int
    contratos: int
    sin_cambios: int
    cuarentenados: int
    resueltas: int = 0
    reabiertas: int = 0


def _contar_reabierta(desenlace: str) -> int:
    """1 si el desenlace dice que una fila ya resuelta se ha vuelto a romper,
    0 si es uno de los otros dos conocidos.

    Un valor desconocido **no** se ignora ni se cuenta como cero: contarlo
    sería afirmar que se sabe qué pasó con ese anuncio. Es la misma guarda que
    `proyeccion._contar_reabierta` para BDNS, y existe porque allí un `bool`
    que los dos llamantes tiraban es lo que mantuvo invisible el defecto
    Critical 2 hasta la revisión de rama de la unidad 4."""
    if desenlace == db_contratos.CUARENTENA_REABIERTA:
        return 1
    if desenlace in db_contratos.DESENLACES_DE_CUARENTENA:
        return 0
    raise AssertionError(
        f"db/contratos.py::poner_en_cuarentena ha devuelto un desenlace que "
        f"este conductor no sabe tratar: {desenlace!r}. Los conocidos son "
        f"{sorted(db_contratos.DESENLACES_DE_CUARENTENA)}"
    )


def proyectar_ventana(conn, ventana: str) -> Resultado:
    """Proyecta a L1 todos los anuncios de una ventana ya recogida.

    Idempotente: lo que ya está sale `sin_cambios` y no emite ni una
    escritura, y una cuarentena que sigue rota sobre la misma observación y el
    mismo parser no añade una fila -- la fija `contrato_cuarentena_grano` en
    `0010`, que `db/contratos.py::poner_en_cuarentena` nombra en su
    `ON CONFLICT`. Eso es lo que hace que un rango se pueda volver a correr
    entero sin pensarlo, que es la mitad barata de la asimetría de D9-7.

    Lo que **no** es idempotente, y por eso se cuenta: un anuncio que se dio
    por resuelto y hoy vuelve a romperse reabre su fila y suma en
    `reabiertas`."""
    filas = docs.anuncios_de(conn, ventana)
    if not filas:
        raise VentanaSinDocumentos(
            f"{ventana}: no hay anuncios en l0_documentos. "
            f"Recógelo primero con `recogida_boe {ventana}`."
        )

    # Lo pendiente **antes** de tocar nada: sin esta foto previa, cerrar una
    # cuarentena exigiría un UPDATE por cada anuncio escrito -- 46 sentencias
    # por día limpio contra una tabla que casi siempre está vacía--, y el
    # camino sin cambios dejaría de ser de cero escrituras.
    pendientes_al_empezar = {
        documento_id for documento_id, _, _ in db_contratos.cuarentena_pendiente(conn, ventana)
    }

    formalizaciones = sin_adjudicacion = escritos = sin_cambios = cuarentenados = 0
    resueltas = reabiertas = 0
    for documento_id, contenido, source_url, fetched_at in filas:
        try:
            salida = anuncios.parsear(contenido, documento_id)
        except anuncios.NoEsUnaFormalizacion:
            sin_adjudicacion += 1
            continue

        formalizaciones += 1
        if isinstance(salida, anuncios.ContratoEnCuarentena):
            desenlace = db_contratos.poner_en_cuarentena(
                conn, salida, fuente=docs.FUENTE_BOE,
                endpoint=docs.ENDPOINT_ANUNCIO, ventana=ventana,
                fetched_at=fetched_at,
            )
            # Los tres desenlaces significan "hay una fila pendiente para este
            # grano", así que los tres cuentan como cuarentenado. Sólo uno de
            # los tres dice además que una corrección no aguantó.
            cuarentenados += 1
            reabiertas += _contar_reabierta(desenlace)
            continue

        for contrato in salida:
            estado = db_contratos.guardar_contrato(
                conn, contrato, source_url=source_url
            )
            escritos += 1
            if estado == "sin_cambios":
                sin_cambios += 1

        # Sólo si esta pasada lo ha escrito de verdad, y sólo si había algo que
        # cerrar. Nunca porque el `documento_id` esté vigente: ese proxy es el
        # que la unidad 4 midió mintiendo, y aquí no hace falta porque el grano
        # de la cuarentena del BOE **es** el documento entero.
        if documento_id in pendientes_al_empezar:
            resueltas += db_contratos.marcar_cuarentena_resuelta(
                conn, ventana=ventana, documento_id=documento_id
            )

    return Resultado(
        ventana, len(filas), formalizaciones, sin_adjudicacion,
        escritos, sin_cambios, cuarentenados, resueltas, reabiertas,
    )


def _verificar_el_dia_no_se_fue_entero_a_cuarentena(
    *,
    ventana: str,
    formalizaciones: int,
    cuarentenados: int,
    proyectadas: tuple[str, ...] = (),
    sin_intentar: tuple[str, ...] = (),
    con_fallo: tuple[str, ...] = (),
) -> None:
    """Para la corrida si **todas** las formalizaciones de `ventana` acabaron
    en cuarentena. Ver `DiaEnteroEnCuarentena`.

    `formalizaciones == 0` no se juzga: ese cero es el del día que sólo publicó
    licitaciones --legítimo, 16 de 47 anuncios medidos-- y no el del día roto.
    Sin esa rama, todo domingo de licitaciones pararía el mes.

    Función pura y con todo por parámetro --no lee la base-- para que el borde
    se pruebe sin Postgres, que es donde vive el riesgo de una guarda a la que
    no llega población."""
    if formalizaciones == 0:
        return
    if cuarentenados < formalizaciones:
        return
    raise DiaEnteroEnCuarentena(
        f"la corrida se para en {ventana!r}: {cuarentenados} de las "
        f"{formalizaciones} {POBLACION_CUARENTENA_DIA} acabaron en cuarentena "
        f"({cuarentenados / formalizaciones:.3%}), o sea el día entero. Esta "
        f"guarda no lleva suelo de denominador a propósito: el día más flojo "
        f"que este repositorio sostiene trae un solo anuncio (2025-08-15), y "
        f"un día que adjudicó y del que no se entiende ni una adjudicación no "
        f"es un día sin contratos, es un día roto -- confirmarlo y seguir es "
        f"la firma de C-42, muchos días 'con éxito' y ningún contrato. "
        f"{_frase_de_reanudacion(proyectadas, sin_intentar, con_fallo)} Lo que "
        f"la cuarentena retiene vuelve sin red en cuanto la causa esté "
        f"arreglada: L0 guarda los bytes exactos y reproyectar la ventana "
        f"cuesta cero peticiones",
        formalizaciones=formalizaciones,
        cuarentenados=cuarentenados,
        proyectadas=proyectadas,
        sin_intentar=sin_intentar,
        con_fallo=con_fallo,
    )


def _verificar_cuota_de_cuarentena_del_rango(
    *,
    formalizaciones: int,
    cuarentenados: int,
    proyectadas: tuple[str, ...],
    sin_intentar: tuple[str, ...] = (),
    con_fallo: tuple[str, ...] = (),
) -> None:
    """Para la corrida si el rango lleva en cuarentena más de
    `UMBRAL_CUARENTENA_RANGO_BOE` de las formalizaciones que ha llegado a leer.
    Ver `CuotaDeCuarentenaDeRangoExcedida`.

    Los dos números son **acumulados del rango**, no de una ventana:
    `formalizaciones` sólo suma las ventanas de `proyectadas` --las que
    fallaron no leyeron nada y no aportan denominador, que es el invariante 3--
    y `cuarentenados` es el mismo numerador que publica el resumen.

    Los **dos suelos** son dos decisiones distintas, cada una con su constante:
    `MINIMO_DE_VENTANAS_PARA_JUZGAR_EL_RANGO` (esto es un rango o es una
    ventana con otro nombre) y `MINIMO_DE_FORMALIZACIONES_PARA_JUZGAR_EL_RANGO`
    (el denominador da para decir algo que la guarda de día no diga ya).

    Función pura y con todo por parámetro --no lee la base, no toca el
    resumen-- para que el umbral, los suelos y sus bordes se prueben sin
    Postgres a escalas que ninguna base de tests va a sostener."""
    if len(proyectadas) < MINIMO_DE_VENTANAS_PARA_JUZGAR_EL_RANGO:
        return
    if formalizaciones < MINIMO_DE_FORMALIZACIONES_PARA_JUZGAR_EL_RANGO:
        return
    if cuarentenados <= UMBRAL_CUARENTENA_RANGO_BOE * formalizaciones:
        return
    cabeza = (
        f"el rango se acaba en {proyectadas[-1]!r} por encima de la cuota"
        if not sin_intentar
        else f"la corrida se para en {proyectadas[-1]!r}"
    )
    raise CuotaDeCuarentenaDeRangoExcedida(
        f"{cabeza}: el rango lleva {cuarentenados} de las {formalizaciones} "
        f"{POBLACION_CUARENTENA_RANGO_BOE.format(ventanas=len(proyectadas))} "
        f"en cuarentena ({cuarentenados / formalizaciones:.3%}), por encima de "
        f"la cuota de cuarentena de rango "
        f"({UMBRAL_CUARENTENA_RANGO_BOE:.1%}, que es intención declarada y no "
        f"una cifra derivada: el corpus del BOE son 29 formalizaciones con 0 "
        f"eventos y admite hasta un 9,81 %). "
        f"{_frase_de_reanudacion(proyectadas, sin_intentar, con_fallo)} Un día "
        f"suelto que se va a cuarentena es asunto de la guarda de día; que se "
        f"vaya una cuarta parte del rango significa que algo de lo nuestro no "
        f"lee lo que el BOE publica -- un cambio de la fuente que el parser "
        f"todavía no sigue. Lo que la cuarentena retiene vuelve sin red en "
        f"cuanto la causa esté arreglada",
        formalizaciones=formalizaciones,
        cuarentenados=cuarentenados,
        proyectadas=proyectadas,
        sin_intentar=sin_intentar,
        con_fallo=con_fallo,
    )


def _frase_de_reanudacion(
    proyectadas: tuple[str, ...],
    sin_intentar: tuple[str, ...],
    con_fallo: tuple[str, ...],
) -> str:
    """Lo que el operador necesita para reanudar, y **los dos desenlaces
    separados**, que es C-50 de la unidad 6 dicho en positivo.

    `sin_intentar` es siempre la cola contigua del rango, así que su primera y
    su última lo describen entero. Las que fallaron se nombran porque no están
    proyectadas y el rango tampoco está completo por ese lado."""
    intentadas = tuple(sorted(proyectadas + con_fallo))
    fallidas = (
        f", de las que {len(con_fallo)} fallaron ({', '.join(con_fallo)})"
        if con_fallo
        else ""
    )
    hechas = (
        f"Se intentaron {len(intentadas)} ventana(s) "
        f"({intentadas[0]}..{intentadas[-1]}){fallidas}; "
        if intentadas
        else ""
    )
    if sin_intentar:
        return (
            f"{hechas}{len(sin_intentar)} ventana(s) NO se han intentado "
            f"({sin_intentar[0]}..{sin_intentar[-1]}). **El rango no está "
            f"completo y no puede leerse como tal.** Lo ya confirmado sigue "
            f"escrito, con su cuarentena: cada ventana hace su propio commit y "
            f"esto no lo deshace, lo que hace es dejar de escribir más. "
            f"Reanuda por {sin_intentar[0]} cuando la causa esté mirada."
        )
    return (
        f"{hechas}no queda ninguna ventana por intentar. **El rango se intentó "
        f"entero: esto no es una corrida parada a mitad, es un rango que "
        f"termina sucio.** No hay ninguna ventana pendiente por la que "
        f"reanudar: lo que hay que mirar es la tasa."
    )


def _dias_del_rango(desde: date, hasta: date) -> list[date]:
    """Los días de `[desde, hasta]`, los dos extremos incluidos. Mismo
    razonamiento y misma forma que `barrido.dias_del_rango` y
    `proyeccion._dias_del_rango`: aritmética de `date`/`timedelta`, nunca de
    cadenas, y un rango al revés lanza en vez de proyectar cero ventanas con
    aplomo."""
    if hasta < desde:
        raise ValueError(
            f"el rango va al revés: desde={desde.isoformat()} es posterior "
            f"a hasta={hasta.isoformat()}; una proyección de cero ventanas "
            f"informaría de que todo está en orden sin haber mirado nada"
        )
    return [desde + timedelta(days=n) for n in range((hasta - desde).days + 1)]


_RESUMEN_CERO: dict = {
    "ventanas": 0,
    "documentos": 0,
    "formalizaciones": 0,
    "sin_adjudicacion": 0,
    "contratos": 0,
    "sin_cambios": 0,
    "cuarentenados": 0,
    "resueltas": 0,
    "reabiertas": 0,
    "fallos": 0,
    "ventanas_con_fallo": [],
}


def _parte_parcial(resumen: dict) -> dict:
    """Una **instantánea** del resumen acumulado, para que viaje con la
    excepción que para la corrida.

    Instantánea y no el diccionario vivo: un parte ya emitido no puede cambiar
    porque alguien siga escribiendo en el resumen. `ventanas_con_fallo` se
    copia aparte porque `dict()` es superficial y esa lista es la única mutable
    del resumen."""
    parte = dict(resumen)
    parte["ventanas_con_fallo"] = list(resumen["ventanas_con_fallo"])
    return parte


def proyectar(
    conn,
    desde: date,
    hasta: date,
    *,
    al_completar: Callable[[Resultado], None] | None = None,
) -> dict:
    """Proyecta `[desde, hasta]` ventana a ventana y devuelve el resumen.

    Cada ventana confirma por su cuenta (`db/contratos.py` hace `commit` por
    contrato y por cuarentena), así que una parada a mitad de rango deja
    escrito todo lo que llegó a proyectarse -- misma forma que
    `proyeccion.proyectar` y `barrido.barrer`, y lo que hace que reanudar sea
    posible.

    Un error de `_FALLOS_DE_VENTANA` se anota como `fallo` de esa ventana y el
    rango sigue. Lo de `_NO_SE_ANOTA` sube en crudo: `PersonaFisicaEnL1`
    porque es la restricción del propietario y una cuarentena sigue siendo
    persistencia, y las dos paradas de corrida porque no describen un día.

    **Las dos guardas que paran se evalúan después de CADA ventana**, no al
    final, y la decisión tiene un argumento: evaluar después de cada ventana es
    evaluar cada **prefijo** del rango, y el rango entero es uno de ellos -- el
    último. Detecta todo lo que detectaría una evaluación al final y además
    para antes de escribir las ventanas que quedaban. Al final, con el mes ya
    confirmado, el parte llegaría tarde para lo único que estas guardas pueden
    hacer, que es dejar de escribir: deshacer no pueden.

    El precio: **un mismo conjunto de ventanas da veredicto distinto según el
    orden**. La guarda juzga el prefijo tal y como es, no como habría acabado.

    La de día va **antes** que la de rango porque no se diluye: un día entero
    perdido entre treinta limpios son 15 de 450 = 3,33 %, muy por debajo del
    25 %, y si la de rango hablara primero ese día saldría del parte con otro
    nombre."""
    resumen = dict(_RESUMEN_CERO)
    resumen["ventanas_con_fallo"] = []
    dias = _dias_del_rango(desde, hasta)
    #: Las ventanas que se han **proyectado**, en orden. No es
    #: `resumen["ventanas"]` (que es un recuento) ni el complementario de
    #: `ventanas_con_fallo`: es lo que las dos guardas necesitan nombrar
    #: exactamente cuando paran la corrida.
    proyectadas: list[str] = []

    for indice, dia in enumerate(dias):
        ventana = dia.isoformat()
        try:
            resultado = proyectar_ventana(conn, ventana)
        except _NO_SE_ANOTA:
            # Va primero, así que la propiedad la sostiene el tipo y no la
            # colocación: si alguien ensancha la lista blanca de abajo hasta
            # `ErrorIngesta`, `PersonaFisicaEnL1` sigue sin anotarse.
            raise
        except _FALLOS_DE_VENTANA:
            resumen["fallos"] += 1
            resumen["ventanas_con_fallo"].append(ventana)
            continue

        resumen["ventanas"] += 1
        proyectadas.append(ventana)
        resumen["documentos"] += resultado.documentos
        resumen["formalizaciones"] += resultado.formalizaciones
        resumen["sin_adjudicacion"] += resultado.sin_adjudicacion
        resumen["contratos"] += resultado.contratos
        resumen["sin_cambios"] += resultado.sin_cambios
        resumen["cuarentenados"] += resultado.cuarentenados
        resumen["resueltas"] += resultado.resueltas
        resumen["reabiertas"] += resultado.reabiertas
        if al_completar is not None:
            al_completar(resultado)

        # Fuera del `try` de arriba a propósito: esto no es el fallo de una
        # ventana que se anota y se sigue, es el final de la corrida. Y después
        # de `al_completar`, para que quien lee la salida vea la ventana que la
        # disparó y no un corte a oscuras.
        sin_intentar = tuple(d.isoformat() for d in dias[indice + 1 :])
        try:
            _verificar_el_dia_no_se_fue_entero_a_cuarentena(
                ventana=ventana,
                formalizaciones=resultado.formalizaciones,
                cuarentenados=resultado.cuarentenados,
                proyectadas=tuple(proyectadas),
                sin_intentar=sin_intentar,
                con_fallo=tuple(resumen["ventanas_con_fallo"]),
            )
            _verificar_cuota_de_cuarentena_del_rango(
                formalizaciones=resumen["formalizaciones"],
                cuarentenados=resumen["cuarentenados"],
                proyectadas=tuple(proyectadas),
                sin_intentar=sin_intentar,
                con_fallo=tuple(resumen["ventanas_con_fallo"]),
            )
        except ParadaDelRango as parada:
            # El parte parcial viaja con la excepción: es lo que `_main`
            # imprime rotulado, y sin él la única salida de una corrida parada
            # sería la palabra `None`.
            parada.resumen = _parte_parcial(resumen)
            raise

    return resumen


def cuarentena_del_rango(conn, ventanas) -> list[tuple[str, str, str, str]]:
    """Cada registro en cuarentena pendiente de `ventanas`, con su ventana, su
    `documento_id` y el invariante que rompió. **La tercera guarda de §5.3, la
    que habla pase lo que pase.**

    Se limita a las ventanas que **esta** corrida llegó a proyectar, y no a
    todo lo pendiente de la base: un parte que mezclara cuarentenas de días que
    esta invocación no ha mirado diría de ellas que las acaba de producir.

    No hace ninguna llamada de red y no puede hacerla: lee `contrato_cuarentena`,
    y cada fila guarda `(ventana, documento_id, fetched_at)`, que son las
    coordenadas exactas de la observación de `l0_documentos` que la causó. Ahí
    están los bytes, así que arreglar el parser y volver a proyectar la ventana
    cuesta **cero peticiones** -- lo mismo que `proyeccion --reprocesar-cuarentena`
    hace para BDNS, sin necesitar una orden propia porque reproyectar una
    ventana del BOE ya es idempotente para lo que estaba bien."""
    parte = []
    for ventana in ventanas:
        for documento_id, invariante, detalle in db_contratos.cuarentena_pendiente(
            conn, ventana
        ):
            parte.append((ventana, documento_id, invariante, detalle))
    return parte


def _informar_la_cuarentena(parte: list[tuple[str, str, str, str]]) -> None:
    """Nombra cada fila en cuarentena. **Nombrados, no contados**: un número
    suelto no dice cuál mirar, y es la mutación que este repositorio ya ha
    visto sobrevivir."""
    for ventana, documento_id, invariante, detalle in parte:
        print(f"  {ventana} {documento_id}: {invariante} -- {detalle}", file=sys.stderr)


def _informar(resultado: Resultado) -> None:
    """Una línea por ventana, según se proyecta -- misma forma que
    `proyeccion._informar` y `barrido._informar`.

    `reabiertas` va **dentro del paréntesis de `cuarentenados`** y no como un
    quinto número suelto, porque es un subconjunto suyo y no un destino más:
    una línea que los pusiera al mismo nivel invitaría a sumarlos."""
    print(
        f"{resultado.ventana}: {resultado.documentos} anuncios leídos de L0 -> "
        f"{resultado.formalizaciones} formalizaciones, "
        f"{resultado.sin_adjudicacion} sin adjudicación, "
        f"{resultado.contratos} contratos ({resultado.sin_cambios} sin cambios), "
        f"{resultado.cuarentenados} en cuarentena "
        f"({resultado.reabiertas} de ellas ya se habían dado por resueltas), "
        f"{resultado.resueltas} cuarentenas resueltas"
    )


def _main_una_ventana(conn, ventana: str) -> None:
    """El camino de una sola ventana, el de la unidad 8, **sin tocar**.

    Se queda separado del de rango en vez de correrse como un rango de un día
    porque las dos salidas son contratos distintos con el operador y los dos
    tienen tests: aquí **cualquier** cuarentena sale con código distinto de
    cero, mientras que en un rango una cuarentena suelta es un dato que el mes
    tiene que poder medir (D9-6: el mes es la medición). Correr este camino
    como rango le impondría los suelos del rango, que existen precisamente para
    no juzgar una ventana suelta."""
    r = proyectar_ventana(conn, ventana)
    # Se leen **antes** de cerrar. La primera versión las leía después,
    # dentro del `if` de abajo, y reventaba con "the connection is closed"
    # -- pero sólo cuando había cuarentenas, que es el camino que un día
    # en verde no recorre nunca. Lo destapó escribir el primer test de
    # `_main`, no leer el código.
    pendientes = db_contratos.cuarentena_pendiente(conn, ventana) if r.cuarentenados else []

    print(
        f"{r.ventana}: {r.documentos} anuncios leídos de L0 -> "
        f"{r.formalizaciones} formalizaciones, {r.sin_adjudicacion} sin adjudicación"
    )
    print(
        f"{r.ventana}: {r.contratos} contratos proyectados "
        f"({r.sin_cambios} sin cambios)"
    )
    if r.cuarentenados:
        # Nombrados, no contados: un número suelto no dice cuál mirar.
        print(
            f"{r.ventana}: {r.cuarentenados} de {r.formalizaciones} "
            f"formalizaciones en cuarentena", file=sys.stderr,
        )
        for documento_id, invariante, detalle in pendientes:
            print(f"  {documento_id}: {invariante} -- {detalle}", file=sys.stderr)
        raise SystemExit(1)


def _main_un_rango(conn, desde: date, hasta: date) -> None:
    """El camino de rango, con sus **tres** desenlaces, que son tres frases
    distintas y no tres formas de decir lo mismo:

    1. **parada** -- una guarda paró la corrida y quedaban ventanas: el parte
       va rotulado PARCIAL, dice por dónde reanudar y sale distinto de cero.
    2. **entero y sucio** -- la guarda saltó en la última ventana, o el rango
       terminó con cuarentena o con fallos: el parte dice que se intentó
       entero, y sale distinto de cero. No hay nada que reanudar.
    3. **entero y limpio** -- ninguna guarda habló, cero cuarentena y cero
       fallos: sale con cero.

    Los tres imprimen la cuarentena pendiente de lo que se llegó a proyectar
    (`cuarentena_del_rango`), porque informar es una guarda y no un desenlace."""
    parada: ParadaDelRango | None = None
    try:
        resumen = proyectar(conn, desde, hasta, al_completar=_informar)
        proyectadas = _ventanas_proyectadas(desde, hasta, resumen)
    except ParadaDelRango as excedida:
        parada = excedida
        resumen = excedida.resumen
        proyectadas = list(excedida.proyectadas)

    parte_de_cuarentena = cuarentena_del_rango(conn, proyectadas)

    if parada is not None:
        print(f"{parada.rotulo()}: {resumen}")
        _informar_la_cuarentena(parte_de_cuarentena)
        raise SystemExit(str(parada))

    print(f"resumen COMPLETO (el rango se intentó entero y ninguna guarda lo paró): {resumen}")
    _informar_la_cuarentena(parte_de_cuarentena)
    if resumen["fallos"]:
        # Invariante 3 en el sitio donde se lee: una ventana que falló no
        # aporta denominador, así que la tasa de cuarentena puede salir 0 % con
        # el rango entero sin proyectar. Lo que habla aquí es el recuento de
        # fallos y el código de salida, no la tasa.
        raise SystemExit(
            f"{resumen['fallos']} de {resumen['ventanas'] + resumen['fallos']} "
            f"ventanas fallaron y NO aportan denominador a ninguna tasa: "
            f"{', '.join(resumen['ventanas_con_fallo'])}"
        )
    if resumen["cuarentenados"]:
        raise SystemExit(
            f"el rango terminó con {resumen['cuarentenados']} de las "
            f"{resumen['formalizaciones']} "
            f"{POBLACION_CUARENTENA_RANGO_BOE.format(ventanas=resumen['ventanas'])} "
            f"en cuarentena: por debajo de la cuota, así que la corrida no se "
            f"paró, pero no es un rango limpio y cada fila está nombrada arriba"
        )


def _ventanas_proyectadas(desde: date, hasta: date, resumen: dict) -> list[str]:
    """Las ventanas que el rango llegó a proyectar, cuando terminó entero: los
    días del rango menos los que se anotaron como fallo.

    Se deriva aquí y no se devuelve en el resumen porque el resumen es el parte
    que se imprime y una lista de 31 fechas dentro de él no aporta nada que
    `ventanas_con_fallo` no diga ya. En el camino de parada no se usa: ahí la
    lista exacta viaja en la excepción."""
    con_fallo = set(resumen["ventanas_con_fallo"])
    return [d.isoformat() for d in _dias_del_rango(desde, hasta) if d.isoformat() not in con_fallo]


def _main() -> None:
    """Punto de entrada. Un script, no un CLI: sin argparse, sin opciones.

        python -m boe_agent.comandos.proyeccion_boe AAAA-MM-DD
        python -m boe_agent.comandos.proyeccion_boe AAAA-MM-DD AAAA-MM-DD

    Los argumentos se validan **antes** de conectar, para que un uso incorrecto
    salga con un mensaje de ayuda sin haber tocado la base."""
    if len(sys.argv) not in (2, 3):
        print("uso: python -m boe_agent.comandos.proyeccion_boe AAAA-MM-DD "
              "[AAAA-MM-DD]",
              file=sys.stderr)
        raise SystemExit(2)
    if len(sys.argv) == 3:
        desde = date.fromisoformat(sys.argv[1])
        hasta = date.fromisoformat(sys.argv[2])

    conn = conectar()
    try:
        aplicar(conn, DIRECTORIO_POR_DEFECTO)
        # Los dos caminos leen la cuarentena **con la conexión viva** y sólo
        # después imprimen y salen: el `finally` cierra, incluido el camino del
        # `SystemExit`. La unidad 8 ya pagó este defecto una vez -- leía las
        # cuarentenas después del `finally` y reventaba con "the connection is
        # closed", pero sólo cuando había alguna, que es el camino que un día
        # en verde no recorre nunca.
        if len(sys.argv) == 2:
            _main_una_ventana(conn, sys.argv[1])
        else:
            _main_un_rango(conn, desde, hasta)
    finally:
        conn.close()


if __name__ == "__main__":
    _main()
