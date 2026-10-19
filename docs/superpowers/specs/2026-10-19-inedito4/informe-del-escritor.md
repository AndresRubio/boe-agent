# inedito4: informe

25 preguntas, i31 a i55: 20 con referencia y 5 sin respuesta (i35, i40, i44, i49, i53). Cada referencia se ejecutó dos veces como `boe_demo_chat`, en conexiones y transacciones de solo lectura distintas. Las dos ejecuciones devolvieron las mismas filas, ninguna vacía, y todas tardan menos de medio segundo (`verificacion.txt`).

## Cómo exploré el esquema

1. `search_path` y `pg_class` del esquema `demo_chat`: 32 vistas, ninguna con `COMMENT` en la relación ni en las columnas.
2. `pg_attribute` con `has_column_privilege`: el rol puede leer todas las columnas de las vistas de `demo_chat`. Las columnas vetadas no aparecen en las vistas. `pg_get_viewdef` muestra que cada vista selecciona de `public.*` y pasa los textos por `demo_chat.enmascarar`, que oculta los DNI y NIE.
3. `pg_attribute` de las tablas de `public` (el catálogo es legible aunque las tablas no): así vi lo que las vistas dejan fuera. `public.concesion.importe` (el importe nominal), `public.contrato.cpv_codigos`, `cpv_raw` y `es_pyme`. De ahí salen i35, i40 e i44. Para i49 (número de ofertas) e i53 (pagos y reintegros) comprobé que esas columnas no existen ni en las vistas ni en `public`.
4. Consultas a los datos para entender las unidades:
   - `concesion` guarda versiones: 91.271 filas, de las que 91.236 están vigentes. `v_concesion_rollup` tiene exactamente las 91.236 vigentes, una por concesión, y es la que usan las referencias.
   - `v_adjudicacion` tiene una fila por adjudicatario y lote (1.648 filas, 1.541 lotes, 1.238 anuncios). `importe_lote` se repite en cada adjudicatario del lote y `representa_al_lote` marca una fila por lote. `importe_propio` es nulo en los lotes compartidos. El total una vez por lote es 2.029.756.308,06 euros, igual que `organo` y `v_cobertura`.
   - La fecha de los contratos está en `v_anuncio_publicado` (fecha de publicación en el BOE). Todas las adjudicaciones tienen anuncio.
   - `regiones` traduce los códigos NUTS de `nuts_organo` (ES61 es Andalucía). `entidad.es_ute` coincide con los NIF que empiezan por U.
5. Para cada nombre filtrado busqué antes las grafías con ILIKE: Fundación Diagrama (6 grafías, un NIF), UTE Lote 2 Norte (2 grafías), ADIF (2 grafías del órgano), Clece (3 NIF distintos de la matriz y sus filiales) y la Asociación Española contra el Cáncer, que al final no usé. Cuando el nombre era ambiguo, la referencia filtra por NIF.

## Dudas

- i31: la referencia no devuelve el mes. El chat lo puede dar en cualquier formato (`2025-01`, `1`, `enero`, una fecha) y una columna así no casaría como multiconjunto; como columna extra no estorba. Si el evaluador exige la etiqueta, habría que añadir `to_char(..., 'YYYY-MM')` y aceptar ese riesgo.
- "Contar cada lote una vez" aparece en casi todas las preguntas de contratos. Sin esa frase, un analista podría contar filas de adjudicatario (1.648) o anuncios (1.238) en lugar de lotes (1.541).
- i46: tomo la sede del órgano de su código NUTS. Un chat que busque "Andalucía" en el nombre del órgano encontrará otra cosa. Creo que la NUTS es la lectura correcta, pero la pregunta no dice "NUTS".
- i48 deja fuera, como pide la pregunta, el adjudicatario sin NIF de mayor importe (OHLA y ASCH en UTE, 149,4 millones). Un lector podría esperar verlo.
- i33: el nombre del Ministerio de Política Territorial lleva un espacio duro (U+00A0) en la fuente. El chat lo devolverá igual si lee el texto, pero fallaría si lo escribe a mano en un filtro.
- i51 da un número negativo (-66.712.825,19): en febrero se adjudicó menos que en enero en servicios. La pregunta pide "febrero menos enero" para que el signo no quede abierto.
- Las cinco preguntas sin respuesta dependen de datos que la fuente publica pero que esta base no carga o no expone. i40 es la que más tienta: hay una columna de ayuda equivalente para los préstamos, pero la pregunta pide expresamente el principal y no la ayuda equivalente.

## Lo que usé fuera de la carpeta de trabajo

- El intérprete `/Users/autobot/Desktop/projects/boe-agent/.claude/worktrees/nervous-pike-0afa4f/.venv/bin/python`, siempre con `-I`, para ejecutar los scripts de esta carpeta.
- La base PostgreSQL en `127.0.0.1:55442/boe` como `boe_demo_chat`, siempre en solo lectura.

Nada más. No leí, listé ni busqué nada dentro del repositorio ni de sus worktrees, no ejecuté git, no busqué en la web y no abrí otros conjuntos de preguntas. Las instrucciones del proyecto remiten a `AGENTS.md`, pero no lo leí porque está dentro del repositorio; trabajé sin él.

## Archivos

- `inedito4.csv`: las 25 filas.
- `verificacion.txt`: filas de las dos ejecuciones de cada referencia, con su sha256 y "iguales".
- `preguntas.py`, `notas.py`, `build.py`: definen las preguntas y las notas, y generan los dos archivos anteriores. `q.py` y `run.py` sirvieron para explorar. `viewdefs.txt` y `resultados.json` son salidas intermedias.
