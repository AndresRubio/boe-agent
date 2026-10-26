-- 0040_cobertura_barata.sql -- `v_cobertura` da las mismas filas leyendo cada
-- fuente una vez (CH-2 en `pendientes.md`).
--
-- ## (a) Lo medido
--
-- En un clon de 5433 con 2025 entero (1.007.532 concesiones vigentes, 2026-10-26),
-- la lectura de las compañeras de concesiones que hace el chat (`ejecucion.
-- CONSULTA_COBERTURA`) tardaba 16,4-20,2 s. `concesion` ocupa 893 MB y la vista
-- la recorría entera unas doce veces (1.451.278 bloques leídos), y dos figuras
-- deduplicaban un millón de claves de texto en disco: `cuarentena` (el
-- denominador, un `UNION` de cada vigente con la cuarentena) y `ventanas de L0
-- sin reflejo en L1` (el mismo `UNION` por ventana). Además, el JIT de PostgreSQL
-- compilaba unas mil funciones en 4-5 s antes de leer una fila; eso no lo arregla
-- una vista: `db/conexion.conectar` lo apaga desde la misma rama.
--
-- ## (b) Las dos figuras del `UNION`: A + B - A∩B
--
-- A son los pares (día, 'id:' || id) de las vigentes; B, los pares (ventana,
-- clave) de la cuarentena abierta. A no repite par: `concesion_id_actual_idx`
-- es único sobre `id` entre las vigentes. Un par de B está en A sólo si su
-- clave es 'id:' || id_origen (una clave 'l0:...' nunca empieza por 'id:') y
-- hay una vigente con ese `id` cuyo día escrito es la ventana. Así
-- |A ∪ B| = |A| + |B| - |A ∩ B|: |A| sale del índice de `fecha_concesion` sin
-- tocar la tabla, y B y A ∩ B son unos cientos de filas. Con periodo, A lleva
-- el filtro de fecha y B el de ventana, como en `0036`, y A ∩ B los dos.
--
-- ## (c) Seis figuras de las vigentes, una lectura
--
-- `no atribuidos`, `dinero no atribuido`, `bandera blanda`, `retraso negativo`,
-- `dinero de beneficiario sin tipo` y `beneficiario sin fila en entidad` salen
-- de un solo agregado, `vigentes`. El `LEFT JOIN entidad` no multiplica filas:
-- `entidad.clave` es 'nif:' || nif cuando hay NIF y es la clave primaria, así
-- que cada NIF tiene a lo sumo una fila. Las cuatro figuras que no miraban
-- `entidad` cuentan lo mismo, y las dos que sí, con `FILTER`, suman las mismas
-- filas que su `JOIN` de `0036` (la escala de `numeric` incluida). Sin periodo,
-- la condición de fecha va detrás de un `OR` que la deja fuera del índice: un
-- recorrido secuencial cuesta 0,3 s y el índice, 1 s.
--
-- ## (d) Lo retirado, una lectura
--
-- `registros retirados` y `dinero retirado` salen del mismo `DISTINCT ON
-- (cod_concesion)` de `0031`. Sin periodo, `0036` contaba los registros con un
-- `GROUP BY cod_concesion`, que da los mismos grupos. El índice
-- `concesion_por_codigo_idx` sigue el orden de ese `DISTINCT ON` y lleva las
-- columnas que lee, así que la lectura no ordena un millón de filas en disco
-- (3,5 s → 1,2 s en el clon). Cuesta 74 MB y una entrada más por versión escrita.
--
-- ## (e) La ruta, una lectura
--
-- `convocatoria sin ruta clasificada` y `dinero de convocatoria sin ruta` leen
-- los dos brazos de `0036` una vez, en `rutas`.
--
-- ## (f) Lo que no cambia
--
-- Las columnas, las filas y cada valor: en el clon, la vista de `0036` y ésta
-- dieron las mismas filas, con `numerador` y `denominador` comparados como
-- texto, sin periodo y con seis periodos, y otra vez tras añadir en una
-- transacción cuarentenas que solapan vigentes, dos vigentes con el mismo
-- `cod_concesion`, registros retirados, una versión cerrada con el mismo
-- `valid_from` que la vigente e importes con tres decimales. Las ramas de
-- `0036` que no se nombran arriba se copian tal cual. Los tres `WITH ...
-- MATERIALIZED` se calculan una vez y sólo si una rama que los lee se ejecuta:
-- quien filtra por `libro` o por `figura` sigue sin pagar lo que no lee. El
-- orden de las filas cambia, y todos los lectores ordenan. Ninguna otra vista ni
-- tabla, y esta migración no escribe datos.

CREATE INDEX concesion_por_codigo_idx
    ON concesion (cod_concesion, valid_from DESC, version_id DESC)
    INCLUDE (valid_to, ayuda_equivalente, fecha_concesion);

