"""Parser puro de concesiones BDNS: de registro crudo (L0) a fila de L1.

No importa `httpx` ni `psycopg`, no recibe un `Cliente` y `parsear` no hace
ninguna llamada de red. Es una propiedad estructural comprobada, no una promesa
(Global Constraint 3):
`tests/parseo/test_concesiones.py::TestPurezaEstructural` importa el módulo en
un intérprete limpio y mira `sys.modules`. La sostienen las tres definiciones
compartidas de `boe_agent.dominio` --`canonico` para los hashes, `mascara` para
la máscara, `nif` para la extracción--, todas sin dependencias fuera de la
librería estándar; cuando vivían en `db/paginas_redactadas.py` y
`fuentes/bdns.py` arrastraban `psycopg` y `httpx` hasta aquí.

`parsear` recibe el diccionario tal y como lo guardó L0 y devuelve un objeto de
dominio (`Concesion`) o un motivo de cuarentena (`RegistroEnCuarentena`), nunca
los dos ni ninguno.

## Tres hechos medidos que este módulo resuelve

(Sobre `tests/fixtures/concesiones_2026-09-03.json`, 600 registros, y
`ingestion/02-api-bdns.md`.)

1. **`finalidad` no viene en el registro**, ni siquiera como `null`: la clave no
   existe. `01-model.md` la pide con cobertura del 100%, pero un invariante
   sobre una columna que ningún camino de código puede rellenar se cumple
   vacuamente o falla siempre, y en los dos casos deja de informar. Por eso esa
   columna **no se crea**; se guarda `id_convocatoria`, y la unidad que ingiera
   `convocatorias/busqueda` traerá `finalidad`.

2. **`instrumento` es texto libre, no un id, y el emparejamiento exacto falla en
   silencio sobre el 99,5% de los registros de organización.** BDNS trae
   `"SUBVENCIÓN y ENTREGA DINERARIA SIN CONTRAPRESTACIÓN "` ('y' minúscula,
   espacio final) y la taxonomía la misma frase con 'Y'. Un `==` empareja sólo
   las `GARANTÍA` --que coinciden letra por letra-- y dejaría sin id casi todo
   lo demás. Por eso se normaliza (`casefold` + colapsar espacios + `strip`)
   antes de comparar, y un `instrumento` que aun así no empareje es
   **cuarentena**, no un `NULL`: decide si `ayuda_equivalente` diverge de
   `importe` (`storage/02-importes.md`), así que es portante para el dinero.
   `tests.TestLaTrampaDelEmparejamiento` fija los 291/289/2 medidos.

3. **El NIF no es un campo: es el prefijo de `beneficiario`.** No hay `nifCif`
   en la respuesta. Se extrae el primer token si empareja alguna de las tres
   formas de NIF español; si no, el registro se admite igual con
   `nif_beneficiario = None` (el cubo de "no identificado" de
   `05-scope-rules.md`). Se guarda además `id_persona` --la clave de la propia
   fuente, distinta de nuestra extracción-- para poder contrastarlas.

## El diseño portante: dos hashes, no uno

Una fila de L1 es función de dos cosas: el registro crudo y el parser. Si la
detección de "¿ha cambiado esta fila?" mirase sólo el hash del crudo
(`content_hash`), un arreglo de este módulo --que no cambia el registro fuente--
no produciría ninguna escritura, y la fila mal parseada se quedaría en disco.
Por eso cada `Concesion` lleva también `fila_hash`, el hash de sus propios
valores normalizados, y la comparación de "sin cambios" exige que **los dos**
coincidan. Ver `storage/05-versionado.md`.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import NamedTuple

from boe_agent.dominio import canonico
from boe_agent.dominio.errores import ErrorIngesta
from boe_agent.dominio.mascara import MASCARA, contiene_mascara, es_mascara_inicial
from boe_agent.dominio.nif import extraer_nif as _extraer_nif

#: Versión de este parser: qué lógica produjo por primera vez los valores
#: de una fila. No cambia cuando un parser nuevo produce los mismos
#: valores -- ver "The load-bearing design decision" en el brief.
PARSER_VERSION = "concesiones_l1/1"

INVARIANTE_INSTRUMENTO = "instrumento_desconocido"
INVARIANTE_CAMPO_AUSENTE = "campo_obligatorio_ausente"
INVARIANTE_TIPO = "tipo_invalido"
INVARIANTE_FECHA = "fecha_invalida"
#: El quinto invariante (`migraciones/0007_l1_concesiones.sql`,
#: `cuarentena_invariante_valido`), para los rechazos que no son ni una ausencia
#: ni un tipo incorrecto: el campo **está**, tiene el **tipo correcto**, y su
#: **valor** es uno que una CHECK de `concesion` rechaza (cadena obligatoria
#: vacía, importe negativo, importe no finito -- `NaN`/`Infinity` son `Decimal`
#: válidos, así que el tipo no es el problema). Antes de existir, esos casos
#: salían como `INVARIANTE_TIPO` o `INVARIANTE_CAMPO_AUSENTE`: las dos,
#: mentiras. Criterio completo en el docstring de `parsear`.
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

#: Campos NOT NULL de `concesion` (`migraciones/0007_l1_concesiones.sql`, que
#: es la fuente de verdad de nulabilidad), con el nombre que traen en el crudo,
#: no el snake_case de la columna. Sólo comprueba **ausencia**: la clave no
#: está, o vale `None`. Una cadena vacía NO cuenta como ausente aquí (ver
#: `_CAMPOS_TEXTO_OBLIGATORIOS`): el campo está, el tipo es correcto, y es el
#: VALOR el que rechaza una CHECK. `beneficiario` se comprueba aparte y antes
#: de nada, porque de él depende la detección de persona física.
#:
#: `nivel2`, `url_br`, `descripcion_cooficial`, `nivel3` y `codigo_invente` son
#: nullable y NO están aquí: un registro sin ellos se admite con `None`. Vacíos
#: sobre el fixture, con denominador al lado (sobre 600 del día / sobre las 291
#: organizaciones, que es la población que llega a este parser):
#:   - `descripcion_cooficial` 454/600 (234/291), `codigo_invente` 505/600
#:     (199/291), `nivel3` 7/600 (5/291).
#:   - `nivel2` y `url_br` vienen **rellenos en 600/600** (0/291 vacíos). Un
#:     comentario de `0007` afirmaba que la fuente los deja vacíos "a menudo",
#:     y es falso contra este fixture. Siguen siendo nullable porque un solo
#:     día no demuestra que la fuente los rellene siempre, y declararlos NOT
#:     NULL mandaría a cuarentena un registro legítimo el día en que falten.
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
#: (`instrumento` comparte la regla pero se comprueba aparte, junto al
#: emparejamiento con la taxonomía). Dos comprobaciones en este orden, porque
#: son dos fallos distintos: no ser `str` es `INVARIANTE_TIPO`; ser un `str` en
#: blanco tras `strip()` es `INVARIANTE_VALOR_FUERA_DE_RANGO`. Las obligatorias
#: que NO son texto (fechas, decimales, el booleano) no están aquí porque una
#: cadena vacía en ellas cae sola en su propio chequeo de tipo: no hay una
#: `CHECK ... <> ''` de la que esta lista sea la contraparte.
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
#: Hubo un tiempo sin ningún `isinstance(..., str)` en todo el módulo salvo el
#: de `beneficiario`, y estos cinco campos más los cuatro obligatorios admitían
#: cualquier cosa sin convertirla -- la otra mitad del bug que se cerró para
#: `_CAMPOS_ENTEROS_OBLIGATORIOS`. Medido en **una sola fila admitida como
#: `Concesion` válida**: `cod_concesion=12345`, `convocatoria=['una','lista']`,
#: `nivel1=7`, `nivel2={'a':1}`, `url_br=3.14`. Lo fija
#: `TestCamposDeTextoConTipoInvalidoRonda4`.
#:
#: **No se convierte con `str()` por amabilidad**: un `str(['una','lista'])`
#: guardaría `"['una', 'lista']"` en una columna `text`, una representación que
#: nadie eligió e indistinguible aguas abajo de un texto que la fuente hubiera
#: publicado. La fuente mandó otra cosa, y hacerlo visible es para lo que
#: existe la cuarentena.
#:
#: Las once columnas de texto que vienen de la fuente tienen hoy chequeo de
#: tipo: estas cinco, las cuatro obligatorias, y `beneficiario` e `instrumento`
#: con el suyo propio donde tiene que correr.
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

    La restricción vinculante del proyecto es estructural **para BDNS**:
    ninguna persona física de esta fuente se persiste en ninguna capa, y el
    filtro corre en el borde de ingesta, antes de `l0_paginas`. Si uno de
    estos registros llega hasta aquí, el filtro de arriba falló -- es un bug
    nuestro, no una anomalía de la fuente -- y por eso se lanza en crudo.
    **Nunca se pone en cuarentena**: una fila de cuarentena es persistencia
    (aunque sea provisional), y persistir a esa persona es exactamente lo que
    la restricción prohíbe.

    El BOE es el caso contrario --se quedan todos los adjudicatarios,
    `05-scope-rules.md`-- y no llega por aquí: este parser es de concesiones
    de BDNS. Que exista esa otra regla no ensancha ni un milímetro ésta: un
    `beneficiario` enmascarado de BDNS sigue siendo un aborto en crudo.
    """


