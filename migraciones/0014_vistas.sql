-- 0014_vistas.sql -- las tres vistas de servicio (S8): la superficie que
-- cualquiera puede agregar sin volver a escribir la regla de qué falta.
--
-- `v_concesion_rollup` es esa superficie para BDNS, y NO lleva `importe`.
-- `v_adjudicacion` es la misma para BOE, y no descarta ninguna adjudicación.
-- `v_cobertura` es la tabla de compañeras -- cuarentena, no atribuidos,
-- descartes, bandera blanda, días a oscuras y los dos nulos que las otras
-- dos vistas sirven -- publicada como numerador/denominador/población,
-- nunca como porcentaje.
--
-- El predicado de "adjudicatario sin clave" se define UNA sola vez, en
-- `v_adjudicacion.adjudicatario_sin_clave`, y `v_cobertura` lo lee de ahí:
-- la regla de la máscara protege a personas físicas y dos copias de ella
-- se comportan igual hasta el día exacto en que divergen.
--
-- Diseño: docs/superpowers/specs/2026-09-22-unidad-s8-vistas-design.md.
-- No se recomputa ninguna métrica aquí -- eso es P7
-- (docs/superpowers/specs/postproceso/IMPLEMENTATION-ORDER.md §P7); esta
-- migración publica las dos poblaciones sobre las que una métrica se
-- calculará y las compañeras que toda métrica tendrá que arrastrar.
--
-- ## Las dos poblaciones, y de cuál es cada cifra de este fichero
--
-- Población A -- la base de desarrollo de sólo lectura,
-- `postgresql://boe:boe@localhost:5433/boe`, migraciones `0001`-`0008`
-- aplicadas (BDNS, enero de 2025; NO tiene tabla de BOE), medida el
-- 2026-09-22:
--
--   41.170 filas VIGENTES de `concesion` (0 lápidas).
--   2.943 de 41.170 sin `nif_beneficiario` (7,148 %); 182.354,99 € de
--     733.729.335,83 € de `ayuda_equivalente` sin atribuir (0,0249 %).
--   0 de 41.170 con `ayuda_supera_importe` (bandera blanda).
--   0 filas en `cuarentena`.
--   271 filas de `l0_paginas` sobre 34 ventanas; descartes totales
--     2.428.540 / 2.470.568 (98,299 %); sólo enero (31 ventanas)
--     2.427.385 / 2.468.555 (98,332 %) -- dos poblaciones distintas, nunca
--     la misma cifra presentada dos veces.
--
-- Población B -- los 47 XML de `tests/fixtures/boe/anuncios/`, parseados
-- con `boe_agent.parseo.anuncios` (`anuncios_l1/3`), medida el 2026-09-22:
--
--   29 de 47 anuncios son formalizaciones; producen 30 filas de `contrato`.
--   0 de 30 quedan en cuarentena; 0 de 30 con `nif_adjudicatario` NULO
--     (sintético en los tests de la tarea 2 -- esta fixture no lo enseña);
--     4 de 30 con NIF ENMASCARADO (`****6603*`, 13,33 %) -- la misma cifra
--     que ya lleva el encabezado de `0010_l1_contratos.sql`, citada aquí
--     porque decide (d), no porque sea nueva.
--
-- Ningún BOE existe en base persistente alguna: toda cifra de contratos de
-- este fichero es una definición con una fixture detrás, nunca una lectura.
--
-- ## (a) Por qué las vistas viven en el flujo de migraciones
--
-- El runner de migraciones ya es lo único que toda orden aplica antes de
-- correr, y una vista fuera de ese flujo dependería de cuándo se ejecutó
-- por última vez el comando que la re-crea -- justamente la obsolescencia
-- que el §5 del diseño mide y rechaza (vista plana: 24,8 ms sobre 41.170
-- filas vigentes; no hay refresco que perseguir). El precio, pagado a
-- sabiendas: el cuerpo de una vista se congela igual que el resto del
-- fichero al aplicarse. Una corrección es una `0015`, y como
-- `CREATE OR REPLACE VIEW` en PostgreSQL sólo puede AÑADIR columnas al
-- final, quitar o reordenar una exige `DROP VIEW` + `CREATE VIEW` en ese
-- fichero futuro. Decisión DS8-1.
--
-- ## (b) Por qué `v_concesion_rollup` no lleva `importe`
--
-- `docs/superpowers/specs/storage/02-importes.md` §Enforcement: `importe`
-- es el valor facial y `ayuda_equivalente` la autoritativa, y sólo
-- coinciden en el 99,3 % de los casos medidos; en el peor caso registrado
-- agregar `importe` sobreestima el dinero público 16,7 veces. Publicar
-- `importe` en la superficie que "cualquiera puede agregar" es publicar la
-- cifra que aplasta esa garantía sin que el consumidor lo sepa. La regla de
-- columnas de esta vista es UNA frase, no una lista curada: toda columna de
-- dominio de `concesion` salvo `importe`, más `convocante_id` -- así el
-- test de conjunto cerrado (C1) puede sostenerla, y "se me olvidó excluir
-- `importe`" deja de ser un estado posible del fichero. Decisión DS8-6.
--
-- ## (c) Por qué el join al pagador es `LEFT` y va por `clave_grafia`
--
-- `convocante`/`convocante_grafia` son derivadas, recomputables, y hoy no
-- existen en ninguna base persistente: un `INNER JOIN` haría desaparecer el
-- dinero hasta que alguien corriera la proyección, que es el fallo que este
-- repositorio ya registró con otro nombre (S5, revisión de
-- `db/convocantes.py`). De ahí el `LEFT`.
--
-- La igualdad es contra `g.clave_grafia`, con el triple de la concesión
-- codificado EXACTAMENTE como lo codifica la columna generada de `0012`
-- (`E'\x1F'` entre niveles, `E'\x1E'` por el nivel que la fuente no
-- publicó). Tres `IS NOT DISTINCT FROM` sobre `nivel1`/`nivel2`/`nivel3`
-- dicen lo mismo -- los 251 pagadores de enero con `nivel3` NULO (12 de los
-- 421 convocantes) encuentran pareja con las dos formas--, pero con tres
-- comparaciones el planner sólo puede hashear por `nivel1` y las otras dos
-- caen a un `Join Filter` fila a fila. Medido en contenedor sobre 41.170
-- filas vigentes sintéticas con un solo `nivel1` y 832
-- grafías --el peor caso de esa forma, no la población A, que tiene cuatro
-- primeros niveles--: `Rows Removed by Join Filter: 17.106.135` y 2.083 ms,
-- frente a 20,5 ms y NINGÚN par descartado con la igualdad única. Ésta cae
-- sobre el índice UNIQUE `convocante_grafia_por_triple`, que es el que
-- `0012` dice haber creado para este join, con las mismas semánticas de
-- NULO.
--
-- El precio, dicho: la codificación vive ahora en dos sitios, aquí y en
-- `0012`. Lo que impide que diverjan es un test que lee los dos textos y
-- compara las dos expresiones sobre una fila con `nivel3` NULO y otra con
-- los tres niveles (`tests/db/test_vistas_esquema.py`), no la confianza.
--
-- ## (d) Por qué `v_adjudicacion` no filtra `nif_adjudicatario IS NOT NULL`
--
-- La frase de `01-model.md` ("lots where `nif_adjudicatario IS NOT NULL`")
-- se escribió sobre una tabla `lote` que no existe, donde un adjudicatario
-- nulo significaba un lote DESIERTO. En `contrato`, que es lo que esta
-- unidad construyó, una fila ES una adjudicación -- `adjudicatario_raw` es
-- `NOT NULL` y un lote sin adjudicar nunca llega a ser fila -- y un NIF
-- nulo o enmascarado sólo dice que la fuente no publicó una clave usable.
-- Medido: 0 de 30 filas de la fixtura se perderían con ese filtro y 4 de 30
-- llevan máscara, así que el filtro sería un descarte silencioso de
-- adjudicaciones que este corpus no puede enseñar a ver. Decisión DS8-2.
--
-- ## (e) Por qué `dominio_politica` no se coalesce
--
-- NULO (sin comprador, o `organo` aún no proyectada), `0` (comprador cuyo
-- `departamento_codigo` no tiene fila en `datos/dominio_politica.csv` --
-- el "no mapeado" explícito de S7) y `> 0` (mapeado) son tres respuestas
-- distintas. `coalesce(o.dominio_politica, 0)` metería "nunca se miró"
-- dentro de "se miró y no se encontró nada", que es exactamente la
-- distinción para la que S7 construyó el centinela. Decisión DS8-3.
--
-- ## (f) Por qué `v_cobertura` no publica ningún porcentaje
--
-- `Cuota.porcentaje` en `db/entidades.py` devuelve `None` sobre un
-- denominador cero "porque una cuota sobre una población vacía no es un
-- 0 %". Una vista no puede devolver `None` en una columna `float` sin
-- invitar a un `0.0` silencioso, así que esta vista publica el par
-- numerador/denominador y nunca el cociente: cada consumidor divide, y por
-- tanto cada consumidor tiene que mirar el denominador. Decisión DS8-4.
--
-- ## (g) Por qué `v_cobertura` es alta y `ventana` es nulable
--
-- Una fila ancha de tasas convertiría cada cifra nueva en un cambio de
-- esquema -- y en un flujo de migraciones con checksum, un cambio de
-- esquema es un fichero nuevo. La forma alta hace de una cifra nueva una
-- fila más en el `CREATE OR REPLACE` de una migración futura.
-- `ventana IS NULL` significa "toda la población vigente actual";
-- `ventana` con valor es el mismo libro a grano diario. Las dos filas NUNCA
-- se suman juntas -- son el mismo hecho a dos granos, no dos hechos.
-- Decisión DS8-5.
--
-- ## (h) Por qué `ventana` nunca se convierte a `date`
--
-- `l0_paginas.ventana` no lleva la CHECK de fecha ISO que sí llevan sus
-- cuatro hermanas (`cuarentena`, `l0_documentos`, `observaciones_boe`,
-- `contrato_cuarentena`): `'2025-01-01/2025-01-31'` es un valor legal ahí
-- hoy. Convertir ese valor a tipo fecha (un cast que este fichero no usa en
-- ningún sitio) convertiría un valor legal en un error de tiempo de
-- ejecución dentro de una vista de servicio. `ventana` se sirve como
-- `text`, siempre.
--
-- ## (i) Lo que falta a propósito, en una sola lista
--
-- Sin fila de bandera blanda para contratos: `contrato` tiene una sola
-- columna de dinero (`importe_adjudicacion`), así que la bandera no tiene
-- segunda columna con la que compararse -- un `0/30` afirmaría que la
-- comprobación se hizo. Sin fila de descartes para BOE: `07-layers.md`
-- hace de L0 de BOE bytes crudos sin filtro de borde, así que
-- `l0_documentos` no tiene `registros_descartados` que sumar; su análogo es
-- la fila "completitud del sumario". Sin `finalidad`: la columna no existe
-- en `concesion` (`id_convocatoria` la llevará cuando se ingieran
-- convocatorias, `0007`). Sin reconciliación: necesita red, y la posee
-- `comandos/conciliacion.py`, de sólo lectura. Sin ninguna de las cuotas
-- cuya definición única ya vive en `db/convocantes.py`, `db/organos.py`,
-- `db/entidades.py` o `comandos/conciliacion.py` -- copiarlas aquí sería
-- una segunda definición que puede divergir de la primera. Diseño §4.2 y
-- §4.3.