CREATE OR REPLACE VIEW v_cobertura (libro, figura, ventana, numerador, denominador, poblacion) AS
WITH vigentes AS MATERIALIZED (                     -- (c): seis figuras, una lectura
  SELECT count(*) AS vigentes,
         count(*) FILTER (WHERE c.nif_beneficiario IS NULL) AS sin_nif,
         coalesce(sum(c.ayuda_equivalente), 0) AS euros,
         coalesce(sum(c.ayuda_equivalente) FILTER (WHERE c.nif_beneficiario IS NULL), 0) AS euros_sin_nif,
         count(*) FILTER (WHERE c.ayuda_supera_importe) AS bandera,
         count(*) FILTER (WHERE c.retraso_publicacion < 0) AS retraso_negativo,
         coalesce(sum(c.ayuda_equivalente) FILTER (WHERE e.nif IS NOT NULL), 0) AS euros_con_fila,
         coalesce(sum(c.ayuda_equivalente) FILTER (WHERE e.tipo_entidad = 'sin_clasificar'), 0) AS euros_sin_tipo,
         count(*) FILTER (WHERE c.nif_beneficiario IS NOT NULL) AS con_nif,
         count(*) FILTER (WHERE c.nif_beneficiario IS NOT NULL AND e.nif IS NULL) AS sin_fila
    FROM concesion c
    LEFT JOIN entidad e ON e.nif = c.nif_beneficiario   -- a lo sumo una: `clave` es 'nif:' || nif
   WHERE c.valid_to IS NULL
     AND ((SELECT desde IS NULL AND hasta IS NULL FROM v_periodo)   -- sin periodo, sin índice
          OR (c.fecha_concesion >= coalesce((SELECT desde FROM v_periodo), '-infinity'::date)
          AND c.fecha_concesion < coalesce((SELECT hasta FROM v_periodo), 'infinity'::date)))
), retirados AS MATERIALIZED (                          -- (d): las dos figuras, una lectura
  SELECT count(*) FILTER (WHERE NOT vigente) AS retirados,
         count(*) AS vistos,
         coalesce(sum(ayuda_equivalente) FILTER (WHERE NOT vigente), 0) AS euros_retirados,
         coalesce(sum(ayuda_equivalente), 0) AS euros
    FROM (SELECT DISTINCT ON (cod_concesion) ayuda_equivalente, fecha_concesion,
                 bool_or(valid_to IS NULL) OVER (PARTITION BY cod_concesion) AS vigente
            FROM concesion ORDER BY cod_concesion, valid_from DESC, version_id DESC) AS u
   WHERE fecha_concesion >= coalesce((SELECT desde FROM v_periodo), '-infinity'::date)
     AND fecha_concesion < coalesce((SELECT hasta FROM v_periodo), 'infinity'::date)
), rutas AS MATERIALIZED (                              -- (e): las dos figuras, una lectura
  SELECT count(*) FILTER (WHERE clase IS NULL) AS sin_ruta,
         count(*) AS convocatorias,
         coalesce(sum(euros) FILTER (WHERE clase IS NULL), 0) AS euros_sin_ruta,
         coalesce(sum(euros), 0) AS euros
    FROM (SELECT clase, euros
            FROM v_ruta_convocatoria
           WHERE (SELECT desde IS NULL AND hasta IS NULL FROM v_periodo)
          UNION ALL
          SELECT r.clase, g.euros
            FROM (SELECT id_convocatoria, nivel1, sum(ayuda_equivalente) AS euros
                    FROM v_concesion_rollup
                   WHERE fecha_concesion >= coalesce((SELECT desde FROM v_periodo), '-infinity'::date)
                     AND fecha_concesion < coalesce((SELECT hasta FROM v_periodo), 'infinity'::date)
                   GROUP BY id_convocatoria, nivel1) AS g
            LEFT JOIN (SELECT DISTINCT id_convocatoria, clase FROM v_ruta_convocatoria) AS r
                   ON r.id_convocatoria = g.id_convocatoria
           WHERE NOT (SELECT desde IS NULL AND hasta IS NULL FROM v_periodo)) AS v
)
-- ---------------------------------------------------------------- concesiones
SELECT 'concesiones', 'cuarentena', NULL::text,          -- `0032` (B3): un registro, una vez
       (SELECT count(*)
          FROM (SELECT DISTINCT ventana,
                       coalesce('id:' || id_origen, 'l0:' || page_size || '/' || pagina
                                || '/' || fetched_at || '/' || posicion)
                  FROM cuarentena
                 WHERE resuelta_en IS NULL
                   AND ((SELECT desde FROM v_periodo) IS NULL
                        OR ventana >= to_char((SELECT desde FROM v_periodo), 'YYYY-MM-DD') COLLATE "C")
                   AND ((SELECT hasta FROM v_periodo) IS NULL
                        OR ventana < to_char((SELECT hasta FROM v_periodo), 'YYYY-MM-DD') COLLATE "C")
               ) AS abiertos)::numeric,
       ((SELECT count(*)                                -- (b) 1: las vigentes, una por `id`
           FROM concesion
          WHERE valid_to IS NULL
            AND fecha_concesion >= coalesce((SELECT desde FROM v_periodo), '-infinity'::date)
            AND fecha_concesion < coalesce((SELECT hasta FROM v_periodo), 'infinity'::date))
        + (SELECT count(*)                              -- las claves abiertas, cada una una vez
             FROM (SELECT DISTINCT ventana,
                          coalesce('id:' || id_origen, 'l0:' || page_size || '/' || pagina
                                   || '/' || fetched_at || '/' || posicion)
                     FROM cuarentena
                    WHERE resuelta_en IS NULL
                      AND ((SELECT desde FROM v_periodo) IS NULL
                           OR ventana >= to_char((SELECT desde FROM v_periodo), 'YYYY-MM-DD') COLLATE "C")
                      AND ((SELECT hasta FROM v_periodo) IS NULL
                           OR ventana < to_char((SELECT hasta FROM v_periodo), 'YYYY-MM-DD') COLLATE "C")
                  ) AS abiertos)
        - (SELECT count(*)                              -- las que ya contó la primera
             FROM (SELECT DISTINCT q.ventana, q.id_origen
                     FROM cuarentena q
                    WHERE q.resuelta_en IS NULL
                      AND ((SELECT desde FROM v_periodo) IS NULL
                           OR q.ventana >= to_char((SELECT desde FROM v_periodo), 'YYYY-MM-DD') COLLATE "C")
                      AND ((SELECT hasta FROM v_periodo) IS NULL
                           OR q.ventana < to_char((SELECT hasta FROM v_periodo), 'YYYY-MM-DD') COLLATE "C")
                      AND EXISTS (SELECT 1 FROM concesion c
                                   WHERE c.id = q.id_origen AND c.valid_to IS NULL
                                     AND to_char(c.fecha_concesion, 'YYYY-MM-DD') = q.ventana
                                     AND c.fecha_concesion >= coalesce((SELECT desde FROM v_periodo), '-infinity'::date)
                                     AND c.fecha_concesion < coalesce((SELECT hasta FROM v_periodo), 'infinity'::date))
                  ) AS en_las_dos))::numeric,
       'registros de BDNS intentados (con concesion vigente o cuarentena abierta, cada uno una vez)'
       || (SELECT marca FROM v_periodo)