class TaxonomiaInstrumentosVacia(ErrorIngesta):
    """Se pidió construir el índice de instrumentos a partir de cero
    filas. No se parsea nada.

    **Es un error de operación, no una anomalía de la fuente**: la
    taxonomía `instrumentos` no se ha cargado (o todas sus filas están
    cerradas), y lo que falta es correr `python -m boe_agent.comandos.taxonomias`
    antes de proyectar. Por eso el mensaje dice el arreglo y no sólo el
    síntoma, y por eso `proyeccion` la deja subir en crudo en vez de
    anotarla como el fallo de una ventana concreta: si la taxonomía está
    vacía para el día 1 de un backfill, lo está para los 365, y anotar 365
    fallos idénticos entierra la causa en vez de nombrarla.

    **Por qué existe, medido** (candidato C-42 del mapa de costuras): sin esta
    guarda, un índice vacío no lanzaba nada. `.get()` sobre `{}` devuelve
    `None` para todo instrumento, así que **todo** registro salía
    `INVARIANTE_INSTRUMENTO`, el lote llegaba vacío a
    `concesiones_versionadas.guardar_concesiones`, y sobre una tabla virgen no
    salta `LoteVacio` (no hay nada vigente que proteger) ni `VentanaMenguada`
    (no hay lápidas). Cuatro guardas individualmente correctas componiendo un
    silencio: un backfill de 365 días terminando con `concesion` vacía, ~1,2 M
    filas de cuarentena y salida 0.

    Vive en el constructor del índice y no en quien lee la base porque el
    constructor es el único sitio por el que hay que pasar: cualquier conductor
    futuro, lea de donde lea, construye su índice aquí. El caso "la tabla ni
    existe" no necesita guarda: ese `SELECT` revienta solo.
    """


