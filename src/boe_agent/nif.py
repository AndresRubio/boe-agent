"""La única definición de NIF español del proyecto: **seis** expresiones
públicas -- las tres formas que la fuente publica como NIF
(`DNI`/`NIE`/`CIF`) y las tres de persona física que el RGAT reserva
fuera de ellas (`K`/`L`/`M`) --, la extracción del prefijo de
`beneficiario` (`extraer_nif`), las **diecisiete** letras de forma
jurídica de la Orden EHA/451/2008 (`LETRAS_DE_PERSONA_JURIDICA`) y
**tres** funciones derivadas: las dos objetivas que
`docs/superpowers/specs/postproceso/01-derivadas.md` pide sobre un NIF ya
extraído (`forma_juridica`, `es_ute`) más el predicado
`tiene_forma_de_persona_fisica`, que no es una derivada de esa spec.

*(Este titular describía el módulo de antes de la ronda de arreglo 1 --
"las tres formas ... y las dos derivadas" -- y era la primera frase que
leía quien abría el fichero. Corregido en la integración.)*

**Por qué existe este módulo, y por qué ahora.** Hasta la unidad 5 esta
lógica vivía una sola vez, en `parseo/concesiones.py`
(`_DNI`/`_NIE`/`_CIF` y `_extraer_nif`), y nadie más la consumía. Esta
unidad va a necesitar la misma lógica en la proyección de entidades -- y
ahí es exactamente donde nacen las copias: este proyecto ya pagó ese
precio una vez con `boe_agent.mascara`, que existe porque el mismo
predicado (qué es una máscara de BDNS) llegó a estar escrito tres veces
en tres sitios, y una CHECK de la migración se ensanchó sin que el
predicado de Python se moviera con ella (ver el docstring de
`boe_agent.mascara` para el relato completo). Se consolida aquí **antes**
de que exista la segunda copia, siguiendo el mismo patrón: un módulo sin
dependencias fuera de la librería estándar, importado -- nunca
reescrito -- por cada llamante, y `tests/test_nif.py` comprueba, con un
test de identidad de objeto (`is`), que sigue siendo así.

**Qué NO decide este módulo.** Ni excepción, ni cuarentena, ni base de
datos, ni "qué hacer" con un NIF que tiene forma de persona física --
`tiene_forma_de_persona_fisica` es sólo el predicado; la decisión de qué
hacer con un `True` es de quien llama, en otra tarea de esta unidad (PLAN,
decisión D7). **Corregido 2026-09-13** (ronda de arreglo 1, ver la "Nota
de contexto" de `revision-tarea-1.md`): la versión original de este
párrafo decía que esa decisión era "lanzar, como `PersonaFisicaEnL1`" --
esa era la posición de D7 antes de la decisión O1 del propietario
(`PLAN.md`, `_constraints.md`, Global Constraint 1), que la rebajó de
aborto a **cifra contada y publicada**: BDNS publica personas físicas
extranjeras sin máscara, y esconder esa cifra perdería el rastro del
dinero. Este módulo no decide cuál de las dos posturas aplica -- sólo hay
que evitar que su docstring afirme la que ya no es cierta.

Tampoco decide `tipo_entidad` -- el mapeo de prefijo a
"empresa"/"administración"/etc. es `postproceso/03-entidades.md`, con su
propia lista curada publicada como dato, y el PLAN de esta unidad decidió
explícitamente no crearlo todavía (decisión D2: ningún camino de código
de esta unidad podría rellenarlo).

Sin dependencias fuera de la librería estándar, por el mismo motivo que
`boe_agent.canonico` y `boe_agent.mascara`: lo necesita
`parseo/concesiones.py`, que es un parser puro y no debe arrastrar
`httpx`/`boe_agent.http` ni `psycopg`
(`tests/test_parseo_concesiones.py::TestPurezaEstructural`).
"""

from __future__ import annotations

import re

