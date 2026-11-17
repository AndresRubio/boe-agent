"""L1 de concesiones: el almacén versionado, y la cuarentena de lo que no se
pudo normalizar.

Capa `db/`. **No parsea nada**: recibe `Concesion` ya normalizadas y decide
qué hacer con cada una frente a lo que la tabla sostiene. No sale a la red:
ninguna función recibe un `Cliente`.

Invariantes:
- Una fila por **versión**: `id` no es la clave primaria, la vigente es la de
  `valid_to IS NULL`, y una desaparición es una lápida, nunca un `DELETE`.
- Sin cambios si y sólo si coinciden los **dos** hashes: `content_hash` (la
  fuente corrigió el registro) y `fila_hash` (el parser produce otra cosa).
  De ahí que `corregida` y `reparseada` sean dos estados y no uno.
- `parser_version` es la versión que produjo **por primera vez** esos valores;
  no se toca cuando un parser nuevo reproduce los mismos.
- Una concesión que L0 sostiene bajo dos días vive en L1 bajo el de su
  observación **más nueva**: la copia más vieja se cuenta como `desplazada` y
  no se escribe, así que proyectar el día viejo no la mueve hacia atrás. Si el
  otro día no se puede leer, no se sabe cuál manda y la ventana no se escribe:
  `DiaAjenoIlegible` (diseño B6 §2.4).
- Transacción: del llamante, también cuando se lanza.

Spec: `docs/superpowers/specs/storage/05-versionado.md`.
"""

from collections.abc import Callable, Collection, Mapping
from datetime import date, datetime
from decimal import Decimal
from typing import Any, NamedTuple, NoReturn

import psycopg
from psycopg import sql
from psycopg.types.json import Jsonb

from boe_agent.db import paginas_redactadas
from boe_agent.db.entidades import Cuota
from boe_agent.db.paginas_redactadas import TABLA as TABLA_L0
from boe_agent.dominio.errores import ErrorIngesta, ParadaDura
from boe_agent.dominio.nif import extraer_nif
from boe_agent.dominio.mascara import MASCARA, contiene_mascara, es_mascara_inicial
from boe_agent.parseo.concesiones import (
    INVARIANTE_VALOR_FUERA_DE_RANGO,
    PARSER_VERSION,
    Concesion,
    PersonaFisicaEnL1,
)

#: Las dos tablas de las que este módulo es dueño. Se componen con
#: `sql.Identifier`, igual que en el resto de `db/`. Son públicas porque quien
#: las lea --la conciliación, entre otros-- tiene que derivar el nombre de
#: aquí: dos copias de un nombre de tabla divergen el día que una cambia.
TABLA = "concesion"
CUARENTENA = "cuarentena"

#: Las columnas que este módulo **escribe** en `concesion`, derivadas y no
#: escritas a mano: pedir `Concesion._fields` es pedir los campos que ese tipo
#: declara, en su orden, y los valores salen de `tuple(concesion)`, que es ese
#: mismo orden por construcción. Las que faltan las pone la base por defecto.
COLUMNAS_INSERTABLES = Concesion._fields + ("source_url", "parser_version")

#: Todas las columnas de una fila de `concesion`, en el orden de la migración:
#: es lo que devuelve `vigentes`. Atada contra el catálogo de la base, no
#: contra el texto de la migración.
COLUMNAS_VERSION = (
    ("version_id",)
    + Concesion._fields
    + ("valid_from", "valid_to", "ingested_at", "source_url", "parser_version")
    # `0017` (unidad P2): generada, así que se lee y nunca se escribe --
    # no está en `COLUMNAS_INSERTABLES` ni puede estar (`GeneratedAlways`).
    + ("retraso_publicacion",)
)

#: Los tres desenlaces de `poner_en_cuarentena`, que **los tres** significan
#: "al volver hay una fila pendiente para este grano": no había y se escribió,
#: ya había y sigue pendiente (cero escrituras), o había una resuelta y el
#: mismo grano ha vuelto a romperse. El tercero es un hecho del que informar.
CUARENTENA_INSERTADA = "insertada"
CUARENTENA_REPLAY = "replay"
CUARENTENA_REABIERTA = "reabierta"

#: Los tres, para que un llamante pueda comprobar que el desenlace que le
#: han devuelto es uno de los que sabe tratar en vez de dar por hecho que
#: lo es.
DESENLACES_DE_CUARENTENA = frozenset(
    {CUARENTENA_INSERTADA, CUARENTENA_REPLAY, CUARENTENA_REABIERTA}
)

#: Fracción de lo vigente de una ventana que una proyección tiene que
#: **conservar** para que se le deje poner lápidas; por debajo,
#: `VentanaMenguada` y no se escribe nada. Constante propia y no un import de
#: `taxonomias`: que coincidan hoy es un hecho, no una dependencia.
UMBRAL_MERMA = 0.8

#: Suelo por debajo del cual no se juzga la merma. Derivado, no elegido: con
#: el umbral en 80 %, una sola lápida --el caso ordinario-- deja los
#: supervivientes por debajo en cuanto la ventana sostiene menos de
#: `1 / (1 - UMBRAL_MERMA)` = 5 versiones.
#:
#: El hueco que deja: una ventana de cuatro registros o menos puede quedar
#: enterrada del todo sin que esta guarda diga nada; ahí la vigilan `LoteVacio`
#: e `ids_cuarentenados`.
MINIMO_PARA_JUZGAR_MERMA = 5

ESTADO_NUEVA = "nueva"
ESTADO_SIN_CAMBIOS = "sin_cambios"
ESTADO_CORREGIDA = "corregida"
ESTADO_REPARSEADA = "reparseada"
#: Lo decide L0, con los hashes sin mirar: la copia de esta ventana es más vieja
#: que la que L1 guarda bajo otro día, y no se escribe (diseño B6 §2.4). Un otro
#: día que L0 no puede leer no es `desplazada`: la ventana lanza `DiaAjenoIlegible`.
ESTADO_DESPLAZADA = "desplazada"
ESTADO_LAPIDA = "lapida"

#: Nombre del contador del reparto para cada estado. Explícito y en un solo
#: sitio: con dos listas sueltas, un estado nuevo suma sobre una clave que
#: nadie lee y el reparto informa de menos filas de las que se tocaron.
_CONTADOR = {
    ESTADO_NUEVA: "nuevas",
    ESTADO_SIN_CAMBIOS: "sin_cambios",
    ESTADO_CORREGIDA: "corregidas",
    ESTADO_REPARSEADA: "reparseadas",
    ESTADO_DESPLAZADA: "desplazadas",
    ESTADO_LAPIDA: "lapidas",
}

#: El estado frente a la versión vigente, por `(¿coincide content_hash?,
#: ¿coincide fila_hash?)`: las cuatro combinaciones escritas y ninguna
#: implícita. Sin `fila_hash` en la clave, un arreglo del parser informa "sin
#: cambios" y la fila mal parseada se queda en disco. `nueva` no está aquí:
#: no hay vigente con la que comparar.
_ESTADO_POR_HASHES = {
    (True, True): ESTADO_SIN_CAMBIOS,
    (False, True): ESTADO_CORREGIDA,
    (False, False): ESTADO_CORREGIDA,
    (True, False): ESTADO_REPARSEADA,
}

#: Vacío: lo que la fuente podía disparar lo replica este módulo en Python
#: (`RESTRICCIONES_ESPEJADAS_EN_PYTHON`) y sale por el canal de `rechazos`. No
#: afirma que la fuente no pueda producir una fila inescribible -- puede, y la
#: respuesta a eso no es una violación de restricción. Sigue existiendo porque
#: la red de completitud lo lee: quien añada una restricción decide de qué lado
#: cae, y un nombre puesto aquí sin traducción sube en crudo.
RESTRICCIONES_DE_LA_FUENTE: frozenset[str] = frozenset()

#: Las que sólo pueden saltar por un **fallo de este código** (o del parser que
#: le da de comer). Se reetiquetan como `FilaIncoherente`. Están todas las de
#: las dos tablas y no sólo las CHECK: filtrar por `contype = 'c'` dejaría
#: fuera el índice que sostiene "una sola versión vigente por id".
RESTRICCIONES_DE_ESTE_CODIGO = frozenset(
    {
        # -- `concesion` --------------------------------------------------
        # Identity: sólo puede chocar si algo escribe `version_id` a mano.
        "concesion_pkey",
        # Dos versiones vigentes del mismo `id`: el cierre de la anterior
        # no se emitió, o el lote traía el `id` repetido (que esta función
        # ya rechaza antes de escribir nada).
        "concesion_id_actual_idx",
        # Nuestra propia función de hash rota -- mismo razonamiento que
        # `l0_paginas_hash_es_sha256_hex`.
        "concesion_hash_es_sha256_hex",
        "concesion_fila_hash_es_sha256_hex",
        # `valid_from`/`valid_to` los pone este módulo con `now()`.
        "concesion_vigencia_coherente",
        # El parser ya manda a cuarentena el importe negativo o no finito
        # (`INVARIANTE_VALOR_FUERA_DE_RANGO`).
        "concesion_importes_no_negativos",
        # `ayuda_supera_importe` es una FUNCIÓN de las otras dos columnas,
        # y quien la calcula es el parser.
        "concesion_bandera_coherente",
        # De ESTE código aunque el valor venga de BDNS: para cuando la base
        # pudiera ver un `idPersona` no positivo, el espejo de
        # `_revisar_escribible` ya lo ha mandado a `cuarentena`. Que la base
        # lo rechace significa que el espejo se quedó corto.
        "concesion_id_persona_positivo",
        # Todas las de cadena vacía: el parser ya las manda a cuarentena.
        "concesion_cod_concesion_no_vacio",
        "concesion_beneficiario_no_vacio",
        "concesion_instrumento_raw_no_vacio",
        "concesion_numero_convocatoria_no_vacio",
        "concesion_convocatoria_no_vacio",
        "concesion_nivel1_no_vacio",
        "concesion_nivel2_no_vacio",
        "concesion_nivel3_no_vacio",
        "concesion_nif_beneficiario_no_vacio",
        # `source_url` y `parser_version` no vienen de la fuente en
        # absoluto: los pone este módulo.
        "concesion_source_url_no_vacio",
        "concesion_parser_version_no_vacio",
        # Las dos de la máscara: ver `RESTRICCIONES_ESPEJADAS_EN_PYTHON`.
        "concesion_beneficiario_no_enmascarado",
        "concesion_nif_beneficiario_no_enmascarado",
        # -- `cuarentena` -------------------------------------------------
        "cuarentena_pkey",
        # La `ventana` la fabrica la aritmética de fechas del barrido.
        "cuarentena_ventana_es_iso",
        # Las coordenadas salen de L0 a través de nuestro propio código.
        "cuarentena_pagina_no_negativa",
        "cuarentena_posicion_no_negativa",
        "cuarentena_page_size_positivo",
        # El conjunto cerrado es `parseo.concesiones.INVARIANTES`.
        "cuarentena_invariante_valido",
        "cuarentena_detalle_no_vacio",
        "cuarentena_fuente_no_vacio",
        "cuarentena_endpoint_no_vacio",
        "cuarentena_parser_version_no_vacio",
        "cuarentena_detalle_no_enmascarado",
        "cuarentena_parcial_no_enmascarado",
        "cuarentena_resuelta_despues",
        # El grano lo absorbe `ON CONFLICT DO NOTHING`; si aun así salta,
        # es que el `ON CONFLICT` dejó de nombrarlo.
        "cuarentena_grano",
        # Un puntero colgante a L0: las coordenadas las pasamos nosotros.
        "cuarentena_l0_paginas_fk",
    }
)

#: Los índices que **no restringen nada**: no son únicos, así que ninguna
#: escritura puede violarlos y `_traducir` no los verá jamás. Se clasifican
#: aparte porque la red de completitud pregunta también a `pg_index`, y
#: meterlos en el otro cajón afirmaría que una violación suya es un bug.
INDICES_QUE_NO_RESTRINGEN = frozenset(
    {
        # Sirve al filtro por ventana del paso de lápidas; su medición con
        # denominador vive en la migración que lo crea.
        "concesion_fecha_concesion_actual_idx",
        # `0018` (unidad P3): el GIN de expresión que sirve a
        # `buscar_convocatorias`, parcial sobre las vigentes. No es único.
        "concesion_busqueda_idx",
        # `0040` (CH-2): el orden del `DISTINCT ON` de lo retirado en
        # `v_cobertura`, con las columnas que lee. No es único.
        "concesion_por_codigo_idx",
        # `0046` (ALM-3): las vigentes sin NIF y las vigentes con NIF, por
        # `id_persona`, para la tabla de búsqueda de `v_concesion_clave`.
        # Parciales y no únicos.
        "concesion_id_persona_sin_nif_actual_idx",
        "concesion_id_persona_con_nif_actual_idx",
    }
)

#: PostgreSQL no admite el byte `NUL` en una columna `text` y psycopg lo
#: rechaza con `DataError`, que no es `IntegrityError` ni una restricción: ni
#: pasa por `_traducir` ni lo ve ningún test contra `pg_constraint`. `json`
#: sí lo acepta, así que llega desde la fuente. Sale por `Rechazo`.
_NUL = "\x00"