class RegistroEnCuarentena(NamedTuple):
    """Un registro que no se pudo normalizar, con el motivo.

    Es un valor, no una excepción: proyectar una ventana de miles de registros
    no puede pararse porque uno esté mal formado. `invariante` es uno de los
    cinco de `INVARIANTES`, `detalle` nombra el campo responsable, y `parcial`
    queda reservado para una futura vista de revisión de cuarentena -- hoy
    siempre `None`."""

    invariante: str
    detalle: str
    parcial: dict | None


class Concesion(NamedTuple):
    """Una fila normalizada de la tabla `concesion` (L1).

    El conjunto y la nulabilidad siguen literalmente `CREATE TABLE concesion`
    de `migraciones/0007_l1_concesiones.sql`, que es la fuente de verdad -- no
    `storage/01-model.md`, parcialmente desfasado (le faltan
    `numero_convocatoria`, `convocatoria`, `descripcion_cooficial`,
    `codigo_invente`, `instrumento_raw` y `ayuda_supera_importe`, todas
    columnas reales). `TestColumnasDeDominioCoincidenConLaMigracion` lee la
    migración y ata los dos conjuntos: si uno cambia sin el otro, se pone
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

    A diferencia de `beneficiario`, donde un `*` puede ser el enmascarado
    real de una persona física y limpiarlo escondería el resto de un nombre
    (Global Constraint 1 no admite ese riesgo), el texto que pasa por aquí
    nunca decide si hay persona física: es texto libre de la fuente, hoy
    sólo `instrumento`. Por eso se SUSTITUYE el carácter en vez de redactar
    el mensaje entero --que es lo que hace `db/concesiones_versionadas.py`
    como último recurso, cuando el texto sucio llega al almacén sin pasar
    por aquí--: el diagnóstico sigue siendo legible, y `'#'` no lo vigila
    ninguna CHECK."""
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
            "(`python -m boe_agent.comandos.taxonomias`) y vuelve a intentarlo"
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
    """Ausente de verdad: la clave no está, o vale `None`. Una cadena vacía ya
    no cuenta como ausente -- ver `_CAMPOS_TEXTO_OBLIGATORIOS`."""
    return registro.get(campo) is None


