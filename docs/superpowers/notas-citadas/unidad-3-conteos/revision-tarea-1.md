# Cited excerpts — `unidad-3-conteos/revision-tarea-1.md`

Source: `.superpowers/sdd/unidad-3-conteos/revision-tarea-1.md`, ignored by git, last modified 2026-09-16.
Copied 2026-10-16: **the whole file**. Why these copies
exist, and how far to trust them: [`../README.md`](../README.md).

## The whole file

Cited by: `tests/db/test_conteos.py:9-10`, `tests/db/test_conteos.py:97`, `tests/db/test_conteos.py:198`, `tests/db/test_conteos.py:228`, `tests/db/test_conteos.py:286`, `tests/db/test_conteos.py:340`, `tests/db/test_conteos.py:375`, `tests/db/test_conteos.py:426`, `tests/db/test_conteos.py:438`, `tests/db/test_conteos.py:504`, `tests/db/test_conteos.py:542`, `tests/db/test_conteos.py:640`, `tests/db/test_conteos.py:647`, `tests/db/test_conteos.py:673`, `migraciones/0006_conteos_dia.sql:97`, `PROGRESS.md:1195`, `PROGRESS.md:1280`, `PROGRESS.md:1340`.

Source lines 1–824:

~~~~~text
# Revisión — unidad 3, tarea 1: el libro de conteos y su módulo

Revisor en solo lectura. No se ha tocado ningún fichero del repositorio salvo
este documento (`git status --porcelain` limpio, `git diff HEAD` vacío sobre
`migraciones/`, `src/` y `tests/`). Las mutaciones se ejecutaron sobre una copia
del árbol en el scratchpad y las sondas contra bases de datos desechables; cada
una se etiqueta **EJECUTADA** con lo observado, o **SOSPECHA** cuando solo se
razona.

> **Nota de método, porque casi me cuela a mí el mismo defecto que reviso.** Mi
> primer arnés de mutación daba "20 passed" en las siete mutaciones. Uniforme de
> más. Resultó que el venv tiene `boe_agent` instalado en modo editable
> (`_editable_impl_boe_agent.pth` → `/Users/autobot/…/boe-agent/src`), así que
> los tests de la copia importaban el módulo **del repositorio real** y
> `DIRECTORIO_POR_DEFECTO` apuntaba a las migraciones **del repositorio real**:
> ninguna mutación se estaba aplicando. Un arnés de mutación que da verde porque
> no muta nada es, literalmente, una comprobación satisfecha mientras la
> propiedad que protege se incumple — el defecto de esta casa, en la
> herramienta de cazarlo.
>
> Rehecho con `PYTHONPATH` apuntando a la copia y con dos comprobaciones en cada
> vuelta: (1) un aserto de que los módulos se cargan de la copia, (2) un aserto
> de que el repositorio real sigue limpio, y (3) un **canario** — estrechar el
> CHECK de `accion` a `IN ('ingerida')`, que *tiene* que ponerse rojo. El canario
> da `8 failed, 12 passed`; la línea base sin mutar da `20 passed`. Todos los
> resultados de abajo son de ese arnés, no del primero.

**Veredicto (a) conformidad con la especificación: ❌**
**Veredicto (b) calidad: no aprobado**

Recuento: **1 crítico · 6 importantes · 7 menores**.

Contexto que cambia el coste de arreglar: **`0006_conteos_dia` NO está aplicada
todavía.** La tabla `migracion` del contenedor de desarrollo (puerto 5433)
registra `0001`…`0005` y nada más. La ventana para corregir el esquema sin un
`0007` sigue abierta **hoy**; en cuanto se aplique, deja de estarlo.

Estado de partida verificado: `tests/test_conteos.py` 20 passed; suite completa
209 passed / 7 deselected (el informe dice 207 — la diferencia son los tests de
`contar_dia` que entraron con el merge, no un problema).

---

## Lo que está bien, para no repetirlo en cada hallazgo

Estas cosas se comprobaron y **no** son hallazgos:

- Las columnas son exactamente las que da PLAN.md, con los tipos exactos.
- Las cuatro restricciones que PLAN.md exige están las cuatro, con el texto
  pedido.
- **Disciplina de transacción: correcta.** `grep` sobre `conteos.py` no
  encuentra ni un `conn.commit()` ni un `conn.rollback()` fuera de los
  docstrings. El módulo no cierra lo que no abrió. Esto es lo correcto y es
  deliberadamente distinto de `paginas_redactadas.guardar_pagina` (que hace `conn.rollback()`
  en su manejador de `CheckViolation`, línea 481 de `paginas_redactadas.py`, pero que **sí es
  dueño** de su transacción: "una página, un commit"). El implementador
  distinguió los dos casos bien. Ver sin embargo el hallazgo I4, que es la
  consecuencia no documentada de haber acertado aquí.
- El test de completitud sobre `pg_constraint` es una copia fiel del de
  `test_l0.py`, incluido el `assert en_la_tabla` que impide el caso vacuo (si
  `to_regclass` devolviera NULL el test se pondría rojo en vez de pasar sobre
  un conjunto vacío) y el `assert not (fuente & este_codigo)` final.
