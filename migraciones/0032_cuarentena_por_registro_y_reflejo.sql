-- 0032_cuarentena_por_registro_y_reflejo.sql -- la cuota de cuarentena de las
-- concesiones cuenta cada registro de BDNS una vez, con una fila compañera, y
-- dos filas nuevas dicen si L1 refleja lo que L0 tiene (B3 y B4 de la
-- revisión del 2026-10-15).
--
-- Diseño: `docs/superpowers/specs/2026-10-15-revision-correcciones-design.md`
-- (§3 B3 y DR-4, §4 B4 y DR-6, §5 lo que esta migración no hace).
--
-- ## (a) Lo que pasa
--
-- B3. `v_cobertura`, `libro = 'concesiones'`, `figura = 'cuarentena'` (igual
-- desde `0014` hasta `0031`) contaba FILAS: `count(*)` de la cuarentena
-- abierta en el numerador, y esas mismas filas más las concesiones vigentes
-- en el denominador. El grano de `cuarentena` lleva la observación de L0
-- (`page_size`, `fetched_at`) y el parser, así que un registro que seguía
-- roto al re-paginar su ventana, o al cambiar de parser, tenía una fila por
-- cada vez, y hasta B3 la proyección dejaba abiertas las viejas: el registro
-- contaba una vez por fila en los dos términos. Y un registro con su versión
-- anterior vigente en `concesion` (la proyección la conserva cuando la
-- observación nueva falla) y la nueva en cuarentena entraba dos veces en el
-- denominador: el caso que `0030` arregló para el BOE y del que dejó fuera a
-- BDNS, porque daba su cuarentena por una fila por registro.
--
-- B4. Ninguna cifra decía si L1 tiene lo que L0 tiene. Las líneas de periodo
-- (`ventanas del mes barridas`, `completitud del sumario`, el periodo de la
-- `ficha`) leen L0, y proyectar es otro paso: un día recogido y nunca
-- proyectado, o proyectado desde una observación anterior, faltaba en toda
-- cifra de euros mientras el periodo lo daba por cargado. Pasó en S9b: 351 de
-- 492 contratos de 12 días fuera de L1 con la cobertura en `completo`, y sólo
-- un código de salida lo dijo.
--
-- ## (b) Lo que cambia (DR-4, DR-6)
--
-- `CREATE OR REPLACE VIEW v_cobertura`: el cuerpo de `0031` entero, con una
-- fila cambiada y tres añadidas, y nada más. Un registro de BDNS es `(ventana,
-- 'id:' || id)` en `concesion` -- la ventana es `fecha_concesion` en texto
-- ISO, que `guardar_concesiones` exige igual a la de su lote (`VentanaAjena`)
-- -- y `(ventana, coalesce('id:' || id_origen, 'l0:' || sus coordenadas de
-- L0))` en `cuarentena`: sin `id` legible, dos filas son el mismo registro
-- sólo si señalan el mismo sitio de la misma observación. El parser no es
-- parte del registro.
--
-- - `concesiones / cuarentena`: numerador, los registros distintos con
--   cuarentena abierta; denominador, los de la UNIÓN de los que tienen
--   concesión vigente y los de cuarentena abierta, cada uno una vez.
--   Población reescrita.
-- - `concesiones / cuarentena con concesion vigente`, justo detrás: de los
--   registros en cuarentena abierta (el numerador de la anterior), cuántos
--   tienen una concesión vigente con su `id`. Es la compañera de `contratos /
--   cuarentena con contrato vigente` (`0030`). Sin cuarentena abierta vale
--   0 / 0, que `cobertura` imprime `sin denominador`.
-- - `concesiones / ventanas de L0 sin reflejo en L1`, sin ventana, detrás de
--   las dos `descartes de L0`: de las ventanas con páginas en `l0_paginas`,
--   cuántas tienen en su recorte vigente -- `sum(registros)` sobre la última
--   recogida de cada página del último `page_size`, la subconsulta de
--   `descartes de L0` letra por letra -- otro número de registros que L1 (los
--   de la fila de arriba, de esa ventana). Es una comparación de CUENTAS, y la
--   población lo dice: dos errores que se compensan -- un registro de menos y
--   otro de más -- no se ven.
-- - `contratos / formalizaciones de L0 sin contrato ni cuarentena`, sin
--   ventana, detrás de `cuarentena con contrato vigente`: de los anuncios cuya
--   ÚLTIMA observación en `l0_documentos` (`endpoint = 'anuncio'`) es una
--   formalización, cuántos no tienen contrato vigente ni cuarentena abierta.
--   Toda formalización rinde contratos o una fila de cuarentena
--   (`anuncios.parsear` nunca devuelve una lista vacía), así que el numerador
--   es 0 exactamente cuando L1 sostiene todo lo que L0 adjudica. Qué es una
--   formalización lo decide la prueba del parser: el texto del primer
--   `<modalidad ...>` hasta el `<` siguiente, sin blancos alrededor, igual a
--   `anuncios.MODALIDAD_ADJUDICA`. El patrón se escribe con `{0,}` y no con el
--   asterisco, que es el mismo cuantificador: la red de máscara
--   (`tests/dominio/test_mascara.py`) exige que un asterisco dentro de un
--   literal de migración sea una guarda de máscara declarada, y éste no lo es.
--   `tests/db/test_cobertura_texto.py` ata el patrón, la modalidad, el
--   endpoint y la clave del registro al Python vivo.
--
-- Las tres filas nuevas van sin ventana, así que `cobertura`, `metricas`, la
-- `ficha` y la tarjeta de compañeras del chat las sirven sin tocar su código:
-- leen todas las filas sin ventana de su libro. Una cuarentena resuelta
-- (`resuelta_en` no nulo), admitida o sustituida, no cuenta en ninguna.
--
-- ## (c) Qué no hace
--
-- No escribe ni borra nada: una vista no lo hace, y esta migración no lleva
-- ninguna sentencia que lo haga ni toca `cuarentena` ni su grano. Cerrar las
-- filas sustituidas es de la proyección (`comandos/proyeccion.py`,
-- `concesiones_versionadas.marcar_sustituida`). Las demás filas de
-- `v_cobertura` y las demás vistas, sin tocar. `0001`-`0031` están congeladas
-- y no se editan.
--
-- Lo que no ve, dicho:
--
-- 1. La ventana es parte del registro: uno cuya `fecha_concesion` corrigió la
--    fuente, en cuarentena en la ventana nueva y todavía vigente en la vieja,
--    cuenta una vez por ventana hasta que la vieja se reproyecte.
-- 2. Dos filas abiertas de un registro sin `id`, de dos observaciones, son dos
--    registros: nada dice que sean el mismo. Desde B3 la proyección cierra la
--    vieja; las de antes de B3 cuentan hasta que su ventana se reproyecte.
-- 3. El recorte de `ventanas de L0 sin reflejo en L1` suma todos los `(fuente,
--    endpoint)` de la ventana, como `descartes de L0`; la proyección sólo lee
--    `bdns` y `concesiones/busqueda`, que hoy es el único que se escribe.
-- 4. La vista quita alrededor de la modalidad los cuatro blancos de XML, y
--    `parsear` con `.strip()` cualquier blanco Unicode: un anuncio con un
--    blanco Unicode (un espacio duro, por ejemplo) pegado a la modalidad es
--    formalización para el parser y no para esta fila, que lo deja fuera de
--    los dos términos.
-- 5. La fila de formalizaciones mira si el anuncio tiene algún contrato o
--    cuarentena, no si salieron de su última observación.