def _o_none(valor: object) -> object | None:
    """`None`/cadena vacía -> `None`; cualquier otra cosa, tal cual.

    Para las columnas nullable de `concesion` -- cifras y denominadores en
    `_CAMPOS_OBLIGATORIOS`. En ningún caso un valor vacío es motivo de
    cuarentena.

    **No comprueba el tipo**: cuando la llama `parsear`, el valor ya pasó por
    `_revisar_textos_nulables`, que cuarentena cualquier no-`str` que
    no sea `None`. Sin ese peldaño delante, un `12345` o un `{'a': 1}` saldría de
    aquí tal cual y entraría sin convertir en un campo anotado `str | None`."""
    if valor is None or valor == "":
        return None
    return valor


def _repr_seguro(valor: object) -> str:
    """`repr(valor)`, o una descripción que no revienta si `repr` no
    puede -- hoy, sólo un `int` que excede el límite de conversión a
    texto de Python 3.12 (ver `_entero_excede_la_conversion_a_texto`,
    justo abajo: `repr(int)` sufre el mismo límite que `str(int)`).

    Existe para el mensaje de `PersonaFisicaEnL1`, que tiene que poder
    levantarse SIEMPRE (Global Constraint 1 no admite que se le escape ni una
    fila), incluida la fila cuyo `id` es un entero gigante. Sin esto, un
    `ValueError` de `repr()` se comía el `PersonaFisicaEnL1` en construcción y
    una persona física real subía como el `ValueError` equivocado: quien
    capturase específicamente `PersonaFisicaEnL1` nunca se enteraba."""
    try:
        return repr(valor)
    except ValueError:
        return f"<{type(valor).__name__} no representable: excede el límite de dígitos>"


def _entero_excede_la_conversion_a_texto(valor: int) -> bool:
    """`True` si convertir `valor` a texto fallaría por el límite de
    seguridad que Python 3.12 impone a la conversión `int` -> `str`
    (`sys.get_int_max_str_digits()`, 4300 dígitos por defecto,
    CVE-2020-10735).

    No hay forma de contar los dígitos sin arriesgarse a la misma conversión
    que puede fallar --`bit_length()` sólo aproxima en base 2--, así que se
    intenta aquí, aislado, y se atrapa. Misma familia que el `NaN`/`Infinity` y
    el sustituto UTF-16: un valor que la fuente puede mandar y que hace SALTAR
    una conversión en vez de producir una cuarentena."""
    try:
        str(valor)
    except ValueError:
        return True
    return False


def _importe_o_cuarentena(valor: object, campo: str) -> Decimal | RegistroEnCuarentena:
    """Convierte un campo de importe (`importe`/`ayudaEquivalente`) a
    `Decimal`, o explica por qué no en un `RegistroEnCuarentena` -- nunca
    lanza.

    Tres motivos, en este orden porque el segundo puede saltar **antes** de que
    exista ningún valor que examinar -- de ahí que vivan los tres en una sola
    función y no en un `_a_decimal` seguido de una comprobación de rango:

    1. `valor` no es numérico en absoluto, o es `bool` (subclase de `int`
       en Python) -> `INVARIANTE_TIPO`.
    2. `valor` es un `int`/`float` de verdad, pero `Decimal(str(valor))` ni
       siquiera se puede construir: hoy, sólo un `int` de más dígitos de los
       que Python 3.12 admite convertir a texto -> también
       `INVARIANTE_VALOR_FUERA_DE_RANGO`, porque el tipo (`int`) es correcto y
       es el VALOR el que no se puede procesar.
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
    `-Infinity`) -- exactamente lo que rechaza
    `CONSTRAINT concesion_importes_no_negativos`, aunque el tipo sea correcto.
    `NaN` e `Infinity` llegan de punta a punta: `json.loads` los acepta
    desnudos y `l0_paginas.contenido` es `text`, no `jsonb`, así que nada los
    rechaza antes. `is_finite()` va **antes** que `< 0`, con `or` de
    cortocircuito: `Decimal('NaN') < 0` lanza `InvalidOperation` si llega a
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

    Python lo admite dentro de un `str` y `json.loads` tampoco lo rechaza, así
    que llega de punta a punta si BDNS lo manda como un escape `\\uXXXX`
    huérfano. Pero no es un carácter Unicode válido y `str.encode('utf-8')` lo
    rechaza con `UnicodeEncodeError` -- justo lo que hace `hash_canonico`.
    `serializar_canonico` (`json.dumps`) no lo nota, así que el fallo no
    aparece hasta ahí."""
    return any(0xD800 <= ord(caracter) <= 0xDFFF for caracter in valor)


