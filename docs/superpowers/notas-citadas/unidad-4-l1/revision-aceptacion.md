# Cited excerpts — `unidad-4-l1/revision-aceptacion.md`

Source: `.superpowers/sdd/unidad-4-l1/revision-aceptacion.md`, ignored by git, last modified 2026-09-16.
Copied 2026-10-16: **the whole file**. Why these copies
exist, and how far to trust them: [`../README.md`](../README.md).

## The whole file

Cited by: `tests/bdd/test_proyeccion.py:16`, `tests/bdd/test_proyeccion.py:320`, `tests/bdd/test_proyeccion.py:357`, `tests/bdd/test_proyeccion.py:520`, `tests/bdd/test_proyeccion.py:561`, `tests/bdd/test_proyeccion.py:638`, `tests/bdd/features/unidades/unidad-4-una-correccion-deja-historial.feature:26`, `PROGRESS.md:2084-2092`.

Source lines 1–400:

~~~~~text
# Revisión de los criterios de aceptación de la unidad 4

Revisión por mutación de los 16 escenarios de `tests/features/unidades/unidad-4-*.feature`
(pasos en `tests/test_bdd_unidad_4.py`). Una sola pregunta: **¿vigilan lo que
dicen vigilar, o pasarían igual con el código roto?**

- Línea base confirmada: `863 passed, 8 deselected, 1 xfailed` (65 s).
- Método: cada mutación se aplicó sobre el árbol, se corrió, y se restauró desde
  copia en memoria (nunca `git checkout`). Todo el trabajo se hizo en un
  **worktree desechable** (`git worktree add ... --detach`) porque otra sesión
  estaba escribiendo en el árbol principal al mismo tiempo; el worktree ya está
  eliminado y `git status` del repo principal quedó limpio.
- 23 mutaciones aplicadas en total (el implementador declaró 10).

---

## Veredicto por escenario

| # | Escenario | Veredicto | Mutación que lo demuestra |
|---|-----------|-----------|---------------------------|
| A1 | *A corrected source record closes its old version and opens a new one* | **CON DIENTES** (con hueco) | `cierre` pasa de `UPDATE ... SET valid_to` a `DELETE` |
| A2 | *Projecting an unchanged window writes no second version of anything* | **CON DIENTES** | se elimina el atajo `sin_cambios` (todo cuenta como cambiado) |
| B1 | Outline *fragmento = `import httpx`* | **CON DIENTES sobre el escáner, CERO sobre `src/`** | se deja de recorrer `ast.Import` |
| B2 | Outline *fragmento = `import boe_agent.red.http`* | **CON DIENTES sobre el escáner, CERO sobre `src/`** | se deja de recorrer `ast.Import` |
| B3 | Outline *fragmento = `from boe_agent.red import http`* | **CON DIENTES sobre el escáner, CERO sobre `src/`** | comparación literal contra `("httpx","boe_agent.red.http")` (la regresión C-1) |
| B4 | Outline *fragmento = `from boe_agent.red.http import Cliente`* | **CON DIENTES sobre el escáner, CERO sobre `src/`** | se deja de recoger `nodo.module` |
| B5 | Outline *fragmento = `from .http import Cliente`* | **CON DIENTES sobre el escáner, CERO sobre `src/`** | comparación literal (C-1) / se deja de recoger `nodo.module` |
| B6 | *The projection module's own source imports no network client* | **CON DIENTES** | `import httpx` en `src/boe_agent/proyeccion.py` |
| B7 | *Records quarantined ... are admitted on reprocess while every socket and the HTTP client are rigged to explode* | **MITAD CON DIENTES / MITAD DECORATIVA — Critical** | la mitad "sin red" mata 4 de 5 llamadas de red; la mitad "are admitted" sobrevive a un reproceso que **no reproyecta nada** |
| C1 | *A window L1 already holds refuses to be buried by an empty batch* | **CON DIENTES** (el segundo paso, casi tautológico) | `if sostiene:` → `if False:` |
| C2 | *A window neither L0 nor L1 has ever held projects to zero without error* | **CON DIENTES** | `if sostiene:` → `if True:` |
| D1 | *Instrumento text is matched despite the source's own case and whitespace* | **CON DIENTES** (sólo la mitad "case") | `_normalizar_instrumento` pierde el `casefold()` |
| D2 | *An instrumento with no match ... is quarantined, never stored as NULL* | **CON DIENTES** (el "naming the unmatched text" es decorativo) | el no-emparejamiento devuelve `Concesion` con `instrumento=None` |
| D3 | Outline *importe=100, ayuda=200 → true* | **CON DIENTES** | `>` → `<` |
| D4 | Outline *importe=200, ayuda=150 → false* | **CON DIENTES** | `>` → `<` |
| D5 | Outline *importe=200, ayuda=200 → false* | **CON DIENTES** (el que carga la trampa real) | `>` → `>=` |

