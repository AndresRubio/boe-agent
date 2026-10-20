# Cited excerpts — `unidad-4-l1/revision-tarea-4.md`

Source: `.superpowers/sdd/unidad-4-l1/revision-tarea-4.md`, ignored by git, last modified 2026-09-16.
Copied 2026-10-16: **only the passages tracked files cite**. Why these copies
exist, and how far to trust them: [`../README.md`](../README.md).

## I-1 (Important)

Cited by: `tests/db/test_concesiones_versionadas.py:547`.

Source lines 173–215:

~~~~~text
### I-1 (Important) — "cero SQL en el camino `sin_cambios`" sólo está atado cuando el lote **entero** está sin cambios; en un lote mixto —el único que existe en producción— `ingested_at` se puede mover y la tanda sigue verde

`tests/test_l1.py:422-433` y `tests/test_l1.py:447-462`;
propiedad en `src/boe_agent/db/concesiones_versionadas.py:639-644` y Global Constraint 5.

Los dos tests del camino sin cambios guardan la ventana, la vuelven a guardar
**idéntica**, y comprueban que no hay escrituras. Ningún test comprueba que en
un lote donde **algo sí cambió** los registros que no cambiaron sigan sin
tocarse.

Mutación (no razonada — ejecutada): registrar los `version_id` de los
`sin_cambios` y emitir un único `UPDATE ... SET ingested_at = now() WHERE
version_id = ANY(...)` **sólo si el lote tiene alguna inserción**:

```
M-MIXTO aplicado: ingested_at de los sin_cambios se mueve SOLO en lotes mixtos
59 passed in 9.34s
```

**La tanda entera se queda verde.** La mutación obligatoria M4 no la ve, porque
M4 se ejercita con un lote 100 % sin cambios; `test_una_correccion_versiona_solo_ese_registro`
tampoco, porque sólo compara `version_id` y la mutación no lo toca.

**Qué dejaría pasar.** Exactamente lo que la Global Constraint 5 prohíbe. En
producción un replay diario es siempre mixto (p. ej. 290 `sin_cambios` y 1
`corregida`), así que bajo esta regresión `ingested_at` —que el docstring del
propio módulo define como *"cuándo se observó este valor, no cuándo se volvió a
mirar"* (`src/boe_agent/db/concesiones_versionadas.py:483-486`)— pasaría a ser "fecha del último
replay" para prácticamente toda la tabla, sin que nada fallara. Es la misma
forma de defecto que M4 protege, por la puerta que M4 no vigila.

**Lo que lo cierra:** un test que guarde la ventana, cambie **un** registro, y
con el espía puesto afirme que las escrituras emitidas son exactamente el
cierre y la inserción de ese registro —o, más barato y suficiente, que
`ingested_at` y `version_id` de los demás no se han movido después del
`commit`. La mitad del `version_id` ya existe en
`test_una_correccion_versiona_solo_ese_registro`; falta la de `ingested_at`.

He comprobado además que esa mitad sí funciona: reescribir la ventana entera
en un lote mixto pone en rojo
`test_una_correccion_versiona_solo_ese_registro` (`tests/test_l1.py:501`). La
granularidad "por registro, no por página" está atada. Lo que no lo está es
`ingested_at`.
~~~~~

## 1. El circuito de `rechazos` y la tarea 5: no es inevitable (re-review, round 1)

Cited by: `tests/db/test_concesiones_versionadas.py:1253`.

Source lines 821–853:

~~~~~text
### 1. El circuito de `rechazos` y la tarea 5: **no es inevitable**, y la razón que da para no cerrarlo se refuta con algo que ya está en la firma

El report dice que la única forma de cerrarlo aquí sería que
`guardar_concesiones` recibiera las coordenadas L0, *"lo que cambiaría su
firma mucho más de lo que esta ronda justifica"*. Eso no se sostiene:
**`source_url_por_id: dict[int, str]` ya es exactamente esa forma**, ya es
obligatorio, y ya lo rellena el conductor con datos de L0. Un
`coordenadas_por_id: dict[int, ...]` es el mismo patrón otra vez, no un
cambio de naturaleza.

Dicho eso, **no creo que ésa sea la mejor salida**, porque metería la
escritura de cuarentena dentro de `guardar_concesiones` y el brief la tiene
deliberadamente como función aparte. La salida barata y correcta es otra:
**hacer que el destino sea un argumento obligatorio.**