--
-- ## (j) Por qué el denominador de la cuarentena de contratos cuenta
-- anuncios distintos
--
-- La población que esa fila nombra son ANUNCIOS intentados, y los dos
-- sumandos no están en el mismo grano: `contrato` es una fila por
-- adjudicación (`(documento_id, lote)`, índice `contrato_vigente_unico`) y
-- `contrato_cuarentena` una fila por anuncio. Sumar `count(*)` de la
-- primera a `count(*)` de la segunda infla el denominador con cada lote y
-- hace que la cuarentena parezca menor cuanto más troceados vengan los
-- anuncios que SÍ se entendieron. `count(DISTINCT documento_id)` pone las
-- dos mitades en anuncios. Medido en la fixtura: 27 de los 47 anuncios no
-- declaran lote, así que sobre ELLA las dos formas coinciden -- que es
-- exactamente por qué este corpus no puede enseñar el defecto y hace falta
-- una fila sintética con tres lotes.
--
-- ## (k) Por qué el filtro de `declarados` va FUERA del `DISTINCT ON`
--
-- `0011` deja `declarados` a NULL en los dos desenlaces que no traen
-- declaración: `'sin_edicion'` (4 de los 31 días de enero) y `'fallo'`. Con
-- el filtro DENTRO de la subconsulta, el `DISTINCT ON` elige la última
-- observación CON cifras en vez de la última observación: un 3/5 de la
-- mañana se publicaría como el estado del día aunque la observación de la
-- tarde fuese un fallo, y el día a oscuras no aparecería en ninguna fila
-- de la vista. Fuera, se toma la última y punto; la que no
-- trae denominador no se sirve -- `v_cobertura` no publica una cifra sin
-- par, y un `numerador 0 / denominador NULL` sería justo eso.
--
-- Lo que la hace visible es la fila de al lado, 'ventanas cuya última
-- observación es fallo': numerador las ventanas cuya última observación se
-- cayó, denominador las ventanas observadas. Un día a oscuras deja de ser
-- una ausencia y pasa a ser una cifra, que es lo mismo que `0011` hizo por
-- `sin_edicion` un piso más abajo. No cubre `'sin_edicion'`: un domingo sin
-- edición no es un día perdido, y contarlo aquí volvería a mezclar los dos
-- hechos que aquella tabla existe para separar.
--
-- ## (l) Por qué 'comprador sin dominio mapeado' sólo mira órganos con
-- contratos vigentes
--
-- `db/organos.py` conserva la fila de un órgano que deja de llevar
-- contratos vigentes y le pone `contratos_vigentes = 0` (nada se borra
-- nunca). Su población, `POBLACION_ORGANOS`, es "órganos vigentes de esta
-- pasada", y ésa es la que esta fila dice publicar: sin el
-- `contratos_vigentes > 0` el denominador iría creciendo con cada órgano
-- retenido y la cifra mediría la historia de la dimensión en vez de su
-- estado. La alternativa era renombrar la población a "órganos conocidos"
-- --el otro denominador que `db/organos.py` sí nombra-- y se descarta:
-- el nombre que ya estaba escrito es el que dice la verdad.
--
-- ## (m) Las dos compañeras de los nulos SERVIDOS
--
-- Las dos vistas de servicio publican un NULO que significa algo, y cada
-- uno necesita una cifra que diga sobre cuántas filas pasa.
-- `v_concesion_rollup.convocante_id` NULO es "la dimensión de pagador no
-- conoce este triple"; `v_adjudicacion.dominio_politica` NULO con
-- `nif_organo` presente es "la dimensión de comprador no conoce este NIF"
-- (`organo.dominio_politica` es `NOT NULL` en `0013`, así que el NULO sólo
-- puede venir del `LEFT JOIN`). Las dos se leen de la vista que las sirve,
-- no de una segunda consulta: el apartado (e) decide que esos tres estados
-- no se colapsan, y una compañera es lo que hace esa decisión auditable.
--
-- Ninguna de las dos es una cuota que ya viva en Python. `db/organos.py`
-- publica "contratos vigentes CON comprador sobre contratos vigentes", que
-- es si el anuncio trae NIF; ésta es si ese NIF tiene fila en la dimensión.
-- Son dos preguntas distintas y ninguna se deduce de la otra.

