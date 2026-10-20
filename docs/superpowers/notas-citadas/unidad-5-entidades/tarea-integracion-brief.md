# Cited excerpts — `unidad-5-entidades/tarea-integracion-brief.md`

Source: `.superpowers/sdd/unidad-5-entidades/tarea-integracion-brief.md`, ignored by git, last modified 2026-09-13.
Copied 2026-10-16: **only the passages tracked files cite**. Why these copies
exist, and how far to trust them: [`../README.md`](../README.md).

## I-1 (integración)

Cited by: `tests/apoyo/migracion_texto.py:290`, `migraciones/0008_entidades.sql:595`, `tests/db/test_entidades_esquema.py:1148`, `tests/dominio/test_nif.py:134`, `tests/dominio/test_nif.py:160`, `tests/dominio/test_nif.py:283`, `tests/dominio/test_nif.py:338`, `tests/dominio/test_nif.py:495`.

Source lines 24–43:

~~~~~text
### I-1 — `forma_juridica` está escrita dos veces y **ya discrepa** (Mayor)

- Python (`src/boe_agent/nif.py`) devuelve `nif[0]`, siempre.
- SQL (`migraciones/0008_entidades.sql`, columna generada) devuelve **NULL** fuera de
  las diecisiete letras de la Orden EHA/451/2008.

No es un riesgo futuro: **hoy dan respuestas distintas para el mismo NIF.** Y no es
cosmético, porque la decisión del propietario O1.3 depende de esa columna: la
población que hay que **contar** es `nif IS NOT NULL AND forma_juridica IS NULL`.
Si Python nunca devuelve NULL, cualquier cifra calculada por el lado de Python
publica un cero donde hay gente.

Una sola definición. Y **fíjala con un test de texto contra la migración**, no con
un test de comportamiento: `tests/migracion_texto.py` existe justo para esto y ya lo
usan tres módulos. Recuerda por qué: *los tests de comportamiento no pueden detectar
una duplicación*, porque dos copias se comportan igual hasta el día exacto en que
divergen — sólo que aquí ese día ya llegó.

El docstring de `forma_juridica` avisa además de un `CHECK ~ '^[A-Z]$'` **que nadie
escribió**: nombra un peligro que no existe y calla el que sí. Corrígelo.
~~~~~

## I-2 (integración; cited as «I-2/I-7»)

Cited by: `migraciones/0008_entidades.sql:760`, `tests/db/test_entidades_esquema.py:835`, `tests/db/test_entidades_esquema.py:891`, `tests/dominio/test_nif.py:360`, `tests/fixtures/README.md:366`.

Source lines 45–62:

~~~~~text
### I-2 — `$` de Python no es `$` de POSIX (Mayor)

`boe_agent.nif` acepta `'Q2866001G\n'`; la base de datos no. En Python `$` empareja
antes de un salto de línea final; el `~` de POSIX, no. Usa `\Z`.

Es **la forma exacta del peor Crítico de la unidad 4**: el espejo en Python de una
`CHECK` discrepando de la `CHECK` real. Allí abortó una ventana entera, para siempre,
en cada reintento.

Atenuante medido que **no** lo cierra: `extraer_nif` parte de
`beneficiario.split()[0]` y `.split()` corta por espacios, así que por esa vía no
llega un `\n`. Pero las tres expresiones son **públicas** y `u5/esquema` ya las usa
como oráculo contra el esquema.

`u5/esquema` dejó un test que se **retira solo** cuando arregles esto. Un test que
deja de probar en silencio es el defecto de la casa con cara de amable:
**compruébalo, y si no se retira limpiamente, arréglalo o bórralo.** No lo dejes
medio vivo.
~~~~~

## I-3 (integración)

Cited by: `tests/dominio/test_nif.py:261`, `tests/dominio/test_nif.py:316`, `tests/fixtures/README.md:384`, `tests/fixtures/guarda_persona_fisica.py:64`, `tests/fixtures/guarda_persona_fisica.py:354`, `tests/fixtures/test_poblaciones.py:201`.

Source lines 64–72:

~~~~~text
### I-3 — la mitad K/L/M no tiene caso negativo (Mayor)

Sustituir las tres expresiones citadas por un `nif[0] in ("K","L","M")` pelado deja
la suite **verde**. Y dar la vuelta a `K12345678` / `L00000000` / `M99999999` —
valores que `extraer_nif` produce de verdad— es justo donde las dos ramas decían
cosas distintas: «organización» en una, «sospechoso» en la otra.

Escribe los casos negativos, y **prueba que la discrepancia entre ramas ya no puede
volver**.
~~~~~

## I-4 (integración)

Cited by: `migraciones/0008_entidades.sql:503`, `tests/db/test_entidades_esquema.py:1134`, `tests/fixtures/README.md:384`, `tests/fixtures/README.md:385`, `tests/fixtures/guarda_persona_fisica.py:64`.

Source lines 74–80:

~~~~~text
### I-4 — afirmaciones obsoletas sobre el predicado

Dos ficheros que venían de `u5/esquema` afirman que el predicado «sólo mira DNI y
NIE». Desde el arreglo de K/L/M es falso. Bárrelos y arregla los que encuentres —
y barre también **el vocabulario**, no sólo las cifras: en esta unidad, una premisa
sin ningún número («resolve via a curated exception list») sobrevivió a un barrido
impecable de cifras, porque no había nada que grepear.
~~~~~

## I-6 (integración)

Cited by: `migraciones/0008_entidades.sql:595`, `migraciones/0008_entidades.sql:598`, `docs/superpowers/specs/ingestion/IMPLEMENTATION-ORDER.md:56`, `docs/superpowers/specs/storage/IMPLEMENTATION-ORDER.md:33`, `tests/db/test_entidades.py:366`.

Source lines 90–94:

~~~~~text
### I-6 — los siete pendientes de la tarea 2, y `m-5` de la tarea 1

Léelos en `tarea-2-report-arreglo-1.md` y en `rerevision-tarea-1.md`. Para cada uno:
**arréglalo, o escribe en una línea por qué se queda**. Lo que no puedas cerrar aquí
lo nombras para `PROGRESS.md`; lo que no se nombra, se pierde.
~~~~~

## I-7 (integración; cited as «I-2/I-7»)

Cited by: `migraciones/0008_entidades.sql:760`, `tests/db/test_entidades_esquema.py:835`, `tests/db/test_entidades_esquema.py:891`, `tests/dominio/test_nif.py:360`, `tests/fixtures/README.md:366`.

Source lines 133–147:

~~~~~text
### I-7 — `nif.py` y `0008` se arreglan **a la vez**, y en ese orden

La re-revisión de la tarea 2 lo midió: cambiar `$` por `\Z` en `nif.py` (I-2) pone
rojos **dos** tests del esquema, no uno — el que se retira solo (que falla
ruidosamente, con su propia instrucción, y eso está bien) y
`test_la_check_lleva_exactamente_los_tres_patrones_del_modulo`.

Así que **no son dos arreglos, es uno**. El informe de la ronda 2 de la tarea 2 deja
la receta exacta de qué tocar en `0008`; síguela.

Y la ventana es real: `0008` **sólo** se puede seguir editando porque no se ha
aplicado nunca en ninguna base de datos. Si alguien la aplicara antes de esto, este
arreglo costaría un `0009` — y `0009` ya tiene dos candidatos compitiendo por él
(el índice de `concesion (fecha_concesion)` y el arreglo de
`sin_observacion_vigente`). **No apliques `0008`.**
~~~~~