- Nomenclatura: conforme. `ventana`, `fuente`, `accion`, `observado_en` en
  castellano; `total_elements` está en la lista de columnas de linaje de
  AGENTS.md ("`page_size`, `total_elements` on `l0_paginas`, snake_cased from
  BDNS's `pageSize`/`totalElements`"); `endpoint` tiene precedente en
  `l0_paginas`. Comentarios y docstrings en castellano y en el registro de la
  casa.
- **Nada de scope creep.** El único añadido no pedido es `observado_en` como
  parámetro opcional, y está justificado: sin él no hay forma de ejercitar
  `ventanas_no_verificadas_desde` sin SQL crudo ni `sleep`. El implementador lo
  declaró.
- Clasificación de los CHECK: **correcta**, y por un motivo que hay que
  comprobar, no suponer. `conteos_dia_total_elements_positivo` está en
  `_CHECKS_DE_LA_FUENTE`, y eso solo vale si un 0 puede llegar de verdad desde
  la fuente. Lo comprobé: `bdns.contar_concesiones` (línea 115) y
  `bdns.contar_dia` (línea 132) devuelven `cliente.total_elements(...)` **sin
  ninguna comprobación de cero**; el `raise VentanaVacia` vive en `recorrer_dia`
  (línea 461), que la sonda no atraviesa. Un `totalElements: 0` de la fuente
  llega hasta `registrar_observacion` tal cual. La clasificación describe la
  realidad.

---

## CRÍTICO

### C1 — `ventanas_no_verificadas_desde` cuenta un fallo como una verificación

`src/boe_agent/db/conteos.py:215-247`, en concreto el `HAVING` de las líneas
244-245:

```sql
WHERE fuente = %s AND endpoint = %s
GROUP BY ventana
HAVING max(observado_en) < %s
```

La función agrega **todas** las filas de la ventana sin mirar `accion` ni
`error`. Una fila `accion='fallo'` cuenta para `max(observado_en)` exactamente
igual que una `sin_cambios`. La función se llama *no verificadas* y calcula *no
observadas*.

PLAN.md pide esta superficie con estas palabras (línea 143):

> list windows not verified since a given instant (what the periodic re-sweep
> will need)

y explica para qué (líneas 73-74):

> **When a day was last checked**, which is what the periodic full re-sweep
> needs — the documented mitigation for the known gap that an in-place
> correction leaving the count unchanged is invisible to the probe.

**Escenario de fallo, con estado concreto.** El libro contiene:

| ventana | observado_en | accion | total_elements | error |
|---|---|---|---|---|
| 2026-01-01 | 2026-01-01 | `sin_cambios` | 500 | NULL |
| 2026-01-01 | 2026-06-15 | `fallo` | NULL | `timeout al repaginar` |

El día lleva **sin verificarse con éxito desde enero**. El re-barrido periódico
pregunta `ventanas_no_verificadas_desde(antes_de=2026-06-01)`.

**EJECUTADA** (sonda sobre base desechable, migraciones 0001-0006 aplicadas):

```
  ventanas_no_verificadas_desde(2026-06-01) -> []
```

Devuelve la lista vacía. El día no entra en el re-barrido. Y el segundo caso es
peor todavía: una ventana cuya **única** observación de la historia es un
`fallo` reciente tampoco aparece —

```
  ventana 2026-05-05, unica observacion: accion='fallo', 2026-06-20
  ventanas_no_verificadas_desde(2026-06-01) -> []
```

— una ventana que nunca se ha verificado con éxito ni una sola vez, y el libro
la da por mirada.

**Por qué es crítico y no importante.** Esto es exactamente la forma del defecto
que la unidad existe para prevenir, y es exactamente la forma que el brief
describe: *un camino de lectura añadido para proteger un camino de escritura,
mientras los tests del camino de escritura siguen en verde*. El camino de
escritura (`registrar_observacion` con `accion='fallo'`) funciona perfectamente
y está probado. El camino de lectura consume esa fila y concluye lo contrario de
lo que dice. El resultado compuesto es el "confident all-clear over a hole" que
PLAN.md nombra en la línea 59: el día con el agujero es precisamente el día que
el re-barrido deja de mirar, y lo deja de mirar *porque* falló.

**Ninguno de los 5 tests de `TestVentanasNoVerificadasDesde`
(`tests/test_conteos.py:275-341`) usa `ACCION_FALLO`.** Los cinco usan
`ACCION_SIN_CAMBIOS` o `ACCION_INGERIDA` con `total_elements`. La propiedad
nunca se ejerce.

**Test que lo caza, EJECUTADO contra el código actual:**

```python
def test_un_fallo_reciente_no_cuenta_como_verificacion(self, conn):
    """Un fallo no es una verificación. Si lo fuera, el día que más
    necesita que lo vuelvan a mirar -- aquel cuyo re-paginado se cayó --
    sería justo el que el re-barrido periódico deja de mirar, y el agujero
    no se curaría nunca."""
    registrar_observacion(conn, ventana="2026-01-01", accion=ACCION_SIN_CAMBIOS,
        total_elements=500, observado_en=datetime(2026, 1, 1, tzinfo=timezone.utc))
    conn.commit()
    registrar_observacion(conn, ventana="2026-01-01", accion=ACCION_FALLO,
        error="timeout", observado_en=datetime(2026, 6, 15, tzinfo=timezone.utc))
    conn.commit()
    corte = datetime(2026, 6, 1, tzinfo=timezone.utc)
    assert ventanas_no_verificadas_desde(conn, antes_de=corte) == ["2026-01-01"]
```

Añadido a la suite **sin ninguna mutación**, sobre el código tal y como está
hoy: `1 failed, 23 passed`, y el que falla es este. No es un riesgo teórico ni
una mutación artificiosa: es un test de comportamiento normal que el código
actual no pasa.

**Arreglo.** El `HAVING` tiene que agregar solo las observaciones que son una
verificación:

```sql
HAVING max(observado_en) FILTER (WHERE error IS NULL) < %s
   OR  count(*) FILTER (WHERE error IS NULL) = 0
```

o, más limpio si se adopta I2, `FILTER (WHERE accion <> 'fallo')`. La segunda
rama es imprescindible: sin ella una ventana con solo fallos da `max(...) =
NULL`, el `HAVING` es NULL, y la fila se descarta — el mismo bug con otra cara.
Y hay que decidir y documentar qué significa el nombre: si se prefiere conservar
la semántica actual, la función se llama `ventanas_no_observadas_desde` y el
docstring dice en voz alta que un fallo cuenta como observación — pero entonces
no es lo que PLAN.md línea 143 pide para el re-barrido, y alguien tiene que
construir lo que sí lo es.

---

## IMPORTANTES

### I1 — El criterio 4 no está fijado a la estructura: la guarda puede mudarse a Python con los 20 tests en verde

`tests/test_conteos.py:122-133`, `test_un_total_elements_cero_se_rechaza_estructuralmente`.

PLAN.md, criterio 4 (líneas 96-97), con el énfasis en el sitio de la guarda:

> The count column must be **structurally incapable** of holding 0 — **a
> database CHECK, not a code path**. Assert the INSERT is rejected.

El test llama a `registrar_observacion(...)` y espera `ObservacionIncoherente`.
`ObservacionIncoherente` es una excepción del módulo: un `if` en Python la
levanta igual de bien que el CHECK. El test comprueba que *la función* rechaza,
no que *el INSERT* sea rechazado.

**MUTACIÓN EJECUTADA.** Borré `CONSTRAINT conteos_dia_total_elements_positivo`
de `migraciones/0006_conteos_dia.sql:97-98`, lo quité de `_CHECKS_DE_LA_FUENTE`
(`conteos.py:52-56`, necesario para que el test de completitud siga siendo
coherente — un refactor real haría las dos cosas) y añadí en
`registrar_observacion`:

```python
if total_elements is not None and total_elements <= 0:
    raise ObservacionIncoherente(...)
```

Resultado: **`20 passed`**. Todo verde, incluido el test cuyo nombre dice
`_estructuralmente`. La columna ya acepta 0 desde cualquier otro escritor —
`barrido.py`, un script de backfill, `psql` — y nada lo dice.

Contrasta con los otros dos CHECK, que **sí** están fijados, porque sus tests
esperan `psycopg.errors.CheckViolation` (líneas 100, 117, 145), un tipo que un
`if` de Python no produce. La asimetría es accidental, no razonada: el único
CHECK que se traduce a una excepción de dominio es el único que pierde su
anclaje a la base de datos.

La mutación del informe (§2: debilitar `> 0` a `>= 0`) es real y se pone roja,
pero es la mutación fácil. La que importa es la que mueve la guarda de sitio, y
sobrevive.

**Arreglo.** Un test que salte el módulo, que es literalmente lo que dice el
criterio ("Assert the INSERT is rejected"):

```python
def test_la_base_de_datos_rechaza_un_cero_aunque_no_se_pase_por_el_modulo(self, conn):
    """El criterio 4 no es "registrar_observacion rechaza un 0", es "la
    columna no puede contenerlo". Un INSERT directo es el único que
    distingue las dos cosas: si la guarda se mudara a un `if` de Python,
    los tests que pasan por el módulo seguirían verdes y este no."""
    with pytest.raises(psycopg.errors.CheckViolation):
        conn.execute(
            "INSERT INTO conteos_dia (fuente, endpoint, ventana, total_elements, accion) "
            "VALUES ('bdns', 'x', '2026-09-03', 0, 'ingerida')"
        )
    conn.rollback()
```

**VERIFICADO:** este test pasa sobre el código actual y se pone **rojo** bajo la
mutación M2 (la que muda la guarda a Python), que es exactamente lo que
`test_un_total_elements_cero_se_rechaza_estructuralmente` no hace.

### I2 — `accion` y el par `total_elements`/`error` pueden contradecirse, y nada lo impide

`migraciones/0006_conteos_dia.sql:87-88` y `104-105`. Los dos CHECK son
independientes: el xor no sabe nada de `accion` y el conjunto cerrado no sabe
nada del par. Esto es lo que el implementador señaló; **es un hueco real, y es
mayor de lo que el informe dice.**

**EJECUTADA.** Filas que la tabla acepta hoy:

```
  ACEPTADO  accion='sin_cambios'  error='algo salio mal'   total_elements=NULL
  ACEPTADO  accion='fallo'        error=NULL               total_elements=99
```

Es decir: **la tabla tiene dos codificaciones independientes de "esto falló"** —
`accion = 'fallo'` y `error IS NOT NULL`— y el esquema no las obliga a estar de
acuerdo. Una consulta escrita como `WHERE error IS NULL` para decir
"observaciones buenas" se cumple sobre una fila cuya `accion` dice `fallo`. Una
consulta escrita como `WHERE accion <> 'fallo'` se cumple sobre una fila que
lleva un mensaje de error. Eso es una guarda satisfecha mientras la propiedad se
incumple, en el esquema, y C1 es el primer consumidor que ya se equivoca de
pregunta (no hace ninguna de las dos).

**Ahora la pregunta que se me plantea explícitamente:** ¿pierde el xor algo que
el libro exista para guardar, en el caso *sonda OK + re-paginado caído*?

Mi respuesta es que **la pregunta está mal planteada y la respuesta sigue siendo
sí**. Mal planteada porque el xor **no** impide registrar a la vez el conteo y
el fallo: la fila `(accion='fallo', total_elements=600, error=NULL)` se acepta
hoy, como acabo de demostrar. Lo que el xor impide es registrar el conteo **y el
diagnóstico**. Y sí se pierde algo, porque el diagnóstico es lo único que
distingue "el re-paginado se cayó por un timeout" de "el re-paginado se cayó
porque el día es irreconciliable después de encoger" — y PLAN.md (addendum,
líneas 253-261) hace de esa distinción una decisión operativa: la segunda no se
re-pagina en bucle, la primera sí se reintenta el barrido siguiente.

