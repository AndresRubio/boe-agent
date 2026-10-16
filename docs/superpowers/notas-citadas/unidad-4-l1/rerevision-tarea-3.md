# Cited excerpts — `unidad-4-l1/rerevision-tarea-3.md`

Source: `.superpowers/sdd/unidad-4-l1/rerevision-tarea-3.md`, ignored by git, last modified 2026-09-16.
Copied 2026-10-16: **only the passages tracked files cite**. Why these copies
exist, and how far to trust them: [`../README.md`](../README.md).

## N-1 (Important)

Cited by: `tests/parseo/test_concesiones.py:1594`, `tests/parseo/test_concesiones.py:1670`.

Source lines 476–523:

~~~~~text
### N-1 · **Important** · Residuo en la guarda de Q-1: tres campos siguen sin aislarse, y el motivo que da el report para uno de ellos es falso

**Fichero:** `tests/test_parseo_concesiones.py:1089-1138`
(`TestFilaHashDependeDeCadaCampoNormalizado`), cuyo docstring promete "un mutante por
campo".

Barrí las 22 omisiones de un solo campo del cálculo de `fila_hash`. Diecinueve se cazan.
**Tres sobreviven en verde:**

| campo omitido de `fila_hash` | tanda |
|---|---|
| `ayuda_equivalente` | **verde** |
| `ayuda_supera_importe` | **verde** |
| `instrumento_raw` | **verde** |

El mecanismo es enmascaramiento mutuo dentro del mismo caso de test:

- El mutante `("ayudaEquivalente", 2000.0)` parte de `importe=1000,0` / `ayuda=500,0`, así
  que **voltea también `ayuda_supera_importe`** (`False` → `True`; medido). Omitir
  `ayuda_equivalente` no se nota porque la bandera se mueve, y omitir la bandera no se
  nota porque `ayuda_equivalente` se mueve. Cada uno tapa al otro.
- El mutante `("instrumento", "GARANTÍA")` cambia a la vez `instrumento` (el id) e
  `instrumento_raw`, así que omitir sólo `instrumento_raw` no se nota. (`instrumento`
  solo sí se caza, por el test del índice desplazado.)

Los pares sí se cazan (omitir `ayuda_equivalente` **y** la bandera juntos → rojo; omitir
`instrumento` **e** `instrumento_raw` juntos → rojo), así que el agujero es exactamente
"un solo campo de esos tres deja de contribuir al hash".

**Lo que pesa no es el agujero, es el motivo que da el report.** La sección "Decisión
consciente, no una laguna" justifica no aislar `ayuda_supera_importe` diciendo que es una
función pura de importe y ayuda, *"ambos ya cubiertos independientemente en el hash"*.
Medido: **`ayuda_equivalente` no está cubierto independientemente** — sólo está cubierto
porque su mutante voltea la bandera que la frase da por redundante. Es una afirmación de
hecho sin medir, y en la disculpa de la única laguna que el report declara.

**Qué deja pasar:** que `fila_hash` deje de depender de `ayuda_equivalente` — la columna
**AUTORITATIVA** de dinero según `02-importes.md` y la propia migración — sin que nada se
entere. Es el modo de fallo de Q-1 sobre la columna que más importa: un arreglo del parser
que corrigiera la ayuda equivalente no produciría versión nueva.

**Arreglo, dos líneas.** Cambiar el valor del mutante de `ayudaEquivalente` de `2000.0` a
uno que **no** voltee la bandera — verificado que `800.0` mantiene
`ayuda_supera_importe = False` y aun así mueve `fila_hash` — y añadir un caso que mueva
sólo `instrumento_raw` (un texto que normalice al mismo id, p. ej. la misma descripción en
mayúsculas). Para `ayuda_supera_importe` aislado hace falta la misma técnica de
`monkeypatch` que ya se usa con `_extraer_nif`; si se prefiere no hacerlo, la decisión es
defendible, pero el motivo escrito tiene que ser el medido.
~~~~~

## N-3 (Important)

Cited by: `tests/parseo/test_concesiones.py:1202`, `tests/parseo/test_concesiones.py:1225`, `tests/parseo/test_concesiones.py:1231`, `PROGRESS.md:2023-2036`.

Source lines 565–607:

~~~~~text
### N-3 · **Important** · El arreglo de la ronda 3 cerró el lado `int` y dejó abierto el lado `text`, que es la misma corrupción

**Fichero:** `src/boe_agent/parseo/concesiones.py:212-223` y `518-541`.

