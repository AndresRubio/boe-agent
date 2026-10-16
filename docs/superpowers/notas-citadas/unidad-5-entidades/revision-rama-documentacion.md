# Cited excerpts — `unidad-5-entidades/revision-rama-documentacion.md`

Source: `.superpowers/sdd/unidad-5-entidades/revision-rama-documentacion.md`, ignored by git, last modified 2026-09-13.
Copied 2026-10-16: **only the passages tracked files cite**. Why these copies
exist, and how far to trust them: [`../README.md`](../README.md).

## M-1 (revisión de rama)

Cited by: `migraciones/0008_entidades.sql:625`.

Source lines 86–112:

~~~~~text
### M-1. `migraciones/0008_entidades.sql:598-599` afirma la definición que el mismo fichero acaba de retirar

```sql
-- El argumento que sí vale no necesita ningún ejemplo: `es_ute` está
-- definido como `forma_juridica = 'U'`, y sin NIF no hay forma jurídica
-- que mirar.
```

Sesenta y seis líneas más arriba, en el mismo bloque de comentario:

```sql
-- **`es_ute` YA NO ES `(forma_juridica = 'U')`, y esta migración no va a
-- decir que sí** (revisión ronda 2, Mayor 1).
```

Y la columna, en la línea 625, es
`es_ute boolean GENERATED ALWAYS AS (left(nif, 1) = 'U') STORED`.

Es exactamente la forma de defecto que la ronda 2 corrigió (*«La versión anterior
de este comentario afirmaba que "el resultado es idéntico"»*), reaparecida dentro
del mismo comentario que la denuncia. Y es la peor superficie posible: **el
runner verifica el checksum del fichero entero, comentarios incluidos**, así que
en cuanto `0008` se aplique esta frase no se puede corregir nunca.

**Lo que debería afirmar:** *«`es_ute` lee `left(nif, 1)`, y sin NIF no hay letra
inicial que mirar»*. El argumento —NULL se reserva para ausencia de dato— no
depende de la fórmula vieja y sobrevive intacto a la reescritura.
~~~~~

## M-2 (revisión de rama)

Cited by: `migraciones/0008_entidades.sql:912`.

Source lines 114–134:

~~~~~text
### M-2. `migraciones/0008_entidades.sql:801` cita como observada una grafía que la medición dice no haber encontrado

```sql
-- `idPersona` -- en cuatro idiomas y con cinco familias de mojibake
-- (`ESPAÃ‘OLA`, `ESPAÐOLA`, `ESPA&XD1OLA`...).
```

`_medido.md` Q1, sobre los 5.867 registros: *«**No he encontrado** la grafía
`ESPA&XD1OLA` que cita `05-scope-rules.md`; no digo que no exista, digo que no
está en estos 5.867 registros.»* Las cinco familias medidas son `ESPA¿OLA` (81,
`U+00BF`), `ESPAÃ¿OLA` (49), `ESPAÐOLA` (43), `ESPAÃ'OLA COMITÃ‰…` (9) y
`ESPAÃ?OLA` (4).

Los tres ficheros de spec que tocaban este punto anotaron la ausencia
(`05-scope-rules.md:5`, `08-measurements.md:22`, `03-entidades.md:50`). El único
fichero del repositorio que **no se puede editar una vez aplicado** es el que
reproduce la grafía retirada como si fuera una de las cinco.

**Lo que debería afirmar:** tres ejemplos tomados de las cinco familias
efectivamente medidas, y ninguna mención de `ESPA&XD1OLA` salvo para decir que
no se reprodujo.
~~~~~

## M-6 (revisión de rama)

Cited by: `tests/fixtures/README.md:379`.

Source lines 208–233:

~~~~~text
### M-6. `tests/fixtures/README.md:330-331` describe un hueco que la integración cerró

```
   **`boe_agent.nif.tiene_forma_de_persona_fisica` tiene este mismo hueco**
   y su arreglo es una tarea de `src/`; aquí se cubre sin tocarlo.
```

Falso en `6f2279c`. `src/boe_agent/nif.py:345` es
`DNI.match(nif) or NIE.match(nif) or K.match(nif) or L.match(nif) or M.match(nif)`,
y `tests/test_nif.py::TestTieneFormaDePersonaFisica::test_dni_nie_k_l_m_son_forma_de_persona_fisica_cif_no`
lo fija. La integración corrigió las otras dos copias de esta afirmación —
`tests/fixtures/guarda_persona_fisica.py:55-61` («I-3/I-4 … ese predicado
reconoce K/L/M desde la ronda de arreglo 1 de la tarea 1») y
`migraciones/0008_entidades.sql:486-492` (I-4) — y dejó el README, que es el
fichero al que los dos remiten al lector.