UNION ALL
SELECT 'concesiones', 'cuarentena con concesion vigente', NULL,  -- `0032` (B3): la compañera
       (SELECT count(*)
          FROM (SELECT DISTINCT q.ventana,
                       coalesce('id:' || q.id_origen, 'l0:' || q.page_size || '/' || q.pagina
                                || '/' || q.fetched_at || '/' || q.posicion)
                  FROM cuarentena q
                 WHERE q.resuelta_en IS NULL
                   AND EXISTS (SELECT 1 FROM concesion c
                                WHERE c.id = q.id_origen AND c.valid_to IS NULL)
                   AND ((SELECT desde FROM v_periodo) IS NULL
                        OR q.ventana >= to_char((SELECT desde FROM v_periodo), 'YYYY-MM-DD') COLLATE "C")
                   AND ((SELECT hasta FROM v_periodo) IS NULL
                        OR q.ventana < to_char((SELECT hasta FROM v_periodo), 'YYYY-MM-DD') COLLATE "C")
               ) AS con_vigente)::numeric,
       (SELECT count(*)
          FROM (SELECT DISTINCT ventana,
                       coalesce('id:' || id_origen, 'l0:' || page_size || '/' || pagina
                                || '/' || fetched_at || '/' || posicion)
                  FROM cuarentena
                 WHERE resuelta_en IS NULL
                   AND ((SELECT desde FROM v_periodo) IS NULL
                        OR ventana >= to_char((SELECT desde FROM v_periodo), 'YYYY-MM-DD') COLLATE "C")
                   AND ((SELECT hasta FROM v_periodo) IS NULL
                        OR ventana < to_char((SELECT hasta FROM v_periodo), 'YYYY-MM-DD') COLLATE "C")
               ) AS abiertos)::numeric,
       'registros de BDNS en cuarentena abierta (con concesion vigente: una version anterior del registro que sigue en L1)'
       || (SELECT marca FROM v_periodo)
UNION ALL
SELECT 'concesiones', 'no atribuidos', NULL,                  -- (c): `vigentes`
       (SELECT sin_nif FROM vigentes)::numeric, (SELECT vigentes FROM vigentes)::numeric,
       'concesiones vigentes' || (SELECT marca FROM v_periodo)
UNION ALL
SELECT 'concesiones', 'dinero no atribuido', NULL,            -- (c): `vigentes`
       (SELECT euros_sin_nif FROM vigentes)::numeric, (SELECT euros FROM vigentes)::numeric,
       'euros de ayuda_equivalente vigentes' || (SELECT marca FROM v_periodo)
UNION ALL
SELECT 'concesiones', 'bandera blanda', NULL,                 -- (c): `vigentes`
       (SELECT bandera FROM vigentes)::numeric, (SELECT vigentes FROM vigentes)::numeric,
       'concesiones vigentes' || (SELECT marca FROM v_periodo)
UNION ALL
SELECT 'concesiones', 'descartes de L0', NULL,
       coalesce(sum(registros_descartados), 0)::numeric,
       coalesce(sum(registros + registros_descartados), 0)::numeric,
       'registros recibidos de BDNS' || (SELECT marca FROM v_periodo)
  FROM (SELECT DISTINCT ON (p.fuente, p.endpoint, p.ventana, p.pagina)
               p.ventana, p.registros, p.registros_descartados
          FROM l0_paginas p
          JOIN (SELECT DISTINCT ON (fuente, endpoint, ventana)
                       fuente, endpoint, ventana, page_size
                  FROM l0_paginas
                 ORDER BY fuente, endpoint, ventana, fetched_at DESC, id DESC) AS r
               USING (fuente, endpoint, ventana, page_size)
         ORDER BY p.fuente, p.endpoint, p.ventana, p.pagina, p.fetched_at DESC, p.id DESC) AS l0
 WHERE ((SELECT desde FROM v_periodo) IS NULL
        OR ventana >= to_char((SELECT desde FROM v_periodo), 'YYYY-MM-DD') COLLATE "C")
   AND ((SELECT hasta FROM v_periodo) IS NULL
        OR ventana < to_char((SELECT hasta FROM v_periodo), 'YYYY-MM-DD') COLLATE "C")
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
         ORDER BY p.fuente, p.endpoint, p.ventana, p.pagina, p.fetched_at DESC, p.id DESC) AS l0
 WHERE ((SELECT desde FROM v_periodo) IS NULL
        OR ventana >= to_char((SELECT desde FROM v_periodo), 'YYYY-MM-DD') COLLATE "C")
   AND ((SELECT hasta FROM v_periodo) IS NULL
        OR ventana < to_char((SELECT hasta FROM v_periodo), 'YYYY-MM-DD') COLLATE "C")
 GROUP BY ventana