#: Las tres formas de NIF español que `beneficiario` puede traer como
#: prefijo (`docs/superpowers/specs/ingestion/05-scope-rules.md`; visto en
#: la fuente como `"J44511038 AGROGANADERIA..."`). **No se valida la
#: letra/dígito de control** -- decisión tomada y razonada desde que esta
#: lógica vivía en `parseo/concesiones.py`, conservada aquí sin cambios:
#: un NIF mal calculado sigue siendo la clave que publicó la fuente, y
#: rechazarlo perdería el gasto.
#:
#: **El ancla final es `\Z` y no `$`, y no es un detalle de estilo**
#: (integración, I-2/I-7). En Python `$` empareja al final de la cadena
#: **o justo antes de un salto de línea final**; el `$` de POSIX que usa
#: el operador `~` de PostgreSQL, no. Con `$`, `boe_agent.nif` aceptaba
#: `'Q2866001G\n'` y `entidad_nif_es_una_forma_publicada` lo rechazaba:
#: el espejo en Python de una CHECK discrepando de la CHECK real, que es
#: la forma exacta del peor Crítico de la unidad 4. `\Z` empareja sólo al
#: final de la cadena, igual que el `$` de POSIX.
#:
#: Los tres literales de abajo se comparan CARÁCTER A CARÁCTER contra
#: `entidad_nif_es_una_forma_publicada` en `migraciones/0008_entidades.sql`
#: (`tests/test_nif.py::TestElPatronDeLaMigracionNoSeMueveSinElCodigo`),
#: así que tocar uno obliga a tocar el otro en el mismo commit.
DNI = re.compile(r"^[0-9]{8}[A-Z]\Z")
NIE = re.compile(r"^[XYZ][0-9]{7}[A-Z]\Z")
CIF = re.compile(r"^[A-HJ-NP-SUVW][0-9]{7}[0-9A-J]\Z")

