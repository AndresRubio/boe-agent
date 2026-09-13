"""L1 de concesiones: el almacén versionado, y la cuarentena de lo que no
se pudo normalizar.

L0 guarda una fila por página HTTP y no caduca nada. L1 guarda una fila
por **versión** de un registro: `id` no es la clave primaria, "la fila
actual" es la de `valid_to IS NULL`, y una desaparición es una lápida
(`valid_to`), nunca un `DELETE`. Ese historial es lo que este proyecto
acumula y la fuente no ofrece: BDNS sólo enseña el presente.

Este módulo **no parsea nada**. Recibe `Concesion` ya normalizadas
(`boe_agent.parseo.concesiones.parsear`) y decide qué hacer con cada una
frente a lo que la tabla ya sostiene. Quién las parsea, de dónde salen los
registros crudos y en qué orden se recorre una ventana es la unidad 4,
tarea 5 (`boe_agent.proyeccion`).

## La decisión portante: dos hashes, no uno

Una fila de L1 es función de **dos** cosas -- el registro crudo y el
parser -- así que la detección de cambios mira las dos:

- `content_hash`: sha256 de la forma canónica del registro crudo tal y
  como lo trae L0. Detecta que **la fuente** corrigió el registro.
- `fila_hash`: sha256 de la forma canónica de los valores ya
  normalizados. Detecta que **el parser** produce ahora algo distinto.

Sin cambios si y sólo si los **dos** coinciden. Si la comparación mirase
sólo `content_hash`, un arreglo del parser -- que es el motivo por el que
existe la capa cruda -- no produciría ninguna escritura: la fuente no se
ha movido, el hash coincide, y la fila mal parseada se queda en disco tal
cual mientras el replay informa "sin cambios". El arreglo se habría
desplegado sin arreglar nada y todas las guardas dirían que todo está
bien. Es la variante exacta que la unidad 3 ya pagó con `total_elements`
fuera de la comparación de `l0.guardar_pagina`.

Por eso `corregida` y `reparseada` son dos estados distintos y no uno: sin
la distinción, el historial de versiones no podría separar una corrección
de la administración de un arreglo nuestro, que es justamente lo que este
almacén existe para conservar (`05-versionado.md`).

`parser_version` queda entonces con un significado exacto: **la versión
del parser que produjo por primera vez estos valores**. No se toca cuando
un parser nuevo reproduce los mismos valores, y eso no es una mentira --
sigue siendo verdad quién los produjo primero.

## La transacción es del llamante

Como `l0.cobertura`, `l0.leer_ventana` y todo `conteos.py`: ninguna
función de este módulo hace `commit` ni `rollback`, ni siquiera cuando
lanza. La proyección de una ventana es atómica *para quien la conduce*
(tarea 5: un `commit` al final, `rollback` si algo sube), y una función de
aquí que cerrara la transacción por su cuenta se llevaría por delante las
filas de cuarentena que se escribieron antes en esa misma ventana.

Consecuencia que hay que tener delante, la misma que documenta
`conteos.registrar_observacion`: **si algo de aquí lanza después de haber
tocado la base, la conexión queda en `InFailedSqlTransaction` hasta que el
llamante haga `rollback()`**.

## Nada de red

Ninguna función de este módulo recibe un `Cliente` y el fichero no importa
`boe_agent.http`. Lo que **sí** hay que decir, porque medirlo es barato y
afirmar lo contrario sería exactamente lo que este proyecto castiga:
importar este módulo carga `psycopg` de forma directa (es un módulo de
almacén) y `boe_agent.parseo.concesiones` (para `Concesion` y
`PARSER_VERSION`) de forma transitiva. Hasta la unidad de consolidación
del predicado de la máscara, esa segunda importación arrastraba además
`httpx`/`boe_agent.http`, porque `parseo/concesiones.py` reutilizaba
`es_persona_fisica` de `fuentes.bdns`. Ya no: la definición de la máscara
vive en `boe_agent.mascara`, sin dependencias fuera de la librería
estándar, y `parseo/concesiones.py` la importa de ahí en vez de
`fuentes.bdns` (`tests/test_parseo_concesiones.py::TestPurezaEstructural`,
que ya no lleva `xfail`). La propiedad estructural real que sí se sostiene
aquí, y no ha cambiado: no hay ningún `Cliente` en el ámbito de ninguna
función, así que no hay nada a lo que llamar.
"""

from collections.abc import Callable, Collection
from datetime import date, datetime
from typing import Any, NamedTuple, NoReturn

import psycopg
from psycopg import sql
from psycopg.types.json import Jsonb

from boe_agent.errores import ErrorIngesta
from boe_agent.mascara import MASCARA, contiene_mascara, es_mascara_inicial
from boe_agent.parseo.concesiones import (
    INVARIANTE_VALOR_FUERA_DE_RANGO,
    PARSER_VERSION,
    Concesion,
    PersonaFisicaEnL1,
)

#: Las tablas se componen con `sql.Identifier`, igual que en `l0.py`,
#: `conteos.py` y `taxonomias.py`.
_TABLA_CONCESION = "concesion"
_TABLA_CUARENTENA = "cuarentena"

#: Las columnas que este módulo **escribe** en `concesion`, y su única
#: fuente de verdad: los campos de `Concesion` en su propio orden, más las
#: dos de linaje que el parser no produce. Nada de una segunda lista
#: escrita a mano al lado -- es la lección de `l0._FilaVigenteConContenido`
#: (revisión de la tarea 2, ronda 3): con dos listas, intercambiar dos
#: nombres en una de ellas desincroniza la columna física del nombre que
#: lleva puesto y ninguna otra guarda lo nota. Pedir `Concesion._fields` es
#: literalmente pedir los campos que ese tipo declara, en su orden, y los
#: valores salen de `tuple(concesion)`, que es ese mismo orden por
#: construcción.
#:
#: Las cuatro que faltan para las treinta de la tabla las pone la base:
#: `version_id` (identity), `valid_from`/`ingested_at` (DEFAULT now()) y
#: `valid_to` (NULL = vigente).
COLUMNAS_INSERTABLES = Concesion._fields + ("source_url", "parser_version")

#: Todas las columnas de una fila de `concesion`, en el orden de la
#: migración. Es lo que devuelve `vigentes`, y
#: `test_l1.py::test_columnas_version_es_exactamente_la_tabla` la ata
#: contra `pg_attribute` -- contra el catálogo de la base, no contra el
#: texto de la migración.
COLUMNAS_VERSION = (
    ("version_id",)
    + Concesion._fields
    + ("valid_from", "valid_to", "ingested_at", "source_url", "parser_version")
)

#: Los tres desenlaces de `poner_en_cuarentena`, que **los tres**
#: significan "al volver hay una fila pendiente para este grano". Se
#: distinguen porque lo que hizo falta para dejarla es distinto, y porque
#: uno de los tres es un hecho del que informar:
#:
#: - `CUARENTENA_INSERTADA`: no había fila para este grano y se escribió.
#: - `CUARENTENA_REPLAY`: ya había una y sigue pendiente. Cero escrituras.
#: - `CUARENTENA_REABIERTA`: había una y estaba **resuelta**; el mismo
#:   grano se ha vuelto a romper y la fila vuelve a estar pendiente, con
#:   el motivo de hoy y una nota que dice cuándo estaba resuelta.
#:
#: Explícito y en un solo sitio, igual que `_CONTADOR` y por el mismo
#: motivo: con el desenlace escrito a mano en cada llamante, un cuarto
#: caso futuro se cuenta sobre una rama que nadie mira.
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
#: **conservar** para que se le deje poner lápidas. Por debajo de esto,
#: `VentanaMenguada`: no se escribe nada.
#:
#: Mismo valor y mismo razonamiento que `taxonomias.UMBRAL_MERMA`, y una
#: constante propia a propósito y no un import de aquel módulo: son dos
#: decisiones distintas sobre dos tablas con dinámicas distintas -- una
#: dimensión es la tabla entera y se recarga completa; una ventana de
#: `concesion` es un día y se reproyecta sola --, y atarlas obligaría a
#: mover las dos cada vez que se quisiera mover una. Que hoy coincidan es
#: un hecho, no una dependencia.
UMBRAL_MERMA = 0.8

#: Cuántas versiones vigentes tiene que sostener una ventana para que
#: `UMBRAL_MERMA` signifique algo sobre ella. Por debajo de esto no se
#: juzga la merma.
#:
#: El número **está derivado, no elegido**: con el umbral en 80%, una
#: sola lápida ya deja los supervivientes por debajo en cuanto la ventana
#: sostiene menos de `1 / (1 - UMBRAL_MERMA)` = 5 versiones. Y una sola
#: lápida es el caso ORDINARIO y soportado de esta unidad -- un registro
#: que la fuente deja de publicar --, con su propio criterio de
#: aceptación. Sin el suelo, la guarda rechazaría el funcionamiento
#: normal de toda ventana pequeña en vez de una anomalía, que es la forma
#: exacta de guarda que este proyecto no quiere: una que hay que
#: desactivar para trabajar.
#:
#: El hueco que deja, dicho en voz alta: una ventana de cuatro registros
#: o menos puede quedar enterrada del todo sin que esta guarda diga nada.
#: Lo que sí la vigila ahí es `LoteVacio` (si el lote llega vacío) y
#: `ids_cuarentenados` (el mecanismo que la revisión midió). Un día de
#: BDNS con menos de cinco concesiones no es donde vive el riesgo que
#: motiva esta guarda -- el día de fixture trae 291, y el mayor día real
#: recorrido entero trae **4.596** organizaciones de 2.199.126 registros
#: recibidos (2025-11-03, unidad 6 tarea 6, 2026-09-14, vía
#: `l0.cobertura`). Decía 134.226, que nunca fue una medición de L0 sino
#: `total − finalidad=15`, o sea la suposición de que todo lo que no es
#: transporte es una organización.
#: Pero el hueco existe y no se disimula.
MINIMO_PARA_JUZGAR_MERMA = 5

ESTADO_NUEVA = "nueva"
ESTADO_SIN_CAMBIOS = "sin_cambios"
ESTADO_CORREGIDA = "corregida"
ESTADO_REPARSEADA = "reparseada"
ESTADO_LAPIDA = "lapida"

#: Nombre del contador del reparto para cada estado. Explícito, como
#: `l0._CONTADOR` y `barrido._CONTADOR`, y por el mismo motivo: con dos
#: listas sueltas, un estado nuevo suma sobre una clave que nadie lee y el
#: reparto informa de menos filas de las que se tocaron sin que nada falle.
_CONTADOR = {
    ESTADO_NUEVA: "nuevas",
    ESTADO_SIN_CAMBIOS: "sin_cambios",
    ESTADO_CORREGIDA: "corregidas",
    ESTADO_REPARSEADA: "reparseadas",
    ESTADO_LAPIDA: "lapidas",
}