CREATE VIEW v_concesion_rollup AS
SELECT c.id,
       c.cod_concesion,
       c.fecha_concesion,
       c.fecha_alta,
       c.nif_beneficiario,
       c.beneficiario_raw,
       c.id_persona,
       c.ayuda_equivalente,          -- la única columna de dinero de esta vista
       c.ayuda_supera_importe,       -- la bandera blanda viaja con la fila
       c.instrumento,
       c.instrumento_raw,
       c.id_convocatoria,
       c.numero_convocatoria,
       c.convocatoria,
       c.descripcion_cooficial,
       c.nivel1, c.nivel2, c.nivel3,
       c.codigo_invente,
       g.convocante_id,              -- NULL = la dimensión aún no se ha proyectado
       c.tiene_proyecto,
       c.url_br
FROM concesion AS c
LEFT JOIN convocante_grafia AS g
       ON c.nivel1 || E'\x1F' ||
          coalesce(c.nivel2, E'\x1E') || E'\x1F' ||
          coalesce(c.nivel3, E'\x1E') = g.clave_grafia
WHERE c.valid_to IS NULL;

CREATE VIEW v_adjudicacion AS
SELECT k.documento_id,
       k.lote,
       k.adjudicatario_raw,
       k.nif_adjudicatario,
       (k.nif_adjudicatario IS NULL
        OR k.nif_adjudicatario LIKE '%*%')  AS adjudicatario_sin_clave,
       k.importe_adjudicacion,
       k.nif_organo,
       k.organo_raw,
       k.nuts_organo,
       k.departamento_codigo,
       k.departamento_raw,
       o.dominio_politica                   -- NULL = sin fila en `organo`; 0 = sin mapear
