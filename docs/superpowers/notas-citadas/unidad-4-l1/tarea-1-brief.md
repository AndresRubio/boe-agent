# Cited excerpts — `unidad-4-l1/tarea-1-brief.md`

Source: `.superpowers/sdd/unidad-4-l1/tarea-1-brief.md`, ignored by git, last modified 2026-09-16.
Copied 2026-10-16: **only the passages tracked files cite**. Why these copies
exist, and how far to trust them: [`../README.md`](../README.md).

## Lo que la fuente realmente devuelve, medido — y en qué contradice al spec

Cited by: `migraciones/0007_l1_concesiones.sql:10-12`.

Source lines 34–102:

~~~~~text
## Lo que la fuente realmente devuelve, medido — y en qué contradice al spec

Medido sobre `tests/fixtures/concesiones_2026-09-03.json` (600 registros
reales/sintéticos, 291 organizaciones) y sobre `02-api-bdns.md`. Los campos de
un registro de `concesiones/busqueda` son **exactamente** estos diecinueve, en
los 600 registros, sin faltar ninguno:

```
id, codConcesion, fechaConcesion, beneficiario, instrumento, importe,
ayudaEquivalente, urlBR, tieneProyecto, numeroConvocatoria, idConvocatoria,
convocatoria, descripcionCooficial, nivel1, nivel2, nivel3, codigoInvente,
idPersona, fechaAlta
```

Tres hechos que el modelo de `storage/01-model.md` no refleja, y que esta
unidad resuelve como sigue. **No son opinables: están medidos.**

### (a) `finalidad` no viene en el registro. En ninguno.

`01-model.md` pone `finalidad int -> finalidad (nullable, invariant: 100%)` en
la tabla `concesion`, y `06-validation.md` exige *"`finalidad` coverage on
ingested concesiones is 100%"*. El endpoint `concesiones/busqueda` **no
devuelve ese campo**. Sí lo acepta como filtro (`finalidad=999 -> 0`), luego
BDNS lo conoce del lado servidor, pero no lo publica en la concesión.

Donde sí vive es en la **convocatoria**: `convocatorias/busqueda` acepta
`finalidad` y la concesión trae `idConvocatoria`.

**Decisión del coordinador: la columna no se crea.** Una columna que ningún
camino de código puede rellenar nunca es este proyecto en forma de esquema —
una guarda satisfecha mientras la propiedad que protege se incumple. Peor: el
invariante del 100% sobre una columna siempre NULL se satisface vacuamente o
falla siempre, y en los dos casos deja de informar. Unidad 4 guarda
`id_convocatoria`, y `finalidad` la traerá la unidad que ingiera convocatorias.
**Esto hay que recogerlo en `PROGRESS.md` como corrección al spec** (tarea 6).

### (b) `instrumento` es texto libre, no un id — y el emparejamiento exacto falla

El registro trae `"SUBVENCIÓN y ENTREGA DINERARIA SIN CONTRAPRESTACIÓN "`
(con **`y` minúscula** y espacio final). La taxonomía `instrumentos` trae
`"SUBVENCIÓN Y ENTREGA DINERARIA SIN CONTRAPRESTACIÓN "` (con **`Y`
mayúscula**). Un `==` empareja **3 de 600** registros del día de fixture (los
tres `GARANTÍA`, que coinciden literalmente) y deja 597 sin id.

Esa es la trampa completa: un emparejamiento exacto *funciona* sobre las
`GARANTÍA`, que son justo las que un test pequeño elegiría para probar el caso
interesante, y falla en silencio sobre el 99,5% restante.

**Decisión: se normaliza (casefold + colapsar espacios internos + strip) y el
id es obligatorio.** Un `instrumento` que no empareje es **cuarentena**, no un
NULL: el instrumento es lo que decide si `ayuda_equivalente` diverge de
`importe` (`02-importes.md`), o sea que es portante para el dinero. Se guardan
las dos cosas: el id emparejado y el texto crudo.

### (c) El NIF no es un campo: es el prefijo de `beneficiario`

`beneficiario` es `"J44511038 AGROGANADERIA BELLES Y BELLES SCP"`. No hay
`nifCif` en la respuesta (sí como filtro). El modelo pide `nif_beneficiario` y
`beneficiario_raw`, así que el NIF **se extrae** del prefijo. Un beneficiario
sin NIF extraíble se queda en el saldo con `nif_beneficiario` NULL (el cubo de
"no identificado" de `05-scope-rules.md`), **no** en cuarentena: la fila
sigue siendo gasto público real y su importe tiene que seguir cuadrando el
total del organismo.

Se guarda además `id_persona` (el `idPersona` de la fuente). Razón concreta,
no especulativa: `nif_beneficiario` es **inferencia nuestra** y `idPersona` es
**la clave de la propia fuente**; tenerlas las dos es lo que le permitirá a la
unidad 5 contrastar nuestra extracción contra la agrupación que hace BDNS, en
vez de creerse la suya propia.
~~~~~

## The load-bearing design decision

Cited by: `migraciones/0007_l1_concesiones.sql:10-12`, `migraciones/0007_l1_concesiones.sql:91`, `migraciones/0007_l1_concesiones.sql:158`.

Source lines 106–143:

~~~~~text
## The load-bearing design decision

**Una fila de L1 es una función de dos cosas: el registro crudo y el parser.
La detección de cambios tiene que mirar las dos.**

`05-versionado.md` dice que `content_hash` es *"hash of the source record as
fetched"*. Correcto, y es lo que detecta una corrección de la fuente. Pero si
la comparación de "¿ha cambiado esta fila?" mirase **solo** ese hash, entonces
un arreglo del parser —que es el motivo por el que existe la capa cruda— no
produciría ninguna escritura: la fuente no se ha movido, el hash coincide, y
la fila mal parseada se queda en disco tal cual mientras el replay informa
"sin cambios". El arreglo se habría desplegado y no habría arreglado nada, y
todas las guardas dirían que todo está bien.

Es el defecto característico de este proyecto por undécima vez, y la unidad 3
ya pagó su variante exacta (`total_elements` fuera de la comparación de
`guardar_pagina`).

Por eso cada versión guarda **dos** hashes:

- `content_hash` — sha256 de la forma canónica del **registro crudo**, tal y
  como lo trae L0. Detecta una corrección de la fuente.
- `fila_hash` — sha256 de la forma canónica de los **valores normalizados**.
  Detecta que el parser produce ahora algo distinto.

Y la regla es: **sin cambios ⟺ los dos hashes coinciden.** Cualquier otra cosa
cierra la versión vigente y añade una nueva. El replay **siempre vuelve a
parsear todos los registros de la ventana** — no hay red, es barato, y
saltárselo por "el crudo no se ha movido" es precisamente el agujero de
arriba.

`parser_version` queda entonces con un significado exacto y comprobable: *la
versión del parser que produjo por primera vez estos valores*. No se toca
cuando un parser nuevo produce los mismos valores, y eso no es una mentira:
sigue siendo verdad quién los produjo primero.

**Mutación obligatoria (tarea 4):** quitar `fila_hash` de la comparación.
Un test tiene que ponerse rojo. Si la tanda sigue verde, la guarda no existe.
~~~~~
