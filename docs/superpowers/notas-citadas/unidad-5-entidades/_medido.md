# Cited excerpts — `unidad-5-entidades/_medido.md`

Source: `.superpowers/sdd/unidad-5-entidades/_medido.md`, ignored by git, last modified 2026-09-13.
Copied 2026-10-16: **only the passages tracked files cite**. Why these copies
exist, and how far to trust them: [`../README.md`](../README.md).

## «La muestra»

Cited by: `migraciones/0008_entidades.sql:12`, `migraciones/0008_entidades.sql:43`, `docs/superpowers/specs/hechos-medidos.md:29`, `tests/fixtures/README.md:318`.

Source lines 21–73:

~~~~~text
## La muestra

**Muestra agrupada (Q2–Q6, Q8):** 12 días, siempre **consulta día a día**
(`fechaDesde == fechaHasta`, vía `bdns.recorrer_dia`, que formatea la fecha en
un solo sitio). Ninguna consulta abarcó más de una fecha; el timeout de 300 s
que mató cinco veces un conteo anual filtrado no llegó a rozarse (día más
caro: 16,9 s para 54.392 registros).

| día | recibidos | personas físicas descartadas | **organizaciones** | sin NIF |
|---|---|---|---|---|
| 2026-09-03 | 668 | 314 | 354 | 0 |
| 2026-09-08 | 877 | 366 | 511 | 0 |
| 2026-08-19 | 3.219 | 2.229 | 990 | 2 |
| 2026-07-15 | 26.308 | 24.441 | 1.867 | 7 |
| 2026-06-10 | 14.443 | 10.899 | 3.544 | 24 |
| 2026-04-15 | 54.392 | 52.738 | 1.654 | 1 |
| 2026-02-11 | 7.176 | 6.491 | 685 | 0 |
| 2025-11-20 | 23.246 | 20.507 | 2.739 | 144 |
| 2025-07-15 | 26.144 | 24.123 | 2.021 | 3 |
| 2025-03-12 | 36.934 | 33.964 | 2.970 | 10 |
| 2024-10-16 | 9.918 | **0** | 9.918 | 5 |
| 2023-05-18 | 2.160 | **0** | 2.160 | 2 |
| **total** | **205.485** | **176.072** | **29.413** | **198** |

Las tres poblaciones que se nombran en todo el informe:

- **registros recibidos**: 205.485 — lo que la fuente entregó.
- **organizaciones**: 29.413 (14,3 % de los recibidos) — lo que sobrevive al
  filtro de persona física y **la única población que llega a L1**.
- **organizaciones con NIF extraíble**: 29.215.

El barrido se ejecutó **dos veces** (por un error mío al importar el script;
ver «Lo que salió mal» al final) con ~20 minutos de diferencia, y las doce filas
salieron **idénticas** en las cuatro columnas. No es una prueba de estabilidad
de la fuente, pero sí descarta que estas cifras sean un artefacto de una
respuesta concreta.

**Deriva del día de la fixture, tercer punto de la serie.** 2026-09-03 valía 527
registros el 2026-09-11, 600 el 2026-09-12 y **668 hoy**; las organizaciones han
pasado de 291 a **354**. La fixture comiteada es un corte del 2026-09-12 y ya no
describe el día. Cualquier criterio de la unidad 5 expresado como cifra absoluta
sobre ese día caduca sola.

**Los dos días sin ninguna persona física (2024-10-16, 2023-05-18) no son una
anomalía del filtro.** Se comprobó: en esos dos días *todas* las
organizaciones supervivientes traen CIF (cero DNI, cero NIE) y sólo 7 registros
entre los dos carecen de NIF. Si BDNS hubiera enmascarado a las personas con
otro carácter en 2023-2024, habrían aparecido como registros sin NIF y con
nombre de persona; aparecen 7, y ninguno lo es. La explicación que encaja con lo
que ya sabe el repositorio es el volumen: BDNS hacía ~1,2 M registros/año antes
de 2025 frente a 19,7 M en 2025, y las convocatorias masivas a particulares
(`finalidad=15`) son un fenómeno de 2025 en adelante. **Afirmo «no he encontrado
personas físicas enmascaradas en esos dos días»**, no «no las hay».
~~~~~

## «Hallazgo fuera de guion»

Cited by: `tests/fixtures/README.md:408`, `tests/fixtures/README.md:465`, `tests/fixtures/guarda_persona_fisica.py:88`, `tests/fixtures/guarda_persona_fisica.py:297`.

