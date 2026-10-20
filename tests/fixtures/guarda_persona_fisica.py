"""La guarda de persona física de las fixturas: una definición, un sitio.

**Un fichero versionado en git es persistencia**, y la restricción
vinculante del propietario es que **en git no entre ninguna persona
física, de ninguna de las dos fuentes**. Este módulo es lo único que decide
si un registro capturado de BDNS puede escribirse a `tests/fixtures/`.

La otra mitad de la restricción --*ni en ninguna capa, ni en la cruda*--
es **sólo de BDNS**, y conviene decirlo aquí porque desde 2026-09-16 ya no
es cierta del proyecto entero: el BOE no filtra en el borde y conserva a
todos sus adjudicatarios, autónomos incluidos, en `l0_documentos`
(`05-scope-rules.md`). **La mitad de git no se estrecha con ella**: la
decisión D7-7 extiende esta misma sustitución a las fixturas del BOE, así
que el criterio que aplica este fichero sigue siendo el más ancho de los
dos y no admite excepciones.

Vive en su propio módulo, y no dentro del script de captura ni dentro del
`test_*.py`, **porque lo usan los dos**: `capturar_unidad_5.py` lo aplica
antes de escribir y `test_poblaciones.py` sobre lo que quedó escrito. Dos
copias se comportarían igual hasta el día exacto en que divergieran, que es
el día en que se comitea a una persona; `TestUnaSolaGuarda` lo fija con un
test de identidad de objeto (`is`).

**`revisar` sólo lee `beneficiario`** (y `idPersona` para el corte 3). No
barre los demás campos. Es deliberado y es exactamente lo que el esquema
exige —las cuatro `CHECK ... NOT LIKE '%*%'` de
`migraciones/0007_l1_concesiones.sql` cubren `beneficiario_raw` y
`nif_beneficiario`, las dos derivadas de `beneficiario`— pero es **más
estrecho** que el barrido de todos los campos que se hizo al revisar la
captura, y conviene que quien lea esto lo sepa en vez de deducirlo. Hoy el
único `*` fuera de `beneficiario` en los tres ficheros es una cadena de
consulta de una URL pública en `urlBR`.

Sin dependencias fuera de la librería estándar y de `boe_agent`.

---

## Los tres cortes

**Corte 1 — máscara en cualquier posición.** BDNS enmascara con `*` el
nombre de una persona física. Se usa `contiene_mascara`, **no**
`es_mascara_inicial`: la primera versión usaba la segunda y dejaba pasar
`"<CIF válido> ***1234* <nombre>"`. Esa es la forma del Crítico C-1 ya
registrado en el proyecto: la `CHECK` de `0007` se ensanchó a cualquier
posición mientras el predicado que la alimentaba seguía mirando el
prefijo. Esta guarda tiene que rechazar **lo mismo que rechaza el
esquema**, o la fixtura rompería a quien la usara.

**Corte 2 — el NIF tiene forma de persona física.** No sólo DNI y NIE:
también **`K`, `L` y `M`**, que la AEAT asigna a personas físicas y que la
expresión de CIF del proyecto (`[A-HJ-NP-SUVW][0-9]{7}[0-9A-J]`) acepta
como si fueran organizaciones. Comprobado contra la AEAT (*Guía práctica
de cumplimentación del modelo censal 036*, anexo «Composición del NIF ·
Personas físicas»): *«L, para los españoles residentes en el extranjero;
K, para los españoles que, residiendo en España, sean menores de 14
años»*, y la `M` para extranjeros sin NIE.

Un `K`/`L`/`M` cuyo carácter de control cae fuera de `[0-9A-J]` no empareja
ninguna de las tres formas, así que `extraer_nif` devuelve `None` y el
registro **cae al corte 3**, cuyo valor por defecto es fabricar. Es decir:
los K/L/M están cubiertos por los dos cortes entre los dos, no hay ninguna
cuota que se escape por aquí.

**Corregido en la integración (I-3/I-4).** Aquí se decía que
`boe_agent.dominio.nif.tiene_forma_de_persona_fisica` «sólo empareja DNI y NIE» y
que el día que `src/` se ensanchara a K/L/M este corte «pasará a ser
redundante». Lo primero dejó de ser cierto al fusionarse las ramas: ese
predicado reconoce K/L/M desde la ronda de arreglo 1 de la tarea 1. **Y lo
segundo no llegó a cumplirse**: la absorción no es completa, y la parte que
queda es deliberada.

`boe_agent.dominio.nif` sigue al RGAT — el carácter de verificación de un K/L/M es
**alfabético** —, así que `K12345678` (control numérico) no tiene forma de
K/L/M para el predicado: es una cadena malformada que la expresión de CIF
acepta de buena fe. Este corte lo marca igual, por prefijo, y así tiene que
ser: la guarda decide **qué se comitea a git**, y ahí la regla es «en la
duda, persona» — un fichero en git es persistencia aparte, y la decisión O1
del propietario es sobre la base de datos, no sobre el repositorio
(`_constraints.md` 1). El predicado de `src/` responde sobre la *forma*; esta
guarda, sobre la *sospecha*, y es más ancha a propósito.

Lo fija `test_poblaciones.py::TestLaGuardaDeFixturasEsMasAnchaAProposito`,
para que la diferencia no vuelva a ser invisible. Los tests de abajo siguen
afirmando la *propiedad* («es sospechoso») y no *qué rama disparó*.

**Corte 3 — registros sin NIF español: por defecto, FABRICAR.**

Aquí vive el hallazgo fuera de guion de `_medido.md`: **29 de 29.413
organizaciones son personas físicas extranjeras que BDNS publica con
nombre y apellidos y SIN la máscara `*`**. Para `bdns.es_persona_fisica`
son organizaciones, porque no empiezan por `*`.

**La decisión no la toma ninguna heurística sobre el nombre.** Las dos
versiones anteriores lo intentaron y las dos perdieron la carrera: la
primera emparejaba subcadenas sobre un centenar de raíces y dejaba pasar
doce de trece nombres con forma de persona; la segunda exigía token
completo o prefijo de token y seguía dejando pasar tres formas —nombre de
pila compuesto contra el techo de tokens, dos apellidos distintos donde
uno empieza por una raíz (`SCHULE`, `CENTRO`, `GOVERN`, `BUREAU`), e
iniciales `E. V.` que el propio código unía en una sigla—. **Cada raíz que
se añade para cerrar un caso abre un apellido, y cada raíz que se quita
para no sobre-disparar abre un nombre de persona.** No se gana afinando.

La salida es la que este proyecto ya usa cuando una población es pequeña y
estable: **curar en vez de heurizar** (`03-entidades.md` lo argumenta con
esas palabras para `Q`/`V`). Y aquí encaja de verdad, que es lo que no
pasaba con `V`: la población sin NIF del día capturado son **31
entidades**, se leyeron **una a una**, y `ENTIDADES_SIN_NIF_REVISADAS` es
esa adjudicación escrita.

De modo que:

- un registro sin NIF cuyo `idPersona` **no** esté en la lista es una
  sospecha, **sin excepción y sin mirarle el nombre**;
- un `idPersona` de la lista sólo vale si el registro trae **exactamente el
  `beneficiario` que se adjudicó**, comprobado por huella. Si cambia una
  letra —porque BDNS puso otro beneficiario bajo ese `idPersona`, o porque
  alguien editó la fixtura— la adjudicación ya no describe lo que hay y
  vuelve a ser sospecha;
- la heurística léxica que queda (`tiene_forma_de_nombre_de_persona`) es
  **red de seguridad**: sólo puede **añadir** sospechas sobre entidades ya
  curadas, nunca conservar nada;
- y un registro **fabricado** —el que sustituye a una persona física, como
  manda la regla 1 de `_constraints.md`— tiene su **propia casilla**,
  `ENTIDADES_SIN_NIF_FABRICADAS`, porque no es ninguna de las dos cosas
  anteriores. Sin ella el procedimiento de recaptura no tenía salida verde
  más que mintiendo en la justificación; ver su docstring.

**Lo que la red de seguridad NO defiende, dicho para que nadie se apoye en
ella.** No defiende contra una **adjudicación equivocada**: si alguien cura
a una persona física, la red sólo la vería si su nombre repite un apellido
y tiene cuatro tokens largos o menos, y **la forma española corriente
—`APELLIDO1 NOMBRE APELLIDO2`, dos apellidos distintos— no repite ninguno**.
La defensa contra una adjudicación equivocada **es la revisión**, no el
código. Y eso pesa: en un día nuevo, el 100 % de los registros sin NIF pasa
por ese juicio.

**Y de paso, esto deja de emparejar nombres para decidir.** La clave es
`idPersona`, que es un identificador **de la fuente** — la misma clave
alternativa que el propietario eligió en `PLAN.md` §O2 para el cubo de no
atribuidos. La decisión 2 de `ingestion/00-decisions.md` prohíbe emparejar
nombres, y ahora esta guarda tampoco lo hace.
"""

