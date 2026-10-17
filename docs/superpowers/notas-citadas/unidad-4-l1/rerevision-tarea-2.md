# Cited excerpts — `unidad-4-l1/rerevision-tarea-2.md`

Source: `.superpowers/sdd/unidad-4-l1/rerevision-tarea-2.md`, ignored by git, last modified 2026-09-16.
Copied 2026-10-16: **only the passages tracked files cite**. Why these copies
exist, and how far to trust them: [`../README.md`](../README.md).

## I2 — el test 5 y la comparación que dice vigilar

Cited by: `tests/db/test_paginas_redactadas.py:1149`, `tests/db/test_paginas_redactadas.py:1153`, `tests/db/test_paginas_redactadas.py:1207`.

Source lines 127–223:

~~~~~text
## I2 — el test 5 y la comparación que dice vigilar

**PARCIALMENTE ABIERTO** — el docstring es honesto tal y como está escrito,
pero **sí hay una mutación evidente y realista que invalida esta aserción
por su propia comparación**, y no está cubierta.

**Primera comprobación (docstring, literal):** leí
`tests/test_l0.py:1300-1349`. Dice, literalmente:

> "Dicho sin adornos: con `_recorte_vigente` compartida y la guarda de M2
> dentro de `leer_ventana`, **no encontré ninguna mutación realista que
> ponga esta aserción concreta en rojo por sí misma** sin que algo lance
> antes. [...] pero, siguiendo la nota del coordinador: **no se presenta
> como un test validado por mutación**, porque no lo está."

Esto coincide exactamente con lo que el report declara, sin adornos ni
maquillaje. Esta parte: **conforme**.

**Segunda comprobación (¿hay una mutación que sí lo validaría?): sí la
hay.** El argumento del docstring es: como `cobertura()` y `leer_ventana`
comparten `_recorte_vigente`, "los dos lados del `==` salen del mismo
`recorte.filas`" y por tanto no pueden divergir. Eso es **falso** desde la
ronda 1/2: `cobertura()` llama a `_recorte_vigente(con_contenido=False)` y
`leer_ventana` llama a `_recorte_vigente(con_contenido=True)` — son **dos
invocaciones separadas**, cada una con su propia consulta SQL y su propia
lista de columnas escrita a mano
(`src/boe_agent/db/paginas_redactadas.py:840-850`). Lo único que la elección conjunta en
el mismo `if` protege es **qué tipo de fila sale** (con o sin
`contenido`) — no protege el **orden de columnas dentro de cada rama**
frente al orden de campos de su propio `NamedTuple`.

Probé exactamente eso: intercambié el orden de `registros` y
`registros_descartados` **solo en la rama `con_contenido=False`** (la que
usa `cobertura`), dejando intacto el orden de campos de
`_FilaVigenteSinContenido` y sin tocar la rama `con_contenido=True`:

```python
columnas = sql.SQL(
    "pagina, registros_descartados, registros, total_elements, "  # MUTACION
    "fetched_at, source_url"
)
```

```
$ uv run pytest tests/test_l0.py -k TestLeerVentana -v
...
FAILED tests/test_l0.py::TestLeerVentana::test_leer_ventana_y_cobertura_cuentan_lo_mismo
assert 291 == 309
 +  where 291 = len(leer_ventana(...))
 +  and 309 = cobertura(...)["registros"]
2 failed, 6 passed, 57 deselected
```

Se pone rojo **por la comparación exacta que el test declara vigilar**
(`assert len(leer_ventana(...)) == cobertura(...)["registros"]`), no por
una excepción. `leer_ventana` (rama `con_contenido=True`, no tocada) sigue
devolviendo el recuento correcto de organizaciones (291); `cobertura()`
(rama mutada) empieza a reportar el recuento de descartes (309) como si
fueran `registros`, porque el nombre del campo y la columna física que
realmente ocupa esa posición se desincronizaron **dentro de una sola
rama** — algo que `TestRecorteVigenteTiposDeFila` (los tests nuevos de la
ronda 2) no comprueba: esos tests verifican que `.contenido` esté presente
o ausente según corresponda, pero no verifican que `.registros` y
`.registros_descartados` tomen el valor correcto (con un solo registro y
`descartados=5`, una aserción de una línea los habría distinguido).

Corrí la tanda completa con esta mutación activa para ver el alcance real:

```
$ uv run pytest -q
12 failed, 294 passed, 8 deselected
```