FROM contrato AS k
LEFT JOIN organo AS o ON o.nif_organo = k.nif_organo
WHERE k.valid_to IS NULL;

CREATE VIEW v_cobertura (libro, figura, ventana, numerador, denominador, poblacion) AS
-- ---------------------------------------------------------------- concesiones
SELECT 'concesiones', 'cuarentena', NULL::text,
       (SELECT count(*) FROM cuarentena WHERE resuelta_en IS NULL)::numeric,
       ((SELECT count(*) FROM concesion WHERE valid_to IS NULL)
        + (SELECT count(*) FROM cuarentena WHERE resuelta_en IS NULL))::numeric,
       'registros de BDNS intentados (concesiones vigentes + cuarentena abierta)'
UNION ALL
SELECT 'concesiones', 'no atribuidos', NULL,
       count(*) FILTER (WHERE nif_beneficiario IS NULL)::numeric,
       count(*)::numeric,
       'concesiones vigentes'
  FROM concesion WHERE valid_to IS NULL
UNION ALL
SELECT 'concesiones', 'dinero no atribuido', NULL,
       coalesce(sum(ayuda_equivalente) FILTER (WHERE nif_beneficiario IS NULL), 0),
       coalesce(sum(ayuda_equivalente), 0),
       'euros de ayuda_equivalente vigentes'
  FROM concesion WHERE valid_to IS NULL