def _primer_campo_no_serializable(datos: dict) -> str | None:
    """El nombre del primer campo de `datos` cuyo valor rompería
    `canonico.serializar_canonico`/`hash_canonico`, en el orden de
    iteración del dict, o `None` si ninguno lo hace.

    Dos motivos, ambos de las funciones que ese módulo llama por debajo
    (`json.dumps`, `str.encode`) y no del esquema de Postgres, que sigue siendo
    cosa de `db/concesiones_versionadas.py` (un NUL en una columna `text`, un
    entero que desborda su `bigint`):

    - Un `str` con un sustituto UTF-16 solitario
      (`_tiene_sustituto_solitario`): `json.dumps` no lo rechaza,
      `str.encode('utf-8')` sí.
    - Un `int` de más dígitos de los que Python 3.12 admite convertir a
      texto (`_entero_excede_la_conversion_a_texto`): tanto `json.dumps`
      -- que serializa cada `int` convirtiéndolo a texto -- como
      `Decimal(str(valor))` lo rechazan con el mismo `ValueError`. Cubre los
      campos que `_importe_o_cuarentena` nunca toca (`id`, `idConvocatoria`,
      `idPersona`), donde un entero gigante pasa el `isinstance(valor, int)`
      sin más --un `int` de Python no tiene límite de tamaño como TIPO-- y sólo
      revienta aquí, al construir `content_hash`."""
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


def _revisar_beneficiario(registro: dict) -> RegistroEnCuarentena | None:
    """El primer peldaño, y aparte de los demás campos porque de él depende
    la detección de persona física: ausente, no texto, en blanco, máscara
    inicial (lanza `PersonaFisicaEnL1`, la única excepción de este módulo)
    o máscara en cualquier otra posición."""
    beneficiario = registro.get("beneficiario")
    if beneficiario is None:
        return RegistroEnCuarentena(INVARIANTE_CAMPO_AUSENTE, "beneficiario", None)
    if not isinstance(beneficiario, str):
        return RegistroEnCuarentena(INVARIANTE_TIPO, "beneficiario", None)
    if not beneficiario.strip():
        # Está, y es `str` -- el tipo es correcto. Es el VALOR (vacío, o
        # sólo espacios: sin él no se puede decidir si es persona física
        # -- ver `es_mascara_inicial` en `boe_agent.dominio.mascara` -- ni extraer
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
        # Critical C-1. `es_mascara_inicial` sólo mira el PREFIJO, pero
        # `concesion_beneficiario_no_enmascarado` rechaza un asterisco en
        # CUALQUIER posición (`NOT LIKE '%*%'`) -- lo que comprueba
        # `contiene_mascara`. Si se llega aquí ya se sabe que NO empieza por
        # la máscara (si empezara habría lanzado `PersonaFisicaEnL1`), así que
        # un asterisco en otra posición no es el patrón de enmascarado de BDNS,
        # que siempre va al principio: es un valor que la tabla rechaza igual.
        #
        # Antes de esto, un beneficiario así producía una `Concesion` válida
        # que la base rechazaba, y el almacén tenía que interceptarla con un
        # espejo del predicado del esquema -- la primera línea de defensa
        # haciendo el trabajo de la última.
        return RegistroEnCuarentena(INVARIANTE_VALOR_FUERA_DE_RANGO, "beneficiario", None)
    return None


def _revisar_presencia(registro: dict) -> RegistroEnCuarentena | None:
    """Ausencia, nada más: ver `_CAMPOS_OBLIGATORIOS`."""
    for campo in _CAMPOS_OBLIGATORIOS:
        if _ausente(registro, campo):
            return RegistroEnCuarentena(INVARIANTE_CAMPO_AUSENTE, campo, None)
    return None


def _revisar_enteros(registro: dict) -> RegistroEnCuarentena | None:
    """Los `bigint` obligatorios tienen que ser `int` de verdad, y `bool`
    no cuenta: ver `_CAMPOS_ENTEROS_OBLIGATORIOS`."""
    for campo in _CAMPOS_ENTEROS_OBLIGATORIOS:
        valor = registro[campo]
        if isinstance(valor, bool) or not isinstance(valor, int):
            return RegistroEnCuarentena(INVARIANTE_TIPO, campo, None)
    return None


