"""El conductor del BOE: L0 de documentos (`l0_documentos`) -> L1 (`contrato`).

Capa `comandos/`. **No sale a la red, nunca**: ni el módulo ni ninguna función
suya recibe un `Cliente`, y ni siquiera de forma transitiva importa `httpx`.

Invariantes:
- Tres destinos y ninguno se confunde: una formalización da contratos, una
  licitación no da nada y **no es un defecto**, y lo que adjudica y no se
  entiende va a cuarentena con sus coordenadas L0. Eso incluye el anuncio
  con un lote que la base rechaza (`ContratoIncoherente`): sus otros lotes se
  escriben, el anuncio se anota una vez y la ventana sigue.
- La población de todas las guardas son las **formalizaciones**, no los
  anuncios: meter licitaciones en el denominador diluiría la tasa con la mitad
  del día que nunca puede fallar.
- Una ventana vacía es un error: "ese día no tuvo contratos" y "ese día no se
  ha recogido" son afirmaciones distintas. Salvo cuando la fuente dice por qué
  está vacía (B11): si la última observación del día en `observaciones_boe` es
  `sin_edicion` o `sin_5a`, el día está vacío por la fuente, que no es un fallo
  (`VentanaVaciaPorLaFuente`); con cualquier otra, o ninguna, sigue siendo
  `VentanaSinDocumentos`.
- Cada ventana confirma por su cuenta, y reproyectar es idempotente: lo que ya
  está sale `sin_cambios` sin emitir una escritura.
- Un contrato vigente por anuncio, lote y adjudicatario (S9c): un anuncio
  con una clave de adjudicatario repetida en un lote va entero a cuarentena
  sin escribir nada, y lo que una lectura nueva ya no trae se cierra lote a
  lote.

Spec: `docs/superpowers/specs/2026-09-17-unidad-9-boe-barrido-design.md`.
"""

from __future__ import annotations

import logging
import sys
from collections.abc import Callable
from datetime import date
from typing import NamedTuple, NoReturn

# Un auxiliar puro de `comandos.proyeccion`, privado: se importa en vez de copiarse, porque dos
# copias de la regla que deja el mensaje de un fallo fuera de un evento divergen (el mismo trato
# que `barrido_boe` da a los de `barrido`). Importar `proyeccion` no carga `httpx`.
from boe_agent.comandos.proyeccion import _campos_del_evento
from boe_agent.db import contratos as db_contratos
from boe_agent.db import documentos_integros as docs
from boe_agent.db import observaciones_boe
from boe_agent.db.escritura import abrir
from boe_agent.dominio.calendario import dias_del_rango, describir
from boe_agent.dominio.errores import ErrorIngesta
from boe_agent.parseo import anuncios
from boe_agent.parseo.concesiones import PersonaFisicaEnL1

#: Los eventos `proyeccion.*` con `fuente` boe (diseño 2026-10-20-registro), más
#: `proyeccion.vacia`: un día que el BOE dejó vacío no es un fallo.
log = logging.getLogger("boe_agent.comandos.proyeccion_boe")  # no `__name__`: bajo `python -m` vale `__main__`

#: Hasta dónde se copia el mensaje de un fallo de ventana en su evento, el mismo
#: tope que `proyeccion.LARGO_DEL_ERROR`.
LARGO_DEL_ERROR = 400

#: La cuota de cuarentena de RANGO del BOE: perder una de cada cuatro
#: formalizaciones de lo que el rango ha llegado a leer ya no es anomalía de la
#: fuente. **Intención declarada, no derivada**: el corpus medido admite una tasa
#: real de hasta el 9,81 %, así que esta guarda informa y no certifica (spec §5.2).
UMBRAL_CUARENTENA_RANGO_BOE = 0.25

#: El primer suelo: ventanas confirmadas para que la cuota diga algo que la guarda
#: de día no diga ya -- un rango de una ventana es una ventana y ya tiene juez.
#: Además, el día más flojo del BOE trae un anuncio, y sobre denominador 1 una
#: tasa sólo vale 0 % o 100 %. Hueco: 31 corridas de un día no llegan a la cuota.
MINIMO_DE_VENTANAS_PARA_JUZGAR_EL_RANGO = 2

#: El segundo suelo: el denominador donde las dos guardas dejan de solaparse. A 1,
#: la única forma de pasar del 25 % es `1 de 1`, y eso es un día entero en
#: cuarentena que la guarda de día ya para sin suelo. No es significación
#: estadística: sobre decenas por día no la hay, y decirlo sería pedir prestada la cifra de BDNS.
MINIMO_DE_FORMALIZACIONES_PARA_JUZGAR_EL_RANGO = 2

#: El nombre de la población de la guarda de día, literal y en el mensaje: toda
#: cifra publicada lleva su denominador. **Formalizaciones, no anuncios**: las
#: licitaciones no adjudican y no pueden ir a cuarentena.
POBLACION_CUARENTENA_DIA = "formalizaciones que L0 sostuvo para la ventana"

#: El nombre de la población de `UMBRAL_CUARENTENA_RANGO_BOE`. **No es la del día
#: y por eso no comparte constante**: el denominador de rango suma sólo las
#: ventanas que se llegaron a proyectar; una que falló no leyó nada. Lleva dentro
#: cuántas son (`{ventanas}`), o el nombre sólo se podría comprobar consigo mismo.
POBLACION_CUARENTENA_RANGO_BOE = (
    "formalizaciones que L0 sostuvo para las {ventanas} ventana(s) del rango "
    "que se llegaron a proyectar"
)


#: El invariante de la cuarentena de un anuncio cuyo lote rechaza la base. Es
#: el cuarto valor del conjunto cerrado de `contrato_cuarentena_invariante_conocido`
#: (`0028`); los otros tres los pone el parser.
INVARIANTE_CONTRATO_INCOHERENTE = "contrato_incoherente"

#: El invariante de un anuncio con una clave de adjudicatario repetida en un
#: lote (S9c, diseño §2.1). No es un valor nuevo del conjunto cerrado: es el
#: que el parser ya pone cuando no sabe decir quiénes son los adjudicatarios,
#: y dos filas con la misma clave en un lote es eso mismo.
INVARIANTE_CLAVE_REPETIDA = "sin_adjudicatarios"


class VentanaSinDocumentos(ErrorIngesta):
    """No hay nada de ese día en L0 y la fuente no ha dicho por qué: el día no
    se ha recogido, su último intento falló, o su última observación dice que
    hubo anuncios y L0 la contradice. Recógelo antes de proyectarlo."""