Source lines 77–124:

~~~~~text
## HALLAZGO FUERA DE GUION — personas físicas que el filtro de alcance no ve

**Esto no lo preguntaba ninguna de las ocho preguntas y es lo más grave que ha
salido.**

De los 198 registros de organización sin NIF, **29 son personas físicas
extranjeras que BDNS publica con nombre y apellidos completos y SIN la máscara
`*`**. Cinco formas distintas de identificador, todas extranjeras:

| forma del identificador | registros | día |
|---|---|---|
| *codice fiscale* italiano (16 alfanuméricos) | 4 | 2026-06-10 |
| id numérico de 9 dígitos | 4 | 2026-06-10 |
| id numérico de 10 dígitos | 7 | 2026-06-10 |
| id georgiano (2 díg + 2 letras + 5 díg) | 5 | 2026-06-10 |
| id numérico de 10 dígitos con ceros a la izquierda | 9 | 2025-03-12 |

La forma del `beneficiario` es inconfundible: identificador extranjero, y
después `APELLIDO NOMBRE APELLIDO` — el apellido repetido, que es como BDNS
compone estos nombres. **No se reproduce ninguno aquí ni en los ficheros de
salida**: Global Constraint 1 prohíbe persistirlos en cualquier capa y un
fichero bajo `.superpowers/` es persistencia. `barrido_agregados.json` los lleva
redactados, sustituidos por un descriptor de forma; se conserva recuento, día y
forma del identificador, que es lo que la medición necesita.

**Por qué importa, dicho como lo diría el defecto de la casa:** el filtro de
alcance (`bdns.es_persona_fisica`) está satisfecho — ninguno de estos registros
empieza por `*`, así que para el código **son organizaciones** — mientras la
propiedad que protege (*ninguna persona física se persiste en ninguna capa*) se
incumple. Hoy, en producción, estos 29 registros entran en L0, salen del parser
como `Concesion` válida con `nif_beneficiario = None` y `beneficiario_raw` con
el nombre completo de la persona, y se escriben.

Y la verificación que respalda la regla en `05-scope-rules.md` no lo cubre.
Dice: *«across 2,622 records from six days, zero masked records had an
organisation-like name»*. Eso prueba **enmascarado ⇒ persona física**. La regla
que el código necesita es la contraria — **no enmascarado ⇒ organización** — y
esa nunca se midió. Es la misma forma de defecto, esta vez en la evidencia de
una decisión.

Denominadores, para no exagerarlo ni minimizarlo: **29 de 29.413 organizaciones
(0,099 %)**, **29 de 205.485 registros recibidos (0,014 %)**, concentrados en
2 de 12 días y, por lo que se ve, en programas de cooperación y de movilidad
internacional. Es minúsculo en volumen y categórico en naturaleza: la
restricción no admite cuota.

Afirmo: **he encontrado 29**. No afirmo que sean los únicos, ni que las cinco
formas sean todas las formas.
~~~~~

## Q1

Cited by: `migraciones/0008_entidades.sql:12`, `migraciones/0008_entidades.sql:910`.

Source lines 128–225:

~~~~~text
## Q1 — Cruz Roja, el criterio de aceptación

**Prueba diferencial de `nifCif` primero** (invariante 2: nada es un filtro
hasta que una prueba diferencial lo demuestre), sobre `concesiones/busqueda`:

| consulta | `totalElements` |
|---|---|
| sin filtro | **29.605.348** |
| `nifCif=Q2866001G` | **5.867** |
| `nifCif=ZZZZZZZZZ` (bogus, misma longitud) | **0** |
| `nifCif=Q0000000X` (CIF bien formado, inexistente) | **0** |
| `ZZZnifCif=Q2866001G` (nombre de parámetro bogus) | **29.605.348** |

`nifCif` filtra: valor bogus → 0, valor válido → estrictamente menos que sin
filtro, y un nombre de parámetro mal escrito devuelve la tabla entera, que es
justo el modo de fallo que la prueba existe para detectar. **Confirmado.**

**URL exacta de la página 0** (la que compuso httpx, leída de la petición que
salió, no reensamblada):

```
https://www.infosubvenciones.es/bdnstrans/api/concesiones/busqueda?page=0&pageSize=1000&nifCif=Q2866001G
```

Paginadas las 6 páginas (`pageSize=1000`), recibidos 5.867 de 5.867 declarados,
**0 descartados como persona física**:

| | |
|---|---|
| registros | **5.867** |
| span de fechas (`fechaConcesion`) | **2022-01-01 → 2026-09-10** |
| por año | 2022: 1.357 · 2023: 1.345 · 2024: 1.500 · 2025: 1.290 · 2026: 375 |
| **grafías distintas de `beneficiario`** | **133** |
| `idPersona` distintos | **1** (`5959420`) |
| primer token distinto | **1** (`Q2866001G`, en los 5.867) |

**`nifCif` NO está acotado al año en curso.** Devuelve todo el histórico; la
nota «2026 YTD» de `08-measurements.md` describe el contexto en que se tomó la
cifra, no el comportamiento del endpoint.

**Corrijo y a la vez confirmo la cifra del spec.** Acotando con fechas — y
`nifCif` y `fechaDesde/fechaHasta` **sí se combinan**:

| ventana | registros | grafías |
|---|---|---|
| `fechaDesde=01/01/2026&fechaHasta=13/09/2026` | **375** | **42** |
| `fechaDesde=01/01/2025&fechaHasta=31/12/2025` | **1.290** | **100** |
| sin fechas (corpus entero) | **5.867** | **133** |

O sea: **«372 concesiones, 42 grafías» era una cifra de 2026 YTD y era
correcta** — hoy son 375 y siguen siendo exactamente 42. Pero **no es la cifra
del corpus**, que es 5.867 / 133. Los 372 ya se han movido a 375 en dos días.

> **Consecuencia directa para el criterio «hecho cuando».**
> `ingestion/IMPLEMENTATION-ORDER.md` §5 y `storage/IMPLEMENTATION-ORDER.md` §S4
> dicen *«`Q2866001G` resolves to one entity across all 42 name variants»*. El 42
> es una propiedad de una ventana temporal móvil, no de la entidad. Un test que
> afirme «42» contra la fuente en vivo se pondrá rojo solo, sin que nada se
> rompa; uno que afirme «42» contra una fixture estará comprobando el tamaño de
> la fixture. La propiedad falsificable es **«todas las grafías observadas de
> `Q2866001G` colapsan en exactamente una fila de `entidad`, y `entidad_nombre`
> retiene N filas con N = número de grafías observadas»** — sin número mágico.

**Las 133 grafías, verbatim, están en `q1_cruzroja.json`** (`grafias`, con su
recuento). Las 10 más frecuentes:

| veces | grafía |
|---|---|
| 4.337 | `Q2866001G CRUZ ROJA ESPAÑOLA` |
| 191 | `Q2866001G CRUZ ROJA` |
| 113 | `Q2866001G CREU ROJA ESPANYOLA` |
| 89 | `Q2866001G CREU ROJA` |
| 81 | `Q2866001G CRUZ ROJA ESPA¿OLA` |
| 49 | `Q2866001G CRUZ ROJA ESPAÃ¿OLA` |
| 43 | `Q2866001G CRUZ ROJA ESPAÐOLA` |
| 35 | `Q2866001G CRUZ ROJA ESPAÑOLA - ASAMBLEA LOCAL` |
| 34 | `Q2866001G CRUZ ROJA ESPAÑOLA EN CASTILLA Y LEÓN` |
| 32 | `Q2866001G CRUZ ROJA ESPAÑOLACUENCA` |

**Mojibake: cinco familias, no tres.** Con el punto de código exacto, porque el
terminal miente sobre estos:

| grafía (resto tras el NIF) | veces | corrupción |
|---|---|---|
| `CRUZ ROJA ESPA¿OLA` | 81 | `U+00BF` en lugar de `Ñ` |
| `CRUZ ROJA ESPAÃ¿OLA` | 49 | `U+00C3 U+00BF` |
| `CRUZ ROJA ESPAÐOLA` | 43 | `U+00D0` |
| `CRUZ ROJA ESPAÃ‘OLA COMITÃ‰ PROVINCIAL … VALENCIA` | 9 | `U+00C3 U+2018` y `U+00C3 U+2030` |
| `CRUZ ROJA ESPAÃ?OLA` | 4 | `U+00C3` + `?` |

Las cuatro lenguas del spec están (`CREU ROJA`, `CRUZ VERMELLA`, `MUNGIALDEKO
GURUTZE GORRIA`, castellano). **No he encontrado** la grafía `ESPA&XD1OLA` que
cita `05-scope-rules.md`; no digo que no exista, digo que no está en estos
5.867 registros.

