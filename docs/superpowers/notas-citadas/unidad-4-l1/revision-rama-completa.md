# Cited excerpts — `unidad-4-l1/revision-rama-completa.md`

Source: `.superpowers/sdd/unidad-4-l1/revision-rama-completa.md`, ignored by git, last modified 2026-09-16.
Copied 2026-10-16: **the whole file**. Why these copies
exist, and how far to trust them: [`../README.md`](../README.md).

## The whole file

Cited by: `tests/comandos/test_proyeccion.py:95`, `tests/comandos/test_proyeccion.py:185`, `tests/comandos/test_proyeccion.py:200`, `tests/comandos/test_proyeccion.py:540`, `tests/comandos/test_proyeccion.py:565`, `tests/comandos/test_proyeccion.py:579`, `tests/comandos/test_proyeccion.py:716`, `tests/comandos/test_proyeccion.py:753`, `tests/comandos/test_proyeccion.py:1742`, `tests/comandos/test_proyeccion.py:1820`, `tests/comandos/test_proyeccion.py:1921`, `tests/comandos/test_proyeccion.py:2064`, `tests/comandos/test_proyeccion.py:2114`, `tests/db/test_concesiones_versionadas.py:1350`, `tests/db/test_concesiones_versionadas.py:2266`, `tests/db/test_concesiones_versionadas.py:2332`, `tests/db/test_contratos.py:603`, `migraciones/0010_l1_contratos.sql:224`, `src/boe_agent/db/contratos.py:361`, `PROGRESS.md:2066-2084`.

Source lines 1–408:

~~~~~text
# Revisión de rama completa — unidad 4 (L1 de concesiones)

Rama `construccion/unidad-4` contra `main`. Alcance: **las costuras entre
módulos**, no lo que ya revisaron las seis revisiones de tarea y sus rondas.
No he releído la migración por dentro ni re-auditado hallazgos cerrados.

Tanda de partida, reproducida: `863 passed, 8 deselected, 1 xfailed` (67 s).
Árbol limpio al terminar (las sondas y las mutaciones se revirtieron).

Todo lo que sigue está **ejecutado**, no leído: sondas contra una Postgres real
(testcontainers), construidas sobre los helpers de `tests/test_proyeccion.py`
(fixture de 291 organizaciones, taxonomía real) y sobre `taxonomias.cargar`,
`proyectar_ventana` y `reprocesar_cuarentena` tal cual, sin SQL a mano salvo
donde se indica.

---

## Critical 1 — El paso de lápidas entierra los registros que el PARSER cuarentena

**Ficheros:** `src/boe_agent/proyeccion.py:301-336` (el bucle de parseo del
conductor) y `src/boe_agent/db/concesiones_versionadas.py:982-987` + `1190-1211` (`vistos` y el paso
de lápidas).

**La propiedad que se incumple.** El comentario de `concesiones_versionadas.py:1190-1195` la enuncia
él mismo, y es el requisito 2 del Critical C-1 de la revisión de la tarea 4:

> `vistos` — TODOS los ids del lote, rechazados incluidos, no sólo los
> escribibles. Un `id` que la fuente sigue publicando no está ausente de la
> ventana sólo porque esta capa no pueda almacenar su versión nueva; enterrarlo
> haría desaparecer del total del organismo un importe que la versión anterior
> sí tenía, y encima en silencio.

Esa protección sólo alcanza a los ids que **llegan** a `guardar_concesiones`.
El conductor nunca le nombra los registros que el **parser** apartó: en
`proyeccion.py:320-336` un `RegistroEnCuarentena` se manda a
`poner_en_cuarentena` y el bucle hace `continue` — su `id` no entra en
`concesiones`, así que no entra en `vistos`, así que el paso de lápidas lo da
por **ausente de la ventana** y cierra su versión vigente.

Es exactamente el hueco que ninguna revisión de tarea podía ver: `concesiones_versionadas.py` sólo
puede proteger los ids que le pasan, y `proyeccion.py` da por hecho que el
almacén ya protege a los rechazados. Ninguno de los dos vigila la propiedad
entera, que es *"un registro que la fuente sigue publicando no recibe lápida"*.

