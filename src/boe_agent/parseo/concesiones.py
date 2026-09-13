"""Parser puro de concesiones BDNS: de registro crudo (L0) a fila de L1.

Este módulo no importa `httpx` ni `psycopg`, ni recibe un `Cliente`
**directamente**, y `parsear` no hace ninguna llamada de red por su
cuenta -- eso es lo que hace posible que su tanda de tests corra sin red
ni Postgres, y hoy es una propiedad estructural comprobada, no una
promesa (Global Constraint 3): `tests/test_parseo_concesiones.py::TestPurezaEstructural`
importa este módulo en un intérprete limpio y mira `sys.modules`.

**No siempre fue así.** Hasta la unidad 4, este módulo reutilizaba
`serializar_canonico`/`hash_canonico` desde `boe_agent.db.l0` (que
arrastra `psycopg`) y `es_persona_fisica` desde `fuentes.bdns` (que
arrastra `httpx`/`boe_agent.http`). Lo primero se resolvió moviendo esas
dos funciones a `boe_agent.canonico`, sin dependencias fuera de la
librería estándar (limpieza de integración de la unidad 4). Lo segundo se
resuelve en esta misma unidad (consolidación del predicado de la
máscara): la definición de "qué es la máscara de BDNS" -- el carácter y
sus dos predicados, inicial y en cualquier posición -- se movió a
`boe_agent.mascara`, otro módulo sin dependencias fuera de la librería
estándar, así que este módulo ya no tiene motivo para importar
`fuentes.bdns` en absoluto. `TestPurezaEstructural` documentaba la fuga
restante con un `xfail`; con esta unidad esa propiedad pasa a sostenerse
de verdad y el `xfail` se retira.

`parsear` recibe el diccionario tal y como lo guardó L0 y devuelve un
objeto de dominio (`Concesion`) o un motivo de cuarentena
(`RegistroEnCuarentena`), nunca los dos ni ninguno.

## Tres hechos medidos que este módulo resuelve

(Medido sobre `tests/fixtures/concesiones_2026-09-03.json`, 600 registros,
y `docs/superpowers/specs/ingestion/02-api-bdns.md`.)

1. **`finalidad` no viene en el registro** -- ni siquiera como `null`: la
   clave no existe. `01-model.md` la pide con invariante de cobertura del
   100%, pero un invariante sobre una columna que ningún camino de código
   puede rellenar se cumple vacuamente o falla siempre, y en los dos casos
   deja de informar. Por eso esta columna **no se crea**; se guarda
   `id_convocatoria` y la unidad que ingiera `convocatorias/busqueda`
   traerá `finalidad`.

2. **`instrumento` es texto libre, no un id, y el emparejamiento exacto
   falla en silencio sobre el 99,5% de los registros de organización.**
   BDNS trae `"SUBVENCIÓN y ENTREGA DINERARIA SIN CONTRAPRESTACIÓN "` ('y'
   minúscula, espacio final); la taxonomía trae la misma frase con 'Y'
   mayúscula. Un `==` empareja solo las `GARANTÍA` -- que coinciden letra
   por letra -- y dejaría sin id casi todo lo demás. Por eso se normaliza
   (`casefold` + colapsar espacios + `strip`) antes de comparar, y un
   `instrumento` que aun así no empareje es **cuarentena**, no un `NULL`:
   decide si `ayuda_equivalente` diverge de `importe`
   (`docs/superpowers/specs/storage/02-importes.md`), así que es portante
   para el dinero. Ver `tests.TestLaTrampaDelEmparejamiento`, que fija los
   291/289/2 medidos.

3. **El NIF no es un campo: es el prefijo de `beneficiario`.** No hay
   `nifCif` en la respuesta. Se extrae el primer token de `beneficiario` si
   empareja alguna de las tres formas de NIF español; si no, el registro se
   admite igual con `nif_beneficiario = None` (el cubo de "no identificado"
   de `05-scope-rules.md`). Se guarda además `id_persona` -- la clave de la
   propia fuente, distinta de nuestra extracción -- para que una unidad
   futura pueda contrastarlas.

## El diseño portante: dos hashes, no uno

Una fila de L1 es función de dos cosas: el registro crudo y el parser. Si
la detección de "¿ha cambiado esta fila?" mirase solo el hash del crudo
(`content_hash`), un arreglo de este módulo -- que no cambia el registro
fuente -- no produciría ninguna escritura: el hash del crudo seguiría
igual y la fila mal parseada se quedaría en disco. Por eso cada
`Concesion` lleva también `fila_hash`, el hash de sus propios valores
normalizados. La comparación de "sin cambios" (unidad 4, tarea 4) exige
que **los dos** coincidan. Ver `docs/superpowers/specs/storage/05-versionado.md`
y la sección "The load-bearing design decision" del brief de esta tarea.

## Una nota sobre la pureza, `httpx`/`boe_agent.http` y `psycopg`

`content_hash` y `fila_hash` reutilizan `canonico.serializar_canonico` /
`canonico.hash_canonico` (`boe_agent.canonico`) -- una sola implementación
de la forma canónica en todo el proyecto, para que el hash de aquí sea
comparable con el de L0. `boe_agent.canonico` no tiene ninguna dependencia
fuera de la librería estándar, así que esta reutilización no arrastra
nada: hasta la limpieza de integración de la unidad 4 vivía en
`boe_agent.db.l0`, y de ahí sacaba `psycopg` como dependencia de import
(no de red -- `l0.py` solo *importaba* `psycopg`, no abría conexión
alguna al cargar).

La clasificación de persona física reutiliza, igual, `es_mascara_inicial`/
`contiene_mascara` de `boe_agent.mascara` -- sin dependencias fuera de la
librería estándar también. Hasta esta unidad se reutilizaba
`es_persona_fisica` de `fuentes.bdns` en su lugar, y esa reutilización sí
arrastraba `httpx`/`boe_agent.http`: la definición que hacía falta (qué
carácter es la máscara, y qué significa "inicial") vivía en un módulo que,
además, sabía hablar con la red. Moverla a `boe_agent.mascara` deja las
dos reutilizaciones de este módulo con la misma forma: una definición
compartida, sin dependencias, en vez de un módulo hermano que hace falta
importar entero por una función.

La extracción de NIF (punto 3 de la lista de arriba) sigue exactamente la
misma consolidación, en la unidad 5, tarea 1 (PLAN, decisión D6):
`_DNI`/`_NIE`/`_CIF` y `_extraer_nif` vivían definidas aquí y en ningún
otro sitio -- la propia unidad 5 iba a necesitar la misma lógica en la
proyección de entidades, y ahí es donde nacen las copias, exactamente
como pasó con la máscara. Se consolidan en `boe_agent.nif` -- sin
dependencias fuera de la librería estándar, igual que `boe_agent.canonico`
y `boe_agent.mascara` -- **antes** de que exista una segunda copia: este
módulo importa `extraer_nif` de ahí (como `_extraer_nif`, para no tocar
ningún sitio que ya lo llama ni ningún test que lo parchea) en vez de
definirlo. `tests/test_nif.py` prueba la consolidación en las mismas tres
formas que `tests/test_mascara.py`, **incluida la comparación de texto
contra `migraciones/0008_entidades.sql`**.

(Revisión de rama, M-7, corregido 2026-09-13. Este párrafo terminaba en
*"-- salvo la comparación contra una migración, que todavía no existe
para `entidad`"*. Era cierto cuando lo escribió la tarea 1 y dejó de
serlo en esta misma rama: `migraciones/0008_entidades.sql` existe, su
CHECK `entidad_nif_es_una_forma_publicada` lleva los tres literales, y
`tests/test_nif.py::TestElPatronDeLaMigracionNoSeMueveSinElCodigo` hace
exactamente esa comparación. La salvedad se retira; las tres formas se
prueban sin excepción.)
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import NamedTuple

from boe_agent import canonico
from boe_agent.errores import ErrorIngesta
from boe_agent.mascara import MASCARA, contiene_mascara, es_mascara_inicial
from boe_agent.nif import extraer_nif as _extraer_nif

#: Versión de este parser: qué lógica produjo por primera vez los valores
#: de una fila. No cambia cuando un parser nuevo produce los mismos
#: valores -- ver "The load-bearing design decision" en el brief.
PARSER_VERSION = "concesiones_l1/1"

INVARIANTE_INSTRUMENTO = "instrumento_desconocido"
INVARIANTE_CAMPO_AUSENTE = "campo_obligatorio_ausente"
INVARIANTE_TIPO = "tipo_invalido"
INVARIANTE_FECHA = "fecha_invalida"
#: Revisión, ronda 3: quinto invariante, añadido por la revisión propia de
#: la migración (`migraciones/0007_l1_concesiones.sql`,
#: `CONSTRAINT cuarentena_invariante_valido`) para los rechazos que no son
#: ni una ausencia ni un tipo incorrecto: el campo **está**, tiene el
#: **tipo correcto**, pero su **valor** es uno que una `CHECK` de
#: `concesion` rechaza (una cadena obligatoria vacía, un importe negativo,
#: un importe no finito -- `NaN`/`Infinity`/`-Infinity` son `Decimal`
#: perfectamente válidos, así que el tipo no es el problema). Antes de
#: este quinto valor, este módulo clasificaba esos casos como
#: `INVARIANTE_TIPO` o `INVARIANTE_CAMPO_AUSENTE` -- las dos, según la
#: propia migración, mentiras: el tipo era correcto, y el campo no estaba
#: ausente, estaba vacío. Ver el criterio completo en el docstring de
#: `parsear` y la ronda de arreglo 3 del report de esta tarea.
INVARIANTE_VALOR_FUERA_DE_RANGO = "valor_fuera_de_rango"
INVARIANTES = frozenset(
    {
        INVARIANTE_INSTRUMENTO,
        INVARIANTE_CAMPO_AUSENTE,
        INVARIANTE_TIPO,
        INVARIANTE_FECHA,
        INVARIANTE_VALOR_FUERA_DE_RANGO,
    }
)

# Las tres formas de NIF español y su extracción del prefijo de
# `beneficiario` vivían aquí hasta la unidad 5, tarea 1 -- ver el
# docstring del módulo. Ahora viven en `boe_agent.nif`
# (`DNI`/`NIE`/`CIF`, `extraer_nif`), importado arriba como
# `_extraer_nif`. (Ronda de arreglo 1, m-7: este bloque no documenta
# ninguna asignación -- `#` normal, no `#:` de Sphinx.)

#: Campos NOT NULL de la tabla `concesion` (`migraciones/0007_l1_concesiones.sql`,
#: la fuente de verdad de nulabilidad -- ver la ronda de arreglo 1 de esta
#: tarea), con el nombre que traen en el registro crudo (no el snake_case
#: de la columna). Revisión, ronda 3: esta lista sólo comprueba
#: **ausencia** -- la clave no está, o vale `None`. Una cadena vacía ya
#: NO cuenta como ausente aquí (ver `_CAMPOS_TEXTO_OBLIGATORIOS` más
#: abajo): el campo SÍ está, tiene el tipo correcto (`str`), y es su
#: VALOR el que una `CHECK` de la migración rechaza --
#: `INVARIANTE_VALOR_FUERA_DE_RANGO`, no `INVARIANTE_CAMPO_AUSENTE`. La
#: propia migración marcó esta confusión como el motivo de añadir el
#: quinto invariante. `beneficiario` se comprueba aparte, antes de nada,
#: porque de él depende la detección de persona física
#: (`es_mascara_inicial` necesita un `str` legible).
#:
#: `nivel2`, `url_br`, `descripcion_cooficial`, `nivel3` y `codigo_invente`
#: son nullable en la tabla y por eso NO están en esta lista -- un registro
#: sin ellos se admite con `None`, no va a cuarentena -- pero por dos
#: motivos medidos distintos, no uno solo. Cifras medidas sobre
#: `tests/fixtures/concesiones_2026-09-03.json`, con su denominador al
#: lado en cada caso (revisión, Q-9: una cifra sin denominador no afirma
#: nada comprobable):
#:   - `descripcion_cooficial` sí viene vacío con frecuencia: 454/600
#:     registros totales del día (234/291 sobre las organizaciones, que es
#:     la población que de verdad llega aquí -- las 309 personas físicas
#:     nunca alcanzan este parser).
#:   - `codigo_invente`: 505/600 (199/291 sobre organizaciones).
#:   - `nivel3`: 7/600 (5/291 sobre organizaciones).
#:   - `nivel2` y `url_br`, en cambio, vienen **rellenos en los 600 de 600**
#:     registros de este fixture (0/600, 0/291) -- un día no basta para
#:     afirmar que la fuente los deja vacíos "a menudo". Esa frase estaba
#:     en un comentario de `migraciones/0007_l1_concesiones.sql` (tarea 1,
#:     medido en `.worktrees/u4-esquema` @ `448ea22`) y es falsa contra
#:     este fixture; si sigue así en esa rama es algo que este módulo no
#:     controla ni necesita para ser correcto -- son nullable de todas
#:     formas porque un solo día medido no demuestra que la fuente los
#:     rellene siempre, y declararlos NOT NULL aquí mandaría a cuarentena
#:     un registro legítimo el día en que no vengan, en vez de admitirlo
#:     con `None`.
_CAMPOS_OBLIGATORIOS = (
    "id",
    "codConcesion",
    "fechaConcesion",
    "fechaAlta",
    "importe",
    "ayudaEquivalente",
    "instrumento",
    "idConvocatoria",
    "numeroConvocatoria",
    "convocatoria",
    "nivel1",
    "tieneProyecto",
    "idPersona",
)

#: Los obligatorios que son columnas `text` con su propio `CHECK ... <> ''`
#: en la migración (`cod_concesion`, `numero_convocatoria`, `convocatoria`,
#: `nivel1` -- la extensión "revisión, I1" de la migración; `instrumento`
#: comparte la misma regla pero se comprueba aparte, junto al
#: emparejamiento con la taxonomía, más abajo en `parsear`). Dos
#: comprobaciones, en este orden, porque son dos fallos distintos:
#: no ser `str` es `INVARIANTE_TIPO` (ver
#: `_CAMPOS_TEXTO_NULABLES`, re-revisión N-3); ser un `str` en blanco tras
#: `strip()` -- vacío del todo o de puros espacios, unidad 4, limpieza de
#: integración -- es `INVARIANTE_VALOR_FUERA_DE_RANGO`, no
#: `INVARIANTE_CAMPO_AUSENTE`. Las
#: obligatorias que NO son texto (`fechaConcesion`/`fechaAlta` -- fechas;
#: `importe`/`ayudaEquivalente` -- decimales; `tieneProyecto` -- booleano)
#: no están aquí porque una cadena vacía en ellas ya cae de forma natural
#: en su propio chequeo de tipo más abajo
#: (`INVARIANTE_FECHA`/`INVARIANTE_TIPO`): no hay una `CHECK ... <> ''` de
#: la migración de la que esta lista sea la contraparte para esos campos.
_CAMPOS_TEXTO_OBLIGATORIOS = (
    "codConcesion",
    "numeroConvocatoria",
    "convocatoria",
    "nivel1",
)

#: Las columnas `text` nullable alimentadas por la fuente. Nullable quiere
#: decir que `None` (o la clave ausente) es un valor legítimo -- **no** que
#: la columna acepte cualquier tipo: sigue siendo `text`. Presentes y no
#: `str`: `INVARIANTE_TIPO`.
#:
#: Re-revisión, N-3 (**Important**): hasta la ronda 4 no había en todo el
#: módulo ningún `isinstance(..., str)` salvo el de `beneficiario`, así que
#: estos cinco campos y los cuatro de `_CAMPOS_TEXTO_OBLIGATORIOS` admitían
#: cualquier cosa sin convertirla. Es literalmente la otra mitad del bug
#: que la ronda 3 cerró para `_CAMPOS_ENTEROS_OBLIGATORIOS`: allí un valor
#: no entero entraba sin convertir en un campo tipado `int`, aquí un
#: no-texto entraba sin convertir en uno tipado `str`. Medido por el
#: re-revisor en **una sola fila admitida como `Concesion` válida**:
#: `cod_concesion=12345`, `convocatoria=['una','lista']`, `nivel1=7`,
#: `nivel2={'a':1}`, `url_br=3.14`. Reproducido y cerrado por
#: `TestCamposDeTextoConTipoInvalidoRonda4` en el fichero de tests.
#:
#: **No se convierte con `str()` por amabilidad.** Un `str(['una','lista'])`
#: guardaría `"['una', 'lista']"` en una columna `text`: una representación
#: que nadie eligió, indistinguible aguas abajo de un texto que la fuente
#: hubiera publicado de verdad. La fuente mandó otra cosa, y hacerla
#: visible es exactamente para lo que existe la cuarentena.
#:
#: Ronda 5: `instrumento` era el último resto del `str()` amable y ya no
#: lo es -- ver su bloque en `parsear`. Las once columnas de texto que
#: vienen de la fuente tienen hoy chequeo de tipo: estas cinco, las cuatro
#: de `_CAMPOS_TEXTO_OBLIGATORIOS`, y `beneficiario` e `instrumento` con
#: el suyo propio donde tiene que correr.
_CAMPOS_TEXTO_NULABLES = (
    "descripcionCooficial",
    "nivel2",
    "nivel3",
    "codigoInvente",
    "urlBR",
)

#: Los obligatorios `bigint` de la tabla: sin su propio `CHECK` de rango,
#: pero tienen que ser `int` de verdad -- de lo contrario, una cadena
#: vacía (u otro valor no entero) se colaría sin convertir en un campo
#: tipado como `int` en `Concesion`. `INVARIANTE_TIPO` si no lo son.
_CAMPOS_ENTEROS_OBLIGATORIOS = ("id", "idConvocatoria", "idPersona")


class PersonaFisicaEnL1(ErrorIngesta):
    """Un registro con `beneficiario` enmascarado llegó a L1.

    La restricción vinculante del proyecto es estructural: ninguna persona
    física se persiste en ninguna capa, y el filtro corre en el borde de
    ingesta, antes de L0. Si uno de estos registros llega hasta aquí, el
    filtro de arriba falló -- es un bug nuestro, no una anomalía de la
    fuente -- y por eso se lanza en crudo. **Nunca se pone en cuarentena**:
    una fila de cuarentena es persistencia (aunque sea provisional), y
    persistir a esa persona es exactamente lo que la restricción prohíbe.
    """


class TaxonomiaInstrumentosVacia(ErrorIngesta):
    """Se pidió construir el índice de instrumentos a partir de cero
    filas. No se parsea nada.

    **Es un error de operación, no una anomalía de la fuente**: la
    taxonomía `instrumentos` no se ha cargado (o todas sus filas están
    cerradas), y lo que falta es correr `python -m boe_agent.db.taxonomias`
    antes de proyectar. Por eso el mensaje dice el arreglo y no sólo el
    síntoma, y por eso `proyeccion` la deja subir en crudo en vez de
    anotarla como el fallo de una ventana concreta: si la taxonomía está
    vacía para el día 1 de un backfill, lo está para los 365, y anotar 365
    fallos idénticos entierra la causa en vez de nombrarla.

    **Por qué existe, medido** (unidad 6, candidato C-42 del mapa de
    costuras): sin esta guarda, un índice vacío no lanzaba nada. `.get()`
    sobre `{}` devuelve `None` para todo instrumento, así que **todo**
    registro salía `INVARIANTE_INSTRUMENTO` -- ver la cuarentena de
    `instrumento` en `parsear` --, el lote llegaba vacío a
    `l1.guardar_concesiones`, y sobre una tabla virgen `LoteVacio` no
    salta (no hay nada vigente que proteger) ni `VentanaMenguada` tampoco
    (no hay lápidas). Cuatro guardas individualmente correctas componiendo
    un silencio: un backfill de 365 días terminando con `concesion` vacía,
    ~1,2 M filas de cuarentena y código de salida 0.

    Vive en el constructor del índice y no en quien lee la base porque el
    constructor es el único sitio por el que hay que pasar: `proyeccion`
    lee la tabla, pero cualquier otro conductor que se escriba mañana --
    lea de donde lea -- tiene que construir su índice aquí. El caso
    "la tabla ni siquiera existe" no necesita guarda: ese `SELECT` ya
    revienta solo.
    """


class RegistroEnCuarentena(NamedTuple):
    """Un registro que no se pudo normalizar, con el motivo.

    Es un valor, no una excepción: proyectar una ventana de miles de
    registros no puede pararse porque uno esté mal formado. `invariante`
    es uno de los cinco de `INVARIANTES` (cuatro hasta la ronda 3, que
    añadió `INVARIANTE_VALOR_FUERA_DE_RANGO`); `detalle` nombra el campo
    responsable; `parcial` queda reservado para una futura vista de
    revisión de cuarentena y hoy siempre es `None` -- ningún camino de
    este parser tiene todavía un motivo para rellenarlo."""

    invariante: str
    detalle: str
    parcial: dict | None


class Concesion(NamedTuple):
    """Una fila normalizada de la tabla `concesion` (L1).

    El conjunto y la nulabilidad de los campos siguen literalmente
    `migraciones/0007_l1_concesiones.sql` (`CREATE TABLE concesion`), que es
    la fuente de verdad -- no `docs/superpowers/specs/storage/01-model.md`,
    que está parcialmente desfasado (no lista `numero_convocatoria`,
    `convocatoria`, `descripcion_cooficial`, `codigo_invente`,
    `instrumento_raw` ni `ayuda_supera_importe`, todas columnas reales de la
    tabla). `TestColumnasDeDominioCoincidenConLaMigracion`, en el fichero de
    tests, lee la migración y ata este conjunto de campos al de la tabla
    para siempre: si alguna de las dos cambia sin la otra, ese test se pone
    rojo."""

    id: int
    cod_concesion: str
    fecha_concesion: date
    fecha_alta: date
    nif_beneficiario: str | None
    beneficiario_raw: str
    id_persona: int
    importe: Decimal
    ayuda_equivalente: Decimal
    ayuda_supera_importe: bool
    instrumento: int
    instrumento_raw: str
    id_convocatoria: int
    numero_convocatoria: str
    convocatoria: str
    descripcion_cooficial: str | None
    nivel1: str
    nivel2: str | None
    nivel3: str | None
    codigo_invente: str | None
    url_br: str | None
    tiene_proyecto: bool
    content_hash: str
    fila_hash: str


def _normalizar_instrumento(descripcion: str) -> str:
    """`" ".join(descripcion.split()).casefold()` -- colapsa espacios
    internos (incluido el final, que `split()` descarta) y hace
    insensible a mayúsculas la comparación. Ver el punto 2 del docstring
    del módulo: es la única defensa contra la 'y'/'Y' de BDNS."""
    return " ".join(descripcion.split()).casefold()


def _saneado_para_detalle(texto: str) -> str:
    """`texto`, listo para incrustarse en un `detalle` de cuarentena.

    `cuarentena.detalle` tiene su propio `CHECK ... NOT LIKE '%*%'`
    (`cuarentena_detalle_no_enmascarado`, la misma restricción del
    propietario que protege `concesion.beneficiario_raw`), porque un
    mensaje de diagnóstico que copia texto crudo de la fuente
    ("no pude emparejar X") puede llevar el mismo carácter con el que
    BDNS enmascara a las personas físicas -- y si lo lleva, la fila de
    cuarentena misma se vuelve inescribible, justo en el camino que existe
    para lo que no se pudo normalizar.

    A diferencia de `beneficiario`, donde un `*` puede ser de verdad el
    enmascarado de una persona física (y limpiarlo escondería el resto de
    un nombre real -- Global Constraint 1 no admite ese riesgo), el texto
    que pasa por aquí no es nunca el campo que decide si hay una persona
    física: es texto libre de la fuente (hoy, sólo `instrumento`) y no
    tiene ese riesgo. Por eso se SUSTITUYE el carácter en vez de redactar
    el mensaje entero -- que es lo que hace `db/l1.py` como último
    recurso, cuando el texto sucio llega hasta el almacén sin haber
    pasado por aquí --: el diagnóstico sigue siendo legible, y `'#'` no es
    un carácter que ninguna CHECK de esta migración vigile."""
    return texto.replace(MASCARA, "#")


def indice_de_instrumentos(filas: list[tuple[int, str]]) -> dict[str, int]:
    """Construye `descripcion_normalizada -> id` a partir de las filas
    `(id, descripcion)` de la taxonomía `instrumentos`.

    Si dos descripciones **distintas** normalizan igual, es un bug de la
    taxonomía (dos filas que un humano leería como cosas distintas
    colisionando en la clave que este módulo usa para todo), no de un
    registro concreto -- por eso lanza `ValueError` en vez de devolver un
    índice silenciosamente incorrecto. La misma descripción repetida (la
    misma fila dos veces) no es una colisión.

    Cero filas lanza `TaxonomiaInstrumentosVacia` en vez de devolver `{}`:
    ver esa excepción para lo que un índice vacío hacía aguas abajo."""
    if not filas:
        raise TaxonomiaInstrumentosVacia(
            "la taxonomía `instrumentos` no tiene ni una fila vigente, así "
            "que el índice de instrumentos saldría vacío y NINGÚN registro "
            "emparejaría: la ventana entera se iría a cuarentena y "
            "`concesion` se quedaría sin una sola fila. No se parsea nada. "
            "Es un error de operación, no de los datos de la fuente: carga "
            "la taxonomía antes de proyectar "
            "(`python -m boe_agent.db.taxonomias`) y vuelve a intentarlo"
        )
    indice: dict[str, int] = {}
    original_por_clave: dict[str, str] = {}
    for id_, descripcion in filas:
        clave = _normalizar_instrumento(descripcion)
        vista_antes = original_por_clave.get(clave)
        if vista_antes is not None and vista_antes != descripcion:
            raise ValueError(
                f"dos descripciones de instrumento distintas normalizan "
                f"igual: {vista_antes!r} y {descripcion!r} -> {clave!r}; "
                f"es un bug de la taxonomía, no de un registro"
            )
        original_por_clave[clave] = descripcion
        indice[clave] = id_
    return indice


def _ausente(registro: dict, campo: str) -> bool:
    """Ausente de verdad: la clave no está, o vale `None`. Revisión, ronda
    3: antes de esta ronda, una cadena vacía también contaba como
    "ausente" aquí -- ya no. Ver `_CAMPOS_TEXTO_OBLIGATORIOS`."""
    return registro.get(campo) is None


def _o_none(valor: object) -> object | None:
    """`None`/cadena vacía -> `None`; cualquier otra cosa, tal cual.

    Para las columnas nullable de `concesion` -- cifras medidas sobre el
    fixture, con el denominador siempre al lado (revisión, Q-9): `nivel3`
    vacío en 7/600 (5/291 organizaciones), `descripcion_cooficial` en
    454/600 (234/291) y `codigo_invente` en 505/600 (199/291); `nivel2` y
    `url_br` vienen rellenos en 600/600 (0/291 vacíos), pero siguen siendo
    nullable en la tabla porque un solo día no demuestra que la fuente los
    rellene siempre -- ver `_CAMPOS_OBLIGATORIOS` arriba y
    `migraciones/0007_l1_concesiones.sql`. En ningún caso un valor vacío
    es motivo de cuarentena.

    Esta función **no comprueba el tipo**: cuando la llama `parsear`, el
    valor ya ha pasado por el bucle de `_CAMPOS_TEXTO_NULABLES`, que
    manda a cuarentena (`INVARIANTE_TIPO`) cualquier no-`str` que no sea
    `None` (re-revisión, N-3). Sin ese bucle delante, un `12345` o un
    `{'a': 1}` saldría de aquí tal cual y entraría sin convertir en un
    campo anotado `str | None`."""
    if valor is None or valor == "":
        return None
    return valor


def _repr_seguro(valor: object) -> str:
    """`repr(valor)`, o una descripción que no revienta si `repr` no
    puede -- hoy, sólo un `int` que excede el límite de conversión a
    texto de Python 3.12 (ver `_entero_excede_la_conversion_a_texto`,
    justo abajo: `repr(int)` sufre el mismo límite que `str(int)`).

    Existe para el mensaje de `PersonaFisicaEnL1`: esa excepción tiene que
    poder levantarse SIEMPRE -- es la restricción del propietario, y
    Global Constraint 1 no admite que se le escape ni una fila --,
    incluida la fila cuyo `id` es un entero gigante. Sin esto, un
    `ValueError` de `repr()` se comía el `PersonaFisicaEnL1` que se
    estaba construyendo, y una persona física real subía como el
    `ValueError` equivocado en vez de la excepción que Global Constraint
    1 exige: quien capturase específicamente `PersonaFisicaEnL1` nunca se
    habría enterado."""
    try:
        return repr(valor)
    except ValueError:
        return f"<{type(valor).__name__} no representable: excede el límite de dígitos>"


def _entero_excede_la_conversion_a_texto(valor: int) -> bool:
    """`True` si convertir `valor` a texto fallaría por el límite de
    seguridad que Python 3.12 impone a la conversión `int` -> `str`
    (`sys.get_int_max_str_digits()`, 4300 dígitos por defecto,
    CVE-2020-10735).

    No hay una forma de contar los dígitos de `valor` sin arriesgarse a
    la misma conversión que puede fallar -- `bit_length()` sólo da una
    aproximación en base 2 --, así que se intenta aquí, aislado, y se
    atrapa. Es la quinta vía de la familia del `NaN`/`Infinity` y el
    sustituto UTF-16: un valor que la fuente puede mandar y que hace
    SALTAR una conversión en vez de producir una cuarentena."""
    try:
        str(valor)
    except ValueError:
        return True
    return False


def _importe_o_cuarentena(valor: object, campo: str) -> Decimal | RegistroEnCuarentena:
    """Convierte un campo de importe (`importe`/`ayudaEquivalente`) a
    `Decimal`, o explica por qué no en un `RegistroEnCuarentena` -- nunca
    lanza.

    Tres motivos, comprobados en este orden porque el segundo puede
    saltar **antes** de que exista ningún valor que examinar -- por eso
    viven los tres en una sola función y no en un `_a_decimal` seguido de
    una comprobación de rango aparte, como hasta esta ronda:

    1. `valor` no es numérico en absoluto, o es `bool` (subclase de `int`
       en Python) -> `INVARIANTE_TIPO`.
    2. `valor` es un `int`/`float` de verdad, pero `Decimal(str(valor))`
       ni siquiera se puede construir: hoy, sólo un `int` de más dígitos
       de los que Python 3.12 admite convertir a texto -- `str(valor)`
       lanza `ValueError` antes de que exista ningún `Decimal` que
       examinar (medido por la revisión del almacén, quinta vía de la
       misma familia que el `NaN`/`Infinity` y el sustituto UTF-16) ->
       también `INVARIANTE_VALOR_FUERA_DE_RANGO`: el tipo es correcto
       (`int`), es el VALOR el que no se puede procesar.
    3. `valor` produce un `Decimal` válido, pero es negativo o no finito
       (`_fuera_de_rango`) -> `INVARIANTE_VALOR_FUERA_DE_RANGO`.

    Nunca `Decimal(valor)` directamente sobre un `float`, que hashearía
    el binario en vez del número que la fuente publicó
    (`Decimal(0.1) != Decimal("0.1")`)."""
    if isinstance(valor, bool) or not isinstance(valor, (int, float)):
        return RegistroEnCuarentena(INVARIANTE_TIPO, campo, None)
    try:
        decimal = Decimal(str(valor))
    except ValueError:
        return RegistroEnCuarentena(INVARIANTE_VALOR_FUERA_DE_RANGO, campo, None)
    if _fuera_de_rango(decimal):
        return RegistroEnCuarentena(INVARIANTE_VALOR_FUERA_DE_RANGO, campo, None)
    return decimal


def _fuera_de_rango(decimal: Decimal) -> bool:
    """`True` si `decimal` es negativo o no finito (`NaN`/`Infinity`/
    `-Infinity`) -- exactamente lo que
    `CONSTRAINT concesion_importes_no_negativos` rechaza en la migración,
    aunque el tipo (`Decimal`) sea correcto. Revisión, S-1/S-2: `NaN` e
    `Infinity` llegan de punta a punta (`json.loads` de la librería
    estándar los acepta desnudos, y `l0_paginas.contenido` es `text`, no
    `jsonb`), así que nada los rechaza antes de aquí. `is_finite()` se
    comprueba **antes** que `< 0`, con `or` de cortocircuito: sobre `NaN`,
    `Decimal('NaN') < 0` lanza `decimal.InvalidOperation` si llega a
    evaluarse, y con el cortocircuito no llega."""
    return not decimal.is_finite() or decimal < 0


def _valor_hasheable(valor: object) -> object:
    """`Decimal` y `date` a `str()` antes de serializar -- ver "Hashes" en
    el brief. El resto de tipos (str, int, bool, None) ya son JSON-nativos
    y pasan tal cual."""
    if isinstance(valor, (Decimal, date)):
        return str(valor)
    return valor


def _tiene_sustituto_solitario(valor: str) -> bool:
    """`True` si `valor` contiene al menos un sustituto UTF-16 (un code
    point del rango `U+D800`-`U+DFFF`) sin pareja.

    Python lo admite dentro de un `str` sin quejarse -- `json.loads` de la
    librería estándar tampoco lo rechaza, así que llega de punta a punta
    desde la fuente si BDNS lo manda como un escape `\\uXXXX` huérfano en
    su JSON --, pero no es un carácter Unicode válido: `str.encode('utf-8')`
    lo rechaza con `UnicodeEncodeError` en cuanto se intenta. Es justo lo
    que hace `canonico.hash_canonico` al calcular el hash canónico --
    `canonico.serializar_canonico` (`json.dumps`) no lo nota, así que el
    fallo no aparece hasta ahí."""
    return any(0xD800 <= ord(caracter) <= 0xDFFF for caracter in valor)


def _primer_campo_no_serializable(datos: dict) -> str | None:
    """El nombre del primer campo de `datos` cuyo valor rompería
    `canonico.serializar_canonico`/`hash_canonico`, en el orden de
    iteración del dict, o `None` si ninguno lo hace.

    Dos motivos, los dos hechos de las funciones que ese módulo llama por
    debajo (`json.dumps`, `str.encode`) -- no del esquema de Postgres, que
    es lo que sigue quedando del lado del almacén (`db/l1.py`, un NUL en
    cualquier columna `text` y un entero que desborda su columna
    `bigint`):

    - Un `str` con un sustituto UTF-16 solitario
      (`_tiene_sustituto_solitario`): `json.dumps` no lo rechaza,
      `str.encode('utf-8')` sí.
    - Un `int` de más dígitos de los que Python 3.12 admite convertir a
      texto (`_entero_excede_la_conversion_a_texto`): tanto `json.dumps`
      -- que serializa cada `int` convirtiéndolo a texto -- como
      `Decimal(str(valor))` (`_importe_o_cuarentena`, más arriba) lo
      rechazan con el mismo `ValueError`. Este caso cubre los campos que
      `_importe_o_cuarentena` nunca toca (`id`, `idConvocatoria`,
      `idPersona`): un entero de más de
      `sys.get_int_max_str_digits()` dígitos ahí pasa el
      `isinstance(valor, int)` de `_CAMPOS_ENTEROS_OBLIGATORIOS` sin
      más -- un `int` de Python no tiene límite de tamaño como TIPO -- y
      sólo revienta aquí, al construir `content_hash`."""
    for campo, valor in datos.items():
        if isinstance(valor, str) and _tiene_sustituto_solitario(valor):
            return campo
        if (
            isinstance(valor, int)
            and not isinstance(valor, bool)
            and _entero_excede_la_conversion_a_texto(valor)
        ):
            return campo
    return None


def parsear(registro: dict, *, instrumentos: dict[str, int]) -> Concesion | RegistroEnCuarentena:
    """Convierte un registro crudo de `concesiones/busqueda` (tal y como
    lo guardó L0) en una `Concesion`, o explica por qué no se pudo en un
    `RegistroEnCuarentena`.

    No lanza nada salvo `PersonaFisicaEnL1`: cualquier otro problema con
    el registro es un valor de retorno, no una excepción, porque parsear
    una ventana de miles de registros no puede detenerse porque uno esté
    mal formado.

    `instrumentos` es el índice que devuelve `indice_de_instrumentos`
    sobre la taxonomía cargada; esta función no sabe descargarla ni la
    recibe como argumento por su cuenta -- otra forma de la misma regla de
    pureza.

    **El criterio de clasificación de cuarentena (revisión, ronda 3),
    aplicado literalmente en todo lo que sigue:**

    - `INVARIANTE_CAMPO_AUSENTE` -- el campo **no está** o vale `None`.
      Ausencia, nada más.
    - `INVARIANTE_VALOR_FUERA_DE_RANGO` -- el campo **está**, tiene el
      tipo correcto, y su valor es uno que la tabla rechaza, o que rompe
      la serialización/el hash canónico antes de llegar a la tabla: una
      cadena obligatoria **vacía** (o en blanco tras `strip()`), un
      importe **negativo** o **no finito** (`NaN`/`Infinity`/`-Infinity`
      son `Decimal` válidos: el tipo no es el problema), un `beneficiario`
      con el carácter de máscara de BDNS en una posición que **no** es la
      inicial (la inicial es persona física y lanza, más abajo; en
      cualquier otra posición la tabla la rechaza igual), un entero que
      excede el límite de conversión `int` -> `str` de Python 3.12
      (`importe`/`ayudaEquivalente`, o cualquier otro entero de primer
      nivel del crudo -- `id`, `idConvocatoria`, `idPersona`), o un campo
      con un sustituto UTF-16 solitario. Estos dos últimos, **medidos
      hasta el nivel que se ha comprobado**: `_primer_campo_no_serializable`
      nombra el campo exacto cuando el valor problemático está en el
      **primer nivel** de `registro`; si está anidado dentro de una lista
      o un diccionario (algo que el fixture real nunca trae, pero que
      nada en el tipo de `registro` prohíbe), el fondo de red que corre
      justo antes de hashear lo sigue atrapando -- no se escapa como
      excepción -- pero con `detalle="registro"`, sin poder nombrar el
      campo anidado (ver el bloque de comentarios junto a las dos
      llamadas de hash, más abajo, y el report de la ronda que lo
      encontró).
    - `INVARIANTE_TIPO` -- el valor no es del tipo que toca y no se puede
      convertir (un `tieneProyecto` que llega como la cadena `"false"`,
      un importe que llega como `"hola"`, un `id`/`idConvocatoria`/
      `idPersona` que no es `int`, o -- ronda 4, re-revisión N-3 -- un
      campo de texto que llega como `int`, `float`, `list` o `dict`).

    El orden en que se comprueban las cosas es el orden en que aparecen
    abajo, y el primer problema que se encuentra es el que se devuelve: un
    registro con dos defectos vuelve con el motivo del primero, no con los
    dos."""
    beneficiario = registro.get("beneficiario")
    if beneficiario is None:
        return RegistroEnCuarentena(INVARIANTE_CAMPO_AUSENTE, "beneficiario", None)
    if not isinstance(beneficiario, str):
        return RegistroEnCuarentena(INVARIANTE_TIPO, "beneficiario", None)
    if not beneficiario.strip():
        # Está, y es `str` -- el tipo es correcto. Es el VALOR (vacío, o
        # sólo espacios: sin él no se puede decidir si es persona física
        # -- ver `es_mascara_inicial` en `boe_agent.mascara` -- ni extraer
        # nada) el que la tabla rechaza (`concesion_beneficiario_no_vacio`).
        return RegistroEnCuarentena(INVARIANTE_VALOR_FUERA_DE_RANGO, "beneficiario", None)

    if es_mascara_inicial(beneficiario):
        # `parsear` no recibe una "ventana" explícita -- no está en su
        # superficie -- así que el mensaje usa `fechaConcesion` del propio
        # registro como la referencia de ventana más cercana disponible,
        # junto con el `id`. `_repr_seguro`, no `!r` a pelo: un `id`
        # entero gigante no puede impedir que esta excepción se levante
        # (ver su docstring).
        raise PersonaFisicaEnL1(
            f"registro {_repr_seguro(registro.get('id'))} (fechaConcesion="
            f"{_repr_seguro(registro.get('fechaConcesion'))}) es una persona "
            f"física enmascarada; no se pone en cuarentena porque el filtro "
            f"de alcance debía haberlo descartado antes de L0: esto es un "
            f"bug nuestro, no una anomalía de la fuente"
        )

    if contiene_mascara(beneficiario):
        # Ronda de revisión posterior a la limpieza de integración
        # (Critical C-1 de la revisión del almacén, en paralelo).
        # `es_mascara_inicial`, justo arriba, sólo mira el PREFIJO, pero
        # `concesion_beneficiario_no_enmascarado` rechaza un asterisco en
        # CUALQUIER posición (`CHECK (beneficiario_raw NOT LIKE '%*%')`,
        # ampliado en la revisión I4 de la migración) -- exactamente lo que
        # `contiene_mascara` comprueba. Si llegamos hasta aquí, ya se
        # comprobó arriba que NO empieza por la máscara -- si empezara, ya
        # habría lanzado `PersonaFisicaEnL1` y no habríamos llegado -- así
        # que un asterisco en cualquier otra posición no es el patrón de
        # enmascarado de BDNS (que siempre gana, y siempre va al
        # principio): es un valor que la tabla rechaza igual, y por eso es
        # `valor_fuera_de_rango`, no una persona física.
        #
        # Antes de este arreglo, un beneficiario así producía una
        # `Concesion` válida que la base rechazaba, y el almacén tenía que
        # interceptarla con un espejo del predicado del esquema -- la
        # primera línea de defensa haciendo el trabajo de la última.
        # Decidirlo aquí deja la clasificación en un solo sitio.
        return RegistroEnCuarentena(INVARIANTE_VALOR_FUERA_DE_RANGO, "beneficiario", None)

    for campo in _CAMPOS_OBLIGATORIOS:
        if _ausente(registro, campo):
            return RegistroEnCuarentena(INVARIANTE_CAMPO_AUSENTE, campo, None)

    for campo in _CAMPOS_ENTEROS_OBLIGATORIOS:
        valor = registro[campo]
        if isinstance(valor, bool) or not isinstance(valor, int):
            return RegistroEnCuarentena(INVARIANTE_TIPO, campo, None)

    for campo in _CAMPOS_TEXTO_OBLIGATORIOS:
        valor = registro[campo]
        if not isinstance(valor, str):
            # Re-revisión, N-3: primero el tipo, después el valor. Un
            # `int`/`list`/`dict` aquí no es una cadena vacía ni una
            # ausencia -- es la columna `text` recibiendo algo que no es
            # texto, y `str()`-earlo lo haría indistinguible de un texto
            # que la fuente sí hubiera publicado.
            return RegistroEnCuarentena(INVARIANTE_TIPO, campo, None)
        if not valor.strip():
            # Unidad 4, limpieza de integración: "vacío" cuenta tras
            # `strip()`, no sólo literalmente `""` -- decisión del
            # coordinador, uniforme en todo campo de texto obligatorio
            # (ver también `beneficiario` e `instrumento`, más abajo). Un
            # valor de puros espacios sigue siendo texto (el tipo es
            # correcto) y sigue violando el mismo `CHECK ... <> ''` que
            # una cadena vacía viola -- Postgres no tiene una tercera
            # categoría para "sólo espacios". El `strip()` es sólo para
            # esta decisión: lo que se guarda más abajo es `registro[campo]`
            # verbatim, no `valor.strip()`.
            return RegistroEnCuarentena(INVARIANTE_VALOR_FUERA_DE_RANGO, campo, None)

    for campo in _CAMPOS_TEXTO_NULABLES:
        valor = registro.get(campo)
        # `None` (o la clave ausente) es legítimo: la columna es nullable y
        # `_o_none` lo deja en `None` más abajo. Cualquier otro no-`str`,
        # no.
        if valor is not None and not isinstance(valor, str):
            return RegistroEnCuarentena(INVARIANTE_TIPO, campo, None)

    importe = _importe_o_cuarentena(registro["importe"], "importe")
    if isinstance(importe, RegistroEnCuarentena):
        return importe

    ayuda_equivalente = _importe_o_cuarentena(registro["ayudaEquivalente"], "ayudaEquivalente")
    if isinstance(ayuda_equivalente, RegistroEnCuarentena):
        return ayuda_equivalente

    tiene_proyecto = registro["tieneProyecto"]
    if not isinstance(tiene_proyecto, bool):
        # No `bool(valor)`: `bool("false")` es `True`.
        return RegistroEnCuarentena(INVARIANTE_TIPO, "tieneProyecto", None)

    try:
        fecha_concesion = date.fromisoformat(registro["fechaConcesion"])
    except (TypeError, ValueError):
        return RegistroEnCuarentena(INVARIANTE_FECHA, "fechaConcesion", None)

    try:
        fecha_alta = date.fromisoformat(registro["fechaAlta"])
    except (TypeError, ValueError):
        return RegistroEnCuarentena(INVARIANTE_FECHA, "fechaAlta", None)

    instrumento_valor = registro["instrumento"]
    if not isinstance(instrumento_valor, str):
        # Ronda 5, decisión del coordinador. Hasta aquí esto daba
        # `INVARIANTE_INSTRUMENTO`, y era defendible -- `str()` convertía
        # antes de guardar, así que nada corrupto llegaba a la columna, y
        # el registro iba a cuarentena igual. Lo que no era es **honesto**:
        # `instrumento_desconocido` afirma "lo busqué en la taxonomía y no
        # está", y manda a quien revise la cuarentena a mirar la taxonomía.
        # Si lo que llegó es un entero, la taxonomía no tiene ningún
        # problema y ese rato se pierde en el sitio equivocado.
        # `tipo_invalido` dice lo que pasó.
        return RegistroEnCuarentena(INVARIANTE_TIPO, "instrumento", None)
    if not instrumento_valor.strip():
        # Está, es `str` (el tipo es correcto): `instrumento_raw` tiene su
        # propio `CHECK ... <> ''` en la migración (la extensión "revisión,
        # I1"). Vacío -- tras `strip()`, no sólo literalmente `""` -- no es
        # lo mismo que "no coincide con la taxonomía" -- eso es
        # INVARIANTE_INSTRUMENTO, más abajo, y es un fallo distinto.
        #
        # Unidad 4, limpieza de integración: antes de este arreglo sólo se
        # comprobaba `instrumento_valor == ""`, así que `"   "` pasaba de
        # largo, `_normalizar_instrumento` lo colapsaba a la cadena vacía,
        # no emparejaba con ninguna clave de la taxonomía, y el registro
        # salía como INVARIANTE_INSTRUMENTO -- una etiqueta que afirma "lo
        # busqué en la taxonomía y no está" sobre un campo que en realidad
        # sólo traía espacios. Decisión del coordinador: un valor en
        # blanco tras `strip()` cuenta como vacío en todo campo de texto
        # obligatorio, `instrumento` incluido -- la misma regla que ya
        # regía para `beneficiario`.
        return RegistroEnCuarentena(INVARIANTE_VALOR_FUERA_DE_RANGO, "instrumento", None)
    # Ya es `str`: se guarda verbatim, sin `str()` y sin normalizar (Q-10).
    instrumento_raw = instrumento_valor
    instrumento_id = instrumentos.get(_normalizar_instrumento(instrumento_raw))
    if instrumento_id is None:
        # `_saneado_para_detalle`, no `instrumento_raw` tal cual: el texto
        # crudo puede llevar el carácter de máscara, y `detalle` tiene su
        # propia CHECK de no-enmascarado (ver el docstring de esa
        # función).
        return RegistroEnCuarentena(
            INVARIANTE_INSTRUMENTO,
            f"instrumento={_saneado_para_detalle(instrumento_raw)!r}",
            None,
        )

    nif_beneficiario = _extraer_nif(beneficiario)

    # idPersona ya se comprobó ausente/entero en los dos bucles de arriba.
    id_persona = registro["idPersona"]

    ayuda_supera_importe = ayuda_equivalente > importe

    valores = {
        "id": registro["id"],
        "cod_concesion": registro["codConcesion"],
        "fecha_concesion": fecha_concesion,
        "fecha_alta": fecha_alta,
        "nif_beneficiario": nif_beneficiario,
        "beneficiario_raw": beneficiario,
        "id_persona": id_persona,
        "importe": importe,
        "ayuda_equivalente": ayuda_equivalente,
        "ayuda_supera_importe": ayuda_supera_importe,
        "instrumento": instrumento_id,
        "instrumento_raw": instrumento_raw,
        "id_convocatoria": registro["idConvocatoria"],
        "numero_convocatoria": registro["numeroConvocatoria"],
        "convocatoria": registro["convocatoria"],
        "descripcion_cooficial": _o_none(registro.get("descripcionCooficial")),
        "nivel1": registro["nivel1"],
        "nivel2": _o_none(registro.get("nivel2")),
        "nivel3": _o_none(registro.get("nivel3")),
        "codigo_invente": _o_none(registro.get("codigoInvente")),
        "url_br": _o_none(registro.get("urlBR")),
        "tiene_proyecto": tiene_proyecto,
    }

    # Última comprobación antes de hashear, y a propósito la última: un
    # sustituto UTF-16 solitario o un entero gigante en cualquier campo de
    # PRIMER NIVEL del CRUDO -- incluido uno que este parser nunca
    # examina, como `finalidad`, o uno que examina pero nunca convierte a
    # texto, como `idPersona` -- hace que
    # `canonico.hash_canonico`/`serializar_canonico` revienten al calcular
    # `content_hash`, porque hashean `registro` entero (ver
    # `_primer_campo_no_serializable`). Es el ESPEJO -- rápido y con buen
    # diagnóstico (nombra el campo) -- para los dos casos que hoy se sabe
    # enumerar. No hace falta repetir la comprobación sobre `valores`:
    # todo campo de texto o entero que lleva ahí es, o bien una copia
    # verbatim de un campo del crudo ya comprobado aquí
    # (`beneficiario_raw`, `numero_convocatoria`, `id_persona`...), o bien
    # una extracción de patrón estricto que no puede producir ninguno de
    # los dos problemas (`nif_beneficiario`, que sólo sale de
    # `_extraer_nif`, hoy `boe_agent.nif.extraer_nif`) -- ningún camino de
    # este módulo sintetiza texto ni enteros nuevos de primer nivel;
    # `importe`/`ayuda_equivalente` ya son `Decimal` a estas alturas, y
    # `str(Decimal)` no sufre el mismo límite que `str(int)` (comprobado).
    #
    # Misma familia que el `NaN`/`Infinity` de la ronda 2:
    # `INVARIANTE_VALOR_FUERA_DE_RANGO`, porque el tipo (`str`/`int`) es
    # correcto y es el VALOR el que no se puede serializar.
    campo_roto = _primer_campo_no_serializable(registro)
    if campo_roto is not None:
        return RegistroEnCuarentena(INVARIANTE_VALOR_FUERA_DE_RANGO, campo_roto, None)

    # El FONDO DE RED, debajo del espejo -- segunda ronda de revisión.
    # `_primer_campo_no_serializable` sólo mira el primer nivel de
    # `registro`: no recorre listas ni diccionarios anidados. Un campo del
    # crudo que sea una lista con un entero gigante dentro, o un
    # diccionario con un sustituto solitario anidado, pasa el espejo sin
    # que nada lo note -- reproducido y confirmado en rojo (ver el report
    # de esta ronda). Enumerar los niveles de anidamiento posibles es
    # exactamente el ejercicio que esta unidad ya ha demostrado, varias
    # veces, que no se puede agotar (`contype='c'`, los cinco tipos de
    # restricción, "21 de 22" en vez de 20...), así que no se cierra
    # añadiendo recursión al espejo: se añade la segunda capa que el
    # espejo del almacén (`db/l1.py`) ya usa para el mismo problema --
    # un `except` acotado a la CLASE de excepción, no a una lista de
    # campos, alrededor de la operación real que puede fallar.
    #
    # Acotado a `(ValueError, UnicodeEncodeError)` y a estas dos líneas
    # -- no un `except Exception` envolviendo `parsear` entero, que
    # convertiría un futuro bug de programación (un `AttributeError` por
    # una errata, un `KeyError` de una clave que debía haberse comprobado
    # antes) en una cuarentena silenciosa e indistinguible de un problema
    # real de los datos. `campo="registro"`: a diferencia del espejo, esta
    # capa no sabe qué campo anidado falló -- sería mentir nombrar uno --,
    # así que dice honestamente que el problema está en el crudo, sin
    # fingir una precisión que no tiene.
    try:
        content_hash = canonico.hash_canonico(canonico.serializar_canonico([registro]))
        valores_hasheables = {clave: _valor_hasheable(valor) for clave, valor in valores.items()}
        fila_hash = canonico.hash_canonico(canonico.serializar_canonico([valores_hasheables]))
    except (ValueError, UnicodeEncodeError):
        return RegistroEnCuarentena(INVARIANTE_VALOR_FUERA_DE_RANGO, "registro", None)

    return Concesion(**valores, content_hash=content_hash, fila_hash=fila_hash)