**De dónde sale la población que ejercita este criterio:** de aquí. Es real,
reproducible con una URL de una línea, y tiene 133 grafías, 1 `idPersona` y 1
NIF. No hace falta nada sintético.
~~~~~

## Q3

Cited by: `tests/dominio/test_nif.py:157`, `tests/dominio/test_nif.py:203`, `tests/fixtures/README.md:249`.

Source lines 297–345:

~~~~~text
## Q3 — ¿reciben subvenciones las UTEs?

**Sí, y son mucho más raras de lo que dicen los dos specs.**

**5 registros con NIF de prefijo `U` sobre 29.413 organizaciones = 0,017 %**;
5 NIFs distintos, cada uno con un solo registro en la muestra, y **ninguno
aparece en más de uno de los 12 días**. Importe total 63.278,10 € sobre los
1.050.988.328,33 € de la muestra (0,006 %).

| NIF | día | `beneficiario` | ayudaEquivalente |
|---|---|---|---|
| `U40262008` | 2023-05-18 | `U40262008 UTE DREAMFIT EXPINMOBEL` | 38.561,47 |
| `U88643895` | 2025-11-20 | `U88643895 FCC AQUALIA SA Y BARAHONA OBRAS Y SERVIC` | 11.153,24 |
| `U73205494` | 2025-11-20 | `U73205494 VALORIZA AGUA S.L.-TALLERES Y GRUAS GONZ` | 6.358,37 |
| `U97559207` | 2025-11-20 | `U97559207 VALORIZA SERVICIOS MEDIOAMBIENTALES, S.A` | 5.118,32 |
| `U02560001` | 2025-11-20 | `U02560001 ESCRIBANO CABAÑERO SL TEULADA CITRICS SL` | 2.086,70 |

**Contra las dos afirmaciones de los specs:**

- `03-entidades.md`: *«`U` | 4 | UTEs»* sobre 726 beneficiarios organización =
  0,55 %. Medido aquí: **0,017 %**, 32 veces menos. La tabla de 726 registros no
  dice de qué días salió; con 5 apariciones en 29.413 organizaciones, sacar 4 de
  726 exigiría una muestra muy sesgada hacia días con UTEs. **Corregido.**
- `05-scope-rules.md`: *«2,4 % of sampled awardees»*. Ese 2,4 % es de
  **adjudicatarios de contrato (BOE)**, no de beneficiarios de subvención, y
  `08-measurements.md` lo respalda con `U 4` sobre 176 anuncios de BOE 5A. La
  cifra **no es transferible a BDNS** y aquí no se confirma ni se refuta: mide
  otra población. Merece que el spec lo diga, porque hoy la frase está en el
  fichero de reglas de alcance sin decir de qué fuente habla.

**De dónde sale la población que ejercita la bandera de UTE — sin nada
sintético.** Un día no basta (el día de la fixture tiene cero y el mejor de mis
doce tiene cuatro). Pero `nifCif` sí, y ya está probado como filtro:

| consulta | registros (todo el histórico) |
|---|---|
| `nifCif=U02560001` | **180** |
| `nifCif=U88643895` | **13** |
| `nifCif=U73205494` | **11** |
| `nifCif=U97559207` | **10** |
| `nifCif=U40262008` | **6** |

**`U02560001` es el `Q2866001G` de las UTEs**: 180 concesiones reales,
reproducibles con una URL, para una entidad cuyo `forma_juridica` es `U` y cuyo
`es_ute` tiene que salir `true`. Recomendación: capturar esa consulta como
fixture igual que se capturó el día 2026-09-03, y que el escenario de UTE se
apoye en ella. **Nada sintético hace falta, y una declaración sintética sería
peor**: fabricaría el prefijo que la fuente da, que es exactamente el único dato
que la bandera lee.
~~~~~

## Q4, with «Advertencia contra el uso perezoso» (its last paragraph)

Cited by: `migraciones/0008_entidades.sql:12`, `migraciones/0008_entidades.sql:41`, `migraciones/0008_entidades.sql:208`.

Source lines 349–387:

~~~~~text
## Q4 — NIF ↔ `idPersona`

**Es 1:1, exacto, en los dos sentidos, sobre toda la muestra agrupada.**

Sobre las 29.215 organizaciones con NIF de los 12 días, **23.922 NIFs
distintos**:

- NIFs con más de un `idPersona`: **0 de 23.922**.
- `idPersona` con más de un NIF: **0 de 23.922**.