from __future__ import annotations

import hashlib
import re
from typing import NamedTuple

from boe_agent.dominio.mascara import contiene_mascara
from boe_agent.dominio.nif import extraer_nif, tiene_forma_de_persona_fisica

#: Letras iniciales de NIF que la AEAT asigna a **personas físicas** y que
#: la expresión de CIF del proyecto acepta. Ver el corte 2.
PREFIJOS_NIF_PERSONA_FISICA = ("K", "L", "M")

#: **La adjudicación, escrita.** `idPersona -> (primer token, forma
#: jurídica observada)` para las 31 entidades sin NIF español de
#: `organizaciones_2025-11-20.json`, leídas una a una.
#:
#: Cada entrada es `(primer token, huella, forma jurídica observada)`:
#:
#: - el **primer token** es el identificador extranjero que BDNS publica.
#:   Ya está en la fixtura, es de una organización, y hace la entrada
#:   comprobable a ojo contra el fichero.
#: - la **huella** es `huella_beneficiario(beneficiario)`, y es lo que ancla
#:   la adjudicación **a la cadena exacta que se revisó**. Sin ella, la
#:   primera versión de esta lista anclaba sólo al `idPersona` y al token, y
#:   el nombre podía cambiar por debajo sin que nada lo notase: tres
#:   mutaciones que sustituían el nombre por uno con forma de persona
#:   -- manteniendo `idPersona` y token -- pasaban en verde. Una huella no
#:   es un nombre, así que pinchar la cadena exacta no persiste a nadie.
#: - la **forma jurídica** es la justificación: es lo que hace auditable la
#:   decisión sin escribir el nombre en ningún sitio.
#:
#: **Esta lista es de un día.** Quien capture otro día se encontrará todos
#: sus registros sin NIF marcados como sospecha, y eso es lo correcto: la
#: salida es adjudicarlos y ampliar la lista, o fabricarlos. Nunca bajar la
#: guarda.
#:
#: Reparto de formas sobre las 31: **19** `e.V.` alemanas (asociaciones de
#: emigrantes españoles), **5** centros de españoles en el exterior, **2**
#: fundaciones, y una de cada una de Ltd., asociación, órgano municipal,
#: empresa de servicios y oficina de ONG. La mayor se lleva **114 de los
#: 144** registros.
ENTIDADES_SIN_NIF_REVISADAS: dict[int, tuple[str, str, str]] = {
    6276670: ("000001045470", "5cb31ba5767169b6", "Ltd. (sociedad limitada irlandesa/británica)"),
    7635767: ("126/5774/1657", "b1a61144da9f6432", "e.V. (asociación registrada alemana)"),
    7635847: ("241/107/40294", "783fa722f8a12471", "e.V. (asociación registrada alemana)"),
    7635850: ("342/5926/0790", "1ad74dc57ba89dfe", "e.V. (asociación registrada alemana)"),
    7718842: ("17/402/03297", "af06b740fe82537a", "e.V. (asociación registrada alemana)"),
    7718868: ("351/5913/0515", "2bf701a38f9b03f1", "e.V. (asociación registrada alemana)"),
    7718959: ("17/442/09664", "b023492d66f223fa", "e.V. (asociación registrada alemana)"),
    7718960: ("88047/24505", "bd0ed2d9c83a9aa4", "e.V. (asociación registrada alemana)"),
    7718961: ("114/5876/4406", "a764fe3ba5871b17", "e.V. (asociación registrada alemana)"),
    7718962: ("35022/74398", "3fd832b1c08ff36b", "e.V. (asociación registrada alemana)"),
    8107999: ("206/5854/0343", "e22124dfea7b4a67", "e.V. (asociación registrada alemana)"),
    16232780: ("U800349X", "3a5f245ae41e9b21", "fundación"),
    17309772: ("59338/09171", "5b3943b19d7f8b3e", "e.V. (asociación registrada alemana)"),
    17309773: ("27/664/57263", "2c1f8d618995b084", "e.V. (asociación registrada alemana)"),
    17309774: ("61018/09653", "296577b347a2f6bd", "e.V. (asociación registrada alemana)"),
    17309776: ("60/142/01058", "930dd5e219dd9904", "e.V. (asociación registrada alemana)"),
    17594550: ("112/5741/2489", "b49da64b74cbae8f", "e.V. (asociación registrada alemana)"),
    17594551: ("206/5853/0190", "1bd6e7903663ef74", "e.V. (asociación registrada alemana)"),
    17594552: ("124/107/40727", "e6fa46965d222e5b", "e.V. (asociación registrada alemana)"),
    17594553: ("48149/290732", "2560e12340f837f5", "centro (asociación de españoles en el exterior)"),
    18406692: ("019002022115", "e2951fbeefa0aa37", "órgano municipal"),
    18930462: ("000800468660", "3509902bb8a72a1c", "centro (asociación de españoles en el exterior)"),
    19142306: ("001006953024", "bfee42cd2534e83e", "centro (asociación de españoles en el exterior)"),
    19387099: ("008000345862", "061a9636cf1eb887", "centro (asociación de españoles en el exterior)"),
    19834217: ("47/25073616", "7f0978aece648f3e", "e.V. (asociación registrada alemana)"),
    21282304: ("091975081001", "0efd49dc9213b5ec", "fundación"),
    21282886: ("000919133645", "0d79b1bd36c12830", "asociación"),
    21312559: ("27/662/53739", "fee67a4c198a7fe8", "e.V. (asociación registrada alemana)"),
    21363769: ("00P960605AV7", "f145820739b32ce9", "empresa de servicios"),
    21363830: ("000052124935", "21b23aab5548f9f7", "oficina (ONG)"),
    21549371: ("043003231108", "29ba834c65aa8989", "centro (asociación de españoles en el exterior)"),
}

