# Cited excerpts — `unidad-5-entidades/revision-rama-costuras.md`

Source: `.superpowers/sdd/unidad-5-entidades/revision-rama-costuras.md`, ignored by git, last modified 2026-09-16.
Copied 2026-10-16: **only the passages tracked files cite**. Why these copies
exist, and how far to trust them: [`../README.md`](../README.md).

## C-1 (revisión de costuras)

Cited by: `migraciones/0007_l1_concesiones.sql:210`, `tests/db/test_concesiones_versionadas.py:2700`, `tests/db/test_entidades.py:2023`.

Source lines 37–107:

~~~~~text
## C-1. Un solo `idPersona <= 0` deja la dimensión irreconstruible, para siempre, con un error fuera de `ErrorIngesta`

`migraciones/0008_entidades.sql` impone

```sql
CONSTRAINT entidad_id_persona_positivo
  CHECK (id_persona IS NULL OR id_persona > 0),
```

y `migraciones/0007_l1_concesiones.sql` **no impone nada equivalente**: la
columna es, literalmente, la única línea que la nombra.

```
$ grep -n 'id_persona' migraciones/0007_l1_concesiones.sql | grep -v '^\s*[0-9]*:\s*--'
133:  id_persona            bigint      NOT NULL,
```

Toda la cadena de la unidad 4 acepta el valor sin decir nada:

```
$ uv run python -c "...parsear(registro con idPersona=0)..."
idPersona=0  -> Concesion 0
idPersona=-1 -> Concesion -1

$ uv run python -c "...; print('_revisar_escribible ->', _revisar_escribible(c))"
parsear -> Concesion id_persona= 0
_revisar_escribible -> None
```

`_RANGOS_ENTEROS` de `src/boe_agent/db/concesiones_versionadas.py` sólo comprueba que el entero
quepa en `bigint` (`(_TABLA_CONCESION, "id_persona"): _BIGINT`), y
`_revisar_escribible` no tiene cuarta comprobación para el signo. La fila se
escribe en `concesion`, la ventana devuelve éxito, y el daño aparece la
siguiente vez que alguien recomputa la dimensión:

```
[SONDA-1] tipo: CheckViolation
[SONDA-1] es ErrorIngesta: False
[SONDA-1] mensaje: new row for relation "entidad" violates check constraint "entidad_id_persona_positivo"
[SONDA-1] estado de la transaccion: 3
[SONDA-1b] tipo: CheckViolation          (id_persona = -7, fila sin NIF)
[SONDA-1b] es ErrorIngesta: False
[SONDA-1b] estado: 3
```

(Estado 3 = `INERROR`, o sea `InFailedSqlTransaction`.)

**Entradas → resultado erróneo.** Un registro de BDNS con `idPersona: 0` (o
negativo) en cualquier día ya ingerido → `guardar_concesiones` lo acepta →
`proyectar_entidades` aborta con `psycopg.errors.CheckViolation`, **fuera de
`ErrorIngesta`**, con la transacción del llamante rota. El estado que lo
dispara es persistente en L1, así que **todas** las pasadas siguientes
abortan igual: la dimensión entera deja de poder construirse mientras esa
fila siga vigente, y no hay bandera, cuarentena ni ventana que aislarla —
esta proyección es de toda la tabla. Es exactamente la forma del Crítico C-2
que esta unidad ya arregló, sobre otra restricción.

Lo que lo convierte en Crítico y no en teórico: `DerivaNifIdPersona` razona,
correctamente, que `idPersona` es *«un id interno de BDNS que ni siquiera
publica BOE»*, **sin contrato público** — y la unidad 5 procede a construir
una `CHECK` sobre él y a apoyar en ella su clave primaria generada
(`'idp:' || id_persona::text`). No he encontrado ninguna medición en
`_medido.md` que haya buscado `idPersona <= 0`; la ausencia de medición no
es una garantía.

