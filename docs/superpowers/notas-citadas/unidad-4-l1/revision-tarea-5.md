# Cited excerpts — `unidad-4-l1/revision-tarea-5.md`

Source: `.superpowers/sdd/unidad-4-l1/revision-tarea-5.md`, ignored by git, last modified 2026-09-16.
Copied 2026-10-16: **the whole file**. Why these copies
exist, and how far to trust them: [`../README.md`](../README.md).

## The whole file

Cited by: `tests/comandos/test_proyeccion.py:478`, `tests/comandos/test_proyeccion.py:859`, `tests/comandos/test_proyeccion.py:941`, `tests/comandos/test_proyeccion.py:1019`, `tests/comandos/test_proyeccion.py:1086`, `tests/comandos/test_proyeccion.py:1092`, `tests/comandos/test_proyeccion.py:1117`, `tests/comandos/test_proyeccion.py:1145`, `tests/comandos/test_proyeccion.py:1523`, `tests/comandos/test_proyeccion.py:1551`, `tests/comandos/test_proyeccion.py:1624`, `PROGRESS.md:1746`, `PROGRESS.md:1866-1873`, `PROGRESS.md:2060`.

Source lines 1–1093:

~~~~~text
# Revisión — unidad 4, tarea 5 (el conductor `proyeccion.py`)

Revisado: `1771525..2fc26e4` en `.worktrees/u4-conductor` (rama `u4/conductor`).
Todo lo que sigue está **medido en este worktree**, no leído del informe. El
worktree quedó limpio (`git status` vacío) tras cada experimento.

---

## Veredictos

**(a) Especificación: NO CUMPLE.** Un incumplimiento literal del brief, con
reproducción: el brief dice que una fila de cuarentena se marca resuelta
*"si ahora sale `Concesion`"*, y el código marca resuelta *"si su `id_origen`
aparece entre las vigentes"*. No son la misma cosa, y la diferencia es
alcanzable y silenciosa (C-1). Todo lo demás de la superficie está y funciona.

**(b) Calidad: NO CUMPLE.** El defecto característico está presente **dos
veces**, y una de las dos se sienta encima del criterio de aceptación de la
unidad (C-2). Además, **once mutaciones** sobre comportamiento declarado
sobreviven a la tanda entera.

---

## Lo que sí está limpio (ejes verificados, sin hallazgos)

Lo digo primero porque es mucho y es real.

1. **Las cinco mutaciones del informe se reproducen exactamente, y en rojo por
   el motivo correcto.** No una se aproxima: las cinco.

   | Mutación | Resultado medido |
   |---|---|
   | quitar `except _BUGS_QUE_NO_SE_ANOTAN` de `proyectar` | 2 rojos, `DID NOT RAISE PersonaFisicaEnL1` / `FilaIncoherente` |
   | lo mismo en `reprocesar_cuarentena` | 1 rojo, `DID NOT RAISE PersonaFisicaEnL1` |
   | quitar `conn.rollback()` | 1 rojo, y el mensaje dice **218** `FilaCuarentena` sin confirmar — la cifra exacta del informe |
   | quitar `len(reparto["rechazos"])` de la fórmula | 1 rojo (`cuarentenados 0 >= 1`) |
   | lote parcial en `reprocesar_cuarentena` | 2 rojos, `289 == 291` |

2. **La mutación destacada por el implementador, y por qué llega el rojo.**
   Reescribí `reprocesar_cuarentena` en su forma ingenua (releer L0 por
   coordenadas, reparsear sólo las pendientes, `guardar_concesiones` con el
   lote parcial) y sondeé la base bajo la mutación:

   ```
   VIGENTES ANTES (las GARANTÍA): [156987123, 156987125]
   TOTAL VIGENTES DESPUES: 289
   DESAPARECIDOS: [156987123, 156987125]
     FILA: (156987123, 2, True)     # (id, version_id, valid_to IS NOT NULL)
     FILA: (156987125, 1, True)
   ```

   `con_lapida = True` en las dos. Es **lápida falsa**, no una inserción que
   faltara: los dos registros que ya estaban vigentes y no venían en el lote
   parcial de 289 los enterró el paso de lápidas de `guardar_concesiones`.
   Confirmado: el rojo llega por esa corrupción y por nada más.

3. **Las dos excepciones que suben en crudo.** Ninguna acaba contada como
   ventana procesada: en `proyectar`, `resumen["ventanas"] += 1` está
   *después* del `try`, y el `except _BUGS_QUE_NO_SE_ANOTAN: raise` va antes
   del `except ErrorIngesta`. Los tests lo pinchan de verdad (mutaciones 1 y 2
   de la tabla). `proyectar` sí anota lo demás: `test_ventana_fallida_se_anota_y_las_demas_siguen`
   lo demuestra con `LoteVacio`. **Eje limpio en `proyectar`** (ver I-3 para
   `reprocesar_cuarentena`, que es el otro orquestador y ahí no está probado).

4. **La transacción por ventana.** Provocado el fallo tardío (taxonomía
   incompleta en páginas 0-1 + persona física plantada en la página 2) y
   quitado el `conn.rollback()`: la misma conexión sigue viendo 218 filas de
   cuarentena sin confirmar. Con el `rollback()`, `concesiones_versionadas.cuarentena_pendiente(conn)`
   devuelve `[]` y `concesiones_versionadas.vigentes(...)` devuelve `[]`. **Eje limpio.**

5. **La tanda: ningún test ha desaparecido.** Medido colectando en los dos
   estados (no contando a ojo):

   ```
   base (1771525, con tests/test_proyeccion.py apartado): 791 recogidos
   HEAD:                                                   815 recogidos
   comm -23 base HEAD (tests desaparecidos):               (vacío)
   git diff --stat 1771525..HEAD:  2 ficheros, 1223 inserciones, 0 borrados
   ```

   791 = 790 passed + 1 xfailed; 815 = 814 passed + 1 xfailed. +24 tests, cero
   bajas, y sólo los dos ficheros que el brief permite tocar. **Eje limpio.**

6. **"Se reprocesa desde L0 sin llamadas de red", medido de verdad y no leído.**
   Además de la comprobación estructural del módulo, monté un plugin de pytest
   que hace estallar cualquier salida HTTP — `httpx.HTTPTransport.handle_request`,
   `httpx.Client.send`, `httpx.Client.request`, `boe_agent.red.http.Cliente.__init__`
   — y bloquea todo `socket.create_connection` que no vaya a localhost (la
   Postgres del contenedor). Sanidad del bloqueador comprobada primero (un
   `httpx.Client().get(...)` explota). Con eso puesto:

   ```
   PYTHONPATH=tests uv run pytest tests/test_proyeccion.py -p zz_plugin_sinred
   24 passed in 6.49s
   ```

   Las 24, incluidas `TestCuarentenaYReproceso` y `TestCLI::test_modo_reprocesar_cuarentena`.
   **La propiedad se sostiene hoy, no sólo en la lectura del código.**

7. **La reconciliación cuadra y cuadra por un motivo real.** El escenario del
   NUL en `convocatoria` es un buen hallazgo del implementador: es el único
   camino reproducible a un `Rechazo` del **almacén** (el parser no mira NUL),
   y sin él los otros dos escenarios de `TestReconciliacion` tenían
   `len(rechazos) == 0` y la fórmula rota pasaba. Eso está bien hecho. Lo que
   la fórmula **no** vigila es otra cosa, y va en I-1.

---

## Hallazgos

### C-1 (Critical) — `reprocesar_cuarentena` marca resueltas cuarentenas que no se han resuelto

`src/boe_agent/proyeccion.py:438-444`

```python
vigentes_ids = {fila["id"] for fila in concesiones_versionadas.vigentes(conn, ventana=v)}
for fila in pendientes_de_v:
    if fila.id_origen is not None and fila.id_origen in vigentes_ids:
        concesiones_versionadas.marcar_resuelta(conn, id_cuarentena=fila.id)
```