#: **La tercera casilla: los registros fabricados.** `idPersona fabricado ->
#: (primer token fabricado, huella, qué sustituye)`.
#:
#: Existe porque sin ella **el procedimiento de recaptura del README no se
#: puede ejecutar**, y eso se descubrió corriéndolo entero: el corte 3
#: invirtió el valor por defecto a *fabricar*, pero el único mecanismo que
#: conservaba un registro sin NIF —`ENTIDADES_SIN_NIF_REVISADAS`— sólo
#: admite **entidades reales leídas una a una**. Un registro fabricado no
#: es ninguna de las dos cosas: no es una sospecha sin resolver, y no es
#: una entidad real revisada. Sin una casilla propia, las salidas eran
#: dejarlo en rojo para siempre, sacarlo del cubo de no atribuidos
#: —moviendo el numerador de la cuota, que es el criterio de aceptación de
#: la unidad— o **declarar una «forma jurídica observada» que nadie
#: observó**, es decir, mentir justo en el campo donde el mecanismo guarda
#: su justificación.
#:
#: La regla 1 de `_constraints.md` obliga a sustituir por un registro
#: fabricado a toda persona física que caiga en una fixtura. Esta lista es
#: lo que hace ejecutable esa obligación aquí.
#:
#: **Está vacía, y eso es una afirmación**: en las tres fixturas de la
#: unidad 5 no hubo que fabricar ningún registro. Que exista vacía es lo
#: que permite comprobar que el camino funciona **antes** de necesitarlo.
#:
#: Qué escribir en `qué sustituye`: la **forma** de lo que se fabricó, no
#: su contenido — «persona física extranjera sin máscara, identificador
#: numérico de 12 dígitos». Nunca un nombre.
ENTIDADES_SIN_NIF_FABRICADAS: dict[int, tuple[str, str, str]] = {}