**Dónde cerraría la costura.** O el signo entra en `_revisar_escribible` /
`_RANGOS_ENTEROS` como quinto rechazo (y la fila va a cuarentena, que es el
canal que la unidad 4 tiene precisamente para esto), o `_resolver` trata
`id_persona <= 0` como «sin identificador» y lo manda al cubo. Lo que no
puede quedarse es que una restricción de la unidad 5 se apoye en una
invariante que la unidad 4 no ofrece.
~~~~~

## C-2 (revisión de costuras)

Cited by: `tests/db/test_entidades.py:2088`.

Source lines 111–171:

~~~~~text
## C-2. El arreglo del Crítico de la promoción abrió su propio hermano: `_promociones_seguras` vuelve a poner dos entidades sobre el mismo `id_persona`

`src/boe_agent/db/entidades.py`, `_promociones_seguras`, rama de deriva:

```python
        warnings.warn(... DerivaNifIdPersona, stacklevel=3)
        entidad.id_persona = almacenadas[clave][1]
```

`_asignar_id_persona` mantiene la invariante de que **cada `id_persona` cabe
en una sola entidad del lote** (`duenyo`, con su desempate determinista).
Esta línea, que corre *después*, le devuelve a la entidad el `id_persona`
**almacenado** sin comprobar que ninguna otra entidad del lote ya lo
reclama. Cuando otra sí lo reclama, la invariante se rompe y el `executemany`
de `_upsert_entidades` choca contra `entidad_id_persona_unico`:

```
[SONDA-3] tras pasada 1: {'nif:B00000001': ('B00000001', 56970851),
                          'idp:57970851': (None, 57970851)}
[SONDA-3] tipo: UniqueViolation
[SONDA-3] es ErrorIngesta: False
[SONDA-3] mensaje: duplicate key value violates unique constraint "entidad_id_persona_unico"
[SONDA-3] estado: 3
```

`_liberar_id_persona` no lo salva, y no puede: su `duenyo_nuevo` se construye
como diccionario por comprensión sobre `entidades.items()`, así que cuando
dos entidades comparten `id_persona` una de las dos **se pierde en silencio**
y la liberación se calcula contra la superviviente. Probado en las dos
direcciones: libere a quien libere, el upsert escribe el mismo `id_persona`
en dos filas.

**Entradas → resultado erróneo.** Dos eventos de deriva que se cruzan sobre
el mismo par, que es exactamente la clase de suceso que `DerivaNifIdPersona`
existe para absorber:

1. pasada 1 — BDNS publica `B00000001` bajo `idPersona` P1, y un cubo sin NIF
   bajo P2. La dimensión guarda `nif:B00000001` (id_persona = P1) e `idp:P2`.
2. pasada 2 — BDNS republica `B00000001` bajo P2 (deriva), y P1 aparece ahora
   bajo `B00000009` (deriva).
3. `_promociones_seguras` ve que `nif:B00000001` ya existe, avisa, y le
   devuelve P1 — que en este lote es de `B00000009`.
4. `proyectar_entidades` muere con `psycopg.errors.UniqueViolation`, fuera de
   `ErrorIngesta`, con la transacción del llamante en `InFailedSqlTransaction`
   y **después** de haber escrito la promoción y la liberación.

El estado vive en L1 y es persistente, así que la pasada siguiente aborta
igual. La dimensión deja de ser recomputable, que es la **única**
justificación que D1 da para que `entidad` no esté versionada.

Y contradice frontalmente una decisión del propietario/coordinador que está
escrita en `PLAN.md`:

> **D-5 → la comprobación NIF ↔ `idPersona` es advertencia de deriva, no
> aborto.** [...] Un aborto haría que un campo sin contrato público pudiera
> tumbar una ventana.

Aquí la deriva no tumba una ventana: tumba la dimensión entera y de forma
permanente. El docstring de `_promociones_seguras` dice *«No se pierde nada»*
y *«el fantasma aparece en `entidades_retenidas`»*; en este camino no se llega
a ningún reparto.
~~~~~

