"""La única definición de NIF español del proyecto: **seis** expresiones
públicas --las tres formas que la fuente publica como NIF (`DNI`/`NIE`/`CIF`) y
las tres de persona física que el RGAT reserva fuera de ellas (`K`/`L`/`M`)--,
la extracción del prefijo de `beneficiario` (`extraer_nif`), las **diecisiete**
letras de forma jurídica de la Orden EHA/451/2008
(`LETRAS_DE_PERSONA_JURIDICA`) y **tres** derivadas: las dos objetivas que pide
`docs/superpowers/specs/postproceso/01-derivadas.md` sobre un NIF ya extraído
(`forma_juridica`, `es_ute`) más el predicado `tiene_forma_de_persona_fisica`,
que no es una derivada de esa spec.

Hasta la unidad 5 esta lógica vivía sólo en `parseo/concesiones.py`. Se
consolidó aquí **antes** de que naciera la segunda copia, que es el precio que
este proyecto ya pagó una vez con `dominio/mascara.py` (ver su docstring);
`tests/dominio/test_nif.py` lo ata con un test de identidad de objeto.

**Qué NO decide este módulo**: ni excepción, ni cuarentena, ni base de datos, ni
qué hacer con un NIF que tiene forma de persona física -- hoy, contarlo y
publicarlo (decisión O1 del propietario, `_constraints.md`, Global Constraint
1). Tampoco `tipo_entidad`: el mapeo de prefijo a "empresa"/"administración" es
`postproceso/03-entidades.md`, y el PLAN de la unidad lo dejó fuera (D2).

Sin dependencias fuera de la librería estándar, como todo `dominio/`.
"""

from __future__ import annotations

import re

#: Las tres formas de NIF español que `beneficiario` puede traer como prefijo
#: (`ingestion/05-scope-rules.md`; visto como `"J44511038 AGROGANADERIA..."`).
#: **No se valida la letra/dígito de control**: un NIF mal calculado sigue
#: siendo la clave que publicó la fuente, y rechazarlo perdería el gasto.
#:
#: **El ancla final es `\Z` y no `$`, y no es estilo** (I-2/I-7). En Python `$`
#: empareja al final de la cadena **o justo antes de un salto de línea final**;
#: el `$` de POSIX que usa el operador `~` de PostgreSQL, no. Con `$`, este
#: módulo aceptaba `'Q2866001G\n'` y `entidad_nif_es_una_forma_publicada` lo
#: rechazaba: el espejo en Python de una CHECK discrepando de la CHECK real, la
#: forma exacta del peor Crítico de la unidad 4.
#:
#: Los tres literales se comparan carácter a carácter contra esa CHECK de
#: `migraciones/0008_entidades.sql`
#: (`tests/dominio/test_nif.py::TestElPatronDeLaMigracionNoSeMueveSinElCodigo`), así que
#: tocar uno obliga a tocar el otro en el mismo commit.
DNI = re.compile(r"^[0-9]{8}[A-Z]\Z")
NIE = re.compile(r"^[XYZ][0-9]{7}[A-Z]\Z")
CIF = re.compile(r"^[A-HJ-NP-SUVW][0-9]{7}[0-9A-J]\Z")

#: La clase de caracteres de `CIF` (`[A-HJ-NP-SUVW]`) incluye el rango `J-N`, o
#: sea `K`, `L` y `M`, así que `extraer_nif` puede aceptar de buena fe como CIF
#: un NIF que en realidad es de **persona física**:
#:
#: - `K` -- españoles residentes en España menores de 14 años.
#: - `L` -- españoles residentes en el extranjero (sin DNI).
#: - `M` -- extranjeros sin NIE.
#:
#: Fuente citable, consultada 2026-09-13: AEAT, sede electrónica, "Composición
#: del NIF: personas físicas" -- https://sede.agenciatributaria.gob.es/Sede/
#: ayuda/manuales-videos-folletos/manuales-practicos/guia-practica-cumplimentacion
#: -modelo-censal-036/anexos/anexo-01-solicitud-nif-documentacion-aportar/
#: informacion-sobre-numero-identificacion-fiscal/composicion-nif/
#: personas-fisicas.html -- que cita el RD 1065/2007 (RGAT) art. 19.2 para
#: `K`/`L` y art. 20.2 para `M`. El cuerpo de las tres es "siete caracteres
#: alfanuméricos" --no sólo dígitos, a diferencia de `NIE`--, por eso tienen
#: clase propia y no son un alias de `NIE` con otra inicial.
#:
#: Estas tres **no** se usan en `extraer_nif`: sólo alimentan
#: `tiene_forma_de_persona_fisica`. El hueco que queda abierto a propósito es un
#: K/L/M que `extraer_nif` no extrae, y **su tamaño depende de la población, con
#: cuatro órdenes de magnitud entre las dos** (I-5):
#:
#: - «K/L/M **de cuerpo numérico**» (prefijo + 7 dígitos + control alfabético):
#:   se extrae el **39,13 %** -- 9 de las 23 letras del alfabeto de control del
#:   RGAT (`TRWAGMYFPDXBNJZSQVHLCKE`) caen en el `[0-9A-J]` que exige `CIF`.
#: - «K/L/M **bien formados según el RGAT**» (cuerpo de siete alfanuméricos, que
#:   es lo que dice la norma): se extrae el **0,005 %** y no se extrae el
#:   99,995 %, porque `CIF` exige que los siete sean dígitos ((10/36)^7 sobre
#:   cuerpo uniforme).
#:
#: Los informes de la unidad citaron primero «~60,87 % de los K/L/M bien
#: formados»: el número de la primera población con el nombre de la segunda, y
#: el error iba hacia **subestimar** el hueco.
#:
#: **El hueco pierde menos de lo que parece**: un K/L/M no extraído da
#: `nif_beneficiario = None` y cae al cubo de no atribuidos, que es un
#: entregable con denominador -- no se pierde en silencio como organización. El
#: fallo peligroso (persona física contada como organización) sólo podía llegar
#: por el camino que sí extrae, y ése lo cierra `forma_juridica`.
#:
#: Ancla `\Z` por el mismo motivo que arriba: no están en ninguna CHECK, pero un
#: ancla distinta entre patrones hermanos es la costura de la siguiente
#: divergencia.
K = re.compile(r"^K[0-9A-Z]{7}[A-Z]\Z")
L = re.compile(r"^L[0-9A-Z]{7}[A-Z]\Z")
M = re.compile(r"^M[0-9A-Z]{7}[A-Z]\Z")

