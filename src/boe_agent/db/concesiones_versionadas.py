"""L1 de concesiones: el almacén versionado.

Recibe `Concesion` ya normalizadas y decide qué hacer con cada una frente a lo
que la tabla sostiene. No parsea nada. Lo que no se pudo normalizar va a
`db/cuarentena.py`.

Invariantes (su razón: spec, «Module invariants»):
- Una fila por versión, la vigente es la de `valid_to IS NULL`, y una
  desaparición es una lápida, nunca un `DELETE`.
- Sin cambios si y sólo si coinciden `content_hash` y `fila_hash`.
- `parser_version` es la versión que produjo por primera vez esos valores.
- Una concesión que L0 sostiene bajo dos días vive en L1 bajo el de su
  observación más nueva (`desplazada`, `DiaAjenoIlegible`: diseño B6 §2.4).
- Transacción: del llamante, también cuando se lanza.

Spec: `docs/superpowers/specs/storage/05-versionado.md`; su sección «The
grants store in `db/concesiones_versionadas.py`» tiene los casos de cada
función y sus razones.
Diseño B6: `docs/superpowers/specs/2026-11-14-unidad-b6-dia-menguante-design.md`.
"""

from collections.abc import Callable, Collection, Mapping
from datetime import date, datetime
from typing import Any, NamedTuple, NoReturn

import psycopg
from psycopg import sql

from boe_agent.db import paginas_redactadas
from boe_agent.dominio.errores import ErrorIngesta, ParadaDura
from boe_agent.dominio.mascara import MASCARA, contiene_mascara, es_mascara_inicial
from boe_agent.parseo.concesiones import (
    INVARIANTE_VALOR_FUERA_DE_RANGO,
    PARSER_VERSION,
    Concesion,
    PersonaFisicaEnL1,
)

#: La tabla de la que este módulo es dueño. Es pública para que quien la lea
#: derive el nombre de aquí: dos copias de un nombre de tabla divergen el día
#: que una cambia.
TABLA = "concesion"

#: Las columnas que este módulo escribe en `concesion`: los campos de
#: `Concesion`, en su orden, y dos más. Los valores salen de `tuple(concesion)`,
#: que sigue ese mismo orden. Las demás las pone la base por defecto.
COLUMNAS_INSERTABLES = Concesion._fields + ("source_url", "parser_version")

#: Todas las columnas de una fila de `concesion`, en el orden de la migración:
#: es lo que devuelve `vigentes`. Atada al catálogo de la base, no al texto de
#: la migración.
COLUMNAS_VERSION = (
    ("version_id",)
    + Concesion._fields
    + ("valid_from", "valid_to", "ingested_at", "source_url", "parser_version")
    # `0017`: generada, así que se lee y nunca se escribe (no está en
    # `COLUMNAS_INSERTABLES` ni puede estar: `GeneratedAlways`).
    + ("retraso_publicacion",)
)

#: Fracción de lo vigente de una ventana que una proyección tiene que conservar
#: para que se le deje poner lápidas; por debajo, `VentanaMenguada` y no se
#: escribe nada. No se importa de `taxonomias`: que coincidan hoy es un hecho,
#: no una dependencia.
UMBRAL_MERMA = 0.8

#: Suelo por debajo del cual no se juzga la merma. Con el umbral en 80 %, una
#: sola lápida (el caso ordinario) deja los supervivientes por debajo en cuanto
#: la ventana sostiene menos de `1 / (1 - UMBRAL_MERMA)` = 5 versiones.
#:
#: Hueco: una ventana de cuatro registros o menos puede quedar enterrada del
#: todo sin que esta guarda diga nada; ahí la vigilan `LoteVacio` e
#: `ids_cuarentenados`.
MINIMO_PARA_JUZGAR_MERMA = 5

ESTADO_NUEVA = "nueva"
ESTADO_SIN_CAMBIOS = "sin_cambios"
ESTADO_CORREGIDA = "corregida"
ESTADO_REPARSEADA = "reparseada"
#: Lo decide L0 sin mirar los hashes: la copia de esta ventana es más vieja que
#: la que L1 guarda bajo otro día, y no se escribe (diseño B6 §2.4). Si L0 no
#: puede leer ese otro día, no es `desplazada`: la ventana lanza
#: `DiaAjenoIlegible`.
ESTADO_DESPLAZADA = "desplazada"
ESTADO_LAPIDA = "lapida"

