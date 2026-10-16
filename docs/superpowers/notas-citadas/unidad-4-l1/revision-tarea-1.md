# Cited excerpts — `unidad-4-l1/revision-tarea-1.md`

Source: `.superpowers/sdd/unidad-4-l1/revision-tarea-1.md`, ignored by git, last modified 2026-09-13.
Copied 2026-10-16: **the whole file**. Why these copies
exist, and how far to trust them: [`../README.md`](../README.md).

## The whole file

Cited by: `migraciones/0007_l1_concesiones.sql:13`, `migraciones/0007_l1_concesiones.sql:60`, `migraciones/0007_l1_concesiones.sql:178`, `migraciones/0007_l1_concesiones.sql:206`, `migraciones/0007_l1_concesiones.sql:264`, `migraciones/0007_l1_concesiones.sql:300`, `migraciones/0007_l1_concesiones.sql:307`, `migraciones/0007_l1_concesiones.sql:331`, `migraciones/0007_l1_concesiones.sql:385`, `migraciones/0007_l1_concesiones.sql:530`, `migraciones/0007_l1_concesiones.sql:552`, `migraciones/0007_l1_concesiones.sql:581`, `migraciones/0007_l1_concesiones.sql:614`, `migraciones/0007_l1_concesiones.sql:629`, `migraciones/0007_l1_concesiones.sql:668`, `migraciones/0007_l1_concesiones.sql:673`, `tests/db/test_concesiones_versionadas_esquema.py:16-17`, `tests/db/test_concesiones_versionadas_esquema.py:55`, `tests/db/test_concesiones_versionadas_esquema.py:251`, `tests/db/test_concesiones_versionadas_esquema.py:294`, `tests/db/test_concesiones_versionadas_esquema.py:366`, `tests/db/test_concesiones_versionadas_esquema.py:390`, `tests/db/test_concesiones_versionadas_esquema.py:410`, `tests/db/test_concesiones_versionadas_esquema.py:556`, `tests/db/test_concesiones_versionadas_esquema.py:593`, `tests/db/test_concesiones_versionadas_esquema.py:647`, `tests/db/test_concesiones_versionadas_esquema.py:670`, `tests/db/test_concesiones_versionadas_esquema.py:699`, `tests/db/test_concesiones_versionadas_esquema.py:732`, `tests/db/test_concesiones_versionadas_esquema.py:774`, `PROGRESS.md:1994-2005`.

Source lines 1–586:

~~~~~text
# Revisión — unidad 4, tarea 1: `0007_l1_concesiones.sql`

**Revisor:** sesión de revisión sobre `u4/esquema` @ `448ea22`
**Fecha:** 2026-09-13
**Fichero revisado:** `migraciones/0007_l1_concesiones.sql` (269 líneas),
`tests/test_l1_esquema.py` (544 líneas)

---

## Veredictos

| Eje | Veredicto |
|---|---|
| **(a) Cumplimiento de la especificación** | ❌ — un incumplimiento, explícito y verificable (E1) |
| **(b) Calidad** | **no aprobado** — 3 Critical, 7 Important |

**Dato que cambia el coste de todo lo de abajo:** la migración **todavía no está
aplicada en ninguna parte**. Verificado contra la base de desarrollo del
`docker-compose.yml` (contenedor `boe-agent-db-1`, puerto 5433):

```
$ docker exec boe-agent-db-1 psql -U boe -d boe -c "SELECT version FROM migracion ORDER BY version"
 0001_migracion / 0002_taxonomias / 0003_coherencia_temporal
 0004_l0_paginas / 0005_l0_page_size / 0006_conteos_dia        (6 filas)

$ docker exec boe-agent-db-1 psql -U boe -d boe -tAc "SELECT to_regclass('concesion'), to_regclass('cuarentena')"
 |            <- las dos NULL
```

El implementador cumplió la instrucción de no aplicarla. **Todo lo que sigue se
arregla editando `0007`, no con un `0008`.** Esa ventana se cierra en cuanto
alguien corra `aplicar` contra la 5433.

---

## Verificación del informe — no me fié, lo reproduje

Todo lo que el informe afirma de forma comprobable es **cierto**.