Así que: el conjunto cerrado no es el problema, **el problema es que las dos
codificaciones no están atadas**, y la atadura obliga a decidir qué se pierde.

**Recomendación, en dos piezas separadas porque tienen dueños distintos:**

*(a) Obligatorio, y es de esta tarea.* Un CHECK que impida las dos filas
contradictorias de arriba. Con el esquema tal como está:

```sql
-- `accion` y el par de columnas son dos formas de decir "esto falló", y dos
-- formas de decirlo que pueden discrepar son una sola pregunta con dos
-- respuestas: quien consulte `WHERE error IS NULL` y quien consulte `WHERE
-- accion <> 'fallo'` tienen que obtener el mismo conjunto de filas, o una de
-- las dos consultas informará de salud sobre un día roto.
CONSTRAINT conteos_dia_accion_coherente_con_el_par
  CHECK ((accion = 'fallo') = (error IS NOT NULL))
```

*(b) Decisión del coordinador, porque PLAN.md fijó el xor palabra por palabra
(línea 126) y yo no puedo deshacerlo solo.* Con (a) puesto, `accion='fallo'`
fuerza `total_elements IS NULL` y el conteo de la sonda **sí** se pierde en el
caso sonda-OK/re-paginado-caído. Eso choca de frente con el segundo de los tres
motivos por los que el libro existe (PLAN.md línea 70):