#: Los desenlaces de `observaciones_boe` que dicen por qué un día no tiene
#: anuncios, y la frase que lo explica. Son los dos de un día que la fuente
#: dejó vacío: sin sumario, o con sumario y sin sección 5A (`0011`).
#:
#: Por qué sólo éstos: `completo` e `incompleto` dicen que hubo anuncios (L0
#: vacío los contradice) y `fallo` dice que no se supo; ninguno explica un
#: vacío.
DESENLACES_VACIOS_POR_LA_FUENTE = {
    observaciones_boe.DESENLACE_SIN_EDICION: "el BOE no publicó sumario ese día",
    observaciones_boe.DESENLACE_SIN_5A: "el sumario de ese día no trae la sección 5A",
}


class VentanaVaciaPorLaFuente(Exception):
    """L0 no tiene anuncios de ese día y la última observación del BOE dice
    por qué (`DESENLACES_VACIOS_POR_LA_FUENTE`): no hay nada que proyectar.

    Por qué una excepción y no un `Resultado` con ceros: un `Resultado` vacío
    se contaría como una ventana proyectada sin que nadie lo decidiera, que es
    justo el "día con éxito y ningún contrato" que este módulo no admite. Y
    por qué no deriva de `ErrorIngesta`: no es un fallo; un `except
    ErrorIngesta` que lo atrapara lo contaría como uno."""

    def __init__(self, ventana: str, desenlace: str) -> None:
        super().__init__(
            f"{ventana}: 0 anuncios en L0 y la última observación del BOE es {desenlace}"
            f" ({DESENLACES_VACIOS_POR_LA_FUENTE[desenlace]})"
        )
        self.ventana = ventana
        self.desenlace = desenlace


class ParadaDelRango(ErrorIngesta):
    """Lo común a las dos guardas que **paran la corrida**: no describen un
    día que salió mal, describen el final de la corrida.

    **Ninguna de las dos deshace nada.** `proyectar_ventana` confirma cada
    contrato y cada cuarentena según los escribe, así que lo ya confirmado sigue
    escrito, con su cuarentena, que es el camino de vuelta desde L0. Lo único
    que hacen al saltar es dejar de escribir más. Llevan en atributos, y no sólo
    en el texto, lo que hace falta para reanudar: `proyectadas`, `con_fallo` y
    `sin_intentar`, las tres listas exactas.

    Llevan también `parciales` (S9e): cuántas de las cuarentenas que midieron
    tenían lotes escritos. La de día **no** las cuenta como día entero y la de
    rango **sí** las cuenta como pérdida; las dos dejan constancia de la cifra.

    Por qué una clase base y no dos excepciones sueltas: `_main` tiene que
    tratarlas igual en todo menos en la frase -- las dos rotulan el parte, las
    dos salen con código distinto de cero y las dos tienen que distinguir los
    dos desenlaces.
    """

    #: Los dos rótulos: una corrida que se paró en la ventana 2 de 31 y una que se
    #: intentó entera necesitan cosas distintas del operador. Cada subclase los
    #: redefine con su frase.
    ROTULO_PARCIAL = "resumen PARCIAL (la corrida se paró, el rango NO está completo)"
    ROTULO_ENTERO = "resumen COMPLETO PERO SUCIO (el rango se intentó entero)"

    def __init__(
        self,
        mensaje: str,
        *,
        formalizaciones: int,
        cuarentenados: int,
        parciales: int = 0,
        proyectadas: tuple[str, ...],
        sin_intentar: tuple[str, ...],
        con_fallo: tuple[str, ...],
    ) -> None:
        super().__init__(mensaje)
        self.formalizaciones = formalizaciones
        self.cuarentenados = cuarentenados
        #: Cuántos de `cuarentenados` tenían algún lote escrito o ya vigente en esa pasada
        #: (S9e): un subconjunto suyo, guardado para que quien capture la parada
        #: no tenga que volver a leerlo del texto.
        self.parciales = parciales
        self.proyectadas = proyectadas
        self.sin_intentar = sin_intentar
        self.con_fallo = con_fallo
        #: **El rango se intentó entero**: la guarda saltó sin que quedara ninguna
        #: ventana por intentar. Derivado de `sin_intentar` aquí, y no recibido, para
        #: que no puedan discrepar.
        self.rango_intentado_entero: bool = not sin_intentar
        #: El parte parcial, que sólo `proyectar` puede componer. `None` cuando la
        #: guarda se llama suelta (los tests de aritmética): sin valor por defecto
        #: esto es un `AttributeError` en el camino de salida de una corrida parada.
        self.resumen: dict | None = None

    def rotulo(self) -> str:
        """El rótulo del parte, según el desenlace. Confundirlos manda al
        operador a buscar una ventana que no existe."""
        return self.ROTULO_ENTERO if self.rango_intentado_entero else self.ROTULO_PARCIAL