UNION ALL
SELECT 'concesiones', 'ventanas de L0 sin reflejo en L1', NULL,  -- `0032` (B4): cuenta contra cuenta
       count(*) FILTER (WHERE en_l0.registros <> coalesce(en_l1.registros, 0))::numeric,
       count(*)::numeric,
       'ventanas de BDNS con paginas en L0 (compara cuantos registros tiene su recorte vigente con cuantos tiene L1, concesion vigente o cuarentena abierta: dos errores que se compensan no se ven)'
       || (SELECT marca FROM v_periodo)
  FROM (SELECT ventana, sum(registros) AS registros
          FROM (SELECT DISTINCT ON (p.fuente, p.endpoint, p.ventana, p.pagina)
                       p.ventana, p.registros, p.registros_descartados
                  FROM l0_paginas p
                  JOIN (SELECT DISTINCT ON (fuente, endpoint, ventana)
                               fuente, endpoint, ventana, page_size
                          FROM l0_paginas
                         ORDER BY fuente, endpoint, ventana, fetched_at DESC, id DESC) AS r
                       USING (fuente, endpoint, ventana, page_size)
                 ORDER BY p.fuente, p.endpoint, p.ventana, p.pagina, p.fetched_at DESC, p.id DESC) AS l0
         GROUP BY ventana) AS en_l0
  LEFT JOIN (SELECT ventana, sum(registros) AS registros   -- (b) 2: A + B - A∩B por ventana
               FROM (SELECT to_char(fecha_concesion, 'YYYY-MM-DD') AS ventana, count(*) AS registros
                       FROM concesion WHERE valid_to IS NULL
                      GROUP BY fecha_concesion
                     UNION ALL
                     SELECT ventana, count(*)
                       FROM (SELECT DISTINCT ventana,
                                    coalesce('id:' || id_origen, 'l0:' || page_size || '/' || pagina
                                     || '/' || fetched_at || '/' || posicion)
                               FROM cuarentena WHERE resuelta_en IS NULL) AS abiertos
                      GROUP BY ventana
                     UNION ALL
                     SELECT ventana, -count(*)
                       FROM (SELECT DISTINCT q.ventana, q.id_origen
                               FROM cuarentena q
                              WHERE q.resuelta_en IS NULL
                                AND EXISTS (SELECT 1 FROM concesion c
                                             WHERE c.id = q.id_origen AND c.valid_to IS NULL
                                               AND to_char(c.fecha_concesion, 'YYYY-MM-DD') = q.ventana)
                            ) AS en_las_dos
                      GROUP BY ventana) AS partes
              GROUP BY ventana) AS en_l1
       USING (ventana)
 WHERE ((SELECT desde FROM v_periodo) IS NULL
        OR ventana >= to_char((SELECT desde FROM v_periodo), 'YYYY-MM-DD') COLLATE "C")
   AND ((SELECT hasta FROM v_periodo) IS NULL
        OR ventana < to_char((SELECT hasta FROM v_periodo), 'YYYY-MM-DD') COLLATE "C")
-- ------------------------------------------------------------------ contratos
UNION ALL
SELECT 'contratos', 'cuarentena', NULL,               -- `0030` (S9e): un anuncio, una vez
       (SELECT count(DISTINCT documento_id)
          FROM contrato_cuarentena
         WHERE resuelta_en IS NULL
           AND ((SELECT desde IS NULL AND hasta IS NULL FROM v_periodo)
                OR documento_id IN (SELECT documento_id FROM v_anuncio_publicado
                                     WHERE fecha >= coalesce((SELECT desde FROM v_periodo), '-infinity'::date)
                                       AND fecha < coalesce((SELECT hasta FROM v_periodo), 'infinity'::date))))::numeric,
       (SELECT count(DISTINCT documento_id)
          FROM (SELECT documento_id FROM contrato WHERE valid_to IS NULL
                UNION
                SELECT documento_id FROM contrato_cuarentena WHERE resuelta_en IS NULL) AS intentados
         WHERE (SELECT desde IS NULL AND hasta IS NULL FROM v_periodo)
            OR documento_id IN (SELECT documento_id FROM v_anuncio_publicado
                                 WHERE fecha >= coalesce((SELECT desde FROM v_periodo), '-infinity'::date)
                                   AND fecha < coalesce((SELECT hasta FROM v_periodo), 'infinity'::date)))::numeric,
       'anuncios del BOE intentados (con contrato vigente o cuarentena abierta, cada uno una vez)'
       || (SELECT marca FROM v_periodo)