**Qué se incumple.** El brief, textualmente: *"vuelve a parsear con el parser
actual, y **si ahora sale `Concesion`**, la guarda y marca la fila resuelta"*.
El código no comprueba eso. Comprueba un proxy — "este `id` tiene una versión
vigente en la ventana" — y el proxy diverge en un caso que **el propio
`guardar_concesiones` documenta como diseño deliberado**:

> *"Un `id` rechazado **queda fuera del paso de lápidas**. Si ya tenía una
> versión vigente, esa versión sigue viva con sus valores anteriores"*
> (`db/concesiones_versionadas.py:854-858`, requisito 2 de C-1 de la revisión de la tarea 4)

O sea: un registro que el **almacén** rechaza y que ya tenía versión vigente
conserva esa versión vigente. Su `id` está en `vigentes_ids`. Y
`reprocesar_cuarentena` lo lee como "resuelto".

**Reproducido.** Test escrito y ejecutado en este worktree (luego borrado):

1. Fixture completo + taxonomía completa → proyectar → 291 vigentes.
2. Observación nueva de la página 0: al registro `156987168` se le mete un NUL
   en `convocatoria` **y** se le corrige el `importe` (+7). El parser lo deja
   pasar; `_revisar_escribible` lo aparta como `Rechazo`; se cuarentena; su
   versión vigente **anterior** sobrevive.
3. `reprocesar_cuarentena(conn)`:

```
RESUMEN REPROCESO: {'ventanas': 1, 'admitidas': 1, 'siguen_en_cuarentena': 0, 'fallos': 0}
PENDIENTES DESPUES: []
vigente_despues["importe"] == importe_viejo    # la corrección NO se escribió
```

**Qué deja pasar.** Tres cosas a la vez, y las tres en silencio:

- La cuarentena se cierra (`resuelta_en = now()`) sin que nada se haya
  resuelto. `cuarentena_pendiente` queda vacía: se borra **el único registro
  de que ese día está incompleto**, que es exactamente lo que esa tabla
  existe para poder declarar ("de los N registros del día, M no se pudieron
  almacenar").
- La corrección de la fuente se pierde. L1 sigue sosteniendo el importe viejo
  y ya nada volverá a mirar ese registro: la fila está resuelta, así que
  `reprocesar_cuarentena` no vuelve a tocar la ventana.
- El resumen dice `admitidas: 1`. Es falso.

Esto es el defecto característico en su forma más pura: **un criterio
("`id_origen` vigente ⟹ resuelto") que se satisface mientras la propiedad que
protege ("el registro se pudo por fin almacenar") se incumple.** Y el ledger
de cuarentena, que es lo que hace auditable la ingesta, queda mintiendo.

**Arreglo.** No inferir. `reprocesar_cuarentena` ya reproyecta la ventana
entera; lo que le falta es que `proyectar_ventana` le devuelva **qué ids
entraron de verdad** (o, más barato, reparsear la fila pendiente por sus
coordenadas y comprobar `isinstance(resultado, Concesion)` **y** que
`rechazo.id` no está entre los `reparto["rechazos"]` de esa reproyección). Una
fila se cierra porque se escribió, no porque su `id` esté vivo por otro motivo.

### C-2 (Critical) — el test estructural de "sin red" es ciego a la forma de import que esta base de código usa

`tests/test_proyeccion.py:430-455`

```python
prohibidos = ("httpx", "boe_agent.red.http")
colados = [n for n in importados if any(n == p or n.startswith(p + ".") for p in prohibidos)]
```

`importados` se llena con `alias.name` de los `ast.Import` y con `nodo.module`
de los `ast.ImportFrom`. Para `from boe_agent.red import http`, `nodo.module` vale
`"boe_agent"` — el nombre del paquete, no el del módulo importado — y los
`names` ni se miran.

**Medido por mutación sobre el módulo real** (no simulado):

| Mutación en `proyeccion.py` | Tanda |
|---|---|
| `import httpx` | **rojo** (control positivo: el test funciona para esta forma) |
| `from boe_agent.red import http` | **24 passed** |
| `from .http import Cliente` | no lo detecta (`nodo.module == "http"`, nivel 1) |

**Qué se incumple.** La Global Constraint 3 del proyecto — *"Es una propiedad
estructural, no una promesa"* — y el encargo explícito del brief: *"Escribe un
test que lo afirme leyendo las importaciones del módulo (`ast.parse` sobre su
fuente), para que un futuro `import httpx` rompa la tanda en vez de pasar
desapercibido."*

**Qué deja pasar.** Un `from boe_agent.red import http` en la cabecera de
`proyeccion.py`. Con eso, `http.Cliente(...)` está al alcance de cualquiera de
las cuatro funciones, y la tanda entera —incluido el test que la unidad
presenta como *la demostración del criterio de aceptación*— sigue verde.

Y no es una forma rebuscada: **es la que este repositorio usa en producción**.
`src/boe_agent/parseo/concesiones.py:102` hace exactamente
`from boe_agent import canonico`, y el propio `proyeccion.py:105` hace
`from boe_agent.db import paginas_redactadas, concesiones_versionadas`. Es el idioma de la casa para importar un
módulo hermano. El test cubre la única forma que aquí nadie escribiría.

Segundo instancia del defecto característico, y la peor colocada de las dos:
la guarda que existe para que el criterio de aceptación sea estructural está
satisfecha mientras el criterio puede incumplirse.

**Arreglo.** Recorrer también `nodo.names` de los `ImportFrom` y componer
`f"{nodo.module}.{alias.name}"`, y tratar `nodo.level > 0` resolviendo contra
el paquete del fichero (o, más simple y más fuerte: prohibir por nombre de
**módulo final** — cualquier import cuyo último segmento sea `http` o `httpx`,
venga como venga).

### I-1 (Important) — la reconciliación cuadra contadores contra contadores, nunca contra filas

`src/boe_agent/proyeccion.py:295`, `tests/test_proyeccion.py:472-530`

```python
cuarentenados = cuarentenados_del_parser + len(reparto["rechazos"])
```

`reparto["rechazos"]` lo devuelve `guardar_concesiones` **haya escrito o no
el callback**. Así que la fórmula
`leidos == nuevas + sin_cambios + corregidas + reparseadas + cuarentenados`
no puede distinguir "registrado" de "contado".

**Medido.** Sustituido `cuarentenar=_cuarentenar_rechazo` por
`cuarentenar=lambda r: None` — el acto visible y deliberado que
"Añadidos del coordinador" nombra como lo único que la firma obligatoria no
impide:

```
FAILED tests/test_proyeccion.py:530
>       assert any(f.id_origen == id_contaminado for f in pendientes)
E       assert False
1 failed, 23 passed
```

Las **tres** aserciones de la fórmula (líneas 486-492, 501-507, 522-528)
quedaron **verdes**. Lo único que se puso rojo fue la línea 530, una aserción
auxiliar que sí mira la base, presente en **uno** de los tres tests.

Lo mismo por el lado del parser: quitando la llamada a `concesiones_versionadas.poner_en_cuarentena`
del bucle de parseo y dejando el contador, la reconciliación tampoco lo nota
(lo caza `TestCuarentenaYReproceso`, con su `len(pendientes) == 289`).

**Qué se incumple.** No la fórmula, que es correcta, sino lo que la clase
afirma de sí misma:

> *"sin este test, la propiedad depende de que nadie escriba un callback
> vacío"* (`tests/test_proyeccion.py:476-477`)

Sin este test la propiedad depende exactamente igual: quien la sostiene es la
línea 530 y el `len(pendientes) == 289` de otra clase, no la reconciliación.
La propiedad **está** protegida hoy, así que no es Critical; lo que está mal
es que el docstring atribuye la protección a la parte que no la da, y eso es
lo que hace que mañana se pueda simplificar la línea 530 sin que nadie vea el
coste.

**Arreglo (barato).** Que la reconciliación cuadre contra la base, no contra
el reparto: añadir a las tres
`assert resultado.cuarentenados == len(concesiones_versionadas.cuarentena_pendiente(conn, ventana=VENTANA))`
(o el conteo de filas de esa ventana, resueltas incluidas, si el test corre
sobre una base ya con historial). Entonces la clase sí hace lo que dice.

### I-2 (Important) — una cuarentena con `id_origen IS NULL` deja el reproceso en bucle permanente

`src/boe_agent/proyeccion.py:440`

**Medido.** Con una fila de cuarentena a la que se le pone `id_origen = NULL`
(que es lo que hace `concesiones_versionadas.poner_en_cuarentena` con un `id` que no cabe en
`bigint`) y la taxonomía ya arreglada:

```
PRIMERO: {'ventanas': 1, 'admitidas': 288, 'siguen_en_cuarentena': 1, 'fallos': 0}
SEGUNDO: {'ventanas': 1, 'admitidas': 0,   'siguen_en_cuarentena': 1, 'fallos': 0}
TERCERO: {'ventanas': 1, 'admitidas': 0,   'siguen_en_cuarentena': 1, 'fallos': 0}
```

`ventanas: 1` en la segunda y en la tercera pasada: **la ventana entera se
reproyecta en cada corrida, para siempre**, por una sola fila que nunca se
podrá cerrar. El registro subyacente no se pierde (sigue en L0 y se reproyecta
bien), pero el libro de pendientes nunca se vacía y el trabajo nunca se acaba.

**Qué deja pasar.** Que "reprocesa la cuarentena pendiente" se convierta en un
`no-op` caro y eterno, y que `siguen_en_cuarentena: 1` no diga nunca *por qué*
sigue: la salida es idéntica a la de una fila que de verdad no parsea. El
operador no tiene cómo distinguir "hay trabajo real pendiente" de "hay una
fila imposible de cerrar".

Ver también el juicio sobre la preocupación 3, más abajo.

### I-3 (Important) — el camino `fallos` de `reprocesar_cuarentena` no lo ejercita ningún test

`src/boe_agent/proyeccion.py:434-436`

**Medido.** Sustituido `except ErrorIngesta: resumen["fallos"] += 1; continue`
por `raise AssertionError(...)`: **24 passed**. Ningún test llega ahí.

Es comportamiento documentado y no trivial — *"sus pendientes se dejan tal
cual — ninguno se marca resuelto, porque no se sabe si lo están"*
(`proyeccion.py:420-421`) — y es la mitad del criterio del brief ("todo lo
demás **sí** se anota") en el segundo orquestador. En `proyectar` sí está
probado; aquí no. Un escenario alcanzable: una ventana con pendientes cuya
reproyección lance `CoberturaIrreconciliable` o `VentanaAjena`.

### I-4 (Important) — `lapidas` nunca se observa distinto de cero a través del conductor

`src/boe_agent/proyeccion.py:327`

**Medido.** `lapidas=reparto["lapidas"]` → `lapidas=0`: **24 passed**.

Los siete tests que comparan un `ResultadoVentana` completo afirman
`lapidas=0`, y ninguno construye el escenario en que un registro desaparece de
L0 y L1 le pone lápida. La lápida es la forma que toma la Global Constraint 4
("una desaparición es una lápida, nunca un `DELETE`") y `_informar` la imprime
en cada línea de salida operativa; hoy nada demuestra que el conductor la
propague. Barato de arreglar: una tercera observación de la página 0 con un
registro menos.

### m-1 … m-7 (Minor) — comportamiento declarado que sobrevive a su mutación

Todas medidas, todas **24 passed** con la mutación puesta:

| # | Mutación | Qué queda sin vigilar |
|---|---|---|
| m-1 | `cuarentena_pendiente(conn, ventana=ventana)` → `cuarentena_pendiente(conn)` | el parámetro `ventana=` de `reprocesar_cuarentena` (está en la firma del brief). El propio `concesiones_versionadas.cuarentena_pendiente` fija el listón: *"un parámetro sin llamante no se puede comprobar que funcione"* |
| m-2 | quitar `resumen["cuarentenados"] += resultado.cuarentenados` | la acumulación de cuarentenados en el resumen de `proyectar` |
| m-3 | quitar la llamada a `al_completar(resultado)` | que `_informar` llegue a imprimirse; el único test de salida del CLI mira el mensaje de `SystemExit`, no la línea por ventana |
| m-4 | `_id_origen_seguro` → `return registro.get("id")` | la guarda `isinstance(int) and not isinstance(bool)`, cuyo docstring dice que existe porque un `RegistroEnCuarentena` puede nacer justo de que `id` no sea `int` |
| m-5 | quitar `WHERE valid_to IS NULL` de `_leer_instrumentos_vigentes` | que la taxonomía se lea sólo vigente; una descripción retirada con otro id ganaría en `indice_de_instrumentos` (el último gana) |
| m-6 | quitar el `conn.commit()` de `reprocesar_cuarentena` | la durabilidad de `marcar_resuelta`. Nota metodológica: el test de M4 funciona porque un `rollback` **sí** es observable desde la misma conexión; un `commit` ausente **no** lo es, así que ningún test de una sola conexión puede pinchar esto |
| m-7 | `proyectar_ventana(..., sesion=None)` | `test_ninguna_funcion_publica_declara_un_parametro_cliente` sólo empareja el nombre literal `cliente` y la anotación literal `Cliente` |

### m-8 (Minor) — no hay equivalente del `xfail(strict=True)` de `TestPurezaEstructural`

`tests/test_parseo_concesiones.py:2057-2135` mide la fuga real en un
**subproceso limpio** y la marca `xfail(strict=True)` para que el día que se
cierre, la tanda lo diga (XPASS). Es el `1 xfailed` de la tanda.

Medido aquí, en intérprete limpio:

```
$ uv run python -c "import sys; import boe_agent.comandos.proyeccion; print('httpx' in sys.modules, 'boe_agent.red.http' in sys.modules)"
True True
```

El docstring del módulo lo declara con honestidad y el brief no lo pedía, así
que es Minor. Pero `proyeccion.py` es el módulo al que la unidad le cuelga el
criterio de aceptación, y es el único de los tres con la fuga que no tiene la
medición que avisará cuando desaparezca.

### m-9 (Minor) — `reprocesar_cuarentena` usa dos transacciones por ventana

`proyectar_ventana` hace su `commit`; después vienen los `marcar_resuelta` y
un segundo `commit` (`proyeccion.py:445`). Una caída entre los dos deja la
reproyección escrita y las pendientes sin cerrar. Es idempotente, así que el
daño es nulo — pero no es "todo en una transacción por ventana", y el
docstring no lo dice.

### m-10 (Minor) — "validar antes de conectar" sólo se sostiene por accidente del entorno

`tests/test_proyeccion.py:673-676`. Mutado `_main` para conectar **antes** de
validar: se pone rojo, pero con
`psycopg.OperationalError: ... port 5432 ... Connection refused`, no con la
propiedad. En una máquina con Postgres en el 5432 (el DSN por defecto que
`AGENTS.md` documenta) el test seguiría verde. Es la misma convención que
`test_barrido.py:962`, así que es heredado y no introducido aquí.

---

## Las tres preocupaciones del implementador

**1. `reprocesar_cuarentena` re-parsea la ventana entera. ¿Importa ya?**

Como coste puro: **deuda honesta**. La decisión de reproyectar la ventana
entera es correcta y está demostrada (la alternativa corrompe, ver el punto 2
de "lo que sí está limpio"); optimizarla exige que `guardar_concesiones`
aprenda un modo "lote parcial que no entierra", que es trabajo de otra tarea.
Declararlo sin medir, con el peor día conocido a la vista (134.226 registros,
215 páginas), está bien.

Pero **deja de ser deuda acotada en cuanto existe una sola fila irreconciliable**:
I-2 mide que una cuarentena con `id_origen IS NULL` hace que esa ventana se
reproyecte entera en **cada** corrida, indefinidamente. No es "caro una vez",
es "caro para siempre". Las preocupaciones 1 y 3 son la misma preocupación
vista por sus dos extremos, y el informe las presenta como independientes.

**2. "`id_origen` vigente ⟹ resuelto" no distingue por qué. ¿Puede marcar
resuelta una cuarentena que no lo está?**

**Sí, y lo he reproducido.** Es C-1. El caso no es exótico: es precisamente el
que `guardar_concesiones` documenta como comportamiento deliberado (un `id`
rechazado queda fuera del paso de lápidas y conserva su versión vigente). Con
eso basta: `Rechazo` del almacén sobre un `id` que ya estaba vigente →
`admitidas: 1`, `cuarentena_pendiente == []`, y L1 sosteniendo la versión
vieja con la corrección de la fuente perdida. El informe dice *"no he
encontrado un caso en que eso importe, pero tampoco lo he buscado a fondo"* —
la honestidad es correcta y la conclusión operativa es que no se podía cerrar
la tarea con ese hueco abierto.

**3. Un `id_origen` `None` nunca se reconcilia. ¿Es aceptable declararlo?**

**No, tal y como está.** No por la razón que el informe teme (el registro
**no** se pierde: sigue en L0, se reproyecta y se escribe bien; sólo queda mal
la contabilidad), sino por dos razones que el informe no nombra:

- Convierte el reproceso en un bucle permanente sobre una ventana entera (I-2,
  medido). El libro de pendientes ya no se puede vaciar nunca, y "hay
  pendientes" deja de significar "hay trabajo".
- `siguen_en_cuarentena` no distingue "sigue rota" de "no se puede cerrar
  nunca". Las dos salen como el mismo número, y sólo una de las dos es
  accionable. Es el mismo criterio que la tarea 3 aplicó a
  `tipo_invalido` frente a `instrumento_desconocido`: los dos caminos
  rechazan la fila, sólo uno dice la verdad.

Lo que hace aceptable declarar un hueco en este proyecto es que sea **visible
y acotado**. Aquí no hay test, no hay contador propio y no hay mensaje. El
mínimo para que sea declarable: una clave aparte en el resumen
(`irreconciliables`), y un test que la produzca — se llega en tres líneas
falseando `id_origen = NULL` sobre una fila de cuarentena real, no hace falta
un `id` de diecinueve dígitos desde el fixture.

---

## ¿Queda demostrado el criterio de aceptación?

> *"quarantined records reprocess from L0 with no network calls"*

**La mitad "sin llamadas de red": demostrada para el código de hoy, no
protegida para el de mañana.**

- Hoy se sostiene, y lo he medido dos veces: estructuralmente (el módulo no
  importa `httpx` ni `boe_agent.red.http` en ninguna forma, ninguna función tiene
  un `Cliente` en su ámbito) y **behaviouralmente** (las 24 pasan con todo el
  transporte HTTP y `Cliente.__init__` haciendo estallar, y con el socket
  cerrado fuera de localhost). Eso es más de lo que el brief pedía y se
  sostiene.
- Pero el brief no pedía sólo que se sostuviera: pedía *"para que un futuro
  `import httpx` rompa la tanda en vez de pasar desapercibido"*. Y el test que
  lo hace deja pasar `from boe_agent.red import http` (C-2), que es la forma que
  este repositorio usa. La guarda está satisfecha; la propiedad que protege
  puede incumplirse mañana sin que nadie se entere.

**La mitad "los registros en cuarentena se reprocesan desde L0": funciona,
pero lo que el sistema informa del reproceso no es de fiar.** Los 289
cuarentenados por taxonomía incompleta se admiten de verdad y L1 acaba con
291 vigentes: eso está medido y es correcto. Lo que no se puede creer es el
cierre de las filas: `reprocesar_cuarentena` cierra también las que no se han
resuelto (C-1), y el ledger de cuarentena es justamente el artefacto que hace
auditable esta capa.

**Conclusión: no lo doy por demostrado.** Con C-1 y C-2 arreglados, sí — el
resto del trabajo está, y está bien hecho: la transacción por ventana, las dos
excepciones en crudo, la decisión de reproyectar la ventana entera (con su
mutación reproducida hasta la lápida falsa) y las cinco rondas de mutación del
informe se sostienen todas bajo verificación independiente.

---
---

# Re-revisión — ronda de arreglo 1 (`2fc26e4..1cd4a6e`)

Hallazgo por hallazgo, ejecutando. Worktree `.worktrees/u4-conductor` en
`1cd4a6e`, limpio antes y después de cada experimento. Diff: 2 ficheros, +497
/ −54, sólo `src/boe_agent/proyeccion.py` y `tests/test_proyeccion.py`.

## Tanda y node-IDs

```
uv run pytest -q   ->  823 passed, 8 deselected, 2 xfailed in 63.79s
```

Coincide con lo declarado. Comparación de **node-IDs**, no de totales
(`pytest --collect-only -q`, ordenado, en los dos commits):

```
2fc26e4:  815 node-IDs
1cd4a6e:  825 node-IDs
comm -23 viejo nuevo  (desaparecidos):  (vacío)
comm -13 viejo nuevo  (nuevos):         10
```

**Ningún test ha desaparecido.** Los 10 nuevos son `TestLapidas` (1), tres de
`TestCuarentenaYReproceso`, las 5 formas parametrizadas de import prohibido, y
`TestPurezaEstructural` (1). 825 = 823 passed + 2 xfailed.

## Hallazgos de la primera vuelta

### C-1 — **CERRADO**

El arreglo no parchea el proxy: lo sustituye. `_proyectar_sin_transaccion`
devuelve ahora un cuarto valor, `escritas` — las coordenadas de lo que **esta
pasada** escribió de verdad, `coordenada_por_id` menos `ids_rechazados`
(`proyeccion.py:330-335`) — y `reprocesar_cuarentena` cierra por ese conjunto
(`:533`), no por vigencia del `id`.

Reproducido mi escenario original, sin tocar sus tests:

```
C1 RESUMEN:      {'ventanas': 1, 'admitidas': 0, 'siguen_en_cuarentena': 1,
                  'irreconciliables': 0, 'fallos': 0}
C1 PENDIENTES:   [(156987168, 0, 0)]
C1 IMPORTE sigue viejo: True
```

Antes: `admitidas: 1`, pendientes `[]`. Ahora la fila **sigue pendiente**, el
resumen dice la verdad, y el hecho de que L1 conserve el importe viejo queda
visible en vez de enterrado. Dos mutaciones lo confirman en rojo, cada una
sobre el test correcto:

| Mutación | Resultado |
|---|---|
| volver a `id_origen in vigentes_ids` | rojo en `test_un_rechazo_del_almacen_sobre_un_id_ya_vigente_no_se_marca_resuelto` |
| `escritas` deja de excluir `ids_rechazados` | rojo en el mismo test |

La segunda importa tanto como la primera: sin ella, "escrita" significaría
"parseada", y un `Rechazo` del almacén volvería a cerrarse solo.

### C-2 — **CERRADO** (las dos mitades)

**La regla de import.** `_nombres_de_red_importados` mira ahora el **último
segmento** de todo nombre importado, e incluye los `alias.name` de los
`ImportFrom` — que era exactamente lo que faltaba. Mutado el módulo real, una
forma por corrida:

| Forma inyectada en `proyeccion.py` | Antes | Ahora |
|---|---|---|
| `import httpx` | rojo | **rojo** |
| `import boe_agent.red.http` | rojo | **rojo** |
| `from boe_agent.red.http import Cliente` | rojo | **rojo** |
| `from boe_agent.red import http` | **verde** | **rojo** |
| `from boe_agent.red import http as _h` | (no probada) | **rojo** |
| `from .http import Cliente` | **verde** | **rojo** |

Las tres que el coordinador pidió, y tres más. Además hay un test
parametrizado con cinco de esas formas como control permanente, capaz de
fallar cada una por su cuenta — así la regla se sostiene aunque el módulo real
nunca las tenga.

**El `xfail(strict=True)` nuevo.** Las tres propiedades, comprobadas:

1. *Mide fuera del proceso de pytest.* `subprocess.run([sys.executable, "-c",
   ...])`, intérprete nuevo. Ejecutado el mismo código a mano:
   `CARGADOS: boe_agent.red.http,httpx`.
2. *Describe lo que falla hoy.* El `reason` dice que la fuga entra por
   `db.l1`/`parseo.concesiones` → `es_persona_fisica` → `fuentes.bdns`.
   Verificado: `src/boe_agent/fuentes/bdns.py:18` es
   `from boe_agent.red.http import Cliente, RespuestaInvalida`, e importar
   `boe_agent.fuentes.bdns` en un intérprete limpio ya carga `boe_agent.red.http`.
   La cadena es exacta.
3. *Un XPASS rompería la tanda.* Mutada la lista de módulos vigilados por una
   que no se carga nunca:
   `[XPASS(strict)] ... -> FAILED ... 1 failed`. Si la fuga se cerrase sin
   actualizar el test, la tanda lo diría.

### I-1 — **CERRADO**

Las tres pruebas de `TestReconciliacion` llevan ahora
`assert resultado.cuarentenados == len(concesiones_versionadas.cuarentena_pendiente(conn, ventana=VENTANA))`:
cuadran contra la **base**, no contra otro campo del mismo `ResultadoVentana`.
Y el docstring de la clase ya dice qué protege cada cosa ("la aritmética por sí
sola ... no puede distinguir 'registrado' de 'meramente contado'"), en vez de
atribuirle la protección a la suma.

Medido, las dos mitades de "contado pero no registrado":

| Mutación | Antes | Ahora |
|---|---|---|
| `cuarentenar=lambda r: None` | las 3 aserciones verdes (lo cazaba una línea suelta de otro test) | **rojo dentro de `TestReconciliacion`**: `assert 1 == 0`, `cuarentenados=1` contra `cuarentena_pendiente == []` |
| el parser cuenta pero no llama a `poner_en_cuarentena` | lo cazaba `TestCuarentenaYReproceso` | **rojo dentro de `TestReconciliacion`**: `assert 289 == 0` |

Que sólo caiga uno de los tres tests en cada mutación es correcto: cada
escenario tiene el tipo de cuarentena que ese callback produce.

### I-2 — **CERRADO**, y el arreglo es mejor de lo que pedía el hallazgo

Dos cosas, y la segunda no es sólo un contador:

1. `irreconciliables` existe, se cuenta aparte y está probado
   (`test_una_cuarentena_con_id_origen_null_cuenta_aparte_como_irreconciliable`;
   fundirlo con `siguen_en_cuarentena` pone ese test en rojo).
2. **El bucle permanente ha desaparecido por construcción.** Antes, cerrar
   exigía `fila.id_origen is not None`, así que una fila con `id_origen` NULL
   **no se podía cerrar nunca**, ni siquiera cuando el registro ya se escribía
   bien — y por eso la ventana se reproyectaba entera en cada corrida. Con el
   cierre por coordenadas, esa fila se cierra como cualquier otra. Repetida mi
   medición:

   ```
   antes:  PRIMERO {'admitidas': 288, 'siguen_en_cuarentena': 1}
           SEGUNDO {'ventanas': 1, ...}     TERCERO {'ventanas': 1, ...}
   ahora:  PRIMERO {'admitidas': 289, ...}
           SEGUNDO {'ventanas': 0, 'admitidas': 0, 'siguen_en_cuarentena': 0,
                    'irreconciliables': 0, 'fallos': 0}
           TERCERO idéntico
   ```

   `ventanas: 0` en la segunda pasada: ya no hay trabajo. La preocupación 1
   vuelve a ser deuda acotada.

### I-3 — **CERRADO**

`test_una_ventana_cuya_reproyeccion_falla_se_anota_como_fallo_y_no_toca_sus_pendientes`
provoca un `CoberturaIrreconciliable` real (dos observaciones vigentes con
`total_elements` distintos) y afirma las cinco claves del resumen **y** que
`cuarentena_pendiente` queda idéntica. Mutado el `except ErrorIngesta` a
`raise AssertionError(...)`: rojo en ese test. El camino ya no es código
muerto.

### I-4 — **CERRADO**

`TestLapidas` hace desaparecer un registro de L0 re-declarando las tres páginas
con el `total_elements` reducido (que es lo que `_recorte_vigente` exige) y
afirma `leidos == 290`, `lapidas == 1`, y que el `id` ya no está vigente.
Mutado `lapidas=reparto["lapidas"]` → `lapidas=0`: rojo. La Global Constraint 4
queda observada a través del conductor.

### m-7 — **CERRADO**

El test ya no busca el nombre literal `cliente`: exige la lista **exacta** de
parámetros de las cuatro funciones. Mutado `proyectar_ventana(..., sesion=None)`:
rojo. Cualquier parámetro de más rompe, se llame como se llame.

### m-8 — **CERRADO**

Ver C-2, segunda mitad.

### m-1 … m-6, m-9, m-10

No se pidió cerrarlas y no las he vuelto a mirar, salvo donde el arreglo pasó
por encima: m-1 (el parámetro `ventana=` de `reprocesar_cuarentena`) sigue sin
test propio.

---

## Hallazgo nuevo: N-1 (Important) — el reproceso empareja contra el recorte **vigente**, no contra la observación que guardó la cuarentena

Es la preocupación 1 del implementador, y **es real**. Va aquí porque la
introduce este arreglo: el emparejamiento por coordenadas es nuevo.

**Lo que hace el código.** `_proyectar_sin_transaccion` lee con
`paginas_redactadas.leer_ventana(conn, ventana=ventana)` (`proyeccion.py:246`), que resuelve
por `paginas_redactadas._recorte_vigente`: *"el `page_size` más reciente, la última observación
de cada página"*. `escritas` se llena con `(registro_l0.pagina,
registro_l0.posicion)` de **ese** recorte, y se compara contra
`(fila.pagina, fila.posicion)` de la cuarentena (`:533`).

La coordenada que `cuarentena` guarda tiene **seis** columnas, porque la FK
contra `l0_paginas_grano` son seis y una a la que le falte una no identifica
una página (lo dice "Añadidos del coordinador" del brief, y `concesiones_versionadas.FilaCuarentena`
lo repite). La comparación usa **dos** de las seis: se dejan fuera
`fetched_at` y `page_size`, que son justo las que distinguen una observación de
otra.

**El razonamiento del coordinador es correcto sobre L0 y no aplica al código.**
Sí: L0 es append-only, un re-paginado escribe una observación nueva con otro
`fetched_at`, y la observación que la cuarentena apunta es inmutable. Pero el
reproceso **no lee esa observación**: lee el recorte vigente, que puede ser
otra. Nada queda cerrado por construcción.

**Reproducido, por dos puertas distintas.**

*(a) Reordenamiento dentro de una página.* Un registro se cuarentena en
`(pagina=0, posicion=0)`. Llega una observación nueva de la página 0 donde ese
registro —**que sigue roto**— pasa a la posición 1 y otro, sano, ocupa la 0:

```
RESUMEN: {'ventanas': 1, 'admitidas': 1, 'siguen_en_cuarentena': 0,
          'irreconciliables': 0, 'fallos': 0}
FILAS DE CUARENTENA (id, id_origen, pagina, posicion, resuelta):
  (1, 156987168, 0, 0, True)     <-- cerrada, y nada se resolvió
  (2, 156987168, 0, 1, False)
```

*(b) Re-paginado con otro `page_size`* — que es lo que hace `barrido`
(`ACCION_REPAGINADA`), y `_recorte_vigente` toma "el `page_size` más reciente".
Mismo registro, sigue roto, el recorte pasa a `page_size=600`:

```
RESUMEN: {'ventanas': 1, 'admitidas': 1, ...}
FILAS (id, id_origen, page_size, pagina, posicion, resuelta):
  (1, 156987168, 200, 0,   0,   True)     <-- cerrada por una coordenada
                                              que en el recorte nuevo es
                                              de otro registro
  (2, 156987168, 600, 0, 290, False)
```

**Qué deja pasar, y qué NO.** Es importante acotarlo, porque **no** reintroduce
C-1 y lo he medido: el registro roto no se pierde del libro — se le escribe una
fila nueva en sus coordenadas nuevas (fila 2 en los dos casos) — y L1 no se
corrompe. Lo que se falsea es:

- el `resuelta_en` de una fila que nadie resolvió: un registro de auditoría
  falso en la tabla que existe para que la ingesta sea auditable;
- el `admitidas` de esa corrida, que es lo que un humano lee para decidir si el
  reproceso funcionó. En (a) la corrida informa `admitidas: 1,
  siguen_en_cuarentena: 0` mientras deja una fila pendiente nueva para ese
  mismo registro.

Por eso lo clasifico **Important** y no Critical. Pero es el defecto
característico otra vez, y por una puerta más estrecha: un criterio ("esta
coordenada se escribió") satisfecho mientras la propiedad ("esta **fila** se
resolvió") se incumple.

**Cómo cerrarlo.** Dos opciones, y la elección es del coordinador:

- *Barata y dentro de los dos ficheros permitidos:* comparar el grano completo.
  `RegistroL0` ya trae `page_size` y `fetched_at`, así que `escritas` puede
  guardar `(page_size, pagina, fetched_at, posicion)` sin plomería nueva. Pero
  entonces una fila cuya observación ya no es la vigente **no puede casar
  nunca** — y volvería el problema de I-2 por otro camino. Hace falta un cuarto
  contador honesto ("su observación ya no está en el recorte vigente") para que
  esas filas no se disfracen de `siguen_en_cuarentena` ni se cierren en falso.
- *Correcta, y la que el coordinador daba por hecha:* leer de L0 **la
  observación exacta** que la cuarentena apunta (las seis coordenadas están en
  la fila, y `l0_paginas` es append-only, así que sigue ahí), sacar el `id` de
  ese registro y comprobar si **ese id** se escribió en esta pasada. Cierra el
  bucle de verdad y resuelve también el caso `id_origen IS NULL`. Necesita un
  lector por grano en `db/paginas_redactadas.py`, o sea otro fichero: es trabajo de otra tarea,
  no de una ronda de arreglo.

---

## Las dos preguntas

**1. ¿Queda cerrada por construcción la estabilidad de `(pagina, posicion)`?**

**No.** La premisa sobre L0 es correcta; la conclusión sobre el código no,
porque el reproceso no lee la observación apuntada sino el recorte vigente, y
además compara 2 de las 6 columnas del grano. La preocupación del implementador
es un hallazgo: N-1, reproducido por reordenamiento y por cambio de
`page_size`. Y merece decirse en el código en cualquier caso: hoy el comentario
de `_Coordenada` explica por qué la coordenada es mejor que el `id` vigente, y
no dice nada de contra **qué observación** se compara, que es donde está el
supuesto.

**2. ¿Basta `id_origen IS NULL` como único marcador de `irreconciliables`?**

**Basta para lo que ese contador hace, pero el nombre ya no es verdad.** Dos
cosas distintas:

- *El cubo con dos habitantes no destruye información aquí.* Los dos
  inquilinos son "el `id` no se pudo leer" (`_id_origen_seguro` → `None`) y "el
  `id` no cabía en `bigint`" (`concesiones_versionadas.poner_en_cuarentena`), y el segundo **se
  autodenuncia en la fila**: `concesiones_versionadas.py:1314-1318` le añade al `detalle` el texto
  `"[id_origen omitido: el id del registro no cabe en la columna ...]"`. Un
  operador que siga el contador hasta las filas los separa en el acto. Eso es
  lo contrario del caso `finalidad` de este mismo brief, donde la distinción se
  perdía del todo. Para la función del contador —"estas filas no traen un `id`
  al que ir"— los dos son idénticos, y agregarlos es correcto.
- *Lo que sí conviene arreglar es el nombre.* Tras este arreglo, una fila con
  `id_origen IS NULL` **sí se reconcilia**: se cierra en cuanto esta pasada la
  escribe (medido en I-2: `admitidas: 289` incluye la fila falseada a NULL).
  Así que `irreconciliables` ya no significa "no se pueden reconciliar" sino
  "no se han escrito y además no traen `id`". El docstring lo cuenta bien; el
  identificador dice otra cosa, y en este proyecto un nombre que promete más de
  lo que hay es precisamente lo que se persigue. `sin_id_origen` o
  `pendientes_sin_id` diría la verdad. **Minor**, y no bloquea.

  (Lo que no está probado es que el `detalle` conserve esa distinción: ningún
  test del conductor la comprueba. También Minor.)

---

## ¿Queda demostrado el criterio de aceptación?

> *"quarantined records reprocess from L0 with no network calls"*

**Sí.** Dije que con C-1 y C-2 arreglados, sí, y los dos están cerrados con
evidencia.

- *"sin llamadas de red"* — protegido ahora, no sólo cierto hoy. Las seis
  formas de import prohibido se ponen rojas, incluidas las dos que antes
  pasaban; la firma de las cuatro funciones está fijada entera; y el
  `xfail(strict=True)` en subproceso limpio mide la fuga transitiva real y
  avisará (XPASS) el día que se cierre. Re-medido además el comportamiento a
  `1cd4a6e`, con todo el transporte HTTP y `Cliente.__init__` haciendo
  estallar y el socket cerrado fuera de localhost: **33 passed, 1 xfailed**.
- *"los registros en cuarentena se reprocesan desde L0"* — funciona (289
  admitidas, 291 vigentes) y ahora **lo que el conductor informa del reproceso
  es verdad** en el caso que lo rompía: una fila se cierra si y sólo si esa
  pasada la escribió.

N-1 no lo impide: no pierde registros ni corrompe L1 — falsea el `resuelta_en`
de una fila y el `admitidas` de una corrida cuando la página se re-observa
entre la detección y el reproceso. Es un hallazgo que hay que cerrar, pero es
sobre la **fidelidad del parte**, no sobre si el reproceso ocurre sin red.

**Veredictos actualizados:** especificación **CUMPLE**; calidad **CUMPLE con
N-1 abierto** (Important, con reproducción y dos vías de arreglo). Los diez
hallazgos de la primera vuelta que se pidió cerrar están los diez cerrados, y
cada uno con su mutación en rojo sobre el test que lo guarda.

---
---

# Comprobación final — ronda de arreglo 2 (`1cd4a6e..972a167`)

Sólo N-1 y el cambio de nombre. Worktree limpio antes y después de cada
experimento. Diff: 2 ficheros, +380 / −74.

## Tanda y node-IDs

```
uv run pytest -q   ->  827 passed, 8 deselected, 2 xfailed in 64.87s
```

Coincide con lo declarado. Node-IDs, no totales:

```
1cd4a6e:  825      972a167:  829
comm -23 (en 1cd4a6e y no en 972a167):
  TestCuarentenaYReproceso::test_una_cuarentena_con_id_origen_null_cuenta_aparte_como_irreconciliable
comm -13 (nuevos): 5
  ..._el_detalle_distingue_id_ausente_de_id_desbordado
  ..._reordenar_dentro_de_la_pagina_no_admite_por_error_la_fila_vieja
  ..._repaginar_a_otro_page_size_no_admite_por_error_la_fila_vieja
  ..._una_cuarentena_con_id_origen_null_que_se_resuelve_cuenta_como_admitida
  ..._una_cuarentena_con_id_origen_null_que_sigue_rota_cuenta_como_sin_id_origen
```

El node-ID que desaparece **no es un test borrado**: es el renombrado del
contador, partido en dos. Comparados los cuerpos, el sucesor
(`..._que_sigue_rota_cuenta_como_sin_id_origen`) es idéntico al viejo salvo la
clave del contador — mismas tres aserciones, mismo escenario — y el segundo
cubre el caso complementario que yo había medido a mano. **Cobertura ganada,
ninguna perdida.**

## N-1 — **CERRADO**

El arreglo tiene dos piezas: la coordenada pasa a `(page_size, pagina,
posicion, fetched_at)` y, **antes** de mirar `escritas`, cada fila se contrasta
contra `paginas_vigentes` — `{pagina: (page_size, fetched_at)}` de la
observación que esta lectura considera vigente. Si no coincide, la posición ya
no significa lo mismo y la fila cuenta en `sin_observacion_vigente`.

**Mis dos puertas, reproducidas sobre Postgres real, con el registro todavía
roto en las dos:**

| | antes (`1cd4a6e`) | ahora (`972a167`) |
|---|---|---|
| (a) reordenar dentro de la página | `admitidas: 1`, fila vieja `resuelta=True` | `admitidas: 0`, `sin_observacion_vigente: 1`, fila vieja `resuelta=False` |
| (b) re-paginar a `page_size=600` | `admitidas: 1`, fila vieja `resuelta=True` | `admitidas: 0`, `sin_observacion_vigente: 1`, fila vieja `resuelta=False` |

Con el detalle de las filas, que es donde se ve que el parte ya no miente:

```
(a) FILAS: [(1, 156987168, 200, 0,   0, False),   <- vieja, sin cerrar
            (2, 156987168, 200, 0,   1, False)]   <- nueva, posición nueva
(b) FILAS: [(1, 156987168, 200, 0,   0, False),
            (2, 156987168, 600, 0, 290, False)]
```

Ni un `resuelta_en` sobre una fila que sigue rota, ni un `admitidas` inflado.

**Qué informa cuando la observación apuntada ya no es la vigente:**
`sin_observacion_vigente`, una clave propia del resumen — no un silencio, no
un `siguen_en_cuarentena` disfrazado. Es la respuesta correcta: desde el
recorte vigente esa fila **no es adjudicable**, y decir "no puedo saberlo" es
lo único honesto que cabe sin leer la observación fijada (que exigiría un
lector por grano en `db/paginas_redactadas.py`, otro fichero).

**Y no es demasiado agresiva**, que era el riesgo del arreglo. Control con la
taxonomía arreglada y **sólo la página 1 re-observada**:

```
pendientes por página: {0: 198, 1: 91}
RESUMEN: {'admitidas': 198, 'siguen_en_cuarentena': 0,
          'sin_id_origen': 0, 'sin_observacion_vigente': 91, 'fallos': 0}
```

Las 198 de la página 0, cuya observación no se movió, se cierran normalmente.
La guarda dispara exactamente sobre las páginas que cambiaron.

**Mutaciones** (todas sobre el módulo real, restaurado después):

| Mutación | Resultado |
|---|---|
| quitar la guarda de `paginas_vigentes` | **rojo** en los dos tests nuevos de N-1 |
| la guarda mira sólo `page_size`, olvida `fetched_at` | **rojo** en el test de reordenamiento |
| la guarda mira sólo `fetched_at`, olvida `page_size` | verde — ver m-11 |
| reducir `_Coordenada` a `(pagina, posicion)` dejando la guarda | verde — ver m-12 |

## El nombre — **CORRECTO**

`irreconciliables` → `sin_id_origen`. El nombre nuevo dice lo que hay, y el
docstring lo justifica con la frase exacta que faltaba: *"describe un hecho de
ESTA pasada, no una promesa: una fila así se reconcilia exactamente igual que
cualquier otra en cuanto esta pasada la escribe — entra en `admitidas`, no
aquí"*. Eso es justamente lo que yo había medido y el nombre viejo negaba.

Y no es sólo docstring: hay **dos** tests, uno por rama, y los dos con
mutación en rojo:

- `..._que_sigue_rota_cuenta_como_sin_id_origen` → fundir el contador con
  `siguen_en_cuarentena` lo pone rojo.
- `..._que_se_resuelve_cuenta_como_admitida` → fija que con la taxonomía
  completa la fila con `id_origen` NULL entra en las 289 `admitidas`. Es el
  test que hace imposible volver al nombre viejo sin mentir.

**El test del `detalle` existe y guarda la propiedad de verdad.**
`test_el_detalle_distingue_id_ausente_de_id_desbordado` fabrica los **dos**
inquilinos de verdad — un registro sin `id` en absoluto, y otro con
`id = 10**19` (por encima de `2**63-1`) — comprueba que los dos llegan con
`id_origen IS NULL`, y que `detalle` los separa (`"id"` frente a
`"[id_origen omitido: ..."`). Mutado `concesiones_versionadas.poner_en_cuarentena` para que deje de
añadir la nota: **rojo**. La mutación cruza la frontera de módulo, que es lo
que hacía falta: la información vive en `concesiones_versionadas.py` y ahora la vigila un test del
conductor.

De paso cierra un hueco que el informe de la primera entrega declaraba: decía
que al `id` desbordado *"no he podido llegar de forma verosímil desde el
fixture"*. Se llega, y el test lo demuestra.

## Las dos preguntas

### 1. El cambio de **número de página** al re-paginar

**Es alcanzable — más de lo que sugiere el fixture — y el código lo maneja.**

*Alcanzable:* `paginas_redactadas.PAGE_SIZE_POR_DEFECTO = 10000` y el peor día medido son
134.226 registros en 215 páginas. Un registro en el índice 9.999 está en la
página 0; basta que la fuente inserte uno antes para que pase a la 1. Y los
días crecen +13,9 % en 24 h (`tests/fixtures/README.md`). En producción esto
no es un caso límite: es el caso normal de cualquier día que se vuelva a
barrer. Que el fixture no llegue ahí (291 organizaciones, `page_size=200`) es
una limitación del fixture, no del fenómeno.

*Lo que hace el código:* lo he construido en las **dos** variantes, con el
registro todavía roto:

```
(a) cambia page_size (200 -> 100): la fila vieja es (200, pagina=1, pos=50)
    RESUMEN: {'admitidas': 0, 'sin_observacion_vigente': 1, ...}
    FILAS:   [(1, 156923912, 200, 1, 50, False),    <- sin cerrar
              (2, 156923912, 100, 2, 50, False)]    <- página NUEVA: 2

(b) MISMO page_size (200), el día se encoge en un registro y el roto cruza
    la frontera: la fila vieja es (200, pagina=1, pos=0)
    RESUMEN: {'admitidas': 0, 'sin_observacion_vigente': 1, ...}
    FILAS:   [(1, 156932226, 200, 1,   0, False),   <- sin cerrar
              (2, 156932226, 200, 0, 199, False)]   <- página NUEVA: 0
```

Ninguna se cierra en falso. **Y el motivo es estructural, no suerte.** La
guarda no compara números de página: compara la **identidad de la
observación**. Cualquier cosa que mueva un registro de página — otro
`page_size`, o el mismo `page_size` con el día desplazado — exige escribir una
observación nueva, y L0 es append-only, así que esa observación trae otro
`fetched_at`. La guarda dispara siempre. El caso inverso tampoco existe: si
`(page_size, pagina, fetched_at)` coinciden, es **la misma fila de
`l0_paginas`** — `l0_paginas_grano` es `UNIQUE (fuente, endpoint, ventana,
page_size, pagina, fetched_at)` (`0005:66`) — con el mismo `contenido`, así
que la posición dentro de ella no puede haberse movido.

O sea: la premisa que el coordinador aplicaba a L0 (*"la observación apuntada
es inmutable"*) es ahora la que el código usa de verdad, y es lo que cierra el
caso. El implementador tiene razón en no afirmarlo medido — no lo había
medido — y la respuesta, medida, es que **está cubierto**.

### 2. `page_size` y `fetched_at` comparados con igualdad de Python

**No hay camino realista de divergencia, y el que habría es seguro por
dirección.**

Medido sobre las 289 filas de una ventana real, contrastando cada fila de
`cuarentena` contra su `RegistroL0`:

```
TIPOS: cuarentena.fetched_at  = timestamp with time zone, precisión 6
       l0_paginas.fetched_at  = timestamp with time zone, precisión 6
       cuarentena.page_size   = integer
       l0_paginas.page_size   = integer
ejemplo cuarentena: datetime(2026, 9, 13, 3, 51, 43, 769167, tzinfo=timezone.utc)
ejemplo l0        : datetime(2026, 9, 13, 3, 51, 43, 769167, tzinfo=timezone.utc)
289 filas: mismo type, mismo microsecond, mismo utcoffset, == True
```

Y la razón de fondo es más fuerte que "he comprobado el adaptador":

- **La FK lo garantiza en la base.** `cuarentena_l0_paginas_fk` es una
  `FOREIGN KEY (fuente, endpoint, ventana, page_size, pagina, fetched_at)
  REFERENCES l0_paginas (...)` (`0007:499-501`). Si la fila existe, Postgres ya
  ha afirmado que ese `fetched_at` **es igual** a uno de `l0_paginas`, con su
  propia igualdad y sobre el mismo tipo. No son dos instantes parecidos: es el
  mismo valor almacenado.
- **Los dos lados son la misma lectura.** `RegistroL0.fetched_at` sale de
  `fila.fetched_at` de `l0_paginas` (`paginas_redactadas.py:1067-1080`), no se sintetiza; y
  `FilaCuarentena.fetched_at` sale de la columna que la FK ata a ese mismo
  valor. Mismo adaptador, misma sesión, misma conexión.
- **Precisión:** `timestamptz` y `datetime` son los dos de microsegundo. No hay
  redondeo en ninguna dirección.
- **Zona horaria:** los dos vienen *aware*, y dos `datetime` aware comparan por
  instante absoluto — un `tzinfo` distinto no los haría desiguales.
- **La puerta del `str`:** `poner_en_cuarentena(fetched_at: datetime | str)`
  acepta cadena. Aun así, Postgres la convierte al mismo `timestamptz` y las
  dos lecturas siguen siendo iguales; lo que una cadena mal formada rompería es
  la FK, que es ruidosa (`FilaIncoherente`), no silenciosa. El conductor pasa
  un `datetime` de todos modos.
- **El único escenario que sí divergiría** sería que una de las dos columnas
  dejase de ser `timestamptz` (naive vs aware: `==` devuelve `False` sin
  lanzar). La FK lo impide, y si aun así ocurriera, el efecto sería que **todo**
  cayera en `sin_observacion_vigente` — ruidoso e inmediato en los tests, nunca
  un cierre en falso.

Esa última propiedad es la que de verdad importa y conviene decirla en voz
alta: la comparación **falla hacia el lado seguro**. Una desigualdad espuria
produce "no puedo saberlo"; nunca "resuelta".

## Hallazgos nuevos (los dos Minor, ninguno bloqueante)

### m-11 (Minor) — la guarda comprueba `page_size`, pero ningún test lo exige

Mutada la guarda para mirar sólo `fetched_at` (olvidando `page_size`): **37
passed**. El código es correcto y la columna hace falta — el esquema permite
dos observaciones del mismo `pagina` con `page_size` distinto y **el mismo
`fetched_at`**, porque `fetched_at` es `DEFAULT now()` y dos `guardar_pagina`
dentro de una misma transacción comparten ese `now()`. O sea: el caso que
`page_size` protege es alcanzable (un `ingerir_dia` que re-pagine en una sola
transacción), y no hay test que lo pinche. Es un hueco de cobertura, no de
comportamiento.

### m-12 (Minor) — la coordenada de cuatro columnas es redundante dada la guarda, y el comentario dice lo contrario

Reducido `_Coordenada` a `(pagina, posicion)` **dejando la guarda puesta**:
**37 passed**. Y tiene que ser así: una vez que la guarda ha confirmado que la
observación de esa página es la misma, `page_size` y `fetched_at` ya no
distinguen nada dentro de `escritas`, que se construye de ese mismo recorte.
La pieza que arregla N-1 es la guarda; el ensanchado de la coordenada es
defensa en profundidad.

No está mal tenerla — protege si alguien quita la guarda —, pero el comentario
de `_Coordenada` (*"Por qué CUATRO columnas y no dos"*) le atribuye el arreglo,
y medido no es lo que lo sostiene. En este proyecto una guarda que ningún test
puede distinguir de su ausencia se nombra como tal; basta una línea diciendo
que es redundante con la guarda y por qué se conserva igual.

### Límite declarado (no es hallazgo): una fila `sin_observacion_vigente` no se cierra nunca

Medido, tres corridas seguidas tras una supersesión:

```
r2: {'ventanas': 1, 'admitidas': 0, 'sin_observacion_vigente': 1, ...}
r3: {'ventanas': 1, 'admitidas': 0, 'sin_observacion_vigente': 1, ...}
```

La ventana se reproyecta entera en cada corrida mientras esa fila siga
pendiente, y seguirá pendiente siempre: la observación que señala no volverá a
ser la vigente (L0 sólo avanza). Es el coste de la preocupación 1 volviendo por
una puerta estrecha — pero ahora es **visible en un contador** en vez de
resuelto con una mentira, que es exactamente el intercambio que se pidió. La
salida honesta (leer la observación fijada por su grano y comparar por `id`)
necesita un lector nuevo en `db/paginas_redactadas.py`, fuera de los ficheros de esta tarea.
Merece una línea en el docstring de `reprocesar_cuarentena` — hoy dice qué se
cuenta, no que esas filas no se cierran nunca — y una entrada en `PROGRESS.md`
(tarea 6).

## Criterio de aceptación

Re-medido el comportamiento a `972a167`, con `httpx.HTTPTransport.handle_request`,
`httpx.Client.send/request` y `boe_agent.red.http.Cliente.__init__` haciendo
estallar y el socket cerrado fuera de localhost:

```
37 passed, 1 xfailed
```

**El criterio "los registros en cuarentena se reprocesan desde L0 sin llamadas
de red" queda demostrado**, y ahora además el parte del reproceso es verdad en
los cuatro casos que sabíamos que lo rompían: `id` vigente por su versión
anterior (C-1), reordenamiento dentro de la página, re-paginado a otro
`page_size`, y cambio de número de página (N-1, las dos variantes).

## Veredictos finales

**Especificación: CUMPLE. Calidad: CUMPLE, sin nada abierto.**

N-1 cerrado con evidencia por las dos puertas que yo abrí y por las dos
variantes del caso que el implementador declaró sin medir. El renombrado es
correcto y está atado por dos tests y una mutación cada uno. Quedan m-11 y
m-12, los dos Minor y los dos sobre cobertura y redacción, no sobre
comportamiento: ninguno bloquea la unidad.
~~~~~
