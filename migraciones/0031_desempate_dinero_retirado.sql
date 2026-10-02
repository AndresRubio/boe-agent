-- 0031_desempate_dinero_retirado.sql -- las dos filas de `dinero retirado`
-- eligen la ULTIMA version de cada clave con un desempate, `version_id DESC`
-- (unidad S9f).
--
-- Diseño: `docs/superpowers/specs/2026-10-02-unidad-s9f-limpieza-design.md`
-- (§1 fila 6d, §2 la vista, DS9f-2).
--
-- ## (a) Lo que pasa
--
-- `v_cobertura`, `libro = 'concesiones'` y `libro = 'contratos'`, `figura =
-- 'dinero retirado'` (`0022` y `0029`) toman "la última versión" de cada
-- clave con `DISTINCT ON (...) ... ORDER BY ..., valid_from DESC`, sin más.
-- `CHECK (valid_to IS NULL OR valid_to >= valid_from)` admite una versión de
-- longitud cero (`valid_to = valid_from`), así que dos versiones de una misma
-- clave pueden compartir `valid_from`; entre ellas `DISTINCT ON` se queda con
-- la que el plan de ejecución devuelva primero, y el dinero retirado de esa
-- clave podía ser el de cualquiera de las dos.
--
-- No es un defecto medido: en 5433 hay 0 empates de `valid_from` dentro de
-- una clave, en `contrato` y en `concesion`, y 0 versiones de longitud cero
-- (2026-10-02, sólo lectura). Esta migración no mueve ninguna cifra allí.
--
-- ## (b) Lo que cambia (DS9f-2)
--
-- `CREATE OR REPLACE VIEW v_cobertura`: el cuerpo de `0030` entero, con dos
-- filas cambiadas y nada más. En cada una, el `ORDER BY` que alimenta el
-- `DISTINCT ON` gana `version_id DESC` detrás de `valid_from DESC`:
--
-- - `concesiones / dinero retirado`:
--   `ORDER BY cod_concesion, valid_from DESC, version_id DESC`;
-- - `contratos / dinero retirado`: `ORDER BY documento_id, coalesce(lote,
--   '-'), clave_adjudicatario(...), valid_from DESC, version_id DESC`.
--
-- Por qué `version_id`: es la identidad de cada tabla (`GENERATED ALWAYS AS
-- IDENTITY`), así que entre versiones con el mismo `valid_from` es la
-- insertada la última, que es lo que "la última versión" quiere decir.
--
-- ## (c) Qué no hace
--
-- No escribe ni borra nada: una vista no lo hace, y esta migración no lleva
-- ninguna sentencia que lo haga. Las demás filas de `v_cobertura` y las demás
-- vistas, sin tocar. Dos filas más de `v_cobertura` (`completitud del
-- sumario` y `ventanas cuya última observación es fallo`) eligen la última
-- observación de una ventana por `observado_en DESC` a secas; leen otra tabla
-- y su empate no se pidió, así que quedan como estaban. `0001`-`0030` están
-- congeladas y no se editan.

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
SELECT 'contratos', 'cuarentena', NULL,               -- `0030` (S9e): un anuncio, una vez
       (SELECT count(DISTINCT documento_id) FROM contrato_cuarentena WHERE resuelta_en IS NULL)::numeric,
       (SELECT count(DISTINCT documento_id)
          FROM (SELECT documento_id FROM contrato WHERE valid_to IS NULL
                UNION
                SELECT documento_id FROM contrato_cuarentena WHERE resuelta_en IS NULL) AS intentados)::numeric,
       'anuncios del BOE intentados (con contrato vigente o cuarentena abierta, cada uno una vez)'
UNION ALL
SELECT 'contratos', 'cuarentena con contrato vigente', NULL,  -- `0030` (S9e): la compañera
       (SELECT count(DISTINCT q.documento_id)
          FROM contrato_cuarentena q
         WHERE q.resuelta_en IS NULL
           AND EXISTS (SELECT 1 FROM contrato c
                        WHERE c.documento_id = q.documento_id AND c.valid_to IS NULL))::numeric,
       (SELECT count(DISTINCT documento_id) FROM contrato_cuarentena WHERE resuelta_en IS NULL)::numeric,
       'anuncios en cuarentena abierta (con algun contrato vigente: lotes escritos en esta u otra pasada, o versiones anteriores que siguen vigentes)'
UNION ALL
SELECT 'contratos', 'adjudicatario sin clave', NULL,
       count(*) FILTER (WHERE adjudicatario_sin_clave)::numeric,
       count(*)::numeric,
       'contratos vigentes'
  FROM v_adjudicacion
UNION ALL
SELECT 'contratos', 'dinero sin clave', NULL,          -- `0029` (S9c): una vez por lote
       coalesce(sum(importe_lote) FILTER (WHERE representa_al_lote AND lote_sin_clave), 0),
       coalesce(sum(importe_lote) FILTER (WHERE representa_al_lote), 0),
       'euros adjudicados vigentes, una vez por lote'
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
SELECT 'concesiones', 'dinero retirado', NULL,        -- `0031` (S9f): desempate
       coalesce(sum(ayuda_equivalente) FILTER (WHERE NOT vigente), 0),
       coalesce(sum(ayuda_equivalente), 0),
       'euros de ayuda_equivalente de la ultima version de cada registro visto'
  FROM (SELECT DISTINCT ON (cod_concesion) ayuda_equivalente,
               bool_or(valid_to IS NULL) OVER (PARTITION BY cod_concesion) AS vigente
          FROM concesion ORDER BY cod_concesion, valid_from DESC, version_id DESC) AS u
