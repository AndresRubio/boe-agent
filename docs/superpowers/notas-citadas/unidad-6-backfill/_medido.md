# Cited excerpts — `unidad-6-backfill/_medido.md`

Source: `.superpowers/sdd/unidad-6-backfill/_medido.md`, ignored by git, last modified 2026-09-16.
Copied 2026-10-16: **only the passages tracked files cite**. Why these copies
exist, and how far to trust them: [`../README.md`](../README.md).

## §4 `grandesbeneficiarios`

Cited by: `docs/superpowers/specs/ingestion/08-measurements.md:165`, `tests/fuentes/test_bdns_grandes_beneficiarios.py:10`.

Source lines 328–337:

~~~~~text
## 4. `grandesbeneficiarios`

Paginado **entero**: 15 páginas de `pageSize=10000`, **148.916 filas recibidas de
148.916 declaradas**, sin ninguna página repetida (comprobado por la primera fila
de cada página, `idPersona|ejercicio`) — `q6_grandesbeneficiarios.json`. Es un
agregado anual por diseño y no tiene parámetro de día, así que la regla 4 no le
aplica; y responde en ~1 s por página de 10.000.

**Campos del registro: `ayudaETotal`, `beneficiario`, `ejercicio`, `idPersona`.**
Cuatro, y nada más. Confirmado, sin cambios respecto a la unidad 5.
~~~~~

## §4.1 Prueba diferencial de sus filtros — verificada, no heredada

Cited by: `tests/fixtures/capturar_grandes_beneficiarios.py:36`, `tests/comandos/test_conciliacion.py:361`.

Source lines 339–365:

~~~~~text
### 4.1 Prueba diferencial de sus filtros — verificada, no heredada

| consulta | `totalElements` |
|---|---|
| sin filtro | **148.916** |
| `ejercicio=2025` | **148.916** |
| `ejercicio=1999` | **148.916** |
| `ZZZbogus=1` | **148.916** |
| **`nifCif=Q2866001G`** | **5** |
| **`nifCif=ZZZZZZZZZ`** | **0** |
| `ZZZnifCif=Q2866001G` | **148.916** |

**`ejercicio` se sigue ignorando en silencio.** Verificado con dos valores, no uno:
`1999` —un ejercicio para el que no hay ni una fila, como demuestra el reparto de
abajo— devuelve también la tabla entera. La unidad 5 lo midió bien.

**Y un hallazgo nuevo: `nifCif` SÍ filtra en `grandesbeneficiarios`.** La unidad 5
lo dejó explícitamente sin probar («no se probó: no hacía falta para la pregunta»).
Probado ahora, diferencialmente y con las tres piezas que exige el invariante 2:
valor válido → 5, valor bogus de la misma longitud → 0, **nombre de parámetro mal
escrito → la tabla entera**. Esa última fila es la que convierte la prueba en
prueba.

**Para qué sirve esto:** la conciliación por entidad no necesita descargar las
148.916 filas. Una entidad cuesta **una petición** a cada lado. La conciliación
completa de 2025 sigue necesitando el paginado entero (15 peticiones), pero la
investigación de una discrepancia concreta cuesta dos.
~~~~~

## §4.2 El reparto por ejercicio, y qué es una fila

Cited by: `tests/fuentes/test_bdns_grandes_beneficiarios.py:201`.

Source lines 367–382:

~~~~~text
### 4.2 El reparto por ejercicio, y qué es una fila

| `ejercicio` | filas |
|---|---|
| 2022 | 30.822 |
| 2023 | 37.313 |
| 2024 | 33.892 |
| **2025** | **32.934** |
| 2026 | 13.955 |
| **total** | **148.916** |

**Cuántas filas devuelve para 2025: 32.934.** Y sobre esa población,
**32.934 `idPersona` distintos: la relación es 1:1.** Una fila de 2025 es una
entidad. (Sobre las 148.916 filas de todos los ejercicios hay 69.698 `idPersona`
distintos, así que una fila es (entidad, ejercicio) y las entidades distintas son
bastantes menos que las filas — la unidad 5 ya lo había visto en la página 0.)
~~~~~