Y la dirección interesante, que es la que pide la pregunta:

| grafías distintas | nº de NIFs | nº de `idPersona` |
|---|---|---|
| 1 | 23.249 | 23.249 |
| 2 | 635 | 635 |
| 3 | 32 | 32 |
| 4 | 3 | 3 |
| 5 | 2 | 2 |
| 11 | 1 | 1 |

Las dos distribuciones son **idénticas**, y con 1:1 en ambos sentidos eso
significa que **`idPersona` y el NIF extraído inducen exactamente la misma
partición de los registros**. **673 de 23.922 NIFs (2,8 %) llevan más de una
grafía**, y en todos los casos BDNS ya las había agrupado bajo un solo
`idPersona`. El NIF de 11 grafías es `Q2866001G`, que en estos 12 días aparece
29 veces con 11 grafías distintas.

Esto es exactamente el contraste que la unidad 4 conservó `id_persona` para
poder hacer, y **da un test cruzado no vacuo y sin número mágico**: *para toda
concesión con `nif_beneficiario` no nulo, el mapa `nif_beneficiario →
id_persona` es una función inyectiva y su inversa también*. Sobre 23.922
entidades, y se pone rojo en cuanto la extracción de NIF junta dos entidades o
parte una. Ver D-5.

Una advertencia contra el uso perezoso: esto **no** dice que `idPersona` pueda
sustituir al NIF como clave. `idPersona` también existe para los 198 sin NIF
(Q2), donde no hay NIF que comparar, y es un id interno de BDNS sin contrato
público. Sirve como **verificación**, no como clave.
~~~~~

## «Decisiones que esta unidad no puede tomar sola» — the open questions D-1 to D-7

Cited by, as D-1 open: `docs/superpowers/specs/pendientes.md:85`, `docs/superpowers/specs/postproceso/IMPLEMENTATION-ORDER.md:15`, `docs/superpowers/specs/postproceso/IMPLEMENTATION-ORDER.md:25`, `docs/superpowers/specs/postproceso/IMPLEMENTATION-ORDER.md:38`, `docs/superpowers/specs/postproceso/IMPLEMENTATION-ORDER.md:51`, `docs/superpowers/specs/postproceso/01-derivadas.md:8`, `docs/superpowers/specs/postproceso/01-derivadas.md:107`, `docs/superpowers/specs/postproceso/02-busqueda.md:117`, `docs/superpowers/specs/storage/00-decisions.md:12`, `docs/superpowers/specs/storage/03-entidades.md:149`, `docs/superpowers/specs/storage/03-entidades.md:231`, `docs/superpowers/specs/2026-09-22-unidad-p1-tipo-entidad-design.md:8`, `migraciones/0016_tipo_entidad.sql:66`, `src/boe_agent/datos/tipo_entidad_prefijos.csv:15`; as D-6 `docs/superpowers/specs/ingestion/08-measurements.md:157`; as D-7 open `docs/superpowers/specs/storage/03-entidades.md:293`. These cite `PLAN.md`, but the plan holds the coordinator's answers (D-1, D-2, D-5, D-6, D-7) and the owner's (O1 for D-3, O2 for D-4); the questions, and D-1's four options, are here.

Source lines 669–744:

~~~~~text
# Decisiones que esta unidad no puede tomar sola

**D-1. `V` no se puede curar. ¿Qué se hace con `tipo_entidad` para `V`?**
420 NIFs distintos en 12 días, 16 repiten, el 71 % del dinero está en A.I.E. de
una sola película que estrenan NIF cada vez, y `V` es el cajón «otros» de la
propia AEAT. La premisa de `03-entidades.md` («pocas y estables») está refutada
con denominador. Las opciones son (a) `sin_clasificar` para todo `V` con la
cuota publicada — 3,4 % del dinero de la muestra, 16,7 % junto con `Q`; (b) no
derivar `tipo_entidad` para `V` y publicar sólo `forma_juridica`; (c) un
registro externo cruzado por NIF, que es una fuente nueva y otra unidad.
**Y la que hay que decidir explícitamente: (d) doblar la decisión 2 y permitir
emparejar el sufijo `A.I.E.`/`AIE` en `beneficiario` sólo para `V`.** A favor:
recuperaría el 71 % del dinero `V`, el sufijo es una forma societaria obligatoria
en la denominación social (no un nombre comercial), y el error sería acotado y
medible. En contra: es exactamente el campo que la decisión 2 prohíbe, por el
motivo exacto que Cruz Roja demuestra (133 grafías, mojibake incluido, del mismo
nombre); abrir la puerta para `A.I.E.` la deja abierta para `SAT`, `SGR`,
`GRUP MUNICIPAL` y lo siguiente; y un `A.I.E.` mal escrito o corrupto falla en
silencio, como todo lo de este campo. **Yo no la tomo. La dejo aquí con sus dos
lados.** Lo que no es admisible es colar (d) dentro de una recomendación técnica.