#: Las restricciones de `concesion`/`cuarentena` cuya **violación** habría
#: que leer como una anomalía de la fuente. Está vacío. La primera versión
#: de este comentario decía que lo estaba "medido, no olvidado" y que la
#: razón era que *"el parser puso un camino de cuarentena delante de cada
#: CHECK"*. **Eso era falso, y la revisión de la ronda 1 lo demostró con
#: dos contraejemplos ejecutados** (C-1): el filtro de alcance mira
#: `beneficiario.strip().startswith("*")` mientras la CHECK mira
#: `NOT LIKE '%*%'`, así que un asterisco no inicial en el nombre de una
#: organización producía una `Concesion` válida que la base rechazaba; y
#: las CHECK de la propia tabla `cuarentena` no pueden tener "un camino de
#: cuarentena delante", porque la fila de cuarentena ya es el último
#: recurso.
#:
#: Lo que hace que HOY esté vacío es otra cosa, y es comprobable en vez de
#: inferible: **este módulo replica en Python, carácter por carácter, el
#: predicado de las cuatro CHECK que la fuente podía disparar**
#: (`RESTRICCIONES_ESPEJADAS_EN_PYTHON`, más abajo, y `contiene_mascara` /
#: `es_mascara_inicial` de `boe_agent.mascara`), y convierte lo que caiga
#: ahí en un `Rechazo` -- una fila que no se escribe y que el conductor
#: manda a cuarentena -- en vez de en una excepción. El espejo usa
#: exactamente `contiene_mascara` (`MASCARA in valor`) frente al
#: `LIKE '%*%'` del esquema, no un predicado más flojo, que es justo el
#: error que abrió el hueco anterior; y hay un test que compara los dos
#: contra una Postgres real valor a valor, en las cuatro columnas
#: espejadas (`TestElEspejoCoincideConElEsquema`).
#:
#: **Lo que este conjunto vacío NO afirma**, dicho porque la versión
#: anterior sí lo afirmaba sin base: no dice que la fuente no pueda
#: producir una fila inescribible. Puede, y de hecho lo hace por al menos
#: dos vías -- el asterisco no inicial de arriba y un `NUL` en cualquier
#: campo de texto (que Postgres rechaza con `DataError`, que ni siquiera es
#: una violación de restricción y por tanto ningún test contra
#: `pg_constraint` puede cubrir; revisión, N-2). Dice sólo que, cuando eso
#: pasa, la respuesta de este módulo **no es una violación de restricción**
#: sino el canal de `rechazos`. El día que alguien encuentre una tercera
#: vía que sí llegue a la base, su restricción entra aquí y hay que
#: escribirle una traducción.
#:
#: Las otras dos anomalías de la fuente que este módulo reconoce tampoco
#: son restricciones: `LoteVacio` y `VentanaAjena` hablan del **lote**, no
#: de la fila, y no son expresables como CHECK. (La tercera comprobación de
#: lote, el `id` repetido, sí la sostiene el esquema --
#: `concesion_id_actual_idx` -- y por eso la guarda en Python que la
#: acompaña es de diagnóstico y no de seguridad; ver su comentario.)
#:
#: El conjunto sigue existiendo, vacío, porque el test de completitud lo
#: lee: quien añada una restricción tiene que decidir de qué lado cae o la
#: tanda se pone roja. Lo que **no** hace es alimentar ningún camino de
#: código: un nombre puesto aquí sin escribir su traducción sube en crudo,
#: que es la dirección segura.
RESTRICCIONES_DE_LA_FUENTE: frozenset[str] = frozenset()

#: Las restricciones que sólo pueden saltar por un **fallo de este código**
#: (o del parser que le da de comer). Se reetiquetan como `FilaIncoherente`
#: -- ver el docstring de esa clase para por qué se reetiquetan en vez de
#: subir en crudo, y por qué eso **no** las convierte en algo de lo que
#: informar.
#:
#: Están las treinta y cinco de las dos tablas, incluidas las que no son
#: CHECK: `pg_constraint` con los cinco `contype`, más los índices sueltos
#: de `pg_index`. Filtrar por `contype = 'c'` -- lo que hacía
#: `test_conteos.py` -- dejaría fuera `cuarentena_grano` (UNIQUE),
#: `cuarentena_l0_paginas_fk` (FOREIGN KEY), las dos primary key y
#: `concesion_id_actual_idx`, que es el índice que sostiene "una sola
#: versión vigente por id", o sea la pieza central de este módulo.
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
        # Revisión de costuras de la unidad 5, C-1. Es de ESTE código y no
        # de la fuente aunque el valor venga de BDNS: el `idPersona` no
        # positivo es una anomalía de la fuente, sí, pero para cuando la
        # base pudiera verla el espejo de `_revisar_escribible` ya la ha
        # mandado a `cuarentena`. Que la base la rechace significa que el
        # espejo se quedó corto, y eso es nuestro.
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

#: Los índices de estas dos tablas que **no restringen nada**: no son únicos,
#: así que ninguna escritura puede violarlos, ninguna excepción puede traer su
#: nombre y `_traducir` no los verá jamás. Existen por velocidad.
#:
#: El conjunto existe porque la red de completitud
#: (`TestCompletitudClasificacion`) le pregunta a `pg_index` además de a
#: `pg_constraint`, y con razón: esa ampliación es lo que hizo que
#: `concesion_id_actual_idx` -- un índice que SÍ restringe, y que sostiene la
#: pieza central de este módulo -- dejara de quedarse fuera de la red. Pero la
#: misma pregunta trae también los índices que sólo aceleran, y meter uno de
#: ésos en `RESTRICCIONES_DE_ESTE_CODIGO` afirmaría de él algo falso: que una
#: violación suya significa un fallo nuestro. No puede haber violación. Se
#: clasifican, que es lo que la red exige, en el cajón que dice la verdad
#: sobre ellos -- y quien añada un índice único tiene que ponerlo en el otro,
#: o la tanda se pone roja igual.
INDICES_QUE_NO_RESTRINGEN = frozenset(
    {
        # Unidad 6, O6-1: el índice que sirve al filtro por ventana del paso
        # de lápidas. Ver `migraciones/0007_l1_concesiones.sql`, donde vive su
        # medición con denominador.
        "concesion_fecha_concesion_actual_idx",
    }
)

#: PostgreSQL no admite el byte `NUL` en una columna `text`, y psycopg lo
#: rechaza con `DataError` -- que **no** es `IntegrityError`, así que no
#: pasa por `_traducir`, y **no** es una restricción, así que ningún test
#: contra `pg_constraint` lo puede ver (revisión, N-2). `json.loads` de la
#: librería estándar sí lo acepta y `l0_paginas.contenido` es `text`, de
#: modo que llega de punta a punta desde la fuente. Se trata por el mismo
#: canal que el asterisco no inicial: `Rechazo`, no excepción.
_NUL = "\x00"

#: Las cuatro CHECK del esquema que **este módulo replica en Python**, con
#: el mismo predicado y sobre las mismas columnas, para que la fuente no
#: pueda dispararlas nunca.
#:
#: Son las de la máscara: `NOT LIKE '%*%'` sobre `concesion.beneficiario_raw`
#: y `concesion.nif_beneficiario`, y sobre `cuarentena.detalle` y
#: `cuarentena.parcial`. El espejo vive en `_revisar_escribible` (para
#: `concesion`) y en `_sanear_para_cuarentena` (para `cuarentena`).
#:
#: **Por qué un espejo y no la traducción de la excepción**, que es lo que
#: había antes y lo que la revisión tumbó (C-1): el filtro de alcance de
#: `fuentes.bdns` mira `beneficiario.strip().startswith("*")` y la CHECK
#: mira `'%*%'`. El hueco entre los dos predicados son los asteriscos **no
#: iniciales**, y un nombre de organización que lleve uno
#: (`"J44511038 ASOCIACION ESTRELLA * DEL MAR"`) produce una `Concesion`
#: válida que la base rechaza. Traducir esa excepción a
#: `PersonaFisicaEnL1` afirmaba tres cosas falsas a la vez: que el filtro
#: de alcance había fallado (no había fallado), que había una persona
#: física (no la había), y -- por el significado que la tarea 5 le da a ese
#: nombre -- dejaba el día **permanentemente improyectable**, porque cada
#: reintento reproducía el mismo fallo y el camino de cuarentena quedaba
#: cerrado.
#:
#: Con el espejo, el reparto de casos es el que debe ser y se decide **en
#: Python, antes de tocar la base**, donde sí se tiene el valor:
#:
#: - asterisco **en posición inicial** (tras `strip()`) en
#:   `beneficiario_raw` o `nif_beneficiario` -> es el patrón de enmascarado
#:   de BDNS: `PersonaFisicaEnL1` en crudo, se aborta, y **nunca** a
#:   cuarentena (Global Constraint 1).
#: - asterisco en **cualquier otra posición** -> no es el patrón de
#:   enmascarado: `Rechazo` con invariante `valor_fuera_de_rango`, la fila
#:   no se escribe y el conductor la manda a cuarentena. Ni aborta la
#:   ventana ni desaparece en silencio.
#:
#: Un asterisco en cualquier OTRA columna de texto (`convocatoria`,
#: `nivel1`...) no se toca: esas columnas no tienen CHECK de máscara, así
#: que replicarla ahí sería una guarda más estricta que el esquema,
#: rechazando filas que la base acepta.
#:
#: Que el espejo y el esquema coincidan **no se promete, se comprueba**
#: contra una Postgres real, valor a valor, en
#: `TestElEspejoCoincideConElEsquema`. Esa igualdad es lo único
#: que sostiene que `RESTRICCIONES_DE_LA_FUENTE` esté vacío; si el espejo
#: se afloja, deja de estarlo.
#:
#: **El carácter y los dos predicados (`_MASCARA`/`startswith`/`in` de
#: antes) ya no se escriben aquí a mano.** Unidad de consolidación: los
#: mismos tres sitios que podían discrepar -- este espejo,
#: `fuentes.bdns::es_persona_fisica` (el filtro de alcance) y
#: `parseo.concesiones` (la clasificación de `valor_fuera_de_rango`) --
#: importan `MASCARA`/`es_mascara_inicial`/`contiene_mascara` de
#: `boe_agent.mascara`, la única definición. `tests/test_mascara.py`
#: comprueba que las tres importaciones son literalmente las mismas
#: funciones (identidad de objeto), y que el patrón `%*%` de las cuatro
#: CHECK de arriba sigue coincidiendo con `MASCARA` leyendo el texto de
#: `migraciones/0007_l1_concesiones.sql` -- sin necesitar una Postgres
#: real para esa parte.
RESTRICCIONES_ESPEJADAS_EN_PYTHON = frozenset(
    {
        "concesion_beneficiario_no_enmascarado",
        "concesion_nif_beneficiario_no_enmascarado",
        "cuarentena_detalle_no_enmascarado",
        "cuarentena_parcial_no_enmascarado",
        # Revisión de costuras de la unidad 5, C-1. La añadió esa ronda a
        # `0007` y la espeja la quinta comprobación de
        # `_revisar_escribible`: una fila con `id_persona <= 0` va a
        # `cuarentena` en vez de abortar la ventana, y la base nunca llega
        # a verla. Que esté clasificada aquí significa que si la base la
        # rechaza de todas formas, el espejo se ha quedado corto -- y eso
        # es un bug nuestro, que es justo lo que `_traducir` dice de este
        # lado de la clasificación.
        "concesion_id_persona_positivo",
    }
)