## M-1 (revisión de costuras)

Cited by: `tests/db/test_entidades.py:2017`, `tests/db/test_entidades.py:2221`.

Source lines 177–239:

~~~~~text
## M-1. La proyección lee `concesion` en seis instantáneas distintas: el reparto que publica describe un estado que nunca existió

`conectar()` no fija nivel de aislamiento y el servidor está en el suyo por
defecto:

```
[SONDA-4] isolation_level: None
[SONDA-4] transaction_isolation: read committed
```

Bajo `READ COMMITTED` **cada sentencia** toma su propia instantánea.
`proyectar_entidades` lee `concesion` en cuatro momentos separados —
`_concesiones_vigentes`, `_agregado_de_l1`, `cuota_de_no_atribuidos` y
`cuota_de_dinero_no_atribuido` — y no hay ni un `LOCK`, ni un
`SET TRANSACTION ISOLATION LEVEL`, ni un `pg_advisory_lock` en todo `src/`:

```
$ grep -rn 'advisory\|pg_advisory\|LOCK TABLE\|SERIALIZABLE\|REPEATABLE' src/
(sin salida)
```

Con una escritura de la unidad 4 confirmada entre la lectura del agregado y
el cálculo de las cuotas (40 concesiones sin NIF), un **único**
`ResultadoEntidades` sale así:

```
[SONDA-4] resultado.concesiones_vigentes = 8
[SONDA-4] cuota_no_atribuidos = 41/48
[SONDA-4] cuota_dinero denominador = 190576.32
[SONDA-4] suma(entidad_nombre.veces) escrita = 8
[SONDA-4] denominadores del MISMO reparto que discrepan: True
[SONDA-4] la dimension y su propio denominador discrepan: True
```

El reparto dice 8 concesiones vigentes en un campo y 48 en el denominador de
la cuota de al lado; publica «41 de 48 no atribuidos» (85,4 %) sobre una
dimensión que sólo cubre 8 registros. No hay ningún instante en que las seis
cifras fueran simultáneamente ciertas, y **la pasada devuelve éxito**.

Esto es la forma exacta del incidente que el propio módulo cita como su
motivo de existir:

> `ResultadoEntidades`: *«`concesiones_vigentes` es el denominador de todo lo
> demás y por eso viaja aquí: un reparto sin él no permite comprobar que la
> suma cuadra.»*

La comprobación cruzada que ese docstring promete es justo la que falla en
silencio. Y `_constraints.md` 6 — la restricción del «84,2 %» — exige el
denominador **para que la cifra sea comprobable**; un denominador de otra
instantánea la hace incomprobable sin que nada se ponga rojo.

No lo clasifico Crítico hoy porque `proyectar_entidades` no tiene ningún
llamante automático: no lo llama `barrido.py`, ni `proyeccion.py`, ni nada
salvo su propio `_main` (`grep -rn 'proyectar_entidades' src/` sólo da
`db/entidades.py`). Pasa a Crítico el día en que la proyección y el barrido
compartan planificador, que es el destino obvio.

**Dónde cerraría la costura.** Una instantánea para toda la proyección
(`REPEATABLE READ` en la transacción del llamante, o leer el denominador una
sola vez y derivar el resto de él) convierte el reparto en comprobable. Hoy
las cuatro cuotas se recalculan contra la base al final de
`proyectar_entidades`, cuando tres de ellas podrían salir del agregado que ya
está en memoria.
~~~~~

## M-5 (revisión de rama, eje de costuras)

Cited by: `migraciones/0008_entidades.sql:695`, `migraciones/0008_entidades.sql:709`, `tests/db/test_entidades.py:2361`.

Source lines 408–441:

~~~~~text
## M-5. La dimensión no lleva ninguna marca de frescura y ningún camino de la unidad 4 la recomputa