#: Las CHECK del esquema que **este módulo replica en Python**, con el mismo
#: predicado y sobre las mismas columnas, para que la fuente no pueda
#: dispararlas nunca. El espejo vive en `_revisar_escribible` (para
#: `concesion`) y en `_sanear_para_cuarentena` (para `cuarentena`).
#:
#: **Un espejo y no la traducción de la excepción** porque el filtro de
#: alcance mira `strip().startswith("*")` y la CHECK mira `'%*%'`: el hueco
#: entre los dos predicados son los asteriscos no iniciales, que en un nombre
#: de organización producen una `Concesion` válida que la base rechaza.
#: Decidido en Python, antes de tocar la base, donde sí se tiene el valor:
#:
#: - asterisco **inicial** (tras `strip()`) -> es el patrón de enmascarado de
#:   BDNS: `PersonaFisicaEnL1` en crudo, se aborta, y **nunca** a cuarentena.
#: - asterisco en **cualquier otra posición** -> `Rechazo`: la fila no se
#:   escribe y el conductor la manda a cuarentena, sin abortar la ventana.
#:
#: Sólo en las columnas que llevan la CHECK: replicarla en las demás sería más
#: estricto que el esquema. El carácter y los predicados se importan de
#: `dominio.mascara`, la única definición, y que el espejo y el esquema
#: coincidan se comprueba contra una Postgres real: esa igualdad es lo único
#: que sostiene que `RESTRICCIONES_DE_LA_FUENTE` esté vacío.
RESTRICCIONES_ESPEJADAS_EN_PYTHON = frozenset(
    {
        "concesion_beneficiario_no_enmascarado",
        "concesion_nif_beneficiario_no_enmascarado",
        "cuarentena_detalle_no_enmascarado",
        "cuarentena_parcial_no_enmascarado",
        # La espeja la quinta comprobación de `_revisar_escribible`: una fila
        # con `id_persona <= 0` va a `cuarentena` en vez de abortar la
        # ventana, y la base nunca llega a verla.
        "concesion_id_persona_positivo",
    }
)

#: Las columnas de `Concesion` sobre las que corre el espejo de la máscara, y
#: **sólo** ésas: las dos que llevan `CHECK ... NOT LIKE '%*%'`.
_COLUMNAS_CON_CHECK_DE_MASCARA = ("beneficiario_raw", "nif_beneficiario")

#: El rango de **cada columna entera escribible** de las dos tablas, leído de
#: su TIPO: aquí no hay CHECK que replicar, el límite es el tipo. Los `int` de
#: Python no tienen tamaño y el parser sólo comprueba `isinstance`, así que un
#: `id` por encima de `2**63-1` produce una `Concesion` válida que Postgres
#: rechaza con `DataError` -- ni `IntegrityError` ni `ErrorIngesta`.
#:
#: La lista está atada al catálogo: una red de completitud pregunta a
#: `pg_attribute` qué columnas enteras tienen de verdad las dos tablas, exige
#: que el conjunto coincida exactamente con estas claves y que cada rango
#: coincida con el ancho de su tipo. Quedan fuera las `IDENTITY`, que las
#: genera Postgres, y las excluye el catálogo y no una lista de nombres.
_BIGINT = (-(2**63), 2**63 - 1)
_INTEGER = (-(2**31), 2**31 - 1)

_RANGOS_ENTEROS: dict[tuple[str, str], tuple[int, int]] = {
    (TABLA, "id"): _BIGINT,
    (TABLA, "id_persona"): _BIGINT,
    (TABLA, "id_convocatoria"): _BIGINT,
    (TABLA, "instrumento"): _INTEGER,
    (CUARENTENA, "page_size"): _INTEGER,
    (CUARENTENA, "pagina"): _INTEGER,
    (CUARENTENA, "posicion"): _INTEGER,
    (CUARENTENA, "id_origen"): _BIGINT,
}


class Rechazo(NamedTuple):
    """Una `Concesion` que el esquema de `concesion` no admite y que por
    tanto **no se escribe**, con el motivo ya listo para
    `poner_en_cuarentena`.

    **Lo que el conductor tiene que hacer**: una llamada a
    `poner_en_cuarentena` por cada `Rechazo`, con las coordenadas L0 del
    registro. Si no lo hace, el registro no queda en ninguna parte -- el
    reparto lo cuenta, y contar no es dejar constancia.

    Por qué viaja de vuelta en vez de subir como excepción: una fila
    inescribible es un hecho sobre **esa fila**, no sobre la ventana, y abortar
    la ventana por ella deja el día improyectable para siempre. `detalle` se
    construye aquí y no copia el valor ofensor, porque ese texto es justo lo
    que no puede persistirse y una fila de cuarentena también es persistencia."""

    id: int
    invariante: str
    detalle: str


class LoteVacio(ErrorIngesta):
    """La proyección de una ventana que L1 **ya sostiene** produjo cero
    registros, así que no se escribe nada.

    Un lote vacío sobre una ventana que L1 **tampoco** sostiene no es un error.
    La guarda mira las versiones **vigentes**, no las filas que haya: una
    ventana ya enterrada del todo no sostiene nada, y lanzar para siempre la
    dejaría sin poder reproyectarse nunca.

    **Se rechaza salvo que la cota de la merma lo cubra**: el conductor da
    `lapidas_consentidas`, y un lote vacío sobre una ventana cuyas versiones
    vigentes no superan esa cifra pasa al paso de lápidas. Sobre más versiones,
    sigue rechazándose. Cuándo la cota es mayor que 0 lo decide el conductor
    (diseño B6 §2.2).

    Por qué: un lote vacío creído pone lápida al día entero --el paso de
    lápidas cierra todo lo vigente que no venga en el lote-- y la pasada
    siguiente lo reinserta entero, fabricando un historial de correcciones que
    nunca ocurrió. El historial es lo único que este almacén aporta.
    """


class VentanaAjena(ErrorIngesta):
    """Alguna concesión del lote tiene una `fecha_concesion` distinta de
    la ventana que se está guardando. No se escribe nada.

    Es una anomalía de la fuente y no un bug nuestro: BDNS descarta en silencio
    los parámetros que no reconoce.

    Por qué: sin esta guarda, un registro de otro día colado en la ventana hace
    que el paso de lápidas dé por ausentes a los registros reales del día y los
    entierre a todos, por una puerta que `LoteVacio` no vigila. Que
    `ingerir_dia` tenga su propia versión un nivel más arriba no la hace
    redundante: L1 se reproyecta desde L0 sin volver a pasar por allí.
    """


class VentanaMenguada(ErrorIngesta):
    """El paso de lápidas iba a enterrar tantas versiones vigentes de la
    ventana que lo que sobrevive queda por debajo de `UMBRAL_MERMA`. No se
    escribe nada.

    Cuenta supervivientes, no llegadas: los ids que quedan vigentes tras
    escribir el lote, frente a los que había justo antes del paso de lápidas.
    Un `id` `corregido` o `reparseado` sobrevive --su versión anterior se
    cerró, pero hay una nueva-- así que sólo cuentan las lápidas.

    **Si la desaparición fuera real**, esta guarda la rechaza salvo que la
    cota de la merma la cubra, y bajar `UMBRAL_MERMA` para que quepa un caso no
    es la salida. El conductor da la cota, `lapidas_consentidas`: la guarda
    calla mientras las lápidas a poner no pasen de esa cifra, y con más se
    comporta como siempre. Cuándo la cota es mayor que 0 lo decide el conductor
    (diseño B6 §2.2).

    Por qué: `LoteVacio` mira "¿viene algo?" y `VentanaAjena` "¿es de este
    día?"; ninguna mira **cuánto** se está a punto de enterrar. Es la red por
    si hay una puerta más al mismo daño: pregunta por el cuánto, no por el por
    qué, así que no depende de conocer el mecanismo.
    """


class DiaAjenoIlegible(ErrorIngesta):
    """Una concesión de la ventana tiene su versión vigente fechada en otro día y
    L0 no puede leer ese otro día (sin observaciones, o su recorte no cuadra), así
    que no se sabe qué copia es más nueva. No se escribe nada.

    **Es transitorio**: el conductor lo anota como fallo de la ventana y la tubería
    la deja en `sin_proyectar` hasta que el otro día se lea otra vez, y entonces la
    proyecta con una respuesta (diseño B6 §2.4).

    Por qué no cuenta la copia como `desplazada`: si el otro día se proyecta después
    sin la concesión, su versión vigente recibe la lápida y esta ventana, cuya L0 no
    se mueve, no se reproyecta: la concesión se pierde de L1 mientras el recorte de
    L0 la guarda."""


class IdRepetido(ErrorIngesta):
    """La ventana entrega el mismo `id` más de una vez, así que no hay una
    sola versión que guardar para ese id. No se escribe nada.

    **Es una anomalía de la FUENTE, no un bug nuestro**, y por eso es una clase
    aparte de `FilaIncoherente` --que el conductor lista entre los bugs que no
    se anotan--: se anota como fallo de esa ventana y el barrido sigue, igual
    que `VentanaAjena`. Nada en L0 lo impediría: un registro repetido en dos
    páginas cuadra contra `total_elements` igual que dos distintos.

    Por qué: es una guarda de **diagnóstico** y no de seguridad. Sin ella
    `concesion_id_actual_idx` rechaza el segundo ejemplar igual, pero culpando
    al parser y al esquema en vez de decir que la ventana trajo el mismo
    registro dos veces.
    """


class FilaIncoherente(ParadaDura):
    """La fila que se iba a escribir incumple una restricción de
    `concesion` o de `cuarentena`.

    **Esto describe un bug nuestro, y aun así se reetiqueta** -- lo contrario
    de lo que hace `paginas_redactadas.guardar_pagina`: en L1 no hay anomalías
    de la fuente que puedan violar una restricción, porque el parser ya las
    convirtió en filas de cuarentena antes de llegar aquí.

    **Que sea `ErrorIngesta` no la convierte en algo de lo que informar.** Quien
    conduzca la proyección tiene que ponerla en su lista de bugs que no se
    anotan; si la anota y sigue, habrá convertido una divergencia entre el
    parser y el esquema en una ventana "procesada".

    Una restricción **sin clasificar** sube en crudo, que es la dirección
    segura. Un `NOT NULL` también, pero por otro motivo: no tiene nombre de
    restricción, así que `exc.diag.constraint_name` llega a `None` y no hay
    nada por lo que clasificarlo.

    Por qué reetiquetar: una `CheckViolation` desnuda dice el nombre de la
    restricción y nada más; esto dice además qué ventana y qué fila.
    """


class FilaCuarentena(NamedTuple):
    """Una fila de `cuarentena` entera, con nombre y no por posición.

    Es también **la única fuente de verdad del orden de columnas** de las
    consultas de cuarentena de este módulo: el `SELECT` se arma con
    `FilaCuarentena._fields`, uno a uno con `sql.Identifier`, en vez de con una
    cadena escrita a mano que podría desincronizarse del `NamedTuple` que la
    interpreta.

    Por qué lleva las seis coordenadas de L0: `cuarentena` guarda una
    referencia y nunca una copia, y esa decisión sólo se sostiene si las
    coordenadas resuelven a una única fila de `l0_paginas`."""

    id: int
    fuente: str
    endpoint: str
    ventana: str
    page_size: int
    pagina: int
    fetched_at: datetime
    posicion: int
    id_origen: int | None
    invariante: str
    detalle: str
    parcial: dict | None
    parser_version: str
    detectada_en: datetime
    resuelta_en: datetime | None


def _exigir_transaccion(conn: psycopg.Connection, funcion: str) -> None:
    """`ValueError` si `conn.autocommit` es True. Precondición común a todo lo
    que escribe aquí.

    Por qué: sin `autocommit=False` no hay transacción que el llamante
    controle, y la atomicidad "una ventana, un commit" dejaría de existir sin
    que nada fallara."""
    if conn.autocommit:
        raise ValueError(
            f"{funcion} necesita una conexión con autocommit=False: la "
            f"transacción es responsabilidad de quien llama, y con "
            f"autocommit=True no hay ninguna que controlar"
        )


def _texto_sucio(valor: object) -> bool:
    """¿Hay un carácter de máscara o un `NUL` en alguna cadena de `valor`,
    por anidada que esté?

    Por qué recorre la **estructura** (claves y valores de un `dict`, elementos
    de una lista) y no su serialización: `json.dumps` escapa el `NUL`, así que
    buscarlo en el texto serializado nunca lo encuentra."""
    if isinstance(valor, str):
        return contiene_mascara(valor) or _NUL in valor
    if isinstance(valor, dict):
        return any(
            _texto_sucio(clave) or _texto_sucio(v) for clave, v in valor.items()
        )
    if isinstance(valor, (list, tuple)):
        return any(_texto_sucio(v) for v in valor)
    return False


