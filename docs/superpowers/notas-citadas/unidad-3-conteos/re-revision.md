# Cited excerpts — `unidad-3-conteos/re-revision.md`

Source: `.superpowers/sdd/unidad-3-conteos/re-revision.md`, ignored by git, last modified 2026-09-16.
Copied 2026-10-16: **the whole file**. Why these copies
exist, and how far to trust them: [`../README.md`](../README.md).

## The whole file

Cited by: `PROGRESS.md:1303`, `PROGRESS.md:1310`.

Source lines 1–303:

~~~~~text
# Re-revisión de unidad 3 — cierre de hallazgos (`construccion/unidad-3`)

Revisor en solo lectura. No se ha tocado ningún fichero del repositorio salvo
este documento: `git status --porcelain` limpio antes y después. Las
mutaciones se ejecutaron sobre una copia del árbol en el scratchpad
(`rsync -a --exclude .git --exclude .venv --exclude .worktrees`) contra una
base de datos Postgres real (contenedor `boe-agent-db-1`, puerto 5433,
levantado por `conexion_bd`/testcontainers).

## Arnés: comprobación y canario

El venv del repositorio real tiene `boe_agent` instalado en editable vía
`.pth` (`_editable_impl_boe_agent.pth` → `.../boe-agent/src`), el mismo
riesgo que documentó la revisión de rama completa: una copia ingenua en el
scratchpad importaría el módulo del repositorio real y toda mutación daría
verde sin que nada la ejerciera.

Arnés usado:

```
cd $SCRATCH/mut && PYTHONPATH=$SCRATCH/mut/src PYTHONDONTWRITEBYTECODE=1 \
  <repo>/.venv/bin/python -m pytest -q -p no:randomly
```

Comprobado antes de confiar en él:

```
PYTHONPATH=$SCRATCH/mut/src python -c "import boe_agent.comandos.barrido as b; print(b.__file__)"
→ .../scratchpad/mut/src/boe_agent/barrido.py   (no el del repo real)
```

**Canario** (el mismo que usaron las dos revisiones previas):
`barrido._sondear`: `if total == 0:` → `if total == -999:`. Esperado rojo,
observado rojo: `3 failed, 277 passed` (línea base son 280, no 271 — la
suite ha crecido con la ronda de correcciones).

Nota de método encontrada y corregida sobre la marcha: `rsync -a` copió
también los `__pycache__` existentes en el repositorio real, con mtimes
preservados. El primer resultado de una mutación (C1-A) mostró tracebacks
apuntando a `/Users/.../boe-agent/tests/test_barrido.py` — la ruta del
**repositorio real**, no de la copia — porque el bytecode cacheado de
`assertion-rewrite` conserva el `co_filename` de cuando se compiló
originalmente. No es un fallo de aislamiento (las mutaciones sobre
`barrido.py` sí se ejercitaban: el conteo de fallos coincidía exactamente
con lo esperado en cada caso, y una vez borrados los `__pycache__` los
tracebacks pasaron a apuntar a la copia), pero purgué
`find $SCRATCH/mut -name __pycache__ -exec rm -rf {} +` antes de cada
mutación posterior para no dejar ambigüedad.

**Línea base, en el repositorio y en la copia: 280 passed, 7 deselected.**
Confirmado dos veces (antes de empezar y al final, tras restaurar todas las
mutaciones).

Cada fichero mutado se restauró desde una copia de respaldo tomada antes de
empezar y se comprobó **idéntico byte a byte** contra el original del
repositorio (`diff -q`) después de cada mutación y al final de toda la
sesión, para las cinco rutas tocadas por el paquete de correcciones:
`src/boe_agent/barrido.py`, `src/boe_agent/db/paginas_redactadas.py`,
`src/boe_agent/db/conteos.py`, `tests/test_barrido.py`,
`tests/test_conteos.py`. Todas OK.

---

## C1 — día que L0 ya tiene y la fuente pasa a declarar vacío

**Verdict: CLOSED.**

El arreglo adoptado es el propuesto por la revisión: en el `except
bdns.VentanaVacia` de `_barrer_dia` (`barrido.py:328-363`), preguntar
`_hay_observaciones(conn, ventana=ventana)` **antes** de clasificar. Si L0
ya tiene la ventana → `ACCION_FALLO`; si no → `ACCION_VACIA`, como antes.
`_hay_observaciones` ahora delega en `paginas_redactadas.tiene_observaciones` (nueva,
pública), en vez de una consulta privada contra `paginas_redactadas._TABLA` — cierra
también la deuda que el propio implementador había anotado en la tarea 2.