#: Ronda de arreglo 1, M-2. La clase de caracteres de `CIF`, arriba
#: (`[A-HJ-NP-SUVW]`), incluye el rango `J-N` -- es decir, incluye `K`,
#: `L` y `M` -- así que `extraer_nif` puede aceptar de buena fe, como si
#: fuera un CIF, un NIF que en realidad tiene una de estas tres formas de
#: **persona física** que la normativa española reserva fuera de DNI/NIE:
#:
#: - `K` -- españoles que, residiendo en España, son menores de 14 años.
#: - `L` -- españoles residentes en el extranjero (sin DNI).
#: - `M` -- extranjeros sin NIE (no obligados a tenerlo, o pendientes de
#:   obtenerlo).
#:
#: Fuente citable, consultada 2026-09-13: Agencia Tributaria, sede
#: electrónica, "Composición del NIF: personas físicas"
#: (https://sede.agenciatributaria.gob.es/Sede/ayuda/manuales-videos-folletos/manuales-practicos/guia-practica-cumplimentacion-modelo-censal-036/anexos/anexo-01-solicitud-nif-documentacion-aportar/informacion-sobre-numero-identificacion-fiscal/composicion-nif/personas-fisicas.html),
#: que cita textualmente el Real Decreto 1065/2007 (Reglamento General de
#: las actuaciones y los procedimientos de gestión e inspección
#: tributaria -- RGAT), artículo 19.2 para `K`/`L` y artículo 20.2 para
#: `M`. El cuerpo de las tres es "siete caracteres alfanuméricos" -- no
#: sólo dígitos, a diferencia de `NIE` -- más un carácter de verificación
#: alfabético; por eso no son un alias de `NIE` con otra letra inicial y
#: tienen su propia clase de caracteres, más amplia, en vez de reutilizar
#: la de `NIE`.
#:
#: Estas tres constantes **no** se usan en `extraer_nif`: la ronda de
#: arreglo 1 no cambió qué acepta la extracción, sólo corrigió
#: `tiene_forma_de_persona_fisica` para que reconozca un NIF con esta
#: forma cuando `extraer_nif` sí consigue extraerlo. El hueco que queda
#: abierto a propósito: un K/L/M cuyo carácter de verificación cae fuera
#: de `[0-9A-J]`, o cuyo cuerpo lleva una letra, no lo extrae
#: `extraer_nif`.
#:
#: **El tamaño de ese hueco, con su denominador y el nombre de su
#: población** (integración, I-5; `_constraints.md` 6 lo exige y aquí ya
#: costó una cifra mal atribuida). Son **dos poblaciones distintas** y
#: dan dos números que se diferencian en cuatro órdenes de magnitud:
#:
#: - población «K/L/M **de cuerpo numérico**» -- prefijo + 7 dígitos +
#:   carácter de verificación alfabético: `extraer_nif` extrae el
#:   **39,13 %** (9 de las 23 letras del alfabeto de control del RGAT,
#:   `TRWAGMYFPDXBNJZSQVHLCKE`, caen en el `[0-9A-J]` que exige `CIF`;
#:   la `I` no está en ese alfabeto) y **no** extrae el 60,87 %;
#: - población «K/L/M **bien formados según el RGAT**» -- cuerpo de
#:   siete caracteres **alfanuméricos**, que es lo que dice la norma:
#:   `extraer_nif` extrae el **0,005 %** y no extrae el 99,995 %, porque
#:   `CIF` exige que los siete sean dígitos ((10/36)^7 sobre un cuerpo
#:   uniforme).
#:
#: La cifra que los informes de esta unidad citaron primero fue
#: «~60,87 % de los K/L/M **bien formados**»: el número de la primera
#: población con el nombre de la segunda, y el error iba hacia
#: **subestimar** el hueco.
#:
#: **Y el hueco pierde menos de lo que parece**, por una razón que
#: conviene tener escrita: un K/L/M que `extraer_nif` no extrae da
#: `nif_beneficiario = None` y cae al cubo de no atribuidos, que es un
#: entregable con su denominador. No se pierde en silencio como
#: organización. El fallo peligroso -- una persona física contada como
#: organización -- sólo podía ocurrir por el camino que sí llega, y ése
#: lo cierra ahora `forma_juridica`, que devuelve `None` para cualquier
#: inicial fuera de las diecisiete letras de la Orden (ver
#: `LETRAS_DE_PERSONA_JURIDICA`, abajo).
#: Ancla `\Z` por el mismo motivo que `DNI`/`NIE`/`CIF`, arriba: estas
#: tres no están en ninguna CHECK, pero son públicas y un ancla distinta
#: entre patrones hermanos es la costura de la que nace la siguiente
#: divergencia.
K = re.compile(r"^K[0-9A-Z]{7}[A-Z]\Z")
L = re.compile(r"^L[0-9A-Z]{7}[A-Z]\Z")
M = re.compile(r"^M[0-9A-Z]{7}[A-Z]\Z")

#: Las diecisiete letras iniciales que la **Orden EHA/451/2008, arts. 2-5**
#: asigna a personas jurídicas y entidades sin personalidad: los arts. 2-3
#: dan `A B C D E F G H J P Q R S U V` a las entidades españolas y los
#: arts. 4-5 añaden `N` (entidad extranjera) y `W` (establecimiento
#: permanente de entidad no residente). Verificadas contra el texto
#: consolidado de la Orden en el BOE (`BOE-A-2008-3580`). `K`, `L` y `M`
#: **no aparecen en ninguna parte de la Orden** -- son del RGAT y son de
#: personas físicas, ver el bloque de arriba.
#:
#: **Esto NO es una lista curada de las que la decisión D2 del PLAN
#: rechaza.** Aquélla es una lista de ENTIDADES, con criterio y
#: mantenimiento; ésta es una tabla publicada en una Orden ministerial,
#: que cambia cuando cambie la Orden y no antes.
#:
#: **Y es la ÚNICA copia** (integración, I-1). La misma verdad estaba
#: escrita dos veces -- aquí en Python, como `nif[0]` incondicional, y en
#: `migraciones/0008_entidades.sql` como columna generada que devuelve
#: NULL fuera de estas diecisiete -- y las dos copias **ya discrepaban**:
#: `forma_juridica("K1234567A")` daba `"K"` en Python y NULL en la base.
#: No era cosmético. La población que la decisión O1.3 del propietario
#: manda contar es `nif IS NOT NULL AND forma_juridica IS NULL`; con la
#: versión de Python esa población era vacía **por construcción**, así
#: que cualquier cifra calculada por ese lado habría publicado un cero
#: donde hay gente.
#:
#: La copia de SQL no puede desaparecer -- una columna generada no puede
#: llamar a Python --, así que se ata igual que los patrones de NIF y que
#: `boe_agent.mascara`: **un test de texto** contra la migración,
#: `tests/test_nif.py::TestElPatronDeLaMigracionNoSeMueveSinElCodigo::
#: test_las_diecisiete_letras_de_la_orden_se_escriben_una_sola_vez`.
#:
#: (Revisión de rama, M-5, corregido 2026-09-13: hasta hoy este puntero
#: decía, como si fuera una **clase**,
#: `TestLasDiecisieteLetrasDeLaOrdenSeEscribenUnaSolaVez`. Ese
#: identificador no resuelve -- «no tests collected» --, así que quien
#: fuera a comprobar la atadura concluía que no existe. Es un **método**
#: de `TestElPatronDeLaMigracionNoSeMueveSinElCodigo`. La atadura sí
#: existe: `tests/test_nif.py:504`.)
#:
#: Tiene que ser de texto y no de comportamiento, porque *un test de
#: comportamiento no puede detectar una duplicación*: dos copias se
#: comportan igual hasta el día exacto en que divergen -- sólo que aquí
#: ese día ya había llegado.
LETRAS_DE_PERSONA_JURIDICA = frozenset("ABCDEFGHJNPQRSUVW")