UNION ALL
SELECT 'contratos', 'cuarentena con contrato vigente', NULL,  -- `0030` (S9e): la compañera
       (SELECT count(DISTINCT q.documento_id)
          FROM contrato_cuarentena q
         WHERE q.resuelta_en IS NULL
           AND EXISTS (SELECT 1 FROM contrato c
                        WHERE c.documento_id = q.documento_id AND c.valid_to IS NULL)
           AND ((SELECT desde IS NULL AND hasta IS NULL FROM v_periodo)
                OR q.documento_id IN (SELECT documento_id FROM v_anuncio_publicado
                                       WHERE fecha >= coalesce((SELECT desde FROM v_periodo), '-infinity'::date)
                                         AND fecha < coalesce((SELECT hasta FROM v_periodo), 'infinity'::date))))::numeric,
       (SELECT count(DISTINCT documento_id)
          FROM contrato_cuarentena
         WHERE resuelta_en IS NULL
           AND ((SELECT desde IS NULL AND hasta IS NULL FROM v_periodo)
                OR documento_id IN (SELECT documento_id FROM v_anuncio_publicado
                                     WHERE fecha >= coalesce((SELECT desde FROM v_periodo), '-infinity'::date)
                                       AND fecha < coalesce((SELECT hasta FROM v_periodo), 'infinity'::date))))::numeric,
       'anuncios en cuarentena abierta (con algun contrato vigente: lotes escritos en esta u otra pasada, o versiones anteriores que siguen vigentes)'
       || (SELECT marca FROM v_periodo)
UNION ALL
SELECT 'contratos', 'formalizaciones de L0 sin contrato ni cuarentena', NULL,  -- `0032` (B4): la modalidad del parser
       count(*) FILTER (WHERE NOT en_l1)::numeric,
       count(*)::numeric,
       'anuncios del BOE en L0 cuya ultima observacion es una formalizacion (la modalidad que lee el parser)'
       || (SELECT marca FROM v_periodo)
  FROM (SELECT EXISTS (SELECT 1 FROM contrato c
                        WHERE c.documento_id = u.documento_id AND c.valid_to IS NULL)
               OR EXISTS (SELECT 1 FROM contrato_cuarentena q
                           WHERE q.documento_id = u.documento_id AND q.resuelta_en IS NULL) AS en_l1
          FROM (SELECT DISTINCT ON (documento_id) documento_id, contenido
                  FROM l0_documentos
                 WHERE endpoint = 'anuncio'
                 ORDER BY documento_id, fetched_at DESC, id DESC) AS u
         WHERE btrim(substring(u.contenido FROM '<modalidad[^>]{0,}>([^<]{0,})<'), E' \t\n\r')
               = 'Formalización contrato'
           AND ((SELECT desde IS NULL AND hasta IS NULL FROM v_periodo)
                OR u.documento_id IN (SELECT documento_id FROM v_anuncio_publicado
                                       WHERE fecha >= coalesce((SELECT desde FROM v_periodo), '-infinity'::date)
                                         AND fecha < coalesce((SELECT hasta FROM v_periodo), 'infinity'::date)))) AS f
UNION ALL
SELECT 'contratos', 'adjudicatario sin clave', NULL,
       count(*) FILTER (WHERE adjudicatario_sin_clave)::numeric,
       count(*)::numeric,
       'contratos vigentes' || (SELECT marca FROM v_periodo)
  FROM v_adjudicacion
 WHERE (SELECT desde IS NULL AND hasta IS NULL FROM v_periodo)
    OR documento_id IN (SELECT documento_id FROM v_anuncio_publicado
                         WHERE fecha >= coalesce((SELECT desde FROM v_periodo), '-infinity'::date)
                           AND fecha < coalesce((SELECT hasta FROM v_periodo), 'infinity'::date))
UNION ALL
SELECT 'contratos', 'dinero sin clave', NULL,          -- `0029` (S9c): una vez por lote
       coalesce(sum(importe_lote) FILTER (WHERE representa_al_lote AND lote_sin_clave), 0),
       coalesce(sum(importe_lote) FILTER (WHERE representa_al_lote), 0),
       'euros adjudicados vigentes, una vez por lote' || (SELECT marca FROM v_periodo)
  FROM v_adjudicacion
 WHERE (SELECT desde IS NULL AND hasta IS NULL FROM v_periodo)
    OR documento_id IN (SELECT documento_id FROM v_anuncio_publicado
                         WHERE fecha >= coalesce((SELECT desde FROM v_periodo), '-infinity'::date)
                           AND fecha < coalesce((SELECT hasta FROM v_periodo), 'infinity'::date))
UNION ALL
SELECT 'contratos', 'comprador sin dominio mapeado', NULL,   -- sin periodo: (c)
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
 WHERE declarados IS NOT NULL          -- el filtro va FUERA: ver `0014` (k)
   AND ((SELECT desde FROM v_periodo) IS NULL
        OR ventana >= to_char((SELECT desde FROM v_periodo), 'YYYY-MM-DD') COLLATE "C")
   AND ((SELECT hasta FROM v_periodo) IS NULL
        OR ventana < to_char((SELECT hasta FROM v_periodo), 'YYYY-MM-DD') COLLATE "C")