**Medido, por la vía más realista que existe.** BDNS reescribe una palabra de
**una** descripción de la taxonomía `instrumentos` — ni la borra ni la retira:
la corrige, que es precisamente la inestabilidad de texto libre que
`_normalizar_instrumento` existe para absorber (el caso `y`/`Y` medido en la
cabecera de `parseo/concesiones.py`). `taxonomias.cargar` devuelve un resumen
perfectamente normal:

```
taxonomias.cargar: {'nuevos': 0, 'modificados': 1, 'sin_cambios': 5, 'tombstones': 0}
```

La siguiente proyección del día ya cargado:

```
primera: ResultadoVentana(leidos=291, nuevas=291, sin_cambios=0, corregidas=0, reparseadas=0, lapidas=0,   cuarentenados=0)
segunda: ResultadoVentana(leidos=291, nuevas=0,   sin_cambios=2, corregidas=0, reparseadas=0, lapidas=289, cuarentenados=289)
vigentes tras la segunda: 2          (eran 291)
reconciliación  leidos == nuevas+sin_cambios+corregidas+reparseadas+cuarentenados:  True
```

289 de los 291 registros vigentes del día reciben lápida. El importe del día
desaparece de `WHERE valid_to IS NULL`. **Y la reconciliación dice que todo
cuadra**, porque `lapidas` queda fuera de la suma a propósito
(`ResultadoVentana`, `proyeccion.py:155-157`).

**El agravante: historial fabricado.** Corregida la taxonomía y reproyectado el
día:

```
tercera: ResultadoVentana(leidos=291, nuevas=289, sin_cambios=2, ..., lapidas=0, cuarentenados=0)
versiones por id (top 3): [(156954020, 2, 1), (156985839, 2, 1), (156931075, 2, 1)]
versiones enterradas en total: 289
```

Cada uno de los 289 registros queda con **dos versiones**: una enterrada
(afirmando que la fuente dejó de publicarlo) y una `nueva` (afirmando que
apareció por primera vez). Ni `corregida` ni `reparseada`: *nueva*. Eso es
literalmente el daño que el docstring de `LoteVacio` (`concesiones_versionadas.py:437-458`) y el
criterio de aceptación `unidad-4-un-lote-vacio-no-entierra-un-dia.feature`
existen para impedir — *"la siguiente pasada las reinsertaría fabricando un
historial de correcciones que nunca ocurrió"* —, conseguido por una puerta que
ninguna de las dos vigila, porque el lote **no está vacío** (trae 2) y **no es
de otro día**.

**Qué dejaría pasar en producción.** No hace falta una taxonomía para
dispararlo: el mecanismo es "cualquier id que el parser cuarentena pierde su
versión vigente". Una corrección de la fuente que deje un `importe` negativo,
un campo obligatorio vacío o un `instrumento` con otra redacción manda ese
registro a cuarentena — y de paso borra de `vigentes` el importe que su versión
anterior sí tenía, en silencio para todo agregado que lea la vista vigente. En
el caso masivo, un día entero de gasto público desaparece y vuelve como
"descubierto hoy".

**El precedente está en la propia casa.** `db/taxonomias.py:127-178`
(`LoteMenguado`, `UMBRAL_MERMA = 0.8`) describe este fallo palabra por palabra —
*"tumbaría las 18 restantes, devolvería un dict de contadores de aspecto normal
y no lanzaría nada"* — y lo guarda para las tablas de dimensión. `concesiones_versionadas.py` no
tiene equivalente, en la tabla donde vive el dinero.

**Dos arreglos posibles, no excluyentes:** (a) que el conductor le pase a
`guardar_concesiones` también los ids cuarentenados por el parser, para que
entren en `vistos` con el mismo argumento que los `Rechazo` del almacén; y/o
(b) una guarda de merma en `guardar_concesiones`, hermana de `LoteMenguado`,
para el caso en que la proyección esté a punto de enterrar una fracción grande
de lo vigente de la ventana.

---

## Critical 2 — Una fila de cuarentena ya resuelta se traga la rotura siguiente, y el reproceso da el día por sano

**Ficheros:** `src/boe_agent/db/concesiones_versionadas.py:1362-1376` (`ON CONFLICT ON CONSTRAINT
cuarentena_grano DO NOTHING`), `migraciones/0007:484-485` (`cuarentena_grano`
no incluye `resuelta_en` ni `invariante`), y los dos sitios donde el conductor
**descarta el valor de retorno** de `poner_en_cuarentena`
(`proyeccion.py:321-336` y `346-360`).

