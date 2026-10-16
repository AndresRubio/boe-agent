# Cited excerpts — `unidad-4-l1/rerevision-tarea-1.md`

Source: `.superpowers/sdd/unidad-4-l1/rerevision-tarea-1.md`, ignored by git, last modified 2026-09-13.
Copied 2026-10-16: **only the passages tracked files cite**. Why these copies
exist, and how far to trust them: [`../README.md`](../README.md).

## N1–N6 (Hallazgos nuevos) and R1 (Residuales), first re-review

Cited by: `tests/db/test_concesiones_versionadas_esquema.py:24-25`, `PROGRESS.md:1994-2005`.

Source lines 389–567:

~~~~~text
# Hallazgos nuevos

## N1 — Important — `0007:431` — el comentario dice "las dos columnas" y debajo hay **tres** CHECK

```sql
431   -- Revisión, I1: la misma regla en las dos columnas de texto NOT NULL de
432   -- esta tabla que no tenían guarda (`ventana` y `invariante` ya quedan
433   -- cubiertas por sus propios CHECK de forma/conjunto cerrado; `detalle`,
434   -- por la de arriba).
435   CONSTRAINT cuarentena_fuente_no_vacio
436     CHECK (fuente <> ''),
437   CONSTRAINT cuarentena_endpoint_no_vacio
438     CHECK (endpoint <> ''),
439   CONSTRAINT cuarentena_parser_version_no_vacio
440     CHECK (parser_version <> ''),
```

Del catálogo, las columnas `text NOT NULL` de `cuarentena` son seis:
`fuente, endpoint, ventana, invariante, detalle, parser_version`. El propio
comentario excluye correctamente tres (`ventana`, `invariante`, `detalle`).
Quedan **tres**, no dos — y tres CHECK siguen a la frase. El report de la tarea
lo dice bien (*"y en 3 de `cuarentena` (`fuente`, `endpoint`,
`parser_version`)"*); es el comentario del fichero el que se quedó en dos.

Es un número que el esquema contradice tres líneas más abajo, en el fichero que
el checksum congela. Es exactamente la clase de errata de la unidad 3, y el coste
de arreglarla ahora es una palabra.

## N2 — Important — `0007:145` — `url_br` remite a algo que no está

```sql
145   url_br  text,   -- nunca vacío en los 291 registros de organización medidos; nullable por si acaso -- ver más abajo
```

`url_br` no aparece **en ninguna línea posterior a la 145** del fichero
(comprobado: las únicas dos menciones en todo el fichero son la 74, en la nota de
población, que está *arriba*, y esta misma). No tiene CHECK ni ninguna discusión
propia. El puntero no resuelve a nada.

Contrasta con sus dos vecinas inmediatas, que sí resuelven: `nivel2` (142) dice
"ver su CHECK más abajo" → `concesion_nivel2_no_vacio` (269); `codigo_invente`
(144) dice "ver la nota de población, arriba" → cabecera (71-87). Lo que hace
sospechar que la 145 quiso decir "arriba" (la nota de población) y se quedó
invertida en alguna de las dos pasadas sobre estas cifras.

Un comentario que manda al lector a buscar una restricción inexistente es la
segunda mitad literal de E1 ("un comentario que describe una restricción que no
está debajo"), reaparecida en otra línea.

## N3 — Minor — `0007:210-213` — "faltan" sigue apuntando a la etiqueta equivocada

```sql
208   -- "Un valor vacío no es un dato". En los 291 registros de organización
209   -- medidos (ver la nota de población, cabecera) `cod_concesion` y
210   -- `beneficiario_raw` vienen siempre rellenos; si algún
211   -- día faltan, es el parser el que tiene que mandar la fila a cuarentena
212   -- (donde SÍ se ve, con el invariante `valor_fuera_de_rango` -- ver
213   -- `cuarentena_invariante_valido` más abajo), no dejar pasar un '' que
```

La revisión original citó esta frase como parte de C3: *"el comentario dice
'faltan', pero la CHECK que escribió comprueba `<> ''`"*. El arreglo añadió la
etiqueta nueva y apuntó la frase hacia ella — pero **dejó la palabra "faltan"**.
Resultado: la frase ahora empareja "faltan" (= ausente) con
`valor_fuera_de_rango` (= vacío), cuando el conjunto cerrado tiene desde esta
misma ronda un valor específico para lo ausente (`campo_obligatorio_ausente`) y
el comentario de la línea 405-408 se toma la molestia de distinguirlos
explícitamente: *"'campo_obligatorio_ausente' (mentira distinta -- el campo no
está ausente, está vacío)"*.