UNION ALL
SELECT 'contratos', 'ventanas cuya última observación es fallo', NULL,
       count(*) FILTER (WHERE desenlace = 'fallo')::numeric,
       count(*)::numeric,
       'ventanas del BOE observadas' || (SELECT marca FROM v_periodo)
  FROM (SELECT DISTINCT ON (ventana) ventana, desenlace
          FROM observaciones_boe
         ORDER BY ventana, observado_en DESC) AS d
 WHERE ((SELECT desde FROM v_periodo) IS NULL
        OR ventana >= to_char((SELECT desde FROM v_periodo), 'YYYY-MM-DD') COLLATE "C")
   AND ((SELECT hasta FROM v_periodo) IS NULL
        OR ventana < to_char((SELECT hasta FROM v_periodo), 'YYYY-MM-DD') COLLATE "C")
-- ------------------------------------------- compañeras de los nulos servidos
UNION ALL
SELECT 'concesiones', 'sin convocante en la dimension', NULL,
       count(*) FILTER (WHERE convocante_id IS NULL)::numeric,
       count(*)::numeric,
       'concesiones vigentes' || (SELECT marca FROM v_periodo)
  FROM v_concesion_rollup
 WHERE fecha_concesion >= coalesce((SELECT desde FROM v_periodo), '-infinity'::date)
   AND fecha_concesion < coalesce((SELECT hasta FROM v_periodo), 'infinity'::date)
UNION ALL
SELECT 'contratos', 'comprador sin fila en organo', NULL,
       count(*) FILTER (WHERE nif_organo IS NOT NULL
                          AND dominio_politica IS NULL)::numeric,
       count(*)::numeric,
       'contratos vigentes' || (SELECT marca FROM v_periodo)
  FROM v_adjudicacion
 WHERE (SELECT desde IS NULL AND hasta IS NULL FROM v_periodo)
    OR documento_id IN (SELECT documento_id FROM v_anuncio_publicado
                         WHERE fecha >= coalesce((SELECT desde FROM v_periodo), '-infinity'::date)
                           AND fecha < coalesce((SELECT hasta FROM v_periodo), 'infinity'::date))
-- ------------------------------------------------ tipo de entidad (0016, P1)
UNION ALL
SELECT 'concesiones', 'beneficiario sin tipo de entidad', NULL,   -- sin periodo: (c)
       count(*) FILTER (WHERE tipo_entidad = 'sin_clasificar')::numeric,
       count(*)::numeric,
       'entidades con NIF'
  FROM entidad WHERE nif IS NOT NULL
UNION ALL
SELECT 'concesiones', 'dinero de beneficiario sin tipo', NULL, -- (c): `vigentes`
       (SELECT euros_sin_tipo FROM vigentes)::numeric, (SELECT euros_con_fila FROM vigentes)::numeric,
       'euros de ayuda_equivalente vigentes con fila en entidad' || (SELECT marca FROM v_periodo)
UNION ALL
SELECT 'concesiones', 'beneficiario sin fila en entidad', NULL, -- (c): `vigentes`
       (SELECT sin_fila FROM vigentes)::numeric, (SELECT con_nif FROM vigentes)::numeric,
       'concesiones vigentes con NIF' || (SELECT marca FROM v_periodo)
-- ------------------------------------------ retraso de publicación (0017, P2)
UNION ALL
SELECT 'concesiones', 'retraso negativo', NULL,               -- (c): `vigentes`
       (SELECT retraso_negativo FROM vigentes)::numeric, (SELECT vigentes FROM vigentes)::numeric,
       'concesiones vigentes' || (SELECT marca FROM v_periodo)
UNION ALL
SELECT 'concesiones', 'ventanas del mes barridas', mes,   -- al grano del mes: ver `0017` (g)
       ventanas_barridas::numeric,
       dias_del_mes::numeric,
       'dias del mes de concesion'
  FROM v_ventanas_barridas
 WHERE ((SELECT desde FROM v_periodo) IS NULL
        OR mes >= to_char((SELECT desde FROM v_periodo), 'YYYY-MM') COLLATE "C")
   AND ((SELECT hasta FROM v_periodo) IS NULL
        OR mes < to_char((SELECT hasta FROM v_periodo), 'YYYY-MM') COLLATE "C")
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
       'contratos vigentes' || (SELECT marca FROM v_periodo)
  FROM v_adjudicacion
 WHERE (SELECT desde IS NULL AND hasta IS NULL FROM v_periodo)
    OR documento_id IN (SELECT documento_id FROM v_anuncio_publicado
                         WHERE fecha >= coalesce((SELECT desde FROM v_periodo), '-infinity'::date)
                           AND fecha < coalesce((SELECT hasta FROM v_periodo), 'infinity'::date))
-- --------------------------- el contrato sin fecha de publicación (0036, A8b)
-- La fila de (e): sin periodo, y siempre sobre todos los contratos vigentes.
-- Un `LEFT JOIN` a los anuncios distintos y no un `NOT EXISTS`: correlado,
-- PostgreSQL leería `v_anuncio_publicado` una vez por contrato (medido en
-- 5433, 2026-10-17: 570-650 ms frente a unos 10).
UNION ALL
SELECT 'contratos', 'contrato sin fecha de publicación', NULL,
       count(*) FILTER (WHERE f.documento_id IS NULL)::numeric,
       count(*)::numeric,
       'contratos vigentes (sin anuncio en L0: fuera de todo periodo)'
  FROM v_adjudicacion a
  LEFT JOIN (SELECT DISTINCT documento_id FROM v_anuncio_publicado) AS f
         ON f.documento_id = a.documento_id