**La propiedad que se incumple.** `poner_en_cuarentena` devuelve `True` si
insertó y `False` si el grano ya existía — devuelve un bool precisamente para
poder decir *"no he dejado constancia"*. Los dos llamantes lo tiran y suman 1 a
`cuarentenados_del_parser` / `len(reparto['rechazos'])` igualmente. Cuando la
fila que ya existe está **marcada `resuelta_en`**, el contador afirma que el
registro está en cuarentena mientras la cuarentena no lo sostiene.

El grano es `(fuente, endpoint, ventana, page_size, pagina, fetched_at,
posicion, parser_version)`. No lleva `invariante` ni `resuelta_en`, así que el
mismo registro, en la misma observación de L0, con el mismo parser, rompiéndose
otra vez —por lo que sea— colisiona con su propia fila resuelta.

**Medido.** Cuarentenar 289 por taxonomía incompleta → completarla →
`reprocesar_cuarentena` los admite y marca las 289 filas resueltas → la
taxonomía retrocede:

```
r2: ResultadoVentana(leidos=291, nuevas=0, sin_cambios=2, ..., lapidas=289, cuarentenados=289)
pendientes tras r2: 0
vigentes tras r2:  2
cuarentenados == len(cuarentena_pendiente):  False
```

Y, ya en ese estado, con la taxonomía arreglada otra vez:

```
reprocesar_cuarentena (todas las ventanas): {'ventanas': 0, 'admitidas': 0,
  'siguen_en_cuarentena': 0, 'sin_id_origen': 0, 'sin_observacion_vigente': 0, 'fallos': 0}
vigentes tras reprocesar: 2
```

**Qué dejaría pasar en producción.** Sumado al Critical 1: 289 registros
enterrados en `concesion` **y** ausentes de `cuarentena_pendiente`. No quedan en
ninguna de las dos tablas de L1. `reprocesar_cuarentena` —la herramienta que
existe para recuperarlos— devuelve un parte impecable (`fallos: 0`,
`ventanas: 0`) sobre 289 registros que sólo existen ya en L0, y no vuelve a
mirar ese día nunca porque no tiene pendientes que lo motiven. El operador no
tiene ninguna señal.

Esto además **falsifica la aserción que `TestReconciliacion`
(`tests/test_proyeccion.py:1053-1067`) presenta como la protección de verdad**,
la que cuadra contra la base y no contra otro contador:
`resultado.cuarentenados == len(concesiones_versionadas.cuarentena_pendiente(conn, ventana=...))`.
Es cierta en los tres escenarios que el fichero prueba y falsa aquí. Un test
que cuadra un contador contra la base, y aun así no vigila la propiedad.

---

## Important 3 — Un `id` repetido (anomalía de la FUENTE) aborta la corrida entera y deja el día improyectable

**Ficheros:** `src/boe_agent/db/concesiones_versionadas.py:1025-1032` (el `raise FilaIncoherente` del
id repetido) y `src/boe_agent/proyeccion.py:138`
(`_BUGS_QUE_NO_SE_ANOTAN = (PersonaFisicaEnL1, concesiones_versionadas.FilaIncoherente)`).

**La contradicción, dentro del mismo fichero.** El docstring de
`FilaIncoherente` (`concesiones_versionadas.py:483-490`) dice que *"describe un bug nuestro... en L1
no hay anomalías de la fuente que puedan violar una restricción"*. El comentario
del id repetido (`concesiones_versionadas.py:1016-1024`) dice lo contrario del caso que lanza: *"lo
que pasó es que la ventana trajo el mismo registro dos veces"*, *"nada en L0 lo
impediría si lo hubiera"*, y que el orden de la fuente desplazándose bajo el
crecimiento medido (+13,9 % en 24 h) es el mecanismo plausible.

El conductor cree el docstring y no el comentario: mete `FilaIncoherente` entre
los bugs que no se anotan, así que una anomalía de la fuente **sube en crudo y
se lleva la corrida entera**.

**Medido** (`proyectar(D, D+3)` con un id duplicado en el día D):

```
excepción: FilaIncoherente
vigentes: 0
cuarentena: 0
```

Los tres días siguientes no se intentan siquiera. No se escribe nada, y el
registro ofensor **no llega a cuarentena**: no hay ningún camino por el que ese
día vuelva a proyectarse mientras la fuente siga publicando el duplicado.