> **The history of how counts move.** A day's count moved +13.9% in 24 hours
> eight days after the award date […] This history is the project's evidence
> base, not a cache.

y el día que se pierde es justo el interesante: aquel en que el conteo se movió
lo bastante para disparar un re-paginado. La forma que conserva las dos cosas
sin tocar el xor es separar *el fallo de la sonda* del *fallo de lo que hicimos
después*:

```
total_elements integer   -- lo que declaró la SONDA; NULL si la sonda no dio número
error          text      -- por qué la SONDA no dio número
error_accion   text      -- por qué falló lo que hicimos después; NULL si no falló
```

con el xor intacto (ahora inequívocamente sobre la sonda) y
`CHECK ((accion = 'fallo') = (error IS NOT NULL OR error_accion IS NOT NULL))`.
Una columna anulable y un CHECK. **Yo la recomiendo**, y la recomiendo *ahora*:
`0006` no está aplicada, así que hoy cuesta editar un fichero y mañana cuesta un
`0007` y un esquema con la cicatriz dentro para siempre. Si el coordinador
prefiere aceptar la pérdida, entonces (a) sigue siendo obligatorio y la pérdida
tiene que quedar escrita en el comentario de la migración, no descubrirse en la
unidad 6.

### I3 — `ACCIONES` puede divergir del CHECK de SQL sin que nada se ponga rojo

`src/boe_agent/db/conteos.py:44` y `migraciones/0006_conteos_dia.sql:104-105`.

El docstring del módulo hace una afirmación explícita (líneas 36-39):

> Se expone aquí para que el barrido (tarea 2) no tenga que repetir las cuatro
> cadenas a mano **ni pueda divergir de lo que la base de datos acepta**.

No hay nada que lo sostenga. `test_las_cuatro_acciones_del_conjunto_cerrado_se_aceptan`
(línea 154) demuestra que el CHECK acepta las cuatro de `ACCIONES` — la
inclusión en un sentido — y `test_una_accion_fuera_del_conjunto_cerrado_se_rechaza`
(línea 142) rechaza *una* cadena inventada. Ninguno demuestra la igualdad.

**MUTACIÓN EJECUTADA.** Cambié el CHECK de la migración a

```sql
CHECK (accion IN ('ingerida', 'repaginada', 'sin_cambios', 'fallo', 'purgada'))
```

sin tocar `ACCIONES`. Resultado: **`20 passed`**. La base de datos acepta un
estado que el módulo no conoce y el conjunto de Python, que es de donde el
barrido va a leer, miente sobre lo que la tabla admite.

Además, el `assert conteos.ACCIONES == {ACCION_INGERIDA, ...}` de la línea 155
compara `ACCIONES` con un conjunto formado por las mismas cuatro constantes con
las que `ACCIONES` está construida (línea 44). Es casi una tautología: solo
puede fallar si alguien quita una constante del `frozenset`. No aporta lo que
parece aportar.

**Arreglo**, en el mismo espíritu que el test de completitud (preguntar al
catálogo en vez de mantener una segunda lista):

```python
def test_accion_valida_acepta_exactamente_ACCIONES(self, conn):
    """Las dos listas del conjunto cerrado -- la de Python y la del CHECK --
    pueden envejecer por separado, y el docstring del módulo promete que no.
    Se le pregunta a `pg_get_constraintdef` en vez de fiarse de la promesa."""
    with conn.cursor() as cur:
        cur.execute(
            "SELECT pg_get_constraintdef(oid) FROM pg_constraint "
            "WHERE conname = 'conteos_dia_accion_valida'"
        )
        (definicion,) = cur.fetchone()
    assert set(re.findall(r"'([^']+)'", definicion)) == set(conteos.ACCIONES)
```

**VERIFICADO EJECUTÁNDOLO:** verde sobre el código actual, **rojo** bajo la
mutación M3. (`pg_get_constraintdef` devuelve la forma normalizada
`accion = ANY (ARRAY['ingerida'::text, …])`; el `findall` de literales
entrecomillados recupera exactamente los cuatro valores.)

### I4 — Tras `ObservacionIncoherente` la transacción queda abortada, y la secuencia natural de la tarea 2 no escribe nada en el libro

`src/boe_agent/db/conteos.py:155-165`.

El módulo hace lo correcto al no hacer `rollback()` (es la regla que el brief
cita sobre `paginas_redactadas.cobertura`), pero eso deja al llamante con una transacción
abortada, y `ObservacionIncoherente` es un `ErrorIngesta` — cuya semántica
declarada en `paginas_redactadas.py:93-96` es *"la fuente devolvió algo raro: anótalo y sigue"*.
Anotar es precisamente lo que no se puede hacer.

**EJECUTADA.** La secuencia que la tarea 2 escribirá sin pensarlo:

```
  1. ObservacionIncoherente capturada: ObservacionIncoherente
  2. AL ANOTAR EL FALLO: InFailedSqlTransaction: current transaction is
     aborted, commands ignored until end of transaction block
  filas en el libro: 0
```

El día con la anomalía no deja **ninguna** constancia: ni el conteo (rechazado)
ni el fallo (imposible de escribir). Es el criterio 5 al revés — el día que más
merecía constancia es el único que no la deja.