-- ------------------------------------------ la cola de trabajo (0021, O1)
-- Un día que agotó `MAXIMO_INTENTOS` queda en `dead_letter` y no se borra;
-- ésta es la cifra que lo hace visible, por libro. Denominador: todas las
-- filas de la fuente, sea cual sea su estado.
UNION ALL
SELECT 'concesiones', 'dias en dead_letter', NULL,
       count(*) FILTER (WHERE estado = 'dead_letter')::numeric,
       count(*)::numeric,
       'dias encolados de BDNS' || (SELECT marca FROM v_periodo)
  FROM cola_de_trabajo
 WHERE fuente = 'bdns'
   AND ((SELECT desde FROM v_periodo) IS NULL
        OR ventana >= to_char((SELECT desde FROM v_periodo), 'YYYY-MM-DD') COLLATE "C")
   AND ((SELECT hasta FROM v_periodo) IS NULL
        OR ventana < to_char((SELECT hasta FROM v_periodo), 'YYYY-MM-DD') COLLATE "C")
UNION ALL
SELECT 'contratos', 'dias en dead_letter', NULL,
       count(*) FILTER (WHERE estado = 'dead_letter')::numeric,
       count(*)::numeric,
       'dias encolados del BOE' || (SELECT marca FROM v_periodo)
  FROM cola_de_trabajo
 WHERE fuente = 'boe'
   AND ((SELECT desde FROM v_periodo) IS NULL
        OR ventana >= to_char((SELECT desde FROM v_periodo), 'YYYY-MM-DD') COLLATE "C")
   AND ((SELECT hasta FROM v_periodo) IS NULL
        OR ventana < to_char((SELECT hasta FROM v_periodo), 'YYYY-MM-DD') COLLATE "C")
-- --------------------------------------------- lo retirado (0022, D6-3)
UNION ALL
SELECT 'concesiones', 'registros retirados', NULL,            -- (d): `retirados`
       (SELECT retirados FROM retirados)::numeric, (SELECT vistos FROM retirados)::numeric,
       'registros de BDNS vistos alguna vez (cod_concesion distintos)' || (SELECT marca FROM v_periodo)
UNION ALL
SELECT 'concesiones', 'dinero retirado', NULL,                -- (d): `retirados`
       (SELECT euros_retirados FROM retirados)::numeric, (SELECT euros FROM retirados)::numeric,
       'euros de ayuda_equivalente de la ultima version de cada registro visto' || (SELECT marca FROM v_periodo)
UNION ALL
SELECT 'contratos', 'registros retirados', NULL,       -- `0029` (S9c): al grano de la clave
       count(*) FILTER (WHERE NOT vigente)::numeric,
       count(*)::numeric,
       'adjudicaciones del BOE vistas alguna vez (documento, lote y adjudicatario)' || (SELECT marca FROM v_periodo)
  FROM (SELECT bool_or(valid_to IS NULL) AS vigente
          FROM contrato
         WHERE (SELECT desde IS NULL AND hasta IS NULL FROM v_periodo)
            OR documento_id IN (SELECT documento_id FROM v_anuncio_publicado
                                 WHERE fecha >= coalesce((SELECT desde FROM v_periodo), '-infinity'::date)
                                   AND fecha < coalesce((SELECT hasta FROM v_periodo), 'infinity'::date))
         GROUP BY documento_id, coalesce(lote, '-'),
                  clave_adjudicatario(nif_adjudicatario, adjudicatario_raw)) AS r
UNION ALL
SELECT 'contratos', 'dinero retirado', NULL,           -- `0029` (S9c): al grano del lote; `0031` (S9f): desempate
       coalesce(sum(euros) FILTER (WHERE NOT vigente), 0),
       coalesce(sum(euros) FILTER (WHERE NOT vigente), 0)
       + (SELECT coalesce(sum(importe_lote) FILTER (WHERE representa_al_lote), 0)
            FROM v_adjudicacion
           WHERE (SELECT desde IS NULL AND hasta IS NULL FROM v_periodo)
              OR documento_id IN (SELECT documento_id FROM v_anuncio_publicado
                                   WHERE fecha >= coalesce((SELECT desde FROM v_periodo), '-infinity'::date)
                                     AND fecha < coalesce((SELECT hasta FROM v_periodo), 'infinity'::date))),
       'euros adjudicados vigentes una vez por lote, mas los de la ultima version de cada lote retirado'
       || (SELECT marca FROM v_periodo)
  FROM (SELECT bool_or(vigente) AS vigente, max(importe_adjudicacion) AS euros
          FROM (SELECT DISTINCT ON (documento_id, coalesce(lote, '-'),
                                    clave_adjudicatario(nif_adjudicatario, adjudicatario_raw))
                       documento_id, coalesce(lote, '-') AS lote, importe_adjudicacion,
                       bool_or(valid_to IS NULL) OVER (
                         PARTITION BY documento_id, coalesce(lote, '-'),
                                      clave_adjudicatario(nif_adjudicatario, adjudicatario_raw)
                       ) AS vigente
                  FROM contrato
                 WHERE (SELECT desde IS NULL AND hasta IS NULL FROM v_periodo)
                    OR documento_id IN (SELECT documento_id FROM v_anuncio_publicado
                                         WHERE fecha >= coalesce((SELECT desde FROM v_periodo), '-infinity'::date)
                                           AND fecha < coalesce((SELECT hasta FROM v_periodo), 'infinity'::date))
                 ORDER BY documento_id, coalesce(lote, '-'),
                          clave_adjudicatario(nif_adjudicatario, adjudicatario_raw),
                          valid_from DESC, version_id DESC) AS u
         GROUP BY documento_id, lote) AS l