Es decir: el fichero define la distinción con cuidado en un sitio y la desdibuja
en otro, sobre el mismo par de etiquetas. No rompe nada en ejecución; sí guía mal
a quien escriba el parser de la tarea 3/4, que es quien elige la etiqueta.
Arreglo: "si algún día llegan vacíos".

## N4 — Minor — `0007:188` — la tasa de banderas se atribuye al documento equivocado

```sql
187   -- de aquí abajo (`'NaN'::numeric > 1000` también es `true`), así que sin
188   -- este CHECK la tasa de banderas blandas que publica `06-validation.md`
189   -- contaría esa fila como una divergencia real entre ayuda e importe.
```

Quien publica la tasa de banderas es `02-importes.md`, en su apartado "Soft
invariant": *"Violations are flagged, not quarantined, and the flag rate is
published per body."* En `docs/superpowers/specs/ingestion/06-validation.md` no
hay ninguna tasa de banderas (grep de `flag`/`rate`: nada al respecto).

Lo llamativo es que **el mismo bloque de comentario cita bien el documento ocho
líneas después** (196: *"02-importes.md, 'soft invariant'"*). La otra cita de
`06-validation.md` del fichero, la de la línea 25 (el invariante del 100% sobre
`finalidad`), **sí es correcta** (`06-validation.md:25`).

Heredado de la revisión, que hizo la misma atribución; no lo introdujo esta
ronda. Pero se congela igual.

## N5 — Minor — `0007:256-257` — "nullable de verdad" con evidencia sólo para una de las dos

```sql
256   -- Revisión, I2: `nivel2`/`nivel3` son nullable de verdad -- la fuente
257   -- deja `nivel3` a NULL en 5/291 = 1,7% de los registros de organización
```

La frase afirma la propiedad de las **dos** columnas y ofrece como evidencia una
cifra que sólo cubre `nivel3`. Para `nivel2` el propio fichero mide, doce líneas
antes (142), **0 NULL y 0 vacíos sobre 291** — nunca falta.

No es el defecto de I6 (no hay ninguna cifra falsa, y no dice "a menudo"): es la
misma sombra en una frase que el arreglo de I6 no tocó. La postura del fichero
para `url_br` es explícita y honesta —*"nullable por si acaso"* (145)— y a
`nivel2` le vendría la misma media línea.

## N6 — trivial — consistencias cosméticas que quedan congeladas

- `cuarentena_page_size_positiva` frente a `l0_paginas_page_size_positivo`
  (`0005:69`), citada en el comentario justo encima (392): misma propiedad, dos
  géneros. El patrón de la casa es `<tabla>_<propiedad>`; ninguna de las dos está
  mal, pero divergen.
- `06-validation.md` se cita sin ruta (líneas 25 y 188) mientras sus tres
  hermanas de la cabecera llevan ruta completa. Vive en
  `docs/superpowers/specs/**ingestion**/`, no en `storage/`, que es donde apuntan
  las tres citas que la rodean — un lector lo buscará donde no está.
- "solo" (100, 109, 239, 282, 285) y "sólo" (64, 347, 466, 479) conviven. Las dos
  son correctas según la RAE actual; mezcladas en un fichero congelado, no.
