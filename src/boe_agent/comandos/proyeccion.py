"""El conductor de BDNS: proyecta L0 (`l0_paginas`) sobre L1 (`concesion`).

Capa `comandos/`. **No sale a la red**: ninguna función de aquí recibe un
`Cliente`, y importar el módulo no carga `httpx` ni `red.cliente`, tampoco
de forma transitiva (`tests/comandos/test_proyeccion.py::TestPurezaEstructural`,
en un intérprete limpio). Llega a `fuentes.bdns` por dos caminos -- lo importa
él (`ENDPOINT_CONCESIONES`) y lo importa `db.paginas_redactadas` --, y
`fuentes.bdns` sólo nombra `red.cliente` para sus anotaciones (2026-10-14).

Invariantes:
- Una transacción por ventana: un `commit` al final, `rollback` si algo sube.
  Una ventana a medias no puede quedar confirmada.
- Los `id` que el parser apartó se le nombran a `guardar_concesiones`
  (`ids_cuarentenados`), o su paso de lápidas entierra lo vigente por ausente.
- Una merma (un día que pierde más de lo que `guardar_concesiones` consiente, o todo)
  sólo se aplica si una observación completa del libro declara el total del recorte
  12 h o más después de su página más nueva, y sólo hasta los registros menos que el
  recorte declara frente al ancla, el recorte que leyó la última proyección confirmada
  (`lapidas_consentidas`, diseño B6 §2.2). Este conductor calcula la cota, el almacén la
  recibe, y cada proyección confirmada anota su recorte en `db/mermas.py`.
- Lo que la regla no aplica solo -- una merma por encima de su cota, un día vacío -- lo
  aplica una persona con `--aceptar-merma` (`merma_aceptada`, diseño B6 §2.3): la
  aceptación vale mientras sea más nueva que la página más nueva de L0 del día, cubre
  todas sus versiones vigentes si su total es el del recorte, y si es 0 proyecta el día
  vacío sin leer L0; un 0 caduca también con una observación completa del libro con
  registros posterior a él. La proyección sólo lee las aceptaciones; el comando es quien
  la escribe, y rechaza un 0 que la última fila del libro no dice y un total que la
  última sonda con total desmiente.
- Cada registro viaja con su procedencia de L0 (`procedencia_por_id`): una concesión que
  L0 guarda bajo dos días queda bajo el de la observación más nueva, y la copia vieja se
  cuenta `desplazada` sin escribirse; si el otro día no se puede leer, la ventana no se
  proyecta (`DiaAjenoIlegible`, que se anota como fallo y espera) y L1 se queda como está
  (diseño B6 §2.4).
- La cuarentena de un registro se escribe al descubrirlo, en esa misma transacción.
- Tras proyectar una ventana, cada registro suyo tiene un solo juicio vivo: lo
  pendiente de otra observación o de otro parser se cierra sustituido (B3).
- Tres guardas: por ventana (`CuarentenaExcesiva`), por rango
  (`CuotaDeCuarentenaDeRangoExcedida`) y `_NO_SE_ANOTA`, que aborta la corrida.

Spec: `docs/superpowers/specs/ingestion/07-layers.md`.
"""

import logging
import sys
from collections.abc import Callable, Sequence
from datetime import date, datetime, timedelta
from typing import NamedTuple

import psycopg

from boe_agent.db import conteos, mermas, paginas_redactadas, concesiones_versionadas, taxonomias
from boe_agent.db.concesiones_versionadas import ProcedenciaL0
from boe_agent.db.escritura import abrir
from boe_agent.db.mermas import RecorteProyectado
from boe_agent.db.paginas_redactadas import Declaracion, RegistroL0
from boe_agent.dominio.calendario import dias_del_rango, describir
from boe_agent.dominio.errores import ErrorIngesta
from boe_agent.fuentes.bdns import ENDPOINT_CONCESIONES, VentanaVacia
from boe_agent.parseo.concesiones import (
    PARSER_VERSION,
    Concesion,
    PersonaFisicaEnL1,
    RegistroEnCuarentena,
    TaxonomiaInstrumentosVacia,
    indice_de_instrumentos,
    parsear,
)

#: `proyeccion.ventana`, `proyeccion.ventana_fallida`, `proyeccion.parada` y
#: `proyeccion.rango` (diseño 2026-10-20-registro).
log = logging.getLogger("boe_agent.comandos.proyeccion")  # no `__name__`: bajo `python -m` vale `__main__`

#: Hasta dónde se copia el mensaje de un fallo de ventana en su evento: lo
#: escribe este proyecto (cuentas, ids, la ventana), pero una lista de ids no
#: tiene por qué caber entera en una línea de registro.
LARGO_DEL_ERROR = 400

#: Fracción de lo que una ventana **trajo** que puede acabar en cuarentena sin
#: que se rechace; por encima, `CuarentenaExcesiva` y no se escribe nada. Lo fija
#: el día de aceptación que se confirma a propósito, 289 de 291 cuarentenados. El
#: techo real es `⌊0,995·n⌋/n`: a n grande la ventana pierde casi todo y se confirma.
UMBRAL_CUARENTENA = 0.995

#: Cuánto tiene que pasar entre el recorrido que dejó un día más pequeño y una
#: observación completa posterior que declara el mismo total para dar la merma
#: por confirmada.
#: 12 h y no 24: un re-barrido diario que arranca unos minutos antes que el de
#: ayer se quedaría a esos minutos de la segunda observación; y no "dos días
#: del calendario", que un barrido a las 23:59 y otro a las 00:01 cumplirían
#: sin que la fuente se hubiera dejado ver más de dos minutos (diseño B6 §2.2,
#: DB6-3).
ESPERA_PARA_CONFIRMAR = timedelta(hours=12)

#: Las acciones del libro que cuentan como una observación completa del día, las
#: de `conteos.ACCIONES_COMPLETAS` (la única definición, que también usa
#: `db/mermas.py` para caducar un 0 aceptado). Un `fallo` no escribió nada o no
#: terminó, y `vacia` no trae total (diseño B6 §2.2, DB6-13).
ACCIONES_QUE_CONFIRMAN = conteos.ACCIONES_COMPLETAS

#: El nombre de la población de `UMBRAL_CUARENTENA`, literal y en el mensaje: toda
#: cifra publicada lleva su denominador. No son "los registros del día" -- las
#: personas físicas se filtran en el borde de ingesta y no llegan a L0.
POBLACION_CUARENTENA = "registros de organización que L0 sostiene para la ventana"

#: La cuota de cuarentena de RANGO: la fracción de lo que el rango ha llegado a
#: leer que puede quedarse en cuarentena antes de que la corrida se pare. Es lo
#: que `UMBRAL_CUARENTENA` no cubre, porque juzga cada ventana por separado. Cota
#: inferior forzada por la peor ventana medida: 150 de 4.596 = 3,26 %.
UMBRAL_CUARENTENA_RANGO = 0.05

#: Denominador mínimo para que `UMBRAL_CUARENTENA_RANGO` signifique algo. A 0,05,
#: una sola cuarentena supera la cuota mientras el rango lleve menos de `1/0,05 =
#: 20` leídos y pararía la corrida el día 1; bajar el umbral sube este suelo. Hueco
#: declarado: entre este suelo y el de ventana nadie ve un 6 de 18 = 33 %.
MINIMO_PARA_JUZGAR_CUOTA_DE_RANGO = 20

#: El segundo suelo: la cuota de rango sólo habla de la COMPOSICIÓN de ventanas.
#: Un rango de una ventana es una ventana y ya tiene juez -- con una sola
#: confirmada, los dos umbrales juzgarían el mismo número. Hueco declarado: una
#: corrida de un solo día se escapa entera, porque nunca llega a dos ventanas.
MINIMO_DE_VENTANAS_PARA_JUZGAR_EL_RANGO = 2

#: El nombre de la población de `UMBRAL_CUARENTENA_RANGO`. **No es la misma que
#: `POBLACION_CUARENTENA` y por eso no comparte constante**: el denominador de
#: rango suma sólo las ventanas que se llegaron a proyectar. Lleva dentro cuántas
#: son (`{ventanas}`): un nombre de población sin su cifra sólo se comprueba consigo mismo.
POBLACION_CUARENTENA_RANGO = (
    "registros de organización que L0 sostuvo para las {ventanas} "
    "ventana(s) del rango que se llegaron a proyectar"
)