**Qué dejaría pasar en producción.** Es la misma forma de daño que C-1 de la
tarea 4 —un hecho sobre una fila convertido en un veredicto sobre la ventana, y
el día improyectable para siempre— con el radio ampliado al rango entero.
Compárese con `VentanaAjena`, la otra guarda de lote que sí describe una
anomalía de la fuente: ésa **sí** se anota como fallo de esa ventana y el
barrido sigue. La clasificación de las dos no puede ser la misma.

---

## Important 4 — "El camino sin cambios no emite SQL" no se sostiene atravesando el conductor

**Ficheros:** `src/boe_agent/proyeccion.py:320-336`;
`tests/test_l1.py:442-543` (`TestCeroSQLEnElCaminoSinCambios`, que sólo espía el
almacén).

Medido con un espía de `psycopg.Cursor.execute`/`executemany` alrededor de
`proyectar_ventana` entero:

- Ventana estable **sin** cuarentena: `sin_cambios=291`, **0 escrituras**. La
  propiedad se sostiene y la doy por limpia en este caso.
- Ventana estable **con** 289 cuarentenas: `sin_cambios=2, cuarentenados=289`,
  **289 sentencias `INSERT ... ON CONFLICT DO NOTHING`** emitidas en cada
  pasada. `cuarentena_id_seq.last_value` pasa de 289 a **578** tras la segunda
  proyección: la identidad consume valores aunque no se inserte ninguna fila.

No corrompe nada, pero la afirmación del docstring de `guardar_concesiones`
(*"cero SQL en el camino sin cambios"*) sólo es cierta del almacén, y sólo
mientras la ventana no tenga cuarentena. Un día estable con cuarentena crónica
emite N escrituras por replay y quema N valores de secuencia cada vez. El
espía de `test_l1.py` no puede verlo porque no pasa por el conductor.

---

## Important 5 — `reparseada` nunca se produce de punta a punta: la decisión portante se verifica en una capa, no en tres

**Ficheros:** `src/boe_agent/db/concesiones_versionadas.py:1108-1123`;
`tests/test_proyeccion.py:303, 334, 376, 441, 1140`;
`tests/test_bdd_unidad_4.py:294, 451`.

Mutación ejecutada — quitar `fila_hash` de la comparación de `sin_cambios`, que
el propio comentario de `concesiones_versionadas.py:1108-1111` señala como *"la mutación que esta
unidad exige ver en rojo"*:

```
FAILED tests/test_l1.py::TestLosCincoEstados::test_el_mismo_crudo_con_otro_fila_hash_es_reparseada
FAILED tests/test_l1.py::TestReparseadaNoSeConfundeConCorregida::test_mismo_crudo_y_otro_fila_hash_da_reparseada_y_no_corregida
FAILED tests/test_l1.py::TestReparseadaNoSeConfundeConCorregida::test_los_dos_caminos_dejan_dos_versiones_del_mismo_id
3 failed, 860 passed
```

Se pone roja, y por el motivo correcto. Pero **las tres son de `test_l1.py`** y
las tres parten de `Concesion` construidas a mano (`_replace` sobre un
`fila_hash`). En el conductor y en los escenarios Gherkin, *todas* las
aserciones sobre `reparseadas` son `== 0`: no hay un solo test que lleve un
cambio del parser desde un registro real de L0, por `parsear`, hasta
`guardar_concesiones` y compruebe que sale `reparseada` y no `sin_cambios`.

La propiedad 4 del encargo —*"comprueba que sobrevive intacta al atravesar las
tres capas"*— está verificada en una. Es la mitad del defecto característico:
la mutación pone el test en rojo, pero el test vigila el almacén, no el camino.

**Nota adicional, menor pero relacionada:** `fila_hash` incluye
`Concesion.instrumento`, que es el `id` de la taxonomía. Un cambio de la
taxonomía que conserve la redacción pero mueva el id se registraría como
`reparseada` con `parser_version` **sin mover**, y el historial no podría
distinguir "arreglamos el parser" de "se movió una dimensión".

---

## Minor 6 — `sin_observacion_vigente` es un estado terminal sin salida