- `0007:33-35`: *"el registro trae "SUBVENCIÓN y ENTREGA…" (`y` minúscula,
  espacio final) frente a "SUBVENCIÓN Y ENTREGA…" (`Y` mayúscula) en la
  taxonomía"*. Medido contra `tests/fixtures/instrumentos.json`: la entrada de la
  taxonomía es `'SUBVENCIÓN Y ENTREGA DINERARIA SIN CONTRAPRESTACIÓN '` — **con
  el mismo espacio final**. El espacio no es parte del contraste, sólo lo es el
  `y`/`Y`; listado dentro de un "frente a" se lee como si lo fuera. Preexistente,
  no lo introdujo esta ronda.

---

# Residuales (no reabro nada, pero que conste)

## R1 — la red de completitud sigue sin ver los índices sueltos

El arreglo de I3 es exactamente el que la revisión prescribió
(`contype IN ('c','u','f','p','x')`) y funciona. Pero `pg_constraint` no contiene
los índices que no son restricción, así que un `CREATE UNIQUE INDEX` suelto
añadido sin test **sigue pasando en verde**. Verificado:

```
$ # añadido a la migración: CREATE UNIQUE INDEX concesion_prueba_rerevision_idx
$ #   ON concesion (content_hash) WHERE valid_to IS NULL;   (sin ningún test)
$ uv run pytest tests/test_l1_esquema.py -q -k Completitud
2 passed, 87 deselected in 1.81s          <- VERDE
```