Se pidió comprobar las dos mitades por separado, invirtiendo cada una.

- **Mitad 1** ("L0 ya tiene la ventana → debe ser fallo"). Mutación: la
  condición `if _hay_observaciones(conn, ventana=ventana):` → `if False:`
  (nunca es fallo, siempre `vacia`, sea cual sea L0).
  **Observado: rojo.** `1 failed` —
  `test_un_dia_que_l0_ya_tiene_y_la_fuente_pasa_a_declarar_vacio_es_un_fallo`.
- **Mitad 2** ("ventana nunca vista → debe seguir siendo `vacia`").
  Mutación: la misma condición → `if True:` (siempre fallo, incluso el día
  nunca visto). **Observado: rojo.** `2 failed` —
  `test_una_sonda_que_declara_cero_sobre_un_dia_nunca_visto_es_vacia` y
  `test_los_cinco_contadores_cuadran_con_lo_que_quedo_en_el_libro`.

Las dos mitades están genuinamente fijadas: invertir cualquiera de las dos
por separado tira al menos un test, y son tests distintos según cuál mitad
se invierte (no es el mismo test cazando las dos casualmente).

El test nuevo (`test_un_dia_que_l0_ya_tiene_...`) además comprueba, con base
de datos real, que el día queda **fuera** de
`conteos.ventanas_no_verificadas_desde(...)` — la mitad del crítico que no
se ve en el resumen y que el coordinador pidió explícitamente vigilar (que
`vacia` contaba como verificación y `fallo` no debe contarlo). El corte se
pone deliberadamente una hora en el pasado para que la aserción pueda
fallar de verdad; lo comprobé leyendo el test, no solo ejecutándolo.

No se re-sondeó comportamiento en vivo (el coordinador ya lo confirmó y la
consigna decía no repetirlo); esta sección es sobre si los *tests* lo
fijan, y lo fijan.

---

## I1 — informe por día del CLI

**Verdict: CLOSED.**

`TestInformePorDiaDelCLI` (`tests/test_barrido.py`) añade dos tests que
corren `_main()` de verdad (vía `_preparar_cli`, con una conexión y un
cliente HTTP sustituidos) y miran `capsys` línea a línea, no el resumen
final.

- **M25** (`_main` deja de pasar `al_completar=_informar`).
  **Observado: rojo.** `2 failed` — ambos tests de
  `TestInformePorDiaDelCLI`.
- **M26** (`_informar` se reduce a `return None`). **Observado: rojo.**
  `2 failed` — los mismos dos tests.

El segundo test
(`test_los_dias_ya_hechos_estan_impresos_cuando_el_barrido_revienta`) mata
el barrido a mitad con un `RuntimeError` (no `ErrorIngesta`, así que sube
crudo) y afirma que el resumen **nunca se imprime** (`"{" not in salida`) y
que, aun así, las líneas de los días ya confirmados están en `capsys`. Este
test es inmune por construcción al agujero original (el `print(resumen)`
final no puede satisfacerlo porque nunca se alcanza), que es exactamente lo
que hacía correcto al test viejo por las razones equivocadas.

---

## I2 — contadores del resumen y mapeo `accion → contador`

**Verdict: CLOSED.**

Dos mecanismos nuevos: `test_cada_accion_del_libro_tiene_su_contador`
(`set(barrido._CONTADOR) == set(conteos.ACCIONES)` y
`barrido._CONTADOR == _CONTADOR_ESPERADO`, un mapeo escrito a mano y
**aparte** en el fichero de test) y
`test_los_cinco_contadores_cuadran_con_lo_que_quedo_en_el_libro` (un
barrido de cinco días que produce las cinco acciones a la vez; lo esperado
se construye leyendo `conteos_dia` de verdad y traduciendo con
`_CONTADOR_ESPERADO`, nunca con `barrido._CONTADOR`).

- **M20** (`_CONTADOR[ACCION_SIN_CAMBIOS] = "ingeridas"`, solo esa entrada).
  **Observado: rojo.** `2 failed` —
  `test_cada_accion_del_libro_tiene_su_contador` y
  `test_los_cinco_contadores_cuadran_con_lo_que_quedo_en_el_libro`.
