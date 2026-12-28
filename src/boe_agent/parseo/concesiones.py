"""Parser puro de concesiones BDNS: de registro crudo (L0) a fila de L1.

Sólo usa la librería estándar y `boe_agent.dominio` (`canonico`, `convocante`,
`mascara`, `nif`, `errores`); no hace ninguna llamada de red. `parsear` devuelve una
`Concesion` o un `RegistroEnCuarentena`, nunca los dos ni ninguno.

Invariantes:
- `finalidad` no viene en el registro (ni como `null`): la columna no se crea;
  se guarda `id_convocatoria` en su lugar.
- `instrumento` es texto libre, no un id: se normaliza (`casefold`, colapsar
  espacios, `strip`) antes de emparejar con la taxonomía. Un `==` a pelo
  falla en silencio sobre casi todos los registros de organización. Lo que no
  empareja es cuarentena, no `NULL`: decide si `ayuda_equivalente` diverge de
  `importe`.
- El NIF no es un campo: es el prefijo de `beneficiario`, extraído si empareja
  alguna de las tres formas de NIF español; si no, `nif_beneficiario = None`.
  `id_persona` se guarda aparte, de la propia fuente.
- Cada `Concesion` lleva `content_hash` (del crudo) y `fila_hash` (de los
  valores normalizados). "Sin cambios" exige que coincidan los dos, para que
  un arreglo de parser que no toca el crudo sí produzca escritura.

Spec: `docs/superpowers/specs/storage/05-versionado.md`.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import NamedTuple

from boe_agent.dominio import canonico
from boe_agent.dominio.convocante import AUSENTE, SEPARADOR
from boe_agent.dominio.errores import ErrorIngesta, ParadaDura
from boe_agent.dominio.mascara import MASCARA, contiene_mascara, es_mascara_inicial
from boe_agent.dominio.nif import extraer_nif as _extraer_nif

#: Qué lógica produjo por primera vez los valores de una fila. No cambia
#: cuando un parser nuevo produce los mismos valores.
PARSER_VERSION = "concesiones_l1/1"

INVARIANTE_INSTRUMENTO = "instrumento_desconocido"
INVARIANTE_CAMPO_AUSENTE = "campo_obligatorio_ausente"
INVARIANTE_TIPO = "tipo_invalido"
INVARIANTE_FECHA = "fecha_invalida"
#: El quinto invariante (`migraciones/0007_l1_concesiones.sql`,
#: `cuarentena_invariante_valido`): el campo está, tiene el tipo correcto y su
#: valor es uno que una CHECK rechaza: de `concesion` (cadena obligatoria vacía,
#: importe negativo o no finito) o de `convocante_grafia` (un nivel con una
#: marca de su clave). Criterio completo en `parsear`.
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

#: Campos NOT NULL de `concesion` (`migraciones/0007_l1_concesiones.sql`, la
#: fuente de verdad de nulabilidad), con el nombre del crudo, no el de la
#: columna. Sólo comprueba ausencia: la clave no está, o vale `None`. Una
#: cadena vacía no cuenta como ausente (ver `_CAMPOS_TEXTO_OBLIGATORIOS`).
#: `beneficiario` se comprueba aparte y antes, porque de él depende la
#: detección de persona física.
#:
#: `nivel2`, `url_br`, `descripcion_cooficial`, `nivel3` y `codigo_invente` son
#: nullable y no están aquí: un registro sin ellos se admite con `None`.
#: `nivel2` y `url_br` vienen rellenos en el 100% del fixture medido, pero un
#: solo día no demuestra que la fuente los rellene siempre, y declararlos NOT
#: NULL mandaría a cuarentena un registro legítimo el día en que falten.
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

#: Los obligatorios `text` con su propio `CHECK ... <> ''` (`instrumento` lo
#: comparte, pero se comprueba junto al emparejamiento con la taxonomía). No
#: ser `str` es `INVARIANTE_TIPO`; ser un `str` en blanco tras `strip()` es
#: `INVARIANTE_VALOR_FUERA_DE_RANGO`. Los obligatorios que no son texto no
#: están aquí porque su chequeo de tipo ya cubre una cadena vacía.
_CAMPOS_TEXTO_OBLIGATORIOS = (
    "codConcesion",
    "numeroConvocatoria",
    "convocatoria",
    "nivel1",
)

#: Las columnas `text` nullable alimentadas por la fuente. `None` (o la clave
#: ausente) es legítimo, pero la columna sigue siendo `text`: presentes y no
#: `str` son `INVARIANTE_TIPO`. No se convierte con `str()`: un
#: `str(['una','lista'])` guardaría una representación que nadie eligió y
#: que aguas abajo es indistinguible de texto real de la fuente.
_CAMPOS_TEXTO_NULABLES = (
    "descripcionCooficial",
    "nivel2",
    "nivel3",
    "codigoInvente",
    "urlBR",
)

#: Los tres niveles del convocante, que `clave_grafia` une con `SEPARADOR` y
#: `AUSENTE`.
_CAMPOS_NIVEL = ("nivel1", "nivel2", "nivel3")

#: Los obligatorios `bigint`: sin `CHECK` de rango, pero tienen que ser `int`
#: de verdad (si no, `INVARIANTE_TIPO`). Sin esa comprobación, una cadena
#: vacía (u otro valor no entero) se colaría sin convertir en un campo tipado
#: `int` de `Concesion`.
_CAMPOS_ENTEROS_OBLIGATORIOS = ("id", "idConvocatoria", "idPersona")


class PersonaFisicaEnL1(ParadaDura):
    """Un registro con `beneficiario` enmascarado llegó a L1.

    Para BDNS, ninguna persona física se persiste en ninguna capa: el filtro
    corre en el borde de ingesta, antes de `l0_paginas`. Si uno de estos
    registros llega hasta aquí, el filtro falló (un bug nuestro, no una
    anomalía de la fuente) y por eso se lanza en crudo. Nunca se pone en
    cuarentena: una fila de cuarentena es persistencia, aunque sea
    provisional, y persistir a esa persona es lo que esa regla prohíbe. El BOE
    es el caso contrario (se quedan todos los adjudicatarios) y no pasa por
    este parser, que es sólo de BDNS.
    """


class TaxonomiaInstrumentosVacia(ErrorIngesta):
    """Se pidió construir el índice de instrumentos a partir de cero filas.

    Es un error de operación (falta correr
    `python -m boe_agent.comandos.taxonomias`), así que `proyeccion` lo deja
    subir en crudo: si la taxonomía está vacía para el día 1 de un backfill,
    lo está para los 365. Sin esta guarda, `.get()` sobre `{}` devuelve `None`
    para todo instrumento y todo registro sale `INVARIANTE_INSTRUMENTO`,
    vaciando la tabla en silencio. Vive en el constructor del índice porque
    por ahí pasa cualquier conductor futuro, lea de donde lea.
    """


class RegistroEnCuarentena(NamedTuple):
    """Un registro que no se pudo normalizar, con el motivo.

    Es un valor, no una excepción: proyectar una ventana de miles de registros
    no puede pararse porque uno esté mal formado. `invariante` es uno de los
    cinco de `INVARIANTES` y `detalle` nombra el campo responsable. `parcial`
    queda reservado para una futura vista de revisión: hoy siempre `None`."""

    invariante: str
    detalle: str
    parcial: dict | None


class Concesion(NamedTuple):
    """Una fila normalizada de la tabla `concesion` (L1).

    El conjunto y la nulabilidad siguen `CREATE TABLE concesion` de
    `migraciones/0007_l1_concesiones.sql`, la fuente de verdad.
    `storage/01-model.md` está parcialmente desfasado: le faltan
    `numero_convocatoria`, `convocatoria`, `descripcion_cooficial`,
    `codigo_invente`, `instrumento_raw` y `ayuda_supera_importe`, todas
    columnas reales. `TestColumnasDeDominioCoincidenConLaMigracion` ata los
    dos conjuntos: si uno cambia sin el otro, se pone rojo."""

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
    """Colapsa espacios (también los de los extremos) y pasa a `casefold`.

    Es la única defensa contra la 'y'/'Y' de BDNS."""
    return " ".join(descripcion.split()).casefold()


def _saneado_para_detalle(texto: str) -> str:
    """`texto`, listo para incrustarse en un `detalle` de cuarentena.

    `cuarentena.detalle` tiene su propio `CHECK ... NOT LIKE '%*%'`
    (`cuarentena_detalle_no_enmascarado`). Texto crudo de la fuente puede
    llevar el carácter con el que BDNS enmascara personas físicas, y entonces
    la fila de cuarentena misma sería inescribible. Basta sustituir el
    carácter: este texto es libre y nunca decide si hay persona física, a
    diferencia de `beneficiario`."""
    return texto.replace(MASCARA, "#")


def indice_de_instrumentos(filas: list[tuple[int, str]]) -> dict[str, int]:
    """Construye `descripcion_normalizada -> id` a partir de las filas
    `(id, descripcion)` de la taxonomía `instrumentos`.

    Lanza `ValueError` si dos descripciones distintas normalizan igual: es un
    bug de la taxonomía, y devolver un índice incorrecto en silencio sería
    peor. La misma descripción repetida no es una colisión.

    Lanza `TaxonomiaInstrumentosVacia` con cero filas, en vez de devolver
    `{}`."""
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
    """La clave no está, o vale `None`. Una cadena vacía no cuenta como ausente
    (ver `_CAMPOS_TEXTO_OBLIGATORIOS`)."""
    return registro.get(campo) is None


def _o_none(valor: object) -> object | None:
    """`None`/cadena vacía -> `None`; cualquier otra cosa, tal cual.

    Para las columnas nullable de `concesion` (cuáles y por qué, en el
    comentario de `_CAMPOS_OBLIGATORIOS`). Un valor vacío nunca es motivo de
    cuarentena.

    No comprueba el tipo: quien la llame tiene que haber pasado antes el valor
    por `_revisar_textos_nulables`, como hace `parsear`; esa función cuarentena
    cualquier no-`str` que no sea `None`. Sin ese peldaño delante, un `12345`
    o un `{'a': 1}` saldría de aquí tal cual y entraría sin convertir en un
    campo anotado `str | None`."""
    if valor is None or valor == "":
        return None
    return valor


def _repr_seguro(valor: object) -> str:
    """`repr(valor)`, o una descripción si `repr` falla: hoy, sólo un `int` que
    excede el límite de conversión a texto de Python 3.12 (`repr(int)` tiene
    el mismo límite que `str(int)`).

    El mensaje de `PersonaFisicaEnL1` tiene que poder levantarse siempre,
    también con un `id` entero gigante. Sin esto, el `ValueError` de `repr()`
    se comía la excepción en construcción y una persona física real subía
    como el error equivocado."""
    try:
        return repr(valor)
    except ValueError:
        return f"<{type(valor).__name__} no representable: excede el límite de dígitos>"


def _entero_excede_la_conversion_a_texto(valor: int) -> bool:
    """`True` si convertir `valor` a texto fallaría por el límite que Python
    3.12 impone a `int` -> `str` (`sys.get_int_max_str_digits()`, 4300 dígitos
    por defecto, CVE-2020-10735).

    Contar los dígitos arriesga la misma conversión que puede fallar
    (`bit_length()` sólo aproxima en base 2), así que se intenta aquí, aislada,
    y se atrapa."""
    try:
        str(valor)
    except ValueError:
        return True
    return False


def _importe_o_cuarentena(valor: object, campo: str) -> Decimal | RegistroEnCuarentena:
    """Convierte un campo de importe (`importe`/`ayudaEquivalente`) a
    `Decimal`, o devuelve el `RegistroEnCuarentena` que explica por qué no.
    Nunca lanza.

    Tres motivos, en este orden porque el segundo puede saltar antes de que
    exista ningún valor que examinar:
    1. `valor` no es numérico, o es `bool` -> `INVARIANTE_TIPO`.
    2. Es `int`/`float` pero `Decimal(str(valor))` no se puede construir (hoy,
       un `int` de más dígitos de los que Python 3.12 admite convertir a
       texto) -> `INVARIANTE_VALOR_FUERA_DE_RANGO`.
    3. Produce un `Decimal` válido pero negativo o no finito -> también
       `INVARIANTE_VALOR_FUERA_DE_RANGO`.

    Nunca `Decimal(valor)` directo sobre un `float`: hashearía el binario en
    vez del número publicado (`Decimal(0.1) != Decimal("0.1")`)."""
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
    `-Infinity`): lo que rechaza `CONSTRAINT concesion_importes_no_negativos`.
    `NaN` e `Infinity` llegan hasta aquí porque `json.loads` los acepta
    desnudos y `l0_paginas.contenido` es `text`, no `jsonb`. `is_finite()` va
    antes que `< 0`, con `or` de cortocircuito: `Decimal('NaN') < 0` lanza
    `InvalidOperation` si llega a evaluarse."""
    return not decimal.is_finite() or decimal < 0