class CuarentenaExcesiva(ErrorIngesta):
    """La ventana mandó a cuarentena más de `UMBRAL_CUARENTENA` de lo que
    trajo. No se escribe nada: la transacción entera se deshace.

    Se anota como fallo de su ventana y la corrida sigue; la ventana no se
    confirma, cuenta en `fallos` y `_main` sale con código distinto de cero.
    Una ventana que no trajo nada (`leidos == 0`) no se juzga: ese cero es el
    del día vacío (`LoteVacio`, `conteos_dia.accion = 'vacia'`), no el del roto.

    Por qué: sobre una tabla virgen --donde vive un backfill-- ninguna otra
    guarda ve este caso, porque `LoteVacio` exige versiones vigentes y
    `VentanaMenguada` exige lápidas. Sigue la corrida porque una tasa alta puede
    ser de un solo día: un instrumento que la taxonomía todavía no tiene.
    """


class CuotaDeCuarentenaDeRangoExcedida(ErrorIngesta):
    """El RANGO -- no una ventana -- se ha dejado en cuarentena más de
    `UMBRAL_CUARENTENA_RANGO` de lo que llegó a leer. **La corrida se
    para.**

    **No deshace nada.** Cada ventana hace su propio `commit`, así que lo ya
    confirmado sigue escrito, con su cuarentena, que es el camino de vuelta
    desde L0. Lo único que hace es dejar de escribir más: `_main` sale con
    código distinto de cero y el parte va rotulado.

    **Dos desenlaces, y no se rotulan igual** (`rango_intentado_entero`): con
    ventanas por intentar la corrida se paró a mitad y se reanuda por la primera
    sin intentar; sin ninguna, el rango se intentó entero y termina por encima
    de la cuota, y lo que hay que mirar es la tasa. Confundirlos manda al
    operador a buscar una ventana que no existe.

    Lleva en atributos, y no sólo en el texto, lo que hace falta para reanudar:
    `proyectadas`, `con_fallo` y `sin_intentar` -- las tres listas exactas --
    más `leidos`/`cuarentenados`. `resumen` lo rellena `proyectar` con el parte
    parcial acumulado hasta el corte.

    Por qué: `CuarentenaExcesiva` juzga cada ventana por separado, así que un
    año al 99 % pasa día a día. Ésta no se anota como fallo de ventana porque no
    describe un día, describe la corrida."""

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
        #: **El rango se intentó entero**: la cuota saltó sin que quedara ninguna
        #: ventana por intentar. Derivado de `sin_intentar` aquí, y no recibido, para
        #: que no puedan discrepar. Es por lo que `_main` elige rótulo.
        self.rango_intentado_entero: bool = not sin_intentar
        #: El parte parcial, que sólo `proyectar` puede componer. `None` cuando la
        #: guarda se llama suelta (los tests de aritmética).
        self.resumen: dict | None = None


#: Las dos excepciones que describen un bug nuestro y no una anomalía de la
#: fuente. No se anotan: abortan la corrida entera, porque anotarlas convertiría
#: la ventana en "procesada". Aquí no hay fallo de transporte que añadir.
_BUGS_QUE_NO_SE_ANOTAN = (PersonaFisicaEnL1, concesiones_versionadas.FilaIncoherente)

#: El error de OPERACIÓN que tampoco se anota: falta correr `db.taxonomias`. Va
#: aparte para no llamarle bug a lo que no lo es, y aborta la corrida porque si la
#: taxonomía está vacía el día 1 lo está los 365, y `ventanas_con_fallo` sólo
#: guarda nombres de ventana, no motivos: 365 fallos idénticos entierran la causa.
_ERRORES_DE_OPERACION_QUE_NO_SE_ANOTAN = (TaxonomiaInstrumentosVacia,)

#: El final de corrida, que no se anota por un tercer motivo: no describe una
#: ventana, describe la corrida. Va en `_NO_SE_ANOTA` y no sólo fuera del `try`,
#: para que la propiedad la sostenga el tipo y no dónde está escrita la llamada:
#: desde dentro del `try`, el final de la corrida se degrada a fallo de ventana.
_FIN_DE_CORRIDA_QUE_NO_SE_ANOTA = (CuotaDeCuarentenaDeRangoExcedida,)

#: Todo lo que sube en crudo desde una ventana y se lleva la corrida por delante,
#: por los tres motivos distintos de las tres tuplas de arriba.
_NO_SE_ANOTA = (
    _BUGS_QUE_NO_SE_ANOTAN
    + _ERRORES_DE_OPERACION_QUE_NO_SE_ANOTAN
    + _FIN_DE_CORRIDA_QUE_NO_SE_ANOTA
)


class ResultadoVentana(NamedTuple):
    """Lo que le pasó a una ventana al proyectarla.

    `leidos` es lo que L0 sostenía para la ventana al leerla, y reconcilia:
    `leidos == nuevas + sin_cambios + corregidas + reparseadas + desplazadas +
    cuarentenados`. `lapidas` queda fuera de esa suma a propósito -- describe
    registros **ausentes** del lote, no leídos en esta pasada.

    `desplazadas` (RV-3) son registros leídos que no se escribieron porque L1 los
    guarda bajo otro día, donde L0 los sostiene con una observación igual de
    nueva o más: la copia de esta ventana no mueve una concesión que L0 ve bajo
    dos días (diseño B6 §2.4). Si ese otro día no se puede leer, no hay
    desplazadas: la ventana no se proyecta (`DiaAjenoIlegible`). Se cuentan aparte de
    `sin_cambios` porque distinto de cero dice que L0 guarda una concesión dos
    veces, y sin la cifra la reconciliación no cuadraría ni ese hecho se vería.

    `cuarentenados` suma dos orígenes que aquí no se distinguen (el detalle por
    fila está en `concesiones_versionadas.cuarentena_pendiente`): lo que el
    parser apartó antes de escribir nada y lo que el almacén rechazó ya con la
    fila delante.

    `reabiertas` es **un subconjunto de `cuarentenados`**, no un destino más, y
    por eso tampoco entra en la reconciliación: cuántas cuarentenas de esta
    pasada cayeron sobre una fila ya **resuelta**.

    Por qué `reabiertas` se publica: distinto de cero dice que algo arreglado se
    ha vuelto a romper -- una taxonomía que retrocede, una corrección de la
    fuente que se deshace --, y sin él la fila nueva se la traga el `ON
    CONFLICT` de la vieja mientras `cuarentenados` sigue sumando.

    `sustituidas` (B3) **no es un destino de esta pasada ni entra en la
    reconciliación**: cuenta filas de cuarentena de pasadas ANTERIORES que ésta
    ha cerrado porque apuntaban a otra observación de L0 o a otro parser
    (`concesiones_versionadas.marcar_sustituida`). Por qué se publica: es lo
    único que dice que la ventana se re-paginó o cambió de parser con registros
    rotos dentro, y sin cerrarlas cada registro se contaba una vez por fila."""

    ventana: str
    leidos: int
    nuevas: int
    sin_cambios: int
    corregidas: int
    reparseadas: int
    desplazadas: int
    lapidas: int
    cuarentenados: int
    reabiertas: int
    sustituidas: int