No es un defecto del código; es un defecto del contrato documentado. El
docstring dice "también cuando esto lanza" (línea 120), que es cierto y
insuficiente: el precedente que la tarea 2 tiene delante es
`paginas_redactadas.guardar_pagina`, que **sí** hace `conn.rollback()` antes de relanzar
(`paginas_redactadas.py:481`), así que quien venga de leer `paginas_redactadas.py` esperará una conexión
utilizable y no la tendrá.

**Arreglo:** una frase en el docstring de `registrar_observacion` que diga la
consecuencia y el orden correcto — *"si esto lanza, la transacción queda
abortada: hay que hacer `rollback()` antes de intentar escribir la fila de
`fallo`, y por eso conviene que la observación no comparta transacción con
trabajo pendiente que ese rollback se llevaría por delante"*. Y un test que fije
el contrato (registrar un 0, capturar, `rollback()`, registrar el fallo,
comprobar que la fila está).

### I5 — `ventana` no tiene CHECK de formato, y esta unidad es la primera que puede escribirla mal

`migraciones/0006_conteos_dia.sql:70`.

**EJECUTADA.** La tabla acepta:

```
  ACEPTADO  ventana = 'no soy una fecha'
  ACEPTADO  ventana = '01/02/2026'      <- el formato de la API, no el de l0_paginas
  ACEPTADO  ventana = ''
```

El comentario de la propia migración (líneas 55-58) sabe cuál es el riesgo:

> `ventana` es la misma etiqueta ISO que `l0_paginas.ventana` ('AAAA-MM-DD'), no
> el 'dd/mm/aaaa' que exige la API

y el addendum de PLAN.md (líneas 217-221) lo eleva a advertencia dirigida a esta
unidad:

> **Unit 3 is the first module in this project to generate dates
> arithmetically** […] A sweep that built its days by string arithmetic would
> probe a day that is not the day it thinks it is, and record the count under
> the wrong `ventana` label — a count that is real, plausible, and attached to
> the wrong thing.

El barrido va a tener las dos formas de la misma fecha en el mismo ámbito:
`_fecha_bdns(dia)` produce `dd/mm/aaaa` para la petición y `dia.isoformat()`
produce `AAAA-MM-DD` para la etiqueta. Pasar la primera a `ventana=` es un error
de una línea, y hoy es **silencioso**: crea una ventana fantasma que nunca
empareja con `l0_paginas.ventana`, con un conteo real dentro. Exactamente la
forma de fallo que el addendum describe.

Un CHECK de formato no caza el desbordamiento de fecha (`32/13/2025` → 2026-02-01
produce una etiqueta ISO perfectamente válida; de eso ya se ocupa `contar_dia`
tomando un `date`), pero sí caza la confusión de formatos, que es el error
realista que queda.

```sql
-- La misma etiqueta que `l0_paginas.ventana`, y comprobada. El barrido maneja
-- las dos formas de la misma fecha a la vez -- `_fecha_bdns` da 'dd/mm/aaaa'
-- para la petición, `date.isoformat()` da 'AAAA-MM-DD' para la etiqueta -- y
-- confundirlas es un error de una línea que, sin esto, escribe un conteo real
-- bajo una ventana que no empareja con ninguna fila de L0 y no se queja nadie.
CONSTRAINT conteos_dia_ventana_es_iso
  CHECK (ventana ~ '^\d{4}-\d{2}-\d{2}$')
```

Contraargumento honesto, que el implementador podría oponer: `l0_paginas`
tampoco lo tiene, así que esto rompe la simetría. Lo sostengo igualmente —
`l0_paginas.ventana` la escribe `recorrer_dia` desde un `date`, una sola ruta;
`conteos_dia.ventana` la escribirá el barrido, que es la primera cosa del
proyecto que fabrica fechas. Y `0006` todavía se puede editar.

### I6 — La marca de tiempo por defecto no la comprueba ningún test

`tests/test_conteos.py:66`:

```python
assert fila["observado_en"] is not None
```

La columna es `NOT NULL` (`0006:71`). **Este assert no puede fallar.** Es
literalmente el caso que el brief llama "un test que no puede fallar es peor que
no tener test": da cobertura aparente sobre el valor que el criterio 5 exige.

PLAN.md, criterio 5 (líneas 98-100):

> A quiet day still leaves proof it was checked. After a sweep that writes
> nothing to `l0_paginas`, the ledger holds an observation for that day, **with
> its timestamp**.

Y esa marca de tiempo es de lo que depende todo `ventanas_no_verificadas_desde`
y, con ello, el re-barrido periódico entero.

**MUTACIÓN EJECUTADA (a).** Cambié el INSERT (`conteos.py:150`) a
`COALESCE(%s, '1970-01-01'::timestamptz)`, de modo que toda observación sin
`observado_en` explícito se fecha en 1970. Resultado: **`20 passed`**. El libro
puede fechar mal todas sus observaciones automáticas y la suite no se entera —
y esas son precisamente las que el barrido va a escribir, porque el barrido no
pasará `observado_en`.

**MUTACIÓN EJECUTADA (b).** Quité `DEFAULT now()` de la columna
(`0006:71`). Resultado: **`20 passed`**. El `DEFAULT` que PLAN.md especifica en
la línea 118 no lo ejerce nada: el INSERT siempre nombra la columna y le da un
valor por el `COALESCE`, así que la ruta del `DEFAULT` es inalcanzable desde
este módulo.

**Arreglo:** acotar la marca de tiempo contra el reloj de la base de datos, que
es el único aserto que distingue "now()" de cualquier otra cosa:

```python
def test_la_observacion_se_fecha_en_el_instante_en_que_se_hace(self, conn):
    """Criterio 5 pide la observación "with its timestamp", y de esa marca
    depende `ventanas_no_verificadas_desde` y con ella el re-barrido entero.
    `is not None` no lo comprueba: la columna es NOT NULL y ese assert no
    puede fallar ni con una fecha de 1970 escrita en todas las filas."""
    (antes,) = conn.execute("SELECT now()").fetchone()
    registrar_observacion(conn, ventana="2026-09-03", accion=ACCION_INGERIDA,
                          total_elements=291)
    conn.commit()
    (fila,) = _filas(conn)
    assert fila["observado_en"] == antes   # now() es el instante de inicio de la transacción
```