def extraer_nif(beneficiario: str) -> str | None:
    """El primer token de `beneficiario`, en mayúsculas, si empareja
    alguna de las tres formas de NIF español; `None` si no hay
    coincidencia. No valida el dígito de control -- ver el docstring de
    `DNI`/`NIE`/`CIF`.

    **La única decisión de comportamiento de esta tarea** (todo lo demás
    es mudanza literal de `parseo/concesiones.py::_extraer_nif`): esa
    función privada hacía `beneficiario.split()[0]`, que lanza
    `IndexError` sobre una cadena vacía o de sólo espacios. Hasta ahora
    eso era seguro porque `parsear` ya rechaza ese valor
    (`INVARIANTE_VALOR_FUERA_DE_RANGO`) antes de llamar aquí; al hacerse
    pública, esta función deja de estar protegida por ese llamante
    concreto en particular. Se elige tratar "ningún token que mirar"
    igual que "un token que no empareja ninguna forma": las dos son,
    igualmente, ausencia de NIF reconocible, y la función ya tenía una
    rama para eso -- `None` -- en vez de dejar escapar un `IndexError` que
    es un detalle de `.split()`, no una decisión de dominio, o inventar
    una excepción nueva que ningún llamante pide."""
    if not beneficiario.strip():
        return None
    primer_token = beneficiario.split()[0].upper()
    if DNI.match(primer_token) or NIE.match(primer_token) or CIF.match(primer_token):
        return primer_token
    return None


def _normalizado_no_vacio(nif: str) -> str:
    """Precondición común a `forma_juridica` y
    `tiene_forma_de_persona_fisica` (ronda de arreglo 1, m-3 y m-4).

    **Normaliza** (`.strip().upper()`): `extraer_nif` ya publica sus NIF
    así, pero estas dos funciones documentan su contrato como "un NIF ya
    extraído" sin comprobarlo -- medido, sin esta guarda, que
    `forma_juridica("u40262008")` daba `"u"` (ni siquiera `es_ute` lo veía
    como UTE) y que un NIE en minúsculas o con un espacio delante no
    contaba como persona física. El riesgo real es un llamante futuro que
    pase el prefijo crudo de `beneficiario` en vez de la salida de
    `extraer_nif` -- que es exactamente lo que haría una proyección de
    entidades que leyera `beneficiario` en lugar de `nif_beneficiario`.

    **Exige no vacío**: a diferencia de `extraer_nif`, que sí puede
    recibir cualquier `beneficiario` crudo y responde `None` cuando no hay
    NIF que extraer, `forma_juridica`/`tiene_forma_de_persona_fisica`
    asumen un NIF **ya extraído** -- y un NIF ya extraído nunca es vacío
    (`extraer_nif` nunca devuelve `""`). Antes de esta guarda, `""` hacía
    que `forma_juridica` lanzara `IndexError` (un detalle de `nif[0]`, no
    una decisión de dominio) y que `tiene_forma_de_persona_fisica`
    devolviera `False` en silencio -- la respuesta tranquilizadora, que es
    la peor que puede dar un predicado que vigila algo. Las dos funciones
    ahora están de acuerdo: `ValueError`, con un mensaje que dice qué
    pasó."""
    nif = nif.strip().upper()
    if not nif:
        raise ValueError("nif no puede ser una cadena vacía o de sólo espacios")
    return nif