`proyectar_entidades` no tiene más llamante que su propio `_main`:

```
$ grep -rn 'proyectar_entidades' src/
src/boe_agent/db/entidades.py:1156:def proyectar_entidades(...)
src/boe_agent/db/entidades.py:1171:    _exigir_transaccion(conn, "proyectar_entidades")
src/boe_agent/db/entidades.py:1345:        resultado = proyectar_entidades(conn)
(el resto son menciones en docstrings)
```

`barrido.py` y `proyeccion.py` escriben `concesion` y no tocan la dimensión.
Y `entidad` / `entidad_nombre` **no tienen ninguna columna de tiempo**:

```
$ grep -vn '^\s*--' migraciones/0008_entidades.sql | grep -nE 'timestamp|_at|valid_'
(sin salida)
```

Que la dimensión sea derivada y recomputable es correcto y está bien
razonado. Lo que falta es la costura: **nada dice si la que hay ahora
corresponde al `concesion` de ahora.** Un ranking de entidades leído de
`entidad_nombre.veces` puede estar a un día, a un mes o a diez barridos de
distancia de L1, y ni la tabla ni `ResultadoEntidades` guardan nada que
permita saberlo. Todo lo demás del proyecto lleva su marca —
`concesion.ingested_at`, `cuarentena.detectada_en`, el libro de conteos de la
unidad 3 — y la dimensión no.

Basta con un `proyectada_en timestamptz` o una fila en el libro de conteos:
lo que importa es que la cifra publicada pueda datarse. `veces` está definida
como *«filas vigentes, para que sea consistente con cualquier total de dinero
calculado sobre el mismo criterio»*, y esa consistencia sólo es cierta en el
instante de la proyección.
~~~~~

## M-6 (revisión de costuras)

Cited by: `tests/db/test_entidades.py:2337`.

Source lines 445–487:

~~~~~text
## M-6. `_forzar_la_restriccion_diferida` adelanta el fallo, pero lo publica como excepción cruda de psycopg y después de escribir

El adelanto es una buena decisión y hace lo que promete. Lo que sube no es
`ErrorIngesta`:

```
[SONDA-6] tipo: ForeignKeyViolation
[SONDA-6] es ErrorIngesta: False
[SONDA-6] mensaje: insert or update on table "entidad" violates foreign key constraint "entidad_nombre_preferido_observado"
[SONDA-6] estado: 3
```

El docstring dice *«el error sale de `proyectar_entidades` y no del commit del
conductor»* — cierto — pero no dice que sale **fuera de la frontera de
errores del proyecto**, con la transacción rota y con `_promover`,
`_liberar_id_persona`, los dos upsert y `_retener_a_cero` ya ejecutados. El
llamante que capture `ErrorIngesta` (que es el contrato de todo lo demás:
`l1`, `taxonomias`, `conteos`) no lo ve pasar.

**Inventario completo de la frontera de errores de este módulo** (punto 5 del
brief). En las 1.353 líneas de `db/entidades.py` hay **un solo** `try/except`:

```
772:            try:
778:                    raise _Cabe
779:            except _Cabe:
781:            except psycopg.errors.ProgramLimitExceeded:
```

Todo lo demás de psycopg sube en crudo. Los caminos que he confirmado que
escapan de `ErrorIngesta`, con lo que cada uno cuesta:

| camino | excepción | ¿aborta la ventana? |
|---|---|---|
| `id_persona <= 0` en `concesion` (C-1) | `CheckViolation` | **permanente**, toda la dimensión |
| deriva cruzada NIF↔`idPersona` (C-2) | `UniqueViolation` | **permanente**, toda la dimensión |
| `nif_beneficiario` sin forma publicada (M-4) | `CheckViolation` | **permanente**, toda la dimensión |
| `nombre_preferido` no observado (M-6) | `ForeignKeyViolation` | hasta que se corrija el código |
| criba: cualquier error que no sea `ProgramLimitExceeded` | el que sea (p. ej. `DataError`) | la pasada, transacción viva (el SAVEPOINT la protege) |