UNION ALL
SELECT 'concesiones', 'bandera blanda', NULL,
       count(*) FILTER (WHERE ayuda_supera_importe)::numeric,
       count(*)::numeric,
       'concesiones vigentes'
  FROM concesion WHERE valid_to IS NULL
UNION ALL
SELECT 'concesiones', 'descartes de L0', NULL,
       coalesce(sum(registros_descartados), 0)::numeric,
       coalesce(sum(registros + registros_descartados), 0)::numeric,
       'registros recibidos de BDNS'
  FROM l0_paginas
UNION ALL
SELECT 'concesiones', 'descartes de L0', ventana,        -- el mismo grano del libro diario
       sum(registros_descartados)::numeric,
       sum(registros + registros_descartados)::numeric,
       'registros recibidos de BDNS en la ventana'
  FROM l0_paginas GROUP BY ventana
-- ------------------------------------------------------------------ contratos
UNION ALL
SELECT 'contratos', 'cuarentena', NULL,
       (SELECT count(*) FROM contrato_cuarentena WHERE resuelta_en IS NULL)::numeric,
       ((SELECT count(DISTINCT documento_id) FROM contrato WHERE valid_to IS NULL)
        + (SELECT count(*) FROM contrato_cuarentena WHERE resuelta_en IS NULL))::numeric,
       'anuncios del BOE intentados (anuncios con contrato vigente + cuarentena abierta)'
UNION ALL
SELECT 'contratos', 'adjudicatario sin clave', NULL,
       count(*) FILTER (WHERE adjudicatario_sin_clave)::numeric,
       count(*)::numeric,
       'contratos vigentes'
  FROM v_adjudicacion
UNION ALL
SELECT 'contratos', 'dinero sin clave', NULL,
       coalesce(sum(importe_adjudicacion) FILTER (WHERE adjudicatario_sin_clave), 0),
       coalesce(sum(importe_adjudicacion), 0),
       'euros adjudicados vigentes'
  FROM v_adjudicacion
UNION ALL
SELECT 'contratos', 'comprador sin dominio mapeado', NULL,
       count(*) FILTER (WHERE dominio_politica = 0)::numeric,
       count(*)::numeric,
       'organos vigentes'
  FROM organo WHERE contratos_vigentes > 0
UNION ALL
SELECT 'contratos', 'completitud del sumario', ventana,
       almacenados::numeric, declarados::numeric,
       'anuncios 5A declarados por el sumario de la ventana'
  FROM (SELECT DISTINCT ON (ventana) ventana, declarados, almacenados
          FROM observaciones_boe
         ORDER BY ventana, observado_en DESC) AS u
 WHERE declarados IS NOT NULL          -- el filtro va FUERA: ver (k)
UNION ALL
SELECT 'contratos', 'ventanas cuya última observación es fallo', NULL,
       count(*) FILTER (WHERE desenlace = 'fallo')::numeric,
       count(*)::numeric,
       'ventanas del BOE observadas'
  FROM (SELECT DISTINCT ON (ventana) ventana, desenlace
          FROM observaciones_boe
         ORDER BY ventana, observado_en DESC) AS d
-- ------------------------------------------- compañeras de los nulos servidos
UNION ALL
SELECT 'concesiones', 'sin convocante en la dimension', NULL,
       count(*) FILTER (WHERE convocante_id IS NULL)::numeric,
       count(*)::numeric,
       'concesiones vigentes'
  FROM v_concesion_rollup
UNION ALL
SELECT 'contratos', 'comprador sin fila en organo', NULL,
       count(*) FILTER (WHERE nif_organo IS NOT NULL
                          AND dominio_politica IS NULL)::numeric,
       count(*)::numeric,
       'contratos vigentes'
  FROM v_adjudicacion;