Y la corrección no es sólo «ya está arreglado»: el hueco **residual** es más
estrecho y más interesante que el que el README describe. Es sólo un K/L/M con
carácter de verificación **numérico** (`K12345678`), que el RGAT no reconoce como
K/L/M y que la guarda de fixturas marca igual, por prefijo, a propósito
(`test_poblaciones.py:185-218`, `TestLaGuardaDeFixturasEsMasAnchaAProposito`).

**Lo que debería afirmar:** que `boe_agent.nif.tiene_forma_de_persona_fisica`
reconoce K/L/M desde la ronda de arreglo 1 de la tarea 1, que la absorción de
este corte **no** fue completa y que lo que queda es deliberado: la guarda es más
ancha porque decide qué se comitea a git.
~~~~~

## M-9 (revisión de rama)

Cited by: `migraciones/0008_entidades.sql:837`.

Source lines 276–298:

~~~~~text
### M-9. `migraciones/0008_entidades.sql:753-764`: el comentario abre describiendo un `btrim` que no está, y se corta a mitad de frase

```sql
  -- Revisión, m1: `btrim` y no `<> ''` a secas. La primera versión heredó
  …
  -- espejo más débil que el original no es un espejo. `btrim` quita
  -- El predicado es "contiene al menos un carácter que no sea espacio en
  -- blanco", y no un `btrim(...) <> ''`: `btrim` sin segundo argumento
  -- quita **sólo espacios** …
  CONSTRAINT entidad_nombre_preferido_no_vacio
    CHECK (nombre_preferido ~ '[^[:space:]]'),
```

Dos defectos en un bloque de doce líneas, y el fichero se congela por checksum:

1. la primera frase anuncia `btrim`, y el párrafo final explica que el predicado
   es una clase POSIX **y no** un `btrim`. La restricción real no contiene
   `btrim`. La apertura describe una versión intermedia del código;
2. la línea 759 termina en «`btrim` quita» y la siguiente arranca una frase
   nueva. Es un fragmento huérfano de una edición a medio aplicar.

**Lo que debería afirmar:** *«Revisión, m1: una clase POSIX y no `<> ''` a
secas»*, y el fragmento «`btrim` quita» suprimido.
~~~~~

## M-11 (revisión de rama)

Cited by: `migraciones/0008_entidades.sql:72`, `docs/superpowers/specs/storage/03-entidades.md:42`.

Source lines 335–366:

~~~~~text
### M-11. `docs/superpowers/specs/storage/03-entidades.md:7-32` describe el esquema de `entidad` como pendiente cuando ya está escrito

El bloque sigue siendo:

```
entidad
  nif                text PK
…
entidad_nombre                  every observed spelling
  nif    text -> entidad
```

con una nota encima (`:26-32`): *«**This schema is pending the amendment
below.** … The exact column design is the schema task's job, not this
document's»*.

En `6f2279c` la tarea del esquema ya entregó: `0008` da a `entidad` una PK
`clave` generada (`'nif:' || nif` / `'idp:' || id_persona`), columnas `nif`,
`id_persona`, `nombre_preferido_fuente`, y `entidad_nombre` referencia
`entidad_clave -> entidad(clave)`, no `nif`. La propia migración lo dice
(`0008:821-826`): *«Diferencia con `03-entidades.md` … el spec escribe `nif text
-> entidad`. Aquí la referencia es `entidad_clave -> entidad(clave)`»*.

`AGENTS.md:229` dice que `docs/superpowers/specs/` **es la fuente de verdad**.
Hoy la clave real de la dimensión sólo está escrita dentro de un comentario de
migración, y la fuente de verdad describe una clave que ninguna tabla tiene, con
una promesa de que alguien la diseñará.

**Lo que debería afirmar:** el bloque con `clave` como PK, `nif` e `id_persona`
nullables, `nombre_preferido_fuente`, y `entidad_nombre.entidad_clave`; y la
nota reescrita como «amended and implemented 2026-09-13, `0008`» en vez de
«pending».
~~~~~

## m-2 (revisión de rama)

Cited by: `tests/fixtures/README.md:294`.

Source lines 380–392:

~~~~~text
### m-2. `tests/fixtures/README.md:270` cita un test que no existe

*«La resta la comprueba `test_la_aritmetica_del_dia_cuadra`.»*

```
$ uv run pytest "tests/fixtures/test_poblaciones.py::test_la_aritmetica_del_dia_cuadra" --collect-only -q
(no match in any of [<Module test_poblaciones.py>])
no tests collected in 0.04s
```

Lo más parecido que existe es
`test_poblaciones.py:818 test_la_declaracion_del_dia_es_internamente_coherente`
y `:842 test_las_paginas_declaradas_suman_lo_recibido`.
~~~~~

## m-3 (revisión de rama)

Cited by: `tests/fixtures/README.md:130`.

Source lines 394–402:

~~~~~text
### m-3. `tests/fixtures/README.md:113` y `:120`: «cuatro sitios» son al menos seis

*«El 309 de esta fixtura está cableado en cuatro sitios … Quitar una de las
cuatro copias no se nota, porque **las otras tres** siguen sosteniendo la
constante en silencio.»* El párrafo se abre con «Y hay un sitio más que
actualizar del que esta lista solía decir», así que la cuenta se revisó en esta
rama y aun así quedó corta. Faltan `tests/test_parseo_concesiones.py:325`
(`assert len(personas) == 309`, que ya existía en `fba2a32`) y
`tests/test_entidades_esquema.py:1371`, que **esta rama añadió**.
~~~~~

## m-4 (revisión de rama)

Cited by: `tests/fixtures/README.md:434`.

Source lines 404–412:

~~~~~text
### m-4. `tests/fixtures/README.md:354` describe la adjudicación con dos campos y tiene tres

*«`ENTIDADES_SIN_NIF_REVISADAS` es esa adjudicación escrita — `idPersona` →
(primer token, **forma jurídica observada**)»*. Es
`dict[int, tuple[str, str, str]]`
(`guarda_persona_fisica.py:178`), y el campo omitido es precisamente la
**huella**, que es lo que `_lecciones.md:187-196` registra como la lección
(«anclar a un identificador estable no ancla el contenido»). El propio README lo
escribe bien sesenta líneas después (`:420-424`, «con **tres** campos»).
~~~~~

## m-5 (revisión de rama)

Cited by: `tests/fixtures/README.md:363`.

Source lines 414–420:

~~~~~text
### m-5. `tests/fixtures/README.md:321-322` cita los patrones con `$` después del arreglo a `\Z`

*«DNI (`^[0-9]{8}[A-Z]$`), NIE (`^[XYZ][0-9]{7}[A-Z]$`)»*. Las seis expresiones
públicas de `boe_agent.nif` terminan en `\Z` desde la integración (I-2/I-7), y
el motivo por el que se cambiaron es justo que `$` de Python no es `$` de POSIX.
Un lector que copie esos literales del README reintroduce el defecto que la rama
cerró.
~~~~~

## m-6 (revisión de rama)

Cited by: `docs/superpowers/specs/ingestion/00-decisions.md:36`.

Source lines 422–434:

~~~~~text
### m-6. `docs/superpowers/specs/ingestion/00-decisions.md:31-33` atribuye a O2 un alcance que O2 no escribe

*«**For BOE, this is unchanged.** BOE's masked-NIF awardees still go to one
synthetic "unidentified recipient" per source — BOE carries no field equivalent
to `idPersona`, and this amendment was not measured there and does not extend
there.»*

El razonamiento es correcto y está dicho en voz alta, pero el texto de O2 en
`PLAN.md` **no acota la enmienda a BDNS**: dice «una entidad por `idPersona`» sin
más. El acotamiento es una lectura de la unidad 5, no una palabra del
propietario. Dado que una decisión mal registrada pasa a ser la decisión,
conviene marcarlo: *«reading of O2 by unit 5 (not O2's own words): BOE has no
`idPersona`, so nothing there changes»*.
~~~~~

## m-11 (revisión de rama)

Cited by: `docs/superpowers/specs/storage/03-entidades.md:202`.

Source lines 465–471:

~~~~~text
### m-11. `docs/superpowers/specs/storage/03-entidades.md:120` presenta la premisa refutada como diseño previsto

El bloque rotulado *«The design intended for whenever `tipo_entidad` is built»*
sigue conteniendo `Q V -> curated exception list; unresolved -> sin_clasificar`.
La prosa inmediatamente posterior (`:125-131`) refuta la curación de `V` con su
denominador, así que el daño está contenido, pero el bloque que alguien copiará
sigue diciendo lo contrario de la conclusión.
~~~~~

## m-14 (revisión de rama)

Cited by: `docs/superpowers/specs/ingestion/IMPLEMENTATION-ORDER.md:57`, `docs/superpowers/specs/storage/IMPLEMENTATION-ORDER.md:34`.

Source lines 489–497:

~~~~~text
### m-14. Los dos criterios de «hecho cuando» no mencionan la cifra que O1.3 hace obligatoria

`ingestion/IMPLEMENTATION-ORDER.md:53` y `storage/IMPLEMENTATION-ORDER.md:25-28`
dicen ambos «unattributed share is computable/queryable». El propietario, en
O1.3, manda además **contar y publicar** la población `nif IS NOT NULL AND
forma_juridica IS NULL`. La unidad la implementa
(`entidades.py:1080 cuota_de_nif_sin_forma_juridica`) y la imprime, y ningún
criterio de aceptación la nombra: hoy se podría retirar esa cuota y las dos
puertas de «hecho cuando» seguirían verdes.
~~~~~