def forma_juridica(nif: str) -> str | None:
    """La letra inicial de `nif` **cuando es una de las diecisiete que la
    Orden EHA/451/2008 asigna a personas jurídicas y entidades sin
    personalidad** (`LETRAS_DE_PERSONA_JURIDICA`), y `None` en cualquier
    otro caso. Sigue siendo **objetiva, sin interpretación**
    (`docs/superpowers/specs/postproceso/01-derivadas.md`, enmendado por
    la integración de esta unidad): no hay mapeo ninguno -- eso es
    `tipo_entidad`, explícitamente fuera del alcance de esta unidad (PLAN,
    decisión D2) --, sólo la letra publicada o nada. Normaliza
    (`.strip().upper()`) y exige que `nif` no esté vacío -- ver
    `_normalizado_no_vacio`.

    **`None` es el NULL de la columna generada, deliberadamente**
    (integración, I-1). `migraciones/0008_entidades.sql` define
    `entidad.forma_juridica` exactamente así, y esta función **era la
    otra copia de esa misma verdad, discrepando ya**: devolvía `nif[0]`
    sin condición, o sea `"1"` para un DNI (un dígito presentado como
    forma jurídica) y `"K"` para un `K1234567A` (un marcador de persona
    física presentado como forma jurídica).

    **Por qué no es cosmético.** La decisión O1.3 del propietario manda
    contar y publicar las personas físicas que la fuente publica, y la
    población que hay que contar es `nif IS NOT NULL AND forma_juridica
    IS NULL`. Con la versión anterior, esa población era vacía **por
    construcción** por el lado de Python, así que cualquier cuota
    calculada por aquí habría publicado un cero donde hay gente. Ahora
    las dos caras del proyecto -- la consulta SQL y el cálculo en Python
    -- responden lo mismo.

    **Corrección del aviso, ronda de arreglo 1, m-6 (integración, I-1).**
    La versión anterior de este docstring avisaba de que *"una `CHECK
    (forma_juridica ~ '^[A-Z]$')` sería incompatible con este contrato"*.
    **Nadie escribió esa CHECK**: el aviso nombraba un peligro que no
    existe y callaba el que sí -- `0008` puso una columna **generada** con
    un `CASE ... END` que devuelve NULL, y contra eso el contrato
    incondicional no chocaba de forma ruidosa, chocaba en silencio, que es
    peor. El acople real, hoy: las diecisiete letras están escritas aquí y
    en `0008`, y `tests/test_nif.py::
    TestElPatronDeLaMigracionNoSeMueveSinElCodigo::
    test_las_diecisiete_letras_de_la_orden_se_escriben_una_sola_vez`
    compara las dos copias como texto. Tocar una obliga a tocar la otra en el mismo
    commit -- y mientras `0008` no esté aplicada eso es una línea más;
    aplicada, es un `0009`.

    (Revisión de rama, M-5, corregido 2026-09-13: el identificador citado
    arriba decía `TestLasDiecisieteLetrasDeLaOrdenSeEscribenUnaSolaVez`
    como si fuera una clase, y así no resuelve. Es un método de
    `TestElPatronDeLaMigracionNoSeMueveSinElCodigo`.)"""
    nif = _normalizado_no_vacio(nif)
    inicial = nif[0]
    return inicial if inicial in LETRAS_DE_PERSONA_JURIDICA else None