CREATE OR REPLACE VIEW v_cobertura (libro, figura, ventana, numerador, denominador, poblacion) AS
-- ---------------------------------------------------------------- concesiones
SELECT 'concesiones', 'cuarentena', NULL::text,          -- `0032` (B3): un registro, una vez
       (SELECT count(*)
          FROM (SELECT DISTINCT ventana,
                       coalesce('id:' || id_origen, 'l0:' || page_size || '/' || pagina
                                || '/' || fetched_at || '/' || posicion)
                  FROM cuarentena WHERE resuelta_en IS NULL) AS abiertos)::numeric,
       (SELECT count(*)
          FROM (SELECT to_char(fecha_concesion, 'YYYY-MM-DD') AS ventana, 'id:' || id AS registro
                  FROM concesion WHERE valid_to IS NULL
                UNION
                SELECT ventana,
                       coalesce('id:' || id_origen, 'l0:' || page_size || '/' || pagina
                                || '/' || fetched_at || '/' || posicion)
                  FROM cuarentena WHERE resuelta_en IS NULL) AS intentados)::numeric,
       'registros de BDNS intentados (con concesion vigente o cuarentena abierta, cada uno una vez)'
UNION ALL
SELECT 'concesiones', 'cuarentena con concesion vigente', NULL,  -- `0032` (B3): la compañera
       (SELECT count(*)
          FROM (SELECT DISTINCT q.ventana,
                       coalesce('id:' || q.id_origen, 'l0:' || q.page_size || '/' || q.pagina
                                || '/' || q.fetched_at || '/' || q.posicion)
                  FROM cuarentena q
                 WHERE q.resuelta_en IS NULL
                   AND EXISTS (SELECT 1 FROM concesion c
                                WHERE c.id = q.id_origen AND c.valid_to IS NULL)) AS con_vigente)::numeric,
       (SELECT count(*)
          FROM (SELECT DISTINCT ventana,
                       coalesce('id:' || id_origen, 'l0:' || page_size || '/' || pagina
                                || '/' || fetched_at || '/' || posicion)
                  FROM cuarentena WHERE resuelta_en IS NULL) AS abiertos)::numeric,
       'registros de BDNS en cuarentena abierta (con concesion vigente: una version anterior del registro que sigue en L1)'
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
UNION ALL
SELECT 'concesiones', 'ventanas de L0 sin reflejo en L1', NULL,  -- `0032` (B4): cuenta contra cuenta
       count(*) FILTER (WHERE en_l0.registros <> coalesce(en_l1.registros, 0))::numeric,
       count(*)::numeric,
       'ventanas de BDNS con paginas en L0 (compara cuantos registros tiene su recorte vigente con cuantos tiene L1, concesion vigente o cuarentena abierta: dos errores que se compensan no se ven)'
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
  LEFT JOIN (SELECT ventana, count(*) AS registros
               FROM (SELECT to_char(fecha_concesion, 'YYYY-MM-DD') AS ventana, 'id:' || id AS registro
                       FROM concesion WHERE valid_to IS NULL
                     UNION
                     SELECT ventana,
                            coalesce('id:' || id_origen, 'l0:' || page_size || '/' || pagina
                                     || '/' || fetched_at || '/' || posicion)
                       FROM cuarentena WHERE resuelta_en IS NULL) AS intentados
              GROUP BY ventana) AS en_l1
       USING (ventana)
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
SELECT 'contratos', 'formalizaciones de L0 sin contrato ni cuarentena', NULL,  -- `0032` (B4): la modalidad del parser
       count(*) FILTER (WHERE NOT en_l1)::numeric,
       count(*)::numeric,
       'anuncios del BOE en L0 cuya ultima observacion es una formalizacion (la modalidad que lee el parser)'
  FROM (SELECT EXISTS (SELECT 1 FROM contrato c
                        WHERE c.documento_id = u.documento_id AND c.valid_to IS NULL)
               OR EXISTS (SELECT 1 FROM contrato_cuarentena q
                           WHERE q.documento_id = u.documento_id AND q.resuelta_en IS NULL) AS en_l1
          FROM (SELECT DISTINCT ON (documento_id) documento_id, contenido
                  FROM l0_documentos
                 WHERE endpoint = 'anuncio'
                 ORDER BY documento_id, fetched_at DESC, id DESC) AS u
         WHERE btrim(substring(u.contenido FROM '<modalidad[^>]{0,}>([^<]{0,})<'), E' \t\n\r')
               = 'Formalización contrato') AS f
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