def _valor_hasheable(valor: object) -> object:
    """`Decimal` y `date` a `str()` antes de serializar. Los demás tipos (str,
    int, bool, None) ya son JSON-nativos."""
    if isinstance(valor, (Decimal, date)):
        return str(valor)
    return valor


def _tiene_sustituto_solitario(valor: str) -> bool:
    """`True` si `valor` contiene al menos un sustituto UTF-16 (un code
    point del rango `U+D800`-`U+DFFF`) sin pareja.

    Python lo admite dentro de un `str` y `json.loads` no lo rechaza, así que
    llega hasta aquí si BDNS lo manda como un escape `\\uXXXX` huérfano. No es
    un carácter Unicode válido: L0 lo guarda escapado (`serializar_canonico`),
    pero una columna `text` de `concesion` no lo admite."""
    return any(0xD800 <= ord(caracter) <= 0xDFFF for caracter in valor)


def _primer_campo_no_serializable(datos: dict) -> str | None:
    """El nombre del primer campo de `datos`, en orden de iteración, cuyo valor
    no se puede escribir como texto UTF-8, o `None` si ninguno.

    Dos motivos. El resto del esquema de Postgres (un NUL en una columna
    `text`, un entero que desborda su `bigint`) es cosa de
    `db/concesiones_versionadas.py`.

    - Un `str` con un sustituto UTF-16 solitario
      (`_tiene_sustituto_solitario`): el driver no lo puede codificar.
    - Un `int` de más dígitos de los que Python 3.12 admite convertir a texto
      (`_entero_excede_la_conversion_a_texto`): `json.dumps` y
      `Decimal(str(valor))` lo rechazan con el mismo `ValueError`. Cubre los
      campos que `_importe_o_cuarentena` no toca (`id`, `idConvocatoria`,
      `idPersona`): un `int` de Python no tiene límite de tamaño como tipo,
      pasa el `isinstance(valor, int)` y sólo revienta al construir
      `content_hash`."""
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
    """El primer peldaño, aparte de los demás campos porque de él depende la
    detección de persona física: ausente, no texto, en blanco, máscara inicial
    (lanza `PersonaFisicaEnL1`, la única excepción de este módulo) o máscara
    en cualquier otra posición."""
    beneficiario = registro.get("beneficiario")
    if beneficiario is None:
        return RegistroEnCuarentena(INVARIANTE_CAMPO_AUSENTE, "beneficiario", None)
    if not isinstance(beneficiario, str):
        return RegistroEnCuarentena(INVARIANTE_TIPO, "beneficiario", None)
    if not beneficiario.strip():
        # El valor (vacío o sólo espacios) lo rechaza la tabla
        # (`concesion_beneficiario_no_vacio`), no el tipo.
        return RegistroEnCuarentena(INVARIANTE_VALOR_FUERA_DE_RANGO, "beneficiario", None)

    if es_mascara_inicial(beneficiario):
        # `_repr_seguro` y no `!r`: un `id` entero gigante no puede impedir
        # que esta excepción se levante.
        raise PersonaFisicaEnL1(
            f"registro {_repr_seguro(registro.get('id'))} (fechaConcesion="
            f"{_repr_seguro(registro.get('fechaConcesion'))}) es una persona "
            f"física enmascarada; no se pone en cuarentena porque el filtro "
            f"de alcance debía haberlo descartado antes de L0: esto es un "
            f"bug nuestro, no una anomalía de la fuente"
        )

    if contiene_mascara(beneficiario):
        # `es_mascara_inicial` sólo mira el prefijo, pero
        # `concesion_beneficiario_no_enmascarado` rechaza un asterisco en
        # cualquier posición. Aquí ya no empieza por la máscara (habría lanzado
        # `PersonaFisicaEnL1`): no es el patrón de BDNS, pero la tabla lo
        # rechaza igual.
        return RegistroEnCuarentena(INVARIANTE_VALOR_FUERA_DE_RANGO, "beneficiario", None)
    return None