La mutación **sí la detecta el resto de la suite** (varios tests
preexistentes de `TestCoberturaReconcilia`, `TestIngerirDia`, BDD de la
unidad 2, etc. también caen), así que no es una regresión que se cuele en
silencio por completo. Pero la pregunta de I2 no es esa: es si **este
test concreto** tiene poder de detección propio, por su comparación, y la
respuesta es que sí lo tiene — contradiciendo la frase central del
docstring ("no encontré ninguna mutación realista...", "es
estructuralmente imposible hoy que el recorte cuente distinto según por
dónde se mire").

**Qué falta para cerrar esto:** o bien (a) corregir el docstring para que
no afirme una imposibilidad estructural que no es cierta — la afirmación
correcta es "mientras las dos ramas de `_recorte_vigente` deriven sus
columnas de la misma lista/fuente, no pueden divergir", que hoy no es el
caso porque son dos cadenas SQL escritas a mano por separado —, o bien
(b) añadir a `TestRecorteVigenteTiposDeFila` una aserción que compruebe
`.registros`/`.registros_descartados`/`.total_elements`/`.pagina` con
valores que los distingan entre sí (ya lo hace para `.contenido`), lo que
además volvería a I2 un test **sí validado por mutación** en vez de
documentación sin red. Cualquiera de las dos cierra el hallazgo; ahora
mismo no se ha hecho ninguna.

Mutación revertida (`diff` limpio contra `c15352f`), tanda de vuelta en
`306 passed, 8 deselected`.
~~~~~

## Ronda 3 — I2 reabierto, causa raíz atacada

Cited by: `tests/db/test_paginas_redactadas.py:1149`, `tests/db/test_paginas_redactadas.py:1153`, `tests/db/test_paginas_redactadas.py:1207`, `PROGRESS.md:2021`.

Source lines 313–485:

~~~~~text
## Ronda 3 — I2 reabierto, causa raíz atacada

**Commit revisado:** `12588f6` (diff `c15352f..12588f6`).

Método idéntico al resto de esta re-revisión: mutaciones propias,
restaurando desde copia limpia entre cada una, worktree confirmado sin
diferencias contra `12588f6` al terminar.

### Paso 1 — ¿está la evidencia de mi propio contraejemplo, y es la mía?

Leí el diff (`git diff c15352f..12588f6 -- tests/test_l0.py`) y el report
actualizado. El docstring nuevo de
`test_leer_ventana_y_cobertura_cuentan_lo_mismo` cita:

```
FAILED test_leer_ventana_y_cobertura_cuentan_lo_mismo
assert 291 == 309
 +  where 291 = len(leer_ventana(...))
 +  and 309 = cobertura(...)["registros"]
```

exactamente los números que yo obtuve en la ronda anterior con la misma
mutación (intercambiar `registros`/`registros_descartados` solo en la
lista de columnas de la rama `con_contenido=False`), y el report
(`tarea-2-report.md`, sección "Punto 1") describe el mismo procedimiento:
reproducirla primero sobre el código de la ronda 2, ver el rojo por
comparación, revertir, y solo entonces tocar el diseño. La cifra 291/309
es específica de los datos de la fixture (291 organizaciones, 309
personas físicas del día `2026-09-03`) y no es adivinable por casualidad,
así que la doy por una reproducción genuina de mi hallazgo, no por una
cita de mi informe sin volver a correrlo. **Evidencia presente y es la
mía.**

### Paso 2 — ¿es la mutación ya inexpresable, y hay otra forma de desincronizar SELECT y fila?

Leí el arreglo de raíz (`src/boe_agent/db/paginas_redactadas.py:695-756, 866-878`):
`_FilaVigenteSinContenido` ya no se declara aparte, se genera con
`NamedTuple(..., [(c, tipo) for c in _FilaVigenteConContenido._fields if
c != "contenido"])`, y `_recorte_vigente` ya no escribe la lista de
columnas: `columnas = sql.SQL(", ").join(sql.Identifier(c) for c in
fila_cls._fields)`. La construcción de la fila (`fila_cls(*f)`) y el
`SELECT` comparten literalmente el mismo iterable (`fila_cls._fields`),
así que no queda una segunda lista de texto que editar por separado.

**Intento 1 — la mutación original, tal cual.** Ya no hay una cadena
`"pagina, registros, registros_descartados, ..."` por rama que tocar:
esa cadena no existe en el código de `12588f6`. Confirmado por lectura y
por `grep -n "registros, registros_descartados" src/boe_agent/db/paginas_redactadas.py`
→ sin resultados.

**Intento 2 — la aproximación más cercana (la que prueba el propio
report): reordenar la declaración de campos dentro de
`_FilaVigenteConContenido`.** La reproduje yo mismo, no me fié de la cifra
del report:
```python
class _FilaVigenteConContenido(NamedTuple):
    pagina: int
    registros_descartados: int  # orden intercambiado
    registros: int
    total_elements: int
    ...
```
```
$ uv run pytest -q
307 passed, 8 deselected, 72 warnings in 24.90s
```
Verde entero, confirmado. Reordenar los campos mueve el `SELECT` (que
pide `fila_cls._fields`) y la posición de desempaquetado a la vez: no se
puede desincronizar nombre y columna reordenando solo la declaración.

**Intento 3 — busqué una forma distinta, no solo la del report.** Si en
vez de tocar la declaración se toca la línea compartida que arma
`columnas`, forzando un orden distinto al de `fila_cls._fields` para la
propia consulta (`sorted(fila_cls._fields)` en vez de `fila_cls._fields`,
dejando intacto el desempaquetado `fila_cls(*f)`), sí se puede volver a
desincronizar SELECT y fila -- pero el resultado no se parece al
contraejemplo original:
```
$ uv run pytest -q
40 failed, 267 passed, 8 deselected
```
Con esta mutación, `test_leer_ventana_y_cobertura_cuentan_lo_mismo` sí
cae, pero **por excepción**, no por su comparación:
```
boe_agent.db.paginas_redactadas.CoberturaIrreconciliable: las 3 páginas vigentes de la
ventana '2026-09-03' a pageSize=200 declaran totalElements distintos (de
71 a 115): conviven observaciones de dos estados de la fuente...
```
Al desordenar *todas* las columnas (no solo dos relacionadas), el propio
`total_elements` cae en una posición equivocada y dispara la guarda del
paso 2 antes de llegar al `==` -- exactamente el patrón que ya vimos con
la mutación "quitar `DISTINCT ON`" en la revisión original: cuanto más
grande y menos quirúrgica la mutación, más pronto salta una guarda previa
por excepción. Y el coste de expresar esta mutación ya no es un
intercambio de dos nombres en una cadena de texto: es reemplazar
`fila_cls._fields` por una fuente distinta en la única línea que arma la
consulta, un cambio mucho más visible y con un radio de 40 tests, no 2.
No cuenta como "la misma clase de contraejemplo hecha de otra forma": es
un contraejemplo distinto, mucho más ruidoso, y no reabre nada porque
falla por excepción.

No encontré ninguna otra vía de mutación de una sola línea que preserve
"cambio quirúrgico, silencioso, solo dos campos relacionados" y a la vez
desincronice SELECT de fila: cualquier intento de dar a una sola rama un
orden distinto al de `fila_cls._fields` exige volver a escribir una
lista de columnas propia para esa rama -- es decir, deshacer el arreglo
de raíz, no encontrar un hueco en él.

**Conclusión del paso 2: sí, mi contraejemplo original ya no es
expresable** con un cambio de tamaño comparable, y no encontré una forma
distinta de lograr el mismo efecto (fallo silencioso, aislado, por
comparación) que no requiera deshacer el arreglo.

### Paso 3 — ¿la afirmación del docstring está bien acotada?

Leí el docstring completo de `test_leer_ventana_y_cobertura_cuentan_lo_mismo`
(`tests/test_l0.py:1300 y ss.`, sección "Lo que esto sí permite afirmar,
con la evidencia al lado"). Dice, literalmente:

> "Para la clase de divergencia que la re-revisión encontró -- nombre de
> campo y columna física desincronizados dentro de una sola rama -- hoy
> es estructuralmente imposible, porque ya no hay una segunda lista de
> texto que pueda desincronizarse: se comprobó intentando la mutación
> análoga más cercana (arriba) y observando que la tanda completa se
> queda en verde. Esto **no** es la afirmación más amplia de que ninguna
> mutación futura pueda romper esta comparación por ningún otro camino
> -- esa es precisamente la clase de afirmación que este mismo docstring
> aprendió a no hacer sin haberla puesto a prueba."

Esto es exactamente la corrección que hacía falta. La primera vez el
defecto no era la honestidad sino la fuerza: "no encontré ninguna" se
escribió como "no existe ninguna" (universal). Ahora la afirmación de
imposibilidad se acota explícitamente a **una clase concreta** de
divergencia (columna física y nombre de campo desincronizados dentro de
una rama), lleva la comprobación al lado (la mutación análoga, con su
salida), y **descarta por nombre** la versión universal en vez de
dejarla implícita. Mi propio intento 3 (el `sorted()`) es justo el tipo
de contraejemplo que la versión universal habría tenido que descartar
también, y el docstring ya se cubre de eso al no reclamarla. La
afirmación, tal y como está escrita ahora, no pasa de lo que la evidencia
sostiene.

### Tanda y ficheros

```
$ uv run pytest -q
307 passed, 8 deselected, 72 warnings in 23.92s
```

Confirmado (306 de la ronda 2 + 1 test nuevo de defensa en profundidad,
`test_los_campos_numericos_no_se_confunden_entre_si`, que también cayó
correctamente bajo mi mutación del intento 3, junto con casi toda la
suite).

```
$ git diff --name-only c15352f..12588f6
src/boe_agent/db/paginas_redactadas.py
tests/test_l0.py
```

Solo esos dos, y solo esos dos en toda la rama (`06b7b75..12588f6`).

### Veredicto de la ronda 3

**I2 — CERRADO.** El contraejemplo que reabrió el hallazgo ya no es
expresable sin deshacer el arreglo de raíz (confirmado intentando
reproducirlo y buscando alternativas), y la afirmación del docstring
quedó acotada a la clase de divergencia que realmente se comprobó, con
la evidencia al lado y la versión universal descartada por nombre. No
hay hallazgo nuevo: el `sorted()` del intento 3 no es una regresión --
es una mutación deliberadamente distinta que confirma, por su propio
fracaso en llegar a la comparación, que la clase de fallo original ya no
existe.
~~~~~