La ronda 3 añadió `_CAMPOS_ENTEROS_OBLIGATORIOS` porque, en palabras del propio report,
*"un valor no entero entraba sin convertir en un `Concesion` tipado como `int`"*. Correcto
y cerrado (punto 3 arriba). Pero **la propiedad es idéntica para las nueve columnas de
texto y ahí sigue abierta**: no hay ningún `isinstance(..., str)` en ninguna parte.

Medido, un solo registro:

```
resultado: Concesion
  Concesion.cod_concesion       anotado str          -> valor int    12345
  Concesion.numero_convocatoria anotado str          -> valor int    999
  Concesion.convocatoria        anotado str          -> valor list   ['una', 'lista']
  Concesion.nivel1              anotado str          -> valor int    7
  Concesion.nivel2              anotado str | None   -> valor dict   {'a': 1}
  Concesion.url_br              anotado str | None   -> valor float  3.14
```

Una lista y un diccionario dentro de campos anotados `str`, en una fila que sale como
`Concesion` válida. Las nueve afectadas: `cod_concesion`, `numero_convocatoria`,
`convocatoria`, `nivel1` (obligatorias, `text NOT NULL`) y `descripcion_cooficial`,
`nivel2`, `nivel3`, `codigo_invente`, `url_br` (nullables, `text`).

Contra el criterio del coordinador esto es inequívoco: el valor **no es del tipo que
toca** y no se convierte → `INVARIANTE_TIPO`. Hoy no se clasifica en absoluto, se admite.

**Ningún test lo cubre.** El único caso de "campo de texto con valor no-str" en toda la
tanda es `test_beneficiario_de_tipo_incorrecto_es_tipo_invalido` — precisamente el único
campo de texto que sí tiene el chequeo.

**Qué deja pasar:** exactamente lo que la ronda 3 acaba de cerrar para tres campos,
multiplicado por nueve. Aguas abajo, la tarea 4 intentaría insertar un `int`, una `list` o
un `dict` en una columna `text`; según cómo adapte el parámetro el driver, o revienta con
un error de tipo en la capa equivocada, o escribe una representación que nadie eligió. La
diferencia con el caso `int` es sólo que aquel se descubrió y éste no.

**Arreglo simétrico al que ya existe:** un `_CAMPOS_TEXTO_OBLIGATORIOS` que además de
`== ""` compruebe `isinstance(valor, str)` → `INVARIANTE_TIPO`, y que `_o_none` haga lo
propio para las nullables (o que su llamante lo haga). Más la mutación que lo verifique,
igual que se hizo con el bucle de enteros.
~~~~~

## N-1 · CERRADO (rondas 4 y 5)

Cited by: `tests/parseo/test_concesiones.py:1594`, `tests/parseo/test_concesiones.py:1670`, `PROGRESS.md:2023-2036`.

Source lines 668–712:

~~~~~text
## N-1 · **CERRADO** · Barrido completo de los 22 campos: 22 rojos

Hice el barrido entero, un campo por ejecución, omitiendo cada uno del cálculo de
`fila_hash`. **22 de 22 en rojo** (en `43ac512` eran 19; los tres verdes eran
`ayuda_equivalente`, `ayuda_supera_importe` e `instrumento_raw`):

| campo omitido | tests rojos | quién lo caza |
|---|---|---|
| `id`, `cod_concesion`, `fecha_concesion`, `fecha_alta`, `id_persona`, `importe`, `id_convocatoria`, `numero_convocatoria`, `convocatoria`, `descripcion_cooficial`, `nivel2`, `nivel3`, `codigo_invente`, `url_br`, `tiene_proyecto` | 2 | su mutante + el payload |
| `nivel1` | 3 | dos mutantes + el payload |
| `nif_beneficiario` | 2 | el `monkeypatch` de `_extraer_nif` + el payload |
| `instrumento` | 2 | el índice desplazado + el payload |
| **`ayuda_equivalente`** (antes verde) | 2 | el mutante nuevo `800.0` + el payload |
| **`instrumento_raw`** (antes verde) | 2 | el mutante nuevo en mayúsculas + el payload |
| **`ayuda_supera_importe`** (antes verde) | **1** | **sólo el payload** |

Los dos mutantes nuevos hacen exactamente lo que dicen, verificado:

- `("ayudaEquivalente", 800.0)` en vez de `2000.0`: el rojo pasa a ser
  `test_cambiar_un_campo_del_crudo_mueve_fila_hash[ayudaEquivalente-800.0]`, y `800,0 >
  1000,0` sigue siendo `False`, igual que la base, así que ya **no voltea la bandera** y el
  rojo sólo puede venir de `ayuda_equivalente`. Se acabó el enmascaramiento.
