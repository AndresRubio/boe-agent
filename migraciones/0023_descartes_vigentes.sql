-- 0023_descartes_vigentes.sql -- `descartes de L0` cuenta cada página UNA
-- vez: la última recogida de cada página del recorte vigente de su ventana,
-- no cada recogida. Las dos filas de `v_cobertura` (la de toda la población
-- y la de cada ventana) cambian de `FROM`; nada más cambia. Ni una tabla, ni
-- una columna.
--
-- Diseño: `docs/superpowers/specs/2026-09-23-unidad-s8b-descartes-design.md`
-- (§1 medido, §2 el grano, §3 la subconsulta, §4 criterios S8b-C1..C6).
--
-- ## (a) El defecto, medido
--
-- `l0_paginas` es append-only y guarda una página otra vez cada vez que se
-- vuelve a pedir. Las dos filas `descartes de L0` (desde `0014`, copiadas
-- tal cual por `0016`, `0017`, `0020`, `0021` y `0022`) sumaban
-- `registros_descartados` y `registros + registros_descartados` sobre TODAS
-- las filas, así que una página re-pedida contaba una vez por recogida.
--
-- En 5433, lectura sólo (`BEGIN READ ONLY`, 2026-09-23): 321 filas en
-- `l0_paginas` para 270 páginas distintas; 51 páginas guardadas dos veces,
-- ninguna tres. La fila total leía 2.880.491 / 2.931.013; con esta
-- migración lee 2.428.117 / 2.469.875, y 2.469.875 es también la suma del
-- último `total_elements` de cada ventana, medida por otra consulta. De las
-- 51, 50 son las páginas de seis días de enero de 2025 que la primera pasada
-- real de la cola (`cola procesar bdns`, 2026-09-23) volvió a pedir porque
-- la fuente se había movido (`repaginada`: un recorte nuevo se escribe
-- entero, también las páginas que no cambiaron); la otra es la página 0 del
-- día de la fixture 2026-09-04, guardada dos veces el 2026-09-12 con 19 s
-- de diferencia y el mismo `content_hash`. Por esa página, la cifra que S8
-- midió el 2026-09-22 ya iba inflada en 422 / 700.
--
-- ## (b) Por página y no por recogida
--
-- La población es "registros recibidos de BDNS": los registros que la
-- fuente tiene para el día tal y como se recibieron por última vez, no las
-- entregas. La casa ya tiene esa definición en un sitio,
-- `paginas_redactadas.cobertura()` ("de los N registros de este día, M eran
-- personas físicas", `ingestion/05-scope-rules.md`), y deduplica; la vista
-- era una segunda copia de la misma cifra y había divergido. Contada por
-- recogida, la cifra crecería con cada re-pasada nuestra: mediría nuestras
-- peticiones, no la población. El porcentaje lo escondía (98,276 % frente a
-- 98,309 %); el par absoluto iba 461.138 registros por encima.
--
-- ## (c) Los tres pasos de `_recorte_vigente`, y los dos que el SQL puede dar
--
--   1. El recorte vigente: el `page_size` de la última observación de cada
--      `(fuente, endpoint, ventana)`. Dos `page_size` son dos particiones de
--      la misma población, no dos versiones. Aquí es la subconsulta `r`.
--   2. La última observación de cada página de ese recorte, con el mismo
--      desempate (`fetched_at DESC, id DESC`). Aquí es el `DISTINCT ON`
--      exterior.
--   3. Cuadrar contra `total_elements` y negarse si no cuadra
--      (`CoberturaIrreconciliable`). Una vista no puede negarse: suma lo que
--      el recorte tiene. Hoy 0 de 34 ventanas están en ese caso.
--
-- `fuente` y `endpoint` van en las dos claves, como en Python, donde son
-- argumentos: sin ellos, dos páginas de dos `endpoint` con la misma
-- `(ventana, pagina)` se deduplicarían entre sí y la corrección inventaría
-- una pérdida que la vista de antes no tenía.
--
-- ## (d) Por qué `v_cobertura` se re-crea entera, y qué cambia esta vez
--
-- `CREATE OR REPLACE VIEW` redefine la vista entera: el cuerpo de `0022` va
-- aquí carácter por carácter. Hasta ahora cada re-creación sólo AÑADÍA filas
-- detrás (`0016`, `0017`, `0020`, `0021`, `0022`); ésta es la primera que
-- cambia filas que ya se servían, y cambia exactamente dos `FROM`: cada
-- `FROM l0_paginas` de `descartes de L0` pasa a ser la misma subconsulta
-- `AS l0`, escrita dos veces en vez de en una vista auxiliar (una vista
-- `v_*` nueva caería bajo C13 y el barrido de `test_mascara`, superficie que
-- este arreglo no necesita). Las poblaciones, el `GROUP BY ventana` y el
-- comentario del grano no se mueven. `tests/db/test_descartes_vigentes_texto.py`
-- ata que las dos copias son idénticas y que, devolviendo `l0_paginas` a su
-- sitio, sale el cuerpo de `0022` exacto.

CREATE OR REPLACE VIEW v_cobertura (libro, figura, ventana, numerador, denominador, poblacion) AS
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
  FROM (SELECT DISTINCT ON (p.fuente, p.endpoint, p.ventana, p.pagina)
               p.ventana, p.registros, p.registros_descartados
          FROM l0_paginas p
          JOIN (SELECT DISTINCT ON (fuente, endpoint, ventana)
                       fuente, endpoint, ventana, page_size
                  FROM l0_paginas
                 ORDER BY fuente, endpoint, ventana, fetched_at DESC, id DESC) AS r
               USING (fuente, endpoint, ventana, page_size)
         ORDER BY p.fuente, p.endpoint, p.ventana, p.pagina, p.fetched_at DESC, p.id DESC) AS l0
UNION ALL
SELECT 'concesiones', 'descartes de L0', ventana,        -- el mismo grano del libro diario
       sum(registros_descartados)::numeric,
       sum(registros + registros_descartados)::numeric,
       'registros recibidos de BDNS en la ventana'
  FROM (SELECT DISTINCT ON (p.fuente, p.endpoint, p.ventana, p.pagina)
               p.ventana, p.registros, p.registros_descartados
          FROM l0_paginas p
          JOIN (SELECT DISTINCT ON (fuente, endpoint, ventana)
                       fuente, endpoint, ventana, page_size
                  FROM l0_paginas
                 ORDER BY fuente, endpoint, ventana, fetched_at DESC, id DESC) AS r
               USING (fuente, endpoint, ventana, page_size)
         ORDER BY p.fuente, p.endpoint, p.ventana, p.pagina, p.fetched_at DESC, p.id DESC) AS l0 GROUP BY ventana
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
  FROM v_adjudicacion
-- ------------------------------------------------ tipo de entidad (0016, P1)
UNION ALL
SELECT 'concesiones', 'beneficiario sin tipo de entidad', NULL,
       count(*) FILTER (WHERE tipo_entidad = 'sin_clasificar')::numeric,
       count(*)::numeric,
       'entidades con NIF'
  FROM entidad WHERE nif IS NOT NULL
UNION ALL
SELECT 'concesiones', 'dinero de beneficiario sin tipo', NULL,
       coalesce(sum(c.ayuda_equivalente) FILTER (WHERE e.tipo_entidad = 'sin_clasificar'), 0),
       coalesce(sum(c.ayuda_equivalente), 0),
       'euros de ayuda_equivalente vigentes con fila en entidad'
  FROM concesion c JOIN entidad e ON e.nif = c.nif_beneficiario
 WHERE c.valid_to IS NULL
UNION ALL
SELECT 'concesiones', 'beneficiario sin fila en entidad', NULL,
       count(*) FILTER (WHERE e.nif IS NULL)::numeric,
       count(*)::numeric,
       'concesiones vigentes con NIF'
  FROM concesion c LEFT JOIN entidad e ON e.nif = c.nif_beneficiario
 WHERE c.valid_to IS NULL AND c.nif_beneficiario IS NOT NULL
-- ------------------------------------------ retraso de publicación (0017, P2)
UNION ALL
SELECT 'concesiones', 'retraso negativo', NULL,
       count(*) FILTER (WHERE retraso_publicacion < 0)::numeric,
       count(*)::numeric,
       'concesiones vigentes'
  FROM concesion WHERE valid_to IS NULL
UNION ALL
SELECT 'concesiones', 'ventanas del mes barridas', mes,   -- al grano del mes: ver (g)
       ventanas_barridas::numeric,
       dias_del_mes::numeric,
       'dias del mes de concesion'
  FROM v_ventanas_barridas
-- --------------------------- compañera del comprador ausente (0019, P7)
-- `comprador sin fila en organo` cuenta sólo contratos CON `nif_organo`;
-- el contrato que no publica comprador quedaba sin fila aquí y sólo tenía
-- su cuota en `db/organos.py`. `v_metrica_concentracion_organo` y el eje
-- `dominio_politica` de `v_metrica_composicion` lo dejan fuera, así que
-- necesita compañera.
UNION ALL
SELECT 'contratos', 'contrato sin comprador', NULL,
       count(*) FILTER (WHERE nif_organo IS NULL)::numeric,
       count(*)::numeric,
       'contratos vigentes'
  FROM v_adjudicacion
-- ------------------------------------------ la cola de trabajo (0021, O1)
-- Un día que agotó `MAXIMO_INTENTOS` queda en `dead_letter` y no se borra;
-- ésta es la cifra que lo hace visible, por libro. Denominador: todas las
-- filas de la fuente, sea cual sea su estado.
UNION ALL
SELECT 'concesiones', 'dias en dead_letter', NULL,
       count(*) FILTER (WHERE estado = 'dead_letter')::numeric,
       count(*)::numeric,
       'dias encolados de BDNS'
  FROM cola_de_trabajo WHERE fuente = 'bdns'
UNION ALL
SELECT 'contratos', 'dias en dead_letter', NULL,
       count(*) FILTER (WHERE estado = 'dead_letter')::numeric,
       count(*)::numeric,
       'dias encolados del BOE'
  FROM cola_de_trabajo WHERE fuente = 'boe'
-- --------------------------------------------- lo retirado (0022, D6-3)
UNION ALL
SELECT 'concesiones', 'registros retirados', NULL,
       count(*) FILTER (WHERE NOT vigente)::numeric,
       count(*)::numeric,
       'registros de BDNS vistos alguna vez (cod_concesion distintos)'
  FROM (SELECT cod_concesion, bool_or(valid_to IS NULL) AS vigente
          FROM concesion GROUP BY cod_concesion) AS r
UNION ALL
SELECT 'concesiones', 'dinero retirado', NULL,
       coalesce(sum(ayuda_equivalente) FILTER (WHERE NOT vigente), 0),
       coalesce(sum(ayuda_equivalente), 0),
       'euros de ayuda_equivalente de la ultima version de cada registro visto'
  FROM (SELECT DISTINCT ON (cod_concesion) ayuda_equivalente,
               bool_or(valid_to IS NULL) OVER (PARTITION BY cod_concesion) AS vigente
          FROM concesion ORDER BY cod_concesion, valid_from DESC) AS u
UNION ALL
SELECT 'contratos', 'registros retirados', NULL,
       count(*) FILTER (WHERE NOT vigente)::numeric,
       count(*)::numeric,
       'adjudicaciones del BOE vistas alguna vez (documento y lote distintos)'
  FROM (SELECT documento_id, coalesce(lote, '-') AS lote, bool_or(valid_to IS NULL) AS vigente
          FROM contrato GROUP BY documento_id, coalesce(lote, '-')) AS r
UNION ALL
SELECT 'contratos', 'dinero retirado', NULL,
       coalesce(sum(importe_adjudicacion) FILTER (WHERE NOT vigente), 0),
       coalesce(sum(importe_adjudicacion), 0),
       'euros de importe_adjudicacion de la ultima version de cada adjudicacion vista'
  FROM (SELECT DISTINCT ON (documento_id, coalesce(lote, '-')) importe_adjudicacion,
               bool_or(valid_to IS NULL) OVER (PARTITION BY documento_id, coalesce(lote, '-')) AS vigente
          FROM contrato ORDER BY documento_id, coalesce(lote, '-'), valid_from DESC) AS u;