| Afirmación del informe | Comprobado | Resultado |
|---|---|---|
| 46 tests, todos verdes | `uv run pytest tests/test_l1_esquema.py -q` | `46 passed in 7.14s` ✅ |
| Tanda completa 342 passed, 8 deselected | `uv run pytest -q` | `342 passed, 8 deselected in 32.48s` ✅ |
| Mutación `concesion_bandera_coherente` → rojo | borradas líneas 147-148, `-k "Bandera or Completitud"` | `3 failed, 3 passed` ✅ |
| Mutación índice único parcial → rojo | borrada línea 187, `-k "IndiceUnico"` | `1 failed, 2 passed` ✅ |
| Mutación `concesion_beneficiario_no_enmascarado` → rojo | borradas 169-170 + coma de 157, `-k "Enmascarado or Completitud"` | `2 failed, 3 passed` ✅ |
| Sin FK posible contra un índice único **parcial** | el informe dice que **no** pudo ejecutarlo; lo ejecuté yo | `ERROR: there is no unique constraint matching given keys for referenced table "instrumentos"` ✅ **la decisión está bien fundada** |
| No aplicada a ninguna BD de desarrollo | tabla `migracion` de la 5433 | para en `0006` ✅ |

Fichero restaurado tras cada mutación; `sha256 = 979ce373…35dfc` idéntico al del
commit, `git status` limpio.

---

# Eje (a) — Cumplimiento de la especificación: ❌

Lo sustantivo está todo: las 30 columnas de `concesion` con los nombres, tipos y
nulabilidad exactos del brief; las 8 CHECK obligatorias con sus nombres
`<tabla>_<propiedad>`; el índice único parcial; las 14 columnas de `cuarentena`
con sus 6 CHECK y `cuarentena_grano`; el conjunto cerrado de cuatro valores sin
`'persona_fisica'` y con el comentario que explica por qué; dominio en español y
linaje en inglés; comentarios en español; un solo fichero de migración más su
test; los tests con `@pytest.mark.db`, `conexion_bd` y `migraciones.aplicar`; un
test por restricción comprobando `diag.constraint_name`; los tres del índice
parcial y los cuatro de la bandera; las tres mutaciones obligatorias, ejecutadas
de verdad; la decisión de la FK comprobada y documentada; la de `finalidad`
documentada en el fichero; mensaje de commit en español con la línea
`Co-Authored-By`. Nada de eso tiene peros.

Hay **un** incumplimiento.

### E1 — Important — `0007_l1_concesiones.sql:118-126` y `:187` — dos restricciones sin su comentario de "por qué", y el comentario que existe describe otra cosa

El brief: *"Restricciones obligatorias, **cada una con su comentario de por
qué**"*, y *"comentario largo arriba explicando **por qué** existe cada
restricción y qué dejaría pasar si no estuviera"* como listón de la casa
(`0004`, `0006`).

```sql
116   parser_version        text        NOT NULL,
117
118   -- El índice único parcial que hace imposible tener dos versiones
119   -- vigentes del mismo `id` -- mismo patrón que `instrumentos_id_actual_idx`
120   -- y el resto de tablas de `0002`. No es un CHECK ni una UNIQUE de tabla
121   -- porque tiene que ignorar las filas cerradas (`valid_to IS NOT NULL`):
122   -- esas sí pueden repetir `id`, una por versión histórica.
123   CONSTRAINT concesion_hash_es_sha256_hex
124     CHECK (content_hash ~ '^[0-9a-f]{64}$'),
125   CONSTRAINT concesion_fila_hash_es_sha256_hex
126     CHECK (fila_hash ~ '^[0-9a-f]{64}$'),
...
187 CREATE UNIQUE INDEX concesion_id_actual_idx ON concesion (id) WHERE valid_to IS NULL;
```

Tres cosas a la vez:

1. `concesion_hash_es_sha256_hex` y `concesion_fila_hash_es_sha256_hex` son las
   **únicas dos restricciones del fichero sin comentario propio**, y son
   precisamente las que sostienen the load-bearing design decision de la unidad
   (los dos hashes). El brief razona por qué existen ("un hash truncado
   compararía otra cosa"); ese razonamiento no llegó al fichero.
2. El comentario de las líneas 118-122 describe el **índice único parcial**, que
   está 65 líneas más abajo, fuera de la tabla, y **sin ningún comentario**.
3. El comentario es **activamente engañoso** donde está: dice *"No es un CHECK ni
   una UNIQUE de tabla"* justo encima de dos CHECK. Quien lea esto dentro de un
   año lee "El índice único parcial que hace imposible…" y a renglón seguido una
   expresión regular sobre `content_hash`.

Qué dejaría pasar: nada en tiempo de ejecución. Pero es exactamente la clase de
errata que este proyecto ya se comió una vez (`0006`) y que el checksum congela
para siempre. Es de las pocas cosas de esta revisión que **no** tienen ninguna
contrapartida de diseño: mover cinco líneas.

---

# Eje (b) — Calidad: no aprobado

## Respuestas directas a las preguntas del encargo

**¿`concesion_bandera_coherente` es total? ¿Qué pasa con NULL en cualquiera de los tres?**
Total respecto a NULL, sí, y por la razón correcta: las tres columnas
(`importe`, `ayuda_equivalente`, `ayuda_supera_importe`) son `NOT NULL`, luego la
CHECK nunca puede evaluar a NULL y pasar de vacío. Verificado en el catálogo. **No
es total respecto a `NaN`** — ver C1.

**El índice único parcial: ¿impide de verdad dos versiones vigentes? ¿permite las cerradas?**
Sí y sí, ejecutado contra Postgres 16.15 real, no leído:

```
1a dos vigentes, mismo id  -> ERROR: duplicate key value violates unique
                              constraint "concesion_id_actual_idx"  ✅
1b una vigente + una cerrada -> 2 filas, 1 vigente                  ✅
1c dos cerradas del mismo id -> 2 filas                             ✅
```
Un matiz sin gravedad en m3.

**¿Hay alguna CHECK parcial sobre un conjunto cerrado?**
`cuarentena_invariante_valido` es un `IN` de cuatro literales: como CHECK no
puede ser parcial (cualquier valor fuera de la lista se rechaza), y **no hay
ninguna CHECK que dependa de ella**, así que el defecto exacto de la unidad 3 —un
`CASE` al que le falta una rama— no está aquí. Pero el **vocabulario** sí es
parcial, y fuerza a registrar mal casos legítimos: ver **C3**, que es la misma
forma un nivel más arriba.

**¿Hay algún test de los 46 que pasaría igual si la restricción que dice comprobar no existiera?**
Los ~20 tests de aceptación, sí — y está bien que sea así: existen para cazar una
restricción *demasiado* estricta, no para probar que existe. Revisé uno por uno
los **tests de rechazo** montando cada fila contra las demás CHECK de la tabla:
todos están correctamente aislados (el implementador ya había cazado y arreglado
el choque de `importe=-1` con la bandera). Dos excepciones que sí cuentan:
`test_un_asterisco_en_medio_no_es_mascara_y_se_acepta` (I4) y los dos tests de
completitud (I3).

---

## Critical

### C1 — `0007_l1_concesiones.sql:137-138` (+ `:147-148`, `:95-96`) — `numeric` acepta `NaN` e `Infinity`, y `NaN >= 0` es **true**: un solo registro envenena todos los totales publicados del organismo

```sql
137   CONSTRAINT concesion_importes_no_negativos
138     CHECK (importe >= 0 AND ayuda_equivalente >= 0),
```

En PostgreSQL `numeric` admite `'NaN'` y (desde la 14) `'Infinity'`, y en el
orden de `numeric` **`NaN` es mayor que todo**. Medido:

```
 'NaN'::numeric >= 0        -> t
 'NaN'::numeric > 1000      -> t
 'Infinity'::numeric >= 0   -> t
```

Consecuencia, ejecutada:

```sql
INSERT ... importe='NaN', ayuda_equivalente='NaN', ayuda_supera_importe=false;  -- ACEPTADO
INSERT ... importe='Infinity', ayuda_equivalente='Infinity';                    -- ACEPTADO

 nivel1     | total_publicado | count
------------+-----------------+-------
 MINISTERIO |             NaN |     3     <- dos filas buenas (1000 + 2000) y una NaN
```

`ayuda_equivalente` es la columna **AUTORITATIVA** de `02-importes.md` y la que
expone `v_concesion_rollup`. Una sola fila con `NaN` convierte en `NaN` el
`sum()` de ese organismo, de ese día y de cualquier agregado que la contenga, y
**ninguna guarda se entera**: `concesion_importes_no_negativos` está satisfecha.
Es literalmente el defecto característico del proyecto — la guarda dice "los
importes no son negativos" y lo que se incumple es "el importe es un número".

Y arrastra a la bandera. `concesion_bandera_coherente` es total sobre NULL pero
no sobre `NaN`:

```sql
INSERT ... importe=1000, ayuda_equivalente='NaN', ayuda_supera_importe=true;  -- ACEPTADO
```

porque `NaN > 1000` es `true`. La tasa de banderas blandas que `06-validation.md`
publica cuenta esa fila como una divergencia real entre ayuda e importe. La CHECK
que el brief llama "la importante" bendice el caso.

Sólo `-Infinity` se caza, y por accidente (`>= 0`).

Arreglo verificado — rechaza `NaN` e `Infinity`, acepta `0`, `1000.55`, y sigue
rechazando `-1`:

```sql
CHECK (importe           >= 0 AND importe           <> 'NaN' AND importe           < 'Infinity'
   AND ayuda_equivalente >= 0 AND ayuda_equivalente <> 'NaN' AND ayuda_equivalente < 'Infinity')
```

(`x <> 'NaN'` funciona porque en `numeric` `NaN = NaN` es `true`, al revés que en
coma flotante IEEE.)

### C2 — `0007_l1_concesiones.sql:210-218`, `:267-268` — las coordenadas de `cuarentena` **no identifican una fila de L0**: falta `page_size`

La justificación vinculante de la tabla, en su propio comentario (líneas 189-205):
*"L0 ya es la copia. Este proyecto pregunta a `l0_paginas` cuando necesita el
registro crudo de una fila en cuarentena, en vez de mantener una segunda copia"*.
Ese argumento sólo se sostiene si las coordenadas resuelven a **una** fila de L0.
No lo hacen.

Desde `0005_l0_page_size.sql` el grano de L0 es de **seis** columnas. El de
cuarentena guarda cinco de ellas y se deja justo la que `0005` existió para
añadir:

```
grano_l0          : fuente, endpoint, ventana, page_size, pagina, fetched_at
grano_cuarentena  : fuente, endpoint, ventana,            pagina, fetched_at, posicion, parser_version
```

`0005` lo dice con todas las letras: *"`pagina` no identifica nada por sí sola. La
página 3 con pageSize=200 y la página 3 con pageSize=10000 son recortes distintos
de la fuente"*. Demostrado sobre la base real: inserté dos filas legítimas de
`l0_paginas` que difieren **sólo** en `page_size`, y

```
filas_l0_que_empareja_una_sola_fila_de_cuarentena
-------------------------------------------------
                                                2
```

Y `posicion` —*"índice del registro dentro del `contenido` de esa página"*—
significa un registro distinto en cada una de las dos. La fila de cuarentena
apunta a dos sitios y no dice a cuál.

Lo que lo hace Critical y no Important: **aquí la FK sí era posible**, al revés
que con `instrumentos`. `l0_paginas_grano` es una `UNIQUE CONSTRAINT` de tabla
completa. Verificado sobre una copia de la tabla:

```sql
ALTER TABLE cuarentena_con_page_size ADD CONSTRAINT fk_l0
  FOREIGN KEY (fuente,endpoint,ventana,page_size,pagina,fetched_at)
  REFERENCES l0_paginas (fuente,endpoint,ventana,page_size,pagina,fetched_at);
-- ALTER TABLE  -> se declara sin problema

INSERT ... ventana='1999-01-01' ...;
-- ERROR: insert or update on table "cuarentena_con_page_size" violates
--        foreign key constraint "fk_l0"
```

Es decir: el único punto de esta migración donde el esquema **podía** sostener la
integridad en vez de delegarla en el parser se ha dejado pasar, y la razón por la
que no se puede declarar hoy es una columna que falta. Sin ella, una fila de
cuarentena con la ventana o el `fetched_at` mal escritos es un puntero colgante
—verificado: se acepta con `paginas_l0_apuntadas = 0`— y el registro crudo que la
tabla renunció a copiar deja de ser recuperable. La tasa de cuarentena que
publica `v_cobertura` se convierte en un número sin nada detrás.

Arreglo: añadir `page_size integer NOT NULL` a `cuarentena`, meterlo en
`cuarentena_grano`, y declarar la FK de seis columnas contra `l0_paginas_grano`.
(El brief especificó la lista de columnas sin `page_size`; esto no es un fallo de
transcripción del implementador, pero sí es el sitio donde había que verlo.)

### C3 — `0007_l1_concesiones.sql:244-251` vs `:137-157` — el conjunto cerrado de `invariante` no tiene ninguna etiqueta honesta para los rechazos que produce la tabla hermana

Los cuatro valores —`instrumento_desconocido`, `campo_obligatorio_ausente`,
`tipo_invalido`, `fecha_invalida`— cubren los fallos de **parseo**. No cubren los
rechazos de las **CHECK de `concesion`**, que el mismo fichero declara que la
fuente puede provocar:

| Fila rechazada por | Comentario del propio fichero | `invariante` disponible |
|---|---|---|
| `concesion_importes_no_negativos` (un importe negativo) | *"negativo describiría algo que dijo la fuente y que este proyecto quiere ver"* (137) | **ninguno** |
| `concesion_cod_concesion_no_vacio` (`cod_concesion = ''`) | *"si algún día faltan, es el parser el que tiene que mandar la fila a cuarentena"* (151-153) | **ninguno exacto** |
| `concesion_beneficiario_no_vacio` (`beneficiario_raw = ''`) | idem | **ninguno exacto** |

Un importe negativo es un número bien tipado: llamarlo `tipo_invalido` es
mentira. Un campo que llega **vacío** no es un campo **ausente**: el comentario
de la línea 151 dice "faltan", pero la CHECK que escribió comprueba `<> ''`, y
`campo_obligatorio_ausente` es el único cajón donde cabe — mal etiquetado.

Es la forma exacta del defecto que el brief manda buscar: *"cubría un valor de un
enumerado y dejaba otro sin cubrir, y habría forzado a registrar mal un caso
legítimo"*. Aquí el conjunto cerrado no deja nada sin rechazar —eso funciona—
pero fuerza a que casos legítimos y distinguibles se registren bajo una etiqueta
falsa. El desglose de cuarentena por invariante, que es para lo que existe la
columna, informa mal desde el primer día.

Arreglo: añadir `'importe_invalido'` y `'campo_obligatorio_vacio'` al conjunto (o
renombrar `campo_obligatorio_ausente` a algo que cubra las dos formas de "no hay
dato" y decirlo en el comentario). Sigue sin `'persona_fisica'`, que está
correctamente fuera.

---

## Important

### I1 — `0007_l1_concesiones.sql:89,93,99,101,102,104,115,116` — "un valor vacío no es un dato" se impone en 2 de 9 columnas `text NOT NULL`

Verificado: un solo INSERT mete `''` en **todas** estas a la vez y la base lo
acepta:

```
 nivel1 | instr_raw | numconv | conv | src | pv | nif
--------+-----------+---------+------+-----+----+-----
 []     | []        | []      | []   | []  | [] | []
```

Sólo `cod_concesion` y `beneficiario_raw` están protegidos. Tres consecuencias
que no son de estilo:

- **`nivel1`** (104) es la clave de agregación del libro entero:
  `05-scope-rules.md` — *"BDNS payer key: normalised `(nivel1, nivel2, nivel3)`"*.
  Un `nivel1 = ''` se convierte en un organismo propio y silencioso en
  "direct-award share by body" y en "concentration per body".
- **`nif_beneficiario`** (92) con `''` **no** cae en el cubo de no identificados:
  ese cubo se define como `nif_beneficiario IS NULL` (el propio comentario de la
  línea 92). Una fila con `''` se cuenta como identificada sin identificar a
  nadie, y la *unattributed share* que publica `v_cobertura` se queda corta.
- **`parser_version`** (116) con `''` vacía de sentido la decisión portante de la
  unidad: *"la versión del parser que produjo por primera vez estos valores"*.

### I2 — `0007_l1_concesiones.sql:105-106` — `nivel2`/`nivel3` admiten dos deletreos de "ausente" a la vez, y son parte de la clave del pagador

`NULL` y `''` conviven sin que nada los normalice. Verificado: dos filas del mismo
organismo, una con `nivel2 = ''` y otra con `nivel2 = NULL`, producen **dos claves
de pagador distintas**. El mismo organismo se parte en dos en cualquier
`GROUP BY (nivel1, nivel2, nivel3)`.

Lo que lo hace señalable y no una pega genérica: la migración **reconoce esta
trampa exacta** para `instrumento` y le dedica un párrafo entero (líneas 43-55: el
`y`/`Y` que empareja 3 de 600). `nivel1/2/3` es texto libre de la misma fuente y
no recibe el mismo cuidado. Arreglo barato:
`CHECK (nivel2 IS NULL OR nivel2 <> '')`, y lo mismo para `nivel3` — la misma
forma que `conteos_dia_error_no_vacio`, que ya está en la casa.

### I3 — `tests/test_l1_esquema.py:516-521` — el test de completitud **no** es exhaustivo: verificado por mutación

```python
518   "SELECT conname FROM pg_constraint "
519   "WHERE conrelid = to_regclass(%s) AND contype = 'c'",
```

El brief pide que *"si alguien añade una restricción sin test, la tanda se rompa"*.
Lo probé de las dos maneras, añadiendo la restricción a la migración y sin
escribirle ningún test:

```
$ # UNIQUE nueva, sin test
$ ALTER TABLE concesion ADD CONSTRAINT concesion_prueba_revision_unique UNIQUE (content_hash, fila_hash);
$ uv run pytest tests/test_l1_esquema.py -q -k Completitud
2 passed, 44 deselected          <- VERDE. La red no la ve.

$ # CHECK nueva, sin test
$ ALTER TABLE concesion ADD CONSTRAINT concesion_prueba_revision_check CHECK (id > 0);
$ uv run pytest tests/test_l1_esquema.py -q -k Completitud
E  Extra items in the left set: 'concesion_prueba_revision_check'
1 failed, 1 passed, 44 deselected  <- ROJO. Bien.
```

`contype = 'c'` deja fuera `UNIQUE` (`u`), `FOREIGN KEY` (`f`), `PRIMARY KEY` (`p`)
y `EXCLUDE` (`x`). Hoy mismo **`cuarentena_grano` está fuera de la red** (tiene
tests de rechazo propios, pero nada obliga a que los tenga), y también lo estaría
la FK de C2 en cuanto se añada. Arreglo de un carácter:
`contype IN ('c','u','f','p','x')`, o quitar el filtro.

Esto se hereda de `test_conteos.py:336` y `test_l0.py:1445`, que tienen el mismo
agujero — pero son ficheros de test, editables cuando se quiera, no una migración
congelada. Aquí sí conviene arreglarlo, y de paso allí.

### I4 — `0007_l1_concesiones.sql:169-170` + `tests/test_l1_esquema.py:546` — la última línea contra la persona física es un prefijo, y hay un test que fija la versión débil

Global Constraint 1: *"El esquema tiene que hacerlo imposible"*. `NOT LIKE '*%'`
comprueba el **prefijo**. Verificado que la base acepta:

```sql
beneficiario_raw = ' ***7919** PERSONA SINTETICA 001'   -- un espacio delante: ACEPTADO
beneficiario_raw = '7919***** PERSONA FISICA'           -- máscara que no empieza en 0: ACEPTADO
nif_beneficiario = '***7919**'                          -- ACEPTADO (esta columna no tiene guarda ninguna)
```

Medido sobre los 600 registros de `tests/fixtures/concesiones_2026-09-03.json`:
309 beneficiarios contienen `*`, los 309 empiezan por `*`, y **ninguno de los 291
nombres de organización contiene un asterisco en ninguna posición**. Es decir:
`NOT LIKE '%*%'` es estrictamente más fuerte y **no rechazaría ni un registro
legítimo** del día medido. Para una guarda cuyo propio comentario se define como
"la ÚLTIMA línea", la red más ancha que no cuesta nada es la que toca.

Lo que lo empeora: `tests/test_l1_esquema.py:546`,
`test_un_asterisco_en_medio_no_es_mascara_y_se_acepta`, **afirma activamente** que
un asterisco en medio debe aceptarse. Ese test (a) pasa exista o no la
restricción, y (b) bloquea a quien mañana quiera endurecerla. Si la intención es
que el prefijo baste, el test debería decir por qué se acepta el riesgo, no
convertirlo en un requisito.

El brief especificó `'*%'`, así que esto no es un incumplimiento de
especificación — es la decisión que había que cuestionar antes de congelarla.

### I5 — `0007_l1_concesiones.sql:210-224` — `cuarentena` no tiene ninguna guarda equivalente, y `parcial` admite la copia entera que la tabla se diseñó para no guardar

Por el argumento del propio fichero, una fila de cuarentena **es persistencia**
(líneas 162-164, 215-220). `concesion` tiene su última línea; `cuarentena` no
tiene ninguna. Verificado, las dos aceptadas sin rechistar:

```sql
parcial = '{"beneficiario":"***7919** PERSONA SINTETICA 001","importe":1000,"idPersona":9}'::jsonb
detalle = 'no pude parsear "***7919** PERSONA SINTETICA 001"'
```

El comentario dice que `parcial` es *"lo que el parser consiguió normalizar antes
de rendirse"*. Nada lo impone: `jsonb` sin restricción admite el registro crudo
completo, que es la segunda cosa que la tabla declara no hacer, y `detalle` es
texto libre donde el mensaje de diagnóstico más natural del mundo —"no pude
parsear X"— arrastra el nombre dentro. La restricción del propietario queda
sostenida sólo por la disciplina del parser en la única tabla donde el fichero
argumenta que la disciplina no basta.

Mínimo: `CHECK (detalle NOT LIKE '%*%')` y
`CHECK (parcial IS NULL OR NOT (parcial::text LIKE '%*%'))`, o una lista blanca de
claves permitidas en `parcial`.

### I6 — `0007_l1_concesiones.sql:105,108` — la nulabilidad está justificada con dos hechos falsos sobre la fixture, y los dos quedan congelados

El brief presenta los 19 campos como *"medidos"* sobre los 600 registros. Los medí:

| Columna | Comentario del fichero | Medido en 600/600 |
|---|---|---|
| `nivel2` (105) | *"la fuente lo deja vacío a menudo; no es un defecto"* | **0 nulos, 0 vacíos** — nunca falta |
| `url_br` (108) | *"la fuente lo deja vacío a menudo; no es un defecto"* | **0 nulos, 0 vacíos** — nunca falta |
| `nivel3` (106) | *"idem"* | 7 nulos = **1,2 %**; "a menudo" exagera |
| `descripcion_cooficial` (103) | *"…a menudo"* | 454 nulos = 75,7 % ✅ correcto |

La dirección del error es la segura (`NOT NULL` de menos, no de más), pero es el
lado que el encargo describe como *"deja entrar un agujero silencioso"*: si el
parser pierde `nivel2`, escribe un NULL en la clave del pagador y nadie se queja.
Y la justificación escrita en el fichero para siempre es falsa.

El informe dice: *"Copiada literalmente del brief, sin cambios. No hubo ninguna
razón para desviarme."* La razón estaba en `tests/fixtures/concesiones_2026-09-03.json`,
en el mismo repositorio, a un `json.load` de distancia. Para una migración que se
congela al aplicarse, copiar una medición sin rehacerla es el fallo de proceso de
esta tarea.

**La otra dirección está bien y conviene decirlo:** comprobé las 14 columnas
`NOT NULL` contra los 600 registros —`id`, `codConcesion`, `fechaConcesion`,
`beneficiario`, `instrumento`, `importe`, `ayudaEquivalente`, `tieneProyecto`,
`numeroConvocatoria`, `idConvocatoria`, `convocatoria`, `nivel1`, `idPersona`,
`fechaAlta`— y **las 14 vienen siempre, sin nulos y sin vacíos**. No hay ningún
`NOT NULL` de más que convierta un registro legítimo en un fallo duro.

### I7 — `0007_l1_concesiones.sql:104-106` — se descarta el "raw retained" del pagador que exigen dos specs, y esta vez **sin** explicarlo

El encargo pide comprobar que la omisión de `finalidad` esté explicada en el
fichero. Lo está, y muy bien (líneas 31-41, once líneas). Pero hay una segunda
divergencia con `01-model.md` que no recibe ni una palabra:

- `docs/superpowers/specs/storage/01-model.md:20` —
  `nivel1 nivel2 nivel3   text   payer, normalised key + raw retained`
- `docs/superpowers/specs/storage/01-model.md:84` — `nivel3_raw   text`
- `docs/superpowers/specs/ingestion/05-scope-rules.md:27` —
  *"BDNS payer key: normalised `(nivel1, nivel2, nivel3)`, raw string retained"*

La migración crea una columna por nivel, ninguna `_raw`, y **no dice si lo que se
guarda es el texto crudo o el normalizado**. Compárese con `instrumento` /
`instrumento_raw` (98-99), que guarda los dos y explica por qué. Quien lea esto
dentro de un año no puede saber cuál de las dos cosas contiene `nivel1`, y las
consecuencias son opuestas: si es el crudo, la clave normalizada que piden las dos
specs no existe y el mismo organismo se parte por variantes de grafía —la trampa
del `y`/`Y` otra vez, en la columna que agrupa el gasto—; si es el normalizado, el
crudo se pierde de L1. (Que L0 lo conserve es una respuesta defendible; hay que
escribirla, como se escribió la de `finalidad`.)

---

## Minor

### m1 — `0007_l1_concesiones.sql:107` — el 67,8 % no es de esta fixture

```sql
107   codigo_invente        text,   -- NULL en el 67,8% de los 600 registros medidos
```

Medido: **505 de 600 = 84,2 %**. Sobre los 291 registros de organización, 68,4 %.
El 67,8 % es la cifra de corpus de
`docs/superpowers/specs/ingestion/08-measurements.md:139` (6.000 concesiones, 12
días de 2025) y de `01-model.md:83`, atribuida aquí a unos 600 registros que dicen
otra cosa. Nadie decide nada a partir de este número —*"nothing depends on it"*—,
pero queda congelado como medición de algo que no midió.

### m2 — `0007_l1_concesiones.sql:230-231` — `cuarentena_ventana_es_iso` valida la forma, no la fecha

`'2026-99-99'` se acepta (verificado). Idéntico a `conteos_dia_ventana_es_iso`, así
que es coherente con la casa y no lo cuento como desviación; lo dejo anotado
porque una ventana imposible no empareja con ninguna página de L0, que es
exactamente lo que la CHECK dice evitar. `CHECK ((ventana||'')::date IS NOT NULL)`
lo cerraría en las dos tablas, en una migración aparte.

### m3 — `0007_l1_concesiones.sql:187` — "vigente" es `valid_to IS NULL`, no "válida ahora"

Dos versiones del mismo `id` con `valid_to` en el futuro pasan el índice parcial y
las dos satisfacen `valid_to > now()` (verificado: 2 filas). Un `valid_to` futuro
sólo puede salir de un bug nuestro (el cierre escribe `now()`), y las ocho tablas
de `0002` tienen la misma propiedad, así que **no es una regresión** — es la
convención de la casa. Anotado por completitud.

### m4 — `tests/test_l1_esquema.py:724` — nombre copiado de `conteos_dia`

`test_accion_valida_acepta_exactamente_los_cuatro_valores` comprueba
`cuarentena_invariante_valido`; no hay ninguna `accion` en esta tabla. Fichero de
test, editable cuando se quiera.

### m5 — append-only no lo impone el esquema

Nada impide `UPDATE`/`DELETE` sobre `concesion`. Tampoco en `l0_paginas`,
`conteos_dia` ni las ocho taxonomías: la propiedad la sostiene el código en todas
las capas. **No es un hallazgo contra esta tarea**, se anota para que conste que
se comprobó.

---

## Resumen de arreglos, por coste

**Antes de aplicar la migración (hay que editar `0007`):**

1. C1 — `<> 'NaN'` y `< 'Infinity'` en `concesion_importes_no_negativos`.
2. C2 — `page_size` en `cuarentena` y en `cuarentena_grano`, y la FK de seis
   columnas contra `l0_paginas_grano`.
3. C3 — dos valores más en `cuarentena_invariante_valido`.
4. I1/I2 — `<> ''` en las siete columnas que faltan, y `IS NULL OR <> ''` en
   `nivel2`/`nivel3`.
5. I4/I5 — `NOT LIKE '%*%'` en `beneficiario_raw`, `nif_beneficiario`, `detalle` y
   `parcial::text`.
6. I6 — corregir los comentarios de `nivel2` y `url_br`; m1, el de
   `codigo_invente`.
7. I7 — un párrafo diciendo si `nivel1/2/3` son crudos o normalizados y qué pasa
   con el "raw retained" de las specs.
8. E1 — mover el comentario de las líneas 118-122 junto a la línea 187, y escribir
   el "por qué" de las dos restricciones de hash.

**Se puede hacer en cualquier momento (ficheros de test):**

9. I3 — `contype IN ('c','u','f','p','x')` en `test_l1_esquema.py`, y de paso en
   `test_conteos.py` y `test_l0.py`.
10. I4 — retirar o reescribir `test_un_asterisco_en_medio_no_es_mascara_y_se_acepta`.
11. m4 — renombrar el test.

---

## Lo que está bien y no debería tocarse

- La decisión de **no** poner FK contra `instrumentos` está **bien fundada** y
  ahora está verificada empíricamente, cosa que el informe reconocía no haber
  hecho: PostgreSQL responde `there is no unique constraint matching given keys
  for referenced table "instrumentos"`. El comentario explica correctamente quién
  sostiene entonces la integridad (el parser, vía `instrumento_desconocido`), y el
  informe señala con honestidad que eso deja al esquema sin red para un
  `instrumento` mal emparejado. Impecable.
- La omisión de `finalidad` está explicada en el fichero con el detalle que hacía
  falta (líneas 31-41), y el razonamiento —una columna que ningún camino puede
  rellenar es una guarda satisfecha en forma de esquema— es el correcto.
- La exclusión de `'persona_fisica'` del conjunto cerrado, con su comentario, es
  exactamente lo que pedía Global Constraint 1, y
  `test_persona_fisica_no_es_un_invariante_valido` la fija.
- El razonamiento de los dos hashes en la cabecera (líneas 69-94) es la mejor
  parte del fichero: dice qué detecta cada uno, por qué mirar sólo `content_hash`
  dejaría un arreglo del parser sin escribir nada, y que la regla vive en Python
  porque no es expresable como CHECK. Eso es lo que hace falta leer dentro de un
  año.
- El aislamiento de los tests de rechazo está bien hecho, incluido el choque
  `importe=-1` / bandera que el implementador cazó y documentó en el informe.
- El informe es honesto: las tres mutaciones se reproducen con la salida que
  describe, las cifras de la tanda coinciden al test, no se aplicó nada a la 5433,
  y la sección "Dudas y riesgos" anticipa correctamente el agujero de la FK
  omitida. No encontré ninguna afirmación inflada.
~~~~~