def _revisar_textos_obligatorios(registro: dict) -> RegistroEnCuarentena | None:
    """Dos comprobaciones en este orden, porque son dos fallos distintos:
    ver `_CAMPOS_TEXTO_OBLIGATORIOS`."""
    for campo in _CAMPOS_TEXTO_OBLIGATORIOS:
        valor = registro[campo]
        if not isinstance(valor, str):
            # Primero el tipo, después el valor: un `int`/`list`/`dict` aquí
            # no es una cadena vacía ni una ausencia, es la columna `text`
            # recibiendo algo que no es texto, y `str()`-earlo lo haría
            # indistinguible de un texto que la fuente sí hubiera publicado.
            return RegistroEnCuarentena(INVARIANTE_TIPO, campo, None)
        if not valor.strip():
            # "Vacío" cuenta tras `strip()`, no sólo literalmente `""`, y de
            # forma uniforme en todo campo de texto obligatorio. Un valor de
            # puros espacios sigue siendo texto y viola el mismo
            # `CHECK ... <> ''` que una cadena vacía: Postgres no tiene una
            # tercera categoría. El `strip()` es sólo para esta decisión -- lo
            # que se guarda en `_construir` es `registro[campo]` verbatim.
            return RegistroEnCuarentena(INVARIANTE_VALOR_FUERA_DE_RANGO, campo, None)
    return None


def _revisar_textos_nulables(registro: dict) -> RegistroEnCuarentena | None:
    """Nullable no quiere decir de cualquier tipo: ver
    `_CAMPOS_TEXTO_NULABLES`."""
    for campo in _CAMPOS_TEXTO_NULABLES:
        valor = registro.get(campo)
        # `None` (o la clave ausente) es legítimo: la columna es nullable y
        # `_o_none` lo deja en `None` en `_construir`. Cualquier otro
        # no-`str`, no.
        if valor is not None and not isinstance(valor, str):
            return RegistroEnCuarentena(INVARIANTE_TIPO, campo, None)
    return None


#: La escalera de comprobaciones que no producen ningún valor: cada peldaño
#: recibe el registro y devuelve `None` (pasa) o el `RegistroEnCuarentena`
#: que detiene el parseo. **El orden es portante y es exactamente el que
#: `parsear` tenía en línea antes de repartirse en peldaños**: el primer
#: problema encontrado es el que se devuelve, así que intercambiar dos
#: peldaños cambia el motivo con el que vuelve un registro con dos defectos.
#: `TestElPrimerDefectoGana` enfrenta cada pareja de peldaños consecutivos, y
#: `TestPersonaFisica` (Q-6) la razón de que `_revisar_beneficiario` vaya el
#: primero: la persona física gana a cualquier otra clasificación. Detrás de
#: la escalera vienen, en `parsear` y también en orden, las conversiones que
#: sí producen un valor (`_importe_o_cuarentena` y compañía), y al final
#: `_construir`.
_ESCALERA = (
    _revisar_beneficiario,
    _revisar_presencia,
    _revisar_enteros,
    _revisar_textos_obligatorios,
    _revisar_textos_nulables,
)


def _fecha_o_cuarentena(valor: object, campo: str) -> date | RegistroEnCuarentena:
    """`date.fromisoformat`, o `INVARIANTE_FECHA` si el valor no es una
    fecha ISO (o no es texto). Nunca lanza."""
    try:
        return date.fromisoformat(valor)
    except (TypeError, ValueError):
        return RegistroEnCuarentena(INVARIANTE_FECHA, campo, None)


def _instrumento_o_cuarentena(
    valor: object, instrumentos: dict[str, int]
) -> int | RegistroEnCuarentena:
    """El id de la taxonomía para el texto libre de `instrumento`, o el
    motivo por el que no hay uno. Tres motivos, en este orden porque cada
    etiqueta afirma algo distinto sobre lo que llegó."""
    if not isinstance(valor, str):
        # Esto daba `INVARIANTE_INSTRUMENTO`, y era defendible --`str()`
        # convertía antes de guardar y el registro iba a cuarentena igual--
        # pero no honesto: `instrumento_desconocido` afirma "lo busqué en la
        # taxonomía y no está" y manda a quien revise la cuarentena a mirar la
        # taxonomía. Si lo que llegó es un entero, la taxonomía no tiene ningún
        # problema. `tipo_invalido` dice lo que pasó.
        return RegistroEnCuarentena(INVARIANTE_TIPO, "instrumento", None)
    if not valor.strip():
        # Está y es `str`: `instrumento_raw` tiene su `CHECK ... <> ''`.
        # Vacío tras `strip()` no es lo mismo que "no coincide con la
        # taxonomía", que es `INVARIANTE_INSTRUMENTO` más abajo. Antes sólo se
        # comprobaba `== ""`, así que `"   "` pasaba de largo,
        # `_normalizar_instrumento` lo colapsaba a la cadena vacía, no
        # emparejaba con nada, y el registro salía como
        # `INVARIANTE_INSTRUMENTO` -- una etiqueta que afirma "lo busqué en la
        # taxonomía y no está" sobre un campo que sólo traía espacios.
        return RegistroEnCuarentena(INVARIANTE_VALOR_FUERA_DE_RANGO, "instrumento", None)
    instrumento_id = instrumentos.get(_normalizar_instrumento(valor))
    if instrumento_id is None:
        # `_saneado_para_detalle`, no el texto tal cual: el texto crudo
        # puede llevar el carácter de máscara, y `detalle` tiene su propia
        # CHECK de no-enmascarado (ver el docstring de esa función).
        return RegistroEnCuarentena(
            INVARIANTE_INSTRUMENTO,
            f"instrumento={_saneado_para_detalle(valor)!r}",
            None,
        )
    return instrumento_id