**VERIFICADO EJECUTÁNDOLO:** verde sobre el código actual, **rojo** bajo la
mutación (a). Y, por
separado, un test que ejerza el `DEFAULT` de la columna con un INSERT que no la
nombre, o bien quitar el `COALESCE` y dejar que el `DEFAULT` haga su trabajo —
hoy hay dos mecanismos para lo mismo y solo uno se usa.

---

## MENORES

### m1 — Los tests de aislamiento no cubren las columnas que sus nombres prometen

**EJECUTADAS.** Dos mutaciones, las dos verdes:

- `ventanas_no_verificadas_desde`: cambié `endpoint = %s` por
  `(endpoint = %s OR TRUE)` (`conteos.py:243`). **`20 passed`**. El test
  `test_no_mezcla_fuentes_ni_endpoints` (línea 335) solo varía `fuente`; nunca
  pasa un `endpoint` distinto. La mitad del nombre no está probada.
- `ultima_observacion`: cambié `fuente = %s` por `(fuente = %s OR TRUE)`
  (`conteos.py:194`). **`20 passed`**. `test_no_mezcla_ventanas_ni_endpoints`
  (línea 260) varía `ventana` y `endpoint`, no `fuente`.

El código es correcto; la red tiene agujeros donde su nombre dice que no. La
columna `fuente` es la que impide sumar BDNS con los contratos del BOE
(`paginas_redactadas.py:50-53`), así que merece un aserto de verdad. Dos líneas en cada test.

### m2 — El desempate por `id DESC` es inalcanzable, y su justificación la desmiente un test del mismo fichero

`src/boe_agent/db/conteos.py:183-188`:

> dos observaciones podrían (en teoría) compartir `observado_en` si comparten
> transacción […] y "la última" quedaría sin definir sin el desempate

No pueden: `conteos_dia_grano` es `UNIQUE (fuente, endpoint, ventana,
observado_en)` (`0006:79-80`), y `ultima_observacion` filtra por las tres
primeras. Dos filas con el mismo `observado_en` en esa ventana son exactamente
lo que la restricción prohíbe — y
`test_dos_observaciones_del_mismo_instante_violan_el_grano` (línea 169) lo
demuestra, en el mismo fichero. El diff contiene a la vez un test que prueba que
el caso es imposible y un comentario que justifica código por ese caso.

**MUTACIÓN EJECUTADA:** quité `, id DESC` de `conteos.py:196`. **`20 passed`**.

El razonamiento está copiado de `paginas_redactadas.guardar_pagina:426-429`, donde tiene más
sentido (allí el grano incluye `page_size` y `pagina`). Dejar el desempate es
inofensivo; lo que no es inofensivo, en un proyecto cuya regla es que el
comentario diga el porqué verdadero, es justificarlo con un caso que la tabla
prohíbe. Reescribir el comentario: *"redundante mientras `conteos_dia_grano`
incluya `observado_en` — está para que quitar `observado_en` del grano algún día
no deje 'la última' sin definir en silencio"*.

### m3 — El docstring atribuye la marca de tiempo al `DEFAULT` de la columna, y viene del `COALESCE`

`conteos.py:116`: "si no se pasa, la columna toma `now()` por su propio
DEFAULT". No: el INSERT nombra `observado_en` y le pasa `COALESCE(%s, now())`
(línea 150), así que el `DEFAULT` de la columna nunca se alcanza por esta ruta.
Lo demuestra la mutación (b) de I6. Sin diferencia funcional (los dos `now()`
son el inicio de la transacción), pero el docstring describe un mecanismo que no
es el que corre.

### m4 — El docstring ofrece a la tarea 2 una opción que no existe

`conteos.py:122-125`: "el barrido (tarea 2) es quien sabe si esta observación
debe **compartir transacción con el re-paginado** que la motivó o confirmarse
sola". No puede compartirla: `paginas_redactadas.guardar_pagina` confirma por página
("La transacción es de esta función: una página, un commit", `paginas_redactadas.py:402-405`), y
`ingerir_dia` la llama en bucle. Para cuando el re-paginado termina, su
transacción se ha confirmado y cerrado decenas o cientos de veces. La decisión
que se le ofrece a la tarea 2 no está sobre la mesa.

### m5 — El comentario de `_TABLA` está mal copiado y su justificación no aplica

`conteos.py:29-33`:

> constante hoy, pero así un test puede sustituirla sin que la interpolación a
> mano deje de ser una cadena literal sin que nada lo note

La frase tiene dos "sin que" encadenados y no se entiende. El original
(`paginas_redactadas.py:60-63`) dice: "hoy es una constante, pero los tests la sustituyen […]
así que interpolarla a mano dejaría de ser una cadena literal sin que nada lo
notase". Además el original afirma un hecho ("los tests la sustituyen", y lo
hacen); la copia afirma una posibilidad ("un test *puede* sustituirla") que
ningún test de `test_conteos.py` ejerce. Usar `sql.Identifier` está bien y es el
patrón de la casa; el motivo escrito es el que no se sostiene.

### m6 — El criterio 6 solo está medio ejercido

PLAN.md, criterio 6 (línea 103): *"A day never seen before is ingested, and is
**distinguishable in the ledger from a day seen and unchanged**."*

`test_ninguna_observacion_devuelve_none` (línea 233) cubre "nunca vista". Ningún
test lee una observación `ACCION_SIN_CAMBIOS` de vuelta por `ultima_observacion`
y comprueba que se distingue de una `ACCION_INGERIDA`: `test_devuelve_la_mas_reciente`
usa `ingerida`/`repaginada`. El mecanismo existe y es trivial (la columna
`accion`); lo que falta es el test que lo fije. Tres líneas.

### m7 — `error = ''` se acepta