def _revisar_escribible(concesion: Concesion) -> Rechazo | None:
    """El espejo en Python de lo que el esquema de `concesion` rechaza por
    el **valor** de un texto. Devuelve `None` si la fila es escribible, un
    `Rechazo` si no, y lanza `PersonaFisicaEnL1` si el valor lleva la
    máscara de BDNS en posición inicial. No toca la base.

    Cinco cosas comprueba, **en este orden y no en otro**, y ninguna es más
    estricta que el esquema:

    1. `es_mascara_inicial` en `beneficiario_raw` / `nif_beneficiario` ->
       `PersonaFisicaEnL1`. Va primero, y en una pasada propia sobre las dos
       columnas, porque **la restricción del propietario gana a cualquier otra
       clasificación**: entrelazado con las demás, una fila con un NUL *y* una
       máscara inicial saldría como `Rechazo`, o sea a cuarentena, que es
       justo lo que la Global Constraint 1 prohíbe.
    2. `contiene_mascara` en cualquier otra posición, en esas mismas dos
       columnas -- el espejo exacto de `NOT LIKE '%*%'`. `Rechazo`.
    3. `_NUL` en **cualquier** columna de texto: Postgres no lo admite en
       `text` en ninguna, así que aquí el "esquema" es el tipo y no una CHECK.
    4. Los enteros que no caben en su columna. Ver `_RANGOS_ENTEROS`.
    5. `id_persona <= 0`: no es del tipo ni del rango --cabe de sobra en un
       `bigint`--, es del **dominio**, porque `entidad` construye su clave
       primaria sobre este valor y la rechaza si no es positivo. Un cero
       escrito aquí dejaba esa dimensión sin poder construirse en cada
       reintento, con una `CheckViolation` cruda.

    Por qué corre antes de tocar la base: la excepción de Postgres no trae el
    valor, sólo el nombre de la restricción, y desde ahí los dos casos del
    asterisco son indistinguibles. Y por qué no es la única defensa: la lista
    no está acotada por nada legible en la migración, así que detrás está el
    fondo de red por clase de excepción de `_escribir_plan`.
    """
    # 1. La máscara inicial, primero y aparte.
    for campo in _COLUMNAS_CON_CHECK_DE_MASCARA:
        valor = getattr(concesion, campo)
        if isinstance(valor, str) and es_mascara_inicial(valor):
            raise PersonaFisicaEnL1(
                f"la concesión {concesion.id} trae un {campo} enmascarado "
                f"(empieza por {MASCARA!r}, el patrón con el que BDNS oculta "
                f"a las personas físicas): el filtro de alcance debía haberlo "
                f"descartado antes de L0, así que esto es un bug nuestro. No "
                f"se pone en cuarentena -- una fila de cuarentena también es "
                f"persistencia, y persistir a esa persona es lo que la "
                f"restricción prohíbe"
            )

    # 2. La máscara no inicial, en las mismas dos columnas.
    for campo in _COLUMNAS_CON_CHECK_DE_MASCARA:
        valor = getattr(concesion, campo)
        if isinstance(valor, str) and contiene_mascara(valor):
            return Rechazo(
                concesion.id,
                INVARIANTE_VALOR_FUERA_DE_RANGO,
                f"{campo} contiene el carácter de enmascarado de BDNS en la "
                f"posición {valor.index(MASCARA)}, que no es la primera: no "
                f"es el patrón con el que la fuente oculta a una persona "
                f"física (que va siempre al principio), pero la columna lo "
                f"rechaza igual. El valor original está en L0 y no se copia "
                f"aquí",
            )

    # 3. El NUL, en cualquier columna de texto.
    for campo, valor in zip(Concesion._fields, concesion, strict=True):
        if isinstance(valor, str) and _NUL in valor:
            return Rechazo(
                concesion.id,
                INVARIANTE_VALOR_FUERA_DE_RANGO,
                f"{campo} contiene un byte NUL (0x00) en la posición "
                f"{valor.index(_NUL)}: PostgreSQL no lo admite en una columna "
                f"text. El valor original está en L0",
            )

    # 5. El dominio de `id_persona`. Va antes que el rango porque el
    # diagnóstico es más específico: "no cabe en su columna" mandaría a
    # buscar un desbordamiento que no hay.
    if concesion.id_persona <= 0:
        return Rechazo(
            concesion.id,
            INVARIANTE_VALOR_FUERA_DE_RANGO,
            f"id_persona vale {concesion.id_persona}, que no es positivo: "
            f"`concesion_id_persona_positivo` lo rechaza, y la dimensión de "
            f"entidades construye su clave sobre este valor. El registro "
            f"original está en L0 y se puede reprocesar",
        )

    # 4. Los enteros fuera del rango de su columna.
    for (tabla, campo), (minimo, maximo) in _RANGOS_ENTEROS.items():
        if tabla != TABLA:
            continue
        valor = getattr(concesion, campo)
        if isinstance(valor, int) and not minimo <= valor <= maximo:
            return Rechazo(
                concesion.id,
                INVARIANTE_VALOR_FUERA_DE_RANGO,
                f"{campo} vale un entero que no cabe en su columna (el rango "
                f"admitido va de {minimo} a {maximo}): los int de Python no "
                f"tienen tamaño y el parser sólo comprueba el tipo, así que "
                f"la fila llega hasta aquí. El valor original está en L0",
            )

    return None


def _sanear_para_cuarentena(
    detalle: str, parcial: dict | None, coordenadas: str
) -> tuple[str, dict | None]:
    """El mismo espejo, del lado de `cuarentena`: si `detalle` o `parcial`
    llevan el carácter de máscara o un `NUL`, **no se persisten**. Devuelve el
    par ya saneado; no toca la base.

    No es una excepción y no es un silencio: la fila de cuarentena se escribe
    igual --que es lo que mantiene el registro visible y reprocesable-- pero
    con un `detalle` redactado que dice qué pasó y remite a L0. `parcial` se
    pone a `None` en vez de redactarse: hoy el parser nunca lo rellena, así que
    no hay una forma redactada que alguien vaya a leer.

    **Se mira la estructura, no su serialización**: `json.dumps` escapa el
    `NUL` en una secuencia de seis caracteres, así que buscarlo en el texto
    serializado es siempre falso y la fila llegaría a `jsonb` para que Postgres
    la rechace con `DataError`.

    Por qué redactar y no rechazar: un asterisco en el `detalle` de
    `instrumento_desconocido` --que incrusta el texto crudo de la fuente-- no
    dice nada sobre personas físicas, pero la CHECK lo rechaza y tiraría la
    fila de cuarentena, que es el único camino que le queda a ese registro. Y
    no se sanea carácter a carácter porque, si el texto FUERA el nombre
    enmascarado de una persona, quitarle los asteriscos persistiría el resto."""
    if not _texto_sucio(detalle) and not _texto_sucio(parcial):
        return detalle, parcial
    return (
        "detalle redactado: el texto de diagnóstico contenía el carácter "
        "con el que BDNS enmascara a las personas físicas, o un byte NUL, y "
        "no se persiste (Global Constraint 1). El registro crudo sigue en "
        f"L0, en {coordenadas}",
        None,
    )


def _rechazo_de_la_red(
    concesion: Concesion, exc: psycopg.errors.DataError
) -> Rechazo:
    """El `Rechazo` que produce el fondo de red: una fila que el motor
    rechazó por una vía que el espejo no previó. No toca la base.

    El detalle es a propósito **menos específico** que el del espejo: es la
    degradación que se compra a cambio de no tumbar la ventana.

    Por qué el mensaje del servidor sólo se copia si está limpio: para algunos
    SQLSTATE lleva dentro el valor que falló. Copiarlo sucio no haría daño
    --`_sanear_para_cuarentena` lo redactaría al escribirlo-- pero se llevaría
    por delante también la parte útil del mensaje."""
    primario = exc.diag.message_primary or ""
    if _texto_sucio(primario):
        primario = (
            "(mensaje del servidor omitido: contenía el carácter de máscara "
            "o un byte NUL)"
        )
    return Rechazo(
        concesion.id,
        INVARIANTE_VALOR_FUERA_DE_RANGO,
        f"PostgreSQL rechazó esta fila con {type(exc).__name__} (SQLSTATE "
        f"{exc.diag.sqlstate}): {primario}. Ninguna comprobación de este "
        f"módulo lo previó: lo ha recogido el fondo de red, que reinserta "
        f"fila a fila cuando el lote falla. El valor original está en L0",
    )


def _traducir(exc: psycopg.errors.IntegrityError, contexto: str) -> NoReturn:
    """Reetiqueta una violación de restricción según su nombre, o la deja
    subir en crudo si nadie la ha clasificado. Siempre lanza; ver
    `FilaIncoherente`.

    Por qué mete `exc.diag.message_detail` en el mensaje: es donde Postgres
    dice qué fila del lote falló, y eso es justamente lo que un `executemany`
    no puede decir desde Python."""
    nombre = exc.diag.constraint_name
    detalle = exc.diag.message_detail or ""
    if nombre in RESTRICCIONES_ESPEJADAS_EN_PYTHON:
        # Si la base dispara una de las espejadas es que el espejo y el
        # esquema han dejado de coincidir. No se dice "el filtro de alcance
        # ha fallado" ni se escala a `PersonaFisicaEnL1`: este punto no sabe
        # dónde está el asterisco, y el espejo, que sí, ya separó los casos.
        raise FilaIncoherente(
            f"{contexto}: la restricción {nombre} ha rechazado un valor que "
            f"el espejo en Python de este módulo daba por escribible. Los "
            f"dos predicados han dejado de coincidir: ver "
            f"RESTRICCIONES_ESPEJADAS_EN_PYTHON en "
            f"boe_agent.db.concesiones_versionadas. No "
            f"afirma nada sobre si había o no una persona física; eso lo "
            f"decide el espejo, por la posición del asterisco, antes de "
            f"llegar a la base. {detalle}"
        ) from exc
    if nombre in RESTRICCIONES_DE_ESTE_CODIGO:
        raise FilaIncoherente(
            f"{contexto}: incumple la restricción {nombre} de L1. Está "
            f"clasificada como algo que sólo puede saltar por un fallo de "
            f"este código o del parser que le da de comer, no por nada que "
            f"dijera la fuente: ver RESTRICCIONES_DE_ESTE_CODIGO en "
            f"boe_agent.db.concesiones_versionadas para qué la protege. {detalle}"
        ) from exc
    # Sin clasificar -- incluido cualquier `NOT NULL`, que no trae nombre
    # de restricción -- sube tal cual: ante la duda, que se vea.
    raise exc


#: Dónde se explica la cota que citan `VentanaMenguada` y `LoteVacio`. La regla
#: que la fija es del conductor, así que sus mensajes sólo dicen cuánto admite.
_DONDE_SE_EXPLICA_LA_COTA = "la cota la fija la proyección: diseño B6 §2.2"


def _verificar_merma_no_cubierta(
    cur: psycopg.Cursor,
    tabla: sql.Identifier,
    ventana: str,
    dia: date,
    lapidas: int,
    trajo: int,
    lapidas_consentidas: int,
) -> None:
    """`VentanaMenguada` si el paso de lápidas iba a enterrar más de lo que
    cubre la cota de la merma (`lapidas_consentidas`) y tanto que lo que
    sobrevive queda por debajo de `UMBRAL_MERMA`. Si las lápidas no pasan de la
    cota, vuelve sin mirar nada.

    Se llama con las lápidas ya calculadas y **antes** de emitir su UPDATE, así
    que al lanzar no hay ninguna lápida puesta -- pero sí el lote insertado,
    que deshace el `rollback` del llamante.

    `trajo` es el número de ids distintos que la ventana entregó, lote y
    cuarentenas del parser: es lo que separa "la ventana vino corta" de "vino
    llena pero de otros ids", que un recuento de lápidas a solas confunde.

    `lapidas_consentidas` es la cota que da el conductor: cuántas lápidas
    explica la merma que la fuente confirmó, o 0 (diseño B6 §2.2). Es todo o
    nada: por encima de la cota la guarda juzga el umbral como siempre, así que
    un fallo nuestro (un parser que entierra mil versiones de una ventana que
    encogió en una) no se cuela tras una merma pequeña. Por qué vuelve antes de
    contar: por debajo de la cota no hay nada que juzgar, y la consulta de
    vigentes sería trabajo para un veredicto que no se usa.

    Por qué cuenta los vigentes aquí en vez de recibir la cifra hecha: tiene
    que ser el estado **resultante**, con el lote de esta pasada ya escrito,
    porque un `id` `corregido` o `reparseado` sobrevive aunque su versión
    anterior se haya cerrado."""
    if lapidas <= lapidas_consentidas:
        return
    cur.execute(
        sql.SQL(
            "SELECT count(*) FROM {t} WHERE fecha_concesion = %s AND valid_to IS NULL"
        ).format(t=tabla),
        (dia,),
    )
    fila = cur.fetchone()
    assert fila is not None  # un agregado sin GROUP BY devuelve siempre una fila
    (vigentes_ahora,) = fila
    if vigentes_ahora < MINIMO_PARA_JUZGAR_MERMA:
        return
    supervivientes = vigentes_ahora - lapidas
    if supervivientes >= UMBRAL_MERMA * vigentes_ahora:
        return
    if trajo < UMBRAL_MERMA * vigentes_ahora:
        detalle = f"la ventana trajo {trajo} id(s) en total"
    else:
        detalle = (
            f"la ventana trajo {trajo} id(s), suficientes en número: la "
            f"merma no viene de que viniera corta sino de que sus ids no "
            f"son los que estaban vigentes"
        )
    raise VentanaMenguada(
        f"la proyección de {ventana!r} iba a poner lápida a {lapidas} de "
        f"las {vigentes_ahora} versiones vigentes de esa ventana, dejando "
        f"{supervivientes} por debajo del umbral de merma "
        f"({UMBRAL_MERMA:.0%}): {detalle}; la cota de la merma admite "
        f"{lapidas_consentidas} lápida(s) ({_DONDE_SE_EXPLICA_LA_COTA}); no se "
        f"escribe nada. Una ventana "
        f"que pierde de golpe casi todo lo que sostenía es, hasta que "
        f"alguien lo compruebe contra la fuente, indistinguible de un "
        f"fallo nuestro -- y la pasada siguiente reinsertaría lo enterrado "
        f"como `nuevas`, fabricando un historial que nunca ocurrió."
    )