#: Las columnas de `Concesion` sobre las que corre el espejo de la máscara,
#: y **sólo** ésas: son exactamente las dos que llevan
#: `CHECK ... NOT LIKE '%*%'` en `migraciones/0007_l1_concesiones.sql`.
_COLUMNAS_CON_CHECK_DE_MASCARA = ("beneficiario_raw", "nif_beneficiario")

#: El rango de **cada columna entera escribible** de `concesion` y de
#: `cuarentena`, leído de su TIPO en la migración. Aquí no hay ninguna
#: CHECK que replicar: el límite es el tipo.
#:
#: Re-revisión ronda 2, NUEVO-2. El parser comprueba `isinstance(valor,
#: int)` y nada más, y los `int` de Python no tienen tamaño: un `id` por
#: encima de `2**63-1` produce una `Concesion` perfectamente válida que
#: Postgres rechaza con `NumericValueOutOfRange` -- `DataError`, así que
#: escapaba al espejo (que sólo miraba cadenas), escapaba a `_traducir` (no
#: es `IntegrityError`) y no era `ErrorIngesta`. Tercera vía de la misma
#: forma que el `NUL`.
#:
#: **Ronda 3: la lista está atada al catálogo, no escrita a mano.** En la
#: ronda 2 esto era una lista de columnas conocidas que se creía completa
#: -- la forma exacta del defecto que esta unidad lleva quince instancias
#: persiguiendo -- y lo dije como preocupación en vez de arreglarlo: los
#: límites estaban comprobados contra la base valor a valor, pero **no**
#: que la lista de columnas enteras fuera la lista de columnas enteras. Si
#: alguien añadía una columna `integer`, el espejo no la cubría, sólo la
#: recogía el fondo de red, y el diagnóstico se perdía sin que nada
#: avisara. `TestCompletitudDeLosRangosEnteros` le pregunta a
#: `pg_attribute` qué columnas enteras tienen de verdad las dos tablas y
#: exige que el conjunto coincida **exactamente** con estas claves, y que
#: además cada rango coincida con el ANCHO de su tipo (`int8`/`int4`/
#: `int2`). Añadir una columna entera sin registrarla aquí pone la tanda
#: en rojo nombrándola.
#:
#: **Qué queda fuera y por qué no es una excepción escrita a mano:** las
#: dos columnas `GENERATED ALWAYS AS IDENTITY` (`concesion.version_id`,
#: `cuarentena.id`). No las escribe este módulo -- las genera Postgres --
#: así que no hay ningún valor nuestro que comprobar. El test las excluye
#: preguntándole al catálogo (`attidentity <> ''`), no por una lista de
#: nombres: si mañana una de ellas dejara de ser identity, el test la
#: exigiría aquí.
#:
#: **Verosimilitud, dicha sin inflarla:** no está medido contra la API, y
#: los `id` de BDNS rondan los nueve dígitos, así que es bastante menos
#: plausible que el asterisco. Está aquí porque el módulo afirma ahora que
#: la respuesta a una fila inescribible es el canal de `rechazos`, y una
#: excepción en crudo contradecía esa afirmación.
_BIGINT = (-(2**63), 2**63 - 1)
_INTEGER = (-(2**31), 2**31 - 1)

_RANGOS_ENTEROS: dict[tuple[str, str], tuple[int, int]] = {
    (_TABLA_CONCESION, "id"): _BIGINT,
    (_TABLA_CONCESION, "id_persona"): _BIGINT,
    (_TABLA_CONCESION, "id_convocatoria"): _BIGINT,
    (_TABLA_CONCESION, "instrumento"): _INTEGER,
    (_TABLA_CUARENTENA, "page_size"): _INTEGER,
    (_TABLA_CUARENTENA, "pagina"): _INTEGER,
    (_TABLA_CUARENTENA, "posicion"): _INTEGER,
    (_TABLA_CUARENTENA, "id_origen"): _BIGINT,
}


class Rechazo(NamedTuple):
    """Una `Concesion` que el esquema de `concesion` no admite y que por
    tanto **no se escribe**, con el motivo ya listo para
    `poner_en_cuarentena`.

    Viaja de vuelta en `guardar_concesiones(...)['rechazos']` en vez de
    subir como excepción, y ésa es la decisión: una fila inescribible es un
    hecho sobre **esa fila**, no sobre la ventana, y abortar la ventana por
    ella deja el día improyectable para siempre (revisión, C-1).

    `detalle` está construido aquí, no copiado del valor ofensor: no lleva
    ni el texto crudo ni el carácter de máscara, porque ese texto es lo que
    no puede persistirse -- y una fila de cuarentena también es
    persistencia. Quien necesite el valor original lo tiene en L0, que es
    justamente el motivo por el que `cuarentena` guarda coordenadas y no
    copias.

    **Lo que el conductor tiene que hacer con esto** (tarea 5): una llamada
    a `poner_en_cuarentena` por cada `Rechazo`, con las coordenadas L0 del
    registro, `invariante=rechazo.invariante` y `detalle=rechazo.detalle`.
    Si no lo hace, el registro no queda en ninguna parte -- el reparto lo
    cuenta, pero contar no es dejar constancia."""

    id: int
    invariante: str
    detalle: str


class LoteVacio(ErrorIngesta):
    """La proyección de una ventana que L1 **ya sostiene** produjo cero
    registros, así que no se escribe nada.

    Es el cuarto invariante del proyecto ("un resultado vacío es un error,
    no un dato") en la capa de versionado, y el defecto de
    `06-validation.md` ("Why the empty-result invariant exists") un nivel
    más abajo. El daño concreto, que no es teórico: un lote vacío creído
    habría puesto lápida a un día entero -- el paso de lápidas cierra todo
    lo vigente que no venga en el lote, y en un lote vacío eso es todo --,
    la vista `WHERE valid_to IS NULL` se habría quedado a cero, y la
    siguiente pasada lo habría reinsertado entero fabricando un historial
    de correcciones que nunca ocurrió. Y un historial de correcciones
    fabricado es peor que no tener historial: es la única cosa que este
    almacén aporta sobre la fuente.

    Una ventana vacía sobre una ventana que L1 **tampoco** sostiene no es
    un error: no hay nada que destruir, y el reparto vuelve a cero. La
    guarda mira las versiones **vigentes** de esa ventana, no las filas que
    haya: una ventana ya enterrada del todo no sostiene nada, y volver a
    lanzar para siempre la dejaría sin poder reproyectarse nunca.
    """


class VentanaAjena(ErrorIngesta):
    """Alguna concesión del lote tiene una `fecha_concesion` distinta de
    la ventana que se está guardando. No se escribe nada.

    Sin esta guarda, un registro de otro día colado en la ventana
    equivocada haría que el paso de lápidas considerase "ausentes" a los
    registros reales del día y los enterrase **a todos** -- exactamente el
    daño del que protege `LoteVacio`, pero por una puerta que `LoteVacio`
    no vigila, porque el lote no está vacío. En el caso límite (un lote de
    un solo registro ajeno sobre una ventana de 291) la ventana entera
    queda con lápida y se inserta un registro que no es de ella.

    Es una anomalía de la fuente y no un bug nuestro: BDNS descarta en
    silencio los parámetros que no reconoce, y `l0.ingerir_dia` ya tiene su
    propia versión de esta guarda un nivel más arriba
    (`FiltroDeFechaIgnorado`). Que exista arriba no la hace redundante
    aquí: L1 se reproyecta desde L0 sin volver a pasar por `ingerir_dia`, y
    una guarda que sólo corre en el camino que ya no se recorre no es una
    guarda.
    """


class VentanaMenguada(ErrorIngesta):
    """El paso de lápidas iba a enterrar tantas versiones vigentes de la
    ventana que lo que sobrevive queda por debajo de `UMBRAL_MERMA`. No se
    escribe nada.

    Es la hermana de `taxonomias.LoteMenguado` en la tabla donde vive el
    dinero, y existe por el mismo motivo por el que aquella existe junto a
    `LoteVacio`: el caso extremo -- el lote vacío -- ya tiene su guarda, y
    el caso intermedio -- un lote que trae una fracción de la ventana --
    no estaba vigilado por nadie. `LoteVacio` mira "¿viene algo?" y
    `VentanaAjena` mira "¿es de este día?"; ninguna de las dos mira
    **cuánto** se está a punto de enterrar, que es el daño que las dos
    describen en sus docstrings.

    La revisión de rama completa midió la tercera puerta al mismo daño:
    con una palabra cambiada en una descripción de la taxonomía
    `instrumentos`, 289 de las 291 concesiones vigentes de un día recibían
    lápida, la reconciliación seguía cuadrando y la pasada siguiente las
    reinsertaba como `nuevas` -- historial fabricado, que es exactamente
    lo que `LoteVacio` existe para impedir. Esa puerta concreta la cierra
    `ids_cuarentenados` (ver `guardar_concesiones`): un `id` que el parser
    apartó ya no se da por ausente. Esta guarda es la red por si hay una
    cuarta: es de **cuánto**, no de **por qué**, así que no depende de
    conocer el mecanismo.

    Cuenta supervivientes, no llegadas, igual que `LoteMenguado`: los ids
    que quedan vigentes en la ventana tras escribir el lote, frente a los
    que había justo antes del paso de lápidas. Un `id` `corregido` o
    `reparseado` sobrevive -- su versión anterior se cerró, pero hay una
    nueva --, así que sólo cuentan las lápidas de verdad.

    **Qué hacer si la desaparición es real.** Si BDNS retirase de verdad
    casi un día entero, esta guarda lo rechazaría una y otra vez y no hay
    bandera para saltársela, por el mismo motivo que en `LoteMenguado`: el
    escape dejaría pasar también todos los vaciados accidentales futuros.
    La salida es la misma -- comprobar contra la fuente, dejar registrada
    la decisión, y aplicarla como un cambio deliberado y revisado, no
    bajando `UMBRAL_MERMA` para que quepa un caso.
    """