- **M24** (`_CONTADOR[ACCION_INGERIDA] = "sin_cambios"`, solo esa entrada).
  **Observado: rojo.** Los mismos dos tests.

El detalle que importaba verificar — que `_CONTADOR_ESPERADO` es una
segunda fuente de verdad **independiente**, no una copia de
`barrido._CONTADOR` que arrastraría el mismo intercambio — se confirma
porque ambas mutaciones (M20 y M24) siguen siendo rojo: si el test hubiera
comparado contra sí mismo, alguna de las dos habría quedado verde, que es
justo el defecto que sobrevivió en la primera revisión.

---

## I3 — la mitigación documentada que no mitigaba

**Verdict: NOT FULLY CLOSED** (código corregido y verídico; el documento de
diseño que la revisión también señaló sigue afirmando lo falso).

Lo que se corrigió, y está bien corregido: el docstring del módulo
(`barrido.py:50-57`) y el docstring de `barrer` (`barrido.py:471-507`)
retiran la afirmación de que el re-barrido periódico mitiga el hueco, dicen
por qué no puede mitigarlo (misma sonda, misma comparación), y declaran la
garantía real en la forma que unidad 4 necesita: *"L0 está al día en el
**número** de registros de cada ventana del rango barrido, no 'L0 está al
día'"*. Es una frase que responde exactamente a la pregunta que se me pidió
juzgar — un lector de unidad 4 que llegue a `barrer` (el punto de entrada
natural para entender qué garantiza este módulo) sale con la idea correcta:
número sí, contenido no.

Pero el hallazgo original citaba **dos** sitios con la misma afirmación
falsa: `barrido.py` (corregido) y `PLAN.md`, "The load-bearing design
decision", tercer punto (no corregido). Comprobé:

```
$ git log --oneline --all -- .superpowers/sdd/unidad-3-conteos/PLAN.md
(sin salida — ningún commit de esta unidad ha tocado el fichero)
```

`PLAN.md:72-74` sigue diciendo, sin cambios:

> "When a day was last checked, which is what the periodic full re-sweep
> needs — **the documented mitigation for the known gap** that an in-place
> correction leaving the count unchanged is invisible to the probe."