def _construir(
    registro: dict,
    *,
    importe: Decimal,
    ayuda_equivalente: Decimal,
    tiene_proyecto: bool,
    fecha_concesion: date,
    fecha_alta: date,
    instrumento: int,
) -> Concesion | RegistroEnCuarentena:
    """La fábrica: la `Concesion` a partir del registro ya validado y de
    los valores ya convertidos. Lo que no se convirtió se guarda verbatim
    del crudo -- `beneficiario`, `instrumento_raw` (ya es `str`: sin
    `str()` y sin normalizar, Q-10), los textos, los enteros.

    Es también donde se calculan los dos hashes, y por eso puede devolver
    todavía un `RegistroEnCuarentena`: la última comprobación antes de
    hashear tiene que ser la última, y el fondo de red va alrededor de la
    operación que puede fallar."""
    beneficiario = registro["beneficiario"]
    valores = {
        "id": registro["id"],
        "cod_concesion": registro["codConcesion"],
        "fecha_concesion": fecha_concesion,
        "fecha_alta": fecha_alta,
        "nif_beneficiario": _extraer_nif(beneficiario),
        "beneficiario_raw": beneficiario,
        # idPersona ya se comprobó ausente/entero en `_revisar_presencia` y
        # `_revisar_enteros`.
        "id_persona": registro["idPersona"],
        "importe": importe,
        "ayuda_equivalente": ayuda_equivalente,
        "ayuda_supera_importe": ayuda_equivalente > importe,
        "instrumento": instrumento,
        "instrumento_raw": registro["instrumento"],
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

    # Última comprobación antes de hashear, y la última a propósito: un
    # sustituto UTF-16 solitario o un entero gigante en cualquier campo de
    # PRIMER NIVEL del CRUDO --incluido uno que este parser nunca examina, como
    # `finalidad`, o que examina pero nunca convierte a texto, como
    # `idPersona`-- revienta al calcular `content_hash`, que hashea `registro`
    # entero. Es el ESPEJO: rápido y nombrando el campo, para los dos casos que
    # hoy se sabe enumerar.
    #
    # No hace falta repetirlo sobre `valores`: todo campo de texto o entero de
    # ahí es una copia verbatim de un campo del crudo ya comprobado, o una
    # extracción de patrón estricto que no puede producir ninguno de los dos
    # problemas (`nif_beneficiario`, que sólo sale de `dominio.nif`). Ningún
    # camino de este módulo sintetiza texto ni enteros nuevos de primer nivel,
    # y `str(Decimal)` no sufre el límite de `str(int)` (comprobado).
    #
    # Misma familia que el `NaN`/`Infinity`: `INVARIANTE_VALOR_FUERA_DE_RANGO`,
    # porque el tipo es correcto y es el VALOR el que no se puede serializar.
    campo_roto = _primer_campo_no_serializable(registro)
    if campo_roto is not None:
        return RegistroEnCuarentena(INVARIANTE_VALOR_FUERA_DE_RANGO, campo_roto, None)

    # El FONDO DE RED, debajo del espejo. `_primer_campo_no_serializable` sólo
    # mira el primer nivel: un campo del crudo que sea una lista con un entero
    # gigante dentro, o un diccionario con un sustituto solitario anidado, pasa
    # el espejo sin que nada lo note (reproducido y confirmado en rojo).
    # Enumerar los niveles de anidamiento es el ejercicio que esta unidad ya ha
    # demostrado varias veces que no se puede agotar, así que no se cierra con
    # recursión: se añade la segunda capa que `db/concesiones_versionadas.py`
    # ya usa para el mismo problema, un `except` acotado a la CLASE de
    # excepción alrededor de la operación que puede fallar.
    #
    # Acotado a `(ValueError, UnicodeEncodeError)` y a estas dos líneas -- no un
    # `except Exception` envolviendo `parsear` entero, que convertiría un futuro
    # bug de programación en una cuarentena silenciosa indistinguible de un
    # problema real de los datos. `campo="registro"` porque esta capa no sabe
    # qué campo anidado falló, y nombrar uno sería mentir.
    try:
        content_hash = canonico.hash_canonico(canonico.serializar_canonico([registro]))
        valores_hasheables = {clave: _valor_hasheable(valor) for clave, valor in valores.items()}
        fila_hash = canonico.hash_canonico(canonico.serializar_canonico([valores_hasheables]))
    except (ValueError, UnicodeEncodeError):
        return RegistroEnCuarentena(INVARIANTE_VALOR_FUERA_DE_RANGO, "registro", None)

    return Concesion(**valores, content_hash=content_hash, fila_hash=fila_hash)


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

    **El criterio de clasificación de cuarentena**, aplicado literalmente en
    todo lo que sigue:

    - `INVARIANTE_CAMPO_AUSENTE` -- el campo **no está** o vale `None`.
      Ausencia, nada más.
    - `INVARIANTE_VALOR_FUERA_DE_RANGO` -- el campo **está**, tiene el
      tipo correcto, y su valor es uno que la tabla rechaza, o que rompe
      la serialización/el hash canónico antes de llegar a la tabla: una
      cadena obligatoria **vacía** (o en blanco tras `strip()`), un
      importe **negativo** o **no finito** (`NaN`/`Infinity`/`-Infinity`
      son `Decimal` válidos: el tipo no es el problema), un `beneficiario`
      con el carácter de máscara de BDNS en una posición que **no** es la
      inicial (la inicial es persona física y lanza, en `_revisar_beneficiario`; en
      cualquier otra posición la tabla la rechaza igual), un entero que
      excede el límite de conversión `int` -> `str` de Python 3.12
      (`importe`/`ayudaEquivalente`, o cualquier otro entero de primer
      nivel del crudo -- `id`, `idConvocatoria`, `idPersona`), o un campo
      con un sustituto UTF-16 solitario. Estos dos últimos, **medidos
      hasta el nivel comprobado**: `_primer_campo_no_serializable` nombra el
      campo exacto cuando el valor problemático está en el **primer nivel** de
      `registro`; si está anidado en una lista o un diccionario (que el fixture
      real nunca trae, pero nada en el tipo prohíbe), el fondo de red de justo
      antes de hashear lo sigue atrapando, con `detalle="registro"` y sin poder
      nombrar el campo anidado.
    - `INVARIANTE_TIPO` -- el valor no es del tipo que toca y no se puede
      convertir (un `tieneProyecto` que llega como la cadena `"false"`,
      un importe que llega como `"hola"`, un `id`/`idConvocatoria`/
      `idPersona` que no es `int`, o -- ronda 4, re-revisión N-3 -- un
      campo de texto que llega como `int`, `float`, `list` o `dict`).

    Se comprueba en el orden de `_ESCALERA` y después en el de las
    conversiones de abajo, y el primer problema encontrado es el que se
    devuelve: un registro con dos defectos vuelve con el motivo del primero.
    `TestElPrimerDefectoGana` sostiene ese orden peldaño a peldaño."""
    for peldano in _ESCALERA:
        cuarentena = peldano(registro)
        if cuarentena is not None:
            return cuarentena

    # Las conversiones, en este orden (ver `_ESCALERA`): cada una devuelve
    # el valor o el motivo, nunca lanza.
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

    fecha_concesion = _fecha_o_cuarentena(registro["fechaConcesion"], "fechaConcesion")
    if isinstance(fecha_concesion, RegistroEnCuarentena):
        return fecha_concesion

    fecha_alta = _fecha_o_cuarentena(registro["fechaAlta"], "fechaAlta")
    if isinstance(fecha_alta, RegistroEnCuarentena):
        return fecha_alta

    instrumento = _instrumento_o_cuarentena(registro["instrumento"], instrumentos)
    if isinstance(instrumento, RegistroEnCuarentena):
        return instrumento

    return _construir(
        registro,
        importe=importe,
        ayuda_equivalente=ayuda_equivalente,
        tiene_proyecto=tiene_proyecto,
        fecha_concesion=fecha_concesion,
        fecha_alta=fecha_alta,
        instrumento=instrumento,
    )