`src/boe_agent/proyeccion.py:589-591`. Una fila pendiente cuya observación de L0
ya no es la vigente cuenta en `sin_observacion_vigente` y **no se puede cerrar
nunca**: ninguna pasada futura la va a resolver, porque la coordenada que
guardó no volverá a existir. `cuarentena_pendiente` crece de forma monótona con
filas muertas y cada `reprocesar_cuarentena` posterior reproyecta esas ventanas
para siempre. La decisión conservadora es correcta; la falta de un camino de
cierre (por ejemplo, marcarla resuelta con un motivo distinto) no lo es.

## Minor 7 — `proyectar_ventana` escribe cuarentena pero nunca la resuelve

Sólo `reprocesar_cuarentena` llama a `marcar_resuelta`. Medido: tras el ciclo
del Critical 1 (romper, arreglar la taxonomía, reproyectar con
`proyectar_ventana`), el día queda con 291 vigentes y **289 filas de cuarentena
todavía `resuelta_en IS NULL`** sobre registros que ya están perfectamente en
`concesion`. El libro miente en la dirección segura, pero miente.

## Minor 8 — El inventario de "qué columnas espeja el módulo" vive en tres copias escritas a mano

`concesiones_versionadas._COLUMNAS_CON_CHECK_DE_MASCARA` (`concesiones_versionadas.py:352`),
`concesiones_versionadas.RESTRICCIONES_ESPEJADAS_EN_PYTHON` (`concesiones_versionadas.py:340-347`) y
`tests/test_mascara.py:95-100` (`_CONSTRAINTS_DE_MASCARA`) son tres listas del
mismo hecho, y ninguna sale del catálogo ni del texto de la migración; el test
fuerte (`test_l1.py:1653`) parametriza `["beneficiario_raw",
"nif_beneficiario"]` a mano en vez de leer la constante del módulo. La unidad
consolidó **el carácter y sus dos predicados** en `boe_agent.mascara` —y eso
está bien hecho, con test de identidad de objeto— pero dejó duplicado el
**inventario**. Un futuro `0008` que ponga una quinta `CHECK ... NOT LIKE '%*%'`
saldría del test de completitud de restricciones sólo como "sin clasificar",
nunca como "sin espejar".

Dicho con precisión, porque se midió: mutar
`_COLUMNAS_CON_CHECK_DE_MASCARA` a `("beneficiario_raw",)` **sí** pone la tanda
en rojo, y por el motivo correcto
(`test_un_nif_enmascarado_al_principio_tambien`). Las dos columnas de hoy están
cubiertas; lo que no está atado es que sean las dos que hay.

## Minor 9 — El reproceso marca resueltas varias filas y confirma al final

`src/boe_agent/proyeccion.py:589-601`. `_proyectar_ventana_con_detalle` ya hizo
`commit`; las llamadas a `marcar_resuelta` se confirman con el `conn.commit()`
del final del bucle. Un `ValueError` de `marcar_resuelta` (una fila borrada por
otro proceso) perdería las marcas ya hechas en esa ventana dejando la
proyección confirmada: el día queda escrito y sus cuarentenas sin cerrar.

## Minor 10 — `source_url` no entra en ninguno de los dos hashes

`concesiones_versionadas.COLUMNAS_INSERTABLES` escribe `source_url`, pero ni `content_hash` (crudo)
ni `fila_hash` (valores normalizados) lo cubren. Si L0 se re-pagina, el mismo
registro llega con otro `source_url` y el camino `sin_cambios` conserva el
viejo, que apunta a una URL cuya página ya no contiene ese registro. Inocuo
para el dato, desfasado para el linaje.

---

## Ejes que están limpios

Lo digo sin adornos porque un "está limpio" honesto vale más que un hallazgo
inventado.

**Propiedad 1 — ninguna persona física se persiste en ninguna capa: limpia.**
Recorrí las cuatro defensas (`fuentes/bdns.py::es_persona_fisica`,
`parseo/concesiones.py::parsear`, `db/concesiones_versionadas.py::_revisar_escribible`, las cuatro
CHECK) y **no encontré hueco entre ninguna pareja**:

- El carácter y los dos predicados son literalmente la misma función en los
  tres módulos (`tests/test_mascara.py::TestLasTresImportacionesComparten`
  compara identidad de objeto, no comportamiento — que es la comprobación
  correcta para este defecto).
- En `parsear`, la comprobación de máscara inicial va antes que **todas** las
  demás clasificaciones y después sólo de las tres que no pueden ver un nombre
  (ausente / no-`str` / en blanco). En `_revisar_escribible` va primero y en
  pasada propia (`concesiones_versionadas.py:635-647`).