```python
def guardar_concesiones(conn, *, ventana, concesiones, source_url_por_id,
                        cuarentenar: Callable[[Rechazo], None]) -> dict:
```

Olvidarse de los rechazos deja entonces de ser silencioso: es un `TypeError`
en el sitio de la llamada, antes de que corra nada. Ninguna clave de un
`dict` puede conseguir eso — una clave que el llamante puede no leer es el
contrato más débil que existe, y la tesis entera de este proyecto es que una
guarda que se puede satisfacer sin hacer la cosa no es una guarda. El
módulo sigue sin escribir la cuarentena (la escribe el callback, con las
coordenadas que sólo el conductor tiene) y la dependencia cruzada
desaparece.

Sea cual sea la opción, **hace falta además una línea vinculante en el brief
de la tarea 5** y un test de reconciliación allí: registros leídos =
`nuevas + sin_cambios + corregidas + reparseadas + len(rechazos)` + las
cuarentenas del parser. Hoy ese cuadre no lo comprueba nadie.
~~~~~

## 2. «El espejo cubre las vías encontradas midiendo, no todas» (re-review, round 1)

Cited by: `tests/db/test_concesiones_versionadas.py:1499`, `tests/db/test_concesiones_versionadas.py:1504`.

Source lines 855–877:

~~~~~text
### 2. "El espejo cubre las vías encontradas midiendo, no todas": tiene razón, y la advertencia se ha cumplido en esta misma revisión

Encontré dos más (NUEVO-2): el `bigint` desbordado, que cae aquí, y el
sustituto solitario, que cae en la tarea 3. Su intuición era correcta y
vale la pena decir **por qué** el espejo no se puede completar por
enumeración: es una lista de valores malos conocidos, y el conjunto de
formas en que un valor puede ser inaceptable para el motor no está acotado
por nada que se pueda leer en la migración — el NUL y el desbordamiento no
son CHECK, son el tipo; la codificación no es ni siquiera Postgres.

La forma que sí generaliza no es otra entrada en la lista sino **un fondo de
red por clase de excepción**: `except psycopg.errors.DataError` ->
`Rechazo`, junto al espejo. El espejo sigue haciendo falta, y para lo que
sólo él puede hacer — distinguir persona física de rechazo por la posición
del asterisco, que la excepción no permite —; el `DataError` recoge todo lo
que la enumeración no previó, sin tener que preverlo.

El coste está identificado y es acotable: con `executemany` la excepción no
dice qué fila la disparó, así que el fondo de red tendría que reintentar el
lote fila a fila **sólo cuando salta un `DataError`** — un camino lento que
por definición se recorre casi nunca. Eso convierte "una vía nueva tumba la
corrida" en "una vía nueva produce un `Rechazo` con un detalle menos
específico", que es la degradación correcta.
~~~~~

## Re-revisión — rondas 2 y 3 (`7a9799e..92f1cc9`): ronda 2 puntos 1 y 2, NUEVO-1 to NUEVO-4

Cited by: `tests/db/test_concesiones_versionadas.py:1253`, `tests/db/test_concesiones_versionadas.py:1384`, `tests/db/test_concesiones_versionadas.py:1429`, `tests/db/test_concesiones_versionadas.py:1499`, `tests/db/test_concesiones_versionadas.py:1504`, `tests/db/test_concesiones_versionadas.py:1868`.

Source lines 916–1098:

~~~~~text
# Re-revisión — rondas 2 y 3 (`7a9799e..92f1cc9`)

Acotada: cerrar o reabrir. Todo ejecutado en el worktree tras
`uv sync --extra dev`; mutaciones en sitio, restauradas con
`git checkout --`; `git status` limpio y `concesiones_versionadas.py` byte a byte intacto al
terminar.

**Tanda: `754 passed, 8 deselected, 1 xfailed` en 59-63 s.** Confirmado dos
veces (antes y después de las mutaciones). `tests/test_l1.py` pasa de 88 a
151 tests. **Sólo `src/boe_agent/db/concesiones_versionadas.py` y `tests/test_l1.py`**
(`git diff --name-only 7a9799e..92f1cc9`); `0007` intacta.