-- ------------------------------------ el procedimiento (0026, S6b)
-- La compañera del NULO que `v_metrica_procedimiento` sirve como fila:
-- lotes sin código de procedimiento. En filas de `anuncios_l1/4` o
-- posterior, su anuncio no lo publicó; en las anteriores, ver `0026` (e).
UNION ALL
SELECT 'contratos', 'lote sin procedimiento', NULL,    -- `0029` (S9c): por lote
       count(*) FILTER (WHERE representa_al_lote AND procedimiento_codigo IS NULL)::numeric,
       count(*) FILTER (WHERE representa_al_lote)::numeric,
       'lotes vigentes' || (SELECT marca FROM v_periodo)
  FROM v_adjudicacion
 WHERE (SELECT desde IS NULL AND hasta IS NULL FROM v_periodo)
    OR documento_id IN (SELECT documento_id FROM v_anuncio_publicado
                         WHERE fecha >= coalesce((SELECT desde FROM v_periodo), '-infinity'::date)
                           AND fecha < coalesce((SELECT hasta FROM v_periodo), 'infinity'::date))
-- ------------------------------------------ la ruta de concesión (0027, P5b)
-- Dos brazos, ver (c) y (d): sin periodo, `v_ruta_convocatoria` como en `0032`;
-- con él, las concesiones del periodo reagrupadas por convocatoria y `nivel1`
-- después de filtrarlas, con la `clase` de `v_ruta_convocatoria`.
UNION ALL
SELECT 'concesiones', 'convocatoria sin ruta clasificada', NULL, -- (e): `rutas`
       (SELECT sin_ruta FROM rutas)::numeric, (SELECT convocatorias FROM rutas)::numeric,
       'convocatorias con concesiones vigentes' || (SELECT marca FROM v_periodo)
UNION ALL
SELECT 'concesiones', 'dinero de convocatoria sin ruta', NULL, -- (e): `rutas`
       (SELECT euros_sin_ruta FROM rutas)::numeric, (SELECT euros FROM rutas)::numeric,
       'euros de ayuda_equivalente vigentes' || (SELECT marca FROM v_periodo)
-- ----------------------------------------- el importe a 0,00 (0028, S9b)
-- Lotes vigentes adjudicados a 0,00 euros, lo que el BOE publica para
-- acuerdos marco, concesiones y servicios sin coste. Misma población que
-- 'lote sin procedimiento'.
UNION ALL
SELECT 'contratos', 'lote adjudicado en 0,00 euros', NULL,  -- `0029` (S9c): por lote
       count(*) FILTER (WHERE representa_al_lote AND importe_lote = 0)::numeric,
       count(*) FILTER (WHERE representa_al_lote)::numeric,
       'lotes vigentes' || (SELECT marca FROM v_periodo)
  FROM v_adjudicacion
 WHERE (SELECT desde IS NULL AND hasta IS NULL FROM v_periodo)
    OR documento_id IN (SELECT documento_id FROM v_anuncio_publicado
                         WHERE fecha >= coalesce((SELECT desde FROM v_periodo), '-infinity'::date)
                           AND fecha < coalesce((SELECT hasta FROM v_periodo), 'infinity'::date))
-- ------------------------------ varios adjudicatarios en un lote (0029, S9c)
-- Los lotes vigentes con más de un adjudicatario, y su dinero: el que
-- `v_metrica_concentracion_organo` sirve como `euros_compartidos` y deja
-- fuera de `euros_top1` y del HHI. Un lote compartido sin ninguna clave no
-- cuenta en el dinero compartido sino en 'dinero sin clave' (DS9c-5).
UNION ALL
SELECT 'contratos', 'lote con varios adjudicatarios', NULL,
       count(*) FILTER (WHERE representa_al_lote AND adjudicatarios_del_lote > 1)::numeric,
       count(*) FILTER (WHERE representa_al_lote)::numeric,
       'lotes vigentes' || (SELECT marca FROM v_periodo)
  FROM v_adjudicacion
 WHERE (SELECT desde IS NULL AND hasta IS NULL FROM v_periodo)
    OR documento_id IN (SELECT documento_id FROM v_anuncio_publicado
                         WHERE fecha >= coalesce((SELECT desde FROM v_periodo), '-infinity'::date)
                           AND fecha < coalesce((SELECT hasta FROM v_periodo), 'infinity'::date))
UNION ALL
SELECT 'contratos', 'dinero en lotes compartidos', NULL,
       coalesce(sum(importe_lote) FILTER (WHERE representa_al_lote
                                            AND adjudicatarios_del_lote > 1
                                            AND NOT lote_sin_clave), 0),
       coalesce(sum(importe_lote) FILTER (WHERE representa_al_lote), 0),
       'euros adjudicados vigentes, una vez por lote (un lote compartido sin ninguna clave cuenta en dinero sin clave)'
       || (SELECT marca FROM v_periodo)
  FROM v_adjudicacion
 WHERE (SELECT desde IS NULL AND hasta IS NULL FROM v_periodo)
    OR documento_id IN (SELECT documento_id FROM v_anuncio_publicado
                         WHERE fecha >= coalesce((SELECT desde FROM v_periodo), '-infinity'::date)
                           AND fecha < coalesce((SELECT hasta FROM v_periodo), 'infinity'::date));
