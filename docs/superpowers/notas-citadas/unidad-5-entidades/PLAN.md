# Cited excerpts — `unidad-5-entidades/PLAN.md`

Source: `.superpowers/sdd/unidad-5-entidades/PLAN.md`, ignored by git, last modified 2026-09-16.
Copied 2026-10-16: **the whole file**. Why these copies
exist, and how far to trust them: [`../README.md`](../README.md).

## The whole file

Cited by: `PROGRESS.md:2168`, `docs/superpowers/specs/estado-actual.md:310`, `docs/superpowers/specs/ingestion/00-decisions.md:17`, `docs/superpowers/specs/ingestion/00-decisions.md:34`, `docs/superpowers/specs/ingestion/05-scope-rules.md:10`, `docs/superpowers/specs/ingestion/05-scope-rules.md:94`, `docs/superpowers/specs/ingestion/08-measurements.md:59`, `docs/superpowers/specs/ingestion/08-measurements.md:157`, `docs/superpowers/specs/ingestion/IMPLEMENTATION-ORDER.md:55`, `docs/superpowers/specs/pendientes.md:80`, `docs/superpowers/specs/postproceso/01-derivadas.md:8`, `docs/superpowers/specs/postproceso/02-busqueda.md:112`, `docs/superpowers/specs/postproceso/02-busqueda.md:117`, `docs/superpowers/specs/postproceso/IMPLEMENTATION-ORDER.md:15`, `docs/superpowers/specs/storage/00-decisions.md:12`, `docs/superpowers/specs/storage/01-model.md:43`, `docs/superpowers/specs/storage/03-entidades.md:34`, `docs/superpowers/specs/storage/03-entidades.md:231`, `docs/superpowers/specs/storage/03-entidades.md:244`, `docs/superpowers/specs/storage/03-entidades.md:290`, `docs/superpowers/specs/storage/IMPLEMENTATION-ORDER.md:32`, `migraciones/0008_entidades.sql:11`, `migraciones/0008_entidades.sql:70`, `migraciones/0008_entidades.sql:268`, `migraciones/0008_entidades.sql:305`, `migraciones/0008_entidades.sql:346`, `migraciones/0008_entidades.sql:591`, `migraciones/0008_entidades.sql:598`, `migraciones/0008_entidades.sql:858`, `tests/db/test_entidades.py:12`, `tests/db/test_entidades.py:362`, `tests/db/test_entidades.py:549`, `tests/db/test_entidades.py:1042`, `tests/db/test_entidades.py:1549`, `tests/db/test_entidades.py:2093`, `tests/db/test_entidades_esquema.py:15`, `tests/db/test_entidades_esquema.py:144`, `tests/db/test_entidades_esquema.py:864`, `tests/db/test_entidades_esquema.py:1122`, `tests/dominio/test_nif.py:6`, `tests/dominio/test_nif.py:227`, `tests/fixtures/README.md:314`, `tests/fixtures/README.md:329`, `tests/fixtures/README.md:447`, `tests/fixtures/capturar_unidad_5.py:378`, `tests/fixtures/guarda_persona_fisica.py:140`, `tests/fixtures/test_poblaciones.py:719`.

Source lines 1–341:

~~~~~text
# Unidad 5 — la dimensión de entidades

`docs/superpowers/specs/ingestion/IMPLEMENTATION-ORDER.md` §5. **Hecho cuando:**
`Q2866001G` resuelve a una sola entidad a través de sus 42 grafías, y la cuota de
no atribuidos es computable.

Contexto vinculante: `_constraints.md` (restricciones globales), `_costuras.md`
(mapa de costuras, medido sobre el código), `_medido.md` (mediciones sobre la
fuente en vivo y sobre el fixture).

**Línea base medida, no recordada:** `uv run pytest` → `895 passed, 8 deselected,
1 xfailed`; `uv run pytest -m red` → `8 passed, 896 deselected`. Tomada en la
rama `construccion/unidad-5` antes de la primera tarea.