- `nif_beneficiario` sólo puede salir de `_DNI`/`_NIE`/`_CIF`, así que no puede
  llevar una máscara que `beneficiario` no llevara ya; su rama del espejo es
  redundante y aun así está, y mutarla se ve en rojo.
- Ninguna columna de `cuarentena` copia el nombre: `detalle` lo construye
  nuestro código, y el único que incrusta texto de la fuente
  (`instrumento_desconocido`) pasa por `_saneado_para_detalle` en el parser y
  por `_sanear_para_cuarentena` en el almacén, que recorre la **estructura** y
  no la serialización.
- Las cuarentenas escritas antes de descubrir una persona física se deshacen
  con la ventana (`rollback` en `_proyectar_ventana_con_detalle`), y hay test.
- `RESTRICCIONES_ESPEJADAS_EN_PYTHON` y el espejo se comparan valor a valor
  contra una Postgres real en las **cuatro** columnas.

La única reserva es la del Minor 8, y es sobre el futuro, no sobre hoy.

**Propiedad 2 — append-only: limpia en lo mecánico.** No hay un solo `DELETE`
en ninguno de los módulos de la unidad. El cierre sólo apunta a `version_id` que
salieron de un `SELECT ... WHERE valid_to IS NULL`. El cierre y la inserción de
una `corregida`/`reparseada` comparten savepoint, así que una inserción fallida
no puede dejar una versión cerrada sin sucesora (y hay test del caso). No
encontré ningún camino que escriba dos veces la misma verdad ni que pierda una
versión anterior. **La reserva es semántica y es el Critical 1**: los 289
`valid_to` que pone son mecánicamente append-only y fácticamente falsos.

**Propiedad 5 — un lote vacío no entierra un día, y un registro de otro día no
entierra los del día correcto: limpia.** `LoteVacio` salta sobre ventana
poblada y no sobre ventana vacía (incluida la ya enterrada del todo);
`VentanaAjena` salta antes de cualquier escritura y basta un registro ajeno
entre muchos propios. Las dos, comprobadas también atravesando el conductor
(`test_proyeccion.py::TestVentanaAjena`). No encontré forma de enterrar un día
por ninguna de esas dos puertas. Lo que encontré es una **tercera** puerta al
mismo daño que ninguna de las dos vigila (Critical 1).

**Propiedad 6 — reconciliación:** la aritmética se sostiene en todos los
escenarios que ejercité; el término `len(reparto['rechazos'])` incluye
correctamente los del fondo de red porque `contadores['rechazos']` es el mismo
objeto lista que el fondo de red muta (`concesiones_versionadas.py:1047` y `1176`). Lo que **no** se
sostiene es la afirmación fuerte —"todo registro leído acaba en exactamente uno
de los destinos contados"—: en el escenario del Critical 2 hay 289 registros
contados como `cuarentenados` que no están en ningún destino. La aritmética es
cierta y la propiedad es falsa, a la vez y en la misma ejecución.

---

## Veredicto

**No fusionar todavía.**

Critical 1 y Critical 2 componen, en la tabla donde vive el dinero, el fallo que
esta unidad declara como su razón de existir: un día de gasto público
desaparece de `vigentes`, vuelve con un historial de correcciones fabricado, y
—si la cuarentena de esos mismos registros ya se había resuelto una vez— se
pierde sin dejar rastro en ninguna de las dos tablas de L1, con los contadores,
la reconciliación y `reprocesar_cuarentena` los tres en verde. Los dos se
disparan con un cambio de una palabra en una descripción de taxonomía, por el
camino soportado (`taxonomias.cargar`), sin tocar nada a mano.

Important 3 hace que una anomalía plausible de la fuente aborte un rango entero
y deje un día sin camino de vuelta. Important 5 dice que la decisión portante de
la unidad está verificada en una capa de las tres.

Los tres Critical/Important de más peso son arreglos acotados en
`proyeccion.py` y `concesiones_versionadas.py` —ningún cambio de esquema, que es lo que no se puede
tocar—: pasar los ids cuarentenados por el parser a `vistos` (o añadir una
guarda de merma), atender el `bool` que `poner_en_cuarentena` ya devuelve, y
sacar el `id` repetido de `_BUGS_QUE_NO_SE_ANOTAN`. Con eso, más un test de
`reparseada` a través del conductor, la rama es fusionable.
~~~~~