**D-2. El criterio «hecho cuando» de esta unidad menciona un número que caduca.**
«42 name variants» es una propiedad de la ventana 2026 YTD, no de `Q2866001G`:
hoy son 42 en 2026 YTD, 100 en 2025, 133 en el corpus, y los 372 registros ya
son 375. Hay que decidir si el criterio se reescribe sin número (*«todas las
grafías observadas colapsan en una fila de `entidad` y `entidad_nombre` retiene
tantas filas como grafías»*) o se congela contra una fixture con su fecha de
captura escrita al lado. Lo mismo vale para `storage/IMPLEMENTATION-ORDER.md`
§S4.

**D-3. El filtro de alcance de BDNS deja pasar personas físicas extranjeras.**
29 de 29.413 organizaciones de la muestra son personas físicas con nombre y
apellidos publicadas sin la máscara `*`, y hoy llegan a L0 y a L1. Es una
violación de la Global Constraint 1 en producción, con la forma de defecto de la
casa: la guarda se cumple y la propiedad se incumple. **Excede a la unidad 5** —
toca `fuentes/bdns.py::es_persona_fisica`, el borde de ingesta, y posiblemente
la unidad 2 — pero la unidad 5 la empeora si no se decide antes, porque
`entidad_nombre` es una tabla **de nombres** y sería una superficie nueva donde
esos 29 nombres se persisten y se cuentan. Hace falta decidir: si se amplía el
predicado de persona física (¿con qué señal, si no hay máscara?), si el cubo de
no atribuidos se guarda **sin `beneficiario_raw`**, o si se acepta y se declara
como excepción acotada igual que se hizo con BOE.

**D-4. «Un beneficiario no identificado sintético por fuente» pierde
información que la fuente sí da.** En 2025-11-20, los 144 registros sin NIF son
31 entidades distintas según `idPersona`, 1:1. Fundirlas en una sola entidad
sintética borra que RYANAIR LTD recibió 114 concesiones y mete a la cooperación
al desarrollo, a las asociaciones de emigrantes y a los centros españoles en el
exterior en la misma fila. Hay que decidir si el cubo es **uno** (totales por
organismo correctos, ranking de entidades mudo) o **uno por `idPersona`**
(preserva la entidad, a costa de que la clave no sea un NIF y de que `entidad`
deje de estar keyed sólo por NIF — que es la decisión 2). Esta decisión define
qué significa «cuota de no atribuidos» antes de que se publique.

**D-5. Qué se hace con la comprobación NIF ↔ `idPersona`.** Es 1:1 sobre 23.922
entidades, en los dos sentidos, y agrupa idéntico a nuestra extracción de NIF —
un test cruzado real, sin número mágico, que se pone rojo si la extracción funde
o parte entidades. Decidir si es (a) un invariante de proyección que aborta, (b)
una advertencia de deriva como las cifras absolutas de la API, o (c) sólo una
medición. No es gratis: es una comprobación por fila y depende de un campo sin
contrato público.

**D-6. Cuatro prefijos sin entrada en el mapeo.** `N` (18 registros), `W` (6),
`D` (1), `C` (1) — 26 de 29.215, 0,037 % del dinero — llegan con NIF válido y
sin categoría en el mapeo de `03-entidades.md`. Decidir si van a
`sin_clasificar`, si `N`/`W` merecen categoría propia (son la contrapartida con
NIF español de la población extranjera de Q2) y qué hace el código con un
prefijo que no está en la tabla: no puede ser un `KeyError` descubierto en el
backfill.

**D-7. ¿Es `es_ute` un criterio que se pueda ejercitar con un día?** No: cero en
el día de la fixture, 5 en 29.413 organizaciones. Sí se puede con
`nifCif=U02560001` (180 concesiones reales). Decidir si se captura esa consulta
como segunda fixture — lo que da población real, reproducible y no sintética — o
si la unidad se conforma con una declaración sintética, que fabricaría
precisamente el prefijo que la bandera lee.
~~~~~