---

## El riesgo específico de esta unidad

Dos de los tres criterios de «hecho cuando» **no tienen ni una sola instancia
natural** en el único fixture que el proyecto posee:

| criterio | población disponible en `concesiones_2026-09-03.json` |
|---|---|
| cuota de no atribuidos | **0** registros sin NIF extraíble, sobre 291 organizaciones |
| bandera de UTE | **0** NIF con prefijo `U`, sobre 291 organizaciones |
| `Q2866001G` bajo 42 grafías | 4 registros, **1** grafía |

El defecto de la casa — veintiún instancias — es exactamente esto: una guarda
satisfecha mientras la propiedad que protege se incumple. Un test que afirme «la
cuota de no atribuidos es 0%» sobre esta población pasa para siempre y no vigila
nada. **Toda tarea que toque uno de estos tres criterios debe decir, en su
informe, de dónde sale la población que lo ejercita y cómo se ha comprobado que
esa población puede hacer fallar el test.**

**La fixture comiteada no se toca.** `tests/fixtures/concesiones_2026-09-03.json`
sostiene las cifras de aceptación de las unidades 2, 3 y 4 (600 totales, 291
organizaciones, 309 descartes, los hashes de contenido). Añadirle un registro
sintético rompería todas. Las poblaciones nuevas van en ficheros nuevos.

---

## Decisiones tomadas, con su evidencia

### D1 — `entidad` es derivada y recomputable, no versionada

`postproceso/01-derivadas.md`: *«All derived columns are rebuildable from L1 with
no network traffic. A mapping change is a re-run, not a re-ingest.»*

Las taxonomías (`0002`) están versionadas porque reflejan una tabla **de la
fuente** que puede cambiar bajo nuestros pies; `concesion` lo está porque BDNS
corrige registros. `entidad` no refleja nada externo: es un `GROUP BY` sobre
`concesion`. Su historia ya está en la historia de `concesion`, y versionarla la
guardaría dos veces — con la posibilidad de que las dos copias discrepen, que es
la forma en la que este proyecto genera Críticos.

**Tensión que hay que resolver explícitamente, no ignorar:** «nada se borra
nunca» protege observaciones de la fuente. Una dimensión recomputable parece
pedir `DELETE`/`TRUNCATE` al reconstruirse. La posición del plan:

- La reconstrucción es **upsert**, nunca `TRUNCATE`, nunca `DELETE`.
- Una entidad que deja de aparecer en el L1 vigente **conserva su fila** con sus
  contadores a cero. No se borra: una versión histórica de `concesion` todavía la
  referencia.
- `entidad_nombre` **nunca pierde una grafía ya observada**, aunque ninguna fila
  vigente la lleve. Es literalmente para lo que existe la tabla
  (`03-entidades.md`: *«retaining the variants lets a candidate-match table be
  built later without re-fetching»*).
- `veces` cuenta filas **vigentes** (`valid_to IS NULL`), para que sea consistente
  con cualquier total de dinero. Una grafía retenida cuya única fila fue
  superseded tiene `veces = 0` y sigue estando.
- El lote vacío/menguado se guarda como en `taxonomias` (`LoteVacio`/`LoteMenguado`,
  `taxonomias.py:75-178`). Una proyección que produce cero entidades sobre un L1
  que sí tiene filas es un error, no la orden de vaciar la dimensión.

### D2 — `tipo_entidad` NO se crea en esta unidad

`postproceso/IMPLEMENTATION-ORDER.md` P1 es el dueño del mapeo de prefijos y de la
lista curada de `Q`/`V`, «published as data». En el repositorio **no existe hoy
ningún directorio de datos** donde esa lista pudiera vivir, y ningún camino de
código de esta unidad podría rellenar la columna.