def _revisar_presencia(registro: dict) -> RegistroEnCuarentena | None:
    """Sólo ausencia: ver `_CAMPOS_OBLIGATORIOS`."""
    for campo in _CAMPOS_OBLIGATORIOS:
        if _ausente(registro, campo):
            return RegistroEnCuarentena(INVARIANTE_CAMPO_AUSENTE, campo, None)
    return None


def _revisar_enteros(registro: dict) -> RegistroEnCuarentena | None:
    """Comprueba que los `bigint` obligatorios sean `int` de verdad; `bool` no
    cuenta. Ver `_CAMPOS_ENTEROS_OBLIGATORIOS`."""
    for campo in _CAMPOS_ENTEROS_OBLIGATORIOS:
        valor = registro[campo]
        if isinstance(valor, bool) or not isinstance(valor, int):
            return RegistroEnCuarentena(INVARIANTE_TIPO, campo, None)
    return None


def _revisar_textos_obligatorios(registro: dict) -> RegistroEnCuarentena | None:
    """Tipo y, después, valor: son dos fallos distintos. Ver
    `_CAMPOS_TEXTO_OBLIGATORIOS`."""
    for campo in _CAMPOS_TEXTO_OBLIGATORIOS:
        valor = registro[campo]
        if not isinstance(valor, str):
            # Primero el tipo, después el valor: un `int`/`list`/`dict` no es
            # una cadena vacía ni una ausencia, y `str()`-earlo lo haría
            # indistinguible de un texto que la fuente sí hubiera publicado.
            return RegistroEnCuarentena(INVARIANTE_TIPO, campo, None)
        if not valor.strip():
            # "Vacío" cuenta tras `strip()`, en todo campo de texto
            # obligatorio: un valor de puros espacios viola el mismo
            # `CHECK ... <> ''` que una cadena vacía. El `strip()` es sólo para
            # esta decisión: `_construir` guarda `registro[campo]` verbatim.
            return RegistroEnCuarentena(INVARIANTE_VALOR_FUERA_DE_RANGO, campo, None)
    return None