Esto es la misma afirmación que el código ya retiró, verbatim, en el mismo
documento que la revisión nombró como co-portador del error. El diario del
coordinador (`progress.md:123-126`) sí registra la intención ("Se corrige
la afirmación; NO se construye un re-paginado forzoso"), pero la corrección
solo aterrizó en el código.

Es relevante porque `PLAN.md` es exactamente el documento titulado "the
load-bearing design decision" — el sitio más probable al que iría alguien
de unidad 4 buscando qué puede dar por sentado, y ahí seguiría leyendo que
el hueco **está** mitigado. La consigna decía "la afirmación debía
retirarse", no "reescribirse en un sitio y dejarla en otro"; por eso marco
esto como no cerrado del todo en vez de como un menor nuevo y aparte.

---

## Menor elevado — `PersonaFisicaEnL0` debe propagar crudo

**Verdict: CLOSED.**

Nuevo `_BUGS_QUE_NO_SE_ANOTAN = (paginas_redactadas.PersonaFisicaEnL0, paginas_redactadas.ContenidoAlterado)`,
comprobado con un `except _BUGS_QUE_NO_SE_ANOTAN: raise` colocado **antes**
del `except _FALLOS_DE_UN_DIA` que envuelve `_resolver_dia` — el orden es
lo único que separa "sube crudo y para" de "anótalo y sigue", y con
`ErrorIngesta` como padre común el orden importa de verdad en Python.

Mutación: quitar `paginas_redactadas.PersonaFisicaEnL0` de la tupla (deja solo
`ContenidoAlterado`), simulando el fallo desconectando
`bdns.filtrar_personas_fisicas` en vez de tocar la guarda misma — rompe la
propiedad protegida, no el mecanismo de detección.
**Observado: rojo.** `1 failed` —
`TestBugsQueNoSeTragan::test_un_filtro_de_personas_fisicas_roto_para_el_barrido`.
El test comprueba además que el barrido se para **en el día roto** (no hay
fila de fallo que lo normalice) y que el día siguiente ni se sondea
(`fuente.sondas == ["2026-01-30"]`) — exactamente lo contrario de "anótalo
y sigue".

---

## Menor elevado — `barrer` no debe tragarse el trabajo sin confirmar del llamante

**Verdict: CLOSED.**

El cierre elegido es más fuerte que lo que pedía la revisión (una nota de
precondición): `barrer` ahora **rechaza** una conexión con
`transaction_status != IDLE` antes de hacer nada
(`ValueError`, `barrido.py:514-520`).

Mutación: quitar esa comprobación (sustituir el bloque por `pass`).
**Observado: rojo.** `2 failed` —
`TestPrecondiciones::test_una_transaccion_en_curso_se_rechaza` (unitario,
con una `ConexionFalsa`) y, más importante,
`TestTrabajoSinConfirmarDelLlamante::test_el_trabajo_sin_confirmar_del_llamante_sobrevive`
(con base de datos real: `CREATE TABLE` + `INSERT` sin confirmar, y
comprueba que la fila **sobrevive** después de que `barrer` se niegue).
Este segundo test es el que de verdad pincha la propiedad — el primero solo
pincha el mensaje de la guarda — y los dos están presentes.

Efecto de arrastre correctamente asumido: `filas_l0` y `observaciones` (los
helpers de lectura de `tests/test_barrido.py`) ahora hacen `conn.rollback()`
después de leer, para no dejarle a `barrer` una transacción de solo
lectura abierta. Revisé los usos de ambos helpers en el fichero de test:
ninguno depende de que la transacción siga abierta después de la lectura
(todos leen y luego, o bien terminan el test, o bien pasan a llamar a
`barrer`), así que el cambio no esconde ningún efecto de arrastre nuevo.

---

## Verificación de que la suite no empeoró

`280 passed, 7 deselected` confirmado en la copia limpia, antes de mutar y
otra vez al final, después de restaurar y verificar identidad byte a byte
de los cinco ficheros tocados por el paquete de correcciones.

## Búsqueda activa de "guarda que se cumple mientras la propiedad se
incumple" en el código y los tests nuevos

Repasé con esa lente concreta, no solo leyendo el diff:

- `_CONTADOR_ESPERADO` es una segunda fuente de verdad **deliberadamente
  separada** de `barrido._CONTADOR` (comentario propio en el fichero de
  test explicándolo) — confirmado que no colapsa con M20/M24 arriba.
- El nuevo `except _BUGS_QUE_NO_SE_ANOTAN: raise` en el bloque de la sonda
  que el propio implementador añadió y luego **quitó** al comprobar que era
  inalcanzable (commit `a5da7a8`, mutación N12 de `tarea-2-report.md`: sin
  esa cláusula, cero tests se ponen rojos). Repliqué la lógica leyendo el
  código actual: en efecto ya no está — el bloque de la sonda
  (`barrido.py:364-372`) captura solo `_FALLOS_DE_UN_DIA` y lleva un
  comentario explicando por qué la cláusula de bugs no hace falta ahí. Es
  el propio equipo cazando su guardia muerta antes de que llegara a esta
  re-revisión; no encontré ninguna guardia muerta nueva.
- La precondición de transacción en curso se comprobó con un test sobre
  base de datos real (arriba), no solo contra un doble de conexión —
  evita el patrón de "el mock dice que la propiedad se cumple, la base de
  datos real no lo sabe".
- Repasé `migraciones/0006_conteos_dia.sql`: sin diff en los dos commits de
  esta ronda (`git diff HEAD~2 -- migraciones/0006_conteos_dia.sql` vacío),
  como afirma el informe — el checksum del runner de migraciones sigue
  intacto.

**Hallazgo nuevo (documental, no de código): I3 solo se cerró a medias.**
Ver la sección de I3 arriba — `PLAN.md` sigue afirmando la mitigación falsa
verbatim en el mismo punto que la revisión original señaló. Recomiendo una
frase de una línea en `PLAN.md`, "The load-bearing design decision", tercer
punto, retirando "the documented mitigation" y apuntando a
`barrido.barrer.__doc__` como fuente de verdad — no requiere tocar código
ni tests.

No encontré ningún otro hallazgo nuevo: ni una regresión en las mutaciones
de la revisión de rama original que seguían aplicables (no las repetí
todas — no era el encargo — pero sí volví a pasar la suite completa sin
mutar dos veces, al principio y al final, con resultado idéntico).
~~~~~