Es exactamente el argumento (a) con el que la unidad 4 se negó a crear
`finalidad` en `0007`: *una columna que ningún camino de código puede rellenar
nunca es la guarda satisfecha mientras la propiedad se incumple, en forma de
esquema* — el invariante de cobertura del 100% se cumpliría vacuamente (siempre
NULL) o fallaría siempre, y las dos maneras dejan de informar nada.

Refuerzo medido: sobre el día del fixture, `V` es 29/291 = 10,0% y **27 de esos 29
son A.I.E. de una sola película**, no los grupos municipales que describe
`03-entidades.md`. La premisa de la curación («`Q` y `V` son 29 de 726 registros y
las entidades de valor son pocas y estables») no sobrevive a la medición para `V`.
Congelar hoy la columna sería congelar una forma que P1 probablemente no querrá.

**Criterio para crearla:** cuando exista la lista curada como dato y un camino de
código que la aplique. No antes.

### D3 — `forma_juridica` y `es_ute` SÍ están en el alcance

Los dos son **objetivos** (`postproceso/01-derivadas.md`), salen del prefijo del
NIF publicado, se rellenan al 100% desde `nif`, y «UTE flag» está nombrado en el
enunciado de la unidad. `es_ute = (forma_juridica = 'U')` es derivación pura
dentro de la misma fila: hay precedente para las dos formas de hacerla
indiscrepable — un `CHECK` de coherencia (`concesion_bandera_coherente`,
`0007:207-208`) o una columna generada. El implementador elige y justifica.

### D4 — Sin `FOREIGN KEY` de `concesion.nif_beneficiario` a `entidad.nif`

`storage/01-model.md:13` la dibuja (`nif_beneficiario text -> entidad`). No se
crea, y el motivo es distinto del de `instrumentos` en `0007` (allí era
estructuralmente imposible: el destino es un índice único **parcial**, y
PostgreSQL no deja referenciar eso). Aquí sería posible y por eso hay que
argumentarlo:

Una FK invierte el orden de escritura. `concesiones_versionadas.guardar_concesiones` escribe
`concesion` sin saber nada de entidades; con la FK, L1 dejaría de ser escribible
hasta que una dimensión **derivada de L1** estuviera poblada. Eso acopla la unidad
4 a la 5 en la dirección equivocada y hace de una tabla derivada un requisito
previo de la tabla de la que deriva.

En su lugar, la referencia se documenta en la migración y **se vigila con un
test**: tras proyectar, todo `nif_beneficiario` no nulo de `concesion` vigente
tiene fila en `entidad`. Auditable, y sin invertir la dependencia.

> **Esto es una creencia del coordinador, no una medición.** Creo además que
> añadir la FK rompería los tests existentes que insertan filas de `concesion`
> directamente. **Compruébalo en el código antes de apoyarte en ello**, y si me
> equivoco, dilo en el informe. En la unidad 4 el coordinador afirmó cuatro cosas
> sin medirlas y se equivocó en las cuatro.

### D5 — Numeración de migraciones: la colisión se resuelve aquí

`_costuras.md` §8 encuentra **dos** items diferidos de la unidad 4 que ambos
apuntan a un futuro `0008`: el índice sobre `concesion (fecha_concesion)` y el
arreglo de `sin_observacion_vigente`. Resolución:

- `0008_entidades.sql` crea **solo** `entidad` y `entidad_nombre` y los índices que
  esas dos tablas necesiten.
- El índice sobre `concesion (fecha_concesion)` entra en `0008` **solo si** la
  proyección de esta unidad lo necesita y ese «necesita» está medido con `EXPLAIN`
  sobre datos reales. Si no, sigue diferido.
- El arreglo de `sin_observacion_vigente` **no** entra: es asunto de la unidad 4 y
  mezclarlo haría `0008` irrevisable. Va a `0009`, cuando alguien lo haga.