def _revisar_textos_nulables(registro: dict) -> RegistroEnCuarentena | None:
    """Nullable no quiere decir de cualquier tipo. Ver
    `_CAMPOS_TEXTO_NULABLES`."""
    for campo in _CAMPOS_TEXTO_NULABLES:
        valor = registro.get(campo)
        # `None` (o la clave ausente) es legítimo; cualquier otro no-`str`, no.
        if valor is not None and not isinstance(valor, str):
            return RegistroEnCuarentena(INVARIANTE_TIPO, campo, None)
    return None


def _revisar_marcas_de_clave(registro: dict) -> RegistroEnCuarentena | None:
    """Ningún nivel lleva una de las dos marcas de `clave_grafia`.

    `concesion` lo admitiría, pero `convocante_grafia` no, y su recomputo es de
    toda la tabla: un registro así lo pararía en cada corrida."""
    for campo in _CAMPOS_NIVEL:
        valor = registro.get(campo) or ""
        if SEPARADOR in valor or AUSENTE in valor:
            return RegistroEnCuarentena(INVARIANTE_VALOR_FUERA_DE_RANGO, campo, None)
    return None


#: Las comprobaciones que no producen ningún valor: cada peldaño devuelve
#: `None` (pasa) o el `RegistroEnCuarentena` que detiene el parseo. El orden
#: importa: se devuelve el primer problema, así que intercambiar dos peldaños
#: cambia el motivo de un registro con dos defectos. `_revisar_beneficiario`
#: va primero porque la persona física gana a cualquier otra clasificación.
#: Detrás vienen, en `parsear` y en orden, las conversiones que sí producen un
#: valor, y al final `_construir`.
_ESCALERA = (
    _revisar_beneficiario,
    _revisar_presencia,
    _revisar_enteros,
    _revisar_textos_obligatorios,
    _revisar_textos_nulables,
    _revisar_marcas_de_clave,
)