---

## Hallazgos

### Critical 1 — B7 no comprueba que la cuarentena se reprocese: sólo que el reproceso lo diga

`unidad-4-la-cuarentena-se-reprocesa-sin-red.feature`, escenario @db. Cubre
**directamente** el segundo criterio de aceptación de `IMPLEMENTATION-ORDER.md`
§4 ("quarantined records reprocess from L0 with no network calls").

El paso `Then the 289 records are admitted and none remain in quarantine`
(`tests/test_bdd_unidad_4.py:372-376`) comprueba dos cosas:

```python
assert resumen["admitidas"] == pendientes
assert concesiones_versionadas.cuarentena_pendiente(contexto_reproceso["conn"]) == []
```

Las dos son **contabilidad que produce el propio conductor**. Ninguna lee
`concesion` de vuelta. `admitidas` se incrementa a partir de `escritas`, que
`_proyectar_sin_transaccion` calcula en memoria; y `cuarentena_pendiente`
queda vacía porque `reprocesar_cuarentena` marcó las filas resueltas él mismo.

**Mutación** (`src/boe_agent/proyeccion.py:582`) — se suprime la reproyección y
se fabrica `escritas` a partir de las propias filas pendientes:

```python
            _resultado = None  # MUTACION: no se reproyecta NADA
            escritas = {(f.page_size, f.pagina, f.posicion, f.fetched_at) for f in pendientes_de_v}
            paginas_vigentes = {f.pagina: (f.page_size, f.fetched_at) for f in pendientes_de_v}
```

**Salida:**

```
................                                                         [100%]
16 passed in 2.81s
```

Los 16 escenarios en verde. Una sonda que sí lee la tabla mide el daño real:

```
SONDA: resumen={'ventanas': 1, 'admitidas': 289, 'siguen_en_cuarentena': 0, 'sin_id_origen': 0, 'sin_observacion_vigente': 0, 'fallos': 0}
SONDA: pendientes=0
SONDA: vigentes en concesion=2  (debería ser 291)
```

Es decir: el reproceso informa de 289 admitidas, vacía la cuarentena, **no
escribe un solo registro**, y el escenario que existe para demostrar ese
criterio de aceptación pasa. Es la instancia dieciocho del defecto
característico, y en el documento peor posible.

**Arreglo mínimo** (una línea en el paso):

```python
assert len(concesiones_versionadas.vigentes(contexto_reproceso["conn"], ventana=VENTANA)) == 291
```

Con esa línea, la mutación cae con `assert 2 == 291`.

### Critical 2 — hay una vía de red que se escapa del andamio de B7

La pregunta era si el escenario fallaría si mañana alguien añadiera una llamada
de red al conductor. Cinco formas probadas, insertadas al principio de
`reprocesar_cuarentena`:

| forma añadida al conductor | ¿lo caza B7 (rig de red)? | ¿lo caza B6 (escáner)? |
|---|---|---|
| `import socket` + `socket.socket()` | **sí** | no (`socket` no está en `prohibidos`) |
| `import httpx as _hx` dentro de la función + `_hx.Client()` | **sí** | **sí** (`ast.walk` ve los imports tardíos) |
| `import http.client` + `HTTPConnection(...).request(...)` | **sí** (vía `socket.create_connection`) | no (último segmento = `client`) |
| `from boe_agent.red.http import Cliente as _C` + `_C()` | **sí** | **sí** |
| `from socket import socket as _sock` + `_sock().connect_ex(...)` | **NO** | no |

El escape es real y de una línea: `monkeypatch.setattr(socket, "socket", _explota)`
sustituye el **atributo del módulo**, así que cualquier nombre que ya estuviera
ligado a la clase en el momento del import se salta el andamio.

```
###### m_b7_socket_alias
................                                                         [100%]
16 passed in 2.73s
```

**Arreglo:** parchear la clase, no el módulo — `_sock is socket.socket`, así que
un `monkeypatch.setattr(socket.socket, "connect", _explota)` (y `connect_ex`)
alcanza también a los alias. Merece ir junto al rig actual, no en su lugar.

Nota menor de alcance: B6 sólo prohíbe `{http, httpx}`. `import socket` y
`import http.client` pasan el escáner sin más. Como B7 sí los caza por
comportamiento, el conjunto queda cubierto salvo por la fila del alias.

### Critical 3 — B1..B5 no tocan `src/`: mutan un ayudante que vive sólo en tests

`_nombres_de_red_importados` existe en `tests/test_bdd_unidad_4.py:172` y,
duplicada, en `tests/test_proyeccion.py:871`. **No hay nada equivalente en
`src/`.** Los cinco ejemplos del outline no pueden ponerse rojos por ninguna
mutación del código de producción: son la calibración del escáner que usa B6, y
como tal tienen dientes de verdad (cada uno muere con al menos una regresión
distinta del escáner, ver la tabla de veredictos), pero el título del escenario
—*"The projector cannot import a network client, in any syntactic form"*— afirma
algo sobre **el proyector** que el escenario no mira. El `Given` es honesto
("a source fragment that reads ..."); el título no.

La relación de contrapeso sí está bien montada, y se comprueba en las dos
direcciones:

- escáner que compara el nombre completo (la regresión C-1): mueren B3 y B5,
  sobreviven B1, B2, B4 y **B6 en verde**.
- escáner que marca cualquier cosa (`return sorted(candidatos)`): B1..B5 en
  verde, **muere B6** con `assert ['Callable', ...] == []`.

Recomendación: renombrar el escenario a algo como *"The import scanner detects a
network client in any syntactic form"*, o moverlo fuera del `.feature` de
aceptación, porque hoy cinco de los dieciséis escenarios de aceptación de la
unidad no ejercitan una sola línea de `src/`.

### Major 1 — la mitad "no queda ninguna lápida" de C1 está detrás de un `rollback` y casi no puede fallar

Es N-1 de la tarea 4 (registrado allí sobre `VentanaAjena`), reproducido tal cual
sobre `LoteVacio`. Dos mutaciones gemelas lo fijan:

- **lápidas puestas y después `raise LoteVacio`, sin commit** → `1 passed`. El
  `except Exception: conn.rollback(); raise` de
  `proyeccion._proyectar_ventana_con_detalle` deshace el daño antes de que el
  paso mire.
- **lápidas puestas, `conn.commit()`, y después `raise LoteVacio`** → rojo, y por
  la aserción correcta:

  ```
  tests/test_bdd_unidad_4.py:439: in _nada_escrito_en_l1
      assert len(vigentes) == 1
  E   assert 0 == 1
  E    +  where 0 = len([])
  ```

O sea: el paso sólo puede fallar si alguien confirma en mitad de
`guardar_concesiones`, algo que la disciplina de "la transacción es del
llamante" ya prohíbe. **No es decorativo** —bita contra un enterramiento
confirmado— pero es mucho menos de lo que su prosa sugiere.