Recordatorio con dientes: el runner verifica el **checksum del fichero entero,
comentarios incluidos**. Una migración aplicada no se puede volver a editar nunca.
`0007` sigue **sin aplicar en ninguna base de datos**, y `0008` tampoco se
aplicará en esta unidad.

### D6 — Una sola definición de NIF, importada

Hoy la lógica de NIF existe una vez y solo una
(`parseo/concesiones.py:148-150,401-408`). Esta unidad la necesita también en la
proyección de entidades, y ahí es donde nacen las copias. Se consolida en un
módulo propio antes de que exista la segunda copia, siguiendo el patrón de
`mascara.py` — que existe precisamente porque el mismo predicado llegó a estar
escrito tres veces.

`tests/test_mascara.py` es el modelo de cómo se prueba una consolidación, y las
tres formas importan:

1. tabla de verdad sobre valores puros,
2. un test que **lee la migración** y compara sus patrones `CHECK` contra la
   constante del módulo,
3. **tests de identidad (`is`)** que prueban que cada importador comparte el mismo
   objeto función, no una copia con el mismo comportamiento.

La (3) no es ceremonia: *los tests de comportamiento no pueden detectar una
duplicación*, porque dos copias de la misma lógica se comportan igual hasta el día
exacto en que divergen, que es el día en que nace un Crítico.

### D7 — La guarda nueva que esta unidad tiene que llevar

Un NIF en forma de **DNI** o de **NIE** llegando a `entidad` es una persona física
identificada, y persistirla es exactamente lo que prohíbe la restricción del
propietario. Medido: 291/291 de las organizaciones del fixture traen CIF, cero DNI
y cero NIE. `extraer_nif` acepta hoy las tres formas a propósito (unidad 4), así
que la guarda va en la frontera de esta unidad, no en el extractor.

Tratamiento: como `PersonaFisicaEnL1` — se lanza en crudo, **nunca se pone en
cuarentena**, porque una fila de cuarentena también es persistencia. Y como en la
unidad 4, la guarda se duplica a propósito: un `CHECK` en la migración **y** su
espejo en Python, porque el valor del espejo está justamente en no fiarse de la
clasificación que trae el llamante.

---

## Preguntas que el plan no cierra — las cierra `_medido.md`

- **P1.** De dónde sale la población de 42 grafías de `Q2866001G` que exige el
  criterio de aceptación: ¿fixture capturada en vivo vía `nifCif`, test `@red`, o
  las dos cosas?
- **P2.** ¿Existen en BDNS organizaciones sin NIF extraíble? Si no se encuentra
  ninguna, la cuota de no atribuidos necesita población declarada sintética, en
  fichero nuevo, y el informe tiene que decir «no he encontrado ninguna», no «no
  existen».
- **P3.** ¿Reciben subvenciones las UTE de verdad? Misma disyuntiva que P2.
- **P4.** ¿`idPersona` agrupa ya las grafías? Si BDNS agrupa, es el contraste
  independiente contra el que comprobar nuestra propia extracción — que es la
  razón por la que la unidad 4 guardó `id_persona`.

---

---

## Decisiones del propietario, tomadas 2026-09-13

Las dos preguntas que el plan no podía cerrar solo. Las respondió el propietario
tras ver las mediciones de `_medido.md`. **No se reabren sin él.**

### O1 — Los registros sin NIF español se conservan, con su nombre

Pregunta: 198 de 29.413 organizaciones (0,673 %) no traen NIF español extraíble.
La mayoría son organizaciones extranjeras reales — una aerolínea sola acumula 114
concesiones — y **29 de ellas (0,099 %) son personas físicas que BDNS publica con
nombre y apellidos y SIN la máscara `*`**.

**Respuesta: se conservan tal cual, con el nombre, y se declara como excepción
acotada igual que se hizo con BOE.** Razón dada por el propietario, literal en lo
esencial: *esa es información que hay que seguir para saber dónde está el dinero y
quién o qué empresa lo recibió*.

