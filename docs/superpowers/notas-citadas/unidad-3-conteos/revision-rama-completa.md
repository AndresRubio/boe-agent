# Cited excerpts — `unidad-3-conteos/revision-rama-completa.md`

Source: `.superpowers/sdd/unidad-3-conteos/revision-rama-completa.md`, ignored by git, last modified 2026-09-16.
Copied 2026-10-16: **the whole file**. Why these copies
exist, and how far to trust them: [`../README.md`](../README.md).

## The whole file

Cited by: `tests/comandos/test_barrido.py:672`, `tests/comandos/test_barrido.py:714`, `tests/db/test_conteos.py:347`, `PROGRESS.md:1138`, `PROGRESS.md:1156`, `PROGRESS.md:1211`, `PROGRESS.md:1222`, `PROGRESS.md:1295`, `PROGRESS.md:1327`, `PROGRESS.md:1364`.

Source lines 1–593:

~~~~~text
# Revisión de rama completa — unidad 3 (`construccion/unidad-3`)

Revisor en solo lectura. No se ha tocado ningún fichero del repositorio salvo
este documento: `git status --porcelain` limpio antes y después. Las mutaciones
se ejecutaron sobre una copia del árbol en el scratchpad
(`$SCRATCH/mut`, `rsync` sin `.git`/`.venv`/worktrees) y contra bases de datos
desechables levantadas por `conexion_bd`.

Cada hallazgo lleva **EJECUTADA** con la mutación concreta y lo observado, o
**SOSPECHA** cuando solo se razona. No hay ninguna SOSPECHA en los hallazgos
críticos o importantes.

**Veredicto: NO APROBADO.** Un crítico, tres importantes, diez menores. El
crítico es de arreglo estrecho (una guarda de ~10 líneas y un test); todo el
resto de la maquinaria de la unidad está bien y está fijada.

---

## Nota de método: el arnés, y el canario que lo demuestra

El aviso de la revisión de la tarea 1 es real y me lo encontré: el venv tiene
`boe_agent` instalado en editable vía `.pth`
(`.venv/…/_editable_impl_boe_agent.pth` → `/Users/autobot/…/boe-agent/src`), así
que una copia en el scratchpad importaría el módulo **del repositorio real** y
toda mutación daría verde.

Arnés usado:

```
cd $SCRATCH/mut && PYTHONPATH=$SCRATCH/mut/src PYTHONDONTWRITEBYTECODE=1 \
  /…/boe-agent/.venv/bin/python -m pytest -q -p no:randomly
```

`PYTHONPATH` gana sobre las entradas de `.pth` (que `site` añade al final), y
`DIRECTORIO_POR_DEFECTO = Path(__file__).resolve().parents[3] / "migraciones"`
resuelve entonces a las migraciones **de la copia**, así que también se pueden
mutar los CHECK. Comprobado:

```
PYTHONPATH=$SCRATCH/mut/src python -c "import boe_agent.comandos.barrido as b; print(b.__file__)"
→ /…/scratchpad/mut/src/boe_agent/barrido.py
```

**Canario 1 (Python).** `barrido._sondear`: `if total == 0:` → `if total == -999:`.
Esperado rojo, observado rojo: `1 failed, 26 passed`
(`test_una_sonda_que_declara_cero_no_es_un_conteo_de_cero`, con
`ObservacionIncoherente` desde `conteos.py:227`).

**Canario 2 (SQL).** `0006_conteos_dia.sql`:
`CHECK (ventana ~ '^\d{4}-\d{2}-\d{2}$')` → `CHECK (ventana <> '')`. Esperado
rojo, observado rojo: `3 failed, 77 passed`.

Línea base sin mutar, en el repositorio y en la copia: **271 passed, 7
deselected**.

Se ejecutaron **28 mutaciones**. Las 24 que se listan al final fueron a rojo;
las 4 que sobrevivieron son los hallazgos I1 e I2.

---

# CRÍTICO

## C1 — Un día que L0 ya tiene y que la fuente pasa a declarar vacío se informa como sano

**Fichero:** `src/boe_agent/barrido.py:288-297` (el `except bdns.VentanaVacia`
de `_barrer_dia`).