#: Nombre del contador del reparto para cada estado, en un solo sitio: con dos
#: listas sueltas, un estado nuevo suma sobre una clave que nadie lee y el
#: reparto informa de menos filas de las que se tocaron.
_CONTADOR = {
    ESTADO_NUEVA: "nuevas",
    ESTADO_SIN_CAMBIOS: "sin_cambios",
    ESTADO_CORREGIDA: "corregidas",
    ESTADO_REPARSEADA: "reparseadas",
    ESTADO_DESPLAZADA: "desplazadas",
    ESTADO_LAPIDA: "lapidas",
}

#: El estado frente a la versión vigente, por `(¿coincide content_hash?,
#: ¿coincide fila_hash?)`: las cuatro combinaciones escritas. Sin `fila_hash`
#: en la clave, un arreglo del parser informa "sin cambios" y la fila mal
#: parseada se queda en disco. `nueva` no está: no hay vigente con la que
#: comparar.
_ESTADO_POR_HASHES = {
    (True, True): ESTADO_SIN_CAMBIOS,
    (False, True): ESTADO_CORREGIDA,
    (False, False): ESTADO_CORREGIDA,
    (True, False): ESTADO_REPARSEADA,
}

#: Vacío: lo que la fuente podía disparar lo replica este módulo en Python
#: (`RESTRICCIONES_ESPEJADAS_EN_PYTHON`) y sale por el canal de `rechazos`. La
#: fuente sí puede producir una fila inescribible, pero la respuesta no es una
#: violación de restricción. Sigue existiendo porque la red de completitud lo
#: lee: quien añada una restricción decide de qué lado cae, y un nombre puesto
#: aquí sin traducción sube en crudo.
RESTRICCIONES_DE_LA_FUENTE: frozenset[str] = frozenset()