**Veredicto: NUEVO-1, NUEVO-2, NUEVO-3 y NUEVO-4 CERRADOS. Las dos mejoras
de diseño, implementadas como las propuse. Cero hallazgos nuevos.**

---

## Ronda 2, punto 1 — el destino obligatorio: CERRADO, y está entero

Está implementado como lo pensé, no a medias:

```
[DESTINO] TypeError: guardar_concesiones() missing 1 required
          keyword-only argument: 'cuarentenar'
[DESTINO] tiene default: False
[CALLBACK] sube: Propia | no hay donde poner esto
[CALLBACK] es Propia: True
[LLAMADAS] rechazos: 2 | llamadas: 2
[LLAMADAS] vigentes vistos en cada llamada: [2, 2]   <- el lote ya escrito
```

Las cuatro propiedades que hacen que esto no sea decorativo: es
keyword-only **sin default** (olvidarlo revienta en el sitio de la llamada,
antes de que corra nada); lo que el callback lance **sube tal cual**, sin
captura — que es lo correcto, porque un registro que no cabe en `concesion`
*ni* puede ponerse en cuarentena no tiene dónde quedar; se llama
exactamente una vez por `Rechazo`; y se llama **al final**, con el lote ya
escrito (los dos rechazos vieron 2 vigentes, que es lo que el reparto
declara como `nuevas`). Esa última decisión está además razonada en el
código por el motivo correcto: si el callback fuera antes y fallara, la
transacción quedaría abortada y todo el SQL posterior reventaría con un
`InFailedSqlTransaction` que no dice nada de lo que pasó.

`rechazos` se conserva en el reparto pero degradado a información, no a
destino — que es exactamente la distinción que hacía falta.

Mutación: darle un default (`= lambda r: None`) →
`test_olvidarse_del_destino_es_un_typeerror` en rojo con `DID NOT RAISE
TypeError`.

---

## Ronda 2, punto 2 — el fondo de red: CERRADO, y la propiedad del cierre dentro del savepoint es cierta y está vigilada

**La propiedad concreta que pediste medir.** Una `corregida` de verdad
(crudo distinto, `content_hash` distinto) a la que se le mete después un
`importe` que la base no admite. Medido sobre las filas, no sobre el
contador:

```
[SAVEPOINT] reparto: {'nuevas': 0, 'sin_cambios': 2, 'corregidas': 0,
                      'reparseadas': 0, 'lapidas': 0}
[SAVEPOINT] rechazos: 1 | callback: 1
[SAVEPOINT] filas del id afectado: [(version_id=2, importe=3911.61, valid_to=None)]
[SAVEPOINT] sigue vigente: True
[SAVEPOINT] estado global identico: True
```

La versión anterior **sigue vigente, con su importe anterior** (3911.61, no
el 99.0 que traía la pasada nueva), mismo `version_id`, y el estado de la
tabla es idéntico al de antes de la pasada. Ni lápida, ni versión huérfana,
ni desaparición de `vigentes`.

Y está vigilada: sacando el cierre del savepoint (MR-CIERRE),
`test_una_corregida_que_la_red_aparta_conserva_su_version_anterior` se pone
rojo con `Right contains 1 more item: {156987167: 2}` — es decir, el
registro desaparece de vigentes, exactamente el daño que el diseño
anticipa.

**El reintento fila a fila sólo ocurre con `DataError`.** En el camino
normal:

```
[RAPIDO] sentencias INSERT: 1 | executemany: 1
[RAPIDO] savepoints: ['SAVEPOINT antes_del_lote', 'RELEASE SAVEPOINT antes_del_lote']
```

Un solo `executemany`, ningún `ROLLBACK TO`, ningún bucle. Mutación
(forzar el `DataError` siempre) → `test_el_camino_rapido_no_reinserta_fila_a_fila`
en rojo, y de paso el test mixto de I-1, que cuenta sentencias.

Comprobé además que la red no se traga lo que no debe: un `IntegrityError`
no es un `DataError` (son hermanos, no ancestro y descendiente), así que
sigue subiendo al `except` exterior y saliendo por `_traducir` — toda
`TestFilaIncoherente` sigue en verde. Y el `SAVEPOINT` sólo se emite
`if plan:`, así que el camino sin cambios sigue sin emitir nada.

---