class DiaEnteroEnCuarentena(ParadaDelRango):
    """Un día se fue **entero** a cuarentena: todas sus formalizaciones, sin
    que ninguna llegara a `contrato`. **La corrida se para.**

    **Sólo cuentan las cuarentenas enteras** (S9e): un anuncio con algún lote
    escrito y otro rechazado (`Resultado.parciales`) está en cuarentena, pero
    una parte de él sí llegó a `contrato`, así que no es "ninguna llegó". La
    guarda salta cuando `cuarentenados - parciales == formalizaciones`. Por qué
    no contarlas: un lote suelto rechazado en un día de un solo anuncio pararía
    una corrida de año entero, y esa pérdida ya la mide la cuota de rango, que
    sí cuenta todas las cuarentenas.

    **No lleva suelo de denominador ninguno.** `sin_adjudicacion` no entra: un
    día que sólo publicó licitaciones tiene cero formalizaciones y aquí no se
    juzga -- ese cero es el del día sin adjudicaciones, no el del día roto.

    Por qué no se puede fundir con la cuota de rango: aquélla juzga el acumulado
    y se diluye -- un día entero perdido entre treinta limpios de 15
    formalizaciones son 15 de 450 = 3,33 %, muy por debajo del 25 %. Y no lleva
    suelo porque un día del BOE puede traer una sola formalización, y ponerlo
    sería escribir "a partir de tantas nos importa" sin tener tal cifra."""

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

    **Dos desenlaces, y no se rotulan igual** (`rango_intentado_entero`): con
    ventanas por intentar la corrida se paró a mitad y se reanuda por la primera
    sin intentar; sin ninguna, el rango se intentó entero y termina por encima
    de la cuota, y lo que hay que mirar es la tasa.

    Por qué existe: `DiaEnteroEnCuarentena` juzga cada día por separado, así que
    un mes entero perdiendo la mitad de cada día pasa día a día. Los dos suelos
    y el umbral son **intención declarada** y cada uno dice por qué en su propia
    constante."""

    ROTULO_PARCIAL = (
        "resumen PARCIAL (la corrida se paró por la cuota de rango, el rango "
        "NO está completo)"
    )
    ROTULO_ENTERO = (
        "resumen COMPLETO PERO POR ENCIMA DE LA CUOTA (el rango se intentó "
        "entero; no se paró a mitad, pero no está limpio)"
    )


#: La restricción vinculante del propietario, nombrada por **tipo** y no sostenida
#: por dónde está escrito el `except`: `PersonaFisicaEnL1` aborta en crudo y nunca
#: se cuarentena, porque una fila en cuarentena sigue siendo persistencia. Hoy
#: ningún camino del BOE la lanza; está aquí para el día en que alguna lo haga.
_BUGS_QUE_NO_SE_ANOTAN = (PersonaFisicaEnL1,)

#: Las dos paradas de corrida, que no se anotan **por otro motivo**: no describen
#: un día, describen el final de la corrida. Van en una tupla y no sostenidas por
#: la colocación de la llamada, que deja la propiedad a merced de un movimiento.
_PARADAS_DE_CORRIDA_QUE_NO_SE_ANOTAN = (ParadaDelRango,)

#: Todo lo que sube en crudo desde una ventana y se lleva la corrida por delante,
#: por los dos motivos distintos de las dos tuplas de arriba.
_NO_SE_ANOTA = _BUGS_QUE_NO_SE_ANOTAN + _PARADAS_DE_CORRIDA_QUE_NO_SE_ANOTAN

#: Lo que sí se anota como fallo de una ventana y deja seguir el rango, y es una
#: **lista blanca**: un `ErrorIngesta` que todavía no existe aborta por defecto en
#: vez de contarse como "día procesado". `VentanaSinDocumentos` es un agujero de
#: cobertura --un día sin recoger, o cuyo último intento falló-- y es lo único
#: que queda aquí. Los domingos sin edición y los días sin 5A ya no: son
#: `VentanaVaciaPorLaFuente` (B11), que no es un fallo y no está en esta lista. `ContratoIncoherente` (una CHECK que puede violar **la
#: fuente**) ya no escapa de una ventana: `proyectar_ventana` la atrapa por
#: anuncio y lo pone en cuarentena (S9b), de modo que un lote rechazado no
#: cuesta la ventana entera ni la deja como un fallo sin cuarentena que nombrar.
_FALLOS_DE_VENTANA = (VentanaSinDocumentos,)


class Resultado(NamedTuple):
    """Lo que le pasó a una ventana al proyectarla.

    `resueltas` no es un destino más: cuántas filas de `contrato_cuarentena`
    **pendientes al empezar esta pasada** han quedado cerradas porque esta misma
    pasada escribió sus contratos, o leyó una modalidad que dice que el anuncio
    no adjudica (`anuncios.MODALIDADES_SIN_ADJUDICACION`, RV-2), después de
    cerrar sus contratos (R-9). Cuenta
    filas y no anuncios, al revés que `cuarentena_pendiente`: un anuncio con
    dos filas pendientes (dos versiones del parser que no lo entendieron) sale
    como dos resueltas.

    `reabiertas` es su inverso y **es un subconjunto de `cuarentenados`**, no un
    destino aparte: de los anuncios que hoy van a cuarentena, cuántos ya se
    habían dado por resueltos alguna vez.

    `parciales` es otro subconjunto de `cuarentenados` (S9e): de los anuncios
    que hoy van a cuarentena **por el camino del lote que la base rechaza**,
    cuántos tenían **algún lote escrito o ya vigente sin cambios** en esta
    pasada: cuenta cada lote que `guardar_contrato` devuelve sin lanzar, también
    el que sale `sin_cambios`, así que una segunda pasada sobre la misma ventana
    mantiene el anuncio como parcial. Por qué: lo que importa es que el anuncio
    tenga contrato vigente, no que esta pasada lo haya tocado. Se cuenta por
    anuncio desde esos lotes, nunca porque la lista de rechazados no esté
    vacía: un anuncio con todos sus lotes rechazados está en cuarentena y no es
    parcial, y una cuarentena del parser o de clave repetida nunca lo es. Por
    qué se publica: la guarda de día no los cuenta como día entero y sin esta
    cifra el parte no distinguiría un día perdido de un día con un lote suelto
    perdido.

    Por qué se publican los tres: `resueltas` es lo que prueba que reprocesar
    funciona, y sin él el parte seguiría nombrando lo ya arreglado. "Se ha roto
    algo nuevo" y "se ha vuelto a romper lo que dábamos por arreglado" son dos
    frases distintas, y sólo una dice que una corrección no aguantó.

    `reparseados` es, como `sin_cambios`, un subconjunto de `contratos`: los
    que se re-escribieron porque cambió el parser y no la fuente -- los bytes
    de L0 que los produjeron ya estaban cuando se escribió su versión viva
    (`db/contratos.py::guardar_contrato`). Sin él, subir `PARSER_VERSION` se
    leería en el parte como treinta correcciones del BOE (S6b).

    `retirados` no es un subconjunto de `contratos`: son filas vigentes que
    esta pasada **cerró** porque la lectura del anuncio ya no las trae
    (`db/contratos.py::cerrar_ausentes`, S9c), también todas las de un anuncio
    que hoy se lee como uno que no adjudica (R-9). `sustituidos` es un
    subconjunto de `retirados`: los de un lote en el que la misma pasada
    escribió una clave nueva -- un adjudicatario que cambió por otro, o el
    mismo con otra clave. Por qué se separan: "el BOE quitó un adjudicatario"
    y "el BOE puso otro en su lugar" son dos correcciones distintas, y sólo
    la primera deja un lote con menos adjudicatarios."""

    ventana: str
    documentos: int
    formalizaciones: int
    sin_adjudicacion: int
    contratos: int
    sin_cambios: int
    cuarentenados: int
    resueltas: int = 0
    reabiertas: int = 0
    parciales: int = 0
    reparseados: int = 0
    retirados: int = 0
    sustituidos: int = 0


def _claves_repetidas(claves: list[tuple[str | None, str]]) -> list[tuple[str | None, str]]:
    """Los `(lote, clave)` que aparecen más de una vez, en el orden de su
    primera aparición. Puro.

    Por qué: dos filas con la misma clave en un lote se cerrarían la una a la
    otra en cada corrida (`guardar_contrato` encuentra la otra como su versión
    viva), que es justo el baile que S9c arregla."""
    vistas: set[tuple[str | None, str]] = set()
    repetidas: list[tuple[str | None, str]] = []
    for par in claves:
        if par in vistas and par not in repetidas:
            repetidas.append(par)
        vistas.add(par)
    return repetidas


def _contar_reabierta(desenlace: str) -> int:
    """1 si el desenlace dice que una fila ya resuelta se ha vuelto a romper,
    0 si es uno de los otros dos conocidos. Un valor desconocido lanza
    `AssertionError`.

    Por qué no se ignora ni se cuenta como cero: contarlo sería afirmar que se
    sabe qué pasó con ese anuncio. Misma guarda que
    `proyeccion._contar_reabierta`."""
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
    """Proyecta a L1 todos los anuncios de una ventana ya recogida. Lanza
    `VentanaSinDocumentos` si L0 no tiene nada de ese día.

    Transacción: commitea por dentro, por contrato y por cuarentena
    (`db/contratos.py`). No sale a la red.

    Idempotente: lo que ya está sale `sin_cambios` sin emitir una escritura, y
    una cuarentena que sigue rota sobre la misma observación y el mismo parser
    no añade fila -- lo fija el grano de `contrato_cuarentena`, que
    `db/contratos.py::poner_en_cuarentena` nombra en su `ON CONFLICT`. Lo que
    **no** es idempotente, y por eso se cuenta: un anuncio que se dio por
    resuelto y hoy vuelve a romperse reabre su fila y suma en `reabiertas`.

    Por qué importa: es lo que permite volver a correr un rango entero sin
    pensarlo, porque proyectar cuesta cero peticiones.

    **Un lote que la base rechaza (`ContratoIncoherente`) no termina la
    ventana**: se escriben los demás lotes del anuncio, el anuncio va **una**
    vez a cuarentena con `invariante = 'contrato_incoherente'` y el `detalle`
    nombra cada lote y su restricción, cuenta en `cuarentenados` y no se da por
    resuelto en esta pasada. Si además tiene algún lote escrito o ya vigente
    sin cambios en esta pasada, cuenta también en `parciales` (S9e). Por qué no
    lanzar: lanzar dejaba sin proyectar el resto de la ventana y, en el rango,
    la anotaba como fallo sin ninguna fila de cuarentena que dijera cuál era el
    anuncio.

    **El grano es anuncio, lote y adjudicatario** (S9c, diseño §2.1), y de ahí
    dos pasos más por anuncio:

    - **antes de escribir**, las claves leídas tienen que ser únicas por lote;
      si no, el anuncio entero va a cuarentena (`sin_adjudicatarios`, con la
      clave repetida en el `detalle`) y no se escribe ni se cierra nada. Por
      qué: dos filas con una clave se pisarían en cada corrida;
    - **después de escribir**, `cerrar_ausentes` cierra lo vigente que la
      lectura ya no trae, lote a lote, sin tocar un lote con una fila
      rechazada. Cuenta en `retirados`, y en `sustituidos` si su lote recibió
      en esta pasada una clave nueva. El camino de la cuarentena del parser
      no cierra nada: un anuncio que no se entiende no dice qué falta. Un
      anuncio cuya modalidad dice que no adjudica
      (`anuncios.MODALIDADES_SIN_ADJUDICACION`) sí lo dice, todo: no trae
      ningún lote, así que `cerrar_ausentes` cierra todo lo vigente suyo y
      cuenta en `retirados` (R-9). Una modalidad que falta, vacía o
      desconocida no cierra nada, y `Otros` tampoco."""
    filas = docs.anuncios_de(conn, ventana)
    if not filas:
        _por_que_esta_vacia(conn, ventana)

    # Lo pendiente **antes** de tocar nada: sin esta foto previa, cerrar una
    # cuarentena exigiría un UPDATE por cada anuncio escrito -- 46 sentencias
    # por día limpio contra una tabla que casi siempre está vacía--, y el
    # camino sin cambios dejaría de ser de cero escrituras.
    pendientes_al_empezar = {
        documento_id for documento_id, _, _ in db_contratos.cuarentena_pendiente(conn, ventana)
    }

    formalizaciones = sin_adjudicacion = escritos = sin_cambios = cuarentenados = 0
    resueltas = reabiertas = parciales = reparseados = retirados = sustituidos = 0
    for documento_id, contenido, source_url, fetched_at in filas:
        try:
            salida = anuncios.parsear(contenido, documento_id)
        except anuncios.NoEsUnaFormalizacion as senal:
            sin_adjudicacion += 1
            if not senal.dice_que_no_adjudica:
                # Sin etiqueta de modalidad, vacía, `Otros` (el cajón de sastre)
                # o una que no conocemos: la lectura no se entiende como
                # formalización, pero no dice que el anuncio no adjudique.
                # Cerrar por ella sería tomar un documento que no dice nada
                # por uno que dice "nada".
                continue
            # R-9: la lectura de hoy dice que el anuncio no adjudica (una
            # observación nueva con otros bytes, o un parser que lo lee
            # mejor), así que no trae ningún lote y lo vigente se cierra, como
            # un lote que la lectura ya no trae (S9c). Lee antes de escribir:
            # una licitación sin contratos no manda ninguna escritura.
            retirados += len(db_contratos.cerrar_ausentes(conn, documento_id, []))
            # RV-2: una fila pendiente decía "esta formalización no se
            # entiende", y ya no hay formalización. Sólo lo pendiente al
            # empezar, como en el camino escrito: una licitación sin fila no
            # cuesta ni una sentencia.
            if documento_id in pendientes_al_empezar:
                resueltas += db_contratos.marcar_cuarentena_resuelta(
                    conn, ventana=ventana, documento_id=documento_id
                )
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

        claves = db_contratos.claves(conn, salida)
        repetidas = _claves_repetidas(claves)
        if repetidas:
            # Nada escrito y nada cerrado: con dos filas de una clave no se
            # sabe cuál es la buena, y escribir una de las dos sería elegir.
            desenlace = db_contratos.poner_en_cuarentena(
                conn,
                anuncios.ContratoEnCuarentena(
                    documento_id, INVARIANTE_CLAVE_REPETIDA,
                    "; ".join(
                        f"lote {lote or 'sin número'}: clave de adjudicatario "
                        f"repetida {clave!r}"
                        for lote, clave in repetidas
                    ),
                    None,
                ),
                fuente=docs.FUENTE_BOE, endpoint=docs.ENDPOINT_ANUNCIO,
                ventana=ventana, fetched_at=fetched_at,
            )
            cuarentenados += 1
            reabiertas += _contar_reabierta(desenlace)
            continue

        rechazados: list[db_contratos.ContratoIncoherente] = []
        lotes_con_clave_nueva: set[str | None] = set()
        # Los lotes de **este** anuncio que `guardar_contrato` escribió (o dio por
        # ya escritos): `escritos` es de la ventana entera y no sirve para saber
        # si el anuncio es parcial.
        lotes_escritos_del_anuncio = 0
        for contrato in salida:
            try:
                estado = db_contratos.guardar_contrato(
                    conn, contrato, source_url=source_url, fetched_at=fetched_at
                )
            except db_contratos.ContratoIncoherente as exc:
                # `guardar_contrato` ya deshizo ese lote: la conexión sirve y
                # los demás lotes se escriben igual, cada uno en su commit.
                rechazados.append(exc)
                continue
            escritos += 1
            lotes_escritos_del_anuncio += 1
            if estado == db_contratos.CONTRATO_SIN_CAMBIOS:
                sin_cambios += 1
            elif estado == db_contratos.CONTRATO_REPARSEADO:
                reparseados += 1
            elif estado == db_contratos.CONTRATO_NUEVO:
                lotes_con_clave_nueva.add(contrato.lote)

        # También con lotes rechazados: el rechazo deja intacto su lote, no
        # los demás del anuncio.
        cerrados = db_contratos.cerrar_ausentes(
            conn, documento_id, claves,
            lotes_rechazados=[exc.lote for exc in rechazados],
        )
        retirados += len(cerrados)
        sustituidos += sum(1 for lote, _ in cerrados if lote in lotes_con_clave_nueva)

        if rechazados:
            # Una sola fila por anuncio, aunque sean varios los lotes: el grano
            # de la cuarentena del BOE es el documento entero. `parcial` es
            # `None`: no hay nada que rescatar que L1 no tenga ya escrito.
            desenlace = db_contratos.poner_en_cuarentena(
                conn,
                anuncios.ContratoEnCuarentena(
                    documento_id, INVARIANTE_CONTRATO_INCOHERENTE,
                    "; ".join(
                        f"lote {exc.lote or 'sin número'}: {exc.restriccion}" for exc in rechazados
                    ),
                    None,
                ),
                fuente=docs.FUENTE_BOE, endpoint=docs.ENDPOINT_ANUNCIO,
                ventana=ventana, fetched_at=fetched_at,
            )
            cuarentenados += 1
            reabiertas += _contar_reabierta(desenlace)
            # Parcial sólo si algún lote llegó a escribirse: con todos
            # rechazados el anuncio es una cuarentena entera.
            if lotes_escritos_del_anuncio:
                parciales += 1
            # Sin el paso de abajo a propósito: escribir los lotes buenos no es
            # haber arreglado el anuncio, y la fila pendiente que tuviera sigue
            # diciendo algo cierto.
            continue

        # Sólo si esta pasada lo ha escrito de verdad, y sólo si había algo que
        # cerrar. Nunca porque el `documento_id` esté vigente: ese proxy es el
        # que en BDNS se midió mintiendo, y aquí no hace falta porque el grano
        # de la cuarentena del BOE **es** el documento entero.
        if documento_id in pendientes_al_empezar:
            resueltas += db_contratos.marcar_cuarentena_resuelta(
                conn, ventana=ventana, documento_id=documento_id
            )

    return Resultado(
        ventana, len(filas), formalizaciones, sin_adjudicacion,
        escritos, sin_cambios, cuarentenados, resueltas, reabiertas, parciales,
        reparseados, retirados, sustituidos,
    )


def _por_que_esta_vacia(conn, ventana: str) -> NoReturn:
    """Lanza `VentanaVaciaPorLaFuente` si la ÚLTIMA observación de `ventana`
    explica el vacío (`DESENLACES_VACIOS_POR_LA_FUENTE`), y
    `VentanaSinDocumentos` si no, nombrando esa observación. Sólo lee.

    Por qué la última: un día puede haberse intentado varias veces, y lo que
    vale es lo último que se supo de él (`observaciones_boe.ultima_observacion`);
    un domingo que primero falló por la red y después se vio sin sumario está
    vacío, y uno visto sin sumario y después fallido ya no se sabe."""
    ultima = observaciones_boe.ultima_observacion(conn, ventana=ventana)
    desenlace = None if ultima is None else ultima["desenlace"]
    if desenlace in DESENLACES_VACIOS_POR_LA_FUENTE:
        raise VentanaVaciaPorLaFuente(ventana, desenlace)
    if desenlace is None:
        observacion = "el día no tiene ninguna observación del BOE"
    else:
        observacion = f"la última observación del BOE es {desenlace!r}"
        if desenlace in (observaciones_boe.DESENLACE_COMPLETO,
                         observaciones_boe.DESENLACE_INCOMPLETO):
            observacion += ", que dice que hubo anuncios: L0 contradice su propia observación"
    raise VentanaSinDocumentos(
        f"{ventana}: no hay anuncios en l0_documentos y {observacion}. "
        f"Recógelo primero con `recogida_boe {ventana}`."
    )


def _verificar_el_dia_no_se_fue_entero_a_cuarentena(
    *,
    ventana: str,
    formalizaciones: int,
    cuarentenados: int,
    parciales: int = 0,
    proyectadas: tuple[str, ...] = (),
    sin_intentar: tuple[str, ...] = (),
    con_fallo: tuple[str, ...] = (),
) -> None:
    """Para la corrida si **todas** las formalizaciones de `ventana` acabaron en
    cuarentena **entera**, sin que ningún lote de ninguna llegara a `contrato`.
    Lanza `DiaEnteroEnCuarentena`. No toca la base.

    `parciales` son los `cuarentenados` que tenían lotes escritos (S9e) y no
    cuentan: salta cuando `cuarentenados - parciales == formalizaciones`. Por
    defecto 0, así que toda llamada anterior a S9e sigue valiendo. Por qué no
    cuentan: un día con algún lote escrito no es un día "sin contratos", y sin
    esto un solo lote rechazado en un día de un anuncio pararía el año entero.

    `formalizaciones == 0` no se juzga: ese cero es el del día que sólo publicó
    licitaciones, no el del día roto.

    Por qué esa rama: sin ella, un día de sólo licitaciones --que es legítimo y
    frecuente-- pararía el mes. Y es pura porque el riesgo de una guarda está en
    los bordes a los que no llega población, y eso se prueba sin Postgres."""
    if formalizaciones == 0:
        return
    if cuarentenados - parciales < formalizaciones:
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
        parciales=parciales,
        proyectadas=proyectadas,
        sin_intentar=sin_intentar,
        con_fallo=con_fallo,
    )


def _verificar_cuota_de_cuarentena_del_rango(
    *,
    formalizaciones: int,
    cuarentenados: int,
    parciales: int = 0,
    proyectadas: tuple[str, ...],
    sin_intentar: tuple[str, ...] = (),
    con_fallo: tuple[str, ...] = (),
) -> None:
    """Para la corrida si el rango lleva en cuarentena más de
    `UMBRAL_CUARENTENA_RANGO_BOE` de las formalizaciones que ha llegado a leer.
    Lanza `CuotaDeCuarentenaDeRangoExcedida`. No toca la base ni el resumen.

    Los dos números son **acumulados del rango**, no de una ventana:
    `formalizaciones` sólo suma las ventanas de `proyectadas` --una que falló no
    leyó nada y no aporta denominador-- y `cuarentenados` es el mismo numerador
    que publica el resumen. Los **dos suelos** son dos decisiones distintas,
    cada una con su constante: `MINIMO_DE_VENTANAS_PARA_JUZGAR_EL_RANGO` (esto
    es un rango o es una ventana con otro nombre) y
    `MINIMO_DE_FORMALIZACIONES_PARA_JUZGAR_EL_RANGO` (el denominador da para
    decir algo que la guarda de día no diga ya).

    **Cuenta todas las cuarentenas, también las parciales** (S9e): `parciales`
    no se resta del numerador, sólo se nombra en el mensaje (*"P de ellas con
    lotes escritos"*, cuando P > 0) y se guarda en la excepción. Por qué: un
    lote que no se guarda es una pérdida aunque el resto del anuncio sí esté, y
    el rango es donde se ve un rechazo sistemático, que ningún día suelto
    enseña.

    Por qué es pura, con todo por parámetro: el umbral, los suelos y sus bordes
    se prueban así a escalas que ninguna base de tests va a sostener."""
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
        f"en cuarentena ({cuarentenados / formalizaciones:.3%})"
        f"{_de_ellas_con_lotes_escritos(parciales)}, por encima de "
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
        parciales=parciales,
        proyectadas=proyectadas,
        sin_intentar=sin_intentar,
        con_fallo=con_fallo,
    )


def _de_ellas_con_lotes_escritos(parciales: int) -> str:
    """`", P de ellas con lotes escritos"` cuando hay alguna, y nada cuando no.
    Una sola redacción para el mensaje de la cuota y la línea del final del
    rango, para que no diverjan.

    Por qué calla con 0: un rango sin anuncios parciales no tiene nada que
    aclarar, y "0 de ellas con lotes escritos" sólo añadiría ruido a la frase
    que ya existía."""
    return f", {parciales} de ellas con lotes escritos" if parciales else ""


def _frase_de_reanudacion(
    proyectadas: tuple[str, ...],
    sin_intentar: tuple[str, ...],
    con_fallo: tuple[str, ...],
) -> str:
    """La frase del mensaje con lo que el operador necesita para reanudar, y
    **los dos desenlaces separados**.

    Por qué: `sin_intentar` es siempre la cola contigua del rango, así que su
    primera y su última lo describen entero. Las que fallaron se nombran porque
    no están proyectadas y el rango tampoco está completo por ese lado."""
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
    "parciales": 0,
    "reparseados": 0,
    "retirados": 0,
    "sustituidos": 0,
    "fallos": 0,
    "ventanas_con_fallo": [],
    "motivos_de_fallo": {},
    "vacias_por_la_fuente": {},
}


def _parte_parcial(resumen: dict) -> dict:
    """Una **instantánea** del resumen acumulado, para que viaje con la
    excepción que para la corrida.

    `ventanas_con_fallo`, `motivos_de_fallo` y `vacias_por_la_fuente` se copian
    aparte porque `dict()` es superficial y son las tres únicas mutables del
    resumen.

    Por qué instantánea y no el diccionario vivo: un parte ya emitido no puede
    cambiar porque alguien siga escribiendo en el resumen."""
    parte = dict(resumen)
    parte["ventanas_con_fallo"] = list(resumen["ventanas_con_fallo"])
    parte["motivos_de_fallo"] = dict(resumen["motivos_de_fallo"])
    parte["vacias_por_la_fuente"] = dict(resumen["vacias_por_la_fuente"])
    return parte


def proyectar(
    conn,
    desde: date,
    hasta: date,
    *,
    al_completar: Callable[[Resultado], None] | None = None,
) -> dict:
    """Proyecta `[desde, hasta]` ventana a ventana y devuelve el resumen.

    Transacción: cada ventana confirma por su cuenta, así que una parada a mitad
    deja escrito lo que llegó a proyectarse, que es lo que hace posible
    reanudar. No sale a la red.

    Un error de `_FALLOS_DE_VENTANA` se anota como `fallo` de esa ventana y el
    rango sigue; `motivos_de_fallo` del resumen dice la causa de cada una
    (`ventana` -> `Clase: mensaje`, cortada a `LARGO_DEL_ERROR`). Una `VentanaVaciaPorLaFuente` (B11) no es un fallo: se anota en
    `vacias_por_la_fuente` (día -> desenlace), no cuenta en `ventanas` ni aporta
    denominador, y el rango sigue. Lo de `_NO_SE_ANOTA` sube en crudo. **Las dos guardas que paran
    se evalúan después de CADA ventana**, y la de día va **antes** que la de
    rango.

    Por qué: evaluar después de cada ventana es evaluar cada **prefijo**, y el
    rango entero es uno de ellos, así que detecta todo lo que detectaría una
    evaluación al final y además para antes de escribir lo que quedaba -- lo
    único que estas guardas pueden hacer, porque deshacer no pueden. La de día
    habla primero porque no se diluye. El precio, asumido: un mismo conjunto de
    ventanas da veredicto distinto según el orden."""
    resumen = dict(_RESUMEN_CERO)
    resumen["ventanas_con_fallo"] = []
    resumen["motivos_de_fallo"] = {}
    resumen["vacias_por_la_fuente"] = {}
    dias = dias_del_rango(desde, hasta)
    #: Las ventanas que se han **proyectado**, en orden. No es `resumen["ventanas"]`
    #: (un recuento) ni el complementario de `ventanas_con_fallo`: es lo que las dos
    #: guardas necesitan nombrar exactamente cuando paran la corrida.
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
        except VentanaVaciaPorLaFuente as vacia:
            resumen["vacias_por_la_fuente"][ventana] = vacia.desenlace
            log.info("proyeccion.vacia", extra={"campos": {
                "fuente": "boe", "ventana": ventana, "desenlace": vacia.desenlace}})
            continue
        except _FALLOS_DE_VENTANA as exc:
            resumen["fallos"] += 1
            resumen["ventanas_con_fallo"].append(ventana)
            # El motivo, también en el resumen (diseño T1 §2.10). `_FALLOS_DE_VENTANA`
            # no incluye ningún `psycopg.Error`, así que `describir` no copia
            # aquí un mensaje de psycopg.
            resumen["motivos_de_fallo"][ventana] = describir(exc)[:LARGO_DEL_ERROR]
            log.error("proyeccion.ventana_fallida", extra={"campos": {
                "fuente": "boe", "ventana": ventana, "motivo": type(exc).__name__}})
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
        resumen["parciales"] += resultado.parciales
        resumen["reparseados"] += resultado.reparseados
        resumen["retirados"] += resultado.retirados
        resumen["sustituidos"] += resultado.sustituidos
        log.info("proyeccion.ventana",
                 extra={"campos": {"fuente": "boe", **resultado._asdict()}})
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
                parciales=resultado.parciales,
                proyectadas=tuple(proyectadas),
                sin_intentar=sin_intentar,
                con_fallo=tuple(resumen["ventanas_con_fallo"]),
            )
            _verificar_cuota_de_cuarentena_del_rango(
                formalizaciones=resumen["formalizaciones"],
                cuarentenados=resumen["cuarentenados"],
                parciales=resumen["parciales"],
                proyectadas=tuple(proyectadas),
                sin_intentar=sin_intentar,
                con_fallo=tuple(resumen["ventanas_con_fallo"]),
            )
        except ParadaDelRango as parada:
            # El parte parcial viaja con la excepción: es lo que `_main`
            # imprime rotulado, y sin él la única salida de una corrida parada
            # sería la palabra `None`.
            parada.resumen = _parte_parcial(resumen)
            log.error("proyeccion.parada", extra={"campos": {
                "fuente": "boe", "motivo": type(parada).__name__, "ventana": ventana,
                **_campos_del_evento(parada.resumen)}})
            raise

    log.log(logging.WARNING if resumen["fallos"] else logging.INFO, "proyeccion.rango",
            extra={"campos": {"fuente": "boe", "desde": desde.isoformat(),
                              "hasta": hasta.isoformat(),
                              **_campos_del_evento(resumen)}})
    return resumen


def cuarentena_del_rango(conn, ventanas) -> list[tuple[str, str, str, str]]:
    """Cada registro en cuarentena pendiente de `ventanas`, con su ventana, su
    `documento_id` y el invariante que rompió. **La guarda que habla pase lo que
    pase.**

    Transacción: del llamante, sólo lee. No sale a la red.

    Se limita a las ventanas que **esta** corrida llegó a proyectar, y no a todo
    lo pendiente de la base.

    Por qué: un parte que mezclara cuarentenas de días que esta invocación no ha
    mirado diría de ellas que las acaba de producir. Y cada fila guarda
    `(ventana, documento_id, fetched_at)`, las coordenadas exactas de la
    observación de `l0_documentos` que la causó, así que arreglar el parser y
    reproyectar cuesta cero peticiones."""
    parte = []
    for ventana in ventanas:
        for documento_id, invariante, detalle in db_contratos.cuarentena_pendiente(
            conn, ventana
        ):
            parte.append((ventana, documento_id, invariante, detalle))
    return parte


def _informar_la_cuarentena(parte: list[tuple[str, str, str, str]]) -> None:
    """Nombra cada fila en cuarentena por la salida de error.

    Por qué nombrados y no contados: un número suelto no dice cuál mirar."""
    for ventana, documento_id, invariante, detalle in parte:
        print(f"  {ventana} {documento_id}: {invariante} -- {detalle}", file=sys.stderr)


def _informar(resultado: Resultado) -> None:
    """Una línea por ventana, según se proyecta. Escribe en la salida estándar.

    Por qué `reabiertas` va **dentro del paréntesis de `cuarentenados`** y no
    como un quinto número suelto: es un subconjunto suyo, y ponerlos al mismo
    nivel invitaría a sumarlos; `parciales` (S9e) va en el mismo paréntesis por
    lo mismo. `reparseados` va dentro del paréntesis de
    `contratos` por la misma razón: es un subconjunto suyo, y `sustituidos`
    dentro del de `retirados`."""
    print(
        f"{resultado.ventana}: {resultado.documentos} anuncios leídos de L0 -> "
        f"{resultado.formalizaciones} formalizaciones, "
        f"{resultado.sin_adjudicacion} sin adjudicación, "
        f"{resultado.contratos} contratos ({resultado.sin_cambios} sin cambios, "
        f"{resultado.reparseados} reparseados), "
        f"{_retirados(resultado)}, "
        f"{resultado.cuarentenados} en cuarentena "
        f"({resultado.reabiertas} de ellas ya se habían dado por resueltas, "
        f"{resultado.parciales} con lotes escritos), "
        f"{resultado.resueltas} cuarentenas resueltas"
    )


def _retirados(resultado: Resultado) -> str:
    """El trozo del parte que dice cuántos contratos vigentes se cerraron y,
    entre paréntesis, cuántos de ellos por otro adjudicatario. Una sola
    redacción para las dos líneas que lo imprimen, para que no diverjan."""
    return (
        f"{resultado.retirados} retirados "
        f"({resultado.sustituidos} sustituidos por otro adjudicatario)"
    )


def _main_una_ventana(conn, ventana: str) -> None:
    """El camino de una sola ventana: proyecta, informa y sale con
    `SystemExit(1)` ante **cualquier** cuarentena.

    Por qué se queda separado del de rango y no se corre como un rango de un
    día: son contratos distintos con el operador -- en un rango una cuarentena
    suelta es un dato que el mes tiene que poder medir --, y correrlo como rango
    le impondría unos suelos que existen justamente para no juzgar una ventana
    suelta.

    Un día vacío por la fuente (`VentanaVaciaPorLaFuente`, B11) lo dice en una
    línea y sale con 0, como en un rango: no es un fallo."""
    try:
        r = proyectar_ventana(conn, ventana)
    except VentanaVaciaPorLaFuente as vacia:
        log.info("proyeccion.vacia", extra={"campos": {
            "fuente": "boe", "ventana": ventana, "desenlace": vacia.desenlace}})
        print(f"{vacia}: vacío por la fuente, no es un fallo; nada que proyectar")
        return
    log.info("proyeccion.ventana", extra={"campos": {"fuente": "boe", **r._asdict()}})
    # Se leen **antes** del `if` de abajo, y por tanto antes de que `_main`
    # cierre la conexión. Leerlas dentro del `if` revienta con "the connection
    # is closed", pero sólo cuando hay cuarentenas: el camino que un día en
    # verde no recorre nunca.
    pendientes = db_contratos.cuarentena_pendiente(conn, ventana) if r.cuarentenados else []

    print(
        f"{r.ventana}: {r.documentos} anuncios leídos de L0 -> "
        f"{r.formalizaciones} formalizaciones, {r.sin_adjudicacion} sin adjudicación"
    )
    print(
        f"{r.ventana}: {r.contratos} contratos proyectados "
        f"({r.sin_cambios} sin cambios, {r.reparseados} reparseados), "
        f"{_retirados(r)}"
    )
    if r.cuarentenados:
        # Nombrados, no contados: un número suelto no dice cuál mirar.
        print(
            f"{r.ventana}: {r.cuarentenados} de {r.formalizaciones} "
            f"formalizaciones en cuarentena ({r.parciales} con lotes escritos)",
            file=sys.stderr,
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

    Por qué los tres imprimen la cuarentena pendiente de lo que se llegó a
    proyectar (`cuarentena_del_rango`): informar es una guarda, no un
    desenlace."""
    parada: ParadaDelRango | None = None
    try:
        resumen = proyectar(conn, desde, hasta, al_completar=_informar)
        proyectadas = _ventanas_proyectadas(desde, hasta, resumen)
    except ParadaDelRango as excedida:
        parada = excedida
        proyectadas = list(excedida.proyectadas)

    parte_de_cuarentena = cuarentena_del_rango(conn, proyectadas)

    if parada is not None:
        # El parte parcial es el de la excepción (`dict | None`), no `resumen`,
        # que sólo existe cuando `proyectar` terminó.
        print(f"{parada.rotulo()}: {parada.resumen}")
        _informar_la_cuarentena(parte_de_cuarentena)
        raise SystemExit(str(parada))

    print(f"resumen COMPLETO (el rango se intentó entero y ninguna guarda lo paró): {resumen}")
    _informar_la_cuarentena(parte_de_cuarentena)
    if resumen["fallos"]:
        # Invariante 3 en el sitio donde se lee: una ventana que falló no
        # aporta denominador, así que la tasa de cuarentena puede salir 0 % con
        # el rango entero sin proyectar. Lo que habla aquí es el recuento de
        # fallos y el código de salida, no la tasa.
        # Sobre todas las ventanas del rango, también las vacías por la fuente:
        # contadas sólo entre proyectadas y fallidas, "1 de 2" se leería como la
        # mitad de un rango que tiene tres días.
        intentadas = (
            resumen["ventanas"] + resumen["fallos"] + len(resumen["vacias_por_la_fuente"])
        )
        raise SystemExit(
            f"{resumen['fallos']} de {intentadas} "
            f"ventanas fallaron y NO aportan denominador a ninguna tasa: "
            f"{', '.join(resumen['ventanas_con_fallo'])}"
        )
    if resumen["cuarentenados"]:
        raise SystemExit(
            f"el rango terminó con {resumen['cuarentenados']} de las "
            f"{resumen['formalizaciones']} "
            f"{POBLACION_CUARENTENA_RANGO_BOE.format(ventanas=resumen['ventanas'])} "
            f"en cuarentena{_de_ellas_con_lotes_escritos(resumen['parciales'])}: "
            f"por debajo de la cuota, así que la corrida no se "
            f"paró, pero no es un rango limpio y cada fila está nombrada arriba"
        )


def _ventanas_proyectadas(desde: date, hasta: date, resumen: dict) -> list[str]:
    """Las ventanas que el rango llegó a proyectar, cuando terminó entero: los
    días del rango menos los que se anotaron como fallo. En el camino de parada
    no se usa -- ahí la lista exacta viaja en la excepción.

    Por qué se deriva aquí y no se devuelve en el resumen: el resumen es el
    parte que se imprime, y una lista de 31 fechas dentro de él no aporta nada
    que `ventanas_con_fallo` no diga ya."""
    no_proyectadas = set(resumen["ventanas_con_fallo"]) | set(resumen["vacias_por_la_fuente"])
    return [
        d.isoformat() for d in dias_del_rango(desde, hasta)
        if d.isoformat() not in no_proyectadas
    ]


def _main() -> None:
    """Punto de entrada. Un script, no un CLI: sin argparse, sin opciones.

        python -m boe_agent.comandos.proyeccion_boe AAAA-MM-DD
        python -m boe_agent.comandos.proyeccion_boe AAAA-MM-DD AAAA-MM-DD

    Por qué: los argumentos se validan **antes** de conectar, para que un uso
    incorrecto salga con un mensaje de ayuda sin haber tocado la base. Después
    toma el cerrojo de corrida y aplica las migraciones pendientes; si otra
    corrida tiene el cerrojo, el comando sale con 3 (`registro.correr`)."""
    if len(sys.argv) not in (2, 3):
        print("uso: python -m boe_agent.comandos.proyeccion_boe AAAA-MM-DD "
              "[AAAA-MM-DD]",
              file=sys.stderr)
        raise SystemExit(2)
    if len(sys.argv) == 3:
        desde = date.fromisoformat(sys.argv[1])
        hasta = date.fromisoformat(sys.argv[2])

    conn = abrir()
    try:
        # Los dos caminos leen la cuarentena **con la conexión viva** y sólo
        # después imprimen y salen: el `finally` cierra, también en el camino
        # del `SystemExit`.
        if len(sys.argv) == 2:
            _main_una_ventana(conn, sys.argv[1])
        else:
            _main_un_rango(conn, desde, hasta)
    finally:
        conn.close()


if __name__ == "__main__":
    from boe_agent.comandos import registro

    registro.correr("proyeccion_boe", _main, argumentos=sys.argv[1:])