def _verificar_tasa_de_cuarentena(*, ventana: str, leidos: int, cuarentenados: int) -> None:
    """Rechaza la ventana si más de `UMBRAL_CUARENTENA` de lo que trajo
    acabó en cuarentena. Lanza `CuarentenaExcesiva`. No toca la base.

    `cuarentenados` es el numerador COMPLETO --parser más `Rechazo` del
    almacén--, el mismo número que publica `ResultadoVentana.cuarentenados`.
    Se llama con la cuarentena ya escrita y ANTES del `commit`, así que al
    lanzar no queda ni una fila: `_proyectar_ventana_con_detalle` deshace.
    `leidos == 0` devuelve sin juzgar; esa rama sólo evita una división por cero
    en el mensaje, no es una guarda.

    Por qué: que la guarda mida exactamente la cifra que se informa impide que
    guarda y parte discrepen sin que nada falle. Y es pura, con los tres números
    por parámetro, porque el riesgo de una guarda está en los bordes a los que
    no llega población, y eso se prueba sin Postgres."""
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
    `UMBRAL_CUARENTENA_RANGO` de lo que ha llegado a leer. Lanza
    `CuotaDeCuarentenaDeRangoExcedida`. No toca la base ni el resumen.

    Los dos números son **acumulados del rango**, no de una ventana: `leidos`
    sólo suma las ventanas de `proyectadas` --una que falló no escribió nada y
    no aporta denominador, que es lo que dice `POBLACION_CUARENTENA_RANGO`-- y
    `cuarentenados` es el mismo numerador completo que publica el resumen.
    `sin_intentar` es siempre la cola contigua del rango, así que su primera y
    su última lo describen entero. Los **dos suelos** son dos decisiones
    distintas: `MINIMO_DE_VENTANAS_PARA_JUZGAR_EL_RANGO` (esto es un rango o es
    una ventana con otro nombre) y `MINIMO_PARA_JUZGAR_CUOTA_DE_RANGO` (el
    denominador da para que un 5 % signifique algo).

    Por qué: el mensaje separa los dos desenlaces porque exigen acciones
    distintas -- con ventanas pendientes se reanuda por la primera sin intentar,
    con `sin_intentar` vacío no hay nada que reanudar. Y es pura para probar
    umbral y suelos a escalas que ninguna base de tests sostiene."""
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
    # Los dos desenlaces, que no se cuentan igual: con ventanas pendientes la
    # corrida se paró a mitad y se reanuda; sin ninguna, el rango se intentó
    # entero y lo que hay que mirar es la tasa. Un texto que los funda manda al
    # operador a buscar una ventana que no existe.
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


def _id_origen_seguro(registro: dict) -> int | None:
    """El `id` de `registro`, si es un entero de verdad -- `None` en
    cualquier otro caso (ausente, de otro tipo, o `bool`, que en Python es
    subclase de `int`).

    Por qué: `poner_en_cuarentena` ya sabe qué hacer con un entero que no cabe
    en su columna, pero no puede aceptar un valor que no sea `int` en absoluto
    -- y un `RegistroEnCuarentena` puede producirse justamente porque `id` no lo
    es (`INVARIANTE_TIPO`)."""
    valor = registro.get("id")
    if isinstance(valor, int) and not isinstance(valor, bool):
        return valor
    return None


def _contar_reabierta(desenlace: str) -> int:
    """1 si `desenlace` dice que una fila de cuarentena **ya resuelta** se
    ha vuelto a abrir, 0 si es cualquiera de los otros dos desenlaces
    conocidos. Un desenlace que no sea ninguno de los tres lanza `AssertionError`.

    Por qué: los tres desenlaces de `poner_en_cuarentena` garantizan una fila
    pendiente, y sólo uno dice además que una corrección no aguantó. Tirar el
    valor de retorno hace que `cuarentenados` afirme que hay constancia cuando
    la fila nueva se la tragó el `ON CONFLICT` de una ya resuelta; contar un
    desenlace desconocido como cero sería la misma omisión con otro nombre."""
    if desenlace == concesiones_versionadas.CUARENTENA_REABIERTA:
        return 1
    if desenlace in concesiones_versionadas.DESENLACES_DE_CUARENTENA:
        return 0
    raise AssertionError(
        f"concesiones_versionadas.poner_en_cuarentena ha devuelto un "
        f"desenlace que este conductor no sabe tratar: {desenlace!r}. Los "
        f"conocidos son {sorted(concesiones_versionadas.DESENLACES_DE_CUARENTENA)}. "
        f"Contarlo como uno de ellos sería afirmar que hay constancia del "
        f"registro sin saberlo"
    )


def _cuarentenar_inalcanzable(rechazo: concesiones_versionadas.Rechazo) -> None:
    """El callback que se pasa a `guardar_concesiones` cuando el lote está
    vacío. Lanza siempre `AssertionError`.

    Por qué: un lote vacío no tiene concesiones que rechazar, así que llegar
    aquí significa que `guardar_concesiones` ha dejado de tratar
    `concesiones=[]` como el camino de lote vacío. Un `pass` silencioso dejaría
    ese cambio pasar desapercibido."""
    raise AssertionError(
        f"cuarentenar invocado con el lote vacío (rechazo id={rechazo.id}): "
        f"no debería ser alcanzable -- un lote vacío no puede producir "
        f"ningún Rechazo"
    )


#: Coordenadas L0 **completas** de un registro: `page_size` y `fetched_at` de la
#: observación de su página, más `pagina` y `posicion` dentro de ella. Cuatro y no
#: dos porque `leer_ventana` resuelve por el RECORTE VIGENTE: reordenar una página
#: o re-paginar cambia qué registro cae en cada posición, y `page_size`/`fetched_at`
#: desempatan. Tampoco sirve `id_origen`, que puede ser `None`, ni la vigencia del
#: `id`, que miente cuando el almacén rechaza (ese `id` sigue vigente con su versión anterior).
_Coordenada = tuple[int, int, int, datetime]  # (page_size, pagina, posicion, fetched_at)


def _cerrar_las_cuarentenas_que_esta_pasada_ha_vuelto_a_juzgar(
    conn: psycopg.Connection,
    *,
    ventana: str,
    escritas: set[_Coordenada],
    desplazadas: set[_Coordenada],
    paginas_vigentes: dict[int, tuple[int, datetime]],
) -> int:
    """Cierra las filas de cuarentena pendientes de `ventana` que **esta
    pasada** ha vuelto a juzgar, y devuelve cuántas cerró como sustituidas.

    Cada fila pendiente de esta proyección (`bdns`, `ENDPOINT_CONCESIONES`) cae
    en uno de cuatro casos, por este orden:

    1. su coordenada L0 completa está en `escritas`: el registro está en
       `concesion` desde la observación que la fila señaló, y se cierra
       **admitida** (`marcar_resuelta`), sea cual sea su `parser_version` --
       lo admitido gana;
    2. su coordenada está en `desplazadas`: esta pasada dio ese registro por
       `desplazada` porque otro día habla por él (lo sostiene con una
       observación igual de nueva o más), así que no se
       escribió aquí y su juicio pendiente es el de una copia que no manda; se
       cierra **sustituida** (`marcar_sustituida`) aunque la
       observación y el parser sean los de hoy (diseño B6 §2.4);
    3. la observación vigente de su página no es la suya, o su
       `parser_version` no es `PARSER_VERSION`: esta pasada ha juzgado el
       registro desde otra observación o con otro parser -- lo ha escrito, lo
       ha vuelto a cuarentenar con el grano de hoy, o ya no está en la
       fuente --, y la fila se cierra **sustituida** (`marcar_sustituida`);
    4. si no, es el propio rechazo de esta pasada, y sigue abierta.

    Transacción: del llamante, la misma que la escritura que justifica la marca
    -- o entran las dos o ninguna. Aquí no se **clasifica** para el operador:
    eso es el reparto de `reprocesar_cuarentena`.

    Por qué vive dentro de la transacción de la ventana y no sólo en
    `reprocesar_cuarentena`: sin esto, reproyectar un día arreglado lo deja con
    sus registros bien escritos y sus filas de cuarentena `resuelta_en IS NULL`
    para siempre, y cada reproceso posterior vuelve a reproyectar ese día. Y
    por qué cierra también lo sustituido (B3, DR-3): el grano de `cuarentena`
    lleva la observación y el parser, así que un registro que sigue roto tras
    re-paginar o cambiar de parser recibe una fila nueva; abierta la vieja, el
    registro se contaba una vez por fila. El criterio de qué se admite es la
    coordenada L0 completa: ver `_Coordenada`. Una fila de otra fuente u otro
    endpoint no la ha juzgado esta pasada, que sólo lee los suyos."""
    sustituidas = 0
    for fila in concesiones_versionadas.cuarentena_pendiente(conn, ventana=ventana):
        if (fila.fuente, fila.endpoint) != (paginas_redactadas.FUENTE_BDNS, ENDPOINT_CONCESIONES):
            continue
        if (fila.page_size, fila.pagina, fila.posicion, fila.fetched_at) in escritas:
            concesiones_versionadas.marcar_resuelta(conn, id_cuarentena=fila.id)
        elif (fila.page_size, fila.pagina, fila.posicion, fila.fetched_at) in desplazadas:
            concesiones_versionadas.marcar_sustituida(conn, id_cuarentena=fila.id)
            sustituidas += 1
        elif (
            paginas_vigentes.get(fila.pagina) != (fila.page_size, fila.fetched_at)
            or fila.parser_version != PARSER_VERSION
        ):
            concesiones_versionadas.marcar_sustituida(conn, id_cuarentena=fila.id)
            sustituidas += 1
    return sustituidas


def ancla_de_la_merma(
    ultimo: RecorteProyectado | None, declaracion: Declaracion | None
) -> int | None:
    """El total frente al que se mide una merma: el del recorte que leyó la
    última proyección confirmada de la ventana (`ultimo`, de
    `mermas.ultimo_recorte_proyectado`), el día que L1 se hizo reflejar. Sin esa
    fila, una ventana proyectada antes de `0044` usa `declaracion.total_anterior`,
    el total de la observación de L0 anterior al recorte. `None` si no hay ninguno
    de los dos. Pura: no lee nada.

    Por qué guardada y no derivada de L0: el total inmediatamente anterior dejaba
    atascada una merma que se recupera en parte (10, 3, 5), y el mayor total
    declarado dimensionaba la cota con una merma aplicada hace tiempo (diseño B6
    §2.2, DB6-11)."""
    if ultimo is not None:
        return ultimo.total_elements
    return None if declaracion is None else declaracion.total_anterior


def merma_confirmada(
    declaracion: Declaracion | None,
    filas: Sequence[conteos.TotalObservado],
) -> bool:
    """Si alguna fila del libro es una observación completa (`accion` en
    `ACCIONES_QUE_CONFIRMAN`) que declara el total del recorte y se observó a
    `declaracion.observada_en + ESPERA_PARA_CONFIRMAR` o más tarde, y además la
    fila más nueva con total, sea cual sea su `accion`, declara ese mismo total.
    `False` sin declaración. Pura: no lee nada.

    `declaracion` es la del recorte vigente (`declaracion_vigente`) y `filas` las
    del libro posteriores a `declaracion.observada_en`, tal cual las da
    `conteos.totales_desde`. Una fila de `fallo` ni confirma ni bloquea, y una sin
    total no cuenta nunca: un recorrido que falló antes de escribir puede dejar en
    el libro otro total sin que L0 vaya por detrás de la fuente (diseño B6 §2.2,
    DB6-13).

    Por qué el recorrido propio es la primera observación y la fila posterior la
    segunda: el barrido que dejó ese recorte ya vio el total, y que otra
    observación completa lo vea igual doce horas después es lo que un momento
    malo de la fuente no suele dar. Y por qué la última palabra tiene que ser
    ésa: una sonda posterior que vio otro total, aunque su recorrido fallara, es
    lo último que dijo la fuente; con ella la merma no se aplica hasta que otra
    observación lo aclare, igual que una aceptación a mano se rechaza
    (`_exigir_que_la_fuente_no_lo_desmienta`). Un `fallo` sigue sin confirmar
    nada por sí solo, y deja de frenar en cuanto llega una fila más nueva con el
    total del recorte (diseño B6 §2.2)."""
    if declaracion is None:
        return False
    con_total = [fila for fila in filas if fila.total_elements is not None]
    if not con_total or con_total[-1].total_elements != declaracion.total_elements:
        return False
    plazo = declaracion.observada_en + ESPERA_PARA_CONFIRMAR
    return any(
        fila.accion in ACCIONES_QUE_CONFIRMAN
        and fila.total_elements == declaracion.total_elements
        and fila.observado_en >= plazo
        for fila in filas
    )


def lapidas_consentidas(
    declaracion: Declaracion | None,
    ancla: int | None,
    filas: Sequence[conteos.TotalObservado],
) -> int:
    """Cuántas lápidas consiente la merma de la ventana: `ancla -
    declaracion.total_elements` si el ancla se conoce, es mayor que el total del
    recorte y `merma_confirmada(declaracion, filas)`; si no, 0. Es la cota que
    recibe `guardar_concesiones` (diseño B6 §2.2). Pura: no lee nada.

    `ancla` es `ancla_de_la_merma`: el total que L1 se hizo reflejar la última
    vez. La fuente declara `ancla - total` registros menos que eso (personas
    físicas incluidas), así que más lápidas de organizaciones que esas no vienen
    de la merma, y una merma mezclada con altas queda por encima de la cota. Una
    vez aplicada la merma, la proyección anota el recorte nuevo y el ancla pasa a
    ser su total: la cota vuelve a 0 hasta que la fuente vuelva a bajar."""
    if declaracion is None or ancla is None or ancla <= declaracion.total_elements:
        return 0
    if not merma_confirmada(declaracion, filas):
        return 0
    return ancla - declaracion.total_elements


def aceptacion_cubre_el_recorte(
    aceptada: mermas.MermaAceptada | None,
    declaracion: Declaracion | None,
    anotada_en: datetime | None,
) -> bool:
    """Si la aceptación vigente de la persona (`mermas.aceptacion_vigente`) es la del
    total que declara el recorte: entonces acepta la merma entera y la cota de esa
    proyección son todas las versiones vigentes de la ventana. `False` sin
    aceptación o sin recorte, y con una aceptación de otro total, que no se aplica.
    Pura: no lee nada.

    Una aceptación de 0 no pasa por aquí: proyecta el día vacío sin leer el recorte
    (`_proyectar_sin_transaccion`, diseño B6 §2.3).

    Se gasta en una proyección: `anotada_en` es el instante de la anotación más
    nueva de la ventana en `recorte_proyectado`, y una igual de nueva que la
    aceptación o más es la de la proyección que la aplicó. Por qué: si siguiera
    valiendo mientras L0 no cambie, la cota seguiría siendo todo lo vigente y un
    entierro posterior de nuestro lado pasaría sin guarda. Después el ancla es el
    total aceptado y la regla automática vuelve a mandar."""
    return (
        aceptada is not None
        and declaracion is not None
        and aceptada.total_elements == declaracion.total_elements
        and (anotada_en is None or anotada_en < aceptada.aceptada_en)
    )


def _cota_de_la_merma(
    conn: psycopg.Connection, ventana: str, declaracion: Declaracion | None
) -> int:
    """`lapidas_consentidas` con lo que lee de la base: el ancla
    (`mermas.ultimo_recorte_proyectado`) y las filas del libro posteriores al
    recorte (`conteos.totales_desde`). 0 sin declaración, sin leer nada más.

    Transacción: del llamante. No escribe nada."""
    if declaracion is None:
        return 0
    return lapidas_consentidas(
        declaracion,
        ancla_de_la_merma(mermas.ultimo_recorte_proyectado(conn, ventana=ventana), declaracion),
        conteos.totales_desde(conn, ventana=ventana, desde=declaracion.observada_en),
    )


def _recorte_leido(declaracion: Declaracion | None) -> RecorteProyectado | None:
    """El recorte que una pasada leyó, tal cual lo anota `_anotar_el_recorte`;
    `None` si la ventana no tiene observaciones en L0."""
    if declaracion is None:
        return None
    return RecorteProyectado(declaracion.total_elements, declaracion.observada_en)


def _anotar_el_recorte(
    conn: psycopg.Connection, ventana: str, recorte: RecorteProyectado | None
) -> None:
    """Anota en `recorte_proyectado` el recorte que esta pasada leyó, si no es el
    de la fila más nueva: el ancla de la próxima merma (diseño B6 §2.2). Nada si
    no hay recorte que anotar.

    Transacción: del llamante, la de la ventana, así que sólo queda escrita si la
    pasada se confirma."""
    if recorte is not None:
        mermas.anotar_recorte_proyectado(conn, ventana=ventana, recorte=recorte)


class _Pasada(NamedTuple):
    """Lo que devuelve `_proyectar_sin_transaccion`.

    `reabiertas` es un subconjunto de `cuarentenados`, no un destino aparte, y
    no entra en la reconciliación; `sustituidas` tampoco (filas de pasadas
    anteriores que ésta cierra, `ResultadoVentana`). `escritas` son las
    coordenadas completas (`_Coordenada`) de los registros que **esta pasada**
    ha dejado escritos de verdad en `concesion`, ni rechazados por el parser ni
    por el almacén. `desplazadas` son las de los registros que contó como
    `desplazada` (diseño B6 §2.4). `paginas_vigentes` es `{pagina: (page_size,
    fetched_at)}` de la observación que ESTA lectura considera vigente para cada
    página, se escribiera algo de ella o no.

    Por qué se devuelven los tres conjuntos: con ellos `reprocesar_cuarentena`
    decide qué fila cerrar sin preguntar "¿su `id` está vigente?", y reconoce
    antes de mirar `escritas` que la observación que la fila señaló ya no es la
    vigente, así que la posición no significa lo mismo."""

    reparto: dict
    leidos: int
    cuarentenados: int
    reabiertas: int
    sustituidas: int
    escritas: set[_Coordenada]
    desplazadas: set[_Coordenada]
    paginas_vigentes: dict[int, tuple[int, datetime]]


def _proyectar_lote_vacio(
    conn: psycopg.Connection,
    ventana: str,
    *,
    consentidas: int,
    recorte: RecorteProyectado | None,
) -> _Pasada:
    """La pasada de una ventana sin ningún registro que escribir: el recorte
    vigente no trae organizaciones, o una persona aceptó el día vacío. Entierra
    las versiones vigentes que la cota `consentidas` cubra (`guardar_concesiones`
    rechaza el resto con `LoteVacio`), cierra sustituido lo pendiente de otras
    pasadas y anota `recorte`.

    Transacción: del llamante. No sale a la red.

    Por qué cierra la cuarentena pendiente: una ventana cuya observación vigente
    no trae ningún registro también se ha juzgado: lo pendiente de una observación
    anterior está sustituido -- su registro ya no está en la fuente --, y abierto
    seguiría contándose."""
    reparto = concesiones_versionadas.guardar_concesiones(
        conn,
        ventana=ventana,
        concesiones=[],
        procedencia_por_id={},
        cuarentenar=_cuarentenar_inalcanzable,
        ids_cuarentenados=(),
        lapidas_consentidas=consentidas,
    )
    sustituidas = _cerrar_las_cuarentenas_que_esta_pasada_ha_vuelto_a_juzgar(
        conn, ventana=ventana, escritas=set(), desplazadas=set(), paginas_vigentes={}
    )
    _anotar_el_recorte(conn, ventana, recorte)
    return _Pasada(reparto, 0, 0, 0, sustituidas, set(), set(), {})


def _proyectar_sin_transaccion(conn: psycopg.Connection, ventana: str) -> _Pasada:
    """El cuerpo de `proyectar_ventana`, sin `commit`/`rollback`: eso es
    responsabilidad de quien llama, para que una ventana a medias nunca
    quede confirmada. Devuelve la `_Pasada`.

    Calcula la cota de la merma antes de guardar (`_cota_de_la_merma`) y, con
    todo lo demás hecho, anota el recorte que leyó (`_anotar_el_recorte`), en los
    dos caminos: el de un recorte con registros y el de uno vacío (diseño B6
    §2.2).

    Lee la aceptación vigente de una persona (`mermas.aceptacion_vigente`, diseño
    B6 §2.3) y la aplica antes que la regla automática: si acepta el total del
    recorte, la cota son todas las versiones vigentes de la ventana; si acepta 0,
    la ventana se proyecta vacía sin leer L0 -- el recorte puede no cuadrar o
    seguir trayendo el día viejo --, con todas sus versiones enterradas. El ancla
    que anota en ese caso es un recorte de total 0 con el instante de la
    aceptación, porque es lo que L1 refleja ahora: así la próxima merma se mide
    desde ahí y un recorrido posterior que traiga registros no parece una bajada
    desde el día que se enterró.

    Transacción: del llamante, que es quien confirma o deshace -- para que una
    ventana a medias nunca quede confirmada. No sale a la red."""
    aceptada = mermas.aceptacion_vigente(conn, ventana=ventana)
    if aceptada is not None and aceptada.total_elements == 0:
        return _proyectar_lote_vacio(
            conn,
            ventana,
            consentidas=concesiones_versionadas.contar_vigentes(conn, ventana=ventana),
            recorte=RecorteProyectado(0, aceptada.aceptada_en),
        )
    registros = paginas_redactadas.leer_ventana(conn, ventana=ventana)
    # Después de `leer_ventana`, que ya rechazó un recorte que no cuadra: la
    # declaración no puede lanzar `CoberturaIrreconciliable` aquí.
    declaracion = paginas_redactadas.declaracion_vigente(conn, ventana=ventana)
    if aceptacion_cubre_el_recorte(
        aceptada, declaracion, mermas.ultima_anotacion_en(conn, ventana=ventana)
    ):
        consentidas = concesiones_versionadas.contar_vigentes(conn, ventana=ventana)
    else:
        consentidas = _cota_de_la_merma(conn, ventana, declaracion)
    if not registros:
        return _proyectar_lote_vacio(
            conn, ventana, consentidas=consentidas, recorte=_recorte_leido(declaracion)
        )

    instrumentos = indice_de_instrumentos(taxonomias.instrumentos_vigentes(conn))

    concesiones: list[Concesion] = []
    #: La `source_url` y el `fetched_at` de la página de L0 de cada registro: la
    #: primera se escribe en `concesion`, y con el segundo `guardar_concesiones`
    #: decide cuál de dos copias de un `id` visto bajo dos días es la más nueva
    #: (diseño B6 §2.4).
    procedencia_por_id: dict[int, ProcedenciaL0] = {}
    l0_por_id: dict[int, RegistroL0] = {}
    coordenada_por_id: dict[int, _Coordenada] = {}
    paginas_vigentes: dict[int, tuple[int, datetime]] = {}
    cuarentenados_del_parser = 0
    reabiertas = 0
    #: Los `id` que la fuente publicó en esta ventana y que el parser apartó, para
    #: que `guardar_concesiones` no los dé por ausentes en el paso de lápidas. Un
    #: registro cuyo `id` no se pudo leer (`_id_origen_seguro` da `None`) no puede
    #: entrar, y entonces su versión vigente sí recibe lápida: hueco declarado.
    ids_cuarentenados: set[int] = set()

    for registro_l0 in registros:
        # Una entrada por página, no por registro -- todos los registros
        # de una misma `pagina` comparten `page_size`/`fetched_at`, así
        # que escribirla varias veces sería redundante, no incorrecta.
        paginas_vigentes[registro_l0.pagina] = (
            registro_l0.page_size,
            registro_l0.fetched_at,
        )
        resultado = parsear(registro_l0.registro, instrumentos=instrumentos)
        # `PersonaFisicaEnL1` no se captura: sube en crudo y aborta la ventana.
        # Es un bug nuestro, no una anomalía de la fuente, y anotarlo como
        # resultado convertiría la ventana en "procesada".
        if isinstance(resultado, Concesion):
            concesiones.append(resultado)
            procedencia_por_id[resultado.id] = ProcedenciaL0(
                registro_l0.source_url, registro_l0.fetched_at
            )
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
        desenlace = concesiones_versionadas.poner_en_cuarentena(
            conn,
            fuente=paginas_redactadas.FUENTE_BDNS,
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

    def _cuarentenar_rechazo(rechazo: concesiones_versionadas.Rechazo) -> None:
        """El callback de `guardar_concesiones`: escribe la cuarentena de un
        `Rechazo` del almacén con las coordenadas L0 que sólo este conductor
        tiene (`l0_por_id`, construido arriba durante el parseo).

        Por qué la indexación es segura: `rechazo.id` es el de una `Concesion`
        que sí se pudo parsear --si no, no habría llegado al lote--, así que
        siempre está en `l0_por_id`."""
        nonlocal reabiertas
        registro_l0 = l0_por_id[rechazo.id]
        desenlace = concesiones_versionadas.poner_en_cuarentena(
            conn,
            fuente=paginas_redactadas.FUENTE_BDNS,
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

    reparto = concesiones_versionadas.guardar_concesiones(
        conn,
        ventana=ventana,
        concesiones=concesiones,
        procedencia_por_id=procedencia_por_id,
        cuarentenar=_cuarentenar_rechazo,
        ids_cuarentenados=ids_cuarentenados,
        lapidas_consentidas=consentidas,
    )
    cuarentenados = cuarentenados_del_parser + len(reparto["rechazos"])
    # Con el numerador ya completo -- parser y almacén -- y todavía dentro
    # de la transacción: si lanza, no queda escrita ni una de las filas de
    # cuarentena que acaba de contar.
    _verificar_tasa_de_cuarentena(
        ventana=ventana, leidos=len(registros), cuarentenados=cuarentenados
    )
    # Ni lo rechazado ni lo desplazado está escrito: una copia desplazada la
    # juzgó esta pasada desde la observación más nueva de otro día, así que su
    # fila de cuarentena pendiente se cierra sustituida y no admitida (diseño
    # B6 §2.4).
    no_escritos = {rechazo.id for rechazo in reparto["rechazos"]} | reparto["ids_desplazados"]
    escritas = {
        coordenada
        for id_, coordenada in coordenada_por_id.items()
        if id_ not in no_escritos
    }
    desplazadas = {
        coordenada_por_id[id_] for id_ in reparto["ids_desplazados"]
    }
    sustituidas = _cerrar_las_cuarentenas_que_esta_pasada_ha_vuelto_a_juzgar(
        conn,
        ventana=ventana,
        escritas=escritas,
        desplazadas=desplazadas,
        paginas_vigentes=paginas_vigentes,
    )
    _anotar_el_recorte(conn, ventana, _recorte_leido(declaracion))
    return _Pasada(
        reparto, len(registros), cuarentenados, reabiertas, sustituidas, escritas,
        desplazadas, paginas_vigentes,
    )


def _proyectar_ventana_con_detalle(
    conn: psycopg.Connection,
    ventana: str,
    *,
    antes: Callable[[], None] | None = None,
) -> tuple[ResultadoVentana, _Pasada]:
    """El cuerpo real de `proyectar_ventana`, devolviendo además la `_Pasada`
    entera. `proyectar_ventana` es el envoltorio público que la descarta.

    `antes`, si se da, se ejecuta dentro de la misma transacción y antes de
    proyectar: lo que escriba lo ve la proyección y entra o se deshace con ella
    (la aceptación de `aceptar_merma_y_proyectar`).

    Transacción: commitea por dentro, y deshace si algo sube.

    Por qué devuelve la pasada: sus coordenadas son lo que `reprocesar_cuarentena`
    necesita para clasificar cada fila sin mirar la vigencia del `id` ni fiarse
    de una posición cuya observación ya no es la vigente."""
    try:
        if antes is not None:
            antes()
        pasada = _proyectar_sin_transaccion(conn, ventana)
    except Exception:
        conn.rollback()
        raise
    conn.commit()
    reparto = pasada.reparto
    resultado = ResultadoVentana(
        ventana=ventana,
        leidos=pasada.leidos,
        nuevas=reparto["nuevas"],
        sin_cambios=reparto["sin_cambios"],
        corregidas=reparto["corregidas"],
        reparseadas=reparto["reparseadas"],
        desplazadas=reparto["desplazadas"],
        lapidas=reparto["lapidas"],
        cuarentenados=pasada.cuarentenados,
        reabiertas=pasada.reabiertas,
        sustituidas=pasada.sustituidas,
    )
    return resultado, pasada


def proyectar_ventana(conn: psycopg.Connection, *, ventana: str) -> ResultadoVentana:
    """Proyecta una ventana de L0 sobre L1 y devuelve su `ResultadoVentana`.
    Si se confirma, anota también el recorte que leyó, el ancla de la próxima
    merma (`db/mermas.py`, diseño B6 §2.2).

    Transacción: commitea por dentro, una sola vez y al final; si algo sube,
    deshace y relanza. No sale a la red.

    Lanza lo que lancen `paginas_redactadas.leer_ventana` o
    `concesiones_versionadas.guardar_concesiones` --entre otras `LoteVacio`
    (ventana vacía sobre L1 poblada), `VentanaAjena` y `DiaAjenoIlegible` (otro día
    que L0 no puede leer, diseño B6 §2.4)--, más
    `CuarentenaExcesiva` y las de `_BUGS_QUE_NO_SE_ANOTAN`, sin adelantarlas ni
    tragarlas. Precondición: `conn.autocommit` debe ser `False`.

    Por qué no las distingue: decidir cuál se anota y cuál aborta la corrida es
    de quien orquesta (`proyectar`)."""
    resultado, _pasada = _proyectar_ventana_con_detalle(conn, ventana)
    return resultado


class AceptacionInvalida(ErrorIngesta):
    """El total que una persona quiere aceptar no se puede aceptar. No se escribe
    nada. Es uno que nadie vio en L0 (la aceptación sólo cubre el recorte vigente o
    el día vacío), uno que el libro de conteos desmiente con una sonda posterior al
    recorte, o un 0 en un día cuya fuente no ha declarado 0 después de la última
    página de L0. Dejar escrita una decisión así no corresponde a ninguna
    observación de la fuente y enterraría registros que ésta sigue publicando
    (diseño B6 §2.3)."""


def _el_libro_dice_cero(fila: dict | None, ultima_pagina: datetime) -> bool:
    """Si `fila`, la observación más nueva del libro (`conteos.ultima_observacion`),
    dice que la fuente declaró 0 para el día después de `ultima_pagina`: es `vacia`,
    o es un `fallo` sin total cuyo error es `VentanaVacia` (lo que anota el barrido
    cuando la sonda da 0 sobre un día que L0 ya guarda). Pura: no lee nada.

    Por qué la clase leída del texto y no `comandos/cola.clase_del_error`: este
    módulo no carga `red` ni `httpx`, tampoco de forma transitiva, y `cola` sí (diseño
    B6 §2.3). `describir` pone la clase antes de los dos puntos."""
    if fila is None or fila["observado_en"] <= ultima_pagina:
        return False
    if fila["accion"] == conteos.ACCION_VACIA:
        return True
    return (
        fila["accion"] == conteos.ACCION_FALLO
        and fila["total_elements"] is None
        and fila["error"] is not None
        and fila["error"].split(":", 1)[0] == VentanaVacia.__name__
    )


def _exigir_cero_dicho_por_la_fuente(conn: psycopg.Connection, ventana: str) -> None:
    """`AceptacionInvalida` si la fila más nueva del libro de `ventana` no dice que
    la fuente declaró 0 después de la página más nueva de L0. Sin ninguna página en
    L0 no hay nada con lo que comparar el libro ni nada que enterrar, y se deja pasar
    como antes de esta comprobación.

    Transacción: del llamante. No escribe nada.

    Por qué: sin ella, un 0 en un día sano (por un error de dedo) entierra el día
    entero (diseño B6 §2.3)."""
    ultima_pagina = paginas_redactadas.ultima_pagina_vista(conn, ventana=ventana)
    if ultima_pagina is None:
        return
    if not _el_libro_dice_cero(conteos.ultima_observacion(conn, ventana=ventana), ultima_pagina):
        raise AceptacionInvalida(
            f"{ventana}: la última observación del libro de conteos posterior a la página "
            f"más nueva de L0 no declaró 0 registros para la ventana, así que no hay un día "
            f"vacío que aceptar. Se acepta un 0 cuando la sonda da 0 y L0 sigue guardando el día"
        )


def _exigir_que_la_fuente_no_lo_desmienta(
    conn: psycopg.Connection, ventana: str, declaracion: Declaracion, total: int
) -> None:
    """`AceptacionInvalida` si la sonda con total más nueva del libro posterior a la
    página más nueva del recorte declara un total distinto de `total`: la última
    palabra de la fuente contradice lo que se pide aceptar. Las filas sin total (un
    `fallo` de sonda, un `vacia`) no cuentan.

    Transacción: del llamante. No escribe nada.

    Por qué cualquier `accion` con total, `fallo` incluido: un recorrido que falla
    después de la sonda deja el total que la sonda vio, y es lo último que la fuente
    dijo (diseño B6 §2.3)."""
    con_total = [
        fila
        for fila in conteos.totales_desde(
            conn, ventana=ventana, desde=declaracion.observada_en
        )
        if fila.total_elements is not None
    ]
    if con_total and con_total[-1].total_elements != total:
        ultima = con_total[-1]
        raise AceptacionInvalida(
            f"{ventana}: la sonda más reciente ({ultima.observado_en.isoformat()}), posterior "
            f"al recorte vigente de L0, declara {ultima.total_elements} registros y se pide "
            f"aceptar {total}: la fuente no confirma ese total"
        )


def _exigir_total_aceptable(conn: psycopg.Connection, ventana: str, total: int) -> None:
    """`AceptacionInvalida` salvo que `total` sea aceptable: 0 con el libro diciendo
    que la fuente declaró 0 (`_exigir_cero_dicho_por_la_fuente`), o el que declara el
    recorte vigente de la ventana si la última sonda con total no lo desmiente
    (`_exigir_que_la_fuente_no_lo_desmienta`) y L1 todavía no lo refleja. Con 0 no lee
    el recorte: un día vacío se acepta aunque su recorte viejo no cuadre. Un recorte
    que no cuadra lanza `CoberturaIrreconciliable` (no hay total que comparar).

    Transacción: del llamante. No escribe nada."""
    if total == 0:
        _exigir_cero_dicho_por_la_fuente(conn, ventana)
        return
    declaracion = paginas_redactadas.declaracion_vigente(conn, ventana=ventana)
    if declaracion is None:
        raise AceptacionInvalida(
            f"{ventana}: L0 no guarda ninguna observación de la ventana, así que no hay "
            f"un total {total} que aceptar; sólo se acepta el total del recorte o 0"
        )
    if declaracion.total_elements != total:
        raise AceptacionInvalida(
            f"{ventana}: el recorte vigente de L0 declara {declaracion.total_elements} "
            f"registros y se pide aceptar {total}; sólo se acepta ese total o 0"
        )
    _exigir_que_la_fuente_no_lo_desmienta(conn, ventana, declaracion, total)
    # Un recorte que ya es el ancla no tiene merma que aceptar, y la aceptación no
    # se gastaría: la proyección no anotaría nada nuevo (diseño B6 §2.3).
    if mermas.ultimo_recorte_proyectado(conn, ventana=ventana) == RecorteProyectado(
        declaracion.total_elements, declaracion.observada_en
    ):
        raise AceptacionInvalida(
            f"{ventana}: L1 ya refleja el recorte vigente de L0 ({total} registros): "
            f"no hay merma que aceptar"
        )


def aceptar_merma_y_proyectar(
    conn: psycopg.Connection, *, ventana: str, total_elements: int, motivo: str
) -> ResultadoVentana:
    """Una persona que ha mirado la fuente acepta para `ventana` el total
    `total_elements` (el del recorte vigente, o 0 para un día vacío) y la ventana
    se proyecta con esa aceptación: la fila de `merma_aceptada` y la proyección
    entran en la misma transacción (diseño B6 §2.3, DB6-12). Antes comprueba contra
    el libro que la fuente no lo desmiente (`_exigir_total_aceptable`): un 0 sólo si
    la última fila posterior a L0 lo dice, y un total sólo si la última sonda con
    total posterior al recorte no declara otro.

    Transacción: commitea por dentro, una sola vez y al final; si algo sube --
    `AceptacionInvalida` incluida --, deshace y relanza, y no queda escrita ni la
    aceptación. No sale a la red.

    Por qué la proyección ve la fila: `_proyectar_sin_transaccion` lee
    `mermas.aceptacion_vigente` por la misma conexión, y la fila es más nueva que
    toda página de L0 porque se escribe ahora."""

    def aceptar() -> None:
        _exigir_total_aceptable(conn, ventana, total_elements)
        mermas.aceptar_merma(
            conn, ventana=ventana, total_elements=total_elements, motivo=motivo
        )

    resultado, _pasada = _proyectar_ventana_con_detalle(conn, ventana, antes=aceptar)
    return resultado


_RESUMEN_CERO: dict = {
    "ventanas": 0,
    "leidos": 0,
    "nuevas": 0,
    "sin_cambios": 0,
    "corregidas": 0,
    "reparseadas": 0,
    "desplazadas": 0,
    "lapidas": 0,
    "cuarentenados": 0,
    "reabiertas": 0,
    "sustituidas": 0,
    "fallos": 0,
    "ventanas_con_fallo": [],
    "motivos_de_fallo": {},
}


def _parte_parcial(resumen: dict) -> dict:
    """Una **instantánea** del resumen acumulado, para que viaje con la
    excepción que para la corrida.

    `ventanas_con_fallo` y `motivos_de_fallo` se copian aparte porque `dict()`
    es superficial y son las dos únicas mutables del resumen.

    Por qué instantánea y no el diccionario vivo: un parte ya emitido no puede
    cambiar porque alguien siga escribiendo en el resumen."""
    parte = dict(resumen)
    parte["ventanas_con_fallo"] = list(resumen["ventanas_con_fallo"])
    parte["motivos_de_fallo"] = dict(resumen["motivos_de_fallo"])
    return parte


def _campos_del_evento(resumen: dict) -> dict:
    """Los campos de un resumen para un evento: todos menos `motivos_de_fallo`.

    Por qué: ese dict lleva el mensaje de cada excepción, y un mensaje puede
    traer texto de la fuente. El evento dice la clase (`motivo`) y las ventanas
    (`ventanas_con_fallo`); el mensaje queda en el resumen que el comando
    imprime. No toca `resumen`."""
    return {k: v for k, v in resumen.items() if k != "motivos_de_fallo"}


def proyectar(
    conn: psycopg.Connection,
    desde: date,
    hasta: date,
    *,
    al_completar: Callable[[ResultadoVentana], None] | None = None,
) -> dict:
    """Proyecta `[desde, hasta]` ventana a ventana y devuelve el resumen.

    Transacción: cada ventana confirma por su cuenta (`proyectar_ventana`), así
    que una parada a mitad deja escrito lo que llegó a proyectarse. No sale a la
    red. `al_completar(resultado)` se llama según cada ventana se confirma, no
    al final.

    Un `ErrorIngesta` de una ventana concreta (`LoteVacio`, `VentanaAjena`,
    `CuarentenaExcesiva`, ...) se anota como `fallo` de esa ventana y la corrida
    sigue. Lo de `_NO_SE_ANOTA` sube en crudo y aborta la corrida entera.
    `motivos_de_fallo` del resumen dice la causa de cada ventana fallida
    (`ventana` -> `Clase: mensaje`, cortada a `LARGO_DEL_ERROR`).

    **La cuota de rango se evalúa después de CADA ventana**, no al final.

    Por qué: evaluar después de cada ventana es evaluar cada **prefijo**, y el
    rango entero es uno de ellos, así que detecta todo lo que detectaría una
    evaluación al final y además para antes de escribir lo que quedaba -- que es
    lo único que esta guarda puede hacer, porque deshacer no puede. El precio,
    asumido: un mismo conjunto de ventanas da veredicto distinto según el orden,
    porque se juzga el prefijo tal y como es, no como habría acabado."""
    resumen = dict(_RESUMEN_CERO)
    resumen["ventanas_con_fallo"] = []
    resumen["motivos_de_fallo"] = {}
    dias = dias_del_rango(desde, hasta)
    #: Las ventanas **confirmadas**, en orden. No es `resumen["ventanas"]` (un
    #: recuento) ni el complementario de `ventanas_con_fallo`: es lo que la cuota
    #: de rango necesita nombrar exactamente cuando para la corrida.
    proyectadas: list[str] = []

    for indice, dia in enumerate(dias):
        ventana = dia.isoformat()
        try:
            resultado = proyectar_ventana(conn, ventana=ventana)
        except _NO_SE_ANOTA:
            raise
        except ErrorIngesta as exc:
            resumen["fallos"] += 1
            resumen["ventanas_con_fallo"].append(ventana)
            # El motivo, también en el resumen (diseño T1 §2.10): quien proyecta
            # sin nadie mirando lo informa sin leer el registro de eventos. Este
            # `except` sólo atrapa `ErrorIngesta`, nunca un `psycopg.Error`, así
            # que `describir` no copia aquí un mensaje de psycopg.
            resumen["motivos_de_fallo"][ventana] = describir(exc)[:LARGO_DEL_ERROR]
            # El mensaje va sólo al resumen; aquí queda la clase (T2d).
            log.error("proyeccion.ventana_fallida", extra={"campos": {
                "fuente": "bdns", "ventana": ventana, "motivo": type(exc).__name__}})
            continue
        resumen["ventanas"] += 1
        proyectadas.append(ventana)
        resumen["leidos"] += resultado.leidos
        resumen["nuevas"] += resultado.nuevas
        resumen["sin_cambios"] += resultado.sin_cambios
        resumen["corregidas"] += resultado.corregidas
        resumen["reparseadas"] += resultado.reparseadas
        resumen["desplazadas"] += resultado.desplazadas
        resumen["lapidas"] += resultado.lapidas
        resumen["cuarentenados"] += resultado.cuarentenados
        resumen["reabiertas"] += resultado.reabiertas
        resumen["sustituidas"] += resultado.sustituidas
        log.info("proyeccion.ventana",
                 extra={"campos": {"fuente": "bdns", **resultado._asdict()}})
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
            # imprime rotulado, y sin él la única salida de una corrida parada
            # sería la palabra `None`.
            excedida.resumen = _parte_parcial(resumen)
            log.error("proyeccion.parada", extra={"campos": {
                "fuente": "bdns", "motivo": type(excedida).__name__, "ventana": ventana,
                **_campos_del_evento(excedida.resumen)}})
            raise

    log.log(logging.WARNING if resumen["fallos"] else logging.INFO, "proyeccion.rango",
            extra={"campos": {"fuente": "bdns", "desde": desde.isoformat(),
                              "hasta": hasta.isoformat(),
                              **_campos_del_evento(resumen)}})
    return resumen


def reprocesar_cuarentena(conn: psycopg.Connection, *, ventana: str | None = None) -> dict:
    """Reprocesa las filas de `cuarentena` pendientes (`resuelta_en IS NULL`),
    agrupadas por ventana, **reproyectando cada ventana entera**.

    `ventana=None` reprocesa todas las que tengan algo pendiente; una ventana
    concreta limita el reproceso a ella. Devuelve `{'ventanas', 'admitidas',
    'siguen_en_cuarentena', 'sin_id_origen', 'sin_observacion_vigente',
    'desplazadas', 'reabiertas', 'sustituidas', 'fallos'}`. `sustituidas`, como
    `reabiertas`, no reparte las pendientes: cuenta lo que las reproyecciones
    cerraron por haberlo vuelto a juzgar (B3), y ahí caen las
    `sin_observacion_vigente` y las `desplazadas`.

    Transacción: la de cada reproyección, más un `commit` por ventana. No sale a
    la red.

    **Una fila se cierra admitida si y sólo si ESTA reproyección la ha escrito de
    verdad en `concesion`, desde la MISMA observación que la cuarentena
    señaló**, por su coordenada L0 completa (ver `_Coordenada`). La marca la
    pone la propia reproyección dentro de su transacción; aquí sólo se
    clasifica. Una fila cuya `pagina` ya no tiene la observación que guardó
    cuenta en `sin_observacion_vigente` sin más comprobación, y desde B3 su
    propia reproyección la ha cerrado **sustituida** (`marcar_sustituida`): el
    registro tiene ya su juicio sobre la observación vigente, y la fila no
    queda abierta para siempre. Una fila cuya copia la reproyección contó como
    `desplazada` (otro día habla por esa concesión) cuenta en `desplazadas`, y la
    reproyección también la ha cerrado sustituida (diseño B6 §2.4). De las demás
    que no se escribieron, `siguen_en_cuarentena` son las que conservan su `id_origen` y
    `sin_id_origen` las que no dejaron leer ni su `id` -- que se reconcilian
    igual en cuanto se escriben; lo que falta es el `id` para ir a mirarlas.
    Una fila de otro parser sobre la observación vigente cae ahí también: la
    reproyección la ha cerrado sustituida y ha abierto la de hoy, así que el
    registro sigue en cuarentena aunque la fila contada ya no esté abierta.
    Una ventana cuya reproyección lance un `ErrorIngesta` cuenta en `fallos` y
    sus pendientes se dejan tal cual, sin repartir, porque no se sabe cómo
    están. `_NO_SE_ANOTA` sube en crudo, igual que en `proyectar`.

    Por qué reproyecta la ventana entera y no un lote con los registros
    arreglados: el paso de lápidas de `guardar_concesiones` cierra todo `id`
    vigente de la ventana que no venga en el lote, así que un lote parcial
    enterraría el resto. `reabiertas` no es un reparto de las pendientes sino lo
    que las reproyecciones encontraron por su cuenta, y se informa aquí porque
    "algo que dabas por arreglado no lo está" es lo primero que necesita saber
    quien ejecuta este camino."""
    pendientes = concesiones_versionadas.cuarentena_pendiente(conn, ventana=ventana)
    ventanas = sorted({fila.ventana for fila in pendientes})

    resumen = {
        "ventanas": 0,
        "admitidas": 0,
        "siguen_en_cuarentena": 0,
        "sin_id_origen": 0,
        "sin_observacion_vigente": 0,
        "desplazadas": 0,
        "reabiertas": 0,
        "sustituidas": 0,
        "fallos": 0,
    }

    for v in ventanas:
        pendientes_de_v = [fila for fila in pendientes if fila.ventana == v]
        try:
            resultado, pasada = _proyectar_ventana_con_detalle(conn, v)
        except _NO_SE_ANOTA:
            raise
        except ErrorIngesta as exc:
            resumen["fallos"] += 1
            log.error("proyeccion.ventana_fallida", extra={"campos": {
                "fuente": "bdns", "ventana": v, "motivo": type(exc).__name__,
                "reprocesando": True}})
            continue

        resumen["reabiertas"] += resultado.reabiertas
        resumen["sustituidas"] += resultado.sustituidas
        for fila in pendientes_de_v:
            if pasada.paginas_vigentes.get(fila.pagina) != (fila.page_size, fila.fetched_at):
                resumen["sin_observacion_vigente"] += 1
                continue
            coordenada = (fila.page_size, fila.pagina, fila.posicion, fila.fetched_at)
            if coordenada in pasada.escritas:
                # La marca ya la puso la reproyección, dentro de SU transacción
                # y con el mismo criterio. Aquí sólo se cuenta: repetirla sería
                # una segunda copia de la decisión, confirmada en otra
                # transacción que la escritura que la justifica.
                resumen["admitidas"] += 1
            elif coordenada in pasada.desplazadas:
                # También la cerró la reproyección, sustituida: no sigue en
                # cuarentena aunque su `id_origen` siga ahí.
                resumen["desplazadas"] += 1
            elif fila.id_origen is None:
                resumen["sin_id_origen"] += 1
            else:
                resumen["siguen_en_cuarentena"] += 1
        conn.commit()
        resumen["ventanas"] += 1

    return resumen


def _informar(resultado: ResultadoVentana) -> None:
    """Una línea por ventana, según se confirma. Escribe en la salida estándar."""
    print(
        f"{resultado.ventana}: {resultado.leidos} leídos, "
        f"{resultado.nuevas} nuevas, {resultado.sin_cambios} sin_cambios, "
        f"{resultado.corregidas} corregidas, {resultado.reparseadas} reparseadas, "
        f"{resultado.desplazadas} desplazadas, {resultado.lapidas} lapidas, "
        f"{resultado.cuarentenados} cuarentenados, "
        f"{resultado.reabiertas} reabiertas, {resultado.sustituidas} sustituidas"
    )


_USO_ACEPTAR_MERMA = (
    'uso: python -m boe_agent.comandos.proyeccion --aceptar-merma AAAA-MM-DD TOTAL "motivo" '
    "(TOTAL: el total que declara la fuente para el día, o 0 si lo declara vacío)"
)


def _argumentos_de_aceptar_merma(argumentos: Sequence[str]) -> tuple[str, int, str] | None:
    """`(ventana, total, motivo)` si `argumentos` es la orden `--aceptar-merma`
    y está bien formada; `None` si es otra orden. Sale con `SystemExit` (el uso)
    si la orden es ésa pero le faltan o le sobran argumentos, el día no es una fecha,
    el total no es un entero no negativo o el motivo está en blanco. No toca la base:
    se llama antes de conectar."""
    if not argumentos or argumentos[0] != "--aceptar-merma":
        return None
    if len(argumentos) != 4:
        raise SystemExit(_USO_ACEPTAR_MERMA)
    _, texto_del_dia, texto_del_total, motivo = argumentos
    try:
        ventana = date.fromisoformat(texto_del_dia).isoformat()
    except ValueError:
        raise SystemExit(
            f"{texto_del_dia!r} no es una fecha AAAA-MM-DD. {_USO_ACEPTAR_MERMA}"
        ) from None
    if not (texto_del_total.isascii() and texto_del_total.isdigit()):
        raise SystemExit(
            f"{texto_del_total!r} no es un total (un entero, 0 o más). {_USO_ACEPTAR_MERMA}"
        )
    if not motivo.strip():
        raise SystemExit(f"el motivo no puede estar en blanco. {_USO_ACEPTAR_MERMA}")
    return ventana, int(texto_del_total), motivo.strip()


def _main() -> None:
    """Punto de entrada: aplica las migraciones pendientes y proyecta un
    rango de días -- o reprocesa la cuarentena pendiente, o aplica la merma que
    una persona acepta -- contra la base
    configurada en `BOE_AGENT_DSN`. Antes de aplicar toma el cerrojo de
    corrida; si otra corrida lo tiene, el comando sale con 3
    (`registro.correr`).

    Un script, no un CLI: sin argparse, sin opciones.

        python -m boe_agent.comandos.proyeccion AAAA-MM-DD AAAA-MM-DD
        python -m boe_agent.comandos.proyeccion --reprocesar-cuarentena
        python -m boe_agent.comandos.proyeccion --aceptar-merma AAAA-MM-DD TOTAL "motivo"

    `--aceptar-merma` es para un día que la regla automática no aplica solo (una
    merma por encima de su cota, o un día que la fuente declara vacío) y que una
    persona ha comprobado en la fuente: escribe la aceptación y proyecta ese día en
    una transacción (`aceptar_merma_y_proyectar`). Sale distinto de cero, sin
    escribir nada, si TOTAL no es el del recorte vigente ni 0, si el libro de
    conteos lo desmiente (una sonda posterior al recorte con otro total) o si es un 0
    y la última fila del libro posterior a L0 no dice que la fuente declaró 0
    (diseño B6 §2.3).

    Sale con código distinto de cero si alguna ventana falló, y también si habló
    la cuota de rango, que tiene **dos** desenlaces y se imprimen distinto:
    PARCIAL si la corrida se paró a mitad, COMPLETO PERO POR ENCIMA DE LA CUOTA
    si el rango se intentó entero y terminó sucio.

    Por qué: los dos salen distinto de cero, y lo que cambia es qué tiene que
    hacer el operador. Los argumentos se validan **antes** de conectar, para que
    un uso incorrecto no haya tocado la base."""
    aceptar = _argumentos_de_aceptar_merma(sys.argv[1:])
    reprocesar = sys.argv[1:] == ["--reprocesar-cuarentena"]
    if aceptar is None and not reprocesar:
        if len(sys.argv) != 3:
            raise SystemExit(
                "uso: python -m boe_agent.comandos.proyeccion AAAA-MM-DD AAAA-MM-DD "
                '[o --reprocesar-cuarentena, o --aceptar-merma AAAA-MM-DD TOTAL "motivo"]'
            )
        desde = date.fromisoformat(sys.argv[1])
        hasta = date.fromisoformat(sys.argv[2])

    conn = abrir()
    try:
        if aceptar is not None:
            ventana_aceptada, total_aceptado, motivo = aceptar
            try:
                resultado = aceptar_merma_y_proyectar(
                    conn,
                    ventana=ventana_aceptada,
                    total_elements=total_aceptado,
                    motivo=motivo,
                )
            except _NO_SE_ANOTA:
                raise
            except ErrorIngesta as exc:
                raise SystemExit(
                    f"no se aceptó la merma de {ventana_aceptada}, no se escribió nada: "
                    f"{describir(exc)[:LARGO_DEL_ERROR]}"
                ) from exc
            _informar(resultado)
            return
        if reprocesar:
            resumen = reprocesar_cuarentena(conn)
            print(resumen)
            if resumen["fallos"]:
                raise SystemExit(f"{resumen['fallos']} ventana(s) fallaron al reprocesar")
            return

        try:
            resumen = proyectar(conn, desde, hasta, al_completar=_informar)
        except CuotaDeCuarentenaDeRangoExcedida as excedida:
            # Una corrida parada a mitad no puede imprimir lo mismo que una
            # entera: un rango que se intentó entero y terminó sucio no es
            # incompleto, y llamarlo PARCIAL manda al operador a reanudar por
            # una ventana que no existe.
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
    from boe_agent.comandos import registro

    registro.correr("proyeccion", _main, argumentos=sys.argv[1:])