def _exigir_ventana_propia(
    concesiones: list[Concesion], ventana: str, dia: date
) -> None:
    """`VentanaAjena` si alguna concesión del lote trae otra
    `fecha_concesion` que la ventana. Ver la clase para el daño que evita:
    el paso de lápidas daría por ausentes a los registros reales del día."""
    ajenas = [c for c in concesiones if c.fecha_concesion != dia]
    if ajenas:
        raise VentanaAjena(
            f"{len(ajenas)} de las {len(concesiones)} concesiones del lote de "
            f"{ventana!r} traen otra fecha_concesion "
            f"(ids {[c.id for c in ajenas[:5]]}, fechas "
            f"{sorted({c.fecha_concesion.isoformat() for c in ajenas})}): no se "
            f"escribe nada. Guardarlas aquí haría que el paso de lápidas "
            f"diera por ausentes a los registros reales de {ventana!r} y los "
            f"enterrase a todos"
        )


def _ids_del_lote(concesiones: list[Concesion], ventana: str) -> set[int]:
    """Los ids distintos que trae el lote; `IdRepetido` si alguno viene más de
    una vez. No toca la base.

    **No es una guarda de seguridad, es de diagnóstico**: el esquema ya
    sostiene la propiedad. Sin ella, los dos ejemplares se clasifican contra el
    mismo `SELECT` inicial, los dos van al `executemany` y
    `concesion_id_actual_idx` rechaza el segundo, sin escribir nada.

    El caso tiene un mecanismo: un día que se desplaza a mitad de pasada (un
    alta con el id más alto delante y una baja más abajo, con el total
    intacto) repite en la página siguiente el último registro de la anterior,
    y eso cuadra contra `total_elements` igual que dos registros distintos.
    Desde ING-1 `bdns.recorrer_dia` lo rechaza con `PaginacionIncompleta`
    antes de que la página llegue a L0, así que esta guarda ya no debería
    saltar con L0 escrita por el código actual. Sigue ahí por lo que L0 ya
    tuviera de antes (ninguna ventana almacenada en el 5433 lo tenía, medido
    el 2026-11-17) y porque el esquema no impide que lo tenga.

    Por qué: lo que la guarda cambia es qué se le cuenta a quien depura. Sin
    ella el mensaje manda a mirar el parser y el esquema cuando lo que pasó es
    que la ventana trajo el mismo registro dos veces."""
    repetidos: list[int] = []
    del_lote: set[int] = set()
    for concesion in concesiones:
        if concesion.id in del_lote:
            repetidos.append(concesion.id)
        del_lote.add(concesion.id)
    if repetidos:
        raise IdRepetido(
            f"el lote de {ventana!r} trae {len(repetidos)} id(s) repetidos "
            f"({sorted(set(repetidos))[:5]}): la ventana entrega el mismo "
            f"registro más de una vez, así que no hay una sola versión que "
            f"guardar para ese id. No se escribe nada. (Sin esta comprobación "
            f"la base lo rechazaría igual, por concesion_id_actual_idx, pero "
            f"culpando al parser)"
        )
    return del_lote


def _separar_escribibles(
    concesiones: list[Concesion],
) -> tuple[list[Concesion], list[Rechazo]]:
    """Parte el lote en `(escribibles, rechazos)` pasando cada fila por el
    espejo del esquema, antes de cualquier SQL.

    Puede lanzar `PersonaFisicaEnL1` (asterisco inicial: se aborta y nunca a
    cuarentena) o apartar la fila como `Rechazo` (asterisco no inicial, o un
    NUL: no es escribible, pero tampoco es motivo para tirar la ventana)."""
    rechazos: list[Rechazo] = []
    escribibles: list[Concesion] = []
    for concesion in concesiones:
        rechazo = _revisar_escribible(concesion)
        if rechazo is None:
            escribibles.append(concesion)
        else:
            rechazos.append(rechazo)
    return escribibles, rechazos


class ProcedenciaL0(NamedTuple):
    """De dónde sale un registro en L0: la `source_url` de su página, que se
    guarda en `concesion`, y el `fetched_at` de esa página, que dice cuál de dos
    copias de un mismo `id` es la más nueva (diseño B6 §2.4)."""

    source_url: str
    observado_en: datetime


def _exigir_procedencia(
    escribibles: list[Concesion],
    procedencia_por_id: Mapping[int, ProcedenciaL0],
    ventana: str,
) -> None:
    """`ValueError` si falta la procedencia de alguna fila escribible, o si su
    `source_url` está vacía. Sólo se exige de ésas: una fila rechazada ni se
    inserta ni se compara con nada.

    Por qué `ValueError` y no `ErrorIngesta`: es un error de uso de la API
    interna, no un fallo de ingesta. Quien llama tiene la procedencia de cada
    registro porque se la dio L0, y sin ella no hay `source_url` que escribir
    (`concesion.source_url` es NOT NULL y no vacío) ni instante con el que
    decidir qué copia es más nueva."""
    sin_procedencia = sorted(
        c.id
        for c in escribibles
        if (procedencia := procedencia_por_id.get(c.id)) is None or not procedencia.source_url
    )
    if sin_procedencia:
        raise ValueError(
            f"falta la procedencia de L0 (`procedencia_por_id`: source_url e "
            f"instante de observación) de {len(sin_procedencia)} concesiones del "
            f"lote de {ventana!r} ({sin_procedencia[:5]}), así que no se escribe nada"
        )


class _Escritura(NamedTuple):
    """Una entrada del plan de `guardar_concesiones`: la fila que se
    inserta, la versión vigente que cierra (`None` si es `nueva`) y el
    estado con el que contará en el reparto."""

    concesion: Concesion
    cierra: int | None
    estado: str


class _Vigente(NamedTuple):
    """La versión vigente de un `id`. `fecha_concesion` es la ventana bajo la
    que L1 guarda hoy ese `id`."""

    version_id: int
    content_hash: str
    fila_hash: str
    fecha_concesion: date


def _planificar(
    escribibles: list[Concesion], vigente_por_id: dict[int, _Vigente]
) -> tuple[list[_Escritura], int]:
    """El plan: una entrada por fila que hay que escribir, con la versión
    que cierra (si la hay) y el estado con el que contará; y aparte, cuántas
    quedan `sin_cambios`, que no entran en el plan porque no se escriben
    (cero SQL). Es la decisión sin la ejecución: no toca la base. Quién decide
    el estado es `_ESTADO_POR_HASHES`.

    Por qué se materializa en vez de ir escribiendo sobre la marcha: el fondo
    de red necesita poder **rehacer fila a fila** lo que el lote hizo de golpe,
    cierre incluido."""
    plan: list[_Escritura] = []
    sin_cambios = 0
    for concesion in escribibles:
        anterior = vigente_por_id.get(concesion.id)
        if anterior is None:
            plan.append(_Escritura(concesion, None, ESTADO_NUEVA))
            continue
        estado = _ESTADO_POR_HASHES[
            (
                anterior.content_hash == concesion.content_hash,
                anterior.fila_hash == concesion.fila_hash,
            )
        ]
        if estado == ESTADO_SIN_CAMBIOS:
            sin_cambios += 1
            continue
        plan.append(_Escritura(concesion, anterior.version_id, estado))
    return plan, sin_cambios


def _verificar_ventana_no_sostenida(
    cur: psycopg.Cursor,
    tabla: sql.Identifier,
    ventana: str,
    dia: date,
    lapidas_consentidas: int,
) -> int:
    """`LoteVacio` si L1 sostiene más versiones **vigentes** de la ventana que
    `lapidas_consentidas`: un lote vacío sobre ellas no se cree. Devuelve
    cuántas sostiene, para que `guardar_concesiones` sepa si queda algo que
    enterrar. Sobre una ventana que no sostiene nada -- nunca proyectada, o ya
    enterrada del todo -- no es un error. Ver la clase.

    Por qué cuenta las versiones: un lote vacío sólo está cubierto por la cota
    de la merma si entierra, a lo sumo, tantas versiones como ella admite
    (diseño B6 §2.2)."""
    cur.execute(
        sql.SQL(
            "SELECT count(*) FROM {t} "
            "WHERE fecha_concesion = %s AND valid_to IS NULL"
        ).format(t=tabla),
        (dia,),
    )
    fila = cur.fetchone()
    assert fila is not None  # un agregado sin GROUP BY devuelve siempre una fila
    (sostiene,) = fila
    if sostiene > lapidas_consentidas:
        raise LoteVacio(
            f"la proyección de {ventana!r} no ha producido ningún "
            f"registro, pero L1 sostiene {sostiene} versiones vigentes de "
            f"esa ventana y la cota de la merma admite {lapidas_consentidas} "
            f"lápida(s) ({_DONDE_SE_EXPLICA_LA_COTA}): un lote vacío creído "
            f"les pondría lápida a todas y la siguiente pasada las "
            f"reinsertaría fabricando un historial de correcciones que "
            f"nunca ocurrió. No se escribe nada."
        )
    return sostiene


def _vigentes_por_id(
    cur: psycopg.Cursor, tabla: sql.Identifier, concesiones: list[Concesion]
) -> dict[int, _Vigente]:
    """La versión vigente de cada id del lote, como
    `id -> (version_id, content_hash, fila_hash, fecha_concesion)`.

    La fecha es lo que dice si la vigente de un `id` es de **esta** ventana o
    de otra, que es lo que `_separar_desplazadas` necesita saber (diseño B6
    §2.4). Va en la misma consulta: no cuesta un viaje más.

    Por qué: **una sola consulta para todo el lote**, con `id = ANY(...)`, y no
    una por registro -- el mayor día recorrido entero son 4.596 supervivientes,
    y serían 4.596 viajes de ida y vuelta."""
    cur.execute(
        sql.SQL(
            "SELECT id, version_id, content_hash, fila_hash, fecha_concesion FROM {t} "
            "WHERE valid_to IS NULL AND id = ANY(%s)"
        ).format(t=tabla),
        (sorted(c.id for c in concesiones),),
    )
    return {fila[0]: _Vigente(*fila[1:]) for fila in cur.fetchall()}


def _separar_desplazadas(
    conn: psycopg.Connection,
    *,
    dia: date,
    escribibles: list[Concesion],
    vigente_por_id: dict[int, _Vigente],
    procedencia_por_id: Mapping[int, ProcedenciaL0],
) -> tuple[list[Concesion], set[int]]:
    """Parte las escribibles en `(las que se planifican, los ids
    desplazados)`. Una concesión es **desplazada** cuando L1 la guarda bajo
    otro día y ese otro día habla por ella: L0 lo sostiene con una observación
    igual de nueva o más que la copia de esta ventana. La copia de `dia` no se
    escribe.

    Lanza `DiaAjenoIlegible` si alguna vigente está fechada en un día que L0 no
    puede leer (sin observaciones, o su recorte no cuadra), con todos esos días y
    cuántos ids esperan de cada uno. Antes de que nadie escriba: el llamante no ha
    tocado la tabla todavía.

    Una consulta a L0 por cada día ajeno distinto, y **ninguna** si ninguna
    vigente está fechada en otro día --el camino ordinario--. Con el mismo
    instante manda lo que L1 ya tiene.

    Transacción: del llamante. No sale a la red.

    Por qué por `fetched_at`: es el orden en que la fuente habló, y el único que
    converge sea cual sea el orden en que se proyecten las ventanas (diseño B6
    §2.4, decisión DB6-5). Y por qué un día ajeno ilegible no desplaza sino que
    espera: sin saber qué copia es más nueva no se puede escribir ni dejar de
    escribir, y dar la copia por desplazada perdía la concesión cuando ese otro
    día se proyectaba después sin ella y esta ventana, cuya L0 no se mueve, no se
    reproyectaba (diseño B6 §2.4)."""
    ids_por_dia_ajeno: dict[date, list[int]] = {}
    for concesion in escribibles:
        anterior = vigente_por_id.get(concesion.id)
        if anterior is not None and anterior.fecha_concesion != dia:
            ids_por_dia_ajeno.setdefault(anterior.fecha_concesion, []).append(concesion.id)
    if not ids_por_dia_ajeno:
        return escribibles, set()

    desplazadas: set[int] = set()
    ilegibles: dict[date, int] = {}
    for dia_ajeno, ids in sorted(ids_por_dia_ajeno.items()):
        del_otro_dia = paginas_redactadas.observaciones_de(
            conn, ventana=dia_ajeno.isoformat(), ids=ids
        )
        if del_otro_dia is None:
            ilegibles[dia_ajeno] = len(ids)
            continue
        desplazadas.update(
            id_
            for id_ in ids
            if id_ in del_otro_dia
            and del_otro_dia[id_] >= procedencia_por_id[id_].observado_en
        )
    if ilegibles:
        esperados = ", ".join(f"{d.isoformat()} ({n} id(s))" for d, n in sorted(ilegibles.items()))
        raise DiaAjenoIlegible(
            f"la ventana {dia.isoformat()} trae concesiones cuya versión vigente es de "
            f"otro día que L0 no puede leer ahora (sin observaciones o con un recorte que "
            f"no cuadra): {esperados}. No se sabe qué copia es la más nueva, así que no se "
            f"escribe nada; la ventana se proyecta cuando ese día vuelva a leerse"
        )
    return [c for c in escribibles if c.id not in desplazadas], desplazadas