**EJECUTADA:** `registrar_observacion(..., accion=ACCION_FALLO, error="")` se
acepta. Satisface el xor (`'' IS NOT NULL`) y produce una fila que declara un
fallo sin decir cuál. Si se adopta el CHECK de I2 conviene rematarlo con
`error IS NULL OR error <> ''`. Bajo impacto: el error lo escribe siempre
nuestro código, no la fuente.

---

## Las tres preguntas abiertas

### 1. ¿Ata algo `accion` al par `total_elements`/`error`? ¿Es un hueco?

**Es un hueco, y mayor que el que el implementador describió.** Desarrollado en
I2 con las filas contradictorias que la tabla acepta hoy, demostradas. Resumen
del veredicto:

- El xor **no** impide registrar el conteo junto al fallo: `(accion='fallo',
  total_elements=600, error=NULL)` se acepta. Lo que impide es registrar el
  conteo junto al **diagnóstico**, y el diagnóstico es lo que separa "timeout,
  reintenta mañana" de "irreconciliable, no re-pagines en bucle" — una
  distinción que el addendum (líneas 253-261) convierte en decisión operativa.
- El daño más inmediato no es la pérdida, es la **discrepancia**: dos
  codificaciones de "falló" que el esquema deja disentir. C1 es el primer
  consumidor que se equivoca.
- **Qué debe cambiar:** el CHECK de coherencia (I2a) es obligatorio y es de esta
  tarea. El conjunto de `accion` y/o una columna `error_accion` (I2b) es
  decisión del coordinador porque PLAN.md fijó el xor literalmente — pero hay
  que tomarla **antes de aplicar `0006`**, que hoy todavía no lo está.
- **Además, y esto no lo señaló nadie:** el conjunto cerrado de cuatro valores
  no cubre un estado que el addendum nombra explícitamente (líneas 266-268):
  *"This is why the ledger needs its own 'confirmed empty' observation, which
  the error row with `total_elements IS NULL` already provides."* Un día
  confirmado vacío solo se puede escribir hoy como `accion='fallo'`, que la
  propia migración define como *"la sonda o el re-paginado fallaron […] y el día
  queda para el siguiente barrido"* (líneas 84-86). Pero un día vacío
  confirmado **no es un fallo y no hay que reintentarlo**: es un hecho
  verificado. Las consecuencias son concretas — el contador de fallos del
  barrido lo sumaría y el CLI saldría distinto de cero (criterio 3) por un día
  normal, y el criterio 5 pasaría de "constancia de que se comprobó" a
  "constancia de que falló". Y el camino es real, no hipotético: `contar_dia`
  devuelve el 0 de la fuente sin filtrarlo (comprobado arriba). Falta un quinto
  valor, `'vacia_confirmada'` o similar. El conjunto de `accion` era la única
  decisión de diseño que PLAN.md delegó ("over the closed set you define",
  línea 132) y se quedó corto en el estado que el addendum nombra.

### 2. ¿`ultima_observacion` debe devolver `None` en vez de lanzar?

**El implementador tiene razón. Estoy de acuerdo, sin reservas.** Es el diseño
correcto en esta frontera y la asimetría con `paginas_redactadas.cobertura` está bien razonada,
no es una inconsistencia.