UNION ALL
SELECT 'contratos', 'registros retirados', NULL,       -- `0029` (S9c): al grano de la clave
       count(*) FILTER (WHERE NOT vigente)::numeric,
       count(*)::numeric,
       'adjudicaciones del BOE vistas alguna vez (documento, lote y adjudicatario)'
  FROM (SELECT bool_or(valid_to IS NULL) AS vigente
          FROM contrato
         GROUP BY documento_id, coalesce(lote, '-'),
                  clave_adjudicatario(nif_adjudicatario, adjudicatario_raw)) AS r
UNION ALL
SELECT 'contratos', 'dinero retirado', NULL,           -- `0029` (S9c): al grano del lote; `0031` (S9f): desempate
       coalesce(sum(euros) FILTER (WHERE NOT vigente), 0),
       coalesce(sum(euros) FILTER (WHERE NOT vigente), 0)
       + (SELECT coalesce(sum(importe_lote) FILTER (WHERE representa_al_lote), 0)
            FROM v_adjudicacion),
       'euros adjudicados vigentes una vez por lote, mas los de la ultima version de cada lote retirado'
  FROM (SELECT bool_or(vigente) AS vigente, max(importe_adjudicacion) AS euros
          FROM (SELECT DISTINCT ON (documento_id, coalesce(lote, '-'),
                                    clave_adjudicatario(nif_adjudicatario, adjudicatario_raw))
                       documento_id, coalesce(lote, '-') AS lote, importe_adjudicacion,
                       bool_or(valid_to IS NULL) OVER (
                         PARTITION BY documento_id, coalesce(lote, '-'),
                                      clave_adjudicatario(nif_adjudicatario, adjudicatario_raw)
                       ) AS vigente
                  FROM contrato
                 ORDER BY documento_id, coalesce(lote, '-'),
                          clave_adjudicatario(nif_adjudicatario, adjudicatario_raw),
                          valid_from DESC, version_id DESC) AS u
         GROUP BY documento_id, lote) AS l
-- ------------------------------------ el procedimiento (0026, S6b)
-- La compañera del NULO que `v_metrica_procedimiento` sirve como fila:
-- lotes sin código de procedimiento. En filas de `anuncios_l1/4` o
-- posterior, su anuncio no lo publicó; en las anteriores, ver (e).
UNION ALL
SELECT 'contratos', 'lote sin procedimiento', NULL,    -- `0029` (S9c): por lote
       count(*) FILTER (WHERE representa_al_lote AND procedimiento_codigo IS NULL)::numeric,
       count(*) FILTER (WHERE representa_al_lote)::numeric,
       'lotes vigentes'
  FROM v_adjudicacion
-- ------------------------------------------ la ruta de concesión (0027, P5b)
-- `v_metrica_ruta` sólo sirve las convocatorias con ruta de la versión
-- servida; estas dos filas cuentan las que no la tienen, en convocatorias y
-- en euros, sobre la misma población (`v_ruta_convocatoria`).
UNION ALL
SELECT 'concesiones', 'convocatoria sin ruta clasificada', NULL,
       count(*) FILTER (WHERE clase IS NULL)::numeric,
       count(*)::numeric,
       'convocatorias con concesiones vigentes'
  FROM v_ruta_convocatoria
UNION ALL
SELECT 'concesiones', 'dinero de convocatoria sin ruta', NULL,
       coalesce(sum(euros) FILTER (WHERE clase IS NULL), 0),
       coalesce(sum(euros), 0),
       'euros de ayuda_equivalente vigentes'
  FROM v_ruta_convocatoria
-- ----------------------------------------- el importe a 0,00 (0028, S9b)
-- Lotes vigentes adjudicados a 0,00 euros, lo que el BOE publica para
-- acuerdos marco, concesiones y servicios sin coste. Misma población que
-- 'lote sin procedimiento'.
UNION ALL
SELECT 'contratos', 'lote adjudicado en 0,00 euros', NULL,  -- `0029` (S9c): por lote
       count(*) FILTER (WHERE representa_al_lote AND importe_lote = 0)::numeric,
       count(*) FILTER (WHERE representa_al_lote)::numeric,
       'lotes vigentes'
  FROM v_adjudicacion
-- ------------------------------ varios adjudicatarios en un lote (0029, S9c)
-- Los lotes vigentes con más de un adjudicatario, y su dinero: el que
-- `v_metrica_concentracion_organo` sirve como `euros_compartidos` y deja
-- fuera de `euros_top1` y del HHI. Un lote compartido sin ninguna clave no
-- cuenta en el dinero compartido sino en 'dinero sin clave' (DS9c-5).
UNION ALL
SELECT 'contratos', 'lote con varios adjudicatarios', NULL,
       count(*) FILTER (WHERE representa_al_lote AND adjudicatarios_del_lote > 1)::numeric,
       count(*) FILTER (WHERE representa_al_lote)::numeric,
       'lotes vigentes'
  FROM v_adjudicacion
UNION ALL
SELECT 'contratos', 'dinero en lotes compartidos', NULL,
       coalesce(sum(importe_lote) FILTER (WHERE representa_al_lote
                                            AND adjudicatarios_del_lote > 1
                                            AND NOT lote_sin_clave), 0),
       coalesce(sum(importe_lote) FILTER (WHERE representa_al_lote), 0),
       'euros adjudicados vigentes, una vez por lote (un lote compartido sin ninguna clave cuenta en dinero sin clave)'
  FROM v_adjudicacion;