Y le falta la mitad más específica. `concesiones_versionadas.vigentes` filtra `valid_to IS NULL`, así
que el paso no distingue "la fila sigue intacta" de "se cerró y se reinsertó una
versión nueva" — que es **exactamente** el "historial de correcciones que nunca
ocurrió" que el `.feature` nombra en su encabezado. Comprobado con una sonda que
deja dos versiones en disco y luego corre las dos aserciones literales del paso:

```
SONDA: versiones totales de ese id = 2 (el .feature exige 1)
SONDA: la aserción del paso ve len(vigentes)=1, id=900000001
SONDA: el paso `nothing is written` PASARÍA con dos versiones en disco
```

**Arreglo:** añadir `SELECT COUNT(*) FROM concesion WHERE id = 900000001` y
exigir `1`, además de la vigencia.

Lo que sí queda demostrado, y es lo importante: el daño real (`if False:` sobre
la guarda, más quitar el `return contadores` para que el lote vacío llegue al
paso de lápidas) se caza — el resultado de la mutación trae `lapidas=1`, la fila
sembrada enterrada de verdad, y el escenario cae en su primer paso. La guarda
está viva; sólo que quien la mata es `it refuses as an empty batch`, no
`nothing is written`.

### Major 2 — el "dos hashes, no uno" que la prosa de A1/A2 declara como su guarda no lo pinchan ni A1 ni A2

`unidad-4-una-correccion-deja-historial.feature` dedica un párrafo entero a
ello, y `db/concesiones_versionadas.py` lo escribe como imperativo junto al código:

> LOS DOS HASHES. Quitar `fila_hash` de aquí es la mutación que esta unidad
> exige ver en rojo.

**Mutación** (`src/boe_agent/db/concesiones_versionadas.py`), la comparación se queda con un hash:

```python
                if (
                    content_hash == concesion.content_hash
                ):
```

**Salida contra la unidad 4:**

```
................                                                         [100%]
16 passed in 2.86s
```

Es coherente con la construcción de los dos escenarios: A1 corrige el **crudo**
(cambia `content_hash`) y A2 no cambia nada, así que ninguno de los dos entra
por el camino "mismo crudo, distinto parseo" que es el único que `fila_hash`
protege. La propiedad **sí está cubierta en la suite** —contra el árbol entero
la misma mutación tumba tres tests:

```
FAILED tests/test_l1.py::TestLosCincoEstados::test_el_mismo_crudo_con_otro_fila_hash_es_reparseada
FAILED tests/test_l1.py::TestReparseadaNoSeConfundeConCorregida::test_mismo_crudo_y_otro_fila_hash_da_reparseada_y_no_corregida
FAILED tests/test_l1.py::TestReparseadaNoSeConfundeConCorregida::test_los_dos_caminos_dejan_dos_versiones_del_mismo_id
3 failed, 860 passed, 8 deselected, 1 xfailed
```

— pero **no en la puerta de aceptación**, que es donde su propia prosa la sitúa.
O se añade un tercer escenario ("a parser fix reparses the same raw record", que
además pondría a trabajar el contador `reparseadas`, hoy sólo comprobado a
cero), o se quita el párrafo, porque hoy promete una vigilancia que estos dos
escenarios no ejercen.

### Major 3 — D2: "naming the unmatched text" no comprueba que se nombre el texto

`tests/test_bdd_unidad_4.py:555`:

```python
assert "instrumento" in resultado.detalle
```

`detalle` vale `"instrumento='UN INSTRUMENTO QUE NO EXISTE...'"`. La aserción se
cumple con la palabra `instrumento` sola.

**Mutación** (`src/boe_agent/parseo/concesiones.py`): el `detalle` deja de
nombrar el texto sin pareja.

```python
        return RegistroEnCuarentena(
            INVARIANTE_INSTRUMENTO,
            "instrumento",  # MUTACION: ya no nombra el texto
            None,
        )
```

**Salida:** `16 passed in 2.75s`.

El listón de la unidad 2 para esto mismo es explícitamente más alto —
`tests/test_bdd_unidad_2.py:491`: `assert str(tiene) in str(error) and
str(declarado) in str(error)`. **Arreglo:** `assert registro["instrumento"] in
resultado.detalle`.