class IdRepetido(ErrorIngesta):
    """La ventana entrega el mismo `id` más de una vez, así que no hay una
    sola versión que guardar para ese id. No se escribe nada.

    **Es una anomalía de la FUENTE, no un bug nuestro**, y por eso es una
    clase aparte de `FilaIncoherente` desde la ronda de arreglo de
    costuras. Antes viajaba como `FilaIncoherente`, que el conductor lista
    entre los bugs que **no se anotan**: una ventana con un `id` duplicado
    abortaba la corrida entera -- medido: `proyectar(D, D+3)` no escribía
    nada, no llegaba a intentar los tres días siguientes y no dejaba el
    registro en cuarentena --, y el día quedaba sin camino de vuelta
    mientras la fuente siguiera publicando el duplicado.

    El comentario de la guarda que la lanza ya decía lo contrario que el
    docstring de `FilaIncoherente`: *"lo que pasó es que la ventana trajo
    el mismo registro dos veces"*, y *"nada en L0 lo impediría si lo
    hubiera"* -- `l0._recorte_vigente` cuadra el RECUENTO contra
    `total_elements`, y un registro repetido en dos páginas cuadra igual
    que dos distintos.

    La referencia es `VentanaAjena`, la otra guarda de lote que describe
    una anomalía de la fuente: se anota como fallo de esa ventana y el
    barrido sigue con la siguiente. Las dos tienen la misma forma -- un
    hecho sobre el lote que impide escribirlo, no un fallo de este código
    -- así que tienen que tener la misma clasificación.

    Sigue siendo, además, una guarda de **diagnóstico** y no de seguridad:
    sin ella `concesion_id_actual_idx` rechaza el segundo ejemplar igual
    (medido: cero filas escritas en los dos órdenes probados), pero
    culpando al parser y al esquema en vez de decir que la ventana trajo
    el mismo registro dos veces.
    """


class FilaIncoherente(ErrorIngesta):
    """La fila que se iba a escribir incumple una restricción de
    `concesion` o de `cuarentena`.

    **Esto describe un bug nuestro, y aun así se reetiqueta.** Es lo
    contrario de lo que hace `l0.guardar_pagina` -- allí se traducen las
    anomalías de la fuente y los bugs suben en crudo -- y la inversión es
    deliberada, no un descuido: en L1 no hay anomalías de la fuente que
    puedan violar una restricción, porque el parser ya las convirtió en
    filas de cuarentena antes de llegar aquí (ver
    `RESTRICCIONES_DE_LA_FUENTE`, que por eso está vacío). Si esta clase
    envolviera ese conjunto vacío, sería una excepción que ningún camino de
    código puede lanzar nunca: la guarda satisfecha con la propiedad
    incumplida, en forma de excepción. Lo que sí aporta reetiquetar es un
    diagnóstico: una `CheckViolation` desnuda dice el nombre de la
    restricción y nada más; esto dice además qué ventana y qué fila.

    **Que sea `ErrorIngesta` no la convierte en algo de lo que informar.**
    Es el mismo caso que `l0.PersonaFisicaEnL0` y `l0.ContenidoAlterado`,
    que también derivan de `ErrorIngesta` y que `barrido` lista en
    `_BUGS_QUE_NO_SE_ANOTAN` para re-lanzarlas **antes** del `except`
    general: son fallos esperados de ingesta para quien las lanza, y bugs
    para quien orquesta. Quien conduzca la proyección (tarea 5) tiene que
    ponerla en su lista equivalente; si la anota y sigue, habrá convertido
    una divergencia entre el parser y el esquema en una ventana
    "procesada".

    Una restricción que **no** esté clasificada sube en crudo, que es la
    dirección segura, y hay un test que compara los dos conjuntos contra
    `pg_constraint` + `pg_index` para que añadir una restricción sin
    decidir de qué lado cae ponga la tanda en rojo.

    Un `NOT NULL` también sube en crudo, pero por otro motivo y conviene no
    confundirlos: no tiene nombre de restricción (vive en
    `pg_attribute.attnotnull`), así que `exc.diag.constraint_name` llega a
    `None` y no hay nada por lo que clasificarlo. Comprobado, no supuesto:
    `test_l1.py::test_un_not_null_sube_en_crudo`.
    """