def _valores_insertables(
    concesion: Concesion, procedencia_por_id: Mapping[int, ProcedenciaL0]
) -> tuple:
    """Los valores de una fila en el orden de `COLUMNAS_INSERTABLES`, que
    es el de `Concesion._fields` por construcción (ver esa constante)."""
    return tuple(concesion) + (procedencia_por_id[concesion.id].source_url, PARSER_VERSION)


def _escribir_plan(
    cur: psycopg.Cursor,
    tabla: sql.Identifier,
    plan: list[_Escritura],
    procedencia_por_id: Mapping[int, ProcedenciaL0],
    contadores: dict[str, Any],
    rechazos: list[Rechazo],
) -> None:
    """Ejecuta el plan: los cierres en una sentencia y las inserciones en un
    `executemany`, dentro de un savepoint; si el lote salta con `DataError`, se
    deshace hasta ahí y se rehace **fila a fila**. Muta `contadores` con cada
    fila que de verdad entró y añade a `rechazos` las que la red apartó.

    Transacción: del llamante; esto sólo abre y suelta savepoints dentro de la
    suya.

    Por qué el cierre entra en el mismo savepoint que la inserción: si se
    quedara fuera, una fila `corregida` cuya inserción fallara dejaría su
    versión anterior cerrada y ninguna nueva. Y SAVEPOINT explícito y no
    `conn.transaction()`, que ese gestor abre una transacción de verdad --con
    su COMMIT-- si la conexión no estaba ya en una."""
    insercion = sql.SQL("INSERT INTO {t} ({cols}) VALUES ({vals})").format(
        t=tabla,
        cols=sql.SQL(", ").join(sql.Identifier(c) for c in COLUMNAS_INSERTABLES),
        vals=sql.SQL(", ").join(sql.Placeholder() * len(COLUMNAS_INSERTABLES)),
    )
    cierre = sql.SQL(
        "UPDATE {t} SET valid_to = now() WHERE version_id = ANY(%s)"
    ).format(t=tabla)

    a_cerrar = [e.cierra for e in plan if e.cierra is not None]
    cur.execute("SAVEPOINT antes_del_lote")
    try:
        # Cerrar antes de insertar: `concesion_id_actual_idx` no admite dos
        # versiones vigentes del mismo `id` ni por un instante.
        if a_cerrar:
            cur.execute(cierre, (a_cerrar,))
        cur.executemany(
            insercion, [_valores_insertables(e.concesion, procedencia_por_id) for e in plan]
        )
    except psycopg.errors.DataError:
        cur.execute("ROLLBACK TO SAVEPOINT antes_del_lote")
        _escribir_fila_a_fila(
            cur, plan, insercion, cierre, procedencia_por_id, contadores, rechazos
        )
    else:
        cur.execute("RELEASE SAVEPOINT antes_del_lote")
        for entrada in plan:
            contadores[_CONTADOR[entrada.estado]] += 1


def _escribir_fila_a_fila(
    cur: psycopg.Cursor,
    plan: list[_Escritura],
    insercion: sql.Composed,
    cierre: sql.Composed,
    procedencia_por_id: Mapping[int, ProcedenciaL0],
    contadores: dict[str, Any],
    rechazos: list[Rechazo],
) -> None:
    """El camino lento del fondo de red: cada entrada del plan en su propio
    savepoint, cierre incluido; la que falle con `DataError` sale como
    `Rechazo` en vez de tumbar la ventana, y las demás cuentan con su estado.
    Por definición se recorre casi nunca."""
    for entrada in plan:
        cur.execute("SAVEPOINT una_fila")
        try:
            if entrada.cierra is not None:
                cur.execute(cierre, ([entrada.cierra],))
            cur.execute(
                insercion, _valores_insertables(entrada.concesion, procedencia_por_id)
            )
        except psycopg.errors.DataError as exc:
            cur.execute("ROLLBACK TO SAVEPOINT una_fila")
            rechazos.append(_rechazo_de_la_red(entrada.concesion, exc))
        else:
            cur.execute("RELEASE SAVEPOINT una_fila")
            contadores[_CONTADOR[entrada.estado]] += 1


def _poner_lapidas(
    cur: psycopg.Cursor,
    tabla: sql.Identifier,
    ventana: str,
    dia: date,
    vistos: Collection[int],
    lapidas_consentidas: int,
) -> int:
    """Las lápidas, al final y sobre el estado ya actualizado: todo lo vigente
    de esta ventana que no venga en el lote. Devuelve cuántas puso, y sólo
    emite el UPDATE si hay algo que cerrar.

    `vistos` son TODOS los ids que la ventana trajo: los del lote, rechazados
    incluidos, **y los que el parser mandó a cuarentena**.

    Antes del UPDATE, `_verificar_merma_no_cubierta`: si iba a enterrar más
    de lo que `UMBRAL_MERMA` consiente, `VentanaMenguada` con las lápidas
    todavía sin poner, salvo que no pasen de `lapidas_consentidas` (diseño B6
    §2.2).

    Por qué `vistos` incluye los cuarentenados: un `id` que la fuente sigue
    publicando no está ausente de la ventana sólo porque esta capa no pueda
    almacenar su versión nueva, y enterrarlo haría desaparecer en silencio del
    total del organismo un importe que la versión anterior sí tenía."""
    cur.execute(
        sql.SQL(
            "SELECT version_id FROM {t} WHERE fecha_concesion = %s "
            "AND valid_to IS NULL AND id <> ALL(%s)"
        ).format(t=tabla),
        (dia, sorted(vistos)),
    )
    lapidas = [fila[0] for fila in cur.fetchall()]
    if not lapidas:
        return 0
    _verificar_merma_no_cubierta(
        cur, tabla, ventana, dia, len(lapidas), len(vistos), lapidas_consentidas
    )
    cur.execute(
        sql.SQL("UPDATE {t} SET valid_to = now() WHERE version_id = ANY(%s)").format(
            t=tabla
        ),
        (lapidas,),
    )
    return len(lapidas)


def guardar_concesiones(
    conn: psycopg.Connection,
    *,
    ventana: str,
    concesiones: list[Concesion],
    procedencia_por_id: Mapping[int, ProcedenciaL0],
    cuarentenar: Callable[[Rechazo], None],
    ids_cuarentenados: Collection[int],
    lapidas_consentidas: int,
) -> dict:
    """Deja en L1 la proyección de `ventana` y devuelve el reparto:
    `{'nuevas', 'sin_cambios', 'corregidas', 'reparseadas', 'desplazadas',
    'lapidas', 'rechazos', 'ids_desplazados'}`. `ids_desplazados` es el
    conjunto de los ids que se contaron como `desplazada`: quien cierra las
    cuarentenas de la ventana tiene que saber que esos registros no se
    escribieron (diseño B6 §2.4).

    Para cada concesión escribible, frente a su versión vigente:

    - no hay vigente -> **`nueva`**: INSERT.
    - los **dos** hashes coinciden -> **`sin_cambios`**: cero SQL, ni un UPDATE
      de cortesía de `ingested_at`.
    - `content_hash` difiere -> **`corregida`**: se cierra la vigente
      (`valid_to = now()`) y se inserta una versión nueva. La fuente cambió.
    - `content_hash` coincide y `fila_hash` difiere -> **`reparseada`**: mismo
      cierre e inserción. La fuente no cambió; cambiamos nosotros.
    - la vigente es de **otro día** y L0 sostiene ese día con una observación
      igual de nueva o más que la de esta copia -> **`desplazada`**: cero SQL, y
      L1 se queda como está (diseño B6 §2.4). Se cuenta aparte de `sin_cambios`
      porque dice que L0 guarda la concesión bajo dos días. Si no puede leer ese
      otro día lanza `DiaAjenoIlegible`, antes de escribir nada: la ventana espera.

    Y al final las **lápidas**: todo `id` con versión vigente de esta ventana
    que no viene en `concesiones` se cierra con `valid_to = now()`, nunca un
    `DELETE`. Cuando se mueven los dos hashes manda `corregida`, la afirmación
    más fuerte: decir `reparseada` de un registro que la fuente también
    corrigió escondería la corrección detrás de un arreglo nuestro.

    **`cuarentenar` es obligatorio y es el destino de las filas que no se
    pueden escribir.** Se llama una vez por cada `Rechazo`, al final y con todo
    lo demás ya escrito; lo normal es que envuelva `poner_en_cuarentena` con
    las coordenadas L0 que sólo el conductor tiene. Este módulo sigue **sin**
    escribir la cuarentena: la escribe el callback. `'rechazos'` viaja en el
    reparto como información y no como destino -- es lo que permite cuadrar
    *registros leídos = nuevas + sin_cambios + corregidas + reparseadas +
    desplazadas + len(rechazos)*. Un `Rechazo` no aborta la ventana, y un `id` rechazado
    **queda fuera del paso de lápidas**: si ya tenía versión vigente, ésa sigue
    viva con sus valores anteriores.

    **`ids_cuarentenados` es la otra mitad del paso de lápidas**, y también
    obligatorio: son los `id` que la fuente SÍ publicó en esta ventana y que no
    llegan en `concesiones` porque el parser los apartó antes, así que sin
    nombrarlos aquí este módulo los da por ausentes de la fuente. Lo único que
    se hace con ellos es meterlos en `vistos`.

    **`procedencia_por_id` es la procedencia de L0 de cada registro**
    (`ProcedenciaL0`: la `source_url` y el `fetched_at` de su página),
    obligatoria para toda fila escribible: la `source_url` se escribe en la
    fila, y el instante decide cuál de dos copias de un mismo `id` es la más
    nueva. Una `desplazada` sigue en `vistos`: la fuente la publicó en esta
    ventana, y su vigente es de otro día, así que el paso de lápidas ni la echa
    de menos ni la toca. `ValueError` si falta la de una fila escribible.

    **`lapidas_consentidas` es la cota de lápidas de un día que mengua**, y
    también obligatoria, no negativa (`ValueError` si lo es). El conductor la
    calcula (diseño B6 §2.2). `VentanaMenguada` no se lanza si las lápidas a
    poner no pasan de la cota, y un lote vacío pasa al paso de lápidas sólo si
    las versiones vigentes que enterraría tampoco la pasan; con más, las dos
    guardas se comportan como siempre y sus mensajes dicen cuánto admite la
    cota. Esta capa no decide nada de eso: recibe el valor, igual que
    `ids_cuarentenados`.

    **Cuatro guardas de lote, y ninguna deja nada en la tabla**: `VentanaAjena`,
    `IdRepetido`, `LoteVacio` y `VentanaMenguada`. Las tres primeras se
    comprueban en ese orden y antes de cualquier escritura, así que al lanzar no
    hay nada que deshacer; la cuarta no puede, porque cuánto se va a enterrar no
    se sabe hasta tener el lote escrito, así que salta con filas ya insertadas y
    **exige el `rollback` del llamante**. Una quinta comprobación es de fila y
    no de lote, `_revisar_escribible`: puede lanzar `PersonaFisicaEnL1` o
    apartar la fila como `Rechazo`. Y una más, de lote, que lee L0 y no escribe:
    `DiaAjenoIlegible`, antes de planificar nada (diseño B6 §2.4).

    **Cero SQL en el camino sin cambios**, y eso incluye el paso de lápidas: la
    sentencia de cierre sólo se emite si hay algo que cerrar. Un
    `UPDATE ... WHERE <nada>` no rompería nada visible, pero haría inobservable
    la propiedad -- y `ingested_at` marca cuándo se observó este valor, no
    cuándo se volvió a mirar.

    **El fondo de red.** El espejo de `_revisar_escribible` es una lista de
    valores malos conocidos, y el conjunto de formas en que un valor puede ser
    inaceptable para el motor no está acotado por nada legible en la migración.
    Así que el `executemany` corre dentro de un `SAVEPOINT` y, si salta un
    `DataError`, el lote se reinserta fila a fila, cada una en la suya; las que
    fallen salen como `Rechazo` en vez de tumbar la ventana. El espejo no sobra
    por tener la red: es lo único que puede separar una persona física de un
    rechazo por la **posición** del asterisco.

    Transacción: del llamante -- ni `commit` ni `rollback`, tampoco al lanzar,
    así que la conexión puede quedar abortada hasta que el llamante la cierre.
    `ValueError` si `conn.autocommit` es True. No sale a la red.

    Por qué obligatorios y no opcionales: olvidarse de `cuarentenar` pierde el
    registro siempre, y ahora es un `TypeError` en el sitio de la llamada.
    Olvidarse de `lapidas_consentidas` dejaría la decisión de enterrar un día a
    un valor por defecto que nadie eligió. Y olvidarse de `procedencia_por_id`, la
    de qué copia gana, al orden en que alguien proyecte las ventanas.
    Olvidarse de `ids_cuarentenados` tiene una segunda defensa en
    `VentanaMenguada`, pero con un hueco propio -- un lote donde sólo uno o dos
    ids estén cuarentenados queda por encima del umbral y recibe su lápida
    falsa en silencio.
    """
    _exigir_transaccion(conn, "guardar_concesiones")
    if lapidas_consentidas < 0:
        raise ValueError(
            f"lapidas_consentidas no puede ser negativo: {lapidas_consentidas}"
        )
    # Un `ventana` que no sea ISO es un bug de quien llama, no una anomalía
    # de la fuente: `ValueError`, fuera de `ErrorIngesta`. Y tiene que ser lo
    # primero: sin convertirla, `_exigir_ventana_propia` diría que TODO el
    # lote es de otra ventana y `VentanaAjena` daría un diagnóstico falso.
    dia = date.fromisoformat(ventana)

    # `rechazos` se declara aquí para que el reparto tenga siempre la misma
    # forma, también en el camino del lote vacío.
    contadores: dict[str, Any] = dict.fromkeys(_CONTADOR.values(), 0)
    contadores["rechazos"] = []
    contadores["ids_desplazados"] = set()

    # Las guardas que no necesitan la base, en este orden: `VentanaAjena`,
    # `IdRepetido`, y después el espejo de fila y la procedencia de L0 de cada
    # fila; todas antes de cualquier escritura. (`LoteVacio` tiene que mirar la
    # tabla y va dentro de la transacción.)
    _exigir_ventana_propia(concesiones, ventana, dia)

    # `vistos` arranca con los ids que el PARSER apartó: la fuente los publicó
    # en esta ventana igual que los demás. La guarda de `id` repetido sólo
    # mira el lote, en cambio, porque un id cuarentenado y uno del lote no
    # chocan entre sí -- el cuarentenado no se escribe.
    vistos: set[int] = set(ids_cuarentenados) | _ids_del_lote(concesiones, ventana)

    escribibles, rechazos = _separar_escribibles(concesiones)
    contadores["rechazos"] = rechazos

    _exigir_procedencia(escribibles, procedencia_por_id, ventana)

    tabla = sql.Identifier(TABLA)
    try:
        with conn.cursor() as cur:
            if not concesiones:
                # Lanza si L1 sostiene más de lo que la cota admite; si no
                # sostiene nada, no hay qué enterrar. Cuenta también los `id`
                # que `ids_cuarentenados` salvará, así que yerra del lado de
                # rechazar. Y cuando el parser apartó la ventana entera, el
                # conductor deshace la pasada de todos modos por su tasa de
                # cuarentena (`proyeccion._verificar_tasa_de_cuarentena`).
                sostenidas = _verificar_ventana_no_sostenida(
                    cur, tabla, ventana, dia, lapidas_consentidas
                )
                if not sostenidas:
                    return contadores

            vigente_por_id = _vigentes_por_id(cur, tabla, escribibles)
            a_planificar, desplazadas = _separar_desplazadas(
                conn,
                dia=dia,
                escribibles=escribibles,
                vigente_por_id=vigente_por_id,
                procedencia_por_id=procedencia_por_id,
            )
            plan, sin_cambios = _planificar(a_planificar, vigente_por_id)
            contadores[_CONTADOR[ESTADO_DESPLAZADA]] += len(desplazadas)
            contadores["ids_desplazados"] = desplazadas
            contadores[_CONTADOR[ESTADO_SIN_CAMBIOS]] += sin_cambios
            if plan:
                _escribir_plan(cur, tabla, plan, procedencia_por_id, contadores, rechazos)
            contadores[_CONTADOR[ESTADO_LAPIDA]] = _poner_lapidas(
                cur, tabla, ventana, dia, vistos, lapidas_consentidas
            )
    except psycopg.errors.IntegrityError as exc:
        _traducir(exc, f"una fila del lote de {ventana!r}")

    # Va al final, con el lote ya escrito: si el callback fallara antes, la
    # transacción quedaría abortada y todo el SQL de arriba reventaría con un
    # `InFailedSqlTransaction` que no dice nada de lo que pasó. Lo que lance
    # sube tal cual: un registro que no se puede escribir en `concesion` ni
    # poner en cuarentena no tiene dónde quedar.
    for rechazo in rechazos:
        cuarentenar(rechazo)

    return contadores


