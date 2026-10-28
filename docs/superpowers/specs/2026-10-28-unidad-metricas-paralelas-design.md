# Unidad metricas-paralelas: las métricas de concesiones dejan de leer en serie. Diseño, 2026-10-28

La página `/metricas` y el comando `metricas` tardan 51 s sin periodo sobre 2025
y enero-octubre de 2026 (R-7 y R-8 de `pendientes.md` pedían medirlo con un año
entero cargado; hay casi dos). La causa medida no es la agregación: es que el
planificador lee `concesion` (1.476.545 filas vigentes, la tabla de 1,9 GB) en
serie por un Index Scan que eligió creyendo que el predicado del periodo deja
pasar dos filas. La unidad reescribe ese predicado en las siete vistas que leen
`v_concesion_rollup` (migración `0041`) para que el planificador vea la lectura
grande que es y use el Seq Scan paralelo, y de paso quita la doble pasada de
`v_metrica_ruta` (R-7).

## 1. Lo medido

Todo el 2026-10-28, en una copia de `boe_demo.dump` del 2026-10-27 (postgres:16,
`VACUUM ANALYZE`, los tiempos con `jit = off`, como pone las conexiones
`db/conexion.conectar` desde `0040`), salvo donde se dice otra cosa.

### 1.1 Dónde van los 51 s

`metricas` sin periodo: 51,1 s en 5434 y 34,7 s en la copia (primera lectura
tras el restore; la copia no comparte caché con 5434). Las vistas, leídas
enteras una a una (5434):

| vista | s | lee |
|---|---|---|
| v_metrica_pares_repetidos | 4,6 | rollup |
| v_metrica_composicion | 4,2 | rollup |
| v_metrica_dependencia_beneficiario | 3,9 | rollup |
| v_metrica_concentracion_convocante | 3,9 | rollup |
| v_metrica_ruta | 3,2 | rollup, dos veces (R-7) |
| v_metrica_solapamiento | 2,6 | rollup y v_adjudicacion |
| v_metrica_fin_de_mes | 1,5 | rollup |
| v_retraso_convocante | 1,8 | rollup (sin periodo en su cuerpo) |
| v_ruta_convocatoria | 1,5 | rollup |
| las cinco de contratos | 0,1-0,4 | v_adjudicacion (21.768 lotes) |
| v_metrica_cpv, v_metrica_pyme | 0,4 y 0,3 | v_adjudicacion |

El resto del comando son las compañeras (`v_cobertura` sin ventana, ya barata
desde `0040`), las filas del periodo y el arranque de Python.

### 1.2 La causa: la estimación del predicado de `0037`

`EXPLAIN (ANALYZE, BUFFERS)` de `v_metrica_pares_repetidos`: Index Scan en
serie sobre `concesion_fecha_concesion_actual_idx` (1,3 s, 173.298 páginas
leídas), Hash Join con `convocante_grafia`, Sort externo de 84 MB y
GroupAggregate, 5,1 s. El planificador estima la lectura de `concesion` en
`rows=2` porque

    fecha_concesion >= coalesce((SELECT desde FROM v_periodo), '-infinity'::date)

es para él un rango con dos extremos desconocidos (InitPlans), y con esa
estimación ningún plan paralelo compite. No es un bloqueo del paralelismo: la
misma agregación con el rango en literales corre con dos trabajadores (Gather
Merge) en 2,4 s, y con `enable_indexscan = off` la vista entera también (2,2 s).
Subir `work_mem` a 256 MB no mueve las vistas pesadas (4,0-4,9 s): el coste
está en la pasada en serie, no en el Sort.

### 1.3 Las dos formas, medidas en una agregación de prueba

Una agregación por `nivel1` sobre `concesion` vigente (la forma de las vistas,
sin el join):

| | sin periodo | enero de 2026 |
|---|---|---|
| `0037` (coalesce, Index Scan en serie) | ~1,3 s | 0,03 s |
| `0041` (dos brazos, Seq Scan paralelo) | 0,51 s | 0,49 s |

El trato: la lectura sin periodo (la página de entrada, y la única forma en que
el chat ve estas vistas: no pone los ajustes) deja de pagar la tabla entera en
serie siete veces; la lectura con periodo paga una pasada paralela de la tabla
por vista donde antes el índice la acotaba, y queda con holgura dentro de los
30 s del rol de las páginas.

### 1.4 Después de `0041`, en la copia

Las siete vistas reescritas, leídas enteras una a una con la caché ya caliente
en los dos estados (los cuerpos de `0037` repuestos para el antes, los de
`0041` para el después), y el comando:

| | antes | después |
|---|---|---|
| v_metrica_pares_repetidos | 4,7 s | 2,1 s |
| v_metrica_concentracion_convocante | 2,9 s | 2,4 s |
| v_metrica_dependencia_beneficiario | 3,4 s | 2,5 s |
| v_metrica_composicion | 3,3 s | 2,7 s |
| v_metrica_fin_de_mes | 1,4 s | 0,5 s |
| v_metrica_solapamiento | 1,7 s | 1,7 s |
| v_metrica_ruta | 2,9 s | 0,6 s |
| `metricas` sin periodo | 34,7 s | 24,6 s |
| `metricas 2026-01` | 7,3 s | 8,2 s |

`v_metrica_solapamiento` no se mueve: su parte cara ya era la del join, no la
pasada. La salida del comando es idéntica byte a byte en los dos estados, sin
periodo y con `2026-01`, y las mismas filas lo están con un md5 por vista y
periodo (sin periodo, enero de 2026, sólo `desde`, un mes sin datos: 28
huellas idénticas) sobre los datos reales de la copia.

## 2. Decisiones

### DM-1 El predicado vuelve a los dos brazos de `0033` (c), como subconsultas escalares

En las siete vistas que leen `v_concesion_rollup`:

    ((SELECT desde FROM v_periodo) IS NULL
      OR fecha_concesion >= (SELECT desde FROM v_periodo))
    AND ((SELECT hasta FROM v_periodo) IS NULL
      OR fecha_concesion < (SELECT hasta FROM v_periodo))

Es la condición de `0033` (c) con la evaluación una vez por lectura de `0037`
(InitPlans, no `current_setting` por fila). Un `OR` con un parámetro no puede
usar el índice, así que el planificador estima una lectura grande y elige el
Seq Scan, paralelo donde el rol lo permite. El rol del chat apaga el
paralelismo (G1) y no pone nunca los ajustes: para él la lectura sin periodo
cuesta lo que costaba (la tabla entera, en serie, por índice o por Seq Scan).

### DM-2 `v_metrica_ruta` une `ruta_convocatoria` directamente (R-7)

`v_ruta_convocatoria` es otra agregación entera del rollup, y `v_metrica_ruta`
sólo la usaba para sacar `(id_convocatoria, clase, regla, version)`, que es la
tabla `ruta_convocatoria` con `version = 'regex-v1'` (el mismo literal que
`0027` escribe en `v_ruta_convocatoria`; si no casara con
`dominio/clasificador_ruta.VERSION`, las filas sembradas con `VERSION` en
`tests/db/test_ruta_vistas.py` desaparecerían de la vista y esas pruebas
fallarían). Una pasada en vez de dos, mismas filas.

### DM-3 Las cinco vistas de contratos no se tocan

Sus lecturas son de 0,1-0,4 s (21.768 lotes): reescribirlas no compra nada y
agranda la migración. Sus predicados conservan la forma de `0037`, también el
brazo de contratos de `v_metrica_composicion` y `v_metrica_solapamiento`.

### DM-4 Nada mueve la huella del chat

`CREATE OR REPLACE VIEW` exige los mismos nombres, tipos y orden de columnas,
así que el texto del esquema que lee el chat no cambia y la huella sigue siendo
`27f0f04ff1fd` (comprobado por `tests/db/test_metricas_paralelas.py`).
`roles_demo.sql` tampoco cambia: los `GRANT` sobreviven al `CREATE OR REPLACE`.

### DM-5 Lo que se mira y se deja

`work_mem` (los Sort externos de 28 MB por trabajador) no movió las vistas
pesadas en la medición en serie y el paralelo reparte el Sort: se queda como
está. `v_retraso_convocante` (`0038`) no lleva periodo en su cuerpo y ya corre
en paralelo: no se toca. `v_cobertura` quedó barata con `0040`: no se toca.

## 3. Pruebas

- `tests/db/test_metricas_paralelas.py`, el calco de `test_periodo_rapido.py`
  para `0041`: las siete dan las mismas filas antes y después en los seis
  periodos de la siembra `dos_meses`; el texto del esquema del chat y su huella
  no cambian; y el plan de `v_metrica_concentracion_convocante` sin periodo ya
  no estima la lectura de `concesion` en una fracción mínima (el umbral, un
  5 %; la forma de `0037` estima un 0,5 %).
- `tests/db/test_definiciones_vigentes.py::TestElPeriodoSeLeeUnaVez` sigue
  valiendo: la forma nueva no vuelve al `CROSS JOIN v_periodo`.
- La igualdad sobre datos reales es verificación de la unidad (1.4), no una
  prueba del repositorio.

## 4. Lo que hace el dueño

Aplicar `0041` en 5433 y en 5434 (`migraciones.aplicar`, como O-8 y O-9; no
reproyecta nada y no escribe datos), y en el mismo cambio mover su línea a
`CONGELADAS`. Hasta entonces las métricas siguen funcionando con la forma de
`0037`: `0041` no añade relaciones, así que nada sale con código 2 por su
ausencia.