**Esto no dobla el principio rector: lo aplica.** `05-scope-rules.md` dice
*«Mirror the source's own disclosure decision. Never store what the source chose
to withhold; never withhold what the source published under a statutory
transparency duty.»* BDNS **publicó** estos nombres. La regla del propietario
«ninguna persona física en BDNS» se escribió creyendo que el enmascarado capturaba
a todas, y la medición demuestra que no. Lo que hay que corregir es esa creencia,
no la conducta.

Consecuencias, y hay que implementarlas todas:

1. **`fuentes/bdns.py::es_persona_fisica` no cambia.** Hoy ya conserva estos
   registros. No hay arreglo de código en la unidad 2; hay una corrección de
   documentación, y es obligatoria: la afirmación de que la máscara de BDNS captura
   a toda persona física es **falsa y está medida como falsa**.
2. **Lo que sigue siendo absoluto: nunca desenmascarar, nunca reidentificar,
   nunca guardar lo que la fuente ocultó.** Un `beneficiario` con máscara inicial
   sigue sin llegar jamás a L1, y `PersonaFisicaEnL1` sigue siendo un aborto en
   crudo, nunca una cuarentena.
3. **La guarda de D7 se rebaja de aborto a cifra contada.** Un NIF con forma de
   DNI o NIE dejaría de ser «un bug nuestro» para ser «una persona física que la
   fuente publicó», que es justo lo que O1 dice conservar. Se **cuenta y se
   publica** como `sin_clasificar` y la cuota de cuarentena, no aborta la ventana.
   Medido: 0 DNI y 0 NIE sobre 29.215 NIF — *no he encontrado ninguno*, que no es
   lo mismo que *no existe ninguno*.

   > **Enmienda 2026-09-13, tarea de integración (I-6).** El texto de arriba dice
   > «un NIF con forma de DNI o NIE», y la población que el esquema separa de
   > verdad es el **superconjunto correcto**: añade `K`, `L` y `M`, los tres
   > prefijos que el RGAT (RD 1065/2007, arts. 19-20) reserva a personas físicas
   > y que la clase de caracteres de `CIF` (`[A-HJ-NP-SUVW]`, que incluye el
   > tramo `J-N`) acepta de buena fe. La población se escribe, y es computable,
   > como `nif IS NOT NULL AND forma_juridica IS NULL` — «tiene NIF y no es de
   > una persona jurídica» —, donde `forma_juridica` es NULL fuera de las
   > diecisiete letras de la Orden EHA/451/2008. El espíritu de O1.3 no cambia;
   > su enunciado se amplía a lo que se midió después. La enmienda no reabre la
   > decisión del propietario: la aplica a una población mayor que la que su
   > texto nombraba.
4. **Se mantiene la guarda de minimización de `05-scope-rules.md`**, palabra por
   palabra: se guarda el nombre **exactamente como se publicó y nada más**. Ni
   enriquecimiento, ni inferencia, ni cruce entre fuentes de una persona física.
   Y las claves siguen sin ser nunca un nombre.

### O2 — El cubo de no identificados es **uno por `idPersona`**, no uno sintético

Pregunta: `03-entidades.md` manda todos los registros sin clave a *una* entidad
sintética por fuente. Medido: en 2025-11-20 eso fundiría **31 entidades distintas
que la propia BDNS separa** por `idPersona`, 1:1.

**Respuesta: una entidad por `idPersona`.**

El propietario eligió esta opción sabiendo lo que cuesta, porque estaba dicho en
la pregunta: **`entidad` deja de estar keyed solo por NIF**, y eso enmienda la
decisión 2 de `ingestion/00-decisions.md`. La enmienda se registra en la spec; no
se deja implícita en el esquema.

Lo que **no** cambia, y hay que decirlo para que nadie lo confunda con una
apertura: **los nombres siguen sin ser jamás una clave.** La clave alternativa es
`idPersona`, que es un identificador **de la fuente**, no un parecido de texto. La
decisión 2 prohibía emparejar nombres, y eso sigue prohibido sin excepción.