class FilaCuarentena(NamedTuple):
    """Una fila de `cuarentena` entera, con nombre y no por posición.

    Es también **la única fuente de verdad del orden de columnas** de las
    consultas de cuarentena de este módulo: el `SELECT` se arma con
    `FilaCuarentena._fields`, uno a uno con `sql.Identifier`, en vez de con
    una cadena escrita a mano que podría desincronizarse del
    `NamedTuple` que la interpreta (la grieta que encontró la re-revisión
    de la tarea 2 en `l0._recorte_vigente`).

    Lleva las seis coordenadas de L0 porque son lo que permite recuperar el
    registro crudo sin haberlo copiado -- `cuarentena` guarda una
    referencia, nunca una copia, y esa decisión sólo se sostiene si las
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
    """Precondición común a todo lo que escribe aquí, igual que en
    `l0.guardar_pagina`, `conteos.registrar_observacion` y
    `migraciones.aplicar`: sin `autocommit=False` no hay transacción que el
    llamante controle, y la atomicidad "una ventana, un commit" de la que
    depende la tarea 5 dejaría de existir sin que nada fallara."""
    if conn.autocommit:
        raise ValueError(
            f"{funcion} necesita una conexión con autocommit=False: la "
            f"transacción es responsabilidad de quien llama, y con "
            f"autocommit=True no hay ninguna que controlar"
        )


def _texto_sucio(valor: object) -> bool:
    """¿Hay un carácter de máscara o un `NUL` en alguna cadena de `valor`,
    por anidada que esté?

    Recorre la **estructura** (claves y valores de un `dict`, elementos de
    una lista) y no su serialización. Ver el porqué en
    `_sanear_para_cuarentena`: `json.dumps` escapa el `NUL`, así que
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
    máscara de BDNS en posición inicial.

    Corre **antes de tocar la base**, que es lo que permite decidir por la
    posición del asterisco: la excepción de Postgres no trae el valor, sólo
    el nombre de la restricción, y desde ahí los dos casos son
    indistinguibles. Ver `RESTRICCIONES_ESPEJADAS_EN_PYTHON` para el
    razonamiento completo y para por qué el espejo se limita a las dos
    columnas que de verdad llevan la CHECK.

    Cinco cosas comprueba, **en este orden y no en otro**, y ninguna es
    más estricta que el esquema:

    1. `es_mascara_inicial` en `beneficiario_raw` / `nif_beneficiario` ->
       `PersonaFisicaEnL1`. Va primero, y en una pasada propia sobre las
       dos columnas, porque **la restricción del propietario gana a
       cualquier otra clasificación** (re-revisión, NUEVO-3). Antes las
       cuatro comprobaciones iban entrelazadas en un solo bucle por campo,
       y una fila con un NUL *y* una máscara inicial salía como `Rechazo`
       -- o sea, a cuarentena, que es exactamente lo que la Global
       Constraint 1 prohíbe. No persistía ningún dato de la persona (el
       `detalle` lo construye este módulo) y sólo se alcanzaba con una
       `Concesion` construida a mano, pero el orden correcto es gratis.
    2. `contiene_mascara` en cualquier otra posición, en esas mismas dos
       columnas -- el espejo exacto de `NOT LIKE '%*%'`. `Rechazo`.
    3. `_NUL` en **cualquier** columna de texto: Postgres no lo admite en
       `text` en ninguna de ellas, así que aquí el "esquema" es el tipo y
       no una CHECK (revisión, N-2).
    4. Los enteros que no caben en su columna (re-revisión, NUEVO-2). El
       parser sólo comprueba `isinstance(valor, int)` y los `int` de
       Python no tienen tamaño, así que un `id` por encima de `2**63-1`
       produce una `Concesion` válida que Postgres rechaza con
       `NumericValueOutOfRange` -- `DataError`, ni `IntegrityError` ni
       `ErrorIngesta`. Ver `_RANGOS_ENTEROS`.

    5. `id_persona <= 0` (revisión de costuras de la unidad 5, C-1). Es
       el espejo de `concesion_id_persona_positivo`, añadida a `0007` en
       esa misma ronda. No es del tipo ni del rango -- cabe de sobra en un
       `bigint` --, es del **dominio**: `entidad` construye su clave
       primaria generada sobre este valor (`'idp:' || id_persona`) y lo
       rechaza si no es positivo, así que un cero escrito aquí dejaba la
       dimensión de la unidad 5 sin poder construirse **en cada
       reintento**, con una `CheckViolation` cruda. Va por el canal de
       `Rechazo` -> `cuarentena`, que es el que la unidad 4 tiene
       justamente para una anomalía de la fuente sobre una fila concreta.

    **Esta lista no está acotada por nada legible en la migración**, y por
    eso no es la única defensa: el `NUL` y el desbordamiento no son CHECK
    sino el tipo, y la codificación no es ni siquiera cosa de Postgres. El
    fondo de red por clase de excepción (`except DataError` en
    `guardar_concesiones`) recoge lo que esta enumeración no previó. Este
    espejo sigue haciendo falta para lo que sólo él puede hacer: separar
    la persona física del rechazo por la **posición** del asterisco, que
    desde la excepción es indistinguible.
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
    # diagnóstico es más específico: "no es positivo" dice qué pasa; "no
    # cabe en su columna" mandaría a buscar un desbordamiento que no hay.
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
        if tabla != _TABLA_CONCESION:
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
    llevan el carácter de máscara o un `NUL`, **no se persisten**.

    No es una excepción y no es un silencio: la fila de cuarentena se
    escribe igual -- que es lo que mantiene el registro visible y
    reprocesable -- pero con un `detalle` redactado que dice qué pasó y
    remite a L0.

    Por qué redactar y no rechazar: el caso real que la revisión midió
    (C-1, b) es el `detalle` de `instrumento_desconocido`, que el parser
    construye como `f"instrumento={instrumento_raw!r}"` e incrusta el texto
    crudo de la fuente. Un asterisco ahí no dice nada sobre personas
    físicas -- dice que el texto del instrumento lleva un asterisco -- pero
    la CHECK lo rechaza y la fila de cuarentena no llegaría a escribirse,
    dejando el día improyectable justo por el camino que existe para lo que
    no se puede normalizar.

    Por qué redactar y no sanear carácter a carácter: si el texto FUERA el
    nombre enmascarado de una persona física, quitarle los asteriscos
    persistiría el resto del nombre. Global Constraint 1 no admite ese
    riesgo, y la información no se pierde: `cuarentena` guarda coordenadas
    precisamente porque L0 ya es la copia.

    `parcial` se pone a `None` en vez de redactarse: es `jsonb` y hoy el
    parser nunca lo rellena, así que no hay una forma redactada que alguien
    vaya a leer.

    **Se mira la estructura, no su serialización** (re-revisión, NUEVO-1).
    La versión anterior hacía `json.dumps(parcial)` y buscaba los dos
    caracteres en el texto resultante. Para el asterisco funcionaba; para
    el `NUL` **no**, porque JSON obliga a escapar los caracteres de
    control y `json.dumps` lo convierte en una secuencia de seis
    caracteres -- con `ensure_ascii=False` igual que sin él --, de modo que
    `_NUL in texto` era **siempre falso**. La fila llegaba a `jsonb` y
    PostgreSQL la rechazaba con `UntranslatableCharacter`, que es
    `DataError`: ni `IntegrityError` (no pasaba por `_traducir`) ni
    `ErrorIngesta` (se llevaba la corrida). Era N-2 otra vez, por la otra
    columna de esta misma función, en la ronda que lo cerró. `_texto_sucio`
    recorre el `dict` y mira las cadenas de verdad."""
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
    rechazó por una vía que el espejo no previó.

    El detalle es a propósito **menos específico** que el del espejo -- es
    la degradación que se compra a cambio de no tumbar la ventana -- y no
    incrusta el valor ofensor. `exc.diag.message_primary` es texto que
    escribe el servidor, pero para algunos SQLSTATE lleva dentro el valor
    que falló (`invalid input syntax for type X: "..."`), así que sólo se
    copia si está limpio; si no, se dice que se omitió. Copiarlo sucio no
    haría daño -- `_sanear_para_cuarentena` lo redactaría al escribirlo --
    pero se llevaría por delante también la parte útil del mensaje."""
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
    subir en crudo si nadie la ha clasificado. Ver `FilaIncoherente`.

    `exc.diag.message_detail` es lo que Postgres manda como "Failing row
    contains (...)" (o, en una FK, "Key (...) is not present in table
    ..."): es lo que identifica **qué** fila del lote falló, que es
    justamente lo que un `executemany` no puede decir desde Python."""
    nombre = exc.diag.constraint_name
    detalle = exc.diag.message_detail or ""
    if nombre in RESTRICCIONES_ESPEJADAS_EN_PYTHON:
        # Estas cuatro las replica este módulo en Python antes de escribir
        # (ver `RESTRICCIONES_ESPEJADAS_EN_PYTHON`), así que si la base las
        # dispara es que el espejo y el esquema han dejado de coincidir.
        # **No se dice "el filtro de alcance ha fallado"**: era la
        # afirmación falsa que la revisión tumbó (C-1). Ni se escala a
        # `PersonaFisicaEnL1`, que aquí sería otra afirmación sin base --
        # este punto no sabe dónde está el asterisco, y el espejo, que sí
        # lo sabe, ya separó los dos casos.
        raise FilaIncoherente(
            f"{contexto}: la restricción {nombre} ha rechazado un valor que "
            f"el espejo en Python de este módulo daba por escribible. Los "
            f"dos predicados han dejado de coincidir: ver "
            f"RESTRICCIONES_ESPEJADAS_EN_PYTHON en boe_agent.db.l1. No "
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
            f"boe_agent.db.l1 para qué la protege. {detalle}"
        ) from exc
    # Sin clasificar -- incluido cualquier `NOT NULL`, que no trae nombre
    # de restricción -- sube tal cual: ante la duda, que se vea.
    raise exc


def _verificar_ventana_no_menguada(
    cur: psycopg.Cursor,
    tabla: sql.Identifier,
    ventana: str,
    dia: date,
    lapidas: int,
    trajo: int,
) -> None:
    """Rechaza la proyección si el paso de lápidas iba a enterrar tanto
    que lo que sobrevive queda por debajo de `UMBRAL_MERMA`. Ver
    `VentanaMenguada`.

    Se llama con las lápidas ya calculadas y **antes** de emitir su
    UPDATE, así que al lanzar no hay ninguna lápida puesta -- pero sí el
    lote insertado, que deshace el `rollback` del llamante.

    `trajo` es el número de ids distintos que la ventana entregó (lote y
    cuarentenas del parser): es lo que separa "la ventana vino corta" de
    "la ventana vino llena pero de otros ids", que un recuento de lápidas
    a solas confunde -- mismo criterio que el mensaje de
    `taxonomias.LoteMenguado`.

    La cuenta de vigentes se hace aquí y no se recibe hecha: tiene que ser
    el estado **resultante** (con el lote de esta pasada ya escrito),
    porque un `id` `corregido` o `reparseado` sobrevive a la pasada aunque
    su versión anterior se haya cerrado. Es el mismo motivo por el que
    `taxonomias._verificar_jerarquia` mira el estado **resultante** de la
    tabla, ya tombstoneada y dentro de la misma transacción, en vez del
    lote entrante."""
    cur.execute(
        sql.SQL(
            "SELECT count(*) FROM {t} WHERE fecha_concesion = %s AND valid_to IS NULL"
        ).format(t=tabla),
        (dia,),
    )
    (vigentes_ahora,) = cur.fetchone()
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
        f"({UMBRAL_MERMA:.0%}): {detalle}; no se escribe nada. Una ventana "
        f"que pierde de golpe casi todo lo que sostenía es, hasta que "
        f"alguien lo compruebe contra la fuente, indistinguible de un "
        f"fallo nuestro -- y la pasada siguiente reinsertaría lo enterrado "
        f"como `nuevas`, fabricando un historial que nunca ocurrió"
    )


def guardar_concesiones(
    conn: psycopg.Connection,
    *,
    ventana: str,
    concesiones: list[Concesion],
    source_url_por_id: dict[int, str],
    cuarentenar: Callable[[Rechazo], None],
    ids_cuarentenados: Collection[int],
) -> dict:
    """Deja en L1 la proyección de `ventana` y devuelve el reparto:
    `{'nuevas', 'sin_cambios', 'corregidas', 'reparseadas', 'lapidas',
    'rechazos'}`.

    **`cuarentenar` es obligatorio y es el destino de las filas que no se
    pueden escribir** (re-revisión, ronda 2, punto 1). Se llama una vez por
    cada `Rechazo`, al final y con todo lo demás ya escrito; lo normal es
    que envuelva `poner_en_cuarentena` con las coordenadas L0 que sólo el
    conductor tiene:

    ```python
    guardar_concesiones(
        conn, ventana=..., concesiones=..., source_url_por_id=...,
        cuarentenar=lambda r: poner_en_cuarentena(conn, ..., id_origen=r.id,
                                                  invariante=r.invariante,
                                                  detalle=r.detalle, ...),
    )
    ```

    Que sea un argumento **obligatorio** y no una clave del valor de
    retorno es la diferencia entre "documentado" e "imposible de
    olvidar": la ronda anterior devolvía los rechazos en
    `reparto['rechazos']` y nada obligaba a mirarlos, así que un registro
    podía quedar contado y no registrado, en silencio. Ahora olvidarse es
    un `TypeError` en el sitio de la llamada, antes de que corra nada. Una
    clave que el llamante puede no leer es el contrato más débil que
    existe, y este proyecto entero trata de que una guarda no se pueda
    satisfacer sin hacer la cosa.

    Este módulo sigue **sin** escribir la cuarentena: la escribe el
    callback. La separación que el brief quería se mantiene; lo que cambia
    es que el destino ya no es opcional.

    `'rechazos'` se conserva en el reparto, ahora como información y no
    como destino: es lo que permite al conductor cuadrar *registros leídos
    = nuevas + sin_cambios + corregidas + reparseadas + len(rechazos)*
    sin contar invocaciones del callback.

    Un `Rechazo` no aborta la ventana: una fila inescribible es un hecho
    sobre esa fila. Ver `Rechazo` y `RESTRICCIONES_ESPEJADAS_EN_PYTHON`
    para el caso que lo motivó.

    **`ids_cuarentenados` es la otra mitad del paso de lápidas**
    (revisión de rama completa, Critical 1). Son los `id` que la
    fuente SÍ publicó en esta ventana y que no llegan en `concesiones`
    porque **el parser** los apartó antes: un `RegistroEnCuarentena` no
    produce `Concesion`, así que sin nombrarlos aquí este módulo no puede
    saber que existen y los da por ausentes de la fuente.

    Medido antes de que existiera este parámetro, por el camino soportado
    (`taxonomias.cargar` con una palabra cambiada en una descripción de
    `instrumentos`): 289 de las 291 concesiones vigentes del día recibían
    lápida, la reconciliación seguía devolviendo `True`, y al corregir la
    taxonomía las 289 volvían como `nuevas` -- 289 lápidas y 289 primeras
    apariciones que nunca ocurrieron. Es el mismo daño que `LoteVacio`
    describe, por una puerta que ni `LoteVacio` (el lote no está vacío:
    trae 2) ni `VentanaAjena` (no es de otro día) vigilan.

    **Es obligatorio, por el mismo motivo que `cuarentenar` y desde la
    misma ronda.** No lo fue al principio: la ronda de costuras lo dejó con
    `()` por defecto, y el docstring de entonces daba una razón que sonaba
    a diseño -- que un llamante que ya trae `Concesion` hechas (los tests
    del almacén, los escenarios de aceptación) "no tiene nada que pasar, y
    obligarlos a escribir `()` no compra ninguna protección". **Eso era una
    racionalización de una restricción de alcance, no la decisión que se
    habría tomado libre**: `tests/test_bdd_unidad_4.py` llama a esta
    función directamente y en esa ronda estaba fuera de alcance, así que un
    parámetro obligatorio lo habría puesto en rojo sin que quien lo escribió
    pudiera arreglarlo. Queda dicho aquí en vez de disimulado, con el mismo
    criterio que `RESTRICCIONES_DE_LA_FUENTE` más arriba: una justificación
    que su propio autor declara falsa no se deja en el código.

    Esa restricción de alcance ya no existe, y el argumento de "imposible
    de olvidar" que sostiene que `cuarentenar` sea obligatorio aplica
    exactamente igual aquí. Olvidarse de `cuarentenar` pierde el registro
    siempre y en cualquier tamaño de lote. Olvidarse de esto tiene una
    segunda defensa -- en cuanto lo olvidado es una fracción apreciable de
    la ventana, el paso de lápidas se topa con `VentanaMenguada` y no
    entierra nada -- pero esa segunda defensa tiene un hueco propio: un
    lote donde sólo uno o dos ids estén cuarentenados y olvidados queda por
    encima del umbral y recibe su lápida falsa en silencio, sin que
    `VentanaMenguada` tenga nada de que protegerse. Medido, y con la
    precisión que el caso exige: quitando este argumento de la llamada del
    conductor, el escenario del hallazgo -- día ya proyectado, taxonomía
    que retrocede -- pasa de enterrar 289 de 291 a lanzar `VentanaMenguada`
    sin escribir nada; pero un lote que sólo pierde uno o dos no llega a
    disparar esa segunda defensa, y un valor por defecto convertía ese
    hueco en el único camino de vuelta. Un `TypeError` en el sitio de la
    llamada lo cierra sin coste: escribir `ids_cuarentenados=()` en un
    llamante que de verdad no tiene ids que declarar no compra ninguna
    protección, pero tampoco cuesta nada -- y dejarlo opcional sí costaba.

    Lo único que se hace con estos ids es meterlos en `vistos`: no se
    escribe ninguna fila, y su destino -- la fila de `cuarentena` -- lo
    escribe el conductor, que es quien tiene las coordenadas L0.

    Un `id` rechazado **queda fuera del paso de lápidas**. Si ya tenía una
    versión vigente, esa versión sigue viva con sus valores anteriores: el
    importe sigue cuadrando el total del organismo mientras la anomalía
    queda visible en cuarentena. Si el registro es nuevo, no entra en
    `concesion` en absoluto y su importe **no** cuenta -- lo que queda de
    él es la fila de cuarentena, que es lo que hace declarable "de los N
    registros del día, M no se pudieron almacenar".

    Para cada concesión escribible, frente a su versión vigente (`id = %s
    AND valid_to IS NULL`):

    - no hay vigente -> **`nueva`**: INSERT.
    - los **dos** hashes coinciden -> **`sin_cambios`**: cero SQL. Ni un
      UPDATE de cortesía de `ingested_at`.
    - `content_hash` difiere -> **`corregida`**: se cierra la vigente
      (`valid_to = now()`) y se inserta una versión nueva. La fuente
      cambió el registro.
    - `content_hash` coincide y `fila_hash` difiere -> **`reparseada`**:
      mismo cierre e inserción. La fuente no cambió; cambiamos nosotros.

    Y al final las **lápidas**: todo `id` con versión vigente cuya
    `fecha_concesion` es la ventana y que no viene en `concesiones` se
    cierra con `valid_to = now()`. Nunca un `DELETE`.

    Cuando se mueven los dos hashes manda `corregida`, la afirmación más
    fuerte -- mismo criterio que `l0.guardar_pagina` con
    `modificada`/`recontada`/`redeclarada`: decir `reparseada` de un
    registro que la fuente también corrigió escondería la corrección
    detrás de un arreglo nuestro.

    **Cuatro guardas, y ninguna deja nada en la tabla:**
    `VentanaAjena` (un registro de otro día), `IdRepetido` (el mismo `id`
    dos veces en el lote), `LoteVacio` (un lote vacío sobre una ventana
    que L1 sostiene) y `VentanaMenguada` (el paso de lápidas iba a
    enterrar más de lo que `UMBRAL_MERMA` consiente). Ver el docstring de
    cada una. Las tres primeras se comprueban en ese orden y antes de
    cualquier escritura, de modo que al lanzar no hay nada que deshacer.
    La cuarta no puede: cuánto se va a enterrar no se sabe hasta tener el
    lote escrito y la lista de lápidas delante, así que salta con filas ya
    insertadas y **exige el `rollback` del llamante** -- que es el mismo
    que ya hace `proyeccion._proyectar_ventana_con_detalle` para cualquier
    excepción. En todos los casos la transacción queda abierta y cerrarla
    es del llamante.
    Una cuarta cosa se comprueba en el mismo sitio y **no** es una guarda
    de lote sino de fila, `_revisar_escribible`: puede lanzar
    `PersonaFisicaEnL1` (un beneficiario enmascarado, Global Constraint 1)
    o apartar la fila como `Rechazo`.

    **Cero SQL en el camino sin cambios**, y eso incluye el paso de
    lápidas: la sentencia de cierre sólo se emite si hay algo que cerrar.
    Un `UPDATE ... WHERE <nada>` no rompería nada visible, pero haría
    inobservable la propiedad -- y `ingested_at` marca cuándo se observó
    este valor, no cuándo se volvió a mirar.

    **Una sola consulta para todo el lote, no una por registro.** El
    predicado es el mismo que describe el brief (`id = %s AND valid_to IS
    NULL`), sólo que pedido de una vez con `id = ANY(...)`. Lo que lo
    motiva: el mayor día real recorrido entero son **4.596**
    supervivientes en 220 páginas (`2025-11-03`, unidad 6 tarea 6,
    2026-09-14, vía `l0.cobertura`), y un viaje de ida y vuelta por
    registro serían 4.596 de ellos. Los cierres y las lápidas van
    igualmente en una sentencia cada uno, y los INSERT en un
    `executemany`.

    (Esta frase decía **134.226 supervivientes en 215 páginas** del
    2025-12-01. Esa cifra nunca salió de L0: es `total − finalidad=15`,
    la suposición de que todo lo que no es transporte es una
    organización. Medido, ese día tiene 4.291. La decisión de agrupar no
    cambia -- 4.596 viajes de ida y vuelta en una ventana siguen siendo
    4.596 --, pero el orden de magnitud que la justificaba era treinta
    veces mayor que el real, y una decisión de diseño sostenida por una
    cifra inventada es exactamente lo que este repositorio no se puede
    permitir aunque la decisión acierte.)

    El precio de agrupar, dicho en voz alta: cuando una restricción salta,
    Python ya no sabe qué elemento del lote la disparó. Por eso
    `_traducir` mete `exc.diag.message_detail` en el mensaje, que es donde
    Postgres pone la fila que falló. Y por eso el fondo de red de
    `DataError` reintenta fila a fila: ver más abajo.

    **El fondo de red** (re-revisión, ronda 2, punto 2). El espejo de
    `_revisar_escribible` es una lista de valores malos conocidos, y el
    conjunto de formas en que un valor puede ser inaceptable para el motor
    **no está acotado por nada legible en la migración**: el `NUL` y el
    desbordamiento no son CHECK sino el tipo, y la codificación no es
    siquiera cosa de Postgres. Tres vías se han encontrado midiendo, y la
    advertencia de que la lista no estaba cerrada se cumplió en la propia
    re-revisión. Así que además del espejo hay una red por **clase de
    excepción**: el `executemany` corre dentro de un `SAVEPOINT` y, si
    salta un `psycopg.errors.DataError`, se deshace hasta ahí y el lote se
    reinserta **fila a fila**, cada una en su propio savepoint; las que
    fallen con `DataError` salen como `Rechazo` en vez de tumbar la
    ventana. Es un camino lento que por definición se recorre casi nunca,
    y convierte "una vía nueva tumba la corrida" en "una vía nueva se
    cuarentena con un detalle menos específico".

    El espejo no sobra por tener la red: es lo único que puede separar una
    persona física de un rechazo por la **posición** del asterisco, que
    desde la excepción es indistinguible, y es lo que da los detalles
    nombrados.

    Precondición: `conn.autocommit` debe ser False. La transacción es del
    llamante y esta función no hace `commit` ni `rollback` -- tampoco al
    lanzar, así que la conexión puede quedar abortada hasta que el llamante
    la cierre.
    """
    _exigir_transaccion(conn, "guardar_concesiones")
    # Un `ventana` que no sea ISO es un bug de quien llama (la aritmética
    # de fechas del barrido), no una anomalía de la fuente: `ValueError`,
    # fuera de `ErrorIngesta`. Mismo criterio que
    # `conteos_dia_ventana_es_iso`. Y tiene que ser lo primero: sin
    # convertirla, la comparación de más abajo diría que TODO el lote es de
    # otra ventana y `VentanaAjena` daría un diagnóstico falso.
    dia = date.fromisoformat(ventana)

    # Cinco contadores y una lista: la sexta clave, `rechazos`, se declara
    # aquí para que el reparto tenga siempre la misma forma, también en el
    # camino del lote vacío.
    contadores: dict[str, Any] = dict.fromkeys(_CONTADOR.values(), 0)
    contadores["rechazos"] = []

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

    # `vistos` arranca con los ids que el PARSER apartó, no con el lote:
    # son ids que la fuente publicó en esta ventana igual que los demás,
    # y lo único que los distingue es que esta capa no recibe su versión
    # nueva. La guarda de `id` repetido, en cambio, sólo mira el lote: dos
    # ejemplares del mismo `id` en `concesiones` son dos versiones que
    # guardar para un id: un id cuarentenado y un id del lote no chocan
    # entre sí -- el cuarentenado no se escribe.
    vistos: set[int] = set(ids_cuarentenados)
    repetidos: list[int] = []
    del_lote: set[int] = set()
    for concesion in concesiones:
        if concesion.id in del_lote:
            repetidos.append(concesion.id)
        del_lote.add(concesion.id)
    vistos |= del_lote
    if repetidos:
        # No está en el brief, y **no es una guarda de seguridad**: es de
        # diagnóstico. Conviene decirlo con precisión, porque la primera
        # versión de este comentario afirmaba lo contrario -- que sin la
        # guarda se fabricaría una versión `corregida` falsa -- y resultó
        # ser falso al medirlo.
        #
        # Lo que se midió, quitando la guarda y ejecutando el caso: un
        # `id` repetido en el lote NO produce ninguna versión fabricada.
        # Los dos ejemplares se clasifican contra el mismo `SELECT`
        # inicial (hecho antes de insertar nada, así que la primera
        # inserción no es visible para la segunda clasificación), los dos
        # van al `executemany`, y `concesion_id_actual_idx` -- el índice
        # único parcial sobre `valid_to IS NULL` -- rechaza el segundo.
        # Cero filas escritas, en los dos órdenes probados (el `id` sin
        # versión previa y el `id` con una versión ya vigente). El esquema
        # ya sostiene la propiedad.
        #
        # Lo que la guarda sí cambia es QUÉ SE LE CUENTA A QUIEN DEPURA.
        # Sin ella el mensaje es "incumple la restricción
        # concesion_id_actual_idx ... el parser y el esquema han
        # divergido", que manda a mirar el parser y el esquema cuando lo
        # que pasó es que la ventana trajo el mismo registro dos veces. Es
        # el criterio de la ronda 5 de la tarea 3 -- `tipo_invalido` en
        # vez de `instrumento_desconocido` para un `instrumento` que no es
        # texto -- aplicado aquí: los dos caminos rechazan la fila, pero
        # sólo uno dice la verdad sobre por qué.
        #
        # Que el caso sea alcanzable es INFERENCIA, no medición: en el día
        # de fixture (600 registros) no hay ningún `id` repetido, y nada
        # en L0 lo impediría si lo hubiera -- `_recorte_vigente` cuadra el
        # RECUENTO contra `total_elements`, y un registro repetido en dos
        # páginas cuadra igual que dos distintos. Que los días crecen sí
        # está medido (+13,9 % en 24 horas, `tests/fixtures/README.md`);
        # que el orden de la fuente se desplace bajo ese crecimiento y
        # duplique un registro entre páginas no lo he comprobado contra la
        # API, y esta unidad no toca la red.
        raise IdRepetido(
            f"el lote de {ventana!r} trae {len(repetidos)} id(s) repetidos "
            f"({sorted(set(repetidos))[:5]}): la ventana entrega el mismo "
            f"registro más de una vez, así que no hay una sola versión que "
            f"guardar para ese id. No se escribe nada. (Sin esta comprobación "
            f"la base lo rechazaría igual, por concesion_id_actual_idx, pero "
            f"culpando al parser)"
        )

    # El espejo del esquema, fila a fila y antes de cualquier SQL. Puede
    # lanzar `PersonaFisicaEnL1` (asterisco inicial: Global Constraint 1,
    # se aborta) o apartar la fila como `Rechazo` (asterisco no inicial, o
    # un NUL: no es escribible, pero tampoco es motivo para tirar la
    # ventana). Ver `RESTRICCIONES_ESPEJADAS_EN_PYTHON`.
    rechazos: list[Rechazo] = []
    escribibles: list[Concesion] = []
    for concesion in concesiones:
        rechazo = _revisar_escribible(concesion)
        if rechazo is None:
            escribibles.append(concesion)
        else:
            rechazos.append(rechazo)
    contadores["rechazos"] = rechazos

    sin_url = sorted(c.id for c in escribibles if not source_url_por_id.get(c.id))
    if sin_url:
        # Error de uso de la API interna, no un fallo de ingesta: quien
        # llama tiene el `source_url` de cada registro porque se lo dio L0.
        # Sólo se exige de las escribibles: una fila rechazada no se
        # inserta, así que su `source_url` no hace falta.
        raise ValueError(
            f"faltan source_url para {len(sin_url)} concesiones del lote de "
            f"{ventana!r} ({sin_url[:5]}); `concesion.source_url` es NOT NULL "
            f"y no vacío, así que no se escribe nada"
        )

    tabla = sql.Identifier(_TABLA_CONCESION)
    try:
        with conn.cursor() as cur:
            if not concesiones:
                cur.execute(
                    sql.SQL(
                        "SELECT EXISTS (SELECT 1 FROM {t} "
                        "WHERE fecha_concesion = %s AND valid_to IS NULL)"
                    ).format(t=tabla),
                    (dia,),
                )
                (sostiene,) = cur.fetchone()
                if sostiene:
                    raise LoteVacio(
                        f"la proyección de {ventana!r} no ha producido ningún "
                        f"registro, pero L1 sostiene versiones vigentes de esa "
                        f"ventana: un lote vacío creído les pondría lápida a "
                        f"todas y la siguiente pasada las reinsertaría "
                        f"fabricando un historial de correcciones que nunca "
                        f"ocurrió. No se escribe nada"
                    )
                return contadores

            cur.execute(
                sql.SQL(
                    "SELECT id, version_id, content_hash, fila_hash FROM {t} "
                    "WHERE valid_to IS NULL AND id = ANY(%s)"
                ).format(t=tabla),
                (sorted(c.id for c in escribibles),),
            )
            vigente_por_id = {
                id_: (version_id, content_hash, fila_hash)
                for id_, version_id, content_hash, fila_hash in cur.fetchall()
            }

            # El plan: una entrada por fila que hay que escribir, con la
            # versión que cierra (si la hay) y el estado con el que
            # contará. Se materializa en vez de ir escribiendo sobre la
            # marcha porque el fondo de red necesita poder **rehacer fila
            # a fila** lo que el lote hizo de golpe, cierre incluido.
            plan: list[tuple[Concesion, int | None, str]] = []
            for concesion in escribibles:
                anterior = vigente_por_id.get(concesion.id)
                if anterior is None:
                    plan.append((concesion, None, ESTADO_NUEVA))
                    continue
                version_id, content_hash, fila_hash = anterior
                # LOS DOS HASHES. Quitar `fila_hash` de aquí es la
                # mutación que esta unidad exige ver en rojo: sin él, un
                # arreglo del parser informa "sin cambios" y la fila mal
                # parseada se queda en disco. Ver la cabecera.
                if (
                    content_hash == concesion.content_hash
                    and fila_hash == concesion.fila_hash
                ):
                    contadores[_CONTADOR[ESTADO_SIN_CAMBIOS]] += 1
                    continue
                estado = (
                    ESTADO_CORREGIDA
                    if content_hash != concesion.content_hash
                    else ESTADO_REPARSEADA
                )
                plan.append((concesion, version_id, estado))

            insercion = sql.SQL("INSERT INTO {t} ({cols}) VALUES ({vals})").format(
                t=tabla,
                cols=sql.SQL(", ").join(
                    sql.Identifier(c) for c in COLUMNAS_INSERTABLES
                ),
                vals=sql.SQL(", ").join(
                    sql.Placeholder() * len(COLUMNAS_INSERTABLES)
                ),
            )
            cierre = sql.SQL(
                "UPDATE {t} SET valid_to = now() WHERE version_id = ANY(%s)"
            ).format(t=tabla)

            def _valores(concesion: Concesion) -> tuple:
                return tuple(concesion) + (
                    source_url_por_id[concesion.id],
                    PARSER_VERSION,
                )

            if plan:
                a_cerrar = [v for _, v, _ in plan if v is not None]
                # El fondo de red: el cierre **y** la inserción del lote
                # dentro de un mismo savepoint. El cierre tiene que entrar
                # también -- si se quedara fuera, una fila `corregida`
                # cuya inserción fallara dejaría su versión anterior
                # cerrada y ninguna nueva: el registro desaparecería de
                # `vigentes` sin que nada lo dijera.
                #
                # SQL explícito y no `conn.transaction()`: ese gestor abre
                # una transacción de verdad -- con su COMMIT -- si la
                # conexión no estaba ya en una, y aquí la transacción es
                # del llamante. El SELECT de arriba ya nos ha dejado
                # dentro de una, así que el SAVEPOINT es válido.
                cur.execute("SAVEPOINT antes_del_lote")
                try:
                    # Cerrar antes de insertar: `concesion_id_actual_idx`
                    # no admite dos versiones vigentes del mismo `id` ni
                    # por un instante dentro de la misma transacción.
                    if a_cerrar:
                        cur.execute(cierre, (a_cerrar,))
                    cur.executemany(insercion, [_valores(c) for c, _, _ in plan])
                except psycopg.errors.DataError:
                    cur.execute("ROLLBACK TO SAVEPOINT antes_del_lote")
                    for concesion, version_id, estado in plan:
                        cur.execute("SAVEPOINT una_fila")
                        try:
                            if version_id is not None:
                                cur.execute(cierre, ([version_id],))
                            cur.execute(insercion, _valores(concesion))
                        except psycopg.errors.DataError as exc:
                            cur.execute("ROLLBACK TO SAVEPOINT una_fila")
                            rechazos.append(_rechazo_de_la_red(concesion, exc))
                        else:
                            cur.execute("RELEASE SAVEPOINT una_fila")
                            contadores[_CONTADOR[estado]] += 1
                else:
                    cur.execute("RELEASE SAVEPOINT antes_del_lote")
                    for _, _, estado in plan:
                        contadores[_CONTADOR[estado]] += 1

            # Las lápidas, al final y sobre el estado ya actualizado: todo
            # lo vigente de esta ventana que no venga en el lote. Se
            # consulta primero y sólo se emite el UPDATE si hay algo que
            # cerrar -- ver "cero SQL" en el docstring.
            #
            # `vistos` -- TODOS los ids que la ventana trajo: los del
            # lote, rechazados incluidos, **y los que el parser mandó a
            # cuarentena** (`ids_cuarentenados`). Un `id` que la fuente
            # sigue publicando no está ausente de la ventana sólo porque
            # esta capa no pueda almacenar su versión nueva; enterrarlo
            # haría desaparecer del total del organismo un importe que la
            # versión anterior sí tenía, y encima en silencio (revisión,
            # C-1, requisito 2; y revisión de rama completa, Critical 1,
            # para la mitad que faltaba: los del parser).
            cur.execute(
                sql.SQL(
                    "SELECT version_id FROM {t} WHERE fecha_concesion = %s "
                    "AND valid_to IS NULL AND id <> ALL(%s)"
                ).format(t=tabla),
                (dia, sorted(vistos)),
            )
            lapidas = [fila[0] for fila in cur.fetchall()]
            if lapidas:
                _verificar_ventana_no_menguada(
                    cur, tabla, ventana, dia, len(lapidas), len(vistos)
                )
                cur.execute(
                    sql.SQL(
                        "UPDATE {t} SET valid_to = now() WHERE version_id = ANY(%s)"
                    ).format(t=tabla),
                    (lapidas,),
                )
                contadores[_CONTADOR[ESTADO_LAPIDA]] = len(lapidas)
    except psycopg.errors.IntegrityError as exc:
        _traducir(exc, f"una fila del lote de {ventana!r}")

    # El destino de las filas que no se han podido escribir, y lo último
    # que hace esta función. Va al final, con el lote ya escrito, por dos
    # razones: si el callback falla, no deja a medias la escritura de L1
    # (aunque la atomicidad real la da la transacción del llamante), y si
    # fallara ANTES, la transacción quedaría abortada y todo el SQL de
    # arriba reventaría con un `InFailedSqlTransaction` que no dice nada
    # de lo que pasó de verdad.
    #
    # Lo que este callback lance sube tal cual: no se captura. Un registro
    # que no se puede escribir en `concesion` **ni** poner en cuarentena no
    # tiene dónde quedar, y seguir adelante sería perderlo en silencio.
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
    """Anota que un registro de L0 no se pudo normalizar. Devuelve cuál de
    los tres desenlaces ocurrió -- `CUARENTENA_INSERTADA`,
    `CUARENTENA_REPLAY` o `CUARENTENA_REABIERTA` --, y **al volver hay
    siempre una fila pendiente para ese grano**: eso es lo que significan
    los tres, y es la única razón por la que quien llama puede contar un
    registro como "en cuarentena".

    Reproyectar la misma observación con el **mismo** parser no duplica la
    fila: un replay no es una anomalía nueva. Con un parser distinto sí
    añade otra, porque saber que la versión 2 también lo rechazó -- o que
    dejó de rechazarlo -- es información que este libro existe para
    conservar. Lo decide `cuarentena_grano`, no una lectura: ver más abajo
    por qué la lectura que sí se hace no puede decidir nada.

    **El tercer desenlace, y por qué hacía falta** (revisión de rama
    completa, Critical 2). `cuarentena_grano` no incluye `resuelta_en`,
    así que una rotura nueva sobre una fila **ya resuelta** colisionaba
    con ella y el `ON CONFLICT DO NOTHING` se la tragaba entera: el
    conductor sumaba 1 a `cuarentenados` y no quedaba nada -- medido,
    `cuarentenados=289` con `cuarentena_pendiente=0` y `vigentes=2`, los
    289 registros en ninguna de las dos tablas de L1 y
    `reprocesar_cuarentena` devolviendo `{'ventanas': 0, 'fallos': 0}`
    sobre ellos. El grano vive en `0007`, ya fusionada, así que el arreglo
    tiene que caber aquí: la fila resuelta **se reabre**
    (`resuelta_en = NULL`) con el `invariante`, el `detalle` y el
    `parcial` de la rotura de hoy, y el `detalle` se queda con una nota
    que nombra **cuándo estaba resuelta**, para que reabrirla no borre en
    silencio el hecho de que una vez se resolvió. Es lo más parecido a una
    fila nueva que el grano consiente, y deja el registro donde
    `reprocesar_cuarentena` lo encuentra, que es lo que hace que la
    unidad sea capaz de recuperarlo.

    Lo que reabrir **no** puede arreglar, y conviene no fingir que sí:
    `detectada_en` se queda con la fecha de la PRIMERA detección de ese
    grano, porque una fila es una fila. La fecha de la rotura de hoy no
    cabe en ninguna columna de `0007`; lo que queda es que la nota de
    `detalle` fecha la resolución anterior, así que el intervalo sigue
    siendo legible aunque no esté en columnas propias.

    Que el desenlace sea un valor de retorno y no un detalle interno es
    deliberado: "una fila resuelta se ha vuelto a romper" es un hecho del
    que informar, y el conductor lo cuenta en
    `ResultadoVentana.reabiertas`. El contrato anterior -- un `bool` que
    los dos llamantes tiraban -- es la otra mitad de lo que hizo
    invisible este fallo.

    **Cero escrituras en el replay** (revisión de rama completa, Important
    4). La primera sentencia es un `SELECT` del grano, y si la fila ya
    existe y sigue pendiente esta función termina ahí: ninguna escritura,
    ningún valor de `cuarentena_id_seq` quemado. Antes se emitía un
    `INSERT ... ON CONFLICT DO NOTHING` por registro y por pasada, así que
    un día estable con 289 cuarentenas crónicas gastaba 289 sentencias y
    289 valores de secuencia en cada replay (medido: `last_value` de 289 a
    578 tras la segunda proyección) -- la propiedad "el camino sin cambios
    no emite SQL" se sostenía en el almacén y se rompía atravesando el
    conductor.

    Ese `SELECT` **no decide** si se inserta, que es lo que el contrato
    anterior evitaba a propósito ("entre el `SELECT` y el `INSERT` cabría
    otra transacción"): es un atajo que sólo puede ahorrar trabajo. Si
    dice que no hay fila pendiente, la decisión la sigue tomando el motor
    en una sola sentencia -- `INSERT ... ON CONFLICT ON CONSTRAINT
    cuarentena_grano DO UPDATE ... WHERE cuarentena.resuelta_en IS NOT
    NULL` --, que cubre los tres casos sin ventana de carrera: inserta si
    no había fila, reabre si la había resuelta, y no hace nada si entre
    medias alguien dejó una pendiente (y entonces el desenlace es un
    replay, que es la verdad).

    **`page_size` no está en la superficie que el brief describe y hace
    falta.** `cuarentena_l0_paginas_fk` referencia
    `l0_paginas_grano`, que desde `0005` son **seis** columnas
    (`fuente, endpoint, ventana, page_size, pagina, fetched_at`): sin
    `page_size` la fila no tiene a qué apuntar y la base la rechaza. Y
    `l0.leer_ventana` **no** lo devuelve -- `RegistroL0` trae `registro`,
    `pagina`, `fetched_at`, `posicion` y `source_url` y nada más --, así
    que quien conduzca la proyección tendrá que sacarlo de otro sitio
    (hoy, de `l0.cobertura(...)['page_size']`, que es el mismo recorte
    vigente del que salen los registros). Queda anotado en el report de
    esta tarea.

    **`detalle` y `parcial` se redactan si llevan el carácter de máscara o
    un `NUL`** (ronda de arreglo 1; revisión, C-1 (b)). El caso real
    medido: el `detalle` que el parser construye para
    `instrumento_desconocido` es `f"instrumento={instrumento_raw!r}"` e
    incrusta el texto crudo de la fuente, que puede llevar un asterisco --
    y `cuarentena_detalle_no_enmascarado` lo rechaza. Antes de esta ronda
    eso tiraba la fila de cuarentena y con ella el único camino que le
    quedaba a ese registro. Ahora la fila **se escribe igual**, con un
    `detalle` redactado que dice qué pasó y remite a L0. Ver
    `_sanear_para_cuarentena` para por qué se redacta entero en vez de
    quitarle los asteriscos.

    `parcial` viaja como `jsonb` de verdad (`Jsonb`), no como texto: la
    columna es `jsonb` y mandar una cadena la guardaría como un escalar
    JSON de tipo string. `None` se escribe como SQL NULL, no como el
    `'null'::jsonb` que produciría `Jsonb(None)` -- son cosas distintas y
    la columna es nullable precisamente para la primera.

    **Los cuatro enteros se comprueban contra el ancho de su columna**
    (ronda 3), con los mismos rangos que el espejo de `concesion`:
    `_RANGOS_ENTEROS`. No es simetría por simetría, son dos casos
    distintos y se tratan distinto:

    - `page_size`, `pagina` y `posicion` los produce **nuestro** código a
      partir de coordenadas que L0 ya guarda como `integer`, así que uno
      fuera de rango es un bug nuestro: `FilaIncoherente`.
    - `id_origen` viene del **registro de la fuente** y la columna es
      nullable. Un `id` que no cabe en `bigint` no puede tirar la fila de
      cuarentena -- detrás de ella no hay nada --, así que se escribe con
      `id_origen = NULL` y el motivo en el `detalle`. El `id` sigue
      recuperable desde L0 por las coordenadas, que es el trato de esta
      tabla desde el principio.

    La transacción es del llamante, igual que todo lo de este módulo.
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
        minimo, maximo = _RANGOS_ENTEROS[(_TABLA_CUARENTENA, campo)]
        if not minimo <= valor <= maximo:
            raise FilaIncoherente(
                f"la cuarentena de {ventana!r} trae {campo}={valor}, que no "
                f"cabe en su columna (el rango va de {minimo} a {maximo}). "
                f"Esa coordenada la produce este código a partir de una "
                f"página de L0, donde ya es un integer: es un bug nuestro"
            )
    if id_origen is not None:
        minimo, maximo = _RANGOS_ENTEROS[(_TABLA_CUARENTENA, "id_origen")]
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
                ).format(t=sql.Identifier(_TABLA_CUARENTENA)),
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
                    # `xmax = 0` es la forma de preguntarle al motor cuál
                    # de las dos ramas del upsert corrió: en una fila
                    # recién INSERTADA el xmax de la versión visible es 0,
                    # y en una ACTUALIZADA lleva el xid de esta
                    # transacción. Se pregunta en vez de deducirlo del
                    # SELECT de arriba porque el SELECT no vale como
                    # prueba de nada -- puede haber quedado obsoleto.
                    "RETURNING (xmax = 0)"
                ).format(
                    t=sql.Identifier(_TABLA_CUARENTENA),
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

    `ventana=None` las devuelve todas: es lo que necesita el modo
    "reprocesa lo que haya" de la tarea 5, mientras que pasar una ventana
    es para reprocesar un día concreto. No se ofrece un filtro por
    `invariante` porque hoy nadie lo necesita y un parámetro sin llamante
    no se puede comprobar que funcione.

    La transacción es del llamante: esto lee y no cierra nada."""
    consulta = sql.SQL("SELECT {cols} FROM {t} WHERE resuelta_en IS NULL").format(
        cols=sql.SQL(", ").join(sql.Identifier(c) for c in FilaCuarentena._fields),
        t=sql.Identifier(_TABLA_CUARENTENA),
    )
    parametros: tuple = ()
    if ventana is not None:
        consulta = consulta + sql.SQL(" AND ventana = %s")
        parametros = (ventana,)
    consulta = consulta + sql.SQL(" ORDER BY id")

    with conn.cursor() as cur:
        cur.execute(consulta, parametros)
        return [FilaCuarentena(*fila) for fila in cur.fetchall()]


def marcar_resuelta(conn: psycopg.Connection, *, id_cuarentena: int) -> None:
    """Marca una fila de cuarentena como resuelta (`resuelta_en = now()`).

    Una fila que **ya** estaba resuelta no se vuelve a marcar y no se emite
    ninguna escritura: reprocesar dos veces no puede reescribir cuándo se
    resolvió, por el mismo motivo por el que el camino `sin_cambios` no
    mueve `ingested_at`. Un `id` que no existe es un error de uso
    (`ValueError`), no un no-op silencioso: "no he encontrado la fila" y
    "ya estaba" son cosas distintas y sólo una de las dos es correcta.

    La transacción es del llamante."""
    _exigir_transaccion(conn, "marcar_resuelta")
    tabla = sql.Identifier(_TABLA_CUARENTENA)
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


def vigentes(conn: psycopg.Connection, *, ventana: str) -> list[dict[str, Any]]:
    """Las versiones vigentes (`valid_to IS NULL`) de una ventana, en orden
    de `id`, como diccionarios con las treinta columnas de la tabla.

    Es la vista que contesta "¿qué sostiene L1 ahora mismo para este día?"
    -- la que un lote vacío creído habría dejado a cero. Devuelve `[]` para
    una ventana que no se ha proyectado: igual que `l0.leer_ventana`, la
    respuesta honesta de una ventana vacía es "nada", y que eso sea o no un
    error lo decide quien llama (es `guardar_concesiones` quien tiene el
    contexto para saberlo, y por eso la guarda de `LoteVacio` vive allí).

    La lista de columnas es `COLUMNAS_VERSION`, derivada de
    `Concesion._fields`, no escrita a mano: ver el comentario de esa
    constante.

    La transacción es del llamante."""
    dia = date.fromisoformat(ventana)
    with conn.cursor() as cur:
        cur.execute(
            sql.SQL(
                "SELECT {cols} FROM {t} "
                "WHERE fecha_concesion = %s AND valid_to IS NULL ORDER BY id"
            ).format(
                cols=sql.SQL(", ").join(sql.Identifier(c) for c in COLUMNAS_VERSION),
                t=sql.Identifier(_TABLA_CONCESION),
            ),
            (dia,),
        )
        return [
            dict(zip(COLUMNAS_VERSION, fila, strict=True)) for fila in cur.fetchall()
        ]