def poner_en_cuarentena(
    conn: psycopg.Connection,
    *,
    fuente: str,
    endpoint: str,
    ventana: str,
    page_size: int,
    pagina: int,
    fetched_at: datetime | str,
    posicion: int,
    id_origen: int | None,
    invariante: str,
    detalle: str,
    parcial: dict | None,
    parser_version: str,
) -> str:
    """Anota que un registro de L0 no se pudo normalizar. Devuelve cuál de los
    tres desenlaces ocurrió -- `CUARENTENA_INSERTADA`, `CUARENTENA_REPLAY` o
    `CUARENTENA_REABIERTA` --, y **al volver hay siempre una fila pendiente
    para ese grano**: eso es lo que significan los tres, y es la única razón
    por la que quien llama puede contar un registro como "en cuarentena".

    Reproyectar la misma observación con el **mismo** parser no duplica la
    fila: un replay no es una anomalía nueva. Con un parser distinto sí añade
    otra, porque saber que la versión 2 también lo rechazó --o que dejó de
    rechazarlo-- es información que este libro existe para conservar. Lo decide
    `cuarentena_grano`, no una lectura.

    **Reabrir**: el grano no incluye `resuelta_en`, así que una rotura nueva
    sobre una fila ya resuelta colisionaría con ella y el `ON CONFLICT DO
    NOTHING` se la tragaría entera, dejando al conductor sumando uno a
    `cuarentenados` sin que quedara nada. La fila resuelta se reabre con el
    `invariante`, el `detalle` y el `parcial` de hoy, y el `detalle` se queda
    con una nota que nombra **cuándo estaba resuelta**. Lo que reabrir no puede
    arreglar: `detectada_en` se queda con la PRIMERA detección de ese grano,
    porque una fila es una fila.

    **Cero escrituras en el replay**: la primera sentencia es un `SELECT` del
    grano, y si la fila ya existe y sigue pendiente esta función termina ahí,
    sin quemar ningún valor de secuencia. Ese `SELECT` **no decide** si se
    inserta -- entre él y el `INSERT` cabría otra transacción --: es un atajo
    que sólo puede ahorrar trabajo, y la decisión la sigue tomando el motor en
    una sola sentencia que cubre los tres casos sin ventana de carrera.

    **`page_size` hace falta** aunque no esté en la superficie del registro:
    `cuarentena_l0_paginas_fk` referencia un grano de seis columnas, así que
    sin él la fila no tiene a qué apuntar. `paginas_redactadas.leer_ventana` no
    lo devuelve, así que quien conduzca la proyección tiene que sacarlo de otro
    sitio.

    **`detalle` y `parcial` se redactan si llevan el carácter de máscara o un
    `NUL`**, y la fila se escribe igual: ver `_sanear_para_cuarentena`.
    `parcial` viaja como `jsonb` de verdad, no como texto, y `None` se escribe
    como SQL NULL y no como el `'null'::jsonb` que produciría `Jsonb(None)`.

    **Los cuatro enteros se comprueban contra el ancho de su columna**
    (`_RANGOS_ENTEROS`), y no igual, porque son dos casos distintos:

    - `page_size`, `pagina` y `posicion` los produce **nuestro** código a
      partir de coordenadas que L0 ya guarda como `integer`, así que uno fuera
      de rango es un bug nuestro: `FilaIncoherente`.
    - `id_origen` viene del **registro de la fuente** y la columna es nullable.
      Un `id` que no cabe en `bigint` no puede tirar la fila de cuarentena
      --detrás de ella no hay nada--, así que se escribe con `id_origen = NULL`
      y el motivo en el `detalle`; el `id` sigue recuperable desde L0 por las
      coordenadas.

    Transacción: del llamante. `ValueError` si `conn.autocommit` es True. No
    sale a la red.

    Por qué el desenlace es un valor de retorno y no un detalle interno: "una
    fila resuelta se ha vuelto a romper" es un hecho del que informar, y el
    conductor lo cuenta. Un `bool` que los dos llamantes tiraban es la otra
    mitad de lo que hizo invisible este fallo.
    """
    _exigir_transaccion(conn, "poner_en_cuarentena")
    coordenadas = (
        f"(ventana={ventana}, page_size={page_size}, pagina={pagina}, "
        f"fetched_at={fetched_at}, posicion={posicion})"
    )
    for campo, valor in (
        ("page_size", page_size),
        ("pagina", pagina),
        ("posicion", posicion),
    ):
        minimo, maximo = _RANGOS_ENTEROS[(CUARENTENA, campo)]
        if not minimo <= valor <= maximo:
            raise FilaIncoherente(
                f"la cuarentena de {ventana!r} trae {campo}={valor}, que no "
                f"cabe en su columna (el rango va de {minimo} a {maximo}). "
                f"Esa coordenada la produce este código a partir de una "
                f"página de L0, donde ya es un integer: es un bug nuestro"
            )
    if id_origen is not None:
        minimo, maximo = _RANGOS_ENTEROS[(CUARENTENA, "id_origen")]
        if not minimo <= id_origen <= maximo:
            detalle = (
                f"{detalle} [id_origen omitido: el id del registro no cabe "
                f"en la columna (el rango va de {minimo} a {maximo}); sigue "
                f"recuperable desde L0, en {coordenadas}]"
            )
            id_origen = None
    detalle, parcial = _sanear_para_cuarentena(detalle, parcial, coordenadas)
    columnas = (
        "fuente",
        "endpoint",
        "ventana",
        "page_size",
        "pagina",
        "fetched_at",
        "posicion",
        "id_origen",
        "invariante",
        "detalle",
        "parcial",
        "parser_version",
    )
    valores = (
        fuente,
        endpoint,
        ventana,
        page_size,
        pagina,
        fetched_at,
        posicion,
        id_origen,
        invariante,
        detalle,
        None if parcial is None else Jsonb(parcial),
        parser_version,
    )
    grano = (
        fuente,
        endpoint,
        ventana,
        page_size,
        pagina,
        fetched_at,
        posicion,
        parser_version,
    )
    try:
        with conn.cursor() as cur:
            cur.execute(
                sql.SQL(
                    "SELECT 1 FROM {t} WHERE fuente = %s AND endpoint = %s "
                    "AND ventana = %s AND page_size = %s AND pagina = %s "
                    "AND fetched_at = %s AND posicion = %s "
                    "AND parser_version = %s AND resuelta_en IS NULL"
                ).format(t=sql.Identifier(CUARENTENA)),
                grano,
            )
            if cur.fetchone() is not None:
                # Replay: la constancia ya está puesta y sigue pendiente.
                # Ni una escritura, ni un valor de secuencia.
                return CUARENTENA_REPLAY
            cur.execute(
                sql.SQL(
                    "INSERT INTO {t} ({cols}) VALUES ({vals}) "
                    "ON CONFLICT ON CONSTRAINT cuarentena_grano DO UPDATE SET "
                    "resuelta_en = NULL, "
                    "invariante = EXCLUDED.invariante, "
                    "parcial = EXCLUDED.parcial, "
                    "detalle = EXCLUDED.detalle || {nota} || {t}.resuelta_en || ']' "
                    "WHERE {t}.resuelta_en IS NOT NULL "
                    # `xmax = 0` pregunta al motor cuál de las dos ramas del
                    # upsert corrió: en una fila recién INSERTADA es 0, y en
                    # una ACTUALIZADA lleva el xid de esta transacción. Se
                    # pregunta en vez de deducirlo del SELECT de arriba,
                    # que puede haber quedado obsoleto.
                    "RETURNING (xmax = 0)"
                ).format(
                    t=sql.Identifier(CUARENTENA),
                    cols=sql.SQL(", ").join(sql.Identifier(c) for c in columnas),
                    vals=sql.SQL(", ").join(sql.Placeholder() * len(columnas)),
                    nota=sql.Literal(
                        " [reabierta: esta fila ya estaba resuelta y el mismo "
                        "grano ha vuelto a romperse; resuelta_en anterior: "
                    ),
                ),
                valores,
            )
            fila = cur.fetchone()
            if fila is None:
                # La fila existe y está pendiente: entre el SELECT y esta
                # sentencia alguien la dejó así. El desenlace es un
                # replay, que es lo que de verdad ha pasado.
                return CUARENTENA_REPLAY
            (insertada,) = fila
            return CUARENTENA_INSERTADA if insertada else CUARENTENA_REABIERTA
    except psycopg.errors.IntegrityError as exc:
        _traducir(
            exc,
            f"la cuarentena de {ventana!r} (página {pagina}, posición "
            f"{posicion}, id_origen {id_origen!r}, invariante "
            f"{invariante!r})",
        )


def cuarentena_pendiente(
    conn: psycopg.Connection, *, ventana: str | None = None
) -> list[FilaCuarentena]:
    """Las filas de cuarentena sin resolver (`resuelta_en IS NULL`), en
    orden de inserción.

    `ventana=None` las devuelve todas, que es lo que necesita el modo
    "reprocesa lo que haya"; pasar una ventana es para reprocesar un día
    concreto. No se ofrece un filtro por `invariante`: hoy nadie lo necesita y
    de un parámetro sin llamante no se puede comprobar que funcione.

    Transacción: del llamante, que esto lee y no cierra nada. No sale a la
    red."""
    consulta = sql.SQL("SELECT {cols} FROM {t} WHERE resuelta_en IS NULL").format(
        cols=sql.SQL(", ").join(sql.Identifier(c) for c in FilaCuarentena._fields),
        t=sql.Identifier(CUARENTENA),
    )
    parametros: tuple = ()
    if ventana is not None:
        consulta = consulta + sql.SQL(" AND ventana = %s")
        parametros = (ventana,)
    consulta = consulta + sql.SQL(" ORDER BY id")

    with conn.cursor() as cur:
        cur.execute(consulta, parametros)
        return [FilaCuarentena(*fila) for fila in cur.fetchall()]