En concreto, `concesion_id_actual_idx` —el índice único parcial que sostiene "una
sola versión vigente por `id`", una de las piezas portantes de la migración— está
fuera de la red. Tiene tres tests dedicados propios, así que la propiedad está
cubierta; lo que no está cubierto es el *meta*-requisito ("si alguien añade una
restricción sin test, la tanda se rompe") para esa forma concreta. Cerrarlo
requeriría consultar también `pg_index`, y es un fichero de test, editable cuando
se quiera. **No toca a la migración y no bloquea la congelación.**

## R2 — tres columnas nullable siguen admitiendo `NULL` y `''` a la vez

```
 descripcion_cooficial = ''  -> ACEPTADO      descripcion_cooficial = NULL -> ACEPTADO
 codigo_invente = ''         -> ACEPTADO      codigo_invente = NULL        -> ACEPTADO
 url_br = ''                 -> ACEPTADO      url_br = NULL                -> ACEPTADO
```

El argumento de I2 ("permitir NULL y `''` a la vez es dejar que 'ausente' tenga
dos deletreos") se aplica literalmente a las tres. La revisión no las nombró —y
con razón: no son clave de agregación, y el daño de I2 (partir un organismo en
dos en un `GROUP BY`) no se da aquí. El fichero tampoco miente: su comentario de
I1 se declara alcance "columnas de texto **NOT NULL**". Lo anoto porque el
principio que el fichero enuncia en general ("Un valor vacío no es un dato") tiene
tres excepciones sobre las que el fichero no dice nada — y `url_br`, que es la más
visible de las tres, es justo la del puntero colgante de **N2**.

## R3 — m2, m3, m5

Sin cambios y sin arreglo, como decidió el coordinador. Coherentes con el resto de
la casa. Confirmo que siguen tal cual y que no son hallazgos contra esta tarea.
~~~~~

## Ronda 2 — comprobación final de congelación (N1–N6 closed, R1 closed, N7, R2)

Cited by: `tests/db/test_concesiones_versionadas_esquema.py:24-25`, `tests/db/test_concesiones_versionadas_esquema.py:805`, `PROGRESS.md:1994-2005`.

Source lines 649–1011:

~~~~~text
# Ronda 2 — comprobación final de congelación

**Re-revisor:** misma sesión, sobre `u4/esquema` @ `2988dea`
**Fecha:** 2026-09-13
**Diff revisado:** `b251b70..2988dea`
**Alcance:** comprobar uno a uno los seis hallazgos nuevos (N1-N6) y el
residual R1 de la ronda anterior, hacer **mi propia** pasada completa buscando
un séptimo caso del mismo patrón, y dar el veredicto de congelación.

## Estado del árbol

```
$ git diff --name-only b251b70..2988dea
migraciones/0007_l1_concesiones.sql
tests/test_l1_esquema.py
 migraciones/0007_l1_concesiones.sql | 46 +++++++++-------
 tests/test_l1_esquema.py            | 60 ++++++++++++++++-----
```

**Sólo los dos ficheros de siempre.** ✅ Igual contra la merge-base de `main`.

```
$ uv run pytest -q
385 passed, 8 deselected, 72 warnings in 36.79s
```

**385 passed / 8 deselected, lo declarado.** ✅

```
$ docker exec boe-agent-db-1 psql -U boe -d boe -tAc "SELECT count(*), max(version) FROM migracion"
6|0006_conteos_dia
$ docker exec boe-agent-db-1 psql -U boe -d boe -tAc "SELECT to_regclass('concesion'), to_regclass('cuarentena')"
|
```

**La migración sigue sin aplicarse.** ✅ La ventana sigue abierta.

Trabajé otra vez en bases de scratch (`rerev2`, `rerev3`), borradas al terminar;
sólo quedan `postgres` y `boe`. Worktree limpio,
`sha256 = d37da5e1…0dda1`, `git diff HEAD` vacío.

**Lo que la ronda 2 cambió de verdad en la migración**, aislando los comentarios
del diff: exactamente **dos líneas no comentario** —el comentario de columna de
`url_br` (N2) y el renombre `cuarentena_page_size_positiva` →
`_positivo` (N6)—. **Ninguna lógica de CHECK cambió.** Lo verifiqué además
ejecutando: reconstruí el esquema y re-ejecuté las guardas portantes de C1, I1,
I2, I4, I5, C2 y C3; todas responden exactamente igual que en la ronda 1, y la
restricción renombrada reporta ya `cuarentena_page_size_positivo`.

---

## N1 — "las dos columnas" con tres CHECK debajo — **CERRADO**

```sql
435   -- Revisión, I1: la misma regla en las tres columnas de texto NOT NULL de
436   -- esta tabla que no tenían guarda (`ventana` y `invariante` ya quedan
437   -- cubiertas por sus propios CHECK de forma/conjunto cerrado; `detalle`,
438   -- por la de arriba).
439   CONSTRAINT cuarentena_fuente_no_vacio          -- 1
441   CONSTRAINT cuarentena_endpoint_no_vacio        -- 2
443   CONSTRAINT cuarentena_parser_version_no_vacio  -- 3
```

Conté contra el catálogo, no contra el comentario: `cuarentena` tiene **seis**
columnas `text NOT NULL` (`fuente, endpoint, ventana, invariante, detalle,
parser_version`); el comentario excluye correctamente tres, y quedan tres, y hay
tres CHECK. Dice tres, hay tres. ✅

Comprobé de paso que la exclusión que alega es cierta: `ventana = ''` lo rechaza
`cuarentena_ventana_es_iso` (la regex no casa con la cadena vacía) e
`invariante = ''` lo rechaza `cuarentena_invariante_valido` (no está en el `IN`).
Las dos verificadas por INSERT en la ronda 1.

## N2 — `url_br` remitía a algo que no existe — **CERRADO**

```sql
147   url_br  text,   -- nunca vacío en los 291 registros de organización medidos; nullable por si acaso -- ver la nota de población, arriba
```

La remisión apunta ahora a la nota de población de la cabecera (73-89), que
existe y que **nombra `url_br` explícitamente** en la línea 76. Resuelve. ✅
Era, como sospeché, un "arriba" invertido.

## N3 — "faltan" apuntando a la etiqueta de "vacío" — **CERRADO**

```sql
212   -- `beneficiario_raw` vienen siempre rellenos; si algún
213   -- día llegan vacíos, es el parser el que tiene que mandar la fila a cuarentena
214   -- (donde SÍ se ve, con el invariante `valor_fuera_de_rango` -- ...
```

"faltan" → "llegan vacíos". La frase ya empareja "vacío" con
`valor_fuera_de_rango`, que es la etiqueta correcta, y deja de pisar la
distinción que el comentario de 409-412 se toma la molestia de trazar entre
"ausente" y "vacío". ✅

## N4 — la tasa de banderas atribuida al documento equivocado — **CERRADO**

```sql
190   -- este CHECK la tasa de banderas blandas que publica `02-importes.md`
```

Es el documento correcto: `02-importes.md`, apartado "Soft invariant" —
*"Violations are flagged, not quarantined, and the flag rate is published per
body"*. ✅ Y la otra cita de `06-validation.md` del fichero, la del invariante
del 100% sobre `finalidad` (línea 26), sigue siendo la correcta
(`ingestion/06-validation.md:25`), verificada otra vez.

## N5 — "nullable de verdad" con evidencia de una sola columna — **CERRADO**

```sql
258   -- Revisión, I2: `nivel3` es nullable de verdad -- la fuente lo deja a
259   -- NULL en 5/291 = 1,7% de los registros de organización medidos (ver la
260   -- nota de población, cabecera), y eso no es un defecto. `nivel2` es
261   -- nullable por si acaso -- nunca vacío en esos mismos 291 (ver su
262   -- columna, arriba) -- pero permitir NULL y '' A LA VEZ en cualquiera de
263   -- las dos es dejar que "ausente" tenga dos deletreos que nada normaliza.
```

Separado bien: cada columna con la justificación que le corresponde y cada
afirmación con su medición. `nivel3` "de verdad" con su 5/291; `nivel2` "por si
acaso", con la misma fórmula honesta que ya usaba `url_br`, y remitiendo a su
columna. Remedido: `nivel2` da 0 NULL y 0 vacíos sobre 291, luego "nunca vacío"
es exacto en los dos sentidos. ✅

## N6 — las cuatro consistencias cosméticas — **CERRADO, las cuatro**

| | Estado |
|---|---|
| `cuarentena_page_size_positiva` → **`_positivo`**, igual que `l0_paginas_page_size_positivo` (`0005:69`) | ✅ y los tres sitios del test actualizados |
| `06-validation.md` sin ruta | ✅ cabecera (`:9`) lleva `docs/superpowers/specs/ingestion/06-validation.md`; la cita de `:26` lleva `ingestion/06-validation.md` |
| "solo"/"sólo" mezclados | ✅ `grep "sólo"` → **cero**; el fichero es consistente en "solo" |
| el "espacio final" del `y`/`Y` | ✅ ver abajo |

El del espacio final quedó especialmente bien, y lo remedí contra
`tests/fixtures/instrumentos.json`:

```sql
34   -- "SUBVENCIÓN y ENTREGA..." (`y` minúscula) frente a "SUBVENCIÓN Y
35   -- ENTREGA..." (`Y` mayúscula) en la taxonomía -- las dos formas llevan
36   -- el mismo espacio final; lo único que las distingue es la mayúscula.
```

```
 taxonomía : 'SUBVENCIÓN Y ENTREGA DINERARIA SIN CONTRAPRESTACIÓN '  espacio final: True
 registro  : 'SUBVENCIÓN y ENTREGA DINERARIA SIN CONTRAPRESTACIÓN '  espacio final: True
 lo único que las distingue es la mayúscula: True
```

Pasó de una ambigüedad a una afirmación medida y correcta.

## R1 — la red de completitud sólo miraba `pg_constraint` — **CERRADO (reproducido)**

El test hace ahora **dos** consultas y une los conjuntos: la de siempre contra
`pg_constraint`, y una nueva contra `pg_index`/`pg_class`. Lo reproduje con la
misma mutación que en la ronda 1 dejaba la tanda en verde:

```
$ # añadido a la migración, sin ningún test:
$ #   CREATE UNIQUE INDEX concesion_prueba_rerevision2_idx ON concesion (content_hash) WHERE valid_to IS NULL;
$ uv run pytest tests/test_l1_esquema.py -q -k Completitud
FAILED test_concesion_tiene_exactamente_las_restricciones_e_indices_esperados
  Extra items in the left set: 'concesion_prueba_rerevision2_idx'
1 failed, 1 passed, 87 deselected in 1.86s
```

**Rojo.** En la ronda 1 esta mutación exacta daba `2 passed`. Restaurado →
`2 passed`, sha verificado.

Y `concesion_id_actual_idx` —el índice único parcial que sostiene "una sola
versión vigente por `id`"— está ya dentro del conjunto esperado, que era el
punto. Verifiqué que los dos conjuntos escritos a mano coinciden exactamente con
el catálogo: `concesion` 18 CHECK + 1 PK + 1 índice suelto = **20** nombres;
`cuarentena` 12 CHECK + 1 FK + 1 PK + 1 UNIQUE = **15** (sus dos índices,
`cuarentena_pkey` y `cuarentena_grano`, ya salen como restricción, así que la
unión no añade nada — el comentario del test lo dice y es cierto).

### ¿Queda algún otro objeto de esquema fuera de la red? — **Sí: `NOT NULL`** (ver **R2**)

Inventarié el catálogo entero para las dos tablas:

| Objeto | Cuántos | ¿lo ve la red? |
|---|---|---|
| CHECK / UNIQUE / FK / PK / EXCLUDE | 19 + 15 | ✅ `pg_constraint` |
| índices | 2 + 2 | ✅ `pg_index` (nuevo en esta ronda) |
| **`NOT NULL` por columna** | **23 de 30 / 12 de 15** | ❌ **no** |
| triggers | 0 | — |
| rules | 0 | — |
| columnas generadas | 0 | — |
| DEFAULT | 3 | — (no son guardas) |

---

# Hallazgos nuevos de la ronda 2

## N7 — Minor — `0007:489` — un nombre de restricción que no existe: `concesion_instrumento`

Hice lo que pidió el coordinador: extraje **todos** los identificadores
entrecomillados del fichero con forma de restricción o índice y comprobé cada
uno contra el catálogo real. Once resuelven. Uno no:

```sql
488   -- Revisión, C2: la FK que SÍ es posible aquí, al revés que
489   -- `concesion_instrumento` contra `instrumentos` (ver ese comentario más
490   -- arriba). ...
```

```
  OK        concesion_bandera_coherente            OK        cuarentena_invariante_valido
  OK        concesion_beneficiario_no_enmascarado  OK        cuarentena_l0_paginas_fk
  OK        concesion_importes_no_negativos        OK        instrumentos_id_actual_idx
  OK        conteos_dia_error_no_vacio             OK        l0_paginas_grano
  OK        l0_paginas_hash_es_sha256_hex          OK        l0_paginas_page_size_positivo
  *** NO EXISTE  concesion_instrumento
```

No hay ninguna restricción llamada `concesion_instrumento`, ni en esta migración
ni en ninguna otra. Y lo que lo hace algo peor que un simple nombre inventado:
es **prefijo de una restricción real y no relacionada**,
`concesion_instrumento_raw_no_vacio` (`:243`), que es un CHECK de cadena vacía
sobre `instrumento_raw` y no tiene nada que ver con la FK que la frase discute.
Quien haga grep del nombre aterriza en el objeto equivocado.

**Lo que lo mantiene en Minor, y es honesto decirlo:** (a) la misma frase dice
*"ver ese comentario más arriba"*, y **esa remisión sí resuelve** —al párrafo
309-323, que explica correcta y extensamente por qué no hay FK contra
`instrumentos`—, así que el lector llega igualmente a la verdad; (b) es
legítimamente ambiguo: puede leerse como `concesion.instrumento`, la columna,
escrita con guion bajo, que es casi seguro lo que se quiso decir.

**Se me pasó a mí en la ronda 1** —estaba ya en `b251b70`, con este mismo
texto— y se le pasó al implementador en su relectura de la ronda 2. Lo digo
porque es justo el recordatorio de que "no encontré ninguno" no es evidencia de
que no queden.

## R2 — Important, pero **de test y no bloqueante** — `NOT NULL` sigue fuera de la red, y de él depende la totalidad de la bandera

En PostgreSQL 16 un `NOT NULL` de columna vive en `pg_attribute.attnotnull`: no
está en `pg_constraint` ni en `pg_index`, así que la red ampliada de R1 tampoco
lo ve. Son **23 de las 30 columnas de `concesion`** y **12 de las 15 de
`cuarentena`**, y no es una preocupación decorativa, porque el propio fichero
apoya en ellas dos razonamientos portantes:

- `:203` — *"Total respecto a NULL (**las tres columnas son NOT NULL**)"*: la
  totalidad de `concesion_bandera_coherente` **es** esa nulabilidad.
- `:42` — *"aquí `instrumento` es NOT NULL: un instrumento que no empareja tras
  normalizar es CUARENTENA, no un NULL […] es portante para el dinero"*.

Verificado por mutación. Quité el `NOT NULL` de `ayuda_supera_importe` y:

```
$ uv run pytest tests/test_l1_esquema.py -q
89 passed in 13.22s              <- VERDE. Nada se entera.
```

y la propiedad que la línea 203 declara se rompe en silencio:

```sql
INSERT ... importe=1000, ayuda_equivalente=9999, ayuda_supera_importe=NULL;   -- ACEPTADO

 ayuda_supera_de_verdad | lo_que_dice_la_bandera
------------------------+------------------------
 t                      | (NULL)
```

Una fila en la que la ayuda supera al importe **de verdad**, almacenada con la
bandera en NULL, aceptada: el CHECK evalúa a NULL y pasa. Es el defecto
característico del proyecto —guarda satisfecha, propiedad incumplida— en la
restricción que el brief llama "la importante". Comprobé además que **nada en
todo el repositorio** vigila `NOT NULL` (`grep` de `attnotnull`,
`NotNullViolation`, `is_nullable` en `tests/` y `src/`: cero).

**Por qué NO bloquea la congelación:** la migración es correcta — los 35
`NOT NULL` están puestos y bien puestos hoy; lo que falta es la red que avise si
mañana alguien quita uno. Eso vive en `tests/test_l1_esquema.py`, que es
editable para siempre y al que el checksum no alcanza. Es exactamente la misma
categoría que tenía R1 antes de arreglarse, y se puede cerrar en cualquier
momento añadiendo una tercera consulta contra `information_schema.columns`.
Queda anotado como trabajo de seguimiento, no como condición de congelación.

---

# Mi propia pasada de congelación (no la suya)

Leí el fichero entero otra vez, de arriba abajo, y no me apoyé en su relectura.
Donde pude, comprobé con el catálogo o con la fixture en vez de con los ojos.

**Numerales en palabras contra lo que hay debajo — los once, verificados por
script:**

```
  OK :18   "Tres correcciones" -> apartados (a)(b)(c)                 dice 3, hay 3
  OK :59   "Una cuarta precisión" -> apartado (d)                     dice 1, hay 1
  OK :118  "las ocho tablas de taxonomía de 0002"                     dice 8, hay 8
  OK :157  "las DOS columnas de hash"                                 dice 2, hay 2
  OK :203  "las tres columnas son NOT NULL"                           dice 3, hay 3
  OK :241  "las siete columnas de abajo"                              dice 7, hay 7
  OK :338  "Dos razones, las dos vinculantes"                         dice 2, hay 2
  OK :353  "el grano de l0_paginas es de SEIS columnas"               dice 6, hay 6
  OK :402  "Conjunto cerrado, CINCO valores"                          dice 5, hay 5
  OK :435  "las tres columnas de texto NOT NULL"                      dice 3, hay 3
  OK :491  "sobre exactamente estas seis columnas"                    dice 6, hay 6

  numerales que no cuadran: 0
```

**Remisiones internas — las quince, una por una:** `:143`→(d) `:62`;
`:144`→`:273`; `:146`→`:73`; `:147`→`:73`; `:211`→`:73`; `:214`→`:422`;
`:230`→`:131`; `:261`→`:144`; `:323`→`:499`; `:361`→`:488`; `:378`→`:422`;
`:405`→CHECK de arriba; `:451`→`:298`; `:452`→`:335`; `:489`→`:309`;
`:496`→`:335`. **Todas resuelven.** (La de `:489` resuelve como remisión; lo que
falla ahí es el *nombre*, N7.)

**Nombres de restricción citados en comentarios:** los once verificados contra el
catálogo, uno inexistente → **N7**. Es el único.

**Cifras sin denominador:** repasé las catorce apariciones de `N/M` o `N%`. Todas
llevan denominador o cita. Las dos que son porcentaje suelto están las dos
atribuidas: el `100%` de `:26` es del invariante de
`ingestion/06-validation.md:25` (verificado), y el `99,5%` de `:38` es el
complemento de "3 de 600" en la misma frase. Y **remedí las once cifras de
fixture desde cero** contra `concesiones_2026-09-03.json`: 234/291=80,4%,
5/291=1,7%, 199/291=68,4%, 505/600=84,2%, `nivel2` 0 NULL/0 vacíos,
`url_br` 0 NULL/0 vacíos, 309/291, 3 GARANTÍA y 99,5%, 309 con `*` y 309 en
prefijo, 0 asteriscos en los 291 orgs, `finalidad` ausente en los 600.
**Las once exactas.**

**Afirmaciones que el esquema desmienta:** ninguna más. La única de la ronda
anterior de esa forma exacta (N1) está corregida, y no encontré un séptimo caso.

---

# Veredicto de la ronda 2

Los seis hallazgos de comentario (**N1-N6**) están **cerrados**, y el único de
código (**R1**) está cerrado y **reproducido por mí**: la mutación que en la
ronda 1 pasaba en verde ahora pone la tanda en rojo. La ronda 2 no tocó ninguna
lógica —dos líneas no comentario en toda la migración— y verifiqué ejecutando
que las guardas portantes de C1, C2, C3, I1, I2, I4 e I5 siguen comportándose
exactamente igual.

Quedan dos cosas, y ninguna de las dos justifica otra ronda:

- **N7** es un identificador ambiguo (`concesion_instrumento`) en un comentario
  que, en la misma frase, redirige correctamente al párrafo que explica el
  asunto. No afirma nada falso sobre el esquema; a lo sumo hace perder un grep.
  Es de otra clase que los bloqueantes de la ronda anterior, que eran un
  **número que el esquema desmentía tres líneas más abajo** y un **puntero a
  nada**. Si el fichero se abriera por cualquier otro motivo, merece la pena
  cambiar `` `concesion_instrumento` `` por `` `concesion.instrumento` `` o por
  "la FK ausente hacia `instrumentos`"; abrir una ronda sólo para eso no.
- **R2** no toca la migración: los `NOT NULL` están todos correctos hoy. Es red
  de test que falta, y los tests no se congelan.

Todo lo que sí se congela está verificado: once numerales, quince remisiones,
catorce cifras, once nombres citados, y las guardas ejecutadas contra Postgres
real. La tanda da 385 passed / 8 deselected, se tocaron sólo los dos ficheros
declarados, y la migración sigue sin aplicarse en ninguna base.

**Lista para congelar** — N1-N6 y R1 cerrados y reproducidos, y lo único que
queda es un identificador ambiguo en un comentario que redirige bien (N7, una
palabra, sin afirmación falsa) y una red de test que falta sobre `NOT NULL`
(R2), que no toca la migración y se puede añadir después.
~~~~~