El resto del escenario sí muerde: devolver `Concesion` con `instrumento=None` en
vez de cuarentenar lo pone rojo en
`assert isinstance(resultado, RegistroEnCuarentena)`, y etiquetar el rechazo
como `INVARIANTE_TIPO` cae con
`assert 'tipo_invalido' == 'instrumento_desconocido'`.

### Minor 1 — D1 sólo ejercita la mitad "case" de la normalización, y su prosa se equivoca sobre el fixture

El `.feature` dice que la taxonomía tiene *"uppercase 'Y', no trailing space"*.
Medido sobre `tests/fixtures/`:

```
fuente    (289 registros): 'SUBVENCIÓN y ENTREGA DINERARIA SIN CONTRAPRESTACIÓN '
taxonomía (id=1):          'SUBVENCIÓN Y ENTREGA DINERARIA SIN CONTRAPRESTACIÓN '
```

Las **dos** llevan espacio final. La única diferencia real es la `y`/`Y`. Lo
demás de la prosa está medido y es exacto: un `==` literal empareja **2 de 291**
(los dos `GARANTÍA`), e `importe == ayudaEquivalente` en **600 de 600**.

Consecuencia: de las dos mitades de `_normalizar_instrumento`, sólo `casefold()`
está bajo vigilancia.

- quitar `casefold()` (dejando el colapso de espacios) → **rojo correcto**:
  `Left contains 289 more items, first extra item: RegistroEnCuarentena(invariante='instrumento_desconocido', ...)`
- quitar el colapso de espacios (dejando `casefold()`) → también rojo, **pero
  por el motivo equivocado**: la copia deliberada de la normalización que vive
  en el paso (`_normalizar_para_indice`, línea 129) se desincroniza y revienta
  con `KeyError: 'subvención y entrega dineraria sin contraprestación'` en el
  *segundo* `Then`. El primero pasa: el parseo de los 291 sigue saliendo bien.

No es un fallo de la propiedad —hoy no hay dato que la ejercite— pero sí de la
prosa y del mensaje. Si se quiere cubrir de verdad, el sitio es un ejemplo
sintético en un outline, no el fixture.

### Minor 2 — A1: "the other 290 records keep exactly one version each" cuenta filas, no vigencia

`_el_resto_no_se_mueve` hace `SELECT id, COUNT(*) ... GROUP BY id`. Una mutación
que entierre a los 290 sin cambios (el paso de lápidas mirando `plan` en vez de
`vistos`) **deja el conteo por `id` en 1** y ese paso pasaría. Lo caza el paso
siguiente, por `lapidas`:

```
E   AssertionError: assert 290 == 0
     +  where 290 = ResultadoVentana(..., sin_cambios=290, corregidas=1, reparseadas=0, lapidas=290, cuarentenados=0).lapidas
```

Queda cubierto, pero por el contador y no por la aserción que dice mirarlo.
Añadir `valid_to IS NULL` al `GROUP BY` lo ataría donde toca.

### Minor 3 — A2 no comprueba el "cero SQL beyond the read" que su prosa invoca

El `.feature` cierra con *"zero SQL beyond the read, per Global Constraint 5"*.
`_el_reparto_cuadra` sólo mira contadores. Es una afirmación sin aserción en
este escenario (sí hay espías de SQL en `tests/test_l1.py` y
`tests/test_proyeccion.py`).

---

## Lo que sí quedó demostrado, con su salida

Para que no se lea sólo la lista de agujeros. Estas mutaciones caen en rojo por
la aserción correcta y con mensaje utilizable:

- **A1, historial real** — `cierre` pasa a `DELETE`:
  `tests/test_bdd_unidad_4.py:256: in _dos_versiones_del_corregido` /
  `AssertionError: [(None,)] / assert 1 == 2`. La versión vieja tiene que
  **sobrevivir cerrada**, no desaparecer.