`GrafiaInretenible` / `EntidadSinGrafiaRetenible` sí cubren correctamente su
caso (`ProgramLimitExceeded`), y los dos `DimensionVacia`/`DimensionMenguada`
también — ver la sección de lo comprobado y correcto.
~~~~~

## M-7 (revisión de costuras)

Cited by: `tests/db/test_entidades.py:2017`, `tests/db/test_entidades.py:2292`, `tests/db/test_entidades.py:2431`.

Source lines 491–508:

~~~~~text
## M-7. Dos proyecciones concurrentes escriben las dos, sin error y sin lock: la última gana con una lectura vieja

```
[SONDA-7] las dos escribieron sin error ni serializacion: 0 0
[SONDA-7] entidades: 2
```

A lee el agregado; B proyecta entera y confirma; A escribe con su lectura de
antes y confirma. Ningún fallo de serialización (no lo hay bajo
`READ COMMITTED`), ningún bloqueo, ninguna advertencia. El resultado es la
dimensión de A, calculada sobre un `concesion` anterior al de B, sin que
nada lo registre.

La dimensión es recomputable, así que el daño se repara con otra pasada — lo
que lo deja en Mayor. Lo que no hay es forma de saber que hace falta esa otra
pasada (ver M-5). `_promover` hace un `UPDATE` de la clave primaria y
`_liberar_id_persona` otro sobre `id_persona`: dos pasadas simultáneas sobre
entidades que se promueven en distinto orden pueden además interbloquearse.
~~~~~

## m-4 (revisión de costuras)

Cited by: `tests/db/test_entidades.py:2411`.

Source lines 560–575:

~~~~~text
## m-4. `"bdns"` está escrito en dos módulos

`entidades.FUENTE = "bdns"` y `paginas_redactadas.FUENTE_BDNS = "bdns"`. El de `entidades`
**sí** está fijado, y la mutación lo confirma:

```
[MUTA_FUENTE] FUENTE = "bdns" -> "boe" ; hash aab77c7a... -> 4a34f9c5...
FAILED tests/test_entidades.py::TestNoSeTocaElOtroLibro::test_las_grafias_de_boe_no_se_ponen_a_cero
FAILED tests/test_entidades.py::TestNoSeTocaElOtroLibro::test_una_grafia_de_boe_no_bloquea_la_proyeccion_de_bdns
FAILED tests/test_entidades.py::TestNoSeTocaElOtroLibro::test_toda_grafia_que_escribe_esta_proyeccion_es_de_su_libro
FAILED tests/test_entidades.py::TestNoSeTocaElOtroLibro::test_el_valor_de_fuente_esta_fijado
4 failed, 1289 passed
```

Lo que no está atado es que los dos literales sean el mismo libro. Es de
consecuencia pequeña hoy y crecerá cuando exista el libro de BOE.
~~~~~

## m-8 (revisión de costuras)

Cited by: `tests/db/test_entidades.py:2390`.

Source lines 612–621:

~~~~~text
## m-8. `entidades_retenidas` contará el otro libro el día que exista

`_grafias_almacenadas` filtra por `fuente = FUENTE` (arreglo M-4 de la
revisión, correcto y fijado). `_entidades_almacenadas` no puede filtrar —
`entidad` no lleva `fuente`, y con razón (*«es lo único que une los dos
libros»*). La consecuencia es que `previas` incluye entidades que sólo existen
en `boe`, y `entidades_retenidas = len(previas - set(entidades))` las contará
como retenidas en cada proyección de BDNS. No destruye nada (todas las
escrituras son upsert y ninguna toca esas filas); sólo infla una cifra
publicada, y hoy no hay ninguna fila `boe`.
~~~~~