Forma que esto impone al esquema (el diseño exacto es de la tarea del esquema, no
de este plan):

- `entidad` necesita una clave que admita las dos procedencias. Un `nif` como PK
  ya no vale, y **fabricar un NIF falso para el cubo es inaceptable**: sería un
  valor con forma de clave publicada que nadie publicó.
- `nif` e `id_persona` conviven en la fila. Para las entidades con NIF los dos son
  conocidos y están medidos **1:1 sobre 23.922 NIF, en los dos sentidos, con cero
  violaciones** — así que guardarlos juntos convierte la comprobación cruzada de
  D-5 en una propiedad del esquema en vez de un test aparte.
- `forma_juridica` es NULL cuando no hay NIF. No se inventa.
- La cuota de no atribuidos sigue siendo computable y se vuelve **más** informativa:
  es la parte del dinero cuya entidad no tiene NIF.

---

## Decisiones del coordinador tras `_medido.md`

- **D-2 → el criterio de «42 grafías» se reformula como propiedad, no como número.**
  Medido: `nifCif=Q2866001G` da **5.867 registros, 2022-01-01→2026-09-10, 133
  grafías distintas, un solo `idPersona`**; las «372 concesiones / 42 grafías» de
  la spec eran correctas *como figura de 2026-YTD* y hoy siguen dando 375 y
  exactamente 42. **42 es una propiedad de una ventana móvil, no de la entidad.**
  El criterio pasa a ser: *`Q2866001G` resuelve a exactamente una entidad a través
  de todas las grafías observadas, sean las que sean*. Ningún test afirma el
  número 42.
- **D-1 → refutada la premisa de la curación de `V`, y por eso D2 se sostiene.**
  420 NIF `V` distintos en 12 días, solo 16 repiten, y cada película estrena NIF:
  una lista curada nace caducada. Refuerza que `tipo_entidad` **no** se cree aquí.
- **D-5 → la comprobación NIF ↔ `idPersona` es advertencia de deriva, no aborto.**
  Misma conducta que el proyecto ya da a las cifras absolutas de la API en vivo.
  Un aborto haría que un campo sin contrato público pudiera tumbar una ventana.
- **D-6 → `forma_juridica` guarda la letra publicada y nada más.** `N`, `W`, `D` y
  `C` existen (26 de 29.215) y no tienen entrada en el mapeo de `03-entidades.md`;
  como el mapeo no se implementa aquí (D2), no hay nada que pueda romperse — pero
  el código que un día lo aplique **no puede lanzar `KeyError` ante un prefijo
  desconocido**, y eso queda escrito para P1.
- **D-7 → la bandera de UTE se ejercita con población real, no sintética.**
  `nifCif=U02560001` devuelve 180 concesiones reales. Las UTE son 5 de 29.413
  (0,017 %), 32× más raras que el 4/726 de `03-entidades.md`, y el 2,4 % de
  `05-scope-rules.md` es una cifra de adjudicatarios de BOE que no es trasladable.

---

## Tareas

*(Se fijan cuando `_medido.md` cierre P1–P4. Forma prevista: esquema ·
consolidación del NIF · proyección · cobertura · aceptación en Gherkin, con las
que no comparten fichero corriendo en paralelo sobre worktrees separados.)*

---

## El coordinador se equivocó

1. **Escribió `2026-11-20` donde la medición decía `2025-11-20`** (§O2 y el brief de
   la tarea 3), al transcribir el día denso de registros sin NIF. La implementadora
   de la tarea 3 lo midió en vez de creerlo: `2026-11-20` es futuro, devuelve cero y
   habría lanzado `VentanaVacia`. Corregido. Un error de transcripción, no de
   razonamiento — que es exactamente por lo que los briefs mandan medir lo que el
   coordinador afirma.
~~~~~