- `("instrumento", "SUBVENCIÓN Y ENTREGA DINERARIA SIN CONTRAPRESTACIÓN")`: normaliza a la
  misma clave, el id no se mueve, y lo único que cambia es `instrumento_raw` — el rojo es
  ese caso.

### ¿`TestFilaHashCubreTodosLosValoresNormalizados` vigila de verdad, o sólo a sí misma?

**Vigila de verdad.** Cuatro mutaciones para separar las dos cosas:

| mutación | payload | resto | lectura |
|---|---|---|---|
| mismas 22 claves, **valores congelados** (`{clave: None}`) | pasa | **23 rojos** | el espía cubre claves; los mutantes cubren valores. Complementarios, no solapados |
| **una clave de más** en el payload | **rojo, y es el único** | — | única guarda contra un payload que crece (un intermedio que se cuela) |
| `fila_hash = content_hash` (la mutación de Q-1) | **rojo** (`len(payloads) == 2` falla) | los 3 de independencia | Q-1 sigue cazada por partida cuádruple |
| quitar `codigo_invente` de `Concesion` **y** de `valores` | **rojo** (`len(esperados) == 22` falla) | las dos ataduras con la migración + 2 más | el lado derecho **no** es autocomplaciente |

Esa última es la que contesta la pregunta. El lado izquierdo se mide ejecutando `parsear` y
espiando la llamada real a `paginas_redactadas.serializar_canonico`; el lado derecho sale de
`Concesion._fields`, que a su vez está atado a `CREATE TABLE concesion`. Si alguien toca
cualquier eslabón de "migración → `Concesion` → lo que se hashea", algo se pone rojo.
No es `X == X`.

Y la afirmación concreta que se me pidió comprobar — *"es el único que cae al omitir
`ayuda_supera_importe`"* — es **cierta**, medida en el barrido: un solo rojo, y es él.
~~~~~

## N-3 · CERRADO

Cited by: `tests/parseo/test_concesiones.py:1202`, `tests/parseo/test_concesiones.py:1225`, `tests/parseo/test_concesiones.py:1231`, `PROGRESS.md:2023-2036`.

Source lines 714–758:

~~~~~text
## N-3 · **CERRADO** · El lado `text`, y no se puede cerrar mal

La fila exacta de la re-revisión, reproducida:

```
{"codConcesion": 12345, "convocatoria": ["una","lista"], "nivel1": 7,
 "nivel2": {"a":1}, "urlBR": 3.14}
  -> RegistroEnCuarentena(invariante='tipo_invalido', detalle='codConcesion', parcial=None)
```

Ya no entra. Y campo a campo, **las once columnas de texto que vienen de la fuente × los
cuatro tipos que no son texto (`int`, `float`, `list`, `dict`) = 44 casos, los 44
`tipo_invalido`**: `codConcesion`, `numeroConvocatoria`, `convocatoria`, `nivel1`,
`descripcionCooficial`, `nivel2`, `nivel3`, `codigoInvente`, `urlBR`, `beneficiario`,
`instrumento`.

Sin daño colateral en lo legítimo: para los cinco nulables, `None`, clave ausente y `""`
siguen saliendo como `Concesion` con el campo a `None`.

### La mutación que más importaba: el arreglo "amable" con `str()`

Cerré N-3 **mal** a propósito — coerción en los dos bucles de texto y vuelta al `str()`
amable en `instrumento` — para ver si la tanda lo acepta. No lo acepta:

```
41 failed, 132 passed, 1 xfailed
  20  test_campo_de_texto_nulable_no_str_es_tipo_invalido
  16  test_campo_de_texto_obligatorio_no_str_es_tipo_invalido
   4  test_instrumento_no_str_es_tipo_invalido_no_instrumento_desconocido
   1  test_la_fila_de_la_re_revision_ya_no_sale_como_concesion
```

Con el motivo escrito en la propia aserción:

```
E  AssertionError: codConcesion=12345 (un int) salió como Concesion: un no-texto acaba
   de entrar sin convertir en una columna text
```

**El bug no se puede cerrar mal.** Detalle que vale la pena registrar:
`test_ningun_campo_de_texto_admitido_contradice_su_anotacion` **no** se pone rojo bajo la
coerción — y es correcto que no lo haga, porque tras el `str()` la anotación se cumple.
Las dos mitades miden fallos distintos: esa mide corrupción de tipo en el objeto que sale;
las otras miden que la respuesta al no-texto sea cuarentena y no maquillaje. Juntas cubren
las dos formas de equivocarse.
~~~~~