#: Las diecisiete letras iniciales que la **Orden EHA/451/2008, arts. 2-5**
#: asigna a personas jurídicas y entidades sin personalidad: los arts. 2-3 dan
#: `A B C D E F G H J P Q R S U V` a las españolas y los arts. 4-5 añaden `N`
#: (entidad extranjera) y `W` (establecimiento permanente de no residente).
#: Verificadas contra el texto consolidado en el BOE (`BOE-A-2008-3580`). `K`,
#: `L` y `M` no aparecen en la Orden: son del RGAT y de personas físicas.
#:
#: **No es la lista curada que la decisión D2 del PLAN rechaza**: aquélla es una
#: lista de ENTIDADES, con criterio y mantenimiento; ésta es una tabla publicada
#: en una Orden ministerial, que cambia cuando cambie la Orden.
#:
#: **Y es la ÚNICA copia en Python** (I-1). La misma verdad estaba escrita dos
#: veces --aquí como `nif[0]` incondicional, y en `0008` como columna generada
#: que devuelve NULL fuera de estas diecisiete-- y las dos **ya discrepaban**:
#: `forma_juridica("K1234567A")` daba `"K"` en Python y NULL en la base. No era
#: cosmético: la población que la decisión O1.3 manda contar es
#: `nif IS NOT NULL AND forma_juridica IS NULL`, que por el lado de Python era
#: vacía **por construcción** -- cualquier cifra calculada por ahí habría
#: publicado un cero donde hay gente.
#:
#: La copia de SQL no puede desaparecer (una columna generada no puede llamar a
#: Python), así que se ata con **un test de texto** contra la migración:
#: `tests/dominio/test_nif.py::TestElPatronDeLaMigracionNoSeMueveSinElCodigo::
#: test_las_diecisiete_letras_de_la_orden_se_escriben_una_sola_vez`
#: (`tests/dominio/test_nif.py:504`). Tiene que ser de texto y no de comportamiento
#: porque *un test de comportamiento no puede detectar una duplicación*: dos
#: copias se comportan igual hasta el día en que divergen -- y aquí ese día ya
#: había llegado.
LETRAS_DE_PERSONA_JURIDICA = frozenset("ABCDEFGHJNPQRSUVW")


def extraer_nif(beneficiario: str) -> str | None:
    """El primer token de `beneficiario`, en mayúsculas, si empareja alguna de
    las tres formas de NIF español; `None` si no. No valida el dígito de
    control -- ver el comentario de `DNI`/`NIE`/`CIF`.

    Una cadena vacía o de sólo espacios da `None`, no `IndexError`: "ningún
    token que mirar" y "un token que no empareja" son igualmente ausencia de
    NIF reconocible, y la función ya tenía esa rama. Mientras fue privada
    (`parseo/concesiones.py::_extraer_nif`) el `IndexError` era inalcanzable
    porque `parsear` rechazaba antes ese valor; al hacerse pública dejó de
    estar protegida por ese llamante.
    """
    if not beneficiario.strip():
        return None
    primer_token = beneficiario.split()[0].upper()
    if DNI.match(primer_token) or NIE.match(primer_token) or CIF.match(primer_token):
        return primer_token
    return None