def es_ute(nif: str) -> bool:
    """`True` si `forma_juridica(nif)` es `"U"` -- el prefijo de las
    Uniones Temporales de Empresas, que sí reciben subvenciones (medido en
    `_medido.md`, Q3) y no se descomponen nunca
    (`docs/superpowers/specs/storage/03-entidades.md`). Hereda de
    `forma_juridica` la normalización y la excepción sobre cadena vacía --
    ver `_normalizado_no_vacio`.

    **Sigue coincidiendo con `entidad.es_ute` sobre todo NIF no nulo**
    (integración, I-1). La columna generada es `left(nif, 1) = 'U'`, y
    `U` está entre las diecisiete, así que estrechar `forma_juridica` no
    mueve este predicado: para una persona física las dos dan `false`
    -- `None == "U"` es `False` --, que es la decisión que la ronda 2 de
    la tarea 2 tomó y razonó (NULL se reserva para "no hay dato", y una
    persona física **no es** una UTE: eso es conocimiento, no ausencia).
    Lo que esta función no puede representar es el tercer caso de la
    columna, `nif IS NULL -> NULL`, porque aquí no hay NIF nulo que
    recibir: `_normalizado_no_vacio` lo rechaza antes."""
    return forma_juridica(nif) == "U"


def tiene_forma_de_persona_fisica(nif: str) -> bool:
    """`True` si `nif` tiene forma de persona física: DNI, NIE, o uno de
    los tres prefijos adicionales que la normativa española reserva a
    personas físicas -- `K`, `L`, `M` (ver su cita completa junto a esas
    constantes, arriba). Normaliza (`.strip().upper()`) y exige que `nif`
    no esté vacío -- ver `_normalizado_no_vacio`.

    **Corregido, ronda de arreglo 1, M-2.** La versión anterior de este
    docstring decía "las dos formas de persona física" (sólo DNI/NIE), y
    era falsa: dejaba fuera K/L/M, que la clase de caracteres de `CIF`
    (`[A-HJ-NP-SUVW]`, que incluye el rango `J-N`) acepta de buena fe como
    si fueran un CIF -- `extraer_nif` extraía esos NIF igual, y este
    predicado respondía `False` sobre una persona física real. Medido: **0
    NIF con prefijo K/L/M sobre las 29.215 organizaciones con NIF de la
    muestra de doce días** (`_medido.md`,
    `barrido_agregados.json::por_prefijo`: diecisiete entradas, `A B C D E
    F G H J N P Q R S U V W`, cuyos `registros` suman exactamente 29.215, y
    ninguna es `K`, `L` ni `M`), y **0 sobre las 291 organizaciones del
    fixture**. **No he encontrado ninguno**, que no es lo mismo que *no
    existe ninguno*.

    (Revisión de rama, M-10, corregido 2026-09-13. Este párrafo decía que
    *"ninguna medición de este proyecto ha buscado K/L/M específicamente
    todavía"* y citaba sólo las dos poblaciones más pequeñas disponibles
    -- 291 organizaciones del fixture y la tabla de 726 beneficiarios de
    `storage/03-entidades.md`. Era falso en el mismo commit:
    `migraciones/0008_entidades.sql` ya afirmaba la exposición sobre
    29.215, y es correcta. El error iba hacia **infravalorar** la
    evidencia -- el sentido menos peligroso --, pero dejaba al lector
    creyendo que la exposición sólo se conoce sobre 291 y 726, y lo
    afirmaba el módulo que posee el tema.)

    Sólo el predicado: qué hacer con un `True` -- hoy, contarlo como cifra
    publicada, por la decisión O1 del propietario (`_constraints.md`,
    Global Constraint 1, corregida 2026-09-13; ya no "lanzar en crudo",
    que era la posición original de D7) -- es de quien llama, no de este
    módulo. `extraer_nif` acepta las tres formas originales a propósito
    (unidad 4), así que este predicado tiene que poder decir que sí sobre
    cualquier NIF que la propia extracción ya aceptó de buena fe."""
    nif = _normalizado_no_vacio(nif)
    return bool(DNI.match(nif) or NIE.match(nif) or K.match(nif) or L.match(nif) or M.match(nif))