`cobertura` lanza porque su contrato es *publicar una cifra o negarse*
(`paginas_redactadas.py:585-595`: "Devuelve […] **o una excepción**", "no devuelve un número
cuando no puede cuadrarlo"). Un "no ingerida" devuelto como `None` invitaría a
tratarlo como un cero, y la propia `cobertura` existe para que "no ingerida" y
"sin registros" no se confundan.

`ultima_observacion` responde a otra pregunta: *"¿he mirado esto alguna vez?"*.
`None` **es** la respuesta, no la ausencia de respuesta. Y hay un argumento
positivo que refuerza la elección: PLAN.md, criterio 6, pide que un día nunca
visto sea *"distinguishable in the ledger from a day seen and unchanged"* —
`None` frente a `{'accion': 'sin_cambios', ...}` es esa distinción, en el tipo de
retorno, imposible de ignorar. Una excepción obligaría a la tarea 2 a envolver
en `try/except` el caso normal del primer barrido de un día, que es lo que pasa
1.716 veces en la primera ejecución.

Una nota, no un reparo: `dict | None` sin más tipado es flojo, pero es el estilo
de la casa (`paginas_redactadas.cobertura` también devuelve un `dict` pelado) y cambiarlo aquí
sería la inconsistencia.

### 3. `ventanas_no_verificadas_desde`: ¿`GROUP BY` sin índice ni filtro de rango?

**Estoy de acuerdo con la decisión (no arreglarlo) y en desacuerdo con parte del
diagnóstico. Y lo medí, para que la nota se pueda cerrar en vez de quedar como
una inquietud abierta.**

**EJECUTADO**, sobre una base desechable con la carga peor realista — los 1.716
días de historia × 365 barridos diarios = **626.340 filas, 142 MB**, o sea *un
año entero de barrido diario completo*:

```
  ventanas_no_verificadas_desde:  48.3 / 45.5 / 43.3 ms   (Finalize GroupAggregate, paralelo)
  ultima_observacion:              6.8 ms
```

Y a 34.320 filas (20 barridos completos, que es lo realista para el primer año):
**7,2 ms**.

Conclusiones:

- **45 ms tras un año de barrido diario sobre toda la historia.** Frente a un
  barrido que el propio addendum mide en "under three minutes" para los 1.716
  días (líneas 201-204), esta consulta es el 0,03% del trabajo. Indexarla sería
  complejidad comprada por nada, que es la definición de lo que AGENTS.md
  prohíbe. **YAGNI bien aplicado.**
- Pero el diagnóstico escrito ("no añadí ningún índice […] esa consulta podría
  merecer revisión") merece una corrección: `ultima_observacion` **sí está
  indexada**, y bien — el plan es `Index Scan Backward using conteos_dia_grano`,
  5 buffers, 0,02 ms a 34k filas: el índice UNIQUE del grano `(fuente, endpoint,
  ventana, observado_en)` es exactamente el índice que esa consulta quiere, por
  casualidad afortunada del grano. La nota del informe se lee como si las dos
  consultas estuvieran desnudas y solo lo está una.
- El `GROUP BY` sí resuelve por `Seq Scan` + `HashAggregate` (confirmado con
  `EXPLAIN ANALYZE`; el planificador descarta el índice porque `fuente` y
  `endpoint` no discriminan nada — todas las filas cumplen el `WHERE`). Eso no
  va a cambiar con un índice nuevo salvo que se le dé selectividad real.
- **Recomendación:** sustituir la nota abierta del informe por esta medición.
  Una inquietud sin número invita a que alguien "la arregle" en la unidad 7; un
  número la cierra. Si algún día importa, la solución no es un índice sino
  pasarle a la función el rango explícito que el barrido ya tiene.

Ojo, y es lo que enlaza con C1: **esta consulta no está mal por lenta. Está mal
por la respuesta que da.** Arreglar C1 (el `FILTER`) no cambia nada de estos
números — sigue siendo el mismo `Seq Scan` + agregación.

---

## Resumen para el coordinador

Conformidad con la especificación: **❌**. Las columnas, las cuatro
restricciones, la clasificación de CHECK con su test de completitud y la
disciplina de transacción están todas y están bien. Fallan dos cosas:
`ventanas_no_verificadas_desde` no entrega lo que PLAN.md línea 143 pide
("windows not verified since") sino windows *observed* since (C1), y el conjunto
cerrado de `accion` —la única decisión que el plan delegó— no cubre la
observación "confirmed empty" que el addendum nombra en las líneas 266-268.

Calidad: **no aprobado**. Seis mutaciones que violan una propiedad del plan
sobreviven con los 20 tests en verde, entre ellas la que muda la guarda del
criterio 4 de la base de datos a Python.

Sobre el informe del implementador: sus nueve mutaciones son reales y las
reproduje; el problema no es que mintiera, es que mutó los sitios donde ya había
mirado. Las guardas que eligió romper son las que sus tests apuntan. Ninguna
mutación suya toca el camino de lectura, y ahí está el crítico. Y en las tres
preguntas que dejó abiertas acertó en una entera (el `None` de
`ultima_observacion`), acertó en la decisión pero no en el diagnóstico de otra
(el `GROUP BY`), y se quedó corto en la tercera (`accion` contra el par).

Orden sugerido si se decide corregir antes de la tarea 2, aprovechando que
`0006` no está aplicada y el esquema todavía se puede tocar sin un `0007`:
I2 (esquema) → I5 (esquema) → C1 (código) → I1, I3, I6 (tests) → I4 y los
menores.

---

## Apéndice: todas las mutaciones, con su resultado

Línea base sin mutar: `20 passed`. Canario (`CHECK (accion IN ('ingerida'))`):
`8 failed, 12 passed` — el arnés funciona.

| # | Mutación | Propiedad que rompe | Resultado |
|---|---|---|---|
| M2 | Quitar el CHECK `total_elements > 0` y poner un `if` en Python | Criterio 4: "a database CHECK, not a code path" | **20 passed** ❌ |
| M3 | Añadir `'purgada'` al CHECK sin tocar `ACCIONES` | El docstring: "ni pueda divergir de lo que la base de datos acepta" | **20 passed** ❌ |
| M4 | `endpoint = %s` → `(endpoint = %s OR TRUE)` en `ventanas_no_verificadas_desde` | Aislamiento por endpoint | **20 passed** ❌ |
| M5 | `fuente = %s` → `(fuente = %s OR TRUE)` en `ultima_observacion` | Aislamiento por fuente (BDNS vs BOE) | **20 passed** ❌ |
| M6 | `COALESCE(%s, now())` → `COALESCE(%s, '1970-01-01')` | Criterio 5: la observación "with its timestamp" | **20 passed** ❌ |
| M7 | Quitar `DEFAULT now()` de la columna | El `DEFAULT` que PLAN.md:118 especifica | **20 passed** ❌ |
| M8 | Quitar `, id DESC` del `ORDER BY` | (ninguna: es inalcanzable — ver m2) | **20 passed** ⚠ |

Siete mutaciones, siete supervivientes. Seis rompen una propiedad que el plan
exige; la séptima (M8) demuestra código muerto, no un agujero.

Tests propuestos, todos ejecutados:

| Test propuesto | Sobre el código actual | Bajo su mutación |
|---|---|---|
| `test_un_fallo_reciente_no_cuenta_como_verificacion` | **ROJO** (es C1) | — |
| `test_la_bd_rechaza_un_cero_sin_pasar_por_el_modulo` | verde | **ROJO** bajo M2 |
| `test_accion_valida_acepta_exactamente_ACCIONES` | verde | **ROJO** bajo M3 |
| `test_la_observacion_se_fecha_en_el_instante_en_que_se_hace` | verde | **ROJO** bajo M6 |

Sondas de comportamiento (base desechable, migraciones 0001-0006):

- `ventanas_no_verificadas_desde` devuelve `[]` para una ventana cuya última
  verificación con éxito es anterior al corte y cuya única observación posterior
  es un `fallo`; y también para una ventana cuya única observación de toda su
  historia es un `fallo`.
- La tabla acepta: `accion='fallo'` con `total_elements=99` y sin error;
  `accion='sin_cambios'` con error; `error=''`; `ventana='no soy una fecha'`;
  `ventana='01/02/2026'`; `ventana=''`; `fuente=''`.
- Tras `ObservacionIncoherente`, el siguiente `registrar_observacion` sobre la
  misma conexión da `InFailedSqlTransaction` y el libro queda con 0 filas.
- Rendimiento a 626.340 filas (142 MB): `ventanas_no_verificadas_desde` 43-48 ms
  (`Seq Scan` + `GroupAggregate` paralelo), `ultima_observacion` 6,8 ms
  (`Index Scan Backward using conteos_dia_grano`).
~~~~~