## §4.3 La fracción con NIF extraíble — el número que más importa

Cited by: `tests/fixtures/capturar_grandes_beneficiarios.py:135`, `tests/fixtures/README.md:631`, `tests/fixtures/README.md:635`, `tests/comandos/test_conciliacion.py:191`.

Source lines 384–436:

~~~~~text
### 4.3 **La fracción con NIF extraíble — el número que más importa**

Con `boe_agent.nif.extraer_nif`, el mismo código que usa el parser:

| población | filas | con NIF extraíble | cuota |
|---|---|---|---|
| **filas de `grandesbeneficiarios` con `ejercicio=2025`** | **32.934** | **32.665** | **99,183 %** |
| filas de `grandesbeneficiarios`, todos los ejercicios | 148.916 | 147.701 | 99,184 % |

**Y por dinero, que es la cifra que decide si la conciliación significa algo:**

| población | `ayudaETotal` | el de las filas con NIF | cuota |
|---|---|---|---|
| **`grandesbeneficiarios` 2025** | **38.638.483.597,36 €** | **38.250.942.381,08 €** | **98,997 %** |

**El techo de cobertura de la conciliación es el 99,18 % de las entidades y el
99,00 % del dinero.** Es alto, y significa que «los totales por entidad concilian
contra `grandesbeneficiarios`» **sí puede significar lo que la spec cree que
significa** — siempre que el 0,82 % restante se publique como lo que es y no se
esconda. Las 269 filas de 2025 sin NIF extraíble se llevan **387.541.216,28 €**:
no es ruido, son 387 millones de euros que ninguna clave de NIF puede cruzar.

**Qué son esas 269.** Descriptores de forma del primer token, nunca el token:

| forma | filas de 2025 |
|---|---|
| 12 dígitos | 162 |
| 2 letras + 2 dígitos | 17 |
| 2 letras | 14 |
| 2 dígitos + 9 letras | 10 |
| 11 dígitos + 1 letra | 6 |
| 2 letras + 1 dígito | 6 |
| el resto (27 formas más) | 54 |

Es la misma población que la unidad 5 llamó «el cubo de no atribuidos»: identificadores
extranjeros y fiscales de fuera de España. **Aparece ya en la primera página del
endpoint**, no en el margen.

**Formas jurídicas de las 32.665 filas de 2025 con NIF:** `B` 11.670 · `G` 6.806 ·
`P` 6.309 · `A` 2.499 · `H` 1.591 · `F` 1.325 · `Q` 829 · `R` 582 · `E` 513 ·
`J` 363 · `S` 128 · `N` 19 · `U` 15 · `W` 13 · `D` 2 · `C` 1.

**`D` y `C` vuelven a aparecer, y `N` y `W` con ellos** — los cuatro prefijos que
la decisión D-6 de la unidad 5 dejó sin entrada en el mapeo de
`postproceso/03-entidades.md`. Aquí son 35 de 32.665 (0,107 %) y llegan por la
segunda fuente además de por la primera. Sigue siendo poca cosa en volumen y sigue
siendo una rama sin definir.

**Y el tripwire, sobre esta población nueva: 0 de 32.665 NIF de 2025 tienen forma
de persona física** (`tiene_forma_de_persona_fisica`: DNI, NIE, K, L o M). Sobre
las 148.916 filas de todos los ejercicios, **1**. Afirmo: **he encontrado uno en
147.701 NIF**; no digo cuál ni de qué fila, porque publicarlo sería publicar el NIF
de una persona física.
~~~~~

## §7.2 El año

Cited by: `tests/bdd/test_backfill.py:130`.

Source lines 619–656:

~~~~~text
### 7.2 El año

Modelo: `pageSize=10000`, pausa de 1,0 s entre peticiones, coste por petición según
offset (3,6 s bajo 200 k · 7,0 s entre 200 k y 400 k · 11,5 s entre 400 k y 1,5 M ·
13,7 s por encima), aplicado día a día sobre los 92 días con conteo exacto y sobre
el resto con la tasa medida del régimen barato.