#: Las que sólo pueden saltar por un fallo de este código (o del parser que le
#: da de comer). Se reetiquetan como `FilaIncoherente`. Están todas las de las
#: dos tablas y no sólo las CHECK: filtrar por `contype = 'c'` dejaría fuera el
#: índice que sostiene "una sola versión vigente por id".
RESTRICCIONES_DE_ESTE_CODIGO = frozenset(
    {
        # Tabla `concesion`.
        # Identity: sólo puede chocar si algo escribe `version_id` a mano.
        "concesion_pkey",
        # Dos versiones vigentes del mismo `id`: el cierre de la anterior
        # no se emitió, o el lote traía el `id` repetido (que esta función
        # ya rechaza antes de escribir nada).
        "concesion_id_actual_idx",
        # Nuestra función de hash rota (mismo razonamiento que
        # `l0_paginas_hash_es_sha256_hex`).
        "concesion_hash_es_sha256_hex",
        "concesion_fila_hash_es_sha256_hex",
        # `valid_from`/`valid_to` los pone este módulo con `now()`.
        "concesion_vigencia_coherente",
        # El parser ya manda a cuarentena el importe negativo o no finito
        # (`INVARIANTE_VALOR_FUERA_DE_RANGO`).
        "concesion_importes_no_negativos",
        # `ayuda_supera_importe` es función de las otras dos columnas, y quien
        # la calcula es el parser.
        "concesion_bandera_coherente",
        # De este código aunque el valor venga de BDNS: el espejo de
        # `_revisar_escribible` ya manda a `cuarentena` un `idPersona` no
        # positivo. Si la base lo rechaza, el espejo se quedó corto.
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
        # Tabla `cuarentena`.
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

#: Los índices que no restringen nada: no son únicos, así que ninguna escritura
#: puede violarlos y `traducir` no los verá nunca. Se clasifican aparte porque
#: la red de completitud pregunta también a `pg_index`, y meterlos en el otro
#: cajón afirmaría que una violación suya es un bug.
INDICES_QUE_NO_RESTRINGEN = frozenset(
    {
        # Sirve al filtro por ventana del paso de lápidas; su medición con
        # denominador vive en la migración que lo crea.
        "concesion_fecha_concesion_actual_idx",
        # `0018`: el GIN de expresión que sirve a `buscar_convocatorias`,
        # parcial sobre las vigentes.
        "concesion_busqueda_idx",
        # `0040`: el orden del `DISTINCT ON` de lo retirado en `v_cobertura`,
        # con las columnas que lee.
        "concesion_por_codigo_idx",
        # `0046`: las vigentes sin NIF y las vigentes con NIF, por
        # `id_persona`, para la tabla de búsqueda de `v_concesion_clave`.
        # Parciales.
        "concesion_id_persona_sin_nif_actual_idx",
        "concesion_id_persona_con_nif_actual_idx",
    }
)

#: PostgreSQL no admite el byte `NUL` en una columna `text` y psycopg lo
#: rechaza con `DataError`, que no es `IntegrityError` ni una restricción: no
#: pasa por `traducir` ni lo ve ningún test contra `pg_constraint`. `json` sí
#: lo acepta, así que llega desde la fuente. Sale por `Rechazo`.
_NUL = "\x00"

#: Las CHECK del esquema que este módulo replica en Python, con el mismo
#: predicado y sobre las mismas columnas, para que la fuente no pueda
#: dispararlas nunca. El espejo vive en `_revisar_escribible` (para
#: `concesion`) y en `cuarentena._sanear` (para `cuarentena`).
#:
#: Es un espejo y no la traducción de la excepción porque el filtro de alcance
#: mira `strip().startswith("*")` y la CHECK mira `'%*%'`. El hueco entre los
#: dos predicados son los asteriscos no iniciales: en un nombre de organización
#: producen una `Concesion` válida que la base rechaza. Se decide en Python,
#: antes de tocar la base, donde sí se tiene el valor:
#:
#: - asterisco inicial (tras `strip()`): es el patrón de enmascarado de BDNS.
#:   `PersonaFisicaEnL1` en crudo, se aborta, y nunca a cuarentena.
#: - asterisco en cualquier otra posición: `Rechazo`. La fila no se escribe y
#:   el conductor la manda a cuarentena, sin abortar la ventana.
#:
#: Sólo en las columnas que llevan la CHECK: replicarla en las demás sería más
#: estricto que el esquema. El carácter y los predicados salen de
#: `dominio.mascara`, la única definición. Que el espejo y el esquema coincidan
#: se comprueba contra una Postgres real, y esa igualdad es lo único que
#: sostiene que `RESTRICCIONES_DE_LA_FUENTE` esté vacío.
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
#: sólo ésas: las dos que llevan `CHECK ... NOT LIKE '%*%'`.
_COLUMNAS_CON_CHECK_DE_MASCARA = ("beneficiario_raw", "nif_beneficiario")

#: El rango de cada tipo entero de Postgres, para el espejo de las columnas
#: enteras escribibles de `concesion` (aquí) y de `cuarentena`. No hay CHECK que replicar, el límite es el tipo. Los `int` de Python no
#: tienen tamaño y el parser sólo comprueba `isinstance`, así que un `id` por
#: encima de `2**63-1` produce una `Concesion` válida que Postgres rechaza con
#: `DataError`, que no es `IntegrityError` ni `ErrorIngesta`.
#:
#: Las dos listas están atadas al catálogo: una red de completitud pregunta a
#: `pg_attribute` qué columnas enteras tienen las dos tablas, y exige que el
#: conjunto coincida exactamente con sus claves y cada rango con el ancho de
#: su tipo. Quedan fuera las `IDENTITY`, que genera Postgres: las excluye el
#: catálogo y no una lista de nombres.
BIGINT = (-(2**63), 2**63 - 1)
INTEGER = (-(2**31), 2**31 - 1)

_RANGOS_ENTEROS: dict[str, tuple[int, int]] = {
    "id": BIGINT,
    "id_persona": BIGINT,
    "id_convocatoria": BIGINT,
    "instrumento": INTEGER,
}


class Rechazo(NamedTuple):
    """Una `Concesion` que el esquema de `concesion` no admite y que por tanto
    no se escribe, con el motivo ya listo para `poner_en_cuarentena`.

    El conductor tiene que hacer una llamada a `poner_en_cuarentena` por cada
    `Rechazo`, con las coordenadas L0 del registro. Si no, el registro no queda
    en ninguna parte: el reparto lo cuenta, y contar no es dejar constancia.

    Viaja de vuelta y no sube como excepción porque una fila inescribible es un
    hecho sobre esa fila, no sobre la ventana: abortar la ventana por ella deja
    el día improyectable para siempre. `detalle` no copia el valor ofensor: ese
    texto no puede persistirse, y una fila de cuarentena también es
    persistencia."""

    id: int
    invariante: str
    detalle: str


class LoteVacio(ErrorIngesta):
    """La proyección de una ventana que L1 ya sostiene produjo cero registros,
    así que no se escribe nada.

    Un lote vacío sobre una ventana que L1 tampoco sostiene no es un error. La
    guarda mira las versiones vigentes, no las filas que haya: una ventana ya
    enterrada del todo no sostiene nada, y lanzar para siempre la dejaría sin
    poder reproyectarse nunca.

    Se rechaza salvo que la cota de la merma lo cubra: el conductor da
    `lapidas_consentidas`, y un lote vacío sobre una ventana cuyas versiones
    vigentes no superan esa cifra pasa al paso de lápidas. Cuándo la cota es
    mayor que 0 lo decide el conductor (diseño B6 §2.2).

    Un lote vacío creído pone lápida al día entero (el paso de lápidas cierra
    todo lo vigente que no venga en el lote) y la pasada siguiente lo reinserta
    entero, fabricando un historial de correcciones que nunca ocurrió. El
    historial es lo único que este almacén aporta.
    """


class VentanaAjena(ErrorIngesta):
    """Alguna concesión del lote tiene una `fecha_concesion` distinta de la
    ventana que se guarda. No se escribe nada.

    Es una anomalía de la fuente: BDNS descarta en silencio los parámetros que
    no reconoce.

    Sin esta guarda, un registro de otro día colado en la ventana hace que el
    paso de lápidas dé por ausentes a los registros reales del día y los
    entierre a todos, por una puerta que `LoteVacio` no vigila. `ingerir_dia`
    tiene su propia versión un nivel más arriba, pero no la hace redundante: L1
    se reproyecta desde L0 sin volver a pasar por allí.
    """


class VentanaMenguada(ErrorIngesta):
    """El paso de lápidas iba a enterrar tantas versiones vigentes de la
    ventana que lo que sobrevive queda por debajo de `UMBRAL_MERMA`, y las
    lápidas pasan de la cota `lapidas_consentidas`. No se escribe nada.

    Cuenta supervivientes y no llegadas; por qué, y por qué no se arregla
    bajando el umbral: spec, «The shrink guard».
    """


class DiaAjenoIlegible(ErrorIngesta):
    """Una concesión de la ventana tiene su versión vigente fechada en otro día y
    L0 no puede leer ese otro día (sin observaciones, o su recorte no cuadra), así
    que no se sabe qué copia es más nueva. No se escribe nada.

    Es transitorio: el conductor lo anota como fallo de la ventana y la tubería
    la deja en `sin_proyectar` hasta que el otro día se lea otra vez, y entonces
    la proyecta con una respuesta (diseño B6 §2.4).

    La copia no se cuenta como `desplazada` porque, si el otro día se proyecta
    después sin la concesión, su versión vigente recibe la lápida y esta
    ventana, cuya L0 no se mueve, no se reproyecta: la concesión se pierde de L1
    mientras el recorte de L0 la guarda."""


class IdRepetido(ErrorIngesta):
    """La ventana entrega el mismo `id` más de una vez, así que no hay una
    sola versión que guardar para ese id. No se escribe nada.

    Es una anomalía de la fuente, y por eso una clase aparte de
    `FilaIncoherente` (que el conductor lista entre los bugs que no se anotan):
    se anota como fallo de esa ventana y el barrido sigue, igual que
    `VentanaAjena`. Nada en L0 lo impediría: un registro repetido en dos páginas
    cuadra contra `total_elements` igual que dos distintos.

    Es una guarda de diagnóstico: sin ella `concesion_id_actual_idx` rechaza el
    segundo ejemplar igual, pero culpando al parser y al esquema en vez de decir
    que la ventana trajo el mismo registro dos veces.
    """


class FilaIncoherente(ParadaDura):
    """La fila que se iba a escribir incumple una restricción de `concesion` o
    de `cuarentena`. Describe un bug nuestro.

    Quien conduzca la proyección tiene que ponerla en su lista de bugs que no
    se anotan. Una restricción sin clasificar, y un `NOT NULL`, suben en crudo.
    Por qué se reetiqueta: spec, «Why `FilaIncoherente` relabels».
    """


def exigir_transaccion(conn: psycopg.Connection, funcion: str) -> None:
    """`ValueError` si `conn.autocommit` es True. Precondición común a todo lo
    que escribe aquí.

    Sin `autocommit=False` no hay transacción que controle quien llama, y la
    atomicidad "una ventana, un commit" dejaría de existir sin que nada
    fallara."""
    if conn.autocommit:
        raise ValueError(
            f"{funcion} necesita una conexión con autocommit=False: la "
            f"transacción es responsabilidad de quien llama, y con "
            f"autocommit=True no hay ninguna que controlar"
        )


def texto_sucio(valor: object) -> bool:
    """¿Hay un carácter de máscara o un `NUL` en alguna cadena de `valor`,
    por anidada que esté?

    Recorre la estructura (claves y valores de un `dict`, elementos de una
    lista) y no su serialización: `json.dumps` escapa el `NUL`, así que
    buscarlo en el texto serializado nunca lo encuentra."""
    if isinstance(valor, str):
        return contiene_mascara(valor) or _NUL in valor
    if isinstance(valor, dict):
        return any(
            texto_sucio(clave) or texto_sucio(v) for clave, v in valor.items()
        )
    if isinstance(valor, (list, tuple)):
        return any(texto_sucio(v) for v in valor)
    return False


def _revisar_escribible(concesion: Concesion) -> Rechazo | None:
    """El espejo en Python de lo que el esquema de `concesion` rechaza por el
    valor de un texto. Devuelve `None` si la fila es escribible y un `Rechazo`
    si no. Lanza `PersonaFisicaEnL1` si el valor lleva la máscara de BDNS en
    posición inicial.

    Comprueba cinco cosas, ninguna más estricta que el esquema, y la primera
    que salta decide: máscara inicial, asterisco en otra posición, `NUL` en un
    texto, `id_persona <= 0` y un entero que no cabe en su columna. Por qué
    en ese orden y por qué antes de tocar la base: spec, «The row mirror».
    """
    _exigir_sin_mascara_inicial(concesion)
    return (
        _rechazo_por_asterisco(concesion)
        or _rechazo_por_nul(concesion)
        or _rechazo_por_id_persona(concesion)
        or _rechazo_por_rango(concesion)
    )


def _exigir_sin_mascara_inicial(concesion: Concesion) -> None:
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


def _rechazo_por_asterisco(concesion: Concesion) -> Rechazo | None:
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
    return None


def _rechazo_por_nul(concesion: Concesion) -> Rechazo | None:
    for campo, valor in zip(Concesion._fields, concesion, strict=True):
        if isinstance(valor, str) and _NUL in valor:
            return Rechazo(
                concesion.id,
                INVARIANTE_VALOR_FUERA_DE_RANGO,
                f"{campo} contiene un byte NUL (0x00) en la posición "
                f"{valor.index(_NUL)}: PostgreSQL no lo admite en una columna "
                f"text. El valor original está en L0",
            )
    return None


def _rechazo_por_id_persona(concesion: Concesion) -> Rechazo | None:
    if concesion.id_persona > 0:
        return None
    return Rechazo(
        concesion.id,
        INVARIANTE_VALOR_FUERA_DE_RANGO,
        f"id_persona vale {concesion.id_persona}, que no es positivo: "
        f"`concesion_id_persona_positivo` lo rechaza, y la dimensión de "
        f"entidades construye su clave sobre este valor. El registro "
        f"original está en L0 y se puede reprocesar",
    )


def _rechazo_por_rango(concesion: Concesion) -> Rechazo | None:
    for campo, (minimo, maximo) in _RANGOS_ENTEROS.items():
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


def _rechazo_de_la_red(
    concesion: Concesion, exc: psycopg.errors.DataError
) -> Rechazo:
    """El `Rechazo` que produce el fondo de red: una fila que el motor rechazó
    por una vía que el espejo no previó.

    El detalle es a propósito menos específico que el del espejo: es la
    degradación que se compra a cambio de no tumbar la ventana.

    El mensaje del servidor sólo se copia si está limpio: para algunos SQLSTATE
    lleva dentro el valor que falló. Copiarlo sucio no haría daño
    (`cuarentena._sanear` lo redactaría al escribirlo), pero se llevaría
    por delante también la parte útil del mensaje."""
    primario = exc.diag.message_primary or ""
    if texto_sucio(primario):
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


def traducir(exc: psycopg.errors.IntegrityError, contexto: str) -> NoReturn:
    """Reetiqueta una violación de restricción según su nombre, o la deja
    subir en crudo si nadie la ha clasificado. Siempre lanza; ver
    `FilaIncoherente`.

    Mete `exc.diag.message_detail` en el mensaje: es donde Postgres dice qué
    fila del lote falló, y eso es lo que un `executemany` no puede decir desde
    Python."""
    nombre = exc.diag.constraint_name
    detalle = exc.diag.message_detail or ""
    if nombre in RESTRICCIONES_ESPEJADAS_EN_PYTHON:
        # Una espejada que salta en la base significa que el espejo y el esquema
        # han dejado de coincidir. No se acusa al filtro de alcance ni se
        # escala a `PersonaFisicaEnL1`: este punto no sabe dónde está el
        # asterisco, y el espejo, que sí, ya separó los casos.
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
    # Sin clasificar (incluido cualquier `NOT NULL`, que no trae nombre de
    # restricción) sube tal cual: ante la duda, que se vea.
    raise exc


#: Dónde se explica la cota que citan los mensajes de `VentanaMenguada` y
#: `LoteVacio`: la regla que la fija es del conductor, y ellos sólo dicen
#: cuánto admite.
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
    cota, vuelve antes de contar: no hay nada que juzgar, y la consulta de
    vigentes sería trabajo para un veredicto que no se usa.

    Se llama con las lápidas ya calculadas y antes de emitir su UPDATE, así que
    al lanzar no hay ninguna lápida puesta, pero sí el lote insertado, que
    deshace el `rollback` de quien llama.

    `trajo` son los ids distintos que la ventana entregó, lote y cuarentenas
    del parser. `lapidas_consentidas` es la cota que da el conductor, o 0
    (diseño B6 §2.2). Para qué sirve `trajo`, por qué la cota es todo o nada y
    por qué cuenta aquí los vigentes: spec, «The shrink guard».

    Transacción: del llamante."""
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
    """`VentanaAjena` si alguna concesión del lote trae otra `fecha_concesion`
    que la ventana. El daño que evita está en la clase."""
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
    una vez.

    Es una guarda de diagnóstico: el esquema ya sostiene la propiedad. Sin
    ella, los dos ejemplares se clasifican contra el mismo `SELECT` inicial,
    los dos van al `executemany` y `concesion_id_actual_idx` rechaza el
    segundo, sin escribir nada. Lo que cambia es qué se le cuenta a quien
    depura: el mensaje mandaría a mirar el parser y el esquema cuando la
    ventana trajo el mismo registro dos veces.

    El caso tiene un mecanismo: un día que se desplaza a mitad de pasada (un
    alta con el id más alto delante y una baja más abajo, con el total
    intacto) repite en la página siguiente el último registro de la anterior,
    y eso cuadra contra `total_elements` igual que dos registros distintos.
    `bdns.recorrer_dia` lo rechaza con `PaginacionIncompleta` antes de que la
    página llegue a L0, así que esta guarda no debería saltar con L0 escrita
    por el código actual. Sigue ahí por lo que L0 ya tuviera de antes (ninguna
    ventana almacenada en el 5433 lo tenía, medido el 2026-11-17) y porque el
    esquema no impide que lo tenga."""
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

    Un asterisco inicial lanza `PersonaFisicaEnL1` y nunca va a cuarentena. Lo
    demás que no se pueda escribir (asterisco no inicial, un NUL) se aparta
    como `Rechazo` y no es motivo para tirar la ventana."""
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

    Es `ValueError` y no `ErrorIngesta` porque es un error de uso de la API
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
    """Una entrada del plan de `guardar_concesiones`. `cierra` es la versión
    vigente que se cierra (`None` si es `nueva`)."""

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
    (cero SQL). El estado lo decide `_ESTADO_POR_HASHES`.

    Se materializa en vez de escribir sobre la marcha porque el fondo de red
    necesita poder rehacer fila a fila lo que el lote hizo de golpe, cierre
    incluido."""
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
    """`LoteVacio` si L1 sostiene más versiones vigentes de la ventana que
    `lapidas_consentidas`: un lote vacío sobre ellas no se cree. Devuelve
    cuántas sostiene, para que `guardar_concesiones` sepa si queda algo que
    enterrar. Sobre una ventana que no sostiene nada (nunca proyectada, o ya
    enterrada del todo) no es un error.

    Cuenta las versiones porque un lote vacío sólo está cubierto por la cota de
    la merma si entierra, a lo sumo, tantas versiones como ella admite (diseño
    B6 §2.2)."""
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

    La fecha dice si la vigente de un `id` es de esta ventana o de otra, que es
    lo que necesita `_separar_desplazadas` (diseño B6 §2.4). Va en la misma
    consulta: no cuesta un viaje más.

    Una sola consulta para todo el lote, con `id = ANY(...)`, y no una por
    registro: el mayor día recorrido entero son 4.596 supervivientes, y serían
    4.596 viajes de ida y vuelta."""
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
    desplazados)`. Una concesión es desplazada cuando L1 la guarda bajo otro día
    y ese otro día habla por ella: L0 lo sostiene con una observación igual de
    nueva o más que la copia de esta ventana. La copia de `dia` no se escribe.

    Lanza `DiaAjenoIlegible` si alguna vigente está fechada en un día que L0 no
    puede leer (sin observaciones, o su recorte no cuadra), con todos esos días y
    cuántos ids esperan de cada uno. Lo hace antes de que nadie escriba: quien
    llama no ha tocado la tabla todavía.

    Hace una consulta a L0 por cada día ajeno distinto, y ninguna si ninguna
    vigente está fechada en otro día (el camino ordinario). Con el mismo
    instante manda lo que L1 ya tiene.

    Transacción: del llamante.

    Por qué compara por `fetched_at` y por qué un día ajeno ilegible espera en
    vez de desplazar: diseño B6 §2.4 y §4, DB6-5."""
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
    """Los valores de una fila en el orden de `COLUMNAS_INSERTABLES`."""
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
    deshace hasta ahí y se rehace fila a fila. Muta `contadores` con cada fila
    que de verdad entró y añade a `rechazos` las que la red apartó.

    Transacción: del llamante; esto sólo abre y suelta savepoints dentro de la
    suya.

    El cierre entra en el mismo savepoint que la inserción: si se quedara fuera,
    una fila `corregida` cuya inserción fallara dejaría su versión anterior
    cerrada y ninguna nueva. El savepoint es explícito y no `conn.transaction()`,
    porque ese gestor abre una transacción de verdad, con su COMMIT, si la
    conexión no estaba ya en una."""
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
    `Rechazo` en vez de tumbar la ventana, y las demás cuentan con su estado."""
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

    `vistos` son todos los ids que la ventana trajo: los del lote, rechazados
    incluidos, y los que el parser mandó a cuarentena. Un `id` que la fuente
    sigue publicando no está ausente de la ventana sólo porque esta capa no
    pueda almacenar su versión nueva, y enterrarlo haría desaparecer en silencio
    del total del organismo un importe que la versión anterior sí tenía.

    Antes del UPDATE, `_verificar_merma_no_cubierta`: si iba a enterrar más de
    lo que `UMBRAL_MERMA` consiente, `VentanaMenguada` con las lápidas todavía
    sin poner, salvo que no pasen de `lapidas_consentidas` (diseño B6 §2.2)."""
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
    'lapidas', 'rechazos', 'ids_desplazados'}`. `ids_desplazados` son los ids
    que se contaron como `desplazada`: quien cierra las cuarentenas de la
    ventana tiene que saber que esos registros no se escribieron (diseño B6
    §2.4).

    Cada concesión escribible sale `nueva`, `sin_cambios` (cero SQL),
    `corregida`, `reparseada` o `desplazada` (cero SQL); si se mueven los dos
    hashes manda `corregida`. Al final, lo vigente de la ventana que no viene en
    el lote recibe su lápida, nunca un `DELETE`. Cada estado: spec, «What
    `guardar_concesiones` writes».

    `cuarentenar` se llama una vez por cada `Rechazo`, al final y con todo lo
    demás escrito; lo que lance sube tal cual. `ids_cuarentenados` son los `id`
    que la fuente publicó en la ventana y que el parser apartó: no reciben
    lápida. `procedencia_por_id` da la `source_url` y el `fetched_at` de L0 de
    cada fila escribible. `lapidas_consentidas` es la cota de la merma, que
    calcula el conductor (diseño B6 §2.2). Por qué los cuatro son obligatorios:
    spec, «The arguments of `guardar_concesiones`».

    `VentanaAjena`, `IdRepetido`, `LoteVacio` y `DiaAjenoIlegible` saltan antes
    de escribir nada. `VentanaMenguada` salta con el lote ya insertado y exige
    el `rollback` de quien llama. También lanza `PersonaFisicaEnL1`,
    `FilaIncoherente` (una violación sin clasificar sube en crudo) y
    `ValueError` si `conn.autocommit` es True, si `lapidas_consentidas` es
    negativa, si `ventana` no es una fecha ISO o si falta la procedencia de
    una fila escribible. El orden de las
    guardas y el fondo de red de `DataError`: spec, «The guards of
    `guardar_concesiones`».

    Transacción: del llamante, ni `commit` ni `rollback`, tampoco al lanzar, así
    que la conexión puede quedar abortada hasta que quien llama la cierre.
    """
    exigir_transaccion(conn, "guardar_concesiones")
    if lapidas_consentidas < 0:
        raise ValueError(
            f"lapidas_consentidas no puede ser negativo: {lapidas_consentidas}"
        )
    # Un `ventana` que no sea ISO es un bug de quien llama, no una anomalía de la
    # fuente: `ValueError`, fuera de `ErrorIngesta`. Tiene que ser lo primero:
    # sin convertirla, `_exigir_ventana_propia` diría que todo el lote es de otra
    # ventana y `VentanaAjena` daría un diagnóstico falso.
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

    # `vistos` arranca con los ids que el parser apartó: la fuente los publicó
    # en esta ventana igual que los demás. La guarda de `id` repetido sólo mira
    # el lote, porque un id cuarentenado y uno del lote no chocan entre sí: el
    # cuarentenado no se escribe.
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
        traducir(exc, f"una fila del lote de {ventana!r}")

    # Va al final, con el lote ya escrito: si el callback fallara antes, la
    # transacción quedaría abortada y todo el SQL de arriba reventaría con un
    # `InFailedSqlTransaction` que no dice nada de lo que pasó. Lo que lance
    # sube tal cual: un registro que no se puede escribir en `concesion` ni
    # poner en cuarentena no tiene dónde quedar.
    for rechazo in rechazos:
        cuarentenar(rechazo)

    return contadores


def vigentes(conn: psycopg.Connection, *, ventana: str) -> list[dict[str, Any]]:
    """Las versiones vigentes (`valid_to IS NULL`) de una ventana, en orden de
    `id`, como diccionarios con todas las columnas de la tabla
    (`COLUMNAS_VERSION`).

    Devuelve `[]` para una ventana que no se ha proyectado. Que eso sea o no un
    error lo decide quien llama: por eso la guarda de `LoteVacio` vive en
    `guardar_concesiones`, que sí tiene el contexto para saberlo.

    Transacción: del llamante."""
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

    Transacción: del llamante.

    Una merma que una persona acepta entera cubre todas las versiones vigentes
    de la ventana, y el conductor necesita sólo ese número como cota (diseño B6
    §2.3)."""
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