#: Techo de tokens de la red de seguridad. Ver
#: `tiene_forma_de_nombre_de_persona`.
TECHO_TOKENS_NOMBRE = 4


def huella_beneficiario(beneficiario: str) -> str:
    """Huella de la cadena `beneficiario` exactamente como la publicó la
    fuente. Ancla una adjudicación a lo que de verdad se revisó.

    Es de una sola dirección a propósito: la lista curada tiene que poder
    decir «esto es lo que miré» **sin escribir el nombre en ningún sitio**,
    porque un fichero en git es persistencia. 16 hex bastan de sobra para
    detectar un cambio; esto no es un mecanismo de seguridad frente a nadie
    que quiera colar algo a mano, es un detector de deriva."""
    return hashlib.sha256(beneficiario.encode("utf-8")).hexdigest()[:16]


class Sospecha(NamedTuple):
    """Un registro que no se puede escribir sin fabricarlo antes.

    Lleva el `id` y el corte, **nunca el nombre**: si esto es una persona,
    ni el mensaje de un test ni un informe son sitio para su nombre."""

    id_registro: object
    corte: str


def tokens_largos(nombre: str) -> list[str]:
    """Los tokens de tres o más letras de `nombre`, en mayúsculas.

    **No une secuencias de tokens de una sola letra.** La versión anterior
    lo hacía, para que `E.V.` y `E. V` dieran las dos el token `EV` y una
    sigla de la lista los conservara — y el efecto colateral era que las
    iniciales de un nombre de persona (`... NOMBREA E. V.`) se convertían
    en una forma jurídica. Ese código existía sólo para conservar, y
    conservar es ahora trabajo de `ENTIDADES_SIN_NIF_REVISADAS`; al
    quitarlo, el agujero desaparece en vez de parchearse."""
    return [
        t
        for t in re.split(r"[^0-9A-Za-zÀ-ÖØ-öø-ÿ]+", nombre.upper())
        if len(t) >= 3
    ]