| | |
|---|---|
| **peticiones de datos** | **2.024 – 2.297 páginas** |
| **+ sondas de conteo** | **365** |
| **total de peticiones** | **2.389 – 2.662** |
| **horas de reloj, sólo red** | **3,3 h** |
| **horas de reloj, con pausa de 1 s** | **3,9 – 4,0 h** |
| **volumen descargado** | **≈ 14,06 GB** (19.688.482 × 714 B) |

La cota de páginas es firme y no depende de estimar días: son al menos
`total/10000` páginas y como mucho una página parcial de más por día.

**Dónde está el tiempo.** Los tres días mayores se llevan **~1,9 h de las ~4 h**:

| día | registros | páginas | minutos con pausa |
|---|---|---|---|
| 2025-11-03 | 2.199.126 | 220 | **44,3** |
| 2025-12-01 | 2.147.632 | 215 | **43,0** |
| 2025-12-19 | 1.507.295 | 151 | **27,4** |

**Tres días de 365 son el 48 % del reloj.** Eso decide la granularidad del
reintento: un fallo en la página 200 de 2025-11-03 cuesta 44 minutos si el día se
rehace entero.

**Qué decisión le queda al propietario.** ~4 horas, ~2.500 peticiones y ~14 GB
contra una API pública, con pausa de 1 s. A ese ritmo son ~0,17 peticiones por
segundo de media. No es un número que asuste, pero **no es la corrida de un
implementador**: por la regla 12 sigue siendo decisión suya, y ahora tiene el coste
medido para tomarla. Si quisiera bajar el ritmo, el reparto está claro: bajar la
pausa no sirve de nada (es el 17 % del total), y subir el `pageSize` tampoco (ya
está en el máximo honrado).
~~~~~

## §7.3 El volumen de L1 — el spec se pasa entre 3 y 4 veces

Cited by: `migraciones/0007_l1_concesiones.sql:448`, `tests/db/test_concesiones_versionadas_esquema.py:905`.

Source lines 658–694:

~~~~~text
### 7.3 El volumen de L1 — **el spec se pasa entre 3 y 4 veces**

Población medida: **328.266 registros recibidos de 2025** — los cinco días enteros
de §7.1 (288.266) más cuatro páginas de 10.000 de los dos mega-días (40.000).

| | |
|---|---|
| registros recibidos | **328.266** |
| **organizaciones (lo que llega a L1)** | **14.394 = 4,38 %** |
| personas físicas enmascaradas descartadas | 313.872 = 95,62 % |

Extrapolando a los 19.688.482 registros de 2025, por dos vías:

| vía | filas de L1 para 2025 |
|---|---|
| por cuota de organización (4,38 % × 19,69 M) | **≈ 863.000** |
| por organizaciones/día (media de 2.754 × 365 días) | **≈ 1.005.000** |
| **`08-measurements.md` dice** | **3–4 M** |

**Es una estimación, y su muestra es esta:** cinco días completos escogidos por
tamaño (70 · 4.076 · 26.144 · 57.519 · 200.457) más dos páginas de cada mega-día.
No es una muestra aleatoria y la dirección del sesgo es desconocida. Las dos vías
dan cosas distintas (863 k y 1.005 k) justamente porque la cuota de organización
depende mucho del día.

**Pero el desacuerdo con el spec no es de estimación, es de premisa.** El spec
razona: *«~7,3 M records survive the transport exclusion; roughly half the
remainder are individuals in other categories, so L1 lands near 3-4M rows»*. Ese
«roughly half» es lo que falla. Medido fuera de los mega-días y fuera de
`finalidad=15`: **2025-07-15 es 92,3 % de personas físicas enmascaradas,
2025-06-30 el 90,1 %, 2025-01-01 el 61,1 %**. No es la mitad, es el 90 %. Y por
el camino del spec: 7,3 M × ~10 % ≈ 730 k, que aterriza donde aterrizan mis dos
vías.

**Afirmo: L1 para 2025 está en el orden de 0,9 M filas, no de 3–4 M.** Con la
muestra dicha, y con la advertencia de que el corte de L1 se moverá porque 2025 se
mueve (§6).
~~~~~