class CausaAbierta(NamedTuple):
    """Una causa de cuarentena con filas abiertas: su `(invariante, detalle)`,
    cuántas filas siguen abiertas, la primera vez que se vio el par (entre
    todas sus filas, resueltas incluidas) y si esa primera vez es posterior al
    `desde` que se preguntó."""

    invariante: str
    detalle: str
    abiertas: int
    primera_deteccion: datetime
    nueva: bool


def causas_abiertas(conn: psycopg.Connection, *, desde: datetime) -> list[CausaAbierta]:
    """Las filas abiertas de `cuarentena` agrupadas por `(invariante,
    detalle)`, en ese orden. `nueva` es que el par se vio por primera vez en
    `desde` o después. `desde` lleva zona. Transacción: del llamante. No
    escribe ni sale a la red.

    Por qué la primera vez entre todas las filas y no sólo las abiertas: una
    causa que se vio, se resolvió y volvió no es nueva, y un informe que la
    llamara nueva cada vez que vuelve gritaría por lo conocido (diseño T1
    §2.10). Por qué se ordena en Python: `ORDER BY` depende de la colación de
    la base."""
    with conn.cursor() as cur:
        cur.execute(
            sql.SQL(
                "SELECT invariante, detalle, "
                "       count(*) FILTER (WHERE resuelta_en IS NULL), "
                "       min(detectada_en) "
                "FROM {t} GROUP BY invariante, detalle "
                "HAVING count(*) FILTER (WHERE resuelta_en IS NULL) > 0"
            ).format(t=sql.Identifier(CUARENTENA)),
        )
        filas = cur.fetchall()
    return sorted(
        CausaAbierta(invariante, detalle, abiertas, primera, primera >= desde)
        for invariante, detalle, abiertas, primera in filas
    )


def marcar_resuelta(conn: psycopg.Connection, *, id_cuarentena: int) -> None:
    """Marca una fila de cuarentena como resuelta (`resuelta_en = now()`).

    Una fila que **ya** estaba resuelta no se vuelve a marcar y no se emite
    ninguna escritura. Un `id` que no existe es `ValueError`, no un no-op
    silencioso.

    Transacción: del llamante. `ValueError` si `conn.autocommit` es True. No
    sale a la red.

    Por qué: reprocesar dos veces no puede reescribir cuándo se resolvió, por
    el mismo motivo por el que el camino `sin_cambios` no mueve `ingested_at`.
    Y "no he encontrado la fila" y "ya estaba" son cosas distintas."""
    _exigir_transaccion(conn, "marcar_resuelta")
    tabla = sql.Identifier(CUARENTENA)
    with conn.cursor() as cur:
        cur.execute(
            sql.SQL("SELECT resuelta_en FROM {t} WHERE id = %s").format(t=tabla),
            (id_cuarentena,),
        )
        fila = cur.fetchone()
        if fila is None:
            raise ValueError(
                f"no hay ninguna fila de cuarentena con id={id_cuarentena!r}"
            )
        (resuelta_en,) = fila
        if resuelta_en is not None:
            return
        cur.execute(
            sql.SQL("UPDATE {t} SET resuelta_en = now() WHERE id = %s").format(t=tabla),
            (id_cuarentena,),
        )


#: Lo que `marcar_sustituida` cuelga del `detalle` de la fila que cierra. Sin
#: `*` ni `NUL`: `cuarentena_detalle_no_enmascarado` rechaza el primero y
#: Postgres no guarda el segundo en `text`, y cualquiera de los dos tiraría la
#: ventana entera al cerrar una fila.
NOTA_SUSTITUIDA = (
    " [sustituida: una proyección posterior de su ventana ha vuelto a juzgar "
    "el registro desde otra observación de L0 o con otro parser; no se admitió]"
)


def marcar_sustituida(conn: psycopg.Connection, *, id_cuarentena: int) -> None:
    """Cierra una fila de cuarentena que una proyección posterior de su ventana
    ha **sustituido** (`resuelta_en = now()`) y cuelga `NOTA_SUSTITUIDA` de su
    `detalle`, en una sola sentencia.

    Una fila que **ya** estaba resuelta no se toca y no se emite ninguna
    escritura. Un `id` que no existe es `ValueError`, igual que en
    `marcar_resuelta`.

    Transacción: del llamante, la de la proyección que sustituyó la fila.
    `ValueError` si `conn.autocommit` es True. No sale a la red.

    Por qué no basta `marcar_resuelta`: "resuelta" ha significado siempre "el
    registro está en `concesion`", y una fila sustituida no lo está -- su
    registro tiene ya otro juicio vivo (otra fila con el grano de hoy, o una
    versión escrita desde otra observación), o ha desaparecido de la fuente.
    La nota lo dice en la fila misma, como ya lo dice una fila reabierta, sin
    cambiar el esquema de `cuarentena` (B3, DR-3). Y por qué cerrarla: abierta,
    el registro se contaba una vez por fila en `v_cobertura` y en la retención
    de la conciliación."""
    _exigir_transaccion(conn, "marcar_sustituida")
    tabla = sql.Identifier(CUARENTENA)
    with conn.cursor() as cur:
        cur.execute(
            sql.SQL("SELECT resuelta_en FROM {t} WHERE id = %s").format(t=tabla),
            (id_cuarentena,),
        )
        fila = cur.fetchone()
        if fila is None:
            raise ValueError(
                f"no hay ninguna fila de cuarentena con id={id_cuarentena!r}"
            )
        (resuelta_en,) = fila
        if resuelta_en is not None:
            return
        cur.execute(
            sql.SQL(
                "UPDATE {t} SET resuelta_en = now(), detalle = detalle || %s "
                "WHERE id = %s AND resuelta_en IS NULL"
            ).format(t=tabla),
            (NOTA_SUSTITUIDA, id_cuarentena),
        )


def vigentes(conn: psycopg.Connection, *, ventana: str) -> list[dict[str, Any]]:
    """Las versiones vigentes (`valid_to IS NULL`) de una ventana, en orden
    de `id`, como diccionarios con todas las columnas de la tabla
    (`COLUMNAS_VERSION`, derivada y no escrita a mano).

    Devuelve `[]` para una ventana que no se ha proyectado: la respuesta
    honesta de una ventana vacía es "nada", y que eso sea o no un error lo
    decide quien llama -- por eso la guarda de `LoteVacio` vive en
    `guardar_concesiones`, que sí tiene el contexto para saberlo.

    Transacción: del llamante. No sale a la red."""
    dia = date.fromisoformat(ventana)
    with conn.cursor() as cur:
        cur.execute(
            sql.SQL(
                "SELECT {cols} FROM {t} "
                "WHERE fecha_concesion = %s AND valid_to IS NULL ORDER BY id"
            ).format(
                cols=sql.SQL(", ").join(sql.Identifier(c) for c in COLUMNAS_VERSION),
                t=sql.Identifier(TABLA),
            ),
            (dia,),
        )
        return [
            dict(zip(COLUMNAS_VERSION, fila, strict=True)) for fila in cur.fetchall()
        ]


def contar_vigentes(conn: psycopg.Connection, *, ventana: str) -> int:
    """Cuántas versiones vigentes (`valid_to IS NULL`) tiene la ventana; 0 si no
    se ha proyectado. `len(vigentes(...))` sin traerlas.

    Transacción: del llamante. No sale a la red.

    Por qué: una merma que una persona acepta entera cubre todas las versiones
    vigentes de la ventana, y el conductor necesita sólo ese número como cota
    (diseño B6 §2.3)."""
    dia = date.fromisoformat(ventana)
    with conn.cursor() as cur:
        cur.execute(
            sql.SQL(
                "SELECT count(*) FROM {t} WHERE fecha_concesion = %s AND valid_to IS NULL"
            ).format(t=sql.Identifier(TABLA)),
            (dia,),
        )
        fila = cur.fetchone()
        assert fila is not None  # un agregado sin GROUP BY devuelve siempre una fila
    return fila[0]


class TotalL1(NamedTuple):
    """Lo que L1 sostiene para una clave y un ejercicio.

    `ids_persona` viaja con el total porque es lo único que permite
    comprobar, sin una medición aparte, que el `idPersona` de
    `grandesbeneficiarios` y el de `concesiones/busqueda` son el mismo
    identificador. Ver `ResultadoConciliacion.cuota_coherencia_id_persona`."""

    ayuda_equivalente: Decimal
    concesiones: int
    ids_persona: tuple[int, ...]


class TotalesL1(NamedTuple):
    """Los totales de un ejercicio, por las **dos** claves que la
    restricción 2 admite. Nunca por nombre."""

    ejercicio: int
    por_nif: dict[str, TotalL1]
    por_id_persona: dict[int, TotalL1]


class CeldaRetenida(NamedTuple):
    """Una fila de **nuestra** `cuarentena`, pendiente -- la más reciente de su
    registro, desde B3 --, resuelta contra el registro crudo de L0 al que apunta.

    `cuarentena` no guarda ni el NIF ni el dinero: guarda la **referencia**
    a la observación de L0 -- las seis coordenadas del grano más la
    posición dentro de la página (`0007`: L0 ya es la copia, una copia en
    cuarentena sería persistencia adicional de un registro que quizá no
    debería estar en ningún sitio). Los euros retenidos por entidad no son
    una columna: son una consulta, y esta celda es su resultado.

    **Los tres valores pueden faltar, y faltar significa algo distinto de
    cero**: una fila de cuarentena es por definición un registro que no se pudo
    normalizar, y puede no traer importe legible ni dar NIF. Por eso son
    `| None`, y por eso `RetencionCuarentena` publica dos cuotas sobre cuántas
    filas se pudieron leer y cuántas atribuir.

    **El nombre no está aquí**: `beneficiario` se lee en la consulta para
    sacarle el primer token y ahí acaba. La restricción 1 no se negocia por
    comodidad de diagnóstico."""

    ventana: str
    invariante: str
    nif: str | None
    id_persona: int | None
    ayuda_equivalente: Decimal | None


def nombre_de_la_poblacion_retenida(ejercicio: int) -> str:
    """Desde B3, una fila por registro: la más reciente, y ninguna de un
    registro que ya está en L1 en su misma celda (`retencion_de_cuarentena`)."""
    return (
        f"filas de cuarentena pendientes con ventana en {ejercicio} (la mas "
        f"reciente de cada registro, sin los que tienen concesion vigente en su "
        f"misma celda)"
    )


class RetencionCuarentena(NamedTuple):
    """Lo que **nosotros** retenemos del ejercicio, con su cobertura
    pegada.

    Mismo diseño que `ResultadoConciliacion`: guarda **una celda por registro
    retenido** -- su fila de cuarentena pendiente más reciente, desde B3 -- y no
    almacena ningún recuento, así que no se puede entregar un numerador sin
    denominador. Los euros retenidos de un
    ejercicio son una propiedad derivada de un censo que viaja entero, no
    un `Decimal` suelto.

    **La trampa que evita:** normalizar la cuarentena sobre lo que la
    conciliación consiguió cruzar --«explica el 100 % de las discrepancias»
    sobre la única que cruzó. Cada cuota lleva su denominador y el nombre de
    su población; las filas de cuarentena (aquí) y las del agregado (allí)
    son dos poblaciones que no se mezclan."""

    ejercicio: int
    celdas: tuple[CeldaRetenida, ...]

    @property
    def poblacion(self) -> str:
        return nombre_de_la_poblacion_retenida(self.ejercicio)

    @property
    def filas(self) -> int:
        """El denominador de todo lo que se publica aquí."""
        return len(self.celdas)

    @property
    def ventanas(self) -> tuple[str, ...]:
        """Los días del ejercicio que tienen alguna fila retenida. Un
        recuento de euros reparte mal la sospecha; saber que están
        concentrados en pocos días la reparte bien -- se midieron 150 de
        4.596 en un día y **0 de 2.739** en otro."""
        return tuple(sorted({c.ventana for c in self.celdas}))

    @property
    def dinero(self) -> Decimal:
        """Los euros retenidos que se pudieron leer. **No es «los euros
        retenidos»**: lo que no se pudo leer no es cero, y de eso informa
        `cuota_con_importe_legible`."""
        return sum(
            (c.ayuda_equivalente for c in self.celdas if c.ayuda_equivalente is not None),
            Decimal(0),
        )

    @property
    def cuota_con_importe_legible(self) -> Cuota:
        return Cuota(
            sum(1 for c in self.celdas if c.ayuda_equivalente is not None),
            self.filas,
            self.poblacion,
        )

    @property
    def cuota_atribuible(self) -> Cuota:
        """Filas que se pueden imputar a una entidad concreta del agregado:
        las que dan clave **y** importe. Es la cuota que califica toda la
        atribución por entidad: por debajo del 100 %, hay dinero retenido
        que ninguna celda del parte se lleva, y el parte lo dice."""
        return Cuota(
            sum(
                1
                for c in self.celdas
                if c.ayuda_equivalente is not None
                and (c.nif is not None or c.id_persona is not None)
            ),
            self.filas,
            self.poblacion,
        )

    @property
    def por_nif(self) -> dict[str, Decimal]:
        return self._indice(lambda c: c.nif)

    @property
    def por_id_persona(self) -> dict[int, Decimal]:
        return self._indice(lambda c: c.id_persona)

    def _indice(self, clave_de) -> dict:
        indice: dict = {}
        for celda in self.celdas:
            clave = clave_de(celda)
            if clave is None or celda.ayuda_equivalente is None:
                continue
            indice[clave] = indice.get(clave, Decimal(0)) + celda.ayuda_equivalente
        return indice

    def retenido_de(self, *, nif: str | None, id_persona: int | None) -> Decimal:
        """Los euros retenidos imputables a una entidad.

        **El NIF manda y el `idPersona` sólo rescata**, igual que en
        `_resolver` y por la misma razón: las dos claves no están medidas
        como el mismo identificador entre los dos endpoints, así que una
        entidad que cruzó por NIF no se reintenta por `idPersona`.

        Devuelve `Decimal(0)` cuando no hay nada retenido de esa entidad, y
        ese cero **está medido**: el censo entero viaja en `self.celdas` y
        `cuota_atribuible` dice qué parte de él se pudo imputar."""
        if nif is not None:
            return self.por_nif.get(nif, Decimal(0))
        if id_persona is not None:
            return self.por_id_persona.get(id_persona, Decimal(0))
        return Decimal(0)