def tiene_forma_de_nombre_de_persona(nombre: str) -> bool:
    """`True` si `nombre` tiene la forma con que BDNS compone los nombres
    de persona física: `APELLIDO NOMBRE APELLIDO`, **con el apellido
    repetido** (`_medido.md`, «Hallazgo fuera de guion»).

    **Red de seguridad, no criterio.** Sólo puede añadir sospechas sobre
    entidades que la lista curada ya aprobó; ningún registro se conserva
    porque esto diga `False`. Su único trabajo es el caso en que BDNS
    cambie el beneficiario bajo un `idPersona` ya adjudicado hacia algo con
    forma de persona — y ni siquiera es la defensa principal contra eso,
    que es el anclaje al primer token.

    **Lo que deliberadamente NO cubre, y por qué da igual.** El techo de
    `TECHO_TOKENS_NOMBRE` deja fuera `APELLIDO NOMBREA NOMBREB NOMBREC
    APELLIDO` (nombre de pila compuesto), y la forma `APELLIDO1 NOMBRE
    APELLIDO2` no tiene token repetido, así que tampoco dispara. Las dos
    se colaban cuando la heurística decidía; hoy **no llegan a esta
    función**: su `idPersona` no está curado y el corte 3 ya las ha
    marcado. El techo existe porque tres de las 31 entidades curadas
    repiten un token largo (con 5, 6 y 9 tokens), y sin él la red de
    seguridad daría tres rojos falsos sobre organizaciones ya
    adjudicadas."""
    largos = tokens_largos(nombre)
    if not largos or len(largos) > TECHO_TOKENS_NOMBRE:
        return False
    return len(largos) != len(set(largos))


def nombre_sin_identificador(beneficiario: str) -> str:
    """Lo que queda de `beneficiario` tras el primer token, que en BDNS es
    siempre el identificador (NIF español o extranjero).

    Si algún día no lo fuera, esto se comería la primera palabra —que es
    donde vive la forma jurídica— y el registro acabaría en sospecha. Eso
    es un rojo, no un escape, y el README dice qué hacer con él: **mirar
    antes de fabricar**."""
    partes = beneficiario.split(maxsplit=1)
    return partes[1] if len(partes) > 1 else ""