def _normalizado_no_vacio(nif: str) -> str:
    """Precondición común a `forma_juridica` y `tiene_forma_de_persona_fisica`.

    **Normaliza** (`.strip().upper()`): las dos documentan su contrato como "un
    NIF ya extraído" sin comprobarlo, y sin esta guarda estaba medido que
    `forma_juridica("u40262008")` daba `"u"` --ni `es_ute` lo veía como UTE-- y
    que un NIE en minúsculas no contaba como persona física. El riesgo real es
    un llamante que pase el prefijo crudo de `beneficiario` en vez de la salida
    de `extraer_nif`.

    **Exige no vacío**: un NIF ya extraído nunca es `""`. Antes, `""` hacía que
    `forma_juridica` lanzara `IndexError` (detalle de `nif[0]`, no decisión de
    dominio) y que `tiene_forma_de_persona_fisica` devolviera `False` en
    silencio -- la respuesta tranquilizadora, la peor que puede dar un predicado
    que vigila algo. Ahora las dos lanzan `ValueError`.
    """
    nif = nif.strip().upper()
    if not nif:
        raise ValueError("nif no puede ser una cadena vacía o de sólo espacios")
    return nif


def forma_juridica(nif: str) -> str | None:
    """La letra inicial de `nif` cuando es una de las diecisiete de la Orden
    EHA/451/2008 (`LETRAS_DE_PERSONA_JURIDICA`), y `None` en cualquier otro
    caso. Objetiva, sin interpretación: la letra publicada o nada -- el mapeo es
    `tipo_entidad`, fuera de alcance (D2). Normaliza y exige no vacío, ver
    `_normalizado_no_vacio`.

    **`None` es el NULL de la columna generada, deliberadamente** (I-1).
    `migraciones/0008_entidades.sql` define `entidad.forma_juridica` así, y esta
    función era la otra copia de esa verdad, ya discrepando: devolvía `nif[0]`
    sin condición, o sea `"1"` para un DNI y `"K"` para un `K1234567A` -- un
    marcador de persona física presentado como forma jurídica. Con eso, la
    población de la decisión O1.3 (`nif IS NOT NULL AND forma_juridica IS NULL`)
    era vacía por construcción por el lado de Python.

    Las diecisiete letras están escritas aquí y en `0008`, y
    `test_las_diecisiete_letras_de_la_orden_se_escriben_una_sola_vez` compara
    las dos copias como texto: tocar una obliga a tocar la otra en el mismo
    commit -- y mientras `0008` no esté aplicada eso es una línea más; aplicada,
    es un `0009`.
    """
    nif = _normalizado_no_vacio(nif)
    inicial = nif[0]
    return inicial if inicial in LETRAS_DE_PERSONA_JURIDICA else None


def es_ute(nif: str) -> bool:
    """`True` si `forma_juridica(nif)` es `"U"` -- el prefijo de las Uniones
    Temporales de Empresas, que sí reciben subvenciones (`_medido.md`, Q3) y no
    se descomponen nunca (`storage/03-entidades.md`).

    **Coincide con `entidad.es_ute` sobre todo NIF no nulo** (I-1): la columna
    generada es `left(nif, 1) = 'U'` y `U` está entre las diecisiete, así que
    estrechar `forma_juridica` no mueve este predicado. Para una persona física
    las dos dan `False` (`None == "U"`), que es la decisión tomada: NULL se
    reserva para "no hay dato", y una persona física **no es** una UTE -- eso es
    conocimiento, no ausencia. El tercer caso de la columna
    (`nif IS NULL -> NULL`) no se puede representar aquí: `_normalizado_no_vacio`
    lo rechaza antes.
    """
    return forma_juridica(nif) == "U"


def tiene_forma_de_persona_fisica(nif: str) -> bool:
    """`True` si `nif` tiene forma de persona física: DNI, NIE, o uno de los
    tres prefijos que el RGAT reserva a personas físicas (`K`, `L`, `M`; cita
    completa junto a esas constantes). Normaliza y exige no vacío.

    K/L/M cuentan porque la clase de `CIF` los acepta de buena fe, y sin ellos
    este predicado respondía `False` sobre una persona física real que
    `extraer_nif` sí había extraído.

    Medido: **0 NIF con prefijo K/L/M sobre las 29.215 organizaciones con NIF de
    la muestra de doce días** (`_medido.md`, `barrido_agregados.json::
    por_prefijo`: diecisiete entradas, `A B C D E F G H J N P Q R S U V W`, cuyos
    `registros` suman exactamente 29.215) y **0 sobre las 291 del fixture**. No
    haber encontrado ninguno no es lo mismo que no exista ninguno.

    Sólo el predicado: qué hacer con un `True` --hoy, contarlo y publicarlo, por
    la decisión O1-- es de quien llama.
    """
    nif = _normalizado_no_vacio(nif)
    return bool(DNI.match(nif) or NIE.match(nif) or K.match(nif) or L.match(nif) or M.match(nif))