def _exigir_transaccion_de_agregado(conn: psycopg.Connection, funcion: str) -> None:
    """La transacción es del llamante (restricción 9).

    Gemelo de `_exigir_transaccion` y **no el mismo**: las dos lecturas del
    agregado llegaron aquí desde `comandos/conciliacion` con su propio
    `RuntimeError`, que es el que sus tests fijan. Unificarlo en el
    `ValueError` de la escritura es una decisión que se toma sobre el test que
    lo pincha, no de paso en una mudanza."""
    if conn.autocommit:
        raise RuntimeError(
            f"{funcion} exige una conexión con autocommit=False: la "
            f"transacción la abre y la cierra quien llama"
        )


def totales_de_l1(conn: psycopg.Connection, *, ejercicio: int) -> TotalesL1:
    """Los totales vigentes de L1 para `ejercicio`, por NIF y por
    `idPersona`.

    **Suma `ayuda_equivalente`, y no hay una rama que sume `importe`.**
    `migraciones/0007_l1_concesiones.sql` ya marca las dos columnas
    (*AUTORITATIVO* / *SOLO DETALLE*), confirmado desde fuera con una
    segunda fuente de la propia administración (ver spec del módulo).

    **Sólo el estado vigente** (`valid_to IS NULL`): `concesion` es
    append-only y versionada, así que sumar las versiones cerradas
    contaría el mismo euro otra vez por cada corrección que BDNS haya
    publicado.

    **El ejercicio se filtra por rango medio abierto sobre `fecha_concesion`**,
    no con `EXTRACT(YEAR FROM ...)`: dan el mismo resultado, y ninguna de
    las dos formas usa el índice de `fecha_concesion` que O6-1 metió en
    `0007` -- medido, ese índice sirve al paso de lápidas (que va por día),
    no a una consulta que pide el 100 % de la tabla. Será la forma correcta
    el día que `concesion` sostenga más de un ejercicio; hoy no compra
    rendimiento.

    Que `ejercicio` **sea** el año de `fechaConcesion` está medido sobre
    19 celdas (entidad, año): no es el año de convocatoria ni el de pago.

    Devuelve los dos diccionarios porque el cruce usa las dos claves y
    ninguna más. **El nombre no es una clave** y no se lee aquí."""
    _exigir_transaccion_de_agregado(conn, "totales_de_l1")
    desde = date(ejercicio, 1, 1)
    hasta = date(ejercicio + 1, 1, 1)
    with conn.cursor() as cur:
        cur.execute(
            f"""
            SELECT nif_beneficiario,
                   id_persona,
                   sum(ayuda_equivalente),
                   count(*)
              FROM {TABLA}
             WHERE valid_to IS NULL
               AND fecha_concesion >= %s
               AND fecha_concesion < %s
             GROUP BY nif_beneficiario, id_persona
            """,
            (desde, hasta),
        )
        filas = cur.fetchall()

    por_nif: dict[str, TotalL1] = {}
    por_id_persona: dict[int, TotalL1] = {}
    for nif, id_persona, suma, cuantas in filas:
        if nif is not None:
            _acumular(por_nif, nif, suma, cuantas, id_persona)
        _acumular(por_id_persona, id_persona, suma, cuantas, id_persona)
    return TotalesL1(
        ejercicio=ejercicio, por_nif=por_nif, por_id_persona=por_id_persona
    )


def _acumular(destino: dict, clave, suma: Decimal, cuantas: int, id_persona: int):
    """Un NIF puede aparecer bajo varios `idPersona` (`entidades.py` tiene
    una resolución escrita para ello), así que el agregado por NIF suma
    los grupos en vez de quedarse con el último."""
    previo = destino.get(clave)
    if previo is None:
        destino[clave] = TotalL1(suma, cuantas, (id_persona,))
        return
    destino[clave] = TotalL1(
        previo.ayuda_equivalente + suma,
        previo.concesiones + cuantas,
        previo.ids_persona + (id_persona,),
    )


#: Quién es un registro en `cuarentena` (alias `q`): su `id_origen` y, cuando
#: no se pudo leer, sus coordenadas de L0. Junto con la `ventana`, es la clave
#: con la que `v_cobertura` (`0032`) cuenta cada registro una vez; un test ata
#: las dos copias (`tests/db/test_cobertura_texto.py`).
_CLAVE_DE_REGISTRO_EN_CUARENTENA = (
    "coalesce('id:' || q.id_origen, 'l0:' || q.page_size || '/' || q.pagina"
    " || '/' || q.fetched_at || '/' || q.posicion)"
)


def retencion_de_cuarentena(
    conn: psycopg.Connection, *, ejercicio: int
) -> RetencionCuarentena:
    """Lo que nuestra propia `cuarentena` retiene de `ejercicio`, resuelto
    contra L0.

    **Por qué hace falta una consulta y no una columna.** `cuarentena` no guarda
    ni el NIF ni el importe: guarda la referencia a la observación de L0 --las
    seis coordenadas del grano más la `posicion` dentro del `contenido`-- y
    nunca una copia del registro, porque L0 ya es la copia y una segunda podría
    divergir. La contrapartida es que para saber de quién y de cuánto son los
    euros retenidos hay que volver a L0 por donde la fila dice.

    **Por qué el ejercicio se filtra por `ventana` y no por la `fechaConcesion`
    del registro.** Porque `ventana` **es** la `fecha_concesion`
    (`guardar_concesiones` rechaza el lote entero si alguna concesión trae otra,
    `VentanaAjena`), y porque `ventana` siempre está y siempre es ISO, mientras
    que una fila de cuarentena puede no tener una `fechaConcesion` legible.
    Filtrar por lo que puede faltar dejaría fuera justo las filas más rotas.

    **Sólo las pendientes** (`resuelta_en IS NULL`). Una fila resuelta se
    reprocesó y ya está en L1: contarla otra vez restaría dos veces el
    mismo euro del mismo hueco.

    **Un registro, una vez** (B3, DR-5). El grano de `cuarentena` lleva la
    observación de L0 y el parser, así que un registro que siguió roto al
    re-paginar su ventana, o al cambiar de parser, tiene una fila por cada
    vez; hasta B3 la proyección dejaba abiertas las viejas. Se toma la fila
    abierta MÁS RECIENTE de cada registro -- la de la observación más nueva y, a
    igual observación, la insertada la última --, y el registro es `(ventana,
    id_origen)`, o sus coordenadas de L0 cuando el `id` no se pudo leer (dos
    filas sin `id` son dos registros: nada dice que sean el mismo).

    **Sin los registros cuya versión vigente está en su misma celda.** Un
    registro cuyo `id_origen` tiene una versión vigente en `concesion` -- la
    proyección la conserva cuando la observación nueva falla
    (`ids_cuarentenados`) -- y que cae en la misma celda de la conciliación
    (mismo ejercicio, y el mismo NIF o, sin NIF, el mismo `idPersona`) ya está
    en el total de L1 de esa celda con los euros de esa versión; sumarle los
    de la observación cuarentenada lo contaría dos veces y dejaría el "sin
    explicar" por debajo de cero. Lo que difieran los dos importes sigue "sin
    explicar", que es lo que es. **Si la versión vigente es de otra celda** --
    la fuente corrigió el beneficiario, o la fecha cruzó de año -- sus euros
    están en el total de otra celda y los del registro en ninguna: el registro
    se queda, o la celda nueva culparía a BDNS de lo que retiene nuestra
    cuarentena. Lo decide `_en_la_celda_de_su_vigente`, revisión adversaria
    del 2026-10-15.

    **Qué sale de aquí y qué no.** Salen el NIF, el `idPersona` y el importe.
    **El nombre no**: se lee para extraer el primer token y ahí acaba -- la
    restricción 1 no se relaja por comodidad de diagnóstico.

    **Lo que no puede resolver, publicado en vez de disimulado.** Un registro
    sin importe legible, o sin NIF ni `idPersona`, entra en el censo y no en la
    atribución: `cuota_con_importe_legible` y `cuota_atribuible` lo dicen con su
    denominador. Una `posicion` fuera del array de su página --que no debería
    ocurrir, porque `fetched_at` fija la observación exacta-- da los tres
    valores a `None` y cae en el mismo sitio.

    **Coste.** Una fila pendiente por vuelta, con el `contenido` de su página
    convertido a `jsonb` una sola vez por fila (de ahí el `LATERAL`). No está
    medido a escala de año contra una base real; sí está medida la población
    que lo hace necesario, en la spec del módulo.

    Transacción: del llamante."""
    _exigir_transaccion_de_agregado(conn, "retencion_de_cuarentena")
    desde = f"{ejercicio:04d}-01-01"
    hasta = f"{ejercicio + 1:04d}-01-01"
    with conn.cursor() as cur:
        cur.execute(
            f"""
            SELECT c.ventana,
                   c.invariante,
                   r.registro ->> 'beneficiario',
                   r.registro ->> 'idPersona',
                   r.registro ->> 'ayudaEquivalente',
                   vig.nif_beneficiario,
                   vig.id_persona
              FROM (SELECT DISTINCT ON (q.ventana, {_CLAVE_DE_REGISTRO_EN_CUARENTENA}) q.*
                      FROM {CUARENTENA} q
                     WHERE q.resuelta_en IS NULL
                       AND q.ventana >= %s
                       AND q.ventana <  %s
                     ORDER BY q.ventana, {_CLAVE_DE_REGISTRO_EN_CUARENTENA},
                              q.fetched_at DESC, q.id DESC) c
              JOIN {TABLA_L0} l
                ON  l.fuente     = c.fuente
                AND l.endpoint   = c.endpoint
                AND l.ventana    = c.ventana
                AND l.page_size  = c.page_size
                AND l.pagina     = c.pagina
                AND l.fetched_at = c.fetched_at
             CROSS JOIN LATERAL (
                   SELECT (l.contenido::jsonb -> c.posicion) AS registro
             ) r
              LEFT JOIN LATERAL (
                   SELECT v.nif_beneficiario, v.id_persona
                     FROM {TABLA} v
                    WHERE v.id = c.id_origen
                      AND v.valid_to IS NULL
                      AND v.fecha_concesion >= %s
                      AND v.fecha_concesion <  %s
                    LIMIT 1
             ) vig ON true
             ORDER BY c.id
            """,
            (desde, hasta, date.fromisoformat(desde), date.fromisoformat(hasta)),
        )
        filas = cur.fetchall()

    celdas = []
    for ventana, invariante, beneficiario, id_persona, ayuda, nif_vig, idp_vig in filas:
        celda = CeldaRetenida(
            ventana=ventana,
            invariante=invariante,
            nif=extraer_nif(beneficiario) if isinstance(beneficiario, str) else None,
            id_persona=_entero(id_persona),
            ayuda_equivalente=_euros_o_nada(ayuda),
        )
        if not _en_la_celda_de_su_vigente(celda, nif_vig, idp_vig):
            celdas.append(celda)
    return RetencionCuarentena(ejercicio=ejercicio, celdas=tuple(celdas))


def _en_la_celda_de_su_vigente(
    celda: CeldaRetenida, nif_vigente: str | None, id_persona_vigente: int | None
) -> bool:
    """Si la versión vigente del registro (del mismo ejercicio; `None, None`
    si no la hay) cae en la misma celda de la conciliación que `celda`: la
    del NIF si `celda` lo tiene, y si no la del `idPersona`, como
    `RetencionCuarentena.retenido_de`. Sin clave ninguna no hay celda que
    compartir. No toca la base."""
    if celda.nif is not None:
        return nif_vigente == celda.nif
    if celda.id_persona is not None:
        return id_persona_vigente == celda.id_persona
    return False


def _entero(valor: object) -> int | None:
    try:
        # `valor` es lo que venga de la fila; si `int` no lo acepta lanza
        # `TypeError`, que es justo lo que se atrapa abajo.
        return int(valor)  # type: ignore[call-overload]  # `int` no tipa un `object`; lo que no convierte lanza y se atrapa abajo
    except (TypeError, ValueError):
        return None


def _euros_o_nada(valor: object) -> Decimal | None:
    """Como `_euros`, pero un importe ausente o ilegible **no es un error
    aquí**: es lo normal en una tabla de registros que no se pudieron
    normalizar, y se cuenta en `cuota_con_importe_legible` en vez de
    abortar el parte entero. Donde sí es un error es en el agregado, y
    allí `_euros` lo sigue siendo."""
    if valor is None:
        return None
    try:
        return Decimal(str(valor))
    except ArithmeticError:
        return None


# --------------------------------------------- la conciliación completa