def revisar(registros: list[dict]) -> list[Sospecha]:
    """Los tres cortes sobre `registros`. Devuelve las sospechas; una lista
    vacía es la única entrada que puede escribirse a git tal cual.

    Sólo mira `beneficiario` e `idPersona`; ver la nota del módulo."""
    sospechas: list[Sospecha] = []
    for registro in registros:
        beneficiario = registro.get("beneficiario")
        if not isinstance(beneficiario, str):
            sospechas.append(Sospecha(registro.get("id"), "beneficiario ilegible"))
            continue

        # Corte 1: máscara en CUALQUIER posición, igual que el esquema.
        if contiene_mascara(beneficiario):
            sospechas.append(Sospecha(registro.get("id"), "mascara"))
            continue

        nif = extraer_nif(beneficiario)
        if nif is not None:
            # Corte 2. Se afirma la propiedad, no la rama. Integración,
            # I-3: `boe_agent.dominio.nif` ya reconoce K/L/M, y la absorción que
            # este comentario prometía **no fue completa** -- la segunda
            # condición sigue siendo la única que atrapa un K/L/M con
            # carácter de verificación numérico (`K12345678`), que para el
            # RGAT no tiene forma de K/L/M. Es deliberado: aquí la regla es
            # "en la duda, persona". Ver la cabecera del módulo y
            # `test_poblaciones.py::TestLaGuardaDeFixturasEsMasAnchaAProposito`.
            if tiene_forma_de_persona_fisica(nif) or nif[0] in (
                PREFIJOS_NIF_PERSONA_FISICA
            ):
                sospechas.append(Sospecha(registro.get("id"), "nif de persona fisica"))
            continue

        # Corte 3: sin NIF español. Por defecto, FABRICAR. Tres casillas y
        # sólo tres: entidad real revisada, registro fabricado declarado, o
        # sospecha. Un registro sólo puede estar en una de las dos listas
        # -- `revisar_listas` lo comprueba.
        id_persona = registro.get("idPersona")
        # Sin `idPersona` ninguna lista lo adjudica, igual que hacía
        # `.get(None)` sobre unas listas con claves enteras.
        fabricado = (
            None if id_persona is None else ENTIDADES_SIN_NIF_FABRICADAS.get(id_persona)
        )
        adjudicada = fabricado or (
            None if id_persona is None else ENTIDADES_SIN_NIF_REVISADAS.get(id_persona)
        )
        if adjudicada is None:
            sospechas.append(Sospecha(registro.get("id"), "sin revisar"))
            continue
        token_adjudicado, huella_adjudicada, _justificacion = adjudicada
        # `split()[:1]` y no `split()[0]`: sobre un `beneficiario` vacío o
        # de sólo espacios, el segundo lanza `IndexError` -- exactamente el
        # que `boe_agent.dominio.nif.extraer_nif` documenta haber dejado de lanzar a
        # propósito, "un detalle de `.split()`, no una decisión de dominio".
        # Reintroducirlo aquí era peor que allí: sube por encima de
        # `capturar_unidad_5._guarda`, se lleva el mensaje "NO BAJES LA
        # GUARDA" y aborta el barrido, de modo que **un solo registro
        # degenerado ocultaba todas las demás sospechas**.
        if (
            beneficiario.split()[:1] != [token_adjudicado]
            or huella_beneficiario(beneficiario) != huella_adjudicada
        ):
            sospechas.append(Sospecha(registro.get("id"), "cambio de beneficiario"))
            continue
        if fabricado is not None:
            # Un registro fabricado y declarado no pasa por la red de
            # seguridad: su nombre es inventado a propósito y puede tener
            # cualquier forma.
            continue
        # Red de seguridad: sólo puede añadir.
        if tiene_forma_de_nombre_de_persona(nombre_sin_identificador(beneficiario)):
            sospechas.append(Sospecha(registro.get("id"), "forma de nombre"))
    return sospechas


def revisar_listas() -> list[str]:
    """Problemas de las dos listas entre sí, con independencia de cualquier
    fixtura. Una lista vacía es lo correcto.

    Un mismo `idPersona` en las dos casillas significaría que alguien
    declaró la misma entidad como real-revisada y como fabricada, y
    `revisar` daría prioridad a una de las dos en silencio."""
    problemas = []
    for id_persona in set(ENTIDADES_SIN_NIF_REVISADAS) & set(
        ENTIDADES_SIN_NIF_FABRICADAS
    ):
        problemas.append(f"idPersona {id_persona} está en las dos listas")
    for nombre, lista in (
        ("REVISADAS", ENTIDADES_SIN_NIF_REVISADAS),
        ("FABRICADAS", ENTIDADES_SIN_NIF_FABRICADAS),
    ):
        for id_persona, (token, huella, justificacion) in lista.items():
            if not token.strip() or not justificacion.strip():
                problemas.append(
                    f"{nombre}[{id_persona}] tiene un campo vacío"
                )
            if len(huella) != 16:
                problemas.append(f"{nombre}[{id_persona}] no trae una huella")
    return problemas