- **A1/A2, el atajo `sin_cambios`** — al quitarlo: A1 cae en
  `assert {2} == {1}` (los otros 290 ganan versión) y A2 en
  `assert {2} == {1}`. Es el contrapeso que el `.feature` promete, y funciona.
- **A1, corregida ≠ reparseada** — intercambiando los dos estados:
  `assert 0 == 1 ... corregidas=0, reparseadas=1`.
- **A1/A2, el contador `sin_cambios`** — sin incrementarlo:
  `assert 0 == 290` y `assert 0 == 291`.
- **B6** — `import httpx` en `proyeccion.py`: `assert ['httpx'] == []`.
  `from boe_agent.red import http`: `assert ['http'] == []`. Las dos formas que la
  regresión C-1 dejaba pasar están atadas.
- **B7, mitad sin red** — `socket.socket()` en el conductor:
  `AssertionError: se ha intentado tocar la red durante un reproceso que se
  supone que no la necesita`, con la traza señalando la línea culpable.
- **B7, la cuarentena no se cierra** — `marcar_resuelta` a `pass`:
  `Left contains 289 more items, first extra item: FilaCuarentena(...)`.
- **C1** — sin la guarda: `assert isinstance(None, <class LoteVacio>)`, y el
  `ResultadoVentana` del mensaje enseña `lapidas=1` cuando además se deja caer
  al paso de lápidas: el daño descrito en el encabezado, reproducido.
- **C2, el contrapeso** — guarda incondicional:
  `assert 'error' not in {...LoteVacio(...)}`. Una guarda que rechace *todo*
  lote vacío no pasa.
- **D1** — sin `casefold()`: 289 cuarentenados, con el texto crudo en el
  mensaje.
- **D5, la trampa medida** — `>` a `>=`: `assert True is False` en el ejemplo
  `200/200`, y de propina caen A1, A2, B7 y C1 con
  `FilaIncoherente: ... incumple la restricción concesion_bandera_coherente`.
  La afirmación del `.feature` de que con `>=` "el día entero no cargaría" está
  medida, no supuesta.
- **D3/D4** — `>` a `<`: `assert False is True` y `assert True is False`.

---

## ¿Quedan demostrados los dos criterios de aceptación?

`IMPLEMENTATION-ORDER.md` §4: *"quarantined records reprocess from L0 with no
network calls; version history records a simulated correction."*

**"version history records a simulated correction" — SÍ.** A1 lo demuestra de
verdad: la versión vieja tiene que quedar cerrada y la nueva vigente (muere con
`DELETE` en vez de `UPDATE`), los otros 290 no se mueven, y el reparto cuadra en
`corregidas`/`sin_cambios`. A2 es un contrapeso real. Los huecos (el `fila_hash`
sin pinchar, el conteo por `id` en vez de por vigencia, el "cero SQL" sin
aserción) son de cobertura, no de sustancia: el criterio, leído literalmente,
está demostrado.

**"quarantined records reprocess from L0 with no network calls" — SÓLO LA MITAD.**

- *"with no network calls"*: demostrado, con una fuga. El andamio caza 4 de 5
  formas de llamar a la red desde el conductor; se escapa cualquier nombre
  ligado al constructor de socket en tiempo de import (`from socket import
  socket`). Es un arreglo de una línea en el rig.
- *"quarantined records reprocess"*: **no demostrado**. El escenario acepta como
  prueba el propio informe del conductor. Un `reprocesar_cuarentena` que no
  reproyecta nada, no escribe nada en `concesion` y se limita a marcar las 289
  filas resueltas deja los 16 escenarios en verde mientras la tabla queda con 2
  registros en lugar de 291.

Con las dos líneas del arreglo mínimo (leer `concesiones_versionadas.vigentes` en B7, y parchear la
clase `socket.socket` además del módulo) el criterio quedaría cerrado de verdad.
Hasta entonces, el documento al que alguien acuda dentro de un año para saber si
la unidad 4 funciona **contesta que sí a una pregunta que no ha hecho**.
~~~~~