```python
    try:
        declarado = _sondear(cliente, dia)
    except bdns.VentanaVacia as exc:
        # No es un fallo: es un día que la fuente declara vacío, …
        return ResultadoDia(ventana, conteos.ACCION_VACIA, None, error=_describir(exc))
```

La sonda se clasifica **antes de preguntarle nada a L0**. El día se anota como
`vacia`, que por decisión explícita del diseño *no es un fallo*: no cuenta en
`fallos`, no entra en `ventanas_con_fallo`, el CLI sale con 0, y
`_ACCIONES_QUE_VERIFICAN` la cuenta como **verificación** para
`conteos.ventanas_no_verificadas_desde` (`conteos.py:56-61`). Eso es correcto
para un día que nunca se ingirió. No lo es para un día del que L0 **ya sostiene
registros**.

### Escenario de fallo concreto

`2026-02-01` está en L0 con 5 registros, cobertura declarable. En el barrido
siguiente la fuente declara `totalElements: 0` para ese día — sea porque el día
encogió a cero (el caso que el propio Addendum contempla: *"A day that shrinks
to zero cannot be recorded in L0 at all"*), sea porque es una de las formas que
esta API tiene de fallar sin decirlo, que es lo que el docstring de `_sondear`
admite en voz alta:

> «desde aquí un `totalElements: 0` con status 200 es indistinguible de una de
> las cinco formas que tiene esta API de fallar sin decirlo»
> — `barrido.py:165-167`

El barrido no sondea el conflicto, no re-pagina, no informa de nada, y
`paginas_redactadas.cobertura` **sigue publicando los 5 registros viejos** con total aplomo.

### EJECUTADA — sonda P1

Test de sonda (fuera del repositorio) que ingiere cuatro días, quita uno de la
fuente falsa y barre:

```
[P1] accion   = vacia
[P1] resumen  = {'dias': 4, 'ingeridas': 0, 'repaginadas': 0, 'sin_cambios': 3,
                 'vacias': 1, 'fallos': 0, 'ventanas_con_fallo': []}
[P1] filas L0 del dia intactas: True
[P1] cobertura sigue publicando: {'paginas': 1, 'page_size': 10,
     'total_elements': 5, 'registros': 5, 'descartados': 0, 'recibidos': 5}
[P1] recorridos: []
```

`fallos: 0`. El CLI sale con 0. El día queda además marcado como *verificado*
para el re-barrido periódico.

### EJECUTADA — y no hay ningún test que fije el comportamiento, ni en un sentido ni en el otro

Apliqué en la copia el arreglo candidato (en el `except bdns.VentanaVacia`,
preguntar por `_hay_observaciones` y devolver `ACCION_FALLO` si L0 ya tiene la
ventana) y corrí la suite entera:

```
271 passed, 7 deselected
```

Verde con el comportamiento actual y verde con el contrario. La región no está
cubierta por ninguna aserción. El único test que toca el camino,
`test_una_sonda_que_declara_cero_no_es_un_conteo_de_cero`
(`tests/test_barrido.py:650`), parte de **L0 vacío**, que es justamente el caso
en el que `vacia` sí es correcto.

### Por qué es crítico y no importante

Es la forma exacta del defecto de la casa: la guarda — el parte de fallos del
barrido, del que el docstring de `barrer` dice *«Un barrido que se tragara el
fallo de un día e informara "0 cambios" sería el falso "todo en orden" que esta
unidad existe para impedir»* (`barrido.py:395-397`) — **se cumple mientras la
propiedad que protege se incumple**: lo que L0 sostiene y lo que la fuente
declara se contradicen de plano para ese día y el barrido dice que todo está en
orden. Y es un camino de **lectura** (la clasificación de la sonda) añadido para
proteger un camino de **escritura** (que nunca se guarde un 0), exactamente
donde el proyecto ya se dejó los dos defectos que sobrevivieron a la revisión
por tarea.

### El plan también se equivoca aquí, y conviene decirlo

El PLAN no cubre este caso, y en un punto empuja en la dirección contraria. La
restricción global 5 dice:

> «**A suspiciously empty result is an error, not a data point** (invariant 4).
> `totalElements: 0` already raises `bdns.VentanaVacia` at window grain.»

y `AGENTS.md` lo repite («A suspiciously empty result is an error state, not
data»). El Addendum, al tratar el día que encoge a cero, solo llega a decir:

> «This is why the ledger needs its own "confirmed empty" observation, which the
> error row with `total_elements IS NULL` already provides.»

Es decir: el plan resuelve **dónde se registra** un día vacío y no dice nada
sobre **qué debe informar el barrido** cuando ese día ya estaba en L0. La unidad
eligió "hecho verificado, no fallo" para los dos casos a la vez. Para el día que
nunca se vio, la elección es buena y hay que conservarla — un domingo sin
concesiones no puede dejar un cron en rojo para siempre. Para el día que L0 ya
tiene, es un parte de salud sobre una contradicción.

### Arreglo sugerido (estrecho)

En el `except bdns.VentanaVacia`, antes de devolver `ACCION_VACIA`, preguntar
`_hay_observaciones(...)`. Si L0 tiene la ventana, es `ACCION_FALLO` con el
mismo texto: el día necesita mirada humana, no una constancia de normalidad.
Un test con L0 poblado, simétrico al que ya existe con L0 vacío, lo fija.

---

# IMPORTANTES

## I1 — El informe por día del CLI no está fijado por nada, y el test que lo parece está satisfecho por el `print` del final

**Ficheros:** `src/boe_agent/barrido.py:451-470` (`_informar`), `:496-499`
(`al_completar=_informar`), `tests/test_barrido.py:830-853`.

El PLAN lo pide como comportamiento **con test**:

> «Report progress **per day as it completes**, not at the end — same reason and
> same shape as `paginas_redactadas.ingerir_dia(al_completar=)` … a summary emitted only at the
> end is taken out by the exception, and on a long sweep it is the only sign of
> progress.»

`TestProgreso` prueba el mecanismo de `barrer(al_completar=...)` con una lista,
y eso está bien. Lo que no prueba nadie es que **el único llamante real** lo
tenga conectado, ni que `_informar` imprima algo.

### EJECUTADA — M25: `_main` deja de pasar `al_completar=_informar`

```
271 passed, 7 deselected
```

### EJECUTADA — M26: `_informar` se reduce a `return None`

```
271 passed, 7 deselected
```

El test que parece cubrirlo,
`test_sale_con_codigo_no_cero_cuando_algun_dia_falla`, afirma
`"2026-01-31" in capsys.readouterr().out`. Esa cadena la imprime también el
`print(resumen)` de `_main:500`, porque el resumen lleva
`'ventanas_con_fallo': ['2026-01-31']`. O sea: **el test se satisface con el
parte emitido solo al final, que es exactamente la cosa que el requisito
prohíbe**. Defecto de la casa, en forma de test.

Hoy el cableado funciona — lo comprobé (sonda P7, salida real del CLI):

```
2026-01-30: ingerida (5 registros)
2026-01-31: ingerida (5 registros)
2026-02-01: ingerida (5 registros)
2026-02-02: vacia -- VentanaVacia: la fuente declara 0 registros …
{'dias': 4, 'ingeridas': 3, …}
```

El hallazgo es que nada lo sostiene. Consecuencia si se rompe: un barrido del
histórico (1.716 días, y bastante más de tres minutos en cuanto haya reintentos)
no enseña nada hasta terminar, y si revienta a mitad el operador se queda con un
traceback pelado y sin saber qué días llegaron a hacerse — la lección de
`cargar_todas` que el propio docstring cita.

**Arreglo:** un test que corra `_main` sobre un rango sano y afirme una línea por
día en `capsys`, distinguible del `print(resumen)` (p. ej. `out.splitlines()[:4]`
o `"(5 registros)" in out`).

## I2 — Dos de los seis contadores del resumen no los mira ningún test, y el mapeo `accion → contador` no está verificado

**Ficheros:** `src/boe_agent/barrido.py:88-94` (`_CONTADOR`), `:417-442`.

Las aserciones sobre el resumen en `tests/test_barrido.py` son exactamente
estas: `fallos` (×6), `ventanas_con_fallo` (×4), `dias` (×2), `repaginadas`
(×1), `vacias` (×2). **`ingeridas` y `sin_cambios` no aparecen nunca.** Y no hay
ninguna comprobación de que los contadores sumen `dias`.

### EJECUTADA — M20: `_CONTADOR[ACCION_SIN_CAMBIOS] = "ingeridas"`

```
271 passed, 7 deselected
```

### EJECUTADA — M24: `_CONTADOR[ACCION_INGERIDA] = "sin_cambios"`

```
271 passed, 7 deselected
```

Con M24, un backfill de 1.716 días recién ingeridos se informa como
`{'ingeridas': 0, 'sin_cambios': 1716}` — *"no ha cambiado nada"* sobre una
descarga completa — y la suite sigue verde. El libro de conteos queda bien; lo
que miente es el parte que lee la persona, que es precisamente contra lo que
avisa el docstring de `paginas_redactadas.guardar_pagina`:

> «Un operador que leyera `{'modificadas': 3}` concluiría que hubo tres
> correcciones de concesiones donde no hubo ninguna, que es la clase de dict de
> contadores de aspecto saludable sobre otra realidad que este proyecto lleva
> corrigiendo.»

Lo mismo, un nivel más arriba, sin fijar.

Además falta el equivalente de
`test_todo_estado_que_devuelve_guardar_pagina_tiene_contador`
(`tests/test_l0.py:612`, `assert estados == set(paginas_redactadas._CONTADOR)`): no hay ningún
test que compare `set(barrido._CONTADOR)` con `conteos.ACCIONES`, pese a que el
comentario de `_CONTADOR` invoca esa misma disciplina («Explícito, como
`paginas_redactadas._CONTADOR`»).

**Arreglo:** `assert set(barrido._CONTADOR) == conteos.ACCIONES`; una aserción de
`sin_cambios`/`ingeridas` en los tests que ya barren esos días; y, barato y
total, `assert sum(resumen[k] for k in _CONTADOR.values()) == resumen["dias"]`.

## I3 — La mitigación documentada del hueco conocido no mitiga

**Ficheros:** `src/boe_agent/barrido.py:399-405` (docstring de `barrer`), y
PLAN.md, "The load-bearing design decision", tercer punto.

El docstring dice:

> «una corrección en el sitio que no cambie el número de registros del día es
> invisible a la sonda … Es un hueco conocido y **su mitigación es el re-barrido
> periódico completo**, que se apoya en `conteos.ventanas_no_verificadas_desde`»

y el PLAN lo repite («the periodic full re-sweep … the documented mitigation for
the known gap»). No es cierto: el re-barrido periódico hace **la misma sonda y
la misma comparación**, así que por definición no puede ver una corrección que
no mueve el conteo, se ejecute una vez o mil. Lo único que lo vería es volver a
traer el día y comparar hashes, y `barrer` no tiene modo "re-pagina aunque
cuadre".

### EJECUTADA — sonda P5

Día ingerido con 5 registros; la fuente corrige el contenido (otro `importe`)
sin cambiar el número. Tres barridos seguidos:

```
[P5] pasada 0: recorridos=[] resumen={… 'sin_cambios': 1, 'fallos': 0 …}
[P5] pasada 1: recorridos=[] resumen={… 'sin_cambios': 1, 'fallos': 0 …}
[P5] pasada 2: recorridos=[] resumen={… 'sin_cambios': 1, 'fallos': 0 …}
[P5] hash en L0 sin tocar: True
[P5] libro: ['sin_cambios', 'sin_cambios', 'sin_cambios']
[P5] ventanas_no_verificadas_desde(ahora+1d): ['2026-01-30']
```

`ventanas_no_verificadas_desde` devuelve la ventana correctamente — esa función
hace su trabajo —, pero devolverla a `barrer` produce otro `sin_cambios`. El
hueco no está mitigado: está descrito y luego declarado mitigado.

No pido implementar aquí el re-paginado forzoso. Pido que la frase deje de
afirmar lo que no es, porque **unidad 4 va a apoyarse en ella**: la garantía real
de esta unidad es *"L0 está al día en número de registros por ventana"*, no
*"L0 está al día"*.

---

# MENORES

**m1 — `barrer` destruye en silencio el trabajo no confirmado del llamante.**
`_resolver_dia:342` hace `conn.rollback()` dentro del `except
CoberturaIrreconciliable`, que es el camino normal de un día nunca visto.
EJECUTADA (sonda P4): un `CREATE TABLE` + `INSERT` sin confirmar del llamante
desaparece (`UndefinedTable` al leerla después). `paginas_redactadas.cobertura` quitó
deliberadamente su `rollback` por este mismo motivo y lo dejó escrito en su
docstring; el barrido lo reintroduce. Es defendible — el barrido es el
orquestador y es dueño de la transacción —, pero la precondición documentada de
`barrer` (`barrido.py:407-414`) solo habla de `autocommit`. Debería decir
también que la transacción tiene que venir limpia.

**m2 — El CHECK de coherencia tiene tres ramas, no cinco.**
`0006_conteos_dia.sql:164-171` es `CASE accion WHEN 'vacia' … WHEN 'fallo' …
ELSE … END`. Es **total** y cada rama casa con lo que el barrido escribe
(comprobado caso por caso contra las cinco `ResultadoDia` posibles), así que hoy
es correcto. Pero el comentario de la propia migración (`:100-105`, `:153-163`),
`progress.md` y el docstring de `TestAccionCoherente`
(`tests/test_conteos.py:352-358`) dicen los tres «un `CASE` con las cinco
ramas» / «las cinco ramas del `CASE`», y no lo es. Importa porque el `ELSE` es un
**valor por defecto silencioso**: una sexta `accion` futura quedaría clasificada
como patrón de éxito sin que nada se pusiera rojo — justo la propiedad que
`_CONTADOR` sí tiene («que un estado sin contador reviente en vez de perderse»).

**m3 — `accion='fallo'` con `error` **y** `error_accion` rellenos se acepta.**
Es una combinación sin significado asignado que el barrido no escribe nunca.
Inofensiva hoy; se menciona porque el CHECK se presenta como exhaustivo.

**m4 — `conteos_dia_ventana_es_iso` comprueba forma, no validez.**
`9999-99-99` pasa. Inalcanzable hoy: todo lo que el barrido escribe sale de
`date.isoformat()`. (Un `CHECK (ventana::date IS NOT NULL)` sería total, pero
haría inmutable el tipo; no lo pido.)

**m5 — Docstring inexacto sobre `now()`.** `registrar_observacion`
(`conteos.py:161-164`) dice que el `COALESCE` resuelve `now()` «en el momento del
INSERT». `now()` en Postgres es `transaction_timestamp()`, y en el camino
`sin_cambios` del barrido la transacción arranca en la consulta de
`paginas_redactadas.cobertura`, no en el INSERT. El comentario del test
(`tests/test_conteos.py:585-587`) dice lo correcto; el docstring del módulo, no.

**m6 — Si `registrar_observacion` lanza, se cae el barrido entero.**
`barrer:429-436` la llama fuera de cualquier `except`. Hoy es inalcanzable en
producción y lo verifiqué: `_sondear` rechaza el 0 y los negativos;
`recorrer_dia` lanza `VentanaVacia` con total 0 y `PaginacionIncompleta` con
total negativo, así que `resumen["total_elements"]` siempre es > 0;
`_describir` nunca produce cadena vacía; `ventana` siempre es ISO; y `accion`
siempre sale del conjunto cerrado. Pero lo observé de verdad al ejecutar el
canario 1: con la guarda del 0 quitada, el barrido murió en el **primer** día con
`ObservacionIncoherente` en vez de anotar el fallo y seguir con los otros tres —
y `ObservacionIncoherente` es un `ErrorIngesta`, o sea de la familia que la
unidad dice tratar como "anótalo y sigue". Merece una línea de comentario
diciendo por qué no hace falta el `except`, o el `except`.

**m7 — `PersonaFisicaEnL0` entra por la puerta de "anótalo y sigue".**
Es `ErrorIngesta` (`paginas_redactadas.py:231`), luego `_FALLOS_DE_UN_DIA` la captura y el
barrido anota `fallo` y pasa al día siguiente, reintentando un filtro roto en
los 1.715 días restantes. El comentario de `paginas_redactadas._CHECKS_DE_ESTE_CODIGO` razona
explícitamente sobre esa puerta y concluye que un hash roto no debe pasarla; un
**filtro** roto —la restricción vinculante del proyecto— sí la pasa. No hay fuga
de datos: `_verificar_sin_personas_fisicas` corre antes de tocar la base y el
CLI sale distinto de cero. Es un problema de aporrear una API pública tras un
WAF 1.700 veces con un filtro que ya sabemos roto, no de persistencia.

**m8 — No hay corte por fallos consecutivos.** Con `Cliente()` por defecto
(`reintentos=3`, `espera_base=0.5`), un bloqueo del WAF que afecte a todos los
días produce ~5.100 peticiones y ~43 minutos de espera antes de terminar. El
PLAN no lo pide y la salida es distinta de cero; se anota para la unidad que
programe el cron.

**m9 — El día que pierde una página entera deja el cron en rojo para siempre.**
EJECUTADA (sonda P3): tres barridos seguidos, **2 peticiones de página en cada
uno**, tres filas `fallo`, `ventanas_con_fallo` no vacío y por tanto salida
distinta de cero en cada pasada. El límite está bien documentado y bien fijado
(`test_un_dia_multipagina_que_pierde_una_pagina_no_cuadra_pero_no_se_da_por_bueno`
comprueba contra `cobertura`, no contra un contador, y va a rojo si alguien lo
"arregla"). Lo que no está dicho en ningún sitio es que ese día vuelve a pedir
todas sus páginas en cada barrido y mantiene el código de salida en rojo
indefinidamente.

**m10 — Nit de test.** `tests/test_barrido.py:321` filtra el espía por la cadena
literal `"l0_paginas"` en vez de por `paginas_redactadas._TABLA`; un renombrado dejaría el filtro
sin emparejar nada y la aserción pasaría vacía. Lo respalda la aserción de la
línea siguiente (`filas_l0(conn) == antes`), así que no es explotable.

---

# Lo que se comprobó y está bien (por si alguien lo da por no mirado)

## La decisión de carga: la línea base es `paginas_redactadas.cobertura()`

Es cierto en el código (`barrido.py:331`) y —lo que importa— está fijado contra
el atajo en su forma más plausible.

**EJECUTADA — M1b, el atajo "de rendimiento" que un adversario escribiría:**
antes de consultar L0, mirar `conteos.ultima_observacion` y devolver
`sin_cambios` si el conteo coincide y la última acción no fue un fallo.

```
FAILED tests/test_barrido.py::TestCambioDetectado::test_un_total_corrompido_en_l0_dispara_un_unico_repaginado
1 failed, 26 passed
```

Falla por la razón correcta (`del_barrido.recorridos == []` frente a
`['2026-01-31']`: cero peticiones de página, no un contador). La variante burda
(sustituir la línea base por el libro) se lleva 7 tests por delante. El test que
lo sostiene es **uno solo**, pero es preciso y su docstring explica por qué el
primer barrido del test no es atrezo.

**EJECUTADA — M2:** quitar la segunda `paginas_redactadas.cobertura` posterior al re-paginado
(`barrido.py:361`) → 2 rojos. La verificación no es decorativa.

## El rollback antes de anotar un fallo, en todos los caminos

Enumerados los caminos que llegan a `registrar_observacion`: (1) sonda que lanza
`VentanaVacia` o `_FALLOS_DE_UN_DIA` — sin trabajo de base previo, y el día
anterior cerró con `conn.commit()`; (2) `_resolver_dia` que devuelve —
transacción limpia o confirmada por `guardar_pagina`; (3) `_resolver_dia` que
lanza — `conn.rollback()` en `barrido.py:308`. Y dentro de `_resolver_dia`, el
`rollback` de `:342` cubre el único punto donde se sigue usando la conexión tras
tragarse una excepción.

**EJECUTADA — M3** (quitar el `rollback` de `:308`) y **M4** (quitar el de
`:342`): cada uno rojo con `InFailedSqlTransaction`, en
`test_un_dia_cuyo_fallo_deja_la_transaccion_abortada_no_tumba_el_barrido`. Los
dos están pinchados por ese único test, que es el que el brief señalaba; lo
importante es que cubre **los dos**, no solo uno.

## El CHECK de coherencia, arma por arma

Comprobado a mano que las cinco `ResultadoDia` que el barrido puede producir
satisfacen el CASE y el xor, y por mutación que cada arma rechaza lo que dice
rechazar:

| Mutación (EJECUTADA) | Resultado |
|---|---|
| M5 `ELSE … ` → `ELSE TRUE` | 3 failed |
| M6 rama `'fallo'` → `TRUE` | 1 failed |
| M7 rama `'vacia'` → `TRUE` | 2 failed |
| M9 `total_elements > 0` → `>= 0` | 3 failed (incluido el INSERT directo que rodea el módulo) |
| M10 CHECK ISO → `ventana <> ''` | 3 failed |

## Fechas: todos los caminos de una fecha generada

Las rutas son `dia.isoformat()` → `ventana` (libro, L0, `_hay_observaciones`) y
`_fecha_bdns(dia)` → petición, las dos desde el mismo `date`.

| Mutación (EJECUTADA) | Resultado |
|---|---|
| M14 `contar_dia` con `%m/%d/%Y` (día y mes intercambiados) | **16 failed** |
| M27 etiqueta del libro desplazada un día | 5 failed |
| M28 etiqueta del libro en `dd/mm/aaaa` | 7 failed |

`_como_lo_entiende_bdns` (`tests/test_barrido.py:76-91`), que es el helper del
que depende toda la fuente falsa, está **calibrado contra las medidas en vivo**:
`32/13/2025` → `2026-02-01`, `09/03/2026` → `2026-03-09`, ISO → `ValueError` →
400. Reproduce las tres. No es un helper que derive el valor de lo que se
compara: el test también afirma las cadenas crudas que viajaron
(`tests/test_barrido.py:365-370`).

## La corrección de `paginas_redactadas.guardar_pagina` (el defecto del día que crece)

**EJECUTADA — M11:** sacar `total_anterior == total_elements` de la comparación
→ **9 failed**, entre ellos dos de `test_barrido.py`, o sea el defecto se ve
desde la rama entera y no solo desde la unidad 2.

**EJECUTADA — M19:** invertir la precedencia (`redeclarada` antes que
`modificada`) → 5 failed.

Y el décimo defecto de la casa —el helper `_guardar` derivando `total_elements`
de los mismos campos que se comparan— está de verdad cerrado:

**EJECUTADA — M18:** sacar `descartados_anterior == descartados` de la
comparación → 3 failed (`test_un_descarte_distinto_con_el_mismo_contenido_anade_observacion`,
`test_recontada_y_modificada_no_se_confunden`). Antes del endurecimiento de
`f6c513e`, esta mutación quedaba verde.

## El límite que sí queda, y que es el límite real

`test_un_dia_multipagina_que_pierde_una_pagina_no_cuadra_pero_no_se_da_por_bueno`
fija el comportamiento **real**, no una descripción: comprueba contra
`cobertura` (que lanza), contra el número de peticiones (2, una sola pasada) y
contra el texto del motivo («totalElements distintos»), que es lo que distingue
"esto no converge, no lo vuelvas a paginar" de "se cayó la red". El docstring de
`_barrer_dia` distingue además, correctamente, encoger-perdiendo-una-página (no
converge) de encoger-sin-perderla (sí converge, y hay test). Ninguno de los
límites declarados resultó ser un defecto vivo disfrazado.

## Otras mutaciones a rojo

| Mutación (EJECUTADA) | Resultado |
|---|---|
| M12 `if resumen["fallos"]:` → `if False:` (CLI siempre sale 0) | 1 failed |
| M13 `_ACCIONES_QUE_VERIFICAN = ACCIONES` (un fallo cuenta como verificación) | 2 failed |
| M15 `_FALLOS_DE_UN_DIA = (Exception,)` (el barrido se traga los bugs) | 1 failed |
| M16 quitar `httpx.TransportError` del conjunto | 2 failed |
| M17a `_hay_observaciones` siempre `True` | 4 failed |
| M17b `_hay_observaciones` siempre `False` | 3 failed |
| M21 no listar la ventana fallida | 2 failed |
| M22 `registrar_observacion` no escribe en `sin_cambios` (criterio 5) | 12 failed |
| M23 `ultima_observacion` con `ORDER BY … ASC` | 2 failed |

## Seams que resultaron limpios

- **`page_size` distinto del almacenado.** Sonda P6: L0 a `pageSize=2`, barrido a
  `pageSize=10` sobre un día que creció → `repaginada`, los dos recortes conviven
  en `l0_paginas` y `cobertura` responde por el recorte vigente (el más reciente)
  con la cifra correcta. Correcto, y es el modelo de la unidad 2, no algo nuevo.
- **El conteo que se anota de un día re-paginado.** Sonda P2: la sonda declara 5
  y el recorrido trae 7; se anota **7** (lo que de verdad se trajo), sin error,
  y `cobertura` cuadra en 7. Coincide con el docstring. *(No hay test que lo
  distinga — en todos los tests la sonda y el recorrido coinciden —, pero el
  comportamiento es el documentado y el correcto.)*
- **Propiedad de la transacción.** `guardar_pagina` es dueña de la suya (una
  página, un commit) y `barrer` de la del día; `conteos` y `paginas_redactadas.cobertura` no
  cierran nada, como prometen. No encontré ninguna conexión reutilizada tras un
  error sin rollback de por medio, salvo lo dicho en m1 (que va en la dirección
  contraria: rollback de más, no de menos).
- **Concurrencia:** ninguna, como manda el Addendum, y bien justificado con la
  medición. Nada impide dos barridos simultáneos sobre el mismo rango (no hay
  advisory lock), pero el resultado sería trabajo duplicado y filas duplicadas,
  no incoherencia: ambos escriben el mismo total y `conteos_dia_grano` no choca
  porque `now()` difiere.
- **La sonda y el filtro de fecha.** `contar_dia` delega en
  `contar_concesiones`, que es lo que cubre el test diferencial `red`
  (`test_finalidad_y_ventana_de_fechas_filtran_de_verdad`, que además ensancha
  por `fechaDesde` y por `fechaHasta` por separado). Y si la fuente dejara caer
  el filtro de fecha, la sonda devolvería el total de la tabla, el día no
  cuadraría, se re-paginaría y `_verificar_dia` lo cazaría. Sin hueco.
- **`_CHECKS_DE_LA_FUENTE` / `_CHECKS_DE_ESTE_CODIGO` de `conteos`:** el test de
  completitud contra `pg_constraint` está y exige igualdad en los dos sentidos
  más disyunción vacía. `test_accion_valida_acepta_exactamente_ACCIONES` compara
  contra `pg_get_constraintdef`, no contra una promesa.

---

# ¿Es esta unidad lo bastante sólida para construir la unidad 4 encima?

**Sí, con el crítico arreglado y con dos advertencias escritas en el sitio donde
la unidad 4 las vaya a leer.**

La maquinaria central está bien y está sostenida: la línea base es L0 y el atajo
prohibido va a rojo; el día multipágina que crece converge de verdad y se
comprueba contra `cobertura`; un día que falla no tumba el barrido, no
desaparece y saca al CLI con código distinto de cero; las fechas generadas no
pueden llegar a la fuente por ninguna ruta sin guardar. De 28 mutaciones
adversariales, 24 fueron a rojo, y las 4 supervivientes son de informe y de
cableado del CLI, no del camino de datos.

Lo que la unidad 4 tiene que dar por sabido:

1. **La garantía de esta unidad es sobre el *número* de registros de una
   ventana, no sobre su contenido** (hallazgo I3). Una corrección en el sitio que
   no mueva el conteo es invisible y seguirá siéndolo: la unidad 4 parseará el
   registro viejo a L1 y nada lo marcará. La frase «su mitigación es el
   re-barrido periódico» no es cierta hoy.
2. **Un `fallos: 0` no significa hoy "L0 concuerda con la fuente en todos los
   días del rango"** (crítico C1), porque un día que la fuente declara vacío y
   que L0 ya tenía queda como `vacia` sin que nadie chille. Mientras no se
   arregle, la unidad 4 puede defenderse sola: una fila `accion='vacia'` cuya
   ventana tiene páginas en `l0_paginas` es exactamente ese caso y es detectable
   con una consulta.
3. **`l0_paginas` puede contener varios recortes (`page_size`) de la misma
   ventana**, y la única lectura correcta es la misma regla que usa
   `paginas_redactadas.cobertura`: el `page_size` de la observación más reciente, y dentro de él
   la última observación de cada página (`fetched_at DESC, id DESC`). Sumar sin
   esa regla mezcla particiones. No es nuevo de esta unidad, pero el barrido
   hace más probable que convivan.
4. **`cobertura` se niega en vez de contestar**, y una ventana que perdió una
   página entera se niega para siempre. La unidad 4 necesita un camino para "no
   hay cobertura declarable" que no sea un cero.
~~~~~