## NUEVO-1 — CERRADO

El 2×2 está completo y las cuatro casillas se comportan; añadí anidamiento
y clave sucia por mi cuenta:

```
[2x2 detalle+mascara]        escrita | redactada: True | parcial: None
[2x2 detalle+NUL]            escrita | redactada: True | parcial: None
[2x2 parcial+mascara]        escrita | redactada: True | parcial: None
[2x2 parcial+NUL]            escrita | redactada: True | parcial: None
[2x2 parcial+NUL anidado]    escrita | redactada: True | parcial: None
[2x2 parcial+clave sucia NUL] escrita | redactada: True | parcial: None
[2x2 parcial+clave sucia *]  escrita | redactada: True | parcial: None
[2x2 limpio]                 escrita | redactada: False | parcial: {'i': 'A B'}
```

`_texto_sucio` recorre la **estructura** — claves incluidas, listas
incluidas, recursivo — en vez de su serialización, que era la causa exacta
del agujero. Y el caso limpio sale sin tocar: no redacta de más.

---

## NUEVO-2 — CERRADO

```
[RANGO id=bigint+1]                 -> Rechazo
[RANGO id=bigint limite]            -> escribible
[RANGO id_persona=bigint+1]         -> Rechazo
[RANGO id_convocatoria=bigint min-1]-> Rechazo
[RANGO instrumento=integer+1]       -> Rechazo
[RANGO instrumento=integer limite]  -> escribible
```

Los límites exactos se aceptan y los límites ±1 se rechazan, y
`instrumento` está tratado como `integer` y no como `bigint`, que es el
error silencioso que se podía cometer aquí.

---

## NUEVO-3 — CERRADO

La máscara inicial va ahora en una pasada propia, la primera. Probé los
cuatro cruces, incluidos dos que no había reportado:

```
[NUEVO-3 NUL en el mismo campo]   -> PersonaFisicaEnL1 (bien)
[NUEVO-3 NUL en campo anterior]   -> PersonaFisicaEnL1 (bien)
[NUEVO-3 entero desbordado]       -> PersonaFisicaEnL1 (bien)
[NUEVO-3 nif enmascarado + NUL]   -> PersonaFisicaEnL1 (bien)
```

La restricción del propietario gana a cualquier otra clasificación, que es
el orden correcto. Mutación (devolver el paso del NUL al frente) → 3 rojos
con `DID NOT RAISE PersonaFisicaEnL1`.

---

## NUEVO-4 — CERRADO, y la afirmación de que "habría encontrado NUEVO-1" es cierta: la verifiqué

La igualdad valor a valor cubre ahora las cuatro columnas espejadas
(`concesion.beneficiario_raw`, `concesion.nif_beneficiario`,
`cuarentena.detalle`, `cuarentena.parcial`), con nueve valores cada una
—incluidos dos con `NUL`— y aceptando como "rechazo" las dos maneras en que
el motor puede rechazar (`CheckViolation` y `DataError`), que es lo
correcto: al módulo le da igual por qué vía, sólo si puede escribirlo.

La afirmación no la di por buena: devolví `_texto_sucio` al predicado
viejo sobre `json.dumps` (MR-N1) y miré qué se pone rojo.

```
FAILED ...TestElEspejoCoincideConElEsquema::
       test_cuarentena_parcial_el_espejo_y_la_base_dicen_lo_mismo[CON UN NUL EN MEDIO \x00 Y MAS TEXTO]
FAILED ...TestElEspejoCoincideConElEsquema::
       test_cuarentena_parcial_el_espejo_y_la_base_dicen_lo_mismo[\x00EMPIEZA POR NUL]
FAILED ...TestCuarentenaConTextoQueLaTablaRechaza::test_un_nul_dentro_de_parcial_tambien_se_redacta
FAILED ...TestCuarentenaConTextoQueLaTablaRechaza::test_un_nul_anidado_dentro_de_parcial_tambien
4 failed, 147 passed
(psycopg/cursor.py:117: UntranslatableCharacter)
```

Las dos parametrizaciones que se ponen rojas son **exactamente** las de
`parcial` con `NUL`, y fallan con la `UntranslatableCharacter` que NUEVO-1
describía. Confirmado: tal como queda, esta parametrización habría
encontrado el hallazgo.
~~~~~