def _fecha_o_cuarentena(valor: object, campo: str) -> date | RegistroEnCuarentena:
    """`date.fromisoformat`, o `INVARIANTE_FECHA` si el valor no es texto o no
    es una fecha ISO. Nunca lanza."""
    if not isinstance(valor, str):
        return RegistroEnCuarentena(INVARIANTE_FECHA, campo, None)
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
        # No `INVARIANTE_INSTRUMENTO`: esa etiqueta dice "lo busqué en la
        # taxonomía y no está" y manda a revisarla. Si llegó un entero, la
        # taxonomía no tiene ningún problema.
        return RegistroEnCuarentena(INVARIANTE_TIPO, "instrumento", None)
    if not valor.strip():
        # `instrumento_raw` tiene su `CHECK ... <> ''`. Vacío tras `strip()` no
        # es "no coincide con la taxonomía" (`INVARIANTE_INSTRUMENTO`).
        return RegistroEnCuarentena(INVARIANTE_VALOR_FUERA_DE_RANGO, "instrumento", None)
    instrumento_id = instrumentos.get(_normalizar_instrumento(valor))
    if instrumento_id is None:
        # `_saneado_para_detalle` y no el texto tal cual: el crudo puede llevar
        # el carácter de máscara y `detalle` rechaza esa máscara.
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
    """La `Concesion` a partir del registro validado y de los valores ya
    convertidos. Lo que no se convirtió (`beneficiario`, `instrumento_raw`,
    los textos, los enteros) se guarda verbatim del crudo.

    También calcula los dos hashes, así que todavía puede devolver un
    `RegistroEnCuarentena`: la comprobación previa al hash tiene que ser la
    última."""
    beneficiario = registro["beneficiario"]
    valores = {
        "id": registro["id"],
        "cod_concesion": registro["codConcesion"],
        "fecha_concesion": fecha_concesion,
        "fecha_alta": fecha_alta,
        "nif_beneficiario": _extraer_nif(beneficiario),
        "beneficiario_raw": beneficiario,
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

    # Un sustituto UTF-16 solitario en un campo de primer nivel no cabe en su
    # columna, y un entero gigante revienta `content_hash`, que hashea
    # `registro` entero: esto nombra el campo antes. No hace falta repetirlo
    # sobre `valores`:
    # cada campo de ahí es copia verbatim de uno del crudo ya comprobado, o
    # extracción de patrón estricto, que no puede producir el problema.
    campo_roto = _primer_campo_no_serializable(registro)
    if campo_roto is not None:
        return RegistroEnCuarentena(INVARIANTE_VALOR_FUERA_DE_RANGO, campo_roto, None)

    # Fondo de red: `_primer_campo_no_serializable` sólo mira el primer nivel,
    # y un entero gigante anidado en una lista o un diccionario pasa sin que
    # nada lo note. Se atrapa con un `except` acotado a la operación
    # (`campo="registro"`: no se sabe cuál anidado falló). Es `ValueError` y no
    # `except Exception`: eso convertiría un futuro bug de programación en
    # cuarentena silenciosa. Un sustituto anidado no aparta el registro: se
    # hashea escapado y no va a ninguna columna.
    try:
        content_hash = canonico.hash_canonico(canonico.serializar_canonico([registro]))
        valores_hasheables = {clave: _valor_hasheable(valor) for clave, valor in valores.items()}
        fila_hash = canonico.hash_canonico(canonico.serializar_canonico([valores_hasheables]))
    except ValueError:
        return RegistroEnCuarentena(INVARIANTE_VALOR_FUERA_DE_RANGO, "registro", None)

    return Concesion(**valores, content_hash=content_hash, fila_hash=fila_hash)


def parsear(registro: dict, *, instrumentos: dict[str, int]) -> Concesion | RegistroEnCuarentena:
    """Convierte un registro crudo de `concesiones/busqueda`, tal y como lo
    guardó L0, en una `Concesion`, o devuelve el `RegistroEnCuarentena` que
    explica por qué no se pudo.

    Sólo lanza `PersonaFisicaEnL1`: parsear una ventana de miles de registros
    no puede detenerse porque uno esté mal formado.

    `instrumentos` es el índice de `indice_de_instrumentos` sobre la taxonomía
    cargada; esta función no la descarga.

    Criterio de clasificación de cuarentena:
    - `INVARIANTE_CAMPO_AUSENTE`: el campo no está o vale `None`.
    - `INVARIANTE_VALOR_FUERA_DE_RANGO`: el campo está, tiene el tipo
      correcto, y su valor es uno que la tabla rechaza o que rompe la
      serialización o el hash canónico antes de llegar a ella: cadena
      obligatoria vacía (o en blanco), importe negativo o no finito
      (`NaN`/`Infinity` son `Decimal` válidos, así que no es de tipo), un
      `beneficiario` con la máscara de BDNS en una posición que no es la
      inicial (la inicial es persona física y lanza), un nivel con una marca
      de `clave_grafia`, un entero que excede el límite de conversión `int` ->
      `str` de Python 3.12, o un campo con un sustituto UTF-16 solitario. En
      estos dos últimos, `detalle` nombra
      el campo si el problema está en el primer nivel de `registro`. Anidado,
      el entero lo atrapa el fondo de red de `_construir` con
      `detalle="registro"`, y el sustituto no aparta el registro.
    - `INVARIANTE_TIPO`: el valor no es del tipo que toca y no se puede
      convertir (`tieneProyecto` como cadena, un importe como texto, un id
      que no es `int`, un campo de texto que llega como `int`/`float`/`list`/
      `dict`).

    Se comprueba en el orden de `_ESCALERA` y después en el de las
    conversiones de abajo; se devuelve el primer problema."""
    for peldano in _ESCALERA:
        cuarentena = peldano(registro)
        if cuarentena is not None:
            return cuarentena

    # Las conversiones, en orden: cada una devuelve el valor o el motivo, nunca
    # lanza.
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
